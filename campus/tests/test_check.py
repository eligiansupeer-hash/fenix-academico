from __future__ import annotations

import stat

from campus.cli import main
from campus.errores import SinCredenciales
from tests.apoyo import (
    CLAVE_CENTINELA,
    TOKEN_CENTINELA,
    USUARIO_CENTINELA,
    ClienteFalso,
    crear_moodle,
    credenciales_de_prueba,
)


def _fabrica(moodle):
    return lambda args: moodle


def test_check_sin_credenciales_no_imprime_traza(tmp_path, capsys):
    def cargar():
        raise SinCredenciales()

    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", cargar=cargar, dry_run=True)
    codigo = main(["check", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 2
    assert "sin credenciales" in salida.out
    assert "Traceback" not in salida.out + salida.err
    assert CLAVE_CENTINELA not in salida.out + salida.err


def test_check_token_rechazado(tmp_path, capsys):
    cliente = ClienteFalso()
    cliente.rechazar = True
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    codigo = main(["check", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 1
    assert "token rechazado" in salida.out
    assert CLAVE_CENTINELA not in salida.out + salida.err
    assert USUARIO_CENTINELA not in salida.out + salida.err


def test_check_ok_y_no_guarda_sesion_en_dry_run(tmp_path, capsys):
    cliente = ClienteFalso()
    ruta = tmp_path / "sesion.json"
    moodle = crear_moodle(cliente, ruta, dry_run=True)
    codigo = main(["check", "--dry-run"], fabrica=_fabrica(moodle))
    salida = capsys.readouterr()

    assert codigo == 0
    assert "token OK" in salida.out
    assert not ruta.exists()
    assert TOKEN_CENTINELA not in salida.out + salida.err


def test_sesion_guardada_con_permisos_0600(tmp_path):
    cliente = ClienteFalso()
    ruta = tmp_path / "sesion.json"
    moodle = crear_moodle(cliente, ruta)
    moodle.check()

    assert ruta.is_file()
    assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
    assert CLAVE_CENTINELA not in ruta.read_text(encoding="utf-8")


def test_credenciales_repr_no_expone_valores():
    credenciales = credenciales_de_prueba()
    assert CLAVE_CENTINELA not in repr(credenciales)
    assert USUARIO_CENTINELA not in repr(credenciales)
