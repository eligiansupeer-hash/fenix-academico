"""Fidelidad de la entrada: ¿la conversión a texto rompió el documento?

Implementa el gate de la §11 de ``docs/ARQUITECTURA_INGESTA.md``. Cada PDF se
extrae dos veces, con motores distintos (PyMuPDF y Poppler), y las dos lecturas
se comparan **antes** de parsear. La divergencia entre motores es la señal.

Umbrales (constantes documentadas, sin LLM, todo determinista):

- ``ACUERDO_MIN = 0.90``: dos motores que leen la misma página comparten al
  menos 9 de cada 10 tokens. Las diferencias normales entre motores (guiones,
  ligaduras, encabezados, paginación) quedan por debajo de ese 10 %. Por
  encima de ese 10 % hay texto perdido o inventado, y la página queda
  ``dudosa``.
- ``ACUERDO_ROTA = 0.60``: por debajo de 6 de cada 10 tokens los motores no
  están leyendo el mismo documento (una página vacía en un motor, un escaneo,
  texto basura). No se parsea a ciegas: la página queda ``rota``.
- ``ORDEN_MIN = 0.70``: la correlación de rangos se mapea de [-1, 1] a [0, 1];
  0.70 equivale a tau = 0.40. Unas pocas líneas fuera de orden se toleran;
  columnas intercaladas hunden la correlación.
- ``DENSIDAD_ROTA = 0.25
# La densidad baja solo es sospechosa si además la página está casi vacía o los
# dos motores no coinciden: una última página con dos líneas es legítima.
MIN_CARACTERES_ROTA = 80``: una página con menos de un cuarto de la mediana de
  caracteres del documento puede ser un escaneo o una extracción fallida, pero
  una página legítimamente corta (portada, última hoja) da lo mismo. Por eso la
  densidad **sola no marca**: se exige corroboración (``acuerdo < ACUERDO_MIN``
  o ``caracteres < MIN_CARACTERES_ROTA``). Sin corroborar, la página queda
  ``dudosa`` y el motivo visible.
- ``UMBRAL_REFLOW = ACUERDO_MIN``: §11.3, mismo criterio para decidir si la
  conversión DOCX -> PDF cambió el contenido.

Este módulo no modifica ``extracted.json`` ni ``parse.py``. Cuando la CLI se lo
pide, escribe ``work/fidelidad.json`` (artefacto auditable y determinista).
"""

from __future__ import annotations

import re
import statistics
import subprocess
import unicodedata
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from shutil import which
from xml.etree import ElementTree

# Se reutiliza la extracción que alimenta al parser y el set de ligaduras que
# ya audita la ingesta: la fidelidad debe medir exactamente lo que se parsea.
from .formatos import es_convertible
from .ingest import LIGADURAS, extraer_pdf
from .paths import escribir_json

FIDELIDAD_VERSION = "1"

ACUERDO_MIN = 0.90
ACUERDO_ROTA = 0.60
ORDEN_MIN = 0.70
DENSIDAD_ROTA = 0.25
# La densidad baja solo es sospechosa si además la página está casi vacía o los
# dos motores no coinciden: una última página con dos líneas es legítima.
MIN_CARACTERES_ROTA = 80
UMBRAL_REFLOW = ACUERDO_MIN

# Cuántas palabras iniciales identifican una línea para medir el orden.
PALABRAS_ORDEN = 3
# Caracteres de muestra por motor que se guardan en el JSON (extracción resumida).
LARGO_MUESTRA = 160
# pdftotext no debería tardar más que esto ni en un programa de 200 páginas.
TIEMPO_PDFTOTEXT = 180

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_ODT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"

