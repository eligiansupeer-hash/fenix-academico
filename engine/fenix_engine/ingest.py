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


LIGADURAS = "ﬁﬂﬀﬃﬄﬅ"
UMBRAL_TEXTO_CORTO = 80


def _banderas_pagina(numero: int, texto: str) -> list[str]:
    """Banderas objetivas de una página, sin interpretar el contenido."""
    banderas: list[str] = []
    limpio = texto.strip()
    if not limpio:
        banderas.append("pagina_sin_texto")
    if "\ufffd" in texto:
        banderas.append("caracteres_reemplazo")
    if any(ligadura in texto for ligadura in LIGADURAS):
        banderas.append("ligaduras")
    if limpio and numero > 1 and len(limpio) < UMBRAL_TEXTO_CORTO:
        banderas.append("texto_muy_corto")
    return banderas


def auditar_extraccion(datos: dict) -> dict:
    """Informe determinista de lo que recibe el parser, fuente por página.

    Lee ``extracted.json`` (nunca lo modifica) y cuenta caracteres, palabras y
    señales objetivas de una extracción defectuosa. No usa LLM.
    """
    fuentes: list[dict] = []
    for fuente in datos.get("fuentes") or []:
        paginas: list[dict] = []
        for posicion, pagina in enumerate(fuente.get("texto") or [], start=1):
            texto = str(pagina.get("texto") or "")
            numero = int(pagina.get("pagina") or posicion)
            paginas.append(
                {
                    "pagina": numero,
                    "caracteres": len(texto),
                    "palabras": len(texto.split()),
                    "banderas": _banderas_pagina(numero, texto),
                }
            )
        fuentes.append(
            {
                "id": str(fuente.get("id") or ""),
                "archivo": str(fuente.get("archivo") or ""),
                "sin_extractor": "texto" not in fuente,
                "paginas": paginas,
                "caracteres": sum(p["caracteres"] for p in paginas),
                "palabras": sum(p["palabras"] for p in paginas),
                "paginas_con_banderas": sum(1 for p in paginas if p["banderas"]),
            }
        )
    return {
        "fuentes": fuentes,
        "totales": {
            "fuentes": len(fuentes),
            "paginas": sum(len(f["paginas"]) for f in fuentes),
            "caracteres": sum(f["caracteres"] for f in fuentes),
            "palabras": sum(f["palabras"] for f in fuentes),
            "paginas_con_banderas": sum(f["paginas_con_banderas"] for f in fuentes),
        },
    }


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
