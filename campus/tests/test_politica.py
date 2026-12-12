from __future__ import annotations

from pathlib import Path

from campus.politica import Politica

POLITICA = Path(__file__).resolve().parents[1] / "politica.json"


def _politica() -> Politica:
    return Politica.cargar(POLITICA)


def test_trabajo_social_segundo_permanente():
    clasificacion = _politica().clasificar(
        "Trabajo Social 2° año", "ts2", "Facultad de Ciencias Sociales"
    )
    assert clasificacion.carrera == "Trabajo Social"
    assert clasificacion.anio_cursada == 2
    assert clasificacion.regla == "permanente"


def test_trabajo_social_quinto_temporal():
    clasificacion = _politica().clasificar(
        "Trabajo Social 5° año", "ts5", "Facultad de Ciencias Sociales"
    )
    assert clasificacion.anio_cursada == 5
    assert clasificacion.regla == "temporal"


def test_carrera_desconocida_temporal_y_anio_nulo():
    clasificacion = _politica().clasificar("Seminario optativo", "sem", "Otra facultad")
    assert clasificacion.carrera is None
    assert clasificacion.anio_cursada is None
    assert clasificacion.regla == "temporal"


def test_objetivos_solo_incluyen_alcance_declarado():
    politica = _politica()
    ts2 = politica.clasificar("Trabajo Social 2° año", "ts2", "Facultad de Ciencias Sociales")
    otra = politica.clasificar("Otra carrera 2° año", "otra", "Otra facultad")
    assert politica.seleccionada(ts2) is True
    assert politica.seleccionada(otra) is False


def test_objetivo_puede_restringir_anios(tmp_path):
    ruta = tmp_path / "politica.json"
    ruta.write_text(
        '{"reglas":[{"facultad":"Facultad de Ciencias Sociales",'
        '"carrera":"Trabajo Social","anios_permanentes":[2,3],"resto":"temporal"}],'
        '"patrones_anio":["(?i)(\\\\d)\\\\s*°?\\\\s*año"],'
        '"objetivos":[{"facultad":"Facultad de Ciencias Sociales",'
        '"carrera":"Trabajo Social","anios":[2]}]}',
        encoding="utf-8",
    )
    politica = Politica.cargar(ruta)
    assert politica.seleccionada(
        politica.clasificar("Trabajo Social 2° año", "ts2", "Facultad de Ciencias Sociales")
    )
    assert not politica.seleccionada(
        politica.clasificar("Trabajo Social 5° año", "ts5", "Facultad de Ciencias Sociales")
    )


def test_carrera_solo_en_objetivos_es_temporal_y_seleccionable(tmp_path):
    ruta = tmp_path / "politica.json"
    ruta.write_text(
        '{"reglas":[],'
        '"patrones_anio":["(?i)(\\\\d)\\\\s*°?\\\\s*año"],'
        '"objetivos":[{"facultad":"Facultad de Ingeniería",'
        '"carrera":"Ingeniería Civil","anios":[1]}]}',
        encoding="utf-8",
    )
    politica = Politica.cargar(ruta)
    clasificacion = politica.clasificar(
        "Ingeniería Civil 1° año", "ic1", "Facultad de Ingeniería"
    )
    assert clasificacion.carrera == "Ingeniería Civil"
    assert clasificacion.regla == "temporal"
    assert politica.seleccionada(clasificacion)
