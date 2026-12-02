"""Lo que ``scripts/run_ranking_t21.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_ranking_t21 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import statistics

from analysis.exit_replay import AtrParams
from analysis.portfolio_sim import PortfolioResult
from analysis.risk_sizing import cagr, sharpe_annual
from analysis.scaleout_replay import replay_cycle
from scripts.precompute_pit_signals import _load_existing, _out_path


def load_bars_signals_scores(tickers, period: str, warmup: int):
    """{ticker: [Bar]}, {ticker: {iso: signal}}, {ticker: {iso: score}}, faltantes."""
    from data import parquet_cache

    bars_by: dict[str, list] = {}
    sigs_by: dict[str, dict] = {}
    score_by: dict[str, dict] = {}
    missing: list[str] = []
    for t in tickers:
        blob = _load_existing(_out_path(t, period, warmup))
        if not blob or not blob.get("complete"):
            missing.append(t)
            continue
        df = parquet_cache.read(t, period, "1d", None)
        if df is None or df.empty:
            missing.append(t)
            continue
        df = df.sort_index()
        bars = []
        for ts, row in df.iterrows():
            try:
                o, h, lo, c = (float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"]))
            except (KeyError, TypeError, ValueError):
                continue
            bars.append((ts.strftime("%Y-%m-%d"), o, h, lo, c))
        if not bars:
            missing.append(t)
            continue
        bars_by[t] = bars
        sig_rows = blob.get("signals") or {}
        sigs_by[t] = {d: sv[0] for d, sv in sig_rows.items() if sv[0]}
        score_by[t] = {d: sv[1] for d, sv in sig_rows.items() if len(sv) > 1 and sv[1] is not None}
    return bars_by, sigs_by, score_by, missing


def precompute_realized(entries, bars_by, sigs_by, common) -> dict:
    """Retorno realizado del ciclo de cada entrada — alimenta el oráculo (§5.2)."""
    out: dict[tuple[str, str], float] = {}
    for ticker, idx in entries:
        bars = bars_by.get(ticker)
        if not bars or idx >= len(bars):
            continue
        cyc = replay_cycle(
            bars,
            idx,
            sigs_by.get(ticker) or {},
            params=common["so_params"],
            atr_p=AtrParams(),
            cap_days=common["cap_days"],
            costs=common["costs"],
            notional=10_000.0,
            eval_mode=common.get("eval_mode", "close"),
            fill_mode=common["fill_mode"],
        )
        if cyc is not None and cyc.entry_cost > 0:
            out[(ticker, bars[idx][0])] = cyc.total_proceeds / cyc.entry_cost - 1.0
    return out


def _accounting_ok(res: PortfolioResult) -> bool:
    if not res.equity_curve or res.final_equity <= 0:
        return True
    return abs(res.equity_curve[-1][1] - res.final_equity) / res.final_equity <= 1e-6


def summarise(res: PortfolioResult) -> dict:
    return {
        "cagr": cagr(res.equity_curve),
        "sharpe": sharpe_annual(res.equity_curve),
        "max_dd": res.max_dd,
        "n_taken": res.n_taken,
        "n_offered": res.n_offered,
        "final_equity": res.final_equity,
        "mean_held_days": (statistics.fmean([t.held_days for t in res.trades]) if res.trades else 0.0),
        "accounting_ok": _accounting_ok(res),
    }


def trade_overlap(a: PortfolioResult, b: PortfolioResult) -> float:
    """Fracción de trades que **difieren** entre dos brazos (§5.4)."""
    sa = {(t.ticker, t.entry_date) for t in a.trades}
    sb = {(t.ticker, t.entry_date) for t in b.trades}
    union = sa | sb
    if not union:
        return 0.0
    return len(union - (sa & sb)) / len(union)
