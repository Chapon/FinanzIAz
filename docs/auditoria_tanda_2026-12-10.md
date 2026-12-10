# Auditoría — tanda de las 12 áreas, 2026-12-10

**Tarea 491.** Pedido de Chapa (2026-12-04, *«Tanda completa»*). Ventana: desde la tanda anterior —la **429**, `docs/auditoria_tanda_2026-11-16.md`, cierre `f33fdc4` (2026-11-19)— hasta `HEAD` = `af34776` (2026-12-10) y el estado vivo del 2026-12-10. READ-ONLY: no se tocó código, config, esquema, tests ni la DB.

## 0. Kill-criteria — congelados 2026-12-10 12:45 (UTC−3), los doce juntos, antes de abrir los archivos de ningún área

### 0.1 Lo que se vio ANTES de congelar

Lo vieron el arranque de la tarea y las tres tareas que esta sesión cerró antes (492, 495, 493), no el barrido. Se declara para que no se lea como hallazgo de un área ni calibre su criterio:

- **CI.** `dbc4573` (la 493) VERDE; `af34776` (su hash), en curso al congelar. El rojo de `95a367f` (la 492) ya tiene su tarea cerrada (la 495).
- **Ventana de código:** `f33fdc4..af34776`, 154 commits, 309 archivos. Tareas cerradas en ella: 395, 397, 398, 408, 410, 414, 415, 420, 421, 425–427, 430–443, 445, 446, 448–450, 452–459, 461–466, 468–479, 481–490, 492, 493 y 495.
- **La app** está abierta desde las 09:48 de hoy, relanzada con el `.venv` (la 432), con código anterior a la 492.
- **Lo que esta sesión ya sabe y tiene tarea:** EMBJ mal en «Mis Acciones» (494), las comisiones negativas del CSV (327), el histórico sin ajustar por split (493, cerrada).
- **Árbol:** limpio salvo este informe y el registro de la 491. *En curso*: vacío al abrirla. Backlog: 495 encabezados `### N.`.

### 0.2 Reglas comunes a las doce áreas

- **READ-ONLY.** La DB se copia (con `-wal` y `-shm`) al scratchpad y se abre con `mode=ro`; las mutaciones de guards van sobre copias en el scratchpad, nunca sobre el repo.
- **El alcance se escribe como lista.** Toda exclusión lleva su motivo, y **las exclusiones de la 429 se releen y su motivo se re-verifica** (su §7 difería tres cosas a la 437: se verifica qué hizo la 437 con cada una). Lo diferido por esta corrida entra al backlog como tarea.
- Cada hallazgo con evidencia reproducible, severidad y confianza por separado, y el *¿Por qué no antes?*. Antes de publicar, `grep` del tema en el backlog: si hay tarea o decisión, lo accionable es reabrirla con el dato nuevo, no proponerla de nuevo.
- HIGH y CRITICAL pasan por el `verificador` con mandato de refutar, con el instrumento al principio del pedido.
- Los montos, `US$ 4.800` (la 437).

### 0.3 Por área

**A. `claims`**
- *Se mira:* `CLAUDE.md` entero; las skills de `.claude/skills/` y los comandos de `.claude/commands/` tocados en la ventana, y los procesos declarados en más de un lugar —el cierre de una tarea con el *«no se sabe»* del CI (431), el done, el arranque de sesión, el pedido de reabrir la app (432, 433)— comparados **lugar contra lugar**; el header del backlog (config viva, cuentas) contra `paper_accounts`; las frases que corrigieron las tareas cerradas en la ventana (408, 431, 459, 468, 470) **buscadas con grep en todo el repo**.
- *Afuera:* los docs de análisis fechados (describen su momento) y la memoria del asistente.
- *Limpio:* (→) ninguna afirmación vigente de esos lugares contradice el código, la DB o la práctica de hoy; (←) ningún proceso o perilla nueva de la ventana falta del lugar que promete documentarla (`SETTINGS_REFERENCE.md` para las perillas, `DB_SCHEMA.md` para las tablas y columnas nuevas).

**B. `muestra`**
- *Se mira:* (1) las comparaciones por cantidad del código nuevo o tocado en la ventana que decidan *«esto ya está»* o *«ésta es la muestra»*; (2) las operaciones que movieron la muestra en la ventana —la relectura por costo (468, 469), la caja con interés (470, 487, 488), la tajada (464, 466), el cohorte sin dueño (463), los precios después del dividendo (482)— y los veredictos que quedaron sin re-verificar, cruzados **por contenido**.
- *Afuera:* el código que no se tocó en la ventana (c-alcance).
- *Limpio:* (→) ningún chequeo por cantidad nuevo es ciego a la ventana o a la población; (←) toda operación que movió la muestra tiene su re-verificación, o una tarea que la pide.

**C. `desvios`**
- *Se mira:* la config viva (`~/.finanzias/settings.json`, la cuenta 2) contra el harness (`analysis/harness_config.py`, `deviations_keyed()`); el diff de motor, harness y settings de la ventana; cada texto de `deviations()` contra el valor vivo de **cada** perilla que gobierna; las frecuencias contra `paper_equity_snapshots`; el marco de cada magnitud cambiada en la ventana (la 459, la 468), política de salida incluida; las clasificaciones *NO_MODELABLE*.
- *Afuera:* volver a correr los runners.
- *Limpio:* (→) todo texto declarado coincide con el valor vivo y con el registro de lo que corrió; (←) ninguna diferencia viva motor↔harness sin su clave en `deviations_keyed()`.

