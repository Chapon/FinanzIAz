# Referencia de settings — FinanzIAs

Flags definidos en `config/settings_manager.py` (cada uno es un `SettingSpec(tipo, default, ...)` con `doc=`). Acceso vía `settings.get("clave")`. **Los marcados como *sin spec* NO están en el `SCHEMA`**: sólo existen como `settings.get(clave, default)` en el código, se pueden setear igual —las claves desconocidas se aceptan— pero **no están validadas** (tarea 72). Esta tabla es un resumen; la fuente de verdad es el código.

> **«kill_only» es el nombre de una configuración, no un mecanismo (tarea 181).** Acá decía *«kill_only **pisa** defaults»* y era falso: nada pisa nada. `hmm_enabled` y `stacking_enabled` tienen default `True` en el spec y están **OFF** porque así lo dice `~/.finanzias/settings.json` — un archivo **fuera del repo**. `analysis/technical._toggle` los lee con `default=True`, así que en cualquier entorno sin ese archivo arrancan **ON**.
>
> Lo que el repo **sí** declara es `analysis.harness_config.HARNESS_MODEL_TOGGLES`, que los dos productores de artefactos (`precompute_pit_signals`, `run_walkforward_power`) fijan **en memoria** —sin escribir el archivo— para que un store no dependa de la máquina donde se lo generó.

## Scheduler
| Flag | Default | Qué hace |
|------|---------|----------|
| `paper_scheduler_enabled` | `True` | Master switch del scheduler. |
| `paper_scan_interval_minutes` | `15` | Intervalo del QTimer de fondo (1–1440). |
| `paper_daily_scan_enabled` | `True` | Scan end-of-day estilo cron. |
| `paper_daily_scan_time_et` | `"16:05"` | HH:MM en US/Eastern. |
| `paper_scan_on_startup` | `True` | Escanea todas las cuentas activas al abrir. |
| `paper_market_hours_only` | `True` | Los ticks de intervalo se saltean fuera de RTH. |

## Gates de ejecución
| Flag | Default | Gate | Qué hace |
|------|---------|------|----------|
| `paper_enforce_market_hours` | `True` (**vivo: `False`, deliberado** — tarea 292) | 1 | Con `True` el engine no llena con mercado cerrado. **Acople:** el cron diario (`paper_daily_scan_time_et`, 16:05 ET, *«scan end-of-day»*) corre después del cierre, así que con `True` **no llena nunca**; el `False` vivo es lo que lo hace funcionar. Con `False` el scan llena también de noche, en fin de semana y en feriados, al último cierre regular. El look-ahead de esos fills se midió (−0,16% con signo, IC95 −0,62% a +0,26%, n=56; `docs/fuera_de_sesion_t292_2026-10-03.md`) y queda declarado como `fills_fuera_de_sesion`. Espejo: `LIVE_ENFORCE_MARKET_HOURS`. |
| `paper_min_holding_minutes` | `60` | 2 | No vender una posición abierta hace < N min. |
| `paper_signal_sell_min_age_bdays` | `3` | 2b | SELLs de señal esperan esta edad (días hábiles). 0=off. (T6.4) |
| `paper_signal_sell_bypass_score` | `0.25` | 2b | SELLs con score < umbral ejecutan directo (convicción alta). |
| `paper_anti_flap_minutes` | `30` | 3 | No comprar un ticker que recién vendimos (< N min). |
| `paper_min_trade_dollars` | `250.0` | 4 | Saltea BUYs con target < esto (fees dominan). |
| `paper_whipsaw_lookback_days` | `7` | 5 | Bloquea re-BUY si el último ciclo cerró en pérdida dentro de N días. 0=off. |
| `paper_whipsaw_min_loss_pct` | `0.0` | 5 | Solo bloquear si la pérdida fue peor que −X%. 0=cualquier pérdida. |
| `paper_churn_max_cycles` | `3` | 5b | Bloquea re-BUY si ya cerró ≥N ciclos en la ventana, sin importar P/L. (T6.5) |
| `paper_churn_lookback_days` | `10` | 5b | Ventana (días corridos) para contar ciclos del anti-churn. |
| `earnings_blackout_days` | `2` | 6 | Bloquea BUYs cerca de earnings (±N días). **Backtest de la tarea 458 (2026-11-25): NO MOVER.** Con la config, la salida, el sizing y el costo de la cuenta, sin régimen, el bloqueo suprime el 5,65% de las entradas y cuesta 0,58 pp de CAGR sobre la muestra completa y 0,61 pp fuera de muestra (IC95% de sacarlo [−4,41, +5,13] pp): no alcanza el +1 pp ni los cuatro folds de la T170 para recomendar sacarlo. Con el régimen y el overlay de la cuenta, 1,14 pp fuera de muestra, también dentro del ruido (`docs/blackout_t458_2026-11-25.md`). **Con el orden de candidatos del vivo (tarea 473)**, sacarlo da +2,83 pp fuera de muestra y gana 4 de 5 folds: sólo el IC [−1,01, +6,90] le impide pasar (`docs/orden_del_dia_t473_2026-11-25.md`). |
| `earnings_blackout_block_sells` | `False` | 6 | Si además bloquea SELLs de señal en blackout. |

