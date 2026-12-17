"""
Persistent app settings backed by ~/.finanzias/settings.json.
Import anywhere with: from config.settings_manager import settings

Schema validation
-----------------
Every key has a ``SettingSpec`` describing its expected type, optional value
range / allowed list, and short doc. ``load()`` validates each key against
its spec and silently falls back to the default when a value fails (typo'd
JSON, hand-edits, schema migrations…). ``set()`` validates writes too —
invalid values are rejected with a logged warning and the previous value is
kept, so the app never crashes on bad config.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Use plain ``logging`` instead of get_logger() to avoid an import cycle:
# logging_config imports from this module to read user log-level overrides.
_log = logging.getLogger(__name__)


# ── Schema spec ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SettingSpec:
    """
    Schema entry for a single settings key.

    type         — expected Python type (or tuple of types).
    default      — value used when missing / invalid.
    choices      — optional iterable of allowed values; if set, value must be in it.
    min          — optional inclusive lower bound for numeric values.
    max          — optional inclusive upper bound for numeric values.
    validator    — optional callable returning True iff the value is acceptable.
    doc          — short human description.
    """

    type: Any
    default: Any
    choices: tuple | None = None
    min: float | None = None
    max: float | None = None
    validator: Callable[[Any], bool] | None = None
    doc: str = ""


def _is_hhmm(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return False
    try:
        h = int(value[:2])
        m = int(value[3:])
    except ValueError:
        return False
    return 0 <= h <= 23 and 0 <= m <= 59


# ── Schema (single source of truth — defaults derived from this) ─────────────

SCHEMA: dict[str, SettingSpec] = {
    # General
    "notif": SettingSpec(
        bool, True, doc="Popup al disparar una alerta de precio (tarea 283: antes nadie lo leia)"
    ),
    "auto_refresh": SettingSpec(bool, True, doc="Refresh portfolio prices every 60 s"),
    "default_home": SettingSpec(bool, True, doc="Open Home tab on startup (False → Portfolio)"),
    "confirm_sell": SettingSpec(bool, True, doc="Show extra confirmation before selling"),
    # Market data
    "cache": SettingSpec(bool, True, doc="Use 5-min price cache (disable for real-time)"),
    # ARQ1: backend del cache OHLCV histórico. "sqlite" = JSON-en-SQLite (legacy,
    # default de paridad, cero cambio de comportamiento); "parquet" = archivo
    # Parquet por (ticker,period,interval) en data/parquet/ (rápido, menos locks);
    # "dual" = escribe a ambos y lee prefiriendo parquet (migración incremental).
    # Rollback = volver a "sqlite". Requiere correr scripts/migrate_historical_cache_to_parquet.py.
    "historical_cache_backend": SettingSpec(
        str,
        "sqlite",
        choices=("sqlite", "parquet", "dual"),
        doc="Backend del cache OHLCV: sqlite (legacy) | parquet (ARQ1) | dual (migración)",
    ),
    "pre_market": SettingSpec(
        bool,
        False,
        doc="SIN USO (tarea 283): no hay implementacion detras; el toggle se saco de Settings. "
        "La clave se conserva para no invalidar settings.json que ya la tengan.",
    ),
    "perf_log": SettingSpec(bool, True, doc="Save P&L history"),
    # Technical analysis
    "bb": SettingSpec(bool, True, doc="Show Bollinger Bands on chart"),
    "sma_cross": SettingSpec(bool, True, doc="Include Golden/Death Cross signal in analysis"),
    "rsi_alerts": SettingSpec(bool, False, doc="Scan portfolio for extreme RSI on toggle-on"),
    # Reports
    "tx_history": SettingSpec(bool, True, doc="Include transaction history in reports"),
    "pdf_dark": SettingSpec(bool, True, doc="Use dark theme in PDF reports"),
    # Paper trading scheduler
    "paper_scheduler_enabled": SettingSpec(bool, True, doc="Master switch for the scheduler"),
    "paper_scan_interval_minutes": SettingSpec(
        int, 15, min=1, max=1440, doc="Background QTimer interval (minutes)"
    ),
    "paper_daily_scan_enabled": SettingSpec(bool, True, doc="Cron-style end-of-day scan"),
    "paper_daily_scan_time_et": SettingSpec(str, "16:05", validator=_is_hhmm, doc="HH:MM in US/Eastern"),
    "paper_scan_on_startup": SettingSpec(bool, True, doc="Scan all active accounts at app launch"),
    "paper_market_hours_only": SettingSpec(bool, True, doc="Interval ticks skip outside RTH"),
    # Paper trading guardrails (lite-pro execution gates)
    "paper_enforce_market_hours": SettingSpec(
        bool,
        True,
        doc=(
            "Engine refuses to fill when market is closed. OJO: el cron diario de las 16:05 ET "
            "(paper_daily_scan_time_et) corre después del cierre, así que con True no llena "
            "nunca. En vivo vale False a propósito (tarea 292): llena al último cierre regular, "
            "también de noche, en fin de semana y en feriados. Espejo: LIVE_ENFORCE_MARKET_HOURS."
        ),
    ),
    "paper_min_holding_minutes": SettingSpec(
        int, 60, min=0, max=10_080, doc="Cannot SELL a position opened within last N min"
    ),
    # T6.4 score-hysteresis (validado en T6.1, docs/exit_replay_t61_2026-06-10.md):
    # los SELLs por señal a 1-3 días regalan el rally del horizonte 5d del label.
    "paper_signal_sell_min_age_bdays": SettingSpec(
        int,
        3,
        min=0,
        max=30,
        doc=(
            "T6.4: SELLs de señal (con signal_score) esperan esta edad mínima en "
            "días hábiles. 0 = off. Exits atr_*/vol_trim no aplican."
        ),
    ),
    "paper_signal_sell_bypass_score": SettingSpec(
        (int, float),
        0.25,
        min=0.0,
        max=1.0,
        doc=(
            "T6.4: SELLs de señal con score < este umbral ejecutan directo sin "
            "esperar la edad mínima (convicción alta de venta). 0 = sin bypass."
        ),
    ),
    "paper_anti_flap_minutes": SettingSpec(
        int, 30, min=0, max=10_080, doc="Cannot BUY a ticker we filled-SELL on within last N min"
    ),
    "paper_min_trade_dollars": SettingSpec(
        (int, float),
        250.0,
        min=0.0,
        doc=(
            "Skip BUYs whose target_dollars is below this. Default raised from "
            "$50 to $250 (Sprint 0 / T11) because IBKR Pro's per-order minimum "
            "(~$1) plus slippage already pushes round-trip cost to ~1% at $250 "
            "of notional — below that, fees dominate any plausible edge."
        ),
    ),
    "paper_whipsaw_lookback_days": SettingSpec(
        int,
        7,
        min=0,
        max=90,
        doc=(
            "Block re-BUY of a ticker whose last closed cycle ended with a loss "
            "within the last N days. 0 = disable the gate."
        ),
    ),
    "paper_whipsaw_min_loss_pct": SettingSpec(
        (int, float),
        0.0,
        min=0.0,
        max=100.0,
        doc=(
            "Only block when the closed-cycle loss is worse than -X percent. "
            "Default 0.0 = block any loss within the lookback window."
        ),
    ),
    # Anti-churn v2 (T6.5): frequency-based cooldown, independiente del P/L.
    # El anti-whipsaw (Gate 5) solo mira ciclos perdedores y por eso no frenó
    # el churn de KO (3 ciclos en 7 días, el primero ganador).
    "paper_churn_max_cycles": SettingSpec(
        int,
        3,
        min=0,
        max=20,
        doc=(
            "T6.5: block re-BUY when the ticker already closed >= N cycles "
            "within paper_churn_lookback_days, regardless of P/L. Solo cuentan "
            "SELLs que dejan la posición en cero (trims parciales no). "
            "0 = disable the gate."
        ),
    ),
    "paper_churn_lookback_days": SettingSpec(
        int,
        10,
        min=0,
        max=90,
        doc=(
            "T6.5: rolling window (calendar days) para contar ciclos cerrados "
            "del gate anti-churn. El cooldown expira solo: los ciclos viejos "
            "salen de la ventana. 0 = disable the gate."
        ),
    ),
    # ADV liquidity cap (T10 of the validation roadmap)
    # Disabled by default (0.0) — turning it on changes live BUY sizing, which
    # would contaminate the kill_only baseline mid-monitoring. Opt-in.
    "paper_adv_cap_pct": SettingSpec(
        (int, float),
        0.0,
        min=0.0,
        max=1.0,
        doc=(
            "Cap each BUY notional at this fraction of the ticker's recent "
            "average daily dollar volume (ADV$). 0.0 = disable. e.g. 0.05 = "
            "never open more than 5% of ADV in one order. The order is trimmed "
            "down (not blocked); if the trim lands below paper_min_trade_dollars "
            "the dust gate then skips it. Fails open when history is too thin to "
            "estimate ADV."
        ),
    ),
    "paper_adv_lookback_days": SettingSpec(
        int,
        20,
        min=1,
        max=252,
        doc=(
            "Trailing sessions used to estimate ADV$ (mean of Close × Volume). "
            "Default 20 ≈ one trading month. Consulted by the ADV cap (T10) and "
            "the E1b universe liquidity floor."
        ),
    ),
    # R2b (tarea 20) — escalado de exposición por régimen de mercado: en risk-off
    # las BUYs nuevas entran a una fracción del tamaño (suprimirlas del todo
    # destruye el compounding — R2a, −6.3 pts de CAGR). ON por default, decisión de
    # Chapa 2026-07-22.
    #
    # **El factor bajó de 0.50 a 0.25 el 2026-09-07 (tarea 115), y el motivo importa
    # más que el número:** re-medido sobre la muestra de hoy, `f050` **ya no cumple**
    # el kill-criteria congelado de la T20 (ΔSharpe +0.08 contra +0.10 y ΔCAGR
    # +0.60 pp contra +1.0 pp — falla las dos patas del OR, con los gates de
    # re-entrada modelados y sin ellos). Lo que sí sobrevive al cambio de población
    # es **el alivio de drawdown, y es monótono en lo profundo del recorte**: −4.5 pp
    # de maxDD a 0.25 contra −2.2 pp a 0.50 en el marco publicado, y −4.8 pp contra
    # −0.6 pp en el marco de la cuenta viva. O sea que 0.50 era la peor de las tres
    # posiciones: no capturaba el alivio de DD ni tenía ventaja de CAGR/Sharpe.
    # `f025` además fue el brazo que el harness seleccionó en las **tres** corridas
    # (julio, la re-lectura de la T33 en agosto, y hoy).
    #
    # **Qué está y qué no está validado — medido el 2026-09-07 (tarea 121, corrida
    # VÁLIDA, 10 slots sobre los 127 tickers vivos, con los gates del engine):** en el
    # marco de la cuenta `f025` **falla** C1 (ΔSharpe −0.00, ΔCAGR −0.34 pp) y C3
    # (PBO 0.813), y **pasa** C2 y C4. O sea que **el factor vivo se sostiene por el
    # alivio de drawdown —maxDD 28.9% vs 33.7%, −4.8 pp— y NO por el criterio de
    # julio**, y eso es deliberado: fue la razón por la que Chapa lo eligió.
    #
    # El alivio viene de donde tiene que venir: **+3.93 pp en `2018Q4` y +4.27 pp en
    # `covid_2020`**, con costo en `bull_normal` y neutro en `bear_2022`. Y es
    # monótono en lo profundo del recorte — a 0.50 el alivio era de sólo −0.6 pp.
    # Ver `docs/f025_validar_t121_2026-09-07.md`.
    #
    # **ESTE VALOR RESPONDE A UNA PREFERENCIA DE RIESGO DECLARADA, NO A UN CRITERIO
    # CUANTITATIVO** (tarea 124, decisión de Chapa 2026-09-07). La preferencia, con
    # los números que la sostienen: *pagar **0,29 pp de CAGR** a cambio de **4,2 pp
    # menos de drawdown**.* Eso es política, no una hipótesis a testear — un harness
    # puede decir si el alivio existe y de dónde viene (la 121 lo dijo), pero **no si
    # vale la pena pagarlo**.
    #
    # **Y ese precio es de otro marco (tarea 459):** la 121 corrió con `AtrParams()` por
    # defecto, con el stop duro **prendido**, la salida anterior al 2026-08-27. Con la
    # salida viva (stop duro apagado, trailing 2.0×ATR) la 456 midió, descriptivo,
    # **−1,46 pp de CAGR** (8,78% → 7,32%) por **−5,5 pp** de caída (28,4% → 22,9%):
    # cinco veces el precio declarado. **Y la 456 dimensionaba en secuencial (tarea 464):**
    # cada compra escalada del día agrandaba a la siguiente. Con la misma tajada para todas,
    # como el vivo, cuesta **−2,38 pp** (8,78% → 6,41%) por **−2,9 pp** de caída. **Y todo eso es
    # al costo del harness (tarea 468):** `CostModel()` cobra 0,15% por lado y el vivo ~0,063%.
    # Con el costo del vivo cuesta **−2,37 pp** (13,72% → 11,35%) por **−8,1 pp** de caída, y
    # rinde **+1,60 pp** más que la caja constante a la misma caída. Confirmar o cambiar es de Chapa.
    #
    # **Y no se puede validar out-of-sample con la muestra que hay, medido:** el
    # **99,2%** del beneficio está antes de 2022, porque las dos únicas caídas rápidas
    # de los 10 años son `2018Q4` y `covid_2020` y las dos caen en la primera mitad;
    # la única ventana de stress posterior (`bear_2022`, bajista lento) da −0.07 pp.
    # Un hold-out temporal dejaría el test set **sin un solo evento del tipo que este
    # flag existe para amortiguar**, y devolvería un *"no se detecta"* que NO es
    # evidencia en contra. Ver `docs/f025_muestra_t124_2026-09-07.md`.
    #
    # **Lo que eso cuesta, dicho:** no hay nada que se dispare solo si el alivio
    # desaparece. Se re-mide cuando la muestra incorpore una caída rápida nueva.
    #
    # **La 465 (2026-11-25) lo midió en los dos sentidos** —la `w` de una caja constante
    # calibrada en una mitad y medida en la otra— y dio **depende del tramo**: en
    # 2021-08 → 2026-07 el escalado pierde contra la caja (Sharpe 0,46 contra 0,62), y en
    # 2017 → 2021 gana (1,20 contra 1,08); los dos IC cruzan el cero. **Y la atribución por
    # ventana de arriba es de la T121, otro marco:** con la config del vivo el escalado da
    # −4,02 pp en `2018Q4`, +4,28 pp en `covid_2020` y −1,38 pp en `bear_2022` contra la
    # estrategia sin escalar. Ver `docs/regimen_caja_t465_2026-11-25.md`.
    #
    # **Y eso es con el orden alfabético de los candidatos (tarea 473):** con el del vivo,
    # la 465 sigue en *depende del tramo*, pero al revés —el escalado gana en 2021-08 →
    # 2026-07 y pierde en 2017 → 2021—. **Y con la caja cobrando** la tasa de las letras
    # (`^IRX`) en los dos lados, la cota de arriba de una cuenta real: en el orden
    # alfabético, la ventaja de Sharpe de la caja en 2021-08 → 2026-07 sale del ruido (tarea
    # 487); con el orden del vivo, ninguno de los dos tramos sale (tarea 488). El texto
    # completo, en `docs/SETTINGS_REFERENCE.md` (tarea 501).
    # VOLPEN (tarea 42) — la penalidad de volatilidad que entra en la SELECCIÓN.
    #
    # `calculate_buy_probability` le resta al score `risk_score × coef`. El argumento
    # de diseño para sacarla no depende de ninguna medición: penalizar volatilidad es
    # una decisión de **sizing**, y el sistema ya la toma **dos veces** por otro lado
    # —el overlay de σ de cartera y el escalado por régimen (T20), los dos ON—. Meterla
    # además en la selección mezcla riesgo con retorno esperado en la misma cifra.
    #
    # **Pero el número que justificaba sacarla se cayó, y por eso el default NO cambia.**
    # La T21 midió que deshacerla valía **+1,61 pp** de CAGR y el fill honesto de la T33
    # **+1,57 pp**; re-medido el 2026-09-07 con la regla que el engine ejecuta
    # (`touch` + `live_gates`, cobertura de `risk_score` 100%) da **+0,29 pp** — 5,5×
    # más chico y **adentro del ruido**: la banda del azar de ese harness abarca ~7,7 pp
    # (T39, 20 semillas). Cambiar la política sobre un efecto así sería exactamente lo
    # que la regla 2 prohíbe.
    #
    # Lo que se shipea es el **mecanismo**, no la política — patrón de la T53: el
    # coeficiente deja de ser un literal escondido en `ml_signals` y pasa a ser un flag
    # declarado, con su número medido al lado. **0.0 desactiva la penalidad.**
    # Segunda opinión sobre el precio — tarea 127 (la mitad viable de ARQ3).
    #
    # El sanity E5 es **unilateral**: compara el precio contra el último close
    # cacheado. Cuando discrepan sabe que algo está podrido pero **no cuál**, y por
    # defecto **acepta el precio** — bloquear contra una referencia dudosa deja la
    # posición sin salida. Con esto en `True`, ahí se consulta una fuente
    # **independiente** (Finnhub `/quote`, que funciona con la key que ya existe) y,
    # si respalda a la **referencia**, el precio se rechaza: es el caso KLAC, un
    # precio ~10× corrupto que llegó a ejecutar un trade.
    #
    # **Default OFF** (patrón E1b): prenderlo cambia una decisión del guard de precios,
    # así que es de Chapa. Sólo corre en el **camino de excepción** (un precio ya fuera
    # de banda con los frames en disputa), así que no agrega latencia al scan normal, y
    # el resultado se **memoiza** para que el guard del engine lo aproveche sin pegar a
    # la red en medio de un fill.
    "price_second_opinion_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Tasks 127/201/206/241. When True, a price that is out of band against a "
            "DISPUTED cached reference goes to a vote of THREE prices: Yahoo's, Finnhub's "
            "and Tiingo's (the cached close does not vote: it is Yahoo's too). If both "
            "independent sources agree with each other and not with Yahoo, the majority "
            "wins -- whether or not it backs the cached close -- and the scan uses that "
            "price: stops fire, signal SELLs wait for manual approval, BUYs are blocked "
            "(the KLAC case). No majority -> no price that scan. Only one source answering "
            "falls back to the two-source rule; none -> Yahoo's price is accepted. A source "
            "without its API key (FINNHUB_API_KEY / TIINGO_API_KEY) is logged once per "
            "process. OFF = such a price is accepted, because blocking on a doubtful "
            "reference leaves the position with no exit. Only runs on the exception path; "
            "the result is memoised so the engine guard benefits without hitting the "
            "network mid-fill."
        ),
    ),
    "paper_vol_penalty_coef": SettingSpec(
        (int, float),
        0.08,
        min=0.0,
        max=1.0,
        doc=(
            "VOLPEN (task 42). Volatility penalty subtracted from the buy score in "
            "SELECTION: score -= risk_score * coef. 0.08 = the live value, unchanged. "
            "0.0 disables it. Removing it was measured at +0.29pp of CAGR on 2026-09-07 "
            "(touch + live_gates) — down from the +1.61pp of T21 — which is inside the "
            "noise of that harness, so the default does NOT change. The design argument "
            "for removing it stands on its own: the system already prices volatility "
            "twice (portfolio vol overlay + T20 regime scaling), both in SIZING."
        ),
    ),
    "paper_regime_scale_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "R2b (tarea 20). When True, each new BUY is scaled to "
            "paper_regime_scale_factor of its size while the market is risk-off "
            "(SPY below its 200-day SMA, evaluated point-in-time on the last "
            "completed close). Held positions and SELLs are never touched. "
            "Fail-open: full size when SPY history is unavailable or < 200 bars."
        ),
    ),
    "paper_regime_scale_factor": SettingSpec(
        (int, float),
        0.25,
        min=0.0,
        max=1.0,
        doc=(
            "R2b size multiplier for new BUYs in a risk-off market (see "
            "paper_regime_scale_enabled). 0.25 = quarter size, the live value since "
            "2026-09-07 (task 115): it is the arm the harness selected in all three "
            "runs and the one that keeps the drawdown relief (−4.5pp of maxDD vs "
            "−2.2pp at 0.50). NOT re-validated on the live frame — see task 121. "
            "Under the live exit policy, the live per-scan sizing and the live costs "
            "(~0.063% per side, task 468) it costs 2.37pp of CAGR for 8.1pp less "
            "drawdown, and beats constant cash at the same drawdown by 1.60pp "
            "(descriptive); the 0.29pp that task 124 declared was measured with the "
            "hard stop on (task 459) and the harness costs (0.15% per side). "
            "0.50 was the previous value and no longer meets the T20 kill-criteria. "
            "1.0 = no scaling. 0.0 = suppress BUYs entirely in risk-off — NOT "
            "recommended: R2a measured that binary suppression destroys "
            "compounding (−6.3 pts CAGR)."
        ),
    ),
    # E1b universe quality/liquidity screen (anti-MLTX). Filters BUY *candidates*
    # before they enter — never touches held positions. Master switch OFF by
    # default: turning it on changes which names can enter live, a trading
    # decision that must clear its kill-criteria (excludes MLTX-type names
    # without removing good ones) against the real watchlist first. Fail-open:
    # a name is dropped only on positive evidence of illiquidity / fragility.
    "paper_universe_screen_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "E1b master switch. When True, each BUY candidate is screened by "
            "recent ADV$ (liquidity floor) and EDGAR XBRL fundamentals "
            "(sustained losses + negligible revenue → fragile). Candidates that "
            "fail are skipped before ranking/sizing. Held positions are never "
            "screened. OFF = no behavior change."
        ),
    ),
    "paper_universe_min_adv_dollars": SettingSpec(
        (int, float),
        0.0,
        min=0.0,
        doc=(
            "E1b liquidity floor: exclude a BUY candidate whose recent average "
            "daily dollar volume (Close×Volume, paper_adv_lookback_days window) "
            "is below this. 0.0 = disable the liquidity leg. Fails open when "
            "history is too thin to estimate ADV$."
        ),
    ),
    "paper_universe_fundamentals_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "E1b fundamentals leg. When True (and the screen is on), a candidate "
            "with sustained negative annual net income AND revenue below "
            "paper_universe_revenue_floor_dollars is excluded (pre-revenue "
            "clinical-biotech signature). Fails open on missing EDGAR facts."
        ),
    ),
    "paper_universe_min_negative_years": SettingSpec(
        int,
        2,
        min=1,
        max=10,
        doc=(
            "E1b: require this many consecutive most-recent annual net-income "
            "figures, all < 0, before a name counts as fragile. Guards against "
            "excluding a name over a single one-off loss year."
        ),
    ),
    "paper_universe_revenue_floor_dollars": SettingSpec(
        (int, float),
        10_000_000.0,
        min=0.0,
        doc=(
            "E1b: a name with sustained losses is fragile only if its latest "
            "annual revenue is below this floor (≈ pre-revenue). Revenue-"
            "generating but unprofitable growth names are NOT excluded."
        ),
    ),
    # ATR-based stops (T01 of the engine roadmap)
    # Disabled by default — turn on explicitly with `atr_stops_enabled=True`.
    "atr_stops_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Master switch for the ATR stop gate. When True, the engine "
            "evaluates each open position against stop-loss / take-profit / "
            "trailing-stop levels sized in ATR units BEFORE running the "
            "strategy, and injects forced SELL trades if any trigger fires."
        ),
    ),
    "atr_period": SettingSpec(
        int,
        14,
        min=2,
        max=200,
        doc="Lookback in bars for the Wilder-smoothed ATR (default 14).",
    ),
    "atr_stop_mult": SettingSpec(
        (int, float),
        2.0,
        min=0.1,
        max=20.0,
        doc=(
            "Stop-loss distance from entry, in ATR units. SELL fires when "
            "price ≤ avg_cost − atr_stop_mult × ATR."
        ),
    ),
    "atr_tp_mult": SettingSpec(
        (int, float),
        4.0,
        min=0.1,
        max=50.0,
        doc=(
            "Take-profit distance from entry, in ATR units. SELL fires when "
            "price ≥ avg_cost + atr_tp_mult × ATR."
        ),
    ),
    "atr_trail_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Sub-switch for the trailing variant (only meaningful when "
            "`atr_stops_enabled=True`). SELL fires when "
            "price ≤ high_water_mark_since_entry − atr_trail_mult × ATR "
            "(o − atr_stop_mult × ATR si atr_trail_mult=0)."
        ),
    ),
    # T53 — desacople de las dos barreras ATR (resultado de la Tarea 37).
    # Los DOS defaults preservan el comportamiento histórico: quien no los
    # setea no cambia nada. Prender el candidato validado (`soff_t2.0`) es
    # setear `atr_hard_stop_enabled=False` + `atr_trail_mult=2.0`, y es
    # decisión explícita de Chapa — ver docs/stop_value_t37_2026-08-27.md.
    "atr_trail_mult": SettingSpec(
        (int, float),
        0.0,
        min=0.0,
        max=20.0,
        doc=(
            "Distancia del TRAILING desde el máximo (HWM), en unidades de ATR, "
            "independiente del stop duro. **0.0 = seguir a `atr_stop_mult`** "
            "(acople histórico: un solo múltiplo movía las dos barreras). "
            "El valor validado por la T37 es 2.0."
        ),
    ),
    "atr_hard_stop_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Sub-switch del STOP DURO desde el precio de entrada (only "
            "meaningful when `atr_stops_enabled=True`). True = comportamiento "
            "histórico. False = el stop duro no dispara nunca y la única "
            "barrera de abajo es el trailing — es el candidato `soff_t2.0` "
            "que la T37 midió en 9.17% de CAGR contra 2.01% de la config viva, "
            "y se shipea APAGADO (o sea: este flag en True) porque C2 pasa por "
            "0,03 pp y el OOS pierde en 2 de 5 folds."
        ),
    ),
    # Conviction × volatility sizing (T06 of the engine roadmap)
    # Only consulted by the VOL_TARGET / KELLY_FRACTIONAL allocation modes;
    # the heuristic modes (equal/signal/inverse_vol/fixed) ignore these.
    "kelly_fraction": SettingSpec(
        (int, float),
        0.25,
        min=0.0,
        max=1.0,
        doc=(
            "Fraction of full Kelly used by AllocationMode.KELLY_FRACTIONAL. "
            "0.25 = quarter-Kelly (conservative). target_w = "
            "kelly_fraction × edge / variance, edge = 2·prob_up − 1."
        ),
    ),
    "vol_target_annual": SettingSpec(
        (int, float),
        0.20,
        min=0.01,
        max=2.0,
        doc=(
            "Per-name annualised volatility target for "
            "AllocationMode.VOL_TARGET. target_w = (vol_target_annual / σ) / N "
            "— higher σ ⇒ less exposure. 0.20 = 20%."
        ),
    ),
    "max_position_weight": SettingSpec(
        (int, float),
        0.25,
        min=0.01,
        max=1.0,
        doc=(
            "Hard cap on any single ticker's weight for the VOL_TARGET / "
            "KELLY_FRACTIONAL modes. After capping, if the book sums to > 1.0 "
            "it is scaled down proportionally (long-only, no leverage)."
        ),
    ),
    # Earnings blackout gate (T08 of the engine roadmap)
    "earnings_blackout_days": SettingSpec(
        int,
        2,
        min=0,
        max=30,
        doc=(
            "Gate 6: block BUY (and optionally SELL — see "
            "earnings_blackout_block_sells) when the ticker has scheduled "
            "earnings within ±N calendar days of the scan. ATR-forced stop-loss "
            "SELLs (T01) bypass this regardless. 0 = disable the gate. Earnings "
            "dates come from yfinance.Ticker.calendar (24h cache); "
            "unknown/failed lookups fail-open (no block)."
        ),
    ),
    "earnings_blackout_block_sells": SettingSpec(
        bool,
        False,
        doc=(
            "When True, Gate 6 also blocks strategy-signaled SELLs during the "
            "earnings window (legacy pre-T08-fix behavior). Default False "
            "(Sprint 0 / T08): a SELL signal arriving right before earnings is "
            "exactly when you want to exit — keeping the position trapped "
            "creates more whipsaws than it prevents. BUYs are still blocked, "
            "and ATR-forced exits always bypass the gate regardless of this "
            "setting."
        ),
    ),
    # NOTE: ``max_avg_correlation`` and ``correlation_gate_enabled`` were removed
    # in Sprint 3 (2026-05-29) after attribution showed the gate never rejected
    # a candidate in any realistic harness setup. ``analyze_stacked`` with a
    # 0.55 buy threshold produces 1-2 BUYs per step, never reaching the
    # "candidates > slots" condition the gate was designed for. The pure
    # math function ``paper_trading.gates.select_uncorrelated_picks`` is kept
    # as vestigial — re-introduce these settings + a wrapper if a future
    # strategy generates many simultaneous BUYs and wants the gate back.
    # See ``docs/sprint2_kill_criteria.md`` Enmienda 2.
    # Portfolio volatility targeting overlay (T10 of the engine roadmap)
    "vol_target_portfolio_annual": SettingSpec(
        (int, float),
        0.12,
        min=0.0,
        max=2.0,
        doc=(
            "Annualised volatility ceiling for the whole book. After the "
            "allocation mode produces target weights, a shared overlay scales "
            "every position down proportionally (toward cash, long-only) if the "
            "book's estimated σ = sqrt(wᵀΣw)·sqrt(252) exceeds this. Never "
            "scales up (no leverage). 0 disables the overlay — no separate flag. "
            "0.12 = 12%."
        ),
    ),
    # T09 (engine roadmap) — active de-risking of the *existing* book. The T10
    # overlay above only scales NEW buys; without this, an already-overvolatile
    # book in analyze_single never trims and only unwinds via its own SELL
    # signals / ATR stops. When enabled, analyze_single emits partial SELL trims
    # on held positions so the book σ returns toward vol_target_portfolio_annual,
    # independent of whether there are new buys this scan. Default False — opt-in
    # so it can be validated against baseline before shipping live.
    "vol_overlay_trim_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Active de-risking (T09): when the held book's estimated σ exceeds "
            "vol_target_portfolio_annual, analyze_single emits partial SELL trims "
            "to bring existing positions back toward target — not just scale new "
            "buys. Requires vol_target_portfolio_annual > 0. Default False."
        ),
    ),
    # Feature toggles for research stack validation (Sprint 1 / roadmap)
    # Each T-feature can be toggled independently. Defaults preserve current behavior.
    "hmm_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Enable Hidden Markov Model state filtering in analyze_single. "
            "When disabled, HMM regime assignment is skipped (all states treated as neutral)."
        ),
    ),
    "stacking_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Enable position stacking (T05): allow multiple fills per ticker "
            "on the same scan. When disabled, max 1 position per name per scan."
        ),
    ),
    "xgb_signal_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Enable XGBoost signal weighting in allocation. When disabled, "
            "uses equal weighting across signal_score bins."
        ),
    ),
    "vol_overlay_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Enable portfolio volatility overlay (T10): scale positions down if "
            "estimated book σ exceeds vol_target_portfolio_annual. When disabled, "
            "no scaling (full allocation). Backtest de la tarea 457 (2026-11-25): "
            "NO-SHIP, no se distingue del ruido fuera de muestra (−0,06 de Sharpe sin "
            "régimen, +0,10 con el de la cuenta); apagarlo lo decide Chapa."
        ),
    ),
    # Sprint 4 / T05 — cross-sectional momentum ranking. When enabled, BUY
    # candidates are ranked by a blend of the absolute ml_probability strength
    # and a cross-sectional percentile of the last ``cross_sectional_lookback``-
    # day return against the rest of the universe. Pure-function math lives in
    # ``analysis/ranking.py``. Default OFF — shipping decision pending harness
    # validation. Full spec: docs/sprint4_t05_cross_sectional_spec.md.
    "cross_sectional_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Enable cross-sectional ranking (T05): blend absolute strength with "
            "cross-sectional momentum percentile when choosing BUY candidates. "
            "When disabled, ranking is purely absolute (legacy behaviour)."
        ),
    ),
    "cross_sectional_lookback": SettingSpec(
        int,
        120,
        min=2,
        max=504,
        doc=(
            "Lookback in trading days for the cross-sectional momentum return. "
            "120 ≈ 6 months — Jegadeesh-Titman / Asness sweet-spot. Tickers with "
            "fewer than lookback+1 closes get the neutral percentile (0.5)."
        ),
    ),
    "cross_sectional_weight": SettingSpec(
        float,
        0.5,
        min=0.0,
        max=1.0,
        doc=(
            "Blend factor in [0, 1] for the cross-sectional percentile vs "
            "absolute strength. 0.0 = pure absolute (legacy), 1.0 = pure "
            "cross-sectional, 0.5 = equal blend."
        ),
    ),
    # Slack notifications on new BUY/SELL orders (T12 of the engine roadmap)
    # Master switch OFF by default. The bot token is NEVER stored here — the
    # engine reads it from the SLACK_BOT_TOKEN env var. Only the non-secret
    # channel id lives in settings (or the SLACK_CHANNEL env var).
    "slack_notifications_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Master switch for Slack notifications. When True, run_scan sends a "
            "per-scan summary of new orders to Slack via chat.postMessage. The "
            "bot token comes from the SLACK_BOT_TOKEN env var (never settings)."
        ),
    ),
    "slack_notify_on": SettingSpec(
        str,
        "both",
        choices=("pending", "filled", "both"),
        doc=(
            "Which new orders trigger a Slack message: 'pending' (queued in "
            "manual mode), 'filled' (executed in auto mode / approved), or "
            "'both'. One summary message per scan listing the matching orders."
        ),
    ),
    "slack_channel": SettingSpec(
        str,
        "",
        doc=(
            "Slack channel id/name the bot posts to (e.g. '#trading' or a "
            "channel id). Non-secret. Overridable via the SLACK_CHANNEL env "
            "var. Empty + no env var ⇒ notifications are skipped (fail-open)."
        ),
    ),
    "slack_data_outage_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Send a Slack alert when Yahoo stops responding for a sustained "
            "period (NET1 breaker escalates to level ≥2): one message when the "
            "outage persists and one on recovery. Independent of "
            "slack_notifications_enabled. No-op without a token/channel "
            "(fail-open); reuses the same SLACK_BOT_TOKEN / channel. Desde la tarea 263 "
            "gobierna también el aviso de un scan que lanza una excepción (uno por racha, "
            "y otro al volver), y desde la 266 el de una cuenta que no cuadra "
            "(paper_trading/cuadre.py). Apagarla para callar a Yahoo apaga también esos dos."
        ),
    ),
    "slack_price_alerts_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Send a Slack message when a price alert fires "
            "(AlertManager.check_alerts), batched to one message per check, on "
            "top of the in-app popup. Independent of slack_notifications_enabled "
            "(that governs engine orders). Default True: no-op without a "
            "token/channel (fail-open); reuses the same SLACK_BOT_TOKEN / channel."
        ),
    ),
    # Paper trading analysis tuning
    "paper_history_period": SettingSpec(
        str,
        "2y",
        choices=("6mo", "1y", "2y", "5y", "10y"),
        doc="Window the scanner passes to analyze()/XGBoost",
    ),
    # Broker commission plan (IBKR Pro). "legacy" falls back to per-account
    # PaperAccount.commission (the historical % rate field), preserving
    # back-compat for accounts/tests that haven't been migrated yet.
    "ibkr_commission_plan": SettingSpec(
        str,
        "tiered",
        choices=("tiered", "fixed", "legacy"),
        doc=(
            "IBKR Pro commission plan applied to new paper-trading fills. "
            "tiered = $0.0035/share + exchange + reg fees; "
            "fixed = $0.0050/share (exchange bundled) + reg fees; "
            "legacy = use PaperAccount.commission as a flat %."
        ),
    ),
    # ── Flags que se leían con un fallback INLINE, sin estar acá — tarea 154 ──
    #
    # Los cinco funcionaban: el código hacía ``settings.get(clave, fallback)`` y el
    # fallback vivía al lado del call site. Pero eso tenía tres costos: **no salían en
    # la pestaña Settings** (que se arma del schema, así que Chapa no podía moverlos sin
    # editar el JSON a mano), su default documentado en ``docs/SETTINGS_REFERENCE.md``
    # era una **copia a mano** que podía derivar en silencio, y eran las únicas cinco
    # filas de esa referencia que el guard de la tarea 137 tuvo que **exceptuar**.
    #
    # Los valores son **exactamente** los fallbacks que ya corrían (verificado el
    # 2026-09-09, y ninguna de las cinco está escrita en el ``settings.json`` vivo), así
    # que declararlas **no cambia ningún comportamiento**: ``get`` devuelve el default
    # del schema en vez del fallback inline, y son el mismo número.
    "price_sanity_band_pct": SettingSpec(
        (int, float),
        0.5,
        min=0.0,
        max=10.0,
        doc=(
            "Banda de sanity del precio vivo contra la referencia cacheada: se rechaza "
            "si |precio/ref − 1| supera esta fracción. 0 la desactiva. Es el guard que "
            "atajó el caso KLAC (precio ~10x corrupto). Default 0.5 = 50%."
        ),
    ),
    "scale_drift_tolerance_pct": SettingSpec(
        (int, float),
        0.10,
        min=0.0,
        max=1.0,
        doc=(
            "Tolerancia de deriva de ESCALA entre dos frames del mismo ticker (tarea "
            "64): por debajo de la banda del 50% del guard de precios, una corrupción "
            "pasaba invisible y el ATR sale de ahí. Default 0.10 = 10%."
        ),
    ),
    "catalyst_refresh_on_open": SettingSpec(
        bool,
        True,
        doc="Refresco diario de catalysts en la apertura (job 5 del scheduler).",
    ),
    "catalyst_hourly_harvest_enabled": SettingSpec(
        bool,
        True,
        doc="Harvest de catalysts cada N minutos durante la rueda (job 6, tarea 10).",
    ),
    "catalyst_hourly_harvest_minutes": SettingSpec(
        int,
        60,
        min=15,
        doc="Intervalo del harvest intradía, en minutos. Piso 15 (tarea 10).",
    ),
    "catalyst_harvest_budget_seconds": SettingSpec(
        int,
        1200,
        min=0,
        doc=(
            "Techo de wall-clock del harvest, en segundos (tarea 204). El camino lento "
            "del harvest es el de la FALLA, no el del éxito: el 2026-08-14, con las tres "
            "fuentes timeouteando, dos corridas de 52 tickers tardaron 82 y 95 min contra "
            "una mediana de 4,7 min medida el 2026-09-15 sobre los 127 tickers vivos "
            "(n=26). El presupuesto se chequea ANTES "
            "de cada ticker, así que la corrida vuelve en ≤ presupuesto + lo que tarde el "
            "último ticker (~110 s en el peor caso medido). Default 1200 = 20 min, 3,4× el "
            "máximo observado en el camino feliz (5,8 min), o sea que NO muerde una corrida "
            "sana. **0 = sin techo**, no 'cortar ya'."
        ),
    ),
    "nube_sync_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Bajar de DynamoDB lo que juntó la Lambda de la 355 (tarea 356), al arrancar y "
            "1×/día. Necesita el perfil [finanzias-lector] en ~/.aws/credentials: sin él no "
            "corre y lo avisa una vez. Con el perfil, el harvest in-app deja de pedir el "
            "consenso a Yahoo (un solo recolector del consenso, §7.6 del doc de la 196)."
        ),
    ),
    # ── Gate 2c del engine (T-CAT-4) — tarea 160 ─────────────────────────────
    # Los tres se leían con fallback inline en `engine.py` y no estaban declarados en
    # ningún lado: invisibles para la UI, para `SETTINGS_REFERENCE.md` y para el guard
    # de la 137. Los defaults de acá son **exactamente** los fallbacks que ya corrían
    # (hay un test por clave), así que declararlos no mueve ninguna decisión: el gate
    # sigue en OFF y sus dos umbrales en 0.30 / 0.50.
    #
    # Declarar ≠ exponer: `ui/settings_tab.py` arma sus secciones con listas explícitas
    # y **no** lee el SCHEMA, así que ninguno de los tres aparece en la pestaña
    # Settings. Ponerlos ahí sigue siendo una decisión de producto, aparte de ésta.
    "paper_catalyst_exit_veto_enabled": SettingSpec(
        bool,
        False,
        doc=(
            "Gate 2c: el catalyst puede vetar una SELL de señal. DEFAULT OFF hasta que "
            "el backtest de T-CAT-6 lo valide (docs/catalyst_t_cat_4_design.md §7). "
            "Además requiere un catalyst_signal_provider inyectado."
        ),
    ),
    "paper_catalyst_veto_min_score": SettingSpec(
        (int, float),
        0.30,
        min=0.0,
        max=1.0,
        doc="Gate 2c: impact score mínimo para que el catalyst pueda vetar la SELL.",
    ),
    "paper_catalyst_veto_gray_high": SettingSpec(
        (int, float),
        0.50,
        min=0.0,
        max=1.0,
        doc="Gate 2c: techo de la banda gris de score en la que el veto aplica.",
    ),
    # ── Jobs del scheduler que se leían con fallback inline — tarea 160 ──────
    "dashboard_refresh_enabled": SettingSpec(
        bool,
        True,
        doc="Refresco diario del dashboard (job 7 del scheduler).",
    ),
    "price_tape_archive_enabled": SettingSpec(
        bool,
        True,
        doc=(
            "Tarea 244: archivo diario de la cinta intradía de price_cache a "
            "data/price_tape/ (job 8 del scheduler). Escribe, verifica y recién ahí borra "
            "lo más viejo que 7 días; con False, la tabla vuelve a crecer sin archivar."
        ),
    ),
    "surprise_build_enabled": SettingSpec(
        bool,
        True,
        doc="Rebuild semanal de surprise_profiles.json (job 4 del scheduler, T-CAT-5a).",
    ),
    # El default **espeja** `analysis.surprise_score.DEFAULT_BUILD_INTERVAL_DAYS`, que es
    # el fallback histórico. No se importa acá para no meterle a `settings_manager` una
    # dependencia de `analysis` (este módulo lo importa medio proyecto); el espejo lo
    # re-verifica un test, como los `BASELINE_*`/`LIVE_*` de harness_config.
    "surprise_build_interval_days": SettingSpec(
        int,
        7,
        min=1,
        max=365,
        doc="Cada cuántos días se regenera surprise_profiles.json (espeja DEFAULT_BUILD_INTERVAL_DAYS).",
    ),
    # Logging overrides (free-form: dict[str, str])
    "logging_levels": SettingSpec(dict, {}, doc="Per-module logging overrides {name: LEVEL}"),
}

# DEFAULTS dict mirrors SCHEMA — kept for backward compatibility with code
# that imported it directly (e.g. ``from config.settings_manager import DEFAULTS``).
DEFAULTS: dict[str, Any] = {key: spec.default for key, spec in SCHEMA.items()}

_CONFIG_PATH = Path.home() / ".finanzias" / "settings.json"


def _validate_value(key: str, value: Any) -> tuple[bool, str]:
    """
    Validate ``value`` against ``SCHEMA[key]``. Returns (is_valid, reason).
    Unknown keys are accepted (forward-compat for hand-added settings).
    """
    spec = SCHEMA.get(key)
    if spec is None:
        return True, ""

    # bool is a subclass of int — guard against True being accepted where int expected
    if spec.type is int and isinstance(value, bool):
        return False, "expected int, got bool"
    if spec.type is bool and not isinstance(value, bool):
        return False, "expected bool"

    if not isinstance(value, spec.type):
        return False, f"expected {spec.type}, got {type(value).__name__}"

    if spec.choices is not None and value not in spec.choices:
        return False, f"value {value!r} not in choices {spec.choices}"

    if spec.min is not None and value < spec.min:
        return False, f"value {value} below min {spec.min}"
    if spec.max is not None and value > spec.max:
        return False, f"value {value} above max {spec.max}"

    if spec.validator is not None and not spec.validator(value):
        return False, "custom validator rejected the value"

    return True, ""


class _SettingsManager:
    """Singleton-like settings manager. Access via module-level `settings`."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self.load()

    # ── Persistence ───────────────────────────────────────────────────────────

    def load(self) -> dict:
        """
        Read and validate ``settings.json`` against ``SCHEMA``. Invalid values
        and unparseable files fall back to defaults; the app never crashes on
        bad config. Triggers a re-save when invalid values were found, so the
        bad data gets pruned from disk on startup.
        """
        validated: dict[str, Any] = dict(DEFAULTS)
        had_invalid = False
        try:
            if _CONFIG_PATH.exists():
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    stored = json.load(f)
                if not isinstance(stored, dict):
                    raise ValueError(f"settings.json root is {type(stored).__name__}, expected dict")

                for key, value in stored.items():
                    ok, reason = _validate_value(key, value)
                    if ok:
                        validated[key] = value
                    else:
                        had_invalid = True
                        _log.warning("settings: discarding %r=%r — %s", key, value, reason)
        except Exception:
            _log.exception("Settings load failed; falling back to defaults")
            had_invalid = True

        self._data = validated
        if had_invalid:
            self.save()
        return dict(self._data)

    def save(self) -> None:
        try:
            _CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)
        except Exception:
            _log.exception("Settings save failed")

    # ── Access ────────────────────────────────────────────────────────────────

    def get(self, key: str, fallback: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, fallback))

    def set(self, key: str, value: Any) -> bool:
        """
        Set a setting with validation. Returns True on success, False on
        invalid value (in which case the existing value is preserved).
        """
        ok, reason = _validate_value(key, value)
        if not ok:
            _log.warning("settings.set(%r, %r) rejected: %s", key, value, reason)
            return False
        self._data[key] = value
        self.save()
        return True

    def set_ephemeral(self, key: str, value: Any) -> bool:
        """Set a value for **this process only** — valida como ``set()`` y NO persiste.

        **Tarea 181.** Existe porque un productor de artefactos necesita correr bajo una
        config **declarada** en vez de la que haya en ``~/.finanzias/settings.json``, y las
        dos alternativas eran malas:

        * ``set()`` llama a ``save()``, o sea que **le reescribiría el archivo a Chapa** —
          y ``save()`` vuelca el dict entero de memoria, así que se lleva puesta cualquier
          edición externa;
        * tocar ``_data`` desde cada script reparte acceso privado por todo ``scripts/`` y
          garantiza que alguien lo haga mal.

        El caso concreto: ``scripts/precompute_pit_signals.py`` llama a ``analyze()``, que
        lee ``hmm_enabled``/``stacking_enabled`` con ``default=True``. En una máquina sin
        ese archivo el store PIT —el sustrato de **todos** los runners modernos— saldría
        computado con los dos toggles **ON**, que es lo contrario de la config bajo la que
        se midió cada veredicto publicado, y **nada lo diría**.

        Valida igual que ``set()``: un valor inválido se rechaza y el anterior queda.
        """
        ok, reason = _validate_value(key, value)
        if not ok:
            _log.warning("settings.set_ephemeral(%r, %r) rejected: %s", key, value, reason)
            return False
        self._data[key] = value
        return True

    def reset(self) -> dict:
        self._data = dict(DEFAULTS)
        self.save()
        return dict(self._data)

    def all(self) -> dict:
        return dict(self._data)

    # Allow dict-style access
    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def __setitem__(self, key: str, value: Any) -> None:
        # Dict-style write keeps backward compatibility — invalid values are
        # silently dropped (with a log warning) rather than raising, so legacy
        # call-sites never break.
        self.set(key, value)


# Module-level singleton — import this everywhere.
settings = _SettingsManager()
