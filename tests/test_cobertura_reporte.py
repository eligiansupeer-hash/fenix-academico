"""Reporte de contabilidad por categorías (herramienta CLI, sin escritura)."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import cobertura as reporte  # noqa: E402


def test_clasifica_atribuida_rotulo_mobiliario_y_desconocida():
    estructura = {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD 1",
                "titulo": "DATOS",
                "cuerpo": "Texto conservado en el cuerpo de la unidad.",
                "puntos": [],
            }
        ],
        "citas": [],
        "citas_rechazadas": [],
        "descartado": [
            {"pagina": 1, "texto": "OBJETIVOS", "motivo": "rotulo"},
            {"pagina": 1, "texto": "Nota al margen", "motivo": "preambulo_sin_unidad"},
        ],
    }
    lineas = [
        {"indice": 0, "pagina": 1, "texto": "UNIDAD 1. DATOS"},
        {"indice": 1, "pagina": 1, "texto": "Texto conservado en el cuerpo de la unidad."},
        {"indice": 2, "pagina": 1, "texto": "OBJETIVOS"},
        {"indice": 3, "pagina": 1, "texto": "Nota al margen"},
        {"indice": 4, "pagina": 1, "texto": "________"},
        {"indice": 5, "pagina": 1, "texto": "A"},
    ]
    informe = reporte.evaluar_cobertura(estructura, lineas)
    assert informe["total"] == 6
    assert informe["categorias"]["atribuida"] == 2
    assert informe["categorias"]["rotulo"] == 1
    assert informe["categorias"]["seccion_excluida"] == 1
    assert informe["categorias"]["mobiliario"] == 1
    assert informe["categorias"]["desconocida"] == 1
    assert informe["desconocidas"][0]["texto"] == "A"
    assert informe["desconocidas"][0]["indice"] == 5
