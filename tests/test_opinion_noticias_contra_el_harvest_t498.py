"""Tarea 498 — una opinión pedida durante el harvest diario no perdía las noticias que bajaba por la red.

El 2026-12-09 a las 14:54:50 se pidió la opinión de AV con el harvest diario corriendo (14:48:22 a
14:59:50, +4.661 noticias). Las noticias de AV se bajaron, pero guardarlas chocó con el harvest:
`database is locked` a los 33 s (el `busy_timeout` de 30 s más el fetch). La opinión salió sin
noticias, con `bajadas_al_pedir = null` y la nota *«no se pudieron bajar (sin red o sin respuesta de
las fuentes)»*: la causa era otra.

Acá el harvest es un escritor que tiene tomada la base mientras la opinión baja y guarda, contra el
lock REAL de SQLite (``db_archivo``, con un timeout de 0,5 s).
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from analysis import opinion_claude as oc
from data.news_sources import NewsItem, _CollectResult
from database.models import utcnow_naive

_AHORA = datetime(2026, 12, 9, 19, 54)  # 14:54 ET, UTC naive como persiste la app


@pytest.fixture
def ahora(monkeypatch):
    monkeypatch.setattr("database.models.utcnow_naive", lambda: _AHORA)
    return _AHORA


def _item(i: int, cuando: datetime, ticker: str = "AV") -> NewsItem:
    return NewsItem(
        ticker=ticker,
        title=f"Aviva noticia {i}",
        source="yfinance:search",
        url=f"https://example.com/{ticker}/{i}",
        published_at=cuando,
    )


def _collector(items):
    return lambda ticker, sources: _CollectResult(news=list(items))


class _Harvest:
    """Un escritor que toma la base (``BEGIN IMMEDIATE``) y no la suelta hasta ``soltar()``."""

    def __init__(self, path):
        self.path = path
        self._tomada, self._soltar = threading.Event(), threading.Event()
        self._hilo = threading.Thread(target=self._correr, daemon=True)

    def _correr(self):
        con = sqlite3.connect(self.path, timeout=5)
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT INTO news_events (ticker, title, source, content_hash, fetched_at) VALUES (?, ?, ?, ?, ?)",
                ("MSFT", "del harvest", "finnhub:Benzinga", "harvest-1", utcnow_naive().isoformat(" ")),
            )
            self._tomada.set()
            self._soltar.wait(10)
            con.commit()
        finally:
            con.close()

    def __enter__(self):
        self._hilo.start()
        assert self._tomada.wait(5), "el harvest falso no tomó la base"
        return self

    def __exit__(self, *exc):
        self._soltar.set()
        self._hilo.join(10)


def _guardadas(ticker="AV") -> int:
    from database.models import NewsEvent, session_scope

    with session_scope() as s:
        return s.query(NewsEvent).filter(NewsEvent.ticker == ticker).count()


def test_con_el_harvest_escribiendo_las_bajadas_van_igual_en_la_opinion(db_archivo, ahora):
    items = [_item(1, _AHORA - timedelta(hours=2)), _item(2, _AHORA - timedelta(hours=26))]
    with _Harvest(db_archivo):
        noticias, cob = oc.noticias_y_cobertura(
            "AV", bajar=lambda t: oc.bajar_noticias(t, collector=_collector(items))
        )
    # Antes: ninguna noticia, y la nota echándole la culpa a la red.
    assert [n["titulo"] for n in noticias] == ["Aviva noticia 1", "Aviva noticia 2"]
    assert all(n["clasificador"].startswith("heuristica provisional") for n in noticias)
    assert cob["en_la_ventana"] == 2
    assert cob["bajadas_sin_guardar"] == 2
    assert "sin red" not in cob["nota"]
    assert "la base estaba ocupada" in cob["nota"]
    assert _guardadas() == 0  # no se guardaron: la próxima opinión las vuelve a bajar


def test_sin_el_harvest_se_guardan_como_siempre(db_archivo, ahora):
    items = [_item(1, _AHORA - timedelta(hours=2))]
    noticias, cob = oc.noticias_y_cobertura(
        "AV", bajar=lambda t: oc.bajar_noticias(t, collector=_collector(items))
    )
    assert [n["titulo"] for n in noticias] == ["Aviva noticia 1"]
    assert cob["bajadas_al_pedir"] == 1
    assert "bajadas_sin_guardar" not in cob
    assert _guardadas() == 1


def test_el_lock_va_al_log_en_una_linea_y_sin_traceback(db_archivo, ahora, caplog):
    import logging

    with caplog.at_level(logging.WARNING), _Harvest(db_archivo):
        b = oc.bajar_noticias("AV", collector=_collector([_item(1, _AHORA)]))
    assert (b.nuevas, b.causa, len(b.traidas)) == (None, "base_ocupada", 1)
    avisos = [r for r in caplog.records if "a demanda" in r.getMessage()]
    assert len(avisos) == 1
    assert avisos[0].levelno == logging.WARNING and avisos[0].exc_info is None
    assert "la base estaba ocupada" in avisos[0].getMessage()


def test_otro_error_al_guardar_tambien_las_usa_y_lo_dice(test_db, ahora, monkeypatch):
    def rompe(*a, **k):
        raise ValueError("columna rara")

    monkeypatch.setattr("data.guardar_recolectado.insert_news_if_new", rompe)
    items = [_item(1, _AHORA - timedelta(hours=2))]
    noticias, cob = oc.noticias_y_cobertura(
        "AV", bajar=lambda t: oc.bajar_noticias(t, collector=_collector(items))
    )
    assert [n["titulo"] for n in noticias] == ["Aviva noticia 1"]
    assert "error de la base al guardar" in cob["nota"]
    assert "sin red" not in cob["nota"]


def test_filas_sin_guardar_saca_las_repetidas_y_las_de_fuera_de_la_ventana():
    from datetime import timezone

    from analysis.news_digest import _Row

    desde = _AHORA - timedelta(days=14)
    ya = _Row(
        id=7,
        ticker="AV",
        title="Aviva noticia 1",
        source="finnhub:Yahoo",
        url="https://otra.com/1",
        published_at=_AHORA - timedelta(hours=3),
        event_type="other",
        sentiment="neutral",
        classifier_confidence=0.5,
    )
    items = [
        _item(1, _AHORA - timedelta(hours=2)),  # mismo título que la que ya está
        _item(2, _AHORA - timedelta(days=20)),  # fuera de la ventana
        NewsItem("AV", "Aviva noticia 3", "finnhub:Yahoo", url="https://otra.com/1"),  # misma URL
        NewsItem(
            "av",
            "Con zona",
            "yfinance:search",
            published_at=datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc),
        ),
        NewsItem("AV", "Sin fecha", "yfinance:search"),
        NewsItem("AV", "Sin fecha", "yfinance:search"),  # repetida entre las bajadas
    ]
    filas = oc.filas_sin_guardar(items, [ya], desde, _AHORA)
    assert [f.title for f in filas] == ["Con zona", "Sin fecha"]
    con_zona, sin_fecha = filas
    assert con_zona.published_at == datetime(2026, 12, 9, 15, 0) and con_zona.ticker == "AV"
    assert sin_fecha.published_at is None and sin_fecha.fetched_at == _AHORA
    assert all(f.id is None and f.event_type is None for f in filas)


def test_si_ninguna_cae_en_la_ventana_no_le_echa_la_culpa_a_la_red():
    cob = oc.bloque_cobertura(
        [],
        _AHORA - timedelta(days=14),
        _AHORA,
        dias=14,
        intento_bajar=True,
        bajadas=None,
        causa_bajar="base_ocupada",
    )
    assert "sin red" not in cob["nota"]
    assert "no trajeron" in cob["nota"]


def test_la_clasificacion_a_demanda_no_guarda_una_fila_sin_id():
    from types import SimpleNamespace

    fila = oc.filas_sin_guardar([_item(1, _AHORA)], [], _AHORA - timedelta(days=1), _AHORA)[0]
    guardadas = []
    c = SimpleNamespace(
        event_type="earnings_beat",
        sentiment="positive",
        confidence=0.9,
        sentiment_score=1.0,
        classifier="ollama-qwen",
        relevance=1.0,
    )
    (clasificada,) = oc.clasificar_a_demanda([fila], lambda *a: c, guardar=lambda i, c: guardadas.append(i))
    assert clasificada.event_type == "earnings_beat"
    assert guardadas == []


def test_sube_version_datos():
    assert oc.VERSION_DATOS >= 24
