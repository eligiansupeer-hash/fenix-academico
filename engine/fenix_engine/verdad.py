"""Plantilla de verdad humana: el patrón contra el que se mide el parser.

La verdad se escribe **a mano** (una vez por documento). Nunca se le pasa al
parser: solo sirve para comparar dos versiones del parser entre sí. Por eso el
esquema es pequeño, ordenado como el documento y tolerante a que la persona
deje campos vacíos: un campo vacío significa «no lo declaro», no «falta».

El módulo no conoce PDFs, ni perfiles, ni el estado del motor. Recibe y
devuelve diccionarios; el único efecto de escritura es :func:`guardar`, que
valida antes y reemplaza el archivo de forma atómica.

Esquema (``ESQUEMA_VERSION = 2``)::

    {"esquema": 2, "documento": "...", "proyecto": "...",
     "metadatos": {...},
     "observaciones": "texto libre para el sistema/agente",
     "formato": "unidad",
     "nodos": [
        {"id": "n1", "tipo": "bloque temático", "titulo": "...", "citas": [...],
         "hijos": [
            {"id": "n2", "tipo": "unidad", "titulo": "...",
             "hijos": [{"id": "n3", "tipo": "punto", "titulo": "...", "hijos": []}]}
         ]}
     ],
     "citas_generales": [...],
     "provenance": {"fecha": "ISO", "autor": "SOVEREIGN", "nota": ""}}

Cada nodo puede llevar un ``id`` estable (``n1``, ``n2``…). Una cita puede
declarar ``pertenece_a`` con una lista de esos ids: se guarda una sola vez,
dentro de las citas del primer nodo referenciado, y :func:`comparar` la cuenta
como presente si el parser la trae en cualquiera de ellos. Una referencia a un
id que no existe se informa como ``referencia_inexistente``.

``tipo`` es **texto libre** (minúsculas, sin lista cerrada); ``titulo`` es
obligatorio y la profundidad es ilimitada (con protección contra ciclos). La
versión 1 (``unidades`` → ``puntos`` → ``subpuntos``) se sigue leyendo:
:func:`cargar` la convierte **en memoria** a ``nodos`` y :func:`guardar`
escribe siempre la versión 2.

La comparación (:func:`comparar`) trabaja en dos pasadas. Primero aplana los
dos lados **por tipo efectivo** (``unidad``, ``punto``, ``subpunto``, ``cita``
y los tipos libres de la plantilla) y alinea cada grupo por texto normalizado:
un nivel que el parser no modela (un bloque que envuelve unidades) no corre
todo un escalón ni inventa faltas. Después, de forma informativa, compara el
padre de cada pareja y avisa ``jerarquia_distinta``. Ver :data:`TIPOS_DIF` y
:data:`NIVELES`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

ESQUEMA_VERSION = 2
# Versión de la plantilla humana. La 3 es la UI unificada de tarjetas
# (doble categoría + notas globales); las anteriores se conservan legibles y
# el selector las marca para rehacerlas/versionarlas.
PLANTILLA_VERSION = 3
# Versión del bloque aditivo ``validacion``: origen (legado/humano/ia),
# validación humana explícita y firma SHA-256 del contenido canónico.
VALIDACION_VERSION = 1
ORIGENES_VALIDACION = ("legado", "humano", "ia")

# Jerarquía estructural del documento para las tarjetas de estructura. El orden
# de esta tupla es de mayor a menor jerarquía; las claves se guardan en
# ``orden_corpus[].nivel`` y la UI muestra las etiquetas en mayúsculas.
NIVELES_ESTRUCTURALES = (
    ("titulo_principal", "TÍTULO PRINCIPAL"),
    ("subtitulo", "SUBTÍTULO"),
    ("bloque_texto_narrativo", "BLOQUE DE TEXTO NARRATIVO"),
    ("seccion", "SECCIÓN"),
    ("subseccion", "SUBSECCIÓN"),
    ("apartado", "APARTADO"),
    ("subapartado", "SUBAPARTADO"),
    ("epigrafe", "EPÍGRAFE"),
    ("subepigrafe", "SUBEPÍGRAFE"),
    ("inciso", "INCISO"),
    ("subinciso", "SUBINCISO"),
    ("parrafo", "PÁRRAFO"),
    ("subparrafo", "SUBPÁRRAFO"),
    ("pie_pagina", "PIE DE PÁGINA"),
    ("encabezado", "ENCABEZADO"),
)


def _plano_estructural(texto: object) -> str:
    cadena = unicodedata.normalize("NFKD", str(texto or ""))
    cadena = "".join(c for c in cadena if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", cadena.lower()).strip()


_NIVELES_ESTRUCTURALES_ALIAS = {
    alias: clave
    for clave, etiqueta in NIVELES_ESTRUCTURALES
    for alias in (
        _plano_estructural(clave),
        _plano_estructural(etiqueta),
    )
}
_NIVEL_ESTRUCTURAL_ETIQUETA = {
    clave: etiqueta for clave, etiqueta in NIVELES_ESTRUCTURALES
}


def version_plantilla(datos: object) -> int:
    """Versión de plantilla; los archivos viejos sin campo son versión 2."""
    if not isinstance(datos, dict):
        return 2
    valor = datos.get("plantilla_version")
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return 2
    return max(2, int(valor))


def validacion_vacia(origen: str = "humano") -> dict[str, Any]:
    """Bloque ``validacion`` completo y sin firma para una plantilla nueva."""
    origen_limpio = origen if origen in ORIGENES_VALIDACION else "humano"
    return {
        "origen": origen_limpio,
        "validado_por_humano": False,
        "fecha_validacion": None,
        "firma": None,
        "firma_version": VALIDACION_VERSION,
        "validado_por": None,
        "modelo_generador": "",
        "fecha_generacion": "",
        "requiere_revalidacion": False,
    }


def normalizar_validacion(
    valor: object, *, origen_defecto: str = "legado"
) -> dict[str, Any]:
    """Lee un bloque ``validacion`` tolerando archivos viejos sin el campo.

    Las plantillas anteriores a este bloque se interpretan como ``legado``:
    no se reescribe el archivo solo por leerlo. ``origen_defecto`` permite a
    la UI indicar ``humano`` o ``ia`` al crear una plantilla desde cero.
    """
    defecto = origen_defecto if origen_defecto in ORIGENES_VALIDACION else "legado"
    salida = validacion_vacia(defecto)
    if not isinstance(valor, dict):
        return salida
    origen = valor.get("origen")
    if isinstance(origen, str) and origen.strip().lower() in ORIGENES_VALIDACION:
        salida["origen"] = origen.strip().lower()
    for campo in ("validado_por_humano", "requiere_revalidacion"):
        if isinstance(valor.get(campo), bool):
            salida[campo] = valor[campo]
    for campo in ("fecha_validacion", "firma", "validado_por"):
        dato = valor.get(campo)
        if dato is None:
            salida[campo] = None
        elif isinstance(dato, str):
            limpio = dato.strip()
            salida[campo] = limpio or None
        elif isinstance(dato, (int, float)) and not isinstance(dato, bool):
            salida[campo] = str(dato)
    for campo in ("modelo_generador", "fecha_generacion"):
        dato = valor.get(campo)
        if isinstance(dato, str):
            salida[campo] = dato.strip()
        elif dato is not None and not isinstance(dato, bool):
            salida[campo] = str(dato).strip()
    version = valor.get("firma_version")
    if isinstance(version, int) and not isinstance(version, bool) and version >= 1:
        salida["firma_version"] = version
    return salida


def firma_plantilla(datos: dict) -> str:
    """SHA-256 del contenido canónico, sin ``validacion`` ni ``provenance``.

    Así la firma cubre todo lo que la humana validó (metadatos, nodos, citas,
    estructura, notas, tarjetas, observaciones) y no metadatos de trámite como
    la fecha de provenance o la propia firma.
    """
    if not isinstance(datos, dict):
        return ""
    normalizado = _canonico(datos)
    if not isinstance(normalizado, dict):
        return ""
    contenido = {
        clave: valor
        for clave, valor in normalizado.items()
        if clave not in ("validacion", "provenance")
    }
    tarjetas = contenido.get("tarjetas_ui")
    if isinstance(tarjetas, list):
        # El check «revisada» es marca de trabajo humano, no contenido firmado.
        contenido["tarjetas_ui"] = [
            (
                {k: v for k, v in tarjeta.items() if k != "revisada"}
                if isinstance(tarjeta, dict)
                else tarjeta
            )
            for tarjeta in tarjetas
        ]
    serializado = json.dumps(
        contenido,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()


def validacion_esta_firmada(datos: dict) -> bool:
    """True solo si hay validación humana explícita y la firma coincide."""
    if not isinstance(datos, dict):
        return False
    val = normalizar_validacion(datos.get("validacion"))
    if not val.get("validado_por_humano") or not val.get("firma"):
        return False
    if val.get("firma_version") != VALIDACION_VERSION:
        return False
    return val.get("firma") == firma_plantilla(datos)


def marcar_validacion_humana(
    verdad: dict,
    *,
    validado_por: str = "humano_ui",
    fecha: str | None = None,
    origen_defecto: str = "humano",
) -> dict:
    """Marca la plantilla como validada por humana y sella su firma.

    Modifica y devuelve ``verdad``. No decide si la plantilla está completa:
    la humana es responsable de aprobarla aunque falte algún dato. La UI es
    la única que llama a esta función; la automatización nunca valida.
    """
    if not isinstance(verdad, dict):
        raise TypeError("la plantilla debe ser un objeto JSON")
    val = normalizar_validacion(
        verdad.get("validacion"), origen_defecto=origen_defecto
    )
    val["validado_por_humano"] = True
    val["fecha_validacion"] = (
        fecha
        or datetime.now(UTC).isoformat(timespec="seconds")
    )
    val["firma"] = firma_plantilla(verdad)
    val["firma_version"] = VALIDACION_VERSION
    val["validado_por"] = validado_por
    val["requiere_revalidacion"] = False
    verdad["validacion"] = val
    return verdad


def plantilla_apta_para_produccion(datos: dict) -> bool:
    """Puerta única para corpus/entrenamiento/manifiestos nuevos.

    - ``ia`` y ``humano`` solo pasan con validación humana firmada e íntegra.
    - ``legado`` (las 10 plantillas previas, creadas por la humana) se toman
      como están: pasan sin bloquear el corpus histórico. Si una legada se
      validó y después se editó, queda pendiente de revalidación y no pasa.
    """
    if not isinstance(datos, dict):
        return False
    if validacion_esta_firmada(datos):
        return True
    val = normalizar_validacion(datos.get("validacion"))
    if val["origen"] == "legado":
        return (
            not val.get("validado_por_humano")
            and not val.get("requiere_revalidacion")
        )
    return False


def normalizar_notas(notas: object) -> list[dict]:
    """Notas globales del documento (anotaciones humanas, no contenido).

    Campos: ``que_vi``, ``motivo``, ``contenido_demandado`` y
    ``respuesta_humana`` (respuesta asincrónica de la humana a la IA);
    ``referencia`` asocia la nota a una tarjeta/página. Se conservan también
    las claves extra conocidas para no perder datos de versiones previas.
    """
    if not isinstance(notas, (list, tuple)):
        return []
    salida: list[dict] = []
    for indice, nota in enumerate(notas):
        if not isinstance(nota, dict):
            continue
        limpia: dict = {}
        for campo in (
            "id",
            "documento",
            "proyecto",
            "que_vi",
            "motivo",
            "contenido_demandado",
            "respuesta_humana",
            "estado",
            "fecha",
            "tipo",
        ):
            if campo in nota and isinstance(nota.get(campo), str):
                valor = nota.get(campo).strip()
                if valor:
                    limpia[campo] = valor
        if not limpia.get("id"):
            limpia["id"] = f"nota-{indice + 1}"
        referencia = nota.get("referencia")
        if isinstance(referencia, dict):
            ref_limpia = {}
            for clave, valor in referencia.items():
                if isinstance(valor, (str, int, float)) and not isinstance(valor, bool):
                    if isinstance(valor, str):
                        valor = valor.strip()
                        if not valor:
                            continue
                    ref_limpia[str(clave)] = valor
            if ref_limpia:
                limpia["referencia"] = ref_limpia
        elif isinstance(referencia, str) and referencia.strip():
            limpia["referencia"] = referencia.strip()
        if any(
            limpia.get(campo)
            for campo in (
                "que_vi",
                "motivo",
                "contenido_demandado",
                "respuesta_humana",
            )
        ):
            salida.append(limpia)
    return salida


def normalizar_nivel_estructural(valor: object) -> str:
    """Devuelve la clave canónica de un nivel estructural o ``""``."""
    if not isinstance(valor, str) or not valor.strip():
        return ""
    return _NIVELES_ESTRUCTURALES_ALIAS.get(_plano_estructural(valor), "")


def etiqueta_nivel_estructural(valor: object) -> str:
    """Etiqueta visible (mayúsculas) de un nivel; texto limpio si es libre."""
    clave = normalizar_nivel_estructural(valor)
    if clave:
        return _NIVEL_ESTRUCTURAL_ETIQUETA[clave]
    return str(valor or "").strip()

# Vocabularios de apoyo. ``TIPOS_UNIDAD`` ya no valida nada: ``tipo`` es texto
# libre en el esquema v2. Se conserva como sugerencia para quien escribe.
TIPOS_UNIDAD = (
    "unidad",
    "bolilla",
    "eje",
    "nucleo",
    "bloque",
    "bloque temático",
    "capitulo",
    "guia",
    "otro",
)
CATEGORIAS = (
    "obligatoria",
    "complementaria",
    "especifica",
    "ampliatoria",
    "especial",
    "general",
)
CAMPOS_META = (
    "tipo_documento",
    "institucion",
    "facultad",
    "carrera",
    "catedra",
    "anio",
    "anio_cursada",
    "vigencia",
    "regimen",
    "carga_horaria",
    "equipo",
)
TIPOS_DIF = (
    "falta",
    "sobra",
    "fusion",
    "partido",
    "texto",
    "orden",
    "meta",
    "referencia_inexistente",
    "nivel_no_modelado",
    "jerarquia_distinta",
)
# Avisos de la segunda pasada: no son faltas ni sobras.
TIPOS_INFORMATIVOS = ("jerarquia_distinta",)
# Niveles con nombre fijo; cualquier ``tipo`` libre se suma en ``resumen``.
NIVELES = ("unidad", "punto", "subpunto", "nodo", "cita", "metadato")
# Techo de niveles con nombre propio; de ahí para abajo todo es «nodo».
_NIVELES_NOMBRADOS = ("unidad", "punto", "subpunto")

# Claves del parser que alimentan cada campo de la plantilla. El parser usa
# nombres propios (``universidad``, ``anio_documento``); la plantilla usa uno
# solo, legible para quien la escribe a mano.
_MAPA_META = {
    "institucion": ("universidad", "institucion"),
    "facultad": ("facultad",),
    "carrera": ("carrera",),
    "catedra": ("catedra",),
    "anio": ("anio_documento", "anio"),
    "anio_cursada": ("anio_cursada", "curso", "anio_curso", "ano_curso"),
    "vigencia": ("vigencia_declarada", "vigencia"),
    "regimen": ("regimen",),
    "carga_horaria": ("carga_horaria",),
    "equipo": ("equipo",),
}

# Marcador inicial de un título: ``1.``, ``1.1.``, ``1.1.1``, ``2)``, ``a)``,
# ``iv.``, ``-``, ``•``. Se exige separador después del número para no comerse
# un año («2015 …») ni un número que empieza la frase («12 hombres …»).
_MARCADOR = re.compile(
    r"^\s*(?:"
    r"\d+(?:\.\d+)+\.?"  # 1.1 / 1.1.1.
    r"|\d+\."  # 1.
    r"|\d+\)"  # 1)
    r"|\d+\s*[-–—]"  # 1.- / 1-
    r"|[a-z][).]"  # a) / a.
    r"|[ivx]{1,4}[).]"  # ii) / iv.
    r"|[ivx]{1,4}(?=\s)"  # IV Introducción
    r"|[-–—•*·](?=\s)"  # viñeta
    r")\s*",
    re.IGNORECASE,
)
_ESPACIOS = re.compile(r"\s+")
# Puntuación de cierre que no cambia el contenido de un título o una cita.
_CIERRE = " \t\r\n.:;,·•-–—"
# Rótulo de contenedor al inicio de un título literal: «UNIDAD TEMÁTICA IV: …».
# Se busca sobre el texto normalizado (sin acentos ni mayúsculas) y exige
# numeral + dos puntos, para no tocar títulos como «Unidad de análisis…».
_ROTULO_CONTENEDOR = re.compile(
    r"^(?:unidad(?:\s+tematic[ao])?|bolilla|eje(?:\s+tematic[ao])?"
    r"|nucleo|bloque(?:\s+tematico)?|modulo|capitulo|taller)"
    r"\s+(?:[ivxlcdm]+|\d+)\s*:\s*"
)
# Restos aceptables al comprobar un «partido»: conectores entre los dos trozos.
_CONECTORES = re.compile(r"\b(?:y|e|o|u|de|del|la|el|los|las)\b", re.IGNORECASE)
# Abreviaturas de contexto. Se buscan por prefijo sobre el tipo normalizado.
_ABREVIATURAS = (
    ("subpunto", "S"),
    ("bloque", "B"),
    ("bolilla", "B"),
    ("unidad", "U"),
    ("punto", "P"),
    ("guia", "G"),
    ("eje", "E"),
    ("nucleo", "N"),
    ("capitulo", "C"),
    ("tema", "T"),
    ("parte", "P"),
    ("seccion", "S"),
    ("modulo", "M"),
    ("taller", "T"),
)


# ---------------------------------------------------------------------------
# Plantilla vacía
# ---------------------------------------------------------------------------


def verdad_vacia(documento: str, proyecto: str = "") -> dict[str, Any]:
    """Plantilla mínima y válida lista para llenar a mano.

    ``documento`` es el nombre visible (el archivo o el título); ``proyecto``
    es el identificador de carpeta, si se conoce. La fecha de provenance se
    sella en el momento de crear la plantilla.
    """
    return {
        "esquema": ESQUEMA_VERSION,
        "documento": documento,
        "proyecto": proyecto,
        "metadatos": {campo: "" for campo in CAMPOS_META},
        "observaciones": "",
        "formato": "unidad",
        "nodos": [],
        "citas_generales": [],
        # Aditivos para enseñar formato/estructura al sistema sin romper v2.
        "plantilla_version": PLANTILLA_VERSION,
        "orden_corpus": [],
        "anti_ejemplos": [],
        "notas": [],
        "validacion": validacion_vacia("humano"),
        "provenance": {
            "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
            "autor": "SOVEREIGN",
            "nota": "",
        },
    }


# ---------------------------------------------------------------------------
# Conversión v1 -> v2
# ---------------------------------------------------------------------------


def _es_v1(datos: dict) -> bool:
    """¿El diccionario trae la forma vieja (sin ``nodos``)?"""
    if not isinstance(datos, dict):
        return False
    return datos.get("esquema") == 1 or (
        "nodos" not in datos and isinstance(datos.get("unidades"), list)
    )


def _nodo(tipo: Any, titulo: Any, citas: Any, hijos: list[dict]) -> dict[str, Any]:
    return {
        "tipo": tipo if tipo is not None else "",
        "titulo": titulo if titulo is not None else "",
        "citas": list(citas) if isinstance(citas, list) else [],
        "hijos": hijos,
    }


def _desde_v1(datos: dict) -> dict[str, Any]:
    """Convierte una plantilla v1 en v2 sin perder títulos, citas ni tipos.

    Los tres niveles documentados (unidad → punto → subpunto) se conservan
    como ``nodos`` anidados y el ``tipo`` de la unidad viaja tal cual. Las
    claves desconocidas (por ejemplo ``esperado``) se mantienen para no
    descartar información al migrar un archivo escrito a mano.
    """
    copia = {clave: valor for clave, valor in datos.items() if clave != "unidades"}

    def convertir_sub(sub: Any) -> dict[str, Any]:
        sub = sub if isinstance(sub, dict) else {}
        nietos = [convertir_sub(hijo) for hijo in sub.get("subpuntos") or []]
        return _nodo("subpunto", sub.get("titulo", ""), sub.get("citas"), nietos)

    def convertir_punto(punto: Any) -> dict[str, Any]:
        punto = punto if isinstance(punto, dict) else {}
        hijos = [convertir_sub(sub) for sub in punto.get("subpuntos") or []]
        return _nodo("punto", punto.get("titulo", ""), punto.get("citas"), hijos)

    nodos: list[dict] = []
    for unidad in datos.get("unidades") or []:
        unidad = unidad if isinstance(unidad, dict) else {}
        tipo = unidad.get("tipo")
        hijos = [convertir_punto(punto) for punto in unidad.get("puntos") or []]
        nodos.append(
            _nodo(
                tipo if tipo else "unidad",
                unidad.get("titulo", ""),
                unidad.get("citas"),
                hijos,
            )
        )

    copia["esquema"] = ESQUEMA_VERSION
    copia["nodos"] = nodos
    copia.setdefault("observaciones", "")
    copia.setdefault("metadatos", {})
    copia.setdefault("formato", "unidad")
    copia.setdefault("citas_generales", [])
    copia.setdefault("provenance", {"fecha": "", "autor": "", "nota": ""})
    return copia


def _normalizar_tipo(valor: Any) -> Any:
    """``tipo`` en minúsculas y sin espacios sobrantes; lo no textual se deja."""
    if not isinstance(valor, str):
        return valor
    return _ESPACIOS.sub(" ", valor).strip().lower()


def _canonico(datos: Any) -> Any:
    """Forma v2 estable en memoria: convierte v1 y normaliza los ``tipo``.

    No valida ni descarta claves: solo garantiza que exista ``nodos`` y que
    cada nodo tenga el mismo aspecto (``tipo``/``titulo``/``citas``/``hijos``).
    Las claves extra del nodo se conservan.
    """
    if not isinstance(datos, dict):
        return datos
    base = _desde_v1(datos) if _es_v1(datos) else dict(datos)
    base["esquema"] = ESQUEMA_VERSION
    base.setdefault("observaciones", "")
    nodos = base.get("nodos", [])
    base["nodos"] = _nodos_canonicos(nodos) if isinstance(nodos, list) else nodos
    for clave in ("citas_generales", "citas_raiz"):
        lista = base.get(clave)
        if isinstance(lista, list):
            base[clave] = [
                _nota_canonica(cita) if isinstance(cita, dict) else cita
                for cita in lista
            ]
    return base


def _nota_canonica(objeto: dict) -> dict:
    """Copia un objeto y deja ``nota`` limpia; si queda vacía la omite."""
    copia = dict(objeto)
    if "nota" in copia:
        nota = copia["nota"]
        if isinstance(nota, str):
            limpia = nota.strip()
            if limpia:
                copia["nota"] = limpia
            else:
                copia.pop("nota", None)
    return copia


def _nodos_canonicos(nodos: list[Any]) -> list[Any]:
    resultado: list[Any] = []
    for nodo in nodos:
        if not isinstance(nodo, dict):
            resultado.append(nodo)
            continue
        canonico = _nota_canonica(nodo)
        canonico["tipo"] = _normalizar_tipo(nodo.get("tipo", ""))
        canonico["titulo"] = nodo.get("titulo", "")
        citas = nodo.get("citas", [])
        canonico["citas"] = (
            [_nota_canonica(cita) if isinstance(cita, dict) else cita for cita in citas]
            if isinstance(citas, list)
            else citas
        )
        hijos = nodo.get("hijos", [])
        canonico["hijos"] = (
            _nodos_canonicos(hijos) if isinstance(hijos, list) else hijos
        )
        resultado.append(canonico)
    return resultado


# ---------------------------------------------------------------------------
# Validación
# ---------------------------------------------------------------------------


def _ciclo(obj: Any, errores: list[str]) -> None:
    """Detecta referencias circulares sin recursión (profundidad libre).

    Un JSON cargado nunca las tiene, pero un dict armado en memoria sí puede
    apuntarse a sí mismo. Se recorre el grafo con una pila y se recuerda el
    camino actual: un objeto que reaparece en su propio camino es un ciclo.
    Las referencias compartidas entre ramas distintas no son ciclo.
    """
    pila: list[tuple[Any, str, bool]] = [(obj, "", True)]
    camino: set[int] = set()
    while pila:
        actual, ruta, entrar = pila.pop()
        if not isinstance(actual, (dict, list)):
            continue
        if not entrar:
            camino.discard(id(actual))
            continue
        if id(actual) in camino:
            errores.append(f"{ruta or 'raíz'}: ciclo imposible (referencia circular)")
            continue
        camino.add(id(actual))
        pila.append((actual, ruta, False))
        if isinstance(actual, dict):
            for clave, valor in actual.items():
                sub = f"{ruta}.{clave}" if ruta else str(clave)
                pila.append((valor, sub, True))
        else:
            for indice, valor in enumerate(actual):
                pila.append((valor, f"{ruta}[{indice}]", True))


def _validar_cita(cita: Any, ruta: str, errores: list[str]) -> None:
    if not isinstance(cita, dict):
        errores.append(f"{ruta}: debe ser un objeto con texto y categoría")
        return
    texto = cita.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        errores.append(f"{ruta}.texto: no puede estar vacío")
    categoria = cita.get("categoria")
    if categoria not in CATEGORIAS:
        errores.append(
            f"{ruta}.categoria: {categoria!r} no es válida; "
            f"usá una de {', '.join(CATEGORIAS)}"
        )
    paginas = cita.get("paginas", "")
    if not isinstance(paginas, str):
        errores.append(f"{ruta}.paginas: debe ser texto (por ejemplo \"12-15\")")
    if "nota" in cita and not isinstance(cita.get("nota"), str):
        errores.append(f"{ruta}.nota: debe ser texto")


def _validar_citas(citas: Any, ruta: str, errores: list[str]) -> None:
    if not isinstance(citas, list):
        errores.append(f"{ruta}: debe ser una lista")
        return
    for indice, cita in enumerate(citas):
        _validar_cita(cita, f"{ruta}[{indice}]", errores)


def _validar_arbol(nodos: Any, errores: list[str]) -> None:
    """Valida ``nodos`` en profundidad arbitraria, sin recursión.

    ``tipo`` solo se exige no vacío: es **texto libre**. No hay lista cerrada
    de tipos ni máximo de niveles.
    """
    if not isinstance(nodos, list):
        errores.append("nodos: debe ser una lista")
        return
    pila: list[tuple[Any, str]] = [
        (nodo, f"nodos[{indice}]")
        for indice, nodo in reversed(list(enumerate(nodos)))
    ]
    while pila:
        nodo, ruta = pila.pop()
        if not isinstance(nodo, dict):
            errores.append(f"{ruta}: debe ser un objeto")
            continue
        tipo = nodo.get("tipo")
        if not isinstance(tipo, str) or not tipo.strip():
            errores.append(f"{ruta}.tipo: no puede estar vacío (texto libre)")
        titulo = nodo.get("titulo")
        if not isinstance(titulo, str) or not titulo.strip():
            errores.append(f"{ruta}.titulo: no puede estar vacío")
        if "nota" in nodo and not isinstance(nodo.get("nota"), str):
            errores.append(f"{ruta}.nota: debe ser texto")
        _validar_citas(nodo.get("citas", []), f"{ruta}.citas", errores)
        hijos = nodo.get("hijos", [])
        if not isinstance(hijos, list):
            errores.append(f"{ruta}.hijos: debe ser una lista")
        else:
            pila.extend(
                (hijo, f"{ruta}.hijos[{indice}]")
                for indice, hijo in reversed(list(enumerate(hijos)))
            )


def validar(v: dict) -> list[str]:
    """Errores legibles de la plantilla; ``[]`` si está bien.

    Acepta v1 (la convierte en memoria antes de validar) y v2. Un nodo sin
    ``tipo`` o sin ``titulo`` es un error: el contenedor existe porque tiene
    nombre. En cambio los metadatos, ``documento`` y ``observaciones`` pueden
    quedar vacíos mientras la persona completa la plantilla.
    """
    if not isinstance(v, dict):
        return ["raíz: la plantilla debe ser un objeto JSON"]
    errores: list[str] = []
    # El ciclo se busca sobre lo recibido: convertir antes podría recursar sin
    # fin sobre un objeto que se contiene a sí mismo.
    _ciclo(v, errores)
    if errores:
        return errores

    datos = _desde_v1(v) if _es_v1(v) else v
    if "plantilla_version" in datos:
        pv = datos.get("plantilla_version")
        if isinstance(pv, bool) or not isinstance(pv, int) or pv < 2:
            errores.append("plantilla_version: debe ser un entero >= 2")
    if datos.get("esquema") != ESQUEMA_VERSION:
        errores.append(
            f"esquema: debe ser {ESQUEMA_VERSION} (encontrado {datos.get('esquema')!r})"
        )
    for campo in ("documento", "proyecto", "observaciones"):
        if not isinstance(datos.get(campo, ""), str):
            errores.append(f"{campo}: debe ser texto")
    formato = datos.get("formato", "unidad")
    if not isinstance(formato, str) or not formato.strip():
        errores.append("formato: debe ser texto no vacío")

    metadatos = datos.get("metadatos", {})
    if not isinstance(metadatos, dict):
        errores.append("metadatos: debe ser un objeto")
    else:
        for clave, valor in metadatos.items():
            if not isinstance(valor, str):
                errores.append(f"metadatos.{clave}: debe ser texto")

    _validar_arbol(datos.get("nodos", []), errores)
    _validar_citas(datos.get("citas_generales", []), "citas_generales", errores)

    orden_corpus = datos.get("orden_corpus", [])
    if not isinstance(orden_corpus, list):
        errores.append("orden_corpus: debe ser una lista de textos")
    else:
        for indice, linea in enumerate(orden_corpus):
            if isinstance(linea, str):
                continue
            if not isinstance(linea, dict):
                errores.append(
                    f"orden_corpus[{indice}]: debe ser texto u objeto "
                    "{texto, nivel, pertenencia, pagina}"
                )
                continue
            for campo in (
                "texto",
                "pertenencia",
                "nota",
                "nivel",
                "categoria_estructura",
                "categoria_contenido",
                "tarjeta_id",
                "anti_tipo",
            ):
                if campo in linea and not isinstance(linea.get(campo), str):
                    errores.append(
                        f"orden_corpus[{indice}].{campo}: debe ser texto"
                    )
            if "pagina" in linea and not isinstance(
                linea.get("pagina"), (int, str)
            ):
                errores.append(
                    f"orden_corpus[{indice}].pagina: debe ser número o texto"
                )
            if "anti" in linea and not isinstance(linea.get("anti"), bool):
                errores.append(
                    f"orden_corpus[{indice}].anti: debe ser booleano"
                )
            if "profundidad" in linea and not isinstance(
                linea.get("profundidad"), (int, str)
            ):
                errores.append(
                    f"orden_corpus[{indice}].profundidad: debe ser número o texto"
                )
            if "padre_id" in linea and not isinstance(
                linea.get("padre_id"), (int, str)
            ):
                errores.append(
                    f"orden_corpus[{indice}].padre_id: debe ser número o texto"
                )
    notas = datos.get("notas", [])
    if not isinstance(notas, list):
        errores.append("notas: debe ser una lista")
    else:
        for indice, nota in enumerate(notas):
            if not isinstance(nota, dict):
                errores.append(f"notas[{indice}]: debe ser un objeto")
                continue
            for campo in (
                "id",
                "documento",
                "proyecto",
                "que_vi",
                "motivo",
                "contenido_demandado",
                "respuesta_humana",
                "estado",
                "fecha",
                "tipo",
            ):
                if campo in nota and not isinstance(nota.get(campo), str):
                    errores.append(f"notas[{indice}].{campo}: debe ser texto")
            referencia = nota.get("referencia")
            if (
                referencia is not None
                and not isinstance(referencia, (dict, str))
            ):
                errores.append(
                    f"notas[{indice}].referencia: debe ser objeto o texto"
                )
            elif isinstance(referencia, dict):
                for clave, valor in referencia.items():
                    if not isinstance(valor, (str, int, float)) or isinstance(
                        valor, bool
                    ):
                        errores.append(
                            f"notas[{indice}].referencia.{clave}: "
                            "debe ser texto o número"
                        )
    anti_ejemplos = datos.get("anti_ejemplos", [])
    if not isinstance(anti_ejemplos, list):
        errores.append("anti_ejemplos: debe ser una lista")
    else:
        for indice, ejemplo in enumerate(anti_ejemplos):
            if not isinstance(ejemplo, dict):
                errores.append(
                    f"anti_ejemplos[{indice}]: debe ser un objeto con tipo y texto"
                )
                continue
            for campo in ("tipo", "texto", "nota"):
                if not isinstance(ejemplo.get(campo, ""), str):
                    errores.append(f"anti_ejemplos[{indice}].{campo}: debe ser texto")

    provenance = datos.get("provenance", {})
    if not isinstance(provenance, dict):
        errores.append("provenance: debe ser un objeto")
    else:
        for clave in ("fecha", "autor", "nota"):
            if not isinstance(provenance.get(clave, ""), str):
                errores.append(f"provenance.{clave}: debe ser texto")
        fecha = provenance.get("fecha", "")
        if fecha:
            try:
                datetime.fromisoformat(fecha)
            except ValueError:
                errores.append(f"provenance.fecha: {fecha!r} no es una fecha ISO válida")

    validacion = datos.get("validacion")
    if validacion is not None:
        if not isinstance(validacion, dict):
            errores.append("validacion: debe ser un objeto")
        else:
            origen = validacion.get("origen")
            if origen is not None and (
                not isinstance(origen, str)
                or origen not in ORIGENES_VALIDACION
            ):
                errores.append(
                    "validacion.origen: debe ser legado, humano o ia"
                )
            for campo in ("validado_por_humano", "requiere_revalidacion"):
                if campo in validacion and not isinstance(
                    validacion.get(campo), bool
                ):
                    errores.append(
                        f"validacion.{campo}: debe ser booleano"
                    )
            if "firma_version" in validacion:
                version = validacion.get("firma_version")
                if (
                    isinstance(version, bool)
                    or not isinstance(version, int)
                    or version < 1
                ):
                    errores.append(
                        "validacion.firma_version: debe ser un entero >= 1"
                    )
            for campo in (
                "fecha_validacion",
                "firma",
                "validado_por",
                "modelo_generador",
                "fecha_generacion",
            ):
                valor = validacion.get(campo)
                if valor is not None and not isinstance(valor, str):
                    errores.append(f"validacion.{campo}: debe ser texto o null")
            for campo in ("fecha_validacion", "fecha_generacion"):
                fecha = validacion.get(campo)
                if isinstance(fecha, str) and fecha:
                    try:
                        datetime.fromisoformat(fecha.replace("Z", "+00:00"))
                    except ValueError:
                        errores.append(
                            f"validacion.{campo}: {fecha!r} no es una fecha ISO válida"
                        )
    return errores


# ---------------------------------------------------------------------------
# Lectura y escritura
# ---------------------------------------------------------------------------


def guardar(v: dict, ruta: Path) -> Path:
    """Valida y escribe la plantilla **siempre en v2**, de forma atómica.

    La escritura va a un temporal en el mismo directorio y se publica con
    ``os.replace``: nunca queda un JSON a medio escribir. Si la plantilla no
    valida, no se toca el archivo existente.
    """
    errores = validar(v)
    if errores:
        detalle = "\n".join(f"  - {error}" for error in errores)
        raise ValueError(f"la plantilla no es válida:\n{detalle}")
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(f".{destino.name}.{os.getpid()}.tmp")
    datos = json.dumps(_canonico(v), ensure_ascii=False, indent=2) + "\n"
    try:
        with temporal.open("w", encoding="utf-8") as archivo:
            archivo.write(datos)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, destino)
    finally:
        if temporal.exists():
            temporal.unlink()
    return destino


def cargar(ruta: Path) -> dict:
    """Lee una plantilla y la devuelve **en v2**; ``ValueError`` si no vale.

    Un archivo v1 se convierte en memoria (no se reescribe): quien lo abra ve
    el árbol ``nodos`` completo y, al guardar, queda migrado.
    """
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    errores = validar(datos)
    if errores:
        detalle = "\n".join(f"  - {error}" for error in errores)
        raise ValueError(f"la plantilla no es válida:\n{detalle}")
    return _canonico(datos)


# ---------------------------------------------------------------------------
# Normalización (idéntica para los dos lados)
# ---------------------------------------------------------------------------


def normalizar(texto: Any) -> str:
    """Forma canónica para comparar: sin acentos, minúsculas, sin marcador.

    Se aplica **a la plantilla y al parser** con la misma función. Además de
    bajar a minúsculas y quitar diacríticos, colapsa espacios y recorta hasta
    tres marcadores iniciales seguidos (``1.- Texto`` -> ``texto``). Los
    números sin separador no se tocan para no comerse años ni cantidades.
    """
    if texto is None:
        return ""
    cadena = unicodedata.normalize("NFKD", str(texto))
    cadena = "".join(caracter for caracter in cadena if not unicodedata.combining(caracter))
    cadena = _ESPACIOS.sub(" ", cadena.lower()).strip()
    for _ in range(3):
        sin_marcador = _MARCADOR.sub("", cadena, count=1)
        if sin_marcador == cadena:
            break
        cadena = sin_marcador
    return cadena.strip(_CIERRE)


# ---------------------------------------------------------------------------
# Año de cursada
# ---------------------------------------------------------------------------

_ANIO_CURSADA_PALABRAS = {
    "primero": "1",
    "primer": "1",
    "segundo": "2",
    "tercero": "3",
    "tercer": "3",
    "cuarto": "4",
    "quinto": "5",
    "sexto": "6",
    "septimo": "7",
    "setimo": "7",
    "octavo": "8",
    "noveno": "9",
    "decimo": "10",
}
_ANIO_CURSADA_ROMANOS = {
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def normalizar_anio_cursada(valor: str) -> str:
    """Año de cursada canónico en arábigo (``1``..``10``) o texto normalizado.

    Acepta ``3``, ``3°``, ``3º``, ``3.º``, ``3er``, ``III``, ``tercero`` y
    ``tercer``; sin acentos, mayúsculas ni espacios sobrantes. Si no reconoce
    la forma devuelve el texto normalizado; vacío devuelve ``""``.
    """
    if valor is None:
        return ""
    cadena = unicodedata.normalize("NFKD", str(valor))
    cadena = "".join(
        caracter for caracter in cadena if not unicodedata.combining(caracter)
    )
    limpio = _ESPACIOS.sub(" ", cadena.lower()).strip()
    if not limpio:
        return ""
    compacto = re.sub(r"[.\s°ºª]+", "", limpio)
    coincidencia = re.fullmatch(
        r"(\d{1,2})(?:ro|ra|er|do|da|to|ta|mo|no|vo|o|a)?", compacto
    )
    if coincidencia:
        numero = int(coincidencia.group(1))
        if 1 <= numero <= 10:
            return str(numero)
        return limpio
    if compacto in _ANIO_CURSADA_ROMANOS:
        return _ANIO_CURSADA_ROMANOS[compacto]
    if compacto in _ANIO_CURSADA_PALABRAS:
        return _ANIO_CURSADA_PALABRAS[compacto]
    return limpio


# ---------------------------------------------------------------------------
# Comparación: dos pasadas (plana por tipo + jerarquía informativa)
# ---------------------------------------------------------------------------

# Similitud mínima entre textos normalizados para aceptar un par. Por debajo no
# se empareja: una coincidencia inventada vale menos que una diferencia visible.
UMBRAL_SIMILITUD = 0.86
# Una truncación (el parser cortó la cola o perdió el rótulo inicial) cuenta
# como la misma entrada solo si conserva al menos esta fracción del texto más
# largo. Un fragmento más corto es una entrada partida, no la misma.
UMBRAL_TRUNCADO = 0.45
# Niveles que el parser sí distingue; cualquier otro ``tipo`` es un envoltorio
# que el parser no modela.
_NIVELES_PARSER = ("unidad", "punto", "subpunto", "nodo")
# Raíces de tipo que pueden ser nivel de unidad o envoltorio, según sus hijos.
_RAICES_CONTENEDOR = (
    "bolilla",
    "eje",
    "guia",
    "modulo",
    "capitulo",
    "seccion",
    "taller",
    "bloque",
    "nucleo",
    "tema",
    "parte",
)
# Rótulo de nivel al inicio de un título de padre: «UNIDAD 2. …», «Bloque I: …».
# Numeral obligatorio para no comerse títulos como «Unidad de análisis».
_ROTULO_PADRE = re.compile(
    r"^(?:unidad(?:\s+tematic[ao])?|bolilla|eje(?:\s+tematic[ao])?"
    r"|nucleo|bloque(?:\s+tematico)?|modulo|capitulo|guia|tema|parte|seccion|taller)"
    r"\s+(?:[ivxlcdm]+|\d+)\s*[.:)\-–—]?\s*"
)


def _titulo(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    for clave in ("titulo", "texto", "contenido", "etiqueta", "nombre", "cruda"):
        valor = item.get(clave)
        if isinstance(valor, str) and valor.strip():
            return valor
    return ""


def _texto_cita(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    for clave in ("texto", "cruda", "titulo", "descripcion"):
        valor = item.get(clave)
        if isinstance(valor, str) and valor.strip():
            return valor
    autores = item.get("autores")
    if isinstance(autores, list):
        return "; ".join(str(autor) for autor in autores if autor)
    return ""


def _pagina(item: Any) -> int:
    if isinstance(item, dict):
        valor = item.get("pagina")
        if isinstance(valor, int):
            return valor
    return 0


def _dif(
    tipo: str,
    nivel: str,
    esperado: str,
    obtenido: str,
    contexto: str,
    pagina: int,
    detalle: str,
) -> dict[str, Any]:
    return {
        "tipo": tipo,
        "nivel": nivel,
        "esperado": esperado or "",
        "obtenido": obtenido or "",
        "contexto": contexto,
        "pagina": pagina,
        "detalle": detalle,
    }


def _limpiar_borde(texto: str) -> str:
    """Quita viñetas y cierre para comparar contención, sin tocar el interior."""
    return texto.replace("●", "").strip(" .;,·•-–—")


def _contiene(contenedor: str, contenido: str) -> bool:
    return bool(contenido) and _limpiar_borde(contenido) in _limpiar_borde(contenedor)


def _cubre(esperado: str, piezas: list[str]) -> bool:
    """¿Las ``piezas`` cubren ``esperado``? Solo conectores y puntuación restan."""
    resto = _limpiar_borde(esperado)
    for pieza in piezas:
        limpia = _limpiar_borde(pieza)
        if not limpia or len(limpia) < 3 or limpia not in resto:
            return False
        resto = resto.replace(limpia, " ", 1)
    resto = _CONECTORES.sub(" ", resto)
    return not re.sub(r"[\W_]+", "", resto)


def _nivel_por_profundidad(profundidad: int) -> str:
    if 1 <= profundidad <= len(_NIVELES_NOMBRADOS):
        return _NIVELES_NOMBRADOS[profundidad - 1]
    return "nodo"


def _abreviatura(tipo: Any, profundidad: int) -> str:
    """Letra de contexto: B (bloque), U (unidad), P (punto), S (subpunto)…

    El ``tipo`` del nodo manda; si no hay, se cae a la letra por profundidad.
    Es solo presentación: no valida ni restringe nada.
    """
    plano = normalizar(tipo)
    for prefijo, letra in _ABREVIATURAS:
        if plano.startswith(prefijo):
            return letra
    return _nivel_por_profundidad(profundidad)[0].upper()


def _normalizar_esperados(
    esperados: list[Any], obtenidos: list[str], *, nivel: str, texto
) -> list[str]:
    """Normaliza la plantilla y quita el rótulo solo si el parser no lo trae.

    La plantilla copia el título literal del documento (``UNIDAD TEMÁTICA IV:
    …``), mientras que el parser suele guardar ese rótulo en ``etiqueta`` y
    dejar el ``titulo`` sin él. Para no reportar una diferencia falsa se quita
    el rótulo del esperado **solo** cuando ningún obtenido del mismo grupo
    empieza con ese rótulo exacto. Si el parser también lo conserva, se compara
    tal cual: un rótulo perdido cuando importa no se tapa.
    """
    rotulos = {
        coincidencia.group(0).rstrip()
        for obtenido in obtenidos
        if (coincidencia := _ROTULO_CONTENEDOR.match(obtenido))
    }
    normalizados: list[str] = []
    for item in esperados:
        canonico = normalizar(texto(item))
        if nivel not in ("cita", "metadato"):
            coincidencia = _ROTULO_CONTENEDOR.match(canonico)
            if coincidencia and coincidencia.group(0).rstrip() not in rotulos:
                canonico = canonico[coincidencia.end() :]
        normalizados.append(canonico)
    return normalizados


# ---------------------------------------------------------------------------
# Aplanado: plantilla y parser en registros por tipo efectivo
# ---------------------------------------------------------------------------


def _es_raiz_contenedor(tipo: str) -> bool:
    return any(tipo.startswith(raiz) for raiz in _RAICES_CONTENEDOR)


def _tipo_efectivo(
    nodo: dict, memo: dict[int, str], dentro_de_unidad: bool = False
) -> str:
    """Tipo con el que se agrupa un nodo de la plantilla.

    ``unidad``/``punto``/``subpunto`` se respetan. Un tipo contenedor
    (``bolilla``, ``bloque temático``, ``eje``, ``guía``…) que cuelga puntos es
    el nivel de unidad; si envuelve unidades (u otros contenedores) es un
    envoltorio que el parser no modela y conserva su nombre. Un contenedor
    dentro de una unidad es siempre un envoltorio: sus hijos se comparan por
    su propio tipo. Cualquier otro tipo libre se trata como ``nodo`` genérico.
    """
    ident = id(nodo)
    if ident in memo:
        return memo[ident]
    tipo = _normalizar_tipo(nodo.get("tipo", ""))
    if tipo in _NIVELES_PARSER:
        memo[ident] = tipo
        return tipo
    hijos = [hijo for hijo in (nodo.get("hijos") or []) if isinstance(hijo, dict)]
    if tipo and _es_raiz_contenedor(tipo):
        if dentro_de_unidad:
            memo[ident] = tipo
            return tipo
        tipos_hijos = [
            _tipo_efectivo(hijo, memo, dentro_de_unidad=False) for hijo in hijos
        ]
        if not tipos_hijos or all(
            efectivo in ("punto", "subpunto", "nodo") for efectivo in tipos_hijos
        ):
            memo[ident] = "unidad"
        else:
            memo[ident] = tipo
        return memo[ident]
    memo[ident] = "nodo"
    return "nodo"


def _registro_cita(
    cita: Any, *, ruta: str, padre: str, padre_titulo: str
) -> dict[str, Any]:
    datos = cita if isinstance(cita, dict) else {}
    return {
        "texto": _texto_cita(datos),
        "categoria": datos.get("categoria") or "",
        "pagina": _pagina(datos),
        "ruta": ruta,
        "padre": padre,
        "padre_titulo": padre_titulo,
        "origen": datos,
    }


def _plano_plantilla(plantilla: dict) -> tuple[list[dict], list[dict]]:
    """Nodos y citas de la plantilla en recorrido DFS, con su ruta legible."""
    nodos: list[dict] = []
    citas: list[dict] = []
    memo: dict[int, str] = {}

    def recorrer(
        lista: Any,
        padre: str,
        padre_titulo: str,
        profundidad: int,
        padre_unidad: bool = False,
    ) -> None:
        for indice, nodo in enumerate(lista or [], 1):
            if not isinstance(nodo, dict):
                continue
            tipo = _tipo_efectivo(nodo, memo, padre_unidad)
            letra = _abreviatura(nodo.get("tipo"), profundidad)
            ruta = f"{padre} · {letra}{indice}" if padre else f"{letra}{indice}"
            titulo = nodo.get("titulo", "")
            nodos.append(
                {
                    "tipo": tipo,
                    "texto": titulo,
                    "ruta": ruta,
                    "padre": padre,
                    "padre_titulo": padre_titulo,
                }
            )
            for numero, cita in enumerate(nodo.get("citas") or [], 1):
                citas.append(
                    _registro_cita(
                        cita,
                        ruta=f"{ruta} · cita {numero}",
                        padre=ruta,
                        padre_titulo=titulo,
                    )
                )
            recorrer(
                nodo.get("hijos") or [],
                ruta,
                titulo,
                profundidad + 1,
                tipo == "unidad",
            )

    recorrer(plantilla.get("nodos") or [], "", "", 1)
    for numero, cita in enumerate(plantilla.get("citas_generales") or [], 1):
        citas.append(
            _registro_cita(cita, ruta=f"general · cita {numero}", padre="", padre_titulo="")
        )
    return nodos, citas


def _hijos_de(nodo: Any) -> list[Any]:
    """Hijos de un nodo del parser (``puntos``, ``subpuntos`` o ``hijos``)."""
    if not isinstance(nodo, dict):
        return []
    for clave in ("hijos", "puntos", "subpuntos"):
        valor = nodo.get(clave)
        if isinstance(valor, list):
            return valor
    return []


def _plano_parser(parsed: dict) -> tuple[list[dict], list[dict]]:
    """Nodos y citas del parser con el mismo aspecto que los de la plantilla."""
    nodos: list[dict] = []
    citas: list[dict] = []
    inline: set[tuple[str, tuple[str, str]]] = set()
    indice: dict[tuple[str, str], dict] = {}

    def recorrer(
        lista: Any, tipo: str, padre: str, padre_titulo: str, profundidad: int
    ) -> None:
        for indice_nodo, nodo in enumerate(lista or [], 1):
            if isinstance(nodo, dict) and nodo.get("tipo_contenedor"):
                tipo = str(nodo.get("tipo_contenedor"))
                # Bolilla/eje/bloque con puntos: el parser lo usa como nivel de
                # unidad; un envoltorio sin puntos (parte/bloque) conserva su
                # tipo para no falsear la jerarquía.
                if tipo != "unidad" and (nodo.get("puntos") or tipo == "bolilla"):
                    tipo = "unidad"
            letra = _abreviatura(tipo, profundidad)
            ruta = f"{padre} · {letra}{indice_nodo}" if padre else f"{letra}{indice_nodo}"
            titulo = _titulo(nodo)
            etiqueta = nodo.get("etiqueta") if isinstance(nodo, dict) else ""
            if (
                isinstance(etiqueta, str)
                and etiqueta.strip()
                and tipo not in ("punto", "subpunto")
                and not normalizar(titulo).startswith(normalizar(etiqueta))
            ):
                # El rótulo («UNIDAD 4», «PARTE II») es parte del título que
                # escribe la persona; no es texto perdido.
                titulo = f"{etiqueta} {titulo}".strip()
            clave = None
            if isinstance(nodo, dict):
                clave = (
                    nodo.get("numero")
                    if tipo in (
                        "unidad", "parte", "bloque", "guia", "eje", "nucleo",
                        "modulo", "tema", "seccion", "capitulo", "taller",
                    )
                    else nodo.get("codigo")
                )
            registro = {
                "tipo": tipo,
                "texto": titulo,
                "ruta": ruta,
                "padre": padre,
                "padre_titulo": padre_titulo,
                "pagina": _pagina(nodo),
            }
            nodos.append(registro)
            if clave is not None:
                indice[(tipo, str(clave))] = registro
            citas_inline = nodo.get("citas") if isinstance(nodo, dict) else None
            for numero, cita in enumerate(citas_inline or [], 1):
                if not isinstance(cita, dict):
                    continue
                firma = _firma_cita(cita)
                if (ruta, firma) in inline:
                    continue
                inline.add((ruta, firma))
                citas.append(
                    _registro_cita(
                        cita,
                        ruta=f"{ruta} · cita {numero}",
                        padre=ruta,
                        padre_titulo=titulo,
                    )
                )
            hijos = _hijos_de(nodo)
            if hijos:
                siguiente = (
                    "punto"
                    if tipo in (
                        "unidad", "bolilla", "bloque", "parte", "eje", "nucleo",
                        "modulo", "tema", "seccion", "capitulo", "taller", "guia",
                    )
                    else ("subpunto" if tipo == "punto" else "nodo")
                )
                recorrer(hijos, siguiente, ruta, titulo, profundidad + 1)

    recorrer(parsed.get("unidades") or [], "unidad", "", "", 1)

    # Citas de nivel superior: se cuelgan del nodo que declara su alcance. Si
    # el nodo también las lleva inline, no se cuentan dos veces.
    numeros: dict[str, int] = {}
    for cita in parsed.get("citas") or []:
        if not isinstance(cita, dict):
            continue
        alcance = cita.get("alcance_nodo")
        alcance = alcance if isinstance(alcance, dict) else {}
        tipo = alcance.get("tipo") or cita.get("alcance") or ""
        codigo = alcance.get("codigo")
        if codigo is None:
            codigo = cita.get("punto") if tipo == "punto" else None
        if codigo is None and tipo == "unidad":
            codigo = cita.get("unidad")
        padre = indice.get((tipo, str(codigo))) if codigo is not None else None
        ruta_padre = padre["ruta"] if padre is not None else ""
        padre_titulo = padre["texto"] if padre is not None else ""
        firma = _firma_cita(cita)
        if (ruta_padre, firma) in inline:
            continue
        numeros[ruta_padre] = numeros.get(ruta_padre, 0) + 1
        citas.append(
            _registro_cita(
                cita,
                ruta=(
                    f"{ruta_padre} · cita {numeros[ruta_padre]}"
                    if ruta_padre
                    else f"cita {numeros[ruta_padre]}"
                ),
                padre=ruta_padre,
                padre_titulo=padre_titulo,
            )
        )
    return nodos, citas


def _firma_cita(cita: Any) -> tuple[str, str]:
    """Firma (texto, categoría) normalizada de una cita."""
    if not isinstance(cita, dict):
        return ("", "")
    return (
        normalizar(_texto_cita(cita)),
        normalizar(cita.get("categoria") or ""),
    )


# ---------------------------------------------------------------------------
# Alineamiento de un grupo
# ---------------------------------------------------------------------------


def _emparejar(
    ne: list[str], no: list[str]
) -> tuple[list[tuple[int, int]], set[int], set[int]]:
    """Empareja por texto: exacto, truncación (prefijo o sufijo) y similitud.

    Los candidatos se ordenan por similitud y, si empatan, por orden. Una
    truncación (el parser cortó el final o perdió el rótulo inicial) solo vale
    si conserva al menos :data:`UMBRAL_TRUNCADO` del texto más largo; por
    debajo es una entrada partida, no la misma.

    Devuelve los pares y los índices libres de cada lado.
    """
    libres_e = set(range(len(ne)))
    libres_o = set(range(len(no)))
    pares: list[tuple[int, int]] = []

    for i in sorted(libres_e):
        if i not in libres_e:
            continue
        for j in sorted(libres_o):
            if j in libres_o and ne[i] and ne[i] == no[j]:
                libres_e.discard(i)
                libres_o.discard(j)
                pares.append((i, j))
                break

    candidatos: list[tuple[float, int, int]] = []
    for i in libres_e:
        for j in libres_o:
            a, b = ne[i], no[j]
            if not a or not b:
                continue
            corto, largo = sorted((len(a), len(b)))
            truncado = (
                a.startswith(b)
                or b.startswith(a)
                or a.endswith(b)
                or b.endswith(a)
            )
            ratio = SequenceMatcher(None, a, b).ratio()
            if truncado and corto >= UMBRAL_TRUNCADO * largo:
                candidatos.append((-ratio, i, j))
            elif ratio >= UMBRAL_SIMILITUD:
                candidatos.append((-ratio, i, j))
    for _, i, j in sorted(candidatos):
        if i in libres_e and j in libres_o:
            libres_e.discard(i)
            libres_o.discard(j)
            pares.append((i, j))

    return pares, libres_e, libres_o


def _comparar_grupo(
    esperados: list[dict],
    obtenidos: list[dict],
    *,
    nivel: str,
    diffs: list[dict],
) -> tuple[int, list[tuple[dict, dict]]]:
    """Alinea un grupo plano; devuelve coincidencias y parejas 1:1.

    Una fusión (dos o más entradas de la plantilla dentro de una del parser) y
    un partido (una entrada de la plantilla repartida en dos del parser)
    cuentan como una coincidencia cada uno: explican sus entradas sin inventar
    faltas.
    """
    if not esperados:
        return 0, []
    no = [normalizar(registro["texto"]) for registro in obtenidos]
    ne = _normalizar_esperados(
        esperados, no, nivel=nivel, texto=lambda registro: registro["texto"]
    )

    def pagina_lado(registros: list[dict], indice: int) -> int:
        return registros[indice].get("pagina", 0)

    # Mismo conjunto en otro orden: se informa el desplazamiento y se sigue
    # comparando el contenido de cada pareja.
    if len(ne) == len(no) and ne != no and Counter(ne) == Counter(no):
        usados: set[int] = set()
        pares: list[tuple[int, int]] = []
        for indice, canonico in enumerate(ne):
            obtenido = next(
                posicion
                for posicion, candidato in enumerate(no)
                if posicion not in usados and candidato == canonico
            )
            usados.add(obtenido)
            pares.append((indice, obtenido))
            if indice != obtenido:
                diffs.append(
                    _dif(
                        "orden",
                        nivel,
                        esperados[indice]["texto"],
                        obtenidos[obtenido]["texto"],
                        esperados[indice]["ruta"],
                        pagina_lado(obtenidos, obtenido),
                        f"esperado en la posición {indice + 1}, "
                        f"obtenido en la {obtenido + 1}",
                    )
                )
        for indice, obtenido in pares:
            _comparar_par(esperados, obtenidos, indice, obtenido, ne, no, nivel, diffs)
        return len(pares), [(esperados[i], obtenidos[j]) for i, j in pares]

    pares, libres_e, libres_o = _emparejar(ne, no)

    # Un grupo con un solo ítem de cada lado es el mismo lugar con otro texto
    # (título cambiado): se informa «texto», no un falta + sobra.
    if len(esperados) == 1 and len(obtenidos) == 1 and libres_e and libres_o:
        diffs.append(
            _dif(
                "texto",
                nivel,
                esperados[0]["texto"],
                obtenidos[0]["texto"],
                esperados[0]["ruta"],
                pagina_lado(obtenidos, 0),
                "el texto cambia en el mismo lugar",
            )
        )
        return 1, [(esperados[0], obtenidos[0])]

    # Fusión: la entrada del parser contiene a la pareja y además a otra(s) de
    # la plantilla. Se reemplaza la pareja por una sola coincidencia y se
    # explican todas las entradas juntas (el resto no se reporta como falta).
    pareja_de = {indice: obtenido for indice, obtenido in pares}
    consumidos: set[int] = set()
    fusiones = 0
    for obtenido in range(len(no)):
        if obtenido in consumidos:
            continue
        junto = no[obtenido]
        dentro = [
            indice
            for indice in range(len(ne))
            if len(ne[indice]) > 3 and _contiene(junto, ne[indice])
        ]
        if len(dentro) < 2:
            continue
        if not all(
            indice in libres_e or pareja_de.get(indice) == obtenido
            for indice in dentro
        ):
            continue
        diffs.append(
            _dif(
                "fusion",
                nivel,
                " + ".join(esperados[indice]["texto"] for indice in dentro),
                obtenidos[obtenido]["texto"],
                esperados[dentro[0]]["ruta"],
                pagina_lado(obtenidos, obtenido),
                f"{len(dentro)} entradas de la plantilla aparecen fusionadas en una",
            )
        )
        for indice in dentro:
            if pareja_de.get(indice) == obtenido:
                pares.remove((indice, obtenido))
            libres_e.discard(indice)
        libres_o.discard(obtenido)
        consumidos.add(obtenido)
        fusiones += 1

    for indice, obtenido in pares:
        _comparar_par(esperados, obtenidos, indice, obtenido, ne, no, nivel, diffs)
    parejas = [(esperados[i], obtenidos[j]) for i, j in pares]

    # Partido: una entrada de la plantilla queda cubierta por dos del parser.
    partidos = 0
    for indice in sorted(libres_e):
        dentro = [
            obtenido
            for obtenido in sorted(libres_o)
            if len(no[obtenido]) > 3 and _contiene(ne[indice], no[obtenido])
        ]
        if len(dentro) != 2 or not _cubre(
            ne[indice], [no[obtenido] for obtenido in dentro]
        ):
            continue
        diffs.append(
            _dif(
                "partido",
                nivel,
                esperados[indice]["texto"],
                " | ".join(obtenidos[obtenido]["texto"] for obtenido in dentro),
                esperados[indice]["ruta"],
                pagina_lado(obtenidos, dentro[0]),
                "una entrada de la plantilla aparece partida en dos",
            )
        )
        parejas.append((esperados[indice], obtenidos[dentro[0]]))
        libres_e.discard(indice)
        for obtenido in dentro:
            libres_o.discard(obtenido)
        partidos += 1

    for indice in sorted(libres_e):
        diffs.append(
            _dif(
                "falta",
                nivel,
                esperados[indice]["texto"],
                "",
                esperados[indice]["ruta"],
                pagina_lado(esperados, indice),
                "no aparece en el parser",
            )
        )
    for obtenido in sorted(libres_o):
        diffs.append(
            _dif(
                "sobra",
                nivel,
                "",
                obtenidos[obtenido]["texto"],
                obtenidos[obtenido]["ruta"],
                pagina_lado(obtenidos, obtenido),
                "no está en la plantilla",
            )
        )
    return len(pares) + fusiones + partidos, parejas


def _comparar_par(
    esperados: list[dict],
    obtenidos: list[dict],
    indice: int,
    obtenido: int,
    ne: list[str],
    no: list[str],
    nivel: str,
    diffs: list[dict],
) -> None:
    """Reporta ``texto`` si los dos lados no son idénticos, y la categoría."""
    if ne[indice] != no[obtenido] and _limpiar_borde(ne[indice]) != _limpiar_borde(
        no[obtenido]
    ):
        truncado = (
            ne[indice]
            and no[obtenido]
            and (
                ne[indice].startswith(no[obtenido])
                or no[obtenido].startswith(ne[indice])
                or ne[indice].endswith(no[obtenido])
                or no[obtenido].endswith(ne[indice])
            )
        )
        if truncado:
            detalle = "truncado" if len(no[obtenido]) < len(ne[indice]) else "sobra cola"
        else:
            detalle = ""
        diffs.append(
            _dif(
                "texto",
                nivel,
                esperados[indice]["texto"],
                obtenidos[obtenido]["texto"],
                esperados[indice]["ruta"],
                obtenidos[obtenido].get("pagina", 0),
                detalle,
            )
        )
    if nivel != "cita":
        return
    categoria_e = normalizar(esperados[indice].get("categoria", ""))
    categoria_o = normalizar(obtenidos[obtenido].get("categoria", ""))
    if categoria_e != categoria_o:
        diffs.append(
            _dif(
                "texto",
                "cita",
                esperados[indice]["texto"],
                obtenidos[obtenido]["texto"],
                esperados[indice]["ruta"],
                obtenidos[obtenido].get("pagina", 0),
                f"categoría esperada {categoria_e or '(vacía)'}, "
                f"obtenida {categoria_o or '(vacía)'}",
            )
        )


# ---------------------------------------------------------------------------
# Jerarquía (segunda pasada, informativa)
# ---------------------------------------------------------------------------


def _padre_canonico(titulo: str) -> str:
    """Título de padre comparable: sin acentos ni rótulo de nivel."""
    return _ROTULO_PADRE.sub("", normalizar(titulo)).strip()


def _comparar_jerarquia(
    parejas: list[tuple[dict, dict]], *, nivel: str, diffs: list[dict]
) -> None:
    """Avisa cuando el mismo título cuelga de padres con distinto título.

    No genera faltas ni sobras: el nodo ya se emparejó por texto. Solo deja
    visible que la jerarquía del parser ubica ese título en otro lugar.
    """
    for esperado, obtenido in parejas:
        padre_e = esperado.get("padre_titulo") or ""
        padre_o = obtenido.get("padre_titulo") or ""
        if not padre_e or not padre_o:
            continue
        if _padre_canonico(padre_e) == _padre_canonico(padre_o):
            continue
        diffs.append(
            _dif(
                "jerarquia_distinta",
                nivel,
                padre_e,
                padre_o,
                esperado["ruta"],
                0,
                "el mismo título cuelga de otro padre",
            )
        )


# ---------------------------------------------------------------------------
# Referencias ``pertenece_a`` y metadatos
# ---------------------------------------------------------------------------


def _referencias(cita: Any) -> list[str]:
    """Ids de nodo declarados en ``pertenece_a`` (texto o lista, sin repetir)."""
    if not isinstance(cita, dict):
        return []
    valor = cita.get("pertenece_a")
    if isinstance(valor, str):
        partes: list[Any] = valor.split(",")
    elif isinstance(valor, (list, tuple)):
        partes = list(valor)
    else:
        return []
    refs: list[str] = []
    for parte in partes:
        referencia = str(parte).strip()
        if referencia and referencia not in refs:
            refs.append(referencia)
    return refs


def _ids_nodos(plantilla: dict) -> set[str]:
    """Ids estables declarados por los nodos de la plantilla."""
    ids: set[str] = set()
    pila = list(plantilla.get("nodos") or [])
    while pila:
        nodo = pila.pop()
        if not isinstance(nodo, dict):
            continue
        valor = nodo.get("id")
        if isinstance(valor, str) and valor.strip():
            ids.add(valor.strip())
        pila.extend(nodo.get("hijos") or [])
    return ids


def _todas_las_citas(plantilla: dict) -> list[dict]:
    """Citas de la plantilla en cualquier profundidad, generales incluidas."""
    citas: list[Any] = list(plantilla.get("citas_generales") or [])
    pila = list(plantilla.get("nodos") or [])
    while pila:
        nodo = pila.pop()
        if not isinstance(nodo, dict):
            continue
        citas.extend(nodo.get("citas") or [])
        pila.extend(nodo.get("hijos") or [])
    return [cita for cita in citas if isinstance(cita, dict)]


def _firmas_citas(item: Any, firmas: set[tuple[str, str]]) -> None:
    """Acumula firmas de todas las citas de un lado (parser o plantilla)."""
    if isinstance(item, dict):
        for cita in item.get("citas") or []:
            if isinstance(cita, dict):
                firmas.add(_firma_cita(cita))
        for clave in ("unidades", "puntos", "subpuntos", "hijos"):
            _firmas_citas(item.get(clave) or [], firmas)
    elif isinstance(item, list):
        for hijo in item:
            _firmas_citas(hijo, firmas)


def _revisar_referencias(plantilla: dict, ids: set[str], diffs: list[dict]) -> None:
    """Reporta ``pertenece_a`` que apuntan a ids que no existen.

    No descarta nada: la cita se compara igual y el desvío queda visible como
    ``referencia_inexistente``.
    """

    def revisar(citas: Any, contexto: str) -> None:
        for indice, cita in enumerate(citas or [], 1):
            if not isinstance(cita, dict):
                continue
            etiqueta = f"{contexto} · cita {indice}" if contexto else f"cita {indice}"
            for referencia in _referencias(cita):
                if referencia in ids:
                    continue
                diffs.append(
                    _dif(
                        "referencia_inexistente",
                        "cita",
                        _texto_cita(cita),
                        referencia,
                        etiqueta,
                        0,
                        f"pertenece_a apunta a un nodo que no está en la "
                        f"plantilla: {referencia}",
                    )
                )

    def recorrer(nodos: Any, contexto: str, profundidad: int) -> None:
        for indice, nodo in enumerate(nodos or [], 1):
            if not isinstance(nodo, dict):
                continue
            letra = _abreviatura(nodo.get("tipo"), profundidad)
            actual = f"{letra}{indice}"
            lugar = f"{contexto} · {actual}" if contexto else actual
            revisar(nodo.get("citas") or [], lugar)
            recorrer(nodo.get("hijos") or [], lugar, profundidad + 1)

    recorrer(plantilla.get("nodos") or [], "", 1)
    revisar(plantilla.get("citas_generales") or [], "general")


def _plano(valor: Any) -> str:
    """Aplana un valor del parser (lista de equipo, número) a texto comparable."""
    if valor is None:
        return ""
    if isinstance(valor, str):
        return valor
    if isinstance(valor, (int, float)):
        return str(valor)
    if isinstance(valor, list):
        return "; ".join(_plano(item) for item in valor if item not in (None, ""))
    if isinstance(valor, dict):
        partes = [
            f"{clave}: {_plano(dato)}"
            for clave, dato in valor.items()
            if dato not in (None, "", [])
        ]
        return "; ".join(partes)
    return str(valor)


def _valor_meta(parsed: dict, campo: str) -> Any:
    metadatos = parsed.get("metadatos")
    if not isinstance(metadatos, dict):
        metadatos = {}
    if campo == "tipo_documento":
        return parsed.get("tipo_documento") or metadatos.get("tipo_documento")
    for clave in _MAPA_META.get(campo, ()):
        if clave in metadatos and metadatos[clave] not in (None, ""):
            return metadatos[clave]
    return metadatos.get(campo)


def _comparar_metadatos(v: dict, parsed: dict, diffs: list[dict]) -> None:
    metadatos = v.get("metadatos") or {}
    if not isinstance(metadatos, dict):
        return
    for campo in CAMPOS_META:
        esperado = metadatos.get(campo, "")
        if not isinstance(esperado, str) or not esperado.strip():
            continue
        obtenido = _plano(_valor_meta(parsed, campo))
        normalizar_campo = (
            normalizar_anio_cursada if campo == "anio_cursada" else normalizar
        )
        if normalizar_campo(esperado) == normalizar_campo(obtenido):
            continue
        diffs.append(
            _dif(
                "meta",
                "metadato",
                esperado,
                obtenido,
                campo,
                0,
                "el metadato de la plantilla no coincide con el parser"
                if obtenido
                else "el parser no informó este metadato",
            )
        )


# ---------------------------------------------------------------------------
# Comparación completa
# ---------------------------------------------------------------------------


def _agrupar(
    plantilla: dict, parsed: dict
) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Registros por tipo efectivo a cada lado, en orden de aparición."""
    nodos_e, citas_e = _plano_plantilla(plantilla)
    nodos_o, citas_o = _plano_parser(parsed)
    esperados: dict[str, list[dict]] = {}
    obtenidos: dict[str, list[dict]] = {}
    for registro in nodos_e:
        esperados.setdefault(registro["tipo"], []).append(registro)
    for registro in nodos_o:
        obtenidos.setdefault(registro["tipo"], []).append(registro)
    if citas_e:
        esperados["cita"] = citas_e
        obtenidos["cita"] = citas_o
    return esperados, obtenidos


