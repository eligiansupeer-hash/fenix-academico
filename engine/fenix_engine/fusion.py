"""Fusión reversible y traza por línea (F8).

El parser simbólico sigue siendo el modo por defecto. Este módulo construye una
traza aditiva por línea (clase simbólica, votos del conexionista y decisión de
``decidir.decidir``) y un resultado híbrido que conserva todas las líneas:

* ``simbolico_a_votos`` convierte la traza en votos para ``decidir``.
* ``votos_conexionistas`` combina ``senales`` (reglas lineales) y ``ensemble``
  (bosque de árboles) sin inventar calibración: si el bosque se abstiene, el
  voto queda marcado ``abstener=True``.
* ``mapear_decision`` traduce las clases de ``decidir`` a las de
  ``estructurar`` (``cuerpo`` -> ``prosa``; ``revision_humana`` conserva el
  candidato y el motivo en la lista de revisión).

Nada de esto modifica ``parsed.json`` simbólico ni reemplaza el default.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from . import ensemble, senales
from .decidir import decidir
from .estructurar import CLASES as CLASES_ESTRUCTURAR
from .estructurar import estructurar
from .parse import normalizar
from .tablas import detectar_tablas

__all__ = [
    "MAPEO_CLASES",
    "clase_simbolica_de_lineas",
    "fusionar",
    "mapear_decision",
    "simbolico_a_votos",
    "votos_conexionistas",
]

# Clases de la fusión -> clases que entiende ``estructurar``.
MAPEO_CLASES: dict[str | None, str] = {
    "contenedor": "contenedor",
    "punto": "punto",
    "cita": "cita",
    "ruido": "ruido",
    "prosa": "prosa",
    "cuerpo": "prosa",
    None: "prosa",
}


def _norm_clave(texto: Any) -> str:
    """Normaliza para comparar texto de línea con títulos y citas."""
    plano = normalizar(str(texto or ""))
    return re.sub(r"[^a-z0-9]+", " ", plano).strip()


def _claves_texto(texto: Any) -> set[str]:
    bruto = str(texto or "")
    return {valor for valor in (bruto.strip(), normalizar(bruto), _norm_clave(bruto)) if valor}


def _segmentos(texto: Any) -> list[str]:
    return [s.strip() for s in str(texto or "").replace("\r", "\n").split("\n") if s.strip()]


def _registro_estructura(parsed: Mapping[str, Any]) -> dict[str, Any]:
    """Junta textos de nodos/citas/cuerpos/descartes para alinear líneas."""
    unidades: list[tuple[str, str, int | None]] = []
    puntos: list[tuple[str, str, int | None]] = []
    subpuntos: list[tuple[str, str, int | None]] = []
    citas: list[str] = []
    cuerpos: list[str] = []
    descartes: list[str] = []
    for item in parsed.get("descartado") or []:
        if isinstance(item, Mapping) and str(item.get("texto") or "").strip():
            descartes.append(str(item["texto"]))
    for cita in parsed.get("citas") or []:
        if not isinstance(cita, Mapping):
            continue
        for clave in ("cruda", "texto"):
            if str(cita.get(clave) or "").strip():
                citas.append(str(cita[clave]))
    for cita in parsed.get("citas_rechazadas") or []:
        if isinstance(cita, Mapping) and str(cita.get("cruda") or "").strip():
            descartes.append(str(cita["cruda"]))
    for unidad in parsed.get("unidades") or []:
        if not isinstance(unidad, Mapping):
            continue
        etiqueta = str(unidad.get("etiqueta") or "").strip()
        titulo = str(unidad.get("titulo") or "").strip()
        encabezado = " ".join(parte for parte in (etiqueta, titulo) if parte)
        unidades.append(
            (
                encabezado,
                " ".join(
                    parte
                    for parte in (
                        etiqueta,
                        titulo,
                        str(unidad.get("titulo_largo") or ""),
                    )
                    if parte
                ),
                unidad.get("pagina") if isinstance(unidad.get("pagina"), int) else None,
            )
        )
        if str(unidad.get("cuerpo") or "").strip():
            cuerpos.append(str(unidad["cuerpo"]))
        for punto in unidad.get("puntos") or []:
            if not isinstance(punto, Mapping):
                continue
            codigo = str(punto.get("codigo") or "").strip()
            ptitulo = str(punto.get("titulo") or "").strip()
            puntos.append(
                (
                    " ".join(p for p in (codigo, ptitulo) if p),
                    " ".join(
                        p
                        for p in (
                            codigo,
                            ptitulo,
                            str(punto.get("titulo_largo") or ""),
                        )
                        if p
                    ),
                    punto.get("pagina") if isinstance(punto.get("pagina"), int) else None,
                )
            )
            for clave in ("contenido", "cuerpo"):
                if str(punto.get(clave) or "").strip():
                    cuerpos.append(str(punto[clave]))
            for sub in punto.get("subpuntos") or []:
                if not isinstance(sub, Mapping):
                    continue
                scodigo = str(sub.get("codigo") or "").strip()
                stitulo = str(sub.get("titulo") or "").strip()
                subpuntos.append(
                    (
                        " ".join(p for p in (scodigo, stitulo) if p),
                        stitulo,
                        sub.get("pagina") if isinstance(sub.get("pagina"), int) else None,
                    )
                )
                if str(sub.get("cuerpo") or sub.get("contenido") or "").strip():
                    cuerpos.append(str(sub.get("cuerpo") or sub.get("contenido")))
    return {
        "unidades": unidades,
        "puntos": puntos,
        "subpuntos": subpuntos,
        "citas": citas,
        "cuerpos": cuerpos,
        "descartes": descartes,
    }


def _coincide_linea_con_registro(linea: Mapping[str, Any], registro: Mapping[str, Any]) -> str:
    texto = str(linea.get("texto") or "").strip()
    if not texto:
        return "prosa"
    norm = _norm_clave(texto)
    pagina = linea.get("pagina")
    for descarte in registro["descartes"]:
        nd = _norm_clave(descarte)
        if norm and nd and (
            norm == nd or (len(norm) >= 6 and contiene(norm, nd))
        ):
            return "ruido"
    for campo, clase in (
        ("unidades", "contenedor"),
        ("puntos", "punto"),
        ("subpuntos", "punto"),
    ):
        for corto, largo, pag in registro[campo]:
            n_corto = _norm_clave(corto)
            n_largo = _norm_clave(largo)
            if not n_corto and not n_largo:
                continue
            misma_pagina = pagina is None or pag is None or pagina == pag
            if misma_pagina and (norm == n_corto or norm == n_largo):
                return clase
            if clase != "contenedor" and misma_pagina and n_corto and norm.startswith(
                n_corto
            ):
                # "1.1 Tema" puede venir partido en dos líneas por el PDF.
                return clase
            if clase == "contenedor" and misma_pagina and n_corto and len(n_corto) >= 4:
                if norm.startswith(n_corto) or norm == n_largo:
                    return clase
    for cruda in registro["citas"]:
        ncruda = _norm_clave(cruda)
        if len(norm) >= 6 and (norm in ncruda or ncruda in norm):
            return "cita"
    for cuerpo in registro["cuerpos"]:
        ncuerpo = _norm_clave(cuerpo)
        if len(norm) >= 6 and norm in ncuerpo:
            return "prosa"
    return "prosa"


def contiene(texto: str, fragmento: str) -> bool:
    """Contención normalizada con límite de palabras cuando hace falta."""
    if not fragmento:
        return False
    if fragmento in texto:
        return True
    return f" {fragmento} " in f" {texto} "


def clase_simbolica_de_lineas(
    parsed: Mapping[str, Any], lineas: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Traza por línea alineando ``lineas.json`` con la salida simbólica.

    Devuelve una lista en el mismo orden de ``lineas``. Cada fila tiene
    ``indice``, ``pagina``, ``texto``, ``clase`` y ``origen='simbolico'``.
    """
    registro = _registro_estructura(parsed)
    descartado_por_indice: dict[int, str] = {}
    for item in parsed.get("descartado") or []:
        if isinstance(item, Mapping) and isinstance(item.get("indice"), int):
            descartado_por_indice[int(item["indice"])] = str(item.get("texto") or "")
    salida: list[dict[str, Any]] = []
    for posicion, linea in enumerate(lineas):
        if not isinstance(linea, Mapping):
            raise TypeError("cada línea debe ser un mapping")
        indice = linea.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        texto = str(linea.get("texto") or "")
        clase = _coincide_linea_con_registro(linea, registro)
        # El descarte explícito del parser manda si coincide texto e índice.
        if indice in descartado_por_indice:
            coincidencia = _claves_texto(descartado_por_indice[indice])
            if _claves_texto(texto) & coincidencia:
                clase = "ruido"
        salida.append(
            {
                "indice": indice,
                "pagina": linea.get("pagina"),
                "texto": texto,
                "clase": clase,
                "origen": "simbolico",
            }
        )
    return salida


