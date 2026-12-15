#!/usr/bin/env python3
"""Resume el contenido recuperable de las plantillas humanas existentes.

No modifica plantillas: cuenta nodos, citas, orden_corpus, anti y notas por
proyecto para saber qué se puede seguir usando como verdad/evidencia aunque la
plantilla sea de una versión anterior.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.verdad import version_plantilla  # noqa: E402


def contar(datos: dict) -> dict:
    nodos = 0
    citas = 0
    pila = list(datos.get("nodos") or [])
    while pila:
        nodo = pila.pop()
        if not isinstance(nodo, dict):
            continue
        nodos += 1
        citas += len([c for c in nodo.get("citas") or [] if isinstance(c, dict)])
        pila.extend(nodo.get("hijos") or [])
    citas += len([c for c in datos.get("citas_generales") or [] if isinstance(c, dict)])
    return {
        "plantilla_version": version_plantilla(datos),
        "nodos": nodos,
        "citas": citas,
        "orden_corpus": len(datos.get("orden_corpus") or []),
        "anti_ejemplos": len(datos.get("anti_ejemplos") or []),
        "notas": len(datos.get("notas") or []),
        "observaciones": bool(str(datos.get("observaciones") or "").strip()),
        "metadatos_llenos": sum(
            1 for valor in (datos.get("metadatos") or {}).values() if str(valor or "").strip()
        ),
    }


def inventario(home: Path) -> list[dict]:
    filas: list[dict] = []
    for ruta in sorted((home / "proyectos").glob("*/verdad/verdad.json")):
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(datos, dict):
            continue
        filas.append({"proyecto": ruta.parent.parent.name, **contar(datos)})
    return filas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    filas = inventario(args.home)
    totales = {
        campo: sum(fila[campo] for fila in filas)
        for campo in (
            "nodos",
            "citas",
            "orden_corpus",
            "anti_ejemplos",
            "notas",
        )
    }
    if args.json:
        print(json.dumps({"proyectos": filas, "totales": totales}, ensure_ascii=False, indent=2))
    else:
        for fila in filas:
            print(
                f"{fila['proyecto']}: v{fila['plantilla_version']} · "
                f"{fila['nodos']} nodos · {fila['citas']} citas · "
                f"{fila['orden_corpus']} estructura · {fila['anti_ejemplos']} anti · "
                f"{fila['notas']} notas"
            )
        print(
            f"TOTAL {len(filas)} plantillas · {totales['nodos']} nodos · "
            f"{totales['citas']} citas · {totales['anti_ejemplos']} anti · "
            f"{totales['notas']} notas"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
