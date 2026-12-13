"""Decodificador con restricciones: las cinco clases y las cuatro reglas duras."""

from __future__ import annotations

import copy
import json

import pytest
from fenix_engine.estructurar import estructurar


def _lineas(*items):
    """items: (texto, pagina, clase) en orden de texto."""
    return [
        {"texto": texto, "pagina": pagina, "indice": indice, "clase": clase}
        for indice, (texto, pagina, clase) in enumerate(items)
    ]


def _cuerpo(nodo):
    return nodo["cuerpo"].split("\n") if nodo["cuerpo"] else []


def test_unidades_y_puntos_en_orden():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto de intervención", 1, "punto"),
            ("1.2 Modelos de intervención", 1, "punto"),
            ("UNIDAD II", 2, "contenedor"),
            ("2.1 Metodología", 2, "punto"),
        )
    )
    unidades = resultado["unidades"]
    assert [u["numero"] for u in unidades] == [1, 2]
    assert [u["etiqueta"] for u in unidades] == ["UNIDAD I", "UNIDAD II"]
    assert [p["codigo"] for p in unidades[0]["puntos"]] == ["1.1", "1.2"]
    assert [p["codigo"] for p in unidades[1]["puntos"]] == ["2.1"]
    assert unidades[0]["puntos"][0]["titulo"] == "Concepto de intervención"


def test_prosa_sin_punto_va_al_cuerpo_de_la_unidad():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("Texto de apertura de la unidad.", 1, "prosa"),
        )
    )
    unidad = resultado["unidades"][0]
    assert _cuerpo(unidad) == ["Texto de apertura de la unidad."]
    assert unidad["puntos"] == []
    assert resultado["puntos"] == []


def test_prosa_con_punto_abierto_va_al_cuerpo_del_punto():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto", 1, "punto"),
            ("Primera línea del cuerpo.", 1, "prosa"),
            ("Segunda línea del cuerpo.", 1, "prosa"),
        )
    )
    punto = resultado["puntos"][0]
    assert _cuerpo(punto) == ["Primera línea del cuerpo.", "Segunda línea del cuerpo."]
    assert resultado["unidades"][0]["cuerpo"] == ""


def test_cita_nunca_abre_punto():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto", 1, "punto"),
            ("Carballeda, Alfredo (2002). La intervención en lo social. Paidós.", 1, "cita"),
            ("Sigue el cuerpo del punto abierto.", 1, "prosa"),
        )
    )
    assert len(resultado["puntos"]) == 1
    assert len(resultado["citas"]) == 1
    cita = resultado["citas"][0]
    assert cita["punto"] == "1.1"
    assert cita["unidad"] == 1
    assert _cuerpo(resultado["puntos"][0]) == ["Sigue el cuerpo del punto abierto."]


def test_ruido_va_a_descartado_con_motivo():
    resultado = estructurar(
        [
            {"texto": "Pie de página 3", "pagina": 1, "indice": 0, "clase": "ruido"},
            {
                "texto": "Encabezado repetido",
                "pagina": 1,
                "indice": 1,
                "clase": "ruido",
                "motivo": "encabezado_repetido",
            },
        ]
    )
    assert resultado["unidades"] == []
    assert [d["motivo"] for d in resultado["descartado"]] == [
        "ruido",
        "encabezado_repetido",
    ]
    assert resultado["descartado"][0]["texto"] == "Pie de página 3"


def test_linea_huerfana_va_al_preambulo():
    resultado = estructurar(
        _lineas(
            ("Programa analítico de la materia.", 1, "prosa"),
            ("1.1 Punto antes de la unidad", 1, "punto"),
            ("UNIDAD I", 2, "contenedor"),
            ("1.1 Concepto", 2, "punto"),
        )
    )
    assert len(resultado["preambulo"]) == 2
    assert [item["motivo"] for item in resultado["preambulo"]] == [
        "prosa_sin_unidad",
        "punto_sin_unidad",
    ]
    assert len(resultado["unidades"]) == 1
    assert len(resultado["unidades"][0]["puntos"]) == 1


def test_estructura_es_determinista():
    lineas = _lineas(
        ("UNIDAD I", 1, "contenedor"),
        ("1.1 Concepto", 1, "punto"),
        ("Cuerpo.", 1, "prosa"),
        ("UNIDAD II", 2, "contenedor"),
    )
    primero = estructurar(lineas)
    segundo = estructurar(copy.deepcopy(lineas))
    assert primero == segundo
    assert json.dumps(primero, sort_keys=True) == json.dumps(segundo, sort_keys=True)


