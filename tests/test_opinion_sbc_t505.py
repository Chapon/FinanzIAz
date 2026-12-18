"""Tarea 505 — la opinión recibe la compensación en acciones (SBC) y el flujo de caja libre menos ella.

La opinión de CRM del 2026-12-11 la anotó como faltante: el flujo de caja libre de 14.402 M (igual en
EDGAR y en Yahoo) no descontaba los 3.509 M de SBC del año fiscal a 2026-01-31, un 24%. El dato viene
en el ``companyfacts`` que la app ya baja (``us-gaap:ShareBasedCompensation``); faltaba leerlo.

Un almacén armado antes de la 505 no lo leyó: ahí la SBC va ``null`` —no cero— y el último año lo
dice, para que no se confunda con una empresa que no la informa. Los tests pasan por el parser real
(``parse_registros``) con un payload falso de ``companyfacts``.
"""

from __future__ import annotations

from analysis import opinion_claude as oc
from data import fundamentos_pit as fp


def _flujo(anio: int, val: float, dias: int = 365) -> dict:
    """Un dato de flujo del año fiscal que cierra el 31 de enero de ``anio`` (el de CRM)."""
    from datetime import date, timedelta

    fin = date(anio, 1, 31)
    return {
        "start": (fin - timedelta(days=dias)).isoformat(),
        "end": fin.isoformat(),
        "filed": f"{anio}-03-05",
        "form": "10-K",
        "fp": "FY",
        "val": val,
    }


def _payload(**extra) -> dict:
    gaap = {
        "Revenues": [_flujo(2025, 37_895e6), _flujo(2026, 41_000e6)],
        "NetIncomeLoss": [_flujo(2025, 6_197e6), _flujo(2026, 7_500e6)],
        # El flujo libre de CRM del año fiscal 2026 es 14.402 M; cómo se reparte entre el operativo y
        # el capex es ilustrativo.
        "NetCashProvidedByUsedInOperatingActivities": [_flujo(2025, 13_092e6), _flujo(2026, 15_062e6)],
        "PaymentsToAcquirePropertyPlantAndEquipment": [_flujo(2025, 658e6), _flujo(2026, 660e6)],
    }
    gaap.update(extra)
    return {"facts": {"us-gaap": {t: {"units": {"USD": e}} for t, e in gaap.items()}}}


def _anuales(fund) -> dict:
    return {f["fin_anio_fiscal"][:4]: f for f in oc.fundamentales_anuales(fund, "2026-12-12")}


def _crm(**extra):
    return fp.unir("CRM", [(1108524, _payload(**extra))], generado="2026-12-12")


def test_la_sbc_de_crm_y_el_flujo_libre_menos_ella():
    filas = _anuales(_crm(ShareBasedCompensation=[_flujo(2025, 3_183e6), _flujo(2026, 3_509e6)]))
    u = filas["2026"]
    assert u["flujo_caja_libre_musd"] == 14_402
    assert u["sbc_musd"] == 3_509
    assert u["flujo_caja_libre_menos_sbc_musd"] == 10_893  # 14.402 − 3.509, como en la tarea
    assert filas["2025"]["flujo_caja_libre_menos_sbc_musd"] == 13_092 - 658 - 3_183
    assert "sin_leer" not in u


def test_manda_la_linea_del_flujo_de_caja_y_si_no_esta_el_gasto_de_la_nota():
    # Los dos tags en 2026 con valores distintos: tiene que mandar el del estado de flujo de caja.
    filas = _anuales(
        _crm(
            ShareBasedCompensation=[_flujo(2026, 3_509e6)],
            AllocatedShareBasedCompensationExpense=[_flujo(2025, 3_100e6), _flujo(2026, 3_400e6)],
        )
    )
    assert filas["2026"]["sbc_musd"] == 3_509
    assert filas["2025"]["sbc_musd"] == 3_100


def test_la_sbc_es_de_flujo_y_anual():
    assert "sbc" in fp.CONCEPTOS and "sbc" not in fp.INSTANTANEOS and "sbc" not in fp.POR_ACCION
    # Un dato de nueve meses en un 10-K no es el del año: no entra.
    filas = _anuales(_crm(ShareBasedCompensation=[_flujo(2026, 2_600e6, dias=273)]))
    assert filas["2026"]["sbc_musd"] is None


def test_sin_sbc_el_flujo_libre_menos_ella_va_null_y_no_el_flujo_libre_entero():
    u = _anuales(_crm())["2026"]
    assert u["flujo_caja_libre_musd"] == 14_402
    assert u["sbc_musd"] is None
    assert u["flujo_caja_libre_menos_sbc_musd"] is None
    # El almacén sí la leyó: la empresa no la informó con los conceptos que lee la app.
    assert "sin_leer" not in u


def test_sin_capex_no_hay_flujo_libre_menos_sbc_aunque_haya_sbc():
    p = _payload(ShareBasedCompensation=[_flujo(2026, 3_509e6)])
    del p["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]
    u = _anuales(fp.unir("CRM", [(1108524, p)], generado="2026-12-12"))["2026"]
    assert u["sbc_musd"] == 3_509
    assert u["flujo_caja_libre_menos_sbc_musd"] is None


def test_un_almacen_de_antes_de_la_505_lo_dice_en_el_ultimo_anio():
    blob = _crm().a_json()
    # Así se guardaban antes de la 505: sin la lista de conceptos.
    del blob["conceptos"]
    viejo = fp.Fundamentos.de_json(blob)
    viejo.generado = "2026-12-11"
    filas = _anuales(viejo)
    u = filas["2026"]
    assert u["sbc_musd"] is None and u["flujo_caja_libre_menos_sbc_musd"] is None
    assert "2026-12-11" in u["sin_leer"] and "sbc_musd" in u["sin_leer"]
    # Los demás conceptos los leía: el almacén es posterior a la 441 (tarea 512).
    assert "caja_musd" not in u["sin_leer"]
    assert "sin_leer" not in filas["2025"]


def test_el_almacen_guarda_los_conceptos_que_leyo():
    f = _crm()
    assert f.conceptos == tuple(fp.CONCEPTOS)
    g = fp.Fundamentos.de_json(f.a_json())
    assert g.conceptos == f.conceptos and g.leyo("sbc")
    # Uno sin la lista pero con un registro del concepto: lo leyó.
    h = _crm(ShareBasedCompensation=[_flujo(2026, 3_509e6)])
    blob = h.a_json()
    del blob["conceptos"]
    assert fp.Fundamentos.de_json(blob).leyo("sbc")
    assert not fp.Fundamentos(ticker="X").leyo("sbc")


def test_sin_anios_no_hay_marca():
    assert oc.fundamentales_anuales(fp.Fundamentos(ticker="X"), "2026-12-12") == []


def test_el_prompt_explica_la_sbc_y_sube_la_version():
    p = oc.SYSTEM_PROMPT
    assert "sbc_musd" in p and "sin_leer" in p and "compensación en" in p
    assert oc.VERSION_DATOS >= 26
