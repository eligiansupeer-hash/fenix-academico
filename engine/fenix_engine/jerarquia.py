"""Inferencia de jerarquía desde las líneas de un documento.

Prototipo medible, sin acoplar a ``parse.py``. No asume que la unidad contenga
al punto ni que el bloque contenga a la unidad: el orden observado decide.

La idea es chica y explícita:

1. **Vocabulario abierto**. Un rótulo de contenedor es una palabra (o frase de
   hasta tres palabras) que el propio documento repite al inicio de línea y que
   viene seguida de un numeral (``UNIDAD I``, ``BLOQUE 2``) o que aparece como
   línea corta en mayúsculas sostenidas (``CONTENIDOS``).
2. **Profundidad por anidamiento observado**. Para cada par de tipos se cuenta
   cuántas apariciones de uno caen dentro del intervalo del otro. El tipo que
   contiene al otro es el padre. Si el documento invierte el orden (``UNIDAD``
   antes de ``BLOQUE``), la profundidad se invierte con él.
3. **Puntos al contenedor abierto**. ``1.1``, ``1.``, ``a)`` y viñeta cuelgan
   del contenedor más cercano que esté abierto en ese instante.

El resultado tiene la forma pedida::

    {"nodos": [{"tipo", "titulo", "pagina", "hijos", "lineas"}],
     "sin_ubicar": [indices]}

No hay lista cerrada de tipos, ni cátedras, ni formatos hardcodeados.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

__all__ = ["inferir", "normalizar", "similitud"]

# --------------------------------------------------------------------------- #
# Normalización
# --------------------------------------------------------------------------- #


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos y sin puntuación: clave comparable."""
    sin_tildes = unicodedata.normalize("NFKD", texto)
    plano = "".join(c for c in sin_tildes if not unicodedata.combining(c))
    plano = re.sub(r"[^a-z0-9]+", " ", plano.lower())
    return re.sub(r"\s+", " ", plano).strip()


def similitud(a: str, b: str) -> float:
    """Similitud 0..1 entre dos títulos normalizados."""
    return SequenceMatcher(None, normalizar(a), normalizar(b)).ratio()


# --------------------------------------------------------------------------- #
# Detectores de forma
# --------------------------------------------------------------------------- #

# Romano canónico: acepta IX, XIV; rechaza IC, IIII, VX.
_ROMANO = re.compile(r"^M{0,4}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$")

# Rótulo + numeral. El numeral tiene que terminar en borde (espacio, punto,
# paréntesis, guion o fin de línea): así "PROGRAMA DE ESTUDIO" no se parte en
# "PROGRAMA" + "D" + "E ESTUDIO".
_CONTENEDOR = re.compile(
    r"^\s*(?P<rotulo>"
    r"[A-ZÁÉÍÓÚÜÑ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ'’\-]+"
    r"(?:\s+[A-Za-zÁÉÍÓÚÜÑáéíóúüñ'’\-]+){0,2}"
    r")"
    r"\s+(?:N\s*[°ºo.]?\s*)?(?P<num>[IVXLCDM]{1,6}|\d{1,3})"
    r"(?=$|[\s.):\-–—])"
    r"(?P<sep>[.):\-–—]?)(?P<hueco>\s*)(?P<resto>.*)$"
)

# Punto decimal ("1.1."), ordinal ("1." / "2.-"), letrado ("a)") y viñeta.
_PUNTO_DECIMAL = re.compile(r"^\s*(?P<num>\d{1,2}(?:\.\d{1,2}){1,3})[.)]?\s+\S")
_PUNTO_ORDINAL = re.compile(r"^\s*(?P<num>\d{1,2})[.)\-–—]+\s+\S")
# "a)" y "a." sí; "A." no (es inicial de autor o sección, no un ítem).
_PUNTO_LETRA = re.compile(r"^\s*(?P<num>[a-z][.)]|[A-Z]\))\s+\S")
_VINETA = re.compile(r"^\s*(?P<num>[-–—•*·■□▪▫➢➤⮔→])\s+\S")

