"""
Shared pytest fixtures.

Key concerns
------------
1. The app's database engine is module-level (``database.models.ENGINE``)
   and points at ``finanzias.db`` next to the source tree. Tests must NOT
   touch that file. The ``test_db`` fixture rebinds ``ENGINE`` and
   ``SessionLocal`` to an in-memory SQLite for the duration of each test.
2. yfinance must never be called in unit tests — it's slow, network-bound,
   and rate-limited. Use the ``mock_yfinance`` fixture (or build your own
   ``MagicMock``) when a unit under test reaches into ``data.yahoo_finance``.
   Desde la tarea 209 esto **está impuesto**, no sólo recomendado: el autouse
   ``_cortafuegos_de_red`` (al final del archivo) corta todo socket saliente y
   todo request de ``curl_cffi`` en los tests sin ``@pytest.mark.network``.
   ``mock_yfinance`` sigue siendo opt-in y sólo cubre ``data.yahoo_finance.yf``:
   el cortafuegos no lo reemplaza, evita que su ausencia salga a internet.
3. Synthetic OHLCV data: ``ohlcv_factory`` creates a deterministic random-
   walk DataFrame so tests are reproducible.
"""

from __future__ import annotations

import os
import sys
import tempfile

# La suite NO escribe en el log de producción (tarea 78). Va **antes** de
# cualquier import del proyecto: el primer ``get_logger`` que corra instala el
# ``RotatingFileHandler`` sobre ``~/.finanzias/finanzias.log`` y a partir de ahí
# cada traceback de un test queda ahí como si fuera un defecto de la app —
# medido, **551 líneas por corrida**. ``setdefault`` a propósito: se puede
# exportar la variable con una ruta para depurar una corrida puntual.
# El valor es el centinela ``logging_config.SIN_ARCHIVO`` y no la vacía (tarea 294): en
# Windows una variable vacía no se hereda, y cada test que lanzaba un subproceso escribía en
# el log de producción. Va escrito acá porque importar el proyecto antes de esta línea es
# justamente lo que no se puede.
os.environ.setdefault("FINANZIAS_LOG_FILE", ":sin-archivo:")

# Los fetch de tooltip no corren en la suite (tarea 82). No es sólo por el crash
# de salida: el runnable pide **red** y toca la **DB** desde un hilo del pool
# mientras los tests la rebindean a memoria; con eso la suite entera se murió a
# los ~35 tests. Es el mismo aislamiento que ya se hace con la DB y el log, y va
# acá por el mismo motivo: antes de cualquier import.
#
# **Corrección (tarea 207), ya saldada (tarea 209):** acá decía *«el runnable pide
# red —bloqueada acá—»* y *«el mismo aislamiento que ya se hace con la red»*, y
# cuando se escribió era **falso**: ninguno de los aislamientos de este bloque tocaba
# la red, y `mock_yfinance` es opt-in y sólo parchea `data.yahoo_finance.yf`. Esta
# variable sigue cortando *este* fetch concreto y nada más; el cortafuegos de red es
# ahora `_cortafuegos_de_red`, al final de este archivo, y va por fixture autouse y
# no por variable de entorno porque tiene que leer el marcador de cada test.
os.environ.setdefault("FINANZIAS_DISABLE_TICKER_FETCH", "1")

# La suite tampoco toca la ``finanzias.db`` de producción **desde un subproceso**
# (tarea 108). Va acá, con las otras dos, por la misma razón y con la misma forma:
# ``database.models`` fija ``DB_PATH`` **al importarse**, así que después es tarde.
#
# ``_guard_real_db`` (más abajo) rebindea ``ENGINE`` a una in-memory, pero rebindea
# **en este proceso**: un test que abre un subproceso —el escenario de la 82— importa
# los módulos de la app sin conftest y se queda con la ruta de producción. Medido: en
# un checkout limpio **crea** ``finanzias.db``, vacía, en la raíz del repo, y eso tuvo
# el job ``pytest`` del CI **rojo 12 corridas** (tarea 107). El entorno es lo único que
# un subproceso hereda solo, así que es acá donde el aislamiento deja de depender de
# que cada test futuro se acuerde.
#
# El pid en el nombre aísla dos corridas simultáneas de la suite entre sí; el archivo
# lo borra ``_borrar_la_db_de_la_suite`` al final de la sesión.
os.environ.setdefault(
    "FINANZIAS_DB_PATH",
    os.path.join(tempfile.gettempdir(), f"finanzias_suite_{os.getpid()}.db"),
)

