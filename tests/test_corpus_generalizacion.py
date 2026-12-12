"""Primera prueba de generalización: cuatro portadas reales fuera de UNSJ/UNLP.

El texto es el de los documentos del corpus (18 a 21), copiado tal como lo
devuelve la ingesta.  Lo que se verifica es la forma del dato, no una lista de
instituciones: ninguna universidad, facultad ni materia está en el código.
"""

import pytest
from fenix_engine.parse import parsear


def _paginas(*textos: str) -> list[dict]:
    return [
        {"pagina": numero, "texto": texto}
        for numero, texto in enumerate(textos, start=1)
    ]


# 18-arquitectura-uncuyo.pdf — la "P" de "P1-" y el rótulo "Profesor Titular"
# se pegaban al nombre; "Universidad Nacional de Cuyo" está en la portada.
ARQUITECTURA_UNCUYO = (
    "Centro Universitario (M5502KFA), Ciudad, Mendoza. Casilla de Correos 405. "
    "República Argentina.\n"
    "Tel. +54-261-4494002. Fax. +54-261-4380120. Sitio web: http://fing.uncu.edu.ar\n"
    "Página 1 de 11\n"
    " 2018\n"
    "FUNDAMENTOS\n"
    "No es posible plantear un estudio histórico sin establecer un hilo conductor.\n"
    "Facultad de Ingeniería - Universidad Nacional de Cuyo\n"
    "P1- PROGRAMA DE ASIGNATURA\n"
    " Asignatura:\n"
    " Historia de la Arquitectura II\n"
    " Profesor Titular:\n"
    "Dra. Arq. Cristina L. Arranz\n"
    "Carrera:\n"
    "Arquitectura\n"
    " Año: 2018\n"
    "Semestre: I y II\n"
)

# 19-letras-unc.pdf — la facultad arrastraba el rótulo siguiente ("Escuela de
# Letras"); el programa no declara año.
LETRAS_UNC = (
    "1\n"
    "Universidad Nacional de Córdoba\n"
    "Facultad de Filosofía y Humanidades\n"
    "Escuela de Letras\n"
    "Programa de:\n"
    "GRAMÁTICA I\n"
    "Carreras: Prof. y Lic. en Letras Modernas- Tecnicatura en\n"
    "Corrección Literaria\n"
    "Escuela: Letras Modernas\n"
    "Planes: 2002\n"
    "Semestre: Segundo\n"
    "Carga Horaria: 92\n"
    "Hs. Semanales: 6\n"
)

# 20-pedagogia-uncomahue.pdf — "Universidad Nacional DEL Comahue" no matcheaba;
# "PROGRAMA DE CÁTEDRA" (página 2) se tomaba como si CÁTEDRA fuera la materia.
PEDAGOGIA_UNCOMAHUE_P1 = (
    "FACULTAD DE CIENCIAS DE LA EDUCACIÓN\n"
    "UNIVERSIDAD NACIONAL DEL COMAHUE\n"
    "Facultad de Ciencias de la Educación - UNIVERSIDAD NACIONAL DEL COMAHUE"
    "                           Página 1 de 13\n"
    "PEDAGOGÍA\n"
    "- Modalidad Presencial y Semipresencial -\n"
    "AREA: Fundamentos Pedagógicos de la Educación\n"
    "ORIENTACIÓN: Pedagógica\n"
    "DEPARTAMENTO: Política Educacional\n"
    "CARRERAS: Profesorado y Licenciatura en Ciencias de la Educación\n"
    "AÑO DE LA CARRERA: 2º\n"
    "Primer Cuatrimestre - AÑO 2017\n"
    "PROFESORA RESPONSABLE DEL DICTADO: Dra. Soledad Roldan\n"
    "AUXILIAR DE CÁTEDRA: Dra. Luciana Machado\n"
    "FUNDAMENTACIÓN\n"
)
PEDAGOGIA_UNCOMAHUE_P2 = (
    "PROGRAMA DE CÁTEDRA\n"
    "Pedagogía - Profesorado y Licenciatura en Ciencias de la Educación - Año 2017\n"
    "Facultad de Ciencias de la Educación - UNIVERSIDAD NACIONAL DEL COMAHUE"
    "                          Página 2 de 13\n"
)

