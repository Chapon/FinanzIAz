---
name: catalyst-pipeline
description: Operar el Catalyst Engine (T-CAT) de FinanzIAs — harvesting de noticias, clasificación con LLM, perfiles de sorpresas y el scheduler diario. Usar al recolectar noticias/8-K, clasificar eventos, regenerar surprise_profiles, o diagnosticar el harvest diario.
---

# Catalyst Engine (T-CAT)

Pipeline append-only point-in-time: recolecta noticias → clasifica → alimenta señales de catalyst. Modelos `NewsEvent` y `AnalystEstimateSnapshot` (append-only) en `database/models.py`.

## Harvesting de noticias

`scripts/harvest_catalysts.py` — idempotente (UPDATE in-place, re-correr es no-op). Fuentes: yfinance, SEC 8-K (EDGAR), Finnhub (la rama `rss` se borro en la tarea 212). Dedup por URL canónica.

```
python scripts/harvest_catalysts.py                 # la cuenta VIVA (T70) y las carteras reales (T445)
python scripts/harvest_catalysts.py --universe sp500
python scripts/harvest_catalysts.py --tickers NVDA,PLTR,RKLB
python scripts/harvest_catalysts.py --sources yfinance,sec,finnhub
python scripts/harvest_catalysts.py --dry-run    # recolecta y reporta, sin escribir
python scripts/harvest_catalysts.py --budget-seconds 780   # techo de 13 min (0 = sin techo)
```

**El harvest tiene techo de wall-clock y está ON (tarea 204).** `catalyst_harvest_budget_seconds`, default **1200 s (20 min)**; `--budget-seconds` lo pisa por corrida y **`0` = sin techo**, no «cortar ya». El motivo es que el camino lento del harvest es el de la **falla**, no el del éxito: con las tres fuentes timeouteando, cada ticker agota su presupuesto de timeout + reintentos y eso se multiplica por 3 fuentes × N tickers. El chequeo va **antes de cada ticker**, así que una corrida cortada se lleva el **sufijo** del universo y **lo ya recolectado se persiste igual**. Al diagnosticar un harvest, leer el `Harvest: X/Y tickers en Ns …` del log: `X<Y` más `CORTADO por presupuesto` es un corte, no una falla.

**El reporte dice si las fuentes se cayeron, y el nivel del log también (tarea 207).** `failed N` cuenta sólo los tickers cuyo *collector* levanta, y `collect_all` no levanta nunca — por eso las dos corridas catastróficas del 2026-08-14 decían `failed 0`. Lo que hay que mirar es `fuentes X/Y limpias` y, si aparece, `FUENTES CAIDAS: <fuente> N/M`: una corrida con alguna fuente fallando en ≥20% de los tickers sale a **`WARNING`** en vez de `INFO`. `sin datos N` es **contexto, no alarma**: cuenta, **antes del dedup**, los tickers para los que ninguna fuente trajo nada (no los que no dejaron filas nuevas). En una corrida sana da 0; en el log del 2026-09-07 al 2026-10-16 salió > 0 sólo dos veces, las dos con `FUENTES CAIDAS` (tarea 358).

**Y una fuente puede estar caída de RAÍZ sin fallar nunca (tarea 217): eso sale como `FUENTE NO DISPONIBLE: <fuente> (<motivo>)`.** Si falta la dependencia o la key, la fuente no corre para **ningún** ticker, así que no tiene tasa de falla y `FUENTES CAIDAS` no la menciona nunca. Hasta la 217 lo único que se movía era el **denominador** de `fuentes X/Y limpias` — de `4/4` a `3/3` —, que no se puede leer sin saber de memoria cuántas fuentes se pidieron. Ahora se dice, **una vez por fuente** (no una por ticker), y el resumen sube a `WARNING`. Importa porque sin `FINNHUB_API_KEY` se va el **56,6%** del volumen de `news_events`. **No entra al gate del 20%**, que está calibrado sobre fuentes que sí corrieron.