## Liquidez (ADV cap, T10)
| Flag | Default | Qué hace |
|------|---------|----------|
| `paper_adv_cap_pct` | `0.0` (OFF) | Cap del notional de cada BUY como fracción del ADV$. 0.05 = máx 5% del ADV. Trimea (no bloquea). Opt-in. **Vivo en `0.05` desde el 2026-06-09** (T7.1, por el caso MLTX). Espejo `LIVE_ADV_CAP_PCT`: el harness **no lo modela** y lo declara como desvío `adv_cap`, con el margen medido (tarea 184). |
| `paper_adv_lookback_days` | `20` | Sesiones para estimar el ADV$ (media de Close×Volume). Consultado por el ADV cap y por el piso de liquidez de E1b. |

## Escalado de exposición por régimen (R2b, tarea 20) — ON
Valida­do por harness (`docs/sizing_exposure_t10_t20_2026-07-22.md`, SHIP): en risk-off, escalar las BUYs nuevas a medio tamaño mejora Sharpe/CAGR y baja el max DD de cartera (a diferencia de suprimirlas, que destruye el compounding — R2a). **Eso es julio, a 0,50 y en otro marco (5 slots, 41 tickers):** en el de la cuenta, con su salida y su sizing vivos, el factor vivo **cuesta** CAGR, y con el costo del vivo le gana a la caja constante a la misma caída (tareas 459, 464 y 468, ver `paper_regime_scale_factor`). Activado por decisión de Chapa 2026-07-22. Solo toca BUYs nuevas; nunca posiciones tenidas ni SELLs.
| Flag | Default | Qué hace |
|------|---------|----------|
| `price_second_opinion_enabled` | `False` (OFF) | **Tareas 127, 200, 201, 206 y 241.** Cuando un precio queda fuera de banda **y** los frames cacheados están en disputa, el guard hoy **acepta el precio** (bloquear contra una referencia dudosa deja la posición sin salida). Con `True` el precio va a una **votación de TRES precios**: el de Yahoo, el de **Finnhub** (`/quote`) y el de **Tiingo** (endpoint IEX). El **cierre guardado no vota**: también es de Yahoo, y es lo que está en disputa. Dos precios coinciden si difieren menos que la banda. **Si las dos externas coinciden entre sí y no con Yahoo, manda la mayoría — avalen o no el cierre guardado** (decisión de Chapa, 2026-09-28): el scan usa **ese** precio para el ticker (marcado, y **nunca** se escribe en `price_cache`), los stops salen solos, una **venta por señal queda pendiente de aprobación** aunque la cuenta sea `auto`, las compras se bloquean y llega un aviso por Slack con lo que dijo cada fuente; la pendiente se reevalúa en cada scan y se cancela sola si deja de aplicar. **Sin mayoría** (los tres discrepan): ese ticker queda **sin precio** en el scan, con aviso. **Yahoo coincide con alguna externa, o no contesta ninguna:** nada cambia. **Contesta una sola:** se aplica la regla de **dos** fuentes de la 127/201 (¿respalda al precio o al cierre guardado?). **Keys:** `FINNHUB_API_KEY` (o `FINNHUB_TOKEN`) y `TIINGO_API_KEY` en el entorno; una fuente sin key no vota, y desde la **241** eso se avisa **una vez por proceso** en el log (`FUENTE NO DISPONIBLE`), igual que una excepción de la regla. Corre **sólo en el camino de excepción** —se consulta desde el primer precio fuera de banda (200)—, así que no agrega latencia al scan, y el resultado se **memoiza** para que el guard del engine lo aproveche sin pegar a la red en medio de un fill. Vive en `unreliable_reference`, que comparten fetch y engine. El aviso de Slack sale una vez por ticker y tipo por día. **Prenderlo es acción de Chapa, con la app cerrada.** |
| `paper_vol_penalty_coef` | `0.08` | **VOLPEN (tarea 42).** Penalidad de volatilidad que se le resta al buy score en la **SELECCIÓN**: `score -= risk_score × coef`. `0.0` la desactiva. **El default no cambia nada** — es el valor que ya corría, sólo que ahora está declarado en vez de ser un literal en `ml_signals`. Sacarla se midió en **+0,29 pp** de CAGR el 2026-09-07 (`touch` + `live_gates`), contra los **+1,61 pp** que había medido la T21: **adentro del ruido** de un harness cuya banda del azar abarca ~7,7 pp, así que la política no se tocó. El argumento de diseño para sacarla se sostiene solo: el sistema ya cobra la volatilidad **dos veces** en SIZING (overlay de σ de cartera + escalado por régimen). |
| `paper_regime_scale_enabled` | `True` (ON) | Cuando el mercado está risk-off (SPY < SMA200, PIT sobre el último close), cada BUY nueva entra a `paper_regime_scale_factor` del tamaño. Fail-open: tamaño pleno si no hay SPY o < 200 barras. |
| `paper_regime_scale_factor` | `0.25` | Multiplicador de tamaño de las BUYs en risk-off. **Bajó de 0.50 a 0.25 el 2026-09-07 (tarea 115, decisión de Chapa):** re-medido sobre la muestra de hoy, `f050` ya **no cumple** el kill-criteria congelado de la T20 (ΔSharpe +0.08 contra +0.10, ΔCAGR +0.60 pp contra +1.0 pp). Lo que sobrevive al cambio de población es el **alivio de drawdown**, monótono en lo profundo del recorte: **−4.5 pp de maxDD a 0.25 contra −2.2 pp a 0.50**. **OJO — no está validado en el marco de la cuenta viva** (10 slots, 127 tickers), donde ningún factor pasa el criterio: es una decisión nueva que no hereda la validación de la T20. **Medido el 2026-09-07 (tarea 121, corrida VÁLIDA):** en el marco de la cuenta `f025` **falla** C1 (ΔSharpe −0.00, ΔCAGR −0.34 pp) y C3 (PBO 0.813), y **pasa** C2 y C4 — o sea que **el factor vivo se sostiene por el alivio de drawdown (−4.8 pp de maxDD), no por el criterio de julio**. El alivio viene de las dos ventanas de caída rápida (`2018Q4` +3.93 y `covid_2020` +4.27 pp de contribución) y cuesta en `bull_normal`, que es lo que un guardrail de régimen debe hacer. Ver `docs/f025_validar_t121_2026-09-07.md`. **Y el valor responde a una PREFERENCIA DE RIESGO declarada, no a un criterio cuantitativo** (tarea 124): *pagar 0,29 pp de CAGR por 4,2 pp menos de drawdown*. **Ese precio es de otro marco (tarea 459):** la T121 corrió con `AtrParams()` por defecto, o sea con el stop duro **prendido**, la política de salida anterior al 2026-08-27. Con la salida viva (stop duro apagado, trailing 2.0×ATR, 10 slots, 126 tickers, gates modelados) la **456** midió, descriptivo, **8,78% → 7,32% de CAGR (−1,46 pp)**, Sharpe 0,55 → 0,52 y caída 28,4% → 22,9% (**−5,5 pp**): cada punto de caída cuesta ~0,27 pp de CAGR, contra los ~0,07 declarados. **Y ese número también es de otro marco (tarea 464):** la 456 dimensionó en secuencial, y cada compra escalada del día agrandaba a la siguiente (193 de 456 no eran la primera de su día), mientras que el vivo les da a todas la misma tajada. **Con el sizing del vivo, el precio es 8,78% → 6,41% de CAGR (−2,38 pp), Sharpe 0,55 → 0,47 y caída 28,4% → 25,5% (−2,9 pp)**: ~0,82 pp por punto de caída. Con ese número, la caja constante compraba la misma caída 1,52 pp más barata. **Y los dos números son al costo del harness (tarea 468):** `CostModel()` cobra 0,15% por lado y el vivo paga ~0,063% (IBKR Pro Tiered). **Con el costo del vivo, el precio es 13,72% → 11,35% de CAGR (−2,37 pp), Sharpe 0,79 → 0,77 y caída 29,5% → 21,4% (−8,1 pp)**: ~0,29 pp por punto de caída. **Y el escalado rinde 1,60 pp más que la caja constante** a la misma caída (9,75% / 0,80): la conclusión de la 464 se da vuelta (`docs/costos_t468_2026-11-25.md`, descriptivo, muestra completa). Eso es con la caja al 0%, como la cuenta paper. Con la tasa de las letras (`^IRX`) en los dos lados, que es la cota de arriba de una cuenta real, da **+1,19 pp**, y la caja le saca 0,09 de Sharpe (0,88 contra 0,79). En la 465, en 2021-08 → 2026-07, esa ventaja de Sharpe sale del ruido (tarea 487, `docs/caja_en_comparaciones_t487_2026-12-03.md`); con el orden del vivo, ninguno de los dos tramos sale del ruido (tarea 488, `docs/caja_en_el_orden_del_vivo_t488_2026-12-03.md`). La preferencia se declaró con un precio que no era el del vivo, y **confirmarla o cambiarla es de Chapa** (*Acciones manuales*). No se puede validar out-of-sample con esta muestra —el **99,2%** del beneficio es pre-2022, porque las dos únicas caídas rápidas de los 10 años están en la primera mitad— así que **nada se dispara solo si el alivio desaparece**: se re-mide cuando aparezca una caída rápida nueva. Ver `docs/f025_muestra_t124_2026-09-07.md`. **La 465 (2026-11-25) lo midió en los dos sentidos**, con la `w` de una caja constante calibrada en una mitad de la muestra y medida en la otra: **depende del tramo**. En 2021-08 → 2026-07 el escalado pierde contra la caja (Sharpe 0,46 contra 0,62, caída 21,4% contra 15,2%); en 2017 → 2021, con las caídas rápidas, gana (1,20 contra 1,08, caída 20,4% contra 28,4%). Los dos IC cruzan el cero. **Y la atribución por ventana de la T121 es de otro marco:** con la config, la salida, el sizing y el costo del vivo, el escalado contra la estrategia sin escalar da **−4,02 pp en `2018Q4`**, +4,28 pp en `covid_2020` y −1,38 pp en `bear_2022`: el alivio viene de una sola de las dos caídas rápidas (`docs/regimen_caja_t465_2026-11-25.md`). **Y todo eso es con el orden alfabético de los candidatos** (tarea 473): con el del vivo, la 465 sigue en *depende del tramo*, pero al revés (el escalado gana en 2021-08 → 2026-07 y pierde en 2017 → 2021). Ver `docs/t20_killgate_t115_2026-09-07.md`. 1.0 = sin escalado. 0.0 = suprimir BUYs en risk-off (NO recomendado — R2a midió que destruye el compounding). |