# Línea corta en mayúsculas sostenidas: candidata a rótulo sin numeral.
_MAX_PALABRAS_ROTULO = 3
_MAX_LARGO_SECCION = 60


@dataclass(frozen=True)
class _Linea:
    indice: int
    pagina: int
    texto: str
    tamano: float = 0.0
    negrita: float = 0.0
    sangria: float = 0.0


@dataclass(frozen=True)
class _Candidato:
    tipo: str
    rotulo: str
    numero: str
    titulo: str
    indice: int
    pagina: int
    fuerte: bool
    extra: tuple[int, ...] = field(default_factory=tuple)

    @property
    def clave(self) -> tuple[str, str]:
        return self.tipo, normalizar(self.titulo)


def _sin_tildes(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )


def _es_mayuscula_sostenida(texto: str) -> bool:
    letras = [c for c in texto if c.isalpha()]
    return bool(letras) and all(c.isupper() for c in letras)


def _es_encabezado(linea: _Linea) -> bool:
    """Mayúsculas sostenidas o, si el artefacto trae formato, negrita/tamaño."""
    return (
        _es_mayuscula_sostenida(linea.texto)
        or linea.negrita >= 0.6
        or linea.tamano >= 13.0
    )


def _palabras_rotulo(texto: str) -> list[str]:
    return [p for p in re.split(r"\s+", texto.strip()) if p]


def _rotulo_valido(rotulo: str) -> bool:
    palabras = _palabras_rotulo(rotulo)
    if not 1 <= len(palabras) <= _MAX_PALABRAS_ROTULO:
        return False
    primera = _sin_tildes(palabras[0]).lower()
    if not 3 <= len(primera) <= 25:
        return False
    if any(not (c.isalpha() or c in "'’-") for c in rotulo.replace(" ", "")):
        return False
    # Tres palabras solo se aceptan si todo el rótulo es mayúsculas sostenidas.
    if len(palabras) == _MAX_PALABRAS_ROTULO and not _es_mayuscula_sostenida(rotulo):
        return False
    return True


def _numeral_valido(num: str) -> bool:
    if num.isdigit():
        return 0 < int(num) < 1000 and not num.startswith("0")
    return bool(_ROMANO.fullmatch(num.upper()))


def _candidato_fuerte(linea: _Linea) -> _Candidato | None:
    match = _CONTENEDOR.match(linea.texto)
    if not match:
        return None
    rotulo = re.sub(r"\s+", " ", match.group("rotulo")).strip()
    num = match.group("num")
    if not _rotulo_valido(rotulo) or not _numeral_valido(num):
        return None
    sep = match.group("sep") or ""
    hueco = match.group("hueco") or ""
    resto = match.group("resto").strip()
    # "Ley 17.711": el punto une dos cifras, no un numeral de contenedor.
    if sep == "." and not hueco and resto[:1].isdigit():
        return None
    # "Feminista 3-40": guion de rango, no separador de rótulo.
    if sep in "-–—" and not hueco and resto[:1].isdigit():
        return None
    # Rótulo en minúscula inicial con numeral solo y sin separador: "Parcial I".
    if (
        not _es_mayuscula_sostenida(rotulo)
        and not resto
        and not sep
    ):
        return None
    palabras = _palabras_rotulo(rotulo)
    tipo = _sin_tildes(palabras[0]).lower()
    return _Candidato(
        tipo=tipo,
        rotulo=rotulo,
        numero=num,
        titulo=linea.texto.strip(),
        indice=linea.indice,
        pagina=linea.pagina,
        fuerte=True,
    )


