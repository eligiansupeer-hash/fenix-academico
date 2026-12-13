"""Consola del motor. Cada verbo es una etapa. La UI solo llama verbos."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from . import __version__
from .batch import imprimir_tabla, procesar_carpeta
from .exportar import exportar_markdown
from .fidelidad import FidelidadNoDisponible, evaluar_fuente, guardar_fidelidad
from .ingest import auditar_extraccion, es_fuente_sintetica, estado, ingerir
from .parse import PARSER_HASH, PARSER_VERSION, parsear_proyecto, sanear_ocr
from .paths import crear, escribir_json, leer_json, proyecto
from .reparar import verificar

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OFICINA = (".docx", ".odt")

PENDIENTES = {
    "profile": "síntesis por perfil",
    "assemble": "paquete .fenix + PDF/DOCX",
}


def _pendiente(nombre: str) -> int:
    print(f"[fase 0] '{nombre}' todavía no está implementado: {PENDIENTES[nombre]}")
    return 3


def _convertir_a_pdf(archivo: Path, destino: Path) -> Path | None:
    """docx/odt -> PDF con LibreOffice, si está instalado. Sin dependencias Python."""
    binario = shutil.which("soffice") or shutil.which("libreoffice")
    if not binario:
        return None
    perfil = Path(tempfile.gettempdir()) / "fenix-libreoffice"
    orden = [
        binario,
        "--headless",
        f"-env:UserInstallation={perfil.as_uri()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(destino),
        str(archivo),
    ]
    try:
        proc = subprocess.run(orden, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        return None
    pdf = destino / f"{archivo.stem}.pdf"
    return pdf if proc.returncode == 0 and pdf.exists() else None


def _paginas_docx(archivo: Path) -> list[dict]:
    """Texto de un .docx con zipfile + ElementTree, respetando párrafos y cortes."""
    with zipfile.ZipFile(archivo) as paquete:
        raiz = ElementTree.fromstring(paquete.read("word/document.xml"))
    paginas: list[list[str]] = [[]]
    for parrafo in raiz.iter(WORD + "p"):
        trozos: list[str] = []
        for elemento in parrafo.iter():
            if elemento.tag == WORD + "t":
                trozos.append(elemento.text or "")
            elif elemento.tag == WORD + "tab":
                trozos.append("\t")
            elif elemento.tag == WORD + "br":
                trozos.append("\x00pagina\x00" if elemento.get(WORD + "type") == "page" else "\n")
            elif elemento.tag == WORD + "lastRenderedPageBreak":
                trozos.append("\x00pagina\x00")
        for indice, trozo in enumerate("".join(trozos).split("\x00pagina\x00")):
            if indice:
                paginas.append([])
            paginas[-1].append(trozo)
    while len(paginas) > 1 and not "".join(paginas[-1]).strip():
        paginas.pop()
    return [
        {"pagina": numero, "texto": "\n".join(lineas).strip("\n")}
        for numero, lineas in enumerate(paginas, 1)
    ]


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
        if fuente["sin_extractor"]:
            print(f"[auditoría] {nombre}: sin extractor de texto")
            continue
        print(
            f"[auditoría] {nombre} · {len(fuente['paginas'])} página(s) · "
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

    La CLI convierte DOCX/ODT a PDF y mueve el original a ``raw/originales/``.
    Cuando ese original existe se evalúa él (cubre el PDF convertido y el
    reflow); el PDF convertido no se evalúa dos veces.
    """
    raw = ruta / "raw"
    originales = raw / "originales"
    ofimaticos = (
        sorted(p for p in originales.iterdir() if p.suffix.lower() in OFICINA)
        if originales.is_dir()
        else []
    )
    ofimaticos += sorted(p for p in raw.iterdir() if p.suffix.lower() in OFICINA)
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
    fuentes = [f for f in datos.get("fuentes") or [] if f.get("texto")]
    rectora = resultado.get("fuente_rectora")
    fuente = next((f for f in fuentes if f.get("id") == rectora), None)
    if fuente is None and len(fuentes) == 1:
        fuente = fuentes[0]
    if fuente is None:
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
    if version == PARSER_VERSION and huella == PARSER_HASH:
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
        help="además de extracted.json, escribe work/lineas.json con tamaño, negrita y sangría",
    )
    p.add_argument(
        "--fidelidad",
        action="store_true",
        help=(
            "compara dos extracciones (PyMuPDF/Poppler) y escribe work/fidelidad.json "
            "sin cambiar extracted.json"
        ),
    )

    pa = sub.add_parser("parse", help="estructura unidades, puntos y citas")
    pa.add_argument("proyecto")

    e = sub.add_parser("export", help="genera un .md legible de lo parseado")
    e.add_argument("proyecto")

    b = sub.add_parser("batch", help="procesa una carpeta y reporta calidad")
    b.add_argument("carpeta", type=Path)

    s = sub.add_parser("status", help="estado de las etapas")
    s.add_argument("proyecto")

    v = sub.add_parser(
        "validate", help="verifica restricciones duras sobre work/parsed.json"
    )
    v.add_argument("proyecto")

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

        # Word no trae páginas: se convierte a PDF para conservar la paginación
        # real. Si no hay LibreOffice, se extrae el texto con la stdlib.
        tenia_pdf = any((ruta / "raw").glob("*.pdf"))
        for archivo in [p for p in (ruta / "raw").iterdir() if p.suffix.lower() in OFICINA]:
            pdf = _convertir_a_pdf(archivo, ruta / "raw")
            if pdf:
                originales = ruta / "raw" / "originales"
                originales.mkdir(exist_ok=True)
                shutil.move(str(archivo), str(originales / archivo.name))
                print(f"[ok] {archivo.name} -> {pdf.name} (LibreOffice)")
            elif not tenia_pdf and archivo.suffix.lower() == ".docx":
                paginas = _paginas_docx(archivo)
                datos = {
                    "fuentes": [
                        {
                            "id": "F01",
                            "archivo": archivo.name,
                            "paginas": len(paginas),
                            "texto": paginas,
                        }
                    ]
                }
                escribir_json(ruta / "work" / "extracted.json", datos)
                print(f"[ok] docx sin LibreOffice: {len(paginas)} página(s) -> {ruta / 'work'}")
                if args.verificar:
                    _imprimir_clasificacion_fuentes(datos)
                    _imprimir_auditoria(auditar_extraccion(datos))
                if args.fidelidad:
                    return _evaluar_fidelidad(ruta)
                return 0

        datos = ingerir(ruta, formato=args.formato)
        total = sum(f.get("paginas", 0) for f in datos["fuentes"])
        print(f"[ok] {len(datos['fuentes'])} fuente(s), {total} página(s) -> {ruta / 'work'}")
        if args.formato:
            print(f"[ok] líneas con formato -> {ruta / 'work' / 'lineas.json'}")
        if args.verificar:
            _imprimir_clasificacion_fuentes(datos)
            _imprimir_auditoria(auditar_extraccion(datos))
        if args.fidelidad:
            return _evaluar_fidelidad(ruta)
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

    if args.cmd == "validate":
        return _validar(proyecto(args.proyecto))

    if args.cmd in PENDIENTES:
        proyecto(args.proyecto)
        return _pendiente(args.cmd)

    return 2


if __name__ == "__main__":
    sys.exit(main())
