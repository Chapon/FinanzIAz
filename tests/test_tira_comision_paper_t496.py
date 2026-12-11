"""Tarea 496 — la tira de Paper dice la comisión que la cuenta paga, no el campo legacy.

La tira armaba ``Commission: 0.10%`` con ``acct.commission``. Con el plan ``tiered`` (el default) el
motor no cobra ese campo: cobra IBKR Pro por acción, y la cuenta 2 pagó 155,22 sobre 1.172.172,90
operados, **0,0132%** (copia de la DB del 2026-12-11, 258 fills). El campo sólo reserva esa fracción
del presupuesto de cada compra y estima lo que deja una venta (auditoría 2026-12-10, [A-2]).

Los casos están elegidos para que el código de antes dé otra cosa: la cuenta tiene 0,10% en el
campo y paga otra tasa, y la suma tiene órdenes que no tienen que contar (pendientes, sin comisión,
de otra cuenta), cada una con un monto que movería el número.
"""

from __future__ import annotations

import os
from datetime import datetime
from types import SimpleNamespace

import pytest

from paper_trading.costs import rotulo_de_comision

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Los números de la cuenta 2 en la copia de la DB del 2026-12-11.
_PAGADO, _OPERADO, _FILLS = 155.21667515364473, 1_172_172.8982704973, 258


def test_con_tiered_dice_el_plan_y_lo_pagado_y_no_el_campo():
    texto = rotulo_de_comision("tiered", 0.001, _PAGADO, _OPERADO, _FILLS)
    assert "0.10%" not in texto
    assert "IBKR Pro Tiered" in texto
    assert "0.013%" in texto  # 155,22 / 1.172.172,90 = 0,01324%
    assert "258 fills" in texto


def test_con_fixed_dice_el_plan_fixed():
    texto = rotulo_de_comision("fixed", 0.001, _PAGADO, _OPERADO, _FILLS)
    assert "IBKR Pro Fixed" in texto and "0.10%" not in texto


def test_con_legacy_el_campo_es_la_comision_cobrada():
    texto = rotulo_de_comision("legacy", 0.001, _PAGADO, _OPERADO, _FILLS)
    assert "0.10%" in texto
    assert "IBKR" not in texto


def test_un_plan_desconocido_es_tiered_como_en_el_motor():
    """`get_active_commission_model` y `_execute_trade` toman todo lo que no es fixed/legacy como tiered."""
    assert "IBKR Pro Tiered" in rotulo_de_comision("TIERED ", 0.001, 0.0, 0.0, 0)
    assert "IBKR Pro Tiered" in rotulo_de_comision("cualquiera", 0.001, 0.0, 0.0, 0)
    assert "0.10%" in rotulo_de_comision("Legacy", 0.001, 0.0, 0.0, 0)


def test_sin_fills_no_inventa_una_tasa():
    texto = rotulo_de_comision("tiered", 0.001, 0.0, 0.0, 0)
    assert "sin fills" in texto and "%" not in texto


# ── La suma, contra la DB ─────────────────────────────────────────────────────


def _orden(s, cuenta, *, status="filled", precio=100.0, acciones=10.0, comision=1.0):
    from paper_trading.models import PaperOrder

    s.add(
        PaperOrder(
            account_id=cuenta,
            ticker="AAA",
            side="BUY",
            status=status,
            created_at=datetime(2026, 12, 1),
            fill_price=precio,
            fill_shares=acciones,
            commission_paid=comision,
        )
    )


def _dos_cuentas() -> tuple[int, int]:
    from database.models import session_scope
    from paper_trading.models import PaperAccount

    with session_scope() as s:
        a = PaperAccount(name="Sim Segundo", initial_capital=50_000.0, commission=0.001)
        b = PaperAccount(name="Otra", initial_capital=50_000.0, commission=0.001)
        s.add_all([a, b])
        s.flush()
        _orden(s, a.id, precio=100.0, acciones=10.0, comision=0.52)  # 1.000 operados
        _orden(s, a.id, precio=50.0, acciones=60.0, comision=0.40)  # 3.000 operados
        _orden(s, a.id, status="pending", comision=99.0)  # no se llenó
        _orden(s, a.id, status="cancelled", comision=99.0)
        _orden(s, a.id, precio=200.0, acciones=5.0, comision=None)  # sin comisión: no entra en ninguno
        _orden(s, b.id, precio=10.0, acciones=1.0, comision=77.0)  # de la otra cuenta
        return a.id, b.id


def test_comisiones_pagadas_suma_solo_los_fills_de_la_cuenta(test_db):
    from paper_trading.account import comisiones_pagadas

    cuenta, otra = _dos_cuentas()
    pagado, operado, fills = comisiones_pagadas(cuenta)
    assert (fills, pagado, operado) == (2, pytest.approx(0.92), pytest.approx(4_000.0))
    assert comisiones_pagadas(otra) == (pytest.approx(77.0), pytest.approx(10.0), 1)


def test_una_cuenta_sin_ordenes_da_cero(test_db):
    from database.models import session_scope
    from paper_trading.account import comisiones_pagadas
    from paper_trading.models import PaperAccount

    with session_scope() as s:
        a = PaperAccount(name="Vacía", initial_capital=50_000.0)
        s.add(a)
        s.flush()
        cuenta = a.id
    assert comisiones_pagadas(cuenta) == (0.0, 0.0, 0)


# ── La tira de la pestaña ─────────────────────────────────────────────────────


def _tira(cuenta: int) -> str:
    pytest.importorskip("PyQt6.QtWidgets")
    from ui.paper_tab import PaperTradingTab

    puesto: dict = {}
    falso = SimpleNamespace(
        _current_account_id=cuenta,
        config_label=SimpleNamespace(setText=lambda t: puesto.update(texto=t)),
    )
    PaperTradingTab._refresh_config_strip(falso)
    return puesto["texto"]


def test_la_tira_con_tiered_no_dice_el_010_y_dice_lo_pagado(test_db):
    """El default del plan es tiered: el conftest aísla el settings.json, que acá no lo trae."""
    cuenta, _ = _dos_cuentas()
    texto = _tira(cuenta)
    assert "0.10%" not in texto
    assert "IBKR Pro Tiered" in texto
    assert "0.023%" in texto  # 0,92 / 4.000 = 0,023%
    assert "Slippage: <b>0.05%</b>" in texto  # el slippage sí se aplica como dice


def test_la_tira_con_legacy_dice_el_campo(test_db):
    from config.settings_manager import settings

    cuenta, _ = _dos_cuentas()
    settings.set("ibkr_commission_plan", "legacy")
    texto = _tira(cuenta)
    assert "Comisión: <b>0.10%</b>" in texto
    assert "IBKR" not in texto


# ── El diálogo de la cuenta ───────────────────────────────────────────────────

_APP = None  # la QApplication vive lo que el módulo: si se destruye, se lleva singletons de Qt (la 323)


def test_el_dialogo_rotula_el_campo_como_la_comision_del_plan_legacy():
    """Lo ofrecía como «Comisión», y con tiered o fixed sólo reserva presupuesto."""
    global _APP
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication, QFormLayout

    from ui.paper.account_dialog import PaperAccountDialog

    _APP = QApplication.instance() or QApplication([])
    dlg = PaperAccountDialog()
    rotulo = dlg.findChild(QFormLayout).labelForField(dlg.commission_spin).text()
    assert rotulo != "Comisión"
    assert "legacy" in rotulo
    ayuda = dlg.commission_spin.toolTip()
    assert "reserva" in ayuda and "Tiered" in ayuda
