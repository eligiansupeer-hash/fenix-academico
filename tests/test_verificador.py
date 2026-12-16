import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

import verificador  # noqa: E402
from verificador import (  # noqa: E402
    ACTIVA_BG,
    COINCIDENCIA_BG,
    ESTADO_ANTERIOR,
    ESTADO_BORRADOR,
    ESTADO_COMPLETA,
    ESTADO_INCOMPLETA,
    ESTADO_SIN_PLANTILLA,
    HISTORIAL_BG,
    MARGEN_SCROLL_NUEVA,
    MAX_HISTORIAL,
    PADRE_GENERAL,
    PADRE_RAIZ,
    PARSER_VERSION,
    HistorialMarcas,
    Verificador,
    alternar_pertenece,
    analizar_codigo,
    armar_arbol,
    asignar_pertenece,
    bloques_documento,
    cache_parser_vigente,
    categoria_efectiva,
    categoria_es_conocida,
    categoria_json,
    categoria_ui,
    claves_citas,
    coincidencias_documento,
    color_nivel_estructural,
    comando_convertir_pdf,
    comando_render_pagina,
    comando_visor,
    comparar_registro,
    construir_salida,
    construir_verdad,
    contadores,
    contar_metadatos,
    debe_scrollear_canvas,
    destino_tarjeta,
    estado_banda_archivo,
    estado_banda_codigo,
    estado_plantilla_documento,
    estado_plantilla_en_verdad,
    estado_verificacion,
    etiqueta_encabezado,
    etiqueta_pagina,
    etiqueta_pertenece,
    filas_auditoria,
    firma_texto,
    formatear_pertenece_a,
    fraccion_scroll_para,
    fuente_visual,
    fusionar_entrada,
    geometria_en_listado,
    geometria_tk,
    geometria_ventanas,
    guardar_decision_nomenclatura,
    ids_nodos,
    indice_busqueda,
    indice_documento,
    leer_decisiones_nomenclaturas,
    linea_con_margen,
    metadatos_para_panel,
    migrar_pertenece,
    migrar_registro,
    modulos_engine,
    mover_tarjeta,
    nombre_titulo_coinciden,
    nomenclatura_clave,
    normalizar_anti_ejemplos,
    normalizar_busqueda,
    normalizar_consulta,
    normalizar_orden_corpus,
    normalizar_panel,
    normalizar_pertenece_a,
    nueva_tarjeta,
    opciones_pertenece,
    orden_visible,
    pagina_en,
    pagina_reutilizable,
    parece_regex,
    parsear_pagina,
    plan_registro,
    profundidad_tarjetas,
    programas_para_selector,
    proporcion_escala,
    referencias_cita,
    resumen_lente,
    resumen_metadatos,
    resumen_pertenece,
    resumir_registro,
    ruta_cache_paginas,
    ruta_original,
    ruta_pagina_png,
    ruta_pdf_convertido,
    ruta_verdad,
    rutas_nodos,
    rutas_por_id,
    scroll_tras_redibujar,
    tarjetas_desde_verdad,
    texto_busqueda_encabezado,
    texto_diferencia,
    texto_resumen_auditoria,
    tipo_efectivo,
    tipo_hijo_sugerido,
    tipo_por_etiqueta,
    titulo_metadatos,
    titulo_tarjeta_plantilla,
    titulo_tarjetas_estructura,
    unificar_tarjetas_ui,
    validar_tarjetas,
    ventana_por_pid,
    ventana_por_titulo,
    zoom_siguiente,
)


def test_categoria_json_normaliza_al_vocabulario_del_json():
    assert categoria_json("específica") == "especifica"
    assert categoria_json("especifica") == "especifica"
    assert categoria_json("complementaria") == "complementaria"
    assert categoria_json("general") == "general"
    assert categoria_json("no es cita") is None
    assert categoria_json("") is None


def test_normalizar_pertenece_a_acepta_string_lista_y_vacios():
    assert normalizar_pertenece_a("3.1, 4.2") == ["3.1", "4.2"]
    assert normalizar_pertenece_a(" 3.1 , 3.1,4.2 ") == ["3.1", "4.2"]
    assert normalizar_pertenece_a(["3.1", "4.2"]) == ["3.1", "4.2"]
    assert normalizar_pertenece_a("") == []
    assert normalizar_pertenece_a(None) == []
    assert formatear_pertenece_a(["3.1", "4.2"]) == "3.1, 4.2"


def test_nomenclatura_clave_y_categoria_efectiva():
    assert nomenclatura_clave("especial") == "ESPECIAL"
    assert nomenclatura_clave("Básica") == "BASICA"
    assert categoria_es_conocida("general")
    assert categoria_es_conocida("no es cita")
    assert not categoria_es_conocida("especial")
    assert categoria_efectiva("especial", "complementaria") == "complementaria"
    assert categoria_efectiva("especial", "") == "especial"
    assert categoria_efectiva("especifica", "") == "específica"


def test_decisiones_nomenclatura_no_pisan_otras_claves(tmp_path):
    ruta = tmp_path / "nomenclaturas_decisiones.json"
    assert leer_decisiones_nomenclaturas(ruta) == {}

    guardar_decision_nomenclatura(
        ruta,
        "especial",
        "complementaria",
        fecha="2026-12-12T05:00:00",
    )
    guardar_decision_nomenclatura(
        ruta,
        "adicional",
        "general",
        fecha="2026-12-12T05:01:00",
    )
    decisiones = leer_decisiones_nomenclaturas(ruta)
    assert set(decisiones) == {"ESPECIAL", "ADICIONAL"}
    assert decisiones["ESPECIAL"]["grupo"] == "complementaria"
    assert decisiones["ESPECIAL"]["autor"] == "auditora"
    assert decisiones["ESPECIAL"]["fecha"] == "2026-12-12T05:00:00"

    guardar_decision_nomenclatura(ruta, "especial", "ninguna")
    decisiones = leer_decisiones_nomenclaturas(ruta)
    assert "ESPECIAL" not in decisiones
    assert decisiones["ADICIONAL"]["grupo"] == "general"


def _entrada_sintetica(clave, texto, campos, **extra):
    entrada = {
        "clave": clave,
        "tipo": "unidad",
        "texto": texto,
        "firma_texto": firma_texto(texto),
        "campos": campos,
    }
    entrada.update(extra)
    return entrada


def test_firma_texto_normaliza_mayusculas_tildes_y_espacios():
    assert firma_texto("  Derecho   CIVIL ") == firma_texto("derecho civil")
    assert firma_texto("acción") == firma_texto("ACCION")
    assert firma_texto("") == firma_texto(None)


def test_claves_citas_por_contenido_y_sufijo_para_repetidas():
    claves = claves_citas([{"cruda": "Misma cita"}, {"cruda": " misma   CITA "}, {"cruda": "Otra"}])
    base = f"cita:{firma_texto('Misma cita')}"
    assert claves[0] == base
    assert claves[1] == base + "#2"
    assert claves[2].startswith("cita:")


def test_plan_registro_define_campos_y_claves_estables():
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad uno",
                "puntos": [{"codigo": "1.1", "titulo": "Punto uno"}],
            }
        ],
        "citas": [
            {
                "cruda": "Cita de prueba",
                "categoria": "especial",
                "alcance_nodo": {"codigo": "1.1"},
                "rotulo": "ESPECIAL",
                "punto_sugerido": "1.1",
            }
        ],
    }
    plan = plan_registro(parsed, "programa.pdf")
    assert "unidad:1" in plan
    assert "punto:1.1" in plan
    cita = next(v for k, v in plan.items() if k.startswith("cita:"))
    assert cita["campos"] == ["texto", "categoria", "alcance", "rotulo", "punto_sugerido"]
    assert cita["clave"] == f"cita:{firma_texto('Cita de prueba')}"


def test_migracion_marca_texto_y_categoria_solo_si_fue_elegida():
    verificacion = {
        "encabezado": {
            "parser_version": {"valor": "2026-12-12.1", "estado": "falso"}
        },
        "bibliografia": [
            {"cruda": "Sin categoría", "estado": "correcto", "categoria": None},
            {"cruda": "Con categoría", "estado": "correcto", "categoria": "general"},
        ],
    }
    registro = migrar_registro(verificacion)
    sin_categoria = next(v for v in registro.values() if v["texto"] == "Sin categoría")
    con_categoria = next(v for v in registro.values() if v["texto"] == "Con categoría")
    assert sin_categoria["auditado"] == ["texto"]
    assert con_categoria["auditado"] == ["texto", "categoria"]
    assert sin_categoria["estado"] == "correcto"
    assert sin_categoria["parser_version"] == "2026-12-12.1"
    assert sin_categoria["heredado_de"] == "2026-12-12.1"


def test_comparacion_heredado_campo_nuevo_cambiado_nuevo_y_desaparecido():
    plan = {
        "unidad:1": _entrada_sintetica("unidad:1", "Uno", ["texto"]),
        "unidad:2": _entrada_sintetica("unidad:2", "Dos", ["texto", "extra"]),
        "unidad:3": _entrada_sintetica("unidad:3", "Tres ahora", ["texto"]),
        "unidad:4": _entrada_sintetica("unidad:4", "Cuatro", ["texto"]),
    }
    previo = {
        "unidad:1": _entrada_sintetica(
            "unidad:1", "Uno", ["texto"], auditado=["texto"], estado="correcto"
        ),
        "unidad:2": _entrada_sintetica(
            "unidad:2", "Dos", ["texto"], auditado=["texto"], estado="correcto"
        ),
        "unidad:3": _entrada_sintetica(
            "unidad:3", "Tres antes", ["texto"], auditado=["texto"], estado="correcto"
        ),
        "unidad:9": _entrada_sintetica(
            "unidad:9", "Desaparecida", ["texto"], auditado=["texto"], estado="correcto"
        ),
    }
    resultado = comparar_registro(plan, previo)
    sync = resultado["sincronizacion"]
    assert sync["unidad:1"]["status"] == "heredado"
    assert sync["unidad:2"]["status"] == "campo_nuevo"
    assert sync["unidad:2"]["pending"] == ["extra"]
    assert sync["unidad:3"]["status"] == "cambiado"
    assert sync["unidad:3"]["diff"]["antes"] == "Tres antes"
    assert sync["unidad:3"]["diff"]["ahora"] == "Tres ahora"
    assert sync["unidad:4"]["status"] == "nuevo"
    assert [e["clave"] for e in resultado["desaparecidos"]] == ["unidad:9"]


def test_fusionar_entrada_conserva_veredicto_si_no_se_toca():
    previo = _entrada_sintetica(
        "unidad:1",
        "Texto",
        ["texto"],
        auditado=["texto"],
        estado="correcto",
        parser_version="v1",
        heredado_de="v1",
        correcto="",
        nota="",
    )
    actual = _entrada_sintetica(
        "unidad:1", "Texto", ["texto"], estado="sin_revisar"
    )
    actual.update({"correcto": "", "nota": "", "categoria": None, "pertenece_a": []})
    fusionada = fusionar_entrada(previo, actual, False, set(), "v2", "hash2")
    assert fusionada["estado"] == "correcto"
    assert fusionada["parser_version"] == "v1"
    assert fusionada["auditado"] == ["texto"]
    assert fusionada["pendiente"] == []


def test_fusionar_entrada_actualiza_solo_lo_tocado():
    previo = _entrada_sintetica(
        "unidad:1",
        "Texto viejo",
        ["texto"],
        auditado=["texto"],
        estado="correcto",
        parser_version="v1",
    )
    actual = _entrada_sintetica(
        "unidad:1", "Texto nuevo", ["texto"], estado="incompleto"
    )
    actual.update({"correcto": "corrección", "nota": "", "categoria": None, "pertenece_a": []})
    intacta = fusionar_entrada(previo, actual, False, set(), "v2", "hash2")
    assert intacta["firma_texto"] == previo["firma_texto"]
    tocada = fusionar_entrada(previo, actual, True, {"texto"}, "v2", "hash2")
    assert tocada["firma_texto"] == actual["firma_texto"]
    assert tocada["estado"] == "incompleto"
    assert tocada["parser_version"] == "v2"
    assert tocada["auditado"] == ["texto"]


def test_resumen_registro_campos_y_porcentaje_coherentes():
    filas = [
        {
            "campos_registro": ["texto"],
            "sync": {"status": "heredado", "pending": []},
        }
        for _ in range(119)
    ]
    filas += [
        {
            "campos_registro": [
                "texto",
                "categoria",
                "alcance",
                "rotulo",
                "punto_sugerido",
            ],
            "sync": {
                "status": "campo_nuevo",
                "pending": [
                    "categoria",
                    "alcance",
                    "rotulo",
                    "punto_sugerido",
                ],
            },
        }
        for _ in range(60)
    ]
    resumen = resumir_registro(filas, desaparecidos=0)
    assert resumen["total"] == 179
    assert resumen["auditadas"] == 119
    assert resumen["pendientes"] == 60
    assert resumen["porcentaje"] == 66
    assert resumen["porcentaje"] == round(
        100 * resumen["auditadas"] / resumen["total"]
    )
    assert (
        resumen["campos_auditados"] + resumen["campos_pendientes"]
        == resumen["campos_total"]
    )
    assert resumen["campos_total"] == 119 + 60 * 5


def test_resumen_registro_con_desaparecidos_no_llega_al_cien():
    filas = [
        {
            "campos_registro": ["texto"],
            "sync": {"status": "heredado", "pending": []},
        }
    ]
    resumen = resumir_registro(filas, desaparecidos=1)
    assert resumen["desaparecidos"] == 1
    assert resumen["pendientes"] == 0
    # La barra superior no muestra 100% si hay desaparecidos. El porcentaje
    # de filas auditadas sigue siendo el mismo que la barra.
    assert resumen["porcentaje"] == 100


def test_decision_ninguna_crea_el_archivo_sin_grupo(tmp_path):
    ruta = tmp_path / "nomenclaturas_decisiones.json"
    guardar_decision_nomenclatura(ruta, "especial", "ninguna")
    assert ruta.exists()
    assert json.loads(ruta.read_text(encoding="utf-8")) == {}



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
    assert resumen["unidades_incompletas"] == 0
    assert resumen["unidades_falsas"] == 1
    assert resumen["unidades_sin_revisar"] == 1
    assert resumen["puntos"] == 4
    assert resumen["puntos_correctos"] == 2
    assert resumen["puntos_incompletos"] == 1
    assert resumen["puntos_falsos"] == 1
    assert resumen["puntos_sin_revisar"] == 0
    assert resumen["puntos_corregidos"] == 1
    assert resumen["citas"] == 2
    assert resumen["citas_correctas"] == 1
    assert resumen["citas_incompletas"] == 1
    assert resumen["citas_falsas"] == 0
    assert resumen["citas_sin_revisar"] == 0
    assert resumen["citas_corregidas"] == 1
    assert resumen["citas_sin_categoria"] == 1
    assert resumen["revisado_pct"] == 89


def test_contadores_compatibles_con_json_sin_estado():
    unidades = [{"codigo": "1", "es_unidad": False}]
    resumen = contadores(unidades, [], [])
    assert resumen["unidades_falsas"] == 1
    assert resumen["unidades_sin_revisar"] == 0


def test_busqueda_ignora_mayusculas_y_tildes():
    assert normalizar_busqueda("Fundamentos TEÓRICOS") == "fundamentos teoricos"
    assert normalizar_busqueda("Metodológicos") == "metodologicos"
    assert normalizar_busqueda("“derecho” — civil…") == '"derecho" - civil...'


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


def test_estado_verificacion_migra_a_incompleto_si_hay_texto():
    assert estado_verificacion("sin_revisar", "", "") == "sin_revisar"
    assert estado_verificacion("sin_revisar", "texto corregido", "") == "incompleto"
    assert estado_verificacion("sin_revisar", "", "una nota") == "incompleto"
    assert estado_verificacion(None, "solo texto", "") == "incompleto"
    assert estado_verificacion("incompleto", "", "") == "incompleto"
    assert estado_verificacion("correcto", "texto", "") == "correcto"
    assert estado_verificacion("falso", "", "nota") == "falso"


def test_contadores_del_json_de_derecho_dan_99_por_ciento():
    # 74 puntos: 51 correctos, 22 "sin revisar" con corrección escrita y uno
    # realmente vacío (10.4). El contador honesto da 73/74, no 84 %.
    puntos = [
        {"codigo": str(i), "estado": "correcto", "es_punto": True}
        for i in range(51)
    ]
    puntos += [
        {
            "codigo": f"c{i}",
            "estado": "sin_revisar",
            "es_punto": True,
            "correcto": f"texto corregido {i}",
            "nota": "",
        }
        for i in range(22)
    ]
    puntos.append(
        {
            "codigo": "10.4",
            "estado": "sin_revisar",
            "es_punto": True,
            "correcto": "",
            "nota": "",
        }
    )
    resumen = contadores([], puntos, [])
    assert resumen["puntos"] == 74
    assert resumen["puntos_correctos"] == 51
    assert resumen["puntos_incompletos"] == 22
    assert resumen["puntos_falsos"] == 0
    assert resumen["puntos_sin_revisar"] == 1
    assert resumen["puntos_corregidos"] == 22
    assert resumen["revisado_pct"] == 99


