# ruff: noqa: E501, E741
"""Planes de parseo alternativos generados desde la red de neuronas.

No es un parser monolítico: cada plan es una hipótesis estructural (qué rótulo
es contenedor, qué marcador abre punto, cómo se separan citas). Varios planes
se ejecutan en paralelo lógico y los auditores eligen el mejor.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

_ROTULOS = {
    "unidad": r"UNIDAD(?:\s+TEM[AÁ]TICA)?",
    "bolilla": r"BOLILLA",
    "parte": r"PARTE|BLOQUE(?:\s+TEM[AÁ]TICO)?|EJE(?:\s+TEM[AÁ]TICO)?|M[OÓ]DULO|CAP[IÍ]TULO|SECCI[OÓ]N",
    "tema": r"TEMA|N[UÚ]CLEO(?:\s+PROBL[EÉ]MICO)?|GU[IÍ]A|TALLER",
}
_ROMANO = r"[IVXLC]+"
_NUM = r"\d+"
_BIB = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?(?:BIBLIOGRAF[IÍ]A|REFERENCIAS(?:\s+BIBLIOGR[AÁ]FICAS)?"
    r"|LECTURAS|FUENTES)(?:\s+(?P<cat>[A-Za-zÁÉÍÓÚÑáéíóúñ ]{3,30}))?\s*:?\s*$",
    re.IGNORECASE,
)
_ANEXO = re.compile(r"^\s*(?:ANEXO|AP[EÉ]NDICE)\s+DOCUMENTAL(?:\s+.*)?\s*:?\s*$", re.IGNORECASE)
_INVISIBLES = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")


def _plano(texto: str) -> str:
    valor = unicodedata.normalize("NFKD", texto or "")
    valor = "".join(c for c in valor if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9áéíóúñ]+", " ", valor.lower()).split())


def _limpiar_linea(linea: str) -> str:
    return linea.translate(_INVISIBLES).strip()


def _paginas_lineas(paginas: list[dict], membrete: set[str] | None = None) -> list[tuple[int, str]]:
    salida: list[tuple[int, str]] = []
    for indice, pagina in enumerate(paginas or [], 1):
        texto = pagina.get("texto") if isinstance(pagina, dict) else pagina
        numero = int(pagina.get("pagina") or indice) if isinstance(pagina, dict) else indice
        for linea in str(texto or "").splitlines():
            limpia = _limpiar_linea(linea)
            if not limpia or (membrete and _plano(limpia) in membrete):
                continue
            salida.append((numero, limpia))
    return salida


def detectar_membrete(paginas: list[dict]) -> set[str]:
    if len(paginas) < 3:
        return set()
    conteo: Counter[str] = Counter()
    for pagina in paginas:
        texto = pagina.get("texto") if isinstance(pagina, dict) else pagina
        lineas = [_limpiar_linea(l) for l in str(texto or "").splitlines() if l.strip()]
        for linea in lineas[:3] + lineas[-3:]:
            if len(linea) >= 8 and not linea.isdigit():
                conteo[_plano(linea)] += 1
    return {k for k, v in conteo.items() if v >= max(2, len(paginas) // 2)}


def _nuevo_resultado(tipo: str = "programa") -> dict:
    return {
        "tipo_documento": tipo,
        "unidades": [],
        "citas": [],
        "citas_generales": [],
        "calidad": {"nivel": "dudoso", "motivos": [], "unidades": 0, "puntos": 0, "citas": 0},
        "lineas_usadas": 0,
    }


def parsear_neuronal(paginas: list[dict], plan: dict) -> dict:
    """Parser simple guiado por un plan (no usa el parser monolítico)."""
    membrete = detectar_membrete(paginas) if plan.get("limpiar_membrete") else set()
    lineas = _paginas_lineas(paginas, membrete)
    resultado = _nuevo_resultado("cronograma" if plan.get("cronograma") else "programa")
    unidades = resultado["unidades"]
    citas = resultado["citas"]
    etiqueta = _ROTULOS.get(plan.get("contenedor") or "unidad", _ROTULOS["unidad"])
    if plan.get("contenedor") == "parte":
        etiqueta = _ROTULOS["parte"]
    if plan.get("contenedor") == "bolilla":
        etiqueta = _ROTULOS["bolilla"]
    if plan.get("contenedor") == "tema":
        etiqueta = _ROTULOS["tema"]
    re_contenedor = re.compile(
        rf"^\s*(?P<label>{etiqueta})\s*(?P<num>{_ROMANO}|{_NUM}|[A-Z])\s*[.:)\-–—|]?\s*(?P<title>.*)$",
        re.IGNORECASE,
    )
    if plan.get("estructura_desconocida"):
        re_contenedor = re.compile(
            r"^\s*(?P<label>[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ\s]{3,30})\s*[.:)\-–—|]?\s*(?P<title>.*)$"
        )
        # Solo título corto en mayúsculas; se valida al usarlo.
    estilo = plan.get("punto") or "decimal"
    patrones_punto = {
        "decimal": re.compile(r"^\s*(?P<cod>\d{1,2}(?:\.\d{1,2}){1,3})[.)]?\s+(?P<title>.+)$"),
        "ordinal": re.compile(r"^\s*(?P<cod>\d{1,2})[.)\-–—]\s+(?P<title>.+)$"),
        "vineta": re.compile(r"^\s*[-–—•●○◦*▪▫·]\s*(?P<title>.+)$"),
    }
    re_punto = patrones_punto.get(estilo)
    actual: dict | None = None
    punto_actual: dict | None = None
    en_bib = False
    categoria_bib = ""
    bib_lineas: list[str] = []

    def cerrar_cita():
        nonlocal bib_lineas
        if not bib_lineas:
            return
        texto = " ".join(bib_lineas).strip()
        bib_lineas = []
        if len(texto) < 4:
            return
        cita = {
            "texto": texto,
            "categoria": categoria_bib or "obligatoria",
            "pagina": 0,
            "cruda": texto,
            "autores": [],
            "titulo": texto[:120],
            "anio": None,
            "pertenece_a": [],
        }
        if actual is not None:
            actual.setdefault("citas", []).append(cita)
        else:
            resultado["citas_generales"].append(cita)
        citas.append(cita)

    def agregar_cuerpo(texto: str):
        if actual is None:
            return
        if punto_actual is not None:
            punto_actual["contenido"] = (punto_actual.get("contenido", "") + " " + texto).strip()
        else:
            actual["cuerpo"] = (actual.get("cuerpo", "") + " " + texto).strip()

    for numero_pagina, linea in lineas:
        if _BIB.fullmatch(linea):
            cerrar_cita()
            etiqueta_bib = _plano(linea)
            categoria_bib = "general" if "general" in etiqueta_bib else "obligatoria"
            en_bib = not plan.get("_forzar_bib_unidad")
            continue
        if _ANEXO.fullmatch(linea):
            cerrar_cita()
            categoria_bib = "ampliatoria"
            en_bib = not plan.get("_forzar_bib_unidad")
            continue
        if plan.get("cronograma") and re.match(r"^CLASE\s+\d+", linea, re.IGNORECASE):
            if actual is not None:
                actual["puntos"].append(
                    {"codigo": f"{actual['numero']}.{len(actual['puntos'])+1}", "titulo": linea, "contenido": linea}
                )
            continue
        enc = re_contenedor.match(linea)
        valido = bool(enc)
        if valido and plan.get("estructura_desconocida"):
            titulo_corto = (enc.groupdict().get("title") or "").strip()
            valido = len(titulo_corto) <= 90 and len(linea.split()) <= 10
        if valido and enc is not None:
            cerrar_cita()
            en_bib = False
            nombre = enc.groupdict().get("label") or ""
            numero = enc.groupdict().get("num") or len(unidades) + 1
            titulo = (enc.groupdict().get("title") or "").strip()
            try:
                numero_int = int(numero) if str(numero).isdigit() else len(unidades) + 1
            except ValueError:
                numero_int = len(unidades) + 1
            actual = {
                "numero": numero_int,
                "tipo_contenedor": (plan.get("contenedor") or "unidad"),
                "etiqueta": f"{nombre.strip()} {numero}".strip(),
                "titulo": titulo or f"Sección {numero}",
                "cuerpo": "",
                "puntos": [],
                "citas": [],
                "pagina": numero_pagina,
            }
            unidades.append(actual)
            punto_actual = None
            continue
        if en_bib:
            # Entradas: nueva por viñeta, numeral, o línea que arranca con
            # autor en mayúscula/coma; el resto continúa.
            texto = linea.strip()
            if not texto:
                continue
            nueva = bool(
                re.match(r"^\s*(?:[-–—•●○◦*▪▫·]|\d{1,3}[.)])\s*", texto)
                or re.match(r"^[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]{1,30},\s+[A-ZÁÉÍÓÚÑÜ]", texto)
                or re.match(r"^[A-ZÁÉÍÓÚÑÜ]{3,}\b", texto)
            )
            if nueva and bib_lineas:
                cerrar_cita()
            bib_lineas.append(texto)
            continue
        if re_punto is not None:
            m = re_punto.match(linea)
            if m and actual is not None:
                titulo_punto = (m.groupdict().get("title") or "").strip()
                if titulo_punto:
                    codigo = m.groupdict().get("cod") or f"{actual['numero']}.{len(actual['puntos'])+1}"
                    punto_actual = {
                        "codigo": codigo,
                        "titulo": titulo_punto,
                        "contenido": titulo_punto,
                        "subpuntos": [],
                    }
                    actual["puntos"].append(punto_actual)
                    resultado["lineas_usadas"] += 1
                    continue
        if actual is None:
            # Texto antes de la primera unidad: cuerpo general de la primera
            # unidad solo si esta existe; si no, se ignora sin inventar.
            continue
        agregar_cuerpo(linea)
        resultado["lineas_usadas"] += 1

    cerrar_cita()
    for unidad in unidades:
        if not unidad.get("puntos"):
            if plan.get("punto") == "parrafo" and unidad.get("cuerpo"):
                texto = unidad["cuerpo"][:160].strip()
                unidad["puntos"].append(
                    {"codigo": f"{unidad['numero']}.1", "titulo": texto, "contenido": unidad.get("cuerpo", ""), "subpuntos": []}
                )
    resultado["calidad"]["unidades"] = len(unidades)
    resultado["calidad"]["puntos"] = sum(len(u.get("puntos") or []) for u in unidades)
    resultado["calidad"]["citas"] = len(citas)
    if not unidades:
        resultado["calidad"]["nivel"] = "fallido"
        resultado["calidad"]["motivos"].append("sin_unidades")
    elif not resultado["calidad"]["puntos"]:
        resultado["calidad"]["nivel"] = "dudoso"
        resultado["calidad"]["motivos"].append("sin_puntos")
    else:
        resultado["calidad"]["nivel"] = "ok"
    return resultado


def transformar_paginas(paginas: list[dict], plan: dict) -> list[dict]:
    """Limpieza previa pedida por el plan (membrete/pies)."""
    if plan.get("limpiar_membrete"):
        membrete = detectar_membrete(paginas)
        salida = []
        for pagina in paginas:
            texto = pagina.get("texto") if isinstance(pagina, dict) else str(pagina)
            lineas = [
                l
                for l in str(texto).splitlines()
                if l.strip() and _plano(_limpiar_linea(l)) not in membrete
            ]
            salida.append({"pagina": pagina.get("pagina") if isinstance(pagina, dict) else None, "texto": "\n".join(lineas)})
        return salida
    return paginas
