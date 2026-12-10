"""Tarea 492 — Un split que «Mis Acciones» no registra se avisa en Home y en la opinión.

El defecto: EMBJ tuvo un split 4:1 el 2026-11-16 (lo informa Yahoo) y la cartera real, cargada del
CSV el 2026-10-09, sigue con 17 acciones a US$ 57,81. Home valuaba esas 17 al precio de después del
split —17 × 19,54 = US$ 332 en vez de ~US$ 1.329— y la mostraba con −66 % cuando ganaba ~+35 %, sin
decir nada; la opinión de la 421 le habría pasado esa pérdida a Claude. Los splits de la cartera real
sólo entran por el CSV (la 324 los lee como un par venta/compra); después nadie los mira.

**Decisión de la 492: se avisa, no se registra solo.** Registrarlo escribiría la plata real de Chapa
desde un dato de Yahoo, que ya dio factores de split que no lo eran (la 297: spin-offs y datos
podridos; el 2.793 que le aplicó a un frame de AVB), y un CSV re-importado después con *sumar* lo
ajustaría dos veces. Es la regla de la 324: «adivinar un split es peor que mostrar lo que dice el
archivo». Corregir EMBJ es la 494.

El caso que separa las versiones: una tenencia con una compra **anterior** al split y otra
**posterior**. La regla literal del backlog —«los splits posteriores a su última transacción»— se
calla ahí, porque la última transacción ya es de después; las acciones de antes siguen sin ajustar.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from database.cartera_real import splits_sin_registrar
from database.lotes import Movimiento

EMBJ_SPLIT = [("2026-11-16", 4.0)]


def _compra(fecha: date, cantidad: float, precio: float, nota: str = "") -> Movimiento:
    return Movimiento(fecha=fecha, tipo="BUY", cantidad=cantidad, precio=precio, nota=nota)


def _venta(fecha: date, cantidad: float, precio: float, nota: str = "") -> Movimiento:
    return Movimiento(fecha=fecha, tipo="SELL", cantidad=cantidad, precio=precio, nota=nota)


# ── La regla, pura ───────────────────────────────────────────────────────────


def test_EMBJ_un_split_que_la_posicion_atraveso_sin_registrar_se_ve():
    movs = [_compra(date(2025, 8, 4), 17, 57.81, "Importado desde CSV (tarea 324)")]
    assert splits_sin_registrar(movs, EMBJ_SPLIT) == [(date(2026, 11, 16), 4.0)]


def test_una_compra_POSTERIOR_al_split_no_lo_tapa():
    """La regla literal («posterior a la última transacción») se callaba acá."""
    movs = [_compra(date(2025, 8, 4), 17, 57.81), _compra(date(2026, 12, 1), 10, 19.0)]
    assert splits_sin_registrar(movs, EMBJ_SPLIT) == [(date(2026, 11, 16), 4.0)]


def test_comprada_despues_del_split_o_vendida_entera_antes_no_lo_atraveso():
    assert splits_sin_registrar([_compra(date(2026, 11, 17), 68, 18.9)], EMBJ_SPLIT) == []
    movs = [_compra(date(2025, 8, 4), 17, 57.81), _venta(date(2026, 11, 13), 17, 78.73)]
    assert splits_sin_registrar(movs, EMBJ_SPLIT) == []


def test_comprada_EL_DIA_del_split_ya_es_de_despues():
    assert splits_sin_registrar([_compra(date(2026, 11, 16), 68, 18.9)], EMBJ_SPLIT) == []


NOTA_NVDA = "Ajustado por split 10:1 del 2024-06-10 (original: 7 a $681.22)"


def test_NVDA_registrado_por_la_importacion_no_se_avisa():
    movs = [
        _compra(date(2024, 2, 21), 70, 68.122, NOTA_NVDA),
        _compra(date(2024, 6, 6), 50, 120.266, NOTA_NVDA),
    ]
    assert splits_sin_registrar(movs, [("2024-06-10", 10.0)]) == []
    # La fecha de Yahoo y la del par del CSV no coinciden siempre: hasta 7 días.
    assert splits_sin_registrar(movs, [("2024-06-12", 10.0)]) == []


def test_la_nota_de_OTRO_split_no_registra_este():
    """Mutaciones en el sentido del falso negativo: otro ratio, otra fecha, otra nota."""
    movs = [_compra(date(2024, 2, 21), 70, 68.122, NOTA_NVDA)]
    assert splits_sin_registrar(movs, [("2024-06-10", 4.0)]) == [(date(2024, 6, 10), 4.0)]
    assert splits_sin_registrar(movs, [("2025-06-10", 10.0)]) == [(date(2025, 6, 10), 10.0)]
    sin_split = [_compra(date(2024, 2, 21), 70, 68.122, "Ajustado a mano del 2024-06-10")]
    assert splits_sin_registrar(sin_split, [("2024-06-10", 10.0)]) == [(date(2024, 6, 10), 10.0)]


def test_dos_splits_en_la_misma_nota():
    nota = "Ajustado por split 2:1 del 2020-01-10, 3:1 del 2022-05-02 (original: 1 a $600.00)"
    movs = [_compra(date(2019, 1, 1), 6, 100.0, nota)]
    eventos = [("2020-01-10", 2.0), ("2022-05-02", 3.0), ("2026-11-16", 4.0)]
    assert splits_sin_registrar(movs, eventos) == [(date(2026, 11, 16), 4.0)]


def test_el_par_de_yahoo_que_quedo_literal_ya_tiene_la_cantidad_de_despues():
    """Si la 324 no aceptó el par, quedan la venta y la compra con la nota «Stock Split»."""
    movs = [
        _compra(date(2024, 2, 21), 12, 681.22),
        _venta(date(2024, 6, 10), 12, 1200.0, "Stock Split"),
        _compra(date(2024, 6, 10), 120, 120.0, "Stock Split"),
    ]
    assert splits_sin_registrar(movs, [("2024-06-10", 10.0)]) == []


def test_un_evento_ilegible_o_de_ratio_1_no_se_avisa():
    movs = [_compra(date(2025, 8, 4), 17, 57.81)]
    assert splits_sin_registrar(movs, [("no-es-fecha", 4.0), ("2026-11-16", 1.0), ("2026-11-16", 0.0)]) == []


# ── Home ─────────────────────────────────────────────────────────────────────


def _cartera_real(nombre: str, compras: list[tuple[str, float, float, date, str]]) -> None:
    """``compras``: ``(ticker, cantidad, precio, fecha, nota)``; la posición, con su suma."""
    from database.models import Portfolio, Position, Transaction, session_scope

    with session_scope() as s:
        pf = Portfolio(name=nombre)
        s.add(pf)
        s.flush()
        por_ticker: dict[str, Position] = {}
        for ticker, qty, px, fecha, nota in compras:
            pos = por_ticker.get(ticker)
            if pos is None:
                pos = Position(portfolio_id=pf.id, ticker=ticker, quantity=0.0, avg_buy_price=px)
                s.add(pos)
                s.flush()
                por_ticker[ticker] = pos
            pos.quantity += qty
            s.add(
                Transaction(
                    position_id=pos.id,
                    transaction_type="BUY",
                    quantity=qty,
                    price=px,
                    date=datetime.combine(fecha, datetime.min.time()),
                    notes=nota,
                )
            )


def _precio(ticker: str, px: float) -> None:
    from database.models import PriceCache, session_scope, utcnow_naive

    with session_scope() as s:
        s.add(PriceCache(ticker=ticker, price=px, fetched_at=utcnow_naive()))


@pytest.fixture
def cartera_embj(test_db):
    # «Tech» primero (id menor) con EMBJ sin split registrado: un resolver por id avisaría de ella.
    _cartera_real("Tech", [("EMBJ", 5, 50.0, date(2025, 1, 2), "")])
    _cartera_real(
        "Mis Acciones",
        [
            ("EMBJ", 17, 57.81, date(2025, 8, 4), "Importado desde CSV (tarea 324)"),
            ("NVDA", 70, 68.122, date(2024, 2, 21), NOTA_NVDA),
        ],
    )
    _precio("EMBJ", 19.54)
    _precio("NVDA", 180.0)


EVENTOS = {"EMBJ": EMBJ_SPLIT, "NVDA": [("2024-06-10", 10.0)]}
_APP = None


def _qapp():
    """La ``QApplication`` con referencia fuerte: si el GC la junta, Qt tira abajo el proceso."""
    global _APP
    from PyQt6.QtWidgets import QApplication

    _APP = QApplication.instance() or QApplication([])
    return _APP


# Los cierres los fija el test: `cierres_del_cache` lee `data/parquet` del repo, que en la máquina de
# Chapa existe y en el CI no. Con los de verdad, este test pasó en Windows por la rama del valor de
# mercado y en el CI cayó a la del invertido neto, que no mostraba los avisos (el rojo de 95a367f).
_CIERRES = {
    t: [(date(2024, 1, 2), px), (date(2025, 8, 1), px), (date(2026, 11, 13), px), (date(2026, 12, 9), px)]
    for t, px in (("EMBJ", 19.54), ("NVDA", 180.0))
}
RAMAS = {"con_cierres": "valor de mercado", "sin_cierres": "capital invertido neto"}


@pytest.fixture(params=sorted(RAMAS))
def rama(request, monkeypatch):
    """Las dos ramas del gráfico de la cartera: con cierres en el cache y sin ninguno."""
    import database.cartera_real as cr

    cierres = _CIERRES if request.param == "con_cierres" else {}
    monkeypatch.setattr(cr, "cierres_del_cache", lambda ts: {t: cierres[t] for t in ts if t in cierres})
    return request.param


@pytest.fixture
def home_sincronica(cartera_embj, rama, monkeypatch):
    """HomeTab con los splits entregados en el hilo de la GUI: la DB en memoria no se ve desde otro."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from ui.home_tab import HomeTab

    _qapp()
    pedidos: list[list[str]] = []

    def _sincronico(self, tickers):
        pedidos.append(list(tickers))
        self._splits_listos({t: EVENTOS.get(t, []) for t in tickers})

    monkeypatch.setattr(HomeTab, "_lanzar_splits", _sincronico)
    home = HomeTab()
    home.pedidos = pedidos
    home.rama = rama
    yield home
    home.hero_chart.cleanup()
    home.deleteLater()