def _filtrar_citas(
    esperados: list[dict],
    obtenidos: list[dict],
    plantilla: dict,
    parsed: dict,
) -> tuple[list[dict], list[dict]]:
    """Aplica ``pertenece_a``: no duplica ni reporta de más una cita referida."""
    referenciadas = {
        _firma_cita(cita) for cita in _todas_las_citas(plantilla) if _referencias(cita)
    }
    presentes: set[tuple[str, str]] = set()
    _firmas_citas(parsed, presentes)
    vistas: dict[tuple[str, str], str] = {}
    filtradas: list[dict] = []
    for registro in esperados:
        referencias = tuple(_referencias(registro.get("origen")))
        if referencias:
            firma = _firma_cita(registro.get("origen") or {})
            if firma in presentes:
                continue
            # La misma cita declarada en dos nodos distintos se compara una
            # sola vez; repetida dentro del mismo nodo es del documento.
            if vistas.get((firma, referencias)) not in (None, registro["padre"]):
                continue
            vistas.setdefault((firma, referencias), registro["padre"])
        filtradas.append(registro)
    if referenciadas:
        obtenidos = [
            registro
            for registro in obtenidos
            if _firma_cita(registro.get("origen") or {}) not in referenciadas
        ]
    return filtradas, obtenidos


