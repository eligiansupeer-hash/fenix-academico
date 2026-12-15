# ruff: noqa: E501, E741
"""Neuronas de rasgos para el laboratorio neuro-simbólico.

Cada rasgo observable del documento (conteos, orden, forma de líneas, ruido,
estructura desconocida) es una neurona con un valor normalizado. Las neuronas
no deciden solas: alimentan a la red de ``red.py`` y a los planes candidatos.
Todo es determinista y no depende de una cátedra ni de un formato concreto.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent

# Vocabulario semilla de rótulos estructurales (no cierra la lista: las
# neuronas aprendidas se suman desde ``neuronas_aprendidas.json``).
TERMINOS_BASE = {
    "unidad": ("unidad", "unidades", "unidad temática", "unidad tematica"),
    "bolilla": ("bolilla", "bolillas"),
    "tema": ("tema", "temas"),
    "parte": ("parte", "partes"),
    "bloque": ("bloque", "bloques", "bloque temático", "bloque tematico"),
    "eje": ("eje", "ejes", "eje temático", "eje tematico"),
    "nucleo": ("núcleo", "nucleo", "núcleo problémico", "nucleo problematico"),
    "modulo": ("módulo", "modulo", "módulos", "modulos"),
    "capitulo": ("capítulo", "capitulo", "capítulos", "capitulos"),
    "guia": ("guía", "guia", "guía de aprendizaje", "guia de aprendizaje"),
    "taller": ("taller", "talleres"),
    "seccion": ("sección", "seccion", "secciones"),
    "contenidos": ("contenido", "contenidos", "contenidos mínimos", "contenidos minimos"),
    "objetivos": ("objetivo", "objetivos", "objetivos generales", "objetivos específicos"),
    "bibliografia": ("bibliografía", "bibliografia", "referencias", "referencias bibliográficas"),
    "anexo": ("anexo", "anexo documental", "anexos", "apéndice", "apendice"),
    "cronograma": ("cronograma", "cronograma de clases", "calendario"),
    "evaluacion": ("evaluación", "evaluacion", "examen", "parcial"),
    "metadatos": ("asignatura", "carrera", "régimen", "regimen", "carga horaria", "equipo"),
    "clase": ("clase", "clases", "encuentro", "encuentros", "semana", "semanas"),
}

_STOP = {
    "de", "la", "el", "los", "las", "y", "e", "o", "u", "en", "del", "al",
    "que", "por", "para", "con", "sin", "un", "una", "unos", "unas", "se",
    "su", "sus", "a", "ante", "bajo", "sobre", "entre", "hacia", "hasta",
    "como", "más", "mas", "no", "ni", "es", "son", "fue", "ser", "esta",
}


def _plano(texto: str) -> str:
    valor = unicodedata.normalize("NFKD", texto or "")
    valor = "".join(c for c in valor if not unicodedata.combining(c))
    return valor.lower()


def _palabras(texto: str) -> list[str]:
    return re.findall(r"[a-z0-9áéíóúñü]+", _plano(texto))


def _lineas_no_vacias(paginas: list[dict]) -> list[tuple[int, str]]:
    salida: list[tuple[int, str]] = []
    for indice, pagina in enumerate(paginas, 1):
        if isinstance(pagina, dict):
            texto = pagina.get("texto") or pagina.get("text") or ""
            numero = int(pagina.get("pagina") or indice)
        else:
            texto, numero = str(pagina), indice
        for linea in str(texto).splitlines():
            if linea.strip():
                salida.append((numero, linea.strip()))
    return salida


def _bordes_repetidos(paginas: list[dict]) -> int:
    """Cantidad de líneas de borde repetidas en >= mitad de páginas."""
    if len(paginas) < 3:
        return 0
    conteo: Counter[str] = Counter()
    for pagina in paginas:
        texto = pagina.get("texto", "") if isinstance(pagina, dict) else str(pagina)
        lineas = [l.strip() for l in str(texto).splitlines() if l.strip()]
        bordes = {_plano(l) for l in lineas[:3] + lineas[-3:] if len(l) >= 8}
        conteo.update(bordes)
    return sum(1 for veces in conteo.values() if veces >= max(3, len(paginas) // 2))


def _marcadores(lineas: list[str]) -> dict[str, int]:
    patrones = {
        "romanos": r"^\s*[ivxlcdm]{1,6}[.)\-]\s+\S",
        "decimales": r"^\s*\d{1,2}(?:\.\d{1,2}){1,3}[.)]?\s+\S",
        "ordinales": r"^\s*\d{1,2}[.)\-–—]\s+\S",
        "letras": r"^\s*[a-z][.)]\s+\S",
        "vinetas": r"^\s*[-–—•●○◦*▪▫·]\s*\S",
        "comillas": r"^\s*[“\"«]",
        "dos_puntos": r":\s*$",
    }
    return {
        nombre: sum(1 for linea in lineas if re.search(patron, linea, re.IGNORECASE))
        for nombre, patron in patrones.items()
    }


def extraer(
    paginas: list[dict],
    neuronas_extra: dict[str, list[str]] | None = None,
) -> dict[str, float]:
    """Convierte las páginas extraídas en un vector de neuronas (0..1).

    ``neuronas_extra`` agrega términos aprendidos: ``nombre -> [variantes]``.
    """
    lineas = [texto for _, texto in _lineas_no_vacias(paginas)]
    plano = " ".join(_plano(linea) for linea in lineas)
    palabras = _palabras(plano)
    total_palabras = max(1, len(palabras))
    n_lineas = max(1, len(lineas))

    features: dict[str, float] = {}
    for nombre, variantes in TERMINOS_BASE.items():
        cuenta = 0
        for variante in variantes:
            cuenta += len(re.findall(rf"\b{re.escape(_plano(variante))}\b", plano))
        features[f"cuenta_{nombre}"] = cuenta / n_lineas
        # Orden de aparición normalizado (0 = no aparece, 1 = al principio).
        pos = min(
            (plano.find(_plano(v)) for v in variantes if plano.find(_plano(v)) >= 0),
            default=-1,
        )
        features[f"orden_{nombre}"] = 0.0 if pos < 0 else round(1 - pos / max(1, len(plano)), 4)

    marcadores = _marcadores(lineas)
    for nombre, cantidad in marcadores.items():
        features[f"marcador_{nombre}"] = cantidad / n_lineas

    # Forma de las líneas.
    mayusculas = sum(
        1 for l in lineas if len(l) <= 80 and any(c.isalpha() for c in l) and l.upper() == l
    )
    cortas = sum(1 for l in lineas if len(l.split()) <= 8)
    largas = sum(1 for l in lineas if len(l) > 300)
    rasgos = {
        "paginas": len(paginas),
        "lineas_por_pagina": n_lineas / max(1, len(paginas)),
        "proporcion_mayusculas": mayusculas / n_lineas,
        "proporcion_cortas": cortas / n_lineas,
        "proporcion_largas": largas / n_lineas,
        "bordes_repetidos": _bordes_repetidos(paginas) / max(1, len(paginas)),
    }
    for nombre, valor in rasgos.items():
        features[nombre] = float(valor)

    # Vocabulario estructural desconocido: líneas cortas en mayúsculas o
    # Title Case que no contienen ningún término semilla.
    vocabulario = _plano(" ".join(v for grupo in TERMINOS_BASE.values() for v in grupo))
    desconocidas: Counter[str] = Counter()
    for linea in lineas:
        texto = linea.strip()
        palabras_linea = re.findall(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{3,}", texto)
        if not palabras_linea or len(palabras_linea) > 7:
            continue
        if len(texto) > 90:
            continue
        if any(p in vocabulario for p in palabras_linea):
            continue
        if any(p in _STOP for p in _plano(texto).split()):
            continue
        es_titulo = texto.upper() == texto or all(
            p[:1].isupper() for p in palabras_linea
        )
        if es_titulo:
            for palabra in palabras_linea:
                if len(palabra) >= 4:
                    desconocidas[_plano(palabra)] += 1
    features["desconocidas_total"] = sum(desconocidas.values()) / n_lineas
    features["desconocidas_distintas"] = len(desconocidas) / max(1, n_lineas)
    features["forma_lineas_cortas"] = cortas / n_lineas
    features["densidad_palabras"] = total_palabras / max(1, len(paginas) * 600)
    if neuronas_extra:
        for nombre, variantes in neuronas_extra.items():
            cuenta = 0
            for variante in variantes:
                cuenta += len(re.findall(rf"\b{re.escape(_plano(variante))}\b", plano))
            features[f"aprendida:{nombre}"] = cuenta / n_lineas

    # Presencia cruda para fingerprints (no normalizada por línea).
    features["_palabras"] = float(total_palabras)
    return features


def vocabulario_desconocido(paginas: list[dict], limite: int = 20) -> list[str]:
    """Palabras de encabezados que no están en el vocabulario semilla."""
    lineas = [texto for _, texto in _lineas_no_vacias(paginas)]
    vocabulario = _plano(" ".join(v for grupo in TERMINOS_BASE.values() for v in grupo))
    conteo: Counter[str] = Counter()
    for linea in lineas:
        texto = linea.strip()
        if len(texto) > 80 or len(texto.split()) > 6:
            continue
        palabras = re.findall(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{4,}", texto)
        if not palabras:
            continue
        if any(_plano(p) in vocabulario for p in palabras):
            continue
        if not (texto.upper() == texto or texto[:1].isupper()):
            continue
        for palabra in palabras:
            if _plano(palabra) not in _STOP:
                conteo[_plano(palabra)] += 1
    return [palabra for palabra, _ in conteo.most_common(limite)]


def firma(features: dict[str, float]) -> str:
    """Huella estable y cuantizada de una configuración de neuronas."""
    seleccion = {
        clave: round(valor, 2)
        for clave, valor in sorted(features.items())
        if not clave.startswith("_") and valor > 0
    }
    texto = json.dumps(seleccion, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def similitud_firma(a: dict[str, float], b: dict[str, float]) -> float:
    """Jaccard ponderada sobre las neuronas activas de dos documentos."""
    claves = {
        k
        for k, v in a.items()
        if not k.startswith("_") and v > 0.02
    } | {
        k
        for k, v in b.items()
        if not k.startswith("_") and v > 0.02
    }
    if not claves:
        return 1.0
    comunes = sum(
        1
        for k in claves
        if a.get(k, 0) > 0.02 and b.get(k, 0) > 0.02
    )
    return comunes / len(claves)


def cargar_neuronas_aprendidas(ruta: Path | None = None) -> dict[str, list[str]]:
    ruta = ruta or (BASE / "neuronas_aprendidas.json")
    if not ruta.is_file():
        return {}
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(datos, dict):
        return {}
    return {
        str(k): [str(x) for x in v]
        for k, v in datos.items()
        if isinstance(v, list)
    }


def guardar_neuronas_aprendidas(datos: dict[str, list[str]], ruta: Path | None = None) -> None:
    ruta = ruta or (BASE / "neuronas_aprendidas.json")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def activacion(valor: float, peso: float, sesgo: float = 0.0) -> float:
    """Sigmoide determinista para una neurona."""
    x = max(-30.0, min(30.0, valor * peso + sesgo))
    return 1.0 / (1.0 + math.exp(-x))
