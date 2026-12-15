"""Consola del motor. Cada verbo es una etapa. La UI solo llama verbos."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from . import __version__
from .batch import imprimir_tabla, procesar_carpeta
from .conversion import convertir_a_pdf, preparar_convertibles
from .exportar import exportar_markdown
from .fidelidad import FidelidadNoDisponible, evaluar_fuente, guardar_fidelidad
from .formatos import es_convertible, es_entrada, motivo_sin_soporte
from .fuentes import fuente_de_extraido
from .grafo import construir_grafo, validar_grafo
from .ingest import (
    auditar_extraccion,
    es_fuente_sintetica,
    estado,
    generar_lineas,
    ingerir,
)
from .paquete import construir_paquete, generar_profile, validar_paquete
from .parse import (
    PARSER_HASH,
    PARSER_VERSION,
    hashes_dependencias,
    parsear_proyecto,
    sanear_ocr,
)
from .paths import crear, escribir_json, leer_json, proyecto, raiz
from .reparar import verificar

PENDIENTES: dict[str, str] = {}


def _pendiente(nombre: str) -> int:
    print(f"[fase 0] '{nombre}' todavía no está implementado: {PENDIENTES[nombre]}")
    return 3


def _convertir_a_pdf(archivo: Path, destino: Path) -> tuple[Path | None, str]:
    """doc/docx/odt/rtf/ppt/pptx/odp/xls/xlsx/ods -> PDF con LibreOffice.

    Devuelve ``(pdf, "")`` o ``(None, motivo)``. El motivo explica qué archivo
    falló y por qué, para que la consola no descarte nada en silencio.
    """
    return convertir_a_pdf(archivo, destino)


def _imprimir_clasificacion_fuentes(datos: dict) -> None:
    """Marca cada fuente como real o sintética, antes del detalle de extracción."""
    for fuente in datos.get("fuentes") or []:
        nombre = str(fuente.get("archivo") or fuente.get("id") or "fuente")
        sintetica, marcas = es_fuente_sintetica(fuente.get("texto") or [])
        if sintetica:
            print(
                f"[fuente] {nombre}: sintetica (marcas: {', '.join(marcas)}) "
                "— excluida del corpus (fuente_sintetica)"
            )
        else:
            print(f"[fuente] {nombre}: real")


def _imprimir_auditoria(informe: dict) -> None:
    """Tabla legible del informe de extracción (determinista, sin LLM)."""
    for fuente in informe["fuentes"]:
        nombre = fuente["archivo"] or fuente["id"] or "fuente"
        estado = fuente.get("estado") or ""
        if estado == "pendiente_conversion":
            motivo = fuente.get("motivo") or "falta el PDF convertido"
            print(f"[auditoría] {nombre}: pendiente_conversion ({motivo})")
            continue
        if estado == "formato_no_soportado":
            motivo = fuente.get("motivo") or "extensión no aceptada"
            print(f"[auditoría] {nombre}: formato_no_soportado ({motivo})")
            continue
        if fuente["sin_extractor"]:
            print(f"[auditoría] {nombre}: sin extractor de texto")
            continue
        creado = " (convertido de oficina)" if estado == "convertido" else ""
        print(
            f"[auditoría] {nombre}{creado} · {len(fuente['paginas'])} página(s) · "
            f"{fuente['caracteres']} caracteres · {fuente['palabras']} palabras"
        )
        if not fuente["paginas"]:
            continue
        print("  pág.  caracteres  palabras  banderas")
        for pagina in fuente["paginas"]:
            banderas = ", ".join(pagina["banderas"]) or "-"
            print(
                f"  {pagina['pagina']:>4}  {pagina['caracteres']:>10}  "
                f"{pagina['palabras']:>8}  {banderas}"
            )
        print(f"  páginas con banderas: {fuente['paginas_con_banderas']}")
    totales = informe["totales"]
    print(
        f"[auditoría] total: {totales['fuentes']} fuente(s) · "
        f"{totales['paginas']} página(s) · {totales['caracteres']} caracteres · "
        f"{totales['palabras']} palabras · "
        f"{totales['paginas_con_banderas']} página(s) con banderas"
    )


def _fuentes_fidelidad(ruta: Path) -> list[Path]:
    """Fuentes originales a evaluar: PDFs de raw/ y ofimáticos con su original.

    La CLI convierte cualquier formato convertible a PDF y mueve el original a
    ``raw/originales/``. Cuando ese original existe se evalúa él (cubre el PDF
    convertido y, en .docx/.odt, el reflow); el PDF convertido no se evalúa dos
    veces.
    """
    raw = ruta / "raw"
    originales = raw / "originales"
    ofimaticos = (
        sorted(p for p in originales.iterdir() if es_convertible(p))
        if originales.is_dir()
        else []
    )
    ofimaticos += sorted(p for p in raw.iterdir() if es_convertible(p))
    reclamados = {p.stem for p in ofimaticos}
    pdfs = sorted(
        p
        for p in raw.iterdir()
        if p.suffix.lower() == ".pdf" and p.stem not in reclamados
    )
    return pdfs + ofimaticos


def _imprimir_fidelidad(evaluaciones: list[dict], destino: Path) -> None:
    """Tabla legible: por página, acuerdo, orden, densidad, artefactos y bandera."""
    for evaluacion in evaluaciones:
        nombre = str(evaluacion.get("fuente") or "fuente")
        paginas = evaluacion.get("paginas") or []
        pdf = evaluacion.get("pdf")
        detalle = f" · pdf {pdf}" if pdf else ""
        print(f"[fidelidad] {nombre}{detalle} · {len(paginas)} página(s)")
        reflujo = evaluacion.get("reflow")
        if reflujo and reflujo.get("reflow"):
            print(
                f"  reflow: acuerdo {reflujo['acuerdo']:.4f} < "
                f"{reflujo['umbral']:.2f} (docx/PDF)"
            )
        if not paginas:
            motivo = evaluacion.get("motivo") or (reflujo or {}).get("motivo") or "-"
            print(f"  sin páginas evaluables: {motivo}")
            continue
        print(
            f"  {'pág.':>4}  {'acuerdo':>7}  {'orden':>6}  {'densidad':>8}  "
            f"{'artef.':>6}  bandera"
        )
        for pagina in paginas:
            motivo = f" ({pagina['motivo']})" if pagina.get("motivo") else ""
            print(
                f"  {pagina['pagina']:>4}  {pagina['acuerdo']:>7.4f}  "
                f"{pagina['orden']:>6.4f}  {pagina['densidad_rel']:>8.4f}  "
                f"{pagina['artefactos']['total']:>6}  {pagina['bandera']}{motivo}"
            )
    resumen = {clave: 0 for clave in ("ok", "dudosas", "rotas")}
    for evaluacion in evaluaciones:
        for clave in resumen:
            resumen[clave] += int(evaluacion.get("resumen", {}).get(clave, 0))
    documentos = {clave: 0 for clave in ("ok", "dudosa", "rota")}
    for evaluacion in evaluaciones:
        bandera = evaluacion.get("bandera")
        documentos[bandera if bandera in documentos else "rota"] += 1
    print(
        f"[fidelidad] resumen: ok={resumen['ok']} dudosas={resumen['dudosas']} "
        f"rotas={resumen['rotas']} · documentos: ok={documentos['ok']} "
        f"dudosos={documentos['dudosa']} rotos={documentos['rota']} -> {destino}"
    )


def _evaluar_fidelidad(ruta: Path) -> int:
    """``fenix ingest --fidelidad``: mide la extracción y escribe el artefacto.

    Código de salida: 0 sin páginas rotas, 1 con páginas rotas, 2 si no se pudo
    medir (por ejemplo, falta ``pdftotext``). No toca ``extracted.json``.
    """
    archivos = _fuentes_fidelidad(ruta)
    if not archivos:
        print("[fidelidad] no hay fuentes evaluables en raw/")
    evaluaciones: list[dict] = []
    for archivo in archivos:
        try:
            evaluaciones.append(evaluar_fuente(archivo))
        except FidelidadNoDisponible as exc:
            print(f"[error] fidelidad no disponible en {archivo.name}: {exc}")
            return 2
    destino = guardar_fidelidad(ruta, evaluaciones)
    _imprimir_fidelidad(evaluaciones, destino)
    rotas = sum(evaluacion["resumen"]["rotas"] for evaluacion in evaluaciones)
    return 1 if rotas else 0


def _lineas_de_extraccion(ruta: Path, resultado: dict) -> list[dict]:
    """Líneas del texto extraído de la fuente rectora (solo lectura)."""
    archivo = ruta / "work" / "extracted.json"
    if not archivo.exists():
        return []
    datos = leer_json(archivo)
    fuente = fuente_de_extraido(datos, parsed=resultado)
    if not fuente:
        return []
    lineas: list[dict] = []
    for bloque in fuente.get("texto") or []:
        for texto in sanear_ocr(bloque.get("texto") or ""):
            lineas.append(
                {"indice": len(lineas), "pagina": bloque.get("pagina"), "texto": texto}
            )
    return lineas


def _hallazgo_desactualizado(resultado: dict) -> dict | None:
    """El parseo guardado se midió con otro motor: no se puede validar en serio."""
    version = resultado.get("parser_version")
    huella = resultado.get("parser_hash")
    dependencias_guardadas = resultado.get("parser_dependencias")
    dependencias_actuales = hashes_dependencias()
    dependencias_cambiadas = []
    if isinstance(dependencias_guardadas, dict):
        for nombre, valor in dependencias_actuales.items():
            if dependencias_guardadas.get(nombre) not in (None, valor):
                dependencias_cambiadas.append(nombre)
    if (
        version == PARSER_VERSION
        and huella == PARSER_HASH
        and not dependencias_cambiadas
    ):
        return None
    return {
        "restriccion": "parseo_desactualizado",
        "severidad": "alta",
        "indice": None,
        "pagina": None,
        "texto": f"parsed.json: parser {version or '?'} / motor {PARSER_VERSION}",
        "evidencia": {
            "parser_version_guardada": version,
            "parser_version_actual": PARSER_VERSION,
            "parser_hash_guardado": str(huella or "")[:12],
            "parser_hash_actual": PARSER_HASH[:12],
            "dependencias_cambiadas": dependencias_cambiadas,
        },
        "reparacion": {
            "accion": "reparsear",
            "segura": False,
            "nota": "volver a correr 'fenix parse' antes de validar",
        },
    }


def _imprimir_hallazgos(nombre: str, resultado: dict, hallazgos: list[dict]) -> int:
    """Tabla determinista de hallazgos. Devuelve el código de salida estable."""
    puntos = sum(len(u.get("puntos") or []) for u in resultado.get("unidades") or [])
    print(
        f"[validate] {nombre} · {len(resultado.get('unidades') or [])} unidad(es) · "
        f"{puntos} punto(s) · {len(resultado.get('citas') or [])} cita(s)"
    )
    if not hallazgos:
        print("[validate] sin hallazgos")
        return 0
    print(f"  {'severidad':<9} {'restricción':<28} {'pág.':>5} {'índice':>6}  texto")
    for hallazgo in hallazgos:
        pagina = "-" if hallazgo.get("pagina") is None else str(hallazgo["pagina"])
        indice = "-" if hallazgo.get("indice") is None else str(hallazgo["indice"])
        texto = str(hallazgo.get("texto") or "")[:70]
        print(
            f"  {hallazgo['severidad']:<9} {hallazgo['restriccion']:<28} "
            f"{pagina:>5} {indice:>6}  {texto}"
        )
    conteo = Counter(h["restriccion"] for h in hallazgos)
    severidad = Counter(h["severidad"] for h in hallazgos)
    print(
        "[validate] por restricción: "
        + ", ".join(f"{clave}={valor}" for clave, valor in sorted(conteo.items()))
    )
    print(
        "[validate] severidad: "
        + ", ".join(f"{clave}={severidad[clave]}" for clave in ("alta", "media", "baja"))
    )
    altas = severidad.get("alta", 0)
    if altas:
        print(f"[validate] resultado: FALLA ({altas} hallazgo(s) de severidad alta)")
        return 1
    print("[validate] resultado: OK (sin hallazgos de severidad alta)")
    return 0


def _validar(ruta: Path) -> int:
    """``fenix validate``: restricciones duras sobre ``work/parsed.json``.

    No cambia el parseo ni escribe nada. El código de salida es estable:
    0 sin hallazgos de severidad alta, 1 con ellos, 2 si falta el parseo.
    """
    archivo = ruta / "work" / "parsed.json"
    if not archivo.exists():
        print(f"[error] no existe {archivo}: corré 'fenix parse' primero")
        return 2
    resultado = leer_json(archivo)
    lineas = _lineas_de_extraccion(ruta, resultado)
    hallazgos = verificar(resultado, lineas)
    hallazgos += validar_grafo(resultado)
    desactualizado = _hallazgo_desactualizado(resultado)
    if desactualizado is not None:
        hallazgos.insert(0, desactualizado)
    return _imprimir_hallazgos(ruta.name, resultado, hallazgos)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fenix", description="Motor académico Fénix")
    parser.add_argument("--version", action="version", version=f"fenix {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="extrae texto por página de raw/")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--proyecto", required=True)
    p.add_argument("--catedra", default="")
    p.add_argument("--carrera", default="")
    p.add_argument(
        "--verificar",
        action="store_true",
        help="informe determinista por fuente y página (caracteres, palabras, banderas)",
    )
    p.add_argument(
        "--formato",
        action="store_true",
        help="(compatibilidad) asegura work/lineas.json; ya es el comportamiento por defecto",
    )
    p.add_argument(
        "--sin-lineas",
        action="store_true",
        help="opt-out: no genera work/lineas.json en esta ingesta",
    )
    p.add_argument(
        "--fidelidad",
        action="store_true",
        help=(
            "compara dos extracciones (PyMuPDF/Poppler) y escribe work/fidelidad.json "
            "sin cambiar extracted.json"
        ),
    )
    p.add_argument(
        "--layout",
        action="store_true",
        help="usa reordenamiento geométrico de bloques (fallback para dos columnas)",
    )
    p.add_argument(
        "--ocr",
        action="store_true",
        help="OCR condicional solo en páginas sin texto (requiere tesseract)",
    )

    pa = sub.add_parser("parse", help="estructura unidades, puntos y citas")
    pa.add_argument("proyecto")
    pa.add_argument(
        "--modo",
        choices=("simbolico", "hibrido"),
        default="simbolico",
        help="simbolico (default) o hibrido experimental con traza y revisión",
    )
    pa.add_argument(
        "--aplicar-seguras",
        action="store_true",
        help="en modo híbrido aplica solo reparaciones segura=True",
    )

    e = sub.add_parser("export", help="genera un .md legible de lo parseado")
    e.add_argument("proyecto")

    b = sub.add_parser("batch", help="procesa una carpeta y reporta calidad")
    b.add_argument("carpeta", type=Path)

    s = sub.add_parser("status", help="estado de las etapas")
    s.add_argument("proyecto")

    fi = sub.add_parser(
        "fidelity", help="mide fidelidad sin reingestar (escribe work/fidelidad.json)"
    )
    fi.add_argument("proyecto")

    ln = sub.add_parser(
        "lineas", help="genera/backfillea work/lineas.json desde raw/ (solo lectura de lo demás)"
    )
    ln.add_argument("proyecto")

    ex = sub.add_parser(
        "expertos",
        help="aplica expertos experimentales y escribe work/expertos.json (sidecar)",
    )
    ex.add_argument("proyecto")

    v = sub.add_parser(
        "validate", help="verifica restricciones duras sobre work/parsed.json"
    )
    v.add_argument("proyecto")

    gr = sub.add_parser("grafo", help="construye y valida el grafo documental")
    gr.add_argument("proyecto")
    gr.add_argument("--json", action="store_true")

    pf = sub.add_parser("profile", help="calcula fingerprint y perfil (sin escribir por defecto)")
    pf.add_argument("proyecto")
    pf.add_argument("--escribir", action="store_true")
    pf.add_argument("--json", action="store_true")

    asm = sub.add_parser("assemble", help="construye y valida out/paquete.fenix.json")
    asm.add_argument("proyecto")
    asm.add_argument("--perfil", default=None)
    asm.add_argument("--json", action="store_true")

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

        # Ningún formato académico se descarta. Todo lo que no es PDF se
        # convierte a PDF (LibreOffice) para conservar la paginación real; el
        # original se archiva en raw/originales/. Si la conversión falla, el
        # archivo queda en raw/ y la ingesta lo marca `pendiente_conversion`.
        resultados = preparar_convertibles(ruta / "raw", convertir=_convertir_a_pdf)
        for resultado in resultados:
            archivo = resultado["archivo"]
            if resultado["ok"]:
                origen = (
                    "PDF ya existente"
                    if resultado["motivo"] == "pdf_existente"
                    else "LibreOffice"
                )
                print(f"[ok] {archivo.name} -> {resultado['pdf'].name} ({origen})")
            else:
                print(
                    f"[aviso] {archivo.name}: no se pudo convertir a PDF "
                    f"({resultado['motivo']}); queda como pendiente_conversion"
                )
        for archivo in sorted((ruta / "raw").iterdir()):
            if not archivo.is_file() or es_entrada(archivo.suffix):
                continue
            print(
                f"[aviso] {archivo.name}: {motivo_sin_soporte(archivo.suffix)} "
                "El lote sigue."
            )

        extracted = ruta / "work" / "extracted.json"
        if args.fidelidad and extracted.is_file() and not args.formato:
            # Medir fidelidad no reingesta ni reescribe extracted.json.
            datos = leer_json(extracted)
            print("[fidelidad] extracted.json existente conservado sin reingesta")
        else:
            datos = ingerir(
                ruta,
                formato=not args.sin_lineas,
                layout=args.layout,
                ocr=args.ocr,
            )
        total = sum(f.get("paginas", 0) for f in datos["fuentes"])
        print(f"[ok] {len(datos['fuentes'])} fuente(s), {total} página(s) -> {ruta / 'work'}")
        pendientes = [
            f for f in datos["fuentes"] if f.get("estado") == "pendiente_conversion"
        ]
        if pendientes:
            nombres = ", ".join(str(f.get("archivo") or f.get("id")) for f in pendientes)
            print(
                f"[aviso] {len(pendientes)} archivo(s) pendiente(s) de conversión: "
                f"{nombres}. Instalá LibreOffice o entregá el PDF."
            )
        if not args.sin_lineas and (ruta / "work" / "lineas.json").is_file():
            print(f"[ok] líneas con formato -> {ruta / 'work' / 'lineas.json'}")
        if args.verificar:
            _imprimir_clasificacion_fuentes(datos)
            _imprimir_auditoria(auditar_extraccion(datos))
        if args.fidelidad:
            return _evaluar_fidelidad(ruta)
        return 0

    if args.cmd == "parse":
        ruta = proyecto(args.proyecto)
        resultado = parsear_proyecto(ruta)
        puntos = sum(len(u["puntos"]) for u in resultado["unidades"])
        if args.modo == "hibrido":
            from .fusion import fusionar, lineas_de_proyecto
            from .reparar import aplicar_seguras, verificar

            lineas = lineas_de_proyecto(ruta, resultado)
            fusion = fusionar(lineas, resultado)
            hallazgos = verificar(fusion["estructura"], lineas)
            aplicadas: list[dict] = []
            estructura = fusion["estructura"]
            if args.aplicar_seguras:
                estructura, aplicadas = aplicar_seguras(estructura, hallazgos)
            salida = {
                "esquema": 1,
                "modo": "hibrido",
                "proyecto": ruta.name,
                "provenance": {
                    "parser_version": resultado.get("parser_version"),
                    "parser_hash": resultado.get("parser_hash"),
                    "pesos_calibrado": False,
                    "bosque_calibrado": False,
                    "default_simbolico": True,
                },
                "unidades": estructura.get("unidades") or [],
                "puntos": estructura.get("puntos") or [],
                "citas": estructura.get("citas") or [],
                "descartado": estructura.get("descartado") or [],
                "preambulo": estructura.get("preambulo") or [],
                "traza": fusion["traza"],
                "decisiones": fusion["decisiones"],
                "revisiones": fusion["revisiones"],
                "perdidas": fusion["perdidas"],
                "hallazgos": hallazgos,
                "aplicadas": aplicadas,
                "aplicar_seguras": bool(args.aplicar_seguras),
            }
            destino = ruta / "work" / "parsed_hibrido.json"
            escribir_json(destino, salida)
            print(
                f"[ok] modo híbrido: {len(salida['unidades'])} unidad(es), "
                f"{len(salida['citas'])} cita(s), {len(salida['revisiones'])} "
                f"revisión(es), {len(hallazgos)} hallazgo(s), "
                f"{len(aplicadas)} reparación(es) segura(s) -> {destino}"
            )
            return 0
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

    if args.cmd == "fidelity":
        return _evaluar_fidelidad(proyecto(args.proyecto))

    if args.cmd == "lineas":
        ruta = proyecto(args.proyecto)
        datos = generar_lineas(ruta)
        print(
            f"[ok] {datos['totales']['lineas']} línea(s) en "
            f"{datos['totales']['fuentes']} fuente(s) -> {ruta / 'work' / 'lineas.json'}"
        )
        return 0

    if args.cmd == "expertos":
        from .expertos import predecir_proyecto

        ruta = proyecto(args.proyecto)
        modelos_dir = (
            Path(__file__).resolve().parents[2] / "profiles" / "expertos"
        )
        sidecar = predecir_proyecto(
            ruta,
            corpus_dir=raiz() / "evidencia",
            modelos_dir=modelos_dir,
        )
        print(
            f"[ok] {len(sidecar['predicciones'])} predicción(es) -> "
            f"{ruta / 'work' / 'expertos.json'}"
        )
        return 0

    if args.cmd == "validate":
        return _validar(proyecto(args.proyecto))

    if args.cmd == "grafo":
        ruta = proyecto(args.proyecto)
        archivo = ruta / "work" / "parsed.json"
        if not archivo.is_file():
            print(f"[error] no existe {archivo}: corré 'fenix parse' primero")
            return 2
        resultado = leer_json(archivo)
        grafo = construir_grafo(resultado)
        hallazgos = validar_grafo(resultado)
        if args.json:
            print(
                json.dumps(
                    {
                        "proyecto": ruta.name,
                        "nodos": len(grafo["nodos"]),
                        "aristas": len(grafo["aristas"]),
                        "hallazgos": hallazgos,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(
                f"[grafo] {ruta.name}: {len(grafo['nodos'])} nodo(s) · "
                f"{len(grafo['aristas'])} arista(s) · {len(hallazgos)} hallazgo(s)"
            )
            for hallazgo in hallazgos:
                print(
                    f"  [{hallazgo['severidad']}] {hallazgo['restriccion']} · "
                    f"{hallazgo['texto']}"
                )
        return 1 if any(h.get("severidad") == "alta" for h in hallazgos) else 0

    if args.cmd == "profile":
        ruta = proyecto(args.proyecto)
        perfil = generar_profile(ruta)
        if args.escribir:
            escribir_json(ruta / "work" / "profile.json", perfil)
        if args.json:
            print(json.dumps(perfil, ensure_ascii=False, indent=2))
        else:
            print(
                f"[profile] {ruta.name}: perfil {perfil['perfil']['id']} · "
                f"{len(perfil['fingerprint'])} claves de fingerprint"
            )
        return 0

    if args.cmd == "assemble":
        ruta = proyecto(args.proyecto)
        try:
            paquete = construir_paquete(ruta, perfil=args.perfil)
        except (OSError, ValueError) as exc:
            print(f"[error] no se pudo armar el paquete: {exc}")
            return 2
        errores = validar_paquete(paquete)
        if errores:
            print("[error] el paquete no cumple el contrato:")
            for error in errores[:20]:
                print(f"  - {error}")
            return 1
        destino = ruta / "out" / "paquete.fenix.json"
        escribir_json(destino, paquete)
        if args.json:
            print(json.dumps(paquete, ensure_ascii=False, indent=2))
        else:
            print(
                f"[ok] paquete .fenix -> {destino} · "
                f"{len(paquete['secciones'])} sección(es) · "
                f"{len(paquete['citas'])} cita(s)"
            )
        return 0

    if args.cmd in PENDIENTES:
        proyecto(args.proyecto)
        return _pendiente(args.cmd)

    return 2


if __name__ == "__main__":
    sys.exit(main())
