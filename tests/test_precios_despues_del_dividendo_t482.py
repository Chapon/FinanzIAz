"""Tarea 482 — el scan acredita dividendos y aplica splits ANTES de pedir los precios: ¿el fetch
de precios corre con el write lock tomado?

**No, y por una razón que la 482 no tenía en cuenta:** la sesión de la app es
``autoflush=False`` (``database/models.py``). El crédito de dividendo y el ajuste de split quedan
pendientes en la sesión, sin emitir SQL, hasta el primer ``flush()`` explícito del scan, que es el
de los fills: después del fetch de precios y después del prefetch de earnings e historia. La 482
suponía que «la consulta siguiente las flushea», que es el default de SQLAlchemy y no el de la
app; el comentario del prefetch en ``engine.py`` y el docstring de ``test_scan_lock_window``
decían lo mismo de los updates del máximo, y tampoco era así.

Lo que este archivo fija, contra el lock real de SQLite (``tests/lock_real.py``):

1. un scan con un dividendo por acreditar **y** un split por aplicar pide los precios —con un
   provider que escribe ``price_cache`` por otra conexión, como ``get_bulk_prices``— sin esperar
   ningún lock, y al final el crédito y el ajuste quedan escritos;
2. **contraprueba**: si algo flushea la sesión entre el crédito y el fetch —un ``flush()``
   explícito después de acreditar, o la sesión con el autoflush de SQLAlchemy—, el mismo
   escenario se pone en rojo. Sin esto, el verde de 1 podía ser el de un test que no ve el lock.

Lo que sostiene el orden de hoy, entonces, es el ``autoflush=False``. Por eso hay un tercer
test, que lee la declaración de ``SessionLocal``: ``db_archivo`` arma su propia sesión con
``autoflush=False`` fijo, y sin ese test cambiar el de la app dejaba los de arriba en verde
(probado por mutación). Un ``flush()`` nuevo en ``_scan_abrir`` lo agarra el primero.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from database import models as db_models
from database.models import DividendCalendarCache, session_scope, utcnow_naive
from paper_trading.account import create_account
from paper_trading.models import (
    PaperAccount,
    PaperDividendCredit,
    PaperOrder,
    PaperPosition,
    PaperSplitAdjustment,
)
from tests.lock_real import FetchQueEscribeElCache

_DIVIDENDO = 1.25  # por acción de MO
_ACCIONES = 100.0
_CAPITAL = 20_000.0
_CAJA = _CAPITAL - _ACCIONES * (50.0 + 80.0)  # lo que dejan las dos compras: la cuenta cuadra


def _escenario(monkeypatch) -> int:
    """Una cuenta con MO (dividendo con ex-date hoy) y XYZ (split 2:1 con ex-date hoy).

    Los dos fills son de junio y las dos posiciones existen: el dividendo sale de los fills y
    el split, de la posición. Sin historia no hay señal, así que el scan no opera.
    """
    from config.settings_manager import settings
    from paper_trading import engine

    settings.set("paper_enforce_market_hours", False)
    settings.set("paper_anti_flap_minutes", 0)
    settings.set("paper_whipsaw_lookback_days", 0)

    acct = create_account(name="Lock482", initial_capital=_CAPITAL)
    hoy = utcnow_naive().strftime("%Y-%m-%d")
    with session_scope() as s:
        for ticker, costo in (("MO", 50.0), ("XYZ", 80.0)):
            s.add(
                PaperOrder(
                    account_id=acct.id,
                    ticker=ticker,
                    side="BUY",
                    status="filled",
                    fill_shares=_ACCIONES,
                    fill_price=costo,
                    filled_at=datetime.fromisoformat("2026-06-01 21:00:00"),
                )
            )
            s.add(PaperPosition(account_id=acct.id, ticker=ticker, shares=_ACCIONES, avg_cost=costo))
        s.add(DividendCalendarCache(ticker="MO", ex_date=hoy, amount=_DIVIDENDO, fetched_at=utcnow_naive()))
        cuenta = s.query(PaperAccount).filter(PaperAccount.id == acct.id).one()
        cuenta.cash = _CAJA
        # El último scan fue ayer: la cuenta está corriendo, no recién creada.
        cuenta.last_scan_at = utcnow_naive() - timedelta(days=1)

    eventos = {"XYZ": [(hoy, 2.0)]}
    monkeypatch.setattr(engine, "_split_events_for", lambda tickers: {t: eventos.get(t, []) for t in tickers})
    return acct.id


def _scan(acct_id: int, fetch: FetchQueEscribeElCache):
    from paper_trading import engine

    return engine.run_scan(
        acct_id,
        prices_provider=fetch.provider,
        history_provider=lambda _t: None,
        earnings_provider=lambda _t: None,
    )


def test_el_scan_pide_los_precios_SIN_el_lock_aunque_acredite_y_ajuste_antes(db_archivo, monkeypatch):
    acct_id = _escenario(monkeypatch)
    fetch = FetchQueEscribeElCache(db_archivo, {"MO": 52.0, "XYZ": 41.0})

    result = _scan(acct_id, fetch)

    assert fetch.esperas, "el provider no se llamó: el test no probó nada"
    assert fetch.bloqueos == [], f"el fetch de precios esperó el lock del propio scan: {fetch.bloqueos}"
    # Tarea 527 (la 269 en otro archivo): acá se exigía además que la espera durara menos que el
    # timeout. Medía tiempo de reloj: con la máquina cargada dio 0,91 s sin ningún bloqueo.
    # Y lo que el scan escribió antes del fetch quedó escrito: sin esto, un verde podía ser el de
    # un scan que no acreditó ni ajustó nada, y que por eso no tenía nada que flushear.
    with session_scope() as s:
        credito = s.query(PaperDividendCredit).filter(PaperDividendCredit.account_id == acct_id).one()
        assert credito.cash == pytest.approx(_ACCIONES * _DIVIDENDO)
        ajuste = s.query(PaperSplitAdjustment).filter(PaperSplitAdjustment.account_id == acct_id).one()
        assert (ajuste.ticker, ajuste.ratio, ajuste.shares_after) == ("XYZ", 2.0, 2 * _ACCIONES)
        caja = s.query(PaperAccount).filter(PaperAccount.id == acct_id).one().cash
        assert caja == pytest.approx(_CAJA + _ACCIONES * _DIVIDENDO)
    assert any("dividendo del" in w for w in result.warnings)
    assert any("split 2:1" in w for w in result.warnings)


@pytest.mark.parametrize("como", ["flush_despues_de_acreditar", "sesion_con_autoflush"])
def test_CONTRAPRUEBA_si_la_sesion_flushea_antes_del_fetch_el_lock_se_ve(db_archivo, monkeypatch, como):
    """El mismo escenario, con la sesión escribiendo antes del fetch: el provider tiene que
    chocar contra el lock. Las dos formas en que eso podría pasar en el código de verdad."""
    from paper_trading import engine

    acct_id = _escenario(monkeypatch)
    if como == "flush_despues_de_acreditar":
        acreditar = engine.acreditar_dividendos

        def _acreditar_y_flushear(session, *args, **kwargs):
            creditos = acreditar(session, *args, **kwargs)
            session.flush()
            return creditos

        monkeypatch.setattr(engine, "acreditar_dividendos", _acreditar_y_flushear)
    else:
        # El default de SQLAlchemy: la primera consulta de `aplicar_splits` flushea el crédito.
        monkeypatch.setattr(
            db_models,
            "SessionLocal",
            sessionmaker(bind=db_models.ENGINE, autoflush=True, expire_on_commit=False),
        )
    fetch = FetchQueEscribeElCache(db_archivo, {"MO": 52.0, "XYZ": 41.0})

    _scan(acct_id, fetch)

    assert fetch.bloqueos, "con la sesión flusheada antes del fetch, el test no vio el lock: no prueba nada"


def test_la_sesion_de_la_app_es_autoflush_FALSE():
    """Lo que sostiene el verde de arriba, leído de donde la app lo declara.

    ``db_archivo`` y la ``test_db`` del ``conftest`` arman sus sesiones con ``autoflush=False``
    copiado a mano: si la app pasara al default de SQLAlchemy, los tests seguirían corriendo con
    el viejo y el scan tomaría el lock antes del fetch en cuanto ``aplicar_splits`` consulte.
    """
    arbol = ast.parse(
        (Path(__file__).resolve().parent.parent / "database" / "models.py").read_text(encoding="utf-8")
    )
    llamadas = [
        n.value
        for n in arbol.body
        if isinstance(n, ast.Assign)
        and [getattr(t, "id", None) for t in n.targets] == ["SessionLocal"]
        and isinstance(n.value, ast.Call)
    ]
    assert len(llamadas) == 1, "no encontré la única declaración de `SessionLocal` en database/models.py"
    autoflush = {k.arg: k.value for k in llamadas[0].keywords}.get("autoflush")
    assert isinstance(autoflush, ast.Constant) and autoflush.value is False, (
        "`SessionLocal` dejó de ser autoflush=False: el crédito de dividendos y el ajuste de splits "
        "de `_scan_abrir` se flushean antes del fetch de precios (tarea 482)"
    )
