---
name: finanzias-conventions
description: Convenciones de trabajo y mapa de arquitectura de FinanzIAs. Usar SIEMPRE al empezar cualquier tarea de desarrollo en este repo — antes de codear, testear, commitear o tocar la base de datos. Cubre el flujo de "done", reglas de .bat/CRLF, seguridad de la DB y la cadena de gates del motor.
---

# FinanzIAs — Convenciones del proyecto

App de paper-trading en Python (PyQt6 + SQLite + yfinance). El usuario, Chapa, trabaja en **español rioplatense** y es full-stack. Comunicate en español.

## Regla de oro: qué significa "done"

Una tarea NO está terminada hasta que:

0. **El cierre está escrito en `docs/BACKLOG.md` ANTES del done** (registro, repriorización, tareas de los hallazgos), y el hash va después, en un commit aparte con su propio done y su CI. **El done va después de la última edición, también la del backlog** (tarea 339): el backlog está en el corpus que leen los guards de la suite, y la 322 dejó el CI rojo (`9884a4e`) por correr los cuatro comandos antes de escribirlo y después sólo los tests de backlog. Si algo cambia después del done, se corre de nuevo.
1. **Los CUATRO comandos pasan en Windows.** El entorno real es Windows con el `.venv` del repo (`.venv\Scripts\python.exe`; tarea 401 — antes, la Anaconda):
   ```
   python -m pytest tests/ -ra -m "not network" --tb=short
   python -m ruff check .
   python -m ruff format --check .
   python scripts/run_suite_sin_estado_vivo.py
   ```
   Los tests marcados `network` pegan a Yahoo de verdad y se saltean (ver `pyproject.toml`). `tests/conftest.py` bloquea cualquier llamada de red accidental en unit tests.
   **Los dos últimos entraron por el MISMO defecto, encontrado dos veces:** el CI en rojo mientras las tareas se cerraban en verde, porque el criterio no lo miraba.
   - **Ruff, 2026-09-03 (tarea 106):** el done era la suite sola, el job `lint` quedó en rojo el 2026-09-02, y **trece tareas** se cerraron declarando "suite verde". No mentían — la suite estaba verde; el criterio estaba incompleto, y el único lugar donde ruff corría era un CI que nadie lee.
   - **Modo sin estado vivo, 2026-09-11 (tarea 176):** el job `pytest` quedó rojo el 2026-09-09 —en el **mismo commit** que shipeó el guard de la tarea 130— y **36 tareas** se cerraron declarando "suite Windows verde", que era **verdad**. El test leía `~/.finanzias/settings.json`, y en la máquina de Chapa ese archivo **existe**. 35 corridas en rojo; lo reportó Chapa, no el proceso. El cuarto comando corre la misma suite con `HOME`/`USERPROFILE` en un directorio vacío — la condición del CI, sin red y antes de commitear. **Lo que no cubre está en su docstring:** lo que sólo rompe en Linux de verdad (paths, permisos, locale) lo sigue viendo únicamente el CI.
2. **Se commiteó** con mensaje descriptivo en español (`feat(scope): ...`, `fix(scope): ...`, `perf(scope): ...`), pasando antes los dos guards de `--staged` del paso 3a de `/ship` (`check_repo_health.py` y `check_backlog_integrity.py`) — que son **manuales**, ver *Trampas conocidas*.
3. Si hay GUI, **revisión visual** antes de cerrar.
4. **Se pusheó y el CI de ese commit está en VERDE, leído y no supuesto**: `git push origin main` y `python scripts/check_ci.py --esperar` (regla 7 de `CLAUDE.md`, tarea 300). Rojo ⇒ la tarea no está cerrada; *no se sabe* ⇒ el cierre dice *«CI sin verificar»*, y el registro no se queda esperando (tarea 431): *no se sabe* ⇒ el registro pasa igual a *Hecho reciente*, rotulado *«CI sin verificar»* con la causa, y la tarea siguiente relee ese sha con `python scripts/check_ci.py --sha <sha>` antes de cerrarse. Los cuatro comandos ven todo lo que se puede ver en Windows; lo que sólo rompe en Linux lo ve **únicamente** el CI, y tres veces quedó rojo mientras las tareas se cerraban en verde (106, 175, 300). Esta lista no lo decía hasta la tarea 310.

