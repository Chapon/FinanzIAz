"""Tarea 516 — el titular del día de Trefis no es el resumen de la nota.

Trefis (por ``finnhub:Yahoo``) manda como contenido «Today's big story: …», el titular de su portada:
la opinión lo recibía como ``resumen`` de una nota que habla de otra cosa. Ahora va ``null``, como el
de una fuente que no trae resumen. El clasificador no se tocó: sin ese contenido, de las seis notas de
la empresa con relevancia de 0,2 o menos sólo tres pasan de 0,2, y el criterio fijado antes pedía cinco
(``docs/trefis_encabezado_t516_2026-12-11.md``).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from analysis import opinion_claude as oc
from analysis.news_digest import _Row, contenido_de_la_nota

_REPO = Path(__file__).resolve().parent.parent
_ET = timezone(timedelta(hours=-5))
_TREFIS = "Today's big story: Anthropic IPO: Priced For 2031, Or 2036."


def _fila(contenido: str | None) -> _Row:
    return _Row(
        id=1,
        ticker="AVGO",
        title="Is Broadcom Stock's Drop A Chance To Buy?",
        source="finnhub:Yahoo",
        url=None,
        published_at=datetime(2026, 12, 10, 15, 0),
        event_type="stock_movement",
        sentiment="neutral",
        classifier_confidence=0.9,
        sentiment_score=0.0,
        classified_by="ollama-7n",
        relevance=0.9,
        content=contenido,
    )


@pytest.mark.parametrize(
    "texto",
    [
        _TREFIS,
        "Today’s big story: Nvidia Added $954 Billion In A Day.",  # con el apóstrofo tipográfico
        "  today's BIG story:   Anthropic Below Its IPO Price.",  # espacios y mayúsculas
    ],
)
def test_el_encabezado_del_sitio_no_es_el_resumen(texto):
    assert contenido_de_la_nota(texto) is None
    assert oc.resumen(texto) is None


@pytest.mark.parametrize(
    "texto",
    [
        "Broadcom fell 9% after guidance. Today's big story: the AI capex debate.",  # no al principio
        "Today's biggest story is Broadcom's guidance.",  # otra frase
    ],
)
def test_un_contenido_de_la_nota_queda(texto):
    assert contenido_de_la_nota(texto) == texto
    assert oc.resumen(texto) == texto


def test_la_opinion_lo_recibe_null():
    (n,) = oc._noticias_para_claude([_fila(_TREFIS)], None, _ET)[0]
    assert n["resumen"] is None  # antes: el titular de Anthropic
    (n,) = oc._noticias_para_claude([_fila("Broadcom guided above consensus.")], None, _ET)[0]
    assert n["resumen"] == "Broadcom guided above consensus."


def test_la_version_de_datos_lo_registra():
    assert oc.VERSION_DATOS >= 30


def test_el_3_de_6_del_doc_es_el_de_la_muestra():
    """El doc dice cuántas de las notas de la empresa pasan de 0,2 sin el contenido; se recalcula."""
    datos = json.loads((_REPO / "docs" / "t516_trefis_rotuladas.json").read_text(encoding="utf-8"))
    filas = datos["noticias"]
    assert len(filas) == 40
    perdidas = [f for f in filas if f["de_la_empresa"] == "si" and f["relevancia_guardada"] <= 0.2]
    pasan = sum(f["relevancia_sin_contenido"] > 0.2 for f in perdidas)
    de_otra = [f for f in filas if f["de_la_empresa"] == "no"]
    doc = (_REPO / "docs" / "trefis_encabezado_t516_2026-12-11.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*Pasan de 0,2 (\d+) de las (\d+):\*\*", doc)
    assert m, "el doc no dice cuántas pasan"
    assert (int(m.group(1)), int(m.group(2))) == (pasan, len(perdidas))
    # El criterio fijado antes: al menos 5. No pasa, y por eso el clasificador no se tocó.
    assert pasan < 5
    assert not any(f["relevancia_sin_contenido"] > 0.2 for f in de_otra)