**D. `guards`**
- *Se mira:* **primero el resultado del CI** —`check_ci.py --ultimo`, la lista de runs de `main` de la ventana, los rojos y cuántas tareas se cerraron en el medio— con el sha contra `origin/main`; después el diff de `.github/workflows/`; después los guards nuevos o tocados en la ventana —el del cierre sin verificar (431), `check_ci` (430, 484), el de la 435, el de `$`+dígito (437), el del relanzado (432), la marca de WIP (433), el vigía (489, 490), el de scripts como librería (462, 483, 486)— con **mutación en el sentido del falso positivo** sobre una copia en al menos cuatro; los `except` nuevos en caminos de fondo; los puntos ciegos que declaran los docstrings de los guards nuevos.
- *Afuera:* los guards que no se tocaron en la ventana, salvo el CI.
- *Limpio:* (→) el CI corre, su veredicto es del `HEAD` y los rojos de la ventana tienen su tarea, y ningún guard mutado pasa en verde con la declaración contraria; (←) ningún punto ciego declarado sin tarea.

**E. `estado`**
- *Se mira:* cada store regenerable —`data/parquet/`, `data/pit_signals/`, los artefactos del cohorte (la 463), `data/fundamentals_pit/`, los almacenes de EDGAR, `earnings_cache`, `price_cache` y su cinta, `surprise_profiles`, el consenso, `harvest_estado.json`, las opiniones de Claude— con quién lo regenera, cada cuánto, y su frescura contra la de sus pares; cada operación manual periódica que dejó una tarea cerrada, con su última ejecución.
- *Afuera:* los backups (van en H).
- *Limpio:* (→) cada store tiene dueño y está fresco respecto de sus pares; (←) ninguna operación manual periódica vencida sin quien la dispare.

**F. `pantalla`**
- *Se mira:* los números nuevos o cambiados en la ventana —la curva de Home y de Paper (474, 475, 476), la nota del interés de la caja (470), el aviso de split (492), la cartera con un ticker que no cotiza (450), la señal general (448), la posición en la opinión (421), el uso de Noticias (415)— y la selección por defecto de cuenta; cada número trazado hasta su función, tabla y columna, y recalculado a mano desde la DB en solo lectura; las curvas con compras en fechas distintas.
- *Afuera:* estética y layout; abrir la GUI (se traza por código y DB).
- *Limpio:* (→) cada número mirado es lo que dice su rótulo, y un vacío se muestra como vacío; (←) ningún número nuevo sin rótulo de vigencia cuando su fuente puede estar vieja.

**G. `cuentas`**
- *Se mira:* el cuadre al centavo de las cuentas 1 y 2 (caja y acciones por ticker); las reglas en la ventana (`max_positions`, caja ≥ 0, ninguna orden en la cuenta 1); los dividendos que **debieron** registrarse según la propia función del motor, contra los registrados; la cartera real (`positions` contra `transactions`, `avg_buy_price`, la fecha de cada transacción contra el rango de precios de ese día, el cruce paper→real) y los splits que atravesó (la 492).
- *Afuera:* si las decisiones fueron buenas; EMBJ y las comisiones negativas (494 y 327, ya en la cola).
- *Limpio:* (→) todo cuadra y ninguna regla se violó; (←) ningún flujo que debió registrarse falta.

**H. `operacion`**
- *Se mira:* el log desde donde cortó la 429 (`2026-11-11 18:42:59`) hasta hoy, agrupado por mensaje normalizado; cada job por día hábil (con `paper_equity_snapshots` como vara del scan); Slack (los disparadores contra las líneas `Slack notify: enviado` de la 437); los backups (se toman, rotan, y se **restauran**: prueba sobre una copia); alembic; y la nube, con las cinco preguntas de la skill.
- *Afuera:* lo que pida credenciales que esta máquina no tenga (se dice cuál, y si no se puede leer, **eso** es el hallazgo).
- *Limpio:* (→) ningún mensaje repetido sin tope, todo job corrió cada día hábil con la app abierta, el backup se restaura, la nube se lee; (←) todo lo que debió avisar, avisó.

**I. `datos`**
- *Se mira:* lo que la opinión de Claude recibe desde la ventana —sector (420), posición real (421), volumen (425), resumen de noticias (426), deuda y acciones (440), caja/capex/FCF (441), pares (446), faltantes (449), cierre anterior (454)— para una muestra de tickers, cada bloque contra su fuente y entre fuentes; la distribución de la clasificación de noticias de la ventana; la cobertura por ticker del universo vivo y de la cartera real (la 445).
- *Afuera:* si el dato predice algo; pedirle a la SEC con el `User-Agent` de Chapa (la 447, sin permiso).
- *Limpio:* (→) en la muestra, cada bloque dice lo que dice su rótulo; (←) ningún ticker del universo vivo o de la cartera real se queda sin un dato sin que se avise.

**J. `rendimiento`**
- *Se mira:* la duración de cada scan contra su intervalo, y los `database is locked`, del log de la ventana; `EXPLAIN QUERY PLAN` de las consultas nuevas de la ventana en el camino caliente; el techo de tiempo de los jobs y llamadas nuevos (clasificar a demanda, 427; Finnhub, 455; el worker de splits, 492; la nueva consulta de splits en la descarga, 493).
- *Afuera:* optimizar lo que no cambia conducta.
- *Limpio:* (→) ningún scan más largo que su intervalo, ningún lock, ninguna consulta nueva con `SCAN` sobre una tabla que crece en el camino caliente; (←) todo job o llamada nuevo tiene techo.

