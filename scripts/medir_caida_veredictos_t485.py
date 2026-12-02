"""Tarea 485 — ¿la caída de los criterios de los tests de salida es un solo episodio?

Pre-registro: ``docs/caida_un_episodio_prereg_t485_2026-12-02.md`` (``519b57d``). Descriptivo:
**no decide ningún veredicto** (regla 2), no toca settings, umbrales ni runners.

La 481 midió que la pata de caída del sanity es el crash de 2020. Acá, en los veredictos de
salida con criterio de caída cuyo marco la 479 dejó armado y anclado sobre el cohorte congelado
(``releer_validez_t479.marcos``), se corre la **rejilla de decisión** de cada runner —con su
propio ``build_arms`` o ``grid_cells``, sobre la config de cartera del marco— y de cada brazo se
mide:

* **D1**, la caída máxima (la que usan los criterios), con su pico y su valle;
* **D3**, la media de los tres episodios de caída más hondos —la medida alternativa, elegida en
  el pre-registro antes de calcular—, y **D2**, el segundo, descriptivo;
* si el valle de D1 cae en el crash de 2020.

Y el criterio de caída de cada veredicto, evaluado con D1 y con D3 a la misma tolerancia: un
brazo **da vuelta** si pasa con una y no con la otra.

**Anclas** (§2): el v1 de la 479 reproduce lo publicado en cada marco (la T26 no tiene número:
se informa sin ancla y no cuenta), y la celda viva da las anclas de la 477 y la T170. Si un
marco anclado no reproduce, sale con 4. Sin red, sin tocar ``finanzias.db``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

import scripts.releer_validez_t479 as r479
import scripts.run_candidatas_t477 as t477
import scripts.run_signal_exit_delay_t219 as t219
import scripts.run_stop_cal_replay_t26 as t26
import scripts.run_stop_loosen_t34 as t34
import scripts.run_stop_price_redecide_t47 as t47
import scripts.run_stop_value_t37 as t37
from analysis.caidas import K_PEORES, caida_de_los_peores, episodios
from analysis.harness_config import (
    COSTO_HARNESS,
    COSTO_VIVO,
    LIVE_MAX_POSITIONS,
    LIVE_UNIVERSE_FILE,
    SignalStoreGapError,
    StaleArtifactError,
    announce,
    announce_artifacts,
    announce_signal_store,
    artifact_window,
    parse_universe_file,
)
from analysis.investigacion import stop_price_replay_t26b as t26b
from analysis.investigacion.exit_policy_t170 import D5_DD_TOL, POLICY_ARM
from analysis.investigacion.ranking_t21 import load_bars_signals_scores
from analysis.investigacion.stop_cal_replay_t26 import summarise
from analysis.investigacion.stop_value_t37 import REPRO_TOL, arm_name, arm_params, grid_cells
from analysis.investigacion.tp_cal_replay_t23 import buy_entries
from analysis.orden_del_dia import ORDEN_ALFABETICO, ORDEN_VIVO
from analysis.portfolio_sim import simulate_portfolio

PREREG = "docs/caida_un_episodio_prereg_t485_2026-12-02.md"
CRASH_2020 = ("2020-02-01", "2020-06-30")  # §3: el valle de D1 «es 2020» si cae acá


# ── Las medidas (§3): los episodios y D3 viven en `analysis/caidas.py` ───────


def medidas(curva: list[tuple[str, float]]) -> dict[str, Any]:
    eps = episodios(curva)
    return {
        "d1": eps[0][0] if eps else 0.0,
        "d2": eps[1][0] if len(eps) > 1 else 0.0,
        "d3": caida_de_los_peores(curva, K_PEORES),
        "pico": eps[0][1] if eps else None,
        "valle": eps[0][2] if eps else None,
        "es_2020": bool(eps) and CRASH_2020[0] <= eps[0][2] <= CRASH_2020[1],
        "peores": [(e[0], e[1], e[2]) for e in eps[:K_PEORES]],
        "n_episodios": len(eps),
    }


def evaluar(base: dict[str, Any], brazo: dict[str, Any], tol: float) -> dict[str, Any]:
    """El criterio de caída del veredicto con D1 y con D3, a la misma tolerancia (§4)."""
    pasa_d1 = brazo["d1"] <= base["d1"] + tol
    pasa_d3 = brazo["d3"] <= base["d3"] + tol
    return {
        "d_d1": brazo["d1"] - base["d1"],
        "d_d3": brazo["d3"] - base["d3"],
        "pasa_d1": pasa_d1,
        "pasa_d3": pasa_d3,
        "da_vuelta": pasa_d1 != pasa_d3,
    }


# ── La población (§1) ────────────────────────────────────────────────────────


@dataclass
class Rejilla:
    criterio: str
    tol: float
    base: str
    brazos: dict[str, dict[str, Any]]  # nombre -> kwargs propios del brazo, sin filtro


def _sin_filtro(arms: dict[str, dict]) -> dict[str, dict]:
    return {n: kw for n, kw in arms.items() if "stop_filter" not in kw and "senal_filter" not in kw}


def _rejilla_t37() -> dict[str, dict]:
    return {arm_name(*c): arm_params(*c) for c in grid_cells()}


def rejillas() -> dict[str, Rejilla]:
    """La rejilla de decisión de cada marco de la 479, con el criterio de caída de su veredicto."""
    t26_arms = t26.build_arms()
    d5 = {"criterio": "D5", "tol": D5_DD_TOL, "base": POLICY_ARM}
    out = {
        "T26": Rejilla("C2", t26.KILL_DD_TOL, t26.BASELINE_ARM, {n: t26_arms[n] for n in t26.DECISION_ARMS}),
        "T26b": Rejilla("C2", t26b.KILL_DD_TOL, t26b.BASELINE_ARM, _sin_filtro(t26b.build_arms("decision"))),
        "T34": Rejilla(
            "C2",
            t34.KILL_DD_TOL,
            t34.BASELINE_ARM,
            _sin_filtro(t34.build_arms(live_gates=True, fill_mode="decision")),
        ),
        "T37": Rejilla("C2", t37.KILL_DD_TOL, t37.BASELINE_ARM, _sin_filtro(t37.build_arms())),
        "T47": Rejilla("C2", t47.KILL_DD_TOL, t26b.BASELINE_ARM, _sin_filtro(t26b.build_arms(t47.FILL_MODE))),
        "T170": Rejilla(brazos=_rejilla_t37(), **d5),
        "T219": Rejilla(
            "la caída no sube",
            0.0,
            t219.BASELINE,
            {b: {"so_params": t219._so_params(b)} for b in (t219.BASELINE, *t219.DESAFIANTES)},
        ),
    }
    for orden, costo in (
        (ORDEN_ALFABETICO, COSTO_HARNESS),
        (ORDEN_ALFABETICO, COSTO_VIVO),
        (ORDEN_VIVO, COSTO_VIVO),
    ):
        out[f"T477 {orden}/{costo}"] = Rejilla(brazos=_rejilla_t37(), **d5)
    return out


# Las anclas de la celda viva (§2): (CAGR, tomados o None), con REPRO_TOL.
ANCLAS_VIVA: dict[str, tuple[float, int | None]] = {
    "T170": (t477.ANCLA_T170_VIVA[COSTO_HARNESS], None),
    f"T477 {ORDEN_ALFABETICO}/{COSTO_HARNESS}": (t477.ANCLA_T170_VIVA[COSTO_HARNESS], None),
    f"T477 {ORDEN_ALFABETICO}/{COSTO_VIVO}": (t477.ANCLA_T170_VIVA[COSTO_VIVO], None),
    f"T477 {ORDEN_VIVO}/{COSTO_VIVO}": (t477.ANCLA_PRIMARIA_CAGR, t477.ANCLA_PRIMARIA_TOMADOS),
}
# Lo que el §1 dice de cada rejilla: cuántos brazos tiene.
TAMANOS = {"T26": 7, "T26b": 10, "T34": 14, "T37": 15, "T47": 10, "T170": 15, "T219": 4}


# ── La corrida ───────────────────────────────────────────────────────────────


def medir_marco(marco, rejilla: Rejilla, entries, bars_by, sigs_by, log=print) -> dict[str, Any]:
    t0 = time.monotonic()
    v1 = r479.releer(marco, entries, bars_by, sigs_by, solo_v1=True, log=log)
    faltan = {
        n: sorted(set(kw) - set(marco.kwargs))
        for n, kw in rejilla.brazos.items()
        if set(kw) - set(marco.kwargs)
    }
    assert not faltan, f"{marco.nombre}: brazos con kwargs que el marco no tiene: {faltan}"
    assert rejilla.base in rejilla.brazos, f"{marco.nombre}: la base {rejilla.base} no está en la rejilla"
    brazos: dict[str, dict[str, Any]] = {}
    for n, kw in rejilla.brazos.items():
        res = simulate_portfolio(entries, bars_by, sigs_by, **{**marco.kwargs, **kw})
        m = medidas(res.equity_curve)
        assert abs(m["d1"] - res.max_dd) < 1e-12, f"{marco.nombre}/{n}: D1 no es la max_dd del simulador"
        s = summarise(res)
        brazos[n] = {**m, "cagr": s["cagr"], "n_taken": s.get("n_taken", res.n_taken)}
    base = brazos[rejilla.base]
    lectura = {n: evaluar(base, b, rejilla.tol) for n, b in brazos.items() if n != rejilla.base}
    ancla_viva = None
    if marco.nombre in ANCLAS_VIVA:
        esperado, tomados = ANCLAS_VIVA[marco.nombre]
        ok = abs(base["cagr"] - esperado) <= REPRO_TOL and (tomados is None or base["n_taken"] == tomados)
        ancla_viva = {
            "esperado": esperado,
            "tomados": tomados,
            "obtenido": base["cagr"],
            "n_taken": base["n_taken"],
            "reproduce": ok,
        }
    anclado = v1["v1_reproduce"] is True and (ancla_viva is None or ancla_viva["reproduce"])
    log(
        f"  {len(brazos)} brazos · base {rejilla.base}: D1 {100 * base['d1']:.2f}% (valle {base['valle']}) · "
        f"D3 {100 * base['d3']:.2f}% · CAGR {100 * base['cagr']:.2f}%"
        + (
            f" · ancla viva {'REPRODUCE' if ancla_viva['reproduce'] else 'NO REPRODUCE'}"
            if ancla_viva
            else ""
        )
        + f" · {time.monotonic() - t0:.0f}s"
    )
    return {
        "marco": marco.nombre,
        "criterio": rejilla.criterio,
        "tol": rejilla.tol,
        "base": rejilla.base,
        "v1_reproduce": v1["v1_reproduce"],
        "ancla_viva": ancla_viva,
        "anclado": anclado,
        "cuenta_para_la_regla": anclado,
        "brazos": brazos,
        "lectura": lectura,
        "n_brazos": len(brazos),
        "n_valle_2020": sum(1 for b in brazos.values() if b["es_2020"]),
        "da_vuelta": sorted(n for n, x in lectura.items() if x["da_vuelta"]),
    }


def regla(resultados: list[dict[str, Any]]) -> str:
    """El §5 del pre-registro."""
    vueltas = [(r["marco"], n) for r in resultados if r["cuenta_para_la_regla"] for n in r["da_vuelta"]]
    return "D3 COMO CO-CRITERIO" if vueltas else "NO SE SUMA NADA"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Tarea 485 — ¿la caída de los tests de salida es un episodio?")
    p.add_argument("--universe", default=LIVE_UNIVERSE_FILE)
    p.add_argument("--period", default="10y")
    p.add_argument("--warmup", type=int, default=250)
    p.add_argument("--max-positions", type=int, default=LIVE_MAX_POSITIONS)
    p.add_argument("--json", default=None, help="dónde escribir el resultado completo")
    p.add_argument("--solo", default=None, help="correr un solo marco (por nombre)")
    p.add_argument("--allow-stale-artifacts", action="store_true")
    args = p.parse_args(argv)

    tickers = parse_universe_file(_HERE.parent / args.universe)
    bars_by, sigs_by, score_by, _missing = load_bars_signals_scores(tickers, args.period, args.warmup)
    if not bars_by:
        print("Sin datos PIT.", file=sys.stderr)
        return 1
    entries = buy_entries(bars_by, sigs_by, args.warmup)
    window = artifact_window(bars_by)
    try:
        announce_artifacts(bars_by, strict=not args.allow_stale_artifacts)
        announce_signal_store(bars_by, args.period, args.warmup, strict=not args.allow_stale_artifacts)
    except (StaleArtifactError, SignalStoreGapError) as exc:
        print(f"*** ABORTA — {exc} ***", file=sys.stderr)
        return 3
    announce(args.max_positions, args.universe, len(bars_by), window=window)
    print("(Cada marco arma su propia config, la de la 479: el banner es el genérico.)")
    print(f"Pre-registro: {PREREG}")
    print(f"Tickers {len(bars_by)} · entradas {len(entries)} · ventana {window}\n", flush=True)

    rej = rejillas()
    for nombre, n in TAMANOS.items():
        assert len(rej[nombre].brazos) == n, f"{nombre}: {len(rej[nombre].brazos)} brazos, el §1 dice {n}"
    resultados = []
    for marco in r479.marcos(score_by, args.max_positions):
        if args.solo and marco.nombre != args.solo:
            continue
        print(
            f"== {marco.nombre} ({rej[marco.nombre].criterio}, tolerancia {100 * rej[marco.nombre].tol:+.2f} pp) ==",
            flush=True,
        )
        r = medir_marco(
            marco, rej[marco.nombre], entries, bars_by, sigs_by, log=lambda s: print(s, flush=True)
        )
        for n, x in sorted(r["lectura"].items()):
            b = r["brazos"][n]
            print(
                f"    {n:<16} D1 {100 * b['d1']:6.2f}% (valle {b['valle']}) ΔD1 {100 * x['d_d1']:+6.2f} "
                f"{'pasa' if x['pasa_d1'] else 'NO  '} · D3 {100 * b['d3']:6.2f}% ΔD3 {100 * x['d_d3']:+6.2f} "
                f"{'pasa' if x['pasa_d3'] else 'NO  '}{'  ← DA VUELTA' if x['da_vuelta'] else ''}",
                flush=True,
            )
        print(
            f"  valle de D1 en 2020: {r['n_valle_2020']} de {r['n_brazos']} · dan vuelta: {r['da_vuelta'] or 'ninguno'}"
            f" · {'anclado' if r['anclado'] else 'SIN ANCLA' if r['v1_reproduce'] is None else 'NO REPRODUCE'}\n",
            flush=True,
        )
        resultados.append(r)
    decision = regla(resultados)
    print(f"Regla del §5: {decision}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(
                {"ventana": str(window), "prereg": PREREG, "regla": decision, "marcos": resultados}, indent=1
            ),
            encoding="utf-8",
        )
    no_reproducen = [
        r["marco"]
        for r in resultados
        if r["v1_reproduce"] is False or (r["ancla_viva"] and not r["ancla_viva"]["reproduce"])
    ]
    if no_reproducen:
        print(f"*** NO REPRODUCEN: {no_reproducen} — esos marcos no se leen ***", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
