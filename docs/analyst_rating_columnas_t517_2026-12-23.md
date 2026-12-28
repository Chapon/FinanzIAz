# Qué parte de `analyst_rating` son columnas — tarea 517 (2026-12-23)

**En una línea.** De las noticias que qwen rotula `analyst_rating`, **el 44 % son columnas**, no recomendaciones de analistas. El clasificador no se toca, porque nada de la app usa la reacción histórica de ese tipo.

## Lo fijado antes de medir

El pre-registro se escribió el 2026-12-23, antes de sacar la muestra.

- **Población:** las noticias de `news_events` con `event_type = 'analyst_rating'` y `published_at` no nulo, en la copia de `finanzias.db` del 2026-12-23. Son 17.329.
- **Muestra:** 120 al azar (`random.Random(5171).sample` sobre los `id` ordenados). Está en `docs/t517_analyst_rating_rotuladas.json`.
- **Rótulo, por el título** (y la fuente si el título no alcanza):
  - `recomendacion`: una acción de un analista o de una firma identificable (sube, baja, inicia, reitera, cambia el precio objetivo), o un resumen de las recomendaciones de los analistas;
  - `columna`: lo demás;
  - `dudosa`: el título no alcanza.
- **«Grande»** (el paso 2 de la tarea): el 25 % de columnas o más.
- **El paso 2 tenía una condición previa:** que algo de la app consuma la reacción de `analyst_rating`. Se verificó antes de medir, y nada la consume (ver abajo). Por eso no se corre, sea cual sea la proporción.

## El resultado

**Columnas: 53 de 120, el 44 %** (IC95 % de Wilson, de 36 % a 53 %). Contando las dudosas, el 54 % (de 45 % a 63 %). Las recomendaciones son 55 (46 %), y las dudosas 12.

- **Qué son las columnas.** Opiniones de Seeking Alpha (9 de 9 de esa fuente), notas de valor justo del propio medio, Jim Cramer y otros comentaristas de TV, listas («3 acciones que…»), tenencias de fondos y estrategia de mercado de un banco que no recomienda la acción.
- **Por fuente, lo más limpio es Benzinga:** 16 recomendaciones de 20, casi todas con la forma *«<firma> mantiene/sube/baja … precio objetivo»*. Por `finnhub:Yahoo` llegan 26 columnas de 46.
- **Coincide con la 513.** En su muestra, de 20 `analyst_rating` estaban erradas 8 y eran dudosas 5.
- **Lo que no ve:** un solo rotulador, que es un modelo, y el límite borroso entre una columna que cita un precio objetivo y una nota de un analista. Las 12 dudosas son casi todas ese caso.

**Otra empresa, aparte del tipo:** 37 de las 120 (31 %) son de otra empresa que el ticker (Ciena bajo CCI, Shopify bajo META, Sandisk bajo AAPL). La relevancia ya descarta 23 de esas 37 con el umbral de la opinión (0,2 o menos), y sólo 1 de las 83 de la propia empresa. Es el tema de la 513 y la 518, no de ésta.

## Por qué el paso 2 no corre: nada consume la reacción

La tarea decía que la reacción de `analyst_rating` alimenta el `impact_score` y el veto de salida por catalizador. Se verificó en el código:

- **`data/catalyst/historical_reaction.json` es del 2026-06-08.** Lo escribe sólo `scripts/build_historical_reaction.py`, a mano. Tiene 13 eventos de `analyst_rating` a 1 día y ninguno a 5 ni a 20.
- **Lo lee sólo `scripts/run_catalyst_exit_veto_backtest.py`.** El motor usa la señal del catalizador sólo si alguien le inyecta un `catalyst_signal_provider`, y en producción nadie lo hace (además, `paper_catalyst_exit_veto_enabled` viene apagado).
- **El constructor no filtra la relevancia.** El 40,7 % de las noticias clasificadas con fecha (64.509 de 158.373) tienen 0,2 o menos. Si la reacción se rehiciera hoy, entrarían como de la empresa del ticker.

Lo del artefacto viejo y sin filtro va como tarea aparte, la **522**.

**Una corrección a la 513.** Su doc decía que el `event_type` alimenta *«las tablas de reacción a catalizadores (`surprise_profiles`), con unas 144.000 noticias»*. No es así:
- `surprise_profiles` sale del historial de resultados trimestrales de yfinance (`scripts/build_surprise_profiles.py`), no de las noticias;
- la tabla de reacción por tipo es la de junio, sin consumidor en la app.

La decisión de la 513 se sostiene igual, porque el tipo sólo ordena la pantalla y los temas de la opinión. El motivo que dio no.

## La decisión

- **El clasificador queda como está.** La regla 2 pide una mejora medida, y el tipo hoy sólo ordena:
  - la pestaña Noticias;
  - los temas de la opinión, cuyo prompt ya define `analyst_rating` y pide juzgar el tipo por el título (la 513).
- **Si algún día se rehace la reacción por tipo** para usarla, se mide antes la de `analyst_rating` sin las columnas: la muestra rotulada sirve para eso. Lo dice la 522.
- **La 518** (la relevancia mide también la materialidad) puede usar la misma muestra.
