"""Formatos académicos: una sola fuente de verdad y ningún rechazo silencioso.

Cubre la lista de entradas, la conversión a PDF y la ingesta de originales de
oficina con su PDF gemelo. La ruta de un ``.doc`` binario se prueba con un mock
de ``subprocess``: no hay generador fiable de ese formato. La integración real
usa LibreOffice para armar un ``.odt`` y convertirlo.
"""

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from fenix_engine import cli, conversion
from fenix_engine.conversion import convertir_a_pdf, preparar_convertibles
from fenix_engine.fidelidad import evaluar_fuente, reflow_paquete
from fenix_engine.formatos import (
    CONVERTIBLES,
    ENTRADAS,
    FAMILIAS,
    es_convertible,
    es_entrada,
    filtro_pdf,
    motivo_sin_soporte,
)
from fenix_engine.ingest import ingerir
from fenix_engine.paths import crear

ESPERADOS = {
    ".pdf",
    ".doc",
    ".docx",
    ".odt",
    ".rtf",
    ".ppt",
    ".pptx",
    ".odp",
    ".xls",
    ".xlsx",
    ".ods",
}


# --------------------------------------------------------------------------- #
# Lista de formatos
# --------------------------------------------------------------------------- #


def test_entradas_incluye_los_formatos_pedidos():
    assert ESPERADOS <= ENTRADAS
    assert ".docm" in ENTRADAS and ".pptm" in ENTRADAS
    assert CONVERTIBLES == ENTRADAS - {".pdf"}


@pytest.mark.parametrize("extension", sorted(ENTRADAS))
def test_es_entrada_acepta_la_extension_y_sus_mayusculas(extension):
    assert es_entrada(extension)
    assert es_entrada(extension.upper())
    assert es_entrada(extension.lstrip("."))
    assert es_entrada(Path(f"programa{extension}"))


def test_es_convertible_es_todo_menos_pdf():
    assert not es_convertible(".pdf")
    assert not es_convertible(".PDF")
    for extension in CONVERTIBLES:
        assert es_convertible(extension)
        assert es_convertible(extension.upper())


def test_formato_ajeno_se_rechaza_con_un_motivo_que_explica():
    for extension in (".txt", ".jpg", ".zip", ".exe"):
        assert not es_entrada(extension)
        assert not es_convertible(extension)
        motivo = motivo_sin_soporte(extension)
        assert extension in motivo
        assert "Formatos aceptados" in motivo
        assert ".xlsx" in motivo


def test_motivo_sin_soporte_vacio_o_soportado():
    assert motivo_sin_soporte(".doc") == ""
    assert motivo_sin_soporte(".pdf") == ""
    assert "no tiene extensión" in motivo_sin_soporte("")


def test_familias_y_filtros_cubren_todos_los_convertibles():
    assert set(FAMILIAS) == set(CONVERTIBLES)
    assert filtro_pdf(".docx") == "writer_pdf_Export"
    assert filtro_pdf(".pptx") == "impress_pdf_Export"
    assert filtro_pdf(".xlsx") == "calc_pdf_Export"
    assert filtro_pdf(".pdf") is None


# --------------------------------------------------------------------------- #
# Ingesta: original de oficina + PDF gemelo
# --------------------------------------------------------------------------- #


def _pdf(tmp_path: Path, textos: list[str], nombre: str = "programa.pdf") -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for texto in textos:
        pagina = doc.new_page(width=595, height=842)
        pagina.insert_text((72, 100), texto, fontsize=11)
    ruta = tmp_path / nombre
    doc.save(ruta)
    doc.close()
    return ruta


def test_ingest_usa_el_pdf_gemelo_del_no_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    ruta = crear("gemelo")
    raw = ruta / "raw"
    (raw / "programa.pptx").write_bytes(b"PK\x03\x04 powerpoint simulado")
    _pdf(raw, ["PROGRAMA DE SOCIOLOGIA", "UNIDAD PRIMERA"], "programa.pdf")

    datos = ingerir(ruta)

    assert len(datos["fuentes"]) == 1
    fuente = datos["fuentes"][0]
    assert fuente["archivo"] == "programa.pptx"
    assert fuente["estado"] == "convertido"
    assert fuente["pdf"] == "programa.pdf"
    assert fuente["paginas"] == 2
    assert "SOCIOLOGIA" in fuente["texto"][0]["texto"]