def _candidato_debil(linea: _Linea) -> _Candidato | None:
    texto = linea.texto.strip().rstrip(":").strip()
    if not texto or len(texto) > _MAX_LARGO_SECCION:
        return None
    if any(c.isdigit() for c in texto):
        return None
    palabras = _palabras_rotulo(texto)
    if not 1 <= len(palabras) <= _MAX_PALABRAS_ROTULO:
        return None
    if not _es_encabezado(linea):
        return None
    if not _rotulo_valido(texto):
        return None
    tipo = _sin_tildes(palabras[0]).lower()
    return _Candidato(
        tipo=tipo,
        rotulo=texto,
        numero="",
        titulo=linea.texto.strip(),
        indice=linea.indice,
        pagina=linea.pagina,
        fuerte=False,
    )


# --------------------------------------------------------------------------- #
# Entrada: páginas con texto o con líneas ya medidas
# --------------------------------------------------------------------------- #


def _lineas(paginas: list[dict]) -> list[_Linea]:
    """Acepta ``{"texto": str}`` o ``{"lineas": [{texto, pagina, ...}]}``."""
    salida: list[_Linea] = []
    for pagina in paginas:
        numero = int(pagina.get("pagina") or 0)
        detalladas = pagina.get("lineas")
        if isinstance(detalladas, list) and detalladas:
            for entrada in detalladas:
                texto = str(entrada.get("texto") or "").strip()
                if not texto or (texto.isdigit() and len(texto) <= 3):
                    continue
                salida.append(
                    _Linea(
                        indice=len(salida),
                        pagina=int(entrada.get("pagina") or numero),
                        texto=texto,
                        tamano=float(entrada.get("tamano") or 0.0),
                        negrita=float(entrada.get("negrita") or 0.0),
                        sangria=float(entrada.get("sangria") or 0.0),
                    )
                )
            continue
        for texto in str(pagina.get("texto") or "").replace("\r\n", "\n").split("\n"):
            limpio = texto.strip()
            if not limpio or (limpio.isdigit() and len(limpio) <= 3):
                # El folio suelto no es contenido ni marcador.
                continue
            salida.append(_Linea(indice=len(salida), pagina=numero, texto=limpio))
    return salida


# --------------------------------------------------------------------------- #
# Vocabulario y niveles
# --------------------------------------------------------------------------- #


def _contar_por_tipo(candidatos: list[_Candidato]) -> dict[str, list[_Candidato]]:
    por_tipo: dict[str, list[_Candidato]] = {}
    for candidato in candidatos:
        por_tipo.setdefault(candidato.tipo, []).append(candidato)
    return por_tipo


def _filtrar_fuertes(candidatos: list[_Candidato]) -> list[_Candidato]:
    """Un tipo fuerte existe si se repite y, si es título, numera distinto."""
    por_tipo = _contar_por_tipo([c for c in candidatos if c.fuerte])
    aceptados: list[_Candidato] = []
    for _tipo, lista in por_tipo.items():
        if len(lista) < 2:
            continue
        distintos = {c.numero.upper() for c in lista}
        mayusculas = all(_es_mayuscula_sostenida(c.rotulo) for c in lista)
        # "Cátedra 2" repetido no es un nivel: no numera. "BOLILLA IV" repetido
        # sí: el documento usa mayúsculas sostenidas para el rótulo.
        if not mayusculas and len(distintos) < 2:
            continue
        aceptados.extend(lista)
    return aceptados


def _punto_numerico(texto: str) -> bool:
    return bool(_PUNTO_DECIMAL.match(texto) or _PUNTO_ORDINAL.match(texto))


def _es_rotulo_de_punto(texto: str) -> bool:
    """``3. BIBLIOGRAFÍA ESPECÍFICA`` es una sección numerada, no un punto."""
    partes = texto.strip().split(None, 1)
    if len(partes) < 2:
        return False
    resto = partes[1].strip()
    return 2 <= len(resto.split()) <= 4 and _es_mayuscula_sostenida(resto)


