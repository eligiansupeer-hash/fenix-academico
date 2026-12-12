"""Diario de matrículas. Red de seguridad de la NO PERMANENCIA.

Archivo `~/.fenix-academico/campus_matriculas.json` con permisos 0600.
Nunca guarda usuario, contraseña, clave de matriculación ni sesskey.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .errores import EstadoIlegible
from .estado import ahora, escribir_json, leer_json, ruta_matriculas

ABIERTOS = {"inscribiendo", "inscripto"}
NOMBRE = "el diario de matrículas"


class Diario:
    def __init__(
        self,
        ruta: Path | None = None,
        *,
        reloj: Callable[[], datetime] | None = None,
    ) -> None:
        self.ruta = Path(ruta).expanduser() if ruta else ruta_matriculas()
        self.reloj = reloj or (lambda: datetime.now(UTC))

    def _marca(self) -> str:
        return self.reloj().astimezone(UTC).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        )

    def _leer(self) -> dict[int, dict]:
        datos = leer_json(self.ruta, NOMBRE)
        crudas = datos.get("matriculas", [])
        if not isinstance(crudas, list):
            raise EstadoIlegible(NOMBRE)
        registros: dict[int, dict] = {}
        for crudo in crudas:
            if not isinstance(crudo, dict):
                continue
            try:
                courseid = int(crudo.get("courseid"))
            except (TypeError, ValueError):
                continue
            registros[courseid] = crudo
        return registros

    def _guardar(self, registros: dict[int, dict]) -> None:
        escribir_json(
            self.ruta,
            {"matriculas": [registros[clave] for clave in sorted(registros)]},
        )

    def obtener(self, courseid: int) -> dict | None:
        return self._leer().get(int(courseid))

    def marcar(self, courseid: int, estado: str, regla: str, **extra: object) -> dict:
        registros = self._leer()
        anterior = registros.get(int(courseid), {})
        registro = dict(anterior)
        registro.update(
            {
                "courseid": int(courseid),
                "estado": estado,
                "regla": regla,
                "ts": self._marca(),
            }
        )
        registro.update(extra)
        registros[int(courseid)] = registro
        self._guardar(registros)
        return registro

    def pendientes(self, *, cerrar_todo: bool = False) -> list[dict]:
        pendientes: list[dict] = []
        for registro in self._leer().values():
            if registro.get("preexistente"):
                continue
            if registro.get("regla") != "temporal":
                continue
            estado = str(registro.get("estado") or "")
            if estado in ABIERTOS:
                pendientes.append(registro)
            elif cerrar_todo and estado not in {"cerrado", "preexistente"}:
                pendientes.append(registro)
        return sorted(pendientes, key=lambda registro: int(registro["courseid"]))

    def todos(self) -> list[dict]:
        return [registro for _, registro in sorted(self._leer().items())]

    @staticmethod
    def ahora() -> str:
        return ahora()
