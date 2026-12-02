"""Las métricas de una cuenta paper leídas de la base: fills, snapshots, el FIFO de
round-trips, CAGR / Sharpe / caída y el desglose mensual (tarea 483).

Mudado tal cual desde ``scripts/baseline_metrics.py``, que lo re-exporta: ``from
scripts.baseline_metrics import ...`` sigue andando. Lo importaban once scripts y
``analysis/investigacion/exit_replay_t61.py`` de un script. Las funciones reciben una
conexión ``sqlite3`` ya abierta: abrirla —en solo lectura, contra el ``--db`` que se
mide— sigue siendo de quien llama (tarea 191).
"""

from __future__ import annotations

import math
import sqlite3
import sys
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# ── Constants ────────────────────────────────────────────────────────────────

TRADING_DAYS_PER_YEAR = 252
CALENDAR_DAYS_PER_YEAR = 365


# ── Data containers ──────────────────────────────────────────────────────────


@dataclass
class Fill:
    """One filled ``paper_order`` row."""

    order_id: int
    ticker: str
    side: str  # "BUY" | "SELL"
    shares: float
    price: float
    commission: float
    slippage: float
    filled_at: datetime

    @property
    def notional(self) -> float:
        return self.shares * self.price

    @property
    def gross_cost(self) -> float:
        """Cash paid (BUY) including fees, or proceeds received (SELL) net of fees."""
        if self.side == "BUY":
            return self.notional + self.commission + self.slippage
        return self.notional - self.commission - self.slippage


@dataclass
class Trade:
    """A FIFO-matched round trip closing event (one per SELL fill)."""

    ticker: str
    open_date: datetime  # earliest BUY date among consumed lots
    close_date: datetime
    shares: float
    cost_basis: float  # total cost incl. fees/slippage of consumed BUY lots
    proceeds: float  # net of SELL fees/slippage
    holding_days: float

    @property
    def pnl(self) -> float:
        return self.proceeds - self.cost_basis

    @property
    def pnl_pct(self) -> float:
        return (self.proceeds / self.cost_basis - 1.0) if self.cost_basis > 0 else 0.0

    @property
    def is_win(self) -> bool:
        return self.pnl > 0


@dataclass
class AccountSnapshot:
    """One row from ``paper_equity_snapshots``."""

    snapshot_at: datetime
    total_equity: float
    cash: float
    positions_value: float


# ── DB loading ───────────────────────────────────────────────────────────────


def _parse_dt_req(value: str | None) -> datetime:
    """Como ``_parse_dt`` pero **exige** el valor.

    Las queries que lo usan filtran ``IS NOT NULL``, asi que un None ahi seria un
    desvio del SQL —no un dato faltante— y conviene que grite en vez de propagar
    un None a un dataclass que no lo admite.
    """
    dt = _parse_dt(value)
    if dt is None:
        raise ValueError("fecha nula donde el SQL garantiza NOT NULL")
    return dt


def _parse_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    # SQLite stores naive ISO strings; fromisoformat handles microseconds.
    return datetime.fromisoformat(value)


def load_accounts(con: sqlite3.Connection) -> list[dict[str, Any]]:
    cur = con.cursor()
    cur.execute(
        "SELECT id, name, initial_capital, cash, is_active, allocation_mode, "
        "strategy, created_at FROM paper_accounts ORDER BY id"
    )
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


# ── Qué cuenta mira un runner — Tarea 99 (ACCT1-DEFAULTS) ────────────────────
#
# Siete runners tenían ``--account`` con ``default=1``, y la cuenta 1 está
# **pausada** desde el 2026-07-01. La forma peligrosa es que **no fallan**: la
# cuenta 1 tiene **91 fills reales** congelados en esa fecha, así que producían un
# replay completo y plausible de una cuenta muerta, sin un error ni un aviso.
#
# Es el defecto que cerró la **tarea 70** para los jobs de fondo, un directorio
# más allá: la 70 arregló el harvest y el dashboard con
# ``paper_trading.account.live_account_id()``, y estos siete quedaron afuera
# porque su población se definió por *dónde* se encontró el defecto («los jobs de
# fondo») y no por la propiedad que lo hace un defecto («elige cuenta con un
# literal»).
#
# **Por qué no se reusa ``live_account_id()``:** ése resuelve contra la sesión
# SQLAlchemy de la app, y estos runners abren ``sqlite3`` contra el ``--db`` que
# les pasan —que puede ser un backup o una copia—. Resolver contra otra base que
# la que se está midiendo sería un defecto peor que el que se arregla. Mismas tres
# decisiones de diseño que la 70, sobre la conexión que el runner ya tiene.


