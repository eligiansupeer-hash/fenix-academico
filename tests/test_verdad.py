"""Plantilla de verdad humana: esquema, validación, comparación y CLI."""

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


def _unidad(titulo: str, puntos: list[dict] | None = None, citas: list[dict] | None = None) -> dict:
    return {
        "tipo": "unidad",
        "titulo": titulo,
        "citas": citas or [],
        "puntos": puntos or [],
    }


def _punto(
    titulo: str, subpuntos: list[dict] | None = None, citas: list[dict] | None = None
) -> dict:
    return {"titulo": titulo, "citas": citas or [], "subpuntos": subpuntos or []}


def _parsed_de(verdad: dict) -> dict:
    """Convierte una plantilla en un ``parsed.json`` equivalente (copia exacta)."""
    parsed = {"metadatos": {}, "citas": [], "unidades": []}
    for indice, unidad in enumerate(verdad["unidades"]):
        unidad_parsed = {
            "numero": indice + 1,
            "titulo": unidad["titulo"],
            "citas": list(unidad.get("citas") or []),
            "puntos": [],
        }
        parsed["unidades"].append(unidad_parsed)
        for posicion, punto in enumerate(unidad.get("puntos") or []):
            punto_parsed = {
                "codigo": f"{indice + 1}.{posicion + 1}",
                "titulo": punto["titulo"],
                "citas": list(punto.get("citas") or []),
                "subpuntos": [],
            }
            unidad_parsed["puntos"].append(punto_parsed)
            for numero, sub in enumerate(punto.get("subpuntos") or []):
                punto_parsed["subpuntos"].append(
                    {
                        "codigo": f"{indice + 1}.{posicion + 1}.{numero + 1}",
                        "titulo": sub["titulo"],
                        "citas": list(sub.get("citas") or []),
                    }
                )
    return parsed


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
    assert plantilla["esquema"] == ESQUEMA_VERSION
    assert plantilla["formato"] == "unidad"
    assert plantilla["unidades"] == []
    assert plantilla["provenance"]["autor"] == "SOVEREIGN"
    assert validar(plantilla) == []


def test_validar_detecta_titulo_vacio():
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad("   ")]
    errores = validar(plantilla)
    assert any("unidades[0].titulo" in error for error in errores)


def test_validar_detecta_categoria_invalida():
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad("Unidad I", citas=[_cita("Obra", "imprescindible")])]
    errores = validar(plantilla)
    assert any("categoria" in error and "imprescindible" in error for error in errores)


def test_validar_detecta_tipo_invalido():
    plantilla = _verdad()
    unidad = _unidad("Unidad I")
    unidad["tipo"] = "materia"
    plantilla["unidades"] = [unidad]
    errores = validar(plantilla)
    assert any("unidades[0].tipo" in error and "materia" in error for error in errores)


def test_validar_detecta_ciclo_imposible():
    plantilla = _verdad()
    unidad = _unidad("Unidad I")
    unidad["puntos"].append(unidad)  # el objeto se contiene a sí mismo
    plantilla["unidades"] = [unidad]
    errores = validar(plantilla)
    assert any("ciclo" in error for error in errores)


def test_validar_detecta_esquema_incorrecto():
    plantilla = _verdad()
    plantilla["esquema"] = 2
    errores = validar(plantilla)
    assert any("esquema" in error for error in errores)


def test_guardar_y_cargar_ida_y_vuelta(tmp_path: Path):
    plantilla = _verdad()
    plantilla["metadatos"]["catedra"] = "2"
    plantilla["unidades"] = [
        _unidad("Unidad I", puntos=[_punto("1.1 La ley", citas=[_cita("Obra", "obligatoria")])])
    ]
    destino = tmp_path / "verdad" / "verdad.json"
    assert guardar(plantilla, destino) == destino
    cargada = cargar(destino)
    assert cargada == plantilla
    assert json.loads(destino.read_text(encoding="utf-8"))["esquema"] == 1
    assert list(destino.parent.glob("*.tmp")) == []


def test_guardar_invalido_no_pisa_el_archivo(tmp_path: Path):
    destino = tmp_path / "verdad.json"
    guardar(_verdad(), destino)
    original = destino.read_text(encoding="utf-8")
    rota = _verdad()
    rota["unidades"] = [_unidad("")]
    with pytest.raises(ValueError, match="no es válida"):
        guardar(rota, destino)
    assert destino.read_text(encoding="utf-8") == original


def test_cargar_invalido_lanza_value_error(tmp_path: Path):
    destino = tmp_path / "verdad.json"
    rota = _verdad()
    rota["unidades"] = [_unidad("Unidad I", citas=[_cita("Obra", "rara")])]
    destino.write_text(json.dumps(rota, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="categor"):
        cargar(destino)


# ---------------------------------------------------------------------------
# Comparación
# ---------------------------------------------------------------------------


def test_comparar_copia_exacta_sin_diferencias():
    plantilla = _verdad()
    plantilla["unidades"] = [
        _unidad(
            "Unidad I",
            puntos=[
                _punto(
                    "La ley",
                    subpuntos=[{"titulo": "Fuentes", "citas": [_cita("Obra", "obligatoria")]}],
                )
            ],
            citas=[_cita("Manual", "general")],
        )
    ]
    assert comparar(plantilla, _parsed_de(plantilla)) == []


def test_comparar_detecta_falta():
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad("Unidad I"), _unidad("Unidad II")]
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
    plantilla["unidades"] = [_unidad("Unidad I")]
    parsed = _parsed_de(plantilla)
    parsed["unidades"].append({"numero": 2, "titulo": "Unidad II", "puntos": [], "citas": []})
    diffs = comparar(plantilla, parsed)
    assert [(dif["tipo"], dif["obtenido"]) for dif in diffs] == [("sobra", "Unidad II")]


