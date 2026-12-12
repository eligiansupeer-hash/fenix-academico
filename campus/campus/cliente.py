"""HTTP + sesión. `urllib` de la stdlib: sin dependencias externas.

Nada de este módulo imprime credenciales ni tokens. Las URLs de Moodle para
archivos llevan `token=`; toda salida pasa por `seguridad.url_publica`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookiejar import CookieJar
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from .errores import (
    ConfiguracionInvalida,
    DescargaFallida,
    ErrorDeRed,
    RespuestaInvalida,
    RutaNoPermitida,
)

USER_AGENT = "fenix-campus/0.1 (+https://campusvirtual.unsj.edu.ar)"
MAX_JSON = 8 * 1024 * 1024
MAX_HTML = 4 * 1024 * 1024
MAX_ARCHIVO = 1024 * 1024 * 1024
REINTENTOS_HTTP = 3
_CODIGO_SEGURO = re.compile(r"^[A-Za-z0-9_]{1,60}$")

# Lista blanca de POST. Descargas y lecturas son GET.
# Foros, tareas, exámenes, BBB y cualquier otro módulo quedan fuera.
RUTAS_POST_FIJAS = {
    "login/index.php",
    "login/token.php",
    "webservice/rest/server.php",
}


@dataclass(frozen=True)
class Pagina:
    texto: str
    url: str


@dataclass(frozen=True)
class Descarga:
    estado: str  # "ok" | "sin_cambios"
    sha256: str = ""
    tamano: int = 0
    etag: str = ""
    modificado: str = ""


class _NoModificado(Exception):
    def __init__(self, etag: str = "", modificado: str = "") -> None:
        super().__init__("sin cambios")
        self.etag = etag
        self.modificado = modificado


def _cabecera(valor: str | None) -> str:
    return (valor or "").strip()


def _detalle_error_json(primera: bytes, content_type: str) -> str:
    """Detalle seguro si el cuerpo es un error JSON (nunca el cuerpo crudo)."""
    tipo = (content_type or "").lower()
    cuerpo = primera.lstrip()
    parece_json = "json" in tipo or cuerpo.startswith(b'{"error"')
    if not parece_json:
        return ""
    codigo = ""
    try:
        datos = json.loads(primera.decode("utf-8", errors="replace"))
        if isinstance(datos, dict):
            codigo = str(datos.get("errorcode") or "")
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    if codigo and _CODIGO_SEGURO.fullmatch(codigo):
        return f"errorcode: {codigo}"
    return "el campus devolvió JSON de error en lugar del archivo"


class ClienteHTTP:
    """Cliente HTTP mínimo e inyectable.

    `transporte` permite reemplazar `urlopen` en tests sin tocar la red.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        intentos: int = REINTENTOS_HTTP,
        dormir: Callable[[float], None] = time.sleep,
        transporte: Callable[[Request, float], object] | None = None,
        permitir_http_local: bool = False,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        if not self.base_url:
            raise ConfiguracionInvalida("falta la URL del campus")
        from urllib.parse import urlsplit

        partes = urlsplit(self.base_url)
        if partes.scheme not in {"http", "https"} or not partes.netloc:
            raise ConfiguracionInvalida("la URL del campus no es válida")
        if partes.username or partes.password or partes.query or partes.fragment:
            raise ConfiguracionInvalida(
                "la URL del campus no debe incluir credenciales ni parámetros"
            )
        local = partes.hostname in {"localhost", "127.0.0.1", "::1"}
        if partes.scheme == "http" and not (local or permitir_http_local):
            raise ConfiguracionInvalida("la URL del campus debe usar https")
        self.timeout = timeout
        self.intentos = max(1, int(intentos))
        self.dormir = dormir
        self._cookies = CookieJar()
        self._opener = build_opener(HTTPCookieProcessor(self._cookies))
        self._transporte = transporte or (
            lambda req, timeout: self._opener.open(req, timeout=timeout)
        )

    # ------------------------------------------------------------------ HTTP
    def _url(self, ruta: str) -> str:
        return urljoin(self.base_url + "/", ruta.lstrip("/"))

    @staticmethod
    def _ruta_relativa(ruta: str) -> str:
        """Normaliza y rechaza URLs absolutas o traversal."""
        partes = urlsplit(ruta)
        if partes.scheme or partes.netloc:
            raise RutaNoPermitida(ruta)
        texto = unquote(partes.path)
        if "\\" in texto:
            raise RutaNoPermitida(ruta)
        normal = PurePosixPath(texto).as_posix()
        if normal.startswith("/"):
            normal = normal.lstrip("/")
        if normal == ".." or normal.startswith("../") or "/../" in f"/{normal}/":
            raise RutaNoPermitida(ruta)
        return normal

    @staticmethod
    def _con_query(ruta: str, normal: str) -> str:
        query = urlsplit(ruta).query
        return f"{normal}?{query}" if query else normal

    @classmethod
    def _validar_ruta_post(cls, ruta: str) -> str:
        normal = cls._ruta_relativa(ruta)
        if normal in RUTAS_POST_FIJAS or normal.startswith("enrol/"):
            return cls._con_query(ruta, normal)
        raise RutaNoPermitida(ruta)

    @classmethod
    def _validar_ruta_get(cls, ruta: str) -> str:
        return cls._con_query(ruta, cls._ruta_relativa(ruta))

    def _abrir(self, request: Request):
        ultimo: Exception | None = None
        for intento in range(self.intentos):
            try:
                respuesta = self._transporte(request, self.timeout)
                return respuesta
            except HTTPError as exc:
                if exc.code == 304:
                    raise _NoModificado(
                        _cabecera(exc.headers.get("ETag") if exc.headers else ""),
                        _cabecera(exc.headers.get("Last-Modified") if exc.headers else ""),
                    ) from None
                if not self._reintentable(exc.code) or intento + 1 >= self.intentos:
                    raise ErrorDeRed(f"el campus respondió HTTP {exc.code}") from None
                ultimo = exc
            except (URLError, TimeoutError, OSError) as exc:
                ultimo = exc
                if intento + 1 >= self.intentos:
                    raise ErrorDeRed("no se pudo conectar con el campus") from None
            espera = min(2.0**intento, 8.0)
            self.dormir(espera)
        raise ErrorDeRed("no se pudo conectar con el campus") from ultimo

    @staticmethod
    def _reintentable(codigo: int) -> bool:
        return codigo in {408, 425, 429} or 500 <= codigo <= 599

    def _leer_json(self, respuesta) -> object:
        try:
            cuerpo = respuesta.read(MAX_JSON + 1)
        except OSError:
            raise RespuestaInvalida("no se pudo leer la respuesta del campus") from None
        if len(cuerpo) > MAX_JSON:
            raise RespuestaInvalida("la respuesta del campus es demasiado grande")
        try:
            return json.loads(cuerpo.decode("utf-8", errors="replace"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RespuestaInvalida("el campus no devolvió JSON válido") from None

    def _leer_texto(self, respuesta) -> str:
        try:
            cuerpo = respuesta.read(MAX_HTML + 1)
        except OSError:
            raise RespuestaInvalida("no se pudo leer la página del campus") from None
        if len(cuerpo) > MAX_HTML:
            raise RespuestaInvalida("la página del campus es demasiado grande")
        return cuerpo.decode("utf-8", errors="replace")

    def post_form_json(self, ruta: str, datos: dict[str, object]) -> object:
        """POST de formulario que devuelve JSON. Nunca loguea `datos`."""
        ruta = self._validar_ruta_post(ruta)
        cuerpo = urlencode({clave: str(valor) for clave, valor in datos.items()}).encode()
        request = Request(
            self._url(ruta),
            data=cuerpo,
            method="POST",
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        respuesta = self._abrir(request)
        try:
            return self._leer_json(respuesta)
        finally:
            cerrar = getattr(respuesta, "close", None)
            if callable(cerrar):
                cerrar()

    def get_text(self, ruta: str) -> Pagina:
        """GET de una página del campus (solo ruta relativa)."""
        ruta = self._validar_ruta_get(ruta)
        request = Request(
            self._url(ruta),
            method="GET",
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
        )
        respuesta = self._abrir(request)
        try:
            texto = self._leer_texto(respuesta)
            final = str(getattr(respuesta, "geturl", lambda: self._url(ruta))())
        finally:
            cerrar = getattr(respuesta, "close", None)
            if callable(cerrar):
                cerrar()
        return Pagina(texto=texto, url=final)

    def post_form_html(self, ruta: str, datos: dict[str, object]) -> Pagina:
        """POST de formulario HTML, solo a rutas de la lista blanca.

        Se usa para login web, auto-matriculación y desmatriculación. Nunca
        acepta `mod/forum`, `mod/quiz` ni `mod/bigbluebuttonbn`.
        """
        ruta = self._validar_ruta_post(ruta)
        cuerpo = urlencode({clave: str(valor) for clave, valor in datos.items()}).encode()
        request = Request(
            self._url(ruta),
            data=cuerpo,
            method="POST",
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        respuesta = self._abrir(request)
        try:
            texto = self._leer_texto(respuesta)
            final = str(getattr(respuesta, "geturl", lambda: self._url(ruta))())
        finally:
            cerrar = getattr(respuesta, "close", None)
            if callable(cerrar):
                cerrar()
        return Pagina(texto=texto, url=final)


    def descargar(
        self,
        url: str,
        destino: Path,
        *,
        etag: str = "",
        modificado: str = "",
    ) -> Descarga:
        """Descarga a `destino` (temporal) con GET condicional y reintentos.

        Si el servidor responde 304, devuelve `sin_cambios` y no escribe nada.
        """
        cabeceras = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if etag:
            cabeceras["If-None-Match"] = etag
        if modificado:
            cabeceras["If-Modified-Since"] = modificado
        request = Request(url, method="GET", headers=cabeceras)
        try:
            respuesta = self._abrir(request)
        except _NoModificado as exc:
            return Descarga("sin_cambios", etag=exc.etag, modificado=exc.modificado)
        except ErrorDeRed as exc:
            raise DescargaFallida(destino.name, str(exc)) from None

        digest = hashlib.sha256()
        tamano = 0
        try:
            try:
                primera = respuesta.read(64 * 1024)
            except OSError:
                raise DescargaFallida(destino.name, "se cortó la conexión") from None
            detalle = _detalle_error_json(
                primera, _cabecera(_header(respuesta, "Content-Type"))
            )
            if detalle:
                raise DescargaFallida(destino.name, detalle)
            with destino.open("wb") as salida:
                if primera:
                    digest.update(primera)
                    salida.write(primera)
                    tamano = len(primera)
                tamano = self._copiar(respuesta, salida, digest, tamano)
        except DescargaFallida:
            destino.unlink(missing_ok=True)
            raise
        except OSError:
            destino.unlink(missing_ok=True)
            raise DescargaFallida(destino.name, "no se pudo escribir el archivo") from None
        finally:
            cerrar = getattr(respuesta, "close", None)
            if callable(cerrar):
                cerrar()
        return Descarga(
            "ok",
            sha256=digest.hexdigest(),
            tamano=tamano,
            etag=_cabecera(_header(respuesta, "ETag")),
            modificado=_cabecera(_header(respuesta, "Last-Modified")),
        )

    def _copiar(self, respuesta, salida: BinaryIO, digest, tamano: int) -> int:
        while True:
            try:
                trozo = respuesta.read(64 * 1024)
            except OSError:
                raise DescargaFallida("archivo", "se cortó la conexión") from None
            if not trozo:
                return tamano
            digest.update(trozo)
            try:
                salida.write(trozo)
            except OSError:
                raise DescargaFallida("archivo", "no se pudo escribir el archivo") from None
            tamano += len(trozo)
            if tamano > MAX_ARCHIVO:
                raise DescargaFallida("archivo", "el archivo supera el límite de 1 GiB")


def _header(respuesta, nombre: str) -> str | None:
    cabeceras = getattr(respuesta, "headers", None)
    if cabeceras is None:
        return None
    return cabeceras.get(nombre)


def ruta_sesion() -> Path:
    por_defecto = Path.home() / ".fenix-academico" / "campus_session.json"
    return Path(os.environ.get("CAMPUS_SESSION", por_defecto)).expanduser()


class AlmacenSesion:
    """Token de sesión en disco, siempre 0600. No guarda usuario ni clave."""

    def __init__(self, ruta: Path | None = None) -> None:
        self.ruta = Path(ruta).expanduser() if ruta else ruta_sesion()

    def cargar(self, base_url: str) -> str | None:
        try:
            if not self.ruta.is_file():
                return None
            modo = stat.S_IMODE(self.ruta.stat().st_mode)
            if modo & 0o077:
                os.chmod(self.ruta, 0o600)
            datos = json.loads(self.ruta.read_text(encoding="utf-8"))
            token = datos.get("token")
            guardada = str(datos.get("base_url") or "").rstrip("/")
            if not isinstance(token, str) or not token:
                return None
            if guardada and guardada != base_url.rstrip("/"):
                return None
            return token
        except (OSError, ValueError, TypeError):
            return None

    def guardar(self, token: str, base_url: str) -> None:
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.ruta.parent, 0o700)
        except OSError:
            pass
        datos = {
            "token": token,
            "base_url": base_url.rstrip("/"),
            "obtenido": datetime.now(UTC).replace(microsecond=0).isoformat(),
        }
        descriptor, temporal = tempfile.mkstemp(
            prefix=".campus-session-", dir=str(self.ruta.parent)
        )
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
                json.dump(datos, archivo, ensure_ascii=False)
                archivo.flush()
                os.fsync(archivo.fileno())
            os.replace(temporal, self.ruta)
            os.chmod(self.ruta, 0o600)
        except OSError:
            Path(temporal).unlink(missing_ok=True)
            raise

    def borrar(self) -> None:
        try:
            self.ruta.unlink(missing_ok=True)
        except OSError:
            pass
