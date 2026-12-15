"""Fidelidad de la entrada: dos motores, métricas por página y artefacto auditable."""

import json
import shutil
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from fenix_engine import fidelidad
from fenix_engine.cli import main
from fenix_engine.fidelidad import (
    FIDELIDAD_VERSION,
    FidelidadNoDisponible,
    comparar,
    evaluar_fuente,
    extraer_poppler,
    guardar_fidelidad,
    reflow_docx,
)
from fenix_engine.paths import crear

CORPUS = Path.home() / "Desktop" / "corpus-programas" / "02-derecho-civil-I-unlp.pdf"
CLAVES_PAGINA = {
    "pagina",
    "acuerdo",
    "orden",
    "artefactos",
    "densidad_rel",
    "bandera",
    "motivo",
    "motores",
}


def _lecturas(textos: list[str]) -> list[dict]:
    return [
        {"pagina": indice, "texto": texto, "chars": len(texto)}
        for indice, texto in enumerate(textos, start=1)
    ]


def _pdf(tmp_path: Path, lineas: list[str], nombre: str = "demo.pdf") -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    pagina = doc.new_page(width=595, height=842)
    for indice, linea in enumerate(lineas):
        pagina.insert_text((72, 100 + indice * 18), linea, fontsize=11)
    ruta = tmp_path / nombre
    doc.save(ruta)
    doc.close()
    return ruta


def _pdf_paginas(tmp_path: Path, textos: list[str], nombre: str = "dos.pdf") -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for texto in textos:
        pagina = doc.new_page(width=595, height=842)
        pagina.insert_text((72, 100), texto, fontsize=11)
    ruta = tmp_path / nombre
    doc.save(ruta)
    doc.close()
    return ruta


def _docx(tmp_path: Path, texto: str, nombre: str = "programa.docx") -> Path:
    ruta = tmp_path / nombre
    cuerpo = "".join(
        f"<w:p><w:r><w:t>{escape(linea)}</w:t></w:r></w:p>"
        for linea in texto.splitlines()
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{cuerpo}</w:body></w:document>"
    )
    with zipfile.ZipFile(ruta, "w") as paquete:
        paquete.writestr("word/document.xml", xml)
    return ruta


def test_acuerdo_alto_entre_textos_casi_iguales():
    mupdf = _lecturas(["La comunicación comunitaria es un campo de intervención social."])
    poppler = _lecturas(["La comunicación comunitaria es un campo de intervención social"])

    informe = comparar(mupdf, poppler)
    pagina = informe["paginas"][0]

    assert pagina["acuerdo"] == 1.0
    assert pagina["orden"] == 1.0
    assert pagina["bandera"] == "ok"
    assert pagina["motivo"] is None
    assert informe["resumen"] == {"ok": 1, "dudosas": 0, "rotas": 0}


def test_acuerdo_bajo_con_palabras_cambiadas():
    mupdf = _lecturas(["alfa beta gamma delta epsilon zeta eta theta"])
    poppler = _lecturas(["uno dos tres cuatro cinco seis siete ocho"])

    pagina = comparar(mupdf, poppler)["paginas"][0]

    assert pagina["acuerdo"] == 0.0
    assert pagina["bandera"] == "rota"
    assert pagina["motivo"] == "acuerdo_roto"


def test_acuerdo_parcial_queda_dudosa():
    mupdf = _lecturas(["alfa beta gamma delta epsilon zeta eta theta iota kappa"])
    poppler = _lecturas(["alfa beta gamma delta epsilon zeta eta theta iota lambda"])

    pagina = comparar(mupdf, poppler)["paginas"][0]

    assert 0.60 <= pagina["acuerdo"] < 0.90
    assert pagina["bandera"] == "dudosa"
    assert pagina["motivo"] == "acuerdo_bajo"


def test_orden_bajo_con_lineas_invertidas():
    lineas = [
        "alfa beta gamma uno",
        "delta epsilon zeta dos",
        "eta theta iota tres",
    ]
    mupdf = _lecturas(["\n".join(lineas)])
    poppler = _lecturas(["\n".join(reversed(lineas))])

    pagina = comparar(mupdf, poppler)["paginas"][0]

    assert pagina["acuerdo"] == 1.0
    assert pagina["orden"] == 0.0
    assert pagina["bandera"] == "dudosa"
    assert pagina["motivo"] == "orden_bajo"