# Palabra cortada por guion al final de línea: la línea siguiente continúa en
# minúscula (``comuni-`` / ``cación``). Un guion seguido de mayúscula es un
# separador (``GENERAL-`` / ``Cátedra``), no una palabra partida.
_GUION_FIN_LINEA = re.compile(r"(?<=\w)-[ \t]*\r?\n[ \t]*(?=[a-záéíóúñü])")
_ESPACIO_PERDIDO = re.compile(
    r"\b(?:de\s+la|de\s+las|de\s+los|en\s+la|en\s+el|con\s+la|con\s+el"
    r"|por\s+la|por\s+el|para\s+la|que\s+la|que\s+el|a\s+la)"
    r"(?=[a-záéíóúñü]{4,})",
    re.IGNORECASE,
)


class FidelidadNoDisponible(RuntimeError):
    """No se pudo medir la fidelidad.

    Se levanta cuando falta el binario ``pdftotext`` (sin fallback silencioso a
    un solo motor), cuando el binario falla, o cuando el paquete DOCX no se
    puede leer. Preferimos un error explícito antes que un veredicto inventado.
    """


# --------------------------------------------------------------------------- #
# Extracción con Poppler
# --------------------------------------------------------------------------- #


def extraer_poppler(archivo: Path) -> list[dict]:
    """Extrae un PDF con ``pdftotext -layout`` (Poppler), página por página.

    Devuelve ``[{"pagina", "texto", "chars"}]``. Poppler separa páginas con
    form feed (``\\x0c``); se descarta el separador final, no la página.

    No hay fallback: si falta el binario o falla, levanta
    ``FidelidadNoDisponible``. Medir con un solo motor es exactamente lo que
    este gate existe para impedir.
    """
    archivo = Path(archivo)
    binario = which("pdftotext")
    if not binario:
        raise FidelidadNoDisponible(
            "pdftotext (poppler-utils) no está instalado: instalalo con "
            "'sudo apt install poppler-utils'"
        )
    orden = [binario, "-layout", "-enc", "UTF-8", str(archivo), "-"]
    try:
        proc = subprocess.run(orden, capture_output=True, timeout=TIEMPO_PDFTOTEXT)
    except FileNotFoundError as exc:  # el binario desapareció entre which y run
        raise FidelidadNoDisponible(f"no se pudo ejecutar pdftotext: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise FidelidadNoDisponible(
            f"pdftotext excedió {TIEMPO_PDFTOTEXT} s en {archivo.name}"
        ) from exc
    if proc.returncode != 0:
        detalle = proc.stderr.decode("utf-8", "replace").strip()[:300]
        raise FidelidadNoDisponible(
            f"pdftotext falló ({proc.returncode}) en {archivo.name}: {detalle}"
        )
    if not proc.stdout:
        return []
    texto = proc.stdout.decode("utf-8", "replace")
    if texto.endswith("\x0c"):
        texto = texto[:-1]
    paginas: list[dict] = []
    for numero, trozo in enumerate(texto.split("\x0c"), start=1):
        limpio = trozo.strip()
        paginas.append({"pagina": numero, "texto": limpio, "chars": len(limpio)})
    return paginas


# --------------------------------------------------------------------------- #
# Comparación de las dos lecturas
# --------------------------------------------------------------------------- #


def _tokens(texto: str) -> list[str]:
    """Tokens normalizados: minúsculas, sin puntuación, ligaduras expandidas."""
    normal = unicodedata.normalize("NFKC", texto).casefold()
    return re.findall(r"[^\W_]+", normal)


def _jaccard(a: list[str], b: list[str]) -> float:
    """Jaccard sobre conjuntos de tokens. Dos páginas vacías coinciden (1.0)."""
    conjunto_a, conjunto_b = set(a), set(b)
    if not conjunto_a and not conjunto_b:
        return 1.0
    return len(conjunto_a & conjunto_b) / len(conjunto_a | conjunto_b)


def _firmas(texto: str) -> list[str]:
    """Identidad de cada línea: sus primeras ``PALABRAS_ORDEN`` palabras."""
    firmas: list[str] = []
    for linea in texto.splitlines():
        tokens = _tokens(linea)
        if tokens:
            firmas.append(" ".join(tokens[:PALABRAS_ORDEN]))
    return firmas