**K. `dependencias`**
- *Se mira:* cada import de terceros nuevo en la ventana (opcionales y locales incluidos) contra los `requirements*`; `requirements.txt`, `requirements-dev.txt` y `requirements.lock` **enteros** contra el `.venv`, versión por versión; `pip-audit -r requirements.lock`; el motivo de cada pin; las dependencias que no son de Python; el intérprete con que corrió la app en cada arranque de la ventana (la 432).
- *Afuera:* actualizar.
- *Limpio:* (→) todo import está declarado, lo instalado es el lock, y no hay vulnerabilidades sin aceptar; (←) toda dependencia que corre está declarada en algún lado.

**L. `logs`**
- *Se mira:* el censo de cada firma WARNING+ y traceback de la ventana de H, separada por origen (`[proceso: …]`); cada firma clasificada como *conocida* (con su tarea y su **tasa**), *explicada* o *desconocida*; las firmas que debieron desaparecer tras el cierre de su tarea en la ventana (432, 489, 490, 397, 414, 439); lo que no pasa por el logger.
- *Afuera:* los INFO, salvo que delaten una falla.
- *Limpio:* (→) ninguna firma sin clasificar; (←) ninguna *conocida* por encima de la tasa que midió su cierre.

---

# Corrida

**Estado al empezar.** `check_ci.py --ultimo`: `dbc4573` (la 493) VERDE. El de `af34776` (su hash) dio *no se sabe* (HTTP 502 de la API) y se releyó al cierre con `--sha af34776`: **VERDE** (15:43:36Z), y es `origin/main`. Árbol: este informe y el registro de la 491.

**Instrumentos.**
- **DB.** Una copia de `finanzias.db`, con su `-wal` y su `-shm`, tomada al scratchpad a las 12:45 y abierta con `mode=ro` (alembic `0022`). Lo que corrió con funciones del repo leyó una segunda copia, por `FINANZIAS_DB_PATH`: `equity_diaria_marcada`, `interes_de_la_caja`, `get_equity_curve`, `resumen_home`, `splits_sin_registrar` y `tramos_sin_scan`.
- **Log.** `~/.finanzias/finanzias.log` desde `2026-11-11 18:42:59` hasta `2026-12-10 12:34:43`: 2.840 líneas con fecha.
- **Mutaciones.** Fueron cuatro, en el árbol. Antes de cada una se copió el archivo, se aseveró que el patrón aparecía una sola vez, y después se restauró desde la copia y se verificó con `cmp`. Ninguna quedó en `git status`.
- **Red.** La API pública de Actions (los runs de la ventana), Yahoo para los splits de EMBJ, NVDA y META (lo mismo que hace la app) y `pip-audit` (PyPI y OSV, la base pública de vulnerabilidades). Nada a la SEC.

## 1. Hallazgos

Ocho: dos MEDIUM y seis LOW. Ninguno HIGH ni CRITICAL.

### [A-2] La tira de configuración de Paper dice «Commission: 0.10%», y la cuenta paga 0,013%
Severidad: MEDIUM · Confianza: ALTA · Categoría: claims caducados (en pantalla)
Ubicación: `ui/paper_tab.py:862-863` (`_refresh_config_strip`); `paper_trading/engine.py:2315-2325`
Evidencia:
- La tira arma `f"Commission: <b>{acct.commission * 100:.2f}%</b>"` y el `Slippage` desde `paper_accounts`. En la cuenta 2, `commission = 0.001` y `slippage = 0.0005`.
- Con `ibkr_commission_plan = "tiered"` (`~/.finanzias/settings.json`), `_execute_trade` no cobra ese campo: cobra `get_active_commission_model()`, que es IBKR Pro Tiered, por acción.
- Lo que pagó la cuenta 2, `Σ commission_paid / Σ fill_price·fill_shares`: 154,32 / 1.166.577,55 = **0,0132%** sobre los 256 fills, y 0,0147% sobre los 41 de la ventana. El rótulo dice 7,6 veces más.
- El slippage, en cambio, se aplica como dice: `fill_price = current_price × (1 + acct.slippage)`, `engine.py:2254`.

Razonamiento: es la frase que la 468 corrigió en el harness —`CostModel()` de 0,10% + 0,05%, *«espejo de la cuenta viva»*—, que sigue viva en la pantalla de la cuenta: 0,10 y 0,05 son exactamente los dos campos de la tira. La misma pestaña ya usa el plan activo para la comisión estimada de cada orden y de cada posición (`paper_tab.py:1046` y `:1468`). La tira no.
Impacto: quien lee la tira cree que la cuenta paga 0,15% por lado entre comisión y slippage. Es el supuesto que, según la 468, multiplicaba por 2,4 los costos del harness. Es display-only.
Verificación (fase propia):
- El campo **no** es letra muerta: reserva el 0,10% del presupuesto de cada compra (`engine.py:2255`) y estima lo que deja una venta (`strategies.py:529`). El hallazgo se angosta a esto: el rótulo lo presenta como la comisión cobrada, y no lo es.
- Ninguna tarea ni decisión lo trata: `grep` de `config_label`, `acct.commission` y la tira en el backlog y en los informes.

¿Por qué no antes? (b) FUERA DE ALCANCE: el área F de las tandas anteriores miraba sólo los números nuevos de su ventana, y la tira es de mayo (`e2d7e93`). La 468 corrigió el harness, pero no buscó la frase en la UI.
Acción: que la tira diga el plan activo y la tasa efectiva (*«Comisión: IBKR Pro Tiered, ≈0,013% efectivo»*), y que el campo legacy se rotule como lo que hace (la reserva del presupuesto) o se muestre sólo con el plan `legacy`.

