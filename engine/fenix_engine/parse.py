"""Parser curricular: FSM de 5 estados portada de CurricularSyllabusParser.kt.

Diferencia con el original Kotlin: cada unidad, punto y cita se ancla a la página
real del PDF. Sin página no hay validador de citas, y sin validador no hay producto.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .paths import escribir_json, leer_json
from .segmentar import segmentar

# --------------------------------------------------------------------------- #
# Normalización
# --------------------------------------------------------------------------- #

_STOPWORDS = {
    "a", "al", "algo", "ante", "bajo", "con", "contra", "de", "del", "desde", "donde",
    "durante", "e", "el", "ella", "en", "entre", "era", "es", "esa", "ese", "eso", "esta",
    "este", "esto", "fue", "ha", "hacia", "hasta", "la", "las", "le", "les", "lo", "los",
    "más", "mediante", "muy", "ni", "no", "o", "para", "pero", "por", "que", "se", "según",
    "ser", "si", "sin", "sobre", "son", "su", "sus", "tal", "también", "te", "ti", "tu",
    "un", "una", "uno", "y", "ya", "the", "of", "and",
}

_PARTICULAS = {
    "de", "del", "la", "las", "los", "vda", "viuda", "van", "von", "da", "dos", "san", "santa",
}


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos, espacios colapsados."""
    sin_tildes = unicodedata.normalize("NFKD", texto)
    plano = "".join(c for c in sin_tildes if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano.lower()).strip()


def tokenizar(texto: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]{3,}", normalizar(texto)) if t not in _STOPWORDS]


def apellido_canonico(segmento: str) -> str:
    tokens = [t for t in normalizar(segmento).split(" ") if t and t not in _PARTICULAS]
    return tokens[0] if tokens else ""


def simhash64(tokens: list[str]) -> int:
    if not tokens:
        return 0
    vector = [0] * 64
    for token in tokens:
        h = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")
        for i in range(64):
            vector[i] += 1 if h >> i & 1 else -1
    valor = 0
    for i in range(64):
        if vector[i] > 0:
            valor |= 1 << i
    return valor


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


# --------------------------------------------------------------------------- #
# Regex (equivalentes a las del parser Kotlin)
# --------------------------------------------------------------------------- #

_MACRO = re.compile(
    r"^\s*(?:(?:\d+[\.\-\)]\s*)?)(UNIDAD(?:\s+TEM[AÁ]TICA)?|BOLILLA|M[OÓ]DULO|EJE(?:\s+TEM[AÁ]TICO)?"
    r"|BLOQUE(?:\s+TEM[AÁ]TICO)?|GU[IÍ]A(?:\s+DE\s+APRENDIZAJE|\s+DE\s+ESTUDIO)?|PARTE|SECCI[OÓ]N"
    r"|CAP[IÍ]TULO)\b\s*(?:N\s*[°ºo\.]?\s*)?"
    r"([IVXLCDM]+|\d+|(?-i:[A-Z])(?=[\.\:\-\s])|PRIMER[OA]?|SEGUND[OA]|TERCER[OA]?|CUART[OA]|QUINT[OA]"
    r"|SEXT[OA]|S[EÉ]PTIM[OA]|OCTAV[OA]|NOVEN[OA]|D[EÉ]CIM[OA]|UNO|DOS|TRES|CUATRO|CINCO|SEIS"
    r"|SIETE|OCHO|NUEVE|DIEZ)\b[\s\.\:\-—–]*(.*)$",
    re.IGNORECASE,
)
_DECIMAL = re.compile(
    r"^\s*(?:TEMA|PUNTO|CONTENIDO|APARTADO)?\s*(\d{1,2}(?:\.\d{1,2}){1,3})[\.\)\-\s—–:]+\s*(.+)$",
    re.IGNORECASE,
)
_ORDINAL = re.compile(
    r"^\s*(?:(?:TEMA|PUNTO|SUBTEMA|CONTENIDO)\b\s*(\d{1,2}|[A-Z])|(\d{1,2})\s*[\)\.\-—–])"
    r"\s*[\.\:\-—–]?\s*(.+)$",
    re.IGNORECASE,
)
_SUBPUNTO_LETRA = re.compile(r"^\s*([a-zA-Z])[\)\.\-]\s+(.+)$")
_ITEM_LETRADO = re.compile(r"^\s*([a-zA-Z])\s*[\)\.\-—–]+\s*(.+)$")
_CONTENIDOS = re.compile(r"^\s*CONTENIDOS?(?:\s+M[IÍ]NIMOS)?\s*:?\s*$", re.IGNORECASE)

# Encabezados que CIERRAN la bibliografía (cronograma, actas, firmas...).
_CIERRE_BIB = re.compile(
    r"^\s*(?:\d+[\.\)\-]\s*)?(?:CRONOGRAMA|DICTADO\s+DE\s+CLASES|MODALIDAD|EVALUACI[OÓ]N"
    r"|METODOLOG[IÍ]A\s+DE\s+EVALUACI|R[EÉ]GIMEN|FIRMAS?|ACREDITACI[OÓ]N|ANEXO|AP[EÉ]NDICE)\b",
    re.IGNORECASE,
)
# Invariante de cita: año de 4 cifras, "s/f" o "s.d.".
_ANIO_VALIDO = re.compile(r"\b(1[89]\d{2}|20[0-3]\d)\b|\bs\s*/\s*f\b|\bs\.\s?d\.?", re.IGNORECASE)
# ¿La línea arranca una entrada bibliográfica nueva? ("APELLIDO, Nombre" o viñeta)
_PARECE_ENTRADA = re.compile(
    r"^[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]{1,30}"
    r"(?:\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]+){0,4},\s*[A-ZÁÉÍÓÚÑÜ]"
)
_NUEVA_ENTRADA = re.compile(r"^\s*(?:[-•*]\s+|\[\d+\]\s+)")

