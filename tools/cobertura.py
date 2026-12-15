#!/usr/bin/env python3
"""Diagnóstico de contabilidad textual por línea y categoría (solo lectura).

Uso:
    python tools/cobertura.py <proyecto> [--home DIR] [--json] [--estricto]
    python tools/cobertura.py --todos [--home DIR] [--json] [--estricto]

Categorías: atribuida, rotulo, mobiliario, seccion_excluida, desconocida.
No modifica parsed.json, extracted.json ni verdad/.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.cobertura import (  # noqa: E402
    categoria_mobiliario,
    contiene_frase,
    linea_con_contenido,
)
from fenix_engine.fuentes import fuente_de_extraido, paginas_de_fuente  # noqa: E402
from fenix_engine.parse import (  # noqa: E402
    _texto_de_salida,
    _texto_sin_vineta,
    sanear_ocr,
)


def _lineas_de_fuente(fuente: dict) -> list[dict]:
    lineas: list[dict] = []
    for pagina in paginas_de_fuente(fuente):
        for texto in sanear_ocr(pagina.get("texto") or ""):
            lineas.append(
                {
                    "indice": len(lineas),
                    "pagina": pagina.get("pagina"),
                    "texto": texto,
                }
            )
    return lineas


def lineas_de_proyecto(ruta: Path) -> tuple[dict, list[dict]]:
    """Devuelve (parsed, líneas de la fuente rectora) sin escribir nada."""
    parsed_ruta = ruta / "work" / "parsed.json"
    parsed = (
        json.loads(parsed_ruta.read_text(encoding="utf-8"))
        if parsed_ruta.is_file()
        else {}
    )
    extracted_ruta = ruta / "work" / "extracted.json"
    extracted = (
        json.loads(extracted_ruta.read_text(encoding="utf-8"))
        if extracted_ruta.is_file()
        else {}
    )
    meta_ruta = ruta / "proyecto.json"
    meta = (
        json.loads(meta_ruta.read_text(encoding="utf-8"))
        if meta_ruta.is_file()
        else {}
    )
    fuente = fuente_de_extraido(extracted, meta=meta, parsed=parsed)
    lineas_ruta = ruta / "work" / "lineas.json"
    if lineas_ruta.is_file() and fuente:
        datos_lineas = json.loads(lineas_ruta.read_text(encoding="utf-8"))
        for item in datos_lineas.get("fuentes") or []:
            if item.get("id") == fuente.get("id") or item.get("archivo") == fuente.get("archivo"):
                return parsed, list(item.get("lineas") or [])
    return parsed, _lineas_de_fuente(fuente) if fuente else []


def evaluar_cobertura(estructura: dict, lineas: list[dict]) -> dict:
    """Clasifica cada línea y cuenta categorías; puro y determinista."""
    base = _texto_de_salida(estructura or {})
    descartado = estructura.get("descartado") or []
    conteo: Counter[str] = Counter()
    detalle_desconocidas: list[dict] = []
    for linea in lineas:
        cruda = str(linea.get("texto") or "")
        moviliario = categoria_mobiliario(cruda)
        if moviliario is not None:
            conteo["mobiliario"] += 1
            continue
        if not linea_con_contenido(cruda):
            conteo["mobiliario"] += 1
            continue
        texto = _texto_sin_vineta(cruda)
        if not texto:
            conteo["mobiliario"] += 1
            continue
        if contiene_frase(base, texto):
            conteo["atribuida"] += 1
            continue
        motivo = next(
            (
                str(item.get("motivo") or "")
                for item in descartado
                if contiene_frase(str(item.get("texto") or ""), texto)
                or contiene_frase(texto, str(item.get("texto") or ""))
            ),
            None,
        )
        if motivo is not None:
            if motivo.startswith("rotulo") or motivo == "portada_metadatos":
                conteo["rotulo"] += 1
            else:
                conteo["seccion_excluida"] += 1
            continue
        conteo["desconocida"] += 1
        detalle_desconocidas.append(
            {
                "indice": linea.get("indice"),
                "pagina": linea.get("pagina"),
                "texto": texto[:200],
            }
        )
    total = sum(conteo.values())
    return {
        "total": total,
        "categorias": dict(sorted(conteo.items())),
        "desconocidas": detalle_desconocidas,
    }


def _buscar(home: Path, nombre: str) -> Path | None:
    proyectos = home / "proyectos"
    if (proyectos / nombre).is_dir():
        return proyectos / nombre
    if not proyectos.is_dir():
        return None
    for ruta in sorted(proyectos.iterdir()):
        if ruta.is_dir() and nombre.lower() in ruta.name.lower():
            return ruta
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("proyecto", nargs="?")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--todos", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--estricto", action="store_true")
    args = parser.parse_args(argv)

    if args.todos:
        rutas = sorted((args.home / "proyectos").glob("*"))
        rutas = [r for r in rutas if (r / "work" / "extracted.json").is_file()]
    elif args.proyecto:
        ruta = _buscar(args.home, args.proyecto)
        if ruta is None:
            print(f"No se encontró el proyecto: {args.proyecto}", file=sys.stderr)
            return 2
        rutas = [ruta]
    else:
        parser.error("indicá un proyecto o usá --todos")

    informe = []
    for ruta in rutas:
        if not (ruta / "work" / "extracted.json").is_file():
            informe.append({"proyecto": ruta.name, "error": "sin extracted.json"})
            continue
        parsed, lineas = lineas_de_proyecto(ruta)
        resumen = evaluar_cobertura(parsed, lineas)
        informe.append({"proyecto": ruta.name, **resumen})

    if args.json:
        print(json.dumps(informe, ensure_ascii=False, indent=2))
    else:
        for fila in informe:
            if "error" in fila:
                print(f"{fila['proyecto']}: {fila['error']}")
                continue
            print(f"{fila['proyecto']}: {fila['total']} líneas · {fila['categorias']}")
            for item in fila["desconocidas"][:3]:
                print(f"  p{item['pagina']} #{item['indice']}: {item['texto'][:90]}")
    desconocidas = sum(
        len(fila.get("desconocidas") or [])
        for fila in informe
        if "error" not in fila
    )
    if args.estricto and desconocidas:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
