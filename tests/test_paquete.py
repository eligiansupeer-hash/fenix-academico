"""Contrato .fenix: validador, perfil y assemble mínimo."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))
sys.path.insert(0, str(REPO / "tools"))

from fenix_engine.cli import main  # noqa: E402
from fenix_engine.paquete import construir_paquete, generar_profile, validar_paquete  # noqa: E402


def _proyecto(tmp_path: Path) -> Path:
    ruta = tmp_path / "proyectos" / "demo"
    (ruta / "work").mkdir(parents=True)
    (ruta / "proyecto.json").write_text(
        json.dumps(
            {
                "id": "demo",
                "catedra": "Filosofía Social",
                "carrera": "Sociología",
                "perfil": "teorico",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ruta / "work" / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {
                        "id": "F01",
                        "archivo": "programa.pdf",
                        "sha256": "a" * 64,
                        "paginas": 1,
                        "texto": [
                            {
                                "pagina": 1,
                                "texto": "UNIDAD 1. INTRODUCCIÓN\n1.1. Conceptos básicos.\n",
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (ruta / "work" / "parsed.json").write_text(
        json.dumps(
            {
                "unidades": [
                    {
                        "numero": 1,
                        "etiqueta": "UNIDAD 1",
                        "titulo": "INTRODUCCIÓN",
                        "pagina": 1,
                        "cuerpo": "Texto de unidad.",
                        "puntos": [
                            {
                                "codigo": "1.1",
                                "titulo": "Conceptos básicos",
                                "pagina": 1,
                                "subpuntos": [],
                            }
                        ],
                    }
                ],
                "citas": [
                    {
                        "id": "C1",
                        "fuente_id": "F01",
                        "pagina": 1,
                        "unidad": 1,
                        "punto": "1.1",
                        "cruda": "Autora (2020). Obra de prueba para el paquete.",
                        "categoria": "obligatoria",
                        "alcance_mapeo": "punto",
                    }
                ],
                "bibliografia_general": ["C1"],
                "tiene_general": True,
                "metadatos": {"catedra": "Filosofía Social"},
            }
        ),
        encoding="utf-8",
    )
    return ruta


def test_paquete_valida_contra_contrato_minimo(tmp_path):
    ruta = _proyecto(tmp_path)
    paquete = construir_paquete(ruta)
    assert validar_paquete(paquete) == []
    assert paquete["schema"] == "fenix.package/1"
    assert paquete["secciones"][0]["citas"] == ["C1"]
    assert paquete["fuentes"][0]["sha256"] == "a" * 64
    assert paquete["citas"][0]["texto_exacto"].startswith("Autora")


def test_validador_detecta_campos_invalidos(tmp_path):
    paquete = construir_paquete(_proyecto(tmp_path))
    roto = dict(paquete)
    roto["schema"] = "otro"
    roto["perfil"] = "inventado"
    roto["secciones"] = []
    roto["citas"] = [
        {
            "id": "C1",
            "fuente_id": "F01",
            "pagina": 0,
            "texto_exacto": "corta",
            "verificada": "sí",
            "alcance": "raro",
        }
    ]
    errores = validar_paquete(roto)
    texto = "\n".join(errores)
    assert "schema" in texto
    assert "perfil" in texto
    assert "secciones" in texto
    assert "texto_exacto" in texto
    assert "alcance" in texto


def test_cli_assemble_y_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path))
    ruta = _proyecto(tmp_path)
    # proyecto() usa home()/slug; el proyecto ya está en tmp/proyectos/demo
    assert main(["profile", "demo", "--json"]) == 0
    assert main(["assemble", "demo"]) == 0
    salida = ruta / "out" / "paquete.fenix.json"
    assert salida.is_file()
    datos = json.loads(salida.read_text(encoding="utf-8"))
    assert validar_paquete(datos) == []
    perfil = generar_profile(ruta)
    assert "fingerprint" in perfil
    assert perfil["perfil"]["id"] in {"base", "sin_perfil"}
