"""Tarea 86 — el store de señales PIT tiene que cubrir el cohorte, y alguien tiene que mirarlo.

La tarea 69 arregló el **productor**: `pending_dates()` decide por fechas y su
docstring dice que `complete` *"ya no alcanza solo"*. Pero esa función vivía sólo
en los dos `precompute_*`: los **seis** sitios consumidores hacían
`if not blob.get("complete")` y nada más, y `announce_artifacts` —el guard que la
76 cableó a los 21 runners— mira **las barras**, no el store.

O sea que un runner podía **pasar el guard del cohorte y correr igual sobre una
muestra encogida**. Cuando pasó (2026-09-01) movió el universo vivo de 141.777 a
142.670 entradas y obligó a re-medir **17 constantes publicadas** (tarea 68).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from analysis.harness_config import (
    ARTEFACTO_ILEGIBLE,
    HUECO_INTERIOR,
    SIN_ARTEFACTO,
    SignalStoreGapError,
    announce_signal_store,
    signal_store_gaps,
)
from tests.fuente_de_runner import leer

_REPO = Path(__file__).resolve().parent.parent


def _bars(fechas: list[str]) -> list[tuple]:
    return [(d, 1.0, 1.0, 1.0, 1.0) for d in fechas]


def _dias(n: int, desde: int = 1) -> list[str]:
    return [f"2026-01-{i:02d}" for i in range(desde, desde + n)]


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Redirige el store PIT a un tmp y devuelve un escritor de artefactos."""
    import data.senales_pit as pre  # el dueño de OUT_DIR (tarea 483): parchear el script no llega

    monkeypatch.setattr(pre, "OUT_DIR", tmp_path)

    def escribir(ticker: str, fechas: list[str], *, complete: bool = True, schema=None):
        blob = {
            "schema_version": pre.SCHEMA_VERSION if schema is None else schema,
            "complete": complete,
            "signals": {d: ["BUY", 0.5] for d in fechas},
        }
        (tmp_path / f"{ticker}__10y__w2.json").write_text(json.dumps(blob), encoding="utf-8")

    return escribir


# ── El barrido ───────────────────────────────────────────────────────────────


def test_sin_huecos_cuando_el_store_cubre_el_cohorte(store):
    store("AAA", _dias(6))
    assert signal_store_gaps({"AAA": _bars(_dias(6))}, "10y", 2) == {}


def test_detecta_la_cola_faltante(store):
    """El caso real: las barras se refrescaron y el store no."""
    store("AAA", _dias(6))
    gaps = signal_store_gaps({"AAA": _bars(_dias(9))}, "10y", 2)
    assert gaps == {"AAA": (3, "2026-01-06")}


def test_compara_contra_las_fechas_CRUDAS_del_artefacto(tmp_path, monkeypatch):
    """**El detalle que hace que el guard sirva.** Los loaders filtran a señal
    *truthy* (`if sv[0]`), así que una fecha evaluada **sin** señal no está en su
    `sigs_by`. Comparar contra eso reportaría un hueco por cada día sin BUY — o
    sea, casi todos. El guard mira las claves del blob, no las señales."""
    import data.senales_pit as pre  # el dueño de OUT_DIR (tarea 483): parchear el script no llega

    monkeypatch.setattr(pre, "OUT_DIR", tmp_path)
    # Cuatro fechas evaluadas; sólo una tiene señal.
    blob = {
        "schema_version": pre.SCHEMA_VERSION,
        "complete": True,
        "signals": {d: ["", None] for d in _dias(4)},
    }
    blob["signals"]["2026-01-03"] = ["BUY", 0.7]
    (tmp_path / "AAA__10y__w2.json").write_text(json.dumps(blob), encoding="utf-8")

    assert signal_store_gaps({"AAA": _bars(_dias(4))}, "10y", 2) == {}


def test_el_warmup_no_cuenta(store):
    """Las fechas anteriores al warmup no se evalúan nunca, así que no son hueco."""
    store("AAA", _dias(4, desde=3))  # el store arranca en el día 3
    assert signal_store_gaps({"AAA": _bars(_dias(6))}, "10y", 2) == {}


