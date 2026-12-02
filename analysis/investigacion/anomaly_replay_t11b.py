"""Lo que ``scripts/run_anomaly_replay_t11b.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_anomaly_replay_t11b import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations

import math
import random
import statistics

import numpy as np

from analysis.exit_replay import Bar
from analysis.portfolio_sim import PortfolioResult
from analysis.risk_sizing import cagr, sharpe_annual
from analysis.walkforward_power import STRESS_REGIMES
from scripts.precompute_pit_signals import _load_existing, _out_path

# Brazos pre-registrados (§4): grilla del par umbral (k, m). Todo lo demás fijo.
CANDIDATE_ARMS: dict[str, tuple[float, float]] = {
    "A_k1.5_m1.5": (1.5, 1.5),
    "A_k1.5_m2.0": (1.5, 2.0),
    "A_k1.5_m3.0": (1.5, 3.0),
    "A_k2.0_m1.5": (2.0, 1.5),
    "A_k2.0_m2.0": (2.0, 2.0),
    "A_k2.0_m3.0": (2.0, 3.0),
    "A_k2.5_m1.5": (2.5, 1.5),
    "A_k2.5_m2.0": (2.5, 2.0),
    "A_k2.5_m3.0": (2.5, 3.0),
}


# Kill-criteria (§6) — congelados.
KILL_MIN_DCAGR = 0.02  # +2pp de CAGR vs la mediana del baseline random


KILL_RANDOM_PCTILE = 95  # CAGR y Sharpe > percentil 95 del baseline


KILL_DD_MULT = 1.5  # maxDD <= 1.5× la mediana del maxDD random


KILL_MIN_DSR = 0.5


KILL_MAX_PBO = 0.5


def load_bars_signals_volume(tickers: list[str], period: str, warmup: int):
    """{ticker: [Bar]} + {ticker: {iso10: signal}} + {ticker: [volumen]} alineado.

    El volumen se construye en el **mismo** loop que las barras (mismo filtrado)
    para que ``bars[i]`` y ``vol[i]`` correspondan exactamente."""
    from data import parquet_cache

    bars_by: dict[str, list[Bar]] = {}
    sigs_by: dict[str, dict] = {}
    vol_by: dict[str, list[float]] = {}
    missing: list[str] = []
    incomplete: list[str] = []
    for t in tickers:
        blob = _load_existing(_out_path(t, period, warmup))
        if not blob:
            missing.append(t)
            continue
        if not blob.get("complete"):
            incomplete.append(t)
            continue
        df = parquet_cache.read(t, period, "1d", None)
        if df is None or df.empty:
            missing.append(t)
            continue
        df = df.sort_index()
        bars: list[Bar] = []
        vols: list[float] = []
        for ts, row in df.iterrows():
            try:
                o, h, lo, c = (float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"]))
                v = float(row["Volume"])
            except (KeyError, TypeError, ValueError):
                continue
            if not all(math.isfinite(x) for x in (o, h, lo, c)) or c <= 0:
                continue
            if not math.isfinite(v) or v < 0:
                v = 0.0
            bars.append((ts.strftime("%Y-%m-%d"), o, h, lo, c))
            vols.append(v)
        if not bars:
            missing.append(t)
            continue
        bars_by[t] = bars
        vol_by[t] = vols
        sigs_by[t] = {d: sv[0] for d, sv in (blob.get("signals") or {}).items() if sv[0]}
    return bars_by, sigs_by, vol_by, missing, incomplete


def operable_entries(bars_by: dict[str, list[Bar]], warmup: int) -> list[tuple[str, int]]:
    """Todas las entradas operables ``(ticker, idx)`` (mismo dominio que la
    anomalía: ``idx ∈ [warmup+1, n-2]`` — hay barra de fill y una posterior)."""
    out: list[tuple[str, int]] = []
    for t, bars in bars_by.items():
        n = len(bars)
        for idx in range(warmup + 1, n - 1):
            out.append((t, idx))
    return out


def _month(bars_by, ti: tuple[str, int]) -> str:
    return bars_by[ti[0]][ti[1]][0][:7]  # "YYYY-MM"


def summarise(res: PortfolioResult) -> dict:
    sh = sharpe_annual(res.equity_curve)
    return {
        "cagr": cagr(res.equity_curve),
        "sharpe": sh,
        "max_dd": res.max_dd,
        "n_taken": res.n_taken,
        "n_offered": res.n_offered,
        "exposure": res.exposure_share,
        "total_return_pts": res.total_return_pts,
        "accounting_ok": _accounting_ok(res),
    }


def _accounting_ok(res: PortfolioResult) -> bool:
    if not res.equity_curve or res.final_equity <= 0:
        return True
    dev = abs(res.equity_curve[-1][1] - res.final_equity) / res.final_equity
    return dev <= 1e-6


def regime_trade_breakdown(res: PortfolioResult) -> dict:
    """Retorno medio por trade (pts) y n por régimen — robustez de signo (§6.5)."""
    out: dict[str, dict] = {}
    names = ["bull_normal"] + [r.name for r in STRESS_REGIMES]
    for name in names:
        tr = [t for t in res.trades if t.regime == name]
        out[name] = {
            "n": len(tr),
            "mean_ret_pts": 100.0 * statistics.fmean([t.ret for t in tr]) if tr else 0.0,
        }
    return out


def random_baseline(
    run,
    bars_by,
    count_by_month: dict[str, int],
    operable_by_month: dict[str, list[tuple[str, int]]],
    *,
    k_random: int,
    seed0: int,
    regime_pts: dict[str, list[float]] | None = None,
) -> dict[str, list[float]]:
    """K carteras aleatorias que respetan la distribución mensual del brazo
    primario. Devuelve las distribuciones de CAGR / Sharpe / maxDD.

    ``regime_pts`` (enabler de la **Tarea 45**, §9.1 de su pre-registro): si se
    pasa un dict, se le acumulan los **retornos por trade en pts, por régimen**,
    de las K carteras. Es el **control** contra el que la 45 mide su criterio de
    régimen (C5′): comparar el nivel de una ventana de stress contra **cero** mide
    el mercado, no la señal; contra el azar time-matched, mide la señal.
    Default ``None`` ⇒ cero cambio para T11b y T38.
    """
    dist: dict[str, list[float]] = {"cagr": [], "sharpe": [], "max_dd": []}
    for s in range(k_random):
        rng = random.Random(seed0 + s)
        entries: list[tuple[str, int]] = []
        for month, cnt in count_by_month.items():
            pool = operable_by_month.get(month) or []
            if not pool or cnt <= 0:
                continue
            if len(pool) >= cnt:
                entries.extend(rng.sample(pool, cnt))
            else:
                entries.extend(rng.choices(pool, k=cnt))
        entries.sort(key=lambda ti: (bars_by[ti[0]][ti[1]][0], ti[0]))
        res = run(entries)
        dist["cagr"].append(cagr(res.equity_curve))
        sh = sharpe_annual(res.equity_curve)
        dist["sharpe"].append(sh if sh is not None else 0.0)
        dist["max_dd"].append(res.max_dd)
        if regime_pts is not None:
            for t in res.trades:
                regime_pts.setdefault(t.regime, []).append(100.0 * t.ret)
    return dist


def _pct(xs: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(xs, dtype=float), q)) if xs else float("nan")


def _median(xs: list[float]) -> float:
    return float(np.median(np.asarray(xs, dtype=float))) if xs else float("nan")


def aligned_returns(results: dict[str, PortfolioResult], arms: list[str]) -> dict[str, list[float]]:
    eq_by: dict[str, dict[str, float]] = {}
    cal: set[str] = set()
    for name in arms:
        d = {dt: v for dt, v in results[name].equity_curve}
        eq_by[name] = d
        cal |= set(d)
    dates = sorted(cal)
    out: dict[str, list[float]] = {}
    for name in arms:
        d = eq_by[name]
        last = results[name].initial_capital
        filled: list[float] = []
        for dt in dates:
            if dt in d:
                last = d[dt]
            filled.append(last)
        out[name] = [filled[i] / filled[i - 1] - 1.0 for i in range(1, len(filled)) if filled[i - 1] > 0]
    return out