# Familia "A - Título" (secciones letradas, sin palabra contenedora).
_LETRA_UNIDAD = re.compile(r"^\s*([A-Z])\s*[-–—]\s+(.+)$")
# Vocabulario de estructura curricular: sirve para distinguir un programa de un plan.
_ESTRUCTURA = re.compile(r"\b(UNIDAD|BOLILLA|CONTENIDOS|BIBLIOGRAF)", re.IGNORECASE)
# Documentos que NO son programas de cátedra (planes, diseños curriculares).
_NO_ES_PROGRAMA = re.compile(
    r"\b(PLAN DE ESTUDIOS|DISE[ÑN]O CURRICULAR|PLAN DE LA CARRERA|CORRELATIVIDADES)\b",
    re.IGNORECASE,
)
_BIB_GENERAL = re.compile(
    r"^\s*(?:\d+[\.\-\)]\s*)?(?:BIBLIOGRAF[IÍ]A\s+GENERAL(?:\s+DE\s+LA\s+C[AÁ]TEDRA|\s+DEL\s+PROGRAMA)?"
    r"|REFERENCIAS\s+BIBLIOGR[AÁ]FICAS\s+GENERALES|OBRAS\s+CITADAS|FUENTES\s+DOCUMENTALES\s+GENERALES)"
    r"\s*:?\s*$",
    re.IGNORECASE,
)
# Rótulo SIN calificador, en mayúsculas: es candidato a bibliografía general.
# En minúsculas/Altas mixtas ("Bibliografía:") es la bibliografía de la unidad.
_BIB_SOLA = re.compile(
    r"^(?:BIBLIOGRAF[IÍ]A|REFERENCIAS\s+BIBLIOGR[AÁ]FICAS)\s*:?$"
)
_BIB_GENERAL_TITULOS = {
    "general",
    "de la catedra",
    "del programa",
    "general de la catedra",
}
_BIB_UNIDAD = re.compile(
    r"^\s*(?:•|\-|\*|\d+[\.\)])?\s*(?:BIBLIOGRAF[IÍ]A(?:\s+DE\s+LA\s+UNIDAD|\s+ESPEC[IÍ]FICA"
    r"|\s+DEL\s+M[OÓ]DULO|\s+DE\s+LA\s+BOLILLA)?|LECTURAS\s+RECOMENDADAS"
    r"|MATERIAL\s+DE\s+LECTURA"
    r"|FUENTES\s+DE\s+INFORMACI[OÓ]N)\s*:?\s*(.*)$",
    re.IGNORECASE,
)
# Marcador explícito de punto dentro de la bibliografía: la línea es SOLO códigos
# ("1.1.", "1.1. y 1.2.", "Punto 1.2", "Para 1.2", "Corresponde a 1.1").
_CODIGO_PUNTO = r"\d{1,2}(?:\.\d{1,2}){1,3}\.?"
_MARCADOR_PUNTOS = re.compile(
    r"^\s*(?:(?:punto|puntos|para|corresponde\s+a|corresponden\s+a|correspondiente\s+a"
    r"|bibliograf[ií]a\s+(?:del?\s+)?punto)\s*:?\s*)?"
    r"(?P<codes>" + _CODIGO_PUNTO + r"(?:\s*(?:,|;|y|e|/|&|–|—|-|\ba\b)\s*" + _CODIGO_PUNTO + r")*)"
    r"\s*$",
    re.IGNORECASE,
)
_CODIGO_EN_MARCADOR = re.compile(r"\d{1,2}(?:\.\d{1,2}){1,3}")
_SUB_OBLIGATORIA = re.compile(
    r"\b(OBLIGATORIA|TRONCAL|DOCTRINA\s+CENTRAL|FUNDAMENTAL|B[AÁ]SICA|ESPEC[IÍ]FICA)\b",
    re.IGNORECASE,
)
_SUB_COMPLEMENTARIA = re.compile(
    r"\b(COMPLEMENTARIA|DE\s+CONSULTA|AMPLIATORIA|OPTATIVA|PR[AÁ]CTICA|CASU[IÍ]STICA|JURISPRUDENCIA"
    r"|FALLOS)\b",
    re.IGNORECASE,
)
_DETECTOR_CITA = re.compile(
    r"^\s*(?:[\-•\*]\s*|\[\d+\]\s*|\d+\.\s*)?"
    r"([A-ZÁÉÍÓÚÑÜ][a-záéíóúñüA-ZÁÉÍÓÚÑÜ\-\s]{1,35}),\s*"
    r"([A-ZÁÉÍÓÚÑÜ][a-záéíóúñü\.\s]{0,25}?)(?:\s*[\(\[]\s*(\d{4}[a-z]?)\s*[\)\]]"
    r"|\s*[\.,;]\s*(\d{4}[a-z]?)\b|\s*[\:\.\-—]\s*[\"«“]?[A-ZÁÉÍÓÚÑÜ])",
    re.IGNORECASE,
)
_RANGO_PAGINAS = re.compile(
    r"\b(?:pp?\.|p[aá]gs?\.|p[aá]ginas?)\s*(\d{1,4})\s*(?:[\-–—a]\s*(\d{1,4}))?\b", re.IGNORECASE
)
_ANIO = re.compile(r"\b(18\d{2}|19\d{2}|20[0-3]\d)[a-z]?\b")
_SEPARADOR_TEMAS = re.compile(r"(?:\.\s+\-\s+|(?<=[\.\!\?;])\s+)")
_ESPACIOS = re.compile(r"\s+")

UMBRAL_AFINIDAD = 0.34  # a partir de acá una cita suelta se ancla a un punto

_TERMINALES = {".", ";", ":", "!", "?", "…"}
_CIERRES = "\"'”’)]}"
_APERTURAS = {"¿", "¡", "“", '"', "‘", "'", "(", "["}

