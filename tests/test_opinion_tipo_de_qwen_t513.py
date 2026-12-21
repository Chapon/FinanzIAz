"""Tarea 513 — el prompt de la opinión dice que el tipo de cada noticia sale del mismo clasificador
que el tono, y cuánto erra, con las tasas de la muestra rotulada a mano.

``docs/t513_muestra_rotulada.json`` tiene 130 noticias de qwen rotuladas (de la empresa o no; el
tipo ok, errado o dudoso); ``docs/tipo_relevancia_qwen_t513_2026-12-11.md`` cuenta cómo. Las tasas
del prompt se recalculan acá desde la muestra, y se comparan como números, no como texto.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import analysis.opinion_claude as oc
from analysis.opinion_claude import SYSTEM_PROMPT
from data.catalyst_taxonomy import EVENT_TYPE_SET

_MUESTRA = Path(__file__).resolve().parent.parent / "docs" / "t513_muestra_rotulada.json"
_UMBRAL = 0.2  # RELEVANCIA_DE_OTRA, la 452: con 0,2 o menos, de otra empresa


def _noticias() -> list[dict]:
    return json.loads(_MUESTRA.read_text(encoding="utf-8"))["noticias"]


def _pct(k: int, n: int) -> int:
    return round(100 * k / n)


def tasas(noticias: list[dict]) -> dict[str, int]:
    """Las tres tasas que cita el prompt, en puntos porcentuales enteros."""
    altas = [f for f in noticias if f["relevance"] > _UMBRAL]
    se_cuela = sum(f["de_la_empresa"] == "no" for f in altas)
    errado = sum(f["tipo"] == "errado" for f in noticias)
    dudoso = sum(f["tipo"] == "dudoso" for f in noticias)
    return {
        "se_cuela": _pct(se_cuela, len(altas)),
        "n": len(noticias),
        "tipo_errado": _pct(errado, len(noticias)),
        "tipo_errado_o_dudoso": _pct(errado + dudoso, len(noticias)),
    }


def _oracion_del_clasificador() -> str:
    """La regla del prompt que habla del clasificador de las noticias."""
    reglas = SYSTEM_PROMPT.split("\n- ")
    candidatas = [r for r in reglas if r.startswith("Cada noticia trae")]
    assert len(candidatas) == 1, candidatas
    return candidatas[0]


def tasas_del_prompt(texto: str) -> dict[str, int]:
    m1 = re.search(r"el (\d+) % de una muestra rotulada a mano de (\d+)\)", texto)
    m2 = re.search(r"El tipo erra en el (\d+) % de esa muestra \((\d+) % contando los dudosos\)", texto)
    assert m1 and m2, texto
    return {
        "se_cuela": int(m1.group(1)),
        "n": int(m1.group(2)),
        "tipo_errado": int(m2.group(1)),
        "tipo_errado_o_dudoso": int(m2.group(2)),
    }


def test_la_muestra_tiene_al_menos_100_y_las_de_la_501():
    noticias = _noticias()
    assert len(noticias) >= 100
    assert len({f["id"] for f in noticias}) == len(noticias)
    # Las 37 de la 501 menos el 8-K de MARA, que lo clasificó la heurística.
    assert sum(f["origen"] == "muestra501" for f in noticias) == 36
    assert all(f["classified_by"].startswith("ollama") for f in noticias)


def test_los_rotulos_son_validos_y_coherentes():
    for f in _noticias():
        assert f["de_la_empresa"] in {"si", "parcial", "no"}, f
        assert f["tipo"] in {"ok", "errado", "dudoso"}, f
        assert f["tipo_que_corresponde"] in EVENT_TYPE_SET, f
        # «ok» es que el rotulador le habría puesto el mismo tipo; si no, otro.
        assert (f["tipo"] == "ok") == (f["tipo_que_corresponde"] == f["event_type"]), f


def test_el_prompt_dice_que_el_tipo_sale_del_mismo_clasificador():
    oracion = _oracion_del_clasificador()
    assert oracion.startswith("Cada noticia trae tipo y relevancia_0_a_1, del mismo clasificador que el tono")
    # La presentación de los datos también lo nombra.
    intro = SYSTEM_PROMPT[: SYSTEM_PROMPT.index("Reglas:")]
    assert re.search(r"su tono, su tipo y su relevancia clasificados por un modelo\s+local", intro), intro
    # La definición de los dos tipos que más erran, y qué hacer.
    assert "analyst_rating, que es la recomendación o el precio objetivo de un analista" in oracion
    assert "earnings_results, que es el balance publicado" in oracion
    assert "juzgá el tipo por el título" in oracion


def test_las_tasas_del_prompt_son_las_de_la_muestra():
    assert tasas_del_prompt(_oracion_del_clasificador()) == tasas(_noticias())


def test_el_calculo_de_las_tasas_cuenta_lo_que_dice():
    """CONTROL del instrumento, con datos donde contar bien y contar mal dan distinto."""
    base = {"classified_by": "ollama-7n", "event_type": "other", "tipo_que_corresponde": "other"}
    noticias = [
        {**base, "relevance": 1.0, "de_la_empresa": "no", "tipo": "errado"},
        {**base, "relevance": 0.8, "de_la_empresa": "parcial", "tipo": "dudoso"},
        {**base, "relevance": 0.5, "de_la_empresa": "si", "tipo": "ok"},
        {**base, "relevance": 0.3, "de_la_empresa": "si", "tipo": "ok"},
        # 0,2 justo es «de otra empresa» para la app: no entra en lo que se cuela.
        {**base, "relevance": 0.2, "de_la_empresa": "no", "tipo": "ok"},
    ]
    assert tasas(noticias) == {"se_cuela": 25, "n": 5, "tipo_errado": 20, "tipo_errado_o_dudoso": 40}


def test_la_version_de_datos_lo_registra():
    assert oc.VERSION_DATOS >= 29
