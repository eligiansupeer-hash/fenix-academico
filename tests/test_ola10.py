"""Regresiones de la ola .10: gate honesto (P1), viñetas (P11) y obras (P6)."""

from fenix_engine.parse import Cita, Punto, Unidad, evaluar_calidad, parsear


def _unidad(titulos: list[str]) -> Unidad:
    unidad = Unidad(numero=1, titulo="Unidad 1", etiqueta="UNIDAD 1", pagina=1)
    unidad.puntos = [
        Punto(f"1.{i}", titulo, 1, titulo) for i, titulo in enumerate(titulos, 1)
    ]
    return unidad


def _cita(titulo: str, cruda: str = "Autora, Nombre (2020). Título.") -> Cita:
    return Cita(
        id="CIT-1",
        fuente_id="F01",
        pagina=1,
        unidad=1,
        punto=None,
        cruda=cruda,
        autores=["Autora, Nombre"],
        titulo=titulo,
        anio=2020,
        paginas=(None, None),
        alcance="GENERAL",
    )


# --- P1: el gate no declara `ok` con defectos estructurales ------------------ #


def test_gate_marca_punto_sin_titulo():
    r = evaluar_calidad([_unidad(["Tema", ""])], [], [], 200, paginas=20)
    assert r["nivel"] == "dudoso"
    assert "punto_titulo_vacio" in r["motivos"]


def test_gate_marca_titulo_con_numeral():
    r = evaluar_calidad([_unidad(["04 DE ABRIL"])], [], [], 200, paginas=20)
    assert r["nivel"] == "dudoso"
    assert "titulo_con_numeral" in r["motivos"]


def test_gate_marca_titulo_mutilado():
    r = evaluar_calidad([_unidad(["El concepto de"])], [], [], 200, paginas=20)
    assert r["nivel"] == "dudoso"
    assert "titulo_mutilado" in r["motivos"]


def test_gate_marca_cita_sin_titulo():
    r = evaluar_calidad(
        [_unidad(["Tema"])], [_cita("", "Gledhill, John. 2000.")], [], 200, paginas=20
    )
    assert r["nivel"] == "dudoso"
    assert "cita_sin_titulo" in r["motivos"]


def test_gate_marca_autor_dentro_del_titulo():
    r = evaluar_calidad(
        [_unidad(["Tema"])],
        [_cita("El barrio como problema. En Clemente, Adriana. Territorios.")],
        [],
        200,
        paginas=20,
    )
    assert r["nivel"] == "dudoso"
    assert "cita_con_autor_en_titulo" in r["motivos"]


def test_gate_marca_obras_fusionadas_sin_marcar_titulos_comunes():
    fusionada = _cita(
        "Metodología",
        "Batthyanyk., K. Cabrera, M. (2011). Metodología. Cap. VII. "
        "Azuero A. (2018). Significatividad del marco.",
    )
    r = evaluar_calidad([_unidad(["Tema"])], [fusionada], [], 200, paginas=20)
    assert r["nivel"] == "dudoso"
    assert "obras_fusionadas" in r["motivos"]


def test_gate_no_marca_una_coma_entre_palabras_comunes():
    r = evaluar_calidad(
        [_unidad(["Tema"])],
        [_cita("Bioética, Genética y Derecho")],
        [],
        200,
        paginas=20,
    )
    assert "cita_con_autor_en_titulo" not in r["motivos"]


# --- P11: una viñeta abre ítem nuevo ---------------------------------------- #


def test_vineta_sin_espacio_abre_punto_nuevo():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "UNIDAD 1. CAMPO\n"
                    "CONTENIDOS:\n"
                    "-Comunicación\n"
                    "comunitaria,\n"
                    "alternativa.\n"
                    "-El proyecto político comunicacional.\n"
                ),
            }
        ],
        "F01",
    )
    titulos = [p["titulo"] for u in r["unidades"] for p in u["puntos"]]
    assert titulos == [
        "Comunicación comunitaria, alternativa",
        "El proyecto político comunicacional",
    ]


def test_continuacion_sin_vineta_sigue_pegada_al_item():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "UNIDAD 1. CAMPO\n"
                    "CONTENIDOS:\n"
                    "-Problematización en torno a la noción de comunidad. Actores Sociales.\n"
                    "Movimientos\n"
                    "Sociales,\n"
                    "grupos.\n"
                    "-La producción comunicacional.\n"
                ),
            }
        ],
        "F01",
    )
    titulos = [p["titulo"] for u in r["unidades"] for p in u["puntos"]]
    assert titulos == [
        "Problematización en torno a la noción de comunidad. Actores Sociales. "
        "Movimientos Sociales, grupos",
        "La producción comunicacional",
    ]


# --- P6: corte de obra dentro de una entrada -------------------------------- #


def test_cita_con_azuero_se_corta_en_dos_obras():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "UNIDAD 1. DATOS\n"
                    "BIBLIOGRAFÍA\n"
                    "3.5. Batthyanyk., K. Cabrera, M. (2011). Metodología. "
                    "Cap. VII. Pág. 67-73. Azuero A. (2018). Significatividad. "
                    "Pp. 112-115.\n"
                ),
            }
        ],
        "F01",
    )
    crudas = [c["cruda"] for c in r["citas"]]
    assert len(crudas) == 2
    assert crudas[0].endswith("Pág. 67-73.")
    assert crudas[1].startswith("Azuero A. (2018).")
    assert "73. Azuero" not in crudas[1]


def test_vineta_en_bibliografia_corta_la_obra_anterior():
    r = parsear(
        [
            {
                "pagina": 1,
                "texto": (
                    "UNIDAD 1. DATOS\n"
                    "BIBLIOGRAFÍA COMPLEMENTARIA\n"
                    "-BADENES Daniel (2014). Historia de los medios. Cap.6 a 11.\n"
                    "-RED INTERUNIVERSITARIA DE COMUNICACIÓN COMUNITARIA, "
                    "ALTERNATIVA Y POPULAR (RICCAP). Relevamiento de medios.\n"
                ),
            }
        ],
        "F01",
    )
    crudas = [c["cruda"] for c in r["citas"]]
    assert len(crudas) == 2
    assert crudas[0].startswith("BADENES Daniel")
    assert crudas[1].startswith("RED INTERUNIVERSITARIA")
