"""Formatos académicos que el sistema acepta: única fuente de verdad.

Un profesor puede entregar el programa en el formato que tenga a mano. Si el
sistema lo ignora por la extensión, se pierden usuarios: por eso la lista de
entradas vive acá y **nadie** la duplica en ``cli.py``, ``batch.py`` ni en la
consola.

Todo lo que no es PDF se convierte a PDF con LibreOffice antes de ingerir
(``conversion.py``). La conversión conserva la paginación real; el original se
archiva en ``raw/originales/`` para no perder la fuente.

Vocabulario:

- ``ENTRADAS``: lo que el sistema acepta como programa. Incluye PDF directo y
  los formatos de oficina que LibreOffice sabe abrir.
- ``CONVERTIBLES``: ``ENTRADAS`` sin PDF. Son los que necesitan pasar por
  LibreOffice antes de la extracción de texto.
- ``FAMILIAS``: familia de LibreOffice de cada formato convertible, para
  elegir el filtro de exportación correcto (Writer, Impress, Calc).
"""

from __future__ import annotations

from pathlib import Path

PDF = ".pdf"

# Formatos de entrada aceptados. Se comparan siempre en minúsculas y con punto.
ENTRADAS: frozenset[str] = frozenset(
    {
        PDF,
        ".doc",
        ".docm",
        ".docx",
        ".odt",
        ".rtf",
        ".ppt",
        ".pptm",
        ".pptx",
        ".odp",
        ".xls",
        ".xlsx",
        ".ods",
    }
)

# Todo lo que no es PDF se convierte antes de extraer texto.
CONVERTIBLES: frozenset[str] = frozenset(ENTRADAS - {PDF})

# Familia de LibreOffice por formato. No es una lista de aceptación: es el
# filtro que corresponde a cada uno (``ENTRADAS`` sigue siendo la verdad).
FAMILIAS: dict[str, str] = {
    ".doc": "writer",
    ".docm": "writer",
    ".docx": "writer",
    ".odt": "writer",
    ".rtf": "writer",
    ".ppt": "impress",
    ".pptm": "impress",
    ".pptx": "impress",
    ".odp": "impress",
    ".xls": "calc",
    ".xlsx": "calc",
    ".ods": "calc",
}

# Filtro de exportación a PDF de LibreOffice por familia.
FILTROS_PDF: dict[str, str] = {
    "writer": "writer_pdf_Export",
    "impress": "impress_pdf_Export",
    "calc": "calc_pdf_Export",
}

_LISTA_LEGIBLE = ", ".join(sorted(ENTRADAS))


def sufijo(valor: str | Path) -> str:
    """Sufijo normalizado (minúsculas y con punto) de un nombre o una ruta.

    Acepta ``".DOC"``, ``"DOC"``, ``"programa.DOCX"``, ``Path("x.RTF")`` o
    ``""``. Lo que no tiene extensión devuelve ``""``.
    """
    if isinstance(valor, Path):
        texto = valor.suffix
    else:
        texto = str(valor or "").strip()
        if texto and not texto.startswith(".") and "." in texto:
            texto = Path(texto).suffix
    texto = texto.lower()
    if texto and not texto.startswith("."):
        texto = "." + texto
    return texto


def es_entrada(valor: str | Path) -> bool:
    """True si el sufijo es un formato académico aceptado."""
    return sufijo(valor) in ENTRADAS


def es_convertible(valor: str | Path) -> bool:
    """True si el sufijo se convierte a PDF antes de ingerir (todo menos PDF)."""
    return sufijo(valor) in CONVERTIBLES


def familia(valor: str | Path) -> str | None:
    """Familia de LibreOffice del formato, o ``None`` si no se convierte."""
    return FAMILIAS.get(sufijo(valor))


def filtro_pdf(valor: str | Path) -> str | None:
    """Filtro ``--convert-to`` de LibreOffice, o ``None`` si no se convierte."""
    nombre = familia(valor)
    return FILTROS_PDF.get(nombre) if nombre else None


def motivo_sin_soporte(valor: str | Path) -> str:
    """Explicación legible para un formato no aceptado (``""`` si sí lo es).

    El mensaje nombra la extensión recibida y la lista completa de entradas,
    para que la usuaria sepa exactamente qué pasó y cómo seguir.
    """
    limpio = sufijo(valor)
    if limpio in ENTRADAS:
        return ""
    if not limpio:
        return (
            "el archivo no tiene extensión: no se puede reconocer el formato. "
            f"Formatos aceptados: {_LISTA_LEGIBLE}."
        )
    return (
        f"'{limpio}' no es un formato aceptado. "
        f"Formatos aceptados: {_LISTA_LEGIBLE}. "
        "Convertilo a PDF o a uno de esos formatos y volvé a entregarlo."
    )
