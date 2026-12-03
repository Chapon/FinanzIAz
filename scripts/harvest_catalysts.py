"""
T-CAT-0 harvester — daily point-in-time ingest of news + analyst consensus.

Sprint 5 · Catalyst Intelligence Engine · gate cero.

Runs in-app: the daily refresh on the first launch of the day and the hourly
harvest during RTH (``paper_trading/scheduler.py``). There is no Windows Task
Scheduler job since 2026-07-12 (tarea 240); it can still be run by hand. Idempotent: re-running the same day adds no duplicates.
It only writes the two append-only tables ``news_events`` and
``analyst_estimate_snapshots`` — no alpha, no classification, no scoring. The
whole point is that *tomorrow there is one more day of point-in-time data than
today*.

IMPORTANT: run this on Windows (where ``finanzias.db`` lives). Never run the
write path from the Linux sandbox — see the virtiofs-incoherence note.

Usage
-----
    python scripts/harvest_catalysts.py                 # Sim Principal watchlist
    python scripts/harvest_catalysts.py --account-id 1
    python scripts/harvest_catalysts.py --universe sp500
    python scripts/harvest_catalysts.py --tickers NVDA,PLTR,RKLB
    python scripts/harvest_catalysts.py --sources yfinance,sec,finnhub
    python scripts/harvest_catalysts.py --dry-run       # collect + report, no writes
    python scripts/harvest_catalysts.py --budget-seconds 780   # techo de 13 min (0 = sin techo)

Finnhub: set a free key once (Windows: ``setx FINNHUB_API_KEY "your-key"``) so
the scheduled harvest sees it. Without the key the finnhub source is ``unavailable``
for the whole run and the summary says so (tarea 217) — it used to vanish as a plain
``skipped``, which is how 56,6% of ``news_events`` could stop arriving at INFO level.
News rows are deduped both by content_hash and by canonical URL, so enabling
overlapping sources (e.g. finnhub + yfinance) won't double-count a shared story.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Allow ``python scripts/harvest_catalysts.py`` from the repo root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from config.logging_config import get_logger

# Lo que este script les presta a la importación de la nube y a la opinión de Claude vive en
# data/guardar_recolectado.py (tarea 486); se re-exporta para que ``from
# scripts.harvest_catalysts import ...`` siga andando, y los inserts se llaman por el módulo:
# un parche en el módulo dueño lo ven el harvest, la nube y la opinión.
from data import guardar_recolectado
from data.guardar_recolectado import _TRACKING_KEYS as _TRACKING_KEYS
from data.guardar_recolectado import _TRACKING_PREFIXES as _TRACKING_PREFIXES
from data.guardar_recolectado import _VENTANA_DUP_CERCANO as _VENTANA_DUP_CERCANO
from data.guardar_recolectado import _duplicado_cercano as _duplicado_cercano
from data.guardar_recolectado import canonical_url as canonical_url
from data.guardar_recolectado import insert_estimate_if_new_today as insert_estimate_if_new_today
from data.guardar_recolectado import insert_news_if_new as insert_news_if_new
from data.news_sources import _CollectResult, cerrar_corrida_de_fallas, collect_all
from database.models import session_scope, utcnow_naive

_insert_news_if_new = insert_news_if_new  # el nombre de antes
_insert_estimate_if_new_today = insert_estimate_if_new_today

log = get_logger(__name__)

# T70: era `1` ("Sim Principal"), pausada desde el 2026-07-01 — el harvest
# recolectaba para 52 tickers en vez de los 128 del universo vivo, y esa cobertura
# NO se recupera (la fuente consulta `days_back=7`). Ahora se resuelve contra
# `is_active` en tiempo de ejecución, no en el import: un default de argparse que
# pega a la DB al importar el módulo rompe el `--help` y los tests.
DEFAULT_ACCOUNT_ID = None  # se resuelve con `resolve_account_id()`


def resolve_account_id(account_id: int | None = None) -> int | None:
    """El id explícito, o la cuenta viva. ``None`` ⇒ no hay sobre qué correr (T70)."""
    if account_id is not None:
        return int(account_id)
    from paper_trading.account import live_account_id

    return live_account_id()


# Tasa de fallas de UNA fuente, sobre los tickers en que se la consultó, a partir de la
# cual la corrida se loguea como WARNING (tarea 207).
#
# **Calibrado contra la población real, no elegido a ojo.** Contando las líneas de fallo
# de cada collector entre cada *«harvest starting»* y su *«done»* sobre los cinco logs
# (77 corridas con reporte, 2026-07-12 a 2026-09-15):
#
#   * **Normales (n=72, excluyendo el 2026-08-14):** la tasa máxima de **todas** las
#     fuentes es **0,019** — una sola falla de Finnhub en una sola corrida. Las otras
#     tres nunca fallaron: 0 de 72.
#   * **2026-08-14 (el desastre):** las dos corridas largas dan **1,00 / 0,98 / 1,00**
#     — cada fuente falló para prácticamente todos los tickers.
#
# O sea que las dos poblaciones están separadas por ~50×, y cualquier umbral entre 0,02
# y 0,98 las separa. 0,20 está ~10× arriba del peor caso normal y 5× abajo del desastre;
# además es una tasa que ya vale la pena mirar (una fuente cayéndose para un quinto del
# universo). **Verificado en las dos direcciones** —ninguna corrida normal lo cruza, las
# dos catastróficas sí—, que es lo que hace que esto no repita el defecto de sacar la
# referencia de la misma población que se chequea: el día malo se excluyó de la
# calibración *antes* de medir, no después de ver el resultado.
#
# **`cero_resultados` NO es la alarma, y es a propósito** — pero no por el dedup, como decía
# acá hasta la 358: se cuenta **antes** del dedup, con lo que devolvió el collector, así que
# son los tickers para los que **ninguna fuente trajo nada**, no los que no dejaron filas
# nuevas. Medido sobre los 91 resúmenes del log (2026-09-07 al 2026-10-16): `sin datos > 0`
# salió **dos veces** (120 el 2026-09-21 y 32 el 2026-10-09), **las dos con FUENTES CAIDAS**,
# y nunca sola. Como gate no agregaría nada que éste no vea; se reporta como contexto.
SOURCE_FAILURE_ALARM_RATE = 0.20

# Fuentes que en una corrida sana devuelven ALGO para casi todo ticker, así que cero ítems
# en TODOS es una fuente muerta aunque cada ticker conteste ``ok`` (tarea 354).
#
# **Lo medido.** Desde el 2026-10-01 ``finance.yahoo.com/xhr/ncp`` —el endpoint de
# ``Ticker.news`` en yfinance 1.4.1 y también en el 1.7.0— contesta ``404
# {"message":"Not Found"}``; yfinance parsea ese JSON, no encuentra el stream y devuelve
# ``[]`` sin levantar. ``_yf_news`` lo declaraba ``ok`` y el resumen del 2026-10-11 dijo
# ``fuentes 4/4 limpias`` a ``INFO``: diez días sin la fuente, sin un WARNING.
#
# **Los ítems son los del fetch, no las filas nuevas.** ``SourceOutcome.items`` se cuenta
# antes del dedup, así que una fuente sana no da cero por ya tener todo guardado. Aun las
# filas NUEVAS, que son una cota inferior, llegan a una mediana de ~50 tickers por día en
# yfinance y en Finnhub (43 días de harvest, 2026-07-15 a 2026-09-30).
#
# **``sec`` NO está, y es a propósito:** en 11 de esos 43 días no entró ningún 8-K, y la
# ventana de 7 días de EDGAR puede venir vacía para todo el universo sin que nada ande
# mal. Meterla sería un falso positivo por semana.
FUENTES_QUE_NO_VIENEN_VACIAS = ("yfinance_news", "yfinance_estimates", "finnhub")

# Debajo de esto, cero en todos no dice nada: una corrida a mano con ``--tickers`` sobre
# dos nombres sin noticias no es una fuente caída. Con la cota de arriba (≥ ~40% de los
# tickers con filas nuevas en un día sano), diez tickers vacíos por azar es < 1%.
MIN_TICKERS_PARA_FUENTE_MUDA = 10


@dataclass
class HarvestReport:
    """Qué hizo la corrida. ``tickers`` es sobre cuántos corrió **de verdad** (T204).

    Antes valía ``len(universe)``, o sea *cuántos se pidieron*: las dos corridas
    catastróficas del 2026-08-14 reportaron ``52 tickers`` igual que una sana. Con el
    presupuesto de wall-clock la distinción deja de ser cosmética — una corrida cortada
    recolecta sobre un prefijo del universo y el resto queda en ``skipped``.

    Y esas dos corridas reportaban además ``failed 0`` (T207): ``failed`` sólo cuenta
    los tickers cuyo **collector** levanta, y ``collect_all`` guarda cada fuente en su
    propio ``try``, así que no levanta nunca. La salud de las fuentes vive ahora en
    ``src_fail``/``src_run``, que se llenan de los ``SourceOutcome``.
    """

    tickers: int = 0  # sobre cuántos se invocó el collector
    requested: int = 0  # cuántos tenía el universo
    news_new: int = 0
    news_dup: int = 0
    est_new: int = 0
    est_dup: int = 0
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # no se llegó: presupuesto agotado
    elapsed_s: float = 0.0
    # Por fuente: en cuántos tickers se la consultó y en cuántos falló (T207).
    src_run: Counter = field(default_factory=Counter)
    src_fail: Counter = field(default_factory=Counter)
    # Por fuente: en cuantos tickers contesto pero con parte de sus sub-fetches caidos
    # (tarea 210). Va SEPARADO de `src_fail` a proposito: `SOURCE_FAILURE_ALARM_RATE` se
    # calibro contra una poblacion donde esto era invisible, asi que no dice nada sobre
    # cuantos `degraded` tiene un dia sano. Contexto, no gate — la misma decision que la
    # 207 tomo con `cero_resultados`, y por la misma razon.
    src_degraded: Counter = field(default_factory=Counter)
    # Tickers que se consultaron y no trajeron NADA (ni news ni estimates). Se reporta
    # como contexto; no dispara la alarma — ver `SOURCE_FAILURE_ALARM_RATE`.
    cero_resultados: list[str] = field(default_factory=list)
    # Fuentes que NO corrieron para ningun ticker por un motivo estructural — falta una
    # dependencia o una key (tarea 217). Es un `dict` y no un `Counter` justamente porque
    # el motivo es el MISMO para los 127 tickers: guardarlo por fuente lo dice UNA vez.
    # No entra a `src_run` (la fuente no corrio, no tiene tasa de falla) pero SI sube el
    # nivel del log — ver `hay_fuente_no_disponible`.
    src_unavailable: dict[str, str] = field(default_factory=dict)
    # Por fuente: en cuántos tickers trajo al menos un ítem, antes del dedup (tarea 354).
    src_con_items: Counter = field(default_factory=Counter)

    @property
    def stopped_early(self) -> bool:
        return bool(self.skipped)

    def source_failure_rates(self) -> dict[str, float]:
        """Fracción de tickers en que cada fuente falló, sobre los que se la consultó."""
        return {s: self.src_fail.get(s, 0) / n for s, n in self.src_run.items() if n}

    def sources_alarming(self) -> list[str]:
        """Las fuentes cuya tasa de falla cruza el umbral calibrado, peor primero."""
        malas = [(s, r) for s, r in self.source_failure_rates().items() if r >= SOURCE_FAILURE_ALARM_RATE]
        return [s for s, _ in sorted(malas, key=lambda x: -x[1])]

    @property
    def degraded(self) -> bool:
        return bool(self.sources_alarming())

    @property
    def hay_fuente_no_disponible(self) -> bool:
        """Alguna fuente pedida no pudo correr para ningun ticker (tarea 217).

        SEPARADO de `degraded`, que es el gate calibrado: `SOURCE_FAILURE_ALARM_RATE`
        se midio sobre tasas de falla de fuentes que SI corrieron, y una fuente que no
        corrio no tiene tasa. Meterla ahi seria inventar un umbral en vez de calibrarlo
        — la misma decision que la 207 tomo con `cero_resultados` y la 210 con
        `degraded`. Lo que si hace es subir el nivel del resumen, porque una fuente que
        se pidio y no pudo correr es exactamente lo raro que tiene que destacar.
        """
        return bool(self.src_unavailable)

    def sources_mudas(self) -> list[str]:
        """Fuentes que contestaron sin error y sin un solo ítem en ningún ticker (T354).

        SEPARADO de ``sources_alarming``: la fuente no falló, así que su tasa de falla es
        cero, y lo que la delata es la ausencia total de ítems. Una fuente que ya cruzó el
        umbral de fallas no se repite acá — está dicha como caída.
        """
        caidas = set(self.sources_alarming())
        return [
            s
            for s in FUENTES_QUE_NO_VIENEN_VACIAS
            if s not in caidas
            and self.src_run.get(s, 0) - self.src_fail.get(s, 0) >= MIN_TICKERS_PARA_FUENTE_MUDA
            and self.src_con_items.get(s, 0) == 0
        ]

    def summary(self) -> str:
        techo = f" | CORTADO por presupuesto: {len(self.skipped)} sin correr" if self.skipped else ""
        tasas = self.source_failure_rates()
        alarma = (
            " | FUENTES CAIDAS: "
            + ", ".join(f"{s} {self.src_fail[s]}/{self.src_run[s]}" for s in self.sources_alarming())
            if self.degraded
            else ""
        )
        # Sin alarma igual se dice cuántas fuentes tuvieron ALGUNA falla: es la
        # diferencia entre "no falló nada" y "falló poco", que antes no existía.
        #
        # **Y "limpia" incluye no estar degradada (tarea 210).** Con la cuenta vieja una
        # fuente con sub-fetches caidos tenia tasa de falla 0, asi que el resumen decia
        # `fuentes 1/1 limpias | degradadas: yfinance_estimates 1` — las dos cosas a la
        # vez. Quien lee se queda con la primera. El GATE no cambia (sigue mirando solo
        # `source_failure_rates`); lo que cambia es que la etiqueta para humanos no
        # afirme que esta limpio algo que el mismo renglon declara degradado.
        # Y una fuente MUDA tampoco es limpia (tarea 354): el 2026-10-11 el resumen dijo
        # `fuentes 4/4 limpias` con yfinance_news en cero para los 127 tickers.
        mudas = self.sources_mudas()
        sucias = {s for s, r in tasas.items() if r > 0} | set(self.src_degraded) | set(mudas)
        salud = f" | fuentes {len(tasas) - len(sucias)}/{len(tasas)} limpias" if tasas else ""
        # Y cuáles fallaron sin llegar a la alarma (tarea 455): desde el 2026-11-23 el resumen
        # dijo `fuentes 3/4 limpias` todas las horas sin nombrar a Finnhub (2357.TW, 1 de 141),
        # así que una falla nueva de otra fuente no cambiaba el renglón. Las caídas ya las nombra
        # FUENTES CAIDAS.
        caidas = set(self.sources_alarming())
        con_fallas = [s for s, r in sorted(tasas.items()) if r > 0 and s not in caidas]
        salud += (
            " | con fallas: " + ", ".join(f"{s} {self.src_fail[s]}/{self.src_run[s]}" for s in con_fallas)
            if con_fallas
            else ""
        )
        # Contexto, no alarma (tarea 210): una fuente que contesto con parte de sus
        # sub-fetches caidos. Sin esta linea, `degraded` seria un estado que el codigo
        # distingue y el reporte no — o sea el defecto de la 207 con otro nombre.
        degradadas = (
            " | degradadas: " + ", ".join(f"{s} {n}" for s, n in sorted(self.src_degraded.items()))
            if self.src_degraded
            else ""
        )
        # Una linea por FUENTE, no por ticker (tarea 217): el motivo es el mismo para los
        # 127, asi que decirlo 127 veces seria ruido y decirlo cero veces era el defecto.
        no_disponibles = (
            " | FUENTE NO DISPONIBLE: "
            + ", ".join(f"{s} ({motivo})" for s, motivo in sorted(self.src_unavailable.items()))
            if self.src_unavailable
            else ""
        )
        muda = (
            " | FUENTES MUDAS: "
            + ", ".join(f"{s} 0/{self.src_run[s] - self.src_fail.get(s, 0)} con items" for s in mudas)
            if mudas
            else ""
        )
        return (
            f"Harvest: {self.tickers}/{self.requested} tickers en {self.elapsed_s:.0f}s | "
            f"news +{self.news_new} (dup {self.news_dup}) | estimates +{self.est_new} "
            f"(dup {self.est_dup}) | failed {len(self.failed)} | "
            f"sin datos {len(self.cero_resultados)}{salud}{degradadas}{no_disponibles}{techo}{alarma}{muda}"
        )


def _midnight(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def resolve_universe(account_id: int | None = None) -> list[str]:
    """Watchlist ∪ open positions for the account (mirrors engine.py).

    ``account_id=None`` ⇒ la **cuenta viva** (T70), no la 1 hardcodeada.
    """
    from paper_trading.models import PaperPosition, PaperWatchlistItem

    account_id = resolve_account_id(account_id)
    if account_id is None:
        return []

    with session_scope() as s:
        watch: set[str] = {
            w.ticker
            for w in s.query(PaperWatchlistItem).filter(PaperWatchlistItem.account_id == account_id).all()
        }
        pos: set[str] = {
            p.ticker
            for p in s.query(PaperPosition)
            .filter(PaperPosition.account_id == account_id)
            .filter(PaperPosition.shares > 0)
            .all()
        }
    return sorted(watch | pos)


def tickers_de_las_carteras() -> list[str]:
    """Los tickers de las carteras reales (tablas ``portfolios`` y ``positions``) con tenencia (445).

    El 2026-11-20, 14 —MARA, EMBJ, AAPL, entre otros— no estaban en la watchlist ni en las
    posiciones de la cuenta viva, y no tenían noticias: MARA, ninguna fila.
    """
    from database.models import Position

    with session_scope() as s:
        return sorted(
            {
                p.ticker.strip().upper()
                for p in s.query(Position).filter(Position.quantity > 0).all()
                if p.ticker and p.ticker.strip()
            }
        )


def universo_del_harvest(account_id: int | None = None) -> list[str]:
    """Lo que cosecha el harvest: la cuenta viva (``resolve_universe``) más las carteras reales (445).

    ``resolve_universe`` no cambia: la usan también ``build_surprise_profiles`` y ``news_feed
    --watchlist``, que son de la cuenta. Las noticias de lo que Chapa tiene son del harvest.
    """
    return sorted(set(resolve_universe(account_id)) | set(tickers_de_las_carteras()))


def ordenar_por_rezago(universe: list[str], ultimos: dict[str, object]) -> list[str]:
    """El universo ordenado **por quién hace más que no se recolecta** (tarea 208).

    Puro y separado del query a propósito: el criterio es lo que hay que poder
    interrogar en un test, y mezclarlo con la lectura de la DB obligaría a montar filas
    para probar una comparación.

    **El defecto que arregla.** ``resolve_universe()`` devuelve ``sorted(...)`` y
    ``_collect_fase1`` recorre esa lista en orden, así que el corte por presupuesto
    (tarea 204) se lleva siempre el **sufijo**: los mismos tickers del final del
    alfabeto, en cada corrida degradada. No es aleatorio, es sistemático — y el snapshot
    de consenso **no tiene catch-up posible** (la 196 lo midió: las noticias se
    auto-recuperan hasta 7 días, el consenso no), así que la pérdida se concentra
    siempre en los mismos nombres y es para siempre.

    **Por qué este criterio y no rotar el arranque.** Rotar pide recordar por dónde se
    quedó la corrida anterior, o sea **estado nuevo que hay que persistir**. El rezago
    sale de ``analyst_estimate_snapshots``, que ya existe, y además es
    **auto-corrector**: un ticker que se saltó ayer tiene la fecha más vieja hoy y pasa
    al frente solo. No hace falta que nadie lleve la cuenta.

    Quien **nunca** se recolectó va primero (``None`` ordena antes que cualquier fecha):
    es el caso de un ticker recién agregado a la watchlist, que es justo el que más
    urge. Los empates se rompen **alfabéticamente**, así que el orden sigue siendo
    determinístico — importa, porque en una corrida sana todos comparten la fecha de hoy
    y sin el desempate el orden sería arbitrario entre corridas.
    """
    return sorted(universe, key=lambda t: (ultimos.get(t) is not None, ultimos.get(t), t))


def _ultimo_consenso_por_ticker() -> dict[str, object]:
    """``{ticker: fecha del último snapshot de consenso}``, para ``ordenar_por_rezago``.

    Un solo agregado sobre la tabla (47.890 filas / 131 tickers al 2026-09-21), indexado
    por ``ix_est_ticker_metric_date``. Fail-open: si el query falla se devuelve ``{}`` y
    el orden cae al alfabético de siempre — ordenar mejor es una optimización de reparto,
    no algo por lo que valga la pena no recolectar.
    """
    from sqlalchemy import func

    from database.models import AnalystEstimateSnapshot

    try:
        with session_scope() as s:
            filas = (
                s.query(
                    AnalystEstimateSnapshot.ticker,
                    func.max(AnalystEstimateSnapshot.snapshot_date),
                )
                .group_by(AnalystEstimateSnapshot.ticker)
                .all()
            )
        return {t: d for t, d in filas}
    except Exception:
        log.exception("no se pudo leer el rezago de consenso — se recorre alfabético")
        return {}


def resolve_budget_seconds(budget_seconds: float | None = None) -> float | None:
    """El presupuesto de wall-clock explícito, o el de settings. ``None`` ⇒ sin techo.

    ``0`` (y cualquier valor ≤ 0) significa **sin techo**, no «cortar ya»: es la única
    forma de apagar el mecanismo sin un segundo flag, y la semántica queda fijada por un
    test — no sólo por esta línea.
    """
    if budget_seconds is None:
        from config.settings_manager import settings

        budget_seconds = settings.get("catalyst_harvest_budget_seconds", 1200)
    try:
        b = float(budget_seconds)
    except (TypeError, ValueError):
        return None
    return b if b > 0 else None


def _loguear(report: HarvestReport, prefijo: str = "") -> None:
    """El resumen, a ``WARNING`` cuando alguna fuente cruzó el umbral (T207).

    El nivel es la mitad que importa: el 2026-08-14 el resumen salió a ``INFO`` como
    cualquier otro día, así que el desastre quedó indistinguible del ruido normal para
    cualquiera que filtre por nivel — que es cómo se lee un log de tres meses.

    **También sube por una fuente no disponible (tarea 217)**, que es el caso opuesto y
    hasta ahora salía a ``INFO``: la fuente no cruzó ningún umbral porque no corrió, y
    sin key ``finnhub`` se lleva el 56,6% del volumen de noticias en silencio. Son dos
    condiciones distintas con el mismo remedio — que el renglón no se lea como un día
    normal — y se mantienen separadas a propósito: ``degraded`` es el gate calibrado.

    **Y por una fuente muda (tarea 354):** contestó ``ok`` en cada ticker y no trajo
    nada en ninguno, que es como se vio yfinance desde el 2026-10-01.
    """
    grave = report.degraded or report.hay_fuente_no_disponible or bool(report.sources_mudas())
    (log.warning if grave else log.info)("%s%s", prefijo, report.summary())


# ── La salud del harvest del día (tarea 353) ─────────────────────────────────
#
# El 2026-10-09 la app volvió de una suspensión con la red caída y corrió el harvest del día:
# `fuentes 0/4 limpias`, FUENTES CAIDAS, y el consenso del 10/10 (UTC) quedó con 95 de 127
# tickers. Como `refresh_due` sólo miraba si hubo alguna fila nueva hoy, esa corrida contó
# como el harvest del día y no se reintentó: los 32 que faltan no se recuperaron nunca (el
# consenso es una foto por día; las noticias las cubre la ventana de 7 días de Finnhub).
# Por eso el harvest deja escrito cómo le fue, y un día con FUENTES CAIDAS se reintenta UNA
# vez. Sólo `degraded` (el gate calibrado): una fuente muda o sin key es estructural, y
# reintentarla todos los días no recupera nada.
MAX_CORRIDAS_DEGRADADAS = 2  # la original + un reintento


def ruta_estado_harvest() -> Path:
    """Junto al ``settings.json``: los tests ya lo redirigen a un temporal."""
    from config import settings_manager

    return settings_manager._CONFIG_PATH.parent / "harvest_estado.json"


def leer_estado_harvest() -> dict:
    try:
        return json.loads(ruta_estado_harvest().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def registrar_salud(report: HarvestReport, now: datetime) -> None:
    """Escribe cómo le fue a la corrida de hoy (UTC). Best-effort: nunca rompe el harvest."""
    dia = now.date().isoformat()
    previo = leer_estado_harvest()
    degradadas = int(previo.get("corridas_degradadas", 0)) if previo.get("dia_utc") == dia else 0
    if report.degraded:
        degradadas += 1
    estado = {
        "dia_utc": dia,
        "degradado": bool(report.degraded),
        "fuentes_caidas": report.sources_alarming(),
        "corridas_degradadas": degradadas,
        "at": now.isoformat(timespec="seconds"),
    }
    try:
        ruta = ruta_estado_harvest()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps(estado), encoding="utf-8")
    except OSError:
        log.exception("no se pudo escribir el estado del harvest")


def harvest_pide_reintento(now: datetime | None = None) -> bool:
    """¿La última corrida de hoy salió con FUENTES CAIDAS y todavía queda el reintento?"""
    now = now or utcnow_naive()
    e = leer_estado_harvest()
    return (
        e.get("dia_utc") == now.date().isoformat()
        and bool(e.get("degradado"))
        and int(e.get("corridas_degradadas", 0)) < MAX_CORRIDAS_DEGRADADAS
    )


def _resumir_fallas_de_red() -> None:
    """Una línea con las fallas de red que fueron sin traceback (tarea 289).

    Con la red caída, cada fuente escribe su primer traceback completo y las demás en una
    línea; esto deja el total de la corrida en un solo lugar, en vez de que haya que
    contarlas en el log."""
    suprimidas = cerrar_corrida_de_fallas()
    if suprimidas:
        log.warning(
            "harvest: fallas de red sin traceback en esta corrida — %s",
            ", ".join(f"{fuente}: {n}" for fuente, n in sorted(suprimidas.items())),
        )


def _anotar_salud(report: HarvestReport, ticker: str, res) -> None:
    """Vuelca los ``SourceOutcome`` del ticker a los contadores del reporte (T207).

    ``skipped`` **no** cuenta como consultada: un ticker sin CIK en EDGAR no dice nada
    sobre la salud de la fuente, y meterlo en el denominador diluiría la tasa justo
    cuando hay que verla. Tolera un ``_CollectResult`` sin ``outcomes`` —un collector
    inyectado por un test viejo— sin inventar nada.

    ``unavailable`` tampoco entra al denominador —la fuente no corrió, no tiene tasa—
    **pero sí queda registrado** (tarea 217). Antes era un ``skipped`` más y por eso
    desaparecía: el motivo es estructural y el mismo para los 127 tickers, así que se
    guarda **por fuente**, no por ticker. El primero gana; los otros 126 son la misma
    frase. Si se lo volviera a tratar como ``skipped``, el reporte vuelve a ser ciego.
    """
    for o in getattr(res, "outcomes", None) or []:
        if o.status == "unavailable":
            report.src_unavailable.setdefault(o.source, o.detail or "sin detalle")
            continue
        if o.status == "skipped":
            continue
        report.src_run[o.source] += 1
        if o.items > 0:
            report.src_con_items[o.source] += 1
        if o.status == "failed":
            report.src_fail[o.source] += 1
        elif o.status == "degraded":
            # Cuenta en `src_run` (la fuente SI corrio) y NO en `src_fail` (no esta
            # caida). Ver el comentario del campo: meterlo al gate seria inventar un
            # umbral en vez de calibrarlo.
            report.src_degraded[o.source] += 1
    if not (getattr(res, "news", None) or getattr(res, "estimates", None)):
        report.cero_resultados.append(ticker)


def con_foto_de_hoy(ultimos: dict[str, object], today: datetime) -> set[str]:
    """Los tickers cuya última foto de consenso ya es de hoy (tarea 414). **Puro**."""
    return {t for t, d in ultimos.items() if isinstance(d, datetime) and d >= today}


def fuentes_del_ticker(sources: set[str] | None, ticker: str, con_foto: set[str]) -> set[str] | None:
    """Las fuentes para ``ticker``: sin el consenso de Yahoo si ya tiene la foto del día (414).

    ``_insert_estimate_if_new_today`` guarda la **primera** foto del día y descarta las demás: el
    harvest horario pedía el consenso de los 127 tickers en cada corrida para tirarlo (del 07/09 al
    09/11, 104.895 filas recibidas y 29 nuevas). ``yfinance`` es noticias más consenso;
    ``yfinance_news``, sólo noticias. ``None`` es lo que ``collect_all`` toma como ``{"yfinance"}``.
    """
    if ticker not in con_foto:
        return sources
    base = set(sources) if sources else {"yfinance"}
    if "yfinance" not in base:
        return sources
    return (base - {"yfinance"}) | {"yfinance_news"}


def _collect_fase1(
    universe: list[str],
    sources: set[str] | None,
    collector,
    report: HarvestReport,
    deadline: float | None,
    con_foto: set[str] = frozenset(),
) -> list[tuple[str, _CollectResult]]:
    """Fase 1 — recolectar (RED) FUERA de toda sesión, con techo de wall-clock (T204).

    Tener la conexión tomada durante los fetch de red (yfinance/SEC/Finnhub, ~90s para 52
    tickers) era un lock-holder enorme que chocaba con el scan/bulk-fetch paralelo →
    "database is locked" + agotamiento del QueuePool. Mismo patrón que classify_events.

    **El corte va por TICKER, no por lote.** Un chequeo de reloj por ticker cuesta
    nanosegundos contra un fetch de ~2,7 s, así que agrupar sólo empeoraría la
    granularidad sin ahorrar nada. Se chequea **antes** de arrancar cada ticker: cortar
    adentro de uno pediría meter el deadline en ``collect_all``, que es el contrato de
    otro módulo y del ``collector`` inyectable. El precio de esa decisión es que el
    sobrepaso es **lo que tarde el último ticker** — ~110 s en el peor caso medido
    (95 min / 52 tickers el 2026-08-14, con las tres fuentes timeouteando).

    `_CollectResult` y no `object`: es lo que devuelve `collect_all`, y con `object` los
    accesos a `.news` y `.estimates` de más abajo quedaban sin tipo.
    """
    collected: list[tuple[str, _CollectResult]] = []
    for i, t in enumerate(universe):
        if deadline is not None and time.monotonic() >= deadline:
            report.skipped = list(universe[i:])
            log.warning(
                "harvest CORTADO por presupuesto de wall-clock: %d de %d tickers "
                "recolectados, %d sin correr (el primero sin correr es %s)",
                i,
                len(universe),
                len(report.skipped),
                t,
            )
            break
        try:
            res = collector(t, fuentes_del_ticker(sources, t, con_foto))
        except Exception:
            log.exception("collect failed for %s", t)
            report.failed.append(t)
            continue
        _anotar_salud(report, t, res)
        collected.append((t, res))
    report.tickers = len(universe) - len(report.skipped)
    return collected


def harvest(
    tickers: list[str] | None = None,
    *,
    account_id: int | None = None,
    sources: set[str] | None = None,
    collector=collect_all,
    now: datetime | None = None,
    dry_run: bool = False,
    budget_seconds: float | None = None,
) -> HarvestReport:
    """
    Collect news + estimate snapshots for ``tickers`` (default = the account's
    watchlist ∪ positions) and persist new rows idempotently.

    ``collector(ticker, sources)`` is injectable so tests can run fully offline.

    ``budget_seconds`` es el techo de wall-clock de la **recolección** (tarea 204);
    ``None`` lo resuelve contra ``catalyst_harvest_budget_seconds``. Lo que ya se
    recolectó **siempre se persiste**: el modo de falla que esto evita es justamente el
    de morir después de haber hecho trabajo parcial. O sea que el total es
    ``presupuesto + último ticker + persistir lo recolectado``; la fase 2 es local y
    corta (transacciones por ticker sobre SQLite), pero **no** está acotada por este
    presupuesto y va dicho.
    """
    t0 = time.monotonic()
    cerrar_corrida_de_fallas()  # tarea 289: cada corrida escribe su primer traceback por fuente
    universe = tickers if tickers is not None else universo_del_harvest(account_id)
    # Tarea 208 — el orden decide QUIÉN se pierde cuando el presupuesto corta, así que
    # va acá y no adentro de `resolve_universe`: esa función la usan también
    # `build_surprise_profiles` y `news_feed`, que no tienen techo y a los que cambiarles
    # el orden no aporta nada. El reparto es un problema del harvest, y se arregla donde
    # está el corte.
    ultimos = _ultimo_consenso_por_ticker()
    universe = ordenar_por_rezago(universe, ultimos)
    now = now or utcnow_naive()
    today = _midnight(now)
    con_foto = con_foto_de_hoy(ultimos, today)
    report = HarvestReport(tickers=len(universe), requested=len(universe))
    seen_hashes: set[str] = set()
    seen_urls: set[str] = set()

    budget = resolve_budget_seconds(budget_seconds)
    deadline = None if budget is None else t0 + budget

    if dry_run:
        for _t, res in _collect_fase1(universe, sources, collector, report, deadline, con_foto):
            report.news_new += len(res.news)
            report.est_new += len(res.estimates)
        report.elapsed_s = time.monotonic() - t0
        _loguear(report, prefijo="[dry-run] ")
        _resumir_fallas_de_red()
        return report

    collected = _collect_fase1(universe, sources, collector, report, deadline, con_foto)

    # Fase 2 — persistir en transacciones CORTAS, una por ticker. Los contadores
    # se vuelcan al report SOLO tras commit exitoso (antes un rollback por un
    # item fallido descartaba en silencio todo lo pendiente del run pero dejaba
    # los contadores inflados). El dedup in-run (seen_hashes) se mantiene global.
    for t, res in collected:
        n_new = n_dup = e_new = e_dup = 0
        try:
            with session_scope() as session:
                for item in res.news:
                    if guardar_recolectado.insert_news_if_new(session, item, seen_hashes, seen_urls):
                        n_new += 1
                    else:
                        n_dup += 1
                for snap in res.estimates:
                    if guardar_recolectado.insert_estimate_if_new_today(session, snap, today):
                        e_new += 1
                    else:
                        e_dup += 1
        except Exception:
            log.exception("persist failed for %s", t)
            report.failed.append(t)
            continue
        report.news_new += n_new
        report.news_dup += n_dup
        report.est_new += e_new
        report.est_dup += e_dup

    report.elapsed_s = time.monotonic() - t0
    _loguear(report)
    _resumir_fallas_de_red()
    registrar_salud(report, now)
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="T-CAT-0 catalyst harvester (point-in-time ingest).")
    p.add_argument("--account-id", type=int, default=None, help="Paper account whose watchlist to harvest.")
    p.add_argument(
        "--universe",
        choices=["sim", "sp500"],
        default="sim",
        help="sim = account watchlist; sp500 = full index.",
    )
    p.add_argument("--tickers", type=str, default=None, help="Comma-separated override, e.g. NVDA,PLTR,RKLB.")
    p.add_argument(
        "--sources",
        type=str,
        default="yfinance",
        help="Comma-separated: yfinance,sec,finnhub (finnhub needs FINNHUB_API_KEY).",
    )
    p.add_argument("--dry-run", action="store_true", help="Collect and report without writing to the DB.")
    p.add_argument(
        "--budget-seconds",
        type=float,
        default=None,
        help=(
            "Techo de wall-clock de la recolección (tarea 204). 0 = sin techo. "
            "Sin el flag sale de `catalyst_harvest_budget_seconds` (default 1200)."
        ),
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    sources = {s.strip() for s in args.sources.split(",") if s.strip()}

    if args.tickers:
        tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    elif args.universe == "sp500":
        from data.ticker_universe import get_sp500_tickers

        tickers = get_sp500_tickers()
    else:
        tickers = None  # resolve from account watchlist

    report = harvest(
        tickers,
        account_id=args.account_id,
        sources=sources,
        dry_run=args.dry_run,
        budget_seconds=args.budget_seconds,
    )
    print(report.summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
