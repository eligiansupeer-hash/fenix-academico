"""Parser curricular: FSM de 5 estados portada de CurricularSyllabusParser.kt.

Diferencia con el original Kotlin: cada unidad, punto y cita se ancla a la página
real del PDF. Sin página no hay validador de citas, y sin validador no hay producto.
"""

from __future__ import annotations

import hashlib
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .cobertura import contiene_frase, linea_con_contenido
from .fuentes import calidad_parseo, elegir_fuente_rectora, rol_declarado
from .paths import escribir_json, leer_json
from .segmentar import segmentar

# Versión del parser. Cambiarla invalida todo caché: el verificador reprocesa
# cuando ``work/parsed.json`` no tiene exactamente esta versión.
PARSER_VERSION = "2026-12-15.15"

# Huella del código de este archivo, calculada al importar. El verificador la
# compara con la guardada en parsed.json para no auditar un código distinto.
PARSER_HASH = hashlib.sha256(Path(__file__).resolve().read_bytes()).hexdigest()

# Caracteres invisibles que PyMuPDF deja al inicio (U+200B, BOM, etc.): no son
# texto y rompen la detección de viñeta y de autor.
_INVISIBLES = "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad"
_TABLA_INVISIBLES = str.maketrans("", "", _INVISIBLES)


def limpiar_invisibles(texto: str) -> str:
    """Quita caracteres de ancho cero/BOM que no son contenido."""
    return texto.translate(_TABLA_INVISIBLES)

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

# --------------------------------------------------------------------------- #
# Taxonomía de contenedores (datos, no regex enterrada)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Contenedor:
    """Un tipo de división mayor que el documento puede usar.

    `anida` indica que el contenedor suele colgar de otro (TEMA dentro de EJE).
    `debil` marca los que necesitan título propio para no confundirse con
    reglamentos (PARTE / SECCIÓN / CAPÍTULO).
    """

    nombre: str
    tipo: str
    alias: tuple[str, ...] = ()
    anida: bool = False
    debil: bool = False


CONTENEDORES: tuple[Contenedor, ...] = (
    Contenedor("UNIDAD", "unidad", ("UNIDADES", "UNIDAD TEMÁTICA", "UNIDAD DE APRENDIZAJE")),
    Contenedor("BOLILLA", "bolilla", ("BOLILLAS",)),
    Contenedor("EJE TEMÁTICO", "eje", ("EJE", "EJES", "EJE TEMATICO", "EJES TEMÁTICOS")),
    Contenedor(
        "NÚCLEO PROBLÉMICO",
        "nucleo",
        ("NUCLEO PROBLEMICO", "NÚCLEO", "NUCLEO", "NÚCLEOS PROBLÉMICOS"),
    ),
    Contenedor("MÓDULO", "modulo", ("MODULO", "MÓDULOS", "MODULOS"), anida=True),
    Contenedor("BLOQUE", "bloque", ("BLOQUES", "BLOQUE CURRICULAR", "BLOQUE TEMÁTICO"), anida=True),
    Contenedor("TEMA", "tema", ("TEMAS",), anida=True),
    Contenedor("PARTE", "parte", ("PARTES",), debil=True),
    Contenedor("SECCIÓN", "seccion", ("SECCION", "SECCIONES"), anida=True, debil=True),
    Contenedor(
        "CAPÍTULO",
        "capitulo",
        ("CAPITULO", "CAPÍTULOS", "CAPITULOS"),
        anida=True,
        debil=True,
    ),
    Contenedor(
        "GUÍA DE APRENDIZAJE",
        "guia",
        ("GUÍA", "GUIA", "GUÍA DE ESTUDIO", "GUIA DE ESTUDIO", "GUÍAS DE APRENDIZAJE"),
        anida=True,
    ),
    Contenedor("TALLER", "taller", ("TALLERES",), anida=True),
)

_NOMBRES_CONTENEDOR = sorted(
    {nombre for spec in CONTENEDORES for nombre in (spec.nombre, *spec.alias)},
    key=lambda n: (-len(n.split()), -len(n)),
)
_TIPO_POR_NOMBRE = {
    normalizar(nombre): spec.tipo for spec in CONTENEDORES for nombre in (spec.nombre, *spec.alias)
}
_DEBIL_POR_TIPO = {spec.tipo: spec.debil for spec in CONTENEDORES}
_MARCAS_POR_NORMALIZADO = {
    normalizar(nombre): nombre
    for spec in CONTENEDORES
    for nombre in (spec.nombre, *spec.alias)
}


def _marca_contenedor_sola(linea: str) -> str | None:
    """Devuelve el nombre canónico si la línea es SOLO una marca de contenedor.

    Un documento puede escribir ``UNIDAD`` en una línea y el título en la
    siguiente. No es una restricción de forma: es una marca estructural que el
    parser convierte en unidad leyendo el título de la línea siguiente.
    """
    t = linea.strip().rstrip(".:;-–— ").strip()
    if not t:
        return None
    return _MARCAS_POR_NORMALIZADO.get(normalizar(t))


def tipo_contenedor(nombre: str) -> str:
    """Nombre detectado en el documento -> tipo canónico."""
    return _TIPO_POR_NOMBRE.get(normalizar(nombre), "unidad")


def es_contenedor_debil(nombre: str) -> bool:
    return _DEBIL_POR_TIPO.get(tipo_contenedor(nombre), False)


_MACRO = re.compile(
    r"^\s*(?:(?:\d+[\.\-\)]\s*)?)(?P<nombre>"
    + "|".join(re.escape(nombre) for nombre in _NOMBRES_CONTENEDOR)
    + r")\b\s*(?:N\s*[°ºo\.]?\s*)?"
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
# "4", "4.", "IV." solos: son marcadores, nunca el título de un punto.
_NUMERAL_SUELTO = re.compile(
    r"^\s*(?:\d{1,3}|[IVXLCDM]{1,6})\s*[\.\)\-—–:]?\s*$", re.IGNORECASE
)
_SUBPUNTO_LETRA = re.compile(r"^\s*([a-zA-Z])[\)\.\-]\s+(.+)$")
_ITEM_LETRADO = re.compile(r"^\s*([a-zA-Z])\s*[\)\.\-—–]+\s*(.+)$")
# Enumeración letrada inline: "a) ... b) ... c) ..." todo en el mismo párrafo.
# No abre subpunto: es parte del título del punto.  El marcador siguiente va
# precedido de espacio y de una letra distinta de la primera (no confunde
# "a) único ítem" con una lista).
_ENUMERACION_INLINE = re.compile(r"\s+[b-zA-Z]\)\s+\S")
# "CONTENIDOS" (plural) es un rótulo del programa. "CONTENIDO" en singular es
# la columna de un cronograma y no abre un bloque de contenidos.
_CONTENIDOS = re.compile(r"^\s*CONTENIDOS(?:\s+M[IÍ]NIMOS)?\s*:?\s*$", re.IGNORECASE)
# Algunos programas rotulan la lista como "Contenidos Temáticos:" (con dos
# puntos). No se acepta la variante sin dos puntos: en un cronograma la columna
# "CONTENIDO" no abre un bloque de contenidos.
_CONTENIDOS_TEMATICOS = re.compile(
    r"^\s*CONTENIDOS?\s+TEM[AÁ]TICOS\s*:\s*$", re.IGNORECASE
)
# Bloque de objetivos: es una sección que el motor NO extrae (no abre punto ni
# produce citas). El documento la usa como encabezado de sección ("2.1.
# OBJETIVOS ESPECÍFICOS DE LA ASIGNATURA") o como rótulo seguido de viñetas.
_OBJETIVOS = re.compile(
    # Encabezado corto que empieza con OBJETIVOS ("Objetivos específicos de la
    # unidad:", "2.1. OBJETIVOS ESPECÍFICOS DE LA ASIGNATURA"). El tope de
    # caracteres evita tomar una oración ("Objetivos: Se evalúa la capacidad…").
    r"^\s*OBJETIVOS?\b[^.]{0,48}:?\s*$",
    re.IGNORECASE,
)

# Encabezados que CIERRAN la bibliografía (cronograma, actas, firmas...).
_ASIGNACION_TAREAS = re.compile(
    r"^\s*(?:\d{1,2}[\.\)\-]\s*)?ASIGNACI[OÓ]N\s+DE\s+TAREAS\b",
    re.IGNORECASE,
)
_CIERRE_BIB = re.compile(
    r"^\s*(?:\d+[\.\)\-]\s*)?(?:CRONOGRAMA|DICTADO\s+DE\s+CLASES|MODALIDAD|EVALUACI[OÓ]N"
    r"|METODOLOG[IÍ]A|R[EÉ]GIMEN|FIRMAS?|ACREDITACI[OÓ]N|ANEXO|AP[EÉ]NDICE"
    r"|OBJETIVOS?|FUNDAMENTACI[OÓ]N|PROP[OÓ]SITOS?|CARGA\s+HORARIA"
    r"|CORRELATIVAS?|REQUISITOS?|FECHAS?\s+(?:DE|E)\s+INSTANCIAS?)\b",
    re.IGNORECASE,
)


def es_cierre_bibliografia(linea: str) -> bool:
    """¿La línea es un encabezado administrativo (y no prosa que empieza igual)?

    ``_CIERRE_BIB`` matchea la palabra inicial, así que "metodología
    cualitativa en los estudios rurales…" (continuación de una cita) cerraba
    la bibliografía. Solo una forma de rótulo (mayúsculas, dos puntos o línea
    corta) corta el bloque.
    """
    t = linea.strip()
    if not t:
        return False
    letras = [c for c in t if c.isalpha()]
    if letras and all(c.isupper() for c in letras):
        return True
    if t.endswith(":"):
        return True
    return len(t.split()) <= 6


# Encabezados administrativos / etiquetas de sección: cortan CUALQUIER ítem
# abierto (no solo la bibliografía). Se exige línea corta para no confundir un
# título temático ("Evaluación de proyectos") con la sección "EVALUACIÓN".
_CIERRE_ITEM = re.compile(
    r"^\s*(?:\d+[\.\)\-]\s*)?(?:CRONOGRAMA|DICTADO\s+DE\s+CLASES|MODALIDAD"
    r"|EVALUACI[OÓ]N|METODOLOG[IÍ]A(?:\s+DE\s+(?:EVALUACI[OÓ]N|TRABAJO))?|R[EÉ]GIMEN|FIRMAS?"
    r"|ACREDITACI[OÓ]N|ANEXO|AP[EÉ]NDICE|OBJETIVOS?(?:\s+(?:GENERALES|ESPEC[IÍ]FICOS|PARTICULARES|DE\s+APRENDIZAJE))?"
    r"|FUNDAMENTACI[OÓ]N|PROP[OÓ]SITOS?|CARGA\s+HORARIA|HORAS?\s+(?:TOTALES|SEMANALES)"
    r"|CORRELATIVAS?|REQUISITOS?"
    r"|CONTENIDOS?(?:\s+M[IÍ]NIMOS)?)\s*:?\s*$",
    re.IGNORECASE,
)
# Viñeta genérica: límite de ítem, no parte del título.
_VINETA = re.compile(r"^\s*[-–—•*]\s+(.+)$")
# Pie de página repetido por el PDF ("Firma Profesor/a", "Titular y/
# responsable", separadores). No es contenido: si queda entre dos líneas de una
# cita, el parser la corta en dos. Se descarta al armar la lista de líneas.
_PIE_PAGINA = re.compile(
    r"^\s*(?:[-–—_=]{3,}|Firma\s+Profesor/?a|Titular\s+y/?\s*responsable"
    r"|\.|EX-\d{4}-\S+(?:\s+\S+)*"
    r"|(?:Lic|Prof|Mgter|Dr|Dra)\.?\s+[A-ZÁÉÍÓÚÑ][^\n]{2,80})\s*$",
    re.IGNORECASE,
)
# Conteo de viñetas del documento (incluye las que el FSM no usa como límite).
_VINETA_LINEA = re.compile(r"^\s*[✔✓⮚►•·◦*\-–—■□▪▫➢➤➔→]\s+")
# Una línea que EMPIEZA con viñeta abre ítem, aunque el PDF no haya dejado
# espacio después del guion ("-Comunicación comunitaria…"). El guion sin
# espacio solo cuenta para los guiones: "*NOTA" sigue siendo una nota.
_ABRE_VINETA = re.compile(
    r"^\s*(?:[-–—]\s*\S|[•*➢➤⮚►■□▪▫·✔✓⮞→]\s+\S)"
)
# Invariante de cita: año de 4 cifras, "s/f" o "s.d.".
_ANIO_VALIDO = re.compile(r"\b(1[89]\d{2}|20[0-3]\d)\b|\bs\s*/\s*f\b|\bs\.\s?d\.?", re.IGNORECASE)
# Año entre paréntesis/corchetes: "Samaja, J. (2004)", "Muro, A. (1999)".
_ANIO_PARENTESIS = re.compile(r"[\(\[]\s*(?:1[89]\d{2}|20[0-3]\d)")
# ¿La línea arranca una entrada bibliográfica nueva? ("APELLIDO, Nombre" o viñeta)
_PARECE_ENTRADA = re.compile(
    r"^[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]{1,30}"
    r"(?:\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]+){0,4},\s*[A-ZÁÉÍÓÚÑÜ]"
)
# Viñeta al inicio de una entrada de bibliografía. El contenido que sigue es la
# entrada; una viñeta SOLA es un separador entre entradas (no una cita).
# \uf0b7 es la viñeta de la fuente Symbol que usa PyMuPDF en varios PDFs.
_VINETA_BIB = re.compile(
    r"^\s*[-–—•●○◦*➢➤⮚►▶▸■□▪▫·\uf0b7\uf0a7\uf0d8✔✓]\s*(.*)$"
)
# Rótulos de sección dentro de la bibliografía: cierran la entrada abierta y no
# se citan ("ESPECIAL" hoy se pegaba al final de la entrada anterior).
_ROTULO_SECCION_BIB = re.compile(
    r"^(?:GENERAL|ESPECIAL|ESPEC[IÍ]FICAS?|COMPLEMENTARIAS?|OBLIGATORIAS?"
    r"|B[AÁ]SICAS?|DOCTRINA|JURISPRUDENCIA|FUENTES(?:\s+GENERALES)?"
    r"|OBRAS\s+CITADAS|OTRAS\s+FUENTES"
    r"|DE\s+LA\s+UNIDAD(?:\s+TEM[AÁ]TICA)?|DE\s+LA\s+C[AÁ]TEDRA)$",
    re.IGNORECASE,
)
# Sub-rótulo de categoría dentro de un bloque de bibliografía. La categoría es
# la palabra escrita por el profesor: no se traduce ni se interpreta. El texto
# original se conserva como evidencia (`rotulo`).
_CATEGORIAS_LITERALES = {
    "general",
    "especial",
    "especifica",
    "especificas",
    "complementaria",
    "complementarias",
    "obligatoria",
    "obligatorias",
    "basica",
    "basicas",
}
_PREFIJO_ROTULO_BIB = re.compile(
    r"^(?:bibliografia|referencias(?:\s+bibliograficas)?|lecturas)\s+"
)
# Prefijo que convierte lo que sigue en categoría: "Bibliografía Adicional".
# No se incluyen "Lecturas"/"Material de lectura": esos encabezados pueden
# calificar la lista sin nombrar una categoría.
_PREFIJO_CATEGORIA_BIB = re.compile(
    r"^(?:bibliografia|referencias(?:\s+bibliograficas)?)\s+"
)
# Bordes que no son parte del rótulo: viñeta, dos puntos, punto final.
_BORDE_ROTULO = " \t-–—•*·.:;"

# Marcadores de ALCANCE que pueden ocupar el lugar de una categoría. No son
# categorías: nombran el nivel al que aplica la lista.
_ALCANCE_BIB = re.compile(
    r"(?:"
    r"unidad(?:es)?(?:\s+tem[aá]tica(?:s)?)?|m[oó]dulo(?:s)?|bolilla(?:s)?"
    r"|punto(?:s)?|c[aá]tedra(?:s)?|tema(?:s)?"
    r"|de\s+la\s+unidad(?:\s+tem[aá]tica)?|del\s+m[oó]dulo|de\s+la\s+bolilla"
    r"|de\s+la\s+c[aá]tedra|del\s+programa|de\s+la\s+asignatura|del\s+tema"
    r"|del\s+bloque|del\s+eje|del\s+n[uú]cleo|de\s+la\s+secci[oó]n|de\s+la\s+gu[ií]a"
    r")(?:\s+\d+(?:\.\d+)*)?"
)
# El alcance puede ir al final de una categoría ("obligatoria de la unidad").
_ALCANCE_BIB_SUFIJO = re.compile(r"\s+" + _ALCANCE_BIB.pattern + r"$")

# Pistas de ALCANCE que puede declarar un rótulo. No se deduce del significado
# de la categoría: solo cuentan las palabras que nombran el nivel.
_CUE_ALCANCE_CATEDRA = re.compile(
    r"\bde\s+la\s+catedra\b|\bdel\s+programa\b|\bde\s+la\s+asignatura\b"
)
_CUE_ALCANCE_UNIDAD = re.compile(
    r"\bde\s+la\s+unidad\b|\bde\s+la\s+bolilla\b|\bdel\s+modulo\b|\bdel\s+bloque\b"
    r"|\bdel\s+tema\b|\bdel\s+eje\b|\bdel\s+nucleo\b|\bde\s+la\s+seccion\b"
    r"|\bde\s+la\s+guia\b|\bunidad\s+(?:n\s*[°ºo\.]?\s*)?\d+\b"
)
# Un rótulo "general" no declara por sí solo el alcance cátedra: el mismo
# adjetivo puede calificar la bibliografía de una unidad. Solo se usa cuando el
# bloque está después de la última unidad del documento.
_ROTULO_GENERAL = re.compile(
    r"\bbibliografia\s+general\b|\breferencias\s+bibliograficas\s+generales\b"
)


# Prosa que cierra la bibliografía (no es una entrada: es el cierre del programa).
_PROSA_FIN_BIB = re.compile(
    r"^(?:El\s+presente|La\s+presente|Se\s+hace\s+constar|Este\s+programa"
    r"|Los\s+presentes|Cabe\s+(?:destacar|señalar)|Nota)\b",
    re.IGNORECASE,
)
# Obras cuyo título arranca en mayúsculas sostenidas y sin coma (no son
# apellidos, pero sí entradas bibliográficas legítimas).
_ROTULOS_OBRA = {
    "CÓDIGO", "CODIGO", "CÓDIGOS", "CODIGOS", "FUNDAMENTOS", "REVISTA", "REVISTAS",
    "LEY", "LEYES", "DECRETO", "DECRETOS", "CONSTITUCIÓN", "CONSTITUCION",
}
# Palabras en mayúsculas que abren una sección, nunca una cita.
_NO_APELLIDOS = {
    "GENERAL", "ESPECIAL", "ESPECÍFICA", "ESPECIFICA", "ESPECÍFICAS", "ESPECIFICAS",
    "COMPLEMENTARIA", "COMPLEMENTARIAS", "OBLIGATORIA", "OBLIGATORIAS", "BÁSICA",
    "BASICA", "BÁSICAS", "BASICAS", "BIBLIOGRAFÍA", "BIBLIOGRAFIA", "REFERENCIAS",
    "LECTURAS", "MATERIAL", "MATERIALES", "CONTENIDO", "CONTENIDOS", "OBJETIVOS",
    "EVALUACIÓN", "EVALUACION", "UNIDAD", "UNIDADES", "TEMA", "TEMAS", "PARTE",
    "PARTES", "SECCIÓN", "SECCION", "CAPÍTULO", "CAPITULO", "CRONOGRAMA", "ANEXO",
    "APÉNDICE", "APENDICE", "PROGRAMA", "UNIVERSIDAD", "FACULTAD", "VIDEOS",
    "NORMAS", "RESOLUCIONES", "JURISPRUDENCIA", "DOCTRINA", "OBRAS", "CITADAS",
    "INTRODUCCIÓN", "INTRODUCCION", "CONCLUSIÓN", "CONCLUSION", "BLOQUE", "MÓDULO",
    "MODULO", "EJE", "NÚCLEO", "NUCLEO", "TALLER", "GUÍA", "GUIA",
}
# Sintaxis romana canónica: miles, centenas, decenas y unidades con las formas
# sustractivas permitidas (IX, IV, XL, XC, CD, CM). Rechaza "IIII", "IC", "VX".
_ROMANO_CANONICO = re.compile(
    r"^M{0,4}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$"
)


def es_numeral_romano(token: str) -> bool:
    """¿El token es un numeral romano sintácticamente válido ("XIV", "XXVI")?

    No alcanza con que todas sus letras pertenezcan al alfabeto romano: la
    notación sustractiva y la repetición tienen reglas. "IIII" o "IC" no son
    numerales, aunque estén formados por letras válidas.
    """
    t = token.strip().upper()
    return bool(t) and bool(_ROMANO_CANONICO.fullmatch(t))


# Prefijo de una ENTRADA de bibliografía enumerada por el documento: "1.",
# "2)", "(3)", o romanos "I." / "II)". Solo se usa dentro de un bloque de
# bibliografía; exige separador y texto detrás para no confundir años
# ("2001."), decimales de punto ("1.2.") ni rangos de página.
_NUMERADA_BIB = re.compile(
    r"^\s*(?:\(\s*(?P<par>\d{1,3})\s*\)|(?P<num>\d{1,3})[\.\)])\s+(?P<resto>\S.*)$"
)
_NUMERADA_ROMANA_BIB = re.compile(
    r"^\s*(?:\(\s*(?P<par>[IVXLCDM]{2,7})\s*\)|(?P<num>[IVXLCDM]{2,7})[\.\)])\s+(?P<resto>\S.*)$"
)
_COMILLAS_ENTRADA = '"“«'


def prefijo_entrada_numerada(linea: str) -> tuple[str, str] | None:
    """(número, texto) si la línea abre una entrada enumerada de bibliografía.

    No se aplica a rótulos de sección ("XVI. CONTENIDOS") ni a decimales
    ("2.1. Samaja…", que tienen su propio tratamiento de punto).
    """
    t = limpiar_invisibles(linea).strip()
    if not t:
        return None
    for patron, romano in ((_NUMERADA_BIB, False), (_NUMERADA_ROMANA_BIB, True)):
        m = patron.match(t)
        if not m:
            continue
        token = (m.group("par") or m.group("num") or "").strip()
        if romano and not es_numeral_romano(token):
            continue
        resto = m.group("resto").strip()
        if not resto:
            continue
        if _ROTULO_SECCION_BIB.fullmatch(resto) or es_encabezado_seccion(resto):
            return None
        return token, resto
    return None


def _inicia_entrecomillada(linea: str) -> bool:
    """¿La línea empieza con comillas de título y trae año o coma?"""
    t = limpiar_invisibles(linea).strip()
    if not t or t[0] not in _COMILLAS_ENTRADA:
        return False
    return bool(_ANIO.search(t) or "," in t)


def _separar_titulo_entrecomillado(texto: str) -> tuple[str, str] | None:
    """Separa el título entrecomillado del resto de la entrada, si existe."""
    t = texto.strip()
    if not t or t[0] not in _COMILLAS_ENTRADA:
        return None
    cierre = '"' if t[0] == '"' else ("»" if t[0] == "«" else "”")
    pos = t.find(cierre, 1)
    if pos == -1:
        return None
    return t[1:pos].strip(), t[pos + 1 :].strip()


# "Apellido, Nombre" en Altas mixtas, con iniciales ("Hernández R., Dormido R.").
_ENTRADA_MIXTA = re.compile(
    r"^[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]{1,32}"
    r"(?:\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\.\-]+){0,5},\s*[A-ZÁÉÍÓÚÑÜ]"
)


def _es_palabra_mayusculas(token: str) -> bool:
    """¿El token es una palabra en mayúsculas sostenidas (apellido / rótulo)?"""
    letras = [c for c in token if c.isalpha()]
    if len(letras) < 4 or not all(c.isupper() for c in letras):
        return False
    return all(c.isalpha() or c in "'’.-" for c in token)


_NO_APELLIDOS_MIXTA = {
    "revista", "rev", "editorial", "editora", "ediciones", "editores", "papeles",
    "ceic", "cuaderno", "cuadernos", "anales", "coleccion", "serie", "biblioteca",
    "universidad", "facultad", "escuela", "instituto", "consejo", "ministerio",
    "gobierno", "documento", "informe", "actas", "congreso", "jornadas", "seminario",
    "vol", "tomo", "cap", "capitulo", "pp", "pag", "pagina", "paginas",
}


def _primer_token_es_autor_mixto(linea: str) -> bool:
    """Descarta títulos de revista/editorial que empiezan como ``Palabra,``."""
    partes = linea.strip().split(None, 1)
    if not partes:
        return False
    primero = normalizar(partes[0].strip(",;:."))
    return primero not in _NO_APELLIDOS_MIXTA


def _entrada_cerrada(texto: str) -> bool:
    """¿La entrada acumulada parece terminada? (año, cifra o punto final).

    Se usa solo para desambiguar un inicio de entrada en minúsculas/Altas
    mixtas: si el texto anterior quedó colgado a mitad de palabra ("… López",
    "… Ed."), la línea siguiente es continuación aunque parezca "Apellido, Nombre".
    """
    t = texto.rstrip()
    if not t:
        return True
    if t[-1].isdigit():
        return True
    if t[-1] in ")]»”\"'":
        return _entrada_cerrada(t.rstrip(")]»”\"'").rstrip())
    if t[-1] not in ".!?":
        return False
    terminado = t.rstrip(".!?").rstrip()
    if not terminado:
        return False
    palabra = normalizar(terminado.split()[-1]).strip(".,;:()[]")
    if palabra in {"p", "pp"}:
        return True
    abreviaturas = (_ABREVIATURAS_CORTE - {"p", "pp"}) | {
        "pág", "págs", "pag", "pags", "núm", "num", "nº", "no", "dra", "dr",
    }
    return palabra not in abreviaturas and len(palabra) > 1


def _inicia_por_apellido_mayusculas(linea: str) -> bool:
    """Entrada que arranca con APELLIDO EN MAYÚSCULAS (coma, dos puntos o nombre)."""
    if not linea or not linea[0].isalpha():
        return False
    partes = linea.split(None, 1)
    if not partes:
        return False
    token = partes[0].strip(".,:;()[]{}").upper()
    if token in _NO_APELLIDOS:
        return False
    if not _es_palabra_mayusculas(partes[0].strip(".,:;()[]{}")):
        return False
    resto = partes[1] if len(partes) > 1 else ""
    if not resto.strip():
        # "CEIC," o "FACCIUTO," sueltos son fragmentos de una línea partida
        # por el PDF, no una entrada de autor completa.
        return False
    # Un numeral romano es rótulo de sección ("XVI. CONTENIDOS"), salvo que
    # venga seguido de coma o dos puntos: "DIX, Robert" es un apellido, no el
    # ordinal "IX". La coma manda porque es la forma de una entrada.
    if es_numeral_romano(token) and not re.match(r"\s*[,:]", resto):
        return False
    # "BORDA, Guillermo" / "CROVI, Luis Daniel:" / "COMPAGNUCCI del CASO, Rubén"
    if re.match(r"\s*[,:]", resto):
        return True
    if "," in linea[:45] or ":" in linea[:45]:
        return True
    # "RAVINOVICH-BERKMAN Ricardo D. “…”": apellido en mayúsculas + nombre,
    # sin coma; se exige además título entrecomillado o año para no confundir
    # una cabecera en mayúsculas ("VIDEOS DIDÁCTICOS") con una entrada.
    if re.match(r"[A-ZÁÉÍÓÚÑÜ]", resto):
        return bool(_ANIO.search(linea) or re.search(r"[“\"«»]", linea))
    return False


_ROTULOS_OBRA_TITULO = {
    "LEY", "LEYES", "DECRETO", "DECRETOS", "CÓDIGO", "CODIGO", "CÓDIGOS",
    "CODIGOS", "CONSTITUCIÓN", "CONSTITUCION",
}


def _inicia_por_rotulo_obra(linea: str) -> bool:
    partes = linea.split(None, 1)
    if not partes:
        return False
    token = partes[0].strip(".,:;()[]{}")
    # Las obras en mayúsculas ("CÓDIGO CIVIL…") valen tal cual; las leyes
    # suelen venir en Altas mixtas ("Ley 1420", "Ley Lainez").
    return token in _ROTULOS_OBRA or token.upper() in _ROTULOS_OBRA_TITULO


def _parece_entrada_vineta(texto: str) -> bool:
    """¿Una línea con viñeta, dentro de bibliografía, tiene forma de cita?

    La viñeta sola no alcanza: en secciones administrativas también hay
    viñetas ("▪ La eficacia de la metodología aplicada") y la línea de pie
    editorial de una entrada anterior puede empezar con guion ("– Diciembre
    2019. Pp. 112-115"). Una entrada de bibliografía empieza como autor, obra
    o "Apellido, Nombre".
    """
    t = limpiar_invisibles(texto).strip()
    if not t:
        return False
    if _inicia_entrecomillada(t):
        return True
    if _DETECTOR_CITA.match(t) or _DETECTOR_CITA_SIN_COMA.match(t):
        return True
    if _inicia_por_apellido_mayusculas(t) or _inicia_por_rotulo_obra(t):
        return True
    if re.fullmatch(r"[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ'’\.\-]{1,30},", t.strip()):
        # "-MATA," / "-RESTREPO,": autor partido en líneas por el PDF; la
        # viñeta indica entrada nueva, a diferencia de un fragmento "CEIC,"
        # sin viñeta dentro de una cita abierta.
        return True
    return bool(
        _ENTRADA_MIXTA.match(t) and "," in t[:80] and _primer_token_es_autor_mixto(t)
    )


def inicia_entrada_bibliografia(linea: str, previo: str = "") -> bool:
    """¿La línea abre una entrada nueva de bibliografía?

    Regla del documento real: una entrada empieza con APELLIDO EN MAYÚSCULAS o
    con un rótulo de obra en mayúsculas. El patrón viejo ("Apellido, Nombre" en
    Altas mixtas) se conserva, pero solo si la entrada anterior está cerrada:
    así "Olaciregui, TEA…" o "Rubinzal Culzoni, Santa Fe…" no parten una cita.
    """
    t = limpiar_invisibles(linea).strip()
    if not t:
        return False
    # Entrada enumerada por el documento ("1. ABBATE…", "(2) BACHA…"): el
    # prefijo es una señal fuerte y corta la entrada anterior.
    if prefijo_entrada_numerada(t) is not None:
        return True
    # Una entrada abierta que termina en conector continúa en la línea
    # siguiente aunque empiece en mayúscula. Solo la corta un rótulo conocido
    # o un autor con año (ver ``_corta_entrada_abierta``).
    if previo and termina_en_conector(previo) and not _corta_entrada_abierta(t):
        return False
    # Título entrecomillado ("“Mecánica Elemental”, J. G. Roederer (2008)"):
    # es entrada nueva cuando la anterior está cerrada y hay año o coma.
    if _inicia_entrecomillada(t) and _entrada_cerrada(previo):
        return True
    # Continuación de la entrada abierta: editorial, páginas, lugar de
    # edición o un rango. Empieza con mayúscula, pero NO es un autor nuevo.
    if es_continuacion_bibliografia(t):
        return False
    if _inicia_por_rotulo_obra(t) or _inicia_por_apellido_mayusculas(t):
        return True
    if _ENTRADA_MIXTA.match(t) and "," in t[:40] and _primer_token_es_autor_mixto(t):
        # Un año entre paréntesis tras el nombre ("Kandel, Eric (2007)") es
        # señal fuerte: no hace falta que la entrada anterior esté cerrada.
        if _entrada_cerrada(previo) or re.search(r"\(\d{4}[a-z]?\)", t[:70]):
            return True
    return False


def unir_lineas_bibliografia(lineas: list[str]) -> str:
    """Une las líneas de UNA entrada sin cortar palabras ni URLs."""
    texto = ""
    for linea in lineas:
        limpia = linea.strip()
        if not limpia:
            continue
        if not texto:
            texto = limpia
            continue
        previo = texto.rstrip()
        # URL partida por el ancho de la página: se reconstruye sin espacio.
        if re.search(r"https?://\S*$", previo):
            texto = previo + limpia
        # Palabra partida con guion al final de línea: se descarta el guion
        # (pero ".-" es puntuación, no una palabra partida).
        elif previo.endswith("-") and not previo.endswith(".-") and limpia[0].islower():
            texto = previo[:-1] + limpia
        else:
            texto = previo + " " + limpia
    return colapsar(texto)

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
# En minúsculas/Altas mixtas ("Bibliografía:") es la bibliografía del último
# nodo abierto (punto o subpunto).
_BIB_SOLA = re.compile(
    r"^(?:\d+(?:\.\d+)*[\.\)]?\s*)?(?:BIBLIOGRAF[IÍ]A|REFERENCIAS(?:\s+BIBLIOGR[AÁ]FICAS)?|LECTURAS"
    r"|MATERIAL\s+DE\s+LECTURA|FUENTES)\s*:?$"
)
_BIB_GENERAL_TITULOS = {
    "general",
    "de la catedra",
    "del programa",
    "general de la catedra",
}
# Rótulo CALIFICADO: nombra el alcance (unidad / bolilla / módulo) o la
# categoría de la lista (específica, obligatoria, complementaria...). El
# calificador decide el alcance: la lista es de la UNIDAD, no del último punto.
_CALIFICADOR_BIB = (
    r"(?:ESPEC[IÍ]FICAS?|OBLIGATORIAS?|B[AÁ]SICAS?|DE\s+LA\s+C[AÁ]TEDRA"
    r"|COMPLEMENTARIAS?|DE\s+CONSULTA|AMPLIATORIAS?"
    r"|DE\s+LA\s+UNIDAD|DE\s+LA\s+BOLILLA|DEL\s+M[OÓ]DULO|DEL\s+BLOQUE|DEL\s+TEMA)"
)
_BIB_CALIFICADA = re.compile(
    r"^\s*(?:[-–—•*]\s*)?(?:BIBLIOGRAF[IÍ]A|REFERENCIAS(?:\s+BIBLIOGR[AÁ]FICAS)?"
    r"|LECTURAS(?:\s+RECOMENDADAS|\s+OBLIGATORIAS)?|MATERIAL(?:ES)?\s+DE\s+LECTURA)"
    r"\s+" + _CALIFICADOR_BIB + r"\s*:?\s*$",
    re.IGNORECASE,
)


def _categoria_exacta(texto: str) -> str | None:
    """Categoría solo si el texto ES la palabra (sin buscar dentro de una URL)."""
    plano = _PREFIJO_ROTULO_BIB.sub("", normalizar(texto))
    return plano if plano in _CATEGORIAS_LITERALES else None


def _alcance_de_palabra(texto: str) -> str | None:
    """Alcance que declara una palabra que podría confundirse con categoría."""
    plano = normalizar(texto).strip(_BORDE_ROTULO).strip()
    if not _ALCANCE_BIB.fullmatch(plano):
        return None
    palabras = plano.split()
    if "punto" in palabras or "puntos" in palabras:
        return "punto"
    if {"catedra", "catedras", "programa", "asignatura"} & set(palabras):
        return "catedra"
    return "unidad"


def _categoria_generica(rotulo: str) -> str | None:
    """Categoría literal de un rótulo corto, aunque la palabra sea desconocida.

    ``Bibliografía Adicional`` declara ``adicional``; ``AMPLIATORIA`` sola,
    dentro de un bloque, declara ``ampliatoria``. No se traduce ni se interpreta:
    la palabra del documento se conserva tal cual (normalizada). Un marcador de
    alcance (``de la unidad``, ``punto``, ``de la cátedra``) no es categoría.
    """
    limpio = rotulo.strip()
    plano = normalizar(limpio)
    if not plano or _ANIO.search(limpio) or "http" in plano:
        return None
    if any(caracter in limpio for caracter in ",;()[]"):
        return None
    resto = _PREFIJO_CATEGORIA_BIB.sub("", plano).strip()
    prefijado = resto != plano
    if not prefijado:
        # Sin prefijo, solo un rótulo corto en MAYÚSCULAS puede ser categoría:
        # una cita corta en Altas mixtas ("Estructuras de Datos") no lo es.
        if limpio != limpio.upper() or not any(c.isalpha() for c in limpio):
            return None
        if re.fullmatch(r"[IVXLCDM]{1,8}\.?", limpio):
            return None  # numeral romano ("XXIV"): parte de una cita
        if _BIB_SOLA.fullmatch(limpio) or inicia_entrada_bibliografia(limpio):
            return None
        if _ROTULO_SECCION_BIB.fullmatch(limpio):
            return None
        resto = plano
    if not resto:
        return None
    if any(token.upper() in _NO_APELLIDOS for token in resto.split()):
        return None  # "PROGRAMA DE CÁTEDRA" es un encabezado, no una categoría
    if not prefijado:
        letras = [c for c in resto if c.isalpha()]
        if len(letras) < 5 or sum(c in "aeiou" for c in resto) < 2:
            return None  # siglas de editorial ("GG", "VVAA", "CRICYT")
    if _alcance_de_palabra(resto) is not None:
        return None
    resto = _ALCANCE_BIB_SUFIJO.sub("", resto).strip()
    if not resto or _alcance_de_palabra(resto) is not None:
        return None
    if _ROTULO_SECCION_BIB.fullmatch(resto):
        return None
    return resto


def _categoria_literal(texto: str) -> str | None:
    """Palabra de categoría tal como está escrita (normalizada), o None.

    No hay sinónimos: ``ESPECIAL`` no es ``COMPLEMENTARIA``; ``OBLIGATORIA`` no
    es ``ESPECÍFICA``. Si el rótulo no contiene una palabra conocida, se
    conserva igual como categoría literal si la línea tiene forma de rótulo.
    """
    exacta = _categoria_exacta(texto)
    if exacta is not None:
        return exacta
    for token in re.findall(r"[a-z]+", normalizar(texto)):
        if token in _CATEGORIAS_LITERALES:
            return token
    return _categoria_generica(texto)


def categoria_de_rotulo(linea: str) -> str | None:
    """Categoría declarada literalmente por el rótulo (None si no declara)."""
    return _categoria_literal(texto_de_rotulo(linea))


_VINETA_ROTULO = re.compile(
    r"^\s*[-–—•●○◦*➢➤⮚►▶▸■□▪▫·\uf0b7\uf0a7\uf0d8✔✓]+\s*"
)


def texto_de_rotulo(linea: str) -> str:
    """Texto del rótulo tal como está escrito (sin viñeta ni puntuación de borde)."""
    limpio = _VINETA_ROTULO.sub("", colapsar(linea))
    return limpio.strip(_BORDE_ROTULO)


def _es_prefijo_de_categoria(rotulo: str) -> bool:
    """¿El rótulo tiene la forma inequívoca ``Bibliografía <X>``?"""
    return bool(_PREFIJO_CATEGORIA_BIB.match(normalizar(rotulo)))


def _siguiente_parece_continuacion(linea: str) -> bool:
    """¿La línea siguiente es un año / número de página dentro de una cita?"""
    return bool(re.fullmatch(r"\d{1,4}(?:[.,]\d+)*\.?", linea.strip()))


def _contexto_permite_rotulo(previo: str) -> bool:
    """¿La línea anterior deja cerrar una cita antes de un rótulo suelto?

    Una palabra suelta en mayúsculas puede ser un rótulo de categoría o una
    abreviatura de editorial dentro de una cita ("GG", "UNT", "CRICYT"). Solo
    es rótulo si la entrada anterior está cerrada (o si lo anterior es otro
    rótulo de la bibliografía).
    """
    if not previo:
        return True
    if (
        _BIB_SOLA.fullmatch(previo)
        or _BIB_GENERAL.fullmatch(previo)
        or _BIB_CALIFICADA.fullmatch(previo)
        or _BIB_UNIDAD.fullmatch(previo)
        or _ROTULO_SECCION_BIB.fullmatch(previo)
    ):
        return True
    rotulo = texto_de_rotulo(previo)
    if rotulo and len(rotulo.split()) <= 4 and (
        _categoria_exacta(rotulo)
        or _categoria_generica(rotulo)
        or _alcance_de_palabra(rotulo)
    ):
        return True
    return _entrada_cerrada(previo)


def rotulo_de_categoria(
    linea: str, previo: str = "", siguiente: str = ""
) -> tuple[str, str] | None:
    """(categoría literal, rótulo original) si la línea es un sub-rótulo.

    Solo dentro del bloque de bibliografía y solo si la línea ENTERA es corta
    (≤ 4 palabras). Una palabra desconocida se guarda igual: ``ADICIONAL`` y
    ``AMPLIATORIA`` son categorías aunque no estén en el vocabulario conocido.
    Una palabra suelta en mayúsculas solo cuenta si la cita anterior está
    cerrada y la siguiente no es un año: así la abreviatura de una editorial no
    se confunde con categoría.
    """
    rotulo = texto_de_rotulo(linea)
    if not rotulo or len(rotulo.split()) > 4:
        return None
    categoria = _categoria_exacta(rotulo)
    if categoria is None:
        categoria = _categoria_generica(rotulo)
        if categoria is None:
            return None
        if not _es_prefijo_de_categoria(rotulo):
            if not _contexto_permite_rotulo(previo):
                return None
            if _siguiente_parece_continuacion(siguiente):
                return None
    return categoria, rotulo


def es_rotulo_alcance_bibliografia(
    linea: str, previo: str = "", siguiente: str = ""
) -> bool:
    """¿La línea es un rótulo de ALCANCE (no de categoría) dentro de la biblio?

    ``DE LA UNIDAD TEMÁTICA`` o ``Punto 3`` nombran el nivel de la lista. Se
    registran para calcular el alcance, pero no se guardan como categoría. Una
    palabra que aparece dentro de una cita (``Cátedra`` como editorial) no es
    rótulo: la entrada anterior tiene que estar cerrada.
    """
    rotulo = texto_de_rotulo(linea)
    if not rotulo or len(rotulo.split()) > 4:
        return False
    if _ANIO.search(rotulo) or "http" in normalizar(rotulo):
        return False
    if _MARCADOR_PUNTOS.fullmatch(linea) or _DECIMAL.fullmatch(linea):
        return False
    if _alcance_de_palabra(rotulo) is None:
        return False
    if not _contexto_permite_rotulo(previo):
        return False
    return not _siguiente_parece_continuacion(siguiente)


_BIB_NUMERADA_GENERAL = re.compile(
    r"^\s*\d{1,2}[.)]\s*(?:BIBLIOGRAF[IÍ]A|REFERENCIAS(?:\s+BIBLIOGR[AÁ]FICAS)?)\b",
    re.IGNORECASE,
)
_ANEXO_BIB = re.compile(
    r"^\s*(?:ANEXO|AP[EÉ]NDICE)\s+DOCUMENTAL(?:\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{2,30})?"
    r"\s*:?\s*$",
    re.IGNORECASE,
)
_INICIA_FUENTE_ANEXO = re.compile(
    r"^\s*(?:[-–—•●○◦*]\s*)?(?:LEY|LEYES|DEBATE|PROYECTO|EL\s+MANIFIESTO|CEPAL|CONGRESO"
    r"|DOCUMENTO|RES\.?|RESOLUCI[OÓ]N|INFORME|APORTES|DECLARACI[OÓ]N|DECRETO|C[OÓ]DIGO)\b",
    re.IGNORECASE,
)
_BIB_UNIDAD = re.compile(
    r"^\s*(?:•|\-|\*|\d+(?:\.\d+)*[\.\)]?)?\s*(?:BIBLIOGRAF[IÍ]A(?:\s+DE\s+LA\s+UNIDAD|\s+ESPEC[IÍ]FICA"
    r"|\s+DEL\s+M[OÓ]DULO|\s+DE\s+LA\s+BOLILLA|\s+ADICIONAL|\s+COMPLEMENTARIA|\s+OBLIGATORIA"
    r"|\s+B[AÁ]SICA)?|LECTURAS(?:\s+RECOMENDADAS|\s+OBLIGATORIAS)?"
    r"|MATERIAL(?:ES)?\s+DE\s+LECTURA"
    r"|FUENTES\s+(?:DE\s+INFORMACI[OÓ]N|BIBLIOGR[AÁ]FICAS|DOCUMENTALES)"
    r"|REFERENCIAS(?:\s+BIBLIOGR[AÁ]FICAS)?)\s*:?\s*(.*)$",
    re.IGNORECASE,
)


def es_rotulo_bibliografia_unidad(linea: str) -> bool:
    """¿La línea es un rótulo de lista, y no una cita que empieza igual?

    El regex de ``_BIB_UNIDAD`` es deliberadamente amplio (acepta "Bibliografía
    de lectura obligatoria"), pero también haría pasar un renglón de una cita
    que empieza con "Lecturas…". Un rótulo real es corto o empieza con la
    palabra "Bibliografía"; una mención con año, URL o texto largo no lo es.
    """
    if not _BIB_UNIDAD.fullmatch(linea):
        return False
    limpio = colapsar(linea)
    plano = normalizar(limpio)
    if "http" in plano or _ANIO.search(limpio):
        return False
    sin_marca = re.sub(r"^\s*\d+[\.\)]\s+", "", limpio)
    if sin_marca != limpio:
        # "2. Fuentes de información, necesidad…" es un punto de contenidos,
        # no el rótulo "FUENTES DE INFORMACIÓN" de una bibliografía.
        primera_marca = normalizar(sin_marca).split()[0] if normalizar(sin_marca).split() else ""
        if primera_marca not in ("bibliografia", "referencias"):
            return False
    primera = plano.split()[0] if plano.split() else ""
    if primera == "bibliografia":
        return len(limpio) <= 200
    if len(limpio) > 70:
        return False
    return not _DETECTOR_CITA.search(limpio)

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
    r"([A-ZÁÉÍÓÚÑÜ][a-záéíóúñüA-ZÁÉÍÓÚÑÜ\-\s'’´]{1,35}),\s*"
    r"([A-ZÁÉÍÓÚÑÜ][a-záéíóúñü\.\s]{0,25}?)(?:\s*[\(\[]\s*(\d{4}[a-z]?)\s*[\)\]]"
    r"|\s*[\.,;]\s*(\d{4}[a-z]?)\b|\s*[\:\.\-—]\s*[\"«“]?[A-ZÁÉÍÓÚÑÜ])",
    re.IGNORECASE,
)
# Entrada sin coma: "WASHINGTON URANGA(2015). …". El apellido va en
# mayúsculas sostenidas; la forma con coma ya la cubre ``_DETECTOR_CITA``.
_DETECTOR_CITA_SIN_COMA = re.compile(
    r"^\s*(?:[\-•*]\s*)?([A-ZÁÉÍÓÚÑÜ]{2,}"
    r"(?:\s+[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]*){0,4})"
    r"\s*[\(\[]\s*(\d{4}[a-z]?)\s*[\)\]]"
)


