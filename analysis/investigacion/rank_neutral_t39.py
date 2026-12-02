"""Lo que ``scripts/run_rank_neutral_t39.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_rank_neutral_t39 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import statistics

from analysis.portfolio_sim import PortfolioResult


def aligned_daily(results: dict[str, PortfolioResult], arms: list[str]) -> dict[str, list[tuple[str, float]]]:
    """``{brazo: [(fecha, retorno_diario)]}`` sobre el calendario **unión**.

    Misma mecánica que ``run_tp_cal_replay_t23.aligned_returns`` (forward-fill de
    la equity y mismo guard de ``filled[i-1] > 0``), pero conservando la fecha —
    que es lo que necesita el retorno por ventana de régimen del C5. El test
    ``test_aligned_daily_coincide_con_aligned_returns`` fija esa equivalencia.
    """
    eq_by: dict[str, dict[str, float]] = {}
    cal: set[str] = set()
    for name in arms:
        d = {dt: v for dt, v in results[name].equity_curve}
        eq_by[name] = d
        cal |= set(d)
    dates = sorted(cal)
    out: dict[str, list[tuple[str, float]]] = {}
    for name in arms:
        d = eq_by[name]
        last = results[name].initial_capital
        filled: list[float] = []
        for dt in dates:
            if dt in d:
                last = d[dt]
            filled.append(last)
        out[name] = [
            (dates[i], filled[i] / filled[i - 1] - 1.0) for i in range(1, len(filled)) if filled[i - 1] > 0
        ]
    return out


def policy_series(daily: dict[str, list[tuple[str, float]]], names: list[str]) -> list[tuple[str, float]]:
    """Serie diaria **promedio de las semillas** — el retorno esperado de la política (§4.1).

    Promediar sobre semillas saca el ruido de la realización, que es exactamente
    lo que hundió a C3 en la T21 (allá el Δ mezclaba el déficit del score con la
    suerte del alfabético).
    """
    if not names:
        return []
    series = [daily[n] for n in names]
    n = min(len(s) for s in series)
    out: list[tuple[str, float]] = []
    for i in range(n):
        out.append((series[0][i][0], statistics.fmean(s[i][1] for s in series)))
    return out
