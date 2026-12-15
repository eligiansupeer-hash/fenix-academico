"""Ingesta: PDF -> texto por página. Nada de interpretación acá."""

from __future__ import annotations

import hashlib
import re
import statistics
import unicodedata
from pathlib import Path

# El vocabulario del parser está congelado en el tag ``parser-2026-12-12.9``.
# Se reutiliza su regex de viñeta en vez de reimplementarla: la ingesta debe
# medir exactamente lo que mide el motor.
from .formatos import es_convertible, motivo_sin_soporte
from .parse import _VINETA_LINEA
from .paths import escribir_json, leer_json

# Marcas que deja nuestro propio pipeline en un documento generado. No son
# señales de extracción defectuosa: son señales de que la fuente no es un
# programa real. Un programa real declara institución, facultad, carrera y año.
MARCAS_SINTETICAS = (
    "Modo: core_v21",
    "Estrategia Fenix",
    "Proyecto persistente",
    "Inventario presente",
    "Universidad: Sin especificar",
)


def sha256(archivo: Path) -> str:
    h = hashlib.sha256()
    with archivo.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def extraer_pdf(archivo: Path) -> list[dict]:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependencia declarada
        raise SystemExit("[error] falta PyMuPDF: pip install pymupdf") from exc

    paginas: list[dict] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            texto = pagina.get_text("text").strip()
            paginas.append({"pagina": numero, "texto": texto, "chars": len(texto)})
    return paginas


def _extraer_paginas(
    archivo: Path, *, layout: bool = False, ocr: bool = False
) -> list[dict]:
    if ocr:
        from .ocr import extraer_pdf_con_ocr

        return extraer_pdf_con_ocr(archivo)
    if layout:
        from .layout import extraer_pdf_reordenado

        return extraer_pdf_reordenado(archivo)
    return extraer_pdf(archivo)


# Bit 4 de los flags de un span en PyMuPDF = negrita.
FLAG_NEGRITA = 16


def lineas_de_pdf(archivo: Path) -> list[dict]:
    """Líneas de un PDF con la forma que ``get_text("text")`` tira a la basura.

    Una entrada por línea visual, en el orden en que PyMuPDF la lee. ``indice``
    es global y 0-based. ``sangria`` es el x0 de la línea menos el margen
    izquierdo de su página, así que la primera columna vale 0. ``negrita`` es
    la proporción de caracteres en spans con el flag de negrita. ``alto_pagina``
    viaja con la línea para que las señales puedan usar la posición relativa.

    No interpreta nada: extrae y mide. El parser actual sigue leyendo solo
    ``extracted.json``; este formato es aditivo.
    """
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependencia declarada
        raise SystemExit("[error] falta PyMuPDF: pip install pymupdf") from exc

    lineas: list[dict] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            datos = pagina.get_text("dict")
            bloques = [b for b in datos.get("blocks") or [] if b.get("type") == 0]
            margen = min(
                (float(b["bbox"][0]) for b in bloques if b.get("lines")),
                default=0.0,
            )
            alto = float(pagina.rect.height or 0.0)
            for bloque in bloques:
                for linea in bloque.get("lines") or []:
                    spans = [s for s in linea.get("spans") or [] if s.get("text")]
                    texto = "".join(str(s["text"]) for s in spans).strip()
                    if not texto:
                        continue
                    tamanos = [float(s.get("size") or 0.0) for s in spans]
                    caracteres = sum(len(str(s["text"])) for s in spans)
                    en_negrita = sum(
                        len(str(s["text"]))
                        for s in spans
                        if int(s.get("flags") or 0) & FLAG_NEGRITA
                    )
                    x0 = float(linea["bbox"][0])
                    lineas.append(
                        {
                            "texto": texto,
                            "pagina": numero,
                            "indice": len(lineas),
                            "tamano": round(statistics.median(tamanos), 2) if tamanos else 0.0,
                            "negrita": round(en_negrita / caracteres, 3) if caracteres else 0.0,
                            "sangria": round(max(0.0, x0 - margen), 2),
                            "y0": round(float(linea["bbox"][1]), 2),
                            "es_vineta": bool(_VINETA_LINEA.match(texto)),
                            "alto_pagina": round(alto, 2),
                        }
                    )
    return lineas


def _pdf_gemelo(archivo: Path, raw: Path) -> Path | None:
    """PDF convertido de un archivo de oficina: mismo tallo, extensión .pdf.

    La CLI deja el PDF en ``raw/`` y archiva el original en
    ``raw/originales/``; la ingesta acepta las dos ubicaciones para el gemelo.
    """
    for carpeta in (raw, raw / "originales"):
        candidato = carpeta / f"{archivo.stem}.pdf"
        if candidato.is_file() and candidato != archivo:
            return candidato
    return None


