"""F8: traza por línea, votos simbólicos, fusión híbrida reversible."""

from __future__ import annotations

import copy
import json

from fenix_engine.fusion import (
    clase_simbolica_de_lineas,
    fusionar,
    mapear_decision,
    simbolico_a_votos,
    votos_conexionistas,
)


def _lineas():
    return [
        {
            "indice": 0,
            "pagina": 1,
            "texto": "UNIDAD I: INTRODUCCIÓN",
            "tamano": 16,
            "negrita": 1.0,
        },
        {
            "indice": 1,
            "pagina": 1,
            "texto": "1.1. Concepto de comunidad",
            "tamano": 11,
            "negrita": 0.8,
        },
        {
            "indice": 2,
            "pagina": 1,
            "texto": "La comunidad se define por vínculos.",
            "tamano": 11,
        },
        {
            "indice": 3,
            "pagina": 1,
            "texto": "Carballeda, A. (2002). La intervención en lo social. Paidós.",
            "tamano": 11,
        },
    ]


def _parsed():
    return {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD I",
                "titulo": "INTRODUCCIÓN",
                "pagina": 1,
                "cuerpo": "La comunidad se define por vínculos.",
                "puntos": [
                    {
                        "codigo": "1.1",
                        "titulo": "Concepto de comunidad",
                        "pagina": 1,
                        "contenido": "",
                        "subpuntos": [],
                    }
                ],
            }
        ],
        "citas": [
            {
                "id": "C1",
                "pagina": 1,
                "cruda": "Carballeda, A. (2002). La intervención en lo social. Paidós.",
            }
        ],
        "descartado": [],
        "citas_rechazadas": [],
    }


def test_traza_simbolica_clasifica_todas_las_lineas_y_no_muta():
    lineas = _lineas()
    parsed = _parsed()
    antes = copy.deepcopy(parsed)
    traza = clase_simbolica_de_lineas(parsed, lineas)
    assert parsed == antes
    assert [fila["clase"] for fila in traza] == ["contenedor", "punto", "prosa", "cita"]
    assert [fila["indice"] for fila in traza] == [0, 1, 2, 3]
    votos = simbolico_a_votos(traza)
    assert votos[0] == {"indice": 0, "clase": "contenedor"}


def test_votos_conexionistas_se_abstienen_sin_inventar_calibracion():
    lineas = _lineas()
    votos = votos_conexionistas(lineas)
    assert len(votos) == len(lineas)
    for voto in votos:
        assert "clase" in voto
        assert "abstener" in voto
        assert set(voto["bosque"]) >= {"clase", "score", "margen", "abstener"}
        assert set(voto["senales"]) >= {"clase", "score", "margen"}


class _BosqueAbstiene:
    def votar(self, _features):
        return {}


def test_fusion_preserva_todas_las_lineas_y_lista_revisiones():
    lineas = _lineas()
    resultado = fusionar(lineas, _parsed(), bosque=_BosqueAbstiene())
    assert len(resultado["decisiones"]) == len(lineas)
    assert len(resultado["traza"]) == len(lineas)
    # Nada desaparece: cada texto de entrada aparece en la estructura o en
    # descartado/preámbulo/cuerpos/citas de la salida.
    serializado = json.dumps(resultado["estructura"], ensure_ascii=False).lower()
    for linea in lineas:
        assert linea["texto"].split()[0].lower() in serializado
    # Las abstenciones se conservan como revisión, nunca como ok.
    assert resultado["revisiones"]
    assert all(
        r["origen"] in {"revision_humana", "formato_desconocido"}
        for r in resultado["revisiones"]
    )
    assert resultado["perdidas"] == 0


def test_mapear_decision_conserva_motivo_y_no_descarta():
    clase, revision = mapear_decision(
        {
            "indice": 2,
            "clase": None,
            "origen": "formato_desconocido",
            "confianza": 0.0,
            "evidencia": {"motivo": "sin_evidencia"},
        }
    )
    assert clase == "prosa"
    assert revision is not None
    assert revision["motivo"] == "sin_evidencia"
    clase2, revision2 = mapear_decision(
        {
            "indice": 3,
            "clase": "cuerpo",
            "origen": "revision_humana",
            "confianza": 0.4,
            "evidencia": {"motivo": "margen_insuficiente"},
        }
    )
    assert clase2 == "prosa"
    assert revision2["motivo"] == "margen_insuficiente"


def test_cli_parse_simbolico_por_defecto_e_hibrido_escribe_sidecar(tmp_path, monkeypatch):
    import json
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "engine"))
    from fenix_engine.cli import main

    monkeypatch.setenv("FENIX_HOME", str(tmp_path))
    ruta = tmp_path / "proyectos" / "demo"
    (ruta / "work").mkdir(parents=True)
    (ruta / "proyecto.json").write_text(
        json.dumps({"id": "demo", "catedra": "Demo"}, ensure_ascii=False),
        encoding="utf-8",
    )
    texto = (
        "UNIDAD I: INTRODUCCIÓN\n"
        "1.1. Concepto de comunidad\n"
        "La comunidad se define por vínculos.\n"
        "Carballeda, A. (2002). La intervención en lo social. Paidós.\n"
    )
    (ruta / "work" / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {
                        "id": "F01",
                        "archivo": "demo.pdf",
                        "sha256": "a" * 64,
                        "paginas": 1,
                        "texto": [{"pagina": 1, "texto": texto}],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert main(["parse", "demo"]) == 0
    simbolico = (ruta / "work" / "parsed.json").read_text(encoding="utf-8")
    assert not (ruta / "work" / "parsed_hibrido.json").exists()

    assert main(["parse", "demo", "--modo", "hibrido"]) == 0
    # El modo simbólico (parsed.json) queda intacto; el híbrido es sidecar.
    assert (ruta / "work" / "parsed.json").read_text(encoding="utf-8") == simbolico
    hibrido = json.loads((ruta / "work" / "parsed_hibrido.json").read_text(encoding="utf-8"))
    assert hibrido["modo"] == "hibrido"
    assert hibrido["provenance"]["default_simbolico"] is True
    assert len(hibrido["traza"]) >= 4
    assert "revisiones" in hibrido and "hallazgos" in hibrido
    assert hibrido["perdidas"] == 0

    assert main(["parse", "demo", "--modo", "hibrido", "--aplicar-seguras"]) == 0
    hibrido2 = json.loads(
        (ruta / "work" / "parsed_hibrido.json").read_text(encoding="utf-8")
    )
    assert hibrido2["aplicar_seguras"] is True
