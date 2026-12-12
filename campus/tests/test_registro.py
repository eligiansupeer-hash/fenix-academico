from __future__ import annotations

import json
import stat

from campus.cli import main
from tests.apoyo import ClienteFalso, crear_moodle


def _fabrica(cliente, tmp_path):
    return lambda args: crear_moodle(
        cliente, tmp_path / "sesion.json", dry_run=args.dry_run
    )


def test_registrar_guarda_nombre_tal_cual_courseid_y_url(tmp_path, monkeypatch, capsys):
    ruta = tmp_path / "aulas.json"
    monkeypatch.setenv("CAMPUS_AULAS", str(ruta))
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    cliente = ClienteFalso()

    codigo = main(["registrar"], fabrica=_fabrica(cliente, tmp_path))

    assert codigo == 0
    assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    aulas = {aula["courseid"]: aula for aula in datos["aulas"]}
    assert aulas[101]["nombre_catedra"] == "Programación I"
    assert aulas[101]["url"] == "https://campusvirtual.unsj.edu.ar/course/view.php?id=101"
    assert aulas[101]["shortname"] == "prog1-2026"
    assert aulas[101]["anio_cursada"] is None
    assert aulas[101]["regla"] == "temporal"


def test_cursos_actualiza_el_registro_sin_dry_run(tmp_path, monkeypatch):
    ruta = tmp_path / "aulas.json"
    monkeypatch.setenv("CAMPUS_AULAS", str(ruta))
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    cliente = ClienteFalso()

    codigo = main(["cursos"], fabrica=_fabrica(cliente, tmp_path))

    assert codigo == 0
    assert ruta.is_file()
    assert json.loads(ruta.read_text(encoding="utf-8"))["aulas"]


def test_registrar_dry_run_no_escribe(tmp_path, monkeypatch, capsys):
    ruta = tmp_path / "aulas.json"
    monkeypatch.setenv("CAMPUS_AULAS", str(ruta))
    cliente = ClienteFalso()

    codigo = main(["registrar", "--dry-run"], fabrica=_fabrica(cliente, tmp_path))

    assert codigo == 0
    assert not ruta.exists()
    assert "[dry-run]" in capsys.readouterr().out
