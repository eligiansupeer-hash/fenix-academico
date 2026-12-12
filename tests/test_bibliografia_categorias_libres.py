"""Categorías literales libres: la palabra del documento manda.

Si el documento escribe ``Bibliografía Adicional`` o ``BIBLIOGRAFÍA
AMPLIATORIA``, esa palabra es la categoría aunque no esté en el vocabulario
conocido. No se traduce ni se interpreta. Un rótulo de alcance (``de la
unidad``, ``punto``, ``de la cátedra``) no es categoría.
"""

import pytest
from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _citas(r: dict) -> list[dict]:
    return r["citas"]


def test_bibliografia_adicional_es_categoria_y_no_toca_alcance():
    base = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "Bibliografía Adicional\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = _citas(r)[0]
    assert cita["categoria"] == "adicional"
    assert cita["rotulo"] == "Bibliografía Adicional"
    assert cita["categoria_origen"] == "literal"
    # El rótulo de categoría no cambia el eje de alcance.
    assert cita["alcance"] == _citas(base)[0]["alcance"]
    assert cita["alcance_origen"] == _citas(base)[0]["alcance_origen"]


@pytest.mark.parametrize(
    ("rotulo", "categoria"),
    [
        ("BIBLIOGRAFÍA AMPLIATORIA", "ampliatoria"),
        ("AMPLIATORIA", "ampliatoria"),
        ("Bibliografía Adicional", "adicional"),
        ("ADICIONAL", "adicional"),
        ("Bibliografía de Consulta", "de consulta"),
    ],
)
def test_palabra_desconocida_se_guarda_como_categoria(rotulo: str, categoria: str):
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        f"{rotulo}\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = _citas(r)[0]
    assert cita["categoria"] == categoria
    assert cita["rotulo"] == rotulo
    assert cita["categoria_origen"] == "literal"


def test_bibliografia_de_la_unidad_no_es_categoria_y_marca_alcance():
    r = _p(
        "UNIDAD 3. DATOS\n"
        "CONTENIDOS\n"
        "3.1. Tema uno.\n"
        "Bibliografía de la Unidad 3\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = _citas(r)[0]
    assert cita["categoria"] is None
    assert cita["rotulo"] is None
    assert cita["alcance"] == "unidad"
    assert cita["alcance_origen"] == "rotulo"


def test_rotulo_de_alcance_suelto_no_pisa_la_categoria_anterior():
    r = _p(
        "UNIDAD TEMÁTICA: Primera\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "AMPLIATORIA\n"
        "DE LA UNIDAD TEMÁTICA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = _citas(r)[0]
    assert cita["categoria"] == "ampliatoria"
    assert cita["rotulo"] == "AMPLIATORIA"
    assert cita["alcance"] == "unidad"


def test_documento_sin_rotulos_sigue_con_categoria_null():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = _citas(r)[0]
    assert cita["categoria"] is None
    assert cita["rotulo"] is None


def test_pie_de_pagina_entre_lineas_no_corta_la_cita():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "AMPLIATORIA\n"
        "- Kandel, Eric (2007). En busca de la memoria. Katz\n"
        "----------------------------\n"
        "Firma Profesor/a\n"
        "Titular y/ responsable\n"
        "Editores.\n"
        "- Makari, George (2012). Revolución en mente. Sextopiso.\n"
    )
    primera, segunda = _citas(r)
    assert primera["cruda"].endswith("Katz Editores.")
    assert segunda["cruda"].startswith("Makari")
    assert primera["categoria"] == segunda["categoria"] == "ampliatoria"


def test_fragmento_de_tabla_con_comilla_abierta_no_es_cita():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "-Freud, S. “Sobre el\n"
    )
    assert r["citas"] == []
