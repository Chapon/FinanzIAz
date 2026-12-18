"""Tarea 512 — la opinión dice por qué falta lo que la app sabe por qué falta.

La muestra de la 501 (2026-12-11) encontró tres casos:

- MARA (almacén de EDGAR del 2026-11-20, anterior a la 441) iba sin caja, capex ni ganancia operativa,
  en null, sin decir que el almacén no los leyó. La 505 lo decía sólo de la SBC (``sbc_sin_leer``).
- EMBJ, una emisora extranjera (20-F), iba sin fundamentales, valuación ni múltiplos, sin decir por qué.
- Y su bloque de insiders decía que Yahoo no informa operaciones, cuando una emisora extranjera no
  presenta el Form 4: Claude podía leerlo como que los directivos no vendieron.

Los casos de ``leyo`` están elegidos para que cada regla (``conceptos``, la fecha, los registros el mismo
día) decida distinto que las otras.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import numpy as np
import pandas as pd

import data.yahoo_finance as yfm
from analysis import opinion_claude as oc
from data import fundamentos_pit as fp


def _flujo(anio: int, val: float) -> dict:
    fin = date(anio, 12, 31)
    return {
        "start": (fin - timedelta(days=364)).isoformat(),
        "end": fin.isoformat(),
        "filed": f"{anio + 1}-02-26",
        "form": "10-K",
        "fp": "FY",
        "val": val,
    }


def _almacen(generado: str, *, con_conceptos: bool = False, **extra) -> fp.Fundamentos:
    """Un almacén como MARA: ventas, ganancia y flujo operativo; ``extra`` suma tags. Sin la lista de
    conceptos, como se guardaban antes de la 505."""
    gaap = {
        "Revenues": [_flujo(2024, 656e6), _flujo(2025, 908e6)],
        "NetIncomeLoss": [_flujo(2024, 541e6), _flujo(2025, -100e6)],
        "NetCashProvidedByUsedInOperatingActivities": [_flujo(2024, -677e6), _flujo(2025, -803e6)],
    }
    gaap.update(extra)
    payload = {"facts": {"us-gaap": {t: {"units": {"USD": e}} for t, e in gaap.items()}}}
    blob = fp.unir("MARA", [(1507605, payload)], generado=generado).a_json()
    if not con_conceptos:
        del blob["conceptos"]
    return fp.Fundamentos.de_json(blob)


def _ultimo(fund) -> dict:
    return oc.fundamentales_anuales(fund, "2026-12-12")[-1]


def test_un_almacen_de_antes_de_la_441_dice_que_no_leyo_la_caja_ni_el_capex():
    u = _ultimo(_almacen("2026-10-21"))
    for campo in ("caja_musd", "capex_musd", "flujo_caja_libre_musd", "ganancia_operativa_musd", "sbc_musd"):
        assert campo in u["sin_leer"], campo
    assert "2026-10-21" in u["sin_leer"]
    assert u["sin_leer"].count("flujo_caja_libre_menos_sbc_musd") == 1


def test_uno_posterior_a_la_441_leyo_la_ganancia_operativa_aunque_no_la_tenga():
    """Un banco no informa ganancia operativa: con el almacén del 25/11, la leyó y no la encontró."""
    caja = {"CashAndCashEquivalentsAtCarryingValue": [{**_flujo(2025, 547e6), "start": None}]}
    u = _ultimo(_almacen("2026-11-25", **caja))
    assert "ganancia_operativa_musd" not in u["sin_leer"]  # sólo por los registros, la daba por no leída
    assert "caja_musd" not in u["sin_leer"]
    assert "sbc_musd" in u["sin_leer"]  # el 25/11 la app todavía no leía la SBC


def test_el_mismo_dia_decide_por_los_registros():
    """MARA se bajó el 2026-11-20, el día de la 441: con un registro de caja la leyó; sin capex, no se sabe."""
    caja = {"CashAndCashEquivalentsAtCarryingValue": [{**_flujo(2025, 547e6), "start": None}]}
    u = _ultimo(_almacen("2026-11-20", **caja))
    assert "caja_musd" not in u["sin_leer"]
    assert "capex_musd" in u["sin_leer"]


def test_con_la_lista_de_conceptos_manda_la_lista():
    f = _almacen("2026-12-12", con_conceptos=True)
    assert "sin_leer" not in _ultimo(f)
    # Un concepto que la lista no trae (uno que se sume después) no se leyó, aunque la fecha diga que sí.
    f.conceptos = tuple(c for c in fp.CONCEPTOS if c != "sbc")
    assert "sbc_musd" in _ultimo(f)["sin_leer"]


def test_leyo_un_concepto_de_siempre():
    assert _almacen("2026-10-21").leyo("revenue")
    assert _almacen("2026-10-21").leyo("deuda_lp")  # sin registros, pero estuvo desde la 382
    assert not fp.Fundamentos(ticker="X").leyo("caja")


# ── La emisora extranjera ───────────────────────────────────────────────────


def _df():
    n = 60
    idx = pd.date_range("2026-08-01", periods=n, freq="B")
    c = np.linspace(18.0, 20.0, n)
    return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6}, index=idx)


def test_extranjera_sin_fundamentales_va_la_nota():
    d = oc.armar_datos("EMBJ", _df(), anuales=[], extranjera=True)
    assert d["fundamentales_nota"] == oc.NOTA_EXTRANJERA and "20-F" in d["fundamentales_nota"]
    assert "fundamentales_nota" not in oc.armar_datos("EMBJ", _df(), anuales=[])
    con = oc.armar_datos("EMBJ", _df(), anuales=[{"fin_anio_fiscal": "2025-12-31"}], extranjera=True)
    assert "fundamentales_nota" not in con


def test_extranjera_los_insiders_lo_dicen_sin_tocar_el_bloque():
    bloque = {"operaciones": [], "nota": "Yahoo no informa ninguna en esos días."}
    d = oc.armar_datos("EMBJ", _df(), insiders=bloque, extranjera=True)
    assert "Form 4" in d["insiders"]["emisora_extranjera"]
    assert d["insiders"]["nota"] == bloque["nota"]
    assert "emisora_extranjera" not in bloque
    assert "emisora_extranjera" not in oc.armar_datos("CRM", _df(), insiders=bloque)["insiders"]


def test_extranjera_de_lee_el_almacen_y_no_levanta(monkeypatch):
    monkeypatch.setattr(fp, "cargar", lambda t: fp.Fundamentos(ticker=t, extranjera=True))
    assert oc.extranjera_de("EMBJ") is True
    monkeypatch.setattr(fp, "cargar", lambda t: fp.Fundamentos(ticker=t))
    assert oc.extranjera_de("CRM") is False
    monkeypatch.setattr(fp, "cargar", lambda t: None)
    assert oc.extranjera_de("ZZZ") is False

    def _falla(t):
        raise OSError("disco")

    monkeypatch.setattr(fp, "cargar", _falla)
    assert oc.extranjera_de("EMBJ") is False


def test_la_pestana_lo_pasa_al_armar_la_opinion(monkeypatch):
    import ui.analysis_tab as at

    tab = MagicMock()
    at.AnalysisTab._on_analysis_done(tab, _df(), None, None, {"name": "Embraer"}, None, ticker="EMBJ")
    armar = tab.opinion_card.set_contexto.call_args.args[1]
    monkeypatch.setattr(oc, "noticias_y_cobertura", lambda *a, **k: ([], {}))
    monkeypatch.setattr(oc, "clasificador_a_demanda", lambda: None)
    monkeypatch.setattr(yfm, "get_company_info", lambda t, **k: {"name": t})
    for nombre in ("anuales_de", "balance_de", "pares_de", "cartera_de", "consenso_de"):
        monkeypatch.setattr(oc, nombre, lambda *a, **k: None)
    monkeypatch.setattr(oc, "insiders_de", lambda t: {"nota": "de prueba"})
    pedidos: list[str] = []
    monkeypatch.setattr(oc, "extranjera_de", lambda t: pedidos.append(t) or True)
    datos = armar()
    assert pedidos == ["EMBJ"]
    assert datos["fundamentales_nota"] == oc.NOTA_EXTRANJERA
    assert "Form 4" in datos["insiders"]["emisora_extranjera"]


def test_el_prompt_lo_explica_y_sube_la_version():
    p = oc.SYSTEM_PROMPT
    assert "sin_leer" in p and "fundamentales_nota" in p
    assert "sbc_sin_leer" not in p
    assert oc.VERSION_DATOS >= 28
