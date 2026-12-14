"""Jerarquía inferida: tipos libres, profundidad por orden y puntos al vuelo.

Los fixtures son documentos sintéticos mínimos. No usan cátedras ni formatos
reales: cada test aísla una regla del prototipo.
"""

from __future__ import annotations

from fenix_engine.jerarquia import inferir, normalizar, similitud


def _paginas(texto: str, pagina: int = 1) -> list[dict]:
    return [{"pagina": pagina, "texto": texto}]


def _recorrer(nodos: list[dict]):
    for nodo in nodos:
        yield nodo
        yield from _recorrer(nodo["hijos"])


def _todos(nodos: list[dict]) -> list[dict]:
    return list(_recorrer(nodos))


def _tipos(nodos: list[dict]) -> list[str]:
    return [nodo["tipo"] for nodo in _todos(nodos)]


def _contenedores(nodos: list[dict]) -> list[dict]:
    return [nodo for nodo in _todos(nodos) if nodo["tipo"] != "punto"]


def _profundidades(nodos: list[dict]) -> set[int]:
    def rec(nodo: dict, profundidad: int):
        yield profundidad
        for hijo in nodo["hijos"]:
            yield from rec(hijo, profundidad + (0 if nodo["tipo"] == "punto" else 1))

    salida: set[int] = set()
    for nodo in nodos:
        salida.update(rec(nodo, 0))
    return salida


def _padre_de(nodos: list[dict], titulo: str) -> dict | None:
    for nodo in _todos(nodos):
        for hijo in nodo["hijos"]:
            if titulo in hijo["titulo"]:
                return nodo
    return None


def _con_titulo(nodos: list[dict], fragmento: str) -> dict | None:
    for nodo in _todos(nodos):
        if fragmento in nodo["titulo"]:
            return nodo
    return None


# --------------------------------------------------------------------------- #
# Inversión de niveles
# --------------------------------------------------------------------------- #


def test_unidad_puede_contener_bloques():
    """Si UNIDAD abre antes y BLOQUE cae dentro, la unidad es la raíz."""
    resultado = inferir(
        _paginas(
            "UNIDAD I. PRIMERA PARTE\n"
            "BLOQUE 1. ALFA\n"
            "1. Punto alfa\n"
            "BLOQUE 2. BETA\n"
            "2. Punto beta\n"
            "UNIDAD II. SEGUNDA PARTE\n"
            "BLOQUE 3. GAMMA\n"
            "3. Punto gamma\n"
        )
    )
    raices = resultado["nodos"]
    assert [n["tipo"] for n in raices] == ["unidad", "unidad"]
    assert [h["tipo"] for h in raices[0]["hijos"]] == ["bloque", "bloque"]
    assert [h["tipo"] for h in raices[1]["hijos"]] == ["bloque"]
    assert _profundidades(raices) == {0, 1, 2}


def test_bloque_puede_contener_unidades():
    resultado = inferir(
        _paginas(
            "BLOQUE 1. ALFA\n"
            "UNIDAD 1. PRIMERA\n"
            "1. Punto uno\n"
            "UNIDAD 2. SEGUNDA\n"
            "2. Punto dos\n"
            "BLOQUE 2. BETA\n"
            "UNIDAD 3. TERCERA\n"
            "3. Punto tres\n"
        )
    )
    assert [n["tipo"] for n in resultado["nodos"]] == ["bloque", "bloque"]
    assert [h["tipo"] for h in resultado["nodos"][0]["hijos"]] == ["unidad", "unidad"]
    assert _profundidades(resultado["nodos"]) == {0, 1, 2}


def test_inversion_no_depende_del_nombre_del_rotulo():
    """EJE antes que CÁPSULA invierte la profundidad igual que UNIDAD/BLOQUE."""
    resultado = inferir(
        _paginas(
            "EJE 1. ALFA\n"
            "CÁPSULA 1. UNO\n"
            "1. Punto uno\n"
            "CÁPSULA 2. DOS\n"
            "2. Punto dos\n"
            "EJE 2. BETA\n"
            "CÁPSULA 3. TRES\n"
            "3. Punto tres\n"
        )
    )
    assert [n["tipo"] for n in resultado["nodos"]] == ["eje", "eje"]
    assert [h["tipo"] for h in resultado["nodos"][0]["hijos"]] == ["capsula", "capsula"]


