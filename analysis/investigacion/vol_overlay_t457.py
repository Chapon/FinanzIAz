"""Lo que ``scripts/run_vol_overlay_t457.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_vol_overlay_t457 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from typing import Any

from analysis.exit_replay import max_drawdown
from analysis.investigacion.activo_pasivo_t456 import OOS_DESDE, OOS_HASTA, cortar, retornos_diarios
from analysis.investigacion.exit_policy_t170 import BOOT_BLOCK, BOOT_RESAMPLES, BOOT_SEED
from analysis.investigacion.stop_value_t37 import FOLDS
from analysis.risk_sizing import cagr, sharpe_annual
from analysis.walkforward_power import paired_block_bootstrap, sharpe_compuesto

# ── El gate (CONGELADO — §4) ─────────────────────────────────────────────────
C1_MIN_DSHARPE = 0.05


SE_QUEDA = "EL OVERLAY SE QUEDA"


RESTA = "NO-SHIP: EL OVERLAY RESTA"


NO_SE_DISTINGUE = "NO-SHIP: NO SE DISTINGUE"


def w_caja_equivalente(expo_con: float, expo_sin: float) -> float | None:
    """§3 — la proporción de la caja constante: la exposición que deja el overlay sobre la que
    hay sin él. ``None`` si la base no tiene exposición."""
    if expo_sin <= 0:
        return None
    return expo_con / expo_sin


def alinear(
    a: list[tuple[str, float]], b: list[tuple[str, float]]
) -> tuple[list[tuple[str, float]], list[tuple[str, float]], float]:
    """Las dos curvas sobre sus fechas comunes, y la cobertura: la fracción más chica de fechas
    de cada una que quedó (§5.5)."""
    comunes = {d for d, _ in a} & {d for d, _ in b}
    aa = [(d, v) for d, v in a if d in comunes]
    bb = [(d, v) for d, v in b if d in comunes]
    cobertura = min(len(aa) / len(a), len(bb) / len(b)) if a and b else 0.0
    return aa, bb, cobertura


def evaluar_gate(
    con: list[tuple[str, float]],
    sin: list[tuple[str, float]],
    caja: list[tuple[str, float]],
    *,
    resamples: int = BOOT_RESAMPLES,
) -> dict[str, Any]:
    """§4 — las tres condiciones y la lectura. Las curvas entran enteras; se cortan al tramo OOS
    y se comparan sobre sus fechas comunes."""
    oos_con, oos_sin, cob = alinear(cortar(con, OOS_DESDE, OOS_HASTA), cortar(sin, OOS_DESDE, OOS_HASTA))
    oos_caja = cortar(caja, OOS_DESDE, OOS_HASTA)
    s_con, s_sin, s_caja = sharpe_annual(oos_con), sharpe_annual(oos_sin), sharpe_annual(oos_caja)
    if s_con is None or s_sin is None or s_caja is None:
        raise ValueError("un Sharpe OOS sin definir: la curva es plana o muy corta")
    d_sharpe = s_con - s_sin
    rc = [r for _, r in retornos_diarios(oos_con)]
    rs = [r for _, r in retornos_diarios(oos_sin)]
    boot = paired_block_bootstrap(
        rs, rc, block=BOOT_BLOCK, n_resamples=resamples, seed=BOOT_SEED, stat=sharpe_compuesto
    )
    boot_cagr = paired_block_bootstrap(rs, rc, block=BOOT_BLOCK, n_resamples=resamples, seed=BOOT_SEED)
    c = {
        "C1": d_sharpe >= C1_MIN_DSHARPE,
        "C2": boot.ci_low > 0.0,
        "C3": s_con > s_caja,
    }
    if all(c.values()):
        veredicto = SE_QUEDA
    elif d_sharpe <= -C1_MIN_DSHARPE and boot.ci_high < 0.0:
        veredicto = RESTA
    else:
        veredicto = NO_SE_DISTINGUE
    folds = []
    for _train_end, lo, hi in FOLDS:
        fc, fs = cortar(con, lo, hi), cortar(sin, lo, hi)
        folds.append(
            {
                "test": f"{lo}..{hi}",
                "d_sharpe": (sharpe_annual(fc) or 0.0) - (sharpe_annual(fs) or 0.0),
                "d_cagr_pp": 100.0 * (cagr(fc) - cagr(fs)),
            }
        )
    return {
        "sharpe_con": s_con,
        "sharpe_sin": s_sin,
        "sharpe_caja": s_caja,
        "d_sharpe": d_sharpe,
        "boot_sharpe": {"observed": boot.observed, "ci_low": boot.ci_low, "ci_high": boot.ci_high},
        "boot_cagr": {
            "observed": boot_cagr.observed,
            "ci_low": boot_cagr.ci_low,
            "ci_high": boot_cagr.ci_high,
        },
        "cagr_con": cagr(oos_con),
        "cagr_sin": cagr(oos_sin),
        "cagr_caja": cagr(oos_caja),
        "dd_con": max_drawdown(oos_con),
        "dd_sin": max_drawdown(oos_sin),
        "dd_caja": max_drawdown(oos_caja),
        "cobertura": cob,
        "folds": folds,
        "condiciones": c,
        "veredicto": veredicto,
    }
