"""Contrato del bosque conexionista: votos, margen, abstención y JSON."""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

import pytest
from fenix_engine.ensemble import (
    UMBRAL_MARGEN,
    UMBRAL_SCORE,
    Arbol,
    Bosque,
    BosqueInvalido,
    Condicion,
    cargar_bosque,
    confianza,
    guardar_bosque,
    serializar_bosque,
)
from fenix_engine.senales import CLASES, FEATURES

RAIZ = Path(__file__).parents[1]
PROVENANCE = {
    "calibrado": False,
    "fecha": "2026-12-13",
    "documentos": [],
    "f1": {},
    "commit_parser": "2726172d8aed5b0d115c0a0515a5c82e2e546653",
}


def _neutras(**cambios: float) -> dict[str, float]:
    """Todas las features en cero, con las neutras del diseño en su valor base."""
    valores = dict.fromkeys(FEATURES, 0.0)
    valores.update({"tamano_rel": 1.0})
    valores.update(cambios)
    return valores


def _arbol(id_arbol: str, clase: str, peso: float) -> Arbol:
    feature = {
        "contenedor": ("rotulo", ">=", 1.0),
        "punto": ("numeral", ">=", 0.6),
        "cita": ("autor_anio", ">=", 1.0),
        "ruido": ("repetido", ">=", 1.0),
    }[clase]
    return Arbol(
        id=id_arbol,
        clase=clase,
        peso=peso,
        condiciones=(Condicion(*feature),),
    )


def _bosque(arboles: list[Arbol] | None = None) -> Bosque:
    if arboles is None:
        arboles = [_arbol(clase[:3], clase, 2.0) for clase in CLASES]
    documentacion = {arbol.id: f"explica {arbol.id}" for arbol in arboles}
    return Bosque(
        version=1,
        arboles=tuple(arboles),
        documentacion=documentacion,
        provenance=dict(PROVENANCE),
    )


# --------------------------------------------------------------------------- #
# Votación
# --------------------------------------------------------------------------- #


def test_votar_suma_ponderada_y_registra_votos():
    votos = _bosque().votar(_neutras(rotulo=1.0))

    assert votos["contenedor"]["score"] == pytest.approx(0.8808, abs=1e-4)
    assert votos["contenedor"]["margen"] == pytest.approx(0.3808, abs=1e-4)
    assert votos["contenedor"]["votos"] == ["con"]
    for clase in ("punto", "cita", "ruido"):
        assert votos[clase]["score"] == 0.5
        assert votos[clase]["votos"] == []


def test_votar_sin_arboles_que_disparan_es_neutro():
    votos = _bosque().votar(_neutras())
    for clase in CLASES:
        assert votos[clase] == {"score": 0.5, "margen": 0.0, "votos": []}


def test_peso_negativo_resta_y_da_margen_negativo():
    arboles = [_arbol(clase[:3], clase, 2.0) for clase in CLASES]
    arboles.append(Arbol("resta", "contenedor", -1.0, (Condicion("vineta", ">=", 1.0),)))
    votos = _bosque(arboles).votar(_neutras(vineta=1.0))
    assert votos["contenedor"]["score"] == pytest.approx(0.2689, abs=1e-4)
    assert votos["contenedor"]["margen"] < 0


def test_empate_entre_dos_clases_abstiene():
    arboles = [
        _arbol("con", "contenedor", 1.5),
        _arbol("pun", "punto", 1.5),
        _arbol("cit", "cita", 2.0),
        _arbol("rui", "ruido", 2.0),
    ]
    votos = _bosque(arboles).votar(_neutras(rotulo=1.0, numeral=1.0))

    assert votos["contenedor"]["score"] == votos["punto"]["score"]
    assert votos["contenedor"]["margen"] == 0.0
    decision = confianza(votos)
    assert decision["abstener"] is True
    assert decision["margen"] == 0.0


def test_regla_de_abstencion_por_score_y_por_margen():
    # Margen holgado pero score bajo: manda el umbral de score.
    bajo = {
        "contenedor": {"score": 0.55, "margen": 0.30, "votos": ["con"]},
        "punto": {"score": 0.50, "margen": -0.30, "votos": []},
    }
    assert confianza(bajo, umbral_margen=0.0, umbral_score=UMBRAL_SCORE)["abstener"] is True

    # Score suficiente pero ventaja mínima: manda el umbral de margen.
    apretado = {
        "contenedor": {"score": 0.80, "margen": 0.02, "votos": ["con"]},
        "punto": {"score": 0.78, "margen": -0.02, "votos": ["pun"]},
    }
    decision = confianza(apretado, umbral_margen=UMBRAL_MARGEN, umbral_score=0.60)
    assert decision["abstener"] is True
    assert decision["clase"] == "contenedor"


