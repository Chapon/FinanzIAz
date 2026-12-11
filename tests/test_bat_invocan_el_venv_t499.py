"""Tarea 499 — todo `.bat` del repo invoca Python con el `.venv`, línea por línea.

El test de la 408 pedía que el `.bat` del harvest **declarara** ``set PY=…\\.venv\\Scripts\\python.exe``,
no que sus llamadas lo **usaran**: con ``"%PY%" scripts\\harvest_catalysts.py`` cambiado a ``python
scripts\\harvest_catalysts.py`` daba 2 passed (``docs/auditoria_tanda_2026-12-10.md`` [D-1]). Con
``python`` pelado corre el primero del ``PATH``, que en esta máquina incluye el stub de WindowsApps
y la Anaconda (la 401). El de ``abrir_app.bat`` (la 401) buscaba ``"\\npython main.py"`` por
substring, que no ve ``python.exe main.py``; ``refrescar_dashboard.bat`` no tenía test, y sin el
``.venv`` caía a ``python``.

La regla, sobre todo ``.bat`` del repo (también los que se agreguen):
- un script ``.py`` se invoca sólo como ``"%PY%" script.py``;
- un intérprete (``python``, ``py``, ``…\\python.exe``) no aparece como comando, sólo como el valor
  de ``set PY=``, y ese valor es el del ``.venv``.
Las líneas ``REM``/``::`` y los ``echo`` no cuentan: son texto.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_BATS = sorted([*_REPO.glob("*.bat"), *(_REPO / "scripts").glob("*.bat")])
_TEXTO = re.compile(r"^(rem\b|::|echo\b)", re.IGNORECASE)
_INTERPRETES = ("python", "python.exe", "pythonw", "pythonw.exe", "py", "py.exe")
_VENV = re.compile(r"""^set\s+"?PY=(?P<valor>[^"]*)"?$""", re.IGNORECASE)


def _es_interprete(token: str) -> bool:
    t = token.lower()
    return t in _INTERPRETES or t.endswith(("\\python.exe", "/python.exe", "\\pythonw.exe"))


def problemas(texto: str) -> list[str]:
    """Las líneas que invocan Python sin el ``.venv``, o que le dan a ``PY`` otro valor."""
    out = []
    for n, linea in enumerate(texto.splitlines(), 1):
        cmd = linea.strip().lstrip("@").strip()
        if not cmd or _TEXTO.match(cmd):
            continue
        m = _VENV.match(cmd)
        if m:
            if not m.group("valor").lower().endswith(".venv\\scripts\\python.exe"):
                out.append(f"{n}: PY no es el del .venv: {linea.strip()}")
            continue
        tokens = cmd.split()
        for i, tok in enumerate(tokens):
            limpio = tok.strip('"')
            if "PY=" in limpio.upper():
                # `if not exist "%PY%" set "PY=python"`: un set dentro de otro comando.
                valor = limpio.split("=", 1)[1]
                if not valor.lower().endswith(".venv\\scripts\\python.exe"):
                    out.append(f"{n}: PY no es el del .venv: {linea.strip()}")
            elif limpio.lower().endswith(".py") and (i == 0 or tokens[i - 1] != '"%PY%"'):
                out.append(f'{n}: invoca {limpio} sin "%PY%": {linea.strip()}')
            elif _es_interprete(limpio):
                out.append(f"{n}: invoca {limpio} como comando: {linea.strip()}")
    return out


def test_hay_bats_para_mirar():
    nombres = {b.name for b in _BATS}
    assert {"abrir_app.bat", "refrescar_dashboard.bat", "daily_catalyst_harvest.bat"} <= nombres


@pytest.mark.parametrize("bat", _BATS, ids=lambda b: b.name)
def test_invoca_python_solo_con_el_venv(bat):
    assert problemas(bat.read_bytes().decode("utf-8")) == []


@pytest.mark.parametrize("bat", _BATS, ids=lambda b: b.name)
def test_si_invoca_un_script_declara_el_venv(bat):
    texto = bat.read_bytes().decode("utf-8")
    if '"%PY%"' in texto:
        assert any(_VENV.match(linea.strip()) for linea in texto.splitlines()), "usa %PY% sin declararlo"


@pytest.mark.parametrize("bat", _BATS, ids=lambda b: b.name)
def test_sigue_en_crlf(bat):
    datos = bat.read_bytes()
    assert datos.count(b"\n") == datos.count(b"\r\n") > 0  # regla 4


@pytest.mark.parametrize(
    "linea",
    [
        r"python scripts\harvest_catalysts.py --sources yfinance",  # la mutación de la tarea
        "python.exe main.py",
        "py -3 main.py",
        r"call python scripts\x.py",
        r"if exist main.py python main.py",
        r"%USERPROFILE%\anaconda3\python.exe main.py",
        r'"%PYTHON%" main.py',
        'if not exist "%PY%" set "PY=python"',  # el respaldo que tenía refrescar_dashboard.bat
        "set PY=python",
    ],
)
def test_el_detector_ve_cada_forma_de_saltearse_el_venv(linea):
    assert problemas(linea) != []


@pytest.mark.parametrize(
    "linea",
    [
        r'"%PY%" scripts\harvest_catalysts.py --sources yfinance',
        r'call "%PY%" main.py',
        r'set "PY=.venv\Scripts\python.exe"',
        r"set PY=%REPO%\.venv\Scripts\python.exe",
        r"REM python main.py",
        r":: python main.py",
        r"echo Crealo con: python -m venv .venv",
        r'@"%PY%" main.py %*',
    ],
)
def test_el_detector_deja_pasar_lo_que_usa_el_venv_o_es_texto(linea):
    assert problemas(linea) == []
