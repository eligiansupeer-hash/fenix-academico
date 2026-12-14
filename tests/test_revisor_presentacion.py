"""Presentación del revisor: grupos con tarjetas reales y falsos positivos.

No abre Tk: prueba la lógica pura que decide qué tarjeta se dibuja en cada
grupo, cuándo una tarjeta se referencia en vez de repetirse y cómo viaja el
estado «falso positivo» a provenance.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

from fenix_engine.fiscal import clave_hallazgo, revisar

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "console"))

import verificador as consola  # noqa: E402


def _nodo(id_tarjeta: int, id_estable: str, tipo: str, texto: str) -> dict:
    tarjeta = consola.nueva_tarjeta(tipo, id_tarjeta, texto, tipo)
    tarjeta["id"] = id_estable
    return tarjeta


def _cita(
    id_tarjeta: int,
    texto: str,
    padre: int,
    id_nodo: str,
    categoria: str = "obligatoria",
) -> dict:
    tarjeta = consola.nueva_tarjeta(
        "cita", id_tarjeta, texto, categoria, padre=padre
    )
    tarjeta["pertenece_a"] = [id_nodo]
    return tarjeta


def _hallazgo(items: list[dict], codigo: str = "duplicado_exacto") -> dict:
    return {
        "codigo": codigo,
        "severidad": "alta",
        "nivel": "cita",
        "contexto": "U1",
        "mensaje": "grupo de prueba",
        "ids": [item["id"] for item in items],
        "items": items,
        "pagina": -1,
        "evidencia": "",
    }


def _item(id_nodo: str, texto: str, tipo: str = "cita") -> dict:
    return {
        "id": id_nodo,
        "contexto": "U1",
        "tipo": tipo,
        "texto": texto,
        "pagina": -1,
    }


def test_tarjetas_del_hallazgo_resuelve_nodos_y_citas():
    tarjetas = [
        _nodo(1, "n1", "unidad", "Unidad 1"),
        _cita(2, "● Cita repetida", 1, "n1"),
        _cita(3, "● Cita repetida", 1, "n1"),
    ]
    hallazgo = _hallazgo(
        [
            _item("n1", "● Cita repetida"),
            _item("n1", "● Cita repetida"),
        ]
    )
    assert consola.tarjetas_del_hallazgo(hallazgo, tarjetas) == [2, 3]


def test_una_tarjeta_por_grupo_y_referencia_en_el_segundo():
    tarjetas = [_nodo(1, "n1", "unidad", "Unidad 1")]
    primero = _hallazgo([_item("n1", "Unidad 1", tipo="unidad")])
    segundo = _hallazgo([_item("n1", "Unidad 1", tipo="unidad")], "duplicado_casi")
    reparto = consola.repartir_tarjetas([primero, segundo], tarjetas)
    assert reparto[0]["mostrar"] == [1]
    assert reparto[0]["referencias"] == []
    assert reparto[1]["mostrar"] == []
    assert reparto[1]["referencias"] == [
        {"id": 1, "grupo": 0, "texto": "Unidad 1"}
    ]


def test_grupo_sin_tarjetas_solo_tiene_items_de_texto():
    tarjetas = [_nodo(1, "n1", "unidad", "Unidad 1")]
    hallazgo = _hallazgo(
        [
            {
                "id": "",
                "contexto": "metadatos",
                "tipo": "metadato",
                "texto": "año: 2026",
                "pagina": -1,
            },
            {
                "id": "__documento__",
                "contexto": "documento",
                "tipo": "documento",
                "texto": "Año 2025",
                "pagina": 0,
            },
        ],
        "metadato_contradictorio",
    )
    assert consola.tarjetas_del_hallazgo(hallazgo, tarjetas) == []
    assert consola.repartir_tarjetas([hallazgo], tarjetas) == [
        {"mostrar": [], "referencias": []}
    ]


def test_pertenencia_inexistente_sin_tarjeta_se_muestra_como_texto():
    verdad = {
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "Unidad 1",
                "citas": [],
                "hijos": [],
            }
        ],
        "citas_generales": [
            {
                "texto": "Cita general",
                "categoria": "obligatoria",
                "pertenece_a": ["n99"],
            }
        ],
    }
    hallazgo = next(
        hallazgo
        for hallazgo in revisar(verdad)
        if hallazgo["codigo"] == "pertenencia_inexistente"
    )
    assert consola.tarjetas_del_hallazgo(hallazgo, []) == []
    assert any(
        item["tipo"] == "referencia" for item in hallazgo["items"]
    )


def test_falso_positivo_cambia_el_contador_y_persiste_en_provenance():
    hallazgo = _hallazgo([_item("n1", "Cita")])
    clave = clave_hallazgo(hallazgo)
    assert consola.resumen_revisor([hallazgo], set()) == (1, 0)
    assert consola.resumen_revisor([hallazgo], {clave}) == (0, 1)
    assert "pendiente" in consola.texto_contador_revisor(1, 0)
    assert "falso positivo" in consola.texto_contador_revisor(0, 1)
    verdad: dict = {}
    consola.aplicar_revision(verdad, {clave})
    assert consola._revision_de(verdad) == {clave}
    assert consola.texto_contador_revisor(0, 0) == "Sin pendientes"


def test_borrar_una_tarjeta_hace_desaparecer_el_hallazgo_al_regenerar():
    tarjetas = [
        _nodo(1, "n1", "unidad", "Unidad 1"),
        consola.nueva_tarjeta("punto", 2, "Repetido", "punto", padre=1),
        consola.nueva_tarjeta("punto", 3, "Repetido", "punto", padre=1),
    ]
    verdad = consola.construir_verdad(tarjetas, documento="demo", proyecto="demo")
    antes = revisar(verdad)
    assert any(
        hallazgo["codigo"] == "duplicado_exacto" for hallazgo in antes
    )
    sin_tarjeta = copy.deepcopy(tarjetas)
    sin_tarjeta = [
        tarjeta for tarjeta in sin_tarjeta if tarjeta.get("ident") != 3
    ]
    despues = revisar(
        consola.construir_verdad(
            sin_tarjeta, documento="demo", proyecto="demo"
        )
    )
    assert not any(
        hallazgo["codigo"] == "duplicado_exacto"
        and "repetido" in hallazgo["mensaje"]
        for hallazgo in despues
    )


def test_pagina_item_no_muestra_pagina_cuando_la_plantilla_no_la_tiene():
    assert consola.pagina_item({"pagina": -1}) == "sin página"
    assert consola.pagina_item({"pagina": 0}) == "pág. PDF 1"


def _plantilla_dos_u1() -> list[dict]:
    """Dos bloques con una unidad «U1» cada uno; en B2·U1 la cita está dos veces."""
    b1 = consola.nueva_tarjeta("bloque", 1, "Bloque I", "bloque")
    b1["id"] = "n1"
    u1 = consola.nueva_tarjeta("unidad", 2, "U1", "unidad", padre=1)
    u1["id"] = "n2"
    c1 = consola.nueva_tarjeta(
        "cita", 3, "● Cita de B1", "obligatoria", padre=2
    )
    c1["pertenece_a"] = ["n2"]
    b2 = consola.nueva_tarjeta("bloque", 4, "Bloque II", "bloque")
    b2["id"] = "n4"
    u2 = consola.nueva_tarjeta("unidad", 5, "U1", "unidad", padre=4)
    u2["id"] = "n5"
    c2 = consola.nueva_tarjeta(
        "cita", 6, "● Cita duplicada en B2", "obligatoria", padre=5
    )
    c2["pertenece_a"] = ["n5"]
    c3 = consola.nueva_tarjeta(
        "cita", 7, "● Cita duplicada en B2", "obligatoria", padre=5
    )
    c3["pertenece_a"] = ["n5"]
    return [b1, u1, c1, b2, u2, c2, c3]


def _hallazgo_citas(tarjetas: list[dict]) -> dict:
    verdad = consola.construir_verdad(
        tarjetas, documento="demo", proyecto="demo"
    )
    return next(
        hallazgo
        for hallazgo in revisar(verdad)
        if hallazgo["codigo"] == "duplicado_exacto"
        and hallazgo["nivel"] == "cita"
    )


def test_contexto_hallazgo_cruza_bloques_con_rutas_completas():
    tarjetas = _plantilla_dos_u1()
    hallazgo = {
        "items": [
            _item("n2", "U1", "unidad"),
            _item("n5", "U1", "unidad"),
        ],
        "contexto": "B1 · U1",
    }
    assert consola.contexto_hallazgo(hallazgo, tarjetas) == "B1 · U1 ↔ B2 · U1"


def test_rutas_completas_en_pertenece_y_en_la_tarjeta():
    tarjetas = _plantilla_dos_u1()
    ids = consola.ids_nodos(tarjetas)
    etiquetas = {
        ids[ident]: etiqueta for ident, etiqueta in consola.rutas_nodos(tarjetas)
    }
    cita_b2 = next(
        tarjeta
        for tarjeta in tarjetas
        if tarjeta.get("ident") == 6
    )
    assert consola.ruta_de_tarjeta(cita_b2, etiquetas) == "B2 · U1"
    assert consola.resumen_etiquetas(etiquetas, ["n2", "n5"]) == (
        "B1 · U1, B2 · U1"
    )
    opciones = consola.opciones_pertenece(tarjetas, cita_b2, consola.rutas_nodos(tarjetas))
    actual = consola.etiqueta_pertenece(cita_b2, opciones)
    assert actual.startswith("B2 · U1 —")


def test_borrar_cita_en_revisor_crea_corregida_y_restaura_bajo_padre_exacto():
    tarjetas = _plantilla_dos_u1()
    hallazgo = _hallazgo_citas(tarjetas)
    antes = copy.deepcopy(tarjetas)
    actuales = [tarjeta for tarjeta in tarjetas if tarjeta.get("ident") != 7]
    nuevos = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    assert not any(
        encontrado["codigo"] == "duplicado_exacto"
        and encontrado["nivel"] == "cita"
        for encontrado in nuevos
    )
    entradas = consola.corregidas_por_desaparicion(
        [hallazgo], nuevos, antes, actuales
    )
    assert len(entradas) == 1
    entrada = entradas[0]
    eliminada = next(
        tarjeta for tarjeta in entrada["tarjetas"] if not tarjeta["presente"]
    )
    assert eliminada["ident"] == 7
    assert eliminada["padre"] == 5
    assert eliminada["padre_id"] == "n5"
    assert eliminada["ruta_padre"] == "B2 · U1"
    assert eliminada["posicion"] == 1
    assert consola.contexto_hallazgo(entrada["hallazgo"], actuales) == "B2 · U1"
    consola.restaurar_corregidas(actuales, entrada["tarjetas"])
    restaurada = next(
        tarjeta for tarjeta in actuales if tarjeta.get("ident") == 7
    )
    assert restaurada["padre"] == 5
    assert restaurada["pertenece_a"] == ["n5"]
    ids = consola.ids_nodos(actuales)
    etiquetas = {
        ids[ident]: etiqueta for ident, etiqueta in consola.rutas_nodos(actuales)
    }
    assert consola.ruta_de_tarjeta(restaurada, etiquetas) == "B2 · U1"
    arbol = consola.armar_arbol(actuales)
    unidad_b2 = next(
        nodo
        for nodo in arbol["nodos"][1]["hijos"]
        if nodo["tarjeta"]["ident"] == 5
    )
    assert [cita["ident"] for cita in unidad_b2["citas"]] == [6, 7]
    despues = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    assert any(
        encontrado["codigo"] == "duplicado_exacto"
        and encontrado["nivel"] == "cita"
        for encontrado in despues
    )


def test_restaurar_despues_de_regenerar_usa_el_padre_correcto():
    tarjetas = _plantilla_dos_u1()
    hallazgo = _hallazgo_citas(tarjetas)
    antes = copy.deepcopy(tarjetas)
    actuales = [tarjeta for tarjeta in tarjetas if tarjeta.get("ident") != 7]
    # «Regenerar» no cambia las tarjetas: se corre dos veces antes de restaurar.
    revisar(consola.construir_verdad(actuales, documento="demo", proyecto="demo"))
    nuevos = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    entrada = consola.corregidas_por_desaparicion(
        [hallazgo], nuevos, antes, actuales
    )[0]
    consola.restaurar_corregidas(actuales, entrada["tarjetas"])
    restaurada = next(
        tarjeta for tarjeta in actuales if tarjeta.get("ident") == 7
    )
    assert restaurada["padre"] == 5
    assert restaurada["pertenece_a"] == ["n5"]


def test_editar_una_tarjeta_la_lista_sin_restaurar():
    tarjetas = _plantilla_dos_u1()
    hallazgo = _hallazgo_citas(tarjetas)
    antes = copy.deepcopy(tarjetas)
    for tarjeta in tarjetas:
        if tarjeta.get("ident") == 7:
            tarjeta["texto"] = "● Cita ya distinta"
    nuevos = revisar(
        consola.construir_verdad(tarjetas, documento="demo", proyecto="demo")
    )
    entrada = consola.corregidas_por_desaparicion(
        [hallazgo], nuevos, antes, tarjetas
    )[0]
    assert all(tarjeta["presente"] for tarjeta in entrada["tarjetas"])
    assert not any(
        not tarjeta["presente"] for tarjeta in entrada["tarjetas"]
    )


def test_regenerar_conserva_las_corregidas_de_la_sesion():
    tarjetas = _plantilla_dos_u1()
    hallazgo = _hallazgo_citas(tarjetas)
    antes = copy.deepcopy(tarjetas)
    actuales = [tarjeta for tarjeta in tarjetas if tarjeta.get("ident") != 7]
    primera = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    entrada = consola.corregidas_por_desaparicion(
        [hallazgo], primera, antes, actuales
    )
    segunda = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    assert consola.purgar_corregidas(entrada, segunda) == entrada


def test_falso_positivo_sale_de_pendientes_y_restaurar_lo_devuelve():
    error = _hallazgo([_item("n1", "Cita")])
    clave = consola.clave_revision(error)
    pendientes, falsos = consola.separar_revisor([error], set())
    assert pendientes == [error]
    assert falsos == []
    revision = {clave}
    pendientes, falsos = consola.separar_revisor([error], revision)
    assert pendientes == []
    assert falsos == [error]
    assert consola.resumen_revisor([error], revision) == (0, 1)
    revision.discard(clave)
    pendientes, falsos = consola.separar_revisor([error], revision)
    assert pendientes == [error]
    assert falsos == []


def test_marcado_sobrevive_a_regenerar_editar_otra_y_reabrir():
    error = _hallazgo([_item("n1", "Cita")])
    otro = _hallazgo([_item("n2", "Otra cita")])
    clave = consola.clave_revision(error)
    revision = {clave}
    # Regenerar y editar otra tarjeta no podan las marcas.
    assert consola.resumen_revisor([error, otro], revision) == (1, 1)
    assert consola.separar_revisor([error, otro], revision) == (
        [otro],
        [error],
    )
    # Reabrir desde el JSON guardado: provenance.revision → set.
    verdad: dict = {}
    consola.aplicar_revision(verdad, revision)
    recuperado = consola._revision_de(verdad)
    assert recuperado == {clave}
    assert consola.separar_revisor([error], recuperado) == ([], [error])


def test_borrar_duplicado_alta_lo_pasa_a_corregidas_y_restaura():
    tarjetas = [
        _nodo(1, "n1", "unidad", "Unidad 1"),
        _cita(2, "● Fanon, F. (2009). Piel negra. Akal.", 1, "n1"),
        _cita(3, "● Fanon, F. (2009). Piel negra. Akal.", 1, "n1"),
    ]
    verdad = consola.construir_verdad(
        tarjetas, documento="demo", proyecto="demo"
    )
    hallazgo = next(
        encontrado
        for encontrado in revisar(verdad)
        if encontrado["codigo"] == "duplicado_exacto"
        and encontrado["nivel"] == "cita"
    )
    assert hallazgo["severidad"] == "alta"
    antes = copy.deepcopy(tarjetas)
    actuales = [tarjeta for tarjeta in tarjetas if tarjeta.get("ident") != 3]
    nuevos = revisar(
        consola.construir_verdad(actuales, documento="demo", proyecto="demo")
    )
    assert not any(
        encontrado["codigo"] == "duplicado_exacto"
        and encontrado["nivel"] == "cita"
        for encontrado in nuevos
    )
    entrada = consola.corregidas_por_desaparicion(
        [hallazgo], nuevos, antes, actuales
    )[0]
    eliminada = next(
        tarjeta for tarjeta in entrada["tarjetas"] if not tarjeta["presente"]
    )
    assert eliminada["padre"] == 1
    assert eliminada["ruta_padre"] == "U1"
    consola.restaurar_corregidas(actuales, entrada["tarjetas"])
    restaurada = next(
        tarjeta for tarjeta in actuales if tarjeta.get("ident") == 3
    )
    assert restaurada["padre"] == 1
    assert restaurada["pertenece_a"] == ["n1"]
