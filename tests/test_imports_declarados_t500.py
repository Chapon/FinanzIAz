"""Tarea 500 — lo que importa la app está declarado, y lo declarado lo importa alguien (o dice por qué).

``ui/paper/equity_chart.py`` importaba ``dateutil`` (la 476) sin que ``python-dateutil`` estuviera en
ningún ``requirements``: llegaba con pandas y matplotlib (``docs/auditoria_tanda_2026-12-10.md``
[K-1]). Es la forma de urllib3 en la 284. Y al revés, ``mplfinance`` estaba declarada sin que ningún
archivo del repo la importara.

El guard lee los ``import`` con el AST (no con grep: un comentario o un string no son un import) de
todo el código de la app —las carpetas que no son de desarrollo— y traduce el nombre del módulo a la
distribución con ``importlib.metadata.packages_distributions()``.
"""

from __future__ import annotations

import ast
import re
import sys
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest

packaging = pytest.importorskip("packaging.requirements")

_REPO = Path(__file__).resolve().parent.parent
# Lo que no es código de la app. Toda otra carpeta de primer nivel con un .py se revisa: una nueva
# entra sola.
NO_APP = {"tests", "scripts", "docs", "backups", "dist", "packaging", "py-yfinance", "infra", ".venv", ".git"}

# Importadas por la app sin estar declaradas, cada una con su motivo.
IMPORTADAS_SIN_DECLARAR: dict[str, str] = {
    "pytz": "respaldo de _new_york_tz (data/yahoo_finance.py) adentro de un try: sin él usa zoneinfo",
    "anthropic": "opcional: el backend llm del clasificador la importa adentro de un try; comentada en requirements.txt",
    "botocore": "llega siempre con boto3, que la fija a su propia versión; se importa al lado de boto3 en abrir_tabla",
}
# Declaradas sin que la app las importe, cada una con su motivo.
DECLARADAS_SIN_IMPORTAR: dict[str, str] = {
    "lxml": "el parser de HTML de pd.read_html (data/ticker_universe.py): pandas la carga por nombre",
    "soupsieve": "piso de versión por CVE (tarea 435): llega con beautifulsoup4, de yfinance",
}


def _norm(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def _archivos_de_la_app() -> list[Path]:
    out = [p for p in _REPO.glob("*.py")]
    for d in sorted(_REPO.iterdir()):
        if d.is_dir() and d.name not in NO_APP and not d.name.startswith((".", "__")):
            out += sorted(d.rglob("*.py"))
    return out


def _locales() -> set[str]:
    """Las carpetas del repo con código y los módulos de la raíz, salvo las que se llaman como un paquete instalado.

    La carpeta ``alembic/`` del repo (las migraciones, sin ``__init__.py``) se llama como el paquete
    ``alembic`` que importan: contarla como local lo escondía. ``scripts/`` tampoco tiene
    ``__init__.py`` y la app la importa: es local.
    """
    instalados = set(packages_distributions())
    carpetas = {p.name for p in _REPO.iterdir() if p.is_dir() and any(p.glob("*.py"))}
    return (carpetas - instalados) | {p.stem for p in _REPO.glob("*.py")}


def modulos_importados(fuente: str) -> set[str]:
    """Los módulos de primer nivel que importa ``fuente`` (absolutos; los relativos son locales)."""
    out = set()
    for n in ast.walk(ast.parse(fuente)):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            out.add(n.module.split(".")[0])
    return out


def _de_terceros() -> dict[str, list[str]]:
    locales = _locales()
    usados: dict[str, list[str]] = {}
    for f in _archivos_de_la_app():
        for m in modulos_importados(f.read_text(encoding="utf-8")):
            if m in sys.stdlib_module_names or m in locales or m == "__future__":
                continue
            usados.setdefault(m, []).append(str(f.relative_to(_REPO)))
    return usados


def _declaradas() -> set[str]:
    out = set()
    for linea in (_REPO / "requirements.txt").read_text(encoding="utf-8").splitlines():
        linea = linea.split("#")[0].strip()
        if linea and not linea.startswith("-"):
            out.add(_norm(packaging.Requirement(linea).name))
    return out


def test_mira_las_carpetas_de_la_app():
    carpetas = {f.relative_to(_REPO).parts[0] for f in _archivos_de_la_app()}
    assert {"analysis", "data", "ui", "paper_trading", "database", "main.py"} <= carpetas
    assert not carpetas & NO_APP


def test_todo_import_de_terceros_de_la_app_esta_declarado():
    dists = packages_distributions()
    declaradas = _declaradas()
    faltan = {}
    for modulo, archivos in sorted(_de_terceros().items()):
        if modulo in IMPORTADAS_SIN_DECLARAR:
            continue
        candidatas = {_norm(d) for d in dists.get(modulo, [])}
        if not candidatas & declaradas:
            faltan[modulo] = (sorted(candidatas) or ["(no instalada)"], archivos[:3])
    assert faltan == {}, f"importadas sin declarar en requirements.txt: {faltan}"


def test_todo_lo_declarado_lo_importa_la_app_o_dice_por_que():
    dists = packages_distributions()
    importadas = {_norm(d) for m in _de_terceros() for d in dists.get(m, [])}
    sobran = _declaradas() - importadas - {_norm(n) for n in DECLARADAS_SIN_IMPORTAR}
    assert sobran == set(), f"declaradas que la app no importa: {sorted(sobran)}"


def test_las_excepciones_siguen_haciendo_falta():
    """Una excepción que dejó de hacer falta se saca: si no, tapa la próxima."""
    dists = packages_distributions()
    usados = _de_terceros()
    declaradas = _declaradas()
    # Las importadas sin declarar: la app las importa, y siguen sin declarar.
    assert set(IMPORTADAS_SIN_DECLARAR) <= set(usados), set(IMPORTADAS_SIN_DECLARAR) - set(usados)
    ya_declaradas = {m for m in IMPORTADAS_SIN_DECLARAR if {_norm(d) for d in dists.get(m, [])} & declaradas}
    assert ya_declaradas == set()
    # Las declaradas sin importar: están declaradas, y la app sigue sin importarlas.
    excepciones = {_norm(n) for n in DECLARADAS_SIN_IMPORTAR}
    assert excepciones <= declaradas, excepciones - declaradas
    importadas = {_norm(d) for m in usados for d in dists.get(m, [])}
    assert excepciones & importadas == set()


def test_dateutil_esta_declarado():
    assert "python-dateutil" in _declaradas()


def test_el_detector_lee_imports_y_no_texto():
    fuente = (
        "import a.b\nfrom c.d import e\nfrom . import f\nfrom .g import h\n"
        "# import comentado\nx = 'import en_un_string'\n"
        "def k():\n    try:\n        import adentro\n    except ImportError:\n        pass\n"
    )
    assert modulos_importados(fuente) == {"a", "c", "adentro"}


def test_el_job_audit_instala_tambien_las_de_desarrollo():
    ci = (_REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lineas = ci.splitlines()
    (i,) = [n for n, ln in enumerate(lineas) if ln.strip().startswith("pip-audit ")]
    instalaciones = [ln.strip() for ln in lineas[:i] if ln.strip().startswith("pip install -r")]
    ultima = instalaciones[-1]  # la del job audit: la última antes de pip-audit
    assert "-r requirements.txt" in ultima and "-r requirements-dev.txt" in ultima
    assert "-c requirements.lock" in ultima
