# ruff: noqa: E501, E741
"""Compatibilidad: el pool de proveedores ahora vive en el motor.

``fenix_engine.proveedores`` es la implementación única; este módulo reexporta
la API para los scripts del laboratorio que ya la importaban desde ``lab``.
"""

from __future__ import annotations

from fenix_engine.proveedores import (  # noqa: F401
    CACHE,
    SECRETS,
    _claves_lista,
    _definiciones,
    _guardar_preferencia,
    _preferencia,
    _secretos,
    _telemetria,
    chat,
    probar_proveedores,
)

__all__ = [
    "CACHE",
    "SECRETS",
    "chat",
    "probar_proveedores",
]
