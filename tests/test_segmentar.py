"""Segmentación de un PDF que contiene varios programas de cátedra."""

from fenix_engine.segmentar import segmentar

MULTI = [
    {
        "pagina": 1,
        "texto": (
            "DISEÑO CURRICULAR\n"
            "PRIMER AÑO\n"
            "SALUD PÚBLICA\n"
            "Carga Horaria: 64 horas.\n"
            "Contenidos mínimos.\n"
            "BIOLOGÍA HUMANA\n"
            "Carga Horaria: 128 horas.\n"
            "Contenidos mínimos.\n"
        ),
    },
    {
        "pagina": 2,
        "texto": (
            "FARMACOLOGÍA EN ENFERMERÍA\n"
            "Carga Horaria: 96 horas.\n"
            "Contenidos mínimos.\n"
            "OBJETIVOS\n"
            "Que el alumno logre comprender.\n"
        ),
    },
]

UNICO = [
    {
        "pagina": 1,
        "texto": (
            "UNIVERSIDAD NACIONAL\n"
            "PROGRAMA ANALÍTICO\n"
            "UNIDAD 1. PROPIEDADES\n"
            "1.1. Definición de fluido.\n"
        ),
    }
]


def test_segmenta_tres_asignaturas():
    segmentos = segmentar(MULTI)
    assert len(segmentos) == 3
    assert [s["asignatura"] for s in segmentos] == [
        "SALUD PÚBLICA",
        "BIOLOGÍA HUMANA",
        "FARMACOLOGÍA EN ENFERMERÍA",
    ]
    assert all(s["paginas"] for s in segmentos)


def test_no_segmenta_un_programa_unico():
    assert segmentar(UNICO) == []


def test_ignora_encabezados_que_no_son_asignatura():
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "ORGANIZACIÓN CURRICULAR ESPECÍFICA\n"
                "Carga Horaria: 100 horas.\n"
                "CONTENIDOS\n"
                "Carga Horaria: 10 horas.\n"
                "SALUD PÚBLICA\n"
                "Carga Horaria: 64 horas.\n"
                "BIOLOGÍA HUMANA\n"
                "Carga Horaria: 128 horas.\n"
                "FARMACOLOGÍA\n"
                "Carga Horaria: 96 horas.\n"
            ),
        }
    ]
    nombres = [s["asignatura"] for s in segmentar(paginas)]
    assert "ORGANIZACIÓN CURRICULAR ESPECÍFICA" not in nombres
    assert "CONTENIDOS" not in nombres
    assert nombres == ["SALUD PÚBLICA", "BIOLOGÍA HUMANA", "FARMACOLOGÍA"]
