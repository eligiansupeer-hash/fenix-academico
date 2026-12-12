"""Auto-matriculación y desmatriculación web, con lista blanca de POST.

Solo se envían formularios a `login/*` y `enrol/*`. Los módulos de foro, tarea,
examen y BBB nunca se tocan. Todo error es genérico: no incluye credenciales,
claves, sesskey ni tokens.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

from . import credenciales
from .cliente import Pagina
from .diario import ABIERTOS, Diario
from .errores import (
    ClaveRequerida,
    MatriculaFallida,
    MatriculaNoDisponible,
    RutaNoPermitida,
    SinCredenciales,
    TokenRechazado,
)
from .moodle import Moodle
from .politica import normalizar

_SESSKEY = re.compile(r"sesskey\s*=\s*['\"]?([A-Za-z0-9]+)")
_SESSKEY_JS = re.compile(r"sesskey['\"]?\s*[:=]\s*['\"]([A-Za-z0-9]+)['\"]")
_NEGATIVOS = (
    "no se pudo matricular",
    "no puedes matricularte",
    "no estas matriculado",
    "invalid enrolment key",
    "clave de matriculacion incorrecta",
    "not enrolled",
    "error de matriculacion",
    "matriculacion cerrada",
)
_POSITIVOS = (
    "te has matriculado",
    "matriculado",
    "inscripto",
    "enrolled",
    "desmatricular",
    "unenrol",
)


@dataclass
class Formulario:
    accion: str = ""
    metodo: str = ""
    campos: dict[str, str] = field(default_factory=dict)
    tipos: dict[str, str] = field(default_factory=dict)
    texto: str = ""


@dataclass
class Documento:
    texto: str
    url: str
    formularios: list[Formulario]
    enlaces: list[str]
    sesskey: str = ""


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.formularios: list[Formulario] = []
        self.enlaces: list[str] = []
        self._actual: Formulario | None = None
        self._pila: list[Formulario | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        valores = {clave.lower(): (valor or "") for clave, valor in attrs}
        if tag == "form":
            formulario = Formulario(
                accion=valores.get("action", ""),
                metodo=valores.get("method", "get").lower(),
            )
            self._pila.append(self._actual)
            self._actual = formulario
            self.formularios.append(formulario)
            return
        if tag == "a" and valores.get("href"):
            self.enlaces.append(valores["href"])
        if self._actual is None:
            return
        if tag in {"input", "button"}:
            nombre = valores.get("name", "")
            if not nombre:
                return
            self._actual.campos[nombre] = valores.get("value", "")
            self._actual.tipos[nombre] = valores.get("type", tag).lower()

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self._pila:
            self._actual = self._pila.pop()

    def handle_data(self, data: str) -> None:
        if self._actual is not None and data.strip():
            self._actual.texto += f" {data.strip()}"


def _documento(pagina: Pagina) -> Documento:
    parser = _Parser()
    try:
        parser.feed(pagina.texto)
        parser.close()
    except Exception:
        pass
    sesskey = ""
    for formulario in parser.formularios:
        if formulario.campos.get("sesskey"):
            sesskey = formulario.campos["sesskey"]
            break
    if not sesskey:
        coincidencia = _SESSKEY_JS.search(pagina.texto) or _SESSKEY.search(pagina.texto)
        sesskey = coincidencia.group(1) if coincidencia else ""
    return Documento(
        texto=pagina.texto,
        url=pagina.url,
        formularios=parser.formularios,
        enlaces=parser.enlaces,
        sesskey=sesskey,
    )


def _ruta_de(accion: str, pagina_url: str, base_url: str) -> str:
    if not accion or accion.startswith("#") or accion.lower().startswith("javascript:"):
        partes = urlsplit(pagina_url)
        return partes.path.lstrip("/") + (f"?{partes.query}" if partes.query else "")
    if accion.startswith("?"):
        absoluta = urljoin(pagina_url, accion)
    elif accion.startswith("/") or "://" in accion:
        absoluta = urljoin(base_url, accion)
    else:
        # Moodle usa acciones relativas a la raíz del sitio (`enrol/...`,
        # `login/...`). No se resuelven contra el directorio de la página.
        absoluta = urljoin(base_url + "/", accion)
    partes = urlsplit(absoluta)
    base = urlsplit(base_url)
    if partes.hostname != base.hostname:
        raise RutaNoPermitida(accion)
    return partes.path.lstrip("/") + (f"?{partes.query}" if partes.query else "")


class Matriculador:
    def __init__(
        self,
        moodle: Moodle,
        diario: Diario | None = None,
        *,
        cargar_clave: Callable[[int], str | None] | None = None,
        dormir: Callable[[float], None] = time.sleep,
        espera_desmatricula: float = 0.0,
    ) -> None:
        self.moodle = moodle
        self.cliente = moodle.cliente
        self.diario = diario or Diario()
        self.cargar_clave = cargar_clave or credenciales.clave_matriculacion
        self.dormir = dormir
        self.espera_desmatricula = max(0.0, float(espera_desmatricula))
        self._web = False

    # --------------------------------------------------------------- login
    def _login_web(self) -> None:
        if self._web:
            return
        pagina = self.cliente.get_text("login/index.php")
        documento = _documento(pagina)
        formulario = next(
            (
                form
                for form in documento.formularios
                if "username" in form.campos and "password" in form.campos
            ),
            None,
        )
        if formulario is None:
            self._web = True
            return
        credenciales_web = self.moodle.obtener_credenciales()
        if credenciales_web is None:
            raise SinCredenciales()
        datos = dict(formulario.campos)
        datos["username"] = credenciales_web.usuario
        datos["password"] = credenciales_web.clave
        ruta = _ruta_de(formulario.accion or "login/index.php", pagina.url, self.cliente.base_url)
        respuesta = self.cliente.post_form_html(ruta, datos)
        despues = _documento(respuesta)
        if any(
            "username" in form.campos and "password" in form.campos
            for form in despues.formularios
        ):
            raise TokenRechazado("no se pudo iniciar sesión web")
        self._web = True

    # ----------------------------------------------------------- auxiliares
    def _buscar_formulario_matricula(self, documento: Documento) -> Formulario | None:
        candidatos: list[tuple[int, Formulario]] = []
        for formulario in documento.formularios:
            accion = formulario.accion.lower()
            if "enrol/self/unenroll" in accion:
                continue
            if "enrol/" not in accion:
                continue
            texto = normalizar(f"{formulario.texto} {' '.join(formulario.campos)} {accion}")
            if "guest" in texto or "invitado" in texto:
                continue
            puntaje = 0
            if "enrol/self" in accion:
                puntaje += 4
            if "matricul" in texto or "enrolme" in texto or "enrol me" in texto:
                puntaje += 2
            candidatos.append((puntaje, formulario))
        if not candidatos:
            return None
        candidatos.sort(key=lambda par: par[0], reverse=True)
        return candidatos[0][1]

    def _tiene_desmatricula(self, documento: Documento) -> bool:
        texto = documento.texto.lower()
        if "enrol/self/unenroll" in texto or "enrol/self/unenrolself" in texto:
            return True
        return any(
            "enrol/self/unenroll" in enlace.lower()
            or "enrol/self/unenrolself" in enlace.lower()
            for enlace in documento.enlaces
        )

    def _ir_a_matricula(self, courseid: int) -> tuple[Documento, Formulario | None]:
        pagina = self.cliente.get_text(f"course/view.php?id={courseid}")
        documento = _documento(pagina)
        if self._tiene_desmatricula(documento):
            return documento, None
        formulario = self._buscar_formulario_matricula(documento)
        if formulario is not None:
            return documento, formulario
        enlace = next(
            (
                href
                for href in documento.enlaces
                if "enrol/index.php" in href.lower() or "enrol/self" in href.lower()
            ),
            "",
        )
        ruta = enlace or f"enrol/index.php?id={courseid}"
        pagina = self.cliente.get_text(_ruta_de(ruta, pagina.url, self.cliente.base_url))
        documento = _documento(pagina)
        return documento, self._buscar_formulario_matricula(documento)

    def _campos_de_clave(self, formulario: Formulario) -> list[str]:
        nombres: list[str] = []
        for nombre, tipo in formulario.tipos.items():
            clave = nombre.lower()
            if tipo == "password" or "password" in clave or "clave" in clave or "enrolkey" in clave:
                nombres.append(nombre)
        return nombres

    def _datos_formulario(
        self,
        formulario: Formulario,
        documento: Documento,
        courseid: int,
    ) -> dict[str, str]:
        datos = dict(formulario.campos)
        if not datos.get("sesskey") and documento.sesskey:
            datos["sesskey"] = documento.sesskey
        if not datos.get("sesskey"):
            raise MatriculaFallida("matrícula", "el formulario no trae sesskey")
        datos.setdefault("id", str(courseid))
        campos_clave = self._campos_de_clave(formulario)
        if campos_clave:
            clave = self.cargar_clave(courseid)
            if not clave:
                raise ClaveRequerida(courseid)
            for campo in campos_clave:
                datos[campo] = clave
        return datos

    def _confirmar_inscripto(self, courseid: int, respuesta: Pagina) -> bool | None:
        texto = normalizar(respuesta.texto)
        if any(marca in texto for marca in _NEGATIVOS):
            return False
        if any(marca in texto for marca in _POSITIVOS):
            return True
        try:
            return self.moodle.esta_inscripto(courseid, forzar=True)
        except Exception:
            return None

    # -------------------------------------------------------------- inscribir
    def estado_previo(self, courseid: int) -> str:
        """`libre`, `preexistente` o `nuestro` (matrícula abierta en el diario)."""
        registro = self.diario.obtener(courseid)
        if registro and registro.get("preexistente"):
            return "preexistente"
        try:
            inscripto = self.moodle.esta_inscripto(courseid)
        except Exception:
            raise
        if not inscripto:
            return "libre"
        if registro and str(registro.get("estado")) in ABIERTOS:
            return "nuestro"
        return "preexistente"

    def inscribir(self, courseid: int, regla: str) -> str:
        self.diario.marcar(courseid, "inscribiendo", regla)
        try:
            self._login_web()
            documento, formulario = self._ir_a_matricula(courseid)
        except (SinCredenciales, TokenRechazado):
            self.diario.marcar(courseid, "error", regla, motivo="login_web")
            raise
        except MatriculaNoDisponible:
            self.diario.marcar(courseid, "error", regla, motivo="sin_auto_matricula")
            raise
        except Exception:
            self.diario.marcar(courseid, "error", regla, motivo="consulta_aula")
            raise

        if self._tiene_desmatricula(documento):
            self.diario.marcar(
                courseid, "preexistente", regla, preexistente=True
            )
            return "preexistente"

        if formulario is None:
            self.diario.marcar(courseid, "error", regla, motivo="sin_auto_matricula")
            raise MatriculaNoDisponible()

        try:
            datos = self._datos_formulario(formulario, documento, courseid)
            ruta = _ruta_de(
                formulario.accion or f"enrol/index.php?id={courseid}",
                documento.url,
                self.cliente.base_url,
            )
            respuesta = self.cliente.post_form_html(ruta, datos)
        except ClaveRequerida:
            self.diario.marcar(courseid, "error", regla, motivo="clave_requerida")
            raise
        except RutaNoPermitida:
            self.diario.marcar(courseid, "error", regla, motivo="ruta_no_permitida")
            raise
        except Exception:
            # El POST pudo haber llegado: inscribir el estado abierto es la
            # opción segura para que `pendientes` desmatricule.
            self.diario.marcar(courseid, "inscripto", regla, confirmado=False)
            raise MatriculaFallida("matrícula", "no se pudo confirmar el envío") from None

        confirmado = self._confirmar_inscripto(courseid, respuesta)
        if confirmado is False:
            self.diario.marcar(courseid, "error", regla, motivo="rechazada")
            raise MatriculaFallida("matrícula", "el campus rechazó la solicitud")
        if confirmado is None:
            self.diario.marcar(courseid, "inscripto", regla, confirmado=False)
            raise MatriculaFallida("matrícula", "no se pudo confirmar la matrícula")
        self.diario.marcar(courseid, "inscripto", regla, confirmado=True)
        return "inscripto"

    # ------------------------------------------------------------ desinscribir
    def _formulario_unenroll(self, documento: Documento) -> tuple[Formulario | None, str]:
        for formulario in documento.formularios:
            accion = formulario.accion.lower()
            if "enrol/self/unenroll" in accion or "enrol/self/unenrolself" in accion:
                return formulario, formulario.accion
        for enlace in documento.enlaces:
            bajo = enlace.lower()
            if "enrol/self/unenroll" in bajo or "enrol/self/unenrolself" in bajo:
                return None, enlace
        return None, ""

    @staticmethod
    def _campos_query(accion: str, pagina_url: str, base_url: str) -> dict[str, str]:
        ruta = _ruta_de(accion, pagina_url, base_url)
        return {
            clave: valores[-1]
            for clave, valores in parse_qs(
                urlsplit(ruta).query, keep_blank_values=True
            ).items()
            if valores
        }

    def _confirmacion_unenroll(
        self,
        action: str,
        documento: Documento,
        courseid: int,
    ) -> tuple[Formulario | None, str, dict[str, str], Documento]:
        """Sigue el GET de confirmación de `unenrollself.php` si hace falta."""
        pagina = self.cliente.get_text(_ruta_de(action, documento.url, self.cliente.base_url))
        confirmacion = _documento(pagina)
        formulario, accion = self._formulario_unenroll(confirmacion)
        if formulario is None or not accion:
            for candidato in confirmacion.formularios:
                if {"confirm", "enrolid"} & set(candidato.campos):
                    formulario = candidato
                    accion = candidato.accion or pagina.url
                    break
        if not accion:
            formulario, accion = self._formulario_unenroll(documento)
        datos = dict(formulario.campos) if formulario is not None else {}
        datos.update(self._campos_query(accion or action, pagina.url, self.cliente.base_url))
        if not datos.get("sesskey") and confirmacion.sesskey:
            datos["sesskey"] = confirmacion.sesskey
        datos.setdefault("id", str(courseid))
        datos.setdefault("courseid", str(courseid))
        return formulario, accion or action, datos, confirmacion

    def desinscribir(self, courseid: int, regla: str | None = None) -> str:
        registro = self.diario.obtener(courseid) or {}
        regla_final = regla or str(registro.get("regla") or "temporal")
        try:
            if not self.moodle.esta_inscripto(courseid, forzar=True):
                self.diario.marcar(courseid, "cerrado", regla_final)
                return "cerrado"
        except Exception:
            pass

        self._login_web()
        pagina = self.cliente.get_text(f"course/view.php?id={courseid}")
        documento = _documento(pagina)
        formulario, accion = self._formulario_unenroll(documento)
        if not accion:
            pagina = self.cliente.get_text(f"enrol/index.php?id={courseid}")
            documento = _documento(pagina)
            formulario, accion = self._formulario_unenroll(documento)
        if not accion:
            raise MatriculaNoDisponible("no se encontró el enlace de desmatriculación")

        datos: dict[str, str] = dict(formulario.campos) if formulario is not None else {}
        accion_baja = accion.lower()
        necesita_confirmacion = (
            "unenrollself" in accion_baja or "unenrolself" in accion_baja
        ) and "confirm" not in datos
        if necesita_confirmacion:
            # `unenrollself.php` muestra una pantalla de confirmación con
            # sesskey, enrolid y confirm. Hay que seguirla antes de postear.
            _form, accion, datos, documento = self._confirmacion_unenroll(
                accion, documento, courseid
            )
        else:
            datos.update(self._campos_query(accion, pagina.url, self.cliente.base_url))
            datos.setdefault("id", str(courseid))
            datos.setdefault("courseid", str(courseid))

        if not datos.get("sesskey") and documento.sesskey:
            datos["sesskey"] = documento.sesskey
        if not datos.get("sesskey"):
            raise MatriculaFallida("desmatrícula", "falta sesskey")
        bajo_accion = accion.lower()
        if (
            "unenrollself" in bajo_accion or "unenrolself" in bajo_accion
        ) and "confirm" not in datos:
            # El formulario real lo trae; si no, no se inventa una confirmación.
            raise MatriculaFallida("desmatrícula", "falta confirmación")

        try:
            respuesta = self.cliente.post_form_html(
                _ruta_de(accion, documento.url, self.cliente.base_url), datos
            )
        except RutaNoPermitida:
            raise
        except Exception:
            raise MatriculaFallida("desmatrícula", "no se pudo completar el envío") from None

        texto = normalizar(respuesta.texto)
        if any(marca in texto for marca in _NEGATIVOS):
            raise MatriculaFallida("desmatrícula", "el campus rechazó la solicitud")
        try:
            sigue = self.moodle.esta_inscripto(courseid, forzar=True)
        except Exception:
            raise MatriculaFallida(
                "desmatrícula", "no se pudo verificar por REST"
            ) from None
        if sigue:
            raise MatriculaFallida("desmatrícula", "el aula sigue matriculada")
        self.diario.marcar(courseid, "cerrado", regla_final)
        return "cerrado"
