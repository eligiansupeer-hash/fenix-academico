"""Validación de fuente: distinguir un programa real de un documento sintético."""

from fenix_engine.cli import main
from fenix_engine.ingest import es_fuente_sintetica


def _paginas(*textos: str) -> list[dict]:
    return [{"pagina": numero, "texto": texto} for numero, texto in enumerate(textos, 1)]


def test_sintetico_detectado_con_todas_las_marcas():
    paginas = _paginas(
        "Programa y Planificación Política Social Año 2026\n"
        "Universidad: Sin especificar\nModo: core_v21",
        "Estrategia Fenix · Proyecto persistente · Inventario presente\nUNIDAD 1",
    )
    sintetica, marcas = es_fuente_sintetica(paginas)
    assert sintetica is True
    assert marcas == [
        "Modo: core_v21",
        "Estrategia Fenix",
        "Proyecto persistente",
        "Inventario presente",
        "Universidad: Sin especificar",
    ]


def test_marcas_toleran_mayusculas_acentos_y_espacios():
    paginas = _paginas("universidad  :   sin especificar", "ESTRATEGIA FÉNIX\nmodo:core_v21")
    sintetica, marcas = es_fuente_sintetica(paginas)
    assert sintetica is True
    assert marcas == [
        "Modo: core_v21",
        "Estrategia Fenix",
        "Universidad: Sin especificar",
    ]


def test_programa_real_de_podologia_no_se_marca():
    paginas = _paginas(
        "UNIVERSIDAD CATÓLICA DE CUYO\n"
        "FACULTAD DE CIENCIAS MÉDICAS\n"
        "CARRERA: LICENCIATURA EN PODOLOGÍA\n"
        "AÑO ACADÉMICO: 2024\n"
        "PROGRAMA DE PODOLOGÍA I",
        "UNIDAD 1: ANATOMÍA DEL PIE\n"
        "Contenidos: huesos, articulaciones y músculos.\n"
        "Bibliografía: Kapandji, A. (2019). Fisiología articular.",
    )
    sintetica, marcas = es_fuente_sintetica(paginas)
    assert sintetica is False
    assert marcas == []


def test_caso_borde_sin_marcas_y_sin_institucion_no_se_marca():
    """Faltan institución/carrera, pero sin marcas del pipeline no se descarta.

    Un programa real puede llegar con el encabezado incompleto: la ausencia de
    datos no es prueba de que la fuente sea sintética.
    """
    paginas = _paginas(
        "Programa de la asignatura\nUNIDAD 1: Introducción",
        "La estrategia didáctica incluye un proyecto de intervención y su "
        "seguimiento. El inventario de contenidos está presente en el anexo.",
    )
    sintetica, marcas = es_fuente_sintetica(paginas)
    assert sintetica is False
    assert marcas == []


def test_sin_paginas_no_es_sintetica():
    assert es_fuente_sintetica([]) == (False, [])


def test_cli_verificar_marca_la_fuente_sintetica(tmp_path, monkeypatch, capsys):
    import pymupdf

    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    pdf = carpeta / "programa.pdf"
    doc = pymupdf.open()
    pagina = doc.new_page()
    pagina.insert_text((72, 72), "Universidad: Sin especificar\nModo: core_v21\nUNIDAD 1")
    doc.save(pdf)
    doc.close()

    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    codigo = main(["ingest", str(carpeta), "--proyecto", "sintetico", "--verificar"])
    salida = capsys.readouterr().out

    assert codigo == 0
    assert "programa.pdf: sintetica (marcas: Modo: core_v21, Universidad: Sin especificar)" in (
        salida
    )
    assert "excluida del corpus (fuente_sintetica)" in salida
    assert (tmp_path / "home" / "proyectos" / "sintetico" / "work" / "extracted.json").is_file()