_NUMERALES = {
    "primer": 1, "primero": 1, "primera": 1, "uno": 1,
    "segundo": 2, "segunda": 2, "dos": 2,
    "tercer": 3, "tercero": 3, "tercera": 3, "tres": 3,
    "cuarto": 4, "cuarta": 4, "cuatro": 4,
    "quinto": 5, "quinta": 5, "cinco": 5,
    "sexto": 6, "sexta": 6, "seis": 6,
    "septimo": 7, "septima": 7, "siete": 7,
    "octavo": 8, "octava": 8, "ocho": 8,
    "noveno": 9, "novena": 9, "nueve": 9,
    "decimo": 10, "decima": 10, "diez": 10,
}
_ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def a_entero(token: str, fallback: int) -> int:
    """Arábigo, romano, letra o numeral en español -> 1-based."""
    plano = normalizar(token)
    limpio = plano.upper()
    if limpio.isdigit():
        return int(limpio)
    if plano in _NUMERALES:
        return _NUMERALES[plano]
    if limpio and all(c in _ROMANOS for c in limpio):
        total, previo = 0, 0
        for c in reversed(limpio):
            actual = _ROMANOS[c]
            total += -actual if actual < previo else actual
            previo = actual
        if 1 <= total <= 50:
            return total
    if len(limpio) == 1 and "A" <= limpio <= "Z":
        return ord(limpio) - 64
    return fallback


# --------------------------------------------------------------------------- #
# Modelo
# --------------------------------------------------------------------------- #


@dataclass
class Punto:
    codigo: str
    titulo: str
    pagina: int
    contenido: str
    conceptos: list[str] = field(default_factory=list)
    subpuntos: list[dict] = field(default_factory=list)


@dataclass
class Unidad:
    numero: int
    titulo: str
    etiqueta: str
    pagina: int
    implicita: bool = False
    puntos: list[Punto] = field(default_factory=list)
    cuerpo: str = ""


@dataclass
class Cita:
    id: str
    fuente_id: str
    pagina: int
    unidad: int
    punto: str | None
    cruda: str
    autores: list[str]
    titulo: str
    anio: int | None
    paginas: tuple[int | None, int | None]
    alcance: str
    # Alcance declarado por el documento: "punto" | "unidad" | "general".
    alcance_mapeo: str = "unidad"
    puntos: list[str] = field(default_factory=list)
    # Señal informativa del reconciliador. NO es asignación: el punto real sale
    # de los marcadores explícitos de la bibliografía.
    punto_sugerido: str | None = None
    afinidad: float = 0.0
    global_ref: bool = False
    confianza: str = "alta"


# --------------------------------------------------------------------------- #
# Utilidades de línea
# --------------------------------------------------------------------------- #


def colapsar(texto: str) -> str:
    return _ESPACIOS.sub(" ", texto).strip()


_PUNTUACION_FINAL = " .;:!?…,–—-"


def limpiar_titulo(linea: str) -> str:
    """Título de un ítem: la línea COMPLETA, sin la puntuación final.

    No corta en ".", ";" ni ":" internos. "Concepto de Datos. Constantes y
    variables." es el título completo, no "Concepto de Datos".
    """
    return colapsar(linea).rstrip(_PUNTUACION_FINAL)


def titulo_de_item(texto: str) -> str:
    """Título de un punto a partir del texto del ítem (sin el código)."""
    return limpiar_titulo(colapsar(texto))


def es_titulo_general(linea: str) -> bool:
    """Calificador suelto de bibliografía general: GENERAL, DE LA CÁTEDRA..."""
    return normalizar(linea).strip(" .:") in _BIB_GENERAL_TITULOS


def es_encabezado_unidad(linea: str, familia_letras: bool) -> bool:
    """¿La línea abre una unidad? (mismo criterio que el FSM, sin side effects)."""
    m = _MACRO.fullmatch(linea)
    if m:
        tipo = m.group(1).upper()
        titulo = limpiar_titulo(m.group(3))
        if tipo not in ("PARTE", "SECCIÓN", "CAPÍTULO") or (
            titulo and titulo[0].isupper() and len(titulo) >= 3
        ):
            return True
    return bool(familia_letras and _LETRA_UNIDAD.fullmatch(linea))


def termina_oracion(linea: str) -> bool:
    cola = linea.rstrip().rstrip(_CIERRES)
    return bool(cola) and cola[-1] in _TERMINALES


def empieza_oracion(linea: str) -> bool:
    limpio = linea.lstrip()
    return bool(limpio) and (limpio[0].isupper() or limpio[0] in _APERTURAS)


def es_subtitulo_libre(linea: str) -> bool:
    t = linea.strip()
    if not 8 <= len(t) <= 96 or t.endswith("."):
        return False
    if any(p in t for p in ("UNIVERSIDAD", "FACULTAD", "PROGRAMA")):
        return False
    letras = [c for c in t if c.isalpha()]
    return len(letras) >= 3 and all(c.isupper() for c in letras)


def sanear_ocr(texto: str) -> list[str]:
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    texto = re.sub(r"(?<=[a-záéíóúñA-ZÁÉÍÓÚÑ])@(?=[a-záéíóúñA-ZÁÉÍÓÚÑ])", "a", texto)
    texto = re.sub(r"(?<=[a-záéíóúñA-ZÁÉÍÓÚÑ])0(?=[a-záéíóúñA-ZÁÉÍÓÚÑ])", "o", texto)
    return texto.split("\n")


def _separar_temas(texto: str) -> list[str]:
    partes = [p.strip().rstrip(".;:") for p in _SEPARADOR_TEMAS.split(texto)]
    return [p for p in partes if len(p) >= 3]


def _cita_id(apellido: str, anio: int | None, titulo: str) -> str:
    clave = f"{apellido}|{anio or 0}|{normalizar(titulo)}".encode()
    return "CIT-" + hashlib.sha1(clave).hexdigest()[:8].upper()


def _titulo_de_cita(cruda: str, apellido: str, anio: int | None) -> str:
    trabajo = cruda
    comillas = re.search(r"[\"«“]([^\"»”]{6,160})[\"»”]", trabajo)
    if comillas:
        return comillas.group(1).strip()
    if anio is not None:
        idx = trabajo.find(str(anio))
        if idx != -1 and idx + 4 < len(trabajo):
            trabajo = re.sub(r"^[)\].:,;\s\-—]+", "", trabajo[idx + 4:])
    else:
        idx = trabajo.lower().find(apellido.lower())
        if idx != -1:
            resto = trabajo[idx + len(apellido):]
            corte = min((p for p in (resto.find(":"), resto.find(".")) if p != -1), default=-1)
            if corte != -1 and corte + 1 < len(resto):
                trabajo = resto[corte + 1:].strip()
    corte = re.search(
        r"\b(?:Editorial|Ed\.|Ediciones|pp\.|pág\.|págs\.|cap\.|en\s+[A-ZÁÉÍÓÚÑ])\b",
        trabajo,
        re.IGNORECASE,
    )
    if corte and corte.start() > 8:
        trabajo = trabajo[: corte.start()]
    return re.sub(r"[.,;\s\-—]+$", "", trabajo).lstrip()