## Screen de universo (E1b, anti-MLTX) — opt-in
Filtra **candidatos de BUY** (nunca posiciones tenidas) por liquidez y calidad fundamental **antes** de que entren. Validado 2026-07-02 contra la watchlist real (52 nombres): excluye MLTX sin sacar ningún nombre bueno (INTC/TEAM con pérdidas pero revenue real, ASML/TSM sin facts EDGAR → fail-open, todos conservados). Ver `docs/universe_screen_e1b_2026-07-02.md`.
| Flag | Default | Qué hace |
|------|---------|----------|
| `paper_universe_screen_enabled` | `False` (OFF) | Master switch. ON → cada candidato de BUY se filtra por ADV$ (liquidez) y fundamentals EDGAR XBRL (pérdidas sostenidas + revenue nulo/bajo → frágil). OFF = sin cambio de comportamiento ni red. |
| `paper_universe_min_adv_dollars` | `0.0` (OFF) | Piso de ADV$: excluye candidatos con ADV$ (Close×Volume) por debajo. 0 = pata de liquidez apagada. Fail-open si el histórico es muy fino. |
| `paper_universe_fundamentals_enabled` | `True` | Pata fundamental: excluye nombres con net income anual sostenidamente < 0 **y** revenue ausente o < `paper_universe_revenue_floor_dollars`. Fail-open ante facts EDGAR faltantes. |
| `paper_universe_min_negative_years` | `2` | Cuántos años anuales recientes de net income, todos < 0, hacen falta para llamar frágil a un nombre (evita excluir por una pérdida puntual). |
| `paper_universe_revenue_floor_dollars` | `10_000_000` | Un nombre con pérdidas sostenidas es frágil solo si su revenue anual más reciente está por debajo de este piso (≈ pre-revenue). Nombres no rentables pero con revenue real NO se excluyen. |