**Y una fuente puede contestar `ok` en todos los tickers sin traer nada (tarea 354): eso sale como `FUENTES MUDAS: <fuente> 0/N con items`, a `WARNING`.** Desde el 2026-10-01 el endpoint de `Ticker.news` (`finance.yahoo.com/xhr/ncp`) contesta 404, yfinance —1.4.1 y también 1.7.0— devuelve `[]` sin levantar, y el resumen decía `fuentes 4/4 limpias`. **Desde la tarea 357 `yfinance_news` sale de `yf.Search`**, una búsqueda por texto: sólo se aceptan las noticias que Yahoo etiqueta con el ticker en `relatedTickers`, y entran con `source = "yfinance:search"` (las viejas siguen como `yfinance`). Se vigilan `yfinance_news`, `yfinance_estimates` y `finnhub`, con al menos 10 tickers que hayan contestado; **`sec` no**, porque la ventana de 7 días de EDGAR vacía para todo el universo es normal (11 de 43 días sin 8-K nuevos).

**Con la red caída hay UN traceback por fuente y tipo de falla, no uno por ticker (tarea 289).** La primera falla de red (`OSError`, donde caen las de `requests` y `curl_cffi`, DNS incluido) de cada `(fuente, tipo)` escribe su traceback con *«las siguientes de <tipo> van sin traceback»*; las demás van en una línea `WARNING` con el error resumido, y al final la corrida escribe `harvest: fallas de red sin traceback en esta corrida — <fuente>: N`. Para contar cuántos tickers fallaron, sumá esa línea y no los tracebacks. Una falla que **no** es de red (un bug de parseo) sigue con traceback cada vez. La salud por fuente de la 207 no cambia: cada falla cuenta.

**Sin `--account-id` el harvest resuelve la cuenta viva contra `is_active` (tarea 70).** Este bloque decía `--account-id 1` y esa cuenta está pausada desde el 2026-07-01: el harvest —y el que corre el scheduler cada hora, que llama sin flag— recolectaba para los **52** tickers de la cuenta 1 en vez de los **128** de la viva. Pasarle un id explícito sigue funcionando, y ahora avisa fuerte si apunta a una cuenta pausada.

Finnhub requiere `FINNHUB_API_KEY` en el entorno (source tag `finnhub:<Outlet>`).

## Clasificación

`scripts/classify_catalysts.py` — taxonomía de 17 categorías; heurístico (item-codes SEC + keywords) con backend LLM enchufable (qwen). Idempotente; `--reclassify` fuerza redo.

**Guarda por checkpoints (tarea 409):** persiste cada `CHECKPOINT_FILAS` (10) noticias, así que cortar —cerrar la app, un cuelgue, Ctrl+C— pierde a lo sumo el lote en curso, y la corrida siguiente sigue desde ahí (la selección es `event_type IS NULL`). En la app, la barra de estado muestra *«Clasificando noticias: N de M (≈ restante)»* con **Detener** / **Reanudar**; Reanudar sólo clasifica, no vuelve a cosechar. Una corrida detenida loguea `DETENIDO a pedido: quedan N`.

**Lo más nuevo primero, y avisa si la cola no se vacía (tarea 406).** La cola se recorre por `published_at` descendente: con días de atraso, lo que se lee (la pestaña Noticias, la opinión de Claude) son los últimos días. Si la pendiente más vieja se cosechó hace más de `COLA_ATRASADA_HORAS` (48 h), el classify loguea un `WARNING` *«la cola no se vacía — N noticias sin clasificar…»* con la estimación de horas: es la firma de corridas que arrancaron y no terminaron. Lo que qwen todavía no clasificó se muestra con la heurística al vuelo **y lo dice**: tooltip propio en la celda de tono y `clasificador: heuristica provisional` en los datos de la opinión de Claude.

```
python scripts/classify_catalysts.py --limit 200
python scripts/classify_catalysts.py --source sec_8k
python scripts/classify_catalysts.py --reclassify
```

**El tono tiene dos escalas según la fecha (tarea 259).** Desde el 2026-10-03, qwen califica en **7 niveles** (`sentiment_level` de −3 a +3, con rúbrica) y el score se guarda como `nivel / 3`; esas filas llevan el sufijo **`-7n`** en `classified_by` (`ollama-7n`, `llm-7n`, ver `SUFIJO_ESCALA_7`). Lo anterior quedó con la escala **agrupada** de 4 valores y **no se reclasificó** (decisión de Chapa); una respuesta del LLM sin nivel válido también toma el camino viejo, sin sufijo. Al contar distribuciones de tono, separá por sufijo: mezclarlas compara dos escalas. Al diagnosticar el classify, un `classified_by` con `-7n` es LLM, no una caída a heurística. Si los extremos ±3 son raros es la pregunta de la tarea 290.

