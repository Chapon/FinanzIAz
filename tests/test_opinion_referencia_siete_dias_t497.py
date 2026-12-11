"""Tarea 497 — los retornos de pares, ETF, índices y referencia se cuentan en las ruedas del ticker.

La referencia a mano de MARA (la 446) es BTC-USD, que cotiza los siete días. ``_retornos`` tomaba
``serie[-6]`` y ``serie[-21]`` de cada serie: para el bitcoin la fila −21 queda 20 días corridos
atrás, y para MARA 28 o 29. Las dos salían rotuladas «20d», con el día de llegada y sin el de
arranque (auditoría 491, [B-1]).

Los casos están elegidos para que la versión en filas y la de fechas DIFIERAN: una serie de siete
días contra una de cinco, una que sigue después del último día del ticker, y una con un hueco justo
en el día de arranque.
"""

from __future__ import annotations

import pandas as pd

from analysis import opinion_claude as oc

_FIN = "2026-12-09"  # un miércoles


def _habiles(n: int = 40, fin: str = _FIN) -> list[str]:
    return [str(d.date()) for d in pd.bdate_range(end=fin, periods=n)]


def _corridos(n: int = 60, fin: str = _FIN) -> list[str]:
    return [str(d.date()) for d in pd.date_range(end=fin, periods=n)]


def _serie(dias, inicio: float = 100.0, paso: float = 1.0):
    return [(d, inicio + paso * i) for i, d in enumerate(dias)]


_MARA = _habiles()
_BTC = _serie(_corridos(), 90_000.0, 100.0)  # sube 100 por día corrido: cada arranque da otro número
_UNIVERSO = {"MARA": ("Financial Services", "Capital Markets")}


def _bloque(fechas=_MARA, btc=_BTC, pares=None):
    def referencia(t):
        if t == "BTC-USD":
            return btc
        return (pares or {}).get(t)

    return oc.bloque_pares(
        "MARA",
        "Capital Markets",
        "Financial Services",
        _UNIVERSO,
        lambda t: None,
        referencia=referencia,
        al=fechas[-1],
        fechas=fechas,
    )


def _pct(fin: float, inicio: float) -> float:
    return round((fin / inicio - 1) * 100, 1)


def test_la_referencia_de_siete_dias_arranca_el_mismo_dia_que_el_ticker():
    ref = _bloque()["referencia"]
    assert ref["desde"] == {"5d": _MARA[-6], "20d": _MARA[-21]}
    assert ref["al"] == _MARA[-1]
    cierre = dict(_BTC)
    assert ref["5d"] == _pct(cierre[_MARA[-1]], cierre[_MARA[-6]])
    assert ref["20d"] == _pct(cierre[_MARA[-1]], cierre[_MARA[-21]])
    # Contado en filas del bitcoin, el «20d» arrancaba 20 días corridos atrás y daba otro número.
    assert ref["20d"] != _pct(_BTC[-1][1], _BTC[-21][1])


def test_una_serie_que_sigue_despues_del_ticker_se_corta_en_su_ultimo_dia():
    """El bitcoin cotiza el fin de semana: un viernes de MARA no se compara contra el domingo."""
    viernes = _habiles(fin="2026-12-04")
    btc = _serie(_corridos(fin="2026-12-06"), 90_000.0, 100.0)
    ref = _bloque(fechas=viernes, btc=btc)["referencia"]
    cierre = dict(btc)
    assert ref["al"] == "2026-12-04"
    assert ref["5d"] == _pct(cierre["2026-12-04"], cierre[viernes[-6]])


def test_sin_cierre_el_dia_de_arranque_toma_el_anterior_y_lo_dice():
    """Un par que no cotizó justo ese día: el cierre anterior, con su fecha."""
    hueco = _MARA[-21]
    riot = _serie([d for d in _MARA if d != hueco], 10.0, 0.1)
    par = next(p for p in _bloque(pares={"RIOT": riot})["pares"] if p["ticker"] == "RIOT")
    assert par["desde"]["20d"] == _MARA[-22]
    cierre = dict(riot)
    assert par["20d"] == _pct(cierre[_MARA[-1]], cierre[_MARA[-22]])


def test_un_hueco_en_el_medio_no_corre_el_arranque():
    """Contado en filas, un día sin cierre entre el arranque y el final corría el arranque uno atrás."""
    riot = _serie([d for d in _MARA if d != _MARA[-10]], 10.0, 0.1)
    par = next(p for p in _bloque(pares={"RIOT": riot})["pares"] if p["ticker"] == "RIOT")
    cierre = dict(riot)
    assert par["desde"]["20d"] == _MARA[-21]
    assert par["20d"] == _pct(cierre[_MARA[-1]], cierre[_MARA[-21]])
    assert par["20d"] != _pct(riot[-1][1], riot[-21][1])


def test_una_serie_que_empieza_despues_del_arranque_no_da_ese_retorno():
    corta = _serie(_MARA[-10:], 10.0, 0.1)
    par = next(p for p in _bloque(pares={"RIOT": corta})["pares"] if p["ticker"] == "RIOT")
    assert par["20d"] is None and par["desde"]["20d"] is None
    assert par["5d"] == _pct(corta[-1][1], dict(corta)[_MARA[-6]])


def test_un_hueco_largo_antes_del_arranque_no_se_toma_por_su_cierre():
    """Más de ``MAX_DESFASE_DIAS`` entre el arranque y el cierre que hay: sería otra ventana."""
    arranque = pd.Timestamp(_MARA[-21])
    con_hueco = [d for d in _MARA if not (arranque - pd.Timedelta(days=10) < pd.Timestamp(d) <= arranque)]
    par = next(p for p in _bloque(pares={"RIOT": _serie(con_hueco)})["pares"] if p["ticker"] == "RIOT")
    assert par["20d"] is None
    assert par["5d"] is not None


def test_pares_de_pasa_las_ruedas_del_ticker(test_db, monkeypatch):
    """El camino de la app: ``pares_de`` arma ``fechas`` del frame del ticker."""
    from data import historical_series

    monkeypatch.setattr(historical_series, "close_series", lambda con, t: _BTC if t == "BTC-USD" else None)
    df = pd.DataFrame({"Close": range(len(_MARA))}, index=pd.to_datetime(_MARA))
    company = {"sector": "Financial Services", "industry": "Capital Markets"}
    b = oc.pares_de("MARA", company, df, bajar=lambda t: None)
    assert b["referencia"]["desde"] == {"5d": _MARA[-6], "20d": _MARA[-21]}


def test_el_prompt_dice_desde_que_dia():
    assert "desde qué día" in oc.SYSTEM_PROMPT


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 20
