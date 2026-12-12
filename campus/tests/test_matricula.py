from __future__ import annotations

import pytest

from campus.cli import main
from campus.cliente import ClienteHTTP
from campus.diario import Diario
from campus.errores import ClaveRequerida, MatriculaFallida, RutaNoPermitida
from campus.matricula import Matriculador
from tests.apoyo import ClienteFalso, crear_moodle


def _entorno(tmp_path, *, inscriptos=None):
    cliente = ClienteFalso()
    if inscriptos is not None:
        cliente.inscriptos = set(inscriptos)
    moodle = crear_moodle(cliente, tmp_path / "sesion.json")
    diario = Diario(tmp_path / "matriculas.json")
    return cliente, moodle, diario


def _fabrica(cliente, tmp_path):
    return lambda args: crear_moodle(
        cliente, tmp_path / "sesion.json", dry_run=args.dry_run
    )


def test_secuencia_matricular_descargar_desmatricular_cierra(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = ClienteFalso()
    cliente.inscriptos = set()

    codigo = main(
        ["bajar", "101", "--destino", str(tmp_path / "destino")],
        fabrica=_fabrica(cliente, tmp_path),
    )
    assert codigo == 0
    assert cliente.posts == ["login/index.php", "enrol/index.php", "enrol/self/unenroll.php"]
    assert Diario(tmp_path / "matriculas.json").obtener(101)["estado"] == "cerrado"
    assert "descargados: 5" in capsys.readouterr().out


def test_interrupcion_pendientes_reintenta_desmatricular(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = ClienteFalso()
    cliente.inscriptos = {101}
    diario = Diario(tmp_path / "matriculas.json")
    diario.marcar(101, "inscribiendo", "temporal")

    codigo = main(["pendientes"], fabrica=_fabrica(cliente, tmp_path))

    assert codigo == 0
    assert diario.obtener(101)["estado"] == "cerrado"
    assert "enrol/self/unenroll.php" in cliente.posts
    assert "pendientes: 1" in capsys.readouterr().out


def test_aula_preexistente_no_se_desmatricula(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = ClienteFalso()
    cliente.inscriptos = {101}

    codigo = main(
        ["bajar", "101", "--destino", str(tmp_path / "destino")],
        fabrica=_fabrica(cliente, tmp_path),
    )

    assert codigo == 0
    assert cliente.posts == []
    registro = Diario(tmp_path / "matriculas.json").obtener(101)
    assert registro["estado"] == "preexistente"
    assert registro["preexistente"] is True
    assert "estado_previo=preexistente" not in capsys.readouterr().out


def test_lista_blanca_bloquea_foros_examenes_y_bbb():
    class Transporte:
        llamadas = 0

        def __call__(self, request, timeout):
            self.llamadas += 1
            raise AssertionError("no debió enviarse nada")

    transporte = Transporte()
    cliente = ClienteHTTP("https://campus.test", transporte=transporte)
    prohibidas = [
        "mod/forum/post.php",
        "mod/quiz/processattempt.php",
        "mod/bigbluebuttonbn/view.php",
        "https://campus.test/mod/forum/post.php",
        "enrol/../mod/forum/post.php",
    ]
    for ruta in prohibidas:
        with pytest.raises(RutaNoPermitida):
            cliente.post_form_html(ruta, {"id": "101"})
        with pytest.raises(RutaNoPermitida):
            cliente.post_form_json(ruta, {"id": "101"})
    assert transporte.llamadas == 0


def test_clave_de_matriculacion_no_se_inventa(tmp_path):
    cliente, moodle, diario = _entorno(tmp_path, inscriptos=set())
    cliente.clave_requerida = True
    mat = Matriculador(moodle, diario, cargar_clave=lambda _courseid: None)

    with pytest.raises(ClaveRequerida):
        mat.inscribir(101, "temporal")
    assert not any("enrol/index.php" in ruta for ruta in cliente.posts)
    assert diario.obtener(101)["estado"] == "error"


def test_clave_de_matriculacion_desde_config(tmp_path):
    cliente, moodle, diario = _entorno(tmp_path, inscriptos=set())
    cliente.clave_requerida = True
    mat = Matriculador(moodle, diario, cargar_clave=lambda _courseid: cliente.clave)

    assert mat.inscribir(101, "temporal") == "inscripto"
    assert 101 in cliente.inscriptos
    assert diario.obtener(101)["estado"] == "inscripto"


def test_unenrollself_con_pantalla_de_confirmacion(tmp_path):
    cliente, moodle, diario = _entorno(tmp_path, inscriptos={101})
    cliente.unenroll_confirmacion = True
    diario.marcar(101, "inscripto", "temporal")
    mat = Matriculador(moodle, diario)

    assert mat.desinscribir(101) == "cerrado"

    assert 101 not in cliente.inscriptos
    assert diario.obtener(101)["estado"] == "cerrado"
    campos = cliente.posts_datos[-1]
    assert campos["confirm"] == "1"
    assert campos["enrolid"] == "77"
    assert campos["sesskey"] == "SESSKEY-DE-PRUEBA"


def test_unenrollself_sin_confirmacion_rest_deja_inscripto(tmp_path):
    cliente, moodle, diario = _entorno(tmp_path, inscriptos={101})
    cliente.unenroll_confirmacion = True
    cliente.verificar_fallo = True
    diario.marcar(101, "inscripto", "temporal")
    mat = Matriculador(moodle, diario)

    with pytest.raises(MatriculaFallida, match="sigue matriculada"):
        mat.desinscribir(101)

    assert 101 in cliente.inscriptos
    assert diario.obtener(101)["estado"] == "inscripto"
