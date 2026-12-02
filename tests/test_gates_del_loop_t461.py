"""Tarea 461 — los gates del loop de ``run_scan``, extraídos a ``paper_trading/gates.py``.

La paridad del scan entero la fija ``tests/test_run_scan_paridad_t461.py``. Acá va cada gate
solo, con los casos en el **borde** de su umbral: ahí es donde un ``<`` y un ``<=`` dan
distinto, y un caso cómodo en el medio pasaría con cualquiera de los dos.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from paper_trading.gates import (
    GateConfig,
    adv_cap_gate,
    anti_flap_block,
    churn_block,
    earnings_gate_outcome,
    gate_config,
    market_closed_warning,
    min_holding_block,
    min_trade_block,
    whipsaw_block,
)

_SCAN = datetime(2026, 12, 2, 15, 0)


# ── La config ────────────────────────────────────────────────────────────────


def test_sin_settings_salen_los_defaults_de_siempre():
    cfg = gate_config(lambda _k, default: default)
    assert cfg == GateConfig(
        enforce_hours=True,
        min_holding_min=60,
        signal_sell_min_age=3,
        signal_sell_bypass=0.25,
        anti_flap_min=30,
        min_trade_usd=50.0,
        adv_cap_pct=0.0,
        adv_lookback_days=20,
        whipsaw_days=7,
        whipsaw_min_loss=0.0,
        churn_max_cycles=3,
        churn_lookback_days=10,
        earnings_blackout_days=2,
        earnings_block_sells=False,
        catalyst_veto_enabled=False,
        catalyst_veto_min_score=0.30,
        catalyst_veto_gray_high=0.50,
    )


def test_los_valores_negativos_se_recortan_como_antes():
    negativos = {
        "paper_min_holding_minutes": -5,
        "paper_anti_flap_minutes": -1,
        "paper_min_trade_dollars": -10.0,
        "paper_adv_cap_pct": -0.1,
        "paper_adv_lookback_days": 0,  # el piso de éste es 1, no 0
        "paper_whipsaw_min_loss_pct": -2.0,
    }
    cfg = gate_config(lambda k, default: negativos.get(k, default))
    assert (cfg.min_holding_min, cfg.anti_flap_min, cfg.min_trade_usd) == (0, 0, 0.0)
    assert (cfg.adv_cap_pct, cfg.adv_lookback_days, cfg.whipsaw_min_loss) == (0.0, 1, 0.0)


# ── Gate 1 y 2 ───────────────────────────────────────────────────────────────


def test_el_aviso_de_mercado_cerrado_cuenta_las_senales():
    assert market_closed_warning(3).endswith("se generaron 3 señales pero no se ejecutarán.")


def test_tenencia_minima_en_el_borde():
    kw = dict(risk_exit=False, scan_at=_SCAN, min_holding_min=60)
    justo = min_holding_block("A", "SELL", opened_at=_SCAN - timedelta(minutes=60), **kw)
    antes = min_holding_block("A", "SELL", opened_at=_SCAN - timedelta(minutes=59.9), **kw)
    assert justo is None
    assert antes == "A SELL bloqueado: posición abierta hace 59.9 min < min_holding=60 min."


def test_tenencia_minima_no_frena_compras_salidas_de_riesgo_ni_sin_fecha():
    joven = _SCAN - timedelta(minutes=1)
    assert (
        min_holding_block("A", "BUY", risk_exit=False, opened_at=joven, scan_at=_SCAN, min_holding_min=60)
        is None
    )
    assert (
        min_holding_block("A", "SELL", risk_exit=True, opened_at=joven, scan_at=_SCAN, min_holding_min=60)
        is None
    )
    assert (
        min_holding_block("A", "SELL", risk_exit=False, opened_at=None, scan_at=_SCAN, min_holding_min=60)
        is None
    )
    assert (
        min_holding_block("A", "SELL", risk_exit=False, opened_at=joven, scan_at=_SCAN, min_holding_min=0)
        is None
    )


# ── Gates 3 y 3b ─────────────────────────────────────────────────────────────


def test_anti_flap_solo_frena_la_recompra_del_vendido():
    assert anti_flap_block("A", "BUY", recent_sell_tickers={"A"}, anti_flap_min=30) == (
        "A BUY bloqueado: anti-flap activo (SELL en últimos 30 min)."
    )
    assert anti_flap_block("B", "BUY", recent_sell_tickers={"A"}, anti_flap_min=30) is None
    assert anti_flap_block("A", "SELL", recent_sell_tickers={"A"}, anti_flap_min=30) is None


def test_adv_recorta_justo_por_encima_del_techo_y_no_en_el_techo():
    # techo = 2% de 100.000 = 2.000
    assert adv_cap_gate("A", 2_000.0, 100_000.0, cap_pct=0.02, lookback_days=20) == (None, None)
    nuevo, aviso = adv_cap_gate("A", 2_000.01, 100_000.0, cap_pct=0.02, lookback_days=20)
    assert nuevo == 2_000.0
    assert aviso == "A BUY recortado por ADV: $2,000 → $2,000 (2% de ADV $100,000)."


def test_adv_sin_liquidez_medible_deja_la_orden_y_lo_dice():
    for adv in (None, 0.0, -1.0):
        nuevo, aviso = adv_cap_gate("A", 3_000.0, adv, cap_pct=0.02, lookback_days=20)
        assert nuevo is None
        assert aviso == (
            "A BUY SIN cap por ADV: no se pudo medir la liquidez (20 ruedas) — gate 3b NO evaluado, "
            "orden intacta por $3,000."
        )


# ── Gates 4, 5 y 5b ──────────────────────────────────────────────────────────


def test_tamano_minimo_en_el_borde():
    assert min_trade_block("A", "BUY", 50.0, min_trade_usd=50.0) is None
    assert (
        min_trade_block("A", "BUY", 49.99, min_trade_usd=50.0)
        == "A BUY bloqueado: tamaño $49.99 < mínimo $50.00."
    )
    assert min_trade_block("A", "BUY", 0.0, min_trade_usd=50.0) is None  # sin monto: no es polvo
    assert min_trade_block("A", "BUY", None, min_trade_usd=50.0) is None
    assert min_trade_block("A", "SELL", 10.0, min_trade_usd=50.0) is None
    assert min_trade_block("A", "BUY", 10.0, min_trade_usd=0.0) is None


def test_anti_whipsaw_en_el_borde_de_la_perdida():
    # La perilla en 0,0 es la MÁS estricta: frena cualquier pérdida, por chica que sea.
    assert whipsaw_block("A", 0.0, whipsaw_days=7, min_loss=0.0) is None
    assert whipsaw_block("A", -0.01, whipsaw_days=7, min_loss=0.0) == (
        "A BUY bloqueado: anti-whipsaw — último ciclo cerró con -0.01% (umbral -0.00%) dentro de 7d."
    )
    assert whipsaw_block("A", -2.0, whipsaw_days=7, min_loss=2.0) is None  # estricto: −2 no es < −2
    assert whipsaw_block("A", None, whipsaw_days=7, min_loss=0.0) is None
    assert whipsaw_block("A", float("nan"), whipsaw_days=7, min_loss=0.0) is None


def test_anti_churn_en_el_borde_de_los_ciclos():
    assert churn_block("A", 2, max_cycles=3, lookback_days=10) is None
    assert churn_block("A", 3, max_cycles=3, lookback_days=10) == (
        "A BUY bloqueado: anti-churn — 3 ciclos cerrados en 10d (máx 2). Cooldown hasta que expire la ventana."
    )


# ── Gate 6 ───────────────────────────────────────────────────────────────────


def test_earnings_distingue_sin_dato_de_provider_roto():
    kw = dict(scan_at=_SCAN, blackout_days=2)
    assert earnings_gate_outcome("A", "BUY", None, provider_failed=False, **kw) == ("sin_dato", None)
    assert earnings_gate_outcome("A", "BUY", None, provider_failed=True, **kw) == ("sin_dato_por_error", None)


def test_earnings_bloquea_adentro_de_la_ventana_y_evalua_afuera():
    kw = dict(provider_failed=False, scan_at=_SCAN, blackout_days=2)
    clave, aviso = earnings_gate_outcome("A", "BUY", _SCAN + timedelta(days=1), **kw)
    assert clave == "bloqueo"
    assert aviso == "A BUY bloqueado: earnings el 2026-12-03 dentro de ±2d (blackout)."
    assert earnings_gate_outcome("A", "BUY", _SCAN + timedelta(days=30), **kw) == ("evaluado", None)
