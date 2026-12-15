"""Selector único de fuente rectora y gate de fidelidad en parsear_proyecto."""

import hashlib
import json
from pathlib import Path

import pytest
from fenix_engine.cli import _hallazgo_desactualizado
from fenix_engine.fuentes import elegir_fuente_rectora
from fenix_engine.parse import hashes_dependencias, parsear_proyecto


def _programa() -> list[dict]:
    return [
        {
            "pagina": 1,
            "texto": (
                "UNIDAD 1. INTRODUCCIÓN\n"
                "1.1. Conceptos básicos.\n"
                "1.2. Marco normativo.\n"
                "UNIDAD 2. DESARROLLO\n"
                "2.1. Metodología.\n"
                "2.2. Aplicaciones.\n"
            ),
        }
    ]


def _anexo() -> list[dict]:
    return [
        {"pagina": 1, "texto": "PORTADA DEL EXPEDIENTE\nAÑO 2026\n"},
        {"pagina": 2, "texto": "FOJA ÚNICA\nSIN PROGRAMA\n"},
    ]


def _proyecto(tmp_path, meta=None, fidelidad=None) -> Path:
    ruta = tmp_path / "proyecto"
    (ruta / "work").mkdir(parents=True)
    (ruta / "work" / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {"id": "F01", "archivo": "programa.pdf", "texto": _anexo()},
                    {"id": "F02", "archivo": "anexo.pdf", "texto": _programa()},
                ]
            }
        ),
        encoding="utf-8",
    )
    (ruta / "proyecto.json").write_text(
        json.dumps(meta or {"id": "demo"}), encoding="utf-8"
    )
    if fidelidad is not None:
        (ruta / "work" / "fidelidad.json").write_text(
            json.dumps(fidelidad), encoding="utf-8"
        )
    return ruta


def test_fuente_rectora_por_rol_y_por_calidad():
    fuentes = [
        {"id": "F01", "archivo": "programa.pdf", "texto": _anexo()},
        {"id": "F02", "archivo": "anexo.pdf", "texto": _programa()},
    ]
    elegida, resultado = elegir_fuente_rectora({}, fuentes)
    assert elegida["id"] == "F02"
    assert resultado["calidad"]["nivel"] == "ok"
    elegida_rol, _ = elegir_fuente_rectora(
        {"roles": {"programa.pdf": "programa"}}, fuentes
    )
    assert elegida_rol["id"] == "F01"


def test_fuente_rectora_desempata_por_nombre_solo_si_iguala():
    iguales = [
        {"id": "F02", "archivo": "b.pdf", "texto": _programa()},
        {"id": "F01", "archivo": "a.pdf", "texto": _programa()},
    ]
    elegida, _ = elegir_fuente_rectora({}, iguales)
    assert elegida["id"] == "F01"


def test_parsear_proyecto_sin_fidelidad_agrega_nota_y_dependencias(tmp_path):
    ruta = _proyecto(tmp_path)
    resultado = parsear_proyecto(ruta)
    assert resultado["fidelidad"]["estado"] == "sin_fidelidad"
    deps = resultado["parser_dependencias"]
    assert set(deps) >= {"parse.py", "segmentar.py", "cobertura.py", "fuentes.py"}
    assert deps["parse.py"] == hashlib.sha256(
        (Path(__file__).resolve().parents[1] / "engine" / "fenix_engine" / "parse.py").read_bytes()
    ).hexdigest()
    assert (ruta / "work" / "parsed.json").is_file()


def test_parsear_proyecto_con_fidelidad_dudosa_no_sale_ok(tmp_path):
    ruta = _proyecto(
        tmp_path,
        fidelidad={
            "documentos": {"ok": 0, "dudosa": 1, "rota": 0},
            "resumen": {"ok": 0, "dudosas": 1, "rotas": 0},
            "fuentes": [{"fuente": "programa.pdf", "bandera": "dudosa"}],
        },
    )
    resultado = parsear_proyecto(ruta)
    assert resultado["fidelidad"]["estado"] == "dudosa"
    assert resultado["calidad"]["nivel"] == "dudoso"
    assert "extraccion_dudosa" in resultado["calidad"]["motivos"]


def test_parsear_proyecto_con_fidelidad_rota_no_parsea(tmp_path):
    ruta = _proyecto(
        tmp_path,
        fidelidad={
            "documentos": {"ok": 0, "dudosa": 0, "rota": 1},
            "resumen": {"ok": 0, "dudosas": 0, "rotas": 1},
            "fuentes": [{"fuente": "programa.pdf", "bandera": "rota"}],
        },
    )
    with pytest.raises(SystemExit, match="extracción rota"):
        parsear_proyecto(ruta)
    assert not (ruta / "work" / "parsed.json").exists()


def test_validate_avisa_si_cambia_hash_de_dependencia():
    from fenix_engine.parse import PARSER_HASH, PARSER_VERSION

    parsed = {
        "parser_version": PARSER_VERSION,
        "parser_hash": PARSER_HASH,
        "parser_dependencias": {**hashes_dependencias(), "segmentar.py": "0" * 64},
    }
    hallazgo = _hallazgo_desactualizado(parsed)
    assert hallazgo is not None
    assert hallazgo["restriccion"] == "parseo_desactualizado"
    assert hallazgo["evidencia"]["dependencias_cambiadas"] == ["segmentar.py"]
