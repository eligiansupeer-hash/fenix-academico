import hashlib
from pathlib import Path

from fenix_engine.parse import PARSER_HASH, PARSER_VERSION, a_entero, parsear

PROGRAMA = [
    {
        "pagina": 1,
        "texto": (
            "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
            "FACULTAD DE CIENCIAS SOCIALES\n"
            "DEPARTAMENTO DE TRABAJO SOCIAL\n"
            "PROGRAMA ANALÍTICO\n"
            "Teoría de la Intervención I\n"
            "Año 2026"
        ),
    },
    {
        "pagina": 2,
        "texto": (
            "UNIDAD I\n"
            "LA INTERVENCIÓN SOCIAL\n"
            "CONTENIDOS\n"
            "a.- Concepto de intervención social. Su construcción histórica.\n"
            "b.- Modelos de intervención. El modelo asistencial.\n"
            "1.1 La cuestión social en América Latina\n"
            "BIBLIOGRAFÍA\n"
            "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
            "- Aquín de Brignone, Nora (2005). Trabajo Social. Espacio Editorial."
        ),
    },
    {
        "pagina": 3,
        "texto": (
            "UNIDAD II\n"
            "METODOLOGÍA\n"
            "CONTENIDOS\n"
            "a.- El diagnóstico social.\n"
            "b.- La planificación estratégica.\n"
            "\n"
            "BIBLIOGRAFÍA GENERAL\n"
            "- Rozas Pagaza, Margarita (2001). Una perspectiva teórico metodológica.\n"
            "- Netto, José Paulo (1992). Capitalismo y trabajo social."
        ),
    },
]


def _parseado():
    return parsear(PROGRAMA, "F01")


def test_resultado_lleva_version_del_parser():
    r = _parseado()
    assert r["parser_version"] == PARSER_VERSION
    assert PARSER_VERSION == "2026-12-14.13"


def test_parser_hash_es_sha256_del_archivo_actual():
    import fenix_engine.parse as parse_mod

    esperado = hashlib.sha256(
        Path(parse_mod.__file__).resolve().read_bytes()
    ).hexdigest()
    assert PARSER_HASH == esperado
    assert _parseado()["parser_hash"] == PARSER_HASH
    assert len(PARSER_HASH) == 64


def test_titulo_interno_se_extrae_tal_cual():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "PROGRAMA DE ESTUDIO Y EXAMEN DE DERECHO CIVIL I PARTE "
                    "GENERAL-\n"
                    "Cátedra 2\n"
                    "PROFESORES INTEGRANTES de la CÁTEDRA\n"
                    "Profesor Titular: Gerardo Raúl Musotto"
                ),
            }
        ],
        "F01",
    )
    assert (
        r["metadatos"]["titulo_interno"]
        == "PROGRAMA DE ESTUDIO Y EXAMEN DE DERECHO CIVIL I PARTE GENERAL - Cátedra 2"
    )


def test_dos_unidades():
    r = _parseado()
    assert [u["numero"] for u in r["unidades"]] == [1, 2]
    assert r["unidades"][0]["titulo"] == "LA INTERVENCIÓN SOCIAL"
    assert r["estilo_jerarquia"] == "UNIDAD"


def test_puntos_letrados_y_decimales():
    r = _parseado()
    codigos = [p["codigo"] for p in r["unidades"][0]["puntos"]]
    assert codigos == ["1.a", "1.b", "1.1"]
    codigos2 = [p["codigo"] for p in r["unidades"][1]["puntos"]]
    assert codigos2 == ["2.a", "2.b"]


def test_paginas_ancladas():
    r = _parseado()
    assert r["unidades"][0]["pagina"] == 2
    assert r["unidades"][1]["pagina"] == 3
    assert r["unidades"][0]["puntos"][2]["pagina"] == 2