def test_construir_salida_cuenta_incompletos_en_los_tres_bloques():
    datos = construir_salida(
        "programa.pdf",
        "demo",
        [{"codigo": "1", "estado": "incompleto", "es_unidad": True}],
        [
            {
                "codigo": "1.1",
                "estado": "incompleto",
                "es_punto": True,
                "correcto": "texto\ncon salto",
                "unidad_correcta": "",
                "nota": "falta el final",
            }
        ],
        [
            {
                "indice": 0,
                "estado": "incompleto",
                "revision": "individual",
                "categoria": "general",
                "pertenece_a": "1",
                "correcto": "cita\ncompleta",
                "nota": "",
            }
        ],
        "",
        generado="2026-12-11T12:00:00-03:00",
    )
    assert datos["contadores"]["unidades_incompletas"] == 1
    assert datos["contadores"]["puntos_incompletos"] == 1
    assert datos["contadores"]["citas_incompletas"] == 1
    assert datos["contadores"]["puntos_corregidos"] == 1
    assert datos["contadores"]["citas_corregidas"] == 1
    assert datos["contadores"]["revisado_pct"] == 100
    assert datos["puntos"][0]["correcto"] == "texto\ncon salto"
    assert datos["bibliografia"][0]["correcto"] == "cita\ncompleta"


def test_categoria_ui_revierte_el_vocabulario_del_json():
    assert categoria_ui("especifica") == "específica"
    assert categoria_ui("complementaria") == "complementaria"
    assert categoria_ui("general") == "general"
    assert categoria_ui(None) == ""
    assert categoria_ui("no es cita") == ""


def test_indice_busqueda_colapsa_espacios_y_saltos_de_linea():
    normal, mapa = indice_busqueda("La cita\n  completa", colapsar_espacios=True)
    assert normal == "la cita completa"
    assert mapa[0] == 0
    assert mapa[-1] == len("La cita\n  completa") - 1
    assert normalizar_consulta("  La   cita\ncompleta ") == "la cita completa"


def test_busqueda_encuentra_la_cita_completa_aunque_el_panel_la_corte():
    panel = normalizar_panel(
        "Texto previo\nCorbetta, P. (2007). Metodología\nde investigación social.\n"
    )
    texto, _mapa = indice_busqueda(panel, colapsar_espacios=True)
    cita = "Corbetta, P. (2007). Metodología de investigación social."
    assert normalizar_consulta(cita) in texto


def test_indice_busqueda_resalta_el_tramo_completo_incluido_el_salto():
    panel = "previo\nLa cita completa\ncon salto final.\n"
    texto, mapa = indice_busqueda(panel, colapsar_espacios=True)
    consulta = normalizar_consulta("La cita completa con salto final.")
    posicion = texto.find(consulta)
    assert posicion >= 0
    inicio = mapa[posicion]
    fin = mapa[posicion + len(consulta) - 1] + 1
    assert panel[inicio:fin] == "La cita completa\ncon salto final."


def test_indice_documento_por_nombre_tallo_slug_y_ruta(tmp_path):
    documentos = [
        tmp_path / "01-contabilidad.pdf",
        tmp_path / "02-derecho-civil-i-unlp.pdf",
    ]
    for documento in documentos:
        documento.write_bytes(b"pdf")
    assert indice_documento(documentos, "02-derecho-civil-i-unlp.pdf") == 1
    assert indice_documento(documentos, "02-derecho-civil-i-unlp") == 1
    assert indice_documento(documentos, str(documentos[1])) == 1
    assert indice_documento(documentos, "02-derecho-civil-i-unlp.pdf".upper()) == 1
    assert indice_documento(documentos, "no-existe") is None
    assert indice_documento(documentos, "") is None


def test_cache_parser_vigente_exige_la_version_exacta(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    parsed = work / "parsed.json"
    parsed.write_text(json.dumps({"parser_version": PARSER_VERSION}), encoding="utf-8")
    assert cache_parser_vigente(tmp_path) is True
    parsed.write_text(json.dumps({"unidades": []}), encoding="utf-8")
    assert cache_parser_vigente(tmp_path) is False
    parsed.write_text(json.dumps({"parser_version": "vieja"}), encoding="utf-8")
    assert cache_parser_vigente(tmp_path) is False
    parsed.write_text("{roto", encoding="utf-8")
    assert cache_parser_vigente(tmp_path) is False
    parsed.unlink()
    assert cache_parser_vigente(tmp_path) is False


def test_metadatos_para_panel_conserva_nombre_y_titulo_sin_reconciliar():
    datos = metadatos_para_panel(
        {"universidad": None, "titulo_interno": "PROGRAMA DE DERECHO CIVIL I"},
        "foto-renombrada-2020.pdf",
    )
    assert datos["nombre_archivo"] == "foto-renombrada-2020.pdf"
    assert datos["titulo_interno"] == "PROGRAMA DE DERECHO CIVIL I"
    assert datos["universidad"] is None
    assert not nombre_titulo_coinciden(
        datos["nombre_archivo"], datos["titulo_interno"]
    )
    assert nombre_titulo_coinciden(
        "derecho-civil-i.pdf", "PROGRAMA DE DERECHO CIVIL I"
    )


def test_encabezado_no_hardcodea_claves_nuevas():
    datos = metadatos_para_panel(
        {"modalidad": "presencial", "equipo": []}, "archivo.pdf"
    )
    assert datos["modalidad"] == "presencial"
    assert etiqueta_encabezado("modalidad") == "modalidad"
    assert etiqueta_encabezado("carga_horaria") == "carga horaria"


def test_contadores_incluyen_el_encabezado_en_el_porcentaje_global():
    encabezado = {
        "universidad": {
            "valor": "UNLP",
            "estado": "correcto",
            "correcto": "",
            "nota": "",
        },
        "carrera": {
            "valor": None,
            "estado": "incompleto",
            "correcto": "Abogacía",
            "nota": "",
        },
        "equipo": {
            "0": {
                "valor": {"rol": "titular", "nombre": "A"},
                "estado": "falso",
                "correcto": "",
                "nota": "",
            },
            "1": {
                "valor": {"rol": "adjunto", "nombre": "B"},
                "estado": "sin_revisar",
                "correcto": "",
                "nota": "",
            },
        },
        "citas_rechazadas": {
            "0": {
                "valor": {"cruda": "x", "motivo": "no_es_cita"},
                "estado": "correcto",
                "correcto": "",
                "nota": "",
            }
        },
        "calidad": {
            "valor": {"nivel": "ok", "motivos": []},
            "estado": "sin_revisar",
            "correcto": "",
            "nota": "",
        },
    }
    resumen = contadores([], [], [], encabezado)
    assert resumen["metadatos"] == 6
    assert resumen["metadatos_correctos"] == 2
    assert resumen["metadatos_incompletos"] == 1
    assert resumen["metadatos_falsos"] == 1
    assert resumen["metadatos_sin_revisar"] == 2
    assert resumen["revisado_pct"] == 67


def test_construir_salida_incluye_el_bloque_encabezado():
    encabezado = {
        "nombre_archivo": {
            "valor": "archivo-raro.pdf",
            "estado": "correcto",
            "correcto": "",
            "nota": "",
        }
    }
    datos = construir_salida(
        "archivo-raro.pdf",
        "demo",
        [],
        [],
        [],
        "",
        generado="2026-12-12T00:00:00-03:00",
        encabezado=encabezado,
    )
    assert datos["encabezado"] == encabezado
    assert datos["contadores"]["metadatos"] == 1
    assert datos["contadores"]["revisado_pct"] == 100


def test_busqueda_encuentra_url_cortada_por_salto_de_linea():
    panel = normalizar_panel(
        "VILLAVERDE María Silvia, pagina web.-\n"
        " http://www.villaverde.com.ar/es/novedades/procesos-de-capacidad-en-"
        "sustituci-n-de-la-insania-cur\n"
        "atela/\n"
    )
    cita = (
        "VILLAVERDE María Silvia, pagina web.- "
        "http://www.villaverde.com.ar/es/novedades/procesos-de-capacidad-en-"
        "sustituci-n-de-la-insania-curatela/"
    )
    tramos = coincidencias_documento(panel, cita)
    assert len(tramos) == 1
    inicio, fin = tramos[0]
    tramo = panel[inicio:fin]
    assert tramo.startswith("VILLAVERDE")
    assert tramo.endswith("cur\natela/")
    assert tramo.count("\n") == 2


def test_busqueda_sigue_encontrando_frases_con_espacios():
    panel = normalizar_panel("El Código Civil y Comercial de la Nación.\n")
    assert len(coincidencias_documento(panel, "Código Civil")) == 1
    assert coincidencias_documento(panel, "Código\nCivil") == [(3, 15)]


def test_linea_con_margen_deja_la_coincidencia_tres_lineas_abajo():
    assert linea_con_margen(1) == 1
    assert linea_con_margen(2) == 1
    assert linea_con_margen(3) == 1
    assert linea_con_margen(4) == 1
    assert linea_con_margen(5) == 2
    assert linea_con_margen(10) == 7


def test_texto_busqueda_encabezado_solo_con_valor():
    assert texto_busqueda_encabezado({"tipo": "campo", "valor": None}) == ""
    assert texto_busqueda_encabezado({"tipo": "campo", "valor": ""}) == ""
    assert texto_busqueda_encabezado({"tipo": "campo", "valor": "UNLP"}) == "UNLP"
    assert (
        texto_busqueda_encabezado(
            {"tipo": "equipo", "valor": {"rol": "titular", "nombre": "A"}}
        )
        == "A"
    )
    assert (
        texto_busqueda_encabezado(
            {"tipo": "rechazada", "valor": {"cruda": "texto", "motivo": "m"}}
        )
        == "texto"
    )
    assert (
        texto_busqueda_encabezado(
            {"tipo": "campo", "valor": {"nivel": "ok", "motivos": []}},
            "nivel: ok · motivos: (sin motivos)",
        )
        == "nivel: ok · motivos: (sin motivos)"
    )


class _DocFalso:
    """Texto mínimo con tags: alcanza para probar el historial sin Tk."""

    def __init__(self) -> None:
        self.texto = "contenido que no debe cambiar"
        self.tags: dict[str, list[tuple[str, str]]] = {}
        self.config: dict[str, dict] = {}

    def tag_configure(self, tag: str, **opciones) -> None:
        self.config[tag] = opciones

    def tag_add(self, tag: str, inicio: str, fin: str) -> None:
        self.tags.setdefault(tag, []).append((inicio, fin))

    def tag_lower(self, tag: str) -> None:
        pass

    def tag_delete(self, tag: str) -> None:
        self.tags.pop(tag, None)

    def get(self, *_args) -> str:
        return self.texto

    def insert(self, *_args) -> None:
        raise AssertionError("el historial no debe insertar texto")

    def delete(self, *_args) -> None:
        raise AssertionError("el historial no debe borrar texto")


def test_historial_marcas_acumula_persiste_y_es_fifo():
    doc = _DocFalso()
    historial = HistorialMarcas(doc)
    historial.archivar([("1.0", "1.5"), ("2.0", "2.5")])
    assert len(historial.tags) == 2
    primeros = list(historial.tags)
    historial.archivar([("3.0", "3.5")])
    assert all(tag in doc.tags for tag in primeros)
    assert len(historial.tags) == 3
    for indice in range(60):
        historial.archivar(
            [(f"{indice + 4}.0", f"{indice + 4}.5")]
        )
    assert MAX_HISTORIAL == 50
    assert len(historial.tags) == MAX_HISTORIAL
    assert len(doc.tags) == MAX_HISTORIAL
    assert primeros[0] not in doc.tags
    texto = doc.texto
    historial.limpiar()
    assert historial.tags == []
    assert doc.tags == {}
    assert doc.texto == texto


def test_colores_de_resaltado_son_distintos():
    assert len({COINCIDENCIA_BG, ACTIVA_BG, HISTORIAL_BG}) == 3


def test_banda_codigo_verde_roja_y_ambar():
    estado, mensaje = estado_banda_codigo("v1", "abc", "v1", "abc")
    assert estado == "verde"
    assert "sha256 abc" in mensaje
    estado, mensaje = estado_banda_codigo("v1", "abc", "v2", "def")
    assert estado == "rojo"
    assert "NO es el que produjo" in mensaje
    estado, mensaje = estado_banda_codigo("v1", None, "v1", "abc")
    assert estado == "ambar"
    assert "no registró el hash" in mensaje
    estado, _mensaje = estado_banda_codigo(None, None, "v1", "abc")
    assert estado == "ambar"


def test_banda_archivo_ajeno_no_dice_verificado(tmp_path):
    duena = tmp_path / "parse.py"
    duena.write_text("", encoding="utf-8")
    copia = tmp_path / "prueba_hardcode.py"
    copia.write_text("", encoding="utf-8")

    estado, mensaje = estado_banda_archivo(
        "v1", "abc", "v1", "abc", copia, duena
    )
    assert estado == "ajeno"
    assert "prueba_hardcode.py" in mensaje
    assert "parse.py" in mensaje
    assert "verificado" not in mensaje

    estado, _mensaje = estado_banda_archivo(
        "v1", "abc", "v1", "abc", duena, duena
    )
    assert estado == "verde"


def test_modulos_engine_se_lista_sin_rutas_absolutas():
    modulos = modulos_engine()
    assert "parse.py" in modulos
    assert "paths.py" in modulos
    assert all(modulo.endswith(".py") for modulo in modulos)
    assert all(not modulo.startswith("/") for modulo in modulos)


def test_parece_regex_distingue_patrones_de_contenido():
    assert parece_regex(r"BORDA,\s+Guillermo")
    assert parece_regex("[A-Z]{2,}")
    assert parece_regex("uno|otro")
    assert not parece_regex("BORDA, Guillermo")
    assert not parece_regex("Universidad Nacional de La Plata")


def test_lente_clasifica_comentario_string_y_omite_regex():
    documento = (
        "Bibliografía: BORDA, Guillermo. Tratado de derecho civil. "
        "Y también COMPAGNUCCI, Rubén."
    )
    fuente = (
        "# ejemplo: BORDA, Guillermo\n"
        'NOMBRE_FIJO = "BORDA, Guillermo"\n'
        'PATRON = r"BORDA,\\s+Guillermo"\n'
    )
    hallazgos = analizar_codigo(fuente, documento)
    por_linea = {hallazgo["linea"]: hallazgo for hallazgo in hallazgos}
    assert por_linea[1]["clase"] == "comentario"
    assert por_linea[2]["clase"] == "codigo"
    assert 3 not in por_linea  # el literal regex no ensucia la lente
    assert resumen_lente(hallazgos) == (
        "1 en código · 1 en comentarios · 0 en identificadores"
    )


def test_lente_marca_apellido_bibliografico_y_no_facultad_generica():
    documento = "COMPAGNUCCI, Rubén. La Facultad, sede del examen."
    fuente = 'APELLIDO = "COMPAGNUCCI"\nSEDE = "Facultad"\n'
    hallazgos = analizar_codigo(fuente, documento)
    lineas = {hallazgo["linea"] for hallazgo in hallazgos}
    assert 1 in lineas
    assert 2 not in lineas


def test_resumen_lente_cuenta_las_tres_clases():
    hallazgos = [
        {"clase": "comentario"},
        {"clase": "comentario"},
        {"clase": "comentario"},
        {"clase": "codigo"},
        {"clase": "identificador"},
    ]
    assert resumen_lente(hallazgos) == (
        "1 en código · 3 en comentarios · 1 en identificadores"
    )
    assert resumen_lente([]) == "0 en código · 0 en comentarios · 0 en identificadores"


def test_widgets_con_scroll_propio_no_scrollean_el_canvas():
    # Text, Listbox, Combobox, Spinbox y Scrollbar traen rueda propia en
    # X11/Tk 8.6: deben seguir scrolleando su contenido.
    assert not debe_scrollear_canvas("Text")
    assert not debe_scrollear_canvas("Listbox")
    assert not debe_scrollear_canvas("TCombobox")
    assert not debe_scrollear_canvas("TSpinbox")
    assert not debe_scrollear_canvas("TScrollbar")
    # Entry/TEntry/Spinbox no tienen rueda propia: si se excluyen, la rueda
    # sobre los campos de las tarjetas no hace nada.
    assert debe_scrollear_canvas("Entry")
    assert debe_scrollear_canvas("TEntry")
    assert debe_scrollear_canvas("Spinbox")
    assert debe_scrollear_canvas("Frame")
    assert debe_scrollear_canvas("Label")
    assert debe_scrollear_canvas("Button")



def test_cache_de_paginas_vive_en_work_pages_y_por_numero():
    proyecto = Path("/proyectos/programa")
    cache = ruta_cache_paginas(proyecto)
    assert cache == proyecto / "work" / "pages"
    assert ruta_pagina_png(cache, 1) == cache / "pagina-0001.png"
    assert ruta_pagina_png(cache, 123) == cache / "pagina-0123.png"


def test_comando_render_pagina_una_sola_pagina_a_110_dpi(tmp_path):
    pdf = tmp_path / "programa.pdf"
    cache = ruta_cache_paginas(tmp_path)
    orden = comando_render_pagina(pdf, 3, cache)
    assert orden[0] == "pdftoppm"
    assert orden[orden.index("-f") + 1] == "3"
    assert orden[orden.index("-l") + 1] == "3"
    assert orden[orden.index("-r") + 1] == "110"
    assert "-png" in orden
    assert "-singlefile" in orden
    assert orden[-2] == str(pdf)
    assert orden[-1] == str(cache / "pagina-0003")
    assert ruta_pagina_png(cache, 3).suffix == ".png"


def test_comando_convertir_pdf_deja_el_pdf_con_el_mismo_tallo(tmp_path):
    origen = tmp_path / "programa.docx"
    cache = tmp_path / "work" / "pages"
    orden = comando_convertir_pdf(origen, cache)
    assert orden[0] == "libreoffice"
    assert "--headless" in orden
    assert orden[orden.index("--convert-to") + 1] == "pdf"
    assert orden[orden.index("--outdir") + 1] == str(cache)
    assert orden[-1] == str(origen)
    assert ruta_pdf_convertido(cache, origen) == cache / "programa.pdf"


def test_parsear_pagina_entiende_n_barra_m_y_recorta_al_total():
    assert parsear_pagina("7/12", 12) == 7
    assert parsear_pagina(" 3 / 9 ", 9) == 3
    assert parsear_pagina("4", 12) == 4
    assert parsear_pagina("40/12", 12) == 12
    assert parsear_pagina("0", 5) == 1
    assert parsear_pagina("4", 0) == 4
    assert parsear_pagina("pág. 4", 12) is None
    assert parsear_pagina("", 12) is None


def test_pagina_reutilizable_exige_un_png_con_contenido(tmp_path):
    png = ruta_pagina_png(tmp_path, 1)
    assert not pagina_reutilizable(png)
    png.write_bytes(b"")
    assert not pagina_reutilizable(png)
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert pagina_reutilizable(png)


def test_fuente_visual_prefiere_el_pdf_que_fijo_la_paginacion(tmp_path):
    raiz = tmp_path / "proyecto"
    original = raiz / "raw" / "originales" / "programa.docx"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"docx")
    docx = tmp_path / "programa.docx"
    docx.write_bytes(b"docx")
    assert fuente_visual(docx, raiz) == original
    pdf = raiz / "raw" / "programa.pdf"
    pdf.write_bytes(b"%PDF")
    assert fuente_visual(docx, raiz) == pdf
    suelto = tmp_path / "otro.pdf"
    suelto.write_bytes(b"%PDF")
    assert fuente_visual(suelto, raiz) == suelto


