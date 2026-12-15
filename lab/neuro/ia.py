# ruff: noqa: E501, E741
"""Propositor IA opcional usando el pool de proveedores gratuitos.

La IA solo propone un plan; nunca valida ni reemplaza a los auditores. Cada
llamada se cachea por hash de rasgos/vocabulario y solo se acepta una
respuesta HTTP 200 con JSON válido.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fenix_engine import proveedores

BASE = Path(__file__).resolve().parent
CACHE = BASE / "cache"


def _clave_cache(payload: dict) -> str:
    datos = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(datos.encode("utf-8")).hexdigest()[:20]


def _parsear_json(texto: str) -> dict:
    texto = (texto or "").strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        if texto.lower().startswith("json"):
            texto = texto[4:]
    inicio = texto.find("{")
    fin = texto.rfind("}")
    if inicio >= 0 and fin > inicio:
        texto = texto[inicio : fin + 1]
    datos = json.loads(texto)
    return datos if isinstance(datos, dict) else {}


def proponer_plan(
    rasgos: dict[str, float],
    vocabulario_desconocido: list[str],
    *,
    solo_proveedor: str | None = None,
    cache_dir: Path | None = None,
) -> dict:
    """Pide al pool un plan JSON; devuelve {} si falla o no hay proveedores."""
    payload = {
        "rasgos": {
            k: round(float(v), 3)
            for k, v in sorted(rasgos.items())
            if not k.startswith("_") and v > 0.01
        },
        "vocabulario_desconocido": list(vocabulario_desconocido or [])[:30],
    }
    cache_dir = Path(cache_dir) if cache_dir else CACHE
    cache_dir.mkdir(parents=True, exist_ok=True)
    ruta_cache = cache_dir / f"plan_{_clave_cache(payload)}.json"
    if ruta_cache.is_file():
        try:
            return json.loads(ruta_cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    prompt_sistema = (
        "Clasificás la estructura de un programa de cátedra a partir de rasgos "
        "numéricos y palabras desconocidas. Devolvés SOLO JSON válido, sin explicación. "
        "Campos: contenedor (unidad|bolilla|parte|tema), punto "
        "(decimal|ordinal|vineta|parrafo), estructura_desconocida (bool), "
        "limpiar_membrete (bool), cronograma (bool), "
        "nuevas_etiquetas (objeto palabra->contenedor|punto|cita|ruido). "
        "No inventes cátedras ni datos; ante duda usá la opción conservadora."
    )
    mensajes = [
        {"role": "system", "content": prompt_sistema},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    respuesta = proveedores.chat(
        mensajes,
        timeout=45,
        solo_proveedor=solo_proveedor,
        max_tokens=450,
    )
    if not respuesta:
        return {}
    try:
        plan = _parsear_json(respuesta.get("texto") or "")
    except (ValueError, TypeError):
        return {}
    if not isinstance(plan, dict):
        return {}
    plan["_proveedor"] = respuesta.get("proveedor")
    plan["_modelo"] = respuesta.get("modelo")
    ruta_cache.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan


def plan_valido(plan: dict) -> bool:
    if not isinstance(plan, dict):
        return False
    return str(plan.get("contenedor") or "") in {
        "unidad", "bolilla", "parte", "tema"
    } and str(plan.get("punto") or "") in {
        "decimal", "ordinal", "vineta", "parrafo"
    }
