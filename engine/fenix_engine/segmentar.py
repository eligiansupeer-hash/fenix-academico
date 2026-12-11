"""Segmentación de un PDF que contiene varios programas de cátedra.

Caso real: un "diseño curricular" de carrera publica las 18 asignaturas en un solo
archivo, cada una con su carga horaria, fundamentación, contenidos y bibliografía.
Parsearlo entero produce un colapso; segmentarlo devuelve N programas.
"""

from __future__ import annotations

import re

# Encabezado de asignatura: línea en mayúsculas, con varias palabras.
_MAYUSCULAS = re.compile(r"^[A-ZÁÉÍÓÚÑÜ0-9][A-ZÁÉÍÓÚÑÜ0-9\s\-.,:()/]{5,69}$")
# La señal fuerte: la línea siguiente declara la carga horaria.
_CARGA = re.compile(r"^\s*Carga\s+Horaria\s*[:.]", re.IGNORECASE)
# Palabras que nunca son nombre de asignatura.
_NO_ASIGNATURA = re.compile(
    r"^(UNIDAD|BOLILLA|CONTENIDOS?|BIBLIOGRAF|PROGRAMA|PRIMER|SEGUNDO|TERCER|CUARTO|QUINTO|ANEXO"
    r"|TOTAL|CAMPO|ÁREA|AREA|OBJETIVOS?|FUNDAMENTACIÓN|EVALUACIÓN|BIBLIOGRAFIA)",
    re.IGNORECASE,
)
# Palabras que descalifican aunque estén en el medio del nombre.
_EXCLUIR = re.compile(r"\b(CURRICULAR|CORRELATIVIDADES|R[EÉ]GIMEN|ANEXO|TOTAL)\b", re.IGNORECASE)


def _es_asignatura(linea: str) -> bool:
    if not _MAYUSCULAS.match(linea):
        return False
    if _NO_ASIGNATURA.match(linea) or _EXCLUIR.search(linea):
        return False
    if sum(1 for c in linea if c.isalpha()) < 6:
        return False
    # Una sola palabra larga también es asignatura ("FARMACOLOGÍA").
    return len(linea.split()) >= 2 or len(linea) >= 8


def segmentar(paginas: list[dict]) -> list[dict]:
    """Devuelve [{asignatura, pagina, paginas:[...]}] o [] si no hay patrón claro."""
    lineas: list[tuple[int, str]] = []
    for bloque in paginas:
        for linea in bloque.get("texto", "").split("\n"):
            if linea.strip():
                lineas.append((bloque["pagina"], linea.strip()))

    cortes: list[int] = []
    for i, (_, linea) in enumerate(lineas):
        if not _es_asignatura(linea):
            continue
        siguiente = ""
        for j in range(i + 1, min(i + 3, len(lineas))):
            siguiente = lineas[j][1]
            break
        if _CARGA.search(siguiente):
            cortes.append(i)

    if len(cortes) < 3:
        return []

    segmentos: list[dict] = []
    for k, inicio in enumerate(cortes):
        fin = cortes[k + 1] if k + 1 < len(cortes) else len(lineas)
        cuerpo = lineas[inicio:fin]
        segmentos.append(
            {
                "asignatura": lineas[inicio][1],
                "pagina": lineas[inicio][0],
                "paginas": [
                    {"pagina": pag, "texto": "\n".join(texto for p, texto in cuerpo if p == pag)}
                    for pag in sorted({p for p, _ in cuerpo})
                ],
                "lineas": fin - inicio,
            }
        )
    return segmentos
