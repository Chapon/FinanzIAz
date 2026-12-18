"""Tarea 490 — cada volcado del vigía empieza en una línea propia, aunque el archivo haya quedado cortado.

El volcado de faulthandler del 2026-10-21 se cortó a mitad de línea (*«  File »*), y el del vigía
de Python del 2026-12-01 quedó pegado a ella: *«  File Timeout (5 s sin latir)!»*. Un
``grep "^Timeout"`` no veía ese encabezado, y lo que lo seguía se leía como parte del volcado de
octubre: sus marcos de la Anaconda parecían del proceso de diciembre.

Lo que se fija, pasando por ``iniciar`` (que es donde se mira el final del archivo):

1. Con el archivo cortado a mitad de línea, el ``Timeout`` empieza en la columna 0 y la línea
   cortada queda intacta. El CONTROL es el vigía de antes: el mismo archivo deja el encabezado
   pegado.
2. Con el archivo vacío, inexistente o terminado en salto, no se agrega un salto de más.
3. El salto va una sola vez, y también delante de una línea ``^^^`` si es lo primero que se
   escribe.
"""

from __future__ import annotations

import pytest
from PyQt6.QtCore import QCoreApplication

import ui.vigia_interfaz as vi
from ui.vigia_interfaz import VigiaDeLaInterfaz, termina_a_mitad_de_linea

CORTADO = (
    'Timeout (0:00:05)!\nThread 0x00005f94 (most recent call first):\n  File "x.py", line 0 in f\n  File '
)


class _Reloj:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def app():
    return QCoreApplication.instance() or QCoreApplication([])


PILA = 'Thread 0x00000001 [GUI] (most recent call first):\n  File "main.py", line 127 in main\n'


@pytest.fixture(autouse=True)
def _pila_fija(monkeypatch):
    """El volcado de verdad depende de qué hilos dejó vivos el resto de la suite: en la corrida
    completa no es el mismo que corriendo este archivo solo. Lo que se mira acá es dónde empieza
    y termina cada cosa, así que la pila es fija."""
    monkeypatch.setattr(vi, "volcar_hilos", lambda id_gui, excluir=None: PILA)


def _volcar(archivo, app, *, latir=False, y_latir=False):
    """Arranca el vigía sobre ``archivo``, provoca una traba de 6 s y la vuelca (o late, o las dos)."""
    reloj = _Reloj()
    v = VigiaDeLaInterfaz(archivo, umbral_s=5.0, reloj=reloj, parent=app)
    assert v.iniciar()
    try:
        v._parar.set()  # sin el hilo: lo que se escribe y en qué orden lo decide el test
        v._hilo.join(timeout=2)
        reloj.t += 6.0
        if latir:
            v.latir()
        else:
            v._revisar()
            v._revisar()  # una sola vez por traba
            if y_latir:
                v.latir()
    finally:
        v.detener()
    return archivo.read_text(encoding="utf-8")


# ── 1. el archivo cortado ─────────────────────────────────────────────────────


def test_un_volcado_tras_un_archivo_cortado_empieza_en_su_linea(tmp_path, app):
    archivo = tmp_path / "congelamientos.log"
    archivo.write_text(CORTADO, encoding="utf-8")
    texto = _volcar(archivo, app, y_latir=True)
    lineas = texto.split("\n")
    assert texto.startswith(CORTADO + "\n")  # la línea cortada, intacta
    assert lineas[4] == "Timeout (5 s sin latir)!"
    assert sum(ln.startswith("Timeout (") for ln in lineas) == 2
    # El salto va una sola vez: el aviso que sigue al volcado no lleva otro delante.
    resto = texto[len(CORTADO) :]
    assert resto.startswith("\nTimeout (5 s sin latir)!\n" + PILA + "^^^ ")


def test_CONTROL_sin_mirar_el_final_el_encabezado_quedaba_pegado(tmp_path, app, monkeypatch):
    """El vigía de antes: escribía sin mirar. Si el caso no distinguiera, el test no fijaría nada."""
    monkeypatch.setattr(vi, "termina_a_mitad_de_linea", lambda archivo: False)
    archivo = tmp_path / "congelamientos.log"
    archivo.write_text(CORTADO, encoding="utf-8")
    texto = _volcar(archivo, app)
    assert "  File Timeout (5 s sin latir)!" in texto
    assert sum(ln.startswith("Timeout (") for ln in texto.split("\n")) == 1


# ── 2. sin salto de más ───────────────────────────────────────────────────────


@pytest.mark.parametrize("previo", [None, "", "algo\n"], ids=["inexistente", "vacio", "con-salto"])
def test_sin_corte_no_agrega_un_salto(tmp_path, app, previo):
    archivo = tmp_path / "congelamientos.log"
    if previo is not None:
        archivo.write_text(previo, encoding="utf-8")
    texto = _volcar(archivo, app)
    assert texto.startswith((previo or "") + "Timeout (5 s sin latir)!\n")


@pytest.mark.parametrize(
    ("contenido", "esperado"),
    # `a\r`: cortado entre el \r y el \n, a mitad de línea; sin el caso, tratarlo como fin de línea daba
    # verde (tarea 510).
    [
        (None, False),
        (b"", False),
        (b"a\n", False),
        (b"a", True),
        (b"a\r\n", False),
        (b"a\r", True),
        (b"  File ", True),
    ],
)
def test_termina_a_mitad_de_linea(tmp_path, contenido, esperado):
    archivo = tmp_path / "c.log"
    if contenido is not None:
        archivo.write_bytes(contenido)
    assert termina_a_mitad_de_linea(archivo) is esperado


# ── 3. una sola vez, y también delante de un ^^^ ──────────────────────────────


def test_si_lo_primero_es_un_latido_el_salto_va_delante_del_aviso(tmp_path, app):
    archivo = tmp_path / "congelamientos.log"
    archivo.write_text(CORTADO, encoding="utf-8")
    texto = _volcar(archivo, app, latir=True)
    resto = texto[len(CORTADO) :]
    assert resto.startswith("\n^^^ ")
    assert resto.count("\n") == 3  # el salto, y los dos del aviso: uno solo de más
