"""Aprendizaje sin LLM: inducir un perfil de formato desde correcciones humanas.

El motor determinista no cambia (``parse.py`` está congelado en
``parser-2026-12-12.9``). Lo que se aprende acá es **de dónde saca el
conocimiento del formato**: de un perfil declarativo, no de una rama de código.

El ciclo es offline y sin modelo de lenguaje (§10.3 y §10.4 de
``docs/ARQUITECTURA_INGESTA.md``):

1. ``inducir_perfil`` lee las filas que la humana corrigió y generaliza
   *predicado + reglas* con soporte y evidencia por regla.
2. ``reproducir`` aplica ese perfil a las líneas con un decodificador mínimo
   propio (no importa ``estructurar.py``: puede no existir).
3. ``evaluar_induccion`` mide cuántas verdades humanas reproduce y qué filas
   empeoran respecto del parser guardado.
4. ``propuesta`` arma el JSON para ``profiles/`` con ``provenance`` y un
   ``aceptado`` explícito.

Reglas de honestidad:

- Una regla con soporte menor a 2 se descarta (salvo documento de una sola
  unidad): una corrección aislada es anécdota, no formato.
- Un perfil se acepta solo si ``tasa >= 0.9`` **y** no empeora ninguna fila
  que el parser ya tenía bien.
- El perfil no declara cátedra, carrera, año ni archivo como regla: el
  predicado se evalúa sobre el fingerprint del texto.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from . import parse as motor
from .perfiles import CLAVES_FINGERPRINT, Perfil

__all__ = [
    "SOPORTE_MINIMO",
    "UMBRAL_TASA",
    "InduccionInsuficiente",
    "evaluar_holdout",
    "evaluar_induccion",
    "inducir",
    "inducir_perfil",
    "propuesta",
    "reproducir",
    "serializar_propuesta",
]

SOPORTE_MINIMO = 2
UMBRAL_TASA = 0.9


class InduccionInsuficiente(ValueError):
    """No hay correcciones con soporte suficiente para formar un perfil."""

# Pie de página con separadores (no aporta formato).
_PAGINA = re.compile(
    r"[─━═—–-]{2,}\s*p[áa]g\.\s*\d+\s*/\s*\d+\s*[─━═—–-]{2,}",
    re.IGNORECASE,
)
# Código que la humana copió al principio de un texto corregido ("5.-", "2-", "a)").
_CODIGO_INICIAL = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d{1,2})*[.)]?|[IVXLCDM]{1,6}[.)]|[-–—•*·])\s+"
)
# Autor con año: "Gómez, M. M. (2016)", "Cohen, N. y Gómez Rojas, G. (2019)".
_AUTOR_ANIO = re.compile(
    r"^\s*[A-ZÁÉÍÓÚÑÜ][^()\n]{1,80},\s*[^()\n]{0,80}\(\s*(?:19|20)\d{2}\s*\)"
)
# Conectores que no cierran una entrada (se reutiliza el vocabulario del parser).
_CONECTORES = motor._CONECTORES_FINALES
_PUNTUACION_ABIERTA = ",;:)]}»”’-–—/&"
_PUNTO_ENTRADA = re.compile(r"^\d{1,2}(?:\.\d{1,2}){1,3}[.)]?\s+\S")
_ROTULO_SIMPLE = re.compile(r"^[^.!?]{2,90}[^.!?\s]:\s*$")


# --------------------------------------------------------------------------- #
# Normalización y localización de evidencia
# --------------------------------------------------------------------------- #


def _norm(texto: Any) -> str:
    """Texto comparable: sin acentos, minúsculas, sin código inicial ni bordes."""
    limpio = _PAGINA.sub(" ", str(texto or ""))
    plano = motor.normalizar(limpio)
    plano = _CODIGO_INICIAL.sub("", plano)
    return plano.strip(" .,;:-–—…")


def _pagina(lineas: list[dict], indice: int) -> int:
    if 0 <= indice < len(lineas):
        try:
            return int(lineas[indice].get("pagina") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _texto(linea: dict | str) -> str:
    if isinstance(linea, Mapping):
        return str(linea.get("texto") or "")
    return str(linea or "")


def _localizar(texto: str, lineas: list[dict], tipo: str | None = None) -> int | None:
    """Índice de la línea que mejor representa el texto humano.

    Varias líneas pueden contener el mismo fragmento (el título de una unidad
    puede repetirse dentro de una cita). Se prefiere la línea del tipo pedido
    y la que explica más texto con su tramo, nunca la primera coincidencia a
    ciegas: la evidencia tiene que apuntar a la fila correcta.
    """
    objetivo = _norm(texto)
    if len(objetivo) < 8:
        return None
    normalizadas = [_norm(_texto(linea)) for linea in lineas]
    candidatos: list[int] = []
    # Prefijo decreciente: la humana pudo copiar varias líneas en una celda.
    for largo in (48, 32, 20, 12):
        pista = objetivo[:largo]
        candidatos = [i for i, linea in enumerate(normalizadas) if pista and pista in linea]
        if candidatos:
            break
    if not candidatos:
        # Último recurso: la línea entera está contenida en el texto humano.
        candidatos = [
            i for i, linea in enumerate(normalizadas) if len(linea) >= 12 and linea in objetivo
        ]
    if not candidatos:
        return None

    def del_tipo(indice: int) -> bool:
        linea = _texto(lineas[indice])
        if tipo == "unidad":
            return _etiqueta_contenedor(linea) is not None
        if tipo == "punto":
            return _codigo_punto(linea, None) is not None
        if tipo == "cita":
            return not (
                _etiqueta_contenedor(linea)
                or _es_encabezado(linea)
                or _es_rotulo_bibliografia(linea)
            )
        return True

    def cobertura(indice: int) -> int:
        return sum(len(_norm(_texto(lineas[j]))) for j in _tramo(texto, lineas, indice))

    return min(candidatos, key=lambda i: (not del_tipo(i), -cobertura(i), i))


def _tramo(texto: str, lineas: list[dict], inicio: int) -> list[int]:
    """Índices de las líneas que la humana unió en una sola entrada."""
    objetivo = _norm(texto)
    tramo = [inicio]
    for indice in range(inicio + 1, len(lineas)):
        candidato = _norm(_texto(lineas[indice]))
        if not candidato:
            continue
        if len(candidato) >= 4 and candidato in objetivo:
            tramo.append(indice)
            continue
        break
    return tramo


def _ultimo_token(linea: str) -> str:
    partes = _norm(linea).split()
    return partes[-1] if partes else ""


def _termina_abierto(linea: str) -> bool:
    """¿La línea deja la entrada abierta por conector o puntuación?"""
    t = str(linea or "").rstrip()
    if not t:
        return False
    if t[-1] in _PUNTUACION_ABIERTA:
        return True
    return _ultimo_token(t) in _CONECTORES


# --------------------------------------------------------------------------- #
# Lectura de las correcciones humanas
# --------------------------------------------------------------------------- #


@dataclass
class Verdad:
    """Una fila corregida por la humana y su texto de referencia."""

    tipo: str
    codigo: str
    texto: str
    baseline: str
    negativa: bool = False


def _verdad_de_fila(fila: Mapping[str, Any], campo: str) -> Verdad | None:
    """Verdad humana de una fila, con la misma semántica que ``aceptacion``.

    - ``falso`` + ``individual`` → verdad negativa: el texto guardado sobra. Si
      además hay ``correcto``, ese texto es la entrada real (verdad positiva).
    - ``correcto`` con texto → verdad positiva (salvo ``revision = masiva``).
    - ``correcto`` + ``individual`` sin texto → se firmó el texto del parser.
    """
    estado = str(fila.get("estado") or "").strip().lower()
    correcto = str(fila.get("correcto") or "").strip()
    revision = str(fila.get("revision") or "").strip().lower()
    guardado = str(fila.get(campo) or "").strip()
    codigo = str(fila.get("codigo") or "").strip()
    if estado == "falso" and revision == "individual":
        if correcto:
            return Verdad(fila.get("tipo", ""), codigo, correcto, guardado, False)
        return Verdad(fila.get("tipo", ""), codigo, guardado, guardado, True)
    if correcto:
        if revision == "masiva":
            return None
        return Verdad(fila.get("tipo", ""), codigo, correcto, guardado, False)
    if estado == "correcto" and revision == "individual":
        return Verdad(fila.get("tipo", ""), codigo, guardado, guardado, False)
    return None


def _verdades(correcciones: Mapping[str, Any]) -> list[Verdad]:
    """Verdades humanas de unidades, puntos y citas, en orden de documento."""
    verdades: list[Verdad] = []
    for tipo, clave, campo in (
        ("unidad", "unidades", "parser"),
        ("punto", "puntos", "parser"),
    ):
        for fila in correcciones.get(clave) or []:
            if not isinstance(fila, Mapping):
                continue
            verdad = _verdad_de_fila({**fila, "tipo": tipo}, campo)
            if verdad is not None and (verdad.texto or verdad.negativa):
                verdades.append(verdad)
    for posicion, fila in enumerate(correcciones.get("bibliografia") or []):
        if not isinstance(fila, Mapping):
            continue
        indice = fila.get("indice")
        if not isinstance(indice, int):
            indice = posicion
        verdad = _verdad_de_fila(
            {**fila, "tipo": "cita", "codigo": f"B{indice + 1}"}, "cruda"
        )
        if verdad is not None and (verdad.texto or verdad.negativa):
            verdades.append(verdad)
    return verdades


# --------------------------------------------------------------------------- #
# Vocabulario estructural (reutiliza el del parser congelado)
# --------------------------------------------------------------------------- #

_CANONICO = {
    motor.normalizar(nombre): spec.nombre
    for spec in motor.CONTENEDORES
    for nombre in (spec.nombre, *spec.alias)
}


def _etiqueta_contenedor(linea: str) -> str | None:
    match = motor._MACRO.fullmatch(str(linea or "").strip())
    if not match:
        return None
    return _CANONICO.get(motor.normalizar(match.group("nombre")), "UNIDAD")


def _esquema_unidad(linea: str) -> str | None:
    match = motor._MACRO.fullmatch(str(linea or "").strip())
    if not match:
        return None
    token = match.group(2)
    if token.isdigit():
        return "arabe"
    if token.isalpha() and all(c in "IVXLCDM" for c in token.upper()):
        return "romana"
    if len(token) == 1 and token.isalpha():
        return "letra"
    return "palabra"


def _esquema_punto(linea: str) -> str | None:
    texto = str(linea or "").strip()
    if motor._DECIMAL.fullmatch(texto):
        return "decimal"
    if motor._VINETA_LINEA.match(texto):
        return "vineta"
    if motor._ORDINAL.fullmatch(texto):
        return "ordinal"
    return None


def _es_rotulo_bibliografia(linea: str) -> bool:
    texto = str(linea or "").strip()
    return bool(
        motor.es_rotulo_bibliografia_unidad(linea)
        or motor._BIB_SOLA.fullmatch(texto)
        or motor._BIB_GENERAL.fullmatch(texto)
    )


def _rotulo_bibliografia(linea: str) -> str:
    return motor.normalizar(motor.texto_de_rotulo(linea)).strip(" :").strip()


def _es_encabezado(linea: str) -> bool:
    """Encabezado de sección: corto, sin marcador y cerrado con dos puntos."""
    texto = str(linea or "").strip()
    if not texto or len(texto) > 90:
        return False
    if motor._MACRO.fullmatch(texto) or motor._DECIMAL.fullmatch(texto):
        return False
    if motor._VINETA_LINEA.match(texto) or _es_rotulo_bibliografia(linea):
        return False
    return bool(_ROTULO_SIMPLE.match(texto))


def _encabezado_antes(lineas: list[dict], inicio: int) -> tuple[str, int] | None:
    """Encabezado de sección más cercano por encima de ``inicio``."""
    for indice in range(inicio - 1, max(-1, inicio - 60), -1):
        if _es_encabezado(_texto(lineas[indice])):
            texto = _texto(lineas[indice]).strip()
            return motor.normalizar(texto).strip(" :"), indice
    return None


def _patrones_entrada(linea: str) -> list[str]:
    """Por qué una línea puede abrir una entrada nueva."""
    texto = str(linea or "").strip()
    patrones: list[str] = []
    if _AUTOR_ANIO.match(texto):
        patrones.append("autor_con_anio")
    if _PUNTO_ENTRADA.match(texto):
        patrones.append("codigo_punto")
    if _es_rotulo_bibliografia(linea):
        patrones.append("rotulo_conocido")
    return patrones


def _prohibicion(linea: str) -> str | None:
    """Clase de bloque que no debe tomarse como punto."""
    texto = str(linea or "").strip()
    if not texto:
        return None
    if motor._MACRO.fullmatch(texto):
        return "rotulo_contenedor"
    primeras = texto.split()[:6]
    if primeras and sum(1 for p in primeras if p.isupper()) >= max(3, len(primeras) - 1):
        return "encabezado_mayusculas"
    if _es_encabezado(linea):
        return "encabezado_con_dos_puntos"
    return None


# --------------------------------------------------------------------------- #
# Inducción
# --------------------------------------------------------------------------- #


@dataclass
class _Acumulador:
    """Soporte (filas humanas) y evidencia (líneas del documento) de una regla."""

    soporte: int = 0
    filas: set[int] = field(default_factory=set)

    def sumar(self, indices: list[int]) -> None:
        self.soporte += 1
        self.filas.update(indices)

    def evidencia(self, lineas: list[dict]) -> dict[str, Any]:
        filas = sorted(self.filas)
        return {"filas": filas, "pagina": _pagina(lineas, filas[0]) if filas else 0}

    def regla(self, valor: Any, lineas: list[dict]) -> dict[str, Any]:
        return {"valor": valor, "soporte": self.soporte, "evidencia": self.evidencia(lineas)}


def _nuevos() -> dict[str, _Acumulador]:
    return {}


def _sumar(acumuladores: dict[str, _Acumulador], clave: str, indices: list[int]) -> None:
    acumuladores.setdefault(clave, _Acumulador()).sumar(indices)


def _id_documento(correcciones: Mapping[str, Any], hash_texto: str) -> str:
    documento = str(correcciones.get("documento") or "").strip()
    if documento:
        base = Path(documento).stem if Path(documento).suffix else documento
        limpio = re.sub(r"[^A-Za-z0-9._-]+", "-", motor.normalizar(base)).strip("-")
        limpio = re.sub(r"-+", "-", limpio)
        if limpio:
            return f"{limpio}-inducido"
    return f"inducido-{hash_texto[:8]}"


def _hash_lineas(lineas: list[dict]) -> str:
    digest = hashlib.sha256()
    for linea in lineas:
        digest.update(_norm(_texto(linea)).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def inducir(lineas: list[dict], correcciones: Mapping[str, Any]) -> dict[str, Any]:
    """Inducción completa: perfil + reglas descartadas + metadatos de evidencia.

    ``inducir_perfil`` es la fachada pública; esta variante expone además las
    reglas que no alcanzaron el soporte mínimo, para poder reportarlas.
    """
    lineas = list(lineas)
    verdades = _verdades(correcciones)
    unidades_humanas = sum(1 for v in verdades if v.tipo == "unidad")
    # El umbral se relaja solo si el DOCUMENTO tiene una única unidad, no si
    # la humana corrigió una sola fila.
    unidades_documento = sum(
        1 for linea in lineas if _etiqueta_contenedor(_texto(linea))
    )
    unidad_unica = unidades_documento <= 1

    contenedores: dict[str, _Acumulador] = _nuevos()
    esquema_unidad: dict[str, _Acumulador] = _nuevos()
    esquema_punto: dict[str, _Acumulador] = _nuevos()
    rotulos_bib: dict[str, _Acumulador] = _nuevos()
    secciones_punto: dict[str, _Acumulador] = _nuevos()
    conectores: dict[str, _Acumulador] = _nuevos()
    minuscula = _Acumulador()
    patrones: dict[str, _Acumulador] = _nuevos()
    prohibidos: dict[str, _Acumulador] = _nuevos()
    evidencia_puntos: list[int] = []

    sin_localizar: list[dict[str, Any]] = []

    for verdad in verdades:
        inicio = _localizar(verdad.texto, lineas, verdad.tipo)
        if inicio is None:
            sin_localizar.append({"tipo": verdad.tipo, "codigo": verdad.codigo})
            continue
        tramo = _tramo(verdad.texto, lineas, inicio)
        linea_inicio = _texto(lineas[inicio])

        if verdad.tipo == "unidad":
            etiqueta = _etiqueta_contenedor(linea_inicio)
            if etiqueta:
                _sumar(contenedores, etiqueta, [inicio])
            esquema = _esquema_unidad(linea_inicio)
            if esquema:
                _sumar(esquema_unidad, esquema, [inicio])
        elif verdad.tipo == "punto":
            esquema = _esquema_punto(linea_inicio)
            if esquema:
                _sumar(esquema_punto, esquema, [inicio])
            evidencia_puntos.extend(tramo)
            encabezado = _encabezado_antes(lineas, inicio)
            if encabezado is not None:
                _sumar(secciones_punto, encabezado[0], [encabezado[1], inicio])
            if verdad.negativa:
                clase = _prohibicion(verdad.baseline)
                if clase:
                    _sumar(prohibidos, clase, [inicio])
        elif verdad.tipo == "cita":
            rotulo = _rotulo_antes(lineas, inicio)
            if rotulo is not None:
                _sumar(rotulos_bib, rotulo[0], [rotulo[1], inicio])
            for patron in _patrones_entrada(linea_inicio):
                _sumar(patrones, patron, [inicio])
            # La línea que sigue al tramo humano también es frontera si abre
            # una entrada nueva: es la evidencia de qué corta la anterior.
            fin = tramo[-1] + 1
            if fin < len(lineas):
                siguiente = _texto(lineas[fin]).strip()
                if (
                    siguiente
                    and not _etiqueta_contenedor(siguiente)
                    and not _es_encabezado(siguiente)
                    and not _es_rotulo_bibliografia(siguiente)
                ):
                    for patron in _patrones_entrada(siguiente):
                        _sumar(patrones, patron, [fin])

        # Reglas de continuación: qué terminaciones unieron líneas.
        tokens: set[str] = set()
        siguio_minuscula = False
        for indice in tramo[:-1]:
            linea = _texto(lineas[indice])
            cerrada = linea.rstrip()
            if cerrada and cerrada[-1] in _PUNTUACION_ABIERTA:
                tokens.add(cerrada[-1])
            elif _ultimo_token(linea) in _CONECTORES:
                tokens.add(_ultimo_token(linea))
            siguiente = _texto(lineas[indice + 1]).lstrip()
            if siguiente[:1].islower():
                siguio_minuscula = True
        for token in tokens:
            _sumar(conectores, token, [i for i in tramo[:-1]])
        if siguio_minuscula:
            minuscula.sumar([i for i in tramo[:-1]])

    def sobrevive(acumulador: _Acumulador) -> bool:
        return acumulador.soporte >= SOPORTE_MINIMO or (
            unidad_unica and acumulador.soporte >= 1
        )

    reglas: dict[str, Any] = {}
    descartadas: list[dict[str, Any]] = []

    def volcar(
        nombre: str,
        acumuladores: dict[str, _Acumulador],
        construir: Any,
    ) -> None:
        vigentes = {k: a for k, a in acumuladores.items() if sobrevive(a)}
        for clave, acumulador in sorted(acumuladores.items()):
            if clave not in vigentes:
                descartadas.append(
                    {
                        "regla": nombre,
                        "valor": clave,
                        "soporte": acumulador.soporte,
                        **acumulador.evidencia(lineas),
                    }
                )
        if not vigentes:
            return
        soporte = sum(a.soporte for a in vigentes.values())
        filas = sorted({f for a in vigentes.values() for f in a.filas})
        reglas[nombre] = {
            "valor": construir(sorted(vigentes)),
            "soporte": soporte,
            "evidencia": {"filas": filas, "pagina": _pagina(lineas, filas[0])},
            "detalle": {k: v.soporte for k, v in sorted(vigentes.items())},
        }

    volcar("contenedores", contenedores, lambda claves: claves)
    volcar("numeracion_unidad", esquema_unidad, lambda claves: claves[0])
    volcar("numeracion_punto", esquema_punto, lambda claves: claves[0])
    volcar("bibliografia_rotulos", rotulos_bib, lambda claves: claves)
    volcar("seccion_punto", secciones_punto, lambda claves: claves)
    volcar("continuacion_si_termina_en", conectores, lambda claves: claves)
    volcar("corta_entrada", patrones, lambda claves: claves)
    volcar("prohibido_como_punto", prohibidos, lambda claves: claves)

    if sobrevive(minuscula):
        reglas["continua_si_siguiente_minuscula"] = minuscula.regla(True, lineas)
    elif minuscula.soporte:
        descartadas.append(
            {
                "regla": "continua_si_siguiente_minuscula",
                "valor": True,
                "soporte": minuscula.soporte,
                **minuscula.evidencia(lineas),
            }
        )

    if evidencia_puntos:
        reglas["titulo_punto"] = {
            "valor": "bloque_hasta_el_siguiente_marcador",
            "soporte": sum(1 for v in verdades if v.tipo == "punto"),
            "evidencia": {
                "filas": sorted(set(evidencia_puntos)),
                "pagina": _pagina(lineas, min(evidencia_puntos)),
            },
        }

    predicado: dict[str, Any] = {}
    if "contenedores" in reglas:
        predicado["contenedores"] = reglas["contenedores"]["valor"]
    if "numeracion_unidad" in reglas:
        predicado["numeracion_unidad"] = reglas["numeracion_unidad"]["valor"]
    if "numeracion_punto" in reglas:
        predicado["numeracion_punto"] = reglas["numeracion_punto"]["valor"]
    if "bibliografia_rotulos" in reglas:
        predicado["bibliografia_rotulos"] = reglas["bibliografia_rotulos"]["valor"]
    predicado = {k: v for k, v in predicado.items() if k in CLAVES_FINGERPRINT}

    if not reglas:
        raise InduccionInsuficiente(
            "no hay reglas con soporte suficiente: hacen falta al menos dos "
            "filas humanas que respalden cada regla (o un documento de una sola unidad)"
        )

    hash_texto = _hash_lineas(lineas)
    documentos = [str(correcciones.get("sha256") or hash_texto)]
    perfil = Perfil(
        id=_id_documento(correcciones, hash_texto),
        version=1,
        predicado=predicado,
        reglas=reglas,
        evidencia={"documentos": documentos},
    )
    return {
        "perfil": perfil,
        "descartadas": descartadas,
        "sin_localizar": sin_localizar,
        "hash": hash_texto,
        "documento": str(correcciones.get("documento") or ""),
        "unidades_humanas": unidades_humanas,
    }


def _rotulo_antes(lineas: list[dict], inicio: int) -> tuple[str, int] | None:
    """Rótulo de bibliografía más cercano por encima de la entrada."""
    for indice in range(inicio - 1, max(-1, inicio - 80), -1):
        if _es_rotulo_bibliografia(_texto(lineas[indice])):
            return _rotulo_bibliografia(_texto(lineas[indice])), indice
    return None


def inducir_perfil(lineas: list[dict], correcciones: Mapping[str, Any]) -> Perfil:
    """Perfil inducido de las correcciones humanas (predicado + reglas)."""
    return inducir(lineas, correcciones)["perfil"]


# --------------------------------------------------------------------------- #
# Decodificador mínimo propio
# --------------------------------------------------------------------------- #


def _valor(perfil: Perfil, clave: str, por_defecto: Any = None) -> Any:
    """Valor de una regla, acepte la forma ``{valor, soporte, evidencia}`` o plana."""
    regla = perfil.reglas.get(clave)
    if isinstance(regla, Mapping) and "valor" in regla:
        return regla["valor"]
    if regla is not None:
        return regla
    if clave in perfil.predicado:
        return perfil.predicado[clave]
    return por_defecto


def _titulo_unidad(linea: str) -> str | None:
    match = motor._MACRO.fullmatch(str(linea or "").strip())
    if not match:
        return None
    titulo = motor.colapsar(match.group(3)).strip(" -–—:·")
    return titulo or None


def _codigo_punto(linea: str, esquema: str | None) -> str | None:
    texto = str(linea or "").strip()
    match = motor._DECIMAL.fullmatch(texto)
    if match and esquema in (None, "decimal", "mixta"):
        return match.group(1)
    match = motor._ORDINAL.fullmatch(texto)
    if match and esquema in (None, "ordinal", "mixta"):
        numero = match.group(1) or match.group(2)
        resto = match.group(3)
        if resto and not resto[0].isdigit() and len(resto) >= 2:
            return str(numero)
    return None


def _titulo_punto(linea: str) -> str:
    """Resto de la línea tras el marcador, sin recortar su puntuación interna.

    El recorte final se hace al cerrar el bloque: si se recorta cada línea, se
    pierden los puntos y puntos y comas que la humana sí escribió entre líneas.
    """
    texto = str(linea or "").strip()
    for patron in (motor._DECIMAL, motor._ORDINAL):
        match = patron.fullmatch(texto)
        if match:
            return motor.colapsar(match.groups()[-1])
    return motor.colapsar(motor._VINETA_LINEA.sub("", texto))


def _entrada_nueva(linea: str, patrones: list[str]) -> bool:
    texto = str(linea or "").strip()
    for patron in patrones:
        if patron == "autor_con_anio" and _AUTOR_ANIO.match(texto):
            return True
        if patron == "codigo_punto" and _PUNTO_ENTRADA.match(texto):
            return True
        if patron == "rotulo_conocido" and _es_rotulo_bibliografia(linea):
            return True
    return False


def _es_marcador(linea: str) -> bool:
    """La línea abre algo (unidad, punto, rótulo, encabezado) o es viñeta."""
    texto = str(linea or "").strip()
    if not texto:
        return True
    if motor._MACRO.fullmatch(texto) or _es_rotulo_bibliografia(linea):
        return True
    if _es_encabezado(linea) or motor._VINETA_LINEA.match(texto):
        return True
    return bool(motor._DECIMAL.fullmatch(texto) or motor._ORDINAL.fullmatch(texto))


def _continua_unidad(previo: str, linea: str, patrones: list[str]) -> bool:
    """¿La línea sigue el título de la unidad abierta?"""
    texto = str(linea or "").strip()
    if not texto or _es_marcador(texto) or _entrada_nueva(texto, patrones):
        return False
    if _termina_abierto(previo):
        return True
    return texto[:1].islower()


def reproducir(perfil: Perfil, lineas: list[dict]) -> dict[str, Any]:
    """Aplica las reglas del perfil con un decodificador mínimo y determinista.

    Devuelve ``{"unidades": [...], "puntos": [...], "citas": [...]}``. No
    importa ``estructurar.py``: el decodificador es propio y solo usa las
    reglas declaradas (con el vocabulario del parser congelado como red).
    """
    lineas = list(lineas)
    # Sin regla declarada no hay estructura: el perfil que no declara no inventa.
    contenedores = set(_valor(perfil, "contenedores", []) or [])
    secciones = {_norm(s) for s in (_valor(perfil, "seccion_punto", []) or [])}
    rotulos_bib = {_norm(r) for r in (_valor(perfil, "bibliografia_rotulos", []) or [])}
    patrones = list(_valor(perfil, "corta_entrada", []) or [])
    esquema_punto = _valor(perfil, "numeracion_punto")

    unidades: list[dict[str, Any]] = []
    puntos: list[dict[str, Any]] = []
    citas: list[dict[str, Any]] = []

    modo: str | None = None
    unidad_actual: str | None = None
    unidad_pendiente: dict[str, Any] | None = None
    punto_actual: dict[str, Any] | None = None
    entrada: dict[str, Any] | None = None

    def cerrar_unidad() -> None:
        nonlocal unidad_pendiente
        if unidad_pendiente is not None:
            unidad_pendiente["titulo"] = motor.limpiar_titulo(unidad_pendiente.pop("_lineas"))
            unidades.append(unidad_pendiente)
            unidad_pendiente = None

    def cerrar_punto() -> None:
        nonlocal punto_actual
        if punto_actual is not None:
            punto_actual["titulo"] = motor.limpiar_titulo(punto_actual.pop("_lineas"))
            puntos.append(punto_actual)
            punto_actual = None

    def cerrar_entrada() -> None:
        nonlocal entrada
        if entrada is not None:
            entrada["cruda"] = motor.limpiar_titulo(entrada.pop("_lineas"))
            citas.append(entrada)
            entrada = None

    def cerrar_todo() -> None:
        cerrar_unidad()
        cerrar_punto()
        cerrar_entrada()

    for indice, cruda in enumerate(lineas):
        texto = _texto(cruda).strip()
        if not texto:
            continue
        pagina = _pagina(lineas, indice)

        if unidad_pendiente is not None:
            if _continua_unidad(unidad_pendiente["_lineas"], texto, patrones):
                unidad_pendiente["_lineas"] = (
                    f"{unidad_pendiente['_lineas']} {motor.colapsar(texto)}"
                )
                continue
            cerrar_unidad()

        etiqueta = _etiqueta_contenedor(texto)
        if etiqueta and etiqueta in contenedores:
            cerrar_punto()
            cerrar_entrada()
            cerrar_unidad()
            titulo = _titulo_unidad(texto)
            match = motor._MACRO.fullmatch(texto)
            numero = motor.a_entero(match.group(2), len(unidades) + 1) if match else None
            if titulo:
                unidad_pendiente = {
                    "numero": str(numero) if numero is not None else "",
                    "pagina": pagina,
                    "_lineas": titulo,
                }
                unidad_actual = str(numero) if numero is not None else unidad_actual
            # Un contenedor cierra los puntos, pero no la bibliografía: en este
            # formato los títulos de unidad aparecen intercalados dentro de la
            # lista de citas (reflujo del PDF) y las citas continúan.
            if modo == "punto":
                modo = None
            continue

        if _es_rotulo_bibliografia(texto):
            rotulo = _rotulo_bibliografia(texto)
            cerrar_todo()
            modo = "bibliografia" if rotulo in rotulos_bib else None
            continue

        if _es_encabezado(texto):
            cerrar_todo()
            modo = "punto" if _norm(texto) in secciones else None
            continue

        if modo == "punto":
            codigo = _codigo_punto(texto, esquema_punto)
            if codigo is not None:
                cerrar_punto()
                punto_actual = {
                    "codigo": codigo,
                    "unidad": unidad_actual,
                    "pagina": pagina,
                    "_lineas": _titulo_punto(texto),
                }
            elif punto_actual is not None:
                punto_actual["_lineas"] = f"{punto_actual['_lineas']} {motor.colapsar(texto)}"
            continue

        if modo == "bibliografia":
            if entrada is None:
                entrada = {"pagina": pagina, "_lineas": motor.colapsar(texto)}
                continue
            # La entrada sigue salvo que la línea abra otra y la previa cierre.
            if _entrada_nueva(texto, patrones) and not _termina_abierto(
                entrada["_lineas"]
            ):
                cerrar_entrada()
                entrada = {"pagina": pagina, "_lineas": motor.colapsar(texto)}
            else:
                entrada["_lineas"] = f"{entrada['_lineas']} {motor.colapsar(texto)}"
            continue

    cerrar_todo()
    return {"unidades": unidades, "puntos": puntos, "citas": citas}


# --------------------------------------------------------------------------- #
# Evaluación
# --------------------------------------------------------------------------- #


def _contiene(contenedor: Any, contenido: Any) -> bool:
    grande, chico = _norm(contenedor), _norm(contenido)
    return bool(chico) and chico in grande


def _coincide_texto(reproducido: Any, verdad: Any) -> bool:
    """La verdad está contenida, pero el reproducido no puede ser un mega-bloque.

    Sin este tope, una entrada sobre-mergeada contendría todas las verdades y
    la tasa mentiría. Se permite crecer hasta el doble (o 160 caracteres) por
    puntuación y restos de línea.
    """
    grande, chico = _norm(reproducido), _norm(verdad)
    if not chico or chico not in grande:
        return False
    return len(grande) <= len(chico) + max(30, len(chico) // 3)


def _codigo_igual(uno: Any, otro: Any) -> bool:
    return _norm(uno) == _norm(otro) and bool(_norm(uno))


def _buscar(encontrados: list[dict], codigo: str, clave: str) -> dict | None:
    for item in encontrados:
        if _codigo_igual(item.get(clave), codigo):
            return item
    return None


def _reproduce(verdad: Verdad, estructura: Mapping[str, Any]) -> bool:
    """¿La estructura reproducida satisface esta verdad humana?"""
    if verdad.negativa:
        # La entrada marcada «falso» no debe existir como texto de ninguna fila.
        if verdad.tipo == "cita":
            return not any(
                _contiene(c.get("cruda"), verdad.texto) for c in estructura["citas"]
            )
        listado = estructura["puntos"] if verdad.tipo == "punto" else estructura["unidades"]
        return not any(_contiene(item.get("titulo"), verdad.texto) for item in listado)
    if verdad.tipo == "cita":
        return any(
            _coincide_texto(c.get("cruda"), verdad.texto) for c in estructura["citas"]
        )
    if verdad.tipo == "punto":
        encontrado = _buscar(estructura["puntos"], verdad.codigo, "codigo")
        return encontrado is not None and _coincide_texto(
            encontrado.get("titulo"), verdad.texto
        )
    encontrado = _buscar(estructura["unidades"], verdad.codigo, "numero")
    return encontrado is not None and _coincide_texto(
        encontrado.get("titulo"), verdad.texto
    )


def _baseline_satisface(verdad: Verdad) -> bool:
    """¿El parser guardado ya satisfacía la verdad? (para detectar regresiones)."""
    if verdad.negativa:
        return False
    return _contiene(verdad.baseline, verdad.texto)


def evaluar_induccion(
    perfil: Perfil, lineas: list[dict], correcciones: Mapping[str, Any]
) -> dict[str, Any]:
    """Compara lo reproducido con las correcciones humanas.

    ``filas_que_empeora`` son verdades que el parser guardado ya cumplía y el
    perfil inducido rompe: romper algo que funcionaba no se compensa con
    acertar otra cosa. Un perfil se acepta con ``tasa >= 0.9`` y sin filas que
    empeoren.
    """
    estructura = reproducir(perfil, lineas)
    verdades = _verdades(correcciones)
    aciertos: list[dict[str, Any]] = []
    errores: list[dict[str, Any]] = []
    empeora: list[dict[str, Any]] = []

    for verdad in verdades:
        descripcion = {
            "tipo": verdad.tipo,
            "codigo": verdad.codigo,
            "texto": verdad.texto[:120],
            "negativa": verdad.negativa,
        }
        if _reproduce(verdad, estructura):
            aciertos.append(descripcion)
            continue
        errores.append(descripcion)
        if _baseline_satisface(verdad):
            empeora.append(descripcion)

    total = len(aciertos) + len(errores)
    tasa = round(len(aciertos) / total, 4) if total else 0.0
    aceptado = bool(total) and tasa >= UMBRAL_TASA and not empeora
    return {
        "aciertos": aciertos,
        "errores": errores,
        "tasa": tasa,
        "filas_que_empeora": empeora,
        "aceptado": aceptado,
        "documento": str(correcciones.get("documento") or ""),
        "hashes": list(perfil.evidencia.get("documentos") or []),
        "fecha": str(correcciones.get("fecha") or date.today().isoformat()),
        "total_verdades": total,
    }




def evaluar_holdout(
    perfil: Perfil,
    lineas_train: list[dict],
    correcciones_train: Mapping[str, Any],
    lineas_holdout: list[dict],
    correcciones_holdout: Mapping[str, Any],
) -> dict[str, Any]:
    """Evalúa un perfil contra un documento/familia de holdout separado.

    La aceptación para publicar se decide **solo** con el holdout: exige
    ``tasa >= UMBRAL_TASA`` y ninguna fila que empeore. El resultado in-sample
    se conserva aparte como diagnóstico, nunca como criterio de publicación.
    """
    train = evaluar_induccion(perfil, lineas_train, correcciones_train)
    holdout = evaluar_induccion(perfil, lineas_holdout, correcciones_holdout)
    if not holdout.get("total_verdades"):
        aceptado = False
        motivo = "holdout_sin_verdades"
    elif holdout.get("filas_que_empeora"):
        aceptado = False
        motivo = "holdout_empeora"
    elif not holdout.get("aceptado"):
        aceptado = False
        motivo = "holdout_rechazado"
    else:
        aceptado = True
        motivo = "holdout_ok"
    return {
        "aceptado": aceptado,
        "motivo": motivo,
        "holdout": holdout,
        "train": {
            "tasa": train.get("tasa", 0.0),
            "total_verdades": train.get("total_verdades", 0),
            "filas_que_empeora": len(train.get("filas_que_empeora") or []),
        },
        "total_verdades": holdout.get("total_verdades", 0),
        "tasa": holdout.get("tasa", 0.0),
        "errores": holdout.get("errores", []),
        "filas_que_empeora": holdout.get("filas_que_empeora", []),
        "documento": str(correcciones_holdout.get("documento") or ""),
        "fecha": str(correcciones_holdout.get("fecha") or date.today().isoformat()),
        "hashes": list(correcciones_holdout.get("hashes") or []),
    }


# --------------------------------------------------------------------------- #
# Propuesta para profiles/
# --------------------------------------------------------------------------- #


def propuesta(perfil: Perfil, evaluacion: Mapping[str, Any]) -> dict[str, Any]:
    """JSON de la propuesta: perfil + provenance + decisión de aceptación.

    El ``perfil`` leído por ``perfiles.cargar_de_texto`` son las claves
    ``id``/``version``/``predicado``/``reglas``/``evidencia``. ``provenance`` y
    ``aceptado`` viajan al lado para la revisión humana; el CLI escribe a
    disco solo el perfil (para no romper el catálogo).
    """
    datos = {
        "id": perfil.id,
        "version": perfil.version,
        "predicado": perfil.predicado,
        "reglas": perfil.reglas,
        "evidencia": perfil.evidencia,
    }
    aceptado = bool(evaluacion.get("aceptado"))
    return {
        **datos,
        "provenance": {
            "documento": str(evaluacion.get("documento") or ""),
            "hashes": list(evaluacion.get("hashes") or []),
            "fecha": str(evaluacion.get("fecha") or date.today().isoformat()),
            "tasa": float(evaluacion.get("tasa") or 0.0),
            "aciertos": len(evaluacion.get("aciertos") or []),
            "errores": len(evaluacion.get("errores") or []),
            "filas_que_empeora": list(evaluacion.get("filas_que_empeora") or []),
        },
        "aceptado": aceptado,
    }


def serializar_propuesta(datos: Mapping[str, Any]) -> str:
    """JSON estable de la propuesta (claves ordenadas, UTF-8)."""
    return json.dumps(dict(datos), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
