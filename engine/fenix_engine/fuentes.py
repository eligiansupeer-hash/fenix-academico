"""Selección única de la fuente rectora de un proyecto.

Regla determinista, sin priorizar nombres de archivo:
1. Rol explícito en ``proyecto.json`` (o en la fuente): programa/rectora/principal.
2. Sin rol: se parsea cada fuente con texto y gana la de mejor calidad
   (nivel del gate, puntos, unidades, citas).
3. Empate: nombre de archivo ascendente (solo desempate).
"""

from __future__ import annotations

_ROLES_RECTORA = {"programa", "rectora", "principal", "fuente_rectora"}
_ORDEN_CALIDAD = {"ok": 4, "dudoso": 3, "no_aplica": 2, "fallido": 1}


def rol_declarado(meta: dict, fuente: dict) -> str:
    """Rol explícito de una fuente según ``proyecto.json`` (o el ingest)."""
    meta = meta if isinstance(meta, dict) else {}
    claves = [str(fuente.get("id") or ""), str(fuente.get("archivo") or "")]
    roles = meta.get("roles")
    if isinstance(roles, dict):
        for clave in claves:
            if clave and clave in roles:
                return str(roles[clave]).strip().lower()
    elif isinstance(roles, list):
        for item in roles:
            if not isinstance(item, dict):
                continue
            if item.get("id") in claves or item.get("archivo") in claves:
                return str(item.get("rol") or "").strip().lower()
    for campo in ("fuente_rectora", "fuente_principal"):
        valor = str(meta.get(campo) or "").strip()
        if valor and valor in claves:
            return "rectora"
    return str(fuente.get("rol") or "").strip().lower()


def calidad_parseo(resultado: dict) -> tuple[int, int, int, int]:
    """Clave de calidad del parseo: nivel, luego riqueza de la estructura."""
    nivel = _ORDEN_CALIDAD.get(
        (resultado.get("calidad") or {}).get("nivel", ""), 0
    )
    puntos = sum(len(u.get("puntos", [])) for u in resultado.get("unidades", []))
    return (
        nivel,
        puntos,
        len(resultado.get("unidades", [])),
        len(resultado.get("citas", [])),
    )


def elegir_fuente_rectora(
    meta: dict, fuentes: list[dict], parsear_fn=None
) -> tuple[dict, dict | None]:
    """Elige la fuente rectora y, si hubo que comparar, su parseo ya hecho.

    ``fuentes`` debe ser la lista de fuentes de ``extracted.json``. Si ninguna
    trae texto, devuelve la primera fuente y ``None`` (compatibilidad).
    """
    fuentes = [f for f in fuentes or [] if isinstance(f, dict)]
    if not fuentes:
        return {}, None
    if parsear_fn is None:
        from .parse import parsear as parsear_fn  # import diferido sin ciclo

    con_texto = [f for f in fuentes if f.get("texto")]
    if not con_texto:
        return fuentes[0], None

    explicitas = sorted(
        (f for f in con_texto if rol_declarado(meta or {}, f) in _ROLES_RECTORA),
        key=lambda f: str(f.get("archivo") or f.get("id") or ""),
    )
    if explicitas:
        elegida = explicitas[0]
        return elegida, parsear_fn(
            elegida.get("texto", []), str(elegida.get("id") or "F01")
        )

    evaluadas = [
        (f, parsear_fn(f.get("texto", []), str(f.get("id") or "F01")))
        for f in con_texto
    ]
    evaluadas.sort(
        key=lambda par: (
            tuple(-valor for valor in calidad_parseo(par[1])),
            str(par[0].get("archivo") or par[0].get("id") or ""),
        )
    )
    return evaluadas[0]


def fuente_de_extraido(
    extraido: dict,
    meta: dict | None = None,
    parsed: dict | None = None,
    parsear_fn=None,
) -> dict:
    """Fuente rectora de un ``extracted.json`` (o ``{}`` si no hay fuentes).

    Si ``parsed`` ya declara ``fuente_rectora`` y esa fuente existe, se usa sin
    volver a parsear. Si no, delega en :func:`elegir_fuente_rectora`.
    """
    if not isinstance(extraido, dict):
        return {}
    fuentes = [f for f in extraido.get("fuentes") or [] if isinstance(f, dict)]
    if not fuentes:
        return {}
    if isinstance(parsed, dict):
        rectora = str(parsed.get("fuente_rectora") or "")
        if rectora:
            for fuente in fuentes:
                if str(fuente.get("id") or "") == rectora:
                    return fuente
    fuente, _ = elegir_fuente_rectora(
        meta or {}, fuentes, parsear_fn=parsear_fn
    )
    return fuente


def paginas_de_fuente(fuente: dict) -> list[dict]:
    """Normaliza el texto de una fuente a ``[{"pagina", "texto"}]``."""
    paginas: list[dict] = []
    for indice, pagina in enumerate((fuente or {}).get("texto") or [], 1):
        if isinstance(pagina, dict):
            texto = pagina.get("texto") or ""
            numero = pagina.get("pagina") or indice
        else:
            texto = str(pagina or "")
            numero = indice
        paginas.append({"pagina": numero, "texto": texto})
    return paginas
