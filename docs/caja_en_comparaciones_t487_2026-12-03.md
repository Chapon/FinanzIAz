# Medición — CAJA-AL-CERO-EN-LAS-COMPARACIONES (tarea 487) · **DESCRIPTIVO · las dos corridas VÁLIDAS**

**Fecha:** 2026-12-03 · **Scripts:** `scripts/medir_costos_t468.py` y `scripts/run_regimen_caja_t465.py`,
con `--interes-caja` · **Comandos:**
`python scripts/medir_costos_t468.py --cache-dir .cache/t468 [--interes-caja]` y
`python scripts/run_regimen_caja_t465.py --cache-dir .cache/t465 [--interes-caja]`

Cohorte y config de la 468 y la 465 (126 tickers, huella verificada, ventana `2016-09-12..2026-09-09`,
10 slots, salida viva, tajada por día, orden alfabético de los candidatos). Sin red, sin tocar
`finanzias.db` ni ninguna perilla viva. Origen: la 470.

**No re-decide nada (regla 2).** El veredicto de la 465 es el de su pre-registro, con la caja al 0%.
Esto lo vuelve a leer con la caja cobrando.

---

## El defecto

Hasta la 470, ni `simulate_portfolio` ni `mezcla_constante` le pagaban interés a la caja. Las
comparaciones de la 468 y la 465 tienen lados con caja distinta. Al costo del vivo, el pasivo de la
456 tiene el 45% en caja (`w` = 0,55), la caja constante de la 468 el 30% (`w` = 0,70), y la
estrategia, lo que dejan sus slots vacíos. Con la caja al 0%, el lado que tiene más caja pierde lo
que esa caja habría cobrado.

Las dos lecturas son legítimas, y por eso van las dos:

- **Al 0%** es la cuenta paper tal como es: su caja no cobra (la 470 lo muestra en Home sin
  acreditarlo).
- **A `^IRX`** (letras a 13 semanas, base 360, piso en 0) es la cota de arriba de una cuenta real,
  porque un broker paga algo menos que la letra.

Lo que valga para una cuenta real está entre las dos. La tasa media fue **2,58%** en la muestra
completa, **1,20%** en 2017-09 → 2021-07 y **3,63%** en 2021-08 → 2026-07. Por eso la segunda mitad es la
que más se mueve.

## Sanity (los dos runners en OK)

| | sin la opción | con la opción |
|---|---|---|
| 468 | reproduce sus tres tablas exactas; T170 8,78% / 0,55 / 2.531 y 464 6,41% | los mismos dos sanity, medidos sobre los brazos **sin** tasa: OK |
| 465 | reproduce todo exacto: `w` A 0,67 · B 0,96, los dos tramos, los IC, *DEPENDE DEL TRAMO*, el marco con overlay | los cinco en OK; el 2 (las anclas de la 468) sobre los brazos del vivo sin tasa; `w` A 0,67 · B 0,93 |

Los brazos que cobran van al cache con otro tag (`|interes`), así que la corrida con la opción no
puede leer los de la caja al 0%. **La contabilidad cierra** en los 22 resultados de los dos caches
(10 con tasa): la curva termina en `final_equity` (`_accounting_ok`, desvío ≤ 1e-6).

## 1. Cuánto cobra la caja de cada brazo (costo del vivo, US$50.000 iniciales, 9 años)

| brazo | interés | CAGR al 0% | CAGR con `^IRX` |
|---|--:|--:|--:|
| sin régimen | US$3.029 | 13,72% | 14,06% |
| régimen ×0,25 | US$3.749 | 11,35% | 11,81% |
| sin régimen + overlay | US$3.875 | 12,42% | 12,88% |
| régimen + overlay | US$4.841 | 10,84% | 11,46% |

El escalado deja más caja, así que cobra más: su precio en la muestra completa pasa de −2,37 a
**−2,25 pp** de CAGR, por una caída que también baja (21,4% → 20,7%).

## 2. La 468 §3 — el régimen contra la caja constante a la misma caída

| costo | caja al 0%: régimen − caja | con `^IRX`: régimen − caja |
|---|---|---|
| cero | +4,01 pp | +3,14 pp |
| **vivo** | **+1,60 pp** (Sharpe 0,77 contra 0,80) | **+1,19 pp** (Sharpe **0,79 contra 0,88**) |
| harness | −1,52 pp | −1,46 pp |

**Al costo del vivo el signo no cambia**: el escalado sigue rindiendo más que la caja, 1,19 pp en vez de
1,60. Lo que cambia es el Sharpe. La caja que cobra compra la misma caída con **0,09 más de
Sharpe** (antes, 0,03). Con caja `w` = 0,68, 10,62% / 0,88 / 20,5%; régimen, 11,81% / 0,79 / 20,7%.
Muestra completa y con la `w` elegida mirándola: descriptivo.

## 3. La 468 §4 — el gate de la 456 (SPY + caja contra la estrategia de la cuenta)

