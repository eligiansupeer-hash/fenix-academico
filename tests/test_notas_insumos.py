"""Conversión de notas humanas a insumos del sistema, sin contaminar expertos."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import notas  # noqa: E402


def test_clasifica_nota_de_cita_cortada_como_test_de_regresion():
    nota = {
        "que_vi": "La cita actual está cortada",
        "motivo": "La cita siguiente continúa la misma cita",
        "contenido_demandado": "AUTOR (2020). Obra completa.",
        "referencia": {"tarjeta_id": "n3", "pagina": 2},
    }
    clasificacion = notas.clasificar_nota(nota)
    assert clasificacion["tipo"] == "citas"
    assert clasificacion["problema"] == "segmentacion"
    assert clasificacion["destino"] == "parser_citas"
    assert clasificacion["insumo"] == "test_regresion"
    assert clasificacion["test_sugerido"]["esperado"] == "AUTOR (2020). Obra completa."


def test_convierte_verdad_notas_sin_modificarla_ni_tocar_expertos(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    proyecto = tmp_path / "fenix" / "proyectos" / "demo"
    verdad_dir = proyecto / "verdad"
    verdad_dir.mkdir(parents=True)
    verdad = {
        "esquema": 2,
        "plantilla_version": 3,
        "documento": "programa.pdf",
        "notas": [
            {
                "id": "nota-1",
                "tipo": "corte_pagina",
                "que_vi": "La cita está cortada",
                "motivo": "Sigue en la línea siguiente",
                "contenido_demandado": "Cita unida",
                "respuesta_humana": "Revisado: unir con la línea siguiente.",
                "referencia": {"tarjeta_id": "n2"},
            },
            {
                "id": "nota-2",
                "que_vi": "El encabezado aparece como unidad",
                "motivo": "Es texto repetido de página",
            },
        ],
    }
    ruta = verdad_dir / "verdad.json"
    ruta.write_text(json.dumps(verdad, ensure_ascii=False), encoding="utf-8")
    antes = ruta.read_bytes()

    codigo = notas.main(["--home", str(tmp_path / "fenix"), "--json"])
    assert codigo == 0
    assert ruta.read_bytes() == antes
    assert not (proyecto / "work").exists()
    assert not (tmp_path / "fenix" / "evidencia").exists()
    salida = tmp_path / "fenix" / "notas" / "insights.jsonl"
    filas = [
        json.loads(linea)
        for linea in salida.read_text(encoding="utf-8").splitlines()
        if linea
    ]
    assert len(filas) == 2
    assert {fila["clasificacion"]["tipo"] for fila in filas} == {
        "citas",
        "estructura",
    }
    assert all(fila["estado"] == "pendiente_revision_humana" for fila in filas)
    assert all(fila["no_entra_a_expertos"] is True for fila in filas)
    assert all(fila["origen"] == "nota_humana_convertida" for fila in filas)
    assert filas[0]["contenido_demandado"] == "Cita unida"
    assert filas[0]["tipo_nota"] == "corte_pagina"
    assert filas[0]["respuesta_humana"] == "Revisado: unir con la línea siguiente."
