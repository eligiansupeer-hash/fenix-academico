"""Corpus de evidencia y expertos: alineación, no-leakage, explicación y sidecar."""

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import evaluar_expertos as ev  # noqa: E402
from fenix_engine.evidencia import (  # noqa: E402
    FEATURES,
    alinear_span,
    construir_corpus,
    construir_ejemplos_documento,
    features_documento,
)
from fenix_engine.expertos import (  # noqa: E402
    aplicar_modelos,
    entrenar_experto,
    evaluar_predicciones,
    guardar_modelo,
    predecir_proyecto,
    predecir_vector,
)


def _lineas() -> list[dict]:
    textos = [
        ("UNIDAD 1. INTRODUCCIÓN", 18.0, 1.0, 0.0, 100.0, False),
        ("1.1. Conceptos básicos.", 11.0, 0.0, 10.0, 140.0, False),
        (
            "Una prosa extensa que explica los conceptos del programa.",
            11.0,
            0.0,
            10.0,
            160.0,
            False,
        ),
        ("BIBLIOGRAFÍA", 13.0, 1.0, 0.0, 220.0, False),
        (
            "AUTOR, A. (2020). Obra de prueba. Buenos Aires: Editorial.",
            10.0,
            0.0,
            0.0,
            250.0,
            False,
        ),
    ]
    return [
        {
            "texto": texto,
            "pagina": 1,
            "indice": i,
            "tamano": tamano,
            "negrita": negrita,
            "sangria": sangria,
            "y0": y0,
            "es_vineta": vineta,
            "alto_pagina": 842.0,
        }
        for i, (texto, tamano, negrita, sangria, y0, vineta) in enumerate(textos)
    ]


def _verdad(
    *,
    anti: list[dict] | None = None,
    cita: str = "AUTOR, A. (2020). Obra de prueba. Buenos Aires: Editorial.",
) -> dict:
    return {
        "esquema": 2,
        "documento": "demo.pdf",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "UNIDAD 1. INTRODUCCIÓN",
                "hijos": [
                    {
                        "id": "n2",
                        "tipo": "punto",
                        "titulo": "1.1. Conceptos básicos.",
                        "hijos": [],
                        "citas": [{"id": "c1", "texto": cita}],
                    }
                ],
                "citas": [],
            }
        ],
        "citas_generales": [],
        "orden_corpus": [
            {"texto": "UNIDAD 1. INTRODUCCIÓN", "pertenencia": "unidad", "pagina": 1}
        ],
        "anti_ejemplos": anti or [],
    }


