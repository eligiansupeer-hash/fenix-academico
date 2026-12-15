"""Revisor previo de la plantilla: agrupamiento determinista, sin IA.

Cada prueba construye una plantilla mínima y comprueba el código, la severidad
o la evidencia del hallazgo. El revisor nunca modifica la entrada.
"""

from __future__ import annotations

import copy

from fenix_engine.fiscal import (
    CODIGOS,
    clave_hallazgo,
    normalizar,
    paginas_de_extraido,
    revisar,
)


def _cita(
    texto: str,
    categoria: str = "obligatoria",
    pertenece_a: list[str] | None = None,
) -> dict:
    cita: dict = {"texto": texto, "categoria": categoria, "paginas": ""}
    if pertenece_a is not None:
        cita["pertenece_a"] = pertenece_a
    return cita


def _nodo(
    identificador: str,
    tipo: str,
    titulo: str,
    hijos: list[dict] | None = None,
    citas: list[dict] | None = None,
) -> dict:
    return {
        "id": identificador,
        "tipo": tipo,
        "titulo": titulo,
        "hijos": hijos or [],
        "citas": citas or [],
    }


def _verdad(
    nodos: list[dict],
    metadatos: dict | None = None,
    citas_generales: list[dict] | None = None,
) -> dict:
    return {
        "esquema": 2,
        "documento": "demo.pdf",
        "proyecto": "demo",
        "metadatos": metadatos or {},
        "observaciones": "",
        "formato": "unidad",
        "nodos": nodos,
        "citas_generales": citas_generales or [],
        "provenance": {
            "fecha": "2026-01-01T00:00:00+00:00",
            "autor": "SOVEREIGN",
            "nota": "",
        },
    }


def _codigos(hallazgos: list[dict], codigo: str) -> list[dict]:
    return [hallazgo for hallazgo in hallazgos if hallazgo["codigo"] == codigo]


def _con_citas(nodos: list[dict]) -> list[dict]:
    """Las hojas del ejemplo no quedan vacías: se les agrega una cita."""
    for nodo in nodos:
        if not nodo["hijos"] and not nodo["citas"]:
            nodo["citas"] = [_cita(f"Cita de {nodo['titulo']}")]
        _con_citas(nodo["hijos"])
    return nodos


# ---------------------------------------------------------------------------
# Ruido cero
# ---------------------------------------------------------------------------


def test_plantilla_vacia_no_produce_ruido():
    assert revisar(_verdad([])) == []
    assert revisar({}) == []
    assert revisar({"nodos": [None, 3]}) == []


def test_plantilla_sin_paginas_no_comprueba_presencia():
    verdad = _verdad([_nodo("n1", "unidad", "Título que no está en ningún texto")])
    assert _codigos(revisar(verdad), "no_aparece_en_documento") == []


# ---------------------------------------------------------------------------
# Duplicados exactos
# ---------------------------------------------------------------------------


def test_duplicado_exacto_mismo_padre_es_alta():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                hijos=[
                    _nodo("n2", "punto", "La acción social"),
                    _nodo("n3", "punto", "La acción social"),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_exacto")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "alta"
    assert hallazgos[0]["nivel"] == "nodo"
    assert hallazgos[0]["ids"] == ["n2", "n3"]


def test_duplicado_exacto_en_padres_distintos_no_se_reporta():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                hijos=[_nodo("n2", "punto", "La acción social")],
            ),
            _nodo(
                "n3",
                "unidad",
                "Unidad 2",
                hijos=[_nodo("n4", "punto", "La acción social")],
            ),
        ]
    )
    assert _codigos(revisar(verdad), "duplicado_exacto") == []


def test_dos_unidades_con_el_mismo_titulo_en_bloques_distintos_no_se_reportan():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "bloque temático",
                "Bloque I",
                hijos=[_nodo("n2", "unidad", "Unidad 1")],
            ),
            _nodo(
                "n3",
                "bloque temático",
                "Bloque II",
                hijos=[_nodo("n4", "unidad", "Unidad 1")],
            ),
        ]
    )
    assert _codigos(revisar(verdad), "duplicado_exacto") == []