def test_zoom_usa_fracciones_acotadas_y_escalera_ordenada():
    assert proporcion_escala(1.0) == (1, 1)
    assert proporcion_escala(1.5) == (3, 2)
    assert proporcion_escala(2 / 3) == (2, 3)
    assert zoom_siguiente(1.0, True) == 1.2
    assert zoom_siguiente(1.0, False) == 5 / 6
    assert zoom_siguiente(2.0, True) == 2.0
    assert zoom_siguiente(0.5, False) == 0.5


# ------------------------------------------------ guardar y avanzar de documento


def _verificador_sin_ventana(
    documentos: list[Path], indice: int = 0
) -> Verificador:
    """Instancia mínima: sin Tk, solo lo que usan _ya_revisado/_siguiente_pendiente."""
    app = Verificador.__new__(Verificador)
    app.documentos = list(documentos)
    app.indice_documento = indice
    app.documento = documentos[indice] if documentos else None
    app.modo_lote = True
    app.proyecto_override = None
    app.proyecto = documentos[indice].stem if documentos else "proyecto"
    return app


def _tocar(ruta: Path, mtime: int) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text("{}", encoding="utf-8")
    os.utime(ruta, (mtime, mtime))


def test_ya_revisado_exige_json_posterior_al_parseo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    documentos = [tmp_path / f"programa-{numero}.pdf" for numero in range(6)]
    app = _verificador_sin_ventana(documentos)
    for documento in documentos:
        _tocar(app._ruta_proyecto_documento(documento) / "work" / "parsed.json", 1_000)
        _tocar(app._json_verificacion(documento), 900)

    # Un JSON anterior al parseo vigente no cuenta como revisado.
    assert not app._ya_revisado(documentos[0])
    # Un documento sin JSON tampoco.
    assert not app._ya_revisado(tmp_path / "otro.pdf")

    # Solo el último tiene JSON nuevo.
    _tocar(app._json_verificacion(documentos[5]), 1_100)
    assert app._ya_revisado(documentos[5])

    # Al guardar el último (índice 5) se vuelve al primer pendiente.
    app.indice_documento = 5
    app.documento = documentos[5]
    assert app._siguiente_pendiente(6) == 0
    assert app._siguiente_pendiente(0) == 0


def test_ya_revisado_falso_sin_json_o_sin_parseo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    documento = tmp_path / "programa.pdf"
    app = _verificador_sin_ventana([documento])

    # Ni JSON ni parsed.json.
    assert not app._ya_revisado(documento)

    # JSON sin parsed.json: no hay contra qué comparar.
    _tocar(app._json_verificacion(documento), 2_000)
    assert not app._ya_revisado(documento)

    # Mismo instante: no es "más nuevo".
    _tocar(app._ruta_proyecto_documento(documento) / "work" / "parsed.json", 2_000)
    assert not app._ya_revisado(documento)

    # JSON posterior: revisado.
    _tocar(app._ruta_proyecto_documento(documento) / "work" / "parsed.json", 1_999)
    assert app._ya_revisado(documento)


def test_siguiente_pendiente_da_la_vuelta_y_no_devuelve_el_actual(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    documentos = [tmp_path / f"programa-{numero}.pdf" for numero in range(6)]
    app = _verificador_sin_ventana(documentos)
    for documento in documentos:
        _tocar(app._ruta_proyecto_documento(documento) / "work" / "parsed.json", 1_000)
        _tocar(app._json_verificacion(documento), 1_100)

    # Todos revisados: no hay siguiente.
    assert app._siguiente_pendiente(0) is None

    # Pendiente hacia adelante.
    _tocar(app._json_verificacion(documentos[4]), 900)
    app.indice_documento = 2
    app.documento = documentos[2]
    assert app._siguiente_pendiente(3) == 4

    # Pendiente anterior al actual: la búsqueda da la vuelta.
    _tocar(app._json_verificacion(documentos[4]), 1_100)
    _tocar(app._json_verificacion(documentos[0]), 900)
    assert app._siguiente_pendiente(3) == 0

    # Si el único pendiente es el actual, no se devuelve a sí mismo.
    _tocar(app._json_verificacion(documentos[0]), 1_100)
    _tocar(app._json_verificacion(documentos[2]), 900)
    assert app._siguiente_pendiente(3) is None
    # Desde el arranque (desde=0) sí puede devolver el actual primero.
    assert app._siguiente_pendiente(0) == 2


# ------------------------------------------------- plantilla de verdad humana
def _tarjetas_ejemplo() -> list[dict]:
    return [
        nueva_tarjeta("unidad", 1, "Unidad I: La intervención social", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Concepto de intervención"),
        nueva_tarjeta(
            "cita",
            3,
            "Carballeda, A. (2002). La intervención en lo social.",
            "específica",
            padre=2,
        ),
        nueva_tarjeta("subpunto", 4, "1.1.1 El campo de la intervención"),
        nueva_tarjeta(
            "cita", 5, "Bourdieu, P. (1997). Razones prácticas.", "general", padre=4
        ),
        nueva_tarjeta("unidad", 6, "Eje II: Diagnóstico", "eje"),
        nueva_tarjeta("punto", 7, "2.1 Instrumentos"),
    ]


def test_arbol_plantilla_respeta_orden_y_anidamiento():
    arbol = armar_arbol(_tarjetas_ejemplo())
    assert len(arbol["nodos"]) == 2
    assert arbol["sin_ubicar"] == []
    primera = arbol["nodos"][0]
    assert primera["tarjeta"]["texto"].startswith("Unidad I")
    punto = primera["hijos"][0]
    assert punto["tarjeta"]["texto"] == "1.1 Concepto de intervención"
    # La cita entró cuando el último abierto era el punto: cuelga de él.
    assert [c["texto"][:12] for c in punto["citas"]] == ["Carballeda, "]
    subpunto = punto["hijos"][0]
    assert subpunto["tarjeta"]["texto"] == "1.1.1 El campo de la intervención"
    # La cita posterior al subpunto cuelga del subpunto.
    assert [c["texto"][:10] for c in subpunto["citas"]] == ["Bourdieu, "]
    assert arbol["nodos"][1]["hijos"][0]["tarjeta"]["texto"] == "2.1 Instrumentos"

    profundidad = profundidad_tarjetas(arbol)
    assert profundidad == {1: 0, 2: 1, 3: 2, 4: 2, 5: 3, 6: 0, 7: 1}


def test_arbol_plantilla_cita_sin_punto_va_a_general():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("cita", 2, "Obra general", "obligatoria"),
        nueva_tarjeta("subpunto", 3, "suelto"),
    ]
    arbol = armar_arbol(tarjetas)
    # Una cita sin padre explícito no hereda de la unidad: queda sin asignar.
    assert [c["texto"] for c in arbol["citas_generales"]] == ["Obra general"]
    assert arbol["nodos"][0]["citas"] == []
    # Un subpunto sin punto no se inventa contenedor: queda sin ubicar.
    assert [t["ident"] for t in arbol["sin_ubicar"]] == [3]


def test_arbol_plantilla_acepta_tipos_libres_y_dentro():
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque temático"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("nodo", 3, "Punto 1", "punto", padre=2),
        nueva_tarjeta("cita", 4, "Obra del punto", "general", padre=3),
        nueva_tarjeta("nodo", 5, "Un nivel inventado", "eje temático", padre=3),
        nueva_tarjeta("nodo", 6, "Otra cosa", "célula", padre=5),
    ]
    arbol = armar_arbol(tarjetas)
    assert arbol["sin_ubicar"] == []
    bloque = arbol["nodos"][0]["tarjeta"]
    assert bloque["categoria"] == "bloque temático"
    punto = arbol["nodos"][0]["hijos"][0]["hijos"][0]
    assert [c["texto"] for c in punto["citas"]] == ["Obra del punto"]
    eje = punto["hijos"][0]
    assert [h["tarjeta"]["categoria"] for h in eje["hijos"]] == ["célula"]
    assert profundidad_tarjetas(arbol) == {1: 0, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4}


def test_destino_tarjeta_respeta_el_orden_de_insercion():
    assert destino_tarjeta([], "unidad") == "raiz"
    assert destino_tarjeta([], "nodo") == "raiz"
    assert destino_tarjeta([], "punto") is None
    assert destino_tarjeta([nueva_tarjeta("unidad", 1, "U", "unidad")], "punto") == "unidad"
    assert destino_tarjeta([nueva_tarjeta("unidad", 1, "U", "unidad")], "subpunto") is None
    con_punto = [
        nueva_tarjeta("unidad", 1, "U", "unidad"),
        nueva_tarjeta("punto", 2, "P"),
    ]
    assert destino_tarjeta(con_punto, "cita") == "general"
    con_subpunto = [*con_punto, nueva_tarjeta("subpunto", 3, "S")]
    assert destino_tarjeta(con_subpunto, "cita") == "general"


def test_validar_tarjetas_antes_de_guardar():
    assert validar_tarjetas([]) == ["la plantilla está vacía: empezá con «+ Unidad» o «+ N»"]
    solo_unidad = [nueva_tarjeta("unidad", 1, "Unidad I", "unidad")]
    assert validar_tarjetas(solo_unidad) == []

    sin_texto = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "   "),
    ]
    errores = validar_tarjetas(sin_texto)
    assert any("sin texto" in error for error in errores)

    huerfano = [nueva_tarjeta("punto", 1, "Punto sin unidad")]
    errores = validar_tarjetas(huerfano)
    assert any("no tiene unidad que la contenga" in error for error in errores)
    assert any("no hay ningún nodo raíz" in error for error in errores)

    categoria_mala = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "P"),
        nueva_tarjeta("cita", 3, "Obra", "inventada"),
    ]
    assert any("categoría de cita" in e for e in validar_tarjetas(categoria_mala))

    # El tipo libre no se valida contra ninguna lista.
    libre = [
        nueva_tarjeta("nodo", 1, "Bloque", "bloque temático"),
        nueva_tarjeta("nodo", 2, "Rareza", "tipo inexistente", padre=1),
    ]
    assert validar_tarjetas(libre) == []


