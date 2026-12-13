"""Puntaje sigmoide y resolución de los cuatro árboles."""

import math

import pytest
from fenix_engine.senales import (
    CLASE_CUERPO,
    CLASES,
    PesosInvalidos,
    _sigmoide,
    clasificar,
    puntuar,
)


def _pesos(**modelos):
    """Pesos mínimos: cada clase con umbral 0.5 y sesgo declarado."""
    clases = {
        clase: {"umbral": 0.5, "sesgo": -10.0, "pesos": {}} for clase in CLASES
    }
    for clase, modelo in modelos.items():
        clases[clase] = {"umbral": 0.5, "sesgo": 0.0, "pesos": {}, **modelo}
    return {"version": 1, "clases": clases}


def test_sigmoide_es_estable_en_los_extremos():
    assert _sigmoide(1000.0) == 1.0
    assert _sigmoide(-1000.0) == 0.0
    assert _sigmoide(0.0) == pytest.approx(0.5)
    assert math.isfinite(_sigmoide(1e308))


def test_puntuar_es_lineal_y_usa_el_sesgo():
    pesos = _pesos(contenedor={"sesgo": -2.0, "pesos": {"mayusculas": 2.0}})
    assert puntuar({}, pesos, "contenedor") == pytest.approx(_sigmoide(-2.0))
    assert puntuar({"mayusculas": 1.0}, pesos, "contenedor") == pytest.approx(0.5)
    assert puntuar({"mayusculas": 1.0, "largo": 3.0}, pesos, "contenedor") == pytest.approx(0.5)


def test_puntuar_clase_desconocida_falla():
    with pytest.raises(PesosInvalidos):
        puntuar({}, _pesos(), "inexistente")


def _linea(texto, indice, **extra):
    base = {
        "texto": texto,
        "pagina": 1,
        "indice": indice,
        "tamano": 11.0,
        "negrita": 0.0,
        "sangria": 0.0,
        "y0": 100.0,
        "alto_pagina": 842.0,
        "es_vineta": False,
    }
    base.update(extra)
    return base


def test_clasificar_elige_el_arbol_con_mas_margen():
    # mayúsculas empuja contenedor; numeral empuja punto. Gana contenedor.
    pesos = _pesos(
        contenedor={"sesgo": -3.0, "pesos": {"mayusculas": 6.0}},
        punto={"sesgo": -2.0, "pesos": {"numeral": 4.0}},
    )
    lineas = [_linea("1. BOLILLA EXTRAÑA", 0)]
    resultado = clasificar(lineas, pesos)
    assert resultado[0]["indice"] == 0
    assert resultado[0]["clase"] == "contenedor"
    assert resultado[0]["margen"] > 0
    assert resultado[0]["evidencias"]


def test_clasificar_devuelve_cuerpo_si_ningun_arbol_supera_su_umbral():
    pesos = _pesos(contenedor={"sesgo": -10.0})
    resultado = clasificar([_linea("texto de cuerpo normal", 7)], pesos)
    assert resultado[0]["clase"] == CLASE_CUERPO
    assert resultado[0]["margen"] < 0
    assert resultado[0]["indice"] == 7
    assert resultado[0]["evidencias"] == ["ningún árbol supera su umbral"]


def test_clasificar_conserva_el_indice_de_la_linea():
    pesos = _pesos(ruido={"sesgo": 5.0})
    resultado = clasificar([_linea("x", 1234)], pesos)
    assert resultado[0]["indice"] == 1234
    assert resultado[0]["clase"] == "ruido"


def test_clasificar_no_muta_las_lineas_ni_los_pesos():
    pesos = _pesos(contenedor={"sesgo": 5.0})
    lineas = [_linea("UNIDAD I", 0)]
    antes_lineas = [dict(linea) for linea in lineas]
    antes_pesos = repr(pesos)
    clasificar(lineas, pesos)
    assert lineas == antes_lineas
    assert repr(pesos) == antes_pesos