class NoLiveAccount(RuntimeError):
    """No hay ninguna cuenta con ``is_active=1`` en esta base (tarea 99)."""


def resolve_account_id(con: sqlite3.Connection, pedido: int | None = None) -> int:
    """El id de cuenta sobre el que corre un runner: el pedido, o la **viva**.

    * ``pedido`` explícito se **respeta**, incluso si apunta a una cuenta pausada
      — mandó el operador. Pero **grita**: el silencio es lo que dejó correr el
      defecto de la 70 durante dos meses.
    * Sin ``pedido``, se resuelve contra ``is_active``: una sola activa ⇒ ésa;
      varias ⇒ la de menor id, con aviso; ninguna ⇒ ``NoLiveAccount``.
    * **Levanta en vez de adivinar.** Un runner que no sabe sobre qué cuenta mide
      no debe elegir una — devolver un default acá sería reintroducir el defecto
      con otro número.
    """
    cuentas = {int(a["id"]): a for a in load_accounts(con)}

    if pedido is not None:
        acct = cuentas.get(int(pedido))
        if acct is None:
            raise NoLiveAccount(f"--account {pedido} no existe en esta base (hay: {sorted(cuentas)})")
        if not acct["is_active"]:
            print(
                f"AVISO: --account {pedido} apunta a una cuenta PAUSADA "
                f"({acct['name']}, is_active=0). Se respeta porque lo pediste a mano, "
                f"pero vas a medir una cuenta que no opera (tarea 99).",
                file=sys.stderr,
            )
        return int(pedido)

    activas = sorted(int(a["id"]) for a in cuentas.values() if a["is_active"])
    if not activas:
        raise NoLiveAccount(
            "no hay ninguna cuenta con is_active=1 en esta base: pasá --account "
            "explícito si querés medir una pausada (tarea 99)"
        )
    if len(activas) > 1:
        print(
            f"AVISO: hay {len(activas)} cuentas activas ({activas}); se corre sobre la de "
            f"menor id ({activas[0]}). Pasá --account si querés otra (tarea 99).",
            file=sys.stderr,
        )
    return activas[0]


def load_fills(con: sqlite3.Connection, account_id: int) -> list[Fill]:
    cur = con.cursor()
    cur.execute(
        "SELECT id, ticker, side, fill_shares, fill_price, "
        "COALESCE(commission_paid,0), COALESCE(slippage_cost,0), filled_at "
        "FROM paper_orders "
        "WHERE account_id=? AND status='filled' AND fill_shares IS NOT NULL "
        "AND fill_price IS NOT NULL AND filled_at IS NOT NULL "
        "ORDER BY filled_at",
        (account_id,),
    )
    return [
        Fill(
            order_id=row[0],
            ticker=row[1],
            side=row[2],
            shares=float(row[3]),
            price=float(row[4]),
            commission=float(row[5]),
            slippage=float(row[6]),
            filled_at=_parse_dt_req(row[7]),
        )
        for row in cur.fetchall()
    ]


def load_snapshots(con: sqlite3.Connection, account_id: int) -> list[AccountSnapshot]:
    cur = con.cursor()
    # Tarea 376: sin los snapshots con posiciones a costo (no son valor de mercado).
    cols = {r[1] for r in con.execute("PRAGMA table_info(paper_equity_snapshots)")}
    filtro = " AND COALESCE(positions_at_cost, 0) = 0" if "positions_at_cost" in cols else ""
    cur.execute(
        "SELECT snapshot_at, total_equity, cash, positions_value "
        f"FROM paper_equity_snapshots WHERE account_id=?{filtro} ORDER BY snapshot_at",
        (account_id,),
    )
    return [
        AccountSnapshot(
            snapshot_at=_parse_dt_req(row[0]),
            total_equity=float(row[1]),
            cash=float(row[2]),
            positions_value=float(row[3]),
        )
        for row in cur.fetchall()
    ]


