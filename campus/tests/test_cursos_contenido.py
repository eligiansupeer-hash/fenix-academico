from __future__ import annotations

from campus.cli import main
from tests.apoyo import TOKEN_CENTINELA, ClienteFalso, crear_moodle


def _fabrica(moodle):
    return lambda args: moodle


def test_cursos_desde_fixture(tmp_path, capsys):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    codigo = main(["cursos", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 0
    assert "Programación I" in salida.out
    assert "prog1-2026" in salida.out
    assert "Taller de Escritura" in salida.out
    assert "ID" in salida.out and "VISIBLE" in salida.out
    assert "sí" in salida.out and "no" in salida.out


def test_contenido_parsea_secciones_y_tipos(tmp_path):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    secciones = moodle.contenido(101)

    assert len(secciones) == 2
    assert secciones[0].nombre.startswith("Sección")
    tipos = [modulo.tipo for seccion in secciones for modulo in seccion.modulos]
    assert tipos == ["resource", "folder", "url", "book", "assign"]
    carpeta = secciones[1].modulos[0]
    assert len(carpeta.archivos) == 2
    assert carpeta.archivos[0].filename == "apunte_01.pdf"


def test_contenido_redacta_token_en_salida(tmp_path, capsys):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    codigo = main(["contenido", "101", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 0
    assert "programa_analitico.pdf" in salida.out
    assert "fileurl:" in salida.out
    assert "token=" not in salida.out
    assert TOKEN_CENTINELA not in salida.out + salida.err


def test_curso_inexistente_es_error_tipado(tmp_path, capsys):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    codigo = main(["contenido", "999", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 1
    assert "curso no encontrado: 999" in salida.err
    assert "Traceback" not in salida.out + salida.err
