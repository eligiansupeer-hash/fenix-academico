"""Señales de forma y la neurona determinista de la ingesta.

El parser recibe texto plano. Estas señales recuperan lo que la extracción
tiraba: tamaño relativo, negrita, mayúsculas, sangría, posición. El puntaje es
**lineal y legible**: ``sigmoide(sesgo + Σ peso·feature)``. No hay aprendizaje
en runtime; los pesos viven en ``profiles/pesos.json`` y se calibran offline.

Cuatro árboles binarios comparten features pero no umbrales:

- ``contenedor``: ¿abre una unidad?
- ``punto``: ¿abre un ítem numerado o con viñeta?
- ``cita``: ¿es entrada o continuación de bibliografía?
- ``ruido``: ¿es pie de página, encabezado repetido o membrete?

Cuando dos discrepan gana el de mayor margen sobre su umbral. Si ninguno lo
supera, la línea es ``cuerpo``. Cada decisión devuelve sus evidencias: el par
feature/peso que la empujó, para poder auditar el error hasta el peso.
"""

from __future__ import annotations

import json
import math
import os
import re
import statistics
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Vocabulario congelado del parser: no se reimplementa lo que el motor mide.
from .parse import (
    _CONECTORES_ENTRADA,
    _VINETA_LINEA,
    CONTENEDORES,
    _inicia_autor_con_anio,
    normalizar,
)

__all__ = [
    "CLASES",
    "CLASE_CUERPO",
    "CLASES_SALIDA",
    "FEATURES",
    "PesosInvalidos",
    "RUTA_PESOS",
    "cargar_pesos",
    "clasificar",
    "contexto_de_lineas",
    "features",
    "guardar_pesos",
    "puntuar",
    "serializar_pesos",
    "validar_pesos",
]

CLASES = ("contenedor", "punto", "cita", "ruido")
CLASE_CUERPO = "cuerpo"
CLASES_SALIDA = (*CLASES, CLASE_CUERPO)

# Las doce señales del diseño §9.1 más ocho que §9.2 exige como evidencia de
# los árboles de cita y ruido. Todas se documentan en pesos.json.
FEATURES = (
    "tamano_rel",
    "negrita",
    "mayusculas",
    "sangria",
    "largo",
    "numeral",
    "vineta",
    "termina_conector",
    "dos_puntos",
    "espacio_previo",
    "rotulo",
    "seccion",
    "en_bibliografia",
    "posicion_rel",
    "autor_anio",
    "rango_paginas",
    "editorial",
    "repetido",
    "borde",
    "numero_pagina",
)

CLAVES_PESOS = frozenset({"version", "clases", "documentacion", "provenance"})
CLAVES_MODELO = frozenset({"umbral", "sesgo", "pesos"})
CLAVES_PROVENANCE = frozenset({"calibrado", "fecha", "documentos", "f1", "commit_parser"})

RUTA_PESOS = Path(__file__).resolve().parents[2] / "profiles" / "pesos.json"


class PesosInvalidos(ValueError):
    """``pesos.json`` no cumple el esquema o no se puede auditar."""


# ------------------------------------------------------------------ features

# Escalas: cada feature vale O(1..3) para que un peso se lea como "cuánto suma
# una unidad de esta señal", sin números de seis cifras.
_SANGRIA_POR_UNIDAD = 12.0  # puntos tipográficos por unidad de sangría
_LARGO_POR_UNIDAD = 80.0  # caracteres por unidad de largo
_ESPACIO_POR_UNIDAD = 12.0  # puntos de aire extra por unidad
_ALTURA_LINEA = 1.2  # alto aproximado de una línea, en múltiplos del cuerpo

_ROTULOS: tuple[str, ...] = tuple(
    sorted(
        {
            normalizar(nombre)
            for spec in CONTENEDORES
            for nombre in (spec.nombre, *spec.alias)
        },
        key=lambda rotulo: (-len(rotulo), rotulo),
    )
)
_SECCIONES: tuple[str, ...] = tuple(
    sorted(
        {
            "bibliografia",
            "bibliografia obligatoria",
            "bibliografia general",
            "bibliografia especifica",
            "bibliografia complementaria",
            "bibliografia basica",
            "referencias",
            "referencias bibliograficas",
            "contenidos",
            "contenidos minimos",
            "objetivos",
            "objetivos generales",
            "objetivos especificos",
            "programa",
            "fundamentacion",
            "metodologia",
            "evaluacion",
            "cronograma",
            "presentacion",
            "introduccion",
        },
        key=lambda rotulo: (-len(rotulo), rotulo),
    )
)
_ROTULOS_PREFIJO = tuple(_ROTULOS)
_SECCIONES_PREFIJO = tuple(_SECCIONES)
_BORDE_ROTULO = set(" :.-–—0123456789")

