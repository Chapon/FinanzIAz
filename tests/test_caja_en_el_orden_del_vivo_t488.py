"""Tarea 488 — la caja cobrando también en la relectura con el orden del vivo (473) y en la 457.

La 487 llevó ``--interes-caja`` a la 468 y la 465 (orden alfabético). Esta tarea lo lleva a
``scripts/releer_orden_t473.py`` (los cuatro veredictos con los dos órdenes) y a
``scripts/run_vol_overlay_t457.py`` (el overlay contra su caja). Lo que se fija:

1. **`releer` le pasa la tasa a las tres cajas del otro lado**: el pasivo de la 456, la caja
   equivalente de la 457 y la caja constante de la 465. Cada una se compara contra la mezcla con la
   tasa **y** se comprueba que difiere de la mezcla al 0% con la misma ``w``: con tasa 0 en el caso
   de prueba, las dos darían igual y el test no distinguiría nada.
2. **Sin la opción, los tags del cache son los publicados** (literales), y con ella cambian sólo los
   de los brazos que cobran: el de la 457 al costo del harness es sólo el sanity de la T170.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

import scripts.releer_orden_t473 as r473
import scripts.run_vol_overlay_t457 as r457
from analysis.harness_config import LIVE_COST_PER_SIDE
from analysis.interes_de_caja import TasaDeCaja
from analysis.investigacion.activo_pasivo_t456 import mezcla_constante, serie_en_calendario
from scripts.run_regimen_caja_t465 import TRAMOS, evaluar_tramo

CAPITAL = 50_000.0
TASA = TasaDeCaja([(date(2016, 1, 1), 20.0), (date(2027, 12, 31), 20.0)])  # alta, para que se note


def _curva(rets, desde="2017-01-02"):
    fechas = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(desde, periods=len(rets))]
    return list(zip(fechas, (CAPITAL * np.cumprod(1.0 + np.asarray(rets))).tolist(), strict=True))


def _caso():
    """El de los tests de la 465: 2017-2021 tranquilo, 2021-2026 con un derrumbe."""
    fechas = pd.bdate_range("2017-01-02", "2026-08-31")
    base = np.random.default_rng(5).normal(0.0005, 0.01, len(fechas))
    base[(fechas >= "2022-03-01") & (fechas < "2022-04-15")] = -0.02
    reg = np.where(base < 0, base * 0.5, base * 0.9)
    return _curva(reg), _curva(base)


class _Res:
    def __init__(self, curva):
        self.equity_curve = curva


# ── 1. releer: la tasa llega a las tres cajas ─────────────────────────────────


@pytest.fixture
def releido(monkeypatch):
    """``releer`` sobre un caso sintético, con los evaluadores de cada runner reemplazados por
    unos que guardan la caja que recibieron. La 465 corre con su función real."""
    reg, sin = _caso()
    res = {r473.SIN: _Res(sin), r473.REG: _Res(reg), r473.OV: _Res(sin), r473.BLOQ: _Res(sin)}
    vistos: dict[str, list] = {"456": [], "457": []}

    def _ev456(viv, pasivo, resamples):
        vistos["456"].append(pasivo)
        return {
            "veredicto": "x",
            "dcagr_oos": 0.0,
            "boot": {"ci_low": 0.0, "ci_high": 0.0},
            "folds_gana_pasivo": 0,
        }

    def _ev457(con, sin_, caja, resamples):
        vistos["457"].append(caja)
        return {
            "veredicto": "x",
            "d_sharpe": 0.0,
            "boot_sharpe": {"ci_low": 0.0, "ci_high": 0.0},
            "sharpe_caja": 0.0,
        }

    def _ev458(bloq, sin_, resamples):
        return {
            "veredicto": "x",
            "dcagr_oos": 0.0,
            "folds_ganados": 0,
            "boot": {"ci_low": 0.0, "ci_high": 0.0},
            "condiciones": {},
        }

    monkeypatch.setattr(r473, "evaluar", _ev456)
    monkeypatch.setattr(r473, "evaluar_457", _ev457)
    monkeypatch.setattr(r473, "evaluar_458", _ev458)
    monkeypatch.setattr(r473, "exposicion_media", lambda rr, barras: 0.8 if rr is res[r473.OV] else 1.0)
    spy_c = dict(sin)
    con = r473.releer(res, spy_c, CAPITAL, 50, TASA)
    al_cero = r473.releer(res, spy_c, CAPITAL, 50)
    return {"reg": reg, "sin": sin, "spy_c": spy_c, "con": con, "al_cero": al_cero, "vistos": vistos}


def test_el_pasivo_de_la_456_cobra_la_tasa(releido):
    w = releido["con"]["456"]["w"]
    assert w is not None and w < 1.0  # con w = 1 el pasivo no tiene caja y el caso no distinguiría
    cal = [d for d, _ in releido["reg"]]
    spy = serie_en_calendario(cal, releido["spy_c"])
    pasivo_con = releido["vistos"]["456"][0]
    assert pasivo_con == mezcla_constante(
        cal, spy, w, costo=LIVE_COST_PER_SIDE, capital=CAPITAL, tasa_caja=TASA
    )
    assert pasivo_con != mezcla_constante(cal, spy, w, costo=LIVE_COST_PER_SIDE, capital=CAPITAL)


def test_la_caja_equivalente_de_la_457_cobra_la_tasa(releido):
    sin = releido["sin"]
    fechas, precio = [d for d, _ in sin], dict(sin)
    caja_con, caja_al_cero = releido["vistos"]["457"]
    assert releido["con"]["457"]["w"] == pytest.approx(0.8)
    assert caja_con == mezcla_constante(
        fechas, precio, 0.8, costo=LIVE_COST_PER_SIDE, capital=CAPITAL, tasa_caja=TASA
    )
    assert caja_al_cero == mezcla_constante(fechas, precio, 0.8, costo=LIVE_COST_PER_SIDE, capital=CAPITAL)
    assert caja_con != caja_al_cero


def test_la_caja_de_la_465_cobra_la_tasa(releido):
    reg_al, sin_al, _ = r473.alinear(releido["reg"], releido["sin"])
    esperado = evaluar_tramo(
        reg_al, sin_al, TRAMOS[0], costo=LIVE_COST_PER_SIDE, capital=CAPITAL, resamples=50, tasa_caja=TASA
    )
    obs, lo, hi = releido["con"]["465"]["d_sharpe_ic"]["A"]
    assert obs == round(esperado["boot_sharpe"]["observed"], 3)
    assert (lo, hi) == (
        round(esperado["boot_sharpe"]["ci_low"], 3),
        round(esperado["boot_sharpe"]["ci_high"], 3),
    )
    assert releido["con"]["465"]["d_sharpe_ic"]["A"] != releido["al_cero"]["465"]["d_sharpe_ic"]["A"]


# ── 2. los tags del cache ─────────────────────────────────────────────────────


def test_los_tags_de_la_473():
    assert r473.tag_de_brazo("T", "alfabetico", "sin") == "T|alfabetico|sin"  # el publicado, literal
    assert r473.tag_de_brazo("T", "alfabetico", "sin", False) == "T|alfabetico|sin"
    con = r473.tag_de_brazo("T", "alfabetico", "sin", True)
    assert con != "T|alfabetico|sin"
    assert con != r473.tag_de_brazo("T", "vivo", "sin", True)


def test_sin_la_opcion_los_tags_de_la_457_son_los_publicados():
    assert r457.tags_de_corrida("T") == {
        "sin_overlay_harness": "T|sin_overlay_harness",
        "sin_overlay": "T|sin_overlay",
        "con_overlay": "T|con_overlay",
        "sin_overlay_regimen": "T|sin_overlay_regimen",
        "con_overlay_regimen": "T|con_overlay_regimen",
    }


def test_con_la_opcion_cambian_los_de_la_457_que_cobran_y_no_el_del_sanity():
    publicados, con = r457.tags_de_corrida("T"), r457.tags_de_corrida("T", True)
    assert con.keys() == publicados.keys()
    assert con[r457.SIN_HARNESS] == publicados[r457.SIN_HARNESS]
    for nombre in (r457.SIN, r457.CON, r457.SIN_REG, r457.CON_REG):
        assert con[nombre] != publicados[nombre]
        assert con[nombre] not in publicados.values()
