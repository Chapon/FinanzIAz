# La caída de los criterios de los tests de salida es un episodio, y con D3 da vuelta en seis de nueve marcos (Tarea 485) · **D3 entra como co-criterio en los pre-registros nuevos**

_2026-12-02. Descriptivo, con la regla escrita antes de calcular (pre-registro
`docs/caida_un_episodio_prereg_t485_2026-12-02.md`, `519b57d`). No re-decide ningún veredicto
(regla 2) ni toca settings, umbrales o runners._

## 1. Qué se midió, y las anclas

`scripts/medir_caida_veredictos_t485.py`, sobre los diez marcos de
`scripts/releer_validez_t479.py::marcos` (126 tickers, 10 slots, ventana 2016-09-12..2026-09-09,
141.417 entradas). En cada marco, la rejilla de decisión del runner —120 brazos en total—, y de
cada brazo: **D1**, la caída máxima, con su valle; **D2**, el segundo episodio; y **D3**, la media
de los tres episodios más hondos (`analysis/caidas.py`). Después, el criterio de caída de cada
veredicto evaluado con D1 y con D3 a la misma tolerancia.

**Las anclas reproducen.** El v1 de la 479 da lo publicado en los nueve marcos que tienen número;
la T26 no lo tiene, así que se informa sin ancla y no cuenta para la regla. La celda viva da las
anclas de la 477 y de la T170 en los cuatro marcos que las declaran: 8,78% (la T170 y el
alfabético con el costo del harness), 13,72% (alfabético con el costo del vivo) y 9,75% con 2.325
entradas tomadas (el marco del vivo). D1 es la `max_dd` del simulador en los 120 brazos.

## 2. Lo medido

Las columnas de *pasan* y *dan vuelta* cuentan los brazos que no son la base.

| marco | criterio · tolerancia | brazos | valle de D1 en 2020 | base: D1 / D3 | pasan con D1 · con D3 | dan vuelta: fallan con D1 y pasan con D3 · al revés |
|---|---|--:|--:|--:|--:|--:|
| T26 (sin ancla) | C2 · +2,00 pp | 7 | 7 | 38,29% / 27,37% | 5 · 6 | 1 · 0 |
| T26b | C2 · +2,00 pp | 10 | 9 | 43,52% / 28,95% | 9 · 9 | 0 · 0 |
| T34 | C2 · +1,00 pp | 14 | 14 | 44,22% / 27,39% | 13 · 13 | 0 · 0 |
| T37 | C2 · +1,00 pp | 15 | 15 | 44,22% / 27,39% | 13 · 12 | 0 · 1 |
| T47 | C2 · +2,00 pp | 10 | 10 | 44,22% / 27,39% | 9 · 9 | 0 · 0 |
| T170 | D5 · +1,00 pp | 15 | 15 | 28,40% / 23,89% | 0 · 3 | 3 · 0 |
| T477 alfabético / costo del harness | D5 · +1,00 pp | 15 | 15 | 28,40% / 23,89% | 0 · 3 | 3 · 0 |
| T477 alfabético / costo del vivo | D5 · +1,00 pp | 15 | 15 | 29,51% / 22,79% | 1 · 5 | 4 · 0 |
| T477 del vivo / costo del vivo | D5 · +1,00 pp | 15 | 15 | 38,30% / 27,49% | 13 · 14 | 1 · 0 |
| T219 | la caída no sube · 0,00 pp | 4 | 4 | 28,40% / 23,89% | 1 · 0 | 0 · 1 |

El marco de la T170 y el alfabético con el costo del harness de la 477 son la misma config, y dan
lo mismo brazo por brazo.

**Los tres episodios de D3 son los tres estreses de la ventana.** En la base de cada marco: el
crash de 2020 (valle el 2020-03-23), la caída de 2022 (desde fines de 2021 hasta octubre de 2022;
en los marcos de la T34, la T37 y la T47 no se recupera hasta 2023-10) y 2018Q4 (valle el
2018-12-24). En el marco del vivo, el segundo es 2018 y el tercero 2022.

## 3. La lectura

**(1) La caída de los criterios es un episodio.** En 119 de los 120 brazos el valle de la caída
máxima es el 2020-03-23. La excepción es `touch_1.0` de la T26b, el stop más ajustado, cuyo valle
es el 2025-04-21, en la caída por los aranceles de abril de 2025.

**(2) Con D3, el criterio da vuelta en seis de los nueve marcos anclados.** Son 13 vueltas, 10
distintas, porque la T170 y el alfabético con el costo del harness son el mismo marco. Hay de los
dos lados:

- **11 fallan con D1 y pasan con D3.** En los marcos de la T170 y la 477 son celdas que se alejan
  de la viva (`soff_t2.0`, sin stop duro y con trailing a 2,0) prendiendo el stop o apagando el
  trailing: `s3.0_t2.0`, `s4.0_t2.0`, `s6.0_t3.0`, `s6.0_toff` y `soff_toff`. Caen entre 3,2 y 6,7 pp más que la viva en 2020, y en la media de los tres
  episodios quedan a menos de 0,75 pp. En el marco del vivo, `s2.0_t2.0` —la retadora de la T170—
  cae 1,15 pp más en 2020 y 2,85 pp **menos** en la media de los tres.
- **2 pasan con D1 y fallan con D3:** `s2.0_t3.0` de la T37 (+0,25 pp en D1 contra +1,64 pp en D3,
  con tolerancia de 1,00) y `age5` de la T219 (−0,27 pp en D1 contra +0,96 en D3, con tolerancia
  0). El criterio vigente las deja pasar, y son peores en los otros dos estreses.

**(3) No se re-decide nada** (regla 2). Una vuelta dice que el criterio de caída de ese veredicto
dependía de un episodio, no que el veredicto esté mal: cada uno se decidió con varios criterios, y
la pregunta de la 485 es sobre el instrumento.

## 4. La regla (§5 del pre-registro): **D3 como co-criterio**

Hay vueltas en marcos anclados, así que, como quedó escrito antes de calcular, **un pre-registro
nuevo con criterio de caída suma D3 como co-criterio, con la misma tolerancia: el criterio de caída
pasa sólo si pasan los dos.** Se calcula con `analysis/caidas.py::caida_de_los_peores` (los
episodios, con `episodios`). Queda en la skill `backtest-replay-harness` (punto 11 del patrón para
una variante nueva).

Como co-criterio, D3 sólo endurece: un brazo que pasaba con D1 puede fallar con D3, y uno que
fallaba con D1 sigue fallando. Las 11 vueltas del primer tipo no se rescatan; las 2 del segundo
habrían fallado.

## 5. Lo que deja

- `analysis/caidas.py`: los episodios de caída y D3, en `analysis/` y no en el script, porque los
  van a usar los pre-registros nuevos.
- `scripts/medir_caida_veredictos_t485.py` y `tests/test_medir_caida_veredictos_t485.py`.
- Sin hallazgos nuevos.