def test_citas_con_alcance_y_pagina():
    r = _parseado()
    assert len(r["citas"]) == 4
    alcances = sorted(c["alcance"] for c in r["citas"])
    # Dos bloques: la bibliografía de la unidad 1 y la general final (cátedra).
    assert alcances == ["catedra", "catedra", "unidad", "unidad"]
    assert all(c["pagina"] in (2, 3) for c in r["citas"])
    assert all(c["fuente_id"] == "F01" for c in r["citas"])


def test_citas_de_unidad_no_se_inventan_un_punto():
    """La bibliografía de unidad no pertenece a ningún punto por parecido."""
    r = _parseado()
    de_unidad = [c for c in r["citas"] if c["alcance_mapeo"] == "unidad"]
    assert de_unidad
    assert all(c["alcance"] == "unidad" for c in de_unidad)
    assert all(c["punto"] is None and c["puntos"] == [] for c in de_unidad)
    assert all(c["unidad"] == 1 for c in de_unidad)
    assert r["unidades"][0]["bibliografia_unidad"]
    assert all(p["bibliografia"] == [] for p in r["unidades"][0]["puntos"])


def test_apellido_con_particula():
    r = _parseado()
    autores = " ".join(a for c in r["citas"] for a in c["autores"])
    assert "Aquín de Brignone" in autores


def test_a_entero():
    assert a_entero("I", 99) == 1
    assert a_entero("IV", 99) == 4
    assert a_entero("3", 99) == 3
    assert a_entero("Primera", 99) == 1
    assert a_entero("B", 99) == 2
    assert a_entero("???", 99) == 99


def test_folio_igual_a_la_pagina_no_es_titulo_de_punto():
    """El número de página suelto no puede abrir un punto (defecto del 08)."""
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
                "FACULTAD DE CIENCIAS SOCIALES\n"
                "PROGRAMA ANALÍTICO\n"
                "Año 2026\n"
                "UNIDAD I\n"
                "TEORÍA DE LOS PRECIOS\n"
                "CONTENIDOS:\n"
            ),
        },
        {
            "pagina": 2,
            "texto": (
                "2\n"
                "a.- Demanda, oferta y precio. Teoría de la producción.\n"
                "b.- Mercado, concepto. Clasificación de los mercados.\n"
            ),
        },
    ]
    r = parsear(paginas, "F01")
    puntos = [p for u in r["unidades"] for p in u["puntos"]]
    assert puntos
    assert all(p["titulo"].strip() != "2" for p in puntos)
    assert any("Demanda, oferta y precio" in p["titulo"] for p in puntos)


def test_numero_suelto_que_no_es_el_folio_se_conserva():
    """Un número solo que no coincide con la página es contenido, no folio."""
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
                "UNIDAD I\n"
                "TEORÍA\n"
                "CONTENIDOS:\n"
                "a.- El objeto de la relación jurídica.\n"
                "BIBLIOGRAFÍA\n"
                "- BENAVENTE, María Isabel (2014). “Los hechos y actos jurídicos”.\n"
                "Publicado en Sup. Especial 2014 (Noviembre),\n"
                "25\n"
            ),
        }
    ]
    r = parsear(paginas, "F01")
    assert any("25" in c["cruda"] for c in r["citas"])


def test_cita_no_termina_con_el_folio_de_la_pagina():
    """Una cita no termina con una línea que es solo el folio."""
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
                "UNIDAD I\n"
                "TEORÍA\n"
                "CONTENIDOS:\n"
                "a.- El sistema de precios.\n"
                "BIBLIOGRAFÍA\n"
                "- HAVERMAN, R. y KNOPF, K. (1970). “El sistema de precios”. "
                "Amorrortu.\n"
            ),
        },
        {
            "pagina": 2,
            "texto": (
                "2\n"
                "BIBLIOGRAFÍA COMPLEMENTARIA\n"
                "- SAMUELSON, P. (1994). “Economía”. Mc Graw Hill.\n"
            ),
        },
    ]
    r = parsear(paginas, "F01")
    assert r["citas"]
    primera = r["citas"][0]
    assert primera["cruda"].rstrip().endswith("Amorrortu.")
    assert not primera["cruda"].rstrip().endswith(" 2")
