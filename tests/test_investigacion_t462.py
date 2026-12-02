"""Tarea 462 — un runner no importa de otro runner.

Hasta la 462, 40 scripts importaban de otros scripts y lo compartido vivía en experimentos
cerrados: ``load_bars_signals`` en el runner de la T23 (lo importaban 15), ``SimCache`` y
``FOLDS`` en el de la T37, ``NO_STOP`` y ``summarise`` en el de la T26. Tocar un runner viejo
podía romper uno nuevo sin que el viejo supiera que tenía dependientes.

Ahora lo que un runner le presta a otros vive en ``analysis/investigacion/<runner>.py``,
mudado **tal cual** (mismo AST, y cada global resuelve al mismo objeto que antes: medido al
mudarlo), y el runner de origen lo re-exporta para que ``from scripts.run_x import y`` siga
andando en los tests y en los scripts que no son runners.

**Los guards que leen runners leen también lo que prestan.** Al mudar, siete guards que leían
el texto de un runner quedaron en rojo y uno se aflojó sin avisar: ``run_signal_exit_delay_t219``
se cayó de la población de ``simulate_portfolio`` de ``test_harness_config`` porque la llamada
estaba en ``correr_brazo``, que se mudó. Desde la 462 esos guards leen con
``tests/fuente_de_runner.py::leer`` (el runner más su módulo de ``analysis/investigacion/``, o sea
el archivo de antes de la mudanza), verificado test por test contra una lectura simulada del
archivo viejo. Los dos últimos tests de acá fijan que un guard nuevo no se olvide; desde la
483 valen también para los dos scripts que no son runners y prestaban
(``fuente_de_runner.PRESTAMOS_DE_SCRIPTS``): un test que lee ``precompute_pit_signals.py`` o
``baseline_metrics.py`` directo tampoco ve lo que se mudó.

**Lo que NO cubre, dicho:** los scripts que no son runners (``releer_validez_t479`` importa
módulos enteros de runners a propósito, para armar el marco de cada uno con su propio
``build_arms``), y los tests, que siguen importando de los runners por los re-exports.
"""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest

from tests.fuente_de_runner import lo_que_presta

_REPO = Path(__file__).resolve().parent.parent
_PAQUETE = _REPO / "analysis" / "investigacion"


def _importa_un_runner(nodo: ast.AST) -> str | None:
    """El runner que importa este nodo, o ``None``. Cuenta los anidados en funciones."""
    if isinstance(nodo, ast.ImportFrom) and nodo.module:
        if nodo.module.startswith("scripts.run_"):
            return nodo.module
        if nodo.module == "scripts":
            nombres = [a.name for a in nodo.names if a.name.startswith("run_")]
            return f"scripts.{nombres[0]}" if nombres else None
    if isinstance(nodo, ast.Import):
        for a in nodo.names:
            if a.name.startswith("scripts.run_"):
                return a.name
    return None


def imports_de_runners(archivos) -> list[str]:
    out = []
    for p in archivos:
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            mod = _importa_un_runner(n)
            if mod:
                out.append(f"{p.name}:{n.lineno} → {mod}")
    return out


def _runners(raiz: Path) -> list[Path]:
    return sorted((raiz / "scripts").glob("run_*.py"))


def test_ningun_runner_importa_de_otro_runner():
    violaciones = imports_de_runners(_runners(_REPO))
    assert not violaciones, (
        "un runner importa de otro: lo compartido va a analysis/investigacion/ (tarea 462):\n  "
        + "\n  ".join(violaciones)
    )


def test_la_libreria_no_importa_de_los_runners():
    """Si un módulo de ``analysis/investigacion/`` importara de un runner, el acople volvería
    por la puerta de atrás: el runner viejo seguiría teniendo dependientes sin saberlo."""
    violaciones = imports_de_runners(sorted(_PAQUETE.glob("*.py")))
    assert not violaciones, "\n  ".join(violaciones)


def test_la_poblacion_no_esta_vacia():
    """Un barrido que no mira nada pasa verde: hay más de 40 runners y 18 módulos mudados."""
    assert len(_runners(_REPO)) >= 40
    assert len([p for p in _PAQUETE.glob("*.py") if p.name != "__init__.py"]) >= 18


