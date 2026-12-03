# Medición — CAJA-AL-CERO-EN-EL-ORDEN-DEL-VIVO (tarea 488) · **DESCRIPTIVO · las dos corridas VÁLIDAS**

**Fecha:** 2026-12-03 · **Scripts:** `scripts/releer_orden_t473.py` y `scripts/run_vol_overlay_t457.py`,
con `--interes-caja` · **Comandos:**
`python scripts/releer_orden_t473.py --cache-dir .cache/t473 [--interes-caja]` y
`python scripts/run_vol_overlay_t457.py --cache-dir .cache/t457 [--interes-caja]`

Es la continuación de la 487 (`docs/caja_en_comparaciones_t487_2026-12-03.md`). La 487 dejó leídas
con la caja cobrando la 468 y la 465, que ordenan los candidatos alfabéticamente. Faltaba el marco con
el orden del vivo (la 473), que es el otro que cita la acción manual del factor de régimen, y la
457, el overlay contra su caja. Cohorte y config de la 473 y la 457 (126 tickers, costo del vivo, tajada
por día). Sin red, sin tocar `finanzias.db` ni ninguna perilla viva.

**No re-decide nada (regla 2).** Los veredictos son los de cada pre-registro, con la caja al 0%.

Las dos lecturas valen por lo mismo que en la 487. **Al 0%** es la cuenta paper tal como es. **A
`^IRX`** (letras a 13 semanas, base 360, piso en 0) es la cota de arriba de una cuenta real, porque un
broker paga algo menos que la letra.

---

## Sanity (las dos corridas en OK)

| | sin la opción | con la opción |
|---|---|---|
| 473 | reproduce los cuatro veredictos publicados y las dos bases (13,72% / 0,79 alfabético; 9,75% / 0,63 orden del vivo) | la lectura al 0% corre igual y lleva los sanity (todos en OK); con el orden alfabético y la caja cobrando, da exactos los números de la 487 (456 +2,81 pp; 465 A [−0,484, −0,069]) |
| 457 | reproduce el veredicto publicado (ΔSharpe −0,063, IC [−0,220, +0,051], *NO SE DISTINGUE*) | los cinco en OK; el 1 (la T170) va sobre el brazo del harness, que no cobra |

La 473 no tenía cache, así que el cruce con la 487 sale de simulaciones corridas otra vez, con otro
runner, y no de un pickle compartido.

## 1. La 473 con el orden del vivo

| veredicto | caja al 0% (lo publicado) | con `^IRX` |
|---|---|---|
| **456** — la estrategia contra SPY + caja | NO DECIDIBLE: el pasivo +0,84 pp, IC [−10,93, +12,63], 3/5 | NO DECIDIBLE: **+0,42 pp**, IC [−11,39, +12,25], 3/5 |
| **457** — el overlay de σ | NO SE DISTINGUE: ΔSharpe +0,046, IC [−0,074, +0,155] | NO SE DISTINGUE: **+0,057**, IC [−0,064, +0,166] |
| **465** — el régimen contra su caja, tramo A (2021-08 → 2026-07) | gana el escalado: ΔSharpe +0,073, IC [−0,187, +0,321] (`w` 0,87) | gana el escalado: **+0,049**, IC [−0,216, +0,301] (`w` 0,86) |
| **465**, tramo B (2017-09 → 2021-07) | gana la caja: ΔSharpe −0,146, IC [−0,471, +0,096] (`w` 0,62) | gana la caja: **−0,184**, IC [−0,513, +0,060] (`w` 0,61) |
| **458** — el Gate 6 | RESTA, PERO NO ALCANZA: +2,83 pp, 4/5, IC [−1,01, +6,90] | igual: +2,84 pp, 4/5, IC [−1,00, +6,93] |

**Ningún veredicto cambia y ningún IC sale del ruido.** La caja que cobra se lleva un poco de
cada comparación en la que está: el escalado le gana menos a la caja en A y pierde más en B. El pasivo
de la 456 gana menos, porque con el orden del vivo su `w` es 0,95: casi no tiene caja, y la estrategia
cobra más que él. El Gate 6 no se mueve, porque sus dos lados tienen casi la misma caja.

## 2. La 457 (orden alfabético)

| | caja al 0% (el pre-registro) | con `^IRX` |
|---|---|---|
| ΔSharpe OOS (con − sin overlay) | −0,063, IC [−0,220, +0,051] | −0,050, IC [−0,207, +0,063] |
| Sharpe: con overlay / sin / caja equivalente (`w` 0,936) | 0,561 / 0,624 / 0,623 | 0,601 / 0,651 / 0,665 |
| ΔCAGR OOS | −1,80 pp, IC [−4,86, +0,38] | −1,63 pp, IC [−4,69, +0,53] |
| el marco de la cuenta (con régimen ×0,25): ΔSharpe OOS | +0,100, IC [−0,111, +0,268] | +0,122, IC [−0,088, +0,290] |
| overlay − caja constante a la misma caída (muestra completa) | +1,72 pp | +1,27 pp |
| ídem, con régimen | +0,68 pp | +1,00 pp |

**El veredicto sigue en *NO SE DISTINGUE*.** El ΔSharpe queda en −0,050, justo en el umbral de *«resta»*
(≤ −0,05), pero *«resta»* pide además que el techo del IC quede debajo de cero, y queda en +0,063. El
overlay deja más caja (exposición 83,2% contra 88,8%), así que es el lado que más cobra. Con la caja
cobrando, el overlay mejora contra su versión sin overlay, en los dos marcos, sin salir del ruido.

## 3. Lo que cambia para las dos decisiones pendientes

- **El factor de régimen.** Con la caja cobrando, el escalado contra la caja constante queda así:
  - **Orden alfabético (la 487):** en el tramo A gana la caja, y su ventaja de Sharpe sale del ruido.
  - **Orden del vivo:** el tramo que gana cada uno se invierte, y ninguno sale del ruido.

  En los dos marcos la caja que cobra gana terreno, pero no hay una lectura que se sostenga en los dos.
  Sigue siendo una preferencia, no un criterio, y ahora con un punto más para la caja.
- **El overlay.** Nada cambia de lectura: no se distingue en ningún marco. La caja cobrando lo
  favorece un poco, porque deja más caja.

## Límites

- **`^IRX` es la cota de arriba**: un broker paga menos que la letra. La lectura real está entre las dos
  columnas.
- Como en la 487, la tasa se aplica igual a los dos lados y a la caja de cada día, sin un mínimo de
  saldo ni un tramo sin interés.
- La 458 (el Gate 6) se relee acá porque la 473 la trae, y no compara contra una caja; casi no se
  mueve.