def _filtrar_debiles(
    todas: list[_Candidato],
    lineas: list[_Linea],
    indices_fuertes: set[int],
    tipos_fuertes: set[str],
) -> tuple[list[_Candidato], set[int]]:
    """Secciones sin numeral: solo si el documento las usa como encabezado.

    Una sección vale cuando al menos dos de sus apariciones van seguidas (a lo
    sumo por otras secciones) de un punto numérico. Así ``CONTENIDOS`` entra y
    los nombres de una tabla de cronograma quedan afuera.
    """
    debiles = [c for c in todas if not c.fuerte and c.tipo not in tipos_fuertes]
    por_clave: dict[tuple[str, str], list[_Candidato]] = {}
    for candidato in debiles:
        por_clave.setdefault((candidato.tipo, normalizar(candidato.rotulo)), []).append(candidato)

    # Toda sección repetida es una barrera para no pegar títulos de más.
    barreras = {
        c.indice
        for lista in por_clave.values()
        if len(lista) >= 2
        for c in lista
    }
    indices_debiles = {c.indice for c in debiles}
    aceptadas: list[_Candidato] = []
    for lista in por_clave.values():
        if len(lista) < 2:
            continue
        pasan = 0
        for candidato in lista:
            if _sigue_punto_numerico(
                lineas, candidato.indice, indices_debiles, indices_fuertes
            ):
                pasan += 1
        if pasan >= 2:
            aceptadas.extend(lista)
    return aceptadas, barreras


def _sigue_punto_numerico(
    lineas: list[_Linea],
    indice: int,
    indices_debiles: set[int],
    indices_fuertes: set[int],
) -> bool:
    for linea in lineas[indice + 1 : indice + 7]:
        if linea.indice in indices_fuertes:
            return False
        if linea.indice in indices_debiles:
            continue
        if _punto_numerico(linea.texto):
            return True
        return False
    return False


def _primera_aparicion(candidatos: list[_Candidato]) -> dict[str, int]:
    primera: dict[str, int] = {}
    for candidato in candidatos:
        primera.setdefault(candidato.tipo, candidato.indice)
    return primera


def _niveles(candidatos: list[_Candidato]) -> dict[str, int]:
    """Profundidad de cada tipo fuerte por anidamiento observado.

    Se deduplican los títulos repetidos (la bibliografía repite los encabezados
    de unidad). El tipo A contiene a B si las apariciones de B caen dentro de
    los intervalos de A más veces que al revés. La profundidad es el camino más
    largo en ese grafo, no una tabla fija.
    """
    unicos: dict[str, list[_Candidato]] = {}
    vistos: set[tuple[str, str]] = set()
    for candidato in candidatos:
        if not candidato.fuerte or candidato.clave in vistos:
            continue
        vistos.add(candidato.clave)
        unicos.setdefault(candidato.tipo, []).append(candidato)

    tipos = list(unicos)
    if not tipos:
        return {}
    primera = _primera_aparicion([c for lista in unicos.values() for c in lista])
    contiene: dict[tuple[str, str], int] = {}
    for a in tipos:
        apariciones_a = sorted(unicos[a], key=lambda c: c.indice)
        for b in tipos:
            if a == b:
                continue
            apariciones_b = unicos[b]
            cuenta = 0
            for k, aparicion in enumerate(apariciones_a):
                fin = (
                    apariciones_a[k + 1].indice
                    if k + 1 < len(apariciones_a)
                    else float("inf")
                )
                cuenta += sum(
                    1 for otra in apariciones_b if aparicion.indice < otra.indice < fin
                )
            contiene[(a, b)] = cuenta

    aristas: list[tuple[str, str]] = []
    for i, a in enumerate(tipos):
        for b in tipos[i + 1 :]:
            if contiene.get((a, b), 0) > contiene.get((b, a), 0) and primera[a] < primera[b]:
                aristas.append((a, b))
            elif contiene.get((b, a), 0) > contiene.get((a, b), 0) and primera[b] < primera[a]:
                aristas.append((b, a))

    niveles = {tipo: 0 for tipo in tipos}
    for _ in range(len(tipos) + 1):
        cambio = False
        for padre, hijo in aristas:
            if niveles[hijo] < niveles[padre] + 1:
                niveles[hijo] = niveles[padre] + 1
                cambio = True
        if not cambio:
            break
    return niveles


