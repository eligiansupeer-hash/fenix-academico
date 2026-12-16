"""Catálogo global de categorías libres de tarjetas (contenido y estructura).

Se guarda en ``$FENIX_HOME/categorias.json``. Las categorías base viven en el
código; las creadas por la humana se agregan una sola vez y quedan disponibles
para todos los documentos sin hardcodear cátedras ni carreras.
"""

from __future__ import annotations

import json
import re
import unicodedata

from .paths import raiz

CATEGORIAS_CONOCIDAS = {
    "contenido": (
        "unidad",
        "bolilla",
        "eje",
        "núcleo",
        "bloque temático",
        "bloque",
        "capítulo",
        "guía",
        "punto",
        "subpunto",
        "contenido",
        "otro",
    ),
    "estructura": (
        "TÍTULO",
        "SUBTÍTULO",
        "BLOQUE DE TEXTO NARRATIVO",
        "SECCIÓN",
        "SUBSECCIÓN",
        "APARTADO",
        "SUBAPARTADO",
        "EPÍGRAFE",
        "SUBEPÍGRAFE",
        "INCISO",
        "SUBINCISO",
        "PÁRRAFO",
        "SUBPÁRRAFO",
        "ENCABEZADO",
        "PIE DE PÁGINA",
    ),
}


def _clave(texto: object) -> str:
    cadena = unicodedata.normalize("NFKD", str(texto or ""))
    cadena = "".join(c for c in cadena if not unicodedata.combining(c))
    cadena = re.sub(r"[^a-z0-9]+", " ", cadena.lower())
    return " ".join(cadena.split())


def clave_categoria(valor: object) -> str:
    return _clave(valor)


def limpiar_categoria(valor: object) -> str:
    return " ".join(str(valor or "").split())


def ruta_catalogo(home=None):
    base = raiz() if home is None else home
    from pathlib import Path

    return Path(base) / "categorias.json"


def cargar_catalogo(home=None) -> dict[str, list[str]]:
    """Devuelve las categorías base + las creadas por la humana."""
    salida = {ambito: list(valores) for ambito, valores in CATEGORIAS_CONOCIDAS.items()}
    ruta = ruta_catalogo(home)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return salida
    if not isinstance(datos, dict):
        return salida
    for ambito in ("contenido", "estructura"):
        extra = datos.get(ambito)
        if not isinstance(extra, list):
            continue
        vistos = {_clave(item) for item in salida[ambito]}
        for item in extra:
            etiqueta = limpiar_categoria(item)
            clave = _clave(etiqueta)
            if not clave or clave in vistos:
                continue
            vistos.add(clave)
            salida[ambito].append(etiqueta)
    return salida


def etiquetas_categoria(ambito: str, home=None) -> list[str]:
    if ambito not in CATEGORIAS_CONOCIDAS:
        return []
    return cargar_catalogo(home).get(ambito, [])


def registrar_categoria(etiqueta: object, ambito: str = "estructura", home=None) -> str:
    """Agrega una categoría nueva al catálogo si no existe y devuelve su texto.

    Preserva la primera forma visible escrita por la humana; compara sin
    acentos/mayúsculas/espacios repetidos para no duplicar variantes.
    """
    limpia = limpiar_categoria(etiqueta)
    if not limpia or ambito not in CATEGORIAS_CONOCIDAS:
        return limpia
    catalogo = cargar_catalogo(home)
    existente = next(
        (item for item in catalogo[ambito] if _clave(item) == _clave(limpia)),
        None,
    )
    if existente is not None:
        return existente
    existente_otro = next(
        (
            item
            for otro in ("contenido", "estructura")
            if otro != ambito
            for item in catalogo[otro]
            if _clave(item) == _clave(limpia)
        ),
        None,
    )
    if existente_otro is not None and ambito == "estructura":
        # Una categoría de contenido conocida que se usa como estructura se
        # agrega igual al ámbito estructural (doble categoría legítima).
        pass
    ruta = ruta_catalogo(home)
    datos = {}
    try:
        cargado = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(cargado, dict):
            datos = cargado
    except (OSError, ValueError):
        datos = {}
    datos["version"] = 1
    lista = datos.get(ambito)
    if not isinstance(lista, list):
        lista = []
    if not any(_clave(item) == _clave(limpia) for item in lista):
        lista.append(limpia)
    datos[ambito] = lista
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return limpia
