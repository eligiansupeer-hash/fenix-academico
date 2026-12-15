"""OCR condicional: solo páginas sin texto si tesseract está disponible."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


def paginas_sin_texto(archivo: Path, umbral_chars: int = 1) -> list[int]:
    import pymupdf

    salida: list[int] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            texto = pagina.get_text("text").strip()
            if len(texto) < umbral_chars:
                salida.append(numero)
    return salida


def ocr_pagina(
    archivo: Path,
    numero: int,
    *,
    idiomas: str = "spa+eng",
    dpi: int = 300,
) -> dict:
    """Devuelve ``{texto, origen, confianza, ...}`` o ``{error}`` explicativo."""
    binario = shutil.which("tesseract")
    if not binario:
        return {
            "pagina": numero,
            "texto": "",
            "origen": "ocr",
            "error": "tesseract_no_instalado",
        }
    pymupdf = __import__("pymupdf")
    with tempfile.TemporaryDirectory(prefix="fenix_ocr_") as tmp:
        png = Path(tmp) / f"p{numero}.png"
        with pymupdf.open(archivo) as doc:
            if numero < 1 or numero > len(doc):
                return {
                    "pagina": numero,
                    "texto": "",
                    "origen": "ocr",
                    "error": "pagina_inexistente",
                }
            pagina = doc[numero - 1]
            pix = pagina.get_pixmap(dpi=dpi)
            pix.save(png)
        proc = subprocess.run(
            [binario, str(png), "stdout", "-l", idiomas, "--psm", "6"],
            capture_output=True,
            timeout=60,
        )
        if proc.returncode != 0:
            return {
                "pagina": numero,
                "texto": "",
                "origen": "ocr",
                "error": f"tesseract_fallo_{proc.returncode}",
            }
        texto = proc.stdout.decode("utf-8", "replace").strip()
        return {
            "pagina": numero,
            "texto": texto,
            "chars": len(texto),
            "origen": "ocr",
            "confianza": "baja_revisar",
        }


def extraer_pdf_con_ocr(archivo: Path) -> list[dict]:
    """Extrae texto normal; usa OCR solo en páginas sin texto."""
    import pymupdf

    binario = shutil.which("tesseract")
    paginas: list[dict] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            texto = pagina.get_text("text").strip()
            if texto:
                paginas.append(
                    {
                        "pagina": numero,
                        "texto": texto,
                        "chars": len(texto),
                        "origen": "pymupdf",
                    }
                )
                continue
            if not binario:
                paginas.append(
                    {
                        "pagina": numero,
                        "texto": "",
                        "chars": 0,
                        "origen": "sin_texto",
                        "error": "tesseract_no_instalado",
                    }
                )
                continue
            resultado = ocr_pagina(archivo, numero)
            resultado.setdefault("chars", len(resultado.get("texto", "")))
            paginas.append(resultado)
    return paginas
