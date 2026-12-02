# La validez de los veredictos de salida, releída con el sanity v2 (Tarea 479) · **ninguna cambia**

**Fecha:** 2026-12-01 · **Pre-registro:** `docs/sanity_oraculo_v2_prereg_t479_2026-12-01.md`
(`3042445`), congelado antes de la primera corrida. · **Instrumento:** `analysis/sanity_oraculo.py`
· **Script:** `scripts/releer_validez_t479.py --allow-stale-artifacts` (la población de la T170:
126 tickers, 141.417 entradas, `2016-09-12..2026-09-09`, 10 slots). Sin red, sin tocar
`finanzias.db`. Descriptivo sobre el instrumento: no decide nada de trading, no cambia ningún
umbral ni runner.

---

## 1. El montaje reproduce lo publicado

Antes de leer el v2, el v1 de cada marco (el control de siempre, con la tasa y la semilla del
runner) tenía que dar el número ya publicado sobre esta muestra (§4 del pre-registro). Lo dio en
los diez, al centésimo de pp:

| marco | v1 medido (ΔCAGR / ΔmaxDD) | publicado |
|---|--:|--:|
| T34, T37 (T167), T47, T170, 477 alfabético/harness | +4,76 / −6,75 | +4,76 / −6,75 |
| 477 alfabético/vivo | +3,12 / −8,53 | +3,12 / −8,53 |
| 477 vivo/vivo | +2,37 / −3,61 | +2,37 / −3,61 |
| T26b | +1,26 / −3,85 | +1,26 / −3,85 |
| T219 | +24,30 (sólo CAGR) | +24,30 |
| T26 | −0,20 / −3,19 | — (no había; el runner con `--diagnostics` da el mismo oráculo, 9,27% / 32,6%, y el mismo control, 9,47% / 35,8%) |

**Los cinco veredictos de la primera fila comparten marco**, como se esperaba de leer el código
(`s2.0_t2.0` y `touch_2.0` son la misma celda con el trailing siguiendo al stop): dan los mismos
números en el v1 y en el v2, dígito por dígito.

De paso, el montaje cazó un número mal copiado: la tabla de la 168 daba el control de la T26b como
*«6.18% / 33.9%»*, que es el de la T37/T47; el de la T26b es **5,63% / 37,15%**. Corregido como la
**tarea 480**.

## 2. El control quedó igualado en los diez

La `keep_prob` calibrada por consulta queda entre **0,23 y 0,33** —no 0,463— y la razón de
salidas filtradas del control (mediana de 21) queda a ≤ 0,017 de la del oráculo en todos, contra
la tolerancia de 0,04:

| marco | razón del oráculo | razón del control (mediana) | `keep_prob` | razón del control v1 |
|---|--:|--:|--:|--:|
| T26 | 0,469 | 0,456 | 0,2554 | 0,668 |
| T26b | 0,511 | 0,501 | 0,2866 | 0,661 |
| T34 = T37 = T47 = T170 = 477 alf./harness | 0,513 | 0,502 | 0,3022 | 0,670 |
| 477 alfabético/vivo | 0,529 | 0,512 | 0,3306 | 0,644 |
| 477 vivo/vivo | 0,495 | 0,496 | 0,3101 | 0,626 |
| T219 (salidas por señal) | 0,709 | 0,703 | 0,2261 | 0,938 |

La última columna es el defecto que la 478 midió, ahora en los diez marcos: el control viejo
dejaba pasar entre 0,63 y 0,67 de las salidas por stop de la base cuando el oráculo deja ~0,50.
En la T219 era peor: su control se «igualaba» usando la razón del oráculo (0,709) como tasa **por
consulta**, y dejaba 0,938.

## 3. La regla, marco por marco

El oráculo contra la **mediana** de 21 sorteos del control igualado, con los umbrales del runner
(+1,50 pp de CAGR y −5,00 pp de caída en el stop; +2,00 pp de CAGR en la señal):

| marco | ΔCAGR | ΔmaxDD | v2 | v1 publicado | validez publicada → con el v2 |
|---|--:|--:|---|---|---|
| T26 | +0,09 | −1,21 | **FALLA** (las dos patas) | — (su sanity era contra la base, y fallaba) | INVÁLIDA → **INVÁLIDA** |
| T26b | −0,00 | −2,37 | **FALLA** (las dos patas) | FALLA | INVÁLIDA → **INVÁLIDA** |
| T34, T37 (T167), T47, T170 | +4,62 | −7,13 | **PASA** | PASA | VÁLIDA → **VÁLIDA** |
| 477 alfabético/harness | +4,62 | −7,13 | **PASA** | PASA | VÁLIDA → **VÁLIDA** |
| 477 alfabético/vivo | +2,80 | −5,33 | **PASA** (justo) | PASA | VÁLIDA → **VÁLIDA** |
| 477 vivo/vivo | +2,10 | −3,29 | **FALLA** (la caída) | FALLA | INVÁLIDA → **INVÁLIDA** |
| T219 | +21,60 | (+0,13, sin pata) | **PASA** | PASA | VÁLIDA → **VÁLIDA** |

