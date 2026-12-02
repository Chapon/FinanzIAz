"""Tarea 463 — el cohorte del harness está CONGELADO a propósito al 2026-09-09.

Hasta la 463 nadie lo decía: el banner de cada corrida acusaba *«126 ticker(s) con el frame
ATRASADO … peor caso 53 rueda(s)»* y toda corrida nueva pedía ``--allow-stale-artifacts``. Con la
bandera puesta siempre, un ticker atrasado **de verdad** —uno que se quedó atrás del propio
cohorte— pasaba igual. La política (camino (a) de la tarea, escrita en la skill
``backtest-replay-harness``): congelado hasta un disparador declarado, y el banner lo dice así.

Lo que fija este archivo:

1. la fecha congelada es la del fin de las anclas de reproducción: un refresh que re-ancle
   tiene que mover las dos cosas juntas;
2. la cola **posterior** al congelamiento se declara congelada y no aborta, y el banner dice
   *«CONGELADO a propósito»* y no *«ATRASADO»*;
3. una rueda que falta **antes** del congelamiento sigue siendo atraso y sigue abortando;
4. el aviso de lectura directa de la 286 dice lo mismo para un ``10y`` que termina ese día.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pandas as pd
import pytest

import analysis.harness_config as hc
from analysis.harness_config import (
    ARTIFACT_MAX_LAG_DAYS,
    WINDOW_LEGACY,
    WINDOW_LIVE,
    StaleArtifactError,
    announce_continuity,
)
from data import parquet_cache as pc

# El hermano (un `2y` que la app sigue refrescando) tiene ruedas antes y después del congelamiento:
# cinco hasta el 09-09 (el 09-07 es Labor Day) y siete después, más que la tolerancia.
_ANTES = ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-08", "2026-09-09"]
_DESPUES = ["2026-09-10", "2026-09-11", "2026-09-14", "2026-09-15", "2026-09-16", "2026-09-17", "2026-09-18"]


def _frame(fechas: list[str]) -> pd.DataFrame:
    return pd.DataFrame({"Close": [10.0] * len(fechas)}, index=pd.to_datetime(fechas))


@pytest.fixture
def cohorte(monkeypatch):
    """``{ticker: barras}`` cortadas donde se pida, con un hermano que sigue después del congelamiento."""

    def _armar(cortes: dict[str, str]):
        monkeypatch.setattr(hc, "ARTIFACT_REFRESH_EXCEPTIONS", {}, raising=False)
        monkeypatch.setattr(pc, "labelled_1d", lambda t: [("2y", _frame(_ANTES + _DESPUES))])
        # Dos archivos por ticker: con uno solo `cross_period_gaps` lo saltea (ver la 140).
        archivos = [type("F", (), {"name": f"{t}__{p}__1d.parquet"})() for t in cortes for p in ("2y", "10y")]

        class _Dir:
            @staticmethod
            def exists():
                return True

            @staticmethod
            def glob(_p):
                return archivos

        monkeypatch.setattr(pc, "get_parquet_dir", lambda: _Dir)
        return {t: [(f, 10.0) for f in _ANTES if f <= corte] for t, corte in cortes.items()}

    return _armar


def test_el_congelamiento_es_el_fin_de_las_anclas():
    """Las constantes de reproducción están ancladas a la ventana que termina el día congelado.
    Si un refresh re-ancla y esto no se mueve, el banner diría «congelado» de un cohorte que no
    lo está: este test se pone en rojo y obliga a revisar la política."""
    assert pc.COHORTE_CONGELADO_AL == WINDOW_LIVE.end == WINDOW_LEGACY.end
    assert pc.COHORTE_PERIODO == hc.ARTIFACT_PERIOD


def test_el_cohorte_congelado_NO_aborta_y_el_banner_lo_dice(cohorte, capsys):
    bars = cohorte({"T0": "2026-09-09", "T1": "2026-09-09", "T2": "2026-09-09"})

    announce_continuity(bars, strict=True, max_lag_days=ARTIFACT_MAX_LAG_DAYS)

    out = capsys.readouterr().out
    assert "Cohorte CONGELADO a propósito al 2026-09-09 (tarea 463): 3 ticker(s)" in out
    assert "hasta el 2026-09-18 (peor caso 7 rueda(s) después del congelamiento)" in out
    assert "No es atraso y no aborta" in out and "scripts/refresh_cohort.py" in out
    assert "ATRASADO" not in out


def test_CONTRAPRUEBA_sin_el_congelamiento_el_mismo_cohorte_aborta(cohorte, monkeypatch):
    """Que el verde de arriba sea por la reclasificación y no porque el caso no llega a la
    tolerancia: siete ruedas de cola, contra cinco."""
    monkeypatch.setattr(pc, "COHORTE_CONGELADO_AL", "9999-12-31")
    bars = cohorte({"T0": "2026-09-09", "T1": "2026-09-09"})

    with pytest.raises(StaleArtifactError, match="ATRASADOS"):
        announce_continuity(bars, strict=True, max_lag_days=ARTIFACT_MAX_LAG_DAYS)


def test_un_ticker_atrasado_ANTES_del_congelamiento_sigue_abortando(cohorte, capsys):
    """El atraso de verdad: T0 se quedó en el 09-01 y el cohorte congelado llega al 09-09.
    Se le cuentan las cinco ruedas que le faltan **hasta** el congelamiento, no las doce."""
    bars = cohorte({"T0": "2026-09-01", "T1": "2026-09-09", "T2": "2026-09-09"})

    with pytest.raises(StaleArtifactError) as e:
        announce_continuity(bars, strict=True, max_lag_days=4)

    assert "1 artefacto(s) ATRASADOS" in str(e.value) and "T0 (5)" in str(e.value)
    out = capsys.readouterr().out
    assert "Cohorte CONGELADO a propósito" in out, "los congelados se declaran aunque otro aborte"
    assert "1 ticker(s) con el frame ATRASADO" in out and "peor caso 5 rueda(s)" in out


# ── El aviso de lectura directa (tarea 286) ──────────────────────────────────

_HOY = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    pc.set_parquet_dir(tmp_path)
    monkeypatch.setattr(pc, "_hoy", lambda: _HOY)
    monkeypatch.setattr(pc, "_atraso_avisado", False)
    yield
    pc.set_parquet_dir(None)


def _avisos(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == pc.log.name and r.levelno == logging.WARNING]


def test_el_aviso_de_lectura_directa_dice_CONGELADO_para_el_10y_del_cohorte(cache, caplog):
    pc.write("AAA", "10y", "1d", _frame(_ANTES))
    with caplog.at_level(logging.DEBUG, logger=pc.log.name):
        assert pc.read("AAA", "10y", "1d", ttl_hours=None) is not None
    (aviso,) = _avisos(caplog)
    assert "CONGELADO a propósito (tarea 463)" in aviso and "no llega a hoy" in aviso
    assert "Refrescalo" not in aviso


@pytest.mark.parametrize(
    "period, hasta",
    [("1y", "2026-09-09"), ("10y", "2026-09-08")],
    ids=["otro-periodo-el-mismo-dia", "el-10y-OTRO-dia"],
)
def test_lo_que_no_es_el_cohorte_congelado_sigue_con_el_aviso_de_siempre(cache, caplog, period, hasta):
    pc.write("AAA", period, "1d", _frame([f for f in _ANTES if f <= hasta]))
    with caplog.at_level(logging.DEBUG, logger=pc.log.name):
        pc.read("AAA", period, "1d", ttl_hours=None)
    (aviso,) = _avisos(caplog)
    assert "Refrescalo" in aviso and "CONGELADO" not in aviso
