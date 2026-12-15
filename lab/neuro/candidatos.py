# ruff: noqa: E501, E741
"""Generador de candidatos de parseo a partir de las neuronas activadas.

No hay un único parser: se producen varios candidatos (transformaciones del
texto de entrada + un parser guiado por neuronas) y el auditor decide cuál
representa mejor el documento. Los candidatos viven en memoria/temporales y
se descartan al terminar la corrida.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .red import Red


def _plano(texto: str) -> str:
    valor = unicodedata.normalize("NFKD", texto or "")
    valor = "".join(c for c in valor if not unicodedata.combining(c))
    return valor.lower()


def _lineas_texto(paginas: list[dict]) -> list[dict]:
    salida: list[dict] = []
    for indice, pagina in enumerate(paginas, 1):
        if isinstance(pagina, dict):
            texto = pagina.get("texto") or pagina.get("text") or ""
            numero = int(pagina.get("pagina") or indice)
        else:
            texto, numero = str(pagina), indice
        for linea in str(texto).splitlines():
            if linea.strip():
                salida.append({"pagina": numero, "texto": linea.strip()})
    return salida


def _paginas_desde_lineas(lineas: list[dict]) -> list[dict]:
    por_pagina: dict[int, list[str]] = {}
    for item in lineas:
        por_pagina.setdefault(item["pagina"], []).append(item["texto"])
    return [
        {"pagina": pagina, "texto": "\n".join(partes)}
        for pagina, partes in sorted(por_pagina.items())
    ]


def _quitar_membrete(paginas: list[dict]) -> list[dict]:
    if len(paginas) < 3:
        return paginas
    conteo: Counter[str] = Counter()
    for pagina in paginas:
        lineas = [l.strip() for l in str(pagina.get("texto", "")).splitlines() if l.strip()]
        bordes = {_plano(l) for l in lineas[:3] + lineas[-3:] if len(l) >= 8}
        conteo.update(bordes)
    umbral = max(3, len(paginas) // 2)
    repetidas = {t for t, v in conteo.items() if v >= umbral}
    salida = []
    for pagina in paginas:
        lineas = [
            l
            for l in str(pagina.get("texto", "")).splitlines()
            if l.strip() and _plano(l.strip()) not in repetidas
        ]
        salida.append({"pagina": pagina.get("pagina"), "texto": "\n".join(lineas)})
    return salida


_MARCADOR_SUELTO = re.compile(
    r"^\s*(?:\d{1,3}(?:\.\d{1,3})*[.)]?|\(\d{1,3}\)|[IVXLC]{1,6}[.)])\s*$",
    re.IGNORECASE,
)


def _unir_marcadores(paginas: list[dict]) -> list[dict]:
    lineas = _lineas_texto(paginas)
    salida: list[dict] = []
    indice = 0
    while indice < len(lineas):
        actual = lineas[indice]
        if (
            _MARCADOR_SUELTO.fullmatch(actual["texto"])
            and indice + 1 < len(lineas)
            and not _MARCADOR_SUELTO.fullmatch(lineas[indice + 1]["texto"])
        ):
            salida.append(
                {
                    "pagina": actual["pagina"],
                    "texto": f"{actual['texto'].strip()} {lineas[indice + 1]['texto'].strip()}",
                }
            )
            indice += 2
            continue
        salida.append(actual)
        indice += 1
    return _paginas_desde_lineas(salida)


def _contenedores_plan(red: Red, features: dict[str, float]) -> tuple[str, list[str]]:
    activacion = red.activar(features)
    clases = activacion["por_clase"]
    unidad = max(
        clases.get("contenedor_unidad", 0.0),
        clases.get("contenedor_bolilla", 0.0),
        clases.get("contenedor_tema", 0.0),
    )
    parte = clases.get("contenedor_parte", 0.0)
    if parte > unidad and parte > 0.5:
        return "parte", ["parte", "bloque", "eje", "modulo", "capitulo"]
    if clases.get("contenedor_bolilla", 0.0) > clases.get("contenedor_unidad", 0.0):
        return "bolilla", ["bolilla", "bolillas"]
    return "unidad", ["unidad", "unidad temática", "unidad tematica", "tema", "modulo", "módulo"]


def _estilo_puntos(red: Red, features: dict[str, float]) -> str:
    clases = red.activar(features)["por_clase"]
    opciones = {
        "decimal": clases.get("punto_decimal", 0.0),
        "ordinal": clases.get("punto_ordinal", 0.0),
        "vineta": clases.get("punto_vineta", 0.0),
        "parrafo": clases.get("punto_parrafo", 0.0),
    }
    return max(opciones, key=lambda k: opciones[k])


def parse_neuronal(paginas: list[dict], plan: dict) -> dict:
    """Parser simple guiado por el plan que propone la red.

    Es deliberadamente independiente del parser monolítico: usa etiquetas,
    estilos de marcador y bibliografía que activaron las neuronas. El auditor
    lo compara con los demás candidatos.
    """
    lineas = _lineas_texto(paginas)
    etiquetas = plan.get("etiquetas") or ["unidad"]
    estilo = plan.get("punto") or "decimal"
    reconocer_desconocidas = bool(plan.get("desconocidas"))

    def es_contenedor(texto: str) -> tuple[str, str, str] | None:
        limpio = texto.strip()
        for etiqueta in etiquetas:
            patron = re.compile(
                rf"^\s*{re.escape(etiqueta)}\s*(?:N\s*[°º.]?\s*)?"
                rf"(?P<num>[IVXLC]+|\d+|[A-Z])?\s*[.:)\-–—|]?\s*(?P<resto>.+)$",
                re.IGNORECASE,
            )
            m = patron.match(limpio)
            if m and m.group("resto").strip():
                return etiqueta, m.group("num") or str(len(units) + 1), m.group("resto").strip()
        if reconocer_desconocidas:
            palabras = limpio.split()
            if 1 <= len(palabras) <= 8 and len(limpio) <= 90:
                if limpio.upper() == limpio or limpio[:1].isupper():
                    if not re.match(r"^\d", limpio) and not limpio.endswith("."):
                        return "nodo", str(len(units) + 1), limpio
        return None

    def es_punto(texto: str) -> tuple[str, str] | None:
        limpio = texto.strip()
        if estilo == "decimal":
            m = re.match(r"^\s*(\d{1,2}(?:\.\d{1,2}){1,3})[.)]?\s+(.+)$", limpio)
        elif estilo == "ordinal":
            m = re.match(r"^\s*(\d{1,2})[.)\-–—]\s+(.+)$", limpio)
        elif estilo == "vineta":
            m = re.match(r"^\s*[-–—•●○◦*▪▫]\s*(.+)$", limpio)
            if m:
                return "auto", m.group(1).strip()
            return None
        else:
            if limpio[:1].islower() or len(limpio) < 25:
                return None
            return "auto", limpio
        if m and m.group(2).strip():
            return m.group(1), m.group(2).strip()
        return None

    def es_bibliografia(texto: str):
        t = _plano(texto)
        if not any(
            token in t
            for token in ("bibliografia", "referencias", "anexo documental", "fuentes")
        ):
            return None, ""
        if len(texto.split()) > 12:
            return None, ""
        categoria = "obligatoria"
        for clave in ("complementaria", "ampliatoria", "especifica", "específica", "general"):
            if clave in t:
                categoria = clave.replace("í", "i")
                break
        if "anexo" in t:
            categoria = "ampliatoria"
        return categoria, texto.strip()

    units: list[dict] = []
    actual: dict | None = None
    actual_punto: dict | None = None
    en_bib = False
    bib_categoria = "obligatoria"
    bib_anexo = False
    citas: list[dict] = []
    rechazadas: list[dict] = []
    usadas = 0

    def agregar_cita(linea: str, pagina: int, categoria: str) -> None:
        nonlocal citas
        texto = linea.strip()
        if len(texto) < 3:
            return
        anios = re.findall(r"\b(?:18|19|20)\d{2}\b", texto)
        cita = {
            "id": f"NEU-{len(citas) + 1}",
            "pagina": pagina,
            "cruda": texto,
            "autores": [],
            "titulo": texto,
            "anio": int(anios[0]) if anios else None,
            "categoria": categoria,
            "confianza": "alta" if anios else "baja",
            "alcance_mapeo": "unidad" if not bib_anexo else "unidad",
        }
        citas.append(cita)

    for item in lineas:
        pagina, texto = item["pagina"], item["texto"]
        usadas += 1
        if en_bib:
            cat, _rotulo = es_bibliografia(texto)
            if cat is not None:
                bib_categoria = cat
                bib_anexo = "anexo" in _plano(texto)
                continue
            if re.match(
                r"^\s*(?:cronograma|correlativas|fechas|evaluaci[oó]n|metodolog[ií]a)\b",
                texto,
                re.IGNORECASE,
            ):
                en_bib = False
                continue
            if bib_anexo:
                agregar_cita(texto, pagina, bib_categoria)
            else:
                agregar_cita(texto, pagina, bib_categoria)
            continue
        contenido = es_contenedor(texto)
        if contenido is not None:
            etiqueta, numero, resto = contenido
            if not re.fullmatch(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}(?:\s+[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,})*", resto) or len(resto) > 100:
                pass
            actual = {
                "numero": numero,
                "tipo_contenedor": etiqueta.split()[0],
                "etiqueta": f"{etiqueta.upper()} {numero}",
                "titulo": resto,
                "pagina": pagina,
                "cuerpo": "",
                "puntos": [],
                "bibliografia_unidad": [],
            }
            units.append(actual)
            actual_punto = None
            continue
        cat, _rotulo = es_bibliografia(texto)
        if cat is not None:
            en_bib, bib_categoria = True, cat
            bib_anexo = "anexo" in _plano(texto)
            actual_punto = None
            continue
        if actual is None:
            continue
        if actual_punto is None:
            punto = es_punto(texto)
            if punto is not None:
                codigo, titulo = punto
                if codigo == "auto":
                    codigo = f"{actual['numero']}.{len(actual['puntos']) + 1}"
                actual_punto = {
                    "codigo": codigo,
                    "titulo": titulo,
                    "pagina": pagina,
                    "contenido": titulo,
                    "subpuntos": [],
                    "bibliografia": [],
                }
                actual["puntos"].append(actual_punto)
                continue
        actual["cuerpo"] = (actual["cuerpo"] + " " + texto).strip()

    return {
        "parser_version": "neuro-lab-1",
        "tipo_documento": "programa",
        "calidad": {"nivel": "ok" if units and citas else "dudoso", "motivos": []},
        "unidades": units,
        "citas": citas,
        "citas_rechazadas": rechazadas,
        "bibliografia_general": [],
        "tiene_general": False,
    }


@dataclass
class Candidato:
    nombre: str
    descripcion: str
    paginas: list[dict]
    resultado: dict
    origen: str = "transformacion"


def construir_candidatos(
    paginas: list[dict],
    features: dict[str, float],
    red: Red,
    incluir_parser_actual: bool = True,
) -> list[Candidato]:
    candidatos: list[Candidato] = []
    activacion = red.activar(features)
    clases = activacion["por_clase"]

    from fenix_engine.parse import parsear as parsear_actual  # import perezoso

    def agregar(nombre: str, descripcion: str, paginas_cand: list[dict], origen: str = "transformacion"):
        try:
            resultado = parsear_actual(paginas_cand, "F01")
        except Exception:  # noqa: BLE001
            return
        if isinstance(resultado, dict):
            candidatos.append(Candidato(nombre, descripcion, paginas_cand, resultado, origen))

    if incluir_parser_actual:
        agregar("actual", "parser determinista actual", paginas)

    if features.get("paginas:bordes_repetidos", 0) > 0.02 or features.get("paginas:cantidad", 0) * 50 >= 3:
        agregar("sin_membrete", "quita encabezados/pies repetidos antes de parsear", _quitar_membrete(paginas))

    if (
        features.get("marcador:ordinales", 0) > 0.02
        or features.get("marcador:decimales", 0) > 0.02
    ):
        agregar("unir_marcadores", "une numeral solo con el título de la línea siguiente", _unir_marcadores(paginas))

    # Plan guiado por neuronas.
    etiqueta, etiquetas = _contenedores_plan(red, features)
    estilo = _estilo_puntos(red, features)
    desconocidas = bool(clases.get("estructura_desconocida", 0.0) > 0.55)
    plan = {
        "etiqueta": etiqueta,
        "etiquetas": etiquetas,
        "punto": estilo,
        "desconocidas": desconocidas,
    }
    resultado_plan = parse_neuronal(paginas, plan)
    candidatos.append(
        Candidato(
            "plan_neuronas",
            f"parser guiado por neuronas (contenedor={etiqueta}, punto={estilo}, desconocidas={desconocidas})",
            paginas,
            resultado_plan,
            "plan_neuronas",
        )
    )

    # Si el plan neuronal detecta estructura desconocida, también candidato con
    # los mismos rasgos pero usando el parser actual sobre línea normalizada.
    if desconocidas:
        agregar("actual_sin_membrete_y_marcadores", "actual con membrete limpio y marcadores unidos", _unir_marcadores(_quitar_membrete(paginas)) if len(paginas) >= 3 else _unir_marcadores(paginas))

    return candidatos