def ingerir(
    ruta: Path,
    formato: bool = True,
    *,
    layout: bool = False,
    ocr: bool = False,
) -> dict:
    raw = ruta / "raw"
    archivos = sorted(p for p in raw.iterdir() if p.is_file() and not p.name.startswith("."))
    if not archivos:
        raise SystemExit(f"[error] no hay archivos en {raw}")

    # Un .doc/.pptx/.odt con su PDF convertido al lado se lee del PDF. El PDF
    # no se duplica como fuente aparte: el original manda como nombre.
    gemelos = {}
    for archivo in archivos:
        if es_convertible(archivo.suffix):
            gemelo = _pdf_gemelo(archivo, raw)
            if gemelo is not None:
                gemelos[archivo.name] = gemelo
    reclamados = {pdf.resolve() for pdf in gemelos.values()}

    fuentes = []
    lineas_fuentes: list[dict] = []
    for archivo in archivos:
        if archivo.resolve() in reclamados:
            continue
        entrada = {
            "id": f"F{len(fuentes) + 1:02d}",
            "archivo": archivo.name,
            "sha256": sha256(archivo),
            "paginas": 0,
        }
        if archivo.suffix.lower() == ".pdf":
            paginas = _extraer_paginas(archivo, layout=layout, ocr=ocr)
            entrada["paginas"] = len(paginas)
            entrada["texto"] = paginas
            if formato:
                lineas_fuentes.append(
                    {
                        "id": entrada["id"],
                        "archivo": archivo.name,
                        "lineas": lineas_de_pdf(archivo),
                    }
                )
        elif archivo.name in gemelos:
            # No inventa texto: copia exactamente lo que hay en el PDF gemelo.
            gemelo = gemelos[archivo.name]
            paginas = _extraer_paginas(gemelo, layout=layout, ocr=ocr)
            entrada["paginas"] = len(paginas)
            entrada["texto"] = paginas
            entrada["estado"] = "convertido"
            entrada["pdf"] = gemelo.name
            if formato:
                lineas_fuentes.append(
                    {
                        "id": entrada["id"],
                        "archivo": archivo.name,
                        "lineas": lineas_de_pdf(gemelo),
                    }
                )
        elif es_convertible(archivo.suffix):
            entrada["estado"] = "pendiente_conversion"
            entrada["motivo"] = (
                f"no existe {archivo.stem}.pdf en raw/: convertí el original "
                "con LibreOffice o entregá el PDF"
            )
        else:
            entrada["estado"] = "formato_no_soportado"
            entrada["motivo"] = motivo_sin_soporte(archivo.suffix)
        fuentes.append(entrada)

    salida = {"fuentes": fuentes}
    escribir_json(ruta / "work" / "extracted.json", salida)
    if formato:
        # Archivo aparte: `extracted.json` conserva exactamente su contrato.
        escribir_json(
            ruta / "work" / "lineas.json",
            {
                "fuentes": lineas_fuentes,
                "totales": {
                    "fuentes": len(lineas_fuentes),
                    "lineas": sum(len(f["lineas"]) for f in lineas_fuentes),
                },
            },
        )
    return salida


def generar_lineas(ruta: Path) -> dict:
    """Genera ``work/lineas.json`` desde ``raw/`` sin tocar extracted ni verdad.

    Reutiliza la misma lógica de fuentes que la ingesta (PDF directo o gemelo
    convertido de un ofimático) y escribe solo ``work/lineas.json``.
    """
    raw = ruta / "raw"
    archivos = sorted(
        p for p in raw.iterdir() if p.is_file() and not p.name.startswith(".")
    ) if raw.is_dir() else []
    gemelos: dict[str, Path] = {}
    for archivo in archivos:
        if es_convertible(archivo.suffix):
            gemelo = _pdf_gemelo(archivo, raw)
            if gemelo is not None:
                gemelos[archivo.name] = gemelo
    reclamados = {pdf.resolve() for pdf in gemelos.values()}
    fuentes_lineas: list[dict] = []
    for archivo in archivos:
        if archivo.resolve() in reclamados:
            continue
        if archivo.suffix.lower() == ".pdf":
            fuentes_lineas.append(
                {
                    "id": f"F{len(fuentes_lineas) + 1:02d}",
                    "archivo": archivo.name,
                    "lineas": lineas_de_pdf(archivo),
                }
            )
        elif archivo.name in gemelos:
            gemelo = gemelos[archivo.name]
            fuentes_lineas.append(
                {
                    "id": f"F{len(fuentes_lineas) + 1:02d}",
                    "archivo": archivo.name,
                    "lineas": lineas_de_pdf(gemelo),
                }
            )
    salida = {
        "fuentes": fuentes_lineas,
        "totales": {
            "fuentes": len(fuentes_lineas),
            "lineas": sum(len(f["lineas"]) for f in fuentes_lineas),
        },
    }
    escribir_json(ruta / "work" / "lineas.json", salida)
    return salida