def test_construir_verdad_produce_el_esquema_v2(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    verdad = construir_verdad(
        _tarjetas_ejemplo(),
        metadatos={"catedra": "Teoría III", "anio": "2026"},
        formato="bolilla",
        documento="programa.pdf",
        proyecto="teoria-iii",
        base=modulo_verdad.verdad_vacia("programa.pdf", "teoria-iii"),
    )
    assert modulo_verdad.validar(verdad) == []
    assert verdad["esquema"] == modulo_verdad.ESQUEMA_VERSION == 2
    assert "unidades" not in verdad
    assert verdad["formato"] == "bolilla"
    assert verdad["metadatos"]["catedra"] == "Teoría III"
    primera = verdad["nodos"][0]
    assert primera["tipo"] == "unidad"
    assert primera["titulo"].startswith("Unidad I")
    assert primera["hijos"][0]["titulo"] == "1.1 Concepto de intervención"
    # La tilde de la UI viaja al esquema sin tilde.
    cita = primera["hijos"][0]["citas"][0]
    assert cita["categoria"] == "especifica"
    assert verdad["nodos"][1]["tipo"] == "eje"
    # El aplanado conserva el orden del documento con rutas.
    rutas = [item["ruta"] for item in verdad["esperado"]]
    assert rutas == ["1", "1.1", "1.1.1", "1.1.1", "1.1", "2", "2.1"]


def test_construir_verdad_con_tipos_libres_y_observaciones(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    tarjetas = [
        nueva_tarjeta("nodo", 1, "Bloque I", "bloque temático"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("nodo", 3, "Punto 1", "punto", padre=2),
        nueva_tarjeta("nodo", 4, "Eje inventado", "eje de tensión", padre=3),
    ]
    verdad = construir_verdad(
        tarjetas,
        documento="p.pdf",
        proyecto="p",
        observaciones="El parser junta los anexos; revisar 12-15.",
    )
    assert modulo_verdad.validar(verdad) == []
    assert verdad["observaciones"].startswith("El parser junta")
    bloque = verdad["nodos"][0]
    assert bloque["tipo"] == "bloque temático"
    eje = bloque["hijos"][0]["hijos"][0]["hijos"][0]
    assert eje["tipo"] == "eje de tensión"


def test_tarjetas_desde_verdad_ida_y_vuelta():
    original = _tarjetas_ejemplo()
    verdad = construir_verdad(
        original, formato="unidad", documento="p.pdf", proyecto="p"
    )
    tarjetas, metadatos, formato = tarjetas_desde_verdad(verdad)
    assert formato["unidad"] == "unidad"
    assert metadatos["catedra"] == ""
    # Mismo orden y mismo texto, aunque los ident se renumeran y el tipo libre
    # se explicita en la tarjeta (la UI puede cambiarlo).
    assert [t["texto"] for t in tarjetas] == [t["texto"] for t in original]
    assert tarjetas[0]["categoria"] == "unidad"
    assert tarjetas[5]["categoria"] == "eje"
    arbol = armar_arbol(tarjetas)
    assert [nodo["tarjeta"]["texto"] for nodo in arbol["nodos"]][0].startswith("Unidad I")
    subpunto = arbol["nodos"][0]["hijos"][0]["hijos"][0]
    assert [c["texto"][:10] for c in subpunto["citas"]] == ["Bourdieu, "]
    assert subpunto["tarjeta"]["categoria"] == "subpunto"


class _TextoFalso:
    """Sustituto mínimo de ``tk.Text`` para probar la plantilla sin ventana."""

    def __init__(self, valor: str = "") -> None:
        self.valor = valor

    def get(self, *_args: object) -> str:
        return self.valor


def test_pl_verdad_incluye_observaciones_y_tipos_libres(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    app = _app_plantilla(
        [
            nueva_tarjeta("nodo", 1, "Bloque I", "bloque temático"),
            nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
            nueva_tarjeta("nodo", 3, "Eje raro", "eje inventado", padre=2),
        ]
    )
    app.documento = Path("programa.pdf")
    app._pl_observaciones = _TextoFalso("El parser junta los anexos.")
    verdad = app._pl_verdad()
    assert modulo_verdad.validar(verdad) == []
    assert verdad["observaciones"] == "El parser junta los anexos."
    bloque = verdad["nodos"][0]
    assert bloque["tipo"] == "bloque temático"
    assert bloque["hijos"][0]["hijos"][0]["tipo"] == "eje inventado"

    # Se persiste en verdad.json y vuelve al cargar la plantilla.
    destino = ruta_verdad(app.proyecto)
    modulo_verdad.guardar(verdad, destino)
    reelida = modulo_verdad.cargar(destino)
    assert reelida["observaciones"] == "El parser junta los anexos."
    assert reelida["nodos"][0]["hijos"][0]["hijos"][0]["tipo"] == "eje inventado"


def test_migracion_v1_a_v2_sin_perdida(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    destino = ruta_verdad("demo")
    destino.parent.mkdir(parents=True)
    v1 = {
        "esquema": 1,
        "documento": "programa.pdf",
        "proyecto": "demo",
        "metadatos": {"catedra": "Inglés"},
        "formato": "otro",
        "unidades": [
            {
                "tipo": "otro",
                "titulo": "CONTENIDOS DECLARATIVOS",
                "citas": [],
                "puntos": [
                    {
                        "titulo": "Aspectos morfológicos",
                        "citas": [{"texto": "Texto 1", "categoria": "obligatoria", "paginas": ""}],
                        "subpuntos": [{"titulo": "Aspectos lexicales", "citas": []}],
                    }
                ],
            }
        ],
        "citas_generales": [],
        "provenance": {"fecha": "", "autor": "SOVEREIGN", "nota": ""},
    }
    destino.write_text(json.dumps(v1, ensure_ascii=False), encoding="utf-8")

    datos = modulo_verdad.cargar(destino)
    tarjetas, metadatos, formato = tarjetas_desde_verdad(datos)
    # Se ve igual: los tres niveles y las citas están en las tarjetas.
    assert [(t["tipo"], t["texto"]) for t in tarjetas] == [
        ("nodo", "CONTENIDOS DECLARATIVOS"),
        ("punto", "Aspectos morfológicos"),
        ("cita", "Texto 1"),
        ("subpunto", "Aspectos lexicales"),
    ]
    assert metadatos["catedra"] == "Inglés"
    assert formato["unidad"] == "otro"

    verdad = construir_verdad(
        tarjetas,
        metadatos=metadatos,
        formato=formato,
        documento="programa.pdf",
        proyecto="demo",
    )
    modulo_verdad.guardar(verdad, destino)
    crudo = json.loads(destino.read_text(encoding="utf-8"))
    assert crudo["esquema"] == 2
    assert "unidades" not in crudo
    nodo = crudo["nodos"][0]
    assert nodo["tipo"] == "otro"
    assert nodo["hijos"][0]["citas"][0]["texto"] == "Texto 1"
    assert nodo["hijos"][0]["hijos"][0]["titulo"] == "Aspectos lexicales"


def test_auditoria_sin_diferencias_no_muestra_nada():
    from fenix_engine import verdad as modulo_verdad

    plantilla = construir_verdad(
        [
            nueva_tarjeta("unidad", 1, "Unidad I: Concepto", "unidad"),
            nueva_tarjeta("punto", 2, "1.1 La intervención"),
            nueva_tarjeta(
                "cita", 3, "Carballeda, A. (2002). La intervención en lo social."
            ),
        ],
        documento="p.pdf",
        proyecto="p",
    )
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I: Concepto",
                "pagina": 3,
                "puntos": [{"codigo": "1.1", "titulo": "1.1 La intervención", "pagina": 4}],
            }
        ],
        "citas": [
            {
                "id": "a",
                "cruda": "Carballeda, A. (2002). La intervención en lo social.",
                "pagina": 5,
                "categoria": "obligatoria",
                "alcance_nodo": {"tipo": "punto", "codigo": "1.1"},
            }
        ],
        "metadatos": {},
    }
    difs = modulo_verdad.comparar(plantilla, parsed)
    assert difs == []
    assert filas_auditoria(difs) == []
    assert texto_resumen_auditoria(modulo_verdad.resumen(difs)) == "sin diferencias"

    # Y si el parser dice otra cosa, la diferencia aparece con página.
    parsed["unidades"][0]["titulo"] = "Unidad I: Otra cosa"
    difs = modulo_verdad.comparar(plantilla, parsed)
    filas = filas_auditoria(difs)
    assert len(filas) == 1
    assert filas[0]["nivel"] == "unidad"
    assert filas[0]["pagina"] == 3
    assert "Otra cosa" in texto_diferencia(filas[0])
    assert "1 diferencia" in texto_resumen_auditoria(modulo_verdad.resumen(difs))


class _VarFalsa:
    def __init__(self, valor: str = "") -> None:
        self.valor = valor

    def get(self) -> str:
        return self.valor

    def set(self, valor: str) -> None:
        self.valor = valor


class _ModuloVerdadFalso:
    def __init__(self, errores: list[str] | None = None) -> None:
        self.errores = list(errores or [])
        self.guardados: list[tuple[dict, Path]] = []

    def verdad_vacia(self, documento: str, proyecto: str = "") -> dict:
        return {
            "esquema": 2,
            "documento": documento,
            "proyecto": proyecto,
            "nodos": [],
            "observaciones": "",
        }

    def validar(self, verdad: dict) -> list[str]:
        return list(self.errores)

    def guardar(self, verdad: dict, ruta: Path) -> Path:
        self.guardados.append((verdad, Path(ruta)))
        return Path(ruta)


def _app_plantilla(tarjetas: list[dict]) -> Verificador:
    app = Verificador.__new__(Verificador)
    app._pl_tarjetas = list(tarjetas)
    app._pl_frames = {}
    app._pl_ident = len(tarjetas)
    app.documento = None
    app.proyecto = "proyecto"
    app.var_plantilla_estado = _VarFalsa()
    app.var_pl_formato = _VarFalsa("unidad")
    app._pl_metadatos_texto = lambda: {"catedra": "Teoría III"}
    app._estado = lambda _texto: None
    return app


def test_guardar_plantilla_no_escribe_si_validar_devuelve_errores(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    modulo = _ModuloVerdadFalso(["nodos[0].titulo: no puede estar vacío"])
    monkeypatch.setattr(verificador, "cargar_modulo_verdad", lambda: modulo)
    app = _app_plantilla([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    app._pl_guardar()
    assert modulo.guardados == []
    assert not ruta_verdad("proyecto").exists()
    assert "No se guardó" in app.var_plantilla_estado.get()
    assert "nodos[0].titulo" in app.var_plantilla_estado.get()


def test_guardar_plantilla_escribe_en_proyecto_verdad(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    modulo = _ModuloVerdadFalso()
    monkeypatch.setattr(verificador, "cargar_modulo_verdad", lambda: modulo)
    app = _app_plantilla(_tarjetas_ejemplo())
    app._pl_guardar()
    assert len(modulo.guardados) == 1
    verdad, ruta = modulo.guardados[0]
    assert ruta == ruta_verdad("proyecto")
    assert ruta.name == "verdad.json"
    assert ruta.parent.name == "verdad"
    assert verdad["nodos"][0]["titulo"].startswith("Unidad I")
    assert "guardada" in app.var_plantilla_estado.get()


def test_guardar_plantilla_sin_modulo_no_escribe(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    monkeypatch.setattr(verificador, "cargar_modulo_verdad", lambda: None)
    app = _app_plantilla(_tarjetas_ejemplo())
    app._pl_guardar()
    assert not ruta_verdad("proyecto").exists()
    assert "módulo no disponible" in app.var_plantilla_estado.get()


def test_ruta_verdad_y_ruta_original_en_el_proyecto(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    esperada = tmp_path / "fenix" / "proyectos" / "teoria-iii" / "verdad" / "verdad.json"
    assert ruta_verdad("Teoría III") == esperada

    raiz = tmp_path / "fenix" / "proyectos" / "teoria-iii"
    (raiz / "raw").mkdir(parents=True)
    pdf = raiz / "raw" / "programa.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    documento = tmp_path / "Escritorio" / "programa.pdf"
    documento.parent.mkdir()
    documento.write_bytes(b"%PDF-1.4")
    # Prefiere la copia de raw/ antes que el archivo suelto.
    assert ruta_original(documento, "teoria-iii") == pdf
    assert ruta_original(None, "teoria-iii") is None


def test_etiqueta_pagina_aclara_que_es_el_pdf():
    assert etiqueta_pagina(3, 40) == "pág. PDF 3/40"
    assert etiqueta_pagina(12) == "pág. PDF 12"
    assert etiqueta_pagina(None, 40) == ""
    assert etiqueta_pagina(0, 40) == ""
    assert etiqueta_pagina("no es un número") == ""


def test_ventana_por_pid_y_por_titulo_leen_wmctrl_lp():
    salida = (
        "0x03a00007  0 1774   juana  Terminal\n"
        "0x04c0000a  0 4321   juana  01-teoria.pdf - Evince\n"
    )
    assert ventana_por_pid(salida, 4321) == "0x04c0000a"
    assert ventana_por_pid(salida, 9999) is None
    assert ventana_por_titulo(salida, "01-teoria") == "0x04c0000a"
    assert ventana_por_titulo(salida, "OTRO") is None
    assert ventana_por_titulo(salida, "") is None


def test_geometria_ventanas_reparte_cuarenta_sesenta():
    consola, visor = geometria_ventanas(1920, 1080)
    assert consola == "0,0,0,768,1080"
    assert visor == "0,768,0,1152,1080"
    assert int(consola.split(",")[3]) + int(visor.split(",")[3]) == 1920

    # En pantallas chicas manda el mínimo de la ventana: no hay superposición.
    consola, visor = geometria_ventanas(1366, 768, 980)
    assert consola == "0,0,0,980,768"
    assert visor == "0,980,0,386,768"
    assert int(visor.split(",")[1]) == 980


def test_geometria_tk_y_listado_de_wmctrl():
    assert geometria_tk("0,0,0,768,1080") == "768x1080+0+0"
    assert geometria_tk("0,768,0,1152,1080") == "1152x1080+768+0"
    assert geometria_tk("no es geometría") == ""

    salida = (
        "0x03400022  0 556  58   820  768  eli 01-teoria.pdf\n"
        "0x01600007 -1 0    0    1366 768  eli escritorio\n"
    )
    assert geometria_en_listado(salida, "0x03400022") == (556, 58, 820, 768)
    assert geometria_en_listado(salida, "0x99999999") is None
    assert geometria_en_listado(salida, "") is None


def test_comando_visor_prefiere_atril_y_no_usa_xdg_open(monkeypatch):
    # atril está primero: selecciona y copia texto en PDF.
    monkeypatch.setattr(
        verificador.shutil,
        "which",
        lambda nombre: f"/usr/bin/{nombre}"
        if nombre in {"atril", "qpdfview", "evince", "xdg-open"}
        else None,
    )
    comando, aviso = comando_visor(Path("/tmp/a.pdf"))
    assert comando == ["atril", "/tmp/a.pdf"]
    assert aviso == ""

    # Sin qpdfview cae al respaldo; el archivo va como argumento.
    monkeypatch.setattr(
        verificador.shutil,
        "which",
        lambda nombre: "/usr/bin/evince" if nombre == "evince" else None,
    )
    assert comando_visor(Path("/tmp/a.pdf")) == (["evince", "/tmp/a.pdf"], "")

    # xdg-open nunca se usa, aunque exista.
    monkeypatch.setattr(
        verificador.shutil,
        "which",
        lambda nombre: "/usr/bin/xdg-open" if nombre == "xdg-open" else None,
    )
    comando, aviso = comando_visor(Path("/tmp/a.pdf"))
    assert comando == []
    assert "xdg-open" not in aviso
    assert "No hay visor de PDF" in aviso

    monkeypatch.setattr(verificador.shutil, "which", lambda _nombre: None)
    assert comando_visor(Path("/tmp/a.pdf"))[0] == []


def test_titulo_metadatos_resume_lo_cargado_y_cambia_la_flecha():
    vacio = titulo_metadatos({}, abierto=False)
    assert vacio == "Metadatos de la cátedra ▸ (0/11)"
    cargados = {
        "institucion": "UNSJ",
        "carrera": "Trabajo Social",
        "anio": "2026",
        "equipo": "Prof. Titular: Valeria Ros Segura",
    }
    abierto = titulo_metadatos(cargados, abierto=True)
    assert abierto == (
        "Metadatos de la cátedra ▾ (4/11) · UNSJ · Trabajo Social · 2026"
    )
    assert contar_metadatos(cargados) == (4, 11)
    assert contar_metadatos({"anio": "   "}) == (0, 11)


def test_resumen_metadatos_cae_a_otro_campo_si_faltan_los_tres():
    assert resumen_metadatos({"catedra": "Teoría III"}) == "Teoría III"
    assert resumen_metadatos({"institucion": "UNSJ", "anio": "2026"}) == "UNSJ · 2026"
    assert resumen_metadatos({}) == ""
    assert resumen_metadatos(None) == ""


def test_dos_puntos_tras_unidad_creada_como_nodo_quedan_dentro():
    """Flujo real: N(bloque) → dentro(unidad) → P, P.

    La unidad se creó con «dentro», así que su clase es ``nodo`` y su tipo
    efectivo vive en ``categoria``. Los puntos agregados con P no deben caer
    a la raíz ni quedar sin ubicar.
    """
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque temático"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("punto", 3, "Primer punto"),
        nueva_tarjeta("punto", 4, "Segundo punto"),
    ]
    arbol = armar_arbol(tarjetas)
    bloque = arbol["nodos"][0]
    unidad = bloque["hijos"][0]
    assert [p["tarjeta"]["ident"] for p in unidad["hijos"]] == [3, 4]
    assert arbol["sin_ubicar"] == []
    assert profundidad_tarjetas(arbol)[4] == 2


# ----------------------------------------- «Pertenece a», hermano y herencia
def test_arbol_cita_puede_colgar_de_un_nodo_posterior():
    """La bibliografía llega al final: el padre puede estar más abajo."""
    tarjetas = [
        nueva_tarjeta("cita", 1, "Carballeda, A. (2002).", "específica", padre=2),
        nueva_tarjeta("unidad", 2, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 3, "1.1 Concepto", "punto", padre=2),
    ]
    arbol = armar_arbol(tarjetas)
    assert arbol["citas_generales"] == []
    unidad = arbol["nodos"][0]
    assert [c["texto"] for c in unidad["citas"]] == ["Carballeda, A. (2002)."]
    # La cita se ve un escalón debajo de la unidad aunque esté primera.
    assert profundidad_tarjetas(arbol)[1] == 1
    # El orden visible es el de la lista, no el del árbol.
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3]


def test_arbol_cita_sin_padre_elegido_va_a_general():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("cita", 3, "Obra general", "general", padre=PADRE_GENERAL),
    ]
    arbol = armar_arbol(tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [3]
    assert arbol["nodos"][0]["hijos"][0]["citas"] == []

    # El botón «+ cita» también la deja en la bibliografía general: la usuaria
    # la asigna después con «Pertenece a».
    app = _app_plantilla([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    mostradas: list[dict] = []
    app._pl_mostrar = mostradas.append
    app._pl_agregar("cita")
    nueva = app._pl_tarjetas[-1]
    assert nueva["padre"] == PADRE_GENERAL
    assert armar_arbol(app._pl_tarjetas)["citas_generales"] == [nueva]
    assert mostradas == [nueva]


def test_arbol_separa_citas_de_la_raiz_de_la_bibliografia_general():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("cita", 2, "De todo el documento", "general", padre=PADRE_RAIZ),
        nueva_tarjeta("cita", 3, "Bibliografía general", "general", padre=PADRE_GENERAL),
        nueva_tarjeta("cita", 4, "Huérfana", "general", padre=99),
    ]
    arbol = armar_arbol(tarjetas)
    assert [c["ident"] for c in arbol["citas_raiz"]] == [2]
    assert [c["ident"] for c in arbol["citas_generales"]] == [3, 4]
    # Al guardar, las dos clases son bibliografía del documento (esquema v2).
    verdad = construir_verdad(tarjetas, documento="p.pdf", proyecto="p")
    assert [c["texto"] for c in verdad["citas_generales"]] == [
        "De todo el documento",
        "Bibliografía general",
        "Huérfana",
    ]


def test_arbol_ciclo_de_padres_no_cuelga_de_la_raiz():
    tarjetas = [
        nueva_tarjeta("nodo", 1, "A", "bloque", padre=2),
        nueva_tarjeta("nodo", 2, "B", "bloque", padre=1),
        nueva_tarjeta("unidad", 3, "Unidad I", "unidad"),
    ]
    arbol = armar_arbol(tarjetas)
    assert [n["tarjeta"]["ident"] for n in arbol["nodos"]] == [3]
    assert [t["ident"] for t in arbol["sin_ubicar"]] == [1, 2]
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3]


def test_hermano_crea_mismo_tipo_y_mismo_padre():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("subpunto", 3, "1.1.1 Sub", "subpunto", padre=2),
    ]
    app = _app_plantilla(tarjetas)
    mostradas: list[dict] = []
    app._pl_mostrar = mostradas.append
    app._pl_agregar_hermano(tarjetas[1])
    hermana = app._pl_tarjetas[3]
    assert (hermana["tipo"], hermana["categoria"], hermana["padre"]) == ("punto", "punto", 1)
    # Entra justo después del subárbol del original, no entre él y su hijo.
    assert [t["ident"] for t in app._pl_tarjetas] == [1, 2, 3, 4]
    arbol = armar_arbol(app._pl_tarjetas)
    assert [h["tarjeta"]["ident"] for h in arbol["nodos"][0]["hijos"]] == [2, 4]
    assert mostradas == [hermana]


def test_hermano_de_cita_hereda_la_categoria_de_cita():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("cita", 3, "Obra específica", "específica", padre=2),
    ]
    app = _app_plantilla(tarjetas)
    app._pl_mostrar = lambda _tarjeta: None
    app._pl_agregar_hermano(tarjetas[2])
    hermana = app._pl_tarjetas[3]
    assert (hermana["tipo"], hermana["categoria"], hermana["padre"]) == (
        "cita",
        "específica",
        2,
    )
    assert hermana["pertenece_a"] == []
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["nodos"][0]["hijos"][0]["citas"]] == [3, 4]


def test_hijo_hereda_el_tipo_del_padre_y_sigue_siendo_editable():
    assert tipo_hijo_sugerido("unidad") == "punto"
    assert tipo_hijo_sugerido("punto") == "subpunto"
    assert tipo_hijo_sugerido("subpunto") == "subpunto"
    assert tipo_hijo_sugerido("bloque temático") == "unidad"
    assert tipo_hijo_sugerido("tipo inventado") == "punto"

    app = _app_plantilla([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    app._pl_mostrar = lambda _tarjeta: None
    app._pl_agregar_hijo(app._pl_tarjetas[0])
    hijo = app._pl_tarjetas[1]
    assert (hijo["tipo"], hijo["categoria"], hijo["padre"]) == ("nodo", "punto", 1)
    # El tipo quedó en la tarjeta: el combobox editable puede cambiarlo.
    app._pl_categoria(hijo, "eje")
    assert tipo_efectivo(hijo) == "eje"


def test_mover_una_tarjeta_conserva_su_subarbol():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("subpunto", 3, "1.1.1 Sub", "subpunto", padre=2),
        nueva_tarjeta("punto", 4, "1.2 Punto", "punto", padre=1),
    ]
    nuevo = mover_tarjeta(tarjetas, 2, 1)
    assert [t["ident"] for t in nuevo] == [1, 4, 2, 3]
    arbol = armar_arbol(nuevo)
    unidad = arbol["nodos"][0]
    assert [h["tarjeta"]["ident"] for h in unidad["hijos"]] == [4, 2]
    # El subpunto viajó con su punto: no queda huérfano ni adelante.
    assert unidad["hijos"][1]["hijos"][0]["tarjeta"]["ident"] == 3
    assert [t["ident"] for t in orden_visible(nuevo)] == [1, 4, 2, 3]

    app = _app_plantilla(list(tarjetas))
    mostradas: list[dict] = []
    app._pl_mostrar = mostradas.append
    app._pl_mover(tarjetas[1], 1)
    assert [t["ident"] for t in app._pl_tarjetas] == [1, 4, 2, 3]
    assert mostradas == [tarjetas[1]]


def test_ruta_del_desplegable_distingue_niveles():
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("nodo", 3, "Punto 1", "punto", padre=2),
        nueva_tarjeta("nodo", 4, "Punto 2", "punto", padre=2),
    ]
    opciones = dict(rutas_nodos(tarjetas))
    assert opciones[1] == "B1 — BLOQUE I"
    assert opciones[2] == "B1 · U1 — Unidad 1"
    assert opciones[3] == "B1 · U1 · P1 — Punto 1"
    assert opciones[4] == "B1 · U1 · P2 — Punto 2"
    assert len(set(opciones.values())) == 4


def test_opciones_pertenece_ofrecen_raiz_y_bibliografia_general():
    tarjetas = [nueva_tarjeta("unidad", 1, "Unidad I", "unidad")]
    opciones = opciones_pertenece(tarjetas)
    assert [etiqueta for _valor, etiqueta in opciones][:2] == [
        "raíz",
        "bibliografía general",
    ]
    assert opciones[2] == (1, "U1 — Unidad I")
    assert etiqueta_pertenece(
        nueva_tarjeta("cita", 2, "Obra", "general", padre=1), opciones
    ) == "U1 — Unidad I"
    assert etiqueta_pertenece(
        nueva_tarjeta("cita", 3, "Obra", "general", padre=PADRE_GENERAL), opciones
    ) == "bibliografía general"
    assert etiqueta_pertenece(nueva_tarjeta("cita", 4, "Obra", "general"), opciones) == ""


def test_cita_asignada_conserva_su_lugar_en_la_lista():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra de la Unidad I", "específica", padre=PADRE_GENERAL),
    ]
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3]
    tarjetas[2]["padre"] = 1
    # Asignar pertenencia no reordena la lista ni mueve la tarjeta.
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3]
    assert [t["ident"] for t in tarjetas] == [1, 2, 3]


