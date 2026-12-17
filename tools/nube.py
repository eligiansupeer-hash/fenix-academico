#!/usr/bin/env python3
"""Nube de plantillas Fénix: despliegue, publicación, móviles y retiro validado.

Arquitectura:
  - backend Cloudflare Worker + Durable Object SQLite (``pwa_plantillas/worker``)
    con la PWA móvil embebida (``pwa_plantillas/web``);
  - dos únicos móviles autorizados (``movil-1`` y ``movil-2``);
  - la compu publica la verdad + páginas renderizadas (sin tocar el archivo
    local) y luego trae only plantillas validadas por humano, firmándolas con
    el motor y resguardando conflictos si el archivo local cambió.

Uso típico:
    python tools/nube.py desplegar
    python tools/nube.py codigo --slot movil-1 --label "Mi móvil"
    python tools/nube.py publicar --todas
    python tools/nube.py listar
    python tools/nube.py traer --validadas
    python tools/nube.py dispositivos
    python tools/nube.py revocar --slot movil-1 --liberar

Los secretos viven en ``~/.fenix/secrets/fenix_plantillas_nube.json`` (modo
600) y en ``~/.fenix/secrets/api_keys.json``; nunca se imprimen ni se copian
al frontend.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import secrets
import shutil
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.paths import raiz, slug as slugify  # noqa: E402
from fenix_engine.verdad import (  # noqa: E402
    cargar,
    guardar,
    marcar_validacion_humana,
    normalizar_validacion,
    validacion_esta_firmada,
    validar,
)

WORKER_NAME_DEFECTO = "fenix-plantillas"
CUENTA_CLOUDFLARE_DEFECTO = "cloudflare_eligianlts88"
COMPAT_DATE = "2026-12-16"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
SOURCE_KEYS = (
    "documento",
    "proyecto",
    "metadatos",
    "formato",
    "observaciones",
    "notas",
    "tarjetas_ui",
)
MAX_IMAGE_BYTES = 1_900_000


class ErrorNube(Exception):
    def __init__(self, mensaje: str, status: int | None = None, data: Any = None):
        super().__init__(mensaje)
        self.status = status
        self.data = data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# Configuración y secretos
# ---------------------------------------------------------------------------


def ruta_config() -> Path:
    env = os.environ.get("FENIX_NUBE_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".fenix" / "secrets" / "fenix_plantillas_nube.json"


def _ruta_llaves_cloudflare() -> Path:
    env = os.environ.get("FENIX_CLOUDFLARE_KEYS")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".fenix" / "secrets" / "api_keys.json"


def leer_config(ruta: Path | None = None) -> dict[str, Any]:
    p = ruta or ruta_config()
    if not p.is_file():
        raise ErrorNube(
            f"falta la configuración de la nube ({p}); corré primero: python tools/nube.py desplegar"
        )
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ErrorNube(f"configuración de nube inválida ({p}): {exc}") from exc
    if not data.get("base_url") or not data.get("admin_token"):
        raise ErrorNube(f"configuración de nube incompleta en {p}")
    return data


def guardar_config(data: dict[str, Any], ruta: Path | None = None) -> Path:
    p = ruta or ruta_config()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    temporal = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    texto = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd = os.open(temporal, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as archivo:
            archivo.write(texto)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, p)
        os.chmod(p, 0o600)
    finally:
        if temporal.exists():
            temporal.unlink()
    return p


def leer_credenciales_cloudflare(clave: str) -> tuple[str, str]:
    ruta = _ruta_llaves_cloudflare()
    if not ruta.is_file():
        raise ErrorNube(f"no existe el archivo de llaves de Cloudflare: {ruta}")
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ErrorNube(f"no se pudieron leer las llaves de Cloudflare: {exc}") from exc
    bloque = datos.get(clave)
    if not isinstance(bloque, dict):
        raise ErrorNube(f"no está la cuenta de Cloudflare '{clave}' en {ruta}")
    token = str(bloque.get("api_token") or "").strip()
    cuenta = str(bloque.get("account_id") or "").strip()
    if not token or not cuenta:
        raise ErrorNube(f"la cuenta de Cloudflare '{clave}' no tiene api_token/account_id")
    return token, cuenta


# ---------------------------------------------------------------------------
# Hash canónico de la porción editable desde el móvil (idéntico al Worker JS)
# ---------------------------------------------------------------------------


def _normalizar_numeros_js(valor: Any) -> Any:
    """Alinea números con JSON.stringify de JavaScript (1.0 -> 1)."""
    if isinstance(valor, bool) or valor is None:
        return valor
    if isinstance(valor, float):
        if valor.is_integer():
            return int(valor)
        return valor
    if isinstance(valor, dict):
        return {str(k): _normalizar_numeros_js(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_normalizar_numeros_js(v) for v in valor]
    return valor


def payload_fuente(truth: dict[str, Any]) -> dict[str, Any]:
    salida: dict[str, Any] = {}
    for clave in SOURCE_KEYS:
        if clave in truth:
            salida[clave] = truth[clave]
    tarjetas = salida.get("tarjetas_ui")
    if isinstance(tarjetas, list):
        limpias = []
        for tarjeta in tarjetas:
            if isinstance(tarjeta, dict):
                copia = dict(tarjeta)
                copia.pop("revisada", None)
                limpias.append(copia)
            else:
                limpias.append(tarjeta)
        salida["tarjetas_ui"] = limpias
    return salida


def hash_fuente(truth: dict[str, Any]) -> str:
    """SHA-256 del contenido que el móvil puede editar.

    Excluye ``validacion``/``provenance``/``revisada`` igual que el Worker.
    """
    payload = _normalizar_numeros_js(payload_fuente(truth))
    serializado = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()


def _sha256_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# HTTP contra el backend (Worker)
# ---------------------------------------------------------------------------


class ClienteNube:
    def __init__(self, base_url: str, token: str, timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _pedir(
        self,
        method: str,
        path: str,
        *,
        data: Any = None,
        raw: bytes | None = None,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = raw
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        elif raw is not None:
            headers["Content-Type"] = content_type or "application/octet-stream"
        url = self.base_url + path
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = resp.status
                texto = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            texto = exc.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ErrorNube(f"sin conexión con la nube: {exc}", status=0) from exc
        datos: Any = {}
        if texto.strip():
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError:
                datos = {"raw": texto[:500]}
        if status >= 400:
            if isinstance(datos, dict):
                mensaje = str(datos.get("error") or f"HTTP {status}")
            else:
                mensaje = f"HTTP {status}"
            raise ErrorNube(mensaje, status=status, data=datos if isinstance(datos, dict) else {})
        return datos if isinstance(datos, dict) else {"result": datos}

    def get(self, path: str) -> dict[str, Any]:
        return self._pedir("GET", path)

    def post(self, path: str, data: Any = None) -> dict[str, Any]:
        return self._pedir("POST", path, data=data if data is not None else {})

    def put_json(self, path: str, data: Any) -> dict[str, Any]:
        return self._pedir("PUT", path, data=data)

    def put_raw(self, path: str, raw: bytes, content_type: str) -> dict[str, Any]:
        return self._pedir("PUT", path, raw=raw, content_type=content_type)

    def delete(self, path: str) -> dict[str, Any]:
        return self._pedir("DELETE", path)


# ---------------------------------------------------------------------------
# Cloudflare: despliegue del Worker + Durable Object
# ---------------------------------------------------------------------------


def _cf_api(
    token: str,
    method: str,
    path: str,
    *,
    data: Any = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    timeout: float = 90.0,
) -> tuple[int, Any]:
    url = "https://api.cloudflare.com/client/v4" + path
    headers = {"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT}
    body = raw_body
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw_body is not None:
        headers["Content-Type"] = content_type or "application/octet-stream"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            texto = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(texto) if texto.strip() else {})
    except urllib.error.HTTPError as exc:
        texto = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(texto)
        except json.JSONDecodeError:
            return exc.code, {"raw": texto[:500]}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ErrorNube(f"sin conexión con la API de Cloudflare: {exc}", status=0) from exc


def _cf_ok(respuesta: tuple[int, Any], contexto: str) -> Any:
    status, datos = respuesta
    if status >= 400 or not isinstance(datos, dict) or datos.get("success") is False:
        errores = datos.get("errors") if isinstance(datos, dict) else None
        detalle = ""
        if errores:
            detalle = "; ".join(
                str(e.get("message") or e) if isinstance(e, dict) else str(e)
                for e in errores
            )
        elif isinstance(datos, dict) and datos.get("raw"):
            detalle = str(datos["raw"])[:300]
        raise ErrorNube(
            f"Cloudflare rechazó {contexto} (HTTP {status}): {detalle or 'sin detalle'}",
            status=status,
        )
    return datos.get("result") if isinstance(datos, dict) else None


def construir_worker() -> str:
    worker_src = (REPO / "pwa_plantillas" / "worker" / "worker.js").read_text(encoding="utf-8")
    if "const ASSETS = __ASSETS_JSON__;" not in worker_src:
        raise ErrorNube("worker.js no tiene el marcador __ASSETS_JSON__")
    web_dir = REPO / "pwa_plantillas" / "web"
    tipos = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".ico": "image/x-icon",
        ".json": "application/json; charset=utf-8",
    }
    assets: dict[str, dict[str, str]] = {}
    for archivo in sorted(web_dir.iterdir()):
        if not archivo.is_file() or archivo.name.startswith("."):
            continue
        tipo = tipos.get(archivo.suffix.lower())
        if not tipo:
            continue
        assets["/" + archivo.name] = {
            "type": tipo,
            "body": archivo.read_text(encoding="utf-8") if tipo.startswith(("text/", "application/")) else archivo.read_text(encoding="utf-8"),
        }
    # Los únicos binarios serían imágenes; hoy el icono es SVG de texto.
    assets_json = json.dumps(assets, ensure_ascii=True, separators=(",", ":"))
    return worker_src.replace("const ASSETS = __ASSETS_JSON__;", f"const ASSETS = {assets_json};", 1)


def _subir_script(
    token: str, cuenta: str, nombre: str, codigo: str, metadata: dict[str, Any]
) -> Any:
    boundary = "----fenix" + uuid.uuid4().hex
    body = b"".join(
        [
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="metadata"\r\n'
                "Content-Type: application/json\r\n\r\n"
            ).encode("utf-8")
            + json.dumps(metadata, ensure_ascii=False).encode("utf-8")
            + b"\r\n",
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
                "Content-Type: application/javascript+module\r\n\r\n"
            ).encode("utf-8")
            + codigo.encode("utf-8")
            + b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    respuesta = _cf_api(
        token,
        "PUT",
        f"/accounts/{cuenta}/workers/scripts/{nombre}",
        raw_body=body,
        content_type=f"multipart/form-data; boundary={boundary}",
        timeout=120.0,
    )
    return _cf_ok(respuesta, f"subir el Worker {nombre}")


def desplegar_worker(
    token_cf: str,
    cuenta: str,
    nombre: str,
    admin_hash: str,
    *,
    log=print,
) -> dict[str, Any]:
    codigo = construir_worker()
    scripts = _cf_ok(
        _cf_api(token_cf, "GET", f"/accounts/{cuenta}/workers/scripts"),
        "listar Workers",
    )
    existentes = {
        str(s.get("id"))
        for s in (scripts if isinstance(scripts, list) else [])
        if isinstance(s, dict)
    }
    existe = nombre in existentes

    namespaces: list[Any] = []
    if existe:
        try:
            ns_data = _cf_ok(
                _cf_api(
                    token_cf,
                    "GET",
                    f"/accounts/{cuenta}/workers/durable_objects/namespaces",
                ),
                "listar Durable Objects",
            )
            namespaces = ns_data if isinstance(ns_data, list) else []
        except ErrorNube:
            namespaces = []
    tiene_ns = any(
        isinstance(ns, dict)
        and ns.get("script") == nombre
        and (ns.get("class") == "FenixDO" or str(ns.get("name", "")).endswith("_FenixDO"))
        for ns in namespaces
    )

    binding_admin = {
        "type": "plain_text",
        "name": "ADMIN_TOKEN_HASH",
        "text": admin_hash,
    }
    binding_do = {
        "type": "durable_object_namespace",
        "name": "FENIX_DO",
        "class_name": "FenixDO",
    }

    if not existe or not tiene_ns:
        # Primer despliegue: la migración crea la clase SQLite; el binding al
        # Durable Object se agrega en el segundo despliegue (la API no permite
        # binding y migración nueva en el mismo upload).
        log(f"[nube] creando Worker {nombre} y espacio Durable Object…")
        meta1 = {
            "main_module": "worker.js",
            "compatibility_date": COMPAT_DATE,
            "bindings": [binding_admin],
            "migrations": {"tag": "v1", "new_sqlite_classes": ["FenixDO"]},
        }
        _subir_script(token_cf, cuenta, nombre, codigo, meta1)
    else:
        log(f"[nube] actualizando Worker existente {nombre}…")

    meta2 = {
        "main_module": "worker.js",
        "compatibility_date": COMPAT_DATE,
        "bindings": [binding_admin, binding_do],
    }
    _subir_script(token_cf, cuenta, nombre, codigo, meta2)

    _cf_ok(
        _cf_api(
            token_cf,
            "POST",
            f"/accounts/{cuenta}/workers/scripts/{nombre}/subdomain",
            data={"enabled": True, "previews_enabled": False},
        ),
        "habilitar workers.dev",
    )
    subdominio_data = _cf_ok(
        _cf_api(token_cf, "GET", f"/accounts/{cuenta}/workers/subdomain"),
        "consultar subdominio workers.dev",
    )
    subdominio = str((subdominio_data or {}).get("subdomain") or "").strip()
    if not subdominio:
        raise ErrorNube("la cuenta de Cloudflare no tiene subdominio workers.dev")
    return {
        "worker_name": nombre,
        "account_id": cuenta,
        "subdomain": subdominio,
        "base_url": f"https://{nombre}.{subdominio}.workers.dev",
    }


# ---------------------------------------------------------------------------
# Utilidades de publicación / retiro
# ---------------------------------------------------------------------------


def _ahora_compacto() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def _leer_json(ruta: Path) -> dict[str, Any]:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _escribir_json_atomico(ruta: Path, datos: Any) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".{ruta.name}.{os.getpid()}.tmp")
    texto = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    try:
        with temporal.open("w", encoding="utf-8") as archivo:
            archivo.write(texto)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
    finally:
        if temporal.exists():
            temporal.unlink()
    return ruta


def _backup_local(ruta: Path) -> Path:
    timestamp = _ahora_compacto()
    destino = ruta.with_name(f"{ruta.stem}.bak_nube_{timestamp}{ruta.suffix}")
    contador = 1
    while destino.exists():
        destino = ruta.with_name(f"{ruta.stem}.bak_nube_{timestamp}-{contador}{ruta.suffix}")
        contador += 1
    shutil.copy2(ruta, destino)
    return destino


def _programas_con_verdad(home: Path) -> list[str]:
    base = home / "proyectos"
    if not base.is_dir():
        return []
    salida = []
    for carpeta in sorted(base.iterdir()):
        if (carpeta / "verdad" / "verdad.json").is_file():
            salida.append(carpeta.name)
    return salida


def _buscar_pdf(proyecto_dir: Path, truth: dict[str, Any], slug: str) -> Path | None:
    raw = proyecto_dir / "raw"
    if not raw.is_dir():
        return None
    candidatos = [p for p in raw.glob("*.pdf") if p.is_file()]
    if not candidatos:
        return None
    nombres = [Path(str(truth.get("documento") or "")).stem, slug]
    for nombre in nombres:
        if not nombre:
            continue
        for p in candidatos:
            if p.stem == nombre:
                return p
    return sorted(candidatos)[0]


def renderizar_pdf(pdf: Path, *, dpi: int = 110, calidad: int = 72) -> list[bytes]:
    """Devuelve las páginas como JPEG en memoria; no escribe nada en disco."""
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:  # pragma: no cover - entorno sin PyMuPDF
        raise ErrorNube("falta PyMuPDF (fitz) para renderizar las páginas del PDF") from exc
    paginas: list[bytes] = []
    documento = fitz.open(str(pdf))
    try:
        matriz = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        for pagina in documento:
            pix = pagina.get_pixmap(matrix=matriz, alpha=False)
            try:
                datos = pix.tobytes("jpeg", jpg_quality=calidad)
            except TypeError:  # versiones viejas de PyMuPDF
                datos = pix.tobytes("jpeg")
            if len(datos) > MAX_IMAGE_BYTES:
                raise ErrorNube(
                    f"la página renderizada pesa {len(datos)} bytes (máximo {MAX_IMAGE_BYTES}); "
                    "bajá --dpi o --calidad"
                )
            paginas.append(datos)
    finally:
        documento.close()
    return paginas


def _resumen_publicacion(slug: str, truth: dict[str, Any], paginas: int, record: dict[str, Any]) -> dict[str, Any]:
    meta = truth.get("metadatos") if isinstance(truth.get("metadatos"), dict) else {}
    return {
        "slug": slug,
        "catedra": meta.get("catedra", ""),
        "tarjetas": len(truth.get("tarjetas_ui") or []),
        "notas": len(truth.get("notas") or []),
        "paginas": paginas,
        "estado": record.get("estado"),
        "etiqueta": record.get("etiqueta"),
        "version": record.get("version"),
        "source_hash": record.get("source_hash"),
        "seed_hash": record.get("seed_hash"),
        "publicado": record.get("publicado"),
    }


def _cliente_desde_config() -> tuple[dict[str, Any], ClienteNube]:
    cfg = leer_config()
    return cfg, ClienteNube(cfg["base_url"], cfg["admin_token"])


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------


def cmd_desplegar(args: argparse.Namespace) -> int:
    token_cf, cuenta = leer_credenciales_cloudflare(args.cuenta)
    cfg_path = ruta_config()
    cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cfg = {}

    admin_token = str(cfg.get("admin_token") or "").strip() or secrets.token_urlsafe(32)
    admin_hash = _sha256_texto(admin_token)
    nombre = (args.nombre or cfg.get("worker_name") or WORKER_NAME_DEFECTO).strip()
    if not nombre or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in nombre):
        raise ErrorNube("el nombre del Worker solo admite minúsculas, números y guiones")

    resultado = desplegar_worker(token_cf, cuenta, nombre, admin_hash, log=lambda m: print(m, flush=True))
    nuevo = {
        "base_url": resultado["base_url"],
        "admin_token": admin_token,
        "worker_name": resultado["worker_name"],
        "account_id": resultado["account_id"],
        "subdomain": resultado["subdomain"],
        "desplegado_en": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "admin_token_hash": admin_hash,
    }
    guardar_config(nuevo, cfg_path)

    cliente = ClienteNube(nuevo["base_url"], admin_token, timeout=30.0)
    salud = None
    ultimo_error: Exception | None = None
    for intento in range(5):
        try:
            salud = cliente.get("/api/health")
            break
        except ErrorNube as exc:
            ultimo_error = exc
            if intento < 4:
                time.sleep(1.5)
    if not salud or not salud.get("ok"):
        raise ErrorNube(
            f"el Worker se desplegó pero /api/health no respondió: {ultimo_error or salud}"
        )
    print(f"URL de la PWA: {nuevo['base_url']}")
    print(f"Worker: {nuevo['worker_name']} · cuenta {cuenta} · workers.dev {nuevo['subdomain']}")
    print(f"Configuración y token de admin guardados en: {cfg_path} (modo 600)")
    print("Siguiente paso: python tools/nube.py codigo --slot movil-1 --label \"Mi móvil\"")
    return 0


def cmd_estado(args: argparse.Namespace) -> int:
    cfg, cliente = _cliente_desde_config()
    salud = cliente.get("/api/health")
    dispositivos = cliente.get("/api/admin/devices")
    programas = cliente.get("/api/admin/programs").get("programs") or []
    publicados = [p for p in programas if p.get("publicado")]
    validadas = [p for p in publicados if p.get("estado") == "validado_humano"]
    asignados = [p for p in publicados if p.get("asignado_a")]
    print(f"Nube: {cfg['base_url']} · salud={salud.get('ok')}")
    for slot in ("movil-1", "movil-2"):
        d = (dispositivos.get("slots") or {}).get(slot)
        if d:
            print(f"  {slot}: {d.get('label')} · activado {d.get('activated_at')} · visto {d.get('last_seen')}")
        else:
            print(f"  {slot}: libre")
    print(
        f"Programas: {len(publicados)} publicados · {len(validadas)} validados por humano · "
        f"{len(asignados)} asignados en curso"
    )
    return 0


def cmd_codigo(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    resp = cliente.post(
        "/api/admin/activation-codes",
        {"slot": args.slot, "label": args.label or "Móvil"},
    )
    if args.json:
        print(json.dumps(resp, ensure_ascii=False, indent=2))
    else:
        print(f"Código para {resp.get('slot')} ({resp.get('label')}): {resp.get('code')}")
        vence = resp.get("expires_at")
        if vence:
            print(f"Vence: {vence} · sirve una sola vez")
        else:
            print("Sin vencimiento · sirve una sola vez (queda vigente hasta usarlo o reemplazarlo)")
        print("En el móvil: abrí la PWA, ingresá el código y tocá «Vincular este móvil».")
        print("Ya vinculado, desde la PWA podés cambiar el código de acceso del móvil sin perder la vinculación.")
    return 0


def cmd_dispositivos(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    resp = cliente.get("/api/admin/devices")
    slots = resp.get("slots") or {}
    if args.json:
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return 0
    for slot in ("movil-1", "movil-2"):
        d = slots.get(slot)
        if d:
            print(f"{slot}: {d.get('label')} · activado {d.get('activated_at')} · último uso {d.get('last_seen')}")
        else:
            print(f"{slot}: libre")
    return 0


def cmd_revocar(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    resp = cliente.post(
        "/api/admin/revoke",
        {"slot": args.slot, "liberar_programas": bool(args.liberar)},
    )
    print(
        f"Cupo {resp.get('slot')} revocado"
        + (f" · {resp.get('liberados')} programa(s) liberado(s)" if args.liberar else "")
    )
    return 0


def cmd_listar(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    programas = cliente.get("/api/admin/programs").get("programs") or []
    if args.estado:
        programas = [p for p in programas if p.get("estado") == args.estado]
    if args.publicados:
        programas = [p for p in programas if p.get("publicado")]
    programas.sort(key=lambda p: str(p.get("slug") or ""))
    if args.json:
        print(json.dumps({"programs": programas}, ensure_ascii=False, indent=2))
        return 0
    if not programas:
        print("(sin programas)")
        return 0
    print(f"{'SLUG':48} {'PUB':3} {'ESTADO':20} {'ASIG':8} {'VER':>3} {'TARJ':>5} {'REV':>5} {'NOT':>4}")
    print("-" * 108)
    for p in programas:
        fila = [
            str(p.get("slug") or "")[:48].ljust(48),
            ("sí" if p.get("publicado") else "no").ljust(3),
            str(p.get("estado") or "-")[:20].ljust(20),
            str(p.get("asignado_a") or "-")[:8].ljust(8),
            str(p.get("version") or 0).rjust(3),
            str(p.get("tarjetas_total") or 0).rjust(5),
            str(p.get("revisadas") or 0).rjust(5),
            str(p.get("notas_respondidas") or 0).rjust(4),
        ]
        print(" ".join(fila))
    return 0


def _publicar_uno(
    cliente: ClienteNube,
    home: Path,
    slug: str,
    *,
    forzar: bool,
    sin_paginas: bool,
    dpi: int,
    calidad: int,
    log=print,
) -> dict[str, Any]:
    proyecto_dir = home / "proyectos" / slug
    verdad_path = proyecto_dir / "verdad" / "verdad.json"
    if not verdad_path.is_file():
        raise ErrorNube("no existe verdad/verdad.json")
    bytes_antes = verdad_path.read_bytes()
    truth = json.loads(bytes_antes.decode("utf-8"))
    if not isinstance(truth, dict) or not isinstance(truth.get("tarjetas_ui"), list):
        raise ErrorNube("la verdad local no tiene tarjetas_ui válidas")
    source_hash_local = hash_fuente(truth)

    paginas: list[bytes] = []
    if not sin_paginas:
        pdf = _buscar_pdf(proyecto_dir, truth, slug)
        if pdf is None:
            raise ErrorNube("no hay PDF en raw/ (usá --sin-paginas para publicar sólo la verdad)")
        log(f"[render] {slug} · {pdf.name}…")
        paginas = renderizar_pdf(pdf, dpi=dpi, calidad=calidad)

    try:
        resp = cliente.put_json(
            f"/api/admin/programs/{slug}",
            {"truth": truth, "force": bool(forzar)},
        )
    except ErrorNube as exc:
        if exc.status == 409 and exc.data.get("error") == "ya_existe":
            return {
                "slug": slug,
                "resultado": "omitido",
                "detalle": "ya existe en la nube (usá --force para reemplazarla)",
            }
        raise

    for numero, imagen in enumerate(paginas, start=1):
        cliente.put_raw(
            f"/api/admin/programs/{slug}/pages/{numero}",
            imagen,
            "image/jpeg",
        )
    final = cliente.post(
        f"/api/admin/programs/{slug}/finalize",
        {"pages_count": len(paginas)},
    )
    record = final.get("record") or resp.get("record") or {}
    if record.get("source_hash") != source_hash_local or record.get("seed_hash") != source_hash_local:
        raise ErrorNube(
            "el hash remoto no coincide con el hash local calculado; se aborta la publicación"
        )
    bytes_despues = verdad_path.read_bytes()
    if bytes_despues != bytes_antes:
        raise ErrorNube("el archivo local verdad.json cambió durante la publicación (no debería pasar)")
    resumen = _resumen_publicacion(slug, truth, len(paginas), record)
    resumen["resultado"] = "publicado"
    return resumen


def cmd_publicar(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    home = raiz()
    if args.todas:
        slugs = _programas_con_verdad(home)
    elif args.slugs:
        vistos = set()
        slugs = []
        for s in args.slugs:
            normal = slugify(s)
            if normal not in vistos:
                vistos.add(normal)
                slugs.append(normal)
        if not slugs:
            print("No hay programas para publicar.", file=sys.stderr)
            return 2
    else:
        print("Indicá uno o más slugs, o usá --todas.", file=sys.stderr)
        return 2

    resultados: list[dict[str, Any]] = []
    fallos = 0
    for slug in slugs:
        if args.todas:
            verdad_path = home / "proyectos" / slug / "verdad" / "verdad.json"
            try:
                truth_rapida = _leer_json(verdad_path)
            except (OSError, json.JSONDecodeError):
                truth_rapida = {}
            if not isinstance(truth_rapida, dict) or not isinstance(truth_rapida.get("tarjetas_ui"), list):
                res = {
                    "slug": slug,
                    "resultado": "omitido",
                    "detalle": "sin plantilla v3 publicable (no tiene tarjetas_ui)",
                }
                resultados.append(res)
                if not args.json:
                    print(f"[omitido] {slug} · {res['detalle']}")
                continue
        try:
            res = _publicar_uno(
                cliente,
                home,
                slug,
                forzar=bool(args.forzar),
                sin_paginas=bool(args.sin_paginas),
                dpi=args.dpi,
                calidad=args.calidad,
                log=(lambda m: None) if args.json else (lambda m: print(m, flush=True)),
            )
        except ErrorNube as exc:
            fallos += 1
            res = {"slug": slug, "resultado": "error", "detalle": str(exc), "status": exc.status}
        except Exception as exc:  # noqa: BLE001 - reporte claro en CLI
            fallos += 1
            res = {"slug": slug, "resultado": "error", "detalle": f"{type(exc).__name__}: {exc}"}
        resultados.append(res)
        if not args.json:
            if res["resultado"] == "publicado":
                print(
                    f"[ok] {slug} · {res['tarjetas']} tarjetas · {res['notas']} notas · "
                    f"{res['paginas']} páginas · v{res['version']} · {res['etiqueta']}"
                )
            elif res["resultado"] == "omitido":
                print(f"[omitido] {slug} · {res['detalle']}")
            else:
                print(f"[error] {slug} · {res['detalle']}", file=sys.stderr)
    publicados = sum(1 for r in resultados if r["resultado"] == "publicado")
    omitidos = sum(1 for r in resultados if r["resultado"] == "omitido")
    if args.json:
        print(json.dumps({"resultados": resultados, "publicados": publicados, "omitidos": omitidos, "fallos": fallos}, ensure_ascii=False, indent=2))
    else:
        print(f"Resumen: {publicados} publicados · {omitidos} omitidos · {fallos} fallos")
    return 1 if fallos else 0


def _firmar_validacion_remota(truth: dict[str, Any]) -> dict[str, Any]:
    """Verifica que la verdad remota esté validada por humano y la firma.

    El Worker deja ``firma: null`` cuando el móvil valida (no tiene el motor
    canónico); acá se sella con ``marcar_validacion_humana`` conservando el
    dispositivo y la fecha reportados. Si ya trae una firma íntegra, se respeta.
    """
    val = normalizar_validacion(truth.get("validacion"))
    if not val.get("validado_por_humano") or val.get("requiere_revalidacion"):
        raise ErrorNube("la plantilla remota no está validada por humano o requiere revalidación")
    if validacion_esta_firmada(truth):
        return truth
    validado_por = str(val.get("validado_por") or "humano_ui:dispositivo_desconocido")
    fecha = val.get("fecha_validacion") or None
    origen = val.get("origen") if val.get("origen") in ("legado", "humano", "ia") else "humano"
    marcar_validacion_humana(
        truth,
        validado_por=validado_por,
        fecha=fecha,
        origen_defecto=origen,
    )
    # Conservar campos de generación que normalizar_validacion ya venía cuidando.
    actual = truth.get("validacion") or {}
    if val.get("modelo_generador") and not actual.get("modelo_generador"):
        actual["modelo_generador"] = val.get("modelo_generador")
    if val.get("fecha_generacion") and not actual.get("fecha_generacion"):
        actual["fecha_generacion"] = val.get("fecha_generacion")
    truth["validacion"] = actual
    if not validacion_esta_firmada(truth):
        raise ErrorNube("no se pudo firmar la plantilla remota con el motor")
    return truth


def _guardar_propuesta(
    verdad_dir: Path, slug: str, truth: dict[str, Any], metadata: dict[str, Any]
) -> tuple[Path, Path]:
    timestamp = _ahora_compacto()
    propuestas = verdad_dir / "propuestas"
    propuesta_path = propuestas / f"nube-{timestamp}-{slug}.json"
    conflicto_path = propuestas / f"nube-{timestamp}-{slug}.conflicto.json"
    # La propuesta es una verdad completa (aunque inválida) para revisión humana.
    _escribir_json_atomico(propuesta_path, truth)
    metadata = dict(metadata)
    metadata["propuesta"] = str(propuesta_path)
    metadata["fecha"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    _escribir_json_atomico(conflicto_path, metadata)
    return propuesta_path, conflicto_path


def _traer_uno(
    cliente: ClienteNube,
    home: Path,
    slug: str,
    record_resumen: dict[str, Any],
    *,
    log=print,
) -> dict[str, Any]:
    resp = cliente.get(f"/api/admin/programs/{slug}")
    record = resp.get("record") or record_resumen or {}
    truth = resp.get("truth")
    if not isinstance(truth, dict):
        raise ErrorNube("la nube no devolvió la verdad del programa")
    es_valida = record.get("estado") == "validado_humano" or bool(
        normalizar_validacion(truth.get("validacion")).get("validado_por_humano")
    )
    if not es_valida:
        return {
            "slug": slug,
            "resultado": "omitido",
            "detalle": "no está validada por humano en la nube",
        }
    try:
        truth = _firmar_validacion_remota(truth)
    except ErrorNube as exc:
        return {"slug": slug, "resultado": "omitido", "detalle": str(exc)}

    errores = validar(truth)
    if errores:
        verdad_dir = home / "proyectos" / slug / "verdad"
        propuesta, conflicto = _guardar_propuesta(
            verdad_dir,
            slug,
            truth,
            {
                "slug": slug,
                "motivo": "verdad_remota_invalida",
                "errores": errores,
                "record": record,
            },
        )
        return {
            "slug": slug,
            "resultado": "error",
            "detalle": f"la verdad remota no pasa validar(): {errores[:3]}",
            "propuesta": str(propuesta),
            "conflicto": str(conflicto),
        }

    remote_hash = hash_fuente(truth)
    if record.get("source_hash") and record.get("source_hash") != remote_hash:
        verdad_dir = home / "proyectos" / slug / "verdad"
        propuesta, conflicto = _guardar_propuesta(
            verdad_dir,
            slug,
            truth,
            {
                "slug": slug,
                "motivo": "hash_remoto_no_coincide",
                "hash_remoto_esperado": record.get("source_hash"),
                "hash_calculado": remote_hash,
                "record": record,
            },
        )
        return {
            "slug": slug,
            "resultado": "error",
            "detalle": "el hash de la verdad remota no coincide con el registro; no se integró",
            "propuesta": str(propuesta),
            "conflicto": str(conflicto),
        }

    proyecto_dir = home / "proyectos" / slug
    verdad_dir = proyecto_dir / "verdad"
    local_path = verdad_dir / "verdad.json"
    val = truth.get("validacion") or {}
    dispositivo = str(val.get("validado_por") or "humano_ui:desconocido")

    if not local_path.is_file():
        guardar(truth, local_path)
        if not validacion_esta_firmada(cargar(local_path)):
            raise ErrorNube("la firma no quedó íntegra al guardar la verdad traída")
        return {
            "slug": slug,
            "resultado": "integrado",
            "detalle": f"creada en {local_path} · validada por {dispositivo}",
            "validado_por": dispositivo,
            "backup": None,
            "source_hash": remote_hash,
        }

    local_truth = _leer_json(local_path)
    local_hash = hash_fuente(local_truth)
    if local_hash == remote_hash and validacion_esta_firmada(local_truth) and not normalizar_validacion(local_truth.get("validacion")).get("requiere_revalidacion"):
        return {
            "slug": slug,
            "resultado": "sin_cambios",
            "detalle": "la verdad local ya es idéntica y está firmada",
            "validado_por": dispositivo,
            "source_hash": remote_hash,
        }

    seed_hash = record.get("seed_hash")
    if not seed_hash or local_hash != seed_hash:
        propuesta, conflicto = _guardar_propuesta(
            verdad_dir,
            slug,
            truth,
            {
                "slug": slug,
                "motivo": "conflicto_local_cambio_despues_de_publicar",
                "hash_local_actual": local_hash,
                "hash_semilla_publicada": seed_hash,
                "hash_remoto_validado": remote_hash,
                "version_remota": record.get("version"),
                "validado_por": dispositivo,
                "fecha_validacion": val.get("fecha_validacion"),
                "estado_remoto": record.get("estado"),
            },
        )
        return {
            "slug": slug,
            "resultado": "conflicto",
            "detalle": (
                "el archivo local cambió respecto de la semilla publicada; no se pisó. "
                f"Propuesta guardada en {propuesta} y conflicto en {conflicto}"
            ),
            "propuesta": str(propuesta),
            "conflicto": str(conflicto),
            "validado_por": dispositivo,
        }

    backup = _backup_local(local_path)
    guardar(truth, local_path)
    if not validacion_esta_firmada(cargar(local_path)):
        raise ErrorNube("la firma no quedó íntegra al guardar la verdad traída")
    return {
        "slug": slug,
        "resultado": "integrado",
        "detalle": f"reemplazada con respaldo {backup.name} · validada por {dispositivo}",
        "validado_por": dispositivo,
        "backup": str(backup),
        "source_hash": remote_hash,
    }


def cmd_traer(args: argparse.Namespace) -> int:
    _, cliente = _cliente_desde_config()
    home = raiz()
    programas = cliente.get("/api/admin/programs").get("programs") or []
    por_slug = {str(p.get("slug")): p for p in programas if isinstance(p, dict)}

    if args.slugs:
        slugs = []
        for s in args.slugs:
            normal = slugify(s)
            if normal not in slugs:
                slugs.append(normal)
    elif args.todas:
        slugs = sorted(p for p in por_slug if por_slug[p].get("publicado"))
    else:
        # Por defecto (o con --validadas): traer sólo las validadas por humano.
        slugs = sorted(
            p
            for p, r in por_slug.items()
            if r.get("publicado") and r.get("estado") == "validado_humano"
        )

    if not slugs:
        if args.json:
            print(json.dumps({"resultados": [], "resumen": {}}, ensure_ascii=False, indent=2))
        else:
            print("No hay programas para traer.")
        return 0

    resultados: list[dict[str, Any]] = []
    for slug in slugs:
        resumen = por_slug.get(slug)
        if resumen is None:
            resultados.append({"slug": slug, "resultado": "error", "detalle": "no existe en la nube"})
            continue
        try:
            res = _traer_uno(cliente, home, slug, resumen, log=(lambda m: None))
        except ErrorNube as exc:
            res = {"slug": slug, "resultado": "error", "detalle": str(exc), "status": exc.status}
        except Exception as exc:  # noqa: BLE001
            res = {"slug": slug, "resultado": "error", "detalle": f"{type(exc).__name__}: {exc}"}
        resultados.append(res)
        if not args.json:
            etiqueta = res["resultado"]
            if etiqueta in ("integrado", "sin_cambios"):
                print(f"[{etiqueta}] {slug} · {res.get('detalle', '')}")
            elif etiqueta == "conflicto":
                print(f"[conflicto] {slug} · {res.get('detalle', '')}", file=sys.stderr)
            elif etiqueta == "omitido":
                print(f"[omitido] {slug} · {res.get('detalle', '')}")
            else:
                print(f"[error] {slug} · {res.get('detalle', '')}", file=sys.stderr)

    conteo: dict[str, int] = {}
    for r in resultados:
        conteo[r["resultado"]] = conteo.get(r["resultado"], 0) + 1
    if args.json:
        print(json.dumps({"resultados": resultados, "resumen": conteo}, ensure_ascii=False, indent=2))
    else:
        print(
            "Resumen: "
            + " · ".join(f"{k}={v}" for k, v in sorted(conteo.items()))
        )
    return 1 if any(r["resultado"] in ("error", "conflicto") for r in resultados) else 0


# ---------------------------------------------------------------------------
# Parser de argumentos
# ---------------------------------------------------------------------------


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Nube Fénix de plantillas: backend, publicación y retiro validado.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("desplegar", help="desplegar/actualizar Worker + PWA y guardar configuración")
    p.add_argument("--cuenta", default=CUENTA_CLOUDFLARE_DEFECTO, help="clave de cuenta en api_keys.json")
    p.add_argument("--nombre", default=None, help=f"nombre del Worker (por defecto {WORKER_NAME_DEFECTO})")
    p.set_defaults(func=cmd_desplegar)

    p = sub.add_parser("estado", help="salud del backend, cupos y resumen de programas")
    p.set_defaults(func=cmd_estado)

    p = sub.add_parser("codigo", help="generar código de vinculación de un móvil")
    p.add_argument("--slot", required=True, choices=("movil-1", "movil-2"))
    p.add_argument("--label", default="Móvil", help="nombre visible del móvil (queda en la auditoría)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_codigo)

    p = sub.add_parser("dispositivos", help="ver los dos cupos de móvil")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_dispositivos)

    p = sub.add_parser("revocar", help="revocar un móvil autorizado")
    p.add_argument("--slot", required=True, choices=("movil-1", "movil-2"))
    p.add_argument("--liberar", action="store_true", help="liberar los programas asignados a ese cupo")
    p.set_defaults(func=cmd_revocar)

    p = sub.add_parser("listar", help="listar programas publicados en la nube")
    p.add_argument("--estado", default=None, help="filtrar por estado (ia_pendiente/faltan_datos/validado_humano)")
    p.add_argument("--publicados", action="store_true", help="ocultar borradores no finalizados")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_listar)

    p = sub.add_parser("publicar", help="publicar verdad + páginas renderizadas sin tocar el archivo local")
    p.add_argument("slugs", nargs="*", help="slug(s) del proyecto; con --todas se publican todos")
    p.add_argument("--todas", action="store_true", help="publicar todos los proyectos con verdad/verdad.json")
    p.add_argument("--forzar", action="store_true", help="reemplazar una copia remota existente (peligro: descarta trabajo móvil)")
    p.add_argument("--sin-paginas", action="store_true", help="publicar sólo la verdad, sin imágenes")
    p.add_argument("--dpi", type=int, default=110, help="resolución de renderizado de páginas (por defecto 110)")
    p.add_argument("--calidad", type=int, default=72, help="calidad JPEG 1-95 (por defecto 72)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_publicar)

    p = sub.add_parser("traer", help="traer verdades validadas por humano y firmarlas en la compu")
    p.add_argument("slugs", nargs="*", help="slug(s) a traer; sin slugs trae todas las validadas")
    p.add_argument("--validadas", action="store_true", help="traer todas las validadas por humano (por defecto)")
    p.add_argument("--todas", action="store_true", help="revisar todas las publicadas (sólo integra las validadas)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_traer)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ErrorNube as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("[interrumpido]", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
