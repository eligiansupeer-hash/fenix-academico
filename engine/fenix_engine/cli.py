"""Consola del motor. Cada verbo es una etapa. La UI solo llama verbos."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .batch import imprimir_tabla, procesar_carpeta
from .exportar import exportar_markdown
from .ingest import estado, ingerir
from .parse import parsear_proyecto
from .paths import crear, proyecto

PENDIENTES = {
    "profile": "síntesis por perfil",
    "validate": "verificación de citas contra el texto extraído",
    "assemble": "paquete .fenix + PDF/DOCX",
}


def _pendiente(nombre: str) -> int:
    print(f"[fase 0] '{nombre}' todavía no está implementado: {PENDIENTES[nombre]}")
    return 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fenix", description="Motor académico Fénix")
    parser.add_argument("--version", action="version", version=f"fenix {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="extrae texto por página de raw/")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--proyecto", required=True)
    p.add_argument("--catedra", default="")
    p.add_argument("--carrera", default="")

    pa = sub.add_parser("parse", help="estructura unidades, puntos y citas")
    pa.add_argument("proyecto")

    e = sub.add_parser("export", help="genera un .md legible de lo parseado")
    e.add_argument("proyecto")

    b = sub.add_parser("batch", help="procesa una carpeta y reporta calidad")
    b.add_argument("carpeta", type=Path)

    s = sub.add_parser("status", help="estado de las etapas")
    s.add_argument("proyecto")

    for nombre in PENDIENTES:
        sp = sub.add_parser(nombre)
        sp.add_argument("proyecto")

    args = parser.parse_args(argv)

    if args.cmd == "ingest":
        ruta = crear(args.proyecto, args.catedra, args.carrera)
        if args.carpeta.is_dir():
            for archivo in args.carpeta.iterdir():
                destino = ruta / "raw" / archivo.name
                if archivo.is_file() and not destino.exists():
                    destino.write_bytes(archivo.read_bytes())
        datos = ingerir(ruta)
        total = sum(f.get("paginas", 0) for f in datos["fuentes"])
        print(f"[ok] {len(datos['fuentes'])} fuente(s), {total} página(s) -> {ruta / 'work'}")
        return 0

    if args.cmd == "parse":
        resultado = parsear_proyecto(proyecto(args.proyecto))
        puntos = sum(len(u["puntos"]) for u in resultado["unidades"])
        print(
            f"[ok] {len(resultado['unidades'])} unidad(es), {puntos} punto(s), "
            f"{len(resultado['citas'])} cita(s) | estilo: {resultado['estilo_jerarquia']}"
        )
        return 0

    if args.cmd == "export":
        destino = exportar_markdown(proyecto(args.proyecto))
        print(f"[ok] {destino}")
        return 0

    if args.cmd == "batch":
        filas = procesar_carpeta(args.carpeta, destino=args.carpeta)
        imprimir_tabla(filas)
        return 0

    if args.cmd == "status":
        print(json.dumps(estado(proyecto(args.proyecto)), ensure_ascii=False, indent=2))
        return 0

    if args.cmd in PENDIENTES:
        proyecto(args.proyecto)
        return _pendiente(args.cmd)

    return 2


if __name__ == "__main__":
    sys.exit(main())