## Perfiles de sorpresas (T-CAT-5a)

`scripts/build_surprise_profiles.py` → `data/catalyst/surprise_profiles.json`. Agrega el historial EPS estimate vs reported (yfinance) en un prior direccional por ticker. Usado por `imminent_catalyst` (reemplaza el mean neutral de reacción).

**La cadencia sale del artefacto (tarea 160).** El scheduler regenera cada `surprise_build_interval_days` (default 7) contando desde el `_meta.built_at` del propio JSON — `analysis.surprise_score.last_build_iso`. Antes la marca vivía en `settings['surprise_last_build']`, así que **correr el script a mano no reseteaba el reloj**; ahora sí. Y si el artefacto no está, corresponde rebuild (antes el scheduler esperaba la semana igual). La ruta la declara `analysis.surprise_score.PROFILES_PATH`: el que escribe y el que lee tienen que hablar del mismo archivo.

**Caveat**: yfinance da el estimate *actual* por trimestre, no el consenso del día previo al print → sesgo de revisión/look-ahead. Es bootstrap. La forma final (T-CAT-5b, consenso point-in-time desde `analyst_estimate_snapshots`) está **BLOQUEADA** por falta de datos acumulados (necesita ≥1 temporada capturada, ~40 pares). La fecha vive en *Bloqueado* del backlog —acá decía *«hasta ~fines jul 2026»*, y el hueco del 25/07 al 08/08 la corrió a la temporada Q3—; no se copia acá para que no vuelva a caducar.

## Reacción histórica

`scripts/build_historical_reaction.py` — forward returns por `event_type` (point-in-time, entry primer día hábil). Módulo `analysis/catalyst_reaction.py`. Descarta la relevancia medida de 0,2 o menos, y `_meta` dice cuándo se armó y con cuántos eventos (tarea 522). Lo lee sólo `scripts/run_catalyst_exit_veto_backtest.py`, que frena si la tabla es anterior a la primera venta que mide; el JSON versionado es de junio y no trae `_meta`, así que hay que rehacerlo antes de usarlo. **Antes de usar la reacción de `analyst_rating`, medirla sin las columnas:** son el 44 % (tarea 517).

## Scheduler: corre ADENTRO de la app

**Desde el 2026-07-12 no hay ninguna tarea del Task Scheduler de Windows** (verificado con `Get-ScheduledTask` el 2026-09-30, tarea 240). Acá decía que `daily_catalyst_harvest.bat` corría vía Task Scheduler y mandaba a *«confirmar periódicamente que corre»*: no había nada que confirmar. Todo corre en `paper_trading/scheduler.py`, **sólo con la app abierta**:

- **Refresh diario** — la primera apertura del día corre harvest + classify.
- **Harvest horario** — durante RTH, harvest-only cada `catalyst_hourly_harvest_minutes` (default 60). Espera sólo a la fase de **harvest** del refresh diario, no al classify (tarea 406): antes, un classify de horas lo apagaba toda la rueda.
- **Rebuild de surprise** — cada `surprise_build_interval_days`, con backoff tras un fallo (tarea 197).

Para diagnosticar, mirar en `~/.finanzias/finanzias.log` las líneas `Harvest: X/Y tickers …` (ver arriba) y `hourly catalyst harvest done`. **Con la app cerrada, la app no captura**; desde el 2026-10-16 la Lambda de AWS sí lo hace, en la nube (tarea 355), y la app lo baja al abrirse cuando tiene las keys de lectura (la 356, una acción manual pendiente). La recolección en la Pi (la 196) se reemplazó por AWS. `scripts/daily_catalyst_harvest.bat` sigue en el repo y se puede correr a mano; **si se vuelve a programar, tiene que tener CRLF** o `cmd.exe` lo mata en silencio (ver `finanzias-conventions`).

## Estado de los gates

El consumidor en el motor es **Gate 2c (exit-veto, T-CAT-4)**, hoy **DEFAULT OFF** por kill-criteria no superado (ver skill `backtest-replay-harness`).
