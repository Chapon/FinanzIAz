"""Tarea 489 — el vigía de la interfaz no confunde una suspensión corta del equipo con una traba.

El 2026-12-01 a las 23:31 el equipo se suspendió ~72 s, y el vigía dejó en `congelamientos.log` un
*«trabada 74.5 s»* con el stack de una GUI ociosa: mide con `time.monotonic`, que en Windows es
`GetTickCount64()` y cuenta el tiempo suspendido, y sólo rotulaba suspensión lo que pasaba de 120 s.

Lo que se fija, con relojes falsos (el total y el despierto):

1. **74,5 s de atraso con 0,5 s despierto no vuelca ni dice «trabada»**: dice «suspendido», medido.
   El CONTROL es el vigía de antes (un solo reloj): con el mismo caso, vuelca. Si el caso no
   distinguiera las dos versiones, el test no fijaría nada.
2. **6 s despiertos sí vuelcan**, con o sin suspensión en el medio.
3. **El reloj despierto** es `QueryUnbiasedInterruptTime` en Windows y `time.monotonic` en el resto,
   y con un `reloj` inyectado sin el otro, los dos son el mismo.
4. **`iniciar` repone la línea de base de los dos relojes**, no sólo la del total.
"""

from __future__ import annotations

import sys
import time

import pytest

import ui.vigia_interfaz as vi
from ui.vigia_interfaz import SUSPENSION_S, VigiaDeLaInterfaz, describir_atraso, elegir_reloj_despierto


class _Reloj:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def avisos(monkeypatch):
    vistos: list[str] = []
    monkeypatch.setattr(vi.log, "warning", lambda msg, *a: vistos.append(msg % a))
    return vistos


def _vigia(tmp_path, total, despierto):
    archivo = tmp_path / "congelamientos.log"
    v = VigiaDeLaInterfaz(archivo, umbral_s=5.0, reloj=total, reloj_despierto=despierto)
    v._fh = open(archivo, "a", encoding="utf-8")  # noqa: SIM115 — sin el hilo ni el timer: se mira a mano
    return v, archivo


def _avanzar(total: _Reloj, despierto: _Reloj, total_s: float, despierto_s: float) -> None:
    total.t += total_s
    despierto.t += despierto_s


# ── 1. una suspensión corta ───────────────────────────────────────────────────


def test_una_suspension_corta_no_vuelca_ni_se_llama_traba(tmp_path, avisos):
    total, despierto = _Reloj(), _Reloj()
    v, archivo = _vigia(tmp_path, total, despierto)
    _avanzar(total, despierto, 74.5, 0.5)  # el 2026-12-01: ~74 s suspendido, medio segundo despierto
    v._revisar()
    v.latir()
    v._fh.close()
    assert archivo.read_text(encoding="utf-8") == ""
    assert len(avisos) == 1
    assert "suspendido 74 s" in avisos[0] and "trabada" not in avisos[0]


def test_CONTROL_con_un_solo_reloj_la_misma_suspension_se_volcaba(tmp_path, avisos):
    """El vigía de antes: el reloj despierto es el total, y la suspensión cuenta como traba."""
    total = _Reloj()
    v, archivo = _vigia(tmp_path, total, total)
    total.t += 74.5
    v._revisar()
    v.latir()
    v._fh.close()
    texto = archivo.read_text(encoding="utf-8")
    assert texto.count("Timeout (5 s sin latir)!") == 1
    assert "trabada 74.5 s" in avisos[0]


# ── 2. una traba de verdad ────────────────────────────────────────────────────


@pytest.mark.parametrize("dormido_s", [0.0, 70.0])
def test_seis_segundos_despierta_vuelcan(tmp_path, avisos, dormido_s):
    total, despierto = _Reloj(), _Reloj()
    v, archivo = _vigia(tmp_path, total, despierto)
    _avanzar(total, despierto, 6.0 + dormido_s, 6.0)
    v._revisar()
    v._revisar()  # una sola vez por traba
    v.latir()
    v._fh.close()
    texto = archivo.read_text(encoding="utf-8")
    assert texto.count("Timeout (5 s sin latir)!") == 1
    assert "trabada 6.0 s" in avisos[0]
    assert ("suspendido" in avisos[0]) == bool(dormido_s)
    assert "^^^" in texto


@pytest.mark.parametrize(
    ("atraso", "dormido", "esperado"),
    [
        (0.5, 74.0, "suspendido 74 s"),
        (0.5, 0.0, None),
        (0.5, 1.0, None),  # el ruido entre relojes no es una suspensión
        (6.0, 0.0, "trabada 6.0 s"),
        (6.0, 70.0, "trabada 6.0 s despierta"),
        (
            SUSPENSION_S + 1,
            0.0,
            "probablemente el equipo estuvo suspendido",
        ),  # sin el otro reloj, lo de antes
    ],
)
def test_describir_atraso_con_la_suspension_medida(atraso, dormido, esperado):
    texto = describir_atraso(atraso, dormido_s=dormido)
    if esperado is None:
        assert texto is None
    else:
        assert esperado in texto


# ── 3. el reloj despierto ─────────────────────────────────────────────────────


def test_fuera_de_windows_el_reloj_despierto_es_monotonic():
    assert elegir_reloj_despierto("linux") is time.monotonic
    assert elegir_reloj_despierto("darwin") is time.monotonic


@pytest.mark.skipif(sys.platform != "win32", reason="QueryUnbiasedInterruptTime es de Windows")
def test_en_windows_el_reloj_despierto_no_es_monotonic(tmp_path):
    reloj = elegir_reloj_despierto()
    assert reloj is not time.monotonic
    a = reloj()
    time.sleep(0.05)
    b = reloj()
    assert b > a
    assert b <= time.monotonic() + 0.1  # nunca cuenta más que el total
    v = VigiaDeLaInterfaz(tmp_path / "c.log")
    assert v._reloj_despierto is not time.monotonic


def test_con_un_reloj_inyectado_sin_el_otro_son_el_mismo(tmp_path):
    total = _Reloj()
    v = VigiaDeLaInterfaz(tmp_path / "c.log", reloj=total)
    assert v._reloj_despierto is total


def test_iniciar_repone_la_linea_de_base_de_los_dos_relojes(tmp_path):
    """Si ``iniciar`` repusiera sólo el total, el tiempo despierto entre construir e iniciar se
    leería como traba en la primera mirada."""
    from PyQt6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication([])
    total, despierto = _Reloj(), _Reloj()
    archivo = tmp_path / "congelamientos.log"
    v = VigiaDeLaInterfaz(archivo, umbral_s=5.0, reloj=total, reloj_despierto=despierto, parent=app)
    _avanzar(total, despierto, 10.0, 10.0)
    assert v.iniciar()
    try:
        v._revisar()
    finally:
        v.detener()
    assert "Timeout" not in archivo.read_text(encoding="utf-8")
