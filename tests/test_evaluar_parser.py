"""Métricas diagnósticas del evaluador del parser (sin tocar el parser)."""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import evaluar_parser as ep  # noqa: E402


def test_normalizar_marcadores_equipara_rotulo_y_puntuacion():
    assert ep.normalizar_marcadores("UNIDAD TEMÁTICA I: Trayecto histórico") == (
        ep.normalizar_marcadores("Trayecto historico")
    )
    assert ep.normalizar_marcadores("1.1. Antecedentes") == "antecedentes"
    assert ep.normalizar_marcadores("MÓDULO II Teoría") == "teoria"
    assert ep.normalizar_marcadores("Física General") != "química general"


def test_emparejar_y_metricas_f1():
    esperados = [
        {"tipo": "unidad", "titulo": "UNIDAD I: Álgebra"},
        {"tipo": "punto", "titulo": "1.1. Matrices"},
        {"tipo": "punto", "titulo": "1.2. Determinantes"},
    ]
    obtenidos = [
        {"tipo": "unidad", "titulo": "Algebra"},
        {"tipo": "punto", "titulo": "Matrices"},
        {"tipo": "punto", "titulo": "Vectorial"},
    ]
    literal = ep.emparejar(esperados, obtenidos, campo="titulo", por_tipo=True)
    normalizado = ep.emparejar(
        esperados,
        obtenidos,
        campo="titulo",
        por_tipo=True,
        normalizador=ep.normalizar_marcadores,
    )
    assert len(literal["exactos"]) == 0
    assert len(normalizado["exactos"]) == 2

    metricas = ep._metricas_emparejamiento(normalizado)
    assert metricas["plantilla"] == 3
    assert metricas["parser"] == 3
    assert metricas["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert metricas["recall"] == pytest.approx(2 / 3, abs=1e-4)
    assert metricas["f1"] == pytest.approx(2 / 3, abs=1e-4)


def test_jerarquia_compara_padre_normalizado():
    esperados = [
        {"padre_titulo": "", "titulo": "UNIDAD I"},
        {"padre_titulo": "UNIDAD I", "titulo": "1.1. Tema"},
    ]
    obtenidos = [
        {"padre_titulo": "", "titulo": "Unidad 1"},
        {"padre_titulo": "Unidad 1", "titulo": "Tema"},
    ]
    informe = ep._jerarquia(
        esperados,
        obtenidos,
        [(0, 0), (1, 1)],
        ep.normalizar_marcadores,
    )
    assert informe == {"comparables": 1, "coincide": 1, "distinta": 0}


def test_evaluar_conserva_campos_y_agrega_metricas(tmp_path):
    home = tmp_path / "home"
    proyecto = home / "proyectos" / "demo"
    (proyecto / "verdad").mkdir(parents=True)
    (proyecto / "work").mkdir(parents=True)
    verdad = {
        "esquema": 2,
        "documento": "demo.pdf",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "UNIDAD I: Álgebra",
                "citas": [],
                "hijos": [
                    {"id": "n2", "tipo": "punto", "titulo": "1.1. Matrices", "hijos": []}
                ],
            }
        ],
        "citas_generales": [],
        "orden_corpus": [],
        "anti_ejemplos": [],
    }
    (proyecto / "verdad" / "verdad.json").write_text(
        json.dumps(verdad), encoding="utf-8"
    )
    parsed = {
        "parser_version": "x",
        "calidad": {"nivel": "ok"},
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD I",
                "titulo": "Álgebra",
                "puntos": [{"codigo": "1.1", "titulo": "Matrices", "subpuntos": []}],
            }
        ],
        "citas": [],
        "citas_rechazadas": [],
    }
    (proyecto / "work" / "parsed.json").write_text(
        json.dumps(parsed), encoding="utf-8"
    )
    datos = ep.evaluar(home, incluir_sospechosos=False)
    fila = datos["filas"][0]
    assert fila["nodos"]["enteros"] == 1
    assert fila["nodos"]["exacto_normalizado"] == 2
    assert "f1" in fila["nodos"]["por_tipo"]["unidad"]
    assert datos["totales"]["nodos_plantilla"] == 2
    assert datos["totales"]["nodos_exacto_normalizado"] == 2
    assert datos["totales"]["cobertura_normalizada"] == 1.0