def test_confianza_acepta_un_arbol_fuerte():
    votos = _bosque().votar(_neutras(rotulo=1.0))
    decision = confianza(votos)
    assert decision["clase"] == "contenedor"
    assert decision["score"] == pytest.approx(0.8808, abs=1e-4)
    assert decision["margen"] == pytest.approx(0.3808, abs=1e-4)
    assert decision["abstener"] is False


def test_confianza_sin_votos_se_abstiene():
    assert confianza({}) == {"clase": None, "score": 0.0, "margen": 0.0, "abstener": True}


# --------------------------------------------------------------------------- #
# Condiciones
# --------------------------------------------------------------------------- #


def test_operadores_in_igualdad_y_feature_ausente():
    en_lista = Arbol("a", "punto", 1.0, (Condicion("numeral", "in", [0.6, 1.0]),))
    exacto = Arbol("b", "punto", 1.0, (Condicion("posicion_rel", "==", 0.95),))
    ausente = Arbol("c", "punto", 1.0, (Condicion("sangria", ">=", 1.0),))

    assert en_lista.dispara({"numeral": 1.0}) is True
    assert en_lista.dispara({"numeral": 0.3}) is False
    assert exacto.dispara({"posicion_rel": 0.95}) is True
    assert exacto.dispara({"posicion_rel": 0.9501}) is False
    assert ausente.dispara({}) is False


# --------------------------------------------------------------------------- #
# Serialización y validación
# --------------------------------------------------------------------------- #


def test_serializacion_ida_y_vuelta(tmp_path):
    bosque = _bosque()
    destino = guardar_bosque(bosque, tmp_path / "bosque.json")
    texto = destino.read_text(encoding="utf-8")

    cargado = cargar_bosque(destino)
    assert cargado.a_datos() == bosque.a_datos()
    assert serializar_bosque(cargado) == texto
    assert json.loads(texto)["version"] == 1


def _quitar_clase(datos: dict) -> None:
    datos["arboles"] = [arbol for arbol in datos["arboles"] if arbol["clase"] != "cita"]
    datos["documentacion"].pop("cit")


def _duplicar_id(datos: dict) -> None:
    datos["arboles"][1]["id"] = datos["arboles"][0]["id"]


CASOS_INVALIDOS = [
    ("operador", lambda datos: datos["arboles"][0]["condiciones"][0].update({"op": "~="})),
    ("feature", lambda datos: datos["arboles"][0]["condiciones"][0].update({"feature": "magia"})),
    ("clase", lambda datos: datos["arboles"][0].update({"clase": "cuerpo"})),
    ("sin_provenance", lambda datos: datos["provenance"].pop("fecha")),
    ("peso_cero", lambda datos: datos["arboles"][0].update({"peso": 0})),
    ("sin_documentacion", lambda datos: datos["documentacion"].pop("con")),
    ("version", lambda datos: datos.update({"version": 0})),
    ("id_duplicado", _duplicar_id),
    ("clase_sin_arboles", _quitar_clase),
]


@pytest.mark.parametrize(
    ("caso", "romper"),
    CASOS_INVALIDOS,
    ids=[caso for caso, _ in CASOS_INVALIDOS],
)
def test_bosque_invalido_no_carga(caso, romper):
    datos = _bosque().a_datos()
    romper(datos)
    with pytest.raises(BosqueInvalido):
        Bosque.desde_datos(datos)


def test_arbol_con_condiciones_vacias_es_invalido():
    with pytest.raises(BosqueInvalido):
        Arbol.desde_datos(
            {"id": "x", "clase": "punto", "peso": 1.0, "condiciones": []}
        )


# --------------------------------------------------------------------------- #
# Determinismo y bosque publicado
# --------------------------------------------------------------------------- #


def test_determinismo_con_arboles_barajados():
    arboles = [_arbol(clase[:3], clase, 2.0) for clase in CLASES]
    referencia = _bosque(arboles).votar(_neutras(rotulo=1.0, numeral=1.0))
    for semilla in range(5):
        barajados = list(arboles)
        random.Random(semilla).shuffle(barajados)
        assert _bosque(barajados).votar(_neutras(rotulo=1.0, numeral=1.0)) == referencia


def test_bosque_del_repo_tiene_tres_arboles_por_clase():
    bosque = cargar_bosque(RAIZ / "profiles" / "bosque.json")
    por_clase = Counter(arbol.clase for arbol in bosque.arboles)

    assert set(por_clase) == set(CLASES)
    assert all(total >= 3 for total in por_clase.values())
    assert set(bosque.documentacion) == {arbol.id for arbol in bosque.arboles}
    assert bosque.provenance["calibrado"] is False