def _leer_cita(
    linea: str,
    alcance: str,
    unidad: int,
    punto: str | None,
    *,
    alcance_mapeo: str | None = None,
    puntos: list[str] | None = None,
) -> Cita | None:
    limpia = linea.strip().lstrip("-•*").strip()
    if len(limpia) < 10:
        return None
    m = _DETECTOR_CITA.search(limpia)
    if m:
        apellido_bruto = m.group(1).strip()
        nombre = m.group(2).strip()
        anio_txt = m.group(3) or m.group(4) or ""
        anio = int(anio_txt[:4]) if anio_txt[:4].isdigit() else None
        if anio is None:
            hallado = _ANIO.search(limpia)
            anio = int(hallado.group(1)) if hallado else None
    else:
        if alcance == "INLINE":
            return None
        partes = re.split(r"[,:.]", limpia, maxsplit=2)
        if len(partes) < 2:
            return None
        apellido_bruto = partes[0].strip()
        nombre = partes[1].strip()
        hallado = _ANIO.search(limpia)
        anio = int(hallado.group(1)) if hallado else None

    apellido = apellido_canonico(apellido_bruto)
    titulo = _titulo_de_cita(limpia, apellido_bruto, anio)
    rango = _RANGO_PAGINAS.search(limpia)
    desde = int(rango.group(1)) if rango else None
    hasta = (int(rango.group(2)) if rango and rango.group(2) else desde) if rango else None
    if puntos is None:
        puntos = [punto] if punto else []
    elif puntos:
        punto = puntos[0]
    else:
        punto = None
    if alcance_mapeo is None:
        alcance_mapeo = "general" if alcance == "GENERAL" else ("punto" if punto else "unidad")
    return Cita(
        id=_cita_id(apellido, anio, titulo),
        fuente_id="",
        pagina=0,
        unidad=unidad,
        punto=punto,
        cruda=limpia,
        autores=[f"{apellido_bruto}, {nombre}".strip(", ")],
        titulo=titulo,
        anio=anio,
        paginas=(desde, hasta),
        alcance=alcance,
        alcance_mapeo=alcance_mapeo,
        puntos=list(puntos),
    )


# --------------------------------------------------------------------------- #
# FSM
# --------------------------------------------------------------------------- #


def _es_item(linea: str) -> bool:
    """¿La línea es un ítem numerado/letrado y no un título?"""
    return bool(
        _DECIMAL.fullmatch(linea)
        or _ORDINAL.fullmatch(linea)
        or _ITEM_LETRADO.fullmatch(linea)
        or _SUBPUNTO_LETRA.fullmatch(linea)
        or _LETRA_UNIDAD.fullmatch(linea)
    )


def evaluar_calidad(unidades: list[Unidad], citas: list[Cita], rechazadas: list[dict],
                    lineas: int) -> dict:
    """El motor no adivina: si el documento no encaja, lo declara."""
    motivos: list[str] = []
    if not unidades:
        return {"nivel": "fallido", "motivos": ["sin_unidades"]}

    total = sum(len(u.puntos) for u in unidades)
    nums = [u.numero for u in unidades]
    duplicadas = len(nums) - len(set(nums))
    flojas = sum(1 for u in unidades if len(u.puntos) <= 1 and not u.cuerpo)

    if len(unidades) == 1 and total > 50:
        motivos.append(f"una_sola_unidad_con_{total}_puntos")
    elif len(unidades) == 1 and total >= 8:
        motivos.append(f"una_sola_unidad_con_{total}_puntos")  # sospechoso, no fatal
    if duplicadas:
        motivos.append(f"unidades_duplicadas_{duplicadas}")
    if len(unidades) > 1 and flojas / len(unidades) > 0.5:
        motivos.append(f"{flojas}_de_{len(unidades)}_unidades_sin_puntos")
    if citas and len(rechazadas) > 2 * len(citas):
        motivos.append("mas_rechazadas_que_aceptadas")
    if lineas >= 40 and total > lineas * 0.4:  # en documentos chicos la proporción engaña
        motivos.append("puntos_cubren_casi_todo_el_texto")

    fallido = any(m.startswith("sin_unidades") for m in motivos) or any(
        m.startswith("una_sola_unidad_con_") and int(m.rsplit("_", 2)[-2]) > 50 for m in motivos
    )
    # (el nivel final se ajusta afuera si el documento no es un programa)
    nivel = "fallido" if fallido else ("dudoso" if motivos else "ok")
    return {
        "nivel": nivel,
        "motivos": motivos,
        "unidades": len(unidades),
        "puntos": total,
        "unidades_con_pocos_puntos": flojas,
        "citas": len(citas),
        "citas_rechazadas": len(rechazadas),
    }