def _niveles_debiles(candidatos: list[_Candidato]) -> dict[str, int]:
    """Fallback cuando el documento no tiene ningún rótulo con numeral."""
    primera = _primera_aparicion(candidatos)
    segundo: dict[str, int] = {}
    for candidato in candidatos:
        segundo.setdefault(candidato.tipo, 10**9)
        if candidato.indice > primera[candidato.tipo]:
            segundo[candidato.tipo] = min(segundo[candidato.tipo], candidato.indice)
    ordenados = sorted(primera, key=primera.get)
    niveles: dict[str, int] = {}
    for i, tipo in enumerate(ordenados):
        if i == 0:
            niveles[tipo] = 0
            continue
        anterior = ordenados[i - 1]
        anida = primera[tipo] < segundo.get(anterior, 10**9)
        niveles[tipo] = niveles[anterior] + (1 if anida else 0)
    return niveles


def _es_continuacion_titulo(texto: str, restantes: int) -> bool:
    if restantes <= 0:
        return False
    limpio = texto.strip()
    if not limpio or limpio.endswith((".", ":", ";", "!", "?")):
        return False
    if (
        _PUNTO_DECIMAL.match(limpio)
        or _PUNTO_ORDINAL.match(limpio)
        or _PUNTO_LETRA.match(limpio)
        or _VINETA.match(limpio)
    ):
        return False
    return _es_mayuscula_sostenida(limpio)


# --------------------------------------------------------------------------- #
# Ensamblado del árbol
# --------------------------------------------------------------------------- #


def _nodo(candidato: _Candidato, profundidad: int) -> dict[str, Any]:
    return {
        "tipo": candidato.tipo,
        "titulo": candidato.titulo,
        "pagina": candidato.pagina,
        "hijos": [],
        "lineas": [candidato.indice, *candidato.extra],
        "_profundidad": profundidad,
        "_fuerte": candidato.fuerte,
        "_marcador": "",
    }


def _nodo_punto(texto: str, pagina: int, indice: int, profundidad: int) -> dict[str, Any]:
    marcador = "vineta"
    if _PUNTO_DECIMAL.match(texto):
        marcador = "decimal"
    elif _PUNTO_ORDINAL.match(texto):
        marcador = "ordinal"
    elif _PUNTO_LETRA.match(texto):
        marcador = "letra"
    return {
        "tipo": "punto",
        "titulo": texto.strip(),
        "pagina": pagina,
        "hijos": [],
        "lineas": [indice],
        "_profundidad": profundidad,
        "_fuerte": False,
        "_marcador": marcador,
    }


def _adjuntar(nodo: dict[str, Any], raices: list[dict[str, Any]], padre: dict[str, Any] | None):
    if padre is None:
        raices.append(nodo)
    else:
        padre["hijos"].append(nodo)


def _fusionar_titulos(
    candidatos: list[_Candidato], lineas: list[_Linea], barreras: set[int]
) -> list[_Candidato]:
    """Pega líneas de continuación al título del contenedor fuerte."""
    por_indice = {c.indice: c for c in candidatos}
    barreras = set(barreras) | set(por_indice)
    fusionados: list[_Candidato] = []
    for candidato in candidatos:
        if not candidato.fuerte:
            fusionados.append(candidato)
            continue
        titulo = candidato.titulo
        extra: list[int] = []
        siguiente = candidato.indice + 1
        while len(extra) < 2 and siguiente < len(lineas):
            linea = lineas[siguiente]
            if linea.indice in barreras:
                break
            if not _es_continuacion_titulo(linea.texto, 2 - len(extra)):
                break
            titulo = f"{titulo} {linea.texto.strip()}"
            extra.append(linea.indice)
            siguiente += 1
        fusionados.append(
            _Candidato(
                tipo=candidato.tipo,
                rotulo=candidato.rotulo,
                numero=candidato.numero,
                titulo=titulo,
                indice=candidato.indice,
                pagina=candidato.pagina,
                fuerte=True,
                extra=tuple(extra),
            )
        )
    return fusionados


