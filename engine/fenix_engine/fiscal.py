"""Revisor previo de la plantilla de verdad humana.

Agrupa posibles errores humanos **antes** de dar una plantilla por cerrada.
Nunca corrige, borra ni modifica nada: recibe la plantilla (y opcionalmente las
páginas extraídas) y devuelve una lista de hallazgos determinista.

Cada hallazgo tiene la forma::

    {"codigo": "duplicado_exacto", "severidad": "alta", "nivel": "nodo",
     "contexto": "B1 · U2 · P3", "mensaje": "...", "ids": ["n1", "n2"],
     "pagina": -1, "evidencia": "fragmento ≤120"}

``pagina`` es el índice 0-based dentro de ``paginas``; ``-1`` cuando el
hallazgo no se apoya en el texto del documento. ``evidencia`` queda vacía en
esos casos.

Sin IA: solo normalización, conteos y :class:`difflib.SequenceMatcher`. El
agrupamiento de casi duplicados usa un índice invertido de palabras raras para
no comparar todos los pares: 10.000 nodos no son un problema.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from typing import Any

# Códigos que puede devolver :func:`revisar`, en el orden en que se documentan.
CODIGOS = (
    "duplicado_exacto",
    "duplicado_casi",
    "no_aparece_en_documento",
    "pertenencia_inexistente",
    "categoria_invalida",
    "titulo_truncado",
    "jerarquia_rara",
    "metadato_contradictorio",
)

# Mismo vocabulario sugerido que ``fenix_engine.verdad``. La plantilla puede
# declarar su propia lista en ``tipos_nodo`` (texto libre en el esquema v2).
TIPOS_NODO = (
    "unidad",
    "punto",
    "subpunto",
    "nodo",
    "bolilla",
    "eje",
    "nucleo",
    "bloque",
    "bloque temático",
    "capitulo",
    "guia",
    "tema",
    "modulo",
    "taller",
    "seccion",
    "parte",
    "otro",
)
# Mismas categorías cerradas que el esquema de verdad.
CATEGORIAS_CITA = (
    "obligatoria",
    "complementaria",
    "especifica",
    "ampliatoria",
    "especial",
    "general",
)

CONECTORES_FINALES = frozenset(
    {"y", "e", "o", "de", "del", "en", "con", "por", "para", "la", "el"}
)
ORDEN_SEVERIDAD = {"alta": 0, "media": 1, "baja": 2}

# Marcador inicial de un título o cita: ``1.``, ``1.1.``, ``2)``, ``a)``,
# ``iv.``, ``-``, ``●``. Se exige separador después del número para no comerse
# un año (``2015``) ni una cantidad que abre la frase.
_MARCADOR = re.compile(
    r"^\s*(?:"
    r"\d+(?:\.\d+)+\.?"
    r"|\d+\."
    r"|\d+\)"
    r"|\d+\s*[-–—]"
    r"|[a-z][).]"
    r"|[ivx]{1,4}[).]"
    r"|[ivx]{1,4}(?=\s)"
    r"|[-–—•*·●◦▪](?=\s)"
    r")\s*",
    re.IGNORECASE,
)
_ESPACIOS = re.compile(r"\s+")
_NO_ALFANUM = re.compile(r"[^a-z0-9]+")
_PALABRA = re.compile(r"[a-z0-9]+")
_DIGITOS = re.compile(r"\d+")
_PAGINA_NUM = re.compile(r"^(?:\d+|[ivxlcdm]+)$", re.IGNORECASE)
_ANIO = re.compile(r"\b(19\d{2}|20\d{2})\b")
_ANIO_DECLARADO = re.compile(
    r"\bano(?:\s+(?:de\s+)?(?:lectivo|academico|cursada))?\s*[:\-–—]?\s*(19\d{2}|20\d{2})\b"
)
# Un encabezado estructural (unidad, parte, bloque, etc.) nunca es membrete
# repetido aunque caiga cerca del borde de dos páginas.
_ESTRUCTURAL = re.compile(
    r"^(?:"
    r"(?:unidad|parte|bloque|eje|nucleo|bolilla|tema|modulo|seccion|capitulo|taller|guia)\b"
    r"|(?:[ivxlcdm]+|\d+)[\).\-–—]\s+\S"
    r")",
    re.IGNORECASE,
)
# Abreviaturas del contexto jerárquico: ``B1 · U2 · P3``.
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
# Normalización
# ---------------------------------------------------------------------------


def normalizar(texto: Any) -> str:
    """Forma canónica para comparar textos: sin acentos, mayúsculas ni marcador.

    Colapsa espacios y recorta hasta tres marcadores iniciales seguidos
    (``1.- Texto`` → ``texto``). Los números sin separador no se tocan: ``2015``
    sigue siendo ``2015`` y no se confunde con el año de la plantilla.
    """
    if texto is None:
        return ""
    cadena = unicodedata.normalize("NFKD", str(texto))
    cadena = "".join(
        caracter for caracter in cadena if not unicodedata.combining(caracter)
    )
    cadena = _ESPACIOS.sub(" ", cadena.lower()).strip()
    for _ in range(3):
        sin_marcador = _MARCADOR.sub("", cadena, count=1)
        if sin_marcador == cadena:
            break
        cadena = sin_marcador
    return cadena.strip(" \t\r\n.:;,·•●-–—")


def _compacto(texto: Any) -> str:
    """Texto reducido a palabras: ignora puntuación, guiones y saltos de línea."""
    cadena = unicodedata.normalize("NFKD", str(texto or ""))
    cadena = "".join(
        caracter for caracter in cadena if not unicodedata.combining(caracter)
    )
    cadena = _NO_ALFANUM.sub(" ", cadena.lower())
    return _ESPACIOS.sub(" ", cadena).strip()


def _plano(texto: Any) -> str:
    """Texto legible normalizado (conserva acentos) para ubicar la evidencia."""
    cadena = unicodedata.normalize("NFC", str(texto or "")).lower()
    return _ESPACIOS.sub(" ", cadena).strip()


def _palabras(texto: str) -> set[str]:
    return set(_PALABRA.findall(texto))


def _fragmento(texto: Any, maximo: int = 120) -> str:
    """Fragmento de una línea, sin espacios repetidos y con tope de caracteres."""
    limpio = _ESPACIOS.sub(" ", str(texto or "")).strip()
    return limpio[:maximo]


def _texto(valor: Any) -> str:
    return valor.strip() if isinstance(valor, str) else ""


# ---------------------------------------------------------------------------
# Contexto jerárquico
# ---------------------------------------------------------------------------


def _abreviatura(tipo: Any) -> str:
    normal = normalizar(tipo)
    for prefijo, letra in _ABREVIATURAS:
        if normal.startswith(prefijo):
            return letra
    return "N"


def _contexto(prefijo: str, abreviatura: str, ordinal: int) -> str:
    segmento = f"{abreviatura}{ordinal}"
    return f"{prefijo} · {segmento}" if prefijo else segmento


# ---------------------------------------------------------------------------
# Recolección de la plantilla
# ---------------------------------------------------------------------------


def _registros(verdad: dict) -> tuple[list[dict], list[dict], set[str]]:
    """Aplana nodos y citas con su contexto, padre y ancestros.

    Tolera nodos no-dict, listas ausentes y un árbol profundo: recorre con una
    pila explícita. Genera ids ``nN`` para los nodos que no los declaran, sin
    pisar los ids existentes.
    """
    nodos: list[dict] = []
    citas: list[dict] = []
    ids: set[str] = set()
    usados: set[str] = set()
    auto = 0

    def id_de(nodo: dict) -> str:
        nonlocal auto
        valor = _texto(nodo.get("id"))
        if valor and valor not in usados:
            usados.add(valor)
            return valor
        while True:
            auto += 1
            candidato = f"n{auto}"
            if candidato not in usados:
                usados.add(candidato)
                return candidato

    def agregar_citas(nodo: dict, contenedor: str, contexto: str) -> None:
        for cita in nodo.get("citas") or []:
            if not isinstance(cita, dict):
                continue
            texto = _texto(cita.get("texto"))
            texto_norm = normalizar(texto)
            citas.append(
                {
                    "texto": texto,
                    "texto_norm": texto_norm,
                    "texto_compacto": _compacto(texto_norm),
                    "categoria": _texto(cita.get("categoria")),
                    "pertenece_a": _referencias(cita.get("pertenece_a")),
                    "contenedor": contenedor,
                    "contexto": contexto,
                }
            )

    pila: list[dict] = [
        {
            "lista": verdad.get("nodos") or [],
            "indice": 0,
            "padre": None,
            "prefijo": "",
            "ancestros": (),
            "contadores": defaultdict(int),
        }
    ]
    while pila:
        marco = pila[-1]
        lista = marco["lista"]
        if not isinstance(lista, list) or marco["indice"] >= len(lista):
            pila.pop()
            continue
        nodo = lista[marco["indice"]]
        marco["indice"] += 1
        if not isinstance(nodo, dict):
            continue
        tipo = _texto(nodo.get("tipo"))
        abreviatura = _abreviatura(tipo)
        contadores: Counter = marco["contadores"]
        contadores[abreviatura] += 1
        contexto = _contexto(marco["prefijo"], abreviatura, contadores[abreviatura])
        nodo_id = id_de(nodo)
        ids.add(nodo_id)
        hijos = nodo.get("hijos") if isinstance(nodo.get("hijos"), list) else []
        titulo = _texto(nodo.get("titulo"))
        titulo_norm = normalizar(titulo)
        registro = {
            "id": nodo_id,
            "tipo": tipo,
            "tipo_norm": normalizar(tipo),
            "titulo": titulo,
            "titulo_norm": titulo_norm,
            "titulo_compacto": _compacto(titulo_norm),
            "contexto": contexto,
            "padre": marco["padre"],
            "ancestros": marco["ancestros"],
            "hijos": hijos,
            "citas": nodo.get("citas") if isinstance(nodo.get("citas"), list) else [],
        }
        nodos.append(registro)
        agregar_citas(nodo, nodo_id, contexto)
        pila.append(
            {
                "lista": hijos,
                "indice": 0,
                "padre": nodo_id,
                "prefijo": contexto,
                "ancestros": (*marco["ancestros"], nodo_id),
                "contadores": defaultdict(int),
            }
        )

    for clave in ("citas_generales", "citas_raiz", "citas"):
        lista = verdad.get(clave)
        if not isinstance(lista, list):
            continue
        for cita in lista:
            if not isinstance(cita, dict):
                continue
            texto = _texto(cita.get("texto"))
            texto_norm = normalizar(texto)
            citas.append(
                {
                    "texto": texto,
                    "texto_norm": texto_norm,
                    "texto_compacto": _compacto(texto_norm),
                    "categoria": _texto(cita.get("categoria")),
                    "pertenece_a": _referencias(cita.get("pertenece_a")),
                    "contenedor": f"__{clave}__",
                    "contexto": "general",
                }
            )
    return nodos, citas, ids


def _referencias(valor: Any) -> list[str]:
    """Lista de ids de ``pertenece_a`` tal como se declaró, sin inventar."""
    if isinstance(valor, str):
        valor = [valor]
    if not isinstance(valor, list):
        return []
    return [
        referencia.strip()
        for referencia in valor
        if isinstance(referencia, str) and referencia.strip()
    ]


# ---------------------------------------------------------------------------
# Similitud y duplicados
# ---------------------------------------------------------------------------


def _similitud(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if abs(len(a) - len(b)) > max(6, int(0.15 * max(len(a), len(b)))):
        return 0.0
    # Dos textos que solo difieren en los números tienen la misma «forma».
    # Cuando además miden casi lo mismo, la similitud de caracteres ya es alta:
    # no hace falta construir un SequenceMatcher para cada par.
    if len(a) >= 16 and abs(len(a) - len(b)) <= max(1, int(0.04 * len(a))):
        if _DIGITOS.sub("#", a) == _DIGITOS.sub("#", b):
            return 1.0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < 0.92:
        return 0.0
    if matcher.quick_ratio() < 0.92:
        return 0.0
    return matcher.ratio()


def _shingles(texto: str, ancho: int = 12) -> set[str]:
    """Fragmentos de ``texto`` que un casi duplicado comparte casi todos."""
    if len(texto) <= ancho:
        return {texto}
    paso = max(1, ancho // 4)
    fragmentos = {
        texto[inicio : inicio + ancho]
        for inicio in range(0, len(texto) - ancho + 1, paso)
    }
    fragmentos.add(texto[-ancho:])
    return fragmentos


# Tope de candidatos por texto. Un casi duplicado comparte el fragmento más
# raro, que suele tener una lista corta; el tope solo protege de plantillas
# patológicas (miles de títulos con las mismas palabras en distinto orden).
_MAX_CANDIDATOS = 24
# Enlaces por texto: un grupo denso se conecta en cadena; no hace falta que el
# primero se una con sus cien vecinos.
_MAX_ENLACES = 4


def _pares_similares(textos: list[str], umbral: float) -> list[tuple[int, int]]:
    """Pares de índices con similitud ≥ ``umbral``, sin comparar todo contra todo.

    Índice invertido de fragmentos de 12 caracteres: un casi duplicado comparte
    casi todos sus fragmentos, así que alcanza con mirar los vecinos de los
    fragmentos más raros de cada texto. El tope de candidatos mantiene el costo
    lineal; los textos muy cortos se comparan dentro de su bloque de longitud.
    """
    if len(textos) < 2:
        return []
    fragmentos = {
        indice: _shingles(texto)
        for indice, texto in enumerate(textos)
        if texto
    }
    postings: dict[str, list[int]] = defaultdict(list)
    for indice, conjunto in fragmentos.items():
        for fragmento in conjunto:
            postings[fragmento].append(indice)

    candidatos: dict[int, set[int]] = defaultdict(set)
    for indice, conjunto in fragmentos.items():
        # Solo un fragmento compartido puede bloquear un par: uno exclusivo
        # del texto no lleva a ningún candidato.
        raros = sorted(
            (
                fragmento
                for fragmento in conjunto
                if len(postings[fragmento]) >= 2
            ),
            key=lambda fragmento: (len(postings[fragmento]), fragmento),
        )[:5]
        for fragmento in raros:
            for otro in postings[fragmento]:
                if otro > indice:
                    candidatos[indice].add(otro)
                    if len(candidatos[indice]) >= _MAX_CANDIDATOS:
                        break
            if len(candidatos[indice]) >= _MAX_CANDIDATOS:
                break

    # Un texto más corto que el fragmento no llega a tener fragmentos propios:
    # se compara con sus vecinos de longitud. En la práctica son pocos.
    cortos = [
        indice
        for indice, texto in enumerate(textos)
        if 0 < len(texto) <= 12
    ]
    if len(cortos) <= 200:
        for posicion, indice in enumerate(cortos):
            for otro in cortos[posicion + 1 :]:
                if abs(len(textos[indice]) - len(textos[otro])) <= 6:
                    candidatos[indice].add(otro)
    else:
        cubos: dict[int, list[int]] = defaultdict(list)
        for indice in cortos:
            cubos[len(textos[indice]) // 4].append(indice)
        for lista in cubos.values():
            for posicion, indice in enumerate(lista[:_MAX_CANDIDATOS]):
                for otro in lista[posicion + 1 : _MAX_CANDIDATOS]:
                    candidatos[indice].add(otro)

    # Union-find durante el barrido: cuando un texto ya quedó en la misma
    # componente que un candidato, no hace falta volver a compararlo. En un
    # grupo denso (todos parecidos) alcanza con un enlace por texto, no n².
    padre = list(range(len(textos)))

    def raiz(indice: int) -> int:
        while padre[indice] != indice:
            padre[indice] = padre[padre[indice]]
            indice = padre[indice]
        return indice

    pares: list[tuple[int, int]] = []
    for indice, otros in candidatos.items():
        conjunto = fragmentos.get(indice) or set()
        enlaces = 0
        for otro in sorted(otros):
            if raiz(indice) == raiz(otro):
                continue
            # Prefiltro barato: dos textos largos que no comparten una fracción
            # de sus fragmentos no pueden ser casi duplicados (p. ej. dos
            # títulos que solo cambian el número).
            if len(textos[indice]) > 12 and len(textos[otro]) > 12:
                otro_conjunto = fragmentos.get(otro) or set()
                minimo = max(
                    1, int(0.4 * min(len(conjunto), len(otro_conjunto)))
                )
                if len(conjunto & otro_conjunto) < minimo:
                    continue
            if _similitud(textos[indice], textos[otro]) >= umbral:
                pares.append((indice, otro))
                padre[raiz(otro)] = raiz(indice)
                enlaces += 1
                if enlaces >= _MAX_ENLACES:
                    break
    return pares


def _grupos(pares: list[tuple[int, int]], total: int) -> list[list[int]]:
    """Componentes conexas de los pares, en orden de primera aparición."""
    padre = list(range(total))

    def raiz(indice: int) -> int:
        while padre[indice] != indice:
            padre[indice] = padre[padre[indice]]
            indice = padre[indice]
        return indice

    for a, b in pares:
        ra = raiz(a)
        rb = raiz(b)
        if ra != rb:
            padre[rb] = ra

    grupos: dict[int, list[int]] = defaultdict(list)
    for indice in range(total):
        grupos[raiz(indice)].append(indice)
    return [grupo for grupo in grupos.values() if len(grupo) > 1]


# ---------------------------------------------------------------------------
# Presencia en el documento
# ---------------------------------------------------------------------------


def _texto_pagina(pagina: Any) -> str:
    if isinstance(pagina, dict):
        return (
            pagina.get("texto")
            or pagina.get("text")
            or pagina.get("contenido")
            or ""
        )
    if isinstance(pagina, str):
        return pagina
    return ""


def _linea_normalizada(linea: str) -> str:
    """Clave de una línea para detectar encabezados/pies repetidos."""
    cadena = unicodedata.normalize("NFKD", linea)
    cadena = "".join(
        caracter for caracter in cadena if not unicodedata.combining(caracter)
    )
    cadena = _ESPACIOS.sub(" ", cadena.lower()).strip()
    return cadena.strip(" \t\r\n.:;,·•●-–—")


def limpiar_paginas(paginas: list[dict] | None) -> list[dict]:
    """Quita encabezados/pies repetidos y números de página aislados.

    Una línea normalizada que aparece en dos o más páginas es membrete corrido
    (encabezado o pie) y se elimina de todas. También se van las líneas que son
    solo un número arábigo o romano. Es genérico: no conoce ningún documento.
    """
    crudas: list[tuple[int, str]] = [
        (indice, _texto_pagina(pagina))
        for indice, pagina in enumerate(paginas or [])
    ]
    # Un encabezado/pie corrido vive en el mismo borde (arriba o abajo) de
    # varias páginas. Un título de unidad o una cita que cae al final de una
    # página y sigue en la siguiente no es membrete: se repite en bordes
    # opuestos y además puede ser estructural. Solo se borra la ocurrencia que
    # está en el borde repetido; una repetición en el cuerpo no se toca.
    arriba: dict[str, set[int]] = defaultdict(set)
    abajo: dict[str, set[int]] = defaultdict(set)
    for indice, texto in crudas:
        lineas = [
            (posicion, linea, _linea_normalizada(linea))
            for posicion, linea in enumerate(
                [linea for linea in texto.splitlines() if linea.strip()]
            )
        ]
        total = len(lineas)
        for posicion, _linea, clave in lineas:
            if not clave or not clave.strip():
                continue
            if posicion < 3:
                arriba[clave].add(indice)
            if posicion >= total - 3:
                abajo[clave].add(indice)
    arriba_rep = {
        clave
        for clave, paginas_vistas in arriba.items()
        if len(paginas_vistas) >= 2 and not _ESTRUCTURAL.match(clave)
    }
    abajo_rep = {
        clave
        for clave, paginas_vistas in abajo.items()
        if len(paginas_vistas) >= 2 and not _ESTRUCTURAL.match(clave)
    }
    limpias: list[dict] = []
    for indice, texto in crudas:
        lineas = [
            linea
            for linea in texto.splitlines()
            if linea.strip()
        ]
        total = len(lineas)
        quedan: list[str] = []
        for posicion, linea in enumerate(lineas):
            clave = _linea_normalizada(linea)
            if not clave:
                continue
            es_borde_rep = (
                posicion < 3 and clave in arriba_rep
            ) or (
                posicion >= total - 3 and clave in abajo_rep
            )
            en_borde = posicion < 3 or posicion >= total - 3
            if (en_borde and _PAGINA_NUM.match(clave)) or es_borde_rep:
                continue
            quedan.append(linea)
        limpias.append({"indice": indice, "texto": "\n".join(quedan)})
    return limpias


def _paginas_norm(paginas: list[dict] | None) -> list[dict]:
    """Normaliza las páginas limpias para buscar: compacto, legible y tokens."""
    normalizadas: list[dict] = []
    for pagina in limpiar_paginas(paginas):
        texto = pagina["texto"]
        compacto = _compacto(texto)
        normalizadas.append(
            {
                "indice": pagina["indice"],
                "compacto": compacto,
                "plano": _plano(texto),
                "tokens": _palabras(compacto),
            }
        )
    return normalizadas


def _contiene(total: str, consulta: str) -> bool:
    return bool(consulta) and f" {consulta} " in total


def _ventana(consulta: str, pagina: str) -> tuple[float, str]:
    """Mejor ventana de ``pagina`` contra ``consulta`` y su similitud."""
    if not consulta or not pagina:
        return 0.0, ""
    matcher = SequenceMatcher(None, consulta, pagina, autojunk=False)
    bloque = matcher.find_longest_match(0, len(consulta), 0, len(pagina))
    if bloque.size == 0:
        return matcher.ratio(), pagina[:120]
    margen = max(8, len(consulta) // 10)
    inicio = max(0, bloque.b - bloque.a - margen)
    fin = min(len(pagina), inicio + len(consulta) + margen * 2)
    ventana = pagina[inicio:fin]
    return SequenceMatcher(None, consulta, ventana, autojunk=False).ratio(), ventana


def _buscar_en_documento(
    texto: str, paginas: list[dict], total_compacto: str
) -> dict | None:
    """``None`` si el texto aparece; si no, la página más parecida y su evidencia.

    «Aparece» es contenido exacto en el documento o similitud ≥ 0.90 contra una
    ventana de alguna página. Si no aparece se devuelve igual la página con
    mayor parecido, porque el hallazgo necesita dónde mirar.
    """
    consulta = _compacto(normalizar(texto))
    if not consulta or not paginas:
        return None
    if _contiene(total_compacto, consulta):
        return None
    # Palabras partidas por el salto de línea o de página: «intervenció n» en
    # la plantilla contra «intervención» en el documento son la misma cita.
    consulta_sin = consulta.replace(" ", "")
    total_sin = total_compacto.replace(" ", "")
    if consulta_sin and consulta_sin in total_sin:
        return None
    palabras = _palabras(consulta)
    mejor: dict | None = None
    for pagina in paginas:
        comunes = palabras & pagina["tokens"]
        ratio = 0.0
        if comunes:
            ratio, _ = _ventana(consulta, pagina["compacto"])
            if ratio >= 0.90:
                return None
        puntaje = (ratio, len(comunes))
        if mejor is not None and puntaje <= mejor["puntaje"]:
            continue
        if comunes:
            _, evidencia = _ventana(consulta, pagina["plano"])
        else:
            evidencia = pagina["plano"][:120]
        mejor = {
            "ratio": ratio,
            "puntaje": puntaje,
            "pagina": pagina["indice"],
            "evidencia": _fragmento(evidencia),
        }
    return mejor


# ---------------------------------------------------------------------------
# Reglas
# ---------------------------------------------------------------------------


def _item(
    identificador: Any,
    contexto: Any,
    tipo: Any,
    texto: Any,
    pagina: int = -1,
) -> dict:
    """Ítem implicado en un hallazgo, con el texto **completo** sin recortar."""
    return {
        "id": str(identificador or ""),
        "contexto": str(contexto or ""),
        "tipo": str(tipo or ""),
        "texto": str(texto or ""),
        "pagina": int(pagina),
    }


def _items_de(ocurrencias: list[dict], nivel: str) -> list[dict]:
    """Un ítem por ocurrencia, en el orden en que aparecen en la plantilla."""
    items: list[dict] = []
    for ocurrencia in ocurrencias:
        if nivel == "nodo":
            items.append(
                _item(
                    ocurrencia.get("id"),
                    ocurrencia.get("contexto"),
                    ocurrencia.get("tipo"),
                    ocurrencia.get("titulo"),
                )
            )
        else:
            items.append(
                _item(
                    ocurrencia.get("contenedor"),
                    ocurrencia.get("contexto"),
                    "cita",
                    ocurrencia.get("texto"),
                )
            )
    return items


def _hallazgo(
    codigo: str,
    severidad: str,
    nivel: str,
    contexto: str,
    mensaje: str,
    ids: list[str] | None = None,
    pagina: int = -1,
    evidencia: str = "",
    items: list[dict] | None = None,
    extra: dict | None = None,
) -> dict:
    unicos: list[str] = []
    for identificador in ids or []:
        if identificador and identificador not in unicos:
            unicos.append(identificador)
    hallazgo = {
        "codigo": codigo,
        "severidad": severidad,
        "nivel": nivel,
        "contexto": contexto,
        "mensaje": mensaje,
        "ids": unicos,
        "items": [dict(item) for item in items or []],
        "pagina": pagina,
        "evidencia": _fragmento(evidencia),
    }
    for clave, valor in (extra or {}).items():
        if clave not in hallazgo:
            hallazgo[clave] = valor
    return hallazgo


def _ids_de(ocurrencias: list[dict]) -> list[str]:
    """Ids (o contenedores) de un grupo, en orden de aparición."""
    return [
        ocurrencia.get("id") or ocurrencia.get("contenedor") or ""
        for ocurrencia in ocurrencias
    ]


def _duplicados(
    registros: list[dict],
    clave_tipo: Any,
    nivel: str,
    normalizadas: list[dict] | None = None,
    total_compacto: str = "",
) -> list[dict]:
    """Duplicados exactos por texto normalizado dentro del mismo tipo."""
    grupos: dict[Any, list[dict]] = defaultdict(list)
    campo = "titulo_norm" if nivel == "nodo" else "texto_norm"
    for registro in registros:
        texto = registro.get(campo) or ""
        if not texto:
            continue
        categoria = registro.get("categoria") if nivel == "cita" else ""
        grupos[(clave_tipo(registro), texto, categoria)].append(registro)
    hallazgos: list[dict] = []
    for (_, texto, _categoria), ocurrencias in grupos.items():
        if len(ocurrencias) < 2:
            continue
        padres = {
            ocurrencia.get("padre") if nivel == "nodo" else ocurrencia.get("contenedor")
            for ocurrencia in ocurrencias
        }
        if len(padres) > 1:
            continue
        if nivel == "cita" and normalizadas is not None:
            # Si el documento trae la cita repetida tantas veces como la
            # plantilla, el duplicado es del programa, no un copia-pega.
            consulta = str(
                ocurrencias[0].get("texto_compacto")
                or _compacto(ocurrencias[0].get("texto", ""))
            ).replace(" ", "")
            total_sin = total_compacto.replace(" ", "")
            if consulta and total_sin.count(consulta) >= len(ocurrencias):
                continue
        severidad = "alta"
        etiqueta = "títulos idénticos" if nivel == "nodo" else "citas idénticas"
        mensaje = f"{len(ocurrencias)} {etiqueta}: «{texto[:80]}»"
        hallazgos.append(
            _hallazgo(
                "duplicado_exacto",
                severidad,
                nivel,
                ocurrencias[0].get("contexto", ""),
                mensaje,
                ids=_ids_de(ocurrencias),
                items=_items_de(ocurrencias, nivel),
                evidencia=ocurrencias[0].get("titulo") or ocurrencias[0].get("texto", ""),
            )
        )
    return hallazgos


def _textos_por_registro(registros: list[dict], campo: str) -> list[str]:
    precalculado = "titulo_compacto" if campo == "titulo" else "texto_compacto"
    return [registro.get(precalculado) or "" for registro in registros]


def _ocurrencias_por_texto(textos: list[str]) -> dict[str, list[int]]:
    """Índice texto normalizado → posiciones, descartando los vacíos."""
    indice: dict[str, list[int]] = {}
    for posicion, texto in enumerate(textos):
        if texto:
            indice.setdefault(texto, []).append(posicion)
    return indice


def _casi_duplicados(
    registros: list[dict], nivel: str, umbral: float = 0.92
) -> list[dict]:
    """Grupos de textos con similitud ≥ ``umbral`` pero no idénticos.

    En los nodos se compara **dentro del mismo tipo**: dos títulos parecidos de
    niveles distintos no son el mismo error humano. En las citas hay un solo
    tipo. Los textos idénticos se comparan una sola vez: el grupo se arma sobre
    textos únicos y después se expande a todas sus ocurrencias.
    """
    hallazgos: list[dict] = []
    por_clave: dict[tuple, list[dict]] = {}
    for registro in registros:
        if nivel == "cita":
            clave = (
                "cita",
                registro.get("contenedor"),
                registro.get("categoria"),
            )
        else:
            clave = (registro["tipo_norm"], registro.get("padre"))
        por_clave.setdefault(clave, []).append(registro)
    for mismo_padre in por_clave.values():
        if len(mismo_padre) < 2:
            continue
        hallazgos.extend(
            _casi_duplicados_del_tipo(mismo_padre, nivel, umbral)
        )
    return hallazgos


def _casi_duplicados_del_tipo(
    registros: list[dict], nivel: str, umbral: float
) -> list[dict]:
    """Casi duplicados entre registros que ya comparten tipo (o son citas)."""
    campo = "titulo" if nivel == "nodo" else "texto"
    textos = _textos_por_registro(registros, campo)
    por_texto = _ocurrencias_por_texto(textos)
    unicos = list(por_texto)
    if len(unicos) < 2:
        return []
    pares = _pares_similares(unicos, umbral)
    hallazgos: list[dict] = []
    for grupo in _grupos(pares, len(unicos)):
        posiciones = [
            posicion for indice in grupo for posicion in por_texto[unicos[indice]]
        ]
        ocurrencias = [registros[posicion] for posicion in posiciones]
        etiqueta = (
            "títulos muy parecidos" if nivel == "nodo" else "citas muy parecidas"
        )
        primero = unicos[grupo[0]]
        hallazgos.append(
            _hallazgo(
                "duplicado_casi",
                "media",
                nivel,
                ocurrencias[0].get("contexto", ""),
                f"{len(ocurrencias)} {etiqueta} (≥92 %): «{primero[:80]}»",
                ids=_ids_de(ocurrencias),
                items=_items_de(ocurrencias, nivel),
                evidencia=ocurrencias[0].get(campo) or "",
            )
        )
    return hallazgos


def _presencia(
    registros: list[dict],
    nivel: str,
    paginas: list[dict],
    total_compacto: str,
    clave_texto: str,
) -> list[dict]:
    hallazgos: list[dict] = []
    sustantivo = "título" if nivel == "nodo" else "cita"
    for registro in registros:
        texto = registro.get(clave_texto) or ""
        if not _texto(texto):
            continue
        parecida = _buscar_en_documento(texto, paginas, total_compacto)
        if parecida is None:
            continue
        hallazgos.append(
            _hallazgo(
                "no_aparece_en_documento",
                "alta",
                nivel,
                registro.get("contexto", ""),
                f"el {sustantivo} no aparece en el documento: «{_fragmento(texto, 80)}»",
                ids=[registro.get("id") or registro.get("contenedor")],
                pagina=parecida["pagina"],
                evidencia=parecida["evidencia"],
                items=[
                    _item(
                        registro.get("id") or registro.get("contenedor"),
                        registro.get("contexto"),
                        registro.get("tipo") if nivel == "nodo" else "cita",
                        texto,
                    )
                ],
                extra={
                    "buscado": texto,
                    "en_documento": parecida["evidencia"],
                },
            )
        )
    return hallazgos


def _pertenencias(citas: list[dict], ids: set[str]) -> list[dict]:
    hallazgos: list[dict] = []
    for cita in citas:
        faltantes = [
            referencia
            for referencia in cita["pertenece_a"]
            if referencia not in ids
        ]
        if not faltantes:
            continue
        hallazgos.append(
            _hallazgo(
                "pertenencia_inexistente",
                "alta",
                "cita",
                cita["contexto"],
                "la cita pertenece a un nodo que no existe: "
                + ", ".join(faltantes),
                ids=[cita["contenedor"], *faltantes],
                evidencia=cita["texto"],
                items=[
                    _item(
                        cita["contenedor"],
                        cita["contexto"],
                        "cita",
                        cita["texto"],
                    ),
                    *[
                        _item(
                            referencia,
                            cita["contexto"],
                            "referencia",
                            referencia,
                        )
                        for referencia in faltantes
                    ],
                ],
            )
        )
    return hallazgos


def _categorias(
    nodos: list[dict],
    citas: list[dict],
    tipos: set[str],
    categorias: set[str],
    total_compacto: str = "",
) -> list[dict]:
    hallazgos: list[dict] = []
    # ``tipo`` es texto libre en el esquema v2: un nombre nuevo de núcleo,
    # eje o contenido no es un error si el documento lo usa. Solo se avisa si
    # está vacío, o si no está en la lista y tampoco aparece en el texto.
    for nodo in nodos:
        tipo_norm = nodo["tipo_norm"]
        if not tipo_norm:
            hallazgos.append(
                _hallazgo(
                    "categoria_invalida",
                    "baja",
                    "nodo",
                    nodo["contexto"],
                    "el tipo del nodo está vacío",
                    ids=[nodo["id"]],
                    evidencia=nodo["titulo"],
                    items=[
                        _item(nodo["id"], nodo["contexto"], nodo["tipo"], nodo["titulo"])
                    ],
                )
            )
            continue
        if tipo_norm in tipos:
            continue
        if total_compacto and f" {tipo_norm} " in total_compacto:
            # El nombre nuevo del núcleo/eje figura en el documento: es una
            # categoría libre respaldada por la fuente, no un error humano.
            continue
        hallazgos.append(
            _hallazgo(
                "categoria_invalida",
                "baja",
                "nodo",
                nodo["contexto"],
                "el tipo del nodo no está en la lista ni aparece en el documento: "
                f"«{_fragmento(nodo['tipo'])}»",
                ids=[nodo["id"]],
                evidencia=nodo["titulo"],
                items=[
                    _item(nodo["id"], nodo["contexto"], nodo["tipo"], nodo["titulo"])
                ],
            )
        )
    for cita in citas:
        categoria = normalizar(cita["categoria"])
        if categoria and categoria in categorias:
            continue
        motivo = "está vacía" if not categoria else "no está en la lista"
        hallazgos.append(
            _hallazgo(
                "categoria_invalida",
                "baja",
                "cita",
                cita["contexto"],
                f"la categoría de la cita {motivo}: «{_fragmento(cita['categoria'])}»",
                ids=[cita["contenedor"]],
                evidencia=cita["texto"],
                items=[
                    _item(cita["contenedor"], cita["contexto"], "cita", cita["texto"])
                ],
            )
        )
    return hallazgos


def _truncados(nodos: list[dict]) -> list[dict]:
    hallazgos: list[dict] = []
    for nodo in nodos:
        titulo = nodo["titulo"]
        if not titulo:
            continue
        palabras = _PALABRA.findall(nodo["titulo_norm"])
        termina_conector = bool(palabras) and palabras[-1] in CONECTORES_FINALES
        if not termina_conector:
            continue
        motivo = f"«{palabras[-1]}»"
        hallazgos.append(
            _hallazgo(
                "titulo_truncado",
                "media",
                "nodo",
                nodo["contexto"],
                f"el título parece cortado: termina en {motivo}",
                ids=[nodo["id"]],
                evidencia=titulo,
                items=[_item(nodo["id"], nodo["contexto"], nodo["tipo"], titulo)],
            )
        )
    return hallazgos


def _jerarquia(nodos: list[dict]) -> list[dict]:
    hallazgos: list[dict] = []
    por_id = {nodo["id"]: nodo for nodo in nodos}
    # Un tipo que en este documento tiene hijos es contenedor; uno que nunca
    # los tiene es hoja (un punto sin hijos es normal, no está «vacío»).
    tipos_contenedores = {
        nodo["tipo_norm"] for nodo in nodos if nodo["hijos"]
    }
    for nodo in nodos:
        # Un punto no contiene unidades: la jerarquía está invertida.
        if nodo["tipo_norm"].startswith("punto"):
            for hijo in nodo["hijos"]:
                if not isinstance(hijo, dict):
                    continue
                if normalizar(hijo.get("tipo")).startswith("unidad"):
                    hallazgos.append(
                        _hallazgo(
                            "jerarquia_rara",
                            "media",
                            "nodo",
                            nodo["contexto"],
                            "un punto contiene una unidad (jerarquía invertida)",
                            ids=[nodo["id"]],
                            evidencia=nodo["titulo"],
                            items=[
                                _item(
                                    nodo["id"],
                                    nodo["contexto"],
                                    nodo["tipo"],
                                    nodo["titulo"],
                                ),
                                _item(
                                    hijo.get("id"),
                                    "",
                                    hijo.get("tipo"),
                                    hijo.get("titulo"),
                                ),
                            ],
                        )
                    )
                    break
        # Contenedor sin hijos y sin citas: ahí sí es un hueco.
        tipo_nodo = nodo["tipo_norm"]
        es_hoja = tipo_nodo.startswith(("punto", "subpunto", "item"))
        if (
            not nodo["hijos"]
            and not nodo["citas"]
            and not es_hoja
            and (tipo_nodo in tipos_contenedores or not tipos_contenedores)
        ):
            hallazgos.append(
                _hallazgo(
                    "jerarquia_rara",
                    "media",
                    "nodo",
                    nodo["contexto"],
                    "el nodo está vacío: no tiene hijos ni citas",
                    ids=[nodo["id"]],
                    evidencia=nodo["titulo"],
                    items=[
                        _item(
                            nodo["id"],
                            nodo["contexto"],
                            nodo["tipo"],
                            nodo["titulo"],
                        )
                    ],
                )
            )
        # Mismo título y mismo tipo anidados uno dentro del otro.
        titulo = nodo["titulo_norm"]
        if not titulo:
            continue
        for ancestro_id in nodo["ancestros"]:
            ancestro = por_id.get(ancestro_id)
            if ancestro is None:
                continue
            if (
                ancestro["titulo_norm"] == titulo
                and ancestro["tipo_norm"] == nodo["tipo_norm"]
            ):
                hallazgos.append(
                    _hallazgo(
                        "jerarquia_rara",
                        "media",
                        "nodo",
                        nodo["contexto"],
                        "el mismo título y tipo aparecen anidados uno dentro del otro",
                        ids=[ancestro["id"], nodo["id"]],
                        evidencia=nodo["titulo"],
                        items=[
                            _item(
                                ancestro["id"],
                                ancestro["contexto"],
                                ancestro["tipo"],
                                ancestro["titulo"],
                            ),
                            _item(
                                nodo["id"],
                                nodo["contexto"],
                                nodo["tipo"],
                                nodo["titulo"],
                            ),
                        ],
                    )
                )
                break
    return hallazgos


def _metadatos(verdad: dict, paginas: list[dict]) -> list[dict]:
    metadatos = verdad.get("metadatos")
    if not isinstance(metadatos, dict):
        return []
    hallazgos: list[dict] = []
    anio = _primer_anio(metadatos.get("anio"))
    vigencia = _primer_anio(metadatos.get("vigencia"))
    if anio is not None and vigencia is not None and vigencia < anio:
        hallazgos.append(
            _hallazgo(
                "metadato_contradictorio",
                "baja",
                "metadato",
                "metadatos",
                f"la vigencia ({vigencia}) es anterior al año ({anio})",
                evidencia=f"vigencia {vigencia} · año {anio}",
                items=[
                    _item(
                        "",
                        "metadatos",
                        "metadato",
                        f"año: {anio}\nvigencia: {vigencia}",
                    )
                ],
            )
        )
    if anio is None or not paginas:
        return hallazgos
    declarados: list[tuple[int, str, int]] = []
    for posicion, pagina in enumerate(paginas):
        plano = pagina["plano"]
        compacto = _compacto(plano)
        # El patrón busca «año» sin tilde; la evidencia conserva el texto real.
        for coincidencia in _ANIO_DECLARADO.finditer(compacto):
            valor = int(coincidencia.group(1))
            inicio = max(0, coincidencia.start() - 35)
            contexto = compacto[inicio : coincidencia.end() + 15]
            explicito = bool(
                re.search(
                    r"\bano\s+(?:de\s+)?(?:lectivo|academico|cursada)\b",
                    compacto[coincidencia.start() : coincidencia.end()],
                )
            )
            # Un «año 2010» suelto dentro de una cita bibliográfica (Editorial,
            # ed., pág.) no declara el año del programa. Los años de portada o
            # con rótulo explícito (año lectivo/académico/cursada) sí.
            es_bibliografia = bool(
                re.search(r"\b(?:ed\.|edit\.|editorial|pag\.|pp\.|isbn|disponible)\b", contexto)
            )
            if posicion >= 2 and not explicito:
                continue
            if es_bibliografia and not explicito:
                continue
            declarados.append((valor, plano, pagina["indice"]))
            break
    if declarados and anio not in {valor for valor, _, _ in declarados}:
        valor, plano, indice = declarados[0]
        inicio = max(0, plano.find(str(valor)) - 40)
        hallazgos.append(
            _hallazgo(
                "metadato_contradictorio",
                "baja",
                "metadato",
                "metadatos",
                f"el año declarado en el documento ({valor}) no coincide con "
                f"el metadato ({anio})",
                pagina=indice,
                evidencia=plano[inicio : inicio + 120],
                items=[
                    _item("", "metadatos", "metadato", f"año: {anio}"),
                    _item(
                        "__documento__",
                        f"documento · pág. {indice + 1}",
                        "documento",
                        f"Año {valor}",
                        indice,
                    ),
                ],
            )
        )
    return hallazgos


def _primer_anio(valor: Any) -> int | None:
    coincidencia = _ANIO.search(str(valor or ""))
    return int(coincidencia.group(1)) if coincidencia else None


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def _tipos(verdad: dict) -> set[str]:
    for clave in ("tipos_nodo", "tipos", "categorias_nodo"):
        valor = verdad.get(clave)
        if isinstance(valor, list) and valor:
            return {normalizar(item) for item in valor if _texto(item)}
    return {normalizar(tipo) for tipo in TIPOS_NODO}


def _categorias_validas(verdad: dict) -> set[str]:
    valor = verdad.get("categorias_cita")
    if isinstance(valor, list) and valor:
        return {normalizar(item) for item in valor if _texto(item)}
    return {normalizar(categoria) for categoria in CATEGORIAS_CITA}


def revisar(
    verdad: dict, paginas: list[dict] | None = None
) -> list[dict]:
    """Agrupa posibles errores humanos de una plantilla de verdad.

    ``verdad`` es el esquema v2 de :mod:`fenix_engine.verdad` (también se
    aceptan nodos sin ``id``). ``paginas`` es la lista de páginas extraídas
    (``[{"pagina": 1, "texto": "..."}]``); si falta, no se comprueba la
    presencia textual de títulos ni citas. La función no muta ninguna de las
    dos entradas.
    """
    if not isinstance(verdad, dict):
        return []
    nodos, citas, ids = _registros(verdad)
    tipos = _tipos(verdad)
    categorias = _categorias_validas(verdad)

    hallazgos: list[dict] = []
    normalizadas: list[dict] = []
    total_compacto = ""
    if paginas is not None:
        normalizadas = _paginas_norm(paginas)
        total_compacto = " " + " ".join(
            pagina["compacto"] for pagina in normalizadas
        ) + " "
    hallazgos.extend(
        _duplicados(nodos, lambda n: n["tipo_norm"], "nodo", normalizadas, total_compacto)
    )
    hallazgos.extend(
        _duplicados(citas, lambda _c: "cita", "cita", normalizadas, total_compacto)
    )
    hallazgos.extend(_casi_duplicados(nodos, "nodo"))
    hallazgos.extend(_casi_duplicados(citas, "cita"))
    if paginas is not None:
        hallazgos.extend(
            _presencia(nodos, "nodo", normalizadas, total_compacto, "titulo")
        )
        hallazgos.extend(
            _presencia(citas, "cita", normalizadas, total_compacto, "texto")
        )
    hallazgos.extend(_pertenencias(citas, ids))
    hallazgos.extend(_categorias(nodos, citas, tipos, categorias, total_compacto))
    hallazgos.extend(_truncados(nodos))
    hallazgos.extend(_jerarquia(nodos))
    hallazgos.extend(_metadatos(verdad, normalizadas))

    # Un mismo grupo no se informa dos veces aunque lo alcancen dos reglas con
    # el mismo texto (por ejemplo, una cita idéntica repetida y su categoría).
    vistos: set[str] = set()
    unicos: list[dict] = []
    for hallazgo in hallazgos:
        firma = repr(sorted((clave, repr(valor)) for clave, valor in hallazgo.items()))
        if firma in vistos:
            continue
        vistos.add(firma)
        unicos.append(hallazgo)
    unicos.sort(
        key=lambda hallazgo: (
            ORDEN_SEVERIDAD.get(hallazgo["severidad"], 9),
            hallazgo["codigo"],
            hallazgo["contexto"],
            hallazgo["ids"],
        )
    )
    return unicos


def clave_hallazgo(hallazgo: dict) -> str:
    """Identidad estable de un grupo: código, nivel e ids ordenados.

    Si no hay ids (metadatos), usa contexto y mensaje. Renombrar o mover el
    padre de una cita no cambia su clave mientras conserve sus ids.
    """
    codigo = str(hallazgo.get("codigo", ""))
    nivel = str(hallazgo.get("nivel", ""))
    ids = sorted(
        {
            str(item)
            for item in hallazgo.get("ids") or []
            if str(item)
        }
    )
    if ids:
        base = "|".join((codigo, nivel, ",".join(ids)))
        # En un mismo contenedor puede haber varios hallazgos distintos (dos
        # citas que no aparecen, dos categorías inválidas). Sin la huella del
        # ítem, marcar uno como falso positivo ocultaría a los otros.
        if codigo in {
            "no_aparece_en_documento",
            "categoria_invalida",
            "duplicado_exacto",
            "duplicado_casi",
            "metadato_contradictorio",
        }:
            items = [
                str(item.get("texto") or "")
                for item in hallazgo.get("items") or []
                if isinstance(item, dict)
            ]
            if any(items):
                huella = hashlib.sha1(
                    "\u241f".join(items).encode("utf-8")
                ).hexdigest()[:10]
                return f"{base}|{huella}"
        return base
    return "|".join(
        (
            codigo,
            nivel,
            str(hallazgo.get("contexto", "")),
            str(hallazgo.get("mensaje", "")),
        )
    )


def paginas_de_extraido(extraido: dict) -> list[dict]:
    """Páginas de la fuente rectora de ``extracted.json``.

    Misma elección que el parser y la consola: la fuente cuyo archivo dice
    «programa» con texto; si no hay, la primera con texto.
    """
    if not isinstance(extraido, dict):
        return []
    fuentes = [fuente for fuente in extraido.get("fuentes") or [] if isinstance(fuente, dict)]
    elegida = None
    for fuente in fuentes:
        if "programa" in str(fuente.get("archivo") or "").lower() and fuente.get("texto"):
            elegida = fuente
            break
    if elegida is None:
        elegida = next((fuente for fuente in fuentes if fuente.get("texto")), None)
    if elegida is None:
        return []
    paginas: list[dict] = []
    for indice, pagina in enumerate(elegida.get("texto") or [], 1):
        if isinstance(pagina, dict):
            texto = pagina.get("texto") or ""
        else:
            texto = str(pagina or "")
        paginas.append({"pagina": indice, "texto": texto})
    return paginas
