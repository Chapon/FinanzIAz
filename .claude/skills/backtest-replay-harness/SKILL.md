---
name: backtest-replay-harness
description: Cómo correr y crear backtests/replays de exits y estrategia en FinanzIAs, con kill-criteria upfront. Usar al validar una feature de trading antes de shipear, reproducir el comportamiento histórico del motor sobre ciclos reales, o medir el impacto de una variante de salida/entrada.
---

# Backtest / Replay harness

Acá se valida si una feature **mejora las decisiones** antes de cablearla. Regla: **kill-criteria definidos ANTES de correr** (ver skill `finanzias-conventions`). Si no supera el umbral, se documenta en `docs/` y no se shipea.

## Harnesses existentes (`scripts/`)

- `run_exit_replay_t61.py` — replay de exits sobre los ciclos reales. Base del T6.1. Infra en `analysis/exit_replay.py`.
- `run_catalyst_exit_veto_backtest.py` — backtest del exit-veto por catalyst (T-CAT-6); reusa `analysis/exit_replay.py`.
- `harness.py`, `harness_walkforward.py` — backtest de estrategia (walk-forward).
- `run_switcher_validation.py`, `run_cross_sectional_validation.py` — validación de variantes de régimen / cross-sectional.
- `prefetch_harness_cache.py` — precarga el cache histórico (flag `-b` usa `get_historical_data_batch`) para no pegarle a Yahoo durante el backtest.
- `analysis/investigacion/` — lo que un runner le presta a otros (`load_bars_signals` de la T23, `SimCache` y `FOLDS` de la T37, `NO_STOP` y `summarise` de la T26…), un módulo por runner de origen y mudado tal cual (tarea 462). **Un runner nuevo importa de ahí, nunca de otro `run_*.py`** (lo frena `tests/test_investigacion_t462.py`); si necesita algo que todavía vive en un runner, lo muda ahí y el runner de origen lo re-exporta.

## Datos

- Correr **read-only sobre un backup limpio** de `finanzias.db` (carpeta `backups/`), NO sobre la DB viva. No escribir la DB desde Linux (ver `finanzias-conventions`).
- Precargar cache con `prefetch_harness_cache.py` antes de correr, para evitar 401 de Yahoo y resultados no-deterministas.
- **El cohorte está CONGELADO a propósito al 2026-09-09 (tarea 463; confirmada por Chapa el 2026-12-02).** Los frames `10y` que leen los runners terminan ese día porque las constantes de reproducción están ancladas a esa ventana (`WINDOW_LIVE` y `WINDOW_LEGACY`, re-ancladas por la 157): refrescar obliga a re-anclarlas y a recalcular el store PIT (horas), para sumar poca muestra, porque la ventana `10y` rueda (T48). **El disparador** es un pre-registro que necesite muestra posterior al 2026-09-09; no hay disparador por calendario, porque un trimestre nuevo sin nadie que lo use sólo cuesta el re-anclaje. Entonces: `scripts/refresh_cohort.py` (nunca a mano: respeta `ARTIFACT_REFRESH_EXCEPTIONS`), `scripts/precompute_pit_signals.py`, el re-anclaje de la 157, y `data/parquet_cache.py::COHORTE_CONGELADO_AL` se mueve con las anclas (un test exige que coincidan). **El banner lo dice:** la cola posterior a esa fecha sale como *«Cohorte CONGELADO a propósito»* y no aborta; una rueda que falta **antes** sigue siendo ATRASO y aborta. Por eso una corrida sobre el cohorte vivo **no lleva `--allow-stale-artifacts`**: la bandera es para un sustrato torcido de verdad, declarado en el pre-registro. Hasta la 463 la pedía toda corrida, y con ella puesta un ticker atrasado de verdad pasaba igual.
- Los harness deben ser **deterministas**. Ojo: el stacking XGBoost NO es determinístico entre runs (descubierto en T05) — por eso está apagado: en vivo lo dice `~/.finanzias/settings.json`, y en los productores de artefactos lo fija `analysis.harness_config.HARNESS_MODEL_TOGGLES` (tarea 181: «kill_only» es el nombre de esa config, no un mecanismo).

## Config: contra qué cuenta corre (T27)

Los harness **no leen `paper_accounts`** (y está bien: un backtest de 10 años no puede correr sobre una cuenta viva de semanas). Pero entonces *"¿contra qué cuenta?"* = *"¿con qué config?"*, y hasta la T27 la respuesta era **la cuenta 1, pausada desde el 2026-07-01**.

- La config viva vive en **`analysis/harness_config.py`** (`LIVE_MAX_POSITIONS=10`, cuenta 2). Los runners toman de ahí el default de `--max-positions` — **no clavar literales**.
- Todo runner llama a **`announce(args.max_positions, args.universe, len(bars_by))`** antes de simular: imprime la config y **nombra los desvíos**. El objetivo no es que todo coincida a la fuerza, sino que **coincida o que el desvío esté escrito** en el pre-registro.
- Universo de la cuenta viva: **`data/harness_universe_live_acct2.txt`** (**126** tickers desde el 2026-09-10: se le sacó AVB, tarea 156), regenerable con `scripts/refresh_live_universe.py` — que lo deriva de la watchlist, así que **el número sale de ahí y no de acá**. El de 41 (`harness_universe_41_10y.txt`) es el histórico de T7→T13.
- **Desvío que sigue vivo y hay que declarar:** `data/pit_signals/` se generó con ventana **expandida** (250 → ~2.514 barras) mientras el engine le pasa a `analyze()` **504 barras fijas** (`paper_history_period="2y"`). Cambian train set del XGBoost, fit de GARCH, régimen y warm-up de SMA200. Regenerar cuesta horas; cuál ventana da mejor señal es **otra pregunta, con pre-registro propio**.
- **Segundo desvío estructural (T32, lo destapó la T26):** `replay_cycle` decide **toda** salida ATR contra el **close diario** (`eval_mode="close"`, el default); el engine vivo la decide contra el **precio corriente intradía** (`get_bulk_prices`, scan ~15 min). O sea que una barra cuyo *mínimo* perforó el nivel pero cuyo *close* se recuperó **no dispara en el harness y sí en producción**. Aplica a los cinco harness de salida (T7/T23/T13/T21/T26). **El sesgo es asimétrico y crece cuanto más ajustado el múltiplo**: el harness sub-dispara, así que mide una barrera *confirmada al close*, más benigna que la viva. La 26b lo **cuantificó**: al múltiplo vivo y 10 slots, el modo `close` mide **+3.39 pp de CAGR de más** que la regla que el engine ejecuta. `eval_mode="touch"` es la cota superior; el engine queda **entre** las dos y más cerca de `touch`.
- **Tercer desvío estructural (T33, lo destapó la 26b): el fill de esa barrera.** `fill_mode="decision"` (default desde la T33) la llena al precio que la decidió; `"resting"` (legacy) siempre en el nivel. En modo `close` el legacy es **look-ahead** — ver abajo. Con el default honesto queda un desvío **conservador**: el engine llena con `gates.model_exit_fill_price` (orden en reposo) y el harness al close. Bajo `touch` los dos `fill_mode` coinciden entre sí **y con el engine**.
- **Reproducir un veredicto publicado de T7→T13 requiere `--max-positions 5`** (el banner lo avisa solo) **y `--fill-mode resting`** (T7/R2/T9/T10-T20/T11b/T12/T23/T13/T21/T26 corrieron con el fill legacy).

## Patrón para una variante nueva

