"""Plantilla de verdad humana: el patrón contra el que se mide el parser.

La verdad se escribe **a mano** (una vez por documento). Nunca se le pasa al
parser: solo sirve para comparar dos versiones del parser entre sí. Por eso el
esquema es pequeño, ordenado como el documento y tolerante a que la persona
deje campos vacíos: un campo vacío significa «no lo declaro», no «falta».

El módulo no conoce PDFs, ni perfiles, ni el estado del motor. Recibe y
devuelve diccionarios; el único efecto de escritura es :func:`guardar`, que
valida antes y reemplaza el archivo de forma atómica.

Esquema (``ESQUEMA_VERSION = 1``)::

    {"esquema": 1, "documento": "...", "proyecto": "...",
     "metadatos": {...}, "formato": "unidad",
     "unidades": [{"tipo": "...", "titulo": "...", "citas": [...],
                   "puntos": [{"titulo": "...", "citas": [...],
                               "subpuntos": [{"titulo": "...", "citas": [...]}]}]}],
     "citas_generales": [...],
     "provenance": {"fecha": "ISO", "autor": "SOVEREIGN", "nota": ""}}

La comparación (:func:`comparar`) normaliza **los dos lados** por igual, alinea
por secuencia dentro de cada contenedor y clasifica cada desvío. Ver
:data:`TIPOS_DIF` y :data:`NIVELES`.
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

ESQUEMA_VERSION = 1

TIPOS_UNIDAD = ("unidad", "bolilla", "eje", "nucleo", "bloque", "capitulo", "guia", "otro")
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
TIPOS_DIF = ("falta", "sobra", "fusion", "partido", "texto", "orden", "meta")
NIVELES = ("unidad", "punto", "subpunto", "cita", "metadato")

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
    r"|nucleo|bloque|modulo|capitulo|taller)"
    r"\s+(?:[ivxlcdm]+|\d+)\s*:\s*"
)
_NIVELES_CON_ROTULO = frozenset({"unidad", "punto", "subpunto"})
# Restos aceptables al comprobar un «partido»: conectores entre los dos trozos.
_CONECTORES = re.compile(r"\b(?:y|e|o|u|de|del|la|el|los|las)\b", re.IGNORECASE)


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
        "formato": "unidad",
        "unidades": [],
        "citas_generales": [],
        "provenance": {
            "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
            "autor": "SOVEREIGN",
            "nota": "",
        },
    }


# ---------------------------------------------------------------------------
# Validación
# ---------------------------------------------------------------------------


def _ciclo(obj: Any, pila: set[int], ruta: str, errores: list[str]) -> None:
    """Detecta referencias circulares antes de recorrer el árbol.

    Un JSON cargado nunca las tiene, pero un dict armado en memoria sí puede
    apuntarse a sí mismo. Detectar el ciclo evita recursión infinita y da un
    error legible en lugar de un ``RecursionError``.
    """
    if not isinstance(obj, (dict, list)):
        return
    if id(obj) in pila:
        errores.append(f"{ruta or 'raíz'}: ciclo imposible (referencia circular)")
        return
    pila.add(id(obj))
    if isinstance(obj, dict):
        for clave, valor in obj.items():
            _ciclo(valor, pila, f"{ruta}.{clave}" if ruta else str(clave), errores)
    else:
        for indice, valor in enumerate(obj):
            _ciclo(valor, pila, f"{ruta}[{indice}]", errores)
    pila.discard(id(obj))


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


def _validar_subpunto(sub: Any, ruta: str, errores: list[str]) -> None:
    if not isinstance(sub, dict):
        errores.append(f"{ruta}: debe ser un objeto")
        return
    titulo = sub.get("titulo")
    if not isinstance(titulo, str) or not titulo.strip():
        errores.append(f"{ruta}.titulo: no puede estar vacío")
    _validar_citas(sub.get("citas", []), f"{ruta}.citas", errores)
    if "subpuntos" in sub:
        errores.append(f"{ruta}.subpuntos: el esquema solo admite un nivel de subpuntos")


def _validar_punto(punto: Any, ruta: str, errores: list[str]) -> None:
    if not isinstance(punto, dict):
        errores.append(f"{ruta}: debe ser un objeto")
        return
    titulo = punto.get("titulo")
    if not isinstance(titulo, str) or not titulo.strip():
        errores.append(f"{ruta}.titulo: no puede estar vacío")
    _validar_citas(punto.get("citas", []), f"{ruta}.citas", errores)
    subpuntos = punto.get("subpuntos", [])
    if not isinstance(subpuntos, list):
        errores.append(f"{ruta}.subpuntos: debe ser una lista")
    else:
        for indice, sub in enumerate(subpuntos):
            _validar_subpunto(sub, f"{ruta}.subpuntos[{indice}]", errores)


def _validar_unidad(unidad: Any, ruta: str, errores: list[str]) -> None:
    if not isinstance(unidad, dict):
        errores.append(f"{ruta}: debe ser un objeto")
        return
    tipo = unidad.get("tipo")
    if tipo not in TIPOS_UNIDAD:
        errores.append(
            f"{ruta}.tipo: {tipo!r} no es válido; usá uno de {', '.join(TIPOS_UNIDAD)}"
        )
    titulo = unidad.get("titulo")
    if not isinstance(titulo, str) or not titulo.strip():
        errores.append(f"{ruta}.titulo: no puede estar vacío")
    _validar_citas(unidad.get("citas", []), f"{ruta}.citas", errores)
    puntos = unidad.get("puntos", [])
    if not isinstance(puntos, list):
        errores.append(f"{ruta}.puntos: debe ser una lista")
    else:
        for indice, punto in enumerate(puntos):
            _validar_punto(punto, f"{ruta}.puntos[{indice}]", errores)


def validar(v: dict) -> list[str]:
    """Errores legibles de la plantilla; ``[]`` si está bien.

    Un campo vacío del contenido (unidad, punto, subpunto) es un error: el
    contenedor existe porque tiene nombre. En cambio los metadatos y
    ``documento`` pueden quedar vacíos mientras la persona completa la
    plantilla.
    """
    errores: list[str] = []
    if not isinstance(v, dict):
        return ["raíz: la plantilla debe ser un objeto JSON"]
    _ciclo(v, set(), "", errores)
    if errores:
        return errores

    if v.get("esquema") != ESQUEMA_VERSION:
        errores.append(
            f"esquema: debe ser {ESQUEMA_VERSION} (encontrado {v.get('esquema')!r})"
        )
    for campo in ("documento", "proyecto"):
        if not isinstance(v.get(campo, ""), str):
            errores.append(f"{campo}: debe ser texto")
    formato = v.get("formato", "unidad")
    if not isinstance(formato, str) or not formato.strip():
        errores.append("formato: debe ser texto no vacío")

    metadatos = v.get("metadatos", {})
    if not isinstance(metadatos, dict):
        errores.append("metadatos: debe ser un objeto")
    else:
        for clave, valor in metadatos.items():
            if not isinstance(valor, str):
                errores.append(f"metadatos.{clave}: debe ser texto")

    unidades = v.get("unidades", [])
    if not isinstance(unidades, list):
        errores.append("unidades: debe ser una lista")
    else:
        for indice, unidad in enumerate(unidades):
            _validar_unidad(unidad, f"unidades[{indice}]", errores)

    _validar_citas(v.get("citas_generales", []), "citas_generales", errores)

    provenance = v.get("provenance", {})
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
    """Valida y escribe la plantilla de forma atómica; devuelve la ruta.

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
    datos = json.dumps(v, ensure_ascii=False, indent=2) + "\n"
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
    """Lee una plantilla y la valida; ``ValueError`` con los errores si no vale."""
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    errores = validar(datos)
    if errores:
        detalle = "\n".join(f"  - {error}" for error in errores)
        raise ValueError(f"la plantilla no es válida:\n{detalle}")
    return datos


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
        if nivel in _NIVELES_CON_ROTULO:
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