def test_normaliza_acentos_mayusculas_y_marcadores():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                hijos=[
                    _nodo("n2", "punto", "1. INTRODUCCIÓN"),
                    _nodo("n3", "punto", "● introduccion"),
                    _nodo("n4", "punto", "  -  Introducción  "),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_exacto")
    assert len(hallazgos) == 1
    assert hallazgos[0]["ids"] == ["n2", "n3", "n4"]


def test_normalizar_no_confunde_anios_con_marcadores():
    assert normalizar("2015") == "2015"
    assert normalizar("1. 2015") == "2015"
    assert normalizar("2015. Introducción") == "introduccion"
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                hijos=[
                    _nodo("n2", "punto", "2015"),
                    _nodo("n3", "punto", "2026"),
                ],
            )
        ]
    )
    assert _codigos(revisar(verdad), "duplicado_exacto") == []


# ---------------------------------------------------------------------------
# Casi duplicados
# ---------------------------------------------------------------------------


def test_casi_duplicado_entre_titulos_es_media():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                hijos=[
                    _nodo(
                        "n2",
                        "punto",
                        "La teoría de la acción comunicativa en la sociedad moderna",
                    ),
                    _nodo(
                        "n3",
                        "punto",
                        "La teoría de la acción comunicativa en la sociedad moderno",
                    ),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_casi")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "media"
    assert hallazgos[0]["nivel"] == "nodo"
    assert hallazgos[0]["ids"] == ["n2", "n3"]


def test_casi_duplicado_entre_citas_es_media():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                citas=[
                    _cita(
                        "Dussel, E. (1998). Ética de la liberación en la Edad de la "
                        "Globalización y la Exclusión. Trotta."
                    ),
                    _cita(
                        "Dussel, E. (1998). Ética de la liberación en la Edad de la "
                        "Globalización y la Exclusión. Madrid: Trotta."
                    ),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_casi")
    assert len(hallazgos) == 1
    assert hallazgos[0]["nivel"] == "cita"
    assert hallazgos[0]["ids"] == ["n1"]


def test_duplicado_exacto_no_se_repite_como_casi():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                citas=[_cita("Maliandi, R. (2004). Ética. Biblos.")] * 2,
            )
        ]
    )
    hallazgos = revisar(verdad)
    assert len(_codigos(hallazgos, "duplicado_exacto")) == 1
    assert _codigos(hallazgos, "duplicado_casi") == []


# ---------------------------------------------------------------------------
# Presencia en el documento
# ---------------------------------------------------------------------------


def test_titulo_que_no_aparece_en_el_documento():
    verdad = _verdad([_nodo("n1", "unidad", "Contenido de alquimia avanzada")])
    paginas = [{"pagina": 1, "texto": "Programa de Filosofía Social. Año 2026."}]
    hallazgos = _codigos(
        revisar(verdad, paginas), "no_aparece_en_documento"
    )
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "alta"
    assert hallazgos[0]["nivel"] == "nodo"
    assert hallazgos[0]["pagina"] == 0
    assert len(hallazgos[0]["evidencia"]) <= 120


def test_cita_que_no_aparece_en_el_documento():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[_cita("Autor Inventado (1999). Libro que no existe. Editorial.")],
            )
        ]
    )
    paginas = [{"pagina": 1, "texto": "Unidad 1. Bibliografía obligatoria."}]
    hallazgos = _codigos(
        revisar(verdad, paginas), "no_aparece_en_documento"
    )
    citas = [hallazgo for hallazgo in hallazgos if hallazgo["nivel"] == "cita"]
    assert len(citas) == 1
    assert citas[0]["severidad"] == "alta"
    assert citas[0]["ids"] == ["n1"]


def test_presencia_tolera_un_error_de_tipeo():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "La teoría de la acción comunicativa en la sociedad moderna",
            )
        ]
    )
    paginas = [
        {
            "pagina": 1,
            "texto": "La teoría de la acción comunicativa en la sociedad moderno.",
        }
    ]
    assert _codigos(
        revisar(verdad, paginas), "no_aparece_en_documento"
    ) == []


