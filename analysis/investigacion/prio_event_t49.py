"""Lo que ``scripts/run_prio_event_t49.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_prio_event_t49 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations


def candidates_by_date(entries, bars_by) -> dict[str, list[str]]:
    """``{fecha: [tickers candidatos ese día]}`` — idéntico entre brazos."""
    out: dict[str, list[str]] = {}
    for t, idx in entries:
        out.setdefault(bars_by[t][idx][0], []).append(t)
    return out


def keys_of(entries, bars_by) -> set[tuple[str, str]]:
    return {(t, bars_by[t][idx][0]) for t, idx in entries}


def restrict_to_pool(anom_entries, pool_entries) -> list[tuple[str, int]]:
    """§2 — el candidato es una **re-ordenación pura**: sólo puede priorizar lo que
    el engine ya ofrece.

    Es la corrección al descriptivo de la 45, que corría sobre el pool **unido** y
    por eso mezclaba *"prioriza 1.236"* con *"agrega ~316 candidatos nuevos"*. Acá
    los candidatos nuevos se descartan a propósito: agregarlos es la fuente de
    señal que la 45 rechazó por C8."""
    pool = set(pool_entries)
    return [ti for ti in anom_entries if ti in pool]


def count_by_date(keys: set[tuple[str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for _t, d in keys:
        out[d] = out.get(d, 0) + 1
    return out