def _proyecto(tmp_path: Path, nombre: str, verdad: dict) -> Path:
    proyecto = tmp_path / "home" / "proyectos" / nombre
    (proyecto / "work").mkdir(parents=True)
    (proyecto / "verdad").mkdir()
    lineas = _lineas()
    (proyecto / "work" / "lineas.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {"id": "F01", "archivo": f"{nombre}.pdf", "lineas": lineas}
                ],
                "totales": {"fuentes": 1, "lineas": len(lineas)},
            }
        ),
        encoding="utf-8",
    )
    (proyecto / "work" / "extracted.json").write_text(
        json.dumps(
            {
                "fuentes": [
                    {
                        "id": "F01",
                        "archivo": f"{nombre}.pdf",
                        "texto": [
                            {
                                "pagina": 1,
                                "texto": "\n".join(
                                    linea["texto"] for linea in lineas
                                ),
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (proyecto / "proyecto.json").write_text(
        json.dumps({"id": nombre}), encoding="utf-8"
    )
    verdad = {**verdad, "proyecto": nombre}
    (proyecto / "verdad" / "verdad.json").write_text(
        json.dumps(verdad, ensure_ascii=False), encoding="utf-8"
    )
    return proyecto


def test_features_deterministas_y_orden_fijo():
    a = features_documento(_lineas())
    b = features_documento(_lineas())
    assert a == b
    assert list(a[0]) == list(FEATURES)
    assert len(a) == 5
    assert a[0]["tamano_rel"] > a[1]["tamano_rel"]
    assert a[3]["contiene_etiqueta"] == 1.0
    assert a[4]["en_bibliografia"] == 1.0


def test_alinear_span_encuentra_multilinea_y_no_inventa():
    lineas = _lineas()
    span = alinear_span(lineas, "1.1. Conceptos básicos.")
    assert span["linea_inicio"] == 1 and span["estado"] == "ok"
    assert alinear_span(lineas, "Un título que no aparece en el documento") is None
    lineas_partidas = [
        {"indice": 0, "pagina": 1, "texto": "UNIDAD 1. INTRODUCCIÓN"},
        {"indice": 1, "pagina": 1, "texto": "Y CONTINUACIÓN DEL TÍTULO"},
    ]
    span2 = alinear_span(lineas_partidas, "UNIDAD 1. INTRODUCCIÓN Y CONTINUACIÓN DEL TÍTULO")
    assert span2["linea_inicio"] == 0 and span2["linea_fin"] == 1


def test_anti_ejemplo_en_conflicto_se_marca_y_no_se_entrena():
    registros, informe = construir_ejemplos_documento(
        doc_id="demo",
        familia="f|pdf",
        split="train",
        verdad=_verdad(
            anti=[
                {
                    "tipo": "cita",
                    "texto": "AUTOR, A. (2020). Obra de prueba. Buenos Aires: Editorial.",
                    "nota": "no es bibliografía de estudio",
                }
            ]
        ),
        lineas=_lineas(),
    )
    assert informe["conflictos"]
    conflictos = [r for r in registros if r.get("estado_alineacion") == "conflicto"]
    assert conflictos
    # Aun con conflicto, el ejemplo no debe entrar en entrenamiento.
    modelo = entrenar_experto(registros, "citas")
    assert modelo is not None
    datos = [r for r in registros if r.get("experto") == "citas"]
    assert any(r["estado_alineacion"] == "conflicto" for r in datos)
    sin_conflicto = [
        r for r in datos if r["estado_alineacion"] != "conflicto"
    ]
    assert modelo["provenance"]["ejemplos"] == len(sin_conflicto)


def test_construir_corpus_reproducible_no_muta_fuentes_ni_mezcla_splits(tmp_path):
    home = tmp_path / "home"
    p1 = _proyecto(
        tmp_path,
        "doc-uno",
        _verdad(
            anti=[
                {
                    "tipo": "cita",
                    "texto": (
                        "Una prosa extensa que explica los conceptos del programa."
                    ),
                }
            ]
        ),
    )
    p2 = _proyecto(tmp_path, "doc-dos", _verdad())
    docs = []
    for proyecto in (p1, p2):
        verdad = proyecto / "verdad" / "verdad.json"
        docs.append(
            {
                "proyecto": proyecto.name,
                "documento": f"{proyecto.name}.pdf",
                "familia": "fam|pdf",
                "formato": "pdf",
                "split": "train" if proyecto.name == "doc-uno" else "holdout",
                "sha256_verdad": hashlib.sha256(verdad.read_bytes()).hexdigest(),
            }
        )
    manifiesto = home / "manifiesto.json"
    manifiesto.parent.mkdir(parents=True, exist_ok=True)
    manifiesto.write_text(
        json.dumps(
            {
                "version": 1,
                "train": ["doc-uno"],
                "holdout": ["doc-dos"],
                "documentos": docs,
            }
        ),
        encoding="utf-8",
    )
    antes = {
        str(p.relative_to(home)): p.read_bytes()
        for p in home.rglob("*")
        if p.is_file() and "evidencia" not in p.parts
    }
    meta1 = construir_corpus(home, manifiesto, tmp_path / "ev1", fecha="2026-12-15")
    meta2 = construir_corpus(home, manifiesto, tmp_path / "ev2", fecha="2026-12-15")
    assert (tmp_path / "ev1" / "ejemplos.jsonl").read_bytes() == (
        tmp_path / "ev2" / "ejemplos.jsonl"
    ).read_bytes()
    assert meta1 == meta2
    despues = {
        str(p.relative_to(home)): p.read_bytes()
        for p in home.rglob("*")
        if p.is_file() and "evidencia" not in p.parts
    }
    assert antes == despues
    lineas = [
        json.loads(x)
        for x in (tmp_path / "ev1" / "ejemplos.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    splits = {r["doc_id"]: r["split"] for r in lineas}
    assert splits == {"doc-uno": "train", "doc-dos": "holdout"}
    anti = [r for r in lineas if r["doc_id"] == "doc-uno" and r["origen"] == "anti_ejemplo"]
    assert anti
    assert all(r["experto"] == "citas" and r["polaridad"] == "negativa" for r in anti)


def _registros_sinteticos() -> list[dict]:
    base_pos = {
        "tamano_rel": 1.0,
        "negrita": 0.9,
        "mayusculas": 0.5,
        "sangria_norm": 0.0,
        "y_rel": 0.2,
        "es_vineta": 0.0,
        "palabras_norm": 0.3,
        "largo_norm": 0.3,
        "termina_conector": 0.0,
        "termina_dos_puntos": 0.0,
        "empieza_numeral": 1.0,
        "empieza_minuscula": 0.0,
        "contiene_anio": 0.0,
        "contiene_rango_paginas": 0.0,
        "contiene_comillas": 0.0,
        "contiene_etiqueta": 0.0,
        "en_bibliografia": 0.0,
        "salto_pagina_previo": 0.0,
        "cambio_estilo_previo": 1.0,
        "linea_larga": 0.0,
    }
    base_neg = {**base_pos, "negrita": 0.0, "empieza_numeral": 0.0, "empieza_minuscula": 1.0}
    registros = []
    for doc in ("d1", "d2"):
        for i in range(6):
            registros.append(
                {
                    "id": f"{doc}:{i}:pos",
                    "doc_id": doc,
                    "experto": "contenidos",
                    "polaridad": "positiva",
                    "origen": "verdad",
                    "estado_alineacion": "ok",
                    "split": "train",
                    "caracteristicas": base_pos,
                    "texto": "positivo",
                }
            )
            registros.append(
                {
                    "id": f"{doc}:{i}:neg",
                    "doc_id": doc,
                    "experto": "contenidos",
                    "polaridad": "negativa",
                    "origen": "muestra",
                    "estado_alineacion": "ok",
                    "split": "train",
                    "caracteristicas": base_neg,
                    "texto": "negativo",
                }
            )
    return registros


def test_no_leakage_holdout_no_cambia_pesos():
    registros = _registros_sinteticos()
    modelo = entrenar_experto(registros, "contenidos")
    holdout = [
        {
            **r,
            "id": "holdout:" + r["id"],
            "doc_id": "hold",
            "split": "holdout",
            "caracteristicas": {**r["caracteristicas"], "tamano_rel": 3.0},
        }
        for r in registros[:4]
    ]
    modelo_con_holdout = entrenar_experto(registros + holdout, "contenidos")
    assert modelo["pesos"] == modelo_con_holdout["pesos"]
    assert modelo["sesgo"] == modelo_con_holdout["sesgo"]
    assert "hold" not in modelo_con_holdout["provenance"]["documentos"]


def test_prediccion_explicable_abstencion_y_ood():
    modelo = entrenar_experto(_registros_sinteticos(), "contenidos")
    assert modelo is not None
    c = dict(_registros_sinteticos()[0]["caracteristicas"])
    salida = predecir_vector(modelo, c)
    assert salida["razones"]
    assert {"feature", "valor", "peso", "aporte"} <= set(salida["razones"][0])
    assert salida["accion_sugerida"] in {"aceptar", "revisar"}

    copia = json.loads(json.dumps(modelo))
    prob = salida["prediccion"]["probabilidad"]
    copia["umbral_abstencion"] = {"baja": max(0.0, prob - 0.1), "alta": min(1.0, prob + 0.1)}
    if prob <= 0.1 or prob >= 0.9:
        copia["umbral_abstencion"] = {"baja": 0.0, "alta": 1.0}
    abstenido = predecir_vector(copia, c)
    assert abstenido["prediccion"]["abstener"] is True
    assert abstenido["accion_sugerida"] == "revisar"

    ood = predecir_vector(modelo, {**c, "tamano_rel": 99.0})
    assert ood["prediccion"]["abstener"] is True
    assert ood["evidencia"]["motivo_abstencion"].startswith("fuera_de_rango")


def test_metricas_brier_ece_y_sidecar(tmp_path):
    metricas = evaluar_predicciones([1, 0, 1, 0], [0.9, 0.1, 0.8, 0.2], [False] * 4)
    assert metricas["f1_macro"] == 1.0
    assert metricas["brier"] < 0.05
    assert metricas["cobertura"] == 1.0
    metricas_abst = evaluar_predicciones([1, 0], [0.5, 0.5], [True, True])
    assert metricas_abst["cobertura"] == 0.0

    modelo = entrenar_experto(_registros_sinteticos(), "contenidos")
    modelos = {"contenidos": modelo}
    sidecar = aplicar_modelos(modelos, _lineas(), ejemplos=[], doc_id="demo", max_lineas=3)
    assert sidecar["esquema"] == 1
    assert sidecar["predicciones"]
    assert all("razones" in p for p in sidecar["predicciones"])
    assert all("abstener" in p["prediccion"] for p in sidecar["predicciones"])


def test_entrenar_y_evaluar_reporta_estado_experimental(tmp_path):
    registros = _registros_sinteticos()
    for r in registros[:4]:
        r["split"] = "holdout"
        r["doc_id"] = "hold"
    modelos_dir = tmp_path / "modelos"
    informe = ev.entrenar_y_evaluar(
        registros, modelos_dir=modelos_dir, escribir=True, fecha="2026-12-15"
    )
    assert "lodo" in informe and "lofo" in informe
    assert informe["modelos"]["contenidos"]["ruta"]
    modelo = json.loads(
        (modelos_dir / "contenidos.json").read_text(encoding="utf-8")
    )
    assert modelo["provenance"]["experimental"] in {True, False}
    assert modelo["provenance"]["documentos"] == ["d1", "d2"]


def test_predecir_proyecto_escribe_solo_sidecar(tmp_path):
    proyecto = _proyecto(tmp_path, "demo", _verdad())
    verdad = proyecto / "verdad" / "verdad.json"
    parsed = proyecto / "work" / "parsed.json"
    parsed.write_text(json.dumps({"unidades": [], "citas": []}), encoding="utf-8")
    antes = (verdad.read_bytes(), parsed.read_bytes())
    modelos_dir = tmp_path / "modelos"
    modelo = entrenar_experto(_registros_sinteticos(), "contenidos")
    guardar_modelo(modelo, modelos_dir / "contenidos.json")
    sidecar = predecir_proyecto(
        proyecto,
        corpus_dir=tmp_path / "sin_corpus",
        modelos_dir=modelos_dir,
        escribir=True,
    )
    assert sidecar["modelos"]["contenidos"]["experimental"] in {True, False}
    assert (proyecto / "work" / "expertos.json").is_file()
    assert (verdad.read_bytes(), parsed.read_bytes()) == antes


def test_orden_corpus_con_nivel_estructural_alimenta_macroestructura():
    verdad = _verdad()
    verdad["orden_corpus"] = [
        {
            "texto": "BIBLIOGRAFÍA",
            "nivel": "seccion",
            "pertenencia": "bibliografía",
            "pagina": 1,
        }
    ]
    registros, informe = construir_ejemplos_documento(
        doc_id="demo",
        familia="f|pdf",
        split="train",
        verdad=verdad,
        lineas=_lineas(),
    )
    assert informe["positivos"]["macroestructura"] >= 1
    positivos = [
        r
        for r in registros
        if r["experto"] == "macroestructura"
        and r["origen"] == "orden_corpus"
        and r["polaridad"] == "positiva"
    ]
    assert positivos
    assert positivos[0]["clase_elemento"] == "seccion"


def test_contexto_estructural_aprende_utilidad_y_ajusta_prediccion():
    base = {clave: 0.5 for clave in FEATURES}
    base["numeral"] = 0.0
    base["negrita"] = 0.2
    registros = []
    for i in range(6):
        registros.append(
            {
                "id": f"f{i}",
                "doc_id": "d1",
                "experto": "contenidos",
                "polaridad": "negativa",
                "origen": "verdad",
                "estado_alineacion": "ok",
                "split": "train",
                "contexto_estructura": "fundamentos",
                "caracteristicas": dict(base),
            }
        )
        registros.append(
            {
                "id": f"c{i}",
                "doc_id": "d1",
                "experto": "contenidos",
                "polaridad": "positiva",
                "origen": "verdad",
                "estado_alineacion": "ok",
                "split": "train",
                "contexto_estructura": "objetivos específicos",
                "caracteristicas": dict(base),
            }
        )
        registros.append(
            {
                "id": f"t{i}",
                "doc_id": "d1",
                "experto": "contenidos",
                "polaridad": "negativa",
                "origen": "verdad",
                "estado_alineacion": "ok",
                "split": "train",
                "contexto_estructura": "contenidos",
                "caracteristicas": dict(base),
            }
        )
        registros.append(
            {
                "id": f"p{i}",
                "doc_id": "d1",
                "experto": "contenidos",
                "polaridad": "positiva",
                "origen": "verdad",
                "estado_alineacion": "ok",
                "split": "train",
                "contexto_estructura": "contenidos",
                "caracteristicas": dict(base),
            }
        )
    modelo = entrenar_experto(registros, "contenidos")
    assert modelo is not None
    utilidades = modelo["categorias_utilidad"]["categorias"]
    assert utilidades["fundamentos"]["utilidad"] < utilidades["contenidos"]["utilidad"]
    assert utilidades["objetivos especificos"]["utilidad"] > 0.8
    prob_fund = predecir_vector(
        modelo, base, contexto_estructura="fundamentos"
    )["prediccion"]["probabilidad"]
    prob_cont = predecir_vector(
        modelo, base, contexto_estructura="contenidos"
    )["prediccion"]["probabilidad"]
    assert prob_fund < prob_cont


def test_corpus_excluye_plantilla_ia_sin_validar_y_acepta_firmada(tmp_path):
    from fenix_engine.verdad import (
        marcar_validacion_humana,
        validacion_vacia,
    )

    home = tmp_path / "home"
    proyecto = _proyecto(tmp_path, "doc-ia", _verdad())
    ruta_verdad = proyecto / "verdad" / "verdad.json"
    datos = json.loads(ruta_verdad.read_text(encoding="utf-8"))
    datos["plantilla_version"] = 3
    datos["validacion"] = validacion_vacia("ia")
    ruta_verdad.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    manifiesto = home / "manifiesto.json"
    manifiesto.parent.mkdir(parents=True, exist_ok=True)
    manifiesto.write_text(
        json.dumps(
            {
                "version": 1,
                "train": ["doc-ia"],
                "holdout": [],
                "documentos": [
                    {
                        "proyecto": "doc-ia",
                        "documento": "doc-ia.pdf",
                        "familia": "fam|pdf",
                        "formato": "pdf",
                        "split": "train",
                        "sha256_verdad": hashlib.sha256(
                            ruta_verdad.read_bytes()
                        ).hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rechazado = construir_corpus(home, manifiesto, tmp_path / "ev-ia")
    assert rechazado["ejemplos"] == 0
    assert rechazado["documentos"]["doc-ia"]["error"] == "no_validada_por_humano"
    assert not (tmp_path / "ev-ia" / "ejemplos.jsonl").read_text(
        encoding="utf-8"
    ).strip()

    firmada = marcar_validacion_humana(datos)
    ruta_verdad.write_text(
        json.dumps(firmada, ensure_ascii=False), encoding="utf-8"
    )
    aceptado = construir_corpus(home, manifiesto, tmp_path / "ev-firmada")
    assert aceptado["ejemplos"] > 0
    assert aceptado["documentos"]["doc-ia"]["error"] is None
