# Arquitectura — FinanzIAs

Mapa del flujo de datos y responsabilidades de cada paquete. Para reglas de trabajo ver `CLAUDE.md` y la skill `finanzias-conventions`.

## Flujo de datos (de Yahoo a la orden)

```
yfinance ──> data/yahoo_finance.py ──> data/parquet/ (ARQ1, desde 2026-07-12)
                  │  (batch download, 1 crumb/chunk, retry 401, WAL)
                  ▼
            analysis/technical.py  ──>  señal técnica + XGBoost + vol_overlay
                  │
                  ▼
   paper_trading/scheduler.py ── dispara el scan; cuenta las rachas de scans fallidos y avisa
                  │                (scan_health.py, tarea 263)
                  ▼
   paper_trading/engine.py :: run_scan(account)
                  │  arma universo (watchlist ∪ posiciones) → warm-up de cache batch
                  │  ANTES de decidir, la caja y las posiciones se mueven SIN órdenes:
                  │   · dividendos.py — acredita a la caja los ex-dates desde el scan anterior (222)
                  │   · splits.py    — ajusta acciones/costo/HWM por split, y avisa los factores
                  │                    que no son un split, sin ajustarlos (262, 297)
                  │  por ticker: estrategia → propone BUY/SELL
                  │   (el screen de universo E1b descarta BUYs adentro de strategies.py, universe.py)
                  ▼
            GATES (paper_trading/gates.py + engine.py)   ← filtran/trimean
                  │
                  ▼
            paper_orders (status: pending → approved → filled)
                  │  auto-fill (mode=auto) o aprobación manual en UI
                  ▼
       paper_positions  +  paper_equity_snapshots
                  │  DESPUÉS del commit, cada uno en su sesión y sin poder tumbar el scan:
                  │   · avisos de Slack (órdenes, precios en disputa, factores sin tratar)
                  │   · scan_candidates.py — qué candidatos vio el scan y cómo terminó cada uno (256)
                  │   · cuadre.py — caja y acciones contra la historia de órdenes, avisa si no cuadra (266)
                  │
                  ▼
                ui/ (PyQt6): Portfolio, Analysis, Leads, Noticias, Métricas, ...
```

## Paquetes

### `paper_trading/` — el motor
- `engine.py` — `run_scan` (el corazón: propone órdenes y aplica los gates), `approve_order` (re-aplica Gates 1+6), `reconcile_account` (barre limbo). Ver la cadena de gates en `finanzias-conventions`.
- `gates.py` — helpers de los gates (ADV cap, anti-whipsaw, fill model `model_exit_fill_price`, etc.).
- `strategies.py` — estrategias de señal (`analyze_single`, etc.). `account.py` — operaciones de cuenta/posición. `costs.py` — comisiones IBKR + slippage. `scheduler.py` — scan en background (QTimer). `models.py` — tablas paper_*. `feature_switch.py` — dead-code de switches por régimen. `referencia.py` — la curva de referencia de una cuenta (tarea 377): su watchlist de hoy en partes iguales desde el alta, con rebalanceo mensual y los costos del motor; la punteada de Home, display-only y no point-in-time. Los cierres salen de `database/cartera_real.unir_cierres`, que desde la 393 no deja que un frame degenerado más fresco tape la historia.
- Los pasos del scan que mueven plata o la verifican fuera de `paper_orders`: `dividends.py` (222), `splits.py` (262, 297), `cuadre.py` (266). **Fuera del scan, a mano:** `spinoffs.py` + `scripts/ajustar_spinoff.py` (303) ajustan una posición por un spin-off y acreditan la escindida como caja, con su ledger (`paper_spinoff_adjustments`) que el cuadre suma. Y los que registran: `scan_candidates.py` (256), `scan_health.py` (263). Ver el diagrama de arriba para el orden.

