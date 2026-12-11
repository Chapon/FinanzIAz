"""
Database models for FinanzIAs investment tracker.
Uses SQLAlchemy ORM with SQLite backend.

Session usage
-------------
Prefer the ``session_scope()`` context manager for new code:

    from database.models import session_scope
    with session_scope() as session:
        ...
        # commit happens automatically on success;
        # rollback + re-raise on exception; close always.

The legacy ``get_session()`` helper still exists for incremental migration —
remember to wrap its usage in try/finally and call ``session.close()``.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    event,
    text,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    scoped_session,
    sessionmaker,
)
from sqlalchemy.orm import (
    Session as SASession,
)

_DB_DEFAULT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "finanzias.db")
# ``FINANZIAS_DB_PATH`` redirige la DB entera (tarea 108). Existe por una razón
# concreta: ``_guard_real_db`` (el fixture autouse de la suite) rebindea ``ENGINE``
# **en este proceso**, y un test que abre un **subproceso** —el escenario de la 82 es
# el que hay hoy— importa este módulo sin conftest, se queda con la ruta de acá y
# **toca la ``finanzias.db`` real**. Medido: en un checkout limpio la crea, vacía, en
# la raíz del repo; y eso fue lo que tuvo el job ``pytest`` del CI rojo 12 corridas
# (tarea 107). El entorno es lo único que un subproceso hereda solo.
#
# ``or`` y no ``os.environ.get(..., default)``, a propósito: la variable **vacía**
# tiene que caer al default. Es el borde exacto que se arregló en la 82 —donde
# ``FINANZIAS_DISABLE_TICKER_FETCH=0`` *prendía* el apagado— y acá una ruta vacía no
# significa nada útil: siempre hace falta una DB. (Distinto de ``FINANZIAS_LOG_FILE``,
# donde el vacío **sí** significa algo: "sin archivo".)
DB_PATH = os.environ.get("FINANZIAS_DB_PATH") or _DB_DEFAULT
# ``check_same_thread=False`` permits a single connection to be reused across
# threads — safe for SQLite as long as we serialise writes (which SQLAlchemy's
# default transactional flow does). Required by the paper-trading scheduler
# that runs scans on QThreads.
ENGINE = create_engine(
    f"sqlite:///{DB_PATH}",
    echo=False,
    # ``timeout`` (segundos) define cuánto espera una conexión por el lock de
    # escritura antes de levantar "database is locked". El default de sqlite3
    # es 5s; lo subimos para tolerar scans/harvests largos concurrentes.
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(ENGINE, "connect")
def _set_sqlite_pragma(dbapi_conn, _connection_record):
    """
    Configura cada conexión SQLite nueva para minimizar 'database is locked':

    - ``journal_mode=WAL``: permite lectores concurrentes con un escritor
      activo (el modo ``DELETE`` por defecto bloquea lectura y escritura).
    - ``busy_timeout``: a nivel SQLite, espera por el lock en vez de fallar
      de inmediato (refuerza el ``timeout`` de connect_args).
    - ``synchronous=NORMAL``: seguro bajo WAL y bastante más rápido en escritura.
    """
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")  # milisegundos
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


# Single sessionmaker bound to the engine. Re-using one factory is more
# efficient than re-building it on every ``get_session()`` call.
SessionLocal = sessionmaker(bind=ENGINE, autoflush=False, expire_on_commit=False)

# Thread-local session registry. Useful in long-running background jobs
# (paper-trading scheduler, alert checker) that want a single session per
# thread instead of opening one per call. Always remember to call
# ``ScopedSession.remove()`` when the thread exits or after a logical unit
# of work, otherwise the connection stays bound.
ScopedSession = scoped_session(SessionLocal)


class Base(DeclarativeBase):
    pass


def utcnow_naive() -> datetime:
    """
    Naive UTC timestamp for column defaults.

    All ``DateTime`` columns in this schema are timezone-naive (we never
    declared ``DateTime(timezone=True)``), so historical rows are stored
    as naive UTC. ``datetime.utcnow`` was the obvious source but is
    deprecated as of Python 3.12 with a removal scheduled for the future.

    This helper returns the same value (year/month/day/h/m/s, no tzinfo)
    by going through ``datetime.now(timezone.utc)`` and stripping the
    tzinfo, so on-disk values stay binary-compatible with what
    ``datetime.utcnow`` was producing before.

    Usage::

        created_at = Column(DateTime, default=utcnow_naive)
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Portfolio(Base):
    """Represents a named investment portfolio."""

    __tablename__ = "portfolios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(10), default="USD")
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    positions = relationship("Position", back_populates="portfolio", cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="portfolio", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Portfolio(name={self.name})>"


class Position(Base):
    """Represents a stock holding within a portfolio."""

    __tablename__ = "positions"
    __table_args__ = (Index("ix_positions_portfolio_ticker", "portfolio_id", "ticker"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("portfolios.id"), nullable=False, index=True
    )
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    company_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    avg_buy_price: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str | None] = mapped_column(String(10), default="USD")
    sector: Mapped[str | None] = mapped_column(String(100), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)

    purchase_date: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )  # actual date the shares were bought

    portfolio = relationship("Portfolio", back_populates="positions")
    transactions = relationship("Transaction", back_populates="position", cascade="all, delete-orphan")

    @property
    def total_invested(self):
        return self.quantity * self.avg_buy_price

    def __repr__(self):
        return f"<Position(ticker={self.ticker}, qty={self.quantity})>"


