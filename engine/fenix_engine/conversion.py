"""Conversión de formatos de oficina a PDF con LibreOffice.

Es el paso previo a la ingesta de todo lo que no es PDF (``formatos.py``). Se
usa ``soffice --headless`` con el filtro de exportación de la familia del
archivo (Writer, Impress, Calc). No hay dependencias Python nuevas.

Nada se descarta por un fallo de conversión: el llamador deja el original en
``raw/`` y la ingesta lo marca ``pendiente_conversion`` con el motivo. Este
módulo devuelve motivos explícitos (binario ausente, timeout, código de salida,
PDF no producido) para que la consola pueda decir qué archivo falló y por qué.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from .formatos import es_convertible, filtro_pdf, sufijo

TIEMPO_CONVERSION = 180


def _binario() -> str | None:
    """Ruta de LibreOffice, o ``None`` si no está instalado."""
    return shutil.which("soffice") or shutil.which("libreoffice")


def _perfil_libreoffice() -> Path:
    """Perfil aislado por proceso: evita el bloqueo de una instancia abierta."""
    return Path(tempfile.gettempdir()) / f"fenix-libreoffice-{os.getpid()}"


def convertir_a_pdf(archivo: Path, destino: Path) -> tuple[Path | None, str]:
    """Convierte ``archivo`` a PDF dentro de ``destino``.

    Devuelve ``(pdf, "")`` si convirtió y ``(None, motivo)`` si no. El motivo
    está pensado para mostrarse tal cual: nombra la causa concreta. No borra ni
    mueve el original nunca; eso lo decide el llamador.
    """
    archivo = Path(archivo)
    destino = Path(destino)
    if not archivo.is_file():
        return None, f"no existe el archivo {archivo}"
    if not es_convertible(archivo.suffix):
        return None, f"'{sufijo(archivo)}' no es un formato convertible"
    binario = _binario()
    if not binario:
        return None, "LibreOffice no está instalado (falta soffice/libreoffice)"
    destino.mkdir(parents=True, exist_ok=True)
    filtro = filtro_pdf(archivo.suffix)
    formato = f"pdf:{filtro}" if filtro else "pdf"
    orden = [
        binario,
        "--headless",
        "--norestore",
        "--nologo",
        f"-env:UserInstallation={_perfil_libreoffice().as_uri()}",
        "--convert-to",
        formato,
        "--outdir",
        str(destino),
        str(archivo),
    ]
    try:
        proc = subprocess.run(
            orden, capture_output=True, text=True, timeout=TIEMPO_CONVERSION
        )
    except subprocess.TimeoutExpired:
        return None, (
            f"LibreOffice excedió {TIEMPO_CONVERSION} s convirtiendo "
            f"{archivo.name}"
        )
    except OSError as exc:
        return None, f"no se pudo ejecutar LibreOffice: {exc}"
    pdf = destino / f"{archivo.stem}.pdf"
    if proc.returncode != 0:
        detalle = _detalle(proc)
        return None, f"LibreOffice falló (código {proc.returncode}){detalle}"
    if not pdf.is_file() or pdf.stat().st_size == 0:
        detalle = _detalle(proc)
        return None, f"LibreOffice no produjo {pdf.name}{detalle}"
    return pdf, ""


def _detalle(proc: subprocess.CompletedProcess) -> str:
    """Primeras líneas de stderr/stdout de LibreOffice, para el mensaje."""
    texto = " ".join(
        parte.strip() for parte in (proc.stderr or "", proc.stdout or "") if parte
    )
    texto = " ".join(texto.split())
    return f": {texto[:300]}" if texto else ""


def preparar_convertibles(
    raw: Path, convertir: Callable[[Path, Path], tuple[Path | None, str]] | None = None
) -> list[dict]:
    """Convierte a PDF cada archivo convertible de ``raw`` y archiva el original.

    Devuelve una fila por archivo convertible con ``archivo``, ``pdf``, ``ok``
    y ``motivo``. Un fallo **no** interrumpe el lote: el original queda en
    ``raw/`` y la ingesta lo reporta como ``pendiente_conversion``.

    Si ya existe ``<tallo>.pdf`` con contenido, se reutiliza (no se sobrescribe
    un PDF que pudo haber llegado aparte) y el original se archiva igual.
    ``convertir`` permite inyectar la función en tests; por defecto es
    ``convertir_a_pdf``.
    """
    raw = Path(raw)
    convertir = convertir or convertir_a_pdf
    originales = raw / "originales"
    resultados: list[dict] = []
    for archivo in sorted(
        (p for p in raw.iterdir() if p.is_file() and es_convertible(p))
        if raw.is_dir()
        else [],
        key=lambda p: p.name.casefold(),
    ):
        objetivo = raw / f"{archivo.stem}.pdf"
        motivo = ""
        pdf: Path | None = None
        if objetivo.is_file() and objetivo.stat().st_size > 0:
            pdf = objetivo
            motivo = "pdf_existente"
        else:
            pdf, motivo = convertir(archivo, raw)
        if pdf is not None:
            _archivar(archivo, originales)
            resultados.append(
                {"archivo": archivo, "pdf": pdf, "ok": True, "motivo": motivo}
            )
        else:
            resultados.append(
                {"archivo": archivo, "pdf": None, "ok": False, "motivo": motivo}
            )
    return resultados


def _archivar(archivo: Path, originales: Path) -> None:
    """Mueve el original a ``raw/originales/`` sin pisar silenciosamente."""
    originales.mkdir(parents=True, exist_ok=True)
    destino = originales / archivo.name
    if destino.exists():
        destino.unlink()
    shutil.move(str(archivo), str(destino))