def es_autor_sin_coma(linea: str) -> bool:
    """¿La línea es ``APELLIDO(S) (año)``, sin coma entre autor y año?"""
    m = _DETECTOR_CITA_SIN_COMA.match(linea)
    if not m:
        return False
    primera = m.group(1).split()[0]
    return primera.upper() not in _NO_APELLIDOS


_RANGO_PAGINAS = re.compile(
    r"\b(?:pp?\.|p[aá]gs?\.|p[aá]ginas?)\s*(\d{1,4})\s*(?:[\-–—a]\s*(\d{1,4}))?\b", re.IGNORECASE
)
# Prefijo de referencia al comienzo de una ENTRADA de bibliografía ("2.1.",
# "6.2. y 6.3.", "4.1."): es el número del punto al que pertenece la cita, no
# parte de la cita. Se descarta antes de leerla.
_PREFIJO_REF_BIB = re.compile(
    r"^\s*(?P<codes>\d{1,2}(?:\.\d{1,2}){0,3}\.?"
    r"(?:\s*(?:,|;|y|e|/|&|–|—|-)\s*\d{1,2}(?:\.\d{1,2}){0,3}\.?)*)"
    r"\s+(?P<resto>\S.*)$"
)
# Línea de continuación de una entrada de bibliografía. Aunque empiece con
# mayúscula, pertenece a la entrada abierta: editorial, páginas, colección,
# lugar de edición o un número (rango de páginas partido por el ancho).
_CONTINUACION_BIB = re.compile(
    r"^\s*(?:Editorial\b|Editora\b|Ediciones\b|Editores\b|Ed\.|Eds?\.|Pp?\.|P[áa]g\.|P[áa]gs?\.|Cap\.|Vol\."
    r"|(?:[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\.\-]+\s+){0,2}(?:Editorial|Editora|Ediciones|Editores)\b"
    r"|Revista\b|Rev\.|Papeles\b|CEIC\b|Cuadernos?\b|Anales\b|Colecci[oó]n\b|Serie\b"
    r"|Madrid\b|Buenos\s+Aires\b|Bs\.\s*As\.|M[ée]xico\b|Barcelona\b|C\.A\.B\.A\b"
    r"|Argentina\b|En\s+[A-ZÁÉÍÓÚÑ]|[-–—]|\d)"
)
# Pie editorial sin listas de lugares: "España: McGraw-Hill", "Buenos Aires:
# Paidós", "Ed. Paidós: ...". Una palabra (1 a 3) capitalizada seguida de dos
# puntos y texto es continuación de la entrada abierta.
_PIE_EDITORIAL = re.compile(
    r"^\s*(?:[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\.\-]{0,24}\s+){0,2}"
    r"[A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\.\-]{0,24}:\s+\S"
)
# Un título de sección en MAYÚSCULAS no abre punto. El documento numera sus
# secciones con el mismo esquema que los puntos, así que la forma de la línea
# (todo mayúsculas) es la única señal disponible.
_SECCION_NOMBRADA = re.compile(
    r"^\s*(?:OBJETIVOS?|CONTENIDOS?|BIBLIOGRAF[IÍ]A|REFERENCIAS|FUNDAMENTACI[OÓ]N"
    r"|ORGANIZACI[OÓ]N|SECUENCIA|INSERCI[OÓ]N|ARTICULACI[OÓ]N|ESTRATEGIA|SISTEMA"
    r"|CRONOGRAMA|METODOLOG[IÍ]A|EVALUACI[OÓ]N|R[EÉ]GIMEN|PROP[OÓ]SITOS|MODALIDAD"
    r"|INTRODUCCI[OÓ]N|PRESENTACI[OÓ]N|CONCLUSIONES?|ANEXOS?|AP[EÉ]NDICE"
    r"|ASIGNACI[OÓ]N\s+DE\s+TAREAS)\b",
    re.IGNORECASE,
)


def es_encabezado_seccion(texto: str) -> bool:
    """¿El texto (ya sin código) es un encabezado de sección, no un punto?

    Un encabezado en MAYÚSCULAS que nombra una sección del documento (no un
    título temático en mayúsculas como "NORMAS CONTABLES") no abre punto.
    """
    t = texto.strip().rstrip(".:; ")
    if not t:
        return False
    letras = [c for c in t if c.isalpha()]
    mayusculas = len(letras) >= 3 and all(c.isupper() for c in letras)
    if mayusculas:
        return bool(_SECCION_NOMBRADA.match(t))
    # En minúsculas solo un rótulo explícito ("Contenidos:") es encabezado.
    return t.endswith(":") and bool(_SECCION_NOMBRADA.match(t))


def es_bloque_objetivos(texto: str) -> bool:
    """¿La línea (con o sin código) abre el bloque de objetivos?"""
    t = texto.strip()
    m = _PREFIJO_REF_BIB.match(t)
    if m:
        t = m.group("resto")
    return bool(_OBJETIVOS.fullmatch(t))


def _partes_entrada_numerada(linea: str) -> tuple[list[str], str] | None:
    """Separa el número con que el documento enumera una entrada de bibliografía.

    Devuelve ``(codigos, resto)`` solo cuando el resto es una cita
    (``APELLIDO, N. (año)``): así "2.1. Samaja, J. (2004)…" es una cita
    numerada y "2.1. El proceso de la investigación…" es un punto.
    """
    m = _PREFIJO_REF_BIB.match(linea)
    if not m:
        return None
    resto = m.group("resto").strip()
    # Una entrada enumerada por el documento lleva el año entre paréntesis:
    # "2.1. Samaja, J. (2004)…". Un "2007." suelto (año de edición sin
    # paréntesis) es otra convención de cita y no se parte por el número.
    if not es_entrada_numerada(linea):
        return None
    codigos = re.findall(r"\d{1,2}(?:\.\d{1,2}){0,3}", m.group("codes"))
    if not codigos:
        return None
    return codigos, resto


def separar_prefijo_bibliografia(linea: str) -> tuple[list[str], str] | None:
    """Compatibilidad: misma detección que ``_partes_entrada_numerada``."""
    return _partes_entrada_numerada(linea)


def numero_de_entrada(linea: str) -> tuple[str | None, str]:
    """Número con el que el documento enumera la entrada, y su texto."""
    referencia = separar_prefijo_bibliografia(linea)
    if referencia is None:
        return None, linea
    codigos, resto = referencia
    return " y ".join(codigos), resto


def _es_rotulo_de_lista(linea: str) -> bool:
    """¿La línea es un rótulo de lista o de sección (no un pie editorial)?"""
    return bool(
        _BIB_UNIDAD.fullmatch(linea)
        or _BIB_GENERAL.fullmatch(linea)
        or _BIB_SOLA.fullmatch(linea)
        or _CONTENIDOS.fullmatch(linea)
        or _CONTENIDOS_TEMATICOS.fullmatch(linea)
        or es_bloque_objetivos(linea)
    )


def es_continuacion_bibliografia(linea: str) -> bool:
    """¿La línea continúa la entrada abierta aunque empiece en mayúscula?

    Además de la lista de editoriales/lugares, cualquier pie editorial
    ``Palabra:`` (``España:``, ``Buenos Aires:``, ``Ed. Paidós:``) continúa la
    entrada. La excepción son un autor nuevo y un rótulo de lista conocido.
    """
    t = linea.strip()
    if not t:
        return False
    if _CONTINUACION_BIB.match(t):
        return True
    if not _PIE_EDITORIAL.match(t):
        return False
    if _PARECE_ENTRADA.match(t) or _DETECTOR_CITA.match(t) or _ENTRADA_MIXTA.match(t):
        return False
    return not _es_rotulo_de_lista(t)


