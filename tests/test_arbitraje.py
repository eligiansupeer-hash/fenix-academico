# ruff: noqa: E501
"""Justificación, arbitraje IA y aprendizaje del validador."""

from __future__ import annotations

import json
from pathlib import Path

from fenix_engine import arbitraje, fiscal


def _cita(texto: str, categoria: str = "obligatoria") -> dict:
    return {"texto": texto, "categoria": categoria, "paginas": ""}


def _nodo(
    identificador: str,
    tipo: str,
    titulo: str,
    hijos: list[dict] | None = None,
    citas: list[dict] | None = None,
) -> dict:
    return {
        "id": identificador,
        "tipo": tipo,
        "titulo": titulo,
        "hijos": hijos or [],
        "citas": citas or [],
    }


def _verdad(nodos: list[dict], metadatos: dict | None = None) -> dict:
    return {
        "esquema": 2,
        "documento": "demo.pdf",
        "proyecto": "demo",
        "metadatos": metadatos or {},
        "observaciones": "",
        "formato": "unidad",
        "nodos": nodos,
        "citas_generales": [],
        "provenance": {"fecha": "2026-01-01T00:00:00+00:00", "autor": "test", "nota": ""},
    }


def _codigos(hallazgos: list[dict], codigo: str) -> list[dict]:
    return [h for h in hallazgos if h.get("codigo") == codigo]


def test_palabra_partida_entre_lineas_no_es_cita_ausente():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[
                    _cita(
                        "11. Rozas Pagaza, Margarita. “Una Perspectiva Teórica- Metodológica "
                        "de la Intervenció n\nen Trabajo Social”"
                    )
                ],
            )
        ]
    )
    paginas = [
        {
            "pagina": 1,
            "texto": (
                "Unidad 1\n11. Rozas Pagaza, Margarita. “Una Perspectiva Teórica- "
                "Metodológica de la Intervención en Trabajo Social”"
            ),
        }
    ]
    assert _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento") == []


def test_titulo_estructural_repetido_en_bordes_no_se_borra_como_membrete():
    verdad = _verdad(
        [_nodo("n1", "unidad", "UNIDAD 5 - ANÁLISIS DE RENTABILIDAD", citas=[_cita("Obra")])]
    )
    paginas = [
        {
            "pagina": 1,
            "texto": "Contenido de la unidad.\nOtra línea.\nUNIDAD 5 - ANÁLISIS DE RENTABILIDAD",
        },
        {
            "pagina": 2,
            "texto": "UNIDAD 5 - ANÁLISIS DE RENTABILIDAD\nResultados del aprendizaje.\nObra.",
        },
    ]
    assert _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento") == []


def test_cita_repetida_en_la_plantilla_es_valida_si_el_documento_la_repite():
    texto = "Homans George. El Grupo Humano. Ed. Eudeba. 1972."
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad 1", citas=[_cita(texto), _cita(texto)])]
    )
    pagina_dos = [{"pagina": 1, "texto": f"{texto}\n{texto}"}]
    assert _codigos(fiscal.revisar(verdad, pagina_dos), "duplicado_exacto") == []
    pagina_una = [{"pagina": 1, "texto": texto}]
    assert len(_codigos(fiscal.revisar(verdad, pagina_una), "duplicado_exacto")) == 1


def test_tipo_nuevo_de_nucleo_respaldado_por_el_documento_no_es_error():
    verdad = _verdad([_nodo("n1", "contenido", "Unidad 1")])
    con_documento = [{"pagina": 1, "texto": "Contenido mínimo de la unidad 1."}]
    assert _codigos(fiscal.revisar(verdad, con_documento), "categoria_invalida") == []
    sin = [{"pagina": 1, "texto": "Unidad 1."}]
    assert len(_codigos(fiscal.revisar(verdad, sin), "categoria_invalida")) == 1


def test_anio_de_bibliografia_no_contradice_el_anio_academico():
    verdad = _verdad([], metadatos={"anio": "2026", "vigencia": "2026"})
    paginas = [
        {"pagina": 1, "texto": "CARRERA: TRABAJO SOCIAL\nAÑO ACADÉMICO: 2026"},
        {
            "pagina": 5,
            "texto": "Necesidades en las Intervenciones Sociales. Edit. Espacio. Año 2010",
        },
    ]
    assert _codigos(fiscal.revisar(verdad, paginas), "metadato_contradictorio") == []


def test_dos_citas_ausentes_en_el_mismo_contenedor_tienen_claves_distintas():
    verdad = _verdad(
        [
            _nodo(
                "n1",
                "unidad",
                "Unidad 1",
                citas=[
                    _cita("Cita inventada Alfa que no existe."),
                    _cita("Cita inventada Beta que tampoco existe."),
                ],
            )
        ]
    )
    paginas = [{"pagina": 1, "texto": "Unidad 1. Bibliografía."}]
    hallazgos = _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento")
    assert len(hallazgos) == 2
    claves = {fiscal.clave_hallazgo(h) for h in hallazgos}
    assert len(claves) == 2