def comparar_detallado(v: dict, parsed: dict) -> dict[str, Any]:
    """Compara la plantilla con el parser en dos pasadas y devuelve el detalle.

    Primera pasada **plana por tipo efectivo**: todos los nodos ``unidad`` de
    la plantilla contra todas las unidades del parser, todos los ``punto``
    contra todos los puntos, etc., y todas las citas contra todas las citas.
    Así un nivel que el parser no modela (un bloque que envuelve unidades) no
    corre todo un escalón ni inventa faltas: sus hijos se comparan por su
    propio tipo y el envoltorio se informa una sola vez como
    ``nivel_no_modelado``.

    Segunda pasada **de jerarquía**, informativa: para cada pareja ya
    emparejada se compara el título del padre y se avisa ``jerarquia_distinta``
    si el mismo título cuelga de otro padre. Esos avisos no suman faltas ni
    sobras.

    Devuelve ``diferencias`` (la lista plana de siempre), ``tabla`` (una fila
    por tipo con plantilla/parser/coinciden/faltan/sobran) y ``coincidencias``.
    Una fusión o un partido cuentan como **una** coincidencia; por eso
    ``faltan = plantilla - coinciden`` incluye las entradas que la fusión
    absorbió (no son faltas: están explicadas por el desvío ``fusion``).
    """
    diffs: list[dict] = []
    if not isinstance(v, dict):
        return {
            "diferencias": diffs,
            "tabla": [],
            "coincidencias": {},
            "resumen": resumen(diffs),
        }
    plantilla = _canonico(v)
    parsed = parsed if isinstance(parsed, dict) else {}
    _comparar_metadatos(plantilla, parsed, diffs)

    esperados, obtenidos = _agrupar(plantilla, parsed)
    if "cita" in esperados:
        esperados["cita"], obtenidos["cita"] = _filtrar_citas(
            esperados["cita"], obtenidos.get("cita", []), plantilla, parsed
        )

    tabla: list[dict[str, Any]] = []
    coincidencias: dict[str, int] = {}
    for tipo, registros in esperados.items():
        lado_obtenido = obtenidos.get(tipo, [])
        if tipo not in _NIVELES_PARSER and tipo != "cita" and not lado_obtenido:
            diffs.append(
                _dif(
                    "nivel_no_modelado",
                    tipo,
                    f"{tipo} ({len(registros)})",
                    "",
                    registros[0]["ruta"],
                    0,
                    "el parser no modela este nivel; sus hijos se comparan por tipo",
                )
            )
            tabla.append(
                {
                    "tipo": tipo,
                    "plantilla": len(registros),
                    "parser": 0,
                    "coinciden": 0,
                    "faltan": 0,
                    "sobran": 0,
                    "modelado": False,
                }
            )
            continue
        coinciden, parejas = _comparar_grupo(
            registros, lado_obtenido, nivel=tipo, diffs=diffs
        )
        coincidencias[tipo] = coinciden
        _comparar_jerarquia(parejas, nivel=tipo, diffs=diffs)
        tabla.append(
            {
                "tipo": tipo,
                "plantilla": len(registros),
                "parser": len(lado_obtenido),
                "coinciden": coinciden,
                "faltan": len(registros) - coinciden,
                "sobran": len(lado_obtenido) - coinciden,
                "modelado": True,
            }
        )

    _revisar_referencias(plantilla, _ids_nodos(plantilla), diffs)
    totales = resumen(diffs, coincidencias=coincidencias, tabla=tabla)
    return {
        "diferencias": diffs,
        "tabla": tabla,
        "coincidencias": coincidencias,
        "resumen": totales,
    }