def test_home_AVISA_el_split_de_EMBJ_y_no_el_de_NVDA(home_sincronica):
    home = home_sincronica
    assert RAMAS[home.rama] in home.hero_title.text(), "el caso tiene que pasar por la rama que dice"
    assert home.pedidos == [["EMBJ", "NVDA"]], "pide los de las tenencias abiertas de «Mis Acciones»"
    assert home._splits == {"EMBJ": [(date(2026, 11, 16), 4.0)]}
    delta = home.kpi_pl.delta_lbl.text()
    assert "split sin registrar: EMBJ" in delta and "NVDA" not in delta
    sub = home.hero_sub.text()
    assert "EMBJ: Yahoo informa un split 4:1 del 16/11/26 que la cartera no registra" in sub
    assert "NVDA: Yahoo informa un split" not in sub


def test_home_sin_splits_de_yahoo_no_dice_nada(cartera_embj, rama, monkeypatch):
    """El control: con los mismos datos y sin eventos, ni la tarjeta ni el gráfico hablan de splits."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from ui.home_tab import HomeTab

    _qapp()
    monkeypatch.setattr(HomeTab, "_lanzar_splits", lambda self, tickers: self._splits_listos({}))
    home = HomeTab()
    try:
        assert RAMAS[rama] in home.hero_title.text()
        assert home._splits == {}
        assert "split" not in home.kpi_pl.delta_lbl.text()
        assert "split" not in home.hero_sub.text()
    finally:
        home.hero_chart.cleanup()
        home.deleteLater()


def test_el_aviso_se_loguea_una_vez_aunque_home_recargue(home_sincronica, caplog):
    import logging

    import ui.home_tab as ht

    ht._SPLITS_LOGUEADOS.clear()
    with caplog.at_level(logging.WARNING, logger=ht.log.name):
        home_sincronica.load_data()
        home_sincronica.load_data()
    lineas = [r.getMessage() for r in caplog.records if "tarea 492" in r.getMessage()]
    assert len(lineas) == 1 and "4:1 del 2026-11-16 de EMBJ" in lineas[0]


def test_el_worker_pide_CON_red_y_no_toca_la_db(monkeypatch):
    import data.yahoo_finance as yfmod
    from ui.home_tab import SplitsWorker

    llamadas = []

    def falso(ticker, allow_network=True):
        llamadas.append((ticker, allow_network))
        return EVENTOS.get(ticker, [])

    monkeypatch.setattr(yfmod, "get_split_events", falso)
    assert SplitsWorker(["EMBJ", "MSFT"]).do_work() == {"EMBJ": EMBJ_SPLIT, "MSFT": []}
    assert llamadas == [("EMBJ", True), ("MSFT", True)]


def test_resumen_home_trae_los_movimientos_de_las_abiertas_solas(cartera_embj):
    """Una vendida entera (AAPL, como en la cartera real) no tiene valor que un split pueda torcer."""
    from database.cartera_real import resumen_home
    from database.models import Portfolio, Position, Transaction, session_scope

    with session_scope() as s:
        pf = s.query(Portfolio).filter(Portfolio.name == "Mis Acciones").one()
        aapl = Position(portfolio_id=pf.id, ticker="AAPL", quantity=0.0, avg_buy_price=150.0)
        s.add(aapl)
        s.flush()
        for tipo, fecha in (("BUY", datetime(2025, 1, 2)), ("SELL", datetime(2026, 12, 1))):
            s.add(
                Transaction(position_id=aapl.id, transaction_type=tipo, quantity=4, price=150.0, date=fecha)
            )
    with session_scope() as s:
        r = resumen_home(s)
    movs = r["movimientos_abiertas"]
    assert sorted(movs) == ["EMBJ", "NVDA"]
    assert [(m.cantidad, m.precio) for m in movs["EMBJ"]] == [(17, 57.81)], "no los de «Tech»"


# ── La opinión ───────────────────────────────────────────────────────────────


def _df():
    import numpy as np
    import pandas as pd

    idx = pd.bdate_range(end="2026-12-09", periods=30)
    close = pd.Series(np.linspace(18.0, 19.54, len(idx)), index=idx)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1e6})


@pytest.fixture
def con_eventos(monkeypatch):
    import data.yahoo_finance as yfmod

    pedidos = []

    def memo(ticker, allow_network=True):
        pedidos.append(allow_network)
        return EVENTOS.get(ticker, [])

    monkeypatch.setattr(yfmod, "get_split_events", memo)
    return pedidos


def test_la_opinion_de_EMBJ_va_sin_los_numeros_y_dice_por_que(cartera_embj, con_eventos):
    from analysis import opinion_claude as oc

    p = oc.armar_datos("EMBJ", _df(), cartera=oc.cartera_de())["posicion_usuario"]
    assert p["tiene"] is True
    assert p["split_sin_registrar"] == ["4:1 del 2026-11-16"]
    for campo in ("cantidad", "precio_entrada", "ganancia_usd", "ganancia_pct", "peso_en_la_cartera_pct"):
        assert campo not in p, campo
    assert "no registra" in p["nota_split"] and p["cartera"] == "Mis Acciones"
    assert con_eventos and not any(con_eventos), "cartera_de lee lo memoizado: sin red"


def test_en_la_opinion_de_OTRA_la_del_split_queda_fuera_del_peso(cartera_embj, con_eventos):
    from analysis import opinion_claude as oc

    p = oc.armar_datos("NVDA", _df(), cartera=oc.cartera_de())["posicion_usuario"]
    assert p["tiene"] is True and p["cantidad"] == 70.0
    assert p["peso_en_la_cartera_pct"] == 100.0, "EMBJ, mal valuada, no entra al total"
    assert p["fuera_del_peso_por_split_sin_registrar"] == ["EMBJ"]


def test_sin_eventos_memoizados_la_opinion_es_la_de_la_421(cartera_embj, monkeypatch):
    import data.yahoo_finance as yfmod
    from analysis import opinion_claude as oc

    monkeypatch.setattr(yfmod, "get_split_events", lambda ticker, allow_network=True: [])
    p = oc.armar_datos("EMBJ", _df(), cartera=oc.cartera_de())["posicion_usuario"]
    assert p["cantidad"] == 17.0 and "split_sin_registrar" not in p


def test_el_prompt_explica_el_split_sin_registrar_y_la_version_sube():
    from analysis import opinion_claude as oc

    assert "split_sin_registrar" in oc.SYSTEM_PROMPT and "no los estimes" in oc.SYSTEM_PROMPT
    assert oc.VERSION_DATOS >= 19
