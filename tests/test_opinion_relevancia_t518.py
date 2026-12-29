"""Tarea 518 — la relevancia de qwen mide a la vez si la noticia es de la empresa y si le importa, y
la opinión lo dice con la proporción medida.

``docs/t518_descartadas_rotuladas.json`` tiene 140 noticias descartadas (relevancia de 0,2 o menos),
rotuladas a mano en dos estratos. La proporción del prompt y la del doc se recalculan acá, ponderadas
por el tamaño de cada estrato, y se comparan como números.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import analysis.opinion_claude as oc
from data.catalyst_classifier import _LLM_SYSTEM

_DOCS = Path(__file__).resolve().parent.parent / "docs"


def _muestra() -> dict:
    return json.loads((_DOCS / "t518_descartadas_rotuladas.json").read_text(encoding="utf-8"))


def proporcion_ponderada(muestra: dict, rotulo: str = "si") -> float:
    """Qué parte de lo descartado lleva ``rotulo``, con cada estrato pesado por su población."""
    total = sum(e["poblacion"] for e in muestra["estratos"].values())
    suma = 0.0
    for nombre, estrato in muestra["estratos"].items():
        filas = [f for f in muestra["noticias"] if f["estrato"] == nombre]
        suma += estrato["poblacion"] * sum(f["de_la_empresa"] == rotulo for f in filas) / len(filas)
    return suma / total


def test_la_muestra_es_la_declarada():
    m = _muestra()
    assert Counter(f["estrato"] for f in m["noticias"]) == {"A": 100, "B": 40}
    assert len({f["id"] for f in m["noticias"]}) == 140
    for f in m["noticias"]:
        assert f["relevance"] <= oc.RELEVANCIA_DE_OTRA, f
        assert f["de_la_empresa"] in {"si", "parcial", "no"}, f
        assert isinstance(f["de_peso"], bool) == (f["de_la_empresa"] == "si"), f


def test_el_prompt_y_el_doc_citan_la_proporcion_de_la_muestra():
    p = 100 * proporcion_ponderada(_muestra())
    assert p < 10  # el criterio fijado antes: con 10 % o más se probaba cambiar el clasificador
    m = re.search(r"cerca del (\d+) % son de ésta", oc.SYSTEM_PROMPT)
    assert m and int(m.group(1)) == round(p)
    n = re.search(r"medido a mano sobre (\d+)\)", oc.SYSTEM_PROMPT)
    assert n and int(n.group(1)) == len(_muestra()["noticias"])
    doc = (_DOCS / "relevancia_materialidad_t518_2026-12-29.md").read_text(encoding="utf-8")
    d = re.search(r"Ponderado: ([\d,]+) %", doc)
    assert d and float(d.group(1).replace(",", ".")) == round(p, 1)


def test_la_ponderacion_usa_la_poblacion_y_no_la_muestra():
    """CONTROL, con estratos donde ponderar y no ponderar dan distinto."""
    m = {
        "estratos": {"A": {"poblacion": 100}, "B": {"poblacion": 900}},
        "noticias": [
            {"estrato": "A", "de_la_empresa": "si"},
            {"estrato": "A", "de_la_empresa": "no"},
            {"estrato": "B", "de_la_empresa": "no"},
        ],
    }
    assert proporcion_ponderada(m) == 0.05  # sin ponderar daría 1/3


def test_el_prompt_dice_las_dos_cosas_que_mide_la_relevancia():
    # Si la rúbrica de qwen deja de pedir las dos cosas, el prompt de la opinión hay que revisarlo.
    assert "actually about and material to the GIVEN ticker" in _LLM_SYSTEM
    assert "mide a la vez si la noticia es de la empresa y si le importa" in oc.SYSTEM_PROMPT


def test_la_version_de_datos_lo_registra():
    assert oc.VERSION_DATOS >= 31
