"""Tarea 484 — ``check_ci.py --sha`` no puede depender del filtro ``head_sha`` de la API.

El 2026-12-02, ``…/runs?head_sha=<sha de ca2d31e>`` devolvía ``total_count: 0`` y la lista sin
filtro traía el run de ese commit, ``completed`` y ``success``: ``--sha --esperar`` agotó la espera
con *«sin run todavía»* y terminó en *no se sabe* —que la regla 7 vuelve un rótulo de cierre—
mientras ``--ultimo`` lo daba verde. Es el mismo defecto que la 307 encontró con ``branch=``.

Ahora el commit se busca primero en la lista sin filtro, y el filtro queda de respaldo para un
commit viejo, una vez por consulta. Sin red: la API va inyectada.
"""

from __future__ import annotations

from datetime import datetime, timezone

from scripts import check_ci as cc

_REPO = "dueno/repo"
_SHA = "a" * 40
_AHORA = datetime(2026, 12, 2, 16, 40, tzinfo=timezone.utc)


def _run(sha=_SHA, conclusion="success", status="completed", run_id=1):
    return {
        "id": run_id,
        "head_branch": "main",
        "event": "push",
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "run_attempt": 1,
        "created_at": "2026-12-02T16:22:27Z",
        "html_url": f"https://github.com/{_REPO}/actions/runs/{run_id}",
    }


def _api(sin_filtro, con_filtro):
    """Una API cuyo filtro ``head_sha`` contesta ``con_filtro`` y la lista, ``sin_filtro``."""
    llamadas = []

    def fetch(url):
        llamadas.append(url)
        if "/jobs" in url:
            return {"jobs": [{"id": 9, "name": "pytest", "conclusion": "success"}]}
        return {"workflow_runs": con_filtro if "head_sha=" in url else sin_filtro}

    fetch.llamadas = llamadas
    return fetch


def _consultar(fetch, **kw):
    lineas = []
    rc = cc.consultar(
        _REPO,
        _SHA,
        fetch=fetch,
        out=lineas.append,
        dormir=lambda s: None,
        ahora=lambda: _AHORA,
        contar=lambda d, h: None,
        **kw,
    )
    return rc, "\n".join(lineas)


def test_el_caso_del_2026_12_02_el_filtro_vacio_NO_tapa_un_verde():
    fetch = _api(sin_filtro=[_run(sha="b" * 40, run_id=2), _run()], con_filtro=[])
    rc, texto = _consultar(fetch)
    assert rc == cc.VERDE, texto
    assert len(fetch.llamadas) == 1, "el commit estaba en la lista: no hacía falta el filtro"


def test_un_commit_viejo_que_no_esta_en_la_lista_se_pide_con_el_filtro():
    fetch = _api(sin_filtro=[_run(sha="b" * 40, run_id=2)], con_filtro=[_run()])
    rc, _ = _consultar(fetch)
    assert rc == cc.VERDE
    assert ["head_sha=" in u for u in fetch.llamadas] == [False, True]


def test_sin_run_en_ningun_lado_sigue_siendo_no_se_sabe():
    rc, texto = _consultar(_api(sin_filtro=[_run(sha="b" * 40)], con_filtro=[]))
    assert rc == cc.NO_SE_SABE and "NO es un verde" in texto


def test_la_espera_cuesta_UN_request_por_vuelta_y_el_filtro_una_sola_vez():
    """Con 60 requests por hora, duplicar los de la espera la agotaría: el filtro va una vez."""
    vueltas = iter([[], [], [], [_run()]])
    llamadas = []

    def fetch(url):
        llamadas.append(url)
        if "head_sha=" in url:
            return {"workflow_runs": []}
        return {"workflow_runs": next(vueltas)}

    t = iter(range(0, 10_000, 10))
    rc, texto = _consultar(fetch, esperar=True, timeout_s=10_000, reloj=lambda: next(t))
    assert rc == cc.VERDE and "reintento" in texto
    assert sum("head_sha=" in u for u in llamadas) == 1
    assert len(llamadas) == 5  # cuatro vueltas de la lista y un solo pedido con filtro
