"""Tarea 517 — qué parte de las noticias que qwen rotula ``analyst_rating`` son columnas.

Se midió sobre 120 al azar de la base, rotuladas a mano (``docs/t517_analyst_rating_rotuladas.json``):
el 44 % son columnas. El clasificador no se tocó porque nada de la app consume la reacción histórica
por tipo (``data/catalyst/historical_reaction.json``, de junio): el doc lo dice, y el último test
lo vigila, porque si algo empieza a consumirla hay que medir esa reacción sin las columnas.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_MUESTRA = _REPO / "docs" / "t517_analyst_rating_rotuladas.json"
_DOC = _REPO / "docs" / "analyst_rating_columnas_t517_2026-12-23.md"


def _noticias() -> list[dict]:
    return json.loads(_MUESTRA.read_text(encoding="utf-8"))["noticias"]


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float, float]:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, c - h, c + h


def _pct(x: float) -> int:
    return round(x * 100)


def test_la_muestra_es_la_del_pre_registro():
    filas = _noticias()
    assert len(filas) == 120
    assert len({f["id"] for f in filas}) == 120
    assert {f["rotulo"] for f in filas} <= {"recomendacion", "columna", "dudosa"}
    assert all(isinstance(f["otra_empresa"], bool) and f["nota"] for f in filas)


def test_las_proporciones_del_doc_son_las_de_la_muestra():
    filas = _noticias()
    n = len(filas)
    col = sum(f["rotulo"] == "columna" for f in filas)
    dud = sum(f["rotulo"] == "dudosa" for f in filas)
    doc = _DOC.read_text(encoding="utf-8")

    m = re.search(
        r"\*\*Columnas: (\d+) de (\d+), el (\d+) %\*\* \(IC95 % de Wilson, de (\d+) % a (\d+) %\)", doc
    )
    assert m, "el doc no dice la proporción de columnas con su intervalo"
    p, lo, hi = _wilson(col, n)
    assert tuple(map(int, m.groups())) == (col, n, _pct(p), _pct(lo), _pct(hi))

    m = re.search(r"Contando las dudosas, el (\d+) % \(de (\d+) % a (\d+) %\)", doc)
    assert m, "el doc no dice la proporción con las dudosas"
    p, lo, hi = _wilson(col + dud, n)
    assert tuple(map(int, m.groups())) == (_pct(p), _pct(lo), _pct(hi))


def test_es_grande_segun_el_umbral_fijado_antes():
    """El pre-registro llamó «grande» al 25 % o más; el paso 2 igual no corre (ver el test siguiente)."""
    filas = _noticias()
    assert sum(f["rotulo"] == "columna" for f in filas) / len(filas) >= 0.25


def _codigo() -> dict[str, str]:
    return {
        str(p.relative_to(_REPO)).replace("\\", "/"): p.read_text(encoding="utf-8")
        for carpeta in ("analysis", "config", "data", "database", "paper_trading", "scripts", "ui")
        for p in (_REPO / carpeta).rglob("*.py")
    } | {"main.py": (_REPO / "main.py").read_text(encoding="utf-8")}


def test_nada_de_la_app_consume_la_reaccion_por_tipo():
    """Si esto se rompe, la decisión de la 517 queda sin su premisa: antes de usar la reacción por
    tipo, medir la de ``analyst_rating`` sin las columnas (la muestra rotulada sirve) y ver la 522."""
    codigo = _codigo()
    lectores = sorted(r for r, t in codigo.items() if "historical_reaction.json" in t)
    assert lectores == ["scripts/build_historical_reaction.py", "scripts/run_catalyst_exit_veto_backtest.py"]
    inyecta = sorted(
        r for r, t in codigo.items() if re.search(r"catalyst_signal_provider\s*=\s*(?!None)\w", t)
    )
    assert inyecta == [], f"alguien le inyecta la señal del catalizador al motor: {inyecta}"


def test_CONTROL_el_vigia_ve_una_inyeccion():
    """El patrón del test anterior tiene que ver una inyección de verdad, y no un default ``None``."""
    patron = r"catalyst_signal_provider\s*=\s*(?!None)\w"
    assert re.search(patron, "run_scan(acc, catalyst_signal_provider=proveedor_real)")
    assert not re.search(patron, "    catalyst_signal_provider: CatalystSignalProvider | None = None,")
    assert not re.search(patron, "def f(catalyst_signal_provider=None):")
