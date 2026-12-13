"""Contrato de perfiles declarativos: fingerprint, predicado y catálogo."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fenix_engine.perfiles import (
    CLAVES_FINGERPRINT,
    Perfil,
    PerfilInvalido,
    cargar_de_texto,
    cargar_directorio,
    deduplicar,
    elegir,
    fingerprint,
    guardar,
    perfil_base,
    serializar,
)

RAIZ = Path(__file__).parents[1]
PROFILES = RAIZ / "profiles"
REALES = Path.home() / ".fenix-academico" / "proyectos"

REGLAS = {"titulo_punto": "linea_completa", "corta_entrada": ["autor_con_anio"]}

# Misma carrera y mismo año, dos formatos distintos (libertad de cátedra).
FORMATO_A = [
    {
        "pagina": 1,
        "texto": (
            "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
            "CARRERA: LICENCIATURA EN TRABAJO SOCIAL\n"
            "AÑO ACADÉMICO: 2026\n"
            "PROGRAMA DE ESTUDIO\n"
            "UNIDAD I: INTRODUCCIÓN\n"
            "1.1. Concepto de intervención social.\n"
            "1.2. Dimensiones de la cuestión social.\n"
            "Bibliografía Obligatoria\n"
            "- AQUÍN, N. (2013). Intervención social.\n"
            "UNIDAD II: TERRITORIO\n"
            "2.1. El barrio como comunidad.\n"
            "2.2. Procesos de territorialización.\n"
            "Bibliografía complementaria\n"
            "- ARIAS, A. (2012). Pobreza y modelos de intervención.\n"
        ),
    }
]

FORMATO_B = [
    {
        "pagina": 1,
        "texto": (
            "UNIVERSIDAD NACIONAL DE SAN JUAN\n"
            "CARRERA: LICENCIATURA EN TRABAJO SOCIAL\n"
            "AÑO ACADÉMICO: 2026\n"
            "BOLILLA I\n"
            "1.- El objeto de la intervención. Concepto.\n"
            "2.- Las dimensiones de la cuestión social.\n"
            "BOLILLA II\n"
            "1.- El territorio como espacio social.\n"
            "2.- La comunidad y sus actores.\n"
            "BIBLIOGRAFÍA\n"
            "• AQUÍN, N. (2013). Intervención social.\n"
        ),
    }
]


def _perfil(
    id_perfil: str,
    predicado: dict,
    documentos: list[str] | None = None,
    version: int = 1,
    reglas: dict | None = None,
) -> Perfil:
    return Perfil(
        id=id_perfil,
        version=version,
        predicado=predicado,
        reglas=dict(reglas if reglas is not None else REGLAS),
        evidencia={"documentos": list(documentos or [])},
    )


def _paginas_reales(slug: str) -> list[dict]:
    ruta = REALES / slug / "work" / "extracted.json"
    if not ruta.exists():
        pytest.skip(f"sin corpus real en esta máquina: {ruta}")
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datos["fuentes"][0]["texto"]


# --------------------------------------------------------------------------- #
# Fingerprint
# --------------------------------------------------------------------------- #


def test_fingerprint_estable_ante_el_mismo_texto():
    assert fingerprint(FORMATO_A) == fingerprint(FORMATO_A)
    copia = json.loads(json.dumps(FORMATO_A))
    assert fingerprint(copia) == fingerprint(FORMATO_A)


def test_fingerprint_separa_dos_formatos_de_la_misma_carrera():
    a = fingerprint(FORMATO_A)
    b = fingerprint(FORMATO_B)
    assert a["contenedores"] == ["UNIDAD"]
    assert b["contenedores"] == ["BOLILLA"]
    assert a["numeracion_punto"] == "decimal"
    assert b["numeracion_punto"] == "ordinal"
    assert a["bibliografia_rotulos"] != b["bibliografia_rotulos"]
    assert a != b


def test_fingerprint_publica_solo_claves_declaradas_y_json_estable():
    datos = fingerprint(FORMATO_A)
    assert set(datos) == CLAVES_FINGERPRINT
    assert json.loads(json.dumps(datos, sort_keys=True)) == datos
    assert isinstance(datos["densidad"]["puntos_por_pagina"], float)
    assert isinstance(datos["densidad"]["vinetas_por_punto"], float)


def test_fingerprint_real_determinista_y_distinto_entre_formatos():
    teoria = fingerprint(_paginas_reales("01-teoria-intervencion-iii-unsj"))
    derecho = fingerprint(_paginas_reales("02-derecho-civil-i-unlp"))
    assert teoria == fingerprint(_paginas_reales("01-teoria-intervencion-iii-unsj"))
    assert teoria["contenedores"] != derecho["contenedores"]
    assert teoria["numeracion_punto"] != derecho["numeracion_punto"]
    assert teoria["bibliografia_rotulos"] != derecho["bibliografia_rotulos"]


# --------------------------------------------------------------------------- #
# Perfil y predicado
# --------------------------------------------------------------------------- #


def test_acepta_evalua_solo_las_claves_del_predicado():
    perfil = _perfil("solo-unidad", {"contenedores": ["UNIDAD"]})
    amplio = {
        "contenedores": ["UNIDAD", "BOLILLA"],
        "numeracion_punto": "decimal",
        "clave_futura": True,
    }
    assert perfil.acepta(amplio)
    assert not perfil.acepta({"contenedores": ["BOLILLA"]})


def test_acepta_listas_son_subconjunto_y_escalares_exactos():
    perfil = _perfil(
        "sub",
        {"bibliografia_rotulos": ["bibliografia obligatoria"], "encabezados_mayusculas": False},
    )
    assert perfil.acepta(
        {
            "bibliografia_rotulos": ["bibliografia obligatoria", "bibliografia complementaria"],
            "encabezados_mayusculas": False,
        }
    )
    assert not perfil.acepta(
        {"bibliografia_rotulos": ["bibliografia obligatoria"], "encabezados_mayusculas": True}
    )


def test_acepta_falla_si_el_fingerprint_no_tiene_la_clave():
    perfil = _perfil("exigente", {"numeracion_unidad": "romana"})
    assert not perfil.acepta({"contenedores": ["UNIDAD"]})


# --------------------------------------------------------------------------- #
# eleccion
# --------------------------------------------------------------------------- #


def test_el_mas_especifico_gana():
    generico = _perfil("a-generico", {"contenedores": ["UNIDAD"]})
    especifico = _perfil(
        "b-especifico", {"contenedores": ["UNIDAD"], "numeracion_punto": "decimal"}
    )
    base = perfil_base()
    elegido = elegir(fingerprint(FORMATO_A), [generico, base, especifico])
    assert elegido is not None
    assert elegido.id == "b-especifico"


def test_empate_de_especificidad_gana_id_ascendente():
    uno = _perfil("z-perfil", {"contenedores": ["UNIDAD"]})
    otro = _perfil("a-perfil", {"numeracion_punto": "decimal"})
    elegido = elegir(fingerprint(FORMATO_A), [uno, otro])
    assert elegido is not None
    assert elegido.id == "a-perfil"


def test_elegir_sin_perfiles_devuelve_none():
    assert elegir(fingerprint(FORMATO_A), []) is None


def test_perfil_base_acepta_todo_y_reproduce_el_parser_actual():
    base = perfil_base()
    assert base.predicado == {}
    assert base.reglas == {}
    assert base.acepta(fingerprint(FORMATO_A))
    assert base.acepta({})
    assert elegir(fingerprint(FORMATO_B), [base]) == base


def test_perfil_congelado_no_depende_de_los_dicts_de_entrada():
    predicado = {"contenedores": ["UNIDAD"]}
    reglas = dict(REGLAS)
    perfil = Perfil("copia", 1, predicado, reglas, {"documentos": ["sha-1"]})
    predicado["contenedores"].append("BOLILLA")
    reglas["titulo_punto"] = "recortado"
    assert perfil.predicado == {"contenedores": ["UNIDAD"]}
    assert perfil.reglas["titulo_punto"] == "linea_completa"


# --------------------------------------------------------------------------- #
# Deduplicación
# --------------------------------------------------------------------------- #


def test_deduplicar_fusiona_evidencias():
    a = _perfil("a", {"contenedores": ["UNIDAD"]}, ["sha-b"], version=1)
    b = _perfil("b", {"contenedores": ["UNIDAD"]}, ["sha-a", "sha-c"], version=3)
    fusionados = deduplicar([b, a])
    assert len(fusionados) == 1
    unico = fusionados[0]
    assert unico.id == "a"
    assert unico.version == 3
    assert unico.evidencia["documentos"] == ["sha-a", "sha-b", "sha-c"]


def test_deduplicar_no_fusiona_predicados_ni_reglas_distintas():
    a = _perfil("a", {"contenedores": ["UNIDAD"]})
    b = _perfil("b", {"contenedores": ["BOLILLA"]})
    c = _perfil("c", {"contenedores": ["UNIDAD"]}, reglas={"titulo_punto": "recortado"})
    assert len(deduplicar([a, b, c])) == 3


# --------------------------------------------------------------------------- #
# Serialización y catálogo
# --------------------------------------------------------------------------- #


def test_json_ida_y_vuelta_estable():
    original = _perfil(
        "ida-vuelta",
        {"contenedores": ["UNIDAD"], "numeracion_punto": "decimal"},
        ["sha-1"],
        version=2,
    )
    texto = serializar(original)
    recuperado = cargar_de_texto(texto)
    assert recuperado == original
    assert serializar(recuperado) == texto


def test_guardar_y_cargar_directorio(tmp_path: Path):
    uno = _perfil("z-uno", {"contenedores": ["UNIDAD"]}, ["sha-1"])
    otro = _perfil("a-otro", {"contenedores": ["BOLILLA"]}, ["sha-2"])
    guardar(uno, tmp_path)
    guardar(otro, tmp_path)
    cargados = cargar_directorio(tmp_path)
    assert [perfil.id for perfil in cargados] == ["a-otro", "z-uno"]
    assert cargados == sorted([uno, otro], key=lambda perfil: perfil.id)


def test_cargar_directorio_lee_el_base_del_repo():
    base = next(perfil for perfil in cargar_directorio(PROFILES) if perfil.id == "base")
    assert base == perfil_base()


def test_cargar_directorio_inexistente_falla(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        cargar_directorio(tmp_path / "no-existe")


# --------------------------------------------------------------------------- #
# Esquema inválido
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "datos",
    [
        {"id": "x", "version": 1, "predicado": {}, "reglas": {}, "evidencia": {}},
        {
            "id": "x",
            "version": 0,
            "predicado": {},
            "reglas": REGLAS,
            "evidencia": {"documentos": []},
        },
        {"id": "x", "version": 1, "predicado": {}, "reglas": {}, "evidencia": {"documentos": []}},
        {
            "id": "x",
            "version": 1,
            "predicado": {"inventada": 1},
            "reglas": REGLAS,
            "evidencia": {"documentos": []},
        },
        {
            "id": "../x",
            "version": 1,
            "predicado": {},
            "reglas": REGLAS,
            "evidencia": {"documentos": []},
        },
        {
            "id": "x",
            "version": 1,
            "predicado": {},
            "reglas": REGLAS,
            "evidencia": {"documentos": []},
            "extra": 1,
        },
    ],
)
def test_esquema_invalido_falla(datos: dict):
    with pytest.raises(PerfilInvalido):
        cargar_de_texto(json.dumps(datos))


def test_reglas_vacias_falla_salvo_el_perfil_base():
    invalido = {
        "id": "otro",
        "version": 1,
        "predicado": {},
        "reglas": {},
        "evidencia": {"documentos": []},
    }
    with pytest.raises(PerfilInvalido):
        cargar_de_texto(json.dumps(invalido))
    base = {
        "id": "base",
        "version": 1,
        "predicado": {},
        "reglas": {},
        "evidencia": {"documentos": []},
    }
    assert cargar_de_texto(json.dumps(base)) == perfil_base()


def test_evidencia_sin_documentos_falla():
    datos = {
        "id": "x",
        "version": 1,
        "predicado": {},
        "reglas": REGLAS,
        "evidencia": {"gate_antes": {"nivel": "dudoso"}},
    }
    with pytest.raises(PerfilInvalido):
        cargar_de_texto(json.dumps(datos))


# --------------------------------------------------------------------------- #
# Determinismo
# --------------------------------------------------------------------------- #


def test_determinismo_con_orden_de_entrada_barajado():
    perfiles = [
        perfil_base(),
        _perfil("a", {"contenedores": ["UNIDAD"]}),
        _perfil("b", {"contenedores": ["UNIDAD"], "numeracion_punto": "decimal"}),
        _perfil("c", {"contenedores": ["BOLILLA"]}),
    ]
    objetivo = fingerprint(FORMATO_A)
    referencia = elegir(objetivo, perfiles)
    referencia_dedup = [serializar(perfil) for perfil in deduplicar(perfiles)]
    for orden in ([3, 2, 1, 0], [2, 0, 3, 1], [1, 2, 3, 0], [0, 1, 2, 3]):
        barajados = [perfiles[indice] for indice in orden]
        elegido = elegir(objetivo, barajados)
        assert elegido is not None and referencia is not None
        assert elegido.id == referencia.id
        assert [serializar(perfil) for perfil in deduplicar(barajados)] == referencia_dedup


def test_cargar_directorio_ignora_artefactos_sin_predicado(tmp_path):
    """Pesos y bosques conviven con los perfiles: solo se cargan los perfiles."""
    import json

    (tmp_path / "base.json").write_text(
        json.dumps(
            {"id": "base", "version": 1, "predicado": {}, "reglas": {},
             "evidencia": {"documentos": []}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "pesos.json").write_text(
        json.dumps({"version": 1, "clases": {"punto": {"negrita": 1.0}}},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    (tmp_path / "bosque.json").write_text(
        json.dumps({"version": 1, "arboles": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    perfiles = cargar_directorio(tmp_path)
    assert [perfil.id for perfil in perfiles] == ["base"]


def test_cargar_directorio_no_saltea_un_perfil_invalido(tmp_path):
    """Si declara predicado y reglas, tiene que validar: no se saltea en silencio."""
    import json

    (tmp_path / "roto.json").write_text(
        json.dumps({"id": "roto", "version": 1, "predicado": {}, "reglas": {}},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    with pytest.raises(PerfilInvalido):
        cargar_directorio(tmp_path)
