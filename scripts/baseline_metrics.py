"""
Baseline metrics dump — Sprint 0 anchor.

Reads paper-trading state from ``finanzias.db`` (or a supplied path) and
computes a fixed set of performance metrics per paper account, both overall
and broken down by month. Persists the result as a timestamped JSON in
``data/baselines/`` and prints a console-friendly table.

Why this exists
---------------
Sprint 0 of the validation-first roadmap calls for a frozen snapshot of
current paper-trading performance, so subsequent T-feature attribution
(Sprint 2) can be measured against a *real* baseline rather than gut feel.
The same script is meant to be re-runnable at any point to track drift.

Metrics
-------
Equity-based (from ``paper_equity_snapshots``, last per calendar day):
    period_return, cagr, sharpe_annual, max_drawdown, max_dd_date,
    n_trading_days, calendar_days

Trade-based (from ``paper_orders`` where ``status='filled'``, FIFO matched):
    n_buys, n_sells, notional_volume, turnover_annual,
    n_round_trips, win_rate, profit_factor, expectancy_dollars,
    expectancy_pct, avg_holding_days

Monthly breakdown
-----------------
For each ``YYYY-MM`` with data: period_return, sharpe, max_dd, round-trip
stats (closed in that month).

Usage
-----
    python scripts/baseline_metrics.py
    python scripts/baseline_metrics.py --db backups/finanzias_2026-05-26_00-28-50_daily.db
    python scripts/baseline_metrics.py --out data/baselines  --no-write
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Corrido como `python scripts/baseline_metrics.py`, la raíz del repo no está en el path, y
# hasta la tarea 191 este script no importaba nada del repo. Ahora importa el helper de
# solo-lectura, que es el que evita dejar `-shm`/`-wal` en un backup, y desde la 483 las
# métricas que presta, que viven en `analysis/`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Lo que este script le presta a otros vive en analysis/metricas_de_cuenta.py (tarea 483);
# se re-exporta para que ``from scripts.baseline_metrics import ...`` siga andando.
from analysis.metricas_de_cuenta import (
    CALENDAR_DAYS_PER_YEAR,
    AccountSnapshot,
    Fill,
    daily_endpoints,
    equity_metrics,
    fifo_match,
    load_accounts,
    load_fills,
    load_open_positions,
    load_snapshots,
    monthly_breakdown,
    trade_stats,
)
from analysis.metricas_de_cuenta import TRADING_DAYS_PER_YEAR as TRADING_DAYS_PER_YEAR
from analysis.metricas_de_cuenta import NoLiveAccount as NoLiveAccount
from analysis.metricas_de_cuenta import Trade as Trade
from analysis.metricas_de_cuenta import _parse_dt as _parse_dt
from analysis.metricas_de_cuenta import _parse_dt_req as _parse_dt_req
from analysis.metricas_de_cuenta import cagr as cagr
from analysis.metricas_de_cuenta import daily_returns as daily_returns
from analysis.metricas_de_cuenta import max_drawdown as max_drawdown
from analysis.metricas_de_cuenta import period_return as period_return
from analysis.metricas_de_cuenta import resolve_account_id as resolve_account_id
from analysis.metricas_de_cuenta import sharpe_annual as sharpe_annual
from database.readonly import readonly_uri  # después del sys.path.insert (tarea 191)

# ── Constants ────────────────────────────────────────────────────────────────

# Min sample sizes below which the metric is annotated as fragile
MIN_DAYS_FOR_SHARPE = 5
MIN_DAYS_FOR_CAGR = 30


# ── Data containers ──────────────────────────────────────────────────────────


@dataclass
class AccountResult:
    account_id: int
    name: str
    initial_capital: float
    overall: dict[str, Any] = field(default_factory=dict)
    monthly: list[dict[str, Any]] = field(default_factory=list)
    open_positions: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ── Pure metric functions (no I/O — easy to unit test) ───────────────────────


def turnover_metrics(
    fills: list[Fill],
    endpoints: list[tuple[datetime, float]],
) -> dict[str, Any]:
    """Notional volume and annualised turnover.

    Convention: each fill (BUY or SELL) contributes its own notional. This
    matches the "two-sided" turnover convention used by most fund prospectuses
    when reported as ``notional/avg_equity`` without halving.
    """
    notional = sum(f.notional for f in fills)
    if not endpoints:
        return {
            "n_buys": sum(1 for f in fills if f.side == "BUY"),
            "n_sells": sum(1 for f in fills if f.side == "SELL"),
            "notional_volume": notional,
            "avg_equity": None,
            "turnover_period": None,
            "turnover_annual": None,
        }
    avg_eq = sum(eq for _, eq in endpoints) / len(endpoints)
    days = (endpoints[-1][0].date() - endpoints[0][0].date()).days
    turnover_period = (notional / avg_eq) if avg_eq > 0 else None
    if turnover_period is not None and days > 0:
        turnover_annual = turnover_period * (CALENDAR_DAYS_PER_YEAR / days)
    else:
        turnover_annual = None
    return {
        "n_buys": sum(1 for f in fills if f.side == "BUY"),
        "n_sells": sum(1 for f in fills if f.side == "SELL"),
        "notional_volume": notional,
        "avg_equity": avg_eq,
        "turnover_period": turnover_period,
        "turnover_annual": turnover_annual,
    }


# ── Top-level orchestration ──────────────────────────────────────────────────


def compute_account(
    account: dict[str, Any],
    fills: list[Fill],
    snapshots: list[AccountSnapshot],
    open_positions: list[dict[str, Any]],
) -> AccountResult:
    result = AccountResult(
        account_id=account["id"],
        name=account["name"],
        initial_capital=float(account["initial_capital"]),
    )

    eq = equity_metrics(snapshots)
    to = turnover_metrics(fills, daily_endpoints(snapshots))
    trades, _open_lots = fifo_match(fills)
    ts = trade_stats(trades)

    result.overall = {
        **eq,
        **to,
        **ts,
        "strategy": account.get("strategy"),
        "allocation_mode": account.get("allocation_mode"),
        "is_active": bool(account.get("is_active", True)),
    }

    # Annotations for thin samples
    if eq["n_daily_returns"] is not None and eq["n_daily_returns"] < MIN_DAYS_FOR_SHARPE:
        result.notes.append(f"sharpe based on {eq['n_daily_returns']} daily returns — fragile")
    if eq["calendar_days"] is not None and eq["calendar_days"] < MIN_DAYS_FOR_CAGR:
        result.notes.append(f"cagr extrapolated from {eq['calendar_days']} calendar days — fragile")
    if ts["n_round_trips"] is not None and ts["n_round_trips"] < 10:
        result.notes.append(f"trade stats based on {ts['n_round_trips']} round trips — noisy")

    result.monthly = monthly_breakdown(snapshots, trades)
    result.open_positions = open_positions
    return result


def write_json(results: list[AccountResult], db_path: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
    target = out_dir / f"baseline_{ts}.json"
    payload: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "db_path": str(db_path),
        "accounts": [
            {
                "account_id": r.account_id,
                "name": r.name,
                "initial_capital": r.initial_capital,
                "notes": r.notes,
                "overall": r.overall,
                "monthly": r.monthly,
                "open_positions": r.open_positions,
            }
            for r in results
        ],
    }
    target.write_text(json.dumps(payload, indent=2, default=_json_default), encoding="utf-8")
    return target


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    raise TypeError(f"Type {type(o).__name__} not JSON-serialisable")


# ── Console formatting ───────────────────────────────────────────────────────


def _fmt_pct(x: float | None, digits: int = 2) -> str:
    return f"{x * 100:.{digits}f}%" if x is not None else "—"


def _fmt_money(x: float | None) -> str:
    return f"${x:,.2f}" if x is not None else "—"


def _fmt_ratio(x: float | None, digits: int = 2) -> str:
    if x is None:
        return "—"
    if math.isinf(x):
        return "∞"
    return f"{x:.{digits}f}"


def print_account(result: AccountResult) -> None:
    o = result.overall
    print()
    print("═" * 78)
    print(
        f"Cuenta #{result.account_id} — {result.name}   "
        f"(capital inicial {_fmt_money(result.initial_capital)})"
    )
    print("─" * 78)
    if o.get("first_snapshot_at"):
        print(
            f"Periodo: {o['first_snapshot_at'][:10]} → {o['last_snapshot_at'][:10]}  "
            f"({o['calendar_days']} días calendario, {o['n_trading_days']} días con snap)"
        )
        print(f"Equity: {_fmt_money(o['start_equity'])} → {_fmt_money(o['end_equity'])}")
    else:
        print("Sin snapshots de equity — saltea métricas equity-based.")

    print()
    print(f"{'Métrica':<28} {'Valor':>18}")
    print("─" * 48)
    print(f"{'Period return':<28} {_fmt_pct(o.get('period_return')):>18}")
    print(f"{'CAGR (anual)':<28} {_fmt_pct(o.get('cagr')):>18}")
    print(f"{'Sharpe (anual, Rf=0)':<28} {_fmt_ratio(o.get('sharpe_annual')):>18}")
    print(f"{'Max drawdown':<28} {_fmt_pct(o.get('max_drawdown')):>18}")
    if o.get("max_dd_date"):
        print(f"{'  (fecha del trough)':<28} {o['max_dd_date']:>18}")
    print(f"{'Turnover (anual)':<28} {_fmt_ratio(o.get('turnover_annual')):>18}")
    print(f"{'Notional fills':<28} {_fmt_money(o.get('notional_volume')):>18}")
    fills_str = f"{o.get('n_buys', 0)} / {o.get('n_sells', 0)}"
    print(f"{'Fills (BUY / SELL)':<28} {fills_str:>18}")
    print(f"{'Round trips cerrados':<28} {o.get('n_round_trips', 0):>18}")
    print(f"{'Win rate':<28} {_fmt_pct(o.get('win_rate')):>18}")
    print(f"{'Profit factor':<28} {_fmt_ratio(o.get('profit_factor')):>18}")
    print(f"{'Expectancy ($)':<28} {_fmt_money(o.get('expectancy_dollars')):>18}")
    print(f"{'Expectancy (%)':<28} {_fmt_pct(o.get('expectancy_pct')):>18}")
    print(f"{'Holding promedio (días)':<28} {_fmt_ratio(o.get('avg_holding_days'), 1):>18}")

    if result.notes:
        print()
        print("Notas:")
        for n in result.notes:
            print(f"  • {n}")

    if result.monthly:
        print()
        print("Breakdown mensual:")
        hdr = f"{'Mes':<8} {'Ret':>8} {'Sharpe':>8} {'MaxDD':>8} {'Trades':>7} {'Win%':>7} {'PF':>6}"
        print(hdr)
        print("─" * len(hdr))
        for m in result.monthly:
            print(
                f"{m['month']:<8} "
                f"{_fmt_pct(m['period_return'], 1):>8} "
                f"{_fmt_ratio(m['sharpe_annual'], 2):>8} "
                f"{_fmt_pct(m['max_drawdown'], 1):>8} "
                f"{m['n_round_trips']:>7} "
                f"{_fmt_pct(m['win_rate'], 0):>7} "
                f"{_fmt_ratio(m['profit_factor'], 2):>6}"
            )

    if result.open_positions:
        print()
        print(f"Posiciones abiertas: {len(result.open_positions)}")
        for p in result.open_positions:
            print(
                f"  {p['ticker']:<6} {p['shares']:>10.2f} @ "
                f"{_fmt_money(p['avg_cost'])}  (cost {_fmt_money(p['cost_basis'])})"
            )


# ── Entry point ──────────────────────────────────────────────────────────────


def run(db_path: Path, out_dir: Path, write: bool = True) -> dict[str, Any]:
    """Public entry point: returns the payload that gets written to disk."""
    con = sqlite3.connect(readonly_uri(db_path), uri=True)
    try:
        accounts = load_accounts(con)
        results: list[AccountResult] = []
        for acct in accounts:
            fills = load_fills(con, acct["id"])
            snaps = load_snapshots(con, acct["id"])
            opens = load_open_positions(con, acct["id"])
            results.append(compute_account(acct, fills, snaps, opens))
    finally:
        con.close()

    for r in results:
        print_account(r)

    if write:
        target = write_json(results, db_path, out_dir)
        print()
        print(f"✓ Baseline persistido en {target}")
    else:
        print()
        print("(--no-write: no se escribió JSON)")

    return {"accounts": [r.__dict__ for r in results]}


def _default_db() -> Path:
    return Path(__file__).resolve().parent.parent / "finanzias.db"


def _default_out() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "baselines"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=_default_db(), help="ruta a la SQLite DB")
    parser.add_argument("--out", type=Path, default=_default_out(), help="directorio para el JSON")
    parser.add_argument("--no-write", action="store_true", help="no escribir el JSON (sólo imprime)")
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"ERROR: DB no encontrada: {args.db}")
        return 1

    run(args.db, args.out, write=not args.no_write)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
