from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from campus.almacen import Almacen
from campus.cli import main
from campus.errores import DescargaFallida
from campus.moodle import Archivo, Curso, Modulo, Seccion
from tests.apoyo import ClienteFalso, crear_moodle


def _reloj():
    return datetime(2026, 12, 12, 15, 0, 0, tzinfo=UTC)


def _almacen(cliente, raiz, dormir=None):
    return Almacen(
        cliente,
        raiz=raiz,
        pausa=0.2,
        dormir=dormir or (lambda _segundos: None),
        reloj=_reloj,
    )


def _curso_y_secciones(tmp_path):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    return cliente, moodle.curso(101), moodle.contenido(101)


def test_plan_omite_modulos_url(tmp_path):
    _cliente, curso, secciones = _curso_y_secciones(tmp_path)
    almacen = _almacen(_cliente, tmp_path / "destino")
    plan = almacen.planificar(curso, secciones)
    assert len(plan) == 5
    assert all("youtube.com" not in remoto.url for remoto in plan)


def test_bajar_es_idempotente_por_hash_y_etag(tmp_path):
    cliente, curso, secciones = _curso_y_secciones(tmp_path)
    raiz = tmp_path / "destino"
    almacen = _almacen(cliente, raiz)

    primera = almacen.bajar(curso, secciones, facultad="Facultad de Ciencias Sociales")
    assert primera.nuevos == 5
    assert primera.fallos == 0
    assert len(cliente.cuerpos) == 5

    carpeta = raiz / "Facultad de Ciencias Sociales" / "Sin carrera" / "Programación I"
    archivo = carpeta / "programa_analitico.pdf"
    antes = archivo.stat().st_mtime_ns
    fuente = json.loads(
        (carpeta / "programa_analitico.pdf.fuente.json").read_text(encoding="utf-8")
    )

    segunda = almacen.bajar(curso, secciones, facultad="Facultad de Ciencias Sociales")
    assert segunda.sin_cambios == 5
    assert segunda.nuevos == 0
    assert len(cliente.cuerpos) == 5  # no volvió a bajar cuerpos
    assert archivo.stat().st_mtime_ns == antes
    assert not list(carpeta.glob("*.bak_*"))

    assert fuente["curso_id"] == 101
    assert fuente["curso_nombre"] == "Programación I"
    assert fuente["modulo"] == "resource"
    assert fuente["nombre"] == "Programa analítico"
    assert fuente["seccion"].startswith("Sección")
    assert fuente["fecha_descarga"] == "2026-12-12T15:00:00Z"
    assert fuente["sha256"] == hashlib.sha256(archivo.read_bytes()).hexdigest()
    assert fuente["tamano"] == archivo.stat().st_size
    assert "token=" not in fuente["url"]


def test_contenido_distinto_respalda_bak_y_actualiza_fuente(tmp_path):
    cliente, curso, secciones = _curso_y_secciones(tmp_path)
    raiz = tmp_path / "destino"
    almacen = _almacen(cliente, raiz)
    almacen.bajar(curso, secciones, facultad="FACSO")

    url = secciones[0].modulos[0].archivos[0].url
    cliente.cambiar(url, b"programa version 2027")
    resumen = almacen.bajar(curso, secciones, facultad="FACSO")

    assert resumen.actualizados == 1
    assert resumen.sin_cambios == 4
    carpeta = raiz / "FACSO" / "Sin carrera" / "Programación I"
    archivo = carpeta / "programa_analitico.pdf"
    assert archivo.read_bytes() == b"programa version 2027"
    respaldos = sorted(carpeta.glob("programa_analitico.pdf.bak_*"))
    assert len(respaldos) == 1
    assert b"material de prueba" in respaldos[0].read_bytes()

    fuente = json.loads(
        (carpeta / "programa_analitico.pdf.fuente.json").read_text(encoding="utf-8")
    )
    assert fuente["sha256"] == hashlib.sha256(b"programa version 2027").hexdigest()
    assert fuente["tamano"] == len(b"programa version 2027")
    assert list(carpeta.glob("programa_analitico.pdf.fuente.json.bak_*"))


def test_dry_run_no_escribe_nada(tmp_path, capsys):
    cliente = ClienteFalso()
    ruta_sesion = tmp_path / "sesion.json"
    destino = tmp_path / "no-debe-existir"

    def fabrica(args):
        return crear_moodle(cliente, ruta_sesion, dry_run=args.dry_run)

    codigo = main(
        ["bajar", "101", "--dry-run", "--destino", str(destino)],
        fabrica=fabrica,
    )
    salida = capsys.readouterr()

    assert codigo == 0
    assert not destino.exists()
    assert not ruta_sesion.exists()
    assert cliente.descargas == []
    assert "[dry-run] no se escribió nada" in salida.out


