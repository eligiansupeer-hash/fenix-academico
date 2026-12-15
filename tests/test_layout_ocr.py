"""Layout geométrico y OCR condicional (solo páginas sin texto)."""

from pathlib import Path

from fenix_engine.layout import extraer_pdf_reordenado, layout_recomendado, ordenar_bloques
from fenix_engine.ocr import extraer_pdf_con_ocr, ocr_pagina, paginas_sin_texto


def _pdf_dos_columnas(tmp_path: Path) -> Path:
    pymupdf = __import__("pytest").importorskip("pymupdf")
    doc = pymupdf.open()
    pagina = doc.new_page(width=600, height=800)
    # Insertar primero la columna derecha para comprobar que se reordena.
    for i, texto in enumerate(["DERECHA UNO", "DERECHA DOS"]):
        pagina.insert_text((360, 100 + i * 24), texto, fontsize=11)
    for i, texto in enumerate(["IZQUIERDA UNO", "IZQUIERDA DOS"]):
        pagina.insert_text((50, 100 + i * 24), texto, fontsize=11)
    ruta = tmp_path / "dos_columnas.pdf"
    doc.save(ruta)
    doc.close()
    return ruta


def _pdf_mixto(tmp_path: Path) -> Path:
    pymupdf = __import__("pytest").importorskip("pymupdf")
    doc = pymupdf.open()
    p1 = doc.new_page(width=600, height=800)
    p1.insert_text((50, 100), "PAGINA CON TEXTO NORMAL", fontsize=12)
    doc.new_page(width=600, height=800)  # página vacía
    ruta = tmp_path / "mixto.pdf"
    doc.save(ruta)
    doc.close()
    return ruta


def test_layout_detecta_dos_columnas_y_ordena_izquierda_primero(tmp_path):
    ruta = _pdf_dos_columnas(tmp_path)
    bloques = [
        {"texto": "R1", "x0": 360, "y0": 100, "x1": 500, "y1": 115},
        {"texto": "L1", "x0": 50, "y0": 100, "x1": 200, "y1": 115},
        {"texto": "R2", "x0": 360, "y0": 130, "x1": 500, "y1": 145},
        {"texto": "L2", "x0": 50, "y0": 130, "x1": 200, "y1": 145},
    ]
    orden = ordenar_bloques(bloques, 600)
    assert [b["texto"] for b in orden] == ["L1", "L2", "R1", "R2"]
    paginas = extraer_pdf_reordenado(ruta)
    texto = paginas[0]["texto"]
    assert texto.index("IZQUIERDA UNO") < texto.index("DERECHA UNO")


def test_layout_solo_se_recomienda_si_fidelidad_falla():
    assert layout_recomendado(
        {"fuentes": [{"paginas": [{"bandera": "ok", "motivo": None}]}]}
    ) is False
    assert layout_recomendado(
        {"fuentes": [{"paginas": [{"bandera": "dudosa", "motivo": "orden_bajo"}]}]}
    ) is True


def test_ocr_solo_en_pagina_sin_texto_y_degrada_sin_tesseract(tmp_path):
    import fenix_engine.ocr as ocr_mod

    ruta = _pdf_mixto(tmp_path)
    assert paginas_sin_texto(ruta) == [2]
    orig_which = ocr_mod.shutil.which
    orig_run = ocr_mod.subprocess.run
    ocr_mod.shutil.which = lambda _n: None
    try:
        texto_page = extraer_pdf_con_ocr(ruta)
    finally:
        ocr_mod.shutil.which = orig_which
    assert texto_page[0]["origen"] == "pymupdf"
    assert "PAGINA CON TEXTO" in texto_page[0]["texto"]
    assert texto_page[1]["origen"] == "sin_texto"
    assert texto_page[1]["error"] == "tesseract_no_instalado"

    # Con tesseract simulado, la página sin texto pasa por OCR y queda marcada.
    class Proc:
        returncode = 0
        stdout = b"TEXTO OCR DE PRUEBA"

    llamadas = []

    ocr_mod.shutil.which = lambda _n: "/usr/bin/tesseract"

    def fake_run(orden, **kwargs):
        llamadas.append(orden)
        return Proc()

    ocr_mod.subprocess.run = fake_run
    try:
        resultado = ocr_pagina(ruta, 2)
        filas = extraer_pdf_con_ocr(ruta)
    finally:
        ocr_mod.shutil.which = orig_which
        ocr_mod.subprocess.run = orig_run
    assert llamadas
    assert resultado["origen"] == "ocr"
    assert resultado["texto"] == "TEXTO OCR DE PRUEBA"
    assert "confianza" in resultado
    assert filas[0]["origen"] == "pymupdf"
    assert filas[1]["origen"] == "ocr"
    assert filas[1]["texto"] == "TEXTO OCR DE PRUEBA"
