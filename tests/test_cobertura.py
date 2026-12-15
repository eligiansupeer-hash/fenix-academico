"""Cobertura de la extracción: ninguna línea con contenido se pierde.

``verificar_cobertura`` devuelve las líneas de ≥20 caracteres que no están en
ningún título, cuerpo, cita o descarte explícito. El parser debe devolver [].
"""

import json
from pathlib import Path

import pytest
from fenix_engine.parse import parsear, verificar_cobertura

PROYECTOS = Path.home() / ".fenix-academico" / "proyectos"


def _parsear(texto: str) -> tuple[dict, list[dict]]:
    paginas = [{"pagina": 1, "texto": texto}]
    return parsear(paginas, "F01"), paginas


def test_una_linea_suelta_no_desaparece():
    resultado, paginas = _parsear(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS:\n"
        "1.1. Tema uno.\n"
        "UN TEXTO SUELTO QUE NO ES PUNTO Y TIENE MAS DE VEINTE CARACTERES.\n"
        "BIBLIOGRAFÍA\n"
        "AUTOR, A. (2019). Obra de prueba. Buenos Aires: Editorial.\n"
    )
    assert verificar_cobertura(paginas, resultado) == []
    campos = " ".join(
        [*[u["titulo"] for u in resultado["unidades"]],
         *[u["cuerpo"] for u in resultado["unidades"]],
         *[p["titulo"] for u in resultado["unidades"] for p in u["puntos"]],
         *[p["contenido"] for u in resultado["unidades"] for p in u["puntos"]]]
    )
    assert "UN TEXTO SUELTO QUE NO ES PUNTO" in campos


def test_titulo_de_unidad_duplicada_no_se_pierde():
    """El encabezado repetido (TALLER III) no debe borrar el texto que arrastra."""
    resultado, paginas = _parsear(
        "UNIDAD 3. NUCLEO\n"
        "CONTENIDOS:\n"
        "3.1. Tema tres.\n"
        "TALLER III\n"
        "DINÁMICAS DE LAS CLASES PRESENCIALES Y MEDIADAS POR TECNOLOGÍA\n"
    )
    assert verificar_cobertura(paginas, resultado) == []
    titulos = " ".join(
        f"{unidad.get('etiqueta', '')} {unidad.get('titulo', '')}"
        for unidad in resultado["unidades"]
    )
    assert "DINÁMICAS DE LAS CLASES PRESENCIALES Y MEDIADAS POR TECNOLOGÍA" in titulos


def test_verificacion_detecta_una_linea_perdida():
    paginas = [{"pagina": 1, "texto": "UNA LINEA QUE NO ESTA EN EL RESULTADO"}]
    resultado = {
        "unidades": [],
        "citas": [],
        "citas_rechazadas": [],
        "descartado": [],
    }
    assert verificar_cobertura(paginas, resultado) == [
        {"pagina": 1, "texto": "UNA LINEA QUE NO ESTA EN EL RESULTADO"}
    ]


def test_prosa_sin_punto_va_al_cuerpo_de_la_unidad():
    resultado, paginas = _parsear(
        "UNIDAD 1. DATOS\n"
        "una prosa larga que no es un titulo ni un punto.\n"
        "1.1. Tema uno.\n"
    )
    assert verificar_cobertura(paginas, resultado) == []
    assert "una prosa larga que no es un titulo ni un punto" in resultado["unidades"][0]["cuerpo"]


def test_objetivos_van_al_cuerpo_y_no_a_un_punto():
    resultado, paginas = _parsear(
        "UNIDAD 1. DATOS\n"
        "OBJETIVOS\n"
        "Comprender los conceptos centrales de la asignatura.\n"
        "CONTENIDOS:\n"
        "1.1. Tema uno.\n"
    )
    assert verificar_cobertura(paginas, resultado) == []
    assert any(
        "Comprender los conceptos centrales" in unidad["cuerpo"]
        for unidad in resultado["unidades"]
    )
    assert all(
        "Comprender los conceptos centrales" not in punto["titulo"]
        for unidad in resultado["unidades"]
        for punto in unidad["puntos"]
    )


def _leer_proyecto(nombre: str) -> list[dict] | None:
    ruta = PROYECTOS / nombre / "work" / "extracted.json"
    if not ruta.exists():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    fuentes = [f for f in datos.get("fuentes", []) if f.get("texto")]
    return fuentes[0]["texto"] if fuentes else None


def _campos(resultado: dict) -> str:
    partes = []
    for unidad in resultado["unidades"]:
        partes += [unidad["titulo"], unidad["cuerpo"]]
        for punto in unidad["puntos"]:
            partes += [punto["titulo"], punto["contenido"]]
            for sub in punto["subpuntos"]:
                partes += [sub.get("titulo") or "", sub.get("contenido") or ""]
    partes += [cita["cruda"] for cita in resultado["citas"]]
    return " ".join(partes)


def test_caso_real_01_no_pierde_los_encabezados():
    """Regresión de .8: dos encabezados se perdían al fusionar unidades."""
    paginas = _leer_proyecto("01-teoria-intervencion-iii-unsj")
    if paginas is None:
        pytest.skip("no está el proyecto real 01 en ~/.fenix-academico")
    resultado = parsear(paginas, "F01")
    assert verificar_cobertura(paginas, resultado) == []
    campos = _campos(resultado)
    assert "DINÁMICAS DE LAS CLASES PRESENCIALES Y MEDIADAS POR TECNOLOGÍA" in campos
    assert "Conceptualizaciones acerca de la comunidad" in campos


def test_caso_real_05_sin_punto_con_numeral_suelto():
    paginas = _leer_proyecto("05-antropologia-social-unsj")
    if paginas is None:
        pytest.skip("no está el proyecto real 05 en ~/.fenix-academico")
    resultado = parsear(paginas, "F01")
    titulos = [
        punto["titulo"]
        for unidad in resultado["unidades"]
        for punto in unidad["puntos"]
    ]
    assert "4" not in titulos
    assert "4." not in titulos
    assert verificar_cobertura(paginas, resultado) == []


def test_linea_con_contenido_no_usa_umbral_de_veinte():
    from fenix_engine.cobertura import categoria_mobiliario, linea_con_contenido

    assert linea_con_contenido("A")
    assert linea_con_contenido("Objetivos:")
    assert linea_con_contenido("Página 1")
    assert not linea_con_contenido("   ")
    assert not linea_con_contenido("________")
    assert categoria_mobiliario("Firma Profesor/a") == "pie"
    assert categoria_mobiliario("") == "vacia"
    assert categoria_mobiliario("***") == "separador"


def test_completar_cobertura_categoriza_corta_sin_inyectarla():
    from fenix_engine.parse import _completar_cobertura

    resultado = {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD 1",
                "titulo": "DATOS",
                "cuerpo": "",
                "puntos": [],
            }
        ],
        "citas": [],
        "citas_rechazadas": [],
        "descartado": [],
    }
    lineas = [(1, "UNIDAD 1. DATOS"), (1, "A"), (1, "Objetivos:")]
    descartado = _completar_cobertura(resultado, lineas, {0: 1, 1: 1, 2: 1})
    por_texto = {item["texto"]: item for item in descartado}
    assert "A" in por_texto
    assert por_texto["A"]["motivo"] in {
        "fragmento_corto",
        "rotulo",
        "preambulo_sin_unidad",
        "portada_metadatos",
    }
    assert all("indice" in item for item in descartado)
    assert "A" not in (resultado["unidades"][0].get("cuerpo") or "")
