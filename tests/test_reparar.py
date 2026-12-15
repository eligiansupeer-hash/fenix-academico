"""Reparador: restricciones duras, propuestas y aplicación de las seguras."""

from __future__ import annotations

import copy

from fenix_engine.reparar import aplicar_seguras, verificar


def _punto(codigo, *, pagina=1, indice=0, titulo="", cuerpo=""):
    return {
        "codigo": codigo,
        "titulo": titulo,
        "pagina": pagina,
        "indice": indice,
        "cuerpo": cuerpo,
    }


def _unidad(numero, *, pagina=1, indice=0, titulo="", cuerpo="", puntos=None):
    return {
        "numero": numero,
        "titulo": titulo,
        "etiqueta": f"UNIDAD {numero}",
        "pagina": pagina,
        "indice": indice,
        "cuerpo": cuerpo,
        "puntos": puntos or [],
    }


def _estructura(unidades=None, citas=None, descartado=None, preambulo=None):
    estructura = {
        "unidades": unidades or [],
        "puntos": [],
        "citas": citas or [],
        "descartado": descartado or [],
        "preambulo": preambulo or [],
    }
    for unidad in estructura["unidades"]:
        estructura["puntos"].extend(unidad["puntos"])
    return estructura


def test_estructura_limpia_no_tiene_hallazgos():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                titulo="UNO",
                puntos=[
                    _punto("1.1", indice=1, titulo="Uno uno"),
                    _punto("1.2", indice=2, titulo="Uno dos"),
                ],
            ),
            _unidad(
                2,
                pagina=2,
                indice=3,
                titulo="DOS",
                puntos=[_punto("2.1", pagina=2, indice=4)],
            ),
        ],
        citas=[
            {
                "texto": "Autor, Nombre (2000). Obra completa. Editorial.",
                "pagina": 2,
                "indice": 5,
                "alcance_mapeo": "punto",
            }
        ],
    )
    assert verificar(estructura, []) == []


def test_salto_de_numeracion_de_unidades():
    estructura = _estructura(
        [
            _unidad(1, indice=0),
            _unidad(2, indice=1),
            _unidad(4, indice=2),
        ]
    )
    hallazgos = verificar(estructura, [])
    saltos = [h for h in hallazgos if h["restriccion"] == "numeracion_salto"]
    assert len(saltos) == 1
    assert saltos[0]["severidad"] == "media"
    assert saltos[0]["evidencia"]["faltantes"] == [3]
    assert saltos[0]["indice"] == 2


def test_numeracion_regresiva_de_unidades():
    estructura = _estructura([_unidad(4, indice=0), _unidad(2, indice=1)])
    hallazgos = verificar(estructura, [])
    regresivas = [h for h in hallazgos if h["restriccion"] == "numeracion_regresiva"]
    assert len(regresivas) == 1
    assert regresivas[0]["severidad"] == "alta"


def test_duplicado_de_codigo_de_punto():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                puntos=[
                    _punto("1.1", indice=1, titulo="Primero", cuerpo="Texto A."),
                    _punto("1.1", indice=2, titulo="Repetido", cuerpo="Texto B."),
                ],
            )
        ]
    )
    hallazgos = verificar(estructura, [])
    duplicados = [h for h in hallazgos if h["restriccion"] == "numeracion_duplicada"]
    assert len(duplicados) == 1
    assert duplicados[0]["severidad"] == "alta"
    assert duplicados[0]["evidencia"]["codigo"] == "1.1"


def test_salto_de_codigo_de_punto():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                puntos=[_punto("1.1", indice=1), _punto("1.3", indice=2)],
            )
        ]
    )
    saltos = [h for h in verificar(estructura, []) if h["restriccion"] == "numeracion_salto"]
    assert len(saltos) == 1
    assert saltos[0]["evidencia"]["faltantes"] == [2]


def test_cobertura_rota_detectada():
    linea = "Una línea de contenido que no quedó en ningún cuerpo de la estructura."
    estructura = _estructura([_unidad(1, indice=0, titulo="UNO")])
    hallazgos = verificar(estructura, [{"texto": linea, "pagina": 3, "indice": 7}])
    cobertura = [h for h in hallazgos if h["restriccion"] == "cobertura"]
    assert len(cobertura) == 1
    assert cobertura[0]["severidad"] == "alta"
    assert cobertura[0]["pagina"] == 3
    assert cobertura[0]["indice"] == 7
    assert linea in cobertura[0]["texto"]


def test_cobertura_reporta_linea_corta_con_contenido_pero_ignora_mobiliario():
    estructura = _estructura(
        [_unidad(1, indice=0, titulo="UNO", cuerpo="Texto conservado en el cuerpo de la unidad.")]
    )
    hallazgos = verificar(
        estructura,
        [
            "A",
            "---",
            {"texto": "Texto conservado en el cuerpo de la unidad.", "pagina": 1, "indice": 1},
        ],
    )
    cobertura = [h for h in hallazgos if h["restriccion"] == "cobertura"]
    assert len(cobertura) == 1
    assert cobertura[0]["texto"] == "A"


