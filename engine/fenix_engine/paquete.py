"""Perfil y paquete .fenix: construye/valida el contrato sin inventar datos."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .fuentes import fuente_de_extraido, paginas_de_fuente
from .paths import leer_json
from .perfiles import cargar_directorio, elegir, fingerprint

SCHEMA_ID = "fenix.package/1"
PERFILES_PACIENTE = ("teorico", "clinico", "procedimental", "normativo")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


def _texto(valor: Any) -> str:
    return str(valor or "").strip()


def validar_paquete(datos: Any) -> list[str]:
    """Validador mínimo del contrato .fenix (Python puro, sin jsonschema)."""
    errores: list[str] = []
    if not isinstance(datos, dict):
        return ["raíz: debe ser un objeto JSON"]
    for campo in ("schema", "proyecto", "perfil", "fuentes", "secciones", "citas"):
        if campo not in datos:
            errores.append(f"{campo}: falta (requerido)")
    if datos.get("schema") != SCHEMA_ID:
        errores.append(f"schema: debe ser {SCHEMA_ID!r}")
    proyecto = datos.get("proyecto")
    if not isinstance(proyecto, dict):
        errores.append("proyecto: debe ser un objeto")
    else:
        for campo in ("id", "catedra"):
            if not isinstance(proyecto.get(campo), str):
                errores.append(f"proyecto.{campo}: debe ser texto")
        if isinstance(proyecto.get("id"), str) and not re.fullmatch(
            r"[a-z0-9-]+", proyecto["id"]
        ):
            errores.append("proyecto.id: solo minúsculas, números y guiones")
    if datos.get("perfil") not in PERFILES_PACIENTE:
        errores.append("perfil: valor fuera del contrato")
    fuentes = datos.get("fuentes")
    if not isinstance(fuentes, list):
        errores.append("fuentes: debe ser una lista")
    else:
        for i, fuente in enumerate(fuentes):
            if not isinstance(fuente, dict):
                errores.append(f"fuentes[{i}]: debe ser objeto")
                continue
            for campo in ("id", "archivo", "sha256"):
                if not isinstance(fuente.get(campo), str):
                    errores.append(f"fuentes[{i}].{campo}: debe ser texto")
            if isinstance(fuente.get("sha256"), str) and not _SHA256.fullmatch(
                fuente["sha256"]
            ):
                errores.append(f"fuentes[{i}].sha256: debe ser sha256 hexadecimal")
            if not isinstance(fuente.get("paginas"), int) or fuente.get("paginas", 0) < 1:
                errores.append(f"fuentes[{i}].paginas: entero >= 1")
    secciones = datos.get("secciones")
    if not isinstance(secciones, list) or not secciones:
        errores.append("secciones: debe ser una lista no vacía")
    else:
        for i, seccion in enumerate(secciones):
            if not isinstance(seccion, dict):
                errores.append(f"secciones[{i}]: debe ser objeto")
                continue
            for campo in ("id", "titulo", "contenido_md"):
                if not isinstance(seccion.get(campo), str):
                    errores.append(f"secciones[{i}].{campo}: debe ser texto")
            if not isinstance(seccion.get("citas"), list):
                errores.append(f"secciones[{i}].citas: debe ser lista")
    citas = datos.get("citas")
    if not isinstance(citas, list):
        errores.append("citas: debe ser una lista")
    else:
        for i, cita in enumerate(citas):
            if not isinstance(cita, dict):
                errores.append(f"citas[{i}]: debe ser objeto")
                continue
            for campo in ("id", "fuente_id", "texto_exacto"):
                if not isinstance(cita.get(campo), str):
                    errores.append(f"citas[{i}].{campo}: debe ser texto")
            if not isinstance(cita.get("pagina"), int) or cita.get("pagina", 0) < 1:
                errores.append(f"citas[{i}].pagina: entero >= 1")
            if not isinstance(cita.get("verificada"), bool):
                errores.append(f"citas[{i}].verificada: debe ser booleano")
            if isinstance(cita.get("texto_exacto"), str) and len(
                cita["texto_exacto"]
            ) < 12:
                errores.append(f"citas[{i}].texto_exacto: mínimo 12 caracteres")
            if cita.get("alcance") not in (
                None,
                "punto",
                "subpunto",
                "unidad",
                "catedra",
                "desconocido",
            ):
                errores.append(f"citas[{i}].alcance: fuera del contrato")
    return errores


def generar_profile(ruta: Path, perfiles_dir: Path | None = None) -> dict:
    """Lee el proyecto y devuelve fingerprint, perfil elegido y evidencia."""
    ruta = Path(ruta)
    extraido = leer_json(ruta / "work" / "extracted.json")
    meta_ruta = ruta / "proyecto.json"
    meta = leer_json(meta_ruta) if meta_ruta.is_file() else {}
    fuente = fuente_de_extraido(extraido, meta=meta)
    paginas = paginas_de_fuente(fuente)
    fp = fingerprint(paginas)
    directorio = perfiles_dir or Path(__file__).resolve().parents[2] / "profiles"
    try:
        catalogo = cargar_directorio(directorio)
    except (OSError, ValueError):
        catalogo = []
    perfil = elegir(fp, catalogo)
    return {
        "esquema": 1,
        "proyecto": meta.get("id") or ruta.name,
        "fecha": __import__("datetime").datetime.now(
            __import__("datetime").UTC
        ).isoformat(timespec="seconds"),
        "fingerprint": fp,
        "perfil": {
            "id": perfil.id if perfil else "sin_perfil",
            "version": perfil.version if perfil else None,
            "predicado": perfil.predicado if perfil else {},
            "reglas": perfil.reglas if perfil else {},
            "evidencia": perfil.evidencia if perfil else {},
        },
    }


def construir_paquete(ruta: Path, perfil: str | None = None) -> dict:
    """Arma el paquete .fenix desde parsed/extracted/proyecto sin inventar campos."""
    ruta = Path(ruta)
    meta_ruta = ruta / "proyecto.json"
    meta = leer_json(meta_ruta) if meta_ruta.is_file() else {}
    parsed = leer_json(ruta / "work" / "parsed.json")
    extraido = leer_json(ruta / "work" / "extracted.json")
    perfil_final = str(perfil or meta.get("perfil") or "teorico").strip().lower()
    if perfil_final not in PERFILES_PACIENTE:
        perfil_final = "teorico"
    fuentes: list[dict] = []
    for fuente in extraido.get("fuentes") or []:
        if not isinstance(fuente, dict):
            continue
        sha = _texto(fuente.get("sha256"))
        if not _SHA256.fullmatch(sha):
            archivo = ruta / "raw" / _texto(fuente.get("archivo"))
            if archivo.is_file():
                sha = hashlib.sha256(archivo.read_bytes()).hexdigest()
        paginas = int(fuente.get("paginas") or len(fuente.get("texto") or []) or 0)
        if paginas < 1:
            paginas = 1
        fuentes.append(
            {
                "id": _texto(fuente.get("id")) or f"F{len(fuentes) + 1:02d}",
                "archivo": _texto(fuente.get("archivo")),
                "sha256": sha,
                "paginas": paginas,
            }
        )
    citas_paquete: list[dict] = []
    ids_por_unidad: dict[str, list[str]] = {}
    for cita in parsed.get("citas") or []:
        if not isinstance(cita, dict):
            continue
        texto = _texto(cita.get("cruda") or cita.get("texto") or cita.get("titulo"))
        if len(texto) < 12:
            continue
        cid = _texto(cita.get("id")) or f"C{len(citas_paquete) + 1:04d}"
        pagina = cita.get("pagina")
        if not isinstance(pagina, int) or pagina < 1:
            pagina = 1
        alcance = cita.get("alcance_mapeo")
        if alcance not in ("punto", "unidad", "general"):
            alcance = None
        alcance_contrato = (
            "catedra" if alcance == "general" else alcance
        )
        item = {
            "id": cid,
            "fuente_id": _texto(cita.get("fuente_id")) or (fuentes[0]["id"] if fuentes else "F01"),
            "pagina": pagina,
            "texto_exacto": texto,
            "verificada": bool(cita.get("verificada", False)),
        }
        if alcance_contrato:
            item["alcance"] = alcance_contrato
        if isinstance(cita.get("alcance_nodo"), dict):
            item["alcance_nodo"] = cita["alcance_nodo"]
        if cita.get("punto") is not None:
            item["punto"] = cita["punto"]
        if isinstance(cita.get("puntos"), list):
            item["puntos"] = cita["puntos"]
        if cita.get("categoria") is not None:
            item["categoria"] = cita["categoria"]
        if cita.get("rotulo") is not None:
            item["rotulo"] = cita["rotulo"]
        citas_paquete.append(item)
        unidad = _texto(cita.get("unidad"))
        if unidad:
            ids_por_unidad.setdefault(unidad, []).append(cid)

    secciones: list[dict] = []
    for unidad in parsed.get("unidades") or []:
        if not isinstance(unidad, dict):
            continue
        numero = _texto(unidad.get("numero"))
        titulo = " ".join(
            parte
            for parte in (_texto(unidad.get("etiqueta")), _texto(unidad.get("titulo")))
            if parte
        ).strip()
        lineas = [str(unidad.get("cuerpo") or "").strip()]
        for punto in unidad.get("puntos") or []:
            if not isinstance(punto, dict):
                continue
            lineas.append(
                f"- {_texto(punto.get('codigo'))} {_texto(punto.get('titulo'))}".strip()
            )
            for sub in punto.get("subpuntos") or []:
                if isinstance(sub, dict):
                    lineas.append(
                        f"  - {_texto(sub.get('codigo'))} {_texto(sub.get('titulo'))}".strip()
                    )
        secciones.append(
            {
                "id": f"u-{numero}" if numero else f"u-{len(secciones) + 1}",
                "titulo": titulo or f"Unidad {numero or len(secciones) + 1}",
                "contenido_md": "\n".join(linea for linea in lineas if linea),
                "citas": list(ids_por_unidad.get(numero, [])),
            }
        )
    if not secciones:
        secciones.append(
            {
                "id": "general",
                "titulo": _texto(meta.get("catedra")) or "Documento",
                "contenido_md": "",
                "citas": [c["id"] for c in citas_paquete],
            }
        )
    paquete: dict = {
        "schema": SCHEMA_ID,
        "proyecto": {
            "id": _texto(meta.get("id")) or ruta.name,
            "catedra": _texto(meta.get("catedra")) or _texto(meta.get("id")) or ruta.name,
            "carrera": _texto(meta.get("carrera")),
            "perfil": perfil_final,
        },
        "perfil": perfil_final,
        "fuentes": fuentes,
        "secciones": secciones,
        "citas": citas_paquete,
        "bibliografia_general": list(parsed.get("bibliografia_general") or []),
        "tiene_general": bool(parsed.get("tiene_general", False)),
        "metadatos": parsed.get("metadatos") or {},
    }
    return paquete
