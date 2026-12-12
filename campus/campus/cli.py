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

from .almacen import Almacen, Resumen, es_multimedia
from .aulas import RegistroAulas
from .cliente import ClienteHTTP
from .diario import ABIERTOS, Diario
from .errores import (
    CampusError,
    CursoNoEncontrado,
    ErrorDeRed,
    PoliticaInvalida,
    SinCredenciales,
    TokenRechazado,
)
from .matricula import Matriculador
from .moodle import Curso, Moodle, Seccion
from .politica import Clasificacion, Politica, normalizar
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
        "--politica",
        type=Path,
        default=None,
        help="ruta a politica.json (default: CAMPUS_POLITICA o campus/politica.json)",
    )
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

    buscar = sub.add_parser(
        "buscar", parents=[comun], help="busca aulas por nombre aunque no estés matriculado"
    )
    buscar.add_argument("texto")

    bajar = sub.add_parser(
        "bajar", parents=[comun], help="descarga el material de un curso"
    )
    bajar.add_argument("courseid", type=int)
    _opciones_descarga(bajar)

    inscribir = sub.add_parser(
        "inscribir", parents=[comun], help="matricula en un aula (auto-matriculación)"
    )
    inscribir.add_argument("courseid", type=int)

    desinscribir = sub.add_parser(
        "desinscribir", parents=[comun], help="desmatricula de un aula"
    )
    desinscribir.add_argument("courseid", type=int)

    pendientes = sub.add_parser(
        "pendientes",
        parents=[comun],
        help="revisa y cierra matrículas temporales abiertas",
    )
    pendientes.add_argument(
        "--cerrar-todo",
        action="store_true",
        help="barrido: incluye estados abiertos además de los inscriptos",
    )

    sub.add_parser(
        "registrar",
        parents=[comun],
        help="actualiza campus_aulas.json con las aulas del usuario",
    )

    recorrer = sub.add_parser(
        "recorrer",
        parents=[comun],
        help="procesa solo las aulas de los objetivos de politica.json",
    )
    _opciones_descarga(recorrer)
    return parser


def _opciones_descarga(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--solo-programas",
        action="store_true",
        help="solo archivos cuyo nombre/módulo diga programa/syllabus",
    )
    parser.add_argument(
        "--con-videos",
        action="store_true",
        help="incluye grabaciones multimedia (mp4/avi/mkv/mov/mp3/m4a/wav/webm)",
    )
    parser.add_argument(
        "--pausa",
        type=float,
        default=PAUSA_POR_DEFECTO,
        help=f"segundos entre descargas (default: {PAUSA_POR_DEFECTO})",
    )
    parser.add_argument(
        "--espera-desmatricula",
        type=float,
        default=0.0,
        help="segundos entre descargar y desmatricular (default: 0)",
    )
    parser.add_argument(
        "--facultad",
        default="",
        help="carpeta de facultad (si falta, se usa la categoría del aula)",
    )
    parser.add_argument(
        "--carrera",
        default="",
        help="carpeta de carrera (si falta, se usa la política)",
    )
    parser.add_argument(
        "--destino",
        type=Path,
        default=None,
        help="raíz de descarga (default: CAMPUS_DESTINO o ~/Desktop/campus)",
    )


def _base_url(args: argparse.Namespace) -> str:
    return (args.url or os.environ.get("CAMPUS_URL", "") or URL_POR_DEFECTO).strip()


def crear_moodle(args: argparse.Namespace) -> Moodle:
    cliente = ClienteHTTP(_base_url(args), timeout=args.timeout)
    return Moodle(cliente, dry_run=args.dry_run)


def _politica(args: argparse.Namespace, *, obligatoria: bool = False) -> Politica:
    return Politica.cargar(args.politica, obligatoria=obligatoria)


def _matriculador(moodle: Moodle, args: argparse.Namespace) -> Matriculador:
    return Matriculador(
        moodle,
        Diario(),
        espera_desmatricula=getattr(args, "espera_desmatricula", 0.0),
    )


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


