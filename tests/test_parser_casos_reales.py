"""Regresiones de los fallos verificados contra PDFs reales (2026-12-15)."""

from __future__ import annotations

from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_nucleo_de_portada_no_se_convierte_en_unidad():
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
                "FACULTAD DE CIENCIAS SOCIALES\n"
                "LICENCIATURA EN TRABAJO SOCIAL\n"
                "PROGRAMA DE ESTUDIO Y DE EXAMEN FINAL\n"
                "CURSO: Tercero\n"
                "PLAN DE ESTUDIOS: 2003\n"
                "NÚCLEO III: Fundamentos Teóricos-Metodológicos del Trabajo\n"
                "CRÉDITO HORARIO: 6 horas semanales\n"
            ),
        },
        {
            "pagina": 2,
            "texto": (
                "UNIDAD TEMÁTICA III: Conceptualizaciones acerca de la comunidad.\n"
                "✔ El concepto de comunidad en la teoría social.\n"
            ),
        },
    ]
    r = parsear(paginas, "F01")
    assert [(u["numero"], u["titulo"]) for u in r["unidades"]] == [
        (3, "Conceptualizaciones acerca de la comunidad")
    ]
    assert [(p["codigo"], p["titulo"]) for u in r["unidades"] for p in u["puntos"]] == [
        ("3.1", "El concepto de comunidad en la teoría social")
    ]


def test_titulo_unidad_continua_con_palabra_compuesta_y_vinetas_abren_puntos():
    r = _p(
        "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva\n"
        "Teórico- Metodológica, Ético-Política e Instrumental\n"
        "✔ Aspectos teóricos metodológicos de la intervención.\n"
        "✔ La intervención profesional desde el contexto capitalista.\n"
    )
    u = r["unidades"][0]
    assert u["titulo"] == (
        "El Trabajo Social Comunitario. Una perspectiva Teórico- Metodológica, "
        "Ético-Política e Instrumental"
    )
    assert [(p["codigo"], p["titulo"]) for p in u["puntos"]] == [
        ("4.1", "Aspectos teóricos metodológicos de la intervención"),
        ("4.2", "La intervención profesional desde el contexto capitalista"),
    ]


def test_facciuto_no_se_pierde_por_rotulo_ni_se_parte_en_revista():
    r = _p(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Un tema.\n"
        "Bibliografía Obligatoria\n"
        "⮚ FACCIUTO,\n"
        "A.\n"
        "(2005).\n"
        "El Desarrollismo y la Reconceptualización. Contraposición o avances.\n"
        "Revista Katálysis, Vol. 8, Nº 2, Florianópolis.\n"
        "⮚ GRASSI, E. (1989) La mujer y la profesión. Ed. Humanitas.\n"
    )
    citas = [c["cruda"] for c in r["citas"]]
    assert len(citas) == 2
    assert citas[0].startswith("FACCIUTO, A. (2005)")
    assert "Revista Katálysis, Vol. 8, Nº 2, Florianópolis." in citas[0]
    assert citas[1].startswith("GRASSI, E. (1989)")


def test_ceic_continua_pero_mata_restrepo_abren_entrada_con_vineta():
    r = _p(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Un tema.\n"
        "Bibliografía Obligatoria\n"
        "- DE MARINIS, P. (2005). 16 comentarios sobre la sociología.\n"
        "Papeles\n"
        "CEIC, disponible en www.ehu.es/CEIC/PAPELES/15/PDF\n"
        "- MATA,\n"
        "María\n"
        "Cristina\n"
        "(2006).\n"
        "Comunicación y ciudadanía.\n"
        "- RESTREPO,\n"
        "Esteban\n"
        "(2015).\n"
        "El proceso de investigación etnográfica.\n"
    )
    citas = [c["cruda"] for c in r["citas"]]
    assert len(citas) == 3
    assert "DE MARINIS" in citas[0] and "CEIC" in citas[0]
    assert citas[1].startswith("MATA, María Cristina (2006)")
    assert citas[2].startswith("RESTREPO, Esteban (2015)")


