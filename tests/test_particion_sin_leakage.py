"""La partición de verdad estructural no mezcla train y holdout."""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANIFIESTO = REPO / "docs" / "plan" / "MANIFIESTO_PARTICION.json"


def _manifiesto() -> dict:
    return json.loads(MANIFIESTO.read_text(encoding="utf-8"))


def test_manifiesto_tiene_splits_disjuntos_por_documento():
    datos = _manifiesto()
    train = set(datos["train"])
    holdout = set(datos["holdout"])
    assert train
    assert len(holdout) == 2
    assert train & holdout == set()
    nombres = [doc["proyecto"] for doc in datos["documentos"]]
    assert len(nombres) == len(set(nombres))
    assert set(nombres) == train | holdout
    for doc in datos["documentos"]:
        assert doc["split"] in {"train", "holdout"}
        assert len(doc["sha256_verdad"]) == 64
        assert doc["familia"]


def test_familias_holdout_no_aparecen_en_train():
    datos = _manifiesto()
    familias_holdout = {
        doc["familia"] for doc in datos["documentos"] if doc["split"] == "holdout"
    }
    familias_train = {
        doc["familia"] for doc in datos["documentos"] if doc["split"] == "train"
    }
    assert familias_holdout & familias_train == set()


def test_holdout_tiene_formatos_distintos():
    datos = _manifiesto()
    formatos = {
        doc["formato"] for doc in datos["documentos"] if doc["split"] == "holdout"
    }
    assert len(formatos) >= 2
