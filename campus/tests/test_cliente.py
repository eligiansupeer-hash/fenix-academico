from __future__ import annotations

import hashlib
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from campus.cliente import ClienteHTTP
from campus.errores import ConfiguracionInvalida, DescargaFallida, ErrorDeRed


class RespuestaFalsa:
    def __init__(self, cuerpo: bytes = b'{"ok": true}', headers: dict | None = None) -> None:
        self.cuerpo = cuerpo
        self.headers = headers or {}

    def read(self, _n: int = -1) -> bytes:
        cuerpo, self.cuerpo = self.cuerpo, b""
        return cuerpo

    def close(self) -> None:
        pass


def test_reintenta_con_backoff_hasta_tres(tmp_path):
    esperas: list[float] = []

    class Transporte:
        llamadas = 0

        def __call__(self, request, timeout):
            self.llamadas += 1
            if self.llamadas < 3:
                raise URLError("sin red")
            return RespuestaFalsa()

    transporte = Transporte()
    cliente = ClienteHTTP(
        "https://campus.test",
        transporte=transporte,
        dormir=esperas.append,
    )
    datos = cliente.post_form_json("login/token.php", {"username": "x"})

    assert datos == {"ok": True}
    assert transporte.llamadas == 3
    assert esperas == [1.0, 2.0]


def test_agota_reintentos_sin_filtrar_detalles(tmp_path):
    class Transporte:
        llamadas = 0

        def __call__(self, request, timeout):
            self.llamadas += 1
            raise URLError("detalle-interno-con-url?token=SECRETO")

    transporte = Transporte()
    cliente = ClienteHTTP(
        "https://campus.test",
        transporte=transporte,
        dormir=lambda _s: None,
    )
    with pytest.raises(ErrorDeRed) as excinfo:
        cliente.post_form_json("login/token.php", {})
    assert "SECRETO" not in str(excinfo.value)
    assert transporte.llamadas == 3


def test_304_no_escribe_archivo(tmp_path):
    def transporte(request, timeout):
        raise HTTPError(request.full_url, 304, "Not Modified", Message(), None)

    cliente = ClienteHTTP("https://campus.test", transporte=transporte)
    destino = tmp_path / "archivo.pdf"
    descarga = cliente.descargar("https://campus.test/file.pdf", destino)

    assert descarga.estado == "sin_cambios"
    assert not destino.exists()


def test_descarga_escribe_y_calcula_hash(tmp_path):
    def transporte(request, timeout):
        return RespuestaFalsa(b"contenido binario")

    cliente = ClienteHTTP("https://campus.test", transporte=transporte)
    destino = tmp_path / "archivo.pdf"
    descarga = cliente.descargar("https://campus.test/file.pdf?token=SECRETO", destino)

    assert descarga.estado == "ok"
    assert descarga.tamano == len(b"contenido binario")
    assert descarga.sha256 == hashlib.sha256(b"contenido binario").hexdigest()
    assert destino.read_bytes() == b"contenido binario"


def test_rechaza_http_sin_tls():
    with pytest.raises(ConfiguracionInvalida):
        ClienteHTTP("http://campus.test")
    ClienteHTTP("http://localhost:8080")


def test_url_invalida_es_configuracion():
    with pytest.raises(ConfiguracionInvalida):
        ClienteHTTP("no-es-una-url")


def test_respuesta_json_de_error_no_escribe_archivo(tmp_path):
    def transporte(request, timeout):
        return RespuestaFalsa(
            b'{"error":"Un par\\u00e1metro necesario (token) faltaba",'
            b'"errorcode":"missingparam"}',
            {"Content-Type": "application/json; charset=utf-8"},
        )

    cliente = ClienteHTTP("https://campus.test", transporte=transporte)
    destino = tmp_path / "archivo.pdf"
    with pytest.raises(DescargaFallida) as excinfo:
        cliente.descargar(
            "https://campus.test/webservice/pluginfile.php/1/mod_resource/content/1/x.pdf",
            destino,
        )
    assert "missingparam" in str(excinfo.value)
    assert not destino.exists()


def test_cuerpo_que_empieza_con_error_json_tampoco_se_guarda(tmp_path):
    def transporte(request, timeout):
        return RespuestaFalsa(
            b'  {"error":"missing token","errorcode":"missingparam"}',
            {"Content-Type": "text/html"},
        )

    cliente = ClienteHTTP("https://campus.test", transporte=transporte)
    destino = tmp_path / "archivo.pdf"
    with pytest.raises(DescargaFallida) as excinfo:
        cliente.descargar("https://campus.test/pluginfile.php/1/x.pdf", destino)
    assert "missingparam" in str(excinfo.value)
    assert not destino.exists()
