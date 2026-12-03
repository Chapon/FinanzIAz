"""Lo que ``scripts/run_activo_pasivo_t456.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_activo_pasivo_t456 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from typing import Any

from analysis.exit_replay import max_drawdown
from analysis.interes_de_caja import TasaDeCaja
from analysis.investigacion.exit_policy_t170 import (
    BOOT_BLOCK,
    BOOT_RESAMPLES,
    BOOT_SEED,
    D1_MIN_DCAGR_OOS,
    D2_MIN_FOLDS,
    D5_DD_TOL,
)
from analysis.investigacion.stop_value_t37 import FOLDS
from analysis.portfolio_sim import PortfolioResult
from analysis.risk_sizing import cagr, sharpe_annual
from analysis.walkforward_power import paired_block_bootstrap

# ── Brazos (CONGELADOS — §3 del pre-registro) ────────────────────────────────
VIVO = "vivo"  # la config de la T170 + el escalado por régimen vivo: el del gate


VIVO_SIN_REGIMEN = "vivo_sin_regimen"  # el `soff_t2.0` de la T170: ancla y descriptivo


# ── La regla de w (CONGELADA) ────────────────────────────────────────────────
# El tramo de calibración termina donde termina el train del primer fold de la T170.
CALIBRACION_HASTA = "2021-07-31"


GRILLA_W: tuple[float, ...] = tuple(round(0.05 * k, 2) for k in range(1, 21))  # 0,05 … 1,00


# ── El gate (CONGELADO — §4): los umbrales SON los de la T170, importados ─────
OOS_DESDE = FOLDS[0][1]  # 2021-08-01


OOS_HASTA = FOLDS[-1][2]  # 2026-07-31


C1_MIN_DCAGR = D1_MIN_DCAGR_OOS  # ≥ +1,00 pp


C2_MIN_FOLDS = D2_MIN_FOLDS  # ≥ 4 de 5


C4_DD_TOL = D5_DD_TOL  # caída OOS ≤ vivo + 1,00 pp


PASIVO_GANA = "EL PASIVO GANA"


ESTRATEGIA_GANA = "LA ESTRATEGIA LE GANA AL PASIVO"


NO_DECIDIBLE = "NO DECIDIBLE"


def serie_en_calendario(fechas: list[str], cierres: dict[str, float]) -> dict[str, float]:
    """Cierres sobre ``fechas``, con el último arrastrado. La primera fecha tiene que tener uno.

    Un ticker que deja de cotizar queda quieto, igual que en la T385; una fecha sin cierre en el
    medio (un feriado de una sola bolsa) toma el anterior.
    """
    out: dict[str, float] = {}
    ultimo: float | None = None
    for d in fechas:
        p = cierres.get(d)
        if p is not None and p > 0:
            ultimo = p
        if ultimo is None:
            raise ValueError(f"sin cierre en la primera fecha del calendario ({d})")
        out[d] = ultimo
    return out


def mezcla_constante(
    fechas: list[str],
    precio: dict[str, float],
    w: float,
    *,
    costo: float,
    capital: float,
    tasa_caja: TasaDeCaja | None = None,
) -> list[tuple[str, float]]:
    """Valor diario de ``w`` en el activo y ``1 − w`` en caja al 0%, rebalanceado el primer día
    hábil de cada mes (y el primero de la serie, que es la compra inicial).

    En cada rebalanceo se paga ``costo`` (comisión + slippage de ``CostModel``) sobre lo operado,
    y el objetivo se recalcula una vez sobre el valor neto del costo, así que con ``w = 1`` la
    caja nunca queda negativa. Pura: no lee nada de afuera.

    ``tasa_caja`` (tarea 470) ⇒ la caja cobra interés con las convenciones de
    ``analysis.interes_de_caja``: la del cierre de un día rinde los días calendario hasta la fecha
    siguiente, y se acredita. Es la del lado activo (``simulate_portfolio(tasa_caja=...)``): una
    comparación la lleva en los dos lados o en ninguno. ``None`` ⇒ idéntico a no tenerla.
    """
    if not 0.0 <= w <= 1.0:
        raise ValueError(f"w fuera de [0, 1]: {w}")
    out: list[tuple[str, float]] = []
    acciones, caja, mes = 0.0, float(capital), None
    anterior: str | None = None
    for d in fechas:
        if tasa_caja is not None and anterior is not None:
            caja += max(caja, 0.0) * tasa_caja.factor(anterior, d)
        anterior = d
        p = precio[d]
        valor = acciones * p + caja
        if d[:7] != mes:
            mes = d[:7]
            actual = acciones * p
            objetivo = w * (valor - abs(w * valor - actual) * costo)
            gasto = abs(objetivo - actual) * costo
            acciones = objetivo / p
            caja = valor - objetivo - gasto
            valor = acciones * p + caja
        out.append((d, valor))
    return out


def w_por_regla(
    dd_objetivo: float,
    fechas_calibracion: list[str],
    precio: dict[str, float],
    *,
    costo: float,
    capital: float,
    grilla: tuple[float, ...] = GRILLA_W,
    tasa_caja: TasaDeCaja | None = None,
) -> float | None:
    """La ``w`` **más alta** de la grilla cuya caída máxima en el tramo de calibración no supera
    ``dd_objetivo`` (la del vivo en ese mismo tramo). ``None`` si ninguna cumple (§5.5).

    No supone que la caída crezca con ``w``: recorre la grilla entera y se queda con la mayor
    que cumple. ``tasa_caja`` (tarea 470) se le pasa a ``mezcla_constante``.
    """
    mejor: float | None = None
    for w in grilla:
        curva = mezcla_constante(
            fechas_calibracion, precio, w, costo=costo, capital=capital, tasa_caja=tasa_caja
        )
        if max_drawdown(curva) <= dd_objetivo + 1e-12:
            mejor = w if mejor is None else max(mejor, w)
    return mejor


def cortar(curva: list[tuple[str, float]], desde: str | None, hasta: str | None) -> list[tuple[str, float]]:
    return [(d, v) for d, v in curva if (desde is None or d >= desde) and (hasta is None or d <= hasta)]


def retornos_diarios(curva: list[tuple[str, float]]) -> list[tuple[str, float]]:
    return [
        (curva[i][0], curva[i][1] / curva[i - 1][1] - 1.0)
        for i in range(1, len(curva))
        if curva[i - 1][1] > 0
    ]


def metricas(curva: list[tuple[str, float]]) -> dict[str, Any]:
    return {
        "cagr": cagr(curva),
        "sharpe": sharpe_annual(curva),
        "max_dd": max_drawdown(curva),
        "desde": curva[0][0] if curva else None,
        "hasta": curva[-1][0] if curva else None,
        "n": len(curva),
    }


def exposicion_media(res: PortfolioResult, bars_by: dict) -> float:
    """Fracción media de la equity invertida, con la misma marca a mercado que
    ``portfolio_sim._build_equity_curve``: una posición cuenta desde su entrada hasta el día
    anterior a su salida."""
    curva = dict(res.equity_curve)
    if not curva:
        return 0.0
    fechas = sorted(curva)
    mtm = dict.fromkeys(fechas, 0.0)
    for t in res.trades:
        cierres = {b[0]: b[4] for b in bars_by.get(t.ticker) or []}
        p0 = cierres.get(t.entry_date)
        for d in fechas:
            if t.entry_date <= d < t.exit_date:
                px = cierres.get(d)
                mtm[d] += t.invested * (px / p0) if (px and p0) else t.invested
    return sum(mtm[d] / curva[d] for d in fechas if curva[d] > 0) / len(fechas)


def evaluar(
    vivo: list[tuple[str, float]], pasivo: list[tuple[str, float]], *, resamples: int = BOOT_RESAMPLES
) -> dict[str, Any]:
    """Las cuatro condiciones del §4 y su espejo. Los dos brazos tienen que venir sobre el
    mismo calendario: el pasivo se construye sobre las fechas del vivo."""
    oos_v, oos_p = cortar(vivo, OOS_DESDE, OOS_HASTA), cortar(pasivo, OOS_DESDE, OOS_HASTA)
    if [d for d, _ in oos_v] != [d for d, _ in oos_p]:
        raise ValueError("el vivo y el pasivo no están sobre el mismo calendario")
    d_cagr = cagr(oos_p) - cagr(oos_v)

    folds = []
    for _train_end, lo, hi in FOLDS:
        cv, cp = cagr(cortar(vivo, lo, hi)), cagr(cortar(pasivo, lo, hi))
        folds.append({"test": f"{lo}..{hi}", "vivo": cv, "pasivo": cp, "delta_pp": 100.0 * (cp - cv)})
    gana_p = sum(1 for f in folds if f["delta_pp"] > 0.0)
    gana_v = sum(1 for f in folds if f["delta_pp"] < 0.0)

    boot = paired_block_bootstrap(
        [r for _, r in retornos_diarios(oos_v)],
        [r for _, r in retornos_diarios(oos_p)],
        block=BOOT_BLOCK,
        n_resamples=resamples,
        seed=BOOT_SEED,
    )
    dd_v, dd_p = max_drawdown(oos_v), max_drawdown(oos_p)

    c = {
        "C1": d_cagr >= C1_MIN_DCAGR,
        "C2": gana_p >= C2_MIN_FOLDS,
        "C3": boot.ci_low > 0.0,
        "C4": dd_p <= dd_v + C4_DD_TOL,
    }
    espejo = {
        "E1": d_cagr <= -C1_MIN_DCAGR,
        "E2": gana_v >= C2_MIN_FOLDS,
        "E3": boot.ci_high < 0.0,
        "E4": dd_v <= dd_p + C4_DD_TOL,
    }
    if all(c.values()):
        veredicto = PASIVO_GANA
    elif all(espejo.values()):
        veredicto = ESTRATEGIA_GANA
    else:
        veredicto = NO_DECIDIBLE
    return {
        "dcagr_oos": d_cagr,
        "cagr_oos_vivo": cagr(oos_v),
        "cagr_oos_pasivo": cagr(oos_p),
        "dd_oos_vivo": dd_v,
        "dd_oos_pasivo": dd_p,
        "folds": folds,
        "folds_gana_pasivo": gana_p,
        "folds_gana_vivo": gana_v,
        "boot": {
            "observed": boot.observed,
            "ci_low": boot.ci_low,
            "ci_high": boot.ci_high,
            "p_value": boot.p_value,
        },
        "condiciones": c,
        "espejo": espejo,
        "veredicto": veredicto,
    }


def fraccion_escalada(res: PortfolioResult) -> float:
    """§5.4 — fracción de entradas con ``size_factor < 1`` (la lección de la T38)."""
    if not res.trades:
        return 0.0
    return sum(1 for t in res.trades if t.size_factor < 1.0) / len(res.trades)
