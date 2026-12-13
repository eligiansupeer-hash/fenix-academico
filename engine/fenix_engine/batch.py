"""Procesamiento por lotes: una carpeta de programas -> reporte de calidad.

Es la herramienta de validación del motor: corre ingest + parse sobre cada PDF y
devuelve una tabla con el veredicto, sin intervención humana.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .conversion import preparar_convertibles
from .formatos import ENTRADAS
from .ingest import ingerir
from .parse import parsear_proyecto
from .paths import crear, escribir_json


def procesar_carpeta(carpeta: Path, destino: Path | None = None) -> list[dict]:
    archivos = sorted(
        a for a in carpeta.iterdir() if a.is_file() and a.suffix.lower() in ENTRADAS
    )
    filas: list[dict] = []
    for archivo in archivos:
        nombre = archivo.stem[:60]
        try:
            ruta = crear(nombre, catedra=nombre)
            copia = ruta / "raw" / archivo.name
            if not copia.exists():
                shutil.copy2(archivo, copia)
            # Todo formato de oficina se convierte a PDF antes de ingerir. Un
            # fallo no corta el lote: queda `pendiente_conversion`.
            conversiones = preparar_convertibles(ruta / "raw")
            fallidas = [c for c in conversiones if not c["ok"]]
            ingerir(ruta)
            resultado = parsear_proyecto(ruta)
            calidad = resultado.get("calidad", {})
            motivos = list(calidad.get("motivos", []))
            for conversion in fallidas:
                motivos.append(
                    f"pendiente_conversion:{conversion['archivo'].name}"
                    f" ({conversion['motivo']})"
                )
            filas.append(
                {
                    "archivo": archivo.name,
                    "proyecto": ruta.name,
                    "tipo": resultado.get("tipo_documento", "?"),
                    "nivel": calidad.get("nivel", "?"),
                    "motivos": motivos,
                    "unidades": calidad.get("unidades", 0),
                    "puntos": calidad.get("puntos", 0),
                    "citas": calidad.get("citas", 0),
                    "rechazadas": calidad.get("citas_rechazadas", 0),
                }
            )
        except SystemExit as exc:  # error controlado del motor
            filas.append(
                {
                    "archivo": archivo.name,
                    "proyecto": "-",
                    "tipo": "-",
                    "nivel": "error",
                    "motivos": [str(exc)],
                    "unidades": 0,
                    "puntos": 0,
                    "citas": 0,
                    "rechazadas": 0,
                }
            )
        except Exception as exc:  # noqa: BLE001 - el lote no debe cortarse
            filas.append(
                {
                    "archivo": archivo.name,
                    "proyecto": "-",
                    "tipo": "-",
                    "nivel": "error",
                    "motivos": [f"{type(exc).__name__}: {exc}"],
                    "unidades": 0,
                    "puntos": 0,
                    "citas": 0,
                    "rechazadas": 0,
                }
            )

    if destino:
        escribir_json(destino / "reporte.json", {"filas": filas})
        _escribir_markdown(destino, filas)
    return filas


def _escribir_markdown(destino: Path, filas: list[dict]) -> None:
    ok = sum(1 for f in filas if f["nivel"] == "ok")
    lineas = [
        "# Reporte de ingestión",
        "",
        f"{ok}/{len(filas)} documentos con calidad `ok`.",
        "",
        "| archivo | tipo | calidad | unid | pts | citas | motivos |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in filas:
        motivos = ", ".join(f["motivos"]) or "—"
        lineas.append(
            f"| {f['archivo']} | {f['tipo']} | **{f['nivel']}** | {f['unidades']} "
            f"| {f['puntos']} | {f['citas']} | {motivos} |"
        )
    (destino / "reporte.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")


def imprimir_tabla(filas: list[dict]) -> None:
    print(f"\n{'archivo':34} {'tipo':16} {'nivel':9} {'unid':>5} {'pts':>5} {'cit':>5}  motivos")
    print("-" * 118)
    for f in filas:
        print(
            f"{f['archivo'][:34]:34} {f['tipo'][:16]:16} {f['nivel']:9} "
            f"{f['unidades']:5} {f['puntos']:5} {f['citas']:5}  {','.join(f['motivos'])[:34]}"
        )
    ok = sum(1 for f in filas if f["nivel"] == "ok")
    print(f"\n{ok}/{len(filas)} procesados con calidad ok")