def test_ingest_sin_pdf_gemelo_queda_pendiente_conversion(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    ruta = crear("pendiente")
    (ruta / "raw" / "programa.rtf").write_bytes(b"{\\rtf1 programa}")

    datos = ingerir(ruta)

    fuente = datos["fuentes"][0]
    assert fuente["estado"] == "pendiente_conversion"
    assert "texto" not in fuente
    assert fuente["paginas"] == 0
    assert "programa.pdf" in fuente["motivo"]


def test_ingest_marca_formato_no_soportado(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    ruta = crear("ajeno")
    (ruta / "raw" / "notas.txt").write_text("hola", encoding="utf-8")

    fuente = ingerir(ruta)["fuentes"][0]

    assert fuente["estado"] == "formato_no_soportado"
    assert ".txt" in fuente["motivo"]


# --------------------------------------------------------------------------- #
# Fidelidad sobre el PDF convertido
# --------------------------------------------------------------------------- #


def test_fidelidad_pptx_convertido_no_exige_paquete(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    originales = tmp_path / "originales"
    originales.mkdir()
    (originales / "clase.pptx").write_bytes(b"PK\x03\x04 presentacion")
    _pdf(tmp_path, ["DIAPOSITIVA UNO", "DIAPOSITIVA DOS"], "clase.pdf")

    informe = evaluar_fuente(originales / "clase.pptx")

    assert informe["tipo"] == "pptx"
    assert informe["pdf"] == "clase.pdf"
    assert informe["reflow"] == {
        "reflow": None,
        "acuerdo": None,
        "umbral": 0.90,
        "motivo": "sin_paquete_legible",
        "pdf": "clase.pdf",
    }
    assert informe["bandera"] == "ok"
    assert len(informe["paginas"]) == 2


def test_reflow_paquete_para_rtf_no_lee_paquete(tmp_path):
    pdf = tmp_path / "programa.pdf"

    informe = reflow_paquete(tmp_path / "programa.rtf", pdf)

    assert informe["reflow"] is None
    assert informe["motivo"] == "sin_paquete_legible"
    assert informe["pdf"] == "programa.pdf"


def test_reflow_paquete_lee_el_odt_contra_el_pdf(tmp_path):
    texto = "contenidos minimos de la materia"
    odt = tmp_path / "programa.odt"
    parrafos = "".join(
        f"<text:p>{escape(linea)}</text:p>" for linea in texto.splitlines()
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text>{parrafos}</office:text></office:body>"
        "</office:document-content>"
    )
    with zipfile.ZipFile(odt, "w") as paquete:
        paquete.writestr("content.xml", content)
    pdf = _pdf(tmp_path, [texto], "programa.pdf")

    informe = reflow_paquete(odt, pdf)

    assert informe["reflow"] is False
    assert informe["acuerdo"] == 1.0
    assert informe["caracteres_paquete"] > 0
    assert "caracteres_docx" not in informe


# --------------------------------------------------------------------------- #
# Conversión
# --------------------------------------------------------------------------- #


def test_doc_binario_usa_libreoffice_via_subprocess(tmp_path, monkeypatch):
    origen = tmp_path / "programa.doc"
    origen.write_bytes(b"\xd0\xcf\x11\xe0 documento binario simulado")

    def falso_run(orden, **_kwargs):
        destino = Path(orden[orden.index("--outdir") + 1])
        _pdf(destino, ["PROGRAMA DE LA MATERIA"], f"{origen.stem}.pdf")
        return subprocess.CompletedProcess(orden, 0, stdout="convert", stderr="")

    monkeypatch.setattr(conversion.subprocess, "run", falso_run)

    pdf, motivo = convertir_a_pdf(origen, tmp_path)

    assert motivo == ""
    assert pdf == tmp_path / "programa.pdf"
    assert pdf.is_file()


def test_fallo_de_conversion_reporta_el_motivo(tmp_path, monkeypatch):
    origen = tmp_path / "programa.doc"
    origen.write_bytes(b"\xd0\xcf\x11\xe0 documento binario simulado")

    def falso_run(orden, **_kwargs):
        return subprocess.CompletedProcess(orden, 1, stdout="", stderr="no filter")

    monkeypatch.setattr(conversion.subprocess, "run", falso_run)

    pdf, motivo = convertir_a_pdf(origen, tmp_path)

    assert pdf is None
    assert "no filter" in motivo
    assert "código 1" in motivo


def test_preparar_convertibles_archiva_el_original(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "programa.rtf").write_bytes(b"{\\rtf1 programa}")
    _pdf(raw, ["TEXTO"], "programa.pdf")

    resultados = preparar_convertibles(raw)

    assert resultados[0]["ok"] is True
    assert resultados[0]["motivo"] == "pdf_existente"
    assert not (raw / "programa.rtf").exists()
    assert (raw / "originales" / "programa.rtf").exists()


# --------------------------------------------------------------------------- #
# CLI: un fallo no corta el lote ni descarta archivos
# --------------------------------------------------------------------------- #


def test_cli_ingest_sigue_si_una_conversion_falla(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    _pdf(carpeta, ["PROGRAMA DE LA MATERIA"], "notas.pdf")
    (carpeta / "programa.rtf").write_bytes(b"{\\rtf1 programa}")

    def falla(_archivo, _destino):
        return None, "LibreOffice no está instalado (prueba)"

    monkeypatch.setattr(cli, "_convertir_a_pdf", falla)

    codigo = cli.main(["ingest", str(carpeta), "--proyecto", "lote"])

    assert codigo == 0
    salida = capsys.readouterr().out
    assert "pendiente_conversion" in salida
    datos = json.loads(
        (
            tmp_path / "home" / "proyectos" / "lote" / "work" / "extracted.json"
        ).read_text(encoding="utf-8")
    )
    estados = {fuente["archivo"]: fuente.get("estado") for fuente in datos["fuentes"]}
    assert estados == {"notas.pdf": None, "programa.rtf": "pendiente_conversion"}


# --------------------------------------------------------------------------- #
# Integración real con LibreOffice
# --------------------------------------------------------------------------- #


def test_odt_generado_con_libreoffice_se_convierte_e_ingiere(tmp_path, monkeypatch):
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        pytest.skip("LibreOffice no está instalado")
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    texto = tmp_path / "programa.txt"
    texto.write_text(
        "PROGRAMA DE TEORIA SOCIOLOGICA\nUNIDAD 1: La sociedad\n"
        "UNIDAD 2: Los clasicos\n",
        encoding="utf-8",
    )
    perfil = (tmp_path / "perfil-lo").as_uri()
    proc = subprocess.run(
        [
            soffice,
            "--headless",
            "--norestore",
            f"-env:UserInstallation={perfil}",
            "--convert-to",
            "odt",
            "--outdir",
            str(tmp_path),
            str(texto),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    odt = tmp_path / "programa.odt"
    if proc.returncode != 0 or not odt.is_file():
        pytest.skip(f"LibreOffice no pudo generar el ODT: {proc.stderr[:200]}")

    ruta = crear("integracion")
    shutil.copy2(odt, ruta / "raw" / "programa.odt")
    resultados = preparar_convertibles(ruta / "raw")
    assert resultados[0]["ok"], resultados[0]["motivo"]

    datos = ingerir(ruta)
    fuente = datos["fuentes"][0]

    # La CLI archiva el original: en raw/ queda el PDF convertido, que es el
    # que fija la paginación. El .odt original se conserva en originales/.
    assert fuente["archivo"] == "programa.pdf"
    assert fuente["paginas"] >= 1
    completo = " ".join(pagina["texto"] for pagina in fuente["texto"])
    assert "SOCIOLOGICA" in completo
    assert (ruta / "raw" / "originales" / "programa.odt").is_file()


def test_console_usa_la_misma_lista_de_formatos():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console"))
    import verificador  # noqa: PLC0415

    assert verificador.EXTENSIONES == set(ENTRADAS)