# --------------------------------------------------------------------------- #
# Cantidad de niveles
# --------------------------------------------------------------------------- #


def test_un_solo_nivel_de_contenedores():
    resultado = inferir(
        _paginas(
            "UNIDAD I. ALFA\n"
            "1. Punto uno\n"
            "UNIDAD II. BETA\n"
            "2. Punto dos\n"
        )
    )
    contenedores = _contenedores(resultado["nodos"])
    assert len(contenedores) == 2
    assert all(
        all(hijo["tipo"] == "punto" for hijo in n["hijos"]) for n in contenedores
    )
    assert _profundidades(resultado["nodos"]) == {0, 1}


def test_tres_niveles_de_contenedores():
    resultado = inferir(
        _paginas(
            "BLOQUE 1. ALFA\n"
            "UNIDAD 1. PRIMERA\n"
            "TEMA 1. INTRO\n"
            "1. Punto uno\n"
            "TEMA 2. DESARROLLO\n"
            "2. Punto dos\n"
            "UNIDAD 2. SEGUNDA\n"
            "TEMA 3. CIERRE\n"
            "3. Punto tres\n"
            "BLOQUE 2. BETA\n"
            "UNIDAD 3. TERCERA\n"
            "TEMA 4. OTRO\n"
            "4. Punto cuatro\n"
        )
    )
    contenedores = _contenedores(resultado["nodos"])
    assert {n["tipo"] for n in contenedores} == {"bloque", "unidad", "tema"}
    assert _profundidades(resultado["nodos"]) == {0, 1, 2, 3}
    bloque = resultado["nodos"][0]
    assert bloque["tipo"] == "bloque"
    assert bloque["hijos"][0]["tipo"] == "unidad"
    assert bloque["hijos"][0]["hijos"][0]["tipo"] == "tema"


def test_no_inventa_un_cuarto_nivel():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "1. Punto uno\n"
            "UNIDAD 2. BETA\n"
            "2. Punto dos\n"
        )
    )
    assert max(_profundidades(resultado["nodos"])) == 1


# --------------------------------------------------------------------------- #
# Tipos libres y normalización
# --------------------------------------------------------------------------- #


def test_tipos_libres_no_estan_en_una_lista_cerrada():
    resultado = inferir(
        _paginas(
            "MÓDULO 1. ALFA\n"
            "CÁPSULA 1. UNO\n"
            "1. Punto\n"
            "CÁPSULA 2. DOS\n"
            "2. Punto\n"
            "MÓDULO 2. BETA\n"
            "CÁPSULA 3. TRES\n"
            "3. Punto\n"
        )
    )
    assert {n["tipo"] for n in _contenedores(resultado["nodos"])} == {"modulo", "capsula"}


def test_tipo_normaliza_tildes_y_mayusculas():
    resultado = inferir(
        _paginas(
            "GUÍA 1. ALFA\n"
            "1. Punto\n"
            "GUÍA 2. BETA\n"
            "2. Punto\n"
        )
    )
    assert {n["tipo"] for n in _contenedores(resultado["nodos"])} == {"guia"}


def test_dos_rotulos_distintos_pueden_ser_dos_tipos():
    resultado = inferir(
        _paginas(
            "CAPÍTULO I. ALFA\n"
            "1. Punto\n"
            "CAPÍTULO II. BETA\n"
            "2. Punto\n"
        )
    )
    assert {n["tipo"] for n in _contenedores(resultado["nodos"])} == {"capitulo"}


# --------------------------------------------------------------------------- #
# Sin rótulos: no se inventan contenedores ni niveles
# --------------------------------------------------------------------------- #


def test_sin_rotulos_no_hay_contenedores():
    resultado = inferir(
        _paginas(
            "Texto de presentación.\n"
            "Otra línea de prosa.\n"
            "1. Un punto suelto.\n"
            "2. Otro punto.\n"
        )
    )
    assert resultado["nodos"] == []
    assert resultado["sin_ubicar"] == [0, 1, 2, 3]


def test_solo_puntos_no_generan_arbol():
    resultado = inferir(
        _paginas(
            "1.1. Primer punto.\n"
            "1.2. Segundo punto.\n"
            "a) Tercero.\n"
        )
    )
    assert resultado["nodos"] == []
    assert "punto" not in _tipos(resultado["nodos"])
    assert resultado["sin_ubicar"] == [0, 1, 2]