def test_un_ticker_sin_artefacto_SI_es_hueco(store):
    """**Tarea 105 — este test decía lo contrario, y su motivo se refutaba solo.**

    Decía: *«el loader ya lo excluye y lo reporta como `missing`, contarlo acá sería
    reportar dos veces»*. Pero si el ticker llegó hasta acá es porque **está en
    `bars_by`** — o sea que el loader **no** lo excluyó. El skip sólo se disparaba en
    el único caso donde su premisa era falsa.

    Y no es hipotético: `run_insider_cluster_replay_t12.load_bars` deja el ticker en
    `bars_by` con `sigs_by[t] = {}` y lo corre **ATR-only en silencio**, cosa que su
    propio comentario de la 88 dice por escrito, veinte líneas debajo del que estaba
    acá."""
    gaps = signal_store_gaps({"ZZZ": _bars(_dias(6))}, "10y", 2)
    assert set(gaps) == {"ZZZ"}
    assert gaps["ZZZ"] == (4, SIN_ARTEFACTO), gaps  # 6 días − 2 de warmup


def test_varios_tickers_se_reportan_por_separado(store):
    store("AAA", _dias(6))
    store("BBB", _dias(4))
    gaps = signal_store_gaps({"AAA": _bars(_dias(6)), "BBB": _bars(_dias(6))}, "10y", 2)
    assert set(gaps) == {"BBB"} and gaps["BBB"][0] == 2


def test_un_schema_viejo_se_reporta_APARTE_de_uno_ausente(store):
    """La mitad de la versión anterior de este test que **sí** era correcta: mandar a
    re-correr el precompute cuando lo que hay que hacer es **migrar el esquema** es
    un consejo equivocado. Lo que estaba mal era la conclusión (*«entonces no se
    reporta»*): se reporta, con el motivo que corresponde a cada acción.

    `_load_existing` devuelve `{}` por tres causas —ausente, JSON roto y
    `schema_version` distinta—. Las últimas dos son indistinguibles desde afuera, así
    que se agrupan bajo lo único que se puede afirmar: **el archivo está y no se
    puede leer**."""
    store("AAA", _dias(6), schema="viejo")
    gaps = signal_store_gaps({"AAA": _bars(_dias(9))}, "10y", 2)
    assert gaps["AAA"] == (7, ARTEFACTO_ILEGIBLE), gaps
    assert gaps["AAA"][1] != SIN_ARTEFACTO, "la acción es distinta: migrar, no precomputar"


def test_los_tres_estados_son_DISTINGUIBLES(store):
    """Los tres desenlaces que antes se leían igual (los dos primeros salteados, el
    tercero reportado), ahora cada uno con su motivo. Sin este test, agrupar los tres
    bajo un mismo string pasaría inadvertido."""
    store("CUBRE", _dias(6))
    store("CORTO", _dias(4))
    store("VIEJO", _dias(6), schema="viejo")
    bars = _bars(_dias(6))
    gaps = signal_store_gaps({"CUBRE": bars, "CORTO": bars, "VIEJO": bars, "AUSENTE": bars}, "10y", 2)
    assert "CUBRE" not in gaps
    assert gaps["CORTO"][1] not in (SIN_ARTEFACTO, ARTEFACTO_ILEGIBLE), "es una fecha"
    assert gaps["VIEJO"][1] == ARTEFACTO_ILEGIBLE
    assert gaps["AUSENTE"][1] == SIN_ARTEFACTO


# ── El anuncio ───────────────────────────────────────────────────────────────


def test_el_caso_sano_dice_que_esta_sano(store, capsys):
    store("AAA", _dias(6))
    announce_signal_store({"AAA": _bars(_dias(6))}, "10y", 2, strict=True)
    assert "sin fechas pendientes" in capsys.readouterr().out


