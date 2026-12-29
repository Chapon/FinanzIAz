"""Una opinión de Claude sobre una acción, con los datos de la app (tarea 320).

Qué es
------
La pestaña Análisis le manda a Claude un resumen de lo que ya calculó para un ticker —precio y
retornos, la señal general y sus indicadores, el régimen, soporte/resistencia, el consenso de
analistas y las noticias clasificadas— y recibe una recomendación (**COMPRAR / MANTENER /
VENDER**) con confianza, tesis, riesgos y qué la haría cambiar.

**Display-only** (regla 3): ningún gate, sizing ni scan la lee. Que la tesis sea buena no dice
que acierte (la 73 y la 255 lo enseñaron), así que cada opinión se **registra**
(``claude_opinions``) para medirla: es la tarea 321.

Cómo llama a Claude, y por qué así
----------------------------------
Sin pagar la API: a través de **Claude Code** en modo no interactivo (``claude -p``), con la
suscripción de Chapa (Chapa, 2026-10-05: *«se puede hacer sin pagar extra»*). Verificado ese día:
5 s para una pregunta chica, y ``--json-schema`` devuelve la respuesta validada en
``structured_output``. Lo que se aisla, porque Claude Code trae un entorno pensado para programar:

* ``--system-prompt`` propio (reemplaza las instrucciones de programar);
* ``--tools ""``: sin herramientas (no lee archivos ni corre nada) — opina sólo con los datos;
* ``--strict-mcp-config`` con una config vacía: no levanta los servidores MCP del usuario;
* ``--no-session-persistence``: no guarda la sesión;
* corre en una **carpeta neutra**, no en el repo: si no, Claude Code cargaría el ``CLAUDE.md``.

``--bare`` NO sirve: exige ``ANTHROPIC_API_KEY`` y no lee el login de la suscripción.

**Y el proceso se lanza SIN ``ANTHROPIC_API_KEY`` (tarea 322).** Claude Code le da prioridad a esa
variable sobre el login de claude.ai. En la máquina de Chapa existe a nivel de usuario con un
valor inválido (10 caracteres), y la primera versión fallaba en la app con *«401 API key is
invalid»* — tras 185 s de reintentos. La verificación de la 320 no lo vio porque corrió **adentro
de una sesión de Claude Code**, cuyas variables ``CLAUDE_CODE_*`` autenticaban al hijo por la sesión
padre. Por eso ``entorno()`` también saca esas: la app nunca corre adentro de una sesión, y una
verificación tampoco tiene que hacerlo (``scripts/probar_opinion_claude.py``).

**La posición de Chapa en la acción va desde la tarea 421**, leída de su cartera real «Mis
Acciones» (``cartera_de`` y ``bloque_posicion``). La 320 había decidido por default no mandarla, y
Claude contestaba en condicional y la anotaba como faltante en cada opinión. Si la cartera no se
puede leer, no va, y el prompt dice qué hacer sin ella.
"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

MODELO = "claude-opus-5-5"
TIMEOUT_S = 240.0
MAX_NOTICIAS = 15
# El resumen de una noticia, recortado (tarea 426): 15 de 300 caracteres son ~5 KB más.
MAX_RESUMEN = 300
DIAS_NOTICIAS = 14

# Qué recibe Claude, versionado (tarea 417): la 321 mide si las opiniones aciertan, y cambiar los
# datos cambia el instrumento. Cada tarea que agrega o cambia un bloque la sube; las filas viejas de
# ``claude_opinions`` no tienen el campo y son la versión 1.
#   2 — retorno del día, si el precio es intradiario, y la hora ET de las noticias (417).
#   3 — valuación de la tarjeta, fundamentales anuales de EDGAR y el P/E de yfinance (418).
#   4 — próximo balance y sorpresas de EPS de los últimos trimestres (419).
#   5 — volumen de la última barra contra el promedio de 20 ruedas, parcial si es intradiario (425).
#   6 — la calidad con sus definiciones y su corte, la fecha de los fundamentals, la relevancia de
#       cada noticia, y los objetivos sin el `current` de Yahoo, que no traía hora (434).
#   7 — el resumen de cada noticia, cuando la fuente lo trae (426).
#   8 — los pares de la misma industria, el ETF del sector y los índices (420).
#   9 — deuda, activos, patrimonio y acciones por año, y los múltiplos del último año (440).
#  10 — las noticias que se mandan las clasifica qwen al pedir la opinión, con tope (427).
#  11 — caja, capex, flujo de caja libre y ganancia operativa por año (441).
#  12 — las noticias se bajan al pedir si la app no tiene recientes, y van con su cobertura (442).
#  13 — las recomendaciones de analistas con el mes en curso, y sin la relevancia de la heurística (449).
#  14 — pares y una serie de referencia a mano cuando la industria de Yahoo no sirve (446).
#  15 — las noticias: las más relevantes de cada día de la ventana, sin las de otras empresas (452).
#  16 — el P/E, el EPS y la beta de Yahoo pedidos al armar la opinión, no del cache de 7 días (453).
#  17 — el cierre anterior con su fecha: un lunes, «ayer» no es el cierre del viernes (454).
#  18 — la posición real de la persona, de «Mis Acciones», con su peso en la cartera (421).
#  19 — con un split que la cartera no registra, la posición va sin sus números y lo dice (492).
#  20 — los retornos de los pares, el ETF, los índices y la referencia, en las ruedas de la
#       empresa y con su día de arranque (497).
#  21 — la capitalización con las acciones de hoy de Yahoo, y al lado las del 10-K (502).
#  22 — las noticias: de temas distintos dentro del día, y hasta tres de un día cargado (503).
#  23 — las operaciones de directivos de los últimos 90 días, de Yahoo (506).
#  24 — las noticias bajadas al pedir que no se pudieron guardar van igual, y la nota dice por qué (498).
#  25 — el consenso de Yahoo de antes del último balance y el de hoy (504).
#  26 — la compensación en acciones (SBC) y el flujo de caja libre menos ella, por año (505).
#  27 — los 8-K van con su fecha y «sin hora»: antes, las 19:00 ET del día anterior (511).
#  28 — lo que el almacén de EDGAR no leyó (sin_leer, en vez de sbc_sin_leer), y de una emisora
#       extranjera por qué no van fundamentales y qué dicen sus insiders (512).
#  29 — el prompt dice que el tipo de cada noticia sale del mismo clasificador que el tono, y
#       cuánto erra ese clasificador en el tipo y en la relevancia, medido a mano (513).
#  30 — el resumen va null cuando el contenido es del sitio y no de la nota: el titular del día de
#       Trefis («Today's big story: …») llegaba como resumen de otra cosa (516).
#  31 — la relevancia mide a la vez si la noticia es de la empresa y si le importa: el prompt lo dice,
#       y las que no van se cuentan como descartadas_por_relevancia, no «de otras empresas» (518).
VERSION_DATOS = 31
RUEDAS_VOLUMEN = 20
TRIMESTRES_SORPRESA = 4
ANIOS_FUNDAMENTALES = 4

# Cierre de la sesión regular de NYSE/NASDAQ, en hora del Este (ET).
_CIERRE_ET = (16, 0)

RECOMENDACIONES = ("COMPRAR", "MANTENER", "VENDER")

ESQUEMA: dict = {
    "type": "object",
    "properties": {
        "recomendacion": {"type": "string", "enum": list(RECOMENDACIONES)},
        "confianza": {"type": "integer", "minimum": 0, "maximum": 100},
        "tesis": {"type": "string"},
        "riesgos": {"type": "array", "items": {"type": "string"}},
        "cambiaria_opinion": {"type": "array", "items": {"type": "string"}},
        "datos_faltantes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["recomendacion", "confianza", "tesis", "riesgos", "cambiaria_opinion", "datos_faltantes"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """Sos un analista de inversiones que le da su opinión a una persona sobre UNA acción \
de EE.UU. Recibís un JSON con lo que calculó su app (FinanzIAs): precio y retornos, una señal \
técnica agregada con sus indicadores, el régimen de mercado, soporte y resistencia, el consenso \
de analistas, noticias recientes con su tono, su tipo y su relevancia clasificados por un modelo \
local, las operaciones de \
sus directivos y, cuando hay, la valuación y los fundamentales anuales de la empresa.

