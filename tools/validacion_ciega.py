#!/usr/bin/env python3
"""Validación ciega F12 sobre el holdout congelado (una sola pasada comparativa).

Compara, por documento holdout y contra la verdad congelada:
- parser simbólico (default actual),
- fusión híbrida F8 (sidecar, sin reemplazar el simbólico),
- expertos experimentales (sidecar/risk-coverage si hay modelos),
- grafo documental, fiscal, tiempos y memoria máxima del proceso.

También verifica los SHA-256 del manifiesto y decide si corresponde promover
el modo híbrido. No escribe `parsed.json` ni modifica verdad/plantillas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))
sys.path.insert(0, str(REPO / "tools"))

import evaluar_parser as ep  # noqa: E402
from fenix_engine import expertos as expertos_mod  # noqa: E402
from fenix_engine import fiscal  # noqa: E402
from fenix_engine.fuentes import fuente_de_extraido, paginas_de_fuente  # noqa: E402
from fenix_engine.fusion import fusionar, lineas_de_proyecto  # noqa: E402
from fenix_engine.grafo import validar_grafo  # noqa: E402
from fenix_engine.parse import parsear  # noqa: E402
from fenix_engine.paths import leer_json  # noqa: E402
from fenix_engine.reparar import verificar  # noqa: E402
from fenix_engine.verdad import cargar  # noqa: E402


def _sha256(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def verificar_manifiesto(home: Path, manifiesto: dict[str, Any]) -> dict[str, Any]:
    """Comprueba que las verdades congeladas no cambiaron desde el manifiesto."""
    filas: list[dict[str, Any]] = []
    for doc in manifiesto.get("documentos") or []:
        proyecto = str(doc.get("proyecto") or "")
        ruta = home / "proyectos" / proyecto / "verdad" / "verdad.json"
        esperado = str(doc.get("sha256_verdad") or "")
        actual = _sha256(ruta) if ruta.is_file() else None
        filas.append(
            {
                "proyecto": proyecto,
                "split": doc.get("split"),
                "esperado": esperado,
                "actual": actual,
                "ok": actual == esperado and bool(esperado),
            }
        )
    return {
        "ok": all(fila["ok"] for fila in filas),
        "total": len(filas),
        "coinciden": sum(1 for fila in filas if fila["ok"]),
        "filas": filas,
    }


def _f1_promedio(por_tipo: dict[str, dict[str, Any]]) -> float:
    valores = [float(info.get("f1", 0.0)) for info in por_tipo.values()]
    return round(sum(valores) / len(valores), 4) if valores else 0.0


def _normalizar_parseo(parsed: dict[str, Any]) -> dict[str, Any]:
    """Adapta citas de ``estructurar`` (campo ``texto``) al contrato de métricas."""
    datos = json.loads(json.dumps(parsed, ensure_ascii=False))
    for cita in datos.get("citas") or []:
        if isinstance(cita, dict) and not cita.get("cruda") and cita.get("texto"):
            cita["cruda"] = cita["texto"]
    return datos


def metricas_parseo(verdad: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    """Métricas literales/normalizadas/jerarquía contra una verdad humana."""
    datos = _normalizar_parseo(parsed)
    plantilla_nodos = ep.nodos_plantilla(verdad)
    parser_nodos = ep.nodos_parser(datos)
    plantilla_citas = ep.citas_plantilla(verdad)
    parser_citas = ep.citas_parser(datos)
    nodos = ep.emparejar(plantilla_nodos, parser_nodos, campo="titulo", por_tipo=True)
    nodos_norm = ep.emparejar(
        plantilla_nodos,
        parser_nodos,
        campo="titulo",
        por_tipo=True,
        normalizador=ep.normalizar_marcadores,
    )
    citas = ep.emparejar(plantilla_citas, parser_citas)
    citas_norm = ep.emparejar(
        plantilla_citas, parser_citas, normalizador=ep.normalizar_marcadores
    )
    por_tipo: dict[str, dict[str, Any]] = {}
    for tipo in ep.TIPOS_NODO:
        esp = [x for x in plantilla_nodos if x["tipo"] == tipo]
        if not esp:
            continue
        obs = [x for x in parser_nodos if x["tipo"] == tipo]
        parejas = [
            (i, j)
            for i, j in nodos["exactos"] + nodos["parciales"]
            if plantilla_nodos[i]["tipo"] == tipo
        ]
        precision = len(parejas) / len(obs) if obs else 0.0
        recall = len(parejas) / len(esp) if esp else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        por_tipo[tipo] = {
            "plantilla": len(esp),
            "parser": len(obs),
            "f1": round(f1, 4),
        }
    jerarquia = ep._jerarquia(
        plantilla_nodos,
        parser_nodos,
        nodos["exactos"] + nodos["parciales"],
        ep.normalizar_marcadores,
    )
    total_nodos = len(plantilla_nodos)
    return {
        "nodos": {
            "plantilla": total_nodos,
            "parser": len(parser_nodos),
            "exactos": len(nodos["exactos"]),
            "coinciden": len(nodos["exactos"]) + len(nodos["parciales"]),
            "exacto_normalizado": len(nodos_norm["exactos"]),
            "faltan": len(nodos["faltan"]),
            "sobran": len(nodos["sobran"]),
            "f1_macro": _f1_promedio(por_tipo),
            "por_tipo": por_tipo,
            "jerarquia": jerarquia,
            "cobertura": round(len(nodos["exactos"]) / total_nodos, 4)
            if total_nodos
            else 0.0,
        },
        "citas": {
            "plantilla": len(plantilla_citas),
            "parser": len(parser_citas),
            "exactas": len(citas["exactos"]),
            "exacto_normalizado": len(citas_norm["exactos"]),
            "coinciden": len(citas["exactos"]) + len(citas["parciales"]),
            "faltan": len(citas["faltan"]),
            "sobran": len(citas["sobran"]),
        },
    }


def _resumen_expertos(sidecar: dict[str, Any]) -> dict[str, Any]:
    total = 0
    abstenciones = 0
    por_experto: dict[str, dict[str, int]] = {}
    for pred in sidecar.get("predicciones") or []:
        total += 1
        info = pred.get("prediccion") or {}
        abstiene = bool(info.get("abstener"))
        if abstiene:
            abstenciones += 1
        nombre = str(pred.get("experto") or "?")
        fila = por_experto.setdefault(nombre, {"total": 0, "abstenciones": 0})
        fila["total"] += 1
        fila["abstenciones"] += int(abstiene)
    return {
        "predicciones": total,
        "abstenciones": abstenciones,
        "cobertura": round((total - abstenciones) / total, 4) if total else 0.0,
        "por_experto": por_experto,
        "experimental": True,
    }


def evaluar_proyecto_holdout(
    home: Path,
    proyecto: str,
    *,
    modelos_dir: Path,
    evidencia_dir: Path,
) -> dict[str, Any]:
    ruta = home / "proyectos" / proyecto
    verdad = cargar(ruta / "verdad" / "verdad.json")
    extraido = leer_json(ruta / "work" / "extracted.json")
    meta = leer_json(ruta / "proyecto.json") if (ruta / "proyecto.json").is_file() else {}
    fuente = fuente_de_extraido(extraido, meta=meta)
    paginas = paginas_de_fuente(fuente) if fuente else []
    fuente_id = (fuente or {}).get("id", "F01")

    inicio = time.perf_counter()
    simbolico = parsear(paginas, fuente_id)
    tiempo_simbolico = round((time.perf_counter() - inicio) * 1000, 2)

    lineas = lineas_de_proyecto(ruta, simbolico)
    inicio = time.perf_counter()
    fusion = fusionar(lineas, simbolico)
    hallazgos_hibrido = verificar(fusion["estructura"], lineas)
    tiempo_hibrido = round((time.perf_counter() - inicio) * 1000, 2)

    expert = None
    modelos = expertos_mod.cargar_modelos(modelos_dir)
    if modelos and lineas:
        inicio = time.perf_counter()
        sidecar = expertos_mod.aplicar_modelos(
            modelos, lineas, doc_id=proyecto, max_lineas=80
        )
        expert = _resumen_expertos(sidecar)
        expert["tiempo_ms"] = round((time.perf_counter() - inicio) * 1000, 2)

    fiscal_hallazgos = fiscal.revisar(verdad, paginas)
    grafo_simbolico = validar_grafo(simbolico)
    grafo_hibrido = validar_grafo(fusion["estructura"])
    return {
        "proyecto": proyecto,
        "tiempo_ms": {
            "simbolico": tiempo_simbolico,
            "hibrido": tiempo_hibrido,
        },
        "simbolico": metricas_parseo(verdad, simbolico),
        "hibrido": {
            **metricas_parseo(verdad, fusion["estructura"]),
            "revisiones": len(fusion["revisiones"]),
            "perdidas": fusion["perdidas"],
            "hallazgos_reparar": len(hallazgos_hibrido),
        },
        "expertos": expert,
        "fiscal": {
            "total": len(fiscal_hallazgos),
            "codigos": sorted(
                {str(h.get("codigo") or "?") for h in fiscal_hallazgos}
            ),
        },
        "grafo": {
            "simbolico": len(grafo_simbolico),
            "hibrido": len(grafo_hibrido),
        },
    }


def decidir_default(
    simbolico: dict[str, Any], hibrido: dict[str, Any]
) -> dict[str, Any]:
    """Promueve híbrido solo si iguala/supera al simbólico en holdout."""
    motivos: list[str] = []
    s_n = simbolico.get("nodos") or {}
    h_n = hibrido.get("nodos") or {}
    if float(h_n.get("f1_macro", 0.0)) < float(s_n.get("f1_macro", 0.0)):
        motivos.append("f1_macro_nodos_menor")
    if int(h_n.get("exacto_normalizado", 0)) < int(s_n.get("exacto_normalizado", 0)):
        motivos.append("nodos_normalizados_menor")
    jer_s = (s_n.get("jerarquia") or {}).get("coincide", 0)
    jer_h = (h_n.get("jerarquia") or {}).get("coincide", 0)
    if jer_h < jer_s:
        motivos.append("jerarquia_menor")
    if float(h_n.get("cobertura", 0.0)) < 0.20:
        motivos.append("cobertura_baja")
    if int(hibrido.get("perdidas", 0)) > 0:
        motivos.append("perdidas_de_texto")
    return {
        "modo_recomendado": "simbolico" if motivos else "hibrido",
        "motivos": motivos or ["hibrido_iguala_o_supera_simbolico"],
        "default_actual": "simbolico",
        "cambio_default": not motivos,
    }


def ejecutar_validacion(
    home: Path,
    manifiesto: dict[str, Any],
    *,
    modelos_dir: Path | None = None,
    evidencia_dir: Path | None = None,
) -> dict[str, Any]:
    hashes = verificar_manifiesto(home, manifiesto)
    modelos = modelos_dir or (REPO / "profiles" / "expertos")
    evidencia = evidencia_dir or (home / "evidencia")
    filas: list[dict[str, Any]] = []
    for doc in manifiesto.get("documentos") or []:
        if doc.get("split") != "holdout":
            continue
        proyecto = str(doc.get("proyecto") or "")
        try:
            filas.append(
                evaluar_proyecto_holdout(
                    home,
                    proyecto,
                    modelos_dir=modelos,
                    evidencia_dir=evidencia,
                )
            )
        except Exception as exc:  # noqa: BLE001 - se informa, no se oculta
            filas.append({"proyecto": proyecto, "error": f"{type(exc).__name__}: {exc}"})
    validas = [fila for fila in filas if "error" not in fila]
    agregado_sim = {
        "nodos": {
            "f1_macro": round(
                sum(f["simbolico"]["nodos"]["f1_macro"] for f in validas) / len(validas), 4
            )
            if validas
            else 0.0,
            "exacto_normalizado": sum(
                f["simbolico"]["nodos"]["exacto_normalizado"] for f in validas
            ),
            "cobertura": round(
                sum(f["simbolico"]["nodos"]["cobertura"] for f in validas) / len(validas), 4
            )
            if validas
            else 0.0,
            "jerarquia": {
                "coincide": sum(
                    f["simbolico"]["nodos"]["jerarquia"]["coincide"] for f in validas
                )
            },
        }
    }
    agregado_hib = {
        "nodos": {
            "f1_macro": round(
                sum(f["hibrido"]["nodos"]["f1_macro"] for f in validas) / len(validas), 4
            )
            if validas
            else 0.0,
            "exacto_normalizado": sum(
                f["hibrido"]["nodos"]["exacto_normalizado"] for f in validas
            ),
            "cobertura": round(
                sum(f["hibrido"]["nodos"]["cobertura"] for f in validas) / len(validas), 4
            )
            if validas
            else 0.0,
            "jerarquia": {
                "coincide": sum(
                    f["hibrido"]["nodos"]["jerarquia"]["coincide"] for f in validas
                )
            },
        },
        "perdidas": sum(f["hibrido"]["perdidas"] for f in validas),
    }
    return {
        "fecha": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "manifiesto": {
            "ok": hashes["ok"],
            "total": hashes["total"],
            "coinciden": hashes["coinciden"],
        },
        "holdout": filas,
        "decision_default": decidir_default(agregado_sim, agregado_hib),
        "recursos": {
            "ram_max_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument(
        "--manifiesto",
        type=Path,
        default=REPO / "docs" / "plan" / "MANIFIESTO_PARTICION.json",
    )
    parser.add_argument("--modelos", type=Path, default=REPO / "profiles" / "expertos")
    parser.add_argument("--salida", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    manifiesto = json.loads(args.manifiesto.read_text(encoding="utf-8"))
    informe = ejecutar_validacion(
        args.home, manifiesto, modelos_dir=args.modelos
    )
    if args.salida is not None:
        args.salida.parent.mkdir(parents=True, exist_ok=True)
        args.salida.write_text(
            json.dumps(informe, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if args.json:
        print(json.dumps(informe, ensure_ascii=False, indent=2))
    else:
        print(
            f"[F12] manifiesto {informe['manifiesto']['coinciden']}/"
            f"{informe['manifiesto']['total']} hashes ok · "
            f"holdout {len(informe['holdout'])} documento(s)"
        )
        for fila in informe["holdout"]:
            if "error" in fila:
                print(f"  {fila['proyecto']}: ERROR {fila['error']}")
                continue
            print(
                f"  {fila['proyecto']}: simbólico nodos "
                f"{fila['simbolico']['nodos']['exacto_normalizado']}/"
                f"{fila['simbolico']['nodos']['plantilla']} · híbrido "
                f"{fila['hibrido']['nodos']['exacto_normalizado']}/"
                f"{fila['hibrido']['nodos']['plantilla']} · "
                f"pérdidas {fila['hibrido']['perdidas']}"
            )
        decision = informe["decision_default"]
        print(
            f"  default recomendado: {decision['modo_recomendado']} "
            f"({', '.join(decision['motivos'])})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
