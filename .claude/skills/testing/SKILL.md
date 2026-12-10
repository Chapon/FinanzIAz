---
name: testing
description: Cómo escribir y correr tests en FinanzIAs — fixtures de conftest, mockeo de yfinance, DB en memoria, markers. Usar al agregar o modificar tests, o cuando un test falla por tocar red/DB real o por estado filtrado de settings.
---

# Testing — FinanzIAs

Suite con pytest. Comando canónico (ver `finanzias-conventions`):
```
python -m pytest tests/ -ra -m "not network" --tb=short
```
**La suite sola NO define "done"** — son cuatro comandos, y esa distinción costó plata de
atención **dos veces**: ver *Antes de declarar "done"*, abajo. El cuarto
(`scripts/run_suite_sin_estado_vivo.py`) corre esta misma suite con `HOME`/`USERPROFILE` en un
directorio vacío, o sea sin `~/.finanzias/settings.json`: es el que caza un test que lea estado
vivo de la máquina y por lo tanto pase acá y falle en el CI (tarea 176).
Config en `pyproject.toml`: `testpaths=["tests"]`, `python_files=["test_*.py"]`, `addopts="-ra --strict-markers"`. **`--strict-markers`** = un marker no declarado hace fallar la corrida; declarar markers nuevos en `pyproject.toml`.

## Reglas de oro

