#!/usr/bin/env python3
"""Convierte las notas humanas en insumos estructurados para el sistema.

Las notas (``verdad.notas``) no se usan como features de los expertos. Este
script las lee sin modificar las plantillas y genera ``insights`` auditables:
clasificación genérica, destino probable, hipótesis y test/fixture sugerido,
siempre en estado pendiente de revisión humana/IA.

Uso:
    python tools/notas.py [--home DIR] [--proyecto SLUG] [--json] [--salida FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.verdad import normalizar_notas  # noqa: E402


def _plano(texto: object) -> str:
    cadena = unicodedata.normalize("NFKD", str(texto or ""))
    cadena = "".join(c for c in cadena if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", cadena)


def clasificar_nota(nota: dict) -> dict:
    """Clasificación genérica, sin nombres de cátedra ni reglas académicas fijas."""
    texto = _plano(
        " ".join(
            str(nota.get(campo) or "")
            for campo in ("que_vi", "motivo", "contenido_demandado")
        )
    )
    if re.search(r"\b(cita|citas|bibliograf|referencia|autor|editorial)\b", texto):
        tipo = "citas"
        if re.search(
            r"\b(cortad|partid|unir|union|fusion|separ|continu|pegad)\w*", texto
        ):
            problema = "segmentacion"
            destino = "parser_citas"
        else:
            problema = "contenido_citas"
            destino = "parser_citas"
        confianza = "media"
    elif re.search(
        r"\b(unidad|punto|subpunto|titulo|subtitulo|seccion|subseccion|estructura"
        r"|bloque|encabezado|pie|portada|objetivos?|fundamentos?|contenido)\b",
        texto,
    ):
        tipo = "estructura"
        problema = "jerarquia_o_limite"
        destino = "parser_estructura"
        confianza = "media"
    elif re.search(r"\b(anti|falso positivo|no es)\b", texto):
        tipo = "anti_ejemplo"
        problema = "negativo_duro"
        destino = "expertos_anti"
        confianza = "media"
    else:
        tipo = "general"
        problema = "observacion_abierta"
        destino = "revision_humana"
        confianza = "baja"
    insumo = "revision"
    test_sugerido = None
    if problema == "segmentacion":
        insumo = "test_regresion"
        test_sugerido = {
            "descripcion": "fixture de líneas para reproducir el corte/unión",
            "caso": nota.get("que_vi") or "",
            "esperado": nota.get("contenido_demandado") or "",
        }
    elif nota.get("contenido_demandado"):
        insumo = "caso_de_prueba"
        test_sugerido = {
            "descripcion": "usar contenido demandado como salida esperada",
            "caso": nota.get("que_vi") or "",
            "esperado": nota.get("contenido_demandado") or "",
        }
    return {
        "tipo": tipo,
        "problema": problema,
        "destino": destino,
        "confianza": confianza,
        "insumo": insumo,
        "test_sugerido": test_sugerido,
    }


def convertir_nota(proyecto: str, documento: str, nota: dict, indice: int) -> dict:
    nota_id = str(nota.get("id") or f"nota-{indice}")
    clasificacion = clasificar_nota(nota)
    huella = hashlib.sha256(
        json.dumps(nota, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "id": f"{proyecto}:{nota_id}",
        "documento": documento,
        "proyecto": proyecto,
        "nota_id": nota_id,
        "referencia": nota.get("referencia") or {},
        "tipo_nota": str(nota.get("tipo") or ""),
        "que_vi": nota.get("que_vi") or "",
        "motivo": nota.get("motivo") or "",
        "contenido_demandado": nota.get("contenido_demandado") or "",
        "respuesta_humana": nota.get("respuesta_humana") or "",
        "clasificacion": clasificacion,
        "estado": "pendiente_revision_humana",
        "origen": "nota_humana_convertida",
        "no_entra_a_expertos": True,
        "huella": huella,
    }


def recolectar(home: Path, proyecto: str | None = None) -> list[dict]:
    proyectos = sorted((home / "proyectos").glob("*"))
    salida: list[dict] = []
    for carpeta in proyectos:
        if proyecto and carpeta.name != proyecto and proyecto.lower() not in carpeta.name.lower():
            continue
        ruta = carpeta / "verdad" / "verdad.json"
        if not ruta.is_file():
            continue
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(datos, dict):
            continue
        notas = normalizar_notas(datos.get("notas") or [])
        documento = str(datos.get("documento") or carpeta.name)
        for indice, nota in enumerate(notas, 1):
            salida.append(convertir_nota(carpeta.name, documento, nota, indice))
    return salida


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument("--proyecto", default=None)
    parser.add_argument("--salida", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    insights = recolectar(args.home, args.proyecto)
    destino = args.salida or (args.home / "notas" / "insights.jsonl")
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8") as archivo:
        for item in insights:
            archivo.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
    resumen = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "total_notas": len(insights),
        "por_tipo": {},
        "destino": str(destino),
        "nota": "las notas crudas no se modifican ni entran a los expertos",
    }
    por_tipo: dict[str, int] = {}
    for item in insights:
        clave = item["clasificacion"]["tipo"]
        por_tipo[clave] = por_tipo.get(clave, 0) + 1
    resumen["por_tipo"] = dict(sorted(por_tipo.items()))
    if args.json:
        print(json.dumps({"resumen": resumen, "insights": insights}, ensure_ascii=False, indent=2))
    else:
        print(
            f"[notas] {len(insights)} nota(s) convertida(s) a insumos -> {destino}"
        )
        for clave, cantidad in resumen["por_tipo"].items():
            print(f"  {clave}: {cantidad}")
        print("[notas] estado: pendiente_revision_humana · no_entra_a_expertos=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