def _comparar_citas(
    esperadas: list[Any],
    obtenidas: list[Any],
    contexto: str,
    diffs: list[dict],
) -> None:
    if not esperadas:
        return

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
        esperadas,
        obtenidas,
        nivel="cita",
        texto=_texto_cita,
        pagina=_pagina,
        etiqueta=_etiqueta_hija("cita ", contexto),
        emparejar=emparejar,
        diffs=diffs,
    )


def _comparar_punto(
    esperado: dict,
    obtenido: dict,
    contexto: str,
    indice_citas: dict[str, Any],
    diffs: list[dict],
) -> None:
    if not isinstance(esperado, dict) or not isinstance(obtenido, dict):
        return
    _comparar_lista(
        esperado.get("subpuntos") or [],
        obtenido.get("subpuntos") or [],
        nivel="subpunto",
        texto=_titulo,
        pagina=_pagina,
        etiqueta=_etiqueta_hija("S", contexto),
        emparejar=lambda e, o, ctx: _comparar_citas(
            e.get("citas") or [], _citas_de(o, indice_citas, "subpunto"), ctx, diffs
        ),
        diffs=diffs,
    )
    _comparar_citas(
        esperado.get("citas") or [],
        _citas_de(obtenido, indice_citas, "punto"),
        contexto,
        diffs,
    )


