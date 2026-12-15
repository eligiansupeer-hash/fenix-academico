"""Regresiones de la segmentación real de bibliografía (parser .13)."""

from fenix_engine.parse import parsear


def _parsear(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_entradas_numeradas_no_se_fusionan():
    resultado = _parsear(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Primer tema.\n"
        "BIBLIOGRAFÍA ESPECÍFICA\n"
        "1. Primera, Ana. (2000). Obra uno.\n"
        "2. Segunda, Beto. (2001). Obra dos.\n"
        "3. Tercera, Caro. (2002). Obra tres.\n"
    )
    assert len(resultado["citas"]) == 3
    assert [cita["cruda"][:1] for cita in resultado["citas"]] == ["1", "2", "3"]


def test_vinetas_con_espacio_de_ancho_cero_separan_entradas():
    resultado = _parsear(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Primer tema.\n"
        "BIBLIOGRAFÍA OBLIGATORIA\n"
        "\u25cf\u200b Alfa, A. (2000). Obra uno.\n"
        "\u25cf\u200b Beta, B. (2001). Obra dos.\n"
    )
    assert len(resultado["citas"]) == 2
    assert all("\u200b" not in cita["cruda"] for cita in resultado["citas"])


def test_anexo_documental_es_una_entrada_por_fuente():
    resultado = _parsear(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Primer tema.\n"
        "Anexo documental\n"
        "Ley 1420\n"
        "Ley Lainez\n"
        "Bibliografía obligatoria.\n"
        "Autora, Ana. (2000). Obra.\n"
    )
    categorias = [cita.get("categoria") for cita in resultado["citas"]]
    assert "ampliatoria" in categorias
    assert len([c for c in categorias if c == "ampliatoria"]) == 2
    assert any("Ley 1420" in cita["cruda"] for cita in resultado["citas"])


def test_parte_y_unidad_con_el_mismo_numero_no_se_fusionan():
    resultado = _parsear(
        "PARTE I. MARCO GENERAL\n"
        "UNIDAD 1. PRIMER TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Primer punto.\n"
    )
    tipos = [(u["numero"], u["tipo_contenedor"]) for u in resultado["unidades"]]
    assert (1, "parte") in tipos
    assert (1, "unidad") in tipos


def test_celda_de_cronograma_no_es_unidad():
    resultado = _parsear(
        "UNIDAD TEMÁTICA 1. AUDITORÍA\n"
        "Temas 1 a 5\n"
        "1. Concepto.\n"
        "Temas 20 a 36\n"
        "20. Otro concepto.\n"
    )
    assert len(resultado["unidades"]) == 1
    assert resultado["unidades"][0]["numero"] == 1