### [B-1] La opinión de MARA compara su retorno «20d» con el del bitcoin a 20 días corridos
Severidad: MEDIUM · Confianza: ALTA · Categoría: chequeo por cantidad, ciego al calendario
Ubicación: `analysis/opinion_claude.py:1264-1271` (`_retornos`) y `:1259` (`REFERENCIA_A_MANO`, de la 446)
Evidencia:
- `_retornos` toma `serie[-6]` y `serie[-21]`, o sea 5 y 20 **filas**.
- La referencia a mano de MARA es `BTC-USD`, que cotiza los siete días. En el cache (`BTC_USD__2y__1d.parquet`, que tiene los fines de semana), la fila −21 de una serie que termina el 2026-11-20 es el **2026-10-31**: 20 días corridos.
- La fila −21 de MARA, en una serie que termina el 2026-12-09, es el **2026-11-10**: 29 días corridos.
- Los dos retornos salen rotulados `"5d"` y `"20d"`, con la fecha `al` del final pero sin la del arranque.

Razonamiento: la 446 sumó la referencia para que Claude separe lo que le pasa a MARA de lo que le pasa al bitcoin. Si compara un «20d» de 29 días contra uno de 20, le atribuye a la empresa lo que es diferencia de ventana. En «5d» pasa lo mismo: 7 días contra 5.
Impacto: la próxima opinión de MARA —la cartera real tiene 138 acciones— va a recibir dos retornos de ventanas distintas con el mismo rótulo. Es display-only. Ninguna opinión lo usó todavía: la única de MARA es del 2026-11-20, anterior a la 446.
Verificación (fase propia):
- El camino de la app pide la referencia con `_resolve_history_period()`, que da `2y`: es el frame que se midió.
- `bloque_pares` no realinea los calendarios.
- Los pares de MARA (RIOT, CLSK, CIFR, HUT), el ETF del sector y los índices cotizan en NYSE o Nasdaq. El defecto es sólo de la referencia.

¿Por qué no antes? (a) NO EXISTÍA: la 446 es de la ventana.
Acción: calcular los retornos por fecha (el cierre en o antes del día que está N ruedas del ticker antes de `al`), o usar las ruedas del ticker como calendario de la referencia. Con un test sobre una serie de siete días por semana.

### [J-1] Una opinión pedida durante el harvest diario no guarda sus noticias (`database is locked`), y le dice a Claude que fue la red
Severidad: LOW · Confianza: ALTA en el hecho, MEDIA en el mecanismo · Categoría: rendimiento
Ubicación: `analysis/opinion_claude.py` (las noticias a demanda de la 442) → `data/guardar_recolectado.py:148`
Evidencia, del log del 2026-12-09:
- `14:54:50 USO opinión de Claude: pedida para AV`.
- `14:55:23 [ERROR] analysis.opinion_claude: Noticias de AV a demanda: falló`, con traceback hasta `guardar_recolectado.py:148` y `sqlite3.OperationalError: database is locked`. Son 33 s después del pedido, y el `busy_timeout` es de 30 s (`database/models.py:92`).
- El harvest diario corrió de 14:48:22 a 14:59:50 (+4.661 noticias).
- La opinión guardó `cobertura_noticias.bajadas_al_pedir = null`, con la nota *«al pedir la opinión no se pudieron bajar (sin red o sin respuesta de las fuentes)»*.

Razonamiento: la fase 2 del harvest commitea un ticker tras otro sin pausa, y otro escritor que espera el lock no lo consigue (inanición de escritor). La confianza en el mecanismo es MEDIA porque el log no dice cuántas veces se soltó el lock en esos 30 s. Lo que sí está demostrado es que la nota le atribuye a la red lo que fue un lock.
Impacto: una opinión pedida en los ~10 minutos de la fase 2 sale sin las noticias que acababa de bajar, y Claude lee una causa falsa. Esta vez no faltó nada: AV es un ETF sin noticias en la ventana.
Verificación: los `database is locked` que ya tiene el backlog son de la 234 (el precio), la 237, la 482 y el `earnings_cache`. Ninguno es de las noticias a demanda.
¿Por qué no antes? (a) NO EXISTÍA: las noticias a demanda son de la 442.
Acción: que la nota distinga el lock de la falta de red (el error lo tiene a mano), y que guardar lo bajado no compita con el harvest: reintentarlo después de la fase 2, o un `busy_timeout` propio con su aviso.

### [D-1] El guard de la 408 verifica que el `.bat` declare el `.venv`, no que lo use
Severidad: LOW · Confianza: ALTA · Categoría: guard que no ve su defecto
Ubicación: `tests/test_bat_harvest_usa_el_venv_t408.py:14-17`
Evidencia: el test pide la línea `set PY=%REPO%\.venv\Scripts\python.exe` y que el archivo no diga *anaconda*. Mutación en el sentido del falso positivo, sobre una copia y con el patrón aseverado una sola vez: `"%PY%" scripts\harvest_catalysts.py` pasa a `python scripts\harvest_catalysts.py`. Resultado: **2 passed**. Se restauró desde la copia (`cmp` igual).
Razonamiento: el `.bat` corre con el intérprete que llamen sus líneas, y el guard mira sólo la variable. Con `python` pelado corre el primero del `PATH`, que en esta máquina incluye el stub de WindowsApps (pasó el 2026-11-23).
Impacto: bajo, porque el `.bat` se corre a mano desde la 240. La forma original del defecto (`set PY=…anaconda3…`) sí la caza.
¿Por qué no antes? (a) NO EXISTÍA: la 408 es de la ventana.
Acción: que el test exija que toda línea que invoque Python lo haga con `"%PY%"`.

