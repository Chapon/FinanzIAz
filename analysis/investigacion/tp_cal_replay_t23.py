"""Lo que ``scripts/run_tp_cal_replay_t23.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_tp_cal_replay_t23 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from analysis.exit_replay import Bar
from analysis.portfolio_sim import PortfolioResult
from scripts.precompute_pit_signals import _load_existing, _out_path


def load_bars_signals(tickers: list[str], period: str, warmup: int):
    """{ticker: [Bar]} + {ticker: {iso10: signal}} para los tickers con artefacto
    PIT completo y barras en Parquet."""
    from data import parquet_cache

    bars_by: dict[str, list[Bar]] = {}
    sigs_by: dict[str, dict] = {}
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
        bars: list[Bar] = []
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
        sigs_by[t] = {d: sv[0] for d, sv in (blob.get("signals") or {}).items() if sv[0]}
    return bars_by, sigs_by, missing


def buy_entries(bars_by, sigs_by, warmup: int) -> list[tuple[str, int]]:
    """Entradas = eventos ``analyze BUY`` point-in-time, dominio ``[warmup, n-2]``
    (hay barra posterior para el ciclo). La población real del engine."""
    out: list[tuple[str, int]] = []
    for t, bars in bars_by.items():
        sig = sigs_by.get(t) or {}
        n = len(bars)
        for idx in range(warmup, n - 1):
            if sig.get(bars[idx][0]) == "BUY":
                out.append((t, idx))
    out.sort(key=lambda ti: (bars_by[ti[0]][ti[1]][0], ti[0]))
    return out


def aligned_returns(results: dict[str, PortfolioResult], arms: list[str]) -> dict[str, list[float]]:
    eq_by: dict[str, dict[str, float]] = {}
    cal: set[str] = set()
    for name in arms:
        d = {dt: v for dt, v in results[name].equity_curve}
        eq_by[name] = d
        cal |= set(d)
    dates = sorted(cal)
    out: dict[str, list[float]] = {}
    for name in arms:
        d = eq_by[name]
        last = results[name].initial_capital
        filled: list[float] = []
        for dt in dates:
            if dt in d:
                last = d[dt]
            filled.append(last)
        out[name] = [filled[i] / filled[i - 1] - 1.0 for i in range(1, len(filled)) if filled[i - 1] > 0]
    return out
