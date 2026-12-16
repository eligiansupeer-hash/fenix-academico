"""Catálogo global de categorías libres de tarjetas."""

from fenix_engine.categorias import (
    clave_categoria,
    etiquetas_categoria,
    registrar_categoria,
)


def test_categoria_nueva_persiste_y_aparece_en_otro_documento(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    assert "unidad" in etiquetas_categoria("contenido")
    assert "TÍTULO" in etiquetas_categoria("estructura")
    assert "BLOQUE DE TEXTO NARRATIVO" in etiquetas_categoria("estructura")
    assert "objetivos específicos" not in etiquetas_categoria("estructura")

    guardada = registrar_categoria("objetivos específicos", "estructura")
    assert guardada == "objetivos específicos"
    assert "objetivos específicos" in etiquetas_categoria("estructura")
    # Otro documento/otra lectura ve la misma categoría.
    assert "objetivos específicos" in etiquetas_categoria("estructura")

    # No duplica por mayúsculas, tildes ni espacios repetidos.
    assert registrar_categoria("  OBJETIVOS   ESPECIFICOS ", "estructura") == (
        "objetivos específicos"
    )
    assert etiquetas_categoria("estructura").count("objetivos específicos") == 1

    registrar_categoria("proyecto integrador", "contenido")
    assert "proyecto integrador" in etiquetas_categoria("contenido")
    assert clave_categoria("Proyecto Integrador") == "proyecto integrador"
    assert (tmp_path / "fenix" / "categorias.json").is_file()


def test_categoria_vacia_o_ambito_desconocido_no_se_guarda(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "fenix"))
    antes = etiquetas_categoria("estructura")
    assert registrar_categoria("   ", "estructura") == ""
    assert registrar_categoria("rara", "otro") == "rara"
    assert etiquetas_categoria("estructura") == antes