def simbolico_a_votos(traza: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Votos del decodificador simbólico (puro, sin scores inventados)."""
    votos: list[dict[str, Any]] = []
    for fila in traza:
        if not isinstance(fila, Mapping):
            continue
        clase = str(fila.get("clase") or "prosa").strip().lower()
        if clase == "cuerpo":
            clase = "prosa"
        voto: dict[str, Any] = {"indice": fila.get("indice"), "clase": clase}
        if fila.get("evidencia") is not None:
            voto["evidencia"] = fila["evidencia"]
        votos.append(voto)
    return votos


def _clase_conexionista(clase: Any) -> str | None:
    if clase is None:
        return None
    valor = str(clase).strip().lower()
    if valor == "cuerpo":
        return "prosa"
    return valor or None


def votos_conexionistas(
    lineas: Sequence[Mapping[str, Any]],
    pesos: Mapping[str, Any] | None = None,
    bosque: Any | None = None,
) -> list[dict[str, Any]]:
    """Combina ``senales.clasificar`` y el bosque (``ensemble``) por línea.

    El bosque decide si tiene margen; si se abstiene, el voto conserva la clase
    de ``senales`` (o ``prosa``) y queda ``abstener=True`` para que ``decidir``
    nunca lo acepte como certeza.
    """
    lineas_lista = [dict(linea) for linea in lineas]
    pesos_datos = pesos if pesos is not None else senales.cargar_pesos()
    bosque_obj = bosque if bosque is not None else ensemble.cargar_bosque()
    lineales = senales.clasificar(lineas_lista, pesos_datos)
    contextos = senales.contexto_de_lineas(lineas_lista)
    votos: list[dict[str, Any]] = []
    for posicion, linea in enumerate(lineas_lista):
        indice = linea.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        lineal = lineales[posicion] if posicion < len(lineales) else {}
        valores = senales.features(linea, contextos[posicion])
        votos_bosque = bosque_obj.votar(valores)
        resultado = ensemble.confianza(votos_bosque)
        clase_bosque = _clase_conexionista(resultado.get("clase"))
        clase_lineal = _clase_conexionista(lineal.get("clase"))
        abstener = bool(resultado.get("abstener", True)) or clase_bosque is None
        clase = clase_bosque if not abstener else (clase_lineal or "prosa")
        voto: dict[str, Any] = {
            "indice": indice,
            "clase": clase,
            "score": resultado.get("score", 0.0) if not abstener else max(
                float(lineal.get("score") or 0.0), float(resultado.get("score") or 0.0)
            ),
            "margen": resultado.get("margen", 0.0),
            "abstener": abstener,
            "bosque": {
                "clase": clase_bosque,
                "score": resultado.get("score", 0.0),
                "margen": resultado.get("margen", 0.0),
                "abstener": abstener,
            },
            "senales": {
                "clase": clase_lineal,
                "score": lineal.get("score", 0.0),
                "margen": lineal.get("margen", 0.0),
            },
        }
        votos.append(voto)
    return votos


def mapear_decision(decision: Mapping[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Devuelve ``(clase_estructurar, revision|None)`` sin descartar nada.

    ``revision_humana`` conserva el candidato como clase para ``estructurar``
    (o ``prosa`` si no hay candidato) y devuelve la entrada para el bloque de
    revisión. ``formato_desconocido`` va a ``prosa`` y también queda listado.
    """
    origen = str(decision.get("origen") or "")
    clase = decision.get("clase")
    if origen == "revision_humana":
        mapeada = MAPEO_CLASES.get(_clase_conexionista(clase), "prosa")
        revision = {
            "indice": decision.get("indice"),
            "clase_candidata": clase,
            "clase_estructurar": mapeada,
            "origen": origen,
            "confianza": decision.get("confianza", 0.0),
            "motivo": (decision.get("evidencia") or {}).get("motivo", ""),
            "evidencia": decision.get("evidencia") or {},
        }
        return mapeada, revision
    if origen == "formato_desconocido":
        revision = {
            "indice": decision.get("indice"),
            "clase_candidata": None,
            "clase_estructurar": "prosa",
            "origen": origen,
            "confianza": decision.get("confianza", 0.0),
            "motivo": (decision.get("evidencia") or {}).get("motivo", "sin_evidencia"),
            "evidencia": decision.get("evidencia") or {},
        }
        return "prosa", revision
    mapeada = MAPEO_CLASES.get(_clase_conexionista(clase), "prosa")
    if mapeada not in CLASES_ESTRUCTURAR:
        mapeada = "prosa"
    return mapeada, None


def _lineas_perdidas(
    lineas: Sequence[Mapping[str, Any]], estructura: Mapping[str, Any]
) -> int:
    def textos(valor: Any) -> list[str]:
        if isinstance(valor, str):
            return [valor]
        if isinstance(valor, Mapping):
            salida: list[str] = []
            for item in valor.values():
                salida.extend(textos(item))
            return salida
        if isinstance(valor, (list, tuple)):
            salida = []
            for item in valor:
                salida.extend(textos(item))
            return salida
        return []

    salida = set(_norm_clave(" ".join(textos(estructura))).split())
    perdidas = 0
    for linea in lineas:
        palabras = _norm_clave(linea.get("texto")).split()
        if palabras and not set(palabras) <= salida:
            perdidas += 1
    return perdidas

def fusionar(
    lineas: Sequence[Mapping[str, Any]],
    parsed_simbolico: Mapping[str, Any],
    *,
    pesos: Mapping[str, Any] | None = None,
    bosque: Any | None = None,
) -> dict[str, Any]:
    """Corre la fusión completa sobre líneas y un parseo simbólico previo."""
    traza = clase_simbolica_de_lineas(parsed_simbolico, lineas)
    # F10: filas de tabla/cronograma no se deciden como puntos; van a ruido con
    # motivo explícito y el texto se conserva en descartado.
    tablas = {fila["indice"]: fila for fila in detectar_tablas(lineas)}
    for fila in traza:
        if fila["indice"] in tablas:
            fila["clase"] = "ruido"
            fila["motivo"] = tablas[fila["indice"]]["motivo"]
            fila["evidencia"] = {"regla": "tabla", "seccion": "tabla"}
    votos_sim = simbolico_a_votos(traza)
    votos_con = votos_conexionistas(lineas, pesos=pesos, bosque=bosque)
    decisiones = decidir(list(lineas), votos_sim, votos_con)
    clases: list[dict[str, Any]] = []
    revisiones: list[dict[str, Any]] = []
    for decision in decisiones:
        clase, revision = mapear_decision(decision)
        if revision is not None:
            revisiones.append(revision)
        # El texto de la línea se conserva en el dict que lee estructurar.
        idx = decision.get("indice")
        fila = next(
            (
                (pos, linea)
                for pos, linea in enumerate(lineas)
                if (linea.get("indice") if isinstance(linea.get("indice"), int) else pos) == idx
            ),
            None,
        )
        datos_linea = dict(fila[1]) if fila is not None else {"indice": idx}
        datos_linea["clase"] = clase
        if idx in tablas:
            datos_linea["clase"] = "ruido"
            datos_linea["motivo"] = tablas[idx]["motivo"]
        elif revision is not None:
            datos_linea["motivo"] = revision.get("motivo") or "revision_humana"
            datos_linea["origen_fusion"] = revision.get("origen")
        clases.append(datos_linea)
    estructura = estructurar(list(clases), clases)
    return {
        "traza": traza,
        "votos_simbolico": votos_sim,
        "votos_conexionista": votos_con,
        "decisiones": decisiones,
        "revisiones": revisiones,
        "estructura": estructura,
        "perdidas": _lineas_perdidas(lineas, estructura),
    }


def lineas_de_proyecto(
    ruta: Any, parsed: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Líneas de trabajo para la fusión: ``work/lineas.json`` o extracted."""
    from pathlib import Path

    from .parse import sanear_ocr
    from .paths import leer_json

    carpeta = Path(ruta)
    rectora = (parsed or {}).get("fuente_rectora")
    archivo = carpeta / "work" / "lineas.json"
    if archivo.is_file():
        datos = leer_json(archivo)
        fuentes = datos.get("fuentes") or []
        elegida = next(
            (f for f in fuentes if rectora and f.get("id") == rectora),
            fuentes[0] if fuentes else None,
        )
        if isinstance(elegida, Mapping):
            return [dict(linea) for linea in elegida.get("lineas") or []]
    extraido = leer_json(carpeta / "work" / "extracted.json")
    fuentes = extraido.get("fuentes") or []
    fuente = next(
        (f for f in fuentes if rectora and f.get("id") == rectora),
        fuentes[0] if fuentes else None,
    )
    if not isinstance(fuente, Mapping):
        return []
    lineas: list[dict[str, Any]] = []
    for pagina in fuente.get("texto") or []:
        numero = pagina.get("pagina")
        for texto in sanear_ocr(str(pagina.get("texto") or "")):
            if not str(texto).strip():
                continue
            lineas.append(
                {
                    "texto": texto,
                    "pagina": numero,
                    "indice": len(lineas),
                    "tamano": 0.0,
                    "negrita": 0.0,
                    "sangria": 0.0,
                    "y0": 0.0,
                    "alto_pagina": 0.0,
                }
            )
    return lineas