_NUMERAL_SUELTO = re.compile(r"^\s*(?:\d{1,3}(?:\.\d{1,3})*|[IVXLCDM]{1,6})\s*[.)\-–—:]?\s*$")
_NUMERAL_DECIMAL = re.compile(r"^\s*\d{1,3}(?:\.\d{1,3})*(?:[.)\-–—:]+\s*|\s+)\S")
_NUMERAL_ROMANO = re.compile(r"^\s*[IVXLCDM]{1,6}(?:[.)\-–—:]+\s*|\s+(?=[A-ZÁÉÍÓÚÑ]))\S?")
_NUMERAL_LETRA = re.compile(r"^\s*[A-Za-z][.)]\s+\S")
_NUMERAL_ORDINAL = re.compile(
    r"^\s*(?:PRIMER[OA]?|SEGUND[OA]|TERCER[OA]?|CUART[OA]|QUINT[OA]|SEXT[OA]"
    r"|S[EÉ]PTIM[OA]|OCTAV[OA]|NOVEN[OA]|D[EÉ]CIM[OA])\b",
    re.IGNORECASE,
)
_RANGO_PAGINAS = re.compile(r"\b(?:pp?\.?\s*)?\d{1,4}\s*[-–—]\s*\d{1,4}\b")
_NUMERO_PAGINA = re.compile(r"^\s*\d{1,3}\s*$")
_EDITORIAL = re.compile(
    r"\b(?:editorial|ediciones|imprenta|publisher|ed\.|s\.a\.|grupo\s+editor)\b",
    re.IGNORECASE,
)


