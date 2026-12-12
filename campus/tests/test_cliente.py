from __future__ import annotations

import hashlib
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from campus.cliente import ClienteHTTP
from campus.errores import ConfiguracionInvalida


class RespuestaFalsa:
    def __init__(self, cuerpo: bytes = b'{"ok": true}') -> None:
        self.cuerpo = cuerpo
        self.headers = Message()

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
    with pytest.raises(Exception) as excinfo:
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