def load_open_positions(con: sqlite3.Connection, account_id: int) -> list[dict[str, Any]]:
    cur = con.cursor()
    cur.execute(
        "SELECT ticker, shares, avg_cost, opened_at, entry_reason "
        "FROM paper_positions WHERE account_id=? AND shares>0 ORDER BY ticker",
        (account_id,),
    )
    return [
        {
            "ticker": row[0],
            "shares": float(row[1]),
            "avg_cost": float(row[2]),
            "cost_basis": float(row[1]) * float(row[2]),
            "opened_at": row[3],
            "entry_reason": row[4],
        }
        for row in cur.fetchall()
    ]


# ── Pure metric functions (no I/O — easy to unit test) ───────────────────────


def daily_endpoints(snapshots: list[AccountSnapshot]) -> list[tuple[datetime, float]]:
    """Return (date, last_total_equity) per calendar day, chronologically.

    A scan can fire many times per day; we keep the last one as the day's
    closing equity. Returns an empty list if ``snapshots`` is empty.
    """
    by_day: dict[str, tuple[datetime, float]] = {}
    for s in snapshots:
        key = s.snapshot_at.strftime("%Y-%m-%d")
        existing = by_day.get(key)
        if existing is None or s.snapshot_at > existing[0]:
            by_day[key] = (s.snapshot_at, s.total_equity)
    return [by_day[k] for k in sorted(by_day)]


def daily_returns(endpoints: list[tuple[datetime, float]]) -> list[float]:
    """Simple daily returns from consecutive equity endpoints."""
    rets: list[float] = []
    for i in range(1, len(endpoints)):
        prev = endpoints[i - 1][1]
        curr = endpoints[i][1]
        if prev <= 0:
            continue
        rets.append(curr / prev - 1.0)
    return rets


def sharpe_annual(returns: list[float]) -> float | None:
    """Annualised Sharpe with Rf=0, daily returns × √252.

    Returns None if fewer than 2 returns or zero stdev.
    """
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    stdev = math.sqrt(var)
    if stdev == 0:
        return None
    return (mean / stdev) * math.sqrt(TRADING_DAYS_PER_YEAR)


def max_drawdown(endpoints: list[tuple[datetime, float]]) -> tuple[float, str | None]:
    """Max peak-to-trough drawdown over the equity curve.

    Returns ``(max_dd_pct, trough_date_iso)``. ``max_dd_pct`` is a positive
    number representing the worst peak-to-trough percentage loss.
    """
    if not endpoints:
        return 0.0, None
    peak = endpoints[0][1]
    max_dd = 0.0
    trough_date: datetime | None = None
    for date, eq in endpoints:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak
            if dd > max_dd:
                max_dd = dd
                trough_date = date
    return max_dd, (trough_date.strftime("%Y-%m-%d") if trough_date else None)


def cagr(endpoints: list[tuple[datetime, float]]) -> float | None:
    """Compound annual growth rate from first to last endpoint.

    Returns None if fewer than 2 endpoints, calendar_days <= 0, or
    starting equity <= 0.
    """
    if len(endpoints) < 2:
        return None
    start_date, start_eq = endpoints[0]
    end_date, end_eq = endpoints[-1]
    days = (end_date.date() - start_date.date()).days
    if days <= 0 or start_eq <= 0 or end_eq <= 0:
        return None
    return (end_eq / start_eq) ** (CALENDAR_DAYS_PER_YEAR / days) - 1.0


def period_return(endpoints: list[tuple[datetime, float]]) -> float | None:
    if len(endpoints) < 2 or endpoints[0][1] <= 0:
        return None
    return endpoints[-1][1] / endpoints[0][1] - 1.0


