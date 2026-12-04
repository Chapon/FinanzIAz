"""Tarea 421 — la opinión de Claude lleva la posición real de la persona, leída de «Mis Acciones».

Hasta la 421 la posición no se mandaba (decisión por default de la 320): Claude contestaba en
condicional (*«si la tenés…; si no…»*) y la anotaba como faltante en cada opinión. Chapa eligió el
2026-12-04 leerla de su cartera real, «Mis Acciones», sin cargar nada dos veces.

El caso que separa las versiones (la memoria *caso de prueba degenerado*): el precio de entrada, el
precio de la opinión y el último precio guardado del mismo ticker son los tres distintos; las otras
posiciones tienen otro precio, una no tiene ninguno y otra está vendida entera; «Tech», que se crea
antes, tiene el mismo ticker con otros números; y el precio guardado de cada ticker tiene una fila
vieja con otro valor. Así se ponen rojas leer la posición de otro ticker o de otra cartera, valuar
la del ticker con el precio guardado, valuar al costo la que no tiene precio y tomar un precio viejo.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from analysis import opinion_claude as oc
from database.models import Portfolio, Position, PriceCache, Transaction, session_scope

PRECIO_OPINION = 120.0


def _df():
    idx = pd.bdate_range(end="2026-11-20", periods=30)
    close = pd.Series(np.linspace(100.0, PRECIO_OPINION, len(idx)), index=idx)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1e6})


def _cartera(nombre: str, posiciones: list[tuple]) -> None:
    """``posiciones``: ``(ticker, cantidad, precio de entrada, fecha de compra, fecha de la operación)``."""
    with session_scope() as s:
        pf = Portfolio(name=nombre)
        s.add(pf)
        s.flush()
        for ticker, qty, avg, desde, operada in posiciones:
            pos = Position(
                portfolio_id=pf.id,
                ticker=ticker,
                quantity=qty,
                avg_buy_price=avg,
                purchase_date=datetime.combine(desde, datetime.min.time()) if desde else None,
            )
            s.add(pos)
            s.flush()
            s.add(
                Transaction(
                    position_id=pos.id,
                    transaction_type="BUY",
                    quantity=qty or 1.0,
                    price=avg,
                    date=datetime.combine(operada, datetime.min.time()),
                )
            )


def _precio(ticker: str, px: float, cuando: datetime) -> None:
    with session_scope() as s:
        s.add(PriceCache(ticker=ticker, price=px, fetched_at=cuando))


@pytest.fixture
def carteras(test_db):
    # «Tech» se crea PRIMERO (id menor) y tiene MU con otros números: un resolver por id la agarra.
    _cartera("Tech", [("MU", 99.0, 1.0, date(2020, 1, 2), date(2020, 1, 2))])
    _cartera(
        "Mis Acciones",
        [
            ("MU", 10.0, 100.0, date(2026, 9, 1), date(2026, 9, 1)),
            ("BBB", 5.0, 50.0, date(2026, 8, 3), date(2026, 10, 7)),  # la última operación
            ("CCC", 3.0, 20.0, date(2026, 8, 3), date(2026, 8, 3)),  # sin precio guardado
            ("DDD", 0.0, 70.0, None, date(2026, 6, 1)),  # vendida entera
        ],
    )
    viejo, nuevo = datetime(2026, 11, 1, 15), datetime(2026, 11, 19, 21)
    _precio("MU", 90.0, viejo)
    _precio("MU", 130.0, nuevo)  # el guardado: NO es el de la opinión
    _precio("BBB", 10.0, viejo)
    _precio("BBB", 40.0, nuevo)
    _precio("DDD", 500.0, nuevo)  # vendida: no cuenta aunque tenga precio


def _posicion(ticker: str) -> dict | None:
    return oc.armar_datos(ticker, _df(), cartera=oc.cartera_de()).get("posicion_usuario")


def test_con_la_accion_el_bloque_trae_la_cuenta_hecha_a_mano(carteras):
    p = _posicion("mu")
    # A mano: 10 acciones a 100 de entrada, valuadas a 120 (el precio de la opinión, no el 130 guardado).
    assert p["tiene"] is True
    assert p["cantidad"] == 10.0 and p["precio_entrada"] == 100.0
    assert p["ganancia_usd"] == pytest.approx(200.0)  # 10 × (120 − 100)
    assert p["ganancia_pct"] == pytest.approx(20.0)
    # Peso: 1.200 de MU sobre 1.200 + 5 × 40 de BBB; CCC no tiene precio y DDD está vendida.
    assert p["peso_en_la_cartera_pct"] == pytest.approx(85.7)  # 1200 / 1400
    assert p["fuera_del_peso_por_no_tener_precio"] == ["CCC"]
    assert p["dias_desde_la_compra_mas_vieja_abierta"] == (date(2026, 11, 20) - date(2026, 9, 1)).days
    assert p["cartera"] == "Mis Acciones"
    assert p["ultima_operacion_registrada"] == "2026-10-07"
    assert "no conoce su caja" in p["peso_sobre"]


def test_el_bloque_va_valuado_al_precio_que_recibe_claude(carteras):
    datos = oc.armar_datos("MU", _df(), cartera=oc.cartera_de())
    p = datos["posicion_usuario"]
    assert datos["precio"] == PRECIO_OPINION
    assert p["ganancia_usd"] == pytest.approx(p["cantidad"] * (datos["precio"] - p["precio_entrada"]))


def test_sin_la_accion_o_vendida_entera_dice_que_no_la_tiene(carteras):
    for ticker in ("ZZZ", "DDD"):
        p = _posicion(ticker)
        assert p["tiene"] is False, ticker
        assert "cantidad" not in p and "ganancia_usd" not in p
        assert p["ultima_operacion_registrada"] == "2026-10-07"


def test_sin_la_cartera_no_hay_bloque_y_queda_en_el_log(test_db, caplog):
    _cartera("Tech", [("MU", 99.0, 1.0, date(2020, 1, 2), date(2020, 1, 2))])
    with caplog.at_level(logging.WARNING):
        cartera = oc.cartera_de()
    assert cartera is None
    assert "posicion_usuario" not in oc.armar_datos("MU", _df(), cartera=cartera)
    assert any("Mis Acciones" in r.getMessage() for r in caplog.records)


def test_si_la_lectura_falla_no_hay_bloque_y_queda_en_el_log(test_db, monkeypatch, caplog):
    import database.models as dbm

    def roto():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(dbm, "session_scope", roto)
    with caplog.at_level(logging.ERROR):
        assert oc.cartera_de() is None
    assert any(r.exc_info for r in caplog.records)


def test_dos_filas_del_mismo_ticker_se_suman_con_su_precio_promedio():
    cartera = {
        "nombre": "Mis Acciones",
        "posiciones": [
            {"ticker": "MU", "cantidad": 10.0, "precio_entrada": 100.0, "desde": date(2026, 9, 1)},
            {"ticker": "mu", "cantidad": 30.0, "precio_entrada": 80.0, "desde": date(2026, 7, 1)},
        ],
        "precios": {},
        "ultima_operacion": date(2026, 9, 1),
    }
    p = oc.bloque_posicion("MU", 120.0, cartera, date(2026, 11, 20))
    assert p["cantidad"] == 40.0
    assert p["precio_entrada"] == pytest.approx(85.0)  # (10 × 100 + 30 × 80) / 40
    assert p["peso_en_la_cartera_pct"] == 100.0
    assert p["dias_desde_la_compra_mas_vieja_abierta"] == (date(2026, 11, 20) - date(2026, 7, 1)).days


def test_el_prompt_dice_que_hacer_con_y_sin_la_posicion():
    p = oc.SYSTEM_PROMPT
    assert "posicion_usuario" in p
    assert "contestá para los dos casos" in p and "no la anotes en" in p
    assert "lo que operó" in p  # la cartera puede estar atrasada
    assert oc.VERSION_DATOS >= 18


def test_el_bloque_viaja_en_el_json_que_recibe_claude(carteras):
    datos = oc.armar_datos("MU", _df(), cartera=oc.cartera_de())
    assert datos["version_datos"] == oc.VERSION_DATOS
    assert json.loads(json.dumps(datos))["posicion_usuario"]["tiene"] is True