### `analysis/` — cálculo
- `technical.py` (`analyze`: RSI/MACD/Bollinger/GARCH + XGBoost), `metrics_panel.py` (efectividad del modelo, round-trips FIFO), `performance_score.py` (score mensual de desempeño: 100 = $4.000 realizados en el mes, display-only — tarea 194), `leads.py` (ranking SP500 por consenso), `valuation.py` (Graham, *Buffettology* y Lynch sobre los fundamentals de EDGAR, display-only — tarea 383: la tarjeta `ui/analysis/valuation_card.py`; cierres sin ajuste por dividendos y EPS en la base de acciones de hoy), `calidad.py` (puntaje de calidad del negocio en cuatro patas, percentil dentro del universo, display-only — tarea 384; va en la misma tarjeta, y su medición contra el retorno está en `scripts/measure_calidad_t384.py`), `impact_score.py` (Impact Score + exit-veto T-CAT-4), `surprise_score.py` (prior direccional EPS), `exit_replay.py` (infra de backtest de exits), `catalyst_reaction.py` (forward returns por evento), `opinion_claude.py` (la opinión de Claude en Análisis, display-only — tarea 320: corre el CLI `claude` headless con la suscripción del usuario, sin API key ni variables de sesión —322—; **dependencia externa**: el ejecutable, que `ubicar_claude` busca en `FINANZIAS_CLAUDE_EXE`, el PATH o la extensión de VS Code, donde está en la máquina de Chapa; guarda una por ticker y día en `claude_opinions`; desde la tarea 421 lleva la posición real de «Mis Acciones», que lee `cartera_de` con los precios de `database/cartera_real.ultimos_precios`, los mismos de Home; desde la 492, sin sus números si la tenencia tiene un split sin registrar).
- `caidas.py` — las caídas de una curva de equity episodio por episodio, y D3 (la media de las tres más hondas): el co-criterio de caída de los pre-registros nuevos (tarea 485).
- `metricas_de_cuenta.py` — las métricas de una cuenta paper leídas de la base (fills, snapshots, FIFO de round-trips, CAGR / Sharpe / caída, desglose mensual), con la conexión que abre quien llama; lo que prestaba `scripts/baseline_metrics.py` (tarea 483).
- `interes_de_caja.py` — lo que la caja habría cobrado a la tasa de las letras a 13 semanas (`^IRX`, base 360, piso en 0), día por día (tarea 470). Home lo muestra al lado del rendimiento de una cuenta paper **sin acreditarlo** (display-only); el harness lo acredita sólo con `simulate_portfolio(tasa_caja=...)`, apagado por defecto. La tasa sale del frame `max` de `^IRX` en el cache Parquet, que baja el job diario del frame largo (`paper_trading/scheduler.py`, ítem 9).

### `data/` — ingest
- `senales_pit.py` — el store de señales PIT (`data/pit_signals/`): dónde vive cada artefacto, cómo se lee y qué fechas le faltan (`pending_dates`, la de los dos productores). Lo escribe `scripts/precompute_pit_signals.py` (tarea 483).
- `yahoo_finance.py` — precios (single + `get_historical_data_batch`), `get_company_info`, `get_analyst_data` (price targets + recos), earnings. Cache del histórico según `historical_cache_backend` (default `sqlite` en el código; `parquet` en el `settings.json` de Chapa, en `data/parquet/`), QA con `data/quality.py::clean_ohlcv` (desde la 344 descarta la barra final sin precios en vez de rellenarla), timeout-guard, retry de 401. Antes de la QA, un frame diario con un salto de un día de ×1,4 o más le pide los splits a Yahoo, y uno que cruza una caída de `1/r` en su fecha se aplica a las barras anteriores (`ajustar_splits_sin_aplicar`, tarea 493): Yahoo sirvió el histórico de EMBJ sin ajustar por su 4:1 del 2026-11-16, aun con `auto_adjust`.
- `news_sources.py` — collectors de noticias (yfinance, SEC 8-K/EDGAR, Finnhub) para el Catalyst Engine.
- `guardar_recolectado.py` — cómo se guarda lo recolectado: `insert_news_if_new` (dedup por URL canónica, `content_hash` y la misma nota a < 24 h) e `insert_estimate_if_new_today` (una foto de consenso por día; la primera gana). Lo usan el harvest, la importación de la nube (`nube_sync.py`) y las noticias a demanda de la opinión de Claude; vivía en `scripts/harvest_catalysts.py` (tarea 486).
- `edgar_fundamentals.py` — ganancia neta y revenue anuales de EDGAR para el screen de calidad del universo (E1b). `fundamentos_pit.py` — fundamentals **point-in-time** de EDGAR (tarea 382): once conceptos con la fecha en que se presentó cada número, cascada de tags por año, CIK predecesores (XOM, BLK, MRVL) y `serie(concepto, fecha, splits)` con lo conocido **antes** de la fecha (con `splits`, los números por acción llevados a la base de hoy — 383). Store regenerable en `data/fundamentals_pit/` (fuera de git) con `scripts/build_fundamentals_pit.py`, que rehace el universo y todo lo que ya esté en el store; la app rehace sólo el ticker que se abre en Análisis, así que el percentil de calidad mide a todos con lo presentado antes del `generado` más viejo y la tarjeta dice esa fecha (tarea 394). `es_vigente(fin, ganancia)` dice si el último dato de un concepto es del año de la ganancia o del anterior (tarea 390: la ganancia bruta de 24 tickers terminaba en 2017 o antes y se usaba como la de hoy); la usan las patas de calidad, el aviso del EPS en la tarjeta y la cobertura. No decide nada: lo usan la 383, la 384 y la 385.