## Sanity de precios (E5)
| Flag | Default | Qué hace |
|------|---------|----------|
| `price_sanity_band_pct` | `0.5` | Descarta cotizaciones cuya escala difiera del último close diario cacheado por > esta fracción (0.5 = ±50%). Ataca la basura ~10× de Yahoo (KLAC 2026-06-01). Guard en `data/yahoo_finance` (fetch) + `paper_trading/engine` (antes de fillar). `0` desactiva. Fail-open si no hay histórico de referencia. |
| `scale_drift_tolerance_pct` | `0.10` | **(T64)** Desvío relativo entre dos frames `1d` cacheados del mismo ticker a partir del cual se declara **drift de escala**. Cubre la zona muerta **debajo** de la banda de arriba: un split fantasma chico (1.3) deja el histórico fuera de escala con el precio **adentro** de la banda, y el ATR sale de ahí. Se compara sobre las fechas que **solapan**. Declara en cada scan (`_declare_scale_drift`) y **bloquea la ENTRADA, no la salida** (`_price_out_of_band`). **Calibrado**, no elegido: sobre 365 pares del cache real el drift legítimo llega a 1,72% y el único caso real está en 64,2% (`docs/scale_drift_t64_2026-09-01.md`). `0` desactiva. |

## Cache de datos de mercado
> Entran con la **tarea 231**, al ampliar la población del guard de la 179 a todo `data/`: se leían en el camino vivo y no tenían fila.