def _clave_contenido(archivo) -> tuple[str, int | str]:
    nombre = normalizar(Path(archivo.filename).name)
    if archivo.tamano > 0:
        return nombre, archivo.tamano
    return nombre, archivo.url


def _imprimir_contenido(courseid: int, secciones: list[Seccion]) -> None:
    if not secciones:
        print(f"curso {courseid}: sin secciones")
        return
    print(f"curso {courseid}")
    vistos: set[tuple[str, int | str]] = set()
    duplicados = 0
    for seccion in secciones:
        print(f"[{seccion.nombre}]")
        for modulo in seccion.modulos:
            print(f"  {modulo.tipo:<10} {modulo.nombre or '(sin nombre)'}")
            for archivo in modulo.archivos:
                clave = _clave_contenido(archivo)
                if clave in vistos:
                    duplicados += 1
                    continue
                vistos.add(clave)
                etiqueta = " [multimedia]" if es_multimedia(archivo.filename, archivo.url) else ""
                print(f"      archivo: {archivo.filename}{etiqueta}")
                print(f"      fileurl: {url_publica(archivo.url)}")
    print(f"duplicados_omitidos: {duplicados}")


def _facultad_de(moodle: Moodle, curso: Curso) -> str:
    return moodle.categoria_nombre(curso.category)


def _tabla_busqueda(moodle: Moodle, cursos: list[Curso], politica: Politica) -> None:
    if not cursos:
        print("sin resultados")
        return
    inscriptos = {curso.id for curso in moodle.cursos()}
    ancho_id = max(len("ID"), *(len(str(curso.id)) for curso in cursos))
    ancho_short = max(len("SHORTNAME"), *(len(curso.shortname) for curso in cursos))
    print(
        f"{'ID':<{ancho_id}}  {'SHORTNAME':<{ancho_short}}  "
        "FULLNAME  VISIBLE  MATRICULA  REGLA"
    )
    for curso in cursos:
        clasificacion = _clasificar(politica, moodle, curso)
        visible = "sí" if curso.visible else "no"
        matricula = "sí" if curso.id in inscriptos else "no"
        print(
            f"{curso.id:<{ancho_id}}  {curso.shortname:<{ancho_short}}  "
            f"{curso.nombre}  {visible}  {matricula}  {clasificacion.regla}"
        )


def _clasificar(
    politica: Politica, moodle: Moodle, curso: Curso, facultad_forzada: str = ""
) -> Clasificacion:
    facultad = facultad_forzada.strip() or _facultad_de(moodle, curso)
    return politica.clasificar(curso.nombre, curso.shortname, facultad)


def _raiz_descarga(args: argparse.Namespace) -> Path:
    return args.destino or Path(
        os.environ.get("CAMPUS_DESTINO", Path.home() / "Desktop" / "campus")
    )


def _almacen(moodle: Moodle, args: argparse.Namespace) -> Almacen:
    return Almacen(
        moodle.cliente,
        raiz=_raiz_descarga(args),
        pausa=getattr(args, "pausa", PAUSA_POR_DEFECTO),
        token=moodle.token,
    )


def _resumen(resumen: Resumen, *, prefijo: str = "[resumen]", sugerir_videos: bool = True) -> None:
    print(
        f"{prefijo} descargados: {resumen.descargados} | "
        f"sin_cambios: {resumen.sin_cambios} | "
        f"omitidos_multimedia: {resumen.omitidos_multimedia} | "
        f"duplicados_omitidos: {resumen.duplicados} | "
        f"fallidos: {resumen.fallos} | "
        f"total_mb: {resumen.total_mb:.2f} MB"
    )
    if resumen.omitidos_multimedia:
        sugerencia = "; usá --con-videos para incluirlos" if sugerir_videos else ""
        print(
            "[omitidos] "
            f"{resumen.omitidos_multimedia} archivo(s) multimedia excluidos por defecto"
            f"{sugerencia}"
        )
    if resumen.duplicados:
        print(
            "[duplicados] "
            f"{resumen.duplicados} archivo(s) omitidos por sha256 o nombre+tamaño"
        )


