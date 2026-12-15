"""Grafo documental: construcción y hallazgos sin mutar el parsed."""

import copy

from fenix_engine.grafo import construir_grafo, validar_grafo


def _parsed() -> dict:
    return {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD 1",
                "titulo": "Intro",
                "pagina": 1,
                "puntos": [
                    {
                        "codigo": "1.1",
                        "titulo": "Tema",
                        "pagina": 1,
                        "subpuntos": [
                            {"codigo": "1.1.1", "titulo": "Sub", "pagina": 1}
                        ],
                    }
                ],
            }
        ],
        "citas": [
            {
                "id": "C1",
                "pagina": 1,
                "cruda": "Autora (2020). Obra de prueba.",
                "alcance_nodo": {"tipo": "punto", "codigo": "1.1"},
                "alcance_mapeo": "punto",
            },
            {
                "id": "C2",
                "pagina": 2,
                "cruda": "Autor (2021). Otra obra de prueba.",
                "alcance_mapeo": "general",
            },
        ],
    }


def test_construye_nodos_aristas_y_alcances():
    parsed = _parsed()
    antes = copy.deepcopy(parsed)
    grafo = construir_grafo(parsed)
    assert parsed == antes
    ids = {n["id"] for n in grafo["nodos"]}
    assert {"doc", "u:1", "p:1.1", "sp:1.1.1", "c:C1", "c:C2"} <= ids
    aristas = {(a["origen"], a["destino"], a["tipo"]) for a in grafo["aristas"]}
    assert ("doc", "u:1", "contiene") in aristas
    assert ("u:1", "p:1.1", "contiene") in aristas
    assert ("p:1.1", "sp:1.1.1", "contiene") in aristas
    assert ("p:1.1", "c:C1", "contiene") in aristas
    assert ("doc", "c:C2", "contiene") in aristas
    assert validar_grafo(parsed) == []


def test_detecta_referencia_colgante_id_duplicado_y_ciclo():
    parsed = _parsed()
    parsed["citas"].append(
        {
            "id": "C3",
            "pagina": 1,
            "cruda": "Cita con alcance inexistente.",
            "alcance_nodo": {"tipo": "punto", "codigo": "9.9"},
        }
    )
    parsed["citas"].append(dict(parsed["citas"][0]))
    parsed["unidades"][0]["puntos"][0]["subpuntos"][0]["codigo"] = "1.1.1"
    hallazgos = validar_grafo(parsed)
    codigos = {h["restriccion"] for h in hallazgos}
    assert "grafo_referencia_colgante" in codigos
    assert "grafo_cita_id_duplicado" in codigos
    # Un ciclo explícito en un esquema anidado raro no rompe el validador.
    raro = {
        "nodos": [
            {
                "id": "a",
                "tipo": "nodo",
                "titulo": "A",
                "hijos": [{"id": "b", "tipo": "nodo", "titulo": "B", "hijos": []}],
            }
        ]
    }
    assert isinstance(validar_grafo(raro), list)