1. **Definir kill-criteria upfront** en un doc `docs/<nombre>_<fecha>.md`: métrica (p.ej. ΔP/L total en puntos), umbral, y restricción de riesgo (p.ej. max DD no sube > 1.5×). **Declarar la config** (slots/universo/ventana) y sus desvíos.
2. Elegir el **contrafactual** explícito (p.ej. "la posición vetada sale al próximo scan con ATR activo"). El veredicto suele ser sensible a esto — dejarlo escrito.
3. Reusar `analysis/exit_replay.py` para no reimplementar el motor.
4. Correr sobre el backup + cache precargado.
5. Escribir resultados en el doc, incluyendo el veredicto (ship / no-ship) y por qué.
6. Tests offline del harness (ver `tests/` por convención de naming).
7. **Medir como el vivo: costo y sizing (tareas 468 y 464).** `CostModel()` cobra 0,15% por lado, y el
   vivo paga ~0,063% (IBKR Pro Tiered + slippage): para un brazo nuevo, `costs=live_cost_model()` y
   `announce(costo_por_lado=LIVE_COST_PER_SIDE)`. Con la rotación de la estrategia, el costo del
   harness le restaba ~4,9 pp por año, y dio vuelta una conclusión (régimen contra caja). Si el brazo
   escala compras (régimen, overlay), `simulate_portfolio(tajada_del_dia=True)` y
   `announce(tajada_del_dia=True)`. `CostModel()` queda sólo para reproducir lo publicado.
8. **El overlay de σ se puede modelar (tarea 457):** `simulate_portfolio(vol_overlay=
   OverlayDeVolatilidad(bars_by), tajada_del_dia=True)` (`analysis/overlay_sim.py`) y
   `announce(models_vol_overlay=True)`. Para la pregunta de un brazo nuevo, el marco de la cuenta lo
   lleva prendido; su backtest no lo distingue del ruido (`docs/vol_overlay_t457_2026-11-25.md`).
9. **El Gate 6 (blackout de earnings) se puede modelar (tarea 458):** `entry_filter=
   filtro_de_balances(cargar_fechas()[0])` (`analysis/earnings_sim.py`, fechas de Yahoo en
   `data/earnings_dates/`), compuesto con el del régimen por `componer`, y
   `announce(models_earnings_blackout=True)`. Su backtest dio NO MOVER (`docs/blackout_t458_2026-11-25.md`).
10. **El orden de los candidatos del día (tareas 473 y 471):** sin `rank_score`, el simulador los
   ordena alfabéticamente y el vivo por `ml_probability`. Para medir como la cuenta:
   `rank_score=orden_del_vivo(score_by)` (`analysis/orden_del_dia.py`, con `load_bars_signals_scores`
   de la T21), `announce(orden_del_vivo=True)`, y `lugar_del_bloqueado=True` si modela gates de
   compra. Con el orden del vivo la estrategia da ~4 pp menos, y un Δ entre brazos puede cambiar de signo.
11. **Un criterio de caída se mide con D1 y con D3 (tarea 485).** En este cohorte, la caída máxima
   (D1) es el crash de 2020 en 119 de los 120 brazos de los tests de salida publicados: un
   criterio de caída sola mide un episodio. **D3** es la media de los tres episodios más hondos
   (`analysis/caidas.py::caida_de_los_peores`), que acá son 2020, 2022 y 2018Q4. Un pre-registro
   nuevo con criterio de caída lleva D3 como **co-criterio, con la misma tolerancia: pasa si pasan
   los dos**. Por qué: en seis de los nueve marcos anclados de esos tests, algún brazo da vuelta
   entre D1 y D3, para los dos lados (celdas que caen 3 a 7 pp más en 2020 y lo mismo en la media
   de los tres, y dos que pasan con D1 y son peores en los otros estreses). No re-decide nada
   publicado. Doc: `docs/caida_un_episodio_t485_2026-12-02.md`.
12. **La caja rinde 0% en el harness, como en la cuenta paper (tarea 470).** Un broker la paga, y
   una comparación entre lados con caja distinta (activo contra pasivo, régimen contra caja
   constante) penaliza al que tiene más. La opción existe, apagada por defecto:
   `simulate_portfolio(tasa_caja=tasa_del_cache())` y `mezcla_constante(..., tasa_caja=...)`
   (`analysis/interes_de_caja.py`: `^IRX`, base 360, piso en 0; el frame lo baja el job diario de la
   app), **en los dos lados o en ninguno**, y `announce(interes_caja=True)`. La traen como
   `--interes-caja` los runners de la 456, la 468 y la 465 (`caja_hasta_la_caida` de la 464 recibe
   `tasa_caja`). Con la opción, los brazos que cobran van al cache con otro tag, y los sanity contra
   anclas publicadas se miden sobre los brazos **sin** tasa. Al costo del vivo no da vuelta ningún
   signo, pero la caja constante le saca 0,09 de Sharpe al escalado, y en el tramo A de la 465 eso
   sale del ruido (`docs/interes_de_caja_t470_2026-12-03.md`,
   `docs/caja_en_comparaciones_t487_2026-12-03.md`). También la traen la 457 y la 473; la 473 suma la
   lectura con la caja cobrando a la de siempre, que es la que lleva los sanity
   (`docs/caja_en_el_orden_del_vivo_t488_2026-12-03.md`).

### Una corrida por `--cache-dir` — ya lo impone el código (T59)

`SimCache` toma un **lock de archivo exclusivo** sobre el `--cache-dir` al construirse, así que dos corridas sobre el mismo cache **no pueden arrancar juntas**: la segunda muere con código 2 y nombra pid y host de la primera. Cualquier runner que use `SimCache` lo hereda — no hay que llamarlo a mano.

```
*** ABORTA — El cache-dir .cache/t54 ya lo esta usando pid 16680 en Chapon-PC, desde … ***
```

Si aparece eso: **no borres el lock**. Es del sistema operativo, se suelta solo cuando el otro proceso termina (o muere), así que no existen locks rancios. Chequeá si esa corrida sigue viva (`Get-Process python`); si es una que quedó colgada, matala. Si querés correr algo en paralelo a propósito, usá **otro** `--cache-dir`.

**De dónde salió:** cerrando la T51, una corrida cortada seguía viva cuando se lanzó la nueva; las dos escribieron el mismo cache y el mismo artefacto. Ahí se descartó el cache y se re-corrió con un proceso solo (dio idéntico, así que ese veredicto no quedó contaminado). Lo caro es que **nada lo detecta después**: el `.tmp` tenía nombre fijo por tag, y un pickle mezclado se lee como un `PortfolioResult` cualquiera y entra a un veredicto sin dejar rastro.

**Lo que el lock NO cubre, dicho:** el `docs/_tNN_run.json` sale de una redirección del shell, así que el runner no conoce esa ruta. En la práctica alcanza —dos corridas de la misma tarea comparten `--cache-dir` por convención y el lock las separa antes de que ninguna escriba—, y una corrida **sin** `--cache-dir` no memoiza, o sea que no hay pickle que corromper: lo peor que queda es un JSON entrelazado, que se ve roto a simple vista. Esa es la asimetría que importa — **corrupción silenciosa vs error visible**.

## Lecciones registradas

- Cross-sectional ranking (T05): **KILLED**, +0.124 ΔSharpe < umbral +0.15 → ruido. Quedó como dead-code.
- Exit-veto catalyst (T-CAT-6): flag OFF por razón **medida** (ΔP/L −0.25 < +1.5), no por ceguera.
- min_holding 3d (T6.1): única variante pre-registrada que PASÓ (+3.18 pts, DD 0.92) → shipeada en T6.4.

### Cómo NO construir un brazo oráculo (T26 y T54 — costó dos corridas enteras)

El oráculo existe para probar que **el instrumento ve lo que se le pide medir**. La T26 lo especificó mal y la corrida quedó inválida con los 6 criterios pasados. **Cinco** reglas salen de ahí (la 3 la agregó la T164, y costó dos veredictos publicados; la 5, la 479):

