"""Tarea 495 — Ningún test lee el cache de parquet de la máquina sin pedirlo.

El defecto: ``data/parquet/`` vive en el repo sin versionar. En la máquina de Chapa tiene los
frames de la app; en el CI no existe. ``test_home_AVISA_el_split_de_EMBJ_y_no_el_de_NVDA`` (la 492)
pasó los cuatro comandos en Windows y cayó en el CI de ``95a367f``: acá Home encontraba los cierres
de EMBJ y NVDA y pintaba el valor de mercado; allá cayó a la rama del invertido neto. El cuarto
comando mueve el home, y el cache no cuelga del home. Medido al abrir la tarea: 30 tests llegaban
al cache vivo.

**Cómo distinguen estos tests sin depender de la máquina:** «el cache de la máquina» es un
directorio temporal con frames, puesto en ``parquet_cache._DEFAULT_DIR``. Sin el aislamiento, un
test lo lee —en Windows y en el CI por igual—; con él, no. Nunca se escribe el cache real.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from data import parquet_cache as pc
from tests.conftest import VAR_CACHE_PARQUET

ROOT = Path(__file__).resolve().parent.parent
_APP = None


def _frame(px: float) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-02", "2026-12-09", freq="20B")
    close = pd.Series(np.full(len(idx), px), index=idx)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1e6})


@pytest.fixture
def cache_de_la_maquina(tmp_path, monkeypatch):
    """Un ``data/parquet`` de mentira con EMBJ y NVDA, puesto donde la app busca por default."""
    maquina = tmp_path / "data_parquet_de_la_maquina"
    pc.set_parquet_dir(maquina)
    try:
        pc.write("EMBJ", "1y", "1d", _frame(19.54))
        pc.write("NVDA", "1y", "1d", _frame(180.0))
    finally:
        pc.set_parquet_dir(None)
    monkeypatch.setattr(pc, "_DEFAULT_DIR", maquina)
    return maquina


def test_sin_marcador_el_cache_de_la_maquina_no_llega(cache_de_la_maquina, tmp_path, monkeypatch):
    assert pc.get_parquet_dir() != cache_de_la_maquina
    assert Path(os.environ[VAR_CACHE_PARQUET]).is_relative_to(tmp_path), "un directorio del test"
    assert pc.all_1d("EMBJ") == []
    # El control: sin el aislamiento, este mismo test sí lo lee.
    monkeypatch.delenv(VAR_CACHE_PARQUET)
    assert pc.get_parquet_dir() == cache_de_la_maquina
    assert len(pc.all_1d("EMBJ")) == 1


@pytest.mark.cache_vivo
def test_con_el_marcador_no_se_toca(tmp_path):
    """El escape de los que miden el cohorte real a propósito: el conftest no mueve nada."""
    assert str(tmp_path) not in (os.environ.get(VAR_CACHE_PARQUET) or "")


def test_set_parquet_dir_de_un_test_sigue_ganando(tmp_path):
    propio = tmp_path / "mio"
    pc.set_parquet_dir(propio)
    try:
        assert pc.get_parquet_dir() == propio
    finally:
        pc.set_parquet_dir(None)
    assert pc.get_parquet_dir() == Path(os.environ[VAR_CACHE_PARQUET])


def test_un_hijo_hereda_el_aislamiento():
    """Como la DB (108) y la red (211): el entorno es lo único que un subproceso hereda solo."""
    r = subprocess.run(
        [sys.executable, "-c", "from data import parquet_cache as pc; print(pc.get_parquet_dir())"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.strip()) == Path(os.environ[VAR_CACHE_PARQUET])


# ── El caso del rojo de 95a367f, reproducido sin salir de Windows ─────────────


def _home_con_embj_y_nvda(monkeypatch):
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from database.models import Portfolio, Position, PriceCache, Transaction, session_scope, utcnow_naive
    from ui.home_tab import HomeTab

    _APP = QApplication.instance() or QApplication([])
    with session_scope() as s:
        pf = Portfolio(name="Mis Acciones")
        s.add(pf)
        s.flush()
        for ticker, qty, px, cuando in (
            ("EMBJ", 17, 57.81, date(2025, 8, 4)),
            ("NVDA", 70, 68.122, date(2024, 2, 21)),
        ):
            pos = Position(portfolio_id=pf.id, ticker=ticker, quantity=qty, avg_buy_price=px)
            s.add(pos)
            s.flush()
            s.add(
                Transaction(
                    position_id=pos.id,
                    transaction_type="BUY",
                    quantity=qty,
                    price=px,
                    date=datetime.combine(cuando, datetime.min.time()),
                )
            )
        s.add(PriceCache(ticker="EMBJ", price=19.54, fetched_at=utcnow_naive()))
        s.add(PriceCache(ticker="NVDA", price=180.0, fetched_at=utcnow_naive()))
    monkeypatch.setattr(HomeTab, "_lanzar_splits", lambda self, tickers: None)
    return HomeTab()


def test_home_con_tickers_reales_va_por_la_rama_del_CI(cache_de_la_maquina, test_db, monkeypatch):
    """Lo que pasó en el CI, acá: sin cierres que leer, Home muestra el invertido neto."""
    home = _home_con_embj_y_nvda(monkeypatch)
    try:
        assert "capital invertido neto" in home.hero_title.text()
    finally:
        home.hero_chart.cleanup()
        home.deleteLater()


def test_el_control_sin_aislamiento_va_por_la_rama_de_windows(cache_de_la_maquina, test_db, monkeypatch):
    """El control: con el cache de la máquina a la vista, la otra rama. Era lo que veía el done."""
    monkeypatch.delenv(VAR_CACHE_PARQUET)
    home = _home_con_embj_y_nvda(monkeypatch)
    try:
        assert "valor de mercado" in home.hero_title.text()
    finally:
        home.hero_chart.cleanup()
        home.deleteLater()