def test_solo_programas_por_palabra_no_por_extension(tmp_path):
    cliente = ClienteFalso()
    almacen = _almacen(cliente, tmp_path / "destino")
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    secciones = [
        Seccion(
            numero=0,
            nombre="Sección 1",
            modulos=(
                Modulo(
                    tipo="resource",
                    nombre="Programa analítico",
                    archivos=(
                        Archivo(
                            nombre="Programa analítico",
                            filename="guia.txt",
                            url=cliente.base_url + "/a",
                        ),
                    ),
                ),
                Modulo(
                    tipo="resource",
                    nombre="Programación avanzada",
                    archivos=(
                        Archivo(
                            nombre="Programación avanzada",
                            filename="clase.mp4",
                            url=cliente.base_url + "/b",
                        ),
                    ),
                ),
                Modulo(
                    tipo="resource",
                    nombre="Apunte",
                    archivos=(
                        Archivo(
                            nombre="Apunte",
                            filename="teoria.pdf",
                            url=cliente.base_url + "/c",
                        ),
                    ),
                ),
                Modulo(
                    tipo="resource",
                    nombre="Diapositivas",
                    archivos=(
                        Archivo(
                            nombre="Diapositivas",
                            filename="slide.png",
                            url=cliente.base_url + "/d",
                        ),
                    ),
                ),
            ),
        )
    ]
    plan = almacen.planificar(curso, secciones, solo_programas=True)
    assert [remoto.filename for remoto in plan] == ["guia.txt"]


def test_pausa_entre_descargas(tmp_path):
    cliente, curso, secciones = _curso_y_secciones(tmp_path)
    esperas: list[float] = []
    almacen = _almacen(cliente, tmp_path / "destino", dormir=esperas.append)
    almacen.bajar(curso, secciones, facultad="FACSO")
    assert esperas == [0.2, 0.2, 0.2, 0.2]


def test_bajar_curso_inexistente_sale_limpio(tmp_path, capsys):
    cliente = ClienteFalso()
    moodle = crear_moodle(cliente, tmp_path / "sesion.json", dry_run=True)
    codigo = main(["bajar", "999", "--dry-run"], fabrica=lambda args: moodle)
    salida = capsys.readouterr()

    assert codigo == 1
    assert "curso no encontrado: 999" in salida.err
    assert "Traceback" not in salida.out + salida.err


def test_carpeta_no_duplica_la_raiz(tmp_path):
    cliente, curso, _secciones = _curso_y_secciones(tmp_path)
    almacen = _almacen(cliente, tmp_path / "Desktop" / "campus")
    esperada = (
        tmp_path
        / "Desktop"
        / "campus"
        / "Facultad de Ciencias Sociales"
        / "Trabajo Social"
        / "Programación I"
    )
    assert almacen.carpeta(curso, "Facultad de Ciencias Sociales", "Trabajo Social") == esperada


def _seccion(archivos, nombre="Módulo"):
    return [
        Seccion(
            numero=0,
            nombre="Sección 1",
            modulos=(Modulo(tipo="resource", nombre=nombre, archivos=tuple(archivos)),),
        )
    ]


def test_multimedia_excluida_por_defecto_y_con_videos_la_incluye(tmp_path):
    cliente = ClienteFalso()
    almacen = _almacen(cliente, tmp_path / "destino")
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    secciones = _seccion(
        [
            Archivo(
                nombre="Mercado 1 parte",
                filename="Mercado 1 parte.mp4",
                url=cliente.base_url + "/video.mp4",
                tamano=10,
            ),
            Archivo(
                nombre="Programa",
                filename="programa.pdf",
                url=cliente.base_url + "/programa.pdf",
                tamano=20,
            ),
        ]
    )
    plan = almacen.preparar(curso, secciones)
    assert [remoto.filename for remoto in plan.archivos] == ["programa.pdf"]
    assert len(plan.multimedia) == 1

    resumen = almacen.bajar(curso, secciones, dry_run=True)
    assert resumen.omitidos_multimedia == 1
    assert resumen.descargados == 0

    con_videos = almacen.preparar(curso, secciones, con_videos=True)
    assert [remoto.filename for remoto in con_videos.archivos] == [
        "Mercado 1 parte.mp4",
        "programa.pdf",
    ]


def test_dedupe_por_nombre_y_tamano_en_plan(tmp_path):
    cliente = ClienteFalso()
    almacen = _almacen(cliente, tmp_path / "destino")
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    secciones = _seccion(
        [
            Archivo(
                nombre="Obra",
                filename="obra.pdf",
                url=cliente.base_url + "/folder/obra.pdf",
                tamano=1234,
            ),
            Archivo(
                nombre="Obra (recurso)",
                filename="Obra.pdf",
                url=cliente.base_url + "/resource/obra.pdf",
                tamano=1234,
            ),
        ]
    )
    plan = almacen.preparar(curso, secciones)
    assert len(plan.archivos) == 1
    assert len(plan.duplicados) == 1
    resumen = almacen.bajar(curso, secciones, dry_run=True)
    assert resumen.duplicados == 1


