"""Consola del motor. Cada verbo es una etapa. La UI solo llama verbos."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from . import __version__
from .batch import imprimir_tabla, procesar_carpeta
from .exportar import exportar_markdown
from .ingest import auditar_extraccion, estado, ingerir
from .parse import parsear_proyecto
from .paths import crear, escribir_json, proyecto

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OFICINA = (".docx", ".odt")

PENDIENTES = {
    "profile": "síntesis por perfil",
    "validate": "verificación de citas contra el texto extraído",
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
                escribir_json(
                    ruta / "work" / "extracted.json",
                    {
                        "fuentes": [
                            {
                                "id": "F01",
                                "archivo": archivo.name,
                                "paginas": len(paginas),
                                "texto": paginas,
                            }
                        ]
                    },
                )
                print(f"[ok] docx sin LibreOffice: {len(paginas)} página(s) -> {ruta / 'work'}")
                if args.verificar:
                    _imprimir_auditoria(
                        auditar_extraccion(
                            {
                                "fuentes": [
                                    {
                                        "id": "F01",
                                        "archivo": archivo.name,
                                        "texto": paginas,
                                    }
                                ]
                            }
                        )
                    )
                return 0

        datos = ingerir(ruta)
        total = sum(f.get("paginas", 0) for f in datos["fuentes"])
        print(f"[ok] {len(datos['fuentes'])} fuente(s), {total} página(s) -> {ruta / 'work'}")
        if args.verificar:
            _imprimir_auditoria(auditar_extraccion(datos))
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