def test_falla_ruidoso_y_nombra_al_peor(store, capsys):
    store("AAA", _dias(6))
    store("BBB", _dias(3))
    with pytest.raises(SignalStoreGapError) as exc:
        announce_signal_store({"AAA": _bars(_dias(9)), "BBB": _bars(_dias(9))}, "10y", 2, strict=True)
    salida = capsys.readouterr().out
    assert "BBB" in str(exc.value)  # el peor va en el mensaje del error
    assert "precompute_pit_signals" in salida  # y el aviso dice qué correr


def test_el_banner_no_concatena_el_motivo_como_si_fuera_una_fecha(store, capsys):
    """El segundo campo de la tupla es una fecha **o** un motivo, y el banner los
    imprimía con el mismo prefijo. Sin esta distinción salía la frase *«el store
    llega al no hay artefacto»*, que además de ilegible sugiere la acción
    equivocada (tarea 105)."""
    with pytest.raises(SignalStoreGapError):
        announce_signal_store({"ZZZ": _bars(_dias(6))}, "10y", 2, strict=True)
    salida = capsys.readouterr().out
    assert SIN_ARTEFACTO in salida
    assert f"llega al {SIN_ARTEFACTO}" not in salida


def test_el_banner_SI_dice_la_fecha_cuando_el_store_esta_corto(store, capsys):
    """El control del de arriba: para un store corto el prefijo con la fecha es el
    correcto y tiene que seguir saliendo."""
    store("AAA", _dias(6))
    with pytest.raises(SignalStoreGapError):
        announce_signal_store({"AAA": _bars(_dias(9))}, "10y", 2, strict=True)
    assert "llega al 2026-01-06" in capsys.readouterr().out


def test_sin_strict_declara_pero_no_aborta(store, capsys):
    """Para un harness que a propósito corre sobre un store corto y lo dice en su
    pre-registro — misma política que `announce_artifacts`."""
    store("AAA", _dias(6))
    gaps = announce_signal_store({"AAA": _bars(_dias(9))}, "10y", 2, strict=False)
    assert gaps and "SIN señal precomputada" in capsys.readouterr().out


# ── El cableado ──────────────────────────────────────────────────────────────


# Lee el cohorte de BARRAS pero **no** el store de señales: son dos sustratos, y
# hasta la 102 ninguno los usaba por separado, así que el predicado de las barras
# alcanzaba como proxy del store. Dejó de alcanzar — y la exclusión va con motivo
# escrito, no por prefijo (mismo criterio que la 101).
_NO_LEE_EL_STORE = {
    "measure_news_tone_fwd5_t258.py": (
        "Mide el tono de las noticias contra retornos de los frames `2y` de la app: cero "
        "señales precomputadas, no toca data/pit_signals/ (tarea 258)."
    ),
    "measure_entrada_intradia_t293.py": (
        "Re-corre `analyze()` en el momento sobre los frames `2y` de la app para los BUY "
        "reales de la cuenta: cero señales precomputadas, no toca data/pit_signals/ (tarea 293)."
    ),
    "measure_news_sentiment_fwd5_t255.py": (
        "Mide noticias contra retornos de los frames `1y` de la app viva: cero "
        "señales precomputadas, no toca data/pit_signals/ (tarea 255)."
    ),
    "run_exit_replay_t61.py": (
        "Replaya SELL fills REALES de la DB, no señales precomputadas: cero "
        "referencias a `data/pit_signals/` en todo el archivo. Sí lee las barras, "
        "así que le corresponde `announce_artifacts` — y lo llama."
    ),
    # Los cinco que la tarea 141 destapó al pasar de `run_*` a `*`. Los cinco leen
    # **barras** y ninguno toca el store: les corresponde `announce_artifacts`, igual
    # que al T61. Se verifican contra el archivo abajo, no se creen.
    "benchmark_historical_cache.py": (
        "Benchmark de I/O del cache histórico: mide cuánto tarda leer, no decide "
        "nada. No lee señales precomputadas."
    ),
    "measure_buyscore_fwd5_t73.py": (
        "Mide corr(buy_score, fwd5) sobre barras: el score sale del cohorte de "
        "barras, no del store PIT (tarea 73)."
    ),
    "measure_garch_fragil_t67.py": (
        "Mide la fragilidad del fit de GARCH sobre las barras crudas (tarea 67); "
        "no consulta señales precomputadas."
    ),
    "measure_garch_intraday_t29.py": (
        "Compara el forecast de GARCH intradía contra el diario, sobre barras "
        "(tarea 29); no consulta el store."
    ),
    "measure_sell_bias_t31.py": (
        "Re-mide el sesgo de SELL sobre las órdenes reales de la DB más barras "
        "(tarea 31); no consulta el store."
    ),
}

