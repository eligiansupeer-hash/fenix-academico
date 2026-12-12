"""Lectura de credenciales desde gnome-keyring (secret-tool) o variables de entorno.

Nunca se imprime, loguea ni devuelve el usuario o la clave en un mensaje.
`Credenciales.__repr__` está redactado a propósito.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

from .errores import SinCredenciales

SERVICIO = "campus"
TIMEOUT_SECRET_TOOL = 5


@dataclass(frozen=True, init=False)
class Credenciales:
    usuario: str
    clave: str

    def __init__(self, usuario: str, clave: str) -> None:
        object.__setattr__(self, "usuario", usuario)
        object.__setattr__(self, "clave", clave)

    def __repr__(self) -> str:
        return "Credenciales(usuario=<oculto>, clave=<oculta>)"

    __str__ = __repr__


def _secret_tool() -> str | None:
    return shutil.which("secret-tool")


def _ejecutar(argumentos: list[str]) -> subprocess.CompletedProcess[str] | None:
    binario = _secret_tool()
    if not binario:
        return None
    try:
        return subprocess.run(
            [binario, *argumentos],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECRET_TOOL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def usuarios_en_keyring() -> list[str]:
    """Usuarios con una entrada `servicio=campus`, leídos sin exponer el secreto.

    `secret-tool search` imprime también el secreto; se descarta esa línea y no
    se guarda en ningún lado.
    """
    proc = _ejecutar(["search", "--all", "servicio", SERVICIO])
    if proc is None or proc.returncode != 0:
        return []
    encontrados: list[str] = []
    # `secret-tool search` imprime los atributos en stderr y el secreto en stdout
    # (verificado con secret-tool de libsecret en Debian). Se leen ambos por si
    # cambia entre versiones; el secreto nunca se parsea.
    for linea in (*proc.stderr.splitlines(), *proc.stdout.splitlines()):
        prefijo = "attribute.usuario = "
        if linea.startswith(prefijo):
            usuario = linea[len(prefijo) :].strip()
            if usuario and usuario not in encontrados:
                encontrados.append(usuario)
    return encontrados


def clave_en_keyring(usuario: str) -> str | None:
    proc = _ejecutar(["lookup", "servicio", SERVICIO, "usuario", usuario])
    if proc is None or proc.returncode != 0:
        return None
    clave = proc.stdout.rstrip("\n")
    return clave or None


def clave_matriculacion(courseid: int) -> str | None:
    """Clave de auto-matriculación del aula, desde entorno o keyring.

    Se usa `servicio=campus-clave`, `usuario=<courseid>`. Nunca se imprime.
    """
    identificador = str(int(courseid))
    especifica = os.environ.get(f"CAMPUS_ENROL_KEY_{identificador}", "")
    if especifica:
        return especifica
    general = os.environ.get("CAMPUS_ENROL_KEY", "")
    if general:
        return general
    return clave_en_keyring(identificador) if _secret_tool() else None


def cargar(usuario: str | None = None) -> Credenciales:
    """Devuelve credenciales o falla con `SinCredenciales` sin datos en el mensaje.

    Prioridad:
      1. usuario explícito / CAMPUS_USER / entrada única en secret-tool;
      2. clave en secret-tool para ese usuario;
      3. CAMPUS_PASS como respaldo.
    """
    usuario_env = os.environ.get("CAMPUS_USER", "").strip()
    clave_env = os.environ.get("CAMPUS_PASS", "")

    usuario_final = (usuario or "").strip() or usuario_env
    if not usuario_final:
        candidatos = usuarios_en_keyring()
        if len(candidatos) == 1:
            usuario_final = candidatos[0]
        elif len(candidatos) > 1:
            raise SinCredenciales("hay varias entradas; definí CAMPUS_USER para elegir una")
        else:
            raise SinCredenciales("no hay entrada en secret-tool ni CAMPUS_USER/CAMPUS_PASS")

    clave_final = clave_en_keyring(usuario_final)
    if not clave_final:
        clave_final = clave_env

    if not usuario_final or not clave_final:
        raise SinCredenciales("no hay entrada en secret-tool ni CAMPUS_USER/CAMPUS_PASS")

    return Credenciales(usuario_final, clave_final)
