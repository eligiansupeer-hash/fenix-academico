#!/usr/bin/env python3
# ruff: noqa: E501, E741
"""Laboratorio neuro-simbólico: varios planes de parseo compiten y se auditan.

Uso:
    python tools/neuro_lab.py <proyecto> [--home DIR] [--json] [--ia] [--aprender]
    python tools/neuro_lab.py --todos [--home DIR] [--aprender]

No modifica el parser ni las plantillas humanas. Lee `work/extracted.json` y,
si existe, `verdad/verdad.json` solo para calibrar.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine import proveedores  # noqa: E402

from lab.neuro import auditoria, candidatos, features, ia, perfiles  # noqa: E402
from lab.neuro.red import cargar_red, guardar_pesos_aprendidos  # noqa: E402


def _paginas(proyecto_dir: Path) -> list[dict]:
    ruta = proyecto_dir / "work" / "extracted.json"
    if not ruta.is_file():
        return []
    ejecutado = json.loads(ruta.read_text(encoding="utf-8"))
    fuentes = [f for f in ejecutado.get("fuentes") or [] if f.get("texto")]
    if not fuentes:
        return []
    fuente = next(
        (f for f in fuentes if any(x in str(f.get("archivo", "")).lower() for x in ("programa", "program"))),
        fuentes[0],
    )
    paginas = []
    for indice, pagina in enumerate(fuente.get("texto") or [], 1):
        if isinstance(pagina, dict):
            paginas.append({"pagina": pagina.get("pagina") or indice, "texto": pagina.get("texto") or ""})
        else:
            paginas.append({"pagina": indice, "texto": str(pagina)})
    return paginas


def _verdad(proyecto_dir: Path) -> dict | None:
    ruta = proyecto_dir / "verdad" / "verdad.json"
    if not ruta.is_file():
        return None
    try:
        from fenix_engine.verdad import cargar

        return cargar(ruta)
    except Exception:  # noqa: BLE001
        return None


def procesar(proyecto: str, home: Path, usar_ia: bool, aprender: bool) -> dict:
    proyecto_dir = home / "proyectos" / proyecto
    paginas = _paginas(proyecto_dir)
    if not paginas:
        return {"proyecto": proyecto, "error": "sin work/extracted.json con texto"}
    verdad = _verdad(proyecto_dir)
    extra = features.cargar_neuronas_aprendidas()
    rasgos = features.extraer(paginas, extra)
    red = cargar_red()
    plan = red.plan(rasgos)
    perfil, tipo_perfil = perfiles.buscar_perfil(rasgos)
    if perfil and tipo_perfil == "exacta" and isinstance(perfil.get("plan"), dict):
        plan = {**plan, **perfil["plan"]}

    candidatos_lista = candidatos.construir_candidatos(paginas, rasgos, red)
    # Plan del perfil aprendido como candidato adicional.
    if perfil and isinstance(perfil.get("plan"), dict):
        try:
            res_perfil = candidatos.parse_neuronal(paginas, {**plan, **perfil["plan"]})
            candidatos_lista.append(
                candidatos.Candidato("plan_aprendido", "plan de perfil aprendido", paginas, res_perfil, "perfil")
            )
        except Exception:  # noqa: BLE001
            pass

    if usar_ia:
        vocab = features.vocabulario_desconocido(paginas)
        plan_ia = ia.proponer_plan(rasgos, vocab)
        if ia.plan_valido(plan_ia):
            try:
                res_ia = candidatos.parse_neuronal(paginas, {**plan, **plan_ia})
                candidatos_lista.append(
                    candidatos.Candidato("plan_ia", "propuesta IA (Numes/DeepSeek) auditada", paginas, res_ia, "ia")
                )
            except Exception:  # noqa: BLE001
                pass

    resultados = []
    with tempfile.TemporaryDirectory(prefix="fenix_neuro_") as tmp:
        for candidato in candidatos_lista:
            resultados.append(
                auditoria.auditar(paginas, candidato.resultado, verdad, rasgos)
            )
        # Los candidatos viven en memoria; el temporal se elimina al salir.
        ruta_tmp = Path(tmp)
    temporales = not ruta_tmp.exists()
    seleccion = auditoria.seleccionar(candidatos_lista, resultados)
    elegido = candidatos_lista[seleccion["indice"]]
    plan_elegido = dict(plan)
    plan_elegido["motor"] = elegido.nombre
    if elegido.nombre == "plan_neuronas":
        plan_elegido.update(red.plan(rasgos))
    elif elegido.origen == "ia":
        plan_elegido.update(ia.proponer_plan(rasgos, features.vocabulario_desconocido(paginas)))

    aprendizaje = {"aprendio": False, "motivo": "desactivado"}
    if aprender:
        aprendizaje = perfiles.aprender(
            proyecto,
            rasgos,
            plan_elegido,
            resultados[seleccion["indice"]],
            paginas,
            verdad,
        )
        if aprendizaje.get("aprendio"):
            guardar_pesos_aprendidos(red)

    return {
        "proyecto": proyecto,
        "paginas": len(paginas),
        "huella": features.firma(rasgos),
        "plan_red": {k: v for k, v in plan.items() if k not in ("activaciones",)},
        "clases": red.clases(rasgos),
        "perfil": tipo_perfil,
        "candidatos": [
            {
                "nombre": candidato.nombre,
                "descripcion": candidato.descripcion,
                "puntaje": resultados[indice]["puntaje"],
                "plantilla": resultados[indice].get("plantilla"),
                "cobertura": resultados[indice]["cobertura"],
                "estructura": resultados[indice]["estructura"],
                "citas": resultados[indice]["citas"],
                "metricas_nodos": resultados[indice]["metricas_nodos"],
                "metricas_citas": resultados[indice]["metricas_citas"],
            }
            for indice, candidato in enumerate(candidatos_lista)
        ],
        "seleccionado": seleccion,
        "aprendizaje": aprendizaje,
        "temporales_limpiados": temporales,
        "verdad": verdad is not None,
    }


def imprimir(fila: dict) -> None:
    if "error" in fila:
        print(f"{fila['proyecto']}: {fila['error']}")
        return
    sel = fila["seleccionado"]
    print(f"\n{fila['proyecto']} · página(s) {fila['paginas']} · plan red {fila['plan_red'].get('contenedor')}/{fila['plan_red'].get('punto')} · perfil {fila['perfil']}")
    print(f"  ELEGIDO: {sel['nombre']} · puntaje {sel['puntaje']} · margen {sel['margen']}")
    for cand in fila["candidatos"]:
        extras = f" · plantilla {cand['plantilla']}" if cand.get("plantilla") is not None else ""
        print(
            f"    {cand['nombre']:26s} {cand['puntaje']:.3f}{extras} "
            f"· U{cand['metricas_nodos']['unidades']} P{cand['metricas_nodos']['puntos']} "
            f"C{cand['metricas_citas']['total']} cob {cand['cobertura']:.2f}"
        )
    print(f"  temporales limpiados: {fila['temporales_limpiados']} · aprendizaje: {fila['aprendizaje']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Laboratorio neuro-simbólico Fénix.")
    parser.add_argument("proyecto", nargs="?", help="id del proyecto")
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")))
    parser.add_argument("--todos", action="store_true", help="todos los proyectos con extraído")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--ia", action="store_true", help="pedir un plan candidato a Numes/DeepSeek")
    parser.add_argument("--aprender", action="store_true", help="guardar perfil/neuronas si supera umbral")
    parser.add_argument("--probar-api", action="store_true", help="probar el pool de proveedores IA")
    args = parser.parse_args(argv)
    if args.probar_api:
        print(json.dumps(proveedores.probar_proveedores(), ensure_ascii=False, indent=2))
        return 0

    if args.todos:
        proyectos = sorted(
            p.parent.parent.name
            for p in (args.home / "proyectos").glob("*/work/extracted.json")
        )
    elif args.proyecto:
        proyectos = [args.proyecto]
    else:
        parser.error("indicá un proyecto o --todos")

    filas = [procesar(p, args.home, args.ia, args.aprender) for p in proyectos]
    if args.json:
        print(json.dumps(filas, ensure_ascii=False, indent=2, default=str))
    else:
        for fila in filas:
            imprimir(fila)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