def parsear(paginas: list[dict], fuente_id: str = "F01") -> dict:
    """paginas: [{"pagina": 1, "texto": "..."}] en orden."""
    lineas: list[tuple[int, str]] = []
    for bloque in paginas:
        for linea in sanear_ocr(bloque.get("texto", "")):
            if linea.strip():
                lineas.append((bloque["pagina"], linea))

    tiene_contenedores = any(_MACRO.fullmatch(linea.strip()) for _, linea in lineas)
    familia_letras = (
        not tiene_contenedores
        and sum(1 for _, linea in lineas if _LETRA_UNIDAD.fullmatch(linea.strip())) >= 3
    )

    def bibliografia_sola_es_general(idx: int) -> bool:
        """Desambigua un rótulo "BIBLIOGRAFÍA" suelto (a veces partido por el PDF).

        1. Si en las 2 líneas siguientes aparece un calificador general
           ("GENERAL", "DE LA CÁTEDRA"...), es general.
        2. Si aparece un rótulo calificado de unidad ("Bibliografía Obligatoria"),
           es de unidad.
        3. Respaldo: si no queda ningún encabezado de unidad en el resto del
           documento, también es general.
        """
        siguientes = [texto.strip() for _, texto in lineas[idx + 1 :] if texto.strip()][:2]
        for siguiente in siguientes:
            if _BIB_GENERAL.fullmatch(siguiente) or es_titulo_general(siguiente):
                return True
            if _BIB_UNIDAD.fullmatch(siguiente) or _MARCADOR_PUNTOS.fullmatch(siguiente):
                return False
        if not any(
            es_encabezado_unidad(texto.strip(), familia_letras)
            for _, texto in lineas[:idx]
        ):
            # Sin unidad previa no hay "general" que desambiguar: se mantiene
            # como bibliografía de unidad (comportamiento histórico).
            return False
        return not any(
            es_encabezado_unidad(texto.strip(), familia_letras)
            for _, texto in lineas[idx + 1 :]
        )

    bib_general_idx = {
        idx
        for idx, (_, texto) in enumerate(lineas)
        if _BIB_SOLA.fullmatch(texto.strip()) and bibliografia_sola_es_general(idx)
    }

    unidades: list[Unidad] = []
    citas: list[Cita] = []
    rechazadas: list[dict] = []
    estado = "PREAMBULO"
    unidad: Unidad | None = None
    punto: Punto | None = None
    pagina_actual = 1
    cerro_oracion = True
    estilo = "UNIDADES_ESTANDAR"

    def nueva_unidad(
        numero: int, etiqueta: str, titulo: str, pagina: int, implicita: bool = False
    ) -> Unidad:
        u = Unidad(numero, titulo or etiqueta, etiqueta, pagina, implicita)
        unidades.append(u)
        return u

    # Bibliografía: las entradas ocupan varias líneas en el PDF. Se acumulan.
    bib_buffer: list[str] = []
    bib_pagina = 1
    bib_alcance = "UNIDAD"
    bib_unidad = 0
    bib_puntos: list[str] = []

    def volcar_bib() -> None:
        nonlocal bib_buffer
        if not bib_buffer:
            return
        bloque = colapsar(" ".join(bib_buffer))
        bib_buffer = []
        if len(bloque) < 12:
            return
        tiene_anio = bool(_ANIO_VALIDO.search(bloque))
        parece = bool(_PARECE_ENTRADA.match(bloque))
        if not tiene_anio and not parece:
            rechazadas.append({"pagina": bib_pagina, "cruda": bloque, "motivo": "no_es_cita"})
            return
        if bib_alcance == "GENERAL":
            alcance_mapeo, puntos = "general", []
        elif bib_puntos:
            alcance_mapeo, puntos = "punto", list(bib_puntos)
        else:
            alcance_mapeo, puntos = "unidad", []
        cita = _leer_cita(
            bloque,
            bib_alcance,
            bib_unidad,
            puntos[0] if puntos else None,
            alcance_mapeo=alcance_mapeo,
            puntos=puntos,
        )
        if cita is None:
            rechazadas.append({"pagina": bib_pagina, "cruda": bloque, "motivo": "no_es_cita"})
            return
        cita.fuente_id, cita.pagina = fuente_id, bib_pagina
        cita.confianza = "alta" if tiene_anio else "baja"
        citas.append(cita)

    for idx, (pagina, cruda) in enumerate(lineas):
        linea = cruda.strip()
        pagina_actual = pagina

        # 1. Bibliografía general
        if _BIB_GENERAL.fullmatch(linea):
            estado = "BIB_GENERAL"
            punto = None
            bib_puntos = []
            continue

        # 1.5 Rótulo suelto (posible rótulo partido por la extracción del PDF).
        if _BIB_SOLA.fullmatch(linea):
            if bib_buffer:
                volcar_bib()
            estado = "BIB_GENERAL" if idx in bib_general_idx else "BIB_UNIDAD"
            punto = None
            bib_puntos = []
            continue

        # 2. Macro-contenedor
        m = _MACRO.fullmatch(linea)
        if m and bib_buffer:
            volcar_bib()
        if m:
            tipo = m.group(1).upper()
            token = m.group(2)
            titulo = limpiar_titulo(m.group(3))
            # PARTE / SECCIÓN / CAPÍTULO son contenedores débiles: aparecen en reglamentos
            # y resoluciones. Solo valen como unidad si traen título propio.
            if tipo in ("PARTE", "SECCIÓN", "CAPÍTULO") and not (
                titulo and titulo[0].isupper() and len(titulo) >= 3
            ):
                m = None
            if m is not None:
                numero = a_entero(token, len(unidades) + 1)
                etiqueta = f"{tipo} {token.upper()}"
                estilo = tipo
                unidad = nueva_unidad(numero, etiqueta, titulo, pagina)
                punto = None
                bib_puntos = []
                estado = "CABECERA_UNIDAD"
                continue

        # 2.5 Contenedor letrado ("A - Introducción"): familia detectada por pre-scan.
        if familia_letras:
            ml = _LETRA_UNIDAD.fullmatch(linea)
            if ml and len(ml.group(2)) < 100:
                letra, titulo = ml.group(1), limpiar_titulo(ml.group(2))
                numero = a_entero(letra, len(unidades) + 1)
                unidad = nueva_unidad(numero, f"SECCIÓN {letra}", titulo, pagina)
                punto = None
                bib_puntos = []
                estado = "CONTENIDOS"
                cerro_oracion = True
                estilo = "SECCIONES_LETRADAS"
                continue

        # 3. Bibliografía de unidad
        mb = _BIB_UNIDAD.fullmatch(linea)
        if mb and estado != "BIB_GENERAL":
            estado = "BIB_UNIDAD"
            bib_puntos = []
            continue

        # 3.5 Bloque CONTENIDOS
        if unidad is not None and _CONTENIDOS.fullmatch(linea):
            estado = "CONTENIDOS"
            punto = None
            cerro_oracion = True
            continue

        # 3.7 ¿Empieza el bloque administrativo? La bibliografía se cierra acá.
        if estado in ("BIB_UNIDAD", "BIB_GENERAL") and _CIERRE_BIB.match(linea):
            volcar_bib()
            estado = "POST_BIB"
            punto = None
            continue

        if estado == "POST_BIB":
            continue

        # 4. Sub-encabezados de bibliografía
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            if estado == "BIB_GENERAL" and es_titulo_general(linea):
                continue
            if len(linea) < 65 and not _DETECTOR_CITA.search(linea):
                if _SUB_COMPLEMENTARIA.search(linea) or _SUB_OBLIGATORIA.search(linea):
                    continue

        # 4.5 Marcador explícito de punto: "1.1.", "1.1. y 1.2.", "Punto 1.2".
        # Las citas que siguen pertenecen a esos puntos hasta el próximo marcador.
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            marcador = _MARCADOR_PUNTOS.fullmatch(linea)
            if marcador:
                volcar_bib()
                bib_puntos = _CODIGO_EN_MARCADOR.findall(marcador.group("codes"))
                continue

        # 5. Bibliografía: se acumula por bloques, no línea por línea.
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            alcance = "GENERAL" if estado == "BIB_GENERAL" else "UNIDAD"
            numero = unidad.numero if (alcance == "UNIDAD" and unidad) else 0
            if bib_buffer and (_NUEVA_ENTRADA.match(linea) or _PARECE_ENTRADA.match(linea)):
                volcar_bib()
            if not bib_buffer:
                bib_pagina = pagina
            if len(bib_buffer) >= 4:
                volcar_bib()
                bib_pagina = pagina
            bib_alcance, bib_unidad = alcance, numero
            bib_buffer.append(linea)
            continue

        # 6. Contenidos de la unidad
        if estado == "CONTENIDOS" and unidad is not None:
            letrado = _ITEM_LETRADO.fullmatch(linea)
            decimal = _DECIMAL.fullmatch(linea)
            codigo_decimal = decimal.group(1).strip() if decimal else None
            unidad_decimal = int(codigo_decimal.split(".")[0]) if codigo_decimal else None
            if letrado:
                letra = letrado.group(1).lower()
                cuerpo = letrado.group(2).strip()
                temas = _separar_temas(cuerpo)
                punto = Punto(
                    f"{unidad.numero}.{letra}",
                    titulo_de_item(cuerpo),
                    pagina,
                    colapsar(cuerpo),
                    temas,
                )
                unidad.puntos.append(punto)
            elif decimal and unidad_decimal == unidad.numero:
                temas = _separar_temas(decimal.group(2).strip())
                punto = Punto(codigo_decimal, titulo_de_item(decimal.group(2)), pagina,
                              colapsar(decimal.group(2)), temas)
                unidad.puntos.append(punto)
            else:
                if punto is None or (cerro_oracion and empieza_oracion(linea)):
                    temas = _separar_temas(linea)
                    codigo = f"{unidad.numero}.{len(unidad.puntos) + 1}"
                    punto = Punto(codigo, titulo_de_item(linea), pagina,
                                  colapsar(linea), temas)
                    unidad.puntos.append(punto)
                else:
                    punto.contenido = colapsar(f"{punto.contenido} {linea}")
                    punto.conceptos.extend(_separar_temas(linea))
            cerro_oracion = termina_oracion(linea)
            continue

        # 7. Cita inline
        if _DETECTOR_CITA.search(linea) and unidad is not None:
            cita = _leer_cita(linea, "INLINE", unidad.numero, punto.codigo if punto else None)
            if cita:
                cita.fuente_id, cita.pagina = fuente_id, pagina
                tiene_anio = bool(_ANIO_VALIDO.search(cita.cruda))
                if not tiene_anio and not _PARECE_ENTRADA.match(cita.cruda):
                    rechazadas.append(
                        {"pagina": pagina, "cruda": cita.cruda, "motivo": "no_es_cita_inline"}
                    )
                    continue
                cita.confianza = "alta" if tiene_anio else "baja"
                citas.append(cita)
                continue

        # 7b. Punto decimal
        decimal = _DECIMAL.fullmatch(linea)
        if decimal:
            codigo = decimal.group(1).strip()
            unidad_codigo = int(codigo.split(".")[0])
            if tiene_contenedores and (unidad is None or unidad_codigo != unidad.numero):
                continue
            if unidad is None:
                if familia_letras:
                    continue
                pagina_actual = pagina
                unidad = nueva_unidad(1, "UNIDAD 1", "Contenidos Analíticos Unidad 1", pagina, True)
            temas = _separar_temas(decimal.group(2).strip())
            if (codigo.count(".") >= 2 and punto is not None
                    and codigo.startswith(punto.codigo + ".")):
                punto.subpuntos.append({
                    "codigo": codigo,
                    "titulo": colapsar(decimal.group(2)),
                    "pagina": pagina,
                })
            else:
                repetido = any(p.codigo == codigo for p in unidad.puntos)
                if repetido:
                    if punto is not None:
                        punto.contenido = colapsar(f"{punto.contenido} {linea}")
                    continue
                punto = Punto(codigo, titulo_de_item(decimal.group(2)), pagina,
                              colapsar(decimal.group(2)), temas)
                unidad.puntos.append(punto)
            estado = "CUERPO_PUNTO"
            continue

        # 8. Punto ordinal
        ordinal = _ORDINAL.fullmatch(linea)
        if ordinal and unidad is not None:
            token_a, token_b = ordinal.group(1) or "", ordinal.group(2) or ""
            # En un documento con contenedores, un "4." suelto en el preámbulo es una
            # sección del documento, no un punto. Dentro de una unidad, "1.-" SÍ es un punto.
            if tiene_contenedores and not token_a and estado == "PREAMBULO":
                continue
            numero = a_entero(token_a or token_b, len(unidad.puntos) + 1)
            # Invariante: numeración secuencial. Un salto grande es una ley/artículo
            # ("26.529", "17.711"), no un punto. Un código repetido tampoco.
            esperado = len(unidad.puntos) + 1
            repetido = any(p.codigo == f"{unidad.numero}.{numero}" for p in unidad.puntos)
            if numero > esperado + 2 or repetido:
                if punto is not None:
                    punto.contenido = colapsar(f"{punto.contenido} {linea}")
                    punto.conceptos.extend(_separar_temas(linea))
                continue
            temas = _separar_temas(ordinal.group(3).strip())
            punto = Punto(f"{unidad.numero}.{numero}", titulo_de_item(ordinal.group(3)), pagina,
                          colapsar(ordinal.group(3)), temas)
            unidad.puntos.append(punto)
            estado = "CUERPO_PUNTO"
            continue

        # 9. Subpunto alfabético
        sub = _SUBPUNTO_LETRA.fullmatch(linea)
        if sub and punto is not None:
            letra = sub.group(1).lower()
            punto.subpuntos.append({
                "codigo": f"{punto.codigo}.{letra}",
                "titulo": colapsar(sub.group(2)),
                "pagina": pagina,
            })
            continue

        # 9.5 Subtítulo temático libre
        if es_subtitulo_libre(linea):
            if estado == "CABECERA_UNIDAD" and unidad is not None:
                if (
                    unidad.titulo == unidad.etiqueta
                    and len(linea) < 110
                    and not _es_item(linea)
                ):
                    unidad.titulo = limpiar_titulo(linea)
                continue
            if tiene_contenedores and estado == "PREAMBULO":
                continue
            if unidad is None:
                if familia_letras:
                    continue
                unidad = nueva_unidad(1, "UNIDAD 1", "Contenidos Analíticos Unidad 1", pagina, True)
            codigo = f"{unidad.numero}.{len(unidad.puntos) + 1}"
            punto = Punto(codigo, limpiar_titulo(linea), pagina, colapsar(linea),
                          _separar_temas(linea) or [colapsar(linea)])
            unidad.puntos.append(punto)
            estado = "CUERPO_PUNTO"
            if not tiene_contenedores:
                estilo = "SUBTITULOS_TEMATICOS_LIBRES"
            continue

        # 10. Continuación
        if estado == "CABECERA_UNIDAD" and unidad is not None:
            if unidad.titulo == unidad.etiqueta and len(linea) < 110 and not _es_item(linea):
                unidad.titulo = limpiar_titulo(linea)
            else:
                unidad.cuerpo = colapsar(f"{unidad.cuerpo} {linea}")
        elif estado == "CUERPO_PUNTO" and punto is not None:
            punto.contenido = colapsar(f"{punto.contenido} {linea}")
            punto.conceptos.extend(_separar_temas(linea))

    volcar_bib()

    if not unidades:
        unidad = nueva_unidad(1, "UNIDAD 1", "Contenidos Analíticos", pagina_actual, True)
        texto = " ".join(t for _, t in lineas[:15]).strip() or "Contenidos Analíticos"
        titulo = limpiar_titulo(texto[:120])
        unidad.puntos.append(Punto("1.1", titulo, pagina_actual, colapsar(texto), [titulo]))
    for u in unidades:
        if not u.puntos:
            u.puntos.append(Punto(f"{u.numero}.1", u.titulo, u.pagina, u.titulo, [u.titulo]))

    # Un mismo número de unidad puede aparecer varias veces (encabezado repetido,
    # mención en el texto). Se fusiona: el primero manda, el resto aporta puntos/cuerpo.
    unicas: list[Unidad] = []
    vistas: dict[int, Unidad] = {}
    for u in unidades:
        previa = vistas.get(u.numero)
        if previa is None:
            vistas[u.numero] = u
            unicas.append(u)
        else:
            previa.puntos.extend(u.puntos)
            if u.cuerpo:
                previa.cuerpo = colapsar(f"{previa.cuerpo} {u.cuerpo}")
    unidades = unicas

    citas = _reconciliar(unidades, citas)
    texto = " ".join(linea for _, linea in lineas)
    marcas = len(_ESTRUCTURA.findall(texto))
    if len(unidades) >= 2:
        tipo_doc = "programa"
    elif marcas >= 15:
        tipo_doc = "multi_asignatura"   # un PDF con varios programas adentro
    elif marcas >= 1:
        tipo_doc = "programa"   # tiene estructura curricular: si falla, es del parser
    elif _NO_ES_PROGRAMA.search(texto[:6000]):
        tipo_doc = "plan_de_carrera"
    else:
        tipo_doc = "desconocido"
    calidad = evaluar_calidad(unidades, citas, rechazadas, len(lineas))
    if tipo_doc == "multi_asignatura":
        calidad = {"nivel": "fallido", "motivos": ["varias_asignaturas_en_un_pdf"],
                   "unidades": len(unidades), "puntos": sum(len(u.puntos) for u in unidades),
                   "citas": len(citas), "citas_rechazadas": len(rechazadas)}
    elif tipo_doc == "plan_de_carrera":
        calidad = {"nivel": "no_aplica", "motivos": ["documento_no_es_programa_de_catedra"],
                   "unidades": len(unidades), "puntos": sum(len(u.puntos) for u in unidades),
                   "citas": len(citas), "citas_rechazadas": len(rechazadas)}
    citas_por_punto: dict[str, list[str]] = {}
    citas_por_unidad: dict[int, list[str]] = {}
    for c in citas:
        if c.alcance_mapeo == "punto":
            for codigo in c.puntos:
                citas_por_punto.setdefault(codigo, []).append(c.id)
        elif c.alcance_mapeo == "unidad":
            citas_por_unidad.setdefault(c.unidad, []).append(c.id)
    bibliografia_general = [c.id for c in citas if c.alcance_mapeo == "general"]
    tiene_general = bool(bibliografia_general)

    def fuente_de_punto(codigo: str, numero_unidad: int) -> str:
        if citas_por_punto.get(codigo):
            return "punto"
        if citas_por_unidad.get(numero_unidad):
            return "unidad"
        return "general" if tiene_general else "ninguna"

    return {
        "tipo_documento": tipo_doc,
        "calidad": calidad,
        "fuente_rectora": fuente_id,
        "estilo_jerarquia": estilo,
        "bibliografia_general": bibliografia_general,
        "tiene_general": tiene_general,
        "bibliografia_general_sin_vincular": any(c.global_ref for c in citas),
        "unidades": [
            {
                "numero": u.numero,
                "etiqueta": u.etiqueta,
                "titulo": u.titulo,
                "pagina": u.pagina,
                "implicita": u.implicita,
                "cuerpo": u.cuerpo,
                "bibliografia_unidad": citas_por_unidad.get(u.numero, []),
                "puntos": [
                    {
                        "codigo": p.codigo,
                        "titulo": p.titulo,
                        "pagina": p.pagina,
                        "contenido": p.contenido,
                        "conceptos": p.conceptos,
                        "subpuntos": p.subpuntos,
                        "bibliografia": citas_por_punto.get(p.codigo, []),
                        "fuente_bibliografia": fuente_de_punto(p.codigo, u.numero),
                        "sin_bibliografia": fuente_de_punto(p.codigo, u.numero) == "ninguna",
                    }
                    for p in u.puntos
                ],
            }
            for u in unidades
        ],
        "citas_rechazadas": rechazadas,
        "citas": [
            {
                "id": c.id,
                "fuente_id": c.fuente_id,
                "pagina": c.pagina,
                "unidad": c.unidad,
                "punto": c.punto,
                "puntos": c.puntos,
                "alcance_mapeo": c.alcance_mapeo,
                "punto_sugerido": c.punto_sugerido,
                "cruda": c.cruda,
                "autores": c.autores,
                "titulo": c.titulo,
                "anio": c.anio,
                "paginas": list(c.paginas),
                "alcance": c.alcance,
                "global_ref": c.global_ref,
                "confianza": c.confianza,
                "afinidad": c.afinidad,
            }
            for c in citas
        ],
    }


