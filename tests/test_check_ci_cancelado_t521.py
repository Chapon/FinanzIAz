"""Tarea 521 — un run que el CI canceló por un push posterior no es un rojo, si otro run lo contiene.

El caso real (2026-12-20): ``bdae8a2`` (el hash de la 514) y, once segundos después, ``fa3d1ee`` (el
refresh de ``surprise_profiles.json``). El workflow declara ``cancel-in-progress``, así que el run de
``bdae8a2`` terminó ``cancelled``, con sus cuatro jobs cancelados, y ``check_ci --sha bdae8a2`` decía
*ROJO (cancelled)* aunque no había fallado nada y el run de ``fa3d1ee``, que lo contiene, estaba verde.

Sin red: la API va inyectada como ``fetch``, y la ascendencia de commits como ``contiene``. La de
verdad (``git merge-base --is-ancestor``) se prueba aparte, sobre un repo de dos commits en ``tmp_path``.
"""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone

import pytest

from scripts import check_ci as cc

_REPO = "dueno/repo"
_ZZ = "a" * 40  # el último verde antes de los dos pushes
_BD = "b" * 40  # bdae8a2: cancelado por el push siguiente
_FA = "f" * 40  # fa3d1ee: lo contiene
_OTRO = "c" * 40  # un run posterior que NO lo contiene (la historia se reescribió)

_AHORA = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)
_JOBS_CANCELADOS = [{"id": 70 + i, "name": n, "conclusion": "cancelled"} for i, n in enumerate("abcd")]


def _run(sha, conclusion, *, status="completed", run_id, creado):
    return {
        "id": run_id,
        "head_branch": "main",
        "event": "push",
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "run_attempt": 1,
        "created_at": creado,
        "html_url": f"https://github.com/{_REPO}/actions/runs/{run_id}",
    }


def _cancelado():
    return _run(_BD, "cancelled", run_id=2, creado="2026-12-20T22:15:00Z")


def _verde_que_lo_contiene(conclusion="success", status="completed"):
    return _run(_FA, conclusion, status=status, run_id=3, creado="2026-12-20T22:15:11Z")


def _fetch_de(*listas, jobs_por_run=None):
    """Cada consulta a la lista de runs devuelve la siguiente de ``listas`` (la última se repite)."""
    vueltas = []

    def fetch(url):
        if "/actions/workflows/" in url:
            vueltas.append(url)
            return {"workflow_runs": listas[min(len(vueltas), len(listas)) - 1]}
        if url.endswith("/jobs"):
            run_id = int(url.rsplit("/runs/", 1)[1].split("/")[0])
            jobs = (jobs_por_run if jobs_por_run is not None else {2: _JOBS_CANCELADOS}).get(run_id, [])
            return {"total_count": len(jobs), "jobs": jobs}
        if "/annotations" in url:
            return [{"message": "FAILED tests/test_x.py::test_y - AssertionError"}]
        raise AssertionError(f"URL inesperada: {url}")

    return fetch


def _lo_contiene_fa(ancestro, descendiente):
    return (ancestro, descendiente) in {(_BD, _FA), (_ZZ, _BD), (_ZZ, _FA)}


def _consultar(fetch, sha=_BD, contiene=_lo_contiene_fa, **kw):
    lineas, siestas = [], []
    kw.setdefault("contar", lambda desde, hasta: None)
    rc = cc.consultar(
        _REPO,
        sha,
        fetch=fetch,
        out=lineas.append,
        dormir=siestas.append,
        ahora=lambda: _AHORA,
        contiene=contiene,
        **kw,
    )
    return rc, "\n".join(lineas), siestas


def test_el_caso_del_2026_12_20_da_el_verde_del_run_que_lo_contiene():
    rc, salida, _ = _consultar(_fetch_de([_verde_que_lo_contiene(), _cancelado()]))
    assert rc == cc.VERDE, salida
    assert "cancelado por un push posterior" in salida and "fffffff" in salida
    assert "ROJO" not in salida


def test_CONTROL_si_el_run_posterior_no_lo_contiene_sigue_en_rojo():
    """El mismo par de runs, sin la ascendencia: lo que decide es que lo contenga, no que sea posterior."""
    otro = _run(_OTRO, "success", run_id=3, creado="2026-12-20T22:15:11Z")
    rc, salida, _ = _consultar(_fetch_de([otro, _cancelado()]))
    assert rc == cc.ROJO, salida
    assert "ROJO (cancelled)" in salida


def test_un_cancelado_sin_run_posterior_sigue_en_rojo():
    rc, salida, _ = _consultar(_fetch_de([_cancelado()]))
    assert rc == cc.ROJO, salida
    assert "ROJO (cancelled)" in salida


def test_si_git_no_puede_decirlo_sigue_en_rojo():
    rc, salida, _ = _consultar(
        _fetch_de([_verde_que_lo_contiene(), _cancelado()]), contiene=lambda a, d: None
    )
    assert rc == cc.ROJO, salida


