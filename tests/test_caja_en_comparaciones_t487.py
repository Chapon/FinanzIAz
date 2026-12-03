"""Tarea 487 — las comparaciones entre lados con caja distinta, con la caja cobrando.

La 470 dejó la opción del harness (``simulate_portfolio(tasa_caja=...)`` y
``mezcla_constante(tasa_caja=...)``). Esta tarea la lleva a los dos runners que comparan lados con
caja distinta al costo del vivo: la 468 (``scripts/medir_costos_t468.py``, que usa la caja constante
de ``caja_hasta_la_caida`` de la 464) y la 465 (``scripts/run_regimen_caja_t465.py``). Lo que se
fija:

1. **La caja constante cobra la tasa que se le pasa**, en las dos reglas de ``w`` (la de la 464 y la
   de la 465) y en el tramo de la 465. El caso se eligió donde la tasa **cambia la ``w``**: con la
   caja cobrando, la mezcla cae menos, así que una caída objetivo puesta entre las dos da una ``w``
   distinta con tasa y sin ella. Si la tasa no llegara a la mezcla, daría la misma.
2. **Sin la opción, los tags del cache son los publicados**, escritos literales: si cambiaran, el
   runner dejaría de reproducir desde su cache sin que nada lo dijera. Con la opción, los brazos que
   cobran cambian de tag; los del harness de la 465, que son sólo sanity, no.
3. **El sanity 2 de la 465 se mide sobre los brazos sin tasa** (las anclas de la 468 no la cobran),
   y el 3 sobre la corrida que se lee.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

import scripts.run_regimen_caja_t465 as r
from analysis.exit_replay import max_drawdown
from analysis.interes_de_caja import TasaDeCaja
from analysis.investigacion.activo_pasivo_t456 import mezcla_constante
from analysis.risk_sizing import cagr
from analysis.scaleout_replay import CostModel
from scripts.medir_costos_t468 import HARNESS, VIVO, tag_de_costo
from scripts.medir_tajada_t464 import caja_hasta_la_caida

CAPITAL = 50_000.0
TASA = TasaDeCaja([(date(2016, 1, 1), 20.0), (date(2027, 12, 31), 20.0)])  # alta, para que se note


def _curva(rets, desde="2017-01-02"):
    fechas = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(desde, periods=len(rets))]
    return list(zip(fechas, (CAPITAL * np.cumprod(1.0 + np.asarray(rets))).tolist(), strict=True))


def _dd(curva, w, tasa=None):
    fechas, precio = [d for d, _ in curva], dict(curva)
    return max_drawdown(mezcla_constante(fechas, precio, w, costo=0.0, capital=CAPITAL, tasa_caja=tasa))


def _objetivo_entre(curva, w):
    """Una caída objetivo entre la de la mezcla con tasa y la de la mezcla sin tasa, con la misma
    ``w``: con la tasa, esa ``w`` entra; sin ella, no."""
    con, sin = _dd(curva, w, TASA), _dd(curva, w)
    assert con < sin  # la caja que cobra amortigua la caída: si no, el caso no distingue nada
    return (con + sin) / 2


# ── 1. la caja constante cobra la tasa ───────────────────────────────────────


def test_la_caja_constante_de_la_464_cobra_la_tasa_y_eso_cambia_la_w():
    curva = _curva(np.random.default_rng(3).normal(0.0004, 0.015, 700))
    objetivo = _objetivo_entre(curva, 0.80)
    w_con, mezcla_con = caja_hasta_la_caida(curva, objetivo, costo=0.0, capital=CAPITAL, tasa_caja=TASA)
    w_sin, mezcla_sin = caja_hasta_la_caida(curva, objetivo, costo=0.0, capital=CAPITAL)
    assert w_sin is not None and w_con is not None
    assert w_sin < 0.80 <= w_con
    fechas, precio = [d for d, _ in curva], dict(curva)
    assert mezcla_con == mezcla_constante(fechas, precio, w_con, costo=0.0, capital=CAPITAL, tasa_caja=TASA)
    assert mezcla_sin == mezcla_constante(fechas, precio, w_sin, costo=0.0, capital=CAPITAL)


def test_la_w_de_la_465_cobra_la_tasa_y_eso_cambia_la_w():
    curva = _curva(np.random.default_rng(3).normal(0.0004, 0.015, 700))
    objetivo = _objetivo_entre(curva, 0.60)
    w_con = r.w_por_caida(curva, objetivo, costo=0.0, capital=CAPITAL, tasa_caja=TASA)
    w_sin = r.w_por_caida(curva, objetivo, costo=0.0, capital=CAPITAL)
    assert w_sin is not None and w_con is not None
    assert w_sin < 0.60 <= w_con


def _caso():
    """El de los tests de la 465: 2017-2021 tranquilo, 2021-2026 con un derrumbe."""
    fechas = pd.bdate_range("2017-01-02", "2026-08-31")
    base = np.random.default_rng(5).normal(0.0005, 0.01, len(fechas))
    base[(fechas >= "2022-03-01") & (fechas < "2022-04-15")] = -0.02
    reg = np.where(base < 0, base * 0.5, base * 0.9)
    return _curva(reg), _curva(base)


def test_el_tramo_de_la_465_mide_la_caja_del_test_cobrando():
    reg, sin = _caso()
    t = r.evaluar_tramo(reg, sin, r.TRAMOS[0], costo=0.0, capital=CAPITAL, resamples=50, tasa_caja=TASA)
    assert t["w"] is not None and t["w"] < 1.0  # con w = 1 no hay caja y el caso no distinguiría
    sin_t = r.cortar(sin, "2021-08-01", "2026-07-31")
    fechas, precio = [d for d, _ in sin_t], dict(sin_t)
    con = mezcla_constante(fechas, precio, t["w"], costo=0.0, capital=CAPITAL, tasa_caja=TASA)
    al_cero = mezcla_constante(fechas, precio, t["w"], costo=0.0, capital=CAPITAL)
    assert t["caja"]["cagr"] == pytest.approx(cagr(con))
    assert cagr(con) > cagr(al_cero) + 0.01  # 20% sobre la caja: la diferencia no es de redondeo
    # La w también sale de una calibración con la caja cobrando.
    dd_cal = max_drawdown(r.cortar(reg, None, "2021-07-31"))
    sin_c = r.cortar(sin, None, "2021-07-31")
    assert t["w"] == r.w_por_caida(sin_c, dd_cal, costo=0.0, capital=CAPITAL, tasa_caja=TASA)


# ── 2. los tags del cache ─────────────────────────────────────────────────────


def test_sin_la_opcion_los_tags_de_la_465_son_los_publicados():
    assert r.tags_de_corrida("T") == {
        "h|sin_regimen": "T|h|sin_regimen",
        "h|regimen": "T|h|regimen",
        "sin_regimen": "T|sin_regimen",
        "regimen": "T|regimen",
        "ov|sin_regimen": "T|ov|sin_regimen",
        "ov|regimen": "T|ov|regimen",
    }


def test_con_la_opcion_cambian_los_brazos_que_cobran_y_no_los_del_sanity():
    publicados, con = r.tags_de_corrida("T"), r.tags_de_corrida("T", True)
    assert con.keys() == publicados.keys()
    for nombre in con:
        if nombre.startswith("h|"):
            assert con[nombre] == publicados[nombre]
        else:
            assert con[nombre] != publicados[nombre]
            assert con[nombre] not in publicados.values()


def test_los_tags_de_la_468():
    cm = CostModel()
    assert tag_de_costo(HARNESS, cm, "RT") == "t468|harness|0.001500|RT"  # el publicado, literal
    assert tag_de_costo(HARNESS, cm, "RT", False) == tag_de_costo(HARNESS, cm, "RT")
    con = tag_de_costo(HARNESS, cm, "RT", True)
    assert con != tag_de_costo(HARNESS, cm, "RT")
    assert con != tag_de_costo(VIVO, cm, "RT", True)


# ── 3. el sanity de la 465 ────────────────────────────────────────────────────


class _Res:
    def __init__(self, nombre: str):
        self.equity_curve = nombre


METRICAS = {  # CAGR, Sharpe, caída: las anclas de la 468 sin tasa, y otra cosa con ella
    "ancla|sin": (0.1372, 0.79, 0.295),
    "ancla|reg": (0.1135, 0.77, 0.214),
    "tasa|sin": (0.1450, 0.83, 0.290),
    "tasa|reg": (0.1210, 0.81, 0.210),
}


def test_el_sanity_2_se_mide_sin_tasa_y_el_3_sobre_la_corrida_que_se_lee(monkeypatch):
    escaladas = []
    monkeypatch.setattr(r, "reproduce_t170", lambda s: {"OK": True})
    monkeypatch.setattr(r, "summarise", lambda res: None)
    monkeypatch.setattr(r, "cagr", lambda curva: r.ANCLA_464_CAGR_PCT / 100.0)
    monkeypatch.setattr(r, "fraccion_escalada", lambda res: escaladas.append(res.equity_curve) or 0.18)
    monkeypatch.setattr(
        r, "metricas", lambda curva: dict(zip(("cagr", "sharpe", "max_dd"), METRICAS[curva], strict=True))
    )
    res_h = {r.SIN: _Res("h|sin"), r.REG: _Res("h|reg")}
    res = {r.SIN: _Res("tasa|sin"), r.REG: _Res("tasa|reg")}
    anclas = {r.SIN: _Res("ancla|sin"), r.REG: _Res("ancla|reg")}
    tramos = [{"tramo": "A", "w": 0.6}, {"tramo": "B", "w": 0.9}]

    con = r.evaluar_sanity(res_h, res, tramos, 1.0, anclas)
    assert con["ok_468"] and con["VALIDA"]
    assert con["vivo"] == {r.SIN: (13.72, 0.79, 29.5), r.REG: (11.35, 0.77, 21.4)}
    sin_anclas = r.evaluar_sanity(res_h, res, tramos, 1.0)
    assert not sin_anclas["ok_468"] and not sin_anclas["VALIDA"]
    assert escaladas == ["tasa|reg", "tasa|reg"]
