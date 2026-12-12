"""Sub-rótulos de categoría dentro de un bloque de bibliografía.

El documento real (Derecho Civil I UNLP) parte la bibliografía general en dos
sub-bloques: ``GENERAL`` y ``ESPECIAL``.  ``ESPECIAL`` es sinónimo de
``complementaria``.  El rótulo original se conserva como evidencia.
"""

import json
from pathlib import Path

import pytest
from fenix_engine.parse import parsear

REPO = Path(__file__).resolve().parents[1]


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _categorias(r: dict) -> list[str | None]:
    return [c["categoria"] for c in r["citas"]]


def _rotulos(r: dict) -> list[str | None]:
    return [c["rotulo"] for c in r["citas"]]


# --- 1. Corte GENERAL / ESPECIAL -------------------------------------------


def test_general_y_especial_cortan_en_la_cita_correcta():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "GENERAL\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
        "ESPECIAL\n"
        "- Montaño, Carlos (2000). La naturaleza del servicio social. Cortez.\n"
    )
    assert len(r["citas"]) == 3
    assert _categorias(r) == ["general", "general", "complementaria"]
    assert _rotulos(r) == ["GENERAL", "GENERAL", "ESPECIAL"]
    # El corte cae exactamente en la primera cita posterior al rótulo.
    assert r["citas"][2]["cruda"].startswith("Montaño")


def test_rotulo_no_se_normaliza():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "Bibliografía de la unidad\n"
        "Bibliografía específica\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["categoria"] == "especifica"
    assert cita["rotulo"] == "Bibliografía específica"


# --- 2. "ESPECIAL" dentro de una cita no cambia la categoría ----------------


def test_especial_dentro_de_una_cita_no_cambia_la_categoria():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "GENERAL\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "- ESPECIAL, Juan (2001). Título de la obra. Editorial.\n"
    )
    assert len(r["citas"]) == 2
    assert _categorias(r) == ["general", "general"]
    assert _rotulos(r) == ["GENERAL", "GENERAL"]


def test_especial_con_texto_extra_no_es_rotulo():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "ESPECIAL Nuevo Código Civil y Comercial\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    # La línea no es un rótulo corto (5 palabras): no cambia la categoría.
    assert _categorias(r) == ["general"]
    assert _rotulos(r) == [None]


# --- 3. Sinónimos -----------------------------------------------------------


@pytest.mark.parametrize(
    ("rotulo", "categoria"),
    [
        ("ESPECÍFICA", "especifica"),
        ("ESPECIFICA", "especifica"),
        ("OBLIGATORIA", "especifica"),
        ("BÁSICA", "especifica"),
        ("COMPLEMENTARIA", "complementaria"),
        ("ESPECIAL", "complementaria"),
    ],
)
def test_sinonimos_de_categoria(rotulo: str, categoria: str):
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA:\n"
        f"{rotulo}\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["categoria"] == categoria
    assert cita["rotulo"] == rotulo


# --- 4. Sin sub-rótulos: comportamiento histórico ---------------------------


def test_sin_subrotulos_la_general_sigue_siendo_general():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert _categorias(r) == ["general"]
    assert _rotulos(r) == [None]
    assert r["citas"][0]["alcance_mapeo"] == "general"


def test_schema_del_contrato_declara_rotulo():
    schema = json.loads(
        (REPO / "contract" / "fenix.package.v1.schema.json").read_text(encoding="utf-8")
    )
    rotulo = schema["properties"]["citas"]["items"]["properties"]["rotulo"]
    assert rotulo["type"] == ["string", "null"]