def test_evidencia_nunca_supera_120_caracteres():
    titulo = "Un título larguísimo que no existe " * 8
    verdad = _verdad([_nodo("n1", "unidad", titulo)])
    paginas = [{"pagina": 1, "texto": "Programa " * 50}]
    hallazgos = _codigos(
        revisar(verdad, paginas), "no_aparece_en_documento"
    )
    assert hallazgos
    assert len(hallazgos[0]["evidencia"]) <= 120


# ---------------------------------------------------------------------------
# Pertenencia y categorías
# ---------------------------------------------------------------------------


def test_pertenencia_a_un_nodo_inexistente():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[_cita("Un texto cualquiera", pertenece_a=["n1", "n99"])],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "pertenencia_inexistente")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "alta"
    assert "n99" in hallazgos[0]["ids"]


def test_categoria_de_nodo_fuera_de_la_lista():
    verdad = _verdad([_nodo("n1", "inventada", "Un nodo raro")])
    hallazgos = _codigos(revisar(verdad), "categoria_invalida")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "baja"
    assert hallazgos[0]["nivel"] == "nodo"
    assert hallazgos[0]["ids"] == ["n1"]


def test_categoria_de_cita_vacia_o_fuera_de_la_lista():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                citas=[
                    _cita("Cita sin categoría", categoria=""),
                    _cita("Cita con categoría rara", categoria="rara"),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "categoria_invalida")
    assert len(hallazgos) == 2
    assert all(hallazgo["nivel"] == "cita" for hallazgo in hallazgos)
    assert all(hallazgo["severidad"] == "baja" for hallazgo in hallazgos)


def test_categorias_personalizadas_de_la_plantilla():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "Tema Especial",
                "Tema",
                citas=[_cita("Cita", categoria="rara")],
            )
        ]
    )
    verdad["tipos_nodo"] = ["tema especial"]
    verdad["categorias_cita"] = ["rara"]
    assert _codigos(revisar(verdad), "categoria_invalida") == []


# ---------------------------------------------------------------------------
# Títulos truncados
# ---------------------------------------------------------------------------


def test_titulo_truncado_por_conector_final():
    verdad = _verdad([_nodo("n1", "unidad", "La teoría de la acción y")])
    hallazgos = _codigos(revisar(verdad), "titulo_truncado")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "media"
    assert hallazgos[0]["ids"] == ["n1"]


def test_titulo_con_dos_puntos_finales_no_se_marca_truncado():
    verdad = _verdad(
        [
            _nodo("n1", "unidad", "Subjetividad en clave cognoscitiva:"),
            _nodo("n2", "unidad", "Subjetividad y prácticas sociales:"),
        ]
    )
    assert _codigos(revisar(verdad), "titulo_truncado") == []


def test_titulo_completo_no_se_marca_truncado():
    verdad = _verdad([_nodo("n1", "unidad", "La sociedad y la cultura")])
    assert _codigos(revisar(verdad), "titulo_truncado") == []


# ---------------------------------------------------------------------------
# Jerarquía
# ---------------------------------------------------------------------------


def test_jerarquia_punto_con_unidad_adentro():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "punto",
                "Un punto que contiene",
                hijos=[_nodo("n2", "unidad", "Una unidad adentro")],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "jerarquia_rara")
    assert any("invertida" in hallazgo["mensaje"] for hallazgo in hallazgos)
    assert any(hallazgo["ids"] == ["n1"] for hallazgo in hallazgos)


def test_jerarquia_nodo_vacio():
    # Un punto sin hijos es normal (su contenido es el título); un contenedor
    # vacío, no.
    verdad = _verdad([_nodo("n1", "unidad", "Una unidad sin nada")])
    hallazgos = _codigos(revisar(verdad), "jerarquia_rara")
    assert len(hallazgos) == 1
    assert "vacío" in hallazgos[0]["mensaje"]
    assert hallazgos[0]["ids"] == ["n1"]


def test_jerarquia_mismo_titulo_y_tipo_anidados():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Tema",
                hijos=[
                    _nodo(
                        "n2",
                        "unidad",
                        "Tema",
                        citas=[_cita("Una cita para no quedar vacío")],
                    )
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "jerarquia_rara")
    anidados = [
        hallazgo for hallazgo in hallazgos if "anidados" in hallazgo["mensaje"]
    ]
    assert len(anidados) == 1
    assert anidados[0]["ids"] == ["n1", "n2"]


