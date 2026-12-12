"""Archivos de estado privados (0600) y utilidades de fecha."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .errores import EstadoIlegible


def ruta_estado(nombre: str, variable: str) -> Path:
    por_defecto = Path.home() / ".fenix-academico" / nombre
    return Path(os.environ.get(variable, por_defecto)).expanduser()


def ahora() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def leer_json(ruta: Path, nombre: str) -> dict:
    if not ruta.is_file():
        return {}
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raise EstadoIlegible(nombre) from None
    if not isinstance(datos, dict):
        raise EstadoIlegible(nombre)
    return datos


def escribir_json(ruta: Path, datos: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(ruta.parent, 0o700)
    except OSError:
        pass
    descriptor, temporal = tempfile.mkstemp(prefix=".campus-estado-", dir=str(ruta.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            json.dump(datos, archivo, ensure_ascii=False, indent=2)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
        os.chmod(ruta, 0o600)
    except OSError:
        Path(temporal).unlink(missing_ok=True)
        raise


def ruta_matriculas() -> Path:
    return ruta_estado("campus_matriculas.json", "CAMPUS_MATRICULAS")


def ruta_aulas() -> Path:
    return ruta_estado("campus_aulas.json", "CAMPUS_AULAS")
