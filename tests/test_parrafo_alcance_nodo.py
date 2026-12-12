"""Párrafo-título, contenedores con nombre propio y bibliografía al nodo abierto.

Cubre los tres defectos medidos sobre documentos reales:
  (A) el título es un párrafo, no una línea;
  (B) la bibliografía puede colgar de la unidad, de un punto o de un subpunto;
  (C) el alcance habla el idioma del documento (bolilla, eje, módulo, taller...).
"""

from pathlib import Path

import pytest
from fenix_engine.parse import parsear

FIXTURES = Path(__file__).parent / "fixtures"

CONECTORES = (
    " de", " del", " desde", " la", " las", " los", " el", " en", " con", " para",
    " por", " que", " su", " al", " un", " una", " y", " e", " o", " a", " como", " tras",
)


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _paginas(nombre: str) -> list[dict]:
    paginas: list[dict] = []
    actual = None
    for linea in (FIXTURES / f"{nombre}.txt").read_text(encoding="utf-8").split("\n"):
        if linea.startswith("[[PAG "):
            if actual is not None:
                paginas.append(actual)
            actual = {"pagina": int(linea[6:-2]), "texto": ""}
        elif actual is not None:
            actual["texto"] += linea + "\n"
    if actual is not None:
        paginas.append(actual)
    return paginas


# --- A. Título = párrafo -----------------------------------------------------


def test_titulo_de_dos_lineas_se_une_completo():
    r = _p(
        "UNIDAD 1. LA INTERVENCIÓN PROFESIONAL\n"
        "desde el paradigma\n"
        "interpretativista y la intervención situada\n"
        "\n"
        "Cuerpo en prosa de la unidad.\n"
    )
    unidad = r["unidades"][0]
    assert unidad["titulo"] == (
        "LA INTERVENCIÓN PROFESIONAL desde el paradigma interpretativista "
        "y la intervención situada"
    )
    assert "desde el paradigma" in unidad["titulo"]


def test_titulo_con_punto_interno_no_se_corta():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tipos de datos: estándar\n"
        "y definidos. Operaciones.\n"
        "1.2. Otro tema.\n"
    )
    punto = r["unidades"][0]["puntos"][0]
    assert punto["titulo"] == "Tipos de datos: estándar y definidos. Operaciones"
    # los conceptos siguen saliendo de los segmentos
    assert punto["conceptos"] == ["Tipos de datos: estándar y definidos", "Operaciones"]


def test_item_no_se_corta_en_el_salto_de_linea():
    r = _p(
        "BOLILLA I.\n"
        "1.- El Derecho objetivo. Concepto.\n"
        "Ramas del Derecho objetivo. El Derecho Civil.\n"
        "Instituciones del Derecho Civil.\n"
        "2.- La costumbre.\n"
    )
    p1, p2 = r["unidades"][0]["puntos"]
    assert p1["titulo"] == (
        "El Derecho objetivo. Concepto. Ramas del Derecho objetivo. "
        "El Derecho Civil. Instituciones del Derecho Civil"
    )
    assert p2["titulo"] == "La costumbre"


def test_titulo_patologico_va_a_contenido_y_marca_titulo_largo():
    # La válvula de escape (MAX_TITULO = 2000) solo actúa en documentos
    # patológicos; el contrato de overflow se mantiene.
    cola = " ".join(f"concepto{i}" for i in range(300))
    r = _p(f"UNIDAD 1. DATOS\nCONTENIDOS\n1.1. {cola}\n1.2. Otro.\n")
    punto = r["unidades"][0]["puntos"][0]
    assert punto["titulo_largo"] is True
    assert len(punto["titulo"]) <= 2000
    assert punto["contenido"]
    assert punto["titulo"] != punto["contenido"]


# --- B. Bibliografía al último nodo abierto ----------------------------------


def test_bibliografia_debajo_de_un_punto_queda_en_el_punto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "1.2. Tema dos.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "punto"
    assert cita["alcance_nodo"] == {"tipo": "punto", "codigo": "1.1"}
    punto = r["unidades"][0]["puntos"][0]
    assert punto["bibliografia"] == [cita["id"]]
    assert punto["fuente_bibliografia"] == "punto"
    assert r["unidades"][0]["puntos"][1]["bibliografia"] == []


