"""Lo que ``scripts/run_anom_profile_t45.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_anom_profile_t45 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import math
import statistics

from analysis.investigacion.regime_power_t46 import _summarise_samples
from analysis.portfolio_sim import PortfolioResult
from analysis.walkforward_power import BULL_NORMAL, STRESS_REGIMES, detectable_mean_effect

# §4 — C5′. La tolerancia MATERIAL se declara acá (el MISMO valor que congeló la
# 47, no re-elegido para esta población); la efectiva es el máximo entre ésta y lo
# detectable, que sale de la muestra del candidato.
TOL_MATERIAL_PTS = 1.00


STRESS_NAMES = tuple(r.name for r in STRESS_REGIMES)


REGIMES = (BULL_NORMAL, *STRESS_NAMES)


POOLED = "stress_POOLED"


def per_trade_pts(res: PortfolioResult) -> dict[str, list[float]]:
    """Retorno por trade en **pts**, agrupado por régimen."""
    out: dict[str, list[float]] = {r: [] for r in REGIMES}
    for t in res.trades:
        out.setdefault(t.regime, []).append(100.0 * t.ret)
    return out


def _delta_samples_pooled(
    xs: list[float], ys: list[float], *, n_resamples: int, seed: int, chunk: int = 64
) -> list[float]:
    """Bootstrap de la diferencia de medias ``mean(ys) − mean(xs)``, por tandas.

    Misma mecánica que ``run_regime_power_t46._delta_samples`` —remuestreo
    **independiente** de cada lado, porque los brazos no comparten trades— pero
    calculada en tandas de ``chunk`` resamples. Hace falta porque acá ``xs`` es el
    **control**: los trades de las K=500 carteras del Monte Carlo agrupados, o sea
    ~10⁵ elementos, y la versión de la 46 arma una matriz ``(n_resamples × len(xs))``
    que no entra en memoria.

    No pretende ser bit-idéntica a la de la 46 (el orden de consumo del RNG cambia);
    no hay ningún número publicado que reproducir por esta vía.
    """
    import numpy as np

    a = np.asarray(xs, dtype=float)
    b = np.asarray(ys, dtype=float)
    if a.size == 0 or b.size == 0:
        return []
    rng = np.random.default_rng(seed)
    out: list[float] = []
    left = n_resamples
    while left > 0:
        k = min(chunk, left)
        ia = rng.integers(0, a.size, size=(k, a.size))
        ib = rng.integers(0, b.size, size=(k, b.size))
        out.extend((b[ib].mean(axis=1) - a[ia].mean(axis=1)).tolist())
        left -= k
    return out


def regime_criterion(
    control_pts: dict[str, list[float]], cand: PortfolioResult, *, n_resamples: int, seed: int
) -> dict:
    """C5′ (§4): tolerancia computada + gate sobre el AGREGADO de stress, con IC,
    y **contra el control time-matched** (no contra cero).

    Falla **sólo** si el IC95% del Δ del agregado está **enteramente por debajo de
    −tol**. Rechazar por el punto estimado con el IC cruzando cero es exactamente lo
    que la 46 midió que no tiene potencia; y rechazar por el **nivel** contra cero
    mide el mercado de esa ventana, no la política (46 §3).
    """
    pc = per_trade_pts(cand)
    pooled_b = [v for r in STRESS_NAMES for v in (control_pts.get(r) or [])]
    pooled_c = [v for r in STRESS_NAMES for v in pc.get(r, [])]

    windows: dict[str, dict] = {}
    for r in (*REGIMES, POOLED):
        xs = pooled_b if r == POOLED else (control_pts.get(r) or [])
        ys = pooled_c if r == POOLED else pc.get(r, [])
        # La tolerancia se computa sobre la muestra del CANDIDATO (§4.1): es su n
        # el que limita lo que se puede resolver, no el del control.
        n = len(ys)
        sd = statistics.stdev(ys) if n > 1 else 0.0
        delta = (statistics.fmean(ys) if ys else 0.0) - (statistics.fmean(xs) if xs else 0.0)
        stab = None
        if xs and ys:
            stab = _summarise_samples(
                _delta_samples_pooled(xs, ys, n_resamples=n_resamples, seed=seed), delta
            )
        windows[r] = {
            "n_cand": n,
            "n_control": len(xs),
            "sd_pts": sd,
            "delta_pts": delta,
            "mean_cand": (statistics.fmean(ys) if ys else None),
            "mean_control": (statistics.fmean(xs) if xs else None),
            "detectable": detectable_mean_effect(sd, n) if n > 1 else None,
            "stability": stab,
        }

    pooled = windows[POOLED]
    det = pooled["detectable"]
    usable_det = det if (det is not None and math.isfinite(det)) else 0.0
    tol = max(TOL_MATERIAL_PTS, usable_det)
    ci_high = pooled["stability"]["ci_high"] if pooled["stability"] else None
    # Pasa salvo que la evidencia entera esté del lado malo.
    passes = not (ci_high is not None and ci_high < -tol)
    return {
        "tolerance_pts": tol,
        "material_pts": TOL_MATERIAL_PTS,
        "detectable_pts": det,
        "pooled_delta_pts": pooled["delta_pts"],
        "pooled_ci_high": ci_high,
        "pooled_ci_low": (pooled["stability"]["ci_low"] if pooled["stability"] else None),
        "passes": passes,
        "windows": windows,
    }


def merge_entries(
    analyze: list[tuple[str, int]], anom: list[tuple[str, int]], bars_by
) -> list[tuple[str, int]]:
    """Unión **deduplicada** de las dos fuentes, en orden cronológico.

    Una entrada que las dos fuentes proponen el mismo día para el mismo ticker es
    **una sola** entrada: ``portfolio_sim`` la tomaría una vez de todos modos
    (``allow_reentry_while_open=False``), pero dejarla duplicada ensuciaría el
    conteo de candidatos ofrecidos."""
    out = sorted(set(analyze) | set(anom))
    out.sort(key=lambda ti: (bars_by[ti[0]][ti[1]][0], ti[0]))
    return out
