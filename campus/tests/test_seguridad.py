from __future__ import annotations

from campus.cli import main
from campus.credenciales import Credenciales
from campus.seguridad import texto_publico, url_publica
from tests.apoyo import (
    CLAVE_CENTINELA,
    TOKEN_CENTINELA,
    USUARIO_CENTINELA,
    ClienteFalso,
    crear_moodle,
)


def test_url_publica_quita_token_y_usuario():
    url = "https://campus.test/pluginfile.php/1/f.pdf?forcedownload=1&token=SECRETO&usuario=eli"
    limpia = url_publica(url)
    assert "SECRETO" not in limpia
    assert "usuario=" not in limpia
    assert "forcedownload=1" in limpia
    assert url_publica("javascript:alert(1)") == "(url oculta)"


def test_texto_publico_redacta_pares_sensibles():
    assert "SECRETO" not in texto_publico("fallo token=SECRETO&x=1")
    assert "clave=oculto" in texto_publico("clave=abc")


def test_credenciales_no_se_imprimen_en_ningun_verbo(tmp_path, capsys):
    cliente = ClienteFalso()
    salida_total = ""

    def fabrica(args):
        return crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)

    ordenes = [
        ["check", "--dry-run"],
        ["cursos", "--dry-run"],
        ["contenido", "101", "--dry-run"],
        ["bajar", "101", "--dry-run", "--destino", str(tmp_path / "destino")],
    ]
    for orden in ordenes:
        main(orden, fabrica=fabrica)
        capturado = capsys.readouterr()
        salida_total += capturado.out + capturado.err

    for secreto in (CLAVE_CENTINELA, USUARIO_CENTINELA, TOKEN_CENTINELA):
        assert secreto not in salida_total
    assert "token=" not in salida_total


def test_archivos_descargados_no_contienen_credenciales(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = ClienteFalso()
    ruta_sesion = tmp_path / "sesion.json"
    destino = tmp_path / "destino"

    def fabrica(args):
        return crear_moodle(cliente, ruta_sesion, dry_run=args.dry_run)

    codigo = main(["bajar", "101", "--destino", str(destino)], fabrica=fabrica)
    salida = capsys.readouterr()
    assert codigo == 0
    assert CLAVE_CENTINELA not in salida.out + salida.err

    for ruta in destino.rglob("*"):
        if ruta.is_file():
            contenido = ruta.read_text(encoding="utf-8", errors="ignore")
            assert CLAVE_CENTINELA not in contenido
            assert "TOKEN-FIXTURE-NO-REAL" not in contenido
            if ruta.suffix == ".json":
                assert "token=" not in contenido


def test_repr_de_credenciales_oculto():
    texto = repr(Credenciales(USUARIO_CENTINELA, CLAVE_CENTINELA))
    assert "ocult" in texto
    assert CLAVE_CENTINELA not in texto
    assert USUARIO_CENTINELA not in texto


def test_credenciales_no_aparecen_en_matricula(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = ClienteFalso()
    cliente.inscriptos = set()

    def fabrica(args):
        return crear_moodle(cliente, tmp_path / "sesion.json", dry_run=args.dry_run)

    salida = ""
    for orden in (
        ["inscribir", "101"],
        ["registrar"],
        ["pendientes"],
        ["desinscribir", "101"],
    ):
        main(orden, fabrica=fabrica)
        capturado = capsys.readouterr()
        salida += capturado.out + capturado.err
    for secreto in (CLAVE_CENTINELA, USUARIO_CENTINELA, TOKEN_CENTINELA):
        assert secreto not in salida
    assert "sesskey" not in salida.lower()
