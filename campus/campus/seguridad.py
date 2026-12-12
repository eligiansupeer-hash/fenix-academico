"""Utilidades de redacción. Todo lo que se muestra o se guarda pasa por acá."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSIBLES = {
    "token",
    "wstoken",
    "privatetoken",
    "password",
    "passwd",
    "clave",
    "username",
    "usuario",
}

_PATRON_QUERY = re.compile(
    r"(?i)\b(token|wstoken|privatetoken|password|passwd|clave|username|usuario)=([^&\s]+)"
)


def url_publica(url: str) -> str:
    """URL sin parámetros sensibles, apta para mostrar o guardar en fuente.json."""
    if not url:
        return ""
    try:
        partes = urlsplit(url)
    except ValueError:
        return "(url oculta)"
    if partes.scheme.lower() not in {"http", "https"}:
        return "(url oculta)"
    query = [
        (clave, valor)
        for clave, valor in parse_qsl(partes.query, keep_blank_values=True)
        if clave.lower() not in SENSIBLES
    ]
    return urlunsplit((partes.scheme, partes.netloc, partes.path, urlencode(query), ""))


def texto_publico(texto: str) -> str:
    """Elimina pares sensibles que pudieran venir embebidos en un mensaje."""
    if not texto:
        return ""
    return _PATRON_QUERY.sub(lambda m: f"{m.group(1)}=oculto", texto)


def nombre_seguro(texto: str, maximo: int = 120) -> str:
    """Nombre de archivo/carpeta sin separadores ni traversal."""
    limpio = (texto or "").replace("\x00", " ").strip()
    for caracter in ("/", "\\"):
        limpio = limpio.replace(caracter, "-")
    limpio = re.sub(r"\s+", " ", limpio).strip(" .")
    limpio = "".join(caracter for caracter in limpio if caracter.isprintable())
    if not limpio:
        limpio = "sin-nombre"
    if len(limpio) > maximo:
        limpio = limpio[:maximo].rstrip(" .")
    return limpio