def test_flujo_bloque_unidad_punto_cita_del_final_asignada_a_la_unidad():
    app = _app_plantilla([])
    mostradas: list[dict] = []
    app._pl_mostrar = mostradas.append
    app.after = lambda _ms, funcion: funcion()

    app._pl_agregar("nodo")
    app._pl_tarjetas[0]["categoria"] = "bloque"
    app._pl_agregar_hijo(app._pl_tarjetas[0])
    assert app._pl_tarjetas[1]["categoria"] == "unidad"
    app._pl_agregar_hijo(app._pl_tarjetas[1])
    assert app._pl_tarjetas[2]["categoria"] == "punto"

    # La cita llega al final del documento, en bibliografía general.
    app._pl_agregar("cita")
    cita = app._pl_tarjetas[3]
    cita["texto"] = "Carballeda, A. (2002). La intervención en lo social."
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [4]

    # La usuaria la asigna a la unidad con «Pertenece a».
    opciones = opciones_pertenece(app._pl_tarjetas)
    valores = {etiqueta: valor for valor, etiqueta in opciones}
    app._pl_pertenece(cita, "B1 · U1", valores)

    arbol = armar_arbol(app._pl_tarjetas)
    bloque = arbol["nodos"][0]
    unidad = bloque["hijos"][0]
    assert [c["ident"] for c in unidad["citas"]] == [4]
    assert arbol["citas_generales"] == []
    assert [t["ident"] for t in orden_visible(app._pl_tarjetas)] == [1, 2, 3, 4]
    assert mostradas[-1] is cita

    verdad = construir_verdad(app._pl_tarjetas, documento="p.pdf", proyecto="p")
    nodo_unidad = verdad["nodos"][0]["hijos"][0]
    assert [c["texto"] for c in nodo_unidad["citas"]] == [cita["texto"]]
    assert verdad["citas_generales"] == []


# ------------------------------------------------- scroll al crear tarjetas
def test_fraccion_scroll_deja_la_tarjeta_a_la_vista():
    # La tarjeta está por debajo del área visible: baja lo justo.
    assert round(fraccion_scroll_para(1000, 200, 800, 50, 0.0), 6) == 0.65
    # La tarjeta quedó arriba: sube hasta mostrarla.
    assert fraccion_scroll_para(1000, 200, 0, 50, 0.5) == 0.0
    # Ya visible: no mueve el scroll.
    assert round(fraccion_scroll_para(1000, 200, 300, 20, 0.3), 6) == 0.3
    # Documento más corto que el canvas: siempre arriba.
    assert fraccion_scroll_para(100, 300, 80, 20, 0.7) == 0.0


def test_scroll_tras_redibujar_conserva_la_posicion_sin_tarjeta_nueva():
    assert scroll_tras_redibujar(0.42, 1000, 300) == 0.42
    assert scroll_tras_redibujar(-1, 1000, 300) == 0.0
    assert scroll_tras_redibujar(3, 1000, 300) == 1.0
    # Con tarjeta nueva abajo, la muestra y no vuelve al tope.
    fraccion = scroll_tras_redibujar(0.1, 1000, 300, 900, 60)
    assert fraccion == fraccion_scroll_para(1000, 300, 900, 60, 0.1)
    assert fraccion > 0.1


class _CanvasFalso:
    """Canvas mínimo para probar la restauración del scroll sin abrir Tk."""

    def __init__(self, alto: int = 300, fraccion: float = 0.4) -> None:
        self.alto = alto
        self.fraccion = fraccion
        self.movimientos: list[float] = []

    def yview(self) -> tuple[float, float]:
        return (self.fraccion, self.fraccion)

    def yview_moveto(self, fraccion: float) -> None:
        self.movimientos.append(fraccion)
        self.fraccion = fraccion

    def winfo_height(self) -> int:
        return self.alto


def test_redibujar_restaura_el_scroll_y_muestra_la_tarjeta_nueva():
    app = _app_plantilla([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    app._pl_canvas = _CanvasFalso()
    app._pl_alto_total = 1000
    app.update_idletasks = lambda: None
    app._pl_frames = {
        1: {"y": 100, "alto": 40},
        2: {"y": 900, "alto": 60},
    }

    # Sin tarjeta nueva: se restaura exactamente la posición previa.
    app._pl_restaurar_scroll(0.42)
    assert app._pl_canvas.movimientos == [0.42]

    # Con la tarjeta nueva abajo: queda cerca del borde superior (12 % del
    # alto visible). Acá se acota al máximo posible porque está al final.
    app._pl_restaurar_scroll(0.42, {"ident": 2})
    assert app._pl_canvas.movimientos[-1] == 0.7
    assert app._pl_canvas.movimientos[-1] > 0.42


def test_validar_tarjetas_avisa_cita_asociada_a_un_nodo_inexistente():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("cita", 2, "Obra", "general", padre=99),
    ]
    errores = validar_tarjetas(tarjetas)
    assert any("no está en el árbol" in error for error in errores)
    # Aun con el aviso, la cita no se pierde: cae en la bibliografía general.
    assert [c["ident"] for c in armar_arbol(tarjetas)["citas_generales"]] == [2]

    tarjetas[1]["padre"] = 1
    assert validar_tarjetas(tarjetas) == []


# ------------------------------- pertenece_a múltiple (varias unidades)
def _tarjetas_dos_unidades() -> list[dict]:
    return [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta(
            "cita", 3, "Obra compartida", "obligatoria", padre=PADRE_GENERAL
        ),
    ]


def test_pertenece_migra_padre_unico_a_lista():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra de U1", "específica", padre=1),
        nueva_tarjeta("cita", 4, "Obra general", "general", padre=PADRE_GENERAL),
    ]
    ids = migrar_pertenece(tarjetas)
    assert ids == {1: "n1", 2: "n2"}
    assert tarjetas[2]["pertenece_a"] == ["n1"]
    assert tarjetas[3]["pertenece_a"] == []
    # Idempotente: no inventa ids nuevos ni cambia las referencias.
    assert migrar_pertenece(tarjetas) == ids
    assert tarjetas[2]["pertenece_a"] == ["n1"]
    assert tarjetas[3]["pertenece_a"] == []


def test_selector_multiple_conserva_seleccion_y_orden():
    tarjetas = _tarjetas_dos_unidades()
    cita = tarjetas[2]
    mapa = ids_nodos(tarjetas)
    id1, id2 = mapa[1], mapa[2]
    assert rutas_por_id(tarjetas) == [
        (id1, "U1 — Unidad I"),
        (id2, "U2 — Unidad II"),
    ]

    seleccion = alternar_pertenece([], id2)
    seleccion = alternar_pertenece(seleccion, id1)
    assert seleccion == [id2, id1]
    # Desmarcar y volver a marcar manda el nodo al final: manda el orden elegido.
    seleccion = alternar_pertenece(seleccion, id2)
    assert seleccion == [id1]
    seleccion = alternar_pertenece(seleccion, id2)
    assert seleccion == [id1, id2]

    asignar_pertenece(tarjetas, cita, seleccion)
    assert referencias_cita(cita) == [id1, id2]
    assert cita["padre"] == 1  # el primer nodo de la lista decide dónde se dibuja
    assert resumen_pertenece(tarjetas, cita) == "U1, U2"

    # Cambiar el orden cambia el nodo dueño, no las referencias.
    asignar_pertenece(tarjetas, cita, [id2, id1])
    assert cita["padre"] == 2
    assert resumen_pertenece(tarjetas, cita) == "U2, U1"

    # Una referencia inexistente se conserva y no mueve la cita.
    asignar_pertenece(tarjetas, cita, ["n99"])
    assert referencias_cita(cita) == ["n99"]
    assert cita["padre"] == PADRE_GENERAL
    assert resumen_pertenece(tarjetas, cita) == "n99"


def test_cita_con_dos_nodos_se_guarda_una_sola_vez():
    tarjetas = _tarjetas_dos_unidades()
    cita = tarjetas[2]
    mapa = ids_nodos(tarjetas)
    asignar_pertenece(tarjetas, cita, [mapa[1], mapa[2]])
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3]

    verdad = construir_verdad(tarjetas, documento="p.pdf", proyecto="p")
    assert [nodo["id"] for nodo in verdad["nodos"]] == ["n1", "n2"]
    # Se guarda una vez, dentro del primer nodo referenciado.
    assert [c["texto"] for c in verdad["nodos"][0]["citas"]] == ["Obra compartida"]
    assert verdad["nodos"][1]["citas"] == []
    assert verdad["nodos"][0]["citas"][0]["pertenece_a"] == ["n1", "n2"]
    assert verdad["citas_generales"] == []

    vueltas, _, _ = tarjetas_desde_verdad(verdad)
    cita_vuelta = next(t for t in vueltas if t["tipo"] == "cita")
    assert cita_vuelta["pertenece_a"] == ["n1", "n2"]
    assert cita_vuelta["padre"] == 1
    assert [t.get("id") for t in vueltas if t["tipo"] != "cita"] == ["n1", "n2"]


def test_ids_nodos_son_estables_unicos_y_sobreviven_al_movimiento():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
    ]
    mapa = ids_nodos(tarjetas)
    assert mapa == {1: "n1", 2: "n2"}
    # Mover la tarjeta de rama no renueva su id.
    tarjetas[1]["padre"] = None
    assert ids_nodos(tarjetas) == mapa
    # Un id repetido se reemplaza por uno libre sin tocar el primero.
    tarjetas[1]["id"] = "n1"
    mapa = ids_nodos(tarjetas)
    assert mapa[1] == "n1"
    assert mapa[2] not in ("", "n1")


def test_desde_verdad_lee_ids_y_pertenece_a_multiples():
    verdad = {
        "esquema": 2,
        "documento": "p.pdf",
        "proyecto": "p",
        "metadatos": {},
        "formato": "unidad",
        "observaciones": "",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "Unidad I",
                "hijos": [],
                "citas": [
                    {
                        "texto": "Obra compartida",
                        "categoria": "obligatoria",
                        "paginas": "",
                        "pertenece_a": ["n2", "n1"],
                    }
                ],
            },
            {"id": "n2", "tipo": "unidad", "titulo": "Unidad II", "hijos": [], "citas": []},
        ],
        "citas_generales": [],
        "provenance": {"fecha": "", "autor": "", "nota": ""},
    }
    tarjetas, _, _ = tarjetas_desde_verdad(verdad)
    nodos = [t for t in tarjetas if t["tipo"] != "cita"]
    assert [t["id"] for t in nodos] == ["n1", "n2"]
    cita = next(t for t in tarjetas if t["tipo"] == "cita")
    assert cita["pertenece_a"] == ["n2", "n1"]
    # La primera referencia manda: la cita se dibuja bajo la Unidad II
    # (ident 3: los idents se renumeran en orden de lectura).
    assert cita["padre"] == 3
    arbol = armar_arbol(tarjetas)
    assert [c["texto"] for c in arbol["nodos"][1]["citas"]] == ["Obra compartida"]
    assert arbol["nodos"][0]["citas"] == []


def test_tio_abre_la_unidad_siguiente_en_el_mismo_bloque():
    """El «tío» de un punto es el hermano de su unidad: abre la U2."""
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("punto", 3, "1.1", padre=2),
        # «tío» del punto 3: hermano de la unidad 2, colgado del bloque.
        nueva_tarjeta("nodo", 4, "Unidad 2", "unidad", padre=1),
    ]
    arbol = armar_arbol(tarjetas)
    bloque = arbol["nodos"][0]
    assert [u["tarjeta"]["titulo"] if "titulo" in u["tarjeta"] else u["tarjeta"].get("texto")
            for u in bloque["hijos"]] == ["Unidad 1", "Unidad 2"]


