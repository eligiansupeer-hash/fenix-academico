"""Validación sobre corpus real: texto extraído de programas oficiales.

Los fixtures son el texto tal como lo devuelve `ingest` (con marcas [[PAG n]]),
extraídos de documentos públicos de universidades nacionales. Corren en CI sin
necesidad de los PDF.

  derecho.txt       UNLP Jurídicas, Derecho Civil I — 16 bolillas
  contabilidad.txt  UNM, Contabilidad II — 6 unidades con cuerpo en prosa
  programacion.txt  UNLP Informática, Programación I — 7 secciones letradas
"""

from pathlib import Path

import pytest
from fenix_engine.parse import parsear

FIXTURES = Path(__file__).parent / "fixtures"

ESPERADO = {
    "derecho": {"unidades": 16, "estilo": "BOLILLA"},
    "contabilidad": {"unidades": 6, "estilo": "UNIDAD"},
    "programacion": {"unidades": 7, "estilo": "SECCIONES_LETRADAS"},
}

# P1: el gate no puede declarar `ok` con defectos que un lector humano marca.
# `derecho` trae una cita sin título y títulos con el autor adentro; Programación
# trae una entrada sin título. Contabilidad está limpio.
ESPERADO_CALIDAD = {
    "derecho": ("dudoso", {"cita_sin_titulo", "cita_con_autor_en_titulo"}),
    "contabilidad": ("ok", set()),
    "programacion": ("dudoso", {"cita_sin_titulo"}),
}


def _paginas(nombre: str) -> list[dict]:
    """Convierte el fixture ([[PAG n]] + texto) al formato de parsear()."""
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


@pytest.mark.parametrize("nombre", ESPERADO)
def test_corpus_real_declara_su_calidad(nombre):
    r = parsear(_paginas(nombre), "F01")
    assert r["tipo_documento"] == "programa"
    nivel, motivos = ESPERADO_CALIDAD[nombre]
    assert r["calidad"]["nivel"] == nivel, r["calidad"]["motivos"]
    assert motivos <= set(r["calidad"]["motivos"])
    assert len(r["unidades"]) == ESPERADO[nombre]["unidades"]
    assert r["estilo_jerarquia"] == ESPERADO[nombre]["estilo"]


@pytest.mark.parametrize("nombre", ESPERADO)
def test_corpus_real_ancla_paginas(nombre):
    r = parsear(_paginas(nombre), "F01")
    assert all(u["pagina"] >= 1 for u in r["unidades"])
    assert any(u["pagina"] > 1 for u in r["unidades"])


def test_derecho_no_inventa_unidades():
    r = parsear(_paginas("derecho"), "F01")
    assert not any(u["numero"] == 19 for u in r["unidades"])
    nums = [u["numero"] for u in r["unidades"]]
    assert len(nums) == len(set(nums))


def test_programacion_reconoce_secciones_letradas():
    r = parsear(_paginas("programacion"), "F01")
    etiquetas = [u["etiqueta"] for u in r["unidades"]]
    assert etiquetas[0] == "SECCIÓN A"
    assert all(e.startswith("SECCIÓN") for e in etiquetas)


def test_contabilidad_captura_cuerpo_en_prosa():
    r = parsear(_paginas("contabilidad"), "F01")
    con_cuerpo = [u for u in r["unidades"] if len(u["cuerpo"]) > 100]
    assert len(con_cuerpo) >= 4


def test_derecho_bibliografia_general_no_de_la_ultima_bolilla():
    r = parsear(_paginas("derecho"), "F01")
    # 60 entradas reales: el parser viejo daba 56 porque cortaba entradas por
    # salto de línea y fusionaba pares ("RIVERA/RAVINOVICH", los dos "CÓDIGO").
    assert len(r["citas"]) == 60
    assert [c for c in r["citas"] if c["alcance_mapeo"] == "general"] == r["citas"]
    assert not any(c["alcance_mapeo"] == "unidad" for c in r["citas"])
    assert all(c["unidad"] == 0 for c in r["citas"])
    assert r["tiene_general"] is True
    assert len(r["bibliografia_general"]) == 60
    assert all(u["bibliografia_unidad"] == [] for u in r["unidades"])
    puntos = [p for u in r["unidades"] for p in u["puntos"]]
    assert puntos
    assert all(p["fuente_bibliografia"] == "general" for p in puntos)
    assert not any(p["fuente_bibliografia"] == "ninguna" for p in puntos)
    assert not any(p["sin_bibliografia"] for p in puntos)


def test_derecho_subrotulos_general_y_especial():
    """El bloque general del documento real trae dos sub-rótulos literales."""
    r = parsear(_paginas("derecho"), "F01")
    citas = r["citas"]
    # 0-8 GENERAL, 9-59 ESPECIAL. El corte es ALTERINI. ESPECIAL no se traduce.
    assert [c["categoria"] for c in citas[:9]] == ["general"] * 9
    assert [c["rotulo"] for c in citas[:9]] == ["GENERAL"] * 9
    assert [c["categoria"] for c in citas[9:]] == ["especial"] * 51
    assert [c["rotulo"] for c in citas[9:]] == ["ESPECIAL"] * 51
    assert all(c["categoria_origen"] == "literal" for c in citas)
    assert citas[9]["cruda"].startswith("ALTERINI Atilio Aníbal")
    # El corte sigue siendo de alcance general: cambia la categoría, no el nodo.
    assert all(c["alcance_mapeo"] == "general" for c in citas)
    # Un solo bloque de citas en todo el documento: alcance cátedra.
    assert all(c["alcance"] == "catedra" for c in citas)
    assert all(c["alcance_origen"] == "posicion" for c in citas)
    assert not any(c["categoria"] == "complementaria" for c in citas)


def test_contabilidad_bibliografia_sigue_siendo_de_unidad():
    r = parsear(_paginas("contabilidad"), "F01")
    # 13 y no 14: antes entraba como cita una viñeta de "Objetivos de
    # aprendizaje" que estaba después de la bibliografía. Mejor, no peor.
    assert len(r["citas"]) == 13
    assert all(c["alcance_mapeo"] == "unidad" for c in r["citas"])
    # Sin rótulos de categoría: null. El alcance, por posición, es de unidad.
    assert all(c["categoria"] is None for c in r["citas"])
    assert all(c["categoria_origen"] is None for c in r["citas"])
    assert all(c["alcance"] == "unidad" for c in r["citas"])
    assert r["tiene_general"] is False
    assert r["bibliografia_general"] == []
    puntos = [p for u in r["unidades"] for p in u["puntos"]]
    assert puntos
    assert all(p["fuente_bibliografia"] == "unidad" for p in puntos)
    assert not any(p["sin_bibliografia"] for p in puntos)
