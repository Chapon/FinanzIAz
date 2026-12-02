"""Tarea 461 — paridad de ``run_scan`` antes y después de partirlo.

``run_scan`` era una sola función de 864 líneas con todos los gates adentro. La 461 los extrae a
``paper_trading/gates.py`` y deja ``run_scan`` como orquestador, **sin cambio de conducta**. Este
test es la red: corre ``run_scan`` sobre tres escenarios fijos y compara su salida —el resultado del
scan, las órdenes que quedaron en la DB, las posiciones y la caja— contra un golden grabado con el
código **anterior** al refactor (``tests/run_scan_paridad_t461.json``).

**Qué recorre.** El escenario ``auto`` pasa por cada gate del loop: la salida ATR forzada (y el
dedup del SELL de la estrategia), el Gate 2 (tenencia mínima), el 2b (histéresis), el 2c (veto por
catalyst, encendido acá), el 3 (anti-flap), el 3b (recorte por ADV y el «sin cap» por falta de
historia), el 4 (tamaño mínimo), el 5 (anti-whipsaw), el 5b (anti-churn), el 6 (earnings: bloqueo,
sin dato y provider roto), el «sin precio», un BUY más grande que la caja (se llena lo que entra)
y la marca de rebalanceo mensual. El ``manual`` encola, frena un duplicado, ejecuta un stop sin aprobación y cancela un aviso
de salida de riesgo cuyo gatillo ya no aplica. El ``cerrado`` es el Gate 1.

**Qué se normaliza, y nada más:** tres textos que dependen del reloj y no de la lógica —los minutos
de edad del Gate 2, los días hábiles del 2b (dependen del día de la semana) y las fechas de
earnings—. Todo lo demás se compara textual, con los floats redondeados a 6 decimales.

**Regrabar el golden** (``FINANZIAS_REGRABAR_PARIDAD_T461=1``) es para un commit que **cambia la
conducta a propósito**, y el test falla igual después de grabar, para que nunca pase en silencio.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from analysis.impact_score import CatalystSignal
from config.settings_manager import settings
from database.models import session_scope, utcnow_naive
from paper_trading.account import create_account
from paper_trading.models import PaperAccount, PaperOrder, PaperPosition, PaperWatchlistItem
from paper_trading.strategies import TargetTrade

GOLDEN = Path(__file__).with_name("run_scan_paridad_t461.json")
_REGRABAR = os.environ.get("FINANZIAS_REGRABAR_PARIDAD_T461") == "1"


# ── Datos del escenario ──────────────────────────────────────────────────────


def _ohlcv(close: float, *, vol: float = 1_000_000.0, n: int = 60) -> pd.DataFrame:
    """Serie plana con rango ±0,5: ATR ≈ 1, y ADV$ = ``close × vol``."""
    c = np.full(n, close, dtype=float)
    idx = pd.date_range(end=pd.Timestamp.today().normalize(), periods=n, freq="B")
    return pd.DataFrame(
        {"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c, "Volume": np.full(n, vol)}, index=idx
    )


class _Earnings:
    def __init__(self, cerca: set[str], rotos: set[str]):
        self.cerca, self.rotos = cerca, rotos

    def __call__(self, ticker):
        if ticker in self.rotos:
            raise RuntimeError("calendario caído")
        if ticker in self.cerca:
            return utcnow_naive() + timedelta(days=1)
        return utcnow_naive() + timedelta(days=90)


def _catalyst(ticker, _scan_at):
    if ticker in ("CAT", "MU2"):
        return CatalystSignal(
            kind="earnings", days_until=2, expected_direction=1, expected_magnitude=0.6, score=0.45
        )
    return None


def _orden(s, acct_id, ticker, side, px, shares, horas, *, status="filled", reason=None):
    when = utcnow_naive() - timedelta(hours=horas)
    s.add(
        PaperOrder(
            account_id=acct_id,
            ticker=ticker,
            side=side,
            target_shares=shares if side == "SELL" else None,
            target_dollars=px * shares if side == "BUY" else None,
            reason=reason or f"seed {side}",
            source="analyze_single",
            status=status,
            created_at=when,
            decided_at=when if status == "filled" else None,
            filled_at=when if status == "filled" else None,
            fill_price=px if status == "filled" else None,
            fill_shares=shares if status == "filled" else None,
            commission_paid=0.0,
            slippage_cost=0.0,
        )
    )


def _ciclo(s, acct_id, ticker, compra, venta, shares, horas_cierre):
    _orden(s, acct_id, ticker, "BUY", compra, shares, horas_cierre + 12)
    _orden(s, acct_id, ticker, "SELL", venta, shares, horas_cierre)


def _posicion(s, acct_id, ticker, shares, avg, *, minutos):
    s.add(
        PaperPosition(
            account_id=acct_id,
            ticker=ticker,
            shares=shares,
            avg_cost=avg,
            opened_at=utcnow_naive() - timedelta(minutes=minutos),
            high_water_mark=avg,
        )
    )


def _t(ticker, side, *, dollars=None, shares=None, reason, score=None):
    return TargetTrade(
        ticker=ticker,
        side=side,
        target_shares=shares,
        target_dollars=dollars,
        reason=reason,
        source="analyze_single",
        signal_score=score,
    )


def _settings_comunes():
    for k, v in {
        "atr_stops_enabled": True,
        "paper_min_holding_minutes": 60,
        "paper_signal_sell_min_age_bdays": 3,
        "paper_signal_sell_bypass_score": 0.25,
        "paper_anti_flap_minutes": 30,
        "paper_min_trade_dollars": 50.0,
        "paper_adv_cap_pct": 0.02,
        "paper_adv_lookback_days": 20,
        "paper_whipsaw_lookback_days": 7,
        "paper_whipsaw_min_loss_pct": 0.0,
        "paper_churn_max_cycles": 3,
        "paper_churn_lookback_days": 10,
        "earnings_blackout_days": 2,
        "earnings_blackout_block_sells": False,
        "paper_catalyst_exit_veto_enabled": True,
        "paper_catalyst_veto_min_score": 0.30,
        "paper_catalyst_veto_gray_high": 0.50,
    }.items():
        settings.set(k, v)


# ── La foto normalizada ──────────────────────────────────────────────────────

_RELOJ = (
    (re.compile(r"hace \d+\.\d min"), "hace <min> min"),
    (re.compile(r"edad \d+ días hábiles"), "edad <n> días hábiles"),
    (re.compile(r"\d{4}-\d{2}-\d{2}"), "<fecha>"),
)


def _texto(s):
    if not isinstance(s, str):
        return s
    for patron, reemplazo in _RELOJ:
        s = patron.sub(reemplazo, s)
    return s


def _plano(x):
    if isinstance(x, float):
        return round(x, 6)
    if isinstance(x, str):
        return _texto(x)
    if isinstance(x, dict):
        return {k: _plano(v) for k, v in sorted(x.items())}
    if isinstance(x, list | tuple):
        return [_plano(v) for v in x]
    return x


def _foto(acct_id, result) -> dict:
    r = dataclasses.asdict(result)
    for volatil in ("scan_at", "phase_seconds", "scan_seconds", "filled_orders", "pending_orders"):
        r.pop(volatil, None)
    with session_scope() as s:
        ordenes = [
            {
                "ticker": o.ticker,
                "side": o.side,
                "status": o.status,
                "reason": o.reason,
                "notes": o.notes,
                "target_shares": o.target_shares,
                "target_dollars": o.target_dollars,
                "fill_price": o.fill_price,
                "fill_shares": o.fill_shares,
                "commission_paid": o.commission_paid,
                "slippage_cost": o.slippage_cost,
                "signal_score": o.signal_score,
            }
            for o in s.query(PaperOrder)
            .filter(PaperOrder.account_id == acct_id)
            .order_by(PaperOrder.id)
            .all()
        ]
        posiciones = [
            {"ticker": p.ticker, "shares": p.shares, "avg_cost": p.avg_cost, "hwm": p.high_water_mark}
            for p in s.query(PaperPosition)
            .filter(PaperPosition.account_id == acct_id)
            .order_by(PaperPosition.ticker)
        ]
        cuenta = s.get(PaperAccount, acct_id)
        caja = cuenta.cash
        rebalanceo = cuenta.last_monthly_rebalance is not None
    return _plano(
        {"resultado": r, "ordenes": ordenes, "posiciones": posiciones, "caja": caja, "rebalanceo": rebalanceo}
    )


# ── Los escenarios ───────────────────────────────────────────────────────────


def _escenario_auto(monkeypatch):
    from paper_trading import engine

    _settings_comunes()
    settings.set("paper_enforce_market_hours", False)
    a = create_account(name="Auto", initial_capital=30_000.0, mode="auto", max_positions=20)
    precios = {
        "STP": 95.0, "YNG": 50.0, "HYS": 40.0, "OLD": 33.0, "CAT": 20.0, "FLP": 25.0, "ADV": 10.0,
        "ADN": 30.0, "DST": 12.0, "WHP": 90.0, "CHN": 63.0, "ERN": 70.0, "ERX": 15.0, "BIG": 44.0,
        "MON": 22.0, "MU1": 50.0, "MU2": 30.0, "MU3": 80.0, "MU4": 5.0,
    }  # fmt: skip
    historia = {t: _ohlcv(p) for t, p in precios.items()}
    historia["STP"] = _ohlcv(100.0)
    historia["ADV"] = _ohlcv(10.0, vol=10_000.0)  # ADV$ 100k → techo 2.000
    historia["ADN"] = None
    historia["MU4"] = _ohlcv(5.0, vol=400.0)  # ADV$ 2.000 → techo 40, bajo el mínimo de 50
    with session_scope() as s:
        for t in [*precios, "NPX"]:
            s.add(PaperWatchlistItem(account_id=a.id, ticker=t))
        _posicion(s, a.id, "STP", 10.0, 100.0, minutos=60 * 24 * 10)
        _posicion(s, a.id, "YNG", 20.0, 50.0, minutos=10.27)
        _posicion(s, a.id, "HYS", 25.0, 40.0, minutos=70)
        _posicion(s, a.id, "OLD", 30.0, 30.0, minutos=60 * 24 * 40)
        _posicion(s, a.id, "CAT", 10.0, 20.0, minutos=60 * 24 * 40)
        _ciclo(s, a.id, "FLP", 24.0, 25.0, 10.0, horas_cierre=10 / 60)
        _ciclo(s, a.id, "WHP", 100.0, 90.0, 10.0, horas_cierre=48)
        for horas in (24 * 6, 24 * 3, 24 * 1):
            _ciclo(s, a.id, "CHN", 60.0, 63.0, 10.0, horas_cierre=horas)
        # Varios gates a la vez: sólo se tiene que ver el PRIMERO, y eso fija el orden.
        _ciclo(s, a.id, "MU1", 55.0, 50.0, 10.0, horas_cierre=10 / 60)  # flap + whipsaw (+ earnings)
        _posicion(s, a.id, "MU2", 10.0, 30.0, minutos=10.27)  # tenencia + histéresis + catalyst
        for horas, venta in ((24 * 6, 85.0), (24 * 3, 85.0), (24 * 1, 75.0)):
            _ciclo(s, a.id, "MU3", 80.0, venta, 10.0, horas_cierre=horas)  # whipsaw + churn

    trades = [
        _t("ERN", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("STP", "SELL", shares=10.0, reason="analyze SELL (0.10)", score=0.10),
        _t("YNG", "SELL", shares=20.0, reason="analyze SELL (0.10)", score=0.10),
        _t("HYS", "SELL", shares=25.0, reason="analyze SELL (0.40)", score=0.40),
        _t("OLD", "SELL", shares=30.0, reason="analyze SELL (0.10)", score=0.10),
        _t("CAT", "SELL", shares=10.0, reason="analyze SELL (0.40)", score=0.40),
        _t("FLP", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("ADV", "BUY", dollars=5_000.0, reason="analyze BUY", score=0.8),
        _t("ADN", "BUY", dollars=3_000.0, reason="analyze BUY", score=0.8),
        _t("DST", "BUY", dollars=20.0, reason="analyze BUY", score=0.8),
        _t("WHP", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("CHN", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("ERX", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("NPX", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("MON", "BUY", dollars=1_500.0, reason="monthly rebalance BUY", score=None),
        _t("BIG", "BUY", dollars=1_000_000.0, reason="analyze BUY", score=0.8),
        _t("MU1", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("MU2", "SELL", shares=10.0, reason="analyze SELL (0.40)", score=0.40),
        _t("MU3", "BUY", dollars=2_000.0, reason="analyze BUY", score=0.8),
        _t("MU4", "BUY", dollars=3_000.0, reason="analyze BUY", score=0.8),
    ]
    monkeypatch.setattr(
        engine, "get_strategy_fn", lambda _: lambda *a, **k: [dataclasses.replace(x) for x in trades]
    )
    res = engine.run_scan(
        a.id,
        prices_provider=lambda tickers: {t: precios[t] for t in tickers if t in precios},
        history_provider=lambda t: historia.get(t),
        earnings_provider=_Earnings(cerca={"ERN", "MU1"}, rotos={"ERX"}),
        catalyst_signal_provider=_catalyst,
    )
    return a.id, res


def _escenario_manual(monkeypatch):
    from paper_trading import engine

    _settings_comunes()
    settings.set("paper_enforce_market_hours", False)
    a = create_account(name="Manual", initial_capital=20_000.0, mode="manual", max_positions=10)
    precios = {"MST": 95.0, "REC": 100.0, "MN1": 30.0, "MN2": 40.0}
    historia = {t: _ohlcv(p) for t, p in precios.items()}
    historia["MST"] = _ohlcv(100.0)
    with session_scope() as s:
        for t in precios:
            s.add(PaperWatchlistItem(account_id=a.id, ticker=t))
        _posicion(s, a.id, "MST", 10.0, 100.0, minutos=60 * 24 * 10)
        _posicion(s, a.id, "REC", 5.0, 100.0, minutos=60 * 24 * 10)
        _orden(s, a.id, "REC", "SELL", 100.0, 5.0, 3, status="pending", reason="atr_stop @ 98.00")
        _orden(s, a.id, "MN2", "BUY", 40.0, 25.0, 3, status="pending", reason="analyze BUY")
    trades = [
        _t("MN1", "BUY", dollars=1_000.0, reason="analyze BUY", score=0.8),
        _t("MN2", "BUY", dollars=1_000.0, reason="analyze BUY", score=0.8),
    ]
    monkeypatch.setattr(
        engine, "get_strategy_fn", lambda _: lambda *a, **k: [dataclasses.replace(x) for x in trades]
    )
    res = engine.run_scan(
        a.id,
        prices_provider=lambda tickers: {t: precios[t] for t in tickers if t in precios},
        history_provider=lambda t: historia.get(t),
        earnings_provider=_Earnings(cerca=set(), rotos=set()),
    )
    return a.id, res


def _escenario_cerrado(monkeypatch):
    from paper_trading import engine

    _settings_comunes()
    settings.set("paper_enforce_market_hours", True)
    monkeypatch.setattr(engine, "_is_market_open_safe", lambda: False)
    a = create_account(name="Cerrado", initial_capital=10_000.0, mode="auto")
    with session_scope() as s:
        s.add(PaperWatchlistItem(account_id=a.id, ticker="KO"))
    monkeypatch.setattr(
        engine,
        "get_strategy_fn",
        lambda _: lambda *a, **k: [_t("KO", "BUY", dollars=1_000.0, reason="analyze BUY", score=0.8)],
    )
    res = engine.run_scan(
        a.id,
        prices_provider=lambda tickers: {"KO": 60.0},
        history_provider=lambda t: _ohlcv(60.0),
        earnings_provider=_Earnings(cerca=set(), rotos=set()),
    )
    return a.id, res


_ESCENARIOS = {"auto": _escenario_auto, "manual": _escenario_manual, "cerrado": _escenario_cerrado}


@pytest.mark.parametrize("nombre", sorted(_ESCENARIOS))
def test_run_scan_da_lo_mismo_que_antes_del_refactor(nombre, test_db, monkeypatch):
    acct_id, res = _ESCENARIOS[nombre](monkeypatch)
    assert res is not None
    foto = _foto(acct_id, res)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
    if _REGRABAR:
        golden[nombre] = foto
        GOLDEN.write_bytes(
            (json.dumps(golden, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        )
        pytest.fail(f"golden regrabado para {nombre!r}: correr de nuevo sin FINANZIAS_REGRABAR_PARIDAD_T461")
    assert nombre in golden, f"no hay golden para {nombre!r} (tests/run_scan_paridad_t461.json)"
    assert foto == golden[nombre]


def test_el_escenario_auto_pasa_por_cada_gate():
    """Contraprueba del golden: si el escenario dejara de ejercitar un gate, la paridad pasaría
    sin estar mirándolo. Cada huella tiene que aparecer en lo grabado."""
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))["auto"]
    avisos = " | ".join(g["resultado"]["warnings"])
    for huella in (
        "min_holding",  # Gate 2
        "T6.4 hysteresis",  # Gate 2b
        "T-CAT-4 exit-veto",  # Gate 2c
        "anti-flap",  # Gate 3
        "recortado por ADV",  # Gate 3b
        "SIN cap por ADV",  # Gate 3b, sin historia
        "< mínimo",  # Gate 4
        "anti-whipsaw",  # Gate 5
        "anti-churn",  # Gate 5b
        "(blackout)",  # Gate 6
        "sin precio",
    ):
        assert huella in avisos, huella
    assert g["resultado"]["earnings_gate"] == {"bloqueo": 1, "evaluado": 5, "sin_dato_por_error": 1}
    assert any(o["reason"].startswith("atr_stop") and o["status"] == "filled" for o in g["ordenes"])
    assert g["rebalanceo"] is True
    # El orden: con varios gates disparados, el aviso es el del primero.
    assert "MU1 BUY bloqueado: anti-flap" in avisos and "MU1 BUY bloqueado: anti-whipsaw" not in avisos
    assert "MU2 SELL bloqueado: posición abierta" in avisos and "MU2 SELL de señal" not in avisos
    assert "MU3 BUY bloqueado: anti-whipsaw" in avisos and "MU3 BUY bloqueado: anti-churn" not in avisos
    assert "MU4 BUY recortado por ADV" in avisos and "MU4 BUY bloqueado: tamaño" in avisos


def test_el_escenario_manual_encola_frena_el_duplicado_y_cancela_el_aviso():
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))["manual"]
    avisos = " | ".join(g["resultado"]["warnings"])
    assert "no se encoló una duplicada" in avisos
    assert "salida de riesgo) cancelada" in avisos
    estados = {(o["ticker"], o["side"], o["status"]) for o in g["ordenes"]}
    assert ("MN1", "BUY", "pending") in estados
    assert ("REC", "SELL", "expired") in estados
    assert ("MST", "SELL", "filled") in estados  # el stop sale sin aprobación


def test_el_escenario_cerrado_es_el_gate_1():
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))["cerrado"]
    assert g["resultado"]["filled"] == 0 and g["resultado"]["skipped"] == 1
    assert any("Mercado cerrado" in w for w in g["resultado"]["warnings"])