# Los **productores** del store. No lo *consultan*: lo escriben, así que exigirles
# `announce_signal_store` sería pedirle a un guard que valide su propia salida antes
# de producirla. Van en un dict aparte porque su re-verificación es la **opuesta**: un
# productor **tiene** que mencionar `pit_signals`, y el chequeo de los excluidos de
# arriba exige justamente que **no** lo mencionen.
_PRODUCTORES_DEL_STORE = {
    "precompute_pit_signals.py": "ESCRIBE data/pit_signals/: es el productor del store.",
    "precompute_pit_risk_score.py": "ESCRIBE el store de risk score PIT, el sustrato hermano.",
}


def _runners_del_cohorte() -> list[tuple[str, str]]:
    """La población: **todo** `scripts/*.py` que lea el sustrato, menos lo excluido.

    **Era `glob("run_*.py")` y ése es el defecto (tarea 141).** Este guard y el de
    frescura del cohorte comparten el mismo regex de predicado, pero el hermano pasó a
    `glob("*.py")` con exclusiones **por motivo escrito** en la tarea 101 y éste se
    quedó con el prefijo. El comentario que la 101 dejó allá dice literalmente: *«es la
    única forma de que la lista no vuelva a ser "los que se llaman `run_`"»*.

    Y se le escapaba **el mismo archivo** que la 101 tuvo que cazar a mano —
    `measure_trail_arm_t54.py`— **por la misma razón**: llega a `load_bars_signals` por
    un **import** desde el runner de la T23, no por una llamada local. Un barrido que
    mira *cómo se llama el archivo* nunca lo encuentra.
    """
    out = []
    for p in sorted((_REPO / "scripts").glob("*.py")):
        if p.name in _NO_LEE_EL_STORE or p.name in _PRODUCTORES_DEL_STORE:
            continue
        txt = leer(p)
        if re.search(r"load_bars_signals|load_bars_and_signals|parquet_cache\.read|artifact_window\(", txt):
            out.append((p.name, txt))
    return out


def test_lo_excluido_del_store_sigue_sin_leerlo():
    """Una exclusión escrita a mano caduca sola. Ésta se re-verifica contra el
    archivo: si el runner empieza a leer señales PIT, vuelve a la población."""
    for nombre, motivo in _NO_LEE_EL_STORE.items():
        ruta = _REPO / "scripts" / nombre
        assert ruta.exists(), f"excluido inexistente: {nombre}"
        assert len(motivo) > 40, f"exclusión sin motivo escrito: {nombre}"
        txt = leer(ruta)
        codigo = "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))
        assert "pit_signals" not in codigo, f"{nombre} empezó a leer el store: sacarlo de la lista"
        assert "load_bars_signals" not in codigo, f"{nombre} empezó a leer el store"


def test_cada_productor_del_store_SIGUE_siendo_un_productor():
    """La re-verificación **opuesta** a la de arriba (tarea 141).

    Un productor está excluido porque *escribe* el store, no porque no lo toque. Si
    dejara de escribirlo —renombrado, partido en dos, reemplazado— la exclusión pasa a
    ser falsa y el archivo tiene que volver a la población. Sin este test, la única
    forma de enterarse sería que alguien lo leyera.
    """
    for nombre, motivo in _PRODUCTORES_DEL_STORE.items():
        ruta = _REPO / "scripts" / nombre
        assert ruta.exists(), f"productor inexistente: {nombre}"
        assert len(motivo) > 30, f"exclusión sin motivo escrito: {nombre}"
        codigo = "\n".join(ln for ln in leer(ruta).splitlines() if not ln.lstrip().startswith("#"))
        assert "pit_" in codigo, f"{nombre} dejó de producir el store: sacarlo de la lista"