def test_rotulo_una_sola_vez_no_es_contenedor():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "1. Punto\n"
        )
    )
    assert resultado["nodos"] == []


def test_ley_no_se_confunde_con_contenedor():
    resultado = inferir(
        _paginas(
            "BOLILLA I.\n"
            "Ley 17.711 y Ley 23.264.\n"
            "1.- Punto uno.\n"
            "BOLILLA II.\n"
            "Ley 26.529 del paciente.\n"
            "2.- Punto dos.\n"
        )
    )
    assert {n["tipo"] for n in _contenedores(resultado["nodos"])} == {"bolilla"}
    assert "ley" not in _tipos(resultado["nodos"])


# --------------------------------------------------------------------------- #
# Puntos: marcadores, continuación y viñetas
# --------------------------------------------------------------------------- #


def test_punto_cuelga_del_contenedor_mas_cercano():
    resultado = inferir(
        _paginas(
            "BLOQUE 1. ALFA\n"
            "UNIDAD 1. PRIMERA\n"
            "1. Punto uno\n"
            "UNIDAD 2. SEGUNDA\n"
            "2. Punto dos\n"
            "BLOQUE 2. BETA\n"
            "UNIDAD 3. TERCERA\n"
            "3. Punto tres\n"
        )
    )
    assert _padre_de(resultado["nodos"], "Punto uno")["titulo"].endswith("PRIMERA")
    assert _padre_de(resultado["nodos"], "Punto dos")["titulo"].endswith("SEGUNDA")
    assert _padre_de(resultado["nodos"], "Punto tres")["titulo"].endswith("TERCERA")


def test_punto_une_lineas_de_continuacion():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "1. Texto del punto que sigue\n"
            "en la línea siguiente.\n"
            "UNIDAD 2. BETA\n"
            "2. Otro punto.\n"
        )
    )
    punto = _con_titulo(resultado["nodos"], "Texto del punto")
    assert "en la linea siguiente" in normalizar(punto["titulo"])


def test_titulo_de_contenedor_une_continuacion_en_mayusculas():
    resultado = inferir(
        _paginas(
            "BLOQUE 1. PRIMERA PARTE\n"
            "DE LA MATERIA\n"
            "UNIDAD 1. ALFA\n"
            "1. Punto\n"
            "BLOQUE 2. SEGUNDA PARTE\n"
            "UNIDAD 2. BETA\n"
            "2. Punto\n"
        )
    )
    bloque = _con_titulo(resultado["nodos"], "PRIMERA PARTE")
    assert "DE LA MATERIA" in bloque["titulo"]


def test_vineta_es_punto_si_no_hay_numerados():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "- Viñeta uno.\n"
            "- Viñeta dos.\n"
            "UNIDAD 2. BETA\n"
            "- Viñeta tres.\n"
        )
    )
    puntos = [n for n in _todos(resultado["nodos"]) if n["tipo"] == "punto"]
    assert len(puntos) == 3
    assert [p for p in puntos if p["titulo"].startswith("-")]


def test_vinetas_se_descartan_si_hay_puntos_numerados():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "1. Punto numerado.\n"
            "- Cita bibliográfica uno.\n"
            "- Cita bibliográfica dos.\n"
            "UNIDAD 2. BETA\n"
            "2. Otro punto.\n"
        )
    )
    unidad = _con_titulo(resultado["nodos"], "ALFA")
    assert [h["titulo"] for h in unidad["hijos"]] == ["1. Punto numerado."]


def test_punto_de_una_palabra_en_mayusculas_sigue_siendo_punto():
    """``1. P`` es un punto, no una continuación del título de la unidad."""
    resultado = inferir(
        _paginas(
            "UNIDAD I. ALFA\n"
            "1. P\n"
            "UNIDAD II. BETA\n"
            "2. Q\n"
        )
    )
    unidad = _con_titulo(resultado["nodos"], "ALFA")
    assert [h["tipo"] for h in unidad["hijos"]] == ["punto"]
    assert unidad["hijos"][0]["titulo"] == "1. P"