### [K-2] filelock 4.2.9, que está en el lock, tiene 30 CVE publicadas, y el audit del CI no mira las dependencias de desarrollo
Severidad: LOW · Confianza: ALTA · Categoría: dependencias
Ubicación: `requirements.lock:31`; `.github/workflows/ci.yml:113-121`
Evidencia:
- `pip-audit -r requirements.lock` (2026-12-10) da *«Found 32 known vulnerabilities in 2 packages»*. Dos son de scikit-learn (PYSEC-2024-110, aceptada por la 284 y la 435). Las otras **30 son de filelock 4.2.9** (CVE-2026-1443xx), con arreglo en 4.2.12 y 4.3.0.
- filelock es de desarrollo: lo piden virtualenv, python-discovery y CacheControl[filecache], que trae pip-audit. Está en el lock desde `3303f28` (2026-11-06).
- El job `audit` del CI instala `requirements.txt -c requirements.lock` y `pip-audit` por separado. Las dependencias de desarrollo del lock no entran en la población que audita.

Razonamiento: la tanda del 16/11 corrió el mismo comando y sólo vio soupsieve, así que las 30 se publicaron después.
Impacto: hoy es bajo: son herramientas de desarrollo en la máquina de Chapa, sin superficie en la app. Lo que pesa es que nada lo iba a avisar. El done no audita, y el CI audita otra población (y su audit es sólo informativo, *advisory*).
¿Por qué no antes? (a) NO EXISTÍA: las CVE son posteriores a la tanda anterior.
Acción: subir filelock en el lock (`scripts/lock_requirements.py`) y decidir si el job `audit` instala también `requirements-dev.txt -c requirements.lock`.

### [A-1] El comentario de `paper_regime_scale_factor` cita la 465 sin la salvedad del orden del vivo
Severidad: LOW · Confianza: ALTA · Categoría: claims caducados (lugar contra lugar)
Ubicación: `config/settings_manager.py:293-300`
Evidencia:
- El comentario dice *«en 2021-08 → 2026-07 el escalado pierde contra la caja (Sharpe 0,46 contra 0,62), y en 2017 → 2021 gana»*.
- `docs/SETTINGS_REFERENCE.md:48` y la acción manual del backlog agregan la salvedad de la 473 (*«Y todo eso es con el orden alfabético de los candidatos: con el del vivo … al revés»*) y la de la caja cobrando (487, 488).
- El comentario no la tiene: `grep 473` en el archivo da 0.

Impacto: bajo. La decisión es de Chapa, y el ítem que él lee está completo.
¿Por qué no antes? (a) NO EXISTÍA: la 473 es de la ventana.
Acción: poner la misma salvedad en el comentario.

### [A-3] La skill `finanzias-conventions` dice «leer el backlog al empezar», pero no «correr `check_ci.py --ultimo`»
Severidad: LOW · Confianza: ALTA · Categoría: claims caducados (lugar contra lugar, en la dirección «lo verdadero no está escrito»)
Ubicación: `.claude/skills/finanzias-conventions/SKILL.md:91`
Evidencia: `CLAUDE.md`, en la regla 7 y en *Backlog*, pide correr `python scripts/check_ci.py --ultimo` al abrir una tarea, y dice que *«si el último run de `main` está rojo, eso va primero»*. La skill, que se usa *«SIEMPRE al empezar cualquier tarea»*, describe el arranque sin ese paso. En `f33fdc4` estaba igual.
Impacto: bajo, porque `CLAUDE.md` siempre está cargado. Pero es el arranque, y falta justo ese paso.
¿Por qué no antes? **(c-metodo)**: la tanda del 16/11 declaró que comparaba el arranque de sesión lugar contra lugar (su §0.3 A), y no lo vio.
Acción: agregar el paso en la skill.

### [K-1] `ui/paper/equity_chart.py` importa `dateutil` sin que esté declarado
Severidad: LOW · Confianza: ALTA · Categoría: dependencias
Ubicación: `ui/paper/equity_chart.py:157` (`from dateutil.tz import tzlocal`, de la 476)
Evidencia: el barrido AST de los imports de terceros (fuera de `tests/`) contra `requirements.txt` encuentra un solo import nuevo de la ventana sin declarar: `dateutil`. Llega como dependencia de pandas 2.3.3 (`python-dateutil>=2.8.2`) y de matplotlib. Los demás sin declarar son anteriores y están explicados en el §4 K.
Impacto: hoy ninguno, porque pandas lo exige. Es la forma de la 212 (algo que se importa y no se declara), sin su costo.
¿Por qué no antes? (a) NO EXISTÍA: la 476 es de la ventana.
Acción: declarar `python-dateutil` con rango y techo en `requirements.txt`, o importarlo dentro de un `try` con `zoneinfo` de respaldo, como hace `_new_york_tz` de `data/yahoo_finance.py`.

## 2. Retirados: instrumentos que dieron un número limpio y falso

- **Cero fills.** `status = 'FILLED'` contó 0, porque la columna está en minúscula (`filled`). Re-medido con `lower(status)`: 91 y 256.
- **Precios de transacción fuera de rango.** Con el frame más viejo de cada ticker (el `10y`, congelado al 09-09), las fechas posteriores quedaban sin barra. Re-medido con los `1y`.
- **100 runs del CI.** La API corta cada página en 100. Con las páginas 2 y 3 son 153 runs.
- **Tracebacks de Slack en la ventana.** Los seis de `slack.py:343/361` salieron de un `grep` sobre el log entero, y son del 09-23 y del 10-13. En la ventana hay cero.
- **Nueve scans con fills «sin envío».** Son anteriores a la 437 (`80a1caf`, 2026-11-23 14:42), que es la que hizo que un envío bueno deje línea. Por diseño de entonces no hay evidencia ni de envío ni de fallo.
- **El interés de la caja, 85,73 contra 87,05.** Mi reconstrucción usaba el día de Buenos Aires, y dos scans de las 03:4xZ caían en otro día. Home usa el día de Nueva York (el de la rueda). Con ese día da 87,05, mes por mes.
- **Ninguna rueda sin scan.** `SPY__max__1d` termina el 2026-10-01: se refresca cada 90 días, a propósito, porque alcanza con que se solape con el `2y`. La pestaña usa `load_benchmark_series`, empalmada hasta el 12-10. Con esa serie son 10 ruedas sin scan.
- **105 frames `1y` viejos.** Terminan el 09-09, pero ningún camino que decide los lee: el scan y la opinión piden `2y` (`paper_history_period`), y la pestaña Análisis los refresca al mirarlos (TTL de 1 h).

