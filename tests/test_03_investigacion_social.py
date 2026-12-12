"""Reglas del programa Investigación Social I (UNSJ), con su texto real.

Cada test reproduce una línea del documento auditado y fija la regla que
corrige el defecto: secciones/objetivos que no son puntos, títulos de unidad
que no se consumen como punto, entradas de bibliografía numeradas que se
conservan separadas y líneas de continuación que no se cortan.
"""

from fenix_engine.parse import parsear


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _puntos(r: dict) -> list[dict]:
    return [p for u in r["unidades"] for p in u["puntos"]]


def test_entrada_numerada_conserva_numero_y_se_separa_de_la_siguiente():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        "2.1. Samaja, J. (2004). Epistemología y Metodología: elementos para una "
        "teoría de la investigación científica. Buenos Aires, Argentina. EUDEBA. "
        "Pp. 215-219.\n"
        "2.2. Muro, A.; Padró, S.; Grillo, M.; Bocelli, N.; De la Vega, C. y Giugni, A. "
        "(1999). La cocina de la investigación. San Juan, Argentina. Pp. 7-18.\n"
    )
    citas = r["citas"]
    assert len(citas) == 2
    assert citas[0]["numero_entrada"] == "2.1"
    assert citas[1]["numero_entrada"] == "2.2"
    assert "Pp. 215-219." in citas[0]["cruda"]
    assert "Pp. 7-18." in citas[1]["cruda"]
    assert "Muro" not in citas[0]["cruda"]


def test_bloque_de_objetivos_no_genera_punto():
    r = _p(
        "UNIDAD I - Aspectos fundacionales\n"
        "2.1. OBJETIVOS ESPECÍFICOS DE LA ASIGNATURA\n"
        "● \n"
        "Distinguir y vincular los componentes del proceso de investigación: objeto, "
        "método y condiciones de realización.\n"
        "● Relacionar la investigación social empírica con la práctica profesional.\n"
        "Objetivos específicos de la unidad:\n"
        "● Diferenciar las distintas perspectivas vigentes en la investigación social.\n"
        "Contenidos Temáticos:\n"
        "1.1. El debate empirismo/racionalismo como antecedente histórico.\n"
    )
    titulos = [p["titulo"] for p in _puntos(r)]
    assert len(titulos) == 1
    assert titulos[0].startswith("El debate empirismo/racionalismo")
    assert not any("Objetivos" in t for t in titulos)
    assert not any("Distinguir y vincular" in t for t in titulos)


def test_titulo_de_unidad_no_es_el_punto_2_1():
    r = _p(
        "UNIDAD I - Aspectos fundacionales\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. El debate empirismo/racionalismo como antecedente histórico.\n"
        "2.1. El proceso de la investigación social cuantitativa: fases y momentos.\n"
        "UNIDAD II - La investigación como proceso y la noción de diseño de investigación\n"
    )
    unidad_2 = next(u for u in r["unidades"] if u["numero"] == 2)
    assert unidad_2["titulo"].startswith("La investigación como proceso")
    assert [p["codigo"] for p in unidad_2["puntos"]] == ["2.1"]
    assert unidad_2["puntos"][0]["titulo"].startswith("El proceso de la investigación")
    assert all(
        p["titulo"].strip() != unidad_2["titulo"].strip()
        for p in unidad_2["puntos"]
    )


def test_entrada_bibliografica_no_es_punto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        "5.1. Abritta, G. (2003). Noción y Estructura del dato. (inédito). Pp. 1-10.\n"
    )
    assert not any(p["titulo"].startswith("5.1") for p in _puntos(r))
    assert any(c["cruda"].startswith("5.1. Abritta") for c in r["citas"])


def test_editorial_ypaginas_continuan_la_cita_y_no_forman_cola():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        "Cohen, N. y Gómez Rojas, G. (2019), Metodología de la investigación, "
        "¿para qué?.\n"
        "Editorial Teseo, C.A.B.A, Argentina. Pp. 139-148.\n"
    )
    cohen = [c for c in r["citas"] if "Cohen" in c["cruda"]]
    assert len(cohen) == 1
    assert cohen[0]["paginas"] == [139, 148]
    assert cohen[0]["cruda"].endswith("Pp. 139-148.")
    assert not any(c["cruda"].startswith("Editorial Teseo") for c in r["citas"])


def test_dos_rangos_del_mismo_libro_son_dos_citas_distintas():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        "Cohen, N. y Gómez Rojas, G. (2019), Metodología de la investigación, "
        "¿para qué?.\n"
        "Editorial Teseo, C.A.B.A, Argentina. Pp. 139-148.\n"
        "4.1. López-Roldán, P. y Fachelli, S. (2016). Metodología de la Investigación "
        "Social Cuantitativa. Cataluña. pp. 17-23.\n"
        "4.2. Cohen, N. y Gómez Rojas, G. (2019) Metodología de la investigación, "
        "¿para qué? Pp. 181-197.\n"
    )
    cohen = [c for c in r["citas"] if "Cohen" in c["cruda"]]
    assert len(cohen) == 2
    assert sorted(c["paginas"] for c in cohen) == [[139, 148], [181, 197]]
    assert len({c["id"] for c in cohen}) == 2


def test_prosa_administrativa_no_es_cita():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "BIBLIOGRAFÍA DE LECTURA OBLIGATORIA:\n"
        "6.1. Elichiribehety, S. (2012). El Informe Social. Pp. 458-468.\n"
        "4. INSERCIÓN DE LA ASIGNATURA Y COORDINACIÓN ACADÉMICA CON\n"
        "OTRAS ASIGNATURAS DE LA MALLA CURRICULAR:\n"
        "Investigación Social I es parte del bloque de asignaturas de tercer año, "
        "de acuerdo al plan de estudio 2003.\n"
    )
    assert not any("OTRAS ASIGNATURAS" in c["cruda"] for c in r["citas"])


def test_pie_editorial_espana_continua_la_cita_de_corbetta():
    """p5: la línea `España:…` pertenece a Corbetta, con sus dos rangos."""
    r = _p(
        "UNIDAD 1. DATOS\n"
        "BIBLIOGRAFÍA\n"
        "Corbetta, P. (2007). Metodología y técnicas de investigación social. "
        "Edición revisada.\n"
        "España: McGraw-Hill/ Interamericana. Pp. 7-20; 23-28.\n"
    )
    corbetta = [c for c in r["citas"] if "Corbetta" in c["cruda"]]
    assert len(corbetta) == 1
    assert "España: McGraw-Hill/ Interamericana. Pp. 7-20; 23-28." in corbetta[0]["cruda"]
    assert corbetta[0]["paginas"] == [7, 20]


def test_rotulo_bibliografia_no_es_pie_editorial():
    """`Bibliografía:` es un rótulo de lista, no la continuación de la cita."""
    r = _p(
        "UNIDAD 1. DATOS\n"
        "Corbetta, P. (2007). Metodología y técnicas de investigación social.\n"
        "Bibliografía:\n"
    )
    assert len(r["citas"]) == 1
    assert "Bibliografía:" not in r["citas"][0]["cruda"]


def test_parrafo_que_empieza_en_minuscula_no_abre_punto():
    r = _p(
        "UNIDAD 1. DATOS\n"
        "CONTENIDOS TEMÁTICOS:\n"
        "1.1. Tema uno.\n"
        "La violación de este\n"
        "punto implica una falta grave al contrato pedagógico.\n"
    )
    assert [p["codigo"] for p in _puntos(r)] == ["1.1"]
    assert not any(p["titulo"].startswith("mplica") for p in _puntos(r))
