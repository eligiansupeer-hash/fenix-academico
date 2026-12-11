import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console"))

from verificador import (  # noqa: E402
    bloques_documento,
    construir_salida,
    contadores,
    normalizar_panel,
    tipo_por_etiqueta,
)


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
                "es_punto": True,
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
    assert datos["puntos"][0]["correcto"] == correcto
    assert "\n" in datos["puntos"][0]["correcto"]
    assert datos["contadores"]["puntos_corregidos"] == 1


def test_contadores_cuentan_marcas_y_citas_sin_categoria():
    unidades = [
        {"codigo": "1", "es_unidad": True},
        {"codigo": "2", "es_unidad": False},
    ]
    puntos = [
        {"codigo": "1.1", "es_punto": True, "correcto": "", "unidad_correcta": ""},
        {"codigo": "1.2", "es_punto": False, "correcto": "", "unidad_correcta": ""},
        {"codigo": "2.1", "es_punto": True, "correcto": "otra cosa", "unidad_correcta": ""},
        {"codigo": "2.2", "es_punto": True, "correcto": "", "unidad_correcta": "3"},
    ]
    bibliografia = [
        {"indice": 0, "categoria": ""},
        {"indice": 1, "categoria": "general"},
    ]
    assert contadores(unidades, puntos, bibliografia) == {
        "unidades": 2,
        "unidades_falsas": 1,
        "puntos": 4,
        "puntos_falsos": 1,
        "puntos_corregidos": 2,
        "citas_sin_categoria": 1,
    }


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
