"""Nube de plantillas: hash canónico, firma al traer y conflictos sin pisar."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))
sys.path.insert(0, str(REPO / "tools"))

import nube  # noqa: E402
from fenix_engine.verdad import (  # noqa: E402
    validacion_esta_firmada,
    validacion_vacia,
    validar,
)


def _verdad(
    *,
    origen: str = "ia",
    observaciones: str = "",
    texto_tarjeta: str = "Unidad 1",
    revisada: bool = False,
) -> dict:
    return {
        "esquema": 2,
        "plantilla_version": 3,
        "documento": "demo.pdf",
        "proyecto": "demo",
        "metadatos": {
            "tipo_documento": "programa",
            "institucion": "Universidad Demo",
            "facultad": "",
            "carrera": "",
            "catedra": "Cátedra Demo",
            "anio": "2026",
            "anio_cursada": "",
            "vigencia": "",
            "regimen": "",
            "carga_horaria": "",
            "equipo": "",
        },
        "observaciones": observaciones,
        "formato": "unidad",
        "nodos": [],
        "citas_generales": [],
        "orden_corpus": [],
        "anti_ejemplos": [],
        "notas": [
            {
                "id": "nota-1",
                "tipo": "otro",
                "que_vi": "algo",
                "motivo": "probar",
                "contenido_demandado": "nada",
                "respuesta_humana": "",
                "referencia": {"tarjeta_id": "n1", "pagina": 1, "texto": "Unidad 1"},
            }
        ],
        "tarjetas_ui": [
            {
                "ident": 1,
                "id": "n1",
                "tipo": "unidad",
                "texto": texto_tarjeta,
                "categoria": "unidad",
                "categoria_estructura": "SUBSECCIÓN",
                "pagina": "1",
                "anti": False,
                "revisada": revisada,
            }
        ],
        "validacion": validacion_vacia(origen),
        "provenance": {"fecha": "", "autor": "", "nota": ""},
    }


def _remote_validada(seed: dict, **cambios) -> dict:
    truth = copy.deepcopy(seed)
    truth.update(cambios)
    truth["validacion"] = {
        **validacion_vacia("ia"),
        "validado_por_humano": True,
        "fecha_validacion": "2026-12-16T10:00:00.000Z",
        "firma": None,
        "validado_por": "humano_ui:movil-1:Móvil 1",
        "requiere_revalidacion": False,
    }
    return truth


class _ClienteFalso:
    def __init__(self, record: dict, truth: dict):
        self.record = record
        self.truth = truth
        self.llamadas: list[str] = []

    def get(self, path: str) -> dict:
        self.llamadas.append(path)
        return {"record": copy.deepcopy(self.record), "truth": copy.deepcopy(self.truth)}


def _record_para(seed: dict, remote: dict, **extra) -> dict:
    record = {
        "slug": "demo",
        "publicado": True,
        "estado": "validado_humano",
        "validado": True,
        "version": 3,
        "source_hash": nube.hash_fuente(remote),
        "seed_hash": nube.hash_fuente(seed),
    }
    record.update(extra)
    return record


def _proyecto_tmp(tmp_path: Path, truth: dict) -> tuple[Path, Path]:
    verdad_dir = tmp_path / "proyectos" / "demo" / "verdad"
    verdad_dir.mkdir(parents=True)
    ruta = verdad_dir / "verdad.json"
    ruta.write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    return verdad_dir, ruta


def test_hash_fuente_ignora_validacion_provenance_y_revisada():
    base = _verdad()
    variante = copy.deepcopy(base)
    variante["validacion"] = {
        **validacion_vacia("ia"),
        "validado_por_humano": True,
        "firma": "abc",
        "fecha_validacion": "2026-12-16T10:00:00Z",
    }
    variante["provenance"] = {"fecha": "2026-01-01T00:00:00Z", "autor": "otra", "nota": "x"}
    variante["tarjetas_ui"][0]["revisada"] = True
    assert nube.hash_fuente(base) == nube.hash_fuente(variante)

    otra = copy.deepcopy(base)
    otra["observaciones"] = "contenido distinto"
    assert nube.hash_fuente(base) != nube.hash_fuente(otra)
    otra_tarjeta = copy.deepcopy(base)
    otra_tarjeta["tarjetas_ui"][0]["texto"] = "Unidad 2"
    assert nube.hash_fuente(base) != nube.hash_fuente(otra_tarjeta)


def test_hash_fuente_normaliza_enteros_como_javascript():
    con_float = _verdad()
    con_float["tarjetas_ui"][0]["ident"] = 1.0
    con_float["notas"][0]["referencia"]["pagina"] = 1.0
    con_int = _verdad()
    con_int["tarjetas_ui"][0]["ident"] = 1
    con_int["notas"][0]["referencia"]["pagina"] = 1
    assert nube.hash_fuente(con_float) == nube.hash_fuente(con_int)


def test_firmar_validacion_remota_conserva_dispositivo_y_fecha():
    seed = _verdad()
    remote = _remote_validada(seed, observaciones="cambio desde móvil")
    assert validar(remote) == []
    firmada = nube._firmar_validacion_remota(remote)
    assert validacion_esta_firmada(firmada) is True
    assert firmada["validacion"]["validado_por"] == "humano_ui:movil-1:Móvil 1"
    assert firmada["validacion"]["fecha_validacion"] == "2026-12-16T10:00:00.000Z"
    assert firmada["validacion"]["requiere_revalidacion"] is False


def test_firmar_rechaza_no_validada():
    remote = _verdad()
    try:
        nube._firmar_validacion_remota(remote)
    except nube.ErrorNube as exc:
        assert "no está validada" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("debió rechazar una verdad sin validación humana")


def test_traer_integra_con_backup_si_local_es_la_semilla(tmp_path):
    seed = _verdad(observaciones="")
    remote = _remote_validada(seed, observaciones="cambio remoto validado")
    record = _record_para(seed, remote)
    verdad_dir, ruta = _proyecto_tmp(tmp_path, seed)
    cliente = _ClienteFalso(record, remote)

    res = nube._traer_uno(cliente, tmp_path, "demo", record, log=lambda _m: None)
    assert res["resultado"] == "integrado", res
    assert Path(res["backup"]).is_file()
    guardada = json.loads(ruta.read_text(encoding="utf-8"))
    assert guardada["observaciones"] == "cambio remoto validado"
    assert guardada["validacion"]["validado_por"] == "humano_ui:movil-1:Móvil 1"
    assert validacion_esta_firmada(guardada) is True
    # El respaldo conserva la semilla sin tocar.
    respaldo = json.loads(Path(res["backup"]).read_text(encoding="utf-8"))
    assert respaldo["observaciones"] == ""


def test_traer_sin_cambios_si_local_ya_esta_firmada_e_identica(tmp_path):
    seed = _verdad()
    remote = _remote_validada(seed)
    record = _record_para(seed, remote)
    _, ruta = _proyecto_tmp(tmp_path, remote)
    from fenix_engine.verdad import guardar, marcar_validacion_humana

    local_firmada = copy.deepcopy(remote)
    marcar_validacion_humana(
        local_firmada,
        validado_por="humano_ui:movil-1:Móvil 1",
        fecha="2026-12-16T10:00:00.000Z",
        origen_defecto="ia",
    )
    guardar(local_firmada, ruta)
    cliente = _ClienteFalso(record, remote)
    res = nube._traer_uno(cliente, tmp_path, "demo", record, log=lambda _m: None)
    assert res["resultado"] == "sin_cambios", res


def test_traer_conflicto_si_local_cambio_despues_de_publicar(tmp_path):
    seed = _verdad(observaciones="")
    local = _verdad(observaciones="cambio local humano")
    remote = _remote_validada(seed, observaciones="cambio remoto validado")
    record = _record_para(seed, remote)
    verdad_dir, ruta = _proyecto_tmp(tmp_path, local)
    cliente = _ClienteFalso(record, remote)

    res = nube._traer_uno(cliente, tmp_path, "demo", record, log=lambda _m: None)
    assert res["resultado"] == "conflicto", res
    # El archivo local no se pisó.
    assert json.loads(ruta.read_text(encoding="utf-8"))["observaciones"] == "cambio local humano"
    propuesta = Path(res["propuesta"])
    conflicto = Path(res["conflicto"])
    assert propuesta.is_file() and conflicto.is_file()
    assert propuesta.parent == verdad_dir / "propuestas"
    datos_propuesta = json.loads(propuesta.read_text(encoding="utf-8"))
    assert datos_propuesta["observaciones"] == "cambio remoto validado"
    assert validacion_esta_firmada(datos_propuesta) is True
    meta = json.loads(conflicto.read_text(encoding="utf-8"))
    assert meta["motivo"] == "conflicto_local_cambio_despues_de_publicar"
    assert meta["hash_local_actual"] == nube.hash_fuente(local)
    assert meta["hash_semilla_publicada"] == nube.hash_fuente(seed)
    assert meta["hash_remoto_validado"] == nube.hash_fuente(remote)


def test_traer_omite_si_no_esta_validada(tmp_path):
    seed = _verdad()
    record = {
        "slug": "demo",
        "publicado": True,
        "estado": "ia_pendiente",
        "version": 1,
        "source_hash": nube.hash_fuente(seed),
        "seed_hash": nube.hash_fuente(seed),
    }
    _proyecto_tmp(tmp_path, seed)
    cliente = _ClienteFalso(record, seed)
    res = nube._traer_uno(cliente, tmp_path, "demo", record, log=lambda _m: None)
    assert res["resultado"] == "omitido", res


def test_traer_hash_remoto_alterado_no_integra(tmp_path):
    seed = _verdad()
    remote = _remote_validada(seed, observaciones="remoto")
    record = _record_para(seed, remote, source_hash="0" * 64)
    _, ruta = _proyecto_tmp(tmp_path, seed)
    cliente = _ClienteFalso(record, remote)
    res = nube._traer_uno(cliente, tmp_path, "demo", record, log=lambda _m: None)
    assert res["resultado"] == "error", res
    assert Path(res["propuesta"]).is_file() and Path(res["conflicto"]).is_file()
    assert json.loads(ruta.read_text(encoding="utf-8"))["observaciones"] == ""


def test_construir_worker_embebe_assets_y_do():
    codigo = nube.construir_worker()
    assert "__ASSETS_JSON__" not in codigo
    assert "class FenixDO" in codigo
    assert "FENIX_DO" in codigo
    assert '"body":"<!doctype html>' in codigo or "doctype html" in codigo
    assert len(codigo) > 50_000
