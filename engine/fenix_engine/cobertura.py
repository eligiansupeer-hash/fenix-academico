"""Contabilidad textual compartida: qué línea es contenido y cuál es mobiliario.

No usa un umbral de largo (el viejo ``len >= 20`` perdía líneas cortas como
«A», «Objetivos:» o códigos). Una línea con contenido es la que tiene al menos
un carácter alfanumérico y no es un pie de página ni un separador decorativo.
"""

from __future__ import annotations

import re

# Copia deliberada del criterio de pie/cierre de parse.py (sin import circular).
PIE_PAGINA = re.compile(
    r"^\s*(?:[-–—_=]{3,}|Firma\s+Profesor/?a|Titular\s+y/?\s*responsable"
    r"|\.|EX-\d{4}-\S+(?:\s+\S+)*"
    r"|(?:Lic|Prof|Mgter|Dr|Dra)\.?\s+[A-ZÁÉÍÓÚÑ][^\n]{2,80})\s*$",
    re.IGNORECASE,
)
_INVISIBLES = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad]")
_PREFIJO_ESTRUCTURAL = re.compile(
    r"^\s*(?:"
    r"(?:UNIDAD|N[ÚU]CLEO|EJE|BOLILLA|M[ÓO]DULO|BLOQUE|TEMA|PARTE|SECCI[ÓO]N"
    r"|CAP[ÍI]TULO|TEMAS|EJES)\b\s*(?:N\s*[°ºo\.]?\s*)?[IVXLCDM0-9]{0,6}\s*[.:\-–—]?\s*"
    r"|\d{1,2}(?:\.\d{1,2}){1,3}\s*[.)\-–—:\s]+\s*"
    r"|(?:\d{1,2}|[a-zA-Z])\s*[.)\-–—:\s]+\s*"
    r"|[-–—•*·]+\s+"
    r")",
    re.IGNORECASE,
)
_ESPACIOS = re.compile(r"\s+")


def limpiar_texto(texto: object) -> str:
    return _INVISIBLES.sub("", str(texto or "")).strip()


def es_mobiliario(texto: object) -> bool:
    """Pie de página, firma o adorno sin letras/números."""
    limpio = limpiar_texto(texto)
    if not limpio:
        return True
    if PIE_PAGINA.fullmatch(limpio):
        return True
    return not any(caracter.isalnum() for caracter in limpio)


def linea_con_contenido(texto: object) -> bool:
    """¿La línea tiene contenido que debe conservarse o clasificarse?

    No aplica un mínimo de caracteres. Los separadores, pies y líneas vacías
    quedan fuera; cualquier línea con al menos un alfanumérico entra.
    """
    return not es_mobiliario(texto)


def categoria_mobiliario(texto: object) -> str | None:
    """``vacia``, ``pie``, ``separador`` o ``None`` si la línea tiene contenido."""
    limpio = limpiar_texto(texto)
    if not limpio:
        return "vacia"
    if PIE_PAGINA.fullmatch(limpio):
        return "pie"
    if not any(caracter.isalnum() for caracter in limpio):
        return "separador"
    return None


def colapsar(texto: object) -> str:
    return _ESPACIOS.sub(" ", limpiar_texto(texto)).strip()


def texto_sin_prefijo(texto: object) -> str:
    """Quita rótulos/códigos/viñetas iniciales para comparar contenido."""
    limpio = colapsar(texto)
    for _ in range(2):
        nuevo = _PREFIJO_ESTRUCTURAL.sub("", limpio, count=1).strip()
        if nuevo == limpio:
            break
        limpio = nuevo
    return limpio


def contiene_frase(corpus: object, texto: object) -> bool:
    """¿``texto`` (o su contenido sin prefijo) está como frase en ``corpus``?

    Usa límites de palabra para que una línea corta como «A» no quede
    «cubierta» por aparecer dentro de «UNIDAD». Compara sin mayúsculas y con
    espacios colapsados.
    """
    base = colapsar(corpus).casefold()
    if not base:
        return False
    candidatos = {colapsar(texto).casefold(), texto_sin_prefijo(texto).casefold()}
    for candidato in candidatos:
        if not candidato:
            continue
        patron = r"(?<![\w])" + re.escape(candidato) + r"(?![\w])"
        if re.search(patron, base):
            return True
    return False
