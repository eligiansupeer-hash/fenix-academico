"""Invariantes del ejecutor, derivadas de tres programas reales.

Cada fixture reproduce un modo de falla observado en documentos oficiales:
  - utn_unidades: "Bloques:" generaba una unidad fantasma con número 19
  - bolillas:     el primer ítem se comía el título; "26.529" (ley) se volvía el punto 26
  - letras:       "A - Introducción" no se reconocía como unidad
  - bibliografia: la bibliografía nunca cerraba y se comía el cronograma
"""

from fenix_engine.parse import parsear

UTN = """\
PROGRAMA ANALÍTICO DE ASIGNATURA
DEPARTAMENTO: INGENIERIA CIVIL
CARRERA: INGENIERIA CIVIL
Bloques: Tecnologías Básicas (60 hs reloj) /Tecnologías Aplicadas (60 hs reloj)
CONTENIDOS ANALÍTICOS
UNIDAD 1. PROPIEDADES FÍSICAS DE LOS FLUIDOS
1.1. Definición de fluido. Diferencias entre sólidos y fluidos.
1.2. Concepto de partícula. Hipótesis del continuum.
1.3. Densidad, peso específico, densidad relativa.
UNIDAD 2. ESTÁTICA DE LOS FLUIDOS
2.1. Características de la presión en un fluido en reposo relativo.
2.2. Ecuación fundamental de la Hidrostática.
"""

BOLILLAS = """\
BOLILLA I.
1.- El Derecho objetivo. Concepto. Ramas del Derecho objetivo.
evolución histórica. Su papel actual frente a las demás ramas del Derecho.
2.- Las compilaciones, consolidaciones y los códigos. Concepto y diferencias.
3.- La relación jurídica. Concepto. Elementos: sujeto, objeto y causa.
Las leyes 26.529 y 17.711 regulan la materia.
4- El ejercicio de los derechos. El principio de la buena fe.
BOLILLA II
1.- Aplicación e interpretación de la ley. Concepto. Escuelas.
2.- La costumbre. Concepto. Clasificación. Elementos.
"""

LETRAS = """\
PROGRAMA ANALÍTICO
A - Introducción. Conceptos básicos
Definiciones. Modelización de problemas del mundo real.
Del problema real a su solución por computadora.
B – Datos y Tipos de datos
Concepto de Datos. Constantes y variables.
Tipos de datos estándar. Operaciones.
C - Algoritmos. Instrucciones
Estructuras de control. Estructuras de decisión.
D - Modularización. Procedimientos y funciones
Concepto de modularización. Módulos. Parámetros.
"""

BIBLIO = """\
BIBLIOGRAFÍA
- Carballeda, Alfredo (2002). La intervención en lo social. Paidós.
- Aquín de Brignone, Nora (2005). Trabajo Social. Espacio Editorial.
BORDA, Guillermo A. Tratado de Derecho Civil. Parte General.
CRONOGRAMA DICTADO DE CLASES
Horario: 15:00hs. a 17:15hs.
Aula asignada: aula Nº 2 (segundo año).
Atentamente.
Prof. Titular
"""


def _p(texto):
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_bloques_no_crea_unidad_fantasma():
    r = _p(UTN)
    numeros = [u["numero"] for u in r["unidades"]]
    assert numeros == [1, 2], numeros
    assert all(u["numero"] != 19 for u in r["unidades"])
    assert r["estilo_jerarquia"] == "UNIDAD"


def test_utn_puntos_por_unidad():
    r = _p(UTN)
    assert [len(u["puntos"]) for u in r["unidades"]] == [3, 2]


def test_bolillas_titulo_no_se_come_el_primer_item():
    r = _p(BOLILLAS)
    u1 = r["unidades"][0]
    assert len(r["unidades"]) == 2
    assert u1["titulo"].startswith("BOLILLA I"), u1["titulo"]
    assert [p["codigo"] for p in u1["puntos"]] == ["1.1", "1.2", "1.3", "1.4"]


def test_ley_no_se_convierte_en_punto():
    r = _p(BOLILLAS)
    codigos = [p["codigo"] for u in r["unidades"] for p in u["puntos"]]
    assert "1.26" not in codigos
    assert "1.17" not in codigos


def test_bolilla_sin_punto_final_se_reconoce():
    r = _p(BOLILLAS)
    assert r["unidades"][1]["etiqueta"] == "BOLILLA II"


def test_secciones_letradas():
    r = _p(LETRAS)
    assert r["estilo_jerarquia"] == "SECCIONES_LETRADAS"
    assert [u["etiqueta"] for u in r["unidades"]] == [
        "SECCIÓN A", "SECCIÓN B", "SECCIÓN C", "SECCIÓN D",
    ]


def test_bibliografia_cierra_en_cronograma():
    r = _p(BIBLIO)
    crudas = " ".join(c["cruda"] for c in r["citas"])
    assert "Carballeda" in crudas
    assert "Atentamente" not in crudas
    assert "Horario" not in crudas
    assert "Prof. Titular" not in crudas


def test_cita_sin_anio_se_acepta_con_confianza_baja():
    """Un clásico sin año (BORDA) no se pierde: entra con confianza baja."""
    r = _p(BIBLIO)
    borda = [c for c in r["citas"] if "BORDA" in c["cruda"]]
    assert len(borda) == 1
    assert borda[0]["confianza"] == "baja"
    assert all("Atentamente" not in c["cruda"] for c in r["citas"])


def test_bibliografia_sin_nodo_queda_como_general():
    """Sin unidad ni punto abierto no hay nodo: la cita es general."""
    r = _p(BIBLIO)
    assert r["citas"]
    assert all(c["alcance_mapeo"] == "general" for c in r["citas"])
    assert all(c["punto"] is None and c["puntos"] == [] for c in r["citas"])
    assert all(c["alcance_nodo"]["tipo"] == "general" for c in r["citas"])
    assert all(p["bibliografia"] == [] for u in r["unidades"] for p in u["puntos"])


# --- Autodiagnóstico: el motor declara cuándo no puede -------------------------

PLAN = """\
UNIVERSIDAD NACIONAL DE AVELLANEDA
DISEÑO CURRICULAR
ENFERMERÍA UNIVERSITARIA
El plan de estudios se organiza en tres años.
PRIMER AÑO
Condiciones y Medio Ambiente de Trabajo 64
Salud Pública I 64
Biología Humana 128
SEGUNDO AÑO
Enfermería Materno Infantil 64
Farmacología en Enfermería 96
"""


def test_documento_que_no_es_programa_se_declara_no_aplica():
    r = _p(PLAN)
    assert r["tipo_documento"] == "plan_de_carrera"
    assert r["calidad"]["nivel"] == "no_aplica"


def test_programa_bien_estructurado_da_calidad_ok():
    r = _p(
        "UNIDAD 1. PROPIEDADES\n"
        "1.1. Definición de fluido.\n"
        "1.2. Viscosidad.\n"
        "UNIDAD 2. ESTÁTICA\n"
        "2.1. Presión.\n"
        "2.2. Empuje.\n"
    )
    assert r["calidad"]["nivel"] == "ok"
    assert r["calidad"]["motivos"] == []


def test_colapso_en_una_sola_unidad_es_fallido():
    lineas = "\n".join(f"SUBTITULO TEMATICO NUMERO {i:03d}" for i in range(80))
    r = _p(lineas)
    assert r["calidad"]["nivel"] == "fallido"
    assert any("una_sola_unidad" in m for m in r["calidad"]["motivos"])