1. **Un oráculo tiene que poder moverse en las DOS direcciones del eje.** El de la T26 sólo podía *suprimir* stops (saltearlos cuando el precio iba a rebotar), nunca *agregarlos*. Como en ese harness suprimir cuesta plata por sí solo, el brazo era **estructuralmente incapaz** de superar su umbral, por bien que eligiera. Si el oráculo sólo puede empujar hacia el lado que el eje penaliza, no está midiendo sensibilidad: está midiendo el costo de ese lado.
2. **El umbral del oráculo va contra un control IGUALADO, no contra el baseline.** Medido en T26: suprimir al azar a la misma tasa costó **−4.20 pp**, y elegir bien valió **+2.33 pp de CAGR / −11.1 pp de maxDD**. Contra el baseline el oráculo "fallaba" (−1.87 pp); contra el control igualado se veía clarísimo que el harness **sí** distingue calidad. Un oráculo que cambia el *número* de eventos además de *cuáles* necesita su control con el mismo número.
3. **El control igualado tiene que ser una función pura de (semilla, ticker, fecha) — T164.** El de la T26 sorteaba con `(semilla, fecha, **índice de barra**)`, así que **cualquier refresh que mueva el `start` del cohorte lo re-sortea entero**: medido, el **51%** de las decisiones se da vuelta para las mismas fechas al recortar 24 barras de la cabeza. Y sin el ticker en la clave era una **moneda por fecha** —176 de 176 decisiones idénticas entre dos tickers—, o sea que suprimía en bloque el mismo día en toda la cartera: eso no es *«suprimir la misma proporción sin elegir»*, es elegir por fecha, y le infla la varianza del drawdown, que es justo la métrica con la que se lo compara. **Lo que costó:** el `ΔmaxDD` del oráculo contra el control pasó de −15/−17 pp a **−4.30 pp**, cruzó el umbral de −5.00 y dejó **INVÁLIDAS dos corridas con veredicto publicado VÁLIDO** (T37 y T47). Un control que se re-sortea no es un control: es otro experimento cada vez.
4. **El oráculo tiene que elegir DENTRO de la población que el brazo puede tocar (T54).** El de la 54 elegía, con presciencia perfecta, entre **todos** los candidatos del día. Pero un umbral sólo mueve a los trades cuyo excedente cae en el intervalo que corre — y como el excedente **es el techo del retorno**, "los que mejor terminan" son casi exactamente **"los inmunes al umbral"**. Resultado: el anti-oráculo salió **igual al baseline dígito por dígito** (mismas 2520 posiciones), o sea que no cambió una sola salida. Un oráculo que no puede moverse no acota nada. La construcción correcta es sobre la **población diferencial**: `k*` a la mitad peor (oráculo) y a la mitad mejor (anti-oráculo), ordenadas por el retorno realizado del baseline e igualadas en tasa por construcción.
5. **El control se calibra en cada corrida y se compara contra la mediana de 21 sorteos — 479.** Usá `analysis/sanity_oraculo.py` (`correr_sanity_v2`), no `RANDOM_KEEP_PROB` ni un sorteo suelto: un guard (`tests/test_sanity_oraculo_v2_t479.py`) no deja que un script nuevo arme el control sin él. **Por qué:** la tasa del control es **por consulta**, y un stop suprimido se vuelve a consultar mientras el precio siga debajo, así que 0,463 por consulta deja pasar ~65% de las salidas y no el 46%: el control de la T26 nunca estuvo igualado fuera de su marco (la 478). Y contra **un** sorteo, la pata de la caída es ruido (5 a 11 pp entre el p10 y el p90). El v2 calibra la `keep_prob` por bisección para igualar la fracción de salidas del oráculo, y exige los umbrales del runner contra la **mediana**. Los runners publicados siguen imprimiendo su v1 para reproducir; su validez la da `scripts/releer_validez_t479.py` y está en `docs/VALIDEZ_VEREDICTOS.md`. Pre-registro: `docs/sanity_oraculo_v2_prereg_t479_2026-12-01.md`.

**El síntoma, para reconocerlo en el smoke:** un brazo de sanity que reproduce el baseline **al dígito** (mismo CAGR, mismas posiciones tomadas, misma tenencia) no es ruido ni un empate — es que **no hizo nada**. Ese brazo hay que rediseñarlo *antes* de la corrida completa, no leerlo después.

**Y el criterio conserva su filo aunque el oráculo esté bien puesto (T54).** Si aun eligiendo con información perfecta *dentro de la población afectable* los dos oráculos no se separan, la corrida es **INVÁLIDA** y no hay veredicto — pero el hallazgo que se publica es que **ese knob no es explotable ni con presciencia perfecta**. Declararlo **antes** de correr es lo que impide que suene a racionalización. Segundo síntoma, del mismo caso: **si el candidato SUPERA a su propio oráculo, no está midiendo el mecanismo que dice medir** (T54: `k1.50` 10.73% contra 9.87% del oráculo — el +1.56 pp venía de la cascada de slots, no de la barrera).

**Y la lección de lectura:** con ratio de selección alto (T26 midió **~55:1** — 143.096 candidatos BUY para 10 slots), una salida no compite contra la recuperación del propio nombre sino contra **el próximo candidato de la fila**. Toda métrica de "salimos antes de tiempo" (rebote post-salida, MFE no capturado) es engañosa si no se la pone contra el costo de oportunidad del slot.

## Brazos condicionados a régimen (decisión de Chapa, 2026-08-19)

Un candidato **puede ser una política condicional** —opera en un régimen y se apaga o se
achica en otro— y eso cuenta como candidato de primera clase, no como truco. Lo que **no** se
hace nunca es sacar los períodos malos de la muestra de evaluación.

**Por qué la distinción importa:** el criterio de robustez de régimen (C5 en la serie
26b/34/37) exige signo estable en los cuatro regímenes con **una sola** regla incondicional.
Eso mata por definición a toda estrategia buena en un régimen y mala en otro — y ahí murieron
las tres tareas más prometedoras de la serie: **T26b** (−0.15 pts en 2018Q4), **T34** (−1.18
pts), y sobre todo **T11b**, el **único brazo con alpha medido** (CAGR 12.89% vs 3.9% del azar,
Sharpe 1.24) que pierde sólo en `bear_2022` y `2018Q4`. La respuesta correcta no es aflojar el
umbral: es dejar que el candidato **sea** condicional.

**La versión legítima ya está shipeada y activa:** **T20** escala exposición según régimen con
un detector point-in-time (`analysis/market_regime.py`, SPY vs SMA200, `is_risk_off` busca la
última fecha **estrictamente menor** ⇒ sin look-ahead) y mejora Sharpe, CAGR y maxDD **a la
vez**. Es la única decisión de la serie cableada en la cuenta viva.

**Reglas para pre-registrar un brazo condicional:**

1. **El detector es parte del sistema, no del análisis.** Tiene que correr point-in-time con
   datos que existían ese día, y evaluarse **adentro** del brazo. Un gate calibrado mirando el
   resultado no es una política, es una etiqueta puesta después.
2. **C5 se mide a nivel CARTERA por ventana de régimen, no por trade.** Un gate que deja de
   operar en el bear tiene ~cero trades ahí, así que el Δ *por trade* es vacío y **pasaría el
   criterio sin hacer nada**. Lo que decide es el **retorno de la cartera durante los días de
   ese régimen**, con el cash contando como 0. Así "no operar" se premia si evita la caída y
   se castiga si se pierde la recuperación.
3. **Se reporta `n_trades` por régimen** junto al retorno, para que se vea si el brazo pasó
   porque le fue bien o porque no jugó.
