from fenix_engine.paths import slug


def test_slug_acentos():
    assert slug("Teoría de la Intervención I") == "teoria-de-la-intervencion-i"


def test_slug_simbolos():
    assert slug("  ¿Qué es esto?  ") == "que-es-esto"


def test_slug_vacio():
    assert slug("###") == "proyecto"