def test_dedupe_por_sha256_en_descarga(tmp_path):
    cliente = ClienteFalso()
    almacen = _almacen(cliente, tmp_path / "destino")
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    url_a = cliente.base_url + "/a/obra.pdf"
    url_b = cliente.base_url + "/b/copia.pdf"
    datos = b"la misma obra"
    cliente.archivos[url_a] = (datos, '"etag-a"')
    cliente.archivos[url_b] = (datos, '"etag-b"')
    secciones = _seccion(
        [
            Archivo(nombre="Obra", filename="obra.pdf", url=url_a, tamano=len(datos)),
            Archivo(nombre="Copia", filename="copia.pdf", url=url_b, tamano=len(datos)),
        ]
    )
    resumen = almacen.bajar(curso, secciones, facultad="F", carrera="C")
    assert resumen.nuevos == 1
    assert resumen.duplicados == 1
    assert resumen.descargados == 1


def test_solo_programas_con_caso_real_2041(tmp_path):
    cliente = ClienteFalso()
    almacen = _almacen(cliente, tmp_path / "destino")
    curso = Curso(
        id=2041,
        shortname="eco-pol-2026",
        fullname="Economia Politica - Lic. en Trabajo Social - FACSO",
        visible=True,
        category=7,
    )
    secciones = _seccion(
        [
            Archivo(
                nombre="Mercado 1 parte",
                filename="Mercado 1 parte.mp4",
                url=cliente.base_url + "/mod/resource/1/mp4",
                tamano=100,
            ),
            Archivo(
                nombre="Programa de la asignatura 2026",
                filename="Planificacion Economia Politica 2026.docx",
                url=cliente.base_url + "/mod/resource/2/docx",
                tamano=200,
            ),
            Archivo(
                nombre="Bibliografía",
                filename="apunte.pdf",
                url=cliente.base_url + "/mod/folder/3/pdf",
                tamano=300,
            ),
        ]
    )
    plan = almacen.preparar(curso, secciones, solo_programas=True)
    assert [remoto.filename for remoto in plan.archivos] == [
        "Planificacion Economia Politica 2026.docx"
    ]
    assert len(plan.multimedia) == 1
    assert plan.omitidos_programa == 1


def test_agrega_token_a_pluginfile_sin_token(tmp_path):
    cliente = ClienteFalso()
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    url = (
        cliente.base_url
        + "/webservice/pluginfile.php/1/mod_resource/content/1/obra.pdf?forcedownload=1"
    )
    cliente.archivos[url + "&token=TOKEN-DESCarga"] = (b"pdf", '"etag"')
    secciones = _seccion(
        [Archivo(nombre="Obra", filename="obra.pdf", url=url, tamano=3)]
    )
    almacen = Almacen(
        cliente,
        raiz=tmp_path / "destino",
        pausa=0,
        dormir=lambda _s: None,
        token=lambda: "TOKEN-DESCarga",
    )

    resumen = almacen.bajar(curso, secciones, facultad="F", carrera="C")

    assert resumen.nuevos == 1
    assert "token=TOKEN-DESCarga" in cliente.descargas[0]
    fuente = json.loads(
        (tmp_path / "destino/F/C/Curso/obra.pdf.fuente.json").read_text(encoding="utf-8")
    )
    assert "token=" not in fuente["url"]
    assert "TOKEN-DESCarga" not in fuente["url"]


def test_errorcode_llega_al_resumen_sin_escribir(tmp_path):
    class ClienteError(ClienteFalso):
        def descargar(self, url: str, destino: Path, *, etag: str = "", modificado: str = ""):
            raise DescargaFallida(destino.name, "errorcode: missingparam")

    cliente = ClienteError()
    curso = Curso(id=101, shortname="x", fullname="Curso", visible=True)
    secciones = _seccion(
        [
            Archivo(
                nombre="Obra",
                filename="obra.pdf",
                url=cliente.base_url + "/pluginfile.php/1/obra.pdf",
                tamano=3,
            )
        ]
    )
    resumen = _almacen(cliente, tmp_path / "destino").bajar(
        curso, secciones, facultad="F", carrera="C"
    )

    assert resumen.nuevos == 0
    assert resumen.fallos == 1
    assert "missingparam" in resumen.resultados[0][1]
    assert not (tmp_path / "destino/F/C/Curso/obra.pdf").exists()
