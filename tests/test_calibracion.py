"""Calibración offline: F1, reglas de verdad humana y forma de los pesos."""

import importlib.util
import math
import sys
from pathlib import Path

import pytest
from fenix_engine.senales import CLASES, FEATURES, cargar_pesos

HERRAMIENTA = Path(__file__).resolve().parents[1] / "tools" / "calibrar_senales.py"


@pytest.fixture(scope="module")
def cal():
    spec = importlib.util.spec_from_file_location("calibrar_senales", HERRAMIENTA)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["calibrar_senales"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def test_f1_binaria(cal):
    assert cal._f1_binaria([1.0, -1.0], [1, 0], 0.0) == 1.0
    assert cal._f1_binaria([-1.0, -1.0], [1, 0], 0.0) == 0.0
    assert cal._f1_binaria([1.0, 1.0], [1, 0], 0.0) == pytest.approx(2 / 3)


def test_f1_por_clase(cal):
    verdad = ["cita", "cita", "cuerpo"]
    predicho = ["cita", "cuerpo", "cuerpo"]
    f1 = cal._f1_por_clase(verdad, predicho)
    assert f1["cita"] == pytest.approx(2 / 3)
    assert f1["cuerpo"] == pytest.approx(2 / 3)
    assert f1["punto"] == 0.0


def test_solo_es_verdad_humana_lo_firmado(cal):
    assert cal._resolver_verdad(
        {"estado": "correcto", "revision": "individual", "correcto": "", "parser": "x"}
    ) == (True, "")
    assert cal._resolver_verdad(
        {"estado": "incompleto", "revision": "individual", "correcto": "texto corregido"}
    ) == (True, "texto corregido")
    assert cal._resolver_verdad({"estado": "falso", "revision": "individual"}) == (False, "")
    assert cal._resolver_verdad({"estado": "sin_revisar", "es_punto": True}) == (None, "")
    assert cal._resolver_verdad({"estado": "correcto", "revision": "masiva"}) == (None, "")
    assert cal._resolver_verdad({"estado": "correcto"}) == (None, "")


def test_coincidencia_soporta_rotulo_de_unidad_y_marca_inicial(cal):
    assert cal._parecido("BOLILLA I.", "bolilla i") > 1000
    assert cal._parecido(
        "Unidad I - Aspectos fundacionales de la investigación social",
        "aspectos fundacionales de la investigacion social",
    ) > 0
    assert cal._parecido("texto sin relacion", "otra cosa distinta") == 0


def test_ajustar_devuelve_los_cuatro_arboles_con_pesos_finitos(cal):
    def documento(nombre, etiqueta, tamano):
        vector = [0.0] * len(FEATURES)
        vector[FEATURES.index("tamano_rel")] = tamano
        lineas = [{} for _ in range(8)]
        return cal.Documento(
            nombre=nombre,
            archivo="x.pdf",
            lineas=lineas,
            verdad=[etiqueta] * 8,
            consumidas=set(),
            vectores=[list(vector) for _ in range(8)],
        )

    documentos = [documento("a", "contenedor", 1.5), documento("b", "cuerpo", 1.0)]
    ajustado = cal._ajustar(documentos, cargar_pesos())
    assert set(ajustado["clases"]) == set(CLASES)
    for modelo in ajustado["clases"].values():
        assert math.isfinite(modelo["sesgo"])
        assert all(math.isfinite(peso) for peso in modelo["pesos"].values())
    assert set(ajustado["documentacion"]) == set(FEATURES)
    assert ajustado["provenance"]["calibrado"] is False
