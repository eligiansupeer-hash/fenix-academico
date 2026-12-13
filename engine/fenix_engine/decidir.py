"""Fusión neuro-simbólica: dos decodificadores, abstención y evidencia.

§10.1 dice que ningún decodificador manda solo. El **simbólico** (reglas del
parser) y el **conexionista** (``senales.py`` + ``ensemble.py``) se comparan
línea por línea y la decisión se toma con una tabla explícita:

======================  ==========================  ==============================
simbólico               conexionista                decisión
======================  ==========================  ==============================
coincide                coincide                    ``aceptar`` (coincide)
difiere                 margen y score altos        ``aceptar`` el conexionista
difiere                 margen bajo                 ``revision_humana``
sin evidencia           sin evidencia               ``formato_desconocido``
======================  ==========================  ==============================

La abstención no es un fallo: es el sistema negándose a adivinar. ``revision_humana``
nunca puede salir ``ok``; el gate y la humana deciden. Si un solo decodificador
tiene evidencia, tampoco alcanza para aceptar: se marca ``revision_humana`` con
la evidencia del que habló. Todo es determinista y serializable.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .ensemble import UMBRAL_MARGEN, UMBRAL_SCORE

__all__ = [
    "UMBRALES_POR_DEFECTO",
    "decidir",
]

UMBRALES_POR_DEFECTO: dict[str, float] = {"margen": UMBRAL_MARGEN, "score": UMBRAL_SCORE}

# Campos que se copian de un voto a la evidencia, si están presentes.
_CAMPOS_VOTO = ("clase", "score", "margen", "votos", "abstener")


def _numero(valor: object) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = float(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return numero if math.isfinite(numero) else None


def _indice(valor: object) -> int | None:
    """Índice entero declarado en una línea o voto (``None`` si no hay)."""
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor


def _mapas(votos: Iterable[Mapping[str, Any]] | None) -> tuple[dict[int, dict], dict[int, dict]]:
    """Indexa los votos por ``indice`` declarado y por posición, por separado."""
    por_indice: dict[int, dict] = {}
    por_posicion: dict[int, dict] = {}
    for posicion, voto in enumerate(votos or ()):
        if not isinstance(voto, Mapping):
            raise ValueError(f"voto #{posicion} no es un objeto JSON")
        datos = dict(voto)
        por_posicion[posicion] = datos
        indice = _indice(datos.get("indice"))
        if indice is None:
            continue
        if indice in por_indice:
            raise ValueError(f"índice duplicado en los votos: {indice}")
        por_indice[indice] = datos
    return por_indice, por_posicion


def _buscar(
    por_indice: Mapping[int, dict],
    por_posicion: Mapping[int, dict],
    clave: int,
    posicion: int,
) -> dict | None:
    voto = por_indice.get(clave)
    if voto is None:
        voto = por_posicion.get(posicion)
    return voto


def _resumen(voto: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if voto is None:
        return None
    return {campo: voto[campo] for campo in _CAMPOS_VOTO if campo in voto}


def _score(voto: Mapping[str, Any] | None) -> float | None:
    return _numero(voto.get("score")) if voto is not None else None


def decidir(
    lineas: Sequence[Mapping[str, Any]],
    votes_simbolico: Iterable[Mapping[str, Any]] | None,
    votes_conexionista: Iterable[Mapping[str, Any]] | None,
    umbrales: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Aplica la tabla de §10.1 y devuelve una decisión por línea.

    Cada voto es un objeto con al menos ``clase``; si trae ``indice`` se alinea
    por índice y, si no, por posición. El conexionista puede traer ``score``,
    ``margen`` y ``abstener`` (la salida de :func:`ensemble.confianza`).

    La salida, por línea, es ``{indice, clase, origen, confianza, evidencia}``:
    ``origen`` es ``coincide``, ``conexionista``, ``revision_humana`` o
    ``formato_desconocido``; ``confianza`` es un float en ``[0, 1]``; la
    evidencia guarda el resumen de ambos decodificadores y el motivo. En
    ``revision_humana``, ``clase`` es el candidato propuesto para la humana, no
    una decisión tomada.
    """
    limites = dict(UMBRALES_POR_DEFECTO)
    if umbrales:
        limites.update(umbrales)
    umbral_margen = _numero(limites.get("margen"))
    umbral_score = _numero(limites.get("score"))
    if umbral_margen is None or umbral_score is None:
        raise ValueError("umbrales debe declarar 'margen' y 'score' numéricos")

    sim_por_indice, sim_por_posicion = _mapas(votes_simbolico)
    con_por_indice, con_por_posicion = _mapas(votes_conexionista)

    salida: list[dict[str, Any]] = []
    for posicion, linea in enumerate(lineas):
        if not isinstance(linea, Mapping):
            raise ValueError(f"línea #{posicion} no es un objeto JSON")
        clave = _indice(linea.get("indice"))
        if clave is None:
            clave = posicion
        sim = _buscar(sim_por_indice, sim_por_posicion, clave, posicion)
        con = _buscar(con_por_indice, con_por_posicion, clave, posicion)

        clase_sim = sim.get("clase") if sim else None
        clase_con = con.get("clase") if con else None
        score_sim = _score(sim)
        score_con = _score(con)
        margen_con = _numero(con.get("margen")) if con else None
        abstiene_con = bool(con.get("abstener", False)) if con else False
        confiable_con = (
            clase_con is not None
            and not abstiene_con
            and margen_con is not None
            and margen_con >= umbral_margen
            and score_con is not None
            and score_con >= umbral_score
        )

        if clase_sim is None and clase_con is None:
            origen, clase, motivo = "formato_desconocido", None, "sin_evidencia"
            confianza = 0.0
        elif clase_sim is None:
            origen, clase, motivo = "revision_humana", clase_con, "solo_conexionista"
            confianza = score_con or 0.0
        elif clase_con is None:
            origen, clase, motivo = "revision_humana", clase_sim, "solo_simbolico"
            confianza = score_sim or 0.0
        elif clase_sim == clase_con:
            origen, clase, motivo = "coincide", clase_sim, "ambos_coinciden"
            confianza = score_con if score_con is not None else score_sim or 1.0
        elif confiable_con:
            origen, clase, motivo = "conexionista", clase_con, "conexionista_con_margen"
            confianza = score_con or 0.0
        else:
            origen, clase, motivo = "revision_humana", clase_con, "margen_insuficiente"
            confianza = score_con if score_con is not None else score_sim or 0.0

        salida.append(
            {
                "indice": clave,
                "clase": clase,
                "origen": origen,
                "confianza": round(confianza, 4),
                "evidencia": {
                    "motivo": motivo,
                    "simbolico": _resumen(sim),
                    "conexionista": _resumen(con),
                },
            }
        )
    return salida
