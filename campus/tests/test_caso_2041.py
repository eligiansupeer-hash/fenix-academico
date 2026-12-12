from __future__ import annotations

from campus.cli import main
from tests.apoyo import ClienteFalso, crear_moodle

PROGRAMA = "Planificacion Economia Politica 2026.docx"
VIDEO = "Mercado 1 parte.mp4"


def _cliente_2041() -> ClienteFalso:
    cliente = ClienteFalso()
    cliente.inscriptos = set()
    cliente.cursos.append(
        {
            "id": 2041,
            "shortname": "eco-pol-2026",
            "fullname": "Economia Politica - Lic. en Trabajo Social - FACSO",
            "visible": 1,
            "category": 7,
        }
    )
    cliente.contenido_cursos[2041] = [
        {
            "id": 1,
            "name": "Unidad",
            "section": 0,
            "modules": [
                {
                    "id": 1,
                    "name": "Programa de la asignatura 2026",
                    "modname": "resource",
                    "contents": [
                        {
                            "type": "file",
                            "filename": PROGRAMA,
                            "filesize": 200,
                            "fileurl": cliente.base_url + "/pluginfile.php/1/programa.docx?token=x",
                        }
                    ],
                },
                {
                    "id": 2,
                    "name": "Mercado 1 parte",
                    "modname": "folder",
                    "contents": [
                        {
                            "type": "file",
                            "filename": VIDEO,
                            "filesize": 100,
                            "fileurl": cliente.base_url + "/pluginfile.php/2/mercado.mp4?token=x",
                        }
                    ],
                },
                {
                    "id": 3,
                    "name": "Bibliografía",
                    "modname": "folder",
                    "contents": [
                        {
                            "type": "file",
                            "filename": "apunte.pdf",
                            "filesize": 300,
                            "fileurl": cliente.base_url + "/pluginfile.php/3/apunte.pdf?token=x",
                        },
                        {
                            "type": "file",
                            "filename": "apunte.pdf",
                            "filesize": 300,
                            "fileurl": cliente.base_url + "/pluginfile.php/4/apunte.pdf?token=y",
                        },
                    ],
                },
            ],
        }
    ]
    for ruta in ("1/programa.docx", "2/mercado.mp4", "3/apunte.pdf", "4/apunte.pdf"):
        url = cliente.base_url + "/pluginfile.php/" + ruta + "?token=x"
        cliente.archivos[url] = (b"material", '"etag"')
    return cliente


def _fabrica(cliente, tmp_path):
    return lambda args: crear_moodle(
        cliente, tmp_path / "sesion.json", dry_run=args.dry_run
    )


def test_2041_dry_run_solo_programa_y_ruta_sin_duplicar(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = _cliente_2041()
    destino = tmp_path / "campus"

    codigo = main(
        ["bajar", "2041", "--dry-run", "--solo-programas", "--destino", str(destino)],
        fabrica=_fabrica(cliente, tmp_path),
    )
    salida = capsys.readouterr().out

    assert codigo == 0
    assert (
        "campus/Facultad de Ciencias Sociales/Trabajo Social/"
        "Economia Politica - Lic. en Trabajo Social - FACSO"
    ) in salida
    assert "/campus/campus/" not in salida
    assert PROGRAMA in salida
    assert VIDEO not in salida
    assert "omitidos_multimedia: 1" in salida
    assert "descargados: 0" in salida
    assert not destino.exists()


def test_2041_dry_run_con_videos_incluye_grabaciones(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAMPUS_MATRICULAS", str(tmp_path / "matriculas.json"))
    monkeypatch.setenv("CAMPUS_AULAS", str(tmp_path / "aulas.json"))
    cliente = _cliente_2041()

    codigo = main(
        ["bajar", "2041", "--dry-run", "--con-videos", "--destino", str(tmp_path / "c")],
        fabrica=_fabrica(cliente, tmp_path),
    )
    salida = capsys.readouterr().out

    assert codigo == 0
    assert PROGRAMA in salida
    assert VIDEO in salida
    assert "omitidos_multimedia: 0" in salida
    assert "duplicados_omitidos: 1" in salida


def test_contenido_2041_deduplica_listado(tmp_path, capsys):
    cliente = _cliente_2041()
    codigo = main(
        ["contenido", "2041", "--dry-run"],
        fabrica=_fabrica(cliente, tmp_path),
    )
    salida = capsys.readouterr().out

    assert codigo == 0
    assert salida.count("archivo: apunte.pdf") == 1
    assert "duplicados_omitidos: 1" in salida
    assert "[multimedia]" in salida
    assert "token=" not in salida