def test_bibliografia_debajo_de_un_subpunto_queda_en_el_subpunto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "a) Subtema alfa.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "1.2. Tema dos.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "punto"
    assert cita["alcance_nodo"] == {"tipo": "subpunto", "codigo": "1.1.a"}
    punto = r["unidades"][0]["puntos"][0]
    assert punto["subpuntos"][0]["bibliografia"] == [cita["id"]]
    assert punto["bibliografia"] == []
    assert punto["fuente_bibliografia"] == "subpunto"


def test_bibliografia_debajo_de_una_unidad_sin_marcador_queda_en_la_unidad():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "Cuerpo en prosa de la unidad.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_mapeo"] == "unidad"
    assert cita["alcance_nodo"] == {"tipo": "unidad", "codigo": "1"}
    assert r["unidades"][0]["bibliografia_unidad"] == [cita["id"]]


@pytest.mark.parametrize(
    "etiqueta",
    [
        "Bibliografía:",
        "Referencias:",
        "Lecturas:",
        "Material de lectura:",
        "Fuentes de información:",
    ],
)
def test_etiquetas_de_bibliografia_reconocidas(etiqueta):
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        f"{etiqueta}\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert len(r["citas"]) == 1
    assert r["citas"][0]["alcance_nodo"] == {"tipo": "punto", "codigo": "1.1"}


def test_bibliografia_debajo_de_un_punto_no_se_come_el_punto_siguiente():
    r = _p(
        "BOLILLA I.\n"
        "1.- Tema uno.\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "2.- Tema dos.\n"
    )
    p1, p2 = r["unidades"][0]["puntos"]
    assert p1["bibliografia"] == [r["citas"][0]["id"]]
    assert p2["titulo"] == "Tema dos"
    assert p2["bibliografia"] == []


def test_marcador_explicito_sigue_mandando_sobre_el_nodo_abierto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS\n"
        "1.1. Tema uno.\n"
        "1.2. Tema dos.\n"
        "Bibliografía:\n"
        "Punto 1.1\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    cita = r["citas"][0]
    assert cita["alcance_nodo"] == {"tipo": "punto", "codigo": "1.1"}
    assert r["unidades"][0]["puntos"][0]["bibliografia"] == [cita["id"]]
    assert r["unidades"][0]["puntos"][1]["bibliografia"] == []


# --- C. Contenedores con el nombre del documento -----------------------------


def test_tabla_de_contenedores_como_datos():
    from fenix_engine.parse import CONTENEDORES, tipo_contenedor

    nombres = {spec.nombre for spec in CONTENEDORES}
    alias = {a for spec in CONTENEDORES for a in spec.alias}
    assert {
        "UNIDAD", "UNIDAD TEMÁTICA", "BOLILLA", "EJE", "EJE TEMÁTICO",
        "NÚCLEO PROBLÉMICO", "MÓDULO", "BLOQUE", "TEMA", "PARTE", "SECCIÓN",
        "CAPÍTULO", "GUÍA DE APRENDIZAJE", "TALLER",
    } <= nombres | alias
    assert tipo_contenedor("EJE TEMÁTICO") == "eje"
    assert tipo_contenedor("NÚCLEO PROBLÉMICO") == "nucleo"
    assert tipo_contenedor("TALLER") == "taller"
    debiles = {spec.tipo for spec in CONTENEDORES if spec.debil}
    assert debiles == {"parte", "seccion", "capitulo"}
    assert any(spec.anida for spec in CONTENEDORES)


def test_contenedor_debil_sin_titulo_no_es_unidad():
    r = _p("PARTE 1\n1.1. Un tema cualquiera.\n2.1. Otro tema.\n")
    assert all(u["tipo_contenedor"] != "parte" for u in r["unidades"])