## 3. Fase adversarial

Ningún hallazgo quedó en HIGH ni en CRITICAL, así que no se le pidió nada al `verificador`. La refutación de los dos MEDIUM fue **propia, no independiente**, con los ángulos de la skill, empezando por el instrumento:
- **[A-2]** perdió una pata: el campo sí se usa, como reserva del presupuesto. Quedó en *«el rótulo lo presenta como la comisión cobrada»*.
- **[B-1]** se verificó por el camino de la app (período `2y`, sin realineo). Se angostó a la referencia, porque los pares cotizan en el mismo calendario, y a *«la próxima opinión de MARA»*, porque ninguna lo usó todavía.

## 4. Barridos limpios (las dos direcciones)

- **A. claims.**
  - (→) Nada contradice el código, la DB o la práctica de hoy, salvo [A-1] y [A-2]:
    - El cierre con *«no se sabe»* (431) está dicho con la misma frase en `CLAUDE.md`, `/ship`, `git-workflow`, `finanzias-conventions` y el header.
    - El pedido de reabrir la app (432, 433) está en `CLAUDE.md` y en `finanzias-conventions`.
    - El header del backlog coincide con `paper_accounts`. Cuenta 2: `analyze_single`, `auto`, `equal_weight`, 10. Cuenta 1: `manual`, `equal_weight`, 5, `is_active=0`.
    - Las frases corregidas por la 408 (Anaconda, la Pi), la 431 (`signal_weighted`), la 459 (*«0 de 80»* y −0,34 pp como precio) y la 468 (*«espejo de la cuenta viva»*) quedan sólo como historia rotulada.
    - `hmm_enabled` y `stacking_enabled` están en `False`, y hay un solo test con la marca `network`.
  - (←) Falta un solo paso, [A-3]. La tabla y las dos columnas nuevas (0021, 0022) están en `DB_SCHEMA.md`, y en la ventana no entró ninguna perilla nueva.
- **B. muestra.**
  - (→) Los `len()` nuevos son tamaños de presentación (truncar listas, mínimo de puntos), salvo [B-1].
  - (←) Cada operación que movió la muestra tiene su relectura:
    - 468 → 469 (rotación: T170 y 219).
    - 473 (orden: 456, 457, 465 y 458).
    - 487 y 488 (la caja cobrando).
    - 464 → 466 (la tajada).
    - 479, con ocho veredictos releídos con el sanity v2, → 481 → 485.
    - La 219 no se releyó con el orden del vivo, pero por la regla de la 481 —un test de salida se decide en el orden alfabético con el costo del vivo, y el orden del vivo sólo veta— un NO-SHIP no cambia. Es una decisión, no un hallazgo.
    - La 463 (el cohorte congelado) y la 482 (no se reproduce) son decisiones.
- **C. desvíos.**
  - (→) `settings.json` no cambió desde el 2026-09-13 18:51. Los 18 desvíos se leyeron con `HarnessConfig(10, …, 126)`, y cada perilla que citan coincide con el valor vivo:
    - 127 en la watchlist.
    - Target de volatilidad 0,12.
    - Blackout de ±2 días.
    - Whipsaw de 7 días con pérdida mínima 0,0.
    - Churn de 3 ciclos en 10 días.
    - ADV del 5%, inerte.
    - El screen, sólo con la pata fundamental (`min_adv` en 0,0).
    - Stop duro apagado, trailing de 2,0.
    - `enforce_market_hours` en `False`.
    - El plan `tiered` y slippage de 0,0005.
  - (←) El motor en la ventana:
    - La 461 es un refactor con paridad contra el golden de `d8f08be`, que además ve el borde del Gate 5b (§D).
    - La 474 (la curva).
    - La 470: la caja paper no cobra interés, y el harness por default tampoco, así que no hay desvío.
    - En `NO_MODELABLE` cambiaron 4 líneas y no hay ninguna clasificación nueva.
- **D. guards.**
  - (→) CI: 153 runs de `main` en la ventana, 151 en verde. Un rojo, `95a367f` (la 492): lo arregló `e476069` 28 minutos después, antes de cerrar la 492, así que ninguna tarea se cerró sobre él. La 495 aisló la causa para toda la suite. `af34776` está en VERDE y `.github/` no cambió.
  - Las mutaciones que se pusieron en rojo, como debían:
    - El Gate 5b de `<` a `<=`: rojo en la paridad de la 461 (escenario `auto`) y en `test_gates_del_loop_t461`.
    - `if not payload.get("ok")` → `if False` en Slack: rojo en el test de la 437.
    - El reloj del vigía, de vuelta a `time.monotonic` en Windows: rojo en el test de la 489.
  - `check_ci` (430, 484) filtra por `ci.yml`, la rama `main` y `event == push`. El workflow del probe de Yahoo no se confunde.
  - La marca de WIP de la 433 cuenta sólo `.py`, por alcance declarado en la tarea: es una decisión.
  - Los `except` nuevos de la opinión loguean; los del motor que movió la 461 son de telemetría.
  - (←) Los puntos ciegos declarados en la ventana tienen dueño: los scripts que no son runners en la 462 (a propósito), y el consenso del mismo día lo frena el índice único.
