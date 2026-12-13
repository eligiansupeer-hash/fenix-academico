"""Pruebas del arnés de aceptación del parser."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import tools.aceptacion as aceptacion  # noqa: E402

clasificar = aceptacion.clasificar
normalizar = aceptacion.normalizar


def test_clasificar_ok_ignora_numeracion_y_puntuacion_final():
    clasificacion, _ = clasificar("5.- El derecho objetivo.", "El derecho objetivo")
    assert clasificacion == "ok"


def test_clasificar_parser_corto_cuando_el_parser_corta_el_item():
    usuario = (
        "El patrimonio como garantía de los acreedores. Medidas para asegurar "
        "la ejecución de los bienes del deudor: a) medidas precautorias: embargo."
    )
    parser = (
        "El patrimonio como garantía de los acreedores. Medidas para asegurar "
        "la ejecución de los bienes del deudor"
    )
    clasificacion, causa = clasificar(usuario, parser)
    assert clasificacion == "parser_corto"
    assert "cortó" in causa


def test_clasificar_parser_largo_cuando_la_revision_es_prefijo():
    usuario = "Error como vicio de la voluntad. El principio"
    parser = (
        "Error como vicio de la voluntad. El principio de inexcusabilidad "
        "de la ignorancia de las leyes (art. 8)"
    )
    assert clasificar(usuario, parser)[0] == "parser_largo"


def test_clasificar_parser_largo_cuando_la_usuaria_copia_el_item_siguiente():
    usuario = (
        "Error como vicio de la voluntad. El principio de inexcusabilidad "
        "(art. 8). 3.- Dolo. Acepciones de la palabra."
    )
    parser = (
        "Error como vicio de la voluntad. El principio de inexcusabilidad "
        "(art. 8)"
    )
    clasificacion, causa = clasificar(usuario, parser)
    assert clasificacion == "parser_largo"
    assert "ítem siguiente" in causa


def test_clasificar_difiere_muestra_el_primer_caracter_distinto():
    clasificacion, causa = clasificar(
        "La forma del acto jurídico", "La forma del negocio jurídico"
    )
    assert clasificacion == "difiere"
    assert "primer diferencia" in causa
    assert "acto" in causa
    assert "negocio" in causa


def test_normalizar_guion_raya_comillas_y_espacios():
    assert normalizar("El acto – jurídico") == normalizar("El acto - jurídico")
    assert normalizar("“Hola”") == normalizar('"Hola"')
    assert normalizar("uno    dos\t tres") == "uno dos tres"


def test_normalizar_quita_separador_de_pagina_y_numeracion():
    texto = "uno\n──────── pág. 12/22 ────────\ndos"
    assert normalizar(texto) == "uno dos"
    assert normalizar("5.-  Texto.") == "Texto"
    assert normalizar("2-  Otro texto") == "Otro texto"


def test_normalizar_y_clasificar_textos_vacios_no_explotan():
    assert normalizar("") == ""
    assert clasificar("", "")[0] == "ok"
    assert clasificar("", "algo")[0] == "difiere"


def test_sin_carpeta_de_revisiones_es_skip_limpio(tmp_path):
    ausente = tmp_path / "no-existe"
    assert aceptacion.cargar_revisiones(ausente) == []
    resultado = aceptacion.ejecutar(ausente, tmp_path / "corpus")
    assert resultado.documentos == []
    assert resultado.exit_code == 0
    assert "No hay revisiones" in resultado.motivo


def test_documento_inexistente_se_informa_sin_excepcion(tmp_path):
    revisiones = tmp_path / "revisiones"
    revisiones.mkdir()
    revision = {
        "documento": "no-existe.pdf",
        "unidades": [
            {"codigo": "1", "parser": "UNO", "estado": "correcto", "correcto": ""}
        ],
        "puntos": [],
        "bibliografia": [],
    }
    (revisiones / "verificacion-x.json").write_text(
        json.dumps(revision), encoding="utf-8"
    )
    resultado = aceptacion.ejecutar(revisiones, tmp_path / "corpus")
    assert len(resultado.documentos) == 1
    documento = resultado.documentos[0]
    assert documento.estado == "faltante"
    assert resultado.exit_code == 1
    assert "no encontrado" in documento.problemas[0]


def test_resolver_documento_ignora_mayusculas_y_prefiere_pdf(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    pdf = corpus / "01-Teoria.PDF"
    pdf.write_bytes(b"")
    assert aceptacion.resolver_documento("01-teoria.pdf", corpus) == pdf

    (corpus / "x.docx").write_bytes(b"")
    (corpus / "x.pdf").write_bytes(b"")
    elegido = aceptacion.resolver_documento("x.docx", corpus)
    assert elegido is not None
    assert elegido.suffix.lower() == ".pdf"


def _revision_con_punto(
    *, estado, correcto, parser="Texto del parser", revision=None
):
    fila = {
        "codigo": "1.1",
        "parser": parser,
        "estado": estado,
        "correcto": correcto,
    }
    if revision is not None:
        fila["revision"] = revision
    return {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [fila],
        "bibliografia": [],
    }


def _revision_con_cita(
    *,
    estado,
    cruda="BORDA, Guillermo A. Tratado",
    correcto="",
    revision=None,
    indice=5,
):
    fila = {
        "indice": indice,
        "cruda": cruda,
        "estado": estado,
        "correcto": correcto,
    }
    if revision is not None:
        fila["revision"] = revision
    return {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [],
        "bibliografia": [fila],
    }


def _preparar_corpus(tmp_path, revision, monkeypatch, parsed):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "doc.pdf").write_bytes(b"")
    revisiones = tmp_path / "revisiones"
    revisiones.mkdir()
    (revisiones / "verificacion-x.json").write_text(
        json.dumps(revision), encoding="utf-8"
    )
    monkeypatch.setattr(aceptacion, "parsear_archivo", lambda archivo: parsed)
    return revisiones, corpus


def test_correcto_masiva_es_snapshot():
    fila = {
        "estado": "correcto",
        "revision": "masiva",
        "parser": "TEXTO GUARDADO",
        "correcto": "",
    }
    texto, tipo, _, negativa = aceptacion._verdad_item(fila, "parser")
    assert (texto, tipo, negativa) == (
        "TEXTO GUARDADO",
        aceptacion.SNAPSHOT,
        False,
    )


def test_correcto_sin_revision_es_desconocida():
    fila = {"estado": "correcto", "parser": "TEXTO GUARDADO", "correcto": ""}
    texto, tipo, causa, _ = aceptacion._verdad_item(fila, "parser")
    assert texto is None
    assert tipo == aceptacion.DESCONOCIDA
    assert "sin registro" in causa


def test_correcto_individual_sin_texto_es_verdad_humana():
    fila = {
        "estado": "correcto",
        "revision": "individual",
        "parser": "TEXTO FIRMADO",
        "correcto": "",
    }
    texto, tipo, _, negativa = aceptacion._verdad_item(fila, "parser")
    assert (texto, tipo, negativa) == (
        "TEXTO FIRMADO",
        aceptacion.VERDAD_HUMANA,
        False,
    )


def test_correcto_lleno_es_verdad_humana_en_los_dos_modos():
    fila = {"estado": "sin_revisar", "parser": "VIEJO", "correcto": "TEXTO HUMANO"}
    for modo in (aceptacion.MODO_REGRESION, aceptacion.MODO_ACEPTACION):
        texto, tipo, _, _ = aceptacion._verdad_item(fila, "parser", modo)
        assert (texto, tipo) == ("TEXTO HUMANO", aceptacion.VERDAD_HUMANA)


def test_falso_individual_es_verdad_humana_negativa():
    cita = {
        "estado": "falso",
        "revision": "individual",
        "cruda": "AR/DOC/3797/2014.",
        "correcto": "",
    }
    texto, tipo, _, negativa = aceptacion._verdad_cita(cita)
    assert (texto, tipo, negativa) == (
        "AR/DOC/3797/2014.",
        aceptacion.VERDAD_HUMANA,
        True,
    )


def test_falso_individual_con_texto_correcto_sigue_siendo_negativa():
    cita = {
        "estado": "falso",
        "revision": "individual",
        "cruda": "AR/DOC/3797/2014.",
        "correcto": "PEREZ, Juan. Otra cita completa.",
    }
    texto, tipo, _, negativa = aceptacion._verdad_cita(cita)
    assert (texto, tipo, negativa) == (
        "AR/DOC/3797/2014.",
        aceptacion.VERDAD_HUMANA,
        True,
    )


def test_falso_o_sin_revisar_sin_revision_no_usan_parser_como_verdad():
    for estado in ("falso", "sin_revisar"):
        fila = {"estado": estado, "parser": "VIEJO", "correcto": ""}
        texto, tipo, _, _ = aceptacion._verdad_item(fila, "parser")
        assert texto is None
        assert tipo in (aceptacion.DESCONOCIDA, aceptacion.SIN_VERDAD)


def test_aceptacion_exit_0_si_la_verdad_humana_coincide(tmp_path, monkeypatch):
    revision = _revision_con_punto(estado="sin_revisar", correcto="Texto del parser")
    parsed = {"unidades": [{"numero": 1, "titulo": "x", "puntos": [
        {"codigo": "1.1", "titulo": "Texto del parser"}]}], "citas": []}
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    assert resultado.exit_code == 0
    assert resultado.documentos[0].puntos.verdad_humana == 1
    assert resultado.documentos[0].puntos.ok == 1


def test_aceptacion_exit_1_si_la_verdad_humana_difiere(tmp_path, monkeypatch):
    revision = _revision_con_punto(
        estado="sin_revisar", correcto="Texto humano completo"
    )
    parsed = {"unidades": [{"numero": 1, "titulo": "x", "puntos": [
        {"codigo": "1.1", "titulo": "Texto"}]}], "citas": []}
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    assert resultado.exit_code == 1
    assert resultado.documentos[0].puntos.cortos == 1


def test_aceptacion_exit_2_si_una_verdad_humana_no_se_puede_comparar(tmp_path, monkeypatch):
    revision = _revision_con_punto(estado="sin_revisar", correcto="Texto humano")
    revisiones = tmp_path / "revisiones"
    revisiones.mkdir()
    (revisiones / "verificacion-x.json").write_text(
        json.dumps(revision), encoding="utf-8"
    )
    monkeypatch.setattr(
        aceptacion, "parsear_archivo", lambda archivo: {"unidades": [], "citas": []}
    )

    resultado = aceptacion.ejecutar(
        revisiones, tmp_path / "corpus", aceptacion.MODO_ACEPTACION
    )
    assert resultado.documentos[0].estado == "faltante"
    assert resultado.exit_code == 2
    humanas = [
        fila
        for fila in resultado.documentos[0].filas
        if fila.verdad == aceptacion.VERDAD_HUMANA
    ]
    assert humanas and humanas[0].clasificacion == "sin_comparar"


def test_aceptacion_no_cuenta_snapshots_como_aprobados(tmp_path, monkeypatch):
    revision = _revision_con_punto(
        estado="correcto", correcto="", parser="BASE", revision="masiva"
    )
    parsed = {"unidades": [{"numero": 1, "titulo": "x", "puntos": [
        {"codigo": "1.1", "titulo": "OTRO"}]}], "citas": []}
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    regresion = aceptacion.ejecutar(revisiones, corpus, aceptacion.MODO_REGRESION)
    aceptacion_modo = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    assert regresion.exit_code == 1
    assert aceptacion_modo.exit_code == 0
    assert aceptacion_modo.documentos[0].puntos.verdad_humana == 0
    assert aceptacion_modo.documentos[0].puntos.snapshots == 1


def test_aceptacion_reporta_firmadas_sin_registro(tmp_path, monkeypatch):
    revision = _revision_con_punto(estado="correcto", correcto="")
    parsed = {"unidades": [{"numero": 1, "titulo": "x", "puntos": [
        {"codigo": "1.1", "titulo": "Texto del parser"}]}], "citas": []}
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    assert resultado.exit_code == 0
    assert resultado.documentos[0].puntos.desconocidas == 1
    assert resultado.documentos[0].puntos.verdad_humana == 0


def test_informe_aceptacion_muestra_tres_columnas(tmp_path, monkeypatch, capsys):
    revision = _revision_con_punto(estado="correcto", correcto="")
    parsed = {"unidades": [{"numero": 1, "titulo": "x", "puntos": [
        {"codigo": "1.1", "titulo": "Texto del parser"}]}], "citas": []}
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    aceptacion.imprimir_aceptacion(resultado)
    salida = capsys.readouterr().out
    assert "verdad humana" in salida
    assert "firmadas s/registro" in salida
    assert "sin verdad" in salida
    assert "⚠ muestra insuficiente" in salida


def test_cita_se_compara_por_contenido_y_no_por_indice(tmp_path, monkeypatch):
    revision = _revision_con_cita(
        estado="correcto",
        revision="individual",
        cruda="BORDA, Guillermo A. Tratado",
        indice=5,
    )
    parsed = {
        "unidades": [],
        "citas": [
            {"cruda": "BORDA, Guillermo A. Tratado de Derecho Civil"},
            {"cruda": "OTRA COSA COMPLETAMENTE DISTINTA"},
        ],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.clasificacion == "ok_prefijo"
    assert resultado.exit_code == 0


def test_cita_ok_prefijo_cuando_la_verdad_es_prefijo_truncado(tmp_path, monkeypatch):
    revision = _revision_con_cita(
        estado="correcto",
        revision="individual",
        cruda="CIFUENTES Santos, Elementos de Derecho Civil",
    )
    parsed = {
        "unidades": [],
        "citas": [
            {
                "cruda": "CIFUENTES Santos, Elementos de Derecho Civil, "
                "Parte general, Buenos Aires, Astrea, 1999"
            }
        ],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    assert resultado.documentos[0].citas.prefijos == 1
    assert resultado.exit_code == 0


def test_verdad_negativa_que_sigue_existiendo_falla(tmp_path, monkeypatch):
    revision = _revision_con_cita(
        estado="falso",
        revision="individual",
        cruda="AR/DOC/3797/2014.",
    )
    parsed = {
        "unidades": [],
        "citas": [{"cruda": "AR/DOC/3797/2014."}],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.negativa is True
    assert fila.clasificacion == "difiere"
    assert "sigue como cita suelta" in fila.causa
    assert resultado.exit_code == 1


def test_verdad_negativa_ausente_pasa_aunque_el_texto_aparezca_dentro(tmp_path, monkeypatch):
    revision = _revision_con_cita(
        estado="falso",
        revision="individual",
        cruda="AR/DOC/3797/2014.",
    )
    parsed = {
        "unidades": [],
        "citas": [
            {
                "cruda": "PEREZ, Juan. La reforma del Código Civil, "
                "AR/DOC/3797/2014., Buenos Aires, 2015"
            }
        ],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.clasificacion == "ok_ausente"
    assert resultado.exit_code == 0


def test_verdad_negativa_codigo_reutilizado_con_otro_texto_es_ok_ausente(
    tmp_path, monkeypatch
):
    revision = _revision_con_punto(
        estado="falso",
        correcto="",
        parser="ORGANIZACIÓN Y SECUENCIA DE LOS CONTENIDOS Objetivos de la unidad",
        revision="individual",
    )
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "x",
                "puntos": [
                    {
                        "codigo": "1.3",
                        "titulo": "Algunas antinomias ¿superadas?: investigación "
                        "cuantitativa vs investigación cualitativa",
                    }
                ],
            }
        ],
        "citas": [],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.negativa is True
    assert fila.clasificacion == "ok_ausente"
    assert resultado.documentos[0].puntos.ausentes == 1
    assert resultado.exit_code == 0


def test_verdad_negativa_que_sigue_presente_difiere_aunque_cambie_el_codigo(
    tmp_path, monkeypatch
):
    revision = _revision_con_punto(
        estado="falso",
        correcto="",
        parser="La investigación como proceso y la noción de diseño",
        revision="individual",
    )
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "x",
                "puntos": [
                    {
                        "codigo": "9.9",
                        "titulo": "La investigación como proceso y la noción "
                        "de diseño",
                    }
                ],
            }
        ],
        "citas": [],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.clasificacion == "difiere"
    assert "9.9" in fila.causa
    assert resultado.exit_code == 1


def test_verdad_negativa_contenida_en_fila_mas_larga_es_presente_dentro_de(
    tmp_path, monkeypatch
):
    revision = _revision_con_punto(
        estado="falso",
        correcto="",
        parser="El proceso de la investigación social",
        revision="individual",
    )
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "x",
                "puntos": [
                    {
                        "codigo": "2.1",
                        "titulo": "El proceso de la investigación social "
                        "cuantitativa: fases y momentos",
                    }
                ],
            }
        ],
        "citas": [],
    }
    revisiones, corpus = _preparar_corpus(tmp_path, revision, monkeypatch, parsed)

    resultado = aceptacion.ejecutar(
        revisiones, corpus, aceptacion.MODO_ACEPTACION
    )
    fila = resultado.documentos[0].filas[0]
    assert fila.clasificacion == "presente_dentro_de"
    assert "2.1" in fila.causa
    assert resultado.documentos[0].puntos.dentro == 1
    assert resultado.exit_code == 1


def test_verdad_negativa_absorbida_por_la_correccion_humana_es_ok_ausente():
    """El fragmento marcado «falso» pertenece a una fila corregida: no es defecto."""
    clasificacion, causa = aceptacion._comparar_verdad_negativa(
        "Movimientos",
        [
            (
                "2.1",
                "-Problematización. Actores Sociales. Movimientos Sociales, "
                "grupos y organizaciones sociales.",
            )
        ],
        [
            (
                "2.1",
                "-Problematización. Actores Sociales.\nMovimientos\nSociales, "
                "grupos y organizaciones sociales.",
            )
        ],
    )
    assert clasificacion == "ok_ausente"
    assert "absorbida" in causa


def test_verdad_negativa_contenida_sigue_fallando_sin_correccion_humana():
    clasificacion, _ = aceptacion._comparar_verdad_negativa(
        "Movimientos",
        [("2.1", "Problematización. Actores Sociales. Movimientos Sociales.")],
        [("2.1", "Problematización. Actores Sociales.")],
    )
    assert clasificacion == "presente_dentro_de"


def test_verdad_negativa_prefiere_coincidencia_exacta_sobre_contenida():
    actuales = [
        ("1.1", "El texto inválido y algo más"),
        ("1.2", "El texto inválido"),
    ]
    clasificacion, causa = aceptacion._comparar_verdad_negativa(
        "El texto inválido", actuales
    )
    assert clasificacion == "difiere"
    assert "1.2" in causa


def test_pasada1_aporta_la_verdad_humana_cuando_el_json_no_la_tiene(tmp_path):
    base = {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [
            {"codigo": "1.1", "parser": "P", "estado": "correcto", "correcto": ""}
        ],
        "bibliografia": [],
    }
    pasada = {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [
            {
                "codigo": "1.1",
                "parser": "P",
                "estado": "sin_revisar",
                "correcto": "CORRECCIÓN HUMANA",
            }
        ],
        "bibliografia": [],
    }
    revisiones = tmp_path / "revisiones"
    revisiones.mkdir()
    (revisiones / "verificacion-x.json").write_text(
        json.dumps(base), encoding="utf-8"
    )
    (revisiones / "verificacion-x.json.pasada1").write_text(
        json.dumps(pasada), encoding="utf-8"
    )

    [(_, datos)] = aceptacion.cargar_revisiones(revisiones)
    fila = datos["puntos"][0]
    assert fila["correcto"] == "CORRECCIÓN HUMANA"
    assert fila["estado"] == "sin_revisar"
    assert any(".pasada1" in nota for nota in datos["_merge_notas"])


def test_pasada1_no_convierte_en_snapshot_una_fila_que_marco_falso(tmp_path):
    base = {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [],
        "bibliografia": [
            {
                "indice": 0,
                "cruda": "BORDA",
                "estado": "correcto",
                "revision": "individual",
                "correcto": "",
            }
        ],
    }
    pasada = {
        "documento": "doc.pdf",
        "unidades": [],
        "puntos": [],
        "bibliografia": [
            {
                "indice": 0,
                "cruda": "BORDA",
                "estado": "falso",
                "revision": "individual",
                "correcto": "",
            }
        ],
    }
    revisiones = tmp_path / "revisiones"
    revisiones.mkdir()
    (revisiones / "verificacion-x.json").write_text(
        json.dumps(base), encoding="utf-8"
    )
    (revisiones / "verificacion-x.json.pasada1").write_text(
        json.dumps(pasada), encoding="utf-8"
    )

    [(_, datos)] = aceptacion.cargar_revisiones(revisiones)
    fila = datos["bibliografia"][0]
    assert fila["estado"] == "falso"
    texto, tipo, _, negativa = aceptacion._verdad_cita(fila)
    assert (texto, tipo, negativa) == ("BORDA", aceptacion.VERDAD_HUMANA, True)


def test_comparar_revision_clasifica_los_casos_conocidos(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "doc.pdf").write_bytes(b"")
    revision = {
        "documento": "doc.pdf",
        "unidades": [
            {
                "codigo": "1",
                "parser": "BOLILLA I",
                "estado": "correcto",
                "revision": "masiva",
                "correcto": "",
            }
        ],
        "puntos": [
            {
                "codigo": "9.5",
                "parser": "El patrimonio. Bienes del deudor",
                "estado": "sin_revisar",
                "correcto": "5.- El patrimonio. Bienes del deudor: a) embargo.",
            },
            {
                "codigo": "12.3",
                "parser": "Escrituras – requisitos",
                "estado": "sin_revisar",
                "correcto": "3.- Escrituras - requisitos.",
            },
            {
                "codigo": "13.2",
                "parser": "Error. El principio",
                "estado": "sin_revisar",
                "correcto": "2- Error. El principio de inexcusabilidad. 3.- Dolo.",
            },
        ],
        "bibliografia": [
            {
                "indice": 0,
                "cruda": "BORDA, Guillermo",
                "estado": "correcto",
                "revision": "masiva",
                "correcto": "",
            }
        ],
    }
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "titulo": "BOLILLA I",
                "puntos": [
                    {"codigo": "9.5", "titulo": "El patrimonio. Bienes del deudor"},
                    {"codigo": "12.3", "titulo": "Escrituras - requisitos"},
                    {
                        "codigo": "13.2",
                        "titulo": "Error. El principio de inexcusabilidad",
                    },
                ],
            }
        ],
        "citas": [{"cruda": "BORDA, Guillermo A. Tratado de Derecho Civil"}],
    }
    monkeypatch.setattr(aceptacion, "parsear_archivo", lambda archivo: parsed)

    resultado = aceptacion.comparar_revision(
        tmp_path / "verificacion-x.json", revision, corpus
    )

    assert resultado.estado == "comparado"
    assert (resultado.unidades.ok, resultado.unidades.total) == (1, 1)
    assert (resultado.puntos.ok, resultado.puntos.total) == (1, 3)
    assert resultado.puntos.cortos == 1
    assert resultado.puntos.largos == 1
    assert resultado.puntos.difieren == 0
    assert resultado.citas.prefijos == 1
    assert resultado.citas.largos == 0
    assert resultado.fallo is True
