"""Tarea 514 — el briefing de la pestaña Noticias fecha cada titular con el día del Este, no con el UTC.

``briefing_prompt`` ponía ``published_at.strftime("%Y-%m-%d")``, la fecha UTC: una noticia de las 21 h ET
salía con el día siguiente, el defecto que la 417 arregló en la opinión. Y ``scripts/news_feed.py``
imprimía la hora UTC sin decirlo; un 8-K salía a las «00:00» (la 511).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from analysis import news_digest as nd
from analysis.news_digest import _Row, briefing_prompt, fecha_et, rank_news

_ET = timezone(timedelta(hours=-5))  # noviembre: EST
_DOMINGO_21_ET = datetime(2026, 11, 30, 2)  # UTC naive, como la DB
_LUNES = datetime(2026, 11, 30)  # la filingDate de un 8-K


def _row(i: int, cuando: datetime | None, fuente: str = "finnhub:Yahoo") -> _Row:
    return _Row(
        id=i,
        ticker="MARA",
        title=f"titular {i}",
        source=fuente,
        url=None,
        published_at=cuando,
        event_type="other",
        sentiment="neutral",
        classifier_confidence=0.9,
        sentiment_score=0.5,
    )


def test_una_noticia_de_las_21_ET_va_con_su_dia():
    prompt = briefing_prompt(rank_news([_row(1, _DOMINGO_21_ET)]), zona=_ET)
    assert "· 2026-11-29 ·" in prompt  # antes: 2026-11-30, la fecha UTC
    assert "2026-11-30" not in prompt


def test_un_8k_va_con_su_fecha():
    prompt = briefing_prompt(rank_news([_row(1, _LUNES, fuente="sec_8k")]), zona=_ET)
    assert "· 2026-11-30 ·" in prompt


def test_el_encabezado_dice_la_zona():
    assert "del Este" in briefing_prompt([], zona=_ET).splitlines()[0]


def test_sin_zona_resoluble_dice_UTC(monkeypatch):
    import data.yahoo_finance as yfm

    monkeypatch.setattr(yfm, "market_timezone", lambda: None)
    assert fecha_et(_row(1, _DOMINGO_21_ET)) == "2026-11-30 UTC"
    assert fecha_et(_row(2, None)) == "s/f"


def test_news_feed_dice_que_la_hora_es_UTC_y_el_8k_va_sin_hora():
    from scripts.news_feed import FeedRow, _fmt_row

    comun = _fmt_row(FeedRow("MARA", _DOMINGO_21_ET, "finnhub:Yahoo", "t", None, None))
    assert comun.startswith("2026-11-30 02:00 UTC")
    ocho_k = _fmt_row(FeedRow("MARA", _LUNES, "sec_8k", "8-K", None, None))
    assert ocho_k.startswith("2026-11-30 sin hora")  # antes: «2026-11-30 00:00»
    sin = _fmt_row(FeedRow("MARA", None, "x", "t", None, None))
    assert len(sin.split("MARA")[0]) == len(comun.split("MARA")[0]) == len(ocho_k.split("MARA")[0])


def test_fecha_et_es_la_de_la_511_para_un_8k():
    assert nd.fecha_et(_row(1, _LUNES, fuente="sec_8k"), _ET) == "2026-11-30"
    assert nd.fecha_et(_row(1, _LUNES), _ET) == "2026-11-29"
