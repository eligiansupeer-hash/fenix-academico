"""Contrato de profiles/pesos.json: validación, provenance y escritura atómica."""

import copy
import json

import pytest
from fenix_engine.senales import (
    CLASES,
    FEATURES,
    RUTA_PESOS,
    PesosInvalidos,
    cargar_pesos,
    guardar_pesos,
    serializar_pesos,
    validar_pesos,
)


def _datos():
    return copy.deepcopy(cargar_pesos(RUTA_PESOS))


def test_el_archivo_del_repo_es_valido_y_esta_documentado():
    pesos = cargar_pesos()
    assert set(pesos["clases"]) == set(CLASES)
    assert set(pesos["documentacion"]) == set(FEATURES)
    assert all(texto.strip() for texto in pesos["documentacion"].values())
    assert pesos["provenance"]["calibrado"] is False
    assert pesos["provenance"]["fecha"]
    assert pesos["provenance"]["commit_parser"]


def test_roles_minimos_de_cada_modelo():
    for clase, modelo in cargar_pesos()["clases"].items():
        assert 0.0 < modelo["umbral"] < 1.0, clase
        assert set(modelo["pesos"]) <= set(FEATURES), clase


def test_provenance_es_obligatoria():
    datos = _datos()
    del datos["provenance"]
    with pytest.raises(PesosInvalidos, match="provenance"):
        validar_pesos(datos)


def test_provenance_incompleta_no_pasa():
    datos = _datos()
    del datos["provenance"]["commit_parser"]
    with pytest.raises(PesosInvalidos, match="commit_parser"):
        validar_pesos(datos)


def test_falta_una_clase_o_sobra_una_desconocida():
    datos = _datos()
    del datos["clases"]["ruido"]
    with pytest.raises(PesosInvalidos, match="clases"):
        validar_pesos(datos)

    datos = _datos()
    datos["clases"]["nueva"] = datos["clases"]["ruido"]
    with pytest.raises(PesosInvalidos, match="clases"):
        validar_pesos(datos)


def test_feature_desconocida_o_sin_documentar():
    datos = _datos()
    datos["clases"]["cita"]["pesos"]["inventada"] = 1.0
    with pytest.raises(PesosInvalidos, match="feature desconocida"):
        validar_pesos(datos)

    datos = _datos()
    del datos["documentacion"]["borde"]
    with pytest.raises(PesosInvalidos, match="borde"):
        validar_pesos(datos)


def test_peso_no_numerico_o_no_finito():
    datos = _datos()
    datos["clases"]["punto"]["pesos"]["numeral"] = float("nan")
    with pytest.raises(PesosInvalidos, match="numérico"):
        validar_pesos(datos)

    datos = _datos()
    datos["clases"]["punto"]["pesos"]["numeral"] = "mucho"
    with pytest.raises(PesosInvalidos, match="numérico"):
        validar_pesos(datos)


def test_umbral_fuera_de_rango():
    datos = _datos()
    datos["clases"]["cita"]["umbral"] = 1.5
    with pytest.raises(PesosInvalidos, match="umbral"):
        validar_pesos(datos)


def test_claves_desconocidas_en_el_modelo():
    datos = _datos()
    datos["clases"]["cita"]["extra"] = {}
    with pytest.raises(PesosInvalidos, match="desconocidas"):
        validar_pesos(datos)


def test_guardar_y_cargar_es_idempotente(tmp_path):
    datos = _datos()
    destino = guardar_pesos(tmp_path / "pesos.json", datos)
    assert cargar_pesos(destino) == datos
    assert not (tmp_path / "pesos.json.tmp").exists()


def test_serializar_es_estable():
    datos = _datos()
    assert serializar_pesos(datos) == serializar_pesos(datos)
    json.loads(serializar_pesos(datos))  # es JSON válido


def test_guardar_rechaza_datos_invalidos(tmp_path):
    datos = _datos()
    datos["provenance"]["f1"] = {"clase_inventada": 0.9}
    with pytest.raises(PesosInvalidos):
        guardar_pesos(tmp_path / "pesos.json", datos)
    assert not (tmp_path / "pesos.json").exists()
