"""Contrato de la fusión neuro-simbólica: tabla §10.1 y evidencia."""

from __future__ import annotations

import random

import pytest
from fenix_engine.decidir import UMBRALES_POR_DEFECTO, decidir


def _lineas(*indices: int) -> list[dict]:
    return [{"indice": indice} for indice in indices]


def test_coincide_acepta_con_confianza_del_conexionista():
    decisiones = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "contenedor", "score": 0.7}],
        [{"indice": 0, "clase": "contenedor", "score": 0.82, "margen": 0.3}],
        {},
    )
    assert decisiones == [
        {
            "indice": 0,
            "clase": "contenedor",
            "origen": "coincide",
            "confianza": 0.82,
            "evidencia": {
                "motivo": "ambos_coinciden",
                "simbolico": {"clase": "contenedor", "score": 0.7},
                "conexionista": {"clase": "contenedor", "score": 0.82, "margen": 0.3},
            },
        }
    ]


def test_coincide_sin_score_conexionista_usa_el_simbolico():
    decisiones = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "punto", "score": 0.9}],
        [{"indice": 0, "clase": "punto"}],
        {},
    )
    assert decisiones[0]["origen"] == "coincide"
    assert decisiones[0]["confianza"] == 0.9


def test_difiere_con_margen_alto_gana_el_conexionista():
    decisiones = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "punto"}],
        [{"indice": 0, "clase": "contenedor", "score": 0.85, "margen": 0.4}],
        UMBRALES_POR_DEFECTO,
    )
    assert decisiones[0]["origen"] == "conexionista"
    assert decisiones[0]["clase"] == "contenedor"
    assert decisiones[0]["confianza"] == 0.85
    assert decisiones[0]["evidencia"]["motivo"] == "conexionista_con_margen"


def test_difiere_con_margen_bajo_deriva_a_revision_humana():
    decisiones = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "punto"}],
        [{"indice": 0, "clase": "contenedor", "score": 0.66, "margen": 0.05}],
        {},
    )
    assert decisiones[0]["origen"] == "revision_humana"
    assert decisiones[0]["clase"] == "contenedor"
    assert decisiones[0]["evidencia"]["motivo"] == "margen_insuficiente"


def test_sin_evidencia_es_formato_desconocido():
    decisiones = decidir(_lineas(0, 1), [{"indice": 0}], None, {})
    assert [decision["origen"] for decision in decisiones] == [
        "formato_desconocido",
        "formato_desconocido",
    ]
    assert all(decision["clase"] is None for decision in decisiones)
    assert all(decision["confianza"] == 0.0 for decision in decisiones)
    assert decisiones[0]["evidencia"]["motivo"] == "sin_evidencia"


def test_solo_simbolico_no_acepta_solo():
    decisiones = decidir(_lineas(0), [{"indice": 0, "clase": "cita"}], [], {})
    assert decisiones[0]["origen"] == "revision_humana"
    assert decisiones[0]["clase"] == "cita"
    assert decisiones[0]["evidencia"]["motivo"] == "solo_simbolico"


def test_solo_conexionista_no_acepta_solo_ni_con_margen_alto():
    decisiones = decidir(
        _lineas(0),
        [],
        [{"indice": 0, "clase": "ruido", "score": 0.95, "margen": 0.45}],
        {},
    )
    assert decisiones[0]["origen"] == "revision_humana"
    assert decisiones[0]["clase"] == "ruido"
    assert decisiones[0]["evidencia"]["motivo"] == "solo_conexionista"


def test_abstener_del_conexionista_impide_aceptar():
    decisiones = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "punto"}],
        [
            {
                "indice": 0,
                "clase": "contenedor",
                "score": 0.9,
                "margen": 0.4,
                "abstener": True,
            }
        ],
        {},
    )
    assert decisiones[0]["origen"] == "revision_humana"
    assert decisiones[0]["evidencia"]["motivo"] == "margen_insuficiente"


def test_umbrales_personalizados_cambian_la_decision():
    votos = [{"indice": 0, "clase": "contenedor", "score": 0.66, "margen": 0.2}]
    con_defecto = decidir(_lineas(0), [{"indice": 0, "clase": "punto"}], votos, {})
    exigente = decidir(
        _lineas(0),
        [{"indice": 0, "clase": "punto"}],
        votos,
        {"margen": 0.5, "score": 0.6},
    )
    assert con_defecto[0]["origen"] == "conexionista"
    assert exigente[0]["origen"] == "revision_humana"


def test_umbrales_invalidos_fallan():
    with pytest.raises(ValueError):
        decidir(_lineas(0), [], [], {"margen": "mucho"})


def test_alineacion_por_indice_es_independiente_del_orden():
    lineas = _lineas(10, 11, 12)
    sim = [
        {"indice": 10, "clase": "contenedor"},
        {"indice": 11, "clase": "punto"},
        {"indice": 12, "clase": "ruido"},
    ]
    con = [
        {"indice": 10, "clase": "contenedor", "score": 0.8, "margen": 0.3},
        {"indice": 11, "clase": "punto", "score": 0.8, "margen": 0.3},
        {"indice": 12, "clase": "ruido", "score": 0.8, "margen": 0.3},
    ]
    referencia = decidir(lineas, sim, con, {})
    for semilla in range(5):
        sim_barajado, con_barajado = list(sim), list(con)
        random.Random(semilla).shuffle(sim_barajado)
        random.Random(semilla + 100).shuffle(con_barajado)
        assert decidir(lineas, sim_barajado, con_barajado, {}) == referencia


def test_sin_indice_declarado_se_alinea_por_posicion():
    decisiones = decidir(
        [{"texto": "x"}],
        [{"clase": "punto"}],
        [{"clase": "punto", "score": 0.8, "margen": 0.3}],
        {},
    )
    assert decisiones[0]["indice"] == 0
    assert decisiones[0]["origen"] == "coincide"


def test_votos_posicionales_sirven_aunque_la_linea_traiga_indice():
    decisiones = decidir(
        [{"indice": 5, "texto": "x"}],
        [{"clase": "punto"}],
        [],
        {},
    )
    assert decisiones[0] == {
        "indice": 5,
        "clase": "punto",
        "origen": "revision_humana",
        "confianza": 0.0,
        "evidencia": {
            "motivo": "solo_simbolico",
            "simbolico": {"clase": "punto"},
            "conexionista": None,
        },
    }
