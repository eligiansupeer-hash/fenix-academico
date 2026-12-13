"""Perfiles declarativos: qué formato tiene el texto, no de qué cátedra viene.

El motor determinista (``parse.py``) no cambia. Lo que cambia es de dónde saca
el conocimiento del formato: de un perfil JSON pequeño, versionado y auditable,
elegido por el *fingerprint estructural* del texto.

Un perfil declara, no hardcodea:

- ``predicado``: subconjunto de claves del fingerprint que debe coincidir.
- ``reglas``: vocabulario de parseo (continuaciones, cortes, etc.).
- ``evidencia``: documentos que lo respaldan. Nunca condiciona su aplicación.

Ningún perfil agrupa por carrera, facultad, año ni cátedra: la libertad de
cátedra hace que el mismo año tenga muchos formatos distintos.
"""

from __future__ import annotations

import copy
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Se reutilizan regexes y helpers internos del parser a propósito: el
# fingerprint debe medir exactamente lo que mide el motor, y ``parse.py``
# está congelado durante este ciclo. No se reimplementa su vocabulario.
from . import parse as motor

__all__ = [
    "CLAVES_EVIDENCIA",
    "CLAVES_FINGERPRINT",
    "CLAVES_PERFIL",
    "Perfil",
    "PerfilInvalido",
    "cargar_de_texto",
    "cargar_directorio",
    "deduplicar",
    "elegir",
    "fingerprint",
    "guardar",
    "perfil_base",
    "serializar",
]

# Claves que produce ``fingerprint``. Un predicado solo puede usar estas.
CLAVES_FINGERPRINT: frozenset[str] = frozenset(
    {
        "contenedores",
        "numeracion_unidad",
        "numeracion_punto",
        "bibliografia_rotulos",
        "encabezados_mayusculas",
        "densidad",
    }
)
CLAVES_PERFIL: frozenset[str] = frozenset({"id", "version", "predicado", "reglas", "evidencia"})
CLAVES_EVIDENCIA: frozenset[str] = frozenset({"documentos", "gate_antes", "gate_despues"})

_ID_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# Código de lista al inicio de un rótulo ("5. BIBLIOGRAFÍA ESPECÍFICA.").
_CODIGO_ROTULO = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d{1,2})*[.)]?|[IVXLCDM]{1,6}[.)]|[-–—•*·])\s*",
    re.IGNORECASE,
)
_SIMBOLOS_VINETA = frozenset("✔✓⮚►•·◦*■□▪▫➢➤➔→")

# Nombre canónico (UNIDAD, BOLILLA, EJE TEMÁTICO...) por nombre o alias normalizado.
_NOMBRE_CANONICO = {
    motor.normalizar(nombre): spec.nombre
    for spec in motor.CONTENEDORES
    for nombre in (spec.nombre, *spec.alias)
}


class PerfilInvalido(ValueError):
    """El JSON no cumple el esquema mínimo de un perfil."""


# --------------------------------------------------------------------------- #
# Fingerprint estructural
# --------------------------------------------------------------------------- #


def _lineas(paginas: list[dict]) -> list[str]:
    """Líneas útiles del documento, con el mismo saneado y filtros del parser."""
    lineas: list[str] = []
    for bloque in paginas:
        for linea in motor.sanear_ocr(str(bloque.get("texto", ""))):
            if linea.strip() and not motor._PIE_PAGINA.fullmatch(linea):
                lineas.append(linea)
    return lineas


def _es_vineta(linea: str) -> bool:
    return bool(motor._VINETA_LINEA.match(linea)) or linea.strip() in _SIMBOLOS_VINETA


def _esquema_token(token: str) -> str:
    if token.isdigit():
        return "arabe"
    if token.isalpha() and all(c in "IVXLCDM" for c in token):
        return "romana"
    if len(token) == 1 and token.isalpha():
        return "letra"
    if token.isalpha():
        return "palabra"
    return "otra"


def _esquema_dominante(esquemas: list[str]) -> str:
    if not esquemas:
        return "ausente"
    conteo: dict[str, int] = {}
    for esquema in esquemas:
        conteo[esquema] = conteo.get(esquema, 0) + 1
    dominante = max(sorted(conteo), key=lambda e: conteo[e])
    if conteo[dominante] / len(esquemas) >= 0.75:
        return dominante
    return "mixta"


def _familia_letras(lineas: list[str]) -> bool:
    """Misma señal que usa ``parsear``: sin contenedores y >=3 secciones letradas."""
    if any(motor._MACRO.fullmatch(linea.strip()) for linea in lineas):
        return False
    return sum(1 for linea in lineas if motor._LETRA_UNIDAD.fullmatch(linea.strip())) >= 3


