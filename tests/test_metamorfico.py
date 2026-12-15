"""F12: relaciones metamórficas y adversariales con caso positivo/negativo."""

from __future__ import annotations

from fenix_engine.decidir import decidir
from fenix_engine.fidelidad import comparar
from fenix_engine.fusion import fusionar, mapear_decision
from fenix_engine.parse import parsear, verificar_cobertura

BASE = """UNIDAD I: INTRODUCCIÓN
1.1. Concepto de comunidad
La comunidad se define por vínculos.
Bibliografía obligatoria
CARBALLEDA, A. (2002). La intervención en lo social. Paidós.
"""


def _paginas(texto: str, paginas: int = 1) -> list[dict]:
    return [{"pagina": p, "texto": texto} for p in range(1, paginas + 1)]


def _resumen(parsed: dict) -> dict:
    return {
        "unidades": [
            (u["etiqueta"], u["titulo"], [(p["codigo"], p["titulo"]) for p in u["puntos"]])
            for u in parsed["unidades"]
        ],
        "citas": [c["cruda"] for c in parsed["citas"]],
    }


def test_espacios_y_saltos_no_cambian_la_estructura():
    base = parsear(_paginas(BASE))
    alterado = parsear([{"pagina": 1, "texto": "\n\n  " + BASE.replace("\n", "   \n\n") + "\n"}])
    assert _resumen(alterado) == _resumen(base)
    assert verificar_cobertura(_paginas(BASE), base) == []


def test_folios_no_generan_puntos_ni_citas_pero_un_punto_real_si():
    base_sin_bib = "\n".join(BASE.splitlines()[:3])
    base = parsear(_paginas(base_sin_bib))
    con_folio = parsear(
        [{"pagina": 1, "texto": "1\n" + base_sin_bib}, {"pagina": 2, "texto": "2\nTexto final."}]
    )
    assert [u["titulo"] for u in con_folio["unidades"]] == [
        u["titulo"] for u in base["unidades"]
    ]
    assert [p["codigo"] for u in con_folio["unidades"] for p in u["puntos"]] == ["1.1"]
    assert all(
        "1" not in p["titulo"].split()[:1]
        for u in con_folio["unidades"]
        for p in u["puntos"]
    )
    assert con_folio["citas"] == []


def test_encabezado_repetido_se_descarta_y_no_contamina_estructura():
    base_sin_bib = "\n".join(BASE.splitlines()[:3])
    base = parsear(_paginas(base_sin_bib))
    paginas = [
        {
            "pagina": 1,
            "texto": "UNIVERSIDAD NACIONAL DE PRUEBA\n" + base_sin_bib,
        },
        {"pagina": 2, "texto": "UNIVERSIDAD NACIONAL DE PRUEBA\nTexto suelto dos."},
        {"pagina": 3, "texto": "UNIVERSIDAD NACIONAL DE PRUEBA\nTexto suelto tres."},
    ]
    con_encabezado = parsear(paginas)
    assert [u["titulo"] for u in con_encabezado["unidades"]] == [
        u["titulo"] for u in base["unidades"]
    ]
    assert [p["codigo"] for u in con_encabezado["unidades"] for p in u["puntos"]] == [
        "1.1"
    ]
    textos = " ".join(
        str(item.get("texto") or "")
        for item in con_encabezado["descartado"] + con_encabezado["unidades"]
    ).upper()
    assert "UNIVERSIDAD NACIONAL DE PRUEBA" not in textos
    assert con_encabezado["citas"] == []


def test_acuerdo_bajo_marca_dudosa_y_acuerdo_alto_ok():
    texto = "UNIDAD I INTRODUCCION\n1.1 Concepto de comunidad\nTexto de prueba suficiente."
    ok = comparar(
        [{"pagina": 1, "texto": texto}],
        [{"pagina": 1, "texto": texto}],
    )
    assert ok["paginas"][0]["bandera"] == "ok"
    mal = comparar(
        [{"pagina": 1, "texto": texto}],
        [{"pagina": 1, "texto": "OTRA COSA COMPLETAMENTE DISTINTA"}],
    )
    assert mal["paginas"][0]["bandera"] in {"dudosa", "rota"}
    assert mal["paginas"][0]["acuerdo"] < 0.60


def test_cita_ia_sin_respaldo_simbolico_no_se_acepta_como_ok():
    linea = {"indice": 0, "clase": "cita", "texto": "Cita inventada por modelo"}
    decisiones = decidir(
        [linea],
        [],
        [{"indice": 0, "clase": "cita", "score": 0.99, "margen": 0.5}],
        {},
    )
    assert decisiones[0]["origen"] == "revision_humana"
    clase, revision = mapear_decision(decisiones[0])
    assert revision is not None and revision["origen"] == "revision_humana"
    assert clase == "cita"
    # Caso positivo: ambos decodificadores coinciden.
    coincide = decidir(
        [linea],
        [{"indice": 0, "clase": "cita"}],
        [{"indice": 0, "clase": "cita", "score": 0.9, "margen": 0.4}],
        {},
    )
    assert coincide[0]["origen"] == "coincide"


def test_paginas_duplicadas_no_pierden_lineas_en_hibrido():
    paginas = _paginas(BASE)
    duplicadas = paginas + [{"pagina": 2, "texto": BASE}]
    parsed = parsear(duplicadas)
    lineas = [
        {"indice": i, "pagina": p["pagina"], "texto": t}
        for i, (p, t) in enumerate(
            (p, linea)
            for p in duplicadas
            for linea in p["texto"].splitlines()
        )
    ]

    class BosqueAbstiene:
        def votar(self, _features):
            return {}

    resultado = fusionar(lineas, parsed, bosque=BosqueAbstiene())
    assert resultado["perdidas"] == 0
    assert len(resultado["traza"]) == len(lineas)
