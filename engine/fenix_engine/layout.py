"""Reordenador geométrico determinista de páginas PDF (fallback de layout)."""

from __future__ import annotations

from pathlib import Path


def _bloques_pagina(pagina) -> list[dict]:
    datos = pagina.get_text("dict")
    salida = []
    for bloque in datos.get("blocks") or []:
        if bloque.get("type") != 0:
            continue
        lineas = []
        for linea in bloque.get("lines") or []:
            texto = "".join(
                str(span.get("text") or "")
                for span in linea.get("spans") or []
                if span.get("text")
            ).strip()
            if texto:
                lineas.append(texto)
        if not lineas:
            continue
        x0, y0, x1, y1 = (float(v) for v in bloque.get("bbox") or (0, 0, 0, 0))
        salida.append(
            {
                "texto": "\n".join(lineas),
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
            }
        )
    return salida


def ordenar_bloques(bloques: list[dict], ancho_pagina: float) -> list[dict]:
    """Ordena bloques por columnas si detecta dos columnas; si no, por y/x."""
    izquierda = [b for b in bloques if b["x1"] <= ancho_pagina * 0.55]
    derecha = [b for b in bloques if b["x0"] >= ancho_pagina * 0.45]
    es_dos_columnas = (
        len(izquierda) >= 2
        and len(derecha) >= 2
        and max(b["x1"] for b in izquierda) <= min(b["x0"] for b in derecha) + ancho_pagina * 0.10
    )
    if es_dos_columnas:
        return sorted(izquierda, key=lambda b: (round(b["y0"], 1), b["x0"])) + sorted(
            derecha, key=lambda b: (round(b["y0"], 1), b["x0"])
        )
    return sorted(bloques, key=lambda b: (round(b["y0"], 1), round(b["x0"], 1)))


def extraer_pdf_reordenado(archivo: Path) -> list[dict]:
    """Extrae el PDF con orden de lectura geométrico (para fallback)."""
    import pymupdf

    paginas: list[dict] = []
    with pymupdf.open(archivo) as doc:
        for numero, pagina in enumerate(doc, start=1):
            bloques = _bloques_pagina(pagina)
            ordenados = ordenar_bloques(bloques, float(pagina.rect.width or 0))
            texto = "\n".join(b["texto"] for b in ordenados)
            paginas.append({"pagina": numero, "texto": texto, "chars": len(texto)})
    return paginas


def layout_recomendado(fidelidad: dict | None) -> bool:
    """Solo recomienda layout si la fidelidad medida falló (orden/acuerdo)."""
    if not isinstance(fidelidad, dict):
        return False
    for fuente in fidelidad.get("fuentes") or []:
        for pagina in fuente.get("paginas") or []:
            if pagina.get("bandera") in {"dudosa", "rota"}:
                if pagina.get("motivo") in {"orden_bajo", "acuerdo_bajo", "acuerdo_roto"}:
                    return True
    return False
