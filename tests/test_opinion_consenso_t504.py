"""Tarea 504 — la opinión recibe cómo se movió el consenso de Yahoo alrededor del último balance.

La opinión de CRM del 2026-12-11 anotó como faltante *«qué decepcionó concretamente del balance»*. La
app tiene la respuesta en ``analyst_estimate_snapshots``, una foto diaria desde junio: el precio
objetivo medio bajó de 282,37 a 252,34, y las ventas del trimestre siguiente, de 12.345 a 12.231 M.

**Yahoo pasa de un trimestre al siguiente a destiempo.** Una semana después del balance, CRM todavía
daba como ``0q`` el EPS del trimestre ya reportado (3,447), y como ``+1q``, el del siguiente (3,80).
Comparar por rótulo mezcla dos trimestres distintos. Los números de CRM son los de la copia de la base
del 2026-12-11.
"""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import MagicMock

import numpy as np
import pandas as pd

from analysis import opinion_claude as oc


def _foto(eps, rev, pt, rec=1.69):
    """``eps`` y ``rev`` son ``(0q, +1q, 0y, +1y)``."""
    f = {"price_target:current": pt, "rec_mean:current": rec}
    for metrica, valores in (("eps", eps), ("revenue", rev)):
        for periodo, v in zip(("0q", "+1q", "0y", "+1y"), valores, strict=True):
            f[f"{metrica}:{periodo}"] = v
    return f


# CRM, de la copia de la base del 2026-12-11. El balance fue el 2/12, después del cierre.
_CRM = {
    "2026-11-27": _foto(
        (3.44661, 3.55935, 16.7635, 16.0262), (11.463e9, 12.345e9, 46.296e9, 50.737e9), 282.37
    ),
    "2026-12-02": _foto(
        (3.44661, 3.55935, 16.7635, 16.0190), (11.463e9, 12.345e9, 46.296e9, 50.737e9), 281.23
    ),
    "2026-12-03": _foto(
        (3.44661, 3.80400, 17.1800, 16.1200), (12.250e9, 12.150e9, 46.330e9, 50.610e9), 262.10
    ),
    "2026-12-11": _foto(
        (3.44661, 3.80218, 17.2795, 16.0997), (12.231e9, 12.123e9, 46.341e9, 50.564e9), 252.34, rec=1.655
    ),
}


def test_crm_el_precio_objetivo_las_ventas_del_trimestre_y_el_anio():
    b = oc.bloque_consenso(_CRM, date(2026, 12, 2))
    assert (b["foto_antes"], b["foto_hoy"]) == ("2026-11-27", "2026-12-11")
    assert b["precio_objetivo_medio"] == {"antes": 282.37, "hoy": 252.34, "cambio_pct": -10.6}
    assert b["ventas_m"]["trimestre_siguiente_al_reportado"] == {
        "antes": 12345.0,
        "hoy": 12231.0,
        "cambio_pct": -0.9,
    }
    assert b["ventas_m"]["anio_fiscal_siguiente"] == {"antes": 50737.0, "hoy": 50564.0, "cambio_pct": -0.3}
    assert b["eps"]["anio_fiscal_en_curso"] == {"antes": 16.76, "hoy": 17.28, "cambio_pct": 3.1}
    assert b["recomendacion_media"] == {"antes": 1.69, "hoy": 1.66}


def test_crm_no_compara_el_eps_de_dos_trimestres_distintos():
    """El ``0q`` del EPS no se movió: es el trimestre reportado. Por rótulo saldría 3,56 → 3,80 (+6,8%)."""
    b = oc.bloque_consenso(_CRM, date(2026, 12, 2))
    assert "trimestre_siguiente_al_reportado" not in b["eps"]
    assert b["sin_comparar"] == [
        "el EPS del trimestre: Yahoo todavía da el estimado del trimestre ya reportado"
    ]


