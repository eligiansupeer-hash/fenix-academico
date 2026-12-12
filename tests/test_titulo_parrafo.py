"""El título de un punto es un párrafo completo: no se recorta por caracteres.

Regresión del defecto medido en 02-derecho-civil-I-unlp.pdf, punto 1.2: con
MAX_TITULO = 400 el título quedaba mutilado en "...Proyectos integrales" y el
resto se volcaba a contenido.
"""

from fenix_engine.parse import _recorte_titulo, parsear

CONECTORES_FINALES = {
    "a", "al", "ante", "bajo", "con", "contra", "de", "del", "desde", "donde",
    "durante", "e", "el", "en", "entre", "hacia", "hasta", "la", "las", "los",
    "ni", "o", "para", "por", "que", "segun", "sin", "sobre", "su", "sus",
    "tras", "u", "un", "una", "uno", "y", "como", "cual", "cuales",
}

TEXTO_1_2 = (
    "Las compilaciones, consolidaciones y los códigos. Concepto y diferencias. "
    "El proceso de codificación en el mundo. La Codificación en la República "
    "Argentina: El primer Código Civil.- Su redactor.- Principales fuentes del "
    "mismo- Principales reformas legislativas que tuvo: Ley 11.357-, Ley 17.711- "
    "Ley 23.264- Ley 23.515. El Código Civil y Comercial Argentino. Sus "
    "antecedentes. Proyectos integrales anteriores de modificación al Código "
    "Civil original Método del Código.-"
)

TITULO_NORMAL = (
    "El ejercicio de los derechos. El principio de la buena fe. La teoría del "
    "ejercicio abusivo de los derechos. Abuso del derecho. Su evolución en el "
    "derecho argentino. Criterios objetivos, subjetivos y mixtos. Evolución de "
    "la jurisprudencia. El abuso de la posición dominante. Artículos 10, 11 y "
    "1120 del CCyCN"
)


def _p(texto: str) -> dict:
    return parsear([{"pagina": 1, "texto": texto}], "F01")


def test_punto_1_2_conserva_el_parrafo_completo():
    r = _p(f"BOLILLA I.\n1.- Otro tema.\n2.- {TEXTO_1_2}\n")
    punto = r["unidades"][0]["puntos"][1]
    assert punto["codigo"] == "1.2"
    assert punto["titulo"] == TEXTO_1_2.rstrip(" .-")
    assert punto["titulo"].endswith("Método del Código")
    assert punto["titulo_largo"] is False
    assert len(punto["titulo"]) == 467


def test_texto_patologico_corta_en_el_ultimo_punto_seguido():
    partes = []
    i = 0
    while len(" ".join(partes)) < 2500:
        partes.append(f"Concepto numero {i} de la materia.")
        i += 1
    texto = " ".join(partes)
    assert len(texto) > 2500

    r = _p(f"UNIDAD 1. DATOS\nCONTENIDOS\n1.1. {texto}\n1.2. Otro.\n")
    punto = r["unidades"][0]["puntos"][0]
    titulo = punto["titulo"]

    assert punto["titulo_largo"] is True
    assert len(titulo) <= 2000
    # Cortó exactamente en un punto seguido: el carácter siguiente es ".".
    assert texto[len(titulo)] == "."
    # El título es un prefijo íntegro del original: ninguna palabra partida.
    assert texto.startswith(titulo)
    assert titulo.split()[-1] not in CONECTORES_FINALES
    # El resto no se pierde: va a contenido.
    assert punto["contenido"]
    assert texto[len(titulo):].lstrip(" .-").rstrip(" .-") == punto["contenido"]


def test_titulo_normal_menor_a_400_no_cambia():
    r = _p(f"UNIDAD 1. DATOS\nCONTENIDOS\n1.1. {TITULO_NORMAL}\n1.2. Otro.\n")
    punto = r["unidades"][0]["puntos"][0]
    assert len(TITULO_NORMAL) < 400
    assert punto["titulo"] == TITULO_NORMAL
    assert punto["titulo_largo"] is False
    # El tope de seguridad no toca nada por debajo del límite.
    assert _recorte_titulo(TITULO_NORMAL, 400) == (TITULO_NORMAL, "")