- **E. estado.**
  - (→) Los `2y`, que usan el scan y la opinión, están al 12-10 en 126 de 127. WBD sigue al 10-05 por la acción manual de la 369.
  - Lo congelado a propósito (463): el `10y` y las señales PIT, al 09-09.
  - `surprise_profiles` se reconstruyó el 12-04, con 126 perfiles.
  - `historical_reaction.json` lo lee sólo un backtest, a mano (413).
  - `fundamentals_pit` tiene 128 archivos, con disparador manual por decisión de la 394.
  - `harvest_estado.json` es del 12-10 y no está degradado.
  - (←) `price_cache` arranca el 12-03: la cinta se archiva sola.
- **F. pantalla.**
  - (→) El interés de la caja (470) da US$ 87,05 por los dos caminos, mes por mes.
  - La curva de Paper (474) tiene 1.209 de 1.210 snapshots (el filtro del rebote saca uno), y su último punto es el snapshot de las 15:33Z.
  - Las bandas sin scan (475) marcan 10 de 19 ruedas, en tramos de 5 + 2 + 1 + 2, igual por los dos caminos.
  - El aviso de split (492) marca EMBJ (4:1 del 16/11) y no NVDA.
  - La opinión de AV (421) dice que no está en cartera y que la última operación es del 2026-10-07, que es la última transacción de «Mis Acciones».
  - (←) Los números nuevos con fuente que puede quedar vieja lo dicen: la tasa del cache, *«hasta»*.
- **G. cuentas.**
  - (→) Cuenta 1: 91 fills, caja de 4.673,98 igual a la reconstruida, 5 posiciones.
  - Cuenta 2: 256 fills, caja de 15.105,59 igual a la reconstruida, 7 dividendos por US$ 180,77, 10 posiciones.
  - En la ventana, 40 fills de la cuenta 2 y ninguno de la 1.
  - Ninguna violación de `max_positions` desde el 2026-09-02. La caja mínima de los snapshots de la ventana es de 2.665,20.
  - Cartera real: las 12 posiciones cuadran con sus transacciones, y los precios caen dentro del rango de su día (el sábado de MLTX es la 342).
  - (←) `creditos_pendientes` sobre la copia da `[]`: XOM, MPC, PSX y UNH se compraron después de su ex-date.
- **H. operación.**
  - (→) 13 arranques, los 13 relanzados con el `.venv`.
  - El scan corrió todos los días que la app estuvo abierta. Las 10 ruedas sin app son la 196 y la 245.
  - Backups: 7 diarios más uno pre-migración (11-20). `quick_check` da ok en el del 12-10 y en el del 11-27, los dos en alembic 0022. La rotación funciona.
  - (←) Slack: los 15 scans con fills posteriores a la 437 tienen su línea *«enviado»*, y hay 9 alertas de precio enviadas (la última es la de las 5 alertas del 12-10 12:50Z). Ningún fallo de Slack en la ventana.
- **I. datos.**
  - (→) 30.329 noticias en la ventana. La polaridad usa 7 niveles, sin uno que domine; `other` es el 28% de los tipos.
  - Muestra contra la fuente:
    - AV: retornos de 1d, 5d, 20d y 60d (0,0, −1,4, −1,8 y 3,97) y el rango de 52 semanas, recalculados desde su frame.
    - NVDA, años fiscales 2023 y 2024 de `fundamentales_anuales`: ventas de 26.974 y 60.922 M, ganancia neta de 4.368 y 29.760 M, EPS diluido de 0,17 y 1,19 (ajustado por el split), FCF igual a flujo operativo menos capex. Coinciden con las cifras publicadas de sus 10-K. Se contrastó contra esas cifras, sin pedirle nada a la SEC.
  - (←) Todo ticker del universo vivo y de la cartera real tuvo noticias en la ventana, salvo WBD (369), EA (450) y 2357.TW (455, Finnhub no cubre esa bolsa), los tres conocidos.
- **J. rendimiento.**
  - (→) 201 scans: p50 de 4,6 s, p90 de 88 s, máximo de 409 s. Ninguno pasa los 900 s del intervalo.
  - Las consultas nuevas van por índice: la curva, las noticias del ticker, la opinión del día, las reemplazadas y los movimientos de la 492.
  - (←) Los techos de tiempo existen: `_run_with_timeout` en los splits de la 493, y `TIMEOUT_POR_NOTICIA_S` con `tope_s` en la clasificación a demanda (427).
  - El único lock de la ventana es [J-1].
- **K. dependencias.**
  - (→) El lock y el `.venv` coinciden en los 105 pines, sin paquetes de más.
  - Los imports de terceros sin declarar, aparte de [K-1], son anteriores a la ventana o vienen de un paquete declarado:
    - `anthropic`: opcional, de un backend que no se usa, y no está instalado.
    - `botocore`: llega con boto3, que está declarado.
    - `certifi`: dentro de un `try`.
    - `pip_audit`: de desarrollo.
    - `pytz`: respaldo deliberado de `zoneinfo`, con su WARNING.
  - (←) Las vulnerabilidades son [K-2]. En la ventana, `requirements.txt` cambió sólo por la 435 (soupsieve 4.x), que cerró lo de la tanda anterior.
- **L. logs.** Va en el §5.

## 5. Censo de logs (L)