def comparar(v: dict, parsed: dict, *, informativos: bool = False) -> list[dict]:
    """Diferencias entre la plantilla humana ``v`` y un ``parsed.json``.

    Corre las dos pasadas de :func:`comparar_detallado` (plana por tipo
    efectivo y jerarquía informativa) y devuelve la lista plana de
    diferencias. Recorre toda la plantilla (``nodos`` → ``hijos`` → citas, en
    cualquier profundidad) y alinea contra el parser por texto normalizado.
    Solo se compara lo que la plantilla declara: una lista o un campo vacío no
    genera diferencias. ``observaciones`` no es estructura y nunca produce un
    desvío (ver :func:`comparar_observaciones`).

    ``parsed`` se acepta en la forma del motor: ``unidades`` con ``puntos`` y
    ``subpuntos``, más ``citas`` de nivel superior con ``alcance_nodo`` (o
    citas inline si el parser las incrusta). No modifica ninguna de las dos
    entradas. Por defecto deja afuera los avisos puramente informativos
    (``jerarquia_distinta``); con ``informativos=True`` los incluye.
    """
    detalle = comparar_detallado(v, parsed)["diferencias"]
    if informativos:
        return detalle
    # Las notas de jerarquía/nivel no modelado son informativas: no cuentan
    # como diferencia mientras el parser no modele esa capa.
    return [d for d in detalle if d.get("tipo") not in TIPOS_INFORMATIVOS]


