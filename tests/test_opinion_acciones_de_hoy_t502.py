"""Tarea 502 — la capitalización de la opinión usa las acciones de hoy, no las promedio del último 10-K.

``bloque_multiplos`` multiplicaba el precio por las diluidas **promedio** del año fiscal. CRM: 956 M
en el 10-K (año a 2026-01-31) y 796 M el 2026-12-11, tras recomprar USD 27.248 M después del cierre.
La opinión del 2026-12-11 recibió 159.800 M de capitalización y precio/ventas 3,85; con las de hoy
son 133.051 M y 3,20.

La fuente es ``impliedSharesOutstanding`` de Yahoo (todas las clases), no ``sharesOutstanding``: en
13 de 141 tickers éste es una sola clase (GOOGL 5.888 M de 12.294 M). Los casos están elegidos
para que las dos fuentes, y las acciones del 10-K, den números distintos.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

import data.yahoo_finance as yfm
from analysis import opinion_claude as oc

# El último año de CRM, como lo arma `fundamentales_anuales` (opinión del 2026-12-11).
_CRM = [
    {
        "fin_anio_fiscal": "2026-01-31",
        "ventas_musd": 41525.0,
        "acciones_diluidas_m": 956.0,
        "deuda_lp_musd": 10439.0,
        "patrimonio_musd": 59142.0,
    }
]


def test_con_las_acciones_de_hoy_la_capitalizacion_de_CRM_es_la_de_hoy():
    m = oc.bloque_multiplos(167.15, _CRM, 796_000_000)
    assert m["capitalizacion_musd"] == 133_051  # 167,15 × 796 M; con las del 10-K, 159.795
    assert m["precio_ventas"] == pytest.approx(3.20, abs=0.005)  # 133.051 / 41.525
    assert m["acciones_hoy_m"] == 796.0
    assert m["acciones_promedio_10k_m"] == 956.0
    assert m["acciones_hoy_vs_10k_pct"] == pytest.approx(-16.7, abs=0.05)
    assert m["deuda_lp_sobre_patrimonio"] == pytest.approx(0.18, abs=0.005)  # no depende de las acciones
    assert "acciones de hoy" in m["nota"] and "todas las clases" in m["nota"]


def test_sin_las_de_hoy_es_como_antes_y_lo_dice():
    for sin in (None, 0, float("nan"), "x", -5):
        m = oc.bloque_multiplos(167.15, _CRM, sin)
        assert m["capitalizacion_musd"] == 159_795
        assert "no las de hoy" in m["nota"]
        assert "acciones_hoy_m" not in m


def test_sin_las_del_10k_las_de_hoy_alcanzan():
    anuales = [dict(_CRM[0], acciones_diluidas_m=None)]
    m = oc.bloque_multiplos(167.15, anuales, 796_000_000)
    assert m["capitalizacion_musd"] == 133_051
    assert m["acciones_promedio_10k_m"] is None and m["acciones_hoy_vs_10k_pct"] is None


def _df(ultimo: float):
    idx = pd.bdate_range(end="2026-12-11", periods=30)
    close = pd.Series(np.linspace(150, ultimo, 30), index=idx)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1_000.0})


def test_armar_datos_toma_las_acciones_de_hoy_del_company():
    datos = oc.armar_datos("crm", _df(167.15), company={"implied_shares": 796_000_000}, anuales=_CRM)
    assert datos["multiplos"]["capitalizacion_musd"] == 133_051
    json.dumps(datos)
    sin = oc.armar_datos("crm", _df(167.15), company={"name": "Salesforce"}, anuales=_CRM)
    assert sin["multiplos"]["capitalizacion_musd"] == 159_795


def test_completar_cotizacion_suma_las_acciones_de_hoy():
    c = oc.completar_cotizacion({"name": "Salesforce"}, {"name": "x", "implied_shares": 796_000_000})
    assert c == {"name": "Salesforce", "implied_shares": 796_000_000}


# ── La fuente: impliedSharesOutstanding, no sharesOutstanding ───────────────────


class _TickerFalso:
    def __init__(self, info):
        self.info = info


def test_get_company_info_trae_las_de_todas_las_clases(monkeypatch):
    """GOOGL el 2026-12-11: `sharesOutstanding` es la clase A; las implícitas, todas."""
    info = {
        "longName": "Alphabet Inc.",
        "sharesOutstanding": 5_888_000_000,
        "impliedSharesOutstanding": 12_294_000_000,
    }
    monkeypatch.setattr(yfm, "_ticker", lambda simbolo: _TickerFalso(info))
    monkeypatch.setattr(yfm, "_write_company_info_cache", lambda *a, **k: None)
    assert yfm.get_company_info("GOOGL", fresco=True)["implied_shares"] == 12_294_000_000


def test_get_company_info_sin_el_dato_da_none(monkeypatch):
    monkeypatch.setattr(
        yfm, "_ticker", lambda simbolo: _TickerFalso({"longName": "X", "sharesOutstanding": 10})
    )
    monkeypatch.setattr(yfm, "_write_company_info_cache", lambda *a, **k: None)
    assert yfm.get_company_info("X", fresco=True)["implied_shares"] is None


def test_el_prompt_explica_las_acciones_de_hoy():
    p = oc.SYSTEM_PROMPT
    assert "acciones de hoy" in p and "promedio del 10-K" in p


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 21