def test_seccion_numerada_en_mayusculas_no_es_punto():
    resultado = inferir(
        _paginas(
            "UNIDAD 1. ALFA\n"
            "1. Punto de contenido.\n"
            "3. BIBLIOGRAFÍA ESPECÍFICA\n"
            "UNIDAD 2. BETA\n"
            "2. Otro punto.\n"
        )
    )
    titulos = [n["titulo"] for n in _todos(resultado["nodos"]) if n["tipo"] == "punto"]
    assert not any("BIBLIOGRAFÍA" in titulo for titulo in titulos)


# --------------------------------------------------------------------------- #
# Formato, páginas y cobertura de líneas
# --------------------------------------------------------------------------- #


def test_pagina_se_propaga_a_contenedores_y_puntos():
    resultado = inferir(
        [
            {"pagina": 1, "texto": "UNIDAD 1. ALFA\n"},
            {"pagina": 2, "texto": "1. Punto uno\nUNIDAD 2. BETA\n"},
            {"pagina": 3, "texto": "2. Punto dos\n"},
        ]
    )
    assert resultado["nodos"][0]["pagina"] == 1
    assert resultado["nodos"][1]["pagina"] == 2
    punto = _con_titulo(resultado["nodos"], "Punto dos")
    assert punto["pagina"] == 3


def test_acepta_paginas_con_lineas_detalladas():
    resultado = inferir(
        [
            {
                "pagina": 1,
                "lineas": [
                    {"texto": "UNIDAD 1. ALFA", "pagina": 1, "negrita": 1.0, "tamano": 14.0},
                    {"texto": "1. Punto uno", "pagina": 1, "sangria": 12.0},
                    {"texto": "UNIDAD 2. BETA", "pagina": 1, "negrita": 1.0, "tamano": 14.0},
                    {"texto": "2. Punto dos", "pagina": 1, "sangria": 12.0},
                ],
            }
        ]
    )
    assert [n["tipo"] for n in resultado["nodos"]] == ["unidad", "unidad"]
    assert len([n for n in _todos(resultado["nodos"]) if n["tipo"] == "punto"]) == 2


def test_lineas_detalladas_usan_negrita_para_secciones():
    """Si hay negrita, una sección puede ser título normal (no todo mayúsculas)."""
    resultado = inferir(
        [
            {
                "pagina": 1,
                "lineas": [
                    {"texto": "UNIDAD 1. ALFA", "pagina": 1, "negrita": 1.0, "tamano": 14.0},
                    {"texto": "Contenidos", "pagina": 1, "negrita": 1.0, "tamano": 12.0},
                    {"texto": "1. Punto uno", "pagina": 1, "negrita": 0.0, "tamano": 11.0},
                    {"texto": "UNIDAD 2. BETA", "pagina": 1, "negrita": 1.0, "tamano": 14.0},
                    {"texto": "Contenidos", "pagina": 1, "negrita": 1.0, "tamano": 12.0},
                    {"texto": "2. Punto dos", "pagina": 1, "negrita": 0.0, "tamano": 11.0},
                ],
            }
        ]
    )
    secciones = [n for n in _todos(resultado["nodos"]) if n["tipo"] == "contenidos"]
    assert len(secciones) == 2
    assert all(h["tipo"] == "punto" for s in secciones for h in s["hijos"])


def test_las_lineas_se_ubican_una_sola_vez():
    resultado = inferir(
        _paginas(
            "Texto previo.\n"
            "UNIDAD 1. ALFA\n"
            "1. Punto uno\n"
            "que sigue.\n"
            "UNIDAD 2. BETA\n"
            "2. Punto dos.\n"
            "Texto final.\n"
        )
    )
    indices = [i for n in _todos(resultado["nodos"]) for i in n["lineas"]]
    indices += resultado["sin_ubicar"]
    assert sorted(indices) == list(range(7))
    assert len(indices) == len(set(indices))


# --------------------------------------------------------------------------- #
# Utilidades de comparación (las usa el informe de medición)
# --------------------------------------------------------------------------- #


def test_similitud_normaliza_y_compara():
    assert similitud("UNIDAD 1. PROBLEMAS", "unidad 1 problemas") == 1.0
    assert similitud("bloque temático I", "BLOQUE TEMATICO I") == 1.0
    assert similitud("unidad 1", "bloque 2") < 0.86