- **Ventana.** De `2026-11-11 18:42:59` a `2026-12-10 12:34:43`: 2.840 líneas con fecha, 64 firmas WARNING+ (609 líneas) y 12 tracebacks.
- **Sin clasificar: ninguna.**
- **Desconocida que se investigó y se publica:** `database is locked` en `bajar_noticias`, es [J-1].
- **Explicadas:**
  - El `TypeError` de `cargar()` del 11-20 viene de un clon de una sesión en el scratchpad (`opinion_en_vivo.py:29`).
  - *«MICROSOFT»* y *«NVIDIA»* como *delisted*: son nombres tipeados en la UI.
  - NKE, el 12-09: un faltante transitorio.
  - El `NoneType` en `_do_fetch` aparece después de un 401 de Yahoo, y el reintento salió bien.
  - La búsqueda de AMZN: transitoria.
  - Los 37 *delisted* del 12-01 a las 23:32 coinciden con *«Sin red hacia Yahoo»* (374).
  - Los avisos de los scripts del cohorte congelado son la 463.
- **Conocidas, con su tasa:**
  - *«XGBoost unstable»*: 204 líneas, en ráfagas de 11 a 13 por entrenamiento (364). Entrena al arrancar y con la barra nueva, que es lo que dejó la 364.
  - *«Sin precio»* en el scan: 221 veces, 1 de 127 (WBD, 369).
  - La cola de clasificar que no se vacía: 8 WARNING (406). El 12-09 la detuvo Chapa desde la barra, y se vació hoy a las 13:05.
  - La nube, *«NO DISPONIBLE»* en 13 de 13 arranques (356).
  - La barra provisional, dentro de la tasa de la 407.
  - `Ollama backend failed`: 8, del 11-11, en el borde de la ventana (tanda 429).
- **Las que dejaron de aparecer después del cierre de su tarea (el arreglo arregló):**
  - El 403 de Finnhub para 2357.TW, desde la 455 (11-23 18:39).
  - El `AttributeError: fetched_at` de la 439.
  - El perfil de surprise borrado de la 397.
  - El consenso del harvest horario de la 414: las horarias dan `estimates +0 (dup 0)` y la diaria `+1405`.
  - El vigía (489, 490): `congelamientos.log` no tiene volcados desde el 12-01.
  - El intérprete (432): 13 de 13 arranques con el `.venv`.
- **Lo que no pasa por el logger.** `congelamientos.log` (sin volcados en la ventana desde el 12-01) y `harvest_estado.json` (al día).

## 6. Deuda de método

- **[A-3] (c-metodo).** *«Lugar contra lugar»* se hizo con los lugares que uno recuerda. La tanda del 16/11 nombró el arranque de sesión, y la skill que lo describe sin el paso del CI quedó afuera. **Lo que le faltaba al método:** armar la lista de lugares que declaran un proceso con un `grep` de su disparador (*«al empezar»*, *«al cerrar»*, *«reabr»*) en `CLAUDE.md`, `.claude/` y el header del backlog, y comparar paso por paso en **todos**.
- **Dos instrumentos de esta corrida** (sin hallazgo publicado, en el §2). Una cifra **por día** de la app usa el día de **Nueva York**, el de la rueda: lo hacen `equity_diaria_marcada`, el interés de la caja y las bandas de la 475. Recalcularla con el día local inventa diferencias, como la de la hora local del log y la UTC de la DB, pero un nivel más abajo. Y una serie de referencia se lee con su **empalme** (`load_benchmark_series`), no del frame suelto, que puede terminar meses antes a propósito.

## 7. Alcance no mirado

- **F.**
  - 448 (el rótulo de la señal débil), 476 (el eje en hora local) y 450 (la cartera con un ticker que no cotiza): se leyeron por código y por sus tests. No tienen un número que recalcular desde la DB.
  - La selección por defecto de la cuenta no se re-miró: no cambió en la ventana (la 254).
- **I.** La muestra fueron dos opiniones: AV, la única posterior a la 421, y NVDA del 23/11.
  - Los bloques de noticias (426) y de volumen (425) se leyeron contra su rótulo, no contra el texto de cada noticia.
  - Deuda y acciones (440), caja y capex (441) y los faltantes (449), sólo en NVDA.
  - **Diferido → tarea 501**: una muestra de tres tickers de la cartera real, con cada bloque contra su fuente (el texto de la noticia, la barra del día y el balance de Yahoo). Lo de EDGAR contra la SEC sigue en la 444 y la 447, que esperan el permiso.
- **H.** La nube, preguntas (2) a (5): no hay `~/.aws` en la máquina (13 de 13 arranques sin el perfil). Es la 356 y su acción manual, con fecha límite alrededor del 25/01/2027.
- **D.** De los guards listados se mutaron cuatro: el de la 408, el borde del Gate 5b contra la paridad de la 461, la línea de Slack de la 437 y el reloj del vigía de la 489. Los de la 431, 432, 433, 435 y 490 **se leyeron sin mutar**. **Diferido → tarea 501.**

## 8. Mapeo hallazgo → tarea

| hallazgo | severidad | tarea |
|---|---|---|
| [A-2] la tira de Paper dice la comisión legacy | MEDIUM | **496** |
| [B-1] el retorno de la referencia BTC por cantidad de filas | MEDIUM | **497** |
| [J-1] las noticias a demanda y el lock del harvest | LOW | **498** |
| [D-1] el guard de la 408 mira la declaración | LOW | **499** |
| [K-2] filelock con 30 CVE; el audit del CI sin las de desarrollo | LOW | **500** |
| [K-1] `dateutil` sin declarar | LOW | **500** |
| [A-1] el comentario del factor de régimen sin la 473 | LOW | **501** |
| [A-3] la skill de convenciones sin `--ultimo` | LOW | **501** |
| §6 deuda de método | — | **501** |
| §7 diferido (I: la muestra de tres tickers; D: cinco guards sin mutar) | — | **501** |