def _numero(valor: object, defecto: float = 0.0) -> float:
    try:
        numero = float(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return defecto
    return numero if math.isfinite(numero) else defecto


def _abre_con(texto_normalizado: str, rotulos: tuple[str, ...]) -> bool:
    """¿La línea abre con un rótulo de la lista seguido de límite de palabra?"""
    for rotulo in rotulos:
        if texto_normalizado == rotulo:
            return True
        if not texto_normalizado.startswith(rotulo):
            continue
        siguiente = texto_normalizado[len(rotulo) : len(rotulo) + 1]
        if not siguiente or siguiente in _BORDE_ROTULO:
            return True
    return False


def _es_rotulo(texto_normalizado: str) -> bool:
    """¿Abre con un rótulo de contenedor (UNIDAD, BOLILLA, EJE...)?

    No incluye rótulos administrativos (BIBLIOGRAFÍA, CONTENIDOS): esos son
    secciones, no unidades, y mezclarlos volvía inútil la señal.
    """
    return _abre_con(texto_normalizado, _ROTULOS_PREFIJO)


def _es_seccion(texto_normalizado: str) -> bool:
    return _abre_con(texto_normalizado, _SECCIONES_PREFIJO)


_NUMERACION_INICIAL = re.compile(r"^(?:\d{1,3}(?:\s+\d{1,3})*|[ivxlcdm]{1,6}|[a-z])\s+")
_BIBLIOGRAFIA_INICIO = re.compile(r"^(?:bibliografia|referencias)(?:\s|$)")
_SECCION_CIERRE = re.compile(
    r"^(?:cronograma|evaluacion|metodologia|objetivos|contenidos|fundamentacion"
    r"|programa|presentacion|introduccion|regimen|acreditacion|anexo|apendice"
    r"|insercion|coordinacion|correlatividades|modalidad|propuesta|carga\s+horaria"
    r"|sistema\s+de\s+evaluacion)(?:\s|$)"
)


def _sin_numeracion(texto_normalizado: str) -> str:
    return _NUMERACION_INICIAL.sub("", texto_normalizado, count=1)


def _abre_bibliografia(texto_normalizado: str) -> bool:
    return bool(_BIBLIOGRAFIA_INICIO.match(_sin_numeracion(texto_normalizado)))


def _cierra_bibliografia(texto: str, texto_normalizado: str) -> bool:
    """Cierra la bibliografía un rótulo administrativo con forma de encabezado.

    La forma importa: una oración que empieza con «metodología» o una cita que
    empieza con «Capítulo 1» no cierra la sección. El parser aplica la misma
    regla en ``es_cierre_bibliografia``.
    """
    if not _SECCION_CIERRE.match(_sin_numeracion(texto_normalizado)):
        return False
    letras = [caracter for caracter in texto if caracter.isalpha()]
    if letras and all(caracter.isupper() for caracter in letras):
        return True
    if texto.rstrip().endswith(":"):
        return True
    return len(texto.split()) <= 6


def _numeral(texto: str) -> float:
    if _NUMERAL_DECIMAL.match(texto) or _NUMERAL_SUELTO.match(texto):
        return 1.0
    if _NUMERAL_ROMANO.match(texto):
        return 0.6
    if _NUMERAL_LETRA.match(texto):
        return 0.7
    if _NUMERAL_ORDINAL.match(texto):
        return 0.7
    return 0.0


def features(
    linea: Mapping[str, Any], contexto: Mapping[str, Any] | None = None
) -> dict[str, float]:
    """Señales de forma de una línea, todas flotantes y acotadas.

    ``contexto`` lo arma :func:`contexto_de_lineas` y aporta el cuerpo de la
    página, el salto mediano, la línea previa y la repetición. Sin contexto las
    señales relativas caen a valores neutros (cuerpo 11 pt, sin línea previa).
    """
    ctx = contexto or {}
    texto = str(linea.get("texto") or "").strip()
    tamano = _numero(linea.get("tamano"))
    cuerpo = _numero(ctx.get("cuerpo"), 11.0) or 11.0
    alto = _numero(ctx.get("alto_pagina"), 792.0) or 792.0
    y0 = _numero(linea.get("y0"))

    if tamano > 0:
        tamano_rel = min(max(tamano / cuerpo, 0.0), 3.0)
    else:
        tamano_rel = 1.0

    letras = [caracter for caracter in texto if caracter.isalpha()]
    mayusculas = (
        sum(1 for caracter in letras if caracter.isupper()) / len(letras) if letras else 0.0
    )

    # Aire vertical antes de la línea: lo que excede el avance mediano de la
    # página. Un salto de página no cuenta (la línea previa no viaja en el
    # contexto de otra página).
    previo = ctx.get("previo")
    espacio_previo = 0.0
    if isinstance(previo, Mapping):
        salto = y0 - _numero(previo.get("y0"))
        salto_mediano = _numero(
            ctx.get("salto_mediano"), _ALTURA_LINEA * _numero(previo.get("tamano"), cuerpo)
        )
        espacio_previo = min(max(salto - salto_mediano, 0.0), 4 * _ESPACIO_POR_UNIDAD)
        espacio_previo = espacio_previo / _ESPACIO_POR_UNIDAD

    posicion_rel = min(max(y0 / alto, 0.0), 1.0) if alto else 0.0
    ultima = texto.rstrip().split()[-1].lower().strip(".,;:()[]{}'\"»”") if texto else ""
    normal = normalizar(texto)

    return {
        "tamano_rel": tamano_rel,
        "negrita": min(max(_numero(linea.get("negrita")), 0.0), 1.0),
        "mayusculas": mayusculas,
        "sangria": min(max(_numero(linea.get("sangria")), 0.0), 72.0) / _SANGRIA_POR_UNIDAD,
        "largo": min(len(texto), 240) / _LARGO_POR_UNIDAD,
        "numeral": _numeral(texto),
        "vineta": 1.0 if bool(linea.get("es_vineta")) or _VINETA_LINEA.match(texto) else 0.0,
        "termina_conector": 1.0 if ultima and ultima in _CONECTORES_ENTRADA else 0.0,
        "dos_puntos": 1.0 if texto.rstrip().endswith(":") else 0.0,
        "espacio_previo": espacio_previo,
        "rotulo": 1.0 if _es_rotulo(normal) else 0.0,
        "seccion": 1.0 if _es_seccion(normal) else 0.0,
        "en_bibliografia": 1.0 if _numero(ctx.get("en_bibliografia")) >= 1.0 else 0.0,
        "posicion_rel": posicion_rel,
        "autor_anio": 1.0 if _inicia_autor_con_anio(texto) else 0.0,
        "rango_paginas": 1.0 if _RANGO_PAGINAS.search(texto) else 0.0,
        "editorial": 1.0 if _EDITORIAL.search(texto) else 0.0,
        "repetido": 1.0 if _numero(ctx.get("repetido")) >= 1.0 else 0.0,
        "borde": 1.0 if _numero(ctx.get("borde")) >= 1.0 else 0.0,
        "numero_pagina": 1.0 if _NUMERO_PAGINA.match(texto) else 0.0,
    }


# ------------------------------------------------------------------- contexto

_CLAVE_REPETICION = re.compile(r"[^0-9a-záéíóúñü ]+")


def _pagina(linea: Mapping[str, Any]) -> int:
    return int(_numero(linea.get("pagina"), 0))


def _clave_repetible(texto: str) -> str:
    normal = _CLAVE_REPETICION.sub(" ", normalizar(texto))
    return re.sub(r"\s+", " ", normal).strip()


def contexto_de_lineas(lineas: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Contexto por línea: cuerpo y salto de su página, previa, borde y repetición.

    La repetición se mide por texto normalizado en páginas distintas (un
    encabezado o pie se repite; un título real no). La línea que aparece en
    tres páginas o más es ``repetido``.
    """
    por_pagina: dict[int, list[int]] = {}
    for posicion, linea in enumerate(lineas):
        por_pagina.setdefault(_pagina(linea), []).append(posicion)

    paginas_por_clave: dict[str, set[int]] = {}
    for linea in lineas:
        texto = str(linea.get("texto") or "")
        clave = _clave_repetible(texto)
        if 4 <= len(clave) <= 80:
            paginas_por_clave.setdefault(clave, set()).add(_pagina(linea))

    contextos: list[dict[str, Any]] = [{} for _ in lineas]
    for indices in por_pagina.values():
        tamanos = [
            tamano
            for indice in indices
            if (tamano := _numero(lineas[indice].get("tamano"))) > 0
        ]
        cuerpo = statistics.median(tamanos) if tamanos else 11.0
        saltos = []
        for anterior, actual in zip(indices, indices[1:], strict=False):
            salto = _numero(lineas[actual].get("y0")) - _numero(lineas[anterior].get("y0"))
            if salto > 0:
                saltos.append(salto)
        salto_mediano = statistics.median(saltos) if saltos else _ALTURA_LINEA * cuerpo
        alto = next(
            (
                _numero(lineas[indice].get("alto_pagina"))
                for indice in indices
                if _numero(lineas[indice].get("alto_pagina")) > 0
            ),
            792.0,
        )
        for posicion, indice in enumerate(indices):
            linea = lineas[indice]
            y0 = _numero(linea.get("y0"))
            clave = _clave_repetible(str(linea.get("texto") or ""))
            repetido = len(paginas_por_clave.get(clave, ())) >= 3
            contextos[indice] = {
                "cuerpo": cuerpo,
                "salto_mediano": salto_mediano,
                "alto_pagina": alto,
                "previo": lineas[indices[posicion - 1]] if posicion else None,
                "borde": 1.0 if alto and (y0 < 0.10 * alto or y0 > 0.90 * alto) else 0.0,
                "repetido": 1.0 if repetido else 0.0,
            }

    # Estado de sección: la línea está dentro de una bibliografía abierta por
    # su rótulo y no cerrada por el rótulo de la sección siguiente. Es contexto
    # del documento, no forma de la línea, pero es la única señal que distingue
    # una entrada de cita de una oración cualquiera.
    en_bibliografia = 0.0
    for posicion, linea in enumerate(lineas):
        texto = str(linea.get("texto") or "")
        normal = normalizar(texto)
        if _abre_bibliografia(normal):
            en_bibliografia = 1.0
        elif _cierra_bibliografia(texto, normal):
            en_bibliografia = 0.0
        contextos[posicion]["en_bibliografia"] = en_bibliografia
    return contextos


# --------------------------------------------------------------------- puntaje


def _sigmoide(z: float) -> float:
    """Sigmoide numéricamente estable (sin overflow en |z| grande)."""
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    ex = math.exp(z)
    return ex / (1.0 + ex)


def puntuar(features: Mapping[str, float], pesos: Mapping[str, Any], clase: str) -> float:
    """Probabilidad de que la línea pertenezca a ``clase`` (sigmoide lineal)."""
    modelos = pesos.get("clases") or {}
    if clase not in modelos:
        raise PesosInvalidos(f"clase desconocida: {clase!r}")
    modelo = modelos[clase]
    z = _numero(modelo.get("sesgo"))
    for nombre, peso in (modelo.get("pesos") or {}).items():
        z += _numero(peso) * _numero(features.get(nombre))
    return _sigmoide(z)


def _evidencias(
    valores: Mapping[str, float], pesos: Mapping[str, Any], clase: str, limite: int = 3
) -> list[str]:
    aportes = []
    for nombre, peso in ((pesos.get("clases") or {}).get(clase, {}).get("pesos") or {}).items():
        aporte = _numero(peso) * _numero(valores.get(nombre))
        if abs(aporte) >= 0.01:
            aportes.append((abs(aporte), nombre, _numero(peso), _numero(valores.get(nombre))))
    aportes.sort(key=lambda item: (-item[0], item[1]))
    return [
        f"{nombre}={valor:.2f} × w={peso:+.2f} = {peso * valor:+.2f}"
        for _, nombre, peso, valor in aportes[:limite]
    ]


def clasificar(
    lineas: list[Mapping[str, Any]], pesos: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Corre los cuatro árboles y resuelve por margen sobre umbral.

    Devuelve, por línea, ``indice``, ``clase``, ``score`` (probabilidad de la
    clase elegida), ``margen`` (score menos el umbral del árbol) y
    ``evidencias`` (los tres aportes de mayor peso absoluto). Si ningún árbol
    supera su umbral, ``clase`` es ``cuerpo`` y el margen es negativo.
    """
    contextos = contexto_de_lineas(lineas)
    modelos = pesos.get("clases") or {}
    salida: list[dict[str, Any]] = []
    for posicion, linea in enumerate(lineas):
        valores = features(linea, contextos[posicion])
        probabilidades = {clase: puntuar(valores, pesos, clase) for clase in CLASES}
        margenes = {
            clase: probabilidades[clase] - _numero(modelos[clase].get("umbral"))
            for clase in CLASES
        }
        elegida = max(CLASES, key=lambda clase: margenes[clase])
        if margenes[elegida] <= 0:
            clase = CLASE_CUERPO
            evidencias = ["ningún árbol supera su umbral"]
        else:
            clase = elegida
            evidencias = _evidencias(valores, pesos, clase)
        indice = linea.get("indice")
        salida.append(
            {
                "indice": int(indice) if indice is not None else posicion,
                "clase": clase,
                "score": round(probabilidades[elegida], 4),
                "margen": round(margenes[elegida], 4),
                "evidencias": evidencias,
            }
        )
    return salida


# ------------------------------------------------------------------ validación


def _validar_modelo(clase: str, modelo: object) -> None:
    if not isinstance(modelo, dict):
        raise PesosInvalidos(f"{clase}: el modelo debe ser un objeto JSON")
    faltantes = CLAVES_MODELO - set(modelo)
    if faltantes:
        raise PesosInvalidos(f"{clase}: faltan claves {sorted(faltantes)}")
    desconocidas = set(modelo) - CLAVES_MODELO
    if desconocidas:
        raise PesosInvalidos(f"{clase}: claves desconocidas {sorted(desconocidas)}")
    umbral = _numero(modelo["umbral"], -1.0)
    if not 0.0 < umbral < 1.0:
        raise PesosInvalidos(f"{clase}: umbral fuera de (0, 1): {modelo['umbral']!r}")
    if not isinstance(modelo["sesgo"], (int, float)) or not math.isfinite(float(modelo["sesgo"])):
        raise PesosInvalidos(f"{clase}: sesgo no numérico")
    pesos = modelo["pesos"]
    if not isinstance(pesos, dict):
        raise PesosInvalidos(f"{clase}: 'pesos' debe ser un objeto")
    for nombre, peso in pesos.items():
        if nombre not in FEATURES:
            raise PesosInvalidos(f"{clase}: feature desconocida {nombre!r}")
        if not isinstance(peso, (int, float)) or not math.isfinite(float(peso)):
            raise PesosInvalidos(f"{clase}: peso no numérico en {nombre!r}")


def validar_pesos(datos: object) -> dict[str, Any]:
    """Valida el esquema completo y devuelve los datos (sin copiarlos)."""
    if not isinstance(datos, dict):
        raise PesosInvalidos("pesos.json debe ser un objeto JSON")
    faltantes = CLAVES_PESOS - set(datos)
    if faltantes:
        raise PesosInvalidos(f"faltan claves obligatorias: {sorted(faltantes)}")
    desconocidas = set(datos) - CLAVES_PESOS
    if desconocidas:
        raise PesosInvalidos(f"claves desconocidas: {sorted(desconocidas)}")
    version = datos["version"]
    if not isinstance(version, int) or version < 1:
        raise PesosInvalidos("'version' debe ser un entero >= 1")

    clases = datos["clases"]
    if not isinstance(clases, dict):
        raise PesosInvalidos("'clases' debe ser un objeto")
    if set(clases) != set(CLASES):
        raise PesosInvalidos(f"'clases' debe declarar exactamente {list(CLASES)}")
    for clase in CLASES:
        _validar_modelo(clase, clases[clase])

    documentacion = datos["documentacion"]
    if not isinstance(documentacion, dict):
        raise PesosInvalidos("'documentacion' debe ser un objeto")
    for nombre in FEATURES:
        texto = documentacion.get(nombre)
        if not isinstance(texto, str) or not texto.strip():
            raise PesosInvalidos(f"'documentacion' falta o está vacía para {nombre!r}")
    extras = set(documentacion) - set(FEATURES)
    if extras:
        raise PesosInvalidos(f"'documentacion' documenta features inexistentes: {sorted(extras)}")

    provenance = datos["provenance"]
    if not isinstance(provenance, dict):
        raise PesosInvalidos("'provenance' es obligatoria")
    faltantes = CLAVES_PROVENANCE - set(provenance)
    if faltantes:
        raise PesosInvalidos(f"'provenance' incompleta: faltan {sorted(faltantes)}")
    if not isinstance(provenance["calibrado"], bool):
        raise PesosInvalidos("'provenance.calibrado' debe ser booleano")
    if not isinstance(provenance["fecha"], str) or not provenance["fecha"].strip():
        raise PesosInvalidos("'provenance.fecha' debe ser una fecha no vacía")
    if not isinstance(provenance["documentos"], list):
        raise PesosInvalidos("'provenance.documentos' debe ser una lista")
    if not isinstance(provenance["f1"], dict):
        raise PesosInvalidos("'provenance.f1' debe ser un objeto clase -> F1")
    for clase, valor in provenance["f1"].items():
        if clase not in CLASES_SALIDA:
            raise PesosInvalidos(f"'provenance.f1' tiene una clase desconocida: {clase!r}")
        if not isinstance(valor, (int, float)) or not 0.0 <= float(valor) <= 1.0:
            raise PesosInvalidos(f"'provenance.f1.{clase}' debe estar en [0, 1]")
    if not isinstance(provenance["commit_parser"], str) or not provenance["commit_parser"]:
        raise PesosInvalidos("'provenance.commit_parser' debe ser un commit no vacío")
    return datos


def cargar_pesos(ruta: str | Path | None = None) -> dict[str, Any]:
    """Lee y valida ``profiles/pesos.json`` (o la ruta indicada)."""
    destino = Path(ruta) if ruta is not None else RUTA_PESOS
    try:
        datos = json.loads(destino.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise PesosInvalidos(f"no existe el archivo de pesos: {destino}") from error
    except json.JSONDecodeError as error:
        raise PesosInvalidos(f"JSON inválido en {destino}: {error}") from error
    return validar_pesos(datos)


def serializar_pesos(pesos: Mapping[str, Any]) -> str:
    """JSON estable: mismo contenido -> mismo texto, claves ordenadas."""
    validar_pesos(dict(pesos))
    return json.dumps(pesos, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def guardar_pesos(ruta: str | Path, pesos: Mapping[str, Any]) -> Path:
    """Valida y escribe de forma atómica. Nunca deja un JSON a medio escribir."""
    texto = serializar_pesos(pesos)
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, destino)
    return destino
