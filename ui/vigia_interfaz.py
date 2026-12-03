"""Vigía de la interfaz: cuando el hilo de la GUI se traba, queda escrito qué lo trababa (tarea 304).

Chapa notó que la app *«queda unresponsive»* y no había con qué saber por qué: Windows sólo
registra un *Application Hang* si el usuario mata la ventana colgada, y el log no dice nada
porque el hilo trabado tampoco loguea. Lo que se descartó midiendo, para no volver a mirarlo:
el ``analyze()`` del scan en su ``QThread`` atrasa el hilo principal 67 ms como máximo (sonda
del 2026-10-04); las lecturas de la interfaz no esperan a un escritor porque la DB está en WAL;
y ``is_market_open()``, que corre cada minuto en la GUI, es cálculo local.

Cómo funciona:

- un ``QTimer`` en el hilo de la GUI late cada ``latido_ms`` y anota la hora del latido;
- un hilo vigía **de Python** mira esa hora. Si la GUI no latió en ``umbral_s``, vuelca el stack
  de **todos** los hilos a ``archivo``, el de la GUI primero, una sola vez por traba;
- cuando vuelve a latir, mide cuánto estuvo trabado y lo deja en el log (WARNING) y en el
  archivo, con la hora, para cruzarlo con el log. Un atraso de más de ``suspension_s`` se rotula
  como probable suspensión del equipo, no como congelamiento.

**La suspensión se mide, no se adivina por la duración (tarea 489).** En Windows,
``time.monotonic`` es ``GetTickCount64()``, que **sigue contando** mientras el equipo está
suspendido. El 2026-12-01 a las 23:31 el equipo se suspendió ~72 s (registro de eventos de
Windows); al volver, el hilo del vigía vio el latido viejo y volcó antes de que la GUI procesara un
evento: un *«trabada 74.5 s»* con el stack de una GUI ociosa (``app.exec()``), que casi cierra la
381 con un diagnóstico falso. Ahora hay dos relojes: ``reloj`` (el total) y ``reloj_despierto``,
que en Windows es ``QueryUnbiasedInterruptTime`` y **no cuenta** el tiempo suspendido. La traba,
el volcado y el *«trabada»* van por el despierto; la diferencia es la suspensión, que queda en su
propia línea de log. Fuera de Windows ``time.monotonic`` ya no cuenta la suspensión, y queda lo de
antes, con ``suspension_s`` de respaldo.

**Cada volcado en su línea (tarea 490).** El archivo se abre en modo agregar, y si quedó cortado a
mitad de línea —el volcado de faulthandler del 2026-10-21 terminó en *«  File »*— lo primero que
escribe el vigía va precedido de un salto: el del 2026-12-01 quedó pegado a esa línea y un
``grep "^Timeout"`` no lo veía.

**Por qué no ``faulthandler`` (tarea 380).** Hasta la 380 el volcado era
``faulthandler.dump_traceback_later``: su hilo de C recorre los frames de los otros hilos **sin
el GIL** y sin frenarlos, y CPython lo documenta como inseguro con hilos corriendo. El
2026-10-21 la GUI se trabó al arrancar con ~20 hilos trabajando (scan, harvest, dashboard,
precios), el vigía leyó un frame a medio crear y **mató la app** (``0xc0000005`` en
``python312.dll``, volcado cortado a mitad de línea). Medido aparte: 16 hilos con pandas y
``faulthandler`` volcando en loop, segfault 3 de 3; ``sys._current_frames()`` con el mismo
estrés, 3 de 3 vivos. El hilo de Python toma el GIL para leer los frames, y con el GIL ningún
otro hilo los está tocando.

**Lo que cuesta:** si la GUI se traba **dentro de una extensión de C que retiene el GIL**, el
vigía no puede correr hasta que la suelte. El stack sale tarde —muestra dónde quedó la GUI
después—, y la línea de hora y duración sigue saliendo igual. Una traba que suelta el GIL
(red, disco, ``sleep``, la mayoría de numpy/pandas) sale en el momento.

Fail-open: si algo del vigía falla, la app sigue igual.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer

from config.logging_config import get_logger

log = get_logger(__name__)

UMBRAL_S = 5.0  # lo que Windows tarda en rotular una ventana como «No responde»
AVISO_S = 2.0  # un atraso perceptible se loguea aunque no llegue a volcar el stack
SUSPENSION_S = 120.0  # más que esto, sin stack de por medio, es el equipo suspendido
LATIDO_MS = 500


def elegir_reloj_despierto(plataforma: str = sys.platform) -> Callable[[], float]:
    """Un reloj en segundos que **no cuenta** el tiempo con el equipo suspendido (tarea 489).

    En Windows, ``QueryUnbiasedInterruptTime`` (kernel32, en unidades de 100 ns): ``time.monotonic``
    es ``GetTickCount64()`` y sí lo cuenta. En el resto, ``time.monotonic``, que ya no lo cuenta.
    Si el de Windows no está, ``time.monotonic`` (fail-open: queda el respaldo de ``suspension_s``).
    """
    if plataforma == "win32":
        try:
            import ctypes

            consultar = ctypes.windll.kernel32.QueryUnbiasedInterruptTime  # type: ignore[attr-defined]

            def despierto() -> float:
                valor = ctypes.c_ulonglong()
                if not consultar(ctypes.byref(valor)):
                    raise OSError("QueryUnbiasedInterruptTime falló")
                return valor.value / 1e7

            despierto()
            return despierto
        except Exception:
            log.warning("Vigía: sin QueryUnbiasedInterruptTime; una suspensión corta puede leerse como traba")
    return time.monotonic


def describir_atraso(
    atraso_s: float,
    *,
    umbral_s: float = UMBRAL_S,
    aviso_s: float = AVISO_S,
    suspension_s: float = SUSPENSION_S,
    dormido_s: float = 0.0,
) -> str | None:
    """Texto para el log de un atraso del hilo de la GUI, o ``None`` si no merece aviso. Pura.

    ``atraso_s`` es el tiempo **despierto** sin latir, y ``dormido_s`` el que el equipo estuvo
    suspendido en el medio (tarea 489), medido como la diferencia entre los dos relojes.

    El aviso nunca es más exigente que el volcado: todo atraso que dejó un stack en el archivo
    lleva su línea de hora y duración (con ``aviso_s`` fijo sobre un umbral menor, el stack
    quedaba sin la hora que permite cruzarlo con el log).
    """
    if dormido_s >= aviso_s:
        suspendido = f"el equipo estuvo suspendido {dormido_s:.0f} s (medido)"
        if atraso_s < umbral_s:
            return f"la interfaz no latió durante {atraso_s + dormido_s:.0f} s: {suspendido}"
        return (
            f"la interfaz estuvo trabada {atraso_s:.1f} s despierta (stack en congelamientos.log si pasó "
            f"de {umbral_s:g} s), y además {suspendido}"
        )
    if atraso_s < min(aviso_s, umbral_s):
        return None
    if atraso_s >= suspension_s:
        return f"la interfaz no latió durante {atraso_s:.0f} s — probablemente el equipo estuvo suspendido"
    return (
        f"la interfaz estuvo trabada {atraso_s:.1f} s (stack en congelamientos.log si pasó de {umbral_s:g} s)"
    )


def termina_a_mitad_de_linea(archivo: Path) -> bool:
    """¿El archivo existe, no está vacío y su último byte no es un salto de línea? (tarea 490)

    El volcado de faulthandler del 2026-10-21 se cortó a mitad de línea, y el del 2026-12-01 quedó
    pegado a ella (*«  File Timeout (5 s sin latir)!»*): un ``grep "^Timeout"`` no lo veía.
    """
    try:
        with open(archivo, "rb") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                return False
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"
    except OSError:
        return False


def volcar_hilos(id_gui: int, *, excluir: int | None = None) -> str:
    """El stack de todos los hilos, el de la GUI primero, en el formato de ``faulthandler``.

    Se llama con el GIL tomado (desde Python), así que ningún frame cambia mientras se lee.
    """
    nombres = {t.ident: t.name for t in threading.enumerate()}
    frames = sys._current_frames()
    orden = sorted(frames, key=lambda tid: tid != id_gui)
    partes = []
    for tid in orden:
        if tid == excluir:
            continue
        rotulo = "GUI" if tid == id_gui else nombres.get(tid, "?")
        lineas = [f"Thread 0x{tid:08x} [{rotulo}] (most recent call first):"]
        for fs in reversed(traceback.extract_stack(frames[tid])):
            lineas.append(f'  File "{fs.filename}", line {fs.lineno} in {fs.name}')
        partes.append("\n".join(lineas))
    return "\n\n".join(partes) + "\n"


class VigiaDeLaInterfaz(QObject):
    def __init__(
        self,
        archivo: Path,
        *,
        umbral_s: float = UMBRAL_S,
        latido_ms: int = LATIDO_MS,
        reloj: Callable[[], float] = time.monotonic,
        reloj_despierto: Callable[[], float] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._archivo = Path(archivo)
        self._umbral_s = umbral_s
        self._reloj = reloj
        # Tarea 489: la traba se mide con el reloj que no cuenta la suspensión. Con un ``reloj``
        # inyectado y sin el otro, los dos son el mismo (mezclar uno falso con uno real no mide nada).
        if reloj_despierto is None:
            reloj_despierto = elegir_reloj_despierto() if reloj is time.monotonic else reloj
        self._reloj_despierto = reloj_despierto
        self._fh = None
        self._falta_salto = False  # el archivo terminaba a mitad de línea (tarea 490)
        self._ultimo = reloj()
        self._ultimo_despierto = reloj_despierto()
        self._volcado = False  # ya se volcó el stack de la traba en curso
        self._lock = threading.Lock()
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None
        self._id_gui = threading.get_ident()
        self._timer = QTimer(self)
        self._timer.setInterval(latido_ms)
        self._timer.timeout.connect(self.latir)

    def iniciar(self) -> bool:
        try:
            self._archivo.parent.mkdir(parents=True, exist_ok=True)
            self._falta_salto = termina_a_mitad_de_linea(self._archivo)
            self._fh = open(self._archivo, "a", encoding="utf-8")  # noqa: SIM115
            self._id_gui = threading.get_ident()
            self._ultimo = self._reloj()
            self._ultimo_despierto = self._reloj_despierto()
            self._parar.clear()
            self._hilo = threading.Thread(target=self._vigilar, name="vigia-interfaz", daemon=True)
            self._hilo.start()
            self._timer.start()
            return True
        except Exception:
            log.exception("Vigía de la interfaz: no arrancó (la app sigue igual)")
            return False

    def detener(self) -> None:
        self._timer.stop()
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=2)
            self._hilo = None
        with self._lock:
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    def _vigilar(self) -> None:
        paso = min(self._umbral_s / 10, 0.5)
        while not self._parar.wait(paso):
            try:
                self._revisar()
            except Exception:
                log.exception("Vigía de la interfaz: falló un volcado (la app sigue igual)")

    def _revisar(self) -> None:
        """Una mirada del vigía: si la GUI pasó ``umbral_s`` **despierta** sin latir, vuelca.
        Con el reloj total, una suspensión corta se volcaba como traba (tarea 489)."""
        with self._lock:
            trabada = self._reloj_despierto() - self._ultimo_despierto >= self._umbral_s
            if trabada and not self._volcado and self._fh is not None:
                self._volcado = True
                self._escribir(f"Timeout ({self._umbral_s:g} s sin latir)!\n")
                self._fh.write(volcar_hilos(self._id_gui, excluir=threading.get_ident()))
                self._fh.flush()

    def _escribir(self, texto: str) -> None:
        """Escribe ``texto`` en una línea propia: si el archivo quedó a mitad de línea (un volcado
        anterior cortado), antes va un salto, una sola vez, porque todo lo que escribe el vigía
        termina en salto (tarea 490). Se llama con el lock tomado."""
        if self._falta_salto:
            self._fh.write("\n")
            self._falta_salto = False
        self._fh.write(texto)

    def latir(self) -> None:
        try:
            with self._lock:
                ahora, ahora_despierto = self._reloj(), self._reloj_despierto()
                total = ahora - self._ultimo
                atraso = ahora_despierto - self._ultimo_despierto
                self._ultimo, self._ultimo_despierto = ahora, ahora_despierto
                self._volcado = False
                texto = describir_atraso(atraso, umbral_s=self._umbral_s, dormido_s=max(0.0, total - atraso))
                if texto is not None:
                    log.warning("Vigía: %s", texto)
                    if atraso >= self._umbral_s and self._fh is not None:
                        self._escribir(f"^^^ {datetime.now():%Y-%m-%d %H:%M:%S} — {texto}\n\n")
                        self._fh.flush()
        except Exception:
            log.exception("Vigía de la interfaz: falló un latido (la app sigue igual)")