4. **Preferir el mecanismo ya validado.** Si existe un overlay shipeado —el escalado por
   régimen, `paper_regime_scale_factor`— el candidato primario es el que lo reusa: no pide flag
   nuevo ni mecanismo nuevo, y su validación no se paga dos veces. Las variantes nuevas (hard
   gate, `confirm_days`) van como secundarias.
   **El valor vivo se lee, no se recuerda:** `analysis.harness_config.LIVE_REGIME_SCALE_FACTOR`
   (que el guard de la tarea 130 compara contra el `settings.json` vivo). Acá decía *«hoy: el
   factor **0.50**»* y el vivo pasó a **0.25** el 2026-09-07 — o sea que esta línea estuvo
   mandando a construir el candidato primario sobre un mecanismo que ya no corría (tarea 137).
5. **El gate paga su costo de selección.** Agregar un eje condicional agranda el espacio de
   búsqueda: el brazo se pre-registra, no se retrofitea sobre un veredicto ya publicado.

**Lo que NO es aceptable:** excluir 2008 / COVID / 2018Q4 / bear-2022 de la población para que
los números salgan mejor. No mejora la capacidad predictiva — borra la evidencia de cuándo
falla el sistema, y la cuenta llega al próximo stress sin haberlo medido. Si un brazo sólo
funciona sacando los bears, el hallazgo **es** que tiene crash-risk.

## Brazos que son una POLÍTICA ALEATORIA (T39 — RANK-NEUTRAL)

Cuando el candidato no es una regla determinista sino **una política con azar adentro**
(orden aleatorio rotado, desempate no persistente, muestreo), tres reglas que salieron de
la T39:

1. **La política es una distribución; se cablea una realización.** Se corren K semillas y
   el criterio de retorno se lee sobre la **mediana**, pero hace falta además un criterio
   sobre la **cola**: si sólo gana con algunas semillas, no hay política validada — hay una
   apuesta, porque la semilla que va a producción se elige **a ciegas**. La T39 pidió que
   ganaran **las K** y falló 15/20.
2. **La semilla que se shipearía se declara en el pre-registro, antes de correr.** Elegir
   después la que mejor rindió es seleccionar el ganador post-hoc con otro nombre.
3. **El brazo tiene que ser una función pura de sus argumentos**, no del orden de las
   llamadas (`analysis/rank_policy.py`: `blake2b` de `(semilla, fecha, ticker)`, con golden
   value testeado). Si depende del orden de llamada, el objeto medido **no es
   implementable en el engine** —que ve otro conjunto de candidatos cada scan— y no
   sobrevive a un cambio de población. La T21 lo tenía así (tarea 40) y su medición se
   sostuvo por casualidad: `portfolio_sim` pide la clave una vez por candidato del día.

### El nulo tiene que estar pareado en PERSISTENCIA

"Sin información" no es una sola cosa. Un orden **fijo** (alfabético, permutación fija) y
uno **rotado** son igual de ignorantes y **no rinden igual**: la T39 midió que persistir el
orden cuesta **1.21 pp de CAGR por sí solo**, porque concentra el book en el mismo
subconjunto elección tras elección. Por eso el alfabético de la T21 no era un baseline
neutro y su +3.10 pp era suerte de una realización de una familia ancha (7,6 pp).

- Correr **las dos familias** (fija y rotada) acota al candidato sin depender del supuesto.
- Y para saber **cuál punta aplica**, medir la autocorrelación de rango de la clave **al
  horizonte de tenencia**, no a un día: el `buy_score` da ρ=0.59 a 1 rueda pero **0.16 a 8**
  (su tenencia media), o sea que está mucho más cerca de la punta rotada. Extrapolar el
  lag-1 como AR(1) habría dado 0.015 — el decaimiento real es más lento, así que **se mide,
  no se asume** (`rank_autocorr(key, pool, lag=k)`).

### Modelar los gates de re-entrada puede mover un HALLAZGO, no sólo la escala

La T33 dejó el criterio *"¿los brazos disparan barreras a tasas distintas?"* — si no, el
desvío es un nivel común y se cancela en la comparación. **Ese criterio no cubre los gates
de re-entrada (`live_gates`, T34).** Los gates no cambian el nivel: cambian **quién entra**,
y en un harness cuyo eje es *quién entra* eso es el eje mismo.

Medido en la T39: con `touch` + `live_gates` el ranking vivo pasa de estar **por debajo de
la banda entera** del azar (T21/T33) a caer **adentro** de la banda, y el déficit se achica
de −3.23 a −1.80 pp. Mismo runner, misma población, con el sanity de reproducción en `OK`.
**Antes de re-leer un veredicto de ranking o selección, `live_gates` no es opcional.**

**Pero no al revés: que el desvío exista no quiere decir que muerda.** La tarea 36 aplicó
el criterio a los once harness publicados (`docs/reentry_decl_t36_2026-09-07.md`) y hay
**tres** clases, no dos, según qué kwarg difiera entre los brazos del runner:

| si los brazos mueven… | clase | lectura |
|---|---|---|
| `so_params` / `atr_p` / `tp_mult` / `stop_mult` / `time_stop` | **salida** | criterio de la T33: ¿cierran ciclos a tasas parecidas? Si sí, nivel común |
| `rank_score`, o un `entry_filter` que llega a 0 | **selección** | el criterio NO alcanza: `live_gates` obligatorio |
| sólo `size_weight`, o un `entry_filter` que nunca llega a 0 | **sizing** | se cancela **en forma** pero no en **exposición** |

La clase de sizing es la más limpia y conviene saber por qué: con `shares = notional /
entry_price` sin redondeo y costos proporcionales, el `ret` de un ciclo es invariante al
notional, y el cash **nunca** rechaza una entrada (`notional = min(notional, cash)`). O sea
que los gates borrarían **exactamente los mismos candidatos** en todos los brazos. Lo que
eso **no** garantiza es que los brazos estén igual de expuestos a ese borrado — que es
justamente el eje —, y por eso T20 quedó como la única de las once que pide re-lectura.

> **Los dos números de arriba son de la corrida de la T39** y siguen bien atribuidos a **su**
> muestra: aquella corrida fue limpia y la **68** declara que **ningún veredicto se
> re-publica**. Lo que caducó es la cifra que esta skill daba como referencia *en presente*
> —decía que el sanity *"devuelve el 1.97% al dígito"*, y hoy devuelve **0.46%**—. Por eso ya
> no se repite acá ningún valor: **el número vive en la constante** (`SANITY_T33_CAGR`), que
> es lo único que no puede caducar. Es la lección de la tarea 72: un doc de veredicto cita su
> muestra y envejece bien; **una skill afirma en presente y se lee cada sesión**, así que
> cuando su número deja de valer, **dirige mal**.

## "El brazo muerde": cómo especificarlo cuando el brazo ESCALA (T38 — costó una corrida)

El sanity de *"el candidato cambia algo"* se venía escribiendo como **≥10% de trades
distintos** (26b, T34, T37, T39) y funcionó siempre — porque esos brazos **bloqueaban o
cambiaban qué se toma**. La T38 lo copió para un brazo que **escala el tamaño** y la
corrida salió **inválida** con el gate funcionando perfectamente:

- El candidato `G_half` **nunca bloquea** (factor 0.5, no 0), así que toma **exactamente
  los mismos tickets** que el baseline ⇒ `trade_diff ≡ 0` **por aritmética**, no por
  resultado.
- La segunda pata —*"o ≥10% del capital desplegado"*— tampoco lo ve, porque
  `portfolio_sim` **redespliega el cash liberado** en la próxima entrada: achicar una
  posición no baja el capital invertido a 10 años, lo **reasigna**. Medido: el gate
  achicó el **11,4%** de las entradas y el agregado sólo se movió **7,9%**.

