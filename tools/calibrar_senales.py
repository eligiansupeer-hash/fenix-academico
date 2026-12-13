#!/usr/bin/env python3
"""Calibración offline de los pesos de las señales (``profiles/pesos.json``).

Arma ejemplos línea -> clase con la verdad humana ya firmada
(``~/Desktop/verificacion-*.json``) y los ``work/parsed.json`` de cada
proyecto, y ajusta los pesos por **búsqueda coordenada determinista**,
maximizando F1 binario por árbol.

No escribe nada por defecto: imprime la tabla de F1 y los pesos propuestos.
``--escribir`` solo escribe si la validación **dejando un documento afuera**
(LODO) supera a los pesos manuales en F1 medio de cada clase humana y no hunde
el peor caso de ninguna clase más de 0.05. Si no, conserva los pesos manuales
con ``calibrado: false``: es un resultado válido.

La clase ``ruido`` no tiene verdad humana: sus etiquetas son una heurística
determinista (texto repetido en 3+ páginas, número de página, borde). Por eso
se informa aparte y **no** participa del veredicto de escritura.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.ingest import lineas_de_pdf  # noqa: E402
from fenix_engine.paths import raiz  # noqa: E402
from fenix_engine.senales import (  # noqa: E402
    CLASE_CUERPO,
    CLASES,
    CLASES_SALIDA,
    FEATURES,
    RUTA_PESOS,
    cargar_pesos,
    clasificar,
    contexto_de_lineas,
    features,
    guardar_pesos,
)

DOCUMENTOS_POR_DEFECTO = (
    "02-derecho-civil-i-unlp",
    "03-investigacion-social-i-unsj",
    "04-comunicacion-comunitaria-facso",
    "05-antropologia-social-unsj",
)
CLASES_HUMANAS = ("contenedor", "punto", "cita")
MARGEN_PEOR_CASO = 0.05
PASADAS = 2
DELTAS = (0.5, -0.5, 0.25, -0.25, 1.0, -1.0)
LIMITE_PESO = 5.0
MIN_PREFIJO = 12


# ------------------------------------------------------------------ utilidades


def _norm(texto: str) -> str:
    """Minúsculas, sin tildes ni puntuación, espacios colapsados."""
    plano = unicodedata.normalize("NFKD", texto)
    plano = "".join(c for c in plano if not unicodedata.combining(c)).lower()
    plano = re.sub(r"[^0-9a-z]+", " ", plano)
    return re.sub(r"\s+", " ", plano).strip()


def _clave_linea(texto: str) -> str:
    """Clave de una línea sin su marca de numeración/viñeta inicial."""
    sin_marca = re.sub(
        r"^\s*(?:\d{1,3}(?:\.\d{1,3})*|[IVXLCDM]{1,6})\s*[.)\-–—:]*\s*",
        "",
        texto,
    )
    sin_marca = re.sub(r"^\s*[a-zA-Z][.)]\s+", "", sin_marca)
    return _norm(sin_marca)


def _parecido(texto_linea: str, clave_verdad: str) -> int:
    """Puntaje de coincidencia (0 = no coincide); el prefijo más largo gana."""
    mejor = 0
    compacta_verdad = clave_verdad.replace(" ", "")
    for clave in _claves_de_linea(texto_linea):
        if clave == clave_verdad:
            return 1000 + len(clave)
        if len(clave) >= MIN_PREFIJO and clave_verdad.startswith(clave):
            mejor = max(mejor, len(clave))
        elif len(clave) >= 20 and clave in clave_verdad:
            mejor = max(mejor, len(clave) - 100)
        compacta = clave.replace(" ", "")
        if len(compacta) >= 20 and compacta == compacta_verdad:
            mejor = max(mejor, 900)
        elif len(compacta) >= 20 and compacta_verdad.startswith(compacta):
            mejor = max(mejor, len(compacta) - 50)
    return mejor


_ROTULO_CONTENEDOR = re.compile(
    r"^(?:unidad(?:es)?(?:\s+tematicas?)?|bolilla(?:s)?|eje(?:s)?(?:\s+tematicos?)?"
    r"|nucleo(?:s)?(?:\s+problematicos?)?|modulo(?:s)?|bloque(?:s)?(?:\s+(?:curricular|tematico))?"
    r"|tema(?:s)?|parte(?:s)?|seccion(?:es)?|capitulo(?:s)?"
    r"|guia(?:s)?(?:\s+de\s+(?:aprendizaje|estudio))?|taller(?:es)?)"
    r"\s+(?:[ivxlcdm]+|\d{1,3}|[a-z])\s*"
)


def _sin_rotulo(clave: str) -> str:
    """Quita el rótulo de contenedor y su número ('unidad tematica ii ...')."""
    return _ROTULO_CONTENEDOR.sub("", clave, count=1).strip()


def _claves_de_linea(texto_linea: str) -> tuple[str, ...]:
    candidatas = (
        _clave_linea(texto_linea),
        _norm(texto_linea),
        _sin_rotulo(_clave_linea(texto_linea)),
        _sin_rotulo(_norm(texto_linea)),
    )
    return tuple(dict.fromkeys(clave for clave in candidatas if clave))


def _resto(texto_linea: str, clave_verdad: str) -> str:
    """Texto de la verdad que sigue después de la línea (para consumir colas)."""
    for clave in _claves_de_linea(texto_linea):
        if clave_verdad.startswith(clave):
            return clave_verdad[len(clave) :].strip()
    return clave_verdad


# ------------------------------------------------------------------- ejemplos


@dataclass
class Verdad:
    clase: str
    texto: str
    pagina: int
    positivo: bool
    completo: str = ""
    marcas: tuple[str, ...] = ()


@dataclass
class Documento:
    nombre: str
    archivo: str
    lineas: list[dict]
    verdad: list[str]
    consumidas: set[int]
    sin_coincidir: int = 0
    coincididas: int = 0
    excluidas_bibliografia: int = 0
    vectores: list[list[float]] = field(default_factory=list)

    @property
    def evaluables(self) -> list[int]:
        return [i for i in range(len(self.lineas)) if i not in self.consumidas]

    def conteo(self) -> dict[str, int]:
        return dict(Counter(self.verdad[i] for i in self.evaluables))


def _elegir_punto(candidatos: list[dict], texto_parser: str) -> dict:
    clave = _norm(texto_parser)
    mejor, puntaje = candidatos[0], -1
    for candidato in candidatos:
        titulo = _norm(str(candidato.get("titulo") or ""))
        actual = len(titulo) if titulo and (clave == titulo or clave.startswith(titulo)) else 0
        if actual > puntaje:
            mejor, puntaje = candidato, actual
    return mejor


def _resolver_verdad(fila: dict) -> tuple[bool | None, str]:
    """Estado de revisión -> (positivo, texto corregido), según las reglas del repo.

    Solo es verdad humana la fila ``correcto``/``falso`` con ``revision =
    individual`` o la que trae texto escrito en ``correcto``. ``sin_revisar``,
    ``incompleto`` sin texto y las revisiones ``masiva`` (snapshot) no cuentan.
    """
    estado = str(fila.get("estado") or "").strip()
    correcto = str(fila.get("correcto") or "").strip()
    revision = str(fila.get("revision") or "").strip().lower()
    if estado == "falso":
        return (False, "") if revision == "individual" else (None, "")
    if correcto:
        return (None, "") if revision == "masiva" else (True, correcto)
    if estado == "correcto" and revision == "individual":
        return True, ""
    return None, ""


def _verdad_documento(revision: dict, parsed: dict) -> list[Verdad]:
    """Filas de la revisión -> (clase, ancla, página) solo con verdad humana."""
    items: list[Verdad] = []
    unidades = parsed.get("unidades") or []
    por_numero = {int(u.get("numero") or 0): u for u in unidades}
    for fila in revision.get("unidades") or []:
        positivo, corregido = _resolver_verdad(fila)
        if positivo is None:
            continue
        try:
            numero = int(str(fila.get("codigo") or "").split(".")[0])
        except ValueError:
            continue
        unidad = por_numero.get(numero)
        if not unidad:
            continue
        ancla = str(fila.get("parser") or unidad.get("titulo") or "")
        completo = corregido or ancla
        etiqueta = str(unidad.get("etiqueta") or "")
        marcas = (etiqueta,) if etiqueta and _norm(etiqueta) not in _norm(completo) else ()
        items.append(
            Verdad(
                clase="contenedor",
                texto=ancla,
                pagina=int(unidad.get("pagina") or 0),
                positivo=positivo and bool(fila.get("es_unidad", True)),
                completo=completo,
                marcas=marcas,
            )
        )

    por_codigo: dict[str, list[dict]] = defaultdict(list)
    for unidad in unidades:
        for punto in unidad.get("puntos") or []:
            por_codigo[str(punto.get("codigo") or "")].append(punto)
    for fila in revision.get("puntos") or []:
        positivo, corregido = _resolver_verdad(fila)
        if positivo is None:
            continue
        candidatos = por_codigo.get(str(fila.get("codigo") or ""))
        if not candidatos:
            continue
        punto = _elegir_punto(candidatos, str(fila.get("parser") or ""))
        ancla = str(fila.get("parser") or punto.get("titulo") or "")
        items.append(
            Verdad(
                clase="punto",
                texto=ancla,
                pagina=int(punto.get("pagina") or 0),
                positivo=positivo and bool(fila.get("es_punto", True)),
                completo=corregido or ancla,
            )
        )

    citas = parsed.get("citas") or []
    for fila in revision.get("bibliografia") or []:
        positivo, corregido = _resolver_verdad(fila)
        if positivo is None:
            continue
        indice = fila.get("indice")
        cita = citas[indice] if isinstance(indice, int) and 0 <= indice < len(citas) else None
        if cita is None:
            clave = _norm(str(fila.get("cruda") or ""))
            cita = next(
                (c for c in citas if _norm(str(c.get("cruda") or "")) == clave), None
            )
        if cita is None:
            continue
        ancla = str(fila.get("cruda") or cita.get("cruda") or "")
        items.append(
            Verdad(
                clase="cita",
                texto=ancla,
                pagina=int(cita.get("pagina") or 0),
                positivo=positivo,
                completo=corregido or ancla,
            )
        )
    return [item for item in items if len(_norm(item.texto)) >= 8]


def _etiquetar(
    lineas: list[dict], items: list[Verdad]
) -> tuple[list[str], set[int], int, int]:
    """Asigna clase a la línea que abre cada fila de verdad y consume sus colas."""
    etiquetas = [CLASE_CUERPO] * len(lineas)
    consumidas: set[int] = set()
    usadas: set[int] = set()
    por_pagina: dict[int, list[int]] = defaultdict(list)
    for indice, linea in enumerate(lineas):
        por_pagina[int(linea.get("pagina") or 0)].append(indice)

    coincididas = 0
    for item in items:
        claves = [_norm(item.texto)] + [_norm(marca) for marca in item.marcas]
        claves = list(dict.fromkeys(clave for clave in claves if clave))
        completo = _norm(item.completo or item.texto)
        candidatos: list[tuple[int, int, int]] = []
        for desplazamiento in (0, -1, 1):
            pagina = item.pagina + desplazamiento
            for indice in por_pagina.get(pagina, ()):
                if indice in usadas or indice in consumidas:
                    continue
                texto = str(lineas[indice].get("texto") or "")
                puntaje = 0
                for posicion_clave, clave in enumerate(claves):
                    valor = _parecido(texto, clave)
                    if posicion_clave and valor:
                        valor += 2000  # el rótulo manda sobre el título suelto
                    puntaje = max(puntaje, valor)
                if puntaje:
                    candidatos.append((puntaje, -abs(desplazamiento), -indice, indice))
            if candidatos and desplazamiento == 0:
                break
        if not candidatos:
            continue
        indice = max(candidatos)[3]
        usadas.add(indice)
        coincididas += 1
        if item.positivo:
            etiquetas[indice] = item.clase
        restante = _resto(str(lineas[indice].get("texto") or ""), completo)
        siguiente = indice + 1
        while restante and siguiente < len(lineas):
            linea = lineas[siguiente]
            if int(linea.get("pagina") or 0) > item.pagina + 1:
                break
            cola = _clave_linea(str(linea.get("texto") or ""))
            if len(cola) >= 8 and restante.startswith(cola):
                consumidas.add(siguiente)
                restante = restante[len(cola) :].strip()
                siguiente += 1
            else:
                break
    return etiquetas, consumidas, coincididas, len(items)


_NUMERO_PAGINA = re.compile(r"^\s*\d{1,3}\s*$")
_PAGINA_DE = re.compile(r"^\s*(?:p[áa]g(?:ina)?\.?\s*)?\d{1,3}\s*(?:de|/)\s*\d{1,3}\s*$", re.I)
_SEPARADOR = re.compile(r"^\s*[-–—_=]{3,}\s*$")


def _indices_ruido(lineas: list[dict]) -> set[int]:
    """Heurística determinista de encabezado/pie (no verdad humana).

    Solo marca texto **repetido en el borde superior** (encabezado corrido),
    números de página y separadores. Un rótulo que se repite a media página es
    contenido, no ruido: la versión anterior lo etiquetaba y contaminaba la
    muestra.
    """
    paginas_por_clave: dict[str, set[int]] = defaultdict(set)
    for linea in lineas:
        clave = _norm(str(linea.get("texto") or ""))
        if 4 <= len(clave) <= 70:
            paginas_por_clave[clave].add(int(linea.get("pagina") or 0))
    ruido: set[int] = set()
    for indice, linea in enumerate(lineas):
        texto = str(linea.get("texto") or "").strip()
        clave = _norm(texto)
        alto = float(linea.get("alto_pagina") or 792.0)
        y0 = float(linea.get("y0") or 0.0)
        en_borde_superior = y0 <= 0.10 * alto
        if en_borde_superior and len(paginas_por_clave.get(clave, ())) >= 3:
            ruido.add(indice)
        elif _NUMERO_PAGINA.match(texto) or _PAGINA_DE.match(texto):
            ruido.add(indice)
        elif _SEPARADOR.match(texto):
            ruido.add(indice)
    return ruido


def _cargar_documento(
    nombre: str, revisiones: Path, corpus: Path, proyectos: Path
) -> Documento | None:
    revision_path = revisiones / f"verificacion-{nombre}.json"
    parsed_path = proyectos / nombre / "work" / "parsed.json"
    if not revision_path.is_file() or not parsed_path.is_file():
        return None
    revision = json.loads(revision_path.read_text(encoding="utf-8"))
    parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
    archivo = str(revision.get("documento") or "")
    pdf = corpus / archivo
    if not pdf.is_file():
        pdf = next(
            (
                candidato
                for candidato in corpus.glob("*.pdf")
                if _norm(candidato.name) == _norm(archivo)
            ),
            None,
        )
    if pdf is None or not pdf.is_file():
        return None

    lineas = lineas_de_pdf(pdf)
    etiquetas, consumidas, coincididas, total = _etiquetar(
        lineas, _verdad_documento(revision, parsed)
    )
    contextos = contexto_de_lineas(lineas)
    # La clase `cita` incluye entradas y continuaciones. La humana firmó
    # entradas sueltas; las líneas de la misma sección abierta que no se
    # pudieron anclar quedan **sin etiqueta** (no son cuerpo): se excluyen de
    # la evaluación en vez de inventarles clase.
    excluidas = 0
    for indice, linea in enumerate(lineas):
        if indice in consumidas or etiquetas[indice] != CLASE_CUERPO:
            continue
        if not contextos[indice].get("en_bibliografia"):
            continue
        texto = str(linea.get("texto") or "")
        valores = features(linea, contextos[indice])
        if valores["seccion"] or valores["rotulo"]:
            continue
        if valores["numeral"] and len(texto) < 40:
            continue
        consumidas.add(indice)
        excluidas += 1
    for indice in _indices_ruido(lineas):
        if indice not in consumidas and etiquetas[indice] == CLASE_CUERPO:
            etiquetas[indice] = "ruido"
    vectores = [
        [features(linea, contextos[indice])[nombre_feature] for nombre_feature in FEATURES]
        for indice, linea in enumerate(lineas)
    ]
    return Documento(
        nombre=nombre,
        archivo=pdf.name,
        lineas=lineas,
        verdad=etiquetas,
        consumidas=consumidas,
        sin_coincidir=total - coincididas,
        coincididas=coincididas,
        excluidas_bibliografia=excluidas,
        vectores=vectores,
    )


# ------------------------------------------------------------------ puntuación


def _puntajes(vectores: list[list[float]], pesos: list[float], sesgo: float) -> list[float]:
    return [sesgo + sum(w * x for w, x in zip(pesos, vector, strict=False)) for vector in vectores]


def _f1_binaria(z: list[float], y: list[int], corte: float) -> float:
    tp = fp = fn = 0
    for valor, verdad in zip(z, y, strict=False):
        pred = valor >= corte
        if verdad:
            if pred:
                tp += 1
            else:
                fn += 1
        elif pred:
            fp += 1
    denominador = 2 * tp + fp + fn
    return (2 * tp / denominador) if denominador else 0.0


def _f1_por_clase(verdad: list[str], predicho: list[str]) -> dict[str, float]:
    resultado = {}
    for clase in CLASES_SALIDA:
        tp = fp = fn = 0
        for real, pred in zip(verdad, predicho, strict=False):
            if real == clase and pred == clase:
                tp += 1
            elif real == clase:
                fn += 1
            elif pred == clase:
                fp += 1
        denominador = 2 * tp + fp + fn
        resultado[clase] = (2 * tp / denominador) if denominador else 0.0
    return resultado


def _corte(umbral: float) -> float:
    return math.log(umbral / (1.0 - umbral))


def _buscar(
    vectores: list[list[float]],
    y: list[int],
    pesos: list[float],
    sesgo: float,
    corte: float,
) -> tuple[list[float], float, float]:
    """Búsqueda coordenada determinista sobre pesos y sesgo (F1 binario)."""
    z = _puntajes(vectores, pesos, sesgo)
    mejor = _f1_binaria(z, y, corte)
    for _ in range(PASADAS):
        for columna in range(len(FEATURES)):
            base = [
                valor - pesos[columna] * vector[columna]
                for valor, vector in zip(z, vectores, strict=False)
            ]
            for delta in DELTAS:
                candidato = round(max(-LIMITE_PESO, min(LIMITE_PESO, pesos[columna] + delta)), 3)
                if candidato == pesos[columna]:
                    continue
                candidatos_z = [
                    parcial + candidato * vector[columna]
                    for parcial, vector in zip(base, vectores, strict=False)
                ]
                valor = _f1_binaria(candidatos_z, y, corte)
                if valor > mejor + 1e-9:
                    mejor, pesos[columna], z = valor, candidato, candidatos_z
        for delta in (0.5, -0.5, 0.25, -0.25):
            candidato_sesgo = round(sesgo + delta, 3)
            candidatos_z = [valor + delta for valor in z]
            valor = _f1_binaria(candidatos_z, y, corte)
            if valor > mejor + 1e-9:
                mejor, sesgo, z = valor, candidato_sesgo, candidatos_z
    return pesos, sesgo, mejor


def _modelo_a_lista(modelo: dict) -> list[float]:
    return [float(modelo.get("pesos", {}).get(nombre, 0.0)) for nombre in FEATURES]


def _ajustar(documentos: list[Documento], manual: dict) -> dict:
    """Ajusta cada árbol por separado con los documentos dados."""
    modelos: dict[str, dict] = {}
    for clase in CLASES:
        modelo_manual = manual["clases"][clase]
        vectores: list[list[float]] = []
        y: list[int] = []
        for documento in documentos:
            for indice in documento.evaluables:
                vectores.append(documento.vectores[indice])
                y.append(1 if documento.verdad[indice] == clase else 0)
        pesos = _modelo_a_lista(modelo_manual)
        sesgo = float(modelo_manual.get("sesgo", 0.0))
        umbral = float(modelo_manual.get("umbral", 0.5))
        pesos, sesgo, _ = _buscar(vectores, y, pesos, sesgo, _corte(umbral))
        modelos[clase] = {
            "umbral": umbral,
            "sesgo": sesgo,
            "pesos": {
                nombre: peso
                for nombre, peso in zip(FEATURES, pesos, strict=False)
                if abs(peso) >= 1e-9
            },
        }
    return {
        "version": int(manual.get("version", 1)),
        "clases": modelos,
        "documentacion": dict(manual["documentacion"]),
        "provenance": dict(manual["provenance"]),
    }


def _evaluar(documento: Documento, pesos: dict) -> dict[str, float]:
    resultado = clasificar(documento.lineas, pesos)
    indices = documento.evaluables
    verdad = [documento.verdad[i] for i in indices]
    predicho = [resultado[i]["clase"] for i in indices]
    return _f1_por_clase(verdad, predicho)


# --------------------------------------------------------------------- informe


def _tabla(filas: list[tuple[str, dict[str, float]]], titulo: str) -> None:
    columnas = (*CLASES_SALIDA,)
    ancho = max(12, max(len(nombre) for nombre, _ in filas))
    print(f"\n{titulo}")
    print(f"{'documento':<{ancho}} " + " ".join(f"{c:>10}" for c in columnas))
    for nombre, f1 in filas:
        print(f"{nombre:<{ancho}} " + " ".join(f"{f1[c]:>10.3f}" for c in columnas))


def _media_peor(filas: list[dict[str, float]], clase: str) -> tuple[float, float]:
    valores = [f1[clase] for f1 in filas]
    return sum(valores) / len(valores), min(valores)


def _imprimir_pesos(propuestos: dict, manual: dict) -> None:
    print("\npesos propuestos (diferencia con los manuales):")
    for clase in CLASES:
        modelo = propuestos["clases"][clase]
        anterior = manual["clases"][clase]
        cambios = []
        for nombre in FEATURES:
            nuevo = float(modelo["pesos"].get(nombre, 0.0))
            viejo = float(anterior.get("pesos", {}).get(nombre, 0.0))
            if abs(nuevo - viejo) >= 1e-9:
                cambios.append(f"{nombre} {viejo:+.2f}->{nuevo:+.2f}")
        delta_sesgo = float(modelo["sesgo"]) - float(anterior.get("sesgo", 0.0))
        if abs(delta_sesgo) >= 1e-9:
            cambios.append(f"sesgo {float(anterior['sesgo']):+.2f}->{float(modelo['sesgo']):+.2f}")
        print(f"  {clase}: " + (", ".join(cambios) if cambios else "sin cambios"))


def _commit_parser() -> str:
    try:
        proceso = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "desconocido"
    return (proceso.stdout or "").strip() or "desconocido"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--revisiones",
        type=Path,
        default=Path.home() / "Desktop",
        help="carpeta con verificacion-*.json (solo lectura)",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path.home() / "Desktop" / "corpus-programas",
        help="carpeta con los PDF originales (solo lectura)",
    )
    parser.add_argument(
        "--proyectos",
        type=Path,
        default=raiz() / "proyectos",
        help="carpeta con los proyectos (work/parsed.json)",
    )
    parser.add_argument(
        "--documentos",
        default=",".join(DOCUMENTOS_POR_DEFECTO),
        help="nombres de proyecto separados por coma",
    )
    parser.add_argument(
        "--escribir",
        action="store_true",
        help="escribe profiles/pesos.json solo si la validación LODO mejora",
    )
    args = parser.parse_args(argv)

    manual = cargar_pesos()
    nombres = [nombre.strip() for nombre in args.documentos.split(",") if nombre.strip()]
    documentos: list[Documento] = []
    for nombre in nombres:
        documento = _cargar_documento(nombre, args.revisiones, args.corpus, args.proyectos)
        if documento is None:
            print(
                f"[error] faltan datos de {nombre} (revisión, parsed.json o PDF)",
                file=sys.stderr,
            )
            return 2
        documentos.append(documento)

    if len(documentos) < 2:
        print(
            "[error] la validación dejando uno afuera necesita al menos 2 documentos",
            file=sys.stderr,
        )
        return 2

    print("ejemplos por documento (verdad humana + heurística de ruido):")
    for documento in documentos:
        conteo = documento.conteo()
        resumen = " ".join(f"{clase}={conteo.get(clase, 0)}" for clase in CLASES_SALIDA)
        total_verdad = documento.coincididas + documento.sin_coincidir
        print(
            f"  {documento.nombre:<40} líneas={len(documento.lineas):>4} "
            f"evaluables={len(documento.evaluables):>4} {resumen} "
            f"| sin etiqueta en bibliografía={documento.excluidas_bibliografia:>3} "
            f"| verdad sin coincidir={documento.sin_coincidir}/{total_verdad}"
        )

    base = [(documento.nombre, _evaluar(documento, manual)) for documento in documentos]

    lodo: list[tuple[str, dict[str, float]]] = []
    for posicion, documento in enumerate(documentos):
        otros = [otro for indice, otro in enumerate(documentos) if indice != posicion]
        ajustado = _ajustar(otros, manual)
        lodo.append((documento.nombre, _evaluar(documento, ajustado)))

    _tabla(base, "F1 con los pesos manuales (antes), evaluado en cada documento:")
    _tabla(lodo, "F1 dejando un documento afuera (entrenado con los otros):")

    clases_veredicto = (*CLASES_HUMANAS, "ruido")
    print("\nmedias y peor caso (documentos afuera):")
    encabezado = (
        f"{'clase':<12} {'media manual':>13} {'media LODO':>11} "
        f"{'peor manual':>12} {'peor LODO':>10}"
    )
    print(encabezado)
    medias: dict[str, tuple[float, float]] = {}
    for clase in clases_veredicto:
        media_antes, peor_antes = _media_peor([f1 for _, f1 in base], clase)
        media_despues, peor_despues = _media_peor([f1 for _, f1 in lodo], clase)
        medias[clase] = (media_antes, media_despues)
        etiqueta = clase if clase != "ruido" else "ruido*"
        print(
            f"{etiqueta:<12} {media_antes:>13.3f} {media_despues:>11.3f} "
            f"{peor_antes:>12.3f} {peor_despues:>10.3f}"
        )
    print("  * ruido se mide contra una heurística, no contra verdad humana.")

    propuestos = _ajustar(documentos, manual)
    _imprimir_pesos(propuestos, manual)

    mejora = all(medias[clase][1] > medias[clase][0] + 1e-9 for clase in CLASES_HUMANAS)
    peor_ok = all(
        _media_peor([f1 for _, f1 in lodo], clase)[1]
        >= _media_peor([f1 for _, f1 in base], clase)[1] - MARGEN_PEOR_CASO
        for clase in CLASES_HUMANAS
    )
    escribe = bool(args.escribir and mejora and peor_ok)

    print("\nveredicto:")
    print(f"  F1 medio mejora en todas las clases humanas: {'sí' if mejora else 'no'}")
    print(f"  peor caso no cae más de {MARGEN_PEOR_CASO:.2f}: {'sí' if peor_ok else 'no'}")
    if not args.escribir:
        print("  sin --escribir: no se toca profiles/pesos.json")
    elif not (mejora and peor_ok):
        print("  se conservan los pesos manuales; calibrado sigue en false")
    else:
        f1_lodo = {
            clase: round(_media_peor([f1 for _, f1 in lodo], clase)[0], 3)
            for clase in CLASES_SALIDA
        }
        propuestos["provenance"] = {
            "calibrado": True,
            "fecha": date.today().isoformat(),
            "documentos": [documento.nombre for documento in documentos],
            "f1": f1_lodo,
            "commit_parser": _commit_parser(),
            "nota": (
                "Calibrado por búsqueda coordenada determinista. F1 = media de la "
                "validación dejando un documento afuera, por clase; ruido se mide "
                "contra una heurística derivada, no contra verdad humana."
            ),
        }
        destino = guardar_pesos(RUTA_PESOS, propuestos)
        print(f"  escrito {destino} (calibrado: true)")

    if not escribe:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
