# El sanity «oráculo contra control» v2 — pre-registro del instrumento (Tarea 479)

**Fecha:** 2026-12-01 · **Escrito antes de la primera corrida que lo use** (regla 2): ninguna
simulación con el control calibrado corrió antes de este commit. · **Origen:** la 478
(`docs/oraculo_sanity_t478_2026-11-27.md`), que descartó como gate el sanity de un sorteo con la
tasa de la T26. · **Qué es:** un instrumento, no una decisión de trading. No cambia ningún
setting, ningún umbral de los runners ni la política viva.

---

## 0. Qué se sabe antes, y qué no

**Se vio (la 478):** con el control **viejo** (`RANDOM_KEEP_PROB = 0,463` por consulta), en los
cuatro marcos de la T170/477, el oráculo deja ~50% de las salidas por stop de la base y el
control ~65%; y contra 21 sorteos de ese control la mediana del ΔmaxDD del oráculo va de −9,77
(alfabético, harness) a −5,06 pp (vivo, vivo), con el ΔCAGR por encima de +1,50 pp en el p10 de
los cuatro.

**No se vio:** ningún control calibrado, en ningún marco; ni el T26, el T26b, el T219 ni el
marco de la T34/T37/T47 contra más de un sorteo. La regla de abajo se elige sabiendo lo de la
478, y por eso **no se elige mirando dónde caería**: con el control calibrado el control
suprime más stops que el viejo (~0,50 de razón contra ~0,65), así que su CAGR y su caída se
mueven, y la mediana vieja no dice de qué lado del umbral cae la nueva.

## 1. El control, calibrado por corrida

- **La tasa que se iguala** es la de la T26 y la 478: la fracción de trades que salen por la
  familia que el filtro gatea (`atr_stop` para el oráculo del stop; `signal` para el de la
  T219), en el brazo filtrado. La **razón** es esa fracción sobre la de la misma celda sin
  filtro. El objetivo del control es la del oráculo, **medida en la misma corrida**.
- **La perilla** es la `keep_prob` por consulta del sorteo de siempre (función pura de
  semilla, ticker y fecha, tarea 164): `random_stop_filter` para el stop, `azar_misma_tasa`
  para la señal. No se cambia el sorteo: se cambia la tasa.
- **Cómo se calibra:** bisección sobre `keep_prob` en [0, 1], **10 pasos**, con la media de la
  fracción de **7 sorteos de calibración** (semillas 1001 a 1007, distintas de las de
  evaluación). La fracción crece con la `keep_prob` (más consultas dejan disparar), y en 0 no
  dispara ninguno. La `keep_prob` final es el punto medio del último intervalo.
- **El control quedó igualado** si la razón **mediana de los 21 sorteos de evaluación** está a
  ≤ **0,04** de la del oráculo. La 478 midió un desvío de ~0,15; la tolerancia es menos de un
  tercio, y unas dos desviaciones del ruido de calibración (con ~2.500 trades y ~10% de
  salidas por stop, un sorteo mueve la razón ~0,03; la media de 7, ~0,012).
- **Si no queda igualado**, el sanity **no certifica**: la corrida queda *«sanity sin
  calibrar»*, que para la validez cuenta como no pasar. No se re-calibra con otras semillas ni
  más pasos: eso sería buscar el sorteo que pase.

## 2. Los sorteos

**21** sorteos de evaluación, semillas **1 a 21**, con la `keep_prob` calibrada. Son 21 como en
la 478; la mediana es el undécimo. El sorteo de la T170 (`20260813`) **no** entra: su papel es
el del v1 (§4).

## 3. La regla

El oráculo contra la **mediana** de los 21 controles, con los **umbrales de cada runner, sin
tocar**:

| familia | runners | pata de CAGR | pata de caída |
|---|---|---|---|
| stop (`atr_stop`) | T26b, T34, T37 (T167), T47, T170, T477 — y T26 | oráculo − mediana ≥ **+1,50 pp** | oráculo − mediana ≤ **−5,00 pp** |
| señal (`signal`) | T219 | oráculo − mediana ≥ **+2,00 pp** | — (no la tiene) |

**El sanity v2 pasa** si el control quedó igualado (§1) **y** pasan todas las patas del runner.

- **Por qué la mediana:** estima el control esperado y no un sorteo. Con 21, su ruido es ~un
  cuarto del de un sorteo (≈ 1,25·σ/√21), y la 478 mostró que la pata de la caída es justo la
  que un sorteo no sostiene (5 a 11 pp entre el p10 y el p90).
- **Por qué los mismos umbrales:** cambiar el control y los umbrales a la vez serían dos cambios
  en uno, y la relectura no se podría atribuir. Los umbrales salen de las constantes de cada
  runner (`SANITY_ORACLE_VS_RANDOM_*`, `SANITY_ORACULO_VS_AZAR_CAGR`), no de literales nuevos.
- **La T26 no tenía este sanity:** el suyo era *oráculo ≥ base + 5 pp*, y el control era un
  diagnóstico post-hoc. Se la relee con los umbrales de la familia del stop (+1,50 / −5,00),
  que la T26b fijó con la lección de la T26. Queda declarado como lo único que se le agrega.
