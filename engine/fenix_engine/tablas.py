"""Reglas deterministas para filas de tabla y cronogramas (F10).

Una fila de cronograma o tabla nunca es un punto curricular: se detecta por
fechas, columnas separadas o encabezados de cronograma y se envía a
``descartado`` con motivo explícito ``tabla_cronograma`` / ``fila_tabla``. El
texto se conserva completo; no se inventa prosa ni se borra la fila.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .parse import normalizar

__all__ = ["detectar_tablas", "motivo_fila"]

_FECHA = re.compile(
    r"\b(?:\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?|"
    r"(?:ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)[a-z]*\.?\s+\d{1,2}|"
    r"\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|octubre|noviembre|diciembre)|semana\s+\d{1,2})\b",
    re.IGNORECASE,
)
_ENCABEZADO_CRONO = re.compile(
    r"^\s*(?:cronograma|calendario)(?:\s+de\s+(?:actividades|clases|trabajos))?\b"
    r"|^\s*(?:fecha|semana|fechas)\s+(?:actividad|tema|contenido|unidad)\b"
    r"|^\s*(?:actividad|tema|contenido|unidad)\s+(?:fecha|semana|fechas)\b",
    re.IGNORECASE,
)
_COLUMNAS = re.compile(r"(?:\t|\s{2,}|\s*\|\s*)")
_DOCENTE = re.compile(
    r"^\s*(?:profesor(?:a)?\s+(?:titular|adjunt[oa]|asociad[oa])|"
    r"jefe\s+de\s+trabajos?\s+pr[aá]cticos?|equipo\s+docente|"
    r"docente\s+responsable)\s*[:.]?",
    re.IGNORECASE,
)


def _celdas(texto: str) -> list[str]:
    return [celda.strip() for celda in _COLUMNAS.split(texto) if celda.strip()]


def motivo_fila(texto: Any, *, en_cronograma: bool = False) -> str | None:
    """Motivo por el que una línea es tabla/cronograma/metadato docente."""
    limpio = str(texto or "").strip()
    if not limpio:
        return None
    if _ENCABEZADO_CRONO.match(limpio):
        return "tabla_cronograma"
    if _DOCENTE.match(limpio):
        return "metadato_docente"
    celdas = _celdas(limpio)
    tiene_fecha = bool(_FECHA.search(limpio))
    tiene_columnas = len(celdas) >= 2 and (celdas != [limpio])
    if tiene_fecha and (tiene_columnas or en_cronograma or len(limpio.split()) >= 3):
        if en_cronograma or re.search(r"\bsemana\s+\d", limpio, re.IGNORECASE):
            return "tabla_cronograma"
        return "fila_tabla"
    if tiene_columnas and len(celdas) >= 3 and any(
        any(caracter.isdigit() for caracter in celda) for celda in celdas
    ):
        return "fila_tabla"
    if en_cronograma and tiene_fecha:
        return "tabla_cronograma"
    return None


def detectar_tablas(lineas: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Devuelve filas detectadas con ``indice``, ``pagina``, ``texto``, ``motivo``.

    Determinista y sin mutar la entrada. Un encabezado de cronograma abre bloque
    hasta la próxima línea sin fecha ni columnas de tabla (como máximo 60
    líneas, para no comerse el documento si falta un cierre explícito).
    """
    hallazgos: list[dict[str, Any]] = []
    en_cronograma = False
    restantes = 0
    for posicion, linea in enumerate(lineas):
        if not isinstance(linea, Mapping):
            continue
        texto = str(linea.get("texto") or "").strip()
        if not texto:
            continue
        indice = linea.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        if _ENCABEZADO_CRONO.match(texto):
            en_cronograma = True
            restantes = 60
            motivo = "tabla_cronograma"
        else:
            motivo = motivo_fila(texto, en_cronograma=en_cronograma)
        if motivo is None:
            if en_cronograma and restantes > 0:
                # Una línea en prosa dentro del cronograma no necesariamente es
                # tabla; si no tiene fecha/columnas, el bloque se cierra.
                if normalizar(texto).startswith(("unidad", "bibliograf", "objetiv")):
                    en_cronograma = False
                    restantes = 0
                else:
                    restantes -= 1
            continue
        hallazgos.append(
            {
                "indice": indice,
                "pagina": linea.get("pagina"),
                "texto": texto,
                "motivo": motivo,
                "seccion": "tabla",
            }
        )
        if en_cronograma:
            restantes -= 1
            if restantes <= 0:
                en_cronograma = False
    return hallazgos
