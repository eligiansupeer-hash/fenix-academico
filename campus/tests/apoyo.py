"""Dobles de prueba: cliente falso, credenciales centinela y fixtures Moodle."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from campus.cliente import AlmacenSesion, Descarga, Pagina
from campus.credenciales import Credenciales
from campus.errores import DescargaFallida
from campus.moodle import Moodle

FIXTURES = Path(__file__).parent / "fixtures"
USUARIO_CENTINELA = "usuaria-centinela"
CLAVE_CENTINELA = "S3CR3T0-CENTINELA-9f3a"
TOKEN_CENTINELA = "TOKEN-SESION-CENTINELA-4b2c"
SESSKEY_FALSO = "SESSKEY-DE-PRUEBA"


def cargar_fixture(nombre: str):
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def credenciales_de_prueba() -> Credenciales:
    return Credenciales(USUARIO_CENTINELA, CLAVE_CENTINELA)


class ClienteFalso:
    base_url = "https://campusvirtual.unsj.edu.ar"

    def __init__(self) -> None:
        self.cursos = cargar_fixture("cursos.json")
        self.catalogo = list(self.cursos)
        self.contenido = cargar_fixture("contenido.json")
        self.contenido_cursos = {101: self.contenido}
        self.inscriptos = {101, 102}
        self.rechazar = False
        self.token = TOKEN_CENTINELA
        self.logins = 0
        self.descargas: list[str] = []
        self.cuerpos: list[str] = []
        self.rest: list[str] = []
        self.gets: list[str] = []
        self.posts: list[str] = []
        self.logged_in = False
        self.clave_requerida = False
        self.clave = "clave-matricula-centinela"
        self.unenroll_confirmacion = False
        self.verificar_fallo = False
        self.posts_datos: list[dict[str, object]] = []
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

    def _item(self, courseid: int):
        for curso in list(self.catalogo) + list(self.cursos):
            if int(curso["id"]) == courseid:
                return curso
        return None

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
                return [
                    curso for curso in self.cursos if int(curso["id"]) in self.inscriptos
                ]
            if funcion == "core_course_get_contents":
                courseid = int(datos.get("courseid", 0))
                if courseid not in self.contenido_cursos:
                    return {
                        "exception": "moodle_exception",
                        "errorcode": "invalidcourseid",
                        "message": "Course id is incorrect",
                    }
                return self.contenido_cursos[courseid]
            if funcion == "core_course_get_courses_by_field":
                campo = str(datos.get("field") or "")
                valor = int(datos.get("value", 0))
                if campo == "id":
                    item = self._item(valor)
                    if item is None:
                        return {
                            "exception": "moodle_exception",
                            "errorcode": "invalidcourseid",
                            "message": "Course id is incorrect",
                        }
                    return {"courses": [item]}
                if campo == "category":
                    return {
                        "courses": [
                            curso for curso in self.catalogo if int(curso["category"]) == valor
                        ]
                    }
                return {"courses": []}
            if funcion == "core_course_search_courses":
                texto = str(datos.get("criteriavalue") or "").lower()
                return {
                    "courses": [
                        curso
                        for curso in self.catalogo
                        if texto in str(curso.get("fullname", "")).lower()
                        or texto in str(curso.get("shortname", "")).lower()
                    ]
                }
            if funcion == "core_course_get_courses":
                return self.catalogo
            if funcion == "core_course_get_categories":
                if datos.get("criteria[0][key]") == "id":
                    return [
                        {
                            "id": int(datos.get("criteria[0][value]", 0)),
                            "name": "Facultad de Ciencias Sociales",
                            "parent": 0,
                            "depth": 1,
                        }
                    ]
                return [
                    {"id": 7, "name": "Facultad de Ciencias Sociales", "parent": 0, "depth": 1},
                    {"id": 8, "name": "Facultad de Ingeniería", "parent": 0, "depth": 1},
                ]
        raise AssertionError(f"llamada inesperada: {ruta}")

    def get_text(self, ruta: str) -> Pagina:
        self.gets.append(ruta)
        partes = urlsplit(ruta)
        if partes.path.endswith("login/index.php"):
            if self.logged_in:
                return Pagina(
                    "<html><a href='login/logout.php'>Salir</a></html>",
                    f"{self.base_url}/my/",
                )
            return Pagina(
                "<html><form action='login/index.php' method='post'>"
                "<input type='hidden' name='logintoken' value='LOGINTOKEN'>"
                "<input name='username' type='text'>"
                "<input name='password' type='password'>"
                "<button name='submit' value='1'>Entrar</button></form></html>",
                f"{self.base_url}/login/index.php",
            )
        if partes.path.endswith("course/view.php"):
            courseid = int(parse_qs(partes.query).get("id", ["0"])[0])
            if courseid in self.inscriptos:
                if self.unenroll_confirmacion:
                    enlace = (
                        f"enrol/self/unenrollself.php?id={courseid}&sesskey={SESSKEY_FALSO}"
                    )
                else:
                    enlace = (
                        f"enrol/self/unenroll.php?id={courseid}&sesskey={SESSKEY_FALSO}"
                    )
                return Pagina(
                    f"<html><p>Curso {courseid}</p>"
                    f"<a href='{enlace}'>Desmatricularme</a></html>",
                    f"{self.base_url}/course/view.php?id={courseid}",
                )
            return Pagina(
                f"<html><p>Curso {courseid}</p>"
                f"<a href='enrol/index.php?id={courseid}'>Matricularme</a></html>",
                f"{self.base_url}/course/view.php?id={courseid}",
            )
        if partes.path.endswith("enrol/self/unenrollself.php"):
            courseid = int(parse_qs(partes.query).get("id", ["0"])[0])
            return Pagina(
                "<html><form action='enrol/self/unenrollself.php' method='post'>"
                f"<input type='hidden' name='id' value='{courseid}'>"
                f"<input type='hidden' name='enrolid' value='77'>"
                f"<input type='hidden' name='confirm' value='1'>"
                f"<input type='hidden' name='sesskey' value='{SESSKEY_FALSO}'>"
                "<button name='submit' value='1'>Continuar</button></form></html>",
                f"{self.base_url}/enrol/self/unenrollself.php?id={courseid}",
            )
        if partes.path.endswith("enrol/index.php"):
            courseid = int(parse_qs(partes.query).get("id", ["0"])[0])
            clave = (
                "<input type='password' name='enrolpassword' value=''>"
                if self.clave_requerida
                else ""
            )
            return Pagina(
                "<html><form action='enrol/index.php' method='post'>"
                f"<input type='hidden' name='id' value='{courseid}'>"
                f"<input type='hidden' name='sesskey' value='{SESSKEY_FALSO}'>"
                f"{clave}"
                "<button name='enrolme' value='1'>Matricularme</button></form></html>",
                f"{self.base_url}/enrol/index.php?id={courseid}",
            )
        return Pagina("<html></html>", f"{self.base_url}/{ruta.lstrip('/')}")

    def post_form_html(self, ruta: str, datos: dict[str, object]) -> Pagina:
        partes = urlsplit(ruta)
        self.posts.append(partes.path)
        if not partes.path.endswith("login/index.php"):
            self.posts_datos.append(dict(datos))
        cursoid = int(datos.get("id") or parse_qs(partes.query).get("id", ["0"])[0] or 0)
        if partes.path.endswith("login/index.php"):
            self.logged_in = True
            return Pagina(
                "<html><a href='login/logout.php'>Salir</a></html>",
                f"{self.base_url}/my/",
            )
        if "enrol/self/unenrollself" in partes.path or "enrol/self/unenrolself" in partes.path:
            if not datos.get("confirm") or not datos.get("enrolid"):
                return Pagina(
                    "<html><p>Confirmación pendiente.</p></html>",
                    f"{self.base_url}/enrol/self/unenrollself.php?id={cursoid}",
                )
            if not self.verificar_fallo:
                self.inscriptos.discard(cursoid)
            return Pagina(
                "<html><p>Te has desmatriculado.</p></html>",
                f"{self.base_url}/course/view.php?id={cursoid}",
            )
        if "enrol/self/unenroll" in partes.path:
            self.inscriptos.discard(cursoid)
            return Pagina(
                "<html><p>Te has desmatriculado.</p></html>",
                f"{self.base_url}/course/view.php?id={cursoid}",
            )
        if partes.path.endswith("enrol/index.php"):
            if self.clave_requerida and datos.get("enrolpassword") != self.clave:
                return Pagina(
                    "<html><p>Clave de matriculación incorrecta.</p></html>",
                    f"{self.base_url}/enrol/index.php?id={cursoid}",
                )
            self.inscriptos.add(cursoid)
            return Pagina(
                "<html><p>Te has matriculado.</p>"
                f"<a href='enrol/self/unenroll.php?id={cursoid}&sesskey={SESSKEY_FALSO}'>"
                "Desmatricularme</a></html>",
                f"{self.base_url}/course/view.php?id={cursoid}",
            )
        raise AssertionError(f"POST inesperado: {ruta}")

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