def fifo_match(fills: list[Fill]) -> tuple[list[Trade], dict[str, deque]]:
    """Walk ``fills`` chronologically per ticker, FIFO-matching SELLs to BUYs.

    Returns ``(closed_trades, open_lots_by_ticker)``. Each SELL emits one
    Trade record. Lots left over at the end represent open positions and are
    returned in the second dict.

    Notes
    -----
    * Lot cost = ``shares * price + commission + slippage`` (BUY perspective).
    * SELL proceeds = ``shares * price - commission - slippage``.
    * If a SELL exceeds available BUY shares (data inconsistency), we close
      what we can and log nothing here — the caller is responsible for
      noting the discrepancy if it cares.
    * Partial closes carry over the remaining lot at its original
      per-share cost.
    """
    lots_by_ticker: dict[str, deque[dict[str, Any]]] = {}
    trades: list[Trade] = []

    for f in sorted(fills, key=lambda x: x.filled_at):
        lots = lots_by_ticker.setdefault(f.ticker, deque())

        if f.side == "BUY":
            lots.append(
                {
                    "shares": f.shares,
                    "cost_per_share": (f.notional + f.commission + f.slippage) / f.shares,
                    "opened_at": f.filled_at,
                }
            )
            continue

        # SELL — peel oldest lots until we cover ``f.shares`` (or run out).
        remaining = f.shares
        consumed_cost = 0.0
        earliest_open: datetime | None = None
        weighted_open_days = 0.0
        weighted_shares_for_holding = 0.0
        proceeds_total = f.notional - f.commission - f.slippage

        while remaining > 1e-9 and lots:
            lot = lots[0]
            take = min(lot["shares"], remaining)
            consumed_cost += take * lot["cost_per_share"]
            holding = (f.filled_at - lot["opened_at"]).total_seconds() / 86400.0
            weighted_open_days += holding * take
            weighted_shares_for_holding += take
            if earliest_open is None or lot["opened_at"] < earliest_open:
                earliest_open = lot["opened_at"]
            lot["shares"] -= take
            remaining -= take
            if lot["shares"] <= 1e-9:
                lots.popleft()

        # If SELL exceeded inventory, attribute the un-covered portion's
        # proceeds back to the closed shares (treat it like an empty cost).
        # This keeps PnL conservative without breaking the row.
        closed_shares = f.shares - remaining
        if closed_shares <= 0 or earliest_open is None:
            continue

        # Pro-rata proceeds for what we actually closed (in case of overshoot).
        closed_proceeds = proceeds_total * (closed_shares / f.shares)
        avg_holding = (
            weighted_open_days / weighted_shares_for_holding if weighted_shares_for_holding > 0 else 0.0
        )
        trades.append(
            Trade(
                ticker=f.ticker,
                open_date=earliest_open,
                close_date=f.filled_at,
                shares=closed_shares,
                cost_basis=consumed_cost,
                proceeds=closed_proceeds,
                holding_days=avg_holding,
            )
        )

    return trades, lots_by_ticker


def trade_stats(trades: Iterable[Trade]) -> dict[str, Any]:
    trades = list(trades)
    n = len(trades)
    if n == 0:
        return {
            "n_round_trips": 0,
            "win_rate": None,
            "profit_factor": None,
            "expectancy_dollars": None,
            "expectancy_pct": None,
            "avg_holding_days": None,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
        }
    wins = [t for t in trades if t.is_win]
    losses = [t for t in trades if not t.is_win]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = sum(t.pnl for t in losses)  # negative
    profit_factor: float | None
    if gross_loss < 0:
        profit_factor = gross_profit / abs(gross_loss)
    elif gross_profit > 0:
        profit_factor = math.inf
    else:
        profit_factor = None
    return {
        "n_round_trips": n,
        "win_rate": len(wins) / n,
        "profit_factor": profit_factor,
        "expectancy_dollars": sum(t.pnl for t in trades) / n,
        "expectancy_pct": sum(t.pnl_pct for t in trades) / n,
        "avg_holding_days": sum(t.holding_days for t in trades) / n,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
    }


def equity_metrics(snapshots: list[AccountSnapshot]) -> dict[str, Any]:
    endpoints = daily_endpoints(snapshots)
    rets = daily_returns(endpoints)
    sharpe = sharpe_annual(rets)
    dd_pct, dd_date = max_drawdown(endpoints)
    return {
        "n_trading_days": len(endpoints),
        "n_daily_returns": len(rets),
        "calendar_days": (
            (endpoints[-1][0].date() - endpoints[0][0].date()).days if len(endpoints) >= 2 else 0
        ),
        "first_snapshot_at": endpoints[0][0].isoformat() if endpoints else None,
        "last_snapshot_at": endpoints[-1][0].isoformat() if endpoints else None,
        "start_equity": endpoints[0][1] if endpoints else None,
        "end_equity": endpoints[-1][1] if endpoints else None,
        "period_return": period_return(endpoints),
        "cagr": cagr(endpoints),
        "sharpe_annual": sharpe,
        "max_drawdown": dd_pct,
        "max_dd_date": dd_date,
    }


