"""Novedad de formato: ¿este texto se parece a algún perfil conocido?

Antes de parsear, §10.3 mide el ``fingerprint`` del documento y su distancia a
los perfiles conocidos. Si está lejos, el sistema **no inventa un perfil**: se
degrada a ``formato_desconocido``, activa el decodificador genérico y deja las
features que no matchean como evidencia para la humana. Todo es determinista y
sin IA: distancias, umbrales y desempates a la vista.

Distancia por clave, normalizada a ``[0, 1]``:

- listas: distancia de Jaccard (``1 - |A∩B| / |A∪B|``);
- números: diferencia relativa (``|a-b| / max(|a|,|b|)``, recortada a 1);
- booleanos: 0 si coinciden, 1 si no;
- diccionarios: promedio recursivo de sus claves;
- textos: 0 si son iguales, 1 si no;
- tipos distintos o clave ausente: 1.

El fingerprint se compara clave por clave y el resultado es el promedio sobre la
unión de claves: ninguna clave sola puede declarar "conocido" ni "desconocido".
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "UMBRAL_FEATURE",
    "UMBRAL_NOVEDAD",
    "distancia_fingerprint",
    "evaluar_novedad",
]

# Con seis claves, una sola clave estructural completamente distinta aporta
# 1/6 ≈ 0.167. El corte en 0.15 marca como desconocido un cambio de vocabulario
# de contenedores, esquema de numeración o estilo de encabezado, aunque el resto
# coincida; dos variantes del mismo formato (decimales de densidad, un rótulo
# más) quedan por debajo. La duda se resuelve a favor de "desconocido": es la
# regla dura de §10.3, degradar a dudoso y no adivinar.
UMBRAL_NOVEDAD = 0.15

# Una clave cuenta como "nueva" cuando su distancia mínima a cualquier perfil
# conocido supera 0.5. Es el punto en que la clave se parece más a otra cosa
# que a lo declarado (p. ej. Jaccard < 0.5 entre vocabularios de contenedores).
UMBRAL_FEATURE = 0.5


def _canonico(valor: object) -> str:
    """Representación estable para comparar elementos de una lista (Jaccard)."""
    if isinstance(valor, bool):
        return f"bool:{valor}"
    if isinstance(valor, (int, float)):
        return f"num:{float(valor)!r}"
    if isinstance(valor, str):
        return f"str:{valor}"
    if isinstance(valor, Mapping):
        return "obj:" + json.dumps(valor, ensure_ascii=False, sort_keys=True, default=str)
    if isinstance(valor, (list, tuple)):
        return "list:" + json.dumps(list(valor), ensure_ascii=False, sort_keys=True, default=str)
    return f"{type(valor).__name__}:{valor!r}"


def _distancia_jaccard(a: Iterable[object], b: Iterable[object]) -> float:
    conjunto_a = {_canonico(elemento) for elemento in a}
    conjunto_b = {_canonico(elemento) for elemento in b}
    union = conjunto_a | conjunto_b
    if not union:
        return 0.0
    return 1.0 - len(conjunto_a & conjunto_b) / len(union)


def _distancia_numerica(a: float, b: float) -> float:
    escala = max(abs(a), abs(b))
    if escala == 0.0:
        return 0.0
    return min(abs(a - b) / escala, 1.0)


def _distancia_mapeo(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    claves = set(a) | set(b)
    if not claves:
        return 0.0
    total = 0.0
    for clave in claves:
        if clave not in a or clave not in b:
            total += 1.0
        else:
            total += _distancia_valor(a[clave], b[clave])
    return total / len(claves)


def _distancia_valor(a: object, b: object) -> float:
    """Distancia normalizada entre dos valores de fingerprint."""
    if isinstance(a, bool) or isinstance(b, bool):
        return 0.0 if isinstance(a, bool) and isinstance(b, bool) and a is b else 1.0
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return _distancia_numerica(float(a), float(b))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return _distancia_mapeo(a, b)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return _distancia_jaccard(a, b)
    if isinstance(a, str) and isinstance(b, str):
        return 0.0 if a == b else 1.0
    if a is None and b is None:
        return 0.0
    return 1.0


def _promedio_por_clave(
    fp: Mapping[str, Any],
    conocido: Mapping[str, Any],
    claves: Iterable[str],
) -> float:
    claves = list(claves)
    if not claves:
        return 0.0
    total = 0.0
    for clave in claves:
        if clave not in fp or clave not in conocido:
            total += 1.0
        else:
            total += _distancia_valor(fp[clave], conocido[clave])
    return total / len(claves)


def distancia_fingerprint(
    fp: Mapping[str, Any], fp_conocido: Mapping[str, Any]
) -> float:
    """Distancia promedio sobre la unión de claves. Simétrica y en ``[0, 1]``."""
    if not isinstance(fp, Mapping) or not isinstance(fp_conocido, Mapping):
        raise TypeError("ambos fingerprints deben ser objetos tipo mapping")
    return _promedio_por_clave(fp, fp_conocido, set(fp) | set(fp_conocido))


def _normalizar_entrada(entrada: object, posicion: int) -> tuple[str, Mapping[str, Any], bool]:
    """Devuelve ``(id, conocido, completo)``.

    ``completo`` es ``True`` para un fingerprint entero; ``False`` para el
    predicado parcial de un perfil, que solo se compara en sus propias claves.
    """
    if isinstance(entrada, Mapping):
        id_perfil = entrada.get("id")
        if "fingerprint" in entrada:
            conocido = entrada["fingerprint"]
            completo = True
        else:
            conocido = entrada.get("predicado")
            completo = False
    else:
        id_perfil = getattr(entrada, "id", None)
        fingerprint = getattr(entrada, "fingerprint", None)
        if fingerprint is not None:
            conocido = fingerprint
            completo = True
        else:
            conocido = getattr(entrada, "predicado", None)
            completo = False
    if not isinstance(id_perfil, str) or not id_perfil.strip():
        raise ValueError(f"perfil #{posicion} sin id válido")
    if not isinstance(conocido, Mapping):
        raise ValueError(
            f"perfil {id_perfil!r} sin 'fingerprint' ni 'predicado' (objeto JSON)"
        )
    return id_perfil, conocido, completo


def evaluar_novedad(
    fp: Mapping[str, Any], perfiles: Iterable[object]
) -> dict[str, Any]:
    """Mide qué tan lejos está ``fp`` de los perfiles conocidos.

    Devuelve ``conocido`` (hay un perfil dentro de ``UMBRAL_NOVEDAD``),
    ``distancia`` (la mínima), ``features_nuevas`` (claves que ningún perfil
    declara o que quedan a más de ``UMBRAL_FEATURE``) y ``perfil_sugerido``
    (id del más cercano, o ``None`` si el formato es desconocido).

    Regla dura: si la distancia mínima supera el umbral, **no** se sugiere un
    perfil solo; se degrada a ``formato_desconocido``.
    """
    if not isinstance(fp, Mapping):
        raise TypeError("el fingerprint debe ser un objeto tipo mapping")

    conocidos = sorted(
        (_normalizar_entrada(entrada, posicion) for posicion, entrada in enumerate(perfiles)),
        key=lambda item: (item[0], item[1].__class__.__name__),
    )

    if not conocidos:
        return {
            "conocido": False,
            "distancia": 1.0,
            "features_nuevas": sorted(str(clave) for clave in fp),
            "perfil_sugerido": None,
        }

    distancias: list[tuple[float, str]] = []
    for id_perfil, conocido, completo in conocidos:
        if completo:
            distancia = distancia_fingerprint(fp, conocido)
        else:
            # Un predicado parcial solo habla de sus claves; una base vacía no
            # aporta información de formato y no puede declarar "conocido".
            distancia = (
                _promedio_por_clave(fp, conocido, conocido.keys())
                if conocido
                else 1.0
            )
        distancias.append((distancia, id_perfil))

    distancia_minima, id_sugerido = min(distancias, key=lambda item: (item[0], item[1]))
    conocido = distancia_minima <= UMBRAL_NOVEDAD
    perfil_sugerido = id_sugerido if conocido else None

    features_nuevas: list[str] = []
    for clave, valor in fp.items():
        distancias_clave = []
        for _, conocido_fp, _ in conocidos:
            if clave in conocido_fp:
                distancias_clave.append(_distancia_valor(valor, conocido_fp[clave]))
            else:
                distancias_clave.append(1.0)
        if min(distancias_clave) > UMBRAL_FEATURE:
            features_nuevas.append(str(clave))

    return {
        "conocido": conocido,
        "distancia": round(distancia_minima, 6),
        "features_nuevas": sorted(features_nuevas),
        "perfil_sugerido": perfil_sugerido,
    }
