"""Tarea 483 — lo que dos scripts que no son runners les prestaban a otros vive en ``data/`` y ``analysis/``.

**Qué pasaba.** La 462 sacó de los runners lo que se prestaban entre ellos; su regla era runner →
runner. Quedaban dos scripts que no son runners y hacían de librería: el productor del store de
señales PIT, ``scripts/precompute_pit_signals.py``, cuyo lector del store (``_out_path``,
``_load_existing``) importaban ``analysis/harness_config.py`` y cinco módulos de
``analysis/investigacion/``, y ``scripts/baseline_metrics.py``, cuyas métricas de cuenta
importaban once scripts. La capa de análisis importaba de ``scripts/``. Y 42 scripts importaban
``parse_universe_file`` del productor, que la re-exportaba desde ``analysis.harness_config``.

**La mudanza** fue tal cual —mismo código, mismos nombres—: el lector del store a
``data/senales_pit.py`` y las métricas a ``analysis/metricas_de_cuenta.py``; cada script
re-exporta lo suyo. Lo que se fija acá:

1. ``analysis/harness_config.py`` y los dos módulos nuevos no importan de ``scripts/``, a ninguna
   profundidad (los dos imports de ``harness_config`` eran diferidos, dentro de funciones).
2. Fuera de ``tests/``, nadie importa de los dos scripts: se importa de donde vive.
3. Cada script re-exporta **el mismo objeto**.
4. **La trampa del re-export:** ningún test parchea en el script un nombre que se mudó. Parchear
   ``scripts.precompute_pit_signals.OUT_DIR`` cambia el nombre del script, y ``_out_path`` lee el
   ``OUT_DIR`` de ``data.senales_pit``: el test leería el store **real**. Pasaba en dos archivos de
   test, que ahora parchean el módulo dueño.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent

# script → módulo al que se mudó lo que presta
MUDANZAS = {
    "scripts.precompute_pit_signals": "data.senales_pit",
    "scripts.baseline_metrics": "analysis.metricas_de_cuenta",
}
_NO_IMPORTAN_DE_SCRIPTS = (
    _REPO / "analysis" / "harness_config.py",
    _REPO / "data" / "senales_pit.py",
    _REPO / "analysis" / "metricas_de_cuenta.py",
)


def _modulos_importados(texto: str) -> list[tuple[int, str]]:
    """``(línea, módulo)`` de cada import del texto, a cualquier profundidad."""
    out = []
    for n in ast.walk(ast.parse(texto)):
        if isinstance(n, ast.ImportFrom) and n.module:
            out.append((n.lineno, n.module))
            out += [(n.lineno, f"{n.module}.{a.name}") for a in n.names]
        elif isinstance(n, ast.Import):
            out += [(n.lineno, a.name) for a in n.names]
    return out


def importa_de_scripts(texto: str) -> list[int]:
    return sorted({ln for ln, m in _modulos_importados(texto) if m == "scripts" or m.startswith("scripts.")})


def importa_de(texto: str, modulos) -> list[int]:
    return sorted({ln for ln, m in _modulos_importados(texto) if m in modulos})


def _fuera_de_tests() -> list[Path]:
    out = []
    for raiz in ("scripts", "analysis", "data", "paper_trading", "ui", "config", "database"):
        out += [p for p in sorted((_REPO / raiz).rglob("*.py")) if "__pycache__" not in p.parts]
    return [*out, _REPO / "main.py"]


# ── 1 y 2. Quién importa de dónde ─────────────────────────────────────────────


@pytest.mark.parametrize("path", _NO_IMPORTAN_DE_SCRIPTS, ids=lambda p: p.name)
def test_no_importa_de_scripts(path):
    lineas = importa_de_scripts(path.read_text(encoding="utf-8"))
    assert not lineas, f"{path.name} importa de scripts/ (líneas {lineas}): la capa se invierte otra vez"


def test_fuera_de_tests_nadie_importa_de_los_dos_scripts():
    culpables = {
        p.relative_to(_REPO).as_posix(): lineas
        for p in _fuera_de_tests()
        if (lineas := importa_de(p.read_text(encoding="utf-8"), MUDANZAS))
        and p.relative_to(_REPO).with_suffix("").as_posix().replace("/", ".") not in MUDANZAS
    }
    assert not culpables, (
        f"importan de un script lo que vive en {sorted(MUDANZAS.values())} (tarea 483): {culpables}"
    )


def test_CONTRAPRUEBA_el_barrido_ve_un_import_anidado_y_las_dos_formas():
    anidado = "def f():\n    from scripts.precompute_pit_signals import _load_existing\n    return 1\n"
    assert importa_de_scripts(anidado) == [2]
    assert importa_de(anidado, MUDANZAS) == [2]
    assert importa_de("import scripts.baseline_metrics as bm\n", MUDANZAS) == [1]
    assert importa_de("from scripts import baseline_metrics\n", MUDANZAS) == [1]
    assert importa_de("from data.senales_pit import _out_path\n", MUDANZAS) == []
    assert importa_de_scripts("from data.senales_pit import _out_path\n") == []


# ── 3. El re-export ──────────────────────────────────────────────────────────


def _definidos(modulo: str) -> list[str]:
    arbol = ast.parse(Path(importlib.import_module(modulo).__file__).read_text(encoding="utf-8"))
    out = []
    for n in arbol.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.append(n.name)
        elif isinstance(n, ast.Assign):
            out += [t.id for t in n.targets if isinstance(t, ast.Name)]
    return [x for x in out if x != "_HERE"]  # el directorio de cada módulo es suyo


@pytest.mark.parametrize("script", sorted(MUDANZAS))
def test_el_script_reexporta_EL_MISMO_objeto(script):
    lib = importlib.import_module(MUDANZAS[script])
    mod = importlib.import_module(script)
    nombres = _definidos(MUDANZAS[script])
    assert nombres, f"{MUDANZAS[script]} no define nada: el barrido no mira lo que tiene que mirar"
    distintos = [n for n in nombres if getattr(mod, n, None) is not getattr(lib, n)]
    assert not distintos, f"{script} no re-exporta el objeto de {MUDANZAS[script]}: {distintos}"


# ── 4. La trampa del re-export ────────────────────────────────────────────────


def parchea_lo_mudado(texto: str, mudados: dict[str, set[str]]) -> list[str]:
    """Los ``setattr`` de un test sobre un script, de un nombre que se mudó de ese script."""
    alias = {}
    for n in ast.walk(ast.parse(texto)):
        if isinstance(n, ast.Import):
            alias |= {a.asname or a.name: a.name for a in n.names if a.name in mudados}
        elif isinstance(n, ast.ImportFrom) and n.module == "scripts":
            alias |= {
                a.asname or a.name: f"scripts.{a.name}" for a in n.names if f"scripts.{a.name}" in mudados
            }
    out = []
    for n in ast.walk(ast.parse(texto)):
        if not (
            isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", None)) == "setattr"
        ):
            continue
        a = n.args
        if len(a) >= 2 and isinstance(a[0], ast.Name) and a[0].id in alias and isinstance(a[1], ast.Constant):
            if a[1].value in mudados[alias[a[0].id]]:
                out.append(f"{alias[a[0].id]}.{a[1].value}")
        elif a and isinstance(a[0], ast.Constant) and isinstance(a[0].value, str):
            modulo, _, nombre = a[0].value.rpartition(".")
            if nombre in mudados.get(modulo, ()):
                out.append(a[0].value)
    return out


def _mudados() -> dict[str, set[str]]:
    return {s: set(_definidos(lib)) for s, lib in MUDANZAS.items()}


def test_ningun_test_parchea_en_el_script_un_nombre_que_se_mudo():
    mudados = _mudados()
    culpables = {
        p.name: r
        for p in sorted((_REPO / "tests").glob("test_*.py"))
        if p.name != Path(__file__).name and (r := parchea_lo_mudado(p.read_text(encoding="utf-8"), mudados))
    }
    assert not culpables, (
        "parchean en el script un nombre que vive en otro módulo: lo que lo usa no ve el parche y lee "
        f"lo real (tarea 483). Parchear el módulo dueño: {culpables}"
    )


def test_CONTRAPRUEBA_la_trampa_se_ve_en_sus_tres_formas():
    mudados = _mudados()
    assert "OUT_DIR" in mudados["scripts.precompute_pit_signals"]
    alias = "import scripts.precompute_pit_signals as pre\nmonkeypatch.setattr(pre, 'OUT_DIR', tmp)\n"
    assert parchea_lo_mudado(alias, mudados) == ["scripts.precompute_pit_signals.OUT_DIR"]
    desde = "from scripts import baseline_metrics as bm\nmonkeypatch.setattr(bm, 'load_fills', f)\n"
    assert parchea_lo_mudado(desde, mudados) == ["scripts.baseline_metrics.load_fills"]
    cadena = "monkeypatch.setattr('scripts.precompute_pit_signals._load_existing', f)\n"
    assert parchea_lo_mudado(cadena, mudados) == ["scripts.precompute_pit_signals._load_existing"]
    # Lo que se quedó en el script se puede parchear ahí, y el módulo dueño también.
    quieto = "import scripts.precompute_pit_signals as pre\nmonkeypatch.setattr(pre, 'DEFAULT_UNIVERSE', x)\n"
    assert parchea_lo_mudado(quieto, mudados) == []
    dueno = "import data.senales_pit as pre\nmonkeypatch.setattr(pre, 'OUT_DIR', tmp)\n"
    assert parchea_lo_mudado(dueno, mudados) == []
