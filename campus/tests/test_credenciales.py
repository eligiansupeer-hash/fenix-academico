from __future__ import annotations

import pytest

from campus import credenciales
from campus.errores import SinCredenciales


def test_sin_keyring_ni_entorno_falla_sin_datos(monkeypatch):
    monkeypatch.setattr(credenciales.shutil, "which", lambda _nombre: None)
    monkeypatch.delenv("CAMPUS_USER", raising=False)
    monkeypatch.delenv("CAMPUS_PASS", raising=False)

    with pytest.raises(SinCredenciales) as excinfo:
        credenciales.cargar()

    assert "credenciales: ocultas" in str(excinfo.value)
    assert "Traceback" not in str(excinfo.value)


def test_respaldo_por_entorno(monkeypatch):
    monkeypatch.setattr(credenciales.shutil, "which", lambda _nombre: None)
    monkeypatch.setenv("CAMPUS_USER", "usuaria")
    monkeypatch.setenv("CAMPUS_PASS", "clave-de-prueba")

    datos = credenciales.cargar()

    assert datos.usuario == "usuaria"
    assert datos.clave == "clave-de-prueba"
    assert "clave-de-prueba" not in repr(datos)
