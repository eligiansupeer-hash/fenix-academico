"""Auditoría de la extracción (`fenix ingest --verificar`): lo que recibe el parser."""

from copy import deepcopy

from fenix_engine.ingest import auditar_extraccion


def _datos() -> dict:
    return {
        "fuentes": [
            {
                "id": "F01",
                "archivo": "programa.pdf",
                "texto": [
                    {"pagina": 1, "texto": "x" * 200},
                    {"pagina": 2, "texto": "corto"},
                    {"pagina": 3, "texto": ""},
                    {"pagina": 4, "texto": "ﬁ ﬂ ﬀ error \ufffd"},
                ],
            },
            {
                "id": "F02",
                "archivo": "anexo.docx",
                "estado": "sin_extractor",
            },
        ]
    }


def test_informe_por_fuente_y_pagina():
    informe = auditar_extraccion(_datos())
    fuente = informe["fuentes"][0]
    assert fuente["archivo"] == "programa.pdf"
    assert [p["pagina"] for p in fuente["paginas"]] == [1, 2, 3, 4]
    assert fuente["paginas"][0] == {
        "pagina": 1,
        "caracteres": 200,
        "palabras": 1,
        "banderas": [],
    }
    assert fuente["paginas"][1]["banderas"] == ["texto_muy_corto"]
    assert fuente["paginas"][2]["banderas"] == ["pagina_sin_texto"]
    assert fuente["paginas"][3]["banderas"] == [
        "caracteres_reemplazo",
        "ligaduras",
        "texto_muy_corto",
    ]


def test_totales_y_fuente_sin_extractor():
    informe = auditar_extraccion(_datos())
    fuente = informe["fuentes"][1]
    assert fuente["sin_extractor"] is True
    assert fuente["paginas"] == []
    assert informe["totales"] == {
        "fuentes": 2,
        "paginas": 4,
        "caracteres": 200 + 5 + 0 + len("ﬁ ﬂ ﬀ error \ufffd"),
        "palabras": 1 + 1 + 0 + 5,
        "paginas_con_banderas": 3,
    }


def test_auditoria_no_modifica_la_extraccion():
    datos = _datos()
    antes = deepcopy(datos)
    auditar_extraccion(datos)
    assert datos == antes
