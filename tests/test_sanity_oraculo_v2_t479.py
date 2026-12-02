"""Tarea 479 — el sanity «oráculo contra control» v2 (``analysis/sanity_oraculo.py``).

Pre-registro: ``docs/sanity_oraculo_v2_prereg_t479_2026-12-01.md``. Fija tres cosas:

1. **La igualación de tasa, sobre el mecanismo real.** En ``replay_cycle`` un stop suprimido se
   vuelve a consultar en la rueda siguiente, así que una ``keep_prob`` por consulta deja pasar
   **más** salidas que esa proporción: es el defecto que la 478 midió (0,463 por consulta → ~65%
   de las salidas). La calibración tiene que encontrar la tasa que iguala la fracción, y la
   referencia es **externa**: la solución cerrada de ``media_k(1 − (1 − p)^k)``, no la misma
   población que se calibra.
2. **La regla de sorteos**, con los dos casos donde el sanity viejo (un sorteo) y el nuevo (la
   mediana de 21) dan distinto: el sorteo del lado malo (la 477) y el del lado bueno.
3. **El guard:** un script que arme el control aleatorio pasa por el v2, salvo los que ya lo
   usaban con un sorteo y se releen con ``scripts/releer_validez_t479.py``.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

import analysis.sanity_oraculo as so
from analysis.exit_replay import AtrParams
from analysis.scaleout_replay import CostModel, ScaleOutParams, replay_cycle
from scripts.run_stop_cal_replay_t26 import NO_STOP, RANDOM_KEEP_PROB, random_stop_filter
from tests.fuente_de_runner import leer

_REPO = Path(__file__).resolve().parent.parent


# ── 1. La igualación de tasa, sobre replay_cycle ─────────────────────────────


def _bars(closes: list[float], spread: float = 1.0) -> list[tuple]:
    """Rango constante ``2*spread`` ⇒ ATR ≈ 2: con stop 2,0 el nivel queda en ~96."""
    return [
        (f"2021-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", c, c + spread, c - spread, c)
        for i, c in enumerate(closes)
    ]


_LARGOS = tuple(range(1, 9))  # ruedas seguidas debajo del stop, 1 a 8
_MUNDO = {
    f"T{j:03d}": _bars([100.0] * 25 + [95.0] * _LARGOS[j % len(_LARGOS)] + [100.0] * 10) for j in range(240)
}
# Sin trailing ni TP: la única salida de la barrera de abajo es el stop, y si se lo suprime todas
# las ruedas que el precio sigue debajo, el ciclo llega al final sin dispararlo.
_ATR = AtrParams(stop_mult=2.0, tp_mult=NO_STOP, trail_mult=NO_STOP)


def _fraccion_stop(keep: float, semilla: int) -> float:
    n = stop = 0
    for t, bars in _MUNDO.items():
        r = replay_cycle(
            bars,
            24,
            {},
            params=ScaleOutParams(),
            atr_p=_ATR,
            cap_days=250,
            costs=CostModel(),
            stop_filter=random_stop_filter(keep, seed=semilla),
            ticker=t,
        )
        n += 1
        stop += "atr_stop" in r.exit_reasons
    return stop / n


def _esperada(p: float) -> float:
    """La fracción de ciclos que terminan en stop, en esperanza: con ``k`` consultas, 1 − (1 − p)^k."""
    return sum(1 - (1 - p) ** k for k in _LARGOS) / len(_LARGOS)


def _raiz(objetivo: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _esperada(mid) < objetivo else (lo, mid)
    return (lo + hi) / 2


def test_sin_filtro_todos_los_ciclos_salen_por_stop():
    """Contraprueba del mundo: si el stop no dispara sin filtro, el resto no mide nada."""
    assert _fraccion_stop(1.0, 1) == 1.0


def test_la_tasa_por_consulta_NO_es_la_fraccion_de_salidas():
    """El defecto que la 478 midió en la población real, reproducido en el mecanismo: el 46,3% por
    consulta deja pasar mucho más que el 46,3% de los stops, porque un stop suprimido se vuelve a
    consultar mientras el precio siga debajo."""
    f = sum(_fraccion_stop(RANDOM_KEEP_PROB, s) for s in (1, 2, 3)) / 3
    assert f > RANDOM_KEEP_PROB + 0.25, f
    assert f == pytest.approx(_esperada(RANDOM_KEEP_PROB), abs=0.04)


def test_la_calibracion_encuentra_la_tasa_que_iguala_la_fraccion():
    """El objetivo es el 46,3% de las **salidas**. La tasa por consulta que lo da sale de la
    fórmula cerrada (~0,14), y la calibración tiene que caer ahí, no en 0,463."""
    objetivo = RANDOM_KEEP_PROB
    keep, historia = so.calibrar_keep_prob(_fraccion_stop, objetivo)
    assert len(historia) == so.PASOS_CALIBRACION
    assert keep == pytest.approx(_raiz(objetivo), abs=0.03)
    assert keep < RANDOM_KEEP_PROB / 2
    # Y con los sorteos de EVALUACIÓN (otras semillas), la fracción mediana queda igualada.
    fr = sorted(_fraccion_stop(keep, s) for s in so.SEMILLAS_SORTEO)
    assert abs(fr[len(fr) // 2] - objetivo) <= so.TOLERANCIA_RAZON


def test_la_calibracion_es_biseccion_sobre_la_media_de_los_sorteos():
    vistos: list[tuple[float, int]] = []

    def f(p: float, s: int) -> float:
        vistos.append((p, s))
        return p  # fracción = tasa: la raíz es el objetivo

    keep, historia = so.calibrar_keep_prob(f, 0.3)
    assert keep == pytest.approx(0.3, abs=1.0 / 2**so.PASOS_CALIBRACION)
    assert {s for _, s in vistos} == set(so.SEMILLAS_CALIBRACION)
    assert len(vistos) == so.PASOS_CALIBRACION * len(so.SEMILLAS_CALIBRACION)
    assert historia[0]["keep_prob"] == 0.5


def test_las_semillas_de_calibracion_no_son_las_de_evaluacion():
    assert not set(so.SEMILLAS_CALIBRACION) & set(so.SEMILLAS_SORTEO)
    assert len(so.SEMILLAS_SORTEO) == so.SORTEOS == 21
    assert len(set(so.SEMILLAS_SORTEO)) == 21


# ── 2. La regla ──────────────────────────────────────────────────────────────

_STOP = so.Umbrales(cagr=0.015, caida=0.05)
_BASE = so.Corrida(cagr=0.09, max_dd=0.39, fraccion=0.20)
_ORACULO = so.Corrida(cagr=0.115, max_dd=0.32, fraccion=0.10)


def _controles(cagrs: list[float], dds: list[float], fraccion: float = 0.10) -> list[so.Corrida]:
    return [so.Corrida(cagr=c, max_dd=d, fraccion=fraccion) for c, d in zip(cagrs, dds, strict=True)]


def test_un_sorteo_del_lado_malo_tumba_el_v1_y_el_v2_pasa():
    """La forma de la 477: el control típico deja al oráculo 6 pp mejor en caída, pero el sorteo
    que tocó tuvo una caída buena (−3,5 pp) y el v1 lo declaró inválido."""
    dds = [0.38] * 20 + [0.355]
    ctl = _controles([0.09] * 21, dds)
    malo = ctl[-1]
    assert not so.evaluar_v1(_ORACULO, malo, _STOP)["pasa"]
    v2 = so.evaluar_v2(_BASE, _ORACULO, ctl, _STOP)
    assert v2["estado"] == so.PASA and v2["pasa"]
    assert v2["d_dd"] == pytest.approx(-0.06)
    assert v2["v1_pasaria_en"] == 20


def test_un_sorteo_del_lado_bueno_salva_el_v1_y_el_v2_falla():
    """Al revés: el control típico queda a 3 pp de caída del oráculo (no alcanza), y el sorteo que
    tocó tuvo una caída mala que hizo pasar al v1."""
    dds = [0.35] * 20 + [0.40]
    ctl = _controles([0.09] * 21, dds)
    assert so.evaluar_v1(_ORACULO, ctl[-1], _STOP)["pasa"]
    v2 = so.evaluar_v2(_BASE, _ORACULO, ctl, _STOP)
    assert v2["estado"] == so.FALLA and not v2["pasa"]
    assert v2["pata_cagr"] and not v2["pata_caida"]


def test_sin_igualar_la_tasa_el_v2_no_certifica_aunque_las_patas_pasen():
    """El control de la 478: deja 0,65 de razón contra 0,50 del oráculo. Las patas pasan con
    holgura, y aun así el sanity no certifica: la comparación mezcla calidad con cantidad."""
    ctl = _controles([0.08] * 21, [0.40] * 21, fraccion=0.13)
    v2 = so.evaluar_v2(_BASE, _ORACULO, ctl, _STOP)
    assert v2["pata_cagr"] and v2["pata_caida"]
    assert v2["razon_oraculo"] == pytest.approx(0.50)
    assert v2["razon_control_mediana"] == pytest.approx(0.65)
    assert v2["estado"] == so.SIN_CALIBRAR and not v2["pasa"]


def test_la_tolerancia_de_la_razon_es_la_del_pre_registro():
    adentro = _controles([0.08] * 21, [0.40] * 21, fraccion=0.10 + 0.039 * 0.20)
    afuera = _controles([0.08] * 21, [0.40] * 21, fraccion=0.10 + 0.041 * 0.20)
    assert so.evaluar_v2(_BASE, _ORACULO, adentro, _STOP)["igualado"]
    assert not so.evaluar_v2(_BASE, _ORACULO, afuera, _STOP)["igualado"]
    assert so.TOLERANCIA_RAZON == 0.04


def test_sin_pata_de_caida_decide_solo_el_cagr():
    """La T219: su sanity no tiene pata de caída, y el v2 no se la inventa."""
    senal = so.Umbrales(cagr=0.02, caida=None)
    ctl = _controles([0.09] * 21, [0.30] * 21)  # el control con MEJOR caída que el oráculo
    v2 = so.evaluar_v2(_BASE, _ORACULO, ctl, senal)
    assert v2["pata_caida"] and v2["pasa"]


def test_sin_salidas_de_la_familia_en_la_base_no_hay_igualacion():
    base = so.Corrida(cagr=0.09, max_dd=0.39, fraccion=0.0)
    v2 = so.evaluar_v2(base, _ORACULO, _controles([0.0] * 21, [0.5] * 21), _STOP)
    assert v2["estado"] == so.SIN_CALIBRAR and math.isnan(v2["razon_oraculo"])


def test_la_mediana_no_es_la_media():
    """Un sorteo extremo mueve la media y no la mediana: la regla es la mediana."""
    ctl = _controles([0.09] * 20 + [-0.50], [0.38] * 21)
    v2 = so.evaluar_v2(_BASE, _ORACULO, ctl, _STOP)
    assert v2["mediana_cagr_control"] == 0.09
    assert v2["d_cagr"] == pytest.approx(0.025)


def test_el_circuito_corre_base_oraculo_calibracion_y_21_sorteos_con_la_tasa_calibrada():
    llamadas: list = []

    def correr(filtro):
        llamadas.append(filtro)
        if filtro is None:
            return _BASE
        if filtro == "ORACULO":
            return _ORACULO
        _, p, _s = filtro
        return so.Corrida(cagr=0.08, max_dd=0.40, fraccion=0.20 * p)  # fracción ∝ tasa

    out = so.correr_sanity_v2(correr, "ORACULO", lambda p, s: ("CTL", p, s), _STOP)
    assert llamadas[0] is None and llamadas[1] == "ORACULO"
    evaluacion = llamadas[-so.SORTEOS :]
    assert [s for _, _, s in evaluacion] == list(so.SEMILLAS_SORTEO)
    assert {p for _, p, _ in evaluacion} == {out["keep_prob"]}
    assert out["keep_prob"] == pytest.approx(0.5, abs=1e-3)  # 0,20·p = 0,10 ⇒ p = 0,5
    assert out["estado"] == so.PASA
    assert len(llamadas) == 2 + so.PASOS_CALIBRACION * len(so.SEMILLAS_CALIBRACION) + so.SORTEOS


# ── 3. El guard ──────────────────────────────────────────────────────────────

# Los que ya armaban el control con un sorteo (la tasa fija de la T26 o, en la T219, la razón del
# oráculo usada como tasa por consulta). Siguen imprimiendo su v1 para reproducir lo publicado; su
# validez la da la relectura. Esta lista NO crece: un script nuevo arma el control con el v2.
_V1_HEREDADOS = frozenset(
    {
        "scripts/medir_oraculo_t478.py",
        "scripts/run_candidatas_t477.py",
        "scripts/run_exit_policy_t170.py",
        "scripts/run_signal_exit_delay_t219.py",
        "scripts/run_stop_cal_replay_t26.py",
        "scripts/run_stop_loosen_t34.py",
        "scripts/run_stop_price_replay_t26b.py",
        "scripts/run_stop_value_t37.py",
    }
)
_CONTROLES = frozenset({"RANDOM_KEEP_PROB", "random_stop_filter", "azar_misma_tasa"})


def usa_el_control(src: str) -> bool:
    """¿El código (no los docstrings ni los comentarios) nombra el control aleatorio?"""
    for nodo in ast.walk(ast.parse(src)):
        if isinstance(nodo, ast.Name) and nodo.id in _CONTROLES:
            return True
        if isinstance(nodo, ast.Attribute) and nodo.attr in _CONTROLES:
            return True
        if isinstance(nodo, ast.alias) and nodo.name in _CONTROLES:
            return True
        if isinstance(nodo, ast.FunctionDef) and nodo.name in _CONTROLES:
            return True
    return False


def pasa_por_el_v2(src: str) -> bool:
    for nodo in ast.walk(ast.parse(src)):
        if isinstance(nodo, ast.ImportFrom) and nodo.module == "analysis.sanity_oraculo":
            return True
        if isinstance(nodo, ast.Import) and any(a.name == "analysis.sanity_oraculo" for a in nodo.names):
            return True
    return False


def _usuarios() -> dict[str, str]:
    out = {}
    for carpeta in ("scripts", "analysis"):
        for p in sorted((_REPO / carpeta).glob("*.py")):
            src = leer(p)
            if usa_el_control(src):
                out[p.relative_to(_REPO).as_posix()] = src
    return out


def test_el_barrido_ve_a_los_heredados():
    """Contraprueba: si el detector no viera nada, el test de abajo pasaría vacío."""
    assert set(_usuarios()) >= _V1_HEREDADOS


def test_el_detector_mira_el_codigo_y_no_los_docstrings():
    assert not usa_el_control('"""Habla de RANDOM_KEEP_PROB y de random_stop_filter."""\n# azar_misma_tasa\n')
    assert usa_el_control("from x import random_stop_filter\n")
    assert usa_el_control("import m\nf = m.azar_misma_tasa(0.3)\n")
    assert usa_el_control("k = RANDOM_KEEP_PROB\n")


def test_ningun_script_nuevo_arma_el_control_sin_el_v2():
    nuevos = {p for p, src in _usuarios().items() if p not in _V1_HEREDADOS and not pasa_por_el_v2(src)}
    assert not nuevos, (
        f"{sorted(nuevos)} arma el control aleatorio sin `analysis.sanity_oraculo`: el sanity de un "
        "sorteo con tasa fija se descartó en la 478 (tarea 479). Calibrá el control con el v2."
    )


def test_el_detector_caza_un_runner_nuevo_con_el_v1():
    """Mutación del guard: un runner que importa el control y no el v2 no pasa."""
    src = "from scripts.run_stop_cal_replay_t26 import RANDOM_KEEP_PROB, random_stop_filter\n"
    assert usa_el_control(src) and not pasa_por_el_v2(src)
    assert pasa_por_el_v2(src + "from analysis.sanity_oraculo import correr_sanity_v2\n")
