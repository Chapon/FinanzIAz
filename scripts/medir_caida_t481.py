"""Tarea 481, paso 1 — por qué la caída del oráculo del stop se separa menos con el orden del vivo.

Descriptivo: **no decide nada**. La 479 encontró que, con el control igualado y 21 sorteos, el
oráculo del stop le gana a la mediana del control en el marco del vivo (orden por
``ml_probability``, costo del vivo) por +2,10 pp de CAGR y baja la caída sólo 3,29 pp, contra un
umbral de 5,00; en los marcos alfabéticos la baja 7,13 y 5,33. Antes de elegir un instrumento para
ese marco (paso 2, por escrito y antes de correrlo) hay que saber **dónde** está la caída.

Para los tres marcos de la 477 (los de ``releer_validez_t479.marcos``), con la base, el oráculo y
los 21 sorteos del control igualado —la ``keep_prob`` exacta de la 479, que es un múltiplo impar
de 1/2048 porque la calibración es una bisección de diez pasos—, mide:

* la caída máxima, la fecha del pico y la del valle;
* las salidas por stop con fecha de salida dentro de [pico, valle], y su P/L;
* la caída de cada brazo **dentro del tramo de la caída de la base**.

**Ancla:** las medianas del control y los Δ del oráculo tienen que reproducir los de
``docs/sanity_oraculo_v2_t479_2026-12-01.md`` §3 al centésimo; si no, el montaje está mal y no se
lee nada. Sin red, sin tocar ``finanzias.db``.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

from analysis.harness_config import (
    LIVE_MAX_POSITIONS,
    LIVE_UNIVERSE_FILE,
    SignalStoreGapError,
    StaleArtifactError,
    announce,
    announce_artifacts,
    announce_signal_store,
    artifact_window,
)
from analysis.investigacion.ranking_t21 import load_bars_signals_scores
from analysis.investigacion.tp_cal_replay_t23 import buy_entries
from analysis.orden_del_dia import ORDEN_ALFABETICO, ORDEN_VIVO
from analysis.portfolio_sim import simulate_portfolio
from analysis.sanity_oraculo import SEMILLAS_SORTEO, corrida_de, evaluar_v2
from scripts.precompute_pit_signals import parse_universe_file
from scripts.releer_validez_t479 import marcos

# La `keep_prob` calibrada de cada marco (la 479 §2, redondeada a 4 decimales en el doc): la
# bisección de diez pasos termina en el medio de un intervalo de 1/1024, o sea en (2k+1)/2048.
KEEP_EXACTA = {
    "T477 alfabetico/harness": 619 / 2048,  # 0,3022
    "T477 alfabetico/vivo": 677 / 2048,  # 0,3306
    "T477 vivo/vivo": 635 / 2048,  # 0,3101
}
# Lo publicado por la 479 §3: mediana del control (CAGR, caída) y Δ del oráculo (CAGR, caída), en %.
ANCLA_479 = {
    "T477 alfabetico/harness": ((6.32, 34.26), (4.62, -7.13)),
    "T477 alfabetico/vivo": ((11.78, 33.08), (2.80, -5.33)),
    "T477 vivo/vivo": ((9.40, 35.75), (2.10, -3.29)),
}


def anatomia(curva: list[tuple[str, float]]) -> tuple[float, str, str]:
    """(caída máxima en fracción, fecha del pico, fecha del valle) de una curva de equity."""
    pico_v, pico_d = float("-inf"), ""
    peor, desde, hasta = 0.0, "", ""
    for d, v in curva:
        if v > pico_v:
            pico_v, pico_d = v, d
        if pico_v > 0 and (pico_v - v) / pico_v > peor:
            peor, desde, hasta = (pico_v - v) / pico_v, pico_d, d
    return peor, desde, hasta


def caida_en(curva: list[tuple[str, float]], desde: str, hasta: str) -> float:
    """La caída máxima de la curva **dentro** de [desde, hasta]."""
    return anatomia([(d, v) for d, v in curva if desde <= d <= hasta])[0]


def stops_en(trades, desde: str, hasta: str) -> tuple[int, float]:
    """Salidas por stop con fecha de salida en [desde, hasta], y su P/L sumado."""
    sel = [t for t in trades if "atr_stop" in (t.exit_reason or "") and desde <= t.exit_date <= hasta]
    return len(sel), sum(t.pnl for t in sel)


def describir(res, tramo_base: tuple[str, str]) -> dict[str, Any]:
    dd, desde, hasta = anatomia(res.equity_curve)
    assert abs(dd - res.max_dd) < 1e-12, "la anatomía no reproduce max_dd del simulador"
    n_stops_tramo, pnl_tramo = stops_en(res.trades, desde, hasta)
    n_stops_base, _ = stops_en(res.trades, *tramo_base)
    return {
        "max_dd": dd,
        "pico": desde,
        "valle": hasta,
        "stops_en_su_caida": n_stops_tramo,
        "pnl_stops_en_su_caida": pnl_tramo,
        "stops_total": sum(1 for t in res.trades if "atr_stop" in (t.exit_reason or "")),
        "trades": len(res.trades),
        "caida_en_el_tramo_de_la_base": caida_en(res.equity_curve, *tramo_base),
        "stops_en_el_tramo_de_la_base": n_stops_base,
    }


def medir(marco, entries, bars_by, sigs_by, log=print) -> dict[str, Any]:
    def correr(filtro):
        kw = dict(marco.kwargs)
        if filtro is not None:
            kw[marco.filtro_kw] = filtro
        return simulate_portfolio(entries, bars_by, sigs_by, **kw)

    t0 = time.monotonic()
    base = correr(None)
    _, b_desde, b_hasta = anatomia(base.equity_curve)
    tramo = (b_desde, b_hasta)
    oraculo = correr(marco.oraculo)
    keep = KEEP_EXACTA[marco.nombre]
    controles = [correr(marco.control(keep, s)) for s in SEMILLAS_SORTEO]
    v2 = evaluar_v2(
        corrida_de(base, marco.familia),
        corrida_de(oraculo, marco.familia),
        [corrida_de(c, marco.familia) for c in controles],
        marco.umbrales,
    )
    (med_c, med_d), (d_c, d_d) = ANCLA_479[marco.nombre]
    obtenido = (
        round(100 * v2["mediana_cagr_control"], 2),
        round(100 * v2["mediana_dd_control"], 2),
        round(100 * v2["d_cagr"], 2),
        round(100 * v2["d_dd"], 2),
    )
    reproduce = obtenido == (med_c, med_d, d_c, d_d)
    log(
        f"  ancla 479: control {obtenido[0]:.2f}% / {obtenido[1]:.2f}% · Δ oráculo {obtenido[2]:+.2f} / "
        f"{obtenido[3]:+.2f} → {'REPRODUCE' if reproduce else 'NO REPRODUCE'} · {time.monotonic() - t0:.0f}s"
    )
    desc_c = [describir(c, tramo) for c in controles]
    return {
        "marco": marco.nombre,
        "keep_prob": keep,
        "reproduce_479": reproduce,
        "obtenido": obtenido,
        "tramo_de_la_base": tramo,
        "base": describir(base, tramo),
        "oraculo": describir(oraculo, tramo),
        "controles": desc_c,
        "mediana_controles": {
            k: statistics.median(c[k] for c in desc_c)
            for k in (
                "max_dd",
                "stops_en_su_caida",
                "caida_en_el_tramo_de_la_base",
                "stops_en_el_tramo_de_la_base",
            )
        },
        "valles_de_los_controles": sorted({c["valle"] for c in desc_c}),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Tarea 481, paso 1 — dónde cae la caída en los marcos de la 477")
    p.add_argument("--universe", default=LIVE_UNIVERSE_FILE)
    p.add_argument("--period", default="10y")
    p.add_argument("--warmup", type=int, default=250)
    p.add_argument("--max-positions", type=int, default=LIVE_MAX_POSITIONS)
    p.add_argument("--json", default=None, help="dónde escribir el resultado completo")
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
    print("(Cada marco arma su propia config, la de la 477: el banner es el genérico.)")
    print(f"Tickers {len(bars_by)} · entradas {len(entries)} · ventana {window}\n", flush=True)

    nombres = {
        f"T477 {o}/{c}"
        for o, c in ((ORDEN_ALFABETICO, "harness"), (ORDEN_ALFABETICO, "vivo"), (ORDEN_VIVO, "vivo"))
    }
    resultados = []
    for m in marcos(score_by, args.max_positions):
        if m.nombre not in nombres:
            continue
        print(f"== {m.nombre} ==", flush=True)
        r = medir(m, entries, bars_by, sigs_by, log=lambda s: print(s, flush=True))
        b, o, mc = r["base"], r["oraculo"], r["mediana_controles"]
        print(
            f"  tramo de la caída de la base: {r['tramo_de_la_base'][0]} → {r['tramo_de_la_base'][1]}\n"
            f"  base    caída {100 * b['max_dd']:.2f}% ({b['pico']} → {b['valle']}), stops ahí {b['stops_en_su_caida']}\n"
            f"  oráculo caída {100 * o['max_dd']:.2f}% ({o['pico']} → {o['valle']}), stops ahí {o['stops_en_su_caida']}"
            f" · en el tramo de la base {100 * o['caida_en_el_tramo_de_la_base']:.2f}%, stops {o['stops_en_el_tramo_de_la_base']}\n"
            f"  control (mediana de 21) caída {100 * mc['max_dd']:.2f}%, stops en su caída {mc['stops_en_su_caida']}"
            f" · en el tramo de la base {100 * mc['caida_en_el_tramo_de_la_base']:.2f}%, stops {mc['stops_en_el_tramo_de_la_base']}\n"
            f"  valles de los controles: {r['valles_de_los_controles']}",
            flush=True,
        )
        resultados.append(r)
    if args.json:
        Path(args.json).write_text(
            json.dumps({"ventana": str(window), "marcos": resultados}, indent=1), encoding="utf-8"
        )
    return 0 if all(r["reproduce_479"] for r in resultados) else 4


if __name__ == "__main__":
    raise SystemExit(main())