def test_orden_alto_con_el_mismo_orden():
    texto = "\n".join(["alfa beta gamma uno", "delta epsilon zeta dos"])

    pagina = comparar(_lecturas([texto]), _lecturas([texto]))["paginas"][0]

    assert pagina["orden"] == 1.0
    assert pagina["bandera"] == "ok"


def test_artefactos_detectan_ligaduras_y_reemplazo():
    mupdf = _lecturas(["ﬁ\ufffd error"])
    poppler = _lecturas(["fi error"])

    artefactos = comparar(mupdf, poppler)["paginas"][0]["artefactos"]

    assert artefactos["ligaduras"] == 1
    assert artefactos["reemplazo"] == 1
    assert artefactos["total"] == 2


def test_artefactos_detectan_guiones_y_espacios_perdidos():
    texto = "comuni-\ncación de lacomunicación GENERAL-\nCátedra de las cosas"
    # "de las cosas" está bien espaciado y "GENERAL-" separa, no corta palabra:
    # ninguno de los dos debe contar como artefacto.

    artefactos = comparar(_lecturas([texto]), _lecturas([texto]))["paginas"][0][
        "artefactos"
    ]

    assert artefactos["guiones"] == 2  # una por motor
    assert artefactos["espacios"] == 2  # una por motor
    assert artefactos["ligaduras"] == 0


def test_densidad_baja_marca_rota():
    larga = " ".join(["palabra"] * 100)
    corta = "texto corto"
    textos = [larga, larga, corta]

    informe = comparar(_lecturas(textos), _lecturas(textos))

    assert informe["paginas"][0]["bandera"] == "ok"
    assert informe["paginas"][2]["densidad_rel"] < 0.25
    assert informe["paginas"][2]["bandera"] == "rota"
    assert informe["paginas"][2]["motivo"] == "densidad_baja"
    assert informe["resumen"]["rotas"] == 1


def test_pagina_faltante_en_un_motor_es_rota():
    primera = "primera pagina con texto suficiente para medir la densidad"
    segunda = "segunda pagina con texto suficiente para medir la densidad"
    mupdf = _lecturas([primera, segunda])
    poppler = _lecturas([primera])

    informe = comparar(mupdf, poppler)

    assert informe["paginas"][0]["bandera"] == "ok"
    faltante = informe["paginas"][1]
    assert faltante["pagina"] == 2
    assert faltante["acuerdo"] == 0.0
    assert faltante["bandera"] == "rota"
    assert faltante["motivo"] == "pagina_faltante_poppler"
    assert informe["resumen"]["rotas"] == 1


def test_reflow_docx_detectado(tmp_path):
    docx = _docx(tmp_path, "contenidos minimos de la materia")
    pdf = _pdf(tmp_path, ["bibliografia obligatoria de la carrera"], "programa.pdf")

    informe = reflow_docx(docx, pdf)

    assert informe["reflow"] is True
    assert informe["acuerdo"] < 0.90
    assert informe["pdf"] == "programa.pdf"
    assert informe["caracteres_docx"] > 0
    assert informe["caracteres_pdf"] > 0


def test_reflow_docx_no_detectado(tmp_path):
    texto = "contenidos minimos de la materia"
    docx = _docx(tmp_path, texto)
    pdf = _pdf(tmp_path, [texto], "programa.pdf")

    informe = reflow_docx(docx, pdf)

    assert informe["reflow"] is False
    assert informe["acuerdo"] == 1.0


def test_reflow_docx_reconstruye_guiones_de_linea(tmp_path):
    docx = _docx(tmp_path, "comunicacion comunitaria")
    pdf = _pdf(tmp_path, ["comuni-", "cacion comunitaria"], "programa.pdf")

    informe = reflow_docx(docx, pdf)

    assert informe["reflow"] is False
    assert informe["acuerdo"] == 1.0