class Transaction(Base):
    """Records of individual buy/sell transactions."""

    __tablename__ = "transactions"
    __table_args__ = (Index("ix_transactions_position_date", "position_id", "date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    position_id: Mapped[int] = mapped_column(Integer, ForeignKey("positions.id"), nullable=False, index=True)
    transaction_type: Mapped[str] = mapped_column(String(10), nullable=False)  # "BUY" or "SELL"
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    fees: Mapped[float | None] = mapped_column(Float, default=0.0)
    date: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    position = relationship("Position", back_populates="transactions")

    @property
    def total_value(self):
        # `fees` es nullable (default 0.0): una fila con NULL —solo alcanzable por
        # un INSERT crudo, no por el ORM— hacia reventar esto con TypeError. Se
        # trata como 0.0, que es el valor de ausencia que declara la propia
        # columna. Unico camino afectado: el que hoy se cae.
        return self.quantity * self.price + (self.fees or 0.0)

    def __repr__(self):
        return f"<Transaction({self.transaction_type} {self.quantity} @ {self.price})>"


class Alert(Base):
    """Price alert for a specific ticker."""

    __tablename__ = "alerts"
    __table_args__ = (
        # Hot path: AlertManager.check_alerts filters on is_active + portfolio_id.
        Index("ix_alerts_active_portfolio", "is_active", "portfolio_id"),
        Index("ix_alerts_ticker_active", "ticker", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("portfolios.id"), nullable=False, index=True
    )
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    alert_type: Mapped[str] = mapped_column(String(20), nullable=False)  # "ABOVE" | "BELOW"
    target_value: Mapped[float] = mapped_column(Float, nullable=False)
    is_active: Mapped[bool | None] = mapped_column(Boolean, default=True, index=True)
    # ALRT1: estado "pausada" separado de is_active (que ya significa "disparada"
    # cuando es False). Una alerta pausada no se evalúa en check_alerts.
    is_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)

    portfolio = relationship("Portfolio", back_populates="alerts")

    def __repr__(self):
        return f"<Alert({self.ticker} {self.alert_type} {self.target_value})>"


class PriceCache(Base):
    """Cache for recently fetched prices to reduce API calls."""

    __tablename__ = "price_cache"
    # UN solo índice, y está medido (tarea 81). El compuesto sirve a los tres
    # consumidores reales: ``get_current_price`` (ticker + ventana de TTL,
    # ordenado por fecha), el batch (``ticker IN`` + ventana) y el delete por
    # ticker de ``market_data_service`` — este último con COVERING INDEX, o sea
    # sin tocar la tabla.
    #
    # Los otros dos que se declaraban se sacaron porque **nadie los usaba**, y no
    # por criterio: se midió el plan con y sin ellos. ``ix_price_cache_ticker``
    # (4,6 MB) es prefijo del compuesto, así que su único plan lo cubre el
    # compuesto igual. ``ix_price_cache_fetched_at`` (13,5 MB) parecía tener un
    # consumidor nuevo —el archivador de la 81, que filtra por ``fetched_at <
    # corte``— y **no lo tiene**: SQLite escanea igual, con la tabla entera y con
    # la tabla podada, porque el rango selecciona demasiado. 18,1 MB sobre una
    # tabla que crece ~125k filas/mes.
    __table_args__ = (Index("ix_price_cache_ticker_fetched", "ticker", "fetched_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    def __repr__(self):
        return f"<PriceCache({self.ticker} @ {self.price})>"


class DividendCache(Base):
    """
    Stores total dividend income per ticker since a given purchase date.
    Refreshed on demand — not on every price update.
    """

    __tablename__ = "dividend_cache"
    __table_args__ = (Index("ix_dividend_cache_ticker_since", "ticker", "since_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    since_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # purchase date of position
    total_per_share: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # cumulative $/share
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    def __repr__(self):
        return f"<DividendCache({self.ticker} ${self.total_per_share}/share since {self.since_date.date()})>"


class DividendCalendarCache(Base):
    """Calendario de ex-dates por ticker: una fila por (ticker, ex_date) — tarea 221.

    **Por qué no alcanzaba ``DividendCache``**, que es la tabla de al lado y guarda
    dividendos del mismo proveedor: guarda el **acumulado desde una fecha hasta hoy**
    (``total_per_share``) con un TTL de ``DIVIDEND_CACHE_HOURS`` = 6 h. Esa forma
    responde *"¿cuánto cobró esta posición abierta?"*, que es lo que necesita la
    pestaña de cartera real (``ui/portfolio_tab.py``), y **no** responde *"¿cuánto
    devengó entre estas dos fechas?"*, que es lo que necesita el VS SPY.

    Sacar un intervalo del acumulado obliga a restar dos filas —``since(t0) −
    since(t1)``— y eso es frágil justo donde importa: las dos filas se fetchean en
    momentos distintos, así que un ex-date que caiga entre los dos fetches corrompe
    la resta **sin error y sin log**. Con el calendario, cualquier intervalo se suma
    directo.

    Y el TTL sobra: un ex-date pasado **no cambia**. Lo único que caduca es el borde
    derecho (si apareció un ex-date nuevo), así que la frescura se evalúa sobre
    ``fetched_at`` del ticker y no sobre cada fila.

    ``amount`` es en dólares por acción **ajustado por los splits posteriores**, que es
    como lo devuelve ``yfinance`` (``Ticker.dividends``). Acá decía lo contrario hasta la
    tarea 331, y los datos lo desmienten: NVDA, ex-date 2024-03-05, guarda **0.004**; lo
    pagado ese día fue $0,04 por acción, y $0,004 es ese monto llevado al split 10:1 de
    junio de 2024. La migración ``0013`` repite la frase vieja en un comentario.

    **Por qué importa:** quien multiplique este monto por acciones tiene que usar acciones
    **ajustadas** por los mismos splits. La cartera real lo hace (``database/lotes.py``
    guarda NVDA en acciones de hoy, tarea 324); el motor paper **no** para una posición
    comprada antes de un split (tarea 333). «Des-ajustar» las cantidades de la 324 por
    creerle a la frase vieja multiplicaría por 10 los dividendos de NVDA anteriores al split.
    """

    __tablename__ = "dividend_calendar_cache"
    __table_args__ = (
        # UNIQUE y no un índice común: el invariante es "una fila por ex-date". Sin
        # esto, dos warm-ups concurrentes duplican la fila y el devengado sale al
        # DOBLE — un error que se lee como rendimiento, no como bug (tarea 203).
        Index("ux_divcal_ticker_exdate", "ticker", "ex_date", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    ex_date: Mapped[str] = mapped_column(String(10), nullable=False)  # 'YYYY-MM-DD'
    amount: Mapped[float] = mapped_column(Float, nullable=False)  # $/acción
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    def __repr__(self):
        return f"<DividendCalendarCache({self.ticker} ${self.amount}/share ex {self.ex_date})>"


class HistoricalDataCache(Base):
    """
    Cache for OHLCV historical data to avoid repeated yfinance downloads.
    Keyed by (ticker, period, interval). At most one entry per combination.
    """

    __tablename__ = "historical_data_cache"
    __table_args__ = (Index("ix_hist_cache_key", "ticker", "period", "interval"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    period: Mapped[str] = mapped_column(String(10), nullable=False)  # e.g. "1y", "6mo"
    interval: Mapped[str] = mapped_column(String(10), nullable=False)  # e.g. "1d", "1h"
    data_json: Mapped[str] = mapped_column(
        Text, nullable=False
    )  # DataFrame serialized via to_json(orient="split")
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    def __repr__(self):
        return f"<HistoricalDataCache({self.ticker} {self.period}/{self.interval} @ {self.fetched_at})>"


class EarningsCache(Base):
    """
    Cache for the next scheduled earnings date per ticker (T08 earnings gate).

    Populated from ``yfinance.Ticker(t).calendar``. Refreshed on a 24h TTL
    (enforced at read time via ``fetched_at``). ``earnings_date`` is nullable:
    a row with NULL means "we asked Yahoo recently and it had no calendar /
    no upcoming earnings". Caching the negative result too prevents hammering
    the API for tickers Yahoo doesn't cover.
    """

    __tablename__ = "earnings_cache"
    __table_args__ = (Index("ix_earnings_cache_ticker_fetched", "ticker", "fetched_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    earnings_date: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )  # next upcoming earnings; NULL = unknown/none
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive, index=True)

    def __repr__(self):
        when = self.earnings_date.date() if self.earnings_date else "none"
        return f"<EarningsCache({self.ticker} next={when} @ {self.fetched_at})>"


class AnalystDataCache(Base):
    """
    Cache persistente de recomendaciones de analistas + price targets.

    Sobrevive a reinicios de la app (a diferencia del cache in-memory previo).
    TTL típica: 24h (los analistas no actualizan recos intraday). Almacenamos
    el dict completo de ``get_analyst_data`` serializado como JSON — incluye
    las listas mensuales de buckets y los price targets normalizados.

    Un ticker tiene a lo sumo una fila vigente; al escribir reemplazamos la
    anterior para mantener la tabla acotada (~500 filas en estado estable
    cuando se escaneó SP500 completo).
    """

    __tablename__ = "analyst_data_cache"
    __table_args__ = (Index("ix_analyst_cache_ticker_fetched", "ticker", "fetched_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    data_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON-serialized dict de get_analyst_data
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive, index=True)

    def __repr__(self):
        return f"<AnalystDataCache({self.ticker} @ {self.fetched_at})>"


class CompanyInfoCache(Base):
    """Cache persistente de metadata de compañía (nombre / sector / industria).

    ``get_company_info`` hace un scrape lento de ``yfinance.Ticker(t).info`` (con
    hard-timeout). Antes se re-pegaba a la red en cada llamada; ahora se cachea
    con TTL largo (la clasificación sectorial no cambia intraday). Habilita, entre
    otras cosas, la **exposición sectorial** del panel de concentración (V2) sin
    tocar la red desde la pestaña read-only de Métricas.

    Un ticker tiene a lo sumo una fila vigente (upsert por ticker). ``sector`` es
    nullable: una fila con NULL/"N/A" es un resultado negativo cacheado (Yahoo no
    devolvió sector) para no re-scrapear.
    """

    __tablename__ = "company_info_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(100), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive, index=True)

    def __repr__(self):
        return f"<CompanyInfoCache({self.ticker} sector={self.sector} @ {self.fetched_at})>"


class NewsEvent(Base):
    """
    Noticia cruda capturada *point-in-time* (Sprint 5 · T-CAT-0).

    Append-only: una fila por (noticia, fuente) **observada**. El valor de la
    tabla está en la serie temporal de observaciones (``fetched_at``), no en el
    último estado — nunca se sobrescribe la noticia cruda.

    Los campos de clasificación (``event_type``, ``sentiment``,
    ``classifier_confidence``, ``classified_at``, ``classified_by``) quedan
    NULL hasta que T-CAT-2 (clasificador LLM) los rellena con un UPDATE in-place. Esa es la única
    excepción al append-only y es segura: añade metadata, no altera la
    observación cruda.

    ``content_hash`` (sha1 de ticker | título-normalizado | published_at) es
    UNIQUE → da idempotencia barata: re-correr el harvester el mismo día no
    duplica filas.
    """

    __tablename__ = "news_events"
    __table_args__ = (
        Index("ix_news_ticker_published", "ticker", "published_at"),
        Index("ix_news_content_hash", "content_hash", unique=True),
        Index("ix_news_unclassified", "event_type"),
        # Tarea 509: el dedup del harvest busca cada noticia por URL. Sin índice era un SCAN de la
        # tabla (53 ms con 148 mil filas), adentro de la transacción de cada ticker y con el lock
        # tomado: la fase 2 del 2026-12-09 tuvo la base ~4 min, y la opinión de AV no pudo escribir.
        Index("ix_news_url", "url"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # summary o cuerpo si la fuente lo provee
    source: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # "yfinance" (hasta 2026-10-01), "yfinance:search" (tarea 357), "sec_8k", "finnhub:<Outlet>"
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )  # timestamp que declara la fuente
    fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=utcnow_naive, index=True
    )  # cuándo LO VIMOS
    content_hash: Mapped[str] = mapped_column(String(40), nullable=False)

    # Rellenados por T-CAT-2. NULL = sin clasificar todavía.
    event_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(12), nullable=True)  # positive / neutral / negative
    classifier_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    classified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Backend que produjo el label ("heuristic" / "ollama" / "llm" / "fallback"; con sufijo
    # "-7n" desde la tarea 259: el LLM calificó el tono en 7 niveles, score = nivel/3).
    # T7.4: habilita QA por backend y detectar corridas con Ollama caído a posteriori.
    classified_by: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # OPS1(a): polaridad numérica point-in-time (misma llamada del classify, costo
    # marginal ~cero). sentiment_score ∈ [-1,+1], relevance ∈ [0,1]. NULL = fila
    # clasificada antes de OPS1. NO entra a ninguna decisión (regla 3): es
    # acumulación de dato point-in-time para el meta-modelo (tarea 9).
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    relevance: Mapped[float | None] = mapped_column(Float, nullable=True)

    def __repr__(self):
        return f"<NewsEvent({self.ticker} [{self.source}] {self.title[:40]!r})>"


class AnalystEstimateSnapshot(Base):
    """
    Snapshot diario del consenso de analistas por ticker+métrica (T-CAT-0).

    Append-only: a lo sumo una fila por (ticker, metric, period_label, día).
    La serie de snapshots es lo que permite, post-earnings, leer el consenso
    *tal como estaba el día antes del evento* → base del surprise score
    (T-CAT-5). yfinance solo expone el consenso **actual**, así que la única
    vía gratis a la historia point-in-time es snapshotearlo nosotros a diario.

    ``snapshot_date`` se guarda truncado a medianoche para que el chequeo
    "¿ya tomé snapshot hoy?" sea una igualdad exacta.

    **Tarea 203 — el "a lo sumo una fila por día" lo garantiza el ESQUEMA.** Antes
    lo sostenía sólo ``harvest_catalysts._insert_estimate_if_new_today()``, un
    *read-then-write* en Python: no es atómico, y sobre todo compara el datetime
    **exacto**, así que un escritor que estampara ``snapshot_date`` con hora —o en
    UTC contra un local— no encontraba la fila que ya estaba y **duplicaba en
    silencio**. Funcionaba porque hay **un solo escritor**; la tarea 196 propone el
    segundo. La hermana ``news_events`` ya tenía su UNIQUE (``content_hash``).

    El índice es **por expresión** y eso no es cosmético: un
    ``UNIQUE (ticker, metric, period_label, snapshot_date)`` a secas **no arregla
    el defecto**, porque compara el mismo datetime exacto que comparaba el Python.
    Hace falta ``date(snapshot_date)`` para que la clave sea el **día calendario**.
    Y ``COALESCE(period_label, '')`` porque la columna es nullable y SQLite trata
    cada NULL como distinto: sin eso, dos filas con ``period_label`` NULL del mismo
    día pasan las dos (hoy no hay ninguna NULL, pero el esquema las permite).
    """

    __tablename__ = "analyst_estimate_snapshots"
    __table_args__ = (
        Index("ix_est_ticker_metric_date", "ticker", "metric", "snapshot_date"),
        Index(
            "ux_est_ticker_metric_period_dia",
            text("ticker"),
            text("metric"),
            text("COALESCE(period_label, '')"),
            text("date(snapshot_date)"),
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    metric: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # "eps", "revenue", "rec_mean", "price_target"
    period_label: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )  # "0q","+1q","0y","+1y" o "2026-09"
    consensus_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_analysts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snapshot_date: Mapped[datetime | None] = mapped_column(
        DateTime, default=utcnow_naive, index=True
    )  # día de observación (medianoche)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)

    def __repr__(self):
        d = self.snapshot_date.date() if self.snapshot_date else "?"
        return f"<AnalystEstimateSnapshot({self.ticker} {self.metric}/{self.period_label}={self.consensus_value} @ {d})>"


class ClaudeOpinion(Base):
    """Una opinión de Claude sobre una acción, pedida desde la pestaña Análisis (tarea 320).

    **Display-only** (regla 3): ningún gate, sizing ni scan la lee. Se guarda para **medir** si
    acierta (la tarea 321): por eso se registran la recomendación, el precio del momento y los
    datos que se le mandaron, tal cual. Una por ticker y día (UNIQUE): pedirla de nuevo el mismo
    día la reemplaza, y la medición no cuenta dos veces la misma decisión. La reemplazada no se
    pierde: pasa antes a ``claude_opinions_reemplazadas`` (tarea 438).
    """

    __tablename__ = "claude_opinions"
    __table_args__ = (Index("ux_claude_opinions_ticker_fecha", "ticker", "fecha", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    fecha: Mapped[str] = mapped_column(String(10), nullable=False)  # 'YYYY-MM-DD', día local del pedido
    creado_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)
    recomendacion: Mapped[str] = mapped_column(String(10), nullable=False)  # COMPRAR | MANTENER | VENDER
    confianza: Mapped[int] = mapped_column(Integer, nullable=False)
    precio: Mapped[float | None] = mapped_column(Float, nullable=True)
    modelo: Mapped[str | None] = mapped_column(String(60), nullable=True)
    respuesta_json: Mapped[str] = mapped_column(Text, nullable=False)
    datos_json: Mapped[str] = mapped_column(Text, nullable=False)
    segundos: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Tarea 433: con qué código salió (``config.codigo``). NULL en las filas anteriores: no se sabe.
    codigo_commit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    codigo_wip: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


# Las columnas que se copian al histórico: todas las de la opinión menos su id.
COLUMNAS_OPINION = (
    "ticker",
    "fecha",
    "creado_at",
    "recomendacion",
    "confianza",
    "precio",
    "modelo",
    "respuesta_json",
    "datos_json",
    "segundos",
    "codigo_commit",
    "codigo_wip",
)


class ClaudeOpinionReemplazada(Base):
    """Una opinión de Claude que se reemplazó al pedirla de nuevo el mismo día (tarea 438).

    ``claude_opinions`` sigue con una por ``(ticker, día)`` —la medición de la 321 cuenta ésa, la
    última— y la que se pisa se copia acá antes, entera. El 2026-11-11 la de MU se pisó dos veces y
    con ella la evidencia de origen de ocho tareas. **Display-only**, como la otra: nada la lee para
    decidir.
    """

    __tablename__ = "claude_opinions_reemplazadas"
    __table_args__ = (Index("ix_claude_opinions_reemplazadas_ticker_fecha", "ticker", "fecha"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    opinion_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # el id en claude_opinions
    reemplazada_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    fecha: Mapped[str] = mapped_column(String(10), nullable=False)
    creado_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    recomendacion: Mapped[str] = mapped_column(String(10), nullable=False)
    confianza: Mapped[int] = mapped_column(Integer, nullable=False)
    precio: Mapped[float | None] = mapped_column(Float, nullable=True)
    modelo: Mapped[str | None] = mapped_column(String(60), nullable=True)
    respuesta_json: Mapped[str] = mapped_column(Text, nullable=False)
    datos_json: Mapped[str] = mapped_column(Text, nullable=False)
    segundos: Mapped[float | None] = mapped_column(Float, nullable=True)
    codigo_commit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    codigo_wip: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class CloudImportCursor(Base):
    """Hasta qué día se bajó cada tipo de lo que juntó la nube (tarea 356, §11.5 del doc de la 196).

    Una fila por tipo (``consenso``, ``noticia``). ``ultimo_dia_importado`` es el día de
    captura UTC (el de la ``pk`` de DynamoDB) **completo**: se escribe en la misma
    transacción que las filas de ese día, así que un corte a mitad de un día no lo mueve.
    La sincronización siguiente **re-lee** ese día, porque la Lambda puede seguir
    escribiéndolo después de la última importación.
    """

    __tablename__ = "cloud_import_cursor"

    tipo: Mapped[str] = mapped_column(String(20), primary_key=True)
    ultimo_dia_importado: Mapped[str] = mapped_column(String(10), nullable=False)  # 'YYYY-MM-DD', UTC
    importado_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow_naive)


class FailedTicker(Base):
    """
    Registro de tickers que fallaron al consultar Yahoo Finance.

    Permite:
    - Saltar tickers conocidos como inválidos antes del bulk fetch (whitelist
      negativa) para reducir ruido en logs.
    - Mostrar al usuario qué símbolos están fallando y por qué.
    - Permitir reintento manual (limpia el registro y vuelve a probar).

    El campo ``status`` se usa así:
    - "failing"  → ticker que sigue fallando, debe omitirse.
    - "retry"    → el usuario pidió reintentar, debe volver a probarse.
    - "ignored"  → el usuario marcó este ticker como permanente para ignorar.
    """

    __tablename__ = "failed_tickers"
    # NOTE: the ticker column declares ``unique=True, index=True`` which is
    # enough — SQLAlchemy auto-generates ``ix_failed_tickers_ticker`` from it.
    # An explicit ``Index(...)`` here would collide on ``create_all`` ("index
    # already exists"), which is exactly what broke the in-memory test DB
    # when both index definitions tried to run.

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_operation: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )  # "price", "historical", "analyst", "validate", "serie_congelada" (tarea 369)
    fail_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)
    last_failed_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), default="failing", nullable=False, index=True)

    def __repr__(self):
        return f"<FailedTicker({self.ticker} status={self.status} count={self.fail_count})>"


def _register_paper_models() -> None:
    """Mete las tablas ``paper_*`` en ``Base.metadata``.

    Import acá adentro (no en el top del módulo) para evitar el import
    circular. **Todo barrido de metadata tiene que llamar a esto primero**:
    sin el import, las cinco tablas ``paper_*`` no están en ``Base.metadata``
    y el barrido cuenta de menos **en silencio** (tarea 79).
    """
    try:
        import paper_trading.models  # noqa: F401
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("paper_trading.models import failed")


def missing_declared_indexes(engine=None) -> list[tuple[str, str]]:
    """Índices declarados en los models que **no existen** en la DB (tarea 74).

    Devuelve ``[(tabla, índice), …]`` ordenado. Vacío = el esquema real coincide
    con el declarado.

    Existe porque ``Base.metadata.create_all(checkfirst=True)`` **saltea entera**
    una tabla que ya existe, índices incluidos: un índice agregado a un model
    después de que su tabla existiera **nunca se crea** y nada lo nota — el
    código dice que está y un test que mire el ORM lo confirma. La DB viva tenía
    24 de 41 declarados faltando, en 11 tablas, algunos desde 2026-05-06.

    Las tablas que **no existen** en la DB no se reportan: eso es otro problema
    (falta la tabla, no el índice) y mezclarlos haría ruidoso el caso normal.

    **Tarea 203 — el inspector solo no alcanza.** ``insp.get_indexes()`` **saltea
    los índices por expresión** (emite ``SAWarning: Skipped unsupported reflection
    of expression-based index``), así que uno declarado en un model se reportaba
    como faltante **para siempre**, existiera o no: el guard habría quedado en rojo
    permanente y sin forma de ponerlo en verde. Apareció al declarar
    ``ux_est_ticker_metric_period_dia``, que es por expresión a propósito (ver
    ``AnalystEstimateSnapshot``). Por eso los nombres reales se completan con
    ``sqlite_master``, que los lista todos. Es específico de SQLite y está bien
    que lo sea: la DB del proyecto es SQLite, y si el motor no lo soporta el
    fallback deja el comportamiento anterior en vez de romper.
    """
    from sqlalchemy import inspect as _sa_inspect

    _register_paper_models()
    eng = engine if engine is not None else ENGINE
    insp = _sa_inspect(eng)
    tablas = set(insp.get_table_names())

    def _reales(tabla: str) -> set[str]:
        try:
            with eng.connect() as conn:
                filas = conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=:t"),
                    {"t": tabla},
                )
                return {r[0] for r in filas if r[0]}
        except Exception:  # pragma: no cover — motor sin sqlite_master
            # El inspector va de fallback, no de primera: sobre SQLite emite
            # ``SAWarning`` en cada índice por expresión y además no lo devuelve.
            return {i["name"] for i in insp.get_indexes(tabla) if i.get("name")}

    faltan: list[tuple[str, str]] = []
    for t in Base.metadata.sorted_tables:
        if not t.indexes or t.name not in tablas:
            continue
        reales = _reales(t.name)
        faltan.extend((t.name, i.name) for i in t.indexes if i.name not in reales)
    return sorted(faltan)


def init_db():
    """Create all tables, sync the alembic timeline, and seed default portfolio."""
    # Register paper-trading models so their tables are included in create_all.
    _register_paper_models()
    Base.metadata.create_all(ENGINE)
    _alembic_sync()
    _warn_on_index_drift()
    with session_scope() as session:
        if session.query(Portfolio).count() == 0:
            default = Portfolio(name="Mi Portafolio", description="Portafolio principal", currency="USD")
            session.add(default)


def _alembic_sync(engine=None, db_path: str | None = None):
    """Schema migrations via alembic — único camino de esquema (T7.3, M1).

    Reemplaza al viejo ``_migrate()`` de parches ``ALTER TABLE`` manuales:
    ese delta quedó congelado en la revisión alembic ``0004`` (catch-up).
    A partir de acá, todo cambio de esquema = revisión alembic nueva
    (``alembic revision --autogenerate -m "..."``); este hook la aplica solo
    en el próximo arranque.

    Flujo:
    - DB nueva (sin ``alembic_version``): ``create_all`` ya construyó el
      esquema completo → ``stamp head`` para arrancar el timeline alineado.
    - DB existente: ``upgrade head``. Las revisiones catch-up (0004) son
      idempotentes, así que una DB ya-completa pasa sin DDL.

    Los kwargs existen solo para tests (apuntar a una DB temporal).
    """
    from sqlalchemy import inspect as _sa_inspect

    try:
        from alembic.config import Config

        from alembic import command
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "alembic es requerido desde T7.3 — `pip install alembic` (está en requirements.txt)"
        ) from exc

    engine = engine if engine is not None else ENGINE
    db_path = db_path if db_path is not None else DB_PATH

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # Config programático (sin alembic.ini) a propósito: evita que fileConfig
    # pise la configuración de logging de la app en cada arranque.
    cfg = Config()
    cfg.set_main_option("script_location", os.path.join(root, "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    if _sa_inspect(engine).has_table("alembic_version"):
        command.upgrade(cfg, "head")
    else:
        command.stamp(cfg, "head")


def _warn_on_index_drift(engine=None) -> list[tuple[str, str]]:
    """Una línea de WARNING si el esquema real no tiene los índices declarados.

    Corre **después** de ``_alembic_sync``, o sea que en un arranque sano **no
    imprime nada** — que aparezca es la señal (mismo estilo que la telemetría
    de la 25 y la 67). El caso que caza y el test no puede: una DB restaurada
    de un backup viejo, o stampeada a mano en una revisión que no le
    corresponde. Fail-open: nunca frena el arranque.
    """
    try:
        faltan = missing_declared_indexes(engine)
    except Exception:  # pragma: no cover — un barrido de esquema no tumba el arranque
        from config.logging_config import get_logger

        get_logger(__name__).debug("chequeo de índices declarados falló", exc_info=True)
        return []
    if faltan:
        from config.logging_config import get_logger

        detalle = ", ".join(f"{t}.{i}" for t, i in faltan[:5])
        extra = f" (+{len(faltan) - 5})" if len(faltan) > 5 else ""
        get_logger(__name__).warning(
            "esquema: %d índice(s) declarado(s) en los models no existen en la DB: %s%s",
            len(faltan),
            detalle,
            extra,
        )
    return faltan


def get_session() -> SASession:
    """
    Return a new SQLAlchemy session. **Legacy** API — prefer ``session_scope()``.
    Caller is responsible for ``session.close()`` (use try/finally).
    """
    return SessionLocal()


@contextmanager
def session_scope() -> "Iterator[SASession]":
    """
    Context manager around a SQLAlchemy session.

    Behaviour
    ---------
    - Yields a fresh ``Session`` bound to the global engine.
    - Commits at the end of the block on normal exit.
    - Rolls back and re-raises on exception.
    - Always closes the session.

    Usage
    -----
        with session_scope() as session:
            session.add(obj)
            # implicit commit on exit
    """
    session: SASession = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