def test_la_foto_del_dia_del_balance_no_cuenta_como_antes():
    """Con un balance antes de la apertura, la foto del mismo día ya puede ser de después."""
    fotos = {
        "2026-11-03": _foto((1.0, 1.2, 5.0, 6.0), (10e9, 11e9, 40e9, 48e9), 100.0),
        "2026-11-04": _foto((1.25, 1.4, 5.3, 6.2), (11.2e9, 12e9, 41e9, 49e9), 110.0),  # ya rotó
        "2026-11-10": _foto((1.25, 1.4, 5.3, 6.2), (11.2e9, 12e9, 41e9, 49e9), 112.0),
    }
    b = oc.bloque_consenso(fotos, date(2026, 11, 4))
    assert b["foto_antes"] == "2026-11-03"
    assert b["eps"]["trimestre_siguiente_al_reportado"] == {"antes": 1.2, "hoy": 1.25, "cambio_pct": 4.2}
    assert "sin_comparar" not in b


def test_dos_trimestres_que_se_estiman_casi_igual_no_se_comparan():
    """ORCL en junio de 2026: las ventas pasaron de 19,094 a 19,014 mil M, que era el ``+1q``."""
    fotos = {
        "2026-06-09": _foto((1.962, 1.679, 6.0, 7.0), (19.094e9, 19.013e9, 80e9, 95e9), 200.0),
        "2026-06-11": _foto((1.685, 1.845, 6.1, 7.1), (19.014e9, 20.981e9, 80e9, 95e9), 210.0),
    }
    b = oc.bloque_consenso(fotos, date(2026, 6, 10))
    assert "trimestre_siguiente_al_reportado" not in b["ventas_m"]
    assert (
        "las ventas del trimestre: no se puede saber si Yahoo ya pasó al trimestre siguiente"
        in b["sin_comparar"]
    )
    assert b["eps"]["trimestre_siguiente_al_reportado"]["antes"] == 1.68  # el EPS sí se distingue


def test_con_el_balance_del_cierre_del_anio_el_siguiente_pasa_a_en_curso():
    """MU, septiembre de 2026: el ``0y`` de después es el ``+1y`` de antes."""
    fotos = {
        "2026-09-21": _foto((30.0, 34.95, 120.0, 156.53), (50e9, 56.854e9, 200e9, 245.573e9), 1513.11),
        "2026-12-11": _foto((38.28, 40.0, 174.98, 200.0), (61.942e9, 65e9, 276.249e9, 300e9), 1431.69),
    }
    b = oc.bloque_consenso(fotos, date(2026, 9, 23))
    assert b["eps"]["anio_fiscal_en_curso"] == {"antes": 156.53, "hoy": 174.98, "cambio_pct": 11.8}
    assert "anio_fiscal_siguiente" not in b["eps"]


def test_un_split_en_el_medio_no_es_una_revision():
    """KLAC, 10:1 el 2026-06-12: el precio objetivo y el EPS se llevan a la escala de hoy; las ventas no."""
    fotos = {
        "2026-06-10": _foto((9.95, 10.5, 40.0, 45.0), (3.0e9, 3.2e9, 12e9, 13e9), 1869.0),
        "2026-06-20": _foto((1.05, 1.1, 4.1, 4.6), (3.2e9, 3.3e9, 12.1e9, 13.1e9), 190.5),
    }
    b = oc.bloque_consenso(fotos, date(2026, 6, 11), splits=[("2026-06-12", 10.0)])
    assert b["precio_objetivo_medio"] == {"antes": 186.9, "hoy": 190.5, "cambio_pct": 1.9}
    assert b["eps"]["anio_fiscal_en_curso"]["cambio_pct"] == 2.5
    assert b["ventas_m"]["anio_fiscal_en_curso"]["antes"] == 12000.0


def test_sin_una_foto_de_cada_lado_no_hay_bloque():
    assert oc.bloque_consenso({"2026-12-11": _CRM["2026-12-11"]}, date(2026, 12, 2)) is None
    assert oc.bloque_consenso({"2026-11-27": _CRM["2026-11-27"]}, date(2026, 12, 2)) is None
    # La del mismo día del balance tampoco cuenta como «de después».
    solo_el_dia = {d: _CRM[d] for d in ("2026-11-27", "2026-12-02")}
    assert oc.bloque_consenso(solo_el_dia, date(2026, 12, 2)) is None
    assert oc.bloque_consenso(_CRM, None) is None


