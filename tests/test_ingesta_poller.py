"""Bandeja de ingesta: el poller de la compu baja texto plano y confirma el ack."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import ingesta_poller  # noqa: E402
import nube  # noqa: E402


class _ClienteFalso:
    def __init__(self, paquetes: list[dict]):
        self.paquetes = {p["id"]: p for p in paquetes}
        self.acks: list[str] = []

    def get(self, path: str) -> dict:
        if path == "/api/admin/ingesta/pendientes":
            return {
                "pendientes": [
                    {"id": p["id"], "creado": p.get("creado"), "resumen": p.get("resumen") or {}}
                    for p in self.paquetes.values()
                ]
            }
        if path.startswith("/api/admin/ingesta/"):
            pid = path.rsplit("/", 1)[-1]
            if pid not in self.paquetes:
                raise nube.ErrorNube("Ingesta inexistente", status=404)
            return self.paquetes[pid]
        raise AssertionError("GET inesperado: " + path)

    def post(self, path: str, data=None) -> dict:
        if path.startswith("/api/admin/ingesta/") and path.endswith("/ack"):
            pid = path.rsplit("/", 2)[-2]
            if pid not in self.paquetes:
                raise nube.ErrorNube("Ingesta inexistente", status=404)
            self.acks.append(pid)
            self.paquetes.pop(pid, None)
            return {"ok": True, "id": pid, "eliminado_en_nube": True}
        raise AssertionError("POST inesperado: " + path)


def _paquete(pid: str, texto: str = "texto plano") -> dict:
    return {
        "id": pid,
        "creado": "2026-12-17T03:00:00Z",
        "resumen": {"programa": "demo.pdf", "paginas": 1, "palabras": 2},
        "payload": {
            "version": 1,
            "sin_originales": True,
            "programa": {"nombre_archivo": "demo.pdf", "texto_plano": texto},
        },
    }


def test_poller_retira_guarda_y_confirma_ack(tmp_path):
    cliente = _ClienteFalso([_paquete("ing_abc_1", "contenido de prueba")])
    retirados = ingesta_poller.retirar_pendientes(cliente, tmp_path, log=lambda _m: None)
    assert len(retirados) == 1
    assert retirados[0]["id"] == "ing_abc_1" and retirados[0]["ack"] is True
    assert cliente.acks == ["ing_abc_1"]
    assert cliente.paquetes == {}
    ruta = tmp_path / "ingesta" / "ing_abc_1.json"
    assert ruta.is_file()
    registro = json.loads(ruta.read_text(encoding="utf-8"))
    assert registro["id"] == "ing_abc_1"
    assert registro["payload"]["sin_originales"] is True
    assert registro["payload"]["programa"]["texto_plano"] == "contenido de prueba"


def test_poller_no_pisa_archivo_existente_y_solo_reintenta_ack(tmp_path):
    cliente = _ClienteFalso([_paquete("ing_abc_2")])
    ruta = tmp_path / "ingesta" / "ing_abc_2.json"
    ruta.parent.mkdir(parents=True)
    ruta.write_text('{"id":"ing_abc_2","marca":"ya bajado"}', encoding="utf-8")
    retirados = ingesta_poller.retirar_pendientes(cliente, tmp_path, log=lambda _m: None)
    assert retirados == []
    assert cliente.acks == ["ing_abc_2"]
    assert cliente.paquetes == {}
    assert json.loads(ruta.read_text(encoding="utf-8"))["marca"] == "ya bajado"


def test_poller_ignora_payload_invalido_sin_confirmar(tmp_path):
    cliente = _ClienteFalso([{"id": "ing_mal_3", "creado": "x", "resumen": {}, "payload": None}])
    retirados = ingesta_poller.retirar_pendientes(cliente, tmp_path, log=lambda _m: None)
    assert retirados == []
    assert cliente.acks == []
    assert "ing_mal_3" in cliente.paquetes
    assert not (tmp_path / "ingesta" / "ing_mal_3.json").exists()
