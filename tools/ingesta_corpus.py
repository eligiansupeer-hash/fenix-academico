#!/usr/bin/env python3
"""Ingesta por lote del corpus de prueba (programas de Trabajo Social).

Copia a ``~/Desktop/corpus-pruebas`` los PDF que llegan hoy por Telegram con
nombre ``NN-slug.pdf``, crea un proyecto por documento con ``fenix ingest`` y
corre el pipeline completo (``parse``, ``ingest --fidelidad``, ``validate``).

Registra por documento: tipo, idioma (heurística declarada), unidades, puntos,
citas, calidad y motivos, líneas perdidas (``verificar_cobertura``), fidelidad,
``fingerprint`` y si la fuente es un programa real. No modifica el motor ni la
consola; solo escribe dentro del proyecto y del corpus.

Uso:
    python tools/ingesta_corpus.py            # procesa lo nuevo de hoy
    python tools/ingesta_corpus.py --rehacer  # reprocesa todo lo de hoy
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.ingest import auditar_extraccion, es_fuente_sintetica  # noqa: E402
from fenix_engine.parse import verificar_cobertura  # noqa: E402
from fenix_engine.paths import escribir_json, leer_json, raiz, slug  # noqa: E402
from fenix_engine.perfiles import fingerprint  # noqa: E402

DESCARGAS = Path.home() / ".fenix" / "telegram" / "descargas"
CORPUS = Path.home() / "Desktop" / "corpus-pruebas"
MANIFIESTO = CORPUS / "manifiesto.json"
INFORME_JSON = CORPUS / "informe.json"
INFORME_MD = CORPUS / "informe.md"
EXTENSIONES = (".pdf", ".doc", ".docx", ".odt")
# Documentos que la usuaria pidió ignorar explícitamente: material de
# apps/arquitectura y el PMK. No son programas de cátedra.
EXCLUIR = ("arquitectura", "pmk", "radar")

# Idioma: lista corta y declarada de palabras función. No es un detector
# lingüístico: sirve para etiquetar y para ver si el motor lee el documento en
# otro idioma. Se informan los conteos crudos para no sobreinterpretar.
FUNCION_ES = {
    "de", "la", "que", "el", "en", "y", "los", "las", "por", "para", "con",
    "una", "un", "del", "al", "se", "su", "como", "más", "sobre", "entre",
    "desde", "hasta", "es", "son", "no", "lo", "le", "sus",
}
FUNCION_EN = {
    "the", "of", "and", "to", "in", "is", "for", "with", "that", "this",
    "are", "be", "as", "on", "by", "or", "from", "at", "it", "an", "was",
    "were", "which", "not", "their", "its", "has", "have",
}

CAMPOS_REAL = ("universidad", "facultad", "carrera", "anio_documento")


def sha256(archivo: Path) -> str:
    h = hashlib.sha256()
    with archivo.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def slug_largo(texto: str, tope: int = 60) -> str:
    """Slug estable y corto: el de paths.slug, recortado por palabra."""
    base = slug(texto)
    if len(base) <= tope:
        return base
    corto = base[:tope].rsplit("-", 1)[0]
    return corto or base[:tope]


def pdfs_de_hoy(dia: date) -> list[Path]:
    if not DESCARGAS.is_dir():
        return []
    hoy = []
    for archivo in sorted(DESCARGAS.iterdir()):
        if not archivo.is_file() or archivo.suffix.lower() not in EXTENSIONES:
            continue
        if any(patron in archivo.name.lower() for patron in EXCLUIR):
            continue
        fecha = date.fromtimestamp(archivo.stat().st_mtime)
        if fecha == dia:
            hoy.append(archivo)
    return hoy


def idioma_heuristica(paginas: list[dict]) -> dict:
    texto = " ".join(str(p.get("texto") or "") for p in paginas)
    normal = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    tokens = re.findall(r"[a-z]+", normal)
    es = sum(1 for t in tokens if t in FUNCION_ES)
    en = sum(1 for t in tokens if t in FUNCION_EN)
    total = es + en
    if total < 20:
        etiqueta = "indeterminado"
    else:
        proporcion_en = en / total
        if proporcion_en >= 0.70:
            etiqueta = "en"
        elif proporcion_en <= 0.30:
            etiqueta = "es"
        else:
            etiqueta = "mixto"
    return {
        "etiqueta": etiqueta,
        "tokens_es": es,
        "tokens_en": en,
        "proporcion_en": round(en / total, 3) if total else None,
    }


def paginas_rectora(ruta: Path, resultado: dict) -> list[dict]:
    datos = leer_json(ruta / "work" / "extracted.json")
    fuentes = [f for f in datos.get("fuentes") or [] if f.get("texto")]
    rectora = resultado.get("fuente_rectora")
    fuente = next((f for f in fuentes if f.get("id") == rectora), None)
    if fuente is None and len(fuentes) == 1:
        fuente = fuentes[0]
    return (fuente or {}).get("texto") or []


def lineas_perdidas(paginas: list[dict], resultado: dict) -> list[dict]:
    return verificar_cobertura(paginas, resultado)


def _banderas(paginas: list[dict]) -> dict:
    informe = auditar_extraccion({"fuentes": [{"id": "F01", "archivo": "", "texto": paginas}]})
    fuente = informe["fuentes"][0]
    banderas = Counter()
    for pagina in fuente["paginas"]:
        for bandera in pagina["banderas"]:
            banderas[bandera] += 1
    return {
        "paginas": len(fuente["paginas"]),
        "caracteres": fuente["caracteres"],
        "palabras": fuente["palabras"],
        "paginas_con_banderas": fuente["paginas_con_banderas"],
        "por_bandera": dict(banderas),
    }


def veredicto_real(metadatos: dict, sintetica: bool, marcas: list[str]) -> dict:
    campos = {campo: metadatos.get(campo) for campo in CAMPOS_REAL}
    faltan = [campo for campo, valor in campos.items() if not valor]
    if sintetica:
        return {"real": False, "clase": "sintetico", "marcas": marcas, "faltan": faltan}
    # La carátula institucional es deseable, no obligatoria: un programa sin
    # institución, facultad o carrera sigue siendo el programa de una cátedra.
    # Solo las marcas del pipeline sintético lo excluyen.
    if faltan:
        return {
            "real": True,
            "clase": "real_sin_caratula",
            "marcas": [],
            "faltan": faltan,
        }
    return {"real": True, "clase": "real", "marcas": [], "faltan": []}


def _fenix() -> str:
    binario = REPO / ".venv" / "bin" / "fenix"
    if binario.exists():
        return str(binario)
    encontrado = shutil.which("fenix")
    if not encontrado:
        raise SystemExit("[error] no se encontró el ejecutable fenix")
    return encontrado


def _entorno() -> dict:
    entorno = os.environ.copy()
    entorno.setdefault("FENIX_HOME", str(raiz()))
    return entorno


def ejecutar(orden: list[str], entorno: dict) -> dict:
    proc = subprocess.run(orden, capture_output=True, text=True, env=entorno, timeout=900)
    return {
        "cmd": " ".join(orden),
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _fidelidad(ruta: Path) -> dict:
    archivo = ruta / "work" / "fidelidad.json"
    if not archivo.exists():
        return {"presente": False}
    datos = leer_json(archivo)
    evaluaciones = datos.get("fuentes") or []
    documento = evaluaciones[0] if evaluaciones else {}
    paginas_bajas = [
        {
            "pagina": p["pagina"],
            "acuerdo": p.get("acuerdo"),
            "orden": p.get("orden"),
            "densidad_rel": p.get("densidad_rel"),
            "bandera": p.get("bandera"),
            "motivo": p.get("motivo"),
        }
        for p in documento.get("paginas") or []
        if p.get("bandera") != "ok"
    ]
    return {
        "presente": True,
        "resumen": datos.get("resumen", {}),
        "documentos": datos.get("documentos", {}),
        "bandera": documento.get("bandera"),
        "motivo": documento.get("motivo"),
        "pdf": documento.get("pdf"),
        "reflow": documento.get("reflow"),
        "paginas_bajas": paginas_bajas,
    }


def _hallazgos_validate(salida: str) -> list[dict]:
    """Extrae las filas de la tabla de ``fenix validate`` (texto ya formateado)."""
    filas = []
    for linea in salida.splitlines():
        partes = linea.strip().split(None, 4)
        if len(partes) >= 4 and partes[0] in {"alta", "media", "baja"}:
            filas.append(
                {
                    "severidad": partes[0],
                    "restriccion": partes[1],
                    "pagina": partes[2],
                    "indice": partes[3],
                    "texto": partes[4] if len(partes) > 4 else "",
                }
            )
    return filas


def crear_proyecto(archivo: Path, proyecto_id: str) -> Path:
    entorno = _entorno()
    with tempfile.TemporaryDirectory(prefix="fenix-ingesta-") as caja:
        shutil.copy2(archivo, Path(caja) / archivo.name)
        etapa = ejecutar(
            [_fenix(), "ingest", caja, "--proyecto", proyecto_id, "--verificar"], entorno
        )
    return _resultado_ingest(etapa, proyecto_id)


def _resultado_ingest(etapa: dict, proyecto_id: str) -> Path:
    if etapa["returncode"] != 0:
        raise RuntimeError(etapa["stderr"] or etapa["stdout"] or "ingest falló")
    return raiz() / "proyectos" / slug(proyecto_id)


def _marcar_estado(ruta: Path, estado: str, error: str | None = None) -> None:
    meta = ruta / "proyecto.json"
    datos = leer_json(meta) if meta.exists() else {"id": ruta.name}
    datos["estado"] = estado
    if error:
        datos["error"] = error
    escribir_json(meta, datos)


def procesar(archivo: Path, proyecto_id: str) -> dict:
    """Pipeline completo de un documento. Devuelve su registro del informe."""
    entorno = _entorno()
    registro: dict = {
        "archivo": archivo.name,
        "sha256": sha256(archivo),
        "proyecto": slug(proyecto_id),
        "etapas": {},
        "errores": [],
    }
    try:
        ruta = crear_proyecto(archivo, proyecto_id)
    except RuntimeError as exc:
        registro["errores"].append(f"ingest: {exc}")
        registro["estado"] = "fallido_ingest"
        return registro

    registro["etapas"]["ingest"] = {"returncode": 0}
    etapa = ejecutar([_fenix(), "parse", registro["proyecto"]], entorno)
    registro["etapas"]["parse"] = etapa
    if etapa["returncode"] != 0:
        registro["errores"].append(f"parse: {etapa['stderr'] or etapa['stdout']}")
        registro["estado"] = "fallido_parse"
        _marcar_estado(ruta, "fallido_parse", etapa["stderr"] or etapa["stdout"])
        return registro

    etapa = ejecutar(
        [_fenix(), "ingest", str(ruta / "raw"), "--proyecto", registro["proyecto"], "--fidelidad"],
        entorno,
    )
    registro["etapas"]["fidelidad"] = etapa
    if etapa["returncode"] == 2:
        registro["errores"].append(f"fidelidad no disponible: {etapa['stdout'] or etapa['stderr']}")

    etapa = ejecutar([_fenix(), "validate", registro["proyecto"]], entorno)
    registro["etapas"]["validate"] = etapa

    resultado = leer_json(ruta / "work" / "parsed.json")
    paginas = paginas_rectora(ruta, resultado)
    perdidas = lineas_perdidas(paginas, resultado)
    sintetica, marcas = es_fuente_sintetica(paginas)
    metadatos = resultado.get("metadatos") or {}
    unidades = resultado.get("unidades") or []
    puntos = sum(len(u.get("puntos") or []) for u in unidades)

    registro.update(
        {
            "paginas": len(paginas),
            "tipo_documento": resultado.get("tipo_documento"),
            "calidad": resultado.get("calidad", {}).get("nivel"),
            "motivos": resultado.get("calidad", {}).get("motivos", []),
            "unidades": len(unidades),
            "puntos": puntos,
            "citas": len(resultado.get("citas") or []),
            "citas_rechazadas": len(resultado.get("citas_rechazadas") or []),
            "idioma": idioma_heuristica(paginas),
            "metadatos": {campo: metadatos.get(campo) for campo in (
                "universidad", "facultad", "departamento", "carrera",
                "asignatura", "anio_documento",
            )},
            "sintetica": sintetica,
            "marcas_sinteticas": marcas,
            "real": veredicto_real(metadatos, sintetica, marcas),
            "banderas": _banderas(paginas),
            "lineas_perdidas": {
                "total": len(perdidas),
                "muestra": perdidas[:15],
            },
            "fidelidad": _fidelidad(ruta),
            "hallazgos_validate": _hallazgos_validate(etapa["stdout"]),
            "fingerprint": fingerprint(paginas),
            "citas_mas_larga": max(
                (len(c.get("cruda") or "") for c in resultado.get("citas") or []), default=0
            ),
            "estado": "listo" if not registro["errores"] else "listo_con_avisos",
        }
    )
    _marcar_estado(ruta, registro["estado"])
    return registro


def asignar_nombre(manifiesto: dict, archivo: Path) -> tuple[str, bool]:
    """Devuelve (nombre NN-slug.pdf, es_nuevo). Reutiliza el número si ya existe."""
    huella = sha256(archivo)
    documentos = manifiesto.setdefault("documentos", {})
    for registro in documentos.values():
        if registro.get("sha256") == huella:
            return registro["nombre_corpus"], False
    usados = {
        int(registro["nombre_corpus"].split("-")[0])
        for registro in documentos.values()
        if registro.get("nombre_corpus", "").split("-")[0].isdigit()
    }
    sufijo = archivo.suffix.lower()
    siguiente = max(usados, default=0) + 1
    nombre = f"{siguiente:02d}-{slug_largo(archivo.stem)}{sufijo}"
    while (CORPUS / nombre).exists():
        siguiente += 1
        nombre = f"{siguiente:02d}-{slug_largo(archivo.stem)}{sufijo}"
    return nombre, True


def copiar_corpus(archivo: Path, nombre: str) -> Path:
    CORPUS.mkdir(parents=True, exist_ok=True)
    destino = CORPUS / nombre
    if destino.exists():
        if sha256(destino) != sha256(archivo):
            raise RuntimeError(f"{destino.name} ya existe con otro contenido")
        return destino
    shutil.copy2(archivo, destino)
    return destino


def fila_markdown(registro: dict) -> str:
    if registro.get("estado", "").startswith("fallido"):
        return (
            f"| {registro.get('nombre_corpus', '?')} | — | — | — | — | — | "
            f"**{registro['estado']}** | — | — | — | — | — | — |"
        )
    fid = registro["fidelidad"]
    if fid.get("presente"):
        resumen = fid.get("resumen", {})
        fidelidad = (
            f"{resumen.get('ok', 0)}/{resumen.get('dudosas', 0)}/{resumen.get('rotas', 0)}"
        )
    else:
        fidelidad = "sin medir"
    real = registro["real"]
    if real["clase"] == "real":
        marca = "sí"
    elif real["clase"] == "sintetico":
        marca = "no (sintético)"
    else:
        marca = "no (falta " + ", ".join(real["faltan"]) + ")"
    motivos = ", ".join(registro["motivos"]) or "—"
    fp = registro["fingerprint"]
    fp_txt = (
        f"{','.join(fp['contenedores']) or '—'}/"
        f"{fp['numeracion_unidad']}/{fp['numeracion_punto']}"
    )
    idioma = registro["idioma"]["etiqueta"]
    validate = registro["etapas"].get("validate", {})
    hallazgos = registro.get("hallazgos_validate") or []
    conteo = Counter(h["restriccion"] for h in hallazgos)
    validate_txt = "ok" if validate.get("returncode") == 0 else (
        f"rc={validate.get('returncode')} "
        + ", ".join(f"{clave}={valor}" for clave, valor in sorted(conteo.items()))
    )
    return (
        f"| {registro['nombre_corpus']} | {registro['tipo_documento']} | {idioma} | "
        f"{registro['unidades']} | {registro['puntos']} | {registro['citas']} | "
        f"{registro['calidad']} | {motivos} | {registro['lineas_perdidas']['total']} | "
        f"{fidelidad} | {validate_txt} | {marca} | {fp_txt} |"
    )


def escribir_informe(registros: list[dict], faltan_envio: int) -> None:
    CORPUS.mkdir(parents=True, exist_ok=True)
    escribir_json(INFORME_JSON, {"generado": datetime.now().astimezone().isoformat(),
                                 "documentos": registros})
    lineas = [
        "# Corpus de prueba · programas de Trabajo Social",
        "",
        f"Generado: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"Documentos procesados: {len(registros)} · faltan del envío: {faltan_envio}",
        "",
        "Idioma: heurística declarada de palabras función (es/en/mixto). "
        "Fidelidad: páginas ok/dudosas/rotas.",
        "",
        "| documento | tipo | idioma | U | P | C | calidad | motivos | "
        "líneas perdidas | fidelidad | validate | ¿real? | fingerprint |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    lineas.extend(fila_markdown(r) for r in registros)
    lineas.append("")
    for registro in registros:
        lineas.append(f"## {registro.get('nombre_corpus', registro['archivo'])}")
        lineas.append("")
        if registro.get("estado", "").startswith("fallido"):
            lineas.append(f"- Estado: **{registro['estado']}**")
            lineas.extend(f"- Error: {error}" for error in registro.get("errores", []))
            lineas.append("")
            continue
        lineas.append(f"- Proyecto: `{registro['proyecto']}` · páginas: {registro['paginas']}")
        lineas.append(f"- Metadatos: `{json.dumps(registro['metadatos'], ensure_ascii=False)}`")
        lineas.append(f"- Idioma: {json.dumps(registro['idioma'], ensure_ascii=False)}")
        lineas.append(f"- Fingerprint: `{json.dumps(registro['fingerprint'], ensure_ascii=False)}`")
        lineas.append(
            f"- Fidelidad: `{json.dumps(registro['fidelidad'], ensure_ascii=False)}`"
        )
        if registro.get("citas_mas_larga") is not None:
            lineas.append(f"- Cita más larga (cruda): {registro['citas_mas_larga']} caracteres")
        if registro["hallazgos_validate"]:
            lineas.append("- Hallazgos de validate (muestra):")
            for h in registro["hallazgos_validate"][:6]:
                lineas.append(
                    f"  - {h['severidad']} · {h['restriccion']} · p{h['pagina']}: "
                    f"{str(h['texto'])[:120]}"
                )
        if registro["lineas_perdidas"]["total"]:
            lineas.append(f"- Líneas perdidas ({registro['lineas_perdidas']['total']}):")
            for item in registro["lineas_perdidas"]["muestra"]:
                texto = str(item.get("texto") or "")[:120]
                lineas.append(f"  - p{item.get('pagina')}: {texto}")
        if registro["errores"]:
            lineas.extend(f"- Aviso: {error}" for error in registro["errores"])
        lineas.append("")
    INFORME_MD.write_text("\n".join(lineas) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rehacer", action="store_true", help="reprocesa todo lo de hoy")
    parser.add_argument("--fecha", default=None, help="AAAA-MM-DD (por defecto, hoy)")
    args = parser.parse_args()
    dia = date.fromisoformat(args.fecha) if args.fecha else date.today()

    CORPUS.mkdir(parents=True, exist_ok=True)
    manifiesto = leer_json(MANIFIESTO) if MANIFIESTO.exists() else {"documentos": {}}
    pendientes = pdfs_de_hoy(dia)
    registros: list[dict] = []
    procesados_ahora = 0
    for archivo in pendientes:
        nombre, nuevo = asignar_nombre(manifiesto, archivo)
        if not nuevo and not args.rehacer:
            registros.append(manifiesto["documentos"][nombre])
            continue
        destino = copiar_corpus(archivo, nombre)
        registro = procesar(destino, destino.stem)
        registro["nombre_corpus"] = nombre
        registro["origen"] = str(archivo)
        manifiesto["documentos"][nombre] = registro
        escribir_json(MANIFIESTO, manifiesto)
        registros.append(registro)
        procesados_ahora += 1
        estado = registro.get("estado")
        print(f"[{nombre}] {estado} · {registro.get('unidades', '—')} u · "
              f"{registro.get('puntos', '—')} p · {registro.get('citas', '—')} c")

    # Lo que haya llegado durante la corrida se lista (se procesa en la próxima).
    despues = pdfs_de_hoy(dia)
    nuevos_despues = [p for p in despues if p.name not in {Path(r["origen"]).name
                                                          for r in registros if r.get("origen")}]
    faltan = max(0, 11 - len(registros))
    registros = sorted(registros, key=lambda r: int(r["nombre_corpus"].split("-")[0]))
    escribir_informe(registros, faltan)

    print(f"\nprocesados ahora: {procesados_ahora} · en informe: {len(registros)} · "
          f"faltan del envío: {faltan}")
    if nuevos_despues:
        print("llegaron durante la corrida: " + ", ".join(p.name for p in nuevos_despues))
    print(f"informe: {INFORME_MD}")
    print(f"json:    {INFORME_JSON}")
    return 0 if all(r.get("estado") != "fallido_parse" for r in registros) else 1


if __name__ == "__main__":
    sys.exit(main())
