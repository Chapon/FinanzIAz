"""Lo que ``scripts/run_stop_cal_replay_t26.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_stop_cal_replay_t26 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import hashlib

from analysis.exit_replay import Bar
from analysis.portfolio_sim import PortfolioResult
from analysis.risk_sizing import cagr, sharpe_annual

NO_STOP = 1e9  # stop_mult que nunca dispara ("sin barrera de abajo")


ORACLE_HORIZON = 20  # ruedas de look-ahead (el horizonte de la evidencia viva)


RANDOM_KEEP_PROB = 0.463


RANDOM_KEEP_SEED = 20260813


def _oracle_stop_filter(bars: list[Bar], i: int, ticker: str = "") -> bool:
    """El stop duro dispara **sólo si la caída era real**: ``close[i+20] < close[i]``.

    Mira el futuro a propósito — es el contrafactual exacto de la evidencia viva
    (los nombres que el stop corta rebotan +6,81% a 20 ruedas). Cuando no hay
    barra ``i+20`` (final de la serie) **se permite el stop**, o sea que el brazo
    cae al comportamiento del baseline en vez de inventar una ventaja.

    ``ticker`` entra por la firma común de ``StopFilter`` (tarea 164) y **no se usa**:
    este brazo decide con el futuro del propio frame, que ya es por ticker.
    """
    j = i + ORACLE_HORIZON
    if j >= len(bars):
        return True
    return bars[j][4] < bars[i][4]


def random_stop_filter(keep_prob: float, seed: int = RANDOM_KEEP_SEED):
    """Supresión **aleatoria** de stops con tasa ``keep_prob`` — control post-hoc.

    NO es un brazo del pre-registro y no decide nada: existe sólo para separar dos
    cosas que el oráculo mezcla. El oráculo suprime stops *y* elige cuáles; este
    control suprime la misma proporción **sin elegir**. Si el oráculo no le gana,
    entonces el harness responde al **número** de stops y no a su **calidad**, y el
    sanity §5.5 no podía pasar por construcción.

    **El sorteo es una función pura de (semilla, ticker, fecha) — tarea 164.** Hasta el
    2026-09-10 la clave era ``(semilla, fecha, índice de barra)``, y eso rompía el control
    por los dos lados:

    * **el índice se mueve con la ventana.** Cualquier refresh que corra el ``start`` del
      cohorte desplaza todos los índices ⇒ el control se **re-sortea entero**. Medido
      sobre un frame de 200 ruedas recortándole 24 de la cabeza: **el 51% de las
      decisiones se da vuelta para las MISMAS fechas** (90 de 176). Consecuencia real: el
      ``ΔmaxDD`` del oráculo contra este control pasó de **−15.19 pp** (T26b) y
      **−17.59 pp** (T37) a **−4.30 pp**, y con eso el sanity ``oracle_quality_ok`` dejó
      inválidas dos corridas con veredicto publicado (T37 y T47).
    * **sin el ticker, era una moneda por fecha.** Dos tickers cualesquiera con la misma
      fecha recibían la **misma** decisión (medido: 176 de 176), así que el control
      suprimía stops en bloque el mismo día en toda la cartera. Eso no es *«suprimir la
      misma proporción sin elegir»*: es elegir por fecha, y le infla la varianza del
      drawdown, que es justo la métrica con la que se lo compara.

    Sigue siendo determinista y sin ``hash()`` de Python (que está salteado por proceso).
    El ``ticker`` es **obligatorio**: con la cadena vacía el sorteo volvería a ser común a
    toda la cartera, o sea el defecto de nuevo pero en silencio.
    """

    def _f(bars: list[Bar], i: int, ticker: str = "") -> bool:
        if not ticker:
            raise ValueError(
                "random_stop_filter necesita el ticker: sin él el sorteo es el mismo para "
                "toda la cartera en cada fecha (tarea 164). Pasalo vía "
                "replay_cycle(..., ticker=...)."
            )
        raw = f"{seed}|{ticker}|{bars[i][0]}".encode()
        u = int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "big")
        return (u / 2**64) < keep_prob

    return _f


def _exit_mix(res: PortfolioResult) -> dict[str, float]:
    """Fracción de trades por familia de salida (un trade puede tener 2 tramos)."""
    if not res.trades:
        return {}
    fams = ("atr_stop", "atr_trail", "atr_tp", "signal", "time_stop", "cap_reached")
    out: dict[str, float] = {}
    for f in fams:
        out[f] = sum(1 for t in res.trades if f in (t.exit_reason or "")) / len(res.trades)
    return out


def _p5_trade(res: PortfolioResult) -> float:
    rets = sorted(t.ret for t in res.trades)
    if not rets:
        return 0.0
    return rets[int(0.05 * len(rets))]


def _accounting_ok(res: PortfolioResult) -> bool:
    if not res.equity_curve or res.final_equity <= 0:
        return True
    dev = abs(res.equity_curve[-1][1] - res.final_equity) / res.final_equity
    return dev <= 1e-6


def summarise(res: PortfolioResult) -> dict:
    mix = _exit_mix(res)
    return {
        "cagr": cagr(res.equity_curve),
        "sharpe": sharpe_annual(res.equity_curve),
        "max_dd": res.max_dd,
        "p5_trade": _p5_trade(res),
        "n_taken": res.n_taken,
        "n_offered": res.n_offered,
        "exposure": res.exposure_share,
        "stop_share": mix.get("atr_stop", 0.0),
        "exit_mix": mix,
        "total_return_pts": res.total_return_pts,
        "accounting_ok": _accounting_ok(res),
    }


def _f(x, w=8, p=2, suf=""):
    if x is None:
        return f"{'—':>{w}}"
    return f"{x * (100 if suf == '%' else 1):>{w - len(suf)}.{p}f}{suf}"
