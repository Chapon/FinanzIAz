"""
Runner T6.1 — exit replay sobre los ciclos reales (roadmap v3, Sprint 6).

Corre desde la raíz del repo (Windows, o sandbox con un backup de la DB):

    python scripts/run_exit_replay_t61.py [--db PATH] [--account 1]
        [--cap-days 20] [--period 10y] [--atr-from-defaults] [--json]

Variantes (ver analysis/exit_replay.py):
    a) confirm_next_scan  — SELL de señal ejecuta al scan siguiente
    b) score_threshold    — skip SELLs de señal con score ≥ 0.25
    c) min_holding_2 / 3  — SELL de señal diferido hasta edad ≥ 2/3 días hábiles

Kill criteria (upfront): ship si ΔP/L ≥ +2 pts (% capital inicial) y
max DD ajustado ≤ 1.5× el real.

Los ATR params salen de la config VIVA, y si no se puede leer **levanta** (tarea
102). Antes caía en silencio a los defaults del engine — que traen el stop duro a
2.0×ATR, o sea el desvío que la 92 midió en 7,16 pp de CAGR: el camino de escape
devolvía justo la política que este runner existe para no suponer. Para correr con
los defaults a propósito está `--atr-from-defaults`, que lo avisa por stderr.

Las barras salen del cache **Parquet** (tarea 102). Leían de `historical_data_cache`,
que tiene CERO filas desde que la ARQ1 movió el cache — y como un evento sin barras
pasa sin modificar, las cuatro variantes salían `mod=0`/`Δ=0`, indistinguible de
"la variante no cambia nada". La columna `s/dato` de la tabla es la que separa las
dos lecturas, y si se saltea TODO lo modificable el runner sale con **exit 2**.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

from analysis.exit_replay import (
    AtrParams,
    ReplayReport,
    build_report,
    simulate_variant,
)
from analysis.harness_config import StaleArtifactError, announce_artifacts, artifact_window

# Lo que este runner le presta a otros vive en analysis/investigacion/ (tarea 462);
# se re-exporta para que ``from scripts.run_exit_replay_t61 import ...`` siga andando.
from analysis.investigacion.exit_replay_t61 import (
    DEFAULT_PERIOD,
    SinPrecios,  # noqa: F401 — re-export
    _atr_params_from_settings,
    build_sell_events,
    exigir_precios,  # noqa: F401 — re-export
    make_bar_loader,
)
from analysis.metricas_de_cuenta import load_snapshots, resolve_account_id
from database.readonly import readonly_uri

DEFAULT_DB = "finanzias.db"


VARIANTS: list[tuple[str, str, dict]] = [
    ("a_confirm_next_scan", "confirm_next_scan", {}),
    ("b_score_threshold_025", "score_threshold", {"sell_threshold": 0.25}),
    ("c_min_holding_2d", "min_holding", {"min_holding_days": 2}),
    ("c_min_holding_3d", "min_holding", {"min_holding_days": 3}),
]


def run(
    db_path: Path,
    account_id: int,
    cap_days: int,
    *,
    period: str = DEFAULT_PERIOD,
    atr_from_defaults: bool = False,
    strict_artifacts: bool = True,
) -> tuple[list[ReplayReport], dict]:
    con = sqlite3.connect(readonly_uri(db_path), uri=True)  # sólo lee (tarea 191)
    try:
        # Tarea 99: sin `--account` explícito, la cuenta es la **VIVA** (resuelta
        # contra `is_active`), no el literal 1. La 1 está pausada desde el
        # 2026-07-01 y tiene 91 fills congelados, así que el default viejo no
        # fallaba: medía una cuenta muerta y devolvía una tabla creíble.
        account_id = resolve_account_id(con, account_id)
        events = build_sell_events(con, account_id)
        bar_loader = make_bar_loader(period)

        # Frescura del cohorte antes de pagar la corrida (tarea 101). Este runner
        # entro a la poblacion recien ahora, porque hasta la 102 leia de una tabla
        # vacia y no tocaba el sustrato compartido. Lee las barras y NO el store de
        # senales: replaya fills reales, no senales precomputadas.
        bars_by = {t: b for t in sorted({e.ticker for e in events}) if (b := bar_loader(t))}
        announce_artifacts(bars_by, strict=strict_artifacts)
        ventana = artifact_window(bars_by)
        snaps = load_snapshots(con, account_id)
        real_curve = [(s.snapshot_at.strftime("%Y-%m-%d"), s.total_equity) for s in snaps]
        cap_row = con.execute(
            "SELECT initial_capital FROM paper_accounts WHERE id = ?", (account_id,)
        ).fetchone()
        initial_capital = float(cap_row[0]) if cap_row else 50_000.0
        atr_p = AtrParams() if atr_from_defaults else _atr_params_from_settings()
        if atr_from_defaults:
            print(
                "AVISO: --atr-from-defaults — se corre con los defaults del engine "
                "(stop duro 2.0xATR), que es el desvio que la tarea 92 midio en 7,16 pp "
                "de CAGR. NO es la politica viva.",
                file=sys.stderr,
            )

        reports: list[ReplayReport] = []
        for label, variant, kw in VARIANTS:
            sims = simulate_variant(events, bar_loader, variant, cap_days=cap_days, atr_p=atr_p, **kw)
            rep = build_report(
                variant, sims, real_curve, initial_capital=initial_capital, bar_loader=bar_loader
            )
            rep.variant = label
            reports.append(rep)

        ctx: dict[str, Any] = {
            "db": str(db_path),
            "account_id": account_id,
            "n_sell_events": len(events),
            "n_signal_sells": sum(1 for e in events if e.is_signal_sell),
            "initial_capital": initial_capital,
            "cap_days": cap_days,
            "period": period,
            "ventana_artefactos": str(ventana) if ventana else None,
            "atr_from_defaults": atr_from_defaults,
            "atr_params": vars(atr_p) if not hasattr(atr_p, "__dict__") else atr_p.__dict__,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        return reports, ctx
    finally:
        con.close()


def _fmt_pct(x, d=2):
    return "—" if x is None else f"{100 * x:+.{d}f}%"


def render_table(reports: list[ReplayReport], ctx: dict) -> str:
    lines = [
        f"T6.1 exit replay — {ctx['n_sell_events']} SELLs "
        f"({ctx['n_signal_sells']} por señal) · cap {ctx['cap_days']}d · "
        f"capital {ctx['initial_capital']:,.0f}",
        "",
        f"{'variante':<24} {'mod':>4} {'s/dato':>6} {'ΔP/L $':>10} {'ΔP/L pts':>9} "
        f"{'DD real':>8} {'DD sim':>8} {'ratio':>6} {'extra ret':>10} "
        f"{'capture':>8} {'PASS':>5}",
    ]
    for r in reports:
        lines.append(
            f"{r.variant:<24} {r.n_modified:>4} {r.n_skipped_no_data:>6} "
            f"{r.pnl_delta_total:>+10.2f} "
            f"{r.pnl_delta_pts:>+9.2f} {100 * r.max_dd_real:>7.2f}% "
            f"{100 * r.max_dd_sim:>7.2f}% {r.dd_ratio:>6.2f} "
            f"{_fmt_pct(r.median_extra_return):>10} "
            f"{_fmt_pct(r.capture_ratio_median, 0):>8} "
            f"{'✅' if r.passes_kill_criteria else '—':>5}"
        )
        if r.exits_by_reason:
            lines.append(f"{'':<24}   exits: {r.exits_by_reason}")
    lines.append("")
    lines.append(f"Barras: cache Parquet, period {ctx['period']}")
    lines.append("Kill criteria: ΔP/L ≥ +2.00 pts y DD ratio ≤ 1.50")
    lines.append(
        "`s/dato` = eventos modificables que NO se pudieron simular: sin frame, el "
        "dia del fill no es barra, o el SELL es mas nuevo que el cache. Un `mod=0` con "
        "`s/dato=0` es «la variante no cambia nada»; con `s/dato>0` es otra cosa."
    )
    return "\n".join(lines)


def sin_datos_del_todo(reports: list[ReplayReport]) -> bool:
    """¿Se salteó **todo** lo modificable por falta de barras? (tarea 102)

    El fail-open era mudo: con la fuente vacía las cuatro variantes decían `mod=0`
    y `Δ=0`, indistinguible de *"la variante no mueve la aguja"*. Éste es el
    predicado que separa las dos lecturas, y **no tiene flag para saltearlo**: no
    hay ningún caso legítimo de *"corré el replay sin datos"*. Con datos parciales
    el runner sigue — el número está en la columna `s/dato` y se lee.
    """
    modificables = [r for r in reports if r.n_modified + r.n_skipped_no_data > 0]
    return bool(modificables) and all(r.n_modified == 0 for r in modificables)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="T6.1 exit replay harness")
    p.add_argument("--db", default=None)
    p.add_argument(
        "--account",
        type=int,
        default=None,
        help="id de cuenta; sin esto se resuelve la cuenta VIVA contra is_active (tarea 99)",
    )
    p.add_argument("--cap-days", type=int, default=20)
    p.add_argument(
        "--period",
        default=DEFAULT_PERIOD,
        help=f"period del frame Parquet a leer (default {DEFAULT_PERIOD}, el que tiene cobertura)",
    )
    p.add_argument(
        "--allow-stale-artifacts",
        action="store_true",
        help="Sigue aunque el cohorte este desalineado (hay que declararlo en el pre-registro).",
    )
    p.add_argument(
        "--atr-from-defaults",
        action="store_true",
        help="Usa los defaults del engine en vez de la config viva. Los defaults traen "
        "el stop duro a 2.0xATR: la tarea 92 lo midio en 7,16 pp de CAGR.",
    )
    p.add_argument("--json", action="store_true", help="dump JSON a stdout")
    args = p.parse_args(argv)

    db_path = Path(args.db) if args.db else _HERE.parent / DEFAULT_DB
    if not db_path.exists():
        print(f"db no encontrada: {db_path}", file=sys.stderr)
        return 1

    try:
        reports, ctx = run(
            db_path,
            args.account,
            args.cap_days,
            period=args.period,
            atr_from_defaults=args.atr_from_defaults,
            strict_artifacts=not args.allow_stale_artifacts,
        )
    except StaleArtifactError as e:
        print(f"COHORTE DESALINEADO: {e}", file=sys.stderr)
        return 3

    # El fail-open deja de ser mudo (tarea 102): si NO se pudo modificar un solo
    # evento por falta de barras, la tabla diria `mod=0` en las cuatro variantes y
    # se leeria como un resultado. No lo es, y sale distinto de cero.
    if sin_datos_del_todo(reports):
        print(render_table(reports, ctx), file=sys.stderr)
        print(
            f"\nSIN DATOS: los {reports[0].n_skipped_no_data} eventos modificables se "
            f"saltearon por falta de barras (period {ctx['period']}). El resultado de "
            "arriba NO dice que las variantes no cambien nada: dice que no se midio "
            "ninguna. Revisar el cache Parquet o probar otro --period.",
            file=sys.stderr,
        )
        return 2

    if args.json:
        print(
            json.dumps(
                {"context": ctx, "reports": [r.to_dict() for r in reports]},
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
    else:
        print(render_table(reports, ctx))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
