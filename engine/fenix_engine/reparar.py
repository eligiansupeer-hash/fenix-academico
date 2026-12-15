"""Reparador con restricciones: verifica un parseo y propone el cambio mínimo.

``verificar`` recorre las restricciones duras de ``docs/ARQUITECTURA_INGESTA.md``
§10.2 sobre una estructura ya decodificada:

1. **Monotonía** — unidades y puntos en el orden del texto.
2. **Numeración** — códigos sin saltos ni duplicados (se reportan, no se corrigen).
3. **Cobertura** — ninguna línea con contenido queda afuera.
4. **Bibliografía** — ninguna entrada termina en conector colgante.
5. **Alcance** — una cita solo pertenece a un punto si el documento lo declara.

Cada hallazgo trae ``evidencia`` y una ``reparacion`` que es una **propuesta**:

.. code-block:: python

    {"accion": "mover_a_cuerpo", "segura": True, "destino": {...}}

``aplicar_seguras`` aplica solo las propuestas marcadas ``segura=True`` y con
acciones que no pueden perder texto: mover texto de una lista de descarte al
cuerpo de un nodo, o eliminar copias exactas de una línea que ya está en ese
cuerpo. Todo lo demás queda pendiente para el gate o para la humana.

Invariante: si una propuesta implica descartar texto que no está conservado en
otro lado, no es ``segura``. ``aplicar_seguras`` vuelve a comprobarlo antes de
mutar, y devuelve una copia profunda: la estructura de entrada nunca se toca.

Puro y determinista: sin I/O y sin reloj.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .cobertura import contiene_frase, linea_con_contenido
from .parse import _PIE_PAGINA, _VINETA_BIB, colapsar, termina_en_conector

__all__ = ["LARGO_MINIMO", "aplicar_seguras", "verificar"]

# Se conserva el símbolo por compatibilidad de imports; la cobertura ya no usa
# un umbral de largo: decide ``cobertura.linea_con_contenido``.
LARGO_MINIMO = 20

# Prefijos estructurales que el decodificador quita del título de unidad/punto.
_PREFIJO_CONTENEDOR = re.compile(
    r"^\s*(?:UNIDAD|N[ÚU]CLEO|EJE|BOLILLA|M[ÓO]DULO|BLOQUE|TEMA|PARTE|SECCI[ÓO]N"
    r"|CAP[ÍI]TULO|TEMAS|EJES)\b\s*(?:N\s*[°ºo\.]?\s*)?[IVXLCDM0-9]{0,6}\s*[.:\-–—]?\s*",
    re.IGNORECASE,
)
_PREFIJO_DECIMAL = re.compile(r"^\s*\d{1,2}(?:\.\d{1,2}){1,3}\s*[.)\-–—:\s]+\s*")
_PREFIJO_ITEM = re.compile(r"^\s*(?:\d{1,2}|[a-zA-Z])\s*[.)\-–—:\s]+\s*")
_VINETA = re.compile(r"^\s*[-–—•*·]+\s+")


# --------------------------------------------------------------------------- #
# Lectura tolerante: el esquema nuevo (``estructurar``) y el de ``parse.py``
# --------------------------------------------------------------------------- #


def _entero(valor: Any) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _unidades(estructura: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    unidades = estructura.get("unidades") if isinstance(estructura, Mapping) else None
    return [u for u in unidades or [] if isinstance(u, Mapping)]


def _puntos(unidad: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [p for p in unidad.get("puntos") or [] if isinstance(p, Mapping)]


def _campo_cuerpo(nodo: Mapping[str, Any]) -> str:
    if "cuerpo" in nodo:
        return "cuerpo"
    if "contenido" in nodo:
        return "contenido"
    return "cuerpo"


def _cuerpo(nodo: Mapping[str, Any]) -> str:
    return str(nodo.get(_campo_cuerpo(nodo)) or "")


def _texto_cita(cita: Mapping[str, Any]) -> str:
    return str(cita.get("texto") or cita.get("cruda") or "")


def _titulo_unidad(unidad: Mapping[str, Any]) -> str:
    return str(unidad.get("titulo") or unidad.get("etiqueta") or "")


def _titulo_punto(punto: Mapping[str, Any]) -> str:
    return str(punto.get("titulo") or punto.get("titulo_largo") or "")


def _indice(nodo: Mapping[str, Any]) -> int | None:
    valor = nodo.get("indice")
    return valor if isinstance(valor, int) else None


def _pagina(nodo: Mapping[str, Any]) -> Any:
    return nodo.get("pagina")


def _todas_las_citas(estructura: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [c for c in estructura.get("citas") or [] if isinstance(c, Mapping)]


# --------------------------------------------------------------------------- #
# Hallazgos
# --------------------------------------------------------------------------- #


def _hallazgo(
    restriccion: str,
    severidad: str,
    *,
    indice: Any = None,
    pagina: Any = None,
    texto: Any = "",
    evidencia: Any = None,
    reparacion: Any = None,
) -> dict[str, Any]:
    return {
        "restriccion": restriccion,
        "severidad": severidad,
        "indice": indice if isinstance(indice, int) else None,
        "pagina": pagina,
        "texto": colapsar(str(texto or ""))[:300],
        "evidencia": evidencia if isinstance(evidencia, dict) else {},
        "reparacion": reparacion
        if isinstance(reparacion, dict)
        else {"accion": "revisar", "segura": False},
    }


def _pendiente(accion: str, **detalle: Any) -> dict[str, Any]:
    """Propuesta que NO se aplica sola: cambiar el parseo sin evidencia humana."""
    return {"accion": accion, "segura": False, **detalle}


def _clave_orden(hallazgo: Mapping[str, Any]) -> tuple:
    indice = hallazgo.get("indice")
    pagina = _entero(hallazgo.get("pagina"))
    return (
        indice is None,
        indice if isinstance(indice, int) else 0,
        pagina if pagina is not None else -1,
        str(hallazgo.get("restriccion") or ""),
        str(hallazgo.get("texto") or ""),
    )


# --------------------------------------------------------------------------- #
# 1. Monotonía
# --------------------------------------------------------------------------- #


def _ordenes(nodos: Sequence[Mapping[str, Any]]) -> list[tuple]:
    """Claves comparables: índice de línea si existe; si no, página y posición."""
    indices = [_indice(nodo) for nodo in nodos]
    if nodos and all(indice is not None for indice in indices):
        return [(indice,) for indice in indices]
    claves = []
    for posicion, nodo in enumerate(nodos):
        pagina = _entero(_pagina(nodo))
        claves.append((pagina if pagina is not None else -1, posicion))
    return claves


def _monotonia(
    nodos: Sequence[Mapping[str, Any]],
    restriccion: str,
    etiqueta: str,
    titulo,
) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    ordenes = _ordenes(nodos)
    for posicion in range(1, len(nodos)):
        if ordenes[posicion] >= ordenes[posicion - 1]:
            continue
        actual, anterior = nodos[posicion], nodos[posicion - 1]
        hallazgos.append(
            _hallazgo(
                restriccion,
                "alta",
                indice=_indice(actual),
                pagina=_pagina(actual),
                texto=titulo(actual),
                evidencia={
                    "anterior": titulo(anterior),
                    "indice_anterior": ordenes[posicion - 1][-1],
                    "indice_actual": ordenes[posicion][-1],
                    "clase": etiqueta,
                },
                reparacion=_pendiente(
                    "reordenar",
                    orden="texto",
                    nota="el orden del texto manda; reordenar cambia la estructura",
                ),
            )
        )
    return hallazgos


# --------------------------------------------------------------------------- #
# 2. Numeración
# --------------------------------------------------------------------------- #


def _numeracion_unidades(unidades: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    numeros = [_entero(u.get("numero")) for u in unidades]
    presentes = {n for n in numeros if n is not None}
    vistos: set[int] = set()
    previo: int | None = None
    for unidad, numero in zip(unidades, numeros, strict=False):
        if numero is None:
            continue
        if numero in vistos:
            hallazgos.append(
                _hallazgo(
                    "numeracion_duplicada",
                    "media",
                    indice=_indice(unidad),
                    pagina=_pagina(unidad),
                    texto=_titulo_unidad(unidad),
                    evidencia={"numero": numero, "tipo": "unidad"},
                    reparacion=_pendiente(
                        "fusionar_duplicado",
                        nota="fusionar dos unidades puede perder texto",
                    ),
                )
            )
        elif previo is not None and numero < previo:
            hallazgos.append(
                _hallazgo(
                    "numeracion_regresiva",
                    "alta",
                    indice=_indice(unidad),
                    pagina=_pagina(unidad),
                    texto=_titulo_unidad(unidad),
                    evidencia={"anterior": previo, "actual": numero, "tipo": "unidad"},
                    reparacion=_pendiente(
                        "renumerar",
                        nota="cambiar el número declarado exige revisión humana",
                    ),
                )
            )
        elif (
            previo is not None
            and numero > previo + 1
            and (previo + 1) not in presentes
        ):
            hallazgos.append(
                _hallazgo(
                    "numeracion_salto",
                    "media",
                    indice=_indice(unidad),
                    pagina=_pagina(unidad),
                    texto=_titulo_unidad(unidad),
                    evidencia={
                        "anterior": previo,
                        "actual": numero,
                        "faltantes": list(range(previo + 1, numero)),
                        "tipo": "unidad",
                    },
                    reparacion=_pendiente(
                        "renumerar", nota="el salto puede ser una unidad no extraída"
                    ),
                )
            )
        vistos.add(numero)
        previo = numero
    return hallazgos


def _partes_codigo(codigo: str) -> tuple[str, str, int | None]:
    """``(prefijo, tipo, ordinal)`` de un código de punto ("1.a" -> ("1","letra",1))."""
    prefijo, _, ultimo = codigo.rpartition(".")
    if not prefijo:
        prefijo, ultimo = "", codigo
    if ultimo.isdigit():
        return prefijo, "digito", int(ultimo)
    if len(ultimo) == 1 and ultimo.isalpha():
        return prefijo, "letra", ord(ultimo.lower()) - 96
    return prefijo, "otro", None


def _numeracion_puntos(
    unidades: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    for unidad in unidades:
        puntos = _puntos(unidad)
        numero_unidad = _entero(unidad.get("numero"))
        vistos: dict[str, Mapping[str, Any]] = {}
        for punto in puntos:
            codigo = str(punto.get("codigo") or "").strip()
            if not codigo:
                continue
            if codigo in vistos:
                hallazgos.append(
                    _hallazgo(
                        "numeracion_duplicada",
                        "alta",
                        indice=_indice(punto),
                        pagina=_pagina(punto),
                        texto=_titulo_punto(punto),
                        evidencia={
                            "codigo": codigo,
                            "tipo": "punto",
                            "unidad": numero_unidad,
                        },
                        reparacion=_pendiente(
                            "fusionar_duplicado",
                            nota="fusionar códigos repetidos descarta uno de los dos textos",
                        ),
                    )
                )
            else:
                vistos[codigo] = punto

        # Secuencia por grupo (prefijo + tipo). Los códigos "1.a" y "1.1" son
        # grupos distintos: la letra y el dígito no se comparan entre sí.
        grupos: dict[tuple[str, str], list[tuple[Mapping[str, Any], int]]] = {}
        for punto in puntos:
            codigo = str(punto.get("codigo") or "").strip()
            if not codigo:
                continue
            prefijo, tipo, ordinal = _partes_codigo(codigo)
            if ordinal is None:
                continue
            grupos.setdefault((prefijo, tipo), []).append((punto, ordinal))

        for (prefijo, tipo), serie in grupos.items():
            presentes = {ordinal for _, ordinal in serie}
            previo: int | None = None
            for punto, ordinal in serie:
                if previo is not None:
                    if ordinal < previo:
                        hallazgos.append(
                            _hallazgo(
                                "numeracion_regresiva",
                                "alta",
                                indice=_indice(punto),
                                pagina=_pagina(punto),
                                texto=_titulo_punto(punto),
                                evidencia={
                                    "grupo": f"{prefijo}.{tipo}",
                                    "anterior": previo,
                                    "actual": ordinal,
                                    "tipo": "punto",
                                },
                                reparacion=_pendiente(
                                    "renumerar",
                                    nota="el código retrocede dentro de su unidad",
                                ),
                            )
                        )
                    elif ordinal > previo + 1 and (previo + 1) not in presentes:
                        hallazgos.append(
                            _hallazgo(
                                "numeracion_salto",
                                "media",
                                indice=_indice(punto),
                                pagina=_pagina(punto),
                                texto=_titulo_punto(punto),
                                evidencia={
                                    "grupo": f"{prefijo}.{tipo}",
                                    "anterior": previo,
                                    "actual": ordinal,
                                    "faltantes": list(range(previo + 1, ordinal)),
                                    "tipo": "punto",
                                },
                                reparacion=_pendiente(
                                    "renumerar",
                                    nota="el salto puede ser un punto no extraído",
                                ),
                            )
                        )
                previo = ordinal

        # El código numérico declara a qué unidad pertenece el punto.
        if numero_unidad is not None:
            for punto in puntos:
                codigo = str(punto.get("codigo") or "").strip()
                m = re.match(r"^(\d{1,2})(?:\.|$)", codigo)
                if m and int(m.group(1)) != numero_unidad:
                    hallazgos.append(
                        _hallazgo(
                            "codigo_fuera_de_unidad",
                            "media",
                            indice=_indice(punto),
                            pagina=_pagina(punto),
                            texto=_titulo_punto(punto),
                            evidencia={
                                "codigo": codigo,
                                "unidad": numero_unidad,
                                "declarada": int(m.group(1)),
                            },
                            reparacion=_pendiente(
                                "reasignar_punto",
                                nota="el código dice otra unidad; mover cambia el alcance",
                            ),
                        )
                    )
    return hallazgos


# --------------------------------------------------------------------------- #
# 3. Cobertura
# --------------------------------------------------------------------------- #


def _texto_estructura(estructura: Any) -> str:
    """Todo el texto que la estructura conserva (en cualquier campo)."""

    partes: list[str] = []

    def visitar(obj: Any) -> None:
        if isinstance(obj, str):
            partes.append(obj)
        elif isinstance(obj, Mapping):
            for valor in obj.values():
                visitar(valor)
        elif isinstance(obj, (list, tuple)):
            for valor in obj:
                visitar(valor)

    visitar(estructura)
    return colapsar(" ".join(partes))


def _sin_vineta(texto: str) -> str:
    """Texto sin viñeta inicial, con el mismo vocabulario que ``parse.py``."""
    t = texto.strip()
    m = _VINETA_BIB.match(t)
    if m is not None and m.group(1).strip():
        t = m.group(1)
    return colapsar(t)


def _payload(texto: str) -> str:
    """Línea sin el prefijo estructural (rótulo de unidad, código, viñeta)."""
    limpio = _PREFIJO_CONTENEDOR.sub("", _sin_vineta(texto))
    limpio = _PREFIJO_DECIMAL.sub("", limpio)
    limpio = _PREFIJO_ITEM.sub("", limpio)
    limpio = _VINETA.sub("", limpio)
    return colapsar(limpio)


def _como_lineas(texto_lineas: Sequence[Any] | None) -> list[dict[str, Any]]:
    lineas: list[dict[str, Any]] = []
    for posicion, item in enumerate(texto_lineas or []):
        if isinstance(item, Mapping):
            texto = item.get("texto")
            if texto is None:
                texto = item.get("linea")
            lineas.append(
                {
                    "indice": item.get("indice", posicion),
                    "pagina": item.get("pagina"),
                    "texto": str(texto or ""),
                }
            )
        else:
            lineas.append({"indice": posicion, "pagina": None, "texto": str(item)})
    return lineas


def _cobertura(
    estructura: Mapping[str, Any], texto_lineas: Sequence[Any] | None
) -> list[dict[str, Any]]:
    corpus = _texto_estructura(estructura)
    hallazgos: list[dict[str, Any]] = []
    unidades = _unidades(estructura)
    for linea in _como_lineas(texto_lineas):
        if _PIE_PAGINA.fullmatch(linea["texto"].strip()):
            # Mismo criterio que el motor: un pie de página no es contenido.
            continue
        texto = _sin_vineta(linea["texto"])
        if not texto:
            continue
        if not linea_con_contenido(linea["texto"]):
            # Separadores, pies y adornos sin texto: no hay contenido que perder.
            continue
        if contiene_frase(corpus, texto):
            continue
        payload = _payload(texto)
        if payload and contiene_frase(corpus, payload):
            continue
        destino = (
            {"tipo": "unidad", "numero": unidades[0].get("numero")} if unidades else None
        )
        hallazgos.append(
            _hallazgo(
                "cobertura",
                "alta",
                indice=linea.get("indice"),
                pagina=linea.get("pagina"),
                texto=texto,
                evidencia={"payload": payload[:200]},
                reparacion=_pendiente(
                    "agregar_a_cuerpo",
                    destino=destino,
                    nota=(
                        "el destino no se puede probar sin revisión: reinsertar a ciegas "
                        "puede duplicar una línea reflowada"
                    ),
                ),
            )
        )
    return hallazgos


# --------------------------------------------------------------------------- #
# 4. Bibliografía
# --------------------------------------------------------------------------- #


def _bibliografia(estructura: Mapping[str, Any]) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    for cita in _todas_las_citas(estructura):
        texto = _texto_cita(cita)
        if not texto or not termina_en_conector(texto):
            continue
        hallazgos.append(
            _hallazgo(
                "bibliografia_conector",
                "media",
                indice=cita.get("indice"),
                pagina=cita.get("pagina"),
                texto=texto,
                evidencia={"termina_en": texto.rstrip()[-24:]},
                reparacion=_pendiente(
                    "unir_con_siguiente",
                    nota="la entrada siguiente pertenece a esta; unir exige ver el texto",
                ),
            )
        )
    return hallazgos


# --------------------------------------------------------------------------- #
# 5. Alcance
# --------------------------------------------------------------------------- #


def _alcance_declarado(cita: Mapping[str, Any]) -> str | None:
    mapeo = cita.get("alcance_mapeo")
    if isinstance(mapeo, str) and mapeo:
        return mapeo
    alcance = cita.get("alcance")
    if isinstance(alcance, Mapping) and alcance.get("tipo"):
        return str(alcance["tipo"])
    if isinstance(alcance, str) and alcance:
        return alcance
    return None


def _alcance(estructura: Mapping[str, Any]) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    for cita in _todas_las_citas(estructura):
        if _alcance_declarado(cita) is not None:
            continue
        texto = _texto_cita(cita)
        hallazgos.append(
            _hallazgo(
                "alcance_cita",
                "media",
                indice=cita.get("indice"),
                pagina=cita.get("pagina"),
                texto=texto,
                evidencia={
                    "unidad": cita.get("unidad"),
                    "punto": cita.get("punto"),
                    "nota": "la posición no es una declaración de alcance",
                },
                reparacion=_pendiente(
                    "asignar_alcance",
                    nota="solo el documento puede declarar el alcance de una cita",
                ),
            )
        )
    return hallazgos


# --------------------------------------------------------------------------- #
# Duplicados exactos y preámbulo (reparaciones seguras)
# --------------------------------------------------------------------------- #


def _duplicados_de_cuerpo(
    nodo: Mapping[str, Any], destino: dict[str, Any]
) -> list[dict[str, Any]]:
    cuerpo = _cuerpo(nodo)
    if not cuerpo:
        return []
    lineas = [colapsar(parte) for parte in cuerpo.split("\n") if parte.strip()]
    vistos: set[str] = set()
    repetidos: list[str] = []
    for linea in lineas:
        if linea in vistos and linea not in repetidos:
            repetidos.append(linea)
        vistos.add(linea)
    hallazgos = []
    for texto in repetidos:
        hallazgos.append(
            _hallazgo(
                "duplicado_exacto",
                "baja",
                indice=_indice(nodo),
                pagina=_pagina(nodo),
                texto=texto,
                evidencia={"destino": destino, "copias": lineas.count(texto)},
                reparacion={
                    "accion": "quitar_duplicado_exacto",
                    "segura": True,
                    "texto": texto,
                    "destino": destino,
                    "nota": "queda una copia exacta en el mismo cuerpo",
                },
            )
        )
    return hallazgos


def _duplicados(estructura: Mapping[str, Any]) -> list[dict[str, Any]]:
    hallazgos: list[dict[str, Any]] = []
    for unidad in _unidades(estructura):
        numero = unidad.get("numero")
        hallazgos += _duplicados_de_cuerpo(
            unidad, {"tipo": "unidad", "numero": numero}
        )
        for punto in _puntos(unidad):
            hallazgos += _duplicados_de_cuerpo(
                punto,
                {"tipo": "punto", "codigo": punto.get("codigo"), "numero": numero},
            )
    return hallazgos


def _preambulo(estructura: Mapping[str, Any]) -> list[dict[str, Any]]:
    unidades = _unidades(estructura)
    if not unidades:
        return []
    destino = {"tipo": "unidad", "numero": unidades[0].get("numero")}
    hallazgos: list[dict[str, Any]] = []
    for item in estructura.get("preambulo") or []:
        if not isinstance(item, Mapping) or not str(item.get("texto") or "").strip():
            continue
        texto = colapsar(str(item["texto"]))
        hallazgos.append(
            _hallazgo(
                "preambulo_movible",
                "baja",
                indice=item.get("indice"),
                pagina=item.get("pagina"),
                texto=texto,
                evidencia={"motivo": item.get("motivo"), "destino": destino},
                reparacion={
                    "accion": "mover_a_cuerpo",
                    "segura": True,
                    "texto": texto,
                    "origen": {"lista": "preambulo", "indice": item.get("indice")},
                    "destino": destino,
                    "nota": "el texto no se descarta: pasa al cuerpo de la primera unidad",
                },
            )
        )
    for item in estructura.get("descartado") or []:
        if not isinstance(item, Mapping) or item.get("motivo") != "preambulo_sin_unidad":
            continue
        texto = colapsar(str(item.get("texto") or ""))
        if not texto:
            continue
        hallazgos.append(
            _hallazgo(
                "descartado_movible",
                "baja",
                indice=item.get("indice"),
                pagina=item.get("pagina"),
                texto=texto,
                evidencia={"motivo": item.get("motivo"), "destino": destino},
                reparacion={
                    "accion": "mover_a_cuerpo",
                    "segura": True,
                    "texto": texto,
                    "origen": {"lista": "descartado", "indice": item.get("indice")},
                    "destino": destino,
                    "nota": "motivo 'preambulo_sin_unidad' con unidad disponible",
                },
            )
        )
    return hallazgos


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #


def verificar(
    estructura: Mapping[str, Any], texto_lineas: Sequence[Any] | None
) -> list[dict[str, Any]]:
    """Restricciones duras de §10.2 sobre una estructura ya decodificada.

    ``estructura``: salida de ``estructurar`` o el ``parsed.json`` de ``parse.py``
    (se leen ``cuerpo``/``contenido`` y ``texto``/``cruda`` indistintamente).
    ``texto_lineas``: líneas del documento (dicts con ``texto``/``pagina``/
    ``indice`` o strings) para medir cobertura.

    Devuelve los hallazgos ordenados por posición del texto. Cada uno es una
    propuesta: ``verificar`` no cambia nada.
    """
    if not isinstance(estructura, Mapping):
        raise TypeError("estructura debe ser un dict")
    unidades = _unidades(estructura)
    hallazgos: list[dict[str, Any]] = []
    hallazgos += _monotonia(unidades, "monotonia_unidades", "unidad", _titulo_unidad)
    for unidad in unidades:
        hallazgos += _monotonia(
            _puntos(unidad), "monotonia_puntos", "punto", _titulo_punto
        )
    hallazgos += _numeracion_unidades(unidades)
    hallazgos += _numeracion_puntos(unidades)
    hallazgos += _cobertura(estructura, texto_lineas)
    hallazgos += _bibliografia(estructura)
    hallazgos += _alcance(estructura)
    hallazgos += _duplicados(estructura)
    hallazgos += _preambulo(estructura)
    return sorted(hallazgos, key=_clave_orden)


# --------------------------------------------------------------------------- #
# Aplicación de las reparaciones seguras
# --------------------------------------------------------------------------- #


def _nodo_destino(
    estructura: dict[str, Any], destino: Any
) -> dict[str, Any] | None:
    if not isinstance(destino, Mapping):
        return None
    tipo = destino.get("tipo")
    numero = _entero(destino.get("numero"))
    unidades = estructura.get("unidades") or []
    if tipo == "unidad":
        for unidad in unidades:
            if _entero(unidad.get("numero")) == numero:
                return unidad
        return None
    if tipo == "punto":
        codigo = str(destino.get("codigo") or "")
        for unidad in unidades:
            if numero is not None and _entero(unidad.get("numero")) != numero:
                continue
            for punto in unidad.get("puntos") or []:
                if str(punto.get("codigo") or "") == codigo:
                    return punto
        return None
    return None


def _mover_a_cuerpo(estructura: dict[str, Any], reparacion: Mapping[str, Any]) -> bool:
    origen = reparacion.get("origen")
    if not isinstance(origen, Mapping):
        return False
    lista = origen.get("lista")
    if lista not in ("preambulo", "descartado"):
        return False
    items = estructura.get(lista)
    if not isinstance(items, list):
        return False
    indice = origen.get("indice")
    texto = colapsar(str(reparacion.get("texto") or ""))
    if not texto:
        return False
    posicion = next(
        (
            pos
            for pos, item in enumerate(items)
            if isinstance(item, Mapping)
            and colapsar(str(item.get("texto") or "")) == texto
            and (indice is None or item.get("indice") == indice)
        ),
        None,
    )
    if posicion is None:
        return False
    destino = _nodo_destino(estructura, reparacion.get("destino"))
    if destino is None:
        return False
    campo = _campo_cuerpo(destino)
    actual = str(destino.get(campo) or "")
    destino[campo] = f"{actual}\n{texto}" if actual else texto
    del items[posicion]
    return True


def _quitar_duplicado(
    estructura: dict[str, Any], reparacion: Mapping[str, Any]
) -> bool:
    texto = colapsar(str(reparacion.get("texto") or ""))
    if not texto:
        return False
    destino = _nodo_destino(estructura, reparacion.get("destino"))
    if destino is None:
        return False
    campo = _campo_cuerpo(destino)
    lineas = str(destino.get(campo) or "").split("\n")
    if sum(1 for linea in lineas if colapsar(linea) == texto) < 2:
        return False
    nuevas: list[str] = []
    vistas: set[str] = set()
    for linea in lineas:
        normalizada = colapsar(linea)
        if normalizada == texto:
            if normalizada in vistas:
                continue
            vistas.add(normalizada)
        nuevas.append(linea)
    destino[campo] = "\n".join(nuevas)
    return True


def _resumen(hallazgo: Mapping[str, Any], reparacion: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "restriccion": hallazgo.get("restriccion"),
        "indice": hallazgo.get("indice"),
        "pagina": hallazgo.get("pagina"),
        "accion": reparacion.get("accion"),
        "texto": str(reparacion.get("texto") or "")[:300],
        "destino": copy.deepcopy(reparacion.get("destino")),
    }


def aplicar_seguras(
    estructura: Mapping[str, Any], hallazgos: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Aplica solo las reparaciones ``segura=True``; devuelve copia y aplicadas.

    Acciones admitidas: ``mover_a_cuerpo`` (saca texto de ``preambulo`` o
    ``descartado`` y lo agrega al cuerpo de un nodo existente) y
    ``quitar_duplicado_exacto`` (deja una copia en el mismo cuerpo). Ambas
    conservan el texto. Cualquier otra acción, o una que no pueda verificarse
    contra la estructura, queda pendiente y no se informa como aplicada.
    """
    nueva = copy.deepcopy(dict(estructura))
    aplicadas: list[dict[str, Any]] = []
    for hallazgo in hallazgos or []:
        reparacion = hallazgo.get("reparacion") if isinstance(hallazgo, Mapping) else None
        if not isinstance(reparacion, Mapping) or reparacion.get("segura") is not True:
            continue
        accion = reparacion.get("accion")
        if accion == "mover_a_cuerpo" and _mover_a_cuerpo(nueva, reparacion):
            aplicadas.append(_resumen(hallazgo, reparacion))
        elif accion == "quitar_duplicado_exacto" and _quitar_duplicado(nueva, reparacion):
            aplicadas.append(_resumen(hallazgo, reparacion))
    return nueva, aplicadas
