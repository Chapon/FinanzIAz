# Cuánto erra qwen en el tipo y en la relevancia de las noticias — tarea 513 (2026-12-11)

**Para qué.** La opinión de Claude usa dos rótulos del clasificador local (qwen, `classified_by = ollama-7n`):
- la **relevancia**, para descartar las noticias de otras empresas (0,2 o menos) y para elegir las que van (la 452);
- el **tipo** (`event_type`), para variar los temas de cada día (la 503).

La muestra de la 501 encontró errores en los dos. Esta medición dice cuántos hay.

**La muestra rotulada:** `docs/t513_muestra_rotulada.json`, con 130 noticias, todas de qwen.
- **81 enviadas a una opinión:**
  - 36 de las 37 de la muestra de la 501 (MSFT, MARA y EMBJ, del 2026-12-11). La que falta es un 8-K de MARA, que lo clasificó la heurística.
  - las 15 de la última opinión de MU, de CRM y de NVDA.
- **49 descartadas:** relevancia de 0,2 o menos, siete al azar (semilla 513) por cada ticker con opinión, publicadas desde el 2026-11-11. AV no tiene ninguna, y EMBJ, MARA y TTWO tienen pocas.
- Se leyeron de una copia de `finanzias.db` del 2026-12-11.

**Cómo se rotuló.** A mano, título y resumen, por Claude, con un solo rotulador y sin abrir la página (tres de la 501 sí se contrastaron con su página).
- **De la empresa:** *sí* si la empresa del ticker es el tema; *parcial* si es una de varias o la toca de costado; *no* si es de otra empresa o de otra cosa.
- **Tipo:** *ok* si el `event_type` es el que define `data/catalyst_taxonomy.py`; *errado* si no lo es, o si contradice una regla del propio prompt de qwen; *dudoso* si es discutible.
  - El prompt de qwen dice que un anticipo del balance no es `earnings_results`, así que un anticipo rotulado así cuenta como errado.
  - Son dudosas las notas de «valor justo» y las columnas con un precio objetivo del columnista. La taxonomía no tiene un rótulo para una columna de opinión.
- **Antes de mirar los números** quedó fijado que el error se cuenta por el umbral que usa la app (0,2): con más de 0,2 y *no*, se coló; con 0,2 o menos y *sí*, se perdió. Los *parcial* se informan aparte.

## Resultado (intervalos de Wilson del 95 %)

| Medida | Cuenta | Tasa | IC95 % |
|---|---|---|---|
| Relevancia > 0,2 y **de otra empresa** (se cuela) | 5/74 | 7 % | 3 %–15 % |
| ídem, contando las *parcial* | 8/74 | 11 % | 6 %–20 % |
| Relevancia ≤ 0,2 y **de la empresa** (se pierde) | 3/56 | 5 % | 2 %–15 % |
| ídem, contando las *parcial* | 14/56 | 25 % | 16 %–38 % |
| Tipo **errado**, todas | 24/130 | 18 % | 13 %–26 % |
| Tipo errado o dudoso, todas | 43/130 | 33 % | 26 %–42 % |
| Tipo errado, sólo las de la empresa (sí o parcial) | 20/83 | 24 % | 16 %–34 % |
| Tipo errado o dudoso, sólo las de la empresa | 38/83 | 46 % | 35 %–56 % |

- **Lo que se cuela** es casi todo de Strategy (MSTR) bajo MARA, como encontró la 501: cuatro de las cinco.
- **Los errores de tipo se concentran en tres rótulos.**
  - **`analyst_rating`**: 13 de los 43 errados o dudosos. Son columnas de opinión, rankings de hedge funds (fondos de cobertura) y listas, que no son la recomendación ni el precio objetivo de un analista.
  - **`legal_regulatory`**: seis errados. Entre ellos:
    - *appeal* leído como apelación;
    - el plazo del retiro voluntario de Microsoft;
    - un corte del servicio de Outlook;
    - el riesgo de un mercado de chips de Sandisk.
  - **`earnings_results`**: cuatro errados, todos anticipos del balance, aunque el prompt de qwen dice que un anticipo no es el balance. Hay además dos dudosos: una nota de valuación y una de Zacks sobre la cartera de pedidos.

## Decisión

**El clasificador queda como está, y la opinión lo dice.**
- **La relevancia** erra poco en las dos direcciones con el umbral de la app (7 % y 5 %), y lo que más se cuela tiene un patrón visible en el título.
- **El tipo** erra más (18 %), pero en la opinión sólo ordena los temas de cada día. Arreglarlo cambiando el prompt de qwen tiene un costo que esta muestra no paga: el `event_type` alimenta también las tablas de reacción a catalizadores (`surprise_profiles`), con unas 144.000 noticias clasificadas con el prompt de hoy. Un cambio mezclaría dos criterios en la misma tabla, o pediría reclasificar todo, y va con la regla 2.
  - **Corrección de la 517 (2026-12-28).** Ese motivo no era cierto. `surprise_profiles` sale del historial de resultados trimestrales de yfinance, no de las noticias, y la reacción por tipo (`data/catalyst/historical_reaction.json`) es de junio y no la consume nada de la app. La decisión se sostiene por otro motivo: el tipo sólo ordena la pantalla y los temas de la opinión. Ver `docs/analyst_rating_columnas_t517_2026-12-23.md`.
- **El prompt de la opinión** (VERSION_DATOS 29):
  - dice que el tipo sale del mismo clasificador que el tono;
  - da las dos tasas de esta medición;
  - define `analyst_rating` y `earnings_results`, y pide juzgar el tipo por el título.

  `tests/test_opinion_tipo_de_qwen_t513.py` recalcula las tasas de la muestra y las compara con las del prompt.

## Dos hallazgos, anotados como tareas

- **516 — el encabezado genérico de Trefis.** En 563 noticias de Trefis (por `finnhub:Yahoo`, desde el 2026-11-17) el contenido entero es *«Today's big story: …»*, de 46 a 87 caracteres: el titular del día del sitio, que no es el de la nota. Hay dos consecuencias:
  - qwen lo lee como el tema: el 93 % de esas notas tiene relevancia de 0,2 o menos, y en 40 al azar entre 6 y 7 tienen un título de la propia empresa (*«Is Broadcom Stock's Drop A Chance To Buy?»*, 0,1). Eso es de 15 % a 18 %, contra el 5 % general.
  - a la opinión le llega ese encabezado como `resumen`.
- **517 — `analyst_rating` mezcla columnas con recomendaciones.** Lo que mide la tabla de reacción de `analyst_rating` incluye columnas y listas. Falta medir qué parte de las `analyst_rating` de la base son columnas, y si el perfil de reacción cambia sin ellas.

## Lo que esta medición no ve

- Un solo rotulador, que además es un modelo: los *dudoso* existen porque la taxonomía no tiene un rótulo para una columna de opinión. Un segundo rotulador daría el acuerdo entre los dos, que acá no se midió.
- La muestra sale de los ocho tickers con opiniones recientes, que son de tecnología y cripto, más Embraer: otros sectores pueden errar distinto.
- Las enviadas no son al azar: son las que la app eligió, de modo que la tasa de *se cuela* es la de lo que efectivamente le llega a Claude, no la de toda la base.