def test_cobertura_acepta_titulo_sin_prefijo_estructural():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                titulo="Concepto de intervención social",
                puntos=[_punto("1.1", indice=1, titulo="Concepto de intervención social")],
            )
        ]
    )
    lineas = [{"texto": "1.1 Concepto de intervención social", "pagina": 1, "indice": 1}]
    hallazgos = verificar(estructura, lineas)
    assert [h for h in hallazgos if h["restriccion"] == "cobertura"] == []


def test_cobertura_ignora_pie_de_pagina_y_separadores():
    estructura = _estructura([_unidad(1, indice=0, titulo="UNO")])
    lineas = [
        {"texto": "________________________________________", "pagina": 1, "indice": 0},
        {"texto": "Firma Profesor/a", "pagina": 1, "indice": 1},
    ]
    assert verificar(estructura, lineas) == []


def test_duplicado_exacto_es_seguro_y_se_aplica():
    repetida = "Esta línea del cuerpo aparece dos veces exactamente igual."
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                puntos=[_punto("1.1", indice=1, cuerpo=f"{repetida}\n{repetida}")],
            )
        ]
    )
    hallazgos = verificar(estructura, [])
    duplicados = [h for h in hallazgos if h["restriccion"] == "duplicado_exacto"]
    assert len(duplicados) == 1
    assert duplicados[0]["reparacion"]["segura"] is True
    assert duplicados[0]["reparacion"]["accion"] == "quitar_duplicado_exacto"

    nueva, aplicadas = aplicar_seguras(estructura, hallazgos)
    cuerpo = nueva["unidades"][0]["puntos"][0]["cuerpo"]
    assert cuerpo == repetida
    assert len(aplicadas) == 1
    assert aplicadas[0]["accion"] == "quitar_duplicado_exacto"
    # la entrada original no se toca
    assert estructura["unidades"][0]["puntos"][0]["cuerpo"] == f"{repetida}\n{repetida}"


def test_reparacion_que_descarta_texto_no_es_segura():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                puntos=[
                    _punto("1.1", indice=1, cuerpo="Texto que quedaría si se fusiona."),
                    _punto("1.1", indice=2, cuerpo="Texto que se perdería al fusionar."),
                ],
            )
        ]
    )
    hallazgos = verificar(estructura, [])
    duplicados = [h for h in hallazgos if h["restriccion"] == "numeracion_duplicada"]
    assert duplicados and duplicados[0]["reparacion"]["segura"] is False
    assert all(h["reparacion"]["segura"] is False for h in hallazgos)

    nueva, aplicadas = aplicar_seguras(estructura, hallazgos)
    assert aplicadas == []
    assert nueva == estructura


def test_accion_segura_desconocida_no_se_aplica():
    estructura = _estructura([_unidad(1, indice=0, cuerpo="Texto que no se puede perder.")])
    hallazgo = {
        "restriccion": "inventada",
        "severidad": "baja",
        "indice": None,
        "pagina": None,
        "texto": "Texto que no se puede perder.",
        "evidencia": {},
        "reparacion": {"accion": "descartar_texto", "segura": True},
    }
    nueva, aplicadas = aplicar_seguras(estructura, [hallazgo])
    assert aplicadas == []
    assert nueva == estructura


def test_mover_sin_destino_valido_no_se_aplica():
    estructura = _estructura(
        [_unidad(1, indice=0)],
        descartado=[{"indice": 0, "pagina": 1, "texto": "Texto del preámbulo.", "motivo": "x"}],
    )
    hallazgo = {
        "restriccion": "preambulo_movible",
        "severidad": "baja",
        "indice": 0,
        "pagina": 1,
        "texto": "Texto del preámbulo.",
        "evidencia": {},
        "reparacion": {
            "accion": "mover_a_cuerpo",
            "segura": True,
            "texto": "Texto del preámbulo.",
            "origen": {"lista": "descartado", "indice": 0},
            "destino": {"tipo": "unidad", "numero": 99},
        },
    }
    nueva, aplicadas = aplicar_seguras(estructura, [hallazgo])
    assert aplicadas == []
    assert nueva["descartado"]


def test_monotonia_de_puntos():
    estructura = _estructura(
        [
            _unidad(
                1,
                indice=0,
                puntos=[
                    _punto("1.1", indice=5, pagina=2),
                    _punto("1.2", indice=3, pagina=1),
                ],
            )
        ]
    )
    hallazgos = verificar(estructura, [])
    monotonia = [h for h in hallazgos if h["restriccion"] == "monotonia_puntos"]
    assert len(monotonia) == 1
    assert monotonia[0]["severidad"] == "alta"


