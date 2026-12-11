"""Títulos completos y alcance explícito de la bibliografía.

Dos defectos medidos en el corpus real:
  - el título del punto se cortaba en el primer punto ("Concepto de Datos."),
  - la bibliografía se anclaba a un punto por parecido léxico en vez de por lo
    que declara el documento (marcadores, sección de unidad, sección general).
"""

from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


# --- 1. Títulos completos ---------------------------------------------------


def test_titulo_no_se_corta_en_punto_interno():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "a.- Concepto de Datos. Constantes y variables.\n"
    )
    punto = r["unidades"][0]["puntos"][0]
    assert punto["titulo"] == "Concepto de Datos. Constantes y variables"
    # los conceptos sí siguen separados por segmentos
    assert punto["conceptos"] == ["Concepto de Datos", "Constantes y variables"]


def test_titulo_decimal_con_dos_puntos_y_dos_puntos_internos():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tipos de datos: estándar y definidos. Operaciones.\n"
    )
    punto = r["unidades"][0]["puntos"][0]
    assert punto["titulo"] == "Tipos de datos: estándar y definidos. Operaciones"


def test_titulo_ordinal_con_punto_interno():
    r = _p(
        "BOLILLA I.\n"
        "1.- El Derecho objetivo. Concepto. Ramas del Derecho objetivo.\n"
    )
    punto = r["unidades"][0]["puntos"][0]
    assert punto["titulo"] == "El Derecho objetivo. Concepto. Ramas del Derecho objetivo"


def test_titulo_de_unidad_no_se_corta_en_punto_interno():
    r = _p(
        "UNIDAD 1. PROPIEDADES. FÍSICAS DE LOS FLUIDOS\n"
        "1.1. Definición de fluido.\n"
    )
    assert r["unidades"][0]["titulo"] == "PROPIEDADES. FÍSICAS DE LOS FLUIDOS"


# --- 2. Alcance explícito de la bibliografía --------------------------------


def test_marcador_de_dos_puntos_asigna_la_cita_a_ambos():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "BIBLIOGRAFÍA\n"
        "1.1. y 1.2.\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert len(r["citas"]) == 1
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "punto"
    assert cita["puntos"] == ["1.1", "1.2"]
    assert cita["punto"] == "1.1"
    assert not any("1.1. y 1.2" in x["cruda"] for x in r["citas_rechazadas"])
    assert r["unidades"][0]["puntos"][0]["bibliografia"] == [cita["id"]]
    assert r["unidades"][0]["puntos"][1]["bibliografia"] == [cita["id"]]


def test_marcador_punto_asigna_solo_a_ese_punto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "BIBLIOGRAFÍA\n"
        "Punto 1.2\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "punto"
    assert cita["puntos"] == ["1.2"]
    assert r["unidades"][0]["puntos"][0]["bibliografia"] == []
    assert r["unidades"][0]["puntos"][1]["bibliografia"] == [cita["id"]]


def test_marcador_corresponde_a_es_equivalente():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "BIBLIOGRAFÍA\n"
        "Corresponde a 1.1\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert r["citas"][0]["puntos"] == ["1.1"]


def test_cita_sin_marcador_queda_en_alcance_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "UNIDAD 2. MÁS DATOS\n"
        "CONTENIDOS\n"
        "2.1. Tema dos.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "unidad"
    assert cita["puntos"] == []
    assert cita["punto"] is None
    unidad = r["unidades"][0]
    assert unidad["bibliografia_unidad"] == [cita["id"]]
    assert unidad["puntos"][0]["bibliografia"] == []
    assert unidad["puntos"][0]["sin_bibliografia"] is False


def test_bibliografia_general_queda_como_general():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "general"
    assert cita["puntos"] == []
    assert r["bibliografia_general_sin_vincular"] is True
    assert r["unidades"][0]["bibliografia_unidad"] == []


def test_rotulo_partido_bibliografia_general():
    """El PDF corta "BIBLIOGRAFÍA" y "GENERAL" en dos líneas: es general."""
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "GENERAL\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "general"
    assert cita["unidad"] == 0
    assert r["tiene_general"] is True
    assert r["bibliografia_general"] == [cita["id"]]
    assert r["unidades"][0]["bibliografia_unidad"] == []
    punto = r["unidades"][0]["puntos"][0]
    assert punto["fuente_bibliografia"] == "general"
    assert punto["sin_bibliografia"] is False


def test_rotulo_partido_referencias_bibliograficas_general():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "REFERENCIAS BIBLIOGRÁFICAS\n"
        "DE LA CÁTEDRA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert r["citas"][0]["alcance_mapeo"] == "general"
    assert r["tiene_general"] is True


def test_rotulo_seguido_de_bibliografia_obligatoria_sigue_siendo_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "Bibliografía Obligatoria\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "unidad"
    assert cita["unidad"] == 1
    assert r["tiene_general"] is False
    assert r["unidades"][0]["bibliografia_unidad"] == [cita["id"]]
    assert r["unidades"][0]["puntos"][0]["fuente_bibliografia"] == "unidad"


def test_sin_encabezado_de_unidad_despues_es_general():
    """Respaldo: si no queda ninguna unidad tras la bibliografía, es general."""
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert r["citas"][0]["alcance_mapeo"] == "general"
    assert r["tiene_general"] is True
    assert r["bibliografia_general"] == [r["citas"][0]["id"]]


def test_punto_sin_bibliografia_propia_ni_de_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "BIBLIOGRAFÍA\n"
        "1.1.\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "UNIDAD 2. MÁS DATOS\n"
        "CONTENIDOS\n"
        "2.1. Tema tres.\n"
    )
    u1, u2 = r["unidades"]
    assert u1["puntos"][0]["sin_bibliografia"] is False
    assert u1["puntos"][1]["sin_bibliografia"] is True
    assert u2["puntos"][0]["sin_bibliografia"] is True
    assert u2["bibliografia_unidad"] == []
