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

La comparación (:func:`comparar`) normaliza **los dos lados** por igual,
recorre el árbol completo (1..N niveles), alinea por secuencia dentro de cada
contenedor y clasifica cada desvío. Ver :data:`TIPOS_DIF` y :data:`NIVELES`.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

ESQUEMA_VERSION = 2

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
)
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
    return base


def _nodos_canonicos(nodos: list[Any]) -> list[Any]:
    resultado: list[Any] = []
    for nodo in nodos:
        if not isinstance(nodo, dict):
            resultado.append(nodo)
            continue
        canonico = dict(nodo)
        canonico["tipo"] = _normalizar_tipo(nodo.get("tipo", ""))
        canonico["titulo"] = nodo.get("titulo", "")
        canonico["citas"] = nodo.get("citas", [])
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
# Comparación
# ---------------------------------------------------------------------------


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


def _fusion(partes: list[str], junto: str) -> bool:
    """¿``junto`` contiene a todas las ``partes`` y no es igual a una sola?"""
    if not junto or len(partes) < 2:
        return False
    if junto in partes:
        return False
    return all(len(parte) >= 3 and parte in junto for parte in partes)


def _partido(esperado: str, primero: str, segundo: str) -> bool:
    """¿``esperado`` contiene a los dos obtenidos, que juntos lo cubren?"""
    if not esperado or not primero or not segundo:
        return False
    if len(primero) < 3 or len(segundo) < 3:
        return False
    if primero == esperado or segundo == esperado or primero == segundo:
        return False
    resto = esperado
    for trozo in (primero, segundo):
        if trozo not in resto:
            return False
        resto = resto.replace(trozo, "", 1)
    resto = _CONECTORES.sub(" ", resto)
    return not re.sub(r"[\W_]+", "", resto)


def _etiqueta_simple(prefijo: str):
    def etiqueta(indice: int, _item: Any) -> str:
        return f"{prefijo}{indice + 1}"

    return etiqueta


def _etiqueta_hija(prefijo: str, contexto: str):
    def etiqueta(indice: int, _item: Any) -> str:
        return f"{contexto} · {prefijo}{indice + 1}"

    return etiqueta


def _nivel_por_profundidad(profundidad: int) -> str:
    if 1 <= profundidad <= len(_NIVELES_NOMBRADOS):
        return _NIVELES_NOMBRADOS[profundidad - 1]
    return "nodo"


