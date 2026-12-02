# Caída de un episodio en los criterios de caída de los tests de salida (Tarea 485) — pre-registro

_2026-12-02. Escrito y commiteado **antes** de calcular nada. Descriptivo: no re-decide ningún
veredicto (regla 2), y no toca ningún setting, umbral ni runner._

## 0. La pregunta

La 481 midió que la pata de caída del sanity del oráculo es **un solo episodio**: en los tres
marcos de la 477, la base, el oráculo y los 63 controles tienen el valle de su caída máxima en
el crash de 2020 (`docs/caida_marco_vivo_t481_2026-12-02.md`). Los criterios de caída de los
tests de salida usan la misma `max_dd` sobre la misma ventana. La pregunta: **¿también son un
episodio, y alguno daría distinto con una medida que no cuelgue de uno solo?**

## 1. La población

Los veredictos de salida con criterio de caída **cuyo marco ya está armado y anclado sobre el
cohorte congelado**: los de `scripts/releer_validez_t479.py::marcos`, que la 479 validó
reproduciendo su sanity publicado. En cada marco, los brazos son los de la **rejilla de
decisión** del runner, armados con su propio `build_arms` o `grid_cells` sobre la config de
cartera del marco; no entran el oráculo ni el control, que no tienen criterio de caída.

| marco | criterio | tolerancia | brazos | base |
|---|---|--:|---|---|
| T26 | C2 | +2,00 pp | `S_1.0` … `S_3.5`, `S_off` (7) | `S_2.0` |
| T26b | C2 | +2,00 pp | `touch` / `close` × 5 múltiplos (10) | `touch_2.0` |
| T34 | C2 | +1,00 pp | `touch` / `close` × 7 múltiplos (14) | `touch_2.0` |
| T37 | C2 | +1,00 pp | rejilla stop × trailing, 5 × 3 (15) | `s2.0_t2.0` |
| T47 | C2 | +2,00 pp | la rejilla de la T26b con fill `decision` y gates vivos (10) | `touch_2.0` |
| T170 | D5 | +1,00 pp | la rejilla de la T37 (15) | la celda viva |
| T477 × 3 marcos | D5 | +1,00 pp | la rejilla de la T37 (15 en cada uno) | la celda viva |
| T219 | «la caída no sube» | 0,00 pp | `age3`, `age5`, `age10`, `age20` (4) | `age3` |

**Fuera, dicho:**
- **T51, T54 y T13** (C3 de +3,00, +3,00 y +0,50 pp): sus runners no tienen marco anclado
  sobre el cohorte congelado (se publicaron antes del refresh del 2026-09-09 y nadie los
  re-corrió). Armarles uno ahora sería reconstruir su cartera sin un número contra el cual
  verificarla.
- **La 456** (C4: la caída del pasivo, fuera de muestra, contra la del vivo): no es un test de
  salida, y la `w` del pasivo se calibra **con la caída del vivo**; medirla con otra medida
  cambiaría también la calibración, que es otra pregunta.
- **La pata fuera de muestra** de los criterios que la tienen (C2 de la T34 y la T37, D5 de la
  T170 y la 477): se mide la muestra completa. Es la misma ventana, así que el crash de 2020 cae
  adentro de las dos.

## 2. Las anclas

- En cada marco, el **v1 de la 479** —el oráculo contra el control de un sorteo, con la
  `keep_prob` y la semilla del runner— tiene que reproducir lo publicado
  (`releer(..., solo_v1=True)`). La T26 no tiene número publicado (la 479 tampoco lo tenía): se
  informa **sin ancla** y **no cuenta** para la regla del §5.
- La **celda viva** tiene que dar las anclas que declara `scripts/run_candidatas_t477.py`, con
  su `REPRO_TOL` (0,05 pp): en los marcos alfabéticos de la T477, el CAGR de la T170
  (`ANCLA_T170_VIVA`): 8,78% con el costo del harness y 13,72% con el del vivo; en el del vivo,
  el ancla primaria: 9,75% y 2.325 entradas tomadas. Y en el marco de la T170, que es el
  alfabético con el costo del harness, el mismo 8,78%.
- La caída máxima por episodios tiene que ser la `max_dd` del simulador (a 1e-12).

Un marco que no reproduce **no se lee**: el script sale con código 4.

## 3. Las medidas, elegidas antes de calcular

- **Episodio de caída:** el tramo de la curva de equity entre un máximo (el pico) y el primer
  punto que lo supera; si la curva no lo vuelve a superar, el tramo llega al final. Su
  **profundidad** es (pico − mínimo del tramo) / pico, y su **valle**, la fecha del mínimo. Los
  episodios son disjuntos por construcción.
- **D1** = la profundidad del episodio más hondo = la caída máxima que usan los criterios.
- **D3 = la media de las profundidades de los tres episodios más hondos.** Es **la medida
  alternativa**. Con menos de tres episodios, la media de los que haya.
- **D2** = la profundidad del segundo episodio: descriptiva, no entra en la regla.
- **¿Es 2020?** = el valle de D1 cae entre el 2020-02-01 y el 2020-06-30.

**Por qué D3 y no D2.** La ventana tiene tres estreses conocidos (2018Q4, 2020, 2022). Una medida
que no cuelgue de un episodio tiene que tomar más de uno, y la media de los tres más hondos los
toma sin elegir cuál; la segunda caída sola cuelga de **otro** episodio, que es el mismo defecto
movido de lugar. K = 3 queda fijo acá.

## 4. La lectura

Para cada marco y cada brazo que no es la base: Δ1 = D1(brazo) − D1(base) y Δ3 = D3(brazo) −
D3(base). El criterio **pasa** con una medida si su Δ ≤ la tolerancia del veredicto. **Da
vuelta** si pasa con una y no con la otra. La tabla publicada lleva, por marco: los brazos,
cuántos tienen el valle de D1 en 2020, y cuántos dan vuelta y para qué lado.

## 5. La regla de decisión, escrita antes de calcular

- **Si en algún marco anclado algún brazo da vuelta:** los pre-registros nuevos con criterio de
  caída suman **D3 como co-criterio**, con la misma tolerancia, y el criterio de caída pasa sólo
  si pasan los dos. Se escribe en la skill `backtest-replay-harness`.
- **Si ninguno da vuelta:** queda escrito que la pata de caída de los tests de salida es un
  episodio y que medirla con D3 no habría cambiado ningún criterio; no se suma nada.
- **En los dos casos no se re-decide ningún veredicto publicado** (regla 2): una vuelta dice que
  el criterio dependía del episodio, no que el veredicto estuviera mal.

## 6. Qué se publica

`scripts/medir_caida_veredictos_t485.py` (sin red, sin tocar `finanzias.db`, con el banner del
cohorte) y `docs/caida_un_episodio_t485_2026-12-02.md` con la tabla del §4 y la aplicación de
la regla del §5.