def test_round_trip_completo_conserva_tipos_jerarquia_citas_y_metadatos():
    """Guardar y volver a cargar no puede cambiar un solo dato de la plantilla."""
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque temático"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("punto", 3, "1.1 Primer punto", padre=2),
        nueva_tarjeta("punto", 4, "1.2 Segundo punto", padre=2),
        nueva_tarjeta("subpunto", 5, "1.2.1 Detalle", padre=4),
        nueva_tarjeta("cita", 6, "Obra de U1 y punto 1.2", "obligatoria", padre=2),
    ]
    ids_nodos(tarjetas)
    id_unidad = next(t["id"] for t in tarjetas if t["ident"] == 2)
    id_punto = next(t["id"] for t in tarjetas if t["ident"] == 4)
    tarjetas[5]["pertenece_a"] = [id_unidad, id_punto]
    metadatos = {"catedra": "Filosofía Social", "anio": "2026"}

    verdad = construir_verdad(
        tarjetas,
        metadatos=metadatos,
        formato="bloque",
        documento="doc.pdf",
        proyecto="doc",
        observaciones="las citas van al final del documento",
    )
    recargadas, meta2, formato2 = tarjetas_desde_verdad(verdad)
    verdad2 = construir_verdad(
        recargadas,
        metadatos=meta2,
        formato=formato2,
        documento="doc.pdf",
        proyecto="doc",
        observaciones=verdad.get("observaciones", ""),
    )
    assert verdad2["nodos"] == verdad["nodos"]
    assert verdad2["metadatos"] == verdad["metadatos"]
    assert verdad2["observaciones"] == verdad["observaciones"]
    def efectivo(tarjeta):
        if tarjeta["tipo"] == "nodo":
            return tarjeta.get("categoria") or ""
        return tarjeta["tipo"]

    assert sorted(efectivo(t) for t in recargadas) == sorted(
        ["bloque temático", "unidad", "punto", "punto", "subpunto", "cita"]
    )
    cita = next(t for t in recargadas if t["tipo"] == "cita")
    assert cita["pertenece_a"] == [id_unidad, id_punto]


# ------------------------- cita pegada al nodo activo y scroll arriba
def _app_activa(tarjetas: list[dict]) -> Verificador:
    """App de plantilla donde `_pl_mostrar` imita el foco real (marca activa)."""
    app = _app_plantilla(tarjetas)
    mostradas: list[dict] = []

    def mostrar(tarjeta: dict) -> None:
        app._pl_activa = tarjeta.get("ident")
        mostradas.append(tarjeta)

    app._pl_mostrar = mostrar
    app.mostradas = mostradas
    return app


def test_clic_marca_activa_y_b_crea_la_cita_sin_asignar():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
    ]
    app = _app_activa(tarjetas)
    app._pl_marcar_activa(tarjetas[1])
    assert app._pl_activa == 2

    app._pl_agregar("cita")
    cita = app._pl_tarjetas[-1]
    # La tarjeta activa no auto-asigna pertenencia.
    assert cita["pertenece_a"] == []
    assert cita["padre"] == PADRE_GENERAL
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [cita["ident"]]
    assert app.mostradas == [cita]
    assert app._pl_activa == cita["ident"]


def test_b_con_cita_activa_no_hereda_su_pertenencia():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra compartida", "obligatoria", padre=1),
    ]
    mapa = ids_nodos(tarjetas)
    asignar_pertenece(tarjetas, tarjetas[2], [mapa[1], mapa[2]])
    app = _app_activa(tarjetas)
    app._pl_marcar_activa(tarjetas[2])

    app._pl_agregar("cita")
    primera = app._pl_tarjetas[-1]
    assert primera["pertenece_a"] == []
    assert primera["padre"] == PADRE_GENERAL
    app._pl_agregar("cita")
    segunda = app._pl_tarjetas[-1]
    assert segunda["pertenece_a"] == []
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["nodos"][0]["citas"]] == [3]
    assert [c["ident"] for c in arbol["citas_generales"]] == [
        primera["ident"],
        segunda["ident"],
    ]


def test_b_sin_activa_va_a_bibliografia_general():
    app = _app_activa([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    app._pl_agregar("cita")
    cita = app._pl_tarjetas[-1]
    assert cita["pertenece_a"] == []
    assert cita["padre"] == PADRE_GENERAL
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [cita["ident"]]


def test_hermano_de_cita_copia_pertenencia_y_categoria():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra compartida", "específica", padre=1),
    ]
    mapa = ids_nodos(tarjetas)
    refs = [mapa[1], mapa[2]]
    asignar_pertenece(tarjetas, tarjetas[2], refs)
    app = _app_activa(tarjetas)

    app._pl_agregar_hermano(tarjetas[2])
    hermana = app._pl_tarjetas[3]
    assert (hermana["tipo"], hermana["categoria"]) == ("cita", "específica")
    assert hermana["pertenece_a"] == refs
    assert hermana["padre"] == 1


def test_hermano_de_cita_de_u2_conserva_u2_y_no_hereda_u1():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra de U2", "específica", padre=2),
    ]
    mapa = ids_nodos(tarjetas)
    refs = [mapa[2]]
    asignar_pertenece(tarjetas, tarjetas[2], refs)
    app = _app_activa(tarjetas)
    app._pl_agregar_hermano(tarjetas[2])
    hermana = app._pl_tarjetas[3]
    assert hermana["pertenece_a"] == [mapa[2]]
    assert hermana["padre"] == 2
    arbol_unidad = armar_arbol(app._pl_tarjetas)["nodos"][1]["citas"]
    assert [c["ident"] for c in arbol_unidad] == [3, 4]


def test_cambio_de_categoria_conserva_la_pertenencia():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
        nueva_tarjeta("cita", 3, "Obra compartida", "obligatoria", padre=1),
    ]
    mapa = ids_nodos(tarjetas)
    refs = [mapa[1], mapa[2]]
    asignar_pertenece(tarjetas, tarjetas[2], refs)
    app = _app_activa(tarjetas)
    # La «prima»: misma unidad, otra categoría, sin tocar la pertenencia.
    app._pl_categoria(tarjetas[2], "ampliatoria")
    assert tarjetas[2]["categoria"] == "ampliatoria"
    assert tarjetas[2]["pertenece_a"] == refs
    assert tarjetas[2]["padre"] == 1


def test_scroll_deja_la_tarjeta_nueva_cerca_del_borde_superior():
    # 1000 px de alto total, 200 visibles: la tarjeta en y=800 queda a 24 px
    # del borde superior (12 % de 200), no al fondo.
    fraccion = fraccion_scroll_para(1000, 200, 800, 50, 0.9, MARGEN_SCROLL_NUEVA)
    assert round(fraccion, 6) == 0.776
    assert round(fraccion * 1000) == 776
    assert (
        scroll_tras_redibujar(0.9, 1000, 200, 800, 50, MARGEN_SCROLL_NUEVA)
        == fraccion
    )
    # Al final del documento la fracción se acota al máximo posible.
    assert (
        round(fraccion_scroll_para(1000, 200, 950, 50, 0.0, MARGEN_SCROLL_NUEVA), 6)
        == 0.8
    )


def test_round_trip_de_citas_creadas_con_b_sigue_intacto():
    tarjetas = [
        nueva_tarjeta("nodo", 1, "BLOQUE I", "bloque"),
        nueva_tarjeta("nodo", 2, "Unidad 1", "unidad", padre=1),
        nueva_tarjeta("nodo", 3, "Unidad 2", "unidad", padre=1),
    ]
    app = _app_activa(tarjetas)
    app._pl_marcar_activa(tarjetas[1])
    app._pl_agregar("cita")
    app._pl_agregar("cita")
    primera, segunda = [t for t in app._pl_tarjetas if t["tipo"] == "cita"]
    primera["texto"] = "Obra A"
    segunda["texto"] = "Obra B"
    mapa = ids_nodos(app._pl_tarjetas)
    # Nacen sin asignar; la usuaria las asigna a la unidad manualmente.
    assert primera["pertenece_a"] == [] and segunda["pertenece_a"] == []
    asignar_pertenece(app._pl_tarjetas, primera, [mapa[2]])
    asignar_pertenece(app._pl_tarjetas, segunda, [mapa[2]])

    verdad = construir_verdad(app._pl_tarjetas, documento="p.pdf", proyecto="p")
    bloque = verdad["nodos"][0]
    assert bloque["id"] == mapa[1]
    assert [n["id"] for n in bloque["hijos"]] == [mapa[2], mapa[3]]
    assert [c["texto"] for c in bloque["hijos"][0]["citas"]] == ["Obra A", "Obra B"]
    assert [c["pertenece_a"] for c in bloque["hijos"][0]["citas"]] == [
        [mapa[2]],
        [mapa[2]],
    ]

    vueltas, _, _ = tarjetas_desde_verdad(verdad)
    citas = [t for t in vueltas if t["tipo"] == "cita"]
    assert [c["texto"] for c in citas] == ["Obra A", "Obra B"]
    assert [c["pertenece_a"] for c in citas] == [[mapa[2]], [mapa[2]]]
    arbol = armar_arbol(vueltas)
    unidad = arbol["nodos"][0]["hijos"][0]
    assert [c["texto"] for c in unidad["citas"]] == ["Obra A", "Obra B"]


def test_fuente_plantilla_prefiere_el_borrador_solo_si_es_mas_nuevo(tmp_path):
    """Un borrador más nuevo que la plantilla es trabajo sin guardar."""
    import os
    import time

    plantilla = tmp_path / "verdad.json"
    borrador = tmp_path / "borrador.json"
    plantilla.write_text("{}", encoding="utf-8")
    assert verificador.fuente_plantilla(plantilla, borrador) == plantilla
    time.sleep(0.02)
    borrador.write_text("{}", encoding="utf-8")
    os.utime(borrador, (plantilla.stat().st_atime + 5, plantilla.stat().st_mtime + 5))
    assert verificador.fuente_plantilla(plantilla, borrador) == borrador
    plantilla.unlink()
    assert verificador.fuente_plantilla(plantilla, borrador) == borrador
    borrador.unlink()
    assert verificador.fuente_plantilla(plantilla, borrador) is None


# ----------------------------------- orden de lista y citas sin pertenencia
def test_cita_sin_padre_ni_pertenencia_va_a_general_y_se_guarda_vacia():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("cita", 3, "Obra sin pertenencia", "obligatoria"),
    ]
    arbol = armar_arbol(tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [3]
    assert arbol["citas_raiz"] == []
    assert arbol["nodos"][0]["hijos"][0]["citas"] == []
    # completar_pertenece no le inventa un nodo por cercanía.
    verificador.completar_pertenece(arbol)
    cita = arbol["citas_generales"][0]
    assert cita["pertenece_a"] == []
    assert cita["padre"] == PADRE_GENERAL
    verdad = construir_verdad(tarjetas, documento="p.pdf", proyecto="p")
    assert verdad["citas_generales"][0]["pertenece_a"] == []
    assert verdad["nodos"][0]["citas"] == []
    assert verdad["nodos"][0]["hijos"][0]["citas"] == []


def test_crear_cita_con_activa_p3_o_u2_no_autoasigna_pertenencia():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("punto", 2, "1.1 Punto", "punto", padre=1),
        nueva_tarjeta("punto", 3, "1.2 Punto", "punto", padre=1),
        nueva_tarjeta("unidad", 4, "Unidad II", "unidad"),
    ]
    app = _app_activa(tarjetas)
    app._pl_marcar_activa(tarjetas[2])
    app._pl_agregar("cita")
    primera = app._pl_tarjetas[-1]
    assert primera["pertenece_a"] == []
    assert primera["padre"] == PADRE_GENERAL
    app._pl_marcar_activa(tarjetas[3])
    app._pl_agregar("cita")
    segunda = app._pl_tarjetas[-1]
    assert segunda["pertenece_a"] == []
    assert segunda["padre"] == PADRE_GENERAL
    arbol = armar_arbol(app._pl_tarjetas)
    assert [c["ident"] for c in arbol["citas_generales"]] == [
        primera["ident"],
        segunda["ident"],
    ]
    assert all(
        not nodo.get("citas")
        for nodo in [arbol["nodos"][0], *arbol["nodos"][0]["hijos"], arbol["nodos"][1]]
    )


def test_asignar_pertenencia_u2_no_toca_otra_cita_de_u1_ni_el_orden():
    tarjetas = [
        nueva_tarjeta("nodo", 1, "Bloque I", "bloque"),
        nueva_tarjeta("nodo", 2, "U1", "unidad", padre=1),
        nueva_tarjeta("cita", 3, "Obra de B1 U1", "obligatoria", padre=2),
        nueva_tarjeta("nodo", 4, "Bloque II", "bloque"),
        nueva_tarjeta("nodo", 5, "U1", "unidad", padre=4),
        nueva_tarjeta("cita", 6, "Obra sin asignar", "obligatoria", padre=PADRE_GENERAL),
    ]
    mapa = ids_nodos(tarjetas)
    asignar_pertenece(tarjetas, tarjetas[2], [mapa[2]])
    asignar_pertenece(tarjetas, tarjetas[5], [mapa[5]])
    assert tarjetas[2]["padre"] == 2
    assert tarjetas[2]["pertenece_a"] == [mapa[2]]
    assert tarjetas[5]["padre"] == 5
    assert tarjetas[5]["pertenece_a"] == [mapa[5]]
    assert [t["ident"] for t in tarjetas] == [1, 2, 3, 4, 5, 6]
    assert [t["ident"] for t in orden_visible(tarjetas)] == [1, 2, 3, 4, 5, 6]

    app = _app_plantilla(tarjetas)
    mostradas: list[dict] = []
    app._pl_mostrar = mostradas.append
    app.after = lambda _ms, funcion: funcion()
    opciones = opciones_pertenece(
        tarjetas, tarjetas[5], rutas_nodos(tarjetas)
    )
    etiqueta_b2 = next(
        etiqueta for valor, etiqueta in opciones if valor == 5
    )
    assert etiqueta_b2.startswith("B2 · U1 —")
    valores = {etiqueta: valor for valor, etiqueta in opciones}
    app._pl_pertenece(tarjetas[5], etiqueta_b2, valores)
    assert tarjetas[5]["padre"] == 5
    assert tarjetas[5]["pertenece_a"] == [mapa[5]]
    assert tarjetas[2]["padre"] == 2
    assert tarjetas[2]["pertenece_a"] == [mapa[2]]
    assert [t["ident"] for t in app._pl_tarjetas] == [1, 2, 3, 4, 5, 6]
    assert [t["ident"] for t in orden_visible(app._pl_tarjetas)] == [1, 2, 3, 4, 5, 6]


def test_round_trip_de_cuatro_plantillas_reales_sin_perdida():
    slugs = (
        "01-filosofia-social-2026-programa",
        "01-humanidades-unlp-introduccion-filosofia-2023",
        "02-humanidades-una-sistema-educativo-2016",
        "02-programa-de-estudia-2026rsa",
    )

    def firma(tarjetas: list[dict]) -> list[tuple]:
        return [
            (
                t.get("tipo"),
                t.get("texto"),
                t.get("categoria"),
                tuple(t.get("pertenece_a") or []),
            )
            for t in tarjetas
        ]

    def lectura(datos: dict) -> list[str]:
        textos: list[str] = []

        def recorrer(nodos: list) -> None:
            for nodo in nodos:
                textos.append((nodo.get("titulo") or "").strip())
                for cita in nodo.get("citas") or []:
                    textos.append((cita.get("texto") or "").strip())
                recorrer(nodo.get("hijos") or [])

        recorrer(datos.get("nodos") or [])
        for cita in datos.get("citas_generales") or []:
            textos.append((cita.get("texto") or "").strip())
        return textos

    for slug in slugs:
        ruta = (
            Path.home()
            / ".fenix-academico"
            / "proyectos"
            / slug
            / "verdad"
            / "verdad.json"
        )
        if not ruta.is_file():
            continue
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        tarjetas, metadatos, formato = tarjetas_desde_verdad(datos)
        assert [t["texto"] for t in tarjetas] == lectura(datos)
        verdad = construir_verdad(
            tarjetas,
            metadatos=metadatos,
            formato=formato,
            documento=datos.get("documento", ""),
            proyecto=datos.get("proyecto", ""),
            observaciones=datos.get("observaciones", ""),
        )
        vueltas, _, _ = tarjetas_desde_verdad(verdad)
        assert firma(vueltas) == firma(tarjetas)


# ------------------------------------------- nota por tarjeta y año de cursada
def test_resumen_nota_es_una_linea_corta():
    assert verificador.resumen_nota("") == ""
    assert verificador.resumen_nota("revisar  contra\nel PDF") == (
        "revisar contra el PDF"
    )
    largo = verificador.resumen_nota("x" * 80)
    assert largo.endswith("…")
    assert len(largo) <= 46


def test_pl_nota_autoguarda_y_borra_sin_tocar_el_resto():
    class _BotonFalso:
        def __init__(self) -> None:
            self.texto = "+ nota"

        def configure(self, **cambios: object) -> None:
            self.texto = str(cambios.get("text", self.texto))

    tarjeta = nueva_tarjeta("cita", 1, "Obra", "general", padre=PADRE_GENERAL)
    app = _app_plantilla([tarjeta])
    boton = _BotonFalso()
    app._pl_nota(tarjeta, _TextoFalso("nota de la cita"), boton)
    assert tarjeta["nota"] == "nota de la cita"
    assert boton.texto == "nota: nota de la cita"
    app._pl_nota(tarjeta, _TextoFalso("   "), boton)
    assert "nota" not in tarjeta
    assert boton.texto == "+ nota"


