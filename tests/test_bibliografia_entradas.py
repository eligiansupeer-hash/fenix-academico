"""Delimitación de entradas de bibliografía sin separador entre ellas.

Defecto medido en Derecho Civil I (UNLP): cada entrada ocupa 2 líneas y no hay
separador; el parser cortaba por salto de línea (o cada 4 líneas) y producía
colas como "Rubinzal Culzoni, Santa Fe, 2005, pág. 201" y cabezas contaminadas
con la entrada siguiente. La entrada empieza con APELLIDO EN MAYÚSCULAS y
termina cuando empieza la siguiente.
"""

from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _crudas(r: dict) -> list[str]:
    return [c["cruda"] for c in r["citas"]]


def test_entradas_consecutivas_sin_separador_no_se_parten():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "BORDA, Guillermo A. actualizado por Guillermo J. Borda, Tratado de Derecho Civil, parte\n"
        "General, 14ª Edición, Ed. La Ley 2013\n"
        "CIFUENTES  Santos, Elementos de Derecho Civil, Parte general, Editorial Astrea, Bs. As, "
        "2005.\n"
        "SALVAT, Raymundo, “Tratado de Derecho Civil Argentino. Parte General”, actualizado por "
        "López\n"
        "Olaciregui, TEA, edición 1964.\n"
    )
    crudas = _crudas(r)
    # 3 entradas, no 6 fragmentos (uno por línea).
    assert len(crudas) == 3
    assert crudas[0].startswith("BORDA, Guillermo A.")
    assert crudas[0].endswith("Ed. La Ley 2013")
    assert crudas[1].startswith("CIFUENTES Santos")
    assert crudas[1].endswith("Bs. As, 2005.")
    assert crudas[2].startswith("SALVAT, Raymundo")
    assert "Olaciregui, TEA, edición 1964." in crudas[2]
    assert not any(c.startswith("Olaciregui") for c in crudas)


def test_entrada_con_url_se_conserva_completa():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "VILLAVERDE María Silvia, pagina web.-\n"
        " http://www.villaverde.com.ar/es/novedades/procesos-de-capacidad-en-sustituci-n-de-la-insania-cur\n"
        "atela/\n"
        "ZANNONI Eduardo A, “Ineficacia y Nulidad de los Actos Jurídicos”, Astrea, Buenos Aires, "
        "2000\n"
    )
    crudas = _crudas(r)
    assert len(crudas) == 2
    assert crudas[0].startswith("VILLAVERDE María Silvia")
    assert crudas[0].endswith("insania-curatela/")
    assert "http://www.villaverde.com.ar/es/novedades/" in crudas[0]
    assert crudas[1].startswith("ZANNONI")
    assert "http://" in crudas[0]


def test_entrada_mayusculas_continua_en_minusculas_se_une():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "BORDA, Guillermo A. actualizado por Guillermo J. Borda, Tratado de Derecho Civil, parte\n"
        "General, 14ª Edición, Ed. La Ley 2013\n"
    )
    assert len(r["citas"]) == 1
    cruda = r["citas"][0]["cruda"]
    assert cruda == (
        "BORDA, Guillermo A. actualizado por Guillermo J. Borda, Tratado de Derecho Civil, "
        "parte General, 14ª Edición, Ed. La Ley 2013"
    )


def test_ninguna_cita_empieza_con_editorial_pag_o_minuscula():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "BORDA, Guillermo J. “La doctrina del disregard” en: Revista de Derecho Privado\n"
        "y Comunitario Nº 2004-3, Ed.\n"
        "Rubinzal Culzoni, Santa Fe, 2005, pág. 201\n"
        "CIFUENTES, Santos : “Ausencia con presunción de fallecimiento”, LA LEY 2010-A, 1228\n"
        "Editorial Astrea, 2008\n"
        "es necesario un nuevo código?”. LL 2004- C- 1337.\n"
    )
    crudas = _crudas(r)
    assert crudas
    prohibidos = ("Editorial", "Rubinzal", "AR/DOC", "pág.", "pag.")
    assert not any(c.startswith(prohibidos) for c in crudas)
    assert not any(c[:1].islower() for c in crudas)
    # La cola del BORDA quedó dentro de su propia entrada, no como cita aparte.
    borde = next(c for c in crudas if c.startswith("BORDA"))
    assert borde.endswith("pág. 201")


def test_codigo_civil_dos_entradas_no_se_fusionan():
    """Caso exacto observado: la cola de un CÓDIGO y la cabeza del siguiente."""
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema.\n"
        "BIBLIOGRAFÍA GENERAL\n"
        "CÓDIGO CIVIL y COMERCIAL de la NACIÓN. Comentado, Director: Ricardo Luis Lorenzetti.\n"
        "Editorial Rubinzal Culzoni- 2014\n"
        "CÓDIGO  CIVIL y COMERCIAL Comentado de la Nación - Directores Julio César Rivera y\n"
        "Graciela Medina.- Editorial La Ley- 2014\n"
    )
    crudas = _crudas(r)
    assert len(crudas) == 2
    assert crudas[0] == (
        "CÓDIGO CIVIL y COMERCIAL de la NACIÓN. Comentado, Director: Ricardo Luis Lorenzetti. "
        "Editorial Rubinzal Culzoni- 2014"
    )
    assert crudas[1] == (
        "CÓDIGO CIVIL y COMERCIAL Comentado de la Nación - Directores Julio César Rivera y "
        "Graciela Medina.- Editorial La Ley- 2014"
    )
    assert not any(c.startswith("Editorial Rubinzal") for c in crudas)
    assert not any("Lorenzetti. Editorial Rubinzal Culzoni- 2014 CÓDIGO" in c for c in crudas)