| Flag | Default | Qué hace |
|------|---------|----------|
| `cache` | `True` | Cache de cotizaciones de 5 min en `data/yahoo_finance` (`_cache_enabled`). `False` pide el precio en tiempo real en cada llamada: más red, mismas decisiones. |
| `historical_cache_backend` | `"sqlite"` | Backend del cache OHLCV (ARQ1): `sqlite` (legacy) · `parquet` (`data/parquet/`) · `dual` (escribe a los dos, lee prefiriendo parquet). **En vivo es `parquet`** desde el flip del 2026-07-12. Cambia dónde se guardan las barras, no cuáles son. |

## Stops ATR (T01) — opt-in
| Flag | Default | Qué hace |
|------|---------|----------|
| `atr_stops_enabled` | `False` | Activa stops/TP basados en ATR. |
| `atr_period` | `14` | Período del ATR. |
| `atr_stop_mult` | `2.0` | Múltiplo ATR del stop duro. **Tiene espejo** (`LIVE_STOP_MULT`), así que el guard de la tarea 130 lo re-verifica contra este archivo en cada corrida. El valor lo validó la T37 y lo cableó la T53. |
| `atr_tp_mult` | `4.0` | Múltiplo ATR del take-profit. **NO tiene espejo `LIVE_*`**, y el harness lo modela con un literal (`analysis/exit_replay.py` → `tp_mult: float = 4.0`) que hoy coincide **por casualidad**: si se mueve, todos los harness de salida siguen modelando 4.0 y nada lo dice. Es uno de los cinco `FALTA_ESPEJO` que declara `tests/test_espejos_direccion_faltante_t185.py` — ver tarea **185**. |
| `atr_trail_enabled` | `True` | Trailing stop. |
| `atr_trail_mult` | `0.0` | **T53** — múltiplo ATR del *trailing*, desacoplado del stop duro. `0.0` = seguir a `atr_stop_mult` (acople histórico, sin cambio de comportamiento). Valor validado por la T37: `2.0`. |
| `atr_hard_stop_enabled` | `True` | **T53** — sub-switch del *stop duro* desde la entrada. `False` = no dispara nunca, la única barrera de abajo es el trailing (candidato `soff_t2.0` de la T37). Se shipea en `True` (comportamiento histórico); prenderlo/apagarlo es decisión de Chapa (`docs/stop_value_t37_2026-08-27.md`). |

## Señal / overlays
| Flag | Default | Qué hace |
|------|---------|----------|
| `xgb_signal_enabled` | `True` | XGBoost en la señal. ON en la config viva (ver la nota del encabezado sobre dónde vive). |
| `vol_overlay_enabled` | `True` | Vol overlay. ON en la config viva (ver la nota del encabezado sobre dónde vive). **Backtest de la tarea 457 (2026-11-25): NO-SHIP, no se distingue.** Con la config, la salida, el sizing y el costo de la cuenta, fuera de muestra baja el Sharpe 0,063 (IC95% [−0,220, +0,051]) y el CAGR 1,80 pp por año sin régimen, y con el régimen sube el Sharpe 0,10 (IC [−0,111, +0,268]): ninguna de las dos se distingue del ruido. Apagarlo lo decide Chapa (`docs/vol_overlay_t457_2026-11-25.md`). Con el orden de candidatos del vivo (tarea 473), el ΔSharpe sin régimen pasa a +0,046 (IC [−0,074, +0,155]): sigue sin distinguirse. Con la caja cobrando la tasa de las letras en los dos lados (tarea 488), tampoco: −0,050 (IC [−0,207, +0,063]) alfabético y +0,057 (IC [−0,064, +0,166]) con el orden del vivo (`docs/caja_en_el_orden_del_vivo_t488_2026-12-03.md`). |
| `vol_overlay_trim_enabled` | `False` | De-risking activo: trimea el book cuando σ > target (T09). |
| `hmm_enabled` | `True` (spec) · **vivo OFF** | Detección de régimen HMM. Killeado. El default del spec y el valor vivo **difieren**, y eso lo vuelve invisible a cualquier guard construido sobre `DEFAULTS` — por eso es uno de los cinco `FALTA_ESPEJO` de la tarea 185. |
| `stacking_enabled` | `True` (spec) · **vivo OFF** | Stacking de modelos. Killeado por **no determinístico**, que es justamente por qué importa que un harness no lo herede del ambiente (tarea 181). Ídem `hmm_enabled`: spec y vivo difieren. |
| `cross_sectional_enabled` | `False` | Ranking cross-sectional. KILLED (ruido, T05); dead-code. |
| `paper_history_period` | `"2y"` | Ventana que el scanner pasa a `analyze()`/XGBoost (6mo/1y/2y/5y/10y). |

