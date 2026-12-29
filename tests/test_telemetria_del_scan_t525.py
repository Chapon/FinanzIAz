"""Tarea 525 — la telemetría que ``run_scan`` vacía en su resultado no se hereda entre tests.

El primer test de cada par ensucia el contador y el segundo exige encontrarlo vacío: corren en el
orden del archivo, y el segundo da rojo sin ``_aislar_la_telemetria_del_scan``.
"""

from __future__ import annotations

from analysis import garch_signals as gs
from analysis import ml_signals as ml


def test_ensucia_el_contador_de_garch():
    gs._note_no_fit(gs.NO_FIT_POCOS_DATOS)
    assert gs.no_fit_counts() == {gs.NO_FIT_POCOS_DATOS: 1}  # CONTROL: quedó sucio


def test_el_siguiente_no_hereda_el_de_garch():
    assert gs.drain_no_fit_summary() is None


def test_ensucia_el_contador_de_entrenamientos():
    ml._note_training(0.55, 0.01)
    assert ml._training_tally["n"] == 1  # CONTROL


def test_el_siguiente_no_hereda_el_de_entrenamientos():
    assert ml.drain_training_summary() is None


def test_ensucia_los_motivos_sin_entrenar():
    ml._training_motivos["cierres"] = 3
    assert ml.drain_training_summary() is None and ml._training_motivos  # CONTROL: el drain no los toca


def test_el_siguiente_no_hereda_los_motivos():
    assert ml._training_motivos == {}
