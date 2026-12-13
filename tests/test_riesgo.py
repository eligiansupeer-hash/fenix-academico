"""Contrato de novedad: distancias por clave, umbral y perfil sugerido."""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest
from fenix_engine.riesgo import (
    UMBRAL_NOVEDAD,
    distancia_fingerprint,
    evaluar_novedad,
)


def _fp(**cambios):
    """Fingerprint completo con la forma que produce ``perfiles.fingerprint``."""
    fingerprint = {
        "contenedores": ["UNIDAD"],
        "numeracion_unidad": "arabe",
        "numeracion_punto": "decimal",
        "bibliografia_rotulos": ["bibliografia"],
        "encabezados_mayusculas": True,
        "densidad": {"puntos_por_pagina": 4.0, "vinetas_por_punto": 0.25},
    }
    fingerprint.update(cambios)
    return fingerprint


# --------------------------------------------------------------------------- #
# Distancia por clave
# --------------------------------------------------------------------------- #


def test_distancia_fingerprint_identico_es_cero():
    assert distancia_fingerprint(_fp(), _fp()) == 0.0


def test_listas_se_comparan_por_jaccard():
    # {"a", "b"} contra {"a"} -> 1 - 1/2 = 0.5.
    assert distancia_fingerprint({"x": ["a", "b"]}, {"x": ["a"]}) == pytest.approx(0.5)
    assert distancia_fingerprint({"x": []}, {"x": []}) == 0.0


def test_booleanos_por_igualdad():
    assert distancia_fingerprint({"x": True}, {"x": False}) == 1.0
    assert distancia_fingerprint({"x": True}, {"x": True}) == 0.0


def test_numericos_por_diferencia_relativa():
    assert distancia_fingerprint({"x": 10.0}, {"x": 5.0}) == pytest.approx(0.5)
    assert distancia_fingerprint({"x": 0.0}, {"x": 0.0}) == 0.0
    # Signos opuestos: la diferencia relativa se recorta a 1.
    assert distancia_fingerprint({"x": -1.0}, {"x": 1.0}) == 1.0


def test_diccionarios_anidados_promedian_sus_claves():
    a = {"densidad": {"puntos_por_pagina": 10.0, "vinetas_por_punto": 0.2}}
    b = {"densidad": {"puntos_por_pagina": 5.0, "vinetas_por_punto": 0.4}}
    # Cada subclave dista 0.5 -> el diccionario dista 0.5 y es la única clave.
    assert distancia_fingerprint(a, b) == pytest.approx(0.5)


def test_clave_ausente_y_tipos_distintos_distan_uno():
    assert distancia_fingerprint({"a": 1.0}, {"b": 1.0}) == 1.0
    assert distancia_fingerprint({"x": ["a"]}, {"x": "a"}) == 1.0


# --------------------------------------------------------------------------- #
# Novedad
# --------------------------------------------------------------------------- #


def test_fingerprint_identico_es_conocido():
    resultado = evaluar_novedad(_fp(), [{"id": "unsj-2026", "fingerprint": _fp()}])
    assert resultado == {
        "conocido": True,
        "distancia": 0.0,
        "features_nuevas": [],
        "perfil_sugerido": "unsj-2026",
    }


def test_contenedores_distintos_marca_formato_desconocido():
    resultado = evaluar_novedad(
        _fp(contenedores=["BOLILLA"]),
        [{"id": "unidad", "fingerprint": _fp()}],
    )
    assert resultado["distancia"] == pytest.approx(1 / 6, abs=1e-6)
    assert resultado["distancia"] > UMBRAL_NOVEDAD
    assert resultado["conocido"] is False
    assert resultado["perfil_sugerido"] is None
    assert "contenedores" in resultado["features_nuevas"]


def test_sin_perfiles_todo_es_nuevo():
    resultado = evaluar_novedad(_fp(), [])
    assert resultado["conocido"] is False
    assert resultado["distancia"] == 1.0
    assert resultado["perfil_sugerido"] is None
    assert resultado["features_nuevas"] == sorted(_fp())


def test_predicado_parcial_solo_compara_sus_claves():
    perfiles = [{"id": "solo-contenedor", "predicado": {"contenedores": ["UNIDAD"]}}]
    resultado = evaluar_novedad(_fp(), perfiles)
    assert resultado["distancia"] == 0.0
    assert resultado["conocido"] is True
    assert resultado["perfil_sugerido"] == "solo-contenedor"


def test_predicado_vacio_no_declara_conocido():
    resultado = evaluar_novedad(_fp(), [{"id": "base", "predicado": {}}])
    assert resultado["conocido"] is False
    assert resultado["perfil_sugerido"] is None


def test_acepta_objetos_con_atributos_como_perfil():
    perfil = SimpleNamespace(id="objeto", predicado={"numeracion_punto": "decimal"})
    resultado = evaluar_novedad(_fp(), [perfil])
    assert resultado["conocido"] is True
    assert resultado["perfil_sugerido"] == "objeto"


def test_determinismo_con_perfiles_barajados():
    perfiles = [
        {"id": "unidad", "fingerprint": _fp()},
        {"id": "bolilla", "fingerprint": _fp(contenedores=["BOLILLA"])},
        {"id": "romano", "fingerprint": _fp(numeracion_punto="romano")},
    ]
    referencia = evaluar_novedad(_fp(), perfiles)
    for semilla in range(5):
        barajados = list(perfiles)
        random.Random(semilla).shuffle(barajados)
        assert evaluar_novedad(_fp(), barajados) == referencia
