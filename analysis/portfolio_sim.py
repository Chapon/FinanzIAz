"""
Simulador de cartera con capital y slots finitos — enabler de la **Tarea 8 (R2)**.

Por qué existe
--------------
El harness de la Tarea 7 le daba **capital ilimitado** a cada entrada, y eso hacía
que cualquier variante que retuviera las posiciones más tiempo se viera
artificialmente bien: al normalizar por ocupación de slot, los cinco brazos de
scale-out pasaban de positivos a negativos
(``docs/scaleout_trailing_t7_2026-07-20.md`` §8.3). Quedó anotado como lección.

Para R2 esa lección no es opcional sino central: el valor entero de un filtro de
régimen **es** cuándo estás en el mercado y cuándo no, o sea una pregunta de
cartera. Medirlo con capital infinito sería medir otra cosa.

Qué modela
----------
  * ``max_positions`` slots. Una entrada que llega sin slot libre **se pierde**
    (no se encola) — igual que el engine vivo.
  * Capital finito: cada entrada toma un slice del cash disponible.
  * El cash liberado por una salida **vuelve a estar disponible** para entradas
    posteriores (es el mecanismo que se está midiendo).
  * Costos de comisión y slippage en las dos puntas.
  * Un **filtro de entrada inyectable** (``entry_filter``) — así el gate de régimen
    (o cualquier otro) se testea sin tocar el simulador.
  * Un **ranking inyectable** (``rank_score``) entre los candidatos que compiten
    por el mismo slot el mismo día, y la regla de que **un ticker no se reabre
    mientras está en cartera** (agregados por la Tarea 9 — ver abajo).

Qué NO modela
-------------
  * Márgenes, apalancamiento, dividendos.
  * Interés sobre la caja, salvo con ``tasa_caja`` (tarea 470): la cuenta paper tampoco lo cobra.

Extensiones de la Tarea 9 (declaradas en su pre-registro §7 antes de escribirlas)
--------------------------------------------------------------------------------
R2 declaró como "no modelado" el ranking entre candidatos del mismo día: usaba
orden cronológico con desempate alfabético. Para la **Tarea 9** ese orden dejó de
ser un detalle y pasó a ser *la variable bajo estudio* — con ``max_positions=5``
y 41 tickers hay días con más candidatos que slots, y quién entra lo decide el
ranking. Por eso:

  * ``rank_score`` ordena los candidatos **dentro de cada día** (score más alto
    primero, desempate alfabético para que siga siendo determinista). Sin él, el
    comportamiento es exactamente el de R2 = el brazo ``B0_neutral``.
  * ``allow_reentry_while_open=False`` (default) saltea un ticker que ya está en
    cartera, como hace el engine (``strategies.py``: ``if t in held_tickers and t
    not in forced_exits: continue``). R2 no lo necesitaba porque corría con
    ``spacing=20`` y el solapamiento era raro; sin espaciado deja de serlo.

**Las dos extensiones cambian los números absolutos** respecto de los publicados
por R2 (CAGR 18.98% / DD 21.6%): esos números son de otra población y no sirven
como referencia para la Tarea 9, que re-corre su propio baseline.

Es **lógica pura** (stdlib): las barras entran como ``list[Bar]``, la señal como
dict precomputado y el filtro como callable, así los tests corren offline.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date

from analysis.exit_replay import AtrParams, Bar, max_drawdown
from analysis.harness_config import (
    LIVE_CHURN_LOOKBACK_DAYS,
    LIVE_CHURN_MAX_CYCLES,
    LIVE_WHIPSAW_LOOKBACK_DAYS,
    LIVE_WHIPSAW_MIN_LOSS_PCT,
)
from analysis.interes_de_caja import TasaDeCaja
from analysis.scaleout_replay import CostModel, ScaleOutParams, SenalFilter, StopFilter, replay_cycle

# entry_filter(ticker, date_iso10) -> factor de tamaño en [0, 1].
#   1.0 = entrada normal · 0.0 = entrada suprimida · 0.5 = medio tamaño.
EntryFilter = Callable[[str, str], float]

# rank_score(ticker, date_iso10) -> conviccion; mayor entra primero.
RankScore = Callable[[str, str], float]

# size_weight(ticker, date_iso10) -> m ≥ 0, multiplicador de riesgo POR NOMBRE
# sobre el slice equal-weight (bloque 10). Cuando se pasa, el tamaño deja de estar
# capeado a 1.0 (un nombre de baja σ puede pesar más que el slice), pero se topa a
# ``max_weight`` de la equity para que no concentre. None ⇒ comportamiento actual.
SizeWeight = Callable[[str, str], float]

# cap_days_of(ticker, date_iso10) -> tope de tenencia EN RUEDAS de esa posicion.
# Enabler de la Tarea 51 (EVENT-TIMESTOP): permite que el tope dependa de la
# posicion —p.ej. corto solo para las entradas que ademas son evento— sin tocar
# `replay_cycle`, que ya recibe `cap_days` posicion por posicion. None => el
# `cap_days` global de siempre, asi que ningun harness previo cambia.
#
# Ojo con la distincion que la tarea 57 tuvo que declarar: esto es el **cap duro**
# (cierra a todos al llegar a N, ganadores incluidos), NO el `time_stop_days` de la
# T13 (que dispara una sola vez en la barra N y solo si esta en perdida).
CapDaysOf = Callable[[str, str], int]

# trail_min_excess_of(ticker, date_iso10) -> umbral de ARMADO del trailing (en
# ATRs) de esa posicion. Enabler de la Tarea 54 (TRAIL-ARM): el trailing esta
# suprimido hasta que el HWM supere `entry + umbral x ATR`, y esta tarea pregunta
# si ese umbral (1.0 en vivo) esta bien puesto. Que dependa de la posicion es lo
# que permite el CONTROL igualado en tasa: bajarlo solo para un subconjunto
# aleatorio, a la misma frecuencia que el candidato. None => el `atr_p` global de
# siempre, asi que ningun harness previo cambia.
#
# Ojo: aca **0.0 es un valor valido** (trailing siempre armado), a diferencia del
# `cap_days_of`, donde 0 no tiene sentido y se cae al global.
TrailMinExcessOf = Callable[[str, str], float]

# vol_overlay(fecha_iso10, tenidas, compras, valor_cartera) -> factor en (0, 1] (Tarea 457).
#   ``tenidas``: dólares a mercado de lo que sigue en cartera después del scan (las que
#   salen ese día no cuentan, como las ``forced_exits`` del motor). ``compras``: los
#   dólares de cada compra del día ANTES del régimen y del overlay. ``valor_cartera``:
#   caja + todo lo abierto a mercado. Es la firma de ``_apply_vol_overlay_to_buys``
#   (``paper_trading/strategies.py``) sin el estado del motor; la implementación que
#   espeja al vivo es ``analysis.overlay_sim.OverlayDeVolatilidad``.
VolOverlay = Callable[[str, dict[str, float], dict[str, float], float], float]


@dataclass
class Trade:
    """Una posición efectivamente abierta por el simulador."""

    ticker: str
    entry_date: str
    exit_date: str
    invested: float
    proceeds: float
    regime: str
    held_days: int
    exit_reason: str
    size_factor: float = 1.0

    @property
    def pnl(self) -> float:
        return self.proceeds - self.invested

    @property
    def ret(self) -> float:
        return (self.proceeds / self.invested - 1.0) if self.invested > 0 else 0.0


@dataclass
class PortfolioResult:
    initial_capital: float
    final_equity: float
    trades: list[Trade] = field(default_factory=list)
    equity_curve: list[tuple[str, float]] = field(default_factory=list)
    n_offered: int = 0  # entradas candidatas ofrecidas al simulador
    n_taken: int = 0  # efectivamente abiertas
    n_no_slot: int = 0  # rechazadas por falta de slot
    n_filtered: int = 0  # rechazadas por el entry_filter (size 0)
    n_no_cash: int = 0  # rechazadas por falta de cash
    # Entradas cuyo notional quedó TOPADO por el cash disponible (tarea 122). Es
    # la CAUSA de `n_no_cash`, no el síntoma: cada una sobregira por el monto de
    # los fees y deja el cash negativo hasta el próximo cierre.
    n_cash_capped: int = 0
    n_already_open: int = 0  # rechazadas por tener ya el ticker en cartera
    n_gate5_blocked: int = 0  # rechazadas por Gate 5 vivo (anti-whipsaw), T34
    n_gate5b_blocked: int = 0  # rechazadas por Gate 5b vivo (anti-churn), T34
    # Tarea 457 — el factor del overlay de σ por día con compras (sólo con ``vol_overlay``).
    # ``None`` y no ``default_factory``: los pickles de ``SimCache`` anteriores no lo traen.
    overlay_por_dia: dict[str, float] | None = None
    # Días en que las compras que el overlay previó NO fueron las que se tomaron (el borde
    # de la caja). Tiene que ser 0 o casi: si no, el factor se calculó sobre otro libro.
    n_overlay_desalineado: int = 0
    # Tarea 471 — con ``lugar_del_bloqueado``: picks que frenó un gate o el filtro, y cuyo lugar
    # se perdió ese día en vez de pasar al siguiente candidato (como en vivo).
    n_lugar_perdido: int = 0
    # Tarea 470 — con ``tasa_caja``: el interés que cobró la caja hasta el último día de la curva
    # (está adentro de ``final_equity`` y de la curva). Default de clase: los pickles viejos de
    # ``SimCache`` no lo traen y leen 0.
    interes_caja: float = 0.0

    @property
    def total_return_pts(self) -> float:
        if self.initial_capital <= 0:
            return 0.0
        return 100.0 * (self.final_equity / self.initial_capital - 1.0)

    @property
    def max_dd(self) -> float:
        return max_drawdown(self.equity_curve)

    @property
    def exposure_share(self) -> float:
        """Fracción de días con al menos una posición abierta (0-1)."""
        if not self._days_invested_total:
            return 0.0
        return self._days_invested / self._days_invested_total

    _days_invested: int = 0
    _days_invested_total: int = 0


def simulate_portfolio(
    entries: list[tuple[str, int]],
    bars_by: dict[str, list[Bar]],
    sigs_by: dict[str, dict],
    *,
    max_positions: int = 5,
    initial_capital: float = 50_000.0,
    cap_days: int = 20,
    atr_p: AtrParams = AtrParams(),
    so_params: ScaleOutParams = ScaleOutParams(),
    costs: CostModel = CostModel(),
    entry_filter: EntryFilter | None = None,
    rank_score: RankScore | None = None,
    size_weight: SizeWeight | None = None,
    max_weight: float = 0.25,
    allow_reentry_while_open: bool = False,
    regime_of: Callable[[str], str] | None = None,
    time_stop_days: int | None = None,
    cap_days_of: CapDaysOf | None = None,
    trail_min_excess_of: TrailMinExcessOf | None = None,
    stop_filter: StopFilter | None = None,
    senal_filter: SenalFilter | None = None,
    eval_mode: str = "close",
    fill_mode: str = "decision",
    live_gates: bool = False,
    tajada_del_dia: bool = False,
    vol_overlay: VolOverlay | None = None,
    lugar_del_bloqueado: bool = False,
    tasa_caja: TasaDeCaja | None = None,
) -> PortfolioResult:
    """Corre la cartera sobre ``entries`` (ordenadas cronológicamente).

    Cada entrada candidata se acepta solo si (a) el ticker no está ya en cartera,
    (b) el ``entry_filter`` no la suprime, (c) hay un slot libre en su fecha y
    (d) alcanza el cash. El tamaño de la posición es ``cash_disponible /
    slots_libres``, escalado por el factor del filtro.

    Los candidatos **del mismo día** se procesan en el orden que dicta
    ``rank_score`` (mayor primero); sin él, en orden alfabético. Ese orden es lo
    único que decide quién se queda con el último slot de un día con más
    candidatos que lugar.

    El resultado de cada posición se obtiene con ``replay_cycle`` — la misma
    maquinaria de salida ya validada — así el simulador no reimplementa exits.

    ``time_stop_days`` (ENT1 brazo b, Tarea 13) se pasa tal cual a ``replay_cycle``:
    ``None`` ⇒ sin time stop, que es el comportamiento de todas las tareas previas.

    ``cap_days_of`` (EVENT-TIMESTOP, Tarea 51) resuelve el **cap duro por posición**
    a partir de ``(ticker, fecha_de_entrada)``; ``None`` ⇒ el ``cap_days`` global de
    siempre. Es lo que permite preguntar si un tope de tenencia corto sirve para
    **todas** las posiciones o **sólo** para las que entraron con un evento, sin que
    el simulador tenga que saber qué es un evento. **No confundirlo con
    ``time_stop_days``** (tarea 57): el cap cierra a todos al llegar a N —ganadores
    incluidos— y el time stop dispara una sola vez y sólo en pérdida.
    ``trail_min_excess_of`` (TRAIL-ARM, Tarea 54) resuelve el **umbral de armado
    del trailing por posición**, en ATRs sobre la entrada; ``None`` ⇒ el
    ``atr_p.trail_min_excess_atrs`` global. Es lo que permite el **control igualado
    en tasa**: bajarle el umbral a un subconjunto aleatorio de posiciones, a la
    misma frecuencia que el candidato, sin que el simulador sepa qué es un
    control. **``0.0`` es válido** (trailing siempre armado) — a diferencia del
    ``cap_days_of``, donde un 0 no tiene sentido y se cae al global.

    ``senal_filter`` (brazos sanity de la Tarea 219): ``None`` ⇒ el flip de señal vende
    siempre que pase la histéresis, que es el comportamiento de todas las tareas
    previas. Espeja a ``stop_filter`` y existe por lo mismo: un sanity necesita
    suprimir salidas **eligiendo cuáles** (oráculo, azar igualado en tasa), y eso no se
    puede expresar con ``min_age_bdays``, que suprime por edad. Los brazos del **gate**
    de la 219 NO lo usan.

    Ídem ``stop_filter`` (brazos oráculo de STOP-CAL, Tarea 26): ``None`` ⇒ el stop
    duro dispara siempre que toque. Y ``eval_mode`` (STOP-PRICE, Tarea 26b):
    ``"close"`` ⇒ la barrera se decide contra el close, como en todas las tareas
    previas; ``"touch"`` la decide contra los extremos de la barra.

    ``fill_mode`` (26b; **default invertido a ``"decision"`` por la Tarea 33**) ⇒ a
    qué precio se llena esa barrera. El legacy ``"resting"`` es look-ahead en modo
    ``close`` y sólo se conserva para reproducir T7/T23/T13/T21/T26 — ver
    ``scaleout_replay._barrier_fill_price``.

    ``live_gates`` (**Tarea 34**, el *sexto* desvío) ⇒ modela los dos gates de
    re-entrada del engine vivo, que este simulador no tenía:

      * **Gate 5 (anti-whipsaw)** — si el **último** ciclo cerrado del ticker dentro
        de ``LIVE_WHIPSAW_LOOKBACK_DAYS`` cerró con pérdida mayor al umbral, el
        re-BUY se bloquea. Con el valor vivo (``0.0``) **cualquier** pérdida bloquea.
      * **Gate 5b (anti-churn)** — ``LIVE_CHURN_MAX_CYCLES`` o más ciclos cerrados
        dentro de ``LIVE_CHURN_LOOKBACK_DAYS`` bloquean, sin mirar el P/L.

    Default **``False``** ⇒ cero cambio para todo lo publicado (T7, R2, T9, T10/T20,
    T11b, T12, T23, T13, T21, T26, T26b), igual que hizo la 26b con ``eval_mode``.

    **Sin look-ahead, por construcción:** el historial se alimenta desde
    ``_release_until``, o sea **sólo** con ciclos cuya salida ocurrió *estrictamente
    antes* de la fecha del candidato. Un ciclo que cierra el mismo día que la entrada
    —o después— no puede bloquearla, aunque el simulador ya conozca su desenlace.
    Y el candidato bloqueado hace ``continue``, así que **el slot se le ofrece al
    siguiente**. **En vivo no es así** (tarea 471): el motor corta los candidatos a los
    lugares libres **antes** de correr los gates, y un pick frenado se queda con su lugar
    en ese scan. Lo modela ``lugar_del_bloqueado``.

    ``tajada_del_dia`` (**Tarea 464**) ⇒ cómo se reparte la caja entre las compras
    **escaladas** de un mismo día. Con ``False`` (el default, el de todo lo publicado),
    cada candidato recibe ``cash / free_slots`` sobre la caja que dejó el anterior, así
    que con un factor < 1 la caja que una compra no gasta agranda a la siguiente: con
    10 lugares y ×0,25 se invierte el 54,5% de la caja. El motor vivo
    (``strategies.py``, ``equal_weight``) les da a todas las compras del scan la
    **misma** tajada por el mismo factor: el 25%. Con ``True``, la tajada sale de una
    «caja del día» que descuenta lo que cada compra **habría costado sin escalar**, y
    el factor se aplica encima. Una compra sin escalar descuenta su costo real, así que
    **sin ningún factor < 1 el resultado es idéntico bit a bit** al default.

    ``vol_overlay`` (**Tarea 457**) ⇒ el overlay de σ de cartera del motor (T10,
    ``_apply_vol_overlay_to_buys``): una vez por día con compras, la σ anualizada del libro
    que queda (lo tenido a mercado más las compras del día, **antes** del régimen) fija un
    factor ``min(1, objetivo / σ)`` que se multiplica por el del régimen, en ese orden, como
    en vivo. Las compras del día se **prevén** antes de comprar, replicando la aceptación de
    abajo con el factor de régimen solo: con la tajada por día, la tajada de cada compra no
    depende del factor, y lo único que el overlay puede mover es el borde de la caja, que se
    cuenta en ``n_overlay_desalineado``. Exige ``tajada_del_dia=True`` (el overlay es un
    factor por scan, y sin la tajada la caja que no gasta una compra agranda a la siguiente),
    ``allow_reentry_while_open=False`` (lo tenido se identifica por ticker) y
    ``size_weight=None`` (la cuenta es ``equal_weight``). ``None`` (el default) ⇒ idéntico bit
    a bit a no tenerlo.

    ``lugar_del_bloqueado`` (**Tarea 471**) ⇒ cómo el vivo reparte los lugares cuando un gate
    frena una compra. ``generate_trades_analyze_single`` toma como picks los primeros candidatos
    no tenidos hasta llenar los lugares libres, y **después** el motor corre los gates (tamaño
    mínimo, 5, 5b, 6): un pick frenado se queda con su lugar ese scan, y los candidatos de más
    abajo no lo reciben. Con ``True``, cada día los primeros ``max_positions − abiertas``
    candidatos no tenidos son los picks; uno que frena un gate, el filtro o la caja pierde su
    lugar (``n_lugar_perdido``), y los que vienen después de los picks no se miran ese día. Con
    ``False`` (el default, el de todo lo publicado), el lugar pasa al siguiente. Sin ningún
    pick frenado, los dos dan lo mismo. No se combina con ``vol_overlay``, cuya previsión de
    compras replica la regla de ``False``.

    ``tasa_caja`` (**Tarea 470**) ⇒ la caja cobra interés, como en un broker y no como en la
    cuenta paper, que la deja al 0%. Las convenciones son las de ``analysis.interes_de_caja``
    (``^IRX``, base 360, piso en 0, una caja negativa no cobra): el saldo al cierre de cada día
    rinde los días calendario hasta el próximo movimiento —una salida acredita su producido el día
    de la salida, como en la curva— y lo cobrado se **acredita** a la caja, así que compone y
    agranda las compras siguientes. La curva y ``final_equity`` llevan el interés hasta el último
    día de la curva (``interes_caja``), y siguen coincidiendo. Para comparar, va en **los dos
    lados**. ``None`` (el default) ⇒ idéntico bit a bit a no tenerlo.
    """
    if lugar_del_bloqueado and vol_overlay is not None:
        raise ValueError("lugar_del_bloqueado no se combina con vol_overlay (tarea 471)")
    if vol_overlay is not None:
        if not tajada_del_dia:
            raise ValueError("vol_overlay exige tajada_del_dia=True (tarea 457)")
        if allow_reentry_while_open:
            raise ValueError("vol_overlay exige allow_reentry_while_open=False (tarea 457)")
        if size_weight is not None:
            raise ValueError("vol_overlay exige size_weight=None: la cuenta es equal_weight (tarea 457)")
    res = PortfolioResult(initial_capital=initial_capital, final_equity=initial_capital)
    cash = initial_capital
    # posiciones abiertas: [(exit_date_iso10, proceeds, ticker, entry_cost)]
    # entry_cost se guarda para topar el sizing por nombre a max_weight de la equity.
    open_positions: list[tuple[str, float, str, float]] = []
    # valor de la cartera por fecha, para la curva de equity
    realized_by_date: dict[str, float] = {}
    all_dates: set[str] = set()

    # Historial de ciclos CERRADOS por ticker: [(exit_date_iso10, ret)], en orden.
    # Sólo lo alimenta ``_release_until``, y sólo con salidas estrictamente anteriores
    # a la fecha que se está procesando ⇒ los gates del T34 no pueden ver el futuro.
    closed_by_ticker: dict[str, list[tuple[str, float]]] = {}
    _ord_cache: dict[str, int] = {}

    # Tarea 457 — sólo con ``vol_overlay``: la fecha de entrada de lo abierto (para marcarlo a
    # mercado como ``_build_equity_curve``) y los cierres por ticker, armados a demanda.
    entrada_de: dict[str, str] = {}
    _cierres: dict[str, dict[str, float]] = {}
    if vol_overlay is not None:
        res.overlay_por_dia = {}

    # Tarea 470 — sólo con ``tasa_caja``: hasta qué día (excluido) ya cobró la caja, y los tramos
    # de saldo constante ``(desde, hasta, saldo, interés)`` con que se arma la curva.
    devengado_hasta: str | None = None
    tramos_caja: list[tuple[str, str, float, float]] = []

    def _devengar(hasta: str) -> None:
        """Acredita a la caja el interés de los días ``[devengado_hasta, hasta)`` (tarea 470)."""
        nonlocal cash, devengado_hasta
        if tasa_caja is None:
            return
        if devengado_hasta is None:
            devengado_hasta = hasta
            return
        if hasta <= devengado_hasta:
            return
        saldo = max(cash, 0.0)
        interes = saldo * tasa_caja.factor(devengado_hasta, hasta)
        tramos_caja.append((devengado_hasta, hasta, saldo, interes))
        cash += interes
        devengado_hasta = hasta

    def _ord(date_iso10: str) -> int:
        """iso10 → día ordinal, cacheado (se llama millones de veces)."""
        o = _ord_cache.get(date_iso10)
        if o is None:
            o = date.fromisoformat(date_iso10).toordinal()
            _ord_cache[date_iso10] = o
        return o

    def _release_until(date_iso10: str) -> None:
        """Cierra las posiciones cuya salida ya ocurrió antes de ``date_iso10``."""
        nonlocal cash
        still: list[tuple[str, float, str, float]] = []
        closing: list[tuple[str, str, float]] = []
        cobros: list[tuple[str, float]] = []  # tarea 470: con tasa, se acreditan en orden de salida
        for exit_date, proceeds, tk, ec in open_positions:
            if exit_date < date_iso10:
                if tasa_caja is None:
                    cash += proceeds
                else:
                    cobros.append((exit_date, proceeds))
                realized_by_date[exit_date] = realized_by_date.get(exit_date, 0.0) + proceeds
                if live_gates:
                    closing.append((exit_date, tk, (proceeds / ec - 1.0) if ec > 0 else 0.0))
            else:
                still.append((exit_date, proceeds, tk, ec))
        open_positions[:] = still
        # Tarea 470: la caja cobra hasta cada salida con el saldo de antes, y desde ahí con el
        # producido adentro; después, hasta ``date_iso10``. Sin tasa, ``_devengar`` no hace nada.
        for exit_date, proceeds in sorted(cobros, key=lambda c: c[0]):
            _devengar(exit_date)
            cash += proceeds
        _devengar(date_iso10)
        # ``open_positions`` está en orden de APERTURA, no de salida. Con
        # ``allow_reentry_while_open=True`` un ticker puede tener dos ciclos abiertos
        # que cierran fuera de ese orden, y los dos gates leen el historial con
        # ``reversed()`` asumiendo que el último elemento es el cierre **más
        # reciente**. Ordenar acá mantiene esa invariante. (Entre llamadas ya es
        # monótono: cada una libera exits ≥ los de la anterior.)
        for exit_date, tk, ret in sorted(closing):
            closed_by_ticker.setdefault(tk, []).append((exit_date, ret))

    def _gate5_blocks(ticker: str, entry_date: str) -> bool:
        """Gate 5 vivo (anti-whipsaw, ``engine.py:993``): el **último** ciclo cerrado
        dentro de la ventana cerró con pérdida ⇒ bloquea el re-BUY.

        Espeja la semántica del engine: si el último cierre del ticker quedó **fuera**
        de la ventana, ``_last_closed_cycle_pnl_pct`` devuelve ``None`` y no bloquea —
        o sea que mira el más reciente *dentro* de la ventana, no el más reciente a secas.
        """
        hist = closed_by_ticker.get(ticker)
        if not hist:
            return False
        cutoff = _ord(entry_date) - LIVE_WHIPSAW_LOOKBACK_DAYS
        for exit_date, ret in reversed(hist):
            if _ord(exit_date) < cutoff:
                return False
            return ret * 100.0 < -LIVE_WHIPSAW_MIN_LOSS_PCT
        return False

    def _gate5b_blocks(ticker: str, entry_date: str) -> bool:
        """Gate 5b vivo (anti-churn, ``engine.py:1013``): ``LIVE_CHURN_MAX_CYCLES`` o
        más ciclos cerrados dentro de la ventana ⇒ bloquea, sin mirar el P/L."""
        hist = closed_by_ticker.get(ticker)
        if not hist:
            return False
        cutoff = _ord(entry_date) - LIVE_CHURN_LOOKBACK_DAYS
        n = 0
        # El contador sube DESPUES del break, asi que cuenta ciclos DENTRO de la
        # ventana y no iteraciones; enumerate() contaria lo otro. Ademas es el
        # gate de churn del que salieron numeros publicados: no se toca por estilo.
        for exit_date, _ in reversed(hist):
            if _ord(exit_date) < cutoff:
                break
            n += 1  # noqa: SIM113
            if n >= LIVE_CHURN_MAX_CYCLES:
                return True
        return False

    def _cierre(ticker: str, d: str) -> float | None:
        c = _cierres.get(ticker)
        if c is None:
            c = _cierres[ticker] = {b[0]: b[4] for b in (bars_by.get(ticker) or [])}
        return c.get(d)

    def _tenidas(d: str) -> tuple[dict[str, float], float]:
        """Tarea 457 — lo tenido a mercado en ``d`` y el valor de la cartera (caja + todo lo
        abierto), con la marca de ``_build_equity_curve``. Lo que sale en ``d`` suma al valor
        pero no a la σ: el motor saca del libro las ventas del mismo scan (``forced_exits``)."""
        tenidas: dict[str, float] = {}
        valor = cash
        for exit_date, _proceeds, tk, ec in open_positions:
            px, p0 = _cierre(tk, d), _cierre(tk, entrada_de.get(tk, ""))
            mtm = ec * (px / p0) if (px and p0 and p0 > 0) else ec
            valor += mtm
            if exit_date > d:
                tenidas[tk] = tenidas.get(tk, 0.0) + mtm
        return tenidas, valor

    def _compras_previstas(d: str, dia: list[tuple[str, int]], caja: float) -> dict[str, float]:
        """Tarea 457 — las compras que el loop de abajo va a aceptar en ``d``, con sus dólares
        **antes** del régimen y del overlay: lo que el motor le pasa a
        ``_apply_vol_overlay_to_buys``. Replica la aceptación con el factor de régimen solo,
        incluido cuándo ``replay_cycle`` da ``None`` (no hay barra siguiente o el precio no
        sirve), que no depende del tamaño."""
        previstas: dict[str, float] = {}
        abiertos = {tk for _, _, tk, _ in open_positions}
        efectivo = cash
        fees = 1.0 + costs.commission + costs.slippage
        for ticker, idx in dia:
            if ticker in abiertos or ticker in previstas:
                continue
            if live_gates and (_gate5_blocks(ticker, d) or _gate5b_blocks(ticker, d)):
                continue
            g = 1.0 if entry_filter is None else float(entry_filter(ticker, d))
            if g <= 0.0:
                continue
            free_slots = max_positions - len(open_positions) - len(previstas)
            if free_slots <= 0:
                continue
            base = caja / free_slots
            asequible = efectivo / (1.0 + costs.commission + costs.slippage)
            notional = min(base * min(1.0, g), asequible)
            if notional <= 0 or not math.isfinite(notional):
                continue
            bars = bars_by[ticker]
            px = bars[idx][4] if idx < len(bars) - 1 else float("nan")
            if not math.isfinite(px) or px <= 0:
                continue
            costo = costs.buy_cost(notional / px, px)
            efectivo -= costo
            if g >= 1.0:
                caja -= costo
            else:
                caja -= min(base, caja / fees) * fees
            previstas[ticker] = min(base, asequible)
        return previstas

    # Agrupadas por fecha: los candidatos de un mismo día compiten entre sí por el
    # slot, y el ranking es lo que resuelve esa competencia.
    by_date: dict[str, list[tuple[str, int]]] = {}
    for ticker, idx in entries:
        bars = bars_by.get(ticker)
        if not bars or idx >= len(bars):
            continue
        by_date.setdefault(bars[idx][0], []).append((ticker, idx))

    def _contar_lugar_perdido(tomados_antes: int | None) -> None:
        """Tarea 471 — un pick que no se tomó perdió su lugar."""
        if tomados_antes is not None and res.n_taken == tomados_antes:
            res.n_lugar_perdido += 1

    for entry_date in sorted(by_date):
        all_dates.add(entry_date)
        _release_until(entry_date)
        # Tarea 464 — la caja del día: la que habría si ninguna compra de hoy se escalara.
        caja_del_dia = cash

        day = by_date[entry_date]
        if rank_score is None:
            day = sorted(day, key=lambda ti: ti[0])
        else:
            # Desempate alfabético para que el orden sea determinista aun cuando
            # dos candidatos empaten en score (pasa seguido con scores discretos).
            day = sorted(day, key=lambda ti: (-float(rank_score(ti[0], entry_date)), ti[0]))

        # Tarea 457 — el factor del overlay del día, sobre el libro que va a quedar.
        f_dia = 1.0
        previstas: dict[str, float] = {}
        tomadas: set[str] = set()
        if vol_overlay is not None:
            previstas = _compras_previstas(entry_date, day, caja_del_dia)
            if previstas:
                tenidas, valor = _tenidas(entry_date)
                f_dia = float(vol_overlay(entry_date, tenidas, previstas, valor))
                if not math.isfinite(f_dia) or f_dia <= 0.0 or f_dia > 1.0:
                    raise ValueError(
                        f"vol_overlay devolvió {f_dia!r} el {entry_date}: tiene que estar en (0, 1]"
                    )
                res.overlay_por_dia[entry_date] = f_dia

        # Tarea 471 — los lugares del día, que en vivo se reparten entre los picks antes de los gates.
        picks_libres = max_positions - len(open_positions)

        tomados_antes: int | None = None
        for ticker, idx in day:
            if lugar_del_bloqueado:
                _contar_lugar_perdido(tomados_antes)
                tomados_antes = None
            bars = bars_by[ticker]
            res.n_offered += 1

            if not allow_reentry_while_open and any(tk == ticker for _, _, tk, _ in open_positions):
                res.n_already_open += 1
                continue

            if lugar_del_bloqueado:
                # Tarea 471: este candidato es un pick; si algo lo frena abajo, su lugar se pierde.
                if picks_libres <= 0:
                    res.n_no_slot += 1
                    continue
                picks_libres -= 1
                tomados_antes = res.n_taken

            # Gates de re-entrada del engine vivo (T34). El candidato bloqueado se saltea y
            # **el slot queda para el siguiente**, salvo con ``lugar_del_bloqueado``: en vivo
            # el pick frenado se queda con su lugar ese scan (tarea 471).
            if live_gates:
                if _gate5_blocks(ticker, entry_date):
                    res.n_gate5_blocked += 1
                    continue
                if _gate5b_blocks(ticker, entry_date):
                    res.n_gate5b_blocked += 1
                    continue

            # g = factor de régimen (mercado); m = peso de riesgo (nombre).
            g = 1.0 if entry_filter is None else float(entry_filter(ticker, entry_date))
            if g <= 0.0:
                res.n_filtered += 1
                continue
            if vol_overlay is not None:
                # Tarea 457: overlay y régimen se componen (en vivo, uno después del otro).
                g *= f_dia

            free_slots = max_positions - len(open_positions)
            if free_slots <= 0:
                res.n_no_slot += 1
                continue

            base = (caja_del_dia if tajada_del_dia else cash) / free_slots
            if size_weight is None:
                # Comportamiento histórico (R2): el factor de régimen se capea a 1.0
                # y no hay peso por nombre ni tope de concentración.
                size_factor = g
                notional_sin_g = base
                notional = base * min(1.0, g)
            else:
                m = float(size_weight(ticker, entry_date))
                if not math.isfinite(m) or m <= 0.0:
                    m = 1.0  # sizing desconocido → equal-weight, nunca suprime
                size_factor = m * g
                notional = base * m * g
                # Tope por nombre: nunca más de max_weight de la equity (cash + costo
                # de lo abierto) — evita que una σ diminuta concentre la cartera.
                equity_proxy = cash + sum(ec for _, _, _, ec in open_positions)
                notional_sin_g = min(base * m, max_weight * equity_proxy)
                notional = min(notional, max_weight * equity_proxy)
            # Se invierte lo que se puede PAGAR, no lo que se tiene — Tarea 123.
            #
            # La T10 cambió acá "rechazar" por "recortar" (rechazar dejaba cash ocioso
            # Y perdía la entrada). El recorte quedó **corto por los fees**: topaba el
            # *gross* al cash y `buy_cost` cobra comisión y slippage **encima**, así que
            # una entrada topada gastaba `cash × (1+fees)` y dejaba el cash **negativo**
            # hasta el próximo cierre, rechazando todo mientras tanto. Medido con un
            # caso mínimo: capital 10.000 → invertido 10.015.
            #
            # No era un nivel común: muerde **sólo** a los brazos con `size_weight`
            # (267 de 1283 entradas en `inverse_vol`, **301 en el oráculo**, 0 en el
            # baseline y en los de régimen). Para el path R2 sigue siendo no-op
            # (`notional ≤ base ≤ cash`).
            asequible = cash / (1.0 + costs.commission + costs.slippage)
            if notional > asequible:
                res.n_cash_capped += 1
            notional = min(notional, asequible)
            if notional <= 0 or not math.isfinite(notional):
                res.n_no_cash += 1
                continue

            # Tarea 51: el tope puede depender de la posicion. Un valor no finito
            # o <= 0 seria un cap sin sentido, asi que se cae al global.
            cap_i = cap_days
            if cap_days_of is not None:
                cand = cap_days_of(ticker, entry_date)
                if isinstance(cand, (int, float)) and cand >= 1:
                    cap_i = int(cand)

            # Tarea 54: el umbral de ARMADO del trailing puede depender de la
            # posicion. Un valor no finito o negativo no es un umbral, asi que se
            # cae al global; **0.0 si es valido** (trailing armado desde la
            # entrada), que es justo el brazo extremo de la grilla.
            atr_i = atr_p
            if trail_min_excess_of is not None:
                # `cand_thr` y no `cand`: unas lineas mas arriba `cand` es el cap
                # de tenencia (int, tarea 51) y aca es el umbral de armado (float,
                # tarea 54). Reusar el nombre para dos tipos distintos en la misma
                # funcion es la misma trampa que `row` en el reporte de Excel.
                cand_thr = trail_min_excess_of(ticker, entry_date)
                if (
                    isinstance(cand_thr, (int, float))
                    and not isinstance(cand_thr, bool)
                    and math.isfinite(cand_thr)
                    and cand_thr >= 0
                    and float(cand_thr) != atr_p.trail_min_excess_atrs
                ):
                    atr_i = replace(atr_p, trail_min_excess_atrs=float(cand_thr))

            cyc = replay_cycle(
                bars,
                idx,
                sigs_by.get(ticker) or {},
                params=so_params,
                atr_p=atr_i,
                cap_days=cap_i,
                costs=costs,
                notional=notional,
                regime="" if regime_of is None else regime_of(entry_date),
                time_stop_days=time_stop_days,
                stop_filter=stop_filter,
                senal_filter=senal_filter,
                # T164: el filtro necesita el ticker para que el sorteo del control
                # aleatorio sea por (semilla, ticker, fecha) y no una moneda por fecha.
                ticker=ticker,
                eval_mode=eval_mode,
                fill_mode=fill_mode,
            )
            if cyc is None:
                continue

            cash -= cyc.entry_cost
            if tajada_del_dia:
                # Tarea 464. Sin escalar, el costo real: así el modo es idéntico bit a bit
                # al default cuando nada se escala. Escalada, lo que habría costado sin el
                # factor —topado a lo que la caja del día puede pagar—, para que la
                # siguiente compra reciba la misma tajada que ésta, como en vivo.
                if g >= 1.0:
                    caja_del_dia -= cyc.entry_cost
                else:
                    fees = 1.0 + costs.commission + costs.slippage
                    caja_del_dia -= min(notional_sin_g, caja_del_dia / fees) * fees
            proceeds = cyc.total_proceeds
            exit_date = cyc.legs[-1].date if cyc.legs else entry_date
            open_positions.append((exit_date, proceeds, ticker, cyc.entry_cost))
            all_dates.add(exit_date)
            res.n_taken += 1
            if vol_overlay is not None:
                entrada_de[ticker] = entry_date
                tomadas.add(ticker)
            res.trades.append(
                Trade(
                    ticker=ticker,
                    entry_date=entry_date,
                    exit_date=exit_date,
                    invested=cyc.entry_cost,
                    proceeds=proceeds,
                    regime=cyc.regime,
                    held_days=cyc.held_days,
                    exit_reason=cyc.exit_reasons,
                    size_factor=size_factor,
                )
            )

        if lugar_del_bloqueado:
            _contar_lugar_perdido(tomados_antes)
        if vol_overlay is not None and tomadas != set(previstas):
            res.n_overlay_desalineado += 1

    # cerrar todo lo que quede
    if tasa_caja is None:
        for _, proceeds, _tk, _ec in open_positions:
            cash += proceeds
    else:
        for exit_date, proceeds, _tk, _ec in sorted(open_positions, key=lambda p: p[0]):
            _devengar(exit_date)
            cash += proceeds
    open_positions.clear()

    res.final_equity = cash
    res.equity_curve = _build_equity_curve(res.trades, initial_capital, bars_by)
    if tasa_caja is not None and res.equity_curve:
        # Tarea 470: la curva lleva el interés cobrado hasta cada día; la equity final, el de su
        # último día. Lo devengado después (días sin trades al final de la muestra) no entra.
        cobrado = _interes_hasta(tramos_caja, [d for d, _ in res.equity_curve], tasa_caja)
        res.equity_curve = [(d, v + cobrado[d]) for d, v in res.equity_curve]
        res.interes_caja = cobrado[res.equity_curve[-1][0]]
        res.final_equity = cash - (sum(t[3] for t in tramos_caja) - res.interes_caja)
    res._days_invested, res._days_invested_total = _exposure(res.trades, res.equity_curve)
    # Tarea 118 — el rechazo por CASH era el único camino mudo que quedaba.
    #
    # `n_no_slot` y `n_already_open` son estructurales y esperados; `n_no_cash`
    # significa que el brazo **se quedó sin plata** y perdió candidatos que otro
    # brazo sí tomó, o sea que los brazos dejaron de compararse sobre la misma
    # población. Medido sobre el T10/T20 a 10 slots: **112 rechazos en
    # `S1_inverse_vol`** y **0 en los otros seis** — nadie lo estaba mirando, y es
    # lo que rompió el sanity §5.5 de la tarea 115.
    #
    # Va acá y no en los runners porque éste es el punto **único** que los 26
    # comparten: cablearlo arriba dependería de que cada autor se acuerde, que es
    # el defecto de la 76 y de la 101. A stderr para no ensuciar el `--json`.
    if res.n_no_cash:
        print(
            f"AVISO (tarea 118): {res.n_no_cash} candidato(s) rechazados por FALTA DE CASH "
            f"sobre {res.n_taken} tomados. Este brazo NO se comparó sobre la misma población "
            f"que uno que no se quedó sin plata — declararlo antes de leer cualquier Δ.",
            file=sys.stderr,
        )
    return res


def _interes_hasta(
    tramos: list[tuple[str, str, float, float]], fechas: list[str], tasa: TasaDeCaja
) -> dict[str, float]:
    """Tarea 470 — el interés cobrado por la caja en los días anteriores a cada fecha.

    ``tramos`` son ``(desde, hasta, saldo, interés)`` contiguos y en orden, como los deja
    ``_devengar``; ``fechas``, ascendentes. Un tramo que contiene a la fecha cuenta hasta ella,
    con su saldo: el saldo de un tramo ya trae lo cobrado antes, así que compone igual que la caja.
    """
    out: dict[str, float] = {}
    j, acum = 0, 0.0
    for d in fechas:
        while j < len(tramos) and tramos[j][1] <= d:
            acum += tramos[j][3]
            j += 1
        parcial = 0.0
        if j < len(tramos) and tramos[j][0] < d:
            parcial = tramos[j][2] * tasa.factor(tramos[j][0], d)
        out[d] = acum + parcial
    return out


def _build_equity_curve(
    trades: list[Trade],
    initial_capital: float,
    bars_by: dict[str, list[Bar]],
) -> list[tuple[str, float]]:
    """Curva de equity diaria: cash + MTM de las posiciones abiertas.

    Se reconstruye a partir de los trades (que ya tienen entrada, salida y montos)
    marcando a mercado con los closes reales de cada ticker.
    """
    if not trades:
        return []
    dates = sorted({d for t in trades for d in (t.entry_date, t.exit_date)})
    if not dates:
        return []
    # índice de closes por ticker para el MTM
    closes: dict[str, dict[str, float]] = {}
    for t in trades:
        if t.ticker in closes:
            continue
        closes[t.ticker] = {b[0]: b[4] for b in (bars_by.get(t.ticker) or [])}

    # calendario completo entre la primera y la última fecha relevante
    cal = sorted({b0 for tk in closes for b0 in closes[tk] if dates[0] <= b0 <= dates[-1]})
    if not cal:
        cal = dates

    curve: list[tuple[str, float]] = []
    for d in cal:
        cash = initial_capital
        mtm = 0.0
        for t in trades:
            if t.entry_date > d:
                continue
            cash -= t.invested
            if t.exit_date <= d:
                cash += t.proceeds
            else:
                # posición abierta: marcar a mercado con el close del día
                px = closes.get(t.ticker, {}).get(d)
                entry_px = closes.get(t.ticker, {}).get(t.entry_date)
                if px and entry_px and entry_px > 0:
                    mtm += t.invested * (px / entry_px)
                else:
                    mtm += t.invested
        curve.append((d, cash + mtm))
    return curve


def _exposure(trades: list[Trade], curve: list[tuple[str, float]]) -> tuple[int, int]:
    """(días con al menos una posición abierta, días totales de la curva)."""
    if not curve:
        return 0, 0
    invested = 0
    for d, _ in curve:
        if any(t.entry_date <= d < t.exit_date for t in trades):
            invested += 1
    return invested, len(curve)