def test_nota_y_anio_cursada_van_y_vuelven_en_la_plantilla():
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("cita", 2, "Obra", "obligatoria", padre=1),
    ]
    tarjetas[0]["nota"] = "  nota del nodo  "
    tarjetas[1]["nota"] = "nota de la cita"
    verdad = construir_verdad(
        tarjetas,
        metadatos={"anio_cursada": "tercero"},
        documento="p.pdf",
        proyecto="p",
    )
    assert verdad["metadatos"]["anio_cursada"] == "tercero"
    assert verdad["nodos"][0]["nota"] == "nota del nodo"
    assert verdad["nodos"][0]["citas"][0]["nota"] == "nota de la cita"
    vueltas, metadatos, _ = tarjetas_desde_verdad(verdad)
    assert metadatos["anio_cursada"] == "tercero"
    assert vueltas[0]["nota"] == "nota del nodo"
    assert vueltas[1]["nota"] == "nota de la cita"

    # Nota vacía: no se guarda la clave.
    tarjetas[1]["nota"] = "   "
    verdad_vacia_nota = construir_verdad(
        tarjetas, documento="p.pdf", proyecto="p"
    )
    assert "nota" not in verdad_vacia_nota["nodos"][0]["citas"][0]


def test_campos_metadatos_incluyen_anio_cursada_despues_de_anio():
    claves = [clave for clave, _etiqueta in verificador.CAMPOS_METADATOS]
    assert claves.index("anio_cursada") == claves.index("anio") + 1
    assert dict(verificador.CAMPOS_METADATOS)["anio_cursada"] == "año de cursada"


# ------------------------------------------------ disparador de aprendizaje
def test_debe_disparar_aprendizaje_solo_si_cambia_el_proyecto():
    assert verificador.debe_disparar_aprendizaje("p1", "p2") is True
    assert verificador.debe_disparar_aprendizaje("p1", "p1") is False
    assert verificador.debe_disparar_aprendizaje(None, "p1") is False
    assert verificador.debe_disparar_aprendizaje("p1", None) is False


def test_comando_y_lanzar_aprendizaje(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path))
    comando = verificador.comando_aprendizaje("proyecto-x")
    assert comando == [
        sys.executable,
        str(Path(__file__).resolve().parents[1] / "tools" / "aprendizaje.py"),
        "proyecto-x",
    ]
    llamadas: list[tuple] = []

    def popen_falso(*args, **kwargs):
        llamadas.append((args, kwargs))

    monkeypatch.setattr(verificador.subprocess, "Popen", popen_falso)
    assert verificador.lanzar_aprendizaje("sin-plantilla") is False
    assert llamadas == []

    verdad = tmp_path / "proyectos" / "proyecto-x" / "verdad"
    verdad.mkdir(parents=True)
    (verdad / "verdad.json").write_text("{}", encoding="utf-8")
    assert verificador.lanzar_aprendizaje("proyecto-x") is True
    assert len(llamadas) == 1
    assert llamadas[0][0][0] == comando
    assert llamadas[0][1]["start_new_session"] is True


