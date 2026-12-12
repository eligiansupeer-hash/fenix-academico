from __future__ import annotations

import json

from campus.cli import main
from tests.apoyo import ClienteFalso, cargar_fixture, crear_moodle


def test_recorrer_solo_procesa_objetivos(tmp_path, monkeypatch, capsys):
    base = cargar_fixture("cursos.json")[0]
    dos = dict(base, id=202, shortname="ts2", fullname="Trabajo Social 2° año")
    cinco = dict(base, id=205, shortname="ts5", fullname="Trabajo Social 5° año")
    cliente = ClienteFalso()
    cliente.cursos = [dos, cinco]
    cliente.inscriptos = {202, 205}

    politica = tmp_path / "politica.json"
    politica.write_text(
        json.dumps(
            {
                "reglas": [
                    {
                        "facultad": "Facultad de Ciencias Sociales",
                        "carrera": "Trabajo Social",
                        "anios_permanentes": [2, 3],
                        "resto": "temporal",
                    }
                ],
                "patrones_anio": ["(?i)\\b(\\d)\\s*°?\\s*año\\b"],
                "objetivos": [
                    {
                        "facultad": "Facultad de Ciencias Sociales",
                        "carrera": "Trabajo Social",
                        "anios": [2],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CAMPUS_POLITICA", str(politica))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))

    codigo = main(
        ["recorrer", "--dry-run", "--destino", str(tmp_path / "destino")],
        fabrica=lambda args: crear_moodle(
            cliente, tmp_path / "sesion.json", dry_run=args.dry_run
        ),
    )
    salida = capsys.readouterr().out

    assert codigo == 0
    assert "Trabajo Social 2° año" in salida
    assert "Trabajo Social 5° año" not in salida
    assert cliente.descargas == []
    assert cliente.posts == []


def test_recorrer_sin_objetivos_no_procesa(tmp_path, monkeypatch):
    politica = tmp_path / "politica.json"
    politica.write_text('{"reglas":[],"objetivos":[]}', encoding="utf-8")
    monkeypatch.setenv("CAMPUS_POLITICA", str(politica))
    cliente = ClienteFalso()

    codigo = main(
        ["recorrer", "--dry-run"],
        fabrica=lambda args: crear_moodle(
            cliente, tmp_path / "sesion.json", dry_run=args.dry_run
        ),
    )

    assert codigo == 1
    assert cliente.descargas == []


def test_buscar_encuentra_aula_no_matriculada(tmp_path, capsys):
    base = cargar_fixture("cursos.json")[0]
    curso = dict(
        base,
        id=327,
        shortname="teo-int-1",
        fullname="Teoría de la Intervención I",
        category=7,
    )
    cliente = ClienteFalso()
    cliente.cursos = []
    cliente.catalogo = [curso]
    cliente.inscriptos = set()

    codigo = main(
        ["buscar", "Teoría de la Intervención I", "--dry-run"],
        fabrica=lambda args: crear_moodle(
            cliente, tmp_path / "sesion.json", dry_run=args.dry_run
        ),
    )
    salida = capsys.readouterr().out

    assert codigo == 0
    assert "327" in salida
    assert "Teoría de la Intervención I" in salida
    assert "no" in salida  # no matriculada
    assert "temporal" in salida