# Conectores que dejan una entrada abierta. El PDF corta la línea después de
# cualquiera de ellos y la continuación empieza en mayúscula ("…Argentina:" /
# "Editorial Universitaria…"; "…la geografía y" / "otras disciplinas…").
_CONECTORES_ENTRADA = {
    "a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "lo", "los",
    "o", "para", "por", "que", "u", "un", "una", "y",
}
_COMILLAS_ABIERTAS = "“\"«‘(["


def termina_en_conector(texto: str) -> bool:
    """¿La entrada queda colgada de un conector, dos puntos o comilla abierta?

    Es la señal de corte por ancho de página: la línea siguiente pertenece a
    la misma entrada, aunque el PDF la empiece en mayúscula.
    """
    t = (texto or "").rstrip()
    if not t:
        return False
    if t[-1] in ":,;":
        return True
    if t[-1] in _COMILLAS_ABIERTAS:
        return True
    ultima = t.split()[-1].lower().strip(".,;:()[]{}'\"»”")
    return ultima in _CONECTORES_ENTRADA


def continua_cita_abierta(abierta: str, linea: str) -> bool:
    """¿La línea siguiente continúa la cita abierta (inline o bibliografía)?"""
    if not linea.strip():
        return False
    # Un rótulo, una viñeta o un autor con año abren otra entrada: cortan.
    if _corta_entrada_abierta(linea):
        return False
    if es_continuacion_bibliografia(linea):
        return True
    if termina_en_conector(abierta):
        return True
    limpia = linea.lstrip()
    # Oración partida por el ancho del PDF: sigue en minúscula.
    if limpia[:1].islower():
        return True
    # Fragmento de una palabra o dos ("Veintiuno", "en:", una URL suelta).
    if len(limpia.split()) <= 2 and not _ANIO.search(limpia):
        return True
    # La entrada abierta no cerró con puntuación: la línea siguiente la sigue
    # ("…COMUNICACIÓN PARA LA INCIDENCIA" / "POLÍTICA. Propuesta de matriz…").
    return not _cita_cerrada(abierta)


def _cita_cerrada(texto: str) -> bool:
    """¿La cita acumulada termina con un cierre tipográfico o un año?"""
    t = (texto or "").rstrip()
    if not t:
        return True
    if t[-1] in ".!?…;:)]}»”\"'":
        return True
    return bool(re.search(r"\b(?:18|19|20)\d{2}[a-z]?\b\s*$", t))


def _vineta_continua_wrap(acumulador, linea: str) -> bool:
    """¿La línea es el resto de un ítem con viñeta partido por el ancho del PDF?"""
    es_vineta = getattr(acumulador, "vineta", False)
    if not es_vineta and not acumulador.partes:
        return False
    if not es_vineta and not _VINETA_BIB.match(acumulador.partes[0].strip()):
        return False
    t = linea.strip()
    if not t or _VINETA_BIB.match(t) or _es_item(t):
        return False
    return len(t.split()) <= 6


def _inicia_autor_con_anio(linea: str) -> bool:
    """¿La línea arranca como una entrada de autor con año ("APELLIDO, N. (2019)")?"""
    t = linea.strip().lstrip("-–—•*· ").strip()
    if not t or not (_ANIO_PARENTESIS.search(t[:120]) or _ANIO.search(t[:120])):
        return False
    return bool(
        _inicia_por_apellido_mayusculas(t)
        or _ENTRADA_MIXTA.match(t)
        or _PARECE_ENTRADA.match(t)
    )


def _corta_entrada_abierta(linea: str) -> bool:
    """Señal fuerte de entrada nueva o rótulo: corta aunque la anterior cuelgue."""
    t = linea.strip()
    if not t:
        return False
    if _VINETA_BIB.match(t) or _VINETA_LINEA.match(t):
        return True
    if es_rotulo_administrativo(t) or _es_rotulo_de_lista(t):
        return True
    if _ROTULO_SECCION_BIB.fullmatch(t) or _BIB_SOLA.fullmatch(t):
        return True
    if _BIB_GENERAL.fullmatch(t) or _BIB_UNIDAD.fullmatch(t) or _BIB_CALIFICADA.fullmatch(t):
        return True
    if es_bloque_objetivos(t) or es_encabezado_seccion(t):
        return True
    return _inicia_autor_con_anio(t)


def es_entrada_numerada(linea: str) -> bool:
    """¿La línea es una cita enumerada por el documento ("3.5. Batthyanyk…")?"""
    m = _PREFIJO_REF_BIB.match(linea)
    if not m or "." not in m.group("codes"):
        return False
    return bool(_ANIO_PARENTESIS.search(m.group("resto")[:160]))


def es_rotulo_administrativo(linea: str) -> bool:
    """Encabezado de sección en mayúsculas: no es cita ni entrada."""
    t = linea.strip().rstrip(".:; ")
    if not t:
        return False
    letras = [c for c in t if c.isalpha()]
    mayusculas = len(letras) >= 3 and all(c.isupper() for c in letras)
    if not mayusculas:
        return False
    return linea.rstrip().endswith(":") or bool(_SECCION_NOMBRADA.match(t))


def _texto_sin_codigo(linea: str) -> str:
    """Texto de la línea sin un código numérico inicial, aunque no haya espacio
    ("1.2OBJETIVOS…" o "1-3- OBJETIVOS…" son líneas partidas por el PDF)."""
    return re.sub(
        r"^\s*(?:\d{1,2}(?:\.\d{1,2}){0,3}\s*[\.\)\-–—:]*\s*)+", "", linea
    )


def _codigo_y_resto(linea: str) -> tuple[str, str] | None:
    """Código numérico al comienzo de una línea y el texto que sigue."""
    decimal = _DECIMAL.fullmatch(linea)
    if decimal:
        return decimal.group(1), decimal.group(2)
    ordinal = _ORDINAL.fullmatch(linea)
    if ordinal:
        token = ordinal.group(1) or ordinal.group(2) or ""
        return token, ordinal.group(3)
    return None


def _es_seccion_fuera_de_unidad(codigo: str, unidad) -> bool:
    """¿El código pertenece a otra unidad (o al documento), no a la unidad en curso?"""
    if unidad is None:
        return False
    mayor = codigo.split(".")[0]
    return mayor.isdigit() and int(mayor) != unidad.numero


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
    titulo_largo: bool = False


@dataclass
class Unidad:
    numero: int
    titulo: str
    etiqueta: str
    pagina: int
    implicita: bool = False
    puntos: list[Punto] = field(default_factory=list)
    cuerpo: str = ""
    # Nombre real del contenedor en el documento: "unidad" | "bolilla" | "eje"...
    tipo_contenedor: str = "unidad"
    titulo_largo: bool = False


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
    # Nodo exacto al que pertenece la cita (punto, subpunto, bolilla, eje...).
    alcance_nodo: dict = field(default_factory=lambda: {"tipo": "general", "codigo": None})
    # Categoría literal declarada por el rótulo: "general" | "especial" |
    # "especifica" | "complementaria" | "obligatoria" | "basica" (singular o
    # plural tal como se escribió), o None si no hay palabra de categoría.
    categoria: str | None = None
    # "literal" si la categoría sale de un rótulo del documento; None si no.
    categoria_origen: str | None = None
    # Texto original del rótulo que declaró la categoría ("GENERAL",
    # "ESPECIAL"...). Es la evidencia, no una interpretación.
    rotulo: str | None = None
    # Alcance por posición/contenido: "punto" | "subpunto" | "unidad" |
    # "catedra" | "desconocido"; y su origen: "posicion" | "rotulo" | None.
    alcance_origen: str | None = None
    # Señal informativa del reconciliador. NO es asignación: el punto real sale
    # de los marcadores explícitos de la bibliografía.
    punto_sugerido: str | None = None
    afinidad: float = 0.0
    global_ref: bool = False
    confianza: str = "alta"
    # Número con el que el documento enumera la entrada ("2.1", "6.2 y 6.3").
    # Es información del documento: se conserva, no se descarta.
    numero_entrada: str | None = None
    # Contexto interno para calcular el alcance después de parsear. No se
    # serializa: solo viaja con la cita durante el armado.
    _linea: int = 0
    _bloque: int | None = None
    _bloque_linea: int | None = None
    _bloque_texto: str = ""
    _bloque_general: bool = False
    _marcador: list[str] = field(default_factory=list)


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


# Un título es un PÁRRAFO COMPLETO: no se recorta por cantidad de caracteres.
# Este tope es una válvula de escape para documentos patológicos (un ítem de
# miles de caracteres sin un solo punto), no un límite de trabajo normal.
# Si se desborda, el resto va a contenido y se marca `titulo_largo`.
MAX_TITULO = 2000

_CONECTORES_FINALES = {
    "a", "al", "ante", "bajo", "con", "contra", "de", "del", "desde", "donde",
    "durante", "e", "el", "en", "entre", "hacia", "hasta", "la", "las", "los", "ni",
    "o", "para", "por", "que", "segun", "sin", "sobre", "su", "sus", "tras", "u", "un",
    "una", "uno", "y", "como", "cual", "cuales",
}

_ABRE_CONTINUACION = ",;:)]}»”’-–—/"

# Tokens que terminan en punto sin cerrar oración: no sirven como corte.
_ABREVIATURAS_CORTE = {
    "art", "arts", "av", "cap", "cfr", "cit", "dr", "dra", "ed", "ej", "etc",
    "inc", "ing", "lic", "loc", "n", "num", "op", "p", "pp", "sr", "sra",
    "tit", "vol", "edit", "editorial", "comp", "trad", "coord", "dir",
}


def _letras(texto: str) -> list[str]:
    return [c for c in texto if c.isalpha()]


def _es_mayusculas(texto: str) -> bool:
    letras = _letras(texto)
    return bool(letras) and sum(c.isupper() for c in letras) / len(letras) > 0.8


def _ultimo_punto_seguido(texto: str, limite: int) -> int:
    """Índice del último punto seguido (`.`/`.-`) dentro del límite, o -1.

    Ignora puntos de abreviaturas ("art. 1") y de cifras ("11.357").
    """
    corte = -1
    for m in re.finditer(r"\.(?=\s|$|-)", texto[: limite + 1]):
        i = m.start()
        previo = texto[:i].split()
        if previo:
            token = normalizar(previo[-1]).strip(".,;:()")
            if token in _ABREVIATURAS_CORTE or len(token) <= 1:
                continue
        corte = i
    return corte


def _recorte_titulo(texto: str, limite: int = MAX_TITULO) -> tuple[str, str]:
    """Devuelve (título, resto) sin cortar palabras ni dejar colgada una preposición."""
    if len(texto) <= limite:
        return texto, ""
    # 1) Último punto seguido dentro del límite (la unidad natural del párrafo).
    corte = _ultimo_punto_seguido(texto, limite)
    # 2) Si no hay, el último espacio: nunca a mitad de palabra.
    if corte <= 0:
        corte = texto.rfind(" ", 0, limite)
    if corte <= 0:
        corte = texto.find(" ", limite)
    if corte <= 0:
        # Un único token más largo que el tope: no hay corte seguro, se deja
        # entero (la válvula de escape nunca parte una palabra).
        return texto, ""
    cabeza = texto[:corte].rstrip(_PUNTUACION_FINAL)
    cola = texto[corte:].lstrip(" " + _PUNTUACION_FINAL)
    # No cerrar el título en "de" / "la" / "y": se retrocede una palabra.
    while len(cabeza) > limite // 2 and cabeza.split():
        if normalizar(cabeza.split()[-1]) not in _CONECTORES_FINALES:
            break
        cabeza = cabeza.rsplit(" ", 1)[0].rstrip(_PUNTUACION_FINAL)
    if not cabeza:
        return texto, ""
    return cabeza, cola


def _palabra_compuesta_continua(token: str) -> bool:
    """``Teórico-`` continúa una oración; ``1.-`` es un marcador de ítem."""
    if not token or not token[0].isalpha() or not token.endswith(("-", "–", "—")):
        return False
    letras = [c for c in token if c.isalpha()]
    return len(letras) >= 3


def continua_titulo(acumulado: str, linea: str) -> bool:
    """¿La línea sigue el párrafo-título abierto?

    Solo se une lo que continúa una oración o comparte el estilo tipográfico:
    línea que empieza en minúscula, signo de continuación, o bloque en
    mayúsculas seguido de otro bloque en mayúsculas. Una oración nueva en
    mayúscula abre otro ítem.
    """
    t = linea.strip()
    if not t:
        return False
    if t[0].islower() or t[0] in _ABRE_CONTINUACION:
        return True
    previo = acumulado.rstrip()
    if not previo:
        return True
    if previo[-1] in ",;:—–-":
        return True
    primera = t.split()[0]
    if _palabra_compuesta_continua(primera):
        return True
    ultima = normalizar(previo.split()[-1]) if previo.split() else ""
    if ultima in _CONECTORES_FINALES:
        return True
    return _es_mayusculas(previo) and _es_mayusculas(t)


def es_titulo_general(linea: str) -> bool:
    """Calificador suelto de bibliografía general: GENERAL, DE LA CÁTEDRA..."""
    return normalizar(linea).strip(" .:") in _BIB_GENERAL_TITULOS


