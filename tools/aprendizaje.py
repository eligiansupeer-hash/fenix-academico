#!/usr/bin/env python3
"""Expediente de aprendizaje de una plantilla de verdad.

Uso:
    python tools/aprendizaje.py <proyecto> [--home DIR] [--json] [--imprimir]

Lee (nunca modifica) la plantilla del proyecto, su parser y el texto extraído.
Escribe en ``$FENIX_HOME/aprendizaje/``:

  - ``<proyecto>.md``: informe legible para entender los mecanismos de falla;
  - ``<proyecto>.json``: todos los datos serializables;
  - ``INDICE.md``: una fila por proyecto, actualizada al regenerar;
  - ``historial.log``: una línea por disparo.

Si no hay ``verdad.json`` ni ``borrador.json`` sale con 0 sin escribir nada.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.errores import sugerir_revision  # noqa: E402
from fenix_engine.fiscal import paginas_de_extraido, revisar  # noqa: E402
from fenix_engine.parse import PARSER_VERSION  # noqa: E402
from fenix_engine.paths import slug  # noqa: E402
from fenix_engine.verdad import (  # noqa: E402
    cargar,
    comparar_detallado,
    validar,
)

MAX_EJEMPLOS = 40
MAX_EJEMPLOS_FISCAL = 5
_ABREVIATURAS = (
    ("subpunto", "Sp"),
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


def home_base(home: str | Path | None = None) -> Path:
    if home is not None:
        return Path(home).expanduser()
    return Path(os.environ.get("FENIX_HOME") or Path.home() / ".fenix-academico")


def _normalizar(texto: Any) -> str:
    cadena = unicodedata.normalize("NFKD", str(texto or ""))
    cadena = "".join(
        caracter for caracter in cadena if not unicodedata.combining(caracter)
    )
    return " ".join(cadena.lower().split())


def _compactar(texto: Any, ancho: int = 110) -> str:
    cadena = " ".join(str(texto or "").split())
    if len(cadena) <= ancho:
        return cadena
    return cadena[: ancho - 1] + "…"


def _fecha_archivo(ruta: Path) -> str:
    try:
        return datetime.fromtimestamp(ruta.stat().st_mtime, UTC).isoformat(
            timespec="seconds"
        )
    except OSError:
        return ""


def _abreviatura(tipo: Any) -> str:
    normal = _normalizar(tipo)
    for prefijo, letra in _ABREVIATURAS:
        if normal.startswith(prefijo):
            return letra
    return "N"


def elegir_fuente(
    verdad: Path, borrador: Path
) -> tuple[Path | None, str]:
    """Misma regla que la consola: borrador solo si es más nuevo."""
    if verdad.is_file():
        if (
            borrador.is_file()
            and borrador.stat().st_mtime > verdad.stat().st_mtime
        ):
            return borrador, "borrador"
        return verdad, "verdad"
    if borrador.is_file():
        return borrador, "borrador"
    return None, ""


def _estructura(plantilla: dict) -> dict:
    por_tipo: Counter = Counter()
    por_tipo_prof: dict[str, Counter] = defaultdict(Counter)
    citas_categoria: Counter = Counter()
    citas_por_nodo: list[dict] = []
    notas_nodos: list[dict] = []
    notas_citas: list[dict] = []
    total_citas = 0
    max_profundidad = 0

    def recorrer(nodos: Any, prefijo: str, profundidad: int) -> None:
        nonlocal total_citas, max_profundidad
        for indice, nodo in enumerate(nodos or [], 1):
            if not isinstance(nodo, dict):
                continue
            tipo = str(nodo.get("tipo") or "")
            ruta = (
                f"{prefijo} · {_abreviatura(tipo)}{indice}"
                if prefijo
                else f"{_abreviatura(tipo)}{indice}"
            )
            por_tipo[tipo] += 1
            por_tipo_prof[tipo][str(profundidad)] += 1
            max_profundidad = max(max_profundidad, profundidad)
            nota = str(nodo.get("nota") or "").strip()
            if nota:
                notas_nodos.append(
                    {"ruta": ruta, "tipo": tipo, "texto": nota}
                )
            propias = 0
            categorias = Counter()
            for cita in nodo.get("citas") or []:
                if not isinstance(cita, dict):
                    continue
                categoria = str(cita.get("categoria") or "")
                total_citas += 1
                propias += 1
                categorias[categoria] += 1
                citas_categoria[categoria] += 1
                nota_cita = str(cita.get("nota") or "").strip()
                if nota_cita:
                    notas_citas.append(
                        {
                            "ruta": ruta,
                            "tipo": "cita",
                            "texto": nota_cita,
                        }
                    )
            if propias:
                citas_por_nodo.append(
                    {
                        "ruta": ruta,
                        "tipo": tipo,
                        "titulo": _compactar(nodo.get("titulo"), 90),
                        "total": propias,
                        "por_categoria": dict(categorias),
                    }
                )
            recorrer(nodo.get("hijos") or [], ruta, profundidad + 1)

    recorrer(plantilla.get("nodos") or [], "", 0)
    generales = [
        cita
        for cita in plantilla.get("citas_generales") or []
        if isinstance(cita, dict)
    ]
    categorias_generales = Counter(
        str(cita.get("categoria") or "") for cita in generales
    )
    total_citas += len(generales)
    for categoria, cantidad in categorias_generales.items():
        citas_categoria[categoria] += cantidad
    for cita in generales:
        nota = str(cita.get("nota") or "").strip()
        if nota:
            notas_citas.append(
                {"ruta": "general", "tipo": "cita", "texto": nota}
            )

    metadatos = plantilla.get("metadatos") or {}
    metadatos_llenos = {
        clave: valor
        for clave, valor in metadatos.items()
        if isinstance(valor, str) and valor.strip()
    }
    return {
        "total_nodos": sum(por_tipo.values()),
        "total_citas": total_citas,
        "profundidad_maxima": max_profundidad,
        "nodos_por_tipo": dict(sorted(por_tipo.items())),
        "nodos_por_tipo_profundidad": {
            tipo: dict(sorted(profundidades.items()))
            for tipo, profundidades in sorted(por_tipo_prof.items())
        },
        "citas_por_categoria": dict(sorted(citas_categoria.items())),
        "citas_por_nodo": citas_por_nodo,
        "citas_generales": {
            "total": len(generales),
            "por_categoria": dict(sorted(categorias_generales.items())),
        },
        "metadatos_llenos": metadatos_llenos,
        "notas": {
            "nodos": notas_nodos,
            "citas": notas_citas,
            "total": len(notas_nodos) + len(notas_citas),
        },
    }


def _fiscal_con_observaciones(
    plantilla: dict, paginas: list[dict] | None, textos_humanos: str
) -> dict:
    try:
        hallazgos = revisar(plantilla, paginas)
    except Exception as exc:  # noqa: BLE001 - el informe debe salir igual
        return {"error": f"{type(exc).__name__}: {exc}", "total": 0, "codigos": {}}
    humano = _normalizar(textos_humanos)
    codigos: dict[str, dict] = {}
    detalle: list[dict] = []
    for hallazgo in hallazgos:
        codigo = str(hallazgo.get("codigo") or "?")
        entrada = codigos.setdefault(
            codigo,
            {"cantidad": 0, "ejemplos": [], "esperables": 0},
        )
        entrada["cantidad"] += 1
        fragmentos = [
            hallazgo.get("mensaje"),
            hallazgo.get("evidencia"),
            hallazgo.get("buscado"),
            *[
                item.get("texto")
                for item in hallazgo.get("items") or []
                if isinstance(item, dict)
            ],
        ]
        esperable = any(
            _normalizar(fragmento)
            and _normalizar(fragmento) in humano
            for fragmento in fragmentos
        )
        if esperable:
            entrada["esperables"] += 1
        copia = dict(hallazgo)
        copia["esperable_por_observaciones"] = esperable
        detalle.append(copia)
        if len(entrada["ejemplos"]) < MAX_EJEMPLOS_FISCAL:
            entrada["ejemplos"].append(
                {
                    "severidad": hallazgo.get("severidad"),
                    "contexto": hallazgo.get("contexto"),
                    "mensaje": _compactar(hallazgo.get("mensaje"), 160),
                    "ids": hallazgo.get("ids") or [],
                    "pagina": hallazgo.get("pagina", -1),
                    "esperable_por_observaciones": esperable,
                }
            )
    return {"total": len(hallazgos), "codigos": codigos, "hallazgos": detalle}


def _mecanismos(diferencias: list[dict]) -> dict:
    grupos: dict[str, list[dict]] = defaultdict(list)
    for dif in diferencias:
        tipo = str(dif.get("tipo") or "otro")
        grupos[tipo].append(
            {
                "nivel": dif.get("nivel"),
                "contexto": dif.get("contexto"),
                "esperado": dif.get("esperado") or "",
                "obtenido": dif.get("obtenido") or "",
                "pagina": dif.get("pagina"),
                "detalle": dif.get("detalle") or "",
            }
        )
    salida: dict[str, dict] = {}
    for tipo, ejemplos in sorted(grupos.items()):
        salida[tipo] = {
            "cantidad": len(ejemplos),
            "ejemplos": ejemplos[:MAX_EJEMPLOS],
            "y_mas": max(0, len(ejemplos) - MAX_EJEMPLOS),
        }
    return salida


def _tabla_markdown(tabla: list[dict]) -> list[str]:
    lineas = [
        "| tipo | plantilla | parser | coinciden | faltan | sobran | modelado |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for fila in tabla:
        lineas.append(
            "| {tipo} | {plantilla} | {parser} | {coinciden} | {faltan} | "
            "{sobran} | {modelado} |".format(
                tipo=fila.get("tipo", ""),
                plantilla=fila.get("plantilla", 0),
                parser=fila.get("parser", 0),
                coinciden=fila.get("coinciden", 0),
                faltan=fila.get("faltan", 0),
                sobran=fila.get("sobran", 0),
                modelado="sí" if fila.get("modelado", True) else "no",
            )
        )
    return lineas


def _render_md(datos: dict) -> str:
    lineas: list[str] = []
    lineas.append(f"# Expediente de aprendizaje · {datos['proyecto']}")
    lineas.append("")
    lineas.append(f"- **Fecha:** {datos['fecha']}")
    lineas.append(f"- **Documento:** {datos.get('documento') or '—'}")
    lineas.append(f"- **Proyecto:** {datos['proyecto']}")
    lineas.append(f"- **Versión del parser:** {datos.get('parser_version') or '—'}")
    lineas.append(
        f"- **Fuente de la plantilla:** {datos.get('fuente') or '—'} "
        f"({datos.get('fuente_mtime') or '—'})"
    )
    if datos.get("estado") != "ok":
        lineas.append(f"- **Estado:** {datos.get('estado')}")
    lineas.append("")

    estructura = datos.get("estructura") or {}
    lineas.append("## Estructura")
    lineas.append("")
    lineas.append(
        f"- Nodos: {estructura.get('total_nodos', 0)} · "
        f"citas: {estructura.get('total_citas', 0)} · "
        f"profundidad máxima: {estructura.get('profundidad_maxima', 0)}"
    )
    for tipo, cantidad in (estructura.get("nodos_por_tipo") or {}).items():
        profundidades = (
            estructura.get("nodos_por_tipo_profundidad") or {}
        ).get(tipo, {})
        detalle = ", ".join(
            f"prof. {nivel}: {cuenta}"
            for nivel, cuenta in profundidades.items()
        )
        lineas.append(f"- {tipo}: {cantidad}" + (f" ({detalle})" if detalle else ""))
    if estructura.get("citas_por_categoria"):
        lineas.append(
            "- Citas por categoría: "
            + ", ".join(
                f"{categoria}: {cantidad}"
                for categoria, cantidad in estructura[
                    "citas_por_categoria"
                ].items()
            )
        )
    if estructura.get("citas_por_nodo"):
        lineas.append("- Citas por unidad/nodo:")
        for item in estructura["citas_por_nodo"]:
            categorias = ", ".join(
                f"{categoria} {cantidad}"
                for categoria, cantidad in (item.get("por_categoria") or {}).items()
            )
            lineas.append(
                f"  - {item.get('ruta')} · {item.get('titulo')}: "
                f"{item.get('total')} ({categorias})"
            )
    if estructura.get("metadatos_llenos"):
        lineas.append(
            "- Metadatos llenos: "
            + ", ".join(
                f"{clave}={_compactar(valor, 60)}"
                for clave, valor in estructura["metadatos_llenos"].items()
            )
        )
    notas = estructura.get("notas") or {}
    lineas.append(
        f"- Notas por tarjeta: nodos {len(notas.get('nodos') or [])} · "
        f"citas {len(notas.get('citas') or [])}"
    )
    lineas.append("")

    lineas.append("## Validación")
    lineas.append("")
    errores = datos.get("validacion") or []
    if errores:
        for error in errores:
            lineas.append(f"- {error}")
    else:
        lineas.append("- Sin errores de validación.")
    lineas.append("")

    fiscal = datos.get("fiscal") or {}
    lineas.append("## Fiscal")
    lineas.append("")
    if fiscal.get("error"):
        lineas.append(f"- No se pudo correr el fiscal: {fiscal['error']}")
    elif not fiscal.get("codigos"):
        lineas.append("- Sin hallazgos del fiscal.")
    else:
        lineas.append(f"- Hallazgos: {fiscal.get('total', 0)}")
        for codigo, entrada in (fiscal.get("codigos") or {}).items():
            extra = (
                f" · {entrada['esperables']} posibles esperables por "
                "observaciones/notas"
                if entrada.get("esperables")
                else ""
            )
            lineas.append(
                f"- **{codigo}**: {entrada.get('cantidad', 0)}{extra}"
            )
            for ejemplo in entrada.get("ejemplos") or []:
                marca = " (esperable según observaciones)" if ejemplo.get(
                    "esperable_por_observaciones"
                ) else ""
                lineas.append(
                    f"  - [{ejemplo.get('severidad')}] "
                    f"{ejemplo.get('contexto')} · {ejemplo.get('mensaje')}"
                    f"{marca}"
                )
    lineas.append("")

    lineas.append("## Observaciones humanas")
    lineas.append("")
    observaciones = str(datos.get("observaciones") or "").strip()
    if observaciones:
        lineas.append(observaciones)
    else:
        lineas.append("- Sin observaciones globales.")
    lineas.append("")
    if datos.get("notas"):
        lineas.append("### Notas por tarjeta")
        lineas.append("")
        for nota in datos["notas"]:
            lineas.append(
                f"- {nota.get('ruta')} ({nota.get('tipo')}): {nota.get('texto')}"
            )
        lineas.append("")

    comparacion = datos.get("comparacion") or {}
    lineas.append("## Comparación con el parser")
    lineas.append("")
    if comparacion.get("error"):
        lineas.append(f"- {comparacion['error']}")
    else:
        lineas.extend(_tabla_markdown(comparacion.get("tabla") or []))
        lineas.append("")
        resumen = comparacion.get("resumen") or {}
        lineas.append(
            "- Resumen por clase de diferencia: "
            + (
                ", ".join(
                    f"{clase}: {cantidad}"
                    for clase, cantidad in (resumen.get("diferencias") or {}).items()
                )
                or "sin diferencias"
            )
        )
        if resumen.get("informativas"):
            lineas.append(
                "- Informativas: "
                + ", ".join(
                    f"{clase}: {cantidad}"
                    for clase, cantidad in resumen["informativas"].items()
                )
            )
    lineas.append("")

    lineas.append("## Mecanismos de falla")
    lineas.append("")
    mecanismos = datos.get("mecanismos") or {}
    if not mecanismos:
        lineas.append("- Sin diferencias para analizar.")
    for tipo, grupo in mecanismos.items():
        lineas.append(f"### {tipo} ({grupo.get('cantidad', 0)})")
        lineas.append("")
        for ejemplo in grupo.get("ejemplos") or []:
            pagina = (
                f" · pág. {ejemplo['pagina']}"
                if ejemplo.get("pagina") not in (None, "")
                and str(ejemplo.get("pagina")) != "0"
                else ""
            )
            esperado = _compactar(ejemplo.get("esperado"), 110)
            obtenido = _compactar(ejemplo.get("obtenido"), 110)
            partes = [
                f"- `{ejemplo.get('contexto') or '—'}`{pagina}",
                f"nivel {ejemplo.get('nivel') or '—'}",
            ]
            if esperado:
                partes.append(f"esperado: «{esperado}»")
            if obtenido:
                partes.append(f"obtenido: «{obtenido}»")
            detalle = _compactar(ejemplo.get("detalle"), 90)
            if detalle:
                partes.append(detalle)
            lineas.append(" · ".join(partes))
        if grupo.get("y_mas"):
            lineas.append(
                f"- … y {grupo['y_mas']} más (detalle completo en el JSON)."
            )
        lineas.append("")

    return "\n".join(lineas).rstrip() + "\n"


def _fila_indice(datos: dict) -> str:
    estructura = datos.get("estructura") or {}
    mecanismos = datos.get("mecanismos") or {}
    resumen_mecanismos = ", ".join(
        f"{tipo} {grupo.get('cantidad', 0)}"
        for tipo, grupo in mecanismos.items()
        if grupo.get("cantidad")
    )
    por_tipo = estructura.get("nodos_por_tipo") or {}
    return (
        f"| {datos['proyecto']} | {datos['fecha']} | "
        f"{datos.get('fuente') or '—'} | "
        f"{datos.get('parser_version') or '—'} | "
        f"{por_tipo.get('unidad', 0)} | {por_tipo.get('punto', 0)} | "
        f"{por_tipo.get('subpunto', 0)} | "
        f"{estructura.get('total_citas', 0)} | "
        f"{resumen_mecanismos or '—'} | "
        f"[informe]({datos['proyecto']}.md) |"
    )


def _actualizar_indice(base: Path, datos: dict) -> None:
    ruta = base / "INDICE.md"
    cabecera = [
        "# Índice de aprendizajes",
        "",
        "| proyecto | fecha | fuente | parser | unidades | puntos | subpuntos "
        "| citas | mecanismos | informe |",
        "|---|---|---|---|---:|---:|---:|---:|---|---|",
    ]
    lineas = (
        ruta.read_text(encoding="utf-8").splitlines()
        if ruta.is_file()
        else list(cabecera)
    )
    fila = _fila_indice(datos)
    prefijo = f"| {datos['proyecto']} |"
    reemplazada = False
    for indice, linea in enumerate(lineas):
        if linea.startswith(prefijo):
            lineas[indice] = fila
            reemplazada = True
            break
    if not reemplazada:
        lineas.append(fila)
    ruta.write_text("\n".join(lineas).rstrip() + "\n", encoding="utf-8")


def _registrar_historial(base: Path, datos: dict) -> None:
    ruta = base / "historial.log"
    linea = (
        f"{datos['fecha']} | {datos['proyecto']} | "
        f"fuente={datos.get('fuente') or '—'} | "
        f"parser={datos.get('parser_version') or '—'} | "
        f"estado={datos.get('estado')}\n"
    )
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write(linea)


def generar_informe(
    proyecto: str,
    home: str | Path | None = None,
    ahora: datetime | None = None,
) -> dict:
    """Genera el expediente de aprendizaje sin tocar la plantilla."""
    base = home_base(home)
    proyecto_id = slug(proyecto)
    directorio = base / "proyectos" / proyecto_id
    verdad_ruta = directorio / "verdad" / "verdad.json"
    borrador_ruta = directorio / "verdad" / "borrador.json"
    fuente, nombre_fuente = elegir_fuente(verdad_ruta, borrador_ruta)
    fecha = (ahora or datetime.now(UTC)).isoformat(timespec="seconds")
    if fuente is None:
        return {
            "estado": "sin_plantilla",
            "proyecto": proyecto_id,
            "fecha": fecha,
        }

    salida = base / "aprendizaje"
    salida.mkdir(parents=True, exist_ok=True)
    fuente_mtime = _fecha_archivo(fuente)
    plantilla: dict | None = None
    errores: list[str] = []
    documento = ""
    try:
        plantilla = cargar(fuente)
        documento = str(plantilla.get("documento") or "")
    except Exception as exc:  # noqa: BLE001 - plantilla inválida se informa
        errores.append(f"{type(exc).__name__}: {exc}")
        try:
            crudo = json.loads(fuente.read_text(encoding="utf-8"))
            if isinstance(crudo, dict):
                documento = str(crudo.get("documento") or "")
                errores.extend(str(error) for error in validar(crudo))
        except Exception:  # noqa: BLE001 - JSON roto: solo queda el error previo
            pass

    parsed_ruta = directorio / "work" / "parsed.json"
    extraido_ruta = directorio / "work" / "extracted.json"
    parsed: dict | None = None
    if parsed_ruta.is_file():
        try:
            datos_parsed = json.loads(parsed_ruta.read_text(encoding="utf-8"))
            if isinstance(datos_parsed, dict):
                parsed = datos_parsed
        except Exception as exc:  # noqa: BLE001
            errores.append(f"parsed.json: {type(exc).__name__}: {exc}")
    parser_version = (
        str(parsed.get("parser_version"))
        if isinstance(parsed, dict) and parsed.get("parser_version")
        else PARSER_VERSION
    )

    paginas: list[dict] | None = None
    if extraido_ruta.is_file():
        try:
            extraido = json.loads(extraido_ruta.read_text(encoding="utf-8"))
            if isinstance(extraido, dict):
                paginas = paginas_de_extraido(extraido)
        except Exception as exc:  # noqa: BLE001
            errores.append(f"extracted.json: {type(exc).__name__}: {exc}")

    if plantilla is None:
        datos = {
            "proyecto": proyecto_id,
            "documento": documento,
            "fecha": fecha,
            "fuente": nombre_fuente,
            "fuente_mtime": fuente_mtime,
            "parser_version": parser_version,
            "estado": "invalida",
            "validacion": errores,
            "estructura": _estructura({}),
            "fiscal": {"total": 0, "codigos": {}},
            "observaciones": "",
            "notas": [],
            "comparacion": {"error": "la plantilla no es válida"},
            "mecanismos": {},
        }
    else:
        observaciones = str(plantilla.get("observaciones") or "")
        estructura = _estructura(plantilla)
        notas = [
            *(estructura["notas"].get("nodos") or []),
            *(estructura["notas"].get("citas") or []),
        ]
        textos_humanos = " ".join(
            [observaciones, *[nota.get("texto", "") for nota in notas]]
        )
        fiscal = _fiscal_con_observaciones(plantilla, paginas, textos_humanos)
        if parsed is None:
            comparacion = {
                "error": "falta work/parsed.json",
                "tabla": [],
                "diferencias": [],
                "resumen": {},
            }
            mecanismos = {}
        else:
            try:
                detalle = comparar_detallado(plantilla, parsed)
                comparacion = {
                    "tabla": detalle.get("tabla") or [],
                    "diferencias": detalle.get("diferencias") or [],
                    "resumen": detalle.get("resumen") or {},
                }
                mecanismos = _mecanismos(comparacion["diferencias"])
            except Exception as exc:  # noqa: BLE001
                comparacion = {
                    "error": f"{type(exc).__name__}: {exc}",
                    "tabla": [],
                    "diferencias": [],
                    "resumen": {},
                }
                mecanismos = {}
        datos = {
            "proyecto": proyecto_id,
            "documento": documento,
            "fecha": fecha,
            "fuente": nombre_fuente,
            "fuente_mtime": fuente_mtime,
            "parser_version": parser_version,
            "estado": "ok" if not errores else "invalida",
            "validacion": errores,
            "estructura": estructura,
            "fiscal": fiscal,
            "observaciones": observaciones,
            "notas": notas,
            "comparacion": comparacion,
            "mecanismos": mecanismos,
        }

    md_ruta = salida / f"{proyecto_id}.md"
    json_ruta = salida / f"{proyecto_id}.json"
    md_ruta.write_text(_render_md(datos), encoding="utf-8")
    json_ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _actualizar_indice(salida, datos)
    _registrar_historial(salida, datos)
    return {
        "estado": datos["estado"],
        "proyecto": proyecto_id,
        "md": str(md_ruta),
        "json": str(json_ruta),
        "datos": datos,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera el expediente de aprendizaje de un proyecto."
    )
    parser.add_argument("proyecto", nargs="?")
    parser.add_argument(
        "--sugerir-revision",
        action="store_true",
        help="ranking reproducible de proyectos que necesitan revisión",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="FENIX_HOME (por defecto, variable de entorno o ~/.fenix-academico)",
    )
    parser.add_argument("--json", action="store_true", help="imprimir el JSON")
    parser.add_argument(
        "--imprimir",
        action="store_true",
        help="imprimir el informe Markdown",
    )
    args = parser.parse_args(argv)
    if args.sugerir_revision:
        filas = sugerir_revision(args.home)
        if args.json:
            print(json.dumps(filas, ensure_ascii=False, indent=2))
        else:
            for fila in filas:
                print(
                    f"{fila['puntaje']:>5}  {fila['proyecto']}  "
                    f"({', '.join(fila['motivos']) or 'sin pendientes'})"
                )
        return 0
    if not args.proyecto:
        parser.error("indicá un proyecto o usá --sugerir-revision")
    resultado = generar_informe(args.proyecto, home=args.home)
    if resultado.get("estado") == "sin_plantilla":
        if args.json:
            print(json.dumps(resultado, ensure_ascii=False, indent=2))
        return 0
    if args.json:
        print(
            json.dumps(
                resultado["datos"], ensure_ascii=False, indent=2, sort_keys=True
            )
        )
    if args.imprimir:
        print(Path(resultado["md"]).read_text(encoding="utf-8"))
    if not args.json and not args.imprimir:
        print(resultado["md"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
