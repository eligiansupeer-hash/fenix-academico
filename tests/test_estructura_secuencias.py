"""El experto de estructura aprende conteos de orden (si ... entonces ...)."""

from __future__ import annotations

from fenix_engine.evidencia import (
    FEATURES,
    cue_estructural,
    features_documento,
    secuencias_estructura,
)
from fenix_engine.expertos import entrenar_experto, predecir_vector


def test_cue_y_secuencia_reconocen_marca_sola_y_orden():
    assert cue_estructural("UNIDAD") == "marca_sola"
    assert cue_estructural("UNIDAD I: Título") == "inicio_contenedor"
    lineas = [
        {"texto": "UNIDAD", "pagina": 1, "indice": 0, "es_vineta": False},
        {"texto": "Introducción", "pagina": 1, "indice": 1, "es_vineta": False},
    ]
    assert secuencias_estructura(lineas) == [
        "inicio>marca_sola",
        "marca_sola>linea_corta",
    ]
    features = features_documento(lineas)
    assert "utilidad_secuencia" in features[0]
    assert features[0]["utilidad_secuencia"] == 0.5


def _registros() -> list[dict]:
    base = {clave: 0.0 for clave in FEATURES}
    salida = []
    for doc in ("d1", "d2"):
        for i in range(3):
            salida.append(
                {
                    "id": f"{doc}:{i}:pos",
                    "doc_id": doc,
                    "experto": "macroestructura",
                    "polaridad": "positiva",
                    "origen": "verdad",
                    "estado_alineacion": "ok",
                    "split": "train",
                    "caracteristicas": {**base, "mayusculas": 0.9},
                    "secuencia_estructura": "prosa>marca_sola",
                    "texto": "UNIDAD",
                }
            )
            salida.append(
                {
                    "id": f"{doc}:{i}:neg",
                    "doc_id": doc,
                    "experto": "macroestructura",
                    "polaridad": "negativa",
                    "origen": "muestra",
                    "estado_alineacion": "ok",
                    "split": "train",
                    "caracteristicas": {**base, "mayusculas": 0.1},
                    "secuencia_estructura": "prosa>prosa",
                    "texto": "texto común",
                }
            )
    return salida


def test_experto_estructura_guarda_conteos_y_consecuencia_por_secuencia():
    modelo = entrenar_experto(_registros(), "macroestructura")
    assert modelo is not None
    secuencias = modelo["secuencias_utilidad"]["secuencias"]
    assert secuencias["prosa>marca_sola"]["n"] == 6
    assert secuencias["prosa>marca_sola"]["positivos"] == 6
    assert secuencias["prosa>marca_sola"]["consecuencia"] == "sube_utilidad"
    assert secuencias["prosa>prosa"]["n"] == 6
    assert secuencias["prosa>prosa"]["positivos"] == 0
    assert secuencias["prosa>prosa"]["consecuencia"] == "baja_utilidad"
    # La predicción usa la secuencia aprendida como feature explicable.
    base = {clave: 0.0 for clave in FEATURES}
    salida = predecir_vector(
        modelo, base, secuencia_estructura="prosa>marca_sola"
    )
    assert salida["prediccion"]["probabilidad"] != 0.5
    assert any(r["feature"] == "utilidad_secuencia" for r in salida["razones"]) or salida[
        "prediccion"
    ]["probabilidad"] > 0.5
