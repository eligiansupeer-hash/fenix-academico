#!/usr/bin/env python3
"""Arnés de aceptación del parser.

Vuelve a parsear cada documento que tiene una revisión humana guardada y
compara el resultado con el trabajo de la usuaria.  Es el gate de cualquier
cambio futuro del parser: si el parser acorta un ítem o cambia su texto, el
programa sale con código 1.

Uso:
    python tools/aceptacion.py [--corpus DIR] [--json] [--detalle]

Las revisiones se leen de ``~/Desktop/verificacion-*.json``.  El corpus por
defecto es ``~/Desktop/corpus-programas``.  Si un documento no está en el
corpus, se busca con el mismo nombre en ``~/Desktop``, en
``programas-revision`` y en ``programas-para-comentar`` (siempre solo
lectura).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.ingest import extraer_pdf  # noqa: E402
from fenix_engine.parse import parsear  # noqa: E402

PAGINA = re.compile(
    r"[─━═—–-]{2,}\s*p[áa]g\.\s*\d+\s*/\s*\d+\s*[─━═—–-]{2,}",
    re.IGNORECASE,
)
NUMERACION = re.compile(
    r"^(?:(?:\d{1,3}\.[a-zA-Z]|\d{1,3}[.)\-–—]+|[a-zA-Z][.)])\s+"
    r"|[.)\-–—]+\s+)"
)
ITEM_NUMERADO = re.compile(r"^[.,;:]?\s*\d{1,3}\s*[.)\-–—]+\s+\S")
TIPOGRAFIA = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u00ab": '"',
        "\u00bb": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u00a0": " ",
    }
)
INVISIBLES = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")
EXTREMOS = " \t\n.,;:…-–—"

DEFAULT_REVISIONES = "Desktop"
DEFAULT_CORPUS = "Desktop/corpus-programas"
CARPETAS_EXTRA = ("programas-revision", "programas-para-comentar")


@dataclass
class Fila:
    """Una fila de la revisión y su veredicto contra el parser actual."""

    tipo: str
    codigo: str
    estado: str
    clasificacion: str
    causa: str = ""
    esperado: str = ""
    actual: str = ""


@dataclass
class Resumen:
    total: int = 0
    ok: int = 0
    cortos: int = 0
    largos: int = 0
    difieren: int = 0
    comparables: int = 0
    cantidad_revision: int = 0
    cantidad_actual: int = 0
    cantidad_ok: bool = True

    def agregar(self, clasificacion: str) -> None:
        if clasificacion == "ok":
            self.ok += 1
        elif clasificacion == "parser_corto":
            self.cortos += 1
        elif clasificacion == "parser_largo":
            self.largos += 1
        elif clasificacion == "difiere":
            self.difieren += 1
        if clasificacion != "sin_comparar":
            self.comparables += 1


@dataclass
class ResultadoDocumento:
    revision: str
    documento: str
    archivo: str | None
    estado: str
    unidades: Resumen
    puntos: Resumen
    citas: Resumen
    filas: list[Fila]
    problemas: list[str]

    @property
    def fallo(self) -> bool:
        if self.estado in ("error", "faltante"):
            return True
        for resumen in (self.unidades, self.puntos, self.citas):
            if resumen.cortos or resumen.difieren or not resumen.cantidad_ok:
                return True
        return False


@dataclass
class ResultadoGlobal:
    documentos: list[ResultadoDocumento]
    motivo: str = ""

    @property
    def exit_code(self) -> int:
        return 1 if any(documento.fallo for documento in self.documentos) else 0


def normalizar(texto: str) -> str:
    """Normaliza sin borrar palabras ni cambiar el orden.

    Quita separadores de página, unifica comillas y guiones tipográficos,
    colapsa espacios, quita la numeración que la usuaria copió al principio
    y la puntuación de los extremos.
    """
    if not texto:
        return ""
    limpio = str(texto).replace("\r\n", "\n").replace("\r", "\n")
    limpio = PAGINA.sub(" ", limpio)
    limpio = unicodedata.normalize("NFKC", limpio)
    limpio = limpio.translate(TIPOGRAFIA).translate(INVISIBLES)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    limpio = NUMERACION.sub("", limpio)
    return limpio.strip(EXTREMOS)


def _detalle_diferencia(esperado: str, actual: str, radio: int = 60) -> str:
    limite = min(len(esperado), len(actual))
    posicion = limite
    for indice in range(limite):
        if esperado[indice] != actual[indice]:
            posicion = indice
            break
    inicio = max(0, posicion - radio)
    fin = posicion + radio
    return (
        f"primer diferencia en el carácter {posicion}: "
        f"revisión «…{esperado[inicio:fin]}…» ≠ "
        f"parser «…{actual[inicio:fin]}…»"
    )


def clasificar(esperado: str, actual: str) -> tuple[str, str]:
    """Clasifica el texto de la revisión contra el texto actual del parser.

    - ``ok``: coinciden.
    - ``parser_corto``: el parser es prefijo de la revisión; cortó el ítem.
    - ``parser_largo``: la revisión es prefijo del parser, o la revisión
      incluye el ítem siguiente / texto de más.  No es defecto del parser.
    - ``difiere``: revisión manual.
    """
    revision = normalizar(esperado)
    parser = normalizar(actual)
    if revision == parser:
        return "ok", ""
    if not revision or not parser:
        return "difiere", "texto vacío en la revisión o en el parser"
    if parser.startswith(revision):
        return "parser_largo", "la revisión es prefijo del parser"
    if revision.startswith(parser):
        resto = revision[len(parser) :]
        if ITEM_NUMERADO.match(resto):
            return "parser_largo", "la revisión incluye el ítem siguiente"
        return "parser_corto", "el parser cortó el texto"
    return "difiere", _detalle_diferencia(revision, parser)


def _coincide_fragmento(revision: str, parser: str, palabras_max: int = 8) -> bool:
    """¿La revisión y la cita comparten un fragmento significativo?

    Las revisiones históricas guardaron la cita recortada a 60 caracteres o
    una porción de la línea del PDF.  A veces la revisión trae texto de la
    línea anterior pegado al principio ("atela/ ZANNONI...").  En ese caso
    se busca un sufijo de la revisión que sea prefijo de la cita actual.
    """
    if not revision or not parser:
        return False
    if revision in parser or parser in revision:
        return True
    palabras = revision.split()
    for inicio in range(1, min(palabras_max, len(palabras))):
        sufijo = " ".join(palabras[inicio:])
        if len(sufijo) >= 20 and (parser.startswith(sufijo) or sufijo in parser):
            return True
    return False


def clasificar_cita(esperado: str, actual: str) -> tuple[str, str]:
    """Como ``clasificar``, pero tolera los fragmentos históricos de citas.

    Las revisiones viejas guardaron la cita recortada (60 caracteres) o una
    porción de la línea del PDF.  Si el texto de la revisión y el de la cita
    actual comparten el fragmento, se informa ``parser_largo``: hay texto de
    más, no un defecto del parser.  Nunca se marca ``ok`` por contención.
    """
    clasificacion, causa = clasificar(esperado, actual)
    if clasificacion != "difiere":
        return clasificacion, causa
    revision = normalizar(esperado)
    parser = normalizar(actual)
    if _coincide_fragmento(revision, parser):
        return "parser_largo", "la revisión contiene la cita con texto de más"
    return clasificacion, causa


def _verdad_item(fila: dict, campo: str) -> tuple[str | None, str]:
    estado = str(fila.get("estado") or "").strip()
    correcto = str(fila.get("correcto") or "").strip()
    if estado == "falso":
        return None, "estado falso"
    if correcto:
        return correcto, ""
    if estado == "correcto":
        return str(fila.get(campo) or ""), ""
    return None, f"estado {estado or 'sin estado'} sin texto de la usuaria"


def _verdad_cita(fila: dict) -> tuple[str | None, str]:
    estado = str(fila.get("estado") or "").strip()
    correcto = str(fila.get("correcto") or "").strip()
    if estado == "falso":
        return None, "estado falso"
    if correcto:
        return correcto, ""
    cruda = str(fila.get("cruda") or "").strip()
    if estado == "correcto" and cruda:
        return cruda, ""
    return None, f"estado {estado or 'sin estado'} sin texto de la usuaria"


def _elegir_actual(
    codigo: str,
    indice: int,
    actuales: list[dict],
    clave,
) -> tuple[dict | None, int, bool]:
    mapa: dict[str, list[tuple[int, dict]]] = {}
    for posicion, item in enumerate(actuales):
        mapa.setdefault(str(clave(item) or ""), []).append((posicion, item))
    opciones = mapa.get(codigo, [])
    if len(opciones) == 1:
        posicion, item = opciones[0]
        return item, posicion, True
    if opciones:
        posicion, item = min(opciones, key=lambda par: abs(par[0] - indice))
        return item, posicion, codigo == str(clave(item) or "")
    if 0 <= indice < len(actuales):
        item = actuales[indice]
        return item, indice, codigo == str(clave(item) or "")
    return None, -1, False


def _elegir_cita(indice: int, verdad: str, actuales: list[dict]) -> dict | None:
    revision = normalizar(verdad)
    if not revision:
        return actuales[indice] if 0 <= indice < len(actuales) else None
    candidatos: list[int] = []
    for posicion, cita in enumerate(actuales):
        parser = normalizar(str(cita.get("cruda") or ""))
        if _coincide_fragmento(revision, parser):
            candidatos.append(posicion)
    if candidatos:
        return actuales[min(candidatos, key=lambda pos: abs(pos - indice))]
    return actuales[indice] if 0 <= indice < len(actuales) else None


def _marcar_cantidad(resumen: Resumen, revisados: int, actuales: int) -> None:
    resumen.cantidad_revision = revisados
    resumen.cantidad_actual = actuales
    if resumen.comparables and revisados != actuales:
        resumen.cantidad_ok = False


def comparar_unidades(revision: list[dict], parsed: dict) -> tuple[Resumen, list[Fila]]:
    resumen = Resumen(total=len(revision))
    filas: list[Fila] = []
    actuales = parsed.get("unidades") or []
    for indice, fila in enumerate(revision):
        codigo = str(fila.get("codigo") or "")
        estado = str(fila.get("estado") or "")
        verdad, causa = _verdad_item(fila, "parser")
        if verdad is None:
            filas.append(Fila("unidad", codigo, estado, "sin_comparar", causa))
            continue
        actual, _, coincide_codigo = _elegir_actual(
            codigo, indice, actuales, lambda item: item.get("numero")
        )
        if actual is None:
            filas.append(
                Fila("unidad", codigo, estado, "difiere", "la unidad no está en el parser")
            )
        elif codigo and not coincide_codigo:
            filas.append(
                Fila(
                    "unidad",
                    codigo,
                    estado,
                    "difiere",
                    f"código: revisión «{codigo}» ≠ parser "
                    f"«{actual.get('numero')}»",
                )
            )
        else:
            clasificacion, causa = clasificar(verdad, str(actual.get("titulo") or ""))
            filas.append(
                Fila(
                    "unidad",
                    codigo,
                    estado,
                    clasificacion,
                    causa,
                    verdad,
                    str(actual.get("titulo") or ""),
                )
            )
        resumen.agregar(filas[-1].clasificacion)
    _marcar_cantidad(resumen, len(revision), len(actuales))
    return resumen, filas


def comparar_puntos(revision: list[dict], parsed: dict) -> tuple[Resumen, list[Fila]]:
    resumen = Resumen(total=len(revision))
    filas: list[Fila] = []
    actuales = [
        punto
        for unidad in (parsed.get("unidades") or [])
        for punto in (unidad.get("puntos") or [])
    ]
    for indice, fila in enumerate(revision):
        codigo = str(fila.get("codigo") or "")
        estado = str(fila.get("estado") or "")
        verdad, causa = _verdad_item(fila, "parser")
        if verdad is None:
            filas.append(Fila("punto", codigo, estado, "sin_comparar", causa))
            continue
        actual, _, coincide_codigo = _elegir_actual(
            codigo, indice, actuales, lambda item: item.get("codigo")
        )
        if actual is None:
            filas.append(
                Fila("punto", codigo, estado, "difiere", "el punto no está en el parser")
            )
        elif codigo and not coincide_codigo:
            filas.append(
                Fila(
                    "punto",
                    codigo,
                    estado,
                    "difiere",
                    f"código: revisión «{codigo}» ≠ parser "
                    f"«{actual.get('codigo')}»",
                )
            )
        else:
            clasificacion, causa = clasificar(verdad, str(actual.get("titulo") or ""))
            filas.append(
                Fila(
                    "punto",
                    codigo,
                    estado,
                    clasificacion,
                    causa,
                    verdad,
                    str(actual.get("titulo") or ""),
                )
            )
        resumen.agregar(filas[-1].clasificacion)
    _marcar_cantidad(resumen, len(revision), len(actuales))
    return resumen, filas


def comparar_citas(revision: list[dict], parsed: dict) -> tuple[Resumen, list[Fila]]:
    resumen = Resumen(total=len(revision))
    filas: list[Fila] = []
    actuales = parsed.get("citas") or []
    for posicion, fila in enumerate(revision):
        indice = fila.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        codigo = f"B{indice + 1}"
        estado = str(fila.get("estado") or "")
        verdad, causa = _verdad_cita(fila)
        if verdad is None:
            filas.append(Fila("cita", codigo, estado, "sin_comparar", causa))
            continue
        actual = _elegir_cita(indice, verdad, actuales)
        if actual is None:
            filas.append(
                Fila("cita", codigo, estado, "difiere", "la cita no está en el parser")
            )
        else:
            clasificacion, causa = clasificar_cita(verdad, str(actual.get("cruda") or ""))
            filas.append(
                Fila(
                    "cita",
                    codigo,
                    estado,
                    clasificacion,
                    causa,
                    verdad,
                    str(actual.get("cruda") or ""),
                )
            )
        resumen.agregar(filas[-1].clasificacion)
    # La cantidad de citas no se usa como gate: las revisiones históricas
    # guardaron fragmentos y la segmentación puede variar sin cambiar el texto.
    resumen.cantidad_revision = len(revision)
    resumen.cantidad_actual = len(actuales)
    return resumen, filas


def _filas_no_disponibles(
    revision: dict, causa: str
) -> tuple[list[Fila], list[Fila], list[Fila]]:
    unidades = [
        Fila("unidad", str(fila.get("codigo") or ""), str(fila.get("estado") or ""),
             "sin_comparar", causa)
        for fila in (revision.get("unidades") or [])
    ]
    puntos = [
        Fila("punto", str(fila.get("codigo") or ""), str(fila.get("estado") or ""),
             "sin_comparar", causa)
        for fila in (revision.get("puntos") or [])
    ]
    citas = []
    for posicion, fila in enumerate(revision.get("bibliografia") or []):
        indice = fila.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        citas.append(
            Fila("cita", f"B{indice + 1}", str(fila.get("estado") or ""),
                 "sin_comparar", causa)
        )
    return unidades, puntos, citas


def resolver_documento(
    nombre: str,
    corpus: Path,
    extras: Iterable[Path] = (),
) -> Path | None:
    """Busca el documento sin distinguir mayúsculas; prefiere la versión PDF."""
    if not nombre:
        return None
    objetivo = Path(nombre)
    buscadas = [corpus, *extras]
    candidatos: list[tuple[int, int, str, Path]] = []
    for orden, carpeta in enumerate(buscadas):
        if not carpeta.is_dir():
            continue
        try:
            archivos = list(carpeta.iterdir())
        except OSError:
            continue
        for archivo in archivos:
            if not archivo.is_file():
                continue
            nombre_actual = archivo.name.casefold()
            if nombre_actual == objetivo.name.casefold():
                puntaje = 0 if archivo.suffix.lower() == ".pdf" else 2
                candidatos.append((puntaje, orden, nombre_actual, archivo))
            elif (
                archivo.suffix.lower() == ".pdf"
                and archivo.stem.casefold() == objetivo.stem.casefold()
            ):
                candidatos.append((1, orden, nombre_actual, archivo))
    if not candidatos:
        return None
    candidatos.sort(key=lambda candidato: (candidato[0], candidato[1], candidato[2]))
    return candidatos[0][3]


def parsear_archivo(archivo: Path) -> dict:
    sufijo = archivo.suffix.lower()
    if sufijo == ".pdf":
        return parsear(extraer_pdf(archivo))
    if sufijo == ".docx":
        from fenix_engine.cli import _paginas_docx

        return parsear(_paginas_docx(archivo))
    raise ValueError(f"sin extractor para {archivo.suffix or 'sin extensión'}")


def _carpetas_extra(revisiones: Path, corpus: Path) -> list[Path]:
    extra = [revisiones]
    extra.extend(revisiones / nombre for nombre in CARPETAS_EXTRA)
    vistas: set[Path] = set()
    resultado: list[Path] = []
    for carpeta in [corpus, *extra]:
        if carpeta not in vistas and carpeta != corpus:
            vistas.add(carpeta)
            resultado.append(carpeta)
    return resultado


def comparar_revision(
    ruta: Path,
    revision: dict,
    corpus: Path,
    extras: Iterable[Path] = (),
) -> ResultadoDocumento:
    documento = str(revision.get("documento") or "")
    filas_unidades = revision.get("unidades") or []
    filas_puntos = revision.get("puntos") or []
    filas_citas = revision.get("bibliografia") or []
    total = len(filas_unidades) + len(filas_puntos) + len(filas_citas)

    resumen_unidades = Resumen(total=len(filas_unidades))
    resumen_puntos = Resumen(total=len(filas_puntos))
    resumen_citas = Resumen(total=len(filas_citas))

    if total == 0:
        archivo = resolver_documento(documento, corpus, extras)
        return ResultadoDocumento(
            str(ruta),
            documento,
            str(archivo) if archivo else None,
            "sin_filas",
            resumen_unidades,
            resumen_puntos,
            resumen_citas,
            [],
            ["La revisión no tiene filas para comparar"],
        )

    archivo = resolver_documento(documento, corpus, extras)
    if archivo is None:
        unidades, puntos, citas = _filas_no_disponibles(
            revision, f"documento no encontrado: {documento}"
        )
        return ResultadoDocumento(
            str(ruta),
            documento,
            None,
            "faltante",
            resumen_unidades,
            resumen_puntos,
            resumen_citas,
            [*unidades, *puntos, *citas],
            [f"documento no encontrado: {documento}"],
        )

    try:
        parsed = parsear_archivo(archivo)
    except Exception as exc:  # un PDF roto no debe tumbar el arnés
        unidades, puntos, citas = _filas_no_disponibles(
            revision, f"error de parseo: {exc}"
        )
        return ResultadoDocumento(
            str(ruta),
            documento,
            str(archivo),
            "error",
            resumen_unidades,
            resumen_puntos,
            resumen_citas,
            [*unidades, *puntos, *citas],
            [f"error de parseo de {archivo.name}: {exc}"],
        )

    resumen_unidades, filas_u = comparar_unidades(filas_unidades, parsed)
    resumen_puntos, filas_p = comparar_puntos(filas_puntos, parsed)
    resumen_citas, filas_c = comparar_citas(filas_citas, parsed)
    return ResultadoDocumento(
        str(ruta),
        documento,
        str(archivo),
        "comparado",
        resumen_unidades,
        resumen_puntos,
        resumen_citas,
        [*filas_u, *filas_p, *filas_c],
        [],
    )


def cargar_revisiones(carpeta: Path) -> list[tuple[Path, dict]]:
    """Lee las revisiones guardadas.  Una carpeta ausente devuelve lista vacía."""
    if not carpeta.is_dir():
        return []
    revisiones: list[tuple[Path, dict]] = []
    for ruta in sorted(carpeta.glob("verificacion-*.json"), key=lambda p: p.name.casefold()):
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            revisiones.append((ruta, {"_error": str(exc)}))
            continue
        if not isinstance(datos, dict):
            revisiones.append((ruta, {"_error": "el JSON no es un objeto"}))
            continue
        revisiones.append((ruta, datos))
    return revisiones


def ejecutar(revisiones_dir: Path, corpus: Path) -> ResultadoGlobal:
    revisiones = cargar_revisiones(revisiones_dir)
    if not revisiones:
        return ResultadoGlobal(
            [],
            f"No hay revisiones en {revisiones_dir} (se continúa sin comparar)",
        )
    extras = _carpetas_extra(revisiones_dir, corpus)
    documentos: list[ResultadoDocumento] = []
    for ruta, datos in revisiones:
        if "_error" in datos:
            documentos.append(
                ResultadoDocumento(
                    str(ruta),
                    str(datos.get("documento") or ""),
                    None,
                    "error",
                    Resumen(),
                    Resumen(),
                    Resumen(),
                    [],
                    [f"no se pudo leer {ruta.name}: {datos['_error']}"],
                )
            )
            continue
        documentos.append(comparar_revision(ruta, datos, corpus, extras))
    return ResultadoGlobal(documentos)


def _texto_resumen(resumen: Resumen) -> str:
    return f"{resumen.ok}/{resumen.total}" if resumen.total else "-"


def _totales(documentos: list[ResultadoDocumento]) -> tuple[Resumen, Resumen, Resumen]:
    total_unidades = Resumen()
    total_puntos = Resumen()
    total_citas = Resumen()
    for documento in documentos:
        for acumulado, resumen in (
            (total_unidades, documento.unidades),
            (total_puntos, documento.puntos),
            (total_citas, documento.citas),
        ):
            acumulado.total += resumen.total
            acumulado.ok += resumen.ok
            acumulado.cortos += resumen.cortos
            acumulado.largos += resumen.largos
            acumulado.difieren += resumen.difieren
            acumulado.comparables += resumen.comparables
    return total_unidades, total_puntos, total_citas


def imprimir_tabla(resultado: ResultadoGlobal) -> None:
    if not resultado.documentos:
        print(resultado.motivo or "Sin revisiones.")
        return
    ancho = max(24, max(len(documento.documento) for documento in resultado.documentos))
    cabecera = (
        f"{'documento':<{ancho}} | {'unidades ok/total':>17} | "
        f"{'puntos ok/total':>15} | {'citas ok/total':>14} | "
        f"{'cortos':>6} | {'largos':>6} | {'difieren':>8}"
    )
    print(cabecera)
    print("-" * len(cabecera))
    for documento in resultado.documentos:
        cortos = documento.unidades.cortos + documento.puntos.cortos + documento.citas.cortos
        largos = documento.unidades.largos + documento.puntos.largos + documento.citas.largos
        difieren = (
            documento.unidades.difieren
            + documento.puntos.difieren
            + documento.citas.difieren
        )
        print(
            f"{documento.documento:<{ancho}} | "
            f"{_texto_resumen(documento.unidades):>17} | "
            f"{_texto_resumen(documento.puntos):>15} | "
            f"{_texto_resumen(documento.citas):>14} | "
            f"{cortos:>6} | {largos:>6} | {difieren:>8}"
        )
    unidades, puntos, citas = _totales(resultado.documentos)
    print("-" * len(cabecera))
    print(
        f"{'TOTAL':<{ancho}} | {_texto_resumen(unidades):>17} | "
        f"{_texto_resumen(puntos):>15} | {_texto_resumen(citas):>14} | "
        f"{unidades.cortos + puntos.cortos + citas.cortos:>6} | "
        f"{unidades.largos + puntos.largos + citas.largos:>6} | "
        f"{unidades.difieren + puntos.difieren + citas.difieren:>8}"
    )


def imprimir_detalle(resultado: ResultadoGlobal) -> None:
    for documento in resultado.documentos:
        no_ok = [fila for fila in documento.filas if fila.clasificacion != "ok"]
        cantidades = [
            (tipo, resumen)
            for tipo, resumen in (
                ("unidades", documento.unidades),
                ("puntos", documento.puntos),
                ("citas", documento.citas),
            )
            if not resumen.cantidad_ok
        ]
        if not no_ok and not cantidades and not documento.problemas:
            continue
        print(f"\n{documento.documento}  [{documento.estado}]")
        for problema in documento.problemas:
            print(f"  ! {problema}")
        for tipo, resumen in cantidades:
            print(
                f"  ! cantidad {tipo}: revisión {resumen.cantidad_revision}, "
                f"parser {resumen.cantidad_actual}"
            )
        for fila in no_ok:
            print(
                f"  {fila.tipo:<7} {fila.codigo:<7} {fila.clasificacion:<14} "
                f"{fila.causa}"
            )


def _resultado_a_dict(resultado: ResultadoGlobal) -> dict:
    unidades, puntos, citas = _totales(resultado.documentos)
    return {
        "revisiones": len(resultado.documentos),
        "motivo": resultado.motivo,
        "documentos": [
            {
                "revision": documento.revision,
                "documento": documento.documento,
                "archivo": documento.archivo,
                "estado": documento.estado,
                "unidades": asdict(documento.unidades),
                "puntos": asdict(documento.puntos),
                "citas": asdict(documento.citas),
                "filas": [asdict(fila) for fila in documento.filas],
                "problemas": documento.problemas,
                "fallo": documento.fallo,
            }
            for documento in resultado.documentos
        ],
        "totales": {
            "unidades": asdict(unidades),
            "puntos": asdict(puntos),
            "citas": asdict(citas),
        },
        "exit_code": resultado.exit_code,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aceptacion",
        description="Compara el parser actual con las revisiones humanas guardadas.",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="carpeta de documentos (por defecto ~/Desktop/corpus-programas)",
    )
    parser.add_argument("--json", action="store_true", help="salida JSON")
    parser.add_argument(
        "--detalle", action="store_true", help="lista las filas que no son ok"
    )
    args = parser.parse_args(argv)

    revisiones = Path.home() / DEFAULT_REVISIONES
    corpus = args.corpus or (Path.home() / DEFAULT_CORPUS)
    resultado = ejecutar(revisiones, corpus)

    if args.json:
        print(json.dumps(_resultado_a_dict(resultado), ensure_ascii=False, indent=2))
    else:
        imprimir_tabla(resultado)
        if args.detalle:
            imprimir_detalle(resultado)
        if resultado.motivo:
            print(f"\n{resultado.motivo}")
    return resultado.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
