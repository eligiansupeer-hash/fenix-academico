"""Validación humana, firma, estados visibles y puerta de producción."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "console"))
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.verdad import (  # noqa: E402
    firma_plantilla,
    marcar_validacion_humana,
    normalizar_validacion,
    plantilla_apta_para_produccion,
    validacion_esta_firmada,
    validacion_vacia,
    validar,
)
from verificador import (  # noqa: E402
    ANTI_TIPOS,
    COLORES_VISIBLE,
    VISIBLE_FALTAN,
    VISIBLE_IA,
    VISIBLE_SIN,
    VISIBLE_VALIDADA,
    info_plantilla_en_verdad,
    programas_visibles_selector,
)


def _verdad(origen: str = "humano", *, con_validacion: bool = True) -> dict:
    datos = {
        "esquema": 2,
        "plantilla_version": 3,
        "documento": "demo.pdf",
        "proyecto": "demo",
        "metadatos": {},
        "observaciones": "",
        "formato": "unidad",
        "nodos": [
            {
                "id": "n1",
                "tipo": "unidad",
                "titulo": "Unidad 1",
                "citas": [],
                "hijos": [],
            }
        ],
        "citas_generales": [],
        "orden_corpus": [
            {"texto": "Unidad 1", "pertenencia": "unidad", "pagina": 1}
        ],
        "anti_ejemplos": [],
        "notas": [],
        "tarjetas_ui": [
            {
                "ident": 1,
                "tipo": "unidad",
                "texto": "Unidad 1",
                "categoria": "unidad",
                "revisada": False,
            }
        ],
        "provenance": {"fecha": "", "autor": "", "nota": ""},
    }
    if con_validacion:
        datos["validacion"] = validacion_vacia(origen)
    return datos


def _escribir(carpeta: Path, datos: dict) -> Path:
    verdad = carpeta / "verdad"
    verdad.mkdir(parents=True, exist_ok=True)
    (verdad / "verdad.json").write_text(
        json.dumps(datos, ensure_ascii=False), encoding="utf-8"
    )
    return verdad


def test_legado_sin_bloque_es_amarillo_y_apto_para_produccion():
    datos = _verdad(con_validacion=False)
    assert validar(datos) == []
    assert plantilla_apta_para_produccion(datos) is True
    assert normalizar_validacion(datos.get("validacion"))["origen"] == "legado"


def test_ia_sin_validar_es_roja_y_no_entra_a_produccion(tmp_path):
    verdad = _escribir(tmp_path / "ia", _verdad("ia"))
    info = info_plantilla_en_verdad(verdad)
    assert info["clave"] == VISIBLE_IA
    assert info["color"] == COLORES_VISIBLE[VISIBLE_IA]
    assert info["bg"] == COLORES_VISIBLE[VISIBLE_IA][0]
    assert info["pendiente"] is True
    assert "PENDIENTE" in info["etiqueta"]
    datos = json.loads((verdad / "verdad.json").read_text(encoding="utf-8"))
    assert plantilla_apta_para_produccion(datos) is False


def test_humana_sin_validar_es_amarilla_y_no_entra(tmp_path):
    verdad = _escribir(tmp_path / "humana", _verdad("humano"))
    info = info_plantilla_en_verdad(verdad)
    assert info["clave"] == VISIBLE_FALTAN
    assert info["color"] == COLORES_VISIBLE[VISIBLE_FALTAN]
    assert info["pendiente"] is True
    datos = json.loads((verdad / "verdad.json").read_text(encoding="utf-8"))
    assert plantilla_apta_para_produccion(datos) is False


def test_sin_plantilla_es_blanca(tmp_path):
    info = info_plantilla_en_verdad(tmp_path / "vacio" / "verdad")
    assert info["clave"] == VISIBLE_SIN
    assert info["color"] == COLORES_VISIBLE[VISIBLE_SIN]
    assert info["color"][0] == "#ffffff"
    assert info["etiqueta"] == "SIN PLANTILLA"


def test_validacion_humana_firma_pasa_a_verde_y_produccion(tmp_path):
    datos = _verdad("ia")
    marcar_validacion_humana(datos, fecha="2026-12-15T12:00:00+00:00")
    assert datos["validacion"]["origen"] == "ia"
    assert datos["validacion"]["validado_por_humano"] is True
    assert datos["validacion"]["fecha_validacion"] == "2026-12-15T12:00:00+00:00"
    assert datos["validacion"]["firma"] == firma_plantilla(datos)
    assert validacion_esta_firmada(datos) is True
    assert plantilla_apta_para_produccion(datos) is True
    assert validar(datos) == []
    verdad = _escribir(tmp_path / "validada", datos)
    info = info_plantilla_en_verdad(verdad)
    assert info["clave"] == VISIBLE_VALIDADA
    assert info["color"] == COLORES_VISIBLE[VISIBLE_VALIDADA]
    assert info["etiqueta"] == "VALIDADO POR HUMANO"
    assert info["pendiente"] is False
    assert "firma" in json.loads((verdad / "verdad.json").read_text(encoding="utf-8"))["validacion"]


def test_editar_despues_de_validar_invalida_firma_y_vuelve_a_rojo(tmp_path):
    datos = _verdad("ia")
    marcar_validacion_humana(datos)
    editado = copy.deepcopy(datos)
    editado["metadatos"]["catedra"] = "Otra"
    assert validacion_esta_firmada(editado) is False
    assert plantilla_apta_para_produccion(editado) is False
    verdad = _escribir(tmp_path / "editada", editado)
    info = info_plantilla_en_verdad(verdad)
    assert info["clave"] == VISIBLE_IA
    assert "CAMBIÓ TRAS VALIDAR" in info["etiqueta"]
    # La UI además limpia la bandera al guardar y marca requiere_revalidacion.
    editado["validacion"]["validado_por_humano"] = False
    editado["validacion"]["firma"] = None
    editado["validacion"]["requiere_revalidacion"] = True
    assert plantilla_apta_para_produccion(editado) is False
    assert normalizar_validacion(editado["validacion"])["requiere_revalidacion"] is True


def test_selector_visible_pinta_los_cuatro_colores_y_filtra_solo_verdes(tmp_path):
    documentos = [
        tmp_path / nombre
        for nombre in ("a-ia.pdf", "b-legado.pdf", "c-sin.pdf", "d-validada.pdf")
    ]
    for documento in documentos:
        documento.write_bytes(b"%PDF")
    proyectos = tmp_path / "fenix" / "proyectos"
    _escribir(proyectos / "a-ia", _verdad("ia"))
    _escribir(proyectos / "b-legado", _verdad(con_validacion=False))
    validada = _verdad("humano")
    marcar_validacion_humana(validada)
    _escribir(proyectos / "d-validada", validada)

    def info_de(documento: Path) -> dict:
        return info_plantilla_en_verdad(proyectos / documento.stem / "verdad")

    filas = programas_visibles_selector(
        documentos, info_de, solo_pendientes=False
    )
    por_nombre = {fila["documento"].name: fila for fila in filas}
    assert por_nombre["a-ia.pdf"]["clave"] == VISIBLE_IA
    assert por_nombre["b-legado.pdf"]["clave"] == VISIBLE_FALTAN
    assert por_nombre["c-sin.pdf"]["clave"] == VISIBLE_SIN
    assert por_nombre["d-validada.pdf"]["clave"] == VISIBLE_VALIDADA
    assert all(fila["visible"] for fila in filas)

    pendientes = programas_visibles_selector(
        documentos, info_de, solo_pendientes=True
    )
    visibles = [fila["documento"].name for fila in pendientes if fila["visible"]]
    assert visibles == ["a-ia.pdf", "b-legado.pdf", "c-sin.pdf"]


def test_validar_rechaza_bloque_validacion_mal_formado():
    datos = _verdad()
    datos["validacion"]["origen"] = "extraterrestre"
    datos["validacion"]["fecha_validacion"] = "no-es-fecha"
    errores = validar(datos)
    assert any("validacion.origen" in error for error in errores)
    assert any("validacion.fecha_validacion" in error for error in errores)


def test_check_revisada_no_invalida_la_firma_humana():
    datos = _verdad("ia")
    marcar_validacion_humana(datos)
    firma_antes = datos["validacion"]["firma"]
    datos["tarjetas_ui"][0]["revisada"] = True
    assert firma_plantilla(datos) == firma_antes
    assert validacion_esta_firmada(datos) is True
    assert plantilla_apta_para_produccion(datos) is True


def test_anti_tipo_seccion_sin_material_util_es_green_legado_auditado(tmp_path):
    from fenix_engine.verdad import marcar_validacion_humana
    from verificador import VISIBLE_VALIDADA, info_plantilla_en_verdad

    assert "no contiene material útil" in ANTI_TIPOS
    datos = _verdad(con_validacion=False)
    marcar_validacion_humana(
        datos,
        validado_por="auditoria_ia_legado_humano",
        origen_defecto="legado",
    )
    assert datos["validacion"]["origen"] == "legado"
    assert datos["validacion"]["validado_por"] == "auditoria_ia_legado_humano"
    assert datos["validacion"]["validado_por_humano"] is True
    assert validacion_esta_firmada(datos) is True
    assert plantilla_apta_para_produccion(datos) is True
    verdad = _escribir(tmp_path / "legado-auditado", datos)
    info = info_plantilla_en_verdad(verdad)
    assert info["clave"] == VISIBLE_VALIDADA