**La regla:** para un brazo que escala, el sanity va sobre **la fracción de entradas (o
de capital) que el brazo efectivamente tocó** — `size_factor < 1.0` en los trades del
candidato—, no sobre el agregado ni sobre el solapamiento de tickets. Y en general:
antes de congelar, preguntarse **si el brazo puede mover esa métrica por construcción**.
Si la respuesta es no, el criterio no mide nada.

**Y la parte incómoda:** en la T38 esto se anticipó **antes** de correr (quedó en el
docstring del helper y en un test) y **la corrida se declaró inválida igual**, porque el
criterio congelado manda. Anticiparlo sirve para escribir el descriptivo que explica el
fallo, no para saltearlo.

## El perfil de régimen puede ser una propiedad de la POBLACIÓN, no de la señal (T38)

T11b cerró NO-SHIP porque su brazo *"fallaba sólo por régimen"* (`bear_2022` −2.01
pts/trade). La T38 lo descompuso en cuatro configs y el resultado cambia cómo hay que
leer todo criterio de régimen:

- Cambiar **la regla de salida** (`eval_mode` + `fill_mode` + `live_gates`, los tres de
  golpe) **no mueve el perfil**: baja el nivel, mantiene el signo de cada ventana.
- Cambiar **la población** (41 → 127 tickers, 5 → 10 slots) **lo da vuelta**:
  `bear_2022` pasa de −2.01 a **+0.46** y `covid_2020` de +1.71 a **−0.92**.
- El porqué está en los `n`: con 41 tickers cada ventana de stress tenía **10-20
  trades**. Triplicar la muestra da vuelta el signo en **dos de tres**.

**Antes de leer un criterio de régimen, mirar `n` por ventana.** Con 10-60 trades no se
distingue crash-risk de ruido de muestra, y una política condicional construida sobre
ese perfil puede quedar apuntada **al régimen equivocado** — que es exactamente lo que
le pasó al gate de la T38: en la config viva `bear_2022` es donde la señal **gana**.

## El criterio de régimen: la tolerancia se COMPUTA, no se elige (T46)

El criterio de robustez de régimen de la serie —C5 en 26b/34/37, §6.5 en T11b— usaba una
tolerancia de **−0.05 pts por trade** por ventana. La T46 midió su potencia:

- **La potencia para detectar ±0.05 pts es 5,0-5,3%** en las tres ventanas de stress de
  las **dos** poblaciones. α es 5% ⇒ **potencia nula: rechaza al nivel del azar.**
- El efecto detectable al 80% es **±0.95 a ±4.73 pts** según ventana y población
  (`n` de 20 a 407). La tolerancia estaba **19-95× por debajo** de eso.
- **Los cuatro rechazos que produjo** (26b −0.15 y −0.08; 34 −1.18; T11b −2.01) caen
  todos **por debajo** de lo detectable en su propia muestra.
- **El criterio no es inservible; el umbral sí.** Con efectos de −2,5 a −3 pts la
  estabilidad de signo es 95-100%. Con décimas, 53-66% — una moneda apenas cargada.
- **La versión de cartera tampoco rescata:** el Δ pareado por ventana da P(signo) 58-92%,
  nunca cerca del 95%. Y ojo: el **nivel** de la ventana sí es estable, pero *"la cartera
  perdió en el bear"* habla del **mercado**, no de la política.

**Cómo se escribe un criterio de régimen a partir de ahora:**

1. Calcular `detectable_mean_effect(σ, n)` de cada ventana **antes** de congelar, y
   declarar la tolerancia **por encima** de ese número. Es una línea.
2. El **gate** va sobre el **agregado de las tres ventanas de stress** (ahí hay `n`), y
   falla sólo si el **IC95%** del Δ está **enteramente** del lado malo. Rechazar por el
   punto estimado con el IC cruzando cero es lo que la serie venía haciendo.
3. Las ventanas individuales son **descriptivo obligatorio** (con `n`, IC y P(signo) al
   lado), nunca motivo de rechazo por sí solas.
4. El peso de la decisión va a los criterios **con** potencia: bootstrap pareado sobre la
   serie diaria completa (T≈2.280), maxDD, walk-forward.

**Y la advertencia de fondo:** un criterio con potencia 5% **no es conservador**. Acepta y
rechaza arbitrariamente. Un test que no puede detectar el efecto que dice vetar no está
protegiendo nada — está generando rechazos al azar y disfrazándolos de hallazgo.

Herramientas: `detectable_mean_effect`, `sign_stability`, `block_sign_stability`,
`block_delta_sign_stability` (pareada) en `analysis/walkforward_power.py`;
`scripts/run_regime_power_t46.py` corre las cuatro lecturas sobre las dos poblaciones.

## Un smoke sobre universo chico NO predice el sanity del oráculo (T49)

Un smoke con 25 tickers es la forma correcta de probar la **cañería** de un runner nuevo, y
es **engañoso para cualquier umbral**. Medido en la 49, mismo brazo y mismo código:

| universo | `ORACULO_PRIO` − baseline |
|---|--:|
| 25 tickers | **+2.50 pp** |
| 127 tickers | **+51.35 pp** |

**El mecanismo:** el poder de un oráculo escala con **la cantidad de candidatos por día**.
"El mejor del día" es muchísimo mejor cuando el día trae 50 candidatos que cuando trae 8.
Cualquier sanity de la forma *"el oráculo despega ≥ X pp"* mide, en un universo chico, algo
que no tiene nada que ver con lo que va a medir en el grande.

**Qué hacer:** usar el smoke para verificar que el runner corre, que la contabilidad cierra y
que los brazos se distinguen — **nunca** para anticipar si un umbral pasa. Y si un sanity se
va a leer contra un número, que el número **salga de la muestra** (un percentil de la banda del
control) en vez de ser un `pp` elegido a mano: así el umbral escala solo con la población.

*(En la 49 esto costó una enmienda al pre-registro que, medida sobre la población real,
resultó innecesaria: el sanity original habría pasado. La enmienda mejoró el criterio pero no
rescató nada, y el veredicto lo dice así.)*

## Antes de barrer un parámetro de SALIDA, medí la POBLACIÓN que toca (T13 → T51)

Un tope de tenencia, un time stop, una barrera nueva: todos se pre-registran con una grilla, y
la grilla **tiene que salir de la distribución de tenencia**, medida **antes** de congelar. En la
cuenta viva (10 slots; **medida sobre los 127 tickers de entonces** — hoy son 126, tarea 156) esa distribución es:

media **8,0** ruedas · p50 **7** · p75 **11** · p90 **16** · p95 **19** · p99 **25** · **máx 37**

| tope N | trades tocados (de 2.509) |
|--:|--:|
| 10 | 809 (**32%**) |
| 15 | 324 (**13%**) |
| 20 | 98 (3,9%) |
| 30 | **6** (0,24%) |
| 40 y 60 | **0** (0,00%) |

En la T51 **un tercio de la grilla pre-registrada era inerte**: los brazos de 40 y 60 ruedas dan
`Δ = 0.0000` porque son **literalmente el mismo brazo** que el baseline. Y lo que cierra las
posiciones es el flip de señal (**48,5%**) más las barreras ATR (**51,2%**); el `cap_days=250` del
harness dispara en el **0,36%**.

**Tres reglas que salen de ahí:**

1. **Correr la distribución de tenencia del baseline ANTES de elegir la grilla.** Un brazo que no
   toca ningún trade no es "no significativo": es el baseline con otro nombre, y ocupa un lugar en
   la grilla, en el walk-forward y en el costo de multiplicidad.
2. **Un acuerdo perfecto de walk-forward no es evidencia si la regla casi no se ejecuta.** En la
   T51 el walk-forward eligió `N=30` en **5/5 folds** — sobre **seis trades**. Fuera de muestra el
   procedimiento dio **el mismo dígito** que el baseline (1.89% vs 1.89%). **Mirar la población
   antes que el acuerdo.**
