#!/usr/bin/env python3
"""Mide el parser contra las plantillas humanas a nivel ocurrencia.

El comparador del motor alinea por tipo y filtra citas referenciadas; para
calibrar hace falta ver cada ocurrencia: coincide entera, coincide solo en
parte (posible falso verde) o no coincide. También marca sospechosos aunque no
haya plantilla (títulos vacíos, citas fusionadas, años de más).

Uso:
    python tools/evaluar_parser.py [--home DIR] [--json] [--sospechosos]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.verdad import cargar  # noqa: E402
from fenix_engine.verdad import normalizar as normalizar_verdad  # noqa: E402

TIPOS_NODO = ("parte", "unidad", "punto", "subpunto", "nodo", "contenido")
_VINETA = re.compile(r"^[\s\-–—•●○◦*▪▫·\u200b\ufeff]+")
_ANIO = re.compile(r"\b(?:18|19|20)\d{2}\b")


def norm(texto: object) -> str:
    """Minúsculas, sin acentos ni puntuación; conserva palabras y números."""
    limpio = unicodedata.normalize("NFKD", str(texto or ""))
    limpio = "".join(c for c in limpio if not unicodedata.combining(c))
    limpio = _VINETA.sub("", limpio.lower())
    limpio = re.sub(r"[^a-z0-9]+", " ", limpio)
    return " ".join(limpio.split())


_ROTULO_NODO = re.compile(
    r"^(?:parte|unidad(?:\s+tematic[ao])?|modulo|bolilla|eje(?:\s+tematic[ao])?"
    r"|bloque(?:\s+tematico)?|capitulo|guia)\s+(?:[ivxlcdm]+|\d+)\s*:?\s*"
)


def normalizar_marcadores(texto: object) -> str:
    """Normaliza como la plantilla y quita rótulos de nivel al inicio.

    Es una métrica **diagnóstica**: compara títulos que significan lo mismo
    aunque una fuente diga «UNIDAD TEMÁTICA I: …» y la otra «…» o cambien la
    puntuación de la numeración. No reemplaza la coincidencia literal.
    """
    limpio = normalizar_verdad(str(texto or ""))
    limpio = re.sub(r"\s+", " ", limpio).strip()
    return _ROTULO_NODO.sub("", limpio).strip()


def similitud(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _contencion(a: str, b: str) -> bool:
    """``a`` está contenido en ``b`` (fragmento) o al revés (fusión)."""
    if len(a) < 20 or len(b) < 20:
        return False
    return f" {a} " in f" {b} " or f" {b} " in f" {a} "


def _tipo_efectivo(tipo: object) -> str:
    valor = str(tipo or "").strip().lower()
    alias = {
        "bloque temático": "bloque",
        "bloque tematico": "bloque",
        "núcleo": "nucleo",
        "guía": "guia",
        "capítulo": "capitulo",
        "sección": "seccion",
    }
    valor = alias.get(valor, valor)
    for base in TIPOS_NODO:
        if valor == base or valor.startswith(base):
            return base
    return valor


def citas_plantilla(verdad: dict) -> list[dict]:
    salida: list[dict] = []

    def recorrer(nodos: list, ruta: str = "") -> None:
        for indice, nodo in enumerate(nodos or [], 1):
            propia = f"{ruta}/{nodo.get('tipo') or '?'}{indice}"
            for cita in nodo.get("citas") or []:
                salida.append(
                    {
                        "texto": cita.get("texto") or "",
                        "categoria": cita.get("categoria") or "",
                        "ruta": propia,
                        "padre": nodo.get("id"),
                    }
                )
            recorrer(nodo.get("hijos") or [], propia)

    recorrer(verdad.get("nodos") or [])
    for cita in verdad.get("citas_generales") or []:
        salida.append(
            {
                "texto": cita.get("texto") or "",
                "categoria": cita.get("categoria") or "",
                "ruta": "general",
                "padre": None,
            }
        )
    return salida


def nodos_plantilla(verdad: dict) -> list[dict]:
    salida: list[dict] = []

    def recorrer_raiz(nodos: list, ruta: str = "") -> None:
        for indice, nodo in enumerate(nodos or [], 1):
            propia = f"{ruta}/{nodo.get('tipo') or '?'}{indice}"
            titulo = nodo.get("titulo") or ""
            salida.append(
                {
                    "tipo": _tipo_efectivo(nodo.get("tipo")),
                    "titulo": titulo,
                    "ruta": propia,
                    "id": nodo.get("id"),
                    "padre_titulo": "",
                    "padre_tipo": "",
                }
            )
            def hijos(lista: list, ruta_padre: str, titulo_padre: str, tipo_padre: str) -> None:
                for j, h in enumerate(lista or [], 1):
                    ruta_h = f"{ruta_padre}/{h.get('tipo') or '?'}{j}"
                    t_h = h.get("titulo") or ""
                    salida.append(
                        {
                            "tipo": _tipo_efectivo(h.get("tipo")),
                            "titulo": t_h,
                            "ruta": ruta_h,
                            "id": h.get("id"),
                            "padre_titulo": titulo_padre,
                            "padre_tipo": tipo_padre,
                        }
                    )
                    hijos(h.get("hijos") or [], ruta_h, t_h, _tipo_efectivo(h.get("tipo")))
            hijos(nodo.get("hijos") or [], propia, titulo, _tipo_efectivo(nodo.get("tipo")))
    recorrer_raiz(verdad.get("nodos") or [])
    return salida


def nodos_parser(parsed: dict) -> list[dict]:
    salida: list[dict] = []
    for unidad in parsed.get("unidades") or []:
        tipo = unidad.get("tipo_contenedor") or "unidad"
        if tipo != "unidad" and unidad.get("puntos"):
            tipo = "unidad"
        etiqueta = unidad.get("etiqueta") or ""
        titulo = unidad.get("titulo") or ""
        titulo_unidad = f"{etiqueta} {titulo}".strip()
        salida.append(
            {
                "tipo": _tipo_efectivo(tipo),
                "titulo": titulo_unidad,
                "ruta": str(unidad.get("numero") or ""),
                "padre_titulo": "",
                "padre_tipo": "",
            }
        )
        for punto in unidad.get("puntos") or []:
            ptitulo = punto.get("titulo") or ""
            salida.append(
                {
                    "tipo": "punto",
                    "titulo": ptitulo,
                    "ruta": str(punto.get("codigo") or ""),
                    "padre_titulo": titulo_unidad,
                    "padre_tipo": _tipo_efectivo(tipo),
                }
            )
            for sub in punto.get("subpuntos") or []:
                salida.append(
                    {
                        "tipo": "subpunto",
                        "titulo": sub.get("titulo") or "",
                        "ruta": str(sub.get("codigo") or ""),
                        "padre_titulo": ptitulo,
                        "padre_tipo": "punto",
                    }
                )
    return salida


def citas_parser(parsed: dict) -> list[dict]:
    salida: list[dict] = []
    for cita in parsed.get("citas") or []:
        salida.append(
            {
                "texto": cita.get("cruda") or cita.get("titulo") or "",
                "categoria": cita.get("categoria") or "",
                "ruta": str(cita.get("alcance_nodo") or cita.get("alcance_mapeo") or ""),
                "pagina": cita.get("pagina"),
            }
        )
    return salida


def emparejar(
    esperados: list[dict],
    obtenidos: list[dict],
    campo: str = "texto",
    por_tipo: bool = False,
    normalizador=None,
) -> dict:
    """Empareja por texto normalizado y mide coincidencia entera/parcial."""
    normalizar = normalizador or norm
    libres = list(range(len(obtenidos)))
    exactos: list[tuple[int, int]] = []
    parciales: list[tuple[int, int]] = []

    def compatible(indice: int, j: int) -> bool:
        return not por_tipo or esperados[indice].get("tipo") == obtenidos[j].get("tipo")

    for indice, esperado in enumerate(esperados):
        clave = normalizar(esperado[campo])
        candidato = next(
            (
                j
                for j in libres
                if compatible(indice, j)
                and normalizar(obtenidos[j][campo]) == clave
            ),
            None,
        )
        if candidato is None:
            for j in libres:
                if not compatible(indice, j):
                    continue
                otro = normalizar(obtenidos[j][campo])
                if _contencion(clave, otro) or similitud(clave, otro) >= 0.93:
                    candidato = j
                    parciales.append((indice, j))
                    break
            else:
                continue
        else:
            exactos.append((indice, candidato))
        libres.remove(candidato)
    usados = {x[0] for x in exactos + parciales}
    faltan = [esperados[i] for i in range(len(esperados)) if i not in usados]
    sobran = [obtenidos[j] for j in libres]
    return {
        "exactos": exactos,
        "parciales": parciales,
        "faltan": faltan,
        "sobran": sobran,
        "esperados": esperados,
        "obtenidos": obtenidos,
    }


def _metricas_emparejamiento(resultado: dict, por_tipo: bool = False) -> dict:
    """Precisión, recall y F1 sobre lo emparejado (exacto o parcial)."""
    total_esp = len(resultado["esperados"])
    total_obs = len(resultado["obtenidos"])
    tp = len(resultado["exactos"]) + len(resultado["parciales"])
    precision = tp / total_obs if total_obs else 0.0
    recall = tp / total_esp if total_esp else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    exactos = len(resultado["exactos"])
    precision_exacta = exactos / total_obs if total_obs else 0.0
    recall_exacta = exactos / total_esp if total_esp else 0.0
    f1_exacta = (
        2 * precision_exacta * recall_exacta / (precision_exacta + recall_exacta)
        if precision_exacta + recall_exacta
        else 0.0
    )
    return {
        "plantilla": total_esp,
        "parser": total_obs,
        "coinciden": tp,
        "exactos": exactos,
        "parciales": len(resultado["parciales"]),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "precision_exacta": round(precision_exacta, 4),
        "recall_exacta": round(recall_exacta, 4),
        "f1_exacta": round(f1_exacta, 4),
    }


def _jerarquia(esperados: list[dict], obtenidos: list[dict], parejas, norm_fn) -> dict:
    """Acierto de padre (mismo título normalizado) en los nodos emparejados."""
    total = 0
    coincide = 0
    distinta = 0
    for i, j in parejas:
        esp_padre = str(esperados[i].get("padre_titulo") or "")
        obs_padre = str(obtenidos[j].get("padre_titulo") or "")
        if not esp_padre and not obs_padre:
            continue
        total += 1
        if norm_fn(esp_padre) == norm_fn(obs_padre):
            coincide += 1
        else:
            distinta += 1
    return {"comparables": total, "coincide": coincide, "distinta": distinta}


def sospechosos(parsed: dict) -> list[dict]:
    """Items que parecen verdes pero son frágiles, sin necesitar plantilla."""
    alertas: list[dict] = []
    for unidad in parsed.get("unidades") or []:
        titulo = (unidad.get("titulo") or "").strip()
        if len(titulo) < 3:
            alertas.append(
                {
                    "tipo": "unidad",
                    "ruta": unidad.get("numero"),
                    "motivo": "título vacío o mínimo",
                    "texto": titulo,
                }
            )
        if _ANIO.search(titulo) and len(titulo.split()) > 12:
            alertas.append(
                {
                    "tipo": "unidad",
                    "ruta": unidad.get("numero"),
                    "motivo": "título largo con año",
                    "texto": titulo[:120],
                }
            )
        for punto in unidad.get("puntos") or []:
            ptitulo = (punto.get("titulo") or "").strip()
            if len(ptitulo) < 3:
                alertas.append(
                    {
                        "tipo": "punto",
                        "ruta": punto.get("codigo"),
                        "motivo": "título vacío o mínimo",
                        "texto": ptitulo,
                    }
                )
            if len(ptitulo.split()) > 40:
                alertas.append(
                    {
                        "tipo": "punto",
                        "ruta": punto.get("codigo"),
                        "motivo": "título con cuerpo",
                        "texto": ptitulo[:120],
                    }
                )
    for cita in parsed.get("citas") or []:
        cruda = (cita.get("cruda") or "").strip()
        anios = _ANIO.findall(cruda)
        if len(anios) > 2:
            alertas.append(
                {
                    "tipo": "cita",
                    "ruta": cita.get("alcance_nodo"),
                    "motivo": "cita con varios años (posible fusión)",
                    "texto": cruda[:140],
                }
            )
        if len(cruda) > 900:
            alertas.append(
                {
                    "tipo": "cita",
                    "ruta": cita.get("alcance_nodo"),
                    "motivo": "cita muy larga (posible fusión)",
                    "texto": cruda[:140],
                }
            )
        if len(cruda) < 15:
            alertas.append(
                {
                    "tipo": "cita",
                    "ruta": cita.get("alcance_nodo"),
                    "motivo": "cita mínima",
                    "texto": cruda,
                }
            )
    return alertas


def evaluar(home: Path, incluir_sospechosos: bool = False) -> dict:
    filas: list[dict] = []
    for ruta in sorted((home / "proyectos").glob("*/verdad/verdad.json")):
        proyecto = ruta.parent.parent.name
        try:
            verdad = cargar(ruta)
        except Exception as exc:  # noqa: BLE001
            filas.append({"proyecto": proyecto, "error": str(exc)})
            continue
        parsed_ruta = ruta.parent.parent / "work" / "parsed.json"
        if not parsed_ruta.is_file():
            filas.append({"proyecto": proyecto, "error": "sin work/parsed.json"})
            continue
        inicio = time.perf_counter()
        parsed = json.loads(parsed_ruta.read_text(encoding="utf-8"))
        plantilla_nodos = nodos_plantilla(verdad)
        parser_nodos = nodos_parser(parsed)
        plantilla_citas = citas_plantilla(verdad)
        parser_citas = citas_parser(parsed)
        citas = emparejar(plantilla_citas, parser_citas)
        citas_norm = emparejar(plantilla_citas, parser_citas, normalizador=normalizar_marcadores)
        nodos = emparejar(
            plantilla_nodos,
            parser_nodos,
            campo="titulo",
            por_tipo=True,
        )
        nodos_norm = emparejar(
            plantilla_nodos,
            parser_nodos,
            campo="titulo",
            por_tipo=True,
            normalizador=normalizar_marcadores,
        )
        ficha_citas = _metricas_emparejamiento(citas)
        ficha_citas.update(
            {
                "enteras": len(citas["exactos"]),
                "exacto_normalizado": len(citas_norm["exactos"]),
                "faltan": len(citas["faltan"]),
                "sobran": len(citas["sobran"]),
                "ejemplos_faltan": [x["texto"][:180] for x in citas["faltan"][:8]],
                "ejemplos_parciales": [
                    {
                        "plantilla": citas["esperados"][i]["texto"][:150],
                        "parser": citas["obtenidos"][j]["texto"][:150],
                    }
                    for i, j in citas["parciales"][:8]
                ],
                "ejemplos_sobran": [x["texto"][:180] for x in citas["sobran"][:5]],
            }
        )
        # Se conservan los campos históricos y se agregan los nuevos.
        ficha_citas.setdefault("plantilla", len(plantilla_citas))
        ficha_nodos = _metricas_emparejamiento(nodos)
        ficha_nodos.update(
            {
                "plantilla": len(plantilla_nodos),
                "parser": len(parser_nodos),
                "enteros": len(nodos["exactos"]),
                "exacto_normalizado": len(nodos_norm["exactos"]),
                "faltan": len(nodos["faltan"]),
                "sobran": len(nodos["sobran"]),
                "por_tipo": {},
                "jerarquia": _jerarquia(
                    plantilla_nodos,
                    parser_nodos,
                    nodos["exactos"] + nodos["parciales"],
                    normalizar_marcadores,
                ),
            }
        )
        fila = {
            "proyecto": proyecto,
            "parser_version": parsed.get("parser_version"),
            "calidad": (parsed.get("calidad") or {}).get("nivel"),
            "tiempo_ms": round((time.perf_counter() - inicio) * 1000, 2),
            "citas": ficha_citas,
            "nodos": ficha_nodos,
            "sospechosos": sospechosos(parsed) if incluir_sospechosos else [],
        }
        for tipo in TIPOS_NODO:
            esp = [x for x in plantilla_nodos if x["tipo"] == tipo]
            if not esp:
                continue
            obs = [x for x in parser_nodos if x["tipo"] == tipo]
            parejas = [
                (i, j)
                for i, j in nodos["exactos"] + nodos["parciales"]
                if plantilla_nodos[i]["tipo"] == tipo
            ]
            parejas_norm = [
                (i, j)
                for i, j in nodos_norm["exactos"] + nodos_norm["parciales"]
                if plantilla_nodos[i]["tipo"] == tipo
            ]
            precision = len(parejas) / len(obs) if obs else 0.0
            recall = len(parejas) / len(esp) if esp else 0.0
            f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
            precision_n = len(parejas_norm) / len(obs) if obs else 0.0
            recall_n = len(parejas_norm) / len(esp) if esp else 0.0
            f1_n = (
                2 * precision_n * recall_n / (precision_n + recall_n)
                if precision_n + recall_n
                else 0.0
            )
            fila["nodos"]["por_tipo"][tipo] = {
                "plantilla": len(esp),
                "parser": len(obs),
                "coinciden": len(parejas),
                "coinciden_normalizado": len(parejas_norm),
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "precision_normalizado": round(precision_n, 4),
                "recall_normalizado": round(recall_n, 4),
                "f1_normalizado": round(f1_n, 4),
            }
        filas.append(fila)
    validas = [fila for fila in filas if "error" not in fila]
    totales = {
        "proyectos": len(validas),
        "errores": len(filas) - len(validas),
        "nodos_plantilla": sum(f["nodos"]["plantilla"] for f in validas),
        "nodos_enteros": sum(f["nodos"]["enteros"] for f in validas),
        "nodos_exacto_normalizado": sum(
            f["nodos"]["exacto_normalizado"] for f in validas
        ),
        "nodos_coinciden": sum(
            f["nodos"]["exactos"] + f["nodos"]["parciales"] for f in validas
        ),
        "citas_plantilla": sum(f["citas"]["plantilla"] for f in validas),
        "citas_enteras": sum(f["citas"]["enteras"] for f in validas),
        "citas_exacto_normalizado": sum(
            f["citas"]["exacto_normalizado"] for f in validas
        ),
        "tiempo_ms": round(sum(f["tiempo_ms"] for f in validas), 2),
    }
    if totales["nodos_plantilla"]:
        totales["cobertura"] = round(
            totales["nodos_enteros"] / totales["nodos_plantilla"], 4
        )
        totales["cobertura_normalizada"] = round(
            totales["nodos_exacto_normalizado"] / totales["nodos_plantilla"], 4
        )
    return {"filas": filas, "totales": totales}


def imprimir(datos: dict) -> None:
    for fila in datos["filas"]:
        if "error" in fila:
            print(f"\n{fila['proyecto']}: {fila['error']}")
            continue
        c = fila["citas"]
        n = fila["nodos"]
        print(f"\n{fila['proyecto']} · parser {fila['parser_version']} · calidad {fila['calidad']}")
        print(
            f"  CITAS plantilla {c['plantilla']} · parser {c['parser']} · "
            f"enteras {c['enteras']} · parciales {c['parciales']} · "
            f"faltan {c['faltan']} · sobran {c['sobran']}"
        )
        print(
            f"  NODOS plantilla {n['plantilla']} · parser {n['parser']} · "
            f"enteros {n['enteros']} · parciales {n['parciales']} · "
            f"faltan {n['faltan']} · sobran {n['sobran']}"
        )
        for tipo, d in n["por_tipo"].items():
            print(f"    {tipo:10s} {d['coinciden']}/{d['plantilla']} (parser {d['parser']})")
        if c["ejemplos_faltan"]:
            print("   faltan:", c["ejemplos_faltan"][:2])
        if c["ejemplos_parciales"]:
            print("   parciales:", c["ejemplos_parciales"][:1])
        if c["ejemplos_sobran"]:
            print("   sobran:", c["ejemplos_sobran"][:2])
        print(
            f"  normalizado: nodos {n.get('exacto_normalizado', 0)}/{n['plantilla']} · "
            f"citas {c.get('exacto_normalizado', 0)}/{c['plantilla']} · "
            f"jerarquía {n['jerarquia']['coincide']}/{n['jerarquia']['comparables']}"
        )
        if fila["sospechosos"]:
            print(f"   sospechosos: {len(fila['sospechosos'])}")
    totales = datos.get("totales") or {}
    if totales:
        print(
            f"\nTOTAL proyectos {totales['proyectos']} · nodos literales "
            f"{totales['nodos_enteros']}/{totales['nodos_plantilla']} · "
            f"normalizados {totales['nodos_exacto_normalizado']}/"
            f"{totales['nodos_plantilla']} · citas "
            f"{totales['citas_enteras']}/{totales['citas_plantilla']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluación del parser por ocurrencia.")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--sospechosos", action="store_true")
    args = parser.parse_args(argv)
    datos = evaluar(args.home, incluir_sospechosos=args.sospechosos)
    if args.json:
        print(json.dumps(datos, ensure_ascii=False, indent=2))
    else:
        imprimir(datos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
