"""Expediente de aprendizaje: informe, índice y fuente de la plantilla."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

import aprendizaje  # noqa: E402


def _plantilla() -> dict:
    return {
        "esquema": 2,
        "documento": "Programa Demo 2026",
        "proyecto": "demo",
        "metadatos": {
            "institucion": "Universidad Demo",
            "anio": "2026",
            "anio_cursada": "tercero",
        },
        "observaciones": "La cita que falta es una decisión humana documentada.",
        "formato": "unidad",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "Unidad I",
                "nota": "nota del nodo",
                "hijos": [],
                "citas": [
                    {
                        "texto": "Obra presente",
                        "categoria": "obligatoria",
                        "paginas": "",
                        "pertenece_a": ["n1"],
                        "nota": "nota de la cita",
                    },
                    {
                        "texto": "Cita que falta en el parser",
                        "categoria": "complementaria",
                        "paginas": "",
                        "pertenece_a": ["n1"],
                    },
                ],
            }
        ],
        "citas_generales": [],
        "provenance": {"fecha": "2026-01-01T00:00:00+00:00", "autor": "SOVEREIGN", "nota": ""},
    }


def _parsed() -> dict:
    return {
        "parser_version": "2026-test.1",
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [],
                "citas": [
                    {
                        "texto": "Obra presente",
                        "categoria": "obligatoria",
                        "paginas": "",
                    },
                ],
            },
            {
                "numero": 2,
                "titulo": "Curso de Física",
                "puntos": [],
                "citas": [],
            },
        ],
    }


def _crear_proyecto(home: Path, nombre: str = "demo") -> Path:
    proyecto = home / "proyectos" / nombre
    (proyecto / "verdad").mkdir(parents=True, exist_ok=True)
    (proyecto / "work").mkdir(parents=True, exist_ok=True)
    (proyecto / "verdad" / "verdad.json").write_text(
        json.dumps(_plantilla(), ensure_ascii=False), encoding="utf-8"
    )
    (proyecto / "work" / "parsed.json").write_text(
        json.dumps(_parsed(), ensure_ascii=False), encoding="utf-8"
    )
    (proyecto / "work" / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {
                        "archivo": "programa.pdf",
                        "texto": [
                            {
                                "pagina": 1,
                                "texto": (
                                    "Programa Demo 2026\nUnidad I\nObra presente\n"
                                    "Cita que falta en el parser\n"
                                    "Curso de Física\n"
                                ),
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return proyecto


def test_generar_informe_escribe_md_json_indice_y_no_duplica(tmp_path):
    _crear_proyecto(tmp_path)
    resultado = aprendizaje.generar_informe("demo", home=tmp_path)
    assert resultado["estado"] == "ok"
    md = Path(resultado["md"]).read_text(encoding="utf-8")
    datos = json.loads(Path(resultado["json"]).read_text(encoding="utf-8"))
    assert "Programa Demo 2026" in md
    assert "2026-test.1" in md
    assert "## Estructura" in md
    assert "## Observaciones humanas" in md
    assert "nota del nodo" in md
    assert "nota de la cita" in md
    assert "## Comparación con el parser" in md
    assert "## Mecanismos de falla" in md
    assert "falta" in md and "sobra" in md
    assert "Cita que falta en el parser" in md
    assert "Curso de Física" in md
    assert datos["documento"] == "Programa Demo 2026"
    assert datos["estructura"]["total_nodos"] == 1
    assert datos["estructura"]["total_citas"] == 2
    assert datos["estructura"]["metadatos_llenos"]["anio_cursada"] == "tercero"
    assert datos["estructura"]["notas"]["total"] == 2
    assert datos["mecanismos"]["falta"]["cantidad"] >= 1
    assert datos["mecanismos"]["sobra"]["cantidad"] >= 1
    assert datos["comparacion"]["tabla"]

    indice = tmp_path / "aprendizaje" / "INDICE.md"
    assert indice.is_file()
    assert sum(1 for linea in indice.read_text().splitlines() if linea.startswith("| demo |")) == 1

    aprendizaje.generar_informe("demo", home=tmp_path)
    assert sum(1 for linea in indice.read_text().splitlines() if linea.startswith("| demo |")) == 1
    historial = (tmp_path / "aprendizaje" / "historial.log").read_text().splitlines()
    assert len(historial) == 2


def test_sin_plantilla_sale_cero_y_no_crea_archivos(tmp_path):
    resultado = aprendizaje.generar_informe("inexistente", home=tmp_path)
    assert resultado["estado"] == "sin_plantilla"
    assert not (tmp_path / "aprendizaje").exists()


def test_borrador_mas_nuevo_es_la_fuente(tmp_path):
    proyecto = _crear_proyecto(tmp_path)
    verdad = proyecto / "verdad" / "verdad.json"
    borrador = proyecto / "verdad" / "borrador.json"
    datos = json.loads(verdad.read_text(encoding="utf-8"))
    datos["documento"] = "Programa Demo desde borrador"
    borrador.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    os.utime(verdad, (verdad.stat().st_atime, verdad.stat().st_mtime - 10))
    resultado = aprendizaje.generar_informe("demo", home=tmp_path)
    assert resultado["estado"] == "ok"
    assert resultado["datos"]["fuente"] == "borrador"
    assert "Programa Demo desde borrador" in Path(resultado["md"]).read_text(
        encoding="utf-8"
    )


def test_plantilla_invalida_escribe_informe_sin_excepcion(tmp_path):
    proyecto = _crear_proyecto(tmp_path)
    verdad = proyecto / "verdad" / "verdad.json"
    verdad.write_text('{"esquema": 2, "nodos": [{"tipo": ""}]}', encoding="utf-8")
    resultado = aprendizaje.generar_informe("demo", home=tmp_path)
    assert resultado["estado"] == "invalida"
    assert Path(resultado["md"]).is_file()
    assert "Validación" in Path(resultado["md"]).read_text(encoding="utf-8")
