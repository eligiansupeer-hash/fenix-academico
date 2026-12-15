"""F11: holdout separado en inducción y catálogo OOD con LOO."""

from __future__ import annotations

from fenix_engine.inducir import evaluar_holdout, inducir_perfil
from fenix_engine.ood import (
    UMBRAL_NOVEDAD,
    catalogo_desde_fingerprints,
    evaluar_loo,
    resumen_ood,
)
from fenix_engine.ood import evaluar_holdout as evaluar_ood_holdout


def _perfil(lineas, correcciones):
    return inducir_perfil(lineas, correcciones)


def _lineas():
    textos = [
        "UNIDAD I: INTRODUCCIÓN",
        "Contenidos Temáticos:",
        "1.1. Concepto inicial",
        "1.2. Segundo punto",
        "Bibliografía obligatoria",
        "AQUÍN, N. (2013). Obra de prueba.",
    ]
    return [
        {"texto": texto, "pagina": 1, "indice": indice}
        for indice, texto in enumerate(textos)
    ]


def _correcciones(documento="a.pdf"):
    return {
        "documento": documento,
        "unidades": [
            {
                "codigo": "1",
                "parser": "INTRODUCCIÓN",
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            }
        ],
        "puntos": [
            {
                "codigo": "1.1",
                "parser": "Concepto inicial",
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            },
            {
                "codigo": "1.2",
                "parser": "Segundo punto",
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            },
        ],
        "bibliografia": [
            {
                "indice": 0,
                "cruda": "AQUÍN, N. (2013). Obra de prueba.",
                "correcto": "AQUÍN, N. (2013). Obra de prueba.",
                "estado": "incompleto",
                "revision": "individual",
            }
        ],
    }


def test_holdout_separa_diagnostico_in_sample_de_aceptacion():
    lineas = _lineas()
    correcciones = _correcciones()
    perfil = _perfil(lineas, correcciones)
    resultado = evaluar_holdout(
        perfil, lineas, correcciones, lineas, _correcciones("b.pdf")
    )
    assert resultado["aceptado"] is True
    assert resultado["motivo"] == "holdout_ok"
    assert resultado["holdout"]["total_verdades"] >= 3
    assert resultado["train"]["tasa"] == 1.0


def test_holdout_sin_verdades_no_acepta():
    vacia = {"documento": "vacio.pdf", "unidades": [], "puntos": [], "bibliografia": []}
    lineas = _lineas()
    correcciones = _correcciones()
    resultado = evaluar_holdout(
        _perfil(lineas, correcciones), lineas, correcciones, lineas, vacia
    )
    assert resultado["aceptado"] is False
    assert resultado["motivo"] == "holdout_sin_verdades"


def test_catalogo_ood_loome_contra_el_resto_y_holdout_contra_train():
    fp_a = {"contenedores": ["UNIDAD"], "numeracion": ["decimal"], "densidad": 0.2}
    fp_b = {"contenedores": ["UNIDAD", "BOLILLA"], "numeracion": ["decimal"], "densidad": 0.25}
    fp_raro = {"contenedores": ["TEMA"], "numeracion": ["romana"], "densidad": 0.9}
    catalogo = catalogo_desde_fingerprints(
        {"a": fp_a, "b": fp_b}, {"raro": fp_raro}
    )
    assert catalogo["umbral_novedad"] == UMBRAL_NOVEDAD
    loo = evaluar_loo(catalogo)
    assert {fila["proyecto"] for fila in loo} == {"a", "b"}
    hold = evaluar_ood_holdout(catalogo)
    assert hold[0]["proyecto"] == "raro"
    assert hold[0]["conocido"] is False
    resumen = resumen_ood(catalogo)
    assert resumen["train_loo"]["resumen"]["total"] == 2
    assert resumen["holdout"]["resumen"]["desconocidos"] >= 1