3. **Reusar el sanity de población de la T13** (`≥5%` de los trades alcanzados por la regla). Un
   brazo por debajo se reporta **«sin población» — sin poder, NO refutado**. Confundir las dos
   cosas es lo que hizo que el enunciado de la T51 casi descartara la tarea (tarea 57).

**Y el corolario del oráculo:** a una tasa de intervención muy baja, el oráculo con **presciencia
perfecta pierde contra el baseline** (T51: 2.93% vs 3.23%). Cuando el techo de la intervención está
por debajo del piso, el resultado del candidato **no es interpretable a esa tasa** — es el caso
extremo de la lección de la 49 de acá arriba.

**El instrumento, para que no dependa de acordarse (T58):**

```python
from analysis.harness_config import announce_grid

# apenas hay baseline, ANTES de correr los brazos y el walk-forward
grid_pop = announce_grid([t.held_days for t in base_res.trades], GRID_N, file=log)
grid_pop.viable   # los valores con población: los que el walk-forward debería recorrer
```

Imprime la distribución (media/p25/p50/p75/p90/p95/p99/máx) y, por cada valor de la grilla, cuántos
trades toca — marcando **INERTE** (0 trades: es el baseline con otro nombre) y **sin población**
(bajo el 5% de la T13). Es el par de `announce()`: aquél declara la **config** antes de simular,
éste declara la **muestra de la grilla** antes de elegir el brazo. Sólo imprime: no filtra la grilla
sola, porque sacar brazos después de congelar el pre-registro sería re-especificar.

**Y su límite, medido (T54) y tapado (tarea 62): cruzar el umbral NO es cambiar de comportamiento.**
La población que mide `grid_population` es una **cota superior**, y puede estar muy por encima de la
efectiva. En la 54, sobre la misma corrida: **336** trades cambian de estado de armado del trailing
(17,98% — pasa el ≥5% con holgura) y **25** cambian de fecha o de motivo de salida. **Trece veces
menos.** Un trailing armado que nunca dispara deja la salida idéntica, y la misma forma aparece en
cualquier barrera condicional (el TP que no se toca, el stop que no se perfora, el cap al que otra
salida se adelanta). O sea que un brazo puede pasar el sanity **con holgura** y no tener población
efectiva ninguna — y su Δ chico se leería como *"el mecanismo no sirve"* cuando lo que pasa es que
**casi no se ejecutó**.

```python
from analysis.harness_config import announce_effective

# el TERCER banner, YA con el brazo corrido
eff = announce_effective(exit_sig(base_res), exit_sig(cand_res), crossed=keys_star, file=log)
eff.realization   # qué fracción de la cota se realiza (la 54: 25/336 ⇒ sobrestima 13×)
eff.inert         # no cambia NI UNA salida ⇒ un veredicto ahí es sobre nada
```

`exit_sig` es del runner a propósito: mapea `(ticker, entrada) → firma de la salida`, y **qué cuenta
como cambiar de salida lo decide el runner** — la `(fecha, motivo)` de la 54 es la más estricta que
se usó. El banner declara **las dos** poblaciones (cruzada y efectiva) más el factor de
sobrestimación.

**La decisión de la 62, que es la parte que hay que respetar al escribir el próximo pre-registro:**

1. **El gate sigue siendo la cruzada**, con el `≥5%` de la T13. Ese umbral **se calibró sobre la
   cruzada**; leerlo sobre la efectiva sería mover el listón con un número que nadie midió, y encima
   hacia atrás sobre veredictos ya publicados.
2. **La efectiva se DECLARA, no gatea** — con una sola excepción, que no necesita calibración
   ninguna: **efectiva cero**. Un brazo que no cambia ni una salida no es "no significativo", es el
   baseline con otro nombre en la punta que importa (`eff.inert`).
3. **Un umbral positivo sobre la efectiva pide medir su poder primero** —cuántas salidas cambiadas
   hacen falta para detectar un efecto de tamaño dado—, y eso no está medido para este eje. Sin esa
   medición cualquier número sería especulativo (regla 2).

**Y el orden, que es lo que más fácil se rompe:** la cruzada se computa sobre el **baseline**, así
que se puede mirar *antes* de congelar y por eso **fija la grilla**. La efectiva **exige haber
corrido el brazo**: es un sanity **post-corrida**. Un pre-registro que la pida como criterio de
grilla está pidiendo un número que todavía no existe.

## La rejilla de SALIDA stop × trailing (T167 → T170 → 472 → T477): no se barre otra vez, y una salida se decide en el marco alfabético con el costo del vivo, con veto del vivo (481)

Antes de pre-registrar otro barrido de `atr_hard_stop_enabled`/`atr_stop_mult` × `atr_trail_mult`,
leer esto: **esa rejilla no se vuelve a correr sobre la misma ventana rodante.**

**T167 — la evidencia de una política viva dejó de reproducirse.** La T37 publicó **SHIP por los
nueve criterios** el 2026-08-27 y la cuenta adoptó su candidato, `soff_t2.0` (stop duro apagado +
trailing 2.0; el valor vivo se lee de `LIVE_HARD_STOP_ENABLED`/`LIVE_TRAIL_MULT`, no de acá). Re-corrida
con el instrumento sano (T164) sobre la muestra del 2026-09-09 —nueve sanity en OK, constantes de
reproducción exactas— dio **NO-SHIP por cuatro criterios**: ΔCAGR fuera de muestra −1.17 pp, el IC
del bootstrap cruzando cero, la cola, y el mismo brazo en sólo 3 de 5 folds. In-sample el candidato
**seguía ganando**; lo que no sobrevivió fue la generalización. Y el doc de agosto ya lo decía en
sus reservas: *«el margen fuera de muestra está dominado por un fold»*. Dos lecciones:

- **Un SHIP cuyo margen OOS cuelga de un fold no es una política validada: es una realización.**
  La reserva escrita al publicar era el resultado, un mes antes.
- **Una decisión viva puede quedarse sin la evidencia con la que se tomó y nada avisa.** Sólo
  re-correr el veredicto después de un refresh lo ve.

Doc: `docs/stop_value_rerun_t167_2026-09-10.md`.

**T170 — la elección de celda NO es decidible con esta muestra.** Chapa decidió no tocar la política
y pre-registrar un gate **sin selección**: dos brazos fijos, nombrados por procedencia antes de mirar
(el vivo y el que tenía evidencia antes del 2026-08-27). Veredicto **NO MOVER**: D1 pasa y D2-D5
fallan, con el desafiante costando +15.8 pp de maxDD in-sample. Y la pregunta descriptiva, con
regla de lectura congelada: de las 14 celdas de la rejilla, **ninguna** tiene un IC95% del ΔCAGR
fuera de muestra (pareado contra el vivo) que excluya el cero. **La serie 26 → 26b → 34 → 37 → 167
eligió una celda distinta cada vez porque estaba leyendo ruido.** Doc:
`docs/exit_policy_t170_2026-09-10.md`.

**Corregido por la 472 (2026-11-27): esa lectura salió del intervalo equivocado.** El IC de cada
celda venía del bootstrap sobre la muestra **completa**, y el §7 congeló el del ΔCAGR **fuera de
muestra**. Con el IC de las mismas curvas OOS, **cuatro celdas lo tienen entero positivo**, a los
dos costos: `soff_toff`, `s4.0_toff`, `s6.0_toff` y `s4.0_t3.0` (el trailing apagado o en 3,0),
de +3,2 a +4,2 pp por año. Por la regla congelada, cada una abre su propio pre-registro con gate de
multiplicidad —la **477**—, y con un Bonferroni sobre las 14 ninguna pasaría. El veredicto del gate
(NO MOVER) no cambia. **La lección:** un descriptivo que pone en la misma línea un punto de una
muestra y un intervalo de otra se lee mal sin que nada avise; se notó recién cuando el costo del
vivo (la 469) dio un punto positivo con el intervalo entero negativo.