### `database/` + esquema
- `database/models.py` (portfolios, caches, news_events, analyst_estimate_snapshots, claude_opinions) y `paper_trading/models.py` (paper_*).
- La **cartera real** «Mis Acciones», sin red: `database/cartera_real.py` arma Home (`resumen_home`: valor, P/L, valor y ganancia diarios desde el cache de cierres, dividendos del calendario — tareas 264, 305, 332, 336) y `database/lotes.py` es el libro de lotes (splits del CSV de Yahoo, FIFO, realizada — 324), que usan la importación del CSV y el desplegable `ui/portfolio_detalle.py` (325). Un split que Yahoo informa y la cartera no registró (`splits_sin_registrar`, tarea 492) se **avisa**, no se registra: Home pide los splits a Yahoo en un worker (`SplitsWorker`, la única red de Home) y la opinión los cruza desde lo memoizado.
- El esquema: SQLite con **WAL + busy_timeout**. Migraciones por **alembic** (`init_db` → `_alembic_sync`). Ver `docs/DB_SCHEMA.md` y `docs/schema_management.md`.

### `ui/` — PyQt6
- Tabs en `ui/` con patrón **worker en background + card**: cada tab tiene un `*Worker(BaseWorker)` que hace el fetch y emite `done(...)`, y la tab renderiza. Ejemplo: `ui/analysis/worker.py` + `ui/analysis_tab.py` + `ui/analysis/recommendations_card.py` (card silenciosa cuando faltan datos).

### `scripts/` — tooling
Harness de backtest (`run_exit_replay_t61.py`, `run_catalyst_exit_veto_backtest.py`, `harness_walkforward.py`; lo que los runners comparten vive en `analysis/investigacion/`, un módulo por runner de origen, y ningún `run_*.py` importa de otro — tarea 462; lo que prestaban el productor del store PIT y `baseline_metrics.py` vive en `data/senales_pit.py` y `analysis/metricas_de_cuenta.py` — tarea 483; los inserts del harvest, en `data/guardar_recolectado.py` — tarea 486), harvest de catalysts, builders (`build_surprise_profiles.py`, `build_historical_reaction.py`), mantenimiento. **La app sólo importa de `scripts/` jobs** —lo que también se corre a mano: el `main` del harvest y de la clasificación, `run_build`, `archivar`, `refresh_dashboard`, y dos preguntas sobre el estado de su job—, y la lista está declarada en `tests/test_guardar_recolectado_t486.py` (tarea 486). Ver skills `backtest-replay-harness` y `catalyst-pipeline`.

## Subsistemas transversales
- **Catalyst Engine (T-CAT)** — pipeline append-only de noticias → clasificación → señal. Ver skill `catalyst-pipeline`.
- **kill_only** — es el **nombre de una configuración**, no un mecanismo. `hmm_enabled` y `stacking_enabled` están OFF y XGBoost/vol_overlay ON **porque así lo dice `~/.finanzias/settings.json`**, un archivo que no está en el repo. **Nada los fuerza ni los pisa:** `analysis/technical._toggle` los lee con `default=True`, y `paper_trading/feature_switch.py` —que declara *«always OFF»*— es dead code que sólo importa un harness. **CORREGIDO 2026-09-11 (tarea 181):** acá decía *«forzados OFF … kill_only los pisa»*, y esa frase era, además, la más probable de frenar a quien fuera a investigar el desajuste entre el spec y lo vivo. Lo que sí está declarado en el repo es `analysis.harness_config.HARNESS_MODEL_TOGGLES`, que los productores de artefactos fijan en memoria para no depender de ese archivo.
