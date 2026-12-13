#!/usr/bin/env python3
"""Prueba manual de la rueda del panel izquierdo (necesita X11).

Uso:
    DISPLAY=:0 python3 tests/manual_rueda.py [carpeta]

Abre la ventana real del verificador sobre ``carpeta`` (por defecto
~/Desktop/auditoria-2026-12-13). No se oculta: el canvas necesita geometría
mapeada para tener ``scrollregion`` y las tarjetas reales.

Verifica, generando ``<Button-5>`` con ``event_generate``:

  * sobre una tarjeta (una etiqueta y un Entry) el ``yview`` del canvas cambia;
  * sobre el ``Text`` del panel derecho el canvas NO se mueve (el Text sigue
    scrolleando su propio contenido).

Sale con código 0 si todo pasa y 1 si algo falla. No escribe nada: solo lee la
carpeta de documentos y los proyectos existentes.
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "console"))

from verificador import Verificador, listar_documentos  # noqa: E402

CARPETA_POR_DEFECTO = Path.home() / "Desktop" / "auditoria-2026-12-13"


def _descendientes(widget: tk.Misc):
    for hijo in widget.winfo_children():
        yield hijo
        yield from _descendientes(hijo)


def _visibles(app: Verificador, clase: str) -> list[tk.Misc]:
    tope = app.lienzo.winfo_rooty()
    fondo = tope + app.lienzo.winfo_height()
    return [
        widget
        for widget in _descendientes(app.lienzo)
        if widget.winfo_class() == clase
        and widget.winfo_ismapped()
        and tope + 8 < widget.winfo_rooty() < fondo - 8
    ]


def _probar_rueda(app: Verificador, widget: tk.Misc, nombre: str) -> tuple[bool, str]:
    app.lienzo.yview_moveto(0.0)
    app.update()
    antes = app.lienzo.yview()
    widget.event_generate("<Button-5>", x=3, y=3)
    app.update()
    despues = app.lienzo.yview()
    ok = antes != despues
    return ok, f"{nombre:22} yview {antes} -> {despues}"


def main(argv: list[str]) -> int:
    carpeta = Path(argv[1]).expanduser() if len(argv) > 1 else CARPETA_POR_DEFECTO
    if not carpeta.is_dir():
        print(f"[error] no existe la carpeta: {carpeta}", file=sys.stderr)
        return 2
    documentos = listar_documentos(carpeta)
    if not documentos:
        print(f"[error] la carpeta no tiene documentos: {carpeta}", file=sys.stderr)
        return 2

    # empezar_en garantiza tarjetas aunque todos los JSON estén al día.
    app = Verificador(carpeta=carpeta, empezar_en=documentos[0].name)
    try:
        limite = time.monotonic() + 40
        while time.monotonic() < limite:
            app.update()
            if app.cargado:
                break
            time.sleep(0.02)
        if not app.cargado:
            print(
                f"[error] no se cargó el documento · estado={app.var_estado.get()!r} "
                f"· guardado={app.var_guardado.get()!r}",
                file=sys.stderr,
            )
            return 1

        resultados: list[tuple[bool, str]] = []
        etiquetas = _visibles(app, "Label")
        entradas = _visibles(app, "Entry")
        if etiquetas:
            resultados.append(_probar_rueda(app, etiquetas[len(etiquetas) // 2], "tarjeta/Label"))
        if entradas:
            resultados.append(_probar_rueda(app, entradas[0], "tarjeta/Entry"))
        if not resultados:
            print("[error] no se encontraron widgets de tarjeta", file=sys.stderr)
            return 1

        # El Text del panel derecho scrollea su contenido, nunca el canvas.
        app.lienzo.yview_moveto(0.5)
        app.update()
        antes_canvas = app.lienzo.yview()
        antes_texto = app.doc.yview()
        app.doc.event_generate("<Button-5>", x=5, y=5)
        app.update()
        despues_canvas = app.lienzo.yview()
        despues_texto = app.doc.yview()
        ok_texto = antes_canvas == despues_canvas
        resultados.append(
            (
                ok_texto,
                f"panel derecho/Text   canvas {antes_canvas} -> {despues_canvas} "
                f"· Text {antes_texto} -> {despues_texto}",
            )
        )

        print(f"documento: {app.documento.name} · canvas: {app.lienzo.cget('scrollregion')}")
        for ok, detalle in resultados:
            print(("OK   " if ok else "FALLA") + " " + detalle)
        if not all(ok for ok, _ in resultados):
            return 1
        return 0
    finally:
        app.destroy()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
