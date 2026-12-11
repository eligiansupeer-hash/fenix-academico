"""Ingesta: PDF -> texto por página. Nada de interpretación acá."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .paths import escribir_json, leer_json


def sha256(archivo: Path) -> str:
    h = hashlib.sha256()
    with archivo.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def extraer_pdf(archivo: Path) -> list[dict]:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependencia declarada
        raise SystemExit("[error] falta PyMuPDF: pip install pymupdf") from exc

    paginas: list[dict] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            texto = pagina.get_text("text").strip()
            paginas.append({"pagina": numero, "texto": texto, "chars": len(texto)})
    return paginas


def ingerir(ruta: Path) -> dict:
    raw = ruta / "raw"
    archivos = sorted(p for p in raw.iterdir() if p.is_file() and not p.name.startswith("."))
    if not archivos:
        raise SystemExit(f"[error] no hay archivos en {raw}")

    fuentes = []
    for idx, archivo in enumerate(archivos, start=1):
        entrada = {
            "id": f"F{idx:02d}",
            "archivo": archivo.name,
            "sha256": sha256(archivo),
            "paginas": 0,
        }
        if archivo.suffix.lower() == ".pdf":
            paginas = extraer_pdf(archivo)
            entrada["paginas"] = len(paginas)
            entrada["texto"] = paginas
        else:
            entrada["estado"] = "sin_extractor"
        fuentes.append(entrada)

    salida = {"fuentes": fuentes}
    escribir_json(ruta / "work" / "extracted.json", salida)
    return salida


def estado(ruta: Path) -> dict:
    meta = leer_json(ruta / "proyecto.json")
    etapas = {
        "ingest": (ruta / "work" / "extracted.json").exists(),
        "parse": (ruta / "work" / "parsed.json").exists(),
        "profile": (ruta / "work" / "profile.json").exists(),
        "validate": (ruta / "work" / "validated.json").exists(),
        "assemble": (ruta / "out" / "paquete.fenix.json").exists(),
    }
    return {"proyecto": meta, "etapas": etapas}