## Catalyst harvest horario in-app (tarea 10)
| Flag | Default | Qué hace |
|------|---------|----------|
| `catalyst_hourly_harvest_enabled` | `True` | Harvest-only (sin classify/GPU) cada N min durante RTH, **solo con la app abierta** (rides el tick por minuto del scheduler). El pipeline completo (harvest+classify) corre 1×/día in-app vía `catalyst_refresh_on_open`. (Antes había además una tarea del Windows Task Scheduler a las 15:00; se removió 2026-07-12 — todo corre in-app.) |
| `catalyst_hourly_harvest_minutes` | `60` | Intervalo del harvest horario (piso 15 min). |
| `catalyst_harvest_budget_seconds` | `1200` | **Techo de wall-clock de la recolección** (tarea 204), en segundos. **`0` = sin techo**, no «cortar ya». El camino lento del harvest es el de la **falla**: el 2026-08-14, con las tres fuentes timeouteando, dos corridas de 52 tickers tardaron 95 y 82 min contra una mediana de 4,7 min medida el 2026-09-15 sobre los 127 tickers vivos (n=26). Se chequea **antes de cada ticker**, así que la corrida vuelve en ≤ presupuesto + lo que tarde el último (~110 s en el peor caso medido). Lo ya recolectado **siempre se persiste**. Override por corrida: `--budget-seconds`. |
| `nube_sync_enabled` | `True` | **Baja lo que juntó la nube** (tarea 356): al arrancar y 1×/día, la app lee de la tabla DynamoDB `finanzias_harvest` el consenso y las noticias que escribió la Lambda de la 355 y los inserta en `finanzias.db` con su `snapshot_date`/`capturado_at` de la nube (`data/nube_sync.py`). Necesita `boto3` y el perfil `[finanzias-lector]` en `~/.aws/credentials`: **sin el perfil no corre y lo avisa una vez** (`FUENTE NO DISPONIBLE`). **Con el perfil, el harvest in-app deja de pedir el consenso** (pide `yfinance_news,sec,finnhub`): un solo recolector del consenso (§7.6 del doc de la 196). Con `False`, ni baja ni deja de pedir. |
| `catalyst_refresh_on_open` | `True` | Refresh diario in-app (harvest+classify) la primera vez que la app abre en el día, si `refresh_due`. Harvest con `--sources yfinance,sec,finnhub` (idéntico al harvest horario y al `.bat` removido; finnhub se saltea solo sin API key). |

## Dashboard refresh in-app (trigger 7 — reemplaza la tarea de Windows)
Regenera el snapshot del artifact del dashboard (`scripts/refresh_dashboard.py`) leyendo `finanzias.db`. Reemplaza la tarea del Windows Task Scheduler que lo corría a las 8:00 (removida 2026-07-12): ahora **solo corre con la app abierta**. Puramente local (sin red); no-op si la DB o el artifact no existen.
| Flag | Default | Qué hace |
|------|---------|----------|
| `dashboard_refresh_enabled` | `True` | Master switch del trigger 7. "Ambos" (Chapa 2026-07-12): refresca 1×/día calendario al abrir la app **y** tras cada scan de la cuenta del dashboard. Declarado en el schema por la tarea **160** (antes se leía con fallback inline, así que esta fila no la contrastaba nadie). |
| `price_tape_archive_enabled` | `True` | **Tarea 244.** Master switch del job 8 del scheduler: 1×/día calendario, al abrir la app, archiva a `data/price_tape/AAAA-MM.parquet` la cinta intradía de `price_cache` más vieja que 7 días (`scripts/archive_price_cache.py`, la decisión de la 81 de **archivar, no podar**: es la única serie intradía del proyecto). **Escribe → relee los ids del Parquet → recién ahí borra**; un fallo no borra nada y reintenta al día siguiente. Existía como script manual y corrió una sola vez (2026-09-02): para el 2026-09-30 la tabla tenía ~200k filas sin archivar. Con `False`, la tabla vuelve a crecer. No hace `VACUUM` (toma lock exclusivo): el archivo de la DB no se achica solo. |
| `dashboard_refresh_account_id` *(sin spec)* | *(la cuenta viva)* | Cuenta cuyo snapshot se regenera. **Sin setear ⇒ se resuelve contra `is_active`** (tarea 70): el default era `1`, que está pausada desde el 2026-07-01, y el dashboard se re-estampaba a diario con una cartera congelada. Si se setea a mano y apunta a una cuenta pausada, se respeta pero **se loguea un WARNING**. Solo dispara el refresh post-scan de esa cuenta. |

