"""Enumeración letrada inline: es título del punto, no una lista de subpuntos.

Defecto medido en 02-derecho-civil-I-unlp.pdf, punto 9.5: el párrafo sigue en
la página siguiente y empieza con "a)".  El parser abría un subpunto y cortaba
el título en "...bienes del deudor".
"""

from pathlib import Path

from fenix_engine.parse import normalizar, parsear

FIXTURES = Path(__file__).parent / "fixtures"

TITULO_9_5 = (
    "El patrimonio como garantía de los acreedores. Análisis de los arts. 242 y "
    "743 del Código Civil y Comercial. Acreedores. Concepto. Diferentes "
    "denominaciones según el crédito o derecho del que son titulares. Efectos de "
    "la distinción. Medidas para asegurar la ejecución de los bienes del deudor: "
    "a) medidas precautorias: embargo, inhibición general de bienes, anotación de "
    "litis. b) Acciones dirigidas a asegurar la integridad del patrimonio: "
    "subrogatoria, revocatoria y de simulación. Función de cada una, c) Acciones "
    "ejecutivas individuales, d) Acciones colectivas Bienes excluidos de la "
    "garantía común, Bienes inembargables (art. 744). El régimen de afectación de "
    "la vivienda (arts. 244 y ss.)"
)


def _paginas(nombre: str) -> list[dict]:
    paginas: list[dict] = []
    actual = None
    for linea in (FIXTURES / f"{nombre}.txt").read_text(encoding="utf-8").split("\n"):
        if linea.startswith("[[PAG "):
            if actual is not None:
                paginas.append(actual)
            actual = {"pagina": int(linea[6:-2]), "texto": ""}
        elif actual is not None:
            actual["texto"] += linea + "\n"
    if actual is not None:
        paginas.append(actual)
    return paginas


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def _punto(parsed: dict, codigo: str) -> dict:
    return next(
        punto
        for unidad in parsed["unidades"]
        for punto in unidad["puntos"]
        if punto["codigo"] == codigo
    )


def test_punto_9_5_conserva_la_enumeracion_dentro_del_titulo():
    parsed = parsear(_paginas("derecho"))
    punto = _punto(parsed, "9.5")

    assert normalizar(punto["titulo"]) == normalizar(TITULO_9_5)
    assert punto["subpuntos"] == []
    assert "b) Acciones" in punto["titulo"]
    assert "d) Acciones colectivas" in punto["titulo"]
    assert punto["titulo"].endswith("y ss.)")


def test_enumeracion_inline_no_abre_subpunto():
    parsed = _p(
        "UNIDAD 1. DERECHO\n"
        "CONTENIDOS\n"
        "1.1. Medidas para asegurar la ejecución.\n"
        "a) medidas precautorias: embargo. b) acciones subrogatorias.\n"
    )
    punto = _punto(parsed, "1.1")

    assert punto["subpuntos"] == []
    assert "b) acciones subrogatorias" in punto["titulo"]


def test_subpunto_real_en_renglon_propio_sigue_abriendo():
    parsed = _p(
        "UNIDAD 1. DERECHO\n"
        "CONTENIDOS\n"
        "1.1. Medidas para asegurar la ejecución.\n"
        "a) Medidas precautorias.\n"
        "b) Acciones subrogatorias.\n"
    )
    punto = _punto(parsed, "1.1")

    assert [sub["codigo"] for sub in punto["subpuntos"]] == ["1.1.a", "1.1.b"]
    assert punto["subpuntos"][0]["titulo"] == "Medidas precautorias"
    assert punto["subpuntos"][1]["titulo"] == "Acciones subrogatorias"
