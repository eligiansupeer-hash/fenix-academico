# ruff: noqa: E501, E741
"""Red de neuronas deterministas con pesos legibles.

La red no parsea ni valida: activa neuronas a partir de los rasgos y propone
un plan de parseo (qué rótulo es contenedor, qué marcador es punto, etc.).
Los pesos viven en ``neuronas.json`` y pueden ajustarse/agregarse por perfiles
aprendidos sin tocar el código.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _sigmoide(x: float) -> float:
    x = max(-30.0, min(30.0, x))
    return 1.0 / (1.0 + math.exp(-x))


@dataclass
class Neurona:
    nombre: str
    clase: str
    sesgo: float = 0.0
    pesos: dict[str, float] = field(default_factory=dict)

    def activar(self, rasgos: dict[str, float], extra: dict[str, float] | None = None) -> float:
        pesos = dict(self.pesos)
        for clave, valor in (extra or {}).items():
            pesos[clave] = pesos.get(clave, 0.0) + valor
        suma = self.sesgo + sum(
            float(rasgos.get(clave, 0.0)) * peso for clave, peso in pesos.items()
        )
        return _sigmoide(suma)


@dataclass
class Red:
    neuronas: list[Neurona]
    pesos_aprendidos: dict[str, dict[str, float]] = field(default_factory=dict)

    def activaciones(self, rasgos: dict[str, float]) -> dict[str, float]:
        return {
            neurona.nombre: round(
                neurona.activar(rasgos, self.pesos_aprendidos.get(neurona.nombre)),
                4,
            )
            for neurona in self.neuronas
        }

    def activar(self, rasgos: dict[str, float]) -> dict:
        """Compatibilidad con candidatos: activaciones + clases."""
        return {
            "activaciones": self.activaciones(rasgos),
            "por_clase": self.clases(rasgos),
        }

    def clases(self, rasgos: dict[str, float]) -> dict[str, float]:
        activas = self.activaciones(rasgos)
        por_clase: dict[str, list[float]] = {}
        for neurona in self.neuronas:
            por_clase.setdefault(neurona.clase, []).append(activas[neurona.nombre])
        return {
            clase: round(max(valores) if valores else 0.0, 4)
            for clase, valores in por_clase.items()
        }

    def plan(self, rasgos: dict[str, float]) -> dict:
        """Plan de parseo interpretable a partir de las activaciones."""
        clases = self.clases(rasgos)
        activas = self.activaciones(rasgos)
        contenedor = max(
            (
                ("unidad", clases.get("contenedor_unidad", 0.0)),
                ("parte", clases.get("contenedor_parte", 0.0)),
                ("bolilla", clases.get("contenedor_unidad", 0.0) * 0.95),
            ),
            key=lambda par: par[1],
        )[0]
        punto = max(
            (
                ("decimal", clases.get("punto_decimal", 0.0)),
                ("ordinal", clases.get("punto_ordinal", 0.0)),
                ("vineta", clases.get("punto_vineta", 0.0)),
                ("parrafo", clases.get("punto_parrafo", 0.0)),
            ),
            key=lambda par: par[1],
        )[0]
        return {
            "contenedor": contenedor,
            "punto": punto,
            "bibliografia": clases.get("bibliografia", 0.0) >= 0.5,
            "anexo": clases.get("anexo", 0.0) >= 0.5,
            "cronograma": clases.get("cronograma", 0.0) >= 0.55,
            "estructura_desconocida": clases.get("estructura_desconocida", 0.0) >= 0.55,
            "limpiar_membrete": clases.get("membrete", 0.0) >= 0.55,
            "confianza": round(max(clases.values()) if clases else 0.0, 4),
            "activaciones": activas,
        }


def _cargar_json(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cargar_red(ruta: Path | None = None) -> Red:
    """Carga neuronas semilla + pesos aprendidos si existen."""
    ruta = ruta or (BASE / "neuronas.json")
    datos = _cargar_json(ruta)
    neuronas: list[Neurona] = []
    for item in datos.get("neuronas") or []:
        if not isinstance(item, dict) or not item.get("nombre"):
            continue
        neuronas.append(
            Neurona(
                nombre=str(item["nombre"]),
                clase=str(item.get("clase") or "general"),
                sesgo=float(item.get("sesgo") or 0.0),
                pesos={
                    str(k): float(v)
                    for k, v in (item.get("pesos") or {}).items()
                    if isinstance(v, (int, float))
                },
            )
        )
    aprendidos = _cargar_json(BASE / "pesos_aprendidos.json")
    pesos = {
        str(nombre): {
            str(k): float(v)
            for k, v in pesos.items()
            if isinstance(v, (int, float))
        }
        for nombre, pesos in (aprendidos.get("neuronas") or {}).items()
        if isinstance(pesos, dict)
    }
    return Red(neuronas=neuronas, pesos_aprendidos=pesos)


def guardar_pesos_aprendidos(red: Red, ruta: Path | None = None) -> None:
    ruta = ruta or (BASE / "pesos_aprendidos.json")
    datos = {
        "version": 1,
        "neuronas": {
            nombre: {k: round(v, 4) for k, v in pesos.items() if abs(v) > 1e-4}
            for nombre, pesos in sorted(red.pesos_aprendidos.items())
            if pesos
        },
    }
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