def test_jerarquia_mismo_titulo_con_otro_tipo_no_se_marca():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Tema",
                hijos=[
                    _nodo(
                        "n2",
                        "punto",
                        "Tema",
                        citas=[_cita("Una cita para no quedar vacío")],
                    )
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "jerarquia_rara")
    assert not any("anidados" in hallazgo["mensaje"] for hallazgo in hallazgos)


# ---------------------------------------------------------------------------
# Metadatos
# ---------------------------------------------------------------------------


def test_metadato_anio_contradice_el_documento():
    verdad = _verdad([], metadatos={"anio": "2026", "vigencia": "2026"})
    paginas = [{"pagina": 1, "texto": "PROGRAMA DE EXAMEN · Año 2025"}]
    hallazgos = _codigos(
        revisar(verdad, paginas), "metadato_contradictorio"
    )
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "baja"
    assert hallazgos[0]["nivel"] == "metadato"
    assert "2025" in hallazgos[0]["mensaje"]
    assert hallazgos[0]["pagina"] == 0


def test_metadato_vigencia_anterior_al_anio():
    verdad = _verdad([], metadatos={"anio": "2026", "vigencia": "2024"})
    hallazgos = _codigos(revisar(verdad), "metadato_contradictorio")
    assert len(hallazgos) == 1
    assert "vigencia" in hallazgos[0]["mensaje"]
    assert hallazgos[0]["nivel"] == "metadato"


def test_metadato_coherente_no_genera_hallazgo():
    verdad = _verdad([], metadatos={"anio": "2026", "vigencia": "2026"})
    paginas = [{"pagina": 1, "texto": "Año 2026"}]
    assert _codigos(
        revisar(verdad, paginas), "metadato_contradictorio"
    ) == []


# ---------------------------------------------------------------------------
# Citas con dos categorías
# ---------------------------------------------------------------------------


def test_misma_cita_en_dos_categorias_mismo_padre_no_se_reporta():
    texto = (
        "Descartes, René, Discurso del Método, en Obras escogidas, "
        "Op. Cit. (pp. 41-50)"
    )
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[
                    _cita(texto, "obligatoria"),
                    _cita(texto, "general"),
                ],
            )
        ]
    )
    assert revisar(verdad) == []


def test_casi_mismo_padre_distinta_categoria_no_se_reporta():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[
                    _cita(
                        "Dussel, E. (1998). Ética de la liberación. Trotta.",
                        "obligatoria",
                    ),
                    _cita(
                        "Dussel, E. (1998). Ética de la liberación. Madrid: Trotta.",
                        "general",
                    ),
                ],
            )
        ]
    )
    assert revisar(verdad) == []


# ---------------------------------------------------------------------------
# Contrato de salida
# ---------------------------------------------------------------------------


def test_contexto_jerarquico_en_formato_corto():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "bloque temático",
                "Bloque I",
                hijos=[
                    _nodo("n2", "unidad", "Unidad 1"),
                    _nodo(
                        "n3",
                        "unidad",
                        "Unidad 2",
                        hijos=[_nodo("n4", "punto", "Punto 1")],
                    ),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "jerarquia_rara")
    # La unidad 1 está vacía: el contexto corto la nombra B1 · U1.
    assert any(hallazgo["contexto"] == "B1 · U1" for hallazgo in hallazgos)


def test_ids_autogenerados_si_la_plantilla_no_los_declara():
    verdad = _verdad(
        [
            {
                "tipo": "unidad",
                "titulo": "Unidad",
                "hijos": [
                    {"tipo": "punto", "titulo": "Repetido"},
                    {"tipo": "punto", "titulo": "Repetido"},
                ],
                "citas": [],
            }
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_exacto")
    assert len(hallazgos) == 1
    assert len(hallazgos[0]["ids"]) == 2
    assert all(identificador.startswith("n") for identificador in hallazgos[0]["ids"])


def test_revisar_es_determinista_y_no_muta_la_entrada():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad de prueba",
                hijos=[
                    _nodo("n2", "punto", "Repetido una vez"),
                    _nodo("n3", "punto", "Repetido una vez"),
                ],
            )
        ]
    )
    antes = copy.deepcopy(verdad)
    primera = revisar(verdad)
    segunda = revisar(verdad)
    assert primera == segunda
    assert verdad == antes