def test_capitulo_con_titulo_propio_es_unidad():
    r = _p("CAPÍTULO 2. LA COSA\n1.1. Un tema.\n")
    assert r["unidades"][0]["tipo_contenedor"] == "capitulo"
    assert r["unidades"][0]["titulo"] == "LA COSA"


@pytest.mark.parametrize(
    ("encabezado", "tipo", "codigo"),
    [
        ("BOLILLA 1. Tema bolilla", "bolilla", "1"),
        ("EJE TEMÁTICO 2. Tema eje", "eje", "2"),
        ("MÓDULO 3. Tema módulo", "modulo", "3"),
        ("TEMA 4. Tema tema", "tema", "4"),
        ("TALLER 5. Tema taller", "taller", "5"),
    ],
)
def test_contenedores_del_documento_se_reconocen(encabezado, tipo, codigo):
    r = _p(
        f"{encabezado}\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
    )
    assert r["unidades"][0]["tipo_contenedor"] == tipo
    assert r["citas"][0]["alcance_nodo"] == {"tipo": tipo, "codigo": codigo}


def test_tendencia_de_contenedores_no_fuerza_todo_a_unidad():
    r = _p(
        "BOLILLA I. Uno\n"
        "Bibliografía:\n"
        "- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.\n"
        "EJE TEMÁTICO II. Dos\n"
        "Bibliografía:\n"
        "- Netto, José Paulo (1992). Capitalismo y trabajo social. Cortez.\n"
        "MÓDULO 3. Tres\n"
        "Bibliografía:\n"
        "- Aquín de Brignone, Nora (2005). Trabajo Social. Espacio.\n"
        "TEMA 4. Cuatro\n"
        "Bibliografía:\n"
        "- Grassi, Estela (2003). La cuestión social. Espacio.\n"
        "TALLER 5. Cinco\n"
        "Bibliografía:\n"
        "- Rozas Pagaza, Margarita (2001). Una perspectiva teórica. Espacio.\n"
    )
    assert [u["tipo_contenedor"] for u in r["unidades"]] == [
        "bolilla", "eje", "modulo", "tema", "taller",
    ]
    assert [c["alcance_nodo"]["tipo"] for c in r["citas"]] == [
        "bolilla", "eje", "modulo", "tema", "taller",
    ]


# --- Fixtures reales ---------------------------------------------------------


@pytest.mark.parametrize("nombre", ["derecho", "contabilidad", "programacion"])
def test_fixtures_sin_titulos_truncados(nombre):
    r = parsear(_paginas(nombre), "F01")
    titulos = [u["titulo"] for u in r["unidades"]]
    titulos += [p["titulo"] for u in r["unidades"] for p in u["puntos"]]
    colgados = [t for t in titulos if t.lower().endswith(CONECTORES)]
    assert colgados == []


def test_fixtures_mantienen_reparto_de_citas():
    derecho = parsear(_paginas("derecho"), "F01")
    # 60 entradas reales: el corte por salto de línea producía 56 fragmentos.
    assert len(derecho["citas"]) == 60
    assert all(c["alcance_mapeo"] == "general" for c in derecho["citas"])
    assert all(u["tipo_contenedor"] == "bolilla" for u in derecho["unidades"])

    contabilidad = parsear(_paginas("contabilidad"), "F01")
    # 13: la 14 histórica era una viñeta de "Objetivos de aprendizaje" que se
    # colaba como cita después de la bibliografía (mejor, no peor).
    assert len(contabilidad["citas"]) == 13
    assert all(c["alcance_mapeo"] == "unidad" for c in contabilidad["citas"])
    assert all(u["tipo_contenedor"] == "unidad" for u in contabilidad["unidades"])
    assert all(u["bibliografia_unidad"] for u in contabilidad["unidades"])

    programacion = parsear(_paginas("programacion"), "F01")
    # 16: la 17 histórica era el fragmento "Comen, Leiserson…" que ahora queda
    # dentro de su entrada (y la 18 era el pie de página institucional del PDF).
    assert len(programacion["citas"]) == 16
    assert all(c["alcance_mapeo"] == "general" for c in programacion["citas"])
    assert all(u["tipo_contenedor"] == "seccion" for u in programacion["unidades"])
