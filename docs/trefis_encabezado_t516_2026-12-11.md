# El encabezado genérico de Trefis — tarea 516 (2026-12-11)

**Qué pasa.** Trefis llega por `finnhub:Yahoo`. En 563 de sus noticias (copia de `finanzias.db` del 2026-12-11, desde el 2026-11-17) el contenido entero es *«Today's big story: …»*: el titular del día de la portada del sitio, no el de la nota. Ese texto tiene dos consecuencias:
- **Lo lee qwen al clasificar.** El 93 % de esas noticias tiene relevancia de 0,2 o menos.
- **Le llegaba a la opinión como `resumen`** (la 426): un resumen de otra cosa.

## La medición, con el criterio fijado antes

**La muestra:** 40 al azar (semilla 5131), rotuladas a mano por el título. Está en `docs/t516_trefis_rotuladas.json`.
- 10 son de la empresa del ticker, y de ellas 6 tenían relevancia de 0,2 o menos.
- 2 son de dos empresas.
- 28 son de otra empresa.

**El método:** cada una se clasificó dos veces con el qwen local (`qwen2.5:14b`) y el prompt de hoy, con el contenido guardado y con el contenido vacío.
- **El instrumento, validado antes de creerle:** con el contenido guardado reproduce la relevancia guardada en 39 de 40. La que no coincide (DELL) pasa de 0,5 a 0,3, y queda igual por encima del umbral.

**El criterio** estaba escrito en la tarea antes de medir: sin el contenido, al menos 5 de esas 6 pasan de 0,2, y ninguna de las de otra empresa pasa de 0,2.

**El resultado:**
- **Pasan de 0,2 3 de las 6:**
  - Broadcom, de 0,1 a 1,0;
  - Tesla («Tesla At $400…»), de 0,1 a 1,0;
  - Boeing, de 0,0 a 0,9.
- **Las otras tres quedan en 0,2 justo:**
  - *«What Could Intuit Stock Be Worth In Three Years?»*;
  - *«Which Dates Could Move Bristol Myers Squibb Stock Most?»*;
  - *«Was Tesla Stock's Friday Rise Mostly Tesla's Own?»*.
- **Ninguna de las 28 de otra empresa pasa de 0,2** (la más alta queda en 0,2). Las 4 de la empresa que ya pasaban de 0,2 siguen pasando.
- Sin el contenido cambia el tipo de 10 de las 40.

**No pasa el criterio, así que el clasificador no se toca:** qwen sigue recibiendo el contenido como hasta hoy.

## Por qué quedan tres en 0,2: la rúbrica mide otra cosa

El prompt de qwen define la relevancia como *«how much the headline is actually about **and material to** the GIVEN ticker»*. Una columna sobre cuánto podría valer Intuit en tres años es de Intuit, pero poco material, y qwen le pone 0,2.

La app lee ese número de otra manera. Desde la 452, la opinión descarta lo de 0,2 o menos como *«de otra empresa»*, y su prompt se lo explica así a Claude. Esa diferencia es una tarea aparte, la **518**, porque no es de Trefis: vale para cualquier noticia.

## Lo que sí se arregla: el resumen

`analysis/news_digest.contenido_de_la_nota` reconoce el encabezado. `opinion_claude.resumen` lo manda como `null`, igual que a una fuente que no trae resumen (VERSION_DATOS 30).
- Este arreglo no depende de la medición: aquel texto no es el resumen de la nota, sea cual sea su relevancia.
- No cambia qué noticias van a la opinión.
- Lo fija `tests/test_opinion_trefis_sin_resumen_t516.py`, que también recalcula de la muestra el «3 de 6» de este doc.