def test_hallazgo_tiene_todas_las_claves_del_contrato():
    verdad = _verdad([_nodo("n1", "unidad", "Unidad sin nada")])
    hallazgo = revisar(verdad)[0]
    assert set(hallazgo) == {
        "codigo",
        "severidad",
        "nivel",
        "contexto",
        "mensaje",
        "ids",
        "items",
        "pagina",
        "evidencia",
    }
    assert hallazgo["severidad"] in {"alta", "media", "baja"}
    assert hallazgo["nivel"] in {"nodo", "cita", "metadato"}


def test_clave_de_revision_es_estable_e_ignora_el_orden_de_ids():
    hallazgo = {
        "codigo": "duplicado_exacto",
        "nivel": "nodo",
        "contexto": "B1 · U1",
        "mensaje": "2 títulos idénticos",
        "ids": ["n2", "n1"],
    }
    invertido = {**hallazgo, "ids": ["n1", "n2"]}
    assert clave_hallazgo(hallazgo) == clave_hallazgo(invertido)
    assert clave_hallazgo(hallazgo) == clave_hallazgo(dict(hallazgo))


def test_clave_hallazgo_ignora_contexto_y_mensaje_si_hay_ids():
    hallazgo = {
        "codigo": "duplicado_exacto",
        "nivel": "cita",
        "contexto": "B1 · U1",
        "mensaje": "2 citas idénticas: «una»",
        "ids": ["n2", "n3"],
    }
    renombrado = {
        **hallazgo,
        "contexto": "B2 · U1",
        "mensaje": "2 citas idénticas: «otra»",
        "ids": ["n3", "n2"],
    }
    assert clave_hallazgo(hallazgo) == clave_hallazgo(renombrado)
    sin_ids_a = {"codigo": "x", "nivel": "metadato", "contexto": "a", "mensaje": "m"}
    sin_ids_b = {**sin_ids_a, "mensaje": "m2"}
    assert clave_hallazgo(sin_ids_a) != clave_hallazgo(sin_ids_b)


# ---------------------------------------------------------------------------
# Utilidad de páginas
# ---------------------------------------------------------------------------


def test_paginas_de_extraido_elige_por_calidad_no_por_nombre_programa():
    anexo = [{"pagina": 1, "texto": "PORTADA DEL EXPEDIENTE\nSIN PROGRAMA\n"}]
    programa = [
        {
            "pagina": 1,
            "texto": (
                "UNIDAD 1. INTRODUCCIÓN\n"
                "1.1. Conceptos básicos.\n"
                "1.2. Marco normativo.\n"
                "UNIDAD 2. DESARROLLO\n"
                "2.1. Metodología.\n"
                "2.2. Aplicaciones.\n"
            ),
        }
    ]
    extraido = {
        "fuentes": [
            {"id": "F01", "archivo": "programa-2026.pdf", "texto": anexo},
            {"id": "F02", "archivo": "anexo.pdf", "texto": programa},
        ]
    }
    paginas = paginas_de_extraido(extraido)
    assert paginas == [{"pagina": 1, "texto": programa[0]["texto"]}]
    # El rol explícito manda aunque el nombre no diga programa.
    paginas_rol = paginas_de_extraido(
        extraido, meta={"roles": {"programa-2026.pdf": "programa"}}
    )
    assert paginas_rol == [{"pagina": 1, "texto": anexo[0]["texto"]}]


def test_paginas_de_extraido_sin_fuentes_devuelve_lista_vacia():
    assert paginas_de_extraido({}) == []
    assert paginas_de_extraido({"fuentes": []}) == []


