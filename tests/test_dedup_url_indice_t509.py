"""Tarea 509 — el dedup por URL del harvest usa un índice, y la opinión puede escribir durante la fase 2.

``insert_news_if_new`` busca cada noticia por su URL antes de insertarla. Sin índice sobre
``news_events.url`` la consulta recorría la tabla entera (53 ms con las 148.404 filas del
2026-12-11), **adentro** de la transacción de cada ticker y con el lock tomado desde la primera
inserción. La fase 2 del harvest del 2026-12-09 tuvo la base unos 4 minutos, y la opinión de AV,
pedida en el medio, esperó los 30 s del ``busy_timeout`` y no pudo guardar (la 498).

Los tests van contra el lock real de SQLite (``db_archivo``, con timeout de 0,5 s): con la tabla
grande y sin el índice, la transacción del ticker dura segundos y la escritura de la opinión da
``database is locked``.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

from database.models import utcnow_naive

FILAS_VIEJAS = 120_000
NUEVAS = 60


def _llenar(path, n: int = FILAS_VIEJAS) -> None:
    """``n`` noticias viejas de otros tickers, por una conexión propia: la tabla de un año de harvest."""
    con = sqlite3.connect(path)
    viejo = (utcnow_naive() - timedelta(days=200)).isoformat(" ")
    con.executemany(
        "INSERT INTO news_events (ticker, title, source, url, content_hash, fetched_at, published_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            (
                f"V{i % 300:03d}",
                f"noticia vieja {i}",
                "yfinance:search",
                f"https://finance.example.com/news/{i:07d}-un-titular-largo-como-los-de-verdad.html",
                f"viejo-{i:07d}",
                viejo,
                viejo,
            )
            for i in range(n)
        ),
    )
    con.commit()
    con.close()


def _consulta_por_url() -> str:
    """El SQL que ``insert_news_if_new`` manda para buscar la URL, capturado del motor."""
    from sqlalchemy import event

    from data import guardar_recolectado as gr
    from data.news_sources import NewsItem
    from database import models as db_models
    from database.models import session_scope

    vistas: list[str] = []

    def _ver(conn, cursor, statement, params, context, executemany):
        vistas.append(statement)

    event.listen(db_models.ENGINE, "before_cursor_execute", _ver)
    try:
        with session_scope() as s:
            item = NewsItem(
                ticker="NEW",
                title="una",
                source="yfinance:search",
                url="https://e.com/1",
                published_at=utcnow_naive(),
            )
            gr.insert_news_if_new(s, item, set(), set())
            s.rollback()
    finally:
        event.remove(db_models.ENGINE, "before_cursor_execute", _ver)
    con_url = [q for q in vistas if "news_events.url =" in q and q.lstrip().upper().startswith("SELECT")]
    assert len(con_url) == 1, vistas
    return con_url[0]


def test_la_busqueda_por_url_usa_el_indice(db_archivo):
    q = _consulta_por_url()
    con = sqlite3.connect(db_archivo)
    params = [None] * q.count("?")
    plan = " | ".join(r[-1] for r in con.execute("EXPLAIN QUERY PLAN " + q, params))
    con.close()
    assert "ix_news_url" in plan, plan
    assert "SCAN news_events" not in plan, plan


def test_la_opinion_guarda_su_clasificacion_durante_la_fase_2_del_harvest(db_archivo, monkeypatch):
    import scripts.harvest_catalysts as hc
    from analysis import opinion_claude as oc
    from data import guardar_recolectado as gr
    from data.news_sources import NewsItem, _CollectResult
    from database.models import NewsEvent, session_scope

    _llenar(db_archivo)
    with session_scope() as s:
        ev = NewsEvent(
            ticker="AV",
            title="de la opinión",
            source="yfinance:search",
            content_hash="av-1",
            fetched_at=utcnow_naive(),
        )
        s.add(ev)
        s.flush()
        nid = ev.id

    # El harvest tiene la base desde la primera inserción de su ticker: con la tercera búsqueda,
    # ya insertó dos y la transacción sigue abierta.
    tomada = threading.Event()
    llamadas = []
    original = gr._duplicado_cercano

    def _contar(session, item):
        llamadas.append(item)
        if len(llamadas) == 3:
            tomada.set()
        return original(session, item)

    monkeypatch.setattr(gr, "_duplicado_cercano", _contar)
    monkeypatch.setattr(hc, "registrar_salud", lambda *a, **k: None)
    ahora = utcnow_naive()
    nuevas = [
        NewsItem(
            ticker="NEW",
            title=f"titular nuevo {i}",
            source="yfinance:search",
            url=f"https://e.com/new/{i}",
            published_at=ahora - timedelta(minutes=i),
        )
        for i in range(NUEVAS)
    ]
    reporte = {}

    def _cosechar():
        reporte["r"] = hc.harvest(
            tickers=["NEW"], collector=lambda t, fuentes: _CollectResult(news=list(nuevas)), budget_seconds=0
        )

    hilo = threading.Thread(target=_cosechar, daemon=True)
    hilo.start()
    assert tomada.wait(10), "el harvest no llegó a insertar"
    c = SimpleNamespace(
        event_type="earnings_results",
        sentiment="negative",
        confidence=0.8,
        classifier="ollama",
        sentiment_score=-0.5,
        relevance=1.0,
    )
    t0 = time.perf_counter()
    error = None
    try:
        oc._guardar_clasificacion(nid, c)
    except Exception as e:  # se mide qué pasó: el assert de abajo lo muestra
        error = e
    espera = time.perf_counter() - t0
    hilo.join(30)

    assert error is None, f"la opinión no pudo guardar ({espera:.2f} s): {error}"
    assert reporte["r"].news_new == NUEVAS and not reporte["r"].failed
    with session_scope() as s:
        assert s.get(NewsEvent, nid).event_type == "earnings_results"
