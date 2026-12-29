"""
Reusable PyQt worker base class.

Existing workers in the codebase (PriceWorker, DividendWorker, SignalWorker,
RsiScanWorker, ReportWorker, AnalysisWorker, …) all follow the same pattern:

  class FooWorker(QThread):
      result_ready = pyqtSignal(...)
      def __init__(self, args): ...
      def run(self): ... emit ...

…with each one re-implementing exception handling, cancellation, and
optional logging slightly differently. ``BaseWorker`` consolidates that.

Usage
-----
    from ui.workers import BaseWorker

    class MyWorker(BaseWorker):
        result_ready = pyqtSignal(dict)

        def __init__(self, tickers):
            super().__init__()
            self.tickers = tickers

        def do_work(self):
            return get_bulk_prices(self.tickers)   # raises ⇒ error signal

        def on_success(self, result):
            self.result_ready.emit(result)

Behaviour
---------
- ``do_work()`` is the only required override. Anything it returns is passed
  to ``on_success(result)`` (default no-op — subclasses emit their own
  typed signal there).
- Exceptions raised inside ``do_work()`` are caught: logged with stack
  trace, then re-broadcast via the ``error`` signal so the UI can display
  a message box / banner without each worker re-implementing try/except.
- ``cancel()`` flips ``is_cancelled()`` so long-running ``do_work`` loops
  can opt-in to early termination by polling it.
- ``started`` / ``finished`` are emitted around every run so callers can
  show / hide spinners centrally.
"""

from __future__ import annotations

import weakref
from typing import Any

from PyQt6 import sip
from PyQt6.QtCore import QThread, pyqtSignal

from config.logging_config import get_logger

log = get_logger(__name__)

# Tarea 330: todos los workers vivos, para que quien va a cerrar la DB pueda esperar a los que
# están corriendo. Un worker de alertas consultando mientras el teardown de los tests hacía
# `engine.dispose()` era un segfault intermitente del CI (exit 139). Débil: no los mantiene vivos.
_VIVOS: weakref.WeakSet = weakref.WeakSet()


def workers_corriendo() -> list:
    """Los ``BaseWorker`` cuyo hilo está corriendo ahora.

    Un worker con padre muere con él: Qt borra el objeto C++ y el de Python sigue en ``_VIVOS``
    hasta que lo junte el recolector. Ése ya no corre, y preguntarle levanta ``RuntimeError``
    (tarea 524).
    """
    return [w for w in list(_VIVOS) if not sip.isdeleted(w) and w.isRunning()]


def _es_cierre_de_la_app(exc: BaseException) -> bool:
    """¿Es el corte de ``_run_with_timeout`` al cerrar la app? (tarea 375). Import tardío:
    el módulo ya está cargado si el worker llegó a pedirle algo a Yahoo."""
    try:
        from data.yahoo_finance import CierreDeLaApp
    except Exception:
        return False
    return isinstance(exc, CierreDeLaApp)


class BaseWorker(QThread):
    """
    Common base class for QThread-based workers.

    Signals
    -------
    started      — emitted just before ``do_work()`` runs.
    finished     — emitted exactly once, after success or failure.
    error        — emitted on any exception in ``do_work()`` with (Exception).
    progress     — generic (int, str) for "65%" style updates if subclass uses it.
    """

    error = pyqtSignal(object)  # Exception
    progress = pyqtSignal(int, str)  # 0-100, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancelled: bool = False
        _VIVOS.add(self)

    # ── Cancellation ──────────────────────────────────────────────────────────
    def cancel(self) -> None:
        """Request cooperative cancellation. ``do_work`` must poll ``is_cancelled``."""
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    # ── Subclass interface ────────────────────────────────────────────────────
    def do_work(self) -> Any:
        """Override this. Return any object; raise on failure."""
        raise NotImplementedError("Subclasses must implement do_work()")

    def on_success(self, result: Any) -> None:
        """
        Called after ``do_work()`` returns. Default is a no-op so subclasses
        that emit their own typed result signals can override and pick the
        shape they want.
        """
        return None

    # ── Run loop ──────────────────────────────────────────────────────────────
    def run(self) -> None:
        cls_name = type(self).__name__
        try:
            log.debug("%s: starting", cls_name)
            result = self.do_work()
        except Exception as exc:
            if _es_cierre_de_la_app(exc):
                # Tarea 375: la app se está cerrando; _run_with_timeout ya lo avisó una vez.
                log.debug("%s: cortado por el cierre de la app", cls_name)
            else:
                log.exception("%s: error in do_work()", cls_name)
            try:
                self.error.emit(exc)
            except Exception:
                # Defensive: we never want a signal-emit failure to crash a thread.
                log.exception("%s: failed to emit error signal", cls_name)
            return
        try:
            self.on_success(result)
        except Exception:
            log.exception("%s: error in on_success()", cls_name)
        finally:
            log.debug("%s: finished", cls_name)