def _contenedores(
    lineas: list[str],
) -> tuple[list[str], dict[str, list[str]], list[bool]]:
    """Contenedores canónicos, sus tokens de numeración y si el rótulo va en mayúsculas."""
    por_nombre: dict[str, list[str]] = {}
    mayusculas: list[bool] = []
    for linea in lineas:
        match = motor._MACRO.fullmatch(linea.strip())
        if not match:
            continue
        nombre = match.group("nombre")
        titulo = motor.limpiar_titulo(match.group(3))
        # PARTE / SECCIÓN / CAPÍTULO solo valen con título propio (igual que el FSM).
        if motor.es_contenedor_debil(nombre) and not (
            titulo and titulo[0].isupper() and len(titulo) >= 3
        ):
            continue
        canonico = _NOMBRE_CANONICO.get(motor.normalizar(nombre), "UNIDAD")
        por_nombre.setdefault(canonico, []).append(match.group(2))
        mayusculas.append(motor._es_mayusculas(nombre))
    return sorted(por_nombre), por_nombre, mayusculas


def _esquema_unidad(por_nombre: dict[str, list[str]], lineas: list[str]) -> str:
    if por_nombre:
        # La numeración se mide sobre el contenedor dominante: un documento
        # puede numerar UNIDAD en árabe y NÚCLEO en romano sin ser "mixto".
        dominante = max(sorted(por_nombre), key=lambda nombre: len(por_nombre[nombre]))
        return _esquema_dominante([_esquema_token(t) for t in por_nombre[dominante]])
    if _familia_letras(lineas):
        return "letra"
    return "ausente"


def _marcadores_punto(lineas: list[str]) -> tuple[int, int]:
    """Conteo aproximado de marcadores decimales (``1.1``) y ordinales (``1.-``)."""
    decimal = ordinal = 0
    for linea in lineas:
        texto = linea.strip()
        if motor._DECIMAL.fullmatch(texto):
            decimal += 1
            continue
        match = motor._ORDINAL.fullmatch(texto)
        if not match:
            continue
        resto = match.group(3)
        # Descarta falsos positivos como "26.742, entre otras..." (el resto
        # empieza con dígito) y líneas sin título real.
        if resto and not resto[0].isdigit() and len(resto) >= 3:
            ordinal += 1
    return decimal, ordinal


def _esquema_punto(lineas: list[str], decimal: int, ordinal: int) -> str:
    total = decimal + ordinal
    if total >= 3:
        if decimal / total >= 0.75:
            return "decimal"
        if ordinal / total >= 0.75:
            return "ordinal"
        return "mixta"
    return "vineta" if any(_es_vineta(linea) for linea in lineas) else "ausente"


def _rotulo_bibliografia(linea: str) -> str | None:
    texto = linea.strip()
    if not (
        motor.es_rotulo_bibliografia_unidad(linea)
        or motor._BIB_SOLA.fullmatch(texto)
        or motor._BIB_GENERAL.fullmatch(texto)
    ):
        return None
    rotulo = motor.normalizar(_CODIGO_ROTULO.sub("", motor.texto_de_rotulo(linea)))
    return rotulo or None


def _bibliografia(lineas: list[str]) -> tuple[list[str], list[bool]]:
    rotulos: set[str] = set()
    mayusculas: list[bool] = []
    for linea in lineas:
        rotulo = _rotulo_bibliografia(linea)
        if rotulo is None:
            continue
        rotulos.add(rotulo)
        etiqueta = _CODIGO_ROTULO.sub("", motor.texto_de_rotulo(linea))
        mayusculas.append(motor._es_mayusculas(etiqueta))
    return sorted(rotulos), mayusculas


def fingerprint(paginas: list[dict]) -> dict:
    """Señales de formato del texto, deterministas y serializables a JSON.

    Dos documentos con el mismo formato producen el mismo fingerprint aunque
    sean de carreras, facultades o años distintos.
    """
    lineas = _lineas(paginas)
    contenedores, por_nombre, mayus_contenedor = _contenedores(lineas)
    decimal, ordinal = _marcadores_punto(lineas)
    esquema_punto = _esquema_punto(lineas, decimal, ordinal)
    rotulos, mayus_bibliografia = _bibliografia(lineas)
    vinetas = sum(1 for linea in lineas if _es_vineta(linea))
    paginas_utiles = max(len(paginas), 1)
    marcadores = decimal + ordinal

    mayusculas = mayus_contenedor + mayus_bibliografia
    return {
        "contenedores": contenedores,
        "numeracion_unidad": _esquema_unidad(por_nombre, lineas),
        "numeracion_punto": esquema_punto,
        "bibliografia_rotulos": rotulos,
        "encabezados_mayusculas": bool(mayusculas) and sum(mayusculas) / len(mayusculas) >= 0.5,
        "densidad": {
            "puntos_por_pagina": round(marcadores / paginas_utiles, 2),
            # Sin puntos numerados no hay ratio que medir (0.0, no un infinito).
            "vinetas_por_punto": round(vinetas / marcadores, 2)
            if marcadores and esquema_punto in {"decimal", "ordinal", "mixta"}
            else 0.0,
        },
    }


