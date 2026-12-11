import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console"))

from verificador import (  # noqa: E402
    bloques_documento,
    categoria_json,
    construir_salida,
    contadores,
    indice_busqueda,
    normalizar_busqueda,
    normalizar_panel,
    pagina_en,
    tipo_por_etiqueta,
)


def test_categoria_json_normaliza_al_vocabulario_del_json():
    assert categoria_json("específica") == "especifica"
    assert categoria_json("especifica") == "especifica"
    assert categoria_json("complementaria") == "complementaria"
    assert categoria_json("general") == "general"
    assert categoria_json("no es cita") is None
    assert categoria_json("") is None


def test_construir_salida_cita_con_correccion_y_revision():
    correcto = "Haverman, R. y Knopf, K. (1970). El sistema de precios. Amorrortu.\n" \
               "Castro, A. y Lessa, C. (1970). Introducción a la economía. Siglo XXI."
    datos = construir_salida(
        "programa.pdf",
        "demo",
        [],
        [],
        [
            {
                "indice": 0,
                "cruda": "mezcla de dos fuentes",
                "estado": "falso",
                "revision": "individual",
                "categoria": "especifica",
                "pertenece_a": "1",
                "correcto": correcto,
                "nota": "mezcla dos fuentes; la segunda está incompleta",
            }
        ],
        "",
        generado="2026-12-11T12:00:00-03:00",
    )
    cita = datos["bibliografia"][0]
    assert cita["correcto"] == correcto
    assert "\n" in cita["correcto"]
    assert cita["revision"] == "individual"
    assert cita["estado"] == "falso"
    assert cita["nota"].startswith("mezcla dos fuentes")
    assert datos["contadores"]["citas_corregidas"] == 1


def test_construir_salida_conserva_saltos_de_linea():
    correcto = "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva\n" \
               "Teórico-Metodológica, Ético-Política e Instrumental"
    datos = construir_salida(
        "programa.docx",
        "demo",
        [],
        [
            {
                "codigo": "4.1",
                "parser": "El Trabajo Social",
                "estado": "falso",
                "es_punto": False,
                "unidad_correcta": "",
                "correcto": correcto,
                "nota": "",
            }
        ],
        [],
        "sin observaciones",
        generado="2026-12-11T12:00:00-03:00",
    )
    assert datos["generado"] == "2026-12-11T12:00:00-03:00"
    assert datos["puntos"][0]["estado"] == "falso"
    assert datos["puntos"][0]["correcto"] == correcto
    assert "\n" in datos["puntos"][0]["correcto"]
    assert datos["contadores"]["puntos_corregidos"] == 1


def test_contadores_cuentan_estados_y_citas_sin_categoria():
    unidades = [
        {"codigo": "1", "estado": "correcto", "es_unidad": True},
        {"codigo": "2", "estado": "falso", "es_unidad": False},
        {"codigo": "3", "estado": "sin_revisar", "es_unidad": True},
    ]
    puntos = [
        {
            "codigo": "1.1",
            "estado": "correcto",
            "es_punto": True,
            "correcto": "",
            "unidad_correcta": "",
        },
        {
            "codigo": "1.2",
            "estado": "falso",
            "es_punto": False,
            "correcto": "",
            "unidad_correcta": "",
        },
        {
            "codigo": "2.1",
            "estado": "sin_revisar",
            "es_punto": True,
            "correcto": "otra cosa",
            "unidad_correcta": "",
        },
        {
            "codigo": "2.2",
            "estado": "correcto",
            "es_punto": True,
            "correcto": "",
            "unidad_correcta": "3",
        },
    ]
    bibliografia = [
        {
            "indice": 0,
            "estado": "sin_revisar",
            "categoria": "",
            "correcto": "corregida a mano",
        },
        {
            "indice": 1,
            "estado": "correcto",
            "categoria": "general",
            "correcto": "",
        },
    ]
    resumen = contadores(unidades, puntos, bibliografia)
    assert resumen["unidades"] == 3
    assert resumen["unidades_correctas"] == 1
    assert resumen["unidades_falsas"] == 1
    assert resumen["unidades_sin_revisar"] == 1
    assert resumen["puntos"] == 4
    assert resumen["puntos_correctos"] == 2
    assert resumen["puntos_falsos"] == 1
    assert resumen["puntos_sin_revisar"] == 1
    assert resumen["puntos_corregidos"] == 2
    assert resumen["citas"] == 2
    assert resumen["citas_correctas"] == 1
    assert resumen["citas_falsas"] == 0
    assert resumen["citas_sin_revisar"] == 1
    assert resumen["citas_corregidas"] == 1
    assert resumen["citas_sin_categoria"] == 1
    assert resumen["revisado_pct"] == 67


