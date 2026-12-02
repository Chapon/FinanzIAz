"""
Paper-trading engine — orchestrates scans, executions and approvals.

Public entry points
-------------------
``run_scan(account_id, *, prices_provider=None, history_provider=None)``
    Full scan cycle:
        1. fetch live prices for watchlist ∪ current positions,
        2. fetch OHLCV history for each ticker,
        3. call the account's strategy → list of ``TargetTrade``,
        4. in AUTO mode, fill every trade immediately (create a filled
           ``PaperOrder``, update cash & positions),
        5. in MANUAL mode, create ``pending`` orders for approval,
        6. snapshot equity, stamp ``last_scan_at`` / ``last_monthly_rebalance``.

``approve_order(order_id)`` / ``reject_order(order_id)``
    Pending-order lifecycle for MANUAL mode.

The engine is deterministic given the two *_provider callables, which is
what makes unit tests possible without real yfinance calls.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import perf_counter
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from analysis.portfolio_risk import annualized_portfolio_vol, returns_frame
from config.settings_manager import settings
from database.models import session_scope, utcnow_naive
from integrations.slack import (
    OrderNotice,
    SlackNotifier,
    default_notifier,
    format_scan_summary,
    select_notifiable,
)
from paper_trading import scan_candidates
from paper_trading.account import record_equity_snapshot
from paper_trading.dividends import DIAS_ATRASO_CALENDARIO, PISO_DIVIDENDOS, acreditar_dividendos
from paper_trading.dividends import dia as _dia_iso
from paper_trading.models import (
    PaperAccount,
    PaperOrder,
    PaperPosition,
    PaperWatchlistItem,
)
from paper_trading.splits import aplicar_splits
from paper_trading.strategies import (
    HistoryProvider,
    TargetTrade,
    get_strategy_fn,
)

PricesProvider = Callable[[list[str]], dict[str, float]]
EarningsProvider = Callable[[str], "datetime | None"]


# ── Default live providers (thin wrappers over yfinance cache) ────────────────


def _default_earnings_provider(ticker: str) -> datetime | None:
    """Next-earnings date for the T08 blackout gate. Fail-open (None on error)."""
    from data.yahoo_finance import get_next_earnings_date

    return get_next_earnings_date(ticker)


def _default_prices_provider(tickers: list[str]) -> dict[str, float]:
    from data.yahoo_finance import get_bulk_prices

    out: dict[str, float] = {}
    for ticker, info in get_bulk_prices(tickers).items():
        if info is None:
            continue
        px = info.get("price")
        if px is not None and np.isfinite(px) and px > 0:
            out[ticker] = float(px)
    return out


def _price_out_of_band(ticker: str, price: float | None, side: str | None = None) -> bool:
    """Sanity de escala (E5): True si NO hay que fillar a ``price``.

    Última línea de defensa antes de fillar, por si un precio de escala corrupta
    (~10× tipo KLAC 2026-06-01) esquiva el guard del fetch (provider inyectado en
    tests, precio cacheado de antes del guard, path alternativo). Fail-open si no
    hay referencia (no podemos juzgar la escala → no bloqueamos).

    **Con la referencia en duda (tarea 63): salir sí, entrar no.** El veredicto de
    escala lo da la misma función que usa el guard del fetch
    (``unreliable_reference``) —dos guards que con la misma referencia llegan a
    conclusiones opuestas son cómo una posición queda trabada—, pero encima va una
    decisión de política que **sí** mira el lado, y es la asimetría que el caso
    AVB reveló:

    * **SELL / desconocido → no se bloquea.** Este guard no distinguía el lado, y
      con un histórico podrido eso no evita una compra mala: deja la posición sin
      poder venderse. Quedar trapeado es peor que salir a un precio dudoso.
    * **BUY → se bloquea igual.** No alcanza con que la *cotización* sea creíble:
      el ATR y las barreras salen del **mismo histórico** que está en duda
      (``paper_history_period`` = ``2y``, el frame que en AVB quedó 2.793× fuera
      de escala), así que la posición entraría con un stop calculado en otra
      escala. Entrar es opcional; salir no.

    **Y la zona muerta DEBAJO de la banda (tarea 64): la misma asimetría.** Todo lo
    de arriba arranca cuando el precio vivo se sale de la banda del 50%. Una
    corrupción **menor** —un split fantasma de 1.3— deja el histórico fuera de
    escala con el precio **adentro**, así que nada de esto llega a correr y el ATR
    igual sale del frame podrido. Con los frames ``1d`` en desacuerdo por encima de
    la tolerancia calibrada (``scale_drift``, 10% — ver el bloque de la 64 en
    ``data/yahoo_finance``), **la entrada se bloquea y la salida no**, por el mismo
    argumento: entrar es opcional, salir no.

    **Lo que NO se hace, y es deliberado.** *No* se excluye al ticker del universo:
    eso lo volvería invisible, que es exactamente el modo de falla que la 63 vino a
    arreglar. *No* se elige el frame que coincide con la cotización: darle a la
    cotización el rol de árbitro es lo que hizo E5, y la 63 mostró que ese lado
    también se pudre. Con los dos frames en desacuerdo el cache **no puede
    arbitrar**, y la conducta correcta es no apostar plata nueva sobre él.
    """
    from data.yahoo_finance import (
        is_price_out_of_band,
        reference_close,
        scale_drift,
        unreliable_reference,
    )

    entrando = str(side or "").upper() == "BUY"
    ref = reference_close(ticker)
    if not is_price_out_of_band(price, ref):
        # T64 — el precio está en banda, pero los frames del histórico pueden no
        # estar en la misma escala. Sólo importa para ENTRAR (el ATR sale de ahí).
        drift = scale_drift(ticker)
        if drift is None:
            return False
        from config.logging_config import get_logger

        get_logger(__name__).warning(
            "El precio de %s está EN banda pero los frames del histórico NO coinciden — %s. %s",
            ticker.upper(),
            drift,
            (
                "La ENTRADA se bloquea: el ATR y las barreras saldrían de un histórico "
                "cuya escala el cache no puede arbitrar."
                if entrando
                else "La SALIDA no se bloquea: quedar trapeado es peor que salir con un histórico en duda."
            ),
        )
        return entrando
    reason = unreliable_reference(ticker, price, ref, allow_network=False)
    if reason is None:
        return True

    from config.logging_config import get_logger

    # Llegado aca `is_price_out_of_band` devolvio True, y eso exige que los dos
    # sean no-None (si falta cualquiera, hace fail-open y no llega).
    assert price is not None and ref is not None
    get_logger(__name__).error(
        "%s: %.4f fuera de banda vs el histórico (%.4f), pero la referencia NO es confiable — %s. %s",
        ticker.upper(),
        float(price),
        float(ref),
        reason,
        (
            "La ENTRADA se bloquea igual: el ATR y las barreras salen del mismo histórico en duda."
            if entrando
            else "El fill NO se bloquea: con una referencia dudosa este guard "
            "trabaría también la SELL y dejaría la posición sin salida."
        ),
    )
    return entrando


_VALID_YF_PERIODS = {"1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"}


def _resolve_history_period() -> str:
    """Período OHLCV configurable vía ``paper_history_period`` (default ``"2y"``),
    validado contra ``_VALID_YF_PERIODS``. Compartido por el provider per-ticker
    y el warm-up batch del scan para que no se desincronicen."""
    raw = settings.get("paper_history_period", "2y")
    return str(raw) if str(raw) in _VALID_YF_PERIODS else "2y"


def _default_history_provider(ticker: str) -> pd.DataFrame | None:
    """Fetch OHLCV history. Period is configurable via ``paper_history_period``
    (default ``"2y"``) — see ``config/settings_manager.py``."""
    from data.yahoo_finance import get_historical_data

    return get_historical_data(ticker, period=_resolve_history_period())


def _warm_up_history_cache(tickers: list[str]) -> None:
    """Warm-up de la cache OHLCV en UNA descarga batch antes de los
    ``history_provider`` per-ticker (estrategia, ATR exits, sigma).

    ``get_historical_data_batch`` escribe cada ticker a la cache, así que esos
    ``history_provider(ticker)`` pegan a cache fresca y no emiten un request (ni
    un handshake de crumb) por ticker → muchos menos 401.

    SPY entra al warm-up SOLO para cachear el benchmark de Métricas (V1); NO se
    agrega a ``tickers``, así que no toca precios ni gates. Por eso mismo es el
    **único símbolo sin re-fetch per-ticker**: si el batch lo saltea (throttle/
    401), su fila vieja queda intacta y el benchmark se congela mientras la
    equity avanza (tarea 22, BENCH-STALE). Fallback pata (a): cuando el batch no
    devuelve SPY, se lo re-pide solo — un único request, y SPY ya es el canario
    de NET1. Todo best-effort: cualquier fallo se loguea y no corta el scan.
    """
    if not tickers:
        return
    from analysis.metrics_panel import BENCHMARK_TICKER
    from config.logging_config import get_logger

    period = _resolve_history_period()
    warm: dict | None = None
    try:
        from data.yahoo_finance import get_historical_data_batch

        warm = get_historical_data_batch(sorted(set(tickers) | {BENCHMARK_TICKER}), period=period)
    except Exception:
        get_logger(__name__).exception("Batch history warm-up failed; falling back to per-ticker fetch")
    # tarea 22 (a): si el batch salteó/falló SPY, darle su propio fallback
    # per-ticker para que el benchmark no quede congelado en una fecha vieja.
    if (warm or {}).get(BENCHMARK_TICKER) is None:
        try:
            from data.yahoo_finance import get_historical_data

            get_historical_data(BENCHMARK_TICKER, period=period)
        except Exception:
            get_logger(__name__).exception("SPY benchmark fallback fetch failed")


def _warm_up_dividend_calendar(tickers: list[str]) -> None:
    """Puebla ``dividend_calendar_cache`` antes de acreditar dividendos (tarea 222).

    Va acá, al lado del warm-up de barras, y **no** en un job del scheduler. El enunciado
    de la 222 decía que hacía falta un job porque *«el engine no pega a la red»*, y eso
    era **falso**: ``_warm_up_history_cache``, treinta líneas más arriba, hace un batch
    contra Yahoo en cada scan. Lo que nunca pega a la red es el **guard** del engine
    (tarea 130), que es otra cosa. Verificarlo antes de diseñar ahorró un job entero.

    Cache-first con TTL de 24 h, así que en el uso normal esto no emite un request. Y es
    best-effort a propósito: si falla, ``acreditar_dividendos`` simplemente no encuentra
    ex-dates y el scan sigue — un crédito que no llega es plata que la cuenta ya no
    cobraba antes de esta tarea, mientras que un scan que se cae por el calendario sería
    una regresión nueva.
    """
    if not tickers:
        return
    from config.logging_config import get_logger

    try:
        from data.yahoo_finance import get_bulk_dividend_calendar

        get_bulk_dividend_calendar(sorted(set(tickers)))
    except Exception:
        get_logger(__name__).exception("Dividend calendar warm-up failed; el scan sigue sin acreditar")


def _warm_up_split_events(tickers: list[str]) -> None:
    """Llena el memo de ``get_split_events`` para las posiciones abiertas (tarea 262).

    Con red, al lado del warm-up de barras y del calendario de dividendos, **antes** de
    abrir la escritura: el ajuste lee después sin red. Best-effort: si falla, el ajuste no
    encuentra eventos y la posición queda como antes de esta tarea.
    """
    if not tickers:
        return
    from config.logging_config import get_logger

    try:
        from data.yahoo_finance import get_split_events

        for t in sorted(set(tickers)):
            get_split_events(t, allow_network=True)
    except Exception:
        get_logger(__name__).exception("Split events warm-up failed; el scan sigue sin ajustar splits")


def _split_events_for(tickers: list[str]) -> dict[str, list[tuple[str, float]]]:
    """Los eventos de split memoizados, **sin red** (tarea 262). Separado para los tests."""
    try:
        from data.yahoo_finance import get_split_events
    except Exception:  # pragma: no cover — sin yfinance no hay splits que ajustar
        return {}
    return {t: get_split_events(t, allow_network=False) for t in sorted(set(tickers))}


def _declare_scale_drift(tickers: list[str]) -> list[str]:
    """Declara los tickers cuyos frames ``1d`` NO están en la misma escala (T64).

    Corre **incondicional** y después del warm-up —o sea sobre el cache más fresco
    que va a haber este scan—, que es lo que lo distingue de la **63**: aquélla
    cruza los frames sólo cuando el precio vivo ya salió de la banda del 50%, así
    que una corrupción **menor** nunca la despierta. Y una corrupción menor igual
    duele: el ATR y las barreras salen del histórico, así que un frame 1,3× chico
    da un stop 1,3× más ajustado que el que la política dice.

    **Declara, no decide** — la política vive en ``_price_out_of_band``, que es el
    punto donde hay un lado (BUY/SELL) que mirar. Es offline (no pega a la red) y
    barato: 130 tickers en 0,6 s. Best-effort: nunca corta un scan.
    """
    out: list[str] = []
    try:
        from config.logging_config import get_logger
        from data.yahoo_finance import scale_drift

        log = get_logger(__name__)
        for ticker in tickers:
            drift = scale_drift(ticker)
            if drift is None:
                continue
            msg = (
                f"{drift} — el ATR y las barreras salen de ese histórico, así que "
                f"las ENTRADAS de {drift.ticker} quedan bloqueadas hasta que los "
                f"frames coincidan (las SALIDAS no)"
            )
            log.warning("DRIFT DE ESCALA — %s", msg)
            out.append(msg)
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("scale drift declaration failed")
    return out


def _is_market_open_safe() -> bool:
    """Wrapper around data.yahoo_finance.is_market_open() that never raises."""
    try:
        from data.yahoo_finance import is_market_open

        open_, _ = is_market_open()
        return bool(open_)
    except Exception:
        return False


def _estimate_book_sigma(positions, prices, history_provider) -> float | None:
    """Annualised σ of the current book for the equity snapshot (T10).

    Best-effort: weights are market-value shares, σ = sqrt(wᵀΣw)·sqrt(252) over
    60-day daily returns. Returns ``None`` when there are no positions or not
    enough history — never raises, so it can't break a scan.
    """
    try:
        if not positions:
            return None
        mv = {}
        total = 0.0
        for p in positions:
            px = prices.get(p.ticker, p.avg_cost) or p.avg_cost
            val = float(p.shares) * float(px)
            if val > 0:
                mv[p.ticker] = val
                total += val
        if total <= 0:
            return None
        weights = {t: v / total for t, v in mv.items()}
        ret_df = returns_frame(list(weights.keys()), history_provider)
        sigma = annualized_portfolio_vol(weights, ret_df)
        return float(sigma) if sigma > 0 else None
    except Exception:
        return None


def _last_closed_cycle_pnl_pct(
    session,
    account_id: int,
    ticker: str,
    within_days: int,
) -> float | None:
    """Return the realized P/L % of the most recent closed cycle for ``ticker``,
    or ``None`` if there is no SELL fill for the ticker within ``within_days``.

    A "cycle" is the set of BUY fills between two consecutive SELLs (or, for
    the first cycle, all BUYs preceding the first SELL). We weight BUY prices
    by ``fill_shares`` and compare against the last SELL's ``fill_price``.

    Used by Gate 5 (anti-whipsaw) to decide whether a fresh BUY should be
    blocked because the same ticker was just sold at a loss.
    """
    if within_days <= 0:
        return None

    cutoff = utcnow_naive() - timedelta(days=within_days)

    last_sell = (
        session.query(PaperOrder)
        .filter(PaperOrder.account_id == account_id)
        .filter(PaperOrder.ticker == ticker)
        .filter(PaperOrder.side == "SELL")
        .filter(PaperOrder.status == "filled")
        .filter(PaperOrder.filled_at >= cutoff)
        .order_by(PaperOrder.filled_at.desc())
        .first()
    )
    if last_sell is None or not last_sell.fill_price:
        return None

    prev_sell = (
        session.query(PaperOrder)
        .filter(PaperOrder.account_id == account_id)
        .filter(PaperOrder.ticker == ticker)
        .filter(PaperOrder.side == "SELL")
        .filter(PaperOrder.status == "filled")
        .filter(PaperOrder.filled_at < last_sell.filled_at)
        .order_by(PaperOrder.filled_at.desc())
        .first()
    )

    buys_q = (
        session.query(PaperOrder)
        .filter(PaperOrder.account_id == account_id)
        .filter(PaperOrder.ticker == ticker)
        .filter(PaperOrder.side == "BUY")
        .filter(PaperOrder.status == "filled")
        .filter(PaperOrder.filled_at <= last_sell.filled_at)
    )
    if prev_sell is not None:
        buys_q = buys_q.filter(PaperOrder.filled_at > prev_sell.filled_at)
    buys = buys_q.all()
    if not buys:
        return None

    total_shares = sum(float(b.fill_shares or 0.0) for b in buys)
    total_cost = sum(float(b.fill_shares or 0.0) * float(b.fill_price or 0.0) for b in buys)
    if total_shares <= 0 or total_cost <= 0:
        return None
    avg_buy = total_cost / total_shares
    if avg_buy <= 0:
        return None
    return (float(last_sell.fill_price) - avg_buy) / avg_buy * 100.0


def _closed_cycles_count(
    session,
    account_id: int,
    ticker: str,
    within_days: int,
) -> int:
    """Count closed cycles for ``ticker`` whose closing SELL filled within
    ``within_days`` (calendar days).

    Walks every filled order for the ticker chronologically tracking net
    shares; a SELL fill that leaves the position at ~zero closes a cycle.
    Partial SELLs (e.g. T09 vol-overlay trims) do NOT count — only full
    exits do, so de-risking a position never feeds the churn counter.

    Used by Gate 5b (anti-churn v2 / T6.5): the anti-whipsaw gate only looks
    at *losing* cycles, which is why it never slowed the KO churn (3 cycles
    in 7 days, the first one a winner). This counter is P/L-agnostic.
    """
    if within_days <= 0:
        return 0

    cutoff = utcnow_naive() - timedelta(days=within_days)

    fills = (
        session.query(PaperOrder)
        .filter(PaperOrder.account_id == account_id)
        .filter(PaperOrder.ticker == ticker)
        .filter(PaperOrder.status == "filled")
        .order_by(PaperOrder.filled_at.asc())
        .all()
    )

    shares = 0.0
    count = 0
    for o in fills:
        qty = float(o.fill_shares or 0.0)
        if qty <= 0:
            continue
        if o.side == "BUY":
            shares += qty
        elif o.side == "SELL":
            shares -= qty
            # Tolerancia relativa: floats de shares fraccionales acumulan ruido.
            if shares <= max(1e-6, abs(qty) * 1e-9):
                shares = 0.0
                if o.filled_at is not None and o.filled_at >= cutoff:
                    count += 1
    return count


# ── ATR-stop gate (T01) ───────────────────────────────────────────────────────


# Re-exported for backward compatibility with callers that import
# ``ATR_EXIT_REASONS`` from this module. Authoritative source is
# ``paper_trading.gates``.
from analysis.impact_score import exit_veto_block
from paper_trading.gates import (
    ATR_EXIT_REASONS,  # noqa: F401 — re-export retrocompatible, ver el comentario de arriba
    GateConfig,
    adv_cap_gate,
    anti_flap_block,
    atr_exit_decision,
    churn_block,
    earnings_gate_outcome,
    gate_config,
    is_atr_forced_exit_reason,
    is_vol_trim_reason,
    is_within_earnings_blackout,
    market_closed_warning,
    min_holding_block,
    min_trade_block,
    model_exit_fill_price,
    recent_adv_dollars,
    signal_sell_min_age_block,
    whipsaw_block,
)

if TYPE_CHECKING:  # import solo para tipos: en runtime crearia un ciclo
    from analysis.impact_score import CatalystSignal

# Provider for the T-CAT-4 exit-veto: (ticker, scan_at) -> CatalystSignal | None.
# Injected and default None so the default trading path never builds the
# (expensive) reaction table; the veto is also gated behind a default-OFF flag.
CatalystSignalProvider = Callable[[str, datetime], "CatalystSignal | None"]


def _is_atr_forced_exit(reason: str | None) -> bool:
    """True iff ``reason`` was produced by ``_compute_atr_forced_exits``.

    Thin wrapper preserved for backward compatibility — the authoritative
    implementation now lives in :func:`paper_trading.gates.is_atr_forced_exit_reason`.
    """
    return is_atr_forced_exit_reason(reason)


def _compute_atr_forced_exits(
    positions: list,
    prices: dict[str, float],
    history_provider,
) -> list:
    """
    Evaluate each open position against the ATR stop/TP/trailing levels.

    Returns a list of ``TargetTrade`` SELLs for the tickers whose live price
    crossed at least one threshold. The per-position decision is delegated to
    :func:`paper_trading.gates.atr_exit_decision`; this wrapper handles the
    loop, the settings reads, the ATR computation, and the ``TargetTrade``
    construction so the gate module stays pure.

    The caller is responsible for updating ``high_water_mark`` separately,
    *after* this function has read the pre-update high — keeps the trailing
    stop semantics correct.
    """
    from analysis.atr import compute_atr
    from paper_trading.strategies import TargetTrade

    if not bool(settings.get("atr_stops_enabled", False)):
        return []

    period = max(2, int(settings.get("atr_period", 14)))
    stop_mult = max(0.0, float(settings.get("atr_stop_mult", 2.0)))
    tp_mult = max(0.0, float(settings.get("atr_tp_mult", 4.0)))
    trail_enabled = bool(settings.get("atr_trail_enabled", True))
    # T53 — las dos barreras desacopladas. Los defaults son el comportamiento
    # histórico: trail_mult=0 ⇒ el trailing sigue al stop, hard stop prendido.
    trail_mult = max(0.0, float(settings.get("atr_trail_mult", 0.0)))
    hard_stop_enabled = bool(settings.get("atr_hard_stop_enabled", True))

    out: list = []
    for pos in positions:
        px = prices.get(pos.ticker)
        if px is None or not np.isfinite(px) or px <= 0:
            continue
        if pos.shares is None or pos.shares <= 1e-9:
            continue
        if pos.avg_cost is None or pos.avg_cost <= 0:
            continue

        df = history_provider(pos.ticker)
        atr = compute_atr(df, period=period)
        if atr is None or not np.isfinite(atr) or atr <= 0:
            continue

        reason, level = atr_exit_decision(
            current_price=float(px),
            avg_cost=float(pos.avg_cost),
            high_water_mark=pos.high_water_mark,
            atr_value=float(atr),
            stop_mult=stop_mult,
            tp_mult=tp_mult,
            trail_enabled=trail_enabled,
            trail_mult=trail_mult,
            hard_stop_enabled=hard_stop_enabled,
        )
        if reason is None:
            continue

        # Fill realista (T01 #2/#3): el nivel es solo el GATILLO; el fill real
        # depende de cómo la barra cruzó el nivel (gap-open vs touch intradía).
        # Lo modelamos con el OHLC de la última barra y dejamos constancia honesta
        # del precio efectivo + el gap respecto del nivel en el ``reason``.
        bar_o = bar_h = bar_l = None
        try:
            if df is not None and not df.empty:
                if "Open" in df.columns:
                    bar_o = float(df["Open"].iloc[-1])
                if "High" in df.columns:
                    bar_h = float(df["High"].iloc[-1])
                if "Low" in df.columns:
                    bar_l = float(df["Low"].iloc[-1])
        except (ValueError, TypeError, IndexError, KeyError):
            bar_o = bar_h = bar_l = None

        fill_override = None
        if level is not None and np.isfinite(level) and level > 0:
            modeled = model_exit_fill_price(
                reason=reason,
                trigger_level=float(level),
                bar_open=bar_o,
                bar_high=bar_h,
                bar_low=bar_l,
                current_price=float(px),
            )
            if modeled is not None and np.isfinite(modeled) and modeled > 0:
                fill_override = float(modeled)
                gap_pct = (modeled - float(level)) / float(level) * 100.0
                reason = f"{reason} | fill≈{modeled:.2f} (gap {gap_pct:+.2f}% vs nivel)"

        out.append(
            TargetTrade(
                ticker=pos.ticker,
                side="SELL",
                target_shares=float(pos.shares),  # full close
                target_dollars=None,
                reason=reason,
                source="atr_stop_gate",
                signal_score=1.0,  # max conviction — see roadmap T01
                fill_price_override=fill_override,
            )
        )

    return out


def _buy_risk_note(ticker: str, entry_price: float, history_provider) -> str | None:
    """Nota R:R/stop/TP para una BUY (V2, display-only, fail-open).

    Computa el ATR del ticker (mismos params que el gate ATR) y deriva los
    niveles de riesgo ex-ante que el engine enforcearía sobre la posición, para
    estamparlos en ``PaperOrder.notes`` y mostrarlos en la UI de Paper. NO toca
    ninguna decisión (regla 3). Devuelve ``None`` si no se puede computar (sin
    historia/ATR) **o si las barreras no existen** (``atr_stops_enabled=False``,
    tarea 55) — la orden se crea igual.
    """
    try:
        from analysis.atr import compute_atr
        from paper_trading.gates import entry_risk_levels, format_entry_risk_note

        # Tarea 55 — el MASTER SWITCH primero. Con `atr_stops_enabled=False`
        # (que es el **default**) `_atr_exit_trades` devuelve `[]` y no hay stop,
        # ni TP, ni trailing: **ninguna** de las barreras que esta nota dibuja se
        # puede disparar. Estamparlas igual es mostrar un plan de salida que el
        # motor no tiene.
        #
        # Es el mismo defecto que la 53 arregló un escalón adentro —con el stop
        # duro apagado, `entry_risk_levels` deja de proyectar un stop y devuelve
        # `rr=None`, porque el trailing todavía no está armado— y que quedó sin
        # arreglar del lado del master. Acá no sobrevive ni el TP: con el switch
        # en `False` no queda barrera de ninguna clase, así que no hay nota.
        if not bool(settings.get("atr_stops_enabled", False)):
            return None
        if entry_price is None or not np.isfinite(entry_price) or entry_price <= 0:
            return None
        period = max(2, int(settings.get("atr_period", 14)))
        stop_mult = max(0.0, float(settings.get("atr_stop_mult", 2.0)))
        tp_mult = max(0.0, float(settings.get("atr_tp_mult", 4.0)))
        df = history_provider(ticker)
        atr = compute_atr(df, period=period)
        if atr is None or not np.isfinite(atr) or atr <= 0:
            return None
        levels = entry_risk_levels(
            entry_price=float(entry_price),
            atr_value=float(atr),
            stop_mult=stop_mult,
            tp_mult=tp_mult,
            hard_stop_enabled=bool(settings.get("atr_hard_stop_enabled", True)),
        )
        return format_entry_risk_note(levels)
    except Exception:
        return None


def _update_high_water_marks(positions: list, prices: dict[str, float]) -> None:
    """
    Seed / advance ``high_water_mark`` for each position based on the live
    price. NULL HWM is seeded with the current price (or avg_cost, whichever
    is higher — protects against the seed being below entry on a down tick).
    Existing HWM is advanced only if the new price is strictly higher.

    Called *after* ``_compute_atr_forced_exits`` so the trailing stop uses
    the pre-update HWM.
    """
    for pos in positions:
        px = prices.get(pos.ticker)
        if px is None or not np.isfinite(px) or px <= 0:
            continue
        if pos.high_water_mark is None:
            seed = max(float(px), float(pos.avg_cost or 0.0))
            pos.high_water_mark = float(seed)
        elif float(px) > float(pos.high_water_mark):
            pos.high_water_mark = float(px)


# ── Earnings-blackout gate (T08) ───────────────────────────────────────────────


def _earnings_blackout_hit(
    earnings_date: datetime | None,
    scan_at: datetime,
    blackout_days: int,
) -> bool:
    """Thin wrapper preserved for backward compatibility — see
    :func:`paper_trading.gates.is_within_earnings_blackout`.
    """
    return is_within_earnings_blackout(earnings_date, scan_at, blackout_days)


# ── Scan result type ──────────────────────────────────────────────────────────


@dataclass
class ScanResult:
    account_id: int
    scan_at: datetime
    mode: str  # "auto" | "manual"
    strategy: str
    prices: dict[str, float]
    generated: int = 0  # total trades proposed by strategy
    filled: int = 0  # executed immediately
    queued: int = 0  # pending approval
    skipped: int = 0  # rejected by engine (no price, insufficient cash, …)
    prices_requested: int = 0  # tickers para los que se pidió precio este scan
    prices_missing: int = 0  # cuántos quedaron sin precio usable (B3 telemetría)
    # OPS1(c) — timing por fase (segundos): fetch (warm-up + precios), analyze
    # (ATR exits + strategy) y process (loop de gates+fill; van interleaveados en
    # el mismo loop, no se separan en tiempo). ``scan_seconds`` es el total
    # wall-clock del scan. Sin esto no se puede decidir si bajar el intervalo de
    # 15 min es viable ni detectar degradación de Yahoo antes de que muerda.
    phase_seconds: dict[str, float] = field(default_factory=dict)
    scan_seconds: float = 0.0
    equity_before: float = 0.0
    equity_after: float = 0.0
    warnings: list[str] = field(default_factory=list)
    filled_orders: list[int] = field(default_factory=list)
    pending_orders: list[int] = field(default_factory=list)
    # Session-detached snapshots of the orders created this scan, used to build
    # the T12 Slack summary after the transaction closes. Captured at create/
    # fill time so the message is safe to compose outside the DB session.
    new_orders: list[OrderNotice] = field(default_factory=list)
    # LOG-HYGIENE (tarea 25a) — resumen de los entrenamientos XGBoost de este
    # scan, en una línea, en vez de dos líneas por ticker. ``None`` cuando no se
    # entrenó nada, que es el caso normal a partir del 2º scan del día desde que
    # el cache sobrevive (tarea 24).
    ml_training: str | None = None

    # GARCH-FRAGIL (tarea 67) — resumen de los NO-FIT de GARCH de este scan.
    # ``None`` cuando fitearon todos, que es el caso normal (130 de 133 en el
    # barrido de la 29c). Que aparezca es la señal de que hay tickers al filo de
    # la convergencia, y el motivo distingue "no hay datos" de "no converge" —
    # justo lo que el `None` del borde no dejaba ver.
    garch_no_fit: str | None = None

    # GATE-SIN-RASTRO (tarea 215) — qué hizo el **Gate 6** (earnings blackout) en cada
    # evaluación de este scan, agregado. Claves: ``evaluado`` (había fecha y quedó fuera
    # de la ventana), ``bloqueo`` (había fecha y adentro), ``sin_dato`` (el provider no
    # tenía fecha) y ``sin_dato_por_error`` (el provider reventó).
    #
    # **Por qué hacía falta.** ``warnings`` se llena cuando un gate **bloquea**, así que
    # el log contaba bien los rechazos y **nada** de las evaluaciones que pasaron: desde
    # afuera, *«evalué la fecha y no aplica»* y *«no tuve dato, fail-open»* eran
    # idénticos. La segunda es un outage disfrazado de vía libre, y no se podía contar.
    # Lo destapó una mutación de la 213 que quedó verde: cambiar el provider de una fecha
    # lejana a ``None`` no rompía ningún test, porque nada distinguía los dos casos.
    #
    # Es la misma forma que ``garch_no_fit`` de arriba —*«el motivo distingue "no hay
    # datos" de "no converge"»*— y que el ``degraded`` de la 210 en el harvest. Va como
    # **contador agregado por scan** y no como warning por trade **a propósito**: eso
    # último es el spam que la T25 y la racha de la 63 vinieron a apagar.
    earnings_gate: dict[str, int] = field(default_factory=dict)

    # Tarea 201 — los tickers cuyo precio decidió la segunda opinión este scan: con el
    # precio sustituido (``kind="sustituido"``) o sin precio (``kind="sin_precio"``).
    price_disputes: list[dict] = field(default_factory=list)

    # Tarea 297 — factores de Yahoo que no son un split (spin-off o dato podrido) en el
    # ex-date de una posición abierta: ``{ticker, ex_date, ratio, texto}``. No se ajustan.
    factores_sin_tratar: list[dict] = field(default_factory=list)

    def summary(self) -> str:
        base = (
            f"Scan {self.scan_at:%Y-%m-%d %H:%M} · {self.strategy} · {self.mode}  "
            f"· generated={self.generated} filled={self.filled} "
            f"queued={self.queued} skipped={self.skipped}  "
            f"· equity ${self.equity_before:,.2f} → ${self.equity_after:,.2f}"
        )
        if self.scan_seconds > 0:
            phases = " ".join(f"{k} {v:.2f}s" for k, v in self.phase_seconds.items())
            base += f"  · {self.scan_seconds:.2f}s ({phases})"
        if self.ml_training:
            base += f"  · {self.ml_training}"
        if self.garch_no_fit:
            base += f"  · {self.garch_no_fit}"
        # Tarea 215: sólo se imprime lo que **no** es el camino feliz. Un scan donde el
        # Gate 6 evaluó todo con fecha conocida no agrega nada al renglón — si cada scan
        # sano dijera `earnings: evaluado 8`, el día que diga `sin_dato 8` nadie lo vería.
        # Es el mismo criterio del nivel de log de la 207: lo raro tiene que destacar.
        sin_dato = self.earnings_gate.get("sin_dato", 0)
        rotos = self.earnings_gate.get("sin_dato_por_error", 0)
        if sin_dato or rotos:
            partes = []
            if rotos:
                partes.append(f"{rotos} por fetch caído")
            if sin_dato:
                partes.append(f"{sin_dato} sin fecha")
            base += "  · earnings-gate fail-open: " + ", ".join(partes)
        return base


# ── Main entry point ──────────────────────────────────────────────────────────


def _un_aviso_de_barra_provisional_por_scan(fn):
    """Tarea 407: todo lo que el scan baja va en un solo lote de aviso de barra provisional.

    La fase ``analyze`` pide los frames de a un ticker y cada camino público de fetch
    resumía por su cuenta: 126 líneas WARNING en el scan del 05/11. Va como decorador para
    no reindentar ``run_scan``. Importa ``data.yahoo_finance`` al llamar, como el resto
    del motor.
    """

    @functools.wraps(fn)
    def envuelto(*args, **kwargs):
        from data.yahoo_finance import avisos_provisionales_en_lote

        with avisos_provisionales_en_lote():
            return fn(*args, **kwargs)

    return envuelto


@dataclass
class _Scan:
    """El estado de un scan, compartido entre las fases de ``run_scan`` (tarea 461).

    Hasta la 461 todo esto eran variables locales de una sola función de 864 líneas. Las
    fases se llaman en el mismo orden, dentro de la misma transacción, y leen y escriben
    acá lo que antes leían y escribían en el scope de ``run_scan``.
    """

    session: Any
    acct: PaperAccount
    account_id: int
    account_name: str
    account_slack_notify: bool
    watchlist: list[str]
    positions: list[PaperPosition]
    tickers: list[str]
    scan_warnings: list[str] = field(default_factory=list)
    factores_raros: list = field(default_factory=list)
    factores_msgs: list[str] = field(default_factory=list)
    prices: dict[str, float] = field(default_factory=dict)
    disputes: dict = field(default_factory=dict)
    dispute_sells_seen: set[str] = field(default_factory=set)
    missing_tickers: list[str] = field(default_factory=list)
    equity_before: float = 0.0
    t_after_fetch: float = 0.0
    t_after_analyze: float = 0.0
    atr_exit_tickers: set[str] = field(default_factory=set)
    trades: list[TargetTrade] = field(default_factory=list)
    candidatos: Any = None
    result: Any = None  # ScanResult, creado en `_scan_decidir`
    market_blocked: bool = False
    any_monthly: bool = False
    positions_after: list[PaperPosition] = field(default_factory=list)


class _MemosDelScan:
    """Earnings e historia, pedidos a lo sumo una vez por ticker y por scan.

    Fail-open los dos: un provider que revienta se trata como «no hay dato» y se loguea, así
    que una API de calendario inestable nunca frena el trading.
    """

    def __init__(self, history_provider: HistoryProvider, earnings_provider: EarningsProvider):
        self.history_provider = history_provider
        self.earnings_provider = earnings_provider
        self.earnings_seen: dict[str, datetime | None] = {}
        # Tickers cuyo provider de earnings **reventó** (tarea 215). Se guarda aparte de
        # `earnings_seen` porque los dos terminan en `None` y significan cosas
        # distintas: "no hay fecha" es normal y frecuente, "el fetch se cayó" es un
        # outage. Mismo criterio que la 210 usó para `_getattr`: levantar != devolver
        # vacío, y meterlos en la misma bolsa es lo que hace ciego al reporte.
        self.earnings_rotos: set[str] = set()
        self.history_seen: dict[str, pd.DataFrame | None] = {}

    def earnings_date_for(self, ticker: str) -> datetime | None:
        if ticker in self.earnings_seen:
            return self.earnings_seen[ticker]
        try:
            edt = self.earnings_provider(ticker)
        except Exception:
            from config.logging_config import get_logger

            get_logger(__name__).warning(
                "earnings gate: provider failed for %s — failing open (no block).",
                ticker,
                exc_info=True,
            )
            edt = None
            self.earnings_rotos.add(ticker)
        self.earnings_seen[ticker] = edt
        return edt

    def history_for(self, ticker: str) -> pd.DataFrame | None:
        # Tarea 103: fallar abierto está bien —es la política— pero **en silencio no**.
        # El `except` de acá no logueaba nada, así que un scan que no podía medir la
        # liquidez quedaba indistinguible de uno donde todas las órdenes entraban bajo
        # el techo. El Gate 6 ya hacía lo correcto: falla abierto **y lo dice**. Éste
        # ahora también.
        if ticker not in self.history_seen:
            try:
                self.history_seen[ticker] = self.history_provider(ticker)
            except Exception:
                from config.logging_config import get_logger

                get_logger(__name__).warning(
                    "adv gate: history provider failed for %s — failing open (no cap).",
                    ticker,
                    exc_info=True,
                )
                self.history_seen[ticker] = None
        return self.history_seen[ticker]


@_un_aviso_de_barra_provisional_por_scan
def run_scan(
    account_id: int,
    *,
    prices_provider: PricesProvider | None = None,
    history_provider: HistoryProvider | None = None,
    earnings_provider: EarningsProvider | None = None,
    catalyst_signal_provider: CatalystSignalProvider | None = None,
    slack_notifier: SlackNotifier | None = None,
) -> ScanResult | None:
    """Scan the market once, execute trades (or queue them), snapshot equity.

    Orquestador (tarea 461): las fases van en el orden de siempre y dentro de la misma
    transacción. Los gates del loop viven en ``paper_trading/gates.py``.
    """
    prices_provider = prices_provider or _default_prices_provider
    # Recordar si el history_provider fue inyectado (tests): en ese caso el
    # warm-up batch de abajo NO debe tocar la red.
    history_was_injected = history_provider is not None
    history_provider = history_provider or _default_history_provider
    earnings_provider = earnings_provider or _default_earnings_provider

    t_scan_start = perf_counter()  # OPS1(c): timing por fase

    with session_scope() as session:
        scan = _scan_abrir(session, account_id, history_was_injected)
        if scan is None:
            return None
        _scan_precios(scan, prices_provider)
        _scan_decidir(scan, history_provider)
        _scan_procesar(scan, history_provider, earnings_provider, catalyst_signal_provider)
        _scan_cerrar(scan)
        # session_scope commits automatically on successful exit

    _scan_despues_del_commit(scan, history_provider, slack_notifier, t_scan_start)
    return scan.result


def _scan_abrir(session, account_id: int, history_was_injected: bool) -> _Scan | None:
    """La cuenta, el universo, el warm-up, los dividendos y los splits. ``None`` si la cuenta no corre."""
    # `.first()` devuelve Optional y la linea de abajo ya lo contempla: la
    # anotacion estricta era una promesa que el codigo no hacia.
    acct: PaperAccount | None = session.query(PaperAccount).filter(PaperAccount.id == account_id).first()
    if acct is None or not acct.is_active:
        return None
    account_name = acct.name
    watchlist = [
        w.ticker
        for w in (session.query(PaperWatchlistItem).filter(PaperWatchlistItem.account_id == account_id).all())
    ]
    positions: list[PaperPosition] = (
        session.query(PaperPosition)
        .filter(PaperPosition.account_id == account_id)
        .filter(PaperPosition.shares > 0)
        .all()
    )
    scan = _Scan(
        session=session,
        acct=acct,
        account_id=account_id,
        account_name=account_name,
        # Per-account Slack opt-out (T12). NULL (legacy) → True (notify).
        account_slack_notify=bool(acct.slack_notify) if acct.slack_notify is not None else True,
        watchlist=watchlist,
        positions=positions,
        tickers=sorted(set(watchlist) | {p.ticker for p in positions}),
    )

    # Warm-up de la cache OHLCV (+ fallback per-ticker de SPY, tarea 22) en
    # una sola descarga batch antes de las llamadas per-ticker. Best-effort:
    # si falla, el provider per-ticker sigue andando. Solo con el provider por
    # defecto — si se inyectó uno (tests), no tocar la red.
    if scan.tickers and not history_was_injected:
        _warm_up_history_cache(scan.tickers)
        # Tarea 350: también los vendidos hace poco. Yahoo publica el ex-date días tarde, y
        # un ticker vendido entre el ex-date y la publicación dejaba de refrescarse.
        vendidos_hace_poco = {
            o.ticker
            for o in session.query(PaperOrder.ticker)
            .filter(PaperOrder.account_id == account_id)
            .filter(PaperOrder.side == "SELL")
            .filter(PaperOrder.status == "filled")
            .filter(PaperOrder.filled_at >= utcnow_naive() - timedelta(days=DIAS_ATRASO_CALENDARIO))
            .all()
        }
        _warm_up_dividend_calendar(sorted({p.ticker for p in positions} | vendidos_hace_poco))
        _warm_up_split_events(sorted({p.ticker for p in positions}))

    # ── Dividendos al ex-date (tarea 222) ───────────────────────────────
    # Va ANTES de la estrategia porque el efectivo tiene que participar del sizing
    # de ESTE scan: con `equal_weight` el target es `available / len(picks)` y
    # `available` sale de `account.cash`. Acreditar después sería acreditar a una
    # cuenta que ya decidió, que es medio camino y el peor de los dos.
    #
    # Va antes del fetch de precios y no le toma el lock (tarea 482): con la sesión
    # `autoflush=False`, el crédito y el ajuste de splits quedan pendientes, sin SQL,
    # hasta el primer flush del loop. Un `flush()` acá lo rompería, y lo fija
    # `tests/test_precios_despues_del_dividendo_t482.py` contra el lock real.
    #
    # El límite izquierdo es un PISO FIJO, no el último scan (tarea 350). Con
    # `(último scan, hoy]` el motor no acreditó NINGÚN dividendo desde la 222: Yahoo
    # publica el ex-date días tarde y para entonces la ventana ya lo había pasado. Lo
    # que evita el doble crédito es el ledger; el piso conserva el «sólo hacia
    # adelante» de la 222 (nada anterior a su puesta en marcha se cobra).
    dividend_credits = acreditar_dividendos(
        session,
        acct,
        PISO_DIVIDENDOS,
        _dia_iso(utcnow_naive()) or "",
    )
    # Los mensajes entran a `scan_warnings`: el crédito tiene que pasar ANTES de la
    # estrategia. Un crédito no es un problema, pero se reporta por el mismo canal
    # que todo lo que el scan quiere que se vea.
    dividend_msgs = [
        f"{c['ticker']}: dividendo del {c['ex_date']} acreditado — "
        f"{c['shares']:.0f} acciones × ${c['cash'] / c['shares']:.4f} = ${c['cash']:,.2f}"
        for c in dividend_credits
    ]

    # ── Splits de las posiciones abiertas (tarea 262) ───────────────────
    # Antes de la equity, de los stops ATR y del máximo: un split sin ajustar se lee
    # como una caída de (1−1/N) y el trailing vende. Sin red: los eventos salen del
    # memo que el warm-up de arriba llenó. Un ajuste que la historia de órdenes no
    # reproduce NO se aplica y se avisa (ver `paper_trading/splits.py`).
    split_adjustments, split_alerts, factores_raros = aplicar_splits(
        session, acct, positions, _split_events_for([p.ticker for p in positions])
    )
    split_msgs = [
        f"{a['ticker']}: split {a['ratio']:g}:1 del {a['ex_date']} aplicado — "
        f"{a['shares_before']:g} → {a['shares_after']:g} acciones, costo ${a['avg_cost_after']:,.2f}"
        for a in split_adjustments
    ] + split_alerts
    if split_msgs:
        from config.logging_config import get_logger

        for m in split_msgs:
            get_logger(__name__).warning("Scan %s (cuenta %d): %s", account_name, account_id, m)
    # Tarea 297: un factor que no es un split (un spin-off, o un dato podrido como el
    # 2,793 de AVB) en el ex-date de una posición abierta. No se ajusta —un factor solo no
    # separa un spin-off real de un dato podrido ni dice si hubo un split el mismo día;
    # ver `splits.py` y la 298—, pero se avisa: el scan lo reporta mientras dure la
    # ventana, y el log y Slack una sola vez por evento.
    factores_msgs = [_texto_factor_sin_tratar(f) for f in factores_raros]
    for f, m in zip(factores_raros, factores_msgs, strict=True):
        if (account_id, f.ticker, f.ex_date) not in _factores_announced:
            from config.logging_config import get_logger

            get_logger(__name__).warning("Scan %s (cuenta %d): %s", account_name, account_id, m)
    split_msgs += factores_msgs
    scan.factores_raros = list(factores_raros)
    scan.factores_msgs = factores_msgs
    scan.scan_warnings = list(dividend_msgs) + split_msgs  # tareas 222 y 262: se reportan
    return scan


def _scan_precios(scan: _Scan, prices_provider: PricesProvider) -> None:
    """Los precios, las disputas de la segunda opinión, la cobertura y la equity de antes."""
    tickers, positions = scan.tickers, scan.positions
    scan.prices = prices = prices_provider(tickers) if tickers else {}
    # Tarea 201: qué tickers llegaron con el precio de la segunda opinión, y cuáles
    # quedaron sin precio porque la fuente independiente no avaló a nadie.
    scan.disputes = _scan_price_disputes(tickers, prices)

    scan.t_after_fetch = perf_counter()  # OPS1(c): fin de fetch (warm-up + precios)

    # ── Telemetría de cobertura de precios (B3) ──────────────────────────
    # Si Yahoo throttlea, varios tickers vuelven sin precio: las decisiones
    # corren sobre un universo reducido (ATR exits y la strategy ya saltean
    # los tickers sin precio, no operan a ciegas). Lo hacemos VISIBLE en vez
    # de silencioso, y avisamos fuerte si una POSICIÓN abierta quedó sin
    # precio — ahí un stop que debería evaluarse no pudo correr este scan.
    scan.missing_tickers = missing_tickers = [t for t in tickers if t not in prices]
    held_without_price = sorted(p.ticker for p in positions if p.ticker not in prices)
    # T64 — drift de escala por DEBAJO de la banda: acá, después del warm-up,
    # porque es el cache más fresco que va a haber este scan.
    scan.scan_warnings.extend(_declare_scale_drift(tickers))
    if missing_tickers:
        from config.logging_config import get_logger

        msg = f"{len(missing_tickers)}/{len(tickers)} tickers sin precio este scan"
        if held_without_price:
            msg += f" — posiciones SIN evaluar (stops no corridos): {', '.join(held_without_price)}"
        get_logger(__name__).warning("Scan %s (cuenta %d): %s", scan.account_name, scan.account_id, msg)
        scan.scan_warnings.append(msg)

    # Equity before any trades. Para los tickers sin precio se mark-to-avg_cost
    # (snapshot de equity tolerante); las DECISIONES de trade no usan ese
    # fallback (ver guards en _compute_atr_forced_exits y la strategy).
    scan.equity_before = scan.acct.cash + sum(p.shares * prices.get(p.ticker, p.avg_cost) for p in positions)


def _scan_decidir(scan: _Scan, history_provider: HistoryProvider) -> None:
    """Las salidas ATR forzadas, la estrategia, y el ``ScanResult`` del scan."""
    acct, positions, prices = scan.acct, scan.positions, scan.prices
    # ── ATR-stop gate (T01) ──────────────────────────────────────────
    # Runs BEFORE the strategy so a stopped-out position can free up
    # its slot in the same scan. The returned trades use reason starting
    # with ``atr_`` so downstream gates can recognize them as forced
    # exits and bypass min-holding.
    atr_exits: list[TargetTrade] = _compute_atr_forced_exits(positions, prices, history_provider)
    scan.atr_exit_tickers = atr_exit_tickers = {t.ticker for t in atr_exits}

    # Advance HWM *after* reading it for the trailing check, so the
    # trailing stop uses the pre-update high. New positions get their
    # HWM seeded here.
    _update_high_water_marks(positions, prices)

    # Run the strategy (reads detached attributes, so safe)
    strategy_fn = get_strategy_fn(acct.strategy)
    # Tarea 256 — la estrategia anota sus candidatos a compra en este colector.
    with scan_candidates.collecting() as candidatos:
        strategy_trades: list[TargetTrade] = strategy_fn(
            acct, scan.watchlist, positions, prices, history_provider
        )
    scan.candidatos = candidatos

    # Dedup: if ATR forces a SELL for a ticker, drop any strategy-emitted
    # SELL for the same ticker — the ATR trigger wins (more specific +
    # has signal_score=1.0 for downstream consumers).
    strategy_trades = [t for t in strategy_trades if not (t.side == "SELL" and t.ticker in atr_exit_tickers)]
    scan.trades = atr_exits + strategy_trades

    scan.t_after_analyze = perf_counter()  # OPS1(c): fin de analyze (ATR exits + strategy)

    # LOG-HYGIENE (tarea 25a): los entrenamientos XGBoost de la fase analyze
    # se resumen en una línea. Best-effort — la telemetría de log nunca puede
    # tumbar un scan.
    try:
        from analysis.ml_signals import drain_training_summary

        ml_training = drain_training_summary()
    except Exception:
        ml_training = None

    # T67: mismo patrón, y también best-effort.
    try:
        from analysis.garch_signals import drain_no_fit_summary

        garch_no_fit = drain_no_fit_summary()
    except Exception:
        garch_no_fit = None

    scan.result = ScanResult(
        account_id=scan.account_id,
        scan_at=utcnow_naive(),
        mode=acct.mode,
        strategy=acct.strategy,
        prices=prices,
        generated=len(scan.trades),
        prices_requested=len(scan.tickers),
        prices_missing=len(scan.missing_tickers),
        equity_before=float(scan.equity_before),
        warnings=list(scan.scan_warnings),
        ml_training=ml_training,
        garch_no_fit=garch_no_fit,
        price_disputes=list(scan.disputes.values()),
        factores_sin_tratar=[
            {"ticker": f.ticker, "ex_date": f.ex_date, "ratio": f.ratio, "texto": m}
            for f, m in zip(scan.factores_raros, scan.factores_msgs, strict=True)
        ],
    )


def _scan_procesar(
    scan: _Scan,
    history_provider: HistoryProvider,
    earnings_provider: EarningsProvider,
    catalyst_signal_provider: CatalystSignalProvider | None,
) -> None:
    """Los gates y el fill de cada trade, SELLs primero."""
    trades, result = scan.trades, scan.result
    # Process trades in a deterministic order: SELLs first (free up cash), then BUYs.
    trades.sort(key=lambda t: 0 if t.side == "SELL" else 1)

    # ── Lite-pro guardrails ──────────────────────────────────────────────
    # Los umbrales configurables (con defaults seguros) se leen una vez por scan.
    cfg = gate_config(settings.get)
    memos = _MemosDelScan(history_provider, earnings_provider)

    scan.market_blocked = cfg.enforce_hours and not _is_market_open_safe()
    if scan.market_blocked and trades:
        result.warnings.append(market_closed_warning(len(trades)))

    # ── Prefetch de red ANTES de abrir la ventana de escritura ───────────
    # Desde el primer flush (el del primer fill u orden encolada: la sesión es
    # `autoflush=False`, así que ni los updates del máximo ni el crédito de
    # dividendos y los splits de `_scan_abrir` emiten SQL antes —tarea 482—)
    # esta transacción retiene el write lock de SQLite hasta el commit. Cualquier llamada de red dentro del loop de
    # gates (earnings del Gate 6, history del Gate 3b / nota R:R) estira
    # esa ventana a decenas de segundos, y peor: la escritura de
    # earnings_cache abre su PROPIA conexión y choca contra nuestro propio
    # lock → 30s de busy_timeout + "database is locked" (incidente
    # 2026-07-13: process=99s; harvest, price_cache y earnings_cache
    # muertos a los 30s). Memoizar acá — con la sesión todavía sin flushes
    # pendientes de escritura emitidos — deja el loop de abajo 100% sobre
    # datos locales; los gates leen estos mismos dicts vía los helpers.
    # Fail-open igual que los gates; costo extra: a lo sumo un lookup por
    # ticker que un gate previo hubiese salteado (cacheado con TTL, inocuo).
    if not scan.market_blocked:
        for _t in trades:
            if _t.side == "BUY":
                memos.history_for(_t.ticker)  # Gate 3b (ADV cap) + nota R:R
            if (
                cfg.earnings_blackout_days > 0
                and not _is_atr_forced_exit(_t.reason)
                and (_t.side == "BUY" or cfg.earnings_block_sells)
            ):
                memos.earnings_date_for(_t.ticker)

    existing_pending = _pendientes_existentes(scan)
    _cancelar_avisos_de_riesgo_sin_gatillo(scan, existing_pending)

    # Index positions by ticker for the min-holding check.
    pos_by_ticker: dict[str, PaperPosition] = {p.ticker: p for p in scan.positions}
    recent_sell_tickers = _ventas_recientes(scan, cfg.anti_flap_min)

    for trade in trades:
        if "monthly" in (trade.reason or ""):
            scan.any_monthly = True

        # Gate 1 — market hours. Hardest no-op.
        if scan.market_blocked:
            result.skipped += 1
            continue

        # Las salidas de riesgo (ATR, vol_trim) se saltean los gates de SELL: una posición
        # recién abierta que se derrumba (stop) o que sobra en un libro muy volátil (T09) se
        # tiene que poder cortar. ATR empieza con ``atr_``; los trims con ``vol_trim``.
        risk_exit = _is_atr_forced_exit(trade.reason) or is_vol_trim_reason(trade.reason)
        if _frena_antes_del_fill(
            scan, trade, cfg, memos, catalyst_signal_provider, pos_by_ticker, recent_sell_tickers, risk_exit
        ):
            continue

        # R:R ex-ante (V2): para cada BUY, estampar los niveles stop/TP + R:R
        # que el engine define, en notes (persistente) y visible en la UI de
        # Paper. Display-only, fail-open, no toca la decisión (regla 3).
        buy_note = None
        if trade.side == "BUY":
            _px = scan.prices.get(trade.ticker)
            if _px is not None and np.isfinite(_px) and _px > 0:
                buy_note = _buy_risk_note(trade.ticker, float(_px), memos.history_for)

        _enrutar_trade(scan, trade, risk_exit, buy_note, existing_pending)


def _pendientes_existentes(scan: _Scan) -> set[tuple[str, str]]:
    """Los (ticker, lado) que ya tienen una orden pendiente, para no duplicar la intención.

    En modo manual, y —desde la tarea 201— en toda cuenta donde la segunda opinión encoló
    una venta.
    """
    if not (scan.acct.mode == "manual" or scan.disputes):
        return set()
    return {
        (o.ticker, o.side)
        for o in (
            scan.session.query(PaperOrder)
            .filter(PaperOrder.account_id == scan.acct.id)
            .filter(PaperOrder.status == "pending")
            .all()
        )
    }


def _cancelar_avisos_de_riesgo_sin_gatillo(scan: _Scan, existing_pending: set[tuple[str, str]]) -> None:
    """Cancela los avisos de salida ATR cuyo gatillo ya no aplica.

    Las salidas de riesgo no expiran por tiempo (reconcile las preserva), pero si el precio
    se RECUPERA y el ATR ya no dispara para una posición que sigue abierta, el aviso de venta
    perdió su razón → se cancela para no vender en plena recuperación. Si vuelve a caer, el
    próximo scan lo re-detecta y re-avisa. No se tocan avisos de tickers cuya posición ya no
    existe (pudo ejecutarse a mano y falta reconciliar).
    """
    open_tickers = {p.ticker for p in scan.positions}
    for o in (
        scan.session.query(PaperOrder)
        .filter(PaperOrder.account_id == scan.acct.id)
        .filter(PaperOrder.status == "pending")
        .filter(PaperOrder.side == "SELL")
        .all()
    ):
        if not _is_atr_forced_exit(o.reason):
            continue
        if o.ticker in scan.atr_exit_tickers:
            continue  # sigue gatillado → se mantiene el aviso
        if o.ticker not in open_tickers:
            continue  # posición ya no existe → no tocar
        o.status = "expired"
        o.decided_at = utcnow_naive()
        o.notes = (
            (o.notes or "") + "\n[scan] salida de riesgo cancelada: el precio se recuperó, "
            "el gatillo ya no aplica."
        ).strip()
        existing_pending.discard((o.ticker, o.side))
        scan.result.warnings.append(
            f"{o.ticker} SELL (salida de riesgo) cancelada: el precio se recuperó y el gatillo ya no aplica."
        )


def _ventas_recientes(scan: _Scan, anti_flap_min: int) -> set[str]:
    """Tickers con un SELL lleno en los últimos ``anti_flap_min`` minutos (Gate 3)."""
    if anti_flap_min <= 0:
        return set()
    cutoff = scan.result.scan_at - timedelta(minutes=anti_flap_min)
    rows = (
        scan.session.query(PaperOrder.ticker)
        .filter(PaperOrder.account_id == scan.acct.id)
        .filter(PaperOrder.side == "SELL")
        .filter(PaperOrder.status == "filled")
        .filter(PaperOrder.filled_at >= cutoff)
        .all()
    )
    return {r[0] for r in rows}


def _saltear(result: ScanResult, aviso: str) -> bool:
    result.skipped += 1
    result.warnings.append(aviso)
    return True


def _frena_antes_del_fill(
    scan: _Scan,
    trade: TargetTrade,
    cfg: GateConfig,
    memos: _MemosDelScan,
    catalyst_signal_provider: CatalystSignalProvider | None,
    pos_by_ticker: dict[str, PaperPosition],
    recent_sell_tickers: set[str],
    risk_exit: bool,
) -> bool:
    """Los Gates 2 a 6, en orden. ``True`` si alguno frena el trade (y ya contó el salteo).

    Cada gate está en ``paper_trading/gates.py``; acá queda el orden, y los datos que hay que
    pedirle a la DB sólo cuando el gate aplica (el último ciclo del Gate 5, los ciclos del 5b).
    """
    result = scan.result
    p = pos_by_ticker.get(trade.ticker)
    opened_at = p.opened_at if p is not None else None

    # Gate 2 — min holding period (block premature SELLs).
    aviso = min_holding_block(
        trade.ticker,
        trade.side,
        risk_exit=risk_exit,
        opened_at=opened_at,
        scan_at=result.scan_at,
        min_holding_min=cfg.min_holding_min,
    )
    if aviso is not None:
        return _saltear(result, aviso)

    # Gate 2b — T6.4 score-hysteresis: SELLs de señal (con score) en la
    # zona de convicción media/alta de venta esperan una edad mínima en
    # días hábiles (validado en T6.1: el modelo predice a 5d y los exits
    # a 1-3d cortan el rally). Score < bypass ejecuta directo.
    if trade.side == "SELL" and not risk_exit:
        block_msg = signal_sell_min_age_block(
            reason=trade.reason,
            signal_score=trade.signal_score,
            opened_at=opened_at,
            scan_at=result.scan_at,
            min_age_bdays=cfg.signal_sell_min_age,
            bypass_score=cfg.signal_sell_bypass,
        )
        if block_msg is not None:
            return _saltear(result, f"{trade.ticker} {block_msg}")

    # Gate 2c — T-CAT-4 exit-veto. Simétrico del earnings-blackout de
    # BUYs (Gate 6): pospone un SELL de señal en zona gris de score
    # (mismo universo que T6.4) cuando hay un catalyst positivo inminente
    # (earnings próximo). DEFAULT OFF + requiere provider inyectado; los
    # risk-exits (atr_*/vol_trim) nunca se vetan. No toca BUYs.
    if (
        trade.side == "SELL"
        and not risk_exit
        and cfg.catalyst_veto_enabled
        and catalyst_signal_provider is not None
    ):
        veto_msg = _veto_por_catalyst(trade, result.scan_at, cfg, catalyst_signal_provider)
        if veto_msg is not None:
            return _saltear(result, f"{trade.ticker} {veto_msg}")

    # Gate 3 — anti-flap (block BUYs right after a SELL of the same ticker).
    aviso = anti_flap_block(
        trade.ticker, trade.side, recent_sell_tickers=recent_sell_tickers, anti_flap_min=cfg.anti_flap_min
    )
    if aviso is not None:
        return _saltear(result, aviso)

    # Gate 3b — ADV liquidity cap (T10). Recorta (no frena) una BUY que pasa
    # cap_pct del ADV$ reciente, y sigue al Gate 4: un recorte que queda bajo el
    # piso de polvo se frena ahí. Fail-open, y dicho, si la liquidez no se mide.
    if trade.side == "BUY" and cfg.adv_cap_pct > 0 and trade.target_dollars:
        adv = recent_adv_dollars(memos.history_for(trade.ticker), cfg.adv_lookback_days)
        nuevo, aviso = adv_cap_gate(
            trade.ticker,
            float(trade.target_dollars),
            adv,
            cap_pct=cfg.adv_cap_pct,
            lookback_days=cfg.adv_lookback_days,
        )
        if aviso is not None:
            result.warnings.append(aviso)
        if nuevo is not None:
            trade.target_dollars = nuevo

    # Gate 4 — minimum trade size (skip dust BUYs whose round-trip cost
    # would dominate any expected edge).
    aviso = min_trade_block(trade.ticker, trade.side, trade.target_dollars, min_trade_usd=cfg.min_trade_usd)
    if aviso is not None:
        return _saltear(result, aviso)

    # Gate 5 — anti-whipsaw (block re-BUY if last closed cycle was a loss
    # within the lookback window). Tightens Gate 3, which is time-only.
    if trade.side == "BUY" and cfg.whipsaw_days > 0:
        pnl_pct = _last_closed_cycle_pnl_pct(scan.session, scan.acct.id, trade.ticker, cfg.whipsaw_days)
        aviso = whipsaw_block(
            trade.ticker, pnl_pct, whipsaw_days=cfg.whipsaw_days, min_loss=cfg.whipsaw_min_loss
        )
        if aviso is not None:
            return _saltear(result, aviso)

    # Gate 5b — anti-churn v2 (T6.5). Block re-BUY by *frequency*,
    # regardless of P/L: >= N closed cycles within the lookback window
    # means we keep flip-flopping on the ticker and the cooldown kicks
    # in. Gate 5 only blocks after losers — KO churned 3 cycles in 7
    # days starting with a winner and sailed through.
    if trade.side == "BUY" and cfg.churn_max_cycles > 0 and cfg.churn_lookback_days > 0:
        n_cycles = _closed_cycles_count(scan.session, scan.acct.id, trade.ticker, cfg.churn_lookback_days)
        aviso = churn_block(
            trade.ticker, n_cycles, max_cycles=cfg.churn_max_cycles, lookback_days=cfg.churn_lookback_days
        )
        if aviso is not None:
            return _saltear(result, aviso)

    # Gate 6 — earnings blackout. Block BUY (and SELL only when
    # earnings_blackout_block_sells=True, legacy behavior) when the
    # ticker has scheduled earnings within ±earnings_blackout_days.
    # Rationale for the T08 default flip: a strategy-signaled SELL
    # arriving right before earnings is precisely the case where you
    # want to exit, not stay trapped. BUYs are still blocked (pre-earnings
    # BUY is the classic mousetrap). ATR-forced SELLs (T01) bypass this
    # gate regardless — a real stop must always be able to fire.
    # Fail-open, **pero dejando rastro** (tarea 215): `sin_dato` y
    # `sin_dato_por_error` no son lo mismo, y `evaluado` es el caso que no dejaba huella.
    if (
        cfg.earnings_blackout_days > 0
        and not _is_atr_forced_exit(trade.reason)
        and (trade.side == "BUY" or cfg.earnings_block_sells)
    ):
        edt = memos.earnings_date_for(trade.ticker)
        clave, aviso = earnings_gate_outcome(
            trade.ticker,
            trade.side,
            edt,
            provider_failed=trade.ticker in memos.earnings_rotos,
            scan_at=result.scan_at,
            blackout_days=cfg.earnings_blackout_days,
        )
        result.earnings_gate[clave] = result.earnings_gate.get(clave, 0) + 1
        if aviso is not None:
            return _saltear(result, aviso)
    return False


def _veto_por_catalyst(
    trade: TargetTrade, scan_at: datetime, cfg: GateConfig, catalyst_signal_provider: CatalystSignalProvider
) -> str | None:
    """Gate 2c: pide la señal del catalyst (fail-open si el provider revienta) y aplica el veto."""
    try:
        signal = catalyst_signal_provider(trade.ticker, scan_at)
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).warning(
            "exit-veto: signal provider failed for %s — failing open.",
            trade.ticker,
            exc_info=True,
        )
        signal = None
    return exit_veto_block(
        reason=trade.reason,
        signal_score=trade.signal_score,
        ticker=trade.ticker,
        scan_at=scan_at,
        signal=signal,
        enabled=cfg.catalyst_veto_enabled,
        gray_low=cfg.signal_sell_bypass,
        gray_high=cfg.catalyst_veto_gray_high,
        veto_min_score=cfg.catalyst_veto_min_score,
    )


def _aviso_de_pendiente(
    scan: _Scan, order: PaperOrder, trade: TargetTrade, reason: str | None
) -> OrderNotice:
    """T12: la foto de una orden pendiente para el resumen de Slack, sin la sesión."""
    return OrderNotice(
        account_name=scan.account_name,
        ticker=order.ticker,
        side=order.side,
        status="pending",
        shares=order.target_shares,
        price=scan.prices.get(trade.ticker),
        dollars=order.target_dollars,
        reason=reason,
        signal_score=order.signal_score,
    )


def _enrutar_trade(
    scan: _Scan,
    trade: TargetTrade,
    risk_exit: bool,
    buy_note: str | None,
    existing_pending: set[tuple[str, str]],
) -> None:
    """Un trade que pasó los gates: a aprobación (disputa o modo manual) o al fill."""
    result, session, acct, prices = scan.result, scan.session, scan.acct, scan.prices
    # Tarea 201 — el precio de este ticker lo puso la segunda opinión (el de Yahoo
    # era el corrupto). Decisión de Chapa: los stops salen solos sobre ese precio;
    # una venta por SEÑAL pide aprobación, en cualquier modo de cuenta; y una compra
    # no se hace, porque entrar es opcional y el histórico del ticker está en duda.
    disputa = scan.disputes.get(trade.ticker)
    if disputa is not None and disputa["kind"] == DISPUTE_SUBSTITUTED:
        if trade.side == "BUY":
            _saltear(
                result,
                f"{trade.ticker} BUY bloqueado: el precio del scan es el de la segunda "
                "opinión (el de Yahoo vino corrupto) — no se entra sobre un histórico en duda.",
            )
            return
        if not risk_exit:
            scan.dispute_sells_seen.add(trade.ticker)
            if (trade.ticker, "SELL") in existing_pending:
                result.skipped += 1
                return
            order = _create_pending_order(
                session,
                acct,
                trade,
                current_price=prices.get(trade.ticker),
                notes=_dispute_note(disputa),
            )
            existing_pending.add((trade.ticker, "SELL"))
            result.queued += 1
            result.pending_orders.append(order.id)
            result.new_orders.append(
                _aviso_de_pendiente(scan, order, trade, f"{order.reason} · {DISPUTE_NOTE_TAG} aprobar a mano")
            )
            return

    # Modo manual: las sugerencias de señal se encolan como orden
    # pendiente (requieren aprobación). EXCEPCIÓN — las salidas de
    # riesgo (atr_stop/trail/tp, vol_trim) se ejecutan al toque igual
    # que en auto: un stop que queda pending puede expirar sin aprobar
    # (reconcile_account → expired) mientras la posición sigue cayendo,
    # y un stop que expira por inacción no es gestión de riesgo (N3/A2).
    # Los risk-exits caen al path de fill de abajo, reusando el
    # fill_price_override modelado (gap/touch) idéntico al camino auto.
    if acct.mode == "manual" and not risk_exit:
        key = (trade.ticker, trade.side)
        if key in existing_pending:
            _saltear(
                result,
                f"{trade.ticker} {trade.side}: ya existe una orden pendiente, no se encoló una duplicada.",
            )
            return
        order = _create_pending_order(
            session,
            acct,
            trade,
            current_price=prices.get(trade.ticker),
            notes=buy_note,
        )
        existing_pending.add(key)
        result.queued += 1
        result.pending_orders.append(order.id)
        result.new_orders.append(_aviso_de_pendiente(scan, order, trade, order.reason))
        return

    _fillar(scan, trade, buy_note)


def _fillar(scan: _Scan, trade: TargetTrade, buy_note: str | None) -> None:
    """Fill now — camino auto, y también risk-exits de cuentas manuales.

    Valida el precio de mercado antes de operar; el fill usa el override modelado si está.
    """
    result = scan.result
    px = scan.prices.get(trade.ticker)
    if px is None or not np.isfinite(px) or px <= 0:
        _saltear(result, f"{trade.ticker}: sin precio, trade omitido.")
        return
    # Salidas forzadas por nivel (ATR) con fill modelado: el precio base
    # del fill es el modelado (gap/touch), no el último precio del scan.
    # El slippage se aplica encima igual. Se valida igual que haya precio
    # de mercado para el ticker (px) antes de operar.
    fill_px = px
    if (
        trade.fill_price_override is not None
        and np.isfinite(trade.fill_price_override)
        and trade.fill_price_override > 0
    ):
        fill_px = float(trade.fill_price_override)
    # Guard de sanity (E5): no fillar sobre un precio de escala corrupta
    # (~10× tipo KLAC) aunque haya esquivado el guard del fetch. Preferimos
    # NO operar a operar sobre basura (el notional inflado contamina peso,
    # DD, ADV y la muestra de exits).
    if _price_out_of_band(trade.ticker, fill_px, trade.side):
        _saltear(
            result,
            f"{trade.ticker}: precio {fill_px:.2f} fuera de banda vs histórico "
            "— fill rechazado por sanity (posible cotización corrupta).",
        )
        return
    filled = _fill_trade(scan.session, scan.acct, trade, price=fill_px, notes=buy_note)
    if filled is None:
        _saltear(result, f"{trade.ticker}: fill rechazado (cash o shares insuficientes).")
        return
    result.filled += 1
    result.filled_orders.append(filled.id)
    # T12: capture a session-detached snapshot for the Slack summary.
    result.new_orders.append(
        OrderNotice(
            account_name=scan.account_name,
            ticker=filled.ticker,
            side=filled.side,
            status="filled",
            shares=filled.fill_shares,
            price=filled.fill_price,
            dollars=filled.fill_value,
            reason=filled.reason,
            signal_score=filled.signal_score,
        )
    )


def _scan_cerrar(scan: _Scan) -> None:
    """Las ventas por segunda opinión que ya no aplican, la marca de la cuenta y la equity de después."""
    session, acct, result = scan.session, scan.acct, scan.result
    # Tarea 201 — una venta pendiente por la segunda opinión se REEVALÚA en cada scan
    # (decisión de Chapa): si este scan no volvió a proponerla sobre un precio
    # sustituido —el precio de Yahoo volvió a ser coherente, la señal ya no vende, o
    # la posición se cerró (p. ej. por un stop)—, se cancela y decide la lógica normal.
    # Con el mercado cerrado no se evaluó nada, así que no se cancela nada.
    if not scan.market_blocked:
        for o in (
            session.query(PaperOrder)
            .filter(PaperOrder.account_id == acct.id)
            .filter(PaperOrder.status == "pending")
            .filter(PaperOrder.side == "SELL")
            .all()
        ):
            if not _is_dispute_order(o) or o.id in result.pending_orders:
                continue
            if o.ticker in scan.dispute_sells_seen:
                continue
            o.status = "expired"
            o.decided_at = utcnow_naive()
            o.notes = (
                (o.notes or "") + "\n[scan] cancelada: este scan ya no la propuso sobre un precio "
                "sustituido (el precio volvió a ser coherente, la señal cambió o la posición se cerró)."
            ).strip()
            result.warnings.append(
                f"{o.ticker} SELL pendiente por segunda opinión cancelada: ya no aplica este scan."
            )

    # Stamp account + monthly rebalance flag
    acct.last_scan_at = result.scan_at
    if scan.any_monthly and acct.mode == "auto":
        acct.last_monthly_rebalance = result.scan_at

    # Recompute equity after fills
    scan.positions_after = (
        session.query(PaperPosition)
        .filter(PaperPosition.account_id == scan.account_id)
        .filter(PaperPosition.shares > 0)
        .all()
    )
    equity_after = acct.cash + sum(
        p.shares * scan.prices.get(p.ticker, p.avg_cost) for p in scan.positions_after
    )
    result.equity_after = float(equity_after)


def _scan_despues_del_commit(
    scan: _Scan, history_provider: HistoryProvider, slack_notifier: SlackNotifier | None, t_scan_start: float
) -> None:
    """La foto de equity, Slack, los candidatos, el cuadre y el timing: fuera de la transacción."""
    result, account_id, account_name = scan.result, scan.account_id, scan.account_name
    # Snapshot outside the transaction — opens its own session. Estimate the
    # post-scan book volatility (T10) for the equity curve; best-effort / NULL
    # when the overlay is off or history is thin.
    portfolio_sigma = _estimate_book_sigma(scan.positions_after, scan.prices, history_provider)
    record_equity_snapshot(account_id, scan.prices, portfolio_sigma=portfolio_sigma)

    # ── Slack notification (T12) ─────────────────────────────────────────────
    # Send one summary message per scan listing the new orders. Runs OUTSIDE the
    # critical path and is fully fail-open: a missing token, a disabled switch,
    # or a notifier that raises must never affect the scan result.
    _maybe_notify_slack(result, account_name, scan.account_slack_notify, slack_notifier)
    _maybe_notify_price_disputes(result, account_name, scan.account_slack_notify, slack_notifier)
    _maybe_notify_factores_sin_tratar(result, account_name, scan.account_slack_notify, slack_notifier)

    # Tarea 256 — qué candidatos a compra vio este scan y cómo terminó cada uno. Después del
    # commit y en sesión propia: el registro nunca puede tumbar un scan.
    try:
        scan_candidates.resolve_engine_outcomes(
            scan.candidatos, result.new_orders, result.warnings, market_blocked=scan.market_blocked
        )
    except Exception:
        from config.logging_config import get_logger as _get_logger

        _get_logger(__name__).exception("scan_candidates: no se pudo resolver el scan")
    scan_candidates.persist(account_id, result.scan_at, scan.candidatos)

    # Tarea 266 — la caja y las posiciones cuadran contra las órdenes. Después del commit, en
    # sesión propia y fail-soft: un cuadre que falla nunca tumba un scan.
    try:
        from paper_trading import cuadre

        result.warnings.extend(cuadre.chequear_y_avisar(account_id, account_name))
    except Exception:
        from config.logging_config import get_logger as _get_logger

        _get_logger(__name__).exception("cuadre: no se pudo correr")

    # OPS1(c) — timing por fase. ``process`` absorbe el loop de gates+fill más el
    # snapshot/slack del final; fetch+analyze+process == scan_seconds exacto.
    t_scan_end = perf_counter()
    result.phase_seconds = {
        "fetch": round(scan.t_after_fetch - t_scan_start, 4),
        "analyze": round(scan.t_after_analyze - scan.t_after_fetch, 4),
        "process": round(t_scan_end - scan.t_after_analyze, 4),
    }
    result.scan_seconds = round(t_scan_end - t_scan_start, 4)
    from config.logging_config import get_logger

    get_logger(__name__).info(result.summary())


def _maybe_notify_slack(
    result: ScanResult,
    account_name: str,
    account_slack_notify: bool,
    slack_notifier: SlackNotifier | None,
) -> None:
    """
    Build and send the per-scan Slack summary, gated by settings. Honors the
    ``slack_notifications_enabled`` master switch (global), the per-account
    ``slack_notify`` opt-out, and the ``slack_notify_on`` filter (pending /
    filled / both). Fail-open: any error is logged and swallowed so the scan
    is never disrupted by a broken Slack integration.
    """
    try:
        if not bool(settings.get("slack_notifications_enabled", False)):
            return
        if not account_slack_notify:
            return
        notify_on = str(settings.get("slack_notify_on", "both"))
        notices = select_notifiable(result.new_orders, notify_on)
        if not notices:
            return
        text = format_scan_summary(
            account_name,
            notices,
            scan_at=result.scan_at,
            equity_after=result.equity_after,
        )
        if not text:
            return
        notifier = slack_notifier or default_notifier
        notifier(text)
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception(
            "Slack notify: failed for account %r (fail-open, scan unaffected).",
            account_name,
        )


# ── Segunda opinión en el scan — tarea 201 ───────────────────────────────────
#
# Decisiones de Chapa (2026-09-13 y, con tres fuentes, 2026-09-28 — tareas 201 y 206), para
# una posición cuyo precio de Yahoo vino fuera de banda con los frames cacheados en disputa.
# Votan TRES precios —Yahoo, Finnhub y Tiingo—; el cierre guardado no vota, porque también
# es de Yahoo y es lo que está en disputa (`data.providers.arbitrate_votes`):
#   · las dos externas coinciden entre sí y no con Yahoo → manda la mayoría, **avalen o no
#     el cierre guardado**: el scan usa ese precio; los stops salen solos; una venta por
#     señal queda pendiente de aprobación, las compras se bloquean, y avisa;
#   · sin mayoría (los tres discrepan) → sin precio ese scan, y avisa con lo de cada fuente;
#   · Yahoo coincide con alguna externa, o no contesta ninguna → como siempre;
#   · contesta una sola externa → la regla de DOS fuentes de la 127/201 (¿a quién respalda:
#     al precio o al cierre guardado?), degradado a propósito y avisado (tarea 241).
# Todo esto existe sólo con `price_second_opinion_enabled`: con el flag apagado el
# registro de veredictos queda vacío y `_scan_price_disputes` devuelve {}.

DISPUTE_SUBSTITUTED = "sustituido"
DISPUTE_NO_PRICE = "sin_precio"
# Marca de las órdenes pendientes que creó este camino, para reevaluarlas en cada scan.
DISPUTE_NOTE_TAG = "[segunda opinión]"

# Qué se avisó ya por Slack, para no repetir el mismo aviso cada 15 minutos mientras
# Yahoo siga corrupto: una vez por (cuenta, ticker, tipo) por día.
_disputes_announced: dict[tuple[int, str, str], str] = {}


def _scan_price_disputes(tickers: list[str], prices: dict[str, float]) -> dict[str, dict]:
    """Tickers del scan cuyo precio decidió la segunda opinión. Fail-open: {} ante error.

    Un veredicto ``reference`` cuenta sólo si el precio que llegó ES el de la fuente
    independiente: si el scan leyó un precio sano de Yahoo del cache, no hay sustitución
    aunque el registro todavía la recuerde. Un ``ninguno`` cuenta sólo si el ticker quedó
    efectivamente sin precio.
    """
    try:
        from data.yahoo_finance import price_dispute
    except Exception:
        return {}
    out: dict[str, dict] = {}
    for t in tickers:
        try:
            d = price_dispute(t)
        except Exception:
            continue
        if d is None:
            continue
        px = prices.get(t)
        indep = d.get("independent")
        if d["verdict"] == "reference" and px is not None and indep is not None and abs(px - indep) < 1e-9:
            out[t] = {**d, "kind": DISPUTE_SUBSTITUTED}
        elif d["verdict"] == "ninguno" and px is None:
            out[t] = {**d, "kind": DISPUTE_NO_PRICE}
    return out


def _dispute_note(d: dict) -> str:
    # Tarea 241: con tres fuentes, «la fuente independiente» ya no es una. Se nombra lo que
    # dijo cada una; sin ese detalle (registros anteriores a la 206), el precio que se usó.
    opiniones = d.get("opiniones") or {}
    if opiniones:
        externas = ", ".join(
            f"{f} {px:.2f}" if px is not None else f"{f} sin respuesta" for f, px in opiniones.items()
        )
        quien = f"las fuentes independientes dicen {externas}"
    else:
        quien = f"la fuente independiente dice {d['independent']:.2f}"
    return (
        f"{DISPUTE_NOTE_TAG} Yahoo dio {d['price']:.2f}, el cierre guardado es {d['reference']:.2f} y "
        f"{quien}: el precio de Yahoo se descartó y la venta espera tu aprobación "
        f"(se usa {d['independent']:.2f}). Al aprobar se vuelve a pedir el precio."
    )


def _is_dispute_order(o: PaperOrder) -> bool:
    return (o.notes or "").startswith(DISPUTE_NOTE_TAG)


def _format_price_disputes(account_name: str, disputes: list[dict]) -> str:
    lineas = [f"⚠️ *{account_name}* — precio en disputa (segunda opinión)"]
    for d in disputes:
        # Tarea 206: lo que dijo cada fuente independiente; sin el detalle (registros
        # anteriores o tests), el precio independiente que se usó.
        opiniones = d.get("opiniones") or {}
        if opiniones:
            indep_txt = " · ".join(
                f"{f} {px:.2f}" if px is not None else f"{f} —" for f, px in opiniones.items()
            )
        else:
            indep = d.get("independent")
            indep_txt = f"independiente {indep:.2f}" if indep is not None else "independiente —"
        base = (
            f"• *{d['ticker']}*: Yahoo {d['price']:.2f} · cierre guardado {d['reference']:.2f} · {indep_txt}"
        )
        if d["kind"] == DISPUTE_SUBSTITUTED:
            lineas.append(f"{base} → se usa el precio independiente; una venta por señal espera aprobación.")
        else:
            lineas.append(f"{base} → nadie avala un precio: la posición NO se evaluó este scan.")
    return "\n".join(lineas)


def _maybe_notify_price_disputes(
    result: ScanResult,
    account_name: str,
    account_slack_notify: bool,
    slack_notifier: SlackNotifier | None,
) -> None:
    """Aviso por Slack de los precios en disputa del scan. Fail-open, como el resumen T12.

    Respeta el master switch y el opt-out por cuenta, pero **no** el filtro
    ``slack_notify_on``: no es un aviso de órdenes sino de un precio que el sistema no
    pudo confirmar, y Chapa pidió enterarse.
    """
    try:
        if not result.price_disputes:
            return
        if not bool(settings.get("slack_notifications_enabled", False)) or not account_slack_notify:
            return
        hoy = f"{result.scan_at:%Y-%m-%d}"
        nuevas = []
        for d in result.price_disputes:
            clave = (result.account_id, d["ticker"], d["kind"])
            if _disputes_announced.get(clave) != hoy:
                nuevas.append(d)
        if not nuevas:
            return
        notifier = slack_notifier or default_notifier
        notifier(_format_price_disputes(account_name, nuevas))
        for d in nuevas:
            _disputes_announced[(result.account_id, d["ticker"], d["kind"])] = hoy
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception(
            "Slack notify (precio en disputa): failed for account %r (fail-open).", account_name
        )


# Tarea 297 — qué factor sin tratar ya se avisó, por (cuenta, ticker, ex-date). Una vez
# por evento y por proceso: el aviso no corrige nada, y repetirlo cada 15 minutos es el
# spam que la T25 vino a apagar. Al reiniciar la app se avisa de nuevo, dentro de la
# ventana de `splits.DIAS_AVISO_FACTOR`.
_factores_announced: set[tuple[int, str, str]] = set()


def _texto_factor_sin_tratar(f) -> str:
    return (
        f"{f.ticker}: Yahoo reporta un factor {f.ratio:g} el {f.ex_date} que no es un split "
        "simple (un spin-off, a veces con un split el mismo día, o un dato podrido) y la posición "
        f"lo atravesó con {f.acciones_al_ex:g} acciones — NO se ajusta: el valor puede figurar "
        "con una pérdida o una ganancia que no existen (y una pérdida puede disparar el stop), y "
        "si hubo un split en el mismo evento la cantidad de acciones no es la real. Con q y r "
        "del comunicado de la empresa, corregir con scripts/ajustar_spinoff.py (con la app cerrada)."
    )


def _maybe_notify_factores_sin_tratar(
    result: ScanResult,
    account_name: str,
    account_slack_notify: bool,
    slack_notifier: SlackNotifier | None,
) -> None:
    """Aviso por Slack de los factores sin tratar del scan (tarea 297). Fail-open.

    Mismo gating que el de precios en disputa: master switch y opt-out por cuenta, no
    ``slack_notify_on``, porque no es un aviso de órdenes. Marca el evento como avisado
    aunque Slack esté apagado: el log ya lo dijo, y lo que se dedupea es el evento.
    """
    try:
        nuevos = [
            f
            for f in result.factores_sin_tratar
            if (result.account_id, f["ticker"], f["ex_date"]) not in _factores_announced
        ]
        if not nuevos:
            return
        for f in nuevos:
            _factores_announced.add((result.account_id, f["ticker"], f["ex_date"]))
        if not bool(settings.get("slack_notifications_enabled", False)) or not account_slack_notify:
            return
        notifier = slack_notifier or default_notifier
        notifier(f"🧩 *FinanzIAs · {account_name}* — " + "\n".join(f["texto"] for f in nuevos))
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception(
            "Slack notify (factor sin tratar): failed for account %r (fail-open).", account_name
        )


# ── Manual-mode approvals ─────────────────────────────────────────────────────


def _approval_gate_block(order: PaperOrder, earnings_provider: EarningsProvider) -> str | None:
    """T7.2 (M4 del code review): re-correr Gates 1 y 6 al momento de aprobar.

    Una orden pendiente puede aprobarse horas o días después de creada, en
    condiciones distintas a las del scan que la generó — "quedó pendiente del
    viernes, se aprueba el lunes dentro del blackout de earnings" es el
    mousetrap exacto que Gate 6 existe para prevenir. Semántica idéntica a
    ``run_scan``:

    - Gate 1 — market hours (``paper_enforce_market_hours``).
    - Gate 6 — earnings blackout (``earnings_blackout_days``): bloquea BUYs;
      SELLs solo si ``earnings_blackout_block_sells=True``; los exits forzados
      por ATR (T01) siempre pasan. Fail-open si el provider falla.

    Los demás gates (anti-flap, min-holding, hysteresis, churn) NO se
    re-chequean: regulan señales automáticas y la aprobación es una decisión
    manual explícita del usuario.

    Returns the human-readable block reason, or ``None`` if the fill may
    proceed.
    """
    # Gate 1 — market hours.
    if bool(settings.get("paper_enforce_market_hours", True)) and not _is_market_open_safe():
        return "mercado cerrado (paper_enforce_market_hours=True)."

    # Gate 6 — earnings blackout.
    blackout_days = max(0, int(settings.get("earnings_blackout_days", 2)))
    if blackout_days > 0 and not _is_atr_forced_exit(order.reason):
        block_sells = bool(settings.get("earnings_blackout_block_sells", False))
        if order.side == "BUY" or block_sells:
            try:
                edt = earnings_provider(order.ticker)
            except Exception:
                from config.logging_config import get_logger

                get_logger(__name__).warning(
                    "approve re-gate: earnings provider failed for %s — failing open.",
                    order.ticker,
                    exc_info=True,
                )
                edt = None
            if edt is not None and _earnings_blackout_hit(edt, utcnow_naive(), blackout_days):
                return f"earnings el {edt:%Y-%m-%d} dentro de ±{blackout_days}d (blackout)."
    return None


def approve_order(
    order_id: int,
    *,
    prices_provider: PricesProvider | None = None,
    earnings_provider: EarningsProvider | None = None,
    override_gates: bool = False,
) -> PaperOrder | None:
    """Fill a pending order at the current market price.

    T7.2: antes del fill se re-aplican Gate 1 (market hours) y Gate 6
    (earnings blackout) — ver :func:`_approval_gate_block`. Una orden
    bloqueada NO se consume: queda ``pending`` con el motivo en ``notes`` y
    se devuelve tal cual, para que el caller muestre la razón y, si el
    usuario insiste, reintente con ``override_gates=True`` (la aprobación
    humana explícita es el override documentado).
    """
    prices_provider = prices_provider or _default_prices_provider
    earnings_provider = earnings_provider or _default_earnings_provider

    with session_scope() as session:
        order: PaperOrder | None = session.query(PaperOrder).filter(PaperOrder.id == order_id).first()
        if order is None or order.status != "pending":
            return None

        acct = session.query(PaperAccount).filter(PaperAccount.id == order.account_id).first()
        if acct is None:
            return None

        # T7.2 — re-gates en la aprobación (Gates 1 y 6).
        if not override_gates:
            block_reason = _approval_gate_block(order, earnings_provider)
            if block_reason is not None:
                order.notes = (
                    (order.notes or "") + f"\n[approve] bloqueada por re-gate: {block_reason}"
                ).strip()
                session.flush()
                session.refresh(order)
                session.expunge(order)
                return order  # status sigue "pending" — no se consume.

        prices = prices_provider([order.ticker])
        px = prices.get(order.ticker)
        if px is None or not np.isfinite(px) or px <= 0:
            order.status = "expired"
            order.notes = (order.notes or "") + "\n[approve] sin precio, expirada."
            order.decided_at = utcnow_naive()
            session.flush()
            session.refresh(order)
            session.expunge(order)
            return order
        # Guard de sanity (E5): un precio de aprobación con escala corrupta (~10×
        # tipo KLAC) no debe fillarse. Tratado como "sin precio" → expira; el
        # usuario re-genera la orden cuando Yahoo devuelva un precio sano.
        if _price_out_of_band(order.ticker, px, order.side):
            order.status = "expired"
            order.notes = (order.notes or "") + "\n[approve] precio fuera de banda, expirada."
            order.decided_at = utcnow_naive()
            session.flush()
            session.refresh(order)
            session.expunge(order)
            return order

        # Convert the pending order into a TargetTrade and fill.
        trade = TargetTrade(
            ticker=order.ticker,
            side=order.side,
            target_shares=order.target_shares,
            target_dollars=order.target_dollars,
            reason=f"approved: {order.reason or ''}".strip(),
            source=order.source or "manual",
        )

        order.status = "approved"
        order.decided_at = utcnow_naive()

        filled = _fill_trade(session, acct, trade, price=px, reuse_order=order)

        # Si _fill_trade no pudo ejecutar (cash/shares insuficientes), no dejar
        # la orden colgada en "approved" para siempre. _fill_trade exitoso
        # reescribe order.status a "filled" via _stamp_order_filled(reuse_order=
        # order); si sigue "approved" es que falló.
        if filled is None and order.status == "approved":
            # Aprobación encadenada (N2): una BUY que no se llena por falta de
            # cash NO debe expirar si todavía hay una SELL pendiente que, al
            # aprobarse, libera el cash que la financia. El budget se sizea
            # contra cash+est_proceeds del scan, pero en manual las SELL no se
            # ejecutan solas → aprobar la BUY primero la mataba por "cash
            # fantasma" (12 BUYs expiradas, auditoría 2026-06-25). La dejamos
            # pending para reintentar tras aprobar la(s) SELL(s). _fill_trade ya
            # topa el budget en acct.cash al precio de aprobación → nunca sobre-
            # apalanca. reconcile_account la barre igual si nunca se financia.
            if order.side == "BUY" and _has_pending_sells(session, acct.id, exclude_order_id=order.id):
                order.status = "pending"
                order.decided_at = None
                order.notes = (
                    (order.notes or "") + "\n[approve] sin liquidez suficiente; queda pendiente — "
                    "aprobá primero la(s) SELL(s) pendiente(s) para liberar cash."
                ).strip()
            else:
                order.status = "expired"
                order.notes = (
                    (order.notes or "") + "\n[approve] fill rechazado: cash o shares insuficientes."
                ).strip()

        session.flush()

        if filled is not None:
            session.refresh(filled)
            session.expunge(filled)
            return filled
        session.refresh(order)
        session.expunge(order)
        return order


def reject_order(order_id: int, note: str = "") -> PaperOrder | None:
    with session_scope() as session:
        order = session.query(PaperOrder).filter(PaperOrder.id == order_id).first()
        if order is None or order.status != "pending":
            return None
        order.status = "rejected"
        order.decided_at = utcnow_naive()
        if note:
            order.notes = (order.notes or "") + f"\n[reject] {note}"
        session.flush()
        session.refresh(order)
        session.expunge(order)
        return order


# ── Internal: create pending / fill trade ─────────────────────────────────────


def _has_pending_sells(session, account_id: int, *, exclude_order_id: int | None = None) -> bool:
    """¿Hay alguna SELL pendiente en la cuenta (que podría liberar cash)?

    Soporta la aprobación encadenada (N2): una BUY sub-financiada NO expira si
    todavía hay una SELL pendiente que, al aprobarse, libera el cash que la
    financia. Sin SELLs pendientes no hay financiamiento posible → la BUY sí es
    inejecutable y expira como antes.
    """
    q = (
        session.query(PaperOrder.id)
        .filter(PaperOrder.account_id == account_id)
        .filter(PaperOrder.side == "SELL")
        .filter(PaperOrder.status == "pending")
    )
    if exclude_order_id is not None:
        q = q.filter(PaperOrder.id != exclude_order_id)
    return session.query(q.exists()).scalar()


def _create_pending_order(
    session,
    acct: PaperAccount,
    trade: TargetTrade,
    *,
    current_price: float | None = None,
    notes: str | None = None,
) -> PaperOrder:
    """
    Persist a TargetTrade as a pending PaperOrder.

    Si la suggestion es BUY y target_shares no fue seteado por la estrategia,
    lo computamos a partir de target_dollars + current_price + slippage para
    que el usuario vea un número de shares entero en la orden pendiente.
    Para SELL ya se setea target_shares; lo redondeamos hacia abajo a entero.

    ``notes`` (V2, opcional): nota display-only (R:R/stop/TP para BUYs) que se
    guarda en ``PaperOrder.notes`` y se muestra en la UI de Paper.
    """
    target_shares = trade.target_shares

    if (
        trade.side == "BUY"
        and target_shares is None
        and trade.target_dollars is not None
        and current_price is not None
        and np.isfinite(current_price)
        and current_price > 0
    ):
        budget = min(float(trade.target_dollars), acct.cash)
        fill_price = current_price * (1 + acct.slippage)
        raw_shares = (budget * (1 - acct.commission)) / fill_price
        int_shares = int(raw_shares)
        if int_shares >= 1:
            target_shares = float(int_shares)

    elif trade.side == "SELL" and target_shares is not None and target_shares > 0:
        target_shares = float(int(float(target_shares)))  # floor a entero
        if target_shares < 1.0:
            target_shares = trade.target_shares  # dejar lo original

    order = PaperOrder(
        account_id=acct.id,
        ticker=trade.ticker,
        side=trade.side,
        target_shares=target_shares,
        target_dollars=trade.target_dollars,
        reason=trade.reason,
        source=trade.source,
        signal_score=trade.signal_score,
        status="pending",
        notes=notes,
    )
    session.add(order)
    session.flush()
    return order


def _fill_trade(
    session,
    acct: PaperAccount,
    trade: TargetTrade,
    *,
    price: float,
    reuse_order: PaperOrder | None = None,
    notes: str | None = None,
) -> PaperOrder | None:
    """
    Execute a trade against the live account state. Returns the filled
    PaperOrder (new or reused) or None if the trade couldn't happen
    (zero shares, zero cash, etc.).

    Cost models
    -----------
    Slippage: applied via ``PercentSlippage(acct.slippage)`` so that any
    future per-account override (e.g. ``TickSlippage``) plugs in here
    without changing this function.
    Commission: driven by the global ``ibkr_commission_plan`` setting via
    ``get_active_commission_model()``. ``"tiered"``/``"fixed"`` use the
    realistic IBKR Pro model (per-share + min + 1% cap + regulatory/exchange
    pass-through); ``"legacy"`` falls back to the per-account flat % field
    so older tests and pre-migration accounts keep their previous behaviour.
    """
    from config.settings_manager import settings as _settings
    from paper_trading.costs import (
        commission_from_legacy,
        get_active_commission_model,
        slippage_from_legacy,
    )

    side = trade.side
    plan = str(_settings.get("ibkr_commission_plan", "tiered")).lower()
    if plan == "legacy":
        commission_m = commission_from_legacy(acct.commission)
        commission_pct = float(acct.commission)
    else:
        commission_m = get_active_commission_model()
        # Per-share models don't have a meaningful "%" — keep budgeting code
        # working by approximating with the legacy field. The real cost is
        # recomputed from commission_m.cost(...) after the fill anyway.
        commission_pct = float(acct.commission)
    slippage_m = slippage_from_legacy(acct.slippage)

    if side == "BUY":
        budget = trade.target_dollars if trade.target_dollars is not None else 0.0
        budget = min(float(budget), acct.cash)
        if budget <= 1e-6:
            return None
        fill_price = slippage_m.adjust_price(side="BUY", price=price)

        # Shares ahora son ENTEROS — el usuario va a ejecutar manualmente en
        # un broker que no permite fracciones. Floor del cómputo crudo y
        # recalculamos el cash gastado a partir de las shares finales.
        raw_shares = (budget * (1 - commission_pct)) / fill_price
        shares_got = float(int(raw_shares))  # floor a entero
        if shares_got < 1.0:
            return None

        # Real notional + commission a partir de las shares enteras.
        actual_notional = shares_got * fill_price
        commission_paid = commission_m.cost(side="BUY", shares=shares_got, price=fill_price)
        actual_cost = actual_notional + commission_paid
        # Edge case: si el actual_cost supera el budget por redondeo, recortar.
        if actual_cost > acct.cash + 1e-6:
            return None

        # Update / create position
        pos = (
            session.query(PaperPosition)
            .filter(PaperPosition.account_id == acct.id)
            .filter(PaperPosition.ticker == trade.ticker)
            .first()
        )
        if pos is None:
            pos = PaperPosition(
                account_id=acct.id,
                ticker=trade.ticker,
                shares=shares_got,
                avg_cost=fill_price,
                opened_at=utcnow_naive(),
                entry_reason=trade.reason,
                high_water_mark=float(fill_price),
            )
            session.add(pos)
        else:
            new_total_cost = pos.shares * pos.avg_cost + shares_got * fill_price
            pos.shares += shares_got
            pos.avg_cost = new_total_cost / pos.shares
            pos.updated_at = utcnow_naive()
            # Advance HWM on add-ons too, so a later trailing-stop check
            # doesn't ignore a higher post-add fill price.
            if pos.high_water_mark is None or float(fill_price) > float(pos.high_water_mark):
                pos.high_water_mark = float(fill_price)
        acct.cash -= actual_cost

        slippage_cost = shares_got * (fill_price - price)
        return _stamp_order_filled(
            session,
            acct,
            trade,
            reuse_order,
            fill_price=fill_price,
            fill_shares=shares_got,
            commission_paid=commission_paid,
            slippage_cost=slippage_cost,
            notes=notes,
        )

    elif side == "SELL":
        pos = (
            session.query(PaperPosition)
            .filter(PaperPosition.account_id == acct.id)
            .filter(PaperPosition.ticker == trade.ticker)
            .first()
        )
        if pos is None or pos.shares <= 1e-9:
            return None
        want_shares = trade.target_shares
        if want_shares is None or want_shares <= 0:
            want_shares = pos.shares
        want_shares = float(want_shares)

        # Floor a entero. Excepción: si la intención es liquidar todas las
        # shares enteras de la posición, vendemos también el residual
        # fraccional (posiciones legacy de antes del cambio a enteros) para
        # cerrar la posición limpia.
        int_want = int(want_shares)
        int_held = int(pos.shares)
        if int_want < 1:
            return None
        if int_want >= int_held:
            sell_shares = float(pos.shares)  # cierre total + residual
        else:
            sell_shares = float(int_want)  # trim parcial entero

        sell_shares = min(sell_shares, float(pos.shares))
        if sell_shares <= 1e-9:
            return None

        fill_price = slippage_m.adjust_price(side="SELL", price=price)
        gross = sell_shares * fill_price
        commission_paid = commission_m.cost(side="SELL", shares=sell_shares, price=fill_price)
        proceeds = gross - commission_paid
        pos.shares -= sell_shares
        pos.updated_at = utcnow_naive()
        acct.cash += proceeds

        # If fully closed, drop the row.
        if pos.shares <= 1e-9:
            session.delete(pos)

        slippage_cost = sell_shares * (price - fill_price)
        return _stamp_order_filled(
            session,
            acct,
            trade,
            reuse_order,
            fill_price=fill_price,
            fill_shares=sell_shares,
            commission_paid=commission_paid,
            slippage_cost=slippage_cost,
            notes=notes,
        )

    return None


def _stamp_order_filled(
    session,
    acct: PaperAccount,
    trade: TargetTrade,
    reuse_order: PaperOrder | None,
    *,
    fill_price: float,
    fill_shares: float,
    commission_paid: float,
    slippage_cost: float,
    notes: str | None = None,
) -> PaperOrder:
    """Create or update a PaperOrder as 'filled' and return it.

    ``notes`` (V2) solo se aplica a órdenes recién creadas (auto BUY); en el
    path ``reuse_order`` la nota ya fue estampada al crear la pendiente.
    """
    now = utcnow_naive()
    if reuse_order is None:
        order = PaperOrder(
            account_id=acct.id,
            ticker=trade.ticker,
            side=trade.side,
            target_shares=trade.target_shares,
            target_dollars=trade.target_dollars,
            reason=trade.reason,
            source=trade.source,
            signal_score=trade.signal_score,
            status="filled",
            created_at=now,
            filled_at=now,
            fill_price=float(fill_price),
            fill_shares=float(fill_shares),
            commission_paid=float(commission_paid),
            slippage_cost=float(slippage_cost),
            notes=notes,
        )
        session.add(order)
        session.flush()
    else:
        # Idempotency guard: don't double-fill an already-filled order.
        # Without this, a retry of approve_order on a stale view of the DB
        # could double-spend cash. The caller already filters by
        # status == 'pending', but we belt-and-braces here too.
        if reuse_order.status == "filled":
            return reuse_order
        reuse_order.status = "filled"
        reuse_order.filled_at = now
        reuse_order.fill_price = float(fill_price)
        reuse_order.fill_shares = float(fill_shares)
        reuse_order.commission_paid = float(commission_paid)
        reuse_order.slippage_cost = float(slippage_cost)
        order = reuse_order
    return order


# ── Recovery helpers ──────────────────────────────────────────────────────────


def reconcile_account(account_id: int, *, expire_pending_after_hours: int = 24) -> int:
    """
    Sweep stale pending orders for an account.

    Pending orders that were generated before the most recent app crash
    can pile up indefinitely if the user never visits the Paper Trading
    tab again. This helper marks anything older than
    ``expire_pending_after_hours`` as ``expired`` so the engine starts
    each session with a clean slate.

    T7.2: also sweeps orders stuck in ``approved`` — a status that should be
    transient (approve_order rewrites it to ``filled`` or ``expired`` in the
    same transaction). Orders frozen there predate that fix and would sit in
    limbo forever; they never touched cash/positions, so expiring them is
    side-effect-free.

    Returns the number of orders expired.
    """
    from database.models import session_scope

    cutoff = utcnow_naive() - timedelta(hours=max(0, int(expire_pending_after_hours)))
    expired = 0
    try:
        with session_scope() as session:
            stale = (
                session.query(PaperOrder)
                .filter(PaperOrder.account_id == account_id)
                .filter(PaperOrder.status == "pending")
                .filter(PaperOrder.created_at <= cutoff)
                .all()
            )
            for o in stale:
                # Las SALIDAS DE RIESGO (atr_stop/trail/tp, vol_trim) NO se
                # expiran: son un aviso de "vendé esto" que el usuario ejecuta a
                # mano en el broker, y dejarlo caer en silencio es peligroso.
                # Siguen pendientes (y re-avisando) hasta que se ejecuten o se
                # rechacen. Los BUY y los SELL de señal sí expiran normal.
                if o.side == "SELL" and (_is_atr_forced_exit(o.reason) or is_vol_trim_reason(o.reason)):
                    continue
                o.status = "expired"
                o.decided_at = utcnow_naive()
                o.notes = ((o.notes or "") + "\n[reconcile] expired automatically.").strip()
                expired += 1

            # T7.2 — limbo "approved": aprobadas que nunca llegaron a filled
            # (bug pre-fix). El cutoff las cubre de sobra; no hay fill que
            # revertir porque _fill_trade nunca corrió para ellas.
            limbo = (
                session.query(PaperOrder)
                .filter(PaperOrder.account_id == account_id)
                .filter(PaperOrder.status == "approved")
                .filter(PaperOrder.created_at <= cutoff)
                .all()
            )
            for o in limbo:
                o.status = "expired"
                o.decided_at = utcnow_naive()
                o.notes = ((o.notes or "") + "\n[reconcile] approved-limbo (pre-T7.2), expired.").strip()
                expired += 1
        if expired:
            from config.logging_config import get_logger

            get_logger(__name__).info(
                "reconcile_account(%d): expired %d stale pending orders.",
                account_id,
                expired,
            )
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("reconcile_account(%d) failed", account_id)
    return expired
