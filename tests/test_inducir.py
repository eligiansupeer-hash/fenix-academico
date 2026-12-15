"""Contrato del aprendizaje sin LLM: inducir un perfil desde correcciones."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fenix_engine.inducir import (
    SOPORTE_MINIMO,
    UMBRAL_TASA,
    evaluar_induccion,
    inducir,
    inducir_perfil,
    propuesta,
    reproducir,
    serializar_propuesta,
)
from fenix_engine.parse import sanear_ocr
from fenix_engine.perfiles import CLAVES_FINGERPRINT, Perfil, cargar_de_texto, serializar

RAIZ = Path(__file__).resolve().parents[1]
REALES = Path.home() / ".fenix-academico" / "proyectos" / "03-investigacion-social-i-unsj"
REVISION_REAL = Path.home() / "Desktop" / "verificacion-03-investigacion-social-i-unsj.json"

IDEAL = [
    "UNIDAD I: INTRODUCCIÓN",
    "Contenidos Temáticos:",
    "1.1. Concepto de intervención social.",
    "1.2. Dimensiones de la cuestión social.",
    "Bibliografía obligatoria",
    "AQUÍN, N. (2013). Intervención social y",
    "territorio.",
    "ARIAS, A. (2012). Pobreza y",
    "modelos de intervención.",
    "UNIDAD II: TERRITORIO",
    "Contenidos Temáticos:",
    "2.1. El barrio como comunidad.",
    "2.2. Procesos de territorialización.",
    "Bibliografía obligatoria",
    "AQUÍN, N. (2013). Intervención social y",
    "territorio.",
    "ARIAS, A. (2012). Pobreza y",
    "modelos de intervención.",
]

CITA_AQUIN = "AQUÍN, N. (2013). Intervención social y territorio."
CITA_ARIAS = "ARIAS, A. (2012). Pobreza y modelos de intervención."


def _lineas(textos: list[str], pagina: int = 1) -> list[dict]:
    return [
        {"texto": texto, "pagina": pagina, "indice": indice}
        for indice, texto in enumerate(textos)
    ]


def _correcciones(
    documento: str = "sintetico.pdf",
    unidades: list[tuple[str, str]] | None = None,
    puntos: list[tuple[str, str]] | None = None,
    citas: list[tuple[int, str, str]] | None = None,
) -> dict:
    unidades = unidades or [("1", "INTRODUCCIÓN"), ("2", "TERRITORIO")]
    puntos = puntos or [
        ("1.1", "Concepto de intervención social."),
        ("1.2", "Dimensiones de la cuestión social."),
        ("2.1", "El barrio como comunidad."),
        ("2.2", "Procesos de territorialización."),
    ]
    citas = citas or [
        (0, "AQUÍN, N. (2013). Intervención social y", CITA_AQUIN),
        (1, "ARIAS, A. (2012). Pobreza y", CITA_ARIAS),
        (2, "AQUÍN, N. (2013). Intervención social y", CITA_AQUIN),
        (3, "ARIAS, A. (2012). Pobreza y", CITA_ARIAS),
    ]
    return {
        "documento": documento,
        "fecha": "2026-12-13",
        "unidades": [
            {
                "codigo": codigo,
                "parser": texto,
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            }
            for codigo, texto in unidades
        ],
        "puntos": [
            {
                "codigo": codigo,
                "parser": texto,
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            }
            for codigo, texto in puntos
        ],
        "bibliografia": [
            {
                "indice": indice,
                "cruda": cruda,
                "correcto": correcto,
                "estado": "incompleto",
                "revision": "individual",
            }
            for indice, cruda, correcto in citas
        ],
    }


def _perfil_ideal() -> tuple[Perfil, list[dict], dict]:
    lineas = _lineas(IDEAL)
    correcciones = _correcciones()
    perfil = inducir_perfil(lineas, correcciones)
    return perfil, lineas, correcciones


# --------------------------------------------------------------------------- #
# Inducción
# --------------------------------------------------------------------------- #


def test_induccion_deriva_predicado_y_reglas_del_documento():
    perfil, _, _ = _perfil_ideal()
    assert perfil.predicado["contenedores"] == ["UNIDAD"]
    assert perfil.predicado["numeracion_unidad"] == "romana"
    assert perfil.predicado["numeracion_punto"] == "decimal"
    assert perfil.predicado["bibliografia_rotulos"] == ["bibliografia obligatoria"]
    assert perfil.reglas["seccion_punto"]["valor"] == ["contenidos tematicos"]


def test_reglas_traen_soporte_y_evidencia_con_pagina():
    perfil, lineas, _ = _perfil_ideal()
    for nombre, regla in perfil.reglas.items():
        assert isinstance(regla, dict), nombre
        assert isinstance(regla["soporte"], int) and regla["soporte"] >= SOPORTE_MINIMO
        assert regla["evidencia"]["filas"] == sorted(regla["evidencia"]["filas"])
        assert all(isinstance(fila, int) for fila in regla["evidencia"]["filas"])
        assert all(0 <= fila < len(lineas) for fila in regla["evidencia"]["filas"])
        assert isinstance(regla["evidencia"]["pagina"], int)


def test_continuacion_induida_desde_terminaciones_humanas():
    perfil, _, _ = _perfil_ideal()
    continuacion = perfil.reglas["continuacion_si_termina_en"]
    assert "y" in continuacion["valor"]
    assert continuacion["soporte"] >= SOPORTE_MINIMO
    assert perfil.reglas["continua_si_siguiente_minuscula"]["valor"] is True


def test_corta_entrada_induida_desde_autores_con_anio():
    perfil, _, _ = _perfil_ideal()
    corta = perfil.reglas["corta_entrada"]
    assert "autor_con_anio" in corta["valor"]
    assert corta["soporte"] >= SOPORTE_MINIMO


def test_regla_con_soporte_uno_se_descarta_y_se_reporta():
    textos = [
        "UNIDAD I: INTRODUCCIÓN",
        "Contenidos Temáticos:",
        "1.1. Concepto de intervención social.",
        "Bibliografía obligatoria",
        "AQUÍN, N. (2013). Intervención social.",
        "ARIAS, A. (2012). Pobreza y modelos.",
        "UNIDAD II: TERRITORIO",
        "Contenidos Temáticos:",
        "2.1. El barrio como comunidad.",
        "Bibliografía complementaria",
        "ZANONI, L. (2015). Territorio y poder.",
    ]
    correcciones = _correcciones(
        unidades=[("1", "INTRODUCCIÓN"), ("2", "TERRITORIO")],
        puntos=[
            ("1.1", "Concepto de intervención social."),
            ("2.1", "El barrio como comunidad."),
        ],
        citas=[
            (0, "AQUÍN, N. (2013). Intervención social.", "AQUÍN, N. (2013). Intervención social."),
            (1, "ARIAS, A. (2012). Pobreza y modelos.", "ARIAS, A. (2012). Pobreza y modelos."),
            (2, "ZANONI, L. (2015). Territorio y poder.", "ZANONI, L. (2015). Territorio y poder."),
        ],
    )
    induccion = inducir(_lineas(textos), correcciones)
    perfil = induccion["perfil"]
    assert perfil.reglas["bibliografia_rotulos"]["valor"] == ["bibliografia obligatoria"]
    descartadas = {d["valor"] for d in induccion["descartadas"]}
    assert "bibliografia complementaria" in descartadas


# --------------------------------------------------------------------------- #
# Reproducción
# --------------------------------------------------------------------------- #


def test_reproduccion_exacta_del_caso_ideal():
    perfil, lineas, _ = _perfil_ideal()
    estructura = reproducir(perfil, lineas)
    assert [(u["numero"], u["titulo"]) for u in estructura["unidades"]] == [
        ("1", "INTRODUCCIÓN"),
        ("2", "TERRITORIO"),
    ]
    assert [(p["codigo"], p["titulo"]) for p in estructura["puntos"]] == [
        ("1.1", "Concepto de intervención social"),
        ("1.2", "Dimensiones de la cuestión social"),
        ("2.1", "El barrio como comunidad"),
        ("2.2", "Procesos de territorialización"),
    ]
    assert [c["cruda"] for c in estructura["citas"]] == [
        CITA_AQUIN.rstrip("."),
        CITA_ARIAS.rstrip("."),
        CITA_AQUIN.rstrip("."),
        CITA_ARIAS.rstrip("."),
    ]


def test_reproduccion_no_inventa_estructura_sin_reglas():
    estructura = reproducir(
        Perfil(id="vacio", version=1, predicado={}, reglas={"x": 1}, evidencia={"documentos": []}),
        _lineas(IDEAL),
    )
    assert estructura == {"unidades": [], "puntos": [], "citas": []}


def test_una_entrada_sobre_mergeada_no_cuenta_como_acierto():
    perfil, lineas, correcciones = _perfil_ideal()
    # Sin reglas de corte, todas las citas del rótulo se unen en un mega-bloque.
    reglas = {k: v for k, v in perfil.reglas.items() if k != "corta_entrada"}
    without_cut = Perfil(
        id=perfil.id,
        version=1,
        predicado=perfil.predicado,
        reglas=reglas,
        evidencia=perfil.evidencia,
    )
    evaluacion = evaluar_induccion(without_cut, lineas, correcciones)
    assert evaluacion["errores"], "un mega-bloque no puede contener toda la verdad"
    assert not evaluacion["aceptado"]


# --------------------------------------------------------------------------- #
# Evaluación y aceptación
# --------------------------------------------------------------------------- #


def test_caso_ideal_se_acepta_con_tasa_uno():
    perfil, lineas, correcciones = _perfil_ideal()
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    assert evaluacion["tasa"] == pytest.approx(1.0)
    assert evaluacion["errores"] == []
    assert evaluacion["filas_que_empeora"] == []
    assert evaluacion["aceptado"] is True
    assert evaluacion["total_verdades"] == 10


def test_tasa_menor_al_umbral_rechaza_aunque_no_empeore():
    perfil, lineas, correcciones = _perfil_ideal()
    reglas = dict(perfil.reglas)
    reglas["numeracion_punto"] = {"valor": "ordinal", "soporte": 10, "evidencia": {}}
    # Los puntos tienen verdad escrita y el parser guardado quedó corto: no hay
    # empeora, pero la tasa cae por debajo del umbral.
    correcciones["puntos"] = [
        {
            **fila,
            "estado": "incompleto",
            "correcto": fila["parser"],
            "parser": fila["parser"][:18],
        }
        for fila in correcciones["puntos"]
    ]
    roto = Perfil(
        id=perfil.id,
        version=1,
        predicado=perfil.predicado,
        reglas=reglas,
        evidencia=perfil.evidencia,
    )
    evaluacion = evaluar_induccion(roto, lineas, correcciones)
    assert evaluacion["tasa"] < UMBRAL_TASA
    assert evaluacion["filas_que_empeora"] == []
    assert evaluacion["aceptado"] is False


def test_una_fila_que_empeora_rechaza_aunque_la_tasa_supere_el_umbral():
    textos = ["UNIDAD I: INTRODUCCIÓN", "Contenidos Temáticos:"]
    puntos = []
    for numero in range(1, 16):
        codigo = f"1.{numero}"
        titulo = f"Concepto número {numero} de la intervención social."
        textos.append(f"{codigo}. {titulo}")
        puntos.append((codigo, titulo))
    textos += ["Bibliografía obligatoria"]
    citas = []
    for indice in range(4):
        textos += [f"AUTOR{indice}, A. (2013). Obra de prueba.", f"Editorial {indice}."]
        citas.append(
            (
                indice,
                f"AUTOR{indice}, A. (2013). Obra de prueba.",
                f"AUTOR{indice}, A. (2013). Obra de prueba. Editorial {indice}.",
            )
        )
    correcciones = _correcciones(unidades=[("1", "INTRODUCCIÓN")], puntos=puntos, citas=citas)
    perfil = inducir_perfil(_lineas(textos), correcciones)
    # Se rompe solo la unidad: su verdad ya estaba en el parser → empeora.
    reglas = dict(perfil.reglas)
    reglas["contenedores"] = {"valor": ["BOLILLA"], "soporte": 1, "evidencia": {}}
    roto = Perfil(
        id=perfil.id,
        version=1,
        predicado=perfil.predicado,
        reglas=reglas,
        evidencia=perfil.evidencia,
    )
    evaluacion = evaluar_induccion(roto, _lineas(textos), correcciones)
    assert evaluacion["tasa"] >= UMBRAL_TASA
    assert [fila["tipo"] for fila in evaluacion["filas_que_empeora"]] == ["unidad"]
    assert evaluacion["aceptado"] is False


def test_verdad_negativa_con_reemplazo_es_verdad_positiva():
    perfil, lineas, correcciones = _perfil_ideal()
    correcciones["puntos"] = [
        {
            **fila,
            "estado": "falso",
            "parser": "La investigación como proceso y la noción de diseño",
            "correcto": fila["parser"],
        }
        if fila["codigo"] == "1.2"
        else fila
        for fila in correcciones["puntos"]
    ]
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    assert evaluacion["tasa"] == pytest.approx(1.0)
    assert evaluacion["aceptado"] is True


def test_verdad_negativa_sin_reemplazo_exige_que_el_texto_no_exista():
    perfil, lineas, correcciones = _perfil_ideal()
    correcciones["puntos"].append(
        {
            "codigo": "9.9",
            "parser": "Texto que no debe existir como punto",
            "estado": "falso",
            "revision": "individual",
            "correcto": "",
        }
    )
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    assert evaluacion["tasa"] == pytest.approx(1.0)
    assert evaluacion["total_verdades"] == 11


def test_aceptacion_es_exactamente_tasa_y_sin_empeora():
    perfil, lineas, correcciones = _perfil_ideal()
    for rotura in ({}, {"numeracion_punto": {"valor": "ordinal", "soporte": 1, "evidencia": {}}}):
        reglas = {**perfil.reglas, **rotura}
        candidato = Perfil(
            id=perfil.id,
            version=1,
            predicado=perfil.predicado,
            reglas=reglas,
            evidencia=perfil.evidencia,
        )
        evaluacion = evaluar_induccion(candidato, lineas, correcciones)
        esperado = (
            evaluacion["tasa"] >= UMBRAL_TASA and not evaluacion["filas_que_empeora"]
        )
        assert evaluacion["aceptado"] is esperado


# --------------------------------------------------------------------------- #
# Propuesta y determinismo
# --------------------------------------------------------------------------- #


def test_propuesta_tiene_provenance_y_aceptado():
    lineas = _lineas(IDEAL)
    correcciones = _correcciones()
    correcciones["sha256"] = "a" * 64
    perfil = inducir_perfil(lineas, correcciones)
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    prop = propuesta(perfil, evaluacion)
    assert prop["aceptado"] is True
    assert prop["id"] == perfil.id
    assert prop["provenance"]["documento"] == "sintetico.pdf"
    assert prop["provenance"]["hashes"] == ["a" * 64]
    assert prop["provenance"]["tasa"] == pytest.approx(1.0)
    assert prop["provenance"]["fecha"] == "2026-12-13"


def test_serializacion_de_la_propuesta_es_json_estable():
    perfil, lineas, correcciones = _perfil_ideal()
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    prop = propuesta(perfil, evaluacion)
    texto = serializar_propuesta(prop)
    assert json.loads(texto) == prop
    assert texto == serializar_propuesta(prop)


def test_determinismo_de_induccion_y_propuesta():
    lineas = _lineas(IDEAL)
    correcciones = _correcciones()
    primera = inducir_perfil(lineas, correcciones)
    segunda = inducir_perfil([dict(linea) for linea in lineas], dict(correcciones))
    assert serializar(primera) == serializar(segunda)
    evaluacion = evaluar_induccion(primera, lineas, correcciones)
    uno = serializar_propuesta(propuesta(primera, evaluacion))
    otro = serializar_propuesta(propuesta(segunda, evaluacion))
    assert uno == otro


def test_predicado_solo_usa_claves_de_fingerprint():
    perfil, _, _ = _perfil_ideal()
    assert set(perfil.predicado) <= CLAVES_FINGERPRINT


# --------------------------------------------------------------------------- #
# CLI y caso real
# --------------------------------------------------------------------------- #


def test_cli_escribe_el_perfil_aceptado_solo_con_holdout(tmp_path: Path):
    home = tmp_path / "fenix"
    for proyecto in ("demo", "holdout"):
        trabajo = home / "proyectos" / proyecto / "work"
        trabajo.mkdir(parents=True)
        (trabajo / "extracted.json").write_text(
            json.dumps(
                {
                    "fuentes": [
                        {
                            "id": "F01",
                            "archivo": f"{proyecto}.pdf",
                            "sha256": "b" * 64,
                            "pagina": 1,
                            "texto": [{"pagina": 1, "texto": "\n".join(IDEAL)}],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    revision = tmp_path / "revision.json"
    revision.write_text(
        json.dumps(_correcciones(documento="demo.pdf"), ensure_ascii=False), encoding="utf-8"
    )
    revision_holdout = tmp_path / "revision_holdout.json"
    revision_holdout.write_text(
        json.dumps(_correcciones(documento="holdout.pdf"), ensure_ascii=False),
        encoding="utf-8",
    )
    profiles = tmp_path / "profiles"
    entorno = {**os.environ, "FENIX_HOME": str(home)}
    base = [
        sys.executable,
        str(RAIZ / "tools" / "inducir.py"),
        "demo",
        "--revision",
        str(revision),
        "--escribir",
        "--perfiles",
        str(profiles),
    ]
    # Sin holdout separado no se publica un perfil evaluado in-sample.
    sin_holdout = subprocess.run(
        base,
        capture_output=True,
        text=True,
        env=entorno,
        cwd=RAIZ,
        check=False,
    )
    assert sin_holdout.returncode == 1
    assert not profiles.exists() or not list(profiles.glob("*.json"))

    proceso = subprocess.run(
        [
            *base,
            "--holdout",
            str(revision_holdout),
            "--holdout-proyecto",
            "holdout",
        ],
        capture_output=True,
        text=True,
        env=entorno,
        cwd=RAIZ,
        check=False,
    )
    assert proceso.returncode == 0, proceso.stderr
    assert "tasa 1.000" in proceso.stdout
    assert "HOLDOUT holdout" in proceso.stdout
    guardado = profiles / "demo-inducido.json"
    assert guardado.is_file()
    cargado = cargar_de_texto(guardado.read_text(encoding="utf-8"))
    assert cargado.id == "demo-inducido"
    assert cargado.predicado["contenedores"] == ["UNIDAD"]


def test_cli_no_escribe_si_no_se_acepta(tmp_path: Path):
    home = tmp_path / "fenix"
    trabajo = home / "proyectos" / "demo" / "work"
    trabajo.mkdir(parents=True)
    (trabajo / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {
                        "archivo": "demo.pdf",
                        "sha256": "b" * 64,
                        "texto": [{"pagina": 1, "texto": "\n".join(IDEAL)}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    # Dos unidades, una con el código equivocado: se induce un perfil con
    # soporte suficiente, pero falla y empeora una fila que el parser ya tenía
    # bien → no se acepta y no se escribe.
    revision = tmp_path / "revision.json"
    revision.write_text(
        json.dumps(
            {
                "documento": "demo.pdf",
                "unidades": [
                    {
                        "codigo": "1",
                        "parser": "INTRODUCCIÓN",
                        "estado": "correcto",
                        "revision": "individual",
                        "correcto": "",
                    },
                    {
                        "codigo": "9",
                        "parser": "TERRITORIO",
                        "estado": "correcto",
                        "revision": "individual",
                        "correcto": "",
                    },
                ],
                "puntos": [],
                "bibliografia": [],
            }
        ),
        encoding="utf-8",
    )
    profiles = tmp_path / "profiles"
    proceso = subprocess.run(
        [
            sys.executable,
            str(RAIZ / "tools" / "inducir.py"),
            "demo",
            "--revision",
            str(revision),
            "--escribir",
            "--perfiles",
            str(profiles),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "FENIX_HOME": str(home)},
        cwd=RAIZ,
        check=False,
    )
    assert proceso.returncode == 1
    assert not profiles.exists() or not list(profiles.glob("*.json"))


@pytest.mark.skipif(
    not (REALES / "work" / "extracted.json").is_file() or not REVISION_REAL.is_file(),
    reason="sin corpus real 03-investigacion-social-i-unsj en esta máquina",
)
def test_perfil_inducido_del_documento_real_es_coherente():
    datos = json.loads((REALES / "work" / "extracted.json").read_text(encoding="utf-8"))
    lineas: list[dict] = []
    for fuente in datos["fuentes"]:
        for pagina in fuente["texto"]:
            for texto in sanear_ocr(str(pagina.get("texto") or "")):
                if texto.strip():
                    lineas.append(
                        {"texto": texto, "pagina": pagina["pagina"], "indice": len(lineas)}
                    )
    correcciones = json.loads(REVISION_REAL.read_text(encoding="utf-8"))
    correcciones["sha256"] = datos["fuentes"][0]["sha256"]
    perfil = inducir_perfil(lineas, correcciones)
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    assert evaluacion["total_verdades"] > 0
    assert 0.0 <= evaluacion["tasa"] <= 1.0
    assert evaluacion["aceptado"] is (
        evaluacion["tasa"] >= UMBRAL_TASA and not evaluacion["filas_que_empeora"]
    )
