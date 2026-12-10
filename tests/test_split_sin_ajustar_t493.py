"""Tarea 493: un histórico que Yahoo sirve SIN ajustar por un split se ajusta antes de cachearlo.

El 2026-12-10 el ``1y`` de EMBJ, bajado de cero con ``auto_adjust=True``, saltaba de 78,73
(13/11) a 18,90 (17/11): Yahoo informa un split 4:1 del 2026-11-16 y no lo aplicaba. El 16/11
EMBJ no tuvo rueda. Antes de la tarea, ``_finalize_historical`` lo cacheaba tal cual.

La regla: ante un salto de un día de ×1,4 o más (y sólo entonces) se le piden los splits a
Yahoo, y un split ``r`` cuya fecha cruza una caída de ``1/r`` (±20 %) se aplica a las barras
anteriores: precios ÷ ``r``, volumen × ``r``.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from data import yahoo_finance as yf

SPLIT_EMBJ = ("2026-11-16", 4.0)


def _frame(cierres: dict[str, float], volumen: int = 1_000_000) -> pd.DataFrame:
    idx = pd.DatetimeIndex(sorted(cierres))
    c = np.array([cierres[d] for d in sorted(cierres)])
    return pd.DataFrame(
        {"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": [volumen] * len(c)},
        index=idx,
    )


def _embj() -> pd.DataFrame:
    """Los cierres reales que se citan en la tarea, y ruedas comunes alrededor; sin el 16/11."""
    antes = {str(d.date()): 80.0 + (i % 3) for i, d in enumerate(pd.bdate_range("2026-10-01", "2026-11-12"))}
    antes.update({"2026-11-10": 82.50, "2026-11-13": 78.73})
    despues = {
        str(d.date()): 19.0 + (i % 2) * 0.3 for i, d in enumerate(pd.bdate_range("2026-11-18", "2026-12-09"))
    }
    despues["2026-11-17"] = 18.90
    return _frame({**antes, **despues})


def _nvda_ajustado() -> pd.DataFrame:
    """NVDA alrededor de su 10:1 del 2024-06-10, como lo sirve Yahoo: ya ajustado, sin salto."""
    dias = pd.bdate_range("2024-05-01", "2024-07-15")
    return _frame({str(d.date()): 110.0 + 0.4 * i for i, d in enumerate(dias)})


@pytest.fixture
def aislado(monkeypatch):
    """Sin cache, sin red y sin los chequeos de la 112 y la 369, que miran la fecha de hoy."""
    escritos: dict = {}
    pedidos: list = []
    eventos: dict[str, list] = {}

    def falso_get_split_events(ticker, allow_network=True):
        pedidos.append((ticker, allow_network))
        return list(eventos.get(ticker, []))

    monkeypatch.setattr(yf, "_read_historical_cache", lambda *_a: None)
    monkeypatch.setattr(yf, "_write_historical_cache", lambda t, p, i, df: escritos.__setitem__((t, p), df))
    monkeypatch.setattr(yf, "last_bar_is_provisional", lambda *_a, **_k: False)
    monkeypatch.setattr(yf, "_serie_congelada", lambda *_a, **_k: False)
    monkeypatch.setattr(yf, "get_split_events", falso_get_split_events)
    return escritos, pedidos, eventos


def _cierre(df: pd.DataFrame, dia: str) -> float:
    return float(df.loc[pd.Timestamp(dia), "Close"])


# ── El caso de la tarea ──────────────────────────────────────────────────────


def test_EMBJ_tal_cual_se_ajusta_antes_de_cachearse(aislado, caplog):
    escritos, pedidos, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    with caplog.at_level(logging.WARNING, logger=yf.log.name):
        out = yf._finalize_historical("EMBJ", _embj(), "1y", "1d")

    cacheado = escritos[("EMBJ", "1y")]
    assert cacheado is out
    # El criterio declarado: el 13/11 en 19,68.
    assert round(_cierre(cacheado, "2026-11-13"), 2) == 19.68
    assert _cierre(cacheado, "2026-11-10") == pytest.approx(82.50 / 4)
    # Lo de después del split no se toca.
    assert _cierre(cacheado, "2026-11-17") == pytest.approx(18.90)
    pd.testing.assert_series_equal(
        cacheado.loc["2026-11-17":, "Close"], _embj().loc["2026-11-17":, "Close"], check_freq=False
    )
    # Las cuatro columnas de precio y el volumen, no sólo el cierre.
    d = pd.Timestamp("2026-11-13")
    assert cacheado.loc[d, "High"] == pytest.approx(78.73 * 1.01 / 4)
    assert cacheado.loc[d, "Low"] == pytest.approx(78.73 * 0.99 / 4)
    assert cacheado.loc[d, "Open"] == pytest.approx(78.73 / 4)
    assert cacheado.loc[d, "Volume"] == 4_000_000
    assert cacheado.loc[pd.Timestamp("2026-11-17"), "Volume"] == 1_000_000
    assert cacheado["Volume"].dtype == _embj()["Volume"].dtype
    # El salto pidió los splits, con red.
    assert pedidos == [("EMBJ", True)]
    avisos = [r.getMessage() for r in caplog.records if "tarea 493" in r.getMessage()]
    assert len(avisos) == 1
    assert "EMBJ" in avisos[0] and "4:1" in avisos[0] and "2026-11-16" in avisos[0]
    assert "78.73" in avisos[0] and "18.90" in avisos[0]


def test_el_aviso_sale_una_vez_por_ticker_y_fecha(aislado, caplog):
    _, _, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    with caplog.at_level(logging.WARNING, logger=yf.log.name):
        yf._finalize_historical("EMBJ", _embj(), "1y", "1d")
        segundo = yf._finalize_historical("EMBJ", _embj(), "2y", "1d")
    assert round(_cierre(segundo, "2026-11-13"), 2) == 19.68  # el segundo se ajusta igual
    assert sum("tarea 493" in r.getMessage() for r in caplog.records) == 1


def test_lo_ve_tambien_el_camino_publico(aislado, mock_yfinance):
    escritos, _, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    mock_yfinance.download.return_value = _embj()
    out = yf.get_historical_data("EMBJ", period="1y")
    assert round(_cierre(out, "2026-11-13"), 2) == 19.68
    assert round(_cierre(escritos[("EMBJ", "1y")], "2026-11-13"), 2) == 19.68


def test_lo_ve_tambien_el_lote(aislado, monkeypatch):
    _, _, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    monkeypatch.setattr(yf, "get_failing_set", lambda **_k: set())
    monkeypatch.setattr(yf, "_should_attempt_fetch", lambda: True)
    monkeypatch.setattr(yf, "_download_batch", lambda chunk, p, i: object())
    monkeypatch.setattr(yf, "_slice_ticker", lambda batch, t: _embj())
    out = yf.get_historical_data_batch(["EMBJ"], period="1y")
    assert round(_cierre(out["EMBJ"], "2026-11-13"), 2) == 19.68


def test_una_fila_vacia_el_dia_del_split_no_lo_tapa(aislado):
    """El ffill de la QA la rellenaría con 78,73 del lado de después: el ajuste va antes que la QA."""
    _, _, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    crudo = _embj()
    crudo.loc[pd.Timestamp("2026-11-16")] = [np.nan, np.nan, np.nan, np.nan, 0]
    crudo = crudo.sort_index()
    out = yf._finalize_historical("EMBJ", crudo, "1y", "1d")
    assert round(_cierre(out, "2026-11-13"), 2) == 19.68
    assert round(_cierre(out, "2026-11-16"), 2) == 19.68  # rellenada, ya en la escala de hoy


def test_si_el_chequeo_falla_el_frame_sigue_como_vino(aislado, monkeypatch, caplog):
    _, _, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]

    def rompe(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(yf, "ajustar_splits_sin_aplicar", rompe)
    with caplog.at_level(logging.ERROR, logger=yf.log.name):
        out = yf._finalize_historical("EMBJ", _embj(), "1y", "1d")
    assert out is not None and round(_cierre(out, "2026-11-13"), 2) == 78.73
    assert any("tarea 493" in r.getMessage() for r in caplog.records)


def test_si_yahoo_no_informa_splits_el_frame_queda_como_vino(monkeypatch, mock_yfinance):
    """Va ANTES del siguiente a propósito: memoiza ``[]`` para EMBJ, y sin la limpieza del
    conftest (``_split_events_cache``) el siguiente lo leería en vez de sus splits."""
    mock_yfinance.Ticker.return_value.splits = pd.Series(dtype=float)
    monkeypatch.setattr(yf, "_write_historical_cache", lambda *_a: None)
    monkeypatch.setattr(yf, "last_bar_is_provisional", lambda *_a, **_k: False)
    monkeypatch.setattr(yf, "_serie_congelada", lambda *_a, **_k: False)
    out = yf._finalize_historical("EMBJ", _embj(), "1y", "1d")
    assert round(_cierre(out, "2026-11-13"), 2) == 78.73
    assert yf.get_split_events("EMBJ", allow_network=False) == []  # quedó memoizado


def test_con_los_splits_como_los_devuelve_yfinance(monkeypatch, mock_yfinance):
    """La fecha de ``Ticker.splits`` viene a medianoche de Nueva York: tiene que seguir siendo el 16/11."""
    mock_yfinance.Ticker.return_value.splits = pd.Series(
        [4.0], index=pd.DatetimeIndex([pd.Timestamp("2026-11-16", tz="America/New_York")])
    )
    monkeypatch.setattr(yf, "_write_historical_cache", lambda *_a: None)
    monkeypatch.setattr(yf, "last_bar_is_provisional", lambda *_a, **_k: False)
    monkeypatch.setattr(yf, "_serie_congelada", lambda *_a, **_k: False)
    out = yf._finalize_historical("EMBJ", _embj(), "1y", "1d")
    assert round(_cierre(out, "2026-11-13"), 2) == 19.68


# ── Lo que NO se toca ────────────────────────────────────────────────────────


def test_NVDA_ya_ajustado_no_se_toca_ni_pide_red(aislado):
    _, pedidos, eventos = aislado
    eventos["NVDA"] = [("2021-07-20", 4.0), ("2024-06-10", 10.0)]
    nvda = _nvda_ajustado()
    out = yf._finalize_historical("NVDA", nvda.copy(), "1y", "1d")
    pd.testing.assert_frame_equal(out, nvda, check_freq=False)
    assert pedidos == []
    # Y aunque los splits ya estén a mano, el ajuste no lo toca: no hay salto que explicar.
    mismo, hechos = yf.ajustar_splits_sin_aplicar(nvda, eventos["NVDA"])
    assert mismo is nvda and hechos == []


def test_un_desplome_sin_split_no_se_toca(aislado):
    """MLTX el 2025-09-29: −90 % en un día, que parece un 10:1 y Yahoo no le da ningún split."""
    _, pedidos, _ = aislado
    mltx = _frame({"2025-09-25": 47.0, "2025-09-26": 46.5, "2025-09-29": 4.68, "2025-09-30": 4.9})
    out = yf._finalize_historical("MLTX", mltx.copy(), "1y", "1d")
    pd.testing.assert_frame_equal(out, mltx, check_freq=False)
    assert pedidos == [("MLTX", True)]  # el salto sí pidió los splits


def test_un_split_que_no_explica_el_salto_no_se_toca():
    out, hechos = yf.ajustar_splits_sin_aplicar(_embj(), [("2026-11-16", 2.0)])
    assert hechos == [] and round(_cierre(out, "2026-11-13"), 2) == 78.73


def test_el_sentido_importa():
    """Un 4:1 cuya fecha cruza una SUBA ×4 no es un split sin aplicar: con él, se dividiría dos veces."""
    sube = _frame({"2026-11-12": 20.0, "2026-11-13": 19.7, "2026-11-17": 78.8, "2026-11-18": 79.0})
    out, hechos = yf.ajustar_splits_sin_aplicar(sube, [SPLIT_EMBJ])
    assert hechos == [] and out is sube


def test_un_split_inverso_sin_aplicar_se_ajusta_al_reves():
    """1:10 (ratio 0,1): sin aplicar, el cierre SUBE ×10; las barras de antes se multiplican."""
    inverso = _frame({"2026-03-02": 2.0, "2026-03-03": 2.1, "2026-03-04": 20.5, "2026-03-05": 20.0})
    out, hechos = yf.ajustar_splits_sin_aplicar(inverso, [("2026-03-04", 0.1)])
    assert [h[:2] for h in hechos] == [("2026-03-04", 0.1)]
    assert _cierre(out, "2026-03-03") == pytest.approx(21.0)
    assert out.loc[pd.Timestamp("2026-03-03"), "Volume"] == 100_000
    assert _cierre(out, "2026-03-04") == pytest.approx(20.5)


def test_la_rueda_del_dia_del_split_ya_es_de_despues():
    """Si hay rueda la fecha del split, ésa ya cotiza en la escala nueva y no se divide."""
    con_rueda = _frame({"2026-11-12": 80.0, "2026-11-13": 78.73, "2026-11-16": 19.5, "2026-11-17": 18.9})
    out, hechos = yf.ajustar_splits_sin_aplicar(con_rueda, [SPLIT_EMBJ])
    assert len(hechos) == 1
    assert _cierre(out, "2026-11-16") == pytest.approx(19.5)
    assert _cierre(out, "2026-11-13") == pytest.approx(78.73 / 4)


@pytest.mark.parametrize("fecha", ["2026-09-01", "2026-12-20"])
def test_un_split_fuera_del_frame_no_hace_nada(fecha):
    embj = _embj()
    out, hechos = yf.ajustar_splits_sin_aplicar(embj, [(fecha, 4.0)])
    assert hechos == [] and out is embj


def test_sólo_las_series_diarias(aislado):
    _, pedidos, eventos = aislado
    eventos["EMBJ"] = [SPLIT_EMBJ]
    out = yf._finalize_historical("EMBJ", _embj(), "5y", "1wk")
    assert round(_cierre(out, "2026-11-13"), 2) == 78.73
    assert pedidos == []


@pytest.mark.parametrize(
    "cierres, salta",
    [
        ([100.0, 100.0 / 1.4], True),  # justo el umbral, para abajo
        ([100.0, 140.0], True),  # y para arriba
        ([100.0, 72.0], False),  # −28 %: un día malo, no pide red
        ([100.0, 66.7], True),  # un 3:2 sin ajustar
        ([100.0, 80.0], False),  # un 5:4 sin ajustar no se ve (declarado)
        ([100.0], False),
    ],
)
def test_el_umbral_que_pide_los_splits(cierres, salta):
    df = _frame(
        {
            str(d.date()): c
            for d, c in zip(pd.bdate_range("2026-01-05", periods=len(cierres)), cierres, strict=True)
        }
    )
    assert yf.tiene_salto_de_un_dia(df) is salta
