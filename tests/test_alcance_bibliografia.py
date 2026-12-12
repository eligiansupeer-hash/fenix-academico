"""Alcance de la bibliografía: un eje independiente de la categoría.

La categoría es la palabra escrita por el profesor.  El alcance es el nivel al
que aplica la lista (punto, subpunto, unidad o cátedra) y se decide por la
posición del bloque, no por el significado de la categoría.
"""

from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_un_solo_bloque_de_citas_es_catedra():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance"] == "catedra"
    assert cita["alcance_origen"] == "posicion"


def test_un_solo_bloque_con_rotulo_de_unidad_es_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "Bibliografía de la unidad:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance"] == "unidad"
    assert cita["alcance_origen"] == "rotulo"


def test_bloques_al_final_de_cada_unidad_son_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "UNIDAD 2. MÁS DATOS\n"
        "CONTENIDOS\n"
        "2.1. Tema tres.\n"
        "Bibliografía:\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
    )
    assert len(r["citas"]) == 2
    assert [c["alcance"] for c in r["citas"]] == ["unidad", "unidad"]
    assert all(c["alcance_origen"] == "posicion" for c in r["citas"])


def test_bloque_tras_un_punto_es_punto_y_al_cerrar_la_unidad_es_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "1.2. Tema dos.\n"
        "Bibliografía:\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
    )
    primera, segunda = r["citas"]
    assert primera["alcance"] == "punto"
    assert segunda["alcance"] == "unidad"
    assert primera["alcance_origen"] == segunda["alcance_origen"] == "posicion"


def test_rotulo_que_declara_la_unidad_gana_sobre_la_posicion():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "Bibliografía de la unidad:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "UNIDAD 2. MÁS DATOS\n"
        "CONTENIDOS\n"
        "2.1. Tema tres.\n"
        "Bibliografía:\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
    )
    primera, segunda = r["citas"]
    assert primera["alcance"] == "unidad"
    assert primera["alcance_origen"] == "rotulo"
    assert segunda["alcance"] == "unidad"
    assert segunda["alcance_origen"] == "posicion"


def test_rotulo_seguido_de_narrativa_y_sin_citas_se_ignora():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA:\n"
        "ESPECIAL\n"
        "La bibliografía es amplia y variada; se consulta en la biblioteca.\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert len(r["citas"]) == 1
    cita = r["citas"][0]
    # "ESPECIAL" está seguido de prosa: es una mención, no declara categoría.
    assert cita["categoria"] is None
    assert cita["categoria_origen"] is None
    # Solo hay un bloque con citas: es la bibliografía de cátedra.
    assert cita["alcance"] == "catedra"


def test_alcance_desconocido_si_no_hay_nodo_previo():
    r = _p(
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "BIBLIOGRAFÍA\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
    )
    assert len(r["citas"]) == 2
    assert all(c["alcance"] == "desconocido" for c in r["citas"])
    assert all(c["alcance_origen"] is None for c in r["citas"])