# La suite tampoco le manda mensajes al **Slack de producción** (tarea 148). Cuarto
# aislamiento de la misma familia y por la misma razón que los tres de arriba: el
# entorno es lo único que se hereda solo.
#
# El defecto no era teórico y está contado interceptando el POST: **9 mensajes por
# corrida** al canal de Chapa. Tres son alertas de precio de MARA a $13 —
# `test_alerts_worker_t80.py` llama a `AlertCheckWorker.do_work()`, que construye su
# `AlertManager` **sin notifier inyectado** (`ui/alerts_tab.py:75`)— y seis son de
# outage de datos por el mismo camino. Con `SLACK_BOT_TOKEN` y `SLACK_CHANNEL` en el
# entorno, `default_notifier` postea de verdad. Lo reportó Chapa, no la suite: los
# tests pasaban en verde, porque mandar un mensaje no es un fallo para nadie.
#
# Y el bloqueo va en el **límite de red** (`integrations.slack.post_to_slack`), no en
# los tres productores, porque un guard por productor es una lista y el próximo
# productor no va a estar en ella. Un test que necesite ejercitar el envío de verdad
# lo levanta con `monkeypatch.delenv` — se lee en cada llamada, no al importar.
os.environ.setdefault("FINANZIAS_DISABLE_SLACK", "1")

# La suite tampoco sale a internet **desde un subproceso** (tarea 211). Quinto
# aislamiento de la familia, y la mitad que le faltaba al cortafuegos de la 209: ése
# parchea con ``monkeypatch``, o sea **en memoria de este proceso**, y un hijo hereda el
# entorno pero no los parches. Exactamente lo que le pasaba a la DB antes de la 108.
#
# El mecanismo es ``sitecustomize.py``, que ``site.py`` importa al arrancar **cualquier**
# intérprete que tenga este directorio en el path; el corte en sí lo enciende
# ``FINANZIAS_BLOQUEAR_RED``.
#
# Las dos variables van acá y no en el fixture, igual que las cuatro de arriba y por la
# misma razón — pero además por una que apareció midiendo: si la variable la pusiera el
# fixture con ``monkeypatch.setenv``, en un test marcado ``network`` ya estaría **ausente**
# (monkeypatch la deshace al terminar cada test), y entonces el ``delenv`` del escape no
# haría nada. Puesta acá, el escape del marcador **es** el ``delenv``, y eso se puede
# probar. ``setdefault`` a propósito: exportarla a mano para depurar sigue funcionando.
_DIR_CORTAFUEGOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cortafuegos")
sys.path.insert(0, _DIR_CORTAFUEGOS)
import cortafuegos_red as _cortafuegos_red

os.environ["PYTHONPATH"] = _cortafuegos_red.pythonpath_con(
    _DIR_CORTAFUEGOS, os.environ.get("PYTHONPATH"), os.pathsep
)
os.environ.setdefault(_cortafuegos_red.VAR_ENTORNO, "1")

import contextlib
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

# El fixture `db_archivo` (DB de archivo, lock real de SQLite) — tareas 237/238. Va como
# plugin y no importado en cada test: importado, ruff lo lee como redefinición (F811).
pytest_plugins = ["tests.lock_real", "tests._diagnostico_unraisable"]
# El segundo (tarea 411): una excepción *unraisable* —la de un ``__del__`` o un finalizador
# durante el GC— dice qué objeto y en qué test la levantó **antes** de que pytest formatee,
# y pytest formatea con margen de pila. Ver su docstring.

