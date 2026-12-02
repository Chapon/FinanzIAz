"""Lo que ``scripts/run_scaleout_replay_t7.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_scaleout_replay_t7 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import math

from analysis.exit_replay import Bar
from scripts.precompute_pit_signals import _load_existing, _out_path


def load_bars_and_signals(tickers: list[str], period: str, warmup: int):
    """{ticker: [Bar]} + {ticker: {iso10: signal}}. Saltea lo que no esté completo."""
    from data import parquet_cache

    bars_by: dict[str, list[Bar]] = {}
    sigs_by: dict[str, dict] = {}
    missing: list[str] = []
    incomplete: list[str] = []
    for t in tickers:
        blob = _load_existing(_out_path(t, period, warmup))
        if not blob:
            missing.append(t)
            continue
        if not blob.get("complete"):
            incomplete.append(t)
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
            if not all(math.isfinite(v) for v in (o, h, lo, c)) or c <= 0:
                continue
            bars.append((ts.strftime("%Y-%m-%d"), o, h, lo, c))
        if not bars:
            missing.append(t)
            continue
        bars_by[t] = bars
        sigs_by[t] = {d: v[0] for d, v in (blob.get("signals") or {}).items() if v[0]}
    return bars_by, sigs_by, missing, incomplete


def build_entries(bars_by: dict, sigs_by: dict, *, spacing: int, warmup: int):
    """Entradas PIT: barras con señal BUY, espaciadas ``spacing`` por ticker.

    El espaciado se cuenta desde la **última entrada aceptada**, no desde la grilla
    fija, para que las ventanas de ``cap_days`` no se solapen nunca (requisito de
    independencia del CPCV).
    """
    out: list[tuple[str, int]] = []
    for t, bars in bars_by.items():
        sigs = sigs_by.get(t) or {}
        last = -(10**9)
        for i in range(warmup, len(bars) - 1):
            if i - last < spacing:
                continue
            if sigs.get(bars[i][0]) == "BUY":
                out.append((t, i))
                last = i
    out.sort(key=lambda x: (bars_by[x[0]][x[1]][0], x[0]))  # cronológico
    return out
