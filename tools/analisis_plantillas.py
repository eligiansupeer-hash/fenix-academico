#!/usr/bin/env python3
"""Analiza todas las plantillas de verdad de un FENIX_HOME.

Para cada proyecto con `verdad/verdad.json`:
  - compara contra `work/parsed.json` (tabla por tipo);
  - corre el fiscal sobre la plantilla;
  - acumula por tipo y por código de hallazgo.

Salida: tabla por documento, totales por tipo y ranking de causas, en Markdown
y JSON. Solo lectura.

Uso:
    python tools/analisis_plantillas.py [--home DIR] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.fiscal import revisar  # noqa: E402
from fenix_engine.fuentes import fuente_de_extraido, paginas_de_fuente  # noqa: E402
from fenix_engine.verdad import cargar, comparar_detallado  # noqa: E402

EXTRAIDO_NOMBRES = ("programa", "program")


def _paginas(proyecto: Path) -> list[dict]:
    ruta = proyecto / "work" / "extracted.json"
    if not ruta.is_file():
        return []
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    meta_ruta = proyecto / "proyecto.json"
    meta = (
        json.loads(meta_ruta.read_text(encoding="utf-8"))
        if meta_ruta.is_file()
        else {}
    )
    return paginas_de_fuente(fuente_de_extraido(datos, meta=meta))


def analizar(home: Path) -> dict:
    proyectos = sorted((home / "proyectos").glob("*"))
    filas: list[dict] = []
    totales: dict[str, Counter] = defaultdict(Counter)
    causas: Counter = Counter()

    for proyecto in proyectos:
        verdad_ruta = proyecto / "verdad" / "verdad.json"
        parsed_ruta = proyecto / "work" / "parsed.json"
        if not verdad_ruta.is_file() or not parsed_ruta.is_file():
            continue
        plantilla = cargar(verdad_ruta)
        parsed = json.loads(parsed_ruta.read_text(encoding="utf-8"))
        detalle = comparar_detallado(plantilla, parsed)
        tabla = {fila["tipo"]: fila for fila in detalle["tabla"]}

        hallazgos = revisar(plantilla, _paginas(proyecto))
        for hallazgo in hallazgos:
            causas[hallazgo["codigo"]] += 1

        filas.append(
            {
                "documento": proyecto.name,
                "parser_version": parsed.get("parser_version"),
                "tabla": tabla,
                "diferencias": len(detalle["diferencias"]),
                "hallazgos": len(hallazgos),
                "por_codigo": dict(Counter(h["codigo"] for h in hallazgos)),
            }
        )
        for tipo, datos in tabla.items():
            for clave in ("plantilla", "parser", "coinciden", "faltan", "sobran"):
                if isinstance(datos.get(clave), int):
                    totales[tipo][clave] += datos[clave]

    return {"documentos": filas, "totales_por_tipo": totales, "causas": causas}


def imprimir(datos: dict) -> None:
    filas = datos["documentos"]
    if not filas:
        print("No hay plantillas de verdad todavía.")
        return
    print(f"Plantillas analizadas: {len(filas)}\n")
    print("| documento | parser | unidades | puntos | citas | diferencias | hallazgos |")
    print("|---|---|---|---|---|---:|---:|")
    for fila in filas:
        def fmt(tipo: str, tabla: dict = fila["tabla"]) -> str:
            d = tabla.get(tipo)
            if not d or not isinstance(d.get("plantilla"), int):
                return "—"
            return f"{d.get('coinciden', 0)}/{d.get('plantilla', 0)}"
        print(
            f"| {fila['documento']} | {fila.get('parser_version') or '?'} | "
            f"{fmt('unidad')} | {fmt('punto')} | {fmt('cita')} | "
            f"{fila['diferencias']} | {fila['hallazgos']} |"
        )

    print("\n| tipo | plantilla | parser | coinciden | faltan | sobran |")
    print("|---|---:|---:|---:|---:|---:|")
    for tipo, total in sorted(datos["totales_por_tipo"].items()):
        if not total.get("plantilla"):
            continue
        print(
            f"| {tipo} | {total.get('plantilla', 0)} | {total.get('parser', 0)} | "
            f"{total.get('coinciden', 0)} | {total.get('faltan', 0)} | "
            f"{total.get('sobran', 0)} |"
        )

    print("\nCausas del fiscal:")
    for codigo, veces in datos["causas"].most_common():
        print(f"  {veces:3d}  {codigo}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Análisis acumulado de plantillas.")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    datos = analizar(args.home)
    if args.json:
        print(json.dumps(datos, ensure_ascii=False, indent=2, default=dict))
    else:
        imprimir(datos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
