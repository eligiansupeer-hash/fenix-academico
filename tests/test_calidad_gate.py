"""Gate de calidad: cada señal nueva tiene que marcar su caso y no el sano."""

from fenix_engine.parse import Cita, Punto, Unidad, evaluar_calidad, parsear


def _unidad(numero: int, puntos: int) -> Unidad:
    unidad = Unidad(
        numero=numero,
        titulo=f"Unidad {numero}",
        etiqueta=f"UNIDAD {numero}",
        pagina=1,
    )
    unidad.puntos = [
        Punto(f"{numero}.{i}", "Tema", 1, "Tema") for i in range(1, puntos + 1)
    ]
    return unidad


def _unidades(cantidad: int = 3, puntos: int = 2) -> list[Unidad]:
    return [_unidad(numero, puntos) for numero in range(1, cantidad + 1)]


def _cita() -> Cita:
    return Cita(
        id="CIT-1",
        fuente_id="F01",
        pagina=1,
        unidad=1,
        punto=None,
        cruda="Autora, Nombre (2020). Título.",
        autores=["Autora, Nombre"],
        titulo="Título",
        anio=2020,
        paginas=(None, None),
        alcance="GENERAL",
    )


def _evaluar(unidades: list[Unidad], **kwargs) -> dict:
    paginas = kwargs.pop("paginas", 20)
    lineas = kwargs.pop("lineas", 200)
    citas = kwargs.pop("citas", [])
    return evaluar_calidad(unidades, citas, [], lineas, paginas=paginas, **kwargs)


# --- viñetas_sin_convertir --------------------------------------------------


def test_vinetas_sin_convertir_marca_documento_con_listas():
    r = _evaluar(_unidades(3, 2), vinetas=30)
    assert "vinetas_sin_convertir" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_vinetas_sin_convertir_no_marca_si_hay_puntos_suficientes():
    r = _evaluar(_unidades(4, 5), vinetas=30)
    assert "vinetas_sin_convertir" not in r["motivos"]


# --- codigos_punto_duplicados ------------------------------------------------


def test_codigos_punto_duplicados_marca_desde_dos():
    r = _evaluar(_unidades(), codigos_duplicados=2)
    assert "codigos_punto_duplicados" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_codigos_punto_duplicados_tolera_uno():
    r = _evaluar(_unidades(), codigos_duplicados=1)
    assert "codigos_punto_duplicados" not in r["motivos"]


# --- titulos_cortados --------------------------------------------------------


def test_titulos_cortados_marca_desde_tres():
    r = _evaluar(_unidades(), titulos_colgados=3)
    assert "titulos_cortados" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_titulos_cortados_tolera_dos():
    r = _evaluar(_unidades(), titulos_colgados=2)
    assert "titulos_cortados" not in r["motivos"]


# --- sobre_division ----------------------------------------------------------


def test_sobre_division_marca_muchas_unidades_en_pocas_paginas():
    r = _evaluar(_unidades(15), paginas=10)
    assert "sobre_division" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_sobre_division_no_marca_documento_denso_de_paginas():
    r = _evaluar(_unidades(15), paginas=40)
    assert "sobre_division" not in r["motivos"]


# --- bibliografia_no_encontrada ---------------------------------------------


def test_bibliografia_no_encontrada_marca_si_menciona_y_no_hay_citas():
    r = _evaluar(_unidades(), texto="BIBLIOGRAFÍA GENERAL DE LA CÁTEDRA")
    assert "bibliografia_no_encontrada" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_bibliografia_no_encontrada_no_marca_si_hay_citas():
    r = _evaluar(
        _unidades(),
        texto="BIBLIOGRAFÍA GENERAL DE LA CÁTEDRA",
        citas=[_cita()],
    )
    assert "bibliografia_no_encontrada" not in r["motivos"]


# --- desbalance --------------------------------------------------------------


def test_desbalance_marca_unidad_dominante_con_otra_vacia():
    r = _evaluar([_unidad(1, 20), _unidad(2, 0), _unidad(3, 2)])
    assert "desbalance" in r["motivos"]
    assert r["nivel"] == "dudoso"


def test_desbalance_no_marca_reparto_parejo():
    r = _evaluar([_unidad(1, 5), _unidad(2, 0), _unidad(3, 5)])
    assert "desbalance" not in r["motivos"]


# --- documento sano ---------------------------------------------------------


def test_documento_bien_formado_sigue_en_ok():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "UNIDAD 1. INTRODUCCIÓN\n"
                    "1.1. Conceptos básicos.\n"
                    "1.2. Marco normativo.\n"
                    "UNIDAD 2. DESARROLLO\n"
                    "2.1. Metodología.\n"
                    "2.2. Aplicaciones.\n"
                    "UNIDAD 3. CIERRE\n"
                    "3.1. Conclusiones.\n"
                    "3.2. Resultados finales.\n"
                ),
            }
        ],
        "F01",
    )
    assert r["calidad"]["nivel"] == "ok"
    assert r["calidad"]["motivos"] == []