Nunca declarar "listo" con tests rojos, ruff en rojo, el modo sin estado vivo en rojo, el CI del commit en rojo, implementación parcial o sin correr los cuatro comandos en Windows.

## Metodología: kill-criteria upfront

Toda feature que toque decisiones de trading se diseña con **criterios de aceptación/kill ANTES de codear**. Si el backtest/replay no supera el umbral pre-registrado, se documenta y **no se shipea**. Ejemplos: `docs/exit_replay_t61_2026-06-10.md`, `docs/catalyst_t_cat_6_reeval_2026-06-12.md`. No se construyen features especulativas sin justificación medida. Roadmap debt máximo: 2 meses.

Features nuevas de scoring/valuación entran primero como **display-only**, NO cableadas a sizing ni a los gates, hasta validarlas con backtest. **La razón no es un coeficiente: es que no se cablea lo que no se backtesteó** (regla 3 de `CLAUDE.md`). Acá decía *«razón medida: la auditoría 2026-06-17 mostró que el `buy_score` no predice el fwd5»*, y la tarea 73 mostró que esa muestra (n=21) **no podía afirmarlo** —sólo detectaba |r| > 0.58—; re-medido con n=85 no se detecta relación, sin poder para descartar una chica (`docs/buyscore_fwd5_t73_2026-09-01.md`). La corrección llegó a `CLAUDE.md` y a `fair-value-feature` y no acá (tarea 240).

## Trampas conocidas (no repetir)

- **.bat requieren CRLF.** Las herramientas de edición escriben LF y `cmd.exe` parsea mal el batch y muere en silencio. Escribir .bat con CRLF binario explícito y verificar.
- **No escribir la DB desde Linux/sandbox.** `finanzias.db` devuelve "malformed" intermitente vía mounts de Linux mientras el engine de Windows escribe. Para leerla desde un entorno no-Windows: copiar a /tmp primero. Backup sano en `backups/`.
- **Todo pedido de reabrir la app dice cómo** (`abrir_app.bat`, tarea 432): de los 13 pedidos desde el 2026-10-27, 7 no lo decían, y la app se abrió con la Anaconda en los 9 arranques que siguieron a la 401. Desde la 432 `main.py` se relanza solo con el `.venv`, pero el pedido lo dice igual.
- **La app corre lo que haya en el árbol, WIP sin commitear incluido** (tarea 433): al arrancar lo loguea y lo avisa en la barra de estado, y cada opinión de Claude guarda el commit y la marca de WIP. Se trabaja en el árbol principal, sin `git worktree` (decisión de Chapa del 2026-11-19), así que **una sesión no le pide a Chapa que reabra la app con WIP en el árbol sin decirlo** (*«hay X sin commitear: si la abrís ahora, corre eso»*). El 2026-11-11 se pidió así y la opinión de MU salió del WIP de la 425.
- **Null-byte padding tras edits grandes.** Las ediciones que achican un archivo pueden dejar nulls al final. Verificar con `read_bytes().count(b'\x00')`.

**Guard MANUAL, y la palabra importa (tarea 98):** `python scripts/check_repo_health.py` chequea
**dos** de las tres trampas de arriba (CRLF en .bat —y en cualquier versionado—, null-bytes). La
tercera, **DB desde Linux, no la chequea nadie: es manual.** Decía que sí, y el chequeo buscaba la DB
entre los archivos staged cuando la DB está gitignoreada: no podía dispararse (tarea 250). Acá decía *"Guard
automático"* y **era falso**: no está en `.pre-commit-config.yaml`, no está en el CI y no lo
llama ningún test. Su único invocador es el **paso 3a de `/ship`**, o sea que depende de que
alguien lo corra. Un adjetivo equivocado en una skill que se lee cada sesión no es cosmético:
manda activamente a **no** verificar.