def test_casi_duplicado_no_mezcla_tipos_de_nodo():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "La teoría de la acción comunicativa en la sociedad moderna",
            ),
            _nodo(
                "n2",
                "punto",
                "La teoría de la acción comunicativa en la sociedad moderno",
            ),
        ]
    )
    assert _codigos(revisar(verdad), "duplicado_casi") == []


def test_contexto_incluye_el_nivel_del_punto():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "bloque temático",
                "Bloque I",
                hijos=[
                    _nodo("n2", "unidad", "Unidad 1"),
                    _nodo(
                        "n3",
                        "unidad",
                        "Unidad 2",
                        hijos=[_nodo("n4", "punto", "Un punto que termina en y")],
                    ),
                ],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "titulo_truncado")
    assert [hallazgo["contexto"] for hallazgo in hallazgos] == ["B1 · U2 · P1"]


# ---------------------------------------------------------------------------
# Ítems del detalle (contrato nuevo)
# ---------------------------------------------------------------------------

CLAVES_ITEM = {"id", "contexto", "tipo", "texto", "pagina"}


def _titulo_largo(relleno: str) -> str:
    return (relleno + " ") * 12


def test_items_duplicado_exacto_entre_dos_nodos():
    titulo = _titulo_largo(
        "La acción social y el reconocimiento en la teoría crítica"
    ).strip()
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                hijos=[
                    _nodo("n2", "punto", titulo, citas=[_cita("Cita de apoyo")]),
                    _nodo("n3", "punto", titulo, citas=[_cita("Cita de apoyo")]),
                ],
            )
        ]
    )
    hallazgo = _codigos(revisar(verdad), "duplicado_exacto")[0]
    assert len(hallazgo["items"]) == 2
    assert hallazgo["items"][0]["texto"] == titulo
    assert hallazgo["items"][1]["texto"] == titulo
    assert [item["id"] for item in hallazgo["items"]] == ["n2", "n3"]
    assert all(set(item) == CLAVES_ITEM for item in hallazgo["items"])
    assert "…" not in hallazgo["items"][0]["texto"]


def test_items_casi_duplicado_muestra_los_dos_titulos_completos():
    primero = _titulo_largo(
        "La teoría de la acción comunicativa en la sociedad moderna"
    ).strip()
    segundo = _titulo_largo(
        "La teoría de la acción comunicativa en la sociedad moderno"
    ).strip()
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                hijos=[
                    _nodo("n2", "punto", primero, citas=[_cita("Cita")]),
                    _nodo("n3", "punto", segundo, citas=[_cita("Cita")]),
                ],
            )
        ]
    )
    hallazgo = _codigos(revisar(verdad), "duplicado_casi")[0]
    assert [item["texto"] for item in hallazgo["items"]] == [primero, segundo]
    assert [item["id"] for item in hallazgo["items"]] == ["n2", "n3"]


def test_items_no_aparece_con_buscado_completo_y_fragmento():
    texto = _titulo_largo("Una cita inventada que no figura en el texto original")
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad 1", citas=[_cita(texto)])]
    )
    paginas = [{"pagina": 1, "texto": "Programa de otra materia. Año 2026."}]
    hallazgos = _codigos(revisar(verdad, paginas), "no_aparece_en_documento")
    hallazgo = next(
        hallazgo for hallazgo in hallazgos if hallazgo["nivel"] == "cita"
    )
    assert hallazgo["buscado"] == texto.strip()
    assert hallazgo["en_documento"]
    assert len(hallazgo["evidencia"]) <= 120
    assert len(hallazgo["buscado"]) > 120
    assert hallazgo["items"][0]["texto"] == texto.strip()
    assert "…" not in hallazgo["items"][0]["texto"]
    assert hallazgo["pagina"] == 0


def test_items_mantienen_el_orden_de_aparicion_y_son_estables():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[
                    _cita("● Cita repetida. Primera."),
                    _cita("● Cita repetida. Primera."),
                ],
            )
        ]
    )
    primera = _codigos(revisar(verdad), "duplicado_exacto")[0]["items"]
    segunda = _codigos(revisar(verdad), "duplicado_exacto")[0]["items"]
    assert primera == segunda
    assert len(primera) == 2


