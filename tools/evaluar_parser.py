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
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.verdad import cargar  # noqa: E402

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

    def recorrer(nodos: list, ruta: str = "") -> None:
        for indice, nodo in enumerate(nodos or [], 1):
            propia = f"{ruta}/{nodo.get('tipo') or '?'}{indice}"
            salida.append(
                {
                    "tipo": _tipo_efectivo(nodo.get("tipo")),
                    "titulo": nodo.get("titulo") or "",
                    "ruta": propia,
                    "id": nodo.get("id"),
                }
            )
            recorrer(nodo.get("hijos") or [], propia)

    recorrer(verdad.get("nodos") or [])
    return salida


def nodos_parser(parsed: dict) -> list[dict]:
    salida: list[dict] = []
    for unidad in parsed.get("unidades") or []:
        tipo = unidad.get("tipo_contenedor") or "unidad"
        if tipo != "unidad" and unidad.get("puntos"):
            tipo = "unidad"
        etiqueta = unidad.get("etiqueta") or ""
        titulo = unidad.get("titulo") or ""
        salida.append(
            {
                "tipo": _tipo_efectivo(tipo),
                "titulo": f"{etiqueta} {titulo}".strip(),
                "ruta": str(unidad.get("numero") or ""),
            }
        )
        for punto in unidad.get("puntos") or []:
            salida.append(
                {
                    "tipo": "punto",
                    "titulo": punto.get("titulo") or "",
                    "ruta": str(punto.get("codigo") or ""),
                }
            )
            for sub in punto.get("subpuntos") or []:
                salida.append(
                    {
                        "tipo": "subpunto",
                        "titulo": sub.get("titulo") or "",
                        "ruta": str(sub.get("codigo") or ""),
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
) -> dict:
    """Empareja por texto normalizado y mide coincidencia entera/parcial."""
    libres = list(range(len(obtenidos)))
    exactos: list[tuple[int, int]] = []
    parciales: list[tuple[int, int]] = []

    def compatible(indice: int, j: int) -> bool:
        return not por_tipo or esperados[indice].get("tipo") == obtenidos[j].get("tipo")

    for indice, esperado in enumerate(esperados):
        clave = norm(esperado[campo])
        candidato = next(
            (
                j
                for j in libres
                if compatible(indice, j) and norm(obtenidos[j][campo]) == clave
            ),
            None,
        )
        if candidato is None:
            for j in libres:
                if not compatible(indice, j):
                    continue
                otro = norm(obtenidos[j][campo])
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
        parsed = json.loads(parsed_ruta.read_text(encoding="utf-8"))
        citas = emparejar(citas_plantilla(verdad), citas_parser(parsed))
        nodos = emparejar(
            nodos_plantilla(verdad),
            nodos_parser(parsed),
            campo="titulo",
            por_tipo=True,
        )
        fila = {
            "proyecto": proyecto,
            "parser_version": parsed.get("parser_version"),
            "calidad": (parsed.get("calidad") or {}).get("nivel"),
            "citas": {
                "plantilla": len(citas["esperados"]),
                "parser": len(citas["obtenidos"]),
                "enteras": len(citas["exactos"]),
                "parciales": len(citas["parciales"]),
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
            },
            "nodos": {
                "plantilla": len(nodos["esperados"]),
                "parser": len(nodos["obtenidos"]),
                "enteros": len(nodos["exactos"]),
                "parciales": len(nodos["parciales"]),
                "faltan": len(nodos["faltan"]),
                "sobran": len(nodos["sobran"]),
                "por_tipo": {},
            },
            "sospechosos": sospechosos(parsed) if incluir_sospechosos else [],
        }
        for tipo in TIPOS_NODO:
            esp = [x for x in nodos["esperados"] if x["tipo"] == tipo]
            if not esp:
                continue
            obs = [x for x in nodos["obtenidos"] if x["tipo"] == tipo]
            parejas = [
                (i, j)
                for i, j in nodos["exactos"] + nodos["parciales"]
                if nodos["esperados"][i]["tipo"] == tipo
            ]
            fila["nodos"]["por_tipo"][tipo] = {
                "plantilla": len(esp),
                "parser": len(obs),
                "coinciden": len(parejas),
            }
        filas.append(fila)
    return {"filas": filas}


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
        if fila["sospechosos"]:
            print(f"   sospechosos: {len(fila['sospechosos'])}")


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