- **Descriptivo, no decide:** en cuántos de los 21 controles el oráculo queda arriba (CAGR) y
  abajo (caída); el p10 y el p90 de los Δ; y en cuántos sorteos pasaría la regla vieja de un
  sorteo con el control **calibrado**.

## 4. La relectura: qué se corre y cómo se valida el montaje

Un script (`scripts/releer_validez_t479.py`) arma el marco del sanity de **cada** runner
importando su propio `build_arms`/`arm_params`, sus constantes y los defaults de su `main`, y
corre: la celda sin filtro, el oráculo, el v1 (el control de siempre, `keep_prob` y semilla del
runner) y el v2. Muestra: el cohorte de la T170 (refresh 2026-09-09), con
`--allow-stale-artifacts`, como la 477 y la 478.

| veredicto | marco del sanity (celda donde va el oráculo) |
|---|---|
| T26 | `S_2.0`, decisión al close, fill del harness, sin gates — **la config por defecto de hoy**, no la publicada (5 slots, 41 tickers, pre-refresh, que no se puede re-medir: T48). Es el criterio de la 183 para la T21: se re-valida el instrumento |
| T26b | `touch_2.0`, fill `decision`, **sin** gates (el default del runner) |
| T34 | `touch_2.0` con gates |
| T37 / T167 | `s2.0_t2.0` con gates |
| T47 | `touch_2.0` con gates (los brazos de la T26b, la config de la T47) |
| T170 | `s2.0_t2.0`, costo del harness, orden alfabético |
| T477 | `s2.0_t2.0`, en sus tres marcos: alfabético/harness, alfabético/vivo, vivo/vivo |
| T219 | la salida por señal de `age3` (stop apagado, trailing 2,0), costo del harness |

**El montaje se valida antes de leer el v2:** el v1 de cada marco tiene que **reproducir** el
número ya publicado sobre esta muestra, al centésimo de pp:

| marco | v1 publicado (ΔCAGR / ΔmaxDD) | fuente |
|---|---|---|
| T37 = T34 = T47 = T170 = 477 alfabético/harness | +4,76 / −6,75 | `docs/control_resorteado_t164_2026-09-10.md` §2, la 478 |
| 477 alfabético/vivo | +3,12 / −8,53 | la 478 |
| 477 vivo/vivo | +2,37 / −3,61 | la 477 y la 478 |
| T26b | +1,26 / −3,85 | la 164 §4 y la 168 |
| T219 | +24,30 (sólo CAGR) | `docs/signal_exit_delay_t219_2026-09-22.md` |
| T26 | — (no hay número en esta muestra) | se corre el runner con `--diagnostics` y el marco tiene que dar su oráculo y su control |

Un marco que no reproduzca su v1 **no se relee**: se dice, y el montaje se corrige antes de
mirar su v2. Que T34, T37, T47, T170 y la 477 alfabética/harness compartan marco se espera de
leer el código, y la corrida lo confirma o lo desmiente.

## 5. Qué se hace con cada resultado

La validez de una corrida es el v2 **más las demás patas de su sanity, como se publicaron**
(contabilidad, que los brazos muerdan, la reproducción): el v2 sólo reemplaza la pata del
oráculo contra el control. Se anota en `docs/VALIDEZ_VEREDICTOS.md`:

- **INVÁLIDA → VÁLIDA:** se dice. **No se re-decide sola** (regla 2): si importa, va con un
  pre-registro nuevo.
- **VÁLIDA → INVÁLIDA:** el veredicto pierde su respaldo; la fila lo dice, y se nombra qué
  decisión viva se apoyaba en él.
- **Igual:** se dice que el v2 lo confirma.

**La pregunta de la 477 en el marco del vivo** (alcance (4) de la 479) **no se re-pregunta en
esta tarea**: si el v2 deja válido ese marco, la 477 ya midió ahí que ninguna celda pasa M1 (p
ajustado más bajo 0,115 a 0,186) y la acción no cambia (la salida viva queda); si no, el marco
del vivo no puede testear salidas con este instrumento, y eso va como tarea.

## 6. Qué no cambia

- **Los runners publicados siguen imprimiendo su v1**, para que lo publicado reproduzca. Su
  validez la da esta relectura, y la skill `backtest-replay-harness` lo dice.
- **Todo test de salida nuevo usa el v2** (`analysis/sanity_oraculo.py`). Un guard fija qué
  scripts pueden seguir usando el control de un sorteo, y uno nuevo no entra a esa lista.

## 7. Kill-criteria de la tarea

El v2 fijado por escrito antes de la primera corrida que lo use (este documento); un test que
fije la igualación de tasa —sobre el mecanismo real de `replay_cycle`, donde un stop suprimido
se vuelve a consultar— y la regla de sorteos, con un caso donde el sanity viejo y el nuevo den
distinto; la relectura publicada. Los cuatro comandos y el CI en verde.
