"""Las caídas de una curva de equity, episodio por episodio, y D3 (tarea 485).

La caída máxima (D1) de un backtest sobre el cohorte del harness es, casi siempre, **un solo
episodio**: el crash de 2020 es el valle de la caída máxima en 119 de los 120 brazos de los
tests de salida publicados que midió la 485 (`docs/caida_un_episodio_t485_2026-12-02.md`).
**D3**, la media de las profundidades de los tres episodios más hondos, es la medida que la 485
eligió antes de calcular para que un criterio de caída no cuelgue de uno: en ese cohorte junta
2020, 2022 y 2018Q4. Desde la 485, un pre-registro nuevo con criterio de caída lleva D3 como
co-criterio, con la misma tolerancia (skill `backtest-replay-harness`).
"""

from __future__ import annotations

K_PEORES = 3  # D3: la media de las tres caídas más hondas (pre-registro de la 485, §3)


def episodios(curva: list[tuple[str, float]]) -> list[tuple[float, str, str]]:
    """``(profundidad, pico, valle)`` de cada episodio de caída, del más hondo al menos hondo.

    Un episodio va de un máximo al primer punto que lo **supera** (igualarlo no lo cierra); si
    la curva no lo vuelve a superar, llega al final. La profundidad es (pico − mínimo) / pico, y
    los episodios son disjuntos por construcción. El más hondo es la caída máxima de la curva.
    """
    out: list[tuple[float, str, str]] = []
    pico_v = pico_d = min_v = min_d = None
    for d, v in curva:
        if pico_v is None or v > pico_v:
            if pico_v is not None and min_v < pico_v:
                out.append(((pico_v - min_v) / pico_v, pico_d, min_d))
            pico_v, pico_d, min_v, min_d = v, d, v, d
        elif v < min_v:
            min_v, min_d = v, d
    if pico_v is not None and min_v < pico_v:
        out.append(((pico_v - min_v) / pico_v, pico_d, min_d))
    return sorted(out, key=lambda e: -e[0])


def caida_de_los_peores(curva: list[tuple[str, float]], k: int = K_PEORES) -> float:
    """La media de las profundidades de los ``k`` episodios más hondos (con menos, de los que haya).

    Con ``k = K_PEORES`` es **D3**.
    """
    top = [e[0] for e in episodios(curva)[:k]]
    return sum(top) / len(top) if top else 0.0
