"""Plantilla de verdad humana v2: esquema, migración, comparación y CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fenix_engine.verdad import (
    ESQUEMA_VERSION,
    cargar,
    comparar,
    comparar_detallado,
    comparar_observaciones,
    guardar,
    normalizar,
    resumen,
    validar,
    verdad_vacia,
)

RAIZ = Path(__file__).resolve().parents[1]
REAL = (
    Path.home()
    / ".fenix-academico"
    / "proyectos"
    / "02-derecho-civil-i-unlp"
    / "work"
    / "parsed.json"
)


def _verdad(documento: str = "demo") -> dict:
    return verdad_vacia(documento, "demo")


def _cita(texto: str, categoria: str = "general") -> dict:
    return {"texto": texto, "categoria": categoria, "paginas": ""}


def _nodo(
    tipo: str,
    titulo: str,
    hijos: list[dict] | None = None,
    citas: list[dict] | None = None,
) -> dict:
    return {
        "tipo": tipo,
        "titulo": titulo,
        "citas": citas or [],
        "hijos": hijos or [],
    }


def _parsed_de(verdad: dict) -> dict:
    """Convierte una plantilla en un ``parsed.json`` equivalente (3 niveles).

    El parser real solo anida ``unidades`` → ``puntos`` → ``subpuntos``; los
    niveles más profundos de la plantilla no se representan.
    """
    parsed = {"metadatos": {}, "citas": [], "unidades": []}
    for indice, nodo in enumerate(verdad.get("nodos") or []):
        unidad = {
            "numero": indice + 1,
            "titulo": nodo.get("titulo", ""),
            "citas": list(nodo.get("citas") or []),
            "puntos": [],
        }
        parsed["unidades"].append(unidad)
        for posicion, punto in enumerate(nodo.get("hijos") or []):
            item = {
                "codigo": f"{indice + 1}.{posicion + 1}",
                "titulo": punto.get("titulo", ""),
                "citas": list(punto.get("citas") or []),
                "subpuntos": [],
            }
            unidad["puntos"].append(item)
            for numero, sub in enumerate(punto.get("hijos") or []):
                item["subpuntos"].append(
                    {
                        "codigo": f"{indice + 1}.{posicion + 1}.{numero + 1}",
                        "titulo": sub.get("titulo", ""),
                        "citas": list(sub.get("citas") or []),
                    }
                )
    return parsed


def _v1_minima() -> dict:
    """Plantilla v1 con los tres niveles y citas en cada uno."""
    return {
        "esquema": 1,
        "documento": "programa.pdf",
        "proyecto": "demo",
        "metadatos": {"catedra": "2"},
        "formato": "bolilla",
        "unidades": [
            {
                "tipo": "bolilla",
                "titulo": "Bolilla I",
                "citas": [_cita("Manual de la bolilla", "obligatoria")],
                "puntos": [
                    {
                        "titulo": "1.1 La ley",
                        "citas": [_cita("Cita del punto", "general")],
                        "subpuntos": [
                            {
                                "titulo": "1.1.1 Fuentes",
                                "citas": [_cita("Cita del subpunto", "especifica")],
                            }
                        ],
                    }
                ],
            }
        ],
        "citas_generales": [_cita("Cita general", "general")],
        "provenance": {"fecha": "", "autor": "SOVEREIGN", "nota": ""},
    }


def _ejecutar_cli(home: Path, *argumentos: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(RAIZ / "tools" / "verdad.py"), *argumentos],
        capture_output=True,
        text=True,
        env={**os.environ, "FENIX_HOME": str(home)},
        cwd=RAIZ,
        check=False,
    )


# ---------------------------------------------------------------------------
# Esquema y validación
# ---------------------------------------------------------------------------


def test_esquema_vacio_valido():
    plantilla = verdad_vacia("02-derecho", "02-derecho")
    assert plantilla["esquema"] == ESQUEMA_VERSION == 2
    assert plantilla["formato"] == "unidad"
    assert plantilla["nodos"] == []
    assert plantilla["observaciones"] == ""
    assert plantilla["provenance"]["autor"] == "SOVEREIGN"
    assert "unidades" not in plantilla
    assert validar(plantilla) == []


def test_validar_detecta_titulo_vacio():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "   ")]
    errores = validar(plantilla)
    assert any("nodos[0].titulo" in error for error in errores)


def test_validar_detecta_tipo_vacio_y_no_lo_limita_a_una_lista():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("", "Unidad I")]
    errores = validar(plantilla)
    assert any("nodos[0].tipo" in error for error in errores)

    # Cualquier texto es un tipo válido: no hay lista cerrada.
    plantilla["nodos"] = [_nodo("materia cuántica", "Unidad I")]
    assert validar(plantilla) == []


def test_validar_detecta_categoria_invalida():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo("unidad", "Unidad I", citas=[_cita("Obra", "imprescindible")])
    ]
    errores = validar(plantilla)
    assert any("categoria" in error and "imprescindible" in error for error in errores)


def test_validar_detecta_ciclo_imposible():
    plantilla = _verdad()
    unidad = _nodo("unidad", "Unidad I")
    unidad["hijos"].append(unidad)  # el objeto se contiene a sí mismo
    plantilla["nodos"] = [unidad]
    errores = validar(plantilla)
    assert any("ciclo" in error for error in errores)


def test_validar_detecta_ciclo_en_v1_antes_de_convertir():
    unidad = _nodo("unidad", "Unidad I")
    unidad["puntos"] = [unidad]  # forma v1 con ciclo
    plantilla = _v1_minima()
    plantilla["unidades"] = [unidad]
    errores = validar(plantilla)
    assert any("ciclo" in error for error in errores)


def test_validar_detecta_esquema_incorrecto():
    plantilla = _verdad()
    plantilla["esquema"] = 3
    errores = validar(plantilla)
    assert any("esquema" in error for error in errores)


def test_validar_tres_y_cuatro_niveles_y_tipos_libres():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[
                _nodo(
                    "unidad",
                    "Unidad I",
                    hijos=[
                        _nodo(
                            "punto",
                            "Punto 1",
                            hijos=[
                                _nodo(
                                    "subpunto",
                                    "Sub 1",
                                    hijos=[_nodo("inciso inventado", "Inciso a")],
                                )
                            ],
                        )
                    ],
                )
            ],
        )
    ]
    assert validar(plantilla) == []
    assert plantilla["nodos"][0]["tipo"] == "bloque temático"


# ---------------------------------------------------------------------------
# Migración v1 -> v2
# ---------------------------------------------------------------------------


def test_v1_a_v2_conserva_arbol_tipos_y_citas():
    plantilla = cargar_de_dict(_v1_minima())
    assert plantilla["esquema"] == 2
    assert "unidades" not in plantilla
    assert plantilla["formato"] == "bolilla"
    assert len(plantilla["nodos"]) == 1
    bolilla = plantilla["nodos"][0]
    assert bolilla["tipo"] == "bolilla"
    assert bolilla["titulo"] == "Bolilla I"
    assert [c["texto"] for c in bolilla["citas"]] == ["Manual de la bolilla"]
    punto = bolilla["hijos"][0]
    assert punto["tipo"] == "punto"
    assert punto["titulo"] == "1.1 La ley"
    assert [c["texto"] for c in punto["citas"]] == ["Cita del punto"]
    sub = punto["hijos"][0]
    assert sub["tipo"] == "subpunto"
    assert sub["titulo"] == "1.1.1 Fuentes"
    assert [c["categoria"] for c in sub["citas"]] == ["especifica"]
    assert plantilla["citas_generales"][0]["texto"] == "Cita general"


def cargar_de_dict(datos: dict) -> dict:
    """Pasa por ``cargar`` usando un archivo temporal (misma ruta de código)."""
    import tempfile

    with tempfile.TemporaryDirectory() as carpeta:
        ruta = Path(carpeta) / "verdad.json"
        ruta.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        return cargar(ruta)


def test_cargar_v1_y_guardar_lo_escribe_v2(tmp_path: Path):
    ruta = tmp_path / "verdad.json"
    ruta.write_text(json.dumps(_v1_minima(), ensure_ascii=False), encoding="utf-8")
    plantilla = cargar(ruta)
    assert validar(plantilla) == []

    guardar(plantilla, ruta)
    crudo = json.loads(ruta.read_text(encoding="utf-8"))
    assert crudo["esquema"] == 2
    assert "unidades" not in crudo
    assert crudo["nodos"][0]["hijos"][0]["hijos"][0]["titulo"] == "1.1.1 Fuentes"
    assert cargar(ruta) == plantilla


def test_guardar_una_v1_en_memoria_escribe_v2(tmp_path: Path):
    destino = tmp_path / "verdad.json"
    guardar(_v1_minima(), destino)
    crudo = json.loads(destino.read_text(encoding="utf-8"))
    assert crudo["esquema"] == 2
    assert crudo["nodos"][0]["tipo"] == "bolilla"


# ---------------------------------------------------------------------------
# Lectura y escritura
# ---------------------------------------------------------------------------


def test_guardar_y_cargar_ida_y_vuelta(tmp_path: Path):
    plantilla = _verdad()
    plantilla["metadatos"]["catedra"] = "2"
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            hijos=[
                _nodo(
                    "punto",
                    "1.1 La ley",
                    citas=[_cita("Obra", "obligatoria")],
                )
            ],
        )
    ]
    destino = tmp_path / "verdad" / "verdad.json"
    assert guardar(plantilla, destino) == destino
    cargada = cargar(destino)
    assert cargada == plantilla
    assert json.loads(destino.read_text(encoding="utf-8"))["esquema"] == 2
    assert list(destino.parent.glob("*.tmp")) == []


def test_guardar_invalido_no_pisa_el_archivo(tmp_path: Path):
    destino = tmp_path / "verdad.json"
    guardar(_verdad(), destino)
    original = destino.read_text(encoding="utf-8")
    rota = _verdad()
    rota["nodos"] = [_nodo("unidad", "")]
    with pytest.raises(ValueError, match="no es válida"):
        guardar(rota, destino)
    assert destino.read_text(encoding="utf-8") == original


def test_cargar_invalido_lanza_value_error(tmp_path: Path):
    destino = tmp_path / "verdad.json"
    rota = _verdad()
    rota["nodos"] = [_nodo("unidad", "Unidad I", citas=[_cita("Obra", "rara")])]
    destino.write_text(json.dumps(rota, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="categor"):
        cargar(destino)


# ---------------------------------------------------------------------------
# Comparación
# ---------------------------------------------------------------------------


def test_comparar_copia_exacta_sin_diferencias():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            citas=[_cita("Manual", "general")],
            hijos=[
                _nodo(
                    "punto",
                    "La ley",
                    hijos=[_nodo("subpunto", "Fuentes", citas=[_cita("Obra", "obligatoria")])],
                )
            ],
        )
    ]
    assert comparar(plantilla, _parsed_de(plantilla)) == []


def test_comparar_detecta_falta():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad I"), _nodo("unidad", "Unidad II")]
    parsed = _parsed_de(plantilla)
    parsed["unidades"] = parsed["unidades"][:1]
    diffs = comparar(plantilla, parsed)
    assert [(dif["tipo"], dif["detalle"]) for dif in diffs] == [
        ("falta", "no aparece en el parser")
    ]
    assert diffs[0]["nivel"] == "unidad"
    assert diffs[0]["esperado"] == "Unidad II"


def test_comparar_detecta_sobra():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad I")]
    parsed = _parsed_de(plantilla)
    parsed["unidades"].append({"numero": 2, "titulo": "Unidad II", "puntos": [], "citas": []})
    diffs = comparar(plantilla, parsed)
    assert [(dif["tipo"], dif["obtenido"]) for dif in diffs] == [("sobra", "Unidad II")]


def test_comparar_texto_truncado():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo("unidad", "Unidad I", hijos=[_nodo("punto", "Derecho civil parte general")])
    ]
    parsed = _parsed_de(plantilla)
    parsed["unidades"][0]["puntos"][0]["titulo"] = "Derecho civil"
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "punto"
    assert diffs[0]["detalle"] == "truncado"


def test_comparar_en_niveles_profundos_usa_contexto_por_tipo():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[
                _nodo(
                    "unidad",
                    "Unidad 1",
                    hijos=[
                        _nodo(
                            "punto",
                            "Punto 1",
                            hijos=[
                                _nodo(
                                    "subpunto",
                                    "Sub 1",
                                    hijos=[_nodo("inciso", "Literal a")],
                                )
                            ],
                        )
                    ],
                )
            ],
        )
    ]
    # El parser no modela el bloque: la unidad, el punto y el subpunto se
    # comparan por su tipo. El «inciso» libre se compara como nodo genérico.
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad 1",
                "puntos": [
                    {
                        "codigo": "1.1",
                        "titulo": "Punto 1",
                        "subpuntos": [
                            {
                                "codigo": "1.1.1",
                                "titulo": "Sub 1",
                                "subpuntos": [{"codigo": "1.1.1.1", "titulo": "Literal z"}],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    diffs = comparar(plantilla, parsed)
    textos = [dif for dif in diffs if dif["tipo"] == "texto"]
    assert len(textos) == 1
    assert textos[0]["nivel"] == "nodo"
    assert textos[0]["contexto"] == "B1 · U1 · P1 · S1 · N1"
    assert textos[0]["esperado"] == "Literal a"
    assert textos[0]["obtenido"] == "Literal z"
    # El bloque se informa una sola vez y no genera faltas.
    bloques = [dif for dif in diffs if dif["tipo"] == "nivel_no_modelado"]
    assert len(bloques) == 1
    assert bloques[0]["nivel"] == "bloque temático"
    assert [dif for dif in diffs if dif["tipo"] in ("falta", "sobra")] == []

    parsed["unidades"][0]["puntos"][0]["subpuntos"][0]["subpuntos"][0]["titulo"] = "Literal a"
    diffs = comparar(plantilla, parsed)
    assert [dif for dif in diffs if dif["tipo"] != "nivel_no_modelado"] == []


def test_comparar_fusion_de_dos_citas_en_una():
    plantilla = _verdad()
    plantilla["citas_generales"] = [
        _cita("Derecho civil", "general"),
        _cita("Parte general", "general"),
    ]
    parsed = {
        "unidades": [],
        "metadatos": {},
        "citas": [
            {
                "cruda": "Derecho civil. Parte general",
                "categoria": "general",
                "alcance_nodo": {"tipo": "general", "codigo": None},
            }
        ],
    }
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "fusion"
    assert diffs[0]["nivel"] == "cita"


def test_comparar_partido_de_un_punto_en_dos():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            hijos=[_nodo("punto", "El derecho de familia y las sucesiones")],
        )
    ]
    # Dos fragmentos que juntos cubren el punto: ninguno es una truncación
    # aceptable por sí solo, así que se informa «partido» y no falta/sobra.
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [
                    {"codigo": "1.1", "titulo": "Derecho de familia"},
                    {"codigo": "1.2", "titulo": "Las sucesiones"},
                ],
            }
        ],
        "metadatos": {},
        "citas": [],
    }
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "partido"
    assert diffs[0]["nivel"] == "punto"


def test_comparar_orden_invertido():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad I"), _nodo("unidad", "Unidad II")]
    parsed = _parsed_de(plantilla)
    parsed["unidades"] = list(reversed(parsed["unidades"]))
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 2
    assert {dif["tipo"] for dif in diffs} == {"orden"}
    assert {dif["nivel"] for dif in diffs} == {"unidad"}


def test_comparar_metadato_distinto():
    plantilla = _verdad()
    plantilla["metadatos"]["anio"] = "2015"
    parsed = {"unidades": [], "citas": [], "metadatos": {"anio_documento": "2016"}}
    diffs = comparar(plantilla, parsed)
    assert [(dif["tipo"], dif["nivel"], dif["contexto"]) for dif in diffs] == [
        ("meta", "metadato", "anio")
    ]
    assert diffs[0]["esperado"] == "2015"
    assert diffs[0]["obtenido"] == "2016"


def test_observaciones_no_generan_diferencias():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad I")]
    plantilla["observaciones"] = "Ojo: el parser no separa los anexos.\nRevisar citas 12-15."
    parsed = _parsed_de(plantilla)
    assert comparar(plantilla, parsed) == []
    assert resumen(comparar(plantilla, parsed))["total"] == 0

    # El aviso informativo existe, pero no es una diferencia estructural.
    nota = comparar_observaciones(plantilla, parsed)
    assert "no comparadas como estructura" in nota
    assert nota.split(": ", 1)[1].startswith("Ojo:")

    plantilla["observaciones"] = ""
    assert comparar_observaciones(plantilla, parsed) == ""


def test_normalizacion_de_marcadores_sin_falso_positivo():
    assert normalizar("1.1. La ley") == normalizar("1.1 La ley")
    assert normalizar("1.- La ley") == "la ley"
    assert normalizar("a) Fuentes") == "fuentes"
    assert normalizar("IV Introducción") == "introduccion"
    assert normalizar("La ley.") == "la ley"
    assert normalizar("2015 Régimen") == "2015 regimen"

    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "UNIDAD I",
            hijos=[
                _nodo("punto", "1.1. La ley"),
                _nodo("punto", "a) Fuentes"),
                _nodo("punto", "1.- Objeto"),
            ],
        )
    ]
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [
                    {"codigo": "1.1", "titulo": "1.1 La ley"},
                    {"codigo": "1.2", "titulo": "Fuentes"},
                    {"codigo": "1.3", "titulo": "Objeto"},
                ],
            }
        ],
        "metadatos": {},
        "citas": [],
    }
    assert comparar(plantilla, parsed) == []


def test_normalizacion_de_acentos():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Aplicación e interpretación",
            hijos=[_nodo("punto", "Evolución histórica")],
        )
    ]
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Aplicacion e interpretacion",
                "puntos": [{"codigo": "1.1", "titulo": "Evolucion historica"}],
            }
        ],
        "metadatos": {},
        "citas": [],
    }
    assert comparar(plantilla, parsed) == []


def _parsed_con_titulos(*titulos: str) -> dict:
    return {
        "unidades": [
            {"numero": indice + 1, "titulo": titulo, "puntos": [], "citas": []}
            for indice, titulo in enumerate(titulos)
        ],
        "citas": [],
        "metadatos": {},
    }


def test_rotulo_contenedor_solo_en_la_plantilla_no_es_diferencia():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo("unidad", "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva")
    ]
    parsed = _parsed_con_titulos("El Trabajo Social Comunitario. Una perspectiva")
    assert comparar(plantilla, parsed) == []


def test_rotulo_contenedor_en_ambos_lados_no_es_diferencia():
    titulo = "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva"
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", titulo)]
    assert comparar(plantilla, _parsed_con_titulos(titulo)) == []


def test_rotulo_agregado_por_el_parser_sigue_siendo_texto():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "El Trabajo Social Comunitario. Una perspectiva")]
    parsed = _parsed_con_titulos(
        "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva"
    )
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "unidad"


def test_rotulo_distinto_del_parser_no_se_tapa():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "UNIDAD IV: El Trabajo Social Comunitario")]
    parsed = _parsed_con_titulos("BOLILLA IV: El Trabajo Social Comunitario")
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"


def test_unidad_sin_numeral_ni_dos_puntos_no_se_recorta():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad de análisis de datos")]
    parsed = _parsed_con_titulos("de análisis de datos")
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"


def test_plantilla_vacia_no_produce_ruido():
    parsed = {
        "unidades": [{"numero": 1, "titulo": "Cualquier cosa", "puntos": []}],
        "citas": [{"cruda": "Una cita", "categoria": "general"}],
        "metadatos": {"universidad": "UNLP"},
    }
    assert comparar(_verdad(), parsed) == []


def test_cita_falta_con_contexto():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            citas=[_cita("Manual de derecho civil", "obligatoria")],
        )
    ]
    parsed = _parsed_de(plantilla)
    parsed["unidades"][0]["citas"] = []
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "falta"
    assert diffs[0]["nivel"] == "cita"
    assert diffs[0]["contexto"].startswith("U1")
    assert diffs[0]["esperado"] == "Manual de derecho civil"


def test_categoria_de_cita_distinta():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            citas=[_cita("Manual de derecho civil", "obligatoria")],
        )
    ]
    parsed = _parsed_de(plantilla)
    parsed["unidades"][0]["citas"] = [_cita("Manual de derecho civil", "general")]
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "cita"
    assert diffs[0]["detalle"].startswith("categoría esperada")


def test_resumen_cuenta_tipos_y_niveles_libres():
    diffs = [
        {"tipo": "falta", "nivel": "unidad"},
        {"tipo": "falta", "nivel": "unidad"},
        {"tipo": "sobra", "nivel": "cita"},
        {"tipo": "texto", "nivel": "bloque temático"},
    ]
    totales = resumen(diffs)
    assert totales["total"] == 4
    assert totales["por_tipo"]["falta"] == 2
    assert totales["por_tipo"]["meta"] == 0
    assert totales["por_nivel"]["unidad"] == 2
    assert totales["por_nivel"]["cita"] == 1
    assert totales["por_nivel"]["bloque temático"] == 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_nuevo_validar_y_no_pisa(tmp_path: Path):
    home = tmp_path / "home"
    proceso = _ejecutar_cli(home, "nuevo", "demo")
    assert proceso.returncode == 0, proceso.stderr
    destino = home / "proyectos" / "demo" / "verdad" / "verdad.json"
    assert destino.is_file()
    assert json.loads(destino.read_text(encoding="utf-8"))["esquema"] == 2

    proceso = _ejecutar_cli(home, "validar", str(destino))
    assert proceso.returncode == 0
    assert "OK" in proceso.stdout

    proceso = _ejecutar_cli(home, "nuevo", "demo")
    assert proceso.returncode == 1
    assert "ya existe" in proceso.stdout

    proceso = _ejecutar_cli(home, "nuevo", "demo", "--forzar")
    assert proceso.returncode == 0


def test_cli_validar_acepta_v1(tmp_path: Path):
    ruta = tmp_path / "v1.json"
    ruta.write_text(json.dumps(_v1_minima(), ensure_ascii=False), encoding="utf-8")
    proceso = _ejecutar_cli(tmp_path / "home", "validar", str(ruta))
    assert proceso.returncode == 0, proceso.stdout
    assert "OK" in proceso.stdout


def test_cli_arbol_muestra_jerarquia(tmp_path: Path):
    home = tmp_path / "home"
    verdad_ruta = home / "proyectos" / "demo" / "verdad" / "verdad.json"
    verdad_ruta.parent.mkdir(parents=True)
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[_nodo("unidad", "Unidad I", hijos=[_nodo("punto", "Punto 1")])],
        )
    ]
    guardar(plantilla, verdad_ruta)
    proceso = _ejecutar_cli(home, "arbol", "demo")
    assert proceso.returncode == 0, proceso.stderr
    lineas = [linea for linea in proceso.stdout.splitlines() if linea.strip()]
    assert lineas[1].startswith("bloque temático: Bloque I")
    assert lineas[2].startswith("  unidad: Unidad I")
    assert lineas[3].startswith("    punto: Punto 1")


def test_cli_comparar_imprime_arbol_y_diferencias(tmp_path: Path):
    home = tmp_path / "home"
    trabajo = home / "proyectos" / "demo" / "work"
    trabajo.mkdir(parents=True)
    (trabajo / "parsed.json").write_text(
        json.dumps({"unidades": [], "citas": [], "metadatos": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    verdad_ruta = home / "proyectos" / "demo" / "verdad" / "verdad.json"

    assert _ejecutar_cli(home, "nuevo", "demo").returncode == 0
    proceso = _ejecutar_cli(home, "comparar", "demo")
    assert proceso.returncode == 0
    assert "sin diferencias" in proceso.stdout

    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "Unidad I")]
    guardar(plantilla, verdad_ruta)
    proceso = _ejecutar_cli(home, "comparar", "demo")
    assert proceso.returncode == 1
    assert "árbol de la plantilla" in proceso.stdout
    assert "unidad: Unidad I" in proceso.stdout
    assert "falta" in proceso.stdout

    verdad_ruta.unlink()
    proceso = _ejecutar_cli(home, "comparar", "demo")
    assert proceso.returncode == 2
    assert "falta la plantilla" in proceso.stdout


# ---------------------------------------------------------------------------
# Caso real mínimo (02-derecho-civil-i-unlp)
# ---------------------------------------------------------------------------

CITAS_REALES = [
    (
        "CÓDIGO CIVIL y COMERCIAL de la NACIÓN. Comentado, Director: "
        "Ricardo Luis Lorenzetti. Editorial Rubinzal Culzoni- 2014"
    ),
    (
        "CÓDIGO CIVIL y COMERCIAL Comentado de la Nación - Directores Julio César "
        "Rivera y Graciela Medina.- Editorial La Ley- 2014"
    ),
]


def _verdad_minima_02() -> dict:
    plantilla = verdad_vacia("02-derecho-civil-I-unlp", "02-derecho-civil-i-unlp")
    plantilla["metadatos"].update(
        {
            "tipo_documento": "programa",
            "institucion": "Universidad Nacional de La Plata",
            "facultad": "Facultad de Ciencias Jurídicas y Sociales",
            "catedra": "2",
            "anio": "2015",
            "regimen": "semestral",
        }
    )
    plantilla["nodos"] = [
        _nodo("bolilla", "Bolilla I", hijos=[_nodo("punto", "El Derecho objetivo")]),
        _nodo(
            "bolilla",
            "Bolilla II",
            hijos=[_nodo("punto", "Aplicación e interpretación de la ley")],
        ),
        _nodo(
            "bolilla",
            "Bolilla III",
            hijos=[_nodo("punto", "El sujeto de la relación jurídica")],
        ),
    ]
    plantilla["citas_generales"] = [_cita(texto, "general") for texto in CITAS_REALES]
    return plantilla


@pytest.mark.skipif(not REAL.is_file(), reason="sin parsed.json real de 02-derecho en esta máquina")
def test_caso_real_02_derecho_no_explota():
    parsed = json.loads(REAL.read_text(encoding="utf-8"))
    plantilla = _verdad_minima_02()
    assert validar(plantilla) == []

    diffs = comparar(plantilla, parsed)
    totales = resumen(diffs)

    assert isinstance(diffs, list)
    assert totales["total"] == len(diffs)
    assert all(
        set(dif) == {"tipo", "nivel", "esperado", "obtenido", "contexto", "pagina", "detalle"}
        for dif in diffs
    )
    assert all(
        dif["tipo"] in {"falta", "sobra", "fusion", "partido", "texto", "orden", "meta"}
        for dif in diffs
    )
    # Las bolillas IV a XVI del parser no están declaradas en la plantilla:
    # son sobrantes para esta verdad mínima (el parser sí las encontró).
    sobras_unidad = [
        dif for dif in diffs if dif["tipo"] == "sobra" and dif["nivel"] == "unidad"
    ]
    assert len(sobras_unidad) == 13
    # Las dos citas generales de la plantilla se reconocen (no hay faltas).
    faltas_cita = [dif for dif in diffs if dif["nivel"] == "cita" and dif["tipo"] == "falta"]
    assert faltas_cita == []
    # Los metadatos declarados coinciden.
    assert [dif for dif in diffs if dif["tipo"] == "meta"] == []


def test_guardar_deja_un_unico_archivo_sin_temporales(tmp_path):
    """Una plantilla por documento: guardar no deja .tmp ni copias."""
    from fenix_engine.verdad import guardar, verdad_vacia

    destino = tmp_path / "verdad.json"
    guardar(verdad_vacia("doc.pdf", "doc"), destino)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["verdad.json"]
    # Guardar dos veces tampoco acumula nada.
    guardar(verdad_vacia("doc.pdf", "doc"), destino)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["verdad.json"]


# ----------------------------------------- pertenece_a múltiple (citas)
def _nodo_con_id(tipo: str, titulo: str, id_nodo: str, citas=None) -> dict:
    nodo = _nodo(tipo, titulo, citas=citas)
    nodo["id"] = id_nodo
    return nodo


def _cita_con_refs(texto: str, categoria: str, refs: list[str]) -> dict:
    cita = _cita(texto, categoria)
    cita["pertenece_a"] = list(refs)
    return cita


def _parser_dos_unidades(citas_unidad_2: list[dict]) -> dict:
    return {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {"numero": 1, "titulo": "Unidad I", "citas": [], "puntos": []},
            {"numero": 2, "titulo": "Unidad II", "citas": citas_unidad_2, "puntos": []},
        ],
    }


def test_cita_con_dos_nodos_cuenta_como_presente_y_no_se_duplica():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo_con_id(
            "unidad",
            "Unidad I",
            "n1",
            citas=[_cita_con_refs("Obra compartida", "obligatoria", ["n1", "n2"])],
        ),
        _nodo_con_id("unidad", "Unidad II", "n2"),
    ]
    # El parser la encontró en la otra unidad de las que declara la plantilla:
    # cuenta como presente y no aparece como falta ni como sobra.
    parsed = _parser_dos_unidades([_cita("Obra compartida", "obligatoria")])
    assert comparar(plantilla, parsed) == []

    # Si la plantilla repite la misma cita en los dos nodos, se compara una vez.
    plantilla["nodos"][1]["citas"] = [
        _cita_con_refs("Obra compartida", "obligatoria", ["n1", "n2"])
    ]
    parsed = _parser_dos_unidades([])
    diffs = comparar(plantilla, parsed)
    assert [dif["tipo"] for dif in diffs] == ["falta"]
    assert diffs[0]["esperado"] == "Obra compartida"


def test_cita_con_referencia_inexistente_se_reporta():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo_con_id(
            "unidad",
            "Unidad I",
            "n1",
            citas=[_cita_con_refs("Obra del programa", "general", ["n1", "n99"])],
        )
    ]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "citas": [_cita("Obra del programa", "general")],
                "puntos": [],
            }
        ],
    }
    diffs = comparar(plantilla, parsed)
    assert [dif["tipo"] for dif in diffs] == ["referencia_inexistente"]
    assert diffs[0]["nivel"] == "cita"
    assert diffs[0]["obtenido"] == "n99"
    assert diffs[0]["esperado"] == "Obra del programa"
    assert "n99" in diffs[0]["detalle"]
    assert resumen(diffs)["por_tipo"]["referencia_inexistente"] == 1


# ---------------------------------------------------------------------------
# Dos pasadas: tabla por tipo y jerarquía informativa
# ---------------------------------------------------------------------------


def _fila(tabla: list[dict], tipo: str) -> dict:
    return next(fila for fila in tabla if fila["tipo"] == tipo)


def test_bloque_que_envuelve_unidades_no_marca_faltas():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[_nodo("unidad", "Unidad I"), _nodo("unidad", "Unidad II")],
        )
    ]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {"numero": 1, "titulo": "Unidad I", "puntos": []},
            {"numero": 2, "titulo": "Unidad II", "puntos": []},
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    fila = _fila(detalle["tabla"], "unidad")
    assert (fila["plantilla"], fila["parser"]) == (2, 2)
    assert (fila["coinciden"], fila["faltan"], fila["sobran"]) == (2, 0, 0)
    assert detalle["coincidencias"]["unidad"] == 2

    bloque = _fila(detalle["tabla"], "bloque temático")
    assert bloque["modelado"] is False
    assert bloque["faltan"] == 0
    assert not [
        dif
        for dif in detalle["diferencias"]
        if dif["tipo"] == "falta" and dif["nivel"] == "unidad"
    ]
    assert len(
        [dif for dif in detalle["diferencias"] if dif["tipo"] == "nivel_no_modelado"]
    ) == 1


def test_unidad_que_contiene_bloques_compara_sus_hijos_por_tipo():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            hijos=[
                _nodo(
                    "bloque temático",
                    "Bloque A",
                    hijos=[_nodo("punto", "Punto 1")],
                )
            ],
        )
    ]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [{"codigo": "1.1", "titulo": "Punto 1"}],
            }
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    for tipo, total in (("unidad", 1), ("punto", 1)):
        fila = _fila(detalle["tabla"], tipo)
        assert (fila["plantilla"], fila["coinciden"], fila["faltan"]) == (total, total, 0)
    assert _fila(detalle["tabla"], "bloque temático")["modelado"] is False
    assert [dif for dif in detalle["diferencias"] if dif["tipo"] in ("falta", "sobra")] == []


def test_objetivos_del_parser_sobran_como_puntos():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            hijos=[_nodo("punto", "Tema A"), _nodo("punto", "Tema B")],
        )
    ]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [
                    {"codigo": "1.1", "titulo": "Objetivo 1"},
                    {"codigo": "1.2", "titulo": "Objetivo 2"},
                    {"codigo": "1.3", "titulo": "Objetivo 3"},
                    {"codigo": "1.4", "titulo": "Tema A"},
                    {"codigo": "1.5", "titulo": "Tema B"},
                ],
            }
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    fila = _fila(detalle["tabla"], "punto")
    assert (fila["plantilla"], fila["parser"]) == (2, 5)
    assert (fila["coinciden"], fila["faltan"], fila["sobran"]) == (2, 0, 3)
    sobras = [dif for dif in detalle["diferencias"] if dif["tipo"] == "sobra"]
    assert {dif["obtenido"] for dif in sobras} == {"Objetivo 1", "Objetivo 2", "Objetivo 3"}


def test_empate_de_similitud_desempata_por_orden():
    plantilla = _verdad()
    plantilla["nodos"] = [_nodo("unidad", "abcdefghij klm")]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {"numero": 1, "titulo": "abcdefghij kln", "puntos": []},
            {"numero": 2, "titulo": "abcdefghij klo", "puntos": []},
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    assert detalle["coincidencias"]["unidad"] == 1
    sobras = [dif for dif in detalle["diferencias"] if dif["tipo"] == "sobra"]
    assert [dif["obtenido"] for dif in sobras] == ["abcdefghij klo"]


def test_tabla_cuenta_la_fusion_como_una_coincidencia():
    plantilla = _verdad()
    plantilla["citas_generales"] = [
        _cita("Derecho civil", "general"),
        _cita("Parte general", "general"),
    ]
    parsed = {
        "metadatos": {},
        "unidades": [],
        "citas": [
            {
                "cruda": "Derecho civil. Parte general",
                "categoria": "general",
                "alcance_nodo": {"tipo": "general", "codigo": None},
            }
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    fila = _fila(detalle["tabla"], "cita")
    assert (fila["plantilla"], fila["parser"]) == (2, 1)
    assert (fila["coinciden"], fila["faltan"], fila["sobran"]) == (1, 1, 0)
    assert [dif["tipo"] for dif in detalle["diferencias"]] == ["fusion"]


def test_resumen_distingue_coincidencias_de_diferencias():
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[_nodo("unidad", "Unidad I", hijos=[_nodo("punto", "Tema A")])],
        )
    ]
    parsed = {
        "metadatos": {},
        "citas": [],
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [{"codigo": "1.1", "titulo": "Tema A"}],
            }
        ],
    }
    detalle = comparar_detallado(plantilla, parsed)
    totales = detalle["resumen"]
    assert totales["coincidencias"] == {"unidad": 1, "punto": 1}
    assert totales["diferencias"] == {"nivel_no_modelado": 1}
    assert totales["informativas"]["jerarquia_distinta"] == 0


FILOSOFIA = (
    Path.home()
    / ".fenix-academico"
    / "proyectos"
    / "01-filosofia-social-2026-programa"
)


@pytest.mark.skipif(
    not (FILOSOFIA / "verdad" / "verdad.json").is_file()
    or not (FILOSOFIA / "work" / "parsed.json").is_file(),
    reason="sin el caso Filosofía en esta máquina",
)
def test_caso_real_filosofia_por_tipo_y_sin_falsas_faltas():
    plantilla = cargar(FILOSOFIA / "verdad" / "verdad.json")
    parsed = json.loads((FILOSOFIA / "work" / "parsed.json").read_text(encoding="utf-8"))
    detalle = comparar_detallado(plantilla, parsed)
    filas = {fila["tipo"]: fila for fila in detalle["tabla"]}

    assert (filas["unidad"]["plantilla"], filas["unidad"]["parser"]) == (4, 4)
    assert (filas["unidad"]["coinciden"], filas["unidad"]["faltan"]) == (4, 0)
    assert (filas["punto"]["plantilla"], filas["punto"]["parser"]) == (16, 26)
    assert (filas["punto"]["coinciden"], filas["punto"]["faltan"]) == (15, 1)
    assert filas["punto"]["sobran"] == 11
    # La plantilla real quedó con 47 citas tras una edición de la sesión.
    assert (filas["cita"]["plantilla"], filas["cita"]["parser"]) == (47, 49)
    assert (filas["cita"]["coinciden"], filas["cita"]["faltan"]) == (47, 0)
    assert filas["cita"]["sobran"] == 2

    # El bloque no modelado se informa una sola vez y no produce faltas.
    assert filas["bloque temático"]["modelado"] is False
    assert filas["bloque temático"]["plantilla"] == 2
    assert len(
        [dif for dif in detalle["diferencias"] if dif["tipo"] == "nivel_no_modelado"]
    ) == 1
    assert not [
        dif
        for dif in detalle["diferencias"]
        if dif["tipo"] == "falta" and dif["nivel"] in ("bloque temático",)
    ]
    assert detalle["resumen"]["coincidencias"] == {
        "unidad": 4,
        "punto": 15,
        "cita": 47,
    }


def test_cli_comparar_imprime_primero_la_tabla_por_tipo(tmp_path: Path):
    home = tmp_path / "home"
    trabajo = home / "proyectos" / "demo" / "work"
    trabajo.mkdir(parents=True)
    (trabajo / "parsed.json").write_text(
        json.dumps(
            {
                "metadatos": {},
                "citas": [],
                "unidades": [
                    {
                        "numero": 1,
                        "titulo": "Unidad I",
                        "puntos": [{"codigo": "1.1", "titulo": "Tema A"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    plantilla = _verdad()
    plantilla["nodos"] = [
        _nodo(
            "bloque temático",
            "Bloque I",
            hijos=[_nodo("unidad", "Unidad I", hijos=[_nodo("punto", "Tema A")])],
        )
    ]
    guardar(plantilla, home / "proyectos" / "demo" / "verdad" / "verdad.json")

    proceso = _ejecutar_cli(home, "comparar", "demo")
    assert proceso.returncode == 1, proceso.stderr
    salida = proceso.stdout
    assert salida.index("por tipo:") < salida.index("TIPO  ")
    for columna in ("PLANTILLA", "PARSER", "COINCIDEN", "FALTAN", "SOBRAN"):
        assert columna in salida
    assert "bloque temático *" in salida
    assert "nivel que el parser no modela" in salida
    assert "nivel_no_modelado" in salida

    proceso = _ejecutar_cli(home, "comparar", "demo", "--json")
    datos = json.loads(proceso.stdout)
    assert datos["tabla"][1]["tipo"] == "unidad"
    assert datos["coincidencias"] == {"unidad": 1, "punto": 1}


# ---------------------------------------------------------------------------
# Nota opcional y año de cursada
# ---------------------------------------------------------------------------


def test_validar_acepta_nota_texto_y_rechaza_no_texto():
    from fenix_engine.verdad import normalizar_anio_cursada

    assert normalizar_anio_cursada("") == ""
    verdad = _verdad()
    verdad["nodos"] = [
        _nodo("unidad", "Unidad I", citas=[_cita("Obra")]),
    ]
    verdad["nodos"][0]["nota"] = "revisar contra el PDF"
    verdad["nodos"][0]["citas"][0]["nota"] = "cita de la unidad"
    assert validar(verdad) == []

    verdad["nodos"][0]["nota"] = 123
    assert any("nodos[0].nota" in error for error in validar(verdad))
    verdad["nodos"][0]["nota"] = "ok"
    verdad["nodos"][0]["citas"][0]["nota"] = ["no", "texto"]
    assert any("citas[0].nota" in error for error in validar(verdad))

    sin_nota = _verdad()
    sin_nota["nodos"] = [_nodo("unidad", "Unidad I")]
    assert validar(sin_nota) == []


def test_canonico_limpia_nota_y_omite_vacia():
    from fenix_engine.verdad import _canonico

    verdad = _verdad()
    verdad["nodos"] = [
        _nodo(
            "unidad",
            "Unidad I",
            citas=[
                {**_cita("Obra"), "nota": "  con espacios  "},
                {**_cita("Otra"), "nota": "   "},
            ],
        )
    ]
    verdad["nodos"][0]["nota"] = "  nota nodo \n"
    limpia = _canonico(verdad)
    assert limpia["nodos"][0]["nota"] == "nota nodo"
    assert limpia["nodos"][0]["citas"][0]["nota"] == "con espacios"
    assert "nota" not in limpia["nodos"][0]["citas"][1]


def test_normalizar_anio_cursada_formas():
    from fenix_engine.verdad import normalizar_anio_cursada

    for formas, esperado in (
        (("tercero", "tercer", "3", "III", "3.º", "3º", "3°", "3er"), "3"),
        (("primero", "primer", "1", "I", "1ro", "1er"), "1"),
        (("quinto", "5", "V"), "5"),
        (("séptimo", "septimo", "setimo", "7", "VII"), "7"),
        (("décimo", "decimo", "10", "X"), "10"),
        (("segundo", "2", "II"), "2"),
    ):
        for forma in formas:
            assert normalizar_anio_cursada(forma) == esperado, forma
    assert normalizar_anio_cursada("  TERCERO ") == "3"
    assert normalizar_anio_cursada("raro") == "raro"
    assert normalizar_anio_cursada("  ") == ""
    assert normalizar_anio_cursada("") == ""


def test_comparar_metadato_anio_cursada_normaliza_equivalencias():
    plantilla = _verdad()
    plantilla["metadatos"]["anio_cursada"] = "tercero"
    for valor in ("3", "III", "3.º"):
        parsed = {
            "unidades": [],
            "citas": [],
            "metadatos": {"curso": valor},
        }
        assert comparar(plantilla, parsed) == [], valor
    parsed = {
        "unidades": [],
        "citas": [],
        "metadatos": {"anio_curso": "cuarto"},
    }
    diffs = comparar(plantilla, parsed)
    assert [(dif["tipo"], dif["nivel"], dif["contexto"]) for dif in diffs] == [
        ("meta", "metadato", "anio_cursada")
    ]


def test_verdad_vacia_incluye_anio_cursada_vacio():
    verdad = verdad_vacia("demo")
    assert verdad["metadatos"]["anio_cursada"] == ""
    assert "anio_cursada" in verdad["metadatos"]


def test_guardar_y_cargar_conservan_nota_y_anio_cursada(tmp_path):
    verdad = _verdad()
    verdad["metadatos"]["anio_cursada"] = "III"
    verdad["nodos"] = [
        {
            **_nodo(
                "unidad",
                "Unidad I",
                citas=[{**_cita("Obra"), "nota": "  nota de cita  "}],
            ),
            "nota": "nota de nodo",
        }
    ]
    ruta = tmp_path / "verdad.json"
    guardar(verdad, ruta)
    vuelta = cargar(ruta)
    assert vuelta["metadatos"]["anio_cursada"] == "III"
    assert vuelta["nodos"][0]["nota"] == "nota de nodo"
    assert vuelta["nodos"][0]["citas"][0]["nota"] == "nota de cita"
    assert vuelta["nodos"][0]["citas"][0]["texto"] == "Obra"


def test_niveles_estructurales_catalogo_y_normalizacion():
    from fenix_engine.verdad import (
        NIVELES_ESTRUCTURALES,
        etiqueta_nivel_estructural,
        normalizar_nivel_estructural,
    )

    etiquetas = [etiqueta for _, etiqueta in NIVELES_ESTRUCTURALES]
    assert etiquetas == [
        "TÍTULO PRINCIPAL",
        "SUBTÍTULO",
        "BLOQUE DE TEXTO NARRATIVO",
        "SECCIÓN",
        "SUBSECCIÓN",
        "APARTADO",
        "SUBAPARTADO",
        "EPÍGRAFE",
        "SUBEPÍGRAFE",
        "INCISO",
        "SUBINCISO",
        "PÁRRAFO",
        "SUBPÁRRAFO",
        "PIE DE PÁGINA",
        "ENCABEZADO",
    ]
    assert normalizar_nivel_estructural("Sección") == "seccion"
    assert normalizar_nivel_estructural("SUBSECCIÓN") == "subseccion"
    assert normalizar_nivel_estructural("pie de pagina") == "pie_pagina"
    assert normalizar_nivel_estructural("titulo_principal") == "titulo_principal"
    assert normalizar_nivel_estructural("BLOQUE DE TEXTO NARRATIVO") == (
        "bloque_texto_narrativo"
    )
    assert normalizar_nivel_estructural("") == ""
    assert normalizar_nivel_estructural("nivel raro") == ""
    assert etiqueta_nivel_estructural("subseccion") == "SUBSECCIÓN"
    assert etiqueta_nivel_estructural("nivel raro") == "nivel raro"