def test_justificar_ubica_linea_y_pregunta_puntual():
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad 1", citas=[_cita("Cita inventada que no existe.")])]
    )
    paginas = [
        {"pagina": 1, "texto": "Unidad 1\nPrimera línea.\nBibliografía obligatoria.\nOtra cita."}
    ]
    hallazgo = _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento")[0]
    just = arbitraje.justificar(hallazgo, verdad, paginas)
    assert just["regla"]
    assert just["evidencia_documento"]["pagina"] == 1
    assert isinstance(just["evidencia_documento"]["linea"], int)
    assert "página 1" in just["pregunta"]
    assert just["veredicto_determinista"] in {"dudoso", "real_probable"}


def test_arbitro_ia_exige_cita_verificada_y_cachea(monkeypatch, tmp_path: Path):
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad 1", citas=[_cita("Cita inventada que no existe.")])]
    )
    paginas = [{"pagina": 1, "texto": "Unidad 1\nBibliografía obligatoria."}]
    hallazgo = _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento")[0]
    llamadas = []

    def fake_chat(mensajes, **kwargs):
        llamadas.append(mensajes)
        return {
            "proveedor": "gemini",
            "modelo": "gemini-2.5-flash",
            "texto": json.dumps(
                {
                    "veredicto": "falso_positivo",
                    "confianza": 0.9,
                    "motivo": "La cita está en el documento.",
                    "cita_documento": "Bibliografía obligatoria",
                }
            ),
        }

    monkeypatch.setattr(arbitraje.proveedores, "chat", fake_chat)
    primero = arbitraje.arbitrar_ia(
        hallazgo, verdad, paginas, cache_dir=tmp_path
    )
    assert primero["veredicto"] == "falso_positivo"
    assert primero["_verificado"] is True
    assert primero["_proveedor"] == "gemini"
    assert list(tmp_path.glob("arbitraje_*.json"))
    segundo = arbitraje.arbitrar_ia(hallazgo, verdad, paginas, cache_dir=tmp_path)
    assert segundo["_cache"] is True
    assert len(llamadas) == 1


def test_arbitro_ia_descarta_falso_positivo_sin_respaldo_textual(monkeypatch, tmp_path: Path):
    verdad = _verdad(
        [_nodo("n1", "unidad", "Unidad 1", citas=[_cita("Cita inventada que no existe.")])]
    )
    paginas = [{"pagina": 1, "texto": "Unidad 1\nBibliografía obligatoria."}]
    hallazgo = _codigos(fiscal.revisar(verdad, paginas), "no_aparece_en_documento")[0]

    def fake_chat(mensajes, **kwargs):
        return {
            "proveedor": "gemini",
            "modelo": "gemini-2.5-flash",
            "texto": json.dumps(
                {
                    "veredicto": "falso_positivo",
                    "confianza": 0.99,
                    "motivo": "Me parece que está.",
                    "cita_documento": "texto inventado que no existe en el documento",
                }
            ),
        }

    monkeypatch.setattr(arbitraje.proveedores, "chat", fake_chat)
    r = arbitraje.arbitrar_ia(hallazgo, verdad, paginas, cache_dir=tmp_path / "c")
    assert r["veredicto"] == "dudoso"
    assert r["_verificado"] is False
    assert "no se verificó" in r["motivo"]


def test_aprender_mide_falsos_positivos_vigentes_y_eliminados(tmp_path: Path):
    verdad = _verdad([_nodo("n1", "inventada", "Un nodo raro")])
    hallazgo = _codigos(fiscal.revisar(verdad), "categoria_invalida")[0]
    clave = fiscal.clave_hallazgo(hallazgo)
    verdad["provenance"]["revision"] = [clave, "regla_vieja|nodo|n1"]
    proyecto = tmp_path / "proyectos" / "demo"
    (proyecto / "verdad").mkdir(parents=True)
    (proyecto / "verdad" / "verdad.json").write_text(
        json.dumps(verdad, ensure_ascii=False), encoding="utf-8"
    )
    politica = arbitraje.aprender_de_revisiones(tmp_path)
    assert politica["resumen"]["marcados_fp_historial"] == 2
    assert politica["resumen"]["fp_vigentes"] == 1
    assert politica["resumen"]["fp_eliminados_por_cambios"] == 1
    assert politica["por_codigo"]["categoria_invalida"]["falsos_positivos_vigentes"] == 1
    assert (tmp_path / "aprendizaje" / "politica_validador.json").is_file()
    assert any("Nunca borra un hallazgo" in x for x in politica["limites"])