## Catalyst exit-veto (T-CAT-4, Gate 2c) — DEFAULT OFF
Leídos en `engine.py` (proveedor inyectable). Default OFF por kill-criteria no superado (ver skill `backtest-replay-harness`). Los tres se declararon en el schema en la tarea **160** con el mismo valor que tenía su fallback inline: antes no estaban ni en el schema ni acá, o sea que eran invisibles por los dos lados.

| Flag | Default | Qué hace |
|------|---------|----------|
| `paper_catalyst_exit_veto_enabled` | `False` | Master switch del Gate 2c: un catalyst puede vetar una SELL de señal. OFF hasta que el backtest de T-CAT-6 lo valide. Además **requiere** un `catalyst_signal_provider` inyectado: sin él el gate no corre. |
| `paper_catalyst_veto_min_score` | `0.30` | Impact score mínimo para que el veto pueda aplicar. |
| `paper_catalyst_veto_gray_high` | `0.50` | Techo de la banda gris de score en la que el veto aplica. |

**Declarar no es exponer:** `ui/settings_tab.py` arma sus secciones con listas explícitas y no lee el `SCHEMA`, así que ninguno de los tres aparece en la pestaña Settings. Ponerlos ahí —que los volvería flipeables desde la UI— era una decisión aparte, y **la tarea 162 la cerró: se quedan como flags de ARCHIVO, a propósito.**

El motivo, y son **dos razones independientes** —si fuera una sola, la decisión sería más discutible—: el Gate 2c está OFF **por kill-criteria no superado** (T-CAT-6), y además **requiere un `catalyst_signal_provider` inyectado que nadie inyecta en producción** (verificado 2026-09-11: `catalyst_signal_provider` aparece sólo como parámetro de `run_scan` con default `None`; ningún llamador de producción lo pasa). O sea que hoy el gate no corre **ni con el flag en `True`**, y un toggle en la UI que no hace nada —o que enciende un gate que el backtest rechazó— es peor que no tenerlo.

**Cuándo se revisa:** el día que **T-CAT-5b** destrabe el consenso point-in-time, se re-corra el backtest del veto y el provider quede inyectado. Ahí exponerlos desde la UI es el camino natural; hasta entonces se editan en `~/.finanzias/settings.json` y se reinicia la app.

## Rebuild semanal de surprise_profiles (trigger 4, T-CAT-5a)
Regenera `data/catalyst/surprise_profiles.json` desde yfinance mientras la app está abierta. Los dos flags se declararon en el schema en la tarea **160**.

| Flag | Default | Qué hace |
|------|---------|----------|
| `surprise_build_enabled` | `True` | Master switch del trigger 4. |
| `surprise_build_interval_days` | `7` | Cada cuántos días se regenera. Espeja `analysis.surprise_score.DEFAULT_BUILD_INTERVAL_DAYS`, y un test re-verifica el espejo. |

**`surprise_last_build` ya no existe.** La marca del último build sale del `_meta.built_at` del propio artefacto (`analysis.surprise_score.last_build_iso`). Estaba en `settings.json` —escrita por el scheduler— y era el único estado que la app mutaba dentro del archivo de perillas: dos fuentes de verdad para el mismo dato, así que un build corrido a mano movía una y no la otra. La clave que quedó escrita en el `settings.json` vivo es inerte; se puede borrar a mano con la app cerrada.

## Notificaciones Slack
El **bot token NUNCA vive acá** — se lee de la env var `SLACK_BOT_TOKEN`. Solo el canal (no secreto) va en settings o en la env var `SLACK_CHANNEL`. Todo fail-open: sin token/canal, cada aviso es no-op. Ver `integrations/slack.py` y `scripts/setup_slack.py`.

