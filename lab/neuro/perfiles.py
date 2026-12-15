# ruff: noqa: E501, E741
"""Aprendizaje de perfiles y neuronas nuevas a partir de corridas exitosas.

Si el candidato elegido tiene buen puntaje (o ≥90 % contra la plantilla), se
guarda un perfil por huella de neuronas. Un documento casi igual reutiliza el
perfil; si difiere lo suficiente pero sigue siendo pariente, se crea una
variante. Nada de esto toca el parser ni las plantillas humanas.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from .features import (
    BASE,
    cargar_neuronas_aprendidas,
    firma,
    guardar_neuronas_aprendidas,
    similitud_firma,
    vocabulario_desconocido,
)

UMBRAL_EXITO_PLANTILLA = 0.90
UMBRAL_EXITO_SIN_PLANTILLA = 0.85
UMBRAL_SIMILITUD_REUTILIZAR = 0.86
UMBRAL_SIMILITUD_VARIANTE = 0.66


def _perfiles_dir(directorio: Path | None = None) -> Path:
    ruta = Path(directorio) if directorio else (BASE / "perfiles")
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def cargar_perfiles(directorio: Path | None = None) -> list[dict]:
    salida: list[dict] = []
    for ruta in sorted(_perfiles_dir(directorio).glob("*.json")):
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(datos, dict) and isinstance(datos.get("rasgos"), dict):
            datos["_archivo"] = ruta
            salida.append(datos)
    return salida


def buscar_perfil(
    rasgos: dict[str, float], directorio: Path | None = None
) -> tuple[dict | None, str]:
    """Devuelve (perfil más parecido, tipo: exacta/variante/ninguna)."""
    mejor: dict | None = None
    mejor_sim = 0.0
    for perfil in cargar_perfiles(directorio):
        sim = similitud_firma(rasgos, perfil.get("rasgos") or {})
        if sim > mejor_sim:
            mejor_sim = sim
            mejor = perfil
    if mejor is None:
        return None, "ninguna"
    if mejor_sim >= UMBRAL_SIMILITUD_REUTILIZAR:
        return mejor, "exacta"
    if mejor_sim >= UMBRAL_SIMILITUD_VARIANTE:
        return mejor, "variante"
    return None, "ninguna"


def debe_aprender(auditoria: dict, verdad: dict | None) -> bool:
    """Regla anti-leakage: con verdad del mismo documento no se aprende.

    Si ``verdad`` está presente, el puntaje/plantilla se midió sobre el mismo
    documento que se usaría para aprender: es in-sample. Para promover un
    perfil hace falta una validación fuera de muestra (holdout por documento o
    familia), que todavía no se pasa en este laboratorio.
    """
    if verdad is not None:
        return False
    return float(auditoria.get("puntaje") or 0.0) >= UMBRAL_EXITO_SIN_PLANTILLA


def aprender(
    proyecto: str,
    rasgos: dict[str, float],
    plan: dict,
    auditoria: dict,
    paginas: list[dict],
    verdad: dict | None = None,
    directorio: Path | None = None,
    neuronas_path: Path | None = None,
) -> dict:
    """Persiste perfil si corresponde y agrega neuronas de vocabulario nuevo."""
    if not debe_aprender(auditoria, verdad):
        motivo = "sin_holdout" if verdad is not None else "puntaje_insuficiente"
        return {"aprendio": False, "motivo": motivo}
    huella = firma(rasgos)
    perfil_cercano, tipo = buscar_perfil(rasgos, directorio)
    plan_guardar = {
        clave: valor
        for clave, valor in (plan or {}).items()
        if clave != "activaciones"
    }
    variante_de = ""
    if perfil_cercano is not None:
        if tipo == "exacta" and perfil_cercano.get("plan") == plan_guardar:
            perfil_cercano["ultima_corrida"] = datetime.now(UTC).isoformat(timespec="seconds")
            perfil_cercano["puntaje"] = max(float(perfil_cercano.get("puntaje") or 0), float(auditoria.get("puntaje") or 0))
            perfil_cercano["plantilla"] = auditoria.get("plantilla")
            perfil_cercano["proyecto"] = proyecto
            ruta = perfil_cercano["_archivo"]
            datos = {k: v for k, v in perfil_cercano.items() if not k.startswith("_")}
            ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            nombre = ruta.name
            variante_de = str(perfil_cercano.get("variante_de") or "")
        else:
            variante_de = str(perfil_cercano.get("id") or perfil_cercano.get("huella") or "")
            nombre = f"{huella}-v{len(list(_perfiles_dir(directorio).glob(f'{variante_de}*.json'))) + 1}.json"
    else:
        nombre = f"{huella}.json"

    if variante_de:
        ruta = _perfiles_dir(directorio) / nombre
    elif perfil_cercano is not None:
        ruta = perfil_cercano["_archivo"]
    else:
        ruta = _perfiles_dir(directorio) / nombre
    perfil = {
        "id": ruta.stem,
        "huella": huella,
        "proyecto": proyecto,
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "rasgos": {k: round(float(v), 4) for k, v in rasgos.items() if not k.startswith("_")},
        "plan": plan_guardar,
        "puntaje": auditoria.get("puntaje"),
        "plantilla": auditoria.get("plantilla"),
        "variante_de": variante_de,
        "neuronas_aprendidas": [],
    }

    # Neuronas nuevas: palabras de encabezados que no estaban en el vocabulario
    # semilla. Solo se incorporan cuando el candidato superó el umbral.
    aprendidas = cargar_neuronas_aprendidas(neuronas_path)
    nuevas = []
    for palabra in vocabulario_desconocido(paginas, limite=8):
        clave = f"nuevo_{palabra}"
        if clave not in aprendidas:
            aprendidas[clave] = [palabra]
            nuevas.append(clave)
    if nuevas:
        guardar_neuronas_aprendidas(aprendidas, neuronas_path)
        perfil["neuronas_aprendidas"] = nuevas
    ruta.write_text(json.dumps(perfil, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "aprendio": True,
        "perfil": ruta.name,
        "variante_de": variante_de,
        "neuronas_nuevas": nuevas,
        "reutilizo": bool(tipo == "exacta" and not variante_de),
    }