def _texto_normalizado(texto: str) -> str:
    """Minúsculas, sin acentos y con espacios/colon normalizados."""
    normal = unicodedata.normalize("NFKD", texto)
    normal = "".join(caracter for caracter in normal if not unicodedata.combining(caracter))
    normal = normal.lower()
    normal = re.sub(r"\s*:\s*", ":", normal)
    return re.sub(r"\s+", " ", normal).strip()


def _marca_normalizada(marca: str) -> str:
    return _texto_normalizado(marca)


def es_fuente_sintetica(paginas: list[dict]) -> tuple[bool, list[str]]:
    """Determina si una fuente es un documento sintético del pipeline.

    Es una validación de **fuente**, separada de ``auditar_extraccion`` (que
    mide la calidad de la extracción). Busca marcas explícitas en el texto
    completo; no infiere por ausencia de institución, para no descartar
    programas reales con encabezados incompletos.

    Devuelve ``(es_sintetica, marcas_encontradas)`` con las marcas en el orden
    canónico de ``MARCAS_SINTETICAS``.
    """
    texto = _texto_normalizado(
        " ".join(str(pagina.get("texto") or "") for pagina in paginas)
    )
    encontradas = [marca for marca in MARCAS_SINTETICAS if _marca_normalizada(marca) in texto]
    return bool(encontradas), encontradas


LIGADURAS = "ﬁﬂﬀﬃﬄﬅ"
UMBRAL_TEXTO_CORTO = 80


def _banderas_pagina(numero: int, texto: str) -> list[str]:
    """Banderas objetivas de una página, sin interpretar el contenido."""
    banderas: list[str] = []
    limpio = texto.strip()
    if not limpio:
        banderas.append("pagina_sin_texto")
    if "\ufffd" in texto:
        banderas.append("caracteres_reemplazo")
    if any(ligadura in texto for ligadura in LIGADURAS):
        banderas.append("ligaduras")
    if limpio and numero > 1 and len(limpio) < UMBRAL_TEXTO_CORTO:
        banderas.append("texto_muy_corto")
    return banderas


def auditar_extraccion(datos: dict) -> dict:
    """Informe determinista de lo que recibe el parser, fuente por página.

    Lee ``extracted.json`` (nunca lo modifica) y cuenta caracteres, palabras y
    señales objetivas de una extracción defectuosa. No usa LLM.
    """
    fuentes: list[dict] = []
    for fuente in datos.get("fuentes") or []:
        paginas: list[dict] = []
        for posicion, pagina in enumerate(fuente.get("texto") or [], start=1):
            texto = str(pagina.get("texto") or "")
            numero = int(pagina.get("pagina") or posicion)
            paginas.append(
                {
                    "pagina": numero,
                    "caracteres": len(texto),
                    "palabras": len(texto.split()),
                    "banderas": _banderas_pagina(numero, texto),
                }
            )
        fuentes.append(
            {
                "id": str(fuente.get("id") or ""),
                "archivo": str(fuente.get("archivo") or ""),
                "estado": str(
                    fuente.get("estado")
                    or ("extraido" if "texto" in fuente else "sin_extractor")
                ),
                "motivo": fuente.get("motivo"),
                "sin_extractor": "texto" not in fuente,
                "paginas": paginas,
                "caracteres": sum(p["caracteres"] for p in paginas),
                "palabras": sum(p["palabras"] for p in paginas),
                "paginas_con_banderas": sum(1 for p in paginas if p["banderas"]),
            }
        )
    return {
        "fuentes": fuentes,
        "totales": {
            "fuentes": len(fuentes),
            "paginas": sum(len(f["paginas"]) for f in fuentes),
            "caracteres": sum(f["caracteres"] for f in fuentes),
            "palabras": sum(f["palabras"] for f in fuentes),
            "paginas_con_banderas": sum(f["paginas_con_banderas"] for f in fuentes),
        },
    }


def estado(ruta: Path) -> dict:
    meta = leer_json(ruta / "proyecto.json")
    etapas = {
        "ingest": (ruta / "work" / "extracted.json").exists(),
        "parse": (ruta / "work" / "parsed.json").exists(),
        "profile": (ruta / "work" / "profile.json").exists(),
        "validate": (ruta / "work" / "validated.json").exists(),
        "assemble": (ruta / "out" / "paquete.fenix.json").exists(),
    }
    return {"proyecto": meta, "etapas": etapas}