def _orden_lectura(texto_mupdf: str, texto_poppler: str) -> float:
    """Correlación de rangos entre las líneas de las dos lecturas, en [0, 1].

    Se usa tau de Kendall sobre las líneas comunes, identificadas por sus
    primeras palabras. Una lectura en columnas (Poppler -layout) y otra por
    bloques (PyMuPDF) intercalan líneas distintas: la tau cae y el valor se
    acerca a 0. Orden invertido da 0; orden idéntico da 1.
    """
    firmas_a, firmas_b = _firmas(texto_mupdf), _firmas(texto_poppler)
    if not firmas_a and not firmas_b:
        return 1.0
    if not firmas_a or not firmas_b:
        return 0.0
    posicion_a: dict[str, int] = {}
    for indice, firma in enumerate(firmas_a):
        posicion_a.setdefault(firma, indice)
    posicion_b: dict[str, int] = {}
    for indice, firma in enumerate(firmas_b):
        posicion_b.setdefault(firma, indice)
    comunes = sorted(set(posicion_a) & set(posicion_b), key=posicion_a.__getitem__)
    total = len(comunes)
    if total < 2:
        # Con una sola línea común (o ninguna) no hay orden que correlacionar:
        # solo es perfecto si ambas lecturas son idénticas.
        return 1.0 if firmas_a == firmas_b else 0.0
    concordantes = 0
    discordantes = 0
    for i in range(total):
        for j in range(i + 1, total):
            delta_a = posicion_a[comunes[i]] - posicion_a[comunes[j]]
            delta_b = posicion_b[comunes[i]] - posicion_b[comunes[j]]
            if delta_a * delta_b > 0:
                concordantes += 1
            elif delta_a * delta_b < 0:
                discordantes += 1
    tau = (concordantes - discordantes) / (total * (total - 1) / 2)
    return (tau + 1) / 2


def _artefactos(texto: str) -> dict:
    """Cuenta artefactos objetivos de una lectura (sin interpretar contenido)."""
    return {
        "ligaduras": sum(texto.count(ligadura) for ligadura in LIGADURAS),
        "reemplazo": texto.count("\ufffd"),
        "guiones": len(_GUION_FIN_LINEA.findall(texto)),
        "espacios": len(_ESPACIO_PERDIDO.findall(texto)),
    }


def _artefactos_totales(texto_mupdf: str, texto_poppler: str) -> dict:
    """Suma los artefactos de las dos lecturas: si uno está mal, la página está mal."""
    cuenta_mupdf = _artefactos(texto_mupdf)
    cuenta_poppler = _artefactos(texto_poppler)
    totales = {
        clave: cuenta_mupdf[clave] + cuenta_poppler[clave]
        for clave in ("ligaduras", "reemplazo", "guiones", "espacios")
    }
    totales["total"] = sum(totales.values())
    return totales


def _densidad_relativa(caracteres: int, mediana: float) -> float:
    """Caracteres de la página contra la mediana del documento.

    Si la mediana es 0 (documento sin texto), una página con texto vale 1.0 y
    una vacía 0.0: no hay término medio que inventar.
    """
    if mediana > 0:
        return caracteres / mediana
    return 1.0 if caracteres > 0 else 0.0


def _bandera(
    acuerdo: float, orden: float, densidad: float, caracteres: int = 0
) -> tuple[str, str | None]:
    """Bandera de una página y el primer motivo que la disparó.

    La densidad baja no alcanza por sí sola: una página corta es normal si los
    dos motores leyeron lo mismo. Se exige corroboración (acuerdo roto o página
    casi vacía) para declararla ``rota``; si no, queda ``dudosa``.
    """
    if acuerdo < ACUERDO_ROTA:
        return "rota", "acuerdo_roto"
    if densidad < DENSIDAD_ROTA and (
        caracteres < MIN_CARACTERES_ROTA or acuerdo < ACUERDO_MIN
    ):
        return "rota", "densidad_baja"
    if acuerdo < ACUERDO_MIN:
        return "dudosa", "acuerdo_bajo"
    if orden < ORDEN_MIN:
        return "dudosa", "orden_bajo"
    if densidad < DENSIDAD_ROTA:
        return "dudosa", "densidad_baja"
    return "ok", None


