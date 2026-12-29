# La relevancia de qwen mide pertenencia y peso a la vez — tarea 518 (2026-12-29)

**Qué pasa.** El prompt de qwen pide la relevancia como *«how much the headline is actually about **and material to** the GIVEN ticker»*. La opinión descarta lo de 0,2 o menos, y hasta esta tarea lo contaba como *«de otras empresas»*. Una nota de la propia empresa con poco peso podía quedar afuera con un motivo que no era el suyo.

## El criterio, fijado antes de sacar la muestra

- **Población:** las noticias que clasificó qwen, con relevancia de 0,2 o menos, de los últimos 30 días del backup del 2026-12-29. Sin las 103 con el encabezado de Trefis, que midió la 516. Son 11.336.
- **Dos estratos:** A, el título nombra al ticker o a la empresa (1.907); B, no la nombra (9.429).
- **Muestra:** 100 de A y 40 de B, al azar (semilla 518), rotuladas a mano.
- **Medida:** qué parte de lo descartado tiene a la empresa como tema, ponderada por el tamaño de los estratos.
- **Decisión:** con 10 % o más se probaba separar en qwen la pertenencia del peso. Con menos, no se tocan ni el clasificador ni el umbral, y la opinión pasa a decir lo que el número mide.

## Resultado (`docs/t518_descartadas_rotuladas.json`)

| Estrato | De la empresa | Parcial | De otra |
|---|---|---|---|
| A: el título la nombra | 20/100 (IC95 % de Wilson, 13 %–29 %) | 35 | 45 |
| B: no la nombra | 0/40 (0 %–9 %) | 1 | 39 |

- **Ponderado: 3,4 %** de lo descartado es de la empresa. Está debajo del 10 % fijado.
- **La cota superior** que sale de juntar los dos extremos de los intervalos es 12 %, casi toda por el estrato B, que tiene sólo 40. La estimación queda debajo del criterio, pero la muestra no excluye el 10 %.
- **De las 20:**
  - 13 son columnas o hechos menores (*«If You Invested $1000 in Cisco Systems a Decade Ago…»*, una donación de Bank of America). Es lo que la tarea sospechaba, y quedar afuera de 15 lugares es razonable.
  - 7 cuentan un hecho de peso, y ahí qwen erró: AT&T sube su objetivo de EBITDA (0,0), la reorganización de Realty Income (0,1), Dell cae por el cambio de modelo de Nvidia (0,2), dos de la fusión de Tesla y SpaceX, el centro de datos de Amazon en el Reino Unido y la prueba de AT&T con AST SpaceMobile. Ponderadas, son cerca del 1 % de lo descartado.

## Decisión

- **El clasificador y el umbral quedan como están.** Cambiar la rúbrica movería la relevancia guardada de más de 100.000 noticias para recuperar cerca del 3 % de lo descartado, en su mayoría columnas.
- **La opinión dice lo que el número mide** (VERSION_DATOS 31):
  - el prompt explica que la relevancia mide las dos cosas, y da la proporción medida;
  - `descartadas_de_otras_empresas` pasa a llamarse `descartadas_por_relevancia`, y la nota de la cobertura lo acompaña.
- No cambia qué noticias van a la opinión.

`tests/test_opinion_relevancia_t518.py` recalcula la proporción desde la muestra y la compara con la del prompt y la de este doc.

## Lo que esta medición no ve

- Un solo rotulador, que es un modelo, y rotula por el título.
- Una comparación entre dos empresas cuenta como parcial, no como de la empresa.
- El estrato sale de la primera palabra del nombre: *«General»* o *«American»* meten en A títulos de otras empresas, y una marca (GTA VI para Take-Two) deja en B uno de la propia. Por eso B se muestreó también.
