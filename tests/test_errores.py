"""Memoria append-only de errores y ranking de revisión."""


from fenix_engine.errores import cargar_errores, registrar_error, sugerir_revision


def test_errores_append_only_no_toca_verdad(tmp_path):
    proyecto = tmp_path / "proyectos" / "demo"
    verdad = proyecto / "verdad" / "verdad.json"
    verdad.parent.mkdir(parents=True)
    verdad.write_text('{"esquema": 2}', encoding="utf-8")
    antes = verdad.read_bytes()
    primero = registrar_error(
        {
            "proyecto": "demo",
            "documento": "demo.pdf",
            "item_id": "cita-3",
            "tipo": "cita",
            "campo": "correcto",
            "valor_anterior": "texto viejo",
            "valor_nuevo": "texto nuevo",
            "origen": "humano",
            "parser_version": "x",
            "nota": "revisión humana",
        },
        home=tmp_path,
    )
    segundo = registrar_error(
        {"proyecto": "demo", "tipo": "unidad", "campo": "titulo"},
        home=tmp_path,
    )
    assert primero["proyecto"] == "demo"
    assert segundo["valor_anterior"] is None
    assert verdad.read_bytes() == antes
    filas = cargar_errores(tmp_path)
    assert len(filas) == 2
    assert filas[0]["valor_nuevo"] == "texto nuevo"
    ruta = tmp_path / "aprendizaje" / "errores.jsonl"
    assert len(ruta.read_text(encoding="utf-8").splitlines()) == 2


def test_ranking_prioriza_version_anterior_fidelidad_rota_y_diferencias(tmp_path):
    def proyecto(
        nombre: str,
        verdad: dict,
        fidelidad: dict | None = None,
        parsed: dict | None = None,
    ):
        ruta = tmp_path / "proyectos" / nombre
        (ruta / "verdad").mkdir(parents=True)
        (ruta / "work").mkdir(parents=True)
        import json

        (ruta / "verdad" / "verdad.json").write_text(
            json.dumps(verdad, ensure_ascii=False), encoding="utf-8"
        )
        if fidelidad is not None:
            (ruta / "work" / "fidelidad.json").write_text(
                json.dumps(fidelidad), encoding="utf-8"
            )
        if parsed is not None:
            (ruta / "work" / "parsed.json").write_text(
                json.dumps(parsed), encoding="utf-8"
            )
        return ruta

    proyecto(
        "ok",
        {
            "esquema": 2,
            "plantilla_version": 3,
            "nodos": [{"tipo": "unidad", "titulo": "U1", "hijos": [], "citas": []}],
            "citas_generales": [],
        },
        {"documentos": {"ok": 1, "dudosa": 0, "rota": 0}},
        {"unidades": [{"numero": 1, "titulo": "U1", "puntos": []}], "citas": []},
    )
    proyecto(
        "viejo-roto",
        {"esquema": 2, "nodos": [{"tipo": "unidad", "titulo": "U1", "hijos": [], "citas": []}]},
        {"documentos": {"ok": 0, "dudosa": 0, "rota": 1}},
        {"unidades": [], "citas": []},
    )
    ranking = sugerir_revision(tmp_path)
    assert ranking[0]["proyecto"] == "viejo-roto"
    assert "plantilla_version_anterior" in ranking[0]["motivos"]
    assert "fidelidad_rota" in ranking[0]["motivos"]
    assert ranking[1]["proyecto"] == "ok"