def _plan_dry_run(resumen: Resumen, *, sugerir_videos: bool = True) -> None:
    print(f"[dry-run] destino: {resumen.carpeta}")
    for remoto in resumen.plan:
        print(
            f"  {remoto.filename}  <-  {url_publica(remoto.url)}"
            f"  ({remoto.modulo}: {remoto.nombre or 'sin nombre'})"
        )
    if not resumen.plan:
        print("  (sin archivos que coincidan)")
    _resumen(resumen, prefijo="[dry-run]", sugerir_videos=sugerir_videos)
    print("[dry-run] no se escribió nada")


def _secuencia(estado: str, clasificacion: Clasificacion) -> list[str]:
    if estado == "preexistente":
        return ["descargar", "no desmatricular (preexistente)"]
    pasos = ["matricular"] if estado == "libre" else []
    pasos.append("descargar")
    if clasificacion.regla == "permanente":
        pasos.append("quedar matriculada (permanente)")
    else:
        pasos.append("desmatricular (temporal)")
    return pasos


def _bajar_curso(
    args: argparse.Namespace,
    moodle: Moodle,
    curso: Curso,
    clasificacion: Clasificacion,
    matriculador: Matriculador,
) -> int:
    estado = matriculador.estado_previo(curso.id)
    preexistente = estado == "preexistente"
    almacen = _almacen(moodle, args)
    facultad = args.facultad.strip() or clasificacion.facultad
    carrera = args.carrera.strip() or (clasificacion.carrera or "")
    opciones = {
        "facultad": facultad,
        "carrera": carrera,
        "solo_programas": getattr(args, "solo_programas", False),
        "con_videos": getattr(args, "con_videos", False),
    }

    if args.dry_run:
        print(
            f"[dry-run] curso {curso.id} {curso.nombre}: "
            f"regla={clasificacion.regla}, estado_previo={estado}"
        )
        print("[dry-run] secuencia: " + " -> ".join(_secuencia(estado, clasificacion)))
        try:
            secciones = moodle.contenido(curso.id)
        except CampusError:
            secciones = []
            print(
                "[aviso] no se pudo leer el contenido sin matrícula; "
                "el plan de archivos queda vacío"
            )
        resumen = almacen.bajar(curso, secciones, dry_run=True, **opciones)
        _plan_dry_run(
            resumen,
            sugerir_videos=not getattr(args, "solo_programas", False),
        )
        return 0

    fallo: Exception | None = None
    desmatricula_fallida = False
    resumen: Resumen | None = None
    try:
        if estado == "libre":
            matriculador.inscribir(curso.id, clasificacion.regla)
        elif preexistente:
            matriculador.diario.marcar(
                curso.id, "preexistente", clasificacion.regla, preexistente=True
            )
        else:
            matriculador.diario.marcar(
                curso.id, "inscripto", clasificacion.regla, preexistente=False
            )
        secciones = moodle.contenido(curso.id)
        resumen = almacen.bajar(curso, secciones, **opciones)
    except Exception as exc:
        fallo = exc
    finally:
        if not preexistente and clasificacion.regla == "temporal":
            registro = matriculador.diario.obtener(curso.id)
            if registro and str(registro.get("estado")) in ABIERTOS:
                if getattr(args, "espera_desmatricula", 0.0) > 0:
                    matriculador.dormir(args.espera_desmatricula)
                try:
                    matriculador.desinscribir(curso.id, clasificacion.regla)
                except CampusError as exc:
                    print(f"[error] desmatrícula {curso.id}: {exc}", file=sys.stderr)
                    desmatricula_fallida = True

    if resumen is not None:
        for estado_fila, nombre in resumen.resultados:
            etiquetas = {
                "nuevo": "[ok]",
                "actualizado": "[bak]",
                "sin_cambios": "[skip]",
                "duplicado": "[dup]",
                "error": "[error]",
            }
            print(f"{etiquetas.get(estado_fila, '[?]')} {nombre} ({estado_fila})")
        _resumen(
            resumen,
            sugerir_videos=not getattr(args, "solo_programas", False),
        )

    if fallo is not None:
        raise fallo
    return 1 if desmatricula_fallida or (resumen is not None and resumen.fallos) else 0


