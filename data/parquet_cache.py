"""Backend Parquet + DuckDB para el cache OHLCV histórico (backlog ARQ1).

Reemplaza el ``HistoricalDataCache`` (JSON-de-texto en SQLite, parseado con
``pd.read_json`` en CADA lectura) por un archivo **Parquet por clave**
``(ticker, period, interval)`` en ``data/parquet/`` consultable columnar y, para
lo analítico multi-ticker, con **DuckDB** (window functions SQL) sobre el mismo
directorio.

Por qué (ref ``docs/architecture_review_2026-07-07.md`` §1):
  * **Velocidad:** E4 y todo harness barren 10y × 52 tickers repetidamente;
    leer columnar de Parquet es mucho más rápido que re-parsear JSON de texto.
  * **Menos contención SQLite (OPS1-b):** los precios dejan de escribir en la DB
    que comparten scan y harvest → menos ``database is locked``.
  * **Menos riesgo virtiofs (regla 5):** Parquet es *reemplazo de archivos*
    (``os.replace`` atómico), no un B-tree mutable — no corrompe por mounts.

Diseño (port fiel, drop-in detrás de las firmas de ``data/yahoo_finance.py``):
  * **Un archivo por clave:** ``data/parquet/{TICKER}__{period}__{interval}.parquet``.
    Mismas claves y semántica que la tabla vieja (una entrada por combinación).
  * **``fetched_at`` embebido** en la metadata de schema del Parquet (ISO-8601
    UTC) → el TTL se evalúa leyendo solo el footer, sin tocar SQLite.
  * **Sin columna ``ticker``** en el frame: el ticker vive en el nombre de
    archivo. Así el DataFrame devuelto es idéntico al del backend viejo
    (equivalencia byte-a-byte de datos). Para queries cross-ticker en DuckDB usar
    ``read_parquet(glob, filename=true)`` y parsear el ticker del ``filename``.

Este módulo NO decide nada de trading (regla 3 no aplica); es infraestructura de
datos con gate técnico duro (tests de equivalencia + benchmark).
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from config.logging_config import get_logger

log = get_logger(__name__)

# Clave de metadata donde embebemos el instante de fetch (para el TTL).
_FETCHED_AT_KEY = b"finanzias_fetched_at"

# Compresión: zstd = buen balance velocidad/tamaño y viene con el wheel de pyarrow.
_COMPRESSION = "zstd"

# Directorio por defecto: ``<repo>/data/parquet``. Override por env var
# (``FINANZIAS_PARQUET_DIR``) o por ``set_parquet_dir`` (tests → tmp_path).
_DEFAULT_DIR = Path(__file__).resolve().parent / "parquet"
_parquet_dir_override: Path | None = None


# ── Configuración del directorio ─────────────────────────────────────────────


def get_parquet_dir() -> Path:
    """Directorio donde viven los ``.parquet`` (override > env var > default)."""
    if _parquet_dir_override is not None:
        return _parquet_dir_override
    env = os.environ.get("FINANZIAS_PARQUET_DIR")
    return Path(env) if env else _DEFAULT_DIR


def set_parquet_dir(path: str | os.PathLike | None) -> None:
    """Fija (o resetea con ``None``) el directorio de parquets. Para tests."""
    global _parquet_dir_override
    _parquet_dir_override = Path(path) if path is not None else None


# ── Helpers internos ─────────────────────────────────────────────────────────


def _safe(token: str) -> str:
    """Sanitiza un token para nombre de archivo (tickers tipo ``BRK-B``/``^GSPC``).

    Reemplaza todo lo no-alfanumérico por ``_``. No necesita ser reversible: el
    ticker/period/interval siempre se conocen al leer (nunca se derivan del
    nombre). Colisiones son inviables en el universo de equities US.
    """
    return re.sub(r"[^A-Za-z0-9]", "_", str(token))


def file_key(ticker: str) -> str:
    """El token con que el ticker aparece en el **nombre del archivo** (``BRK-B`` → ``BRK_B``).

    Público para que quien indexe el directorio por nombre de archivo consulte con la misma
    función que escribe. Re-derivarlo por su cuenta —``ticker.upper()`` contra un índice de
    nombres— dejó a ``BRK-B`` fuera de ``cross_period_gaps`` sin que nada lo dijera (tarea 190).
    Es idempotente: ``file_key("BRK_B") == file_key("BRK-B")``.
    """
    return _safe(ticker.upper())


def path_for(ticker: str, period: str, interval: str) -> Path:
    """Ruta del parquet para la clave ``(ticker, period, interval)``."""
    fname = f"{file_key(ticker)}__{_safe(period)}__{_safe(interval)}.parquet"
    return get_parquet_dir() / fname


def _to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _from_iso(s: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _read_fetched_at(path: Path) -> datetime | None:
    """Lee ``fetched_at`` de la metadata del parquet (solo footer, barato)."""
    try:
        md = pq.read_schema(path).metadata or {}
        raw = md.get(_FETCHED_AT_KEY)
        return _from_iso(raw.decode()) if raw is not None else None
    except Exception:
        return None


def _restore_frame(path: Path) -> pd.DataFrame | None:
    """Lee el parquet completo → DataFrame con índice datetime (como el backend viejo)."""
    try:
        df = pq.read_table(path).to_pandas()
        df.index = pd.to_datetime(df.index)
        return df
    except Exception:
        log.exception("Parquet cache read failed for %s", path.name)
        return None


# ── Frescura para lectores directos (tarea 286) ──────────────────────────────
#
# Los consumidores vivos piden por `get_historical_data` con TTL y se refrescan solos. El
# riesgo es el script que lee con `read(..., ttl_hours=None)`: recibe lo que haya, aunque el
# frame haya terminado hace semanas (la 255 vio *«123 de 131 terminan el 2026-09-09»* y no
# lo avisó nada). Las 255 y 258 declaraban la frescura a mano; nada obligaba al próximo.
# Ahora el aviso sale de acá, una vez por proceso con nombre y fecha, y los siguientes van a
# DEBUG: un harness lee cientos de frames y repetirlo enterraría el log (la lección de la 289).
FRAME_MAX_ATRASO_RUEDAS = 5
_atraso_lock = threading.Lock()
_atraso_avisado = False

# ── El cohorte del harness está CONGELADO a propósito (tarea 463) ─────────────
#
# Los frames ``10y`` que leen los runners terminan el 2026-09-09 **a propósito**, no por un
# refresh que falló: las constantes de reproducción de los runners están ancladas a esa ventana
# (``WINDOW_LIVE``/``WINDOW_LEGACY`` de ``analysis/harness_config.py``, re-ancladas por la 157), y
# refrescar obliga a re-anclarlas y a recalcular el store de señales PIT (horas) para sumar poca
# muestra, porque la ventana ``10y`` rueda (T48). Hasta la 463 no lo decía nadie: el banner de
# cada corrida acusaba *«126 ticker(s) con el frame ATRASADO»* y toda corrida pedía
# ``--allow-stale-artifacts``, con lo que un ticker atrasado de verdad pasaba igual.
#
# Vive acá y no en ``harness_config`` porque los dos avisos que lo leen están en capas distintas
# y ``data/`` no importa de ``analysis/``. Que coincida con el fin de las anclas lo fija
# ``tests/test_cohorte_congelado_t463.py``: un refresh que re-ancle tiene que revisar esto.
COHORTE_PERIODO = "10y"
COHORTE_CONGELADO_AL = "2026-09-09"
COHORTE_DISPARADOR = (
    "un pre-registro que necesite muestra posterior al 2026-09-09; entonces se refresca con "
    "`scripts/refresh_cohort.py`, se recalcula el store PIT y se re-anclan las constantes de "
    "reproducción (tarea 157), y esta fecha se mueve con ellas"
)


def es_el_cohorte_congelado(period: str, fin) -> bool:
    """¿Es un frame del cohorte del harness que termina justo el día del congelamiento?"""
    return period == COHORTE_PERIODO and str(fin)[:10] == COHORTE_CONGELADO_AL


def _hoy() -> datetime:
    return datetime.now(timezone.utc)


def ruedas_de_atraso(df: pd.DataFrame, hoy: datetime) -> int:
    """Ruedas hábiles entre la última barra del frame y ``hoy`` (0 = termina hoy)."""
    if df is None or df.empty:
        return 0
    ultima = pd.Timestamp(df.index.max()).date()
    return max(0, int(np.busday_count(ultima, hoy.date())))


def _avisar_si_atrasado(ticker: str, period: str, df: pd.DataFrame) -> None:
    global _atraso_avisado
    atraso = ruedas_de_atraso(df, _hoy())
    if atraso <= FRAME_MAX_ATRASO_RUEDAS:
        return
    with _atraso_lock:
        primero = not _atraso_avisado
        _atraso_avisado = True
    fin = pd.Timestamp(df.index.max()).date()
    if primero and es_el_cohorte_congelado(period, fin):
        # El cohorte del harness: lo mismo que se mida no llega a hoy, pero no se refresca
        # por este aviso, sino con su disparador (tarea 463).
        log.warning(
            "parquet_cache: %s %s termina el %s, hace %d ruedas: es el cohorte del harness, "
            "CONGELADO a propósito (tarea 463), y lo que se mida sobre él no llega a hoy. Se "
            "refresca sólo con su disparador: %s. Los siguientes frames atrasados de este "
            "proceso van a DEBUG.",
            ticker,
            period,
            fin,
            atraso,
            COHORTE_DISPARADOR,
        )
    elif primero:
        log.warning(
            "parquet_cache: %s %s se lee directo (sin TTL) y termina el %s, hace %d ruedas: lo "
            "que se mida sobre él no llega a hoy. Refrescalo (`python scripts/refresh_cohort.py`) "
            "o declaralo. Los siguientes frames atrasados de este proceso van a DEBUG.",
            ticker,
            period,
            fin,
            atraso,
        )
    else:
        log.debug("parquet_cache: %s %s termina el %s (%d ruedas de atraso)", ticker, period, fin, atraso)


# Tarea 351: en Windows, ``os.replace`` sobre un destino que otro handle tiene abierto da
# ``PermissionError: [WinError 5] Acceso denegado`` — con ``open()``, con ``pq.ParquetFile``
# y con ``pa.memory_map`` (medido el 2026-10-16; DuckDB, con la consulta terminada, no). Y
# en la app hay lectores del mismo archivo en otros hilos: ``latest_1d``/``all_1d``/
# ``labelled_1d`` del guard de escala, de Home y del scan. Una lectura dura milisegundos,
# así que se reintenta con esperas crecientes (~1,5 s en total) antes de dar el write por
# perdido. Los cuatro casos del log (2026-10-08 y 09) fueron a segundos del arranque.
_ESPERAS_REPLACE = (0.05, 0.1, 0.2, 0.4, 0.8)


def _reemplazar(tmp: Path, path: Path, *, esperas=_ESPERAS_REPLACE, dormir=None) -> int:
    """``os.replace`` que espera a que se cierre un lector. Devuelve cuántos reintentos hizo.

    Sólo reintenta ``PermissionError``; si sigue al final, la levanta y el ``write`` la
    loguea como siempre (fail-open: queda el frame anterior).
    """
    dormir = dormir or time.sleep  # resuelto al llamar: los tests lo reemplazan
    for intento, espera in enumerate((*esperas, None)):
        try:
            os.replace(tmp, path)
            return intento
        except PermissionError:
            if espera is None:
                raise
            dormir(espera)
    raise AssertionError("inalcanzable")  # pragma: no cover


# ── API pública (drop-in del cache OHLCV) ────────────────────────────────────


def write(
    ticker: str,
    period: str,
    interval: str,
    df: pd.DataFrame,
    fetched_at: datetime | None = None,
) -> None:
    """Reemplaza (atómico) la entrada de cache para ``(ticker, period, interval)``.

    ``fetched_at`` se embebe en la metadata (default: ahora, UTC). Escribe a un
    temporal y hace ``os.replace`` → nunca deja un parquet a medias (regla 5).
    """
    if df is None or df.empty:
        return
    d = get_parquet_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        when = fetched_at or datetime.now(timezone.utc)
        # yfinance nombra el índice "Date" (1d) / "Datetime" (intradía); si viene
        # sin nombre, pyarrow lo guardaría como ``__index_level_0__`` y DuckDB no
        # tendría columna de fecha. Lo canonizamos a "Date" (no muta al caller).
        if df.index.name is None:
            df = df.rename_axis("Date")
        table = pa.Table.from_pandas(df, preserve_index=True)
        md = dict(table.schema.metadata or {})
        md[_FETCHED_AT_KEY] = _to_iso(when).encode()
        table = table.replace_schema_metadata(md)

        path = path_for(ticker, period, interval)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            pq.write_table(table, tmp, compression=_COMPRESSION)
            reintentos = _reemplazar(tmp, path)
            if reintentos:
                log.info(
                    "Parquet cache: %s reemplazado tras %d reintentos (destino abierto)",
                    path.name,
                    reintentos,
                )
        finally:
            if tmp.exists():
                with contextlib.suppress(OSError):
                    tmp.unlink()
    except Exception:
        log.exception("Parquet cache write failed for %s", ticker.upper())


def read(ticker: str, period: str, interval: str, ttl_hours: float | None) -> pd.DataFrame | None:
    """Frame cacheado fresco para ``(ticker, period, interval)`` o ``None``.

    Respeta el TTL igual que el backend SQLite: si ``fetched_at`` es más viejo que
    ``ttl_hours`` (o no se puede determinar) → miss. ``ttl_hours=None`` desactiva
    el chequeo de frescura.
    """
    path = path_for(ticker, period, interval)
    if not path.exists():
        return None
    if ttl_hours is not None:
        fetched = _read_fetched_at(path)
        if fetched is None:
            return None  # sin sello de frescura → tratamos como stale (refetch)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=ttl_hours)
        if fetched < cutoff:
            return None
    df = _restore_frame(path)
    if ttl_hours is None and df is not None and interval == "1d":
        _avisar_si_atrasado(ticker, period, df)
    return df


def _candidates_1d(ticker: str) -> list[Path]:
    """Parquets ``1d`` del ticker (cualquier period), del más fresco al más viejo."""
    d = get_parquet_dir()
    if not d.exists():
        return []
    t = file_key(ticker)
    suffix = _safe("1d")
    candidates = list(d.glob(f"{t}__*__{suffix}.parquet"))

    def _freshness(p: Path) -> datetime:
        f = _read_fetched_at(p)
        if f is not None:
            return f
        try:
            return datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        except OSError:
            return datetime.min.replace(tzinfo=timezone.utc)

    return sorted(candidates, key=_freshness, reverse=True)


def latest_1d(ticker: str) -> pd.DataFrame | None:
    """Frame ``1d`` más fresco del ticker sin importar el ``period`` (ancla de escala).

    Equivalente parquet de ``reference_close``: NO aplica TTL (staleness aceptable
    para anclar la escala del precio). Elige el candidato con el ``fetched_at``
    embebido más nuevo (fallback: mtime del archivo).
    """
    candidates = _candidates_1d(ticker)
    if not candidates:
        return None
    return _restore_frame(candidates[0])


def all_1d(ticker: str) -> list[pd.DataFrame]:
    """**Todos** los frames ``1d`` del ticker, del más fresco al más viejo.

    El par de ``latest_1d``, y existe para lo que aquél no puede hacer: **cruzar**
    los períodos en vez de elegir uno (tarea 63). Dos frames del mismo ticker que
    no coinciden en la escala son la única señal, disponible sin red y sin un
    provider nuevo, de que el cache **no puede arbitrar** — es el sanity bilateral
    de la tarea 14 un nivel más abajo, intra-proveedor.
    """
    out: list[pd.DataFrame] = []
    for p in _candidates_1d(ticker):
        df = _restore_frame(p)
        if df is not None:
            out.append(df)
    return out


def labelled_1d(ticker: str) -> list[tuple[str, pd.DataFrame]]:
    """``(etiqueta, frame)`` para cada parquet ``1d`` del ticker, del más fresco al más viejo.

    El par etiquetado de ``all_1d``, para la tarea **64**: cuando dos frames del
    mismo ticker discrepan en la escala, el aviso tiene que poder **nombrar cuál**
    — decir *"algo no cierra en NEE"* sin decir entre qué períodos deja al operador
    sin por dónde empezar.

    La etiqueta sale del **nombre del archivo** y por eso es el token sanitizado,
    no el ``period`` canónico (ver ``_safe``): para los periods que se usan acá
    —``1y``, ``2y``, ``5y``, ``10y``— coinciden, y aunque no coincidieran sirve
    igual para lo único que hace, que es identificar el archivo en un log.
    """
    out: list[tuple[str, pd.DataFrame]] = []
    for path in _candidates_1d(ticker):
        df = _restore_frame(path)
        if df is None:
            continue
        parts = path.stem.split("__")
        out.append((parts[1] if len(parts) > 2 else path.stem, df))
    return out


def invalidate(ticker: str) -> None:
    """Borra todos los parquets del ticker (cualquier period/interval)."""
    d = get_parquet_dir()
    if not d.exists():
        return
    t = _safe(ticker.upper())
    for p in d.glob(f"{t}__*.parquet"):
        try:
            p.unlink()
        except OSError:
            log.exception("Parquet invalidate failed for %s", p.name)


# ── Capa analítica DuckDB (window functions cross-ticker) ────────────────────


def parquet_glob(interval: str | None = None) -> str:
    """Glob para ``read_parquet`` en DuckDB. Filtra por interval si se pasa."""
    d = get_parquet_dir()
    if interval:
        return str(d / f"*__{_safe(interval)}.parquet")
    return str(d / "*.parquet")


def scan(sql: str, params: list | None = None) -> pd.DataFrame:
    """Corre SQL DuckDB sobre los parquets y devuelve un DataFrame.

    El FROM debe usar ``read_parquet(...)`` con ``parquet_glob(...)`` como
    parámetro. Para saber de qué ticker es cada fila, pasar ``filename=true`` a
    ``read_parquet`` (el ticker vive en el nombre de archivo, no como columna).

    Ejemplo (retorno diario por ticker con LAG):
        scan(
            "SELECT filename, \"Close\" / LAG(\"Close\") OVER "
            "(PARTITION BY filename ORDER BY \"Date\") - 1 AS ret "
            "FROM read_parquet(?, filename=true)",
            [parquet_glob("1d")],
        )
    """
    import duckdb

    con = duckdb.connect()
    try:
        return con.execute(sql, params or []).fetch_df()
    finally:
        con.close()
