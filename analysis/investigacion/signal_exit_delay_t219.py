"""Lo que ``scripts/run_signal_exit_delay_t219.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_signal_exit_delay_t219 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import hashlib
from typing import Any

from analysis.harness_config import (
    COSTO_HARNESS,
    LIVE_SIGNAL_SELL_BYPASS_SCORE,
    LIVE_TRAIL_MULT,
    costo_del_runner,
)
from analysis.investigacion.stop_cal_replay_t26 import NO_STOP
from analysis.investigacion.stop_value_t37 import EVAL_MODE, FILL_MODE, LIVE_GATES
from analysis.portfolio_sim import simulate_portfolio
from analysis.scaleout_replay import AtrParams, ScaleOutParams
from analysis.walkforward_power import regime_for_date

# ── Brazos (CONGELADOS — §3 del pre-registro) ────────────────────────────────
#
# Los cuatro del gate mueven UNA perilla: `min_age_bdays`. `bypass_score` queda fijo en
# 0.25 en todos — mover dos a la vez haría indecidible cuál movió el resultado.
BASELINE = "age3"  # la política viva


_EDADES = {"age3": 3, "age5": 5, "age10": 10, "age20": 20}


# Referencia, NO desafiante: la re-corrida de C_A4 en ESTA población, para saber cuánto
# del +0,54 de la T7 hay disponible acá (126 tickers x 10 slots contra 41 x 5).
REFERENCIA = "C_A4_repl"


ORACULO = "ORACULO_SALIDA"


AZAR = "AZAR_MISMA_TASA"


ORACLE_HORIZON = 20  # mismas ruedas de look-ahead que el oráculo de la T26


AZAR_SEED = 20260922


# ── El sanity que CAZÓ el bug de esta tarea (enmienda 2 del pre-registro) ────
#
# El baseline `age3` es, por construcción, el mismo brazo que la **T170** publicó como
# `soff_t2.0` sobre esta MISMA población: misma config viva, mismos 126 tickers, misma
# ventana, `ScaleOutParams()` por default (que es `min_age_bdays=3`). Así que tiene que
# reproducir su número **publicado**.
#
# No es decorativo. La primera corrida de esta tarea puso `stop_mult=0.0` creyendo que era
# "stop apagado" —es `NO_STOP=1e9`— y `0.0` pone el stop en el precio de entrada: salió con
# 8.838 trades, tenencia 1,6 días y CAGR −17,9% en TODOS los brazos. Los Δ entre brazos
# seguían pareciendo razonables y la curva seguía siendo monótona: **el veredicto habría
# salido sin que nada lo marcara**. Lo cazó comparar contra un número ya publicado.
#
# Es la referencia correcta justamente porque es EXTERNA a esta corrida — no sale de la
# misma población que se está chequeando, que es el defecto de las tareas 101 y 110.
T170_BASELINE_CAGR = 0.0878  # `soff_t2.0` en docs/exit_policy_t170_2026-09-10.md §1


T170_BASELINE_SHARPE = 0.55


T170_BASELINE_TAKEN = 2531


REPRO_TOL_CAGR = 0.005  # 0,5 pp — holgura para redondeo del doc publicado


REPRO_TOL_SHARPE = 0.05


REPRO_TOL_TAKEN = 0.02  # 2% de los tomados


def _oraculo_salida(bars, i: int, ticker: str = "") -> bool:
    """Deja vender **sólo si vender era lo correcto**: ``close[i+20] < close[i]``.

    Mira el futuro a propósito. Es el contrafactual de la pregunta: si el harness no
    distingue una salida por señal buena de una mala, el Δ de los brazos del gate no
    significa nada y el §5.1 del pre-registro invalida la corrida.

    Cuando no hay barra ``i+20`` **se permite vender**, o sea que el brazo cae al
    comportamiento del baseline en vez de inventar una ventaja — la misma decisión que
    tomó el oráculo de la T26.
    """
    j = i + ORACLE_HORIZON
    if j >= len(bars):
        return True
    return bars[j][4] < bars[i][4]


def azar_misma_tasa(keep_prob: float, seed: int = AZAR_SEED):
    """Supresión **aleatoria** de salidas por señal, a tasa ``keep_prob``.

    Separa dos cosas que el oráculo mezcla: suprimir salidas *y* elegir cuáles. Si el
    oráculo no le gana a esto, el harness responde al **número** de salidas y no a su
    **calidad**, y el sanity no podía pasar por construcción.

    **El sorteo es función pura de (semilla, ticker, fecha), no del índice de barra** —
    la lección de la tarea 164: con el índice, cualquier refresh que corra el `start` del
    cohorte re-sortea el control entero (51% de las decisiones se daban vuelta para las
    MISMAS fechas), y eso dejó inválidas dos corridas con veredicto publicado.
    """

    def _f(bars, i: int, ticker: str = "") -> bool:
        if not ticker:
            raise ValueError(
                "azar_misma_tasa necesita el ticker: sin él el sorteo es el mismo para toda "
                "la cartera en cada fecha (tarea 164). Pasalo vía replay_cycle(..., ticker=...)."
            )
        raw = f"{seed}|{ticker}|{bars[i][0]}".encode()
        u = int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "big")
        return (u / 2**64) < keep_prob

    return _f


def _so_params(brazo: str) -> ScaleOutParams:
    """`ScaleOutParams` del brazo. Los sanity corren con la config del BASELINE."""
    if brazo == REFERENCIA:
        return ScaleOutParams(
            sell_fraction=0.0, min_age_bdays=_EDADES[BASELINE], bypass_score=LIVE_SIGNAL_SELL_BYPASS_SCORE
        )
    edad = _EDADES.get(brazo, _EDADES[BASELINE])
    return ScaleOutParams(sell_fraction=1.0, min_age_bdays=edad, bypass_score=LIVE_SIGNAL_SELL_BYPASS_SCORE)


def _common_kwargs(args) -> dict[str, Any]:
    """Config viva, igual para todos los brazos (§2 del pre-registro)."""
    return {
        "max_positions": args.max_positions,
        "initial_capital": args.capital,
        "cap_days": args.cap_days,
        # Barreras de la política viva tras la T37/T53, que la T170 re-decidió NO MOVER:
        # hard stop APAGADO, trailing 2.0, TP 4.0.
        #
        # **`NO_STOP` (=1e9) y NO `0.0`.** La primera versión de esto puso `stop_mult=0.0`
        # creyendo que era "apagado", y `0.0` pone el stop EN EL PRECIO DE ENTRADA: dispara
        # ante cualquier baja. La corrida salió con 8.838 trades, tenencia 1,6 días y CAGR
        # −17,9% en TODOS los brazos, contra el +8,78% que la T170 publicó sobre esta misma
        # población. Lo cazó comparar el baseline contra un veredicto ya publicado, no leer
        # el código. `trail_mult` va SIEMPRE explícito: en `None` el trailing sigue al stop,
        # que es el acople que la T7 rompió a propósito.
        "atr_p": AtrParams(stop_mult=NO_STOP, trail_mult=LIVE_TRAIL_MULT, tp_mult=4.0),
        # Tarea 469: `--costo` elige el costo; sin la opción (todos los runners que importan
        # esto), el del harness, así que nada publicado cambia.
        "costs": costo_del_runner(getattr(args, "costo", COSTO_HARNESS)),
        "eval_mode": EVAL_MODE,
        "fill_mode": FILL_MODE,
        "live_gates": LIVE_GATES,
        "regime_of": regime_for_date,
    }


def correr_brazo(brazo: str, entries, bars_by, sigs_by, common: dict, *, keep_prob: float | None = None):
    """Una corrida. Los sanity van por ``senal_filter``; los del gate, por la perilla."""
    kw = dict(common)
    kw["so_params"] = _so_params(brazo)
    if brazo == ORACULO:
        kw["senal_filter"] = _oraculo_salida
    elif brazo == AZAR:
        if keep_prob is None:
            raise ValueError("el brazo de azar necesita la tasa medida del oráculo")
        kw["senal_filter"] = azar_misma_tasa(keep_prob)
    return simulate_portfolio(entries, bars_by, sigs_by, **kw)


def reproduce_t170(base: dict, ancla: tuple[float, float, int] | None = None) -> dict:
    """¿El baseline reproduce el `soff_t2.0` que la T170 publicó? Ver el comentario de
    ``T170_BASELINE_CAGR``: es una referencia **externa** a esta corrida. ``ancla`` (tarea 469)
    es la de otro costo (``ancla_del_costo``); sin ella, la de la T170."""
    cagr0, sharpe0, taken0 = ancla or (T170_BASELINE_CAGR, T170_BASELINE_SHARPE, T170_BASELINE_TAKEN)
    d_cagr = base["cagr"] - cagr0
    d_sharpe = base["sharpe"] - sharpe0
    d_taken = (base["n_taken"] - taken0) / taken0
    ok = (
        abs(d_cagr) <= REPRO_TOL_CAGR
        and abs(d_sharpe) <= REPRO_TOL_SHARPE
        and abs(d_taken) <= REPRO_TOL_TAKEN
    )
    return {
        "cagr": base["cagr"],
        "cagr_t170": cagr0,
        "d_cagr_pp": d_cagr * 100.0,
        "sharpe": base["sharpe"],
        "sharpe_t170": sharpe0,
        "d_sharpe": d_sharpe,
        "n_taken": base["n_taken"],
        "n_taken_t170": taken0,
        "d_taken_pct": d_taken * 100.0,
        "OK": bool(ok),
    }


def _f(x, w=9, p=2, suf="") -> str:
    return f"{x:>{w}.{p}f}{suf}" if isinstance(x, (int, float)) else f"{x!s:>{w}}{suf}"
