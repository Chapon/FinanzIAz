# Validez de los veredictos publicados — sobre qué muestra se validó cada uno

**Tarea 189.** Esta tabla existe porque la respuesta a *«¿sobre qué muestra se validó por
última vez este veredicto?»* **no era buscable**. El 2026-09-10 se re-corrieron nueve runners
sobre el cohorte refrescado y la evidencia quedó repartida así: dos en un doc propio, **cinco
en una sola línea** de la entrada 164 del backlog, y **uno en una fila de tabla** de un doc que
se llama por otra tarea.

**El costo está demostrado, y el caso fue una auditoría de este repo.** La corrida de `muestra`
del 2026-09-11 midió la cobertura con `ls docs/*2026-09-09* docs/*2026-09-10*` —o sea **por
nombre de archivo**— y publicó tres veredictos como *«nadie los re-chequeó»* cuando **dos de
los tres sí lo habían sido**. Lo destapó el `verificador`, no la auditoría.

---

## Cómo leer esta tabla

**La fecha manda.** Cuando dos fuentes dicen cosas distintas sobre el mismo runner, la
**posterior** es la buena, y acá se anota la discrepancia en vez de esconderla. Pasó con el
T37 y el T47: la entrada 164 del backlog los da por **INVÁLIDOS** —que era el estado durante
su diagnóstico, por el sanity no anclado— y las corridas **completas** posteriores (167 y el
§4 de la 164) los dan por **VÁLIDOS**. La última palabra es de las corridas completas.

**«Validez» y «veredicto» son ejes distintos.** Una corrida puede ser VÁLIDA y dar NO-SHIP
(el instrumento funcionó y la respuesta es que no), o INVÁLIDA (el instrumento no se validó,
así que **no hay respuesta**). Un NO-SHIP no es lo mismo que un «sin veredicto».

---

## La tabla

| runner | tarea | veredicto publicado | última validación | sobre qué muestra | evidencia |
|---|---|---|---|---|---|
| `run_stop_value_t37.py` | T37 | **NO-SHIP** (era SHIP por los nueve) | **2026-09-10 · VÁLIDA**; **2026-12-01 · el sanity v2 la confirma** (tarea 479) | refresh 2026-09-09 | `docs/stop_value_rerun_t167_2026-09-10.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_stop_price_redecide_t47.py` | T47 | NO-SHIP por C3 y C7 | **2026-09-10 · VÁLIDA** (reproduce exacto); **2026-12-01 · el sanity v2 la confirma** (tarea 479) | refresh 2026-09-09 | `docs/control_resorteado_t164_2026-09-10.md` §4, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_stop_loosen_t34.py` | T34 | NO-SHIP por C6 | **2026-09-10 · VÁLIDA**; **2026-12-01 · el sanity v2 la confirma** (tarea 479) | refresh 2026-09-09 | `docs/control_resorteado_t164_2026-09-10.md` §4, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_stop_price_replay_t26b.py` | T26b | NO-SHIP por C5 | **2026-09-10 · INVÁLIDA** (sanity falla); **2026-12-01 · sigue INVÁLIDA con el sanity v2** (ΔCAGR −0,00 · ΔmaxDD −2,37 contra la mediana del control igualado; tarea 479) | refresh 2026-09-09 | `docs/t26b_sanity_t168_2026-09-10.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_rank_neutral_t39.py` | T39 | NO-SHIP por C2, C4 y C6 | **2026-09-10 · VÁLIDA** | refresh 2026-09-09 | `docs/BACKLOG.md`, entrada **164** |
| `run_anom_profile_t45.py` | T45 | NO-SHIP por C4 y C8 | **2026-09-10 · VÁLIDA** | refresh 2026-09-09 | `docs/BACKLOG.md`, entrada **164** |
| `run_prio_event_t49.py` | T49 | NO-SHIP por C1, C2, C4, C5 y C7 | **2026-09-10 · VÁLIDA** | refresh 2026-09-09 | `docs/BACKLOG.md`, entrada **164** |
| `run_signal_exit_delay_t219.py` | T219 | **NO-SHIP** · ningún brazo pasa · eje CERRADO | **2026-09-22 · VÁLIDA** (corrida nueva; el baseline reproduce el `soff_t2.0` de la T170 al decimal); **2026-12-01 · el sanity v2 la confirma** (+21,60 pp contra la mediana del control igualado; tarea 479) | refresh 2026-09-09, artefactos 8 sesiones atrasados (enmienda 1 del pre-registro) | `docs/signal_exit_delay_t219_2026-09-22.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_exit_policy_t170.py` | T170 | **NO MOVER** · la rejilla: las 4 celdas que la 472 vio con el IC fuera de muestra entero positivo no sobreviven a Romano-Wolf sobre las 14 en ningún marco válido, y en el del vivo la 477 quedó INVÁLIDA (decía «rejilla CERRADA», leída con el IC de la muestra completa: tarea 472) | **2026-09-10 · VÁLIDA** (corrida nueva); el §7 re-leído el **2026-11-27** sobre la misma muestra (tareas 472 y 477); **2026-12-01 · el sanity v2 la confirma** (+4,62 / −7,13 pp; tarea 479) | refresh 2026-09-09 | `docs/exit_policy_t170_2026-09-10.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_candidatas_t477.py` | T477 | **sin veredicto** · en los tres marcos, ninguna celda pasa M1 (p ajustado más bajo: 0,115 a 0,186) | 2026-11-27 · **INVÁLIDA** por el §5.2 en el marco del vivo: el oráculo baja la caída 3,61 pp y el umbral pide 5,00 (la 478); los dos marcos alfabéticos, VÁLIDOS. **2026-12-01 · el sanity v2 deja todo igual** (tarea 479): el marco del vivo falla con la mediana del control igualado (−3,29 pp de caída), no por un sorteo; los alfabéticos pasan | refresh 2026-09-09 (los artefactos de la T170) | `docs/candidatas_rejilla_t477_2026-11-27.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_event_timestop_t51.py` | T51 | **sin veredicto** | 2026-08-28 · **INVÁLIDA** (ya publicada así) | pre-refresh | `docs/event_timestop_t51_2026-08-28.md` |
| `run_trail_arm_t54.py` | T54 | **sin veredicto** | 2026-08-28 · **INVÁLIDA** (ya publicada así) | pre-refresh | `docs/trail_arm_t54_2026-08-28.md` |
| `run_anom_regime_t38.py` | T38 | **sin veredicto** | 2026-08-19 · **INVÁLIDA** (sanity §5.4) | pre-refresh | `docs/anom_regime_t38_2026-08-19.md` |
| `run_stop_cal_replay_t26.py` | T26 | NO-SHIP | 2026-08-13 · **INVÁLIDA** (sanity); **2026-12-01 · sigue INVÁLIDA con el sanity v2**, medido con la config por defecto de hoy y no la publicada (+0,09 / −1,21 pp; tarea 479) | pre-refresh; el v2, sobre el refresh 2026-09-09 | `docs/stop_cal_t26_2026-08-13.md`, `docs/sanity_oraculo_v2_t479_2026-12-01.md` |
| `run_ranking_t21.py` | T21 | NO-SHIP · opción (a) | **2026-09-12 · VÁLIDA** (config por defecto, fill honesto — no la publicada) | refresh 2026-09-09 | `docs/BACKLOG.md`, tarea **183** |