def monthly_breakdown(
    snapshots: list[AccountSnapshot],
    trades: list[Trade],
) -> list[dict[str, Any]]:
    """Per-month metrics aligned by calendar month (YYYY-MM).

    Cada fila declara además **su ventana real** (``start_day``/``end_day``, ISO), que
    es el primer y el último día del mes **con snapshot** — no el primero y el último
    del calendario (tarea 224). Los dos casi nunca coinciden: el primer mes de una
    cuenta arranca el día que se creó, el último llega hasta hoy, y en el medio
    cualquier tramo sin scans deja huecos (la cuenta 2 no tiene ninguno entre el
    2026-07-24 y el 2026-08-09). Sin la ventana explícita, quien consuma estas filas
    no tiene con qué alinear nada contra ellas — que es exactamente lo que le pasó al
    ``vs_spy`` del dashboard, comparando la cuenta parcial contra el mes entero de SPY.

    **El retorno se mide desde el CIERRE DEL MES ANTERIOR (tarea 230), y eso cambió.**
    Antes cada mes iba de su primer endpoint al último, así que el tramo entre el último
    día de un mes y el primero del siguiente **no entraba en ninguno**. Con scans diarios
    eso es un fin de semana; con un hueco real —la cuenta 2 estuvo 16 días sin scans— es
    un tramo grande que desaparece. Y como desaparecía de la cuenta **y** de SPY pero en
    proporciones distintas, no se cancelaba: la serie mensual daba **+4,29pp** de alpha
    acumulado donde la tarjeta VS SPY daba **−0,78pp**, 5,07pp de desacuerdo entre dos
    números del mismo panel.

    Ahora el mes arranca en ``ancla_day`` —el último endpoint del mes anterior, ``None``
    en el primero— y con eso **los meses encadenan exactamente al total**. El ancla entra
    como *semilla* en la serie de endpoints, no como un día más, así que ``period_return``,
    ``sharpe_annual`` y ``max_drawdown`` cubren todos **el mismo período**; mover sólo el
    retorno habría dejado la fila con dos ventanas distintas adentro. ``n_trading_days``
    sigue contando los días del mes, sin la semilla, porque es cobertura y no ventana.
    """
    endpoints = daily_endpoints(snapshots)
    by_month_eps: dict[str, list[tuple[datetime, float]]] = {}
    for d, eq in endpoints:
        by_month_eps.setdefault(d.strftime("%Y-%m"), []).append((d, eq))

    by_month_trades: dict[str, list[Trade]] = {}
    for t in trades:
        by_month_trades.setdefault(t.close_date.strftime("%Y-%m"), []).append(t)

    months = sorted(set(by_month_eps) | set(by_month_trades))
    out: list[dict[str, Any]] = []
    ancla: tuple[datetime, float] | None = None  # último endpoint del mes anterior
    for m in months:
        eps = by_month_eps.get(m, [])
        ts = by_month_trades.get(m, [])
        # tarea 230: el mes se mide DESDE el cierre del mes anterior, que es la única
        # convención con la que los meses encadenan al total. El ancla entra como
        # semilla en la serie de endpoints —no como un día más— así que el retorno, el
        # Sharpe y el drawdown cubren TODOS el mismo período. Sin la semilla, mover sólo
        # `period_return` dejaría la fila con dos ventanas distintas adentro.
        con_ancla = [ancla, *eps] if (ancla and eps) else eps
        rets = daily_returns(con_ancla)
        dd_pct, dd_date = max_drawdown(con_ancla)
        ts_stats = trade_stats(ts)
        out.append(
            {
                "month": m,
                # Los días del MES, sin contar la semilla: es cobertura, no ventana.
                "n_trading_days": len(eps),
                # Ventana REAL del mes (tarea 224). `None` en un mes que sólo tiene
                # trades cerrados y ningún snapshot: no hay ventana que declarar.
                "start_day": eps[0][0].strftime("%Y-%m-%d") if eps else None,
                "end_day": eps[-1][0].strftime("%Y-%m-%d") if eps else None,
                # Desde dónde se mide el retorno (tarea 230). `None` en el primer mes,
                # que no tiene mes anterior: ahí el ancla es el capital.
                "ancla_day": ancla[0].strftime("%Y-%m-%d") if (ancla and eps) else None,
                "period_return": period_return(con_ancla),
                "sharpe_annual": sharpe_annual(rets),
                "max_drawdown": dd_pct if eps else None,
                "max_dd_date": dd_date,
                "n_round_trips": ts_stats["n_round_trips"],
                "win_rate": ts_stats["win_rate"],
                "profit_factor": ts_stats["profit_factor"],
                "expectancy_dollars": ts_stats["expectancy_dollars"],
            }
        )
        if eps:
            ancla = eps[-1]
    return out
