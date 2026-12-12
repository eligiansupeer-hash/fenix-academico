"""Permite `python -m campus` desde la raíz del repositorio.

El paquete real vive en `campus/campus/`; desde esa carpeta también funciona.
"""

from __future__ import annotations

from campus.campus.cli import ejecutar

if __name__ == "__main__":
    ejecutar()