def test_esquema_de_unidad_y_punto():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto", 1, "punto"),
        )
    )
    unidad = resultado["unidades"][0]
    assert {"numero", "titulo", "etiqueta", "pagina", "puntos"} <= set(unidad)
    punto = unidad["puntos"][0]
    assert {"codigo", "titulo", "pagina", "cuerpo"} <= set(punto)
    assert set(resultado) == {
        "unidades",
        "puntos",
        "citas",
        "descartado",
        "preambulo",
    }


def test_puntos_planos_son_los_mismos_objetos():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto", 1, "punto"),
        )
    )
    assert resultado["puntos"][0] is resultado["unidades"][0]["puntos"][0]


def test_clases_por_indice_y_orden_de_texto():
    lineas = [
        {"texto": "UNIDAD I", "pagina": 1, "indice": 0},
        {"texto": "1.2 Segundo", "pagina": 1, "indice": 2},
        {"texto": "1.1 Primero", "pagina": 1, "indice": 1},
    ]
    clases = [
        {"indice": 0, "clase": "contenedor"},
        {"indice": 1, "clase": "punto"},
        {"indice": 2, "clase": "punto"},
    ]
    resultado = estructurar(lineas, clases)
    assert [p["codigo"] for p in resultado["puntos"]] == ["1.1", "1.2"]


def test_clases_posicionales_como_strings():
    lineas = [
        {"texto": "UNIDAD I", "pagina": 1, "indice": 0},
        {"texto": "1.1 Concepto", "pagina": 1, "indice": 1},
    ]
    resultado = estructurar(lineas, ["contenedor", "punto"])
    assert len(resultado["unidades"]) == 1
    assert len(resultado["puntos"]) == 1


def test_clase_faltante_falla():
    with pytest.raises(ValueError):
        estructurar([{"texto": "UNIDAD I", "pagina": 1, "indice": 0}])


def test_clase_desconocida_falla():
    with pytest.raises(ValueError):
        estructurar([{"texto": "UNIDAD I", "pagina": 1, "indice": 0, "clase": "titulo"}])


def test_punto_letrado_usa_codigo_de_unidad():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("a.- Concepto de intervención", 1, "punto"),
            ("b.- Modelos de intervención", 1, "punto"),
        )
    )
    assert [p["codigo"] for p in resultado["puntos"]] == ["1.a", "1.b"]
    assert resultado["puntos"][0]["titulo"] == "Concepto de intervención"


def test_punto_sin_codigo_deriva_ordinal():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("Concepto sin numeral", 1, "punto"),
        )
    )
    assert resultado["puntos"][0]["codigo"] == "1.1"
    assert resultado["puntos"][0]["titulo"] == "Concepto sin numeral"


def test_contenedor_letrado():
    resultado = estructurar(
        _lineas(
            ("A - Introducción", 1, "contenedor"),
            ("Texto de la sección.", 1, "prosa"),
        )
    )
    unidad = resultado["unidades"][0]
    assert unidad["numero"] == 1
    assert unidad["etiqueta"] == "SECCIÓN A"
    assert unidad["titulo"] == "Introducción"


def test_alcance_declarado_en_el_texto():
    resultado = estructurar(
        _lineas(
            ("UNIDAD I", 1, "contenedor"),
            ("1.1 Concepto", 1, "punto"),
            ("Bibliografía del punto 1.1: Carballeda, Alfredo (2002). Paidós.", 1, "cita"),
            ("Autor, Nombre (2001). Otra obra. Editorial.", 1, "cita"),
        )
    )
    declarada, sin_declarar = resultado["citas"]
    assert declarada["alcance"] == {
        "tipo": "punto",
        "codigo": "1.1",
        "origen": "texto",
    }
    assert sin_declarar["alcance"] is None


def test_indice_y_pagina_se_preservan():
    resultado = estructurar(
        [
            {"texto": "UNIDAD I", "pagina": 7, "indice": 11, "clase": "contenedor"},
            {"texto": "1.1 Concepto", "pagina": 7, "indice": 12, "clase": "punto"},
            {"texto": "Cuerpo del punto.", "pagina": 8, "indice": 13, "clase": "prosa"},
        ]
    )
    unidad = resultado["unidades"][0]
    assert (unidad["pagina"], unidad["indice"]) == (7, 11)
    assert (unidad["puntos"][0]["pagina"], unidad["puntos"][0]["indice"]) == (7, 12)
    assert resultado["puntos"][0]["cuerpo"] == "Cuerpo del punto."


def test_lineas_vacias_se_ignoran():
    resultado = estructurar(
        [
            {"texto": "   ", "pagina": 1, "indice": 0, "clase": "prosa"},
            {"texto": "UNIDAD I", "pagina": 1, "indice": 1, "clase": "contenedor"},
        ]
    )
    assert len(resultado["unidades"]) == 1
    assert resultado["preambulo"] == []
    assert resultado["descartado"] == []
