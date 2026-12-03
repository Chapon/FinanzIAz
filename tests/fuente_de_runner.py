"""La fuente de un script desde las tareas 462 y 483: el script y lo que le presta a otros.

Lo que un runner compartía con otros se mudó tal cual a ``analysis/investigacion/<runner>.py``,
y el runner lo re-exporta (tarea 462). Para un guard que lee el código de un runner —qué llama,
qué constantes declara, qué lee del cohorte— ese código sigue siendo del runner, y leer sólo
``scripts/run_x.py`` lo deja fuera de su vista. Pasó al mudarlo: ``run_signal_exit_delay_t219``
se cayó **en silencio** de la población de ``simulate_portfolio`` de ``test_harness_config``
(``correr_brazo``, que la llamaba, se mudó), y otros siete guards quedaron en rojo.

La 483 hizo lo mismo con dos scripts que no son runners y hacían de librería: el lector del
store de señales PIT de ``precompute_pit_signals.py`` se mudó a ``data/senales_pit.py``, y las
métricas de cuenta de ``baseline_metrics.py`` a ``analysis/metricas_de_cuenta.py``
(``PRESTAMOS_DE_SCRIPTS``). Al mudarlos, la T192 dejó de encontrar al productor del store —lo
descubre por su ``OUT_DIR``— y la T69 dejó de ver la definición de ``pending_dates``. La 486
sumó el harvest: sus inserts y su dedup se mudaron a ``data/guardar_recolectado.py``.

``leer(path)`` devuelve el texto de un script seguido del de lo que presta, o sea el archivo de
antes de la mudanza con las definiciones compartidas al final; para cualquier otro archivo, el
texto tal cual. Que ningún guard que barre ``scripts/`` lea un script que presta sin pasar por
acá lo fija ``tests/test_investigacion_t462.py``.
"""

from __future__ import annotations

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_INVESTIGACION = _REPO / "analysis" / "investigacion"

# Los scripts que no son runners y prestaban (tareas 483 y 486): adónde se mudó lo que prestan.
PRESTAMOS_DE_SCRIPTS = {
    "precompute_pit_signals": _REPO / "data" / "senales_pit.py",
    "baseline_metrics": _REPO / "analysis" / "metricas_de_cuenta.py",
    "harvest_catalysts": _REPO / "data" / "guardar_recolectado.py",
}


def lo_que_presta(path: Path) -> Path | None:
    """El módulo al que se mudó lo que un script le presta a otros, si le presta algo."""
    path = Path(path)
    if path.parent.name != "scripts":
        return None
    if path.stem in PRESTAMOS_DE_SCRIPTS and path.resolve().parent == _REPO / "scripts":
        return PRESTAMOS_DE_SCRIPTS[path.stem]
    if not path.stem.startswith("run_"):
        return None
    lib = _INVESTIGACION / f"{path.stem.removeprefix('run_')}.py"
    return lib if lib.exists() else None


def leer(path: Path) -> str:
    """El texto de ``path``; si es un script que presta, seguido del de lo que presta."""
    texto = Path(path).read_text(encoding="utf-8")
    lib = lo_que_presta(path)
    return texto if lib is None else f"{texto}\n\n{lib.read_text(encoding='utf-8')}"