**El T21 fue el último en re-validarse, el 2026-09-12 (tarea 183).** Hasta ahí su fila decía
*«NO RE-CORRIDO»* con un test que lo exigía. Corrió con la config **por defecto** del runner
—universo vivo, 10 slots, barrera al close y **fill honesto**—, no con la del veredicto publicado
(fill legacy, T33), porque lo que se re-valida es el **instrumento**: el oráculo despega
**+538,90 pp** sobre el baseline contra un mínimo de +5,00 pp, y los cuatro sanity dan OK. El
veredicto de esa corrida es NO-SHIP por C3 (IC95% del ΔCAGR [−1,27, +15,26] pp, p=0,059). Sus
números **no** reproducen los publicados y no tienen por qué: otra muestra y otro fill.

**El 2026-12-01 (tarea 479) se releyeron con el sanity v2 los ocho veredictos que validaban su
instrumento con el oráculo contra un control aleatorio** (T26, T26b, T34, T37/T167, T47, T170,
T219 y T477). El control de un sorteo con la tasa de la T26 se descartó en la 478: no igualaba la
cantidad de salidas que suprime el oráculo, y un sorteo solo era casi una moneda. El v2
(`analysis/sanity_oraculo.py`) calibra la tasa en cada corrida y compara contra la mediana de 21
sorteos, con los umbrales de cada runner sin tocar. **Ninguna validez cambió:** la de cada fila
dice *«el sanity v2 la confirma»* o *«sigue INVÁLIDA»*. Las demás patas del sanity de cada runner
(contabilidad, que los brazos muerdan, la reproducción) quedan como se publicaron.

---

## Qué NO dice esta tabla

- **No dice que un veredicto «pre-refresh» sea falso.** Desde la **T48** este repo declara que
  *«ningún veredicto publicado vuelve a reproducir»* tras un refresh: cada uno se midió sobre
  su propia muestra y ahí queda. La tabla dice **sobre cuál**, no si sigue valiendo.
- **No reemplaza al doc de cada tarea.** Es un índice: la evidencia está en la última columna.

## El guard

`tests/test_validez_veredictos_t189.py` mantiene la tabla **completa** contra una población que
se **descubre**, no se enumera: todo runner que ancle su sanity de reproducción
(`measured_on=WINDOW_*`) **o** que tenga un umbral de sanity de clase `magnitud` en el
inventario de la tarea 164. Son los dos mecanismos por los que un refresh puede invalidar un
veredicto, así que un runner nuevo con cualquiera de los dos **no puede nacer sin fila**.