def test_contadores_compatibles_con_json_sin_estado():
    unidades = [{"codigo": "1", "es_unidad": False}]
    resumen = contadores(unidades, [], [])
    assert resumen["unidades_falsas"] == 1
    assert resumen["unidades_sin_revisar"] == 0


def test_busqueda_ignora_mayusculas_y_tildes():
    assert normalizar_busqueda("Fundamentos TEÓRICOS") == "fundamentos teoricos"
    assert normalizar_busqueda("Metodológicos") == "metodologicos"


def test_indice_busqueda_mapea_acentos_y_expansiones():
    normal, mapa = indice_busqueda("Año")
    assert normal == "ano"
    assert mapa == [0, 1, 2]
    normal, mapa = indice_busqueda("\ufb01")  # ligadura fi
    assert normal == "fi"
    assert mapa == [0, 0]


def test_pagina_en_usa_el_ultimo_separador_anterior():
    separadores = [(0, 1), (20, 2), (40, 3)]
    assert pagina_en(0, separadores) == 1
    assert pagina_en(25, separadores) == 2
    assert pagina_en(39, separadores) == 2
    assert pagina_en(40, separadores) == 3
    assert pagina_en(5, []) is None


def test_normalizar_panel_vinetas_y_tipografia():
    entrada = (
        "● uno\n"
        "  ✔ dos\n"
        "\uf0b7\n"
        "— tres\n"
        "Texto “comillas” – guion…\n"
        "⮚ flecha sin glifo"
    )
    salida = normalizar_panel(entrada)
    assert salida == (
        "- uno\n"
        "  - dos\n"
        "-\n"
        "- tres\n"
        'Texto "comillas" - guion...\n'
        "- flecha sin glifo"
    )
    for caracter in ("\uf0b7", "\uf020", "\u2b9a", "\u201c", "\u201d", "\u2013"):
        assert caracter not in salida


def test_normalizar_panel_no_toca_letras_ni_acentos():
    entrada = "ECONOMÍA POLÍTICA 2026 · ¿qué? ñandú\nÁÉÍÓÚ áéíóú 0123456789"
    assert normalizar_panel(entrada) == entrada


def test_tipo_por_etiqueta_no_confunde_unidad_tematica_con_unidad():
    assert tipo_por_etiqueta("UNIDAD TEMÁTICA IV") == "unidad temática"
    assert tipo_por_etiqueta("NÚCLEO III") == "unidad"
    assert tipo_por_etiqueta("BOLILLA II") == "bolilla"
    assert tipo_por_etiqueta("MÓDULO 4") == "módulo"


def test_bloques_documento_respeta_espacios_y_paginas():
    extraido = {
        "fuentes": [
            {
                "archivo": "programa.pdf",
                "texto": [
                    {"pagina": 1, "texto": "  sangría\nlinea"},
                    {"pagina": 2, "texto": "otra"},
                ],
            }
        ]
    }
    bloques = bloques_documento(extraido)
    assert bloques[0] == ("──────── pág. 1/2 ────────\n", "sep")
    assert bloques[1] == ("  sangría\nlinea\n", "texto")
    assert bloques[2][0] == "──────── pág. 2/2 ────────\n"