1. **Nunca tocar la red** — y desde la tarea 209 **no es una regla de buena conducta, es un corte**: el autouse `_cortafuegos_de_red` hace fallar con `RedBloqueadaEnLaSuite` cualquier test sin `@pytest.mark.network` que intente salir. Si te topás con él, la respuesta casi siempre es mockear la fuente, no marcar el test.
2. **Nunca tocar `finanzias.db` real.** Usar la DB en memoria del fixture.
3. **Determinismo.** Nada de `datetime.now()` sin control ni random sin seed. Usar `ohlcv_factory` (tiene seed).
4. **Portable: el test corre en Windows Y en el Linux del CI** (tarea 300). Las rutas se arman con `Path` (`str(Path(_REPO.anchor, "x", "a.py"))`, que da la forma nativa en cada plataforma), nunca como `r"C:\…"`: en Linux `\` no separa y el test rompe **sólo** en el CI. Así quedó rojo 19 corridas mientras 17 tareas se cerraban en verde. Si el caso necesita la forma de Windows en cualquier plataforma, usá `PureWindowsPath` y compará contra ella. `tests/test_sin_rutas_de_windows_t300.py` caza la ruta literal en la suite de Windows; el resto de lo que sólo rompe en Linux (mayúsculas en nombres de archivo, permisos, locale) lo ve únicamente el CI, y por eso la tarea se cierra con `scripts/check_ci.py --esperar` en verde (regla 7 de `CLAUDE.md`).

## Fixtures disponibles (`tests/conftest.py`)

- **`test_db`** — reapunta `database.models.ENGINE`/`SessionLocal` a SQLite `:memory:` y crea todas las tablas (incluye las de `paper_trading.models`). Úsalo en cualquier test que toque la DB:
  ```python
  def test_algo(test_db):
      with session_scope() as s:
          ...
  ```
- **`db_archivo`** (tareas 237/238, en `tests/lock_real.py`, cargado como plugin) — la DB de la app sobre un **archivo** en WAL con timeout de 0,5 s, para testear contra el **write lock real** de SQLite, que en `:memory:` no existe. Va con `FetchQueEscribeElCache`, un fetch falso que escribe `price_cache` por su propia conexión y registra cada `database is locked`. Usalo cuando el código pida red con una sesión abierta: si la sesión ya escribió, el cache del fetch espera a su propio llamador. `tests/test_fetch_fuera_de_la_sesion_t238.py` barre por AST que ningún fetch quede adentro de un `with session_scope()` sin declararse ahí con su test.
- **`mock_yfinance`** — parchea `data.yahoo_finance.yf` con un `MagicMock` y lo devuelve para configurar returns:
  ```python
  def test_precio(mock_yfinance):
      mock_yfinance.Ticker.return_value.fast_info.last_price = 150.0
  ```
- **`ohlcv_factory`** — genera un DataFrame OHLCV determinístico (random-walk con seed):
  ```python
  def test_indicador(ohlcv_factory):
      df = ohlcv_factory(rows=300, start_price=100, seed=42)
  ```
- **`_disable_settings_persistence`** (autouse) — redirige `settings.json` a un tmp por test y recarga el singleton `settings`, así cada test arranca con defaults limpios y no filtra config del host. No hace falta pedirlo; ya corre solo.
- **`_cortafuegos_de_red`** (autouse, tarea 209) — corta la red en todo test sin `@pytest.mark.network`. Parchea `socket.socket.connect`/`connect_ex` (el camino de `requests`/`urllib3`/`http.client`: Finnhub, EDGAR) **y** `curl_cffi.Curl.perform` (el de yfinance 1.x, que **no** pasa por el módulo `socket` — por eso hacen falta los dos). Loopback pasa, así que un servidor local en un test sigue andando. **Y desde la tarea 211 cubre también los subprocesos**: el parche en memoria no se hereda, así que el hijo lo arma solo con `FINANZIAS_BLOQUEAR_RED` + el `sitecustomize.py` de `tests/_cortafuegos` — el mismo camino que la 108 usó para la DB. El marcador `network` exime a las dos mitades (el fixture le borra la variable al hijo). **La implementación vive en `tests/_cortafuegos/cortafuegos_red.py` y es UNA sola**: padre e hijo llaman a la misma `instalar()`, y un test lo fija por identidad — dos copias del mismo corte divergen, que es lo que pasó en la 207.

- **`_aislar_el_cache_de_parquet`** (autouse, tarea 495) — apunta `FINANZIAS_PARQUET_DIR` a un directorio vacío del `tmp_path` de cada test, así nadie lee el `data/parquet/` de la máquina (lleno acá, inexistente en el CI: un test de Home con EMBJ y NVDA pasó los cuatro comandos y cayó en el CI). Va por variable de entorno, así que los hijos la heredan, y un `set_parquet_dir(tmp_path)` propio sigue ganando. Si un test necesita cierres, **los fabrica** (`parquet_cache.write` en su directorio, o un `monkeypatch` de `cierres_del_cache`). El escape es `@pytest.mark.cache_vivo`, sólo para los que miden el cohorte real a propósito y se saltean sin él.

- **`tests._diagnostico_unraisable`** (plugin, tarea 411) — una excepción *unraisable* (la de un `__del__`, un callback de `weakref` o un finalizador durante el GC) **da rojo**: `pyproject.toml` convierte `PytestUnraisableExceptionWarning` en error. La línea `UNRAISABLE (tarea 411): <test> [fase] | exc … | objeto … | pila N de M` de la sección *Captured stderr* dice qué objeto, en qué test y a qué profundidad. Dos lecturas: **(a)** una excepción propia del objeto (un `__del__` roto, algo que el test dejó abierto): arreglá ese objeto; **(b)** `exc RecursionError` con la `pila` pegada al límite: el objeto es inocente y **el test en curso** está recursando hasta el borde sin enterarse — así fue la 411, un `side_effect` que volvía a llamar al `get` que él mismo parcheaba. Al parchear un método con un `side_effect` que delega, guardá el original **antes** del `patch`. No lo silencies.

## Markers

- `network` — tests que pegan a Yahoo de verdad. Se **saltean** en la corrida normal (`-m "not network"`). Marcarlos: `@pytest.mark.network`. Desde la tarea 209 el marcador es además **lo único que exime del cortafuegos**: sin él, el test no llega a la red aunque nadie lo saltee.
- `slow` — tests lentos; deseleccionar con `-m "not slow"`.
- `cache_vivo` — el test lee **a propósito** el cache de parquet de la máquina y se saltea sin él (la 145, la 156, la 184, la 190). Sin el marcador, `_aislar_el_cache_de_parquet` lo apunta a un directorio vacío (tarea 495). No es para tapar un test que necesita cierres: ése los fabrica.
- Cualquier marker nuevo va declarado en `pyproject.toml` (por `--strict-markers`).

## Convención de escritura

- Un archivo `tests/test_<modulo>.py` por módulo (ej. `tests/test_leads.py`, `tests/test_valuation.py`).
- Funciones puras → tests puros sin fixtures. Lógica que toca DB → `test_db`. Lógica que toca yfinance → `mock_yfinance` (o un `MagicMock` propio).
- Si un test necesita red de verdad, marcalo `@pytest.mark.network` (no corre en la suite estándar) — no lo dejes pegando a Yahoo en un unit test.

## Antes de declarar "done"

Son **cuatro** comandos, todos en **Windows** con el **`.venv` del repo** (`.venv\Scripts\python.exe`; tarea 401 — antes era la Anaconda), y los cuatro tienen que pasar:

```
python -m pytest tests/ -ra -m "not network" --tb=short
python -m ruff check .
python -m ruff format --check .
python scripts/run_suite_sin_estado_vivo.py
```

Reportar el conteo (`NNN passed, M skipped`) en el cuerpo del commit (ver skill `git-workflow`).

**Y después del push, el CI (regla 7 de `CLAUDE.md`, tarea 300):** `python scripts/check_ci.py --esperar`. Los cuatro comandos son el done **antes** del commit; la tarea se **cierra** con el CI del commit pusheado en verde, leído y no supuesto.

**Por qué ruff está acá y no sólo en el CI (tarea 106).** Hasta el 2026-09-03 el done era la
suite sola. El 2026-09-02 el job `lint` del CI quedó en **rojo** —15 errores de ruff y 18
archivos sin formatear, introducidos por los tests y el cableado de las tareas 74, 76, 81, 83,
85, 86 y 92— y **trece tareas se cerraron declarando "suite verde"** sin que nadie se enterara.
No estaban mintiendo: la suite **estaba** verde. El criterio era el que estaba incompleto, y el
único lugar donde ruff corría era un CI que nadie lee. Es el mismo diagnóstico de la tarea 65
(*"el pipeline nunca estuvo en verde, así que no avisa de nada"*), cuatro días después de
cerrarla.

Si ruff falla: `ruff check --fix .` y `ruff format .`, **revisando el diff** — no es
auto-aceptar. El procedimiento y el pin de versión están en `requirements-dev.txt:16`.

**Por qué el cuarto comando está acá, que es el mismo defecto otra vez (tarea 176).** El
2026-09-09 el job `pytest` quedó rojo **en el mismo commit que shipeó el guard de la tarea
130**, y **36 tareas** se cerraron declarando *«suite Windows verde»* — que era **verdad**. 35
corridas en rojo, y lo reportó Chapa, no el proceso. La causa: el test de mutación de ese guard
leía `~/.finanzias/settings.json` para armar su línea base, y **en la máquina de Chapa ese
archivo existe**; en el CI no, así que la base caía al default del schema y la mutación quedaba
en no-op. O sea: un defecto que los tres comandos **no podían ver por diseño**, porque los tres
corren en una máquina con estado.

`scripts/run_suite_sin_estado_vivo.py` corre esta misma suite con `HOME` y `USERPROFILE`
apuntando a un directorio **vacío** — las dos variables, porque en Windows `Path.home()`
resuelve por `USERPROFILE` y setear sólo `HOME` no aísla nada. El script se **niega a reportar**
(exit 2) si el aislamiento no funcionó, en vez de dar un verde falso.

Dos cosas prácticas al leer su salida:

* Su conteo difiere del primero en **1 skip**, y eso es correcto: el test que compara los
  espejos contra el settings vivo se saltea cuando no hay con qué comparar.
* **No cubre** lo que sólo rompe en Linux de verdad (separadores de path, permisos, locale,
  `case` del filesystem). Eso lo sigue viendo únicamente el CI. Cubre la clase *«estado vivo de
  la máquina»*, que es la que mordió.

Para reproducir un caso puntual sin correr la suite entera, acepta argumentos de pytest:
`python scripts/run_suite_sin_estado_vivo.py tests/test_x.py -q`.

**Corolario al escribir tests:** si un test necesita leer estado vivo de la máquina —y a veces
es legítimo, como el guard de los espejos de la 130— tiene que **saltearse** cuando no está, no
degradar a otra cosa. Degradar en silencio es lo que produjo las 35 corridas.