def test_monotonia_de_unidades():
    estructura = _estructura(
        [_unidad(1, indice=4, pagina=2), _unidad(2, indice=1, pagina=1)]
    )
    monotonia = [
        h for h in verificar(estructura, []) if h["restriccion"] == "monotonia_unidades"
    ]
    assert len(monotonia) == 1


def test_bibliografia_que_termina_en_conector():
    estructura = _estructura(
        [
            _unidad(1, indice=0),
        ],
        citas=[
            {
                "texto": "Rozas Pagaza, Margarita (2001). Una perspectiva teórico de",
                "pagina": 4,
                "indice": 9,
                "alcance_mapeo": "unidad",
            }
        ],
    )
    hallazgos = verificar(estructura, [])
    conectores = [h for h in hallazgos if h["restriccion"] == "bibliografia_conector"]
    assert len(conectores) == 1
    assert conectores[0]["severidad"] == "media"


def test_cita_sin_alcance_declarado():
    estructura = _estructura(
        [_unidad(1, indice=0)],
        citas=[
            {"texto": "Autor (2000). Obra. Editorial.", "pagina": 1, "indice": 2},
            {
                "texto": "Otro (2001). Otra obra. Editorial.",
                "pagina": 1,
                "indice": 3,
                "alcance_mapeo": "punto",
            },
        ],
    )
    hallazgos = verificar(estructura, [])
    alcance = [h for h in hallazgos if h["restriccion"] == "alcance_cita"]
    assert len(alcance) == 1
    assert alcance[0]["indice"] == 2


def test_preambulo_se_mueve_al_cuerpo_como_reparacion_segura():
    estructura = _estructura(
        [_unidad(1, indice=3, cuerpo="")],
        preambulo=[
            {
                "indice": 0,
                "pagina": 1,
                "texto": "Texto de apertura del programa.",
                "motivo": "prosa_sin_unidad",
            }
        ],
    )
    hallazgos = verificar(estructura, [])
    movibles = [h for h in hallazgos if h["restriccion"] == "preambulo_movible"]
    assert len(movibles) == 1
    assert movibles[0]["reparacion"]["segura"] is True

    nueva, aplicadas = aplicar_seguras(estructura, hallazgos)
    assert nueva["preambulo"] == []
    assert nueva["unidades"][0]["cuerpo"] == "Texto de apertura del programa."
    assert len(aplicadas) == 1
    assert estructura["preambulo"]


def test_aplicar_seguras_no_muta_la_entrada():
    estructura = _estructura(
        [_unidad(1, indice=0, cuerpo="A\nA")],
    )
    antes = copy.deepcopy(estructura)
    hallazgos = verificar(estructura, [])
    aplicar_seguras(estructura, hallazgos)
    assert estructura == antes


def test_determinismo_de_hallazgos():
    estructura = _estructura(
        [
            _unidad(1, indice=0, puntos=[_punto("1.1", indice=1)]),
            _unidad(3, indice=2, puntos=[_punto("3.1", indice=3), _punto("3.1", indice=4)]),
        ],
        citas=[
            {"texto": "Autor (2000). Obra que termina en conector y", "pagina": 1, "indice": 5}
        ],
        descartado=[{"indice": 6, "pagina": 1, "texto": "Ruido.", "motivo": "ruido"}],
    )
    lineas = ["Línea perdida con contenido suficiente para contar."]
    primero = verificar(estructura, lineas)
    lineas = ["Línea perdida con contenido suficiente para contar."]
    segundo = verificar(copy.deepcopy(estructura), lineas)
    assert primero == segundo


def test_hallazgo_tiene_las_claves_del_contrato():
    estructura = _estructura([_unidad(1, indice=0), _unidad(3, indice=1)])
    hallazgos = verificar(estructura, [])
    assert hallazgos
    for hallazgo in hallazgos:
        assert set(hallazgo) == {
            "restriccion",
            "severidad",
            "indice",
            "pagina",
            "texto",
            "evidencia",
            "reparacion",
        }
        assert hallazgo["severidad"] in {"alta", "media", "baja"}
        assert isinstance(hallazgo["reparacion"], dict)
        assert "accion" in hallazgo["reparacion"]
        assert "segura" in hallazgo["reparacion"]


def test_esquema_de_parse_es_tolerado():
    estructura = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "UNO",
                "etiqueta": "UNIDAD I",
                "pagina": 1,
                "cuerpo": "",
                "puntos": [
                    {
                        "codigo": "1.1",
                        "titulo": "Concepto",
                        "pagina": 1,
                        "contenido": "",
                        "subpuntos": [],
                    }
                ],
            }
        ],
        "citas": [
            {
                "cruda": "Autor, Nombre (2000). Obra completa. Editorial.",
                "pagina": 1,
                "alcance_mapeo": "punto",
            }
        ],
        "descartado": [],
    }
    assert verificar(estructura, []) == []
