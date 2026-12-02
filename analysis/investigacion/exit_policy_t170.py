"""Lo que ``scripts/run_exit_policy_t170.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_exit_policy_t170 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

from analysis.harness_config import LIVE_HARD_STOP_ENABLED, LIVE_STOP_MULT, LIVE_TRAIL_MULT
from analysis.investigacion.stop_cal_replay_t26 import NO_STOP, RANDOM_KEEP_PROB
from analysis.investigacion.stop_value_t37 import arm_name

# ── Los dos brazos del gate (CONGELADOS — §3 del pre-registro) ───────────────
# Se eligen por PROCEDENCIA, no por su número: uno es lo que corre hoy en la cuenta 2 y
# el otro es lo que tenía evidencia antes del 2026-08-27. No se agrega, saca ni re-nombra
# ninguno después de congelar.
#
# **La celda de la política se DERIVA de los espejos, no se clava** (regla de la tarea 134,
# y el guard me cazó clavándola). Acá decía `(NO_STOP, 2.0)`, que hoy es correcto y habría
# quedado viejo exactamente como el rótulo que la **169** acaba de arreglar: si Chapa mueve
# la política, el brazo la sigue, y `test_los_espejos_siguen_al_settings_VIVO` (tarea 130)
# mantiene los espejos honestos contra el `settings.json`.
POLICY_CELL = ((LIVE_STOP_MULT if LIVE_HARD_STOP_ENABLED else NO_STOP), LIVE_TRAIL_MULT)


CHALLENGER_CELL = (2.0, 2.0)  # `s2.0_t2.0` — la que tenía evidencia antes del 2026-08-27


POLICY_ARM = arm_name(*POLICY_CELL)


# ── Umbrales (CONGELADOS — son los del T37, sin tocar uno) ───────────────────
D1_MIN_DCAGR_OOS = 0.0100  # ≥ +1.00 pp


D2_MIN_FOLDS = 4  # de 5


D3_TAIL_TOL_PTS = 2.00  # Δ(peor) y Δ(p1) ≥ −2.00 pp


D5_DD_TOL = 0.0100  # maxDD ≤ vivo +1.00 pp


BOOT_BLOCK = 20


BOOT_RESAMPLES = 2000


BOOT_SEED = 12345


def arm_fingerprint(kw: dict) -> str:
    """Huella de **lo que el brazo computa**, para que entre en la clave de cache.

    El tag de las simulaciones identificaba al brazo por **nombre**, y eso tiene un
    agujero en el que me caí: al corregir sobre qué celda se montan los brazos de sanity
    (el `stop_filter` sólo gatea el stop duro, así que montados sobre el stop **apagado**
    eran un no-op), el nombre siguió siendo `ORACULO_STOP` y la corrida **reusó el
    resultado viejo del cache** — salió `ΔCAGR +0.00` y la corrida quedó inválida por un
    brazo que ya estaba arreglado.

    Es textual lo que el T37 dice de su propio tag: *«un cache que sobrevive a un cambio de
    config es un bug de reproducibilidad, no una optimización»*. Acá la clave pasa a
    incluir los multiplicadores, los modos y **qué filtro** se le puso.
    """
    a = kw["atr_p"]
    sf = kw.get("stop_filter")
    if sf is None:
        sf_id = "-"
    else:
        # El closure de `random_stop_filter` no expone su tasa, así que se agrega explícita:
        # dos controles con distinta `keep_prob` son dos cómputos distintos.
        sf_id = getattr(sf, "__qualname__", type(sf).__name__).split(".")[0]
        if sf_id == "random_stop_filter":
            sf_id += f"@{RANDOM_KEEP_PROB}"
    return (
        f"s{a.stop_mult:g}|t{a.trail_mult:g}|{kw['eval_mode']}|{kw['fill_mode']}"
        f"|g{int(kw['live_gates'])}|{sf_id}"
    )