def _registrar_desde(
    moodle: Moodle,
    cursos: list[Curso],
    politica: Politica,
    *,
    dry_run: bool,
) -> list:
    registro = RegistroAulas()
    aulas = []
    cache: dict[int, str] = {}
    for curso in cursos:
        if curso.category not in cache:
            cache[curso.category] = moodle.categoria_nombre(curso.category)
        clasificacion = politica.clasificar(curso.nombre, curso.shortname, cache[curso.category])
        aulas.append(RegistroAulas.desde_curso(curso, clasificacion, moodle.cliente.base_url))
    if dry_run:
        for aula in aulas:
            print(
                f"{aula.courseid}  {aula.nombre_catedra}  "
                f"[{aula.facultad or 'Sin facultad'} / {aula.carrera or 'Sin carrera'} / "
                f"{aula.anio_cursada or 's/año'}]  regla={aula.regla}"
            )
        print(f"[dry-run] se registrarían {len(aulas)} aula(s); no se escribió nada")
    else:
        registro.actualizar(aulas)
        print(f"[ok] {len(aulas)} aula(s) -> {registro.ruta}")
    return aulas


def _descubrir_objetivos(moodle: Moodle, politica: Politica) -> list[Curso]:
    """Aulas candidatas dentro del alcance. Nunca devuelve todo el campus."""
    encontrados: dict[int, Curso] = {curso.id: curso for curso in moodle.cursos()}
    for registro in RegistroAulas().leer():
        try:
            courseid = int(registro.get("courseid"))
        except (TypeError, ValueError):
            continue
        if courseid in encontrados:
            continue
        try:
            encontrados[courseid] = moodle.curso(courseid)
        except CampusError:
            continue

    objetivos = politica.objetivos
    try:
        categorias = moodle.categorias()
    except CampusError:
        categorias = []
    nombres_objetivo = [
        normalizar(f"{objetivo.facultad} {objetivo.carrera}") for objetivo in objetivos
    ]
    candidatas = [
        categoria
        for categoria in categorias
        if any(
            normalizar(categoria.nombre) in nombre or nombre in normalizar(categoria.nombre)
            for nombre in nombres_objetivo
            if normalizar(categoria.nombre)
        )
    ]
    for categoria in candidatas:
        try:
            for curso in moodle.cursos_por_categoria(categoria.id):
                encontrados.setdefault(curso.id, curso)
        except CampusError:
            continue

    # Catálogo visible como red de seguridad para aulas aún no matriculadas.
    # La política filtra; `recorrer` nunca procesa fuera de los objetivos.
    for curso in moodle.todos_los_cursos():
        encontrados.setdefault(curso.id, curso)

    seleccionados: list[Curso] = []
    vistos: set[int] = set()
    for curso in encontrados.values():
        if curso.id in vistos:
            continue
        clasificacion = _clasificar(politica, moodle, curso)
        if politica.seleccionada(clasificacion):
            seleccionados.append(curso)
            vistos.add(curso.id)
    return sorted(seleccionados, key=lambda curso: (curso.nombre, curso.id))


