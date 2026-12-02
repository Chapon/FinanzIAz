"""Tarea 479 — releer con el sanity v2 la validez de los veredictos que usaban el de un sorteo.

Pre-registro: ``docs/sanity_oraculo_v2_prereg_t479_2026-12-01.md`` (``3042445``). El sanity v2
vive en ``analysis/sanity_oraculo.py``; este script sólo arma el **marco** de cada runner —la
celda donde va su oráculo y su config de cartera— importando su propio ``build_arms`` /
``arm_params``, sus constantes y los defaults de su ``main``, y corre en cada uno:

1. la celda sin filtro (la base de la razón de salidas);
2. el oráculo del runner;
3. el **v1**: el control de siempre, con la ``keep_prob`` y la semilla del runner. Tiene que
   **reproducir** el número publicado sobre esta muestra (§4 del pre-registro) — si no, el marco
   está mal armado y su v2 no se lee;
4. el **v2**: el control calibrado y los 21 sorteos.

Descriptivo sobre el instrumento: no decide ningún veredicto de trading, no cambia umbrales ni
runners. Sin red, sin tocar ``finanzias.db``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

import scripts.run_candidatas_t477 as t477
import scripts.run_exit_policy_t170 as t170
import scripts.run_signal_exit_delay_t219 as t219
import scripts.run_stop_cal_replay_t26 as t26
import scripts.run_stop_loosen_t34 as t34
import scripts.run_stop_price_redecide_t47 as t47
import scripts.run_stop_price_replay_t26b as t26b
import scripts.run_stop_value_t37 as t37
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
    costo_del_runner,
)
from analysis.investigacion.ranking_t21 import load_bars_signals_scores
from analysis.investigacion.tp_cal_replay_t23 import buy_entries
from analysis.orden_del_dia import ORDEN_ALFABETICO, ORDEN_VIVO, rank_del_orden
from analysis.portfolio_sim import simulate_portfolio
from analysis.sanity_oraculo import (
    FAMILIA_SENAL,
    FAMILIA_STOP,
    Corrida,
    Umbrales,
    correr_sanity_v2,
    corrida_de,
    evaluar_v1,
)
from analysis.scaleout_replay import CostModel, ScaleOutParams
from analysis.walkforward_power import regime_for_date
from scripts.precompute_pit_signals import parse_universe_file

CAPITAL = 50_000.0  # el default de `--capital` en los ocho runners


@dataclass
class Marco:
    nombre: str
    veredictos: str
    kwargs: dict[str, Any]  # celda + config de cartera, sin el filtro
    filtro_kw: str  # "stop_filter" o "senal_filter"
    familia: str
    oraculo: Callable
    control: Callable[[float, int], Callable]  # (keep_prob, semilla) -> filtro
    v1_keep: float | None  # None = la calcula el runner con la razón del oráculo (T219)
    v1_semilla: int
    umbrales: Umbrales
    publicado_v1: tuple[float, float | None] | None  # (ΔCAGR, ΔmaxDD) en pp; None = no hay


def _sin_filtro(arm: dict) -> dict:
    return {k: v for k, v in arm.items() if k not in ("stop_filter", "senal_filter")}


def _cartera(mp: int, cap_days: int, costs, **extra) -> dict[str, Any]:
    """El ``common`` que arman los ``main`` de los runners de stop, con sus defaults."""
    return dict(
        max_positions=mp,
        initial_capital=CAPITAL,
        cap_days=cap_days,
        so_params=ScaleOutParams(),
        costs=costs,
        regime_of=regime_for_date,
        allow_reentry_while_open=False,
        **extra,
    )


def _control_stop(keep: float, semilla: int):
    return t26.random_stop_filter(keep, seed=semilla)


def _control_senal(keep: float, semilla: int):
    return t219.azar_misma_tasa(keep, seed=semilla)


_STOP_T26B = Umbrales(t26b.SANITY_ORACLE_VS_RANDOM_CAGR, t26b.SANITY_ORACLE_VS_RANDOM_DD)
_STOP_T37 = Umbrales(t37.SANITY_ORACLE_VS_RANDOM_CAGR, t37.SANITY_ORACLE_VS_RANDOM_DD)
_PUB_T37 = (4.76, -6.75)  # la 164 §2 y la 478 (alfabético, costo del harness)


def marcos(score_by, mp: int = LIVE_MAX_POSITIONS) -> list[Marco]:
    """Los marcos del sanity de cada veredicto, en el orden de la tabla del pre-registro (§4)."""
    stop = dict(
        filtro_kw="stop_filter",
        familia=FAMILIA_STOP,
        oraculo=t26._oracle_stop_filter,
        control=_control_stop,
        v1_keep=t26.RANDOM_KEEP_PROB,
        v1_semilla=t26.RANDOM_KEEP_SEED,
    )
    out = [
        Marco(
            "T26",
            "T26",
            {
                **_sin_filtro(t26.build_arms()[t26.ORACLE_ARM]),
                **_cartera(mp, t26.CAP_DAYS, CostModel(), fill_mode=t26.HARNESS_FILL_MODE),
            },
            umbrales=_STOP_T26B,  # declarado en el pre-registro §3: la T26 no tenía este sanity
            publicado_v1=None,
            **stop,
        ),
        Marco(
            "T26b",
            "T26b",
            {
                **_sin_filtro(t26b.build_arms("decision")[t26b.ORACLE_ARM]),
                **_cartera(mp, t26b.CAP_DAYS, CostModel(), live_gates=False),
            },
            umbrales=_STOP_T26B,
            publicado_v1=(1.26, -3.85),
            **stop,
        ),
        Marco(
            "T34",
            "T34",
            {
                **_sin_filtro(t34.build_arms(live_gates=True, fill_mode="decision")[t34.ORACLE_ARM]),
                **_cartera(mp, t34.CAP_DAYS, CostModel()),
            },
            umbrales=Umbrales(t34.SANITY_ORACLE_VS_RANDOM_CAGR, t34.SANITY_ORACLE_VS_RANDOM_DD),
            publicado_v1=_PUB_T37,
            **stop,
        ),
        Marco(
            "T37",
            "T37 / T167",
            {**_sin_filtro(t37.build_arms()[t37.ORACLE_ARM]), **_cartera(mp, t37.CAP_DAYS, CostModel())},
            umbrales=_STOP_T37,
            publicado_v1=_PUB_T37,
            **stop,
        ),
        Marco(
            "T47",
            "T47",
            {
                **_sin_filtro(t26b.build_arms(t47.FILL_MODE)[t26b.ORACLE_ARM]),
                **_cartera(mp, t47.CAP_DAYS, CostModel(), live_gates=t47.LIVE_GATES),
            },
            umbrales=_STOP_T26B,  # el T47 importa `evaluate_sanity` del 26b
            publicado_v1=_PUB_T37,
            **stop,
        ),
        Marco(
            "T170",
            "T170",
            {
                **t37.arm_params(*t170.CHALLENGER_CELL),
                **_cartera(mp, t170.CAP_DAYS, costo_del_runner(COSTO_HARNESS)),
            },
            umbrales=_STOP_T37,
            publicado_v1=_PUB_T37,
            **stop,
        ),
    ]
    for orden, costo, pub in (
        (ORDEN_ALFABETICO, COSTO_HARNESS, _PUB_T37),
        (ORDEN_ALFABETICO, COSTO_VIVO, (3.12, -8.53)),
        (ORDEN_VIVO, COSTO_VIVO, (2.37, -3.61)),
    ):
        out.append(
            Marco(
                f"T477 {orden}/{costo}",
                "T477",
                {
                    **t37.arm_params(*t170.CHALLENGER_CELL),
                    **_cartera(
                        mp,
                        t477.CAP_DAYS,
                        costo_del_runner(costo),
                        rank_score=rank_del_orden(orden, score_by),
                    ),
                },
                umbrales=_STOP_T37,
                publicado_v1=pub,
                **stop,
            )
        )
    ns = argparse.Namespace(max_positions=mp, capital=CAPITAL, cap_days=t219.CAP_DAYS, costo=COSTO_HARNESS)
    out.append(
        Marco(
            "T219",
            "T219",
            {**t219._common_kwargs(ns), "so_params": t219._so_params(t219.ORACULO)},
            filtro_kw="senal_filter",
            familia=FAMILIA_SENAL,
            oraculo=t219._oraculo_salida,
            control=_control_senal,
            v1_keep=None,
            v1_semilla=t219.AZAR_SEED,
            umbrales=Umbrales(t219.SANITY_ORACULO_VS_AZAR_CAGR, None),
            publicado_v1=(24.30, None),
        )
    )
    return out


def reproduce(v1: dict, publicado: tuple[float, float | None] | None) -> bool | None:
    """¿El v1 de este marco da el número publicado, al centésimo de pp? ``None`` = no hay."""
    if publicado is None:
        return None
    ok = round(100 * v1["d_cagr"], 2) == publicado[0]
    if publicado[1] is not None:
        ok = ok and round(100 * v1["d_dd"], 2) == publicado[1]
    return ok


def releer(marco: Marco, entries, bars_by, sigs_by, *, solo_v1: bool = False, log=print) -> dict[str, Any]:
    def correr(filtro) -> Corrida:
        kw = dict(marco.kwargs)
        if filtro is not None:
            kw[marco.filtro_kw] = filtro
        return corrida_de(simulate_portfolio(entries, bars_by, sigs_by, **kw), marco.familia)

    t0 = time.monotonic()
    base = correr(None)
    oraculo = correr(marco.oraculo)
    keep_v1 = marco.v1_keep
    if keep_v1 is None:  # la T219 iguala por la razón del oráculo, medida en la corrida
        keep_v1 = min(1.0, oraculo.fraccion / base.fraccion) if base.fraccion > 0 else 1.0
    control_v1 = correr(marco.control(keep_v1, marco.v1_semilla))
    v1 = evaluar_v1(oraculo, control_v1, marco.umbrales)
    repro = reproduce(v1, marco.publicado_v1)
    log(
        f"  v1 (keep {keep_v1:.3f}, semilla {marco.v1_semilla}): ΔCAGR {100 * v1['d_cagr']:+.2f} · "
        f"ΔDD {100 * v1['d_dd']:+.2f} · publicado {marco.publicado_v1} → "
        f"{'REPRODUCE' if repro else 'NO REPRODUCE' if repro is False else 'sin número publicado'}"
    )
    log(
        f"  oráculo CAGR {100 * oraculo.cagr:.2f}% · caída {100 * oraculo.max_dd:.2f}% · "
        f"control v1 CAGR {100 * control_v1.cagr:.2f}% · caída {100 * control_v1.max_dd:.2f}% · "
        f"fracción base {base.fraccion:.4f} / oráculo {oraculo.fraccion:.4f} / control v1 {control_v1.fraccion:.4f}"
    )
    resultado: dict[str, Any] = {
        "marco": marco.nombre,
        "veredictos": marco.veredictos,
        "familia": marco.familia,
        "umbrales": {"cagr": marco.umbrales.cagr, "caida": marco.umbrales.caida},
        "v1": {**v1, "keep_prob": keep_v1, "semilla": marco.v1_semilla, "control": control_v1.__dict__},
        "v1_publicado": marco.publicado_v1,
        "v1_reproduce": repro,
    }
    if solo_v1:
        return resultado
    v2 = correr_sanity_v2(
        correr, marco.oraculo, marco.control, marco.umbrales, base=base, oraculo=oraculo, log=log
    )
    log(
        f"  v2: {v2['estado']} · razón oráculo {v2['razon_oraculo']:.3f} / control {v2['razon_control_mediana']:.3f}"
        f" · ΔCAGR {100 * v2['d_cagr']:+.2f} · ΔDD {100 * v2['d_dd']:+.2f} · "
        f"el v1 pasaría en {v2['v1_pasaria_en']} de {v2['sorteos']} · {time.monotonic() - t0:.0f}s"
    )
    (c10, c90), (d10, d90) = v2["d_cagr_p10_p90"], v2["d_dd_p10_p90"]
    log(
        f"  descriptivo: keep_prob {v2['keep_prob']:.4f} · mediana del control CAGR "
        f"{100 * v2['mediana_cagr_control']:.2f}% / caída {100 * v2['mediana_dd_control']:.2f}% · "
        f"el oráculo supera en CAGR a {v2['oraculo_supera_en_cagr']} de {v2['sorteos']} y queda debajo en caída "
        f"de {v2['oraculo_debajo_en_caida']} · ΔCAGR [p10 {100 * c10:+.2f}, p90 {100 * c90:+.2f}] · "
        f"ΔDD [p10 {100 * d10:+.2f}, p90 {100 * d90:+.2f}]"
    )
    return {**resultado, "v2": v2}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Tarea 479 — la validez de los veredictos, con el sanity v2")
    p.add_argument("--universe", default=LIVE_UNIVERSE_FILE)
    p.add_argument("--period", default="10y")
    p.add_argument("--warmup", type=int, default=250)
    p.add_argument("--max-positions", type=int, default=LIVE_MAX_POSITIONS)
    p.add_argument("--marcos", nargs="*", default=None, help="sólo estos (por nombre); default, todos")
    p.add_argument("--json", default=None, help="dónde escribir el resultado completo")
    p.add_argument(
        "--solo-v1", action="store_true", help="valida el montaje (§4): base, oráculo y v1, sin el v2"
    )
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
    announce(
        args.max_positions,
        args.universe,
        len(bars_by),
        window=window,
        eval_mode=t37.EVAL_MODE,
        fill_mode=t37.FILL_MODE,
        live_gates=t37.LIVE_GATES,
    )
    print("(Cada marco arma su propia config: el banner es el de la T37.)")
    print(f"Tickers {len(bars_by)} · entradas {len(entries)} · ventana {window}\n", flush=True)

    todos = marcos(score_by, args.max_positions)
    if args.marcos:
        todos = [m for m in todos if m.nombre in set(args.marcos)]
    resultados = []
    for m in todos:
        print(f"== {m.nombre} ({m.veredictos}) ==", flush=True)
        resultados.append(
            releer(m, entries, bars_by, sigs_by, solo_v1=args.solo_v1, log=lambda s: print(s, flush=True))
        )
    if args.json:
        Path(args.json).write_text(
            json.dumps({"ventana": str(window), "marcos": resultados}, indent=1, default=str),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
