"""Regresiones de los bugs encontrados sobre tres programas reales.

Cada test fija un fallo observado en:
  - UTN FRBA, Hidráulica General y Aplicada (ingeniería)
  - UNLP Informática, Programación I (secciones letradas)
  - UNLP Jurídicas, Derecho Civil I (bolillas)
"""

from fenix_engine.parse import parsear


def _parse(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_bug_s_no_crea_unidad_fantasma():
    r = _parse(
        "UNIDAD 1. PROPIEDADES FÍSICAS DE LOS FLUIDOS\n"
        "Bloques: Tecnologías Básicas (60 hs reloj) /Tecnologías Aplicadas\n"
        "1.1. Definición de fluido.\n"
    )
    assert [u["numero"] for u in r["unidades"]] == [1]
    assert [u["etiqueta"] for u in r["unidades"]] == ["UNIDAD 1"]


def test_titulo_no_se_come_el_primer_item():
    r = _parse(
        "BOLILLA I.\n"
        "1.- El Derecho objetivo. Concepto. Ramas del Derecho objetivo.\n"
        "evolución histórica. Su papel actual frente a las demás ramas.\n"
        "2.- Las compilaciones, consolidaciones y los códigos.\n"
    )
    unidad = r["unidades"][0]
    assert unidad["titulo"] == "BOLILLA I"
    assert [p["codigo"] for p in unidad["puntos"]] == ["1.1", "1.2"]


def test_bibliografia_se_cierra_en_el_bloque_administrativo():
    r = _parse(
        "UNIDAD I\n"
        "CONTENIDOS\n"
        "a.- Concepto de intervención social.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social.\n"
        "CRONOGRAMA DICTADO DE CLASES:\n"
        "Parciales: 1 solo parcial integrador.\n"
        "Atentamente.\n"
        "Prof. Titular\n"
    )
    assert len(r["citas"]) == 1
    assert "Carballeda" in r["citas"][0]["autores"][0]


def test_cita_sin_anio_se_rechaza_pero_no_se_pierde():
    r = _parse(
        "UNIDAD I\n"
        "BIBLIOGRAFÍA\n"
        "- Atentamente.\n"
        "- Grassi, Estela. S/F. La cuestión social y la pobreza.\n"
    )
    assert len(r["citas"]) == 1
    assert r["citas"][0]["anio"] is None
    assert r["citas"][0]["confianza"] == "alta"  # tiene s/f
    assert len(r["citas_rechazadas"]) == 1
    assert r["citas_rechazadas"][0]["motivo"] == "no_es_cita"


def test_secciones_letradas_son_unidades():
    r = _parse(
        "A - Introducción. Conceptos básicos\n"
        "Definiciones. Modelización de problemas.\n"
        "B - Datos y Tipos de datos\n"
        "Constantes y variables.\n"
        "C - Algoritmos. Instrucciones\n"
        "Estructuras de control.\n"
    )
    assert r["estilo_jerarquia"] == "SECCIONES_LETRADAS"
    assert [u["numero"] for u in r["unidades"]] == [1, 2, 3]


def test_numero_de_ley_no_es_numero_de_punto():
    r = _parse(
        "BOLILLA III.\n"
        "1.- El sujeto de la relación jurídica.\n"
        "26.529 de derechos del paciente y su modificación.\n"
        "2.- La costumbre y sus elementos.\n"
    )
    codigos = [p["codigo"] for p in r["unidades"][0]["puntos"]]
    assert codigos == ["3.1", "3.2"]
