"""Tarea 520: el importador del CSV avisa de la comisión negativa y de la ilegible."""

import pytest

from data.csv_importer import parse_csv

ENCABEZADO = "Symbol,Trade Date,Purchase Price,Quantity,Commission,Transaction Type\n"


def _parse(*comisiones):
    filas = [f"KO,20260105,60.0,2,{c},BUY\n" for c in comisiones]
    return parse_csv(ENCABEZADO + "".join(filas))


def _de_comision(res):
    return [w for w in res.warnings if "comisión" in w]


def test_la_negativa_avisa_con_linea_ticker_y_valor_y_no_se_corrige():
    res = _parse("0.50", "-0.83")
    (aviso,) = _de_comision(res)
    assert "Línea 3 " in aviso and "(KO)" in aviso and "negativa -0.83" in aviso
    assert [r.commission for r in res.rows] == [0.50, -0.83]


def test_hay_un_aviso_por_cada_negativa():
    assert len(_de_comision(_parse("-0.83", "1", "-0.38"))) == 2


@pytest.mark.parametrize("texto", ["abc", "nan", "inf"])
def test_la_ilegible_queda_en_cero_y_avisa(texto):
    res = _parse(texto)
    (aviso,) = _de_comision(res)
    assert f"inválida '{texto}'" in aviso
    assert res.rows[0].commission == 0.0


@pytest.mark.parametrize("texto", ["", "0", "0.0", "1.25", "$1.25"])
def test_la_normal_no_avisa(texto):
    assert _de_comision(_parse(texto)) == []
