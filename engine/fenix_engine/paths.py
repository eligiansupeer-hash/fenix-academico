"""Rutas y proyecto. La carpeta del proyecto ES el estado."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")) / "proyectos"


def slug(texto: str) -> str:
    normal = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    limpio = re.sub(r"[^a-zA-Z0-9]+", "-", normal).strip("-").lower()
    return limpio or "proyecto"


def proyecto(nombre: str) -> Path:
    ruta = home() / slug(nombre)
    if not ruta.is_dir():
        raise SystemExit(f"[error] no existe el proyecto: {ruta}")
    return ruta


def crear(nombre: str, catedra: str = "", carrera: str = "") -> Path:
    ruta = home() / slug(nombre)
    for sub in ("raw", "work", "out"):
        (ruta / sub).mkdir(parents=True, exist_ok=True)
    meta = ruta / "proyecto.json"
    if not meta.exists():
        meta.write_text(
            json.dumps(
                {
                    "id": slug(nombre),
                    "catedra": catedra or nombre,
                    "carrera": carrera,
                    "estado": "creado",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return ruta


def leer_json(ruta: Path):
    return json.loads(ruta.read_text(encoding="utf-8"))


def escribir_json(ruta: Path, data) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
