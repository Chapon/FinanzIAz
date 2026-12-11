"""Tarea 506 — la opinión trae las operaciones de los directivos, de Yahoo.

Ningún bloque las traía: la opinión de CRM del 2026-12-11 supo de la venta de Parker Harris por un
titular (*«Salesforce Co-Founder Parker Harris Just Cashed Out $25 Million of Stock»*), y desde la
503 ni eso, porque ese titular quedó afuera de las 15 noticias.

El frame imita el de ``yf.Ticker("CRM").insider_transactions`` del 2026-12-11. ``Transaction`` viene
vacía en todas las filas: el tipo y el precio están en ``Text``. Algunas filas no traen ``Text``,
``Value`` ni ``URL``.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import numpy as np
import pandas as pd

import data.yahoo_finance as yfm
from analysis import opinion_claude as oc

_HOY = date(2026, 12, 11)
_NAN = float("nan")


def _frame(filas: list[tuple]) -> pd.DataFrame:
    """``(acciones, valor, texto, quien, cargo, fecha, propiedad)`` por fila, con las columnas de Yahoo."""
    return pd.DataFrame(
        {
            "Shares": [f[0] for f in filas],
            "Value": [f[1] for f in filas],
            "URL": ["" for _ in filas],
            "Text": [f[2] for f in filas],
            "Insider": [f[3] for f in filas],
            "Position": [f[4] for f in filas],
            "Transaction": ["" for _ in filas],
            "Start Date": pd.to_datetime([f[5] for f in filas]),
            "Ownership": [f[6] for f in filas],
        }
    )


_CRM = _frame(
    [
        (
            138725,
            21383072.0,
            "Conversion of Exercise of derivative security at price 154.14 per share.",
            "HARRIS G PARKER",
            "Officer and Director",
            "2026-12-08",
            "D",
        ),
        (
            138725,
            25377259.0,
            "Sale at price 181.33 - 186.00 per share.",
            "HARRIS G PARKER",
            "Officer and Director",
            "2026-12-08",
            "D",
        ),
        (1663, _NAN, "", "MILANO MIGUEL", "President", "2026-11-20", "D"),
        (441, _NAN, "", "KIRK DAVID BLAIR", "Director", "2026-11-20", "D"),
        (
            4176,
            999451.0,
            "Purchase at price 239.33 per share.",
            "KIRK DAVID BLAIR",
            "Director",
            "2026-09-18",
            "D",
        ),
        # Fuera de los 90 días: no entra en la lista ni en el resumen.
        (5000, 1300000.0, "Sale at price 260.00 per share.", "BENIOFF MARC", "CEO", "2026-08-01", "I"),
    ]
)


def test_crm_trae_las_dos_lineas_de_harris_del_8_de_diciembre():
    b = oc.bloque_insiders(_CRM, _HOY)
    ejercicio, venta, compra = b["operaciones"]
    assert ejercicio == {
        "fecha": "2026-12-08",
        "quien": "HARRIS G PARKER",
        "cargo": "Officer and Director",
        "tipo": "ejercicio de opciones u otro derivado",
        "acciones": 138725,
        "precio": 154.14,
        "valor_usd": 21383072,
        "propiedad": "directa",
    }
    assert venta["tipo"] == "venta"
    assert venta["precio_rango"] == [181.33, 186.0]
    assert "precio" not in venta
    assert venta["valor_usd"] == 25377259
    assert (compra["tipo"], compra["precio"], compra["fecha"]) == ("compra", 239.33, "2026-09-18")
    assert b["resumen"] == {"ventas": 1, "ventas_usd": 25377259, "compras": 1, "compras_usd": 999451}


def test_las_filas_sin_texto_van_contadas_aparte_y_no_como_operaciones():
    b = oc.bloque_insiders(_CRM, _HOY)
    assert b["sin_tipo"] == {"operaciones": 2, "acciones": 1663 + 441}
    assert all(o["quien"] != "MILANO MIGUEL" for o in b["operaciones"])
    assert "sin tipo, sin precio y sin valor" in b["nota"]
    assert "10b5-1" in b["nota"]


def test_si_yahoo_no_contesta_no_dice_que_no_hubo():
    b = oc.bloque_insiders(None, _HOY)
    assert b["operaciones"] == []
    assert "no se sabe" in b["nota"]
    assert "resumen" not in b


def test_si_yahoo_no_informa_ninguna_lo_dice():
    b = oc.bloque_insiders(pd.DataFrame(), _HOY)
    assert b["operaciones"] == []
    assert "no informa ninguna" in b["nota"]
    assert "sin_tipo" not in b


def test_el_tope_deja_las_mas_nuevas_y_el_resumen_cuenta_todas():
    filas = [
        (100, 1000.0, "Sale at price 10.00 per share.", f"X{i}", "Officer", f"2026-11-{i + 1:02d}", "D")
        for i in range(20)
    ]
    b = oc.bloque_insiders(_frame(filas), _HOY, maximo=15)
    assert [o["fecha"] for o in b["operaciones"]] == [f"2026-11-{d:02d}" for d in range(20, 5, -1)]
    assert b["fuera_por_tope"] == 5
    assert b["resumen"]["ventas"] == 20
    assert b["resumen"]["ventas_usd"] == 20_000
    assert "Van las 15 más nuevas" in b["nota"]


def test_un_tipo_que_no_conoce_va_tal_cual_y_un_texto_raro_sin_precio():
    b = oc.bloque_insiders(
        _frame(
            [
                (10, 50.0, "Something New at price 5.00 per share.", "A", "Director", "2026-12-01", "D/I"),
                (20, _NAN, "Texto que no sigue el formato", "B", "Director", "2026-12-02", "X"),
            ]
        ),
        _HOY,
    )
    raro, nuevo = b["operaciones"]
    assert (nuevo["tipo"], nuevo["precio"], nuevo["propiedad"]) == (
        "Something New",
        5.0,
        "directa e indirecta",
    )
    assert raro["tipo"] == "Texto que no sigue el formato"
    assert "precio" not in raro and "valor_usd" not in raro
    assert raro["propiedad"] == "X"
    assert b["resumen"]["ventas"] == 0


def _df():
    n = 60
    idx = pd.date_range("2026-08-01", periods=n, freq="B")
    c = np.linspace(100.0, 110.0, n)
    return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6}, index=idx)


def test_armar_datos_lo_manda_y_sin_el_no_va():
    b = oc.bloque_insiders(_CRM, _HOY)
    assert oc.armar_datos("CRM", _df(), insiders=b)["insiders"] == b
    assert "insiders" not in oc.armar_datos("CRM", _df())


def test_la_pestana_lo_pide_al_armar_la_opinion(monkeypatch):
    import ui.analysis_tab as at

    tab = MagicMock()
    at.AnalysisTab._on_analysis_done(tab, _df(), None, None, {"name": "Salesforce"}, None, ticker="CRM")
    armar = tab.opinion_card.set_contexto.call_args.args[1]
    monkeypatch.setattr(oc, "noticias_y_cobertura", lambda *a, **k: ([], {}))
    monkeypatch.setattr(oc, "clasificador_a_demanda", lambda: None)
    monkeypatch.setattr(yfm, "get_company_info", lambda t, **k: {"name": t})
    for nombre in ("anuales_de", "balance_de", "pares_de", "cartera_de", "consenso_de"):
        monkeypatch.setattr(oc, nombre, lambda *a, **k: None)
    pedidos: list[str] = []
    monkeypatch.setattr(oc, "insiders_de", lambda t: pedidos.append(t) or {"nota": "de prueba"})
    assert armar()["insiders"] == {"nota": "de prueba"}
    assert pedidos == ["CRM"]


def test_insiders_de_lee_a_yahoo_y_no_levanta(monkeypatch):
    monkeypatch.setattr(yfm, "get_insider_transactions", lambda t: _CRM)
    assert oc.insiders_de("CRM", _HOY)["resumen"]["ventas"] == 1

    def _falla(t):
        raise RuntimeError("se cayó")

    monkeypatch.setattr(yfm, "get_insider_transactions", _falla)
    assert oc.insiders_de("CRM", _HOY) is None


class _TickerFalso:
    def __init__(self, frame):
        self.insider_transactions = frame


def test_get_insider_transactions_distingue_sin_operaciones_de_sin_respuesta(monkeypatch):
    monkeypatch.setattr(yfm, "_ticker", lambda s: _TickerFalso(None))
    vacio = yfm.get_insider_transactions("EMBJ")
    assert vacio is not None and vacio.empty
    monkeypatch.setattr(yfm, "_ticker", lambda s: _TickerFalso(_CRM))
    assert len(yfm.get_insider_transactions("crm")) == len(_CRM)
    monkeypatch.setattr(yfm, "_run_with_timeout", lambda fn, *a, **k: k.get("default"))
    assert yfm.get_insider_transactions("CRM") is None


def test_el_prompt_lo_explica():
    assert "insiders trae las operaciones de directivos" in oc.SYSTEM_PROMPT
    assert "no lo supongas" in oc.SYSTEM_PROMPT


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 23