def test_comparar_texto_truncado():
    plantilla = _verdad()
    plantilla["unidades"] = [
        _unidad("Unidad I", puntos=[_punto("Derecho civil parte general")])
    ]
    parsed = _parsed_de(plantilla)
    parsed["unidades"][0]["puntos"][0]["titulo"] = "Derecho civil"
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "punto"
    assert diffs[0]["detalle"] == "truncado"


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
    plantilla["unidades"] = [
        _unidad("Unidad I", puntos=[_punto("Derecho de familia y sucesiones")])
    ]
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "Unidad I",
                "puntos": [
                    {"codigo": "1.1", "titulo": "Derecho de familia"},
                    {"codigo": "1.2", "titulo": "Sucesiones"},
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
    plantilla["unidades"] = [_unidad("Unidad I"), _unidad("Unidad II")]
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


def test_normalizacion_de_marcadores_sin_falso_positivo():
    assert normalizar("1.1. La ley") == normalizar("1.1 La ley")
    assert normalizar("1.- La ley") == "la ley"
    assert normalizar("a) Fuentes") == "fuentes"
    assert normalizar("IV Introducción") == "introduccion"
    assert normalizar("La ley.") == "la ley"
    assert normalizar("2015 Régimen") == "2015 regimen"

    plantilla = _verdad()
    plantilla["unidades"] = [
        _unidad(
            "UNIDAD I",
            puntos=[_punto("1.1. La ley"), _punto("a) Fuentes"), _punto("1.- Objeto")],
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
    plantilla["unidades"] = [
        _unidad("Aplicación e interpretación", puntos=[_punto("Evolución histórica")])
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
    plantilla["unidades"] = [
        _unidad("UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva")
    ]
    parsed = _parsed_con_titulos("El Trabajo Social Comunitario. Una perspectiva")
    assert comparar(plantilla, parsed) == []


def test_rotulo_contenedor_en_ambos_lados_no_es_diferencia():
    titulo = "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva"
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad(titulo)]
    assert comparar(plantilla, _parsed_con_titulos(titulo)) == []


def test_rotulo_agregado_por_el_parser_sigue_siendo_texto():
    plantilla = _verdad()
    plantilla["unidades"] = [
        _unidad("El Trabajo Social Comunitario. Una perspectiva")
    ]
    parsed = _parsed_con_titulos(
        "UNIDAD TEMÁTICA IV: El Trabajo Social Comunitario. Una perspectiva"
    )
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "unidad"


def test_rotulo_distinto_del_parser_no_se_tapa():
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad("UNIDAD IV: El Trabajo Social Comunitario")]
    parsed = _parsed_con_titulos("BOLILLA IV: El Trabajo Social Comunitario")
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"


def test_unidad_sin_numeral_ni_dos_puntos_no_se_recorta():
    plantilla = _verdad()
    plantilla["unidades"] = [_unidad("Unidad de análisis de datos")]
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
    plantilla["unidades"] = [
        _unidad("Unidad I", citas=[_cita("Manual de derecho civil", "obligatoria")])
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
    plantilla["unidades"] = [
        _unidad("Unidad I", citas=[_cita("Manual de derecho civil", "obligatoria")])
    ]
    parsed = _parsed_de(plantilla)
    parsed["unidades"][0]["citas"] = [_cita("Manual de derecho civil", "general")]
    diffs = comparar(plantilla, parsed)
    assert len(diffs) == 1
    assert diffs[0]["tipo"] == "texto"
    assert diffs[0]["nivel"] == "cita"
    assert diffs[0]["detalle"].startswith("categoría esperada")


def test_resumen_cuenta_tipos_y_niveles():
    diffs = [
        {"tipo": "falta", "nivel": "unidad"},
        {"tipo": "falta", "nivel": "unidad"},
        {"tipo": "sobra", "nivel": "cita"},
    ]
    totales = resumen(diffs)
    assert totales["total"] == 3
    assert totales["por_tipo"]["falta"] == 2
    assert totales["por_tipo"]["meta"] == 0
    assert totales["por_nivel"]["unidad"] == 2
    assert totales["por_nivel"]["cita"] == 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_nuevo_validar_y_no_pisa(tmp_path: Path):
    home = tmp_path / "home"
    proceso = _ejecutar_cli(home, "nuevo", "demo")
    assert proceso.returncode == 0, proceso.stderr
    destino = home / "proyectos" / "demo" / "verdad" / "verdad.json"
    assert destino.is_file()

    proceso = _ejecutar_cli(home, "validar", str(destino))
    assert proceso.returncode == 0
    assert "OK" in proceso.stdout

    proceso = _ejecutar_cli(home, "nuevo", "demo")
    assert proceso.returncode == 1
    assert "ya existe" in proceso.stdout

    proceso = _ejecutar_cli(home, "nuevo", "demo", "--forzar")
    assert proceso.returncode == 0


def test_cli_comparar_codigos_de_salida(tmp_path: Path):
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
    plantilla["unidades"] = [_unidad("Unidad I")]
    guardar(plantilla, verdad_ruta)
    proceso = _ejecutar_cli(home, "comparar", "demo")
    assert proceso.returncode == 1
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
    plantilla["unidades"] = [
        _unidad("Bolilla I", puntos=[_punto("El Derecho objetivo")]),
        _unidad("Bolilla II", puntos=[_punto("Aplicación e interpretación de la ley")]),
        _unidad("Bolilla III", puntos=[_punto("El sujeto de la relación jurídica")]),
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