**T477 — las cuatro no sobreviven a la multiplicidad, y el marco del vivo rompe el sanity del
oráculo.** Pre-registro con la familia entera (las 14, no las cuatro), Romano-Wolf sobre el mismo
bootstrap pareado (`romano_wolf_stepdown`), los D1–D5 de la T170 y el C9 de ruina de la T37, y el
marco del vivo (orden y costo) como el que decide. **Corrida INVÁLIDA:** con el orden del vivo, el
oráculo del stop baja la caída sólo 3,61 pp contra su control (el sanity pide 5,00) — la **478**.
En los dos marcos alfabéticos, que sí son válidos, ninguna celda pasa: los p sin corregir de 0,009
a 0,021 quedan en 0,115–0,208 ajustados. Doc: `docs/candidatas_rejilla_t477_2026-11-27.md`. **Dos
lecciones:** (a) un sanity calibrado en un marco puede no pasar en otro, y eso deja al marco sin
veredicto, no al revés. **La 478 midió por qué, y era peor:** el control «igualado en tasa» no
lo está desde que la población pasó a 10 slots y 126 tickers (deja ~65% de las salidas por stop
contra ~50% del oráculo), y contra **un** sorteo el ΔmaxDD varía 5 a 11 pp: el sanity pasa en 10 a
17 de cada 21 sorteos según el marco. Se descarta como gate en cualquier marco
(`docs/oraculo_sanity_t478_2026-11-27.md`). **El reemplazo es el v2 de la 479** (regla 5 de *Cómo NO
construir un brazo oráculo*), y con él **ninguna validez publicada cambia**: el marco con gates
(T34, T37, T47, T170, 477 alfabética) pasa con la mediana en +4,62 / −7,13 pp, y el del vivo falla
con −3,29 pp de caída **sea cual sea el sorteo** — la 477 no quedó inválida por suerte, como leyó
la 478 contra el control viejo (`docs/sanity_oraculo_v2_t479_2026-12-01.md`). Un test de salida
en el marco del vivo no se puede validar con este oráculo: la **481**.
**Antes de confiar en un sanity contra un control aleatorio, correrlo con varios sorteos y medir
que el control iguale lo que dice igualar.** (b) la correlación
entre celdas no abarató la corrección tanto como se esperaba: para la primera de la tabla,
Romano-Wolf quedó en el orden de Bonferroni.

**Cuatro reglas que salen de ahí:**

1. **Ningún barrido nuevo sobre esta ventana: las cuatro candidatas de la 472 ya pasaron por la
   477 y no sobrevivieron** (decía *«la rejilla queda cerrada»*, sobre la lectura que corrigió la
   472). Refrescar la ventana `10y` unas
   semanas después **no** es muestra nueva: comparte casi todas las barras (T48). Un sexto barrido
   sobre esa ventana sólo puede producir otro orden del mismo ruido. El pre-registro que la reabra
   tiene que declarar **qué** la hace muestra nueva.
2. **Cuando la pregunta es «¿movemos lo vivo?», el gate va SIN selección.** Un criterio fuera de
   muestra que mide *el procedimiento de selección* (el C1 de la T37) premia a quien minó la
   rejilla. Dos brazos fijos nombrados antes de mirar —con un test que **cuente las simulaciones**
   por fold (`tests/test_exit_policy_t170.py`)— miden la política.
3. **El resultado esperado se escribe antes de correr, y la carga de la prueba es asimétrica.** La
   T170 escribió «NO MOVER» en el pre-registro y exigió **todas** las condiciones para el cambio: así
   *no mover* queda medido y no es inercia.
4. **Un test de salida se valida y se decide en el marco alfabético con el costo del vivo, y el
   marco del vivo veta (la 481, 2026-12-02; confirmada por Chapa ese día).** El del vivo (orden por `ml_probability`) corre
   igual y se publica como descriptivo declarado; si ahí el Δ del criterio principal tiene el
   signo contrario al del marco que decide, el cambio no se shipea. **Salvo que el candidato haya
   salido de mirar el marco alfabético:** entonces ese marco está contaminado (la 477 §0) y no
   decide, y sin otro marco validado el candidato no se puede validar. Por qué: en los tres marcos de
   la 477 la pata de caída del sanity es **un solo episodio**, el crash de 2020, y en el del vivo
   la cartera llega a él con menos stops (40 contra 54 y 50) y cae menos (39,45% contra 44,22 y
   41,54): el margen para mover la caída es más chico, y un sanity diseñado ahora para ese marco
   se elegiría sabiendo que el de −5,00 falla ahí. Doc: `docs/caida_marco_vivo_t481_2026-12-02.md`.

## Demorar la salida por señal (Gate 2b) está CERRADO — y `stop_mult=0.0` NO apaga el stop (T219)

Antes de pre-registrar otro barrido de `paper_signal_sell_min_age_bdays` o de la demora de la venta
por señal, leer esto. **Veredicto: NO-SHIP, ningún brazo pasa, eje cerrado.** El efecto es real,
grande y monótono en la muestra completa, pero se compra con tiempo de tenencia, sube el drawdown en
los brazos que más ganan y **se da vuelta en las ventanas de stress**: la misma forma que mató al
brazo C_A4 de la T7, replicada sobre otra perilla y otra población. Doc:
`docs/signal_exit_delay_t219_2026-09-22.md`.

**La trampa, que produjo un primer intento decidible y FALSO.** `stop_mult=0.0` no es «stop
apagado»: pone el stop **en el precio de entrada**, y dispara ante cualquier baja. El centinela de
«sin stop» es `_NO_STOP = 1e9` (`analysis/scaleout_replay.py`). El intento inválido dio 8.838 trades
de 1,6 días y CAGR del baseline −17,89% —contra 2.531 trades y +8,78% en la corrida válida— y **los
sanity de oráculo y contabilidad pasaban**, con Δ entre brazos razonables y una curva monótona. Lo
cazó comparar el baseline contra un número **ya publicado** (el `soff_t2.0` de la T170). Dos reglas:

1. **Para apagar una barrera, usá el centinela del módulo, nunca `0.0`.**
2. **Todo runner nuevo ancla su baseline a un número publicado del mismo brazo** cuando existe:
   es el único sanity que ve un brazo mal configurado que sigue siendo coherente consigo mismo.

## La reconciliación vivo ↔ harness por equity NO es decidible con la muestra de la cuenta (T220)

Antes de pedir *«corré el harness sobre la ventana de la cuenta y compará la equity»*: la ventana de
la cuenta 2 atraviesa **tres configuraciones** (stop duro ON hasta el 2026-08-26, factor de régimen
0,50 hasta el 2026-09-06, screen de universo desde el 2026-09-07), y el tramo más largo tiene **43**
round-trips. Con esa muestra sólo se detectan desvíos de equity mayores a ~7,6%, y el de la T33 —que
dio vuelta un veredicto— valía ~1,2 pp en un trimestre. **Lo que sí funcionó fue buscar el desvío
por mecanismo**, no por resultado: así apareció el de dividendos (2,54%/año, que pasó a ser la
clave `dividendos` de `deviations_keyed()`). Doc: `docs/reconciliacion_vivo_harness_t220_2026-09-21.md`.

## El control IGUALADO EN TASA es lo que convierte un descriptivo en veredicto (T26 → T49)

Cuando un brazo **elige un subconjunto** —qué stops saltear (T26), a qué candidatos darles el
turno (T49)— la comparación contra el baseline mezcla dos cosas: **intervenir** y **elegir bien
a quién**. El baseline no interviene nunca, así que no separa.

El control correcto interviene **igual de seguido, en los mismos días, en la misma cantidad**, y
elige **al azar**:

- `analysis/rank_policy.rate_matched_priority(candidates_by_date, n_by_date, seed)` — el molde
  reusable (clave **pura**: `neutral_rank(seed, fecha, ticker)`).
- Se corre con **~20 semillas** y el gate va contra el **p95** de la banda, no contra un punto.
- **Los oráculos también van igualados en tasa**, si no el sanity es trivial.

Lo que esto compró en la 49: el descriptivo de la 45 decía **+4.21 pp** para *"priorizar el
evento"*. Con el control puesto, el candidato quedó **adentro** de la banda del azar **y** por
debajo del baseline — y encima se vio que a la tenencia del engine **intervenir a esa tasa
cuesta ~2 pp elijas lo que elijas**. Sin el control, ese +4.21 pp se cableaba.

## Un eje de config no declarado puede sostener un hallazgo entero (T45/T49/T50)

`cap_days` valía **20** en la familia T11b/T38/T45 y **250** en la T21/T23/T26/T39, y **ningún
pre-registro lo nombraba**. No era una diferencia de nivel: el **+4.21 pp** que la 45 publicó
como su hallazgo principal **se da vuelta a −1.42 pp** con la tenencia del engine.

Antes de congelar un pre-registro, listar **todos** los ejes de config del harness —slots,
universo, `cap_days`, `eval_mode`, `fill_mode`, `live_gates`, overlay— y decir cuál se usa y
por qué. Si un número se va a comparar contra el de otra tarea, los ejes tienen que coincidir o
la diferencia tiene que estar escrita. Ver también la tarea 48 (la ventana `10y` es **rodante**,
así que un número publicado tampoco dice contra qué **muestra** se midió).

## Un número publicado no dice contra qué MUESTRA se midió (T48 + T52)

**«Muestra» son DOS ejes: *cuándo* (la ventana) y *sobre qué* (la población).** La T48 cubrió
el primero, la T52 el segundo. Para acusar a la cañería hay que declarar **los dos**.


Los artefactos (`data/parquet/*__10y__1d.parquet`, `data/pit_signals/`) guardan una ventana
de 10 años **anclada al día del refresh**, no a una fecha fija: cuando se refrescan, **rueda**.
Medido — la T11b re-corrida con su comando publicado, un mes después:

| | publicado | hoy |
|---|--:|--:|
| CAGR | 12.89% | **12.77%** |
| Sharpe | 1.24 | **1.22** |
| tomadas | 420 | **419** |

**Los nueve brazos perdieron 1-3 entradas.** No cambió el código: cambió la muestra.

**Por qué importa para un pre-registro:** los sanity de reproducción de la serie usan
tolerancias de ±0.05 pp, y la deriva de un mes es **2,4× eso**. Con dos estados
(OK / FALLA) el paso del tiempo se reporta como *"cambió la cañería"* ⇒ **corrida
INVÁLIDA**. Es una máquina de invalidar corridas buenas.

**Qué hacer:**

- `announce(..., window=artifact_window(bars_by))` — el banner declara la ventana efectiva.
  Está cableado en **los runners de cartera** (sin número: el que había acá caducó — tarea
  135; si lo necesitás, contalo por AST sobre `scripts/`). Es el **séptimo** desvío en la
  numeración **histórica** —el orden en que se descubrieron, no cuántas líneas emite
  `deviations()` hoy— y ese ordinal **no** caduca, así que no lo "arregles".
- Un sanity de reproducción se escribe con `harness_config.reproduction_check(...)`, que
  devuelve **cuatro** estados: `OK`, `NO APLICA` (el ancla se midió sobre **otro universo**
  ⇒ no hay nada que reproducir; **no cuenta como OK**), `FALLA` (misma ventana **y** misma
  población ⇒ cañería ⇒ corrida INVÁLIDA) e `INDETERMINADO` (la muestra se movió, o no se
  sabe cuál era ⇒ **re-anclar la constante**, no buscar un bug). `INDETERMINADO` sigue
  bloqueando el veredicto, pero con el diagnóstico correcto.
- **Y un refresh mueve TAMBIÉN los umbrales de sanity que no están anclados (T164).** Los de
  clase `magnitud` —`SANITY_ORACLE_EDGE`, `SANITY_ORACLE_VS_RANDOM_CAGR`/`_DD`,
  `SANITY_ORACLE_MIN_DCAGR`, `SANITY_RUIN_MIN_DAMAGE`— se comparan contra **pp de CAGR/maxDD**,
  así que cuando la muestra nueva tiene menos alpha el instrumento pierde resolución y la
  corrida se declara **INVÁLIDA sin que nada esté roto**. Pasó el 2026-09-09: el **T37** (un
  SHIP publicado) y el **T47** quedaron inválidos y nadie se enteró, porque el re-anclaje sólo
  miró las constantes de reproducción — *«los diecisiete pasan a OK»* era cierto y angosto.
  **El umbral NO se mueve para que la corrida pase**: se re-corre, se mira si el sanity sigue
  en pie, y si no, se declara. El inventario vive en `tests/test_sanity_no_anclado_t164.py`: clasifica cada umbral de sanity
  en `magnitud` / `fraccion` / `construccion` / `anclado` / `tolerancia` y **lo deriva barriendo
  los runners**, así que no caduca. Una constante de sanity nueva no entra al repo sin declarar
  su clase — y los de clase `magnitud` son los que hay que re-mirar en cada refresh.
- Toda constante de reproducción **declara sobre qué ventana y sobre qué población se midió**
  (`measured_on=WINDOW_LIVE`, `measured_over=POPULATION_LIVE_ACCT2`). Sin
  las dos, un desajuste es `INDETERMINADO`: **no se acusa a la cañería sin evidencia**. La
  población de la corrida sale de `cfg.population(len(entries))` — `announce()` devuelve el
  `cfg`, así que es una línea.
- **La ventana es POR UNIVERSO (tarea 68), y elegir mal es un error silencioso.** Hay dos
  constantes y **ninguna es el default**: `WINDOW_LIVE` y
  `WINDOW_LEGACY`. **No copies acá sus valores**: son rodantes y se
  re-anclan en cada refresh (la última vez, la 157) — leelas de `analysis/harness_config.py`,
  que es donde viven, y donde `test_el_ancla_DESCRIBE_al_cohorte_real` las contrasta contra el
  cohorte de verdad. Difieren en el `start`, así que una sola no puede anclar a las dos — es
  el defecto que la 52 corrigió para la *población*, un eje más allá. El nombre viejo
  (`..._2026_08_09`) **no existe ni como alias, a propósito**: dejarlo habría permitido elegir
  mal en silencio, y hay un test que lo prohíbe en todos los `scripts/run_*.py`.
- **Acá decía que el `start` de la ventana viva lo fijaba AVB (la excepción de refresh de la
  tarea 63). Ya no.** AVB se refrescó por error el 2026-09-09 y su frame quedó en **27
  barras** (tarea 156): con `min(starts)..max(ends)`, un start tardío no mueve el mínimo ni un
  end temprano el máximo, así que **no fija ningún borde**. El ancla viva dejó de colgar de
  una excepción de refresh — que era justo el riesgo que ese párrafo marcaba. Hoy AVB es un
  **miembro inerte** (27 barras < warmup ⇒ cero entradas) y cada corrida lo declara vía
  `announce_inert_members`; qué hacer con él es la decisión abierta de la **156**.
- **El caso que motivó la T52:** el smoke de la 37 corrió sobre el universo legacy (41
  tickers) contra anclas medidas sobre el vivo (127) **con la misma ventana**, y los tres
  chequeos salieron `FALLA — MISMA ventana ⇒ cambió la cañería`. No había cambiado una línea.
  Antes de escribir un sanity nuevo: preguntarse si el ancla se midió sobre **esta** muestra.