def _ejecutar(args: argparse.Namespace, moodle: Moodle) -> int:
    if args.cmd == "check":
        moodle.check()
        print("token OK")
        return 0

    if args.cmd == "cursos":
        cursos = moodle.cursos()
        _tabla(cursos)
        if not args.dry_run:
            _registrar_desde(moodle, cursos, _politica(args), dry_run=False)
        return 0

    if args.cmd == "contenido":
        _imprimir_contenido(args.courseid, moodle.contenido(args.courseid))
        return 0

    if args.cmd == "buscar":
        _tabla_busqueda(moodle, moodle.buscar_cursos(args.texto), _politica(args))
        return 0

    if args.cmd == "registrar":
        cursos = moodle.cursos()
        _registrar_desde(
            moodle, cursos, _politica(args, obligatoria=True), dry_run=args.dry_run
        )
        return 0

    if args.cmd == "bajar":
        curso = moodle.curso(args.courseid)
        clasificacion = _clasificar(_politica(args), moodle, curso, args.facultad)
        return _bajar_curso(args, moodle, curso, clasificacion, _matriculador(moodle, args))

    if args.cmd == "inscribir":
        curso = moodle.curso(args.courseid)
        clasificacion = _clasificar(_politica(args), moodle, curso)
        matriculador = _matriculador(moodle, args)
        estado = matriculador.estado_previo(curso.id)
        if args.dry_run:
            print(
                f"[dry-run] curso {curso.id}: regla={clasificacion.regla}, "
                f"estado_previo={estado}"
            )
            print("[dry-run] secuencia: " + " -> ".join(_secuencia(estado, clasificacion)))
            print("[dry-run] no se escribió nada")
            return 0
        if estado == "preexistente":
            matriculador.diario.marcar(
                curso.id, "preexistente", clasificacion.regla, preexistente=True
            )
            print(f"aula {curso.id}: ya estaba matriculada (preexistente); no se toca")
            return 0
        if estado == "nuestro":
            print(f"aula {curso.id}: ya estaba inscripta por este módulo")
            return 0
        matriculador.inscribir(curso.id, clasificacion.regla)
        print(f"[ok] aula {curso.id}: inscripto (regla={clasificacion.regla})")
        return 0

    if args.cmd == "desinscribir":
        curso = moodle.curso(args.courseid)
        clasificacion = _clasificar(_politica(args), moodle, curso)
        if args.dry_run:
            print(
                f"[dry-run] desmatricularía el aula {curso.id} "
                f"(regla={clasificacion.regla}); no se escribió nada"
            )
            return 0
        matriculador = _matriculador(moodle, args)
        matriculador.desinscribir(curso.id, clasificacion.regla)
        print(f"[ok] aula {curso.id}: cerrado")
        return 0

    if args.cmd == "pendientes":
        diario = Diario()
        lista = diario.pendientes(cerrar_todo=args.cerrar_todo)
        if not lista:
            print("sin pendientes")
            return 0
        print(f"pendientes: {len(lista)}")
        for registro in lista:
            print(
                f"  aula {registro.get('courseid')}: estado={registro.get('estado')} "
                f"regla={registro.get('regla')} ts={registro.get('ts')}"
            )
        if args.dry_run:
            print("[dry-run] se reintentaría desmatricular; no se escribió nada")
            return 0
        matriculador = _matriculador(moodle, args)
        fallos = 0
        for registro in lista:
            courseid = int(registro["courseid"])
            try:
                matriculador.desinscribir(courseid)
                print(f"[ok] aula {courseid}: cerrado")
            except CampusError as exc:
                print(f"[error] aula {courseid}: {exc}", file=sys.stderr)
                fallos += 1
        return 1 if fallos else 0

    if args.cmd == "recorrer":
        politica = _politica(args, obligatoria=True)
        if not politica.objetivos:
            raise PoliticaInvalida("la política no define objetivos; no se recorre nada")
        seleccionados = _descubrir_objetivos(moodle, politica)
        if not seleccionados:
            print("sin aulas dentro de los objetivos; no se procesa nada")
            return 0
        print(f"objetivos: {len(seleccionados)} aula(s)")
        for curso in seleccionados:
            print(f"  {curso.id}  {curso.nombre}")
        if not args.dry_run:
            _registrar_desde(moodle, seleccionados, politica, dry_run=False)
        matriculador = _matriculador(moodle, args)
        fallos = 0
        for curso in seleccionados:
            print(f"\n== aula {curso.id}: {curso.nombre} ==")
            clasificacion = _clasificar(politica, moodle, curso)
            try:
                if _bajar_curso(args, moodle, curso, clasificacion, matriculador):
                    fallos += 1
            except CampusError as exc:
                print(f"[error] aula {curso.id}: {exc}", file=sys.stderr)
                fallos += 1
        return 1 if fallos else 0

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
