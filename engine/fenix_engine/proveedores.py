# ruff: noqa: E501, E741
"""Pool de proveedores de IA gratuitos para el laboratorio neuro-simbólico.

Lee las claves del archivo de secretos local (nunca las imprime) y prueba
endpoints OpenAI-compatibles en orden. Solo acepta HTTP 200 con JSON válido;
ante error/429/timeout rota al siguiente proveedor. Guarda telemetría corta y
un orden de preferencia en caché. Si no hay ninguna clave o red, devuelve
None sin romper.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CACHE = BASE / "cache"
SECRETS = Path.home() / ".fenix" / "secrets" / "api_keys.json"
COOLDOWN_SEGUNDOS = 30


def _secretos() -> dict:
    try:
        return json.loads(SECRETS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _claves_lista(dato: dict, ruta: str) -> list[str]:
    actual: object = dato
    for parte in ruta.split("."):
        if isinstance(actual, dict):
            actual = actual.get(parte)
        else:
            return []
    if isinstance(actual, str) and actual:
        return [actual]
    if isinstance(actual, dict):
        return [v for v in actual.values() if isinstance(v, str) and len(v) > 8]
    if isinstance(actual, list):
        return [v for v in actual if isinstance(v, str) and len(v) > 8]
    return []


def _definiciones(secretos: dict) -> list[dict]:
    """Proveedores OpenAI-compatibles; el modelo se puede pisar por env."""
    env = os.environ
    return [
        {
            "nombre": "numes",
            "base_url": env.get("FENIX_NUMES_URL", "https://api.numes.ai/api/v1"),
            "modelo": env.get("FENIX_NUMES_MODEL", "deepseek/deepseek-v4.1-flash:free"),
            "claves": _claves_lista(secretos, "num_api_keys") or _claves_lista(secretos, "numes.api_key"),
            "max_claves": 3,
        },
        {
            "nombre": "groq",
            "base_url": env.get("FENIX_GROQ_URL", "https://api.groq.com/openai/v1"),
            "modelo": env.get("FENIX_GROQ_MODEL", "llama-3.3-70b-versatile"),
            "claves": _claves_lista(secretos, "groq.api_key"),
            "max_claves": 1,
        },
        {
            "nombre": "openrouter",
            "base_url": env.get("FENIX_OPENROUTER_URL", "https://openrouter.ai/api/v1"),
            "modelo": env.get("FENIX_OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
            "claves": _claves_lista(secretos, "openrouter.api_key"),
            "max_claves": 1,
        },
        {
            "nombre": "gemini",
            "base_url": env.get("FENIX_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
            "modelo": env.get("FENIX_GEMINI_MODEL", "gemini-2.5-flash"),
            "claves": _claves_lista(secretos, "gemini.api_key")
            + _claves_lista(secretos, "gemini.pool"),
            "max_claves": 2,
        },
        {
            "nombre": "crowllm",
            "base_url": env.get("FENIX_CROWLLM_URL", str(secretos.get("crowllm", {}).get("base_url") or "")),
            "modelo": env.get("FENIX_CROWLLM_MODEL", "nemotron-3.5-lightning"),
            "claves": _claves_lista(secretos, "crowllm.accounts"),
            "max_claves": 2,
        },
        {
            "nombre": "experiential",
            "base_url": env.get("FENIX_EXPERIENTIAL_URL", str(secretos.get("experiential", {}).get("base_url") or "")),
            "modelo": env.get("FENIX_EXPERIENTIAL_MODEL", "deepseek-v4.1-flash-uncensored"),
            "claves": _claves_lista(secretos, "experiential.api_key"),
            "max_claves": 1,
        },
        {
            "nombre": "inferway",
            "base_url": env.get("FENIX_INFERWAY_URL", str(secretos.get("inferway", {}).get("base_url") or "")),
            "modelo": env.get("FENIX_INFERWAY_MODEL", "inferway/qwen3.8-27b-uncensored"),
            "claves": _claves_lista(secretos, "inferway.accounts"),
            "max_claves": 2,
        },
        {
            "nombre": "omniroute",
            "base_url": env.get("FENIX_OMNIROUTE_URL", str(secretos.get("omniroute", {}).get("base_url") or "")),
            "modelo": env.get("FENIX_OMNIROUTE_MODEL", "deepseek-chat"),
            "claves": _claves_lista(secretos, "omniroute.api_key"),
            "max_claves": 1,
        },
        {
            "nombre": "nvidia",
            "base_url": env.get("FENIX_NVIDIA_URL", "https://integrate.api.nvidia.com/v1"),
            "modelo": env.get("FENIX_NVIDIA_MODEL", "meta/llama-3.1-8b-instruct"),
            "claves": _claves_lista(secretos, "nvidia.api_key"),
            "max_claves": 1,
        },
        {
            "nombre": "sambanova",
            "base_url": env.get("FENIX_SAMBANOVA_URL", "https://api.sambanova.ai/v1"),
            "modelo": env.get("FENIX_SAMBANOVA_MODEL", "Meta-Llama-3.1-8B-Instruct"),
            "claves": _claves_lista(secretos, "sambanova.api_key"),
            "max_claves": 1,
        },
    ]


def _telemetria(evento: dict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    evento = {"fecha": datetime.now(UTC).isoformat(timespec="seconds"), **evento}
    with (CACHE / "telemetria_proveedores.jsonl").open("a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(evento, ensure_ascii=False) + "\n")


def _preferencia() -> list[str]:
    ruta = CACHE / "preferencia_proveedores.json"
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return [str(x) for x in datos.get("orden") or []]
    except (OSError, ValueError):
        return []


def _guardar_preferencia(proveedor: str) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    orden = [proveedor] + [x for x in _preferencia() if x != proveedor]
    (CACHE / "preferencia_proveedores.json").write_text(
        json.dumps({"orden": orden[:12]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _leer_cooldown() -> dict:
    ruta = CACHE / "cooldown_proveedores.json"
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def _en_cooldown(nombre: str) -> bool:
    hasta = _leer_cooldown().get(nombre)
    try:
        return float(hasta or 0) > time.time()
    except (TypeError, ValueError):
        return False


def _marcar_cooldown(nombre: str) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    datos = _leer_cooldown()
    datos[nombre] = time.time() + COOLDOWN_SEGUNDOS
    (CACHE / "cooldown_proveedores.json").write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _limpiar_cooldown(nombre: str) -> None:
    datos = _leer_cooldown()
    if nombre in datos:
        datos.pop(nombre, None)
        CACHE.mkdir(parents=True, exist_ok=True)
        (CACHE / "cooldown_proveedores.json").write_text(
            json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def chat(
    mensajes: list[dict],
    *,
    timeout: int = 45,
    solo_proveedor: str | None = None,
    max_proveedores: int = 8,
    max_tokens: int = 500,
    incluir_error: bool = False,
) -> dict | None:
    """Pide una respuesta de chat; devuelve ``{proveedor, modelo, texto}`` o None.

    Circuit breaker: un proveedor que falla entra en cooldown y se salta en las
    llamadas siguientes de la sesión (archivo en CACHE, probado con monkeypatch).
    Con ``incluir_error=True`` devuelve también ``{ok: False, http, motivo}``
    para que ``probar_proveedores`` muestre el HTTP real en vez de un centinela.
    """
    secretos = _secretos()
    definiciones = _definiciones(secretos)
    preferidos = _preferencia()
    definiciones.sort(
        key=lambda d: (
            preferidos.index(d["nombre"]) if d["nombre"] in preferidos else 99,
            d["nombre"],
        )
    )
    probados = 0
    ultimo_error = None
    for definicion in definiciones:
        if solo_proveedor and definicion["nombre"] != solo_proveedor:
            continue
        if _en_cooldown(definicion["nombre"]):
            ultimo_error = {
                "proveedor": definicion["nombre"],
                "ok": False,
                "http": None,
                "motivo": "cooldown",
            }
            continue
        if probados >= max_proveedores:
            break
        base = str(definicion.get("base_url") or "").rstrip("/")
        modelo = str(definicion.get("modelo") or "").strip()
        if not base or not modelo:
            continue
        for indice, clave in enumerate((definicion.get("claves") or [])[: definicion.get("max_claves", 1)]):
            if probados >= max_proveedores:
                break
            probados += 1
            url = f"{base}/chat/completions"
            cuerpo = {
                "model": modelo,
                "temperature": 0,
                "max_tokens": max_tokens,
                "messages": mensajes,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(cuerpo).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {clave}",
                    "Content-Type": "application/json",
                    "User-Agent": "fenix-neuro-lab/1",
                    "HTTP-Referer": "https://fenix.local",
                    "X-Title": "Fenix Neuro Lab",
                },
                method="POST",
            )
            inicio = time.time()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as respuesta:
                    codigo = getattr(respuesta, "status", 200)
                    datos = json.loads(respuesta.read().decode("utf-8"))
                texto = (
                    ((datos.get("choices") or [{}])[0].get("message") or {}).get("content")
                    or ""
                )
                if codigo == 200 and texto.strip():
                    _limpiar_cooldown(definicion["nombre"])
                    _guardar_preferencia(definicion["nombre"])
                    _telemetria(
                        {
                            "proveedor": definicion["nombre"],
                            "modelo": modelo,
                            "clave": indice,
                            "http": codigo,
                            "ms": round((time.time() - inicio) * 1000),
                            "ok": True,
                        }
                    )
                    return {
                        "proveedor": definicion["nombre"],
                        "modelo": modelo,
                        "texto": texto,
                    }
                _marcar_cooldown(definicion["nombre"])
                ultimo_error = {
                    "proveedor": definicion["nombre"],
                    "modelo": modelo,
                    "ok": False,
                    "http": codigo,
                    "motivo": "respuesta_vacia",
                }
                _telemetria(
                    {
                        "proveedor": definicion["nombre"],
                        "modelo": modelo,
                        "clave": indice,
                        "http": codigo,
                        "ok": False,
                        "motivo": "respuesta_vacia",
                    }
                )
            except urllib.error.HTTPError as exc:
                _marcar_cooldown(definicion["nombre"])
                ultimo_error = {
                    "proveedor": definicion["nombre"],
                    "modelo": modelo,
                    "ok": False,
                    "http": exc.code,
                    "motivo": f"http_{exc.code}",
                }
                _telemetria(
                    {
                        "proveedor": definicion["nombre"],
                        "modelo": modelo,
                        "clave": indice,
                        "http": exc.code,
                        "ok": False,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                _marcar_cooldown(definicion["nombre"])
                ultimo_error = {
                    "proveedor": definicion["nombre"],
                    "modelo": modelo,
                    "ok": False,
                    "http": None,
                    "motivo": type(exc).__name__,
                }
                _telemetria(
                    {
                        "proveedor": definicion["nombre"],
                        "modelo": modelo,
                        "clave": indice,
                        "http": None,
                        "ok": False,
                        "motivo": type(exc).__name__,
                    }
                )
    if incluir_error and ultimo_error is not None:
        return {**ultimo_error, "texto": ""}
    return None


def probar_proveedores(max_proveedores: int = 12) -> list[dict]:
    """Prueba rápida (``respondé ok``) y devuelve estado por proveedor."""
    resultados: list[dict] = []
    for definicion in _definiciones(_secretos()):
        if not (definicion.get("claves") and definicion.get("base_url") and definicion.get("modelo")):
            continue
        inicio = time.time()
        respuesta = chat(
            [{"role": "user", "content": "Respondé solamente: ok"}],
            timeout=20,
            solo_proveedor=definicion["nombre"],
            max_proveedores=1,
            max_tokens=8,
            incluir_error=True,
        )
        ok = bool(respuesta and respuesta.get("texto"))
        http = 200 if ok else (respuesta or {}).get("http")
        fila = {
            "proveedor": definicion["nombre"],
            "modelo": definicion.get("modelo"),
            "http": http,
            "ok": ok,
            "texto": (respuesta or {}).get("texto", "")[:40],
            "ms": round((time.time() - inicio) * 1000),
        }
        if not ok and respuesta and respuesta.get("motivo"):
            fila["motivo"] = respuesta["motivo"]
        resultados.append(fila)
    return resultados
