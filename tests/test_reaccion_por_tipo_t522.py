"""Tarea 522 — la reacción por tipo no cuenta noticias de otras empresas, y el backtest del veto no
usa una tabla anterior a lo que mide.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

import scripts.build_historical_reaction as b
import scripts.run_catalyst_exit_veto_backtest as v
from database.models import NewsEvent, session_scope


def _noticia(i: int, relevance: float | None, classified_by: str = "ollama-7n") -> NewsEvent:
    return NewsEvent(
        ticker=f"T{i}",
        title=f"titular {i}",
        source="prueba",
        published_at=datetime(2026, 12, 1),
        content_hash=f"h{i}",
        event_type="analyst_rating",
        relevance=relevance,
        classified_by=classified_by,
    )


def test_la_reaccion_descarta_la_relevancia_medida_de_02_o_menos(test_db):
    with session_scope() as s:
        s.add_all(
            [
                _noticia(1, 0.1),
                _noticia(2, 0.2),  # el borde: la opinión también la descarta
                _noticia(3, 0.3),
                _noticia(4, None),
                _noticia(5, 0.2, "heuristic"),  # no es una relevancia medida: es su confianza
            ]
        )
    eventos, descartados = b._load_classified_events()
    assert sorted(t for t, _, _ in eventos) == ["T3", "T4", "T5"]
    assert descartados == 2


def test_la_tabla_dice_cuando_se_armo_y_con_cuantos(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "_load_classified_events", lambda: ([("AAA", "other", None)], 7))
    monkeypatch.setattr(b, "_price_loader", lambda period="2y": lambda _t: None)
    out = tmp_path / "r.json"
    assert b.main(["--out", str(out)]) == 0
    tabla = json.loads(out.read_text(encoding="utf-8"))
    assert {"horizons", "by_event", "by_ticker_event"} <= set(tabla)
    r = v.describir_reaccion(tabla)
    assert (r["eventos"], r["descartados_por_relevancia"]) == (1, 7)
    v.exigir_reaccion_de_la_ventana(r, r["armada"])  # del mismo día: sirve


def _tabla(built_at: str | None) -> dict:
    return {"_meta": {"built_at": built_at, "eventos": 9}} if built_at else {"by_event": {}}


@pytest.mark.parametrize(
    ("tabla", "frena"),
    [
        (_tabla("2026-06-08T12:00:00+00:00"), True),  # anterior a la ventana
        (_tabla(None), True),  # la de junio, sin _meta
        (_tabla("2026-08-01T12:00:00+00:00"), False),
        (_tabla("2026-07-02T00:00:00+00:00"), False),  # el mismo día de la primera venta
        (None, False),  # sin tabla el backtest ya funcionaba
    ],
)
def test_una_tabla_anterior_a_la_ventana_frena(tabla, frena):
    r = v.describir_reaccion(tabla)
    if frena:
        with pytest.raises(v.ReaccionVieja, match="--reaccion-vieja"):
            v.exigir_reaccion_de_la_ventana(r, "2026-07-02")
    else:
        v.exigir_reaccion_de_la_ventana(r, "2026-07-02")


@pytest.mark.parametrize("forzar", [False, True])
def test_el_backtest_entero_frena_salvo_que_se_lo_pida(tmp_path, monkeypatch, capsys, forzar):
    """Por ``main``: la guarda está cableada, y ``--reaccion-vieja`` la levanta."""
    from types import SimpleNamespace

    tabla = tmp_path / "historical_reaction.json"
    tabla.write_text(json.dumps(_tabla("2026-06-08T12:00:00+00:00")), encoding="utf-8")
    db = tmp_path / "x.db"
    db.touch()
    monkeypatch.setattr(v, "REACTION_JSON", tabla)
    monkeypatch.setattr(v, "resolve_account_id", lambda con, a: 2)
    venta = SimpleNamespace(ticker="AAA", sell_date="2026-07-02")
    monkeypatch.setattr(v, "build_sell_events", lambda con, a: [venta])
    monkeypatch.setattr(v, "make_bar_loader", lambda period: None)
    monkeypatch.setattr(v, "load_snapshots", lambda con, a: [])

    class _Siguio(Exception):
        pass

    def _calendario(con):
        return {}

    def _imminent(*a, **k):
        raise _Siguio

    monkeypatch.setattr(v, "build_earnings_calendar", _calendario)
    monkeypatch.setattr(v, "imminent_catalyst", _imminent)

    class _Con:
        def execute(self, *a):
            return SimpleNamespace(fetchone=lambda: (1000.0,))

        def close(self):
            pass

    monkeypatch.setattr(v.sqlite3, "connect", lambda *a, **k: _Con())
    if forzar:
        with pytest.raises(_Siguio):
            v.main(["--db", str(db), "--reaccion-vieja"])
    else:
        assert v.main(["--db", str(db)]) == 2
        assert "2026-06-08" in capsys.readouterr().err
