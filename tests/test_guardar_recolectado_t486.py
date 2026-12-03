"""Tarea 486 — la app no usa ``scripts/`` como librería: lo que importa de ahí son jobs, y están dichos.

**Qué pasaba.** ``data/nube_sync.py`` (la importación de la nube) y ``analysis/opinion_claude.py``
(las noticias a demanda) guardaban con ``_insert_news_if_new`` y ``_insert_estimate_if_new_today``,
dos funciones **privadas** de ``scripts/harvest_catalysts.py``: un cambio en el harvest podía
romperlas sin que ningún test del harvest lo viera. Se mudaron tal cual a
``data/guardar_recolectado.py`` —con el dedup de URL y el de la nota repetida a < 24 h— y
pierden el ``_``; el script las re-exporta con los dos nombres y las llama **por el módulo**.

**Lo que la app sí importa de ``scripts/`` son jobs**, y eso queda como patrón: el scheduler y
``news_digest`` corren en el proceso de la app lo mismo que se corre a mano (``main`` del harvest
y de la clasificación, ``run_build``, ``archivar``, ``refresh_dashboard``) y dos preguntas
sobre el estado de su job (``harvest_pide_reintento``, ``targets_ready``). Un job vive en
``scripts/`` porque también se corre solo; lo que es librería, no.

Lo que se fija:

1. Ningún módulo de la app (los paquetes del repo menos ``scripts/`` y ``tests/``, más
   ``alembic/`` y ``main.py``) importa un nombre privado de ``scripts/``.
2. Lo que la app importa de ``scripts/`` es exactamente ``JOBS_DE_SCRIPTS``: uno nuevo se
   declara acá, y uno que deja de importarse se borra (la lista no puede quedar de adorno).
3. El script re-exporta **el mismo objeto** de cada nombre mudado, y los dos de antes.
4. **La trampa del re-export (la de la 483):** ningún test parchea en el script un nombre que
   se mudó. El harvest llama a ``guardar_recolectado.insert_…``: un parche en
   ``scripts.harvest_catalysts`` no lo ve nadie. Pasaba en dos tests (356 y 363), que fallaron
   al mudar y ahora parchean el módulo dueño.

**Lo que no se decide acá, dicho:** la regla de la 462 es runner → runner. Los scripts que no
son runners y les prestan a otros scripts (``releer_validez_t479.marcos`` a
``medir_caida_t481``, ``medir_tajada_t464`` a dos, el lector de ``precompute_pit_risk_score``
a ``run_ranking_t21``…) quedan como están: son la misma capa —investigación que se corre a
mano— y no invierten nada. Lo que la 483 y ésta cierran es que la **app** dependa de un script.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from data import guardar_recolectado as gr
from tests.test_librerias_de_scripts_t483 import _modulos_importados, parchea_lo_mudado

_REPO = Path(__file__).resolve().parent.parent
_SCRIPT = "scripts.harvest_catalysts"
_LIB = "data.guardar_recolectado"
_NOMBRES_DE_ANTES = {
    "_insert_news_if_new": "insert_news_if_new",
    "_insert_estimate_if_new_today": "insert_estimate_if_new_today",
}

# Lo que la app importa de scripts/, y quién: todos jobs (o preguntas sobre el estado de su job).
JOBS_DE_SCRIPTS = {
    "scripts.archive_price_cache.DEFAULT_KEEP_DAYS": {"paper_trading/scheduler.py"},
    "scripts.archive_price_cache.archivar": {"paper_trading/scheduler.py"},
    "scripts.build_surprise_profiles.run_build": {"paper_trading/scheduler.py"},
    "scripts.classify_catalysts.main": {"analysis/news_digest.py"},
    "scripts.harvest_catalysts.harvest_pide_reintento": {
        "analysis/news_digest.py",
        "paper_trading/scheduler.py",
    },
    "scripts.harvest_catalysts.main": {"analysis/news_digest.py"},
    "scripts.refresh_dashboard.refresh_dashboard": {"paper_trading/scheduler.py"},
    "scripts.refresh_dashboard.targets_ready": {"paper_trading/scheduler.py"},
}


def _archivos_de_la_app(raiz: Path = _REPO) -> list[Path]:
    paquetes = [
        d
        for d in sorted(raiz.iterdir())
        if (d / "__init__.py").exists() and d.name not in ("scripts", "tests")
    ]
    out = [
        p
        for d in [*paquetes, raiz / "alembic"]
        for p in sorted(d.rglob("*.py"))
        if "__pycache__" not in p.parts
    ]
    return [*out, raiz / "main.py"]


def importado_de_scripts(texto: str) -> list[tuple[int, str]]:
    """``(línea, "scripts.<script>.<nombre>")`` de cada nombre que el texto importa de un script."""
    out = []
    for n in ast.walk(ast.parse(texto)):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("scripts."):
            out += [(n.lineno, f"{n.module}.{a.name}") for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module == "scripts":
            out += [(n.lineno, f"scripts.{a.name}") for a in n.names]  # un script entero
        elif isinstance(n, ast.Import):
            out += [(n.lineno, a.name) for a in n.names if a.name.startswith("scripts.")]
    return sorted(out)  # ast.walk va a lo ancho: los anidados salen al final


def _lo_que_la_app_importa_de_scripts(raiz: Path = _REPO) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for p in _archivos_de_la_app(raiz):
        for _, nombre in importado_de_scripts(p.read_text(encoding="utf-8")):
            out.setdefault(nombre, set()).add(p.relative_to(raiz).as_posix())
    return out


# ── 1 y 2. Lo que la app importa de scripts/ ─────────────────────────────────


def test_la_poblacion_no_esta_vacia():
    archivos = {p.relative_to(_REPO).parts[0] for p in _archivos_de_la_app()}
    assert {"analysis", "data", "paper_trading", "ui", "database", "alembic", "main.py"} <= archivos
    assert len(_archivos_de_la_app()) >= 150


def test_la_app_no_importa_nombres_privados_de_scripts():
    privados = {
        n: q for n, q in _lo_que_la_app_importa_de_scripts().items() if n.rsplit(".", 1)[1].startswith("_")
    }
    assert not privados, (
        f"la app importa un nombre privado de un script: va a data/ o analysis/ (tarea 486): {privados}"
    )


def test_lo_que_la_app_importa_de_scripts_es_la_lista_declarada():
    real = _lo_que_la_app_importa_de_scripts()
    assert real == JOBS_DE_SCRIPTS, (
        "lo que la app importa de scripts/ no es lo declarado en JOBS_DE_SCRIPTS (tarea 486). Si es un "
        "job nuevo, declararlo; si es librería, va a data/ o analysis/. "
        f"Sin declarar: { {k: v for k, v in real.items() if JOBS_DE_SCRIPTS.get(k) != v} }; "
        f"declarado y ya no: { {k: v for k, v in JOBS_DE_SCRIPTS.items() if real.get(k) != v} }"
    )


def test_CONTRAPRUEBA_el_barrido_ve_las_formas_de_importar_un_script(tmp_path):
    texto = (
        "def f():\n    from scripts.harvest_catalysts import _insert_news_if_new\n"
        "import scripts.refresh_dashboard as rd\n"
        "from scripts import harvest_catalysts\n"
        "from data.guardar_recolectado import insert_news_if_new\n"
    )
    assert importado_de_scripts(texto) == [
        (2, "scripts.harvest_catalysts._insert_news_if_new"),
        (3, "scripts.refresh_dashboard"),
        (4, "scripts.harvest_catalysts"),
    ]
    # Y el barrido sobre un repo de mentira encuentra el privado anidado.
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "data" / "x.py").write_text(texto, encoding="utf-8")
    (tmp_path / "alembic").mkdir()
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    assert _lo_que_la_app_importa_de_scripts(tmp_path)["scripts.harvest_catalysts._insert_news_if_new"] == {
        "data/x.py"
    }


# ── 3. El re-export ──────────────────────────────────────────────────────────


def _definidos() -> list[str]:
    arbol = ast.parse(Path(gr.__file__).read_text(encoding="utf-8"))
    out = []
    for n in arbol.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.append(n.name)
        elif isinstance(n, ast.Assign):
            out += [t.id for t in n.targets if isinstance(t, ast.Name)]
    return [x for x in out if x != "log"]  # el logger es de cada módulo


def test_el_script_reexporta_EL_MISMO_objeto():
    hc = importlib.import_module(_SCRIPT)
    nombres = _definidos()
    assert {
        "canonical_url",
        "insert_news_if_new",
        "insert_estimate_if_new_today",
        "_duplicado_cercano",
    } <= set(nombres)
    distintos = [n for n in nombres if getattr(hc, n, None) is not getattr(gr, n)]
    distintos += [v for v, n in _NOMBRES_DE_ANTES.items() if getattr(hc, v, None) is not getattr(gr, n)]
    assert not distintos, f"{_SCRIPT} no re-exporta el objeto de {_LIB}: {distintos}"


def test_el_modulo_no_importa_de_scripts():
    importados = [m for _, m in _modulos_importados(Path(gr.__file__).read_text(encoding="utf-8"))]
    assert not [m for m in importados if m == "scripts" or m.startswith("scripts.")]


def test_el_harvest_llama_por_el_modulo(test_db, monkeypatch):
    """Un parche en el módulo dueño lo ve el harvest: si llamara al nombre re-exportado, no."""
    from datetime import datetime

    from data.news_sources import EstimateSnapshot, _CollectResult

    hc = importlib.import_module(_SCRIPT)
    vistos = []
    monkeypatch.setattr(
        gr, "insert_estimate_if_new_today", lambda s, snap, hoy, **kw: vistos.append(snap.metric)
    )

    def colector(ticker, fuentes):
        res = _CollectResult()
        res.estimates.append(EstimateSnapshot(ticker, "eps", "0q", 1.0, 10))
        return res

    hc.harvest(["AAA"], collector=colector, now=datetime(2026, 12, 3, 21, 0), budget_seconds=0)
    assert vistos == ["eps"]


# ── 4. La trampa del re-export ────────────────────────────────────────────────


def _mudados() -> dict[str, set[str]]:
    return {_SCRIPT: set(_definidos()) | set(_NOMBRES_DE_ANTES)}


def test_ningun_test_parchea_en_el_script_un_nombre_que_se_mudo():
    mudados = _mudados()
    culpables = {
        p.name: r
        for p in sorted((_REPO / "tests").glob("test_*.py"))
        if p.name != Path(__file__).name and (r := parchea_lo_mudado(p.read_text(encoding="utf-8"), mudados))
    }
    assert not culpables, (
        "parchean en el script un nombre que vive en data/guardar_recolectado.py: el harvest, la nube "
        f"y la opinión no ven el parche (tarea 486). Parchear el módulo dueño: {culpables}"
    )


@pytest.mark.parametrize(
    "texto",
    [
        "from scripts import harvest_catalysts as hc\nmonkeypatch.setattr(hc, '_insert_estimate_if_new_today', f)\n",
        "import scripts.harvest_catalysts as hc\nmonkeypatch.setattr(hc, 'canonical_url', f)\n",
        "monkeypatch.setattr('scripts.harvest_catalysts.insert_news_if_new', f)\n",
    ],
)
def test_CONTRAPRUEBA_la_trampa_se_ve(texto):
    assert parchea_lo_mudado(texto, _mudados())


def test_CONTRAPRUEBA_lo_que_se_quedo_en_el_script_se_parchea_ahi():
    texto = "from scripts import harvest_catalysts as hc\nmonkeypatch.setattr(hc, 'resolve_universe', f)\n"
    assert parchea_lo_mudado(texto, _mudados()) == []
    dueno = "from data import guardar_recolectado as gr\nmonkeypatch.setattr(gr, 'insert_news_if_new', f)\n"
    assert parchea_lo_mudado(dueno, _mudados()) == []