def _caso_por_codigo(codigo: str) -> tuple[dict, list[dict] | None]:
    if codigo == "duplicado_exacto":
        return (
            _verdad(
                [
                    _nodo(
                        "n1",
                        "unidad",
                        "Unidad",
                        hijos=[
                            _nodo("n2", "punto", "Repetido", citas=[_cita("Cita")]),
                            _nodo("n3", "punto", "Repetido", citas=[_cita("Cita")]),
                        ],
                    )
                ]
            ),
            None,
        )
    if codigo == "duplicado_casi":
        return (
            _verdad(
                [
                    _nodo(
                        "n1",
                        "unidad",
                        "Unidad",
                        hijos=[
                            _nodo(
                                "n2",
                                "punto",
                                "La acción comunicativa en la sociedad moderna",
                                citas=[_cita("Cita")],
                            ),
                            _nodo(
                                "n3",
                                "punto",
                                "La acción comunicativa en la sociedad moderno",
                                citas=[_cita("Cita")],
                            ),
                        ],
                    )
                ]
            ),
            None,
        )
    if codigo == "no_aparece_en_documento":
        return (
            _verdad([_nodo("n1", "unidad", "Texto que no está")]),
            [{"pagina": 1, "texto": "Otra cosa"}],
        )
    if codigo == "pertenencia_inexistente":
        return (
            _verdad(
                [
                    _nodo(
                        "n1",
                        "unidad",
                        "Unidad",
                        citas=[_cita("Cita", pertenece_a=["n99"])],
                    )
                ]
            ),
            None,
        )
    if codigo == "categoria_invalida":
        return (_verdad([_nodo("n1", "inventada", "Nodo raro")]), None)
    if codigo == "titulo_truncado":
        return (_verdad([_nodo("n1", "unidad", "Un título que termina en y")]), None)
    if codigo == "jerarquia_rara":
        return (
            _verdad(
                [
                    _nodo(
                        "n1",
                        "punto",
                        "Punto que contiene",
                        hijos=[_nodo("n2", "unidad", "Unidad adentro")],
                    )
                ]
            ),
            None,
        )
    if codigo == "metadato_contradictorio":
        return (
            _verdad([], metadatos={"anio": "2026", "vigencia": "2026"}),
            [{"pagina": 1, "texto": "Año 2025"}],
        )
    return (
        _verdad(
            [
                _nodo(
                    "n1",
                    "unidad",
                    "Unidad 1",
                    citas=[
                        _cita("La misma cita", "obligatoria"),
                        _cita("La misma cita", "complementaria"),
                    ],
                )
            ]
        ),
        None,
    )


def test_todos_los_codigos_traen_items_completos():
    assert set(CODIGOS) == {
        "duplicado_exacto",
        "duplicado_casi",
        "no_aparece_en_documento",
        "pertenencia_inexistente",
        "categoria_invalida",
        "titulo_truncado",
        "jerarquia_rara",
        "metadato_contradictorio",
    }
    for codigo in CODIGOS:
        verdad, paginas = _caso_por_codigo(codigo)
        hallazgos = _codigos(revisar(verdad, paginas), codigo)
        assert hallazgos, f"el caso no generó {codigo}"
        for hallazgo in hallazgos:
            assert hallazgo["items"], f"{codigo} sin items"
            for item in hallazgo["items"]:
                assert set(item) == CLAVES_ITEM
                assert isinstance(item["texto"], str)
                assert isinstance(item["pagina"], int)


# ---------------------------------------------------------------------------
# Padres distintos: no es copia-pega, no se reporta
# ---------------------------------------------------------------------------


def test_exacta_entre_unidades_no_emite_nada():
    texto = "● Dussel, E. (1998). Ética de la liberación. Trotta."
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "bloque temático",
                "Primera parte",
                hijos=[_nodo("n2", "unidad", "Unidad A", citas=[_cita(texto)])],
            ),
            _nodo(
                "n3",
                "bloque temático",
                "Segunda parte",
                hijos=[_nodo("n4", "unidad", "Unidad B", citas=[_cita(texto)])],
            ),
        ]
    )
    assert revisar(verdad) == []


