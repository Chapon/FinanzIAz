"""
Config de referencia de los harness — **Tarea 27 (HARNESS-CFG)**.

Por qué existe
-------------
Los harness de la serie (T7→T13) no corren contra una cuenta —y está bien: un
backtest de 10 años no puede correr sobre una cuenta viva de 7 semanas— pero
entonces *"¿contra qué cuenta?"* se traduce en *"¿con qué config?"*, y la config
que venían usando (`max_positions=5`, 41 tickers) es la de la **cuenta 1, pausada
desde el 2026-07-01**. La cuenta viva es la **2**, que al escribirse esto (2026-08-12)
tenía 10 slots y 128 tickers; los valores de hoy son `LIVE_MAX_POSITIONS` y
`LIVE_WATCHLIST_SIZE`, que se re-verifican contra la DB (tareas 99 y 89).
Ninguno de los desvíos estaba declarado en ningún pre-registro
(`docs/deep_analysis_2026-08-12.md` §1).

Esto no invalida los veredictos publicados: las afirmaciones sobre la **señal**
(T9 AUC 0.498, T11b robustez de régimen, T12 insider en stress, T10 sizing por
nombre) no dependen de cuántos slots hay. Sí se mueven las que dependen de
**escasez de slots** — T23 (su NO-SHIP sale de la cascada de path con slots
finitos), T13(b) (su "sin población" sale de la tenencia del harness) y la 21
(el ranking decide más cuanto peor es el ratio de selección).

La T26 (STOP-CAL) sumó un **cuarto** desvío que la T27 no había nombrado: el
**precio contra el que se deciden las barreras ATR** (close diario en el harness,
intradía en el engine). A diferencia de los otros tres, éste no depende de cómo
se invoque el harness —es estructural de ``replay_cycle``— y toca a los cinco
harness de salida de la serie. Ver ``LIVE_EXIT_EVAL_DESC`` más abajo.

La 26b destapó el **quinto**, que es de otra especie: los otros cuatro son
diferencias *declarables* entre dos cosas defendibles, y éste era un **defecto**
—look-ahead en el fill de la barrera decidida al close— que dio vuelta el
hallazgo central de la T26. La Tarea 33 lo declara acá, invierte el default de
``fill_mode`` a la variante honesta y re-lee los veredictos que corrieron con el
legacy. Ver ``HARNESS_FILL_MODE`` más abajo.

La T34 destapó el **sexto**, en la otra punta del ciclo: los **gates de re-entrada**.
``portfolio_sim`` sólo rechaza un candidato si el ticker ya está abierto; el engine
vivo además bloquea el re-BUY después de un ciclo perdedor reciente (Gate 5) o
después de demasiados ciclos seguidos (Gate 5b). Medido: afecta al **21-36%** de las
entradas tomadas. **Si eso se cancela o no entre los brazos depende del eje del
harness, y no de este número** — la T34 concluyó "no se cancela" para *su* rejilla de
salida, y la Tarea 36 encontró que sobre los once publicados se cancela en dos y que
para los harness de **selección** el criterio es otro (los gates cambian *quién*
entra, que ahí es el eje). Ver ``REENTRY_GATES_READING_DESC``.

Qué provee
----------
Un solo lugar donde vive la config de la cuenta viva, para que un harness nuevo
no pueda volver a heredar en silencio la de una cuenta apagada, y un **banner**
que imprime la config usada y **nombra los desvíos** — el objetivo de la tarea no
es que todo coincida a la fuerza, sino que *coincida o que el desvío esté escrito*.

Es lógica pura (stdlib): sin red, sin DB. Los valores se refrescan con
``scripts/refresh_live_universe.py``, que sí lee la DB.

Partición pendiente (tarea 315)
-------------------------------
Este archivo mezcla cinco cosas y concentra el mayor churn del repo
(``docs/revision_arquitectura_2026-10-05.md`` [R-3]). Decisión de Chapa del
2026-10-07: no se parte por deporte, pero **la próxima tarea que lo toque por
otro motivo separa los guards de artefactos** (``cohort_*``, ``announce_*``,
``mixed_scale_*``, ``signal_store_*``) a su propio módulo, reexportándolos desde
acá para no romper a quien los importa. Julio dijo lo mismo sin dejarlo escrito
donde se lee, y se tocó 64 veces sin hacerlo.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import socket
import statistics
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple, TextIO

# Raíz del repo — para resolver los archivos de universo, que se declaran
# relativos a ella (`data/harness_universe_*.txt`).
_REPO_ROOT = Path(__file__).resolve().parent.parent

# ── Cuenta viva (verificado 2026-08-12 contra paper_accounts) ────────────────
LIVE_ACCOUNT_ID = 2
LIVE_ACCOUNT_NAME = "Sim Segundo"
LIVE_MAX_POSITIONS = 10
LIVE_MODE = "auto"
LIVE_ALLOCATION_MODE = "equal_weight"
# Tamaño de la watchlist de la cuenta viva. Es un número **declarado**, no
# derivado: `deviations()` es pura y la watchlist vive en la DB, así que leerla acá
# sería meterle I/O a una función que hoy no lo tiene. Lo que lo sostiene es un
# test que lo **re-verifica contra la DB** cuando hay DB
# (`tests/test_watchlist_size_t89.py`), en vez de que envejezca solo — que es lo
# que pasaba: era un entero hardcodeado que nada re-chequeaba (tarea 89).
# Bajó de 128 a 127 el 2026-09-10: se le sacó **AVB** por decisión de Chapa al cerrar la
# tarea 156 — Yahoo corrompió su registro y su frame quedó en 27 barras, así que era un
# miembro que no podía producir ni una entrada.
LIVE_WATCHLIST_SIZE = 127

# ── Política de SALIDA de la cuenta viva — Tarea 92 (EXITPOL-HARNESS) ────────
#
# Vive acá y no duplicada en cada runner por el mismo motivo que los slots y el
# universo: hasta la 92 estaba repartida en constantes por script —`LIVE_STOP`,
# `LIVE_TRAIL`, `LIVE_MULT`, `NO_STOP`— en **cinco** archivos, y cuando Chapa
# cambió la política en vivo el **2026-08-27** ninguna se enteró. Peor:
# `run_stop_value_t37.py:116` define `LIVE_STOP, LIVE_TRAIL = 2.0, 2.0`, o sea que
# **la constante que se llama "LIVE" quedó falsa el mismo día que esa tarea
# shipeó**.
#
# El costo de que nadie lo declarara está medido por el propio proyecto
# (`docs/stop_value_t37_2026-08-27.md` §2): el default del harness —stop 2.0,
# trail 2.0— da **2,01%** de CAGR y lo vivo —stop OFF, trail 2.0— da **9,17%**.
# **7,16 pp**, más que el look-ahead del fill (5,01 pp) que se ganó la tarea 33.
#
# Verificado contra `~/.finanzias/settings.json` el 2026-09-02, con el rastro del
# flip en `backups/settings_pre_soff_t2.0_20260827_195731.json`, que difiere de la
# config actual **exactamente** en estas dos claves.
LIVE_HARD_STOP_ENABLED = False  # `atr_hard_stop_enabled` — apagado desde 2026-08-27
LIVE_STOP_MULT = 2.0  # `atr_stop_mult` (el valor sigue, pero el stop está apagado)
LIVE_TRAIL_MULT = 2.0  # `atr_trail_mult` — el candidato `soff_t2.0` de la tarea 37

# El MASTER SWITCH de las tres de arriba — Tarea 132 (STOPSW-ESPEJO).
#
# `engine.py:491` y `:604` chequean `atr_stops_enabled` **antes que todo lo demás**
# ("Tarea 55 — el MASTER SWITCH primero"), así que con esto en `False` las tres
# constantes anteriores no significan nada: la cuenta no tendría barreras ATR **en
# absoluto**. Era el único de la política de salida sin espejo, y su ausencia es el
# modo de falla que la T92 existe para prevenir: `deviations()` seguiría declarando
# *«stop duro APAGADO / trailing 2.0×ATR en la cuenta 2»* —o sea el desvío **al
# revés**— sobre una cuenta que no corre ninguna de las dos cosas.
#
# Hoy está en `True`, así que los tres espejos de arriba significan lo que dicen.
# Verificado contra `~/.finanzias/settings.json` (default del schema: `False`).
LIVE_ATR_STOPS_ENABLED = True

# El harness no tiene un flag para apagar el stop duro: lo expresa con un múltiplo
# que nunca dispara. `paper_trading/gates.py:113-117` documenta que las dos formas
# son "equivalentes dígito por dígito", y esta constante es la que hace que la
# comparación de `deviations()` pueda cruzarlas.
NO_STOP_MULT = 1e9

# ── Sizing y gates vivos que el harness NO modela — Tareas 94, 95 y 96 ───────
#
# Las tres son perillas **encendidas en la cuenta 2** que ningún runner modela.
# Hasta la auditoría `desvios` del 2026-09-02 la declaración dependía de que el
# autor del pre-registro se acordara de escribirla a mano: el escalado por régimen
# aparecía en **14** pre-registros y el blackout de earnings en **7**, y el overlay
# de volatilidad **en ninguno**. Y el pre-registro más nuevo (T51) dejó de
# enumerarlos y delegó en esta función — o sea que **lo que acá no se diga, no lo
# dice nadie**.
#
# Verificadas contra `~/.finanzias/settings.json` el 2026-09-02.

# Costos del vivo — Tarea 468 (COSTOS-DEL-HARNESS).
#
# `CostModel()` cobra 0,10% de comisión + 0,05% de slippage por lado y su docstring decía «espejo
# de la cuenta viva»; la auditoría del 2026-09-02 (§5, P1) lo dio por «coinciden exacto». **No
# coinciden:** desde el 2026-05-18 (`e2d7e93`) el motor cobra con
# `paper_trading.costs.get_active_commission_model()`, que por default es **IBKR Pro Tiered**: por
# acción, con mínimo de $0,35 y tasas regulatorias en la venta. El `commission = 0.001` de la cuenta
# es el modelo *legacy* y no se usa. Sobre las 238 órdenes filled de la cuenta 2 (2026-06-20 →
# 2026-11-23) ese modelo reproduce cada comisión exacta, y el porcentaje efectivo da **0,0118%** en
# compras y **0,0145%** en ventas. El slippage es el `acct.slippage` de la cuenta, 0,05%. El harness
# trabaja con un porcentaje fijo, así que usa el medio de los dos lados: con posiciones de $500 a
# $6.000; con más capital el porcentaje efectivo bajaría (el mínimo pesa menos).
#
# Cuánto importa: con ~26× el capital por año de rotación, la estrategia sin régimen da 8,78% al
# 0,15% y 13,72% a este costo (`docs/costos_t468_2026-11-25.md`). Un costo inflado le resta casi
# nada al pasivo y favorece siempre al brazo que opera menos.
# El plan que hace válidas las constantes de abajo: si cambia (`fixed` o `legacy`), la comisión
# del vivo cambia y estas quedan viejas. Es espejo del settings, así que el guard de la 130 lo acusa.
LIVE_IBKR_COMMISSION_PLAN = "tiered"  # `ibkr_commission_plan`
LIVE_COSTS_MEASURED_ON = "2026-11-24"
LIVE_COMMISSION_BUY_PCT = 0.000118
LIVE_COMMISSION_SELL_PCT = 0.000145
LIVE_COMMISSION_PCT = 0.00013  # el medio de los dos lados, redondeado
LIVE_SLIPPAGE_PCT = 0.0005  # `acct.slippage` de la cuenta 2
LIVE_COST_PER_SIDE = LIVE_COMMISSION_PCT + LIVE_SLIPPAGE_PCT
# El de `CostModel()`, con el que corrió todo lo publicado hasta la 468. Literal y no importado:
# `analysis.scaleout_replay` importa de este módulo. Un test lo ata a los defaults de `CostModel`.
HARNESS_DEFAULT_COST_PER_SIDE = 0.0015


def live_cost_model():
    """El ``CostModel`` del vivo (tarea 468): comisión media IBKR Tiered medida + slippage."""
    from analysis.scaleout_replay import CostModel

    return CostModel(commission=LIVE_COMMISSION_PCT, slippage=LIVE_SLIPPAGE_PCT)


# Tarea 469 — los nombres de `--costo` de los runners que se releen con el costo del vivo.
COSTO_HARNESS = "harness"
COSTO_VIVO = "vivo"
COSTOS_DEL_RUNNER = (COSTO_HARNESS, COSTO_VIVO)


def costo_del_runner(nombre: str):
    """Tarea 469 — el ``CostModel`` de un runner por nombre: ``"harness"`` ⇒ ``CostModel()``, el de
    todo lo publicado; ``"vivo"`` ⇒ ``live_cost_model()``. Un nombre desconocido es un error: un
    typo que cayera al del harness publicaría una re-lectura que no lo es."""
    if nombre == COSTO_VIVO:
        return live_cost_model()
    if nombre == COSTO_HARNESS:
        from analysis.scaleout_replay import CostModel

        return CostModel()
    raise ValueError(f"costo desconocido: {nombre!r} (esperado uno de {COSTOS_DEL_RUNNER})")


# Tarea 471 — el texto del desvío `lugar_del_bloqueado`. El precio depende del orden de los
# candidatos del día, y el del harness (alfabético) no es el del vivo: la tarea 473.
LUGAR_DEL_BLOQUEADO_DESC = (
    "El pick que frena un gate de compra le deja el lugar al siguiente candidato, y en vivo no: el "
    "motor corta los candidatos a los lugares libres antes de correr los gates, y el frenado se queda "
    "con su lugar ese scan (tarea 471). Con el orden alfabético del harness, la regla del vivo cuesta "
    "−1.29pp de CAGR y baja la caída 9.4pp con los gates 5 y 5b (10 slots, 126 tickers, ~0.063% por "
    "lado, 2026-11-25); con el orden del vivo y el Gate 6 suma +1.44pp (10 slots, 126 tickers): el "
    "signo depende del orden, que es la tarea 473. Se modela con "
    "`simulate_portfolio(lugar_del_bloqueado=True)` y `announce(models_lugar_del_bloqueado=True)`"
)


# Tarea 473 — el texto del desvío `orden_del_dia`.
ORDEN_DEL_DIA_DESC = (
    "El harness ordena los candidatos de cada día alfabéticamente (`simulate_portfolio` sin "
    "`rank_score`) y el vivo por `ml_probability` (`_default_strength`): con ~56 candidatos por día "
    "para 10 lugares, el orden decide quién entra (tarea 473). Con la config de la cuenta, su salida, "
    "su sizing y su costo, sin régimen (10 slots, 126 tickers, ~0.063% por lado, 2026-11-25), el orden "
    "del vivo da 9.75% de CAGR contra 13.72% del alfabético, −3.97pp, y 8.8pp más de caída; y en la "
    "471 un Δ entre brazos cambió de signo con el orden. Se modela con "
    "`rank_score=orden_del_vivo(score_by)` (`analysis.orden_del_dia`, con el store de "
    "`load_bars_signals_scores`) y `announce(orden_del_vivo=True)`"
)


def costos_desc(costo_por_lado: float) -> str:
    """El texto del desvío ``costos``: cuánto cobra el runner contra lo que paga el vivo."""
    return (
        f"El harness cobra {100 * costo_por_lado:.3f}% por lado y el vivo ~{100 * LIVE_COST_PER_SIDE:.3f}% "
        f"(IBKR Pro Tiered + slippage de la cuenta, medido el {LIVE_COSTS_MEASURED_ON} sobre sus "
        f"órdenes; tarea 468). Con la rotación de la estrategia (~26× el capital por año), en el marco "
        f"de la cuenta (10 slots, 126 tickers, salida viva, tajada por día) la estrategia sin régimen "
        f"da 8.78% de CAGR al 0.150% y 13.72% al costo del vivo, ~4.9pp por año (con el orden alfabético de "
        f"los candidatos; con el del vivo, 9.75%: tarea 473), y un costo más alto "
        f"que el vivo favorece al brazo que opera menos y al pasivo. Se corrige con "
        f"`costs=live_cost_model()` y `announce(costo_por_lado=LIVE_COST_PER_SIDE)`"
    )


# Overlay de σ de cartera (tarea 94). `strategies.py:525` lo aplica a **todas** las
# BUY nuevas. Es el que más muerde: **dispara todos los días** (medido en el log:
# `σ=15.8% > target 12.0% … ×0.76`, y `σ=37.2% … ×0.32`). Desde la **457** se modela con
# `simulate_portfolio(vol_overlay=analysis.overlay_sim.OverlayDeVolatilidad(bars_by))` y
# `announce(models_vol_overlay=True)`; su precio va en el texto del desvío.
LIVE_VOL_OVERLAY_ENABLED = True
LIVE_VOL_TARGET_ANNUAL = 0.12

# Escalado por régimen R2b (tarea 95). En risk-off las BUY entran a un cuarto del
# tamaño. **En vivo disparó por primera vez el 2026-11-20** —hasta ahí, 0 de 80 BUY
# filled al 2026-09-27 (tarea 233)—, y el **15,96%** de las ruedas de la ventana del
# harness son risk-off, así que muerde en backtest también. **El conteo no va en el
# texto (tarea 459):** «0 de 80» quedó vencido el día que disparó, y un número que se
# escribe a mano se vence. Las órdenes escaladas llevan `risk-off ×` en la razón
# (`paper_trading/strategies.py`), así que se cuentan en la DB:
# `SELECT count(*) FROM paper_orders WHERE account_id = 2 AND side = 'BUY' AND
# status = 'filled' AND reason LIKE '%risk-off ×%'` (11 de 124 al 2026-11-24).
#
# **El precio que se cita tiene que ser el de la política de salida viva (tarea 459).**
# La T121 de abajo corrió con `AtrParams()` por defecto (`run_sizing_exposure_t10_t20.py`),
# o sea con el stop duro **prendido** a 2×ATR: la salida anterior al 2026-08-27. Con la
# salida viva (stop duro apagado, trailing 2.0×ATR, 10 slots, 126 tickers, gates
# modelados) la 456 midió, descriptivo, **8,78% → 7,32% de CAGR (−1,46 pp), Sharpe 0,55 →
# 0,52, caída 28,4% → 22,9% (−5,5 pp)** (`docs/activo_pasivo_t456_2026-11-23.md` §1):
# entre cuatro y cinco veces los 0,29–0,34 pp con que se declaró la preferencia de la 124.
#
# **Y también el del sizing vivo (tarea 464).** La 456 dimensionó en secuencial: cada compra
# recibe `cash / free_slots` sobre la caja que dejó la anterior, así que lo que una compra
# escalada no gasta agranda a la siguiente del mismo día (193 de las 456 escaladas no eran la
# primera de su día). El vivo les da a todas la misma tajada. Con `tajada_del_dia=True` el
# precio es **8,78% → 6,41% (−2,38 pp), Sharpe 0,55 → 0,47, caída 28,4% → 25,5% (−2,9 pp)**, y
# la misma caída con caja constante rinde **+1,52 pp** más (`docs/tajada_t464_2026-11-24.md`).
#
# **Y el del costo vivo (tarea 468).** Lo de arriba es al 0,15% por lado de `CostModel()`. Con el
# ~0,063% que paga la cuenta, el precio es **13,72% → 11,35% (−2,37 pp), Sharpe 0,79 → 0,77, caída
# 29,5% → 21,4% (−8,1 pp)**, y el escalado rinde **+1,60 pp** más que la caja constante a la misma
# caída: la conclusión de la 464 se da vuelta (`docs/costos_t468_2026-11-25.md`).
# Lo de abajo queda como historia, con su marco.
#
# **El factor vivo bajó de 0.50 a 0.25 el 2026-09-07 (tarea 115, decisión de
# Chapa)**, así que el número de la T20 que este comentario citaba (+0,59 pp de
# CAGR, maxDD 21,6% → 19,1%) era el de `f050` y ya no describe lo que corre.
# Re-medido el 2026-09-07 con los gates modelados, **en dos marcos que dan cosas distintas**
# (tarea 242 — este comentario decía *«sobre la muestra viva del harness»* y era el marco
# publicado de la T20, no el de la cuenta):
# - **5 slots, 41 tickers** (T115, Corrida A): ΔCAGR **+0,93 pp**, ΔSharpe +0,15, maxDD 25,0% →
#   20,5% (`docs/t20_killgate_t115_2026-09-07.md` §1).
# - **10 slots, 127 tickers** —la config de la cuenta— con los gates modelados (T121, corrida
#   **VÁLIDA**): ΔCAGR **−0,34 pp** (−0,47 sin gates), ΔSharpe −0,00, maxDD 33,7% → 28,9%. **No
#   cumple** el criterio de la T20: sólo pasa el de drawdown (`docs/f025_validar_t121_2026-09-07.md`).
#   **Con el stop duro prendido** (tarea 459): es el marco de la cuenta en slots y tickers, no
#   en la política de salida.
# Lo que coincide es el alivio de drawdown. El banner cita los cinco, cada uno con su marco, y el
# de la cuenta es el de la 468 (la 464 tenía el costo del harness, y la 456 además el sizing secuencial).
# Penalidad de volatilidad en la SELECCION (tarea 42). `compute_signal_probability`
# le resta al score `risk_score x coef`. Se espeja aca —igual que el overlay y el
# escalado— para que el harness de la T21 deje de duplicar el literal: lo tenia
# hardcodeado con un comentario `# ml_signals.py:1147` que ya no apuntaba a ningun
# lado. Un cambio del valor vivo ahora rompe el test de constantes en vez de
# desincronizarse en silencio.
# ── La config de MODELO bajo la que corre todo lo que produce artefactos ─────
#
# **Tarea 181.** Los tres documentos de referencia del proyecto decían que un mecanismo
# llamado ``kill_only`` **forzaba** estos toggles y **pisaba** los defaults del `SCHEMA`.
# No existe tal mecanismo: `analysis/technical._toggle` los lee con ``default=True`` y
# estaban OFF **únicamente** porque una clave escrita a mano en `~/.finanzias/settings.json`
# —un archivo **fuera del repo**— lo decía.
#
# Eso importa por un camino concreto y medido: `scripts/precompute_pit_signals.py` llama a
# ``analyze()``, y su salida —el store PIT— es el **sustrato de todos los runners modernos**
# (los que no llaman a ``analyze`` porque leen señales precomputadas). El store es
# **regenerable y gitignoreado**, y se recomputó dos veces en la semana del 2026-09-09. En
# cualquier máquina sin ese archivo habría salido con hmm y stacking **ON** — señales
# silenciosamente distintas, y cada runner midiendo otra cosa sin que ningún control lo
# notara.
#
# Estos valores son los de la config viva, o sea que fijarlos **no cambia nada** en la
# máquina de Chapa: lo que cambia es que dejan de depender de un archivo que no está
# versionado. Se aplican con ``settings.set_ephemeral`` (memoria, sin escribir el archivo).
HARNESS_MODEL_TOGGLES: dict[str, bool] = {
    "hmm_enabled": False,
    "stacking_enabled": False,
    "xgb_signal_enabled": True,
}


def apply_model_toggles() -> dict[str, bool]:
    """Fija la config de modelo de ``HARNESS_MODEL_TOGGLES`` **en memoria** y la devuelve.

    La devuelve para que quien produce un artefacto pueda **estamparla** adentro: un store
    computado bajo otra config deja de ser indistinguible de uno correcto.
    """
    from config.settings_manager import settings

    for clave, valor in HARNESS_MODEL_TOGGLES.items():
        settings.set_ephemeral(clave, valor)
    return dict(HARNESS_MODEL_TOGGLES)


LIVE_VOL_PENALTY_COEF = 0.08

LIVE_REGIME_SCALE_ENABLED = True
LIVE_REGIME_SCALE_FACTOR = 0.25

# Blackout de earnings, Gate 6 (tarea 96). Bloquea **BUY** con earnings dentro de
# ±N días. **No se puede modelar con los datos que hay**: no existen fechas de
# earnings point-in-time a 10 años (`earnings_cache` arranca el 2026-06-26). Por
# eso se declara en vez de modelarse. Población medida sobre los round-trips
# reales: **15,8%** son near-earnings (`docs/earnings_blackout_replay_2026-06-25.md`).
LIVE_EARNINGS_BLACKOUT_DAYS = 2

# Screen de universo E1b, Gate de entrada — Tarea 131 (SCREEN-DESVIO).
#
# `paper_universe_screen_enabled` está en `True` **desde el 2026-09-07**, y
# `strategies.py:290` (`_screen_out_candidate`) dropea **candidatos de BUY** — todos
# los del universo, no sólo los de afuera de la watchlist. Ningún runner lo modela y
# hasta acá nada lo declaraba: buscar `screen|E1b|fundamental` en este archivo, en
# `portfolio_sim.py` y en `scaleout_replay.py` daba **vacío**.
#
# **El desvío de `n_tickers` NO lo cubre:** ése compara *tamaños* de universo; el
# screen es un drop **dinámico por scan**. Y que hoy sea inerte no lo salva — el
# estándar del propio repo declara igual el escalado por régimen con *«0 de 62 BUY
# vivas lo dispararon»*. Medido por la tarea 129 el 2026-09-09: sobre los 128 del
# universo vivo el screen **no excluye a nadie**, así que hoy la brecha es de cero.
LIVE_UNIVERSE_SCREEN_ENABLED = True
# Sus dos patas — Tarea 233. El texto del desvío decía *«dropea por ADV$/fragilidad
# fundamental»* con el piso de ADV$ en **0**, que en `UniverseThresholds` es *«0
# disables the liquidity leg»*: el texto lo respaldaba el código y lo desmentía el
# valor vivo de una sub-perilla. Ahora el texto se deriva de estos dos espejos, que
# `tests/test_espejos_vivos_t130.py` compara contra el settings vivo.
LIVE_UNIVERSE_MIN_ADV_DOLLARS = 0.0
LIVE_UNIVERSE_FUNDAMENTALS_ENABLED = True


def universe_screen_patas() -> tuple[str, ...]:
    """Las patas del screen E1b que corren en vivo, según los espejos.

    Mismas condiciones que ``paper_trading.universe.screen_candidate``: la de liquidez
    sólo con un piso ``> 0``, la fundamental sólo con su master switch.
    """
    patas = []
    if LIVE_UNIVERSE_MIN_ADV_DOLLARS > 0:
        patas.append(f"ADV$ por debajo de {LIVE_UNIVERSE_MIN_ADV_DOLLARS:,.0f} USD")
    if LIVE_UNIVERSE_FUNDAMENTALS_ENABLED:
        patas.append("fragilidad fundamental (EDGAR: pérdidas sostenidas y casi sin revenue)")
    return tuple(patas)


def universe_screen_desc() -> str:
    """El texto de la clave ``universe_screen``, derivado de las patas vivas (tarea 233)."""
    patas = universe_screen_patas()
    if patas:
        que = "en vivo dropea candidatos de BUY por " + " o por ".join(patas)
        if len(patas) == 1:
            que += " (la única pata encendida)"
        que += " antes de que el motor los mire, y el harness entra en todos"
    else:
        que = "en vivo está encendido con sus dos patas apagadas, así que no dropea a nadie"
    return (
        f"NO se modela el screen de universo E1b (encendido en vivo el 2026-09-07): {que}. "
        "Es un drop DINÁMICO "
        "por scan, así que el desvío de tamaño del universo no lo cubre. Medido sobre los "
        "128 del universo vivo (T129, 2026-09-09): hoy no excluye a nadie, así que la "
        "brecha es de CERO — pero eso depende de los datos de EDGAR, no del código"
    )


# Cap de liquidez por ADV, Gate 3b — Tarea 184 (ADVCAP-SIN-DECLARAR).
#
# `paper_adv_cap_pct` está en **0.05** en la cuenta viva desde el 2026-06-09 (T7.1, por
# el caso MLTX) contra un default de **0.0** en el schema, y `engine.py` trima cada BUY
# a ese porcentaje del ADV$ reciente. **Ningún runner lo modela** —`portfolio_sim` no
# mira volumen— y hasta acá no tenía espejo ni desvío: lo encontró el barrido de la 185.
#
# **Se declara y no se modela porque hoy es inerte por más de un orden de magnitud, en
# los dos lados — y eso depende de la muestra, no del código.** Medido el 2026-09-12
# sobre el universo de referencia (126 tickers, frames `10y` al 2026-09-09): el ADV$ de
# 20 ruedas más bajo de **toda** la ventana es de OKE el 2016-10-28, así que el cap
# recién muerde una entrada más grande que 5% de eso. Contra el capital default de los
# runners ($50k) es una sola entrada de decenas de veces el capital **entero**. En vivo
# (~$5.150 por BUY: $51.499 y 10 slots, 2026-09-11) mordería con ADV$ < ~$103k. Deja de
# ser inerte si entra un ilíquido —que es para lo que se prendió— o si un runner corre
# con `--capital` del orden de los millones. El número lo re-verifica
# `tests/test_advcap_declarado_t184.py` contra los frames, en la dirección que importa:
# que la declaración nunca prometa más margen que el medido.
LIVE_ADV_CAP_PCT = 0.05
ADV_CAP_MIN_ADV_DOLLARS = 38_574_789  # OKE, 2016-10-28 — medido 2026-09-12 (T184)
ADV_CAP_MIN_ADV_TICKER = "OKE"
ADV_CAP_MIN_ADV_DATE = "2016-10-28"
ADV_CAP_MEASURED_ON = "2026-09-12"
ADV_CAP_DEFAULT_CAPITAL = 50_000.0  # el default de `simulate_portfolio` y de `--capital` en los runners

# Segunda opinión de precio — Tarea 231 (espejo puesto ANTES de que se prenda).
#
# `price_second_opinion_enabled` se lee en `data/yahoo_finance.py`, fuera de los cinco
# archivos que barría el guard de la 185, así que no tenía espejo, ni clasificación, ni
# desvío. Hoy está **OFF**, pero prenderla figura en *Acciones manuales pendientes*, y con
# ON el motor gana una conducta que el harness no tiene (tareas 200/201): cuando Yahoo
# trae un precio fuera de banda y una fuente independiente avala el cierre guardado, el
# scan **no compra** ese nombre y **encola** la venta por señal para aprobación manual —
# también en cuentas `auto`—; si nadie avala a nadie, el ticker queda sin precio ese scan.
# El harness corre sobre artefactos sin cotizaciones en disputa, así que entra y sale como
# si nada. Prenderla es una edición de `settings.json`, sin commit: el espejo hace que esa
# edición ponga rojo el guard de la 130, y al moverlo aparece la clave `second_opinion`.
LIVE_PRICE_SECOND_OPINION_ENABLED = False


# ── Dividendos: el harness los cobra, el motor vivo no (tarea 220 → 221) ─────
#
# `data/yahoo_finance.py` baja TODO con `auto_adjust=True` (`:1805`, `:1867`), asi que
# cada barra cacheada es una serie **total-return**: los dividendos ya estan
# reinvertidos en el precio y todo lo que el harness simula los cobra implicitamente.
# Hasta el 2026-09-25 `paper_trading/` **no los mencionaba en ninguna linea**: la cuenta
# pasaba por el ex-date, veia caer el precio y NO recibia el efectivo. La tarea **222** lo
# cerro — el motor acredita el efectivo a la CAJA al ex-date (`paper_trading/dividends.py`)
# — asi que el desvio dejo de ser "uno cobra y el otro no" y paso a ser "los dos cobran,
# uno REINVIERTE": `auto_adjust=True` reinvierte el dividendo en el precio y la caja
# acreditada queda quieta hasta la compra siguiente. Sobre la cuenta 2 eso vale ~$2,77 de
# los $322,77, o sea el 0,9%. **El numero de abajo sigue siendo el que hay que usar para
# leer cualquier veredicto publicado antes de esa fecha**, que es por lo que no se borra.
# **Pero la 222 no cobro nunca (tarea 350):** su ventana `(ultimo scan, hoy]` llegaba antes
# que el ex-date, que Yahoo publica dias tarde, y el ledger quedo con 0 filas. Desde la 350
# el credito se decide contra el ledger con un piso fijo, y lo devengado entre las dos
# ($93,96, DHR/BMY/GE) se acredita en el primer scan; entre el 2026-09-25 y la 350 el desvio
# fue el total, no el 0,9%.
#
# Medido el 2026-09-21 sobre las tenencias REALES de la cuenta 2 (bajando el calendario
# de dividendos de cada ticker y contando solo los ex-dates dentro de cada periodo de
# tenencia). Los dos tickers sin historial —AMD y WBD— no pagan, asi que no esta
# subestimado.
DIVIDENDOS_NO_COBRADOS_USD = 322.77
DIVIDENDOS_N_TENENCIAS = 79
DIVIDENDOS_N_TICKERS = 54
DIVIDENDOS_VENTANA_MESES = 3.05
DIVIDENDOS_CAPITAL = 50_000.0  # capital inicial de la cuenta 2
DIVIDENDOS_PNL_REALIZADO_USD = 521.38  # P&L neto realizado de la cuenta en la MISMA ventana
DIVIDENDOS_MEDIDO_EL = "2026-09-21"

# Config de la cuenta 1 (pausada), que es la que heredaron T7→T13.
# `LEGACY_MAX_POSITIONS` es un **parámetro** y lo leen cuatro runners. `LEGACY_ACCOUNT_ID`
# es **documentación**: registra de qué cuenta salió esa config congelada, y no lo lee
# nadie porque los runners de esa familia corren sobre el cohorte, no sobre una cuenta —
# no hay dónde cablearlo. Queda declarado como tal en el guard de la tarea 229, que
# acusa a toda constante `*ACCOUNT_ID` que nadie use; sin la declaración, esta línea
# sería indistinguible del defecto de la 228 (una constante muerta que aparenta mandar).
LEGACY_MAX_POSITIONS = 5
LEGACY_ACCOUNT_ID = 1

# Universo de referencia para harness nuevos: la watchlist de la cuenta viva
# recortada a los tickers con artefacto PIT. **Cuántos quedan y cuáles faltan lo dice el
# header del propio archivo**, que escribe `scripts/refresh_live_universe.py` al
# regenerarlo, y `tests/test_univcount_t178.py` lo deriva. Acá decía *«(127/128; falta
# ASML)»*: era exacto el 2026-09-08 y lo rompió la 156 al sacar AVB — un conteo escrito a
# mano en un comentario caduca solo (tarea 178).
#
# **Las tres poblaciones se nombran ACÁ, y los scripts las referencian por SÍMBOLO**
# (tarea 158). Hasta el 2026-09-10 cada runner repetía el literal
# ``"data/harness_universe_41_10y.txt"`` en su propio ``DEFAULT_UNIVERSE``, y eso hacía
# **indistinguibles** dos cosas opuestas: el cohorte legacy **congelado a propósito**
# (T7→T13, T23, R2, walkforward — los mismos que corren con ``LEGACY_MAX_POSITIONS`` y
# ``LEGACY_FILL_MODE``) y un default que **quedó viejo**. El del productor del store PIT
# era el segundo caso y pasó meses invisible justamente porque se veía igual que los
# nueve legítimos. Referenciar el símbolo vuelve la intención legible y deja al guard
# de `tests/test_pituniv_default_t158.py` decidir por predicado en vez de por lista.
LIVE_UNIVERSE_FILE = "data/harness_universe_live_acct2.txt"
LEGACY_UNIVERSE_FILE = "data/harness_universe_41_10y.txt"
# El universo del T12 (clusters de insiders): la señal necesitaba la sección cruzada
# ancha del S&P 500, no la watchlist. Es población **de su veredicto publicado**, igual
# que el legacy de 41 — no un default que se pueda actualizar sin re-correr nada.
SP500_UNIVERSE_FILE = "data/sp500_universe.txt"

# ── Ventana de `analyze()` — el desvío que NO se corrige acá ─────────────────
# El engine vivo le pasa a ``analyze()`` una ventana **fija** de 2 años
# (``paper_history_period="2y"`` ⇒ ~504 barras). Los artefactos de
# ``data/pit_signals/`` se generaron con ventana **expandida** (250 → ~2.514
# barras). No es el mismo generador de señal: cambian el train set del XGBoost,
# el fit de GARCH, el detector de régimen y el warm-up de SMA200.
#
# Regenerar los artefactos cuesta horas (la corrida de T12 fueron 10,76 h) y
# **cuál de las dos ventanas produce mejor señal es una pregunta aparte**, con su
# propio pre-registro. Acá sólo se declara el desvío para que ningún
# pre-registro futuro lo herede sin saberlo.
LIVE_HISTORY_BARS = 504
PIT_WINDOW_DESC = "expandida (250 → ~2.514 barras)"

# ── La ENTRADA: barra parcial en sesión vs close — tarea 293 ─────────────────
# El harness decide y entra al close de la barra con señal BUY; el scan vivo corre en
# sesión, decide con la barra del día todavía abierta y llena a ese precio. No estaba
# declarado (``docs/auditoria_tanda_2026-10-03.md`` [C-2]). Medido sobre los BUY reales
# de la cuenta con ``scripts/measure_entrada_intradia_t293.py``; el detalle y el
# kill-criteria, en ``docs/entrada_intradia_t293_2026-10-03.md``.
ENTRADA_INTRADIA_DESC = (
    "entrada al close de la barra con señal vs en sesión, con la barra del día abierta, en vivo. "
    "Medido el 2026-10-03 sobre 64 BUY en sesión de la cuenta 2 (tarea 293): la señal "
    "sigue siendo BUY con la barra completa en 63 de 64 (IC95 de las que no: 0,3–8,3%), y "
    "el fill queda a −0,002% del close crudo en promedio (IC95 por día −0,26% a +0,32%; "
    "|desvío| medio 0,64%): ruido simétrico, sin sesgo detectable"
)

# ── Fills con el mercado cerrado — tarea 292 ──────────────────────────────────
# ``paper_enforce_market_hours`` está en ``False`` en vivo **a propósito** (decisión de
# Chapa, 2026-10-03): es lo que le permite llenar al cron diario de las 16:05 ET, que con
# el default ``True`` no llenaría nunca. Con ``False`` el scan llena también de noche, en
# fin de semana y en feriados, al último cierre regular. Era la perilla que la 185
# clasificaba *«no modelable»*, y es al revés: el harness modela justamente esto (decide
# al close y llena al close). Lo que el harness no tiene es la información posterior al
# cierre con la que decide un scan fuera de sesión; la 292 midió si eso da ventaja.
LIVE_ENFORCE_MARKET_HOURS = False
FUERA_DE_SESION_DESC = (
    "en vivo el scan también llena con el mercado CERRADO (`paper_enforce_market_hours` en "
    "False, deliberado: es lo que deja llenar al cron de las 16:05 ET), al último cierre "
    "regular, pero decidiendo con información posterior a ese cierre; el harness decide y "
    "llena al close sin ella. Medido el 2026-10-03 (tarea 292) sobre 56 fills por señal fuera "
    "de sesión de las dos cuentas: gap con signo hasta la apertura siguiente −0,16% en "
    "promedio (IC95 por día −0,62% a +0,26%): no se detecta ventaja, y la muestra no descarta "
    "una de hasta +0,26%"
)

# ── Precio de evaluación de las barreras — el desvío que destapó la T26 ──────
# ``scaleout_replay.replay_cycle`` decide **toda** salida ATR contra el **close
# diario** (``atr_exit(current_price=close_i, …)``): una barra cuyo *mínimo*
# perforó el nivel pero cuyo *close* se recuperó **no dispara**. El engine vivo
# decide contra el **precio corriente intradía** (``get_bulk_prices`` =
# *"current prices"*, ``engine.py:627``) en cada scan (~15 min), así que esa
# misma barra **sí** sale.
#
# Afecta a los CINCO harness de salida de la serie (T7, T23, T13, T21, T26),
# porque todos corren sobre ``replay_cycle``. No invalida sus veredictos —igual
# que los slots de la T27— pero **sesga de forma asimétrica según la barrera**:
# el harness sub-dispara siempre, y el sesgo crece cuanto más ajustado el
# múltiplo. En el stop eso hace que mida un stop *confirmado al close*, más
# benigno que el vivo; en el take-profit implica que la T23 pudo haber
# **subestimado** el beneficio de aflojar el TP.
#
# La 26b lo **cuantificó** en el múltiplo vivo y a 10 slots: el modo ``close``
# mide **+3.39 pp de CAGR por encima** de la regla que el engine ejecuta.
# Ninguno de los dos modos ES producción: ``close`` es la cota **inferior** de
# frecuencia de disparo y ``touch`` la **superior**. Los días con la app abierta el
# engine samplea c/15 min y queda entre las dos, más cerca de ``touch``; **los días sin
# scan no evalúa nada, ni al close, y queda por DEBAJO de la cota inferior** (tarea 265:
# esto decía sólo lo primero, medido por la perilla y no por lo que corrió).
#
# El intervalo del scan era un literal adentro de este texto —una copia de
# `paper_scan_interval_minutes` sin espejo— y ahora sale del espejo (tarea 231).
LIVE_SCAN_INTERVAL_MINUTES = 15


def cobertura_de_scan(
    snapshots_utc: list,
    desde,
    hasta,
    feriados: set | frozenset = frozenset(),
    *,
    sin_evaluar: Iterable = (),
) -> dict:
    """Cuántos días hábiles de ``[desde, hasta]`` tuvieron scan, desde el REGISTRO (tarea 265).

    ``snapshots_utc`` son los ``snapshot_at`` de ``paper_equity_snapshots`` (UTC naive): un
    snapshot es un ``run_scan`` **completado** (``engine.py``, ``record_equity_snapshot``).
    Devuelve ``{"habiles", "sin_scan", "sin_scan_en_sesion"}``; *en sesión* es un scan entre
    las 9:30 y las 16:00 de Nueva York, que es cuando se evalúan las barreras intradía.

    Existe porque el texto de ``barrier_eval`` afirmaba la frecuencia por la **perilla**
    (``paper_scan_interval_minutes``) y no por lo que **corrió**: con la app cerrada no hay
    scan, y entre julio y octubre de 2026 eso fue ~1 de cada 3 días hábiles. Pura: los
    feriados se pasan (este módulo no tiene calendario, a propósito).

    ``sin_evaluar`` (tarea 376): los ``snapshot_at`` de scans que dejaron posiciones **sin
    precio**, que corrieron pero no evaluaron sus barreras. Cuentan para ``sin_scan`` y no
    para ``sin_scan_en_sesion``: un día cuyo único scan en sesión fue así no evaluó nada.
    Los lee :func:`snapshots_de_scan`.
    """
    from datetime import date, datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    con_scan: set = set()
    en_sesion: set = set()

    def _local(ts):
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts[:26])
        return ts.replace(tzinfo=timezone.utc).astimezone(ny)

    no_evaluaron = {_local(ts) for ts in sin_evaluar if ts is not None}
    for ts in snapshots_utc:
        if ts is None:
            continue
        local = _local(ts)
        con_scan.add(local.date())
        if time(9, 30) <= local.time() <= time(16, 0) and local not in no_evaluaron:
            en_sesion.add(local.date())
    habiles = 0
    sin = 0
    sin_sesion = 0
    d = desde if isinstance(desde, date) else date.fromisoformat(str(desde))
    fin = hasta if isinstance(hasta, date) else date.fromisoformat(str(hasta))
    while d <= fin:
        if d.weekday() < 5 and d not in feriados:
            habiles += 1
            sin += d not in con_scan
            sin_sesion += d not in en_sesion
        d += timedelta(days=1)
    return {"habiles": habiles, "sin_scan": sin, "sin_scan_en_sesion": sin_sesion}


def snapshots_de_scan(con, cuenta: int) -> tuple[list, list]:
    """Los ``snapshot_at`` de la cuenta y, aparte, los de scans con posiciones a costo (tarea 376).

    ``con`` es una conexión ``sqlite3``. Con una tabla de antes de la migración 0020 (sin
    ``positions_at_cost``), la segunda lista sale vacía: esas filas no se pueden reconstruir.
    """
    cols = {r[1] for r in con.execute("PRAGMA table_info(paper_equity_snapshots)")}
    marca = "COALESCE(positions_at_cost, 0) > 0" if "positions_at_cost" in cols else "0"
    filas = con.execute(
        f"SELECT snapshot_at, {marca} FROM paper_equity_snapshots WHERE account_id=?", (cuenta,)
    ).fetchall()
    return [ts for ts, _ in filas], [ts for ts, a_costo in filas if a_costo]


def desc_eval_vivo(cobertura: dict, desde: str, hasta: str, medido_el: str) -> str:
    """El texto de cómo evalúa las barreras el vivo, con la frecuencia EFECTIVA (tarea 265)."""
    return (
        f"precio corriente intradía (scan ~{LIVE_SCAN_INTERVAL_MINUTES} min) los días con la app "
        f"abierta — {cobertura['sin_scan_en_sesion']} de {cobertura['habiles']} días hábiles "
        f"sin ningún scan en sesión ({desde}→{hasta}, medido el {medido_el}); esos días no evalúa "
        "ni al close"
    )


# Tarea 265 — la frecuencia EFECTIVA, medida con `scripts/medir_cobertura_de_scan_t265.py`
# sobre la cuenta viva. Lleva fecha (regla de la 233): es un número de estado, y caduca.
SCAN_COBERTURA = {"habiles": 66, "sin_scan": 22, "sin_scan_en_sesion": 34}
SCAN_COBERTURA_DESDE = "2026-07-01"
SCAN_COBERTURA_HASTA = "2026-10-02"
SCAN_COBERTURA_MEDIDA = "2026-10-02"
LIVE_EXIT_EVAL_DESC = desc_eval_vivo(
    SCAN_COBERTURA, SCAN_COBERTURA_DESDE, SCAN_COBERTURA_HASTA, SCAN_COBERTURA_MEDIDA
)
PIT_EXIT_EVAL_DESC = "close diario"
TOUCH_EXIT_EVAL_DESC = "toque intradía del extremo de la barra"

# ── Fill de las barreras — el quinto desvío, lo destapó la 26b (Tarea 33) ────
# La frase que este bloque reemplaza decía *"el fill sí está modelado; la decisión
# no"*. **Era falsa en modo ``close``**, y esa media verdad tapó el defecto durante
# cinco harness: ``replay_cycle`` decidía la barrera contra el close y la llenaba
# en el **nivel** (``_exit_fill_price``, modelo de *orden en reposo*). Como al
# disparar al close vale ``low ≤ close ≤ nivel``, el fill legacy devolvía
# **siempre** el nivel — un precio mejor que el close y tocado *antes* de que
# existiera la información que tomó la decisión. Eso es look-ahead, no una
# convención discutible, y valía ``LOOKAHEAD_FILL_COST_DESC``.
#
# La Tarea 33 invirtió el default a ``"decision"``. Con el default honesto el
# harness sigue **sin** coincidir con el engine, pero ahora por el lado
# conservador: el engine llena con el modelo de orden en reposo
# (``gates.model_exit_fill_price``, ``engine.py:427``) y el harness al close que
# decidió. Bajo ``eval_mode="touch"`` los dos fill_mode coinciden **y coinciden
# con el engine**: ahí el precio que decide *es* el nivel.
HARNESS_FILL_MODE = "decision"
LEGACY_FILL_MODE = "resting"
LIVE_FILL_DESC = "modelo de orden en reposo en el nivel (gates.model_exit_fill_price)"
LOOKAHEAD_FILL_COST_DESC = (
    "+5.01 pp de CAGR al múltiplo vivo y +20.97 pp a 1.0×ATR, 10 slots "
    "(docs/stop_price_t26b_2026-08-16.md §2)"
)

# ── Gates de re-entrada — el SEXTO desvío, lo destapó la T34 ─────────────────
# ``portfolio_sim`` sólo rechaza una entrada si el ticker **ya está abierto**
# (``allow_reentry_while_open=False``). El engine vivo tiene además dos gates que
# miran **ciclos cerrados** y bloquean el re-BUY:
#
#   * **Gate 5 (anti-whipsaw, ``engine.py:993``)** — bloquea si el último ciclo
#     cerrado del ticker dentro de ``LIVE_WHIPSAW_LOOKBACK_DAYS`` cerró con
#     pérdida. Con ``paper_whipsaw_min_loss_pct=0.0`` —el valor vivo— **cualquier**
#     pérdida bloquea: es el ajuste **más estricto**, no un no-op.
#   * **Gate 5b (anti-churn, ``engine.py:1013``)** — bloquea si hay
#     ``LIVE_CHURN_MAX_CYCLES`` o más ciclos cerrados dentro de
#     ``LIVE_CHURN_LOOKBACK_DAYS``, agnóstico al P/L.
#
# **Por qué no es una nota al pie y por qué la T34 lo modela en vez de sólo
# declararlo:** medido sobre la rejilla de múltiplos del stop, Gate 5 bloquearía
# entre 21,15% y 36,36% de las entradas que el harness toma — y el share se mueve
# **monótonamente con el múltiplo** (36,36% a 1.0×ATR, 21,15% sin stop). Por el
# criterio que dejó la T33 —*"¿los brazos disparan barreras a tasas distintas?"*—
# acá la tasa de stop varía por un factor de 7, así que el desvío **no es un nivel
# común y no se cancela en la comparación**. Un stop ajustado cierra muchos ciclos
# chicos en rojo y cada uno arma en vivo un cooldown de 7 días que el harness
# ignora: le regala re-entradas a los brazos ajustados, y más cuanto más ajustado.
#
# **Eso vale para la rejilla de la T34, no para todo harness** (tarea 36): la
# conclusión depende del eje de los brazos, y por eso el banner declara las dos
# lecturas en ``REENTRY_GATES_READING_DESC`` en vez de exportar ésta.
# `paper_signal_sell_bypass_score` — Gate 2b: un SELL de señal con score POR DEBAJO de
# esto saltea la espera de `min_age_bdays` (convicción alta de salir). Entra acá al
# barrer la edad mínima en la tarea 219: el runner lo tenía como constante propia, que
# es la duplicación que las tareas 92 y 134 cerraron. Medido sobre las salidas por
# señal vivas de la cuenta 2: el bypass alcanza a 1 de 41 (el resto tiene score ≥ 0.25,
# rango 0.15-0.45, mediana 0.39), o sea que el gate de edad SÍ tiene palanca.
LIVE_SIGNAL_SELL_BYPASS_SCORE = 0.25
# `paper_signal_sell_min_age_bdays` — el otro parámetro del Gate 2b: días hábiles que un SELL
# de señal espera desde la entrada. Espejo desde la tarea **232**: hasta ahí figuraba en el
# guard de la 185 como «ya declarado por `reentry_gates`» —una clave que sólo nombra los
# Gates 5/5b— mientras `ScaleOutParams` lo modelaba con un `3` escrito a mano que coincidía
# con el vivo por casualidad. Ahora `ScaleOutParams` lee este espejo y el del bypass.
LIVE_SIGNAL_SELL_MIN_AGE_BDAYS = 3
LIVE_WHIPSAW_LOOKBACK_DAYS = 7
LIVE_WHIPSAW_MIN_LOSS_PCT = 0.0
LIVE_CHURN_LOOKBACK_DAYS = 10
LIVE_CHURN_MAX_CYCLES = 3
REENTRY_GATES_COST_DESC = (
    "21,15%-36,36% de los trades que el harness toma SIN gates habrían sido "
    "bloqueados en vivo, con gradiente monótono en el múltiplo del stop "
    "(docs/stop_loosen_prereg_t34_2026-08-18.md §3). Ojo con la etiqueta: es el "
    "TAMAÑO del desvío medido sobre el path sin gates, NO la tasa de bloqueo en "
    "régimen del path ya gateado — el gate es auto-extintivo y ahí da 2,44% "
    "(docs/stop_loosen_enmienda_t34_2026-08-18.md §1)"
)
# Cómo LEER ese número, que depende del eje de los brazos — Tarea 36.
#
# El texto de arriba salía de la T34, un harness de SALIDA, y el banner exportaba su
# conclusión (*"no es un nivel común"*) como si valiera para cualquier harness. No
# vale: sobre los once publicados el desvío **se cancela** en al menos dos —T10/T20
# por construcción (los brazos de sizing no cambian ni el orden ni el filtro, y con
# shares fraccionarias el `ret` es invariante al notional ⇒ los gates borrarían
# exactamente los mismos candidatos en todos los brazos) y T23 por medición (win rate
# idéntico, n dentro del 5,2%)—. Y para los de SELECCIÓN el criterio ni siquiera es
# ése: los gates cambian **quién** entra, que ahí es el eje mismo, y eso ya movió el
# hallazgo central de un veredicto publicado (T39 sobre la T21). Ver
# `docs/reentry_decl_t36_2026-09-07.md`.
REENTRY_GATES_NO_CARTERA_DESC = (
    "NO se modelan los gates de re-entrada del engine — Gate 5 (anti-whipsaw) y "
    "Gate 5b (anti-churn) — y acá **no es que falte cablearlos: no son modelables**. "
    "El enabler `live_gates` vive en `portfolio_sim.simulate_portfolio` y este harness "
    "no simula cartera: replaya cada entrada por separado, a notional fijo y con "
    "capital ilimitado, así que no hay slot que liberar ni candidato que se lo lleve "
    "— que es la mitad del mecanismo del gate. Re-leerlo con gates pide CODIGO NUEVO, "
    "no una corrida (tarea 116; la T34 declaró que el costo restante era 'de análisis, "
    "no de código', cierto para los otros diez harness). Lo que sí se puede afirmar y "
    "está medido: con las entradas espaciadas de este harness **Gate 5b no puede "
    "disparar** (tarea 119) y Gate 5 alcanza sobre todo a los brazos de tenencia "
    "larga, o sea que el desvío **sesga a favor del ganador** (docs/reentry_decl_t36_2026-09-07.md §3)"
)

REENTRY_GATES_READING_DESC = (
    "Cómo leerlo depende del eje de TUS brazos (tarea 36): si deciden CUÁNDO SALIR, "
    "aplicá el criterio de la T33 —si los brazos cierran ciclos a tasas parecidas es "
    "un nivel común y se cancela entre brazos; si no, no—. Si deciden QUIÉN ENTRA "
    "(orden o filtro de candidatos), ese criterio NO alcanza: los gates cambian quién "
    "entra, que es tu eje, y eso ya dio vuelta un hallazgo publicado "
    "(docs/rank_neutral_t39_2026-08-19.md §2). Si sólo mueven el TAMAÑO, se cancela "
    "en forma pero no en exposición: el borrado es común, tu brazo no lo es"
)

# **De qué población sale ese 21-36%, que es lo que faltaba decir — Tarea 115/119.**
# La rejilla de la T34 arma sus entradas con ``buy_entries``: **toda barra con BUY es
# candidata**. Tres de los once harness publicados (T7, R2 y T10/T20) las arman con
# ``build_entries`` y ``spacing`` — una entrada cada N ruedas por ticker — y ahí el
# desvío es de otro orden: **0,78%** medido sobre el T10/T20 (10 bloqueos de 1283) y
# 1,2% a 10 slots, o sea ~30× más chico. Con ese espaciado Gate 5 (7 días) casi no
# alcanza y **Gate 5b es imposible**: pide ≥3 ciclos cerrados en 10 días y ahí cierra
# como mucho uno cada ``spacing`` ruedas. Un harness espaciado que lea el número de la
# T34 como propio concluye que el desvío puede darle vuelta el veredicto, cuando en su
# población no puede mover nada.
REENTRY_GATES_POPULATION_DESC = (
    "ese rango se midió sobre la rejilla de la T34, que arma las entradas con "
    "`buy_entries` (toda barra con BUY es candidata). Si tu harness las espacia "
    "(`build_entries`), el desvío es ~30x más chico — medido 0,78% en el T10/T20 "
    "(docs/t20_killgate_t115_2026-09-07.md §4.2) — y conviene declarar el spacing "
    "para que esta línea diga el número de TU población"
)
REENTRY_GATES_SPACED_DESC = (
    "las entradas de este harness están espaciadas {spacing} ruedas por ticker, así "
    "que el 21-36% de la T34 NO es el número de esta población: ahí toda barra con "
    "BUY es candidata. Medido sobre un harness espaciado: **0,78%** de los trades "
    "(docs/t20_killgate_t115_2026-09-07.md §4.2). Y **Gate 5b no puede disparar acá**: "
    "pide >={churn} ciclos cerrados en {lookback} días y con este espaciado cierra "
    "como mucho uno por ventana"
)


# ── Ventana de los artefactos — el SÉPTIMO desvío (Tarea 48) ────────────────
# Los artefactos del harness (``data/parquet/*__10y__1d.parquet`` y
# ``data/pit_signals/``) guardan una ventana de 10 años **anclada al día del
# refresh**, no a una fecha fija. Cuando se refrescan, la ventana **rueda**: se
# caen barras del principio y entran del final.
#
# **Por qué importa y no es una nota al pie:** ningún veredicto publicado es
# reproducible dígito a dígito después de un refresh. Medido re-corriendo la T11b
# con su comando publicado un mes después (artefactos refrescados el 2026-08-09):
# ``A_k2.0_m1.5`` da **12.77%** contra los **12.89%** publicados, Sharpe 1.22 vs
# 1.24, y **los nueve brazos perdieron entre 1 y 3 entradas**. No cambió el
# detector ni el simulador: cambió la muestra.
#
# **Lo caro no es el 0.12 pp.** La serie adoptó (26b §5, 47 §5.4, 45 §5.3, 49 §5.2)
# sanity de reproducción con tolerancias de ±0.05 pp, y la regla congelada dice que
# un sanity fallado ⇒ **corrida INVÁLIDA**. Con la ventana rodante ese diseño
# convierte **el paso del tiempo** en corridas inválidas: no distingue *"cambió la
# cañería"* (que es lo que quiere detectar) de *"se movió la muestra"* (que no le
# importa). Por eso el helper de abajo devuelve **tres** estados y no dos.
#
# **La decisión (Tarea 48): se acepta la ventana rodante y se la hace VISIBLE**, en
# vez de anclarla. Anclarla —un ``--end-date`` fijo o un snapshot congelado— daría
# reproducibilidad bit a bit al costo de que el harness deje de ver los datos que la
# cuenta viva sigue acumulando, que es justamente lo que destraba las tareas
# bloqueadas por datos (el Brazo A de la 11). La reproducibilidad se recupera por
# el otro lado: **declarando la ventana efectiva de cada corrida** y haciendo que
# los sanity de reproducción sepan contra qué muestra se midió su número.
#
# **La 52 completó el otro eje.** "Contra qué muestra" son dos cosas —*cuándo* y
# *sobre qué*— y la 48 sólo cubrió la primera: el smoke de la 37 corrió sobre el
# universo legacy con la ventana de siempre y los tres chequeos dictaminaron
# ``FALLA — MISMA ventana ⇒ cambió la cañería`` sin que hubiera cambiado una línea.
# El mismo error de categoría, por el otro eje, y con la misma consecuencia: una
# máquina de invalidar corridas buenas. Por eso el helper también toma la
# **población** y devuelve un cuarto estado, ``REPRO_NA``.
ARTIFACT_PERIOD = "10y"
ARTIFACT_WINDOW_IS_ROLLING = True


@dataclass(frozen=True)
class ArtifactWindow:
    """La ventana efectiva de barras con la que corrió un harness.

    Se computa de las barras ya cargadas (pura, sin I/O): ``start`` es la fecha
    más temprana y ``end`` la más tardía de todo el universo, y ``n_bars`` el
    máximo de barras de un ticker. Dos corridas con la misma tripleta corrieron
    sobre la misma muestra."""

    start: str
    end: str
    n_bars: int

    def __str__(self) -> str:
        return f"{self.start}..{self.end} ({self.n_bars} barras)"


def artifact_window(bars_by: dict[str, list]) -> ArtifactWindow | None:
    """Ventana efectiva de ``{ticker: [Bar]}`` — ``None`` si no hay barras.

    ``Bar`` es una tupla cuyo primer elemento es la fecha ISO-10, así que esto no
    depende de pandas ni toca el disco.

    **Los tres campos describen la ENVOLVENTE del cohorte (tarea 144).** ``n_bars`` era
    un ``max(len(bars))`` —un **máximo de miembro**— mientras ``start`` y ``end`` eran
    la envolvente, así que la tripleta **no describía a ningún objeto real**: mezclaba
    dos agregaciones incompatibles. Ahora es la cantidad de **ruedas distintas** que el
    cohorte cubre, que es lo que ``start..end`` ya decía.

    **No es una distinción teórica.** Medido el 2026-09-09 sobre los dos cohortes: en el
    vivo (127 tickers) las dos agregaciones dan **2512** porque el cohorte quedó
    uniforme; en el legacy (41) dan **2513** (máximo) contra **2518** (unión). Coinciden
    por casualidad, no por construcción.

    **Por qué la unión y no la moda**, que era el arreglo obvio: la moda choca de frente
    con la tarea **140**, que ataca justamente el uso de una referencia sacada de la
    misma población que se chequea. La unión no depende de ningún ticker en particular
    — que es la propiedad que el `max` no tenía: quedaba clavado a un frame congelado.

    **Lo que este campo NO detecta, y va dicho:** una rueda que le falta a **un** ticker
    y los demás tienen no mueve la unión. Ése es el trabajo de ``cross_period_gaps``
    (T110), que además **aborta**. ``n_bars`` es parte de la **identidad de la muestra**,
    no un guard de completitud.
    """
    starts: list[str] = []
    ends: list[str] = []
    ruedas: set[str] = set()
    for bars in bars_by.values():
        if not bars:
            continue
        starts.append(bars[0][0])
        ends.append(bars[-1][0])
        ruedas.update(b[0] for b in bars)
    if not starts:
        return None
    return ArtifactWindow(start=min(starts), end=max(ends), n_bars=len(ruedas))


# ── Frescura del cohorte de artefactos — Tarea 30 (DOC-SYNC) ─────────────────
#
# ``artifact_window`` declara ``min(starts)..max(ends)`` sobre el universo, y esa
# agregación **esconde exactamente el defecto que la 30 vino a arreglar**: un solo
# artefacto congelado no mueve el ``max(ends)`` —lo tapan los otros 505— pero sí
# puede quedarse con el ``min(starts)``, y ahí entra en la ventana publicada sin
# que nada lo declare.
#
# **Y eso ya había pasado, medido el 2026-09-01.** De los 506 artefactos ``10y``,
# **503** terminaban el 2026-08-07 y tres estaban congelados: **SPY** (14 ruedas
# atrás), **TSM** (21) y **MLTX** (48). El ancla publicada de la T48
# —``WINDOW_REFRESH_2026_08_09`` = ``2016-07-11..2026-08-07``— tenía el **end** de
# los 503 sanos y el **start del artefacto congelado de TSM**: al refrescarlo, el
# start del universo se movió a **2016-08-08**. O sea que la ventana con la que se
# declararon las corridas de la serie estaba **construida en parte sobre un
# artefacto viejo**, y la agregación lo hacía invisible. Eso es el hallazgo, no un
# efecto colateral del refresh.
#
# De ahí que este chequeo mire el **cohorte** y no un umbral absoluto de fecha: lo
# que importa no es "¿está viejo?" sino "**¿está desalineado del resto?**". Y mira
# los dos lados —atrasados y adelantados— porque un refresh **parcial** rompe la
# uniformidad igual que uno faltante, que es justo el estado en que quedó TSM.
#
# La referencia es la **moda** de las últimas barras, no el máximo: con el máximo,
# un solo artefacto refrescado de más haría aparecer a los otros 505 como
# atrasados. La moda es el batch, que es lo que se quiere comparar.
#
# La tolerancia es **declarada, no calibrada** — no hay una población de "desvíos
# legítimos" que medir como en la 64: un batch de refresh deja a todos en la misma
# fecha. 5 ruedas es holgura para un ticker que no operó algún día (halt, feriado
# propio) y queda muy por debajo de los tres casos reales (14, 21 y 48).
ARTIFACT_MAX_LAG_DAYS = 5

# Artefactos que **a propósito** no se refrescan, con su razón escrita. No es lo
# mismo que uno que se quedó viejo sin que nadie lo note: acá la excepción está
# declarada, se imprime **por nombre y con el motivo** en cada corrida, y por eso
# no dispara el abort. Un dict y no una lista justamente para que agregar uno
# obligue a escribir el porqué.
ARTIFACT_REFRESH_EXCEPTIONS: dict[str, str] = {
    "AVB": (
        "tarea 156 (2026-09-09): Yahoo CORROMPIÓ el registro entero de AVB — le reseteó "
        "el firstTradeDate al 2026-07-17 y le aplicó un split fantasma de 2.793 el "
        "2026-08-17. Hoy devuelve 27 filas para CUALQUIER período, así que no hay nada "
        "que refrescar: bajarlo de nuevo no lo arregla. NO cambió de ticker (Yahoo "
        "sigue diciendo AvalonBay Communities, NYSE). // Lo que este dict decía antes "
        "—'el 10y es la escala sana contra la cual scale_is_disputed detecta la "
        "disputa' (tarea 63)— DEJÓ DE SER CIERTO el 2026-09-09: ese frame se refrescó "
        "por error durante la operación de la 140 y su histórico de ~2.500 barras se "
        "perdió de forma irreversible. Es la razón de existir de scripts/refresh_cohort.py "
        "(tarea 155)."
    ),
}


class StaleArtifactError(RuntimeError):
    """Un harness arrancó con el cohorte de artefactos desalineado (T30)."""


@dataclass(frozen=True)
class StaleArtifact:
    """Un artefacto cuya última barra no está donde la del resto del cohorte."""

    ticker: str
    end: str
    cohort_end: str
    lag_days: int  # >0 atrasado, <0 adelantado (ruedas)

    @property
    def ahead(self) -> bool:
        return self.lag_days < 0

    def __str__(self) -> str:
        lado = "ADELANTE del" if self.ahead else "atrás del"
        return (
            f"{self.ticker}: última barra {self.end}, {abs(self.lag_days)} ruedas "
            f"{lado} cohorte ({self.cohort_end})"
        )


def _busday_lag(desde: str, hasta: str) -> int:
    """Ruedas (lun-vie) entre dos fechas ISO-10. 0 si alguna no se puede parsear.

    Sin numpy y sin calendario de feriados a propósito: este módulo no depende de
    pandas ni toca el disco, y para lo único que se usa el número —comparar contra
    una tolerancia de 5— un par de feriados no cambia ningún veredicto. Los tres
    casos reales estaban a 14, 21 y 48 ruedas.
    """
    try:
        d0 = date.fromisoformat(desde[:10])
        d1 = date.fromisoformat(hasta[:10])
    except ValueError:
        return 0
    signo = 1 if d1 >= d0 else -1
    a, b = (d0, d1) if d1 >= d0 else (d1, d0)
    semanas, resto = divmod((b - a).days, 7)
    n = 5 * semanas + sum(1 for i in range(resto) if (a + timedelta(days=i)).weekday() < 5)
    return signo * n


def cohort_end(bars_by: dict[str, list]) -> str:
    """La última barra **modal** del cohorte — la fecha del batch de refresh.

    Moda y no máximo a propósito: un único artefacto refrescado de más haría que
    todos los demás parecieran atrasados. Empate ⇒ gana la más nueva.
    """
    ends = [bars[-1][0] for bars in bars_by.values() if bars]
    if not ends:
        return ""
    cuenta = Counter(ends)
    top = max(cuenta.values())
    return max(e for e, n in cuenta.items() if n == top)


def stale_artifacts(
    bars_by: dict[str, list], *, max_lag_days: int = ARTIFACT_MAX_LAG_DAYS
) -> tuple[StaleArtifact, ...]:
    """Los artefactos desalineados del cohorte, del más desviado al menos.

    Mira **los dos lados**: un refresh parcial deja artefactos *adelantados*, que
    rompen la uniformidad de la muestra igual que uno congelado — y encima mueven
    el ``max(ends)`` de la ventana publicada, así que son **más** visibles en el
    resultado y **menos** visibles en el diagnóstico.

    Es pura: no toca el disco ni la red, y trabaja sobre las barras ya cargadas.
    """
    ref = cohort_end(bars_by)
    if not ref:
        return ()
    fuera = [
        StaleArtifact(ticker=t, end=bars[-1][0], cohort_end=ref, lag_days=_busday_lag(bars[-1][0], ref))
        for t, bars in bars_by.items()
        if bars
        and t.upper() not in ARTIFACT_REFRESH_EXCEPTIONS
        and abs(_busday_lag(bars[-1][0], ref)) > max_lag_days
    ]
    return tuple(sorted(fuera, key=lambda s: -abs(s.lag_days)))


# ── La serie de régimen de SPY — Tarea 251 ───────────────────────────────────
#
# Los runners de régimen (`run_market_regime_r2`, `run_sizing_exposure_t10_t20`,
# `run_anom_regime_t38`) leen `SPY__10y` como serie de régimen (SPY < SMA200), y SPY **no
# está en el universo**: `stale_artifacts` nunca lo miró. Al 2026-09-30 terminaba 6 ruedas
# antes que el cohorte, y en esas ruedas `is_risk_off` arrastraba la última bandera sin aviso.
#
# **La pregunta es de COBERTURA, no de alineación.** El `verificador` lo midió en la segunda
# tanda `/audit` del 2026-09-30: una SPY más larga que el cohorte —por cualquier punta— no
# cambia el régimen en ningún día de la ventana mientras alcance para la SMA, y un dividendo
# no mueve `close < SMA200` (es invariante a la escala). Lo que sí lo rompe es que SPY
# **termine antes** que el cohorte, o que no tenga `SMA_WINDOW` ruedas antes de la primera
# entrada posible. Esas dos cosas se chequean, con la misma tolerancia que la frescura (T30).


class SpyCoverageError(StaleArtifactError):
    """La serie de régimen de SPY no cubre la ventana del cohorte (tarea 251).

    Hereda de ``StaleArtifactError`` a propósito: los runners ya atrapan esa clase y abortan,
    y ``--allow-stale-artifacts`` sigue siendo el escape declarado.
    """


def huecos_de_spy(spy: Sequence, bars_by: dict[str, list]) -> list[str]:
    """Las ruedas que opera la mayoría del cohorte, dentro del rango de SPY, que SPY no tiene."""
    series = [bars for bars in bars_by.values() if bars]
    if not spy or not series:
        return []
    cuenta = Counter(b[0] for bars in series for b in bars)
    desde, hasta = spy[0][0], spy[-1][0]
    tiene = {b[0] for b in spy}
    return sorted(
        d for d, n in cuenta.items() if 2 * n >= len(series) and desde <= d <= hasta and d not in tiene
    )


def spy_coverage_problems(
    spy: Sequence, bars_by: dict[str, list], *, warmup: int, max_lag_days: int = ARTIFACT_MAX_LAG_DAYS
) -> list[str]:
    """Qué le falta a la serie de régimen de SPY para cubrir el cohorte. ``[]`` = cubre."""
    from analysis.market_regime import SMA_WINDOW

    if not spy:
        return ["no hay serie de SPY"]
    ref = cohort_end(bars_by)
    problemas: list[str] = []
    atras = _busday_lag(spy[-1][0], ref) if ref else 0
    if atras > max_lag_days:
        problemas.append(
            f"SPY termina el {spy[-1][0]}, {atras} ruedas antes que el cohorte ({ref}): en esas "
            f"ruedas el régimen queda congelado en la última bandera"
        )
    # Tarea 285: la cola y el conteo de ruedas previas no ven un hueco INTERNO —40 ruedas
    # faltantes en el medio daban `[]`—, y en esas ruedas el régimen también queda congelado.
    # El calendario es el de la MAYORÍA del cohorte, no el de la serie más larga: un ticker de
    # otra bolsa (feriados distintos) acusaría a SPY por ruedas que el cohorte no operó. Sólo
    # dentro del rango de SPY: las puntas ya las miden los otros dos chequeos.
    faltan = huecos_de_spy(spy, bars_by)
    if faltan:
        problemas.append(
            f"a SPY le faltan {len(faltan)} ruedas del calendario del cohorte entre {faltan[0]} y "
            f"{faltan[-1]}: en esas ruedas el régimen queda congelado en la bandera anterior"
        )
    calendario = max(bars_by.values(), key=len, default=[])
    if len(calendario) > warmup:
        primera = calendario[warmup][0]
        previas = sum(1 for b in spy if b[0] < primera)
        if previas < SMA_WINDOW:
            problemas.append(
                f"SPY tiene {previas} ruedas antes de la primera entrada posible ({primera}) y la "
                f"SMA necesita {SMA_WINDOW}: el régimen arranca en fail-open (risk-on)"
            )
    return problemas


def announce_spy_coverage(
    spy: Sequence,
    bars_by: dict[str, list],
    *,
    warmup: int,
    strict: bool = True,
    file: TextIO | None = None,
) -> list[str]:
    """Declara si la serie de régimen de SPY cubre el cohorte, y aborta si no (tarea 251)."""
    out = file if file is not None else sys.stdout
    problemas = spy_coverage_problems(spy, bars_by, warmup=warmup)
    if not problemas:
        print(f"SPY de régimen: cubre el cohorte ({spy[0][0]} → {spy[-1][0]}).", file=out)
        return []
    detalle = "; ".join(problemas)
    remedio = (
        "Refrescá SPY con el cohorte (`python scripts/refresh_cohort.py`, que lo incluye desde la "
        "tarea 251) o declarálo y corré con --allow-stale-artifacts"
    )
    if strict:
        raise SpyCoverageError(f"la serie de régimen de SPY no cubre el cohorte: {detalle}. {remedio}.")
    print(f"AVISO — la serie de régimen de SPY no cubre el cohorte: {detalle}.", file=out)
    return problemas


def declared_exceptions(bars_by: dict[str, list]) -> tuple[StaleArtifact, ...]:
    """Los artefactos desalineados que están **declarados** como excepción (T30).

    Se separan de ``stale_artifacts`` para que el banner pueda decirlos con su
    motivo en vez de callarlos: una excepción silenciosa vuelve a ser el defecto
    que la 30 vino a arreglar."""
    ref = cohort_end(bars_by)
    if not ref:
        return ()
    return tuple(
        StaleArtifact(ticker=t, end=bars[-1][0], cohort_end=ref, lag_days=_busday_lag(bars[-1][0], ref))
        for t, bars in sorted(bars_by.items())
        if bars and t.upper() in ARTIFACT_REFRESH_EXCEPTIONS and bars[-1][0] != ref
    )


def cohort_bars(tickers: list[str], period: str, interval: str = "1d") -> dict[str, list]:
    """``{ticker: [(iso10, close)]}`` desde el cache Parquet, para pasarle el cohorte
    a ``announce_artifacts`` / ``artifact_window`` (tarea 101).

    **Por qué existe.** Los runners arman su ``bars_by`` con ``load_bars_signals``,
    que además exige el artefacto PIT completo — los ``measure_*`` no lo necesitan y
    por eso leían el Parquet a mano, ticker por ticker, sin quedarse nunca con el
    cohorte entero. Sin cohorte no hay a qué llamarle el guard, y así fue como cuatro
    lectores del mismo sustrato quedaron sin chequeo.

    **La forma es la mínima que los guards consumen**, no un ``Bar`` de cinco campos:
    de cada barra sólo se miran ``[0]`` (la fecha, para la ventana y el desalineo) y
    el largo. Poner OHLC de relleno haría creer que esto sirve para simular.

    El import va adentro **a propósito**: este módulo no toca el disco al importarse
    —``artifact_window`` declara justamente eso— y ``parquet_cache`` arrastra pandas.
    Mismo patrón que ``load_bars_signals``.
    """
    from data import parquet_cache

    bars_by: dict[str, list] = {}
    for t in sorted(set(tickers)):
        df = parquet_cache.read(t, period, interval, ttl_hours=None)
        if df is None or df.empty or "Close" not in df:
            continue
        df = df.sort_index()
        bars = [(str(ts)[:10], float(c)) for ts, c in zip(df.index, df["Close"], strict=True)]
        if bars:
            bars_by[t] = bars
    return bars_by


# ── Continuidad del cohorte — Tarea 110 (BARRA-INTERIOR) ────────────────────
#
# ``stale_artifacts`` y ``artifact_window`` miran **las puntas**: la primera barra y
# la última. Una rueda faltante **en el medio** no mueve ninguna de las dos, así que
# pasa entera. Medido el 2026-09-04: el **2026-08-28** —viernes hábil— está en **49
# de 506** artefactos ``10y`` (9,7%) mientras sus fechas vecinas están en 99,4-99,6%,
# y el banner de frescura decía *«todos alineados»* porque los 506 terminan igual.
#
# **Por qué NO se deriva el calendario del propio cohorte, que fue el primer intento
# y estaba mal.** La regla *"una fecha es rueda si la tiene la mayoría de los frames
# que la cubren"* **no puede ver** una fecha que falta en el 90%: por construcción la
# declara "no rueda" y reporta cero huecos. Corrido así, el 2026-08-28 desaparecía
# del informe. La fuente de verdad tiene que ser **independiente del cohorte que se
# chequea**.
#
# La que hay sin red y sin dependencias nuevas: **el mismo ticker en otro período**.
# Es el sanity bilateral de la 63/64 —dos frames del mismo ticker que no coinciden—
# un nivel más abajo: en vez de discrepar en la **escala**, discrepan en **qué días
# existen**. Y trae de arrastre la propiedad que importa: un ticker sin otro frame
# (los sintéticos de los tests, un ticker nuevo) simplemente **no es comparable** y
# queda afuera, sin umbrales inventados.


@dataclass(frozen=True)
class MissingSession:
    """Una rueda que otro frame del mismo ticker tiene y éste no.

    ``cola`` distingue las dos formas, y la distinción importa porque **la
    remediación es distinta** (tarea 139): un hueco **interior** se repara —el frame
    tiene la ventana pero le falta un día adentro— y un atraso de **cola** se
    refresca. Mezclarlas en un solo mensaje manda a arreglar la cosa equivocada.
    """

    ticker: str
    date: str
    reference: str  # etiqueta del frame que sí la tiene (p.ej. "2y")
    cola: bool = False  # ¿es posterior a la última barra de este frame?

    def __str__(self) -> str:
        if self.cola:
            return (
                f"{self.ticker}: este frame termina antes del {self.date}, que el frame "
                f"{self.reference} sí tiene — está ATRASADO (refrescar, no reparar)"
            )
        return f"{self.ticker}: falta la rueda {self.date} (el frame {self.reference} la tiene)"


def cross_period_gaps(bars_by: dict[str, list]) -> tuple[MissingSession, ...]:
    """Ruedas que le faltan a ``bars_by`` y otro frame ``1d`` del mismo ticker tiene.

    El borde **izquierdo** se clampea: un `2y` no llega diez años atrás, así que ahí
    la ausencia no es un hueco sino que el frame no llega. El import va adentro porque
    este módulo no toca el disco al importarse.

    **El borde derecho NO se clampea (tarea 139), y antes sí.** El código hacía
    ``hi = min(hi_p, max(otras))`` con la misma justificación, y ahí es **falsa**: un
    hermano con barras más nuevas no es *«un frame que no llega»*, es evidencia
    directa de que **este** frame está atrasado — exactamente el dato que el bloque de
    diseño de la T110 declara estar buscando (*«la fuente de verdad tiene que ser
    independiente del cohorte que se chequea»*). Medido el 2026-09-09: los 127 tickers
    del universo vivo tenían un `2y` al **2026-09-08** y un `10y` al **2026-09-01**, y
    esta función reportaba **cero**. La evidencia estaba en el disco y el guard la
    tiraba.

    Las ruedas posteriores al final del frame salen marcadas con ``cola=True``, porque
    se remedian distinto: **refrescar**, no reparar.

    Un ticker con una excepción de refresh **declarada** (``ARTIFACT_REFRESH_EXCEPTIONS``,
    hoy AVB por la tarea 63) queda exento **sólo de la cola**: su `10y` está viejo a
    propósito y refrescarlo lo rompería. Los huecos **interiores** se le siguen
    reportando, porque ésos la excepción no los justifica.
    """
    from data import parquet_cache

    # El directorio se lista **una vez por llamada**, no una vez por ticker.
    # ``labelled_1d`` hace un glob adentro, así que pedírselo a los 506 serían 506
    # escaneos de un directorio de ~750 archivos (medido: ~1,5 ms cada uno ⇒ ~0,8 s
    # por corrida, sólo en listar). Con el índice, un ticker sin otro frame se saltea
    # **sin tocar el disco** — el caso de todos los sintéticos de los tests.
    #
    # OJO con el número: **en la suite esto no costaba nada**. Medido A/B con el
    # chequeo apagado y prendido, 74,40 s vs 73,54 s. Un comentario anterior acá decía
    # "+40 s en la suite" y era **falso**: salía de comparar dos corridas con barridos
    # pesados de Parquet en paralelo. El índice se justifica por la corrida de 506
    # tickers, no por los tests.
    #
    # No se cachea entre llamadas a propósito: el cache de Parquet se refresca
    # mientras la app corre.
    directorio = parquet_cache.get_parquet_dir()
    cuantos: dict[str, int] = {}
    if directorio.exists():
        for archivo in directorio.glob("*__*__1d.parquet"):
            clave = archivo.name.split("__")[0]
            cuantos[clave] = cuantos.get(clave, 0) + 1

    fuera: list[MissingSession] = []
    for ticker, bars in sorted(bars_by.items()):
        if not bars:
            continue
        # Con un solo frame no hay contra qué cruzar: la comparación es bilateral.
        # Tarea 190: el índice está en tokens de ARCHIVO, así que se consulta con la
        # función que los escribe. Decía `cuantos.get(ticker.upper())`, y para `BRK-B`
        # —archivo `BRK_B__…`— devolvía 0: el ticker se salteaba entero, huecos
        # interiores y cola, y el guard lo daba por sano.
        if cuantos.get(parquet_cache.file_key(ticker), 0) < 2:
            continue
        propias = {b[0] for b in bars}
        lo_p, hi_p = min(propias), max(propias)
        # {fecha: primer frame que la tiene}. Es un dict y no una lista porque un
        # ticker suele tener VARIOS frames de referencia (2y, 5y, 10y) y todos
        # reportarían la misma rueda faltante: sin esto el banner cuenta el mismo
        # hueco 2-3 veces y dice "falta en 4 tickers" sobre 2. Lo cazó el fixture al
        # pasar a escribir parquets de verdad — con `labelled_1d` monkeypatcheado a
        # un solo frame el defecto era invisible.
        faltan: dict[str, str] = {}
        # La excepción de refresh justifica que este frame esté VIEJO, no que le falte
        # una rueda adentro. Por eso exime la cola y no el interior.
        exento_de_cola = ticker.upper() in ARTIFACT_REFRESH_EXCEPTIONS
        for etiqueta, df in parquet_cache.labelled_1d(ticker):
            if df is None or df.empty:
                continue
            otras = {str(x)[:10] for x in df.index}
            if not otras:
                continue
            lo = max(lo_p, min(otras))
            hi = max(otras)  # sin clamp derecho (tarea 139): la cola es la evidencia
            if lo > hi:
                continue  # sin solape: no hay nada que comparar
            for f in otras:
                if not (lo <= f <= hi) or f in propias:
                    continue
                if f > hi_p and exento_de_cola:
                    continue
                faltan.setdefault(f, etiqueta)
        fuera.extend(MissingSession(ticker, f, faltan[f], cola=f > hi_p) for f in sorted(faltan))
    return tuple(fuera)


# ── Escala MIXTA adentro de un frame — Tarea 113 ────────────────────────────
#
# MNST tuvo un split 2:1 y su `10y` quedó con las barras **pre-split y post-split
# intercaladas**: entre el 2026-07-20 y el 2026-08-11 el close alterna siete veces
# entre ~47 y ~95. No es un escalón (eso sería un split sin ajustar): son las dos
# escalas mezcladas.
#
# **Ningún guard anterior puede verlo, y son cuatro:** `stale_artifacts` mira **las
# puntas** (la última barra está bien), `artifact_window` también, `cross_period_gaps`
# (T110) mira **qué fechas existen** y no cuánto valen, y `scale_is_disputed` (T63/T64)
# es **bilateral** —cruza dos frames del mismo ticker— y MNST tiene un solo `1d`.
#
# **Por qué el umbral de magnitud que el enunciado daba por calibrar NO sirve.**
# Medido sobre los 506 frames: **110 tickers** tienen algún salto >30% y son casi
# todos reales — MRVL +32,5% el 2026-06-02 coincide con el vivo al centavo. Y el
# salto que **se deshace** tampoco alcanza: acusa a 9, y 8 son eventos reales (el
# crash de COVID en NCLH/CVNA/DRI/MGM/OKE, PG&E 2018, el IPO de HOOD, el panel de
# BIIB). Un −40% seguido de un +40% real existe.
#
# **Lo que sí discrimina es la conjunción de dos hechos mecánicos:**
#   1. la serie **oscila**: hay >= ``MIXED_SCALE_MIN_PAIRS`` saltos que se deshacen
#      entre sí en pocas barras — un precio real no vuelve al nivel anterior una y
#      otra vez;
#   2. todos los saltos son **el mismo factor**: el spread relativo de ``|log r||`` es
#      chico, porque hay UNA razón de escala y no volatilidad.
# Medido sobre los 506: MNST da **6** pares y spread **0.031**; el siguiente más alto
# tiene **2** pares. La separación es de un factor 3 en el eje que decide.
MIXED_SCALE_JUMP = 0.30  # qué cuenta como salto (mismo umbral que el triage del enunciado)
MIXED_SCALE_WINDOW = 30  # barras dentro de las cuales un salto puede "deshacerse"
MIXED_SCALE_UNDO_TOL = 0.10  # |log(r1*r2)| bajo esto ⇒ el segundo salto deshace al primero
MIXED_SCALE_MIN_PAIRS = 3  # 1 par = crash y rebote; 2 = semana volátil; 3+ = oscila
MIXED_SCALE_MAX_SPREAD = 0.10  # spread relativo de |log r| ⇒ un solo factor de escala


@dataclass(frozen=True)
class MixedScale:
    """Un frame con dos escalas alternándose adentro (tarea 113)."""

    ticker: str
    n_pairs: int
    factor: float
    spread: float
    first_date: str

    def __str__(self) -> str:
        return (
            f"{self.ticker}: {self.n_pairs} saltos que se deshacen, todos a factor "
            f"~{self.factor:.2f} (spread {self.spread:.3f}), desde {self.first_date}"
        )


def mixed_scale_frames(
    bars_by: dict[str, list],
    *,
    jump: float = MIXED_SCALE_JUMP,
    window: int = MIXED_SCALE_WINDOW,
    undo_tol: float = MIXED_SCALE_UNDO_TOL,
    min_pairs: int = MIXED_SCALE_MIN_PAIRS,
    max_spread: float = MIXED_SCALE_MAX_SPREAD,
) -> tuple[MixedScale, ...]:
    """Los frames con dos escalas intercaladas — Tarea 113. Puro, sin disco ni red.

    Hermano del guard de continuidad de la 110 por el otro eje: aquél cubre **qué
    barras existen**, éste **cuánto valen**. Ver el bloque de arriba para por qué un
    umbral de magnitud solo (o el round-trip solo) no distingue esto de un crash.
    """
    fuera: list[MixedScale] = []
    umbral = math.log(1.0 + jump)
    for t, bars in bars_by.items():
        saltos: list[tuple[int, str, float]] = []
        for i in range(1, len(bars)):
            p0, p1 = bars[i - 1][1], bars[i][1]
            if p0 > 0 and p1 > 0:
                r = math.log(p1 / p0)
                if abs(r) > umbral:
                    saltos.append((i, bars[i][0], r))
        if len(saltos) < min_pairs + 1:
            continue
        pares = [(a, z) for a, z in pairwise(saltos) if z[0] - a[0] <= window and abs(a[2] + z[2]) < undo_tol]
        if len(pares) < min_pairs:
            continue
        mags = [abs(s[2]) for s in saltos]
        media = statistics.fmean(mags)
        spread = (statistics.pstdev(mags) / media) if media else 0.0
        if spread > max_spread:
            continue
        fuera.append(
            MixedScale(
                ticker=t,
                n_pairs=len(pares),
                factor=math.exp(media),
                spread=spread,
                first_date=pares[0][0][1],
            )
        )
    return tuple(sorted(fuera, key=lambda m: -m.n_pairs))


def announce_continuity(
    bars_by: dict[str, list],
    *,
    strict: bool = False,
    file: TextIO | None = None,
    max_lag_days: int = ARTIFACT_MAX_LAG_DAYS,
) -> tuple[MissingSession, ...]:
    """Declara los huecos **interiores** del cohorte. Agrega por fecha, no por ticker.

    **El default propio es ``strict=False``, pero en producción manda el del caller:**
    ``announce_artifacts`` pasa ``strict_continuity``, que sigue a ``strict``, así que
    los 26 lectores del cohorte **sí abortan** salvo con ``--allow-stale-artifacts``.
    Eso lo cambió la **tarea 111** cuando reparó el hueco; hasta entonces el default
    suelto era lo único que había y se dejaba en `False` a propósito, porque prenderlo
    habría frenado las 26 corridas por un defecto sin impacto medido.

    **Si acusa un hueco y lo vas a reparar, leé esto antes (tarea 117).** Reparar
    inserta barras **hacia atrás**, y eso deja desalineado a todo lo que se DERIVA del
    cohorte — en particular el store de señales PIT, que se computó cuando esa fecha no
    existía. La 111 reparó el 2026-08-28 en 457 artefactos y no recomputó: durante tres
    días **ningún harness del repo pudo correr**, porque el guard de cobertura (T86) lo
    acusaba como *«el store llega al …»*, que se lee como atraso de cola y no como lo
    que era. El costo real de recomputar fue de segundos (102 evaluaciones); el costo
    de no hacerlo fue que nadie pudo medir nada hasta que alguien lo encontró de casualidad.
    **Reparar el cohorte incluye correr ``scripts/precompute_pit_signals.py`` sobre los
    universos afectados y declarar la muestra resultante.**
    """
    todas = cross_period_gaps(bars_by)
    salida = file if file is not None else sys.stdout

    # La cola se declara **aparte** del hueco interior (tarea 139) y **sí aborta**
    # cuando pasa la tolerancia (tarea 140, camino (a), decidido por Chapa).
    #
    # **Por qué el hermano y no un calendario.** El conteo de ruedas de cola es, por
    # construcción, un lag en **sesiones reales**: el hermano sólo tiene los días que
    # el mercado abrió. Medido el 2026-09-09, el `2y` tiene 09-02, 03, 04, 08 y 09 y
    # **no** tiene el 09-07 (Labor Day), así que el lag da **5**; `_busday_lag`, que no
    # tiene feriados, habría dicho **6**. El camino (b) —un reloj externo— necesitaba
    # esa tabla para no ser ruidoso alrededor de cada feriado, y acá sale gratis.
    #
    # **Y esto es lo que `stale_artifacts` no puede ver**: ése compara cada artefacto
    # contra la última barra MODAL del propio cohorte, así que si el cohorte entero se
    # atrasa junto, la moda se mueve con él y no acusa a nadie. Medido: el cohorte `5y`
    # estaba 71 ruedas atrás y devolvía CERO. La referencia de acá es **externa al
    # cohorte** — otro frame del mismo ticker.
    fuera = tuple(s for s in todas if not s.cola)
    cola = tuple(s for s in todas if s.cola)
    de_mas: dict[str, int] = {}

    # Tarea 463: la cola POSTERIOR al congelamiento declarado no es atraso. El cohorte se
    # congeló a propósito el día que dice `parquet_cache.COHORTE_CONGELADO_AL`, y el hermano
    # sigue refrescándose con la app, así que esa cola crece una rueda por día sin que nada
    # esté mal. Se declara aparte y NO aborta. Lo que sigue siendo atraso —y sigue abortando—
    # es una rueda que el hermano tiene ANTES de esa fecha: un frame que se quedó atrás del
    # propio cohorte congelado. Hasta la 463 las dos cosas eran una, toda corrida pedía
    # `--allow-stale-artifacts`, y con la bandera puesta la segunda pasaba sin que se viera.
    from data.parquet_cache import COHORTE_CONGELADO_AL, COHORTE_DISPARADOR

    congelada = tuple(s for s in cola if s.date > COHORTE_CONGELADO_AL)
    cola = tuple(s for s in cola if s.date <= COHORTE_CONGELADO_AL)
    if congelada:
        despues: dict[str, int] = {}
        for s in congelada:
            despues[s.ticker] = despues.get(s.ticker, 0) + 1
        print(
            f"Cohorte CONGELADO a propósito al {COHORTE_CONGELADO_AL} (tarea 463): "
            f"{len(despues)} ticker(s) tienen otro frame que sigue hasta el "
            f"{max(s.date for s in congelada)} (peor caso {max(despues.values())} rueda(s) "
            "después del congelamiento).",
            file=salida,
        )
        print(
            f"  No es atraso y no aborta: se refresca sólo con su disparador — {COHORTE_DISPARADOR}.\n",
            file=salida,
        )

    if cola:
        por_ticker: dict[str, int] = {}
        for s in cola:
            por_ticker[s.ticker] = por_ticker.get(s.ticker, 0) + 1
        de_mas = {t: n for t, n in por_ticker.items() if n > max_lag_days}
        ultima_hermano = max(s.date for s in cola)
        peor = max(por_ticker.values())
        print(
            f"Continuidad del cohorte — {len(por_ticker)} ticker(s) con el frame ATRASADO: "
            f"otro frame del mismo ticker llega hasta el {ultima_hermano} y éste no "
            f"(peor caso {peor} rueda(s); tolerancia {max_lag_days}).",
            file=salida,
        )
        print(
            "  Es ATRASO, no hueco: se refresca, no se repara. El conteo es en sesiones "
            "REALES —el hermano sólo tiene los días que el mercado abrió— así que no "
            "necesita calendario de feriados (tareas 139 y 140).\n",
            file=salida,
        )
        if strict and de_mas:
            peores = sorted(de_mas.items(), key=lambda kv: -kv[1])[:5]
            raise StaleArtifactError(
                f"{len(de_mas)} artefacto(s) ATRASADOS más de {max_lag_days} ruedas contra "
                "otro frame del mismo ticker: "
                + " · ".join(f"{t} ({n})" for t, n in peores)
                + ". Es el atraso UNIFORME que `stale_artifacts` no puede ver, porque compara "
                "contra la moda del propio cohorte (tarea 140). Refrescar los artefactos "
                "—y re-anclar las constantes de reproducción, que la ventana se mueve— o "
                "correr con strict=False declarándolo en el pre-registro."
            )

    comparables = sorted({s.ticker for s in fuera})
    if not fuera:
        print("Continuidad del cohorte — sin ruedas faltantes comparables.\n", file=salida)
        return todas

    por_fecha: dict[str, list[str]] = {}
    for s in fuera:
        por_fecha.setdefault(s.date, []).append(s.ticker)
    print(
        f"Continuidad del cohorte — {len(fuera)} rueda(s) faltante(s) en {len(comparables)} ticker(s):",
        file=salida,
    )
    for fecha, tickers in sorted(por_fecha.items(), key=lambda kv: -len(kv[1])):
        muestra = ", ".join(tickers[:5]) + (" …" if len(tickers) > 5 else "")
        print(f"  {fecha}: falta en {len(tickers)} ticker(s) — {muestra}", file=salida)
    print(
        "  AVISO: `stale_artifacts` y `artifact_window` miran las PUNTAS, así que un "
        "hueco interior no las mueve y el cohorte se declara alineado igual (T110).\n",
        file=salida,
    )
    if strict:
        raise StaleArtifactError(
            f"{len(fuera)} rueda(s) faltante(s) en el cohorte: "
            + " · ".join(str(s) for s in fuera[:5])
            + ". Re-bajar los artefactos afectados (y re-anclar las constantes de "
            "reproducción) o correr con strict=False declarándolo en el pre-registro."
        )
    return todas


# ── Cohorte VIVO vs cohorte HISTÓRICO — Tarea 109 ───────────────────────────
#
# Un artefacto de un ticker que **salió del universo vivo** se congela, y eso no es
# un refresh fallido: es el ciclo de vida del universo. Nada lo va a refrescar más.
# Tratarlo como "desalineado" hace abortar a los tres `measure_*` que leen una
# población **más ancha** que el universo vivo (los dos garch globean el disco; el de
# sell_bias lee todo lo que tuvo órdenes).
#
# **Por qué NO se resolvió metiéndolos en ``ARTIFACT_REFRESH_EXCEPTIONS``:** ese dict
# es **global** —los silenciaría para los 26 lectores— y sobre todo **crece con cada
# rotación del universo**. Medido: el enunciado de la tarea nombraba **2** retirados
# (AAPL, MLTX) y cuatro días después son **5** (se sumaron K, LIN, TEAM). Una lista
# que hay que mantener a mano al ritmo de la rotación es una lista que se desactualiza.
# Además el caveat que hay ahí (AVB) es una **patología de datos** que caduca; esto es
# una **regla de ciclo de vida**, que es otra categoría.
#
# La solución es que el lector **declare de qué población habla**, que es lo que hace
# ``COHORTE_VIVO`` / ``COHORTE_HISTORICO``.
COHORTE_VIVO = "vivo"
COHORTE_HISTORICO = "historico"


def retired_tickers(bars_by: dict[str, list], universe_file: str | None = None) -> frozenset[str]:
    """Los tickers de ``bars_by`` que **ya no están** en el universo vivo — Tarea 109.

    Lee el archivo de universo (no la DB): es el mismo que ``universe_fingerprint``
    ya consulta, así que no agrega una fuente de verdad nueva. Si no se puede leer,
    devuelve vacío — **fail-open a propósito**: no saber quién se retiró tiene que
    dejar el guard *más* estricto, no menos.
    """
    # El default se resuelve ACÁ y no en la firma: un `= LIVE_UNIVERSE_FILE` se liga
    # al importar, así que apuntar el módulo a otro universo (tests, o un universo
    # alternativo) no tendría efecto — y el guard estaría mirando un archivo distinto
    # del que el llamador cree.
    if universe_file is None:
        universe_file = LIVE_UNIVERSE_FILE
    try:
        vivos = {t.strip().upper() for t in _leer_universo(universe_file)}
    except OSError:
        return frozenset()
    if not vivos:
        return frozenset()
    return frozenset(t for t in bars_by if t.upper() not in vivos)


def announce_mixed_scale(
    bars_by: dict[str, list],
    *,
    strict: bool = False,
    file: TextIO | None = None,
) -> tuple[MixedScale, ...]:
    """Declara los frames con **dos escalas intercaladas** — Tarea 113.

    Va pegado a ``announce_continuity`` y comparte su bandera porque son el mismo
    par de preguntas sobre el medio del frame: aquélla cubre **qué barras existen**,
    ésta **cuánto valen**. Y va adentro de ``announce_artifacts`` por el motivo de
    siempre: los 26 lectores ya la llaman, así que el guard llega a los 26 sin que
    nadie tenga que acordarse de cablear uno nuevo.

    **Aborta con ``strict``**, y el impacto está medido antes de decidirlo: sobre los
    506 frames ``10y`` acusa a **uno solo** (MNST, con su split 2:1 intercalado), que
    **no está** en el universo vivo ni en el de 41 ni tuvo posición nunca. El único
    lector que lo alcanza es el T12, vía ``sp500_universe.txt``. Un frame con dos
    escalas usado en silencio es peor que una corrida frenada.
    """
    fuera = mixed_scale_frames(bars_by)
    salida = file if file is not None else sys.stdout
    if not fuera:
        print("Escala del cohorte — sin frames con escalas mezcladas.\n", file=salida)
        return fuera
    print(f"Escala del cohorte — {len(fuera)} frame(s) con DOS escalas intercaladas:", file=salida)
    for m in fuera:
        print(f"  {m}", file=salida)
    print(
        "  AVISO: no es un split sin ajustar (eso sería un escalón): son las dos "
        "escalas mezcladas adentro del mismo frame. Ningún otro guard puede verlo — "
        "las puntas están bien, las fechas están todas, y no hay otro período contra "
        "el cual cruzar la escala. Hay que RE-BAJAR el frame.\n",
        file=salida,
    )
    if strict:
        raise StaleArtifactError(
            f"{len(fuera)} frame(s) con escalas mezcladas (peor: {fuera[0].ticker}, "
            f"{fuera[0].n_pairs} saltos a factor ~{fuera[0].factor:.2f}). Re-bajar el "
            "artefacto, o strict=False declarándolo en el pre-registro."
        )
    return fuera


def announce_artifacts(
    bars_by: dict[str, list],
    *,
    max_lag_days: int = ARTIFACT_MAX_LAG_DAYS,
    strict: bool = True,
    file: TextIO | None = None,
    continuity: bool = True,
    strict_continuity: bool | None = None,
    cohort: str = COHORTE_VIVO,
) -> tuple[StaleArtifact, ...]:
    """Declara la frescura del cohorte y **falla ruidoso** si está desalineado.

    Misma política que la **T22**: un artefacto viejo no puede degradar en
    silencio. Con ``strict=False`` sólo declara — para un harness que a propósito
    corre sobre un cohorte mezclado y lo dice en su pre-registro.

    Se llama **al arrancar**, junto a ``announce()``: si la muestra está torcida,
    la corrida entera no vale y no tiene sentido pagarla antes de enterarse.

    **Arrastra el chequeo de continuidad (T110)**, y por eso va acá adentro y no
    como una llamada nueva: los **26** lectores del cohorte ya llaman a esta
    función, así que el guard llega a los 26 sin depender de que alguien se acuerde
    de cablear un segundo. Es la lección de la 97 y de la 101 aplicada al diseño en
    vez de al after.

    Las dos preguntas son distintas —la frescura mira **las puntas** (T30) y la
    continuidad mira **el medio** (T110)— pero son sobre **el mismo sustrato**, así
    que **comparten la bandera**: ``strict_continuity=None`` (el default) sigue a
    ``strict``. Eso es lo que la **tarea 111** cambió, y el motivo es concreto:
    ``strict_continuity`` era un parámetro aparte que **ningún runner podía pasar**,
    o sea que prenderlo habría dejado a los 26 sin escape. Con esto,
    ``--allow-stale-artifacts`` —la bandera que ya existe para *"corro sobre un
    sustrato torcido y lo declaro en el pre-registro"*— cubre las dos.

    Se puede forzar una u otra pasando el booleano explícito.

    ``cohort`` (**Tarea 109**) dice **de qué población habla el lector**:

      * ``COHORTE_VIVO`` (default) — se mide el universo vivo. Un artefacto congelado
        es un desalineado y aborta, como siempre. Si aparece un **retirado** acá, es
        una señal de que la población no es la que el runner cree, y **también** aborta.
      * ``COHORTE_HISTORICO`` — se mide todo lo que alguna vez se operó (los tres
        `measure_*`). Los tickers **retirados del universo vivo** se declaran con su
        fecha de congelamiento y **no** abortan: están congelados por diseño, no por
        un refresh fallido. Los que **siguen** en el universo se chequean igual.

    La diferencia no es de severidad sino de **causa**, y por eso no alcanzaba con
    ``strict=False``: aquello apaga el guard entero, esto sólo reclasifica lo que
    tiene otra explicación.
    """
    if strict_continuity is None:
        strict_continuity = strict
    fuera = stale_artifacts(bars_by, max_lag_days=max_lag_days)
    retirados: tuple[StaleArtifact, ...] = ()
    if cohort == COHORTE_HISTORICO:
        fuera_del_universo = retired_tickers(bars_by)
        retirados = tuple(s for s in fuera if s.ticker.upper() in fuera_del_universo)
        fuera = tuple(s for s in fuera if s.ticker.upper() not in fuera_del_universo)
    salida = file if file is not None else sys.stdout
    ref = cohort_end(bars_by)
    n = sum(1 for b in bars_by.values() if b)
    print(
        f"Frescura del cohorte — {n} artefactos, última barra modal {ref} "
        f"(tolerancia {max_lag_days} ruedas):",
        file=salida,
    )
    for exc in declared_exceptions(bars_by):
        print(f"  [excepción declarada] {exc}", file=salida)
        print(f"      {ARTIFACT_REFRESH_EXCEPTIONS[exc.ticker.upper()]}", file=salida)
    for r in retirados:
        # Se declara, no se silencia: la muestra ES no uniforme y el lector tiene que
        # saberlo. Lo que cambia es la CAUSA — congelado por ciclo de vida, no por un
        # refresh fallido — y por eso no aborta (tarea 109).
        print(
            f"  [retirado del universo] {r.ticker}: última barra {r.end}, "
            f"{abs(r.lag_days)} ruedas atrás del cohorte ({r.cohort_end})",
            file=salida,
        )
    if retirados:
        print(
            f"      {len(retirados)} artefacto(s) congelados porque su ticker SALIÓ del "
            f"universo vivo: nada los refresca más, y no es un refresh fallido. Este "
            f"lector declaró `cohort=historico`, así que se cuentan aparte y NO abortan.",
            file=salida,
        )
    if not fuera:
        print("  todos alineados (en las PUNTAS: ver la continuidad abajo).\n", file=salida)
        if continuity:
            announce_continuity(bars_by, strict=strict_continuity, file=salida)
            announce_mixed_scale(bars_by, strict=strict_continuity, file=salida)
        return fuera
    for s in fuera:
        print(f"  {s}", file=salida)
    print(
        f"  AVISO: {len(fuera)} artefacto(s) fuera del cohorte. La ventana que "
        f"declara `artifact_window` es min(starts)..max(ends), así que uno solo "
        f"puede correrla sin que se note (T30).\n",
        file=salida,
    )
    if continuity:
        announce_continuity(bars_by, strict=strict_continuity, file=salida)
        announce_mixed_scale(bars_by, strict=strict_continuity, file=salida)
    if strict:
        raise StaleArtifactError(
            f"{len(fuera)} artefacto(s) fuera del cohorte ({ref}): "
            + " · ".join(str(s) for s in fuera[:5])
            + ". Refrescar el cohorte (y re-anclar las constantes de reproducción) "
            "o correr con strict=False declarándolo en el pre-registro."
        )
    return fuera


# ── Cobertura del store de señales PIT — Tarea 86 (PITCOV-CONSUMIDOR) ────────
#
# ``announce_artifacts`` mira **las barras**. El store de señales es el **otro**
# sustrato compartido, y hasta la 86 nadie lo miraba desde el lado del consumidor:
# la tarea 69 arregló el **productor** —``pending_dates`` decide por fechas, y su
# docstring dice que ``complete`` "ya no alcanza solo"— pero esa función vive sólo
# en los dos ``precompute_*``. Los seis sitios consumidores hacían
# ``if not blob.get("complete")`` y nada más.
#
# El flag **sí puede quedar corto**: se escribe al terminar un barrido y nada lo
# invalida cuando el frame rueda. Así que un runner podía **pasar el guard del
# cohorte y correr igual sobre una muestra encogida** — que es lo que pasó el
# 2026-09-01 (el universo vivo se movió de 141.777 a 142.670 entradas y hubo que
# re-medir 17 constantes publicadas, tarea 68).


class SignalStoreGapError(RuntimeError):
    """Un harness arrancó con el store de señales PIT más corto que su cohorte (T86)."""


# Los dos motivos por los que un ticker de `bars_by` no tiene señal precomputada.
# Van separados del "el store llega hasta X" porque **la acción es distinta**: uno se
# arregla corriendo `precompute_pit_signals.py` y el otro migrando o borrando el
# archivo. `_load_existing` devuelve `{}` por tres causas —archivo ausente, JSON
# ilegible y `schema_version` distinta— y las últimas dos son indistinguibles desde
# afuera, así que se agrupan y se nombran por lo que se puede afirmar (tarea 105).
SIN_ARTEFACTO = "no hay artefacto"
ARTEFACTO_ILEGIBLE = "el artefacto existe pero no se puede leer (JSON roto o schema viejo)"
# Cuarto estado — tarea 117. Si el store llega hasta la ÚLTIMA barra y aun así
# faltan fechas, el hueco es **interior**: no viene corriendo detrás, le metieron
# una barra HACIA ATRÁS. Es lo que dejó la reparación de la 111 al insertar el
# 2026-08-28 en 457 artefactos sin recomputar la señal. Decir "el store llega al
# …" ahí manda a leerlo como atraso de cola y tapa la causa.
HUECO_INTERIOR = "HUECO INTERIOR"


def signal_store_gaps(bars_by: dict[str, list], period: str, warmup: int) -> dict[str, tuple[int, str]]:
    """``{ticker: (fechas sin cubrir, motivo)}`` — vacío si el store cubre todo.

    El segundo campo es **la última fecha cubierta** cuando el store viene corriendo
    detrás, y un **motivo** en los otros tres casos: sin artefacto, artefacto
    ilegible, o ``HUECO_INTERIOR`` (tarea 117) cuando el store llega hasta la última
    barra y aun así faltan fechas — o sea que a alguien le insertaron una barra
    vieja después del precómputo. Los cuatro piden acciones distintas.

    Compara contra las **fechas crudas** del artefacto, no contra las señales que
    el loader se queda: los loaders filtran a señal *truthy*
    (``if sv[0]``), así que una fecha evaluada sin señal **no está** en su
    ``sigs_by``. Compararlo contra eso reportaría un hueco por cada día sin BUY —
    o sea, casi todos.

    Y compara contra **las barras que el runner va a usar**, no contra el Parquet:
    es la muestra real de la corrida, y así el chequeo no depende de que el loader
    haya descartado alguna fila malformada.
    """
    from data.senales_pit import _load_existing, _out_path

    faltantes: dict[str, tuple[int, str]] = {}
    for t, bars in bars_by.items():
        if not bars or len(bars) <= warmup:
            continue
        ruta = _out_path(t, period, warmup)
        blob = _load_existing(ruta)
        cubiertas = set(blob.get("signals") or {})
        if not cubiertas:
            # **NO se saltea (tarea 105).** El `continue` que había acá decía
            # *«sin artefacto: el loader ya lo excluye y lo reporta como missing»*, y
            # ese razonamiento **se refuta solo**: si el ticker llegó hasta acá es
            # porque está en `bars_by`, o sea que el loader **no** lo excluyó. El
            # skip sólo se dispara en el único caso donde su premisa es falsa.
            #
            # Y no es hipotético: `run_insider_cluster_replay_t12.load_bars` deja el
            # ticker en `bars_by` con `sigs_by[t] = {}` y lo corre **ATR-only en
            # silencio** — lo dice su propio comentario de la 88, veinte líneas más
            # abajo, en sentido contrario a éste.
            #
            # El motivo se distingue porque la acción es distinta: sin archivo hay
            # que correr el precompute; con archivo ilegible (JSON roto o
            # `schema_version` vieja, las otras dos causas por las que
            # `_load_existing` devuelve `{}`) hay que migrar o borrar.
            faltantes[t] = (
                len(bars) - warmup,
                SIN_ARTEFACTO if not ruta.exists() else ARTEFACTO_ILEGIBLE,
            )
            continue
        sin_cubrir = [b[0] for b in bars[warmup:] if b[0] not in cubiertas]
        if sin_cubrir:
            ultima = max(cubiertas)
            # Atraso de cola vs hueco interior (tarea 117): los separa comparar el
            # final del store contra la última barra, y la distinción importa porque
            # la CAUSA es otra — atrás es "no se corrió el precómputo todavía";
            # agujereado es "alguien insertó una barra vieja después del precómputo".
            if ultima >= bars[-1][0]:
                faltantes[t] = (
                    len(sin_cubrir),
                    f"{HUECO_INTERIOR} desde {sin_cubrir[0]} — el store llega al {ultima}, "
                    f"o sea hasta la última barra: esa fecha se insertó DESPUÉS del precómputo",
                )
            else:
                faltantes[t] = (len(sin_cubrir), ultima)
    return faltantes


def announce_signal_store(
    bars_by: dict[str, list],
    period: str,
    warmup: int,
    *,
    strict: bool = True,
    file: TextIO | None = None,
) -> dict[str, tuple[int, str]]:
    """Declara la cobertura del store de señales y **falla ruidoso** si está corto.

    Se llama **al arrancar**, junto a ``announce_artifacts``: los dos preguntan lo
    mismo —*¿la muestra es la que digo que es?*— sobre los dos sustratos
    compartidos. En el caso sano imprime una línea y sigue.
    """
    salida = file if file is not None else sys.stdout
    faltantes = signal_store_gaps(bars_by, period, warmup)
    n = sum(1 for b in bars_by.values() if b)
    if not faltantes:
        print(f"Cobertura del store de señales — {n} tickers, sin fechas pendientes.\n", file=salida)
        announce_inert_members(bars_by, period, warmup, file=salida)
        return faltantes
    announce_inert_members(bars_by, period, warmup, file=salida)
    peor = sorted(faltantes.items(), key=lambda kv: -kv[1][0])
    print(
        f"Cobertura del store de señales — {len(faltantes)} de {n} tickers con fechas "
        f"SIN señal precomputada:",
        file=salida,
    )
    for t, (cuantas, detalle) in peor[:5]:
        # El segundo campo es una fecha ("el store llega al …") o un motivo, según
        # si hay artefacto o no. Distinguirlos importa porque la acción difiere.
        es_motivo = detalle in (SIN_ARTEFACTO, ARTEFACTO_ILEGIBLE) or detalle.startswith(HUECO_INTERIOR)
        como = detalle if es_motivo else f"el store llega al {detalle}"
        print(f"  {t}: faltan {cuantas} fecha(s); {como}", file=salida)
    print(
        "  AVISO: esas fechas quedan sin señal, así que la corrida mide sobre una "
        "muestra MÁS CHICA que la que declara. Corré scripts/precompute_pit_signals.py.\n",
        file=salida,
    )
    if strict:
        raise SignalStoreGapError(
            f"{len(faltantes)} ticker(s) con el store de señales corto "
            f"(peor: {peor[0][0]} con {peor[0][1][0]} fechas). Correr "
            "scripts/precompute_pit_signals.py, o strict=False declarándolo en el pre-registro."
        )
    return faltantes


class InertMember(NamedTuple):
    """Un miembro del cohorte que **no puede producir ni una entrada** — tarea 156.

    ``n_bars`` son las barras que el runner efectivamente cargó y ``warmup`` el
    calentamiento que pide: con ``n_bars <= warmup`` no hay una sola fecha evaluable.
    ``pit_n_bars`` es lo que el artefacto PIT **declara** — cuando difiere de ``n_bars``
    el artefacto está describiendo un frame que ya no existe.
    """

    ticker: str
    n_bars: int
    warmup: int
    pit_n_bars: int | None

    def __str__(self) -> str:
        pit = "" if self.pit_n_bars is None else f"; su artefacto PIT declara {self.pit_n_bars}"
        return f"{self.ticker}: {self.n_bars} barras con warmup {self.warmup} ⇒ 0 entradas{pit}"


def inert_members(bars_by: dict[str, list], period: str, warmup: int) -> tuple[InertMember, ...]:
    """Los miembros del cohorte que **cuentan como población y no aportan nada**.

    **Tarea 156, y el caso que la abrió es real:** Yahoo corrompió el registro de AVB y
    su frame pasó de ~2.500 barras a **27**, con el artefacto PIT declarando todavía
    ``n_bars: 2514, complete: True``. Con 27 barras y warmup 250 no hay una sola entrada
    posible — pero el ticker sigue en ``bars_by``, así que la población dice **127** y
    ninguna línea aclara que uno de esos 127 es inerte.

    **Y los dos guards que uno esperaría que lo vieran, no lo ven, por diseño:**

    * ``signal_store_gaps`` **saltea** al que tiene ``len(bars) <= warmup`` — correcto
      para lo suyo (no hay fechas que precomputar), pero deja al miembro invisible;
    * ``stale_artifacts`` no lo mira porque AVB está en ``ARTIFACT_REFRESH_EXCEPTIONS``,
      que es lo que evita que alguien lo "arregle" refrescándolo (refrescar fue lo que
      destruyó su histórico).

    Esto **declara, no aborta**, y es deliberado: el frame no se puede reparar desde acá
    —el proveedor devuelve 27 filas para cualquier período— así que abortar convertiría
    una situación conocida en un bloqueo de todas las corridas. Sacarlo del universo es
    la decisión de fondo (tarea 156) y mueve la población de 127 a 126, o sea que obliga
    a re-anclar: no es un efecto lateral de un chequeo.
    """
    from data.senales_pit import _load_existing, _out_path

    out: list[InertMember] = []
    for t, bars in sorted(bars_by.items()):
        n = len(bars) if bars else 0
        if n > warmup:
            continue
        blob = _load_existing(_out_path(t, period, warmup))
        declaradas = blob.get("n_bars") if isinstance(blob, dict) else None
        out.append(InertMember(t, n, warmup, declaradas if isinstance(declaradas, int) else None))
    return tuple(out)


def announce_inert_members(
    bars_by: dict[str, list],
    period: str,
    warmup: int,
    *,
    file: TextIO | None = None,
) -> tuple[InertMember, ...]:
    """Imprime los miembros inertes. En el caso sano **no imprime nada** (tarea 156).

    Va pegado a ``announce_signal_store`` porque las dos preguntan por el sustrato PIT y
    comparten ``period``/``warmup``; y va **adentro** de esa llamada, y no como una
    tercera, para que la declaración llegue a los 21 runners sin editar 21 archivos.
    """
    salida = file if file is not None else sys.stdout
    inertes = inert_members(bars_by, period, warmup)
    if not inertes:
        return inertes
    print(f"Miembros INERTES del cohorte — {len(inertes)} de {len(bars_by)}:", file=salida)
    for m in inertes:
        print(f"  {m}", file=salida)
    print(
        "  AVISO: cuentan en la población declarada y no aportan ni una entrada. La "
        "corrida es válida —miden lo que miden—, pero el `n_tickers` de arriba dice "
        "más de lo que efectivamente participa (tarea 156).\n",
        file=salida,
    )
    return inertes


@dataclass(frozen=True)
class ArtifactPopulation:
    """La **muestra** sobre la que corrió un harness — **Tarea 52 (REPRO-POP)**.

    La ventana dice *cuándo*; la población dice *sobre qué*. Dos corridas pueden
    compartir la ventana al día y aun así medir cosas distintas porque una corrió
    sobre 127 tickers y la otra sobre 41: ahí un desajuste **no** es evidencia de
    que cambió la cañería, y tratarlo como tal invalida corridas buenas (que es el
    defecto de la 48 por el otro eje).

    ``n_entries`` es opcional: las anclas compartidas declaran universo y tickers
    (que no dependen de la config del runner) y cada corrida declara además sus
    entradas, que sí dependen de ``cap_days``, gates y demás.
    """

    universe_file: str
    n_tickers: int
    n_entries: int | None = None
    tickers_fp: str | None = None

    def __str__(self) -> str:
        entradas = f", {self.n_entries} entradas" if self.n_entries is not None else ""
        return f"{self.universe_file} ({self.n_tickers} tickers{entradas})"

    def same_universe_as(self, other: ArtifactPopulation) -> bool:
        """¿Las dos corridas miraron el **mismo conjunto de tickers**?

        Es el eje categórico: si difiere, el ancla se midió sobre otra cosa y no
        hay nada que reproducir (``REPRO_NA``).

        **Compara los DOS ejes, y ninguno reemplaza al otro** (tareas 87 y 100).
        Son preguntas distintas sobre la misma muestra:

        * ``tickers_fp`` — *¿el universo DECLARADO es el mismo?* Es la huella del
          **archivo** (ver ``universe_fingerprint``, que documenta por qué esa y no
          otra). La agregó la 87: sin ella, cambiar un ticker por otro dejaba
          ``127 == 127`` y la corrida seguía afirmando *"MISMA muestra"*. Y no es
          hipotético — ``scripts/refresh_live_universe.py`` regenera el archivo
          **en el lugar**, con el mismo nombre.
        * ``n_tickers`` — *¿cargó la misma cantidad?* Es el eje que ve un
          **encogimiento de carga**: el archivo intacto, pero 98 de 127 tickers
          efectivamente cargados (un Parquet faltante, un artefacto PIT incompleto).
          La huella **no puede verlo**, porque sale del archivo.

        **Por qué esto es un arreglo y no una preferencia (tarea 100).** La 87 puso
        la huella en un ``if`` que **devolvía** — o sea que cuando las dos partes la
        declaran, el conteo **no se mira**. Y las dos siempre la declaran:
        ``HarnessConfig.population()`` la setea siempre y las anclas compartidas la
        traen hardcodeada, así que el ``return self.n_tickers == other.n_tickers``
        de abajo quedó **inalcanzable en el camino vivo**. Peor: la justificación
        escrita para elegir la semántica del archivo se apoya explícitamente en que
        *"el eje «qué cargó» ya lo lleva ``n_tickers``, por separado"* — y eso dejó
        de ser cierto **en el mismo commit**. Medido: una corrida sobre 98 tickers
        contra el ancla de 127 daba ``same_universe_as → True`` y
        ``reproduction_check → REPRO_OK``; antes de la 87 daba ``REPRO_NA``.

        El fallback al conteo sigue existiendo para cuando **alguna** de las dos no
        declara huella (poblaciones armadas a mano en tests, anclas viejas).
        """
        if self.universe_file != other.universe_file:
            return False
        if self.n_tickers != other.n_tickers:
            return False
        if self.tickers_fp is not None and other.tickers_fp is not None:
            return self.tickers_fp == other.tickers_fp
        return True

    def matches(self, other: ArtifactPopulation) -> bool:
        """Misma muestra: mismo universo y —cuando **las dos** lo declaran— mismas
        entradas. Si una de las dos no declara ``n_entries``, no se lo compara: no
        se puede acusar por un dato que nadie publicó."""
        if not self.same_universe_as(other):
            return False
        if self.n_entries is None or other.n_entries is None:
            return True
        return self.n_entries == other.n_entries


def tickers_fingerprint(tickers) -> str:
    """Huella corta y estable del **conjunto** de tickers (tarea 87).

    Doce hex de un SHA-256 sobre los nombres ordenados. Corta a propósito: entra
    en una línea de banner y en una constante sin volverla ilegible, y para lo que
    hace —distinguir un conjunto de otro— doce hex son de sobra.

    Estable a propósito: **ordenada**, así que no depende del orden en que el
    loader haya recorrido el universo, y sobre los nombres en mayúscula, así que
    no depende de cómo los haya escrito el archivo.
    """
    import hashlib

    nombres = sorted({str(t).strip().upper() for t in tickers if str(t).strip()})
    return hashlib.sha256(",".join(nombres).encode("utf-8")).hexdigest()[:12]


@lru_cache(maxsize=32)
def universe_fingerprint(universe_file: str) -> str | None:
    """Huella del **archivo de universo**, o ``None`` si no se puede leer.

    **Una sola semántica, a propósito** (tarea 87): la huella es del universo
    *declarado* —el archivo—, no del conjunto que efectivamente cargó. Las dos
    tentaciones se descartaron por esto:

    * el conjunto **cargado** cambiaría con una falla transitoria de carga, y eso
      no es un cambio de universo — es un hipo. El eje "qué cargó" ya lo lleva
      ``n_tickers``, por separado.
    * tener **las dos** huellas sería dos fuentes de verdad para la misma
      pregunta, que es justo el defecto que esta tarea vino a cerrar.

    Fail-open a ``None`` (archivo inexistente, permisos): sin huella el chequeo
    cae al conteo, que es el comportamiento previo. Un guard que revienta por no
    poder leer un archivo de universo sería peor que el defecto.
    """
    try:
        tickers = _leer_universo(universe_file)
    except OSError:
        return None
    return tickers_fingerprint(tickers) if tickers else None


def parse_universe_file(path: Path) -> list[str]:
    """Los tickers de un archivo de universo: uno por línea, ``#`` es comentario, se
    admiten comas dentro de una línea. Uppercase y deduplicado preservando el orden.

    ``utf-8-sig`` y **no** ``utf-8``: PowerShell 5.1 —el shell de la máquina de Chapa—
    escribe UTF-8 **con BOM** por default (``Out-File``, ``Set-Content -Encoding utf8``),
    y con ``utf-8`` pelado el BOM se pega al primer ticker (``\\ufeffABBV``), que después
    no encuentra su artefacto PIT y **se cae del universo con un simple AVISO**. Sin BOM
    el comportamiento es idéntico. Tarea **41**, que lo pagó con un ticker.

    **Tarea 161 — por qué esto vive acá y no en siete lugares.** Había **siete** copias de
    esta función y el ``utf-8-sig`` de la 41 estaba en **una**: las otras seis leían con
    ``utf-8`` pelado (``harness_walkforward``, ``prefetch_harness_cache``,
    ``run_cross_sectional_validation``, ``run_dd_breaker_validation``,
    ``run_switcher_validation``, ``run_walkforward_power``). Medido antes de unificar: sobre
    los 5 archivos de universo del repo las siete daban **cero diferencias** —así que
    consolidar no movió ninguna muestra— y con un BOM sólo la canónica devolvía ``ABBV``.

    La que más pesaba era ``prefetch_harness_cache``, que baja el cache del cohorte y cuyo
    propio docstring dice que existe porque *«el harness descarta tickers en silencio y
    sigue con un universo más corto»*: perder el primero por un BOM es ese mismo modo de
    falla, un nivel antes.

    Va en este módulo porque es donde viven las **poblaciones** (tarea 158) y es sólo-stdlib,
    así que cualquier runner puede importarlo sin arrastrar dependencias.
    """
    tickers: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "#" in line:
            line = line.split("#", 1)[0]
        for tok in line.strip().split(","):
            t = tok.strip().upper()
            if t:
                tickers.append(t)
    seen: set[str] = set()
    out: list[str] = []
    for t in tickers:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _leer_universo(universe_file: str) -> list[str]:
    """Los tickers declarados en un archivo de universo, por ruta **relativa al repo**.
    Levanta ``OSError`` si no se puede leer — cada caller decide su fail-open, que no es
    el mismo para todos.

    Se extrajo de ``universe_fingerprint`` cuando la tarea 109 necesitó el **conjunto**
    y no la huella: tener el parseo dos veces era garantizar que se separaran (el
    ``utf-8-sig`` de la 41 y el descarte de comentarios se habrían duplicado).

    **Tarea 177 — y se separaron igual, en el eje que quedaba.** Esto tenía su propio
    parseo, que **no** partía por comas, **no** hacía uppercase y **no** deduplicaba;
    ``parse_universe_file`` —el de los runners— hace las tres. O sea dos lecturas del
    mismo formato con reglas distintas, y coincidiendo **sólo** porque ningún archivo de
    universo del repo tiene una coma ni una minúscula (medido: ``comas=0`` en los cinco).

    **De esas tres diferencias sólo UNA llegaba a algo, y eso se midió en vez de suponerse.**
    ``tickers_fingerprint`` hace ``sorted({... .upper()})`` y ``retired_tickers`` hace
    ``{t.strip().upper() for t in ...}``: los dos consumidores **absorben caso, duplicados y
    orden** por su cuenta, así que en esos ejes las dos semánticas eran indiferentes.

    El eje que **sí** llegaba es el **split por comas**. El día que alguien escribiera dos
    tickers en una línea —que el formato **admite** y ``parse_universe_file`` documenta— esto
    habría devuelto ``'AAPL, MSFT'`` como **un** elemento: la huella contaría 1 donde el
    harness carga 2, y ``retired_tickers`` reportaría a los dos como retirados. Con eso una
    corrida podría declararse sobre otro universo del que midió. La forma de la **52**
    (*consciente de la ventana pero no de la población*) un nivel más abajo — un eje, no tres.

    **Ahora delega, y eso se pudo hacer porque se midió primero:** las huellas de los 5
    universos del repo son **byte-idénticas** con el parseo unificado, así que el cambio es
    demostrablemente neutro para la muestra y no hace falta re-anclar nada.
    """
    return parse_universe_file(_REPO_ROOT / universe_file)


def artifact_population(
    universe_file: str,
    bars_by: dict[str, list] | None = None,
    *,
    n_tickers: int | None = None,
    n_entries: int | None = None,
) -> ArtifactPopulation:
    """Población de una corrida.

    Lee el archivo de universo para la huella (cacheado, y fail-open a ``None`` si
    no se puede leer); el resto es puro. Decía *"pura, sin I/O"* y dejó de serlo
    en la tarea 87 — se corrige acá en vez de dejar el claim viejo.

    ``n_tickers`` sale de ``bars_by`` si no se lo pasa explícito (los tickers que
    efectivamente cargaron, que es lo que ``announce()`` ya imprime, y no los que
    el archivo de universo pretendía).

    La **huella** (tarea 87) sale del **archivo de universo**, NO de ``bars_by``.
    Ese es el punto: son dos ejes distintos y cada uno contesta lo suyo — la huella
    dice *"¿el universo declarado es el mismo?"* y ``n_tickers`` dice *"¿cargó la
    misma cantidad?"*. ``same_universe_as`` compara **los dos**.

    **CORREGIDO 2026-09-03 (tarea 100).** Acá decía que la huella era *"la de los
    tickers que **efectivamente cargaron**, no la del archivo"*, y era **falso**: la
    línea de abajo llama ``universe_fingerprint(universe_file)`` **ignorando
    ``bars_by``** para la huella. La semántica correcta —y deliberada— está
    documentada en ``universe_fingerprint``; este docstring y el de
    ``same_universe_as`` decían lo contrario, así que dos de las tres puntas
    mandaban al próximo lector a arreglar la punta equivocada.
    """
    if n_tickers is None:
        n_tickers = len(bars_by or {})
    return ArtifactPopulation(universe_file, n_tickers, n_entries, universe_fingerprint(universe_file))


# Estados de ``reproduction_check``.
REPRO_OK = "OK"
REPRO_FAIL = "FALLA"
REPRO_INDETERMINATE = "INDETERMINADO"
# Cuarto estado (Tarea 52): el ancla se midió sobre **otra población**, así que el
# chequeo no aplica. NO cuenta como OK — una corrida cuyo sanity de reproducción
# no aplica no reprodujo nada y no puede dictar veredicto por ese lado.
REPRO_NA = "NO APLICA"


def reproduction_check(
    measured: float | None,
    expected: float,
    *,
    tol: float,
    current: ArtifactWindow | None = None,
    measured_on: ArtifactWindow | str | None = None,
    population: ArtifactPopulation | None = None,
    measured_over: ArtifactPopulation | None = None,
) -> tuple[str, str]:
    """Sanity de reproducción consciente de la **ventana** (T48) y de la
    **población** (T52).

    Devuelve ``(estado, motivo)`` con cuatro estados posibles:

    * ``REPRO_OK`` — el número reproduce dentro de ``tol``.
    * ``REPRO_NA`` — el ancla se midió sobre **otro universo** ⇒ no hay nada que
      reproducir. No cuenta como OK, pero tampoco acusa a nadie.
    * ``REPRO_FAIL`` — no reproduce **y la muestra es la misma** —misma ventana y
      misma población— ⇒ cambió algo en la cañería, que es exactamente lo que el
      sanity existe para detectar. La corrida es INVÁLIDA.
    * ``REPRO_INDETERMINATE`` — no reproduce **y la muestra se movió, o no se sabe
      cuál era** ⇒ el chequeo **no puede distinguir** un cambio de cañería de un
      refresh de artefactos o de un cambio de muestra, así que no afirma ninguna de
      las dos cosas. Quien corra tiene que re-medir la referencia sobre la muestra
      nueva antes de sacar conclusiones.

    ``measured_on`` es la ventana y ``measured_over`` la población con las que se
    midió ``expected``; ``current`` y ``population`` son las de esta corrida. Si
    alguna de las dos referencias no se declara, un desajuste no puede atribuirse y
    sale ``INDETERMINADO``: **el default es no acusar a la cañería sin evidencia**,
    y para acusar hacen falta los dos ejes (una corrida sobre otro universo tiene
    la misma ventana que ésta, y aun así no dice nada de la cañería).
    """
    # El eje categórico va primero: si el ancla se midió sobre otro universo, no
    # hay desajuste que interpretar — ni siquiera un brazo que no corrió.
    if (
        population is not None
        and measured_over is not None
        and not population.same_universe_as(measured_over)
    ):
        return REPRO_NA, (
            f"la referencia se midió sobre {measured_over}; esta corrida usa "
            f"{population}. El ancla no aplica (tarea 52): re-medila sobre esta "
            f"población si querés un sanity de reproducción acá."
        )
    if measured is None:
        return REPRO_FAIL, "no se midió el brazo de reproducción"
    if abs(measured - expected) <= tol:
        return REPRO_OK, f"{measured:.4f} vs {expected:.4f} (tol {tol:.4f})"
    same_window = measured_on is not None and current is not None and str(measured_on) == str(current)
    same_population = (
        population is not None and measured_over is not None and population.matches(measured_over)
    )
    detail = f"{measured:.4f} vs {expected:.4f} esperado (tol {tol:.4f})"
    # Para ACUSAR a la cañería hacen falta las dos mitades de "misma muestra", y
    # la de entradas tiene que haberse podido **comparar de verdad** (tarea 87).
    # `matches()` devuelve True cuando alguna de las dos no declara `n_entries`
    # —"no se puede acusar por un dato que nadie publicó"—, pero ese True entraba
    # acá como si fuera evidencia: no-declarar volvía al chequeo **más** confiado,
    # exactamente al revés de su objetivo. Y las dos anclas compartidas no lo
    # declaran, así que ésta era la rama por default.
    entradas_comparables = (
        population is not None
        and measured_over is not None
        and population.n_entries is not None
        and measured_over.n_entries is not None
    )
    if same_window and same_population and entradas_comparables:
        return REPRO_FAIL, (
            f"{detail} — MISMA muestra (ventana {current} · población {population}) ⇒ cambió la cañería"
        )
    if same_window and same_population:
        return REPRO_INDETERMINATE, (
            f"{detail} — misma ventana ({current}) y mismo universo ({population}), pero "
            f"la referencia NO declara sus entradas, así que no se puede confirmar que la "
            f"muestra sea la misma (tarea 87). Para poder acusar a la cañería, el ancla "
            f"tiene que declarar `n_entries`."
        )
    if not same_window:
        movida = (
            f"la ventana se movió ({measured_on} → {current})"
            if measured_on
            else "la referencia no declara sobre qué ventana se midió"
        )
        return (
            REPRO_INDETERMINATE,
            f"{detail} — {movida}: el chequeo no distingue cañería de refresh de "
            f"artefactos (tarea 48). Re-medí la referencia sobre la ventana actual "
            f"({current}) antes de sacar conclusiones.",
        )
    cambio = (
        f"cambió la muestra dentro del universo ({measured_over} → {population})"
        if measured_over is not None and population is not None
        else "la referencia no declara sobre qué población se midió"
    )
    return (
        REPRO_INDETERMINATE,
        f"{detail} — MISMA ventana ({current}) pero {cambio}: el chequeo no "
        f"distingue cañería de cambio de muestra (tarea 52). Re-medí la referencia "
        f"sobre esta población antes de sacar conclusiones.",
    )


@dataclass(frozen=True)
class HarnessConfig:
    """La config con la que efectivamente corre un harness."""

    # ``None`` ⇒ el harness no simula cartera (ver ``per_trade``, tarea 116).
    max_positions: int | None
    universe_file: str
    n_tickers: int
    # Config con la que corrió el veredicto ya publicado de esa tarea, si lo hay.
    # Sirve para que el banner avise que un default nuevo no lo reproduce.
    verdict_max_positions: int | None = None
    # Regla de salida simulada (Tareas 26b/33). Los defaults son los de
    # ``replay_cycle``, así que un runner que no los pase declara lo que corre.
    eval_mode: str = "close"
    fill_mode: str = HARNESS_FILL_MODE
    # Gates de re-entrada del engine modelados o no (Tarea 34). El default espeja
    # el de ``portfolio_sim.simulate_portfolio``, así que un runner que no lo pase
    # declara lo que realmente corre.
    live_gates: bool = False
    # Ventana efectiva de los artefactos (Tarea 48). ``None`` ⇒ el runner no la
    # declaró, y el banner lo dice en vez de callarse.
    window: ArtifactWindow | None = None
    # Política de salida simulada (Tarea 92). Los defaults **espejan los de
    # ``AtrParams``**, así que un runner que no los pase declara exactamente lo que
    # corre — mismo criterio que ``eval_mode``/``fill_mode``/``live_gates``. Eso es
    # lo que hace que el desvío se declare **sin tocar los 21 runners**.
    atr_stop_mult: float = 2.0
    atr_trail_mult: float | None = None
    # Sizing y gates vivos que el runner declara modelar (Tareas 94, 95, 96). El
    # default es ``False`` porque **ningún runner los modela hoy**, así que un
    # runner que no diga nada declara exactamente lo que corre — mismo criterio
    # que ``live_gates``.
    models_vol_overlay: bool = False
    models_regime_scale: bool = False
    models_earnings_blackout: bool = False
    # Tarea 131 — mismo criterio y mismo default: el screen E1b dropea candidatos de
    # BUY en vivo desde el 2026-09-07 y ningún runner lo modela.
    models_universe_screen: bool = False
    # Tarea 464 — ¿las compras escaladas del mismo día reciben la misma tajada, como en vivo
    # (``simulate_portfolio(tajada_del_dia=True)``)? Default ``False``: es lo que corre todo lo
    # publicado, y un runner que no diga nada declara eso.
    tajada_del_dia: bool = False
    # Tarea 468 — el costo por lado (comisión + slippage) con que corre el runner. El default es el
    # de `CostModel()`, que es con el que corrió todo lo publicado, así que un runner que no diga
    # nada declara lo que corre.
    costo_por_lado: float = HARNESS_DEFAULT_COST_PER_SIDE
    # Tarea 471 — ¿el pick que frena un gate se queda con su lugar ese día, como en vivo
    # (``simulate_portfolio(lugar_del_bloqueado=True)``)? Default ``False``: lo publicado le da el
    # lugar al siguiente candidato.
    models_lugar_del_bloqueado: bool = False
    # Tarea 473 — ¿los candidatos del día se ordenan como en vivo (``rank_score=orden_del_vivo(...)``)?
    # Default ``False``: ``simulate_portfolio`` sin ``rank_score`` los procesa en orden alfabético, que
    # es lo que corrió todo lo publicado.
    orden_del_vivo: bool = False
    # Tarea 470 — ¿la caja cobra interés (``simulate_portfolio(tasa_caja=...)``)? Default ``False``:
    # es lo que corre todo lo publicado y lo que hace la cuenta paper, que la deja al 0%.
    interes_caja: bool = False

    # Espaciado de las entradas, en ruedas por ticker (Tarea 119). ``None`` ⇒ el
    # runner no lo declaró y el banner lo dice; los que arman con ``buy_entries``
    # (una entrada por barra con BUY) **no tienen** espaciado y ``None`` es correcto
    # para ellos. Sólo lo pasan los que usan ``build_entries``, porque es ahí donde
    # el costo declarado de los gates deja de ser el suyo.
    entry_spacing: int | None = None

    # Harness SIN cartera — Tarea 116. `run_scaleout_replay_t7` replaya cada entrada
    # con `replay_cycle` a `--notional` fijo y capital ilimitado: no hay slots, ni
    # cash, ni competencia por el turno. Con `True` el banner **saltea** los desvíos
    # que sólo existen si hay cartera y **cambia** el de los gates de re-entrada, que
    # ahí no es "no se modela" sino "no es modelable" — y esa diferencia es el punto.
    per_trade: bool = False

    @property
    def effective_trail_mult(self) -> float:
        """Espeja ``AtrParams.effective_trail_mult``: sin trail propio, manda el stop."""
        return self.atr_stop_mult if self.atr_trail_mult is None else self.atr_trail_mult

    @property
    def hard_stop_on(self) -> bool:
        """¿El stop duro puede disparar? El harness lo apaga con un múltiplo enorme."""
        return self.atr_stop_mult < NO_STOP_MULT

    def population(self, n_entries: int | None = None) -> ArtifactPopulation:
        """La población de esta corrida (Tarea 52), para el sanity de reproducción.

        Sale de lo que el banner ya declara —universo y tickers cargados— más las
        entradas, que el runner recién conoce después de armarlas.

        Lleva además la **huella del universo** (tarea 87). Sin esto el arreglo
        quedaba **inerte en producción**: cuatro de los ocho call sites del sanity
        construyen su población por acá, y sin huella `same_universe_as` cae al
        conteo — o sea al defecto que la tarea vino a cerrar."""
        return ArtifactPopulation(
            self.universe_file,
            self.n_tickers,
            n_entries,
            universe_fingerprint(self.universe_file),
        )


def exit_rule_line(eval_mode: str = "close", fill_mode: str = HARNESS_FILL_MODE) -> str:
    """Una línea que dice **qué regla de salida** se está simulando.

    Se imprime siempre (aunque no hubiera desvíos) porque las dos mitades —contra
    qué precio se decide la barrera y a qué precio se llena— son las que la serie
    T7→T26 arrastró sin nombrar, y la segunda ni siquiera estaba en el banner.
    Toma los modos sueltos (y no un ``HarnessConfig``) para que la use también el
    T7, que corre con capital ilimitado y no tiene config de cartera.
    """
    decide = PIT_EXIT_EVAL_DESC if eval_mode == "close" else TOUCH_EXIT_EVAL_DESC
    fill = (
        "al precio que tomó la decisión"
        if fill_mode == HARNESS_FILL_MODE
        else "orden en reposo en el nivel (LEGACY)"
    )
    return f"Regla de salida simulada: barrera decidida al {decide} · fill {fill}"


def _reentry_population_note(cfg: HarnessConfig) -> str:
    """De qué población sale el costo de los gates, y si es la de ``cfg`` — Tarea 119.

    El 21-36% de la T34 se midió sobre entradas **sin espaciar**. Un harness que las
    espacia tiene un desvío ~30x más chico y **Gate 5b estructuralmente inerte**, así
    que leer aquel número como propio lleva a la conclusión opuesta a la correcta.

    La comparación ``entry_spacing >= LIVE_CHURN_LOOKBACK_DAYS`` es **conservadora**:
    el espaciado está en **ruedas** y la ventana del churn en **días calendario**, y N
    ruedas abarcan siempre >= N días. Así que cuando da True, que Gate 5b no pueda
    disparar es una cota dura, no una estimación.
    """
    if cfg.entry_spacing is None:
        return REENTRY_GATES_POPULATION_DESC
    if cfg.entry_spacing >= LIVE_CHURN_LOOKBACK_DAYS:
        return REENTRY_GATES_SPACED_DESC.format(
            spacing=cfg.entry_spacing,
            churn=LIVE_CHURN_MAX_CYCLES,
            lookback=LIVE_CHURN_LOOKBACK_DAYS,
        )
    return REENTRY_GATES_POPULATION_DESC


class Deviation(NamedTuple):
    """Un desvío: su **clave estable** y su prosa.

    La clave existe por la tarea **152**. Antes ``deviations()`` devolvía sólo texto
    y **todos** sus consumidores lo filtraban por substring, así que agregar un
    desvío tenía radio de impacto desconocido: la línea del screen de universo
    (tarea 131) dice *«screen de **universo**»* y con eso rompió
    ``test_watchlist_size_t89.py``, cuyo filtro era ``"universo" in d`` y estaba
    buscando el desvío de **tamaño** del universo, que es otro.

    Los dos fallos de ese día se vieron porque eran tests. Un consumidor que **no**
    falle —un filtro que empiece a agarrar de más y siga verde— declara el desvío
    equivocado en un pre-registro, que es la clase de defecto que la tarea 92 costó
    **7,16 pp de CAGR**.

    La clave es parte del contrato: se elige una vez y no se toca. El texto puede
    reescribirse libremente.
    """

    clave: str
    texto: str


def adv_cap_desc() -> str:
    """El texto del desvío `adv_cap` (tarea 184), con los números derivados de las constantes.

    El umbral de mordida y el múltiplo del capital **se calculan**, no se escriben: son dos
    números que un refresh mueve juntos, y escritos a mano derivan por separado.
    """
    umbral = LIVE_ADV_CAP_PCT * ADV_CAP_MIN_ADV_DOLLARS
    return (
        f"NO se modela el cap de liquidez por ADV (Gate 3b, {100 * LIVE_ADV_CAP_PCT:.0f}% del "
        f"ADV$ reciente): en vivo trima cada BUY y el harness entra a tamaño completo. Hoy es "
        f"INERTE: el ADV$ más bajo del universo de referencia en toda la ventana es "
        f"${ADV_CAP_MIN_ADV_DOLLARS / 1e6:.1f}M ({ADV_CAP_MIN_ADV_TICKER}, {ADV_CAP_MIN_ADV_DATE}), "
        f"así que muerde recién una entrada de más de ${umbral / 1e6:.2f}M — "
        f"{umbral / ADV_CAP_DEFAULT_CAPITAL:.0f}× el capital inicial default puesto en un solo "
        f"nombre (medido el {ADV_CAP_MEASURED_ON}). Deja de serlo si entra un ilíquido o se "
        f"corre con --capital del orden de los millones"
    )


# Tarea 311 — el spin-off, la forma del desvío `dividendos` con un paso más. Medido el
# 2026-10-04 en la 298: en los 70 tickers que operaron las dos cuentas, UN solo evento desde
# marzo (HON 2026-06-29), comprado el mismo día del ex-date.
SPINOFFS_MEDIDO_EL = "2026-10-04"
SPINOFFS_N_EVENTOS = 1
SPINOFFS_N_TICKERS = 70

SPINOFFS_DESC = (
    "El harness REINVIERTE la escindida de un spin-off y el motor vivo la cobra como CAJA, a mano "
    "(tarea 311). Los frames vienen con `auto_adjust=True`: el factor de Yahoo suaviza el "
    "ex-date y la posición simulada sigue entera en la matriz. El motor NO ajusta solo (la 298: el "
    "factor de Yahoo no alcanza): hasta que alguien corre `scripts/ajustar_spinoff.py` la posición "
    "ve la caída —que puede disparar el stop— o, si hubo un split en el mismo evento, acciones de "
    "más y una ganancia fantasma; después, la escindida es caja (decisión de Chapa, 303). Medido el "
    f"{SPINOFFS_MEDIDO_EL}: {SPINOFFS_N_EVENTOS} evento en los {SPINOFFS_N_TICKERS} tickers que "
    "operaron las dos cuentas desde marzo (HON 2026-06-29, comprado el mismo día del ex-date), así "
    "que sobre los veredictos el efecto es despreciable; lo que cambia es la lectura de una posición "
    "puntual que atraviese un evento"
)


# Tarea 464 — el sizing del harness era secuencial y el del vivo es por scan. Sólo se declara si
# el runner escala (``models_regime_scale``): sin factor < 1, las dos fórmulas coinciden.
TAJADA_SECUENCIAL_DESC = (
    "El escalado se aplica candidato por candidato (tarea 464): cada compra recibe `cash / "
    "free_slots` sobre la caja que dejó la anterior, así que lo que una compra escalada no gasta "
    "agranda a la siguiente del mismo día. Con 10 lugares libres y ×0.25 el harness invierte el "
    "54.5% de la caja y el vivo el 25%, porque el vivo les da a todas las compras del scan la misma "
    "tajada. Con un lugar libre por día coinciden. En el marco de la cuenta (10 slots, 126 "
    "tickers, salida viva, al costo del harness, la 464) 193 de las 456 compras escaladas no son la "
    "primera de su día, y el precio del escalado pasa de −1.46pp a −2.38pp de CAGR. Se corrige con "
    "`simulate_portfolio(tajada_del_dia=True)` y `announce(tajada_del_dia=True)`"
)


# Tarea 470 — sólo con `interes_caja`: por defecto el harness deja la caja al 0%, igual que el vivo.
INTERES_CAJA_DESC = (
    "La caja COBRA interés en el harness y en la cuenta paper no (tarea 470): con "
    "`simulate_portfolio(tasa_caja=...)` el saldo de cada día rinde la tasa de las letras a 13 "
    "semanas (`^IRX`, base 360, piso en 0) y se acredita, así que compone y agranda las compras "
    "siguientes. Es lo que haría un broker, y es el techo: un broker paga algo menos que la letra. "
    "El motor vivo deja la caja al 0%, así que un CAGR absoluto con la opción no es comparable con "
    "la cuenta; una diferencia entre brazos sí, si los dos lados la llevan (el lado pasivo, con "
    "`mezcla_constante(tasa_caja=...)`)"
)


def dividendos_desc() -> str:
    """El texto del desvío `dividendos` (tarea 220), con los números **derivados**.

    Como en ``adv_cap_desc``: el porcentaje del capital, el anualizado y la fracción del
    P&L se **calculan** de las constantes. Escritos a mano, los cuatro derivan por
    separado en cuanto se re-mida uno.
    """
    pct = DIVIDENDOS_NO_COBRADOS_USD / DIVIDENDOS_CAPITAL * 100
    anual = pct * 12.0 / DIVIDENDOS_VENTANA_MESES
    del_pnl = DIVIDENDOS_NO_COBRADOS_USD / DIVIDENDOS_PNL_REALIZADO_USD * 100
    return (
        f"El harness REINVIERTE los dividendos y el motor vivo los cobra como CAJA "
        f"(tarea 222, desde el 2026-09-25 — pero hasta la tarea 350, del 2026-10-11, NO "
        f"acreditó ninguno: decidía con la ventana `(último scan, hoy]` y Yahoo publica el "
        f"ex-date días tarde, así que lo devengado en ese tramo —$93,96— entró recién con la "
        f"350 y ese tramo hay que leerlo con el desvío total de abajo). Todo el cache se baja "
        f"con `auto_adjust=True`, "
        f"o sea series total-return, así que cada brazo simulado cobra el dividendo **y lo "
        f"reinvierte en el precio**: la posición crece. El motor acredita el efectivo a la "
        f"caja al ex-date, donde participa del sizing de la compra siguiente pero **no "
        f"compone hasta que esa compra ocurre**. El desvío pasó de *«uno cobra y el otro "
        f"no»* a *«los dos cobran, uno reinvierte»*, que sobre la cuenta 2 vale ~$2,77 de "
        f"los $322,77 — el 0,9%. ANTES de la 222 el motor no los miraba en ninguna línea y "
        f"el desvío era el total que sigue abajo, que es el que hay que usar para leer "
        f"cualquier veredicto publicado antes de esa fecha. Medido el "
        f"{DIVIDENDOS_MEDIDO_EL} sobre las tenencias reales de la cuenta "
        f"{LIVE_ACCOUNT_ID} ({DIVIDENDOS_N_TENENCIAS} tenencias, {DIVIDENDOS_N_TICKERS} "
        f"tickers): ${DIVIDENDOS_NO_COBRADOS_USD:,.2f} en {DIVIDENDOS_VENTANA_MESES:.2f} "
        f"meses = {pct:.2f}% del capital = {anual:.2f}%/año, que es el {del_pnl:.0f}% de todo "
        f"el P&L neto realizado de la cuenta en la misma ventana. "
        f"CÓMO LEERLO: sobre una cifra ABSOLUTA (el CAGR de un brazo) el harness está "
        f"sobrestimado por ~el dividend yield del universo. Sobre una DIFERENCIA entre brazos "
        f"el sesgo es en buena medida común —los dos brazos corren sobre las mismas barras— "
        f"pero NO es exactamente común: un brazo que cambie el tiempo en mercado o la "
        f"selección de nombres también cambia el dividendo que cobra, y el escalado por "
        f"régimen (T20, lo único cableado) cambia justamente el tiempo en mercado. Esa parte "
        f"NO está medida"
    )


def deviations_keyed(cfg: HarnessConfig) -> list[Deviation]:
    """Desvíos de ``cfg`` respecto de la cuenta viva, **con clave** (tarea 152)."""
    out: list[Deviation] = []

    def _add(clave: str, texto: str) -> None:
        out.append(Deviation(clave, texto))

    if not cfg.per_trade and cfg.max_positions != LIVE_MAX_POSITIONS:
        _add("slots", f"slots {cfg.max_positions} vs {LIVE_MAX_POSITIONS} de la cuenta {LIVE_ACCOUNT_ID}")
    # Bilateral a propósito (tarea 89). Era `<`, así que un universo de harness
    # MÁS GRANDE que la watchlist viva no declaraba nada — y un desvío es un
    # desvío para los dos lados, igual que en `stale_artifacts` (T30), que mira
    # los dos porque un refresh parcial rompe la uniformidad tanto como uno
    # faltante. Lo que este chequeo NO puede ver, y queda dicho: compara
    # **tamaños**, no conjuntos, porque el conjunto vivo está en la DB y esta
    # función es pura. El eje del conjunto lo cubre `tickers_fp` del lado de la
    # población (tarea 87).
    if cfg.n_tickers != LIVE_WATCHLIST_SIZE:
        lado = "menos" if cfg.n_tickers < LIVE_WATCHLIST_SIZE else "MÁS"
        _add(
            "universo_size",
            f"universo {cfg.n_tickers} tickers vs {LIVE_WATCHLIST_SIZE} de la watchlist "
            f"viva ({lado} que la cuenta {LIVE_ACCOUNT_ID})",
        )
    # La ventana de señal siempre difiere mientras los artefactos PIT sean los
    # actuales — se declara siempre, no es condicional.
    _add(
        "analyze_window",
        f"ventana de analyze() {PIT_WINDOW_DESC} vs {LIVE_HISTORY_BARS} barras fijas en vivo",
    )
    # Tarea 293 — también estructural (todo runner entra al close), así que va siempre.
    _add("entrada_intradia", ENTRADA_INTRADIA_DESC)
    # Tarea 292 — condicional: con el flag en True no hay fills fuera de sesión que declarar.
    if not LIVE_ENFORCE_MARKET_HOURS:
        _add("fills_fuera_de_sesion", FUERA_DE_SESION_DESC)
    # Ídem el precio contra el que se deciden las barreras ATR: es estructural de
    # ``replay_cycle``, así que no depende de cómo se llame al harness. Lo que sí
    # depende del brazo es de qué lado del engine cae el desvío.
    # Tarea 151: con el master switch APAGADO, el lado «en vivo» de estas dos
    # comparaciones no existe. No se suprimen —el harness **sí** simula barreras, y
    # cómo las evalúa y las llena sigue siendo un hecho suyo que hay que declarar—
    # pero la comparación se corrige, o el banner afirma que en vivo se decide al
    # precio corriente algo que en vivo no se decide nunca.
    _sin_barreras_vivas = (
        " — OJO: hoy `atr_stops_enabled` está APAGADO, así que en vivo NO hay barreras "
        "ATR y esta comparación no tiene lado derecho (ver el desvío `atr_master_off`)"
        if not LIVE_ATR_STOPS_ENABLED
        else ""
    )
    if cfg.eval_mode == "close":
        _add(
            "barrier_eval",
            f"barreras ATR decididas al {PIT_EXIT_EVAL_DESC} vs {LIVE_EXIT_EVAL_DESC} "
            f"en vivo (cota INFERIOR de frecuencia de disparo: mide +3.39pp de CAGR "
            f"de más que la regla viva a 10 slots, 127 tickers, T26b §1){_sin_barreras_vivas}",
        )
    else:
        _add(
            "barrier_eval",
            f"barreras ATR decididas al {TOUCH_EXIT_EVAL_DESC} vs "
            f"{LIVE_EXIT_EVAL_DESC} en vivo (cota SUPERIOR de frecuencia de "
            f"disparo){_sin_barreras_vivas}",
        )
    # Y el fill de esa barrera, que es el quinto desvío (T33). El caso legacy en
    # modo ``close`` no es un desvío: es un defecto, y se anuncia como tal.
    if cfg.fill_mode == LEGACY_FILL_MODE and cfg.eval_mode == "close":
        _add(
            "barrier_fill_lookahead",
            f"LOOK-AHEAD ACTIVO — la barrera se decide al {PIT_EXIT_EVAL_DESC} y se "
            f"llena en el NIVEL: un precio mejor que el close y tocado ANTES de la "
            f"información que decidió. Vale {LOOKAHEAD_FILL_COST_DESC}. "
            f"Sólo para reproducir T7/T23/T13/T21/T26",
        )
    elif cfg.eval_mode == "close":
        _add(
            "barrier_fill",
            f"fill de la barrera al close que la decidió vs {LIVE_FILL_DESC} en vivo "
            f"(desvío conservador: el harness cobra el peor de los dos "
            f"precios){_sin_barreras_vivas}",
        )
    # Bajo ``touch`` los dos fill_mode coinciden **y coinciden con el engine** (el
    # precio que decide es el nivel), así que ahí no hay nada que declarar.
    # Y el sexto: los gates de re-entrada. Es estructural de ``portfolio_sim`` —el
    # simulador nunca los tuvo— así que se declara siempre que no se los modele.
    # Y el séptimo (Tarea 48): la ventana de los artefactos es RODANTE, así que
    # todo número de esta corrida está atado a la muestra de hoy. Se declara
    # siempre: cuando el runner no la pasa, el banner dice que no la declaró.
    if cfg.window is not None:
        _add(
            "artifact_window",
            f"ventana de los artefactos {ARTIFACT_PERIOD} = {cfg.window} — es "
            f"RODANTE (anclada al refresh, no a una fecha fija): estos números "
            f"dejan de reproducir cuando se refresquen los parquet (tarea 48)",
        )
    else:
        _add(
            "artifact_window_undeclared",
            "el runner NO declara la ventana efectiva de los artefactos — es "
            "RODANTE, así que no se sabe contra qué muestra se midió (tarea 48)",
        )
    # OCTAVO desvío (Tarea 92): la política de SALIDA. La cuenta viva apagó el stop
    # duro el 2026-08-27 (`soff_t2.0`) y el default de ``AtrParams`` lo dejó
    # encendido a 2.0×ATR. Vale **7,16 pp de CAGR** medidos por el propio T37
    # (2,01% con el default vs 9,17% con lo vivo) — más que el look-ahead del fill.
    # Se compara contra la config viva, igual que slots y universo, en vez de
    # depender de que el autor del pre-registro se acuerde de escribirlo a mano.
    # Tarea 132 — el MASTER SWITCH va PRIMERO, igual que en el engine. Con
    # `atr_stops_enabled` apagado, comparar múltiplos declara el desvío al revés:
    # lo que hay que decir no es *«el harness usa otro número»* sino *«en vivo no
    # hay barreras ATR y el harness simula dos»*.
    if not LIVE_ATR_STOPS_ENABLED:
        _add(
            "atr_master_off",
            f"la cuenta {LIVE_ACCOUNT_ID} NO tiene barreras ATR — `atr_stops_enabled` "
            f"está APAGADO (el master switch de `engine.py:491`, que se chequea antes "
            f"que el stop duro y el trailing) — y el harness simula stop "
            f"{cfg.atr_stop_mult:.1f}×ATR y trailing {cfg.effective_trail_mult:.1f}×ATR: "
            f"ninguna de las dos existe en vivo",
        )
    else:
        if cfg.hard_stop_on != LIVE_HARD_STOP_ENABLED:
            estado_h = f"ENCENDIDO a {cfg.atr_stop_mult:.1f}×ATR" if cfg.hard_stop_on else "APAGADO"
            estado_v = f"ENCENDIDO a {LIVE_STOP_MULT:.1f}×ATR" if LIVE_HARD_STOP_ENABLED else "APAGADO"
            _add(
                "atr_hard_stop",
                f"stop duro {estado_h} en el harness vs {estado_v} en la cuenta "
                f"{LIVE_ACCOUNT_ID} (desde el 2026-08-27, `soff_t2.0` de la T37): "
                f"vale 7.16pp de CAGR sobre la muestra de esa tarea (10 slots, 127 tickers; "
                f"2.01% vs 9.17%)",
            )
        if abs(cfg.effective_trail_mult - LIVE_TRAIL_MULT) > 1e-9:
            _add(
                "atr_trail",
                f"trailing {cfg.effective_trail_mult:.1f}×ATR en el harness vs "
                f"{LIVE_TRAIL_MULT:.1f}×ATR en la cuenta {LIVE_ACCOUNT_ID}",
            )
    # Tarea 94 — el que más muerde de los tres: dispara TODOS los días.
    if LIVE_VOL_OVERLAY_ENABLED and not cfg.models_vol_overlay:
        _add(
            "vol_overlay",
            f"NO se modela el overlay de volatilidad de cartera (target "
            f"{100 * LIVE_VOL_TARGET_ANNUAL:.0f}% anual), que en vivo recorta **todas** las "
            f"BUY nuevas y dispara todos los días (medido: ×0.76 con σ=15.8%, ×0.32 con σ=37.2%). "
            f"La 457 lo modeló con la config de la cuenta, su salida, su sizing y su costo, sin "
            f"régimen (10 slots, 126 tickers, ~0.063% por lado, 2026-11-25): achica las compras el "
            f"71% de los días con compras, factor medio 0.79, y fuera de muestra cuesta −1.80pp "
            f"de CAGR y −0.06 de Sharpe, NO distinguible del ruido; con el régimen de la cuenta (10 "
            f"slots, 126 tickers) suma +0.76pp y +0.10, tampoco distinguible. Con el orden de candidatos "
            f"del vivo (tarea 473) el ΔSharpe fuera de muestra es +0.046, también dentro del ruido. Se "
            f"modela con "
            f"`simulate_portfolio(vol_overlay=OverlayDeVolatilidad(bars_by))`",
        )
    # Tarea 95 — muerde en la ventana del harness, y en vivo desde el 2026-11-20. El precio
    # citado es el de la salida (459), el sizing (464) y el costo (468) vivos; el conteo vivo no va.
    if LIVE_REGIME_SCALE_ENABLED and not cfg.models_regime_scale:
        _add(
            "regime_scale",
            f"NO se modela el escalado por régimen (×{LIVE_REGIME_SCALE_FACTOR:.2f} en "
            f"risk-off): en vivo disparó por primera vez el 2026-11-20 (las órdenes escaladas "
            f"llevan «risk-off ×» en la razón, y se cuentan ahí), y el 15.96% de las ruedas de la "
            f"ventana son risk-off. Con la config de la cuenta, su salida, su sizing y su costo (10 "
            f"slots, 126 tickers, stop duro apagado, trailing 2.0×ATR, gates modelados, la misma "
            f"tajada para todas las compras del día, ~0.063% por lado, la 468 del 2026-11-25, "
            f"descriptiva) el factor vivo cuesta −2.37pp de CAGR y −0.02 de Sharpe por −8.1pp de "
            f"maxDD, y rinde +1.60pp más que la caja constante a la misma caída. El −2.38pp/−2.9pp "
            f"de la 464 (10 slots, 126 tickers) es al costo del harness, 0.15% por lado (otro marco); "
            f"el −1.46pp/−5.5pp de la 456 (10 slots, 126 tickers) es con ese costo y el sizing "
            f"secuencial, que agranda cada compra escalada del día (otro marco); el −0.34pp/−4.8pp "
            f"de la T121 (10 slots, 127 tickers) es con el stop duro prendido, la salida anterior al "
            f"2026-08-27 (otro marco); el +0.93pp/−4.5pp de la T115 es de 5 slots, 41 tickers (otro "
            f"marco): ninguno de los cuatro describe a la cuenta. Todos ordenan los candidatos "
            f"alfabéticamente; con el orden del vivo, la 465 da vuelta qué tramo gana (tarea 473)",
        )
    # Tarea 464 — sólo existe si el runner escala: sin escalar, las dos fórmulas coinciden.
    if cfg.models_regime_scale and not cfg.tajada_del_dia and not cfg.per_trade:
        _add("tajada_secuencial", TAJADA_SECUENCIAL_DESC)
    # Tarea 468 — incondicional mientras el runner cobre distinto del vivo (todo lo publicado).
    if abs(cfg.costo_por_lado - LIVE_COST_PER_SIDE) > 1e-9:
        _add("costos", costos_desc(cfg.costo_por_lado))
    # Tarea 131 — el screen E1b dropea candidatos de BUY en vivo desde el 2026-09-07.
    if LIVE_UNIVERSE_SCREEN_ENABLED and not cfg.models_universe_screen:
        _add("universe_screen", universe_screen_desc())
    # Tarea 184 — prendido en vivo, sin modelar, e inerte en la muestra de hoy.
    if LIVE_ADV_CAP_PCT > 0:
        _add("adv_cap", adv_cap_desc())
    # Tarea 231 — condicional: sólo existe con la segunda opinión prendida.
    if LIVE_PRICE_SECOND_OPINION_ENABLED:
        _add(
            "second_opinion",
            "NO se modela la segunda opinión de precio (tareas 200/201/206): en vivo, cuando el "
            "precio de Yahoo sale de banda y la mayoría de tres fuentes (Yahoo, Finnhub, Tiingo) "
            "lo contradice, el scan NO compra ese nombre y ENCOLA la venta por señal para "
            "aprobación manual (también en cuentas `auto`; los stops salen igual); sin mayoría, "
            "el ticker queda sin precio ese scan. El harness corre sobre artefactos sin cotizaciones en "
            "disputa y entra y sale como si nada. Frecuencia NO medida: sólo muerde con una "
            "cotización corrupta en vivo (casos del tipo KLAC/AVB)",
        )
    # Tarea 96 lo declaró «no modelable»: no había fechas de balance a 10 años. Era falso (tarea
    # 458): Yahoo las tiene desde 2014, y desde la 458 se modela con `analysis.earnings_sim`.
    if LIVE_EARNINGS_BLACKOUT_DAYS > 0 and not cfg.models_earnings_blackout:
        _add(
            "earnings_blackout",
            f"NO se modela el blackout de earnings (Gate 6, ±{LIVE_EARNINGS_BLACKOUT_DAYS}d, "
            f"bloquea BUY): el harness entra en trades que el engine habría frenado. El "
            f"15.8% de los round-trips reales son near-earnings (n=38, 2026-06-25). La 458 lo "
            f"modeló con la config de la cuenta, su salida, su sizing y su costo, sin régimen (10 "
            f"slots, 126 tickers, ~0.063% por lado, 2026-11-25): suprime el 5.65% de las entradas, "
            f"cuesta −0.58pp de CAGR sobre la muestra completa y −0.61pp fuera de muestra, NO "
            f"distinguible del ruido; con el régimen y el overlay de la cuenta (10 slots, 126 "
            f"tickers) cuesta −1.14pp fuera de muestra, tampoco distinguible. Con el orden de candidatos del "
            f"vivo (tarea 473, 10 slots, 126 tickers) sacarlo da +2.83pp fuera de muestra y gana 4 de 5 "
            f"folds, y sólo el IC cruza el cero. Se modela con "
            f"`entry_filter=filtro_de_balances(cargar_fechas()[0])` (`analysis.earnings_sim`) y "
            f"`announce(models_earnings_blackout=True)`",
        )
    # Tarea 473 — sólo en un harness con cartera: sin slots no hay competencia por el lugar.
    if not cfg.per_trade and not cfg.orden_del_vivo:
        _add("orden_del_dia", ORDEN_DEL_DIA_DESC)
    # Tarea 470 — sólo con la opción prendida: sin ella el harness deja la caja al 0%, como el vivo.
    if cfg.interes_caja and not cfg.per_trade:
        _add("interes_caja", INTERES_CAJA_DESC)
    # Tarea 471 — sólo hay pick frenado si el runner modela algún gate de compra.
    if (cfg.live_gates or cfg.models_earnings_blackout) and not cfg.models_lugar_del_bloqueado:
        _add("lugar_del_bloqueado", LUGAR_DEL_BLOQUEADO_DESC)
    # Tarea 220 — INCONDICIONAL: no depende de `cfg` ni de ningún flag. Desde la 222 los
    # dos lados cobran: el harness REINVIERTE (las barras vienen ajustadas) y el motor
    # acredita a la caja al ex-date, que queda quieta hasta la compra siguiente. El
    # desvío no se cerró, se re-describió (tarea 233: este comentario seguía diciendo
    # que el motor no los mira).
    _add("dividendos", dividendos_desc())
    # Tarea 311 — INCONDICIONAL, por la misma razón que `dividendos`: las barras vienen ajustadas
    # para todo runner, y el motor no ajusta un spin-off solo.
    _add("spinoffs", SPINOFFS_DESC)
    if cfg.per_trade:
        _add("reentry_gates_no_cartera", REENTRY_GATES_NO_CARTERA_DESC)
    elif not cfg.live_gates:
        _add(
            "reentry_gates",
            f"NO se modelan los gates de re-entrada del engine — Gate 5 "
            f"(anti-whipsaw: cualquier pérdida dentro de {LIVE_WHIPSAW_LOOKBACK_DAYS}d "
            f"bloquea el re-BUY, umbral vivo {LIVE_WHIPSAW_MIN_LOSS_PCT:.1f}%) y Gate 5b "
            f"(anti-churn: ≥{LIVE_CHURN_MAX_CYCLES} ciclos en {LIVE_CHURN_LOOKBACK_DAYS}d). "
            f"Vale {REENTRY_GATES_COST_DESC}. {_reentry_population_note(cfg)}. "
            f"{REENTRY_GATES_READING_DESC}",
        )
    return out


def deviations(cfg: HarnessConfig) -> list[str]:
    """Los desvíos en prosa. Es lo que lee el banner y lo que siempre devolvió.

    Se mantiene como API pública —y devolviendo exactamente lo mismo, byte por
    byte— para que la tarea 152 no toque ni un runner: lo que cambia es que ahora
    hay una versión con clave para el que necesite **identificar** un desvío en vez
    de reconocerlo por cómo está escrito.
    """
    return [d.texto for d in deviations_keyed(cfg)]


def config_banner(cfg: HarnessConfig) -> str:
    """Bloque de texto que todo harness imprime antes de correr.

    Nombra la config usada y los desvíos contra la cuenta viva. Si el veredicto
    publicado de esa tarea corrió con otros slots, lo dice — así un default nuevo
    no rompe la reproducibilidad en silencio.
    """
    lines = [
        f"Config: {'replay POR TRADE, sin cartera' if cfg.per_trade else f'max_positions={cfg.max_positions}'}"
        f" · universo={cfg.universe_file} ({cfg.n_tickers} tickers)",
        f"Cuenta viva de referencia: {LIVE_ACCOUNT_NAME} (id={LIVE_ACCOUNT_ID}, "
        f"{LIVE_MODE}, {LIVE_ALLOCATION_MODE}, {LIVE_MAX_POSITIONS} slots)",
        exit_rule_line(cfg.eval_mode, cfg.fill_mode),
    ]
    devs = deviations(cfg)
    if devs:
        lines.append("DESVÍOS declarados vs la cuenta viva:")
        lines.extend(f"  · {d}" for d in devs)
    else:
        lines.append("Sin desvíos contra la cuenta viva.")
    if cfg.verdict_max_positions is not None and cfg.verdict_max_positions != cfg.max_positions:
        lines.append(
            f"OJO: el veredicto publicado de esta tarea corrió con "
            f"max_positions={cfg.verdict_max_positions}; para reproducirlo pasá "
            f"--max-positions {cfg.verdict_max_positions}."
        )
    return "\n".join(lines)


def announce_per_trade(
    universe_file: str,
    n_tickers: int,
    *,
    window: ArtifactWindow | None = None,
    eval_mode: str = "close",
    fill_mode: str = HARNESS_FILL_MODE,
    entry_spacing: int | None = None,
    atr_stop_mult: float = 2.0,
    atr_trail_mult: float | None = None,
    file: TextIO | None = None,
) -> HarnessConfig:
    """Banner para un harness **sin cartera** — Tarea 116.

    Hermano de ``announce`` para los replays por trade (hoy sólo el T7). Existe
    porque hasta ahora un harness sin cartera **no tenía forma de declarar sus
    desvíos**: ``announce`` pide ``max_positions`` y el T7 no tiene slots, así que
    imprimía su ventana y su regla de salida y **nada más** — ni el stop duro contra
    la cuenta, ni el overlay, ni el blackout, ni los gates.

    Declara todo lo que **no** depende de tener cartera, y para lo que sí depende
    dice que no aplica en vez de callarse. La diferencia que importa: los gates de
    re-entrada pasan de *"no se modelan"* a *"no son modelables acá"*, con el porqué.
    """
    cfg = HarnessConfig(
        max_positions=None,
        universe_file=universe_file,
        n_tickers=n_tickers,
        eval_mode=eval_mode,
        fill_mode=fill_mode,
        window=window,
        entry_spacing=entry_spacing,
        atr_stop_mult=atr_stop_mult,
        atr_trail_mult=atr_trail_mult,
        per_trade=True,
    )
    print(config_banner(cfg) + "\n", file=file if file is not None else sys.stdout)
    return cfg


def announce(
    max_positions: int,
    universe_file: str,
    n_tickers: int,
    *,
    verdict_max_positions: int | None = None,
    eval_mode: str = "close",
    fill_mode: str = HARNESS_FILL_MODE,
    live_gates: bool = False,
    window: ArtifactWindow | None = None,
    atr_stop_mult: float = 2.0,
    atr_trail_mult: float | None = None,
    models_vol_overlay: bool = False,
    models_regime_scale: bool = False,
    models_earnings_blackout: bool = False,
    tajada_del_dia: bool = False,
    costo_por_lado: float = HARNESS_DEFAULT_COST_PER_SIDE,
    models_lugar_del_bloqueado: bool = False,
    orden_del_vivo: bool = False,
    interes_caja: bool = False,
    entry_spacing: int | None = None,
    file: TextIO | None = None,
) -> HarnessConfig:
    """Arma la config, **imprime el banner** y la devuelve.

    Es la línea única que cada runner llama antes de simular: así declarar los
    desvíos no depende de que quien escriba el próximo harness se acuerde.
    """
    cfg = HarnessConfig(
        atr_stop_mult=atr_stop_mult,
        atr_trail_mult=atr_trail_mult,
        models_vol_overlay=models_vol_overlay,
        models_regime_scale=models_regime_scale,
        models_earnings_blackout=models_earnings_blackout,
        tajada_del_dia=tajada_del_dia,
        costo_por_lado=costo_por_lado,
        models_lugar_del_bloqueado=models_lugar_del_bloqueado,
        orden_del_vivo=orden_del_vivo,
        interes_caja=interes_caja,
        max_positions=max_positions,
        universe_file=universe_file,
        n_tickers=n_tickers,
        verdict_max_positions=verdict_max_positions,
        eval_mode=eval_mode,
        fill_mode=fill_mode,
        live_gates=live_gates,
        window=window,
        entry_spacing=entry_spacing,
    )
    print(config_banner(cfg) + "\n", file=file if file is not None else sys.stdout)
    return cfg


# ── Población de la grilla — Tarea 58 (GRIDPOP) ──────────────────────────────
#
# La 51 congeló una grilla de topes de tenencia sin haber medido nunca cuántos
# trades de la cuenta viva llegan a esos valores, y **un tercio de la grilla era
# inerte**: los brazos de 40 y 60 ruedas daban ``Δ = 0.0000`` porque ningún trade
# pasa de **37**. Un brazo así no es "no significativo": es **el baseline con otro
# nombre**, y ocupa lugar en la grilla, en el walk-forward y en el costo de
# multiplicidad. Lo más caro fue lo otro: el walk-forward eligió ``N=30`` con
# acuerdo **5/5 folds** sobre **seis trades de 2.509**, y fuera de muestra devolvió
# el mismo dígito que el baseline. **Un acuerdo perfecto no es evidencia si la
# regla casi no se ejecuta** (``docs/event_timestop_t51_2026-08-28.md`` §2 y §4.1).
#
# El umbral es el de la **T13**, reusado tal cual: por debajo del 5% de los trades
# alcanzados el brazo se reporta **«sin población» — sin poder, NO refutado**.
GRID_MIN_POPULATION = 0.05


def _nearest_rank(ordenados: Sequence[float], q: float) -> float:
    """Percentil por *nearest-rank*: sin numpy y sin interpolar entre trades.

    Interpolar inventaría una tenencia que ningún trade tuvo, y acá el número se
    usa para decidir qué valores de la grilla tienen población."""
    idx = math.ceil(q * len(ordenados)) - 1
    return ordenados[min(max(idx, 0), len(ordenados) - 1)]


def _fmt_value(v: float) -> str:
    return f"{int(v)}" if float(v).is_integer() else f"{v:.2f}"


@dataclass(frozen=True)
class GridArm:
    """Un valor de la grilla y **a cuántos trades del baseline llegaría a tocar**."""

    value: float
    n_hit: int
    share: float
    min_share: float = GRID_MIN_POPULATION

    @property
    def inert(self) -> bool:
        """No toca **ningún** trade ⇒ no es un brazo, es el baseline renombrado."""
        return self.n_hit == 0

    @property
    def underpowered(self) -> bool:
        """Toca algo, pero menos que el umbral de la T13 ⇒ **«sin población»**.

        Se distingue de ``inert`` a propósito: un brazo inerte hay que **sacarlo**
        de la grilla; uno sin población se puede medir, pero su resultado no se
        puede leer como refutación."""
        return not self.inert and self.share < self.min_share

    @property
    def viable(self) -> bool:
        return not self.inert and not self.underpowered


@dataclass(frozen=True)
class GridPopulation:
    """La distribución que **tendría que haberse mirado antes** de congelar la grilla.

    ``arms`` va en el orden en que se pasó la grilla. La regla de *tocar* es
    monótona: un brazo con umbral ``v`` alcanza a los trades cuya medida es
    ``>= v`` — que es exactamente lo que hace un cap duro de tenencia."""

    n_trades: int
    mean: float
    p25: float
    p50: float
    p75: float
    p90: float
    p95: float
    p99: float
    maximum: float
    arms: tuple[GridArm, ...]
    label: str = "tenencia (ruedas)"

    @property
    def inert(self) -> tuple[GridArm, ...]:
        return tuple(a for a in self.arms if a.inert)

    @property
    def underpowered(self) -> tuple[GridArm, ...]:
        return tuple(a for a in self.arms if a.underpowered)

    @property
    def viable(self) -> tuple[float, ...]:
        """Los valores que **sí** se pueden medir — los que debería recorrer el
        walk-forward, para que el acuerdo entre folds signifique algo."""
        return tuple(a.value for a in self.arms if a.viable)

    def warnings(self) -> list[str]:
        """Los avisos que el banner grita. Vacío ⇒ toda la grilla tiene población."""
        out: list[str] = []
        if self.inert:
            vals = ", ".join(_fmt_value(a.value) for a in self.inert)
            out.append(
                f"AVISO: {len(self.inert)} brazo(s) INERTE(s) ({vals}) — no tocan "
                f"ningún trade: son el baseline con otro nombre. Sacarlos de la "
                f"grilla (T58)."
            )
        if self.underpowered:
            vals = ", ".join(_fmt_value(a.value) for a in self.underpowered)
            out.append(
                f"AVISO: {len(self.underpowered)} brazo(s) SIN POBLACIÓN ({vals}) — "
                f"por debajo del {100 * GRID_MIN_POPULATION:.0f}% de la T13: un "
                f"resultado ahí es *sin poder, NO refutado*."
            )
        if not self.viable:
            out.append(
                "AVISO: NINGÚN valor de la grilla tiene población — la pregunta no se "
                "puede medir sobre esta cartera, y un veredicto sería sobre ruido."
            )
        return out

    def lines(self) -> list[str]:
        out = [
            f"Población de la grilla — {self.label} sobre {self.n_trades} trades del baseline:",
            f"  media {self.mean:.1f} · p25 {_fmt_value(self.p25)} · "
            f"p50 {_fmt_value(self.p50)} · p75 {_fmt_value(self.p75)} · "
            f"p90 {_fmt_value(self.p90)} · p95 {_fmt_value(self.p95)} · "
            f"p99 {_fmt_value(self.p99)} · MÁX {_fmt_value(self.maximum)}",
            f"  {'valor':>8} {'trades':>8} {'población':>11}",
        ]
        for a in self.arms:
            nota = ""
            if a.inert:
                nota = "  <- INERTE: es el baseline con otro nombre"
            elif a.underpowered:
                nota = f"  <- sin población (<{100 * a.min_share:.0f}%)"
            out.append(f"  {_fmt_value(a.value):>8} {a.n_hit:>8} {100 * a.share:>10.2f}%{nota}")
        out.extend("  " + w for w in self.warnings())
        return out

    def __str__(self) -> str:
        return "\n".join(self.lines())


def grid_population(
    per_trade: Iterable[float],
    grid: Iterable[float],
    *,
    label: str = "tenencia (ruedas)",
    min_share: float = GRID_MIN_POPULATION,
) -> GridPopulation:
    """La población de cada valor de la grilla, sobre la cartera del **baseline**.

    ``per_trade`` es la medida por trade contra la que se compara la grilla — para
    un tope de tenencia, ``[t.held_days for t in base_res.trades]``. Es pura: no
    importa ``portfolio_sim`` ni toca el disco.
    """
    medidas = sorted(float(x) for x in per_trade)
    if not medidas:
        raise ValueError("sin trades: no hay población de grilla que medir")
    n = len(medidas)
    arms = []
    for v in grid:
        hit = sum(1 for m in medidas if m >= v)
        arms.append(GridArm(value=v, n_hit=hit, share=hit / n, min_share=min_share))
    return GridPopulation(
        n_trades=n,
        mean=statistics.fmean(medidas),
        p25=_nearest_rank(medidas, 0.25),
        p50=_nearest_rank(medidas, 0.50),
        p75=_nearest_rank(medidas, 0.75),
        p90=_nearest_rank(medidas, 0.90),
        p95=_nearest_rank(medidas, 0.95),
        p99=_nearest_rank(medidas, 0.99),
        maximum=medidas[-1],
        arms=tuple(arms),
        label=label,
    )


def announce_grid(
    per_trade: Iterable[float],
    grid: Iterable[float],
    *,
    label: str = "tenencia (ruedas)",
    min_share: float = GRID_MIN_POPULATION,
    file: TextIO | None = None,
) -> GridPopulation:
    """Mide la población de la grilla, **la imprime** y la devuelve.

    Es el par de ``announce()`` para el segundo momento del harness: aquél declara
    la config **antes** de simular, éste declara la muestra de la grilla apenas hay
    baseline y **antes** de correr los brazos y el walk-forward. Se imprime aunque
    esté todo bien: el precedente de la 48 y la 52 es que la muestra se declara
    siempre, no sólo cuando hay un problema.
    """
    pop = grid_population(per_trade, grid, label=label, min_share=min_share)
    print("\n".join(pop.lines()) + "\n", file=file if file is not None else sys.stdout)
    return pop


# ── Población EFECTIVA — Tarea 62 (EXITPOP) ──────────────────────────────────
#
# La 58 dejó el instrumento para la población **cruzada**: a cuántos trades del
# baseline llega a tocar cada valor de la grilla. La 54 midió las dos cosas sobre
# la MISMA corrida y la brecha es de **trece veces**: 336 trades cruzan el umbral
# de armado del trailing (17,98% — pasa el ≥5% de la T13 con holgura) y **25**
# cambian de fecha o de motivo de salida (``docs/trail_arm_t54_2026-08-28.md`` §7).
#
# La causa no es de la 54: es de cualquier familia donde la regla es una **barrera
# condicional**. Un trailing armado que nunca dispara deja la salida idéntica, y
# lo mismo vale para el take-profit que no se toca (T23), el stop que no se perfora
# (T26/T34/T37) y el cap de tenencia al que otra salida se adelanta (T51). La
# cruzada es una **cota superior** de la efectiva, y hasta acá nada decía cuán
# floja es esa cota en cada corrida.
#
# EL ORDEN IMPORTA, y es la parte fina. La cruzada se computa sobre el **baseline**
# ⇒ se puede mirar *antes* de congelar el pre-registro, y por eso la 58 la usa para
# FIJAR la grilla (``announce_grid``). La efectiva exige **haber corrido el brazo**
# ⇒ es un sanity **post-corrida** y no puede fijar nada: un pre-registro que la pida
# como criterio de grilla está pidiendo un número que todavía no existe.
#
# LA DECISIÓN DE LA 62, escrita para que no quede implícita:
#
#   * El **gate sigue siendo la cruzada**, con el ≥5% de la T13. Ese umbral se
#     calibró sobre la cruzada; leerlo sobre la efectiva sería mover el listón con
#     un número que nadie midió, y encima hacia atrás sobre veredictos publicados.
#   * La efectiva entra como **AVISO declarado**, no como criterio — con UNA
#     excepción que no necesita calibración ninguna: la **efectiva CERO**. Un brazo
#     que no cambia NI UNA salida no es "no significativo": es el baseline con otro
#     nombre en la única punta que importa, y un veredicto ahí sería sobre nada.
#     Es el mismo ``inert`` de la 58 un nivel más abajo, y por eso ``inert`` es la
#     única propiedad de acá que se puede leer como terminante.
#   * Poner un umbral **positivo** sobre la efectiva exige medir antes su **poder**
#     —cuántas salidas cambiadas hacen falta para detectar un efecto de tamaño
#     dado—, que no está medido para este eje. Sin esa medición cualquier número
#     sería especulativo, que es justo lo que la regla 2 prohíbe. Queda dicho como
#     lo que falta, no como lo que se hizo.
#
# El aviso de "flaca" reusa ``GRID_MIN_POPULATION`` **a propósito y como aviso**:
# es el listón que la corrida ya declaró haber pasado por la cruzada, así que
# medirlo también sobre la efectiva es la comparación que hace visible la brecha,
# sin introducir una constante nueva.


@dataclass(frozen=True)
class EffectivePopulation:
    """Cuántas salidas cambia **de verdad** un brazo, contra cuántas podría tocar.

    ``n_common`` son los trades que el baseline y el brazo comparten (misma clave
    ``(ticker, entrada)``): los únicos sobre los que la pregunta *"¿cambió la
    salida?"* tiene sentido, porque en los demás no hay con qué comparar.
    ``n_crossed`` es la población **cruzada** del brazo —los trades que el umbral
    alcanza— y ``n_changed_in_crossed`` cuántos de ésos cambiaron: la razón entre
    los dos es lo que la 54 midió como 13×."""

    n_common: int
    n_changed: int
    n_crossed: int = 0
    n_changed_in_crossed: int = 0
    min_share: float = GRID_MIN_POPULATION
    label: str = "salidas"

    @property
    def share(self) -> float:
        """Población **efectiva**: la fracción de trades comunes que cambia de salida."""
        return self.n_changed / self.n_common if self.n_common else 0.0

    @property
    def crossed_share(self) -> float:
        """La **cota superior**: la fracción de comunes que el umbral alcanza a tocar."""
        return self.n_crossed / self.n_common if self.n_common else 0.0

    @property
    def realization(self) -> float | None:
        """Qué fracción de la cota se **realiza**. ``None`` si no se declaró cruzada.

        Es el número de la 54 dado vuelta: 25/336 = 7,4% ⇒ la cota sobrestima 13×."""
        if not self.n_crossed:
            return None
        return self.n_changed_in_crossed / self.n_crossed

    @property
    def inert(self) -> bool:
        """No cambia **ninguna** salida ⇒ el baseline con otro nombre. Es el único
        estado de acá que se puede leer como terminante (ver el bloque de arriba)."""
        return self.n_common > 0 and self.n_changed == 0

    @property
    def thin(self) -> bool:
        """Cambia algo, pero menos que el listón que la cruzada ya declaró pasar.

        **No es un gate**: el ≥5% se calibró sobre la cruzada. Es el aviso que hace
        visible la brecha entre las dos poblaciones. Sin trades comunes es ``False``:
        ahí no hay muestra flaca, hay muestra inexistente, y lo dice el otro aviso."""
        return self.n_common > 0 and not self.inert and self.share < self.min_share

    def warnings(self) -> list[str]:
        """Los avisos que el banner grita. Vacío ⇒ el brazo mueve lo que toca."""
        if not self.n_common:
            return [
                "AVISO: NINGÚN trade en común entre el baseline y el brazo — la "
                "población efectiva no se puede medir (T62)."
            ]
        out: list[str] = []
        if self.inert:
            out.append(
                "AVISO: el brazo no cambia NI UNA salida — es el baseline con otro "
                "nombre en la punta que importa, y un veredicto sería sobre nada "
                "(T62; el INERTE de la 58 un nivel más abajo)."
            )
        elif self.thin:
            out.append(
                f"AVISO: población EFECTIVA {100 * self.share:.2f}% — por debajo del "
                f"{100 * self.min_share:.0f}% que la cruzada declara pasar. NO es un "
                f"gate (ese umbral se calibró sobre la cruzada), pero un Δ chico acá "
                f"se lee *casi no se ejecutó*, no *el mecanismo no sirve* (T62)."
            )
        r = self.realization
        if r == 0.0:
            out.append(
                f"AVISO: de los {self.n_crossed} trades que CRUZAN el umbral no cambia "
                f"de salida NINGUNO — la población cruzada de este brazo es cota "
                f"superior de cero (T62)."
            )
        elif r is not None and r < 1.0:
            out.append(
                f"AVISO: la población cruzada SOBRESTIMA {1 / r:.1f}× lo que el brazo "
                f"mueve ({self.n_changed_in_crossed} de {self.n_crossed} cruzados "
                f"cambian de salida) — es una cota superior, no la muestra efectiva (T62)."
            )
        return out

    def lines(self) -> list[str]:
        out = [
            f"Población EFECTIVA — {self.label} que cambian, sobre "
            f"{self.n_common} trades comunes (sanity POST-CORRIDA, T62):",
            f"  cruzada (cota sup.) {self.n_crossed:>6}  {100 * self.crossed_share:>7.2f}%",
            f"  efectiva            {self.n_changed:>6}  {100 * self.share:>7.2f}%",
        ]
        r = self.realization
        if r is not None:
            out.append(
                f"  realizada           {self.n_changed_in_crossed:>6}  {100 * r:>7.2f}% de la cruzada"
            )
        out.extend("  " + w for w in self.warnings())
        return out

    def as_dict(self) -> dict[str, Any]:
        """El descriptivo, para el JSON de la corrida."""
        return {
            "n_common": self.n_common,
            "n_changed": self.n_changed,
            "share": self.share,
            "n_crossed": self.n_crossed,
            "n_changed_in_crossed": self.n_changed_in_crossed,
            "realization": self.realization,
            "inert": self.inert,
            "thin": self.thin,
            "min_share": self.min_share,
            "warnings": self.warnings(),
        }

    def __str__(self) -> str:
        return "\n".join(self.lines())


def effective_population(
    base_exits: Mapping[Any, Any],
    cand_exits: Mapping[Any, Any],
    *,
    crossed: Iterable[Any] = (),
    min_share: float = GRID_MIN_POPULATION,
    label: str = "salidas",
) -> EffectivePopulation:
    """La población **efectiva** de un brazo: cuántas salidas cambia de verdad.

    ``base_exits`` y ``cand_exits`` mapean la clave del trade —``(ticker, entrada)``
    en todos los runners de la serie— a la **firma de la salida** que el runner
    considere: la ``(fecha, motivo)`` de la 54 es la más estricta que se usó. Se
    comparan con ``!=``, así que qué cuenta como *cambiar de salida* lo decide el
    runner y queda visible en su código, no acá.

    ``crossed`` son las claves de la población **cruzada** (las que el umbral toca),
    para poder reportar cuánto de esa cota se realiza. Es opcional: sin ella el
    helper igual da la efectiva, sólo que sin el factor de sobrestimación.

    Es pura: no importa ``portfolio_sim``, no toca el disco y no pega a la red.
    """
    keys = set(crossed)
    comunes = [k for k in base_exits if k in cand_exits]
    cambiados = [k for k in comunes if base_exits[k] != cand_exits[k]]
    return EffectivePopulation(
        n_common=len(comunes),
        n_changed=len(cambiados),
        n_crossed=sum(1 for k in keys if k in base_exits and k in cand_exits),
        n_changed_in_crossed=sum(1 for k in cambiados if k in keys),
        min_share=min_share,
        label=label,
    )


def announce_effective(
    base_exits: Mapping[Any, Any],
    cand_exits: Mapping[Any, Any],
    *,
    crossed: Iterable[Any] = (),
    min_share: float = GRID_MIN_POPULATION,
    label: str = "salidas",
    file: TextIO | None = None,
) -> EffectivePopulation:
    """Mide la población efectiva, **la imprime** y la devuelve.

    Es el **tercer** momento del harness, y va en ese orden a propósito:
    ``announce()`` declara la config antes de simular, ``announce_grid()`` declara
    la muestra de la grilla apenas hay baseline y **antes** de correr los brazos, y
    éste declara —ya con el brazo corrido— cuánto de esa muestra se realizó. No se
    puede adelantar: la efectiva **no existe** hasta que el brazo corrió, y por eso
    no puede entrar como criterio de un pre-registro congelado.
    """
    pop = effective_population(base_exits, cand_exits, crossed=crossed, min_share=min_share, label=label)
    print("\n".join(pop.lines()) + "\n", file=file if file is not None else sys.stdout)
    return pop


# ── Ventanas de los artefactos, POR UNIVERSO — re-ancladas en la Tarea 68 ────
#
# La ventana con la que se miden las constantes de reproducción de los runners
# (T37, T39 §5.2, 45 §5.3, 47 §5.4, 49 §5.2, 51, 54). La ventana de los artefactos
# es **RODANTE** —está anclada al refresh, no a una fecha fija—, así que cuando se
# los refresca esta constante deja de coincidir y los sanity de reproducción pasan
# a ``REPRO_INDETERMINATE``: la acción correcta ahí es **re-anclar** (re-correr y
# re-publicar el número con la ventana nueva), **no** buscar un bug de cañería.
#
# **Son DOS, una por universo, y ésa es la lección de la 68.** El ancla anterior
# —``WINDOW_REFRESH_2026_08_09`` = ``2016-07-11..2026-08-07``— era una sola para
# los dos universos, y eso ya no se sostiene: medidas después del refresh de la 30,
# la ventana viva y la legacy **difieren en el start**. Es exactamente el defecto
# que la **52** corrigió para la población —un ancla tiene que declarar *sobre qué
# universo* se midió— un eje más allá.
#
# **Y el ancla anterior estaba, además, construida sobre un artefacto CONGELADO**
# (tarea 30): su ``end`` venía de los 503 artefactos sanos y su ``start`` del
# ``10y`` de TSM, parado desde el 2026-07-09. ``artifact_window`` agrega
# ``min(starts)..max(ends)``, y eso lo hacía invisible. De ahí sale el guard de
# frescura (``announce_artifacts``), que ahora corre **antes** de cada harness.
#
# **Esto decía «OJO: el ``start`` de la ventana VIVA lo fija AVB», y CADUCÓ.** Era
# cierto mientras el ``10y`` de AVB era un artefacto congelado por
# ``ARTIFACT_REFRESH_EXCEPTIONS``, y el propio párrafo avisaba: *«si algún día AVB se
# refresca, este ancla se mueve sola»*. Pasó el **2026-09-09** —se refrescó por error
# durante la operación de la 140— y su frame quedó en **27 barras** (tarea 156).
#
# Medido el 2026-09-10 sobre el cohorte vivo: los **126** sanos empiezan todos el
# ``2016-09-12`` y terminan el ``2026-09-09``; AVB va del ``2026-07-17`` al
# ``2026-08-24``. Como ``artifact_window`` agrega ``min(starts)..max(ends)``, un start
# **tardío** no mueve el mínimo y un end **temprano** no mueve el máximo: AVB ya no fija
# ninguno de los dos bordes, y tampoco el ``n_bars``. O sea que este ancla **dejó de
# depender de una excepción de refresh** — que era el riesgo que el párrafo viejo
# marcaba, y se materializó de la peor manera (perdiendo el histórico).
#
# Lo que AVB sí es hoy: un **miembro inerte** del cohorte (27 barras < warmup 250 ⇒ cero
# entradas), y lo declara ``announce_inert_members`` en cada corrida.
# **Estos nombres NO llevan fecha, y es deliberado (tarea 163).** Se llamaban
# ``WINDOW_REFRESH_2026_09_01_*`` y la tarea **157** les re-ancló el valor a la ventana
# del **2026-09-09** dejando el nombre: el símbolo afirmaba una fecha y su valor otra.
#
# En este repo el nombre de un ancla no es decorativo — el ancla anterior
# (``WINDOW_REFRESH_2026_08_09``) **no existe ni como alias, a propósito**, con un test
# que lo prohíbe en los runners, *«porque dejarlo habría permitido elegir mal en
# silencio»*. El mismo argumento aplica al revés: un nombre que **miente** sobre su fecha
# permite creer que se está anclando contra otro refresh.
#
# De las dos salidas posibles —renombrar en cada re-anclaje, o sacarle la fecha al
# nombre— se eligió la segunda, que **elimina la clase entera** en vez de depender de que
# alguien se acuerde: la fecha vive en el ``ArtifactWindow``, que es el único lugar donde
# no puede desincronizarse, y el eje que el nombre sí distingue —``LIVE`` vs ``LEGACY``,
# o sea el **universo**— se conserva. La señal de *«esto se re-ancló»* que daba la fecha
# del nombre al leer un diff no se pierde: el diff del **valor** la trae.
#
# ``tests/test_ancla_sin_fecha_t163.py`` lo sostiene: ningún ancla de ventana puede tener
# una fecha en el nombre, y los nombres viejos no pueden volver como alias.
WINDOW_LIVE = ArtifactWindow("2016-09-12", "2026-09-09", 2512)
WINDOW_LEGACY = ArtifactWindow("2016-09-01", "2026-09-09", 2518)

# Las POBLACIONES sobre las que se midieron esas mismas constantes (Tarea 52). La
# ventana sola no alcanza para acusar a la cañería: el smoke de la 37 corrió sobre
# el universo legacy con la ventana de siempre y los tres chequeos salieron `FALLA`
# — misma ventana, otra muestra. Cada ancla declara ahora también su universo, y un
# desajuste sobre otro universo sale `REPRO_NA` en vez de invalidar la corrida.
#
# No declaran ``n_entries``, y la razón CORREGIDA es ésta (tarea 87). El comentario
# que estaba acá decía que compararlas *"acusaría por un desvío de config y no de
# muestra"*, y **eso es falso en las dos mitades**:
#
#   1. **Comparar no puede acusar nunca.** Un desajuste de entradas hace
#      ``same_population=False`` y cae en ``INDETERMINADO``. Declarar ``n_entries``
#      sólo puede mover **FALLA → INDETERMINADO**, jamás al revés. La mitigación
#      iba exactamente al revés de su objetivo declarado.
#   2. **"Las entradas dependen de `cap_days`/gates" es falso en 6 de los 8 sitios**:
#      ahí ``entries = buy_entries(bars_by, sigs_by, warmup)`` depende sólo de
#      barras, señales y warmup; ``cap_days``/``max_positions``/``capital`` van a la
#      **simulación**, no a la construcción de entradas.
#
# La razón real por la que siguen sin declararlas es de **implementación**: siete
# runners con construcciones de entrada distintas comparten ``POPULATION_LIVE_ACCT2``,
# así que no hay un número compartido correcto — habría que declararlas **por
# runner**, al lado de cada ``REPRO_*_CAGR``. Mientras tanto, la consecuencia
# peligrosa está tapada por los dos lados: ``reproduction_check`` **ya no acusa** sin
# poder comparar entradas (tarea 87) y el escenario que llegaba hasta acá —store de
# señales corto— **aborta antes** (tarea 86).
#
# Sí declaran la **huella del conjunto**, que es la otra mitad del defecto: sin ella,
# cambiar un ticker por otro dejaba ``127 == 127`` y la corrida seguía afirmando
# "MISMA muestra". Medidas el 2026-09-02 sobre los archivos de universo, que no se
# tocan desde `c40482a` (tarea 27) — o sea, los mismos con los que se midieron las
# constantes de reproducción en la 68.
# Re-anclada el 2026-09-10 (tarea 156): era `127, "b88c89385ebc"`. Cambió porque AVB salió
# del universo, NO porque se movieran las barras — la ventana quedó idéntica
# (`2016-09-12..2026-09-09`, 2512), que es la contraprueba de que el miembro que se fue
# no aportaba ninguna rueda propia.
POPULATION_LIVE_ACCT2 = ArtifactPopulation(LIVE_UNIVERSE_FILE, 126, None, "06ab64fc6448")
POPULATION_LEGACY_41 = ArtifactPopulation(LEGACY_UNIVERSE_FILE, 41, None, "dc8e4d0e59ec")


# ── Un solo dueño por cache-dir — Tarea 59 (HARNESS-CONCURRENT) ──────────────
#
# Cerrando la 51 pasó esto, en vivo: la corrida cortada de una sesion anterior
# seguia viva cuando se lanzo la nueva. Las dos escribieron el mismo cache-dir y
# el mismo artefacto de salida — el log quedo entrelazado (dos writers con
# offsets propios sobre un archivo truncado) y el JSON final lo escribieron las
# dos. Se descarto ese cache y se re-corrio con un solo proceso; la corrida
# limpia dio identica campo por campo, asi que aquel veredicto no quedo
# contaminado. Pero eso fue **conducta**, no defensa.
#
# Lo caro es que **nada lo detecta despues**: un `.pkl` mezclado se lee como un
# `PortfolioResult` cualquiera y entra a un veredicto sin dejar rastro. Un
# harness que memoiza no puede depender de que el operador se acuerde de mirar si
# hay otro proceso vivo.
#
# La primitiva es un **lock de archivo exclusivo**, no un PID guardado: si el
# dueño se muere —o lo matan a mitad de corrida— el sistema operativo suelta el
# lock solo, asi que no hay locks rancios que limpiar a mano. El PID se guarda
# aparte y **sólo para el mensaje de error**: sirve para nombrar al culpable, no
# para decidir.


class CacheDirBusy(RuntimeError):
    """Otro proceso vivo ya es dueño de este ``--cache-dir``."""


_LOCK_FILE = ".harness.lock"
_OWNER_FILE = ".harness.owner"

# Locks tomados por ESTE proceso: {ruta resuelta: file object}. Cumple dos
# funciones — mantiene vivo el descriptor (si se lo lleva el GC, el sistema
# operativo suelta el lock) y vuelve idempotente un segundo pedido del mismo
# proceso sobre el mismo dir, que si no chocaria contra si mismo.
_held_locks: dict[str, object] = {}


def _lock_exclusive(fh) -> bool:
    """Toma un lock exclusivo NO bloqueante sobre ``fh``. False si esta tomado."""
    # Los módulos se aliasan a `Any` a propósito: typeshed marca `fcntl` como
    # exclusivo de Unix y `msvcrt` de Windows, así que mypy sólo ve los atributos
    # del sistema donde corre y en el otro los reporta como inexistentes. Un
    # `# type: ignore` sería peor: con `warn_unused_ignores` quedaría marcado como
    # sobrante en LA OTRA plataforma, o sea que el archivo no podría estar limpio
    # en las dos a la vez.
    try:
        import fcntl

        unix: Any = fcntl
    except ImportError:
        import msvcrt

        win: Any = msvcrt
        try:
            fh.seek(0)
            win.locking(fh.fileno(), win.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        unix.flock(fh.fileno(), unix.LOCK_EX | unix.LOCK_NB)
        return True
    except OSError:
        return False


def _read_owner(cache_dir: Path) -> dict:
    """Datos del dueño actual, o ``{}``. Se lee sin lock: es sólo para el mensaje."""
    try:
        return json.loads((cache_dir / _OWNER_FILE).read_text(encoding="utf-8"))
    except Exception:
        return {}


def describe_owner(cache_dir: str | Path) -> str:
    """Frase humana con quién es dueño del cache-dir (para el error y el log)."""
    info = _read_owner(Path(cache_dir))
    if not info:
        return "otro proceso (sin datos de dueño)"
    return "pid {pid} en {host}, desde {desde} — {cmd}".format(
        pid=info.get("pid", "?"),
        host=info.get("host", "?"),
        desde=info.get("desde", "?"),
        cmd=info.get("cmd", "?"),
    )


def lock_cache_dir(cache_dir: str | Path) -> Path:
    """Toma el cache-dir para este proceso, o levanta ``CacheDirBusy``.

    Se suelta solo: el descriptor vive lo que vive el proceso y el sistema
    operativo libera el lock al terminar, **incluso si la corrida se cae o la
    matan**. Por eso no hay que limpiar nada a mano y no existen locks rancios.

    Idempotente dentro del mismo proceso: pedir dos veces el mismo dir devuelve
    el mismo lock en vez de chocar contra uno mismo.
    """
    d = Path(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    key = str(d.resolve())
    if key in _held_locks:
        return d

    # Sin context manager a propósito: el descriptor tiene que SOBREVIVIR a esta
    # función, porque es lo que mantiene el lock. Un `with` lo cerraría al salir y
    # soltaría el cache-dir — exactamente lo contrario de lo que la tarea 59 hace.
    fh = open(d / _LOCK_FILE, "a+b")  # noqa: SIM115
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        if not _lock_exclusive(fh):
            fh.close()
            raise CacheDirBusy(
                f"El cache-dir {d} ya lo esta usando {describe_owner(d)}. Dos corridas sobre "
                "el mismo cache se pisan el `.tmp` y el artefacto, y un pickle "
                "mezclado se lee despues como un resultado cualquiera. Usar otro "
                "--cache-dir, o esperar a que la otra corrida termine."
            )
    except CacheDirBusy:
        raise
    except OSError as exc:  # disco lleno, permisos, FS sin locks…
        # Fail-open declarado: no poder tomar el lock no puede impedir correr un
        # harness. Se avisa fuerte y se sigue — al reves seria un guard nuevo que
        # rompe corridas buenas, que es el defecto que la 52 tuvo que desarmar.
        print(
            f"AVISO: no se pudo tomar el lock de {d} ({exc}). Se sigue sin "
            "proteccion de concurrencia: verificar a mano que no haya otra "
            "corrida viva sobre este cache-dir.",
            file=sys.stderr,
        )
        return d

    _held_locks[key] = fh
    # El dueño es el LOCK, no este archivo: si no se puede escribir, el cache-dir
    # sigue tomado igual y lo único que se pierde es el nombre en el mensaje.
    with contextlib.suppress(OSError):
        (d / _OWNER_FILE).write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "host": socket.gethostname(),
                    "desde": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "cmd": " ".join(sys.argv[:3]),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return d