def _abreviatura(tipo: Any, profundidad: int) -> str:
    """Letra de contexto: B (bloque), U (unidad), P (punto), S (subpunto)…

    El ``tipo`` del nodo manda; si no hay (nodo del parser) se cae a la letra
    por profundidad. Es solo presentación: no valida ni restringe nada.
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
    el rótulo del esperado **solo** cuando ningún obtenido del mismo
    contenedor empieza con ese rótulo exacto. Si el parser también lo
    conserva, se compara tal cual: un rótulo perdido cuando importa no se tapa.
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


def _comparar_lista(
    esperados: list[Any],
    obtenidos: list[Any],
    *,
    nivel: str,
    texto,
    pagina,
    etiqueta,
    emparejar,
    diffs: list[dict],
) -> None:
    """Alinea dos listas por texto normalizado y clasifica cada desvío.

    Sin plantilla (lista esperada vacía) no hay nada que comparar: no se
    inventan diferencias. El alineamiento es por secuencia (``difflib``), no
    por código: el código del parser puede cambiar entre versiones.
    """
    if not esperados:
        return
    no = [normalizar(texto(item)) for item in obtenidos]
    ne = _normalizar_esperados(esperados, no, nivel=nivel, texto=texto)

    # Mismo conjunto, otro orden: se informa el desplazamiento y se empareja
    # por texto para seguir comparando el contenido de cada uno.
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
                        texto(esperados[indice]),
                        texto(obtenidos[obtenido]),
                        etiqueta(indice, esperados[indice]),
                        pagina(obtenidos[obtenido]),
                        f"esperado en la posición {indice + 1}, "
                        f"obtenido en la {obtenido + 1}",
                    )
                )
        for indice, obtenido in pares:
            emparejar(
                esperados[indice],
                obtenidos[obtenido],
                etiqueta(indice, esperados[indice]),
            )
        return

    matcher = SequenceMatcher(None, ne, no, autojunk=False)
    omitidos_esperados: set[int] = set()
    omitidos_obtenidos: set[int] = set()
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for desplazamiento in range(i2 - i1):
                indice = i1 + desplazamiento
                obtenido = j1 + desplazamiento
                if indice in omitidos_esperados or obtenido in omitidos_obtenidos:
                    continue
                emparejar(
                    esperados[indice],
                    obtenidos[obtenido],
                    etiqueta(indice, esperados[indice]),
                )
        elif tag == "delete":
            for indice in range(i1, i2):
                if indice in omitidos_esperados:
                    continue
                diffs.append(
                    _dif(
                        "falta",
                        nivel,
                        texto(esperados[indice]),
                        "",
                        etiqueta(indice, esperados[indice]),
                        pagina(esperados[indice]),
                        "no aparece en el parser",
                    )
                )
        elif tag == "insert":
            for obtenido in range(j1, j2):
                if obtenido in omitidos_obtenidos:
                    continue
                diffs.append(
                    _dif(
                        "sobra",
                        nivel,
                        "",
                        texto(obtenidos[obtenido]),
                        etiqueta(obtenido, obtenidos[obtenido]),
                        pagina(obtenidos[obtenido]),
                        "no está en la plantilla",
                    )
                )
        else:  # replace
            _resolver_replace(
                esperados,
                obtenidos,
                ne,
                no,
                i1,
                i2,
                j1,
                j2,
                nivel=nivel,
                texto=texto,
                pagina=pagina,
                etiqueta=etiqueta,
                emparejar=emparejar,
                diffs=diffs,
                omitidos_esperados=omitidos_esperados,
                omitidos_obtenidos=omitidos_obtenidos,
            )


def _resolver_replace(
    esperados: list[Any],
    obtenidos: list[Any],
    ne: list[str],
    no: list[str],
    i1: int,
    i2: int,
    j1: int,
    j2: int,
    *,
    nivel: str,
    texto,
    pagina,
    etiqueta,
    emparejar,
    diffs: list[dict],
    omitidos_esperados: set[int],
    omitidos_obtenidos: set[int],
) -> None:
    indices_e = list(range(i1, i2))
    indices_o = list(range(j1, j2))

    # Dos entradas de la plantilla que el parser juntó en una.
    if len(indices_e) == 2 and len(indices_o) == 1:
        primero, segundo, unico = indices_e[0], indices_e[1], indices_o[0]
        if _fusion([ne[primero], ne[segundo]], no[unico]):
            diffs.append(
                _dif(
                    "fusion",
                    nivel,
                    f"{texto(esperados[primero])} + {texto(esperados[segundo])}",
                    texto(obtenidos[unico]),
                    etiqueta(primero, esperados[primero]),
                    pagina(obtenidos[unico]),
                    "dos entradas de la plantilla aparecen fusionadas en una",
                )
            )
            omitidos_esperados.add(segundo)
            return

    # Una entrada de la plantilla que el parser partió en dos.
    if len(indices_e) == 1 and len(indices_o) == 2:
        unico, primero, segundo = indices_e[0], indices_o[0], indices_o[1]
        if _partido(ne[unico], no[primero], no[segundo]):
            diffs.append(
                _dif(
                    "partido",
                    nivel,
                    texto(esperados[unico]),
                    f"{texto(obtenidos[primero])} | {texto(obtenidos[segundo])}",
                    etiqueta(unico, esperados[unico]),
                    pagina(obtenidos[primero]),
                    "una entrada de la plantilla aparece partida en dos",
                )
            )
            omitidos_obtenidos.add(segundo)
            return

    # Uno contra uno: puede ser fusión con la entrada siguiente, partido con
    # la obtenida siguiente, o simplemente texto distinto.
    if len(indices_e) == 1 and len(indices_o) == 1:
        indice, obtenido = indices_e[0], indices_o[0]
        siguiente_e = indice + 1
        siguiente_o = obtenido + 1
        if (
            siguiente_e < len(esperados)
            and siguiente_e not in omitidos_esperados
            and _fusion([ne[indice], ne[siguiente_e]], no[obtenido])
        ):
            diffs.append(
                _dif(
                    "fusion",
                    nivel,
                    f"{texto(esperados[indice])} + {texto(esperados[siguiente_e])}",
                    texto(obtenidos[obtenido]),
                    etiqueta(indice, esperados[indice]),
                    pagina(obtenidos[obtenido]),
                    "dos entradas de la plantilla aparecen fusionadas en una",
                )
            )
            omitidos_esperados.add(siguiente_e)
            return
        if (
            siguiente_o < len(obtenidos)
            and siguiente_o not in omitidos_obtenidos
            and _partido(ne[indice], no[obtenido], no[siguiente_o])
        ):
            diffs.append(
                _dif(
                    "partido",
                    nivel,
                    texto(esperados[indice]),
                    f"{texto(obtenidos[obtenido])} | {texto(obtenidos[siguiente_o])}",
                    etiqueta(indice, esperados[indice]),
                    pagina(obtenidos[obtenido]),
                    "una entrada de la plantilla aparece partida en dos",
                )
            )
            omitidos_obtenidos.add(siguiente_o)
            return
        _comparar_par(
            esperados[indice],
            obtenidos[obtenido],
            indice,
            obtenido,
            ne,
            no,
            nivel=nivel,
            texto=texto,
            pagina=pagina,
            etiqueta=etiqueta,
            emparejar=emparejar,
            diffs=diffs,
        )
        return

    # Bloques desiguales de varios elementos: emparejar en orden y declarar
    # los que sobran de cada lado.
    for desplazamiento in range(min(len(indices_e), len(indices_o))):
        indice = indices_e[desplazamiento]
        obtenido = indices_o[desplazamiento]
        _comparar_par(
            esperados[indice],
            obtenidos[obtenido],
            indice,
            obtenido,
            ne,
            no,
            nivel=nivel,
            texto=texto,
            pagina=pagina,
            etiqueta=etiqueta,
            emparejar=emparejar,
            diffs=diffs,
        )
    for indice in indices_e[len(indices_o) :]:
        diffs.append(
            _dif(
                "falta",
                nivel,
                texto(esperados[indice]),
                "",
                etiqueta(indice, esperados[indice]),
                pagina(esperados[indice]),
                "no aparece en el parser",
            )
        )
    for obtenido in indices_o[len(indices_e) :]:
        diffs.append(
            _dif(
                "sobra",
                nivel,
                "",
                texto(obtenidos[obtenido]),
                etiqueta(obtenido, obtenidos[obtenido]),
                pagina(obtenidos[obtenido]),
                "no está en la plantilla",
            )
        )


def _comparar_par(
    esperado: Any,
    obtenido: Any,
    indice: int,
    indice_obtenido: int,
    ne: list[str],
    no: list[str],
    *,
    nivel: str,
    texto,
    pagina,
    etiqueta,
    emparejar,
    diffs: list[dict],
) -> None:
    canonico_e = ne[indice]
    canonico_o = no[indice_obtenido]
    if canonico_e != canonico_o:
        if canonico_e and canonico_o and (
            canonico_o.startswith(canonico_e) or canonico_e.startswith(canonico_o)
        ):
            detalle = "truncado" if len(canonico_o) < len(canonico_e) else "sobra cola"
        else:
            detalle = ""
        diffs.append(
            _dif(
                "texto",
                nivel,
                texto(esperado),
                texto(obtenido),
                etiqueta(indice, esperado),
                pagina(obtenido),
                detalle,
            )
        )
    emparejar(esperado, obtenido, etiqueta(indice, esperado))


def _indice_citas(parsed: dict) -> dict[str, Any]:
    """Citas del parser agrupadas por contenedor (unidad/punto/subpunto/general)."""
    indice: dict[str, Any] = {
        "general": [],
        "unidad": defaultdict(list),
        "punto": defaultdict(list),
        "subpunto": defaultdict(list),
    }
    for cita in parsed.get("citas") or []:
        if not isinstance(cita, dict):
            continue
        item = {
            "texto": _texto_cita(cita),
            "categoria": cita.get("categoria") or "",
            "pagina": _pagina(cita),
        }
        nodo = cita.get("alcance_nodo")
        if not isinstance(nodo, dict):
            nodo = {}
        tipo = nodo.get("tipo") or cita.get("alcance") or ""
        codigo = nodo.get("codigo")
        if codigo is None:
            codigo = cita.get("punto") if tipo == "punto" else None
        if codigo is None and tipo == "unidad":
            codigo = cita.get("unidad")
        if tipo in ("punto", "subpunto", "unidad") and codigo is not None:
            indice[tipo][str(codigo)].append(item)
        else:
            indice["general"].append(item)
    return indice


def _citas_de(obtenido: Any, indice: dict[str, Any], tipo: str) -> list[dict]:
    """Citas inline del contenedor más las que el parser colgó por alcance."""
    inline = []
    if isinstance(obtenido, dict):
        for cita in obtenido.get("citas") or []:
            if isinstance(cita, dict):
                inline.append(
                    {
                        "texto": _texto_cita(cita),
                        "categoria": cita.get("categoria") or "",
                        "pagina": _pagina(cita),
                    }
                )
    externas: list[dict] = []
    if isinstance(obtenido, dict):
        if tipo == "unidad":
            clave = obtenido.get("numero")
            if clave is not None:
                externas = list(indice["unidad"].get(str(clave)) or [])
        elif tipo == "punto":
            clave = obtenido.get("codigo")
            if clave is not None:
                externas = list(indice["punto"].get(str(clave)) or [])
        elif tipo == "subpunto":
            clave = obtenido.get("codigo")
            if clave is not None:
                externas = list(indice["subpunto"].get(str(clave)) or [])
    vistos = set()
    unidas: list[dict] = []
    for cita in [*inline, *externas]:
        firma = (normalizar(cita.get("texto")), normalizar(cita.get("categoria")))
        if firma in vistos:
            continue
        vistos.add(firma)
        unidas.append(cita)
    return unidas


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


def _firma_cita(cita: Any) -> tuple[str, str]:
    """Firma (texto, categoría) normalizada de una cita."""
    if not isinstance(cita, dict):
        return ("", "")
    return (
        normalizar(_texto_cita(cita)),
        normalizar(cita.get("categoria") or ""),
    )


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


def _comparar_citas(
    esperadas: list[Any],
    obtenidas: list[Any],
    contexto: str,
    diffs: list[dict],
    *,
    referenciadas: set[tuple[str, str]] | None = None,
    presentes: set[tuple[str, str]] | None = None,
    vistas: set[tuple[str, str]] | None = None,
) -> None:
    """Compara citas de un contenedor.

    Una cita con ``pertenece_a`` puede estar declarada una sola vez y valer
    para varios nodos: si el parser la trae en cualquiera de ellos cuenta como
    presente. ``vistas`` evita comparar dos veces la misma cita cuando la
    plantilla la repite, y ``referenciadas`` evita reportarla como sobrante en
    otro nodo del que también forma parte.
    """
    if not esperadas:
        return
    referenciadas = referenciadas or set()
    presentes = presentes or set()
    vistas = vistas if vistas is not None else set()
    filtradas: list[Any] = []
    for cita in esperadas:
        if isinstance(cita, dict) and _referencias(cita):
            firma = _firma_cita(cita)
            if firma in presentes:
                continue
            if firma in vistas:
                continue
            vistas.add(firma)
        filtradas.append(cita)
    if not filtradas:
        return
    if referenciadas:
        obtenidas = [
            cita
            for cita in obtenidas
            if not (isinstance(cita, dict) and _firma_cita(cita) in referenciadas)
        ]

    def emparejar(esperada, obtenida, etiqueta):
        categoria_e = normalizar(esperada.get("categoria") if isinstance(esperada, dict) else "")
        categoria_o = normalizar(obtenida.get("categoria") if isinstance(obtenida, dict) else "")
        if categoria_e != categoria_o:
            diffs.append(
                _dif(
                    "texto",
                    "cita",
                    _texto_cita(esperada),
                    _texto_cita(obtenida),
                    etiqueta,
                    _pagina(obtenida),
                    f"categoría esperada {categoria_e or '(vacía)'}, "
                    f"obtenida {categoria_o or '(vacía)'}",
                )
            )

    _comparar_lista(
        filtradas,
        obtenidas,
        nivel="cita",
        texto=_texto_cita,
        pagina=_pagina,
        etiqueta=_etiqueta_hija("cita ", contexto),
        emparejar=emparejar,
        diffs=diffs,
    )


def _hijos_de(nodo: Any) -> list[Any]:
    """Hijos de un nodo, sea de la plantilla (``hijos``) o del parser.

    El parser anida en ``puntos`` (unidad) y ``subpuntos`` (punto); la
    plantilla usa ``hijos`` a cualquier profundidad. Se respeta el orden de
    preferencia para no mezclar niveles.
    """
    if not isinstance(nodo, dict):
        return []
    for clave in ("hijos", "puntos", "subpuntos"):
        valor = nodo.get(clave)
        if isinstance(valor, list):
            return valor
    return []


def _citas_nodo(obtenido: Any, indice_citas: dict[str, Any], profundidad: int) -> list[dict]:
    """Citas del nodo del parser según el nivel: 1 unidad, 2 punto, 3 subpunto."""
    if profundidad <= len(_NIVELES_NOMBRADOS):
        tipo = _NIVELES_NOMBRADOS[profundidad - 1]
    else:
        tipo = ""
    return _citas_de(obtenido, indice_citas, tipo)


def _comparar_nodos(
    esperados: list[Any],
    obtenidos: list[Any],
    *,
    profundidad: int,
    contexto: str,
    indice_citas: dict[str, Any],
    diffs: list[dict],
    referenciadas: set[tuple[str, str]] | None = None,
    presentes: set[tuple[str, str]] | None = None,
    vistas: set[tuple[str, str]] | None = None,
) -> None:
    """Compara un nivel del árbol y baja a los hijos de cada par alineado.

    Funciona igual con 1, 3 o N niveles: la plantilla aporta ``hijos`` y el
    parser ``puntos``/``subpuntos``. Cada desvío lleva ``contexto`` con la
    cadena de abreviaturas (``B1 · U2 · P3``).
    """
    nivel = _nivel_por_profundidad(profundidad)

    def etiqueta(indice: int, item: Any) -> str:
        tipo = item.get("tipo") if isinstance(item, dict) else ""
        letra = _abreviatura(tipo, profundidad)
        actual = f"{letra}{indice + 1}"
        return f"{contexto} · {actual}" if contexto else actual

    def emparejar(esperado: Any, obtenido: Any, ctx: str) -> None:
        esperado = esperado if isinstance(esperado, dict) else {}
        obtenido = obtenido if isinstance(obtenido, dict) else {}
        _comparar_citas(
            esperado.get("citas") or [],
            _citas_nodo(obtenido, indice_citas, profundidad),
            ctx,
            diffs,
            referenciadas=referenciadas,
            presentes=presentes,
            vistas=vistas,
        )
        _comparar_nodos(
            esperado.get("hijos") or [],
            _hijos_de(obtenido),
            profundidad=profundidad + 1,
            contexto=ctx,
            indice_citas=indice_citas,
            diffs=diffs,
            referenciadas=referenciadas,
            presentes=presentes,
            vistas=vistas,
        )

    _comparar_lista(
        esperados,
        obtenidos,
        nivel=nivel,
        texto=_titulo,
        pagina=_pagina,
        etiqueta=etiqueta,
        emparejar=emparejar,
        diffs=diffs,
    )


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
        if normalizar(esperado) == normalizar(obtenido):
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


def comparar(v: dict, parsed: dict) -> list[dict]:
    """Diferencias entre la plantilla humana ``v`` y un ``parsed.json``.

    Recorre la plantilla completa (``nodos`` → ``hijos`` → citas, en cualquier
    profundidad) y alinea contra el parser por texto normalizado. Solo se
    compara lo que la plantilla declara: una lista o un campo vacío no genera
    diferencias. ``observaciones`` no es estructura y nunca produce un desvío
    (ver :func:`comparar_observaciones`).

    ``parsed`` se acepta en la forma del motor: ``unidades`` con ``puntos`` y
    ``subpuntos``, más ``citas`` de nivel superior con ``alcance_nodo`` (o
    citas inline si el parser las incrusta). No modifica ninguna de las dos
    entradas.
    """
    diffs: list[dict] = []
    if not isinstance(v, dict):
        return diffs
    plantilla = _canonico(v)
    parsed = parsed if isinstance(parsed, dict) else {}
    _comparar_metadatos(plantilla, parsed, diffs)
    indice_citas = _indice_citas(parsed)
    # Citas con varias pertenencias: cuentan como presentes si el parser las
    # trae en cualquiera de sus nodos y no se comparan dos veces.
    referenciadas = {
        _firma_cita(cita)
        for cita in _todas_las_citas(plantilla)
        if _referencias(cita)
    }
    presentes: set[tuple[str, str]] = set()
    _firmas_citas(parsed, presentes)
    vistas: set[tuple[str, str]] = set()
    _comparar_nodos(
        plantilla.get("nodos") or [],
        parsed.get("unidades") or [],
        profundidad=1,
        contexto="",
        indice_citas=indice_citas,
        diffs=diffs,
        referenciadas=referenciadas,
        presentes=presentes,
        vistas=vistas,
    )
    _comparar_citas(
        plantilla.get("citas_generales") or [],
        indice_citas["general"],
        "general",
        diffs,
        referenciadas=referenciadas,
        presentes=presentes,
        vistas=vistas,
    )
    _revisar_referencias(plantilla, _ids_nodos(plantilla), diffs)
    return diffs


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


def resumen(difs: list[dict]) -> dict[str, Any]:
    """Totales por tipo y por nivel, con las claves estándar siempre presentes.

    Los ``tipo`` libres de la plantilla se suman a ``por_nivel`` aunque no
    estén en :data:`NIVELES`: el resumen no impone un vocabulario cerrado.
    """
    por_tipo = dict.fromkeys(TIPOS_DIF, 0)
    por_nivel = dict.fromkeys(NIVELES, 0)
    for dif in difs:
        tipo = dif.get("tipo")
        nivel = dif.get("nivel")
        if tipo in por_tipo:
            por_tipo[tipo] += 1
        if isinstance(nivel, str) and nivel:
            por_nivel[nivel] = por_nivel.get(nivel, 0) + 1
    return {"total": len(difs), "por_tipo": por_tipo, "por_nivel": por_nivel}
