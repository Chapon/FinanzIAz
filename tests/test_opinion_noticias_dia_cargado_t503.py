"""Tarea 503 — el día del balance manda más de una noticia, y dentro del día van temas distintos.

``elegir_noticias`` (la 452) daba un lugar por día y desempataba por hora. CRM el 2026-12-11: 340
noticias en la ventana, 38 el 2/12 y 71 el 3/12 (la mediana, 9), y del 2/12 fue la más nueva de las
de relevancia 1,0, un resumen de la llamada. De las ~20 que explicaban la caída (la guía del 4.º
trimestre, el cRPO) no llegó ninguna, y Claude anotó como faltante *«qué decepcionó … (las noticias no
lo dicen)»*.

Los casos están elegidos para que la versión de antes dé otra cosa: el día cargado tiene muchas del
mismo tipo, más nuevas que la que explica el movimiento.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from analysis import opinion_claude as oc
from analysis.news_digest import _Row

_ET = timezone(timedelta(hours=-5))
_HOY = datetime(2026, 12, 11, 17, 0)  # UTC naive, como la DB: 12:00 ET


def _fila(i: int, cuando: datetime, tipo: str, rel: float = 1.0, titulo: str = "") -> _Row:
    return _Row(
        id=i,
        ticker="CRM",
        title=titulo or f"{tipo} {i}",
        source="finnhub:Yahoo",
        url=None,
        published_at=cuando,
        event_type=tipo,
        sentiment="neutral",
        classifier_confidence=0.9,
        sentiment_score=0.0,
        classified_by="ollama-qwen",
        relevance=rel,
    )


def _ventana(dias_livianos: int, dia_cargado: int) -> list[_Row]:
    """``dias_livianos`` días con 3 noticias cada uno, y el día ``dia_cargado`` (contado desde hoy)
    con 40: 30 resúmenes del balance, todos más nuevos, y 10 de la guía floja."""
    filas: list[_Row] = []
    i = 0
    for d in range(dias_livianos + 1):
        base = _HOY - timedelta(days=d)
        if d == dia_cargado:
            for k in range(30):
                i += 1
                filas.append(_fila(i, base - timedelta(minutes=k), "earnings_results"))
            for k in range(10):
                i += 1
                filas.append(
                    _fila(i, base - timedelta(hours=3, minutes=k), "guidance_cut", titulo=f"guía floja {k}")
                )
            continue
        for k in range(3):
            i += 1
            filas.append(_fila(i, base - timedelta(minutes=k), "analyst_rating"))
    return filas


def _dia(f) -> str:
    return oc.hora_et(f.published_at, _ET)[:10]


def test_el_dia_cargado_manda_tres_y_entre_ellas_la_guia():
    elegidas, _ = oc.elegir_noticias(_ventana(dias_livianos=12, dia_cargado=5), _ET)
    cargado = oc.hora_et(_HOY - timedelta(days=5), _ET)[:10]
    del_dia = [f for f in elegidas if _dia(f) == cargado]
    assert len(del_dia) == oc.CUPO_DIA_CARGADO
    assert any(f.event_type == "guidance_cut" for f in del_dia)  # antes: sólo resúmenes del balance
    assert len({_dia(f) for f in elegidas}) == 13  # todos los días siguen teniendo la suya


def test_si_no_alcanzan_los_lugares_se_quedan_afuera_los_dias_mas_viejos():
    filas = _ventana(dias_livianos=14, dia_cargado=5)
    elegidas, _ = oc.elegir_noticias(filas, _ET)
    assert len(elegidas) == oc.MAX_NOTICIAS
    dias = {_dia(f) for f in elegidas}
    viejos = {oc.hora_et(_HOY - timedelta(days=d), _ET)[:10] for d in (13, 14)}
    assert not dias & viejos
    cargado = oc.hora_et(_HOY - timedelta(days=5), _ET)[:10]
    assert sum(_dia(f) == cargado for f in elegidas) == oc.CUPO_DIA_CARGADO


def test_un_dia_sin_mucho_mas_que_el_resto_no_es_cargado():
    """El mínimo: con días de 3 noticias, uno de 9 (el triple de la mediana) no alcanza las 10."""
    filas = _ventana(dias_livianos=4, dia_cargado=99)
    base = _HOY - timedelta(days=2)
    filas += [_fila(100 + k, base - timedelta(hours=1, minutes=k), "earnings_results") for k in range(6)]
    elegidas, _ = oc.elegir_noticias(filas, _ET, maximo=5)
    assert len({_dia(f) for f in elegidas}) == 5  # uno por día: el de 9 no se lleva tres


def test_a_igual_relevancia_va_otro_tema_antes_que_otra_del_mismo():
    filas = [
        _fila(1, _HOY, "earnings_results", titulo="resumen nuevo"),
        _fila(2, _HOY - timedelta(minutes=30), "earnings_results", titulo="resumen viejo"),
        _fila(3, _HOY - timedelta(hours=4), "guidance_cut", titulo="la guía"),
    ]
    elegidas, _ = oc.elegir_noticias(filas, _ET, maximo=2)
    assert {f.title for f in elegidas} == {"resumen nuevo", "la guía"}  # antes: los dos resúmenes


def test_el_movimiento_de_precio_no_le_gana_por_nuevo_a_un_tema():
    filas = [
        _fila(1, _HOY, "stock_movement", titulo="la acción cae"),
        _fila(2, _HOY - timedelta(hours=3), "executive_change", titulo="renuncia el CEO"),
    ]
    elegidas, _ = oc.elegir_noticias(filas, _ET, maximo=1)
    assert [f.title for f in elegidas] == ["renuncia el CEO"]  # antes: la más nueva


def test_la_relevancia_sigue_mandando_sobre_el_tema():
    filas = [
        _fila(1, _HOY, "earnings_results", titulo="resumen nuevo"),
        _fila(2, _HOY - timedelta(minutes=30), "earnings_results", titulo="resumen viejo"),
        _fila(3, _HOY + timedelta(minutes=10), "guidance_cut", rel=0.6, titulo="guía poco relevante"),
    ]
    elegidas, _ = oc.elegir_noticias(filas, _ET, maximo=2)
    assert {f.title for f in elegidas} == {"resumen nuevo", "resumen viejo"}


def test_la_nota_y_el_prompt_lo_dicen():
    cob = oc.bloque_cobertura(
        _ventana(dias_livianos=3, dia_cargado=1), _HOY - timedelta(days=14), _HOY, dias=14, zona=_ET
    )
    assert "hasta tres de un día con muchas más noticias" in cob["nota"]
    assert "Un día con muchas más noticias que el resto" in oc.SYSTEM_PROMPT


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 22