def es_encabezado_unidad(linea: str, familia_letras: bool) -> bool:
    """¿La línea abre una unidad? (mismo criterio que el FSM, sin side effects)."""
    m = _MACRO.fullmatch(linea)
    if m:
        nombre = m.group("nombre")
        titulo = limpiar_titulo(m.group(3))
        if not es_contenedor_debil(nombre) or (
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
    texto = limpiar_invisibles(texto)
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    texto = re.sub(r"(?<=[a-záéíóúñA-ZÁÉÍÓÚÑ])@(?=[a-záéíóúñA-ZÁÉÍÓÚÑ])", "a", texto)
    texto = re.sub(r"(?<=[a-záéíóúñA-ZÁÉÍÓÚÑ])0(?=[a-záéíóúñA-ZÁÉÍÓÚÑ])", "o", texto)
    return texto.split("\n")


# --------------------------------------------------------------------------- #
# Folio de la página
# --------------------------------------------------------------------------- #
#
# El PDF imprime el número de página como una línea suelta, arriba o abajo del
# texto. Si esa línea entra al parseo, se convierte en el título de un punto
# ("10") o se pega al final de una cita. El folio no es contenido: se descarta
# como línea, nunca como texto. El criterio es conservador: el número tiene que
# coincidir con la página (o con el número impreso detectado) y estar en el
# borde de su página; un número suelto en el cuerpo es un ítem numerado. En una
# entrada de bibliografía que cruza la página se conserva si cae en el medio
# (puede ser la página de la obra citada), pero nunca en el borde de la cita.

_SOLO_NUMERO = re.compile(r"^\s*(\d{1,3})\s*$")
# Cuántas líneas de cada extremo cuentan como borde (encabezado / pie).
_BORDE_FOLIO = 3


def _indices_por_pagina(lineas: list[tuple[int, str]]) -> dict[int, list[int]]:
    """Posiciones de ``lineas`` agrupadas por página, en orden."""
    indices: dict[int, list[int]] = {}
    for idx, (pagina, _) in enumerate(lineas):
        indices.setdefault(pagina, []).append(idx)
    return indices


def _desplazamiento_de_folio(lineas: list[tuple[int, str]]) -> int:
    """Desfase entre la página del PDF y el número impreso del folio.

    Muchos PDF agregan tapas sin numerar: la página 1 del archivo puede traer
    impreso un "3". El desfase se detecta solo con números solos del borde de
    la página y se acepta únicamente si lo sostienen varias páginas; un número
    suelto en el cuerpo (un ítem de una lista) no reescribe la numeración.
    """
    por_pagina = _indices_por_pagina(lineas)
    paginas_por_desfase: dict[int, set[int]] = {}
    for pagina, indices in por_pagina.items():
        for idx in indices[:_BORDE_FOLIO] + indices[-_BORDE_FOLIO:]:
            m = _SOLO_NUMERO.match(lineas[idx][1])
            if m:
                desfase = int(m.group(1)) - pagina
                paginas_por_desfase.setdefault(desfase, set()).add(pagina)
    if not paginas_por_desfase:
        return 0
    desfase, paginas = max(
        paginas_por_desfase.items(), key=lambda par: len(par[1])
    )
    minimo = max(3, round(len(por_pagina) * 0.6))
    return desfase if len(paginas) >= minimo else 0


def _es_folio(lineas: list[tuple[int, str]], idx: int, desfase: int) -> bool:
    """¿La línea es solo el número de página (folio)?

    No lo es si viene precedida por un marcador de punto (el número pertenece
    a la numeración del ítem) ni si la siguiente línea abre con dos puntos.
    """
    pagina, texto = lineas[idx]
    m = _SOLO_NUMERO.match(texto)
    if not m:
        return False
    if abs(int(m.group(1)) - (pagina + desfase)) > 1:
        return False
    previa = lineas[idx - 1][1].strip() if idx else ""
    siguiente = lineas[idx + 1][1].strip() if idx + 1 < len(lineas) else ""
    if previa and (
        _MARCADOR_PUNTOS.fullmatch(previa) or _NUMERAL_SUELTO.fullmatch(previa)
    ):
        return False
    # Dos números solos seguidos son un número partido por la extracción
    # ("2", "0", "2 6"): dígitos de un año, no el folio.
    return not (
        siguiente.startswith(":")
        or _SOLO_NUMERO.match(previa)
        or _SOLO_NUMERO.match(siguiente)
    )


def _indices_de_folio(lineas: list[tuple[int, str]], desfase: int) -> set[int]:
    """Posiciones de las líneas que son solo el folio de su página.

    El folio no es contenido: no puede abrir un punto ni entrar en una cita.
    El texto que lo sigue no se pierde: al no abrir un título, se une al ítem
    anterior o cae en el cuerpo de la unidad como cualquier continuación.
    """
    if not lineas:
        return set()
    bordes: set[int] = set()
    for indices in _indices_por_pagina(lineas).values():
        bordes.update(indices[:_BORDE_FOLIO])
        bordes.update(indices[-_BORDE_FOLIO:])
    return {
        idx for idx in bordes if _es_folio(lineas, idx, desfase)
    }


def _separar_temas(texto: str) -> list[str]:
    partes = [p.strip().rstrip(".;:") for p in _SEPARADOR_TEMAS.split(texto)]
    return [p for p in partes if len(p) >= 3]


# --------------------------------------------------------------------------- #
# Metadatos de la cátedra (portada)
# --------------------------------------------------------------------------- #
#
# Todo sale de lo ESCRITO en las primeras páginas.  Si un dato no figura, el
# campo queda en None: nunca se completa por el estilo del documento ni por la
# fecha del archivo.  La vigencia solo se declara si el texto la declara.

PAGINAS_METADATOS = 3

_TITULO_INTERNO = re.compile(
    r"^\s*(?:programa\s+(?:de\s+estudio|de\s+examen|anal[ií]tico"
    r"|de\s+la\s+asignatura|de\s+la\s+materia)"
    r"|planificaci[oó]n\s+de\s+la\s+(?:asignatura|materia))\b",
    re.IGNORECASE,
)
_CORTE_TITULO = re.compile(
    r"^\s*(?:profesor(?:es)?|auxiliar(?:es)?|adscript(?:o|a|os|as)?"
    r"|jefe\s+de|introducci[oó]n|objetivos?"
    r"|contenidos?|bibliograf|fundamentaci|metodolog|evaluaci|r[eé]gimen"
    r"|carga\s+horaria|horario|equipo|a[nñ]o)\b",
    re.IGNORECASE,
)


def _extraer_titulo_interno(
    lineas: list[str], portada: list[str], texto: str
) -> str | None:
    """Título tal como está escrito en la portada, sin inventar ni corregir."""
    del portada, texto  # la búsqueda se hace sobre las líneas de portada
    for indice, linea in enumerate(lineas):
        if not _TITULO_INTERNO.match(linea):
            continue
        partes = [linea.strip()]
        for siguiente in lineas[indice + 1 : indice + 4]:
            if _CORTE_TITULO.match(siguiente):
                break
            partes.append(siguiente.strip())
        titulo = partes[0]
        for parte in partes[1:]:
            if titulo.endswith("-"):
                titulo = titulo.rstrip("-").rstrip() + " - " + parte
            else:
                titulo = titulo + " " + parte
        return colapsar(titulo)
    return None

ROLES_EQUIPO = (
    "titular",
    "adjunto",
    "jefe_trabajos_practicos",
    "ayudante",
    "adscripto",
    "auxiliar_docente",
    "director",
    "codirector",
)

# Valores que no son un dato: "sin especificar" no es una universidad.
_SIN_DATO = {
    "sin especificar", "no especifica", "no informado", "sin informar", "s/d",
    "sd", "n/a", "na", "ninguno", "ninguna", "sin datos", "no consigna",
}

# Palabras que cierran el nombre de una entidad (Universidad / Facultad).
_STOP_ENTIDAD = {
    "facultad", "departamento", "carrera", "programa", "plan", "asignatura",
    "materia", "equipo", "docente", "docentes", "introduccion", "presentacion",
    "objetivos", "fundamentacion", "metodologia", "evaluacion", "contenidos",
    "secretaria", "universidad", "republica", "codigo", "resuelve", "resolucion",
    "dispone", "visto", "considerando", "ano", "anio", "horario", "horarios",
    "carga", "credito", "regimen", "despliegue", "modalidad", "modo", "en", "el",
    "los", "las", "esta", "este", "para", "por", "con", "se", "si", "asi", "todo",
    "todos", "sus", "que", "area", "nivel", "tipo", "dr", "dra", "lic", "ing",
    "mg", "ab", "prof", "profesor", "profesora", "esp", "arq",
    # Rótulos que siguen al nombre en una portada: no son parte de la entidad.
    "titular", "titulares", "adjunto", "adjunta", "adjuntos", "adjuntas",
    "jefe", "jefa", "auxiliar", "auxiliares", "adscripto", "adscripta",
    "adscriptos", "adscriptas", "catedra", "escuela", "instituto", "colegio",
}
_CONECTORES_ENTIDAD = {"de", "del", "la", "las", "los", "y", "e", "el"}

_UNIVERSIDAD = re.compile(
    r"(?i)\b(universidad\s+(?:nacional|cat[óo]lica|tecnol[óo]gica)\s+de(?:l)?\s+"
    r"[^\n,;.:()–—|]{2,80})"
)
_FACULTAD = re.compile(r"(?i)\b(facultad\s+de\s+[^\n,;.:()–—|]{2,80})")

# Acrónimo institucional escrito en la portada: se devuelve tal cual, nunca se
# expande.  Solo se usa cuando no figura el nombre completo.
_ACRONIMO = re.compile(r"(?<![\wÁÉÍÓÚÑ])([A-ZÁÉÍÓÚÑ]{3,10})(?![\wÁÉÍÓÚÑ])")
_VOCALES = set("AEIOUÁÉÍÓÚ")
_CONTEXTO_INSTITUCIONAL = re.compile(
    r"(?i)universidad|facultad|instituto|escuela|departamento|consejo"
    r"|institucional|secretar|rectorado|decano"
)

_DEPARTAMENTO = re.compile(r"(?i)^departamento\s*:?\s*(?:de\s+)?(.+)$")
_CARRERA = re.compile(r"(?i)^carreras?(?:\s*/\s*plan)?\s*:\s*(.*)$")
_CARRERA_DE = re.compile(r"(?i)^carrera\s+de\s+(.+)$")
_CARRERA_PROSA = re.compile(r"\bcarrera\s+de\s+([A-ZÁÉÍÓÚÑ][^,;.]{2,60})")
_CARRERA_MAYUS = re.compile(r"\bcarrera\s+([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ\s]{3,50})")
_CARRERA_LINEA = re.compile(r"(?i)^(?:licenciatura|tecnicatura|profesorado)\s+en\s+.+$")
_PLAN = re.compile(r"(?i)^plan(?:\s+de\s+estudios?)?\s*:?\s*(.+)$")
_PLAN_ANIO = re.compile(r"\b((?:19|20)\d{2})\b")

_ASIGNATURA = re.compile(
    r"(?i)^(?:nombre\s+de\s+la\s+(?:asignatura|actividad\s+curricular)"
    r"|asignatura)\b\s*:?\s*(.*)$"
)
_MATERIA = re.compile(r"(?i)^materia\b(?:\s+y\s+cuatr\.?)?\s*:\s*(.*)$")
_ASIGNATURA_PROSA = re.compile(
    r"(?i)\basignatura\b\s*(?::\s*[“\"']?|[“\"'])\s*"
    r"([A-ZÁÉÍÓÚÑ][^,;.(]{2,60})"
)
_ASIGNATURA_ENTRE_COMILLAS = re.compile(
    r"(?i)\basignatura\s+(?:de\s+)?[“\"']([^”\"']{2,70})[”\"']"
)
_PROGRAMA_ASIGNATURA = re.compile(
    r"(?i)^programa\s+de\s+estudio(?:\s+y\s+(?:de\s+)?examen(?:\s+final)?)?\s+de\s+(.+)$"
)
_PROGRAMA_DE = re.compile(r"(?i)^programa\s+de\s+(?!estudio)(.+)$")
_PROGRAMA_SOLO = re.compile(r"(?i)^programa\s+de\s*:?\s*$")
_DE_LA_ASIGNATURA = re.compile(r"(?i)^de\s+la\s+asignatura\s*:?\s*$")

# Un rótulo solo no es el nombre de la materia ("CÁTEDRA", "PROGRAMA"...).
_ETIQUETAS_ASIGNATURA = {
    "catedra", "materia", "asignatura", "programa", "area", "orientacion",
    "departamento", "carrera", "plan",
}
# Rótulos que, después del nombre, abren el bloque administrativo de la portada.
_ROTULO_ASIGNATURA = re.compile(
    r"(?i)\s+(?=(?:profesor(?:a|es)?|titular(?:es)?|adjunt[oa]s?"
    r"|jefe|jefa|auxiliar(?:es)?|adscript[oa]s?|a[ñn]o|plan|c[áa]tedra"
    r"|materia|asignatura)\b)"
)
_ORDINAL_CUATRIMESTRE = re.compile(
    r"(?i)\s+-\s+(?=(?:\d|[ivx]{1,4}\b|primer|segundo|tercer|cuarto|quinto"
    r"|sexto|s[ée]ptimo|octavo|noveno|d[ée]cimo)\b)"
)

# Fallback del título: una línea corta de portada que no es encabezado ni rótulo.
_ENCABEZADO_INSTITUCIONAL = re.compile(
    r"(?i)\b(?:universidad|facultad|escuela|instituto|departamento|colegio"
    r"|rectorado|decano|consejo|secretar[íi]a)\b"
)
_SECCION_PORTADA = re.compile(
    r"(?i)^(?:fundamentaci[óo]n|objetiv|contenid|bibliograf|metodolog|evaluaci"
    r"|programa|planificaci|r[ée]gimen|carga|horario|equipo|a[ñn]o|plan\b"
    r"|modalidad|orientaci[óo]n|[áa]rea|correlativ|presentaci[óo]n"
    r"|introducci[óo]n|unidad)"
)

_CATEDRA = re.compile(
    r"(?i)\bc[áa]tedra\s*(?:n[º°o]\.?\s*)?:?\s*(\d{1,3}|[ivx]{1,4})\b"
)
# "Asignatura" es sinónimo del nombre de la cátedra. Se acepta el valor que
# sigue al rótulo, con dos puntos obligatorios para no tomar la prosa
# ("de la asignatura…").
_CATEDRA_NOMBRE = re.compile(
    r"(?i)^\s*(?:c[áa]tedra(?:\s+de)?|materia|asignatura"
    r"|nombre\s+de\s+la\s+asignatura)\b\s*:\s*(.+)$"
)

_REGIMEN = re.compile(
    r"(?i)^(?:r[ée]gimen(?:\s+de\s+cursada)?|despliegue"
    r"|modalidad(?:\s*\([^)]*\))?)\s*:?\s*(.+)$"
)
_REGIMEN_PROSA = re.compile(
    r"(?i)\b(?:desarrollo|despliegue|r[ée]gimen|modalidad)\s+(?:de\s+)?"
    r"(anual|cuatrimestral|semestral)\b"
)

_CARGA_HORARIA = re.compile(
    r"(?i)^(?:(?:cr[ée]dito|credito)\s+horario|carga\s+horaria"
    r"|horas?\s+(?:totales|semanales)|hs\.?\s*semanales)\s*:?\s*(.*)$"
)
_CARGA_PROSA = re.compile(
    r"(?i)((?:dos|tres|cuatro|cinco|seis|\d+|un[oa]?)\s+clases\s+semanales[^.,;]{0,80})"
)

_ANIO_LABEL = re.compile(
    r"(?i)^(?:a[ñn]o(?:\s+(?:acad[ée]mico|lectivo|y\s+cuatrimestre))?)\s*:?\s*(.*)$"
)
_FECHA_LABEL = re.compile(r"(?i)^fecha(?:\s+actualizaci[óo]n)?\s*:?\s*(.*)$")
_VIGENCIA = re.compile(r"(?i)\b(?:vigencia|per[íi]odo)\b([^.;\n]{0,120})")
_VIGENCIA_ORDINAL = re.compile(
    r"(?i)\b(\d{1,2}(?:er|do|ro|to|mo|vo|no|ra|da|ta|ma|va|na))\.\s+"
)
_VIGENCIA_RUIDO = re.compile(
    r"(?i)c[óo]digo|ley\b|decreto|norma|entrada\s+en\s+vigencia"
)

_INICIO_EQUIPO = re.compile(
    r"(?i)\b(?:equipo\s+(?:de\s+)?c[áa]tedra|profesores?\s+integrantes"
    r"|composici[óo]n\s+del\s+equipo|plantel\s+docente)\b"
)
_FIN_EQUIPO = re.compile(
    r"(?i)^(?:introducci[óo]n|fundamentaci[óo]n|objetivos?|contenidos?"
    r"|programa\b|metodolog[íi]a|evaluaci[óo]n|cr[ée]dito\s+horario"
    r"|carga\s+horaria|horarios?\b|r[ée]gimen|despliegue|a[ñn]o\b"
    r"|presentaci[óo]n|competencias?|modalidad|bibliograf[íi]a)\b"
)
_ROL_EQUIPO = re.compile(
    r"(?i)\b("
    r"codirector(?:a|es)?|director(?:a|es)?"
    r"|jef[ea]s?\s+de\s+trabajos?\s+pr[áa]cticos?"
    r"(?:\s+con\s+funciones?\s+de\s+adjunt[oa]?)?"
    r"|profesor(?:a|es)?\s+titular(?:es)?|prof\.?\s*titular(?:es)?|titular(?:es)?"
    r"|profesor(?:a|es)?\s+adjunt[oa]s?|prof\.?\s*adjunt[oa]s?|adjunt[oa]s?"
    r"|jefe\s+de\s+tp|jtp"
    r"|ayudante[s]?"
    r"|adscript[oa]s?|alumn[oa]\s+adscript[oa]"
    r"|auxiliar(?:es)?\s+docentes?|atp(?:\s*\d+[ºo°]?)?"
    r"|profesor(?:a|es)?\s+(?:responsable|a\s+cargo(?:\s+de\s+la\s+c[áa]tedra)?)"
    r")\b\s*:?\s*(.*)$"
)
_TITULOS_NOMBRE = re.compile(
    r"(?i)^(?:prof(?:esor(?:a|es)?)?\.?|dr(?:a)?\.?|lic\.?|ing\.?|mg\.?|ab\.?|esp\.?|arq\.?)\s+"
)
_SEPARADOR_NOMBRES = re.compile(r"\s*[-–—/;]\s*|\s+y\s+")


def _limpiar_valor(valor: str | None) -> str | None:
    """Recorta un valor de portada; lo que no es dato vuelve None."""
    if valor is None:
        return None
    limpio = colapsar(str(valor))
    limpio = limpio.strip(" \t-–—•·*:;,|")
    limpio = limpio.strip("\"'“”‘’")
    limpio = limpio.rstrip(" .;:,-–—")
    if not limpio or normalizar(limpio) in _SIN_DATO:
        return None
    return limpio


def _lineas_metadatos(paginas: list[dict], limite: int = PAGINAS_METADATOS) -> list[str]:
    lineas: list[str] = []
    for pagina in paginas[:limite]:
        texto = str(pagina.get("texto") or "")
        texto = texto.replace("\r\n", "\n").replace("\r", "\n")
        for cruda in texto.split("\n"):
            limpia = colapsar(cruda)
            if limpia:
                lineas.append(limpia)
    return lineas


def _nombre_entidad(candidato: str, maximo: int = 8) -> str | None:
    """Nombre propio (Universidad, Facultad) hasta la primera palabra de corte."""
    tokens = re.findall(r"[^\W\d_]+", candidato, re.UNICODE)
    nombre: list[str] = []
    for token in tokens[:maximo]:
        if nombre and normalizar(token) in _STOP_ENTIDAD:
            break
        # "P1-" pierde el dígito al tokenizar y queda una "P" suelta: es un
        # código de página, no la inicial de un nombre.  Los conectores de una
        # letra ("y", "e") sí siguen siendo parte del nombre.
        if nombre and len(token) == 1 and normalizar(token) not in _CONECTORES_ENTIDAD:
            break
        nombre.append(token)
    while nombre and normalizar(nombre[-1]) in _CONECTORES_ENTIDAD:
        nombre.pop()
    return _limpiar_valor(" ".join(nombre))


def _buscar_entidad(
    texto: str,
    patron: re.Pattern[str],
    maximo: int = 8,
    lineas: list[str] | None = None,
) -> str | None:
    """Entidad de la portada, con la grafía más frecuente para ese mismo nombre.

    No elige otra entidad: fija la primera y, entre sus variantes de
    mayúsculas/minúsculas, prefiere la que más aparece.  Si hay empate, la
    primera, para no alterar lo ya escrito.
    """
    encontrado = patron.search(texto)
    if not encontrado:
        return None
    base = _nombre_entidad(encontrado.group(1), maximo)
    if not base or not lineas:
        return base
    objetivo = normalizar(base)
    variantes: list[str] = []
    conteo: dict[str, int] = {}
    # Se cuenta línea por línea: el grupo del regex es amplio y, si se corre
    # sobre el texto unido, puede tragarse la aparición de la línea siguiente.
    for linea in lineas:
        for aparicion in patron.finditer(linea):
            nombre = _nombre_entidad(aparicion.group(1), maximo)
            if not nombre or normalizar(nombre) != objetivo:
                continue
            if nombre not in variantes:
                variantes.append(nombre)
            conteo[nombre] = conteo.get(nombre, 0) + 1
    if not variantes:
        return base
    return max(variantes, key=lambda v: (conteo[v], -variantes.index(v)))


def _extraer_departamento(lineas: list[str]) -> str | None:
    for linea in lineas:
        m = _DEPARTAMENTO.match(linea)
        if not m:
            continue
        valor = re.split(r"\s*[;|]\s*|\s+[–—]\s+", m.group(1))[0]
        limpio = _limpiar_valor(valor)
        if limpio:
            return limpio
    return None


def _limpiar_carrera(valor: str) -> str | None:
    valor = re.sub(r"(?i)^de\s+", "", valor.strip())
    valor = re.split(r"\s*[;|]\s*|\s+[–—]\s+|\s+-\s+|\s*\(", valor)[0]
    valor = re.split(r"(?i)\s+del\s+|\s+de\s+la\s+carrera\b", valor)[0]
    valor = re.sub(r"(?i)\s+plan\s+\d{4}\b.*$", "", valor)
    valor = valor.split(",")[0].split(".")[0]
    return _limpiar_valor(valor)


def _extraer_carrera(lineas: list[str], texto: str) -> str | None:
    for indice, linea in enumerate(lineas):
        m = _CARRERA.match(linea)
        if not m:
            continue
        valor = m.group(1).strip()
        if not valor:
            if indice + 1 < len(lineas) and not _es_etiqueta_metadato(lineas[indice + 1]):
                valor = lineas[indice + 1]
        if not valor or normalizar(valor) in {"plan", "carrera"}:
            continue
        limpio = _limpiar_carrera(valor)
        if limpio and not normalizar(limpio).startswith("para "):
            return limpio
    for linea in lineas:
        m = _CARRERA_DE.match(linea)
        if m:
            limpio = _limpiar_carrera(m.group(1))
            if limpio:
                return limpio
    m = _CARRERA_PROSA.search(texto) or _CARRERA_MAYUS.search(texto)
    if m:
        limpio = _limpiar_carrera(m.group(1))
        if limpio:
            return limpio
    for linea in lineas:
        if _CARRERA_LINEA.match(linea):
            return _limpiar_carrera(linea)
    return None


def _extraer_plan(lineas: list[str], texto: str) -> str | None:
    for linea in lineas:
        m = _PLAN.match(linea)
        if not m:
            continue
        anio = _PLAN_ANIO.search(m.group(1))
        if anio:
            return anio.group(1)
    m = re.search(r"(?i)\bplan\s+(?:de\s+estudios?\s+)?((?:19|20)\d{2})\b", texto)
    return m.group(1) if m else None


def _limpiar_asignatura(valor: str) -> str | None:
    valor = re.sub(r"(?i)^de\s+la\s+asignatura\s+", "", valor)
    valor = re.sub(r"(?i)\s+plan\s+\d{4}\b.*$", "", valor)
    # "Alimentos y Alimentación / 5to año (1er cuatrimestre)": el año y el
    # cuatrimestre no son parte del nombre de la materia.
    valor = re.split(r"\s*/\s*|\s*\(\s*", valor)[0]
    valor = _ORDINAL_CUATRIMESTRE.split(valor)[0]
    valor = _ROTULO_ASIGNATURA.split(valor, maxsplit=1)[0]
    valor = re.split(r",|\s+[–—]\s+|\s+-\s+", valor)[0]
    limpio = _limpiar_valor(valor)
    if limpio and normalizar(limpio) in _ETIQUETAS_ASIGNATURA:
        return None
    return limpio


def _es_etiqueta_metadato(linea: str) -> bool:
    if (
        _ASIGNATURA.match(linea)
        or _MATERIA.match(linea)
        or _CARRERA.match(linea)
        or _REGIMEN.match(linea)
        or _CARGA_HORARIA.match(linea)
        or _ANIO_LABEL.match(linea)
        or _FECHA_LABEL.match(linea)
        or _DEPARTAMENTO.match(linea)
        or _CORTE_TITULO.match(linea)
    ):
        return True
    return bool(
        re.match(
            r"(?i)^(?:curso|equipo|cr[ée]dito|horarios?|plan\b|programa\b|"
            r"n[úu]cleo|despliegue|r[ée]gimen|a[ñn]o|introducci[óo]n|"
            r"fundamentaci[óo]n|objetivos?|contenidos?|bibliograf[íi]a)",
            linea,
        )
    )


_ROMANO = re.compile(r"^[IVXLCDM]+$")


def _capitalizar_titulo(texto: str) -> str:
    """Un título de portada todo en mayúsculas pasa a tipo título.

    Solo cambia la caja: no agrega, quita ni corrige palabras.
    """
    if not texto.isupper():
        return texto
    partes: list[str] = []
    for indice, palabra in enumerate(texto.split()):
        if len(palabra) > 1 and _ROMANO.fullmatch(palabra):
            partes.append(palabra)
        elif indice > 0 and normalizar(palabra) in _CONECTORES_ENTIDAD:
            partes.append(palabra.lower())
        else:
            partes.append(palabra[:1].upper() + palabra[1:].lower())
    return " ".join(partes)


def _titulo_asignatura_portada(portada: list[str]) -> str | None:
    """Título de la materia cuando la portada no trae rótulo.

    Sirve para documentos que solo escriben el nombre arriba (p. ej. una línea
    en mayúsculas), sin "Asignatura:" ni "Programa de:".  Se descartan los
    encabezados institucionales, los rótulos y las secciones.
    """
    for linea in portada[:12]:
        limpio = linea.strip()
        palabras = limpio.split()
        if not (1 <= len(palabras) <= 8) or len(limpio) > 80:
            continue
        if ":" in limpio or re.search(r"\d", limpio) or limpio.endswith("."):
            continue
        if limpio.startswith(("-", "–", "—", "•", "*", "·")):
            continue
        if _es_etiqueta_metadato(limpio):
            continue
        if _ENCABEZADO_INSTITUCIONAL.search(limpio):
            continue
        if _SECCION_PORTADA.match(limpio):
            continue
        if not re.match(r"[A-ZÁÉÍÓÚÑ]", limpio):
            continue
        limpio = _limpiar_valor(limpio)
        return _capitalizar_titulo(limpio) if limpio else None
    return None


def _extraer_asignatura(
    lineas: list[str], texto: str, portada: list[str] | None = None
) -> str | None:
    for indice, linea in enumerate(lineas):
        m = _ASIGNATURA.match(linea) or _MATERIA.match(linea)
        if not m:
            continue
        valor = m.group(1).strip()
        if valor:
            limpio = _limpiar_asignatura(valor)
            if limpio:
                return limpio
        partes: list[str] = []
        for siguiente in lineas[indice + 1 : indice + 3]:
            if _es_etiqueta_metadato(siguiente):
                break
            if not re.match(r"[A-ZÁÉÍÓÚÑ0-9]", siguiente):
                break
            partes.append(siguiente)
            if siguiente.endswith("."):
                break
        if partes:
            limpio = _limpiar_asignatura(" ".join(partes))
            if limpio:
                return limpio
    for indice, linea in enumerate(lineas):
        m = _PROGRAMA_ASIGNATURA.match(linea)
        if m:
            limpio = _limpiar_asignatura(m.group(1))
            if limpio:
                return limpio
        if _PROGRAMA_SOLO.match(linea) or _DE_LA_ASIGNATURA.match(linea):
            partes = []
            for siguiente in lineas[indice + 1 : indice + 3]:
                if _es_etiqueta_metadato(siguiente):
                    break
                partes.append(siguiente)
                if siguiente.endswith("."):
                    break
            if partes:
                limpio = _limpiar_asignatura(" ".join(partes))
                if limpio:
                    return limpio
        m = _PROGRAMA_DE.match(linea)
        if m:
            # "PROGRAMA DE CÁTEDRA" es el título del documento, no la materia.
            limpio = _limpiar_asignatura(m.group(1))
            if limpio:
                return limpio
    m = _ASIGNATURA_ENTRE_COMILLAS.search(texto)
    if m:
        limpio = _limpiar_valor(m.group(1))
        if limpio:
            return limpio
    m = _ASIGNATURA_PROSA.search(texto)
    if m:
        limpio = _limpiar_asignatura(m.group(1))
        if limpio:
            return limpio
    return _titulo_asignatura_portada(portada or lineas)


def _extraer_catedra(
    texto: str, lineas: list[str] | None = None, asignatura: str | None = None
) -> str | None:
    """Cátedra declarada: número de «Cátedra 2» o nombre de la asignatura.

    «Asignatura:» y «Nombre de la asignatura:» son sinónimos del nombre de la
    cátedra. Manda el primer rótulo en el orden de la portada; el campo no se
    duplica: se escribe siempre en ``catedra``.
    """
    m = _CATEDRA.search(texto)
    if m:
        valor = m.group(1)
        if normalizar(valor) not in {"de", "del", "la"}:
            return _limpiar_valor(valor)
    for linea in lineas or []:
        m = _CATEDRA_NOMBRE.match(linea.strip())
        if not m:
            continue
        limpio = _limpiar_asignatura(m.group(1))
        if limpio:
            return limpio
    # Sin rótulo explícito, el nombre de la asignatura es el nombre de la
    # cátedra que el documento declara («PROGRAMA DE ESTUDIO DE …»).
    return asignatura


def _normalizar_regimen(valor: str) -> str | None:
    plano = normalizar(valor)
    if "cuatrimestral" in plano:
        return "cuatrimestral"
    if "semestral" in plano:
        return "semestral"
    if "anual" in plano:
        return "anual"
    return None


def _extraer_regimen(lineas: list[str], texto: str) -> str | None:
    for linea in lineas:
        m = _REGIMEN.match(linea)
        if not m:
            continue
        regimen = _normalizar_regimen(m.group(1))
        if regimen:
            return regimen
    m = _REGIMEN_PROSA.search(texto)
    return _normalizar_regimen(m.group(1)) if m else None


def _extraer_carga_horaria(lineas: list[str], texto: str) -> str | None:
    for linea in lineas:
        m = _CARGA_HORARIA.match(linea)
        if not m:
            continue
        valor = _limpiar_valor(m.group(1))
        if valor:
            return valor
    m = _CARGA_PROSA.search(texto)
    return _limpiar_valor(m.group(1)) if m else None


def _extraer_anio(lineas: list[str], texto: str) -> str | None:
    for linea in lineas:
        m = _ANIO_LABEL.match(linea) or _FECHA_LABEL.match(linea)
        if not m:
            continue
        anio = _PLAN_ANIO.search(m.group(1))
        if anio:
            return anio.group(1)
    for linea in lineas:
        if re.fullmatch(r"(?:19|20)\d{2}", linea):
            return linea
    m = re.search(r"(?i)\ba[ñn]o\s+(?:acad[ée]mico\s+)?((?:19|20)\d{2})\b", texto)
    return m.group(1) if m else None


def _extraer_vigencia(
    lineas: list[str], portada: list[str]
) -> tuple[str | None, str]:
    texto = _VIGENCIA_ORDINAL.sub(r"\1 ", " ".join(lineas))
    declarada: str | None = None
    for encontrado in _VIGENCIA.finditer(texto):
        resto = encontrado.group(1)
        contexto = texto[max(0, encontrado.start() - 60) : encontrado.end() + 80]
        if not resto.strip() or _VIGENCIA_RUIDO.search(contexto):
            continue  # "vigencia del Código" / "su vigencia": no declara período
        if not _PLAN_ANIO.search(resto):
            continue  # sin año no hay período verificable
        resto = re.split(
            r"(?i)\s+(?:clases?|carga|r[ée]gimen|modalidad(?:es)?|responsable"
            r"|horarios?|equipo|docentes?|observaciones?)\s*:",
            resto,
        )[0]
        valor = _limpiar_valor(f"vigencia{resto}")
        if valor:
            declarada = valor  # la última declaración es la vigente
    if declarada:
        return declarada, "documento"
    for linea in lineas:
        m = _ANIO_LABEL.match(linea)
        if m and _PLAN_ANIO.search(m.group(1)):
            return _limpiar_valor(m.group(1)), "documento"
    # Un año suelto solo declara vigencia si cierra la portada (no una celda de tabla).
    if portada and re.fullmatch(r"(?:19|20)\d{2}", portada[-1]):
        return portada[-1], "documento"
    return None, "desconocida"


def _rol_canonico(etiqueta: str) -> str | None:
    plano = normalizar(etiqueta)
    if "codirector" in plano:
        return "codirector"
    if "director" in plano:
        return "director"
    if ("trabajos" in plano and "practic" in plano) or plano in {"jefe de tp", "jtp"}:
        return "jefe_trabajos_practicos"
    if "auxiliar" in plano or plano.startswith("atp"):
        return "auxiliar_docente"
    if "adscript" in plano:
        return "adscripto"
    if "ayudante" in plano:
        return "ayudante"
    if "adjunt" in plano:
        return "adjunto"
    if "titular" in plano or "responsable" in plano or "a cargo" in plano:
        return "titular"
    return None


def _limpiar_nombre(nombre: str) -> str | None:
    limpio = colapsar(nombre).strip(" \t-–—•·*;,")
    previo = None
    while previo != limpio:
        previo = limpio
        limpio = _TITULOS_NOMBRE.sub("", limpio).strip()
    limpio = limpio.strip(" .,;:-–—")
    if not limpio or len(limpio) < 3 or normalizar(limpio) in _SIN_DATO:
        return None
    plano = normalizar(limpio)
    if ":" in limpio or "funcion" in plano or "cargo" in plano:
        return None
    if not re.search(r"[^\W\d_]", limpio):
        return None
    return limpio


_NOMBRE_TABLA = {
    "bloque", "mat", "fisica", "quimica", "informatica", "total", "horas",
    "carga", "area", "tipificacion", "nivel", "semestre", "ano", "cb", "tb", "ta",
}


def _parece_nombre(linea: str) -> bool:
    if ":" in linea:
        return False
    if re.fullmatch(r"[\d\s\-–—.]+", linea):
        return False
    palabras = re.findall(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]{1,}", linea)
    if len(palabras) < 2:
        return False
    return not any(normalizar(palabra) in _NOMBRE_TABLA for palabra in palabras)


def _agregar_nombres(
    equipo: list[dict], vistos: set[tuple[str, str]], rol: str, valor: str
) -> None:
    for parte in _SEPARADOR_NOMBRES.split(valor):
        nombre = _limpiar_nombre(parte)
        if nombre is None:
            continue
        clave = (rol, normalizar(nombre))
        if clave in vistos:
            continue
        vistos.add(clave)
        equipo.append({"rol": rol, "nombre": nombre})


def _extraer_equipo(lineas: list[str]) -> list[dict]:
    equipo: list[dict] = []
    vistos: set[tuple[str, str]] = set()
    activo = False
    rol_abierto: str | None = None
    presupuesto = 0
    for linea in lineas:
        if not activo:
            if _INICIO_EQUIPO.search(linea):
                activo = True
                presupuesto = 16
            else:
                continue
        if presupuesto <= 0:
            break
        presupuesto -= 1
        if _FIN_EQUIPO.match(linea) and not _ROL_EQUIPO.search(linea):
            break
        rol_match = _ROL_EQUIPO.search(linea)
        if rol_match:
            rol = _rol_canonico(rol_match.group(1))
            rol_abierto = rol
            valor = rol_match.group(2).strip()
            # "con funciones de adjunto: NOMBRES": el rótulo anidado no es nombre.
            if ":" in valor:
                valor = valor.rsplit(":", 1)[1].strip()
            if rol and valor:
                _agregar_nombres(equipo, vistos, rol, valor)
            continue
        if rol_abierto and _parece_nombre(linea):
            _agregar_nombres(equipo, vistos, rol_abierto, linea)
    return equipo


def _solo_mayusculas(token: str, texto: str) -> bool:
    """El token aparece siempre en mayúsculas: es sigla, no una palabra."""
    apariciones = re.findall(
        rf"(?i)(?<![\wÁÉÍÓÚÑ]){re.escape(token)}(?![\wÁÉÍÓÚÑ])", texto
    )
    return bool(apariciones) and all(a == token for a in apariciones)


def _acronimo_institucional(paginas: list[dict]) -> str | None:
    """Sigla institucional de la portada, tal como está escrita.

    Solo cuando no hay nombre completo.  Se exige contexto institucional en la
    línea, que la sigla no esté entre paréntesis (las siglas de programas viven
    ahí), que no sea una palabra (pocas vocales y siempre en mayúsculas) y que
    no esté pegada a un código.  Si hay más de una candidata, no se elige.
    """
    completo = " ".join(str(pagina.get("texto") or "") for pagina in paginas)
    candidatos: list[str] = []
    for linea in _lineas_metadatos(paginas, 1):
        if not _CONTEXTO_INSTITUCIONAL.search(linea):
            continue
        for encontrado in _ACRONIMO.finditer(linea):
            token = encontrado.group(1)
            if sum(caracter in _VOCALES for caracter in token) > 2:
                continue
            antes = linea[: encontrado.start()].rstrip()[-1:]
            despues = linea[encontrado.end() :].lstrip()[:1]
            if antes == "(" and despues == ")":
                continue
            if antes.isdigit() or despues.isdigit():
                continue
            if (antes and antes in "-/") or (despues and despues in "-/"):
                continue
            if not _solo_mayusculas(token, completo):
                continue
            if token not in candidatos:
                candidatos.append(token)
    return candidatos[0] if len(candidatos) == 1 else None


def _extraer_universidad(
    paginas: list[dict], texto: str, lineas: list[str]
) -> str | None:
    nombre = _buscar_entidad(texto, _UNIVERSIDAD, lineas=lineas)
    return nombre or _acronimo_institucional(paginas)


def _extraer_facultad(
    paginas: list[dict],
    texto: str,
    universidad: str | None,
    lineas: list[str],
) -> str | None:
    """Facultad de la portada; si solo hay sigla, busca una mención única.

    Cuando la portada no nombra la institución (solo la sigla), puede que el
    encabezado de facultad tampoco esté en las primeras páginas.  En ese caso
    se acepta una única mención en todo el documento: si hay varias, es
    ambiguo y se deja en None (no se elige por conveniencia).
    """
    encontrada = _buscar_entidad(texto, _FACULTAD, lineas=lineas)
    if encontrada:
        return encontrada
    if not universidad or _buscar_entidad(texto, _UNIVERSIDAD, lineas=lineas):
        return None
    completo = colapsar(" ".join(str(pagina.get("texto") or "") for pagina in paginas))
    menciones = list(_FACULTAD.finditer(completo))
    if len(menciones) != 1:
        return None
    return _nombre_entidad(menciones[0].group(1))


def extraer_metadatos(
    paginas: list[dict], limite: int = PAGINAS_METADATOS
) -> dict:
    """Metadatos de la cátedra desde la portada.  Lo que no está escrito, None."""
    lineas = _lineas_metadatos(paginas, limite)
    portada = _lineas_metadatos(paginas, 1)
    texto = " ".join(lineas)
    vigencia, vigencia_origen = _extraer_vigencia(lineas, portada)
    universidad = _extraer_universidad(paginas, texto, lineas)
    asignatura = _extraer_asignatura(lineas, texto, portada)
    return {
        "universidad": universidad,
        "facultad": _extraer_facultad(paginas, texto, universidad, lineas),
        "departamento": _extraer_departamento(lineas),
        "carrera": _extraer_carrera(lineas, texto),
        "plan_estudios": _extraer_plan(lineas, texto),
        "asignatura": asignatura,
        "titulo_interno": _extraer_titulo_interno(lineas, portada, texto),
        "catedra": _extraer_catedra(texto, lineas, asignatura),
        "anio_documento": _extraer_anio(lineas, texto),
        "regimen": _extraer_regimen(lineas, texto),
        "carga_horaria": _extraer_carga_horaria(lineas, texto),
        "equipo": _extraer_equipo(lineas),
        "vigencia_declarada": vigencia,
        "vigencia_origen": vigencia_origen,
    }


# --------------------------------------------------------------------------- #
# Acumulación por párrafo
# --------------------------------------------------------------------------- #


@dataclass
class _Acumulador:
    """Párrafo-título en construcción.

    tipo: "unidad" (cabecera), "punto"/"subpunto" (ítem codificado, se acumula
    todo hasta un límite) o "libre" (ítem sin código: une solo continuaciones).
    ``vineta`` marca que el ítem abrió con viñeta: sus líneas cortas de
    continuación (sin viñeta) se pegan a él aunque empiecen en mayúscula.
    """

    tipo: str
    ref: object
    partes: list[str] = field(default_factory=list)
    vineta: bool = False


def _finalizar_item(acum: _Acumulador) -> None:
    """Vuelca el párrafo acumulado al nodo (tope de seguridad MAX_TITULO y overflow)."""
    texto = colapsar(" ".join(p for p in acum.partes if p))
    titulo = limpiar_titulo(texto)
    titulo, resto = _recorte_titulo(titulo)
    ref = acum.ref

    if acum.tipo == "unidad":
        ref.titulo = titulo or ref.etiqueta
        ref.titulo_largo = bool(resto)
        if resto:
            ref.cuerpo = colapsar(f"{resto} {ref.cuerpo}")
        return

    if isinstance(ref, Punto):
        ref.titulo = titulo
        ref.contenido = colapsar(resto) if resto else texto
        ref.conceptos = _separar_temas(texto)
        ref.titulo_largo = bool(resto)
        return

    # subpunto: dict
    ref["titulo"] = titulo
    ref["contenido"] = colapsar(resto) if resto else texto
    ref["conceptos"] = _separar_temas(texto)
    ref["titulo_largo"] = bool(resto)


def _es_codigo_decimal(codigo: str) -> bool:
    """Código jerárquico decimal ("1.1", "1.1.1"): su último tramo es numérico."""
    partes = codigo.split(".")
    return len(partes) >= 2 and partes[-1].isdigit()


def _cita_id(apellido: str, anio: int | None, titulo: str) -> str:
    clave = f"{apellido}|{anio or 0}|{normalizar(titulo)}".encode()
    return "CIT-" + hashlib.sha1(clave).hexdigest()[:8].upper()


def _desambiguar_ids(citas: list[Cita]) -> None:
    """Dos citas de la misma obra con distinto rango de páginas no comparten id.

    El id identifica la cita (no la obra): se agrega el rango solo cuando hace
    falta, para no cambiar los ids únicos del resto del documento.
    """
    vistos: set[str] = set()
    for cita in citas:
        if cita.id not in vistos:
            vistos.add(cita.id)
            continue
        rango = f"{cita.pagina}"
        if cita.paginas and cita.paginas[0] is not None:
            rango = f"{cita.paginas[0]}-{cita.paginas[1] or ''}"
        candidato = f"{cita.id}-{rango}"
        n = 2
        while candidato in vistos:
            candidato = f"{cita.id}-{rango}-{n}"
            n += 1
        cita.id = candidato
        vistos.add(candidato)


def _texto_sin_vineta(linea: str) -> str:
    """Texto de la línea sin la viñeta inicial, colapsado."""
    t = linea.strip()
    m = _VINETA_BIB.match(t)
    if m is not None and m.group(1).strip():
        t = m.group(1)
    return colapsar(t)


def _vineta_es_cita(linea: str) -> bool:
    """Una viñeta con forma de cita bibliográfica no abre un punto curricular."""
    if not _ABRE_VINETA.match(linea):
        return False
    contenido = _texto_sin_vineta(linea)
    return bool(_DETECTOR_CITA.search(contenido) or inicia_entrada_bibliografia(contenido))


def _texto_de_salida(resultado: dict) -> str:
    """Todo el texto que la salida conserva en títulos, cuerpos y citas."""
    partes: list[str] = []
    for unidad in resultado.get("unidades") or []:
        partes += [unidad.get("titulo"), unidad.get("etiqueta"), unidad.get("cuerpo")]
        for punto in unidad.get("puntos") or []:
            partes += [punto.get("titulo"), punto.get("contenido")]
            for sub in punto.get("subpuntos") or []:
                partes += [sub.get("titulo"), sub.get("contenido")]
    partes += [cita.get("cruda") for cita in resultado.get("citas") or []]
    partes += [cita.get("cruda") for cita in resultado.get("citas_rechazadas") or []]
    return colapsar(" ".join(str(parte) for parte in partes if parte))


def _es_etiqueta_portada(linea: str) -> bool:
    """¿La línea es una etiqueta institucional/de portada (no prosa)?"""
    t = linea.strip()
    return bool(
        _es_etiqueta_metadato(t)
        or _ENCABEZADO_INSTITUCIONAL.search(t)
        or _CARRERA_LINEA.match(t)
        or t.endswith(":")
    )


def _motivo_descarte(
    linea: str, numero_unidad: int | None, metadatos: str
) -> str | None:
    """Motivo explícito para no guardar una línea como contenido."""
    t = linea.strip()
    if not t:
        return "linea_vacia"
    if _PIE_PAGINA.fullmatch(t):
        return "pie_de_pagina"
    if (
        _BIB_SOLA.fullmatch(t)
        or _BIB_GENERAL.fullmatch(t)
        or _BIB_UNIDAD.fullmatch(t)
        or _BIB_CALIFICADA.fullmatch(t)
        or _ROTULO_SECCION_BIB.fullmatch(t)
    ):
        return "rotulo_bibliografia"
    if (
        _CONTENIDOS.fullmatch(t)
        or _CONTENIDOS_TEMATICOS.fullmatch(t)
        or es_rotulo_administrativo(t)
        or _es_rotulo_de_lista(t)
    ):
        return "rotulo"
    if numero_unidad is None:
        if colapsar(t) in metadatos or _es_etiqueta_portada(t):
            return "portada_metadatos"
        return "preambulo_sin_unidad"
    return None


def _completar_cobertura(
    resultado: dict,
    lineas: list[tuple[int, str]],
    unidades_por_linea: dict[int, int | None],
) -> list[dict]:
    """Garantiza que ninguna línea con contenido desaparezca en silencio.

    Lo que no quedó en un título, un cuerpo o una cita va al cuerpo de la
    unidad en curso; si no hay unidad, a ``descartado`` con motivo.
    """
    base = _texto_de_salida(resultado)
    metadatos = colapsar(
        " ".join(
            str(valor)
            for valor in (resultado.get("metadatos") or {}).values()
            if isinstance(valor, str)
        )
    )
    por_numero = {u["numero"]: u for u in resultado.get("unidades") or []}
    extra: list[str] = []
    descartado: list[dict] = []
    for idx, (pagina, cruda) in enumerate(lineas):
        texto = _texto_sin_vineta(cruda)
        if not linea_con_contenido(cruda) or not texto:
            continue
        if contiene_frase(base, texto) or any(
            contiene_frase(visto, texto) for visto in extra
        ):
            continue
        numero = unidades_por_linea.get(idx)
        motivo = _motivo_descarte(cruda, numero, metadatos)
        unidad = por_numero.get(numero) if numero is not None else None
        if motivo == "preambulo_sin_unidad" and resultado.get("unidades"):
            # Prosa de apertura: se conserva en la primera unidad en vez de
            # descartarse. El descarte queda solo para ruido o metadatos.
            unidad = resultado["unidades"][0]
            motivo = None
        if motivo is not None:
            descartado.append(
                {"indice": idx, "pagina": pagina, "texto": texto, "motivo": motivo}
            )
        elif unidad is None:
            descartado.append(
                {
                    "indice": idx,
                    "pagina": pagina,
                    "texto": texto,
                    "motivo": "preambulo_sin_unidad",
                }
            )
        elif len(texto) < 20:
            # Un fragmento corto no se inyecta a ciegas en el cuerpo: queda
            # contabilizado con motivo explícito para revisión humana.
            descartado.append(
                {
                    "indice": idx,
                    "pagina": pagina,
                    "texto": texto,
                    "motivo": "fragmento_corto",
                }
            )
        else:
            unidad["cuerpo"] = colapsar(f"{unidad.get('cuerpo') or ''} {texto}")
        extra.append(texto)
    return descartado


def verificar_cobertura(paginas: list[dict], resultado: dict) -> list[dict]:
    """Líneas con contenido (sin umbral de largo) que no están en la salida.

    Se revisan títulos y cuerpos de unidades, títulos y cuerpos de puntos y
    subpuntos, ``cruda`` de citas y de citas rechazadas, y la lista explícita
    ``descartado``. Devuelve las que faltan, con su página. Determinista.
    """
    base = _texto_de_salida(resultado)
    descartado = {
        colapsar(str(item.get("texto") or ""))
        for item in resultado.get("descartado") or []
    }
    faltan: list[dict] = []
    for pagina in paginas:
        numero = int(pagina.get("pagina") or 0)
        for linea in sanear_ocr(pagina.get("texto") or ""):
            if _PIE_PAGINA.fullmatch(linea.strip()):
                continue
            if not linea_con_contenido(linea):
                continue
            texto = _texto_sin_vineta(linea)
            if not texto:
                continue
            if contiene_frase(base, texto) or any(
                contiene_frase(item, texto) for item in descartado
            ):
                continue
            faltan.append({"pagina": numero, "texto": texto})
    return faltan


def _recortar_titulo_colgado(texto: str) -> str:
    """Quita un fragmento de pie editorial colgado del título.

    ``…investigación social. Posadas, Argentina:`` → ``…investigación social``;
    ``…La cocina de la investigación. Departamento de`` → ``…la investigación``.
    Nunca deja el título terminado en conector ni en dos puntos.
    """
    t = texto.strip()
    if not t:
        return ""
    # "…América Latina:” ¿Por qué…": la comilla de cierre quedó pegada a los
    # dos puntos por el PDF; no forma parte del título.
    t = re.sub(r"([:;])\s*[”»]\s*", r"\1 ", t)
    if t[-1] == ":" or (termina_en_conector(t) and t[-1] not in ",;"):
        fin = max(t.rfind("."), t.rfind("!"), t.rfind("?"))
        if fin > 8:
            t = t[: fin + 1]
    while True:
        partes = t.split()
        if not partes:
            break
        ultima = partes[-1].lower().strip(".,;:()[]{}'\"»”")
        if ultima not in _CONECTORES_ENTRADA:
            break
        t = t[: t.rfind(partes[-1])].rstrip(" ,;:.-—")
    return re.sub(r"[.,;\s\-—»”'\"]+$", "", t).lstrip()


_CORTE_TITULO_CITA = re.compile(
    r"\b(?:Editorial|Ediciones|Tomo|Volumen)\b"
    r"|\b(?:Ed|Eds|pp?|pág|págs|cap|vol)\.(?=\s|$)"
    r"|(?-i:\ben\s+[A-ZÁÉÍÓÚÑ])",
    re.IGNORECASE,
)


def _titulo_de_cita(cruda: str, apellido: str, anio: int | None) -> str:
    trabajo = cruda
    comillas = re.search(r"[\"«“](.*)[\"»”]", trabajo)
    if comillas and 6 <= len(comillas.group(1)) <= 160:
        return _recortar_titulo_colgado(comillas.group(1))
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
    corte = _CORTE_TITULO_CITA.search(trabajo)
    if corte and corte.start() > 8:
        trabajo = trabajo[: corte.start()]
    return _recortar_titulo_colgado(trabajo)


# --------------------------------------------------------------------------- #
# Corte de obra dentro de una entrada acumulada (P6)
# --------------------------------------------------------------------------- #
#
# El PDF pega dos obras en una misma entrada cuando la segunda empieza en la
# misma línea o cuando el salto de página pierde el separador. La señal es un
# autor CON AÑO ADYACENTE distinto del autor de apertura: "Azuero A. (2018)",
# "Colombres, Adolfo. 1993.", "Gonzalez de la Rocha, M. 2005.". Un nombre de
# editorial, una ciudad o un rótulo nunca abren obra.

_ANIO_OBRA_RE = re.compile(r"\b(1[89]\d{2}|20[0-3]\d)\b")
_PALABRA_SIN_PUNTO = r"[A-ZÁÉÍÓÚÑÜ][\wÁÉÍÓÚÑÜáéíóúñü'’\-]*"
_PARTICULA_OBRA = r"(?:de|del|la|las|los|van|von|da|do|dos|das|di)"
_APELLIDO_OBRA = (
    rf"{_PALABRA_SIN_PUNTO}(?:(?:\s+{_PARTICULA_OBRA})*\s+{_PALABRA_SIN_PUNTO}){{0,2}}"
)
_PIEZA_NOMBRE = rf"(?:{_PALABRA_SIN_PUNTO}|[A-ZÁÉÍÓÚÑÜ]\.)"
_NOMBRE_OBRA = rf"{_PIEZA_NOMBRE}(?:\s+{_PIEZA_NOMBRE}){{0,3}}"

_RE_AUTOR_PAREN = re.compile(
    rf"(?<![\wÁÉÍÓÚÑÜáéíóúñü])(?P<sur>{_APELLIDO_OBRA})"
    rf"(?:,\s*(?P<nom>{_NOMBRE_OBRA}))?"
    rf"(?P<ini>(?:\s*[A-ZÁÉÍÓÚÑÜ]\.){{0,3}})$"
)
_RE_PREFIJO_NUM = r"(?:\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}[.)])\s*"
_BORDE_IZQUIERDO = r"(?<![\wÁÉÍÓÚÑÜáéíóúñü])"
_RE_AUTOR_PUNTO = re.compile(
    rf"{_BORDE_IZQUIERDO}(?:{_RE_PREFIJO_NUM})?(?P<sur>{_APELLIDO_OBRA})"
    rf"(?P<ini>(?:\s+[A-ZÁÉÍÓÚÑÜ]\.)?),\s*(?P<nom>{_NOMBRE_OBRA})\.$"
)
_RE_AUTOR_ESPACIO = re.compile(
    rf"{_BORDE_IZQUIERDO}(?:{_RE_PREFIJO_NUM})?(?P<sur>{_APELLIDO_OBRA})"
    rf"(?P<ini>(?:\s+[A-ZÁÉÍÓÚÑÜ]\.)?),\s*(?P<nom>{_NOMBRE_OBRA})$"
)
_RE_ACRONIMO_PUNTO = re.compile(
    rf"{_BORDE_IZQUIERDO}(?:{_RE_PREFIJO_NUM})?(?P<sur>[A-ZÁÉÍÓÚÑÜ]{{2,}})\.$"
)

# Palabras que nunca son apellido en una cita: lugares, editoriales, meses,
# tipos de documento. Se comparan sin acentos y en minúsculas.
_NO_APELLIDOS_OBRA = _NO_APELLIDOS | {
    "revista", "editorial", "ediciones", "edicion", "tomo", "volumen", "vol",
    "pagina", "paginas", "pag", "pags", "pp", "capitulo", "cap", "universidad",
    "facultad", "departamento", "instituto", "escuela", "centro", "consejo",
    "ministerio", "secretaria", "gobierno", "provincia", "municipalidad",
    "buenos", "aires", "argentina", "mexico", "madrid", "espana", "barcelona",
    "santiago", "chile", "colombia", "lima", "brasil", "paris", "bogota",
    "quilmes", "plata", "rosario", "cordoba", "tucuman", "salta", "mendoza",
    "san", "juan", "santa", "fe", "montevideo", "uruguay", "cuba", "ecuador",
    "peru", "bolivia", "venezuela", "disponible", "consultado", "recuperado",
    "publicado", "imprenta", "grafica", "grupo", "plan", "programa", "serie",
    "coleccion", "cuadernos", "cuaderno", "anales", "actas", "documentos",
    "estudios", "boletin", "anuario", "ed", "eds", "comp", "comps", "coord",
    "coords", "dir", "trad", "version", "num", "nº", "n°", "ano", "mes",
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
    "septiembre", "setiembre", "octubre", "noviembre", "diciembre", "ley",
    "decreto", "resolucion", "ordenanza", "codigo", "constitucion", "siglo",
    "eudeba", "paidós", "paidos", "sudamericana", "santillana", "kapelusz",
    "alianza", "cátedra", "catedra", "fondo", "cultura", "económica",
    "economica", "amorrortu", "prometeo", "humanitas", "biblos", "clacso",
    # Palabras que abren títulos de obras, no apellidos: una fila de tabla
    # ("Arquitectura del Siglo XX, V. I Taschen 2010") no es una cita nueva.
    "arquitectura", "historia", "teoria", "manual", "introduccion",
    "fundamentos", "elementos", "bases", "principios", "conceptos", "problemas",
    "analisis", "gestion", "politica", "sociedad", "salud", "nutricion",
    "alimentacion", "produccion", "ciencia", "ciencias", "tecnicas", "metodos",
    "modelos", "sistemas", "procesos", "proyecto", "planificacion", "national",
    "academy", "press", "university", "investigacion", "metodologia",
    "epistemologia", "sociologia", "antropologia", "psicologia", "pedagogia",
    "didactica", "comunicacion", "literatura", "filosofia", "geografia",
    "matematica", "fisica", "quimica", "biologia", "medicina", "veterinaria",
    "agronomia", "ingenieria", "contabilidad", "administracion",
}


def _apellido_valido(apellido: str, nombre: str) -> bool:
    """¿El candidato puede ser el apellido de una obra? (ni lugar ni rótulo)"""
    if not apellido:
        return False
    primera = normalizar(apellido.split()[0])
    if len(primera.strip(".")) < 2:
        return False
    # Un numeral romano ("XX") o una sigla de dos letras no es un apellido.
    if apellido.isupper() and (
        len(apellido.strip(".")) < 3 or es_numeral_romano(apellido)
    ):
        return False
    if primera in _NO_APELLIDOS_OBRA or primera in _STOPWORDS:
        return False
    return not any(
        normalizar(palabra) in _NO_APELLIDOS_OBRA for palabra in (nombre or "").split()
    )


def _candidato_obra(pre: str) -> tuple[int, str, str] | None:
    """Autor con año adyacente al final de ``pre``: ``(inicio, apellido, nombre)``.

    Se prueban ventanas de las últimas palabras (de la más corta a la más
    larga) para quedarse con el autor inmediatamente anterior al año, nunca con
    un fragmento que arrastre el pie editorial de la obra anterior.
    """
    limpio = pre.rstrip()
    if not limpio:
        return None

    def ventana(tokens: list[str], k: int) -> str:
        return " ".join(tokens[-k:])

    if limpio[-1] in "([":
        cabeza = limpio[:-1].rstrip()
        tokens = cabeza.split()
        for k in range(1, min(7, len(tokens)) + 1):
            trozo = ventana(tokens, k)
            m = _RE_AUTOR_PAREN.fullmatch(trozo)
            if not m:
                continue
            apellido = m.group("sur")
            nombre = m.group("nom") or ""
            # La inicial ("A.") puede venir dentro del apellido capturado.
            inicial = bool(m.group("ini")) or bool(
                re.search(r"\s[A-ZÁÉÍÓÚÑÜ]\.$", apellido)
            )
            if not nombre and not inicial and not apellido.isupper():
                continue
            primera = normalizar(apellido.split()[0])
            if len(primera.strip(".")) < 2:
                continue
            if primera in _NO_APELLIDOS_OBRA or primera in _STOPWORDS:
                continue
            return len(cabeza) - len(trozo) + m.start(), apellido, nombre
        return None

    tokens = limpio.split()
    # Año con punto: "Colombres, Adolfo. 1993." / "Gonzalez de la Rocha, M. 2005."
    for patron, con_nombre in (
        (_RE_AUTOR_PUNTO, True),
        (_RE_ACRONIMO_PUNTO, False),
        (_RE_AUTOR_ESPACIO, True),
    ):
        pos = 0
        while True:
            m = patron.search(limpio, pos)
            if not m:
                break
            nombre = (m.group("nom") or "") if con_nombre else ""
            if _apellido_valido(m.group("sur"), nombre):
                if con_nombre and patron is _RE_AUTOR_ESPACIO:
                    apellido = m.group("sur")
                    fuerte = (
                        bool(m.groupdict().get("ini"))
                        or bool(re.search(rf"{_PALABRA_SIN_PUNTO}\s+[A-ZÁÉÍÓÚÑÜ]\.$", apellido))
                        or apellido.isupper()
                        or bool(re.search(rf"\s{_PARTICULA_OBRA}\s", apellido))
                        or len([p for p in nombre.split() if len(p.strip(".")) >= 3]) >= 2
                    )
                    if not fuerte:
                        pos = m.start() + 1
                        continue
                return m.start("sur"), m.group("sur"), nombre
            pos = m.start() + 1
    return None


def _cortes_de_obra(texto: str, apellido: str = "") -> list[int]:
    """Posiciones donde una entrada acumulada pasa a ser otra obra.

    Solo se busca DESPUÉS del primer año de la entrada (el de apertura): así
    una lista de coautores antes del año ("Batthyanyk., K. Cabrera, M. (2011)")
    no se parte. El autor del corte tiene que ser distinto del de apertura.
    """
    if not texto:
        return []
    primero = _ANIO_OBRA_RE.search(texto)
    if not primero:
        return []
    apertura = normalizar(apellido.split(",")[0].strip()) if apellido else ""
    cortes: list[int] = []
    for anio in _ANIO_OBRA_RE.finditer(texto, primero.end()):
        candidato = _candidato_obra(texto[: anio.start()])
        if candidato is None:
            continue
        inicio, sur, nombre = candidato
        primera = normalizar(sur.split()[0])
        if len(primera.strip(".")) < 2:
            continue
        # La obra nueva arranca después de un cierre tipográfico. Si el
        # candidato sigue a una palabra ("…Facultad de Ciencias / Económicas,
        # Rosario, 2006") es pie editorial, no un autor nuevo.
        previo_texto = texto[:inicio].rstrip()
        if previo_texto and previo_texto[-1] not in ".);:!?»\"\"'":
            continue
        # Un autor con año al final de la entrada no es otra obra: "CELS.
        # (2013)" es la fecha de la misma cita, no un título nuevo.
        cola = texto[anio.end():].lstrip()
        if not cola or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{3,}", cola):
            continue
        if primera in _NO_APELLIDOS_OBRA or primera in _STOPWORDS:
            continue
        if any(
            normalizar(palabra) in _NO_APELLIDOS_OBRA
            for palabra in nombre.split()
        ):
            continue
        if apertura and primera == apertura:
            continue
        antes = normalizar(texto[max(0, inicio - 28) : inicio])
        if re.search(r"\b(?:op\.?\s*cit|ibidem|ibídem|idem)\b", antes):
            continue
        # Coautor ("and Ryle, M.") o fuente del capítulo ("en Chomsky, N."):
        # no es una obra nueva, es parte de la misma entrada.
        previo_corto = texto[max(0, inicio - 14) : inicio]
        if re.search(r"(?:\b(?:and|y|e|&)|[,;])\s*$", previo_corto, re.IGNORECASE):
            continue
        if re.search(
            r"(?:\ben\b|editado\s+por|comp\.|coords?\.|dir\.)\s*$",
            previo_corto,
            re.IGNORECASE,
        ):
            continue
        # El número de la entrada ("2.2.") viaja con la obra nueva. Nunca un
        # número precedido por guion o dígito: "Pág. 67-73." no es "73.".
        numero = re.search(
            r"(?<![\w\-–—.])(\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}[.)])\s*$",
            texto[:inicio],
        )
        if numero:
            inicio = numero.start()
        if inicio < primero.end() + 2:
            continue
        if not cortes or inicio - cortes[-1] > 3:
            cortes.append(inicio)
    return cortes


def _copiar_metadatos(original: Cita, nueva: Cita) -> Cita:
    """Una obra separada conserva página, alcance, bloque y categoría."""
    nueva.fuente_id = original.fuente_id
    nueva.pagina = original.pagina
    nueva.alcance_nodo = dict(original.alcance_nodo)
    nueva.categoria = original.categoria
    nueva.categoria_origen = original.categoria_origen
    nueva.rotulo = original.rotulo
    nueva.confianza = original.confianza
    nueva._linea = original._linea
    nueva._bloque = original._bloque
    nueva._bloque_linea = original._bloque_linea
    nueva._bloque_texto = original._bloque_texto
    nueva._bloque_general = original._bloque_general
    nueva._marcador = list(original._marcador)
    return nueva


def _partir_obras(cita: Cita) -> list[Cita]:
    """Divide una cita acumulada en una cita por obra, sin perder texto.

    Si algún fragmento no se puede leer como cita, se devuelve la entrada
    original completa: una separación a medias perdería la entrada.
    """
    cortes = _cortes_de_obra(cita.cruda, cita.autores[0] if cita.autores else "")
    if not cortes:
        return [cita]
    fragmentos: list[str] = []
    inicio = 0
    for corte in cortes:
        fragmento = cita.cruda[inicio:corte].strip()
        if fragmento:
            fragmentos.append(fragmento)
        inicio = corte
    resto = cita.cruda[inicio:].strip()
    if resto:
        fragmentos.append(resto)
    if len(fragmentos) < 2:
        return [cita]
    nuevas: list[Cita] = []
    for fragmento in fragmentos:
        if len(fragmento) < 10:
            return [cita]
        nueva = _leer_cita(
            fragmento,
            cita.alcance,
            cita.unidad,
            cita.punto,
            alcance_mapeo=cita.alcance_mapeo,
            puntos=list(cita.puntos),
        )
        if nueva is None:
            return [cita]
        nuevas.append(_copiar_metadatos(cita, nueva))
    return nuevas


def _leer_cita(
    linea: str,
    alcance: str,
    unidad: int,
    punto: str | None,
    *,
    alcance_mapeo: str | None = None,
    puntos: list[str] | None = None,
) -> Cita | None:
    limpia = limpiar_invisibles(linea).strip().lstrip("-•*●○◦").strip()
    if len(limpia) < (10 if alcance == "INLINE" else 4):
        return None
    # El número con que el documento enumera la entrada ("2.1." o "1.") se
    # conserva en la cita y en ``numero_entrada``; solo se saltea para leer
    # autor y año.
    numero_entrada, trabajo = numero_de_entrada(limpia)
    if numero_entrada is None:
        prefijo = prefijo_entrada_numerada(limpia)
        if prefijo is not None:
            numero_entrada, trabajo = prefijo
    trabajo = trabajo.lstrip("-•*●○◦").strip()
    entrecomillada = None if alcance == "INLINE" else _separar_titulo_entrecomillado(trabajo)
    m = None if entrecomillada else _DETECTOR_CITA.search(trabajo)
    sin_coma = None if (entrecomillada or m) else _DETECTOR_CITA_SIN_COMA.match(trabajo)
    generico = False
    if entrecomillada is not None:
        apellido_bruto = ""
        nombre = ""
        hallado = _ANIO.search(trabajo)
        anio = int(hallado.group(1)) if hallado else None
        titulo = entrecomillada[0] or colapsar(trabajo)
    elif m:
        apellido_bruto = m.group(1).strip()
        nombre = m.group(2).strip()
        anio_txt = m.group(3) or m.group(4) or ""
        anio = int(anio_txt[:4]) if anio_txt[:4].isdigit() else None
        if anio is None:
            hallado = _ANIO.search(trabajo)
            anio = int(hallado.group(1)) if hallado else None
        titulo = _titulo_de_cita(trabajo, apellido_bruto, anio)
    elif sin_coma is not None:
        apellido_bruto = sin_coma.group(1).strip()
        nombre = ""
        anio = int(sin_coma.group(2)[:4])
        titulo = _titulo_de_cita(trabajo, apellido_bruto, anio)
    else:
        if alcance == "INLINE":
            return None
        hallado = _ANIO.search(trabajo)
        anio = int(hallado.group(1)) if hallado else None
        apellido_bruto = ""
        nombre = ""
        estructurada = bool(
            _PARECE_ENTRADA.match(trabajo)
            or _ENTRADA_MIXTA.match(trabajo)
            or _inicia_por_apellido_mayusculas(trabajo)
        )
        if estructurada:
            partes = re.split(r"[,:.]", trabajo, maxsplit=2)
            if len(partes) >= 2 and partes[0].strip():
                apellido_bruto = partes[0].strip()
                nombre = partes[1].strip()
                titulo = _titulo_de_cita(trabajo, apellido_bruto, anio)
            else:
                estructurada = False
        if not estructurada:
            generico = True
            titulo = colapsar(trabajo)

    apellido = apellido_canonico(apellido_bruto)
    rango = _RANGO_PAGINAS.search(trabajo)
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
        autores=[] if generico or not (apellido_bruto or nombre) else [
            f"{apellido_bruto}, {nombre}".strip(", ")
        ],
        titulo=titulo,
        anio=anio,
        paginas=(desde, hasta),
        alcance=alcance,
        alcance_mapeo=alcance_mapeo,
        puntos=list(puntos),
        numero_entrada=numero_entrada,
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


def _enumeracion_inline(linea: str) -> bool:
    """¿La línea letrada trae más ítems (b), c)...) dentro del mismo párrafo?

    Una enumeración escrita dentro del párrafo del punto es parte del título;
    solo abre subpunto cuando empieza un bloque nuevo (renglón propio tras un
    salto, viñeta o sangría explícita).
    """
    return bool(_ENUMERACION_INLINE.search(linea))


# --------------------------------------------------------------------------- #
# Gate de calidad: umbrales con nombre (ajustables sin tocar la lógica)
# --------------------------------------------------------------------------- #

MIN_VINETAS_PARA_ALERTA = 15
# Debajo de este volumen el PDF no es un documento: es una portada, una hoja
# suelta o una extracción rota. No alcanza para declarar unidades implícitas.
MIN_LINEAS_SUSTANTIVAS = 15
MIN_CARACTERES_SUSTANTIVOS = 400
PUNTOS_POR_VINETA_MINIMO = 1 / 3  # puntos esperados por cada viñeta
MAX_CODIGOS_DUPLICADOS_TOLERADOS = 1  # alerta desde 2
MAX_TITULOS_COLGADOS_TOLERADOS = 2  # alerta desde 3
MIN_UNIDADES_SOBRE_DIVISION = 6
# Medido sobre los 21 PDF del corpus: el documento sano más denso es
# 16-algoritmos con 7/9 = 0.778 unidades por página; 0.9 deja ~15% de margen y
# un documento partido (p. ej. 12 unidades en 10 páginas = 1.2) sigue cayendo.
MAX_UNIDADES_POR_PAGINA = 0.9
FACTOR_DESBALANCE = 3  # una unidad con más del triple de la mediana de las demás

_CONECTORES_COLGADOS = {
    "de", "del", "la", "las", "el", "los", "y", "o", "en", "con", "para", "por", "a",
}


def _titulo_colgado(titulo: str) -> bool:
    """¿El título termina en conector? (señal de corte por OCR o reflow)."""
    limpio = titulo.rstrip()
    if not limpio:
        return False
    ultima = limpio.split()[-1].lower().strip(".,;:")
    return ultima in _CONECTORES_COLGADOS


# --- Defectos estructurales que el gate no puede ignorar (P1) ---------------- #
#
# Un `ok` es una afirmación sobre el documento completo. Si el parser dejó un
# título vacío, un número suelto al inicio de un título, un autor dentro del
# título de una cita, dos obras fusionadas o un título mutilado, el gate tiene
# que declararlo: un lector humano lo marcaría.

_NUMERAL_TITULO = re.compile(r"^\s*(?:\(\d{1,3}\)|\d{1,3}(?:[.)]\s|\s))\S")
_AUTOR_EN_TITULO = re.compile(
    r"(?:En\s*:?\s*|editado\s+por\s+)"
    r"([A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]{1,30}),\s*"
    r"([A-ZÁÉÍÓÚÑÜ]\.|[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]{2,})"
    r"(?=\s*[.;:,)]|\s+[A-ZÁÉÍÓÚÑÜ]\.|\s*$)"
)
# Nombres de pila que en realidad son disciplinas, lugares o pie editorial:
# "En Explora, Pedagogía" no es "En Tonon, G.".
_NO_NOMBRES_TITULO = {
    "alemania", "america", "analisis", "antropologia", "argentina", "australia",
    "belgica", "biologia", "bolivia", "brasil", "canada", "chile", "china",
    "comunicacion", "cultura", "derecho", "didactica", "dinamarca", "economia",
    "educacion", "espana", "estados", "europa", "explora", "filosofia", "fisica",
    "francia", "geografia", "grecia", "historia", "holanda", "india", "inglaterra",
    "israel", "italia", "japon", "latina", "linguistica", "literatura", "matematica",
    "medicina", "mexico", "noruega", "pedagogia", "peru", "polonia", "politica",
    "portugal", "psicologia", "quimica", "revista", "reino", "rusia", "sociologia",
    "suecia", "suiza", "turquia", "unidos", "uruguay", "venezuela",
}


def _titulo_con_numeral(titulo: str) -> bool:
    """¿El título de un punto empieza con un número suelto ("04 DE ABRIL")?"""
    return bool(_NUMERAL_TITULO.match(titulo or ""))


def _titulo_con_autor(titulo: str, autores: list[str] | None) -> bool:
    """¿El título de la cita empieza con su autor o trae otro autor adentro?

    ``BORDA, Guillermo A. actualizado por…`` empieza con el autor de la
    entrada; ``… En Tonon, G. (compiladora)`` inyecta otro autor en el título.
    Una coma entre dos palabras comunes ("Bioética, Genética y Derecho") no
    es un autor, y un "autor" que es en realidad el título, la editorial o la
    disciplina de la publicación ("Pearson Educación, 2004", "En Explora,
    Pedagogía") tampoco.
    """
    limpio = (titulo or "").strip()
    if not limpio:
        return False
    apellido = (autores[0].split(",")[0].strip() if autores else "")
    # Solo un apellido simple ("BORDA", "CROVI", "Vigliarolo") puede repetirse
    # al inicio del título como autor. "Teórico- Metodológica" o "Pearson
    # Educación" son fragmentos del título, no apellidos.
    simple = bool(re.fullmatch(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü'’]{2,}", apellido))
    if simple and len(apellido) >= 3:
        inicio = re.match(
            rf"{re.escape(apellido)},\s*([A-ZÁÉÍÓÚÑÜ][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]*)",
            limpio,
            re.IGNORECASE,
        )
        if inicio and normalizar(inicio.group(1)) not in _NO_NOMBRES_TITULO:
            return True
    for hallazgo in _AUTOR_EN_TITULO.finditer(limpio):
        if normalizar(hallazgo.group(2)).strip(".") not in _NO_NOMBRES_TITULO:
            return True
    return False



def _texto_sustantivo(lineas: list[tuple[int, str]]) -> bool:
    """¿El PDF trae cuerpo suficiente para intentar parsearlo como programa?

    Se cuentan líneas con contenido real (>= 3 caracteres) y sus caracteres.
    Un documento por debajo de cualquiera de los dos umbrales no puede sostener
    unidades: fabricarlas produciría un falso verde.
    """
    utiles = [texto.strip() for _, texto in lineas if len(texto.strip()) >= 3]
    return (
        len(utiles) >= MIN_LINEAS_SUSTANTIVAS
        and sum(len(texto) for texto in utiles) >= MIN_CARACTERES_SUSTANTIVOS
    )


def _hay_desbalance(unidades: list[Unidad]) -> bool:
    """Una unidad con >3× la mediana de las demás, habiendo alguna vacía."""
    if len(unidades) < 2:
        return False
    conteos = [len(u.puntos) for u in unidades]
    if not any(c == 0 for c in conteos):
        return False
    for i, conteo in enumerate(conteos):
        otros = conteos[:i] + conteos[i + 1:]
        if conteo > FACTOR_DESBALANCE * statistics.median(otros):
            return True
    return False


def evaluar_calidad(
    unidades: list[Unidad],
    citas: list[Cita],
    rechazadas: list[dict],
    lineas: int,
    *,
    paginas: int = 0,
    vinetas: int = 0,
    codigos_duplicados: int = 0,
    titulos_colgados: int = 0,
    texto: str = "",
    unidad_implicita: bool = False,
) -> dict:
    """El motor no adivina: si el documento no encaja, lo declara."""
    motivos: list[str] = []
    if not unidades:
        return {"nivel": "fallido", "motivos": ["sin_unidades"]}

    if unidad_implicita:
        motivos.append("unidad_implicita")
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

    # Viñetas que el parser no convirtió en puntos: mucha lista, poca estructura.
    if vinetas >= MIN_VINETAS_PARA_ALERTA and total < vinetas * PUNTOS_POR_VINETA_MINIMO:
        motivos.append("vinetas_sin_convertir")
    if codigos_duplicados > MAX_CODIGOS_DUPLICADOS_TOLERADOS:
        motivos.append("codigos_punto_duplicados")
    if titulos_colgados > MAX_TITULOS_COLGADOS_TOLERADOS:
        motivos.append("titulos_cortados")
    # Sin páginas no hay densidad medible: queda solo el piso absoluto.
    tope_por_pagina = (
        paginas * MAX_UNIDADES_POR_PAGINA if paginas > 0 else MIN_UNIDADES_SOBRE_DIVISION
    )
    if len(unidades) > max(MIN_UNIDADES_SOBRE_DIVISION, tope_por_pagina):
        motivos.append("sobre_division")
    if re.search(r"BIBLIOGRAF", texto, re.IGNORECASE) and not citas:
        motivos.append("bibliografia_no_encontrada")
    if _hay_desbalance(unidades):
        motivos.append("desbalance")

    # Defectos estructurales deterministas (P1): cualquier caso alcanza para
    # que el documento deje de ser `ok`.
    puntos = [punto for u in unidades for punto in u.puntos]
    vacios = sum(1 for punto in puntos if not (punto.titulo or "").strip())
    numerales = sum(1 for punto in puntos if _titulo_con_numeral(punto.titulo or ""))
    mutilados = sum(1 for punto in puntos if _titulo_colgado(punto.titulo or ""))
    sin_titulo = sum(1 for cita in citas if not (cita.titulo or "").strip())
    autor_en_titulo = sum(
        1 for cita in citas if _titulo_con_autor(cita.titulo or "", cita.autores)
    )
    fusionadas = sum(
        1
        for cita in citas
        if _cortes_de_obra(cita.cruda, cita.autores[0] if cita.autores else "")
    )
    if vacios:
        motivos.append("punto_titulo_vacio")
    if numerales:
        motivos.append("titulo_con_numeral")
    if mutilados:
        motivos.append("titulo_mutilado")
    if sin_titulo:
        motivos.append("cita_sin_titulo")
    if autor_en_titulo:
        motivos.append("cita_con_autor_en_titulo")
    if fusionadas:
        motivos.append("obras_fusionadas")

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
        "puntos_titulo_vacio": vacios,
        "puntos_con_numeral": numerales,
        "puntos_titulo_mutilado": mutilados,
        "citas_sin_titulo": sin_titulo,
        "citas_con_autor_en_titulo": autor_en_titulo,
        "citas_obras_fusionadas": fusionadas,
    }


_TIPOS_UNIDAD_ALCANCE = {
    "unidad", "bolilla", "eje", "nucleo", "modulo", "bloque", "tema",
    "parte", "seccion", "capitulo", "guia", "taller",
}


def _texto_rotulo_compuesto(lineas: list[tuple[int, str]], idx: int) -> str:
    """Rótulo de bibliografía con las líneas partidas por la extracción.

    ``BIBLIOGRAFÍA`` / ``OBLIGATORIA`` / ``DE LA UNIDAD TEMÁTICA`` es un solo
    rótulo aunque el PDF lo haya cortado. Se unen solo líneas cortas de
    aspecto de rótulo; una cita o el texto narrativo cortan la unión.
    """
    partes = [lineas[idx][1].strip()]
    for _, texto in lineas[idx + 1 : idx + 5]:
        limpio = texto.strip()
        if not limpio:
            continue
        if len(limpio) > 60 or _DETECTOR_CITA.search(limpio) or _ANIO.search(limpio):
            break
        if not (limpio.isupper() or _ROTULO_SECCION_BIB.fullmatch(limpio)):
            break
        partes.append(limpio)
    return colapsar(" ".join(partes))


def _siguiente_es_cita(lineas: list[tuple[int, str]], idx: int) -> bool:
    """¿El sub-rótulo está seguido de citas reales (y no de narrativa)?

    Un rótulo seguido de prosa es una mención: no declara categoría ni alcance.
    Se ignoran las líneas vacías, los números de página sueltos y los
    fragmentos del mismo rótulo partido por el PDF.
    """
    for _, texto in lineas[idx + 1 :]:
        limpio = texto.strip()
        if not limpio or limpio.isdigit():
            continue
        if len(limpio) <= 40 and limpio.isupper():
            continue  # "DE LA UNIDAD TEMÁTICA": sigue el mismo rótulo
        vineta = _VINETA_BIB.match(limpio)
        if vineta is not None:
            contenido = vineta.group(1).strip()
            if not contenido:
                continue  # viñeta separadora
            if (
                _ANIO_VALIDO.search(contenido)
                or _DETECTOR_CITA.search(contenido)
                or inicia_entrada_bibliografia(contenido)
            ):
                return True
            return False
        if inicia_entrada_bibliografia(limpio) or _DETECTOR_CITA.search(limpio):
            return True
        return bool(_ANIO_VALIDO.search(limpio) and len(limpio) > 20)
    return False


def _alcance_de_rotulo(texto: str) -> tuple[str, str] | None:
    """Alcance que declara explícitamente el rótulo (si lo declara)."""
    plano = normalizar(texto)
    if _CUE_ALCANCE_CATEDRA.search(plano):
        return "catedra", "rotulo"
    if _CUE_ALCANCE_UNIDAD.search(plano):
        return "unidad", "rotulo"
    return None


def _alcance_de_marcador(marcador: list[str]) -> str:
    """Un marcador explícito de puntos fija el alcance en esos puntos."""
    if not marcador:
        return "desconocido"
    if any(not _es_codigo_decimal(codigo) for codigo in marcador):
        return "subpunto"
    return "punto"


def _alcance_por_posicion(
    linea: int, general: bool, eventos: list[dict]
) -> tuple[str, str | None]:
    """Alcance según el nodo inmediatamente anterior al bloque de citas.

    Solo se usa cuando el rótulo no declara el alcance. Nunca adivina: si no
    hay una unidad o un punto antes del bloque, el alcance es ``desconocido``.
    """
    previos = [evento for evento in eventos if evento["linea"] < linea]
    if not previos:
        return "desconocido", None
    previo = previos[-1]
    posteriores = [evento for evento in eventos if evento["linea"] > linea]
    siguiente = posteriores[0] if posteriores else None
    hay_punto_despues = any(
        evento["tipo"] in ("punto", "subpunto") for evento in posteriores
    )

    if previo["tipo"] == "unidad":
        if general and not hay_punto_despues:
            return "catedra", "posicion"
        return "unidad", "posicion"

    # El bloque está después de un punto/subpunto. Si sigue otro punto de la
    # misma unidad, la lista es de ese punto concreto; si termina la unidad,
    # pertenece a la unidad. Un rótulo "general" al final del documento es la
    # bibliografía de la cátedra.
    if (
        siguiente is not None
        and siguiente["tipo"] in ("punto", "subpunto")
        and siguiente["unidad"] == previo["unidad"]
    ):
        return ("subpunto" if previo["tipo"] == "subpunto" else "punto"), "posicion"
    if general and not hay_punto_despues:
        return "catedra", "posicion"
    return "unidad", "posicion"


def _asignar_alcance(citas: list[Cita], eventos: list[dict]) -> None:
    """Calcula ``alcance``/``alcance_origen`` después de parsear.

    Dos ejes separados: la categoría es la palabra del profesor; el alcance es
    el nivel al que aplica la lista. No se deduce una cosa de la otra.
    """
    bibliograficas = [cita for cita in citas if cita._bloque is not None]
    raices: dict[int, Cita] = {}
    for cita in bibliograficas:
        raices.setdefault(cita._bloque, cita)

    hay_marcadores = any(cita._marcador for cita in bibliograficas)
    unico = len(raices) == 1 and not hay_marcadores
    for raiz, muestra in raices.items():
        bloque = [cita for cita in bibliograficas if cita._bloque == raiz]
        texto = muestra._bloque_texto
        cue = _alcance_de_rotulo(texto)
        general = muestra._bloque_general or bool(_ROTULO_GENERAL.search(normalizar(texto)))
        for cita in bloque:
            if cita._marcador:
                cita.alcance = _alcance_de_marcador(cita._marcador)
                cita.alcance_origen = "posicion"
            elif cue is not None:
                cita.alcance, cita.alcance_origen = cue
            elif unico:
                # Un único bloque de citas, sin rótulo que declare el nivel.
                cita.alcance, cita.alcance_origen = "catedra", "posicion"
            else:
                linea = muestra._bloque_linea or cita._linea
                cita.alcance, cita.alcance_origen = _alcance_por_posicion(
                    linea, general, eventos
                )

    # Citas inline: el alcance es el nodo en el que aparecen, no un bloque.
    for cita in citas:
        if cita._bloque is not None:
            continue
        tipo = cita.alcance_nodo.get("tipo")
        if tipo == "punto":
            cita.alcance, cita.alcance_origen = "punto", "posicion"
        elif tipo == "subpunto":
            cita.alcance, cita.alcance_origen = "subpunto", "posicion"
        elif tipo in _TIPOS_UNIDAD_ALCANCE:
            cita.alcance, cita.alcance_origen = "unidad", "posicion"
        else:
            cita.alcance, cita.alcance_origen = "desconocido", None


def _membrete_repetido(paginas: list[dict]) -> set[str]:
    """Líneas de borde repetidas en varias páginas (encabezado/pie corrido)."""
    if len(paginas) < 3:
        return set()
    from collections import Counter

    bordes: Counter[str] = Counter()
    for bloque in paginas:
        propias = [
            linea.strip()
            for linea in sanear_ocr(bloque.get("texto", ""))
            if linea.strip()
        ]
        for linea in propias[:4] + propias[-4:]:
            if len(linea) < 8 or _SOLO_NUMERO.fullmatch(linea):
                continue
            bordes[normalizar(linea)] += 1
    umbral = max(3, round(len(paginas) * 0.5))
    return {texto for texto, veces in bordes.items() if veces >= umbral}


_EJE_UNIDAD = re.compile(r"^\s*eje\s+de\s+la\s+unidad\s*:\s*(.+)$", re.IGNORECASE)


_META_ETIQUETA = re.compile(
    r"^\s*(?:UNIVERSIDAD|FACULTAD|DEPARTAMENTO|LICENCIATURA|CARRERA"
    r"|PROGRAMA\s+DE\s+(?:ESTUDIO|EXAMEN|ASIGNATURA|LA\s+ASIGNATURA)"
    r"|CURSO|DESPLIEGUE|REGIMEN|PLAN\s+DE\s+ESTUDIOS?|CR[EÉ]DITO\s+HORARIO"
    r"|CARGA\s+HORARIA|HORARIOS?(?:\s+DE\s+[^:]+)?|EQUIPO\s+C[AÁ]TEDRA"
    r"|A[ÑN]O(?:\s+LECTIVO)?|VIGENCIA)\s*[:.]",
    re.IGNORECASE,
)


def _en_bloque_metadatos(lineas: list[tuple[int, str]], idx: int) -> bool:
    """¿La línea está dentro de un bloque de etiquetas de portada?

    No depende del número de página: un programa de dos páginas puede tener
    ``NÚCLEO I`` en la primera hoja y ser una unidad legítima. La señal es
    estructural: la línea está entre dos etiquetas de metadatos con valor
    (``PLAN DE ESTUDIOS: ...`` / ``CRÉDITO HORARIO: ...``), como un campo más
    de la ficha de portada.
    """
    def etiqueta_cercana(paso: int) -> bool:
        j = idx + paso
        vistos = 0
        while 0 <= j < len(lineas) and vistos < 2:
            texto = lineas[j][1].strip()
            if texto:
                vistos += 1
                if _META_ETIQUETA.match(texto):
                    return True
            j += paso
        return False

    return etiqueta_cercana(-1) and etiqueta_cercana(1)


_TOKEN_TITULO_CONTENEDOR = re.compile(
    r"^\s*(?P<token>[IVXLCDM]{1,6}|\d{1,2}|[A-Z])(?:\s*[.:\-–—)]\s*|\s+)"
    r"(?P<titulo>\S.*)$"
)


def parsear(paginas: list[dict], fuente_id: str = "F01") -> dict:
    """paginas: [{"pagina": 1, "texto": "..."}] en orden."""
    membrete = _membrete_repetido(paginas)
    lineas: list[tuple[int, str]] = []
    for bloque in paginas:
        for linea in sanear_ocr(bloque.get("texto", "")):
            if (
                linea.strip()
                and not _PIE_PAGINA.fullmatch(linea)
                and normalizar(linea) not in membrete
            ):
                lineas.append((bloque["pagina"], linea))
    desfase_folio = _desplazamiento_de_folio(lineas)
    folios = _indices_de_folio(lineas, desfase_folio)

    tiene_contenedores = any(
        _MACRO.fullmatch(linea.strip()) or _marca_contenedor_sola(linea) is not None
        for _, linea in lineas
    )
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
        siguientes = [
            texto.strip()
            for pos, (_, texto) in enumerate(lineas)
            if pos > idx and pos not in folios and texto.strip()
        ][:2]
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
    # Última cita inline, para unir líneas de continuación (una editorial o
    # el rango de páginas partido por el ancho del PDF).
    ultima_inline: Cita | None = None
    ultima_inline_idx = -10
    estado = "PREAMBULO"
    marca_contenedor_pendiente: str | None = None
    unidad: Unidad | None = None
    punto: Punto | None = None
    subpunto: dict | None = None
    nodo_abierto: dict | None = None
    acumulador: _Acumulador | None = None
    pagina_actual = 1
    estilo = "UNIDADES_ESTANDAR"
    # Nodos estructurales con su línea real. El alcance de la bibliografía se
    # decide por posición contra esta lista, no por parecido de palabras.
    eventos: list[dict] = []

    def registrar_nodo(tipo: str, codigo: str, linea: int, numero_unidad: int) -> None:
        if linea <= 0:
            return
        eventos.append(
            {"tipo": tipo, "codigo": codigo, "linea": linea, "unidad": numero_unidad}
        )

    def cerrar_item() -> None:
        nonlocal acumulador
        if acumulador is not None:
            _finalizar_item(acumulador)
            acumulador = None

    def abrir_item(tipo: str, ref: object, texto: str, *, vineta: bool = False) -> None:
        nonlocal acumulador
        cerrar_item()
        acumulador = _Acumulador(tipo, ref, [texto] if texto else [], vineta)

    def nodo_unidad_de(u: Unidad | None) -> dict:
        if u is None:
            return {"tipo": "general", "codigo": None}
        return {"tipo": u.tipo_contenedor, "codigo": str(u.numero)}

    def nodo_actual() -> dict:
        return dict(nodo_abierto) if nodo_abierto else {"tipo": "general", "codigo": None}

    def anotar_cuerpo(texto: str) -> None:
        """Texto que ya no es título: cuerpo del punto o de la unidad."""
        if punto is not None:
            punto.contenido = colapsar(f"{punto.contenido} {texto}")
            punto.conceptos.extend(_separar_temas(texto))
        elif unidad is not None:
            unidad.cuerpo = colapsar(f"{unidad.cuerpo} {texto}")

    def nuevo_punto_libre(texto: str, linea: int = 0, *, vineta: bool = False) -> Punto:
        nonlocal punto, nodo_abierto
        codigo = f"{unidad.numero}.{len(unidad.puntos) + 1}" if unidad else "1.1"
        punto = Punto(codigo, "", pagina_actual, "")
        if unidad is not None:
            unidad.puntos.append(punto)
        nodo_abierto = {"tipo": "punto", "codigo": codigo}
        registrar_nodo("punto", codigo, linea, unidad.numero if unidad else 0)
        abrir_item("libre", punto, texto, vineta=vineta)
        return punto

    # Puntos cuyo número pertenece a una unidad que todavía no apareció: el PDF
    # pone el encabezado de la unidad después de su lista de contenidos.
    pendientes: dict[int, list[Punto]] = {}

    def unidad_por_numero(numero: int) -> Unidad | None:
        for u in unidades:
            if u.numero == numero:
                return u
        return None

    def abrir_punto_cruzado(codigo: str, texto: str, linea: int = 0) -> Punto:
        """Abre un punto en la unidad que declara su código, no en la actual."""
        nonlocal punto, nodo_abierto
        mayor = int(codigo.split(".")[0])
        destino = unidad_por_numero(mayor)
        cerrar_item()
        p = Punto(codigo, "", pagina_actual, "")
        if destino is not None:
            destino.puntos.append(p)
        else:
            pendientes.setdefault(mayor, []).append(p)
        punto = p
        nodo_abierto = {"tipo": "punto", "codigo": codigo}
        registrar_nodo("punto", codigo, linea, mayor)
        abrir_item("punto", p, texto)
        return p

    def nuevo_subpunto(codigo: str, texto: str, linea: int = 0) -> dict:
        nonlocal subpunto, nodo_abierto
        subpunto = {
            "codigo": codigo,
            "titulo": "",
            "pagina": pagina_actual,
            "contenido": "",
            "conceptos": [],
            "bibliografia": [],
            "titulo_largo": False,
        }
        if punto is not None:
            punto.subpuntos.append(subpunto)
        nodo_abierto = {"tipo": "subpunto", "codigo": codigo}
        registrar_nodo("subpunto", codigo, linea, unidad.numero if unidad else 0)
        abrir_item("subpunto", subpunto, texto)
        return subpunto

    def nueva_unidad(
        numero: int,
        etiqueta: str,
        titulo: str,
        pagina: int,
        implicita: bool = False,
        tipo: str = "unidad",
        linea: int = 0,
    ) -> Unidad:
        nonlocal unidad, nodo_abierto
        u = Unidad(numero, titulo or etiqueta, etiqueta, pagina, implicita, tipo_contenedor=tipo)
        u.puntos.extend(pendientes.pop(numero, []))
        unidades.append(u)
        nodo_abierto = nodo_unidad_de(u)
        registrar_nodo("unidad", str(numero), linea, numero)
        return u


    # Bibliografía: las entradas ocupan varias líneas en el PDF. Se acumulan.
    bib_buffer: list[str] = []
    # La última línea acumulada es el folio de la página: si la entrada termina
    # ahí, el volcado la quita. En medio de la entrada se conserva, porque un
    # número solo puede ser la página de la obra citada.
    bib_cola_folio = False
    bib_pagina = 1
    bib_alcance = "UNIDAD"
    bib_unidad = 0
    bib_puntos: list[str] = []
    # Nodo exacto al que se ancla la bibliografía en curso.
    bib_nodo: dict = {"tipo": "general", "codigo": None}
    # Categoría que declara el rótulo de la lista en curso.
    bib_categoria: str | None = None
    # Texto original del sub-rótulo vigente (evidencia de la categoría).
    bib_rotulo: str | None = None
    # Bloque de citas para el eje de alcance. Un bloque empieza con un rótulo
    # de bibliografía; los marcadores de punto no abren bloque, lo precisan.
    bib_bloque = 0
    bib_bloque_linea: int | None = None
    bib_bloque_texto = ""
    bib_bloque_general = False
    bib_marcador: list[str] = []
    # Puntos que declara la entrada en curso (prefijo "2.1." delante de la
    # cita). Manda sobre el marcador de bloque: la entrada dice a qué punto va.
    bib_entrada_puntos: list[str] = []
    bib_inicio_idx = 0
    # La entrada nació de una viñeta que cortó la anterior: es una entrada por
    # estructura, aunque no traiga año ("RED INTERUNIVERSITARIA… (RICCAP)").
    bib_forzada = False
    # Anexo documental: cada fuente es una entrada, aunque no tenga autor-año.
    bib_anexo = False
    # Cantidad de entradas ya volcadas: distingue la prosa de apertura de la de
    # cierre (el párrafo final del programa no es parte de ninguna cita).
    bib_vistas = 0

    def abrir_bloque(linea_idx: int, texto: str, *, general: bool = False) -> None:
        nonlocal bib_bloque, bib_bloque_linea, bib_bloque_texto, bib_bloque_general, bib_marcador
        bib_bloque += 1
        bib_bloque_linea = linea_idx
        bib_bloque_texto = _texto_rotulo_compuesto(lineas, linea_idx)
        bib_bloque_general = general
        bib_marcador = []

    def marcar_puntos(puntos: list[str]) -> None:
        nonlocal bib_marcador
        bib_marcador = list(puntos)

    def volcar_bib() -> None:
        nonlocal bib_buffer, bib_vistas, bib_entrada_puntos, bib_forzada, bib_cola_folio
        if bib_cola_folio and bib_buffer:
            # El folio cerró la entrada: no es parte de la cita.
            bib_buffer.pop()
        bib_cola_folio = False
        if not bib_buffer:
            bib_entrada_puntos = []
            return
        bloque = unir_lineas_bibliografia(bib_buffer)
        bib_buffer = []
        entrada_puntos = bib_entrada_puntos
        bib_entrada_puntos = []
        forzada = bib_forzada
        bib_forzada = False
        if not bloque:
            return
        parece = inicia_entrada_bibliografia(bloque)
        if len(bloque) < 12 and not (parece or forzada):
            return
        tiene_anio = bool(_ANIO_VALIDO.search(bloque))
        if not tiene_anio and not parece and not forzada:
            rechazadas.append({"pagina": bib_pagina, "cruda": bloque, "motivo": "no_es_cita"})
            return
        if entrada_puntos:
            alcance_mapeo, puntos = "punto", list(entrada_puntos)
            nodo = {"tipo": "punto", "codigo": puntos[0] if puntos else None}
            categoria = bib_categoria
        elif bib_alcance == "GENERAL" or bib_nodo.get("tipo") == "general":
            alcance_mapeo, puntos = "general", []
            nodo = {"tipo": "general", "codigo": None}
            categoria = bib_categoria
        elif bib_puntos:
            alcance_mapeo, puntos = "punto", list(bib_puntos)
            nodo = {"tipo": "punto", "codigo": puntos[0] if puntos else None}
            categoria = bib_categoria
        else:
            tipo_nodo = bib_nodo.get("tipo", "general")
            codigo_nodo = bib_nodo.get("codigo")
            if tipo_nodo in ("punto", "subpunto"):
                alcance_mapeo, puntos = "punto", ([codigo_nodo] if codigo_nodo else [])
            else:
                alcance_mapeo, puntos = "unidad", []
            nodo = {"tipo": tipo_nodo, "codigo": codigo_nodo}
            categoria = bib_categoria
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
        cita.alcance_nodo = nodo
        cita.categoria = categoria
        cita.categoria_origen = "literal" if categoria is not None else None
        cita.rotulo = bib_rotulo if categoria is not None else None
        cita.confianza = "alta" if tiene_anio else "baja"
        cita._linea = bib_inicio_idx
        cita._bloque = bib_bloque or None
        cita._bloque_linea = bib_bloque_linea
        cita._bloque_texto = bib_bloque_texto
        cita._bloque_general = bib_bloque_general
        cita._marcador = list(entrada_puntos or bib_marcador)
        citas.extend(_partir_obras(cita))
        bib_vistas += 1

    # Unidad vigente por línea: alimenta la verificación de cobertura
    # (ninguna línea con contenido se pierde en silencio).
    unidades_por_linea: dict[int, int | None] = {}

    for idx, (pagina, cruda) in enumerate(lineas):
        linea = cruda.strip()
        pagina_actual = pagina
        linea_previa = lineas[idx - 1][1].strip() if idx else ""
        linea_siguiente = lineas[idx + 1][1].strip() if idx + 1 < len(lineas) else ""
        unidades_por_linea[idx] = unidad.numero if unidad is not None else None

        # Folio de la página: no abre punto, unidad ni cita. Si cae en medio de
        # una entrada de bibliografía se conserva (puede ser la página de la
        # obra citada); el volcado lo quita si queda en el borde de la cita.
        if idx in folios:
            inline_abierta = (
                ultima_inline is not None
                and ultima_inline_idx == idx - 1
                and separar_prefijo_bibliografia(linea) is None
                and not es_entrada_numerada(linea)
                and continua_cita_abierta(ultima_inline.cruda, linea)
            )
            if inline_abierta:
                # Cita inline partida por el salto de página: el folio queda en
                # el medio (el flujo de continuación de más abajo lo absorbe).
                pass
            elif bib_buffer and estado in ("BIB_UNIDAD", "BIB_GENERAL"):
                bib_buffer.append(linea)
                bib_cola_folio = True
                continue
            else:
                continue

        # Bibliografía general
        if _BIB_GENERAL.fullmatch(linea):
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            estado = "BIB_GENERAL"
            punto = None
            subpunto = None
            bib_puntos = []
            bib_nodo = {"tipo": "general", "codigo": None}
            bib_categoria = categoria_de_rotulo(linea)
            bib_rotulo = texto_de_rotulo(linea) if bib_categoria else None
            abrir_bloque(idx, linea, general=True)
            continue

        # Rótulo CALIFICADO ("Bibliografía específica", "de la unidad",
        # "complementaria"...): el calificador manda. La lista pertenece a la
        # unidad (o al contenedor en curso), nunca al último punto abierto.
        if _BIB_CALIFICADA.fullmatch(linea) and estado != "BIB_GENERAL":
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            estado = "BIB_UNIDAD"
            bib_anexo = False
            punto = None
            subpunto = None
            bib_puntos = []
            bib_nodo = nodo_unidad_de(unidad)
            bib_categoria = categoria_de_rotulo(linea)
            bib_rotulo = texto_de_rotulo(linea) if bib_categoria else None
            abrir_bloque(idx, linea)
            continue

        # Rótulo suelto (posible rótulo partido por la extracción del PDF).
        # En mayúsculas es el rótulo de la unidad (o de la bibliografía general);
        # si ya estamos leyendo bibliografía, abre una lista nueva: el rótulo
        # del PDF no alcanza para heredar la categoría anterior.
        if _BIB_SOLA.fullmatch(linea):
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            es_general = idx in bib_general_idx
            abrir_bloque(idx, linea, general=es_general)
            bib_categoria = None
            bib_rotulo = None
            if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
                bib_puntos = []
                continue
            estado = "BIB_GENERAL" if es_general else "BIB_UNIDAD"
            punto = None
            subpunto = None
            bib_puntos = []
            bib_nodo = (
                {"tipo": "general", "codigo": None} if es_general else nodo_unidad_de(unidad)
            )
            continue

        # Celda de cronograma «Temas 20 a 36»: no es un encabezado de tema,
        # es un rango de la tabla. Evita unidades fantasma.
        if re.match(r"^\s*TEMAS?\s+\d+\s*(?:a|al|-|–|—)\s*\d+", linea, re.IGNORECASE):
            continue

        # Macro-contenedor (tabla CONTENEDORES)
        m = _MACRO.fullmatch(linea)
        if m:
            nombre = m.group("nombre")
            titulo = limpiar_titulo(m.group(3))
            # PARTE / SECCIÓN / CAPÍTULO son contenedores débiles: aparecen en reglamentos
            # y resoluciones. Solo valen como unidad si traen título propio.
            if es_contenedor_debil(nombre) and not (
                titulo and titulo[0].isupper() and len(titulo) >= 3
            ):
                m = None
        if m is not None and _en_bloque_metadatos(lineas, idx):
            # Un campo "NÚCLEO ..." entre etiquetas de portada (plan de
            # estudios, crédito horario) es parte de la ficha de metadatos.
            continue
        if m is not None:
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            tipo = tipo_contenedor(nombre)
            token = m.group(2)
            numero = a_entero(token, len(unidades) + 1)
            etiqueta = f"{nombre.upper()} {token.upper()}"
            estilo = nombre.upper()
            unidad = nueva_unidad(numero, etiqueta, "", pagina, tipo=tipo, linea=idx)
            punto = None
            subpunto = None
            bib_puntos = []
            bib_nodo = nodo_unidad_de(unidad)
            bib_categoria = None
            bib_rotulo = None
            estado = "CABECERA_UNIDAD"
            bib_anexo = False
            abrir_item("unidad", unidad, titulo)
            continue

        # Contenedor letrado ("A - Introducción"): familia detectada por pre-scan.
        if familia_letras:
            ml = _LETRA_UNIDAD.fullmatch(linea)
            if ml and len(ml.group(2)) < 100:
                cerrar_item()
                if bib_buffer:
                    volcar_bib()
                letra, titulo = ml.group(1), limpiar_titulo(ml.group(2))
                numero = a_entero(letra, len(unidades) + 1)
                unidad = nueva_unidad(
                    numero, f"SECCIÓN {letra}", "", pagina, tipo="seccion", linea=idx
                )
                punto = None
                subpunto = None
                bib_puntos = []
                bib_nodo = nodo_unidad_de(unidad)
                bib_categoria = None
                bib_rotulo = None
                estado = "CONTENIDOS"
                estilo = "SECCIONES_LETRADAS"
                abrir_item("unidad", unidad, titulo)
                continue

        # Bibliografía del último nodo abierto ("Bibliografía:", "Lecturas:").
        mb = _BIB_UNIDAD.fullmatch(linea)
        if mb and estado != "BIB_GENERAL":
            es_rotulo = es_rotulo_bibliografia_unidad(linea)
            if not es_rotulo:
                # "2. Fuentes de información, necesidad…" u otro contenido que
                # empieza como un rótulo: sigue su curso normal.
                mb = None
        if mb is not None and estado != "BIB_GENERAL":
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            # Un rótulo numerado de sección («3. Bibliografía…», «4.
            # Bibliografía») es la bibliografía general del documento; un
            # rótulo sin número dentro de una unidad es la de esa unidad.
            general = bool(_BIB_NUMERADA_GENERAL.match(linea))
            bib_nodo = (
                {"tipo": "general", "codigo": None}
                if general
                else (nodo_actual() if estado != "BIB_UNIDAD" else bib_nodo)
            )
            bib_categoria = categoria_de_rotulo(linea)
            bib_rotulo = texto_de_rotulo(linea) if bib_categoria else None
            abrir_bloque(idx, linea, general=general)
            estado = "BIB_GENERAL" if general else "BIB_UNIDAD"
            bib_puntos = []
            punto = None
            subpunto = None
            continue

        # Bloque de objetivos: sección que el motor NO extrae. No abre
        # punto, no produce citas y no contamina el cuerpo de la unidad. Se
        # saltea hasta el próximo "Contenidos Temáticos:", bibliografía o
        # unidad (esos pasos ya se resolvieron arriba). Va antes de CONTENIDOS
        # y del cierre de bibliografía porque "OBJETIVOS" es también un rótulo
        # de cierre y porque una columna "CONTENIDO" no debe reabrir contenido.
        if es_bloque_objetivos(linea):
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            estado = "OBJETIVOS"
            punto = None
            subpunto = None
            continue

        if estado == "OBJETIVOS":
            etiqueta_contenidos = normalizar(linea).strip(" .:")
            if _CONTENIDOS_TEMATICOS.fullmatch(linea) or (
                unidad is not None
                and _CONTENIDOS.fullmatch(linea)
                and (
                    linea.strip().endswith(":")
                    or etiqueta_contenidos.startswith("contenidos")
                )
            ):
                cerrar_item()
                estado = "CONTENIDOS"
                punto = None
                subpunto = None
                continue
            texto_objetivos = _texto_sin_codigo(linea)
            if re.match(r"^\s*OBJETIVOS?\b", texto_objetivos, re.IGNORECASE):
                # Subencabezados del propio bloque ("OBJETIVOS GENERALES",
                # "OBJETIVOS ESPECÍFICOS DE LA UNIDAD"): se saltean.
                continue
            if es_encabezado_seccion(texto_objetivos):
                # Otra sección del documento cierra el bloque de objetivos.
                estado = "CABECERA_UNIDAD" if unidad is not None else "PREAMBULO"
                continue
            if _codigo_y_resto(linea) is None:
                # Viñetas y prosa del bloque: se saltean.
                continue
            # Un ítem temático numerado cierra el bloque: el documento volvió a
            # una lista de contenidos. Antes de la primera unidad se vuelve al
            # preámbulo (no se inventa una unidad para un subtítulo suelto).
            estado = "CABECERA_UNIDAD" if unidad is not None else "PREAMBULO"

        # Bloque CONTENIDOS (nunca después de cerrar la bibliografía: la
        # columna "CONTENIDO" de un cronograma no reabre contenidos).
        if (
            unidad is not None
            and estado != "POST_BIB"
            and (_CONTENIDOS.fullmatch(linea) or _CONTENIDOS_TEMATICOS.fullmatch(linea))
        ):
            cerrar_item()
            estado = "CONTENIDOS"
            punto = None
            subpunto = None
            continue

        # «Anexo documental»: fuentes normativas; cada renglón es una entrada
        # y la categoría es ampliatoria. Va antes del cierre administrativo.
        if _ANEXO_BIB.fullmatch(linea):
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            bib_anexo = True
            estado = "BIB_UNIDAD"
            punto = None
            subpunto = None
            bib_puntos = []
            bib_unidad = unidad.numero if unidad is not None else 0
            bib_nodo = (
                nodo_unidad_de(unidad)
                if unidad is not None
                else {"tipo": "general", "codigo": None}
            )
            bib_alcance = "UNIDAD" if unidad is not None else "GENERAL"
            bib_categoria = "ampliatoria"
            bib_rotulo = linea.strip()
            abrir_bloque(idx, linea)
            continue

        # ¿Empieza el bloque administrativo? La bibliografía se cierra acá.
        if (
            estado in ("BIB_UNIDAD", "BIB_GENERAL")
            and _CIERRE_BIB.match(linea)
            and es_cierre_bibliografia(linea)
        ):
            cerrar_item()
            volcar_bib()
            estado = "POST_BIB"
            punto = None
            subpunto = None
            bib_categoria = None
            bib_rotulo = None
            continue

        if estado == "POST_BIB":
            continue

        # Marca de contenedor sola ("UNIDAD", "NÚCLEO", "BOLILLA"...) leída en
        # la línea anterior: el título está en esta línea. Es estructura
        # documental, no una prohibición ni una lista cerrada de formatos.
        if marca_contenedor_pendiente is not None and linea:
            nombre = marca_contenedor_pendiente
            marca_contenedor_pendiente = None
            token_match = _TOKEN_TITULO_CONTENEDOR.match(linea)
            if token_match:
                token = token_match.group("token")
                titulo = limpiar_titulo(token_match.group("titulo"))
                numero = a_entero(token, len(unidades) + 1)
                etiqueta = f"{nombre.upper()} {token.upper()}"
            else:
                numero = len(unidades) + 1
                titulo = limpiar_titulo(linea)
                etiqueta = f"{nombre.upper()} {numero}"
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            tipo = tipo_contenedor(nombre)
            estilo = nombre.upper()
            unidad = nueva_unidad(numero, etiqueta, "", pagina, tipo=tipo, linea=idx)
            punto = None
            subpunto = None
            bib_puntos = []
            bib_nodo = nodo_unidad_de(unidad)
            bib_categoria = None
            bib_rotulo = None
            estado = "CABECERA_UNIDAD"
            bib_anexo = False
            abrir_item("unidad", unidad, titulo)
            continue

        m_sola = _marca_contenedor_sola(linea)
        if m_sola is not None and _MACRO.fullmatch(linea) is None:
            previo_tabla = lineas[idx - 1][1].strip() if idx else ""
            siguiente_tabla = lineas[idx + 1][1].strip() if idx + 1 < len(lineas) else ""
            # Una celda de cronograma ("3 / GUIA / PRACTICA") no es una marca
            # de contenedor: la estructura de tabla manda sobre la palabra.
            es_celda_tabla = bool(
                re.fullmatch(r"\d{1,3}", previo_tabla)
                and normalizar(siguiente_tabla)
                in {"practica", "teoria", "clase", "actividad", "horario"}
            )
            if not es_celda_tabla:
                marca_contenedor_pendiente = m_sola
                continue

        # Sección administrativa terminal ("8. ASIGNACIÓN DE TAREAS"): todo lo
        # que sigue (roles del equipo, firmas) no son puntos curriculares.
        if _ASIGNACION_TAREAS.match(linea):
            cerrar_item()
            if bib_buffer:
                volcar_bib()
            estado = "POST_BIB"
            punto = None
            subpunto = None
            continue

        # Encabezado de sección: el documento numera sus secciones con el
        # mismo esquema que los puntos ("3. ORGANIZACIÓN…", "2.1. OBJETIVOS…").
        # Un encabezado en MAYÚSCULAS no abre punto; el código tampoco es el de
        # la unidad en curso, así que no puede ser un punto suyo.
        seccion = _codigo_y_resto(linea)
        if seccion is not None and _es_seccion_fuera_de_unidad(seccion[0], unidad):
            if es_encabezado_seccion(seccion[1]):
                cerrar_item()
                if bib_buffer:
                    volcar_bib()
                if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
                    # La sección administrativa cierra la bibliografía: la
                    # prosa que sigue no es una cita.
                    estado = "POST_BIB"
                punto = None
                subpunto = None
                continue

        # Un código al comienzo de una línea de bibliografía. Si detrás del
        # código viene una entrada ("APELLIDO, N. (año)"), el número es una
        # referencia al punto y se descarta: la línea es la entrada, nunca un
        # punto. Si viene un título temático, el código abre el punto siguiente
        # y cierra la lista.
        if (
            estado in ("BIB_UNIDAD", "BIB_GENERAL")
            and unidad is not None
            and prefijo_entrada_numerada(linea) is None
        ):
            referencia = _partes_entrada_numerada(linea)
            if referencia is not None:
                codigos, _ = referencia
                volcar_bib()
                bib_entrada_puntos = list(codigos)
                bib_nodo = {"tipo": "punto", "codigo": codigos[0]}
                bib_unidad = int(codigos[0].split(".")[0])
                bib_alcance = "GENERAL" if estado == "BIB_GENERAL" else "UNIDAD"
                bib_pagina = pagina
                # El número se conserva en el texto: es información del
                # documento. La entrada se abre acá y sigue en las líneas
                # siguientes hasta el próximo autor o rótulo.
                bib_buffer = [linea]
                bib_cola_folio = False
                continue
            corte = _DECIMAL.fullmatch(linea)
            if corte:
                if (
                    not _MARCADOR_PUNTOS.fullmatch(linea)
                    and int(corte.group(1).split(".")[0]) == unidad.numero
                ):
                    volcar_bib()
                    estado = "CUERPO_PUNTO"
                    punto = None
                    subpunto = None
                    bib_puntos = []
            else:
                ordinal = _ORDINAL.fullmatch(linea)
                token = (ordinal.group(1) or ordinal.group(2)) if ordinal else ""
                if token and a_entero(token, 0) == len(unidad.puntos) + 1:
                    volcar_bib()
                    estado = "CUERPO_PUNTO"
                    punto = None
                    subpunto = None
                    bib_puntos = []

        # Sub-rótulos de categoría dentro del bloque ("GENERAL", "ESPECIAL",
        # "Bibliografía específica", "Bibliografía Adicional"...). Cambian la
        # categoría de las citas siguientes hasta el próximo sub-rótulo o el fin
        # del bloque. La palabra del documento manda, aunque sea desconocida.
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            subrotulo = rotulo_de_categoria(linea, linea_previa, linea_siguiente)
            if subrotulo is not None:
                volcar_bib()
                # Un rótulo seguido de prosa es una mención: no declara nada.
                # Un rótulo "Bibliografía <X>" ya tiene forma inequívoca.
                prefijado = bool(
                    _PREFIJO_CATEGORIA_BIB.match(normalizar(texto_de_rotulo(linea)))
                )
                if prefijado or _siguiente_es_cita(lineas, idx):
                    bib_categoria, bib_rotulo = subrotulo
                continue
            # Rótulo de ALCANCE ("DE LA UNIDAD TEMÁTICA", "Punto 3"): no toca la
            # categoría; se suma al texto del bloque para calcular el alcance.
            if es_rotulo_alcance_bibliografia(linea, linea_previa, linea_siguiente):
                bib_bloque_texto = colapsar(f"{bib_bloque_texto} {texto_de_rotulo(linea)}")
                continue
            if estado == "BIB_GENERAL" and es_titulo_general(linea):
                continue
            if len(linea) < 65 and not _DETECTOR_CITA.search(linea):
                if _SUB_COMPLEMENTARIA.search(linea) or _SUB_OBLIGATORIA.search(linea):
                    continue

        # Marcador explícito de punto: "1.1.", "1.1. y 1.2.", "Punto 1.2".
        # Las citas que siguen pertenecen a esos puntos hasta el próximo marcador.
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            marcador = _MARCADOR_PUNTOS.fullmatch(linea)
            if marcador:
                volcar_bib()
                bib_puntos = _CODIGO_EN_MARCADOR.findall(marcador.group("codes"))
                marcar_puntos(bib_puntos)
                bib_nodo = (
                    {"tipo": "punto", "codigo": bib_puntos[0]}
                    if bib_puntos
                    else {"tipo": "general", "codigo": None}
                )
                continue

        # Bibliografía: se acumula UNA entrada por vez. La entrada empieza
        # con APELLIDO EN MAYÚSCULAS / rótulo de obra y termina cuando empieza
        # la siguiente: NO se corta cada 4 líneas ni se parte por una coma
        # interna ("Olaciregui, TEA…", "Rubinzal Culzoni, Santa Fe…").
        if estado in ("BIB_UNIDAD", "BIB_GENERAL"):
            alcance = "GENERAL" if estado == "BIB_GENERAL" else "UNIDAD"
            numero = unidad.numero if (alcance == "UNIDAD" and unidad) else 0
            if bib_anexo:
                previo_anexo = unir_lineas_bibliografia(bib_buffer) if bib_buffer else ""
                if (
                    previo_anexo
                    and not _INICIA_FUENTE_ANEXO.match(linea)
                    and (not _entrada_cerrada(previo_anexo) or linea[:1].islower())
                ):
                    bib_buffer.append(linea)
                    bib_cola_folio = False
                    continue
                if bib_buffer:
                    volcar_bib()
                bib_pagina = pagina
                bib_alcance, bib_unidad = alcance, numero
                bib_entrada_puntos = []
                bib_forzada = True
                bib_buffer = [linea]
                bib_cola_folio = False
                continue
            texto_entrada = linea
            previo = unir_lineas_bibliografia(bib_buffer) if bib_buffer else ""
            if es_rotulo_administrativo(linea) and (
                not bib_buffer
                or linea.strip().endswith(":")
                or len(linea.split()) <= 2
            ):
                # Rótulo de la sección administrativa: cierra la bibliografía
                # y la prosa que sigue no se cita.
                if bib_buffer:
                    volcar_bib()
                estado = "POST_BIB"
                continue
            if (
                _PROSA_FIN_BIB.match(linea)
                and bib_vistas > 0
                and (not bib_buffer or _entrada_cerrada(previo))
            ):
                volcar_bib()
                estado = "POST_BIB"
                continue
            numero_bib = prefijo_entrada_numerada(linea)
            vineta = _VINETA_BIB.match(linea)
            if vineta is not None:
                contenido = limpiar_invisibles(vineta.group(1)).strip()
                if not contenido:
                    # Viñeta sola: separador entre entradas.
                    volcar_bib()
                    continue
                texto_entrada = contenido
            if _ROTULO_SECCION_BIB.fullmatch(linea):
                volcar_bib()
                continue
            entrecomillada = _inicia_entrecomillada(texto_entrada)
            if bib_buffer:
                cortar = False
                if numero_bib is not None:
                    # Cada número de entrada corta la anterior.
                    cortar = True
                elif vineta is not None:
                    cortar = _parece_entrada_vineta(texto_entrada) or (
                        _entrada_cerrada(previo)
                        and bool(texto_entrada[:1].isupper())
                        and not es_continuacion_bibliografia(texto_entrada)
                    )
                elif entrecomillada and _entrada_cerrada(previo):
                    cortar = True
                elif inicia_entrada_bibliografia(texto_entrada, previo):
                    cortar = True
                if cortar:
                    volcar_bib()
            if not bib_buffer:
                bib_pagina = pagina
                bib_alcance, bib_unidad = alcance, numero
                codigo_nodo = str(bib_nodo.get("codigo") or "")
                if bib_nodo.get("tipo") in ("punto", "subpunto") and codigo_nodo[:1].isdigit():
                    # La lista cuelga de un punto de otra unidad (el encabezado
                    # de esa unidad puede venir después).
                    bib_unidad = int(codigo_nodo.split(".")[0])
                bib_entrada_puntos = []
                if numero_bib is not None:
                    bib_forzada = True
                elif vineta is not None:
                    bib_forzada = bool(
                        _parece_entrada_vineta(texto_entrada)
                        or _ANIO_VALIDO.search(texto_entrada)
                        or _inicia_entrecomillada(texto_entrada)
                    )
                elif entrecomillada and _entrada_cerrada(previo):
                    bib_forzada = True
                else:
                    bib_forzada = False
            bib_buffer.append(texto_entrada)
            bib_cola_folio = False
            continue

        # Entrada de bibliografía enumerada fuera de un bloque de
        # bibliografía ("3.5. Batthyanyk…"). Se abre el mismo acumulador para
        # que las líneas siguientes se unan y la entrada no se corte.
        if estado not in ("BIB_UNIDAD", "BIB_GENERAL"):
            referencia = separar_prefijo_bibliografia(linea)
            if referencia is not None:
                codigos, _ = referencia
                cerrar_item()
                if bib_buffer:
                    volcar_bib()
                bib_alcance = "UNIDAD"
                bib_unidad = int(codigos[0].split(".")[0])
                bib_nodo = {"tipo": "punto", "codigo": codigos[0]}
                bib_entrada_puntos = list(codigos)
                bib_pagina = pagina
                bib_buffer = [linea]
                bib_cola_folio = False
                bib_categoria = None
                bib_rotulo = None
                estado = "BIB_UNIDAD"
                continue

        # Límites de ítem: etiquetas administrativas o de sección.
        # Cortan cualquier párrafo-título abierto (no solo la bibliografía).
        if _CIERRE_ITEM.fullmatch(linea):
            cerrar_item()
            punto = None
            subpunto = None
            if estado in ("CONTENIDOS", "CUERPO_PUNTO"):
                estado = "CABECERA_UNIDAD"
            continue

        # Cita inline. Una línea de continuación ("Editorial…", "Pp.…",
        # "…geografía y" → "otras disciplinas…") pertenece a la cita de la
        # línea anterior, no abre una cita nueva.
        if (
            ultima_inline is not None
            and ultima_inline_idx == idx - 1
            and separar_prefijo_bibliografia(linea) is None
            and not es_entrada_numerada(linea)
            and continua_cita_abierta(ultima_inline.cruda, linea)
        ):
            cita = ultima_inline
            cita.cruda = colapsar(f"{cita.cruda} {linea}")
            apellido = apellido_canonico(cita.autores[0] if cita.autores else "")
            cita.titulo = _titulo_de_cita(cita.cruda, apellido, cita.anio)
            rango = _RANGO_PAGINAS.search(cita.cruda)
            desde = int(rango.group(1)) if rango else None
            hasta = (
                int(rango.group(2)) if rango and rango.group(2) else desde
            ) if rango else None
            cita.paginas = (desde, hasta)
            cita.id = _cita_id(apellido, cita.anio, cita.titulo)
            ultima_inline_idx = idx
            continue
        # Viñeta de contenido en la cabecera de la unidad ("✔ ..."): abre el
        # primer punto real en vez de quedar como prosa y fabricar después un
        # punto sintético con el título de la unidad.
        if (
            estado == "CABECERA_UNIDAD"
            and unidad is not None
            and _ABRE_VINETA.match(linea)
            and not _vineta_es_cita(linea)
        ):
            contenido_vineta = _texto_sin_vineta(linea)
            cerrar_item()
            nuevo_punto_libre(contenido_vineta, idx, vineta=True)
            # Las viñetas siguientes de la misma unidad abren nuevos puntos;
            # el estado de contenidos ya sabe manejarlas.
            estado = "CONTENIDOS"
            continue

        # Contenidos de la unidad
        if (
            estado == "CONTENIDOS"
            and unidad is not None
            and not _vineta_es_cita(linea)
        ):
            letrado = _ITEM_LETRADO.fullmatch(linea)
            decimal = _DECIMAL.fullmatch(linea)
            codigo_decimal = decimal.group(1).strip() if decimal else None
            unidad_decimal = int(codigo_decimal.split(".")[0]) if codigo_decimal else None
            if letrado:
                letra = letrado.group(1).lower()
                cuerpo = letrado.group(2).strip()
                if _enumeracion_inline(linea):
                    # "a) ... b) ..." dentro del párrafo: sigue el título.
                    if acumulador is not None:
                        acumulador.partes.append(linea)
                    else:
                        anotar_cuerpo(linea)
                    continue
                if punto is not None and _es_codigo_decimal(punto.codigo):
                    # "a)" debajo de un punto decimal es un subpunto, no un punto.
                    nuevo_subpunto(f"{punto.codigo}.{letra}", cuerpo, idx)
                else:
                    cerrar_item()
                    punto = Punto(f"{unidad.numero}.{letra}", "", pagina, "")
                    unidad.puntos.append(punto)
                    nodo_abierto = {"tipo": "punto", "codigo": punto.codigo}
                    registrar_nodo("punto", punto.codigo, idx, unidad.numero)
                    abrir_item("punto", punto, cuerpo)
            elif decimal and unidad_decimal != unidad.numero:
                # El código numérico manda: el punto pertenece a la unidad que
                # declara su número, aunque su encabezado venga después.
                abrir_punto_cruzado(codigo_decimal, decimal.group(2).strip(), idx)
            elif decimal and unidad_decimal == unidad.numero:
                if codigo_decimal and codigo_decimal.count(".") >= 2 and punto is not None and (
                    codigo_decimal.startswith(punto.codigo + ".")
                ):
                    nuevo_subpunto(codigo_decimal, decimal.group(2).strip(), idx)
                else:
                    cerrar_item()
                    repetido = any(p.codigo == codigo_decimal for p in unidad.puntos)
                    if repetido:
                        anotar_cuerpo(linea)
                        continue
                    punto = Punto(codigo_decimal, "", pagina, "")
                    unidad.puntos.append(punto)
                    nodo_abierto = {"tipo": "punto", "codigo": codigo_decimal}
                    registrar_nodo("punto", codigo_decimal, idx, unidad.numero)
                    abrir_item("punto", punto, decimal.group(2).strip())
            else:
                if acumulador is not None and acumulador.tipo == "unidad":
                    cerrar_item()
                if _ABRE_VINETA.match(linea):
                    # La línea empieza con viñeta (aunque el PDF no haya dejado
                    # espacio tras el guion): abre un ítem nuevo. Solo las
                    # continuaciones SIN viñeta se pegan al ítem abierto.
                    cerrar_item()
                    nuevo_punto_libre(_texto_sin_vineta(linea), idx, vineta=True)
                elif (
                    acumulador is not None
                    and acumulador.tipo == "libre"
                    and _vineta_continua_wrap(acumulador, linea)
                ):
                    # Ítem con viñeta que el PDF partió en líneas de una o dos
                    # palabras ("Movimientos" / "Sociales," / "grupos"…).
                    acumulador.partes.append(linea)
                elif acumulador is not None and (
                    acumulador.tipo in ("punto", "subpunto")
                    or (
                        acumulador.tipo == "libre"
                        and continua_titulo(colapsar(" ".join(acumulador.partes)), linea)
                    )
                ):
                    acumulador.partes.append(linea)
                elif linea[:1].islower():
                    # Continuación de la línea anterior: no abre un punto.
                    anotar_cuerpo(linea)
                else:
                    nuevo_punto_libre(linea, idx)
            continue

        # Continuación de la cabecera de unidad antes de mirar citas inline:
        # "Teórico- Metodológica..." continúa el título aunque tenga coma.
        if (
            estado == "CABECERA_UNIDAD"
            and unidad is not None
            and acumulador is not None
            and acumulador.tipo == "unidad"
            and not _ABRE_VINETA.match(linea)
        ):
            previo_titulo = colapsar(" ".join(acumulador.partes))
            primera_palabra = linea.strip().split()[0] if linea.strip() else ""
            cita_recien_abierta = (
                ultima_inline is not None and ultima_inline_idx == idx - 1
            )
            if not cita_recien_abierta and (
                linea[:1].islower()
                or _palabra_compuesta_continua(primera_palabra)
                or (previo_titulo and previo_titulo[-1] in ",;:—–-")
                or (
                    previo_titulo
                    and normalizar(previo_titulo.split()[-1]) in _CONECTORES_FINALES
                )
            ):
                acumulador.partes.append(linea)
                continue

        if (
            (_DETECTOR_CITA.search(linea) or es_autor_sin_coma(linea))
            and unidad is not None
            and not es_rotulo_administrativo(linea)
        ):
            cita = _leer_cita(linea, "INLINE", unidad.numero, punto.codigo if punto else None)
            if cita:
                cita.fuente_id, cita.pagina = fuente_id, pagina
                cita.alcance_nodo = nodo_actual()
                cita._linea = idx
                tiene_anio = bool(_ANIO_VALIDO.search(cita.cruda))
                # Una comilla abierta sin cerrar y sin año es un fragmento de
                # tabla ("Freud, S. “Sobre el"), no una cita completa.
                comilla_abierta = cita.cruda.count("“") > cita.cruda.count("”")
                if not tiene_anio and (
                    not _PARECE_ENTRADA.match(cita.cruda) or comilla_abierta
                ):
                    rechazadas.append(
                        {"pagina": pagina, "cruda": cita.cruda, "motivo": "no_es_cita_inline"}
                    )
                    continue
                cita.confianza = "alta" if tiene_anio else "baja"
                partes = _partir_obras(cita)
                citas.extend(partes)
                ultima_inline, ultima_inline_idx = partes[-1], idx
                continue

        # Punto decimal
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
                unidad = nueva_unidad(
                    1, "UNIDAD 1", "Contenidos Analíticos Unidad 1", pagina, True, linea=idx
                )
            if codigo.count(".") >= 2 and punto is not None and codigo.startswith(
                punto.codigo + "."
            ):
                nuevo_subpunto(codigo, decimal.group(2).strip(), idx)
            else:
                cerrar_item()
                repetido = any(p.codigo == codigo for p in unidad.puntos)
                if repetido:
                    anotar_cuerpo(linea)
                    continue
                punto = Punto(codigo, "", pagina, "")
                unidad.puntos.append(punto)
                nodo_abierto = {"tipo": "punto", "codigo": codigo}
                registrar_nodo("punto", codigo, idx, unidad.numero)
                abrir_item("punto", punto, decimal.group(2).strip())
            estado = "CUERPO_PUNTO"
            continue

        # Punto ordinal. Un párrafo que empieza en minúscula es continuación
        # de la línea anterior, no un punto ("punto i…" se leía como "PUNTO i").
        ordinal = _ORDINAL.fullmatch(linea)
        if ordinal and linea[:1].islower():
            ordinal = None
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
            if _NUMERAL_SUELTO.fullmatch(ordinal.group(3)):
                # "3.4." no es el punto "3.4" con título "4": es un marcador
                # suelto. Se conserva como texto, no como título.
                anotar_cuerpo(linea)
                continue
            if numero > esperado + 2 or repetido:
                if acumulador is not None:
                    acumulador.partes.append(linea)
                else:
                    anotar_cuerpo(linea)
                continue
            cerrar_item()
            punto = Punto(f"{unidad.numero}.{numero}", "", pagina, "")
            unidad.puntos.append(punto)
            nodo_abierto = {"tipo": "punto", "codigo": punto.codigo}
            registrar_nodo("punto", punto.codigo, idx, unidad.numero)
            abrir_item("punto", punto, ordinal.group(3).strip())
            estado = "CUERPO_PUNTO"
            continue

        # Subpunto alfabético
        sub = _SUBPUNTO_LETRA.fullmatch(linea)
        if sub and punto is not None:
            if _enumeracion_inline(linea):
                # Enumeración a) b) c) dentro del párrafo del punto: es título,
                # no un bloque de subpuntos.
                if acumulador is not None:
                    acumulador.partes.append(linea)
                else:
                    anotar_cuerpo(linea)
                continue
            letra = sub.group(1).lower()
            nuevo_subpunto(f"{punto.codigo}.{letra}", sub.group(2).strip(), idx)
            estado = "CUERPO_PUNTO"
            continue

        # «Eje de la unidad: …»: párrafo que abre el contenido de la unidad.
        # En varios programas es el punto real, no prosa de cabecera.
        eje = _EJE_UNIDAD.match(linea)
        if eje and unidad is not None and not (unidad.puntos and punto is None and False):
            cerrar_item()
            titulo = colapsar(linea)
            unidad.puntos.append(
                Punto(f"{unidad.numero}.{len(unidad.puntos) + 1}", titulo, pagina, titulo, [titulo])
            )
            nodo_abierto = {"tipo": "punto", "codigo": unidad.puntos[-1].codigo}
            registrar_nodo("punto", unidad.puntos[-1].codigo, idx, unidad.numero)
            punto = unidad.puntos[-1]
            estado = "CUERPO_PUNTO"
            abrir_item("punto", punto, titulo)
            continue

        # Subtítulo temático libre
        if es_subtitulo_libre(linea):
            if estado == "CABECERA_UNIDAD" and unidad is not None:
                if acumulador is not None and continua_titulo(
                    colapsar(" ".join(acumulador.partes)), linea
                ):
                    acumulador.partes.append(linea)
                else:
                    cerrar_item()
                    anotar_cuerpo(linea)
                continue
            if tiene_contenedores and estado == "PREAMBULO":
                continue
            if unidad is None:
                if familia_letras:
                    continue
                unidad = nueva_unidad(
                    1, "UNIDAD 1", "Contenidos Analíticos Unidad 1", pagina, True, linea=idx
                )
            nuevo_punto_libre(linea, idx)
            estado = "CUERPO_PUNTO"
            if not tiene_contenedores:
                estilo = "SUBTITULOS_TEMATICOS_LIBRES"
            continue

        # Viñeta genérica: límite de ítem. En contenidos abre un ítem nuevo;
        # en el cuerpo de la unidad se suma a la prosa.
        vineta = _VINETA.fullmatch(linea)
        if vineta:
            cerrar_item()
            if estado == "CONTENIDOS" and unidad is not None:
                nuevo_punto_libre(vineta.group(1).strip(), idx, vineta=True)
                continue
            anotar_cuerpo(vineta.group(1).strip())
            continue

        # Continuación del párrafo-título
        if acumulador is not None:
            tipo_item = acumulador.tipo
            if tipo_item in ("punto", "subpunto"):
                # Un ítem codificado termina solo en un límite explícito.
                acumulador.partes.append(linea)
                continue
            if continua_titulo(colapsar(" ".join(acumulador.partes)), linea):
                acumulador.partes.append(linea)
                continue
            cerrar_item()
            if tipo_item == "unidad":
                anotar_cuerpo(linea)
            elif estado == "CONTENIDOS" and unidad is not None:
                nuevo_punto_libre(linea, idx)
            else:
                anotar_cuerpo(linea)
            continue

        if estado == "CABECERA_UNIDAD" and unidad is not None:
            anotar_cuerpo(linea)
        elif estado in ("CUERPO_PUNTO", "CONTENIDOS") and punto is not None:
            anotar_cuerpo(linea)

    cerrar_item()
    volcar_bib()

    sustantivo = _texto_sustantivo(lineas)
    hay_unidad_explicita = any(not u.implicita for u in unidades)
    if not sustantivo and not hay_unidad_explicita:
        # Sin cuerpo suficiente y sin unidades declaradas por el documento no
        # se fabrica una unidad: el gate debe poder declarar `sin_unidades` en
        # vez de devolver un falso verde.
        unidades = []
    elif sustantivo:
        # Un número de punto sin encabezado de unidad propio: se crea la unidad
        # implícita para no perder el contenido.
        for mayor in list(pendientes):
            primera = pendientes[mayor][0]
            nueva_unidad(
                mayor, f"UNIDAD {mayor}", "", primera.pagina, implicita=True
            )

        if not unidades:
            unidad = nueva_unidad(1, "UNIDAD 1", "Contenidos Analíticos", pagina_actual, True)
            texto = " ".join(t for _, t in lineas[:15]).strip() or "Contenidos Analíticos"
            titulo = limpiar_titulo(texto[:120])
            unidad.puntos.append(Punto("1.1", titulo, pagina_actual, colapsar(texto), [titulo]))

    # Un mismo número de unidad puede aparecer varias veces (encabezado repetido,
    # mención en el texto). Se fusiona: el primero manda, el resto aporta puntos/cuerpo.
    unicas: list[Unidad] = []
    # El número se repite entre tipos: «PARTE I» y «UNIDAD 1» no son la misma
    # unidad. La identidad es (tipo_contenedor, número).
    vistas: dict[tuple[str, int], Unidad] = {}
    for u in unidades:
        clave = (u.tipo_contenedor, u.numero)
        previa = vistas.get(clave)
        if previa is None:
            vistas[clave] = u
            unicas.append(u)
        else:
            # El encabezado repetido puede traer texto propio (un título que
            # el PDF continuó en mayúsculas). No se descarta: pasa al cuerpo
            # de la unidad que sobrevive.
            if u.titulo and normalizar(u.titulo) != normalizar(u.etiqueta):
                previa.cuerpo = colapsar(f"{previa.cuerpo} {u.titulo}")
            previa.puntos.extend(u.puntos)
            if u.cuerpo:
                previa.cuerpo = colapsar(f"{previa.cuerpo} {u.cuerpo}")
    unidades = unicas

    # El punto sintético se crea DESPUÉS de fusionar: un encabezado repetido
    # ("UNIDAD III:" dentro de la bibliografía) no fabrica un punto con su
    # propio texto.
    for u in unidades:
        # Un «bloque», «parte» o «guía» es un envoltorio: no inventa un punto
        # con su propio título. Solo la unidad puede llevar el punto-párrafo.
        if not u.puntos and u.tipo_contenedor == "unidad":
            u.puntos.append(Punto(f"{u.numero}.1", u.titulo, u.pagina, u.titulo, [u.titulo]))

    citas = _reconciliar(unidades, citas)
    _desambiguar_ids(citas)
    _asignar_alcance(citas, eventos)
    texto = " ".join(linea for _, linea in lineas)
    marcas = len(_ESTRUCTURA.findall(texto))

    # Señales que el gate necesita y que solo el parser puede calcular.
    vinetas = sum(1 for _, linea in lineas if _VINETA_LINEA.match(linea))
    codigos = [p.codigo for u in unidades for p in u.puntos]
    codigos_duplicados = len(codigos) - len(set(codigos))
    titulos_colgados = sum(
        1 for u in unidades for p in u.puntos if _titulo_colgado(p.titulo)
    )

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
    calidad = evaluar_calidad(
        unidades,
        citas,
        rechazadas,
        len(lineas),
        paginas=len(paginas),
        vinetas=vinetas,
        codigos_duplicados=codigos_duplicados,
        titulos_colgados=titulos_colgados,
        texto=texto,
        unidad_implicita=any(u.implicita for u in unidades),
    )
    if tipo_doc == "multi_asignatura":
        calidad = {"nivel": "fallido", "motivos": ["varias_asignaturas_en_un_pdf"],
                   "unidades": len(unidades), "puntos": sum(len(u.puntos) for u in unidades),
                   "citas": len(citas), "citas_rechazadas": len(rechazadas)}
    elif tipo_doc == "plan_de_carrera":
        calidad = {"nivel": "no_aplica", "motivos": ["documento_no_es_programa_de_catedra"],
                   "unidades": len(unidades), "puntos": sum(len(u.puntos) for u in unidades),
                   "citas": len(citas), "citas_rechazadas": len(rechazadas)}
    if not sustantivo and not unidades and tipo_doc != "plan_de_carrera":
        # Un PDF sin cuerpo no se clasifica por palabras sueltas ("plan",
        # "carrera"): no hay documento que evaluar y la calidad es fallida.
        # La excepción es un plan de carrera reconocible: no es un programa de
        # cátedra, y `no_aplica` ya declara que el motor no lo evalúa como tal.
        calidad = {"nivel": "fallido", "motivos": ["sin_unidades"],
                   "unidades": 0, "puntos": 0, "citas": len(citas),
                   "citas_rechazadas": len(rechazadas)}
    citas_por_punto: dict[str, list[str]] = {}
    citas_por_subpunto: dict[str, list[str]] = {}
    citas_por_unidad: dict[int, list[str]] = {}
    for c in citas:
        tipo_nodo = c.alcance_nodo.get("tipo")
        codigo_nodo = c.alcance_nodo.get("codigo")
        if tipo_nodo == "subpunto" and codigo_nodo:
            citas_por_subpunto.setdefault(codigo_nodo, []).append(c.id)
        elif c.alcance_mapeo == "punto":
            for codigo in c.puntos:
                citas_por_punto.setdefault(codigo, []).append(c.id)
        elif c.alcance_mapeo == "unidad":
            citas_por_unidad.setdefault(c.unidad, []).append(c.id)
    bibliografia_general = [c.id for c in citas if c.alcance_mapeo == "general"]
    tiene_general = bool(bibliografia_general)

    def fuente_de_punto(p: Punto, numero_unidad: int) -> str:
        if citas_por_punto.get(p.codigo):
            return "punto"
        if any(citas_por_subpunto.get(sp.get("codigo", "")) for sp in p.subpuntos):
            return "subpunto"
        if citas_por_unidad.get(numero_unidad):
            return "unidad"
        return "general" if tiene_general else "ninguna"

    resultado = {
        "parser_version": PARSER_VERSION,
        "parser_hash": PARSER_HASH,
        "tipo_documento": tipo_doc,
        "calidad": calidad,
        "metadatos": extraer_metadatos(paginas),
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
                "titulo_largo": u.titulo_largo,
                "tipo_contenedor": u.tipo_contenedor,
                "pagina": u.pagina,
                "implicita": u.implicita,
                "cuerpo": u.cuerpo,
                "bibliografia_unidad": citas_por_unidad.get(u.numero, []),
                "puntos": [
                    {
                        "codigo": p.codigo,
                        "titulo": p.titulo,
                        "titulo_largo": p.titulo_largo,
                        "pagina": p.pagina,
                        "contenido": p.contenido,
                        "conceptos": p.conceptos,
                        "subpuntos": [
                            {
                                **sp,
                                "bibliografia": citas_por_subpunto.get(sp.get("codigo", ""), []),
                            }
                            for sp in p.subpuntos
                        ],
                        "bibliografia": citas_por_punto.get(p.codigo, []),
                        "fuente_bibliografia": fuente_de_punto(p, u.numero),
                        "sin_bibliografia": fuente_de_punto(p, u.numero) == "ninguna",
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
                "alcance_nodo": c.alcance_nodo,
                "alcance": c.alcance,
                "alcance_origen": c.alcance_origen,
                "categoria": c.categoria,
                "categoria_origen": c.categoria_origen,
                "rotulo": c.rotulo,
                "punto_sugerido": c.punto_sugerido,
                "cruda": c.cruda,
                "numero_entrada": c.numero_entrada,
                "autores": c.autores,
                "titulo": c.titulo,
                "anio": c.anio,
                "paginas": list(c.paginas),
                "global_ref": c.global_ref,
                "confianza": c.confianza,
                "afinidad": c.afinidad,
            }
            for c in citas
        ],
    }
    resultado["descartado"] = _completar_cobertura(
        resultado, lineas, unidades_por_linea
    )
    return resultado


_ORDEN_CALIDAD = {"ok": 4, "dudoso": 3, "no_aplica": 2, "fallido": 1}
_ROLES_RECTORA = {"programa", "rectora", "principal", "fuente_rectora"}


def _rol_declarado(meta: dict, fuente: dict) -> str:
    """Compatibilidad: delega en :mod:`fenix_engine.fuentes`."""
    return rol_declarado(meta, fuente)


def _calidad_parseo(resultado: dict) -> tuple[int, int, int, int]:
    """Compatibilidad: delega en :mod:`fenix_engine.fuentes`."""
    return calidad_parseo(resultado)


def hashes_dependencias() -> dict[str, str]:
    """SHA-256 de los módulos que participan en el parseo simbólico."""
    base_parse = Path(__file__).resolve().parent
    dependencias: dict[str, str] = {}
    for nombre in ("parse.py", "segmentar.py", "cobertura.py", "fuentes.py"):
        archivo = base_parse / nombre
        if archivo.is_file():
            dependencias[nombre] = hashlib.sha256(archivo.read_bytes()).hexdigest()
    return dependencias


def _elegir_rectora(meta: dict, fuentes: list[dict]) -> tuple[dict, dict | None]:
    """Compatibilidad: delega en :mod:`fenix_engine.fuentes`."""
    return elegir_fuente_rectora(meta, fuentes)


def parsear_proyecto(ruta: Path) -> dict:
    """Lee work/extracted.json, parsea la fuente rectora y escribe work/parsed.json.

    La fuente rectora no se elige por su nombre de archivo. Manda el rol
    explícito de ``proyecto.json``; si no lo hay, se compara la calidad del
    parseo de cada fuente con texto (nivel del gate, puntos, unidades, citas)
    y el nombre de archivo solo desempata.
    """
    datos = leer_json(ruta / "work" / "extracted.json")
    fuentes = datos.get("fuentes", [])
    if not fuentes:
        raise SystemExit("[error] no hay fuentes: corré 'fenix ingest' primero")
    meta_path = ruta / "proyecto.json"
    meta = leer_json(meta_path) if meta_path.exists() else {}
    rectora, resultado = _elegir_rectora(meta, fuentes)
    if resultado is None:
        resultado = parsear(rectora.get("texto", []), rectora["id"])

    # Gate de fidelidad: solo decide si hay un artefacto medido para el proyecto.
    fidelidad_path = ruta / "work" / "fidelidad.json"
    if fidelidad_path.is_file():
        fidelidad = leer_json(fidelidad_path)
        documentos = fidelidad.get("documentos") or {}
        bandera = "ok"
        if documentos.get("rota") or any(
            fuente.get("bandera") == "rota"
            for fuente in fidelidad.get("fuentes") or []
        ):
            bandera = "rota"
        elif documentos.get("dudosa") or any(
            fuente.get("bandera") == "dudosa"
            for fuente in fidelidad.get("fuentes") or []
        ):
            bandera = "dudosa"
        resultado["fidelidad"] = {
            "estado": bandera,
            "bandera": bandera,
            "motivo": "extraccion_rota"
            if bandera == "rota"
            else ("extraccion_dudosa" if bandera == "dudosa" else "ok"),
            "fuente": fidelidad.get("fecha"),
        }
        if bandera == "rota":
            raise SystemExit(
                "[error] extracción rota según work/fidelidad.json: "
                "no se parsea a ciegas"
            )
        if bandera == "dudosa":
            calidad = resultado.setdefault("calidad", {})
            if calidad.get("nivel") == "ok":
                calidad["nivel"] = "dudoso"
            motivos = calidad.setdefault("motivos", [])
            if "extraccion_dudosa" not in motivos:
                motivos.append("extraccion_dudosa")
    else:
        resultado["fidelidad"] = {
            "estado": "sin_fidelidad",
            "bandera": None,
            "motivo": "sin_fidelidad",
        }

    # Versión/hashes de las dependencias del parser para trazabilidad.
    resultado["parser_dependencias"] = hashes_dependencias()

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
                # Los pesos suman 1.55 con bonus: se recorta a [0, 1] para que
                # la afinidad sea comparable con cualquier umbral.
                afinidad = min(1.0, bonus + 0.65 * solape + 0.35 * similitud)
                if afinidad > mejor:
                    mejor, mejor_punto = afinidad, p
        cita.afinidad = round(mejor, 3)
        if cita.afinidad >= UMBRAL_AFINIDAD and mejor_punto is not None:
            cita.punto_sugerido = mejor_punto.codigo
    return citas
