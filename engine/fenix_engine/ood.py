"""Catálogo OOD reproducible: fingerprints de train y medición LOO/holdout.

Usa ``riesgo.evaluar_novedad`` con el umbral documentado (0.15). No bloquea el
parseo: mide y deja catálogo/evidencia para revisión humana.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .riesgo import UMBRAL_NOVEDAD, evaluar_novedad

__all__ = [
    "UMBRAL_NOVEDAD",
    "catalogo_desde_fingerprints",
    "evaluar_loo",
    "evaluar_holdout",
    "resumen_ood",
]


def catalogo_desde_fingerprints(
    train: Mapping[str, Mapping[str, Any]],
    holdout: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Arma catálogo explícito con solo fingerprints de train."""
    return {
        "version": 1,
        "umbral_novedad": UMBRAL_NOVEDAD,
        "train": [
            {"id": str(proyecto), "fingerprint": dict(fp)}
            for proyecto, fp in sorted(train.items())
        ],
        "holdout": [
            {"id": str(proyecto), "fingerprint": dict(fp)}
            for proyecto, fp in sorted((holdout or {}).items())
        ],
        "nota": "catálogo OOD solo con train; holdout congelado no entra al catálogo",
    }


def evaluar_loo(catalogo: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Deja un documento train afuera y mide ``evaluar_novedad`` contra el resto."""
    train = list(catalogo.get("train") or [])
    filas: list[dict[str, Any]] = []
    for item in train:
        otros = [otro for otro in train if otro.get("id") != item.get("id")]
        resultado = evaluar_novedad(item["fingerprint"], otros)
        filas.append(
            {
                "proyecto": item["id"],
                "conocido": resultado["conocido"],
                "distancia": resultado["distancia"],
                "perfil_sugerido": resultado["perfil_sugerido"],
                "features_nuevas": resultado["features_nuevas"],
            }
        )
    return filas


def evaluar_holdout(catalogo: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Mide holdout contra el catálogo de train sin agregarlo al catálogo."""
    train = list(catalogo.get("train") or [])
    filas: list[dict[str, Any]] = []
    for item in catalogo.get("holdout") or []:
        resultado = evaluar_novedad(item["fingerprint"], train)
        filas.append(
            {
                "proyecto": item["id"],
                "conocido": resultado["conocido"],
                "distancia": resultado["distancia"],
                "perfil_sugerido": resultado["perfil_sugerido"],
                "features_nuevas": resultado["features_nuevas"],
            }
        )
    return filas


def _resumen(filas: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not filas:
        return {"total": 0, "conocidos": 0, "desconocidos": 0, "distancia_media": 0.0}
    distancias = [float(fila.get("distancia") or 0.0) for fila in filas]
    conocidos = sum(1 for fila in filas if fila.get("conocido"))
    return {
        "total": len(filas),
        "conocidos": conocidos,
        "desconocidos": len(filas) - conocidos,
        "distancia_media": round(sum(distancias) / len(distancias), 4),
        "distancia_max": round(max(distancias), 4),
    }


def resumen_ood(catalogo: Mapping[str, Any]) -> dict[str, Any]:
    """Resumen completo del catálogo con LOO de train y evaluación holdout."""
    loo = evaluar_loo(catalogo)
    holdout = evaluar_holdout(catalogo)
    return {
        "version": catalogo.get("version", 1),
        "umbral_novedad": catalogo.get("umbral_novedad", UMBRAL_NOVEDAD),
        "train_loo": {"resumen": _resumen(loo), "filas": loo},
        "holdout": {"resumen": _resumen(holdout), "filas": holdout},
    }
