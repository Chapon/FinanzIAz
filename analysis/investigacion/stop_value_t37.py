"""Lo que ``scripts/run_stop_value_t37.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_stop_value_t37 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import pickle
import time
import uuid
from datetime import date
from pathlib import Path

from analysis.exit_replay import AtrParams
from analysis.harness_config import lock_cache_dir
from analysis.investigacion.stop_cal_replay_t26 import NO_STOP
from analysis.portfolio_sim import PortfolioResult

CAP_DAYS = 250


EVAL_MODE = "touch"


FILL_MODE = "decision"


LIVE_GATES = True


# ── §5 — la rejilla 2-D CONGELADA ────────────────────────────────────────────
STOP_MULTS: tuple[float, ...] = (2.0, 3.0, 4.0, 6.0, NO_STOP)


TRAIL_MULTS: tuple[float, ...] = (2.0, 3.0, NO_STOP)


ORACLE_ARM = "ORACULO_STOP"


RANDOM_KEEP_ARM = "AZAR_MISMA_TASA"


# C9 — los dos puntos que deciden: las tasas MEDIDAS dentro del propio universo.
C9_POINTS: tuple[tuple[float, float], ...] = ((0.026, 0.50), (0.0047, 0.70))


# ── §7 — sanity del instrumento ──────────────────────────────────────────────
SANITY_ORACLE_VS_RANDOM_CAGR = 0.0150


SANITY_ORACLE_VS_RANDOM_DD = 0.0500


REPRO_TOL = 0.0005


# ── §6 — walk-forward congelado (idéntico a la T34) ──────────────────────────
FOLDS: tuple[tuple[str, str, str], ...] = (
    ("2020-08-01", "2021-08-01", "2022-07-31"),
    ("2021-08-01", "2022-08-01", "2023-07-31"),
    ("2022-08-01", "2023-08-01", "2024-07-31"),
    ("2023-08-01", "2024-08-01", "2025-07-31"),
    ("2024-08-01", "2025-08-01", "2026-07-31"),
)


# ── Cache reanudable + presupuesto de tiempo ─────────────────────────────────
#
# El entorno donde corre esto mata los procesos en background al terminar cada
# llamada, así que la corrida NO puede ser un solo proceso largo. Cada simulación
# se memoiza en disco por una clave que describe COMPLETAMENTE su cómputo; el
# runner corre hasta agotar su presupuesto, sale limpio, y la próxima invocación
# retoma exactamente donde quedó. Es cache, no atajo: los números son los mismos
# que daría una corrida de un tirón (el harness es determinista).
CACHE_VERSION = "t37-v1"


class BudgetExhausted(Exception):
    """Se acabó el presupuesto de esta invocación. Volver a correr para seguir."""


def _tmp_for(f: Path) -> Path:
    """Temporal **único por proceso y por llamada** para publicar ``f``.

    Era ``f.with_suffix(".tmp")`` —nombre fijo por tag— y ahí estaba el punto
    filoso de la tarea 59: dos procesos que calculan el mismo tag escriben el
    mismo archivo y el ``replace`` publica lo que quede, sin que nada lo detecte
    después. Mismo patrón que ``parquet_cache.write``.
    """
    return f.with_name(f"{f.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")


class SimCache:
    """Memoización de simulaciones por tag, reanudable entre invocaciones.

    Tarea 59 (HARNESS-CONCURRENT): dos corridas sobre el mismo ``--cache-dir`` se
    pisaban en silencio y podían publicar un pickle mezclado que después se lee
    como un ``PortfolioResult`` cualquiera. Dos defensas, y las dos viven acá
    porque acá pasan **los tres** runners de la serie — que la protección no
    dependa de que quien escriba el próximo se acuerde:

    * **El cache-dir tiene un solo dueño.** ``lock_cache_dir`` toma un lock de
      archivo exclusivo en el constructor; si hay otra corrida viva, esta muere
      temprano y con el culpable nombrado, en vez de mezclarse con ella.
    * **El temporal es único por proceso.** El ``.tmp`` de nombre fijo era el
      punto filoso: dos procesos con el mismo tag escribían el mismo archivo y el
      ``replace`` publicaba lo que quedara. Mismo patrón que
      ``parquet_cache.write``.
    """

    def __init__(self, path: Path | None, budget_s: float | None):
        self.path = path
        self.deadline = (time.monotonic() + budget_s) if budget_s else None
        self.hits = 0
        self.misses = 0
        if self.path:
            lock_cache_dir(self.path)

    def _file(self, tag: str) -> Path | None:
        if not self.path:
            return None
        h = hashlib.sha256(f"{CACHE_VERSION}|{tag}".encode()).hexdigest()[:32]
        return self.path / f"{h}.pkl"

    def run(self, tag: str, fn):
        f = self._file(tag)
        if f is not None and f.exists():
            self.hits += 1
            return pickle.loads(f.read_bytes())
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise BudgetExhausted(tag)
        res = fn()
        self.misses += 1
        if f is not None:
            tmp = _tmp_for(f)
            try:
                tmp.write_bytes(pickle.dumps(res))
                tmp.replace(f)
            finally:
                if tmp.exists():
                    with contextlib.suppress(OSError):
                        tmp.unlink()
        return res


def _m(mult: float) -> str:
    return "off" if mult >= NO_STOP else f"{mult:.1f}"


def arm_name(stop: float, trail: float) -> str:
    return f"s{_m(stop)}_t{_m(trail)}"


def grid_cells() -> list[tuple[float, float]]:
    return [(s, t) for s in STOP_MULTS for t in TRAIL_MULTS]


def arm_params(stop: float, trail: float) -> dict:
    """kwargs del brazo. ``trail_mult`` SIEMPRE explícito: dejarlo en ``None``
    haría que el trailing siga al stop, que es exactamente el acople que esta
    tarea existe para romper."""
    return {
        "atr_p": AtrParams(stop_mult=stop, trail_mult=trail),
        "eval_mode": EVAL_MODE,
        "fill_mode": FILL_MODE,
        "live_gates": LIVE_GATES,
    }


def _repro_targets() -> dict[str, float]:
    """§7.7 — las tres celdas de la T34, **re-medidas sobre la ventana actual**.

    **Re-ancladas en la tarea 68**, y el cambio de significado hay que decirlo: la
    T34 publicó ``0.0201 / 0.0917 / 0.0952`` sobre la ventana
    ``2016-07-11..2026-08-07``, y **esos números siguen siendo los suyos** — no se
    re-publica ningún veredicto. Lo que estas constantes anclan es *"¿esta corrida
    reproduce la cañería sobre la muestra de HOY?"*, así que cuando el cohorte de
    artefactos se refresca hay que re-medirlas (T48 §4.2). Si se dejaran las viejas,
    el sanity saldría ``FALLA`` acusando a la cañería por un refresh.

    Los tres valores están cruzados con otros runners sobre la misma muestra y
    coinciden a ocho decimales (``docs/reanchor_t68_2026-09-01.md`` §5): el
    ``s2.0_t2.0`` con el ``alpha_cap250`` de la 51 y el ``soff_t2.0`` con el
    baseline de la 54.
    """
    return {
        arm_name(2.0, 2.0): 0.0498,  # `touch_2.0` — el BASELINE, lo vivo (re-anclado T157, era 0.0137)
        arm_name(NO_STOP, 2.0): 0.0878,  # `D1` (T34 §4) — stop off, trail 2.0 (re-anclado T157, era 0.0798)
        arm_name(NO_STOP, NO_STOP): 0.1044,  # `touch_off` — las dos apagadas (re-anclado T157, era 0.0860)
    }


def _trade_rets_pts(res: PortfolioResult) -> list[float]:
    return sorted(100.0 * t.ret for t in res.trades)


def tail_stats(res: PortfolioResult) -> dict:
    rets = _trade_rets_pts(res)
    if not rets:
        return {"worst": 0.0, "p1": 0.0, "p5": 0.0, "n": 0}

    def _q(q: float) -> float:
        return rets[max(0, min(len(rets) - 1, int(q * len(rets))))]

    return {"worst": rets[0], "p1": _q(0.01), "p5": _q(0.05), "n": len(rets)}


def entries_between(entries, bars_by, lo: str | None, hi: str | None):
    out = []
    for tk, idx in entries:
        bars = bars_by.get(tk)
        if not bars or idx >= len(bars):
            continue
        d = bars[idx][0]
        if lo is not None and d < lo:
            continue
        if hi is not None and d > hi:
            continue
        out.append((tk, idx))
    return out


def _prev_day(iso10: str) -> str:
    return date.fromordinal(date.fromisoformat(iso10).toordinal() - 1).isoformat()
