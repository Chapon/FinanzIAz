# Medición — CAJA-SIN-INTERES (tarea 470) · **display-only · gate técnico en verde**

## En una línea

La caja de la cuenta 2 habría cobrado **US$81,80** en letras a 13 semanas desde el alta (166 días,
caja media US$4.429, tasa media 3,88%): el 0,16% del capital. Es poco porque la caja fue el 9,0% de
la equity de media, pero en noviembre fue el 28,5%. Home lo muestra al lado del rendimiento **sin
acreditarlo**, y el harness tiene una opción para acreditarlo en los dos lados de una comparación.
En la 456, prenderla agranda la ventaja del pasivo de +6,40 a +7,22 pp fuera de muestra: toda
comparación de la serie con la caja al 0% penaliza al lado que tiene más caja (tarea 487).

## 1. La cuenta 2 (copia de la DB del 2026-12-03)

`interes_de_la_caja(equity_diaria_marcada(2), tasa_del_cache())`: el último snapshot de cada día
(hora de Nueva York), y la caja de cada día rinde hasta el día siguiente con snapshot.

| mes | interés |
|---|---|
| 2026-06 (desde el 20) | US$3,80 |
| 2026-07 | US$4,56 |
| 2026-08 | US$6,88 |
| 2026-09 | US$16,14 |
| 2026-10 | US$6,33 |
| 2026-11 | US$39,31 |
| 2026-12 (al 02) | US$4,79 |
| **total** | **US$81,80** |

Del 2026-06-20 al 2026-12-03, 166 días calendario; caja media US$4.429,46, tasa media 3,884%. La
cuenta nunca tuvo caja negativa ni días con posiciones a costo. Hoy la caja es US$7.303 (14,5% de
la equity, después de las compras del 2026-12-03); a 4,21% serían ~US$307 por año, el 0,61% del
capital. En el pico de noviembre (47%, ~US$23.700) eran ~US$1.000 por año, el 2%.

## 2. El gate técnico: noviembre, a mano

Por otro camino que el módulo: la caja sale de SQL sobre la copia (el último snapshot limpio de cada
día en hora de Nueva York, igual que `equity_diaria_marcada`, y se verifica que dé las mismas 92
fechas y los mismos montos), se lleva a días calendario con `reindex(..., method="ffill")`, `^IRX`
igual, los dos con piso en 0, y `caja × tasa / 100 / 360`:

- **Noviembre: US$39,307531 a mano y US$39,307531 del módulo** (diferencia 0).
- El total también: US$81,803436 los dos.
- Tres días literales: el 6, 7 y 8 de noviembre (viernes, sábado y domingo), US$1.109,11 × 4,000% /
  360 = US$0,1232 cada uno: la caja del viernes cobra tres días a la tasa del viernes.

## 3. Home

La frase va en el subtítulo de la cuenta paper, al lado de la del costo de operar (tarea 386), en
las tres vistas: *«En letras a 13 semanas (^IRX), la caja habría cobrado $81.80 desde el 20/06 (caja
media $4,429, tasa media 3.88%): no se acredita a la cuenta, y un broker paga algo menos que la
letra.»* El título y la curva siguen siendo los de los snapshots. Home no sale a la red: lee el
frame `max` de `^IRX` del cache Parquet, que baja el job diario del frame largo de SPY
(`BenchmarkLargoWorker`, ahora también para `^IRX`, si su último día tiene más de uno). Sin el
frame lo dice, y con uno de más de 7 días de atraso también (*«del cache termina el dd/mm»*).

## 4. El harness: la opción, y la 456 con interés (descriptivo)

`simulate_portfolio(tasa_caja=...)`: el saldo al cierre de cada día rinde los días calendario hasta
el próximo movimiento —una venta acredita su producido el día de la venta, como en la curva—, y lo
cobrado **se acredita**: compone y agranda las compras siguientes. La curva y `final_equity` llevan
el interés hasta el último día de la curva, así que la contabilidad de los runners sigue cerrando.
`mezcla_constante(tasa_caja=...)` y `w_por_regla(tasa_caja=...)` hacen lo mismo con la caja del
pasivo. Sin la opción, idéntico a antes; con ella, el banner declara el desvío `interes_caja`.