| costo | caja al 0%: ΔCAGR OOS (pasivo − vivo) | con `^IRX` |
|---|---|---|
| cero | −2,87 pp, IC [−12,12, +6,40] | −1,94 pp, IC [−11,29, +7,24] |
| **vivo** | **+1,66 pp**, IC [−6,77, +10,25], p = 0,31 | **+2,81 pp**, IC [−5,55, +11,49], p = 0,23 |
| harness | +6,49 pp, IC [−1,69, +14,89], p = 0,055 | +7,67 pp, IC [−0,53, +16,10], p = 0,032 |

**El veredicto no cambia con ningún costo**: NO DECIDIBLE, porque el IC cruza el cero en los tres. La
`w` del pasivo es la misma (0,55 al costo del vivo). Con la caja cobrando, el pasivo, que tiene más
caja, gana 1,15 pp más, y se acerca a decidirse sin llegar. Al costo del harness el borde
queda a medio punto, pero ese no es el marco con que se decide.

## 4. La 465 — el escalado contra la caja, fuera de muestra, en los dos sentidos

| tramo (test) | | caja al 0% (el pre-registro) | con `^IRX` |
|---|---|---|---|
| **A** (2021-08 → 2026-07) | `w` | 0,67 | 0,67 |
| | escalado | 5,52% / 0,46 / 21,4% | 6,16% / 0,50 / 20,7% |
| | caja | 6,30% / 0,62 / 15,2% | 7,90% / 0,76 / 14,8% |
| | ΔSharpe | −0,163, IC [−0,387, +0,030] | **−0,258, IC [−0,484, −0,069]** |
| | ΔCAGR | −0,78 pp, IC [−4,96, +3,26] | −1,74 pp, IC [−5,83, +2,23] |
| | S · D | no · no | no · no |
| **B** (2017-09 → 2021-07) | `w` | 0,96 | 0,93 |
| | escalado | 21,76% / 1,20 / 20,4% | 21,96% / 1,21 / 20,4% |
| | caja | 21,45% / 1,08 / 28,4% | 21,02% / 1,09 / 27,6% |
| | ΔSharpe | +0,124, IC [−0,212, +0,398] | +0,121, IC [−0,216, +0,395] |
| | ΔCAGR | +0,31 pp, IC [−5,35, +6,73] | +0,94 pp, IC [−4,35, +6,84] |
| | S · D | sí · sí | sí · sí |

La lectura del gate sigue siendo **DEPENDE DEL TRAMO**, y el gate (S y D sobre el punto estimado) da
lo mismo en los dos tramos. **Lo que cambia es el ruido del tramo A:** con la caja cobrando, el IC del
ΔSharpe queda entero debajo del cero. En 2021-08 → 2026-07, con tasas de 3,63% de media, la caja
compra la misma caída con más Sharpe **y eso ya se distingue del ruido**. El documento de la 465
decía *«en los dos tramos el IC del ΔSharpe cruza el cero»* y *«ninguna se distingue del ruido»*: es
cierto con la caja al 0% y deja de serlo en el tramo A con la caja cobrando. El tramo B, con tasas de 1,20%, casi no se
mueve.

Con el overlay de σ prendido (el marco de la cuenta, descriptivo), la lectura sigue en *DEPENDE DEL
TRAMO*. En A, ΔSharpe −0,001 → −0,089 (IC [−0,364, +0,160]); en B pasa igual que antes.

**Un IC de dos tramos, cuatro estadísticos y dos marcos no es evidencia fuerte:** de las ocho lecturas
de bootstrap de la 465, una excluye el cero, y lo hace por 0,07. Va como descriptivo, no como un
veredicto nuevo.

## 5. Lo que cambia y lo que no

- **Ningún signo se da vuelta** en el marco con que se decide (costo del vivo): el escalado sigue
  rindiendo más que la caja constante en la muestra completa, el pasivo sigue sin decidirse, y la 465
  sigue en *depende del tramo*.
- **Cambia el Sharpe de la comparación régimen-caja**: con la caja cobrando, la caja compra la misma
  caída con 0,09 más de Sharpe en la muestra completa, y en 2021-08 → 2026-07 lo hace fuera del
  ruido. Eso va a la acción manual del factor de régimen, que es lo que espera la decisión de Chapa.
- **Todo lo publicado sigue reproduciendo.** La opción está apagada por defecto, y los tags del cache
  sin la opción son los de antes (fijados literales en `tests/test_caja_en_comparaciones_t487.py`).
- **Lo que no se midió acá:** el marco con el orden del vivo (la 473, `scripts/releer_orden_t473.py`,
  que da vuelta qué tramo gana) y la 457 (`scripts/run_vol_overlay_t457.py`) también comparan contra
  una caja al 0%. Queda como la **488**.

## Límites

- **`^IRX` es la cota de arriba.** Un broker paga menos que la letra. La lectura real está entre las dos
  columnas, más cerca de la segunda cuanto más grande la cuenta.
- La tasa se aplica igual a los dos lados y a la caja de cada día; no modela un mínimo de saldo ni
  un tramo sin interés.
- Con el orden alfabético de los candidatos, como la 465 y la 468 publicadas. Con el del vivo, la 473
  midió que el tramo que gana se invierte, y eso no está re-leído con la caja cobrando (la 488).
