#!/usr/bin/env python3
"""Validador con justificación, árbitro IA opcional y aprendizaje de marcas.

Uso:
    python tools/validar.py <proyecto> [--ia] [--json]
    python tools/validar.py --todos [--json]
    python tools/validar.py --aprender
    python tools/validar.py --probar-api

No modifica plantillas humanas. ``--aprender`` solo lee ``provenance.revision``
de las verdades y escribe una política auditable en
``$FENIX_HOME/aprendizaje/politica_validador.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine import arbitraje, fiscal, proveedores  # noqa: E402
from fenix_engine.paths import slug  # noqa: E402


def _home(valor: str | None) -> Path:
    if valor:
        return Path(valor).expanduser()
    return Path(
        os.environ.get("FENIX_HOME") or Path.home() / ".fenix-academico"
    ).expanduser()


def _buscar_proyecto(base: Path, nombre: str) -> Path | None:
    proyectos = base / "proyectos"
    exacto = proyectos / slug(nombre)
    if exacto.is_dir():
        return exacto
    if (proyectos / nombre).is_dir():
        return proyectos / nombre
    candidatos = sorted(
        ruta
        for ruta in proyectos.iterdir()
        if ruta.is_dir() and nombre.lower() in ruta.name.lower()
    ) if proyectos.is_dir() else []
    return candidatos[0] if candidatos else None


def _cargar_proyecto(directorio: Path) -> tuple[dict | None, list[dict] | None]:
    ruta = directorio / "verdad" / "verdad.json"
    if not ruta.is_file():
        return None, None
    try:
        verdad = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    paginas = None
    extraido = directorio / "work" / "extracted.json"
    if extraido.is_file():
        try:
            paginas = fiscal.paginas_de_extraido(
                json.loads(extraido.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            paginas = None
    return verdad, paginas


def _politica(base: Path) -> dict | None:
    ruta = base / "aprendizaje" / "politica_validador.json"
    if not ruta.is_file():
        return None
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else None
    except (OSError, ValueError):
        return None


def _imprimir_auditoria(nombre: str, auditoria: dict) -> None:
    resumen = auditoria["resumen"]
    print(f"\n{nombre} · {resumen['total']} hallazgo(s) · {resumen['deterministas']}")
    for entrada in auditoria["hallazgos"]:
        hallazgo = entrada["hallazgo"]
        just = entrada["justificacion"]
        doc = just["evidencia_documento"]
        print(
            f"  [{hallazgo.get('severidad')}] {hallazgo.get('codigo')} · "
            f"{hallazgo.get('contexto')} · {hallazgo.get('mensaje')}"
        )
        print(f"    {just['motivo']}")
        if doc.get("pagina") is not None:
            print(
                f"    Documento pág. {doc.get('pagina')} línea {doc.get('linea')}: "
                f"«{str(doc.get('texto') or '')[:160]}»"
            )
        arbitraje_ia = entrada.get("arbitraje_ia")
        if arbitraje_ia:
            print(
                f"    IA ({arbitraje_ia.get('_proveedor') or 'sin proveedor'}): "
                f"{arbitraje_ia.get('veredicto')} · confianza {arbitraje_ia.get('confianza')} · "
                f"{arbitraje_ia.get('motivo')}"
            )
            if arbitraje_ia.get("cita_documento"):
                print(f"    Cita verificada: «{arbitraje_ia['cita_documento'][:160]}»")
        print(f"    Pregunta: {just['pregunta'][:220]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("proyecto", nargs="?", help="slug o parte del nombre del proyecto")
    parser.add_argument("--home", default=None)
    parser.add_argument("--todos", action="store_true")
    parser.add_argument("--ia", action="store_true", help="pedir arbitraje al pool IA")
    parser.add_argument("--proveedor", default=None, help="forzar un proveedor del pool")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--aprender", action="store_true")
    parser.add_argument("--probar-api", action="store_true")
    args = parser.parse_args(argv)
    base = _home(args.home)

    if args.probar_api:
        filas = proveedores.probar_proveedores()
        print(json.dumps(filas, ensure_ascii=False, indent=2) if args.json else "\n".join(
            f"{f['proveedor']:14s} ok={f['ok']!s:5s} http={f['http']} {f['texto']}"
            for f in filas
        ))
        return 0

    if args.aprender:
        politica = arbitraje.aprender_de_revisiones(base)
        if args.json:
            print(json.dumps(politica, ensure_ascii=False, indent=2))
        else:
            resumen = politica["resumen"]
            print("Política del validador actualizada")
            for clave, valor in resumen.items():
                print(f"  {clave}: {valor}")
            for codigo, info in sorted(politica["por_codigo"].items()):
                print(
                    f"  {codigo}: vigentes={info['vigentes']} "
                    f"fp_vigentes={info['falsos_positivos_vigentes']} "
                    f"eliminados={info['eliminados_historicos']}"
                )
        return 0

    politica = _politica(base)
    if args.todos:
        resultados = []
        for directorio in sorted((base / "proyectos").glob("*")):
            if not directorio.is_dir():
                continue
            verdad, paginas = _cargar_proyecto(directorio)
            if verdad is None:
                continue
            auditoria = arbitraje.auditar(
                verdad,
                paginas,
                usar_ia=args.ia,
                solo_proveedor=args.proveedor,
                politica=politica,
            )
            fila = {
                "proyecto": directorio.name,
                "resumen": auditoria["resumen"],
                "hallazgos": auditoria["hallazgos"],
            }
            resultados.append(fila)
            if not args.json:
                _imprimir_auditoria(directorio.name, auditoria)
        if args.json:
            print(json.dumps(resultados, ensure_ascii=False, indent=2))
        else:
            total = sum(r["resumen"]["total"] for r in resultados)
            con = sum(1 for r in resultados if r["resumen"]["total"])
            print(
                f"\n{len(resultados)} proyectos auditados · {total} hallazgo(s) "
                f"en {con} proyecto(s)"
            )
        return 0

    if not args.proyecto:
        parser.error("indicá un proyecto o usá --todos / --aprender / --probar-api")
    directorio = _buscar_proyecto(base, args.proyecto)
    if directorio is None:
        print(f"No se encontró el proyecto: {args.proyecto}", file=sys.stderr)
        return 2
    verdad, paginas = _cargar_proyecto(directorio)
    if verdad is None:
        print(f"El proyecto {directorio.name} no tiene verdad.json", file=sys.stderr)
        return 2
    auditoria = arbitraje.auditar(
        verdad,
        paginas,
        usar_ia=args.ia,
        solo_proveedor=args.proveedor,
        politica=politica,
    )
    if args.json:
        print(json.dumps({"proyecto": directorio.name, **auditoria}, ensure_ascii=False, indent=2))
    else:
        _imprimir_auditoria(directorio.name, auditoria)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
