"""CLI `python -m campus <verbo>`.

Todos los verbos aceptan `--dry-run`: muestran el plan sin escribir nada.
Los errores se imprimen redactados; nunca hay traza con credenciales.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path

from .almacen import Almacen
from .cliente import ClienteHTTP
from .errores import (
    CampusError,
    CursoNoEncontrado,
    ErrorDeRed,
    SinCredenciales,
    TokenRechazado,
)
from .moodle import Curso, Moodle, Seccion
from .seguridad import url_publica

URL_POR_DEFECTO = "https://campusvirtual.unsj.edu.ar"
PAUSA_POR_DEFECTO = 0.5
FABRICA = Callable[[argparse.Namespace], Moodle]


def _parser() -> argparse.ArgumentParser:
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument(
        "--url",
        default="",
        help=f"URL del campus (default: CAMPUS_URL o {URL_POR_DEFECTO})",
    )
    comun.add_argument("--timeout", type=float, default=30.0, help="timeout HTTP en segundos")
    comun.add_argument(
        "--dry-run", action="store_true", help="muestra qué haría sin escribir nada"
    )

    parser = argparse.ArgumentParser(
        prog="campus",
        description="Descarga material del Campus Virtual sin exponer credenciales.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", parents=[comun], help="verifica conectividad y credenciales")

    sub.add_parser("cursos", parents=[comun], help="lista las aulas del usuario")

    contenido = sub.add_parser(
        "contenido", parents=[comun], help="muestra secciones y módulos de un curso"
    )
    contenido.add_argument("courseid", type=int)

    bajar = sub.add_parser(
        "bajar", parents=[comun], help="descarga el material de un curso"
    )
    bajar.add_argument("courseid", type=int)
    bajar.add_argument(
        "--solo-programas",
        action="store_true",
        help="solo programas/syllabus y documentos (.pdf/.docx/.odt)",
    )
    bajar.add_argument(
        "--pausa",
        type=float,
        default=PAUSA_POR_DEFECTO,
        help=f"segundos entre descargas (default: {PAUSA_POR_DEFECTO})",
    )
    bajar.add_argument(
        "--facultad",
        default="",
        help="carpeta de facultad/cátedra (si falta, se usa la categoría del aula)",
    )
    bajar.add_argument(
        "--destino",
        type=Path,
        default=None,
        help="raíz de descarga (default: CAMPUS_DESTINO o ~/Desktop/campus)",
    )
    return parser


def _base_url(args: argparse.Namespace) -> str:
    return (args.url or os.environ.get("CAMPUS_URL", "") or URL_POR_DEFECTO).strip()


def crear_moodle(args: argparse.Namespace) -> Moodle:
    cliente = ClienteHTTP(_base_url(args), timeout=args.timeout)
    return Moodle(cliente, dry_run=args.dry_run)


def _tabla(cursos: list[Curso]) -> None:
    if not cursos:
        print("sin cursos")
        return
    ancho_id = max(len("ID"), *(len(str(curso.id)) for curso in cursos))
    ancho_short = max(len("SHORTNAME"), *(len(curso.shortname) for curso in cursos))
    print(f"{'ID':<{ancho_id}}  {'SHORTNAME':<{ancho_short}}  FULLNAME  VISIBLE")
    for curso in cursos:
        visible = "sí" if curso.visible else "no"
        print(
            f"{curso.id:<{ancho_id}}  {curso.shortname:<{ancho_short}}  "
            f"{curso.nombre}  {visible}"
        )


def _imprimir_contenido(courseid: int, secciones: list[Seccion]) -> None:
    if not secciones:
        print(f"curso {courseid}: sin secciones")
        return
    print(f"curso {courseid}")
    for seccion in secciones:
        print(f"[{seccion.nombre}]")
        for modulo in seccion.modulos:
            print(f"  {modulo.tipo:<10} {modulo.nombre or '(sin nombre)'}")
            for archivo in modulo.archivos:
                print(f"      archivo: {archivo.filename}")
                print(f"      fileurl: {url_publica(archivo.url)}")


def _facultad(moodle: Moodle, curso: Curso, elegida: str) -> str:
    if elegida.strip():
        return elegida.strip()
    return moodle.categoria_nombre(curso.category) or "campus"


def _bajar(
    args: argparse.Namespace, moodle: Moodle, curso: Curso, secciones: list[Seccion]
) -> int:
    facultad = _facultad(moodle, curso, args.facultad)
    raiz = args.destino or Path(
        os.environ.get("CAMPUS_DESTINO", Path.home() / "Desktop" / "campus")
    )
    almacen = Almacen(moodle.cliente, raiz=raiz, pausa=args.pausa)
    resumen = almacen.bajar(
        curso,
        secciones,
        facultad=facultad,
        solo_programas=args.solo_programas,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print(f"[dry-run] destino: {resumen.carpeta}")
        for remoto in resumen.plan:
            print(
                f"  {remoto.filename}  <-  {url_publica(remoto.url)}"
                f"  ({remoto.modulo}: {remoto.nombre or 'sin nombre'})"
            )
        if not resumen.plan:
            print("  (sin archivos que coincidan)")
        print("[dry-run] no se escribió nada")
        return 0

    if not resumen.plan:
        print("sin archivos para descargar")
        return 0

    etiquetas = {
        "nuevo": "[ok]",
        "actualizado": "[bak]",
        "sin_cambios": "[skip]",
        "duplicado": "[dup]",
        "error": "[error]",
    }
    for estado, nombre in resumen.resultados:
        print(f"{etiquetas.get(estado, '[?]')} {nombre} ({estado})")
    print(
        f"[resumen] {resumen.nuevos} nuevo(s), {resumen.actualizados} actualizado(s), "
        f"{resumen.sin_cambios} sin cambios, {resumen.duplicados} duplicado(s), "
        f"{resumen.fallos} fallo(s) -> {resumen.carpeta}"
    )
    return 1 if resumen.fallos else 0


def _ejecutar(args: argparse.Namespace, moodle: Moodle) -> int:
    if args.cmd == "check":
        moodle.check()
        print("token OK")
        return 0

    if args.cmd == "cursos":
        _tabla(moodle.cursos())
        return 0

    if args.cmd == "contenido":
        _imprimir_contenido(args.courseid, moodle.contenido(args.courseid))
        return 0

    if args.cmd == "bajar":
        curso = moodle.curso(args.courseid)
        return _bajar(args, moodle, curso, moodle.contenido(args.courseid))

    return 2


def main(argv: list[str] | None = None, *, fabrica: FABRICA | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        moodle = fabrica(args) if fabrica else crear_moodle(args)
        return _ejecutar(args, moodle)
    except SinCredenciales as exc:
        if args.cmd == "check":
            print("sin credenciales")
        else:
            print(f"[error] {exc}", file=sys.stderr)
        return 2
    except TokenRechazado as exc:
        if args.cmd == "check":
            print("token rechazado")
        else:
            print(f"[error] {exc}", file=sys.stderr)
        return 1
    except CursoNoEncontrado as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except ErrorDeRed as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except CampusError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("[error] interrumpido", file=sys.stderr)
        return 130
    except Exception:
        # Nunca una traza: podría incluir datos de la sesión.
        print("[error] fallo inesperado (detalles ocultos)", file=sys.stderr)
        return 1


def ejecutar() -> None:
    sys.exit(main())


if __name__ == "__main__":
    ejecutar()
