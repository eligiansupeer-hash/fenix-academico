"""Recuperación del contenido útil de plantillas existentes."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import plantillas_legacy as legacy  # noqa: E402


def test_inventario_cuenta_nodos_citas_y_antiguos(tmp_path):
    proyecto = tmp_path / "proyectos" / "viejo"
    verdad = proyecto / "verdad"
    verdad.mkdir(parents=True)
    import json

    datos = {
        "esquema": 2,
        "nodos": [
            {
                "tipo": "unidad",
                "titulo": "U1",
                "hijos": [],
                "citas": [{"texto": "A (2020). Obra de prueba."}],
            },
            {
                "tipo": "unidad",
                "titulo": "U2",
                "hijos": [
                    {"tipo": "punto", "titulo": "1.1", "hijos": [], "citas": []}
                ],
            },
        ],
        "citas_generales": [{"texto": "B (2021). Otra obra de prueba."}],
        "anti_ejemplos": [{"tipo": "cita", "texto": "no es cita"}],
        "metadatos": {"catedra": "X"},
    }
    (verdad / "verdad.json").write_text(
        json.dumps(datos, ensure_ascii=False), encoding="utf-8"
    )
    filas = legacy.inventario(tmp_path)
    assert len(filas) == 1
    fila = filas[0]
    assert fila["plantilla_version"] == 2
    assert fila["nodos"] == 3
    assert fila["citas"] == 2
    assert fila["anti_ejemplos"] == 1
