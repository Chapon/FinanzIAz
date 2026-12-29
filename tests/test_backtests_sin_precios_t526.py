"""Tarea 526 — un backtest que no encontró ningún precio no publica un resultado.

Tres scripts le pasaban la conexión a ``make_bar_loader``, que desde la 102 recibe el período. Todo
ticker daba ``None``, y el del veto informaba 41 vetos con un efecto de 0,00 y «NO pasa».
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

import scripts.run_atr_stop_recalib as atr
import scripts.run_catalyst_exit_veto_backtest as veto
import scripts.run_risk_exit_autofill_replay as autofill
from analysis.exit_replay import SellEvent
from analysis.investigacion.exit_replay_t61 import SinPrecios, exigir_precios, make_bar_loader

# 25 ruedas planas y después otras 25: alcanza para el ATR y para seguir después de la venta.
_BARRAS = [(f"2026-{m:02d}-{d:02d}", 10.0, 10.5, 9.5, 10.0) for m in (3, 4) for d in range(1, 26)]
_VENTA = "2026-04-01"


def _venta(ticker: str, reason: str) -> SellEvent:
    return SellEvent(
        order_id=1,
        ticker=ticker,
        sell_date=_VENTA,
        sell_price=10.0,
        reason=reason,
        signal_score=0.4,
        shares=1.0,
        avg_cost=9.0,
        entry_date="2026-03-20",
        entry_price=9.0,
    )


class _Con:
    """La cuenta tiene 1.000 de capital y nada más: lo demás va parcheado."""

    def execute(self, sql, *a):
        filas = [(1000.0,)] if "initial_capital" in sql else []
        return SimpleNamespace(fetchone=lambda: filas[0] if filas else None, fetchall=lambda: filas)

    def close(self):
        pass


@pytest.fixture
def correr(monkeypatch, tmp_path, capsys):
    db = tmp_path / "x.db"
    db.touch()

    def _correr(mod, barras: dict):
        razon = "analyze SELL (0.40)" if mod is veto else "atr_stop"
        monkeypatch.setattr(mod.sqlite3, "connect", lambda *a, **k: _Con())
        monkeypatch.setattr(mod, "resolve_account_id", lambda con, a: 2)
        monkeypatch.setattr(
            mod, "build_sell_events", lambda con, a: [_venta(t, razon) for t in ("AAA", "BBB")]
        )
        monkeypatch.setattr(mod, "load_snapshots", lambda con, a: [])
        monkeypatch.setattr(mod, "make_bar_loader", lambda period: barras.get)
        args = ["--db", str(db)]
        if mod is veto:
            from datetime import datetime

            args += ["--reaccion-vieja", "--out", str(tmp_path / "informe.md")]
            monkeypatch.setattr(mod, "_load_json", lambda p: None)
            monkeypatch.setattr(
                mod,
                "build_earnings_calendar",
                lambda con: {t: [datetime(2026, 4, 2)] for t in ("AAA", "BBB")},
            )
            monkeypatch.setattr(mod, "exit_veto_block", lambda **k: "vetada")
        if mod is autofill:
            monkeypatch.setattr(mod, "_approval_delays", lambda con, a: {})
        rc = mod.main(args)
        salida = capsys.readouterr()
        return rc, salida.out, salida.err, tmp_path / "informe.md"

    return _correr


_TRES = pytest.mark.parametrize("mod", [atr, veto, autofill], ids=["atr", "veto", "autofill"])


@_TRES
def test_sin_un_solo_precio_no_hay_veredicto(correr, mod):
    rc, out, err, informe = correr(mod, {})
    assert rc == 2
    assert "SIN DATOS: las 2 ventas" in err
    assert out == "" and not informe.exists()


@_TRES
def test_con_datos_parciales_sigue_y_dice_cuantas_faltan(correr, mod):
    """CONTROL: que falte una no frena. Si frenara siempre, el de arriba pasaría igual."""
    rc, out, _, _ = correr(mod, {"AAA": _BARRAS})
    assert rc == 0
    esperado = {
        atr: "1 de ellos sin barra en 10y",
        veto: "Vetados sin datos (no se simularon): 1 de 2",
        autofill: "(1 sin datos en 10y)",
    }[mod]
    assert esperado in out


def test_el_cargador_rechaza_lo_que_no_es_un_periodo():
    con = sqlite3.connect(":memory:")
    try:
        with pytest.raises(TypeError, match="Connection"):
            make_bar_loader(con)
    finally:
        con.close()


def test_sin_ventas_a_simular_no_hay_nada_que_acusar():
    exigir_precios(0, 0, "10y")
    exigir_precios(3, 2, "10y")
    with pytest.raises(SinPrecios):
        exigir_precios(3, 3, "10y")
