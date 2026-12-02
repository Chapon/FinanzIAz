# Dónde está la caída en el marco del vivo, y qué instrumento decide las salidas (Tarea 481) · **la pata de caída es un solo episodio, y en el marco del vivo tiene menos margen; decide el marco alfabético con el costo del vivo, y el del vivo veta**

_2026-12-02. Descriptivo (paso 1) y una regla de método (paso 2), escrita antes de cualquier
corrida que la use. No toca ningún setting, umbral ni runner publicado, y no re-decide ningún
veredicto._

**Origen.** La 479 releyó con el sanity v2 —el control calibrado por corrida y la mediana de 21
sorteos— la validez de los veredictos de salida. En el marco del vivo (orden por `ml_probability`,
costo del vivo) el oráculo del stop le gana a la mediana del control igualado por +2,10 pp de CAGR
pero baja la caída sólo 3,29 pp, y el umbral pide 5,00: ningún test de salida se puede validar ahí,
y no es un sorteo (`docs/sanity_oraculo_v2_t479_2026-12-01.md` §3). La 481 pidió medir por qué
antes de elegir qué hacer, y prohibió bajar el −5,00.

## 1. Qué se midió, y el ancla

`scripts/medir_caida_t481.py`, sobre los tres marcos de la 477 armados por
`scripts/releer_validez_t479.py::marcos` (126 tickers, 10 slots, ventana 2016-09-12..2026-09-09,
141.417 entradas). En cada marco: la base (la celda sin filtro), el oráculo y los 21 sorteos del
control igualado, con la `keep_prob` **exacta** de la 479 —la calibración es una bisección de diez
pasos, así que termina en un múltiplo impar de 1/2048: 619, 677 y 635 /2048, que son los 0,3022,
0,3306 y 0,3101 del doc—. De cada brazo: la caída máxima con su pico y su valle, las salidas por
stop con fecha de salida dentro de ese tramo y su P/L, y la caída de cada brazo **dentro del tramo
de la caída de la base**.

**El ancla reproduce al centésimo en los tres marcos:** la mediana del control (6,32% / 34,26%,
11,78% / 33,08%, 9,40% / 35,75%) y el Δ del oráculo (+4,62 / −7,13, +2,80 / −5,33, +2,10 / −3,29)
son los de la 479 §3. Si no reprodujeran, el script sale con código 4 y no se lee nada.

## 2. Lo medido

| marco | base: caída (pico → valle) | stops en ese tramo | oráculo: caída · stops ahí | control, mediana de 21: caída · stops ahí | control p10–p90 de la caída |
|---|--:|--:|--:|--:|--:|
| alfabético / costo del harness | 44,22% (2020-01-23 → 2020-03-23) | 54 | 27,13% · 28 | 34,26% · 20 | 30,46–38,99% |
| alfabético / costo del vivo | 41,54% (2020-01-23 → 2020-03-23) | 50 | 27,75% · 26 | 33,08% · 20 | 28,62–37,95% |
| **vivo / costo del vivo** | **39,45% (2020-02-20 → 2020-03-23)** | **40** | **32,46% · 20** | **35,75% · 23** | **33,44–38,18%** |

Lo que el oráculo y el control le sacan a la caída de la base: **17,1 y 10,0 pp**, **13,8 y 8,5**,
y en el marco del vivo **7,0 y 3,7**. Las salidas por stop en toda la corrida: 557, 531 y 481 en la
base; el oráculo y el control dejan la mitad (269/268, 267/263, 231/232), que es lo que la
calibración iguala.

## 3. La lectura

**(1) La pata de caída es un solo episodio, en los tres marcos.** La base, el oráculo y los 21
controles de cada marco tienen el valle de su caída máxima en el crash de 2020 (2020-03-23, salvo
dos controles del marco del vivo con el valle el 2020-04-01). En algunos controles de ese marco el
pico es el 2018-01-26: la curva no había recuperado el pico de 2018 cuando llegó el crash, y la
caída abarca dos años. El umbral de −5,00 pp mide, en la práctica, qué hace un filtro de stops en
dos meses de 2020.