def test_extraer_poppler_separa_paginas(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    pdf = _pdf_paginas(tmp_path, ["PRIMERA PAGINA", "SEGUNDA PAGINA"])

    paginas = extraer_poppler(pdf)

    assert [pagina["pagina"] for pagina in paginas] == [1, 2]
    assert "PRIMERA" in paginas[0]["texto"]
    assert "SEGUNDA" in paginas[1]["texto"]
    assert all(pagina["chars"] > 0 for pagina in paginas)


def test_extraer_poppler_sin_binario_levanta(monkeypatch):
    monkeypatch.setattr(fidelidad, "which", lambda _nombre: None)

    with pytest.raises(FidelidadNoDisponible, match="pdftotext"):
        extraer_poppler(Path("no-existe.pdf"))


def test_evaluar_fuente_pdf(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    pdf = _pdf_paginas(tmp_path, ["PROGRAMA DE LA MATERIA", "UNIDAD PRIMERA"])

    informe = evaluar_fuente(pdf)

    assert informe["fuente"] == "dos.pdf"
    assert informe["tipo"] == "pdf"
    assert len(informe["paginas"]) == 2
    assert sum(informe["resumen"].values()) == 2
    assert informe["bandera"] == "ok"
    assert CLAVES_PAGINA <= set(informe["paginas"][0])


def test_evaluar_fuente_docx_sin_pdf_es_dudosa(tmp_path):
    docx = _docx(tmp_path, "programa de la materia")

    informe = evaluar_fuente(docx)

    assert informe["tipo"] == "docx"
    assert informe["paginas"] == []
    assert informe["bandera"] == "dudosa"
    assert informe["motivo"] == "sin_pdf_convertido"
    assert informe["reflow"]["motivo"] == "sin_pdf_convertido"


def test_evaluar_fuente_docx_con_pdf_sin_reflow(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    texto = "contenidos minimos de la materia"
    _docx(tmp_path, texto)
    _pdf(tmp_path, [texto], "programa.pdf")

    informe = evaluar_fuente(tmp_path / "programa.docx")

    assert informe["tipo"] == "docx"
    assert informe["pdf"] == "programa.pdf"
    assert informe["reflow"]["reflow"] is False
    assert len(informe["paginas"]) == 1
    assert informe["bandera"] == "ok"


def test_guardar_fidelidad_escribe_json(tmp_path):
    textos = ["alfa beta gamma", "delta epsilon zeta"]
    comparacion = comparar(_lecturas(textos), _lecturas(textos))
    evaluacion = {
        "fuente": "demo.pdf",
        "tipo": "pdf",
        "paginas": comparacion["paginas"],
        "resumen": comparacion["resumen"],
        "bandera": "ok",
    }

    destino = guardar_fidelidad(
        tmp_path, [evaluacion], fecha="2026-12-13T00:00:00+00:00"
    )

    assert destino == tmp_path / "work" / "fidelidad.json"
    datos = json.loads(destino.read_text(encoding="utf-8"))
    assert set(datos) == {"fuentes", "resumen", "documentos", "version", "fecha"}
    assert datos["version"] == FIDELIDAD_VERSION
    assert datos["fecha"] == "2026-12-13T00:00:00+00:00"
    assert datos["resumen"] == {"ok": 2, "dudosas": 0, "rotas": 0}
    assert datos["documentos"] == {"ok": 1, "dudosa": 0, "rota": 0}
    assert datos["fuentes"][0]["fuente"] == "demo.pdf"


def test_determinismo(tmp_path):
    textos = ["alfa beta gamma", "delta epsilon zeta"]

    primera = comparar(_lecturas(textos), _lecturas(textos))
    segunda = comparar(_lecturas(textos), _lecturas(textos))
    assert primera == segunda

    evaluacion = {
        "fuente": "demo.pdf",
        "tipo": "pdf",
        "paginas": primera["paginas"],
        "resumen": primera["resumen"],
        "bandera": "ok",
    }
    fecha = "2026-12-13T00:00:00+00:00"
    uno = guardar_fidelidad(tmp_path / "uno", [evaluacion], fecha=fecha)
    dos = guardar_fidelidad(tmp_path / "dos", [evaluacion], fecha=fecha)
    assert uno.read_text(encoding="utf-8") == dos.read_text(encoding="utf-8")


def test_cli_ingest_fidelidad_no_cambia_extracted(tmp_path, monkeypatch):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    _pdf(carpeta, ["PROGRAMA DE LA MATERIA", "UNIDAD PRIMERA"], "demo.pdf")

    assert main(["ingest", str(carpeta), "--proyecto", "demo"]) == 0
    extracted = tmp_path / "home" / "proyectos" / "demo" / "work" / "extracted.json"
    antes = extracted.read_bytes()
    import os

    os.utime(extracted, (1_000_000_000, 1_000_000_000))
    mtime_antes = extracted.stat().st_mtime_ns

    assert (
        main(["ingest", str(carpeta), "--proyecto", "demo", "--fidelidad"]) == 0
    )

    assert extracted.read_bytes() == antes
    assert extracted.stat().st_mtime_ns == mtime_antes
    fidelidad_json = extracted.parent / "fidelidad.json"
    datos = json.loads(fidelidad_json.read_text(encoding="utf-8"))
    assert datos["fuentes"][0]["fuente"] == "demo.pdf"
    assert datos["resumen"]["rotas"] == 0


def test_cli_fidelity_mide_sin_reingestar(tmp_path, monkeypatch):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    _pdf(carpeta, ["PROGRAMA DE LA MATERIA", "UNIDAD PRIMERA"], "demo.pdf")
    assert main(["ingest", str(carpeta), "--proyecto", "demo", "--sin-lineas"]) == 0
    proyecto = tmp_path / "home" / "proyectos" / "demo"
    extracted = proyecto / "work" / "extracted.json"
    antes = extracted.read_bytes()
    assert main(["fidelity", "demo"]) == 0
    assert extracted.read_bytes() == antes
    assert (proyecto / "work" / "fidelidad.json").is_file()


def test_cli_fidelidad_sale_1_con_paginas_rotas(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    _pdf(carpeta, ["PROGRAMA DE LA MATERIA"], "roto.pdf")
    crear("demo")
    entrada = {
        "fuente": "roto.pdf",
        "tipo": "pdf",
        "paginas": [
            {
                "pagina": 1,
                "acuerdo": 0.0,
                "orden": 0.0,
                "artefactos": {
                    "ligaduras": 0,
                    "reemplazo": 0,
                    "guiones": 0,
                    "espacios": 0,
                    "total": 0,
                },
                "densidad_rel": 0.0,
                "bandera": "rota",
                "motivo": "acuerdo_roto",
                "motores": {},
            }
        ],
        "resumen": {"ok": 0, "dudosas": 0, "rotas": 1},
        "bandera": "rota",
    }
    monkeypatch.setattr("fenix_engine.cli.evaluar_fuente", lambda _archivo: entrada)

    codigo = main(
        ["ingest", str(carpeta), "--proyecto", "demo", "--fidelidad"]
    )

    assert codigo == 1


def test_cli_fidelidad_sin_motor_sale_2(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "home"))
    carpeta = tmp_path / "entrada"
    carpeta.mkdir()
    _pdf(carpeta, ["PROGRAMA DE LA MATERIA"], "demo.pdf")
    crear("demo")

    def _falla(_archivo):
        raise FidelidadNoDisponible("falta pdftotext")

    monkeypatch.setattr("fenix_engine.cli.evaluar_fuente", _falla)

    codigo = main(
        ["ingest", str(carpeta), "--proyecto", "demo", "--fidelidad"]
    )

    assert codigo == 2


def test_corpus_real_en_solo_lectura():
    if not CORPUS.exists():
        pytest.skip("falta el PDF del corpus")
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext no está instalado")

    informe = evaluar_fuente(CORPUS)

    assert informe["tipo"] == "pdf"
    assert informe["paginas"]
    assert informe["bandera"] in {"ok", "dudosa", "rota"}
    assert sum(informe["resumen"].values()) == len(informe["paginas"])
    assert CLAVES_PAGINA <= set(informe["paginas"][0])
