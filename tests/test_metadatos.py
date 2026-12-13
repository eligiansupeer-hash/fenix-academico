"""Metadatos de la cátedra: solo lo escrito en la portada.

La verdad es el texto del documento.  Si un campo no figura, queda None: no se
completa por el estilo del documento ni por la fecha del archivo.
"""

import json
from pathlib import Path

from fenix_engine.parse import normalizar, parsear

REPO = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"

CLAVES = {
    "universidad",
    "facultad",
    "departamento",
    "carrera",
    "plan_estudios",
    "asignatura",
    "titulo_interno",
    "catedra",
    "anio_documento",
    "regimen",
    "carga_horaria",
    "equipo",
    "vigencia_declarada",
    "vigencia_origen",
}


def _paginas(nombre: str) -> list[dict]:
    paginas: list[dict] = []
    actual = None
    for linea in (FIXTURES / f"{nombre}.txt").read_text(encoding="utf-8").split("\n"):
        if linea.startswith("[[PAG "):
            if actual is not None:
                paginas.append(actual)
            actual = {"pagina": int(linea[6:-2]), "texto": ""}
        elif actual is not None:
            actual["texto"] += linea + "\n"
    if actual is not None:
        paginas.append(actual)
    return paginas


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_metadatos_de_la_portada_de_derecho_civil_unlp():
    m = parsear(_paginas("derecho"))["metadatos"]

    assert set(m) == CLAVES
    assert m["universidad"] == "Universidad Nacional de La Plata"
    assert m["facultad"] == "Facultad de Ciencias Jurídicas y Sociales"
    assert normalizar(m["asignatura"]) == normalizar("Derecho Civil I Parte General")
    assert m["catedra"] == "2"

    equipo = {(integrante["rol"], normalizar(integrante["nombre"])) for integrante in m["equipo"]}
    assert len(equipo) >= 6
    assert ("titular", normalizar("Gerardo Raúl Musotto")) in equipo
    assert ("adjunto", normalizar("Susana Verde de Ramallo")) in equipo
    assert ("adjunto", normalizar("Homero Picone")) in equipo
    assert ("jefe_trabajos_practicos", normalizar("Pablo Martín Labombarda")) in equipo
    assert ("auxiliar_docente", normalizar("Fernando De Francesco")) in equipo
    assert ("auxiliar_docente", normalizar("María Laura Martínez Orloff")) in equipo
    assert ("adscripto", normalizar("Silvana Karina Noel")) in equipo


def test_documento_sin_portada_devuelve_none_y_vigencia_desconocida():
    m = _p("UNIDAD 1. CONTENIDOS\n1.1. Tema uno.\n")["metadatos"]

    assert set(m) == CLAVES
    for campo in CLAVES - {"equipo", "vigencia_origen"}:
        assert m[campo] is None, campo
    assert m["equipo"] == []
    assert m["vigencia_origen"] == "desconocida"


def test_no_se_infiere_vigencia_de_la_fecha_del_archivo():
    # El texto no declara vigencia: aunque el archivo sea de este año, no se
    # inventa.  La mención al Código tampoco declara la vigencia del programa.
    m = _p(
        "UNIDAD 1. CONTENIDOS\n"
        "El nuevo Código Civil y Comercial entró en vigencia en 2015.\n"
        "1.1. Tema uno.\n"
    )["metadatos"]

    assert m["vigencia_declarada"] is None
    assert m["vigencia_origen"] == "desconocida"


def test_asignatura_declara_el_nombre_de_la_catedra():
    """«Asignatura:» es sinónimo del nombre de la cátedra (no crea otro campo)."""
    m = _p(
        "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
        "Asignatura: Historia Social Argentina\n"
        "AÑO ACADÉMICO: 2026\n"
    )["metadatos"]
    assert m["asignatura"] == "Historia Social Argentina"
    assert m["catedra"] == "Historia Social Argentina"
    assert set(m) == CLAVES


def test_nombre_de_la_asignatura_declara_el_nombre_de_la_catedra():
    m = _p(
        "FACULTAD DE CIENCIAS SOCIALES\n"
        "Nombre de la asignatura: Comunicación Comunitaria\n"
    )["metadatos"]
    assert m["catedra"] == "Comunicación Comunitaria"


def test_materia_declara_el_nombre_de_la_catedra():
    m = _p("Materia: Derecho Civil I\n")["metadatos"]
    assert m["catedra"] == "Derecho Civil I"


def test_catedra_numerada_conserva_el_numero_como_prioridad():
    m = _p("Cátedra 2\nAsignatura: Derecho Civil I Parte General\n")["metadatos"]
    assert m["catedra"] == "2"


def test_schema_del_contrato_declara_metadatos():
    schema = json.loads(
        (REPO / "contract" / "fenix.package.v1.schema.json").read_text(encoding="utf-8")
    )
    metadatos = schema["properties"]["metadatos"]
    assert set(metadatos["required"]) == CLAVES
    assert set(metadatos["properties"]) == CLAVES
    assert metadatos["properties"]["vigencia_origen"]["enum"] == [
        "documento",
        "desconocida",
    ]
    roles = metadatos["properties"]["equipo"]["items"]["properties"]["rol"]["enum"]
    assert set(roles) == {
        "titular",
        "adjunto",
        "jefe_trabajos_practicos",
        "ayudante",
        "adscripto",
        "auxiliar_docente",
        "director",
        "codirector",
    }
