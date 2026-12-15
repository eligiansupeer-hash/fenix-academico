"""F10: filas de tabla/cronograma a descartado con motivo, sin perder texto."""

from __future__ import annotations

from fenix_engine.fusion import fusionar
from fenix_engine.tablas import detectar_tablas, motivo_fila


def _lineas_cronograma():
    return [
        {"indice": 0, "pagina": 1, "texto": "UNIDAD I: INTRODUCCIÓN"},
        {"indice": 1, "pagina": 1, "texto": "1.1. Concepto"},
        {"indice": 2, "pagina": 2, "texto": "CRONOGRAMA DE ACTIVIDADES"},
        {"indice": 3, "pagina": 2, "texto": "Fecha        Actividad           Unidad"},
        {"indice": 4, "pagina": 2, "texto": "12/03/2026   Clase inaugural    1"},
        {"indice": 5, "pagina": 2, "texto": "19/03/2026   Lectura de textos   1"},
        {"indice": 6, "pagina": 2, "texto": "Profesor Titular: Ana Pérez"},
        {"indice": 7, "pagina": 2, "texto": "Bibliografía obligatoria"},
    ]


def test_detecta_cronograma_filas_y_docentes_sin_mutar():
    lineas = _lineas_cronograma()
    antes = [dict(linea) for linea in lineas]
    filas = detectar_tablas(lineas)
    assert lineas == antes
    motivos = {fila["indice"]: fila["motivo"] for fila in filas}
    assert motivos[2] == "tabla_cronograma"
    assert motivos[3] == "tabla_cronograma"
    assert motivos[4] == "tabla_cronograma"
    assert motivos[5] == "tabla_cronograma"
    assert motivos[6] == "metadato_docente"
    assert 0 not in motivos and 1 not in motivos and 7 not in motivos


def test_motivo_fila_columnas_y_fechas():
    assert motivo_fila("15/04/2026 | Parcial | Aula 3") == "fila_tabla"
    assert motivo_fila("Día    Tema    Horas") is None
    assert motivo_fila("Semana 2: lectura de fuentes") == "tabla_cronograma"
    assert motivo_fila("Texto normal del programa.") is None


def test_hibrido_no_convierte_filas_de_tabla_en_puntos_y_conserva_texto():
    lineas = _lineas_cronograma()
    parsed = {
        "unidades": [
            {
                "numero": 1,
                "etiqueta": "UNIDAD I",
                "titulo": "INTRODUCCIÓN",
                "pagina": 1,
                "cuerpo": "",
                "puntos": [
                    {
                        "codigo": "1.1",
                        "titulo": "Concepto",
                        "pagina": 1,
                        "contenido": "",
                        "subpuntos": [],
                    }
                ],
            }
        ],
        "citas": [],
        "descartado": [],
        "citas_rechazadas": [],
    }

    class BosqueAbstiene:
        def votar(self, _features):
            return {}

    resultado = fusionar(lineas, parsed, bosque=BosqueAbstiene())
    descartado = resultado["estructura"]["descartado"]
    motivos = {item["texto"]: item["motivo"] for item in descartado}
    assert motivos["Profesor Titular: Ana Pérez"] == "metadato_docente"
    fecha = next(motivo for texto, motivo in motivos.items() if "12/03/2026" in texto)
    assert fecha == "tabla_cronograma"
    # Ninguna fila de fecha se convierte en punto.
    puntos = resultado["estructura"]["puntos"]
    assert not any("12/03" in str(punto.get("titulo")) for punto in puntos)
    # El texto completo de todas las líneas sigue presente en la salida.
    assert resultado["perdidas"] == 0
