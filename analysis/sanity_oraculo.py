"""Tarea 479 — el sanity «oráculo contra control» v2, en un solo lugar.

Pre-registro: ``docs/sanity_oraculo_v2_prereg_t479_2026-12-01.md`` (``3042445``), congelado
antes de la primera corrida que lo usara.

**Qué reemplaza.** Los runners de salida (T26b, T34, T37, T47, T170, T477, T219) validan su
instrumento comparando un **oráculo** (deja disparar una salida sólo si el futuro le da la razón)
contra un **control** que suprime salidas al azar, para separar *cuántas* se suprimen de
*cuáles*. La 478 (``docs/oraculo_sanity_t478_2026-11-27.md``) encontró dos defectos en ese
control, y los dos están en cómo se lo usaba, no en el sorteo:

* **no estaba igualado.** La tasa (``RANDOM_KEEP_PROB = 0,463``) es **por consulta**, y un stop
  suprimido se vuelve a consultar en las ruedas siguientes: el 46,3% por consulta termina dejando
  ~65% de las salidas por stop de la base, contra ~50% del oráculo. La comparación mezclaba
  calidad con cantidad, que es justo lo que el control existía para separar.
* **era un sorteo.** Contra 21 sorteos, el ΔmaxDD del oráculo va del p10 al p90 en 5 a 11 pp, y
  el sanity pasaba entre 10 y 17 de cada 21 según el marco.

**El v2:** la ``keep_prob`` del mismo sorteo se **calibra en cada corrida** para que la fracción
de salidas filtradas del control iguale la del oráculo, y el oráculo se compara contra la
**mediana** de 21 sorteos, con los umbrales de cada runner sin tocar. Todo test de salida nuevo
usa esto; los runners publicados siguen imprimiendo su v1 para reproducir, y su validez la relee
``scripts/releer_validez_t479.py``.

Puro: no corre simulaciones por su cuenta. El que llama pasa ``correr(filtro) -> Corrida``, así
que sirve para el filtro de stops (``stop_filter``) y para el de salidas por señal
(``senal_filter``) por igual.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

# ── Constantes del pre-registro (§1 y §2) ────────────────────────────────────

SORTEOS = 21
SEMILLAS_SORTEO: tuple[int, ...] = tuple(range(1, SORTEOS + 1))
SEMILLAS_CALIBRACION: tuple[int, ...] = tuple(range(1001, 1008))
PASOS_CALIBRACION = 10
TOLERANCIA_RAZON = 0.04

FAMILIA_STOP = "atr_stop"
FAMILIA_SENAL = "signal"

PASA = "PASA"
FALLA = "FALLA"
SIN_CALIBRAR = "SIN CALIBRAR"


@dataclass(frozen=True)
class Umbrales:
    """Los del runner, en **fracción** (``0.015`` = 1,50 pp), como sus constantes ``SANITY_*``.

    ``caida`` va en positivo: el oráculo tiene que quedar ``caida`` **por debajo** de la mediana
    de los controles. ``None`` = el runner no tiene pata de caída (la T219).
    """

    cagr: float
    caida: float | None


@dataclass(frozen=True)
class Corrida:
    """Lo que el sanity necesita de un brazo."""

    cagr: float
    max_dd: float
    fraccion: float  # de trades que salieron por la familia que el filtro gatea


def fraccion_de_salidas(trades: Sequence[Any], familia: str) -> float:
    """Fracción de trades cuya salida es de ``familia`` — la tasa de la T26 y de la T219.

    Misma cuenta que ``_exit_mix`` (T26) y ``tasa_salida_senal`` (T219): un trade cuenta si la
    familia aparece en su ``exit_reason``.
    """
    if not trades:
        return 0.0
    return sum(1 for t in trades if familia in (t.exit_reason or "")) / len(trades)


def corrida_de(res: Any, familia: str) -> Corrida:
    """``Corrida`` desde un ``PortfolioResult``, con las mismas métricas que ``summarise`` (T26)."""
    from analysis.risk_sizing import cagr

    return Corrida(
        cagr=cagr(res.equity_curve), max_dd=res.max_dd, fraccion=fraccion_de_salidas(res.trades, familia)
    )


# ── §1 — la calibración ──────────────────────────────────────────────────────


def calibrar_keep_prob(
    fraccion_del_control: Callable[[float, int], float],
    objetivo: float,
    *,
    semillas: Sequence[int] = SEMILLAS_CALIBRACION,
    pasos: int = PASOS_CALIBRACION,
) -> tuple[float, list[dict[str, float]]]:
    """La ``keep_prob`` cuya fracción de salidas (media de ``semillas``) iguala ``objetivo``.

    Bisección en [0, 1]: la fracción crece con la ``keep_prob`` (más consultas dejan disparar) y
    en 0 no dispara ninguna. Devuelve el punto medio del último intervalo y la historia de pasos.
    Con las mismas semillas en cada paso, la función es determinista en la ``keep_prob``.
    """
    if not semillas:
        raise ValueError("la calibración necesita al menos un sorteo")
    lo, hi = 0.0, 1.0
    historia: list[dict[str, float]] = []
    for _ in range(pasos):
        mid = (lo + hi) / 2.0
        f = statistics.fmean(fraccion_del_control(mid, s) for s in semillas)
        historia.append({"keep_prob": mid, "fraccion": f})
        if f < objetivo:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0, historia


# ── §3 — la regla ────────────────────────────────────────────────────────────


def _q(xs: Sequence[float], q: float) -> float:
    """Percentil por rango más cercano (la convención de la 478)."""
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def evaluar_v1(oraculo: Corrida, control: Corrida, umbrales: Umbrales) -> dict[str, Any]:
    """El sanity viejo: el oráculo contra **un** sorteo. Se conserva para comparar."""
    d_cagr = oraculo.cagr - control.cagr
    d_dd = oraculo.max_dd - control.max_dd
    pata_cagr = d_cagr >= umbrales.cagr
    pata_caida = True if umbrales.caida is None else d_dd <= -umbrales.caida
    return {
        "d_cagr": d_cagr,
        "d_dd": d_dd,
        "pata_cagr": pata_cagr,
        "pata_caida": pata_caida,
        "pasa": pata_cagr and pata_caida,
    }


def evaluar_v2(
    base: Corrida,
    oraculo: Corrida,
    controles: Sequence[Corrida],
    umbrales: Umbrales,
    *,
    tolerancia: float = TOLERANCIA_RAZON,
) -> dict[str, Any]:
    """El oráculo contra la **mediana** de los controles, si el control quedó igualado.

    ``base`` es la misma celda sin filtro: la razón de cada brazo es su fracción de salidas sobre
    la de la base. El control quedó igualado si la razón **mediana** de los controles está a
    ≤ ``tolerancia`` de la del oráculo; si no, el estado es ``SIN CALIBRAR`` y el sanity no
    certifica aunque las patas pasen.
    """
    if not controles:
        raise ValueError("el v2 necesita sorteos del control")
    if base.fraccion > 0:
        razon_oraculo = oraculo.fraccion / base.fraccion
        razon_control = statistics.median(c.fraccion for c in controles) / base.fraccion
        igualado = abs(razon_control - razon_oraculo) <= tolerancia
    else:  # sin salidas de la familia en la base no hay nada que igualar
        razon_oraculo = razon_control = math.nan
        igualado = False
    med_cagr = statistics.median(c.cagr for c in controles)
    med_dd = statistics.median(c.max_dd for c in controles)
    d_cagr = oraculo.cagr - med_cagr
    d_dd = oraculo.max_dd - med_dd
    pata_cagr = d_cagr >= umbrales.cagr
    pata_caida = True if umbrales.caida is None else d_dd <= -umbrales.caida
    pasa = bool(igualado and pata_cagr and pata_caida)
    estado = PASA if pasa else (SIN_CALIBRAR if not igualado else FALLA)
    por_sorteo = [evaluar_v1(oraculo, c, umbrales) for c in controles]
    dc = [v["d_cagr"] for v in por_sorteo]
    dd = [v["d_dd"] for v in por_sorteo]
    return {
        "estado": estado,
        "pasa": pasa,
        "igualado": igualado,
        "razon_oraculo": razon_oraculo,
        "razon_control_mediana": razon_control,
        "mediana_cagr_control": med_cagr,
        "mediana_dd_control": med_dd,
        "d_cagr": d_cagr,
        "d_dd": d_dd,
        "pata_cagr": pata_cagr,
        "pata_caida": pata_caida,
        # Descriptivo (§3): no decide.
        "sorteos": len(controles),
        "oraculo_supera_en_cagr": sum(1 for c in controles if oraculo.cagr > c.cagr),
        "oraculo_debajo_en_caida": sum(1 for c in controles if oraculo.max_dd < c.max_dd),
        "d_cagr_p10_p90": (_q(dc, 0.1), _q(dc, 0.9)),
        "d_dd_p10_p90": (_q(dd, 0.1), _q(dd, 0.9)),
        "v1_pasaria_en": sum(1 for v in por_sorteo if v["pasa"]),
    }


# ── El circuito entero ───────────────────────────────────────────────────────


def correr_sanity_v2(
    correr: Callable[[Any], Corrida],
    oraculo_filtro: Any,
    control: Callable[[float, int], Any],
    umbrales: Umbrales,
    *,
    base: Corrida | None = None,
    oraculo: Corrida | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Base, oráculo, calibración y los 21 sorteos, con ``correr(filtro) -> Corrida``.

    ``correr(None)`` es la celda sin filtro. ``control(keep_prob, semilla)`` devuelve el filtro
    del control. ``base``/``oraculo`` se pueden pasar si el que llama ya los corrió.
    """
    say = log or (lambda _m: None)
    base = base if base is not None else correr(None)
    oraculo = oraculo if oraculo is not None else correr(oraculo_filtro)
    say(f"    oráculo: fracción {oraculo.fraccion:.4f} (base {base.fraccion:.4f}) — calibrando el control…")
    keep, historia = calibrar_keep_prob(lambda p, s: correr(control(p, s)).fraccion, oraculo.fraccion)
    say(f"    keep_prob calibrada {keep:.4f} — corriendo {SORTEOS} sorteos…")
    controles = [correr(control(keep, s)) for s in SEMILLAS_SORTEO]
    out = evaluar_v2(base, oraculo, controles, umbrales)
    out.update(
        keep_prob=keep,
        calibracion=historia,
        base=asdict(base),
        oraculo=asdict(oraculo),
        controles=[asdict(c) for c in controles],
    )
    return out
