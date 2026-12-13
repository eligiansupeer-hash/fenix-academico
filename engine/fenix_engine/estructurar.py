"""Decodificador con restricciones: de líneas clasificadas a estructura curricular.

Entrada: las líneas del documento en el orden del texto (``texto``, ``pagina``,
``indice``) y la clase que decidió el clasificador para cada una
(``contenedor``, ``punto``, ``cita``, ``prosa`` o ``ruido``).

Salida: el mismo esquema que ``parse.py`` (unidad: ``numero``, ``titulo``,
``etiqueta``, ``pagina``, ``puntos``; punto: ``codigo``, ``titulo``, ``pagina``,
``cuerpo``), más los índices de línea, para poder comparar los dos caminos.

El decodificador obedece reglas duras y no adivina en silencio:

* una ``prosa`` sin punto abierto va al cuerpo de la unidad (no abre punto);
* una ``cita`` nunca abre punto;
* un ``ruido`` va a ``descartado`` con motivo;
* una línea huérfana (antes de la primera unidad) va al preámbulo.

Los números se decodifican con el vocabulario del motor (``parse.py``), que se
importa pero no se modifica. Cuando una clase no se puede decodificar (un punto
sin numeral, un contenedor sin número), se usa un ordinal derivado del contexto:
la estructura existe igual y la anomalía queda para ``reparar.verificar``, no se
corrige acá.

Determinista y puro: sin I/O y sin estado global mutable.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .parse import a_entero, colapsar, limpiar_titulo

__all__ = ["CLASES", "estructurar"]

CLASES: frozenset[str] = frozenset({"contenedor", "punto", "cita", "prosa", "ruido"})

# --------------------------------------------------------------------------- #
# Decodificación de contenedores (unidades)
# --------------------------------------------------------------------------- #

_ETIQUETAS = (
    r"UNIDAD(?:\s+TEM[AÁ]TICA)?S?"
    r"|N[ÚU]CLEO(?:\s+PROBL[EÉ]MICO)?S?"
    r"|EJE(?:\s+TEM[AÁ]TICO)?S?"
    r"|BOLILLA(?:S)?|M[ÓO]DULO(?:S)?|BLOQUE(?:S)?|TEMA(?:S)?|PARTE(?:S)?"
    r"|SECCI[ÓO]N|SECCIONES|CAP[ÍI]TULO(?:S)?"
)

# "UNIDAD III", "BOLILLA 2.", "NÚCLEO PROBLÉMICO N° 1: ..."
_CONTENEDOR = re.compile(
    r"^\s*(?:(?:\d{1,2}\s*[.)\-]\s*)?)"
    r"(?P<nombre>" + _ETIQUETAS + r")\b"
    r"\s*(?:N\s*[°ºo\.]?\s*)?"
    r"(?P<numero>[IVXLCDM]{1,6}|\d{1,2}|(?-i:[A-Z])(?=[\.\:\-\s]|$))"
    r"\s*[.:\-–—]?\s*"
    r"(?P<titulo>.*)$",
    re.IGNORECASE,
)

# Contenedor sin número ("UNIDAD", "BOLILLA: ..."): el ordinal se deriva.
_CONTENEDOR_SIN_NUMERO = re.compile(
    r"^\s*(?P<nombre>" + _ETIQUETAS + r")\b\s*[.:\-–—]?\s*(?P<titulo>.*)$",
    re.IGNORECASE,
)

# Familia letrada sin palabra contenedora: "A - Introducción".
_LETRA_UNIDAD = re.compile(r"^\s*(?P<letra>[A-Z])\s*[-–—]\s+(?P<titulo>.+)$")

# --------------------------------------------------------------------------- #
# Decodificación de puntos
# --------------------------------------------------------------------------- #

_DECIMAL = re.compile(
    r"^\s*(?:TEMA|PUNTO|SUBTEMA|CONTENIDO|APARTADO)?\s*"
    r"(?P<codigo>\d{1,2}(?:\.\d{1,2}){1,3})\s*[.)\-–—:\s]+\s*(?P<titulo>.+)$",
    re.IGNORECASE,
)
_ORDINAL_NUM = re.compile(
    r"^\s*(?:TEMA|PUNTO|SUBTEMA|CONTENIDO|APARTADO)?\s*"
    r"(?P<numero>\d{1,2})\s*[.)\-–—:\s]+\s*(?P<titulo>.+)$",
    re.IGNORECASE,
)
_LETRA_PUNTO = re.compile(
    r"^\s*(?P<letra>[a-zA-Z])\s*[.)\-–—]+\s+(?P<titulo>.+)$"
)

# Alcance declarado en el texto de la cita ("Bibliografía del punto 1.2").
_ALCANCE_TEXTO = re.compile(
    r"\b(?:punto|unidad|n[úu]cleo|bolilla)\s+(?:n[°º.]?\s*)?"
    r"(?P<codigo>\d{1,2}(?:[.][0-9a-zA-Z]{1,3})*)",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Entrada: ordenar y resolver la clase de cada línea
# --------------------------------------------------------------------------- #


def _valor_de_clase(item: Any) -> str | None:
    if isinstance(item, str):
        return item
    if isinstance(item, Mapping):
        for clave in ("clase", "etiqueta", "label"):
            valor = item.get(clave)
            if isinstance(valor, str) and valor.strip():
                return valor
    return None


def _mapas_de_clases(clases: Sequence[Any] | None) -> tuple[dict[Any, str], dict[int, str]]:
    """Índice de clases por ``indice`` y por posición (respaldo posicional)."""
    por_indice: dict[Any, str] = {}
    por_posicion: dict[int, str] = {}
    for posicion, item in enumerate(clases or []):
        valor = _valor_de_clase(item)
        if valor is None:
            continue
        valor = valor.strip().lower()
        por_posicion[posicion] = valor
        if isinstance(item, Mapping) and "indice" in item:
            por_indice[item["indice"]] = valor
    return por_indice, por_posicion


def _filas(
    lineas: Sequence[Mapping[str, Any]], clases: Sequence[Any] | None
) -> list[dict[str, Any]]:
    """Líneas con clase resuelta, en orden de texto y sin líneas vacías."""
    if not isinstance(lineas, Sequence):
        raise TypeError("lineas debe ser una secuencia de dicts")
    por_indice, por_posicion = _mapas_de_clases(clases)
    filas: list[dict[str, Any]] = []
    for posicion, linea in enumerate(lineas):
        if not isinstance(linea, Mapping):
            raise TypeError("cada línea debe ser un dict")
        texto = str(linea.get("texto") or "")
        if not texto.strip():
            continue
        clase = _valor_de_clase(linea) or por_indice.get(linea.get("indice")) or por_posicion.get(
            posicion
        )
        if clase is None:
            raise ValueError(f"línea {posicion} sin clase decidida")
        clase = clase.strip().lower()
        if clase not in CLASES:
            raise ValueError(f"clase desconocida {clase!r} en la línea {posicion}")
        indice = linea.get("indice")
        explicito = isinstance(indice, int)
        if not explicito:
            indice = posicion
        fila = {
            "indice": indice,
            "pagina": linea.get("pagina"),
            "texto": texto,
            "clase": clase,
            "_explicito": explicito,
        }
        if linea.get("motivo"):
            fila["motivo"] = str(linea["motivo"])
        if linea.get("alcance") is not None:
            fila["alcance"] = linea["alcance"]
        filas.append(fila)

    # El texto manda: si todas las líneas traen índice explícito, se ordena por
    # él (la entrada puede venir agrupada por página, no por flujo).
    if filas and all(fila["_explicito"] for fila in filas):
        filas.sort(key=lambda fila: fila["indice"])
    for fila in filas:
        del fila["_explicito"]
    return filas


# --------------------------------------------------------------------------- #
# Vocabulario de números
# --------------------------------------------------------------------------- #


def _decodificar_unidad(texto: str, ordinal: int) -> tuple[int, str, str]:
    """``(numero, etiqueta, titulo)`` de una línea clasificada ``contenedor``."""
    limpio = colapsar(texto)
    m = _CONTENEDOR.fullmatch(limpio)
    if m:
        nombre = m.group("nombre").upper()
        token = m.group("numero").upper()
        numero = a_entero(token, ordinal)
        titulo = limpiar_titulo(m.group("titulo"))
        return numero, f"{nombre} {token}", titulo

    m = _LETRA_UNIDAD.fullmatch(limpio)
    if m and len(m.group("titulo")) < 100:
        letra = m.group("letra").upper()
        numero = a_entero(letra, ordinal)
        return numero, f"SECCIÓN {letra}", limpiar_titulo(m.group("titulo"))

    m = _CONTENEDOR_SIN_NUMERO.fullmatch(limpio)
    if m:
        nombre = m.group("nombre").upper()
        return ordinal, f"{nombre} {ordinal}", limpiar_titulo(m.group("titulo"))

    return ordinal, f"UNIDAD {ordinal}", limpiar_titulo(limpio)


def _decodificar_punto(texto: str, numero_unidad: Any, ordinal: int) -> tuple[str, str]:
    """``(codigo, titulo)`` de una línea clasificada ``punto``."""
    limpio = colapsar(texto)
    m = _DECIMAL.fullmatch(limpio)
    if m:
        return m.group("codigo"), limpiar_titulo(m.group("titulo"))
    m = _ORDINAL_NUM.fullmatch(limpio)
    if m:
        return f"{numero_unidad}.{int(m.group('numero'))}", limpiar_titulo(m.group("titulo"))
    m = _LETRA_PUNTO.fullmatch(limpio)
    if m:
        return f"{numero_unidad}.{m.group('letra').lower()}", limpiar_titulo(m.group("titulo"))
    # Sin numeral: la clase manda y el código se deriva de la posición. Queda
    # marcado para que ``verificar`` lo compare, no se inventa un título.
    return f"{numero_unidad}.{ordinal}", limpiar_titulo(limpio)


def _alcance(fila: Mapping[str, Any], texto: str) -> dict[str, Any] | None:
    """Alcance declarado de una cita, si el documento lo declara."""
    alcance = fila.get("alcance")
    if isinstance(alcance, dict):
        tipo = alcance.get("tipo")
        if tipo:
            return {"tipo": str(tipo), "codigo": alcance.get("codigo")}
    elif isinstance(alcance, str) and alcance.strip():
        return {"tipo": alcance.strip(), "codigo": None}
    m = _ALCANCE_TEXTO.search(texto)
    if m:
        return {"tipo": "punto", "codigo": m.group("codigo"), "origen": "texto"}
    return None


def _agregar(nodo: dict[str, Any], campo: str, texto: str) -> None:
    """Agrega una línea al cuerpo del nodo conservando el salto (trazabilidad)."""
    limpio = colapsar(texto)
    actual = nodo.get(campo) or ""
    nodo[campo] = f"{actual}\n{limpio}" if actual else limpio


def _huerfano(fila: Mapping[str, Any], motivo: str) -> dict[str, Any]:
    return {
        "indice": fila["indice"],
        "pagina": fila.get("pagina"),
        "texto": colapsar(fila["texto"]),
        "motivo": motivo,
    }


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #


def estructurar(
    lineas: Sequence[Mapping[str, Any]],
    clases: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Decodifica líneas clasificadas en ``unidades``, ``puntos``, ``citas`` y ``descartado``.

    ``lineas``: dicts con ``texto``, ``pagina`` e ``indice`` (la clase puede venir
    en la misma línea, en ``lineas[i]["clase"]``, o en ``clases``).
    ``clases``: lista paralela (strings o dicts con ``indice`` + ``clase``).

    Devuelve ``{"unidades": [...], "puntos": [...], "citas": [...],
    "descartado": [...], "preambulo": [...]}``. La lista plana ``puntos``
    contiene los mismos objetos que cuelgan de cada unidad (vista de lectura,
    no una copia), para comparar con ``parse.py`` sin recorrer el árbol.

    En las citas, ``unidad`` y ``punto`` son **contexto posicional** (dónde
    apareció la línea). El alcance que el documento declara va en ``alcance``;
    solo ese campo puede asignar una cita a un punto o unidad (§10.2.5).
    """
    filas = _filas(lineas, clases)
    resultado: dict[str, Any] = {
        "unidades": [],
        "puntos": [],
        "citas": [],
        "descartado": [],
        "preambulo": [],
    }
    unidad: dict[str, Any] | None = None
    punto: dict[str, Any] | None = None

    for fila in filas:
        texto = fila["texto"]
        clase = fila["clase"]

        if clase == "contenedor":
            numero, etiqueta, titulo = _decodificar_unidad(texto, len(resultado["unidades"]) + 1)
            unidad = {
                "numero": numero,
                "titulo": titulo,
                "etiqueta": etiqueta,
                "pagina": fila.get("pagina"),
                "indice": fila["indice"],
                "cuerpo": "",
                "puntos": [],
            }
            resultado["unidades"].append(unidad)
            punto = None
            continue

        if clase == "punto":
            if unidad is None:
                resultado["preambulo"].append(_huerfano(fila, "punto_sin_unidad"))
                continue
            codigo, titulo = _decodificar_punto(
                texto, unidad["numero"], len(unidad["puntos"]) + 1
            )
            punto = {
                "codigo": codigo,
                "titulo": titulo,
                "pagina": fila.get("pagina"),
                "indice": fila["indice"],
                "cuerpo": "",
            }
            unidad["puntos"].append(punto)
            resultado["puntos"].append(punto)
            continue

        if clase == "cita":
            resultado["citas"].append(
                {
                    "indice": fila["indice"],
                    "pagina": fila.get("pagina"),
                    "texto": colapsar(texto),
                    "unidad": unidad["numero"] if unidad is not None else None,
                    "punto": punto["codigo"] if punto is not None else None,
                    "alcance": _alcance(fila, texto),
                }
            )
            # Una cita nunca abre punto: el punto abierto (si lo hay) sigue siéndolo.
            continue

        if clase == "prosa":
            if punto is not None:
                _agregar(punto, "cuerpo", texto)
            elif unidad is not None:
                _agregar(unidad, "cuerpo", texto)
            else:
                resultado["preambulo"].append(_huerfano(fila, "prosa_sin_unidad"))
            continue

        # clase == "ruido": se conserva con motivo explícito, nunca se borra.
        descartado = _huerfano(fila, fila.get("motivo") or "ruido")
        resultado["descartado"].append(descartado)

    return resultado