def test_espacio_editorial_continua_la_cita_anterior():
    r = _p(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Un tema.\n"
        "Bibliografía Obligatoria\n"
        "⮚ GIRALDEZ, S. (2013). Diálogos en el territorio. En Testa:\n"
        "Trabajo Social y Territorio.\n"
        "Espacio Editorial, Buenos Aires.\n"
        "⮚ JELIN, E. (1994). ¿Ciudadanía emergente o exclusión?\n"
    )
    citas = [c["cruda"] for c in r["citas"]]
    assert len(citas) == 2
    assert citas[0].endswith("Espacio Editorial, Buenos Aires.")
    assert citas[1].startswith("JELIN, E. (1994)")


def test_asignacion_de_tareas_cierra_puntos_administrativos():
    r = _p(
        "UNIDAD 5. PRODUCTO E INGRESO\n"
        "CONTENIDOS:\n"
        "a.- Concepto.\n"
        "b.- Producción.\n"
        "8. ASIGNACIÓN DE TAREAS\n"
        "Las funciones se asignan al equipo de cátedra.\n"
        "1. PROFESOR TITULAR\n"
        "a. Asume la planificación.\n"
        "2. JEFE DE TRABAJOS PRACTICOS:\n"
        "a) Asume trabajos prácticos.\n"
    )
    u = r["unidades"][0]
    assert [p["codigo"] for p in u["puntos"]] == ["5.a", "5.b"]
    assert all("PROFESOR TITULAR" not in p["titulo"] for p in u["puntos"])
    assert all("JEFE DE TRABAJOS" not in p["titulo"] for p in u["puntos"])


def test_programa_de_dos_paginas_con_nucleo_en_primera_hoja_se_parsea():
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "NÚCLEO I: Fundamentos de la intervención\n"
                "CONTENIDOS:\n"
                "1.1. Concepto de comunidad.\n"
                "La comunidad se define por vínculos.\n"
            ),
        },
        {"pagina": 2, "texto": "1.2. Intervención en territorio.\n"},
    ]
    r = parsear(paginas, "F01")
    assert [(u["numero"], u["titulo"]) for u in r["unidades"]] == [
        (1, "Fundamentos de la intervención")
    ]
    assert [p["codigo"] for u in r["unidades"] for p in u["puntos"]] == ["1.1", "1.2"]


def test_marca_unidad_sola_en_linea_y_titulo_en_la_siguiente():
    r = _p(
        "UNIDAD\n"
        "Introducción a la disciplina\n"
        "CONTENIDOS:\n"
        "1.1. Objeto de estudio.\n"
    )
    u = r["unidades"][0]
    assert (u["numero"], u["titulo"]) == (1, "Introducción a la disciplina")
    assert [(p["codigo"], p["titulo"]) for p in u["puntos"]] == [
        ("1.1", "Objeto de estudio")
    ]


def test_marca_contenedor_con_numero_en_linea_siguiente():
    r = _p("UNIDAD\nI: Primer tema\nCONTENIDOS:\n1.1. Contenido.\n")
    u = r["unidades"][0]
    assert (u["numero"], u["etiqueta"], u["titulo"]) == (
        1,
        "UNIDAD I",
        "Primer tema",
    )


def test_citas_duplicadas_en_el_documento_se_respetan():
    r = _p(
        "UNIDAD 1. TEMA\n"
        "CONTENIDOS:\n"
        "1.1. Un tema.\n"
        "Bibliografía Obligatoria\n"
        "AUTOR, A. (2020). Obra de prueba para duplicados.\n"
        "AUTOR, A. (2020). Obra de prueba para duplicados.\n"
    )
    assert len(r["citas"]) == 2
    assert [c["cruda"] for c in r["citas"]] == [
        "AUTOR, A. (2020). Obra de prueba para duplicados.",
        "AUTOR, A. (2020). Obra de prueba para duplicados.",
    ]
    ids = [c["id"] for c in r["citas"]]
    assert len(set(ids)) == 2
