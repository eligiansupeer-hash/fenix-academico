#!/usr/bin/env python3
"""Construye/valida el corpus de evidencia offline (solo escribe en evidencia/).

Uso:
    python tools/corpus_evidencia.py [--home DIR] [--manifiesto FILE]
                                     [--salida DIR] [--resumen] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.evidencia import construir_corpus  # noqa: E402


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
    parser.add_argument("--salida", type=Path, default=None)
    parser.add_argument("--resumen", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    salida = args.salida or (args.home / "evidencia")
    if args.resumen:
        ruta = salida / "manifiesto.json"
        if not ruta.is_file():
            print(f"[error] no existe {ruta}: construí el corpus primero", file=sys.stderr)
            return 2
        manifiesto = json.loads(ruta.read_text(encoding="utf-8"))
    else:
        manifiesto = construir_corpus(args.home, args.manifiesto, salida)
    if args.json:
        print(json.dumps(manifiesto, ensure_ascii=False, indent=2))
    else:
        print(
            f"[evidencia] {manifiesto['ejemplos']} ejemplos · "
            f"{len(manifiesto['documentos'])} documentos -> {salida}"
        )
        for clave, cantidad in manifiesto["conteo"].items():
            print(f"  {clave}: {cantidad}")
        no_alineados = sum(
            (d.get("no_alineados") or 0) for d in manifiesto["documentos"].values()
        )
        conflictos = sum(
            (d.get("conflictos") or 0) for d in manifiesto["documentos"].values()
        )
        print(f"  no alineados: {no_alineados} · conflictos: {conflictos}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
