"""
Background scheduler for paper-trading scans.

Independent triggers, all gated by user settings:

1. **Startup** (``paper_scan_on_startup``) — a single scan of every active
   account a few seconds after the app launches.

2. **Interval** (``paper_scheduler_enabled`` + ``paper_scan_interval_minutes``)
   — a QTimer ticks every N minutes; each tick scans every active account
   unless ``paper_market_hours_only`` is on and the market is closed.

3. **Daily cron** (``paper_daily_scan_enabled`` + ``paper_daily_scan_time_et``)
   — once the clock in US/Eastern passes a configured HH:MM (default
   ~5 min after NYSE close) we run a final scan of the day. Re-armed every
   calendar day.

4. **Weekly surprise rebuild** (``surprise_build_enabled``, default on;
   ``surprise_build_interval_days``, default 7) — T-CAT-5a. Rides the
   once-a-minute daily timer (and a one-shot just after launch): when
   ``build_due`` says the interval has elapsed since el último build,
   a background worker regenerates ``data/catalyst/surprise_profiles.json``
   from yfinance. Only runs while the app is open, so a missed week catches up
   on the next launch. This is the in-app alternative to a Task Scheduler job —
   see docs/roadmap_v3_2026-06-09.md.
   **Tarea 160:** la marca del último build sale del ``_meta.built_at`` del
   **artefacto** (``analysis.surprise_score.last_build_iso``), no de
   ``settings['surprise_last_build']``. Era el único estado que la app escribía
   en el settings de Chapa, y era una segunda fuente de verdad: un build corrido
   a mano movía el artefacto y no la marca.

5. **Daily catalyst refresh** (``catalyst_refresh_on_open``, default on) —
   harvest (T-CAT-1) + classify (T-CAT-2) in-process, primera vez que la app
   abre en el día. Es **el único** que corre el pipeline completo: desde el 2026-07-12 no hay ninguna tarea del Task Scheduler de Windows (se removieron al pasar todo in-app; verificado con `Get-ScheduledTask` el 2026-09-30, tarea 240),
   así que con la app cerrada no hay harvest ni classify. Idempotente (content_hash +
   UPDATE solo de filas NULL) y gated: corre a lo sumo una vez por día
   calendario y solo si ``refresh_due`` (sin harvest hoy, o backlog sin
   clasificar). Emite ``catalyst_refresh_completed`` para que la UI refresque
   la pestaña Noticias. **Tarea 353:** si el harvest sale con FUENTES CAIDAS, el día
   no queda hecho: se reintenta **una vez**, a los 30 min (``refresh_due`` también lo
   ve en el arranque siguiente, por ``harvest_estado.json``).

6. **Hourly catalyst harvest** (``catalyst_hourly_harvest_enabled``, default
   on; ``catalyst_hourly_harvest_minutes``, default 60, piso 15) — tarea 10,
   decisión de Chapa 2026-07-07: el harvest intradía es responsabilidad de la
   app (solo corre con la app abierta); el pipeline completo lo corre el
   refresh diario de arriba (el Task Scheduler que lo hacía ya no existe,
   tarea 240). Rides el tick por minuto del daily timer:
   durante RTH lanza un harvest-only (sin classify → sin GPU) cada N minutos.
   Caso motivador: TSLA 2026-07-06, noticia publicada 14:45 ET ingresada
   19:05 por el run único diario.

7. **Daily dashboard refresh** (``dashboard_refresh_enabled``, default on) —
   regenera el snapshot del artifact del dashboard vía
   ``scripts/refresh_dashboard.refresh_dashboard`` (lee ``finanzias.db`` e
   inyecta el ``const DATA`` del index.html). Decisión de Chapa 2026-07-12
   ("Ambos"): corre 1×/día calendario al abrir la app (gate por fecha) **y**
   además tras cada scan de la cuenta del dashboard mientras la app está
   abierta. Reemplaza la tarea del Windows Task Scheduler que lo corría a las
   8:00 — ahora solo con la app abierta. Puramente local (sin red); no-op
   silencioso si la DB o el artifact no existen en la máquina.

8. **Daily intraday-tape archive** (``price_tape_archive_enabled``, default on) —
   tarea 244. 1×/día calendario al abrir la app (y el tick diario pasada la
   medianoche) archiva a Parquet la cinta de ``price_cache`` más vieja que 7
   días, con el invariante de la 81: escribir → verificar → borrar.

9. **SPY long frame** — tareas 246/251. 1×/día chequea la edad del frame ``max``
   de SPY y lo baja de nuevo si tiene más de 90 días: el VS SPY lo empalma con el
   ``2y`` rodante para cubrir la cuenta desde su arranque. **No** toca el ``10y``,
   que es la serie de régimen del harness y la refresca ``refresh_cohort``. Desde la
   tarea 470 el mismo job baja el ``max`` de ``^IRX`` si tiene más de un día: es la
   tasa con que Home mide el interés de la caja, y Home la lee sólo del cache.

10. **Cloud sync** (``nube_sync_enabled``, default on) — tarea 356. Al arrancar y
    1×/día calendario baja de DynamoDB el consenso y las noticias que juntó la Lambda
    de la 355 (``data/nube_sync.py``). Sin el perfil ``[finanzias-lector]`` no lanza
    ningún worker y lo avisa una vez. El refresh diario (5) y el horario (6) **esperan**
    a que termine, para no escribir ``news_events`` a la vez.

Each scan runs on its own ``QThread`` so the UI stays responsive. Workers
are tracked per-account: if a previous scan for account X hasn't finished
yet, the scheduler skips a new one for X instead of piling them up.

Public interface
----------------
``PaperScheduler(parent)``
    Instantiate inside ``MainWindow``. Call ``start()`` once the rest of
    the UI is constructed and ``stop()`` from ``closeEvent``.

Signals
    ``scan_started(account_id: int)``
    ``scan_completed(result: ScanResult)``
    ``scan_failed(account_id: int, error: str)``

Methods
    ``scan_now(account_id: int | None = None)``  — manual trigger; ``None``
    scans all active accounts.
    ``reload_settings()``                         — re-read the interval and
    restart the timer (call when the user saves a new interval value).
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta
from datetime import time as dtime

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from config.logging_config import get_logger
from config.settings_manager import settings
from database.models import utcnow_naive
from paper_trading.scan_health import RachasDeScan

log = get_logger(__name__)


# ── Time-zone helpers (reuse the same logic as yahoo_finance.is_market_open) ─


def _now_et() -> datetime:
    """La hora de Nueva York, o UTC si la zona no resuelve — **avisando** (tarea 104).

    El fallback a UTC no es cosmético: de acá sale el disparo del **scan diario**
    (`paper_daily_scan_time_et`, default 16:05 = después del cierre). Con UTC, esas
    16:05 caen **12:05 ET** — el scan se dispara en pleno mercado y, como
    `_last_daily_run` marca el día como hecho, **el de las 16:05 ET ya no corre**.
    Antes eso pasaba en silencio: un `except Exception: return utcnow_naive()` sin
    una línea de log.

    La resolución (y el aviso) viven en `market_timezone`, compartida con
    `is_market_open` — que es lo que el comentario de arriba decía y no era.
    """
    from data.yahoo_finance import market_timezone

    tz = market_timezone()
    if tz is None:
        return utcnow_naive()
    return datetime.now(tz)


def _parse_hhmm(raw: str, default: tuple[int, int] = (16, 5)) -> tuple[int, int]:
    """Parse HH:MM. Returns defaults on any parse error."""
    try:
        h_str, m_str = raw.strip().split(":")
        h = max(0, min(23, int(h_str)))
        m = max(0, min(59, int(m_str)))
        return h, m
    except Exception:
        return default


def _is_market_open_now() -> bool:
    """Thin wrapper that never raises."""
    try:
        from data.yahoo_finance import is_market_open

        open_, _ = is_market_open()
        return bool(open_)
    except Exception:
        return False


# ── Worker thread ─────────────────────────────────────────────────────────────


# Lo que emite el worker cuando ``run_scan`` devuelve ``None``: no es una falla del scan
# (la cuenta se pausó o no existe) y no abre una racha (tarea 263).
CUENTA_INACTIVA = "Cuenta inactiva o no encontrada."

# Hook para los tests; ``None`` → ``integrations.slack.default_notifier``.
_scan_alert_notifier = None


def _avisar_salud(texto: str) -> None:
    """Slack de salud del scan (tarea 263). Mismo gate que el outage de Yahoo
    (``slack_data_outage_enabled``): los dos son «el sistema dejó de ver». Fail-open."""
    if not texto:
        return
    try:
        if not bool(settings.get("slack_data_outage_enabled", True)):
            return
        from integrations.slack import default_notifier

        (_scan_alert_notifier or default_notifier)(texto)
    except Exception:
        log.debug("Slack de salud del scan falló (fail-open)", exc_info=True)


class PaperScanWorker(QThread):
    """Runs a single ``run_scan(account_id)`` on a background thread."""

    scan_completed = pyqtSignal(object)  # ScanResult
    scan_failed = pyqtSignal(int, str)  # (account_id, error message)

    def __init__(self, account_id: int, parent=None):
        super().__init__(parent)
        self.account_id = int(account_id)

    def run(self):
        try:
            from paper_trading.engine import run_scan

            result = run_scan(self.account_id)
            if result is None:
                self.scan_failed.emit(self.account_id, CUENTA_INACTIVA)
            else:
                self.scan_completed.emit(result)
        except Exception as e:
            # Tarea 263: esto antes sólo se emitía, y la UI lo mostraba 10 s. El traceback
            # tiene que quedar en el log: es lo único que permite saber POR QUÉ.
            log.exception("run_scan falló para la cuenta %d", self.account_id)
            self.scan_failed.emit(self.account_id, f"{type(e).__name__}: {e}")


class SurpriseBuildWorker(QThread):
    """Rebuild the T-CAT-5a surprise profiles JSON on a background thread.

    Network-bound (yfinance ``get_earnings_dates`` per ticker), so it runs off
    the UI thread. Read-only on the DB (only resolves the account universe).
    Emits ``build_completed(result_dict)`` on success or ``build_failed(error)``.
    """

    build_completed = pyqtSignal(object)  # result dict from run_build
    build_failed = pyqtSignal(str)

    def __init__(self, account_id: int, limit: int = 16, parent=None):
        super().__init__(parent)
        self.account_id = int(account_id)
        self.limit = int(limit)

    def run(self):
        try:
            from scripts.build_surprise_profiles import run_build

            res = run_build(account_id=self.account_id, limit=self.limit)
            self.build_completed.emit(res)
        except Exception as e:
            self.build_failed.emit(f"{type(e).__name__}: {e}")


class CatalystRefreshWorker(QThread):
    """Run the daily news pipeline (harvest + classify) off the UI thread.

    Network + LLM bound (yfinance/EDGAR fetch, luego qwen via Ollama por cada
    headline nueva), puede tardar varios minutos — por eso QThread. Escrituras
    DB idempotentes (las mismas de los scripts del .bat nocturno).
    Emits ``refresh_completed(result_dict)`` or ``refresh_failed(error)``.

    Tarea 409: emite ``classify_progress(hechos, total, fallbacks)`` en cada checkpoint, y
    ``pedir_detener()`` (thread-safe) corta el classify guardando lo hecho; el resultado
    trae ``detenido=True`` si terminó así.

    Tarea 406: ``cosechando()`` dice si está en la fase del harvest. El harvest horario espera
    sólo a esa fase: el classify (horas, con la cola larga) ya no lo apaga.
    """

    refresh_completed = pyqtSignal(object)  # {"harvest_rc", "classify_rc", "detenido"}
    refresh_failed = pyqtSignal(str)
    classify_progress = pyqtSignal(int, int, int)  # hechos, total, caídas a la heurística

    def __init__(self, parent=None, *, harvest: bool = True):
        super().__init__(parent)
        self._detener = threading.Event()
        self._harvest = harvest  # False = «Reanudar»: sólo clasifica lo pendiente
        # Se marca con el primer aviso del classify, que llega al arrancar su fase (tarea 406).
        self._clasificando = threading.Event()
        if not harvest:
            self._clasificando.set()

    def pedir_detener(self) -> None:
        self._detener.set()

    def detener_pedido(self) -> bool:
        return self._detener.is_set()

    def cosechando(self) -> bool:
        """¿Está corriendo y todavía en el harvest (no en el classify)? (tarea 406)."""
        return self.isRunning() and not self._clasificando.is_set()

    def _progreso(self, hechos: int, total: int, fallbacks: int) -> None:
        self._clasificando.set()
        self.classify_progress.emit(hechos, total, fallbacks)

    def run(self):
        try:
            from analysis.news_digest import run_catalyst_refresh

            res = run_catalyst_refresh(
                progreso=self._progreso,
                detener=self._detener.is_set,
                harvest=self._harvest,
            )
            res["detenido"] = self.detener_pedido()
            self.refresh_completed.emit(res)
        except Exception as e:
            self.refresh_failed.emit(f"{type(e).__name__}: {e}")


def hourly_harvest_due(
    *,
    enabled: bool,
    now: datetime,
    last: datetime | None,
    interval_min: int,
    hourly_worker_running: bool,
    daily_worker_running: bool,
    market_open: bool,
) -> bool:
    """Decisión pura del harvest horario (tarea 10) — testeable offline.

    Gates: flag → intervalo transcurrido → sin worker horario vivo → sin
    refresh diario **cosechando** (dos harvesters concurrentes solo suman contención de
    SQLite) → mercado abierto.

    ``daily_worker_running`` es el harvest del refresh diario, **no** el refresh entero
    (tarea 406): el llamador pasaba el worker vivo, y con la cola de 14.154 noticias del
    2026-11-05 el classify lo tenía vivo ~11 h, así que no entraba ninguna noticia en toda la
    rueda. El classify no compite con el harvest: lee sus candidatas al arrancar y escribe en
    transacciones cortas (la 409).
    """
    if not enabled:
        return False
    interval_min = max(15, int(interval_min))
    if last is not None and (now - last).total_seconds() < interval_min * 60:
        return False
    if hourly_worker_running or daily_worker_running:
        return False
    return bool(market_open)


# Cuánto espera el rebuild de surprise después de un intento FALLIDO (tarea 197).
#
# El número sale del incidente, no de la intuición. Del 2026-09-10 17:58 al 2026-09-11
# 11:41 —**17,7 h**— el log vivo tiene **390** `surprise rebuild starting` y **389**
# fallos, uno por minuto, cada uno pegándole a yfinance. Con 6 h eso habrían sido **3**
# intentos en vez de 389. La cota de arriba la pone la cadencia normal, que es
# **semanal** (`DEFAULT_BUILD_INTERVAL_DAYS`): el backoff tiene que ser mucho más chico
# que eso para que una falla transitoria se recupere el mismo día y no dentro de una
# semana. 6 h cae con holgura entre los dos límites — 360× el tick y 1/28 de la cadencia.
_SURPRISE_RETRY_HOURS = 6


def surprise_build_due(
    *,
    enabled: bool,
    worker_running: bool,
    now: datetime,
    retry_after: datetime | None,
) -> bool:
    """Los gates **baratos** del rebuild de surprise — puros y testeables offline (197).

    Devuelve si corresponde siquiera *consultar* la cadencia. Se queda afuera a
    propósito el gate de cadencia (`build_due` sobre `last_build_iso()`), que **lee el
    artefacto de disco**: es el caro, y separarlo es lo que hace que los otros tres se
    puedan evaluar sin tocar nada. El llamador los encadena en ese orden.

    **El gate nuevo es `retry_after`, y es el defecto entero de la tarea 197.** La
    cadencia sale del `_meta.built_at` del artefacto (tarea 160) y ese sello lo escribe
    **sólo un build exitoso**. O sea que un build que falla no deja ninguna marca,
    `build_due` sigue devolviendo `True`, y como el "tick diario" del scheduler en
    realidad dispara **cada minuto** (``_DAILY_CHECK_MS = 60_000``), el reintento es por
    minuto y no por día. Medido en el log vivo: 389 fallos seguidos en 17,7 h.

    **Por qué un sello aparte y no el patrón de los otros tres jobs.** El refresh de
    catalysts, el dashboard y el harvest horario estampan **al lanzar, aunque falle**, y
    cada uno lo dice en su docstring — o sea que el problema era conocido y el de
    surprise es el único de los cuatro que quedó afuera. Pero copiarles el sello acá
    rompería la cadencia: la suya es *«una vez por día calendario»* y la de surprise es
    *«cada N días, según el artefacto»*, que es justo lo que la 160 sacó del settings a
    propósito. Por eso el sello del intento **no reemplaza** a `build_due`: sólo lo
    pospone tras una falla, y un éxito lo borra.
    """
    if not enabled:
        return False
    if worker_running:
        return False
    return not (retry_after is not None and now < retry_after)


class CatalystHarvestWorker(QThread):
    """Run the harvest-only news pipeline off the UI thread (tarea 10).

    Network-bound (yfinance/EDGAR/finnhub), sin classify → sin GPU. Escrituras
    DB idempotentes (dedup por canonical URL en el harvester). Emits
    ``harvest_completed(result_dict)`` or ``harvest_failed(error)``.
    """

    harvest_completed = pyqtSignal(object)  # {"harvest_rc": int}
    harvest_failed = pyqtSignal(str)

    def run(self):
        try:
            from analysis.news_digest import run_catalyst_harvest_only

            res = run_catalyst_harvest_only()
            self.harvest_completed.emit(res)
        except Exception as e:
            self.harvest_failed.emit(f"{type(e).__name__}: {e}")


def price_tape_archive_due(*, enabled: bool, today: date, last: date | None, worker_running: bool) -> bool:
    """¿Toca archivar la cinta intradía de ``price_cache``? (tarea 244) — pura, testeable offline.

    Una vez por día calendario, la primera vez que la app lo chequea. El día se estampa
    **antes** de lanzar, así que un fallo reintenta al día siguiente y no en cada tick por
    minuto: el archivador no borra nada que no haya verificado en el Parquet, así que un
    fallo no pierde datos, sólo posterga el archivo.
    """
    if not enabled or worker_running:
        return False
    return last != today


class PriceTapeArchiveWorker(QThread):
    """Archiva la cinta intradía de ``price_cache`` a Parquet fuera del UI thread (tarea 244).

    La tarea 81 decidió **archivar, no podar** —es la única serie intradía del proyecto— pero
    dejó el archivador como script manual, y corrió una sola vez: el 2026-09-02. Para el
    2026-09-30 la tabla había vuelto a ~200k filas sin archivar. Esto lo corre 1×/día con el
    mismo invariante del script: **escribir → releer los ids → recién ahí borrar**.
    Emits ``archive_completed(resumen)`` or ``archive_failed(error)``.
    """

    archive_completed = pyqtSignal(object)  # dict de archivar()
    archive_failed = pyqtSignal(str)

    def run(self):
        try:
            from database import models
            from scripts.archive_price_cache import DEFAULT_KEEP_DAYS, archivar

            # La ruta se lee al correr, no al importar: es la que `FINANZIAS_DB_PATH`
            # redirige (tarea 108), y en la suite apunta a la DB temporal.
            self.archive_completed.emit(archivar(models.DB_PATH, DEFAULT_KEEP_DAYS))
        except Exception as e:
            self.archive_failed.emit(f"{type(e).__name__}: {e}")


def nube_sync_due(*, enabled: bool, today: date, last: date | None, worker_running: bool) -> bool:
    """¿Toca bajar lo de la nube? (tarea 356) — pura, testeable offline.

    Al arrancar y una vez por día calendario (UTC): la Lambda escribe a las 17:30–17:46 de
    Nueva York, así que con la app abierta de corrido lo del día entra pasada la medianoche
    UTC. El día se estampa antes de lanzar; un corte no pierde nada, porque el cursor queda
    en el último día completo y el próximo arranque sigue desde ahí.
    """
    if not enabled or worker_running:
        return False
    return last != today


class NubeSyncWorker(QThread):
    """Baja de DynamoDB lo que juntó la Lambda y lo inserta, fuera del UI thread (tarea 356).

    Sale a la red (``Query`` sin transacción abierta) y escribe una transacción corta por
    día. Emits ``sync_completed(ResumenSync)``; ``sincronizar`` no lanza.
    """

    sync_completed = pyqtSignal(object)

    def run(self):
        from data.nube_sync import ResumenSync, sincronizar

        try:
            self.sync_completed.emit(sincronizar())
        except Exception as e:  # sincronizar no lanza; esto es por si el import falla
            log.exception("nube sync: crashed")
            self.sync_completed.emit(ResumenSync(corrio=False, motivo=f"{type(e).__name__}: {e}"))


class BenchmarkLargoWorker(QThread):
    """Mantiene vivo el frame ``max`` de SPY que empalma el VS SPY (tareas 246/251). Sale a la red.

    Emits ``refresh_completed(dict)`` or ``refresh_failed(error)``.
    """

    refresh_completed = pyqtSignal(object)
    refresh_failed = pyqtSignal(str)

    def run(self):
        try:
            from data.historical_series import refrescar_benchmark_largo

            hoy = utcnow_naive().date().isoformat()
            res = refrescar_benchmark_largo(hoy=hoy)
            # Tarea 470: la tasa con que Home mide el interés de la caja. Que falle no tumba a SPY.
            try:
                from analysis.interes_de_caja import TASA_MAX_EDAD_DIAS, TICKER_TASA

                res["tasa"] = refrescar_benchmark_largo(
                    TICKER_TASA, hoy=hoy, max_edad_dias=TASA_MAX_EDAD_DIAS
                )
            except Exception as e:
                res["tasa"] = {"refrescado": False, "error": f"{type(e).__name__}: {e}"}
            self.refresh_completed.emit(res)
        except Exception as e:
            self.refresh_failed.emit(f"{type(e).__name__}: {e}")


class DashboardRefreshWorker(QThread):
    """Regenera el snapshot del dashboard fuera del UI thread (trigger 7).

    Puramente local: lee ``finanzias.db`` e inyecta ``const DATA`` en el
    index.html del artifact (sin red). Va en ``QThread`` igual para no bloquear
    la UI mientras ``build_payload`` arma el snapshot. ``refresh_dashboard`` no
    lanza por condiciones esperables (devuelve ``{"ok": False, ...}``). Emits
    ``refresh_completed(result_dict)`` or ``refresh_failed(error)``.
    """

    refresh_completed = pyqtSignal(object)  # dict de refresh_dashboard
    refresh_failed = pyqtSignal(str)

    def __init__(self, account_id: int, parent=None):
        super().__init__(parent)
        self.account_id = int(account_id)

    def run(self):
        try:
            from scripts.refresh_dashboard import refresh_dashboard

            res = refresh_dashboard(account_id=self.account_id)
            self.refresh_completed.emit(res)
        except Exception as e:
            self.refresh_failed.emit(f"{type(e).__name__}: {e}")


# ── Scheduler ─────────────────────────────────────────────────────────────────


class PaperScheduler(QObject):
    """Orchestrates the three scan triggers and dispatches worker threads."""

    scan_started = pyqtSignal(int)  # account_id
    scan_completed = pyqtSignal(object)  # ScanResult
    scan_failed = pyqtSignal(int, str)  # account_id, error

    # Daily catalyst refresh (trigger 5)
    catalyst_refresh_started = pyqtSignal()
    catalyst_refresh_completed = pyqtSignal(object)  # result dict
    catalyst_refresh_failed = pyqtSignal(str)
    catalyst_classify_progress = pyqtSignal(int, int, int)  # tarea 409: hechos, total, fallbacks

    # Sincronización con la nube (tarea 356): un ResumenSync por corrida, y uno por el
    # aviso de «no disponible» (una vez por proceso).
    nube_sync_completed = pyqtSignal(object)

    # How often the daily-cron timer ticks to check the wall clock (ms).
    _DAILY_CHECK_MS = 60_000  # every minute
    # Delay between app start and the startup scan, to let the UI finish loading.
    _STARTUP_DELAY_MS = 3_000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: dict[int, PaperScanWorker] = {}

        self._interval_timer = QTimer(self)
        self._interval_timer.timeout.connect(self._on_interval_tick)

        self._daily_timer = QTimer(self)
        self._daily_timer.setInterval(self._DAILY_CHECK_MS)
        self._daily_timer.timeout.connect(self._on_daily_tick)

        self._last_daily_run: date | None = None
        self._started: bool = False

        # T-CAT-5a weekly surprise-profile rebuild (in-app, single worker).
        self._surprise_worker: SurpriseBuildWorker | None = None
        # Backoff tras un intento FALLIDO (tarea 197). `None` = sin falla pendiente.
        # Vive en memoria a propósito: la cadencia normal es del artefacto (tarea 160) y
        # esto es sólo una pausa, así que reabrir la app reintenta — que es exactamente
        # lo que desatascó el incidente del 2026-09-10.
        self._surprise_retry_after: datetime | None = None

        # Daily catalyst refresh (in-app, single worker, once per calendar day).
        self._catalyst_worker: CatalystRefreshWorker | None = None
        self._last_catalyst_refresh: date | None = None
        # Tarea 353: un harvest con FUENTES CAIDAS se reintenta una vez, no antes de esto.
        self._catalyst_retry_after: datetime | None = None

        # Hourly harvest-only refresh durante RTH (tarea 10) — solo con la app
        # abierta, por decisión de Chapa 2026-07-07. (Decía que Windows corría el
        # pipeline completo de las 15:00: esa tarea ya no existe, tarea 240/244.)
        self._hourly_harvest_worker: CatalystHarvestWorker | None = None
        self._last_hourly_harvest: datetime | None = None

        # Daily dashboard refresh (trigger 7) — in-app, single worker. "Ambos"
        # (Chapa 2026-07-12): 1×/día al abrir (gate por fecha) + tras cada scan
        # de la cuenta del dashboard. Reemplaza la tarea del Task Scheduler.
        self._dashboard_worker: DashboardRefreshWorker | None = None
        self._last_dashboard_refresh: date | None = None

        # Archivo diario de la cinta intradía de price_cache (tarea 244).
        self._tape_worker: PriceTapeArchiveWorker | None = None
        self._last_tape_archive: date | None = None

        # Frame largo de SPY para el empalme del VS SPY (tarea 246): chequeo 1×/día.
        self._bench_worker: BenchmarkLargoWorker | None = None
        self._last_bench_check: date | None = None

        # Bajar lo que juntó la nube (tarea 356): al arrancar y 1×/día.
        self._nube_worker: NubeSyncWorker | None = None
        self._last_nube_sync: date | None = None

        # Tarea 263: rachas de scans fallidos por cuenta, para avisar una vez por racha.
        # Acá había un heartbeat (`_last_scan_at`) que alimentaba un `status()` con
        # `stale_accounts`, y ese `status()` no tenía NINGÚN llamador: un vigilante que no
        # vigilaba. Se sacó en vez de cablearse porque, como estaba, habría dado una falsa
        # alarma cada noche (sin mercado no hay scans, y eso es lo normal).
        self._rachas = RachasDeScan()

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start all enabled triggers. Safe to call twice."""
        if self._started:
            return
        self._started = True

        # Reconciliation: expire any pending orders that survived a previous
        # crash / unclean shutdown. Fast (a single SQL update per account)
        # so it's safe to do synchronously before starting the timers.
        self._reconcile_all_active()

        # Startup scan — delayed so the UI has time to paint.
        if settings.get("paper_scan_on_startup", True):
            QTimer.singleShot(self._STARTUP_DELAY_MS, self._scan_all_active)

        # Interval trigger.
        if settings.get("paper_scheduler_enabled", True):
            self._interval_timer.start(self._interval_ms())

        # Daily cron trigger.
        if settings.get("paper_daily_scan_enabled", True):
            self._daily_timer.start()

        # T-CAT-5a weekly surprise rebuild — check shortly after launch so the
        # UI has painted; the daily tick re-checks once a day thereafter.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_build_surprise)

        # Lo de la nube (tarea 356) ANTES que el refresh de catalysts: el refresh espera a
        # que termine (ver `_nube_corriendo`) para no escribir `news_events` a la vez, y
        # así además dedupea contra lo que bajó la nube en vez de al revés.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_sync_nube)

        # Daily catalyst refresh — primera apertura del día; el tick diario
        # re-chequea por si la app queda abierta pasada la medianoche.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_refresh_catalysts)

        # Daily dashboard refresh — snapshot fresco del artifact al abrir; el
        # tick diario re-chequea pasada la medianoche y cada scan lo re-dispara.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_refresh_dashboard)

        # Archivo de la cinta intradía (tarea 244) — primera apertura del día; el
        # tick diario re-chequea pasada la medianoche.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_archive_price_tape)

        # Frame largo de SPY (tarea 246): 1×/día chequea su edad; baja de nuevo cada ~90 días.
        QTimer.singleShot(self._STARTUP_DELAY_MS, self._maybe_refresh_benchmark_largo)

    def stop(self) -> None:
        """Stop all timers and wait briefly for any running worker."""
        self._interval_timer.stop()
        self._daily_timer.stop()
        for w in list(self._workers.values()):
            w.wait(2_000)  # wait up to 2s per worker
        self._workers.clear()
        if self._surprise_worker is not None:
            self._surprise_worker.wait(2_000)
            self._surprise_worker = None
        if self._catalyst_worker is not None:
            # Tarea 409: cortar en orden para que guarde el checkpoint en curso. Lo normal es
            # una fila de qwen (~3 s); el techo cubre una fila lenta sin colgar el cierre.
            self._catalyst_worker.pedir_detener()
            self._catalyst_worker.wait(self._CATALYST_STOP_WAIT_MS)
            self._catalyst_worker = None
        if self._hourly_harvest_worker is not None:
            self._hourly_harvest_worker.wait(2_000)
            self._hourly_harvest_worker = None
        if self._dashboard_worker is not None:
            self._dashboard_worker.wait(2_000)
            self._dashboard_worker = None
        if self._tape_worker is not None:
            self._tape_worker.wait(2_000)
            self._tape_worker = None
        if self._bench_worker is not None:
            self._bench_worker.wait(2_000)
            self._bench_worker = None
        if self._nube_worker is not None:
            self._nube_worker.wait(2_000)
            self._nube_worker = None
        self._started = False

    def reload_settings(self) -> None:
        """Call this from SettingsTab after the user changes interval/enable flags."""
        was_running = self._interval_timer.isActive()
        self._interval_timer.stop()
        if settings.get("paper_scheduler_enabled", True):
            self._interval_timer.start(self._interval_ms())
        elif was_running:
            pass  # already stopped above

        if settings.get("paper_daily_scan_enabled", True):
            if not self._daily_timer.isActive():
                self._daily_timer.start()
        else:
            self._daily_timer.stop()

    # ── Manual trigger ────────────────────────────────────────────────────────

    def scan_now(self, account_id: int | None = None) -> None:
        """Fire a scan immediately. ``None`` scans every active account."""
        if account_id is None:
            self._scan_all_active()
        else:
            self._launch_scan(int(account_id))

    # ── Trigger handlers ──────────────────────────────────────────────────────

    def _on_interval_tick(self) -> None:
        if not settings.get("paper_scheduler_enabled", True):
            return
        if settings.get("paper_market_hours_only", True) and not _is_market_open_now():
            return
        self._scan_all_active()

    def _on_daily_tick(self) -> None:
        # Weekly surprise rebuild rides the once-a-minute daily timer; build_due
        # short-circuits cheaply until the interval has elapsed.
        self._maybe_build_surprise()

        # Nube (tarea 356): 1×/día, no-op el resto del día. Antes que el refresh, que la espera.
        self._maybe_sync_nube()

        # Catalyst refresh: cubre el caso "app abierta pasada la medianoche".
        # El gate por día calendario hace que esto sea un no-op el resto del día.
        self._maybe_refresh_catalysts()

        # Harvest horario durante RTH (tarea 10): no-op fuera de mercado o si
        # todavía no pasó el intervalo.
        self._maybe_hourly_harvest()

        # Dashboard: garantiza el refresh 1×/día aunque la app quede abierta
        # pasada la medianoche (no-op el resto del día por el gate por fecha).
        self._maybe_refresh_dashboard()

        # Cinta intradía (tarea 244): 1×/día, no-op el resto del día.
        self._maybe_archive_price_tape()

        # Frame largo de SPY (tarea 246): 1×/día, no-op el resto del día.
        self._maybe_refresh_benchmark_largo()

        if not settings.get("paper_daily_scan_enabled", True):
            return
        now_et = _now_et()
        # Skip weekends entirely.
        if now_et.weekday() >= 5:
            return

        h, m = _parse_hhmm(settings.get("paper_daily_scan_time_et", "16:05"))
        target = dtime(hour=h, minute=m)
        current = dtime(hour=now_et.hour, minute=now_et.minute)
        if current < target:
            return
        today = now_et.date()
        if self._last_daily_run == today:
            return
        self._last_daily_run = today
        self._scan_all_active()

    # ── Dispatch ──────────────────────────────────────────────────────────────

    def _scan_all_active(self) -> None:
        try:
            from paper_trading.account import list_accounts

            accts = list_accounts(active_only=True)
        except Exception:
            # DB not ready, or sqlalchemy error — stay quiet.
            log.exception("list_accounts failed")
            return
        for a in accts:
            self._launch_scan(int(a.id))

    def _reconcile_all_active(self) -> None:
        """
        Expire orphaned ``pending`` orders for every active account at
        startup. Without this, a crash between order generation and the
        next scan leaves pending orders dangling forever.
        """
        try:
            from paper_trading.account import list_accounts
            from paper_trading.engine import reconcile_account

            for a in list_accounts(active_only=True):
                try:
                    n = reconcile_account(int(a.id))
                    if n:
                        log.info("reconciled %d stale pending orders for account %s", n, a.id)
                except Exception:
                    log.exception("reconcile failed for account %s", a.id)
        except Exception:
            log.exception("reconcile_all_active failed")

    def _launch_scan(self, account_id: int) -> None:
        existing = self._workers.get(account_id)
        if existing is not None and existing.isRunning():
            return  # previous scan for this account still in flight
        worker = PaperScanWorker(account_id, parent=self)
        worker.scan_completed.connect(self._on_scan_completed)
        worker.scan_failed.connect(self._on_scan_failed)
        worker.finished.connect(lambda aid=account_id: self._reap_worker(aid))
        self._workers[account_id] = worker
        self.scan_started.emit(account_id)
        worker.start()

    def _on_scan_completed(self, result) -> None:
        """Close a failure streak if any (tarea 263), refresh the dashboard, then forward the result."""
        try:
            aid = int(getattr(result, "account_id", 0)) or 0
        except (TypeError, ValueError):
            aid = 0
        # Tarea 263: el primer scan completo después de una racha de fallas avisa que volvió.
        cerro = self._rachas.exito(aid) if aid else None
        if cerro is not None:
            n, minutos = cerro
            log.warning("Scan de la cuenta %d volvió tras %d falla(s) en ~%.0f min", aid, n, minutos)
            from integrations.slack import format_scan_failure_message

            _avisar_salud(
                format_scan_failure_message(
                    "recovered", account=self._nombre_cuenta(aid), n=n, minutes=minutos
                )
            )
        # Dashboard "Ambos": tras cada scan de la cuenta del dashboard re-genera
        # el snapshot (ungated; el path 1×/día vive en _maybe_refresh_dashboard).
        if aid and aid == self._dashboard_account_id():
            try:
                self._refresh_dashboard_now()
            except Exception:
                log.exception("post-scan dashboard refresh failed")
        self.scan_completed.emit(result)

    def _on_scan_failed(self, account_id: int, error: str) -> None:
        """Tarea 263: una falla abre (o sigue) la racha; sólo la primera avisa por Slack."""
        if error != CUENTA_INACTIVA:
            n_previas = self._rachas.en_falla(account_id)
            if self._rachas.fallo(account_id):
                from integrations.slack import format_scan_failure_message

                _avisar_salud(
                    format_scan_failure_message(
                        "open", account=self._nombre_cuenta(account_id), n=1, minutes=0.0, error=error
                    )
                )
            else:
                log.error(
                    "Scan de la cuenta %d sigue fallando (%d seguidas): %s", account_id, n_previas + 1, error
                )
        self.scan_failed.emit(account_id, error)

    @staticmethod
    def _nombre_cuenta(account_id: int) -> str:
        try:
            from paper_trading.account import get_account

            acct = get_account(account_id)
            return f"{acct.name} (#{account_id})" if acct is not None else f"la cuenta #{account_id}"
        except Exception:
            return f"la cuenta #{account_id}"

    def _reap_worker(self, account_id: int) -> None:
        w = self._workers.pop(account_id, None)
        if w is not None:
            w.deleteLater()

    # ── T-CAT-5a weekly surprise rebuild ───────────────────────────────────────

    def _maybe_build_surprise(self) -> None:
        """Launch a surprise-profile rebuild iff enabled and the weekly interval
        has elapsed. Cheap and idempotent: ``build_due`` short-circuits until due,
        and a still-running worker blocks a second launch.

        **Tarea 197 — y el comentario que había acá abajo decía algo falso.** Decía que
        *«un build fallido reintenta en el próximo tick diario»*, y el tick **no es
        diario**: ``_DAILY_CHECK_MS = 60_000``, o sea que dispara cada minuto y el
        reintento era por minuto. Los gates baratos —flag, worker vivo y el backoff
        nuevo— viven en ``surprise_build_due``, que es pura; el de cadencia queda acá
        abajo porque lee el artefacto de disco.
        """
        if not surprise_build_due(
            enabled=bool(settings.get("surprise_build_enabled", True)),
            worker_running=(self._surprise_worker is not None and self._surprise_worker.isRunning()),
            now=utcnow_naive(),
            retry_after=self._surprise_retry_after,
        ):
            return
        try:
            from analysis.surprise_score import (
                DEFAULT_BUILD_INTERVAL_DAYS,
                build_due,
                last_build_iso,
            )

            # T160: el intervalo sale del SCHEMA (declarado, con el mismo valor que el
            # fallback inline que había acá) y la marca del último build sale del
            # **artefacto**, no del settings. Ver `last_build_iso`.
            interval = int(settings.get("surprise_build_interval_days", DEFAULT_BUILD_INTERVAL_DAYS))
            if not build_due(last_build_iso(), utcnow_naive(), interval):
                return
        except Exception:
            # Este camino tambien loopeaba por minuto, y era el del incidente: el
            # `ImportError` del 2026-09-10 lo levantaba el worker, pero un import roto
            # **aca** tiene exactamente la misma forma y ningun sello lo frenaba. El
            # backoff se arma igual que tras una falla del worker — un chequeo que no se
            # puede evaluar no es distinto de un build que no se puede hacer.
            log.exception("surprise build_due check failed")
            self._posponer_surprise()
            return
        self._launch_surprise_build()

    def _launch_surprise_build(self) -> None:
        # T70: se resuelve contra `is_active`. El literal `1` de antes hacía que el
        # rebuild corriera sobre la cuenta pausada — `surprise_profiles.json` tenía
        # 52 tickers en vez de los 128 del universo vivo.
        account_id = self._job_account_id("surprise_build_account_id")
        if account_id is None:
            return
        worker = SurpriseBuildWorker(account_id, parent=self)
        worker.build_completed.connect(self._on_surprise_completed)
        worker.build_failed.connect(self._on_surprise_failed)
        worker.finished.connect(self._reap_surprise_worker)
        self._surprise_worker = worker
        log.info("surprise rebuild starting (account %s)", account_id)
        worker.start()

    def _on_surprise_completed(self, res) -> None:
        # T160: acá se estampaba `settings.set("surprise_last_build", …)`. Ya no hace
        # falta —y era el único estado que la app escribía en el settings de Chapa—:
        # `run_build` deja su propio `_meta.built_at` adentro del artefacto, que es lo
        # que ahora lee la cadencia. Se sigue estampando **sólo en éxito** por la misma
        # razón que antes, pero ahora eso es una propiedad de quién escribe el archivo,
        # no una segunda marca.
        #
        # **Corrección (tarea 197):** acá decía que *«un build fallido reintenta en el
        # próximo tick diario»*, y el tick **no es diario** — ``_DAILY_CHECK_MS`` es de
        # 60 s. Reintentaba por minuto: 389 fallos seguidos en 17,7 h el 2026-09-10. El
        # éxito ahora además **borra** el backoff, que es lo que devuelve la cadencia
        # normal después de una racha de fallas.
        self._surprise_retry_after = None
        log.info(
            "surprise rebuild done: %s (%s/%s usable quarters≥min)",
            res.get("out"),
            res.get("n_usable"),
            res.get("n_tickers"),
        )

    def _posponer_surprise(self) -> None:
        """Arma el backoff tras un intento fallido (tarea 197)."""
        self._surprise_retry_after = utcnow_naive() + timedelta(hours=_SURPRISE_RETRY_HOURS)

    def _on_surprise_failed(self, err: str) -> None:
        # El mensaje decia *«will retry next tick»* y el tick es de un minuto, asi que
        # describia el defecto como si fuera el diseno. Ahora dice **cuando**, que es lo
        # que un log sirve para contestar: 389 lineas identicas no dejaban saberlo.
        self._posponer_surprise()
        log.warning(
            "surprise rebuild failed (reintenta no antes de %s, backoff de %sh): %s",
            self._surprise_retry_after,
            _SURPRISE_RETRY_HOURS,
            err,
        )

    def _reap_surprise_worker(self) -> None:
        w = self._surprise_worker
        self._surprise_worker = None
        if w is not None:
            w.deleteLater()

    # ── Daily catalyst refresh (trigger 5) ─────────────────────────────────────

    def _maybe_refresh_catalysts(self) -> None:
        """Launch harvest+classify iff enabled, not yet run today, and due.

        Gates en orden de costo: flag → once-per-day → worker vivo → refresh_due
        (2 queries chicas e indexadas). Se estampa el día aunque falle, para no
        loopear contra un backend roto; el próximo arranque de la app reintenta.
        """
        if not settings.get("catalyst_refresh_on_open", True):
            return
        today = utcnow_naive().date()
        if self._last_catalyst_refresh == today:
            return
        if self._catalyst_worker is not None and self._catalyst_worker.isRunning():
            return
        if self._nube_corriendo():
            # Sin estampar el día: el tick por minuto lo relanza cuando la nube termine.
            return
        if self._catalyst_retry_after is not None and utcnow_naive() < self._catalyst_retry_after:
            return
        try:
            from analysis.news_digest import refresh_due

            if not refresh_due():
                # Nada que hacer (ya cosechado hoy y sin backlog) — estampar
                # para que el tick por minuto no re-consulte el resto del día.
                self._last_catalyst_refresh = today
                return
        except Exception:
            log.exception("catalyst refresh_due check failed")
            return
        self._last_catalyst_refresh = today
        self._launch_catalyst_refresh()

    def _programar_reintento_si_degradado(self) -> None:
        """Si el harvest de hoy salió con FUENTES CAIDAS y queda el reintento, des-estampa el
        día para que el tick lo relance en ``_CATALYST_RETRY_MIN`` minutos (tarea 353)."""
        try:
            from scripts.harvest_catalysts import harvest_pide_reintento

            pide = harvest_pide_reintento(utcnow_naive())
        except Exception:
            log.exception("no se pudo leer la salud del harvest")
            return
        if not pide:
            return
        self._last_catalyst_refresh = None
        self._catalyst_retry_after = utcnow_naive() + timedelta(minutes=self._CATALYST_RETRY_MIN)
        log.warning(
            "harvest del día con FUENTES CAIDAS: se reintenta una vez en %d min (tarea 353)",
            self._CATALYST_RETRY_MIN,
        )

    def _launch_catalyst_refresh(self, *, harvest: bool = True) -> None:
        worker = CatalystRefreshWorker(parent=self, harvest=harvest)
        worker.refresh_completed.connect(self._on_catalyst_completed)
        worker.refresh_failed.connect(self._on_catalyst_failed)
        worker.classify_progress.connect(self.catalyst_classify_progress)
        worker.finished.connect(self._reap_catalyst_worker)
        self._catalyst_worker = worker
        log.info("daily catalyst refresh starting (%s)", "harvest + classify" if harvest else "classify")
        self.catalyst_refresh_started.emit()
        worker.start()

    # ── Detener / reanudar la clasificación (tarea 409) ─────────────────────────

    def clasificacion_corriendo(self) -> bool:
        return self._catalyst_worker is not None and self._catalyst_worker.isRunning()

    def detener_clasificacion(self) -> bool:
        """Pide cortar el classify en curso; guarda lo hecho. ``False`` si no había nada corriendo.

        No re-arranca solo en el día: el refresh ya quedó estampado para hoy, así que el tick
        por minuto no lo relanza. El próximo arranque de la app (o «Reanudar») sigue desde ahí.
        """
        if not self.clasificacion_corriendo():
            return False
        log.info("clasificación de noticias: detener pedido desde la barra de estado")
        self._catalyst_worker.pedir_detener()
        return True

    def reanudar_clasificacion(self) -> bool:
        """Sigue clasificando lo pendiente, sin volver a cosechar. ``False`` si ya hay una corriendo."""
        if self.clasificacion_corriendo():
            return False
        self._last_catalyst_refresh = utcnow_naive().date()
        self._launch_catalyst_refresh(harvest=False)
        return True

    # Cuánto espera el reintento de un harvest con FUENTES CAIDAS (tarea 353). El caso que lo
    # motivó fue la vuelta de una suspensión con la red todavía caída: media hora es más que
    # lo que tarda en volver, y es UN reintento, así que no martilla una red caída.
    _CATALYST_RETRY_MIN = 30
    # Cuánto espera el cierre de la app a que el classify guarde su checkpoint (tarea 409).
    _CATALYST_STOP_WAIT_MS = 15_000

    def _on_catalyst_completed(self, res) -> None:
        log.info(
            "daily catalyst refresh done: harvest_rc=%s classify_rc=%s%s",
            res.get("harvest_rc"),
            res.get("classify_rc"),
            " (clasificación DETENIDA a pedido; lo hecho quedó guardado)" if res.get("detenido") else "",
        )
        self._programar_reintento_si_degradado()
        self.catalyst_refresh_completed.emit(res)

    def _on_catalyst_failed(self, err: str) -> None:
        log.warning("daily catalyst refresh failed (reintenta al próximo arranque): %s", err)
        self.catalyst_refresh_failed.emit(err)

    def _reap_catalyst_worker(self) -> None:
        w = self._catalyst_worker
        self._catalyst_worker = None
        if w is not None:
            w.deleteLater()

    # ── Lo que juntó la nube (tarea 356) ───────────────────────────────────────

    def _nube_corriendo(self) -> bool:
        return self._nube_worker is not None and self._nube_worker.isRunning()

    def _maybe_sync_nube(self) -> None:
        """Lanza la sincronización si está prendida, no corrió hoy y se puede.

        Sin perfil o sin ``boto3`` no se lanza ningún worker —se sabe leyendo un archivo
        chico— y el aviso sale una vez por proceso, en el log y en la pantalla.
        """
        from data import nube_sync

        today = utcnow_naive().date()
        if not nube_sync_due(
            enabled=nube_sync.habilitada(),
            today=today,
            last=self._last_nube_sync,
            worker_running=self._nube_corriendo(),
        ):
            return
        self._last_nube_sync = today
        motivo = nube_sync.motivo_no_disponible()
        if motivo is not None:
            if nube_sync.avisar_no_disponible(motivo):
                self.nube_sync_completed.emit(
                    nube_sync.ResumenSync(corrio=False, motivo=motivo, aviso_nuevo=True)
                )
            return
        worker = NubeSyncWorker(parent=self)
        worker.sync_completed.connect(self._on_nube_sync_completed)
        worker.finished.connect(self._reap_nube_worker)
        self._nube_worker = worker
        log.info("nube sync starting")
        worker.start()

    def _on_nube_sync_completed(self, res) -> None:
        self.nube_sync_completed.emit(res)

    def _reap_nube_worker(self) -> None:
        w = self._nube_worker
        self._nube_worker = None
        if w is not None:
            w.deleteLater()

    # ── Hourly catalyst harvest durante RTH (tarea 10) ─────────────────────────

    def _maybe_hourly_harvest(self) -> None:
        """Launch harvest-only iff enabled, market open, interval elapsed.

        Gates: flag → intervalo → workers vivos → mercado abierto. Corre SOLO con la app
        abierta (rides el tick por minuto del daily timer). Se estampa el timestamp al
        lanzar, aunque el harvest falle: el reintento natural es el próximo intervalo,
        no el próximo tick.

        **Corrección (tarea 216).** Acá decía *«en orden de costo: … mercado abierto
        (puede pegar a Yahoo; por eso va último)»*, y las **dos** mitades eran falsas.
        (1) `is_market_open()` es **aritmética de reloj pura** —zona horaria, día de
        semana y comparación de horas—, sin una sola llamada de red. (2) Y no va último:
        el llamador lo evalúa **eager**, como argumento de `hourly_harvest_due`, así que
        corre **antes** que los gates que supuestamente lo protegían.

        No costaba nada, y por eso el arreglo es el texto y no el código: lo que hacía
        daño era **dirigir mal a quien lo lee**. Volverlo perezoso sería peor —el patrón
        de argumentos-bool es justo lo que hace a `hourly_harvest_due` pura y testeable
        offline (`tests/test_hourly_harvest.py`)—, así que lo que sobraba era la
        afirmación, no el diseño.
        """
        now = utcnow_naive()
        if not hourly_harvest_due(
            enabled=bool(settings.get("catalyst_hourly_harvest_enabled", True)),
            now=now,
            last=self._last_hourly_harvest,
            interval_min=int(settings.get("catalyst_hourly_harvest_minutes", 60)),
            hourly_worker_running=(
                self._hourly_harvest_worker is not None and self._hourly_harvest_worker.isRunning()
            ),
            daily_worker_running=(
                (self._catalyst_worker is not None and self._catalyst_worker.cosechando())
                or self._nube_corriendo()
            ),
            market_open=_is_market_open_now(),
        ):
            return
        self._last_hourly_harvest = now
        worker = CatalystHarvestWorker(parent=self)
        worker.harvest_completed.connect(self._on_hourly_harvest_completed)
        worker.harvest_failed.connect(self._on_hourly_harvest_failed)
        worker.finished.connect(self._reap_hourly_harvest_worker)
        self._hourly_harvest_worker = worker
        log.info("hourly catalyst harvest starting (harvest-only, RTH)")
        worker.start()

    def _on_hourly_harvest_completed(self, res) -> None:
        log.info("hourly catalyst harvest done: harvest_rc=%s", res.get("harvest_rc"))

    def _on_hourly_harvest_failed(self, err: str) -> None:
        log.warning("hourly catalyst harvest failed (reintenta al próximo intervalo): %s", err)

    def _reap_hourly_harvest_worker(self) -> None:
        w = self._hourly_harvest_worker
        self._hourly_harvest_worker = None
        if w is not None:
            w.deleteLater()

    # ── Daily dashboard refresh (trigger 7) ────────────────────────────────────

    def _job_account_id(self, setting_key: str) -> int | None:
        """La cuenta viva para un job de fondo, o ``None`` si no hay (T70).

        Resuelve contra ``is_active`` en vez de caer a un literal, y grita si un
        flag seteado a mano apunta a una cuenta pausada. ``None`` ⇒ el job **no
        corre**: un job que no sabe sobre qué cuenta opera no debe elegir una."""
        from paper_trading.account import live_account_id

        return live_account_id(setting_key)

    def _dashboard_account_id(self) -> int | None:
        return self._job_account_id("dashboard_refresh_account_id")

    def _maybe_refresh_dashboard(self) -> None:
        """Refresca el dashboard 1×/día (al abrir / tick diario). Gate por día
        calendario. El path post-scan ("Ambos") llama ``_refresh_dashboard_now``
        directo, sin este gate. Se estampa el día antes de lanzar para no
        re-chequear en cada tick por minuto; los reintentos los cubre el
        post-scan."""
        if not settings.get("dashboard_refresh_enabled", True):
            return
        today = utcnow_naive().date()
        if self._last_dashboard_refresh == today:
            return
        self._last_dashboard_refresh = today
        self._refresh_dashboard_now()

    def _refresh_dashboard_now(self) -> None:
        """Lanza el worker si está habilitado, hay targets (DB + artifact) y no
        hay otro corriendo. ``targets_ready`` evita spawnear un ``QThread`` inútil
        en una máquina sin el artifact del dashboard descargado."""
        if not settings.get("dashboard_refresh_enabled", True):
            return
        if self._dashboard_worker is not None and self._dashboard_worker.isRunning():
            return
        try:
            from scripts.refresh_dashboard import targets_ready

            if not targets_ready():
                return
        except Exception:
            log.exception("dashboard targets_ready check failed")
            return
        account_id = self._dashboard_account_id()
        if account_id is None:
            return
        worker = DashboardRefreshWorker(account_id, parent=self)
        worker.refresh_completed.connect(self._on_dashboard_completed)
        worker.refresh_failed.connect(self._on_dashboard_failed)
        worker.finished.connect(self._reap_dashboard_worker)
        self._dashboard_worker = worker
        worker.start()

    def _on_dashboard_completed(self, res) -> None:
        if isinstance(res, dict) and res.get("ok"):
            log.info(
                "dashboard refresh done: %s posiciones · %s", res.get("positions"), res.get("generated_at")
            )
        else:
            reason = res.get("reason") if isinstance(res, dict) else res
            log.debug("dashboard refresh sin cambios: %s", reason)

    def _on_dashboard_failed(self, err: str) -> None:
        log.warning("dashboard refresh failed: %s", err)

    def _reap_dashboard_worker(self) -> None:
        w = self._dashboard_worker
        self._dashboard_worker = None
        if w is not None:
            w.deleteLater()

    def _maybe_archive_price_tape(self) -> None:
        """Archiva la cinta intradía 1×/día (tarea 244). Ver ``price_tape_archive_due``."""
        today = utcnow_naive().date()
        running = self._tape_worker is not None and self._tape_worker.isRunning()
        if not price_tape_archive_due(
            enabled=bool(settings.get("price_tape_archive_enabled", True)),
            today=today,
            last=self._last_tape_archive,
            worker_running=running,
        ):
            return
        self._last_tape_archive = today
        worker = PriceTapeArchiveWorker(parent=self)
        worker.archive_completed.connect(self._on_tape_archive_completed)
        worker.archive_failed.connect(self._on_tape_archive_failed)
        worker.finished.connect(self._reap_tape_worker)
        self._tape_worker = worker
        worker.start()

    def _on_tape_archive_completed(self, res) -> None:
        if isinstance(res, dict) and res.get("candidatas"):
            log.info(
                "cinta intradía archivada: %s de %s candidatas a Parquet (%s)",
                res.get("archivadas"),
                res.get("candidatas"),
                ", ".join(f"{m}: {n}" for m, n in sorted((res.get("meses") or {}).items())),
            )
        if isinstance(res, dict) and res.get("archivadas", 0) < res.get("candidatas", 0):
            log.warning(
                "cinta intradía: %s filas NO se verificaron en el Parquet y quedaron en la DB",
                res.get("candidatas", 0) - res.get("archivadas", 0),
            )

    def _on_tape_archive_failed(self, err: str) -> None:
        log.warning(
            "archivo de la cinta intradía falló (reintenta mañana, no se borró nada sin verificar): %s", err
        )

    def _maybe_refresh_benchmark_largo(self) -> None:
        """Chequea 1×/día la edad del frame largo de SPY (tareas 246/251). El gate es el de la 244."""
        today = utcnow_naive().date()
        running = self._bench_worker is not None and self._bench_worker.isRunning()
        if not price_tape_archive_due(
            enabled=True, today=today, last=self._last_bench_check, worker_running=running
        ):
            return
        self._last_bench_check = today
        worker = BenchmarkLargoWorker(parent=self)
        worker.refresh_completed.connect(self._on_bench_completed)
        worker.refresh_failed.connect(self._on_bench_failed)
        worker.finished.connect(self._reap_bench_worker)
        self._bench_worker = worker
        worker.start()

    def _on_bench_completed(self, res) -> None:
        if isinstance(res, dict) and res.get("refrescado"):
            log.info(
                "frame largo de SPY refrescado: hasta %s (antes %s)",
                res.get("ultimo_dia"),
                res.get("ultimo_dia_antes"),
            )
        tasa = res.get("tasa") if isinstance(res, dict) else None
        if isinstance(tasa, dict) and tasa.get("error"):
            log.warning("refresh de la tasa de la caja (^IRX) falló (reintenta mañana): %s", tasa["error"])
        elif isinstance(tasa, dict) and tasa.get("refrescado"):
            log.info("tasa de la caja (^IRX) refrescada: hasta %s", tasa.get("ultimo_dia"))

    def _on_bench_failed(self, err: str) -> None:
        log.warning("refresh del frame largo de SPY falló (reintenta mañana): %s", err)

    def _reap_bench_worker(self) -> None:
        w = self._bench_worker
        self._bench_worker = None
        if w is not None:
            w.deleteLater()

    def _reap_tape_worker(self) -> None:
        w = self._tape_worker
        self._tape_worker = None
        if w is not None:
            w.deleteLater()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _interval_ms(self) -> int:
        minutes = int(settings.get("paper_scan_interval_minutes", 15))
        minutes = max(1, minutes)  # never under 1 minute
        return minutes * 60 * 1_000
