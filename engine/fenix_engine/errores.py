"""Memoria append-only de errores humanos y ranking de revisión prioritaria."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from .paths import raiz


def ruta_errores(home: Path | None = None) -> Path:
    base = Path(home) if home is not None else raiz()
    return base / "aprendizaje" / "errores.jsonl"


def registrar_error(error: dict, home: Path | None = None) -> dict:
    """Agrega una línea a errores.jsonl; nunca modifica verdad ni borra historia."""
    if not isinstance(error, dict):
        raise ValueError("el error debe ser un objeto")
    registro = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "documento": str(error.get("documento") or ""),
        "proyecto": str(error.get("proyecto") or ""),
        "item_id": str(error.get("item_id") or ""),
        "tipo": str(error.get("tipo") or "otro"),
        "campo": str(error.get("campo") or ""),
        "valor_anterior": error.get("valor_anterior"),
        "valor_nuevo": error.get("valor_nuevo"),
        "origen": str(error.get("origen") or "humano"),
        "parser_version": str(error.get("parser_version") or ""),
        "nota": str(error.get("nota") or ""),
    }
    if not registro["proyecto"] and not registro["documento"]:
        raise ValueError("falta proyecto o documento en el error")
    ruta = ruta_errores(home)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n")
    return registro


def cargar_errores(home: Path | None = None) -> list[dict]:
    ruta = ruta_errores(home)
    if not ruta.is_file():
        return []
    salida: list[dict] = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        try:
            dato = json.loads(linea)
        except ValueError:
            continue
        if isinstance(dato, dict):
            salida.append(dato)
    return salida


def _leer_json(ruta: Path) -> dict:
    try:
        dato = json.loads(ruta.read_text(encoding="utf-8"))
        return dato if isinstance(dato, dict) else {}
    except (OSError, ValueError):
        return {}


def sugerir_revision(home: Path | None = None) -> list[dict]:
    """Ranking reproducible de proyectos que más necesitan revisión humana."""
    base = Path(home) if home is not None else raiz()
    errores = cargar_errores(base)
    conteo_errores: dict[str, int] = {}
    for error in errores:
        clave = str(error.get("proyecto") or error.get("documento") or "")
        if clave:
            conteo_errores[clave] = conteo_errores.get(clave, 0) + 1
    from .parse import PARSER_HASH, PARSER_VERSION
    from .verdad import cargar, comparar_detallado

    filas: list[dict] = []
    proyectos = base / "proyectos"
    if not proyectos.is_dir():
        return []
    for carpeta in sorted(proyectos.glob("*")):
        if not carpeta.is_dir():
            continue
        motivos: list[str] = []
        puntaje = 0.0
        verdad_ruta = carpeta / "verdad" / "verdad.json"
        borrador_ruta = carpeta / "verdad" / "borrador.json"
        fuente_verdad = verdad_ruta if verdad_ruta.is_file() else borrador_ruta
        if not fuente_verdad.is_file():
            continue
        datos_verdad = _leer_json(fuente_verdad)
        version = datos_verdad.get("plantilla_version", 2)
        if isinstance(version, bool) or not isinstance(version, int) or version < 3:
            puntaje += 2.0
            motivos.append("plantilla_version_anterior")
        fidelidad = _leer_json(carpeta / "work" / "fidelidad.json")
        if fidelidad:
            docs = fidelidad.get("documentos") or {}
            if docs.get("rota"):
                puntaje += 4.0
                motivos.append("fidelidad_rota")
            elif docs.get("dudosa"):
                puntaje += 2.0
                motivos.append("fidelidad_dudosa")
        else:
            motivos.append("sin_fidelidad")
        if not (carpeta / "work" / "lineas.json").is_file():
            puntaje += 0.5
            motivos.append("sin_lineas")
        parsed = _leer_json(carpeta / "work" / "parsed.json")
        if parsed:
            if (
                parsed.get("parser_version") != PARSER_VERSION
                or parsed.get("parser_hash") != PARSER_HASH
            ):
                puntaje += 1.0
                motivos.append("parseo_desactualizado")
            if fuente_verdad == verdad_ruta and fuente_verdad.is_file():
                try:
                    verdad = cargar(fuente_verdad)
                    detalle = comparar_detallado(verdad, parsed)
                    diffs = len(detalle.get("diferencias") or [])
                    if diffs:
                        puntaje += min(5.0, diffs * 0.2)
                        motivos.append(f"diferencias_verdad_parser:{diffs}")
                except Exception:  # noqa: BLE001
                    motivos.append("verdad_no_comparable")
        notas = datos_verdad.get("notas") or []
        if isinstance(notas, list) and notas:
            puntaje += min(2.0, len(notas) * 0.25)
            motivos.append(f"notas_abiertas:{len(notas)}")
        errores_previos = conteo_errores.get(carpeta.name, 0)
        if errores_previos:
            puntaje += min(2.0, errores_previos * 0.5)
            motivos.append(f"errores_previos:{errores_previos}")
        filas.append(
            {
                "proyecto": carpeta.name,
                "puntaje": round(puntaje, 2),
                "motivos": motivos,
                "fuente": "verdad" if fuente_verdad == verdad_ruta else "borrador",
            }
        )
    return sorted(filas, key=lambda fila: (-fila["puntaje"], fila["proyecto"]))