**(2) En el marco del vivo ese episodio tiene menos margen.** Con el orden por `ml_probability` la
cartera que llega al crash es otra: su pico es un mes más tarde (2020-02-20), cae menos (39,45%
contra 44,22 y 41,54) y dispara menos stops en el tramo (40 contra 54 y 50). Lo que cualquier filtro
puede mover es más chico, y la distribución del control es más angosta (4,7 pp entre el p10 y el
p90, contra 8,5 y 9,3). El oráculo sigue quedando por debajo del p10 del control —le gana en
**rango**, como dijo la 479: a 19 de 21 sorteos—, pero la distancia a la mediana es 3,3 pp.

**(3) No es un defecto del oráculo que otro oráculo arregle.** La causa medida es la composición de
la cartera en un episodio, no la calidad del filtro: cualquier pata de caída que se diseñe ahora
para este marco se elegiría sabiendo que la de −5,00 falla en ese episodio, que es la trampa que la
479 dejó escrita (*«cambiar el criterio después de ver esto sería elegirlo por el resultado»*).

## 4. La regla (paso 2): **(b)**, con veto del marco del vivo

De las tres que la 481 dejó abiertas, se elige la **(b)**, escrita antes de cualquier corrida que
la use:

- **Un test de salida nuevo se valida y se decide en el marco alfabético con el costo del vivo**
  (`T477 alfabetico/vivo`, donde el v2 pasa: +2,80 / −5,33). Es el que tiene el instrumento
  validado y el costo de la cuenta.
- **Corre además en el marco del vivo** (orden por `ml_probability`, costo del vivo), que se
  publica como **descriptivo declarado**: su sanity no se lee como gate.
- **Veto:** si en el marco del vivo el Δ del criterio principal del pre-registro tiene **el signo
  contrario** al del marco que decide, el cambio no se shipea aunque gane donde se decide. El marco
  del vivo es el de la cuenta, y la 471 mostró que el orden del día puede dar vuelta el signo de un
  Δ entre brazos.
- **Excepción: si el candidato salió de mirar el marco alfabético, ese marco no decide.** Está
  contaminado —es la razón por la que el pre-registro de la 477 (§0) puso a decidir al del vivo—, y
  sin otro marco con el instrumento validado, el candidato **no se puede validar**: no se shipea.

**Por qué no (a)** —un sanity propio para el marco del vivo—: por el punto (3). **Por qué no (c)
sola** —no testear salidas en el marco del vivo—: se perdería el único marco que es la cuenta; la
(b) lo conserva como descriptivo y como veto.

**El caso donde la regla nueva y la vieja dan distinto:** un test de salida nuevo cuyo candidato
**no** salió del marco alfabético. Con la regla de la 477 lo decidía el marco del vivo, cuyo sanity
falla: la corrida salía INVÁLIDA, sin veredicto, como la 477. Con la (b) lo decide el alfabético con
el costo del vivo, donde el v2 pasa, y el del vivo puede vetarlo. **La 477 misma no cambia:** sus
candidatas salieron de mirar el alfabético (la 472), así que con la (b) ese marco tampoco las decide
y quedan, como con la suya, sin marco que las valide. No se re-decide nada (regla 2).

## 5. Lo que deja

- La regla queda en la skill `backtest-replay-harness` (regla 4 de *La rejilla de SALIDA*), con
  esta tarea como fuente.
- **Hallazgo — la 485:** si la caída máxima es un solo episodio en los tres marcos de la 477, lo es
  también en los criterios de caída de los tests de salida publicados («la caída máxima no peor que
  la viva», D5 de la T170, C4 de la 456…). La 465 ya lo había visto para el régimen (*«su alivio
  sale de una sola caída, la de 2020»*). Falta medirlo en los criterios, no sólo en el sanity.