# 21-veterinaria-unicen.pdf — la portada solo escribe la sigla UNCPBA; la
# facultad aparece una sola vez, en una página posterior.  La asignatura traía
# el año y el cuatrimestre pegados.
VETERINARIA_UNICEN_P1 = (
    "PLANIFICACIÓN ANUAL de ASIGNATURA\n"
    "Año 2023\n"
    "MEDICINA VETERINARIA - PROYECTO FORMATIVO\n"
    "ASIGNATURA: Alimentos y Alimentación / 5to año (1er cuatrimestre)\n"
    "Equipo Docente\n"
    "Carga horaria total: 70\n"
    "Modalidad: no promocional\n"
    "SISTEMA INSTITUCIONAL DE EDUCACIÓN A DISTANCIA (SIED) UNCPBA\n"
)
VETERINARIA_UNICEN_P2 = (
    "El curso dispone de un aula virtual en el Campus Virtual de la Facultad de "
    "Ciencias\n"
    "Veterinarias: http://campusfcv.vet.unicen.edu.ar/moodle donde se encuentra "
    "todo el\n"
    "material didáctico escrito y audiovisual.\n"
)


def test_18_arquitectura_uncuyo_corta_codigo_de_pagina_y_rotulo():
    m = parsear(_paginas(ARQUITECTURA_UNCUYO), "F01")["metadatos"]

    assert m["universidad"] == "Universidad Nacional de Cuyo"
    assert m["facultad"] == "Facultad de Ingeniería"
    assert m["asignatura"] == "Historia de la Arquitectura II"
    assert m["anio_documento"] == "2018"


def test_19_letras_unc_no_pega_escuela_y_no_inventa_anio():
    m = parsear(_paginas(LETRAS_UNC), "F01")["metadatos"]

    assert m["universidad"] == "Universidad Nacional de Córdoba"
    assert m["facultad"] == "Facultad de Filosofía y Humanidades"
    assert m["asignatura"] == "GRAMÁTICA I"
    assert m["anio_documento"] is None


def test_20_pedagogia_uncomahue_acepta_del_y_no_toma_catedra():
    m = parsear(
        _paginas(PEDAGOGIA_UNCOMAHUE_P1, PEDAGOGIA_UNCOMAHUE_P2), "F01"
    )["metadatos"]

    assert m["universidad"] == "UNIVERSIDAD NACIONAL DEL COMAHUE"
    assert m["facultad"] == "Facultad de Ciencias de la Educación"
    assert m["asignatura"] == "Pedagogía"
    assert m["anio_documento"] == "2017"


def test_21_veterinaria_unicen_sigla_tal_cual_y_asignatura_sin_anio():
    m = parsear(
        _paginas(VETERINARIA_UNICEN_P1, VETERINARIA_UNICEN_P2), "F01"
    )["metadatos"]

    assert m["universidad"] == "UNCPBA"
    assert m["facultad"] == "Facultad de Ciencias Veterinarias"
    assert m["asignatura"] == "Alimentos y Alimentación"
    assert m["anio_documento"] == "2023"


def test_la_sigla_no_se_expande_a_un_nombre_inventado():
    m = parsear(_paginas(VETERINARIA_UNICEN_P1), "F01")["metadatos"]

    assert m["universidad"] == "UNCPBA"
    assert "Centro" not in m["universidad"]
    assert "Buenos Aires" not in m["universidad"]
    assert "Universidad" not in m["universidad"]


@pytest.mark.parametrize("rotulo", ["CÁTEDRA", "MATERIA", "ASIGNATURA", "PROGRAMA"])
def test_un_rotulo_solo_no_es_la_asignatura(rotulo):
    m = parsear(
        _paginas(f"PROGRAMA DE {rotulo}\nAÑO 2017\n"), "F01"
    )["metadatos"]

    assert m["asignatura"] is None
