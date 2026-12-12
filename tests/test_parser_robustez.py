"""Defectos cerrados del parser: falsos verdes, densidad, numerales y roles."""

import json

from fenix_engine.parse import (
    Cita,
    Punto,
    Unidad,
    _reconciliar,
    es_numeral_romano,
    evaluar_calidad,
    inicia_entrada_bibliografia,
    parsear,
    parsear_proyecto,
)


def _unidad(numero: int, puntos: int) -> Unidad:
    unidad = Unidad(numero=numero, titulo=f"Unidad {numero}", etiqueta=f"UNIDAD {numero}", pagina=1)
    unidad.puntos = [
        Punto(f"{numero}.{i}", "Tema", 1, "Tema") for i in range(1, puntos + 1)
    ]
    return unidad


# --- 1. falsos verdes --------------------------------------------------------


def test_pdf_de_dos_paginas_sin_cuerpo_es_fallido():
    """Dos páginas con membrete suelto no alcanzan para inventar una unidad."""
    paginas = [
        {"pagina": 1, "texto": "UNIVERSIDAD NACIONAL\nFACULTAD DE CIENCIAS\nAÑO 2026\n"},
        {"pagina": 2, "texto": "PÁGINA EN BLANCO\nSIN CONTENIDO\n"},
    ]
    r = parsear(paginas, "F01")
    assert r["unidades"] == []
    assert r["calidad"]["nivel"] == "fallido"
    assert "sin_unidades" in r["calidad"]["motivos"]


def test_pdf_vacio_es_fallido():
    r = parsear([{"pagina": 1, "texto": ""}], "F01")
    assert r["unidades"] == []
    assert r["calidad"]["nivel"] == "fallido"
    assert r["calidad"]["motivos"] == ["sin_unidades"]


def test_una_sola_unidad_sin_numerar_es_dudoso_no_ok():
    """Con cuerpo real, la unidad implícita se conserva pero nunca da `ok`."""
    texto = "\n".join(
        [
            "1.1 Concepto y alcance de la materia.",
            "1.2 Marco normativo aplicable.",
            "1.3 Metodología de trabajo.",
            "El programa desarrolla los contenidos mínimos de la asignatura.",
            "La propuesta articula teoría y práctica en el aula.",
            "Se espera que el estudiante reconozca los conceptos centrales.",
            "La evaluación combina trabajos prácticos y un examen final.",
            "Las clases son teórico-prácticas y requieren lectura previa.",
            "El equipo docente acompaña el proceso de aprendizaje.",
            "Los materiales están disponibles en el aula virtual.",
            "La bibliografía se informa en el espacio de la cátedra.",
            "Se promueve la participación y el debate en clase.",
            "La planificación puede ajustarse según el calendario académico.",
            "Las consultas se atienden en los horarios publicados.",
            "La asistencia se registra en cada encuentro.",
            "El trabajo final integra los contenidos del programa.",
        ]
    )
    r = parsear([{"pagina": 1, "texto": texto}], "F01")
    assert len(r["unidades"]) == 1
    assert r["unidades"][0]["implicita"] is True
    assert r["calidad"]["nivel"] == "dudoso"
    assert "unidad_implicita" in r["calidad"]["motivos"]


# --- 2. densidad de unidades ------------------------------------------------


def test_sobre_division_usa_ratio_medido_en_corpus():
    # 7 unidades en 9 páginas = 0.778: el documento sano más denso del corpus.
    sano = [_unidad(i, 2) for i in range(1, 8)]
    r = evaluar_calidad(sano, [], [], 200, paginas=9)
    assert "sobre_division" not in r["motivos"]
    # 12 unidades en 10 páginas = 1.2: documento partido.
    partido = [_unidad(i, 2) for i in range(1, 13)]
    r = evaluar_calidad(partido, [], [], 200, paginas=10)
    assert "sobre_division" in r["motivos"]


