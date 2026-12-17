"""Tarea 511 — un 8-K trae sólo la fecha: va con ella y «sin hora», no a las 19:00 ET del día anterior.

``_sec_8k`` guarda como ``published_at`` la ``filingDate``, que no tiene hora: las 00:00 UTC. Con
``hora_et`` (la 417) eran las 19:00 ET del día anterior. El 8-K de MARA del lunes 2026-11-30 (la compra
de Long Ridge) le llegaba a Claude como «2026-11-29 19:00 ET», un domingo; ``elegir_noticias`` lo ponía
en ese día, y la pestaña Noticias lo mostraba a las 21:00 del domingo (hora de Buenos Aires).

Cada caso está elegido para que la versión de antes dé otra cosa.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

from analysis import opinion_claude as oc
from analysis.news_digest import DigestItem, _Row, fecha_sin_hora

_ET = timezone(timedelta(hours=-5))  # noviembre: EST
_LUNES = datetime(2026, 11, 30)  # la filingDate del 8-K, a las 00:00 UTC como la guarda la app


def _fila(
    i: int, cuando: datetime, fuente: str = "finnhub:Yahoo", rel: float | None = 1.0, tipo="other"
) -> _Row:
    return _Row(
        id=i,
        ticker="MARA",
        title=f"noticia {i}",
        source=fuente,
        url=None,
        published_at=cuando,
        event_type=tipo,
        sentiment="neutral",
        classifier_confidence=0.9,
        sentiment_score=0.0,
        classified_by="ollama-qwen" if rel is not None else "heuristic",
        relevance=rel,
    )


def _8k(i: int = 99) -> _Row:
    return _fila(i, _LUNES, fuente="sec_8k", rel=None, tipo="mna")


def test_el_8k_va_con_su_fecha_y_sin_hora():
    (n,) = oc._noticias_para_claude([_8k()], None, _ET)[0]
    assert n["publicada"] == "2026-11-30, sin hora"  # antes: "2026-11-29 19:00 ET"


def test_de_otra_fuente_las_00_UTC_son_una_hora_real():
    (n,) = oc._noticias_para_claude([_fila(1, _LUNES)], None, _ET)[0]
    assert n["publicada"] == "2026-11-29 19:00 ET"


def test_un_8k_con_hora_la_conserva():
    con_hora = _fila(1, _LUNES.replace(hour=21, minute=30), fuente="sec_8k", rel=None)
    assert fecha_sin_hora(con_hora) is None
    (n,) = oc._noticias_para_claude([con_hora], None, _ET)[0]
    assert n["publicada"] == "2026-11-30 16:30 ET"


def test_fecha_sin_hora_con_zona_y_con_microsegundos():
    aware = _fila(1, _LUNES.replace(tzinfo=timezone.utc), fuente="sec_8k")
    assert fecha_sin_hora(aware) == _LUNES.date()
    casi = _fila(2, _LUNES.replace(microsecond=1), fuente="sec_8k")
    assert fecha_sin_hora(casi) is None
    assert fecha_sin_hora(_fila(3, None, fuente="sec_8k")) is None


def test_al_elegir_el_8k_cuenta_en_su_dia():
    """Un lugar por día: en su día compite con una más relevante y no entra; en el domingo, entraba solo."""
    del_lunes = _fila(1, _LUNES.replace(hour=15))  # 10:00 ET
    del_sabado = _fila(2, datetime(2026, 11, 28, 17))  # 12:00 ET
    elegidas, _ = oc.elegir_noticias([del_lunes, _8k(), del_sabado], _ET, maximo=2)
    assert [f.id for f in elegidas] == [1, 2]  # antes: [1, 99]


def test_el_8k_se_ordena_al_comienzo_de_su_dia():
    del_lunes = _fila(1, _LUNES.replace(hour=15))  # lunes 10:00 ET
    domingo_tarde = _fila(2, _LUNES.replace(hour=2))  # domingo 21:00 ET
    domingo_temprano = _fila(3, datetime(2026, 11, 29, 23))  # domingo 18:00 ET
    elegidas, _ = oc.elegir_noticias([domingo_temprano, _8k(), domingo_tarde, del_lunes], _ET)
    assert [f.id for f in elegidas] == [1, 99, 2, 3]  # antes: [1, 2, 99, 3]


def test_la_cobertura_cuenta_el_8k_en_su_dia():
    desde, ahora = datetime(2026, 11, 27, 17), datetime(2026, 12, 1, 17)
    cob = oc.bloque_cobertura([_8k()], desde, ahora, dias=4, zona=_ET)
    assert "2026-11-30" not in cob["dias_sin_noticias"]
    assert "2026-11-29" in cob["dias_sin_noticias"]
    assert cob["mas_nueva"] == cob["mas_vieja"] == "2026-11-30, sin hora"


def test_la_cobertura_pone_el_8k_despues_del_domingo_a_la_noche():
    desde, ahora = datetime(2026, 11, 27, 17), datetime(2026, 12, 1, 17)
    domingo_tarde = _fila(2, _LUNES.replace(hour=2))  # domingo 21:00 ET: antes iba DESPUÉS del 8-K
    cob = oc.bloque_cobertura([domingo_tarde, _8k()], desde, ahora, dias=4, zona=_ET)
    assert cob["mas_nueva"] == "2026-11-30, sin hora"
    assert cob["mas_vieja"] == "2026-11-29 21:00 ET"


def test_el_prompt_lo_explica_y_sube_la_version():
    assert "sin hora" in oc.SYSTEM_PROMPT and "sec_8k" in oc.SYSTEM_PROMPT
    assert "17:30 ET" in oc.SYSTEM_PROMPT
    assert oc.VERSION_DATOS >= 27


# ── La pestaña Noticias ──────────────────────────────────────────────────────

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _item(fuente: str, cuando: datetime) -> DigestItem:
    return DigestItem(
        news_id=1,
        ticker="MARA",
        title="MARA 8-K: Completion of Acquisition",
        source=fuente,
        url=None,
        published_at=cuando,
        event_type="mna",
        sentiment="neutral",
        classifier_confidence=0.6,
        sentiment_score=0.0,
        tone=0,
    )


def test_la_pestana_muestra_el_8k_con_su_fecha_y_sin_hora(qapp):
    import ui.news_tab as nt

    tab = nt.NewsTab()
    tab._populate_table([_item("sec_8k", _LUNES)])
    assert tab.table.item(0, 0).text() == "11-30 sin hora"  # antes: «11-29 21:00» en Buenos Aires


def test_la_pestana_sigue_mostrando_la_hora_local_de_las_demas(qapp, monkeypatch):
    import ui.news_tab as nt

    monkeypatch.setattr(nt, "fmt_local", lambda dt, fmt="%d/%m %H:%M": "HORA-LOCAL")
    tab = nt.NewsTab()
    tab._populate_table([_item("finnhub:Yahoo", _LUNES)])
    assert tab.table.item(0, 0).text() == "HORA-LOCAL"