def _podar_vinetas(nodo: dict[str, Any]) -> None:
    """Si el contenedor tiene puntos numerados, las viñetas son citas/listas."""
    def tiene_punto_fuerte(actual: dict[str, Any]) -> bool:
        for hijo in actual["hijos"]:
            if hijo["tipo"] == "punto" and hijo.get("_marcador") != "vineta":
                return True
            if tiene_punto_fuerte(hijo):
                return True
        return False

    fuerte = tiene_punto_fuerte(nodo)
    if fuerte:
        nodo["hijos"] = [
            hijo
            for hijo in nodo["hijos"]
            if not (hijo["tipo"] == "punto" and hijo.get("_marcador") == "vineta")
        ]
    for hijo in nodo["hijos"]:
        _podar_vinetas(hijo)


def _limpiar(nodo: dict[str, Any]) -> dict[str, Any]:
    return {
        "tipo": nodo["tipo"],
        "titulo": nodo["titulo"],
        "pagina": nodo["pagina"],
        "hijos": [_limpiar(hijo) for hijo in nodo["hijos"]],
        "lineas": nodo["lineas"],
    }


def _construir(
    lineas: list[_Linea],
    candidatos: list[_Candidato],
    barreras: set[int],
) -> dict[str, Any]:
    fuertes = [c for c in candidatos if c.fuerte]
    debiles = [c for c in candidatos if not c.fuerte]
    niveles = _niveles(fuertes)
    if not niveles and debiles:
        niveles = _niveles_debiles(debiles)

    mapa = {c.indice: c for c in candidatos}
    raices: list[dict[str, Any]] = []
    sin_ubicar: list[int] = []
    pila: list[tuple[int, dict[str, Any]]] = []
    creados: dict[tuple[str, str], dict[str, Any]] = {}
    secciones: dict[tuple[int, str, str], dict[str, Any]] = {}
    titulo_abierto: tuple[dict[str, Any], str, int] | None = None
    consumidas = {i for c in candidatos for i in c.extra}

    for linea in lineas:
        if linea.indice in consumidas:
            continue
        candidato = mapa.get(linea.indice)
        if candidato is not None:
            if candidato.fuerte:
                profundidad = niveles.get(candidato.tipo, 0)
                existente = creados.get(candidato.clave)
                if existente is not None:
                    while pila and pila[-1][0] >= profundidad:
                        pila.pop()
                    if not pila or pila[-1][1] is not existente:
                        pila.append((profundidad, existente))
                    if linea.indice not in existente["lineas"]:
                        existente["lineas"].append(linea.indice)
                    titulo_abierto = (existente, "contenedor", 2)
                    continue
                nodo = _nodo(candidato, profundidad)
                while pila and pila[-1][0] >= profundidad:
                    pila.pop()
                padre = pila[-1][1] if pila else None
                _adjuntar(nodo, raices, padre)
                creados[candidato.clave] = nodo
                pila.append((profundidad, nodo))
                titulo_abierto = (nodo, "contenedor", 2)
                continue

            # Sección sin numeral: hermana bajo el contenedor fuerte abierto.
            fuerte_padre = next(
                ((d, n) for d, n in reversed(pila) if n["_fuerte"]), None
            )
            if fuerte_padre is not None:
                profundidad_padre, padre = fuerte_padre
                profundidad = profundidad_padre + 1
                while pila and pila[-1][0] > profundidad_padre:
                    pila.pop()
            else:
                profundidad = niveles.get(candidato.tipo, 0)
                while pila and pila[-1][0] >= profundidad:
                    pila.pop()
                padre = pila[-1][1] if pila else None
            clave = (id(padre), candidato.tipo, normalizar(candidato.titulo))
            nodo = secciones.get(clave)
            if nodo is None:
                nodo = _nodo(candidato, profundidad)
                _adjuntar(nodo, raices, padre)
                secciones[clave] = nodo
            while pila and pila[-1][0] >= profundidad:
                pila.pop()
            pila.append((profundidad, nodo))
            if linea.indice not in nodo["lineas"]:
                nodo["lineas"].append(linea.indice)
            titulo_abierto = (nodo, "seccion", 0)
            continue

        if (
            _PUNTO_DECIMAL.match(linea.texto)
            or _PUNTO_ORDINAL.match(linea.texto)
            or _PUNTO_LETRA.match(linea.texto)
            or _VINETA.match(linea.texto)
        ):
            if _es_rotulo_de_punto(linea.texto):
                titulo_abierto = None
                if pila:
                    pila[-1][1]["lineas"].append(linea.indice)
                else:
                    sin_ubicar.append(linea.indice)
                continue
            if not pila:
                sin_ubicar.append(linea.indice)
                titulo_abierto = None
                continue
            profundidad = pila[-1][0] + 1
            nodo = _nodo_punto(linea.texto, linea.pagina, linea.indice, profundidad)
            pila[-1][1]["hijos"].append(nodo)
            titulo_abierto = (nodo, "punto", 10**9)
            continue

        if titulo_abierto is not None:
            nodo, clase, restantes = titulo_abierto
            if clase == "punto":
                # El texto de un punto sigue en las líneas siguientes hasta el
                # próximo marcador o rótulo de sección.
                if linea.indice not in barreras:
                    nodo["titulo"] = f"{nodo['titulo']} {linea.texto.strip()}".strip()
                    nodo["lineas"].append(linea.indice)
                    continue
            elif linea.indice not in barreras and _es_continuacion_titulo(
                linea.texto, restantes
            ):
                nodo["titulo"] = f"{nodo['titulo']} {linea.texto.strip()}".strip()
                nodo["lineas"].append(linea.indice)
                titulo_abierto = (nodo, clase, restantes - 1)
                continue
            titulo_abierto = None

        if pila:
            pila[-1][1]["lineas"].append(linea.indice)
        else:
            sin_ubicar.append(linea.indice)

    for nodo in raices:
        _podar_vinetas(nodo)
    return {"nodos": [_limpiar(n) for n in raices], "sin_ubicar": sin_ubicar}


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #


def inferir(paginas: list[dict]) -> dict[str, Any]:
    """Infiere un árbol de contenedores y puntos desde las líneas del documento.

    ``paginas`` acepta ``{"pagina": 1, "texto": "..."}`` o páginas con
    ``{"lineas": [{"texto", "pagina", "tamano", "negrita", "sangria"}]}``.
    El segundo formato conserva las señales de formato si el artefacto las trae.
    """
    lineas = _lineas(paginas)
    if not lineas:
        return {"nodos": [], "sin_ubicar": []}

    todas: list[_Candidato] = []
    for linea in lineas:
        fuerte = _candidato_fuerte(linea)
        if fuerte is not None:
            todas.append(fuerte)
            continue
        debil = _candidato_debil(linea)
        if debil is not None:
            todas.append(debil)

    fuertes = _filtrar_fuertes(todas)
    tipos_fuertes = {c.tipo for c in fuertes}
    indices_fuertes = {c.indice for c in fuertes}
    debiles, barreras = _filtrar_debiles(todas, lineas, indices_fuertes, tipos_fuertes)

    candidatos = _fusionar_titulos([*fuertes, *debiles], lineas, barreras)
    return _construir(lineas, candidatos, barreras)
