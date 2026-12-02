"""La fuente de un runner desde la tarea 462: el runner y lo que le presta a otros.

Lo que un runner compartía con otros se mudó tal cual a ``analysis/investigacion/<runner>.py``,
y el runner lo re-exporta. Para un guard que lee el código de un runner —qué llama, qué
constantes declara, qué lee del cohorte— ese código sigue siendo del runner, y leer sólo
``scripts/run_x.py`` lo deja fuera de su vista. Pasó al mudarlo: ``run_signal_exit_delay_t219``
se cayó **en silencio** de la población de ``simulate_portfolio`` de ``test_harness_config``
(``correr_brazo``, que la llamaba, se mudó), y otros siete guards quedaron en rojo.

``leer(path)`` devuelve el texto de un runner seguido del de su módulo de
``analysis/investigacion/``, o sea el archivo de antes de la mudanza con las definiciones
compartidas al final; para cualquier otro archivo, el texto tal cual. Que ningún guard que
barre ``scripts/`` lea un runner sin pasar por acá lo fija ``tests/test_investigacion_t462.py``.
"""

from __future__ import annotations

from pathlib import Path

_INVESTIGACION = Path(__file__).resolve().parent.parent / "analysis" / "investigacion"


def lo_que_presta(path: Path) -> Path | None:
    """El módulo de ``analysis/investigacion/`` de un runner, si le presta algo a otros."""
    path = Path(path)
    if path.parent.name != "scripts" or not path.stem.startswith("run_"):
        return None
    lib = _INVESTIGACION / f"{path.stem.removeprefix('run_')}.py"
    return lib if lib.exists() else None


def leer(path: Path) -> str:
    """El texto de ``path``; si es un runner que presta, seguido del de lo que presta."""
    texto = Path(path).read_text(encoding="utf-8")
    lib = lo_que_presta(path)
    return texto if lib is None else f"{texto}\n\n{lib.read_text(encoding='utf-8')}"
