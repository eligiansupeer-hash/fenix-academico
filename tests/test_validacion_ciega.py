"""F12: validación ciega determinista, hashes y decisión de default."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "engine"))

import validacion_ciega as vc  # noqa: E402


def test_verificar_manifiesto_detecta_cambios_de_verdad(tmp_path):
    ruta = tmp_path / "proyectos" / "demo" / "verdad"
    ruta.mkdir(parents=True)
    archivo = ruta / "verdad.json"
    archivo.write_text('{"esquema": 2}', encoding="utf-8")
    sha = hashlib.sha256(archivo.read_bytes()).hexdigest()
    manifiesto = {
        "documentos": [
            {"proyecto": "demo", "split": "holdout", "sha256_verdad": sha}
        ]
    }
    assert vc.verificar_manifiesto(tmp_path, manifiesto)["ok"] is True
    archivo.write_text('{"esquema": 2, "cambio": true}', encoding="utf-8")
    resultado = vc.verificar_manifiesto(tmp_path, manifiesto)
    assert resultado["ok"] is False
    assert resultado["filas"][0]["ok"] is False


def test_metricas_parseo_adaptan_hybrid_y_deciden_simbolico():
    verdad = {
        "esquema": 2,
        "nodos": [
            {
                "tipo": "unidad",
                "titulo": "UNIDAD I: INTRODUCCIÓN",
                "hijos": [
                    {"tipo": "punto", "titulo": "Concepto", "hijos": [], "citas": []}
                ],
                "citas": [],
            }
        ],
        "citas_generales": [],
    }
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD I",
                "titulo": "INTRODUCCIÓN",
                "puntos": [{"codigo": "1.1", "titulo": "Concepto", "subpuntos": []}],
            }
        ],
        "citas": [{"id": "C1", "pagina": 1, "texto": "Autora (2020). Obra de prueba."}],
    }
    metricas = vc.metricas_parseo(verdad, parsed)
    assert metricas["nodos"]["plantilla"] == 2
    assert metricas["nodos"]["exacto_normalizado"] == 2
    assert metricas["citas"]["parser"] == 1
    simbolico = {"nodos": metricas["nodos"]}
    hibrido_peor = {
        "nodos": {
            **metricas["nodos"],
            "exacto_normalizado": 0,
            "jerarquia": {"coincide": 0},
        },
        "perdidas": 0,
    }
    decision = vc.decidir_default(simbolico, hibrido_peor)
    assert decision["modo_recomendado"] == "simbolico"
    assert "nodos_normalizados_menor" in decision["motivos"]
    hibrido_igual = {"nodos": metricas["nodos"], "perdidas": 0}
    assert vc.decidir_default(simbolico, hibrido_igual)["modo_recomendado"] == "hibrido"