**Ningún veredicto cambia de validez.** El v2 confirma los cinco VÁLIDOS del marco con gates, la
T219 y los dos marcos alfabéticos de la 477, y confirma las tres INVÁLIDAS.

**Descriptivo (§3 del pre-registro; no decide).** Contra cada uno de los 21 sorteos del control
igualado:

| marco | mediana del control (CAGR / caída) | el oráculo gana en CAGR / en caída | ΔCAGR [p10, p90] | ΔmaxDD [p10, p90] | el v1 pasaría en |
|---|--:|--:|--:|--:|--:|
| T26 | 9,18% / 33,81% | 11 / 16 de 21 | [−0,45, +1,40] | [−4,42, +2,13] | 0 de 21 |
| T26b | 6,89% / 35,67% | 10 / 18 de 21 | [−0,93, +1,31] | [−4,70, +0,92] | 1 de 21 |
| marco con gates (T34 … 477 alf./harness) | 6,32% / 34,26% | **21 / 21** de 21 | [+2,94, +5,35] | [−11,87, −3,33] | 15 de 21 |
| 477 alfabético/vivo | 11,78% / 33,08% | **21 / 20** de 21 | [+1,47, +3,82] | [−10,20, −0,87] | 10 de 21 |
| 477 vivo/vivo | 9,40% / 35,75% | **20 / 19** de 21 | [+0,61, +3,56] | [−5,72, −0,98] | 5 de 21 |
| T219 | 13,58% / 31,95% | **21** / 10 de 21 | [+19,36, +24,03] | [−3,17, +2,72] | 21 de 21 |

Dos cosas se leen ahí. En la T26 y la T26b el oráculo queda **en el medio** de la distribución del
azar en CAGR (le gana a 10 u 11 de 21): ahí no hay calidad que ver. Y en el marco del vivo le gana a
casi todos los sorteos en las dos métricas (20 y 19 de 21): **ve calidad por rango**, y lo que no
alcanza es la **magnitud** de la caída. Eso entra a la 481 como dato, no como regla: cambiar el
criterio después de ver esto sería elegirlo por el resultado. La corrida es determinista: la segunda
pasada (`--marcos` con los seis marcos distintos, para escribir el JSON que la primera no pudo)
repitió los números al centésimo.

## 4. Qué se aprende

- **La 477 no quedó inválida por un sorteo del lado malo.** La 478 lo leyó así porque, contra el
  control **viejo**, la mediana de 21 sorteos daba −5,06 y la 477 había sacado −3,61. Pero esa
  mediana era la de un control que suprimía menos stops que el oráculo. Con el control igualado la
  mediana es **−3,29**: el marco del vivo falla sea cual sea el sorteo. Y la T170 tampoco pasó por
  suerte: su mediana es −7,13. La 478 acertó
  en que el sanity viejo no servía; se equivocó en cuál de los dos veredictos era el de la suerte.
  Corregido en su doc y en la skill.
- **Sin los gates de re-entrada, este oráculo no se separa del azar.** En la T26 y la T26b (sin
  gates) el oráculo empata con el control igualado en CAGR (+0,09 y −0,00) y baja poco la caída;
  con los gates de la cuenta (T34 y siguientes), le gana por +4,62 pp y −7,13 pp. Una lectura
  posible, **no medida**: sin el Gate 5 la cartera puede volver a comprar el nombre que el stop
  acaba de vender, así que un stop malo cuesta poco y elegir cuáles disparar vale poco. No cambia
  nada vivo —la cuenta corre con gates, y los dos runners ya eran inválidos—, así que queda dicho y
  no va como tarea.
- **En el marco del vivo el instrumento ve calidad en el CAGR (+2,10 pp, arriba del umbral) pero
  no en la caída.** Con este oráculo y estos umbrales, ningún test de salida en el orden y el costo
  de la cuenta se puede validar. Eso es la **tarea 481** (§5 del pre-registro: no se re-pregunta la
  477 acá).
- **Calibrar le cambia poco al número en los marcos que pasan y mucho a su estabilidad.** En el
  marco con gates el v1 daba +4,76 / −6,75 y el v2 +4,62 / −7,13; lo que cambia es que el v1 era
  un sorteo, que con el control igualado pasaría en 15 de 21.

## 5. Qué no cambió

Ningún setting, ningún umbral, ningún runner publicado (siguen imprimiendo su v1 para reproducir).
La política viva no se apoya en ninguna validez que se haya movido. El v2 queda como el sanity de
todo test de salida nuevo, con un guard (`tests/test_sanity_oraculo_v2_t479.py`) que no deja que un
script nuevo arme el control sin él.