def test_guardar_y_autoguardar_no_disparan_aprendizaje(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    modulo = _ModuloVerdadFalso()
    monkeypatch.setattr(verificador, "cargar_modulo_verdad", lambda: modulo)
    disparos: list[str] = []
    monkeypatch.setattr(
        verificador,
        "lanzar_aprendizaje",
        lambda proyecto: disparos.append(proyecto) or True,
    )
    app = _app_plantilla([nueva_tarjeta("unidad", 1, "Unidad I", "unidad")])
    app._pl_guardar()
    app.documento = tmp_path / "demo.pdf"
    app._pl_autoguardar()
    assert disparos == []


# ------------------------------------------ selector por estado de plantilla


def test_anti_ejemplo_cita_de_portada_con_nota_explicativa():
    """Caso real: una cita que aparece en portada no es bibliografía de estudio."""
    from fenix_engine import verdad as modulo_verdad

    verdad = construir_verdad(
        [],
        documento="programa.pdf",
        metadatos={},
        orden_corpus=[
            {
                "texto": "Cita que aparece en portada",
                "pertenencia": "portada",
                "pagina": 1,
                "nota": "no es bibliografía de estudio de la cátedra",
                "anti": True,
            }
        ],
        anti_ejemplos=[
            {
                "tipo": "cita",
                "texto": "Cita que aparece en portada",
                "nota": "no es bibliografía de estudio de la cátedra",
            }
        ],
    )
    assert verdad["anti_ejemplos"] == [
        {
            "tipo": "cita",
            "texto": "Cita que aparece en portada",
            "nota": "no es bibliografía de estudio de la cátedra",
        }
    ]
    assert verdad["orden_corpus"][0]["anti"] is True
    assert verdad["orden_corpus"][0]["nota"] == (
        "no es bibliografía de estudio de la cátedra"
    )
    assert modulo_verdad.validar(verdad) == []


def test_estado_plantilla_distingue_completa_borrador_y_sin(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    proyecto = tmp_path / "fenix" / "proyectos" / "programa-a"
    verdad = proyecto / "verdad"
    verdad.mkdir(parents=True)

    assert estado_plantilla_en_verdad(verdad) == ESTADO_SIN_PLANTILLA
    (verdad / "borrador.json").write_text("{}", encoding="utf-8")
    assert estado_plantilla_en_verdad(verdad) == ESTADO_BORRADOR
    (verdad / "verdad.json").write_text("{}", encoding="utf-8")
    assert estado_plantilla_en_verdad(verdad) == ESTADO_BORRADOR
    (verdad / "verdad.json").write_text(
        json.dumps({"esquema": 2, "nodos": [{"id": "n1", "titulo": "U1"}]}),
        encoding="utf-8",
    )
    assert estado_plantilla_en_verdad(verdad) == ESTADO_ANTERIOR
    (verdad / "verdad.json").write_text(
        json.dumps(
            {
                "esquema": 2,
                "plantilla_version": 3,
                "nodos": [{"id": "n1", "titulo": "U1"}],
            }
        ),
        encoding="utf-8",
    )
    assert estado_plantilla_en_verdad(verdad) == ESTADO_INCOMPLETA
    (verdad / "verdad.json").write_text(
        json.dumps(
            {
                "esquema": 2,
                "plantilla_version": 3,
                "nodos": [{"id": "n1", "titulo": "U1"}],
                "orden_corpus": [
                    {"texto": "Unidad 1", "pertenencia": "unidad", "pagina": 1}
                ],
                "anti_ejemplos": [],
            }
        ),
        encoding="utf-8",
    )
    assert estado_plantilla_en_verdad(verdad) == ESTADO_COMPLETA
    documento = tmp_path / "programa-a.pdf"
    assert estado_plantilla_documento(documento) == ESTADO_COMPLETA


def test_selector_filtra_sin_plantilla_y_se_actualiza_al_completar(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    documentos = [tmp_path / f"programa-{nombre}.pdf" for nombre in ("a", "b", "c")]
    for documento in documentos:
        documento.write_bytes(b"%PDF")

    carpeta = tmp_path / "fenix" / "proyectos"
    verdad_a = carpeta / "programa-a" / "verdad"
    verdad_a.mkdir(parents=True)
    (verdad_a / "verdad.json").write_text(
        json.dumps(
            {
                "esquema": 2,
                "plantilla_version": 3,
                "nodos": [{"id": "n1", "titulo": "U1"}],
                "orden_corpus": [
                    {"texto": "Unidad 1", "pertenencia": "unidad", "pagina": 1}
                ],
                "anti_ejemplos": [],
            }
        ),
        encoding="utf-8",
    )
    verdad_b = carpeta / "programa-b" / "verdad"
    verdad_b.mkdir(parents=True)
    (verdad_b / "borrador.json").write_text("{}", encoding="utf-8")

    pendientes = programas_para_selector(
        documentos, estado_plantilla_documento, solo_pendientes=True
    )
    visibles = [fila["documento"].name for fila in pendientes if fila["visible"]]
    assert visibles == ["programa-b.pdf", "programa-c.pdf"]
    estados = {fila["documento"].name: fila["estado"] for fila in pendientes}
    assert estados["programa-a.pdf"] == ESTADO_COMPLETA
    assert estados["programa-b.pdf"] == ESTADO_BORRADOR
    assert estados["programa-c.pdf"] == ESTADO_SIN_PLANTILLA

    todos = programas_para_selector(
        documentos, estado_plantilla_documento, solo_pendientes=False
    )
    assert [fila["documento"].name for fila in todos] == [
        "programa-a.pdf",
        "programa-b.pdf",
        "programa-c.pdf",
    ]

    # Al completar la plantilla de c, desaparece del filtro de pendientes.
    verdad_c = carpeta / "programa-c" / "verdad"
    verdad_c.mkdir(parents=True)
    (verdad_c / "verdad.json").write_text(
        json.dumps(
            {
                "esquema": 2,
                "plantilla_version": 3,
                "nodos": [{"id": "n1", "titulo": "U1"}],
                "orden_corpus": [
                    {"texto": "Unidad 1", "pertenencia": "unidad", "pagina": 1}
                ],
                "anti_ejemplos": [],
            }
        ),
        encoding="utf-8",
    )
    despues = programas_para_selector(
        documentos, estado_plantilla_documento, solo_pendientes=True
    )
    visibles = [fila["documento"].name for fila in despues if fila["visible"]]
    assert visibles == ["programa-b.pdf"]


def test_selector_muestra_plantilla_vieja_como_datos_incompletos(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    documento = tmp_path / "vieja.pdf"
    documento.write_bytes(b"%PDF")
    verdad = tmp_path / "fenix" / "proyectos" / "vieja" / "verdad"
    verdad.mkdir(parents=True)
    (verdad / "verdad.json").write_text(
        json.dumps({"esquema": 2, "nodos": [{"id": "n1", "titulo": "U1"}]}),
        encoding="utf-8",
    )
    filas = programas_para_selector(
        [documento], estado_plantilla_documento, solo_pendientes=True
    )
    assert filas[0]["estado"] == ESTADO_ANTERIOR
    assert filas[0]["visible"] is True
    assert filas[0]["etiqueta"] == "VERSIÓN ANTERIOR"


def test_validar_por_humano_firma_ia_y_edicion_pide_revalidar(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    modulo = _ModuloVerdadFalso()
    monkeypatch.setattr(verificador, "cargar_modulo_verdad", lambda: modulo)
    app = _app_plantilla(_tarjetas_ejemplo())
    app._pl_validacion = modulo_verdad.validacion_vacia("ia")
    app._pl_guardar()
    verdad, _ruta = modulo.guardados[-1]
    assert verdad["validacion"]["origen"] == "ia"
    assert verdad["validacion"]["validado_por_humano"] is False
    assert modulo_verdad.plantilla_apta_para_produccion(verdad) is False

    monkeypatch.setattr(
        verificador.messagebox, "askyesno", lambda *_a, **_k: True
    )
    app._pl_validar_humano()
    verdad, _ruta = modulo.guardados[-1]
    assert verdad["validacion"]["origen"] == "ia"
    assert verdad["validacion"]["validado_por_humano"] is True
    assert verdad["validacion"]["fecha_validacion"]
    assert verdad["validacion"]["validado_por"] == "humano_ui"
    assert modulo_verdad.validacion_esta_firmada(verdad) is True
    assert modulo_verdad.plantilla_apta_para_produccion(verdad) is True
    assert "validada" in app.var_plantilla_estado.get()

    # Si se edita después de validar, la firma vieja no sirve.
    app._pl_tarjetas[0]["texto"] = "Unidad I editada"
    app._pl_guardar()
    verdad, _ruta = modulo.guardados[-1]
    assert verdad["validacion"]["validado_por_humano"] is False
    assert verdad["validacion"]["firma"] is None
    assert verdad["validacion"]["requiere_revalidacion"] is True
    assert modulo_verdad.validacion_esta_firmada(verdad) is False
    assert modulo_verdad.plantilla_apta_para_produccion(verdad) is False
    assert "revalidación" in app.var_plantilla_estado.get()


# ------------------------------ inserción incremental de tarjetas en Plantilla
class _FrameFalso:
    def __init__(self) -> None:
        self.config = {}

    def configure(self, **kwargs) -> None:
        self.config.update(kwargs)


class _WidgetFalso:
    def __init__(self) -> None:
        self.config = {}

    def configure(self, **kwargs) -> None:
        self.config.update(kwargs)

    def focus_set(self) -> None:
        return None

    def see(self, _posicion: str) -> None:
        return None


class _VarFalsa:
    def __init__(self, valor: str = "") -> None:
        self.valor = valor

    def set(self, valor: str) -> None:
        self.valor = valor

    def get(self) -> str:
        return self.valor


class _CanvasIncremental:
    def __init__(self) -> None:
        self.fraccion = 0.0
        self.movimientos: list[float] = []

    def yview(self) -> tuple[float, float]:
        return (self.fraccion, self.fraccion)

    def yview_moveto(self, fraccion: float) -> None:
        self.movimientos.append(fraccion)
        self.fraccion = fraccion

    def winfo_height(self) -> int:
        return 300


def test_mostrar_tarjeta_nueva_no_recrea_frames_existentes(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("cita", 2, "Obra A", "obligatoria", padre=1),
        nueva_tarjeta("unidad", 3, "Unidad II", "unidad"),
    ]
    app = _app_plantilla(tarjetas)
    app._pl_canvas = _CanvasIncremental()
    app._pl_revisor_activo = False
    app._pl_activa = 3
    app.var_pl_conteo = _VarFalsa()
    frames = {}
    for ident, orden, tarjeta in ((1, 1, tarjetas[0]), (2, 2, tarjetas[1]), (3, 3, tarjetas[2])):
        frame = _FrameFalso()
        titulo = _WidgetFalso()
        titulo.configure(
            text=titulo_tarjeta_plantilla(
                orden, tarjeta, ident, set(), dict(rutas_nodos(tarjetas))
            )
        )
        frames[ident] = {
            "frame": frame,
            "item": ident,
            "editor": _WidgetFalso(),
            "titulo_label": titulo,
            "boton_pertenece": _WidgetFalso() if ident == 2 else None,
            "selector_padre": _WidgetFalso() if ident != 2 else None,
            "variable_padre": _VarFalsa("raíz") if ident != 2 else None,
        }
    app._pl_frames = frames
    app._pl_orden = [1, 2, 3]
    app._pl_prof = {1: 0, 2: 1, 3: 0}
    existentes = {ident: datos["frame"] for ident, datos in frames.items()}
    creadas: list[int] = []

    def crear(canvas, orden, tarjeta, sin_ubicar, rutas=None, etiquetas_id=None, revisor=False):
        ident = tarjeta["ident"]
        creadas.append(ident)
        datos = frames.get(ident)
        if datos is None:
            frames[ident] = {
                "frame": _FrameFalso(),
                "item": ident,
                "editor": _WidgetFalso(),
                "titulo_label": _WidgetFalso(),
                "boton_pertenece": _WidgetFalso() if tarjeta.get("tipo") == "cita" else None,
                "selector_padre": _WidgetFalso() if tarjeta.get("tipo") != "cita" else None,
                "variable_padre": _VarFalsa("raíz") if tarjeta.get("tipo") != "cita" else None,
            }
            frames[ident]["frame"].config["creada"] = True

    app._pl_crear_tarjeta = crear
    app._enlazar_rueda_canvas = lambda *_a, **_k: None
    app._pl_contar = lambda: None
    app._pl_reubicar = lambda: None
    app._pl_restaurar_scroll = lambda *_a, **_k: None
    app._pl_redibujar = lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("redibujo completo"))

    # Insertar una cita en el medio (después de la tarjeta 1): sólo se crea la
    # nueva; los frames existentes son los mismos objetos y se actualizan sus
    # números de orden/rutas.
    nueva = nueva_tarjeta("cita", 4, "Obra B", "general", padre=1)
    app._pl_tarjetas.insert(1, nueva)
    app._pl_mostrar(nueva)
    assert creadas == [4]
    assert all(frames[ident]["frame"] is existentes[ident] for ident in (1, 2, 3))
    assert frames[1]["titulo_label"].config["text"] == "1 · unidad · unidad"
    assert frames[2]["titulo_label"].config["text"] == "3 · cita"
    assert frames[3]["titulo_label"].config["text"] == "4 · unidad · unidad"
    assert frames[4]["frame"].config.get("creada") is True
    assert app._pl_orden == [1, 4, 2, 3]
    assert frames[1]["frame"].config["highlightbackground"] == verificador.BORDER
    assert frames[2]["frame"].config["highlightbackground"] == verificador.BORDER


def test_mostrar_tarjeta_nueva_cae_a_redibujar_si_falta_un_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    tarjetas = [
        nueva_tarjeta("unidad", 1, "Unidad I", "unidad"),
        nueva_tarjeta("unidad", 2, "Unidad II", "unidad"),
    ]
    app = _app_plantilla(tarjetas)
    app._pl_canvas = _CanvasIncremental()
    app._pl_revisor_activo = False
    app._pl_activa = 1
    app._pl_orden = [1, 2]
    app._pl_prof = {1: 0, 2: 0}
    app._pl_frames = {1: {"frame": _FrameFalso(), "item": 1}}
    llamadas = []
    app._pl_redibujar = lambda enfocar=None: llamadas.append(enfocar)
    nueva = nueva_tarjeta("unidad", 3, "Unidad III", "unidad")
    tarjetas.append(nueva)
    app._pl_mostrar(nueva)
    assert llamadas == [nueva]


# ------------------------- formato del corpus y anti-ejemplos (plantilla)
def test_normalizar_orden_corpus_y_anti_ejemplos():
    assert normalizar_orden_corpus(
        [
            "  Portada ",
            "",
            {
                "texto": "Unidad I",
                "nivel": "Sección",
                "pertenencia": "unidad",
                "pagina": "3",
                "nota": "  empieza en la pág. 3  ",
                "anti": True,
            },
            {"texto": "Introducción", "pertenencia": "subtítulo", "pagina": ""},
        ]
    ) == [
        {"texto": "Portada", "pertenencia": "", "pagina": ""},
        {
            "texto": "Unidad I",
            "pertenencia": "unidad",
            "pagina": 3,
            "nivel": "seccion",
            "nota": "empieza en la pág. 3",
            "anti": True,
        },
        {"texto": "Introducción", "pertenencia": "subtítulo", "pagina": ""},
    ]
    assert normalizar_orden_corpus("no-lista") == []
    assert normalizar_anti_ejemplos(
        [
            {
                "tipo": "cita",
                "texto": "  Esto es una nota narrativa  ",
                "nota": "  lo aclara el docente  ",
            },
            {"tipo": "", "texto": "sin tipo"},
            {"tipo": "unidad", "texto": "   "},
            "texto suelto",
        ]
    ) == [
        {
            "tipo": "cita",
            "texto": "Esto es una nota narrativa",
            "nota": "lo aclara el docente",
        },
        {"tipo": "otro", "texto": "sin tipo"},
        {"tipo": "otro", "texto": "texto suelto"},
    ]


def test_construir_y_recargar_verdad_con_corpus_y_anti(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    verdad = construir_verdad(
        _tarjetas_ejemplo(),
        documento="programa.pdf",
        proyecto="demo",
        base=modulo_verdad.verdad_vacia("programa.pdf", "demo"),
        orden_corpus=[
            {
                "texto": "Portada",
                "pertenencia": "portada",
                "pagina": 1,
                "nota": "observación adjunta",
                "anti": True,
            },
            {"texto": "Unidad I", "pertenencia": "unidad", "pagina": "4"},
        ],
        anti_ejemplos=[
            {
                "tipo": "unidad",
                "texto": "Explicación narrativa que no es unidad",
                "nota": "aclaración humana",
            },
            {"tipo": "cita", "texto": "Dos citas pegadas que parecen una sola"},
        ],
    )
    assert modulo_verdad.validar(verdad) == []
    assert verdad["orden_corpus"] == [
        {
            "texto": "Portada",
            "pertenencia": "portada",
            "pagina": 1,
            "nota": "observación adjunta",
            "anti": True,
        },
        {"texto": "Unidad I", "pertenencia": "unidad", "pagina": 4},
    ]
    assert verdad["anti_ejemplos"][0]["tipo"] == "unidad"
    assert verdad["anti_ejemplos"][0]["nota"] == "aclaración humana"
    ruta = tmp_path / "verdad.json"
    modulo_verdad.guardar(verdad, ruta)
    vuelta = modulo_verdad.cargar(ruta)
    assert vuelta["orden_corpus"] == verdad["orden_corpus"]
    assert vuelta["anti_ejemplos"] == verdad["anti_ejemplos"]


def test_validar_rechaza_corpus_o_anti_mal_tipados(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    from fenix_engine import verdad as modulo_verdad

    verdad = modulo_verdad.verdad_vacia("programa.pdf", "demo")
    verdad["orden_corpus"] = [
        "ok",
        3,
        {"texto": "U", "pertenencia": "unidad", "pagina": 1, "nota": 5},
        {"texto": "V", "pertenencia": "unidad", "pagina": 2, "anti": "sí"},
        {"texto": "W", "pertenencia": "unidad", "nivel": 3},
    ]
    verdad["anti_ejemplos"] = [{"tipo": "cita", "texto": 7, "nota": []}]
    errores = modulo_verdad.validar(verdad)
    assert any("orden_corpus[1]" in e for e in errores)
    assert any("orden_corpus[2].nota" in e for e in errores)
    assert any("orden_corpus[3].anti" in e for e in errores)
    assert any("orden_corpus[4].nivel" in e for e in errores)
    assert any("anti_ejemplos[0].texto" in e for e in errores)
    assert any("anti_ejemplos[0].nota" in e for e in errores)


def test_enfoque_formato_tapa_tarjetas_y_restaura_layout():
    class WidgetFalso:
        def __init__(self):
            self.llamadas = []

        def pack(self, **opciones):
            self.llamadas.append(("pack", opciones))

        def pack_forget(self):
            self.llamadas.append(("forget", {}))

    app = Verificador.__new__(Verificador)
    widgets = {}
    for nombre in (
        "_pl_cabecera_meta",
        "_pl_marco_metadatos",
        "_pl_cabecera_observaciones",
        "_pl_marco_observaciones",
        "_pl_barra_revisor",
        "_pl_cabecera_tarjetas",
        "_pl_caja_tarjetas",
        "_pl_aviso",
        "_pl_cabecera_orden_corpus",
        "_pl_cabecera_anti",
        "_pl_marco_orden_corpus",
        "_pl_marco_anti",
    ):
        widget = WidgetFalso()
        widgets[nombre] = widget
        setattr(app, nombre, widget)
    app._pl_enfoque_activo = False
    app._pl_geometria_antes_enfoque = ""
    app._pl_orden_corpus_abierto = True
    app._pl_anti_abierto = False
    app._pl_metadatos_abierto = False
    app._pl_observaciones_abierto = False
    geometrias = []
    app.geometry = lambda valor: geometrias.append(valor)

    app._pl_actualizar_enfoque_corpus()
    assert app._pl_enfoque_activo is True
    assert geometrias == [], "no debe cambiar el tamaño de la ventana"
    assert ("forget", {}) in widgets["_pl_caja_tarjetas"].llamadas
    assert any(
        llamada[0] == "pack" and llamada[1].get("expand") is True
        for llamada in widgets["_pl_marco_orden_corpus"].llamadas
    )

    # Cambiar a Anti mantiene el enfoque sin volver a tocar la ventana.
    app._pl_orden_corpus_abierto = False
    app._pl_anti_abierto = True
    app._pl_actualizar_enfoque_corpus()
    assert app._pl_enfoque_activo is True
    assert geometrias == []
    assert any(
        llamada[0] == "pack" and llamada[1].get("expand") is True
        for llamada in widgets["_pl_marco_anti"].llamadas
    )

    # Cerrar restaura tarjetas y el layout del panel.
    app._pl_anti_abierto = False
    app._pl_actualizar_enfoque_corpus()
    assert app._pl_enfoque_activo is False
    assert geometrias == []
    assert any(
        llamada[0] == "pack" and llamada[1].get("expand") is True
        for llamada in widgets["_pl_caja_tarjetas"].llamadas
    )


def test_modo_estructura_tarjetas_usa_niveles_y_vuelve_a_contenido():
    app = Verificador.__new__(Verificador)
    app._pl_modo_tarjetas = "contenido"
    app._pl_orden_corpus_abierto = False
    app._pl_anti_abierto = False
    app._pl_orden_corpus_entradas = []
    app._pl_anti_entradas = []
    llamadas = []
    app._pl_actualizar_botones_modo_tarjetas = lambda: llamadas.append("botones")
    app._pl_actualizar_enfoque_corpus = lambda: llamadas.append("enfoque")
    app._pl_actualizar_titulos_corpus = lambda: llamadas.append("titulos")
    app.after = lambda _ms, _fn: None
    agregadas = []
    app._pl_orden_corpus_agregar = lambda **kwargs: agregadas.append(kwargs)

    app._pl_cambiar_modo_tarjetas("estructura")
    assert app._pl_modo_tarjetas == "estructura"
    assert app._pl_orden_corpus_abierto is True
    assert app._pl_anti_abierto is False
    assert agregadas == [{"enfocar": False}]
    assert llamadas.count("enfoque") == 1

    app._pl_cambiar_modo_tarjetas("contenido")
    assert app._pl_modo_tarjetas == "contenido"
    assert app._pl_orden_corpus_abierto is False
    assert app._pl_anti_abierto is False
    assert llamadas.count("enfoque") == 2
    assert titulo_tarjetas_estructura(4) == (
        "Tarjetas estructurales · orden del documento (4)"
    )


def test_cada_nivel_estructural_tiene_color_propio_y_distinto():
    from fenix_engine.verdad import NIVELES_ESTRUCTURALES

    colores = {
        clave: color_nivel_estructural(clave) for clave, _ in NIVELES_ESTRUCTURALES
    }
    fondos = [color[0] for color in colores.values()]
    bordes = [color[1] for color in colores.values()]
    assert len(set(fondos)) == len(NIVELES_ESTRUCTURALES) == 15
    assert len(set(bordes)) == len(NIVELES_ESTRUCTURALES) == 15
    assert len(set(colores.values())) == 15
    assert color_nivel_estructural("BLOQUE DE TEXTO NARRATIVO") == colores[
        "bloque_texto_narrativo"
    ]
    assert color_nivel_estructural("SECCIÓN") == colores["seccion"]
    assert color_nivel_estructural("") == color_nivel_estructural("nivel raro")
    assert color_nivel_estructural("seccion")[2] == "#ffffff"


def test_construir_verdad_unificada_deriva_estructura_contenido_anti_notas():
    from fenix_engine import verdad as modulo_verdad

    tarjetas = [
        nueva_tarjeta(
            "estructura", 1, "CONTENIDO", "", categoria_estructura="contenido"
        ),
        nueva_tarjeta(
            "estructura",
            2,
            "OBJETIVOS",
            "",
            categoria_estructura="objetivos específicos",
        ),
        nueva_tarjeta(
            "unidad",
            3,
            "Unidad 1",
            "unidad",
            categoria_estructura="TÍTULO",
        ),
        nueva_tarjeta(
            "punto",
            4,
            "1.1 Tema",
            "punto",
            padre=3,
            categoria_estructura="SUBTÍTULO",
        ),
        nueva_tarjeta("cita", 5, "AUTOR (2020). Obra.", "obligatoria"),
    ]
    tarjetas[3]["anti"] = True
    tarjetas[3]["anti_tipo"] = "cita"
    verdad = construir_verdad(
        tarjetas,
        documento="programa.pdf",
        proyecto="demo",
        notas=[
            {
                "que_vi": "La cita está cortada",
                "motivo": "La línea siguiente continúa la misma cita",
                "contenido_demandado": "Cita completa",
                "referencia": {"tarjeta_id": "t5", "texto": "AUTOR"},
            },
            {"id": "vacia", "que_vi": "   "},
        ],
        tarjetas_ui=tarjetas,
    )
    assert modulo_verdad.validar(verdad) == []
    assert verdad["plantilla_version"] == modulo_verdad.PLANTILLA_VERSION == 3
    assert [item["texto"] for item in verdad["orden_corpus"]] == [
        "CONTENIDO",
        "OBJETIVOS",
        "Unidad 1",
        "1.1 Tema",
    ]
    estructura = {item["texto"]: item for item in verdad["orden_corpus"]}
    assert estructura["CONTENIDO"]["categoria_estructura"] == "contenido"
    assert estructura["Unidad 1"]["categoria_estructura"] == "TÍTULO"
    assert estructura["Unidad 1"]["categoria_contenido"] == "unidad"
    assert estructura["1.1 Tema"]["padre_id"] == "n3"
    assert estructura["1.1 Tema"]["profundidad"] == 1
    assert verdad["nodos"][0]["titulo"] == "Unidad 1"
    assert verdad["nodos"][0]["categoria_estructura"] == "TÍTULO"
    assert verdad["nodos"][0]["hijos"][0]["categoria_estructura"] == "SUBTÍTULO"
    assert verdad["anti_ejemplos"] == [{"tipo": "cita", "texto": "1.1 Tema"}]
    assert len(verdad["notas"]) == 1
    assert verdad["notas"][0]["que_vi"] == "La cita está cortada"
    assert verdad["notas"][0]["contenido_demandado"] == "Cita completa"
    assert len(verdad["tarjetas_ui"]) == 5


def test_notas_globales_validar_y_guardar_roundtrip(tmp_path):
    from fenix_engine import verdad as modulo_verdad

    verdad = modulo_verdad.verdad_vacia("programa.pdf", "demo")
    verdad["notas"] = [
        {
            "id": "nota-1",
            "que_vi": "La cita actual está cortada",
            "motivo": "La siguiente línea es continuación",
            "contenido_demandado": "AUTOR (2020). Obra completa.",
            "respuesta_humana": "Confirmado: unir las dos líneas.",
            "tipo": "corte_pagina",
            "referencia": {"tarjeta_id": "n3", "pagina": 2},
        }
    ]
    assert modulo_verdad.validar(verdad) == []
    ruta = tmp_path / "verdad.json"
    modulo_verdad.guardar(verdad, ruta)
    vuelta = modulo_verdad.cargar(ruta)
    assert vuelta["notas"] == verdad["notas"]
    assert vuelta["notas"][0]["respuesta_humana"] == (
        "Confirmado: unir las dos líneas."
    )
    assert vuelta["notas"][0]["tipo"] == "corte_pagina"
    assert vuelta["plantilla_version"] == 3

    rota = dict(verdad)
    rota["notas"] = [{"que_vi": 5, "referencia": {"pagina": []}}]
    errores = modulo_verdad.validar(rota)
    assert any("notas[0].que_vi" in e for e in errores)
    assert any("notas[0].referencia.pagina" in e for e in errores)


def test_punto_narrativo_usa_bloque_texto_narrativo_no_subtitulo():
    from fenix_engine import verdad as modulo_verdad

    tarjetas = [
        nueva_tarjeta(
            "unidad", 1, "Unidad 1", "unidad", categoria_estructura="TÍTULO"
        ),
        nueva_tarjeta(
            "punto",
            2,
            "Texto narrativo completo de la unidad.",
            "punto",
            padre=1,
            categoria_estructura="BLOQUE DE TEXTO NARRATIVO",
        ),
    ]
    verdad = construir_verdad(
        tarjetas, documento="programa.pdf", proyecto="demo", tarjetas_ui=tarjetas
    )
    assert modulo_verdad.validar(verdad) == []
    item = next(
        linea
        for linea in verdad["orden_corpus"]
        if linea["texto"].startswith("Texto")
    )
    assert item["categoria_estructura"] == "BLOQUE DE TEXTO NARRATIVO"
    assert item["nivel"] == "bloque_texto_narrativo"
    assert item["categoria_contenido"] == "punto"


def test_marcar_revisada_guarda_check_sin_cambiar_texto():
    tarjeta = nueva_tarjeta("unidad", 1, "Unidad I", "unidad")
    app = Verificador.__new__(Verificador)
    app._pl_tarjetas = [tarjeta]
    app._pl_frames = {}
    app._pl_activa = None
    app.var_pl_conteo = _VarFalsa()
    app._pl_contar = lambda: None
    app._pl_avisar = lambda *_a, **_k: None
    app._pl_marcar_revisada(tarjeta, True)
    assert tarjeta["revisada"] is True
    assert tarjeta["texto"] == "Unidad I"
    app._pl_marcar_revisada(tarjeta, False)
    assert "revisada" not in tarjeta


def test_unificar_tarjetas_ui_migra_plantilla_vieja_sin_duplicar(tmp_path):
    datos = {
        "esquema": 2,
        "documento": "viejo.pdf",
        "observaciones": "Observación vieja del sistema",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "Unidad 1",
                "nota": "nota inline vieja",
                "hijos": [],
                "citas": [],
            }
        ],
        "citas_generales": [],
        "orden_corpus": [
            {
                "texto": "Unidad 1",
                "pertenencia": "unidad",
                "pagina": 1,
                "nota": "nota de orden vieja",
            },
            {
                "texto": "FUNDAMENTOS",
                "pertenencia": "fundamentos",
                "pagina": 1,
            },
        ],
        "anti_ejemplos": [
            {"tipo": "unidad", "texto": "Unidad 1", "nota": "no es unidad"}
        ],
        "notas": [],
    }
    # Construir por la misma vía que verdad.cargar: canoniza el árbol.
    import json

    from fenix_engine.verdad import cargar

    ruta = tmp_path / "verdad_migracion_test.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    datos_cargados = cargar(ruta)
    tarjetas_base, _metadatos, _formato = tarjetas_desde_verdad(datos_cargados)
    tarjetas, notas = unificar_tarjetas_ui(datos_cargados, tarjetas_base)

    unidades = [t for t in tarjetas if t.get("tipo") == "unidad"]
    assert len(unidades) == 1
    assert unidades[0]["categoria_estructura"] == "unidad"
    assert unidades[0]["anti"] is True
    assert unidades[0]["anti_tipo"] == "unidad"
    assert "nota" not in unidades[0]
    estructuras = [t for t in tarjetas if t.get("tipo") == "estructura"]
    assert [t["texto"] for t in estructuras] == ["FUNDAMENTOS"]
    motivos = {nota["que_vi"] for nota in notas}
    assert motivos == {
        "nota inline vieja",
        "nota de orden vieja",
        "no es unidad",
        "Observación vieja del sistema",
    }
