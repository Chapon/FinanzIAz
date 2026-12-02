"""
Pure gate functions shared between the live engine and the Sprint-1 harness.

Why this module exists
----------------------
The four gates (T01 ATR stops, T08 earnings blackout, T09 correlation,
T10 portfolio-vol overlay) used to live inline in
``paper_trading/engine.py`` and ``paper_trading/strategies.py``. That worked
fine for production, but the new harness (Sprint 1) needs to apply the same
gates inside ``analysis/portfolio_backtest.py`` — if we left the logic
duplicated it would drift the moment anyone changed one side.

Design rules
------------
* **No side effects.** No DB, no settings read, no logger. Callers provide all
  knobs (cutoffs, multipliers, vol targets) explicitly.
* **No globals.** Every dependency is a function argument or a callable
  provider, so tests and the harness can swap implementations freely.
* **Return enough to log.** Where the live engine wants to record "T09 skipped
  AAPL avg_corr=0.71 > 0.60", the gate returns the avg_corr value; the caller
  formats it. Likewise ATR returns the trigger reason string so the engine can
  stamp ``PaperOrder.reason`` without re-deriving it.

Each public function has a unit test in ``tests/test_paper_gates.py``. The
existing engine/strategies behaviour-level tests stay untouched and serve as
regression guardrails for the refactor.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeGuard

import numpy as np
import pandas as pd

# ── T01 ATR stop / trail / take-profit gate ────────────────────────────────────

# Reasons emitted by ``atr_exit_decision``. Anything starting with ``atr_`` is
# treated as a forced exit by downstream code (min-holding bypass, etc.).
ATR_EXIT_REASONS: tuple[str, ...] = ("atr_stop", "atr_tp", "atr_trail")

# Trail safeguard: only fire the trailing stop once the high-water mark is
# strictly above entry by at least this many ATRs. Below the threshold, the
# trail collapses onto the stop-loss and would whipsaw on the first down tick.
DEFAULT_TRAIL_MIN_EXCESS_ATRS = 1.0

# Sentinela del setting ``atr_trail_mult`` (T53): 0.0 ⇒ el trailing SIGUE al
# stop duro, que es el acople histórico (un solo knob movía las dos barreras).
# Cualquier valor > 0 desacopla las dos. Misma semántica que el ``None`` de
# ``analysis.exit_replay.AtrParams.trail_mult``, con el 0-es-off que usa el
# resto del esquema de settings.
TRAIL_MULT_FOLLOWS_STOP = 0.0


def effective_trail_mult(stop_mult: float, trail_mult: float | None) -> float:
    """Múltiplo que gobierna el trailing (T53).

    Espejo exacto de ``analysis.exit_replay.AtrParams.effective_trail_mult``:
    ``None`` (o el sentinela ``0.0``) ⇒ cae a ``stop_mult``, que es el
    comportamiento histórico. Cualquier otro valor desacopla el trailing del
    stop duro — el desacople que la Tarea 37 midió y esta tarea cabla.
    """
    if trail_mult is None or trail_mult <= TRAIL_MULT_FOLLOWS_STOP:
        return float(stop_mult)
    return float(trail_mult)


def is_atr_forced_exit_reason(reason: str | None) -> bool:
    """True iff ``reason`` was produced by :func:`atr_exit_decision`.

    Use this from the engine to decide whether a SELL bypasses the min-holding
    gate. Closed-market and other hard gates still apply regardless.
    """
    if not reason:
        return False
    return any(reason.startswith(prefix) for prefix in ATR_EXIT_REASONS)


def atr_exit_decision(
    *,
    current_price: float,
    avg_cost: float,
    high_water_mark: float | None,
    atr_value: float,
    stop_mult: float,
    tp_mult: float,
    trail_enabled: bool,
    trail_min_excess_atrs: float = DEFAULT_TRAIL_MIN_EXCESS_ATRS,
    trail_mult: float | None = None,
    hard_stop_enabled: bool = True,
) -> tuple[str | None, float | None]:
    """Decide whether an open position should be force-closed by the ATR gate.

    Returns ``(reason, trigger_level)``. ``reason`` is ``None`` when no
    threshold fired; otherwise it is one of ``atr_stop``, ``atr_trail``,
    ``atr_tp`` (prefixed with the human description used in
    ``PaperOrder.reason``).

    Evaluation order: hard stop → trail → take-profit. Only the first match
    wins, matching the live engine's behaviour.

    The trailing stop is suppressed unless the high-water mark is strictly
    above ``avg_cost`` by at least ``trail_min_excess_atrs * atr_value`` —
    without this, the trail duplicates the hard stop and noise-trips
    immediately after entry.

    **T53 — las dos barreras están desacopladas.** ``trail_mult`` gobierna el
    trailing y ``stop_mult`` el stop duro; ``trail_mult=None`` (el default)
    hace que el trailing siga al stop, que es el comportamiento histórico y
    deja a todos los callers existentes idénticos. ``hard_stop_enabled=False``
    apaga el stop duro **sin tocar** ``stop_mult`` — es la forma en que el
    engine expresa el candidato validado por la Tarea 37 (`soff_t2.0`), y es
    equivalente dígito por dígito al ``stop_mult=1e9`` con que el harness
    (``analysis.exit_replay``) corrió ese brazo.

    All numeric inputs are assumed to be positive floats. Returns
    ``(None, None)`` when any input is non-finite, ≤0, or otherwise
    degenerate; this matches the engine's defensive skip behaviour.
    """
    if not all(np.isfinite([current_price, avg_cost, atr_value])):
        return None, None
    if current_price <= 0 or avg_cost <= 0 or atr_value <= 0:
        return None, None
    if stop_mult < 0 or tp_mult < 0:
        return None, None
    if trail_mult is not None and (not np.isfinite(trail_mult) or trail_mult < 0):
        return None, None

    hwm = float(high_water_mark) if high_water_mark is not None else float(avg_cost)
    t_mult = effective_trail_mult(stop_mult, trail_mult)

    stop_level = avg_cost - stop_mult * atr_value
    tp_level = avg_cost + tp_mult * atr_value
    trail_level = hwm - t_mult * atr_value if trail_enabled else None

    if hard_stop_enabled and stop_level > 0 and current_price <= stop_level:
        reason = (
            f"atr_stop @ {current_price:.2f} ≤ {stop_level:.2f} "
            f"(entry {avg_cost:.2f} − {stop_mult:.1f}×ATR {atr_value:.2f})"
        )
        return reason, stop_level

    if (
        trail_enabled
        and trail_level is not None
        and trail_level > 0
        and current_price <= trail_level
        and hwm > avg_cost + trail_min_excess_atrs * atr_value
    ):
        reason = (
            f"atr_trail @ {current_price:.2f} ≤ {trail_level:.2f} "
            f"(peak {hwm:.2f} − {t_mult:.1f}×ATR {atr_value:.2f})"
        )
        return reason, trail_level

    if tp_level > 0 and current_price >= tp_level:
        reason = (
            f"atr_tp @ {current_price:.2f} ≥ {tp_level:.2f} "
            f"(entry {avg_cost:.2f} + {tp_mult:.1f}×ATR {atr_value:.2f})"
        )
        return reason, tp_level

    return None, None


def entry_risk_levels(
    *,
    entry_price: float,
    atr_value: float,
    stop_mult: float,
    tp_mult: float,
    hard_stop_enabled: bool = True,
) -> dict | None:
    """Niveles de riesgo ex-ante de una entrada long (display-only, V2).

    Reproduce los niveles que el gate ATR (:func:`atr_exit_decision`) va a
    enforcear sobre la posición una vez abierta: ``stop = entry − stop_mult×ATR``
    y ``TP = entry + tp_mult×ATR``. Devuelve además el **R:R implícito**
    (reward/risk = ``tp_mult/stop_mult``) para que cada compra tenga un precio
    objetivo y un stop concretos (pedido de Chapa 2026-07-06).

    **T53 — sin stop duro no hay R:R, y no se inventa uno.** Con
    ``hard_stop_enabled=False`` la posición **no tiene barrera de abajo al
    momento de entrar**: el trailing todavía no está armado (necesita que el
    HWM supere ``entry + trail_min_excess_atrs×ATR``, ver
    :func:`atr_exit_decision`), así que proyectar un "nivel de trailing" a la
    entrada mostraría un stop que **no puede dispararse**. Se devuelven
    ``stop=None`` y ``rr=None``, y el TP —que sí existe y no cambió— se
    conserva. Display-only, no filtra (regla 3).

    NO filtra ni bloquea nada (regla 3): es solo el número mostrado. Devuelve
    ``None`` ante inputs degenerados (no-finitos, ≤0, multiplicadores inválidos).
    """
    if not all(np.isfinite([entry_price, atr_value, stop_mult, tp_mult])):
        return None
    if entry_price <= 0 or atr_value <= 0 or stop_mult <= 0 or tp_mult < 0:
        return None
    tp = entry_price + tp_mult * atr_value
    if not hard_stop_enabled:
        return {
            "entry": float(entry_price),
            "stop": None,
            "tp": float(tp),
            "rr": None,
            "atr": float(atr_value),
        }
    stop = entry_price - stop_mult * atr_value
    risk = entry_price - stop  # = stop_mult × ATR
    reward = tp - entry_price  # = tp_mult × ATR
    rr = (reward / risk) if risk > 0 else None
    return {
        "entry": float(entry_price),
        "stop": float(stop),
        "tp": float(tp),
        "rr": (float(rr) if rr is not None else None),
        "atr": float(atr_value),
    }


def format_entry_risk_note(levels: dict | None) -> str | None:
    """Nota compacta y legible para ``PaperOrder.notes`` (V2).

    Ej.: ``"R:R 2.0 · stop $102.50 · TP $115.00"``. ``None`` si no hay niveles.
    Sin stop duro (T53) el R:R queda indefinido y la nota lo dice en vez de
    inventar un nivel: ``"R:R — · sin stop duro (trailing) · TP $115.00"``.
    """
    if not levels:
        return None
    rr = levels.get("rr")
    rr_txt = f"{rr:.1f}" if rr is not None else "—"
    stop = levels.get("stop")
    if stop is None:
        return f"R:R {rr_txt} · sin stop duro (trailing) · TP ${levels['tp']:.2f}"
    return f"R:R {rr_txt} · stop ${stop:.2f} · TP ${levels['tp']:.2f}"


def model_exit_fill_price(
    *,
    reason: str,
    trigger_level: float,
    bar_open: float | None,
    bar_high: float | None,
    bar_low: float | None,
    current_price: float,
) -> float:
    """Precio de fill *realista* para una salida forzada por nivel (T01).

    El nivel (``stop_level``/``trail_level``/``tp_level``) es solo el **gatillo**.
    El fill real depende de cómo la barra cruzó el nivel:

    Stops y trailing (se vende al **caer** bajo el nivel):
      * **Gap**: si la barra abrió en/por debajo del nivel (``open <= level``) el
        precio atravesó el nivel en el hueco → el fill realista es el ``open``
        (no hay forma de ejecutar en el nivel si nunca hubo precio ahí).
      * **Touch intradía**: si no abrió debajo pero el mínimo tocó el nivel
        (``low <= level < open``) el stop se habría ejecutado *en* el nivel →
        fill ≈ ``level``.
      * **Fallback**: sin OHLC utilizable, se usa ``current_price``.

    Take-profit (se vende al **subir** sobre el nivel): simétrico con
    ``open``/``high``.

    Devuelve siempre un float finito y positivo; ante cualquier valor degenerado
    cae a ``current_price``. El slippage se aplica *después*, en el fill, sobre
    este precio base.
    """
    cur = float(current_price)
    lvl = float(trigger_level)
    if not np.isfinite(lvl) or lvl <= 0:
        return cur

    def _ok(x: float | None) -> TypeGuard[float]:
        # TypeGuard y no bool: la funcion YA comprueba el None, pero con `bool` el
        # checker no puede saberlo y pedia un `float(...)` defensivo en cada uso.
        return x is not None and np.isfinite(x) and x > 0

    is_tp = str(reason).startswith("atr_tp")
    if not is_tp:
        # Sell-below (stop / trail).
        if _ok(bar_open) and float(bar_open) <= lvl:
            return float(bar_open)
        if _ok(bar_low) and float(bar_low) <= lvl:
            return lvl
        return cur
    # Take-profit: sell-above.
    if _ok(bar_open) and float(bar_open) >= lvl:
        return float(bar_open)
    if _ok(bar_high) and float(bar_high) >= lvl:
        return lvl
    return cur


# ── T08 earnings blackout gate ────────────────────────────────────────────────


def is_within_earnings_blackout(
    earnings_date: datetime | None,
    scan_at: datetime,
    blackout_days: int,
) -> bool:
    """True iff ``earnings_date`` falls within ±``blackout_days`` of ``scan_at``.

    Compared at calendar-day granularity so an earnings event scheduled for
    "tomorrow" trips a ±1 window regardless of the intraday scan time.
    Returns False when there is no known date or the gate is disabled
    (``blackout_days <= 0``).
    """
    if earnings_date is None or blackout_days <= 0:
        return False
    delta_days = (earnings_date.date() - scan_at.date()).days
    return abs(delta_days) <= blackout_days


# ── T09 correlation gate ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class CorrelationSkip:
    """One candidate rejected by :func:`select_uncorrelated_picks`."""

    ticker: str
    avg_correlation: float


ReturnsProvider = Callable[[str], "pd.Series | None"]


def select_uncorrelated_picks(
    ordered_candidates: list[str],
    held: list[str],
    free_slots: int,
    returns_provider: ReturnsProvider,
    threshold: float,
    *,
    mean_corr_fn: Callable[[pd.Series, list[pd.Series]], float | None] | None = None,
) -> tuple[list[str], list[CorrelationSkip]]:
    """VESTIGIAL after Sprint 3 (2026-05-29) — see ``docs/sprint2_kill_criteria.md``.

    The wiring that called this function (``_select_uncorrelated`` in
    ``paper_trading.strategies`` and the harness's ``_build_correlation_filter``)
    was removed because attribution found the gate never rejected a candidate
    in any realistic setup — ``analyze_stacked`` with a 0.55 buy threshold
    produces 1-2 BUYs per step, never reaching the "candidates > slots"
    condition the gate was designed for.

    The function itself is preserved as pure math (no I/O, no settings): the
    next time a strategy generates many simultaneous BUYs and wants a
    correlation filter, wire this up again rather than rewrite the logic.

    Pick up to ``free_slots`` candidates skipping any whose mean correlation
    with the active book exceeds ``threshold``.

    The "active book" is the union of currently held names and candidates
    already accepted in the same call — comparing only against pre-existing
    holdings would allow two highly-correlated new entries through together.

    A candidate with no usable history, or where the mean correlation can't be
    computed, is admitted (the gate never blocks on missing data). Each
    skipped pick is returned in ``skips`` with its measured correlation so the
    caller can log it.

    ``threshold >= 1.0`` short-circuits the gate entirely (returns the first
    ``free_slots`` candidates unmodified, no correlation work done).

    ``mean_corr_fn`` is injected so callers can supply their own implementation
    (in production, ``analysis.portfolio_risk.mean_correlation``; tests can
    pass a stub).
    """
    if free_slots <= 0:
        return [], []
    if threshold >= 1.0:
        return ordered_candidates[:free_slots], []

    if mean_corr_fn is None:
        from analysis.portfolio_risk import mean_correlation as _mc

        mean_corr_fn = _mc

    accepted: list[str] = []
    skipped: list[CorrelationSkip] = []
    for t in ordered_candidates:
        if len(accepted) >= free_slots:
            break
        cand_ret = returns_provider(t)
        compare_to = held + accepted
        if cand_ret is None or cand_ret.empty or not compare_to:
            accepted.append(t)
            continue
        held_rets = [r for h in compare_to if (r := returns_provider(h)) is not None and not r.empty]
        avg = mean_corr_fn(cand_ret, held_rets) if held_rets else None
        if avg is not None and avg > threshold:
            skipped.append(CorrelationSkip(ticker=t, avg_correlation=float(avg)))
            continue
        accepted.append(t)
    return accepted, skipped


# ── T10 portfolio volatility overlay ──────────────────────────────────────────

# T09 active de-risking: partial-SELL trims emitted by the strategy layer carry
# this reason prefix. The engine treats them as risk-driven exits that bypass
# the min-holding gate, mirroring the ``atr_`` stance above.
VOL_TRIM_REASON_PREFIX = "vol_trim"


def is_vol_trim_reason(reason: str | None) -> bool:
    """True iff ``reason`` was produced by the T09 active-trim layer.

    Used by the engine to let a vol-overlay trim bypass the min-holding gate —
    de-risking an over-volatile book should not be blocked just because a
    position was opened recently (same rationale as ATR forced exits).
    """
    if not reason:
        return False
    return reason.startswith(VOL_TRIM_REASON_PREFIX)


# ── T6.4 score-hysteresis: edad mínima para SELLs de señal ───────────────────

# Validado en T6.1 (docs/exit_replay_t61_2026-06-10.md): los SELLs por señal a
# 1-3 días de edad regalan el rally que el modelo (label 5d) predice. La única
# variante pre-registrada que pasó kill criteria fue min-holding 3 días
# hábiles (+3.18 pts, DD ratio 0.92). SELLs de convicción alta de venta
# (score < bypass) ejecutan directo — cierra el follow-up "signal_score
# bypass"; exits de riesgo (atr_*, vol_trim) nunca pasan por acá.


def signal_sell_min_age_block(
    *,
    reason: str | None,
    signal_score: float | None,
    opened_at: datetime | None,
    scan_at: datetime,
    min_age_bdays: int,
    bypass_score: float,
) -> str | None:
    """T6.4 — devuelve el motivo de bloqueo si el SELL de señal debe esperar.

    Bloquea un SELL cuando TODAS estas condiciones se cumplen:
      * ``min_age_bdays > 0`` (0 = gate apagado),
      * el reason NO es un exit de riesgo (``atr_*`` / ``vol_trim``),
      * hay ``signal_score`` (los rebalanceos/housekeeping van con None),
      * ``signal_score >= bypass_score`` (score bajo = convicción alta de
        venta → ejecuta directo),
      * la posición tiene menos de ``min_age_bdays`` días hábiles de edad
        (np.busday_count entre la fecha de apertura y la del scan).

    Devuelve None si el SELL puede ejecutar; si bloquea, devuelve el string
    de warning listo para loguear (mismo contrato que el resto de gates:
    el caller no re-deriva nada).
    """
    if min_age_bdays <= 0:
        return None
    if is_atr_forced_exit_reason(reason) or is_vol_trim_reason(reason):
        return None
    if signal_score is None:
        return None
    if signal_score < bypass_score:
        return None
    if opened_at is None:
        return None

    age_bdays = int(np.busday_count(opened_at.date(), scan_at.date()))
    if age_bdays >= min_age_bdays:
        return None
    return (
        f"SELL de señal bloqueado (T6.4 hysteresis): edad {age_bdays} días hábiles "
        f"< min {min_age_bdays} y score {signal_score:.2f} ≥ bypass {bypass_score:.2f}."
    )


@dataclass(frozen=True)
class VolOverlayResult:
    """Outcome of :func:`compute_vol_overlay`. ``factor < 1.0`` means the
    overlay engaged and the caller should multiply the picks' dollar map by it.
    ``sigma`` is the annualised σ of the combined (held + picks) book."""

    factor: float
    sigma: float | None
    scaled_weights: dict[str, float]


def compute_vol_overlay(
    combined_weights: dict[str, float],
    returns_df: pd.DataFrame | None,
    vol_target_annual: float,
    *,
    apply_fn: Callable | None = None,
) -> VolOverlayResult:
    """Compute the T10 portfolio-vol overlay factor for a candidate book.

    ``combined_weights`` is the union of currently-held weights (not being
    force-sold) and the new picks. ``returns_df`` is the aligned daily-returns
    frame for those tickers. ``vol_target_annual`` is the annualised σ ceiling
    (≤ 0 disables — the function returns ``factor=1.0`` immediately).

    Returns a :class:`VolOverlayResult` with the computed factor, the
    annualised σ of the book, and the scaled weights map. The caller is
    responsible for applying the factor to its picks' dollar map; this gate
    does not mutate anything.

    ``apply_fn`` is injected so callers can swap the implementation in tests.
    In production it is ``analysis.portfolio_risk.apply_portfolio_vol_overlay``.
    """
    if vol_target_annual <= 0 or not combined_weights:
        return VolOverlayResult(factor=1.0, sigma=None, scaled_weights=dict(combined_weights))

    if apply_fn is None:
        from analysis.portfolio_risk import apply_portfolio_vol_overlay

        fn = apply_portfolio_vol_overlay
    else:
        fn = apply_fn

    scaled, sigma, factor = fn(combined_weights, returns_df, vol_target_annual)
    return VolOverlayResult(
        factor=float(factor),
        sigma=(float(sigma) if sigma is not None else None),
        scaled_weights=dict(scaled),
    )


# ── T10 ADV (average daily volume) liquidity cap ──────────────────────────────

# Default trailing window (sessions) for the ADV estimate. ~1 trading month.
DEFAULT_ADV_LOOKBACK_DAYS = 20


def recent_adv_dollars(
    history: pd.DataFrame | None,
    lookback_days: int = DEFAULT_ADV_LOOKBACK_DAYS,
) -> float | None:
    """Average daily *dollar* volume over the last ``lookback_days`` sessions.

    ADV$ = mean(Close × Volume) across the trailing window. This is the
    realistic-fill anchor for the liquidity cap: we only assume we can absorb a
    fraction of a name's recent traded value.

    Returns ``None`` (caller fails open — no cap) when:
    * ``history`` is None or ``lookback_days <= 0``;
    * the frame lacks a ``Close`` or ``Volume`` column;
    * no finite, positive dollar-volume rows survive in the window.

    Never raises — any unexpected shape degrades to ``None``.
    """
    if history is None or lookback_days <= 0:
        return None
    try:
        if "Close" not in history.columns or "Volume" not in history.columns:
            return None
        tail = history.tail(lookback_days)
        dollar_vol = tail["Close"].astype(float) * tail["Volume"].astype(float)
        dollar_vol = dollar_vol[np.isfinite(dollar_vol)]
        if dollar_vol.empty:
            return None
        adv = float(dollar_vol.mean())
        return adv if np.isfinite(adv) and adv > 0 else None
    except Exception:
        return None


def adv_capped_notional(
    target_dollars: float,
    adv_dollars: float | None,
    cap_pct: float,
) -> tuple[float, bool]:
    """Cap a BUY notional at ``cap_pct`` of recent ADV$.

    Returns ``(capped_dollars, was_capped)``. ``cap_pct`` is a fraction in
    (0, 1] (e.g. 0.05 = 5 % of ADV). The order is left unchanged
    (``was_capped=False``) when:
    * the gate is disabled (``cap_pct <= 0``);
    * ADV is unknown or non-positive (``adv_dollars`` is None/≤0) — fail open;
    * the notional is non-finite or ≤0;
    * the order already fits under the ceiling.

    Otherwise the notional is trimmed down to ``cap_pct * adv_dollars`` and
    ``was_capped=True`` is returned so the caller can log the trim.
    """
    if cap_pct <= 0 or adv_dollars is None or adv_dollars <= 0:
        return target_dollars, False
    if not np.isfinite(target_dollars) or target_dollars <= 0:
        return target_dollars, False
    ceiling = cap_pct * adv_dollars
    if target_dollars <= ceiling:
        return target_dollars, False
    return ceiling, True


# ── Los gates del loop de ``run_scan`` (tarea 461) ─────────────────────────────
#
# Hasta la 461 vivían en línea adentro de ``run_scan`` (864 líneas). Acá están en el
# mismo orden en que el motor los aplica, y cada uno devuelve el aviso del scan (con el
# ticker adelante) o ``None`` si deja pasar. Los que necesitan la DB (el último ciclo
# del Gate 5, los ciclos del 5b) reciben el dato ya calculado: el motor lo pide sólo
# cuando el gate aplica, como antes. Los textos son los de siempre, al byte —
# ``tests/test_run_scan_paridad_t461.py`` lo verifica contra lo que el motor decía
# antes del refactor—.


@dataclass(frozen=True)
class GateConfig:
    """Los umbrales de los gates del loop, leídos una vez por scan."""

    enforce_hours: bool
    min_holding_min: int
    signal_sell_min_age: int
    signal_sell_bypass: float
    anti_flap_min: int
    min_trade_usd: float
    adv_cap_pct: float
    adv_lookback_days: int
    whipsaw_days: int
    whipsaw_min_loss: float
    churn_max_cycles: int
    churn_lookback_days: int
    earnings_blackout_days: int
    earnings_block_sells: bool
    catalyst_veto_enabled: bool
    catalyst_veto_min_score: float
    catalyst_veto_gray_high: float


def gate_config(get: Callable[[str, Any], Any]) -> GateConfig:
    """``GateConfig`` desde un lector de settings (``settings.get``), con los defaults de siempre.

    El lector entra por argumento para que este módulo siga sin leer settings por su cuenta.
    """
    return GateConfig(
        enforce_hours=bool(get("paper_enforce_market_hours", True)),
        min_holding_min=max(0, int(get("paper_min_holding_minutes", 60))),
        # T6.4 score-hysteresis: edad mínima (días hábiles) para SELLs de señal.
        signal_sell_min_age=max(0, int(get("paper_signal_sell_min_age_bdays", 3))),
        signal_sell_bypass=float(get("paper_signal_sell_bypass_score", 0.25)),
        anti_flap_min=max(0, int(get("paper_anti_flap_minutes", 30))),
        min_trade_usd=max(0.0, float(get("paper_min_trade_dollars", 50.0))),
        # T10 ADV liquidity cap. 0.0 = disabled (default). When >0 a BUY's
        # notional is trimmed to cap_pct of the ticker's recent ADV$.
        adv_cap_pct=max(0.0, float(get("paper_adv_cap_pct", 0.0))),
        adv_lookback_days=max(1, int(get("paper_adv_lookback_days", 20))),
        whipsaw_days=max(0, int(get("paper_whipsaw_lookback_days", 7))),
        whipsaw_min_loss=max(0.0, float(get("paper_whipsaw_min_loss_pct", 0.0))),
        # T6.5 anti-churn v2: frecuencia de ciclos, independiente del P/L.
        churn_max_cycles=max(0, int(get("paper_churn_max_cycles", 3))),
        churn_lookback_days=max(0, int(get("paper_churn_lookback_days", 10))),
        earnings_blackout_days=max(0, int(get("earnings_blackout_days", 2))),
        # T08 (Sprint 0): SELLs señaladas por estrategia pasan por default durante
        # el blackout — el setting permite restaurar el comportamiento legacy.
        earnings_block_sells=bool(get("earnings_blackout_block_sells", False)),
        # T-CAT-4 exit-veto (Gate 2c). DEFAULT OFF: solo se activa cuando el
        # backtest de T-CAT-6 lo valide (ver docs\catalyst_t_cat_4_design.md §7).
        catalyst_veto_enabled=bool(get("paper_catalyst_exit_veto_enabled", False)),
        catalyst_veto_min_score=float(get("paper_catalyst_veto_min_score", 0.30)),
        catalyst_veto_gray_high=float(get("paper_catalyst_veto_gray_high", 0.50)),
    )


def market_closed_warning(n_trades: int) -> str:
    """Gate 1 — el aviso del scan cuando el mercado está cerrado y hay señales."""
    return (
        "Mercado cerrado y paper_enforce_market_hours=True — "
        f"se generaron {n_trades} señales pero no se ejecutarán."
    )


def min_holding_block(
    ticker: str,
    side: str,
    *,
    risk_exit: bool,
    opened_at: datetime | None,
    scan_at: datetime,
    min_holding_min: int,
) -> str | None:
    """Gate 2 — tenencia mínima: un SELL que no es de riesgo espera ``min_holding_min`` minutos.

    Las salidas de riesgo (ATR, ``vol_trim``) no esperan: una posición recién abierta que se
    derrumba se tiene que poder cortar.
    """
    if side != "SELL" or min_holding_min <= 0 or risk_exit or opened_at is None:
        return None
    age_min = (scan_at - opened_at).total_seconds() / 60.0
    if age_min >= min_holding_min:
        return None
    return f"{ticker} SELL bloqueado: posición abierta hace {age_min:.1f} min < min_holding={min_holding_min} min."


def anti_flap_block(
    ticker: str, side: str, *, recent_sell_tickers: set[str], anti_flap_min: int
) -> str | None:
    """Gate 3 — anti-flap: no recomprar un ticker vendido hace menos de ``anti_flap_min``."""
    if side != "BUY" or ticker not in recent_sell_tickers:
        return None
    return f"{ticker} BUY bloqueado: anti-flap activo (SELL en últimos {anti_flap_min} min)."


def adv_cap_gate(
    ticker: str,
    target_dollars: float,
    adv: float | None,
    *,
    cap_pct: float,
    lookback_days: int,
) -> tuple[float | None, str | None]:
    """Gate 3b — techo por liquidez (T10): ``(nuevo notional o None si no cambia, aviso)``.

    No frena: recorta, y el Gate 4 decide si lo que queda es polvo. Sin ADV medible falla
    abierto **y lo dice** (tarea 103): ``was_capped=False`` es ambiguo entre «entraba bajo el
    techo» y «no pude medir», y el caso que importa es el segundo.
    """
    capped, was_capped = adv_capped_notional(float(target_dollars), adv, cap_pct)
    if adv is None or adv <= 0:
        return None, (
            f"{ticker} BUY SIN cap por ADV: no se pudo medir la liquidez "
            f"({lookback_days} ruedas) — gate 3b NO evaluado, orden intacta "
            f"por ${float(target_dollars):,.0f}."
        )
    if was_capped:
        return capped, (
            f"{ticker} BUY recortado por ADV: "
            f"${float(target_dollars):,.0f} → ${capped:,.0f} "
            f"({cap_pct:.0%} de ADV ${adv:,.0f})."
        )
    return None, None


def min_trade_block(
    ticker: str, side: str, target_dollars: float | None, *, min_trade_usd: float
) -> str | None:
    """Gate 4 — tamaño mínimo: una compra de polvo no paga su ida y vuelta."""
    if side != "BUY" or min_trade_usd <= 0:
        return None
    td = float(target_dollars or 0.0)
    if not 0 < td < min_trade_usd:
        return None
    return f"{ticker} BUY bloqueado: tamaño ${td:.2f} < mínimo ${min_trade_usd:.2f}."


def whipsaw_block(ticker: str, pnl_pct: float | None, *, whipsaw_days: int, min_loss: float) -> str | None:
    """Gate 5 — anti-whipsaw: no recomprar si el último ciclo cerrado en la ventana perdió."""
    if pnl_pct is None or not pnl_pct < -min_loss:
        return None
    return (
        f"{ticker} BUY bloqueado: anti-whipsaw — último ciclo "
        f"cerró con {pnl_pct:+.2f}% (umbral -{min_loss:.2f}%) "
        f"dentro de {whipsaw_days}d."
    )


def churn_block(ticker: str, n_cycles: int, *, max_cycles: int, lookback_days: int) -> str | None:
    """Gate 5b — anti-churn (T6.5): ``max_cycles`` ciclos cerrados en la ventana, sin mirar el P/L."""
    if n_cycles < max_cycles:
        return None
    return (
        f"{ticker} BUY bloqueado: anti-churn — {n_cycles} ciclos "
        f"cerrados en {lookback_days}d (máx {max_cycles - 1}). "
        f"Cooldown hasta que expire la ventana."
    )


def earnings_gate_outcome(
    ticker: str,
    side: str,
    earnings_date: datetime | None,
    *,
    provider_failed: bool,
    scan_at: datetime,
    blackout_days: int,
) -> tuple[str, str | None]:
    """Gate 6 — ``(clave del contador del scan, aviso si bloquea)``.

    La clave es la de la tarea 215: ``sin_dato`` (no hay fecha, lo normal),
    ``sin_dato_por_error`` (el provider se cayó: un outage que se veía igual que una vía
    libre), ``bloqueo`` o ``evaluado`` (corrió, tenía la fecha y no aplica).
    """
    if earnings_date is None:
        return ("sin_dato_por_error" if provider_failed else "sin_dato"), None
    if is_within_earnings_blackout(earnings_date, scan_at, blackout_days):
        return "bloqueo", (
            f"{ticker} {side} bloqueado: earnings el "
            f"{earnings_date:%Y-%m-%d} dentro de ±{blackout_days}d (blackout)."
        )
    return "evaluado", None


__all__ = [
    "ATR_EXIT_REASONS",
    "DEFAULT_ADV_LOOKBACK_DAYS",
    "DEFAULT_TRAIL_MIN_EXCESS_ATRS",
    "VOL_TRIM_REASON_PREFIX",
    "CorrelationSkip",
    "GateConfig",
    "ReturnsProvider",
    "VolOverlayResult",
    "adv_cap_gate",
    "adv_capped_notional",
    "anti_flap_block",
    "atr_exit_decision",
    "churn_block",
    "compute_vol_overlay",
    "earnings_gate_outcome",
    "effective_trail_mult",
    "gate_config",
    "is_atr_forced_exit_reason",
    "is_vol_trim_reason",
    "is_within_earnings_blackout",
    "market_closed_warning",
    "min_holding_block",
    "min_trade_block",
    "recent_adv_dollars",
    "select_uncorrelated_picks",
    "signal_sell_min_age_block",
    "whipsaw_block",
]