def comparar_observaciones(v: dict, parsed: dict) -> str:
    """Aviso informativo si la plantilla declara observaciones y no coinciden.

    Devuelve ``""`` cuando la plantilla no tiene observaciones o cuando el
    parser trae el mismo texto. **No** es una diferencia estructural: no entra
    en :func:`comparar` ni en :func:`resumen`.
    """
    plantilla = _canonico(v) if isinstance(v, dict) else {}
    observaciones = plantilla.get("observaciones") or ""
    if not isinstance(observaciones, str) or not observaciones.strip():
        return ""
    otra = parsed.get("observaciones") if isinstance(parsed, dict) else ""
    otra = otra if isinstance(otra, str) else ""
    if normalizar(observaciones) == normalizar(otra):
        return ""
    recorte = " ".join(observaciones.split())
    if len(recorte) > 100:
        recorte = recorte[:99] + "…"
    return f"observaciones de la plantilla (no comparadas como estructura): {recorte}"


def resumen(
    difs: list[dict],
    *,
    coincidencias: dict[str, int] | None = None,
    tabla: list[dict] | None = None,
) -> dict[str, Any]:
    """Totales por tipo y por nivel, con las claves estándar siempre presentes.

    Los ``tipo`` libres de la plantilla se suman a ``por_nivel`` aunque no
    estén en :data:`NIVELES`: el resumen no impone un vocabulario cerrado.
    ``coincidencias`` viene de :func:`comparar_detallado` y se informa aparte:
    el resumen distingue lo que coincidió (por tipo) de lo que no.
    """
    por_tipo = dict.fromkeys(TIPOS_DIF, 0)
    por_nivel = dict.fromkeys(NIVELES, 0)
    informativas = dict.fromkeys(TIPOS_INFORMATIVOS, 0)
    for dif in difs:
        tipo = dif.get("tipo")
        nivel = dif.get("nivel")
        if tipo in por_tipo:
            por_tipo[tipo] += 1
        if tipo in informativas:
            informativas[tipo] += 1
        if isinstance(nivel, str) and nivel:
            por_nivel[nivel] = por_nivel.get(nivel, 0) + 1
    resultado = {
        "total": len(difs),
        "por_tipo": por_tipo,
        "por_nivel": por_nivel,
        "informativas": informativas,
        "diferencias": {
            tipo: cuenta
            for tipo, cuenta in por_tipo.items()
            if cuenta and tipo not in TIPOS_INFORMATIVOS
        },
        "coincidencias": dict(coincidencias or {}),
    }
    if tabla is not None:
        resultado["tabla"] = tabla
    return resultado
