"""Registro de aulas del campus. Archivo 0600; nombre de cátedra tal cual."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .estado import ahora, escribir_json, leer_json, ruta_aulas
from .moodle import Curso
from .politica import Clasificacion

NOMBRE = "el registro de aulas"


@dataclass(frozen=True)
class Aula:
    facultad: str
    carrera: str | None
    anio_cursada: int | None
    nombre_catedra: str
    courseid: int
    url: str
    shortname: str
    regla: str
    actualizado: str = ""


class RegistroAulas:
    def __init__(self, ruta: Path | None = None) -> None:
        self.ruta = Path(ruta).expanduser() if ruta else ruta_aulas()

    def leer(self) -> list[dict]:
        datos = leer_json(self.ruta, NOMBRE)
        aulas = datos.get("aulas", [])
        return [aula for aula in aulas if isinstance(aula, dict)] if isinstance(aulas, list) else []

    def actualizar(self, aulas: list[Aula]) -> None:
        registros = {int(aula["courseid"]): aula for aula in self.leer() if aula.get("courseid")}
        marca = ahora()
        for aula in aulas:
            registro = asdict(aula)
            registro["actualizado"] = aula.actualizado or marca
            registros[aula.courseid] = registro
        escribir_json(
            self.ruta,
            {"aulas": [registros[clave] for clave in sorted(registros)]},
        )

    def guardar(self, aulas: list[Aula]) -> None:
        escribir_json(
            self.ruta,
            {"aulas": [asdict(aula) for aula in sorted(aulas, key=lambda item: item.courseid)]},
        )

    @staticmethod
    def desde_curso(
        curso: Curso,
        clasificacion: Clasificacion,
        base_url: str,
    ) -> Aula:
        return Aula(
            facultad=clasificacion.facultad,
            carrera=clasificacion.carrera,
            anio_cursada=clasificacion.anio_cursada,
            nombre_catedra=curso.fullname,
            courseid=curso.id,
            url=f"{base_url.rstrip('/')}/course/view.php?id={curso.id}",
            shortname=curso.shortname,
            regla=clasificacion.regla,
        )
