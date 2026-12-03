"""Tarea 470 — la caja de la cuenta paper rinde 0%: lo que habría cobrado en letras a 13 semanas.

Tres partes: medirlo (``analysis.interes_de_caja``), mostrarlo en Home sin acreditarlo, y una
opción del harness para acreditarlo en los dos lados de una comparación
(``simulate_portfolio(tasa_caja=...)`` y ``mezcla_constante(tasa_caja=...)``), apagada por
defecto.

Los casos se eligieron donde la convención correcta y las equivocadas **dan distinto**: la caja
del viernes cobra tres días (no uno), con base 360 (no 365), a la tasa del viernes (no la del
lunes); el último día no devenga; el producido de una venta cobra desde el día de la venta.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

import analysis.interes_de_caja as ic
from analysis.exit_replay import AtrParams
from analysis.harness_config import LIVE_MAX_POSITIONS, LIVE_WATCHLIST_SIZE, HarnessConfig, deviations_keyed
from analysis.interes_de_caja import MAX_ARRASTRE_DIAS, SinTasa, TasaDeCaja, interes_de_la_caja
from analysis.investigacion.activo_pasivo_t456 import mezcla_constante, w_por_regla
from analysis.portfolio_sim import simulate_portfolio
from analysis.scaleout_replay import CostModel, ScaleOutParams

VIE, SAB, DOM, LUN = date(2026, 11, 6), date(2026, 11, 7), date(2026, 11, 8), date(2026, 11, 9)


def _constante(pct: float, desde: date = date(2019, 12, 1), hasta: date = date(2026, 12, 31)) -> TasaDeCaja:
    return TasaDeCaja([(desde, pct), (hasta, pct)])


# ── 1. La tasa y el interés de una caja diaria ───────────────────────────────


def test_la_caja_del_viernes_cobra_tres_dias_a_la_tasa_del_viernes_con_base_360():
    """36.000 al 4% del viernes: 36.000 × 0,04 / 360 × 3 = 12,00.

    Base 365 daría 11,84; sólo los días hábiles, 4,00; la tasa del lunes (5%), 15,00.
    """
    tasa = TasaDeCaja([(VIE, 4.0), (LUN, 5.0)])
    r = interes_de_la_caja([(VIE, 36_000.0), (LUN, 0.0)], tasa)
    assert r.interes == pytest.approx(12.0)
    assert r.dias == 3
    assert tasa.tasa(SAB) == pytest.approx(0.04) and tasa.tasa(DOM) == pytest.approx(0.04)


def test_el_ultimo_dia_no_devenga():
    """Dos días seguidos con 3.600 al 3,6%: un día de interés (0,36), no dos."""
    r = interes_de_la_caja([(VIE, 3_600.0), (SAB, 3_600.0)], _constante(3.6))
    assert r.interes == pytest.approx(0.36)
    assert (r.desde, r.hasta, r.dias) == (VIE, SAB, 1)


def test_tasa_negativa_y_caja_negativa_no_cobran():
    """Un broker no cobra por tener caja, y un sobregiro no rinde: piso en 0 en los dos."""
    negativa = TasaDeCaja([(VIE, -0.5), (LUN, -0.5)])
    assert interes_de_la_caja([(VIE, 10_000.0), (LUN, 0.0)], negativa).interes == 0.0
    r = interes_de_la_caja([(VIE, -1_000.0), (SAB, 3_600.0), (DOM, 0.0)], _constante(3.6))
    assert r.interes == pytest.approx(0.36)  # sólo el sábado
    assert r.caja_media == pytest.approx(1_800.0)  # (0 + 3.600) / 2: el sobregiro cuenta como 0


def test_el_interes_se_reparte_por_mes_dia_por_dia():
    """La caja del 30/10 cobra el 30 y el 31 en octubre y el 1/11 en noviembre."""
    r = interes_de_la_caja([(date(2026, 10, 30), 36_000.0), (date(2026, 11, 2), 0.0)], _constante(3.6))
    assert r.por_mes == pytest.approx({"2026-10": 7.2, "2026-11": 3.6})
    assert sum(r.por_mes.values()) == pytest.approx(r.interes)


def test_con_menos_de_dos_dias_no_hay_medicion():
    assert interes_de_la_caja([(VIE, 1_000.0)], _constante(4.0)) is None


def test_el_factor_es_la_suma_dia_por_dia():
    """El acumulado que usa el harness da lo mismo que recorrer los días (lo que se reproduce a mano)."""
    obs = [(date(2026, 1, 1) + timedelta(days=k), 3.0 + (k % 7) * 0.1) for k in range(0, 60, 3)]
    tasa = TasaDeCaja(obs)
    a, b = date(2026, 1, 5), date(2026, 2, 20)
    a_mano = sum(tasa.tasa(a + timedelta(days=k)) / 360 for k in range((b - a).days))
    assert tasa.factor(a, b) == pytest.approx(a_mano, rel=1e-12)
    assert tasa.factor(a.isoformat(), b.isoformat()) == tasa.factor(a, b)
    assert tasa.factor(b, a) == 0.0 and tasa.factor(a, a) == 0.0


def test_una_tasa_vieja_no_se_arrastra_en_silencio():
    tasa = TasaDeCaja([(VIE, 4.0)])
    limite = VIE + timedelta(days=MAX_ARRASTRE_DIAS)
    assert tasa.tasa(limite) == pytest.approx(0.04)
    with pytest.raises(SinTasa):
        tasa.tasa(limite + timedelta(days=1))
    with pytest.raises(SinTasa):
        tasa.tasa(VIE - timedelta(days=1))  # antes de la primera observación tampoco
    with pytest.raises(SinTasa):
        interes_de_la_caja([(VIE, 1.0), (limite + timedelta(days=5), 1.0)], tasa)


def test_un_dia_que_el_qa_vacio_toma_el_anterior():
    """``clean_ohlcv`` vacía los cierres ≤ 0 de ``^IRX`` (siete días de 2020): se arrastra el anterior."""
    df = pd.DataFrame(
        {"Close": [4.0, float("nan"), 5.0]},
        index=pd.to_datetime(["2026-11-06", "2026-11-09", "2026-11-10"]),
    )
    tasa = ic.tasa_desde_frame(df)
    assert tasa.tasa(date(2026, 11, 9)) == pytest.approx(0.04)
    assert tasa.tasa(date(2026, 11, 10)) == pytest.approx(0.05)
    assert ic.tasa_desde_frame(None) is None
    assert (
        ic.tasa_desde_frame(pd.DataFrame({"Close": [float("nan")]}, index=pd.to_datetime(["2026-11-06"])))
        is None
    )


def test_la_tasa_del_cache_sale_del_frame_max_de_irx(tmp_path, monkeypatch):
    from data import parquet_cache

    monkeypatch.setattr(parquet_cache, "_parquet_dir_override", tmp_path)
    assert ic.tasa_del_cache() is None
    df = pd.DataFrame(
        {"Open": [4.1], "High": [4.2], "Low": [4.0], "Close": [4.15], "Volume": [0]},
        index=pd.to_datetime(["2026-11-06"]),
    )
    parquet_cache.write(ic.TICKER_TASA, ic.PERIODO_TASA, "1d", df)
    assert ic.tasa_del_cache().tasa(VIE) == pytest.approx(0.0415)


# ── 2. El harness: la caja cobra, compone y agranda las compras siguientes ────

NO_COST = CostModel(commission=0.0, slippage=0.0)
NO_ATR = AtrParams(stop_mult=1e9, tp_mult=1e9, trail_enabled=False)
TASA_36 = _constante(3.6)  # 0,0001 por día: 18.000 de caja cobran 1,80 por día


def _d(i: int) -> str:
    return (date(2020, 1, 1) + timedelta(days=i)).isoformat()


def _flat(n: int = 40, close: float = 100.0) -> list:
    return [(_d(i), close, close, close, close) for i in range(n)]


def _sim(entries, **kw):
    kw.setdefault("atr_p", NO_ATR)
    kw.setdefault("costs", NO_COST)
    kw.setdefault("so_params", ScaleOutParams())
    kw.setdefault("cap_days", 10)
    kw.setdefault("max_positions", 2)
    kw.setdefault("initial_capital", 36_000.0)
    tickers = {t for t, _ in entries}
    return simulate_portfolio(entries, dict.fromkeys(tickers, _flat()), {}, **kw)


def test_la_caja_que_no_se_invierte_cobra_hasta_el_ultimo_dia_de_la_curva():
    """Dos lugares y un candidato: 18.000 quedan en caja los días que dura la posición."""
    sin = _sim([("A", 0)])
    con = _sim([("A", 0)], tasa_caja=TASA_36)
    (t,) = sin.trades
    dias = (date.fromisoformat(t.exit_date) - date.fromisoformat(t.entry_date)).days
    assert dias == 10
    esperado = 18_000.0 * 0.0001 * dias
    assert con.interes_caja == pytest.approx(esperado)
    assert con.final_equity == pytest.approx(sin.final_equity + esperado)
    assert con.equity_curve[-1][1] == pytest.approx(con.final_equity, rel=1e-12)  # la contabilidad cierra
    curva = dict(con.equity_curve)
    assert curva[_d(5)] == pytest.approx(dict(sin.equity_curve)[_d(5)] + 18_000.0 * 0.0001 * 5)


def test_lo_cobrado_agranda_la_compra_siguiente():
    """El día 5 la segunda compra recibe toda la caja: con interés, 9,00 más (18.000 × 0,0001 × 5)."""
    sin = _sim([("A", 0), ("B", 5)])
    con = _sim([("A", 0), ("B", 5)], tasa_caja=TASA_36)
    b_sin = next(t for t in sin.trades if t.ticker == "B")
    b_con = next(t for t in con.trades if t.ticker == "B")
    assert b_con.invested - b_sin.invested == pytest.approx(9.0)


def test_el_producido_de_una_venta_cobra_desde_el_dia_de_la_venta():
    """A sale el día 10 y B el 15: del 10 al 15 son cinco días de los 18.000 de A (9,00), no cuatro.

    Del 5 al 10 la caja es ~0 (B se llevó todo), así que el total es 9 + 9 = 18.
    """
    con = _sim([("A", 0), ("B", 5)], tasa_caja=TASA_36)
    salidas = sorted(t.exit_date for t in con.trades)
    assert salidas == [_d(10), _d(15)]
    assert con.interes_caja == pytest.approx(18.0, abs=1e-6)
    assert con.equity_curve[-1][1] == pytest.approx(con.final_equity, rel=1e-12)


def test_una_venta_liberada_antes_de_comprar_cobra_con_el_saldo_de_antes_hasta_su_dia():
    """A sale el día 10 y C compra el 12. Hasta el 10 cobran los 18.000 que no se invirtieron
    (18,00); del 10 al 12, los 36.018 con el producido adentro (7,2036). C recibe la mitad de la
    caja. Sumar el producido antes de devengar haría cobrar 36.000 desde el día 0 (36,00)."""
    con = _sim([("A", 0), ("C", 12)], tasa_caja=TASA_36)
    c = next(t for t in con.trades if t.ticker == "C")
    caja_del_12 = 18_000.0 + 18.0 + 18_000.0 + 36_018.0 * 0.0002
    assert c.invested == pytest.approx(caja_del_12 / 2)


def test_con_tasa_cero_da_lo_mismo_que_sin_tasa():
    """El camino con tasa (cobros en orden de salida) no mueve nada si la tasa es 0."""
    sin = _sim([("A", 0), ("B", 5), ("C", 12)])
    cero = _sim([("A", 0), ("B", 5), ("C", 12)], tasa_caja=_constante(0.0))
    assert cero.interes_caja == 0.0
    assert cero.final_equity == pytest.approx(sin.final_equity, rel=1e-12)
    assert [v for _, v in cero.equity_curve] == pytest.approx([v for _, v in sin.equity_curve], rel=1e-12)
    assert [t.ticker for t in cero.trades] == [t.ticker for t in sin.trades]
    assert [t.invested for t in cero.trades] == pytest.approx([t.invested for t in sin.trades], rel=1e-12)


def test_el_pasivo_cobra_con_la_misma_convencion():
    """``w = 0``: el capital al 3,6% del viernes al lunes cobra tres días."""
    fechas = [VIE.isoformat(), LUN.isoformat()]
    precio = dict.fromkeys(fechas, 100.0)
    sin = mezcla_constante(fechas, precio, 0.0, costo=0.0, capital=36_000.0)
    con = mezcla_constante(fechas, precio, 0.0, costo=0.0, capital=36_000.0, tasa_caja=TASA_36)
    assert sin[-1][1] == 36_000.0
    assert con[-1][1] == pytest.approx(36_000.0 * (1 + 3 * 0.0001))
    # Con w = 1 no hay caja: la tasa no mueve nada.
    uno = mezcla_constante(fechas, precio, 1.0, costo=0.0, capital=36_000.0, tasa_caja=TASA_36)
    assert uno == mezcla_constante(fechas, precio, 1.0, costo=0.0, capital=36_000.0)


def test_la_regla_de_w_le_pasa_la_tasa_al_pasivo():
    """Una tasa altísima hace que la caja suba y la caída de una w baja desaparezca: cambia la w."""
    fechas = [(date(2026, 1, 1) + timedelta(days=k)).isoformat() for k in range(40)]
    precio = {d: 100.0 - k for k, d in enumerate(fechas)}  # cae 39%
    altisima = _constante(3600.0)  # 10% por día
    sin = w_por_regla(0.10, fechas, precio, costo=0.0, capital=1_000.0)
    con = w_por_regla(0.10, fechas, precio, costo=0.0, capital=1_000.0, tasa_caja=altisima)
    assert sin is not None and con is not None and con > sin


# ── 3. El runner y el banner ─────────────────────────────────────────────────


def test_el_desvio_se_declara_solo_con_la_opcion():
    def _claves(**kw):
        return {
            d.clave
            for d in deviations_keyed(HarnessConfig(LIVE_MAX_POSITIONS, "x.txt", LIVE_WATCHLIST_SIZE, **kw))
        }

    assert "interes_caja" not in _claves()
    assert "interes_caja" in _claves(interes_caja=True)
    assert "interes_caja" not in _claves(interes_caja=True, per_trade=True)  # sin caja no hay interés


def test_con_interes_el_cache_del_runner_usa_otros_tags():
    """Si no cambiaran, la corrida con interés leería del cache los brazos al 0%."""
    from scripts.run_activo_pasivo_t456 import tags_de_corrida

    publicados = tags_de_corrida("x", False)
    assert tags_de_corrida("x", False, False) == publicados
    con = tags_de_corrida("x", False, True)
    assert not set(con) & set(publicados)
    assert not set(con) & set(tags_de_corrida("x", True))


def test_el_sanity_de_la_t170_se_mide_sobre_la_corrida_sin_tasa(monkeypatch):
    import scripts.run_activo_pasivo_t456 as r

    vistos = []
    monkeypatch.setattr(r, "reproduce_t170", lambda s: vistos.append(s) or {"OK": True})
    control = {"OK": True}
    r.evaluar_sanity({"id": "con_tasa"}, {}, control, 0.2, 0.5)
    r.evaluar_sanity({"id": "con_tasa"}, {}, control, 0.2, 0.5, {"id": "sin_tasa"})
    assert [s["id"] for s in vistos] == ["con_tasa", "sin_tasa"]


# ── 4. El job diario baja la tasa, y si falla no tumba a SPY ──────────────────


def test_el_job_del_frame_largo_baja_tambien_la_tasa(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6.QtCore")
    import data.historical_series as hs
    from paper_trading.scheduler import BenchmarkLargoWorker

    pedidos = []

    def _refrescar(ticker="SPY", *, hoy, fetch=None, max_edad_dias=hs.BENCHMARK_LARGO_MAX_EDAD_DIAS):
        pedidos.append((ticker, max_edad_dias))
        if ticker == ic.TICKER_TASA:
            raise RuntimeError("sin red")
        return {"refrescado": True, "ultimo_dia": hoy}

    monkeypatch.setattr(hs, "refrescar_benchmark_largo", _refrescar)
    w = BenchmarkLargoWorker()
    emitidos, fallas = [], []
    w.refresh_completed.connect(emitidos.append)
    w.refresh_failed.connect(fallas.append)
    w.run()  # en este hilo: es lo que hace el QThread al arrancar
    assert pedidos == [("SPY", hs.BENCHMARK_LARGO_MAX_EDAD_DIAS), (ic.TICKER_TASA, ic.TASA_MAX_EDAD_DIAS)]
    assert not fallas
    (res,) = emitidos
    assert res["refrescado"] is True  # SPY sigue
    assert "RuntimeError: sin red" in res["tasa"]["error"]


def test_refrescar_respeta_la_edad_que_se_le_pide(monkeypatch):
    import data.historical_series as hs
    from data import parquet_cache

    frame = pd.DataFrame({"Close": [4.1]}, index=pd.to_datetime(["2026-12-01"]))
    monkeypatch.setattr(parquet_cache, "labelled_1d", lambda t: [("max", frame)])
    pedidos = []

    def _fetch(t, period, interval):
        pedidos.append(t)
        return frame

    assert hs.refrescar_benchmark_largo("^IRX", hoy="2026-12-03", fetch=_fetch)["refrescado"] is False
    hs.refrescar_benchmark_largo("^IRX", hoy="2026-12-03", fetch=_fetch, max_edad_dias=1)
    assert pedidos == ["^IRX"]


# ── 5. Home: al lado del rendimiento, sin acreditarlo ────────────────────────


@pytest.fixture
def cuenta(test_db):
    from database.models import session_scope
    from paper_trading.models import PaperAccount, PaperEquitySnapshot

    with session_scope() as s:
        c = PaperAccount(
            name="Sim Segundo", initial_capital=50_000.0, is_active=True, created_at=datetime(2026, 11, 1)
        )
        s.add(c)
        s.flush()
        # 18:00 UTC = 13:00 en Nueva York: el día del snapshot es el mismo en las dos horas.
        for dia, caja in ((VIE, 36_000.0), (LUN, 10_000.0), (date(2026, 11, 10), 10_000.0)):
            s.add(
                PaperEquitySnapshot(
                    account_id=c.id,
                    snapshot_at=datetime(dia.year, dia.month, dia.day, 18),
                    cash=caja,
                    positions_value=50_000.0 - caja,
                    total_equity=50_000.0,
                )
            )
        return c.id


def _home(cuenta):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication

    global _APP
    _APP = QApplication.instance() or QApplication([])  # referencia viva (la lección de la 323)
    from ui.home_tab import HomeTab

    h = HomeTab()
    for cb in h.cuenta_checks.values():
        cb.setChecked(False)
    h.cuenta_checks[cuenta].setChecked(True)
    return h


def test_home_muestra_lo_que_habria_cobrado_la_caja_en_las_tres_vistas(cuenta, monkeypatch):
    """Viernes 36.000 × 3 días + lunes 10.000 × 1 día, al 3,6%: 10,80 + 1,00 = 11,80."""
    monkeypatch.setattr(ic, "tasa_del_cache", lambda: TASA_36)
    h = _home(cuenta)
    try:
        for clave in ("valor", "ganancia", "invertido"):
            h.vista_combo.setCurrentIndex(h.vista_combo.findData(clave))
            texto = h.hero_sub.text()
            assert "la caja habría cobrado $11.80 desde el 06/11" in texto, (clave, texto)
            assert "no se acredita a la cuenta" in texto, (clave, texto)
            assert "tasa media 3.60%" in texto, (clave, texto)
        # No se acredita: el título sigue siendo la equity de los snapshots.
        h.vista_combo.setCurrentIndex(h.vista_combo.findData("valor"))
        assert "$50,000" in h.hero_title.text()
    finally:
        h.hero_chart.cleanup()
        h.deleteLater()


def test_home_dice_que_no_tiene_la_tasa_en_vez_de_callarse(cuenta, monkeypatch):
    monkeypatch.setattr(ic, "tasa_del_cache", lambda: None)
    h = _home(cuenta)
    try:
        assert "Sin la tasa de las letras (^IRX) en el cache" in h.hero_sub.text()
    finally:
        h.hero_chart.cleanup()
        h.deleteLater()


def test_home_dice_que_la_tasa_esta_vieja(cuenta, monkeypatch):
    monkeypatch.setattr(ic, "tasa_del_cache", lambda: TasaDeCaja([(date(2026, 10, 1), 4.0)]))
    h = _home(cuenta)
    try:
        assert "del cache termina el 01/10" in h.hero_sub.text()
    finally:
        h.hero_chart.cleanup()
        h.deleteLater()
