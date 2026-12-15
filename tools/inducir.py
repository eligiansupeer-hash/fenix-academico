#!/usr/bin/env python3
"""Inducir un perfil de formato desde las correcciones humanas de un proyecto.

Uso:
    python tools/inducir.py <proyecto> [--revision RUTA] [--escribir]
                            [--perfiles DIR] [--json]

Lee ``work/extracted.json`` (o ``work/lineas.json`` si existe) del proyecto y
la revisión humana (por defecto ``~/Desktop/verificacion-<slug>.json``),
induce un perfil sin LLM, lo reproduce sobre el documento y mide la tasa
contra las correcciones. Con ``--escribir`` guarda ``profiles/<id>.json``
**solo** si el perfil se acepta y no pisa un perfil con otro id.

Códigos de salida: 0 análisis hecho (y escritura si correspondía), 1 pedido de
escritura de un perfil no aceptado, 2 faltan datos de entrada.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.inducir import (  # noqa: E402
    evaluar_holdout,
    evaluar_induccion,
    inducir,
    propuesta,
    serializar_propuesta,
)
from fenix_engine.parse import sanear_ocr  # noqa: E402
from fenix_engine.paths import proyecto as ruta_proyecto  # noqa: E402
from fenix_engine.paths import slug  # noqa: E402
from fenix_engine.perfiles import Perfil, cargar_de_texto, guardar  # noqa: E402

SECCIONES = ("unidades", "puntos", "bibliografia")


def _leer_json(ruta: Path) -> dict[str, Any]:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _clave_fila(seccion: str, fila: dict, posicion: int) -> str:
    if seccion == "bibliografia":
        indice = fila.get("indice")
        return f"i:{indice}" if isinstance(indice, int) else f"p:{posicion}"
    codigo = str(fila.get("codigo") or "").strip()
    return f"c:{codigo}" if codigo else f"p:{posicion}"


def _fusionar_seccion(base: list[dict], pasada: list[dict], seccion: str) -> list[dict]:
    """Fusiona un ``.pasada1``: gana la fila con texto en «correcto».

    Misma semántica que ``tools/aceptacion.py``: si ambas traen ``correcto``,
    gana la pasada corregida; si ninguna lo trae y el estado difiere, vale el
    estado de la pasada (para no degradar un «falso» corregido a snapshot).
    """
    por_clave = {_clave_fila(seccion, fila, i): fila for i, fila in enumerate(pasada)}
    usadas: set[int] = set()
    fusionadas: list[dict] = []
    for posicion, fila in enumerate(base):
        clave = _clave_fila(seccion, fila, posicion)
        otra = por_clave.get(clave)
        if otra is None:
            fusionadas.append(fila)
            continue
        usadas.add(id(otra))
        correcto = str(fila.get("correcto") or "").strip()
        correcto_otra = str(otra.get("correcto") or "").strip()
        if correcto_otra:
            fusionadas.append(otra)
        elif correcto:
            fusionadas.append(fila)
        elif str(fila.get("estado") or "") != str(otra.get("estado") or ""):
            fusionadas.append(otra)
        else:
            fusionadas.append(fila)
    for fila in pasada:
        if id(fila) not in usadas:
            fusionadas.append(fila)
    return fusionadas


def cargar_revision(ruta: Path) -> dict[str, Any]:
    """Revisión y su ``.pasada1`` fusionada cuando exista."""
    datos = _leer_json(ruta)
    pasada = ruta.with_name(ruta.name + ".pasada1")
    if pasada.is_file():
        otra = _leer_json(pasada)
        for seccion in SECCIONES:
            if otra.get(seccion):
                datos[seccion] = _fusionar_seccion(
                    list(datos.get(seccion) or []), list(otra[seccion]), seccion
                )
            elif not datos.get(seccion):
                datos[seccion] = list(otra.get(seccion) or [])
        datos.setdefault("documento", otra.get("documento"))
    return datos


def construir_lineas(extracted: dict[str, Any], trabajo: Path) -> list[dict]:
    """Líneas del documento con ``texto``, ``pagina`` e ``indice`` global."""
    ruta_lineas = trabajo / "lineas.json"
    if ruta_lineas.is_file():
        datos = _leer_json(ruta_lineas)
        lineas: list[dict] = []
        for fuente in datos.get("fuentes") or []:
            for linea in fuente.get("lineas") or []:
                lineas.append(
                    {
                        "texto": str(linea.get("texto") or ""),
                        "pagina": int(linea.get("pagina") or 0),
                        "indice": len(lineas),
                        "fuente": fuente.get("id"),
                        "negrita": linea.get("negrita", 0.0),
                        "sangria": linea.get("sangria", 0.0),
                        "tamano": linea.get("tamano", 0.0),
                        "y0": linea.get("y0", 0.0),
                        "es_vineta": bool(linea.get("es_vineta")),
                    }
                )
        if lineas:
            return lineas

    lineas = []
    for fuente in extracted.get("fuentes") or []:
        for pagina in fuente.get("texto") or []:
            for texto in sanear_ocr(str(pagina.get("texto") or "")):
                if texto.strip():
                    lineas.append(
                        {
                            "texto": texto,
                            "pagina": int(pagina.get("pagina") or 0),
                            "indice": len(lineas),
                            "fuente": fuente.get("id"),
                        }
                    )
    return lineas


def _revision_por_defecto(nombre: str) -> Path:
    carpeta = Path(os.environ.get("FENIX_REVISIONES") or Path.home() / "Desktop")
    return carpeta / f"verificacion-{slug(nombre)}.json"


def _reglas_legibles(reglas: dict[str, Any]) -> list[tuple[str, int, str]]:
    filas: list[tuple[str, int, str]] = []
    for nombre, regla in sorted(reglas.items()):
        valor = regla.get("valor") if isinstance(regla, dict) else regla
        soporte = regla.get("soporte", 0) if isinstance(regla, dict) else 0
        evidencia = regla.get("evidencia", {}) if isinstance(regla, dict) else {}
        pagina = evidencia.get("pagina", "?")
        detalle = regla.get("detalle") if isinstance(regla, dict) else None
        texto = json.dumps(valor, ensure_ascii=False)
        if detalle:
            texto += " " + json.dumps(detalle, ensure_ascii=False, sort_keys=True)
        filas.append((nombre, int(soporte), f"{texto}  · pág. {pagina}"))
    return filas


def imprimir(prop: dict[str, Any], ev: dict[str, Any], descartadas: list[dict]) -> None:
    print(f"PROPUESTA DE PERFIL · {prop['id']}  (v{prop['version']})")
    print(f"  predicado: {json.dumps(prop['predicado'], ensure_ascii=False, sort_keys=True)}")
    print()
    print("REGLAS INDUCIDAS (soporte = filas humanas que la respaldan)")
    cabecera = f"  {'regla':<38} {'soporte':>7}  valor / detalle"
    print(cabecera)
    print("  " + "-" * (len(cabecera) - 2))
    for nombre, soporte, valor in _reglas_legibles(prop["reglas"]):
        print(f"  {nombre:<38} {soporte:>7}  {valor}")
    if descartadas:
        print()
        print("REGLAS DESCARTADAS (soporte < 2: una sola fila es anécdota)")
        for regla in descartadas:
            print(
                f"  {regla['regla']:<38} {regla['soporte']:>7}  "
                f"{json.dumps(regla.get('valor'), ensure_ascii=False)}"
            )
    print()
    total = ev.get("total_verdades", 0)
    print(
        f"REPRODUCCIÓN · {len(ev['aciertos'])}/{total} verdades humanas · "
        f"tasa {ev['tasa']:.3f} · {'ACEPTADO' if ev['aceptado'] else 'RECHAZADO'}"
    )
    empeora = ev.get("filas_que_empeora") or []
    print(f"  filas que empeoran: {len(empeora)}")
    for fila in empeora:
        print(f"    {fila['tipo']:<6} {fila['codigo']:<6} {fila['texto'][:80]}")
    for fila in ev.get("errores") or []:
        if fila in empeora:
            continue
        print(f"  error  {fila['tipo']:<6} {fila['codigo']:<6} {fila['texto'][:80]}")
    print()
    print(f"  provenance: {json.dumps(prop['provenance'], ensure_ascii=False)}")


def _mismo_contenido(uno: Perfil, otro: Perfil) -> bool:
    return (
        uno.predicado == otro.predicado
        and uno.reglas == otro.reglas
        and uno.evidencia == otro.evidencia
    )


def escribir(perfil: Perfil, aceptado: bool, carpeta: Path) -> tuple[Path | None, str]:
    """Guarda ``<id>.json`` sin pisar un perfil de otro id."""
    if not aceptado:
        return None, "perfil no aceptado: no se escribe"
    destino = carpeta / f"{perfil.id}.json"
    if destino.exists():
        try:
            existente = cargar_de_texto(destino.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            return None, f"no se pudo leer el perfil existente {destino.name}: {error}"
        if existente.id != perfil.id:
            return None, (
                f"{destino.name} ya existe con id «{existente.id}» distinto de "
                f"«{perfil.id}»: no se sobrescribe"
            )
        if _mismo_contenido(existente, perfil):
            return destino, f"ya existe idéntico: {destino}"
        perfil = Perfil(
            id=perfil.id,
            version=existente.version + 1,
            predicado=perfil.predicado,
            reglas=perfil.reglas,
            evidencia=perfil.evidencia,
        )
    guardar(perfil, destino)
    return destino, f"escrito: {destino} (v{perfil.version})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inducir un perfil sin LLM.")
    parser.add_argument("proyecto", help="nombre del proyecto (bajo FENIX_HOME/proyectos)")
    parser.add_argument(
        "--revision",
        type=Path,
        help="JSON de revisión (por defecto ~/Desktop/verificacion-<slug>.json)",
    )
    parser.add_argument("--escribir", action="store_true", help="guardar profiles/<id>.json")
    parser.add_argument(
        "--holdout",
        type=Path,
        default=None,
        help="revisión JSON de un documento de holdout separado (obligatoria para --escribir)",
    )
    parser.add_argument(
        "--holdout-proyecto",
        default=None,
        help=(
            "proyecto del holdout bajo FENIX_HOME/proyectos "
            "(por defecto, el documento de --holdout)"
        ),
    )
    parser.add_argument(
        "--perfiles", type=Path, default=REPO / "profiles", help="carpeta de perfiles"
    )
    parser.add_argument("--json", action="store_true", help="imprimir la propuesta como JSON")
    args = parser.parse_args(argv)

    try:
        proyecto = ruta_proyecto(args.proyecto)
    except SystemExit as error:
        print(error, file=sys.stderr)
        return 2
    trabajo = proyecto / "work"
    extraido = trabajo / "extracted.json"
    if not extraido.is_file():
        print(f"[error] no existe {extraido}", file=sys.stderr)
        return 2

    revision = args.revision or _revision_por_defecto(args.proyecto)
    if not revision.is_file():
        print(f"[error] no existe la revisión {revision}", file=sys.stderr)
        return 2

    extracted = _leer_json(extraido)
    lineas = construir_lineas(extracted, trabajo)
    if not lineas:
        print("[error] el proyecto no tiene líneas extraídas", file=sys.stderr)
        return 2

    correcciones = cargar_revision(revision)
    fuente = (extracted.get("fuentes") or [{}])[0]
    correcciones["documento"] = correcciones.get("documento") or fuente.get("archivo") or ""
    correcciones["sha256"] = fuente.get("sha256") or correcciones.get("sha256")

    try:
        induccion = inducir(lineas, correcciones)
    except ValueError as error:
        print(f"[error] no se pudo inducir un perfil: {error}", file=sys.stderr)
        return 2
    perfil = induccion["perfil"]
    evaluacion = evaluar_induccion(perfil, lineas, correcciones)
    prop = propuesta(perfil, evaluacion)
    evaluacion_publicacion = evaluacion
    holdout_info: dict[str, Any] | None = None
    if args.holdout is not None:
        if not args.holdout.is_file():
            print(f"[error] no existe la revisión de holdout {args.holdout}", file=sys.stderr)
            return 2
        nombre_holdout = args.holdout_proyecto
        if not nombre_holdout:
            bruto = str(cargar_revision(args.holdout).get("documento") or "")
            nombre_holdout = Path(bruto).stem if Path(bruto).suffix else bruto
            nombre_holdout = slug(nombre_holdout) if nombre_holdout else ""
        if not nombre_holdout:
            print(
                "[error] indicá --holdout-proyecto para ubicar el documento de holdout",
                file=sys.stderr,
            )
            return 2
        try:
            ruta_holdout = ruta_proyecto(nombre_holdout)
        except SystemExit as error:
            print(error, file=sys.stderr)
            return 2
        extraido_holdout = ruta_holdout / "work" / "extracted.json"
        if not extraido_holdout.is_file():
            print(f"[error] no existe {extraido_holdout}", file=sys.stderr)
            return 2
        datos_holdout = _leer_json(extraido_holdout)
        lineas_holdout = construir_lineas(datos_holdout, ruta_holdout / "work")
        if not lineas_holdout:
            print("[error] el holdout no tiene líneas extraídas", file=sys.stderr)
            return 2
        correcciones_holdout = cargar_revision(args.holdout)
        fuente_holdout = (datos_holdout.get("fuentes") or [{}])[0]
        correcciones_holdout["documento"] = (
            correcciones_holdout.get("documento")
            or fuente_holdout.get("archivo")
            or ""
        )
        correcciones_holdout["sha256"] = (
            fuente_holdout.get("sha256") or correcciones_holdout.get("sha256")
        )
        evaluacion_publicacion = evaluar_holdout(
            perfil,
            lineas,
            correcciones,
            lineas_holdout,
            correcciones_holdout,
        )
        holdout_info = {
            "proyecto": ruta_holdout.name,
            "aceptado": evaluacion_publicacion["aceptado"],
            "motivo": evaluacion_publicacion["motivo"],
            "tasa": evaluacion_publicacion["tasa"],
            "total_verdades": evaluacion_publicacion["total_verdades"],
            "errores": evaluacion_publicacion["errores"],
            "filas_que_empeora": evaluacion_publicacion["filas_que_empeora"],
            "train": evaluacion_publicacion["train"],
        }
        prop = propuesta(perfil, evaluacion_publicacion)

    if args.json:
        print(serializar_propuesta(prop), end="")
    else:
        imprimir(prop, evaluacion, induccion["descartadas"])
        if holdout_info is not None:
            print()
            print(
                f"HOLDOUT {holdout_info['proyecto']} · "
                f"{holdout_info['total_verdades'] - len(holdout_info['errores'])}/"
                f"{holdout_info['total_verdades']} · tasa {holdout_info['tasa']:.3f} · "
                f"{'ACEPTADO' if holdout_info['aceptado'] else 'RECHAZADO'} "
                f"({holdout_info['motivo']})"
            )

    if args.escribir:
        if holdout_info is None:
            print(
                "[escribir] perfil no aceptado: falta --holdout separado (no se publica "
                "un perfil evaluado solo in-sample)",
                file=sys.stderr,
            )
            return 1
        if not holdout_info["aceptado"]:
            print(
                f"[escribir] perfil no aceptado en holdout: {holdout_info['motivo']}",
                file=sys.stderr,
            )
            return 1
        destino, mensaje = escribir(
            perfil, bool(evaluacion_publicacion["aceptado"]), args.perfiles
        )
        print(f"[escribir] {mensaje}", file=sys.stderr)
        if destino is None:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
