"""Bosque de árboles débiles: el decodificador conexionista de la ingesta.

Una neurona sola no decide: puntúa. Este módulo implementa el segundo
decodificador de §10.1: árboles de decisión **débiles** (una conjunción corta
de condiciones sobre features de forma) que votan con pesos calibrados. Cada
árbol se puede leer en una frase y su aporte se puede rastrear hasta el peso
que lo causó.

Reglas del diseño:

- No hay aprendizaje en runtime. El bosque vive en ``profiles/bosque.json``,
  versionado, con ``provenance`` y una explicación de una línea por árbol.
- La suma ponderada de los árboles que disparan se pasa por una sigmoide. Sin
  árboles que disparen, la clase queda en ``0.5``: "no sé", no "no es".
- El margen de una clase es su ventaja sobre la mejor clase rival. ``confianza``
  se abstiene si esa ventaja es menor a ``umbral_margen`` o si el ganador no
  supera ``umbral_score``.
- Todo es determinista: mismo bosque y mismas features producen el mismo
  resultado, sin importar el orden en que lleguen.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Las clases y las features son las del diseño §9.1/§9.2: no se inventa un
# vocabulario paralelo. ``senales`` es el otro decodificador y comparte este.
from .senales import CLASES, CLASES_SALIDA, FEATURES

__all__ = [
    "CLAVES_BOSQUE",
    "CLAVES_CONDICION",
    "CLAVES_PROVENANCE",
    "OPS",
    "RUTA_BOSQUE",
    "UMBRAL_MARGEN",
    "UMBRAL_SCORE",
    "Arbol",
    "Bosque",
    "BosqueInvalido",
    "Condicion",
    "cargar_bosque",
    "confianza",
    "guardar_bosque",
    "serializar_bosque",
]

# ``profiles/`` viaja con el repo: el bosque no depende del estado de la máquina.
RUTA_BOSQUE = Path(__file__).resolve().parents[2] / "profiles" / "bosque.json"

OPS = (">=", "<=", "in", "==")
CLAVES_ARBOL: frozenset[str] = frozenset({"id", "clase", "peso", "condiciones"})
CLAVES_CONDICION: frozenset[str] = frozenset({"feature", "op", "valor"})
CLAVES_BOSQUE: frozenset[str] = frozenset({"version", "arboles", "documentacion", "provenance"})
CLAVES_PROVENANCE: frozenset[str] = frozenset(
    {"calibrado", "fecha", "documentos", "f1", "commit_parser"}
)

# Un árbol fuerte (peso ~1.2) da sigmoide(1.2) ≈ 0.77 y 0.27 de ventaja sobre
# el 0.5 neutro. Con 0.15 de margen exigimos algo más que "una regla disparó";
# con 0.60 de score exigimos que al menos un árbol lo haya hecho.
UMBRAL_MARGEN = 0.15
UMBRAL_SCORE = 0.60

_TOLERANCIA = 1e-9
_ID_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class BosqueInvalido(ValueError):
    """El JSON del bosque no cumple el esquema o no se puede auditar."""


# --------------------------------------------------------------------------- #
# Condiciones y árboles
# --------------------------------------------------------------------------- #


def _numero(valor: object, defecto: float = 0.0) -> float:
    try:
        numero = float(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return defecto
    return numero if math.isfinite(numero) else defecto


def _igual(real: object, esperado: object) -> bool:
    """Igualdad con tolerancia numérica; ``True`` y ``1.0`` no se confunden."""
    if isinstance(esperado, bool) or isinstance(real, bool):
        return isinstance(esperado, bool) and isinstance(real, bool) and esperado is real
    if isinstance(real, (int, float)) and isinstance(esperado, (int, float)):
        return abs(float(real) - float(esperado)) <= _TOLERANCIA
    return real == esperado


@dataclass(frozen=True)
class Condicion:
    """Una prueba sobre una feature: ``feature op valor``."""

    feature: str
    op: str
    valor: Any

    def evalua(self, features: Mapping[str, Any]) -> bool:
        """¿La feature cumple la condición? Una feature ausente nunca dispara."""
        if self.feature not in features:
            return False
        real = features[self.feature]
        if self.op == ">=":
            return (
                not isinstance(real, bool)
                and isinstance(real, (int, float))
                and math.isfinite(float(real))
                and float(real) >= float(self.valor)
            )
        if self.op == "<=":
            return (
                not isinstance(real, bool)
                and isinstance(real, (int, float))
                and math.isfinite(float(real))
                and float(real) <= float(self.valor)
            )
        if self.op == "==":
            return _igual(real, self.valor)
        # ``in``: la feature es uno de los valores declarados (con tolerancia).
        return any(_igual(real, candidato) for candidato in self.valor)

    def a_datos(self) -> dict[str, Any]:
        return {"feature": self.feature, "op": self.op, "valor": self.valor}

    @classmethod
    def desde_datos(cls, datos: object, contexto: str) -> Condicion:
        if not isinstance(datos, Mapping):
            raise BosqueInvalido(f"{contexto}: la condición debe ser un objeto JSON")
        faltantes = CLAVES_CONDICION - set(datos)
        if faltantes:
            raise BosqueInvalido(f"{contexto}: condición incompleta, faltan {sorted(faltantes)}")
        desconocidas = set(datos) - CLAVES_CONDICION
        if desconocidas:
            raise BosqueInvalido(
                f"{contexto}: condición con claves desconocidas {sorted(desconocidas)}"
            )
        feature = datos["feature"]
        if feature not in FEATURES:
            raise BosqueInvalido(f"{contexto}: feature desconocida {feature!r}")
        op = datos["op"]
        if op not in OPS:
            raise BosqueInvalido(f"{contexto}: operador desconocido {op!r} (usar {list(OPS)})")
        valor = datos["valor"]
        if op == "in":
            if not isinstance(valor, (list, tuple)) or not valor:
                raise BosqueInvalido(f"{contexto}: 'in' espera una lista no vacía")
            for candidato in valor:
                _validar_escalar(candidato, f"{contexto}: valor de 'in'")
        elif op == "==":
            _validar_escalar(valor, f"{contexto}: valor de '=='")
        else:
            if isinstance(valor, bool) or not isinstance(valor, (int, float)):
                raise BosqueInvalido(f"{contexto}: {op!r} espera un número")
            if not math.isfinite(float(valor)):
                raise BosqueInvalido(f"{contexto}: {op!r} espera un número finito")
        return cls(feature=feature, op=op, valor=list(valor) if op == "in" else valor)


def _validar_escalar(valor: object, contexto: str) -> None:
    if isinstance(valor, bool) or isinstance(valor, str):
        return
    if isinstance(valor, (int, float)) and math.isfinite(float(valor)):
        return
    raise BosqueInvalido(f"{contexto}: se esperaba un escalar JSON finito, no {valor!r}")


@dataclass(frozen=True)
class Arbol:
    """Conjunción de condiciones que vota por una clase con un peso.

    ``peso`` puede ser negativo (un árbol que resta, p. ej. "mucho texto" para
    descartar un título), pero no cero: un voto nulo no se explica ni se audita.
    """

    id: str
    clase: str
    peso: float
    condiciones: tuple[Condicion, ...]

    def dispara(self, features: Mapping[str, Any]) -> bool:
        """Todas las condiciones deben cumplirse (AND). Sin condiciones, no dispara."""
        return bool(self.condiciones) and all(
            condicion.evalua(features) for condicion in self.condiciones
        )

    def a_datos(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "clase": self.clase,
            "peso": self.peso,
            "condiciones": [condicion.a_datos() for condicion in self.condiciones],
        }

    @classmethod
    def desde_datos(cls, datos: object) -> Arbol:
        if not isinstance(datos, Mapping):
            raise BosqueInvalido("cada árbol debe ser un objeto JSON")
        faltantes = CLAVES_ARBOL - set(datos)
        if faltantes:
            raise BosqueInvalido(f"árbol incompleto, faltan claves {sorted(faltantes)}")
        desconocidas = set(datos) - CLAVES_ARBOL
        if desconocidas:
            raise BosqueInvalido(f"árbol con claves desconocidas {sorted(desconocidas)}")
        id_arbol = datos["id"]
        if not isinstance(id_arbol, str) or not _ID_VALIDO.fullmatch(id_arbol):
            raise BosqueInvalido(f"id de árbol inválido: {id_arbol!r}")
        clase = datos["clase"]
        if clase not in CLASES:
            raise BosqueInvalido(f"{id_arbol}: clase desconocida {clase!r} (usar {list(CLASES)})")
        peso = datos["peso"]
        if isinstance(peso, bool) or not isinstance(peso, (int, float)):
            raise BosqueInvalido(f"{id_arbol}: 'peso' debe ser numérico")
        if not math.isfinite(float(peso)) or float(peso) == 0.0:
            raise BosqueInvalido(f"{id_arbol}: 'peso' debe ser finito y distinto de cero")
        condiciones = datos["condiciones"]
        if not isinstance(condiciones, (list, tuple)) or not condiciones:
            raise BosqueInvalido(f"{id_arbol}: 'condiciones' debe ser una lista no vacía")
        return cls(
            id=id_arbol,
            clase=clase,
            peso=float(peso),
            condiciones=tuple(
                Condicion.desde_datos(condicion, id_arbol) for condicion in condiciones
            ),
        )


# --------------------------------------------------------------------------- #
# Bosque
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Bosque:
    """Colección de árboles por clase, con documentación y provenance."""

    version: int
    arboles: tuple[Arbol, ...]
    documentacion: dict[str, str]
    provenance: dict[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "arboles", tuple(self.arboles))
        object.__setattr__(self, "documentacion", copy.deepcopy(dict(self.documentacion)))
        object.__setattr__(self, "provenance", copy.deepcopy(dict(self.provenance)))
        _validar_bosque(
            self.version, self.arboles, self.documentacion, self.provenance
        )

    def votar(self, features: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """Puntúa cada clase sumando los pesos de sus árboles que disparan.

        Devuelve, por clase, ``score`` (sigmoide de la suma), ``margen`` (ventaja
        sobre la mejor rival) y ``votos`` (ids de los árboles que dispararon).
        """
        sumas = dict.fromkeys(CLASES, 0.0)
        votos: dict[str, list[str]] = {clase: [] for clase in CLASES}
        for arbol in self.arboles:
            if arbol.dispara(features):
                sumas[arbol.clase] += arbol.peso
                votos[arbol.clase].append(arbol.id)
        scores = {clase: _sigmoide(sumas[clase]) for clase in CLASES}
        salida: dict[str, dict[str, Any]] = {}
        for clase in CLASES:
            rival = max(scores[otra] for otra in CLASES if otra != clase)
            salida[clase] = {
                "score": round(scores[clase], 4),
                "margen": round(scores[clase] - rival, 4),
                "votos": sorted(votos[clase]),
            }
        return salida

    def a_datos(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "arboles": [arbol.a_datos() for arbol in self.arboles],
            "documentacion": self.documentacion,
            "provenance": self.provenance,
        }

    @classmethod
    def desde_datos(cls, datos: object) -> Bosque:
        if not isinstance(datos, Mapping):
            raise BosqueInvalido("el bosque debe ser un objeto JSON")
        faltantes = CLAVES_BOSQUE - set(datos)
        if faltantes:
            raise BosqueInvalido(f"faltan claves obligatorias: {sorted(faltantes)}")
        desconocidas = set(datos) - CLAVES_BOSQUE
        if desconocidas:
            raise BosqueInvalido(f"claves desconocidas en el bosque: {sorted(desconocidas)}")
        arboles = datos["arboles"]
        if not isinstance(arboles, (list, tuple)):
            raise BosqueInvalido("'arboles' debe ser una lista")
        return cls(
            version=datos["version"],
            arboles=tuple(Arbol.desde_datos(arbol) for arbol in arboles),
            documentacion=datos["documentacion"],
            provenance=datos["provenance"],
        )


def _sigmoide(z: float) -> float:
    """Sigmoide numéricamente estable (sin overflow en |z| grande)."""
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exponencial = math.exp(z)
    return exponencial / (1.0 + exponencial)


def _validar_bosque(
    version: object,
    arboles: tuple[Arbol, ...],
    documentacion: object,
    provenance: object,
) -> None:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise BosqueInvalido("'version' debe ser un entero >= 1")
    if not arboles:
        raise BosqueInvalido("el bosque no tiene árboles")

    ids: set[str] = set()
    por_clase: dict[str, int] = dict.fromkeys(CLASES, 0)
    for arbol in arboles:
        if not isinstance(arbol, Arbol):
            raise BosqueInvalido("'arboles' debe contener instancias de Arbol")
        if arbol.id in ids:
            raise BosqueInvalido(f"id de árbol duplicado: {arbol.id!r}")
        ids.add(arbol.id)
        por_clase[arbol.clase] += 1
    sin_arboles = [clase for clase, total in por_clase.items() if total == 0]
    if sin_arboles:
        raise BosqueInvalido(f"el bosque no tiene árboles para las clases {sin_arboles}")

    if not isinstance(documentacion, Mapping):
        raise BosqueInvalido("'documentacion' debe ser un objeto id de árbol -> frase")
    for id_arbol, frase in documentacion.items():
        if id_arbol not in ids:
            raise BosqueInvalido(f"'documentacion' explica un árbol inexistente: {id_arbol!r}")
        if not isinstance(frase, str) or not frase.strip():
            raise BosqueInvalido(f"'documentacion' está vacía para {id_arbol!r}")
    sin_documentar = sorted(ids - set(documentacion))
    if sin_documentar:
        raise BosqueInvalido(f"árboles sin explicación de una línea: {sin_documentar}")

    if not isinstance(provenance, Mapping):
        raise BosqueInvalido("'provenance' es obligatoria")
    faltantes = CLAVES_PROVENANCE - set(provenance)
    if faltantes:
        raise BosqueInvalido(f"'provenance' incompleta: faltan {sorted(faltantes)}")
    if not isinstance(provenance["calibrado"], bool):
        raise BosqueInvalido("'provenance.calibrado' debe ser booleano")
    if not isinstance(provenance["fecha"], str) or not provenance["fecha"].strip():
        raise BosqueInvalido("'provenance.fecha' debe ser una fecha no vacía")
    documentos = provenance["documentos"]
    if not isinstance(documentos, (list, tuple)) or any(
        not isinstance(documento, str) for documento in documentos
    ):
        raise BosqueInvalido("'provenance.documentos' debe ser una lista de strings")
    f1 = provenance["f1"]
    if not isinstance(f1, Mapping):
        raise BosqueInvalido("'provenance.f1' debe ser un objeto clase -> F1")
    for clase, valor in f1.items():
        if clase not in CLASES_SALIDA:
            raise BosqueInvalido(f"'provenance.f1' tiene una clase desconocida: {clase!r}")
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            raise BosqueInvalido(f"'provenance.f1.{clase}' debe ser numérico")
        if not 0.0 <= float(valor) <= 1.0:
            raise BosqueInvalido(f"'provenance.f1.{clase}' debe estar en [0, 1]")
    if not isinstance(provenance["commit_parser"], str) or not provenance["commit_parser"]:
        raise BosqueInvalido("'provenance.commit_parser' debe ser un commit no vacío")


# --------------------------------------------------------------------------- #
# Decisión con abstención
# --------------------------------------------------------------------------- #


def confianza(
    votos: Mapping[str, Mapping[str, Any]],
    umbral_margen: float = UMBRAL_MARGEN,
    umbral_score: float = UMBRAL_SCORE,
) -> dict[str, Any]:
    """Clase ganadora con abstención explícita.

    Se abstiene si el margen entre la primera y la segunda clase es menor a
    ``umbral_margen`` o si el score máximo es menor a ``umbral_score``. Sin
    votos, devuelve ``clase=None`` y abstención. Un empate de score se desempata
    por nombre de clase ascendente, para que el resultado no dependa del orden.
    """
    if not votos:
        return {"clase": None, "score": 0.0, "margen": 0.0, "abstener": True}
    clase, datos = min(
        votos.items(),
        key=lambda item: (-_numero(item[1].get("score")), str(item[0])),
    )
    score = round(_numero(datos.get("score")), 4)
    margen = round(_numero(datos.get("margen")), 4)
    abstener = margen < umbral_margen or score < umbral_score
    return {"clase": clase, "score": score, "margen": margen, "abstener": abstener}


# --------------------------------------------------------------------------- #
# Persistencia
# --------------------------------------------------------------------------- #


def serializar_bosque(bosque: Bosque) -> str:
    """JSON estable: mismo bosque -> mismo texto, claves ordenadas."""
    Bosque.desde_datos(bosque.a_datos())
    return json.dumps(bosque.a_datos(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def cargar_bosque(ruta: str | Path | None = None) -> Bosque:
    """Lee y valida ``profiles/bosque.json`` (o la ruta indicada)."""
    destino = Path(ruta) if ruta is not None else RUTA_BOSQUE
    try:
        datos = json.loads(destino.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise BosqueInvalido(f"no existe el archivo del bosque: {destino}") from error
    except json.JSONDecodeError as error:
        raise BosqueInvalido(f"JSON inválido en {destino}: {error}") from error
    return Bosque.desde_datos(datos)


def guardar_bosque(bosque: Bosque, ruta: str | Path | None = None) -> Path:
    """Valida y escribe de forma atómica. Nunca deja un JSON a medio escribir."""
    texto = serializar_bosque(bosque)
    destino = Path(ruta) if ruta is not None else RUTA_BOSQUE
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, destino)
    return destino
