"""Exportación legible: estructura parseada -> markdown para revisión humana."""

from __future__ import annotations

from pathlib import Path

from .paths import leer_json


def exportar_markdown(ruta: Path) -> Path:
    datos = leer_json(ruta / "work" / "parsed.json")
    meta = leer_json(ruta / "proyecto.json")
    calidad = datos.get("calidad", {})

    lineas = [
        f"# {meta.get('catedra') or meta.get('id')}",
        "",
        f"- **Proyecto:** `{meta.get('id')}`",
        f"- **Carrera:** {meta.get('carrera') or '—'}",
        f"- **Tipo de documento:** {datos.get('tipo_documento', '?')}",
        f"- **Calidad:** {calidad.get('nivel', '?')} "
        f"({', '.join(calidad.get('motivos', [])) or 'sin observaciones'})",
        f"- **Jerarquía detectada:** {datos.get('estilo_jerarquia', '?')}",
        "",
    ]

    segmentos = datos.get("segmentos") or []
    if segmentos:
        lineas += ["## Segmentos (un PDF con varios programas)", ""]
        lineas += ["| nivel | unidades | puntos | asignatura |", "|---|---|---|---|"]
        for s in segmentos:
            lineas.append(
                f"| {s['nivel']} | {s['unidades']} | {s['puntos']} | {s['asignatura']} |"
            )
        lineas.append("")

    lineas += ["## Unidades y puntos", ""]
    for u in datos.get("unidades", []):
        titulo = "" if u["titulo"].strip() == u["etiqueta"].strip() else f" — {u['titulo']}"
        lineas.append(f"### {u['etiqueta']}{titulo}  ")
        lineas.append(f"*página {u['pagina']}*")
        lineas.append("")
        for p in u["puntos"]:
            lineas.append(f"- `{p['codigo']}` (p. {p['pagina']}) {p['titulo']}")
        if u.get("cuerpo"):
            recorte = u["cuerpo"][:400]
            lineas += ["", f"> {recorte}{'…' if len(u['cuerpo']) > 400 else ''}", ""]
        lineas.append("")

    citas = datos.get("citas", [])
    lineas += ["## Bibliografía", "", f"{len(citas)} entradas aceptadas.", ""]
    for c in citas:
        marca = "✓" if c.get("confianza") == "alta" else "?"
        lineas.append(
            f"- {marca} p. {c['pagina']} · {c.get('anio') or 's/f'} · "
            f"{c['autores'][0] if c['autores'] else '—'} — {c['titulo'][:90]}"
        )

    rechazadas = datos.get("citas_rechazadas", [])
    if rechazadas:
        lineas += ["", f"### Rechazadas ({len(rechazadas)}) — para revisar", ""]
        for r in rechazadas[:40]:
            lineas.append(f"- p. {r['pagina']} · `{r['motivo']}` · {r['cruda'][:100]}")

    destino = ruta / "out" / f"{meta.get('id', 'proyecto')}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return destino