def test_ultimo_balance_es_el_mas_nuevo_ya_presentado():
    balance = {
        "proximo": "2027-02-24",
        "sorpresas_eps": [{"fecha": "2026-08-26"}, {"fecha": "2026-12-02"}, {"fecha": "2027-02-24"}],
    }
    assert oc.ultimo_balance(balance, date(2026, 12, 11)) == date(2026, 12, 2)
    assert oc.ultimo_balance({"ultimo_conocido": "2026-12-05"}, date(2026, 12, 11)) == date(2026, 12, 5)
    assert oc.ultimo_balance(None) is None


def test_consenso_de_lee_las_fotos_de_la_base(test_db, monkeypatch):
    from database.models import AnalystEstimateSnapshot, session_scope

    with session_scope() as s:
        for dia, foto in _CRM.items():
            for clave, v in foto.items():
                metrica, periodo = clave.split(":")
                s.add(
                    AnalystEstimateSnapshot(
                        ticker="CRM",
                        metric=metrica,
                        period_label=periodo,
                        consensus_value=v,
                        snapshot_date=datetime.fromisoformat(dia),
                    )
                )
    monkeypatch.setattr("data.yahoo_finance.get_split_events", lambda t, **k: [])
    b = oc.consenso_de("crm", {"sorpresas_eps": [{"fecha": "2026-12-02"}]})
    assert b == oc.bloque_consenso(_CRM, date(2026, 12, 2))


def test_consenso_de_no_levanta(monkeypatch):
    def rompe():
        raise RuntimeError("sin base")

    monkeypatch.setattr("database.models.session_scope", rompe)
    assert oc.consenso_de("CRM", {"sorpresas_eps": [{"fecha": "2026-12-02"}]}) is None
    assert oc.consenso_de("CRM", None) is None


def _df():
    n = 60
    idx = pd.date_range("2026-08-01", periods=n, freq="B")
    c = np.linspace(100.0, 110.0, n)
    return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6}, index=idx)


def test_armar_datos_lo_manda_y_la_pestana_lo_pide_con_el_balance(monkeypatch):
    import data.yahoo_finance as yfm
    import ui.analysis_tab as at

    b = oc.bloque_consenso(_CRM, date(2026, 12, 2))
    assert oc.armar_datos("CRM", _df(), consenso=b)["consenso"] == b
    assert "consenso" not in oc.armar_datos("CRM", _df())

    tab = MagicMock()
    at.AnalysisTab._on_analysis_done(tab, _df(), None, None, {"name": "Salesforce"}, None, ticker="CRM")
    armar = tab.opinion_card.set_contexto.call_args.args[1]
    monkeypatch.setattr(oc, "noticias_y_cobertura", lambda *a, **k: ([], {}))
    monkeypatch.setattr(oc, "clasificador_a_demanda", lambda: None)
    monkeypatch.setattr(yfm, "get_company_info", lambda t, **k: {"name": t})
    for nombre in ("anuales_de", "pares_de", "cartera_de", "insiders_de"):
        monkeypatch.setattr(oc, nombre, lambda *a, **k: None)
    balance = {"sorpresas_eps": [{"fecha": "2026-12-02"}]}
    monkeypatch.setattr(oc, "balance_de", lambda t: balance)
    pedidos = []
    monkeypatch.setattr(oc, "consenso_de", lambda t, bal: pedidos.append((t, bal)) or {"balance": "x"})
    datos = armar()
    assert datos["consenso"] == {"balance": "x"} and datos["balance"] == balance
    assert pedidos == [("CRM", balance)]


def test_el_prompt_lo_explica():
    assert "consenso compara el consenso de Yahoo de antes del último balance" in oc.SYSTEM_PROMPT
    assert "sin_comparar dice por qué" in oc.SYSTEM_PROMPT


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 25