def parsear_proyecto(ruta: Path) -> dict:
    """Lee work/extracted.json, parsea la fuente rectora y escribe work/parsed.json."""
    datos = leer_json(ruta / "work" / "extracted.json")
    fuentes = datos.get("fuentes", [])
    if not fuentes:
        raise SystemExit("[error] no hay fuentes: corré 'fenix ingest' primero")
    rectora = next(
        (f for f in fuentes if "programa" in f["archivo"].lower() and f.get("texto")),
        next((f for f in fuentes if f.get("texto")), fuentes[0]),
    )
    resultado = parsear(rectora.get("texto", []), rectora["id"])

    # Un solo PDF con varios programas adentro: se segmenta y se parsea cada uno.
    if resultado.get("tipo_documento") == "multi_asignatura":
        segmentos = segmentar(rectora.get("texto", []))
        detalle = []
        for seg in segmentos:
            sub = parsear(seg["paginas"], rectora["id"])
            if len(sub["unidades"]) == 1:
                sub["unidades"][0]["titulo"] = seg["asignatura"]
            nivel = sub["calidad"]["nivel"]
            motivos = sub["calidad"]["motivos"]
            # Un programa de una sola asignatura sin divisiones en unidades es normal.
            if nivel == "dudoso" and all(m.startswith("una_sola_unidad_") for m in motivos):
                nivel = "ok"
            detalle.append(
                {
                    "asignatura": seg["asignatura"],
                    "pagina": seg["pagina"],
                    "nivel": nivel,
                    "unidades": len(sub["unidades"]),
                    "puntos": sum(len(u["puntos"]) for u in sub["unidades"]),
                }
            )
        if detalle:
            ok = sum(1 for d in detalle if d["nivel"] == "ok")
            resultado["segmentos"] = detalle
            resultado["calidad"] = {
                "nivel": "ok" if ok == len(detalle) else "dudoso",
                "motivos": [f"{len(detalle)}_segmentos", f"{ok}_ok"],
                "unidades": sum(d["unidades"] for d in detalle),
                "puntos": sum(d["puntos"] for d in detalle),
            }

    escribir_json(ruta / "work" / "parsed.json", resultado)
    return resultado


