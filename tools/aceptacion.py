#!/usr/bin/env python3
"""Arnés de regresión y aceptación del parser.

Hay dos modos explícitos y separados:

``--regresion`` (por defecto)
    Vuelve a parsear cada documento y compara el resultado con el parseo
    guardado (campo ``parser``/``cruda``) de las filas marcadas como
    ``correcto``.  Sirve para detectar que un cambio del parser rompió algo.
    Las filas se clasifican además como ``verdad_humana`` (hay texto en
    ``correcto``) o ``snapshot`` (no lo hay), y el informe muestra esa
    cobertura real.  Es un test de regresión, **no** de corrección.

``--aceptacion``
    Solo las filas con ``correcto`` no vacío son verdad.  Las demás son
    ``sin_verdad`` y no se comparan ni cuentan como aprobadas.  El verde de
    este modo sí es una afirmación sobre la calidad del parser, limitada a
    la muestra humana disponible.

Uso:
    python tools/aceptacion.py [--regresion|--aceptacion] [--corpus DIR]
                               [--json] [--detalle]

Las revisiones se leen de ``~/Desktop/verificacion-*.json`` y, si existen,
de sus ``.pasada1`` (primera pasada con las correcciones escritas).  El
corpus por defecto es ``~/Desktop/corpus-programas``.  Si un documento no
está en el corpus, se busca con el mismo nombre en ``~/Desktop``, en
``programas-revision`` y en ``programas-para-comentar`` (siempre solo
lectura).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.ingest import extraer_pdf  # noqa: E402
from fenix_engine.parse import parsear  # noqa: E402
from fenix_engine.paths import raiz  # noqa: E402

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


def _carpeta_local(nombre_env: str, candidato_fenix: str, legado: str) -> Path:
    """Datos locales del arnés: entorno explícito, ``FENIX_HOME`` o escritorio.

    ``FENIX_HOME`` se usa solo si la carpeta existe; si no, se mantiene la
    ubicación histórica de la netbook (``~/Desktop``) para no romper el uso
    local. En un servidor conviene pasar ``--corpus``/``--revisiones`` o las
    variables ``FENIX_CORPUS``/``FENIX_REVISIONES``.
    """
    valor = os.environ.get(nombre_env)
    if valor:
        return Path(valor).expanduser()
    candidato = raiz() / candidato_fenix
    if candidato.is_dir():
        return candidato
    return Path.home() / legado

MODO_REGRESION = "regresion"
MODO_ACEPTACION = "aceptacion"

VERDAD_HUMANA = "verdad_humana"
SNAPSHOT = "snapshot"
DESCONOCIDA = "desconocida"
SIN_VERDAD = "sin_verdad"

CLASES_OK = ("ok", "ok_prefijo", "ok_ausente", "parser_largo")
CLASES_FALLO = ("parser_corto", "difiere", "presente_dentro_de")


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
    verdad: str = SIN_VERDAD
    negativa: bool = False


@dataclass
class Resumen:
    total: int = 0
    ok: int = 0
    prefijos: int = 0
    ausentes: int = 0
    cortos: int = 0
    largos: int = 0
    difieren: int = 0
    dentro: int = 0
    comparables: int = 0
    sin_comparar: int = 0
    verdad_humana: int = 0
    humanas_ok: int = 0
    snapshots: int = 0
    desconocidas: int = 0
    sin_verdad: int = 0
    cantidad_revision: int = 0
    cantidad_actual: int = 0
    cantidad_ok: bool = True

    def agregar(self, clasificacion: str, verdad: str = SIN_VERDAD) -> None:
        if verdad == VERDAD_HUMANA:
            self.verdad_humana += 1
            if clasificacion in CLASES_OK:
                self.humanas_ok += 1
        elif verdad == SNAPSHOT:
            self.snapshots += 1
        elif verdad == DESCONOCIDA:
            self.desconocidas += 1
        else:
            self.sin_verdad += 1
        if clasificacion == "ok":
            self.ok += 1
        elif clasificacion == "ok_prefijo":
            self.prefijos += 1
        elif clasificacion == "ok_ausente":
            self.ausentes += 1
        elif clasificacion == "parser_corto":
            self.cortos += 1
        elif clasificacion == "parser_largo":
            self.largos += 1
        elif clasificacion == "difiere":
            self.difieren += 1
        elif clasificacion == "presente_dentro_de":
            self.dentro += 1
        elif clasificacion == "sin_comparar":
            self.sin_comparar += 1
        if clasificacion in (
            "ok",
            "ok_prefijo",
            "ok_ausente",
            "parser_corto",
            "parser_largo",
            "difiere",
            "presente_dentro_de",
        ):
            self.comparables += 1

    def absorber(self, otro: Resumen) -> None:
        for campo in (
            "total",
            "ok",
            "prefijos",
            "ausentes",
            "cortos",
            "largos",
            "difieren",
            "dentro",
            "comparables",
            "sin_comparar",
            "verdad_humana",
            "humanas_ok",
            "snapshots",
            "desconocidas",
            "sin_verdad",
        ):
            setattr(self, campo, getattr(self, campo) + getattr(otro, campo))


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
    modo: str = MODO_REGRESION
    merge_notas: list[str] = field(default_factory=list)

    @property
    def fallo(self) -> bool:
        if self.modo == MODO_ACEPTACION:
            if self.estado == "error":
                return True
            return any(
                fila.verdad == VERDAD_HUMANA
                and fila.clasificacion in (*CLASES_FALLO, "sin_comparar")
                for fila in self.filas
            )
        if self.estado in ("error", "faltante"):
            return True
        for resumen in (self.unidades, self.puntos, self.citas):
            if (
                resumen.cortos
                or resumen.difieren
                or resumen.dentro
                or not resumen.cantidad_ok
            ):
                return True
        return False


@dataclass
class ResultadoGlobal:
    documentos: list[ResultadoDocumento]
    motivo: str = ""
    modo: str = MODO_REGRESION

    @property
    def exit_code(self) -> int:
        if self.modo == MODO_ACEPTACION:
            return self._exit_aceptacion()
        return 1 if any(documento.fallo for documento in self.documentos) else 0

    def _exit_aceptacion(self) -> int:
        # Un error de lectura impide certificar la muestra.
        if any(documento.estado == "error" for documento in self.documentos):
            return 2
        humanas = [
            fila
            for documento in self.documentos
            for fila in documento.filas
            if fila.verdad == VERDAD_HUMANA
        ]
        if any(fila.clasificacion == "sin_comparar" for fila in humanas):
            return 2
        if any(fila.clasificacion in CLASES_FALLO for fila in humanas):
            return 1
        return 0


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


def _prefijo_comun(uno: str, otro: str) -> int:
    limite = min(len(uno), len(otro))
    for indice in range(limite):
        if uno[indice] != otro[indice]:
            return indice
    return limite


def _cita_contiene(verdad_norm: str, actual_norm: str) -> bool:
    """¿La verdad firmada está en la cita nueva?

    Las citas se guardaron recortadas a 90 caracteres, así que la verdad es
    un prefijo.  A veces trae pegado un resto de la línea anterior
    (``atela/ ZANNONI...``): se prueban sufijos de la verdad hasta que uno
    quede contenido en la cita nueva.  Nunca se acepta que la cita nueva sea
    solo un fragmento de la verdad.
    """
    if not verdad_norm or not actual_norm:
        return False
    if verdad_norm in actual_norm:
        return True
    palabras = verdad_norm.split()
    for inicio in range(1, min(8, len(palabras))):
        sufijo = " ".join(palabras[inicio:])
        if len(sufijo) >= 20 and sufijo in actual_norm:
            return True
    return False


def _comparar_cita_contenido(
    verdad: str, actuales: list[dict], negativa: bool = False
) -> tuple[str, str]:
    """Compara una cita por contenido, nunca por ``indice``.

    La segmentación cambió (p. ej. 56 → 60 citas), así que el índice viejo no
    identifica la misma cita.  Una verdad positiva pasa si está contenida en
    alguna cita nueva (``ok`` exacta, ``ok_prefijo`` recortada).  Una verdad
    negativa (``falso``) pasa solo si esa entrada ya no existe como cita
    suelta.
    """
    verdad_norm = normalizar(verdad)
    pares = [
        (normalizar(str(cita.get("cruda") or "")), str(cita.get("cruda") or ""))
        for cita in actuales
    ]
    if not verdad_norm:
        return "difiere", "texto vacío en la revisión"
    if negativa:
        for norm, cruda in pares:
            if norm and (norm == verdad_norm or norm.startswith(verdad_norm)):
                return "difiere", (
                    "la entrada marcada «falso» sigue como cita suelta: "
                    f"«{cruda[:90]}»"
                )
        return "ok_ausente", "la entrada marcada «falso» ya no existe como cita"
    for norm, _ in pares:
        if norm == verdad_norm:
            return "ok", ""
    for norm, _ in pares:
        if _cita_contiene(verdad_norm, norm):
            return "ok_prefijo", "la verdad está contenida en una cita nueva"
    mejor = max(pares, key=lambda par: _prefijo_comun(verdad_norm, par[0]), default=None)
    if mejor and mejor[0]:
        return "difiere", _detalle_diferencia(verdad_norm, mejor[0])
    return "difiere", "no hay citas en el parser"


def _resolver_verdad(
    fila: dict, campo: str, modo: str
) -> tuple[str | None, str, str, bool]:
    """Devuelve ``(texto, tipo, causa, negativa)`` para una fila.

    - ``estado = falso`` + ``revision = individual`` → verdad humana
      negativa: esa entrada **no** debe existir en el parseo nuevo.  Si hay
      texto en ``correcto``, describe el reemplazo y no se usa como cadena.
    - ``correcto`` con texto escrito → verdad humana (lo escribió la
      persona), salvo ``revision = masiva``, que es snapshot.
    - ``estado = correcto`` + ``revision = individual`` → verdad humana: la
      persona leyó y firmó ese texto concreto (``parser``/``cruda``).
    - ``revision = masiva`` → snapshot: se confirmó en bloque, sin lectura
      ítem por ítem.
    - ``estado = correcto`` o ``falso`` sin ``revision`` → ``desconocida``:
      firmada sin registro; se informa aparte y no se usa como verdad.
    """
    estado = str(fila.get("estado") or "").strip()
    correcto = str(fila.get("correcto") or "").strip()
    revision = str(fila.get("revision") or "").strip().lower()
    if estado == "falso":
        if revision == "individual":
            # La entrada marcada como falsa no debe existir; ``correcto``,
            # si lo hay, describe el reemplazo, no la cadena a verificar.
            return str(fila.get(campo) or "").strip(), VERDAD_HUMANA, "", True
        return None, DESCONOCIDA, "marcada falsa sin registro de revisión", False
    if correcto:
        if revision == "masiva":
            return correcto, SNAPSHOT, "", False
        return correcto, VERDAD_HUMANA, "", False
    if estado == "correcto":
        guardado = str(fila.get(campo) or "").strip()
        if revision == "individual":
            return guardado, VERDAD_HUMANA, "", False
        if revision == "masiva":
            return guardado, SNAPSHOT, "", False
        return None, DESCONOCIDA, "firmada sin registro de revisión", False
    if estado == "sin_revisar":
        return None, SIN_VERDAD, "sin revisar y sin texto de la usuaria", False
    if estado == "incompleto":
        # Ítem que existe pero cuya extracción quedó corta. Si hay texto en
        # ``correcto`` ya se resolvió arriba; sin texto no hay verdad que comparar.
        return None, SIN_VERDAD, "incompleta y sin texto de la usuaria", False
    return None, SIN_VERDAD, (
        f"estado {estado or 'sin estado'} sin texto de la usuaria"
    ), False


def _verdad_item(fila: dict, campo: str, modo: str = MODO_REGRESION):
    return _resolver_verdad(fila, campo, modo)


def _verdad_cita(fila: dict, modo: str = MODO_REGRESION):
    return _resolver_verdad(fila, "cruda", modo)


def _se_compara(tipo_verdad: str, modo: str) -> bool:
    return tipo_verdad == VERDAD_HUMANA or (
        tipo_verdad == SNAPSHOT and modo == MODO_REGRESION
    )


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


def _marcar_cantidad(resumen: Resumen, revisados: int, actuales: int) -> None:
    resumen.cantidad_revision = revisados
    resumen.cantidad_actual = actuales
    if resumen.comparables and revisados != actuales:
        resumen.cantidad_ok = False


def _agregar_sin_comparar(
    filas: list[Fila],
    resumen: Resumen,
    tipo_fila: str,
    codigo: str,
    estado: str,
    tipo_verdad: str,
    causa: str,
) -> None:
    filas.append(
        Fila(tipo_fila, codigo, estado, tipo_verdad, causa, verdad=tipo_verdad)
    )
    resumen.agregar(tipo_verdad, tipo_verdad)


def _comparar_verdad_negativa(
    verdad: str,
    actuales: list[tuple[str, str]],
    correcciones: list[tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """Verifica que el texto de una verdad negativa ya no exista.

    ``actuales`` son pares ``(codigo, texto)`` de **todas** las filas nuevas
    del mismo tipo.  El código no identifica la entrada marcada como falsa:
    pudo reutilizarse para otro ítem legítimo, así que solo importa el texto.

    - texto ausente de todas las filas → ``ok_ausente``;
    - texto exacto en una fila → ``difiere``;
    - texto contenido en una fila más larga → ``presente_dentro_de``, salvo
      que la corrección humana de esa misma fila lo contenga: el revisor ya
      declaró que el fragmento pertenece a esa entrada (fusión), no que sea
      una entrada propia.
    """
    verdad_norm = normalizar(verdad)
    if not verdad_norm:
        return "difiere", "texto vacío en la revisión"
    normalizadas = [
        (codigo, texto, normalizar(texto)) for codigo, texto in actuales
    ]
    for codigo, _, actual_norm in normalizadas:
        if actual_norm and actual_norm == verdad_norm:
            referencia = codigo or "una fila sin código"
            return "difiere", (
                f"la entrada marcada «falso» sigue en el parser como {referencia}"
            )
    for codigo, texto, actual_norm in normalizadas:
        if actual_norm and verdad_norm in actual_norm:
            referencia = codigo or "una fila sin código"
            if _absorbida_por_correccion(codigo, actual_norm, verdad_norm, correcciones):
                return "ok_ausente", (
                    f"la entrada marcada «falso» quedó absorbida en la "
                    f"corrección humana de {referencia}"
                )
            return "presente_dentro_de", (
                "la entrada marcada «falso» sigue presente dentro de "
                f"{referencia}: «{texto[:90]}»"
            )
    return "ok_ausente", "la entrada marcada «falso» ya no está"


def _correcciones_humanas(revision: list[dict]) -> list[tuple[str, str]]:
    """Pares ``(codigo, correcto)`` de la revisión, solo filas corregidas."""
    return [
        (str(fila.get("codigo") or ""), str(fila.get("correcto") or ""))
        for fila in revision
        if str(fila.get("correcto") or "").strip()
    ]


def _absorbida_por_correccion(
    codigo: str,
    actual_norm: str,
    verdad_norm: str,
    correcciones: list[tuple[str, str]] | None,
) -> bool:
    """¿La corrección humana de esa fila declara el fragmento dentro de ella?

    La fila del parser fue reemplazada por un texto humano que (a) conserva lo
    que el parser tenía y (b) contiene el fragmento marcado como falso.  Es la
    fusión explícita: el fragmento no es una entrada propia, pero tampoco
    desapareció del documento.
    """
    if not correcciones or not actual_norm:
        return False
    for clave, correcto in correcciones:
        if clave != codigo:
            continue
        correcto_norm = normalizar(correcto)
        if (
            correcto_norm
            and verdad_norm in correcto_norm
            and actual_norm in correcto_norm
        ):
            return True
    return False


def comparar_unidades(
    revision: list[dict], parsed: dict, modo: str = MODO_REGRESION
) -> tuple[Resumen, list[Fila]]:
    resumen = Resumen(total=len(revision))
    filas: list[Fila] = []
    actuales = parsed.get("unidades") or []
    for indice, fila in enumerate(revision):
        codigo = str(fila.get("codigo") or "")
        estado = str(fila.get("estado") or "")
        verdad, tipo_verdad, causa, negativa = _verdad_item(fila, "parser", modo)
        if verdad is None or not _se_compara(tipo_verdad, modo):
            _agregar_sin_comparar(
                filas, resumen, "unidad", codigo, estado, tipo_verdad, causa
            )
            continue
        if negativa:
            pares = [
                (str(item.get("numero") or ""), str(item.get("titulo") or ""))
                for item in actuales
            ]
            clasificacion, causa = _comparar_verdad_negativa(
                verdad, pares, _correcciones_humanas(revision)
            )
            filas.append(
                Fila(
                    "unidad", codigo, estado, clasificacion, causa,
                    esperado=verdad, verdad=tipo_verdad, negativa=True,
                )
            )
            resumen.agregar(clasificacion, tipo_verdad)
            continue
        actual, _, coincide_codigo = _elegir_actual(
            codigo, indice, actuales, lambda item: item.get("numero")
        )
        if actual is None:
            filas.append(
                Fila(
                    "unidad", codigo, estado, "difiere",
                    "la unidad no está en el parser", verdad=tipo_verdad,
                )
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
                    verdad=tipo_verdad,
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
                    tipo_verdad,
                )
            )
        resumen.agregar(filas[-1].clasificacion, tipo_verdad)
    _marcar_cantidad(resumen, len(revision), len(actuales))
    return resumen, filas


def comparar_puntos(
    revision: list[dict], parsed: dict, modo: str = MODO_REGRESION
) -> tuple[Resumen, list[Fila]]:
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
        verdad, tipo_verdad, causa, negativa = _verdad_item(fila, "parser", modo)
        if verdad is None or not _se_compara(tipo_verdad, modo):
            _agregar_sin_comparar(
                filas, resumen, "punto", codigo, estado, tipo_verdad, causa
            )
            continue
        if negativa:
            pares = [
                (str(item.get("codigo") or ""), str(item.get("titulo") or ""))
                for item in actuales
            ]
            clasificacion, causa = _comparar_verdad_negativa(
                verdad, pares, _correcciones_humanas(revision)
            )
            filas.append(
                Fila(
                    "punto", codigo, estado, clasificacion, causa,
                    esperado=verdad, verdad=tipo_verdad, negativa=True,
                )
            )
            resumen.agregar(clasificacion, tipo_verdad)
            continue
        actual, _, coincide_codigo = _elegir_actual(
            codigo, indice, actuales, lambda item: item.get("codigo")
        )
        if actual is None:
            filas.append(
                Fila(
                    "punto", codigo, estado, "difiere",
                    "el punto no está en el parser", verdad=tipo_verdad,
                )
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
                    verdad=tipo_verdad,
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
                    tipo_verdad,
                )
            )
        resumen.agregar(filas[-1].clasificacion, tipo_verdad)
    _marcar_cantidad(resumen, len(revision), len(actuales))
    return resumen, filas


def comparar_citas(
    revision: list[dict], parsed: dict, modo: str = MODO_REGRESION
) -> tuple[Resumen, list[Fila]]:
    resumen = Resumen(total=len(revision))
    filas: list[Fila] = []
    actuales = parsed.get("citas") or []
    for posicion, fila in enumerate(revision):
        indice = fila.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        codigo = f"B{indice + 1}"
        estado = str(fila.get("estado") or "")
        verdad, tipo_verdad, causa, negativa = _verdad_cita(fila, modo)
        if verdad is None or not _se_compara(tipo_verdad, modo):
            _agregar_sin_comparar(
                filas, resumen, "cita", codigo, estado, tipo_verdad, causa
            )
            continue
        # Las citas se buscan por contenido: el índice viejo ya no identifica
        # la misma cita cuando cambia la segmentación.
        clasificacion, causa = _comparar_cita_contenido(verdad, actuales, negativa)
        filas.append(
            Fila(
                "cita",
                codigo,
                estado,
                clasificacion,
                causa,
                verdad,
                "",
                tipo_verdad,
                negativa,
            )
        )
        resumen.agregar(clasificacion, tipo_verdad)
    # La cantidad de citas no se usa como gate: las revisiones históricas
    # guardaron fragmentos y la segmentación puede variar sin cambiar el texto.
    resumen.cantidad_revision = len(revision)
    resumen.cantidad_actual = len(actuales)
    return resumen, filas


def _fila_no_disponible(
    tipo: str,
    codigo: str,
    fila: dict,
    campo: str,
    causa: str,
    modo: str,
) -> Fila:
    estado = str(fila.get("estado") or "")
    _, tipo_verdad, _, negativa = _resolver_verdad(fila, campo, modo)
    if not _se_compara(tipo_verdad, modo):
        return Fila(
            tipo, codigo, estado, tipo_verdad, causa,
            verdad=tipo_verdad, negativa=negativa,
        )
    # La fila tenía verdad comparable pero no se pudo comparar.
    return Fila(
        tipo, codigo, estado, "sin_comparar", causa,
        verdad=tipo_verdad, negativa=negativa,
    )


def _resumen_de_filas(filas: list[Fila]) -> Resumen:
    resumen = Resumen(total=len(filas))
    for fila in filas:
        resumen.agregar(fila.clasificacion, fila.verdad)
    return resumen


def _filas_no_disponibles(
    revision: dict, causa: str, modo: str = MODO_REGRESION
) -> tuple[list[Fila], list[Fila], list[Fila]]:
    unidades = [
        _fila_no_disponible(
            "unidad", str(fila.get("codigo") or ""), fila, "parser", causa, modo
        )
        for fila in (revision.get("unidades") or [])
    ]
    puntos = [
        _fila_no_disponible(
            "punto", str(fila.get("codigo") or ""), fila, "parser", causa, modo
        )
        for fila in (revision.get("puntos") or [])
    ]
    citas = []
    for posicion, fila in enumerate(revision.get("bibliografia") or []):
        indice = fila.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        citas.append(
            _fila_no_disponible(
                "cita", f"B{indice + 1}", fila, "cruda", causa, modo
            )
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
    modo: str = MODO_REGRESION,
) -> ResultadoDocumento:
    documento = str(revision.get("documento") or "")
    filas_unidades = revision.get("unidades") or []
    filas_puntos = revision.get("puntos") or []
    filas_citas = revision.get("bibliografia") or []
    total = len(filas_unidades) + len(filas_puntos) + len(filas_citas)
    notas = list(revision.get("_merge_notas") or [])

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
            modo,
            notas,
        )

    archivo = resolver_documento(documento, corpus, extras)
    if archivo is None:
        unidades, puntos, citas = _filas_no_disponibles(
            revision, f"documento no encontrado: {documento}", modo
        )
        return ResultadoDocumento(
            str(ruta),
            documento,
            None,
            "faltante",
            _resumen_de_filas(unidades),
            _resumen_de_filas(puntos),
            _resumen_de_filas(citas),
            [*unidades, *puntos, *citas],
            [f"documento no encontrado: {documento}"],
            modo,
            notas,
        )

    try:
        parsed = parsear_archivo(archivo)
    except Exception as exc:  # un PDF roto no debe tumbar el arnés
        unidades, puntos, citas = _filas_no_disponibles(
            revision, f"error de parseo: {exc}", modo
        )
        return ResultadoDocumento(
            str(ruta),
            documento,
            str(archivo),
            "error",
            _resumen_de_filas(unidades),
            _resumen_de_filas(puntos),
            _resumen_de_filas(citas),
            [*unidades, *puntos, *citas],
            [f"error de parseo de {archivo.name}: {exc}"],
            modo,
            notas,
        )

    resumen_unidades, filas_u = comparar_unidades(filas_unidades, parsed, modo)
    resumen_puntos, filas_p = comparar_puntos(filas_puntos, parsed, modo)
    resumen_citas, filas_c = comparar_citas(filas_citas, parsed, modo)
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
        modo,
        notas,
    )


def _clave_seccion(seccion: str, fila: dict, posicion: int) -> str:
    if seccion == "bibliografia":
        indice = fila.get("indice")
        return f"i:{indice}" if isinstance(indice, int) else f"p:{posicion}"
    codigo = str(fila.get("codigo") or "").strip()
    return f"c:{codigo}" if codigo else f"p:{posicion}"


def _fusionar_seccion(
    seccion: str,
    base: list[dict],
    pasada: list[dict],
) -> tuple[list[dict], dict[str, int]]:
    """Fusiona una sección quedándose con la fila que tenga verdad humana.

    Si la misma fila aparece en el ``.json`` y en el ``.pasada1`` con distinto
    ``estado``, gana la que tenga texto en ``correcto``.  Si ambas lo tienen,
    se prefiere ``.pasada1`` (es la pasada corregida).  Si ninguna lo tiene y
    los estados difieren, vale el estado del ``.pasada1`` (así un ``falso``
    del paso corregido nunca se degrada a snapshot del parser).
    """
    usadas: set[int] = set()
    por_clave: dict[str, int] = {}
    for posicion, fila in enumerate(pasada):
        por_clave[_clave_seccion(seccion, fila, posicion)] = posicion
    contadores = {
        "aportadas": 0,
        "conflictos": 0,
        "estado_pasada": 0,
        "solo_pasada": 0,
    }
    fusionadas: list[dict] = []
    for posicion, fila_base in enumerate(base):
        clave = _clave_seccion(seccion, fila_base, posicion)
        posicion_pasada = por_clave.get(clave)
        if posicion_pasada is None:
            fusionadas.append(fila_base)
            continue
        usadas.add(posicion_pasada)
        fila_pasada = pasada[posicion_pasada]
        correcto_base = str(fila_base.get("correcto") or "").strip()
        correcto_pasada = str(fila_pasada.get("correcto") or "").strip()
        if correcto_pasada and not correcto_base:
            fusionadas.append(fila_pasada)
            contadores["aportadas"] += 1
        elif correcto_pasada and correcto_base:
            fusionadas.append(fila_pasada)
            if fila_pasada != fila_base:
                contadores["conflictos"] += 1
        elif correcto_base:
            fusionadas.append(fila_base)
        else:
            if str(fila_base.get("estado") or "") != str(
                fila_pasada.get("estado") or ""
            ):
                # Ninguna trae texto en «correcto».  El .pasada1 es la pasada
                # corregida: vale su estado (sobre todo si marca «falso», para
                # no volver a usar el parser como verdad en esa fila).
                fusionadas.append(fila_pasada)
                contadores["estado_pasada"] += 1
            else:
                fusionadas.append(fila_base)
    for posicion, fila_pasada in enumerate(pasada):
        if posicion not in usadas:
            fusionadas.append(fila_pasada)
            contadores["solo_pasada"] += 1
    return fusionadas, contadores


def _fusionar_revision(
    base: dict, pasada: dict, nombre_pasada: str
) -> tuple[dict, list[str]]:
    """Devuelve la revisión fusionada y las notas para el informe."""
    fusionada = dict(base)
    notas: list[str] = []
    detalle: list[str] = []
    for seccion in ("unidades", "puntos", "bibliografia"):
        filas_base = list(base.get(seccion) or [])
        filas_pasada = list(pasada.get(seccion) or [])
        if not filas_pasada:
            continue
        filas, contadores = _fusionar_seccion(seccion, filas_base, filas_pasada)
        fusionada[seccion] = filas
        if contadores["aportadas"]:
            detalle.append(f"{seccion} {contadores['aportadas']}")
        if contadores["conflictos"]:
            notas.append(
                f"⚠ {nombre_pasada}: {contadores['conflictos']} filas de {seccion} "
                "tenían texto en «correcto» en ambos archivos; se usó el .pasada1"
            )
        if contadores["estado_pasada"]:
            notas.append(
                f"ℹ {nombre_pasada}: {contadores['estado_pasada']} filas de "
                f"{seccion} con estado distinto y sin texto en «correcto»; "
                "se usó el estado del .pasada1"
            )
        if contadores["solo_pasada"]:
            notas.append(
                f"＋ {nombre_pasada}: {contadores['solo_pasada']} filas de "
                f"{seccion} solo están en el .pasada1; se agregaron"
            )
    if detalle:
        notas.insert(
            0,
            f"↺ {nombre_pasada}: se usó su corrección en "
            + " · ".join(detalle)
            + " (verdad humana con texto en «correcto»)",
        )
    return fusionada, notas


def _cargar_json(ruta: Path) -> dict:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"_error": str(exc)}
    if not isinstance(datos, dict):
        return {"_error": "el JSON no es un objeto"}
    return datos


def cargar_revisiones(carpeta: Path) -> list[tuple[Path, dict]]:
    """Lee las revisiones guardadas y sus ``.pasada1`` cuando existan.

    Una carpeta ausente devuelve lista vacía.  El ``.pasada1`` nunca se
    devuelve como revisión independiente: se fusiona con su ``.json``.
    """
    if not carpeta.is_dir():
        return []
    revisiones: list[tuple[Path, dict]] = []
    for ruta in sorted(carpeta.glob("verificacion-*.json"), key=lambda p: p.name.casefold()):
        datos = _cargar_json(ruta)
        pasada_ruta = ruta.with_name(ruta.name + ".pasada1")
        if "_error" not in datos and pasada_ruta.is_file():
            pasada = _cargar_json(pasada_ruta)
            if "_error" not in pasada:
                datos, notas = _fusionar_revision(
                    datos, pasada, pasada_ruta.name
                )
                datos["_merge_notas"] = notas
                datos["_pasada1"] = str(pasada_ruta)
        revisiones.append((ruta, datos))
    return revisiones


def ejecutar(
    revisiones_dir: Path,
    corpus: Path,
    modo: str = MODO_REGRESION,
) -> ResultadoGlobal:
    revisiones = cargar_revisiones(revisiones_dir)
    if not revisiones:
        return ResultadoGlobal(
            [],
            f"No hay revisiones en {revisiones_dir} (se continúa sin comparar)",
            modo,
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
                    modo,
                )
            )
            continue
        documentos.append(comparar_revision(ruta, datos, corpus, extras, modo))
    return ResultadoGlobal(documentos, modo=modo)


def _aprobadas(resumen: Resumen) -> int:
    return resumen.ok + resumen.prefijos + resumen.ausentes


def _texto_resumen(resumen: Resumen) -> str:
    return f"{_aprobadas(resumen)}/{resumen.total}" if resumen.total else "-"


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
            acumulado.absorber(resumen)
    return total_unidades, total_puntos, total_citas


def _cobertura_tipo(nombre: str, resumen: Resumen) -> str:
    aprobadas = _aprobadas(resumen) + resumen.largos
    humanas = f"{resumen.verdad_humana} con verdad humana"
    if resumen.humanas_ok != resumen.verdad_humana:
        humanas += f" ({resumen.humanas_ok} ok)"
    partes = [
        f"{aprobadas} ok",
        humanas,
        f"{resumen.snapshots} snapshot",
        f"{resumen.desconocidas} firmadas sin registro",
        f"{resumen.sin_verdad} sin verdad",
    ]
    if resumen.sin_comparar:
        partes.append(f"{resumen.sin_comparar} sin comparar")
    return f"{nombre}: " + " · ".join(partes)


def _humanas(resultado: ResultadoGlobal) -> list[Fila]:
    return [
        fila
        for documento in resultado.documentos
        for fila in documento.filas
        if fila.verdad == VERDAD_HUMANA
    ]


def _porcentaje(parte: int, total: int) -> int:
    return round(100 * parte / total) if total else 0


def imprimir_cabecera_regresion(resultado: ResultadoGlobal) -> None:
    unidades, puntos, citas = _totales(resultado.documentos)
    total = unidades.total + puntos.total + citas.total
    humanas = unidades.verdad_humana + puntos.verdad_humana + citas.verdad_humana
    firmadas = (
        unidades.desconocidas + puntos.desconocidas + citas.desconocidas
    )
    snapshots = unidades.snapshots + puntos.snapshots + citas.snapshots
    print(
        "REGRESIÓN · referencia: parser/cruda guardados (no es verdad humana) · "
        f"{total} filas · {humanas} con verdad humana · {firmadas} firmadas sin "
        f"registro · {snapshots} snapshot"
    )
    print(f"  {_cobertura_tipo('unidades', unidades)}")
    print(f"  {_cobertura_tipo('puntos', puntos)}")
    print(f"  {_cobertura_tipo('citas', citas)}")


def _cobertura_aceptacion_tabla(
    unidades: Resumen, puntos: Resumen, citas: Resumen
) -> None:
    cabecera = (
        f"{'tipo':<9} | {'verdad humana':>13} | {'firmadas s/registro':>19} | "
        f"{'sin verdad':>10} | {'snapshot':>8}"
    )
    print(cabecera)
    print("-" * len(cabecera))
    for nombre, resumen in (
        ("unidades", unidades),
        ("puntos", puntos),
        ("citas", citas),
    ):
        print(
            f"{nombre:<9} | {resumen.verdad_humana:>13} | "
            f"{resumen.desconocidas:>19} | {resumen.sin_verdad:>10} | "
            f"{resumen.snapshots:>8}"
        )
    print("-" * len(cabecera))
    print(
        f"{'TOTAL':<9} | "
        f"{unidades.verdad_humana + puntos.verdad_humana + citas.verdad_humana:>13} | "
        f"{unidades.desconocidas + puntos.desconocidas + citas.desconocidas:>19} | "
        f"{unidades.sin_verdad + puntos.sin_verdad + citas.sin_verdad:>10} | "
        f"{unidades.snapshots + puntos.snapshots + citas.snapshots:>8}"
    )


def imprimir_aceptacion(resultado: ResultadoGlobal) -> None:
    unidades, puntos, citas = _totales(resultado.documentos)
    total = unidades.total + puntos.total + citas.total
    humanas = _humanas(resultado)
    cantidad = len(humanas)
    ok = sum(1 for fila in humanas if fila.clasificacion in CLASES_OK)
    prefijos = sum(1 for fila in humanas if fila.clasificacion == "ok_prefijo")
    ausentes = sum(1 for fila in humanas if fila.clasificacion == "ok_ausente")
    fallan = sum(1 for fila in humanas if fila.clasificacion in CLASES_FALLO)
    dentro = sum(
        1 for fila in humanas if fila.clasificacion == "presente_dentro_de"
    )
    sin_comparar = sum(1 for fila in humanas if fila.clasificacion == "sin_comparar")
    extra = ""
    if prefijos:
        extra += f" · {prefijos} ok_prefijo"
    if ausentes:
        extra += f" · {ausentes} ok_ausente"
    if dentro:
        extra += f" · {dentro} presente_dentro_de"
    if fallan:
        extra += f" · {fallan} fallan"
    if sin_comparar:
        extra += f" · {sin_comparar} sin comparar"
    print(
        f"ACEPTACIÓN: {cantidad} filas con verdad humana · {ok} ok · "
        f"cobertura {cantidad}/{total} ({_porcentaje(cantidad, total)}%){extra}"
    )
    if not total or cantidad * 2 < total:
        print("⚠ muestra insuficiente para afirmar aceptación")
    _cobertura_aceptacion_tabla(unidades, puntos, citas)
    fallidas = [
        fila
        for fila in humanas
        if fila.clasificacion in (*CLASES_FALLO, "sin_comparar")
    ]
    for fila in fallidas:
        print(
            f"  {fila.tipo:<7} {fila.codigo:<7} {fila.clasificacion:<14} "
            f"{fila.causa}"
        )


def imprimir_tabla(resultado: ResultadoGlobal) -> None:
    if not resultado.documentos:
        print(resultado.motivo or "Sin revisiones.")
        return
    ancho = max(24, max(len(documento.documento) for documento in resultado.documentos))
    cabecera = (
        f"{'documento':<{ancho}} | {'unidades ok/total':>17} | "
        f"{'puntos ok/total':>15} | {'citas ok/total':>14} | "
        f"{'cortos':>6} | {'largos':>6} | {'difieren':>8} | {'dentro':>6}"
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
        dentro = (
            documento.unidades.dentro
            + documento.puntos.dentro
            + documento.citas.dentro
        )
        print(
            f"{documento.documento:<{ancho}} | "
            f"{_texto_resumen(documento.unidades):>17} | "
            f"{_texto_resumen(documento.puntos):>15} | "
            f"{_texto_resumen(documento.citas):>14} | "
            f"{cortos:>6} | {largos:>6} | {difieren:>8} | {dentro:>6}"
        )
    unidades, puntos, citas = _totales(resultado.documentos)
    print("-" * len(cabecera))
    print(
        f"{'TOTAL':<{ancho}} | {_texto_resumen(unidades):>17} | "
        f"{_texto_resumen(puntos):>15} | {_texto_resumen(citas):>14} | "
        f"{unidades.cortos + puntos.cortos + citas.cortos:>6} | "
        f"{unidades.largos + puntos.largos + citas.largos:>6} | "
        f"{unidades.difieren + puntos.difieren + citas.difieren:>8} | "
        f"{unidades.dentro + puntos.dentro + citas.dentro:>6}"
    )


def imprimir_notas_merge(resultado: ResultadoGlobal) -> None:
    for documento in resultado.documentos:
        for nota in documento.merge_notas:
            print(nota)


def imprimir_tabla_aceptacion(resultado: ResultadoGlobal) -> None:
    ancho = max(24, max((len(d.documento) for d in resultado.documentos), default=0))
    cabecera = (
        f"{'documento':<{ancho}} | {'vh':>4} | {'s/registro':>10} | "
        f"{'s/verdad':>8} | {'snapshot':>8} | {'ok':>4} | {'fallan':>6}"
    )
    print(cabecera)
    print("-" * len(cabecera))
    for documento in resultado.documentos:
        humanas = [f for f in documento.filas if f.verdad == VERDAD_HUMANA]
        ok = sum(1 for f in humanas if f.clasificacion in CLASES_OK)
        fallan = sum(
            1
            for f in humanas
            if f.clasificacion in (*CLASES_FALLO, "sin_comparar")
        )
        resumenes = (documento.unidades, documento.puntos, documento.citas)
        firmadas = sum(resumen.desconocidas for resumen in resumenes)
        sin_verdad = sum(resumen.sin_verdad for resumen in resumenes)
        snapshots = sum(resumen.snapshots for resumen in resumenes)
        print(
            f"{documento.documento:<{ancho}} | {len(humanas):>4} | "
            f"{firmadas:>10} | {sin_verdad:>8} | {snapshots:>8} | "
            f"{ok:>4} | {fallan:>6}"
        )


def imprimir_detalle(resultado: ResultadoGlobal) -> None:
    for documento in resultado.documentos:
        no_ok = [
            fila
            for fila in documento.filas
            if fila.clasificacion
            in (
                "parser_corto",
                "parser_largo",
                "difiere",
                "presente_dentro_de",
                "sin_comparar",
            )
        ]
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
            if resultado.modo == MODO_ACEPTACION:
                continue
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
    total = unidades.total + puntos.total + citas.total
    humanas = _humanas(resultado)
    return {
        "revisiones": len(resultado.documentos),
        "modo": resultado.modo,
        "motivo": resultado.motivo,
        "aceptacion": {
            "filas_con_verdad_humana": len(humanas),
            "ok": sum(1 for fila in humanas if fila.clasificacion in CLASES_OK),
            "ok_prefijo": sum(
                1 for fila in humanas if fila.clasificacion == "ok_prefijo"
            ),
            "ok_ausente": sum(
                1 for fila in humanas if fila.clasificacion == "ok_ausente"
            ),
            "fallan": sum(
                1 for fila in humanas if fila.clasificacion in CLASES_FALLO
            ),
            "presente_dentro_de": sum(
                1
                for fila in humanas
                if fila.clasificacion == "presente_dentro_de"
            ),
            "sin_comparar": sum(
                1 for fila in humanas if fila.clasificacion == "sin_comparar"
            ),
            "firmadas_sin_registro": (
                unidades.desconocidas + puntos.desconocidas + citas.desconocidas
            ),
            "sin_verdad": (
                unidades.sin_verdad + puntos.sin_verdad + citas.sin_verdad
            ),
            "snapshots": (
                unidades.snapshots + puntos.snapshots + citas.snapshots
            ),
            "cobertura": {
                "verdad_humana": len(humanas),
                "filas": total,
                "porcentaje": _porcentaje(len(humanas), total),
            },
        },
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
                "merge_notas": documento.merge_notas,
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
        description=(
            "Compara el parser actual con las revisiones guardadas. "
            "--regresion usa el parser guardado como referencia; "
            "--aceptacion solo admite verdad humana."
        ),
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="carpeta de documentos (por defecto ~/Desktop/corpus-programas)",
    )
    parser.add_argument(
        "--revisiones",
        type=Path,
        default=None,
        help="carpeta de verificacion-*.json (por defecto ~/Desktop)",
    )
    modos = parser.add_mutually_exclusive_group()
    modos.add_argument(
        "--regresion",
        dest="modo",
        action="store_const",
        const=MODO_REGRESION,
        help="compara contra el parser guardado (por defecto)",
    )
    modos.add_argument(
        "--aceptacion",
        dest="modo",
        action="store_const",
        const=MODO_ACEPTACION,
        help="solo cuenta como verdad el texto humano en «correcto»",
    )
    parser.set_defaults(modo=MODO_REGRESION)
    parser.add_argument("--json", action="store_true", help="salida JSON")
    parser.add_argument(
        "--detalle", action="store_true", help="lista las filas que no son ok"
    )
    args = parser.parse_args(argv)

    revisiones = args.revisiones or _carpeta_local(
        "FENIX_REVISIONES", "revisiones", DEFAULT_REVISIONES
    )
    corpus = args.corpus or _carpeta_local(
        "FENIX_CORPUS", "corpus-programas", DEFAULT_CORPUS
    )
    resultado = ejecutar(revisiones, corpus, args.modo)

    if args.json:
        print(json.dumps(_resultado_a_dict(resultado), ensure_ascii=False, indent=2))
    elif args.modo == MODO_ACEPTACION:
        imprimir_aceptacion(resultado)
        imprimir_notas_merge(resultado)
        imprimir_tabla_aceptacion(resultado)
        if args.detalle:
            imprimir_detalle(resultado)
        if resultado.motivo:
            print(f"\n{resultado.motivo}")
    else:
        imprimir_cabecera_regresion(resultado)
        imprimir_notas_merge(resultado)
        imprimir_tabla(resultado)
        if args.detalle:
            imprimir_detalle(resultado)
        if resultado.motivo:
            print(f"\n{resultado.motivo}")
    return resultado.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