# --------------------------------------------------------------------------- #
# Perfil
# --------------------------------------------------------------------------- #


def _coincide(esperado: Any, real: Any) -> bool:
    """Subconjunto estructural: listas contienen, dicts contienen, escalares igualan."""
    if isinstance(esperado, bool):
        return isinstance(real, bool) and esperado is real
    if isinstance(esperado, Mapping):
        return isinstance(real, Mapping) and all(
            clave in real and _coincide(valor, real[clave]) for clave, valor in esperado.items()
        )
    if isinstance(esperado, (list, tuple)):
        if not isinstance(real, (list, tuple)):
            return False
        return all(any(_coincide(item, candidato) for candidato in real) for item in esperado)
    if isinstance(esperado, (int, float)):
        return isinstance(real, (int, float)) and not isinstance(real, bool) and esperado == real
    return esperado == real


@dataclass(frozen=True)
class Perfil:
    """Perfil declarativo. ``acepta`` evalúa solo las claves del predicado."""

    id: str
    version: int
    predicado: dict[str, Any]
    reglas: dict[str, Any]
    evidencia: dict[str, Any]

    def __post_init__(self) -> None:
        _validar_campos(self.id, self.version, self.predicado, self.reglas, self.evidencia)
        # Un perfil congelado no debe cambiar si el llamador muta los dicts de
        # entrada: el catálogo es determinista también en memoria.
        object.__setattr__(self, "predicado", copy.deepcopy(self.predicado))
        object.__setattr__(self, "reglas", copy.deepcopy(self.reglas))
        object.__setattr__(self, "evidencia", copy.deepcopy(self.evidencia))

    def acepta(self, fingerprint: Mapping[str, Any]) -> bool:
        """¿El fingerprint cumple el predicado? Claves ausentes del predicado se ignoran."""
        return all(
            clave in fingerprint and _coincide(valor, fingerprint[clave])
            for clave, valor in self.predicado.items()
        )


