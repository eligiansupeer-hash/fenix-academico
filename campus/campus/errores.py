"""Errores tipados del módulo campus.

Regla: ningún error incluye usuario, contraseña, token ni URL con token.
Los mensajes son aptos para imprimir tal cual.
"""

from __future__ import annotations


class CampusError(Exception):
    """Base de todos los errores del módulo."""


class SinCredenciales(CampusError):
    """No hay usuario/clave disponibles en secret-tool ni en el entorno."""

    def __init__(
        self, detalle: str = "no hay una entrada en secret-tool ni variables de entorno"
    ) -> None:
        super().__init__(f"credenciales: ocultas ({detalle})")


class TokenRechazado(CampusError):
    """El campus rechazó el usuario/clave o el token de sesión."""

    def __init__(self, detalle: str = "el campus rechazó el token") -> None:
        super().__init__(f"token rechazado ({detalle}; credenciales: ocultas)")


class CursoNoEncontrado(CampusError):
    """El id de curso no pertenece al usuario o no existe."""

    def __init__(self, curso_id: int | str) -> None:
        super().__init__(f"curso no encontrado: {curso_id}")


class DescargaFallida(CampusError):
    """Falló la descarga de un archivo (reintentos agotados o respuesta inválida)."""

    def __init__(self, nombre: str = "archivo", detalle: str = "detalles ocultos") -> None:
        self.nombre = nombre
        self.detalle = detalle
        super().__init__(f"descarga fallida: {nombre} ({detalle})")


class ErrorDeRed(CampusError):
    """No se pudo completar una petición HTTP."""

    def __init__(self, detalle: str = "no se pudo conectar con el campus") -> None:
        super().__init__(detalle)


class RespuestaInvalida(CampusError):
    """El campus devolvió algo que no se puede interpretar."""

    def __init__(self, detalle: str = "respuesta inválida del campus") -> None:
        super().__init__(detalle)


class ConfiguracionInvalida(CampusError):
    """Una opción de configuración no es segura o no es válida."""


class SesionIlegible(CampusError):
    """La sesión guardada no se pudo leer. Nunca se imprime su contenido."""

    def __init__(self) -> None:
        super().__init__("la sesión guardada no se pudo leer; se volverá a pedir el token")


class RutaNoPermitida(CampusError):
    """Se intentó un POST fuera de la lista blanca (matrícula, login o REST)."""

    def __init__(self, ruta: str = "") -> None:
        detalle = "solo se permite POST a login, REST y enrol/*"
        super().__init__(f"ruta no permitida: {detalle}")


class MatriculaNoDisponible(CampusError):
    """El aula no ofrece auto-matriculación y no se fuerza."""

    def __init__(self, detalle: str = "el aula no ofrece auto-matriculación") -> None:
        super().__init__(f"matrícula no disponible ({detalle}); no se fuerza")


class ClaveRequerida(CampusError):
    """El formulario de auto-matriculación pide clave y no hay una configurada."""

    def __init__(self, courseid: int) -> None:
        super().__init__(
            f"el aula {courseid} requiere clave de matriculación "
            "(clave: oculta; configurala en secret-tool o CAMPUS_ENROL_KEY)"
        )


class MatriculaFallida(CampusError):
    """Falló la matriculación o la desmatriculación."""

    def __init__(self, accion: str = "matrícula", detalle: str = "detalles ocultos") -> None:
        super().__init__(f"{accion} fallida ({detalle})")


class PoliticaInvalida(CampusError):
    """`campus/politica.json` falta o no tiene la forma esperada."""


class EstadoIlegible(CampusError):
    """Un archivo de estado 0600 no se pudo leer; no se imprime su contenido."""

    def __init__(self, nombre: str) -> None:
        super().__init__(f"no se pudo leer {nombre}; revisalo antes de continuar")