El runner de la 456 la trae como `--interes-caja`, la misma tasa para los dos lados. Corrido sobre
su cache (costo del harness, sizing secuencial: el marco publicado), **sin decidir nada**:

| | sin la opción (publicado) | con la opción |
|---|---|---|
| vivo | 7,32% · 0,52 · 22,9% | 7,74% · 0,54 · 22,9% |
| vivo_sin_regimen | 8,78% · 0,55 · 28,4% | 9,10% · 0,57 · 28,4% |
| SPY_caja (w=0,65) | 9,99% · 0,85 · 22,5% | 11,00% · 0,93 · 22,5% |
| ΔCAGR OOS (pasivo − vivo) | +6,40 pp | +7,22 pp |
| IC95% pareado | [−1,61, +14,76], p=0,056 | [−0,84, +15,68], p=0,035 |
| veredicto | NO DECIDIBLE | NO DECIDIBLE |

CAGR · Sharpe · caída máxima, muestra completa (2017-09-08 → 2026-09-09). La caja cobró US$2.890 en
el vivo y US$2.299 en el sin régimen, sobre US$50.000. Los cinco sanity en OK con la opción: el 1
(reproducir la T170) se mide sobre la corrida **sin** tasa, porque la T170 no la cobra y el sanity
es de la maquinaria. La `w` no cambia (0,65). El descriptivo *vivo vs UNIV_caja* pasa a *EL PASIVO
GANA* (IC [+0,60, +15,56]), pero UNIV tiene sesgo de supervivencia y no decide.

El pasivo tiene el 35% en caja y el vivo ~15% (exposición media 84,8%), así que cobrar la caja lo
favorece. Esto es al costo del harness; el marco que importa para decidir es el del costo del vivo
(la 468), y ahí falta medirlo: tarea 487.

## 5. Convenciones y límites

- **La tasa es el cierre de `^IRX`**, % anual, base actual/360 (la de las letras y la de la caja en
  dólares de un broker). Un día sin dato toma el anterior. **Piso en 0**: `^IRX` estuvo en 0 o debajo
  siete días de 2020; el QA de `clean_ohlcv` los vacía y se arrastra el anterior (0,003%), lo que no
  llega a un centavo cada US$10.000.
- **Es el techo.** Un broker paga la tasa corta menos un margen, y a veces sólo por encima de un
  mínimo de caja. Lo de la cuenta es lo que rendiría la caja en letras, no lo que habría depositado
  un broker.
- **Sin capitalizar en la cuenta** (no se acredita, así que la caja de cada día es la que quedó): en
  cinco meses, la diferencia con capitalizar es de centavos. En el harness sí compone.
- **El último día no devenga** y una caja negativa no cobra (la cuenta 2 no la tuvo).

## Instrumento

- `analysis/interes_de_caja.py` (`TasaDeCaja`, `interes_de_la_caja`, `tasa_del_cache`).
- Medición y cálculo a mano: un script de un solo uso en el scratchpad de la sesión, sobre una copia
  de `finanzias.db` hecha con `sqlite3.backup` (`FINANZIAS_DB_PATH` apuntado a la copia).
- `^IRX` bajado el 2026-12-03 con `refrescar_benchmark_largo("^IRX", max_edad_dias=1)`, el camino del
  job diario: `data/parquet/_IRX__max__1d.parquet`, del 1960-01-04 al 2026-12-03.
- 456: `python scripts/run_activo_pasivo_t456.py --cache-dir .cache/t456 [--interes-caja]`.
- Tests: `tests/test_interes_de_caja_t470.py` (24). Quince mutaciones en rojo.

## Hallazgo → tarea

- **487** — las comparaciones de la serie entre lados con caja distinta (activo contra pasivo de la
  456/468, régimen contra caja constante de la 464/465/468) se midieron con la caja al 0%, que
  penaliza al lado con más caja. **MEDIA**, descriptiva.