def _validar_campos(
    id_perfil: Any,
    version: Any,
    predicado: Any,
    reglas: Any,
    evidencia: Any,
) -> None:
    if not isinstance(id_perfil, str) or not _ID_VALIDO.fullmatch(id_perfil):
        raise PerfilInvalido(
            f"id inválido: {id_perfil!r} (solo letras, números, '.', '_' y '-')"
        )
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PerfilInvalido(f"version inválida: {version!r} (entero >= 1)")
    if not isinstance(predicado, dict):
        raise PerfilInvalido("predicado debe ser un objeto JSON")
    desconocidas = set(predicado) - CLAVES_FINGERPRINT
    if desconocidas:
        raise PerfilInvalido(f"predicado con claves desconocidas: {sorted(desconocidas)}")
    if not isinstance(reglas, dict):
        raise PerfilInvalido("reglas debe ser un objeto JSON")
    # El perfil base es el único sin reglas: es el comportamiento actual del
    # parser, no una declaración de formato.
    if not reglas and id_perfil != "base":
        raise PerfilInvalido("reglas debe ser un objeto JSON no vacío")
    if not isinstance(evidencia, dict):
        raise PerfilInvalido("evidencia debe ser un objeto JSON")
    desconocidas = set(evidencia) - CLAVES_EVIDENCIA
    if desconocidas:
        raise PerfilInvalido(f"evidencia con claves desconocidas: {sorted(desconocidas)}")
    documentos = evidencia.get("documentos")
    if not isinstance(documentos, list):
        raise PerfilInvalido("evidencia.documentos debe ser una lista")
    if any(not isinstance(documento, str) for documento in documentos):
        raise PerfilInvalido("evidencia.documentos debe contener solo strings")
    for clave in ("gate_antes", "gate_despues"):
        if clave in evidencia and not isinstance(evidencia[clave], dict):
            raise PerfilInvalido(f"evidencia.{clave} debe ser un objeto JSON")
    try:
        json.dumps(
            {"predicado": predicado, "reglas": reglas, "evidencia": evidencia},
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as error:
        raise PerfilInvalido(f"el perfil no es serializable a JSON: {error}") from error


# --------------------------------------------------------------------------- #
# Serialización y catálogo
# --------------------------------------------------------------------------- #


def _datos(perfil: Perfil) -> dict[str, Any]:
    return {
        "id": perfil.id,
        "version": perfil.version,
        "predicado": perfil.predicado,
        "reglas": perfil.reglas,
        "evidencia": perfil.evidencia,
    }


def serializar(perfil: Perfil) -> str:
    """JSON estable: mismo perfil -> mismo texto, con claves ordenadas."""
    return json.dumps(_datos(perfil), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def cargar_de_texto(texto: str) -> Perfil:
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as error:
        raise PerfilInvalido(f"JSON inválido: {error}") from error
    if not isinstance(datos, dict):
        raise PerfilInvalido("un perfil debe ser un objeto JSON")
    desconocidas = set(datos) - CLAVES_PERFIL
    if desconocidas:
        raise PerfilInvalido(f"claves desconocidas en el perfil: {sorted(desconocidas)}")
    faltantes = CLAVES_PERFIL - set(datos)
    if faltantes:
        raise PerfilInvalido(f"faltan claves obligatorias: {sorted(faltantes)}")
    return Perfil(
        id=datos["id"],
        version=datos["version"],
        predicado=datos["predicado"],
        reglas=datos["reglas"],
        evidencia=datos["evidencia"],
    )


def cargar_directorio(ruta: str | Path) -> list[Perfil]:
    """Carga los perfiles de un directorio, ordenados por ``id``.

    El directorio puede contener otros artefactos de modelo (pesos, bosques).
    Se cargan solo los JSON que declaran ``predicado`` y ``reglas``: es la
    marca de un perfil, no el nombre del archivo. Un JSON que declara esas
    claves y no valida sí es un error, no se saltea.
    """
    directorio = Path(ruta)
    if not directorio.is_dir():
        raise FileNotFoundError(f"no existe el directorio de perfiles: {directorio}")
    perfiles = []
    for archivo in sorted(directorio.glob("*.json")):
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        if not isinstance(datos, dict) or "predicado" not in datos or "reglas" not in datos:
            continue
        perfiles.append(cargar_de_texto(archivo.read_text(encoding="utf-8")))
    return sorted(perfiles, key=lambda perfil: (perfil.id, serializar(perfil)))


def guardar(perfil: Perfil, ruta: str | Path) -> Path:
    """Guarda un perfil validado. Si ``ruta`` es un directorio, usa ``<id>.json``.

    La escritura es atómica (archivo temporal + ``os.replace``): un corte no
    deja un JSON a medio escribir en el catálogo.
    """
    _validar_campos(perfil.id, perfil.version, perfil.predicado, perfil.reglas, perfil.evidencia)
    destino = Path(ruta)
    if destino.is_dir():
        destino = destino / f"{perfil.id}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_text(serializar(perfil), encoding="utf-8")
    os.replace(temporal, destino)
    return destino


def _clave_equivalencia(perfil: Perfil) -> str:
    return json.dumps(
        {"predicado": perfil.predicado, "reglas": perfil.reglas},
        ensure_ascii=False,
        sort_keys=True,
    )


def deduplicar(perfiles: list[Perfil]) -> list[Perfil]:
    """Fusiona perfiles con el mismo predicado y las mismas reglas.

    La evidencia se suma (documentos como unión ordenada). El resultado no
    depende del orden de entrada: gana el ``id`` ascendente y la versión mayor;
    las demás claves de ``evidencia`` se toman del ``id`` ascendente.
    """
    grupos: dict[str, list[Perfil]] = {}
    for perfil in sorted(perfiles, key=lambda p: (p.id, _clave_equivalencia(p))):
        grupos.setdefault(_clave_equivalencia(perfil), []).append(perfil)

    fusionados: list[Perfil] = []
    for grupo in grupos.values():
        primero = grupo[0]
        if len(grupo) == 1:
            fusionados.append(primero)
            continue
        documentos = sorted({documento for p in grupo for documento in p.evidencia["documentos"]})
        evidencia = dict(primero.evidencia)
        evidencia["documentos"] = documentos
        for perfil in grupo[1:]:
            for clave, valor in perfil.evidencia.items():
                if clave != "documentos":
                    evidencia.setdefault(clave, valor)
        fusionados.append(
            Perfil(
                id=primero.id,
                version=max(p.version for p in grupo),
                predicado=dict(primero.predicado),
                reglas=dict(primero.reglas),
                evidencia=evidencia,
            )
        )
    return sorted(fusionados, key=lambda perfil: (perfil.id, serializar(perfil)))


def elegir(fingerprint: Mapping[str, Any], perfiles: list[Perfil]) -> Perfil | None:
    """El perfil más específico que acepta el fingerprint (empate: id ascendente)."""
    candidatos = [perfil for perfil in perfiles if perfil.acepta(fingerprint)]
    if not candidatos:
        return None
    return min(
        candidatos,
        key=lambda perfil: (-len(perfil.predicado), perfil.id, serializar(perfil)),
    )


def perfil_base() -> Perfil:
    """Perfil vacío: predicado sin claves y reglas sin declarar = parser actual."""
    return Perfil(id="base", version=1, predicado={}, reglas={}, evidencia={"documentos": []})
