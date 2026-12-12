"""Dobles de prueba: cliente falso, credenciales centinela y fixtures Moodle."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from campus.cliente import AlmacenSesion, Descarga
from campus.credenciales import Credenciales
from campus.errores import DescargaFallida
from campus.moodle import Moodle

FIXTURES = Path(__file__).parent / "fixtures"
USUARIO_CENTINELA = "usuaria-centinela"
CLAVE_CENTINELA = "S3CR3T0-CENTINELA-9f3a"
TOKEN_CENTINELA = "TOKEN-SESION-CENTINELA-4b2c"


def cargar_fixture(nombre: str):
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def credenciales_de_prueba() -> Credenciales:
    return Credenciales(USUARIO_CENTINELA, CLAVE_CENTINELA)


class ClienteFalso:
    base_url = "https://campusvirtual.unsj.edu.ar"

    def __init__(self) -> None:
        self.cursos = cargar_fixture("cursos.json")
        self.contenido = cargar_fixture("contenido.json")
        self.rechazar = False
        self.token = TOKEN_CENTINELA
        self.logins = 0
        self.descargas: list[str] = []
        self.cuerpos: list[str] = []
        self.rest: list[str] = []
        self.archivos: dict[str, tuple[bytes, str]] = {}
        for url, filename in self._archivos_del_contenido(self.contenido):
            datos = f"material de prueba: {filename}".encode()
            self.archivos[url] = (datos, f'"etag-{hashlib.sha256(datos).hexdigest()[:12]}"')

    @classmethod
    def _archivos_del_contenido(cls, nodo) -> list[tuple[str, str]]:
        encontrados: list[tuple[str, str]] = []
        if isinstance(nodo, dict):
            url = nodo.get("fileurl")
            if isinstance(url, str) and url:
                encontrados.append((url, str(nodo.get("filename") or "archivo")))
            for valor in nodo.values():
                encontrados.extend(cls._archivos_del_contenido(valor))
        elif isinstance(nodo, list):
            for valor in nodo:
                encontrados.extend(cls._archivos_del_contenido(valor))
        return encontrados

    def cambiar(self, url: str, datos: bytes) -> None:
        self.archivos[url] = (datos, f'"etag-{hashlib.sha256(datos).hexdigest()[:12]}-nuevo"')

    def post_form_json(self, ruta: str, datos: dict[str, object]):
        if ruta == "login/token.php":
            self.logins += 1
            if self.rechazar:
                return {
                    "error": "Invalid login, please try again",
                    "errorcode": "invalidlogin",
                }
            return {"token": self.token, "privatetoken": "privado-no-usar"}
        if ruta == "webservice/rest/server.php":
            funcion = str(datos.get("wsfunction") or "")
            self.rest.append(funcion)
            if funcion == "core_webservice_get_site_info":
                return {"sitename": "Campus de prueba", "userid": 42, "username": "oculto"}
            if funcion == "core_enrol_get_users_courses":
                return self.cursos
            if funcion == "core_course_get_contents":
                if int(datos.get("courseid", 0)) != 101:
                    return {
                        "exception": "moodle_exception",
                        "errorcode": "invalidcourseid",
                        "message": "Course id is incorrect",
                    }
                return self.contenido
            if funcion == "core_course_get_categories":
                return [{"id": 7, "name": "Facultad de Ciencias Sociales"}]
        raise AssertionError(f"llamada inesperada: {ruta}")

    def descargar(
        self,
        url: str,
        destino: Path,
        *,
        etag: str = "",
        modificado: str = "",
    ) -> Descarga:
        self.descargas.append(url)
        if url not in self.archivos:
            raise DescargaFallida(destino.name)
        datos, etag_actual = self.archivos[url]
        if etag and etag == etag_actual:
            return Descarga("sin_cambios", etag=etag_actual, modificado=modificado)
        Path(destino).write_bytes(datos)
        self.cuerpos.append(url)
        return Descarga(
            "ok",
            sha256=hashlib.sha256(datos).hexdigest(),
            tamano=len(datos),
            etag=etag_actual,
            modificado=modificado,
        )


def crear_moodle(
    cliente: ClienteFalso,
    ruta_sesion: Path,
    *,
    cargar=None,
    dry_run: bool = False,
) -> Moodle:
    return Moodle(
        cliente,
        cargar=cargar or credenciales_de_prueba,
        sesion=AlmacenSesion(ruta_sesion),
        dry_run=dry_run,
    )
