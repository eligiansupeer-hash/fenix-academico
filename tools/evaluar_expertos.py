#!/usr/bin/env python3
"""Evalúa/entrena expertos por elemento con LODO/LOFO y sidecar experimental.

Uso:
    python tools/evaluar_expertos.py [--home DIR] [--corpus DIR] [--modelos DIR]
                                     [--escribir] [--json]
    python tools/evaluar_expertos.py predecir <proyecto> [--home DIR]

Nunca entrena con holdout ni con el documento dejado afuera. No modifica
parsed.json, verdad/ ni raw/; ``predecir`` solo escribe work/expertos.json.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.evidencia import EXPERTOS, cargar_ejemplos  # noqa: E402
from fenix_engine.expertos import (  # noqa: E402
    entrenar_experto,
    evaluar_predicciones,
    guardar_modelo,
    predecir_proyecto,
    predecir_vector,
)


def _prediccion_baseline(experto: str, c: dict[str, float]) -> float:
    if experto == "citas":
        if c.get("en_bibliografia", 0) >= 1 and (
            c.get("contiene_anio", 0) >= 1
            or c.get("contiene_rango_paginas", 0) >= 1
            or c.get("contiene_comillas", 0) >= 1
        ):
            return 0.85
        if c.get("contiene_anio", 0) >= 1 and c.get("contiene_rango_paginas", 0) >= 1:
            return 0.75
        return 0.15
    if experto == "contenidos":
        if c.get("en_bibliografia", 0) >= 1:
            return 0.1
        if c.get("empieza_numeral", 0) >= 1 and c.get("largo_norm", 0) <= 1.5:
            return 0.75
        return 0.2
    if c.get("en_bibliografia", 0) >= 1:
        return 0.1
    if (
        c.get("tamano_rel", 1) > 1.15
        or c.get("negrita", 0) > 0.5
        or c.get("mayusculas", 0) > 0.7
    ) and c.get("largo_norm", 0) <= 1.5:
        return 0.75
    return 0.2


def _metricas_grupo(
    registros: list[dict], modelos: dict[str, dict]
) -> dict[str, dict]:
    """Métricas por experto sobre un conjunto de registros (un documento)."""
    salida: dict[str, dict] = {}
    for experto in EXPERTOS:
        filas = [
            r
            for r in registros
            if r.get("experto") == experto
            and r.get("estado_alineacion") != "conflicto"
        ]
        if not filas:
            continue
        modelo = modelos.get(experto)
        y = [1.0 if r.get("polaridad") == "positiva" else 0.0 for r in filas]
        prob_modelo = []
        abst = []
        prob_base = []
        for r in filas:
            c = r.get("caracteristicas") or {}
            if modelo:
                pred = predecir_vector(
                    modelo,
                    c,
                    contexto_estructura=r.get("contexto_estructura") or None,
                    secuencia_estructura=r.get("secuencia_estructura") or None,
                )
                prob_modelo.append(pred["prediccion"]["probabilidad"])
                abst.append(bool(pred["prediccion"]["abstener"]))
            else:
                prob_modelo.append(0.5)
                abst.append(True)
            prob_base.append(_prediccion_baseline(experto, c))
        metricas = evaluar_predicciones(y, prob_modelo, abst)
        base = evaluar_predicciones(y, prob_base, [False] * len(y))
        anti_idx = [
            i for i, r in enumerate(filas) if r.get("origen") == "anti_ejemplo"
        ]
        if anti_idx:
            rechazados = sum(
                1
                for i in anti_idx
                if abst[i] or (prob_modelo[i] < 0.5)
            )
            metricas["tasa_rechazo_anti"] = round(rechazados / len(anti_idx), 4)
        else:
            metricas["tasa_rechazo_anti"] = None
        metricas["f1_macro_baseline"] = base["f1_macro"]
        metricas["delta_f1_macro"] = round(
            metricas["f1_macro"] - base["f1_macro"], 4
        )
        salida[experto] = metricas
    return salida


def _lodo_o_lofo(
    ejemplos: list[dict], *, por_familia: bool
) -> dict[str, dict]:
    train = [
        r
        for r in ejemplos
        if r.get("split") == "train"
        and r.get("estado_alineacion") != "conflicto"
    ]
    grupos_clave = "familia" if por_familia else "doc_id"
    grupos: dict[str, list[str]] = defaultdict(list)
    for r in train:
        grupos[str(r.get(grupos_clave) or r.get("doc_id"))].append(str(r.get("doc_id")))
    resultado_por_experto: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for clave, docs_grupo in sorted(grupos.items()):
        docs_set = set(docs_grupo)
        train_fold = [r for r in train if str(r.get("doc_id")) not in docs_set]
        eval_fold = [r for r in train if str(r.get("doc_id")) in docs_set]
        modelos = {}
        for experto in EXPERTOS:
            if train_fold:
                modelo = entrenar_experto(train_fold, experto)
                if modelo:
                    modelos[experto] = modelo
        metricas = _metricas_grupo(eval_fold, modelos)
        for experto, valores in metricas.items():
            resultado_por_experto[experto].append((clave, valores))
    agregado: dict[str, dict] = {}
    for experto, filas in resultado_por_experto.items():
        f1_modelo = [v["f1_macro"] for _, v in filas]
        f1_base = [v["f1_macro_baseline"] for _, v in filas]
        cobertura = [v["cobertura"] for _, v in filas]
        deltas = [v["delta_f1_macro"] for _, v in filas]
        brier = [v["brier"] for _, v in filas]
        ece = [v["ece"] for _, v in filas]
        anti = [
            v["tasa_rechazo_anti"]
            for _, v in filas
            if v.get("tasa_rechazo_anti") is not None
        ]
        agregado[experto] = {
            "folds": len(filas),
            "f1_macro": round(sum(f1_modelo) / len(f1_modelo), 4),
            "f1_macro_baseline": round(sum(f1_base) / len(f1_base), 4),
            "mejora_f1_macro": round((sum(f1_modelo) - sum(f1_base)) / len(filas), 4),
            "peor_delta": round(min(deltas), 4),
            "cobertura": round(sum(cobertura) / len(cobertura), 4),
            "brier": round(sum(brier) / len(brier), 4),
            "ece": round(sum(ece) / len(ece), 4),
            "tasa_rechazo_anti": round(sum(anti) / len(anti), 4) if anti else None,
            "por_fold": {
                clave: valores for clave, valores in filas
            },
        }
    return agregado


def entrenar_y_evaluar(
    ejemplos: list[dict],
    *,
    modelos_dir: Path | None = None,
    escribir: bool = False,
    fecha: str = "2026-12-15",
) -> dict:
    lodo = _lodo_o_lofo(ejemplos, por_familia=False)
    lofo = _lodo_o_lofo(ejemplos, por_familia=True)
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO, text=True
        ).strip()
    except Exception:  # noqa: BLE001
        commit = ""
    train = [r for r in ejemplos if r.get("split") == "train"]
    modelos: dict[str, dict] = {}
    informe = {"fecha": fecha, "lodo": lodo, "lofo": lofo, "modelos": {}}
    for experto in EXPERTOS:
        metricas = lodo.get(experto) or {}
        lofo_m = lofo.get(experto) or {}
        supera = (
            metricas.get("mejora_f1_macro", 0) > 0.0
            and metricas.get("peor_delta", 0) >= -0.05
            and lofo_m.get("mejora_f1_macro", 0) > 0.0
        )
        estado = "aceptado" if supera else "experimental"
        modelo = entrenar_experto(
            train,
            experto,
            provenance={
                "fecha": fecha,
                "commit": commit,
                "split": "train_8_lodo_lofo",
                "metricas_lodo": metricas,
                "metricas_lofo": lofo_m,
                "estado": estado,
                "experimental": not supera,
            },
        )
        if modelo is None:
            informe["modelos"][experto] = {"estado": "sin_clase_suficiente"}
            continue
        modelos[experto] = modelo
        ruta = None
        if escribir and modelos_dir is not None:
            ruta = str(guardar_modelo(modelo, Path(modelos_dir) / f"{experto}.json"))
        informe["modelos"][experto] = {
            "estado": estado,
            "experimental": not supera,
            "ruta": ruta,
            "documentos": modelo["provenance"]["documentos"],
            "ejemplos": modelo["provenance"]["ejemplos"],
            "umbral_abstencion": modelo["umbral_abstencion"],
        }
    return informe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", nargs="?", choices=["predecir"], default=None)
    parser.add_argument("proyecto", nargs="?", default=None)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--corpus", type=Path, default=None)
    parser.add_argument("--modelos", type=Path, default=REPO / "profiles" / "expertos")
    parser.add_argument("--escribir", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    corpus = args.corpus or (args.home / "evidencia")

    if args.accion == "predecir":
        if not args.proyecto:
            parser.error("indicá el proyecto a predecir")
        proyecto = args.home / "proyectos" / args.proyecto
        sidecar = predecir_proyecto(
            proyecto, corpus_dir=corpus, modelos_dir=args.modelos
        )
        resumen = {
            "proyecto": args.proyecto,
            "predicciones": len(sidecar["predicciones"]),
            "ruta": str(proyecto / "work" / "expertos.json"),
        }
        print(json.dumps(resumen, ensure_ascii=False, indent=2) if args.json else resumen)
        return 0

    ejemplos = cargar_ejemplos(corpus)
    if not ejemplos:
        print(
            f"[error] no hay corpus en {corpus}: corré tools/corpus_evidencia.py",
            file=sys.stderr,
        )
        return 2
    informe = entrenar_y_evaluar(
        ejemplos, modelos_dir=args.modelos, escribir=args.escribir
    )
    if args.json:
        print(json.dumps(informe, ensure_ascii=False, indent=2))
    else:
        for experto in EXPERTOS:
            m = informe["lodo"].get(experto) or {}
            info = informe["modelos"].get(experto, {})
            print(
                f"{experto}: LODO F1 {m.get('f1_macro')} vs baseline "
                f"{m.get('f1_macro_baseline')} · peor delta {m.get('peor_delta')} · "
                f"cobertura {m.get('cobertura')} · estado {info.get('estado')}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
