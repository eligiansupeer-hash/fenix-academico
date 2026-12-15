"""Extracción con formato: líneas con tamaño, negrita, sangría y viñeta."""

import json
import shutil
from pathlib import Path

import pytest
from fenix_engine.cli import main
from fenix_engine.ingest import ingerir, lineas_de_pdf

CORPUS = Path.home() / "Desktop" / "corpus-programas" / "02-derecho-civil-I-unlp.pdf"
CLAVES = {
    "texto",
    "pagina",
    "indice",
    "tamano",
    "negrita",
    "sangria",
    "y0",
    "es_vineta",
    "alto_pagina",
}


def _pdf(tmp_path: Path, nombre: str = "demo.pdf") -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    pagina = doc.new_page(width=595, height=842)
    pagina.insert_text((72, 100), "TITULO DE LA UNIDAD", fontsize=18, fontname="hebo")
    pagina.insert_text(
        (72, 130), "Primera linea de cuerpo con texto suficiente.", fontsize=10, fontname="helv"
    )
    pagina.insert_text((110, 160), "- item con vineta", fontsize=10, fontname="helv")
    segunda = doc.new_page(width=595, height=842)
    segunda.insert_text((72, 100), "BIBLIOGRAFIA", fontsize=11, fontname="hebo")
    ruta = tmp_path / nombre
    doc.save(ruta)
    doc.close()
    return ruta


def test_lineas_de_pdf_mide_forma_sin_interpretar(tmp_path):
    lineas = lineas_de_pdf(_pdf(tmp_path))

    assert lineas, "el PDF sintético debe producir líneas"
    assert all(CLAVES <= set(linea) for linea in lineas)
    assert [linea["indice"] for linea in lineas] == list(range(len(lineas)))
    assert {linea["pagina"] for linea in lineas} == {1, 2}
    assert all(linea["texto"] for linea in lineas)

    titulo = next(linea for linea in lineas if "TITULO" in linea["texto"])
    assert titulo["tamano"] == pytest.approx(18.0, abs=0.1)
    assert titulo["negrita"] == pytest.approx(1.0)
    assert titulo["sangria"] == pytest.approx(0.0, abs=0.1)

    cuerpo = next(linea for linea in lineas if "Primera linea" in linea["texto"])
    assert cuerpo["negrita"] == pytest.approx(0.0)
    assert cuerpo["tamano"] == pytest.approx(10.0, abs=0.1)

    item = next(linea for linea in lineas if "item con vineta" in linea["texto"])
    assert item["es_vineta"] is True
    assert item["sangria"] == pytest.approx(38.0, abs=0.5)

    assert all(0.0 <= linea["negrita"] <= 1.0 for linea in lineas)
    assert all(linea["alto_pagina"] == pytest.approx(842.0, abs=0.1) for linea in lineas)


def test_pdf_real_del_corpus_si_esta_disponible():
    if not CORPUS.is_file():
        pytest.skip(f"falta el PDF de referencia: {CORPUS}")
    lineas = lineas_de_pdf(CORPUS)

    assert len(lineas) > 500
    assert len({linea["pagina"] for linea in lineas}) > 5
    assert [linea["indice"] for linea in lineas] == list(range(len(lineas)))
    assert any("BOLILLA" in linea["texto"].upper() for linea in lineas)
    assert all(isinstance(linea["es_vineta"], bool) for linea in lineas)
    assert all(0.0 <= linea["negrita"] <= 1.0 for linea in lineas)


def test_ingerir_por_defecto_escribe_lineas_y_opt_out_no(tmp_path):
    ruta = tmp_path / "proyecto"
    (ruta / "raw").mkdir(parents=True)
    shutil.copy(_pdf(tmp_path), ruta / "raw" / "demo.pdf")

    ingerir(ruta)
    assert (ruta / "work" / "lineas.json").exists()

    datos = json.loads((ruta / "work" / "extracted.json").read_text(encoding="utf-8"))
    fuente = datos["fuentes"][0]
    assert "lineas" not in fuente
    assert set(fuente["texto"][0]) == {"pagina", "texto", "chars"}

    otra = tmp_path / "sin_lineas"
    (otra / "raw").mkdir(parents=True)
    shutil.copy(_pdf(tmp_path), otra / "raw" / "demo.pdf")
    ingerir(otra, formato=False)
    assert not (otra / "work" / "lineas.json").exists()


def test_ingerir_con_formato_escribe_lineas_aparte(tmp_path):
    ruta = tmp_path / "proyecto"
    (ruta / "raw").mkdir(parents=True)
    shutil.copy(_pdf(tmp_path), ruta / "raw" / "demo.pdf")

    ingerir(ruta, formato=True)

    datos = json.loads((ruta / "work" / "lineas.json").read_text(encoding="utf-8"))
    assert datos["totales"]["fuentes"] == 1
    assert datos["totales"]["lineas"] == len(datos["fuentes"][0]["lineas"])
    assert datos["fuentes"][0]["archivo"] == "demo.pdf"
    assert datos["fuentes"][0]["lineas"][0]["pagina"] == 1

    extraido = json.loads((ruta / "work" / "extracted.json").read_text(encoding="utf-8"))
    assert "lineas" not in extraido["fuentes"][0]


def test_cli_ingest_formato_escribe_lineas(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    shutil.copy(_pdf(tmp_path), carpeta / "demo.pdf")

    assert main(["ingest", str(carpeta), "--proyecto", "demo"]) == 0
    proyecto = tmp_path / "home" / "proyectos" / "demo"
    assert (proyecto / "work" / "lineas.json").is_file()

    assert main(
        ["ingest", str(carpeta), "--proyecto", "sin-formato", "--sin-lineas"]
    ) == 0
    otro = tmp_path / "home" / "proyectos" / "sin-formato"
    assert not (otro / "work" / "lineas.json").exists()


def test_cli_lineas_backfill_sin_tocar_extracted(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    shutil.copy(_pdf(tmp_path), carpeta / "demo.pdf")

    assert main(
        ["ingest", str(carpeta), "--proyecto", "demo", "--sin-lineas"]
    ) == 0
    proyecto = tmp_path / "home" / "proyectos" / "demo"
    extracted = proyecto / "work" / "extracted.json"
    antes = extracted.read_bytes()
    assert not (proyecto / "work" / "lineas.json").exists()

    assert main(["lineas", "demo"]) == 0
    assert (proyecto / "work" / "lineas.json").is_file()
    assert extracted.read_bytes() == antes
