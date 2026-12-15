# ruff: noqa: E501, E741
"""Auditores y validadores que puntúan los candidatos de parseo.

No eligen por “parece bonito”: miden cobertura de líneas, coherencia
estructural, plausibilidad de citas, señales de calidad y, si hay plantilla
humana, coincidencia exacta con ella. El candidato con mayor puntaje gana y
queda registrada la evidencia de cada auditor.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

_ANIO = re.compile(r"\b(?:18|19|20)\d{2}\b")


def _norm(texto: object) -> str:
    crudo = unicodedata.normalize("NFKD", str(texto or ""))
    crudo = "".join(c for c in crudo if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9áéíóúñ]+", " ", crudo.lower()).split())


def _lineas_no_vacias(paginas: list[dict]) -> list[str]:
    salida: list[str] = []
    for pagina in paginas or []:
        texto = pagina.get("texto") if isinstance(pagina, dict) else str(pagina)
        for linea in str(texto or "").splitlines():
            if linea.strip() and len(_norm(linea)) >= 12:
                salida.append(_norm(linea))
    return salida


def _cobertura(paginas: list[dict], resultado: dict) -> tuple[float, int]:
    try:
        from fenix_engine.parse import verificar_cobertura

        faltan = verificar_cobertura(paginas, resultado)
        total = max(1, sum(1 for p in paginas for l in str(p.get("texto", "")).splitlines() if l.strip()))
        return max(0.0, 1.0 - len(faltan) / total), len(faltan)
    except Exception:  # noqa: BLE001
        lineas = _lineas_no_vacias(paginas)
        if not lineas:
            return 1.0, 0
        texto = _norm(
            " ".join(
                str(v)
                for clave, valor in _aplanar(resultado)
                if isinstance(valor, str)
                for v in [valor]
            )
        )
        faltan = sum(1 for linea in lineas if linea not in texto)
        return 1.0 - faltan / len(lineas), faltan


def _aplanar(obj, ruta: str = ""):
    if isinstance(obj, dict):
        for clave, valor in obj.items():
            yield from _aplanar(valor, f"{ruta}.{clave}" if ruta else str(clave))
    elif isinstance(obj, list):
        for indice, valor in enumerate(obj):
            yield from _aplanar(valor, f"{ruta}[{indice}]")
    else:
        yield ruta, obj


def _metricas_citas(citas: list[dict]) -> dict:
    total = len(citas)
    validas = 0
    fusionadas = 0
    cortas = 0
    anios_multiples = 0
    textos = []
    for cita in citas:
        texto = str(cita.get("cruda") or cita.get("texto") or "")
        textos.append(_norm(texto))
        if len(texto) < 20:
            cortas += 1
        anios = _ANIO.findall(texto)
        if len(anios) > 2:
            anios_multiples += 1
        if len(texto) > 1200:
            fusionadas += 1
        autor = re.search(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+,\s+[A-ZÁÉÍÓÚÑ]", texto)
        if (
            20 <= len(texto) <= 1200
            and (anios or autor)
            and not re.match(r"^\d+(?:\.\d+)*$", texto)
        ):
            validas += 1
    repetidas = sum(v - 1 for v in Counter(t for t in textos if t).values() if v > 1)
    return {
        "total": total,
        "validas": validas,
        "cortas": cortas,
        "fusionadas": fusionadas,
        "anios_multiples": anios_multiples,
        "repetidas": repetidas,
    }


def _metricas_nodos(resultado: dict) -> dict:
    unidades = resultado.get("unidades") or []
    puntos = [p for u in unidades for p in (u.get("puntos") or [])]
    subpuntos = [s for p in puntos for s in (p.get("subpuntos") or [])]
    titulos = [_norm(u.get("titulo") or "") for u in unidades]
    titulos_puntos = [_norm(p.get("titulo") or "") for p in puntos]
    copias = sum(
        1
        for p in puntos
        for u in unidades
        if _norm(p.get("titulo") or "") == _norm(u.get("titulo") or "")
    )
    vacios = sum(1 for t in titulos + titulos_puntos if len(t) < 3)
    duplicados = sum(v - 1 for v in Counter(t for t in titulos if t).values() if v > 1)
    return {
        "unidades": len(unidades),
        "puntos": len(puntos),
        "subpuntos": len(subpuntos),
        "titulos_vacios": vacios,
        "puntos_copia_unidad": copias,
        "unidades_duplicadas": duplicados,
    }


def _coincidencia_plantilla(verdad: dict, resultado: dict) -> float | None:
    if not isinstance(verdad, dict):
        return None
    try:
        from fenix_engine.verdad import comparar_detallado

        detalle = comparar_detallado(verdad, resultado)
    except Exception:  # noqa: BLE001
        return None
    total = 0
    coinciden = 0
    for fila in detalle.get("tabla") or []:
        if not fila.get("modelado", True):
            continue
        plantilla = int(fila.get("plantilla") or 0)
        total += plantilla
        coinciden += int(fila.get("coinciden") or 0)
    return coinciden / total if total else None


def auditar(
    paginas: list[dict],
    resultado: dict,
    verdad: dict | None = None,
    features: dict[str, float] | None = None,
) -> dict:
    """Devuelve puntaje 0..1 y desglose por auditor."""
    features = features or {}
    cobertura, faltan = _cobertura(paginas, resultado)
    nodos = _metricas_nodos(resultado)
    citas = _metricas_citas(list(resultado.get("citas") or []))
    calidad = (resultado.get("calidad") or {}).get("nivel") or ""

    unidades = resultado.get("unidades") or []
    unidades_con_puntos = sum(
        1 for u in unidades if len(u.get("puntos") or []) > 0
    )
    fraccion_con_puntos = unidades_con_puntos / max(1, len(unidades))
    estructura = 0.0
    if nodos["unidades"] > 0:
        estructura += 0.22
    if nodos["puntos"] > 0:
        estructura += 0.18
    estructura += 0.18 * fraccion_con_puntos
    estructura += 0.20 * max(
        0.0, 1.0 - nodos["titulos_vacios"] / max(1, nodos["unidades"] + nodos["puntos"])
    )
    # Un resultado que inventa decenas de unidades (una por línea) no es
    # creíble: penaliza la sobre-división y las unidades sin puntos.
    max_unidades = max(25, len(paginas) * 4)
    if len(unidades) > max_unidades:
        estructura -= min(0.35, 0.15 * (len(unidades) - max_unidades) / max(1, max_unidades))
    if len(unidades) > 3 and fraccion_con_puntos < 0.5:
        estructura -= 0.15
    if nodos["puntos_copia_unidad"]:
        estructura -= 0.25 * min(1.0, nodos["puntos_copia_unidad"] / max(1, nodos["puntos"]))
    if nodos["unidades_duplicadas"]:
        estructura -= 0.10 * min(1.0, nodos["unidades_duplicadas"] / max(1, nodos["unidades"]))
    if features.get("cuenta_unidad", 0) > 0.05 and nodos["unidades"] == 0:
        estructura -= 0.35
    if features.get("cuenta_bolilla", 0) > 0.05 and nodos["unidades"] == 0:
        estructura -= 0.25
    estructura = max(0.0, min(1.0, estructura))

    citas_score = 0.5
    if citas["total"]:
        validas = citas["validas"] / citas["total"]
        citas_score = validas
        citas_score -= 0.15 * min(1.0, (citas["fusionadas"] + citas["anios_multiples"]) / citas["total"])
        citas_score -= 0.05 * min(1.0, citas["repetidas"] / citas["total"])
    elif features.get("cuenta_bibliografia", 0) > 0.05 or features.get("cuenta_anexo", 0) > 0.03:
        citas_score = 0.0
    citas_score = max(0.0, min(1.0, citas_score))

    # Demasiadas citas para el tamaño del documento = líneas de prosa
    # convertidas en bibliografía.
    max_citas = max(12, len(paginas) * 12)
    if citas["total"] > max_citas:
        citas_score = max(0.0, citas_score - 0.20)
    cobertura = max(0.0, min(1.0, cobertura))
    calidad_score = {"ok": 1.0, "dudoso": 0.55, "fallido": 0.0}.get(calidad, 0.5)
    plantilla = _coincidencia_plantilla(verdad, resultado) if verdad is not None else None

    if plantilla is not None:
        puntaje = 0.55 * plantilla + 0.15 * cobertura + 0.15 * estructura + 0.10 * citas_score + 0.05 * calidad_score
    else:
        puntaje = 0.30 * cobertura + 0.35 * estructura + 0.25 * citas_score + 0.10 * calidad_score
    puntaje = round(max(0.0, min(1.0, puntaje)), 4)
    return {
        "puntaje": puntaje,
        "plantilla": None if plantilla is None else round(plantilla, 4),
        "cobertura": round(cobertura, 4),
        "lineas_faltantes": faltan,
        "estructura": round(estructura, 4),
        "citas": round(citas_score, 4),
        "calidad": round(calidad_score, 4),
        "metricas_nodos": nodos,
        "metricas_citas": citas,
    }


def seleccionar(candidatos: list, auditorias: list[dict]) -> dict:
    """Elige el candidato con mayor puntaje; registra margen y ranking."""
    if not candidatos:
        raise ValueError("no hay candidatos")
    orden = sorted(
        range(len(candidatos)),
        key=lambda i: (float(auditorias[i].get("puntaje") or 0.0), -i),
        reverse=True,
    )
    mejor = orden[0]
    margen = 0.0
    if len(orden) > 1:
        margen = float(auditorias[orden[0]]["puntaje"]) - float(auditorias[orden[1]]["puntaje"])
    nombre = getattr(candidatos[mejor], "nombre", str(mejor))
    return {
        "indice": mejor,
        "nombre": nombre,
        "puntaje": auditorias[mejor].get("puntaje"),
        "margen": round(margen, 4),
        "ranking": [
            {
                "nombre": getattr(candidatos[i], "nombre", str(i)),
                "puntaje": auditorias[i].get("puntaje"),
            }
            for i in orden
        ],
    }
