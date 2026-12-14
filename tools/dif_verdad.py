#!/usr/bin/env python3
"""Compara dos plantillas de verdad y revisa su integridad.

Uso:
    python tools/dif_verdad.py <antes.json> <despues.json> [--json]

Informa, con rutas completas (`B1 · U1 · P2`):
  - nodos agregados, borrados y cambiados (tipo/título);
  - citas agregadas, borradas y cambiadas (categoría/pertenencia);
  - problemas de integridad: ids duplicados o vacíos, padres/`pertenece_a`
    inexistentes, ciclos.

Código de salida: 0 si no hay problemas de integridad; 1 si los hay.
Las diferencias son informativas: un borrado es una decisión humana, no un
error; un padre inexistente sí lo es.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path


def cargar(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def rutas(verdad: dict) -> tuple[dict[str, str], list[dict]]:
    """Devuelve `id → ruta` y la lista plana de nodos con su ruta."""
    mapa: dict[str, str] = {}
    planos: list[dict] = []

    def recorrer(nodos: list, prefijo: str, letra: str) -> None:
        for posicion, nodo in enumerate(nodos or [], 1):
            if not isinstance(nodo, dict):
                continue
            etiqueta = f"{letra}{posicion}"
            ruta = f"{prefijo} · {etiqueta}" if prefijo else etiqueta
            ident = str(nodo.get("id") or "")
            if ident:
                mapa[ident] = ruta
            planos.append({"id": ident, "ruta": ruta, "nodo": nodo})
            recorrer(nodo.get("hijos") or [], ruta, "N")

    recorrer(verdad.get("nodos") or [], "", "N")
    return mapa, planos


def citas(verdad: dict, mapa: dict[str, str]) -> list[tuple[str, str, tuple[str, ...], str]]:
    """Citas canónicas: (texto normalizado, categoría, pertenencias con ruta, ruta de la cita)."""
    salida = []

    def agregar(cita: dict, ruta: str) -> None:
        if not isinstance(cita, dict):
            return
        texto = " ".join(str(cita.get("texto") or "").split()).lower()
        categoria = str(cita.get("categoria") or "").lower()
        referencias = tuple(
            sorted(mapa.get(str(ref), str(ref)) for ref in (cita.get("pertenece_a") or []))
        )
        salida.append((texto, categoria, referencias, ruta))

    def recorrer(nodos: list, prefijo: str, letra: str) -> None:
        for posicion, nodo in enumerate(nodos or [], 1):
            if not isinstance(nodo, dict):
                continue
            ruta = f"{prefijo} · {letra}{posicion}" if prefijo else f"{letra}{posicion}"
            for cita in nodo.get("citas") or []:
                agregar(cita, ruta)
            recorrer(nodo.get("hijos") or [], ruta, "N")

    recorrer(verdad.get("nodos") or [], "", "N")
    for cita in verdad.get("citas_generales") or []:
        agregar(cita, "general")
    return salida


def integridad(verdad: dict) -> list[str]:
    problemas: list[str] = []
    ids: list[str] = []
    padres: set[str] = set()
    hijos: set[str] = set()

    def recorrer(nodos: list, ruta: str, ancestros: frozenset[str]) -> None:
        for posicion, nodo in enumerate(nodos or [], 1):
            if not isinstance(nodo, dict):
                problemas.append(f"{ruta}: nodo que no es objeto")
                continue
            propio = str(nodo.get("id") or "")
            actual = f"{ruta} · N{posicion}" if ruta else f"N{posicion}"
            if not propio:
                problemas.append(f"{actual}: nodo sin id")
            else:
                ids.append(propio)
                if propio in ancestros:
                    problemas.append(f"{actual}: id {propio} repetido en su propia rama")
            if not str(nodo.get("tipo") or "").strip():
                problemas.append(f"{actual}: nodo sin tipo")
            if not str(nodo.get("titulo") or "").strip():
                problemas.append(f"{actual}: nodo sin título")
            for cita in nodo.get("citas") or []:
                if not isinstance(cita, dict):
                    problemas.append(f"{actual}: cita que no es objeto")
                    continue
                if not str(cita.get("texto") or "").strip():
                    problemas.append(f"{actual}: cita sin texto")
                for referencia in cita.get("pertenece_a") or []:
                    hijos.add(str(referencia))
            recorrer(nodo.get("hijos") or [], actual, ancestros | {propio})

    recorrer(verdad.get("nodos") or [], "", frozenset())
    repetidos = [ident for ident, veces in Counter(ids).items() if veces > 1]
    for ident in repetidos:
        problemas.append(f"id duplicado en la plantilla: {ident}")
    padres = set(ids)
    for referencia in sorted(hijos - padres):
        problemas.append(f"cita apunta a un nodo inexistente: {referencia}")
    return problemas


def comparar(antes: dict, despues: dict) -> dict:
    mapa_antes, planos_antes = rutas(antes)
    mapa_despues, planos_despues = rutas(despues)
    nodos_antes = {p["id"]: p for p in planos_antes if p["id"]}
    nodos_despues = {p["id"]: p for p in planos_despues if p["id"]}

    agregados, borrados, cambiados = [], [], []
    for ident, plano in nodos_despues.items():
        if ident not in nodos_antes:
            agregados.append(
                {"id": ident, "ruta": plano["ruta"], "tipo": plano["nodo"].get("tipo")}
            )
            continue
        previo = nodos_antes[ident]["nodo"]
        nuevo = plano["nodo"]
        for campo in ("tipo", "titulo"):
            if str(previo.get(campo) or "") != str(nuevo.get(campo) or ""):
                cambiados.append(
                    {
                        "id": ident,
                        "ruta": plano["ruta"],
                        "campo": campo,
                        "antes": previo.get(campo),
                        "despues": nuevo.get(campo),
                    }
                )
    for ident, plano in nodos_antes.items():
        if ident not in nodos_despues:
            borrados.append(
                {"id": ident, "ruta": plano["ruta"], "titulo": plano["nodo"].get("titulo")}
            )

    citas_antes = Counter(citas(antes, mapa_antes))
    citas_despues = Counter(citas(despues, mapa_despues))

    def resumen(diferencia: Counter) -> list[dict]:
        salida = []
        for (texto, categoria, referencias, ruta), veces in diferencia.items():
            salida.append(
                {
                    "veces": veces,
                    "ruta": ruta,
                    "categoria": categoria,
                    "pertenece_a": list(referencias),
                    "texto": texto[:140],
                }
            )
        return sorted(salida, key=lambda x: (x["ruta"], x["texto"]))

    return {
        "nodos": {
            "agregados": agregados,
            "borrados": borrados,
            "cambiados": cambiados,
            "total_antes": len(nodos_antes),
            "total_despues": len(nodos_despues),
        },
        "citas": {
            "agregadas": resumen(citas_despues - citas_antes),
            "borradas": resumen(citas_antes - citas_despues),
            "total_antes": sum(citas_antes.values()),
            "total_despues": sum(citas_despues.values()),
        },
        "integridad": {"antes": integridad(antes), "despues": integridad(despues)},
    }


def imprimir(dif: dict) -> None:
    nodos = dif["nodos"]
    print(
        f"NODOS  antes {nodos['total_antes']} · después {nodos['total_despues']}"
        f" · +{len(nodos['agregados'])} −{len(nodos['borrados'])} ~{len(nodos['cambiados'])}"
    )
    for item in nodos["agregados"]:
        print(f"  + {item['ruta']} [{item['tipo']}]")
    for item in nodos["borrados"]:
        print(f"  − {item['ruta']} [{str(item['titulo'])[:70]}]")
    for item in nodos["cambiados"]:
        antes_txt = str(item["antes"])[:50]
        despues_txt = str(item["despues"])[:50]
        print(f"  ~ {item['ruta']} {item['campo']}: «{antes_txt}» → «{despues_txt}»")

    citas = dif["citas"]
    print(
        f"\nCITAS  antes {citas['total_antes']} · después {citas['total_despues']}"
        f" · +{sum(x['veces'] for x in citas['agregadas'])}"
        f" −{sum(x['veces'] for x in citas['borradas'])}"
    )
    for item in citas["agregadas"]:
        refs = "; ".join(item["pertenece_a"])
        print(f"  + {item['ruta']} · {item['categoria']} · {refs} · {item['texto'][:80]}")
    for item in citas["borradas"]:
        refs = "; ".join(item["pertenece_a"])
        print(f"  − {item['ruta']} · {item['categoria']} · {refs} · {item['texto'][:80]}")

    for lado in ("antes", "despues"):
        problemas = dif["integridad"][lado]
        print(f"\nINTEGRIDAD {lado}: {len(problemas)} problema(s)")
        for problema in problemas[:40]:
            print(f"  ! {problema}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Diferencia e integridad de dos plantillas de verdad."
    )
    parser.add_argument("antes", type=Path)
    parser.add_argument("despues", type=Path)
    parser.add_argument("--json", action="store_true", help="imprime el resultado completo en JSON")
    args = parser.parse_args(argv)

    for ruta in (args.antes, args.despues):
        if not ruta.is_file():
            print(f"[error] no existe: {ruta}", file=sys.stderr)
            return 2

    dif = comparar(cargar(args.antes), cargar(args.despues))
    if args.json:
        print(json.dumps(dif, ensure_ascii=False, indent=2))
    else:
        imprimir(dif)
    return 1 if (dif["integridad"]["antes"] or dif["integridad"]["despues"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
