"""Lo que ``scripts/run_market_regime_r2.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_market_regime_r2 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from analysis.portfolio_sim import PortfolioResult


def load_spy_bars(period: str = "10y"):
    from data import parquet_cache

    df = parquet_cache.read("SPY", period, "1d", None)
    if df is None or df.empty:
        return None
    df = df.sort_index()
    bars = []
    for ts, row in df.iterrows():
        try:
            o, h, lo, c = (float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"]))
        except (KeyError, TypeError, ValueError):
            continue
        bars.append((ts.strftime("%Y-%m-%d"), o, h, lo, c))
    return bars


def check_exit_invariant(base: PortfolioResult, arm: PortfolioResult) -> tuple[bool, str]:
    """El gate NUNCA toca exits: una posicion abierta en ambos brazos, en el mismo
    ticker y fecha de entrada, debe salir en la misma fecha y con el mismo retorno.
    """
    base_by = {(t.ticker, t.entry_date): t for t in base.trades}
    checked = mismatched = 0
    for t in arm.trades:
        b = base_by.get((t.ticker, t.entry_date))
        if b is None:
            continue
        checked += 1
        if b.exit_date != t.exit_date or abs(b.ret - t.ret) > 1e-9:
            mismatched += 1
    if mismatched:
        return False, f"{mismatched}/{checked} posiciones con salida distinta"
    return True, f"{checked} posiciones compartidas, todas con salida idéntica"