# Make ``import database.models`` etc. work when pytest is invoked from the
# repo root via ``pytest`` (no editable install needed).
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def _borrar_la_db_de_la_suite():
    """Se lleva el archivo que la suite haya dejado en ``FINANZIAS_DB_PATH`` (108).

    Normalmente **no existe**: `_guard_real_db` rebindea todo a memoria y nada lo
    escribe. Aparece cuando un **subproceso** de la suite conecta —que es el caso
    entero de esta tarea—, y entonces queda un archivo por corrida en el temp del
    sistema. Se borra acá y no en el propio test porque el que lo crea es un proceso
    hijo que ya terminó.

    Sólo borra si la ruta es la que puso el conftest: exportar ``FINANZIAS_DB_PATH``
    a mano para depurar una corrida **no** puede terminar en un archivo borrado.
    """
    yield
    ruta = os.environ.get("FINANZIAS_DB_PATH", "")
    if f"finanzias_suite_{os.getpid()}.db" not in ruta:
        return
    for sufijo in ("", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            Path(ruta + sufijo).unlink(missing_ok=True)


@pytest.fixture(scope="session", autouse=True)
def _cortar_fetches_de_tooltip():
    """Red de contención al final de la sesión (tarea 82).

    Con ``FINANZIAS_DISABLE_TICKER_FETCH`` puesto arriba, ningún runnable de
    tooltip llega a trabajar, así que **normalmente esto no tiene nada que
    hacer**. Existe para el test que apaga esa variable a propósito: si dejara un
    fetch en vuelo, el destructor del ``QThreadPool`` global lo despierta con el
    intérprete ya bajando, emite sobre un ``QObject`` a medio destruir y el
    proceso muere con **exit 127 después de que todos los tests pasaron** — el
    peor síntoma posible, porque no señala a nada.

    Se mira ``sys.modules`` en vez de importar: la mayoría de los tests no toca
    Qt y no hay por qué cargarlo.
    """
    yield
    mod = sys.modules.get("ui.ticker_tooltip")
    if mod is not None:
        mod.shutdown()


# Los memos por ticker de ``data.yahoo_finance``, con nombre y motivo.
# Todos son module-level y ninguno se borra solo: sobreviven de un test al siguiente,
# y los cuatro primeros **cambian si se pega o no a la red**.
_MEMOS_POR_TICKER = (
    "_out_of_band_streak",  # n rechazos seguidos; a n>=_ESCALATE_AFTER habilita el fetch de splits
    "_split_factor_cache",  # lo contrario: un factor cacheado EVITA ese fetch
    "_second_opinion_cache",  # el memo de la segunda opinión (tarea 200)
    "_opinion_log",  # el veredicto que lee el guard del engine (tarea 201)
    "_PROVISIONAL_AVISADO",  # qué tickers ya avisaron barra provisional (tarea 112)
    "_PROVISIONAL_PENDIENTES",  # los que esperan el resumen de una línea (tarea 243)
    # Tarea 493: desde que cada descarga con un salto pide los splits, éste lo llena cualquier
    # test que baje un frame que salte, y un `[]` memoizado EVITA el fetch del test siguiente.
    "_split_events_cache",
    "_SPLIT_SIN_AJUSTAR_AVISADO",  # qué (ticker, fecha) ya avisó un split sin ajustar (tarea 493)
)


@pytest.fixture(autouse=True)
def _aislar_la_telemetria_del_scan():
    """Cada test arranca con los dos contadores que ``run_scan`` vacía en su resultado en cero.

    Tarea 525: `test_garch_cache.py` dejaba cinco no-ajustes en el contador de GARCH, y el golden
    de la 461 los encontraba en su ``ScanResult`` si corría después en el mismo proceso. El de los
    entrenamientos (la 25a) tiene la misma forma. Se mira ``sys.modules``, como en los memos de
    Yahoo: sin el módulo cargado no hay contador que vaciar.
    """
    if (gs := sys.modules.get("analysis.garch_signals")) is not None:
        gs.reset_no_fit_counts()
    if (ml := sys.modules.get("analysis.ml_signals")) is not None:
        ml.drain_training_summary()
        ml._training_motivos.clear()  # el drain no los vacía si no hubo entrenamientos


@pytest.fixture(autouse=True)
def _aislar_los_memos_de_yahoo():
    """Cada test arranca sin los memos por ticker de ``data.yahoo_finance`` (tarea 213).

    **El defecto, medido y no supuesto.** `test_price_sanity.py` rechaza el precio de
    KLAC en tres tests distintos; como la racha es module-level, el tercero
    —``test_get_current_price_rejects_out_of_band``— arranca con ``n = 3``, que es
    exactamente ``_ESCALATE_AFTER``, y entonces ``unreliable_reference`` **sale a buscar
    splits a Yahoo**. Corrido solo, el test no toca la red; corriendo el archivo entero,
    sí. O sea que su contacto con internet dependía del **orden de ejecución**, que es la
    clase de cosa que no se encuentra leyendo el archivo. Lo destapó la bitácora del
    cortafuegos de la **209**, no el exit code: el camino falla abierto y el test pasaba
    igual.

    **Por qué acá y no en cada archivo.** `test_split_guard_t63`, la **200** y la **201**
    ya se arman **cada uno su propia limpieza** de estos mismos dicts — o sea que el
    problema era conocido y la solución era una **lista de archivos que se acuerdan**.
    `test_price_sanity` es el que no estaba en la lista, y el próximo tampoco va a estar.
    Es el mismo argumento que el bloqueo de Slack (148), que va en el límite y no en los
    tres productores.

    Se mira ``sys.modules`` en vez de importar, como ``_cortar_fetches_de_tooltip``: la
    mayoría de los tests no toca yfinance y no hay por qué cargarlo. Limpia **antes** del
    test; lo que quede después lo puede seguir inspeccionando quien lo necesite (la 63
    afirma sobre el contenido de la racha al terminar, y sigue pudiendo).
    """
    mod = sys.modules.get("data.yahoo_finance")
    if mod is not None:
        for nombre in _MEMOS_POR_TICKER:
            getattr(mod, nombre, {}).clear()
    yield


@pytest.fixture
def test_db(monkeypatch) -> Iterator:
    """
    Swap the global SQLAlchemy engine for an in-memory SQLite so tests are
    isolated and fast. All tables from both ``database.models`` and
    ``paper_trading.models`` are created fresh.

    Usage:
        def test_something(test_db):
            with session_scope() as s:
                ...
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    # Importing this module registers the paper-trading tables on Base.metadata
    import paper_trading.models  # noqa: F401
    from database import models as db_models

    test_engine = create_engine("sqlite:///:memory:", echo=False)
    test_sessionmaker = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(db_models, "ENGINE", test_engine)
    monkeypatch.setattr(db_models, "SessionLocal", test_sessionmaker)

    db_models.Base.metadata.create_all(test_engine)
    yield test_engine
    _sin_hilos_de_qt_sobre_la_db()
    db_models.Base.metadata.drop_all(test_engine)
    test_engine.dispose()


@pytest.fixture
def mock_yfinance(monkeypatch):
    """
    Block any accidental real network call. Returns the patched MagicMock
    so individual tests can configure return values.

        def test_x(mock_yfinance):
            mock_yfinance.Ticker.return_value.fast_info.last_price = 150.0
    """
    fake = MagicMock(name="yfinance")
    monkeypatch.setattr("data.yahoo_finance.yf", fake)
    return fake


@pytest.fixture
def ohlcv_factory():
    """
    Deterministic OHLCV DataFrame generator for indicator / backtest tests.

    Returns a callable: ``df = factory(rows=300, start_price=100, seed=42)``.
    Output has Open / High / Low / Close / Volume columns and a daily
    DatetimeIndex ending today.
    """

    def _make(
        rows: int = 300,
        start_price: float = 100.0,
        seed: int = 42,
        drift: float = 0.0005,
        vol: float = 0.015,
    ) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        rets = rng.normal(drift, vol, rows)
        close = start_price * np.exp(np.cumsum(rets))
        # Synthesise plausible OHLC around close
        high = close * (1 + np.abs(rng.normal(0, vol / 3, rows)))
        low = close * (1 - np.abs(rng.normal(0, vol / 3, rows)))
        open_ = np.r_[close[0], close[:-1]]
        volume = rng.integers(1_000_000, 10_000_000, rows).astype(float)
        idx = pd.date_range(end=pd.Timestamp.today().normalize(), periods=rows, freq="B")
        return pd.DataFrame(
            {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume},
            index=idx,
        )

    return _make


@pytest.fixture(autouse=True)
def _guard_real_db(request, monkeypatch):
    """Red de seguridad (bug B4): ningún test debe tocar la ``finanzias.db`` real.

    **Alcance real, que hasta la 108 este docstring no decía.** Esto aísla **este
    proceso**: lo que hace es monkeypatchear ``ENGINE``/``SessionLocal``, así que
    protege al código que corre acá adentro y **nada más**. Un test que abre un
    **subproceso** importa ``database.models`` sin pasar por el conftest, se queda con
    la ruta de producción y toca la DB real — pasaba con el escenario de la 82, que
    en un checkout limpio dejaba una ``finanzias.db`` vacía en la raíz del repo. Esa
    mitad la cubre ``FINANZIAS_DB_PATH``, seteada arriba de todo, porque el entorno es
    lo único que un hijo hereda solo. Las dos hacen falta: sin el rebind, cada test
    compartiría un archivo; sin la variable, cada subproceso se escapa.

    Rebindea ``database.models.ENGINE``/``SessionLocal`` a una SQLite in-memory
    por test (con todas las tablas creadas), de modo que cualquier writer de
    cache (``get_historical_data_batch`` → ``_finalize_historical`` →
    ``_write_historical_cache``, además de ``PriceCache``/``EarningsCache``…)
    escriba en la DB temporal y **nunca** en producción. El 2026-06-25
    ``test_historical_batch`` corrompió AAPL/MSFT 1y por no aislar la DB.

    Detalles:
    - ``StaticPool`` + ``check_same_thread=False`` comparten la conexión
      in-memory entre threads — los fetch de yfinance escriben cache desde el
      ``ThreadPoolExecutor`` de ``_run_with_timeout``, en otro thread.
    - Opt-out explícito: ``@pytest.mark.real_db`` (registrado en pyproject) — saltea
      **el rebind**, no el aislamiento: desde la 108 el test cae en la DB de archivo
      de la sesión (``FINANZIAS_DB_PATH``), no en producción. Hoy **no lo usa nadie**.
    - Si el test ya pide el fixture ``test_db``, ese aísla por su cuenta; no se
      duplica el rebind.
    """
    if request.node.get_closest_marker("real_db") or "test_db" in request.fixturenames:
        yield
        return

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import paper_trading.models  # noqa: F401 — registra las tablas en Base.metadata
    from database import models as db_models

    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    test_sessionmaker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(db_models, "ENGINE", engine)
    monkeypatch.setattr(db_models, "SessionLocal", test_sessionmaker)

    db_models.Base.metadata.create_all(engine)
    yield
    _sin_hilos_de_qt_sobre_la_db()
    engine.dispose()


def _sin_hilos_de_qt_sobre_la_db() -> None:
    """Espera a los workers de Qt que siguen corriendo antes de cerrar la DB del test (tarea 330).

    Un ``AlertCheckWorker`` consultando mientras el teardown hacía ``engine.dispose()`` cerraba
    la conexión SQLite debajo de otro hilo: segfault (exit 139), **intermitente** porque
    depende de cuándo dispara el timer. Lo arrancaba el ``QTimer`` de 120 s de un ``AlertsTab``
    que un test anterior había dejado vivo. Sin PyQt cargado no hay nada que esperar.
    """
    import sys

    if "ui.workers" not in sys.modules:
        return
    for w in sys.modules["ui.workers"].workers_corriendo():
        w.cancel()
        if not w.wait(10_000):
            raise RuntimeError(f"{type(w).__name__} sigue corriendo: no se cierra la DB debajo de él")


@pytest.fixture(autouse=True)
def _frenar_timers_de_widgets_sobrevivientes():
    """Al terminar cada test, frena los ``QTimer`` de los widgets que siguen vivos (tarea 330).

    Una pestaña creada en un test (``AlertsTab``: 120 s; ``PortfolioTab``: 60 s) sobrevive al
    test, y su timer dispara trabajo real —hilos, DB, red— **durante otro test**, en cuanto
    alguien procesa eventos. Se verificó: siete widgets con timer activo al terminar los tests
    de la 80 y la 325.
    """
    yield
    import sys

    if "PyQt6.QtWidgets" not in sys.modules:
        return
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    if QApplication.instance() is None:
        return
    for w in QApplication.allWidgets():
        for t in w.findChildren(QTimer):
            if t.isActive():
                t.stop()


@pytest.fixture(autouse=True)
def _reset_throttle_breaker():
    """Cierra el circuit-breaker de throttle (B3) antes y después de cada test.

    ``data.yahoo_finance`` guarda el estado del breaker a nivel de módulo
    (global al proceso). Un test que dispare un throttle (timeout/lote vacío)
    dejaría el breaker abierto y los fetch de los tests siguientes fallarían
    rápido (fail-fast). Lo reseteamos para que cada test arranque limpio.
    """
    from data import yahoo_finance as _yfm

    _yfm.reset_throttle()
    yield
    _yfm.reset_throttle()


@pytest.fixture(autouse=True)
def _red_sana_para_el_canario(monkeypatch):
    """El canario de red de la tarea 374 ve la red **sana** en los tests, salvo que el test lo pise.

    ``_record_miss`` prueba la red antes de culpar a un símbolo, y el cortafuegos de abajo
    corta toda conexión: sin esto, todo test que espera un ``failing`` vería la red caída y
    obtendría un ``transient``. Los tests de la 374 lo reemplazan para probar la red cortada.
    También limpia la ráfaga de ``failed_tickers``, que es estado de módulo.
    """
    from data import failed_tickers as _ft
    from data import yahoo_finance as _yfm

    monkeypatch.setattr(_yfm, "_red_caida", lambda: False)
    _yfm.reset_canario()
    _ft._ultimas_fallas.clear()
    monkeypatch.setattr(_ft, "_rafaga_avisada_hasta", 0.0)
    yield
    _yfm.reset_canario()


@pytest.fixture(autouse=True)
def _disable_settings_persistence(tmp_path, monkeypatch):
    """
    Redirect ``settings.json`` to a per-test tmp directory so test runs don't
    pollute the user's real ``~/.finanzias/`` and so each test starts with
    pristine defaults.

    Also reload the module-level ``settings`` singleton against the patched
    path. Without the reload, the singleton has already loaded the user's
    real config at import time, leaking host state into tests that read
    ``settings.get(…)`` indirectly (e.g. ``analyze()`` reads ``sma_cross``).
    """
    monkeypatch.setattr(
        "config.settings_manager._CONFIG_PATH",
        tmp_path / "settings.json",
    )
    # Force the live singleton to re-read against the patched path.
    from config.settings_manager import settings as _live_settings

    _live_settings.load()


@pytest.fixture(autouse=True)
def _aislar_credenciales_de_aws(tmp_path, monkeypatch):
    """Ningún test ve el ``~/.aws`` de la máquina (tarea 356).

    Con el perfil ``[finanzias-lector]`` creado, ``data.nube_sync.consenso_desde_nube()``
    da verdadero y el harvest in-app deja de pedir el consenso: los tests que fijan las
    fuentes del harvest pasarían a depender de si **esta** máquina tiene el perfil — el
    defecto de la 175 (un test que leía ``~/.finanzias/settings.json``). Los dos archivos
    apuntan a un directorio vacío y las variables sueltas se borran; un test que quiera
    el perfil lo escribe en ``AWS_SHARED_CREDENTIALS_FILE``.
    """
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "aws_vacio" / "credentials"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "aws_vacio" / "config"))
    for var in ("AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(var, raising=False)


#: La variable que mueve el cache de parquet (``data.parquet_cache.get_parquet_dir``).
VAR_CACHE_PARQUET = "FINANZIAS_PARQUET_DIR"


@pytest.fixture(autouse=True)
def _aislar_el_cache_de_parquet(request, tmp_path, monkeypatch):
    """Ningún test lee el cache de parquet de la máquina sin pedirlo (tarea 495).

    ``data/parquet/`` vive en el repo, sin versionar: en la máquina de Chapa tiene los frames
    de la app y en el CI no existe. Un test de Home con EMBJ y NVDA pasó los cuatro comandos y
    cayó en el CI (`95a367f`): acá encontraba sus cierres y Home pintaba una rama; allá, otra.
    El cuarto comando no lo veía, porque mueve el home y esto no cuelga del home. Medido al
    abrir la 495: **30 tests** llegaban al cache vivo; 26 sin pedirlo —la mayoría, de Home, que
    leía cierres y la tasa ``^IRX``— y 4 a propósito.

    Va por **variable de entorno**, y no por ``set_parquet_dir``, por dos motivos: un hijo la
    hereda (el argumento de la 108 y la 211), y un test que fija su propio directorio con
    ``set_parquet_dir`` sigue ganando, porque el override va antes que la variable. Apunta a
    un directorio que no existe dentro del ``tmp_path`` del test: se lee vacío y, si el test
    escribe, escribe ahí.

    **El escape es el marcador ``cache_vivo``**, para los que miden el cohorte real a
    propósito y se saltean sin él (la 145, la 156, la 184, la 190): esos no se tocan.
    """
    if request.node.get_closest_marker("cache_vivo"):
        return
    monkeypatch.setenv(VAR_CACHE_PARQUET, str(tmp_path / "parquet_sin_estado"))


# ── Cortafuegos de red (tareas 209 y 211) ────────────────────────────────────
#
# La implementación vive en `tests/_cortafuegos/cortafuegos_red.py` y NO acá, porque el
# mismo corte tiene que armarse en dos lugares: este fixture (el proceso de la suite) y
# `sitecustomize.py` (cada subproceso, tarea 211). Dos copias divergen — es lo que pasó
# en la 207 con `collect_all` y los `collect_*` públicos—, así que los dos llaman a la
# misma función y un test compara las identidades.
#
# Se re-exportan los nombres para que los tests los sigan importando de `tests.conftest`,
# que es de donde se importan los demás fixtures.
#
# **Van como ASIGNACIÓN y no como `from … import x as _x`, y no es cosmético:** un alias
# que este archivo no usa es un F401 para ruff, y `ruff check --fix` **lo borra**. Al
# refactorizar esto se llevó puesto `es_local as _es_local` sin decir nada, y el test de
# la 209 se cayó con `ImportError` en la colección. Una asignación no la toca nadie.
import cortafuegos_red as _cortafuegos  # el dir ya está en `sys.path`, arriba

RedBloqueadaEnLaSuite = _cortafuegos.RedBloqueadaEnLaSuite
INTENTOS_BLOQUEADOS = _cortafuegos.INTENTOS_BLOQUEADOS
VAR_ENTORNO = _cortafuegos.VAR_ENTORNO
_es_local = _cortafuegos.es_local
_instalar_cortafuegos = _cortafuegos.instalar


@pytest.fixture(autouse=True)
def _cortafuegos_de_red(request, monkeypatch):
    """Ningún test sin ``@pytest.mark.network`` sale a internet (tareas 209 y 211).

    **Por qué hizo falta, y por qué no estaba.** ``CLAUDE.md`` decía que este archivo
    bloqueaba la red y era **falso**: los cuatro aislamientos de arriba cubren el log, la
    DB, el fetch de tooltip y Slack, y ``mock_yfinance`` es **opt-in** y sólo parchea
    ``data.yahoo_finance.yf``. El 2026-09-15, al mover la costura de ``collect_all`` en la
    tarea 207, tres tests quedaron parcheando un nombre que ya nadie llamaba y
    ``_finnhub_news`` **salió a la API real de Finnhub** —hay key viva en esta máquina—
    devolviendo 257 artículos de verdad. Se notó **sólo** porque el contenido no coincidía
    con el fake; si hubiera coincidido, el test habría pasado por el motivo equivocado. Y
    en el CI, sin la key, el mismo test toma otra rama: verde de los dos lados por razones
    distintas, que es la familia de la 175 y la 176.

    **Dos mitades, y la segunda llegó después (tarea 211).** Este fixture parchea **en
    memoria**, así que cubre este proceso; un **subproceso** hereda el entorno pero no los
    parches y salía igual. Por eso acá se pone también ``FINANZIAS_BLOQUEAR_RED``, que el
    ``sitecustomize.py`` de ``tests/_cortafuegos`` lee al arrancar cada hijo. El entorno es
    lo único que un hijo hereda solo — el mismo argumento de la 108 y de la 148.

    **El marcador ``network`` exime a las dos mitades.** En un test marcado, este fixture
    no parchea **y borra la variable**, así que sus subprocesos también salen. Que el
    escape valga para el hijo no es un detalle: un test que se marca ``network`` porque
    necesita la API real la va a necesitar igual si el fetch lo hace un hijo.

    **Lo que NO cubre, y va dicho:** el corte del hijo depende de que sea un intérprete de
    **Python** que corra ``site.py`` — un hijo lanzado con ``-S``, o un ejecutable que no
    sea Python, no lo hereda. Tampoco corta el **DNS**: el corte va en ``connect``, y
    ``requests`` resuelve el nombre antes de llegar ahí, así que una consulta de DNS sí
    sale. Es a propósito — bloquear ``getaddrinfo`` se llevaría puesta también la
    resolución de ``localhost`` y no protege nada más: lo único que se filtra es el nombre
    del host, sin credenciales, sin cuota de API y sin dato que vuelva.
    """
    INTENTOS_BLOQUEADOS.clear()

    if request.node.get_closest_marker("network"):
        monkeypatch.delenv(VAR_ENTORNO, raising=False)
        return

    # La variable ya está puesta arriba, al importar este archivo; acá sólo se arma el
    # corte **en memoria**, que es lo que el hijo no puede heredar.
    _instalar_cortafuegos(monkeypatch.setattr)
