"""Expertos por elemento: scorecards lineales L2 con calibración y abstención.

Python + numpy (sin sklearn). Cada experto predice sobre una línea canónica si
pertenece a su elemento (citas, contenidos/puntos/subpuntos o macroestructura),
con explicación top-k, abstención por banda de probabilidad y control OOD por
rangos de entrenamiento. Es experimental y nunca reemplaza al parser por
defecto; sus salidas son sidecar (``work/expertos.json``) o artefactos JSON.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from .categorias import clave_categoria
from .evidencia import (
    EXPERTOS,
    FEATURES,
    FEATURES_VERSION,
    cargar_ejemplos,
    cargar_lineas_proyecto,
    features_documento,
    secuencias_estructura,
)
from .paths import escribir_json

MODELO_VERSION = 1
TIPO_MODELO = "scorecard_lineal_l2+platt"
L2 = 0.05
PASOS = 500
TASA = 0.2


def _sigmoid(valores):
    arreglo = np.asarray(valores, dtype=float)
    salida = np.empty_like(arreglo)
    positivos = arreglo >= 0
    salida[positivos] = 1.0 / (1.0 + np.exp(-arreglo[positivos]))
    exp_s = np.exp(arreglo[~positivos])
    salida[~positivos] = exp_s / (1.0 + exp_s)
    return salida


def _prior_categorias(registros: list[dict]) -> dict:
    """Utilidad aprendida de cada categoría estructural (solo train)."""
    if not registros:
        return {"global": 0.5, "categorias": {}}
    total = len(registros)
    positivos = sum(1 for r in registros if r.get("polaridad") == "positiva")
    base = positivos / total
    cuentas: dict[str, list[int]] = {}
    for registro in registros:
        contexto = str(registro.get("contexto_estructura") or "").strip()
        if not contexto:
            continue
        clave = clave_categoria(contexto)
        if not clave:
            continue
        par = cuentas.setdefault(clave, [0, 0])
        par[0] += 1
        if registro.get("polaridad") == "positiva":
            par[1] += 1
    alpha = 2.0
    categorias = {}
    for clave, (n, pos) in sorted(cuentas.items()):
        utilidad = (pos + alpha * base) / (n + alpha)
        categorias[clave] = {
            "n": n,
            "positivos": pos,
            "utilidad": round(utilidad, 4),
        }
    return {"global": round(base, 4), "categorias": categorias}


def _utilidad_contexto(prior: dict | None, contexto: object) -> float:
    """Utilidad esperada del contexto; generaliza por tokens de la categoría."""
    if not isinstance(prior, dict):
        return 0.5
    base = float(prior.get("global", 0.5))
    texto = str(contexto or "").strip()
    if not texto:
        return base
    categorias = prior.get("categorias") or {}
    clave = clave_categoria(texto)
    if clave in categorias:
        return float(categorias[clave].get("utilidad", base))
    tokens = {tok.rstrip("s") for tok in clave.split() if tok}
    if not tokens:
        return base
    candidatos: list[tuple[float, float]] = []
    for categoria, info in categorias.items():
        otros = {tok.rstrip("s") for tok in categoria.split() if tok}
        if not otros:
            continue
        comunes = tokens & otros
        if comunes:
            union = tokens | otros
            score = len(comunes) / max(1, len(union))
            candidatos.append((score, float(info.get("utilidad", base))))
    if not candidatos:
        return base
    mejor = max(score for score, _ in candidatos)
    valores = [util for score, util in candidatos if score == mejor]
    return sum(valores) / len(valores)


def _prior_secuencias(registros: list[dict]) -> dict:
    """Conteos acumulados por secuencia ``previa>actual`` (solo train).

    Cada entrada es una regla enseñada del tipo
    ``si previa>actual entonces utilidad=... (n=..., positivos=...)``;
    el experto de macroestructura la usa como feature y conserva el conteo
    en el modelo para poder explicar la consecuencia.
    """
    if not registros:
        return {"global": 0.5, "secuencias": {}}
    total = len(registros)
    positivos = sum(1 for r in registros if r.get("polaridad") == "positiva")
    base = positivos / total
    cuentas: dict[str, list[int]] = {}
    for registro in registros:
        secuencia = str(registro.get("secuencia_estructura") or "").strip()
        if not secuencia:
            continue
        par = cuentas.setdefault(secuencia, [0, 0])
        par[0] += 1
        if registro.get("polaridad") == "positiva":
            par[1] += 1
    alpha = 2.0
    secuencias: dict[str, dict] = {}
    for secuencia, (n, pos) in sorted(cuentas.items()):
        utilidad = round((pos + alpha * base) / (n + alpha), 4)
        if utilidad > base:
            consecuencia = "sube_utilidad"
        elif utilidad < base:
            consecuencia = "baja_utilidad"
        else:
            consecuencia = "neutra"
        secuencias[secuencia] = {
            "n": n,
            "positivos": pos,
            "utilidad": utilidad,
            "consecuencia": consecuencia,
        }
    return {"global": round(base, 4), "secuencias": secuencias}


def _utilidad_secuencia(prior: dict | None, secuencia: object) -> float:
    if not isinstance(prior, dict):
        return 0.5
    base = float(prior.get("global", 0.5))
    info = (prior.get("secuencias") or {}).get(str(secuencia or "").strip())
    if isinstance(info, dict):
        return float(info.get("utilidad", base))
    return base


def _matriz(
    registros: list[dict],
    prior: dict | None = None,
    sec_prior: dict | None = None,
    experto: str | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    if not registros:
        return np.zeros((0, len(FEATURES))), np.zeros(0)
    filas = []
    for r in registros:
        caracteristicas = dict(r.get("caracteristicas") or {})
        if "utilidad_contexto" in FEATURES:
            caracteristicas["utilidad_contexto"] = _utilidad_contexto(
                prior, r.get("contexto_estructura")
            )
        if "utilidad_secuencia" in FEATURES:
            if experto == "macroestructura":
                caracteristicas["utilidad_secuencia"] = _utilidad_secuencia(
                    sec_prior, r.get("secuencia_estructura")
                )
            else:
                caracteristicas["utilidad_secuencia"] = 0.5
        filas.append([float(caracteristicas.get(f, 0.0)) for f in FEATURES])
    x = np.array(filas, dtype=float)
    y = np.array([1.0 if r.get("polaridad") == "positiva" else 0.0 for r in registros])
    return x, y


def _estandarizar(x: np.ndarray, media: np.ndarray, desvio: np.ndarray) -> np.ndarray:
    if len(x) == 0:
        return x
    return (x - media) / desvio


def _ajustar_logistica(
    x: np.ndarray, y: np.ndarray, l2: float = L2, pasos: int = PASOS, tasa: float = TASA
) -> tuple[np.ndarray, float]:
    n, dimensiones = x.shape
    pesos = np.zeros(dimensiones, dtype=float)
    sesgo = 0.0
    if n == 0:
        return pesos, sesgo
    for _ in range(pasos):
        prob = _sigmoid(x @ pesos + sesgo)
        error = prob - y
        gradiente = (x.T @ error) / n + l2 * pesos
        grad_sesgo = float(np.mean(error))
        pesos -= tasa * gradiente
        sesgo -= tasa * grad_sesgo
    return pesos, sesgo


def _ajustar_platt(puntajes: np.ndarray, y: np.ndarray) -> dict:
    if len(puntajes) < 3 or len(set(y.tolist())) < 2:
        return {"tipo": "platt", "a": 0.0, "b": 1.0, "identidad": True}
    x = puntajes.reshape(-1, 1)
    pesos, sesgo = _ajustar_logistica(x, y, l2=0.01, pasos=300, tasa=0.1)
    b = float(pesos[0])
    if not math.isfinite(b) or b <= 0.0:
        return {"tipo": "platt", "a": 0.0, "b": 1.0, "identidad": True}
    return {"tipo": "platt", "a": round(float(sesgo), 6), "b": round(b, 6), "identidad": False}


def _umbrales_por_riesgo(prob: np.ndarray, y: np.ndarray) -> dict:
    """Banda de abstención fija y estable alrededor de 0.5.

    La versión anterior optimizaba error/cobertura dentro de la validación
    interna con un piso de cobertura de 0.5; en documentos nuevos elegía bandas
    muy anchas (p. ej. 0.10–0.88) que abstenían la clase positiva completa y
    destruían el recall/F1 macro. Se conserva la banda neutra que ya era el
    fallback (0.42–0.58): el OOD por rangos de entrenamiento sigue absteniendo
    cuando corresponde, sin sobreajustar el umbral a un solo documento interno.
    """
    return {"baja": 0.42, "alta": 0.58}

def entrenar_experto(
    registros: list[dict],
    experto: str,
    *,
    provenance: dict | None = None,
    incluir_holdout: bool = False,
) -> dict | None:
    """Entrena un experto con ejemplos de train (nunca usa holdout)."""
    datos = [
        r
        for r in registros
        if r.get("experto") == experto
        and r.get("estado_alineacion") != "conflicto"
        and (incluir_holdout or r.get("split") != "holdout")
    ]
    if not datos:
        return None
    prior = _prior_categorias(datos)
    if experto == "macroestructura":
        sec_prior = _prior_secuencias(datos)
    else:
        sec_prior = {"global": 0.5, "secuencias": {}}
    x, y = _matriz(datos, prior, sec_prior, experto)
    if len(set(y.tolist())) < 2:
        return None
    media = x.mean(axis=0)
    desvio = x.std(axis=0)
    desvio = np.where(desvio < 1e-6, 1.0, desvio)
    xn = _estandarizar(x, media, desvio)

    documentos = sorted({str(r.get("doc_id")) for r in datos})
    cal_info = {"documentos_calibracion": [], "tipo": "interna"}
    if len(documentos) >= 2:
        doc_cal = documentos[-1]
        train_mask = np.array([str(r.get("doc_id")) != doc_cal for r in datos])
        x_pre = xn[train_mask]
        y_pre = y[train_mask]
        if len(set(y_pre.tolist())) >= 2:
            w_pre, b_pre = _ajustar_logistica(x_pre, y_pre)
            z_cal = xn[~train_mask] @ w_pre + b_pre
            cal = _ajustar_platt(np.asarray(z_cal, dtype=float), y[~train_mask])
            cal_info = {"documentos_calibracion": [doc_cal], "tipo": "interna"}
        else:
            w_tmp, b_tmp = _ajustar_logistica(xn, y)
            cal = _ajustar_platt(xn @ w_tmp + b_tmp, y)
    else:
        w_tmp, b_tmp = _ajustar_logistica(xn, y)
        cal = _ajustar_platt(xn @ w_tmp + b_tmp, y)

    pesos, sesgo = _ajustar_logistica(xn, y)
    z_train = xn @ pesos + sesgo
    prob_cal = _sigmoid(cal["a"] + cal["b"] * z_train)
    umbrales = _umbrales_por_riesgo(prob_cal, y)
    rangos = {
        f: [float(x[:, i].min()), float(x[:, i].max())]
        for i, f in enumerate(FEATURES)
    }
    modelo = {
        "experto": experto,
        "version": MODELO_VERSION,
        "tipo_modelo": TIPO_MODELO,
        "features": list(FEATURES),
        "features_version": FEATURES_VERSION,
        "media": [round(float(v), 6) for v in media],
        "desvio": [round(float(v), 6) for v in desvio],
        "pesos": [round(float(v), 6) for v in pesos],
        "sesgo": round(float(sesgo), 6),
        "calibracion": cal,
        "calibracion_interna": cal_info,
        "umbral_abstencion": umbrales,
        "categorias_utilidad": prior,
        "secuencias_utilidad": sec_prior,
        "rangos_entrenamiento": rangos,
        "provenance": {
            "fecha": (provenance or {}).get("fecha", "2026-12-15"),
            "commit": (provenance or {}).get("commit", ""),
            "split": (provenance or {}).get("split", "train_lodo_doc"),
            "documentos": documentos,
            "ejemplos": len(datos),
            "metricas_lodo": (provenance or {}).get("metricas_lodo", {}),
            "estado": (provenance or {}).get("estado", "experimental"),
            "experimental": (provenance or {}).get("experimental", True),
            "sha256_entrenamiento": hashlib.sha256(
                json.dumps(
                    [(r.get("id"), r.get("polaridad")) for r in datos],
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest(),
        },
    }
    return modelo


def predecir_vector(
    modelo: dict,
    caracteristicas: dict[str, float] | list[float],
    *,
    contexto_estructura: str | None = None,
    secuencia_estructura: str | None = None,
) -> dict:
    """Predice una línea con explicación y abstención. No lanza si falta feature."""
    if isinstance(caracteristicas, dict):
        valores = dict(caracteristicas)
        prior = modelo.get("categorias_utilidad")
        if "utilidad_contexto" in modelo["features"] and prior is not None:
            valores["utilidad_contexto"] = _utilidad_contexto(
                prior, contexto_estructura
            )
        if "utilidad_secuencia" in modelo["features"]:
            if modelo.get("experto") == "macroestructura":
                valores["utilidad_secuencia"] = _utilidad_secuencia(
                    modelo.get("secuencias_utilidad"), secuencia_estructura
                )
            else:
                valores["utilidad_secuencia"] = 0.5
        x = np.array([float(valores.get(f, 0.0)) for f in modelo["features"]])
    else:
        x = np.array([float(v) for v in caracteristicas], dtype=float)
    media = np.array(modelo["media"], dtype=float)
    desvio = np.array(modelo["desvio"], dtype=float)
    xn = (x - media) / desvio
    pesos = np.array(modelo["pesos"], dtype=float)
    z = float(xn @ pesos + modelo["sesgo"])
    cal = modelo.get("calibracion") or {"a": 0.0, "b": 1.0}
    prob = float(_sigmoid(cal.get("a", 0.0) + cal.get("b", 1.0) * z))
    umbrales = modelo.get("umbral_abstencion") or {"baja": 0.42, "alta": 0.58}
    abstener = bool(umbrales["baja"] < prob < umbrales["alta"])
    motivo = "banda_de_duda" if abstener else None
    rangos = modelo.get("rangos_entrenamiento") or {}
    for i, feature in enumerate(modelo["features"]):
        rango = rangos.get(feature)
        if not rango:
            continue
        minimo, maximo = float(rango[0]), float(rango[1])
        margen = max(0.25 * (maximo - minimo), 0.0)
        if x[i] < minimo - margen or x[i] > maximo + margen:
            abstener = True
            motivo = f"fuera_de_rango:{feature}"
            break
    aportes = pesos * xn
    orden = np.argsort(-np.abs(aportes))[:4]
    razones = [
        {
            "feature": modelo["features"][i],
            "valor": round(float(x[i]), 4),
            "peso": round(float(pesos[i]), 4),
            "aporte": round(float(aportes[i]), 4),
        }
        for i in orden
        if abs(float(aportes[i])) > 1e-9
    ]
    if not razones:
        razones = [
            {
                "feature": modelo["features"][0],
                "valor": round(float(x[0]), 4),
                "peso": round(float(pesos[0]), 4),
                "aporte": 0.0,
            }
        ]
    return {
        "prediccion": {
            "es_elemento": bool(prob >= 0.5) if not abstener else None,
            "probabilidad": round(prob, 4),
            "abstener": abstener,
        },
        "accion_sugerida": "revisar" if abstener else "aceptar",
        "razones": razones,
        "evidencia": {"motivo_abstencion": motivo},
    }


def _vector_estandar(modelo: dict, registro: dict) -> np.ndarray:
    x = np.array(
        [
            float((registro.get("caracteristicas") or {}).get(f, 0.0))
            for f in modelo["features"]
        ]
    )
    media = np.array(modelo["media"], dtype=float)
    desvio = np.array(modelo["desvio"], dtype=float)
    return (x - media) / desvio


def evidencias_cercanas(
    modelo: dict, caracteristicas: dict[str, float], ejemplos: list[dict], k: int = 3
) -> dict:
    """Ejemplos positivos y negativos más cercanos (coseno) del entrenamiento."""
    if not ejemplos:
        return {"positivas": [], "negativas": []}
    consulta = _vector_estandar(
        modelo, {"caracteristicas": caracteristicas, "polaridad": "positiva"}
    )
    norma = float(np.linalg.norm(consulta)) or 1.0
    por_polaridad: dict[str, list[tuple[float, dict]]] = {"positiva": [], "negativa": []}
    for ejemplo in ejemplos:
        if ejemplo.get("experto") != modelo.get("experto"):
            continue
        if ejemplo.get("split") == "holdout":
            continue
        if ejemplo.get("estado_alineacion") == "conflicto":
            continue
        vector = _vector_estandar(modelo, ejemplo)
        denom = (float(np.linalg.norm(vector)) or 1.0) * norma
        sim = float(vector @ consulta) / denom
        polaridad = ejemplo.get("polaridad")
        if polaridad in por_polaridad:
            por_polaridad[polaridad].append((sim, ejemplo))
    salida = {}
    for polaridad, clave in (("positiva", "positivas"), ("negativa", "negativas")):
        ordenados = sorted(
            por_polaridad[polaridad], key=lambda par: (-par[0], str(par[1].get("id")))
        )[:k]
        salida[clave] = [
            {
                "doc_id": ejemplo.get("doc_id"),
                "item_id": ejemplo.get("item_id"),
                "texto": ejemplo.get("texto"),
                "similitud": round(sim, 3),
            }
            for sim, ejemplo in ordenados
        ]
    return salida


def _inferir_contextos_modelo(
    modelo: dict, lineas: list[dict]
) -> list[str]:
    """Detecta contexto de sección desde el texto original y las categorías
    aprendidas (sin usar verdad ni nombres de cátedra)."""
    prior = modelo.get("categorias_utilidad") or {}
    categorias = sorted(
        (prior.get("categorias") or {}).keys(),
        key=len,
        reverse=True,
    )
    contexto_actual = ""
    salida: list[str] = []
    for linea in lineas:
        normalizada = clave_categoria(linea.get("texto"))
        for categoria in categorias:
            if not categoria or not normalizada:
                continue
            if normalizada == categoria or normalizada.startswith(categoria + " "):
                contexto_actual = categoria
                break
        salida.append(contexto_actual)
    return salida


def aplicar_modelos(
    modelos: dict[str, dict],
    lineas: list[dict],
    ejemplos: list[dict] | None = None,
    *,
    doc_id: str = "",
    max_lineas: int | None = None,
) -> dict:
    """Genera el sidecar de predicciones por línea (solo lectura de verdad)."""
    matrices = features_documento(lineas)
    secuencias = secuencias_estructura(lineas)
    seleccion = range(len(lineas)) if max_lineas is None else range(min(max_lineas, len(lineas)))
    contextos_por_modelo = {
        experto: _inferir_contextos_modelo(modelo, lineas)
        for experto, modelo in modelos.items()
        if modelo
    }
    predicciones: list[dict] = []
    for pos in seleccion:
        linea = lineas[pos]
        caracteristicas = matrices[pos]
        for experto in EXPERTOS:
            modelo = modelos.get(experto)
            if not modelo:
                continue
            contexto = (contextos_por_modelo.get(experto) or [""] * len(lineas))[pos]
            salida = predecir_vector(
                modelo,
                caracteristicas,
                contexto_estructura=contexto or None,
                secuencia_estructura=(
                    secuencias[pos] if pos < len(secuencias) else None
                ),
            )
            if ejemplos:
                salida["evidencia"].update(
                    evidencias_cercanas(modelo, caracteristicas, ejemplos)
                )
            predicciones.append(
                {
                    "experto": experto,
                    "linea_indice": linea.get("indice", pos),
                    "pagina": linea.get("pagina"),
                    "texto": str(linea.get("texto") or "")[:200],
                    **salida,
                }
            )
    return {
        "esquema": 1,
        "doc_id": doc_id,
        "modelos": {
            experto: {
                "version": (modelo or {}).get("version"),
                "estado": ((modelo or {}).get("provenance") or {}).get("estado"),
                "experimental": ((modelo or {}).get("provenance") or {}).get("experimental", True),
            }
            for experto, modelo in modelos.items()
        },
        "predicciones": predicciones,
    }


def guardar_modelo(modelo: dict, ruta: Path) -> Path:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(modelo, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return ruta


def cargar_modelo(ruta: Path) -> dict:
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def cargar_modelos(directorio: Path) -> dict[str, dict]:
    modelos: dict[str, dict] = {}
    for experto in EXPERTOS:
        ruta = Path(directorio) / f"{experto}.json"
        if ruta.is_file():
            try:
                modelos[experto] = cargar_modelo(ruta)
            except (OSError, ValueError):
                continue
    return modelos


def evaluar_predicciones(
    y: list[float], prob: list[float], abstener: list[bool]
) -> dict:
    """Métricas binarias, abstención, Brier y ECE sobre lo no abstendido."""
    import numpy as np

    y_arr = np.asarray(y, dtype=float)
    p_arr = np.asarray(prob, dtype=float)
    abst = np.asarray(abstener, dtype=bool)
    aceptadas = ~abst
    cobertura = float(np.mean(aceptadas)) if len(y_arr) else 0.0
    pred = (p_arr[aceptadas] >= 0.5).astype(float) if np.any(aceptadas) else np.array([])
    y_acept = y_arr[aceptadas]
    tp = int(np.sum((pred == 1) & (y_acept == 1)))
    tn = int(np.sum((pred == 0) & (y_acept == 0)))
    fp = int(np.sum((pred == 1) & (y_acept == 0)))
    fn = int(np.sum((pred == 0) & (y_acept == 1)))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    especificidad = tn / (tn + fp) if tn + fp else 0.0
    f1_pos = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    precision_neg = tn / (tn + fn) if tn + fn else 0.0
    recall_neg = tn / (tn + fp) if tn + fp else 0.0
    f1_neg = (
        2 * precision_neg * recall_neg / (precision_neg + recall_neg)
        if precision_neg + recall_neg
        else 0.0
    )
    brier = float(np.mean((p_arr[aceptadas] - y_acept) ** 2)) if np.any(aceptadas) else 0.0
    ece = _ece(p_arr[aceptadas], y_acept) if np.any(aceptadas) else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "especificidad": round(especificidad, 4),
        "f1_macro": round((f1_pos + f1_neg) / 2, 4),
        "cobertura": round(cobertura, 4),
        "error_aceptado": round(1 - (tp + tn) / len(y_acept), 4) if len(y_acept) else 0.0,
        "brier": round(brier, 4),
        "ece": round(ece, 4),
        "n": int(len(y_arr)),
    }


def _ece(prob: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    if len(prob) == 0:
        return 0.0
    bordes = np.linspace(0.0, 1.0, bins + 1)
    total = 0.0
    for i in range(bins):
        if i == bins - 1:
            mascara = (prob >= bordes[i]) & (prob <= bordes[i + 1])
        else:
            mascara = (prob >= bordes[i]) & (prob < bordes[i + 1])
        if not np.any(mascara):
            continue
        total += float(np.mean(mascara)) * abs(float(np.mean(prob[mascara]) - np.mean(y[mascara])))
    return total


def predecir_proyecto(
    ruta: Path,
    *,
    corpus_dir: Path,
    modelos_dir: Path,
    escribir: bool = True,
) -> dict:
    """Aplica modelos a las líneas del proyecto y escribe work/expertos.json."""
    ruta = Path(ruta)
    lineas = cargar_lineas_proyecto(ruta)
    if not lineas:
        raise SystemExit(
            f"[error] {ruta.name} no tiene work/lineas.json: corré "
            f"'fenix lineas {ruta.name}'"
        )
    modelos = cargar_modelos(Path(modelos_dir))
    if not modelos:
        raise SystemExit(
            f"[error] no hay modelos en {modelos_dir}: corré "
            "tools/evaluar_expertos.py --escribir"
        )
    corpus = Path(corpus_dir)
    ejemplos = (
        cargar_ejemplos(corpus)
        if (corpus / "ejemplos.jsonl").is_file()
        else []
    )
    sidecar = aplicar_modelos(
        modelos, lineas, ejemplos, doc_id=str(ruta.name)
    )
    if escribir:
        escribir_json(ruta / "work" / "expertos.json", sidecar)
    return sidecar
