"""Tarea 481 — las piezas de ``scripts/medir_caida_t481.py`` que sostienen su lectura.

El script es descriptivo y su ancla es reproducir la 479 al centésimo (sale con 4 si no). Lo que se
fija acá es lo que el ancla no ve: que la anatomía de la caída elija el tramo de la caída **máxima**
y no el último, y que las ``keep_prob`` exactas sean las que la calibración puede devolver.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts.medir_caida_t481 import KEEP_EXACTA, anatomia, caida_en, stops_en

# Dos caídas: la primera más honda (120 → 90, 25%) y la segunda más reciente (130 → 100, 23,1%).
# Un cálculo que se quede con el último pico daría la segunda: el caso distingue.
_CURVA = [
    ("2020-01-01", 100.0),
    ("2020-01-02", 120.0),
    ("2020-01-03", 90.0),
    ("2020-01-04", 130.0),
    ("2020-01-05", 100.0),
]


def test_la_anatomia_toma_la_caida_MAXIMA_y_no_la_ultima():
    dd, pico, valle = anatomia(_CURVA)
    assert dd == pytest.approx(0.25)
    assert (pico, valle) == ("2020-01-02", "2020-01-03")


def test_la_caida_dentro_de_un_tramo_no_ve_lo_de_afuera():
    assert caida_en(_CURVA, "2020-01-04", "2020-01-05") == pytest.approx(30 / 130)
    assert caida_en(_CURVA, "2020-01-01", "2020-01-02") == 0.0


def test_los_stops_del_tramo_son_solo_los_del_stop_y_por_fecha_de_salida():
    def t(salida, motivo, pnl):
        return SimpleNamespace(exit_date=salida, exit_reason=motivo, pnl=pnl)

    trades = [
        t("2020-01-02", "atr_stop", -10.0),
        t("2020-01-03", "atr_stop_trail", -5.0),
        t("2020-01-03", "signal", -7.0),  # no es stop
        t("2020-01-04", "atr_stop", -3.0),  # fuera del tramo
    ]
    assert stops_en(trades, "2020-01-02", "2020-01-03") == (2, -15.0)


@pytest.mark.parametrize(
    "marco, redondeada",
    [("T477 alfabetico/harness", 0.3022), ("T477 alfabetico/vivo", 0.3306), ("T477 vivo/vivo", 0.3101)],
)
def test_la_keep_prob_exacta_es_un_punto_de_la_biseccion_y_redondea_a_la_publicada(marco, redondeada):
    """Diez pasos de bisección en [0, 1] terminan en el medio de un intervalo de 1/1024."""
    k = KEEP_EXACTA[marco] * 2048
    assert k == int(k) and int(k) % 2 == 1
    assert round(KEEP_EXACTA[marco], 4) == redondeada
