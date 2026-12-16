"""Corpus de evidencia offline: alinea plantillas humanas con líneas canónicas.

Módulo puro (salvo las funciones de construcción que escriben solo en el
directorio de evidencia). No modifica ``raw/``, ``verdad/``, ``parsed.json`` ni
``extracted.json``. Las features son deterministas y versionadas.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from .categorias import clave_categoria
from .fuentes import fuente_de_extraido
from .paths import escribir_json
from .verdad import normalizar_nivel_estructural, plantilla_apta_para_produccion

FEATURES_VERSION = 3
FEATURES = (
    "tamano_rel",
    "negrita",
    "mayusculas",
    "sangria_norm",
    "y_rel",
    "es_vineta",
    "palabras_norm",
    "largo_norm",
    "termina_conector",
    "termina_dos_puntos",
    "empieza_numeral",
    "empieza_minuscula",
    "contiene_anio",
    "contiene_rango_paginas",
    "contiene_comillas",
    "contiene_etiqueta",
    "en_bibliografia",
    "salto_pagina_previo",
    "cambio_estilo_previo",
    "linea_larga",
    "utilidad_contexto",
    "utilidad_secuencia",
)
EXPERTOS = ("citas", "contenidos", "macroestructura")
TIPOS_CONTENIDO = {"punto", "subpunto", "contenido"}
TIPOS_MACRO = {
    "unidad",
    "parte",
    "bloque",
    "bloque tematico",
    "modulo",
    "seccion",
    "capitulo",
    "eje",
    "bolilla",
    "nucleo",
    "guia",
}
_ANIO = re.compile(r"\b(?:18|19|20)\d{2}\b")
_RANGO = re.compile(
    r"\bpp?\.\s*\d+|\d+\s*[-–—]\s*\d+|\bcap(?:ítulo|itulo)?\.?\s*\d+",
    re.IGNORECASE,
)
_CONECTOR = re.compile(
    r"(?:\b(?:de|del|la|las|los|el|y|e|o|u|en|con|para|por|a|al|que)\s*[,;:]?$)",
    re.IGNORECASE,
)
_NUMERAL = re.compile(
    r"^\s*(?:\d{1,3}(?:\.\d{1,3})*[.)\-–—]?|[ivxlcdm]{1,5}[.)]|[a-z][.)]|[-–—•*·])\s+",
    re.IGNORECASE,
)
_ETIQUETA = re.compile(
    r"\b(?:unidad(?:\s+tematic[ao])?|bolilla|eje|bloque|m[óo]dulo|cap[íi]tulo|parte"
    r"|objetivos?|contenidos?|bibliograf[íi]a|referencias|lecturas?|cronograma"
    r"|evaluaci[óo]n|programa|fundamentaci[óo]n|trabajo\s+pr[áa]ctico|metodolog[íi]a)\b",
    re.IGNORECASE,
)
_BIB_HEADER = re.compile(
    r"^\s*(?:bibliograf[íi]a|referencias(?:\s+bibliogr[áa]ficas)?|lecturas"
    r"(?:\s+recomendadas|\s+obligatorias)?|fuentes)\b",
    re.IGNORECASE,
)


def normalizar(texto: object) -> str:
    plano = unicodedata.normalize("NFKD", str(texto or ""))
    plano = "".join(c for c in plano if not unicodedata.combining(c)).lower()
    plano = re.sub(r"[^a-z0-9]+", " ", plano)
    return " ".join(plano.split())


_MARCAS_ESTRUCTURA = {
    "unidad", "unidad tematica", "unidades", "unidades tematicas",
    "bolilla", "bolillas", "eje", "eje tematico", "ejes", "ejes tematicos",
    "nucleo", "nucleo problematico", "nucleos problematicos",
    "modulo", "modulos", "bloque", "bloques", "bloque tematico",
    "bloque curricular", "tema", "temas", "parte", "partes",
    "seccion", "secciones", "capitulo", "capitulos",
    "guia", "guia de aprendizaje", "guias de aprendizaje", "taller", "talleres",
}


def _sin_prefijo(texto: str) -> str:
    return normalizar(_NUMERAL.sub("", str(texto or ""), count=1))


def cue_estructural(
    texto: object, *, es_vineta: bool = False, en_bibliografia: bool = False
) -> str:
    """Pista estructural genérica de una línea (para aprender orden/secuencia).

    No es una prohibición: es una etiqueta de contexto que el experto de
    macroestructura usa para aprender ``si viene de X y ahora es Y entonces...``
    acumulando conteos por secuencia en el conjunto de entrenamiento.
    """
    bruto = str(texto or "")
    plano = normalizar(bruto)
    if not plano:
        return "vacia"
    if en_bibliografia or _BIB_HEADER.match(bruto):
        return "bibliografia"
    if plano in _MARCAS_ESTRUCTURA:
        return "marca_sola"
    if any(plano.startswith(marca + " ") for marca in _MARCAS_ESTRUCTURA):
        return "inicio_contenedor"
    if bruto.rstrip().endswith(":"):
        return "encabezado_dos_puntos"
    if _NUMERAL.match(bruto) or es_vineta:
        return "item"
    tokens = plano.split()
    letras = [c for c in bruto if c.isalpha()]
    mayusculas = sum(1 for c in letras if c.isupper()) / len(letras) if letras else 0.0
    if len(tokens) <= 5 and mayusculas >= 0.8:
        return "titulo_mayusculas"
    if len(tokens) <= 6:
        return "linea_corta"
    return "prosa"


def secuencias_estructura(lineas: list[dict]) -> list[str]:
    """Devuelve ``previa>actual`` por línea, en orden de lectura."""
    salida: list[str] = []
    previa = "inicio"
    en_bib = False
    for linea in lineas:
        texto = str(linea.get("texto") or "")
        if _BIB_HEADER.match(texto):
            en_bib = True
        elif re.match(r"^\s*(?:unidad|m[óo]dulo|parte|programa)\b", texto, re.IGNORECASE):
            en_bib = False
        actual = cue_estructural(
            texto,
            es_vineta=bool(linea.get("es_vineta")),
            en_bibliografia=en_bib,
        )
        salida.append(f"{previa}>{actual}")
        previa = actual
    return salida


def tipo_efectivo(tipo: object) -> str:
    valor = normalizar(tipo)
    for base in ("unidad", "punto", "subpunto", "contenido", "parte", "modulo", "bloque"):
        if valor == base or valor.startswith(base):
            return base if base != "modulo" else "modulo"
    return valor


def cargar_lineas_proyecto(ruta: Path) -> list[dict]:
    """Líneas de la fuente rectora desde work/lineas.json (solo lectura)."""
    lineas_ruta = Path(ruta) / "work" / "lineas.json"
    if not lineas_ruta.is_file():
        return []
    datos = json.loads(lineas_ruta.read_text(encoding="utf-8"))
    extracted_ruta = Path(ruta) / "work" / "extracted.json"
    extracted = (
        json.loads(extracted_ruta.read_text(encoding="utf-8"))
        if extracted_ruta.is_file()
        else {}
    )
    meta_ruta = Path(ruta) / "proyecto.json"
    meta = (
        json.loads(meta_ruta.read_text(encoding="utf-8"))
        if meta_ruta.is_file()
        else {}
    )
    fuente = fuente_de_extraido(extracted, meta=meta) if extracted else {}
    fuentes = datos.get("fuentes") or []
    elegida = None
    if fuente:
        for item in fuentes:
            if item.get("id") == fuente.get("id") or item.get("archivo") == fuente.get("archivo"):
                elegida = item
                break
    if elegida is None and fuentes:
        elegida = fuentes[0]
    lineas = list((elegida or {}).get("lineas") or [])
    for pos, linea in enumerate(lineas):
        linea.setdefault("indice", pos)
    return lineas


def _mediana(valores: list[float]) -> float:
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    medio = len(ordenados) // 2
    if len(ordenados) % 2:
        return ordenados[medio]
    return (ordenados[medio - 1] + ordenados[medio]) / 2


def features_documento(lineas: list[dict]) -> list[dict[str, float]]:
    """Matriz de features determinista por línea (orden fijo FEATURES)."""
    tamanos = [
        float(linea.get("tamano") or 0.0)
        for linea in lineas
        if float(linea.get("tamano") or 0.0) > 0
    ]
    mediana = _mediana(tamanos) or 1.0
    salida: list[dict[str, float]] = []
    en_bib = False
    for pos, linea in enumerate(lineas):
        texto = str(linea.get("texto") or "")
        if _BIB_HEADER.match(texto):
            en_bib = True
        elif re.match(r"^\s*(?:unidad|m[óo]dulo|parte|programa)\b", texto, re.IGNORECASE):
            en_bib = False
        letras = [c for c in texto if c.isalpha()]
        mayusculas = sum(1 for c in letras if c.isupper()) / len(letras) if letras else 0.0
        tamano = float(linea.get("tamano") or 0.0)
        previa = lineas[pos - 1] if pos > 0 else None
        prev_tam = float(previa.get("tamano") or 0.0) if previa else 0.0
        prev_neg = float(previa.get("negrita") or 0.0) if previa else 0.0
        salto_pagina = 1.0 if previa and previa.get("pagina") != linea.get("pagina") else 0.0
        negrita_actual = float(linea.get("negrita") or 0.0)
        cambio_estilo = (
            1.0
            if previa
            and (
                abs(tamano - prev_tam) > 0.75
                or abs(negrita_actual - prev_neg) > 0.5
            )
            else 0.0
        )
        alto = float(linea.get("alto_pagina") or 0.0) or 1.0
        valores = {
            "tamano_rel": min(tamano / mediana, 3.0) if tamano > 0 else 1.0,
            "negrita": float(linea.get("negrita") or 0.0),
            "mayusculas": round(mayusculas, 3),
            "sangria_norm": min(abs(float(linea.get("sangria") or 0.0)) / 50.0, 2.0),
            "y_rel": min(max(float(linea.get("y0") or 0.0) / alto, 0.0), 1.0),
            "es_vineta": 1.0 if linea.get("es_vineta") else 0.0,
            "palabras_norm": min(len(texto.split()) / 20.0, 2.0),
            "largo_norm": min(len(texto) / 120.0, 2.0),
            "termina_conector": 1.0 if _CONECTOR.search(texto.strip()) else 0.0,
            "termina_dos_puntos": 1.0 if texto.rstrip().endswith(":") else 0.0,
            "empieza_numeral": 1.0 if _NUMERAL.match(texto) else 0.0,
            "empieza_minuscula": 1.0 if texto.lstrip()[:1].islower() else 0.0,
            "contiene_anio": 1.0 if _ANIO.search(texto) else 0.0,
            "contiene_rango_paginas": 1.0 if _RANGO.search(texto) else 0.0,
            "contiene_comillas": 1.0 if any(q in texto for q in ('"', "“", "”", "«")) else 0.0,
            "contiene_etiqueta": 1.0 if _ETIQUETA.search(texto) else 0.0,
            "en_bibliografia": 1.0 if en_bib else 0.0,
            "salto_pagina_previo": salto_pagina,
            "cambio_estilo_previo": cambio_estilo,
            "linea_larga": 1.0 if len(texto) > 80 else 0.0,
            # Las utilidades de contexto y secuencia se completan en el
            # experto con los conteos aprendidos del train; 0.5 es neutro.
            "utilidad_contexto": 0.5,
            "utilidad_secuencia": 0.5,
        }
        salida.append({clave: round(float(valores[clave]), 4) for clave in FEATURES})
    return salida


def alinear_span(lineas: list[dict], texto: str, max_lineas: int = 4) -> dict | None:
    """Busca el span de líneas que contiene ``texto`` sin inventar ubicación."""
    objetivo = normalizar(texto)
    if not objetivo or not lineas:
        return None
    objetivo_payload = _sin_prefijo(texto)
    norm_lineas = [normalizar(linea.get("texto")) for linea in lineas]
    payload_lineas = [
        _sin_prefijo(str(linea.get("texto") or "")) for linea in lineas
    ]

    def _span(desde: int, hasta: int) -> dict:
        return {
            "pos_inicio": desde,
            "pos_fin": hasta,
            "linea_inicio": lineas[desde].get("indice", desde),
            "linea_fin": lineas[hasta].get("indice", hasta),
            "pagina": lineas[desde].get("pagina"),
            "estado": "ok",
        }

    for pos, norm in enumerate(norm_lineas):
        if norm == objetivo:
            return _span(pos, pos)
    for pos in range(len(lineas)):
        if (
            objetivo_payload
            and len(objetivo_payload) >= 8
            and payload_lineas[pos] == objetivo_payload
        ):
            return _span(pos, pos)
    for largo in range(2, max_lineas + 1):
        for pos in range(0, len(lineas) - largo + 1):
            union = " ".join(norm_lineas[pos : pos + largo])
            if union == objetivo:
                return _span(pos, pos + largo - 1)
    # Contención conservadora: solo si hay un único candidato razonable.
    candidatos: list[tuple[int, int, int]] = []
    if len(objetivo) >= 15:
        for pos, norm in enumerate(norm_lineas):
            if len(norm) >= 15 and (norm in objetivo or objetivo in norm):
                candidatos.append((pos, pos, min(len(norm), len(objetivo))))
    for largo in range(2, max_lineas + 1):
        if len(objetivo) < 20:
            break
        for pos in range(0, len(lineas) - largo + 1):
            union = " ".join(norm_lineas[pos : pos + largo])
            if len(union) >= 20 and (union in objetivo or objetivo in union):
                candidatos.append((pos, pos + largo - 1, min(len(union), len(objetivo))))
    if candidatos:
        mejor = max(candidatos, key=lambda c: c[2])
        if sum(1 for c in candidatos if c[2] == mejor[2]) == 1:
            span = _span(mejor[0], mejor[1])
            span["estado"] = "parcial"
            return span
    return None


def alinear_cita(lineas: list[dict], texto: str, max_lineas: int = 8) -> dict | None:
    """Alinea una cita por su inicio y la extiende por líneas contiguas."""
    objetivo = normalizar(texto)
    if not objetivo or not lineas:
        return None
    exacto = alinear_span(lineas, texto, max_lineas=min(max_lineas, 4))
    if exacto is not None:
        return exacto
    primeras = " ".join(objetivo.split()[:5])
    if len(primeras) < 12:
        return None
    for pos, linea in enumerate(lineas):
        norm = normalizar(linea.get("texto"))
        if not norm:
            continue
        if primeras in norm or norm.startswith(primeras) or norm[: len(primeras)] == primeras:
            fin = pos
            acumulado = norm
            while fin + 1 < len(lineas) and fin - pos + 1 < max_lineas:
                if len(acumulado) >= len(objetivo) and (
                    objetivo in acumulado or acumulado.startswith(objetivo)
                ):
                    break
                if lineas[fin + 1].get("pagina") != linea.get("pagina") and len(acumulado) >= 25:
                    break
                siguiente = normalizar(lineas[fin + 1].get("texto"))
                if not siguiente:
                    break
                acumulado = f"{acumulado} {siguiente}".strip()
                fin += 1
            return {
                "pos_inicio": pos,
                "pos_fin": fin,
                "linea_inicio": lineas[pos].get("indice", pos),
                "linea_fin": lineas[fin].get("indice", fin),
                "pagina": linea.get("pagina"),
                "estado": "ok" if objetivo in acumulado else "parcial",
            }
        if len(norm) >= 25 and norm in objetivo:
            return {
                "pos_inicio": pos,
                "pos_fin": pos,
                "linea_inicio": linea.get("indice", pos),
                "linea_fin": linea.get("indice", pos),
                "pagina": linea.get("pagina"),
                "estado": "parcial",
            }
    return None


def aplanar_nodos(verdad: dict) -> list[dict]:
    salida: list[dict] = []

    def recorrer(nodos: list, padre: str = "") -> None:
        for nodo in nodos or []:
            if not isinstance(nodo, dict):
                continue
            titulo = str(nodo.get("titulo") or "")
            salida.append(
                {
                    "id": nodo.get("id"),
                    "tipo": tipo_efectivo(nodo.get("tipo")),
                    "titulo": titulo,
                    "padre": padre,
                    "categoria_estructura": str(
                        nodo.get("categoria_estructura") or ""
                    ).strip(),
                }
            )
            recorrer(nodo.get("hijos") or [], str(nodo.get("id") or titulo))

    recorrer(verdad.get("nodos") or [])
    return salida


def _texto_citas(verdad: dict) -> list[dict]:
    salida: list[dict] = []

    def recorrer(nodos: list) -> None:
        for nodo in nodos or []:
            if not isinstance(nodo, dict):
                continue
            for cita in nodo.get("citas") or []:
                if isinstance(cita, dict):
                    salida.append(
                        {
                            "id": cita.get("id") or nodo.get("id"),
                            "texto": str(cita.get("texto") or cita.get("cruda") or ""),
                        }
                    )
            recorrer(nodo.get("hijos") or [])

    recorrer(verdad.get("nodos") or [])
    for cita in verdad.get("citas_generales") or []:
        if isinstance(cita, dict):
            salida.append(
                {
                    "id": cita.get("id") or "general",
                    "texto": str(cita.get("texto") or cita.get("cruda") or ""),
                }
            )
    return salida


def _anti_para_experto(tipo: str) -> str:
    valor = normalizar(tipo)
    if valor == "cita" or valor.startswith("cita"):
        return "citas"
    if valor in {"punto", "subpunto", "contenido"}:
        return "contenidos"
    return "macroestructura"


def construir_ejemplos_documento(
    *,
    doc_id: str,
    familia: str,
    split: str,
    verdad: dict,
    lineas: list[dict],
) -> tuple[list[dict], dict]:
    """Devuelve (registros, informe_alineacion) para un documento."""
    matrices = features_documento(lineas)
    secuencias = secuencias_estructura(lineas)
    registros: list[dict] = []
    positivos_por_experto: dict[str, set[int]] = defaultdict(set)
    positivos_meta: dict[str, dict[int, dict]] = defaultdict(dict)
    no_alineados: list[dict] = []
    conflictos: list[dict] = []
    contextos_estructura: list[tuple[int, str]] = []

    def _agregar_positivo(
        experto: str,
        span: dict | None,
        *,
        item_id: str | None,
        clase: str,
        origen: str,
        texto: str,
    ) -> None:
        if span is None:
            no_alineados.append(
                {"elemento": experto, "item_id": item_id, "texto": texto[:160], "origen": origen}
            )
            return
        for pos in range(span["pos_inicio"], span["pos_fin"] + 1):
            positivos_por_experto[experto].add(pos)
            positivos_meta[experto][pos] = {
                "span": span,
                "item_id": item_id,
                "clase": clase,
                "origen": origen,
                "texto": texto[:240],
            }

    def _registrar_contexto(span: dict | None, categoria: str) -> None:
        if span is None or not categoria:
            return
        contextos_estructura.append((span["pos_inicio"], clave_categoria(categoria)))

    # Positivos desde nodos de verdad.
    for nodo in aplanar_nodos(verdad):
        titulo = nodo["titulo"]
        if not titulo:
            continue
        tipo = nodo["tipo"]
        if tipo in TIPOS_CONTENIDO:
            experto = "contenidos"
        elif tipo in TIPOS_MACRO or tipo not in {"cita"}:
            experto = "macroestructura"
        else:
            continue
        span = alinear_span(lineas, titulo)
        _agregar_positivo(
            experto,
            span,
            item_id=nodo.get("id"),
            clase=tipo,
            origen="verdad",
            texto=titulo,
        )
        cat_est = str(nodo.get("categoria_estructura") or "").strip()
        if cat_est:
            # Doble categoría: la misma tarjeta también alimenta estructura.
            _agregar_positivo(
                "macroestructura",
                span,
                item_id=nodo.get("id"),
                clase=clave_categoria(cat_est),
                origen="verdad_estructura",
                texto=titulo,
            )
            _registrar_contexto(span, cat_est)

    # Positivos desde citas.
    for cita in _texto_citas(verdad):
        span = alinear_cita(lineas, cita["texto"])
        _agregar_positivo(
            "citas",
            span,
            item_id=cita.get("id"),
            clase="cita",
            origen="verdad",
            texto=cita["texto"],
        )

    # Positivos extra desde orden_corpus que no coinciden con un nodo ya visto.
    positivo_titulos_corpus = {
        normalizar(item["texto"])
        for experto in positivos_meta.values()
        for item in experto.values()
        if item["origen"] == "orden_corpus"
    }
    for item in verdad.get("orden_corpus") or []:
        nivel = ""
        if isinstance(item, str):
            texto = item.strip()
            pertenencia = ""
        elif isinstance(item, dict):
            texto = str(item.get("texto") or "").strip()
            pertenencia = normalizar(item.get("pertenencia"))
            categoria_estructural = str(
                item.get("categoria_estructura") or ""
            ).strip()
            nivel = (
                categoria_estructural
                or normalizar_nivel_estructural(item.get("nivel"))
            )
        else:
            continue
        if not texto:
            continue
        if normalizar(texto) in positivo_titulos_corpus:
            continue
        span = alinear_span(lineas, texto)
        if span is None:
            no_alineados.append(
                {
                    "elemento": "macroestructura",
                    "item_id": None,
                    "texto": texto[:160],
                    "origen": "orden_corpus",
                }
            )
            continue
        if nivel:
            # Las tarjetas estructurales alimentan el experto de
            # macroestructura con su categoría/nivel como clase.
            experto = "macroestructura"
            clase = clave_categoria(nivel) if categoria_estructural else nivel
            _registrar_contexto(span, nivel)
        else:
            experto = (
                "contenidos"
                if pertenencia in {"punto", "subpunto", "contenido"}
                else "macroestructura"
            )
            clase = pertenencia or "titulo_corpus"
        _agregar_positivo(
            experto,
            span,
            item_id=None,
            clase=clase,
            origen="orden_corpus",
            texto=texto,
        )

    # Anti-ejemplos: negativos duros (excluidos si chocan con un positivo).
    anti_registros: list[dict] = []
    for anti in verdad.get("anti_ejemplos") or []:
        if not isinstance(anti, dict):
            continue
        texto = str(anti.get("texto") or "").strip()
        if not texto:
            continue
        tipo = str(anti.get("tipo") or "otro")
        experto = _anti_para_experto(tipo)
        span = alinear_span(lineas, texto) or alinear_cita(lineas, texto)
        if span is None:
            no_alineados.append(
                {
                    "elemento": "anti_ejemplo",
                    "item_id": None,
                    "texto": texto[:160],
                    "origen": "anti_ejemplo",
                }
            )
            continue
        choca = any(
            pos in positivos_por_experto[experto]
            for pos in range(span["pos_inicio"], span["pos_fin"] + 1)
        )
        registro = {
            "experto": experto,
            "polaridad": "negativa",
            "origen": "anti_ejemplo",
            "linea_inicio": span["linea_inicio"],
            "linea_fin": span["linea_fin"],
            "pagina_inicio": span["pagina"],
            "item_id": None,
            "clase_elemento": tipo,
            "texto": texto[:240],
            "anti_ejemplo": {"tipo": tipo, "texto": texto[:240], "nota": anti.get("nota")},
            "estado_alineacion": "conflicto" if choca else "ok",
            "pos_inicio": span["pos_inicio"],
            "pos_fin": span["pos_fin"],
        }
        if choca:
            conflictos.append(
                {
                    "experto": experto,
                    "linea_inicio": span["linea_inicio"],
                    "texto": texto[:160],
                    "motivo": "anti_ejemplo_coincide_con_positivo",
                }
            )
        anti_registros.append(registro)

    # Contexto estructural por posición: la última categoría estructural
    # vigente en orden de lectura (para aprender utilidad de secciones).
    contexto_por_pos: list[str] = [""] * len(lineas)
    eventos = sorted(contextos_estructura, key=lambda par: par[0])
    indice_evento = 0
    contexto_actual = ""
    for pos in range(len(lineas)):
        while indice_evento < len(eventos) and eventos[indice_evento][0] <= pos:
            contexto_actual = eventos[indice_evento][1]
            indice_evento += 1
        contexto_por_pos[pos] = contexto_actual

    # Ejemplos por línea y experto: positivos + negativos de muestra no
    # etiquetados como positivos, más los anti-ejemplos alineados.
    anti_por_experto_linea = {
        (r["experto"], pos): r
        for r in anti_registros
        for pos in range(r["pos_inicio"], r["pos_fin"] + 1)
    }
    for experto in EXPERTOS:
        for pos, linea in enumerate(lineas):
            texto = str(linea.get("texto") or "")
            if not texto.strip():
                continue
            feature = matrices[pos]
            if pos in positivos_por_experto[experto]:
                meta = positivos_meta[experto][pos]
                registros.append(
                    {
                        "id": f"{doc_id}:{experto}:{pos}:positivo",
                        "doc_id": doc_id,
                        "familia": familia,
                        "split": split,
                        "experto": experto,
                        "polaridad": "positiva",
                        "origen": meta["origen"],
                        "linea_inicio": meta["span"]["linea_inicio"],
                        "linea_fin": meta["span"]["linea_fin"],
                        "pagina_inicio": meta["span"]["pagina"],
                        "item_id": meta["item_id"],
                        "clase_elemento": meta["clase"],
                        "texto": texto[:240],
                        "anti_ejemplo": None,
                        "estado_alineacion": meta["span"]["estado"],
                        "pos_inicio": pos,
                        "pos_fin": pos,
                        "caracteristicas": feature,
                        "contexto_estructura": contexto_por_pos[pos],
                    }
                )
            else:
                anti = anti_por_experto_linea.get((experto, pos))
                if anti is not None:
                    registros.append(
                        {
                            "id": f"{doc_id}:{experto}:{pos}:negativo",
                            "doc_id": doc_id,
                            "experto": experto,
                            "familia": familia,
                            "split": split,
                            "polaridad": "negativa",
                            "origen": "anti_ejemplo",
                            "linea_inicio": anti["linea_inicio"],
                            "linea_fin": anti["linea_fin"],
                            "pagina_inicio": anti["pagina_inicio"],
                            "item_id": None,
                            "clase_elemento": anti["clase_elemento"],
                            "texto": texto[:240],
                            "anti_ejemplo": anti["anti_ejemplo"],
                            "estado_alineacion": anti["estado_alineacion"],
                            "pos_inicio": pos,
                            "pos_fin": pos,
                            "caracteristicas": feature,
                        "contexto_estructura": contexto_por_pos[pos],
                        }
                    )
                else:
                    registros.append(
                        {
                            "id": f"{doc_id}:{experto}:{pos}:negativo",
                            "doc_id": doc_id,
                            "experto": experto,
                            "familia": familia,
                            "split": split,
                            "polaridad": "negativa",
                            "origen": "muestra",
                            "linea_inicio": linea.get("indice", pos),
                            "linea_fin": linea.get("indice", pos),
                            "pagina_inicio": linea.get("pagina"),
                            "item_id": None,
                            "clase_elemento": "no_es",
                            "texto": texto[:240],
                            "anti_ejemplo": None,
                            "estado_alineacion": "ok",
                            "pos_inicio": pos,
                            "pos_fin": pos,
                            "caracteristicas": feature,
                        "contexto_estructura": contexto_por_pos[pos],
                        }
                    )

    # Incluir registros anti-ejemplo que no coincidieron con una línea
    # (marcados no_alineado, excluidos de entrenamiento).
    for r in anti_registros:
        if r["estado_alineacion"] == "conflicto":
            registros.append(
                {
                    "id": f"{doc_id}:{r['experto']}:anti:{r['linea_inicio']}",
                    "doc_id": doc_id,
                    "familia": familia,
                    "split": split,
                    **{k: v for k, v in r.items() if k not in {"familia", "split"}},
                }
            )

    for registro in registros:
        pos = registro.get("pos_inicio")
        if isinstance(pos, int) and 0 <= pos < len(secuencias):
            registro["secuencia_estructura"] = secuencias[pos]

    informe = {
        "doc_id": doc_id,
        "familia": familia,
        "split": split,
        "lineas": len(lineas),
        "positivos": {
            experto: len(positivos_por_experto[experto]) for experto in EXPERTOS
        },
        "anti_ejemplos": len(anti_registros),
        "no_alineados": no_alineados,
        "conflictos": conflictos,
        "ejemplos": len(registros),
    }
    return registros, informe


def _hash_archivo(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def construir_corpus(
    home: Path,
    manifiesto_path: Path,
    salida: Path,
    *,
    fecha: str = "2026-12-15",
) -> dict:
    """Construye y escribe el corpus de evidencia (solo en ``salida``)."""
    meta = json.loads(Path(manifiesto_path).read_text(encoding="utf-8"))
    split_por_doc = {doc["proyecto"]: doc for doc in meta.get("documentos") or []}
    salida = Path(salida)
    (salida / "lineas").mkdir(parents=True, exist_ok=True)
    todos: list[dict] = []
    informes: list[dict] = []
    for doc_id in sorted(split_por_doc):
        info = split_por_doc[doc_id]
        proyecto = Path(home) / "proyectos" / doc_id
        verdad_ruta = proyecto / "verdad" / "verdad.json"
        if not verdad_ruta.is_file():
            continue
        verdad = json.loads(verdad_ruta.read_text(encoding="utf-8"))
        if not plantilla_apta_para_produccion(verdad):
            informes.append(
                {
                    "doc_id": doc_id,
                    "split": info.get("split"),
                    "error": "no_validada_por_humano",
                }
            )
            continue
        lineas = cargar_lineas_proyecto(proyecto)
        if not lineas:
            informes.append(
                {
                    "doc_id": doc_id,
                    "split": info.get("split"),
                    "error": "sin_lineas",
                }
            )
            continue
        escribir_json(
            salida / "lineas" / f"{doc_id}.json",
            {"doc_id": doc_id, "lineas": lineas},
        )
        registros, informe = construir_ejemplos_documento(
            doc_id=doc_id,
            familia=info.get("familia") or "",
            split=info.get("split") or "train",
            verdad=verdad,
            lineas=lineas,
        )
        informe["sha256_verdad"] = _hash_archivo(verdad_ruta)
        escribir_json(salida / f"alineacion_{doc_id}.json", informe)
        informes.append(informe)
        todos.extend(registros)

    with (salida / "ejemplos.jsonl").open("w", encoding="utf-8") as archivo:
        for registro in todos:
            archivo.write(json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n")

    conteo = Counter((r["experto"], r["polaridad"]) for r in todos)
    manifiesto = {
        "version": 1,
        "fecha": fecha,
        "features_version": FEATURES_VERSION,
        "features": list(FEATURES),
        "expertos": list(EXPERTOS),
        "documentos": {
            i["doc_id"]: {
                "split": i.get("split"),
                "familia": i.get("familia"),
                "lineas": i.get("lineas"),
                "positivos": i.get("positivos"),
                "anti_ejemplos": i.get("anti_ejemplos"),
                "no_alineados": len(i.get("no_alineados") or []),
                "conflictos": len(i.get("conflictos") or []),
                "error": i.get("error"),
            }
            for i in informes
        },
        "ejemplos": len(todos),
        "conteo": {
            f"{experto}:{polaridad}": cantidad
            for (experto, polaridad), cantidad in sorted(conteo.items())
        },
    }
    escribir_json(salida / "manifiesto.json", manifiesto)
    return manifiesto


def cargar_ejemplos(salida: Path) -> list[dict]:
    ruta = Path(salida) / "ejemplos.jsonl"
    if not ruta.is_file():
        return []
    return [json.loads(linea) for linea in ruta.read_text(encoding="utf-8").splitlines() if linea]
