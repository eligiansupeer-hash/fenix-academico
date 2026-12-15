# ruff: noqa: E501, E741
"""Pruebas del laboratorio neuro-simbólico aislado (lab/neuro)."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

from fenix_engine import proveedores

from lab.neuro import auditoria, candidatos, features, ia, perfiles
from lab.neuro.red import cargar_red

PAGINAS = [
    {
        "pagina": 1,
        "texto": (
            "UNIDAD 1. INTRODUCCIÓN\n"
            "CONTENIDOS:\n"
            "1.1. Primer tema.\n"
            "1.2. Segundo tema.\n"
            "BIBLIOGRAFÍA OBLIGATORIA\n"
            "- Autora, Ana. (2000). Una obra de prueba. Editorial.\n"
            "- Autor, Beto. (2001). Otra obra de prueba. Ediciones.\n"
        ),
    },
    {
        "pagina": 2,
        "texto": (
            "UNIDAD 2. DESARROLLO\n"
            "CONTENIDOS:\n"
            "2.1. Tercer tema.\n"
            "BIBLIOGRAFÍA\n"
            "Autor, Carlos. (2002). Tercera obra. Editorial.\n"
        ),
    },
]


def test_rasgos_y_firma_estables():
    rasgos = features.extraer(PAGINAS)
    assert rasgos["cuenta_unidad"] > 0
    assert rasgos["marcador_decimales"] > 0
    assert rasgos["cuenta_bibliografia"] > 0
    assert features.firma(rasgos) == features.firma(features.extraer(PAGINAS))
    assert features.similitud_firma(rasgos, features.extraer(PAGINAS)) == 1.0


def test_red_propone_plan_interpretable():
    rasgos = features.extraer(PAGINAS)
    red = cargar_red()
    plan = red.plan(rasgos)
    assert plan["contenedor"] in {"unidad", "parte", "bolilla"}
    assert plan["punto"] in {"decimal", "ordinal", "vineta", "parrafo"}
    assert isinstance(plan["activaciones"], dict)
    assert plan["activaciones"]["detector_unidad"] > 0.5


def test_candidatos_y_auditoria_eligen_un_resultado_util():
    rasgos = features.extraer(PAGINAS)
    red = cargar_red()
    lista = candidatos.construir_candidatos(PAGINAS, rasgos, red)
    assert any(c.nombre == "plan_neuronas" for c in lista)
    assert any(c.nombre == "actual" for c in lista)

    plan = red.plan(rasgos)
    plan["etiquetas"] = ["unidad"]
    plan["punto"] = "decimal"
    resultado = candidatos.parse_neuronal(PAGINAS, plan)
    assert resultado["unidades"]
    assert any(u["puntos"] for u in resultado["unidades"])
    assert resultado["citas"]
    evaluación = auditoria.auditar(PAGINAS, resultado, features=rasgos)
    assert 0.0 <= evaluación["puntaje"] <= 1.0
    assert evaluación["cobertura"] > 0.5
    seleccion = auditoria.seleccionar(lista, [auditoria.auditar(PAGINAS, c.resultado) for c in lista])
    assert seleccion["nombre"]
    assert "ranking" in seleccion


def test_aprender_guarda_perfil_y_neurona(tmp_path: Path):
    directorio = tmp_path / "perfiles"
    neuronas = tmp_path / "neuronas.json"
    rasgos = features.extraer(PAGINAS)
    plan = {"contenedor": "unidad", "punto": "decimal"}
    auditoria_alta = {"puntaje": 0.96, "plantilla": 0.95}
    r = perfiles.aprender(
        "demo",
        rasgos,
        plan,
        auditoria_alta,
        PAGINAS,
        None,
        directorio=directorio,
        neuronas_path=neuronas,
    )
    assert r["aprendio"] is True
    assert directorio.is_dir() and list(directorio.glob("*.json"))
    assert neuronas.is_file()
    encontrado, tipo = perfiles.buscar_perfil(rasgos, directorio)
    assert encontrado is not None and tipo == "exacta"

    # Un documento primo (misma estructura, otra palabra) crea una variante si
    # el perfil no coincide exactamente.
    paginas2 = [{"pagina": 1, "texto": PAGINAS[0]["texto"] + "\nTALLER COMPLEMENTARIO\n"}]
    rasgos2 = features.extraer(paginas2)
    r2 = perfiles.aprender(
        "demo2",
        rasgos2,
        {"contenedor": "parte", "punto": "ordinal"},
        auditoria_alta,
        paginas2,
        None,
        directorio=directorio,
        neuronas_path=neuronas,
    )
    assert r2["aprendio"] is True


def test_aprender_rechaza_evaluacion_in_sample_con_verdad(tmp_path: Path):
    directorio = tmp_path / "perfiles"
    neuronas = tmp_path / "neuronas.json"
    rasgos = features.extraer(PAGINAS)
    r = perfiles.aprender(
        "demo",
        rasgos,
        {"contenedor": "unidad", "punto": "decimal"},
        {"puntaje": 0.99, "plantilla": 0.99},
        PAGINAS,
        {"esquema": 2},
        directorio=directorio,
        neuronas_path=neuronas,
    )
    assert r["aprendio"] is False
    assert r["motivo"] == "sin_holdout"
    assert not directorio.exists()
    assert not neuronas.exists()


def test_pool_rota_si_un_proveedor_no_da_200(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(proveedores, "CACHE", tmp_path)
    monkeypatch.setattr(proveedores, "SECRETS", tmp_path / "no_existe.json")
    secretos = {
        "groq": {"api_key": "k" * 20},
        "gemini": {"api_key": "g" * 20},
    }
    monkeypatch.setattr(proveedores, "_secretos", lambda: secretos)
    monkeypatch.setattr(proveedores, "_preferencia", lambda: ["groq", "gemini"])
    llamadas = []

    class Respuesta:
        def __init__(self, status: int, cuerpo: dict):
            self.status = status
            self._cuerpo = json.dumps(cuerpo).encode()

        def read(self):
            return self._cuerpo

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0):
        llamadas.append(req.full_url)
        if "groq" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 429, "rate", {}, None)
        return Respuesta(200, {"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    r = proveedores.chat([{"role": "user", "content": "hola"}], timeout=1)
    assert r is not None
    assert r["proveedor"] == "gemini"
    assert len(llamadas) >= 2


def test_ia_propone_y_cachea_sin_validar(monkeypatch, tmp_path: Path):
    def fake_chat(mensajes, **kwargs):
        return {
            "proveedor": "gemini",
            "modelo": "gemini-2.5-flash",
            "texto": json.dumps(
                {
                    "contenedor": "unidad",
                    "punto": "decimal",
                    "estructura_desconocida": False,
                    "limpiar_membrete": True,
                }
            ),
        }

    monkeypatch.setattr(proveedores, "chat", fake_chat)
    plan = ia.proponer_plan({"cuenta_unidad": 0.5}, ["rareza"], cache_dir=tmp_path)
    assert plan["contenedor"] == "unidad"
    assert plan["_proveedor"] == "gemini"
    assert ia.plan_valido(plan)
    assert list(tmp_path.glob("plan_*.json"))


def test_cooldown_salta_proveedor_caido_en_siguiente_llamada(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(proveedores, "CACHE", tmp_path)
    monkeypatch.setattr(proveedores, "SECRETS", tmp_path / "no_existe.json")
    secretos = {
        "groq": {"api_key": "k" * 20},
        "gemini": {"api_key": "g" * 20},
    }
    monkeypatch.setattr(proveedores, "_secretos", lambda: secretos)
    monkeypatch.setattr(proveedores, "_preferencia", lambda: ["groq", "gemini"])
    llamadas: list[str] = []

    class Respuesta:
        def __init__(self, status: int, cuerpo: dict):
            self.status = status
            self._cuerpo = json.dumps(cuerpo).encode()

        def read(self):
            return self._cuerpo

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0):
        llamadas.append(req.full_url)
        if "groq" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 429, "rate", {}, None)
        return Respuesta(200, {"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert proveedores.chat([{"role": "user", "content": "hola"}], timeout=1)
    assert sum("groq" in url for url in llamadas) == 1
    assert proveedores.chat([{"role": "user", "content": "hola"}], timeout=1)
    assert sum("groq" in url for url in llamadas) == 1
    assert proveedores._en_cooldown("groq") is True


def test_probar_proveedores_reporta_http_real(monkeypatch):
    def fake_chat(mensajes, **kwargs):
        return {
            "proveedor": "groq",
            "modelo": "modelo",
            "ok": False,
            "http": 429,
            "motivo": "http_429",
            "texto": "",
        }

    monkeypatch.setattr(proveedores, "chat", fake_chat)
    monkeypatch.setattr(proveedores, "_secretos", lambda: {})
    monkeypatch.setattr(
        proveedores,
        "_definiciones",
        lambda _secretos: [
            {
                "nombre": "groq",
                "base_url": "https://api.groq.com/openai/v1",
                "modelo": "modelo",
                "claves": ["k" * 20],
                "max_claves": 1,
            }
        ],
    )
    filas = proveedores.probar_proveedores()
    assert filas[0]["http"] == 429
    assert filas[0]["ok"] is False
    assert filas[0]["motivo"] == "http_429"