def _reconciliar(unidades: list[Unidad], citas: list[Cita]) -> list[Cita]:
    """Completa la señal informativa de afinidad, SIN asignar puntos.

    La verdad sobre el alcance la declara el documento (marcadores de punto,
    sección de bibliografía de unidad o general). `punto_sugerido` y `afinidad`
    quedan solo como dato de apoyo para revisión humana: nunca mueven una cita
    de su alcance real.
    """
    if not citas:
        return citas
    for cita in citas:
        if cita.alcance_mapeo == "general":
            cita.global_ref = True
        if cita.alcance_mapeo == "punto" or cita.puntos:
            cita.punto = cita.puntos[0] if cita.puntos else None
            continue
        apellido = apellido_canonico(cita.autores[0] if cita.autores else "")
        tokens_titulo = tokenizar(cita.titulo)
        hash_titulo = simhash64(tokens_titulo)
        mejor, mejor_punto = 0.0, None
        for u in unidades:
            if cita.unidad and u.numero != cita.unidad:
                continue
            for p in u.puntos:
                texto_punto = f"{u.titulo} {p.titulo} {' '.join(p.conceptos)}"
                normalizado = normalizar(texto_punto)
                tokens = tokenizar(texto_punto)
                bonus = 0.55 if len(apellido) >= 3 and apellido in normalizado else 0.0
                compartidos = len(set(tokens_titulo) & set(tokens))
                solape = compartidos / len(tokens_titulo) if tokens_titulo else 0.0
                similitud = (64 - hamming(hash_titulo, simhash64(tokens))) / 64.0
                afinidad = bonus + 0.65 * solape + 0.35 * similitud
                if afinidad > mejor:
                    mejor, mejor_punto = afinidad, p
        cita.afinidad = round(mejor, 3)
        if mejor >= UMBRAL_AFINIDAD and mejor_punto is not None:
            cita.punto_sugerido = mejor_punto.codigo
    return citas
