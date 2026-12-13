"""Citas que el PDF corta después de un conector o de dos puntos.

La línea siguiente continúa la entrada aunque empiece en mayúscula. Un rótulo
conocido o un autor con año cortan igual: no son continuación.
"""

from fenix_engine.parse import (
    _titulo_de_cita,
    inicia_entrada_bibliografia,
    parsear,
    termina_en_conector,
)


def _p(entrada: str) -> dict:
    texto = (
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        + entrada
    )
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_dos_puntos_no_cortan_la_entrada_y_el_titulo_no_queda_colgado():
    """Caso real de Investigación Social I, pág. 12 (Baranger, 2009)."""
    r = _p(
        "5.2. Baranger, D. (2009). Construcción y análisis de datos. Introducción "
        "al uso de técnicas cuantitativas en la investigación social. Posadas, "
        "Argentina: Editorial\n"
        "Universitaria de Misiones. Capítulo 2: La matriz de datos. p. 13-19.\n"
    )
    assert len(r["citas"]) == 1
    cita = r["citas"][0]
    assert "Editorial Universitaria de Misiones" in cita["cruda"]
    assert "Capítulo 2: La matriz de datos. p. 13-19." in cita["cruda"]
    assert cita["titulo"].endswith("técnicas cuantitativas en la investigación social")
    assert not cita["titulo"].endswith((":", ",", " y", " de"))


def test_conector_y_no_corta_aunque_la_continuacion_empiece_en_mayuscula():
    """Caso real de Comunicación Comunitaria (Altschuler): «…geografía y»."""
    r = _p(
        "ALTSCHULER, BÁRBARA (2013). Territorio y desarrollo: aportes de la "
        "geografía y\n"
        "Otras disciplinas para repensarlos. Theomai.\n"
    )
    assert len(r["citas"]) == 1
    assert "Otras disciplinas para repensarlos" in r["citas"][0]["cruda"]


def test_comilla_abierta_y_dos_puntos_dejan_la_entrada_abierta():
    assert termina_en_conector("AUTOR, A. (2019). Un título:")
    assert termina_en_conector("AUTOR, A. (2019). Un título y")
    assert termina_en_conector('AUTOR, A. (2019). “')
    assert not termina_en_conector("AUTOR, A. (2019). Un título completo.")


def test_rotulo_conocido_corta_aunque_la_anterior_cuelgue():
    assert not inicia_entrada_bibliografia(
        "Bibliografía", "AUTOR, A. (2019). Un título:"
    )
    assert not inicia_entrada_bibliografia(
        "Contenidos", "AUTOR, A. (2019). Un título y"
    )
    assert not inicia_entrada_bibliografia(
        "Objetivos", "AUTOR, A. (2019). Un título:"
    )


def test_autor_con_anio_corta_aunque_la_anterior_cuelgue():
    assert inicia_entrada_bibliografia(
        "OTRO, B. (2020). Otro título.", "AUTOR, A. (2019). Un título:"
    )
    assert inicia_entrada_bibliografia(
        "SÁNCHEZ, C. (2021). Tercero.", "AUTOR, A. (2019). Un título y"
    )


def test_titulo_de_cita_no_descarta_el_resto_de_la_linea():
    cruda = (
        "5.2. Baranger, D. (2009). Construcción y análisis de datos. Posadas, "
        "Argentina: Editorial Universitaria de Misiones. Capítulo 2."
    )
    titulo = _titulo_de_cita(cruda, "Baranger", 2009)
    assert titulo == "Construcción y análisis de datos"
