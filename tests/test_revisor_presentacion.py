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