def test_CONTRAPRUEBA_el_barrido_ve_un_import_entre_runners(tmp_path):
    """Las cuatro formas de importar un runner, y una que no lo es."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "run_a_t1.py").write_text("from scripts.run_b_t2 import x\n", encoding="utf-8")
    (scripts / "run_c_t3.py").write_text(
        "def main():\n    from scripts.run_b_t2 import x\n    return x\n", encoding="utf-8"
    )
    (scripts / "run_d_t4.py").write_text("import scripts.run_b_t2 as b\n", encoding="utf-8")
    (scripts / "run_e_t5.py").write_text("from scripts import run_b_t2\n", encoding="utf-8")
    (scripts / "run_f_t6.py").write_text(
        "from scripts.precompute_pit_signals import parse_universe_file\n"
        "# from scripts.run_b_t2 import x  (un comentario no es un import)\n",
        encoding="utf-8",
    )
    acusados = {v.split(":")[0] for v in imports_de_runners(_runners(tmp_path))}
    assert acusados == {"run_a_t1.py", "run_c_t3.py", "run_d_t4.py", "run_e_t5.py"}


@pytest.mark.parametrize(
    "modulo",
    sorted(p.stem for p in _PAQUETE.glob("*.py") if p.name != "__init__.py"),
)
def test_el_runner_de_origen_reexporta_EL_MISMO_objeto(modulo):
    """``from scripts.run_<x> import y`` tiene que dar el objeto de la librería, no una copia:
    una copia divergiría en cuanto alguien edite uno de los dos."""
    lib = importlib.import_module(f"analysis.investigacion.{modulo}")
    runner = importlib.import_module(f"scripts.run_{modulo}")
    definidos = [
        n.name if not isinstance(n, ast.Assign) else n.targets[0].id
        for n in ast.parse(Path(lib.__file__).read_text(encoding="utf-8")).body
        if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        or (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name))
    ]
    assert definidos, f"{modulo}: la librería no define nada"
    distintos = [n for n in definidos if getattr(runner, n, None) is not getattr(lib, n)]
    assert not distintos, f"scripts/run_{modulo}.py no re-exporta: {distintos}"


# ── Los guards que barren runners los leen con lo que prestan ────────────────

_BARRE_SCRIPTS = re.compile(r'\.glob\(\s*"(?:run_)?\*\.py"\s*\)')
_NOMBRA_SCRIPTS = re.compile(r'"scripts"|\b_SCRIPTS\b|\b_RUNNERS\b')
_BARRE_ANALYSIS = re.compile(r'"analysis"|_REPO\.rglob\(')
_LEE = re.compile(r"\.read_text\(|\bleer\(")
# Cualquier script: `lo_que_presta` decide si presta (los runners de la 462 y los dos de la 483).
_LEE_UN_RUNNER = re.compile(r'"(\w+)\.py"\s*\)\s*\.read_text\(')


def barre_runners_sin_leer(texto: str) -> bool:
    """¿Barre ``scripts/`` (y no ``analysis/``), lee archivos, y no usa ``leer``?"""
    return bool(
        _BARRE_SCRIPTS.search(texto)
        and _NOMBRA_SCRIPTS.search(texto)
        and not _BARRE_ANALYSIS.search(texto)
        and _LEE.search(texto)
        and "from tests.fuente_de_runner import leer" not in texto
    )


def runners_que_presta_leidos_directo(texto: str) -> list[str]:
    """Los runners que prestan y que este texto lee con ``read_text`` sin pasar por ``leer``."""
    return [
        m for m in _LEE_UN_RUNNER.findall(texto) if lo_que_presta(_REPO / "scripts" / f"{m}.py") is not None
    ]


def _tests() -> list[Path]:
    return [p for p in sorted((_REPO / "tests").glob("test_*.py")) if p.name != Path(__file__).name]


def test_un_guard_que_barre_runners_los_lee_con_lo_que_prestan():
    culpables = [p.name for p in _tests() if barre_runners_sin_leer(p.read_text(encoding="utf-8"))]
    assert not culpables, (
        "barren scripts/ y leen los runners sin `tests/fuente_de_runner.py::leer`: lo mudado a "
        f"analysis/investigacion/ queda fuera de su vista (tarea 462): {culpables}"
    )


def test_ningun_test_lee_directo_un_runner_que_presta():
    culpables = {
        p.name: r for p in _tests() if (r := runners_que_presta_leidos_directo(p.read_text(encoding="utf-8")))
    }
    assert not culpables, f"leen el script sin lo que presta; usar `leer` (tareas 462 y 483): {culpables}"


def test_CONTRAPRUEBA_las_dos_reglas_ven_lo_que_tienen_que_ver():
    barrido = 'for p in (_REPO / "scripts").glob("run_*.py"):\n    txt = p.read_text(encoding="utf-8")\n'
    assert barre_runners_sin_leer(barrido)
    assert not barre_runners_sin_leer("from tests.fuente_de_runner import leer\n" + barrido)
    assert not barre_runners_sin_leer(barrido + 'raices = ("scripts", "analysis")\n')
    directo = 'txt = (_REPO / "scripts" / "run_ranking_t21.py").read_text(encoding="utf-8")\n'
    assert runners_que_presta_leidos_directo(directo) == ["run_ranking_t21"]
    # Un runner que no presta nada se puede leer directo: su archivo es todo su código.
    otro = 'txt = (_REPO / "scripts" / "run_suite_sin_estado_vivo.py").read_text(encoding="utf-8")\n'
    assert runners_que_presta_leidos_directo(otro) == []
    # Los dos scripts que no son runners y prestan (tarea 483), sí; uno que no presta, no.
    productor = 'txt = (_REPO / "scripts" / "precompute_pit_signals.py").read_text(encoding="utf-8")\n'
    assert runners_que_presta_leidos_directo(productor) == ["precompute_pit_signals"]
    riesgo = 'txt = (_REPO / "scripts" / "precompute_pit_risk_score.py").read_text(encoding="utf-8")\n'
    assert runners_que_presta_leidos_directo(riesgo) == []
