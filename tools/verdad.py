#!/usr/bin/env python3
"""CLI de la plantilla de verdad humana (nunca se la pasa al parser).

Uso:
    python tools/verdad.py nuevo <proyecto> [--salida RUTA] [--forzar]
    python tools/verdad.py validar RUTA
    python tools/verdad.py arbol <proyecto> [--verdad RUTA]
    python tools/verdad.py comparar <proyecto> [--verdad RUTA] [--json]

La plantilla vive por defecto en
``$FENIX_HOME/proyectos/<slug>/verdad/verdad.json`` y se compara contra
``$FENIX_HOME/proyectos/<slug>/work/parsed.json``. ``comparar`` imprime primero
la tabla por tipo (plantilla/parser/coinciden/faltan/sobran) y después las
diferencias; la jerarquía va aparte porque es informativa.

Códigos de salida de ``comparar``: 0 sin diferencias, 1 con diferencias,
2 si falta la plantilla (o el ``parsed.json``). ``nuevo`` no pisa una
plantilla existente salvo ``--forzar`` (la verdad es humana: no se regenera).
``validar`` acepta v1 y v2; ``arbol`` y ``comparar`` muestran siempre el árbol
v2 (una plantilla v1 se convierte en memoria).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.paths import raiz, slug  # noqa: E402
from fenix_engine.verdad import (  # noqa: E402
    cargar,
    comparar_detallado,
    comparar_observaciones,
    guardar,
    validar,
    verdad_vacia,
)

ANCHO_CELDA = 38


def _recortar(texto: object, ancho: int = ANCHO_CELDA) -> str:
    cadena = " ".join(str(texto or "").split())
    if len(cadena) <= ancho:
        return cadena
    return cadena[: ancho - 1] + "…"


def _tabla(difs: list[dict]) -> str:
    cabecera = ("TIPO", "NIVEL", "CONTEXTO", "ESPERADO", "OBTENIDO", "PÁG", "DETALLE")
    filas = [cabecera]
    for dif in difs:
        filas.append(
            (
                str(dif.get("tipo", "")),
                str(dif.get("nivel", "")),
                _recortar(dif.get("contexto"), 22),
                _recortar(dif.get("esperado")),
                _recortar(dif.get("obtenido")),
                str(dif.get("pagina") or ""),
                _recortar(dif.get("detalle"), 44),
            )
        )
    anchos = [max(len(fila[col]) for fila in filas) for col in range(len(cabecera))]
    lineas = []
    for posicion, fila in enumerate(filas):
        linea = "  ".join(
            celda.ljust(anchos[col]) for col, celda in enumerate(fila)
        ).rstrip()
        lineas.append(linea)
        if posicion == 0:
            lineas.append("  ".join("-" * ancho for ancho in anchos))
    return "\n".join(lineas)


def _tabla_por_tipo(filas: list[dict]) -> str:
    """Tabla de cobertura por tipo: plantilla/parser/coinciden/faltan/sobran."""
    cabecera = ("TIPO", "PLANTILLA", "PARSER", "COINCIDEN", "FALTAN", "SOBRAN")
    cuerpo = [cabecera]
    for fila in filas:
        tipo = str(fila.get("tipo", ""))
        if not fila.get("modelado", True):
            tipo += " *"
        cuerpo.append(
            (
                tipo,
                str(fila.get("plantilla", 0)),
                str(fila.get("parser", 0)),
                str(fila.get("coinciden", 0)),
                str(fila.get("faltan", 0)),
                str(fila.get("sobran", 0)),
            )
        )
    if filas:
        cuerpo.append(
            (
                "TOTAL",
                str(sum(fila.get("plantilla", 0) for fila in filas)),
                str(sum(fila.get("parser", 0) for fila in filas)),
                str(sum(fila.get("coinciden", 0) for fila in filas)),
                str(sum(fila.get("faltan", 0) for fila in filas)),
                str(sum(fila.get("sobran", 0) for fila in filas)),
            )
        )
    anchos = [max(len(fila[col]) for fila in cuerpo) for col in range(len(cabecera))]
    lineas = []
    for posicion, fila in enumerate(cuerpo):
        lineas.append(
            "  ".join(celda.ljust(anchos[col]) for col, celda in enumerate(fila)).rstrip()
        )
        if posicion == 0:
            lineas.append("  ".join("-" * ancho for ancho in anchos))
    return "\n".join(lineas)


def _lineas_arbol(nodos: list, profundidad: int = 0) -> list[str]:
    """Árbol legible con sangría; sirve para ver la jerarquía de un vistazo."""
    lineas: list[str] = []
    for nodo in nodos or []:
        nodo = nodo if isinstance(nodo, dict) else {}
        tipo = _recortar(nodo.get("tipo") or "(sin tipo)", 24)
        titulo = _recortar(nodo.get("titulo"), 62)
        citas = nodo.get("citas") or []
        marca = f"  [{len(citas)} cita(s)]" if citas else ""
        lineas.append("  " * profundidad + f"{tipo}: {titulo}{marca}")
        lineas.extend(_lineas_arbol(nodo.get("hijos") or [], profundidad + 1))
    return lineas


def _arbol_texto(plantilla: dict) -> str:
    lineas = _lineas_arbol(plantilla.get("nodos") or [])
    generales = plantilla.get("citas_generales") or []
    if generales:
        lineas.append(f"citas generales  [{len(generales)}]")
    if not lineas:
        return "(sin nodos)"
    return "\n".join(lineas)


def _ruta_proyecto(nombre: str) -> Path:
    return raiz() / "proyectos" / slug(nombre)


def _ruta_verdad(proyecto: Path, opcion: str | None) -> Path:
    return Path(opcion).expanduser() if opcion else proyecto / "verdad" / "verdad.json"


def _cmd_nuevo(args: argparse.Namespace) -> int:
    proyecto = _ruta_proyecto(args.proyecto)
    destino = (
        Path(args.salida).expanduser()
        if args.salida
        else proyecto / "verdad" / "verdad.json"
    )
    if destino.exists() and not args.forzar:
        print(f"[error] ya existe la plantilla: {destino}")
        print("        no se pisa una verdad humana; usá --forzar para reemplazarla")
        return 1
    plantilla = verdad_vacia(documento=args.proyecto, proyecto=slug(args.proyecto))
    guardar(plantilla, destino)
    print(destino)
    return 0


def _cmd_validar(args: argparse.Namespace) -> int:
    ruta = Path(args.ruta).expanduser()
    if not ruta.is_file():
        print(f"[error] no existe el archivo: {ruta}")
        return 2
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        print(f"[error] JSON inválido en {ruta}: {error}")
        return 2
    errores = validar(datos)
    if not errores:
        print(f"OK: {ruta}")
        return 0
    print(f"{len(errores)} error(es) en {ruta}:")
    for error in errores:
        print(f"  - {error}")
    return 1


def _cargar_plantilla(ruta: Path) -> dict | None:
    if not ruta.is_file():
        print(f"[error] falta la plantilla de verdad: {ruta}")
        print("        creala con: python tools/verdad.py nuevo <proyecto>")
        return None
    try:
        return cargar(ruta)
    except (json.JSONDecodeError, ValueError) as error:
        print(f"[error] plantilla inválida ({ruta}):\n{error}")
        return None


def _cmd_arbol(args: argparse.Namespace) -> int:
    proyecto = _ruta_proyecto(args.proyecto)
    verdad_ruta = _ruta_verdad(proyecto, args.verdad)
    plantilla = _cargar_plantilla(verdad_ruta)
    if plantilla is None:
        return 2
    print(f"verdad:  {verdad_ruta}")
    print(_arbol_texto(plantilla))
    return 0


def _cmd_comparar(args: argparse.Namespace) -> int:
    proyecto = _ruta_proyecto(args.proyecto)
    verdad_ruta = _ruta_verdad(proyecto, args.verdad)
    plantilla = _cargar_plantilla(verdad_ruta)
    if plantilla is None:
        return 2
    parsed_ruta = proyecto / "work" / "parsed.json"
    if not parsed_ruta.is_file():
        print(f"[error] falta el parseo del proyecto: {parsed_ruta}")
        return 2
    try:
        parsed = json.loads(parsed_ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        print(f"[error] parsed.json inválido: {error}")
        return 2

    detalle = comparar_detallado(plantilla, parsed)
    diffs = detalle["diferencias"]
    totales = detalle["resumen"]
    nota = comparar_observaciones(plantilla, parsed)

    if args.json:
        salida = {
            "tabla": detalle["tabla"],
            "coincidencias": detalle["coincidencias"],
            "diferencias": diffs,
            "resumen": totales,
        }
        if nota:
            salida["observaciones"] = nota
        print(json.dumps(salida, ensure_ascii=False, indent=2))
        return 1 if diffs else 0

    print(f"verdad:  {verdad_ruta}")
    print(f"parsed:  {parsed_ruta}")
    print()
    print("árbol de la plantilla:")
    print(_arbol_texto(plantilla))
    if nota:
        print()
        print(f"[observaciones] {nota}")
    print()
    print("por tipo:")
    print(_tabla_por_tipo(detalle["tabla"]))
    if any(not fila.get("modelado", True) for fila in detalle["tabla"]):
        print("  * nivel que el parser no modela: no genera faltas")
    print()
    if not diffs:
        print("sin diferencias: el parser reproduce la plantilla")
        return 0

    informativas = [dif for dif in diffs if dif.get("tipo") == "jerarquia_distinta"]
    estructurales = [dif for dif in diffs if dif.get("tipo") != "jerarquia_distinta"]
    if estructurales:
        print(_tabla(estructurales))
    else:
        print("sin diferencias estructurales")
    if informativas:
        print()
        print("jerarquía (informativa, no cuenta como falta ni sobra):")
        print(_tabla(informativas))
    avisos = sum(totales["informativas"].values())
    tipos = ", ".join(f"{tipo}={n}" for tipo, n in totales["por_tipo"].items() if n)
    niveles = ", ".join(f"{nivel}={n}" for nivel, n in totales["por_nivel"].items() if n)
    print()
    print(
        f"{totales['total'] - avisos} diferencia(s)  |  {tipos}  |  {niveles}"
        + (f"  |  avisos de jerarquía={avisos}" if avisos else "")
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Plantilla de verdad humana para comparar versiones del parser."
    )
    subparsers = parser.add_subparsers(dest="comando", required=True)

    nuevo = subparsers.add_parser("nuevo", help="crea una plantilla vacía (v2)")
    nuevo.add_argument("proyecto")
    nuevo.add_argument("--salida", help="ruta destino (por defecto verdad/verdad.json)")
    nuevo.add_argument("--forzar", action="store_true", help="pisa una plantilla existente")
    nuevo.set_defaults(func=_cmd_nuevo)

    validar_parser = subparsers.add_parser("validar", help="valida una plantilla (v1 o v2)")
    validar_parser.add_argument("ruta")
    validar_parser.set_defaults(func=_cmd_validar)

    arbol_parser = subparsers.add_parser("arbol", help="imprime el árbol de la plantilla")
    arbol_parser.add_argument("proyecto")
    arbol_parser.add_argument("--verdad", help="ruta de la plantilla")
    arbol_parser.set_defaults(func=_cmd_arbol)

    comparar_parser = subparsers.add_parser("comparar", help="compara contra work/parsed.json")
    comparar_parser.add_argument("proyecto")
    comparar_parser.add_argument("--verdad", help="ruta de la plantilla")
    comparar_parser.add_argument("--json", action="store_true", help="salida JSON completa")
    comparar_parser.set_defaults(func=_cmd_comparar)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