def test_casi_entre_unidades_no_emite_nada():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[_cita("Dussel, E. (1998). Ética de la liberación. Trotta.")],
            ),
            _nodo(
                "n2",
                "unidad",
                "Unidad 2",
                citas=[
                    _cita(
                        "Dussel, E. (1998). Ética de la liberación. Madrid: Trotta."
                    )
                ],
            ),
        ]
    )
    assert revisar(verdad) == []


def test_categoria_distinta_cross_unidad_no_emite_nada():
    texto = "● Castel, R. (1997). Las metamorfosis. Paidós."
    verdad = _verdad(
        [
            _nodo("n1", "unidad", "Unidad 1", citas=[_cita(texto, "complementaria")]),
            _nodo("n2", "unidad", "Unidad 2", citas=[_cita(texto, "obligatoria")]),
        ]
    )
    assert revisar(verdad) == []


def test_exacta_en_el_mismo_padre_sigue_siendo_alta():
    texto = "● Fanon, F. (2009). Piel negra, máscaras blancas. Akal."
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[_cita(texto), _cita(texto)],
            )
        ]
    )
    hallazgos = _codigos(revisar(verdad), "duplicado_exacto")
    assert len(hallazgos) == 1
    assert hallazgos[0]["severidad"] == "alta"
    assert _codigos(revisar(verdad), "repetida_entre_unidades") == []


# ---------------------------------------------------------------------------
# Presencia: encabezados/pies repetidos y citas partidas
# ---------------------------------------------------------------------------


def test_cita_partida_entre_paginas_con_pie_repetido_aparece():
    pie1 = "Introducción a la filosofía (para alumnos) – 2023-2026"
    pie2 = "U.N.L.P. Facultad de Humanidades y Ciencias de la Educación"
    paginas = [
        {
            "pagina": 1,
            "texto": (
                f"{pie1}\n{pie2}\n5\n"
                "Calvente, Sofía Beatriz, “David Hume y la distinción entre "
                "filosofía especulativa"
            ),
        },
        {
            "pagina": 2,
            "texto": (
                f"{pie1}\n{pie2}\n6\n"
                "y experimental”, en Diánoia, vol. 63, no. 81, 2019, pp. 109–131."
            ),
        },
    ]
    cita = (
        "Calvente, Sofía Beatriz, “David Hume y la distinción entre filosofía "
        "especulativa y experimental”, en Diánoia, vol. 63, no. 81, 2019, "
        "pp. 109–131."
    )
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad", citas=[_cita(cita)])]
    )
    assert [
        hallazgo
        for hallazgo in _codigos(
            revisar(verdad, paginas), "no_aparece_en_documento"
        )
        if hallazgo["nivel"] == "cita"
    ] == []


def test_cita_inventada_sigue_detectandose_con_paginas_limpias():
    pie = "Encabezado repetido de la materia"
    paginas = [
        {"pagina": 1, "texto": f"{pie}\n1\nContenido real de la unidad."},
        {"pagina": 2, "texto": f"{pie}\n2\nOtra página del programa."},
    ]
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad",
                citas=[_cita("Cita completamente inventada que no existe.")],
            )
        ]
    )
    hallazgos = _codigos(
        revisar(verdad, paginas), "no_aparece_en_documento"
    )
    assert len(hallazgos) == 1
    assert hallazgos[0]["nivel"] == "cita"


def test_numero_de_pagina_en_el_cuerpo_no_se_confunde_con_pie():
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "Umbral del cuerpo\nSegunda línea\nTercera línea\n"
                "pp. 63-\n73.\nfin de la cita\n"
                "Página 1\nOtra línea del cuerpo\nMás texto\n"
                "Encabezado repetido\n1"
            ),
        },
        {
            "pagina": 2,
            "texto": (
                "otra página\ncon cuerpo\n"
                "Encabezado repetido\n2"
            ),
        },
    ]
    cita = "pp. 63- 73. fin de la cita"
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad", citas=[_cita(cita)])]
    )
    assert [
        hallazgo
        for hallazgo in _codigos(
            revisar(verdad, paginas), "no_aparece_en_documento"
        )
        if hallazgo["nivel"] == "cita"
    ] == []
