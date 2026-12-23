"""Tarea 519 — todo script de ``scripts/`` atiende ``--help`` sin hacer su trabajo.

En la 500, ``python scripts/lock_requirements.py --help`` reescribió el lock: el script miraba sólo
``--forzar``. Había ocho así, y dos (``apply_guardrail_settings``, ``apply_followups_2026-06-05``)
escriben la config de la app; ``probar_opinion_claude`` llama a Claude de verdad. Correr un script con
``--help`` desde fuera del repo es como las sesiones verifican que importe bien (la 191).

Dos partes:
- **el guard**, por el AST: todo script versionado con ``if __name__ == "__main__"`` arma un
  ``ArgumentParser``, salvo las excepciones con su motivo, que tienen que seguir haciendo falta;
- **los ocho de la 519**, corridos con ``--help`` desde fuera del repo y con un HOME vacío: salen con
  0, muestran el uso y no escriben nada.
"""

from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent

# Sin argparse a propósito, con su motivo.
EXCEPCIONES = {
    "run_suite_sin_estado_vivo.py": "le pasa los argumentos a pytest: --help muestra la ayuda de pytest",
}

LOS_DE_LA_519 = (
    "apply_guardrail_settings.py",
    "apply_followups_2026-06-05.py",
    "apply_t71_adv_cap_2026-06-10.py",
    "audit_dependencies.py",
    "lock_requirements.py",
    "probar_opinion_claude.py",
    "refresh_dashboard.py",
    "tp_mult_sweep_2026-07-22.py",
)


def _versionados() -> list[Path]:
    """Los ``scripts/*.py`` que git versiona: uno ignorado (``dump_mara_5y.py``) no es del repo."""
    r = subprocess.run(
        ["git", "ls-files", "-z", "scripts/*.py"], cwd=_REPO, capture_output=True, text=True, check=False
    )
    if r.returncode != 0:
        pytest.skip(f"sin git: {r.stderr.strip()}")
    return [_REPO / n for n in r.stdout.split("\0") if n and "/" not in n[len("scripts/") :]]


def es_script(arbol: ast.Module) -> bool:
    """Tiene ``if __name__ == "__main__":`` en el nivel del módulo."""
    for nodo in arbol.body:
        if isinstance(nodo, ast.If) and isinstance(nodo.test, ast.Compare):
            izq, der = nodo.test.left, nodo.test.comparators
            if (
                isinstance(izq, ast.Name)
                and izq.id == "__name__"
                and der
                and isinstance(der[0], ast.Constant)
                and der[0].value == "__main__"
            ):
                return True
    return False


def arma_un_parser(arbol: ast.Module) -> bool:
    """Llama a ``ArgumentParser`` (``argparse.ArgumentParser(...)`` o el nombre importado)."""
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Call):
            f = nodo.func
            if (isinstance(f, ast.Attribute) and f.attr == "ArgumentParser") or (
                isinstance(f, ast.Name) and f.id == "ArgumentParser"
            ):
                return True
    return False


def sin_help(textos: dict[str, str]) -> list[str]:
    """Los scripts que no arman un parser y no son excepción."""
    malos = []
    for nombre, texto in sorted(textos.items()):
        arbol = ast.parse(texto)
        if es_script(arbol) and not arma_un_parser(arbol) and nombre not in EXCEPCIONES:
            malos.append(nombre)
    return malos


def _textos() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in _versionados()}


def test_todo_script_versionado_atiende_help():
    malos = sin_help(_textos())
    assert not malos, f"scripts sin --help (un --help hace su trabajo): {malos}"


def test_cada_excepcion_sigue_haciendo_falta():
    textos = _textos()
    for nombre, motivo in EXCEPCIONES.items():
        assert nombre in textos, f"la excepción {nombre} ya no existe ({motivo})"
        assert es_script(ast.parse(textos[nombre])), nombre
        assert not arma_un_parser(ast.parse(textos[nombre])), f"{nombre} ya arma un parser: sacala"


def test_el_guard_ve_un_script_sin_help():
    """CONTROL: con datos donde un guard ciego y uno bueno dan distinto."""
    textos = {
        "sin_help.py": 'import sys\n\ndef main():\n    print(sys.argv)\n\nif __name__ == "__main__":\n    main()\n',
        "con_help.py": 'import argparse\n\nif __name__ == "__main__":\n    argparse.ArgumentParser().parse_args()\n',
        "con_from.py": (
            "from argparse import ArgumentParser\n\n"
            'if __name__ == "__main__":\n    ArgumentParser().parse_args()\n'
        ),
        "modulo.py": "def f():\n    return 1\n",  # sin __main__: no es un script
        # Nombrar argparse sin armar un parser no alcanza.
        "solo_nombra.py": '"""Usa argparse algún día."""\n\nif __name__ == "__main__":\n    print("hola")\n',
    }
    assert sin_help(textos) == ["sin_help.py", "solo_nombra.py"]


@pytest.mark.parametrize("nombre", LOS_DE_LA_519)
def test_help_no_hace_el_trabajo(nombre, tmp_path):
    casa = tmp_path / "casa"
    casa.mkdir()
    afuera = tmp_path / "afuera"
    afuera.mkdir()
    lock = _REPO / "requirements.lock"
    antes = hashlib.sha256(lock.read_bytes()).hexdigest()
    env = {**os.environ, "HOME": str(casa), "USERPROFILE": str(casa), "FINANZIAS_DISABLE_SLACK": "1"}
    r = subprocess.run(
        [sys.executable, str(_REPO / "scripts" / nombre), "--help"],
        cwd=afuera,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.startswith("usage: "), r.stdout[:300]
    assert not any(casa.rglob("*")), list(casa.rglob("*"))
    assert not any(p.name != "afuera" for p in afuera.iterdir()), list(afuera.iterdir())
    assert hashlib.sha256(lock.read_bytes()).hexdigest() == antes
