"""Lo que ``scripts/run_stop_price_replay_t26b.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_stop_price_replay_t26b import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from analysis.exit_replay import AtrParams
from analysis.investigacion.ranking_t21 import trade_overlap
from analysis.investigacion.stop_cal_replay_t26 import (
    RANDOM_KEEP_PROB,
    _oracle_stop_filter,
    random_stop_filter,
)

CAP_DAYS = 250


# §4 — la rejilla. El orden importa para la lectura de la curva.
MULTS: tuple[float, ...] = (1.0, 1.5, 2.0, 2.5, 3.0)


MODES: tuple[str, ...] = ("touch", "close")


# Renombrada desde `LIVE_MULT` por la tarea 134, con el precedente de la T37: no es
# configuracion, es **el baseline de una comparacion congelada** (lo ancla
# el brazo base de la rejilla del §4). Re-apuntarla a la politica de hoy haria que el runner compare el
# candidato contra si mismo y el veredicto publicado deje de reproducir. Una
# constante que se llama LIVE y que nadie re-verifica es la trampa de la T92, donde
# el nombre quedo falso el mismo dia que la tarea shipeo.
BASELINE_STOP_MULT = 2.0


BASELINE_ARM = "touch_2.0"  # la regla que el engine ejecuta HOY


CANDIDATE_ARM = "close_2.0"  # aislar el efecto de la regla, múltiplo vivo fijo


ORACLE_ARM = "ORACULO_STOP"


RANDOM_KEEP_ARM = "AZAR_MISMA_TASA"


# §6 — criterios congelados.
KILL_MIN_DCAGR = 0.0050  # C1


KILL_DD_TOL = 0.0200  # C2


KILL_SHARPE_TOL = 0.05  # C4


KILL_MIN_CONSISTENT = 3  # C6 — ≥3 de los 5 múltiplos con Δ ≥ 0


# §5 — sanity del instrumento, contra el CONTROL IGUALADO (no contra el baseline).
SANITY_ORACLE_VS_RANDOM_CAGR = 0.0150  # ≥ +1.50pp


SANITY_ORACLE_VS_RANDOM_DD = 0.0500  # maxDD ≤ azar − 5.00pp


SANITY_MIN_TRADE_DIFF = 0.10


def arm_name(mode: str, mult: float) -> str:
    return f"{mode}_{mult:.1f}"


def build_arms(fill_mode: str = "decision") -> dict[str, dict]:
    """{nombre: kwargs propios del brazo} — rejilla + los dos de sanity.

    ``fill_mode="decision"`` en **todos** los brazos: el fill legacy (``resting``)
    llena la barrera en el **nivel** también cuando la decisión fue al close, que
    es un precio mejor que el close y anterior a la información que decidió. Ese
    look-ahead vale **+5.01 pp de CAGR** para ``close_2.0`` (§3 del veredicto) y
    sesga la comparación entera a favor del candidato. Se deja el legacy accesible
    (``--fill-mode resting``) sólo para reproducir la corrida invalidada.
    """
    arms: dict[str, dict] = {}
    for mode in MODES:
        for m in MULTS:
            arms[arm_name(mode, m)] = {
                "atr_p": AtrParams(stop_mult=m),
                "eval_mode": mode,
                "fill_mode": fill_mode,
            }
    base_p = AtrParams(stop_mult=BASELINE_STOP_MULT)
    # Los dos de sanity corren en el modo del BASELINE (``touch``), que es la regla
    # viva: se valida el instrumento donde se dicta el veredicto.
    arms[ORACLE_ARM] = {
        "atr_p": base_p,
        "eval_mode": "touch",
        "fill_mode": fill_mode,
        "stop_filter": _oracle_stop_filter,
    }
    arms[RANDOM_KEEP_ARM] = {
        "atr_p": base_p,
        "eval_mode": "touch",
        "fill_mode": fill_mode,
        "stop_filter": random_stop_filter(RANDOM_KEEP_PROB),
    }
    return arms


def evaluate_sanity(summaries: dict, results: dict) -> dict:
    orac, azar = summaries[ORACLE_ARM], summaries[RANDOM_KEEP_ARM]
    diff = trade_overlap(results[BASELINE_ARM], results[CANDIDATE_ARM])
    s = {
        "accounting": all(summaries[n]["accounting_ok"] for n in results),
        "oracle_vs_random_cagr": orac["cagr"] - azar["cagr"],
        "oracle_vs_random_dd": orac["max_dd"] - azar["max_dd"],
        "trade_diff_share": diff,
        "rule_bites": diff >= SANITY_MIN_TRADE_DIFF,
    }
    s["oracle_quality_ok"] = bool(
        s["oracle_vs_random_cagr"] >= SANITY_ORACLE_VS_RANDOM_CAGR
        and s["oracle_vs_random_dd"] <= -SANITY_ORACLE_VS_RANDOM_DD
    )
    s["all_ok"] = bool(s["accounting"] and s["oracle_quality_ok"] and s["rule_bites"])
    return s


def lineas_sanity_oraculo(sanity: dict) -> tuple[str, str]:
    """Las **dos patas** de ``oracle_quality_ok``, una línea cada una con su veredicto.

    **Tarea 164.** El sanity es una conjunción —``ΔCAGR ≥ +1.50 pp`` **y**
    ``ΔmaxDD ≤ −5.00 pp``— y el T47 imprimía el booleano de la conjunción al lado del
    número de **una** de las patas. El 2026-09-10 eso salió como
    ``[FALLA] … +5.03pp de CAGR``: el número visible **cumplía** y el que fallaba
    (``ΔmaxDD −4.30 pp``) no aparecía en ningún lado, así que el operador no tenía con
    qué entender el rechazo. Es la forma de la **159** un nivel más abajo.

    Función **pura** y devuelve texto en vez de imprimir, por el mismo motivo que
    ``etiqueta_sanity`` en la 159: así se testea directo en vez de reconstruir el
    contexto entero de un ``_report``. Los umbrales salen de las constantes de este
    módulo, no de literales en el texto — si alguien mueve el umbral, el mensaje se
    mueve con él.
    """
    d_cagr = sanity["oracle_vs_random_cagr"]
    d_dd = sanity["oracle_vs_random_dd"]
    ok_cagr = d_cagr >= SANITY_ORACLE_VS_RANDOM_CAGR
    ok_dd = d_dd <= -SANITY_ORACLE_VS_RANDOM_DD
    return (
        f"[{'OK' if ok_cagr else 'FALLA'}] oráculo vs control igualado — "
        f"ΔCAGR ≥ +{100 * SANITY_ORACLE_VS_RANDOM_CAGR:.2f} pp ({100 * d_cagr:+.2f})",
        f"[{'OK' if ok_dd else 'FALLA'}] oráculo vs control igualado — "
        f"ΔmaxDD ≤ −{100 * SANITY_ORACLE_VS_RANDOM_DD:.2f} pp ({100 * d_dd:+.2f})",
    )


def consistency_across_mults(summaries: dict) -> tuple[int, dict[float, float]]:
    """C6 — en cuántos múltiplos ``close`` no rinde menos que ``touch``."""
    deltas = {
        m: summaries[arm_name("close", m)]["cagr"] - summaries[arm_name("touch", m)]["cagr"] for m in MULTS
    }
    return sum(1 for d in deltas.values() if d >= 0.0), deltas
