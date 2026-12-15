"""Grafo documental: nodos y aristas sobre el esquema real de parsed.json.

No usa ``pertenece_a`` (eso es verdad v2): trabaja con ``unidades``,
``puntos``, ``subpuntos``, ``citas`` y ``alcance_nodo`` tal como los exporta
el parser. Sirve para construir el grafo y detectar referencias colgantes,
ids duplicados y ciclos sin mutar la estructura.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

__all__ = ["construir_grafo", "validar_grafo"]


def _nodo(nid: str, tipo: str, titulo: str = "", pagina: Any = None, **extra) -> dict:
    datos = {"id": nid, "tipo": tipo, "titulo": str(titulo or ""), "pagina": pagina}
    datos.update(extra)
    return datos


def _resolver_alcance(
    cita: Mapping[str, Any], unidades: dict, puntos: dict, subpuntos: dict
) -> tuple[str | None, str]:
    alcance = cita.get("alcance_nodo")
    if isinstance(alcance, Mapping):
        tipo = str(alcance.get("tipo") or "").strip().lower()
        codigo = str(alcance.get("codigo") or "").strip()
        if tipo in ("general", "catedra", "documento"):
            return "doc", ""
        if codigo:
            if f"u:{codigo}" in unidades or str(codigo) in unidades:
                return f"u:{codigo}", ""
            if f"p:{codigo}" in puntos:
                return f"p:{codigo}", ""
            if f"sp:{codigo}" in subpuntos:
                return f"sp:{codigo}", ""
            return None, f"alcance_nodo {tipo}/{codigo} no existe"
        if tipo and tipo != "general":
            return None, f"alcance_nodo sin código para tipo {tipo}"
    punto = str(cita.get("punto") or "").strip()
    if punto and f"p:{punto}" in puntos:
        return f"p:{punto}", ""
    unidad = cita.get("unidad")
    if unidad is not None and str(unidad).strip():
        clave = str(unidad).strip()
        if f"u:{clave}" in unidades:
            return f"u:{clave}", ""
    for codigo in cita.get("puntos") or []:
        if f"p:{codigo}" in puntos:
            return f"p:{codigo}", ""
        if f"sp:{codigo}" in subpuntos:
            return f"sp:{codigo}", ""
    if cita.get("alcance_mapeo") == "general" or cita.get("global_ref"):
        return "doc", ""
    return None, ""


def construir_grafo(estructura: Mapping[str, Any]) -> dict:
    """Construye ``{"nodos", "aristas", "tipos"}`` a partir de parsed/verdad."""
    if not isinstance(estructura, Mapping):
        raise TypeError("estructura debe ser un mapping")
    nodos: list[dict] = [_nodo("doc", "documento", str(estructura.get("documento") or ""))]
    aristas: list[dict] = []
    unidades: dict[str, dict] = {}
    puntos: dict[str, dict] = {}
    subpuntos: dict[str, dict] = {}
    citas_nodos: dict[str, dict] = {}

    def agregar_arista(origen: str, destino: str, tipo: str, **extra) -> None:
        aristas.append({"origen": origen, "destino": destino, "tipo": tipo, **extra})

    def agregar_cita(cita: Mapping[str, Any], padre: str | None, indice: int) -> str:
        cid = str(cita.get("id") or cita.get("clave") or "").strip()
        if not cid:
            cid = f"sin-id-{indice}"
        nid = f"c:{cid}"
        texto = str(cita.get("texto") or cita.get("cruda") or "")
        nodo = _nodo(nid, "cita", texto, cita.get("pagina"), cita_id=cid)
        if nid in citas_nodos:
            nodo["duplicado"] = True
        else:
            citas_nodos[nid] = nodo
            nodos.append(nodo)
        if padre:
            agregar_arista(padre, nid, "contiene")
        return nid

    contador_citas = 0

    def recorrer_nodos(lista: Any, padre: str) -> None:
        nonlocal contador_citas
        if not isinstance(lista, list):
            return
        for indice, hijo in enumerate(lista, 1):
            if not isinstance(hijo, Mapping):
                continue
            tipo_libre = str(hijo.get("tipo") or "nodo").strip().lower()
            ident = str(hijo.get("id") or "").strip() or f"nodo-{indice}"
            nid = f"n:{ident}"
            if nid not in {n["id"] for n in nodos}:
                nodos.append(
                    _nodo(
                        nid,
                        tipo_libre or "nodo",
                        hijo.get("titulo") or hijo.get("texto"),
                        hijo.get("pagina"),
                    )
                )
            agregar_arista(padre, nid, "contiene")
            for cita in hijo.get("citas") or []:
                if isinstance(cita, Mapping):
                    contador_citas += 1
                    agregar_cita(cita, nid, contador_citas)
            recorrer_nodos(hijo.get("hijos") or [], nid)

    def recorrer_unidad(unidad: Mapping[str, Any]) -> None:
        nonlocal contador_citas
        numero = str(unidad.get("numero") or unidad.get("id") or "").strip()
        uid = f"u:{numero}"
        tipo = str(unidad.get("tipo_contenedor") or unidad.get("tipo") or "unidad")
        titulo = " ".join(
            parte
            for parte in (str(unidad.get("etiqueta") or ""), str(unidad.get("titulo") or ""))
            if parte
        ).strip()
        if uid not in unidades:
            nodo = _nodo(uid, tipo, titulo, unidad.get("pagina"), codigo=numero)
            unidades[uid] = nodo
            nodos.append(nodo)
        agregar_arista("doc", uid, "contiene")
        for cita in unidad.get("citas") or []:
            if isinstance(cita, Mapping):
                contador_citas += 1
                agregar_cita(cita, uid, contador_citas)
        for punto in unidad.get("puntos") or []:
            if not isinstance(punto, Mapping):
                continue
            codigo = str(punto.get("codigo") or "").strip() or f"p{len(puntos) + 1}"
            pid = f"p:{codigo}"
            if pid not in puntos:
                pn = _nodo(
                    pid,
                    "punto",
                    punto.get("titulo") or "",
                    punto.get("pagina"),
                    codigo=codigo,
                )
                puntos[pid] = pn
                nodos.append(pn)
            agregar_arista(uid, pid, "contiene")
            for cita in punto.get("citas") or []:
                if isinstance(cita, Mapping):
                    contador_citas += 1
                    agregar_cita(cita, pid, contador_citas)
            for sub in punto.get("subpuntos") or []:
                if not isinstance(sub, Mapping):
                    continue
                scodigo = str(sub.get("codigo") or "").strip() or f"s{len(subpuntos) + 1}"
                sid = f"sp:{scodigo}"
                if sid not in subpuntos:
                    sn = _nodo(
                        sid,
                        "subpunto",
                        sub.get("titulo") or "",
                        sub.get("pagina"),
                        codigo=scodigo,
                    )
                    subpuntos[sid] = sn
                    nodos.append(sn)
                agregar_arista(pid, sid, "contiene")
                for cita in sub.get("citas") or []:
                    if isinstance(cita, Mapping):
                        contador_citas += 1
                        agregar_cita(cita, sid, contador_citas)

    for unidad in estructura.get("unidades") or []:
        if isinstance(unidad, Mapping):
            recorrer_unidad(unidad)
    for nodo in estructura.get("nodos") or []:
        recorrer_nodos([nodo], "doc")

    # Citas top-level (formato parsed.json): resolver alcance y conectar.
    for cita in estructura.get("citas") or []:
        if not isinstance(cita, Mapping):
            continue
        contador_citas += 1
        nid = agregar_cita(cita, None, contador_citas)
        alcance, problema = _resolver_alcance(cita, unidades, puntos, subpuntos)
        if alcance:
            agregar_arista(alcance, nid, "contiene")
        elif problema:
            agregar_arista("doc", nid, "referencia_colgante", problema=problema)

    return {
        "nodos": nodos,
        "aristas": aristas,
        "unidades": unidades,
        "puntos": puntos,
        "subpuntos": subpuntos,
        "citas": citas_nodos,
    }


def _hallazgo(codigo: str, severidad: str, texto: str, pagina: Any = None, **evidencia) -> dict:
    return {
        "restriccion": codigo,
        "severidad": severidad,
        "indice": None,
        "pagina": pagina,
        "texto": texto,
        "evidencia": evidencia,
        "reparacion": {
            "accion": "revisar_grafo",
            "segura": False,
            "nota": "hallazgo del grafo documental: no se modifica automáticamente",
        },
    }


def validar_grafo(estructura: Mapping[str, Any]) -> list[dict]:
    """Devuelve hallazgos no mutables del grafo documental."""
    grafo = construir_grafo(estructura)
    hallazgos: list[dict] = []
    ids = [nodo["id"] for nodo in grafo["nodos"]]
    duplicados = [nid for nid, cantidad in Counter(ids).items() if cantidad > 1]
    for nid in sorted(duplicados):
        hallazgos.append(
            _hallazgo("grafo_id_duplicado", "alta", f"id de nodo duplicado: {nid}", id=nid)
        )
    # Citas con id explícito repetido (aunque se hayan fusionado en el mapa).
    citas_vistas: Counter[str] = Counter()
    for cita in estructura.get("citas") or []:
        if isinstance(cita, Mapping):
            cid = str(cita.get("id") or "").strip()
            if cid:
                citas_vistas[cid] += 1
    for cid, cantidad in sorted(citas_vistas.items()):
        if cantidad > 1:
            hallazgos.append(
                _hallazgo(
                    "grafo_cita_id_duplicado",
                    "alta",
                    f"id de cita duplicado: {cid} ({cantidad})",
                    cita_id=cid,
                )
            )
    for arista in grafo["aristas"]:
        if arista.get("tipo") == "referencia_colgante":
            hallazgos.append(
                _hallazgo(
                    "grafo_referencia_colgante",
                    "media",
                    f"cita {arista['destino']} apunta a un alcance "
                    f"inexistente: {arista.get('problema', '')}",
                    origen=arista["origen"],
                    destino=arista["destino"],
                )
            )
    # Ciclos en aristas de contención (padre->hijo).
    adyacencia: dict[str, set[str]] = {}
    for arista in grafo["aristas"]:
        if arista.get("tipo") == "contiene":
            adyacencia.setdefault(arista["origen"], set()).add(arista["destino"])
    visitados: set[str] = set()
    pila: list[str] = []
    en_pila: set[str] = set()

    def visitar(nid: str) -> None:
        visitados.add(nid)
        pila.append(nid)
        en_pila.add(nid)
        for destino in adyacencia.get(nid, set()):
            if destino in en_pila:
                ciclo = pila[pila.index(destino):] + [destino]
                hallazgos.append(
                    _hallazgo(
                        "grafo_ciclo",
                        "alta",
                        "ciclo de contención: " + " -> ".join(ciclo),
                        ciclo=ciclo,
                    )
                )
            elif destino not in visitados:
                visitar(destino)
        pila.pop()
        en_pila.discard(nid)

    for nid in list(adyacencia):
        if nid not in visitados:
            visitar(nid)
    return hallazgos