def _resumen_motor(texto: str) -> dict:
    """Extracción resumida que se guarda por página y por motor."""
    return {
        "caracteres": len(texto),
        "palabras": len(texto.split()),
        "muestra": texto[:LARGO_MUESTRA],
    }


def _pagina_en(datos: list[dict], indice: int) -> tuple[str, int]:
    """Texto y número de página en ``indice``; página ausente = texto vacío."""
    if indice < len(datos):
        pagina = datos[indice] or {}
        texto = str(pagina.get("texto") or "")
        numero = int(pagina.get("pagina") or indice + 1)
        return texto, numero
    return "", indice + 1


def _contar(paginas: list[dict]) -> dict:
    """Conteo de banderas por página."""
    return {
        "ok": sum(1 for pagina in paginas if pagina["bandera"] == "ok"),
        "dudosas": sum(1 for pagina in paginas if pagina["bandera"] == "dudosa"),
        "rotas": sum(1 for pagina in paginas if pagina["bandera"] == "rota"),
    }


def comparar(paginas_mupdf: list[dict], paginas_poppler: list[dict]) -> dict:
    """Compara dos extracciones del mismo documento, página por página.

    Cada entrada de las listas necesita al menos ``pagina`` y ``texto`` (el
    formato que devuelven ``extraer_pdf`` y ``extraer_poppler``). Se comparan
    por índice hasta la lista más larga; una página presente en un solo motor
    cuenta como texto vacío en el otro y queda ``rota``.

    Devuelve ``{"paginas": [...], "resumen": {"ok", "dudosas", "rotas"}}``. Cada
    página lleva ``acuerdo`` (Jaccard), ``orden`` (tau mapeada a [0, 1]),
    ``artefactos``, ``densidad_rel``, ``bandera`` (``ok``/``dudosa``/``rota``),
    ``motivo`` y las dos extracciones resumidas en ``motores``.
    """
    total = max(len(paginas_mupdf), len(paginas_poppler))
    caracteres_mupdf = [
        len(str((pagina or {}).get("texto") or "")) for pagina in paginas_mupdf
    ]
    mediana = statistics.median(caracteres_mupdf) if caracteres_mupdf else 0.0

    registros: list[dict] = []
    for indice in range(total):
        texto_mupdf, numero = _pagina_en(paginas_mupdf, indice)
        texto_poppler, _ = _pagina_en(paginas_poppler, indice)
        faltante = None
        if indice >= len(paginas_mupdf):
            faltante = "mupdf"
        elif indice >= len(paginas_poppler):
            faltante = "poppler"

        acuerdo = _jaccard(_tokens(texto_mupdf), _tokens(texto_poppler))
        orden = _orden_lectura(texto_mupdf, texto_poppler)
        densidad = _densidad_relativa(len(texto_mupdf), mediana)
        bandera, motivo = _bandera(acuerdo, orden, densidad, len(texto_mupdf))
        if faltante is not None:
            motivo = f"pagina_faltante_{faltante}"

        registros.append(
            {
                "pagina": numero,
                "acuerdo": round(acuerdo, 4),
                "orden": round(orden, 4),
                "artefactos": _artefactos_totales(texto_mupdf, texto_poppler),
                "densidad_rel": round(densidad, 4),
                "bandera": bandera,
                "motivo": motivo,
                "motores": {
                    "mupdf": _resumen_motor(texto_mupdf),
                    "poppler": _resumen_motor(texto_poppler),
                },
            }
        )
    return {"paginas": registros, "resumen": _contar(registros)}


# --------------------------------------------------------------------------- #
# DOCX: reflow entre el paquete y el PDF convertido
# --------------------------------------------------------------------------- #