Reglas:
- Usá SOLO esos datos. No inventes cifras, noticias, resultados ni eventos que no estén. Si falta \
algo importante para opinar, ponelo en datos_faltantes.
- Tené en cuenta lo que la app sabe de sus propias señales: ninguna tiene poder predictivo \
demostrado. Cuando se midió (su puntaje de compra contra el retorno a 5 días, y el impacto de las \
noticias) no se detectó relación; el modelo XGBoost, el consenso y el tono de las noticias no \
están validados. Pesalos con ese escepticismo.
- Los retornos se miden contra cierres: "1d" es contra cierre_anterior, que dice de qué día es y a cuánto cerró (un lunes es el del viernes: no lo llames "ayer" si no lo es). Si el bloque precio \
dice que el mercado estaba abierto, el precio es intradiario (a la hora que indica) y el día \
todavía no cerró: el cierre y el volumen del día todavía no existen, no los anotes en \
datos_faltantes (el volumen de esa barra es parcial y así lo dice el bloque volumen). Las horas \
de las noticias están en hora del Este de EE.UU. (ET). Los 8-K (fuente sec_8k) traen sólo su \
fecha de presentación ante la SEC, sin hora («AAAA-MM-DD, sin hora»), y uno presentado después de \
las 17:30 ET lleva la del día hábil siguiente: no supongas si se conoció antes o después de la rueda.
- Cada noticia trae tipo y relevancia_0_a_1, del mismo clasificador que el tono, que erra. La \
relevancia mide a la vez si la noticia es de la empresa y si le importa: con 0,2 o menos casi \
siempre trata de otra empresa o de otra cosa, aunque aparezca bajo este ticker; no la tomes como un \
hecho de la empresa ni uses su tono. Con más de 0,2 también se \
cuela alguna de otra empresa (el 7 % de una muestra rotulada a mano de 130): fijate en el título. \
El tipo erra en el 18 % de esa muestra (33 % contando los dudosos): las columnas de opinión y los \
rankings suelen venir como analyst_rating, que es la recomendación o el precio objetivo de un \
analista, y los anticipos del balance como earnings_results, que es el balance publicado; juzgá el \
tipo por el título. Si la clasificó la heurística (provisional, heuristic o fallback), el tipo sale \
de palabras clave (en un 8-K, de sus ítems) y la relevancia viene null: la heurística no la mide; \
juzgá por el título si es de la empresa. Algunas fuentes traen un resumen corto y otras sólo el \
título (resumen null): un resumen que no está no es un dato faltante, no lo anotes en datos_faltantes.
- cobertura_noticias dice cuántas noticias del ticker tiene la app en la ventana, de qué días (ET) \
y qué días no tiene ninguna. Si no hay noticias, es que la app no las tiene (lo dice su nota), no \
que el bloque se haya perdido. Si dice que el harvest estaba corriendo, las de hoy pueden faltar. \
Las noticias que se mandan no son las más nuevas: son las más relevantes de cada día de la ventana, \
repartidas entre los días, de la más nueva a la más vieja; a igual relevancia, de temas distintos. \
Un día con muchas más noticias que el resto (como el del balance) manda hasta tres; si no alcanzan \
los lugares, quedan afuera los días más viejos. Las de relevancia 0,2 o menos no van, y \
cobertura_noticias dice cuántas quedaron afuera por eso (descartadas_por_relevancia): casi todas son \
de otras empresas, y cerca del 3 % son de ésta, en su mayoría columnas o hechos menores (medido a \
mano sobre 140).
- pares trae los retornos de tickers de la misma industria que la app tiene guardados (no la \
industria entera), del ETF del sector y de los índices (SPY, QQQ), para separar lo que le pasa a \
la empresa de lo que le pasa al sector y al mercado; cada uno dice desde qué día y a qué día \
llega, contados en las ruedas de la empresa (también la referencia que cotiza los fines de \
semana). Si trae \
pares_a_mano, la industria de Yahoo no servía y los pares los eligió la app (dice por qué); \
referencia es una serie que mueve al negocio (por ejemplo, el bitcoin para una minera). La app NO \
tiene precios de commodities ni de insumos \
(memoria, petróleo, metales, etc.): no los anotes en datos_faltantes; si te parecen decisivos, \
decilo en los riesgos.
- valuacion y fundamentales_anuales salen de los 10-K presentados a la SEC (EDGAR): son anuales, \
por año fiscal. La app NO tiene el guidance de la empresa ni las cifras trimestrales: no los \
anotes en datos_faltantes; si te parecen decisivos, decilo en los riesgos. El bloque yfinance es \
un dato de Yahoo, de otra fuente y sin verificar contra EDGAR. valuacion.calidad son percentiles \
contra las empresas del almacén de la app (100 es lo mejor en las cuatro patas, también en deuda, \
donde 100 es la menos endeudada); sus definiciones vienen en el bloque.
- fundamentales_anuales trae también la deuda de largo plazo, los activos y el patrimonio al cierre \
de cada año fiscal, y las acciones diluidas promedio del año: una deuda null es que el 10-K no la \
informó con los conceptos que lee la app, no que sea cero. multiplos usa las ventas, la deuda y el \
patrimonio del último año fiscal; su capitalización es el precio de hoy por las acciones de hoy \
(Yahoo, todas las clases), y trae al lado las promedio del 10-K y cuánto difieren; si Yahoo no \
las dio, es por las promedio de ese año, no por las de hoy, y la nota lo dice. \
También trae la caja al cierre, el capex (lo pagado por activos fijos), el flujo de caja libre \
(flujo operativo menos capex) y la ganancia operativa. Y la SBC (sbc_musd, la compensación en \
acciones, que el flujo operativo suma de vuelta porque no es caja) con el flujo de caja libre \
menos ella: una SBC null es que el 10-K no la informó con los conceptos que lee la app. Si el último \
año trae sin_leer, los campos que nombra van null porque el almacén de EDGAR es de antes de que la \
app los leyera, no porque la empresa no los informe: se completan cuando la app lo rehaga. Si en \
vez de fundamentales_anuales viene fundamentales_nota, es una emisora extranjera: la app no manda \
sus fundamentales, su valuación ni sus múltiplos, y no es que la empresa no los publique. La app NO tiene las partidas no \
recurrentes (los 10-K no las presentan de forma estándar): no las anotes en datos_faltantes; si \
te parecen decisivas, decilo en los riesgos.
- consenso compara el consenso de Yahoo de antes del último balance (la última foto de un día \
anterior, la fecha va en foto_antes) con el de hoy: el precio objetivo medio, la recomendación \
media (1 = compra fuerte, 5 = venta), y las estimaciones de EPS y de ventas (en millones, en la \
moneda en que reporta la empresa) del año fiscal y del trimestre siguiente al reportado. Yahoo \
pasa de un período al siguiente a destiempo: lo que no se puede comparar sin mezclar dos \
períodos distintos no va, y sin_comparar dice por qué; no lo estimes. Si no viene, la app no \
tiene fotos de antes y de después del último balance.
- insiders trae las operaciones de directivos, directores y grandes accionistas de los últimos \
90 días, de Yahoo: quién, cargo, tipo, acciones, precio, valor y fecha, de la más nueva a la más \
vieja, y un resumen de ventas y compras de todas. Yahoo NO dice si una venta fue por un plan \
programado (10b5-1): no lo supongas. sin_tipo cuenta las que Yahoo da sin tipo, sin precio y sin \
valor: no se sabe si son compras, ventas u otorgamientos, no las leas como ventas. Si la nota \
dice que Yahoo no contestó, no se sabe si hubo operaciones.
- posicion_usuario es la posición real de la persona en esta acción, de la cartera que cargó en \
la app. Si tiene es true, trae la cantidad, el precio de entrada de las compras que siguen \
abiertas, la ganancia o pérdida al precio de hoy, el peso sobre el valor de sus acciones (la app \
no conoce su caja) y los días desde la compra más vieja que sigue abierta; si es false, no la \
tiene. La cartera es la de la última operación registrada que dice el bloque: lo que operó \
después, la app no lo sabe. Si trae split_sin_registrar, la tiene, pero Yahoo informa un split \
posterior a su compra que la cartera no registra: la app no sabe cuántas acciones tiene ni a qué \
precio en acciones de hoy, y no manda esos números; no los estimes. Recomendá para su caso. Si no \
viene posicion_usuario, la app no conoce su posición: contestá para los dos casos (si la tiene y \
si no) y no la anotes en datos_faltantes.
- Horizonte: de semanas a pocos meses.
- COMPRAR = abrir o aumentar posición; MANTENER = no hacer nada; VENDER = reducir o cerrar si \
la tiene, y no comprar si no la tiene.
- confianza (0-100) es cuán fuerte es la evidencia a favor de tu recomendación, no la \
probabilidad de que suba.
- Respondé en español rioplatense, concreto: la tesis en 3 a 6 oraciones, hasta 4 riesgos y \
hasta 3 cosas que te harían cambiar de opinión."""


class OpinionError(RuntimeError):
    """No se pudo obtener una opinión; el mensaje dice por qué, para mostrarlo tal cual."""


@dataclass(frozen=True)
class Opinion:
    recomendacion: str
    confianza: int
    tesis: str
    riesgos: list[str]
    cambiaria_opinion: list[str]
    datos_faltantes: list[str]
    modelo: str
    segundos: float


# ── El ejecutable ────────────────────────────────────────────────────────────


def ubicar_claude() -> str | None:
    """El ``claude`` a usar: ``FINANZIAS_CLAUDE_EXE``, el del PATH, o el de la extensión de VS Code.

    En la máquina de Chapa Claude Code corre como extensión de VS Code y su ``claude.exe`` NO está
    en el PATH (verificado el 2026-10-05). Entre varias versiones instaladas, la más nueva.
    """
    explicito = os.environ.get("FINANZIAS_CLAUDE_EXE") or ""
    if explicito and Path(explicito).is_file():
        return explicito
    en_path = shutil.which("claude")
    if en_path:
        return en_path
    ext = Path.home() / ".vscode" / "extensions"
    candidatos = sorted(ext.glob("anthropic.claude-code-*/resources/native-binary/claude*"), key=_version_de)
    candidatos = [c for c in candidatos if c.is_file()]
    return str(candidatos[-1]) if candidatos else None


def _version_de(p: Path) -> tuple:
    """``anthropic.claude-code-2.1.289-win32-x64`` → ``(2, 1, 289)``; lo que no parsea va primero."""
    nombre = p.parents[2].name.removeprefix("anthropic.claude-code-")
    partes = nombre.split("-")[0].split(".")
    try:
        return tuple(int(x) for x in partes)
    except ValueError:
        return (-1,)


# ── Los datos que se mandan ──────────────────────────────────────────────────


def _num(x, nd: int = 2):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else round(v, nd)


def _cierre_anterior(df, close) -> dict | None:
    """La barra contra la que se mide «1d»: su fecha y su cierre (tarea 454); ``None`` con una sola."""
    if len(close) < 2:
        return None
    idx = df.index[-2]
    return {"fecha": str(idx.date() if hasattr(idx, "date") else idx), "precio": _num(close.iloc[-2])}


def armar_datos(
    ticker: str,
    df,
    result=None,
    company: dict | None = None,
    analyst: dict | None = None,
    noticias: list | None = None,
    soporte_resistencia: dict | None = None,
    obtenido: datetime | None = None,
    valuacion=None,
    anuales: list[dict] | None = None,
    balance: dict | None = None,
    pares: dict | None = None,
    cobertura_noticias: dict | None = None,
    cartera: dict | None = None,
    insiders: dict | None = None,
    consenso: dict | None = None,
    extranjera: bool = False,
) -> dict:
    """El resumen que se manda a Claude. **Puro**: todo llega por parámetro.

    ``extranjera`` (``extranjera_de``, tarea 512): sin fundamentales, va ``fundamentales_nota`` con el
    porqué, y el bloque de insiders dice que una emisora extranjera no presenta el Form 4.

    ``obtenido`` es cuándo llegó el ``df`` a la pestaña (con zona horaria): con eso se sabe si la
    última barra es intradiaria (tarea 417). Sin él, ``estado_precio`` no se manda.

    ``cartera`` es la cartera real (``cartera_de``): con ella va ``posicion_usuario``, valuada al
    mismo ``precio`` que recibe Claude (tarea 421). Sin ella, la posición no va.
    """
    close = df["Close"].astype(float)
    ultimo = float(close.iloc[-1])

    def ret(n: int):
        return _num((ultimo / float(close.iloc[-1 - n]) - 1) * 100) if len(close) > n else None

    ventana = close.iloc[-252:]
    fecha_ultima = df.index[-1].date() if hasattr(df.index[-1], "date") else None
    datos: dict = {
        "version_datos": VERSION_DATOS,
        "ticker": ticker.upper(),
        "empresa": (company or {}).get("name"),
        "sector": (company or {}).get("sector"),
        "fecha_datos": str(fecha_ultima) if fecha_ultima else str(df.index[-1]),
        "precio": _num(ultimo),
        # Tarea 454: «1d» es contra esta barra; sin la fecha, un lunes Claude escribió «ayer cerró en
        # 125,53» por el cierre del viernes.
        "cierre_anterior": _cierre_anterior(df, close),
        "retornos_pct": {"1d": ret(1), "5d": ret(5), "20d": ret(20), "60d": ret(60), "250d": ret(250)},
        "rango_52s": {"max": _num(ventana.max()), "min": _num(ventana.min())},
        "volatilidad_anual_20d_pct": _num(close.pct_change().iloc[-20:].std() * (252**0.5) * 100),
    }
    if obtenido is not None and fecha_ultima is not None:
        datos["estado_precio"] = estado_precio(fecha_ultima, obtenido)
    vol = bloque_volumen(df, (datos.get("estado_precio") or {}).get("mercado_abierto", False))
    if vol:
        datos["volumen"] = vol
    if soporte_resistencia:
        datos["soporte"] = _num(soporte_resistencia.get("support"))
        datos["resistencia"] = _num(soporte_resistencia.get("resistance"))
    if result is not None:
        datos["senal_general"] = {
            "senal": result.overall_signal,
            "fuerza": result.overall_strength,
            "resumen": result.summary,
        }
        datos["indicadores"] = [
            {"indicador": s.indicator, "senal": s.signal, "fuerza": s.strength, "detalle": s.description}
            for s in result.signals
        ]
        ctx = getattr(result, "market_context", None)
        if ctx is not None:
            datos["regimen"] = {
                "regimen": getattr(ctx, "regime", None),
                "volatilidad_anual_pct": _num(getattr(ctx, "annual_volatility", None)),
                "riesgo_0_a_1": _num(getattr(ctx, "risk_score", None)),
            }
    if analyst:
        datos["analistas"] = {
            "recomendaciones": recomendaciones_recientes(analyst.get("recommendations")),
            "periodos": "0m es el mes en curso, -1m el anterior; de Yahoo, por mes",
            # Sin `current`: es el precio de cuando se bajó el consenso, sin hora, y quedaba al lado
            # del `precio` de otra hora sin rótulo (tarea 434).
            "precios_objetivo": _sin_current(analyst.get("price_targets")),
        }
    v = bloque_valuacion(valuacion)
    if v:
        datos["valuacion"] = v
    if anuales:
        datos["fundamentales_anuales"] = anuales
    elif extranjera:
        datos["fundamentales_nota"] = NOTA_EXTRANJERA
    # Tarea 502: las acciones de hoy, de Yahoo al pedir (``completar_cotizacion``).
    m = bloque_multiplos(ultimo, anuales, (company or {}).get("implied_shares"))
    if m:
        datos["multiplos"] = m
    if balance:
        datos["balance"] = balance
    if consenso:
        datos["consenso"] = consenso
    if insiders:
        # Tarea 506: va también sin operaciones; la nota dice si no hubo o si Yahoo no contestó.
        datos["insiders"] = (
            dict(insiders, emisora_extranjera=NOTA_INSIDERS_EXTRANJERA) if extranjera else insiders
        )
    yf_ = {
        "pe_trailing": _num((company or {}).get("pe_ratio")),
        "eps_trailing": _num((company or {}).get("eps")),
        "beta": _num((company or {}).get("beta")),
    }
    if any(x is not None for x in yf_.values()):
        datos["yfinance"] = yf_
    if noticias:
        datos["noticias"] = noticias[:MAX_NOTICIAS]
    if cobertura_noticias:
        # Va también sin noticias: es lo que dice por qué no hay (tarea 442).
        datos["cobertura_noticias"] = cobertura_noticias
    if pares:
        datos["pares"] = pares
    posicion = bloque_posicion(ticker, ultimo, cartera, fecha_ultima)
    if posicion is not None:
        datos["posicion_usuario"] = posicion
    return datos


def bloque_volumen(df, intradiario: bool) -> dict | None:
    """El volumen de la última barra contra el promedio de las ``RUEDAS_VOLUMEN`` anteriores (425).

    El promedio **no** cuenta la última barra: si no, la barra se compara contra sí misma, y con
    una barra intradiaria parcial el promedio queda tirado para abajo. Si la barra es intradiaria
    lo dice, porque a media rueda la relación no es la de un día entero.
    """
    if "Volume" not in df.columns or len(df) < 2:
        return None
    v = df["Volume"].astype(float)
    ultimo = float(v.iloc[-1])
    previos = v.iloc[-1 - RUEDAS_VOLUMEN : -1]
    promedio = float(previos.mean()) if len(previos) else None
    out = {
        "ultima_barra": _num(ultimo, 0),
        f"promedio_{RUEDAS_VOLUMEN}_ruedas_previas": _num(promedio, 0),
        "relacion": _num(ultimo / promedio, 2) if promedio else None,
    }
    if intradiario:
        out["parcial"] = "barra intradiaria: es el volumen hasta la hora del precio, no el del día entero"
    return out


# Lo que es cada pata de la calidad (``analysis/calidad.py``), para que el percentil se lea bien:
# en la opinión de MU del 2026-11-11, `roe: 20` con un ROE de ~61 % el último año (la pata es el
# ROE de 10 años menos su desvío) y `deuda: 100` (es la MENOS endeudada) — tarea 434.
DEFINICIONES_CALIDAD = {
    "roe": "ROE medio de hasta 10 años menos su desvío: premia el retorno alto y parejo, no el del último año",
    "rentab_bruta": "ganancia bruta sobre activos del último año fiscal",
    "deuda": "años de ganancia neta para pagar la deuda de largo plazo; 100 = la menos endeudada",
    "regularidad": "fracción de los años en que la ganancia neta creció",
}


def _meses_atras(r) -> int:
    try:
        return -int(str(r.get("period", "")).rstrip("m"))
    except (TypeError, ValueError, AttributeError):
        return 99


def recomendaciones_recientes(recs, n: int = 3) -> list:
    """Los ``n`` meses más nuevos de las recomendaciones de Yahoo, del más nuevo al más viejo (449).

    Yahoo las da del más viejo al más nuevo (−3m, −2m, −1m, 0m en 518 de 563 tickers del cache el
    2026-11-20), y tomar las tres primeras dejaba afuera el mes en curso: en NVDA, después del
    desplome, la compra bajaba de 49 a 34 y Claude no lo veía.
    """
    return sorted((r for r in recs or [] if isinstance(r, dict)), key=_meses_atras)[:n]


def _sin_current(objetivos):
    if not isinstance(objetivos, dict):
        return objetivos
    return {k: x for k, x in objetivos.items() if k != "current"}


def _pct(x, nd: int = 1):
    return None if x is None else _num(float(x) * 100, nd)


def bloque_valuacion(v) -> dict | None:
    """Lo que muestra la tarjeta de valuación (``analysis.valuation.Valuacion``), como datos (418).

    Mismo objeto que lee ``ui/analysis/valuation_card.lineas_de``: lo que ve Chapa en la tarjeta y lo
    que recibe Claude no pueden diferir. ``None`` si la tarjeta se calla.
    """
    if v is None:
        return None
    out: dict = {
        "fuente": f"EDGAR (10-K), lo presentado hasta el {v.generado}, cuando se bajó"
        if getattr(v, "generado", None)
        else "EDGAR (10-K)",
        "ultimo_anio_fiscal": v.fin_ultimo_anio,
        "eps_diluido": _num(v.eps),
        "pe_con_ese_eps": _num(v.precio / v.eps, 1) if v.eps and v.eps > 0 else None,
        "valor_libro_x_accion": _num(v.valor_libro_x_accion),
        "graham": {"valor": _num(v.numero_graham), "margen_de_seguridad_pct": _pct(v.margen_graham)},
        "buffettology": {
            "crecimiento_eps_anual_pct": _pct(v.crecimiento),
            "anios_crecimiento": v.anios_crecimiento,
            "pe_historico_mediano": _num(v.pe_historico, 1),
            "anios_pe": v.anios_pe,
            "precio_en_10_anios": _num(v.precio_en_10),
            "retorno_anual_esperado_pct": _pct(v.retorno_anual),
            "precio_max_para_15_anual": _num(v.precio_max_objetivo),
        },
        "lynch": {"peg": _num(v.peg), "categoria": v.categoria, "motivo": v.motivo_categoria},
    }
    if v.calidad:
        out["calidad"] = {
            "puntaje_0_a_100": _num(v.calidad.get("puntaje"), 0),
            "percentiles": {k: _num(p, 0) for k, p in (v.calidad.get("percentiles") or {}).items()},
            "sentido": "percentil dentro de las empresas comparadas: 100 es lo mejor en todas las patas",
            "definiciones": {
                k: DEFINICIONES_CALIDAD[k]
                for k in (v.calidad.get("percentiles") or {})
                if k in DEFINICIONES_CALIDAD
            },
            "empresas_comparadas": v.calidad.get("n"),
            "con_lo_presentado_antes_del": v.calidad.get("al"),
        }
    if v.avisos:
        out["avisos"] = list(v.avisos)
    return out


def bloque_balance(fecha_reporte, sorpresas: list[tuple], hoy: date) -> dict | None:
    """El próximo reporte de resultados y las últimas sorpresas de EPS (tarea 419). **Pura.**

    ``fecha_reporte`` es lo de ``get_next_earnings_date``, que **a propósito** devuelve la última
    fecha pasada cuando no hay una futura (el Gate 6 la usa para la ventana post-balance). Acá
    eso NO se manda como próxima: va como ``ultimo_conocido``. Las sorpresas son las filas de
    ``collect_yfinance_earnings_history``: ``(fecha, estimado, reportado)``, la más nueva primero.
    """
    out: dict = {}
    if fecha_reporte is not None:
        dia = fecha_reporte.date() if hasattr(fecha_reporte, "date") else fecha_reporte
        if dia >= hoy:
            out["proximo"] = dia.isoformat()
            out["dias_hasta"] = (dia - hoy).days
        else:
            out["proximo"] = None
            out["ultimo_conocido"] = dia.isoformat()
            out["dias_desde"] = (hoy - dia).days
    filas = []
    for fecha, est, rep in sorpresas[:TRIMESTRES_SORPRESA]:
        sorpresa = _num((rep - est) / abs(est) * 100, 1) if est not in (None, 0) and rep is not None else None
        filas.append(
            {"fecha": fecha, "eps_estimado": _num(est), "eps_reportado": _num(rep), "sorpresa_pct": sorpresa}
        )
    if filas:
        out["sorpresas_eps"] = filas
        out["aviso"] = (
            "el estimado es la vista ACTUAL de Yahoo, no el consenso del día anterior al reporte: "
            "puede estar revisado después"
        )
    if not out:
        return None
    if "proximo" not in out:
        out["proximo"] = None
    return out


def balance_de(ticker: str, hoy: date | None = None) -> dict | None:
    """``bloque_balance`` con los datos de Yahoo; nunca levanta y nunca se cuelga.

    La fecha sale del cache ``earnings_cache`` (24 h) o de Yahoo con tope; las sorpresas, con el
    mismo tope (``collect_yfinance_earnings_history`` no tiene uno propio).
    """
    try:
        from data.news_sources import collect_yfinance_earnings_history
        from data.yahoo_finance import _run_with_timeout, get_next_earnings_date

        fecha = get_next_earnings_date(ticker)
        sorpresas = _run_with_timeout(collect_yfinance_earnings_history, ticker, default=[], retries=0) or []
        return bloque_balance(fecha, sorpresas, hoy or date.today())
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("Balance de %s para la opinión: falló", ticker)
        return None


# Tarea 506: las operaciones de directivos, de Yahoo al pedir la opinión. 90 días alcanzan para una
# venta reciente; el tope deja afuera las más viejas (META: 22 ventas en 90 días, el 2026-12-11).
DIAS_INSIDERS = 90
MAX_INSIDERS = 15
# El tipo que Yahoo pone en ``Text``, en castellano; uno que no está va tal cual.
TIPOS_INSIDER = {
    "Sale": "venta",
    "Purchase": "compra",
    "Conversion of Exercise of derivative security": "ejercicio de opciones u otro derivado",
    "Stock Gift": "regalo de acciones",
    "Stock Award(Grant)": "otorgamiento",
}
# ``Ownership``: si las tiene a su nombre o a través de otro (un fideicomiso, una sociedad).
PROPIEDAD_INSIDER = {"D": "directa", "I": "indirecta", "D/I": "directa e indirecta"}
_TEXTO_INSIDER = re.compile(
    r"^(?P<tipo>.*?) at price (?P<desde>[\d.,]+)(?:\s*-\s*(?P<hasta>[\d.,]+))? per share\.?$"
)


def bloque_insiders(frame, hoy: date, dias: int = DIAS_INSIDERS, maximo: int = MAX_INSIDERS) -> dict:
    """Las operaciones de directivos de los últimos ``dias``, del frame de Yahoo (tarea 506). **Pura**.

    ``frame`` es ``get_insider_transactions``: ``None`` es que Yahoo no contestó, y el bloque lo dice
    (no es que no haya habido). Las filas sin ``Text`` no traen tipo, precio ni valor: van contadas
    en ``sin_tipo`` y no en la lista. El resumen cuenta todas las de la ventana, también las que el
    tope deja afuera.
    """
    if frame is None:
        return {"operaciones": [], "nota": "Yahoo no contestó: no se sabe si hubo operaciones de directivos."}
    desde = hoy - timedelta(days=dias)
    operaciones: list[dict] = []
    sin_tipo = acciones_sin_tipo = 0
    resumen = {"ventas": 0, "ventas_usd": 0.0, "compras": 0, "compras_usd": 0.0}
    for fila in frame.to_dict("records") if len(frame) else []:
        cuando = _fecha(fila.get("Start Date"))
        if cuando is None or not (desde <= cuando <= hoy):
            continue
        acciones = _entero(fila.get("Shares"))
        texto = fila.get("Text")
        texto = texto.strip() if isinstance(texto, str) else ""
        if not texto:
            sin_tipo += 1
            acciones_sin_tipo += acciones or 0
            continue
        m = _TEXTO_INSIDER.match(texto)
        tipo = TIPOS_INSIDER.get(m["tipo"], m["tipo"]) if m else texto
        op: dict = {
            "fecha": str(cuando),
            "quien": fila.get("Insider"),
            "cargo": fila.get("Position"),
            "tipo": tipo,
            "acciones": acciones,
        }
        if m and m["hasta"]:
            op["precio_rango"] = [_num(_float(m["desde"])), _num(_float(m["hasta"]))]
        elif m:
            op["precio"] = _num(_float(m["desde"]))
        valor = _float(fila.get("Value"))
        if valor is not None:
            op["valor_usd"] = round(valor)
        op["propiedad"] = PROPIEDAD_INSIDER.get(fila.get("Ownership"), fila.get("Ownership"))
        operaciones.append(op)
        if tipo in ("venta", "compra"):
            clave = "ventas" if tipo == "venta" else "compras"
            resumen[clave] += 1
            resumen[clave + "_usd"] += valor or 0.0
    operaciones.sort(key=lambda o: o["fecha"], reverse=True)
    resumen = {k: (round(v) if k.endswith("_usd") else v) for k, v in resumen.items()}
    nota = (
        f"Operaciones de directivos, directores y grandes accionistas de los últimos {dias} días, de "
        "Yahoo (resume los Form 4). Yahoo no dice si una venta fue por un plan programado (10b5-1)."
    )
    bloque: dict = {"dias": dias, "operaciones": operaciones[:maximo], "resumen": resumen}
    if not operaciones and not sin_tipo:
        nota += " Yahoo no informa ninguna en esos días."
    if sin_tipo:
        bloque["sin_tipo"] = {"operaciones": sin_tipo, "acciones": acciones_sin_tipo}
        nota += (
            f" {sin_tipo} vinieron sin tipo, sin precio y sin valor: van contadas en sin_tipo, sin "
            "saber si son compras, ventas u otorgamientos."
        )
    if len(operaciones) > maximo:
        bloque["fuera_por_tope"] = len(operaciones) - maximo
        nota += f" Van las {maximo} más nuevas; el resumen cuenta todas."
    bloque["nota"] = nota
    return bloque


def _fecha(x) -> date | None:
    """Una fecha de Yahoo (``Timestamp``, ``datetime``, ``date`` o texto ISO) como ``date``, o ``None``."""
    if x is None or x != x:  # NaT y NaN no son iguales a sí mismos
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    try:
        return date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def _float(x) -> float | None:
    """``x`` como número finito, o ``None`` (NaN, vacío, texto que no es un número)."""
    try:
        v = float(str(x).replace(",", "")) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _entero(x) -> int | None:
    v = _float(x)
    return int(v) if v is not None else None


def insiders_de(ticker: str, hoy: date | None = None) -> dict | None:
    """``bloque_insiders`` con lo que da Yahoo al pedir la opinión; nunca levanta."""
    try:
        from data.yahoo_finance import get_insider_transactions

        return bloque_insiders(get_insider_transactions(ticker), hoy or date.today())
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("Operaciones de directivos de %s para la opinión: falló", ticker)
        return None


# ── El consenso antes y después del último balance (tarea 504) ───────────────

# Yahoo pasa de un trimestre al siguiente cuando quiere (medido el 2026-12-11 en el universo): en 55
# de 178 balances el EPS y las ventas cambian de trimestre en días distintos; ORCL fue y volvió en junio;
# CRM seguía dando el EPS del trimestre ya reportado una semana después. Un período se compara sólo si
# está claro de cuál se trata.
MOVIO_MIN = 0.005  # el 0q de después del balance se movió al menos esto: ya no es el trimestre reportado
DISTINTOS_MIN = 0.01  # dos trimestres seguidos estimados más parecido que esto no se distinguen
ANIOS_DISTINTOS_MIN = 0.02
DIAS_FOTOS_ANTES = 45  # desde cuántos días antes del balance se buscan las fotos


def rotacion_trimestre(q0_antes, q1_antes, q0_hoy) -> str | None:
    """Si el ``0q`` de Yahoo ya pasó al trimestre siguiente al reportado (tarea 504). **Pura**.

    Después del balance, el trimestre en curso ya no es el reportado. ``roto``: el ``0q`` se movió al
    menos ``MOVIO_MIN`` y quedó más cerca del ``+1q`` de antes que de su valor de antes. ``sin_rotar``:
    no se movió (CRM, el EPS en diciembre de 2026). ``dudoso``: los dos trimestres se estimaban casi
    igual (ORCL, las ventas en junio de 2026), o se movió hacia otro lado. ``None``: falta un dato.
    """
    if None in (q0_antes, q1_antes, q0_hoy) or not q0_antes:
        return None
    if abs(q1_antes / q0_antes - 1) < DISTINTOS_MIN:
        return "dudoso"
    if abs(q0_hoy / q0_antes - 1) < MOVIO_MIN:
        return "sin_rotar"
    return "roto" if abs(q0_hoy - q1_antes) < abs(q0_hoy - q0_antes) else "dudoso"


def rotacion_anio(y0_antes, y1_antes, y0_hoy) -> str | None:
    """Si el ``0y`` sigue siendo el mismo año fiscal (``igual``) o pasó al siguiente (``roto``). **Pura**.

    Pasa con el balance del cierre del año fiscal. ``dudoso`` si los dos años se estimaban casi igual.
    """
    if None in (y0_antes, y1_antes, y0_hoy) or not y0_antes:
        return None
    if abs(y1_antes / y0_antes - 1) < ANIOS_DISTINTOS_MIN:
        return "dudoso"
    return "roto" if abs(y0_hoy - y1_antes) < abs(y0_hoy - y0_antes) else "igual"


def bloque_consenso(fotos: dict, fecha_balance: date | None, splits=()) -> dict | None:
    """El consenso de Yahoo de antes del último balance y el de hoy (tarea 504). **Pura**.

    ``fotos`` es ``{'AAAA-MM-DD': {'metrica:periodo': valor}}``, de ``analyst_estimate_snapshots``.
    La foto de antes es la última de un día ANTERIOR al del balance: una del mismo día puede ser
    posterior a un balance antes de la apertura. La de hoy es la última, y tiene que ser posterior al
    día del balance. Lo que va por acción se lleva a la escala de hoy con ``splits``
    (``analysis.consenso_pit``). ``None`` si falta alguna de las dos fotos.
    """
    from analysis.consenso_pit import ajustar_por_split

    if fecha_balance is None or not fotos:
        return None
    dia = fecha_balance.isoformat()
    d_antes = max((d for d in fotos if d < dia), default=None)
    d_hoy = max((d for d in fotos if d > dia), default=None)
    if d_antes is None or d_hoy is None:
        return None
    antes, hoy = fotos[d_antes], fotos[d_hoy]

    def valor(foto, fecha, metrica, periodo):
        v = _float(foto.get(f"{metrica}:{periodo}"))
        return None if v is None else ajustar_por_split([(fecha, v)], list(splits), metrica)[0][1]

    def par(metrica, periodo_antes, periodo_hoy, escala=1.0, nd=2):
        va, vh = valor(antes, d_antes, metrica, periodo_antes), valor(hoy, d_hoy, metrica, periodo_hoy)
        if va is None or vh is None:
            return None
        return {
            "antes": _num(va / escala, nd),
            "hoy": _num(vh / escala, nd),
            "cambio_pct": _num((vh / va - 1) * 100, 1) if va else None,
        }

    out: dict = {"balance": dia, "foto_antes": d_antes, "foto_hoy": d_hoy}
    pt = par("price_target", "current", "current")
    if pt:
        out["precio_objetivo_medio"] = pt
    rec = par("rec_mean", "current", "current")
    if rec:
        out["recomendacion_media"] = {"antes": rec["antes"], "hoy": rec["hoy"]}
    sin_comparar: list[str] = []
    for metrica, clave, nombre, escala, nd in (
        ("eps", "eps", "el EPS", 1.0, 2),
        ("revenue", "ventas_m", "las ventas", 1e6, 0),
    ):
        b: dict = {}
        q = rotacion_trimestre(
            valor(antes, d_antes, metrica, "0q"),
            valor(antes, d_antes, metrica, "+1q"),
            valor(hoy, d_hoy, metrica, "0q"),
        )
        if q == "roto":
            b["trimestre_siguiente_al_reportado"] = par(metrica, "+1q", "0q", escala, nd)
        elif q == "sin_rotar":
            sin_comparar.append(
                f"{nombre} del trimestre: Yahoo todavía da el estimado del trimestre ya reportado"
            )
        elif q == "dudoso":
            sin_comparar.append(
                f"{nombre} del trimestre: no se puede saber si Yahoo ya pasó al trimestre siguiente"
            )
        y = rotacion_anio(
            valor(antes, d_antes, metrica, "0y"),
            valor(antes, d_antes, metrica, "+1y"),
            valor(hoy, d_hoy, metrica, "0y"),
        )
        if y == "igual":
            b["anio_fiscal_en_curso"] = par(metrica, "0y", "0y", escala, nd)
            b["anio_fiscal_siguiente"] = par(metrica, "+1y", "+1y", escala, nd)
        elif y == "roto":
            # Fue el balance del cierre del año: el que era el siguiente es ahora el en curso.
            b["anio_fiscal_en_curso"] = par(metrica, "+1y", "0y", escala, nd)
        elif y == "dudoso":
            sin_comparar.append(
                f"{nombre} del año fiscal: no se puede saber si Yahoo ya pasó al año siguiente"
            )
        b = {k: v for k, v in b.items() if v}
        if b:
            out[clave] = b
    if sin_comparar:
        out["sin_comparar"] = sin_comparar
    return out


def ultimo_balance(balance: dict | None, hoy: date | None = None) -> date | None:
    """El día del último balance ya presentado, del bloque ``balance`` (tarea 504). **Pura**."""
    if not balance:
        return None
    hoy = hoy or date.today()
    fechas = [f.get("fecha") for f in balance.get("sorpresas_eps") or []] + [balance.get("ultimo_conocido")]
    dias = []
    for f in fechas:
        d = _fecha(f)
        if d is not None and d <= hoy:
            dias.append(d)
    return max(dias, default=None)


def consenso_de(ticker: str, balance: dict | None) -> dict | None:
    """``bloque_consenso`` con las fotos de la app y el último balance; nunca levanta."""
    try:
        fecha = ultimo_balance(balance)
        if fecha is None:
            return None
        from data.yahoo_finance import get_split_events
        from database.models import AnalystEstimateSnapshot as Foto
        from database.models import session_scope

        desde = datetime.combine(fecha - timedelta(days=DIAS_FOTOS_ANTES), datetime.min.time())
        fotos: dict = {}
        with session_scope() as s:
            filas = (
                s.query(Foto.snapshot_date, Foto.metric, Foto.period_label, Foto.consensus_value)
                .filter(Foto.ticker == ticker.upper(), Foto.snapshot_date >= desde)
                .all()
            )
        for cuando, metrica, periodo, v in filas:
            fotos.setdefault(str(cuando)[:10], {})[f"{metrica}:{periodo}"] = v
        return bloque_consenso(fotos, fecha, get_split_events(ticker))
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("Consenso de %s para la opinión: falló", ticker)
        return None


def anuales_de(ticker: str) -> list[dict]:
    """``fundamentales_anuales`` del almacén local, sin red. Nunca levanta: sin datos, ``[]``.

    Los splits salen de lo memoizado (``allow_network=False``): la valuación de la pestaña ya los
    pidió con red al analizar el ticker.
    """
    try:
        from data import fundamentos_pit as fp
        from data.yahoo_finance import get_split_events

        manana = (date.today() + timedelta(days=1)).isoformat()
        return fundamentales_anuales(fp.cargar(ticker), manana, get_split_events(ticker, allow_network=False))
    except Exception:
        from config.logging_config import get_logger

        get_logger(__name__).exception("Fundamentales anuales de %s para la opinión: fallaron", ticker)
        return []


# ── La posición real (tarea 421) ─────────────────────────────────────────────

NOTA_CARTERA = (
    "es la cartera real que la persona cargó en la app; lo que operó después de la última "
    "operación registrada, la app no lo sabe"
)
PESO_SOBRE = (
    "el valor de sus acciones en esta cartera: esta acción al precio de la opinión y las demás al "
    "último precio que guardó la app; la app no conoce su caja"
)
NOTA_SPLIT = (
    "Yahoo informa un split posterior a su compra que la cartera no registra: la cantidad y el precio "
    "de entrada están en acciones de antes del split, así que no van, ni la ganancia ni el peso"
)


def bloque_posicion(ticker: str, precio: float, cartera: dict | None, al: date | None = None) -> dict | None:
    """``posicion_usuario``: la posición real de la persona en ``ticker`` (tarea 421). **Pura.**

    ``cartera`` es lo que devuelve ``cartera_de``: ``nombre``, ``posiciones`` (las abiertas, cada una
    ``{"ticker", "cantidad", "precio_entrada", "desde"}``), ``precios`` (``{ticker: precio}``, el
    último guardado) y ``ultima_operacion``. Con ``None`` la app no conoce la posición: no hay bloque.

    La posición del ticker se valúa a ``precio``, el mismo que recibe Claude en el bloque de al lado:
    con el precio guardado, la ganancia y el precio no cerrarían. Las demás, al guardado; la que no
    tiene queda fuera del total del peso y se nombra, en vez de valuarse al costo (la 268 y la 281).

    ``splits_sin_registrar`` (tarea 492, ``{ticker: [(fecha, ratio)]}``): si el ticker atravesó un
    split que la cartera no registra, va que la tiene y por qué faltan los números, sin estimarlos
    (EMBJ habría llegado con −66 % cuando ganaba); otra tenencia en esa situación queda fuera del
    total del peso y se nombra, como la que no tiene precio.
    """
    if cartera is None:
        return None
    t = ticker.upper()
    ultima = cartera.get("ultima_operacion")
    comun = {
        "cartera": cartera.get("nombre"),
        "ultima_operacion_registrada": str(ultima) if ultima else None,
        "nota": NOTA_CARTERA,
    }
    posiciones = cartera.get("posiciones") or []
    propias = [p for p in posiciones if str(p["ticker"]).upper() == t]
    cantidad = sum(float(p["cantidad"]) for p in propias)
    if cantidad <= 0:
        return {"tiene": False, **comun}
    splits = {str(k).upper(): v for k, v in (cartera.get("splits_sin_registrar") or {}).items() if v}
    if t in splits:
        from database.cartera_real import texto_split

        return {
            "tiene": True,
            "split_sin_registrar": [texto_split(d, r) for d, r in splits[t]],
            "nota_split": NOTA_SPLIT,
            **comun,
        }
    entrada = sum(float(p["cantidad"]) * float(p["precio_entrada"]) for p in propias) / cantidad
    desde = min((p["desde"] for p in propias if p.get("desde")), default=None)
    valor = cantidad * float(precio)
    precios = cartera.get("precios") or {}
    otras = [p for p in posiciones if str(p["ticker"]).upper() != t]
    con_split = sorted({p["ticker"] for p in otras if str(p["ticker"]).upper() in splits})
    otras = [p for p in otras if p["ticker"] not in con_split]
    sin_precio = sorted({p["ticker"] for p in otras if not precios.get(p["ticker"])})
    total = valor + sum(
        float(p["cantidad"]) * float(precios[p["ticker"]]) for p in otras if precios.get(p["ticker"])
    )
    out = {
        "tiene": True,
        "cantidad": _num(cantidad, 4),
        "precio_entrada": _num(entrada),
        "ganancia_usd": _num(valor - cantidad * entrada),
        "ganancia_pct": _num((float(precio) / entrada - 1) * 100) if entrada > 0 else None,
        "peso_en_la_cartera_pct": _num(valor / total * 100, 1) if total > 0 else None,
        "peso_sobre": PESO_SOBRE,
        "dias_desde_la_compra_mas_vieja_abierta": (al - desde).days if al and desde else None,
        **comun,
    }
    if sin_precio:
        out["fuera_del_peso_por_no_tener_precio"] = sin_precio
    if con_split:
        out["fuera_del_peso_por_split_sin_registrar"] = con_split
    return out


def cartera_de(nombre: str | None = None) -> dict | None:
    """La cartera real ``nombre`` (por default la de Home, «Mis Acciones») para ``bloque_posicion``.

    Sin red: los precios son el último de ``price_cache`` (``ultimos_precios``, el mismo de Home). Se
    resuelve por **nombre**, como Home, no por id (la 264). ``None`` si no existe o si la lectura
    falla, con el motivo en el log: entonces la opinión va sin posición y el prompt dice qué hacer.

    ``splits_sin_registrar`` (tarea 492) cruza los movimientos de cada tenencia con los splits que
    Yahoo ya contestó en este proceso (``get_split_events`` sin red): los del ticker los pidió la
    valuación de la pestaña al analizarlo, y los de las demás, Home al cargar. Lo que no está
    memoizado no se avisa, que es la conducta de antes.
    """
    from config.logging_config import get_logger

    try:
        from sqlalchemy import func

        from data.yahoo_finance import get_split_events
        from database.cartera_real import (
            CARTERA_HOME,
            esta_abierta,
            movimientos_de,
            splits_sin_registrar,
            ultimos_precios,
        )
        from database.models import Portfolio, Position, Transaction, session_scope

        nombre = nombre or CARTERA_HOME
        with session_scope() as s:
            pf = s.query(Portfolio).filter(Portfolio.name == nombre).first()
            if pf is None:
                get_logger(__name__).warning("Opinión: no existe la cartera «%s»; va sin la posición", nombre)
                return None
            abiertas = [
                p for p in s.query(Position).filter(Position.portfolio_id == pf.id).all() if esta_abierta(p)
            ]
            precios = ultimos_precios(s, [p.ticker for p in abiertas])
            ultima = (
                s.query(func.max(Transaction.date))
                .join(Position, Transaction.position_id == Position.id)
                .filter(Position.portfolio_id == pf.id)
                .scalar()
            )
            splits: dict[str, list] = {}
            for p in abiertas:
                faltan = splits_sin_registrar(
                    movimientos_de([tx for tx in p.transactions if tx.date is not None]),
                    get_split_events(p.ticker, allow_network=False),
                )
                if faltan:
                    splits.setdefault(p.ticker, []).extend(faltan)
            return {
                "nombre": pf.name,
                "posiciones": [
                    {
                        "ticker": p.ticker,
                        "cantidad": float(p.quantity),
                        "precio_entrada": float(p.avg_buy_price),
                        "desde": p.purchase_date.date() if p.purchase_date else None,
                    }
                    for p in abiertas
                ],
                "precios": {t: px for t, (px, _) in precios.items()},
                "ultima_operacion": ultima.date() if ultima else None,
                "splits_sin_registrar": splits,
            }
    except Exception:
        get_logger(__name__).exception("Opinión: no se pudo leer la cartera «%s»; va sin la posición", nombre)
        return None


# Tarea 512: los campos de ``fundamentales_anuales`` que salen de cada concepto que no estuvo desde el
# principio (``fundamentos_pit.LEIDO_DESDE``).
CAMPOS_DE_CONCEPTO: dict[str, tuple[str, ...]] = {
    "caja": ("caja_musd",),
    "capex": ("capex_musd", "flujo_caja_libre_musd", "flujo_caja_libre_menos_sbc_musd"),
    "ganancia_operativa": ("ganancia_operativa_musd", "margen_operativo_pct"),
    "sbc": ("sbc_musd", "flujo_caja_libre_menos_sbc_musd"),
}
NOTA_EXTRANJERA = (
    "emisora extranjera (reporta en IFRS o presenta 20-F/40-F): sus números de EDGAR no están en la "
    "moneda ni en la unidad del precio, así que la app no manda fundamentales, valuación ni múltiplos; "
    "no es que la empresa no los publique"
)
NOTA_INSIDERS_EXTRANJERA = (
    "es una emisora extranjera: sus directivos, en general, no presentan el Form 4 (la sección 16 no "
    "se le aplica), así que que Yahoo no informe operaciones no dice si compraron o vendieron"
)


def extranjera_de(ticker: str) -> bool:
    """¿El almacén de EDGAR de ``ticker`` es de una emisora extranjera? Sin red; nunca levanta (512)."""
    try:
        from data import fundamentos_pit as fp

        fund = fp.cargar(ticker)
        return bool(fund is not None and fund.extranjera)
    except Exception:
        return False


def fundamentales_anuales(fund, fecha: str, splits=None, n: int = ANIOS_FUNDAMENTALES) -> list[dict]:
    """Los últimos ``n`` años fiscales de EDGAR, en millones de USD y márgenes en % (418).

    Del almacén point-in-time de la 382, con lo presentado antes de ``fecha``. El EPS va en la base
    de acciones de hoy (``splits``), como en la valuación. Sin fundamentals, ``[]``.
    """
    if fund is None or getattr(fund, "extranjera", False):
        return []
    ventas = dict(fund.serie("revenue", fecha))
    ganancia = dict(fund.serie("ganancia_neta", fecha))
    bruta = dict(fund.serie("ganancia_bruta", fecha))
    flujo = dict(fund.serie("flujo_operativo", fecha))
    eps = dict(fund.serie("eps_diluido", fecha, splits))
    # Las acciones, como el EPS, en la base de hoy; los de balance son al cierre del año fiscal (440).
    acciones = dict(fund.serie("acciones_diluidas", fecha, splits))
    deuda = dict(fund.serie("deuda_lp", fecha))
    activos = dict(fund.serie("activos", fecha))
    patrimonio = dict(fund.serie("patrimonio", fecha))
    caja = dict(fund.serie("caja", fecha))
    capex = dict(fund.serie("capex", fecha))
    operativa = dict(fund.serie("ganancia_operativa", fecha))
    sbc = dict(fund.serie("sbc", fecha))
    # Tareas 505 y 512: un almacén de antes de que la app leyera un concepto lo tiene null, pero no es
    # que la empresa no lo informe. MARA (almacén del 2026-11-20) iba sin caja ni capex, sin decirlo.
    campos = [c for k, cs in CAMPOS_DE_CONCEPTO.items() if not fund.leyo(k) for c in cs]
    sin_leer = (
        f"el almacén de EDGAR es del {fund.generado or '¿?'}, de antes de que la app leyera "
        f"{', '.join(dict.fromkeys(campos))}: van null aunque el 10-K los informe"
        if campos
        else None
    )
    fines = sorted(set(ventas) | set(ganancia))[-n:]

    def millones(x):
        return None if x is None else _num(x / 1e6, 0)

    def margen(num, den):
        return _num(num / den * 100, 1) if num is not None and den else None

    out = []
    for fin in fines:
        r, g, b = ventas.get(fin), ganancia.get(fin), bruta.get(fin)
        # La PRIMERA presentación: los 10-K siguientes repiten el año como comparativo, y con la
        # última el año fiscal 2023 de MU decía «presentado 2025-10-03».
        presentado = min(
            (x.filed for x in fund.registros if x.end == fin and x.concepto in ("revenue", "ganancia_neta")),
            default=None,
        )
        out.append(
            {
                "fin_anio_fiscal": fin,
                "presentado_por_primera_vez": presentado,
                "ventas_musd": millones(r),
                "ganancia_neta_musd": millones(g),
                "margen_bruto_pct": margen(b, r),
                "margen_neto_pct": margen(g, r),
                "eps_diluido": _num(eps.get(fin)),
                "flujo_operativo_musd": millones(flujo.get(fin)),
                "acciones_diluidas_m": _num(acciones[fin] / 1e6, 1) if fin in acciones else None,
                "deuda_lp_musd": millones(deuda.get(fin)),
                "activos_musd": millones(activos.get(fin)),
                "patrimonio_musd": millones(patrimonio.get(fin)),
                "caja_musd": millones(caja.get(fin)),
                "capex_musd": millones(capex.get(fin)),
                # Sin capex no hay flujo libre: tomarlo como 0 lo inflaría hasta el flujo operativo (441).
                "flujo_caja_libre_musd": (
                    millones(flujo[fin] - capex[fin]) if fin in flujo and fin in capex else None
                ),
                "ganancia_operativa_musd": millones(operativa.get(fin)),
                "margen_operativo_pct": margen(operativa.get(fin), r),
                "sbc_musd": millones(sbc.get(fin)),
                # Sin SBC no se resta nada: con 0 sería el flujo libre entero (505).
                "flujo_caja_libre_menos_sbc_musd": (
                    millones(flujo[fin] - capex[fin] - sbc[fin])
                    if fin in flujo and fin in capex and fin in sbc
                    else None
                ),
            }
        )
    if sin_leer and out:
        out[-1]["sin_leer"] = sin_leer
    return out


def bloque_multiplos(precio, anuales: list[dict] | None, acciones_hoy=None) -> dict | None:
    """Capitalización, precio/ventas y deuda/patrimonio con el último año fiscal de ``anuales`` (440).

    **Puro.** Con ``acciones_hoy`` (las de Yahoo, todas las clases: ``implied_shares`` de
    ``get_company_info``), la capitalización es el precio de hoy por ellas (tarea 502): con las
    diluidas **promedio** del 10-K, la de CRM salía 20% inflada (956 M contra 796 M, tras recomprar
    USD 27.248 M después del cierre). Van también las del 10-K y la diferencia, para que una que no
    cierre se vea (HON: 613 M en el 10-K y 317 M en Yahoo, el 2026-12-11, sin explicar).

    Sin ``acciones_hoy``, las promedio del último año, y la nota lo dice. Sin ninguna de las dos no
    hay capitalización: las de un año anterior, con una dilución como la de MARA (de ~113 a ~355 M
    en cuatro años), serían de otra empresa.
    """
    if not anuales or precio is None:
        return None
    u = anuales[-1]
    acciones, ventas = u.get("acciones_diluidas_m"), u.get("ventas_musd")
    deuda, patrimonio = u.get("deuda_lp_musd"), u.get("patrimonio_musd")
    try:
        hoy_m = float(acciones_hoy) / 1e6 if acciones_hoy else None
    except (TypeError, ValueError):
        hoy_m = None
    if hoy_m is not None and not (math.isfinite(hoy_m) and hoy_m > 0):
        hoy_m = None
    base = hoy_m or acciones
    cap = _num(float(precio) * base, 0) if base else None
    out = {
        "fin_anio_fiscal": u.get("fin_anio_fiscal"),
        "capitalizacion_musd": cap,
        "precio_ventas": _num(cap / ventas, 2) if cap and ventas and ventas > 0 else None,
        # Con el patrimonio negativo el cociente no dice nada (y cambia de signo): no va.
        "deuda_lp_sobre_patrimonio": (
            _num(deuda / patrimonio, 2) if deuda is not None and patrimonio and patrimonio > 0 else None
        ),
    }
    if all(v is None for k, v in out.items() if k != "fin_anio_fiscal"):
        return None
    if hoy_m is not None:
        out["acciones_hoy_m"] = _num(hoy_m, 1)
        out["acciones_promedio_10k_m"] = acciones
        out["acciones_hoy_vs_10k_pct"] = _pct(hoy_m / acciones - 1) if acciones else None
        out["nota"] = (
            "capitalización = precio de hoy × acciones de hoy (Yahoo, todas las clases); "
            "precio_ventas usa las ventas de ese año fiscal. acciones_promedio_10k_m son las "
            "diluidas promedio del año: si difieren mucho de las de hoy, hubo recompras o "
            "emisiones después, o uno de los dos datos está mal"
        )
    else:
        out["nota"] = (
            "capitalización = precio de hoy × acciones diluidas promedio de ese año fiscal, no las de hoy"
        )
    return out


def _zona_et():
    from data.yahoo_finance import market_timezone

    return market_timezone()


def hora_et(cuando: datetime | None, zona=None) -> str | None:
    """``cuando`` (UTC naive, como persiste la app, o con zona) en hora del Este: ``AAAA-MM-DD HH:MM ET``.

    Antes la noticia iba con ``str(cuando)[:10]``: la fecha **UTC**, sin hora. Una nota de las 21 h
    ET salía con la fecha del día siguiente, y una de la preapertura no se distinguía de una del
    cierre (tarea 417). Sin zona resoluble, cae a UTC y lo dice.
    """
    if cuando is None:
        return None
    if cuando.tzinfo is None:
        cuando = cuando.replace(tzinfo=timezone.utc)
    zona = zona if zona is not None else _zona_et()
    if zona is None:
        return cuando.strftime("%Y-%m-%d %H:%M UTC")
    return cuando.astimezone(zona).strftime("%Y-%m-%d %H:%M ET")


def cuando_et(f, zona=None) -> str | None:
    """Cuándo es la noticia ``f``, como lo lee Claude: ``hora_et``. **Pura**.

    La de una fecha sin hora (un 8-K, tarea 511) va con su fecha y ``sin hora``: con ``hora_et``, las
    00:00 UTC de su ``filingDate`` eran las 19:00 ET del día anterior.
    """
    from analysis.news_digest import fecha_sin_hora

    d = fecha_sin_hora(f)
    if d is not None:
        return f"{d.isoformat()}, sin hora"
    return hora_et(f.published_at or f.fetched_at, zona)


def dia_et(f, zona=None) -> str:
    """El día (ET) de la noticia ``f``, ``AAAA-MM-DD``; el de una fecha sin hora, esa fecha (511)."""
    c = cuando_et(f, zona)
    return c[:10] if c else ""


def momento_para_ordenar(f, zona=None) -> datetime:
    """Para ordenar noticias: ``published_at`` o ``fetched_at``. **Pura**.

    Una fecha sin hora (511) va al comienzo de ese día en ET: con sus 00:00 UTC quedaba entre las del
    día anterior, después de una de las 21 h ET y antes de una de las 18 h.
    """
    from analysis.news_digest import fecha_sin_hora

    m = f.published_at or f.fetched_at
    d = fecha_sin_hora(f)
    zona = zona if zona is not None else _zona_et()
    if d is None or zona is None:
        return m or datetime.min
    inicio = datetime.combine(d, datetime.min.time(), tzinfo=zona).astimezone(timezone.utc)
    return inicio if m.tzinfo is not None else inicio.replace(tzinfo=None)


def estado_precio(fecha_ultima: date, obtenido: datetime, zona=None) -> dict:
    """Si el último precio es un cierre o es intradiario, y a qué hora (tarea 417).

    La opinión de MU del 2026-11-11 se pidió a media hora de la apertura: el precio era
    intradiario (+8,5 % en el día) y Claude no podía saberlo; vio −1 % a 5 días y una nota de
    *«+7 % hoy»* y sospechó que los datos estaban desincronizados. La barra es **intradiaria** si es
    del día de ``obtenido`` en ET, en un día hábil, antes del cierre de las 16:00. Los feriados no
    se conocen: un feriado no tiene barra del día, así que cae en *cierre*, que es lo correcto.
    """
    zona = zona if zona is not None else _zona_et()
    if obtenido.tzinfo is None:
        obtenido = obtenido.replace(tzinfo=timezone.utc)
    local = obtenido.astimezone(zona) if zona is not None else obtenido
    sufijo = "ET" if zona is not None else "UTC"
    abierto = fecha_ultima == local.date() and local.weekday() < 5 and (local.hour, local.minute) < _CIERRE_ET
    return {
        "mercado_abierto": abierto,
        "precio_es": "intradiario, el día no cerró" if abierto else f"cierre del {fecha_ultima}",
        "precio_consultado": local.strftime(f"%Y-%m-%d %H:%M {sufijo}"),
    }


def resumen(texto: str | None, maximo: int = MAX_RESUMEN) -> str | None:
    """El resumen de la noticia en una línea y recortado, o ``None`` si la fuente no trae (426) o si lo
    que trae es del sitio y no de la nota (516)."""
    from analysis.news_digest import contenido_de_la_nota

    limpio = contenido_de_la_nota(texto)
    if limpio is None:
        return None
    return limpio if len(limpio) <= maximo else limpio[: maximo - 1].rstrip() + "…"


def noticias_recientes(ticker: str, dias: int = DIAS_NOTICIAS, clasificar=None) -> list[dict]:
    """Las noticias para Claude de los últimos ``dias`` (las que elige ``elegir_noticias``, la 452),
    de la DB, de la más nueva a la más vieja."""
    return noticias_y_cobertura(ticker, dias, clasificar)[0]


def noticias_y_cobertura(
    ticker: str, dias: int = DIAS_NOTICIAS, clasificar=None, bajar=None
) -> tuple[list[dict], dict]:
    """Las noticias para Claude y el bloque ``cobertura_noticias`` (tarea 442).

    Con ``bajar`` (``bajar_noticias`` en la app), si la app no tiene noticias del ticker de las
    últimas ``FRESCURA_NOTICIAS_H`` horas, primero las baja: TTWO y MARA no están en el universo que
    se cosecha y el 2026-11-20 no tenían ninguna.
    """
    from analysis.news_digest import fetch_news_window, harvest_en_curso
    from database.models import utcnow_naive

    ahora = utcnow_naive()
    desde = ahora - timedelta(days=dias)
    filas = fetch_news_window(desde, tickers=[ticker.upper()])
    intento = bajar is not None and hay_que_bajar(filas, ahora)
    bajada = None
    sin_guardar: list = []
    if intento:
        bajada = _como_bajada(bajar(ticker))
        if bajada.nuevas:
            filas = fetch_news_window(desde, tickers=[ticker.upper()])
        elif bajada.traidas:
            # Tarea 498: se bajaron y no se pudieron guardar (el harvest tenía la base): van igual.
            sin_guardar = filas_sin_guardar(bajada.traidas, filas, desde, ahora)
            filas = filas + sin_guardar
    zona = _zona_et()
    noticias, descartadas = _noticias_para_claude(filas, clasificar, zona)
    cobertura = bloque_cobertura(
        filas,
        desde,
        ahora,
        dias=dias,
        intento_bajar=intento,
        bajadas=bajada.nuevas if bajada else None,
        causa_bajar=bajada.causa if bajada else None,
        sin_guardar=len(sin_guardar),
        harvest_en_curso=harvest_en_curso(),
        zona=zona,
        se_mandan=len(noticias),
        descartadas=descartadas,
    )
    return noticias, cobertura


def _noticias_para_claude(filas: list, clasificar, zona) -> tuple[list[dict], int]:
    """Las noticias elegidas, como las recibe Claude, y cuántas se descartaron por su relevancia."""
    from analysis.news_digest import classify_missing

    # Tarea 452: se elige de toda la ventana, así que se clasifica antes de elegir. Lo que qwen todavía
    # no vio lo clasifica ahora, con tope y de la más nueva a la más vieja (la 427); el resto va con la
    # heurística al vuelo (la 406), como en la pestaña Noticias, y el campo `clasificador` lo dice.
    if clasificar is not None:
        filas = clasificar_a_demanda(filas, clasificar)
    filas = classify_missing(filas)
    filas, descartadas = elegir_noticias(filas, zona)
    out = []
    for f in filas:
        out.append(
            {
                "publicada": cuando_et(f, zona),
                "titulo": f.title,
                "resumen": resumen(f.content),
                "tipo": f.event_type,
                "tono_-3_a_3": _num((f.sentiment_score or 0) * 3, 0)
                if f.sentiment_score is not None
                else None,
                "relevancia_0_a_1": relevancia_medida(f),
                "fuente": f.source,
                "clasificador": "heuristica provisional (qwen todavia no la clasifico)"
                if f.provisional
                else f.classified_by,
            }
        )
    return out, descartadas


# ── La cotización de Yahoo, fresca (tarea 453) ──────────────────────────────

# Lo que cambia con el precio y no guarda el cache de 7 días de ``get_company_info``.
# ``implied_shares``: las acciones de hoy, todas las clases, para la capitalización (tarea 502).
CAMPOS_DE_COTIZACION = ("pe_ratio", "eps", "beta", "dividend_yield", "implied_shares")


def completar_cotizacion(company: dict | None, fresca: dict | None) -> dict:
    """``company`` con el P/E, el EPS, la beta y el dividendo de ``fresca``, sin pisar lo demás. **Pura**.

    El ``company`` de la pestaña sale del cache de ``get_company_info`` (nombre, sector, industria):
    con fila vigente, el bloque ``yfinance`` de la 418 no salía (6 de 7 opiniones). Al pedir la
    opinión se consulta a Yahoo de nuevo (``fresco=True``) y se suma sólo lo de cotización: si Yahoo
    no contesta, ``fresca`` es el nombre pelado y no tiene que tapar el nombre ni el sector.
    """
    out = dict(company or {})
    for k in CAMPOS_DE_COTIZACION:
        v = (fresca or {}).get(k)
        if v is not None:
            out[k] = v
    return out


# ── Qué noticias van (tarea 452) ─────────────────────────────────────────────

# Con 0,2 o menos la noticia casi siempre trata de otra empresa: no va, y se cuenta. qwen mide a la
# vez pertenencia y peso, y cerca del 3 % de las descartadas son de la empresa (tarea 518).
RELEVANCIA_DE_OTRA = 0.2
# La que no midió un modelo (la heurística) no se descarta, ni le gana a una medida alta.
_RELEVANCIA_DESCONOCIDA = 0.5
# Tarea 503: un día con mucho más volumen que el resto (el del balance) aporta hasta
# ``CUPO_DIA_CARGADO`` por ronda. Cargado es tener al menos ``DIA_CARGADO_FACTOR`` veces la mediana
# de noticias por día de la ventana, y no menos de ``DIA_CARGADO_MINIMO``. CRM el 2026-12-11: 71 y
# 38 noticias el 3 y el 2/12, con una mediana de 9.
CUPO_DIA_CARGADO = 3
DIA_CARGADO_FACTOR = 3.0
DIA_CARGADO_MINIMO = 10
# Los que la taxonomía rotula de poca señal: a igual relevancia, no ganan por ser de un tema nuevo.
TIPOS_DE_POCA_SENAL = frozenset({"stock_movement", "macro_sector", "other"})


def elegir_noticias(filas: list, zona=None, maximo: int = MAX_NOTICIAS) -> tuple[list, int]:
    """Las ``maximo`` noticias para Claude, y cuántas se descartaron por su relevancia. **Pura**.

    Iban las más nuevas: el 2026-11-23 NVDA tenía 933 en la ventana, las 15 salieron de ese día —7 de
    otras empresas— y quedaron afuera la renuncia del CEO y las investigaciones de los días previos,
    con relevancia 1,0. Ahora, fuera las de relevancia medida ≤ ``RELEVANCIA_DE_OTRA``; del resto, por
    rondas, la más relevante todavía no elegida de cada día (ET), del día más nuevo al más viejo, hasta
    ``maximo``. Salen de la más nueva a la más vieja, como antes.

    **Tarea 503.** Con un lugar por día y el desempate por hora, de las ~20 noticias que explicaban la
    caída de CRM tras el balance del 2026-12-02 (la guía del 4.º trimestre, el cRPO) no llegó ninguna:
    del 2/12 fue la más nueva de las de relevancia 1,0, un resumen de la llamada. Ahora:

    - Dentro de cada día, a igual relevancia, va primero la de un tipo de evento que el día todavía no
      tiene (salvo ``TIPOS_DE_POCA_SENAL``), y después la más nueva. La primera de cada día sigue
      siendo la más relevante.
    - Un día cargado (ver ``CUPO_DIA_CARGADO``) aporta hasta tres por ronda. Si no alcanzan los
      lugares, se quedan afuera los días más viejos.
    """

    def momento(f):
        return momento_para_ordenar(f, zona)

    def relevancia(f) -> float:
        r = relevancia_medida(f)
        return _RELEVANCIA_DESCONOCIDA if r is None else r

    descartadas = 0
    por_dia: dict[str, list] = {}
    for f in filas:
        r = relevancia_medida(f)
        if r is not None and r <= RELEVANCIA_DE_OTRA:
            descartadas += 1
            continue
        # Tarea 511: un 8-K, en el día de su fecha, no en el anterior.
        por_dia.setdefault(dia_et(f, zona), []).append(f)
    for d, lista in por_dia.items():
        por_dia[d] = _ordenar_el_dia(lista, relevancia, momento)
    mediana = statistics.median(len(v) for v in por_dia.values()) if por_dia else 0
    cargado = max(DIA_CARGADO_MINIMO, DIA_CARGADO_FACTOR * mediana)
    cupo = {d: CUPO_DIA_CARGADO if len(v) >= cargado else 1 for d, v in por_dia.items()}
    dias = sorted(por_dia, reverse=True)
    elegidas: list = []
    ronda = 0
    while len(elegidas) < maximo:
        tanda = [f for d in dias for f in por_dia[d][ronda * cupo[d] : (ronda + 1) * cupo[d]]]
        if not tanda:
            break
        elegidas.extend(tanda[: maximo - len(elegidas)])
        ronda += 1
    elegidas.sort(key=momento, reverse=True)
    return elegidas, descartadas


def _ordenar_el_dia(lista: list, relevancia, momento) -> list:
    """Las noticias de un día en el orden en que se eligen (tarea 503). **Pura**.

    De a una: la más relevante; a igual relevancia, la de un tipo que todavía no salió (salvo los de
    poca señal); y después, la más nueva.
    """
    orden: list = []
    usados: set = set()
    resto = list(lista)
    while resto:
        mejor = max(
            resto,
            key=lambda f: (
                relevancia(f),
                f.event_type not in usados and f.event_type not in TIPOS_DE_POCA_SENAL,
                momento(f),
            ),
        )
        orden.append(mejor)
        usados.add(mejor.event_type)
        resto.remove(mejor)
    return orden


# La heurística no mide relevancia: usa su confianza (0,20 sin pista), y el prompt dice que con 0,2
# o menos la noticia es de otra empresa. Con ese número, Claude descartaba toda noticia provisional
# (14 de 15 en NVDA el 2026-11-20): va null y el prompt lo explica (tarea 449).
_SIN_RELEVANCIA_MEDIDA = frozenset({"heuristic", "fallback"})


def relevancia_medida(f) -> float | None:
    """La relevancia de la fila si la midió un modelo; ``None`` si es de la heurística."""
    if getattr(f, "provisional", False) or (f.classified_by or "") in _SIN_RELEVANCIA_MEDIDA:
        return None
    return _num(f.relevance, 2)


# ── Noticias a demanda y su cobertura (tarea 442) ───────────────────────────

# Las fuentes del harvest de la app menos la SEC: las 8-K se le piden a EDGAR con el User-Agent de
# contacto y quedan para el harvest; el consenso lo junta la nube (la 356).
FUENTES_A_DEMANDA = ("yfinance_news", "finnhub")
TOPE_BAJAR_NOTICIAS_S = 20.0
# Si la más nueva tiene más que esto, se bajan. Un ticker del universo tiene el harvest horario; la
# opinión de MSFT del 2026-11-20, pedida a mitad del harvest, tenía la más nueva del 11/11.
FRESCURA_NOTICIAS_H = 24


@dataclass(frozen=True)
class Bajada:
    """Lo que dejó ``bajar_noticias`` (tarea 498).

    ``nuevas`` son las que guardó (``None``: no se guardó nada). ``traidas``, lo que trajeron las
    fuentes, guardado o no. ``causa`` dice por qué no se guardó, o ``None`` si se guardó:
    ``sin_respuesta`` (sin red, pasado el tope o una fuente que falló), ``base_ocupada`` (el lock de
    SQLite: el harvest escribiendo) o ``error_al_guardar``.
    """

    nuevas: int | None
    traidas: tuple = ()
    causa: str | None = None


def _como_bajada(x) -> Bajada:
    """Lo que devuelve ``bajar`` como ``Bajada``; un ``bajar`` falso puede dar el entero de antes."""
    if isinstance(x, Bajada):
        return x
    return Bajada(None, causa="sin_respuesta") if x is None else Bajada(int(x))


def bajar_noticias(ticker: str, *, collector=None, tope_s: float = TOPE_BAJAR_NOTICIAS_S) -> Bajada:
    """Baja las noticias de ``ticker`` con las fuentes del harvest y las guarda en ``news_events``.

    Con el mismo dedup del harvest (``insert_news_if_new``, como la importación de la nube), así
    las ve la pestaña Noticias y las clasifica qwen. Nunca levanta. **Red: sí**; corre en el worker de
    la opinión.

    Si guardar choca con otro escritor (el harvest diario, tarea 498), devuelve lo traído igual, con la
    causa: la opinión las usa sin guardar, y la próxima vez que se pida se vuelven a bajar.
    """
    from config.logging_config import get_logger

    log = get_logger(__name__)
    try:
        from data.guardar_recolectado import insert_news_if_new
        from data.news_sources import collect_all
        from data.yahoo_finance import _is_sqlite_locked, _run_with_timeout
        from database.models import session_scope

        res = _run_with_timeout(
            collector or collect_all,
            ticker.upper(),
            set(FUENTES_A_DEMANDA),
            timeout=tope_s,
            default=None,
            retries=0,
        )
        if res is None:
            return Bajada(None, causa="sin_respuesta")
        traidas = tuple(res.news)
        try:
            nuevas = 0
            vistos: set[str] = set()
            urls: set[str] = set()
            with session_scope() as s:
                for item in traidas:
                    nuevas += bool(insert_news_if_new(s, item, vistos, urls))
        except Exception as e:
            if _is_sqlite_locked(e):
                log.warning(
                    "Noticias de %s a demanda: %d bajadas, sin guardar: la base estaba ocupada (%s)",
                    ticker.upper(),
                    len(traidas),
                    e.__class__.__name__,
                )
                return Bajada(None, traidas, "base_ocupada")
            log.exception("Noticias de %s a demanda: %d bajadas, sin guardar", ticker.upper(), len(traidas))
            return Bajada(None, traidas, "error_al_guardar")
        log.info("Noticias de %s a demanda: %d nuevas", ticker.upper(), nuevas)
        return Bajada(nuevas, traidas)
    except Exception:
        log.exception("Noticias de %s a demanda: falló", ticker)
        return Bajada(None, causa="sin_respuesta")


def filas_sin_guardar(items, filas: list, desde: datetime, ahora: datetime) -> list:
    """Lo bajado que no se pudo guardar, como filas de la ventana (tarea 498). **Puro**.

    Van sin ``id`` (no están en la base) y vistas ``ahora``. Quedan afuera las que ya están en
    ``filas`` (misma URL o mismo título) y las fechadas fuera de la ventana, como en
    ``fetch_news_window``.
    """
    from analysis.news_digest import _Row

    urls = {f.url for f in filas if f.url}
    titulos = {(f.title or "").strip().lower() for f in filas}
    out: list = []
    for it in items:
        titulo = (it.title or "").strip().lower()
        if (it.url and it.url in urls) or titulo in titulos:
            continue
        cuando = it.published_at
        if cuando is not None and cuando.tzinfo is not None:
            cuando = cuando.astimezone(timezone.utc).replace(tzinfo=None)
        if cuando is not None and not (desde <= cuando <= ahora):
            continue
        titulos.add(titulo)
        if it.url:
            urls.add(it.url)
        out.append(
            _Row(
                id=None,
                ticker=it.ticker.upper(),
                title=it.title,
                source=it.source,
                url=it.url,
                published_at=cuando,
                event_type=None,
                sentiment=None,
                classifier_confidence=None,
                content=it.content,
                fetched_at=ahora,
            )
        )
    return out


def _momentos(filas) -> list[datetime]:
    return sorted(m for f in filas if (m := f.published_at or f.fetched_at) is not None)


def hay_que_bajar(filas, ahora: datetime, frescura_h: float = FRESCURA_NOTICIAS_H) -> bool:
    """Sin noticias, o con la más nueva de hace más de ``frescura_h`` horas. **Puro**."""
    momentos = _momentos(filas)
    return not momentos or ahora - momentos[-1] > timedelta(hours=frescura_h)


# Tarea 498: por qué no se guardó lo bajado, dicho como lo lee Claude. Antes la nota decía «sin red»
# también cuando era el lock (AV, el 2026-12-09).
_POR_QUE_NO_SE_GUARDARON = {
    "base_ocupada": "la base estaba ocupada: el harvest de noticias del día estaba escribiendo",
    "error_al_guardar": "error de la base al guardar",
}


def bloque_cobertura(
    filas,
    desde: datetime,
    ahora: datetime,
    *,
    dias: int,
    intento_bajar: bool = False,
    bajadas: int | None = None,
    causa_bajar: str | None = None,
    sin_guardar: int = 0,
    harvest_en_curso: bool = False,
    zona=None,
    se_mandan: int | None = None,
    descartadas: int = 0,
) -> dict:
    """Qué noticias tiene la app del ticker en la ventana y de qué días (ET). **Puro** (442).

    ``dias_sin_noticias`` son los días de la ventana sin ninguna en la app: con un ticker muy cubierto,
    el tope de ítems por pedido de las fuentes no llega a los más viejos (MSFT, del 12 al 17/11).
    ``bajadas`` es lo que se bajó al pedir (``None``: no se pudo); sólo va si se intentó.
    ``causa_bajar`` es la ``Bajada.causa``, y ``sin_guardar`` cuántas de ``filas`` se bajaron y no se
    pudieron guardar (tarea 498): la nota dice la causa real, no «sin red» para todo.
    ``se_mandan`` y ``descartadas`` salen de ``elegir_noticias`` (la 452); sin ``se_mandan``, el tope.
    """
    momentos = _momentos(filas)
    out: dict = {
        "ventana_dias": dias,
        "en_la_ventana": len(filas),
        "se_mandan": min(len(filas), MAX_NOTICIAS) if se_mandan is None else se_mandan,
    }
    if descartadas:
        out["descartadas_por_relevancia"] = descartadas
    if momentos:
        # Tarea 511: un 8-K cuenta en el día de su fecha, y la más vieja o la más nueva lo dicen sin hora.
        fechadas = sorted(
            (f for f in filas if (f.published_at or f.fetched_at) is not None),
            key=lambda f: momento_para_ordenar(f, zona),
        )
        con = {dia_et(f, zona) for f in fechadas}
        d0 = date.fromisoformat(hora_et(desde, zona)[:10])
        d1 = date.fromisoformat(hora_et(ahora, zona)[:10])
        rango = [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
        out["mas_vieja"] = cuando_et(fechadas[0], zona)
        out["mas_nueva"] = cuando_et(fechadas[-1], zona)
        out["dias_sin_noticias"] = [d for d in rango if d not in con]
        nota = (
            "se mandan las más relevantes de cada día, repartidas entre los días de la ventana (no las "
            "más nuevas), de temas distintos a igual relevancia, y hasta tres de un día con muchas más "
            "noticias que el resto; sin las de relevancia 0,2 o menos, casi todas de otras empresas; un día "
            "sin noticias en la app no es un día sin noticias"
        )
    elif intento_bajar and bajadas is None and causa_bajar in (None, "sin_respuesta"):
        nota = (
            f"la app no tiene noticias de este ticker de los últimos {dias} días, y al pedir la "
            "opinión no se pudieron bajar (sin red o sin respuesta de las fuentes)"
        )
    elif intento_bajar:
        nota = f"las fuentes de la app no trajeron noticias de este ticker de los últimos {dias} días"
    else:
        nota = f"la app no tiene noticias de este ticker de los últimos {dias} días"
    if intento_bajar:
        out["bajadas_al_pedir"] = bajadas
    if sin_guardar:
        out["bajadas_sin_guardar"] = sin_guardar
        nota += (
            f"; {sin_guardar} se bajaron al pedir la opinión y la app no las pudo guardar "
            f"({_POR_QUE_NO_SE_GUARDARON.get(causa_bajar, 'error al guardar')}): van igual, clasificadas "
            "por la heurística"
        )
    if harvest_en_curso:
        out["harvest_en_curso"] = True
        nota += "; el harvest de noticias del día estaba corriendo: las de hoy pueden no estar todavía"
    out["nota"] = nota
    return out


# ── Clasificar a demanda (tarea 427) ─────────────────────────────────────────

# qwen tarda ~3 s por noticia (la 413). Con 15 pendientes son ~45 s, que se suman a los ~15 s de la
# opinión; pasado el tope se manda la heurística, rotulada, como antes. Una llamada que ya arrancó
# puede pasarse del tope hasta su propio timeout.
TOPE_CLASIFICAR_S = 45.0
TIMEOUT_POR_NOTICIA_S = 20.0


def clasificador_a_demanda():
    """El clasificador del pipeline diario (``hybrid-ollama`` con el mismo modelo), con un timeout corto."""
    from analysis.news_digest import DEFAULT_CLASSIFY_MODEL
    from data.catalyst_classifier import classify, make_hybrid_backend, make_ollama_backend

    backend = make_hybrid_backend(
        llm_backend=make_ollama_backend(model=DEFAULT_CLASSIFY_MODEL, timeout=TIMEOUT_POR_NOTICIA_S)
    )
    return lambda titulo, contenido, fuente, ticker: classify(
        titulo, contenido, fuente, ticker, backend=backend
    )


def _guardar_clasificacion(news_id: int, c) -> None:
    """Lo mismo que guarda el classify diario (``scripts/classify_catalysts._persistir``), para una fila."""
    from database.models import NewsEvent, session_scope, utcnow_naive

    with session_scope() as s:
        ev = s.get(NewsEvent, news_id)
        if ev is None:
            return
        ev.event_type = c.event_type
        ev.sentiment = c.sentiment
        ev.classifier_confidence = c.confidence
        ev.classified_at = utcnow_naive()
        ev.classified_by = c.classifier
        ev.sentiment_score = c.sentiment_score
        ev.relevance = c.relevance


def clasificar_a_demanda(
    filas: list,
    clasificar,
    *,
    tope_s: float = TOPE_CLASIFICAR_S,
    reloj=time.monotonic,
    guardar=_guardar_clasificacion,
) -> list:
    """Clasifica con el modelo las ``filas`` que todavía no tienen su clasificación, y la guarda.

    Pendiente es sin clasificar o con el respaldo de un LLM caído (``fallback``, la 436). Las de
    ``sec_8k`` no: las clasifica la heurística por diseño. Si el modelo no contesta (devuelve la
    heurística o el respaldo), no se insiste con las demás; pasado ``tope_s``, tampoco. Lo que queda
    sin clasificar sigue a ``classify_missing``, rotulado provisional como antes. Guardar sirve
    también a la pestaña Noticias. Nunca levanta.
    """
    from dataclasses import replace

    from data.catalyst_classifier import RESPALDO

    limite = reloj() + tope_s
    caido = False
    out = []
    for f in filas:
        pendiente = (f.event_type is None or f.classified_by == RESPALDO) and f.source != "sec_8k"
        if not pendiente or caido or reloj() >= limite:
            out.append(f)
            continue
        try:
            c = clasificar(f.title, f.content, f.source, f.ticker)
        except Exception:
            c = None
        if c is None or c.classifier in ("heuristic", RESPALDO):
            caido = True
            out.append(f)
            continue
        try:
            if f.id is not None:  # tarea 498: una bajada sin guardar no está en la base
                guardar(f.id, c)
        except Exception:
            from config.logging_config import get_logger

            get_logger(__name__).exception("No se pudo guardar la clasificación de la noticia %s", f.id)
        out.append(
            replace(
                f,
                event_type=c.event_type,
                sentiment=c.sentiment,
                classifier_confidence=c.confidence,
                sentiment_score=c.sentiment_score,
                classified_by=c.classifier,
                relevance=c.relevance,
                provisional=False,
            )
        )
    return out


# ── Los pares (tarea 420) ────────────────────────────────────────────────────

MAX_PARES = 5
# Un par cuya serie termina más de estos días antes que la del ticker no entra: el cache guarda
# tickers que nadie refresca (el 2026-11-20, 20 de 158 terminaban entre agosto y octubre), y sus
# retornos serían de otra ventana.
MAX_DESFASE_DIAS = 5
# Los índices, para separar lo que le pasa a la empresa de lo que le pasa al mercado (la opinión de
# MSFT del 2026-11-20 lo pidió: «para saber si la caída es de Microsoft o de todo el mercado»).
INDICES = ("SPY", "QQQ")
# El ETF del sector: SPDR por sector de Yahoo, y SOXX para semiconductores, que es la que pidió la
# opinión de MU (sus pares de memoria se movían ±25 %).
ETF_POR_INDUSTRIA = {"Semiconductors": "SOXX", "Semiconductor Equipment & Materials": "SOXX"}
ETF_POR_SECTOR = {
    "Technology": "XLK",
    "Communication Services": "XLC",
    "Consumer Cyclical": "XLY",
    "Consumer Defensive": "XLP",
    "Energy": "XLE",
    "Financial Services": "XLF",
    "Healthcare": "XLV",
    "Industrials": "XLI",
    "Basic Materials": "XLB",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
}


# Tarea 446: cuando la industria de Yahoo no dice nada del negocio. MARA es una minera de bitcoin y
# Yahoo la pone en *Capital Markets*: con la 420 recibía GS, MS y SCHW (2026-11-20). TTWO no tenía
# ningún par de su industria en el cache. Cada entrada dice por qué; se agregan a mano.
PARES_A_MANO: dict[str, tuple[tuple[str, ...], str]] = {
    "MARA": (
        ("RIOT", "CLSK", "CIFR", "HUT"),
        "minera de bitcoin; Yahoo la pone en Capital Markets, con los bancos de inversión",
    ),
    "TTWO": (
        ("RBLX", "NTDOY"),
        "videojuegos; el cache no tenía ningún par de su industria (EA dejó de cotizar en 2026)",
    ),
}
REFERENCIA_A_MANO: dict[str, tuple[str, str]] = {
    "MARA": ("BTC-USD", "su ingreso es el bitcoin que mina; su precio lo sigue"),
}


def _retornos(serie, fechas=None) -> dict | None:
    """Retorno a 5 y 20 ruedas de una serie ``[(día, cierre)]``, contra cierres; ``None`` si es corta.

    Con ``fechas`` —las ruedas del ticker de la opinión, ascendentes— las ruedas son **las del
    ticker** (tarea 497): cada retorno va del cierre en o antes de la rueda que está 5 o 20 antes de
    la última, al cierre en o antes de esa última, y ``desde`` dice de qué día es el de arranque.
    Contadas en filas de la propia serie, la referencia de MARA (BTC-USD, que cotiza los siete días)
    cubría 20 días corridos donde MARA cubría 29, bajo el mismo «20d»; y un día sin cierre en el
    medio corría el arranque. Un cierre a más de ``MAX_DESFASE_DIAS`` de la rueda que busca no se
    toma: sería otra ventana. Sin ``fechas``, en filas de la propia serie.
    """
    if not serie:
        return None
    if not fechas:
        if len(serie) < 6:
            return None
        ultimo = serie[-1][1]
        out = {"al": serie[-1][0], "5d": _pct(ultimo / serie[-6][1] - 1)}
        out["20d"] = _pct(ultimo / serie[-21][1] - 1) if len(serie) >= 21 else None
        return out
    dias = [str(d)[:10] for d, _ in serie]
    ruedas = [str(f)[:10] for f in fechas]

    def cierre_en_o_antes(dia: str) -> int | None:
        i = bisect.bisect_right(dias, dia) - 1
        if i < 0 or (date.fromisoformat(dia) - date.fromisoformat(dias[i])).days > MAX_DESFASE_DIAS:
            return None
        return i

    fin = cierre_en_o_antes(ruedas[-1])
    if fin is None:
        return None
    out = {"al": serie[fin][0]}
    desde = {}
    for clave, n in (("5d", 5), ("20d", 20)):
        i = cierre_en_o_antes(ruedas[-1 - n]) if len(ruedas) > n else None
        out[clave] = None if i is None else _pct(serie[fin][1] / serie[i][1] - 1)
        desde[clave] = None if i is None else serie[i][0]
    if out["5d"] is None:
        return None
    out["desde"] = desde
    return out


def _ruedas(df) -> list[str] | None:
    """Los días del frame del ticker (``YYYY-MM-DD``); ``None`` sin frame."""
    try:
        return [str(i.date()) if hasattr(i, "date") else str(i)[:10] for i in df.index]
    except (AttributeError, TypeError):
        return None


def _desfase(serie, al: str | None) -> int | None:
    """Días entre el último cierre de ``serie`` y ``al``; ``None`` sin ``al`` o sin serie."""
    if not serie or not al:
        return None
    try:
        return (date.fromisoformat(al[:10]) - date.fromisoformat(str(serie[-1][0])[:10])).days
    except ValueError:
        return None


def _al_dia(serie, al: str | None) -> bool:
    d = _desfase(serie, al)
    return bool(serie) and (d is None or d <= MAX_DESFASE_DIAS)


def bloque_pares(
    ticker: str,
    industria,
    sector,
    universo: dict,
    series,
    maximo: int = MAX_PARES,
    *,
    referencia=None,
    al: str | None = None,
    fechas=None,
) -> dict | None:
    """Los retornos de hasta ``maximo`` pares de la **misma industria**, del ETF del sector y de los
    índices. **Puro**.

    ``universo`` es ``{ticker: (sector, industria)}``; ``series(t)`` devuelve los cierres guardados de
    un par (``[(día, cierre)]`` o ``None``) y ``referencia(t)`` los del ETF y los índices (por defecto,
    ``series``; en la app los baja si faltan). ``al`` es el día de la última barra del ticker: lo que
    termine más de ``MAX_DESFASE_DIAS`` antes no entra. ``fechas`` son las ruedas del ticker: con
    ellas, las 5 y 20 ruedas de cada retorno son las suyas (tarea 497; ver ``_retornos``). Por industria y no por sector: en *Technology*
    entran el software y los semiconductores juntos, y a MU no le dice nada cómo se mueve Microsoft.
    ``None`` si no hay nada.
    """
    referencia = referencia or series
    propio = ticker.upper()
    industria = None if not industria or industria == "N/A" else industria
    pares = []
    a_mano = PARES_A_MANO.get(propio)
    # Los pares a mano no están en el universo guardado: se piden como el ETF (y se bajan si faltan).
    for t in a_mano[0][:maximo] if a_mano else ():
        serie = referencia(t)
        r = _retornos(serie, fechas) if _al_dia(serie, al) else None
        if r is not None:
            pares.append({"ticker": t, **r})
    for t in sorted(universo) if industria and not a_mano else ():
        if t == propio or universo[t][1] != industria:
            continue
        serie = series(t)
        r = _retornos(serie, fechas) if _al_dia(serie, al) else None
        if r is not None:
            pares.append({"ticker": t, **r})
        if len(pares) >= maximo:
            break

    def _de_referencia(t):
        if t == propio:
            return None
        serie = referencia(t)
        r = _retornos(serie, fechas) if _al_dia(serie, al) else None
        return None if r is None else {"ticker": t, **r}

    etf_t = ETF_POR_INDUSTRIA.get(industria or "") or ETF_POR_SECTOR.get(sector or "")
    etf = _de_referencia(etf_t) if etf_t else None
    indices = [x for x in map(_de_referencia, INDICES) if x is not None]
    ref = None
    if propio in REFERENCIA_A_MANO:
        ref_t, motivo = REFERENCIA_A_MANO[propio]
        ref = _de_referencia(ref_t)
        if ref is not None:
            ref["motivo"] = motivo
    if not pares and etf is None and not indices and ref is None:
        return None
    out = {
        "industria": industria,
        "nota": (
            "retornos contra cierres, en las ruedas de la empresa: desde dice el día de arranque de "
            "cada uno y al el de llegada. pares: los tickers de la misma industria que la app tiene "
            "guardados, no la industria entera; etf_del_sector e indices: para separar lo de la "
            "empresa de lo del sector y del mercado"
        ),
        "pares": pares,
        "etf_del_sector": etf,
        "indices": indices,
    }
    if a_mano:
        out["pares_a_mano"] = a_mano[1]
    if ref is not None:
        out["referencia"] = ref
    return out


def _dato(x) -> str | None:
    return None if not x or x == "N/A" else str(x)


def _ultimo_dia(df) -> str | None:
    try:
        i = df.index[-1]
    except (AttributeError, IndexError, TypeError):
        return None
    return str(i.date()) if hasattr(i, "date") else str(i)[:10]


def _bajar_al_cache(t: str) -> None:
    """Baja la serie de ``t`` con el período del scan y la deja en el cache (``get_historical_data``).

    El mismo período que el scan: para SPY, que el scan baja como benchmark, es el mismo frame.
    """
    from data.yahoo_finance import get_historical_data
    from paper_trading.engine import _resolve_history_period

    get_historical_data(t, period=_resolve_history_period(), interval="1d")


def pares_de(ticker: str, company: dict | None, df=None, bajar=_bajar_al_cache) -> dict | None:
    """El bloque ``pares``: la industria de ``company_info_cache`` y los cierres del cache de precios.

    Los pares salen sólo del cache (sin red). El ETF del sector y los índices se bajan con ``bajar``
    cuando el cache no los tiene o termina antes que el ticker (``df``): si no, el ETF no saldría
    nunca (el 2026-11-20 el cache tenía SPY y ningún ETF). Corre en el worker de la opinión, no en el
    hilo de la GUI. ``None`` si falla o no hay nada.
    """
    from config.logging_config import get_logger

    try:
        from data import historical_series
        from database.models import CompanyInfoCache, session_scope

        def guardada(t):
            # Una sesión por lectura, y no una abierta durante las bajadas. La conexión de la sesión y
            # no el archivo por fuera: así lee la misma DB que la app (y en los tests, la de memoria).
            with session_scope() as s:
                return historical_series.close_series(s.connection().connection.dbapi_connection, t)

        with session_scope() as s:
            universo = {f.ticker.upper(): (f.sector, f.industry) for f in s.query(CompanyInfoCache).all()}
        guardado = universo.get(ticker.upper(), (None, None))
        # `get_company_info` devuelve "N/A" cuando Yahoo no tiene el dato: eso no es una industria.
        industria = _dato((company or {}).get("industry")) or _dato(guardado[1])
        sector = _dato((company or {}).get("sector")) or _dato(guardado[0])
        al = _ultimo_dia(df)

        def de_referencia(t):
            serie = guardada(t)
            desfase = _desfase(serie, al)
            if serie and (desfase is None or desfase <= 0):
                return serie
            try:
                bajar(t)
            except Exception:
                get_logger(__name__).warning("Pares: no se pudo bajar %s", t, exc_info=True)
                return serie
            return guardada(t)

        return bloque_pares(
            ticker, industria, sector, universo, guardada, referencia=de_referencia, al=al, fechas=_ruedas(df)
        )
    except Exception:
        get_logger(__name__).exception("Pares de %s para la opinión: falló", ticker)
        return None


# ── La llamada ───────────────────────────────────────────────────────────────


def comando(exe: str, modelo: str = MODELO) -> list[str]:
    """Los argumentos de ``claude -p``, aislados (ver el docstring del módulo)."""
    return [
        exe,
        "-p",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(ESQUEMA, ensure_ascii=False),
        "--system-prompt",
        SYSTEM_PROMPT,
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--no-session-persistence",
        "--model",
        modelo,
    ]


# Lo que se saca del entorno del proceso: las credenciales de API (le ganan al login de la
# suscripción) y las variables de una sesión de Claude Code (autentican por la sesión padre).
_SIN_ESTAS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
_SIN_PREFIJO = ("CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_AGENT_SDK")


def entorno(base: dict | None = None) -> dict:
    """El entorno con que se lanza ``claude``: el de la app, sin credenciales de API ni sesión."""
    base = dict(os.environ if base is None else base)
    return {
        k: v
        for k, v in base.items()
        if k.upper() not in _SIN_ESTAS and not k.upper().startswith(_SIN_PREFIJO)
    }


def carpeta_neutra() -> Path:
    """Una carpeta fuera del repo, para que Claude Code no cargue el ``CLAUDE.md`` del proyecto."""
    d = Path(tempfile.gettempdir()) / "finanzias_opinion_claude"
    d.mkdir(parents=True, exist_ok=True)
    return d


def validar(salida: dict) -> dict:
    """La opinión de ``structured_output``, chequeada contra el esquema (el CLI ya valida; esto
    es la red por si una versión futura cambia el formato). Levanta ``OpinionError``."""
    op = salida.get("structured_output")
    if not isinstance(op, dict):
        raise OpinionError("Claude respondió sin el formato pedido (no hay structured_output).")
    if op.get("recomendacion") not in RECOMENDACIONES:
        raise OpinionError(f"Recomendación inválida: {op.get('recomendacion')!r}.")
    conf = op.get("confianza")
    if not isinstance(conf, int) or not 0 <= conf <= 100:
        raise OpinionError(f"Confianza inválida: {conf!r}.")
    if not isinstance(op.get("tesis"), str) or not op["tesis"].strip():
        raise OpinionError("La opinión vino sin tesis.")
    for k in ("riesgos", "cambiaria_opinion", "datos_faltantes"):
        if not isinstance(op.get(k), list) or not all(isinstance(x, str) for x in op[k]):
            raise OpinionError(f"El campo {k} no es una lista de textos.")
    return op


def pedir_opinion(
    datos: dict,
    *,
    exe: str | None = None,
    modelo: str = MODELO,
    timeout_s: float = TIMEOUT_S,
    runner=subprocess.run,
) -> Opinion:
    """Le pide la opinión a Claude Code y la devuelve validada. Levanta ``OpinionError``."""
    exe = exe or ubicar_claude()
    if not exe:
        raise OpinionError(
            "No se encontró Claude Code (ni en el PATH ni en la extensión de VS Code). "
            "Instalalo o indicá su ruta en la variable FINANZIAS_CLAUDE_EXE."
        )
    pregunta = "Estos son los datos de la acción. Dame tu opinión con el formato pedido.\n\n" + json.dumps(
        datos, ensure_ascii=False, indent=1
    )
    inicio = time.monotonic()
    try:
        proc = runner(
            comando(exe, modelo),
            input=pregunta,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_s,
            cwd=str(carpeta_neutra()),
            env=entorno(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as e:
        raise OpinionError(f"Claude no respondió en {timeout_s:.0f} s.") from e
    except OSError as e:
        raise OpinionError(f"No se pudo ejecutar Claude Code: {e}") from e
    segundos = time.monotonic() - inicio
    try:
        salida = json.loads(proc.stdout or "")
    except json.JSONDecodeError as e:
        detalle = (proc.stderr or proc.stdout or "").strip()[:300]
        raise OpinionError(f"Claude Code no devolvió JSON (código {proc.returncode}): {detalle}") from e
    if salida.get("is_error") or proc.returncode != 0:
        detalle = str(salida.get("result") or proc.stderr or "")[:300]
        if "401" in detalle or "authenticat" in detalle.lower():
            detalle += (
                " — Claude Code no pudo entrar con tu login de claude.ai: abrí Claude Code una vez "
                "y verificá que estés logueado."
            )
        raise OpinionError(f"Claude Code devolvió un error: {detalle}")
    op = validar(salida)
    return Opinion(
        recomendacion=op["recomendacion"],
        confianza=op["confianza"],
        tesis=op["tesis"].strip(),
        riesgos=list(op["riesgos"]),
        cambiaria_opinion=list(op["cambiaria_opinion"]),
        datos_faltantes=list(op["datos_faltantes"]),
        modelo=modelo,
        segundos=round(segundos, 1),
    )


# ── El registro ──────────────────────────────────────────────────────────────


def guardar(ticker: str, opinion: Opinion, datos: dict, hoy: date | None = None) -> bool:
    """Upsert por ``(ticker, día)``: pedirla de nuevo el mismo día la reemplaza, y la reemplazada
    pasa antes a ``claude_opinions_reemplazadas`` (tarea 438).

    Guarda también con qué código corre la app (tarea 433): el commit del arranque y si había WIP
    sin commitear. **Y si el árbol cambió desde el arranque** (la 449), ``codigo_wip`` va ``True``:
    este módulo y los demás que se importan tarde pueden ser de otro código que el del commit.
    Devuelve si la opinión salió con código mezclado.
    """
    from config import codigo as _codigo
    from database.models import (
        COLUMNAS_OPINION,
        ClaudeOpinion,
        ClaudeOpinionReemplazada,
        session_scope,
        utcnow_naive,
    )

    codigo = _codigo.al_arrancar()
    mezcla = _codigo.mezclado(codigo, _codigo.estado_del_codigo())
    if mezcla:
        from config.logging_config import get_logger

        get_logger(__name__).warning(
            "La opinión de %s salió con código mezclado: la app arrancó en %s y el árbol cambió "
            "después (tarea 449); se guarda como WIP",
            ticker.upper(),
            codigo.corto,
        )

    fecha = (hoy or date.today()).isoformat()
    respuesta = {
        k: getattr(opinion, k)
        for k in ("recomendacion", "confianza", "tesis", "riesgos", "cambiaria_opinion", "datos_faltantes")
    }
    with session_scope() as s:
        fila = (
            s.query(ClaudeOpinion)
            .filter(ClaudeOpinion.ticker == ticker.upper(), ClaudeOpinion.fecha == fecha)
            .one_or_none()
        )
        if fila is None:
            fila = ClaudeOpinion(ticker=ticker.upper(), fecha=fecha)
            s.add(fila)
        else:
            # Tarea 438: la que se pisa pasa entera al histórico, en la misma transacción.
            s.add(
                ClaudeOpinionReemplazada(
                    opinion_id=fila.id,
                    reemplazada_at=utcnow_naive(),
                    **{c: getattr(fila, c) for c in COLUMNAS_OPINION},
                )
            )
        fila.recomendacion = opinion.recomendacion
        fila.confianza = opinion.confianza
        fila.precio = datos.get("precio")
        fila.modelo = opinion.modelo
        fila.respuesta_json = json.dumps(respuesta, ensure_ascii=False)
        fila.datos_json = json.dumps(datos, ensure_ascii=False)
        fila.segundos = opinion.segundos
        fila.creado_at = utcnow_naive()
        fila.codigo_commit = codigo.commit
        fila.codigo_wip = (codigo.wip or mezcla) if codigo.commit else None
    return mezcla


def opinion_de_hoy(ticker: str, hoy: date | None = None) -> tuple[Opinion, datetime | None] | None:
    """La opinión ya guardada hoy para ``ticker`` (para no pedirla de nuevo), o ``None``."""
    from database.models import ClaudeOpinion, session_scope

    fecha = (hoy or date.today()).isoformat()
    with session_scope() as s:
        fila = (
            s.query(ClaudeOpinion)
            .filter(ClaudeOpinion.ticker == ticker.upper(), ClaudeOpinion.fecha == fecha)
            .one_or_none()
        )
        if fila is None:
            return None
        r = json.loads(fila.respuesta_json)
        return (
            Opinion(
                recomendacion=r["recomendacion"],
                confianza=int(r["confianza"]),
                tesis=r["tesis"],
                riesgos=list(r.get("riesgos", [])),
                cambiaria_opinion=list(r.get("cambiaria_opinion", [])),
                datos_faltantes=list(r.get("datos_faltantes", [])),
                modelo=fila.modelo or MODELO,
                segundos=float(fila.segundos or 0.0),
            ),
            fila.creado_at,
        )
