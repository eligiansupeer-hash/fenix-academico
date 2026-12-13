"""Señales puras de forma: no necesitan PDF ni corpus."""

import pytest
from fenix_engine.senales import contexto_de_lineas, features


def _linea(**extra):
    base = {"texto": "texto", "tamano": 11.0, "negrita": 0.0, "sangria": 0.0, "y0": 100.0}
    base.update(extra)
    return base


def _contexto(**extra):
    base = {
        "cuerpo": 11.0,
        "alto_pagina": 842.0,
        "salto_mediano": 14.0,
        "previo": None,
        "repetido": 0.0,
        "borde": 0.0,
        "en_bibliografia": 0.0,
    }
    base.update(extra)
    return base


def test_doce_senales_del_diseno_estan_presentes():
    """El contrato de §9.1 no se negocia: las doce señales base están."""
    valores = features(_linea(), _contexto())
    for nombre in (
        "tamano_rel",
        "negrita",
        "mayusculas",
        "sangria",
        "largo",
        "numeral",
        "vineta",
        "termina_conector",
        "dos_puntos",
        "espacio_previo",
        "rotulo",
        "posicion_rel",
    ):
        assert nombre in valores
        assert isinstance(valores[nombre], float)


def test_tamano_negrita_mayusculas_y_largo():
    valores = features(
        _linea(texto="UNIDAD I", tamano=22.0, negrita=0.5), _contexto(cuerpo=11.0)
    )
    assert valores["tamano_rel"] == pytest.approx(2.0)
    assert valores["negrita"] == pytest.approx(0.5)
    assert valores["mayusculas"] == pytest.approx(1.0)
    assert valores["largo"] == pytest.approx(len("UNIDAD I") / 80)


def test_sangria_y_posicion_se_normalizan():
    valores = features(_linea(sangria=24.0, y0=421.0), _contexto())
    assert valores["sangria"] == pytest.approx(2.0)
    assert valores["posicion_rel"] == pytest.approx(0.5)
    tope = features(_linea(sangria=400.0), _contexto())
    assert tope["sangria"] == pytest.approx(6.0)


def test_espacio_previo_mide_lo_que_excede_el_avance_mediano():
    contexto = _contexto(previo={"texto": "antes", "tamano": 11.0, "y0": 100.0})
    valores = features(_linea(y0=140.0), contexto)
    assert valores["espacio_previo"] == pytest.approx((40.0 - 14.0) / 12.0)
    assert features(_linea(y0=100.0), contexto)["espacio_previo"] == 0.0


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("1. Introducción", 1.0),
        ("1.1. Contenidos mínimos", 1.0),
        ("1.- El Derecho objetivo", 1.0),
        ("IV. Tema", 0.6),
        ("a) inciso", 0.7),
        ("PRIMERO: concepto", 0.7),
        ("Sin marca inicial", 0.0),
    ],
)
def test_numeral_inicial(texto, esperado):
    assert features(_linea(texto=texto), _contexto())["numeral"] == esperado


def test_vineta_reutiliza_el_regex_del_parser():
    assert features(_linea(texto="- item de lista"), _contexto())["vineta"] == 1.0
    assert features(_linea(texto="• otro item"), _contexto())["vineta"] == 1.0
    assert features(_linea(texto="texto normal"), _contexto())["vineta"] == 0.0


def test_cierre_de_linea_conector_y_dos_puntos():
    conector = features(_linea(texto="La geografía y"), _contexto())
    assert conector["termina_conector"] == 1.0
    assert conector["dos_puntos"] == 0.0
    dos_puntos = features(_linea(texto="Contenidos:"), _contexto())
    assert dos_puntos["dos_puntos"] == 1.0
    assert dos_puntos["termina_conector"] == 0.0


def test_rotulo_es_contenedor_y_seccion_es_administrativa():
    unidad = features(_linea(texto="UNIDAD II"), _contexto())
    assert unidad["rotulo"] == 1.0
    assert unidad["seccion"] == 0.0

    bibliografia = features(_linea(texto="BIBLIOGRAFÍA OBLIGATORIA"), _contexto())
    assert bibliografia["rotulo"] == 0.0
    assert bibliografia["seccion"] == 1.0

    cuerpo = features(_linea(texto="texto de cuerpo normal"), _contexto())
    assert cuerpo["rotulo"] == 0.0
    assert cuerpo["seccion"] == 0.0


def test_senales_de_cita():
    cita = features(
        _linea(texto="KELSEN, Hans (1995). Teoría pura del derecho. Editorial Astrea"),
        _contexto(),
    )
    assert cita["autor_anio"] == 1.0
    assert cita["editorial"] == 1.0
    assert cita["rango_paginas"] == 0.0

    paginas = features(_linea(texto="Buenos Aires: Astrea, pp. 45-67."), _contexto())
    assert paginas["rango_paginas"] == 1.0


def test_repetido_borde_y_en_bibliografia_vienen_del_contexto():
    repetido = features(
        _linea(texto="FACULTAD DE CIENCIAS SOCIALES"),
        _contexto(repetido=1.0, borde=1.0, en_bibliografia=1.0),
    )
    assert repetido["repetido"] == 1.0
    assert repetido["borde"] == 1.0
    assert repetido["en_bibliografia"] == 1.0


def test_contexto_marca_la_bibliografia_abierta_y_la_cierra():
    lineas = [
        {"texto": "PROGRAMA", "pagina": 1, "indice": 0, "tamano": 11, "y0": 100},
        {"texto": "BIBLIOGRAFÍA OBLIGATORIA", "pagina": 1, "indice": 1, "tamano": 11, "y0": 200},
        {"texto": "KELSEN, Hans (1995). Teoría pura del derecho.", "pagina": 1, "indice": 2,
         "tamano": 11, "y0": 220},
        {"texto": "OBJETIVOS", "pagina": 1, "indice": 3, "tamano": 11, "y0": 400},
        {"texto": "texto de la sección siguiente", "pagina": 1, "indice": 4, "tamano": 11,
         "y0": 420},
    ]
    contextos = contexto_de_lineas(lineas)
    assert [contexto["en_bibliografia"] for contexto in contextos] == [0.0, 1.0, 1.0, 0.0, 0.0]
