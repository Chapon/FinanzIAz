"""El store de señales PIT (``data/pit_signals/``): dónde vive cada artefacto, cómo se
lee y qué fechas le faltan (tarea 483).

Mudado tal cual desde ``scripts/precompute_pit_signals.py``, el productor del store, que
lo re-exporta: ``from scripts.precompute_pit_signals import ...`` sigue andando. Lo leían
``analysis/harness_config.py``, cinco módulos de ``analysis/investigacion/`` y dos scripts,
importándolo de un script: la capa de análisis importaba de ``scripts/``. Lo que **escribe**
el store (``_save``, que estampa la config de modelo) sigue en el productor, y
``pending_dates`` la usan los dos productores de stores PIT, éste y el de riesgo.
"""

from __future__ import annotations

import json
from pathlib import Path

_HERE = Path(__file__).resolve().parent
OUT_DIR = _HERE.parent / "data" / "pit_signals"
SCHEMA_VERSION = 1


def _out_path(ticker: str, period: str, warmup: int) -> Path:
    safe = ticker.replace("/", "_").replace("\\", "_")
    return OUT_DIR / f"{safe}__{period}__w{warmup}.json"


def _load_existing(path: Path) -> dict:
    """Artefacto parcial/completo previo, o vacío. Nunca revienta por JSON roto."""
    if not path.exists():
        return {}
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if blob.get("schema_version") != SCHEMA_VERSION:
        return {}
    return blob


def pending_dates(df, rows: dict, warmup: int) -> list[str]:
    """Las fechas del frame (desde ``warmup``) que **no** están en el store.

    **Tarea 69 (PITROLL).** Antes esto se decidía por CANTIDAD —``len(rows) >= n -
    warmup``— y con la ventana **rodante** de los artefactos eso miente en las dos
    direcciones: al refrescar, el frame **suelta barras por la cabeza y agrega por
    la cola**, así que ``len(df)`` casi no se mueve mientras las **fechas** cambian;
    y el store **acumula** fechas de ventanas anteriores, o sea que termina con
    *más* filas de las que el frame necesita. Medido el 2026-09-01 sobre AAPL
    después del refresh de la tarea 30: ``len(rows)=2284`` contra ``n-warmup=2263``
    ⇒ la guarda decía **"ya completo"** con **17 fechas faltando**.

    Es la misma familia de defecto que la **48** (la ventana, no el largo) y que la
    **52** (la población, no la ventana), un nivel más abajo: un chequeo por
    cantidad que es ciego a **cuáles** son las barras.
    """
    return [d.strftime("%Y-%m-%d") for d in df.index[warmup:] if d.strftime("%Y-%m-%d") not in rows]
