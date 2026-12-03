"""Cómo se guarda lo recolectado: noticias con su dedup y una foto de consenso por día (tarea 486).

Mudado tal cual desde ``scripts/harvest_catalysts.py``, que lo re-exporta. Lo usan los tres
caminos que escriben ``news_events`` y ``analyst_estimate_snapshots``: el harvest, la
importación de la nube (``data/nube_sync.py``, la 356) y las noticias a demanda de la opinión de
Claude (``analysis/opinion_claude.py``). Los dos últimos lo importaban de un script, y con su
nombre privado: un cambio en el harvest podía romperlos sin que ningún test del harvest lo viera.

Los dos inserts pierden el ``_`` (``insert_news_if_new``, ``insert_estimate_if_new_today``): son
la interfaz de este módulo. El script los re-exporta también con el nombre de antes, y **los llama
por el módulo**, así que un test que quiera cambiarlos los parchea acá —en el módulo dueño— y lo
ven los tres caminos. Parcharlos en el script no lo ve nadie; lo fija
``tests/test_guardar_recolectado_t486.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from config.logging_config import get_logger
from database.models import AnalystEstimateSnapshot, NewsEvent, utcnow_naive

log = get_logger(__name__)


# Tracking query params that don't identify the article — dropped so the same
# story arriving via two sources/feeds with different campaign tags collapses.
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ncid", "cmp", "_ga", "guccounter"}


def canonical_url(url: str | None) -> str | None:
    """
    Normalize a URL into a stable dedup key.

    Forces https, lowercases + de-``www``s the host, strips tracking query
    params, drops the fragment and any trailing slash. Returns None for a falsy
    or scheme-less/host-less string. Best-effort: on any parse error it falls
    back to the lowercased raw string so a weird URL still dedups against itself.
    """
    if not url or not str(url).strip():
        return None
    raw = str(url).strip()
    try:
        s = urlsplit(raw)
        if not s.netloc:
            return None
        host = s.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        q = [
            (k, v)
            for k, v in parse_qsl(s.query, keep_blank_values=False)
            if not k.lower().startswith(_TRACKING_PREFIXES) and k.lower() not in _TRACKING_KEYS
        ]
        q.sort()
        path = s.path.rstrip("/")
        return urlunsplit(("https", host, path, urlencode(q), ""))
    except Exception:
        return raw.lower()


# Tarea 280: dos copias de la misma nota por canales distintos llegan con ~1 h de diferencia
# (mediana medida); un titular genérico que se repite días después es otra noticia.
_VENTANA_DUP_CERCANO = timedelta(hours=24)


def _duplicado_cercano(session, item) -> bool:
    """¿Ya hay una nota del mismo ticker con el mismo título normalizado a < 24 h? (tarea 280)"""
    if item.published_at is None or not item.title:
        return False
    from data.news_sources import _norm_title

    p = item.published_at.replace(tzinfo=None) if item.published_at.tzinfo else item.published_at
    titulo = _norm_title(item.title)
    candidatos = (
        session.query(NewsEvent.title)
        .filter(NewsEvent.ticker == item.ticker)
        .filter(NewsEvent.published_at >= p - _VENTANA_DUP_CERCANO)
        .filter(NewsEvent.published_at <= p + _VENTANA_DUP_CERCANO)
        .all()
    )
    return any(_norm_title(t) == titulo for (t,) in candidatos)


def insert_news_if_new(
    session,
    item,
    seen: set[str],
    seen_urls: set[str],
    *,
    h: str | None = None,
    fetched_at: datetime | None = None,
) -> bool:
    """
    Insert a NewsItem unless it's a duplicate. Returns True if new.

    Two dedup layers:
      1. URL: the same article URL (canonicalized) from any source collapses —
         catches a story carried by both Finnhub and Yahoo in the same run,
         where the titles differ so ``content_hash`` would not catch it.
      2. content_hash: (ticker, normalized title, hour) — the original guard for
         items without a URL or with differing URLs but the same headline.
      3. Tarea 280: mismo ticker y mismo título normalizado a menos de
         ``_VENTANA_DUP_CERCANO`` de un guardado, de CUALQUIER fuente. La misma nota de
         Yahoo entraba dos veces —por yfinance y por Finnhub, con URLs distintas y una
         hora de diferencia, así que caía en otra hora del hash—: 1.988 pares, el 2,7%
         de la tabla (``docs/auditoria_datos_2026-10-02.md`` [D-1]).
    Both are checked in-run (the sets) and against already-stored rows; la 3 sólo contra
    la DB, que ya incluye lo de esta corrida porque cada insert hace ``flush``.

    ``h`` y ``fetched_at`` los pasa la importación de la nube (tarea 356): el hash que la
    Lambda calculó al capturar —para una nota sin fecha, ``content_hash`` usa el día en que
    se lo llama, y re-calcularlo al importar daría otro— y su ``capturado_at`` (§6.1: el
    dato se estampa al recolectar, no al importar). Sin ellos, lo de siempre.
    """
    cu = canonical_url(item.url)
    if cu is not None and cu in seen_urls:
        return False
    h = h or item.content_hash()
    if h in seen:
        return False
    seen.add(h)
    if cu is not None:
        seen_urls.add(cu)
    exists = session.query(NewsEvent.id).filter(NewsEvent.content_hash == h).first()
    if exists is not None:
        return False
    if item.url is not None:
        url_dup = session.query(NewsEvent.id).filter(NewsEvent.url == item.url).first()
        if url_dup is not None:
            return False
    if _duplicado_cercano(session, item):
        return False
    session.add(
        NewsEvent(
            ticker=item.ticker,
            title=item.title,
            content=item.content,
            source=item.source,
            url=item.url,
            published_at=item.published_at,
            fetched_at=fetched_at or utcnow_naive(),
            content_hash=h,
        )
    )
    session.flush()  # surface IntegrityError early; keeps the dedup honest
    return True


def insert_estimate_if_new_today(
    session, snap, today: datetime, *, fetched_at: datetime | None = None
) -> bool:
    """Insert one EstimateSnapshot per (ticker, metric, period_label, day). Returns True if new.

    **Dos capas, y la de abajo es la que manda (tarea 203).** La consulta previa es
    el camino rápido: evita el INSERT cuando la fila del día ya está, que es el caso
    normal de re-correr el harvest. Pero compara el datetime **exacto**, así que por
    sí sola no ve una fila del mismo día estampada con otra hora — y no es atómica.
    Lo que garantiza el invariante es el índice único por expresión
    ``ux_est_ticker_metric_period_dia``, sobre ``date(snapshot_date)``.

    Por eso el INSERT es ``ON CONFLICT DO NOTHING``: si la fila del día ya está (con otra
    hora, o la metió otro escritor en el medio), el índice la frena y se cuenta como
    duplicado, sin abortar la transacción del ticker ni llevarse puestas sus noticias (la
    fase 2 persiste news + estimates del mismo ticker en una sola sesión).

    **Era un savepoint, y no servía (tarea 363).** pysqlite no emite ``BEGIN`` antes de un
    ``SAVEPOINT``: en un ticker sin noticias nuevas el ``begin_nested()`` era el primer
    write, abría la transacción él y su ``RELEASE`` la commiteaba, fila por fila. Un error
    a mitad del ticker dejaba guardadas sus primeras filas mientras el reporte lo contaba
    como ``failed``. El INSERT, en cambio, hace que pysqlite abra la transacción de verdad.

    ``fetched_at`` lo pasa la importación de la nube (tarea 356) con su ``capturado_at``;
    ``today`` es entonces el día de esa captura, no el de la importación (§6.1).
    """
    exists = (
        session.query(AnalystEstimateSnapshot.id)
        .filter(AnalystEstimateSnapshot.ticker == snap.ticker)
        .filter(AnalystEstimateSnapshot.metric == snap.metric)
        .filter(AnalystEstimateSnapshot.period_label == snap.period_label)
        .filter(AnalystEstimateSnapshot.snapshot_date == today)
        .first()
    )
    if exists is not None:
        return False
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    res = session.execute(
        sqlite_insert(AnalystEstimateSnapshot)
        .values(
            ticker=snap.ticker,
            metric=snap.metric,
            period_label=snap.period_label,
            consensus_value=snap.consensus_value,
            num_analysts=snap.num_analysts,
            snapshot_date=today,
            fetched_at=fetched_at or utcnow_naive(),
        )
        .on_conflict_do_nothing()
    )
    if res.rowcount == 0:
        # El índice la frenó: la fila del día ya existe con otro sello de hora.
        # Es exactamente el caso que el chequeo de arriba no puede ver.
        log.debug(
            "snapshot duplicado frenado por el indice: %s/%s/%s @ %s",
            snap.ticker,
            snap.metric,
            snap.period_label,
            today.date(),
        )
        return False
    return True