def test_si_el_que_lo_contiene_esta_rojo_el_rojo_es_de_ese_run_con_su_detalle():
    rc, salida, _ = _consultar(
        _fetch_de(
            [_verde_que_lo_contiene("failure"), _cancelado()],
            jobs_por_run={2: _JOBS_CANCELADOS, 3: [{"id": 99, "name": "pytest", "conclusion": "failure"}]},
        )
    )
    assert rc == cc.ROJO, salida
    assert "ROJO (failure)" in salida and "runs/3" in salida
    assert "FAILED tests/test_x.py::test_y" in salida


def test_si_el_que_lo_contiene_sigue_corriendo_no_se_sabe_y_esperar_lo_espera():
    en_curso = [_verde_que_lo_contiene(None, status="in_progress"), _cancelado()]
    rc, salida, _ = _consultar(_fetch_de(en_curso))
    assert rc == cc.NO_SE_SABE, salida
    assert "fffffff" in salida and "NO es un verde" in salida

    rc, salida, siestas = _consultar(
        _fetch_de(en_curso, [_verde_que_lo_contiene(), _cancelado()]), esperar=True
    )
    assert rc == cc.VERDE, salida
    assert siestas == [45.0]
    assert "que lo contiene, in_progress" in salida


def test_una_cadena_de_cancelados_llega_al_primero_que_no_lo_esta():
    """Tres pushes seguidos: el primero y el segundo cancelados, el tercero verde y los contiene."""
    medio = _run("e" * 40, "cancelled", run_id=4, creado="2026-12-20T22:15:05Z")
    ultimo = _run(_FA, "success", run_id=3, creado="2026-12-20T22:15:11Z")

    def contiene(a, d):
        return (a, d) in {(_BD, "e" * 40), (_BD, _FA), ("e" * 40, _FA)}

    rc, salida, _ = _consultar(_fetch_de([ultimo, medio, _cancelado()]), contiene=contiene)
    assert rc == cc.VERDE, salida
    assert "fffffff" in salida


def test_de_dos_que_lo_contienen_cuenta_el_mas_cercano():
    """El más viejo de los posteriores prueba el código más cercano al cancelado: un verde que llegó
    después, con otro arreglo encima, no le presta su verde."""
    cercano = _run(_FA, "failure", run_id=3, creado="2026-12-20T22:15:11Z")
    lejano = _run("9" * 40, "success", run_id=5, creado="2026-12-20T22:40:00Z")

    def contiene(a, d):
        return (a, d) in {(_BD, _FA), (_BD, "9" * 40), (_FA, "9" * 40)}

    rc, salida, _ = _consultar(_fetch_de([lejano, cercano, _cancelado()]), contiene=contiene)
    assert rc == cc.ROJO, salida
    assert "fffffff" in salida and "9999999" not in salida


def test_un_cancelado_sin_jobs_que_otro_run_contiene_tambien_toma_su_veredicto():
    """El de la 430 (nunca arrancó) era «no se sabe»; con un run que lo contiene hay un veredicto."""
    rc, salida, _ = _consultar(_fetch_de([_verde_que_lo_contiene(), _cancelado()], jobs_por_run={}))
    assert rc == cc.VERDE, salida


def test_ultimo_no_toma_como_el_ultimo_un_cancelado_que_otro_run_contiene():
    """`--ultimo` con el run que lo contiene en curso: el último terminado que cuenta es el anterior."""
    runs = [
        _verde_que_lo_contiene(None, status="in_progress"),
        _cancelado(),
        _run(_ZZ, "success", run_id=1, creado="2026-12-20T21:00:00Z"),
    ]
    rc, salida, _ = _consultar(_fetch_de(runs), sha=None, sha_main=_FA)
    assert rc == cc.VERDE, salida
    assert "CI aaaaaaa" in salida and "sigue en curso" in salida
    assert "ROJO" not in salida


def test_ultimo_sin_run_que_lo_contenga_sigue_dando_el_rojo_del_cancelado():
    runs = [_cancelado(), _run(_ZZ, "success", run_id=1, creado="2026-12-20T21:00:00Z")]
    rc, salida, _ = _consultar(_fetch_de(runs), sha=None, sha_main=_BD)
    assert rc == cc.ROJO, salida


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def dos_commits(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    for n in ("uno", "dos"):
        (tmp_path / n).write_text(n, encoding="utf-8")
        _git(tmp_path, "add", n)
        _git(tmp_path, "commit", "-q", "-m", n)
    monkeypatch.setattr(cc, "_REPO", tmp_path)
    return _git(tmp_path, "rev-parse", "HEAD~1"), _git(tmp_path, "rev-parse", "HEAD")


def test_es_ancestro_con_git_de_verdad(dos_commits):
    viejo, nuevo = dos_commits
    assert cc._es_ancestro(viejo, nuevo) is True
    assert cc._es_ancestro(nuevo, viejo) is False
    assert cc._es_ancestro("0" * 40, nuevo) is None  # un sha que no está: git no lo puede decir