def test_sobre_division_con_paginas_desconocidas_usa_piso_absoluto():
    ocho = [_unidad(i, 2) for i in range(1, 9)]
    assert "sobre_division" in evaluar_calidad(ocho, [], [], 200, paginas=0)["motivos"]
    seis = [_unidad(i, 2) for i in range(1, 7)]
    assert "sobre_division" not in evaluar_calidad(seis, [], [], 200, paginas=0)["motivos"]


# --- 3. numerales romanos ----------------------------------------------------


def test_numerales_romanos_validos():
    for token in ("I", "IV", "IX", "XIV", "XXI", "XXVI", "XXXIX", "MIX"):
        assert es_numeral_romano(token), token


def test_numerales_romanos_invalidos():
    for token in ("IIII", "IC", "IL", "VX", "ABC", "XXVIX", ""):
        assert not es_numeral_romano(token), token


def test_apellido_que_es_numeral_romano_no_se_descarta():
    """«DIX, Robert» abre una entrada: la coma manda sobre la forma numeral."""
    assert inicia_entrada_bibliografia(
        "DIX, Robert. Delito y orden social. Buenos Aires: Siglo XXI, 2016."
    )
    assert inicia_entrada_bibliografia("LIV, Ana. Derecho penal. Madrid: Tecnos, 2019.")
    # Un rótulo de sección en numeral sigue sin ser entrada.
    assert not inicia_entrada_bibliografia("XVI. CONTENIDOS")


# --- 4. fuente rectora por contenido ----------------------------------------


def _programa() -> list[dict]:
    return [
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


def _anexo_sin_estructura() -> list[dict]:
    return [
        {"pagina": 1, "texto": "PORTADA DEL EXPEDIENTE\nAÑO 2026\n"},
        {"pagina": 2, "texto": "FOJA ÚNICA\nSIN PROGRAMA\n"},
    ]


def _proyecto(tmp_path, fuentes, meta):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "extracted.json").write_text(
        json.dumps({"fuentes": fuentes}, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "proyecto.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8"
    )
    return tmp_path


def test_rectora_se_elige_por_calidad_no_por_nombre(tmp_path):
    ruta = _proyecto(
        tmp_path,
        [
            {"id": "F01", "archivo": "programa.pdf", "texto": _anexo_sin_estructura()},
            {"id": "F02", "archivo": "anexo.pdf", "texto": _programa()},
        ],
        {"id": "demo"},
    )
    r = parsear_proyecto(ruta)
    assert r["fuente_rectora"] == "F02"
    assert r["calidad"]["nivel"] == "ok"
    assert len(r["unidades"]) == 2


def test_rol_explicito_de_proyecto_manda_sobre_la_calidad(tmp_path):
    ruta = _proyecto(
        tmp_path,
        [
            {"id": "F01", "archivo": "programa.pdf", "texto": _anexo_sin_estructura()},
            {"id": "F02", "archivo": "anexo.pdf", "texto": _programa()},
        ],
        {"id": "demo", "roles": {"programa.pdf": "programa"}},
    )
    r = parsear_proyecto(ruta)
    assert r["fuente_rectora"] == "F01"


# --- 6. afinidad normalizada -------------------------------------------------


def test_afinidad_queda_en_rango_unitario_con_apellido_presente():
    unidad = Unidad(
        numero=1, titulo="García y el derecho civil", etiqueta="UNIDAD 1", pagina=1
    )
    unidad.puntos = [
        Punto("1.1", "Derecho civil", 1, "Derecho civil", ["García", "derecho civil"])
    ]
    cita = Cita(
        id="CIT-1",
        fuente_id="F01",
        pagina=1,
        unidad=1,
        punto=None,
        cruda="García, Ana (2020). Derecho civil.",
        autores=["García, Ana"],
        titulo="Derecho civil",
        anio=2020,
        paginas=(None, None),
        alcance="unidad",
    )
    _reconciliar([unidad], [cita])
    assert 0.0 <= cita.afinidad <= 1.0
    assert cita.afinidad == round(cita.afinidad, 3)
    assert cita.punto_sugerido == "1.1"