| Flag | Default | Qué hace |
|------|---------|----------|
| `slack_notifications_enabled` | `False` | Master switch de órdenes: `run_scan` manda un resumen por escaneo con las órdenes nuevas. |
| `slack_notify_on` | `"both"` | Qué órdenes avisan: `pending` / `filled` / `both`. |
| `slack_channel` | `""` | Canal id/nombre destino (p.ej. `#trading`). Overridable con `SLACK_CHANNEL`. Vacío + sin env ⇒ no manda. |
| `slack_data_outage_enabled` | `True` | Avisos de **salud**: cuando Yahoo se cae de forma sostenida (breaker NET1 nivel ≥2) y al recuperarse, y —desde la tarea 263— cuando el **scan de una cuenta lanza una excepción** (un aviso con la primera falla de la racha y otro cuando vuelve a completar), y —desde la tarea 266— cuando una **cuenta no cuadra** (`paper_trading/cuadre.py`: un aviso por cambio de problema). **Apagarla para callar a Yahoo apaga también los otros dos.** Independiente del master de órdenes. |
| `slack_price_alerts_enabled` | `True` | Avisa cuando una **alerta de precio** dispara (`AlertManager.check_alerts`), batcheado 1 mensaje por chequeo, además del popup. Independiente del master de órdenes. (NOTIF1) |

## Sizing y riesgo de cartera (T06 / T10)

**Estas siete filas entraron en la tarea 179**, y lo que había antes era una línea de prosa que
nombraba cuatro de ellas y remataba *«Ver el código para defaults exactos»*. O sea que
`CLAUDE.md` decía *«todos los flags `paper_*`/engine **con defaults**»* y la propia referencia
admitía que para éstas no los tenía. Las otras tres no estaban en ningún lado — y la peor
ausencia era `vol_target_portfolio_annual`, que **tiene espejo** (`LIVE_VOL_TARGET_ANNUAL`),
**tiene desvío declarado** (clave `vol_overlay`) y **muerde todos los días**.

| Flag | Default | Qué hace |
|------|---------|----------|
| `vol_target_portfolio_annual` | `0.12` | **El techo de σ anualizada de la CARTERA (T10), y es el que muerde.** Si la σ del libro activo lo supera, `apply_portfolio_vol_overlay` escala **todos** los pesos activos proporcionalmente y el residual queda en cash (long-only). Lo lee `_portfolio_vol_target()` (`paper_trading/strategies.py:131`). `0` lo desactiva. La tarea **94** lo declaró como desvío harness↔engine porque el harness **no** lo modelaba; desde la **457** se modela (`simulate_portfolio(vol_overlay=...)`), y el backtest no lo distingue del ruido (ver `vol_overlay_enabled`). |
| `vol_target_annual` | `0.2` | Techo de σ anualizada **por NOMBRE**, parámetro de `compute_vol_overlay` (`paper_trading/gates.py:489`). No confundir con el de cartera: éste entra en el sizing T06 vía `_sizing_params()`, aquél es la capa de riesgo sobre el libro entero. `≤ 0` lo desactiva. |
| `max_position_weight` | `0.25` | Tope de peso por posición en el sizing T06 (`_sizing_params()` → `max_weight`). **Inerte bajo `equal_weight` con 10 slots**, que es el modo de la cuenta viva: 1/10 = 0,10 nunca llega al tope. |
| `kelly_fraction` | `0.25` | Fracción de Kelly del sizing T06 (`_sizing_params()`). **No entra en la cuenta viva**, cuyo `allocation_mode` es `equal_weight`. |
| `ibkr_commission_plan` | `"tiered"` | Plan de comisiones IBKR que usa `paper_trading/costs.py:255` para valuar cada fill (`tiered` / `fixed`). El harness modela costos por su cuenta, así que no tiene espejo. |
| `cross_sectional_lookback` | `120` | Ventana del ranking cross-sectional (T05). **Inerte**: `cross_sectional_enabled` está en `False`. |
| `cross_sectional_weight` | `0.5` | Peso del ranking cross-sectional (T05) en la señal combinada. **Inerte** por el mismo motivo. |

**El guard que lo sostiene** es `tests/test_settings_documentadas_t179.py`, y corre en la
dirección que faltaba: barre las claves que el **camino vivo de decisión** lee —la misma
población que la tarea 185— y exige que cada una tenga fila acá **o** una excepción con motivo
escrito. La dirección contraria (*«lo escrito coincide con el código»*) ya la cubría el guard
de la tarea 137; la que faltaba es ésta, *«lo verdadero está escrito»*, y por eso estas siete
sobrevivieron a cuatro auditorías.
