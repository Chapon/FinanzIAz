"""Lo que ``scripts/run_event_timestop_t51.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_event_timestop_t51 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from itertools import pairwise
from typing import TypeVar

from analysis.investigacion.anom_profile_t45 import _delta_samples_pooled, per_trade_pts
from analysis.investigacion.regime_power_t46 import _summarise_samples
from analysis.portfolio_sim import PortfolioResult
from analysis.walkforward_power import STRESS_REGIMES

UNIMODAL_TOL = 0.0020  # C6: ±0.20 pp no cuenta como cambio de dirección


NEIGHBOUR_SHARE = 0.50  # C6: los vecinos conservan ≥50% del ΔCAGR de N*


KILL_REGIME_TOL_PTS = -1.00  # C8: el IC95% no entero por debajo de −1.00 pt


REGIME_RESAMPLES = 2000


REGIME_SEED = 777


STRESS_NAMES = tuple(r.name for r in STRESS_REGIMES)


POOLED = "stress_POOLED"


_GridKey = TypeVar("_GridKey", int, float)


def dose_response(deltas: Mapping[_GridKey, float], n_star: _GridKey) -> dict:
    """C6: la curva ΔCAGR vs N tiene que ser **unimodal** y sin **pico aislado**.

    Unimodal con tolerancia: un tramo con |Δ| ≤ ``UNIMODAL_TOL`` no cuenta como
    cambio de dirección. Sin pico aislado: los vecinos de ``N*`` en la grilla
    conservan ≥``NEIGHBOUR_SHARE`` del ΔCAGR de ``N*``.
    """
    ns = sorted(deltas)
    seq = [deltas[n] for n in ns]
    dirs = []
    for a, b in pairwise(seq):
        d = b - a
        dirs.append(0 if abs(d) <= UNIMODAL_TOL else (1 if d > 0 else -1))
    nz = [d for d in dirs if d != 0]
    changes = sum(1 for a, b in pairwise(nz) if a != b)
    unimodal = changes <= 1

    i = ns.index(n_star)
    neigh = [ns[j] for j in (i - 1, i + 1) if 0 <= j < len(ns)]
    peak = deltas[n_star]
    if peak <= 0.0:
        # Sin efecto positivo que sostener no hay nada que llamar dosis-respuesta.
        no_isolated = False
        kept = 0.0
    else:
        kept = min((deltas[m] / peak) for m in neigh) if neigh else 0.0
        no_isolated = bool(neigh) and kept >= NEIGHBOUR_SHARE

    return {
        "n_star": n_star,
        "deltas": {str(n): deltas[n] for n in ns},
        "directions": dirs,
        "direction_changes": changes,
        "unimodal": unimodal,
        "neighbour_kept": kept,
        "no_isolated_peak": no_isolated,
        "passes": bool(unimodal and no_isolated),
    }


def regime_pooled(base_res: PortfolioResult, cand_res: PortfolioResult) -> dict:
    """Δ pts/trade contra el baseline en el **agregado** de las tres ventanas de
    stress, con IC95% por bootstrap (el §4 de la 46, como lo usó la 45)."""
    pb, pc = per_trade_pts(base_res), per_trade_pts(cand_res)
    xs = [v for r in STRESS_NAMES for v in pb.get(r, [])]
    ys = [v for r in STRESS_NAMES for v in pc.get(r, [])]
    if not xs or not ys:
        return {
            "passes": False,
            "n_base": len(xs),
            "n_cand": len(ys),
            "reason": "sin trades en las ventanas de stress",
        }
    observed = statistics.fmean(ys) - statistics.fmean(xs)
    samples = _delta_samples_pooled(xs, ys, n_resamples=REGIME_RESAMPLES, seed=REGIME_SEED)
    summ = _summarise_samples(samples, observed)
    ci_high = summ.get("ci_high", observed)
    return {
        **summ,
        "n_base": len(xs),
        "n_cand": len(ys),
        "pooled": POOLED,
        "passes": bool(ci_high >= KILL_REGIME_TOL_PTS),
    }
