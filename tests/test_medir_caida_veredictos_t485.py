"""Tarea 485 — las piezas de ``scripts/medir_caida_veredictos_t485.py`` que sostienen su lectura.

El script es descriptivo y sus anclas son el v1 de la 479 y la celda viva de la 477; lo que esas
anclas no ven son las medidas nuevas del pre-registro (§3): que los episodios sean disjuntos y que
el último cuente aunque no se recupere, que D3 sea la media de los tres más hondos, cuándo un
brazo «da vuelta», y que la regla del §5 no cuente un marco sin ancla.
"""

from __future__ import annotations

import pytest

from analysis.caidas import caida_de_los_peores, episodios
from scripts.medir_caida_veredictos_t485 import TAMANOS, evaluar, medidas, regla, rejillas

# Tres caídas: 120 → 90 (25%), 130 → 117 (10%) y 140 → 112 (20%), la última SIN recuperar.
# Un cálculo que sólo cierre episodios al recuperar perdería la de 20% y daría D2 = 10%.
_CURVA = [
    ("2019-01-01", 100.0),
    ("2019-01-02", 120.0),
    ("2019-01-03", 90.0),
    # Iguala el pico sin superarlo y vuelve a bajar: sigue siendo el mismo episodio. Uno que
    # cerrara al igualar contaría un episodio de más (120 → 100) y movería D3.
    ("2019-01-04", 120.0),
    ("2019-01-05", 100.0),
    ("2019-01-06", 130.0),
    ("2019-01-07", 117.0),
    ("2019-01-08", 140.0),
    ("2019-01-09", 112.0),
]


def test_los_episodios_son_disjuntos_y_el_ultimo_cuenta_sin_recuperar():
    assert episodios(_CURVA) == [
        (pytest.approx(0.25), "2019-01-02", "2019-01-03"),
        (pytest.approx(0.20), "2019-01-08", "2019-01-09"),
        (pytest.approx(0.10), "2019-01-06", "2019-01-07"),
    ]


def test_D1_D2_y_D3_salen_de_los_episodios():
    m = medidas(_CURVA)
    assert m["d1"] == pytest.approx(0.25)
    assert m["d2"] == pytest.approx(0.20)
    assert m["d3"] == pytest.approx((0.25 + 0.20 + 0.10) / 3)
    assert (m["pico"], m["valle"]) == ("2019-01-02", "2019-01-03")


def test_D3_de_la_libreria_es_la_del_script_y_k_cambia_cuantos_toma():
    assert caida_de_los_peores(_CURVA) == medidas(_CURVA)["d3"]
    assert caida_de_los_peores(_CURVA, 2) == pytest.approx((0.25 + 0.20) / 2)
    assert caida_de_los_peores([("2020-01-01", 100.0), ("2020-01-02", 101.0)]) == 0.0


def test_con_menos_de_tres_episodios_D3_es_la_media_de_los_que_hay():
    m = medidas([("2020-01-01", 100.0), ("2020-03-23", 60.0)])
    assert m["d1"] == m["d3"] == pytest.approx(0.40)
    assert m["d2"] == 0.0


@pytest.mark.parametrize(
    "valle, es", [("2020-03-23", True), ("2020-02-01", True), ("2018-12-24", False), ("2020-07-01", False)]
)
def test_el_valle_es_2020_solo_dentro_de_la_ventana_del_crash(valle, es):
    assert medidas([("2020-01-02", 100.0), (valle, 70.0)])["es_2020"] is es


def test_da_vuelta_en_las_dos_direcciones_y_no_cuando_coinciden():
    base = {"d1": 0.40, "d3": 0.20}
    # ΔD1 +0,5 pp pasa (tolerancia 1 pp); ΔD3 +2 pp no pasa.
    x = evaluar(base, {"d1": 0.405, "d3": 0.22}, 0.01)
    assert (x["pasa_d1"], x["pasa_d3"], x["da_vuelta"]) == (True, False, True)
    # Al revés: ΔD1 +2 pp no pasa; ΔD3 −1 pp pasa.
    y = evaluar(base, {"d1": 0.42, "d3": 0.19}, 0.01)
    assert (y["pasa_d1"], y["pasa_d3"], y["da_vuelta"]) == (False, True, True)
    z = evaluar(base, {"d1": 0.41, "d3": 0.205}, 0.01)
    assert z["da_vuelta"] is False


def test_la_regla_no_cuenta_un_marco_sin_ancla():
    sin_ancla = {"marco": "T26", "cuenta_para_la_regla": False, "da_vuelta": ["S_1.0"]}
    anclado_quieto = {"marco": "T37", "cuenta_para_la_regla": True, "da_vuelta": []}
    assert regla([sin_ancla, anclado_quieto]) == "NO SE SUMA NADA"
    anclado_vuelta = {"marco": "T34", "cuenta_para_la_regla": True, "da_vuelta": ["close_1.0"]}
    assert regla([sin_ancla, anclado_vuelta]) == "D3 COMO CO-CRITERIO"


def test_las_rejillas_son_las_del_preregistro():
    """El §1 fija cuántos brazos tiene cada rejilla; si un runner cambia su grilla, se ve acá."""
    rej = rejillas()
    for nombre, n in TAMANOS.items():
        assert len(rej[nombre].brazos) == n, nombre
        assert rej[nombre].base in rej[nombre].brazos, nombre
    t477 = [r for nombre, r in rej.items() if nombre.startswith("T477 ")]
    assert len(t477) == 3 and all(len(r.brazos) == 15 for r in t477)