def _comparar_unidad(
    esperado: dict,
    obtenido: dict,
    contexto: str,
    indice_citas: dict[str, Any],
    diffs: list[dict],
) -> None:
    if not isinstance(esperado, dict) or not isinstance(obtenido, dict):
        return
    _comparar_lista(
        esperado.get("puntos") or [],
        obtenido.get("puntos") or [],
        nivel="punto",
        texto=_titulo,
        pagina=_pagina,
        etiqueta=_etiqueta_hija("P", contexto),
        emparejar=lambda e, o, ctx: _comparar_punto(e, o, ctx, indice_citas, diffs),
        diffs=diffs,
    )
    _comparar_citas(
        esperado.get("citas") or [],
        _citas_de(obtenido, indice_citas, "unidad"),
        contexto,
        diffs,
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

    Recorre la plantilla (unidades -> puntos -> subpuntos -> citas) y alinea
    contra el parser por texto normalizado. Solo se compara lo que la
    plantilla declara: una lista o un campo vacío no genera diferencias.

    ``parsed`` se acepta en la forma del motor: ``unidades`` con ``puntos`` y
    ``subpuntos``, más ``citas`` de nivel superior con ``alcance_nodo`` (o
    citas inline si el parser las incrusta). No modifica ninguna de las dos
    entradas.
    """
    diffs: list[dict] = []
    if not isinstance(v, dict):
        return diffs
    parsed = parsed if isinstance(parsed, dict) else {}
    _comparar_metadatos(v, parsed, diffs)
    indice_citas = _indice_citas(parsed)
    _comparar_lista(
        v.get("unidades") or [],
        parsed.get("unidades") or [],
        nivel="unidad",
        texto=_titulo,
        pagina=_pagina,
        etiqueta=_etiqueta_simple("U"),
        emparejar=lambda e, o, ctx: _comparar_unidad(e, o, ctx, indice_citas, diffs),
        diffs=diffs,
    )
    _comparar_citas(
        v.get("citas_generales") or [],
        indice_citas["general"],
        "general",
        diffs,
    )
    return diffs


def resumen(difs: list[dict]) -> dict[str, Any]:
    """Totales por tipo y por nivel, con las claves siempre presentes."""
    por_tipo = dict.fromkeys(TIPOS_DIF, 0)
    por_nivel = dict.fromkeys(NIVELES, 0)
    for dif in difs:
        tipo = dif.get("tipo")
        nivel = dif.get("nivel")
        if tipo in por_tipo:
            por_tipo[tipo] += 1
        if nivel in por_nivel:
            por_nivel[nivel] += 1
    return {"total": len(difs), "por_tipo": por_tipo, "por_nivel": por_nivel}
