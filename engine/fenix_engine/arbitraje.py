# ruff: noqa: E501
"""Justificación, arbitraje y aprendizaje del validador de plantillas.

El validador determinista (``fiscal``) propone hallazgos. Este módulo:

1. **Justifica** cada hallazgo con la regla que lo disparó, el texto de la
   plantilla, la página/línea del documento y una pregunta concreta.
2. **Arbitra** con el pool de proveedores IA opcional cuando el hallazgo es
   dudoso. La IA solo clasifica (real / falso_positivo / dudoso); si alega
   falso positivo debe citar textualmente un fragmento que exista en el
   documento. Nunca modifica la plantilla ni borra hallazgos por sí sola.
3. **Aprende** de las marcas humanas ``provenance.revision``: mide qué falsos
   positivos históricos siguen vigentes y qué reglas los producían, y guarda
   una política auditable. El aprendizaje no puede convertir un error real en
   luz verde: solo prioriza el arbitraje y documenta reglas a corregir.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import fiscal, proveedores

_REGLAS = {
    "duplicado_exacto": (
        "Dos títulos o citas normalizados son idénticos dentro del mismo "
        "contenedor y el documento no los repite tantas veces."
    ),
    "duplicado_casi": (
        "Dos títulos o citas del mismo contenedor se parecen ≥92 % sin ser "
        "idénticos; puede ser una variante legítima o una copia editada."
    ),
    "no_aparece_en_documento": (
        "El texto de la plantilla no se encontró en el documento extraído ni "
        "con tolerancia de espacios, cortes de línea o similitud ≥90 %."
    ),
    "pertenencia_inexistente": (
        "La cita declara pertenecer a un nodo cuyo id no existe en la plantilla."
    ),
    "categoria_invalida": (
        "El tipo de nodo o la categoría de cita está vacío o no figura en la "
        "lista permitida ni en el texto del documento."
    ),
    "titulo_truncado": (
        "El título termina en un conector (y, de, para...) y parece cortado."
    ),
    "jerarquia_rara": (
        "La jerarquía tiene una relación invertida o un nodo contenedor vacío."
    ),
    "metadato_contradictorio": (
        "Un metadato de la plantilla contradice otro metadato o un año "
        "declarado explícitamente en el documento."
    ),
}

_SYSTEM_PROMPT = (
    "Sos un árbitro documental del validador de plantillas académicas. "
    "Recibís un hallazgo concreto, el texto exacto de la plantilla y un "
    "fragmento del documento con página y línea. Tu única tarea es clasificar "
    "ese hallazgo puntual. Reglas obligatorias: 1) No inventes datos ni citas. "
    "2) Si respondés falso_positivo debés citar en cita_documento un fragmento "
    "textual que exista en el documento provisto y que demuestre que la "
    "plantilla tiene razón o que la diferencia es legítima (palabra partida, "
    "cambio de línea/página, OCR, variante del programa). 3) Si el documento "
    "contradice la plantilla o no ofrece prueba concluyente, respondé dudoso "
    "o real según corresponda. 4) El documento manda sobre suposiciones; la "
    "plantilla no se modifica. 5) Respondé SOLO JSON válido con exactamente "
    'estas claves: {"veredicto":"real|falso_positivo|dudoso",'
    '"confianza":0.0,"motivo":"texto breve","cita_documento":"texto textual o vacío"}.'
)


def _home(base: str | Path | None = None) -> Path:
    if base is not None:
        return Path(base).expanduser()
    return Path(
        os.environ.get("FENIX_HOME") or Path.home() / ".fenix-academico"
    ).expanduser()


def _compacto(texto: Any) -> str:
    return fiscal._compacto(fiscal.normalizar(texto))


def _lineas(pagina: dict) -> list[str]:
    return [linea for linea in fiscal._texto_pagina(pagina).splitlines() if linea.strip()]


def _numero_pagina(pagina: dict, indice: int) -> int:
    valor = pagina.get("pagina")
    try:
        return int(valor)
    except (TypeError, ValueError):
        return indice + 1


def ubicar_evidencia(
    hallazgo: dict, paginas: list[dict] | None
) -> dict:
    """Ubica la página y línea del documento más cercana al hallazgo."""
    paginas = list(paginas or [])
    if not paginas:
        return {"pagina": None, "linea": None, "texto": "", "contexto": ""}
    indice = hallazgo.get("pagina")
    candidatas: list[tuple[int, dict]] = []
    if isinstance(indice, int) and 0 <= indice < len(paginas):
        candidatas = [(indice, paginas[indice])]
    else:
        candidatas = list(enumerate(paginas))
    objetivo = (
        hallazgo.get("en_documento")
        or hallazgo.get("evidencia")
        or hallazgo.get("buscado")
        or ""
    )
    palabras_objetivo = {
        palabra
        for palabra in fiscal._PALABRA.findall(str(objetivo).lower())
        if len(palabra) >= 4
    }
    mejor: tuple[int, int, int, int, int, str, list[str]] | None = None
    for pos, pagina in candidatas:
        lineas = _lineas(pagina)
        for numero, linea in enumerate(lineas, 1):
            tokens = set(fiscal._PALABRA.findall(linea.lower()))
            comunes = len(tokens & palabras_objetivo)
            texto_norm = fiscal._plano(linea)
            compacto_objetivo = fiscal._compacto(objetivo)
            compacto_linea = fiscal._compacto(linea)
            contiene = bool(objetivo) and bool(compacto_objetivo) and (
                compacto_objetivo in compacto_linea
                or compacto_objetivo[:60] in compacto_linea
            )
            puntaje = (1 if contiene else 0, comunes, -numero)
            if mejor is None or puntaje > (mejor[0], mejor[1], -mejor[3]):
                mejor = (
                    puntaje[0],
                    puntaje[1],
                    pos,
                    numero,
                    pos,
                    texto_norm,
                    lineas,
                )
    if mejor is None or (mejor[0] == 0 and mejor[1] == 0 and not objetivo):
        pagina = paginas[0]
        lineas = _lineas(pagina)
        texto = fiscal._plano(lineas[0]) if lineas else ""
        contexto = fiscal._plano(" ".join(lineas[:3]))
        return {
            "pagina": _numero_pagina(pagina, 0),
            "linea": 1 if lineas else None,
            "texto": texto,
            "contexto": contexto,
        }
    _, _, pos, numero, _, texto, lineas = mejor
    pagina = paginas[pos]
    contexto = " ".join(lineas[max(0, numero - 2) : numero + 2])
    return {
        "pagina": _numero_pagina(pagina, pos),
        "linea": numero,
        "texto": texto,
        "contexto": fiscal._plano(contexto),
    }


def _similitud_texto(a: str, b: str) -> float:
    ca, cb = _compacto(a), _compacto(b)
    if not ca or not cb:
        return 0.0
    if ca in cb or cb in ca:
        return 1.0
    sin_a, sin_b = ca.replace(" ", ""), cb.replace(" ", "")
    if sin_a and sin_b and (sin_a in sin_b or sin_b in sin_a):
        return 1.0
    return SequenceMatcher(None, ca, cb, autojunk=False).ratio()


def _pregunta(codigo: str, hallazgo: dict, doc: dict) -> str:
    items = [
        str(item.get("texto") or "")
        for item in hallazgo.get("items") or []
        if isinstance(item, dict)
    ]
    texto = " / ".join(t for t in items if t) or str(hallazgo.get("mensaje") or "")
    contexto = str(hallazgo.get("contexto") or "")
    if codigo == "no_aparece_en_documento":
        return (
            f"En la página {doc.get('pagina')} línea {doc.get('linea')} el documento dice: "
            f"«{doc.get('texto') or doc.get('contexto')}». La plantilla (contexto {contexto}) tiene: "
            f"«{texto}». ¿Son la misma cosa (aunque cambie una palabra, esté partida entre líneas "
            "o páginas, o haya error de OCR), o el documento realmente no contiene ese texto? "
            "Si son la misma, citá textualmente el fragmento del documento que lo demuestra."
        )
    if codigo == "duplicado_exacto":
        return (
            f"La plantilla repite {len(items)} veces el mismo texto en {contexto}: «{texto}». "
            "El documento provisto ¿contiene esa repetición literal en esa sección (es un "
            "duplicado del programa) o la plantilla lo copió de más?"
        )
    if codigo == "duplicado_casi":
        return (
            f"En {contexto} la plantilla tiene textos casi iguales: «{texto}». ¿El documento "
            "los trae así (dos variantes reales) o son la misma entrada escrita dos veces?"
        )
    if codigo == "categoria_invalida":
        return (
            f"La plantilla usa el tipo/categoría «{texto}» en {contexto}. ¿El documento usa ese "
            "mismo nombre o formato de núcleo/categoría, o es un nombre inventado o vacío?"
        )
    if codigo == "metadato_contradictorio":
        return (
            f"El hallazgo dice: «{hallazgo.get('mensaje')}». La evidencia del documento en la "
            f"página {doc.get('pagina')} línea {doc.get('linea')} es: «{doc.get('texto')}». "
            "¿Ese año/declaración es realmente un metadato del programa o pertenece a una cita "
            "bibliográfica o texto secundario?"
        )
    return (
        f"Revisá este hallazgo ({codigo}) en {contexto}. Plantilla: «{texto}». Documento, página "
        f"{doc.get('pagina')} línea {doc.get('linea')}: «{doc.get('texto')}». ¿El hallazgo es real, "
        "falso positivo o dudoso? Si es falso positivo, citá textualmente el documento."
    )


def _contar_en_documento(texto: str, paginas: list[dict] | None) -> int:
    if not paginas:
        return 0
    consulta = _compacto(texto).replace(" ", "")
    if not consulta:
        return 0
    total = "".join(
        fiscal._compacto(fiscal._texto_pagina(pagina)).replace(" ", "")
        for pagina in paginas
    )
    return total.count(consulta)


def justificar(
    hallazgo: dict,
    verdad: dict | None = None,
    paginas: list[dict] | None = None,
) -> dict:
    """Explica un hallazgo y propone una pregunta puntual para arbitrar."""
    del verdad  # reservado para futuras verificaciones cruzadas; no muta nada
    codigo = str(hallazgo.get("codigo") or "")
    doc = ubicar_evidencia(hallazgo, paginas)
    items = [
        str(item.get("texto") or "")
        for item in hallazgo.get("items") or []
        if isinstance(item, dict)
    ]
    texto_plantilla = " / ".join(t for t in items if t)
    mensaje = str(hallazgo.get("mensaje") or "")
    evidencia = str(hallazgo.get("evidencia") or "")
    confianza = 0.6
    veredicto = "dudoso"
    if codigo == "no_aparece_en_documento":
        busca = str(hallazgo.get("buscado") or texto_plantilla or evidencia)
        compara = str(hallazgo.get("en_documento") or doc.get("texto") or "")
        ratio = _similitud_texto(busca, compara)
        confianza = round(max(0.05, min(0.99, 1.0 - ratio)), 3)
        veredicto = "dudoso" if ratio >= 0.55 else "real_probable"
        motivo = (
            f"El texto de la plantilla no coincide con el documento. Mejor parecido "
            f"{ratio:.0%} en página {doc.get('pagina')} línea {doc.get('linea')}: "
            f"«{str(doc.get('texto') or evidencia)[:160]}»."
        )
    elif codigo == "duplicado_exacto":
        n = max(1, len(items))
        veces = _contar_en_documento(texto_plantilla or evidencia, paginas)
        if paginas and veces >= n:
            veredicto = "falso_positivo_probable"
            confianza = 0.9
            motivo = (
                f"La plantilla repite el texto {n} veces y el documento también lo "
                f"contiene {veces} veces: la repetición está en el programa."
            )
        else:
            veredicto = "dudoso" if paginas else "real_probable"
            confianza = 0.55 if paginas else 0.75
            motivo = (
                f"La plantilla repite el texto {n} veces; en el documento se contó "
                f"{veces} vez/veces. Puede ser un duplicado real de la plantilla."
            )
    elif codigo == "duplicado_casi":
        veredicto = "dudoso"
        confianza = 0.5
        motivo = "Los textos son muy parecidos; hace falta decidir si son variantes legítimas del programa."
    elif codigo == "categoria_invalida":
        documento_txt = " ".join(
            fiscal._compacto(fiscal._texto_pagina(p)) for p in (paginas or [])
        )
        tipo_o_cat = ""
        if items:
            tipo_o_cat = _compacto(items[0])
        # El texto del ítem es el título, no el tipo; se busca en el mensaje.
        if paginas and any(
            palabra in documento_txt
            for palabra in ("tipo", "categoria", "nucleo", "eje", "contenido")
        ):
            veredicto = "dudoso"
            confianza = 0.5
            motivo = (
                "La categoría no está en la lista; el documento puede usar un nombre "
                f"propio de núcleo/categoría. {('Tipo declarado en el mensaje: ' + mensaje[:120]) if mensaje else ''}"
            )
        else:
            veredicto = "real_probable" if not paginas or tipo_o_cat else "dudoso"
            confianza = 0.65
            motivo = mensaje or "La categoría está vacía o fuera de la lista."
    elif codigo == "metadato_contradictorio":
        linea = str(doc.get("texto") or "").lower()
        if re.search(r"\b(?:ed\.|edit\.|editorial|isbn|pp\.|pag\.|disponible)\b", linea):
            veredicto = "falso_positivo_probable"
            confianza = 0.85
            motivo = (
                "El año que aparece en la evidencia pertenece a una cita bibliográfica, "
                "no a un metadato del programa."
            )
        else:
            veredicto = "dudoso"
            confianza = 0.5
            motivo = mensaje or "El metadato y el documento no coinciden."
    elif codigo in {"titulo_truncado", "jerarquia_rara", "pertenencia_inexistente"}:
        veredicto = "real_probable"
        confianza = 0.85
        motivo = mensaje or f"El hallazgo {codigo} se deduce de la estructura de la plantilla."
    else:
        motivo = mensaje or f"El hallazgo {codigo} requiere revisión humana."
    return {
        "codigo": codigo,
        "regla": _REGLAS.get(codigo, "Regla del validador."),
        "mensaje": mensaje,
        "evidencia_plantilla": texto_plantilla or evidencia,
        "items": items,
        "evidencia_documento": doc,
        "veredicto_determinista": veredicto,
        "confianza_determinista": confianza,
        "motivo": motivo,
        "pregunta": _pregunta(codigo, hallazgo, doc),
        "puede_arbitrar_ia": True,
        "limite": (
            "La justificación y el árbitro IA no corrigen ni borran la plantilla; "
            "solo explican el hallazgo y, si hay prueba documental textual, "
            "permiten marcarlo como falso positivo con motivo."
        ),
    }


def _parsear_json(texto: str) -> dict:
    texto = (texto or "").strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        if texto.lower().startswith("json"):
            texto = texto[4:]
    inicio = texto.find("{")
    fin = texto.rfind("}")
    if inicio >= 0 and fin > inicio:
        texto = texto[inicio : fin + 1]
    datos = json.loads(texto)
    return datos if isinstance(datos, dict) else {}


def _texto_documento(paginas: list[dict] | None) -> str:
    if not paginas:
        return ""
    return "".join(
        fiscal._compacto(fiscal._texto_pagina(pagina)).replace(" ", "")
        for pagina in paginas
    )


def _cita_en_documento(cita: str, paginas: list[dict] | None) -> bool:
    consulta = _compacto(cita).replace(" ", "")
    if not consulta or len(consulta) < 8:
        return False
    return consulta in _texto_documento(paginas)


def arbitrar_ia(
    hallazgo: dict,
    verdad: dict | None,
    paginas: list[dict] | None,
    *,
    justificacion: dict | None = None,
    cache_dir: str | Path | None = None,
    solo_proveedor: str | None = None,
) -> dict:
    """Pide al pool IA que clasifique un hallazgo puntual y valide su cita."""
    just = justificacion or justificar(hallazgo, verdad, paginas)
    payload = {
        "hallazgo": {
            "codigo": hallazgo.get("codigo"),
            "severidad": hallazgo.get("severidad"),
            "contexto": hallazgo.get("contexto"),
            "mensaje": hallazgo.get("mensaje"),
            "items": just.get("items") or [],
            "buscado": hallazgo.get("buscado") or just.get("evidencia_plantilla"),
            "en_documento": hallazgo.get("en_documento"),
        },
        "evidencia_documento": just.get("evidencia_documento"),
        "pregunta": just.get("pregunta"),
    }
    datos = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    clave = hashlib.sha256(datos.encode("utf-8")).hexdigest()[:24]
    directorio = (
        Path(cache_dir)
        if cache_dir is not None
        else _home() / "validacion" / "cache"
    )
    directorio.mkdir(parents=True, exist_ok=True)
    ruta = directorio / f"arbitraje_{clave}.json"
    if ruta.is_file():
        try:
            cacheado = json.loads(ruta.read_text(encoding="utf-8"))
            if isinstance(cacheado, dict) and cacheado.get("veredicto"):
                cacheado["_cache"] = True
                return cacheado
        except (OSError, ValueError):
            pass
    respuesta = proveedores.chat(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": datos},
        ],
        timeout=45,
        solo_proveedor=solo_proveedor,
        max_tokens=450,
    )
    if not respuesta:
        return {
            "veredicto": "dudoso",
            "confianza": 0.0,
            "motivo": "Sin proveedor IA disponible; se conserva la justificación determinista.",
            "cita_documento": "",
            "_ia": False,
            "_verificado": False,
        }
    try:
        bruto = _parsear_json(str(respuesta.get("texto") or ""))
    except (ValueError, TypeError):
        bruto = {}
    veredicto = str(bruto.get("veredicto") or "dudoso").strip().lower()
    if veredicto not in {"real", "falso_positivo", "dudoso"}:
        veredicto = "dudoso"
    try:
        confianza = float(bruto.get("confianza", 0.0))
    except (TypeError, ValueError):
        confianza = 0.0
    confianza = max(0.0, min(1.0, confianza))
    motivo = str(bruto.get("motivo") or "").strip()[:600]
    cita = str(bruto.get("cita_documento") or "").strip()
    verificado = True
    if veredicto == "falso_positivo":
        if not cita or not _cita_en_documento(cita, paginas):
            veredicto = "dudoso"
            confianza = min(confianza, 0.4)
            motivo = (
                (motivo + " " if motivo else "")
                + "[Se descartó falso_positivo: la cita textual no se verificó en el documento.]"
            ).strip()
            verificado = False
    elif cita and not _cita_en_documento(cita, paginas):
        veredicto = "dudoso"
        confianza = min(confianza, 0.4)
        motivo = (
            (motivo + " " if motivo else "")
            + "[La cita textual del árbitro no se verificó en el documento.]"
        ).strip()
        verificado = False
    salida = {
        "veredicto": veredicto,
        "confianza": confianza,
        "motivo": motivo or "Sin motivo provisto por el árbitro.",
        "cita_documento": cita,
        "_ia": True,
        "_verificado": verificado,
        "_proveedor": respuesta.get("proveedor"),
        "_modelo": respuesta.get("modelo"),
    }
    try:
        ruta.write_text(
            json.dumps(salida, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    return salida


def auditar(
    verdad: dict,
    paginas: list[dict] | None = None,
    *,
    usar_ia: bool = False,
    solo_proveedor: str | None = None,
    cache_dir: str | Path | None = None,
    politica: dict | None = None,
) -> dict:
    """Devuelve hallazgos justificados (y arbitrados con IA si se pide)."""
    hallazgos = fiscal.revisar(verdad, paginas)
    prioridad = {}
    if isinstance(politica, dict):
        prioridad = politica.get("prioridad_arbitraje") or {}
    entradas: list[dict] = []
    for hallazgo in hallazgos:
        just = justificar(hallazgo, verdad, paginas)
        codigo = str(hallazgo.get("codigo") or "")
        just["prioridad_arbitraje"] = float(prioridad.get(codigo, 0.5 if just["veredicto_determinista"] == "dudoso" else 0.0))
        entrada = {
            "clave": fiscal.clave_hallazgo(hallazgo),
            "hallazgo": hallazgo,
            "justificacion": just,
        }
        if usar_ia:
            entrada["arbitraje_ia"] = arbitrar_ia(
                hallazgo,
                verdad,
                paginas,
                justificacion=just,
                cache_dir=cache_dir,
                solo_proveedor=solo_proveedor,
            )
        entradas.append(entrada)
    resumen = {
        "total": len(entradas),
        "por_codigo": {},
        "deterministas": {},
        "ia": {},
    }
    for entrada in entradas:
        codigo = str(entrada["hallazgo"].get("codigo") or "?")
        resumen["por_codigo"][codigo] = resumen["por_codigo"].get(codigo, 0) + 1
        veredicto = entrada["justificacion"]["veredicto_determinista"]
        resumen["deterministas"][veredicto] = (
            resumen["deterministas"].get(veredicto, 0) + 1
        )
        if "arbitraje_ia" in entrada:
            v = str(entrada["arbitraje_ia"].get("veredicto") or "dudoso")
            resumen["ia"][v] = resumen["ia"].get(v, 0) + 1
    return {"hallazgos": entradas, "resumen": resumen}


def aprender_de_revisiones(
    home: str | Path | None = None,
    *,
    guardar: bool = True,
) -> dict:
    """Mide los falsos positivos marcados por la usuaria contra las reglas actuales.

    Las marcas viven en ``provenance.revision`` de cada verdad. No modifica
    ninguna plantilla: solo escribe una política auditable en
    ``$FENIX_HOME/aprendizaje/politica_validador.json``.
    """
    base = _home(home)
    proyectos = base / "proyectos"
    total_marcados = 0
    vigentes = 0
    eliminados = 0
    pendientes = 0
    por_codigo: dict[str, dict] = {}
    proyectos_detalle: list[dict] = []
    for ruta in sorted(proyectos.glob("*/verdad/verdad.json")):
        try:
            verdad = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(verdad, dict):
            continue
        nombre = ruta.parent.parent.name
        proy_dir = ruta.parent.parent
        extraido = proy_dir / "work" / "extracted.json"
        paginas = None
        if extraido.is_file():
            try:
                datos = json.loads(extraido.read_text(encoding="utf-8"))
                paginas = fiscal.paginas_de_extraido(datos)
            except (OSError, ValueError):
                paginas = None
        try:
            hallazgos = fiscal.revisar(verdad, paginas)
        except Exception:  # noqa: BLE001
            continue
        claves_actuales = {fiscal.clave_hallazgo(h) for h in hallazgos}
        revision = {
            str(k)
            for k in (verdad.get("provenance") or {}).get("revision") or []
            if str(k)
        }
        # Las claves viejas sin huella (formato anterior) se comparan por su
        # prefijo para no contarlas como vigentes si el hallazgo desapareció.
        no_encontradas = {
            clave
            for clave in revision
            if clave not in claves_actuales
            and not any(actual.startswith(clave + "|") for actual in claves_actuales)
        }
        vigentes_proy = {clave for clave in revision if clave in claves_actuales}
        vigentes_proy |= {
            actual
            for actual in claves_actuales
            if any(actual.startswith(clave + "|") for clave in revision)
        }
        eliminados_proy = revision - vigentes_proy - no_encontradas
        pendientes_proy = claves_actuales - vigentes_proy
        total_marcados += len(revision)
        vigentes += len(vigentes_proy)
        eliminados += len(eliminados_proy | no_encontradas)
        pendientes += len(pendientes_proy)
        for hallazgo in hallazgos:
            codigo = str(hallazgo.get("codigo") or "?")
            info = por_codigo.setdefault(
                codigo,
                {"vigentes": 0, "falsos_positivos_vigentes": 0, "eliminados_historicos": 0},
            )
            info["vigentes"] += 1
            if fiscal.clave_hallazgo(hallazgo) in vigentes_proy:
                info["falsos_positivos_vigentes"] += 1
        for clave in revision:
            codigo = clave.split("|", 1)[0]
            info = por_codigo.setdefault(
                codigo,
                {"vigentes": 0, "falsos_positivos_vigentes": 0, "eliminados_historicos": 0},
            )
            if clave not in vigentes_proy:
                info["eliminados_historicos"] += 1
        proyectos_detalle.append(
            {
                "proyecto": nombre,
                "marcados": len(revision),
                "vigentes": sorted(vigentes_proy),
                "eliminados": sorted(eliminados_proy | no_encontradas),
                "hallazgos_actuales": len(hallazgos),
                "pendientes": sorted(pendientes_proy),
            }
        )
    prioridad: dict[str, float] = {}
    for codigo, info in por_codigo.items():
        fp = info["falsos_positivos_vigentes"]
        hist = info["eliminados_historicos"]
        total = max(1, fp + hist)
        prioridad[codigo] = round(0.5 + 0.5 * (fp + hist) / total, 3) if (fp + hist) else 0.5
    politica = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "fuente": str(base / "proyectos"),
        "resumen": {
            "proyectos_con_marcas": sum(1 for p in proyectos_detalle if p["marcados"]),
            "marcados_fp_historial": total_marcados,
            "fp_vigentes": vigentes,
            "fp_eliminados_por_cambios": eliminados,
            "hallazgos_pendientes_sin_marca": pendientes,
        },
        "por_codigo": por_codigo,
        "prioridad_arbitraje": prioridad,
        "proyectos": proyectos_detalle,
        "limites": [
            "El aprendizaje solo prioriza el arbitraje y documenta reglas a corregir.",
            "Nunca borra un hallazgo ni exime globalmente un código de error.",
            "Un falso positivo solo se acepta con evidencia textual del documento o una regla estructural justificada.",
            "La plantilla humana y el documento original no se modifican.",
        ],
    }
    if guardar:
        salida = base / "aprendizaje"
        salida.mkdir(parents=True, exist_ok=True)
        (salida / "politica_validador.json").write_text(
            json.dumps(politica, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return politica