**Lo mismo vale para el guard del backlog.** `python scripts/check_backlog_integrity.py --staged`
es la mitad de la tarea 66 que **necesita el diff** —frena un commit que le saque más de 60
líneas netas a `docs/BACKLOG.md`, o que escriba una repriorización omitiendo una tarea abierta
(tarea 195)— y también vive sólo en el paso 3a de `/ship`. Estuvo
declarada en `.pre-commit-config.yaml` desde el 2026-09-01 sin correr **ni una vez**, porque
en este repo **no hay ningún hook de git instalado** (tarea 97). La otra mitad (secciones,
punteros, tareas abiertas contra la cola) sí corre sola, en la suite.

**Regla que sale de las dos:** en este proyecto **un guard declarado no es un guard cableado**.
Antes de escribir que algo "corre automáticamente", verificá quién lo llama.

## Arquitectura del motor (5+ gates)

Núcleo de decisiones en `paper_trading/engine.py`, función `run_scan`. **Cuenta activa: "Sim Segundo" (id=2)** — `auto`, `equal_weight`, `max_positions=10`. La **cuenta 1 ("Sim Principal") está CERRADA** (pausada desde 2026-07-01, dada por cerrada por Chapa el 2026-09-13; en la DB sigue `is_active=0`, último scan 2026-07-01): docs viejos la llaman "la cuenta activa" — confirmar contra `paper_accounts.is_active` antes de sacar conclusiones de comportamiento vivo. Config de modelo viva: `hmm_enabled`/`stacking_enabled` **OFF**, XGBoost y vol_overlay **ON** — pero eso lo dice `~/.finanzias/settings.json`, **no un mecanismo**: «kill_only» es sólo el nombre de esa config, nada la fuerza, y el código lee hmm/stacking con `default=True` (tarea 181). Lo que el repo declara es `HARNESS_MODEL_TOGGLES`, que los productores de artefactos fijan en memoria.

Gates en orden (ver comentarios en `engine.py`):
- **Gate 1** — market hours. **Apagado en vivo a propósito** (`paper_enforce_market_hours=False`, tarea 292): sin eso el cron de las 16:05 ET no llenaría nunca; el scan llena también fuera de sesión, al último cierre.
- **Gate 2** — min holding period (bloquea SELLs prematuros).
- **Gate 2b** — histéresis por score (T6.4): SELLs de señal esperan 3 días hábiles salvo score < 0.25.
- **Gate 2c** — exit-veto por catalyst (T-CAT-4). **DEFAULT OFF.**
- **Gate 3** — anti-flap (bloquea BUY justo tras un SELL del mismo ticker).
- **Gate 3b** — ADV liquidity cap (T10): trimea BUYs con notional > cap×ADV$.
- **Gate 4** — minimum trade size.
- **Gate 5 / 5b** — anti-whipsaw / anti-churn por frecuencia (T6.5).
- **Gate 6** — earnings blackout (bloquea BUYs y SELLs de señal cerca de earnings).

`approve_order` re-aplica Gates 1 y 6 a órdenes viejas. `reconcile_account` barre órdenes en limbo.

Módulos clave: `paper_trading/{engine,gates,account,strategies,costs,models}.py`, `analysis/` (technical, metrics_panel, leads, impact_score, surprise_score), `data/{yahoo_finance,news_sources}.py`, `ui/` (PyQt6), `database/models.py` (SQLite con WAL + busy_timeout).

## Migraciones

Esquema único vía **alembic** (no `_migrate()` manual). `init_db` corre `_alembic_sync`. Ver `docs/schema_management.md`.

## Backlog y roadmap

**Tareas operativas (qué sigue):** `docs/BACKLOG.md` — leerlo al empezar, y correr `python scripts/check_ci.py --ultimo`: si el último run de `main` está rojo, eso va primero (regla 7 de `CLAUDE.md`; el paso faltaba acá, tarea 501); mover lo cerrado a *Hecho reciente* con el hash del commit (el registro se escribe antes del done; el hash, con el CI en verde, en un commit aparte — ver *Regla de oro*; con el CI en *no se sabe*, igual, rotulado *«CI sin verificar»*, tarea 431); *En curso* máximo 1.

**Estratégico (el por qué):** `docs/roadmap_v3_2026-06-09.md`. Auditorías: `docs/ops_logic_audit_2026-06-17.md`, `docs/trade_decision_audit_2026-06-09.md`.