def test_hay_poblacion_de_runners():
    assert len(_runners_del_cohorte()) >= 20


def test_todos_los_runners_del_cohorte_chequean_el_store():
    """El guard es del **sustrato compartido**, igual que el de la 76: cablearlo en
    uno solo no protege nada. Los dos se llaman juntos porque preguntan lo mismo
    —*¿la muestra es la que digo que es?*— sobre los dos sustratos."""
    faltan = [n for n, txt in _runners_del_cohorte() if "announce_signal_store(" not in txt]
    assert faltan == [], f"leen el cohorte y no chequean el store de señales: {faltan}"


def test_el_abort_cubre_las_dos_excepciones():
    """Si el `except` sólo atrapa `StaleArtifactError`, el guard nuevo aborta con
    traceback en vez del mensaje limpio y el código de salida 3."""
    malos = [
        n
        for n, txt in _runners_del_cohorte()
        if "announce_signal_store(" in txt and "SignalStoreGapError" not in txt
    ]
    assert malos == [], f"no atrapan SignalStoreGapError: {malos}"


# ── Hueco interior vs atraso de cola — Tarea 117 ─────────────────────────────


def test_el_hueco_INTERIOR_no_se_reporta_como_atraso_de_cola(store):
    """Tarea 117 — los dos casos se veían iguales y piden lo mismo por casualidad.

    La 111 reparó 457 artefactos `10y` **insertando** el 2026-08-28, una rueda que
    faltaba, y nadie recomputó la señal. Resultado: el store llega hasta la última
    barra y **aun así** falta una fecha, adentro. El mensaje viejo decía *"el store
    llega al <última>"*, que se lee como *"viene corriendo detrás"* — y ahí la causa
    es la contraria: le metieron una barra vieja **después** del precómputo.
    """
    # El store cubre todo MENOS un día del medio, y llega hasta el final.
    fechas = _dias(6)
    store("AAA", [d for d in fechas if d != "2026-01-04"])
    gaps = signal_store_gaps({"AAA": _bars(fechas)}, "10y", 2)
    cuantas, detalle = gaps["AAA"]
    assert cuantas == 1
    assert detalle.startswith(HUECO_INTERIOR), detalle
    assert "2026-01-04" in detalle, "tiene que nombrar la fecha del hueco, no sólo el estado"
    # Y lo que NO puede decir: que el store venga atrasado, porque no lo está.
    assert not detalle.startswith("2026-"), "un motivo, no una fecha suelta"


def test_el_atraso_de_cola_SIGUE_reportandose_como_atraso(store):
    """La contraprueba, que es la mitad que suele faltar: el caso de la 86 no cambia.

    Sin esto, hacer que todo caiga en `HUECO_INTERIOR` pasaría en verde y el guard
    diría la causa equivocada para el caso que originalmente vino a cubrir.
    """
    store("AAA", _dias(4))
    cuantas, detalle = signal_store_gaps({"AAA": _bars(_dias(6))}, "10y", 2)["AAA"]
    assert cuantas == 2
    assert detalle == "2026-01-04", detalle  # la última cubierta, no un motivo
    assert not detalle.startswith(HUECO_INTERIOR)


def test_el_anuncio_no_dice_llega_al_cuando_el_hueco_es_INTERIOR(store, capsys):
    """El formateo tiene su propio camino: `signal_store_gaps` puede estar bien y el
    banner seguir imprimiendo *"el store llega al HUECO INTERIOR desde …"*, que es
    exactamente el defecto de la 105 una vuelta más arriba."""
    fechas = _dias(6)
    store("AAA", [d for d in fechas if d != "2026-01-04"])
    with pytest.raises(SignalStoreGapError):
        announce_signal_store({"AAA": _bars(fechas)}, "10y", 2, strict=True)
    salida = capsys.readouterr().out
    assert HUECO_INTERIOR in salida
    assert f"llega al {HUECO_INTERIOR}" not in salida
