"""Endpoints de Moodle y parseo a estructuras tipadas.

Toda llamada REST usa `moodlewsrestformat=json` y el token viaja solo en el
cuerpo del POST. Ningún `repr` de este módulo expone el token.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .cliente import AlmacenSesion, ClienteHTTP
from .credenciales import Credenciales
from .credenciales import cargar as cargar_credenciales
from .errores import (
    CampusError,
    CursoNoEncontrado,
    RespuestaInvalida,
    SinCredenciales,
    TokenRechazado,
)
from .politica import normalizar
from .seguridad import texto_publico

LOGIN = "login/token.php"
REST = "webservice/rest/server.php"
SERVICIO = "moodle_mobile_app"
CODIGOS_RECHAZO = {
    "invalidlogin",
    "invalidtoken",
    "invalidtokenid",
    "accessexception",
    "servicerequireslogin",
    "usernotfound",
}
CODIGOS_CURSO = {"invalidcourseid", "invalidrecord", "courseidnotfound"}


@dataclass(frozen=True)
class Curso:
    id: int
    shortname: str
    fullname: str
    visible: bool
    category: int = 0

    @property
    def nombre(self) -> str:
        return self.fullname or self.shortname or f"curso-{self.id}"


@dataclass(frozen=True)
class Archivo:
    nombre: str
    filename: str
    url: str
    tamano: int = 0
    tipo: str = "file"

    @property
    def externo(self) -> bool:
        return urlsplit(self.url).scheme not in {"http", "https"}


@dataclass(frozen=True)
class Modulo:
    tipo: str
    nombre: str
    archivos: tuple[Archivo, ...]


@dataclass(frozen=True)
class Seccion:
    numero: int
    nombre: str
    modulos: tuple[Modulo, ...]


@dataclass(frozen=True)
class Categoria:
    id: int
    nombre: str
    padre: int
    profundidad: int = 0


def _parse_curso(item: dict) -> Curso | None:
    curso_id = _entero(item.get("id"))
    if not curso_id:
        return None
    return Curso(
        id=curso_id,
        shortname=str(item.get("shortname") or ""),
        fullname=str(item.get("fullname") or item.get("displayname") or ""),
        visible=_booleano(item.get("visible")),
        category=_entero(item.get("category")),
    )


def _parse_cursos(datos: object) -> list[Curso]:
    if isinstance(datos, dict):
        datos = datos.get("courses")
    if not isinstance(datos, list):
        return []
    cursos: list[Curso] = []
    for item in datos:
        if isinstance(item, dict):
            curso = _parse_curso(item)
            if curso:
                cursos.append(curso)
    return cursos


def _entero(valor: object, defecto: int = 0) -> int:
    try:
        return int(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return defecto


def _booleano(valor: object, defecto: bool = True) -> bool:
    if valor is None:
        return defecto
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)):
        return bool(valor)
    if isinstance(valor, str):
        return valor.strip().lower() not in {"0", "false", "no", ""}
    return defecto


def _nombre_archivo(contenido: dict, url: str) -> str:
    nombre = str(contenido.get("filename") or "").strip()
    if nombre:
        return nombre
    resto = unquote(urlsplit(url).path.rsplit("/", 1)[-1]).strip()
    return resto or "archivo"


class Moodle:
    def __init__(
        self,
        cliente: ClienteHTTP,
        *,
        cargar: Callable[[], Credenciales] | None = None,
        sesion: AlmacenSesion | None = None,
        dry_run: bool = False,
    ) -> None:
        self.cliente = cliente
        self._cargar = cargar or cargar_credenciales
        self.sesion = sesion or AlmacenSesion()
        self.dry_run = dry_run
        self._token: str | None = None
        self._sitio: dict | None = None
        self._cursos_cache: list[Curso] | None = None
        self._categorias_cache: list[Categoria] | None = None
        self._nombres_categoria: dict[int, str] = {}

    # ------------------------------------------------------------- sesión
    def _login(self) -> str:
        credenciales = self._cargar()
        if not isinstance(credenciales, Credenciales):
            raise SinCredenciales()
        respuesta = self.cliente.post_form_json(
            LOGIN,
            {
                "username": credenciales.usuario,
                "password": credenciales.clave,
                "service": SERVICIO,
            },
        )
        if not isinstance(respuesta, dict) or not respuesta.get("token"):
            codigo = ""
            if isinstance(respuesta, dict):
                codigo = str(respuesta.get("errorcode") or "")
            detalle = "el campus rechazó las credenciales"
            if codigo in CODIGOS_RECHAZO:
                detalle = f"el campus rechazó las credenciales ({codigo})"
            raise TokenRechazado(detalle)
        token = respuesta["token"]
        if not isinstance(token, str) or not token:
            raise TokenRechazado()
        return token

    def token(self) -> str:
        if self._token:
            return self._token
        guardado = self.sesion.cargar(self.cliente.base_url)
        if guardado:
            self._token = guardado
            return guardado
        token = self._login()
        if not self.dry_run:
            try:
                self.sesion.guardar(token, self.cliente.base_url)
            except OSError:
                pass
        self._token = token
        return token

    def _renovar(self) -> str:
        self._token = None
        self.sesion.borrar()
        token = self._login()
        if not self.dry_run:
            try:
                self.sesion.guardar(token, self.cliente.base_url)
            except OSError:
                pass
        self._token = token
        return token

    def check(self) -> None:
        """Fuerza un login nuevo. No descarga material."""
        token = self._login()
        if not self.dry_run:
            try:
                self.sesion.guardar(token, self.cliente.base_url)
            except OSError:
                pass
        self._token = token

    # ---------------------------------------------------------------- REST
    def _error(self, respuesta: dict, curso_id: int | None) -> None:
        codigo = str(respuesta.get("errorcode") or respuesta.get("exception") or "")
        if codigo in CODIGOS_CURSO and curso_id is not None:
            raise CursoNoEncontrado(curso_id)
        if codigo in {"accessexception", "webserviceaccessexception", "nopermissions"}:
            raise RespuestaInvalida("el campus rechazó la operación (permisos)")
        seguro = texto_publico(codigo) if codigo else "sin código"
        raise RespuestaInvalida(f"el campus devolvió un error ({seguro})")

    def _rest(
        self,
        funcion: str,
        parametros: dict[str, object] | None = None,
        *,
        curso_id: int | None = None,
    ) -> object:
        parametros = parametros or {}
        token = self.token()
        for intento in range(2):
            datos: dict[str, object] = {
                "wstoken": token,
                "wsfunction": funcion,
                "moodlewsrestformat": "json",
                **parametros,
            }
            respuesta = self.cliente.post_form_json(REST, datos)
            es_error = isinstance(respuesta, dict) and (
                "errorcode" in respuesta or "exception" in respuesta
            )
            if not es_error:
                return respuesta
            codigo = str(respuesta.get("errorcode") or "")
            if codigo in {"invalidtoken", "invalidtokenid"} and intento == 0:
                token = self._renovar()
                continue
            if codigo in {"invalidtoken", "invalidtokenid"}:
                raise TokenRechazado()
            self._error(respuesta, curso_id)
        raise TokenRechazado()

    def sitio(self) -> dict:
        if self._sitio is None:
            datos = self._rest("core_webservice_get_site_info")
            if not isinstance(datos, dict):
                raise RespuestaInvalida("el campus no devolvió la información del sitio")
            self._sitio = datos
        return self._sitio

    def obtener_credenciales(self) -> Credenciales:
        """Credenciales para el login web. Uso interno; nunca se imprimen."""
        return self._cargar()

    # ------------------------------------------------------------- lectura
    def cursos(self, *, forzar: bool = False) -> list[Curso]:
        if self._cursos_cache is not None and not forzar:
            return self._cursos_cache
        sitio = self.sitio()
        userid = _entero(sitio.get("userid"))
        if not userid:
            raise RespuestaInvalida("el campus no informó el usuario de la sesión")
        datos = self._rest(
            "core_enrol_get_users_courses",
            {"userid": userid, "returnusercount": 0},
        )
        if not isinstance(datos, list):
            raise RespuestaInvalida("el campus no devolvió una lista de cursos")
        self._cursos_cache = _parse_cursos(datos)
        return self._cursos_cache

    def esta_inscripto(self, courseid: int, *, forzar: bool = False) -> bool:
        return any(curso.id == courseid for curso in self.cursos(forzar=forzar))

    def curso(self, courseid: int) -> Curso:
        """Datos del aula por id, aunque el usuario todavía no esté matriculado."""
        try:
            datos = self._rest(
                "core_course_get_courses_by_field",
                {"field": "id", "value": courseid},
                curso_id=courseid,
            )
            cursos = _parse_cursos(datos)
            for curso in cursos:
                if curso.id == courseid:
                    return curso
        except (RespuestaInvalida, CursoNoEncontrado):
            pass
        for curso in self.cursos():
            if curso.id == courseid:
                return curso
        raise CursoNoEncontrado(courseid)

    def cursos_por_categoria(self, categoryid: int) -> list[Curso]:
        datos = self._rest(
            "core_course_get_courses_by_field",
            {"field": "category", "value": categoryid},
        )
        return _parse_cursos(datos)

    def todos_los_cursos(self) -> list[Curso]:
        """Catálogo visible. `recorrer` lo filtra por política; no procesa todo."""
        try:
            datos = self._rest("core_course_get_courses", {})
        except RespuestaInvalida:
            return []
        return _parse_cursos(datos)

    def buscar_cursos(self, texto: str, limite: int = 50) -> list[Curso]:
        """Busca por nombre/shortname incluso si el usuario no está matriculado."""
        consulta = normalizar(texto)
        if not consulta:
            return []
        encontrados: dict[int, Curso] = {}
        try:
            datos = self._rest(
                "core_course_search_courses",
                {
                    "criterianame": "search",
                    "criteriavalue": texto,
                    "page": 0,
                    "perpage": limite,
                    "limittoenrolled": 0,
                },
            )
            for curso in _parse_cursos(datos):
                encontrados.setdefault(curso.id, curso)
        except RespuestaInvalida:
            pass
        if not encontrados:
            for categoria in self.categorias():
                try:
                    for curso in self.cursos_por_categoria(categoria.id):
                        encontrados.setdefault(curso.id, curso)
                except CampusError:
                    continue
            if not encontrados:
                for curso in self.todos_los_cursos():
                    encontrados.setdefault(curso.id, curso)
        for curso in self.cursos():
            encontrados.setdefault(curso.id, curso)
        filtrados = [
            curso
            for curso in encontrados.values()
            if consulta in normalizar(f"{curso.nombre} {curso.shortname}")
        ]
        return sorted(filtrados, key=lambda curso: (curso.nombre, curso.id))[:limite]

    def categorias(self, *, forzar: bool = False) -> list[Categoria]:
        if self._categorias_cache is not None and not forzar:
            return self._categorias_cache
        try:
            datos = self._rest("core_course_get_categories", {})
        except RespuestaInvalida:
            self._categorias_cache = []
            return []
        categorias: list[Categoria] = []
        if isinstance(datos, list):
            for item in datos:
                if not isinstance(item, dict):
                    continue
                categoria_id = _entero(item.get("id"))
                if not categoria_id:
                    continue
                categorias.append(
                    Categoria(
                        id=categoria_id,
                        nombre=str(item.get("name") or ""),
                        padre=_entero(item.get("parent")),
                        profundidad=_entero(item.get("depth")),
                    )
                )
        self._categorias_cache = categorias
        return categorias

    def contenido(self, courseid: int) -> list[Seccion]:
        datos = self._rest(
            "core_course_get_contents",
            {"courseid": courseid},
            curso_id=courseid,
        )
        if not isinstance(datos, list):
            raise RespuestaInvalida("el campus no devolvió el contenido del curso")
        secciones: list[Seccion] = []
        for indice, item in enumerate(datos):
            if not isinstance(item, dict):
                continue
            numero = _entero(item.get("section"), indice)
            nombre = str(item.get("name") or "").strip() or f"Sección {numero + 1}"
            modulos: list[Modulo] = []
            for modulo_crudo in item.get("modules") or []:
                if not isinstance(modulo_crudo, dict):
                    continue
                tipo = str(modulo_crudo.get("modname") or "otro")
                nombre_modulo = str(modulo_crudo.get("name") or "").strip()
                archivos: list[Archivo] = []
                for contenido in modulo_crudo.get("contents") or []:
                    if not isinstance(contenido, dict):
                        continue
                    url = str(contenido.get("fileurl") or "").strip()
                    if not url:
                        continue
                    partes = urlsplit(url)
                    if partes.scheme not in {"http", "https"}:
                        continue
                    archivos.append(
                        Archivo(
                            nombre=nombre_modulo,
                            filename=_nombre_archivo(contenido, url),
                            url=url,
                            tamano=_entero(contenido.get("filesize")),
                            tipo=str(contenido.get("type") or "file"),
                        )
                    )
                modulos.append(
                    Modulo(tipo=tipo, nombre=nombre_modulo, archivos=tuple(archivos))
                )
            secciones.append(
                Seccion(numero=numero, nombre=nombre, modulos=tuple(modulos))
            )
        return secciones

    def categoria_nombre(self, category_id: int) -> str:
        """Mejor esfuerzo: el nombre de la categoría (facultad). No es crítico."""
        if not category_id:
            return ""
        if category_id in self._nombres_categoria:
            return self._nombres_categoria[category_id]
        try:
            datos = self._rest(
                "core_course_get_categories",
                {
                    "criteria[0][key]": "id",
                    "criteria[0][value]": category_id,
                    "addsubcategories": 0,
                },
            )
        except RespuestaInvalida:
            self._nombres_categoria[category_id] = ""
            return ""
        if not isinstance(datos, list) or not datos:
            self._nombres_categoria[category_id] = ""
            return ""
        primero = datos[0]
        if not isinstance(primero, dict):
            self._nombres_categoria[category_id] = ""
            return ""
        nombre = str(primero.get("name") or "").strip()
        self._nombres_categoria[category_id] = nombre
        return nombre


def ruta_sesion_por_defecto() -> Path:
    return AlmacenSesion().ruta
