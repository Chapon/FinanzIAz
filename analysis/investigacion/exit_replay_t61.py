"""Lo que ``scripts/run_exit_replay_t61.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_exit_replay_t61 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import sqlite3

from analysis.exit_replay import AtrParams, Bar, SellEvent
from analysis.metricas_de_cuenta import fifo_match, load_fills

# El frame con cobertura: 506 de los 752 parquets `1d` en disco son `10y`, y los
# SELL de la cuenta viva caen todos adentro. Se declara acá y se puede mover con
# `--period` — lo que NO se hace es elegirlo por frescura (ver `make_bar_loader`).
DEFAULT_PERIOD = "10y"


def _atr_params_from_settings() -> AtrParams:
    from analysis.harness_config import NO_STOP_MULT

    try:
        from config.settings_manager import settings

        # Tarea 92: este era el ÚNICO runner que armaba sus `AtrParams` leyendo la
        # config viva… y leía tres claves ignorando **las dos que cambiaron** el
        # 2026-08-27 (`atr_hard_stop_enabled` y `atr_trail_mult`). O sea que el
        # camino "leo lo que corre en vivo" mentía en silencio, que es peor que no
        # leerlo: el que lo usa cree que está mirando la política real.
        #
        # El harness no tiene flag para apagar el stop duro — lo expresa con un
        # múltiplo que nunca dispara (`paper_trading/gates.py:113-117` documenta
        # que las dos formas son equivalentes dígito por dígito).
        hard_stop = bool(settings.get("atr_hard_stop_enabled", True))
        stop_mult = max(0.0, float(settings.get("atr_stop_mult", 2.0))) if hard_stop else NO_STOP_MULT
        trail_raw = float(settings.get("atr_trail_mult", 0.0))
        return AtrParams(
            period=max(2, int(settings.get("atr_period", 14))),
            stop_mult=stop_mult,
            tp_mult=max(0.0, float(settings.get("atr_tp_mult", 4.0))),
            trail_enabled=bool(settings.get("atr_trail_enabled", True)),
            # 0.0 es el default del engine y significa "usá `stop_mult`", que es
            # exactamente lo que `AtrParams` expresa con `None`.
            trail_mult=trail_raw if trail_raw > 0 else None,
        )
    except ImportError as e:
        # NO devuelve `AtrParams()` en silencio (tarea 102). Ese default trae el
        # stop duro encendido a 2.0×ATR, que es **el desvío que la 92 midió en 7,16
        # pp de CAGR** — o sea que el camino de escape devolvía justamente la
        # política que este runner existe para no suponer. Un `except` que tapa eso
        # convierte "no pude leer la config viva" en un número creíble.
        raise RuntimeError(
            "No se pudo leer la config viva (`config.settings_manager`): "
            f"{e}. Correr con --atr-from-defaults si se quieren los defaults del "
            "engine A PROPÓSITO — traen el stop duro a 2.0×ATR, el desvío que la "
            "tarea 92 midió en 7,16 pp de CAGR."
        ) from e


class SinPrecios(RuntimeError):
    """Había ventas para simular y ninguna tuvo barras: no hay resultado (tarea 526)."""


def exigir_precios(a_simular: int, sin_datos: int, period: str) -> None:
    """Frena si **todas** las ventas a simular quedaron sin barras. Con datos parciales sigue, y
    quien informa dice cuántas fueron."""
    if a_simular > 0 and sin_datos >= a_simular:
        raise SinPrecios(
            f"SIN DATOS: las {a_simular} ventas a simular quedaron sin barras (period {period}). No es "
            "que la variante no cambie nada: no se midió ninguna. Probá otro --period."
        )


def make_bar_loader(period: str = DEFAULT_PERIOD):
    """``bar_loader(ticker) -> list[Bar]`` desde el cache **Parquet** (tarea 102).

    **Leía de ``historical_data_cache``, que tiene CERO filas.** Esa tabla es el
    backend viejo: la ARQ1 movió el cache histórico a Parquet y nadie volvió a
    tocar este runner. Todo lookup devolvía ``None``, y como un evento sin barras
    *pasa sin modificar*, las cuatro variantes salían con ``mod=0`` y ``Δ=0`` —
    que se lee como **«la variante no cambia nada»** y era **«no había datos»**.
    El resultado publicado (`docs/exit_replay_t61_2026-06-10.md`, mod 27/14/…) no
    está mal: se midió contra un backup cuando la tabla todavía tenía filas.

    El ``period`` es **explícito y declarado** en vez de "el frame más fresco":
    ``latest_1d`` elegiría por frescura y podría devolver un ``1y`` que no cubre
    los SELL viejos, y cruzar períodos es el peligro de escala de la 63/64. El
    default es ``10y`` porque es el que tiene cobertura (506 frames en disco).
    """
    if not isinstance(period, str):
        # Tarea 526: tres scripts le pasaban la conexión, como antes de la 102, y todo ticker daba None.
        raise TypeError(f"period tiene que ser texto ('10y'), no {type(period).__name__}")

    from data import parquet_cache

    cache: dict[str, list[Bar] | None] = {}

    def load(ticker: str) -> list[Bar] | None:
        if ticker in cache:
            return cache[ticker]
        df = parquet_cache.read(ticker, period, "1d", ttl_hours=None)
        bars: list[Bar] | None = None
        if df is not None and not df.empty and {"Open", "High", "Low", "Close"} <= set(df.columns):
            tmp: list[Bar] = []
            for ts, row in df.sort_index().iterrows():
                o, h, lo, c = row["Open"], row["High"], row["Low"], row["Close"]
                if any(x is None for x in (o, h, lo, c)) or float(c) <= 0:
                    continue
                tmp.append((str(ts)[:10], float(o), float(h), float(lo), float(c)))
            bars = tmp or None
        cache[ticker] = bars
        return bars

    return load


def build_sell_events(con: sqlite3.Connection, account_id: int) -> list[SellEvent]:
    """SELL fills reales + contexto FIFO (avg_cost, entry) + reason/score."""
    fills = load_fills(con, account_id)
    trades, _ = fifo_match(fills)
    sell_fills = [f for f in sorted(fills, key=lambda x: x.filled_at) if f.side == "SELL"]
    if len(trades) != len(sell_fills):
        raise RuntimeError(f"FIFO mismatch: {len(trades)} trades vs {len(sell_fills)} SELL fills")

    # reason/score por order_id
    # La clave es el order_id, que es INT. (La anotacion automatica del batch
    # anterior habia puesto `str` por defecto.)
    meta: dict[int, tuple] = {
        int(r[0]): (r[1], r[2])
        for r in con.execute(
            "SELECT id, reason, signal_score FROM paper_orders "
            "WHERE account_id = ? AND side = 'SELL' AND status = 'filled'",
            (account_id,),
        )
    }

    events: list[SellEvent] = []
    # strict=True: el cuerpo ya levanta RuntimeError si el orden FIFO no calza,
    # asi que un largo distinto tambien tiene que gritar en vez de truncar.
    for f, t in zip(sell_fills, trades, strict=True):
        if t.ticker != f.ticker:
            raise RuntimeError(f"FIFO order mismatch: {t.ticker} != {f.ticker}")
        reason, score = meta.get(f.order_id, ("", None))
        avg_cost = t.cost_basis / t.shares if t.shares > 0 else 0.0
        events.append(
            SellEvent(
                order_id=f.order_id,
                ticker=f.ticker,
                sell_date=f.filled_at.strftime("%Y-%m-%d"),
                sell_price=f.price,
                reason=reason or "",
                signal_score=float(score) if score is not None else None,
                shares=t.shares,
                avg_cost=avg_cost,
                entry_date=t.open_date.strftime("%Y-%m-%d"),
                # seed del HWM: aproximamos el fill del BUY con el costo por share
                # (incluye fees: diferencia ~bps, irrelevante para el trail)
                entry_price=avg_cost,
                sell_commission=f.commission,
                sell_slippage=f.slippage,
            )
        )
    return events