def _texto_docx(archivo: Path) -> str:
    """Texto del paquete DOCX (``word/document.xml``), párrafo por línea.

    No interpreta estilos ni tablas: solo junta ``w:t``, ``w:tab`` y los
    cortes ``w:br``/``w:cr``. Es el texto que el documento *declara*, antes de
    que LibreOffice lo pagine.
    """
    try:
        with zipfile.ZipFile(archivo) as paquete:
            raiz = ElementTree.fromstring(paquete.read("word/document.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise FidelidadNoDisponible(
            f"no se pudo leer el paquete de {Path(archivo).name}: {exc}"
        ) from exc

    parrafos: list[str] = []
    for parrafo in raiz.iter(_W + "p"):
        trozos: list[str] = []
        for elemento in parrafo.iter():
            if elemento.tag == _W + "t":
                trozos.append(elemento.text or "")
            elif elemento.tag == _W + "tab":
                trozos.append("\t")
            elif elemento.tag in (_W + "br", _W + "cr"):
                trozos.append("\n")
        texto = "".join(trozos).strip()
        if texto:
            parrafos.append(texto)
    return "\n".join(parrafos)


def _reunir_guiones(texto: str) -> str:
    """Reconstruye palabras cortadas por guion al final de línea.

    ``comuni-\\ncación`` -> ``comunicación`` cuando la línea siguiente sigue en
    minúscula: es la heurística estándar de des-guionado. Así los tokens del
    PDF coinciden con los del paquete DOCX, donde la palabra nunca se partió.
    Un guion seguido de mayúscula se deja como está (separador, no corte).
    """
    return re.sub(r"(?<=\w)-[ \t]*\r?\n[ \t]*(?=[a-záéíóúñü])", "", texto)


def _texto_odt(archivo: Path) -> str:
    """Texto del paquete ODT (``content.xml``), párrafo por línea.

    Igual que en DOCX, es el texto que el documento *declara*, antes de que
    LibreOffice lo pagine. Se juntan ``text:p`` y ``text:h`` con su contenido
    (incluidos ``text:span``), sin interpretar estilos ni tablas.
    """
    try:
        with zipfile.ZipFile(archivo) as paquete:
            raiz = ElementTree.fromstring(paquete.read("content.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise FidelidadNoDisponible(
            f"no se pudo leer el paquete de {Path(archivo).name}: {exc}"
        ) from exc

    parrafos: list[str] = []
    for elemento in raiz.iter():
        if elemento.tag not in (_ODT + "p", _ODT + "h"):
            continue
        texto = "".join(elemento.itertext()).strip()
        if texto:
            parrafos.append(texto)
    return "\n".join(parrafos)


def _texto_paquete(archivo: Path) -> str:
    """Texto declarado por el paquete del documento, según su formato."""
    if archivo.suffix.lower() == ".docx":
        return _texto_docx(archivo)
    if archivo.suffix.lower() == ".odt":
        return _texto_odt(archivo)
    raise FidelidadNoDisponible(
        f"{archivo.name}: no hay paquete legible para {archivo.suffix or 'sin extensión'}"
    )


def reflow_paquete(archivo: Path, pdf_convertido: Path) -> dict:
    """Compara el texto del paquete con el del PDF que generó LibreOffice.

    Solo aplica a los formatos cuyo paquete se puede leer (DOCX y ODT). Para
    el resto (RTF, PPT/PPTX, XLS/XLSX, ODP, ODS, DOC binario) no hay paquete
    legible: ``reflow`` es ``None`` con ``motivo: "sin_paquete_legible"``, y el
    documento se evalúa sobre el PDF convertido sin exigir paquete.

    Convertir a PDF reescribe el flujo. Si las dos lecturas no coinciden
    (``acuerdo < UMBRAL_REFLOW``), la paginación del PDF no es la del
    documento original y no se puede afirmar nada sobre páginas: ``reflow`` es
    ``True`` aunque el texto esté completo (§11.3).
    """
    archivo = Path(archivo)
    pdf_convertido = Path(pdf_convertido)
    if archivo.suffix.lower() not in (".docx", ".odt"):
        return {
            "reflow": None,
            "acuerdo": None,
            "umbral": UMBRAL_REFLOW,
            "motivo": "sin_paquete_legible",
            "pdf": pdf_convertido.name,
        }
    texto_paquete = _texto_paquete(archivo)
    texto_pdf = "\n".join(
        str(pagina.get("texto") or "") for pagina in extraer_pdf(pdf_convertido)
    )
    acuerdo = _jaccard(
        _tokens(_reunir_guiones(texto_paquete)),
        _tokens(_reunir_guiones(texto_pdf)),
    )
    resultado = {
        "reflow": acuerdo < UMBRAL_REFLOW,
        "acuerdo": round(acuerdo, 4),
        "umbral": UMBRAL_REFLOW,
        "caracteres_paquete": len(texto_paquete),
        "caracteres_pdf": len(texto_pdf),
        "pdf": pdf_convertido.name,
    }
    if archivo.suffix.lower() == ".docx":
        # Compatibilidad con el contrato DOCX previo.
        resultado["caracteres_docx"] = len(texto_paquete)
    return resultado


def reflow_docx(archivo_docx: Path, pdf_convertido: Path) -> dict:
    """Compatibilidad: reflow contra el paquete (DOCX u ODT)."""
    return reflow_paquete(archivo_docx, pdf_convertido)


# --------------------------------------------------------------------------- #
# Evaluación de una fuente y artefacto
# --------------------------------------------------------------------------- #


def _bandera_documento(paginas: list[dict], resumen: dict, reflow: dict | None) -> str:
    """Bandera del documento entero, derivada de sus páginas y del reflow."""
    if resumen["rotas"]:
        return "rota"
    if resumen["dudosas"]:
        return "dudosa"
    if reflow is not None and reflow.get("reflow") is not False:
        # True (reflow detectado) o None (no se pudo comparar): nunca ok.
        return "dudosa"
    if not paginas:
        return "dudosa"
    return "ok"


def _evaluar_pdf(archivo: Path) -> dict:
    """Extracción dual y comparación de un PDF."""
    comparacion = comparar(extraer_pdf(archivo), extraer_poppler(archivo))
    paginas = comparacion["paginas"]
    resumen = comparacion["resumen"]
    return {
        "fuente": archivo.name,
        "tipo": "pdf",
        "paginas": paginas,
        "resumen": resumen,
        "bandera": _bandera_documento(paginas, resumen, None),
    }


def _pdf_convertido(archivo: Path) -> Path | None:
    """Busca el PDF que LibreOffice generó al lado del original de oficina.

    La CLI mueve el original a ``raw/originales/`` y deja el PDF en ``raw/``,
    así que se miran los dos directorios.
    """
    for carpeta in (archivo.parent, archivo.parent.parent):
        candidato = carpeta / f"{archivo.stem}.pdf"
        if candidato.exists():
            return candidato
    return None


def evaluar_fuente(archivo: Path) -> dict:
    """Evalúa si la conversión a texto rompió una fuente, antes de parsearla.

    - ``.pdf``: extracción dual (PyMuPDF y Poppler) y comparación página a
      página con ``comparar``.
    - ``.docx``/``.odt``: se compara el texto del paquete con el PDF convertido
      (``reflow_paquete``) y además se mide la extracción dual de ese PDF. Si
      hay reflow, ninguna página puede quedar ``ok``: las que estaban ``ok``
      pasan a ``dudosa`` con motivo ``reflow_docx``.
    - Resto de convertibles (``.doc``, ``.rtf``, ``.ppt/.pptx``, ``.xls/.xlsx``,
      ``.odp``, ``.ods``): se mide el PDF convertido sin exigir paquete;
      ``reflow`` es ``None`` con motivo ``sin_paquete_legible``.
    - Sin PDF convertido: no se puede afirmar nada sobre páginas; el documento
      queda ``dudosa`` con motivo ``sin_pdf_convertido``.

    Devuelve ``{"fuente", "tipo", "paginas", "resumen", "bandera"}`` y, para
    los convertibles con PDF, además ``"pdf"`` y ``"reflow"``.

    **Integración con el gate (ola siguiente, NO implementada acá):** ``parse``
    deberá leer ``work/fidelidad.json`` y, cuando ``resumen.dudosas > 0`` (o
    ``bandera == "dudosa"``), agregar el hallazgo ``extraccion_dudosa`` con la
    página y la métrica que lo motivó (``acuerdo_bajo``, ``orden_bajo``,
    ``reflow_docx``, ...). Con ``rotas`` se detiene el parseo. Este módulo no
    toca ``parse.py`` ni ``extracted.json``.
    """
    archivo = Path(archivo)
    sufijo = archivo.suffix.lower()

    if sufijo == ".pdf":
        return _evaluar_pdf(archivo)

    if es_convertible(sufijo):
        pdf = _pdf_convertido(archivo)
        if pdf is None:
            return {
                "fuente": archivo.name,
                "tipo": sufijo.lstrip("."),
                "paginas": [],
                "resumen": {"ok": 0, "dudosas": 0, "rotas": 0},
                "reflow": {
                    "reflow": None,
                    "acuerdo": None,
                    "umbral": UMBRAL_REFLOW,
                    "motivo": "sin_pdf_convertido",
                },
                "bandera": "dudosa",
                "motivo": "sin_pdf_convertido",
            }
        reflow = reflow_paquete(archivo, pdf)
        informe = _evaluar_pdf(pdf)
        informe["fuente"] = archivo.name
        informe["tipo"] = sufijo.lstrip(".")
        informe["pdf"] = pdf.name
        informe["reflow"] = reflow
        if reflow.get("reflow"):
            for pagina in informe["paginas"]:
                if pagina["bandera"] == "ok":
                    pagina["bandera"] = "dudosa"
                    pagina["motivo"] = "reflow_docx"
            informe["resumen"] = _contar(informe["paginas"])
        # El reflow solo se exige donde hay paquete legible (.docx/.odt). Un
        # .pptx/.xls/.rtf convertido se juzga por su PDF, sin paquete.
        con_paquete = sufijo in (".docx", ".odt")
        informe["bandera"] = _bandera_documento(
            informe["paginas"], informe["resumen"], reflow if con_paquete else None
        )
        return informe

    return {
        "fuente": archivo.name,
        "tipo": sufijo.lstrip(".") or "desconocido",
        "paginas": [],
        "resumen": {"ok": 0, "dudosas": 0, "rotas": 0},
        "bandera": "dudosa",
        "motivo": "formato_sin_evaluar",
    }


def guardar_fidelidad(
    ruta: Path, evaluaciones: list[dict], fecha: str | None = None
) -> Path:
    """Escribe ``work/fidelidad.json`` con las evaluaciones y sus totales.

    ``ruta`` es la carpeta del proyecto. ``resumen`` cuenta páginas
    (``ok``/``dudosas``/``rotas``) y ``documentos`` cuenta fuentes enteras, para
    que un DOCX sin PDF convertible —sin páginas— no desaparezca del informe.
    ``fecha`` se puede fijar para que la salida sea reproducible en tests; si
    no, se usa UTC en formato ISO. Devuelve la ruta escrita.
    """
    evaluaciones = list(evaluaciones)
    resumen = {
        clave: sum(int(evaluacion.get("resumen", {}).get(clave, 0)) for evaluacion in evaluaciones)
        for clave in ("ok", "dudosas", "rotas")
    }
    documentos = {
        clave: sum(
            1 for evaluacion in evaluaciones if evaluacion.get("bandera") == clave
        )
        for clave in ("ok", "dudosa", "rota")
    }
    informe = {
        "fuentes": evaluaciones,
        "resumen": resumen,
        "documentos": documentos,
        "version": FIDELIDAD_VERSION,
        "fecha": fecha or datetime.now(UTC).isoformat(timespec="seconds"),
    }
    destino = Path(ruta) / "work" / "fidelidad.json"
    escribir_json(destino, informe)
    return destino
