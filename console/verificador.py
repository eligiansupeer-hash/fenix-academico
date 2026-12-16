#!/usr/bin/env python3
"""Verificador humano de lo que produjo el parser.

Ventana de dos paneles:

  - izquierda: una fila por unidad y por punto, con casillas para marcar
    errores, un editor multilínea para la corrección y una nota;
  - derecha: dos solapas. «Texto extraído» muestra el documento completo,
    legible, seleccionable y copiable (la copia la hace la usuaria con
    Ctrl+C: la app no toca el portapapeles). «Documento original» muestra
    la página real del PDF rasterizada, con navegación y zoom, para poder
    contrastar negritas, tamaños y sangrías contra lo que dijo el parser.

Abajo, contadores en vivo y dos botones: guardar el JSON de verificación y
abrir la carpeta donde quedó. La UI no procesa: llama a los verbos del motor
en un hilo y muestra lo que reportan.

Uso:
    python console/verificador.py <archivo.pdf|docx> [--proyecto nombre]
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import tokenize
import traceback
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine import parse as modulo_parser  # noqa: E402
from fenix_engine.categorias import (  # noqa: E402
    clave_categoria,
    etiquetas_categoria,
    registrar_categoria,
)
from fenix_engine.formatos import ENTRADAS as EXTENSIONES  # noqa: E402
from fenix_engine.parse import PARSER_HASH, PARSER_VERSION  # noqa: E402
from fenix_engine.paths import home as fenix_home  # noqa: E402
from fenix_engine.paths import slug as fenix_slug  # noqa: E402
from fenix_engine.verdad import (  # noqa: E402
    NIVELES_ESTRUCTURALES,
    PLANTILLA_VERSION,
    etiqueta_nivel_estructural,
    firma_plantilla,
    marcar_validacion_humana,
    normalizar_nivel_estructural,
    normalizar_notas,
    normalizar_validacion,
    validacion_esta_firmada,
    validacion_vacia,
    version_plantilla,
)
from fenix_engine.verdad import normalizar as normalizar_verdad  # noqa: E402

TITULO = "Fénix · Verificación"
RUTA_PARSER = Path(modulo_parser.__file__).resolve()
PATRON_PAGINA = re.compile(r"^──────── pág\. (\d+)/(\d+) ────────$", re.MULTILINE)
PATRON_DOCUMENTOS = " ".join(f"*{extension}" for extension in sorted(EXTENSIONES))


def listar_documentos(carpeta: Path) -> list[Path]:
    """Documentos revisables de una carpeta, ordenados por nombre."""
    return sorted(
        (
            archivo
            for archivo in carpeta.iterdir()
            if archivo.is_file()
            and archivo.suffix.lower() in EXTENSIONES
            and not archivo.name.startswith(".")
            and not archivo.name.startswith("~$")
        ),
        key=lambda archivo: archivo.name.casefold(),
    )


# Estados de la plantilla humana por documento. «Completa» es la verdad
# guardada (verdad/verdad.json válida y con contenido); un borrador automático
# todavía no cuenta como plantilla terminada.
ESTADO_COMPLETA = "completa"
ESTADO_ANTERIOR = "version_anterior"
ESTADO_INCOMPLETA = "incompleta"
ESTADO_BORRADOR = "borrador"
ESTADO_SIN_PLANTILLA = "sin_plantilla"
ETIQUETA_ESTADO = {
    ESTADO_SIN_PLANTILLA: "SIN PLANTILLA",
    ESTADO_ANTERIOR: "VERSIÓN ANTERIOR",
    ESTADO_INCOMPLETA: "DATOS INCOMPLETOS",
    ESTADO_BORRADOR: "BORRADOR",
    ESTADO_COMPLETA: "CON PLANTILLA",
}
# Colores de fila del selector de archivos (fondo, texto, borde).
COLORES_ESTADO = {
    ESTADO_SIN_PLANTILLA: ("#fff3d1", "#6b4a00", "#e0b44c"),
    ESTADO_ANTERIOR: ("#eee1fa", "#4c2a78", "#b28bd8"),
    ESTADO_INCOMPLETA: ("#ffe8d2", "#7a3b00", "#e09a55"),
    ESTADO_BORRADOR: ("#e1f0fc", "#0b4d78", "#7fb4dd"),
    ESTADO_COMPLETA: ("#e2f5e9", "#155c39", "#7cc49b"),
}


# Capa visible del selector: 4 colores con prioridad explícita.
#   rojo    = plantilla creada por IA, todavía sin validación humana íntegra;
#   amarillo= faltan datos / versión anterior / borrador / sin validar;
#   verde   = validada por humano con firma SHA-256 del contenido vigente;
#   blanco  = no hay plantilla todavía.
VISIBLE_IA = "ia_pendiente"
VISIBLE_FALTAN = "faltan_datos"
VISIBLE_VALIDADA = "validado_humano"
VISIBLE_SIN = "sin_plantilla"
COLORES_VISIBLE = {
    VISIBLE_SIN: ("#ffffff", "#4b5563", "#c7ccd4"),
    VISIBLE_FALTAN: ("#fff3d1", "#6b4a00", "#e0b44c"),
    VISIBLE_VALIDADA: ("#e2f5e9", "#155c39", "#7cc49b"),
    VISIBLE_IA: ("#fde2e2", "#8a1c1c", "#d98282"),
}
SIMBOLOS_VISIBLE = {
    VISIBLE_SIN: "○",
    VISIBLE_FALTAN: "●",
    VISIBLE_VALIDADA: "✓",
    VISIBLE_IA: "!",
}


def origen_plantilla_entorno() -> str:
    """Origen inicial de una plantilla creada desde cero en esta UI.

    Las automatizaciones lanzan la UI con ``FENIX_ORIGEN_PLANTILLA=ia`` (o
    ``FENIX_PLANTILLA_ORIGEN=ia`` / ``FENIX_ORIGEN_IA=1``): toda plantilla
    nueva queda marcada como creada por IA y roja hasta que la humana la
    valide. Sin esa variable, una persona creando a mano es ``humano``.
    """
    valor = (
        os.environ.get("FENIX_ORIGEN_PLANTILLA")
        or os.environ.get("FENIX_PLANTILLA_ORIGEN")
        or os.environ.get("FENIX_ORIGEN_IA")
        or ""
    ).strip().lower()
    if valor in ("ia", "ai", "1", "true", "si", "sí", "yes"):
        return "ia"
    return "humano"


def _clasificar_visible(
    *,
    origen: str,
    validado_por_humano: bool,
    firma_ok: bool,
    requiere_revalidacion: bool,
    estado_tecnico: str,
    tiene_plantilla: bool,
    es_borrador: bool = False,
) -> dict:
    """Decide color, etiqueta y prioridad de una plantilla para el selector."""
    origen = origen if origen in ("legado", "humano", "ia") else "legado"
    if not tiene_plantilla:
        clave = VISIBLE_SIN
        etiqueta = "SIN PLANTILLA"
    elif firma_ok:
        clave = VISIBLE_VALIDADA
        etiqueta = "VALIDADO POR HUMANO"
    elif origen == "ia":
        clave = VISIBLE_IA
        if requiere_revalidacion or (validado_por_humano and not firma_ok):
            etiqueta = "IA · CAMBIÓ TRAS VALIDAR · REVISAR"
        else:
            etiqueta = "IA · PENDIENTE DE REVISIÓN"
    else:
        clave = VISIBLE_FALTAN
        if requiere_revalidacion or (validado_por_humano and not firma_ok):
            etiqueta = "CAMBIÓ TRAS VALIDAR · REVALIDAR"
        elif origen == "legado":
            if estado_tecnico == ESTADO_ANTERIOR:
                etiqueta = "FALTAN DATOS · VERSIÓN ANTERIOR"
            elif estado_tecnico == ESTADO_INCOMPLETA:
                etiqueta = "LEGADO · FALTAN DATOS"
            elif es_borrador or estado_tecnico == ESTADO_BORRADOR:
                etiqueta = "LEGADO · BORRADOR SIN VALIDAR"
            else:
                etiqueta = "LEGADO · SIN VALIDAR"
        elif es_borrador or estado_tecnico == ESTADO_BORRADOR:
            etiqueta = "BORRADOR · SIN VALIDAR"
        elif estado_tecnico == ESTADO_ANTERIOR:
            etiqueta = "FALTAN DATOS · VERSIÓN ANTERIOR"
        elif estado_tecnico == ESTADO_INCOMPLETA:
            etiqueta = "FALTAN DATOS · SIN VALIDAR"
        else:
            etiqueta = "PENDIENTE DE VALIDAR"
    bg, fg, borde = COLORES_VISIBLE[clave]
    return {
        "clave": clave,
        "estado": clave,
        "etiqueta": etiqueta,
        "color": (bg, fg, borde),
        "bg": bg,
        "fg": fg,
        "borde": borde,
        "simbolo": SIMBOLOS_VISIBLE[clave],
        "pendiente": clave != VISIBLE_VALIDADA,
        "origen": origen,
        "validado": bool(firma_ok),
        "firma_ok": bool(firma_ok),
        "validado_por_humano": bool(validado_por_humano),
        "requiere_revalidacion": bool(requiere_revalidacion),
        "estado_tecnico": estado_tecnico,
    }


def info_plantilla_en_verdad(carpeta_verdad: Path) -> dict:
    """Estado visible (color/etiqueta/motivo) de la plantilla de un proyecto."""
    carpeta = Path(carpeta_verdad)
    verdad = carpeta / "verdad.json"
    borrador = carpeta / "borrador.json"
    fuente = fuente_plantilla(verdad, borrador)
    if fuente is None:
        return _clasificar_visible(
            origen="legado",
            validado_por_humano=False,
            firma_ok=False,
            requiere_revalidacion=False,
            estado_tecnico=ESTADO_SIN_PLANTILLA,
            tiene_plantilla=False,
        )
    try:
        datos = json.loads(fuente.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = None
    if not isinstance(datos, dict):
        return _clasificar_visible(
            origen="humano",
            validado_por_humano=False,
            firma_ok=False,
            requiere_revalidacion=False,
            estado_tecnico=ESTADO_BORRADOR,
            tiene_plantilla=True,
            es_borrador=True,
        )
    es_borrador = fuente == borrador
    tiene_contenido = bool(
        datos.get("nodos")
        or datos.get("citas_generales")
        or datos.get("tarjetas_ui")
    )
    if es_borrador or not tiene_contenido:
        estado_tecnico = ESTADO_BORRADOR
    elif version_plantilla(datos) < PLANTILLA_VERSION:
        estado_tecnico = ESTADO_ANTERIOR
    else:
        orden = datos.get("orden_corpus")
        anti = datos.get("anti_ejemplos")
        if (
            not isinstance(orden, list)
            or not orden
            or "anti_ejemplos" not in datos
            or not isinstance(anti, list)
        ):
            estado_tecnico = ESTADO_INCOMPLETA
        else:
            estado_tecnico = ESTADO_COMPLETA
    val = normalizar_validacion(datos.get("validacion"))
    origen = val["origen"]
    if not isinstance(datos.get("validacion"), dict) and es_borrador:
        # Borrador viejo sin bloque: es trabajo humano sin guardar.
        origen = "humano"
    return _clasificar_visible(
        origen=origen,
        validado_por_humano=val["validado_por_humano"],
        firma_ok=validacion_esta_firmada(datos),
        requiere_revalidacion=val["requiere_revalidacion"],
        estado_tecnico=estado_tecnico,
        tiene_plantilla=True,
        es_borrador=es_borrador,
    )


def info_plantilla_proyecto(proyecto: str | None) -> dict:
    """Estado visible para el proyecto con id/slug ``proyecto``."""
    if not proyecto:
        return _clasificar_visible(
            origen="legado",
            validado_por_humano=False,
            firma_ok=False,
            requiere_revalidacion=False,
            estado_tecnico=ESTADO_SIN_PLANTILLA,
            tiene_plantilla=False,
        )
    return info_plantilla_en_verdad(
        fenix_home() / fenix_slug(proyecto) / "verdad"
    )


def info_plantilla_documento(documento: Path) -> dict:
    """Estado visible de la plantilla que corresponde al archivo ``documento``."""
    return info_plantilla_proyecto(documento.stem)


def programas_visibles_selector(
    documentos: list[Path],
    info_de,
    *,
    solo_pendientes: bool = False,
) -> list[dict]:
    """Filas del selector con color visible; el filtro oculta solo verdes."""
    filas: list[dict] = []
    for documento in documentos:
        try:
            info = info_de(documento)
        except Exception:  # noqa: BLE001 - el selector nunca rompe por un estado
            info = None
        if not isinstance(info, dict):
            info = info_plantilla_documento(documento)
        pendiente = bool(info.get("pendiente", info.get("clave") != VISIBLE_VALIDADA))
        fila = {
            "documento": documento,
            "info": info,
            **info,
            "pendiente": pendiente,
            "visible": pendiente or not solo_pendientes,
        }
        filas.append(fila)
    return filas


def carpeta_programas_por_defecto() -> Path:
    """Carpeta que abre el selector: la del corpus de pruebas si existe."""
    entorno = os.environ.get("FENIX_CARPETA_PROGRAMAS")
    if entorno:
        ruta = Path(entorno).expanduser()
        if ruta.is_dir():
            return ruta
    for candidata in (
        Path.home() / "Desktop" / "corpus-pruebas",
        Path.home() / "Desktop" / "corpus-programas",
        Path.home() / "Desktop",
    ):
        if candidata.is_dir():
            return candidata
    return Path.home()


def estado_plantilla_en_verdad(carpeta_verdad: Path) -> str:
    """Estado de la plantilla dentro de ``<proyecto>/verdad``.

    ``completa`` solo si ``verdad.json`` existe, es JSON válido y tiene
    contenido (nodos o citas generales). Un JSON vacío o corrupto y un
    ``borrador.json`` quedan como ``borrador``; sin ninguno, ``sin_plantilla``.
    """
    verdad = carpeta_verdad / "verdad.json"
    if verdad.is_file():
        try:
            datos = json.loads(verdad.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ESTADO_BORRADOR
        if isinstance(datos, dict) and (
            datos.get("nodos")
            or datos.get("citas_generales")
            or datos.get("tarjetas_ui")
        ):
            # Las plantillas anteriores a la UI unificada (versión 3) se
            # conservan intactas pero se marcan para rehacerlas/versionarlas.
            if PLANTILLA_VERSION > 2:
                version = datos.get("plantilla_version")
                if (
                    isinstance(version, bool)
                    or not isinstance(version, int)
                    or version < PLANTILLA_VERSION
                ):
                    return ESTADO_ANTERIOR
            # Plantillas viejas sin campos de corpus quedan incompletas.
            orden = datos.get("orden_corpus")
            anti = datos.get("anti_ejemplos")
            if (
                not isinstance(orden, list)
                or not orden
                or "anti_ejemplos" not in datos
                or not isinstance(anti, list)
            ):
                return ESTADO_INCOMPLETA
            return ESTADO_COMPLETA
        return ESTADO_BORRADOR
    if (carpeta_verdad / "borrador.json").is_file():
        return ESTADO_BORRADOR
    return ESTADO_SIN_PLANTILLA


def estado_plantilla_proyecto(proyecto: str | None) -> str:
    """Estado de la plantilla del proyecto con id/slug ``proyecto``."""
    if not proyecto:
        return ESTADO_SIN_PLANTILLA
    return estado_plantilla_en_verdad(
        fenix_home() / fenix_slug(proyecto) / "verdad"
    )


def estado_plantilla_documento(documento: Path) -> str:
    """Estado de la plantilla que corresponde al archivo ``documento``."""
    return estado_plantilla_proyecto(documento.stem)


def etiqueta_estado_plantilla(estado: str) -> str:
    return ETIQUETA_ESTADO.get(estado, ETIQUETA_ESTADO[ESTADO_SIN_PLANTILLA])


def color_estado_plantilla(estado: str) -> tuple[str, str, str]:
    return COLORES_ESTADO.get(estado, COLORES_ESTADO[ESTADO_SIN_PLANTILLA])


def programas_para_selector(
    documentos: list[Path],
    estado_de,
    *,
    solo_pendientes: bool = True,
) -> list[dict]:
    """Filas del selector: archivo, estado y si se muestra.

    ``solo_pendientes`` oculta únicamente las plantillas completas; deja
    visibles las que no tienen plantilla y los borradores. El filtro es
    dinámico: se recalcula con ``estado_de`` cada vez que se abre o actualiza
    el selector.
    """
    filas: list[dict] = []
    for documento in documentos:
        estado = estado_de(documento)
        pendiente = estado != ESTADO_COMPLETA
        filas.append(
            {
                "documento": documento,
                "estado": estado,
                "etiqueta": etiqueta_estado_plantilla(estado),
                "pendiente": pendiente,
                "visible": pendiente or not solo_pendientes,
            }
        )
    return filas


def elegir_programa_selector(
    parent: tk.Misc,
    carpeta: Path,
    estado_de,
    *,
    titulo: str = "Elegir programa de cátedra",
    solo_pendientes: bool = False,
) -> Path | None:
    """Abre el selector con colores y filtro; devuelve el archivo elegido.

    Por defecto muestra todos los programas con su color visible: rojo (IA
    pendiente), amarillo (faltan datos/sin validar), verde (validado por
    humano) y blanco (sin plantilla). El filtro opcional oculta solo verdes.
    """
    dialogo = _SelectorProgramas(
        parent,
        carpeta,
        estado_de,
        titulo=titulo,
        solo_pendientes=solo_pendientes,
    )
    parent.wait_window(dialogo)
    return dialogo.resultado


class _SelectorProgramas(tk.Toplevel):
    """Selector propio de archivos con estado de plantilla por color."""

    def __init__(
        self,
        parent: tk.Misc,
        carpeta: Path,
        estado_de,
        *,
        titulo: str,
        solo_pendientes: bool,
    ) -> None:
        super().__init__(parent)
        self.title(titulo)
        self.configure(bg=BG)
        self.geometry("760x560")
        self.minsize(620, 420)
        self.transient(parent)
        self.resultado: Path | None = None
        self.carpeta = Path(carpeta)
        self.estado_de = estado_de
        self._filas: list[dict] = []
        self.var_solo = tk.BooleanVar(value=solo_pendientes)
        self.var_resumen = tk.StringVar(value="")
        self.var_carpeta = tk.StringVar(value=str(self.carpeta))

        marco = ttk.Frame(self, padding=(14, 12))
        marco.pack(fill="both", expand=True)
        ttk.Label(
            marco,
            text=titulo,
            style="Titulo.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            marco,
            textvariable=self.var_carpeta,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        controles = ttk.Frame(marco)
        controles.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(
            controles,
            text="Ocultar los ya validados por humano (verdes)",
            variable=self.var_solo,
            command=self._poblar,
        ).pack(side="left")
        ttk.Button(
            controles, text="Actualizar", command=self._poblar
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            controles, text="Otra carpeta…", command=self._cambiar_carpeta
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            controles, text="Examinar archivo…", command=self._examinar
        ).pack(side="right")

        self.arbol = ttk.Treeview(
            marco,
            columns=("estado", "archivo"),
            show="headings",
            selectmode="browse",
            height=14,
        )
        self.arbol.heading("estado", text="Estado")
        self.arbol.heading("archivo", text="Programa")
        self.arbol.column("estado", width=150, stretch=False, anchor="w")
        self.arbol.column("archivo", width=540, stretch=True, anchor="w")
        for estado, (bg, fg, _borde) in COLORES_VISIBLE.items():
            self.arbol.tag_configure(estado, background=bg, foreground=fg)
        self.arbol.pack(fill="both", expand=True)
        self.arbol.bind("<Double-1>", lambda _e: self._elegir())
        self.arbol.bind("<Return>", lambda _e: self._elegir())
        barra = ttk.Scrollbar(
            marco, orient="vertical", command=self.arbol.yview
        )
        self.arbol.configure(yscrollcommand=barra.set)
        barra.place(relx=1.0, rely=0.20, relheight=0.70, anchor="ne")
        self.bind("<Escape>", lambda _e: self._cancelar())

        pie = ttk.Frame(marco)
        pie.pack(fill="x", pady=(8, 0))
        ttk.Label(
            pie, textvariable=self.var_resumen, style="Muted.TLabel"
        ).pack(side="left")
        ttk.Button(pie, text="Cancelar", command=self._cancelar).pack(
            side="right", padx=(6, 0)
        )
        ttk.Button(
            pie, text="Abrir programa", command=self._elegir
        ).pack(side="right")
        self._poblar()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _info(self, documento: Path) -> dict:
        try:
            valor = self.estado_de(documento)
        except Exception:  # noqa: BLE001 - el selector nunca rompe por un estado
            valor = None
        if isinstance(valor, dict):
            return valor
        # Compatibilidad con callbacks viejos que devolvían estado técnico.
        return info_plantilla_documento(documento)

    def _poblar(self) -> None:
        if not self.carpeta.is_dir():
            self._filas = []
            self.arbol.delete(*self.arbol.get_children())
            self.var_resumen.set("La carpeta no existe.")
            return
        documentos = listar_documentos(self.carpeta)
        self._filas = programas_visibles_selector(
            documentos,
            self._info,
            solo_pendientes=bool(self.var_solo.get()),
        )
        self.arbol.delete(*self.arbol.get_children())
        visibles = 0
        for fila in self._filas:
            if not fila["visible"]:
                continue
            documento = fila["documento"]
            self.arbol.insert(
                "",
                "end",
                iid=str(visibles),
                values=(fila["etiqueta"], documento.name),
                tags=(fila["clave"],),
            )
            visibles += 1
        total = len(self._filas)
        rojos = sum(1 for fila in self._filas if fila["clave"] == VISIBLE_IA)
        amarillos = sum(
            1 for fila in self._filas if fila["clave"] == VISIBLE_FALTAN
        )
        verdes = sum(
            1 for fila in self._filas if fila["clave"] == VISIBLE_VALIDADA
        )
        blancos = total - rojos - amarillos - verdes
        self.var_resumen.set(
            f"{visibles} visibles de {total} · {rojos} IA por revisar · "
            f"{amarillos} faltan datos/sin validar · {verdes} validados · "
            f"{blancos} sin plantilla"
        )
        if visibles:
            primero = "0"
            self.arbol.selection_set(primero)
            self.arbol.focus(primero)
            self.arbol.see(primero)
        self.var_carpeta.set(str(self.carpeta))

    def _cambiar_carpeta(self) -> None:
        elegida = filedialog.askdirectory(
            initialdir=str(self.carpeta), title="Carpeta de programas"
        )
        if elegida:
            self.carpeta = Path(elegida).expanduser()
            self._poblar()

    def _examinar(self) -> None:
        elegido = filedialog.askopenfilename(
            title="Elegir programa de cátedra",
            initialdir=str(self.carpeta),
            filetypes=[("Programas", PATRON_DOCUMENTOS), ("Todos", "*.*")],
        )
        if elegido:
            self.resultado = Path(elegido)
            self.destroy()

    def _seleccionado(self) -> Path | None:
        seleccion = self.arbol.selection()
        if not seleccion:
            return None
        try:
            indice = int(seleccion[0])
        except (TypeError, ValueError):
            return None
        visibles = [fila for fila in self._filas if fila["visible"]]
        if 0 <= indice < len(visibles):
            return visibles[indice]["documento"]
        return None

    def _elegir(self) -> None:
        documento = self._seleccionado()
        if documento is None:
            messagebox.showinfo(
                "Fénix", "Elegí un programa de la lista.", parent=self
            )
            return
        self.resultado = documento
        self.destroy()

    def _cancelar(self) -> None:
        self.resultado = None
        self.destroy()


class _PopupProgramas(tk.Toplevel):
    """Desplegable propio del selector superior, con una fila coloreada por programa."""

    def __init__(
        self,
        parent: tk.Misc,
        ancla: tk.Misc,
        filas: list[dict],
        actual: Path | None,
        al_elegir,
    ) -> None:
        super().__init__(parent)
        self.overrideredirect(True)
        self.configure(bg=BORDER)
        self.transient(parent)
        self._filas = list(filas)
        self._al_elegir = al_elegir
        self._cerrando = False
        borde = tk.Frame(self, bg=BORDER, padx=1, pady=1)
        borde.pack(fill="both", expand=True)
        interior = tk.Frame(borde, bg=BG)
        interior.pack(fill="both", expand=True)
        tk.Label(
            interior,
            text=(
                "Programas de la carpeta · rojo IA · amarillo faltan datos/sin validar"
                " · verde validado · blanco sin plantilla"
            ),
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(fill="x", padx=6, pady=(5, 3))
        caja_tabla = tk.Frame(interior, bg=BG)
        caja_tabla.pack(fill="both", expand=True, padx=4)
        self.arbol = ttk.Treeview(
            caja_tabla,
            columns=("estado", "archivo"),
            show="headings",
            selectmode="browse",
            height=max(1, min(len(self._filas), 12)),
        )
        self.arbol.heading("estado", text="Estado")
        self.arbol.heading("archivo", text="Programa")
        self.arbol.column("estado", width=170, stretch=False, anchor="w")
        self.arbol.column("archivo", width=400, stretch=True, anchor="w")
        barra = ttk.Scrollbar(
            caja_tabla, orient="vertical", command=self.arbol.yview
        )
        self.arbol.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.arbol.pack(side="left", fill="both", expand=True)
        for secuencia, paso in (
            ("<Button-4>", -3),
            ("<MouseWheel>", -3),
            ("<Button-5>", 3),
        ):
            if secuencia == "<MouseWheel>":
                self.arbol.bind(
                    secuencia,
                    lambda _e: self.arbol.yview_scroll(
                        -3 if getattr(_e, "delta", 0) > 0 else 3, "units"
                    ),
                )
            else:
                self.arbol.bind(
                    secuencia,
                    lambda _e, pas=paso: self.arbol.yview_scroll(
                        pas, "units"
                    ),
                )
        for indice, fila in enumerate(self._filas):
            etiqueta = f"f{indice}"
            self.arbol.tag_configure(
                etiqueta, background=fila.get("bg", "#ffffff"),
                foreground=fila.get("fg", FG),
            )
            self.arbol.insert(
                "",
                "end",
                iid=str(indice),
                values=(fila.get("etiqueta", ""), fila["documento"].name),
                tags=(etiqueta,),
            )
            if actual is not None and fila["documento"] == actual:
                self.arbol.selection_set(str(indice))
                self.arbol.focus(str(indice))
                self.arbol.see(str(indice))
        if not self.arbol.selection() and self._filas:
            self.arbol.selection_set("0")
            self.arbol.focus("0")
        self.arbol.bind("<Double-1>", lambda _e: self._elegir())
        self.arbol.bind("<Return>", lambda _e: self._elegir())
        pie = tk.Frame(interior, bg=BG)
        pie.pack(fill="x", padx=6, pady=5)
        ttk.Button(pie, text="Abrir programa", command=self._elegir).pack(
            side="right"
        )
        ttk.Button(pie, text="Cerrar", command=self._cerrar).pack(
            side="right", padx=(0, 6)
        )
        self.bind("<Escape>", lambda _e: self._cerrar())
        try:
            self.update_idletasks()
            ancho = max(580, ancla.winfo_width())
            alto = 78 + max(1, min(len(self._filas), 12)) * 24
            x = ancla.winfo_rootx()
            y = ancla.winfo_rooty() + ancla.winfo_height() + 2
            self.geometry(f"{ancho}x{alto}+{x}+{y}")
            self.lift()
            self.grab_set()
            self.arbol.focus_set()
        except tk.TclError:
            pass

    def _elegir(self) -> None:
        seleccion = self.arbol.selection()
        if not seleccion:
            return
        try:
            indice = int(seleccion[0])
        except (TypeError, ValueError):
            return
        if not (0 <= indice < len(self._filas)):
            return
        documento = self._filas[indice]["documento"]
        self._cerrar()
        if callable(self._al_elegir):
            self._al_elegir(documento)

    def _cerrar(self) -> None:
        if self._cerrando:
            return
        self._cerrando = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


def indice_documento(documentos: list[Path], referencia: str) -> int | None:
    """Índice del documento nombrado por nombre, tallo, slug o ruta.

    Función pura para poder probarla sin abrir la ventana.
    """
    texto = (referencia or "").strip()
    if not texto:
        return None
    ruta = Path(texto).expanduser()
    if ruta.is_file():
        objetivo = ruta.resolve()
        for indice, documento in enumerate(documentos):
            if documento.resolve() == objetivo:
                return indice
    clave = texto.casefold()
    for indice, documento in enumerate(documentos):
        if documento.name.casefold() == clave or documento.stem.casefold() == clave:
            return indice
    clave_slug = fenix_slug(texto)
    for indice, documento in enumerate(documentos):
        if fenix_slug(documento.stem) == clave_slug:
            return indice
    return None

TIPOS_UNIDAD = [
    "unidad",
    "unidad temática",
    "bolilla",
    "eje",
    "módulo",
    "bloque",
    "tema",
    "parte",
    "sección",
    "capítulo",
    "taller",
    "ninguno",
]
CATEGORIAS = ["específica", "complementaria", "general", "no es cita"]
CATEGORIAS_CONOCIDAS = {
    "especifica",
    "complementaria",
    "general",
    "no es cita",
}
OPCIONES_AGRUPACION = [
    "ninguna",
    "específica",
    "complementaria",
    "general",
    "obligatoria",
]
NOMBRE_ARCHIVO_NOMENCLATURAS = "nomenclaturas_decisiones.json"

# Tabla explícita para el panel derecho. Solo caracteres decorativos o sin
# glifo en DejaVu Sans Mono: nunca se tocan letras, números ni acentos.
# Las viñetas se convierten en "- " únicamente al inicio de la línea.
VINETAS = (
    "●✔✓⮚►•◦·‣—■▪▫□▸▹➢➤➔→⇒⇨★☆☐☑☒✗✘"
    "\uf0b7\uf0a7\uf0d8\uf0fc\uf020"
)
MAPA_PANEL = {
    # Viñetas de fuentes Symbol/Wingdings y flechas sin glifo.
    "\uf0b7": "-",
    "\uf0a7": "-",
    "\uf0d8": "-",
    "\uf0fc": "-",
    "\uf020": "-",
    "\u2b9a": "-",
    # Comillas tipográficas y guiones: se pasan a ASCII para que el texto
    # sea copiable sin sorpresas tipográficas.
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
    # Espacios invisibles y controles de formato.
    "\u00a0": " ",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\u2060": "",
    "\ufeff": "",
    "\u2028": "\n",
    "\u2029": "\n",
    "\ufffd": "?",
}

# Paleta deliberadamente sobria: papel claro, texto oscuro, un solo acento.
BG = "#f4f4f0"
BG_ROW = "#ffffff"
BG_HUE = "#efefe9"
FG = "#22222a"
MUTED = "#62626c"
BORDER = "#dcdcd4"
ACCENT = "#55657d"
SEL_BG = "#d9e2ef"
SEP_FG = "#8a8a94"

COINCIDENCIA_BG = "#f5edc9"
ACTIVA_BG = "#e6ce8d"
HISTORIAL_BG = "#d9e8f5"
MAX_HISTORIAL = 50


# --------------------------------------------------------------------- datos
def categoria_json(valor: str | None) -> str | None:
    """Categoría de cita en el vocabulario del JSON de verificación."""
    limpio = (valor or "").strip()
    if limpio in ("específica", "especifica"):
        return "especifica"
    if limpio in ("complementaria", "general"):
        return limpio
    return None


def categoria_ui(valor: str | None) -> str:
    """Categoría del JSON al vocabulario visible en la interfaz."""
    limpio = (valor or "").strip()
    if limpio in ("especifica", "específica"):
        return "específica"
    if limpio in ("complementaria", "general"):
        return limpio
    return ""


def nomenclatura_clave(valor: str | None) -> str:
    """Clave estable de una categoría no declarada: ``AMPLIATORIA``."""
    return normalizar_busqueda(valor or "").strip().upper()


def categoria_es_conocida(valor: str | None) -> bool:
    """True para las categorías que ofrece el combo de la tarjeta."""
    return normalizar_busqueda(valor or "").strip() in CATEGORIAS_CONOCIDAS


def categoria_efectiva(original: str | None, grupo: str | None) -> str:
    """Categoría visible: la agrupada si hay decisión; si no, la literal."""
    if categoria_es_conocida(original):
        return categoria_ui(original) or (original or "").strip()
    grupo = (grupo or "").strip()
    if grupo and grupo != "ninguna":
        return grupo
    return (original or "").strip()


def normalizar_pertenece_a(valor: object) -> list[str]:
    """Normaliza un string o lista de códigos a una lista sin repetidos."""
    if valor is None:
        return []
    if isinstance(valor, str):
        partes: list[object] = valor.split(",")
    elif isinstance(valor, (list, tuple, set)):
        partes = []
        for item in valor:
            if isinstance(item, str):
                partes.extend(item.split(","))
            else:
                partes.append(item)
    else:
        partes = [valor]
    codigos: list[str] = []
    for parte in partes:
        codigo = " ".join(str(parte).split()).strip()
        if codigo and codigo not in codigos:
            codigos.append(codigo)
    return codigos


def formatear_pertenece_a(codigos: list[str]) -> str:
    """Texto visible del Entry: ``3.1, 4.2``."""
    return ", ".join(codigos)


def leer_decisiones_nomenclaturas(ruta: Path) -> dict:
    """Decisiones firmadas por la auditora; vacío si no existe el archivo."""
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(datos, dict):
        return {}
    decisiones: dict = {}
    for clave, valor in datos.items():
        if not isinstance(valor, dict):
            continue
        grupo = str(valor.get("grupo") or "").strip()
        if not grupo or grupo == "ninguna":
            continue
        decisiones[nomenclatura_clave(str(clave))] = valor
    return decisiones


def guardar_decision_nomenclatura(
    ruta: Path,
    clave: str,
    grupo: str,
    autor: str = "auditora",
    nota: str = "",
    fecha: str | None = None,
) -> dict:
    """Guarda una decisión por nomenclatura sin tocar las demás claves."""
    decisiones = leer_decisiones_nomenclaturas(ruta)
    clave = nomenclatura_clave(clave)
    if not clave:
        return decisiones
    if grupo in ("", "ninguna"):
        decisiones.pop(clave, None)
    else:
        decisiones[clave] = {
            "grupo": grupo,
            "autor": autor,
            "fecha": fecha or dt.datetime.now().isoformat(timespec="seconds"),
            "nota": nota,
        }
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(
        json.dumps(decisiones, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporal.replace(ruta)
    return decisiones



# ``incompleto``: el ítem existe y corresponde, pero el texto que entregó el
# parser está incompleto. No es un error de estructura ni una aprobación: es
# trabajo pendiente de completar por la usuaria.
ESTADOS = ("correcto", "incompleto", "falso", "sin_revisar")


def estado_verificacion(
    estado: str | None, correcto: str = "", nota: str = ""
) -> str:
    """Estado coherente con lo escrito.

    Una fila con texto en ``debería decir`` o en ``nota`` nunca queda
    ``sin_revisar``: se migra a ``incompleto``.
    """
    con_texto = bool((correcto or "").strip() or (nota or "").strip())
    if estado == "incompleto":
        return "incompleto"
    if estado in ("correcto", "falso"):
        return estado
    return "incompleto" if con_texto else "sin_revisar"


def _estado_fila_json(fila: dict, booleano: str) -> str:
    """Estado leído de un JSON, migrando los viejos ``sin_revisar`` con texto."""
    estado = fila.get("estado")
    correcto = fila.get("correcto") or ""
    nota = fila.get("nota") or ""
    if estado in ESTADOS:
        return estado_verificacion(estado, correcto, nota)
    # Compatibilidad con JSON viejos que solo tenían es_unidad / es_punto.
    if not fila.get(booleano, True):
        return "falso"
    return estado_verificacion(estado, correcto, nota)


def _resumen_estados(filas: list[dict], booleano: str) -> tuple[int, int, int, int, int]:
    total = len(filas)
    estados = [_estado_fila_json(fila, booleano) for fila in filas]
    correctos = estados.count("correcto")
    incompletos = estados.count("incompleto")
    falsos = estados.count("falso")
    sin_revisar = estados.count("sin_revisar")
    return total, correctos, incompletos, falsos, sin_revisar


# Etiquetas legibles del encabezado. Las claves son las del contrato del
# parser; si mañana aparece una clave nueva, se muestra con su nombre y esta
# tabla no hay que tocarla.
ETIQUETAS_ENCABEZADO = {
    "tipo_documento": "tipo",
    "estilo_jerarquia": "contenedor",
    "fuente_rectora": "fuente rectora",
    "parser_version": "versión del parser",
    "nombre_archivo": "nombre del archivo",
    "titulo_interno": "título interno",
    "universidad": "universidad",
    "facultad": "facultad",
    "departamento": "departamento",
    "carrera": "carrera",
    "plan_estudios": "plan de estudios",
    "asignatura": "asignatura",
    "catedra": "cátedra",
    "anio_documento": "año del documento",
    "regimen": "régimen",
    "carga_horaria": "carga horaria",
    "equipo": "equipo",
    "vigencia_declarada": "vigencia declarada",
    "vigencia_origen": "origen de la vigencia",
    "calidad": "calidad",
    "citas_rechazadas": "citas rechazadas",
    "faltan_integrantes": "faltan integrantes",
}


def etiqueta_encabezado(clave: str) -> str:
    """Etiqueta legible; una clave nueva cae a su nombre con espacios."""
    return ETIQUETAS_ENCABEZADO.get(clave, clave.replace("_", " "))


def metadatos_para_panel(metadatos: dict | None, nombre_archivo: str) -> dict:
    """El nombre del archivo lo pone la consola, tal cual; el resto el parser.

    ``titulo_interno`` viene del texto. Nunca se deriva uno del otro.
    """
    datos: dict = {
        "nombre_archivo": nombre_archivo,
        "titulo_interno": (metadatos or {}).get("titulo_interno"),
    }
    for clave, valor in (metadatos or {}).items():
        if clave in ("nombre_archivo", "titulo_interno"):
            continue
        datos[clave] = valor
    return datos


def texto_busqueda_encabezado(
    datos: dict, valor_texto: str | None = None
) -> str:
    """Texto que debe buscar el botón de una fila del encabezado.

    Devuelve ``""`` cuando el valor del parser está vacío: en ese caso la fila
    no muestra botón ``buscar``.
    """
    tipo = datos.get("tipo")
    if tipo == "equipo":
        valor = (datos.get("valor") or {}).get("nombre")
    elif tipo == "rechazada":
        valor = (datos.get("valor") or {}).get("cruda")
    else:
        valor = datos.get("valor")
        if isinstance(valor, (dict, list)):
            valor = valor_texto
    if valor is None:
        return ""
    return str(valor).strip()


def nombre_titulo_coinciden(nombre_archivo: str | None, titulo_interno: str | None) -> bool:
    """Comparación laxa para el aviso ``externo ≠ interno``.

    No reconcilia nada: solo decide si vale la pena avisar que el archivo
    externo y el título interno no comparten las palabras significativas.
    """
    if not (nombre_archivo or "").strip() or not (titulo_interno or "").strip():
        return True
    ignorar = {
        "pdf", "docx", "odt", "programa", "de", "del", "la", "el", "los", "las",
        "y", "para", "con",
    }
    tokens_nombre = {
        token
        for token in re.findall(
            r"[a-z0-9]+", normalizar_busqueda(Path(nombre_archivo).stem)
        )
        if len(token) >= 2 and token not in ignorar
    }
    if not tokens_nombre:
        return True
    tokens_titulo = set(re.findall(r"[a-z0-9]+", normalizar_busqueda(titulo_interno)))
    return tokens_nombre <= tokens_titulo


def _entradas_encabezado(encabezado: dict | None) -> list[dict]:
    """Entradas firmables de un bloque ``encabezado`` del JSON."""
    if not isinstance(encabezado, dict):
        return []
    entradas: list[dict] = []
    for dato in encabezado.values():
        if not isinstance(dato, dict):
            continue
        if "estado" in dato:
            entradas.append(dato)
            continue
        # Contenedores por índice: equipo, citas_rechazadas.
        for sub in dato.values():
            if isinstance(sub, dict) and "estado" in sub:
                entradas.append(sub)
    return entradas


def _resumen_encabezado(encabezado: dict | None) -> tuple[int, int, int, int, int]:
    entradas = _entradas_encabezado(encabezado)
    estados = [
        estado_verificacion(
            dato.get("estado"), dato.get("correcto") or "", dato.get("nota") or ""
        )
        for dato in entradas
    ]
    return (
        len(estados),
        estados.count("correcto"),
        estados.count("incompleto"),
        estados.count("falso"),
        estados.count("sin_revisar"),
    )


def contadores(
    unidades: list[dict],
    puntos: list[dict],
    bibliografia: list[dict],
    encabezado: dict | None = None,
) -> dict:
    """Cuenta el estado actual. Función pura: la usa la UI y los tests."""
    tu, cu, iu, fu, su = _resumen_estados(unidades, "es_unidad")
    tp, cp, ip, fp, sp = _resumen_estados(puntos, "es_punto")
    tc, cc, ic, fc, sc = _resumen_estados(bibliografia, "es_cita")
    tm, cm, im, fm, sm = _resumen_encabezado(encabezado)
    revisados = cu + iu + fu + cp + ip + fp + cc + ic + fc + cm + im + fm
    total = tu + tp + tc + tm
    return {
        "metadatos": tm,
        "metadatos_correctos": cm,
        "metadatos_incompletos": im,
        "metadatos_falsos": fm,
        "metadatos_sin_revisar": sm,
        "unidades": tu,
        "unidades_correctas": cu,
        "unidades_incompletas": iu,
        "unidades_falsas": fu,
        "unidades_sin_revisar": su,
        "puntos": tp,
        "puntos_correctos": cp,
        "puntos_incompletos": ip,
        "puntos_falsos": fp,
        "puntos_sin_revisar": sp,
        # Compatibilidad: los que tienen texto en "debería decir".
        "puntos_corregidos": sum(
            1 for p in puntos if (p.get("correcto") or "").strip()
        ),
        "citas": tc,
        "citas_correctas": cc,
        "citas_incompletas": ic,
        "citas_falsas": fc,
        "citas_sin_revisar": sc,
        "citas_corregidas": sum(
            1 for b in bibliografia if (b.get("correcto") or "").strip()
        ),
        "citas_sin_categoria": sum(
            1 for b in bibliografia if not (b.get("categoria") or "").strip()
        ),
        "revisado_pct": round(100 * revisados / total) if total else 0,
    }


def construir_salida(
    documento: str,
    proyecto: str,
    unidades: list[dict],
    puntos: list[dict],
    bibliografia: list[dict],
    observaciones: str,
    generado: str | None = None,
    encabezado: dict | None = None,
    registro: dict | None = None,
) -> dict:
    """Arma el JSON de verificación con el esquema fijo. No toca la UI."""
    salida = {
        "documento": documento,
        "proyecto": proyecto,
        "generado": generado or dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "encabezado": encabezado or {},
        "unidades": unidades,
        "puntos": puntos,
        "bibliografia": bibliografia,
        "contadores": contadores(unidades, puntos, bibliografia, encabezado),
        "observaciones": observaciones,
    }
    if registro is not None:
        salida["registro"] = registro
    return salida


def fuente_rectora(extraido: dict, meta: dict | None = None) -> dict:
    """Misma fuente rectora que el parser (selector único en fuentes.py)."""
    from fenix_engine.fuentes import fuente_de_extraido

    return fuente_de_extraido(extraido, meta=meta)


def normalizar_panel(texto: str) -> str:
    """Quita del panel los glifos que la monoespaciada no sabe dibujar.

    Aplica una tabla explícita. Las viñetas al inicio de línea pasan a "- ".
    No elimina letras, números ni acentos: lo que no está en la tabla se copia
    tal cual.
    """
    lineas: list[str] = []
    for linea in texto.split("\n"):
        inicio = 0
        while inicio < len(linea) and linea[inicio] in " \t":
            inicio += 1
        if inicio < len(linea) and linea[inicio] in VINETAS:
            resto = linea[inicio + 1 :]
            separador = "" if not resto or resto.startswith((" ", "\t")) else " "
            linea = linea[:inicio] + "-" + separador + resto
        lineas.append("".join(MAPA_PANEL.get(caracter, caracter) for caracter in linea))
    return "\n".join(lineas)


def normalizar_busqueda(texto: str) -> str:
    """Minúsculas y sin diacríticos: 'Teóricos' -> 'teoricos'.

    También unifica comillas tipográficas, guiones y espacios invisibles con
    la misma tabla que usa el panel, para que buscar el texto literal del
    parser no falle por una comilla curva o un guion largo.
    """
    base = unicodedata.normalize("NFKD", texto)
    base = "".join(caracter for caracter in base if not unicodedata.combining(caracter))
    base = "".join(MAPA_PANEL.get(caracter, caracter) for caracter in base)
    return base.casefold()


def normalizar_consulta(texto: str) -> str:
    """Consulta normalizada y con los espacios colapsados a uno solo.

    El panel derecho corta las citas en líneas; la cita que entrega el parser
    puede tener espacios donde el panel tiene saltos de línea. Colapsar los
    espacios deja comparar el texto literal sin depender de dónde cortó el PDF.
    """
    return re.sub(r"\s+", " ", normalizar_busqueda(texto)).strip()


# --------------------------------------------------- registro por fila
CAMPOS_REGISTRO = {
    "unidad": ["texto"],
    "punto": ["texto"],
    "cita": ["texto", "categoria", "alcance", "rotulo", "punto_sugerido"],
    "encabezado": ["texto"],
}


def firma_texto(texto: str | None) -> str:
    """SHA-256 del texto normalizado; identidad estable de una fila."""
    normalizado = normalizar_consulta(texto or "")
    return hashlib.sha256(normalizado.encode("utf-8")).hexdigest()


def claves_citas(citas: list[dict]) -> list[str]:
    """Claves por contenido, con sufijo #2/#3 para textos repetidos."""
    claves: list[str] = []
    vistos: dict[str, int] = {}
    for cita in citas:
        texto = cita.get("cruda") or cita.get("texto") or cita.get("titulo") or ""
        base = firma_texto(texto)
        vistos[base] = vistos.get(base, 0) + 1
        sufijo = f"#{vistos[base]}" if vistos[base] > 1 else ""
        claves.append(f"cita:{base}{sufijo}")
    return claves


def texto_valor_encabezado(valor: object) -> str:
    """Texto legible y estable de un valor del encabezado."""
    if valor is None:
        return "(sin dato)"
    if isinstance(valor, str):
        return valor if valor.strip() else "(sin dato)"
    if isinstance(valor, (dict, list)):
        return json.dumps(valor, ensure_ascii=False, sort_keys=True)
    return str(valor)


def texto_calidad(calidad: object) -> str:
    if not isinstance(calidad, dict):
        return "(sin dato)"
    nivel = calidad.get("nivel")
    motivos = calidad.get("motivos") or []
    texto = f"nivel: {nivel if nivel is not None else '(sin dato)'}"
    if motivos:
        texto += " · motivos: " + "; ".join(str(motivo) for motivo in motivos)
    else:
        texto += " · motivos: (sin motivos)"
    return texto


def _entrada_plan(
    clave: str, tipo: str, texto: str, campos: list[str], **extra: object
) -> dict:
    entrada = {
        "clave": clave,
        "tipo": tipo,
        "texto": texto,
        "firma_texto": firma_texto(texto),
        "campos": list(campos),
    }
    entrada.update(extra)
    return entrada


def plan_registro(parsed: dict, nombre_archivo: str = "") -> dict[str, dict]:
    """Filas que entrega el parser hoy, con clave, firma y campos."""
    plan: dict[str, dict] = {}

    def agregar(entrada: dict) -> None:
        plan[entrada["clave"]] = entrada

    for clave in ("tipo_documento", "estilo_jerarquia", "fuente_rectora"):
        texto = texto_valor_encabezado(parsed.get(clave))
        agregar(
            _entrada_plan(
                f"encabezado:{clave}", "encabezado", texto, ["texto"]
            )
        )
    metadatos = metadatos_para_panel(parsed.get("metadatos"), nombre_archivo)
    for clave, valor in metadatos.items():
        if clave == "equipo":
            continue
        agregar(
            _entrada_plan(
                f"encabezado:{clave}",
                "encabezado",
                texto_valor_encabezado(valor),
                ["texto"],
            )
        )
    equipo = metadatos.get("equipo")
    equipo = equipo if isinstance(equipo, list) else []
    if not equipo:
        agregar(
            _entrada_plan(
                "encabezado:equipo", "encabezado", "(sin dato)", ["texto"]
            )
        )
    for indice, miembro in enumerate(equipo):
        miembro = miembro if isinstance(miembro, dict) else {}
        nombre = miembro.get("nombre")
        texto = texto_valor_encabezado(nombre)
        agregar(
            _entrada_plan(
                f"encabezado:equipo:{indice}", "encabezado", texto, ["texto"]
            )
        )
    agregar(
        _entrada_plan(
            "encabezado:faltan_integrantes",
            "encabezado",
            "(ninguno)",
            ["texto"],
        )
    )
    agregar(
        _entrada_plan(
            "encabezado:calidad",
            "encabezado",
            texto_calidad(parsed.get("calidad")),
            ["texto"],
        )
    )
    rechazadas = parsed.get("citas_rechazadas") or []
    if not rechazadas:
        agregar(
            _entrada_plan(
                "encabezado:citas_rechazadas",
                "encabezado",
                "(sin dato)",
                ["texto"],
            )
        )
    for indice, cita in enumerate(rechazadas):
        cita = cita if isinstance(cita, dict) else {}
        texto = texto_valor_encabezado(cita.get("cruda"))
        agregar(
            _entrada_plan(
                f"encabezado:citas_rechazadas:{indice}",
                "encabezado",
                texto,
                ["texto"],
            )
        )

    for unidad in parsed.get("unidades") or []:
        numero = str(unidad.get("numero", ""))
        texto = unidad.get("titulo") or unidad.get("etiqueta") or ""
        agregar(
            _entrada_plan(
                f"unidad:{numero}", "unidad", texto, CAMPOS_REGISTRO["unidad"]
            )
        )
        for punto in unidad.get("puntos") or []:
            codigo = str(punto.get("codigo", ""))
            titulo = punto.get("titulo") or ""
            agregar(
                _entrada_plan(
                    f"punto:{codigo}",
                    "punto",
                    titulo,
                    CAMPOS_REGISTRO["punto"],
                )
            )

    citas = parsed.get("citas") or []
    for cita, clave in zip(citas, claves_citas(citas), strict=False):
        texto = cita.get("cruda") or cita.get("texto") or ""
        agregar(
            _entrada_plan(
                clave,
                "cita",
                texto,
                CAMPOS_REGISTRO["cita"],
                categoria=cita.get("categoria"),
                alcance=(cita.get("alcance_nodo") or {}).get("codigo"),
                rotulo=cita.get("rotulo"),
                punto_sugerido=cita.get("punto_sugerido"),
            )
        )
    return plan


def _entrada_migrada(
    clave: str,
    tipo: str,
    texto: str,
    fila: dict,
    verificacion: dict,
    booleano: str | None = None,
    campos_extra: list[str] | None = None,
) -> dict:
    correcto = fila.get("correcto") or ""
    nota = fila.get("nota") or ""
    estado = (
        _estado_fila_json(fila, booleano)
        if booleano
        else estado_verificacion(fila.get("estado"), correcto, nota)
    )
    parser_version = (
        fila.get("parser_version")
        or verificacion.get("parser_version")
        or ""
    )
    categoria = fila.get("categoria")
    auditado = ["texto"]
    if categoria not in (None, ""):
        auditado.append("categoria")
    campos = ["texto"] + list(campos_extra or [])
    if categoria not in (None, "") and "categoria" not in campos:
        campos.append("categoria")
    entrada = {
        "clave": clave,
        "tipo": tipo,
        "texto": texto,
        "firma_texto": fila.get("firma_texto") or firma_texto(texto),
        "campos": campos,
        "estado": estado,
        "auditado": auditado,
        "parser_version": parser_version,
        "parser_hash": fila.get("parser_hash") or verificacion.get("parser_hash") or "",
        "heredado_de": fila.get("heredado_de") or parser_version,
        "revision": fila.get("revision") or "individual",
        "revision_origen": fila.get("revision_origen") or "declaracion_usuaria",
        "correcto": correcto,
        "nota": nota,
        "categoria": categoria,
        "pertenece_a": normalizar_pertenece_a(fila.get("pertenece_a")),
        "asociacion_incorrecta": bool(fila.get("asociacion_incorrecta")),
        "tipo_real": fila.get("tipo_real"),
        "unidad_correcta": fila.get("unidad_correcta"),
    }
    return entrada


def migrar_registro(verificacion: dict | None) -> dict[str, dict]:
    """Convierte un JSON viejo (o nuevo) al registro por fila."""
    if not isinstance(verificacion, dict):
        return {}
    if not verificacion.get("parser_version"):
        encabezado_previo = verificacion.get("encabezado") or {}
        valor_version = (
            (encabezado_previo.get("parser_version") or {}).get("valor")
            if isinstance(encabezado_previo, dict)
            else None
        )
        if valor_version:
            verificacion = {**verificacion, "parser_version": str(valor_version)}
    registro = verificacion.get("registro")
    if isinstance(registro, dict) and registro:
        migrado: dict[str, dict] = {}
        for clave, valor in registro.items():
            if not isinstance(valor, dict):
                continue
            entrada = dict(valor)
            entrada["clave"] = str(entrada.get("clave") or clave)
            entrada["texto"] = entrada.get("texto") or ""
            entrada["firma_texto"] = entrada.get("firma_texto") or firma_texto(
                entrada["texto"]
            )
            entrada["campos"] = list(
                entrada.get("campos") or CAMPOS_REGISTRO.get(entrada.get("tipo"), ["texto"])
            )
            entrada["auditado"] = list(entrada.get("auditado") or ["texto"])
            entrada["pertenece_a"] = normalizar_pertenece_a(
                entrada.get("pertenece_a")
            )
            migrado[str(clave)] = entrada
        return migrado

    migrado = {}
    for fila in verificacion.get("unidades") or []:
        clave = f"unidad:{fila.get('codigo', '')}"
        texto = fila.get("parser") or ""
        migrado[clave] = _entrada_migrada(
            clave, "unidad", texto, fila, verificacion, "es_unidad"
        )
    for fila in verificacion.get("puntos") or []:
        clave = f"punto:{fila.get('codigo', '')}"
        texto = fila.get("parser") or ""
        migrado[clave] = _entrada_migrada(
            clave, "punto", texto, fila, verificacion, "es_punto"
        )
    citas = verificacion.get("bibliografia") or []
    claves = []
    vistos: dict[str, int] = {}
    for cita in citas:
        texto = cita.get("cruda") or cita.get("texto") or ""
        base = firma_texto(texto)
        vistos[base] = vistos.get(base, 0) + 1
        sufijo = f"#{vistos[base]}" if vistos[base] > 1 else ""
        claves.append(f"cita:{base}{sufijo}")
    for cita, clave in zip(citas, claves, strict=False):
        texto = cita.get("cruda") or cita.get("texto") or ""
        extras = [
            campo
            for campo in ("alcance", "rotulo", "punto_sugerido")
            if cita.get(campo) not in (None, "", [])
        ]
        migrado[clave] = _entrada_migrada(
            clave,
            "cita",
            texto,
            cita,
            verificacion,
            "es_cita",
            campos_extra=extras,
        )
    encabezado = verificacion.get("encabezado") or {}
    if isinstance(encabezado, dict):
        for campo, valor in encabezado.items():
            if campo in ("parser_version", "parser_hash"):
                continue
            if isinstance(valor, dict) and "valor" in valor:
                clave = f"encabezado:{campo}"
                if campo == "faltan_integrantes":
                    texto = "(ninguno)"
                elif campo == "calidad":
                    texto = texto_calidad(valor.get("valor"))
                else:
                    texto = texto_valor_encabezado(valor.get("valor"))
                migrado[clave] = _entrada_migrada(
                    clave, "encabezado", texto, valor, verificacion
                )
                continue
            if isinstance(valor, dict):
                for indice, item in valor.items():
                    if not isinstance(item, dict):
                        continue
                    clave = f"encabezado:{campo}:{indice}"
                    dato = item.get("valor")
                    if campo == "equipo" and isinstance(dato, dict):
                        texto = texto_valor_encabezado(dato.get("nombre"))
                    elif campo == "citas_rechazadas" and isinstance(dato, dict):
                        texto = texto_valor_encabezado(dato.get("cruda"))
                    else:
                        texto = texto_valor_encabezado(dato)
                    migrado[clave] = _entrada_migrada(
                        clave, "encabezado", texto, item, verificacion
                    )
    return migrado


def diff_registro(antes: str, ahora: str, contexto: int = 60) -> dict:
    """Fragmentos de 60 caracteres alrededor del primer carácter distinto."""
    antes = antes or ""
    ahora = ahora or ""
    limite = min(len(antes), len(ahora))
    posicion = 0
    while posicion < limite and antes[posicion] == ahora[posicion]:
        posicion += 1
    inicio = max(0, posicion - contexto)
    fin_antes = min(len(antes), posicion + contexto)
    fin_ahora = min(len(ahora), posicion + contexto)
    return {
        "pos": posicion,
        "antes": ("…" if inicio else "")
        + antes[inicio:fin_antes]
        + ("…" if fin_antes < len(antes) else ""),
        "ahora": ("…" if inicio else "")
        + ahora[inicio:fin_ahora]
        + ("…" if fin_ahora < len(ahora) else ""),
    }


def comparar_registro(plan: dict[str, dict], previo: dict[str, dict]) -> dict:
    """Estado de sincronización de cada fila actual contra el registro previo."""
    sincronizacion: dict[str, dict] = {}
    versiones: set[str] = set()
    for clave, actual in plan.items():
        anterior = previo.get(clave)
        if anterior is None:
            sincronizacion[clave] = {
                "status": "nuevo",
                "pending": list(actual["campos"]),
                "nuevos": list(actual["campos"]),
                "diff": None,
                "entry": None,
                "campos_previos": [],
            }
            continue
        version = anterior.get("parser_version") or anterior.get("heredado_de")
        if version:
            versiones.add(str(version))
        firma_previa = anterior.get("firma_texto") or firma_texto(
            anterior.get("texto") or ""
        )
        campos_previos = list(anterior.get("campos") or ["texto"])
        auditado = set(anterior.get("auditado") or ["texto"])
        if firma_previa != actual["firma_texto"]:
            pendiente = list(actual["campos"])
            estado = "cambiado"
            diff = diff_registro(
                anterior.get("texto") or "", actual.get("texto") or ""
            )
        else:
            pendiente = [
                campo for campo in actual["campos"] if campo not in auditado
            ]
            estado = "campo_nuevo" if pendiente else "heredado"
            diff = None
        sincronizacion[clave] = {
            "status": estado,
            "pending": pendiente,
            "nuevos": [campo for campo in pendiente if campo not in campos_previos],
            "diff": diff,
            "entry": anterior,
            "campos_previos": campos_previos,
        }
    desaparecidos = [
        entrada for clave, entrada in previo.items() if clave not in plan
    ]
    return {
        "sincronizacion": sincronizacion,
        "desaparecidos": desaparecidos,
        "versiones_previas": sorted(versiones),
    }


def fusionar_entrada(
    previo: dict | None,
    actual: dict,
    tocado: bool,
    auditado_extra: set[str] | list[str] | None,
    version_actual: str,
    hash_actual: str,
) -> dict:
    """Fusiona una fila actual con su veredicto previo, sin borrar nada."""
    if previo is not None and not tocado:
        entrada = dict(previo)
        entrada["clave"] = actual["clave"]
        entrada["tipo"] = actual.get("tipo", entrada.get("tipo"))
        entrada["texto"] = actual["texto"]
        entrada["campos"] = list(actual["campos"])
        auditado = set(entrada.get("auditado") or ["texto"])
        # Se conserva la lista original completa, aunque un campo ya no venga.
        entrada["auditado"] = list(entrada.get("auditado") or ["texto"])
        entrada["pendiente"] = [
            campo for campo in actual["campos"] if campo not in auditado
        ]
        # ``firma_texto``, estado, parser_version y heredado_de se conservan:
        # si el parser cambió el texto, la fila sigue marcada como cambiada.
        return entrada

    auditado = set((previo or {}).get("auditado") or [])
    auditado.update(auditado_extra or [])
    entrada = dict(previo or {})
    auditado_orden = list((previo or {}).get("auditado") or [])
    for campo in actual["campos"]:
        if campo in auditado and campo not in auditado_orden:
            auditado_orden.append(campo)
    entrada.update(
        {
            "clave": actual["clave"],
            "tipo": actual.get("tipo", entrada.get("tipo")),
            "texto": actual["texto"],
            "firma_texto": actual["firma_texto"],
            "campos": list(actual["campos"]),
            "estado": actual.get("estado") or "sin_revisar",
            "correcto": actual.get("correcto") or "",
            "nota": actual.get("nota") or "",
            "categoria": actual.get("categoria"),
            "pertenece_a": list(actual.get("pertenece_a") or []),
            "asociacion_incorrecta": bool(
                actual.get("asociacion_incorrecta")
            ),
            "revision": actual.get("revision") or "individual",
            "revision_origen": actual.get("revision_origen")
            or "declaracion_usuaria",
            "parser_version": version_actual,
            "parser_hash": hash_actual,
            "heredado_de": version_actual if previo is not None or tocado else None,
        }
    )
    entrada["auditado"] = auditado_orden
    entrada["pendiente"] = [
        campo for campo in actual["campos"] if campo not in auditado
    ]
    return entrada




def resumir_registro(filas: list[dict], desaparecidos: int = 0) -> dict:
    """Resumen único para la barra superior y la inferior.

    ``porcentaje`` es la proporción de filas completamente auditadas, la
    misma base que muestra ``auditado X/Y``. Además lleva el conteo de campos
    para comprobar que auditados + pendientes cubren el total.
    """
    total = len(filas)
    auditadas = 0
    cambiados = 0
    campos_nuevos = 0
    nuevos = 0
    campos_total = 0
    campos_pendientes = 0
    for fila in filas:
        sincronizacion = fila.get("sync") or {}
        status = sincronizacion.get("status")
        pending = list(sincronizacion.get("pending") or [])
        campos = list(fila.get("campos_registro") or [])
        campos_total += len(campos)
        campos_pendientes += sum(1 for campo in campos if campo in pending)
        if status == "heredado" and not pending:
            auditadas += 1
            continue
        if status == "cambiado":
            cambiados += 1
        elif status == "campo_nuevo":
            campos_nuevos += 1
        elif status == "nuevo":
            nuevos += 1
    pendientes = total - auditadas
    return {
        "total": total,
        "auditadas": auditadas,
        "pendientes": pendientes,
        "cambiados": cambiados,
        "campos_nuevos": campos_nuevos,
        "nuevos": nuevos,
        "desaparecidos": desaparecidos,
        "campos_total": campos_total,
        "campos_pendientes": campos_pendientes,
        "campos_auditados": campos_total - campos_pendientes,
        "porcentaje": round(100 * auditadas / total) if total else 0,
    }


def linea_con_margen(linea: int, atras: int = 3) -> int:
    """Línea que debe quedar arriba para ver la coincidencia 3 líneas abajo.

    En el panel ``wrap="none"``, una línea lógica es una línea de display.
    Si no hay suficientes líneas arriba, se usa la primera (no se inventa
    contenido).
    """
    return max(1, linea - atras)


# Clases que en X11 (Tk 8.6) traen su propia rueda vertical en
# ``bind_class <Button-4>/<Button-5>``. Se comprobó con el Tk del sistema:
#   Text, Listbox      -> yview (50 px / 5 unidades)
#   TCombobox          -> ttk::combobox::Scroll (cambia el valor)
#   TSpinbox           -> ttk::spinbox::MouseWheel
#   TScrollbar         -> tk::ScrollByUnits (mueve su widget asociado)
# Entry, TEntry y Spinbox no tienen rueda propia: si se excluyen, la rueda
# sobre los campos de las tarjetas no hace nada y el árbol queda inmóvil.
CLASES_CON_SCROLL_PROPIO = {
    "Text",
    "Listbox",
    "TCombobox",
    "TSpinbox",
    "TScrollbar",
    "Scrollbar",
}


def debe_scrollear_canvas(clase: str) -> bool:
    """True si la rueda sobre ``clase`` debe mover el árbol y no el widget."""
    return clase not in CLASES_CON_SCROLL_PROPIO


# Margen superior (fracción del alto visible) donde se deja la tarjeta nueva:
# así se ve también la tarjeta anterior, que sirve de referencia.
MARGEN_SCROLL_NUEVA = 0.12


def fraccion_scroll_para(
    alto_total: int,
    alto_canvas: int,
    y: int,
    alto: int,
    actual: float = 0.0,
    margen: float = 0.0,
) -> float:
    """Fracción de ``yview_moveto`` que deja la tarjeta ``[y, y+alto)`` a la vista.

    ``actual`` es la posición previa del canvas (``yview()[0]``): si la tarjeta
    ya se ve, se conserva el scroll; si quedó fuera, se mueve lo justo para
    mostrarla. Con ``margen`` (0..1) la tarjeta queda a esa fracción del borde
    superior del área visible, que es lo que se usa al crear: así se ven la
    tarjeta nueva y la anterior. Tk mapea la fracción al borde superior del área
    visible, así que el máximo útil es ``(alto_total - alto_canvas) / alto_total``.
    """
    total = float(max(1, alto_total))
    visible = float(max(1, min(alto_canvas, total)))
    maximo = max(0.0, total - visible)
    if margen > 0:
        arriba = float(max(0, y)) - margen * visible
    else:
        arriba = min(max(actual, 0.0), 1.0) * total
        tope = float(max(0, y))
        if tope < arriba:
            arriba = tope
        elif tope + alto > arriba + visible:
            arriba = tope + alto - visible
    return min(max(arriba / total, 0.0), maximo / total)


def scroll_tras_redibujar(
    previo: float,
    alto_total: int,
    alto_canvas: int,
    y: int | None = None,
    alto: int = 0,
    margen: float = 0.0,
) -> float:
    """Scroll después de redibujar: la posición previa, ajustada si hace falta.

    Sin tarjeta nueva devuelve la fracción previa (el redibujado no salta al
    tope). Con tarjeta nueva, la deja visible: con ``margen`` cerca del borde
    superior, si no lo justo para mostrarla.
    """
    if y is None:
        return min(max(previo, 0.0), 1.0)
    return fraccion_scroll_para(alto_total, alto_canvas, y, alto, previo, margen)


def indice_busqueda_flexible(texto: str) -> tuple[str, list[int], set[int]]:
    """Normaliza y colapsa espacios, marcando los que vienen de un salto.

    El conjunto ``saltos`` contiene las posiciones del texto normalizado que
    corresponden a un salto de línea. Un salto de línea dentro de una palabra
    (una URL cortada por el ancho de página) se puede omitir al comparar; un
    espacio normal, no.
    """
    piezas: list[str] = []
    mapa: list[int] = []
    saltos: set[int] = set()
    for posicion, caracter in enumerate(texto):
        for normal in normalizar_busqueda(caracter):
            if normal.isspace():
                if piezas and piezas[-1] == " ":
                    if normal in ("\n", "\r") or caracter in ("\n", "\r"):
                        saltos.add(len(piezas) - 1)
                    continue
                normal = " "
                if normal in ("\n", "\r") or caracter in ("\n", "\r"):
                    saltos.add(len(piezas))
            piezas.append(normal)
            mapa.append(posicion)
    return "".join(piezas), mapa, saltos


def indice_busqueda(texto: str, colapsar_espacios: bool = False) -> tuple[str, list[int]]:
    """Texto normalizado + mapa de cada posición normalizada al carácter original.

    Se normaliza carácter por carácter para que el mapa siga siendo válido
    aunque una letra se expanda (ligaduras) o pierda su acento.

    Con ``colapsar_espacios`` cualquier racha de espacios, tabuladores o
    saltos de línea ocupa un solo espacio en el texto normalizado.
    """
    if colapsar_espacios:
        normal, mapa, _saltos = indice_busqueda_flexible(texto)
        return normal, mapa
    piezas: list[str] = []
    mapa: list[int] = []
    for posicion, caracter in enumerate(texto):
        for normal in normalizar_busqueda(caracter):
            piezas.append(normal)
            mapa.append(posicion)
    return "".join(piezas), mapa


def _buscar_flexible(
    texto: str, consulta: str, saltos: set[int]
) -> list[tuple[int, int]]:
    """Posiciones (inicio, fin) de la consulta en el texto normalizado.

    Un salto de línea dentro de una palabra se puede omitir; un espacio común
    es un separador real. La consulta ya viene normalizada y sin extremos.
    """
    if not consulta:
        return []
    resultados: list[tuple[int, int]] = []
    posicion = 0
    while posicion < len(texto):
        if texto[posicion] != consulta[0]:
            posicion += 1
            continue
        indice_texto = posicion
        indice_consulta = 0
        while indice_consulta < len(consulta) and indice_texto < len(texto):
            if consulta[indice_consulta] == " ":
                if texto[indice_texto] != " ":
                    break
                indice_consulta += 1
                indice_texto += 1
                continue
            if texto[indice_texto] == " ":
                if indice_texto in saltos:
                    indice_texto += 1
                    continue
                break
            if texto[indice_texto] != consulta[indice_consulta]:
                break
            indice_consulta += 1
            indice_texto += 1
        if indice_consulta == len(consulta):
            resultados.append((posicion, indice_texto))
            posicion = indice_texto
        else:
            posicion += 1
    return resultados


def coincidencias_documento(
    texto_panel: str, consulta: str
) -> list[tuple[int, int]]:
    """Tramos del panel que corresponden a la consulta (caracteres originales).

    ``texto_panel`` es el texto ya pasado por ``normalizar_panel``. Devuelve
    pares de offsets del texto original, desde la primera hasta la última letra.
    """
    normal, mapa, saltos = indice_busqueda_flexible(texto_panel)
    normalizada = normalizar_consulta(consulta)
    if not normalizada:
        return []
    return [
        (mapa[inicio], mapa[fin - 1] + 1)
        for inicio, fin in _buscar_flexible(normal, normalizada, saltos)
    ]


class HistorialMarcas:
    """Marcas de búsquedas anteriores, con FIFO, sin tocar el texto.

    Cada marca es un tag propio con el color de historial. Se guardan en orden
    de creación para poder descartar las más viejas cuando se supera el tope.
    """

    def __init__(self, doc: object, maximo: int = MAX_HISTORIAL) -> None:
        self.doc = doc
        self.maximo = maximo
        self.tags: list[str] = []
        self._secuencia = 0

    def archivar(self, rangos: list[tuple[str, str]]) -> None:
        for inicio, fin in rangos:
            tag = f"historial_{self._secuencia}"
            self._secuencia += 1
            self.doc.tag_configure(tag, background=HISTORIAL_BG)
            self.doc.tag_add(tag, inicio, fin)
            self.doc.tag_lower(tag)
            self.tags.append(tag)
        self.recortar()

    def recortar(self) -> None:
        while len(self.tags) > self.maximo:
            self.doc.tag_delete(self.tags.pop(0))

    def limpiar(self) -> None:
        for tag in self.tags:
            self.doc.tag_delete(tag)
        self.tags.clear()


def pagina_en(offset: int, separadores: list[tuple[int, int]]) -> int | None:
    """Página del último separador antes del offset; None si no hay ninguno."""
    for inicio, pagina in reversed(separadores):
        if inicio <= offset:
            return pagina
    return None


# ------------------------------------------------- visor del original
# La página se rasteriza desde el PDF que produjo la ingesta (el mismo que
# fijó la numeración de cada fila) y se cachea en ``<proyecto>/work/pages``.
DPI_PAGINA = 110
CARPETA_PAGINAS = "pages"
PATRON_PAGINA_ENTRADA = re.compile(r"^\s*(\d+)\s*(?:/\s*(\d+))?\s*$")
# Escaleras de zoom: todas son fracciones con numerador y denominador <= 7,
# así el escalado de la PhotoImage (zoom/subsample) no dispara la memoria.
ESCALAS_ZOOM: tuple[float, ...] = (0.5, 2 / 3, 0.75, 5 / 6, 1.0, 1.2, 1.5, 1.75, 2.0)


def ruta_cache_paginas(proyecto: Path) -> Path:
    """Carpeta de caché del visor dentro del proyecto."""
    return proyecto / "work" / CARPETA_PAGINAS


def ruta_pagina_png(cache: Path, numero: int) -> Path:
    """PNG cacheado de una página, con nombre estable y ordenable."""
    return cache / f"pagina-{numero:04d}.png"


def ruta_pdf_convertido(cache: Path, origen: Path) -> Path:
    """PDF del original de oficina (LibreOffice lo deja con el mismo tallo)."""
    return cache / f"{origen.stem}.pdf"


def comando_render_pagina(
    pdf: Path, numero: int, cache: Path, dpi: int = DPI_PAGINA
) -> list[str]:
    """Orden de ``pdftoppm`` que rasteriza una única página a PNG."""
    destino = ruta_pagina_png(cache, numero)
    return [
        "pdftoppm",
        "-f",
        str(numero),
        "-l",
        str(numero),
        "-r",
        str(dpi),
        "-png",
        "-singlefile",
        str(pdf),
        str(destino.with_suffix("")),
    ]


def comando_convertir_pdf(origen: Path, cache: Path) -> list[str]:
    """Orden de LibreOffice que convierte .docx/.odt a PDF una sola vez."""
    perfil = Path(tempfile.gettempdir()) / "fenix-verificador-libreoffice"
    return [
        "libreoffice",
        "--headless",
        f"-env:UserInstallation={perfil.as_uri()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(cache),
        str(origen),
    ]


def pagina_reutilizable(ruta: Path) -> bool:
    """True si el archivo de caché ya existe y no está vacío."""
    try:
        return ruta.is_file() and ruta.stat().st_size > 0
    except OSError:
        return False


def parsear_pagina(texto: str, total: int) -> int | None:
    """Convierte «N/M» o «N» en una página válida; None si no se entiende.

    Si hay más páginas que el total (o menos de 1), se recorta al rango.
    """
    coincidencia = PATRON_PAGINA_ENTRADA.match(texto or "")
    if not coincidencia:
        return None
    numero = int(coincidencia.group(1))
    if total > 0:
        return max(1, min(numero, total))
    return numero if numero >= 1 else None


def fuente_visual(documento: Path, raiz: Path) -> Path:
    """Archivo del que se renderiza la página, sin tocar el original.

    La ingesta deja el PDF en ``raw/`` (convirtiendo .docx/.odt) y mueve el
    original de oficina a ``raw/originales/``. El PDF manda porque es el que
    fijó la numeración que traen las filas del registro.
    """
    raw = raiz / "raw"
    pdf = raw / f"{documento.stem}.pdf"
    directo = raw / documento.name
    original = raw / "originales" / documento.name
    if documento.suffix.lower() == ".pdf" and directo.is_file():
        return directo
    if pdf.is_file():
        return pdf
    if original.is_file():
        return original
    if directo.is_file():
        return directo
    return documento


def proporcion_escala(escala: float) -> tuple[int, int]:
    """(zoom, subsample) enteros de PhotoImage que aproximan la escala."""
    fraccion = Fraction(max(0.125, escala)).limit_denominator(8)
    return fraccion.numerator, fraccion.denominator


def zoom_siguiente(actual: float, arriba: bool) -> float:
    """Escala inmediatamente superior o inferior de ``ESCALAS_ZOOM``."""
    if arriba:
        for escala in ESCALAS_ZOOM:
            if escala > actual + 1e-9:
                return escala
        return ESCALAS_ZOOM[-1]
    for escala in reversed(ESCALAS_ZOOM):
        if escala < actual - 1e-9:
            return escala
    return ESCALAS_ZOOM[0]


def bloques_documento(extraido: dict) -> list[tuple[str, str]]:
    """Devuelve el documento como bloques (texto, tag) con separadores de página."""
    paginas = fuente_rectora(extraido).get("texto") or []
    bloques: list[tuple[str, str]] = []
    total = len(paginas)
    for numero, pagina in enumerate(paginas, 1):
        bloques.append((f"──────── pág. {numero}/{total} ────────\n", "sep"))
        texto = normalizar_panel((pagina.get("texto") or "").rstrip("\n"))
        if texto:
            bloques.append((texto + "\n", "texto"))
    return bloques


def cache_parser_vigente(ruta: Path) -> bool:
    """True solo si ``work/parsed.json`` lo generó exactamente este parser."""
    try:
        datos = json.loads(
            (ruta / "work" / "parsed.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return False
    return datos.get("parser_version") == PARSER_VERSION


def modulos_engine() -> list[str]:
    """Módulos del paquete, como nombres relativos. Sin rutas hardcodeadas."""
    base = REPO / "engine" / "fenix_engine"
    if not base.is_dir():
        return ["parse.py"]
    modulos = sorted(
        ruta.relative_to(base).as_posix()
        for ruta in base.rglob("*.py")
        if "__pycache__" not in ruta.parts
    )
    if "parse.py" not in modulos:
        modulos.insert(0, "parse.py")
    return modulos


def estado_banda_codigo(
    version_guardada: str | None,
    hash_guardado: str | None,
    version_actual: str,
    hash_actual: str,
) -> tuple[str, str]:
    """Estado de la banda de identidad del código del parser."""
    if not hash_guardado:
        return (
            "ambar",
            "este parseo no registró el hash del parser; "
            "reprocesá para poder auditarlo",
        )
    if hash_guardado == hash_actual:
        return (
            "verde",
            "código verificado: es el que produjo este parseo "
            f"({version_actual} · sha256 {hash_actual[:12]}…)",
        )
    return (
        "rojo",
        "⚠ el parser cambió desde este parseo "
        f"({version_guardada or '?'} → {version_actual}). "
        "El código que ves NO es el que produjo estos datos.",
    )


def estado_banda_archivo(
    version_guardada: str | None,
    hash_guardado: str | None,
    version_actual: str,
    hash_actual: str,
    ruta_mostrada: Path,
    ruta_duena: Path,
) -> tuple[str, str]:
    """Banda honesta: verde solo si se muestra el archivo dueño del hash."""
    if ruta_mostrada.resolve() != ruta_duena.resolve():
        return (
            "ajeno",
            f"⚠ estás viendo {ruta_mostrada.name}, que no es el que produjo "
            f"este parseo ({ruta_duena.name})",
        )
    return estado_banda_codigo(
        version_guardada, hash_guardado, version_actual, hash_actual
    )


# ------------------------------------------------- lente código ↔ documento
CLASE_CODIGO = "codigo"
CLASE_COMENTARIO = "comentario"
CLASE_IDENTIFICADOR = "identificador"

CLASE_POR_TOKEN = {
    tokenize.STRING: CLASE_CODIGO,
    tokenize.COMMENT: CLASE_COMENTARIO,
    tokenize.NAME: CLASE_IDENTIFICADOR,
}

ETIQUETA_CLASE = {
    CLASE_CODIGO: "código",
    CLASE_COMENTARIO: "comentarios",
    CLASE_IDENTIFICADOR: "identificadores",
}

# El resumen va en este orden, como pidió la usuaria.
ORDEN_RESUMEN = (CLASE_CODIGO, CLASE_COMENTARIO, CLASE_IDENTIFICADOR)

_PALABRA_TOKEN = re.compile(
    r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü][A-Za-zÁÉÍÓÚÑÜáéíóúñü'’\-]*"
)
_METACARACTERES_REGEX = set("\\[]()|^$+*?")
_MINIMO_FRASE = 12
_MINIMO_NOMBRE = 6


@dataclass(frozen=True)
class TextoComparacion:
    """Documento preparado una sola vez para comparar contra el código."""

    secuencia: str
    minusculas: frozenset[str]
    lineas: tuple[str, ...]
    lineas_originales: tuple[str, ...]


def preparar_comparacion(texto: str) -> TextoComparacion:
    """Normaliza el documento y deriva las señales que usa la lente.

    No hay listas de nombres ni de universidades: solo la forma del texto.
    """
    normalizado = normalizar_busqueda(texto)
    palabras = _PALABRA_TOKEN.findall(texto)
    minusculas = frozenset(
        normalizar_busqueda(palabra)
        for palabra in palabras
        if palabra[0].islower()
    )
    lineas = tuple(normalizar_busqueda(linea) for linea in texto.splitlines())
    secuencia = " " + " ".join(re.findall(r"[a-z0-9]+", normalizado)) + " "
    return TextoComparacion(
        secuencia,
        minusculas,
        lineas,
        tuple(texto.splitlines()),
    )


def parece_regex(texto: str) -> bool:
    """True para literales que son patrones y no contenido del documento."""
    metas = {caracter for caracter in texto if caracter in _METACARACTERES_REGEX}
    return "\\" in texto or "|" in texto or len(metas) >= 2


def _piezas(palabra: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalizar_busqueda(palabra))


def _nombre_con_coma(nombre: str, documento: TextoComparacion) -> bool:
    """Señal estructural de apellido bibliográfico: ``APELLIDO,`` en mayúsculas."""
    patron = re.compile(rf"(?<![a-z0-9]){re.escape(nombre)}(?![a-z0-9])")
    for original, normalizada in zip(
        documento.lineas_originales, documento.lineas, strict=False
    ):
        for coincidencia in patron.finditer(normalizada):
            fragmento = original[coincidencia.start() : coincidencia.end()]
            if (
                fragmento.isupper()
                and normalizada[coincidencia.end() :].lstrip().startswith(",")
            ):
                return True
    return False


def _coincidencia(
    texto: str, tipo_token: str, documento: TextoComparacion
) -> str | None:
    if tipo_token == "STRING" and parece_regex(texto):
        return None

    palabras = _PALABRA_TOKEN.findall(texto)
    piezas: list[str] = []
    mayusculas: list[bool] = []
    for palabra in palabras:
        for pieza in _piezas(palabra):
            piezas.append(pieza)
            mayusculas.append(palabra[0].isupper())

    # 1) dos o más palabras consecutivas presentes en el documento.
    for inicio in range(len(piezas)):
        for fin in range(len(piezas), inicio + 1, -1):
            if fin - inicio < 2:
                continue
            frase = " ".join(piezas[inicio:fin])
            if len(frase.replace(" ", "")) < _MINIMO_FRASE:
                continue
            if f" {frase} " not in documento.secuencia:
                continue
            # La frase debe aportar algo propio del documento: al menos una
            # palabra capitalizada que allí no aparezca en minúscula.
            if not any(
                mayusculas[indice] and piezas[indice] not in documento.minusculas
                for indice in range(inicio, fin)
            ):
                continue
            return frase

    # 2) un nombre capitalizado de 6+ letras con forma de apellido bibliográfico.
    for palabra in palabras:
        nombre = normalizar_busqueda(palabra)
        if (
            palabra[0].isupper()
            and len(palabra) >= _MINIMO_NOMBRE
            and nombre not in documento.minusculas
            and f" {nombre} " in documento.secuencia
            and _nombre_con_coma(nombre, documento)
        ):
            return palabra
    return None


def analizar_codigo(fuente: str, texto_documento: str) -> list[dict]:
    """Tokens del código que coinciden de forma distintiva con el documento.

    Devuelve hallazgos con línea, columnas, clase y el tramo coincidente.
    Es una lente: no filtra ni oculta ninguna línea del código.
    """
    documento = preparar_comparacion(texto_documento)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(fuente).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []

    hallazgos: list[dict] = []
    for token in tokens:
        clase = CLASE_POR_TOKEN.get(token.type)
        if clase is None:
            continue
        tipo = tokenize.tok_name[token.type]
        frase = _coincidencia(token.string, tipo, documento)
        if frase is None:
            continue
        primera_linea = token.string.strip().splitlines()
        hallazgos.append(
            {
                "linea": token.start[0],
                "columna": token.start[1],
                "inicio": f"{token.start[0]}.{token.start[1]}",
                "fin": f"{token.end[0]}.{token.end[1]}",
                "clase": clase,
                "texto": frase,
                "token": (primera_linea[0] if primera_linea else "")[:140],
            }
        )
    return hallazgos


def resumen_lente(hallazgos: list[dict]) -> str:
    """Resumen legible: ``3 en comentarios · 0 en código · …``."""
    conteo = {clase: 0 for clase in ETIQUETA_CLASE}
    for hallazgo in hallazgos:
        clase = hallazgo.get("clase")
        if clase in conteo:
            conteo[clase] += 1
    return " · ".join(
        f"{conteo[clase]} en {ETIQUETA_CLASE[clase]}" for clase in ORDEN_RESUMEN
    )


def tipo_por_etiqueta(etiqueta: str) -> str:
    """Adivina el tipo real a partir de la etiqueta del parser (editable)."""
    plano = unicodedata.normalize("NFKD", etiqueta or "")
    plano = plano.encode("ascii", "ignore").decode().upper()
    mapa = (
        ("BOLILLA", "bolilla"),
        ("UNIDAD TEM", "unidad temática"),
        ("EJE", "eje"),
        ("MODULO", "módulo"),
        ("BLOQUE", "bloque"),
        ("TEMA", "tema"),
        ("PARTE", "parte"),
        ("SECCION", "sección"),
        ("CAPITULO", "capítulo"),
        ("TALLER", "taller"),
    )
    for clave, valor in mapa:
        if clave in plano:
            return valor
    return "unidad"


# --------------------------------------------------- plantilla de verdad humana
# La plantilla reemplaza la auditoría tarjeta por tarjeta: la usuaria la llena
# una vez por documento (ella hace de parser) y después cada versión del parser
# se compara contra esa plantilla. Todo lo de este bloque es puro y sin Tk.
MODOS = ("Plantilla", "Auditoría", "Tarjetas")

TIPOS_TARJETA = ("unidad", "punto", "subpunto", "cita", "nodo", "estructura")
# Destinos sin nodo del desplegable «Pertenece a». Se guardan como texto en
# ``padre`` porque los nodos se identifican con números: ``raiz`` es el
# documento entero y ``general`` la bibliografía general.
PADRE_RAIZ = "raiz"
PADRE_GENERAL = "general"
# El esquema v2 no tiene tipos cerrados: ``tipo`` es texto libre. Estas son
# solo las sugerencias que ofrece el combobox editable (se puede escribir otro).
TIPOS_NODO_SUGERIDOS = (
    "bloque temático",
    "unidad",
    "punto",
    "subpunto",
    "guía",
    "eje",
    "núcleo",
    "capítulo",
    "otro",
)
# Tipo por defecto cuando la tarjeta no declara uno, según su profundidad.
# Es una ayuda de la UI: el archivo guardado siempre lleva un tipo explícito.
TIPO_POR_PROFUNDIDAD = ("unidad", "punto", "subpunto", "nodo")
# Mismos vocabularios que ``engine/fenix_engine/verdad.py``; la UI los muestra
# con tilde y al guardar se traducen a la forma sin tilde del esquema.
TIPOS_UNIDAD = ("unidad", "bolilla", "eje", "núcleo", "bloque", "capítulo", "guía", "otro")
CATEGORIAS_CITA = (
    "obligatoria",
    "complementaria",
    "específica",
    "ampliatoria",
    "especial",
    "general",
)
_UNIDAD_VERDAD = {
    "unidad": "unidad",
    "bolilla": "bolilla",
    "eje": "eje",
    "núcleo": "nucleo",
    "bloque": "bloque",
    "capítulo": "capitulo",
    "otro": "otro",
}
_CATEGORIA_VERDAD = {
    "obligatoria": "obligatoria",
    "complementaria": "complementaria",
    "específica": "especifica",
    "ampliatoria": "ampliatoria",
    "especial": "especial",
    "general": "general",
}
_UNIDAD_UI = {valor: clave for clave, valor in _UNIDAD_VERDAD.items()}
_CATEGORIA_UI = {valor: clave for clave, valor in _CATEGORIA_VERDAD.items()}
CAMPOS_METADATOS = (
    ("tipo_documento", "tipo de documento"),
    ("institucion", "institución"),
    ("facultad", "facultad"),
    ("carrera", "carrera"),
    ("catedra", "cátedra"),
    ("anio", "año"),
    ("anio_cursada", "año de cursada"),
    ("vigencia", "vigencia"),
    ("regimen", "régimen"),
    ("carga_horaria", "carga horaria"),
    ("equipo", "equipo"),
)
FORMATOS_UNIDAD = TIPOS_UNIDAD
# Visores de PDF en orden de preferencia. Sin xdg-open: su default puede ser
# un IDE, no un lector de PDF.
VISORES_PDF = ("atril", "evince", "xreader", "zathura", "xpdf", "mupdf", "okular", "qpdfview")
# Ofimáticos: AbiWord para DOCX livianos; LibreOffice como alternativa.
VISORES_DOCX = ("abiword",)
VISORES_OTROS = ("lowriter", "soffice")
# La consola ocupa el 40 % de la pantalla y el visor externo el 60 %.
ANCHO_CONSOLA = 546
ALTO_CONSOLA = 716
ANCHO_RIEL_PLANTILLA = 44
# Único ancho fijo de la interfaz: la barra lateral de la plantilla.


def ruta_verdad(proyecto: str) -> Path:
    """``<proyecto>/verdad/verdad.json``: la plantilla humana del documento."""
    return fenix_home() / fenix_slug(proyecto) / "verdad" / "verdad.json"


def resumen_metadatos(metadatos: dict | None) -> str:
    """Lo esencial para leer el encabezado cerrado: institución · carrera · año."""
    datos = metadatos or {}
    partes = [
        _texto_limpio(datos.get(clave))
        for clave in ("institucion", "carrera", "anio")
    ]
    partes = [parte for parte in partes if parte]
    if not partes:
        for clave, _etiqueta in CAMPOS_METADATOS:
            valor = _texto_limpio(datos.get(clave))
            if valor:
                partes.append(valor)
                break
    return " · ".join(partes)


def contar_metadatos(metadatos: dict | None) -> tuple[int, int]:
    """(campos con texto, campos totales) para el contador del encabezado."""
    datos = metadatos or {}
    llenos = sum(
        1
        for clave, _etiqueta in CAMPOS_METADATOS
        if _texto_limpio(datos.get(clave))
    )
    return llenos, len(CAMPOS_METADATOS)


def titulo_metadatos(metadatos: dict | None, abierto: bool) -> str:
    """Encabezado de una línea: flecha, contador y resumen de lo ya cargado."""
    llenos, total = contar_metadatos(metadatos)
    flecha = "▾" if abierto else "▸"
    texto = f"Metadatos de la cátedra {flecha} ({llenos}/{total})"
    resumen = resumen_metadatos(metadatos)
    if resumen:
        texto += f" · {resumen}"
    return texto


def titulo_observaciones(abierto: bool) -> str:
    """Encabezado de una línea del bloque de observaciones globales."""
    flecha = "▾" if abierto else "▸"
    return f"Observaciones para el sistema {flecha}"


ANTI_TIPOS = (
    "cátedra",
    "unidad",
    "punto",
    "subpunto",
    "cita",
    "contenido",
    "estructura",
    "no contiene material útil",
    "otro",
)


PERTENENCIAS_CORPUS = (
    "",
    "portada",
    "datos",
    "fundamentación",
    "objetivos",
    "contenidos",
    "cátedra",
    "unidad",
    "punto",
    "subpunto",
    "título",
    "subtítulo",
    "bibliografía",
    "cronograma",
    "evaluación",
    "anexo",
    "otro",
)

NIVELES_ESTRUCTURALES_ETIQUETAS = tuple(
    etiqueta for _clave, etiqueta in NIVELES_ESTRUCTURALES
)
# Un color por nivel jerárquico (fondo suave, borde/insignia fuerte). Sirve
# para recorrer las tarjetas estructurales de un vistazo y detectar un nivel
# mal asignado sin leer cada combo.
COLORES_NIVEL_ESTRUCTURAL = {
    "titulo_principal": ("#f7d9de", "#9b1c2e"),
    "subtitulo": ("#ffe1cf", "#b84a12"),
    "seccion": ("#ffefc2", "#8f6500"),
    "subseccion": ("#e8f2c4", "#5a7a12"),
    "apartado": ("#d6f0d8", "#2b7432"),
    "subapartado": ("#c9eee8", "#14756a"),
    "epigrafe": ("#c9e9f5", "#176b8a"),
    "subepigrafe": ("#d6e3fa", "#2a579c"),
    "inciso": ("#e3d9f7", "#55359b"),
    "subinciso": ("#f1d6ee", "#8a2e80"),
    "parrafo": ("#f8d9e4", "#a12d5c"),
    "subparrafo": ("#e9dfca", "#73562b"),
    "pie_pagina": ("#e6e6e6", "#5c5c5c"),
    "encabezado": ("#d9dce8", "#4a5273"),
}
COLOR_NIVEL_SIN_ASIGNAR = (BG, BG_HUE, MUTED)


def color_nivel_estructural(valor: object) -> tuple[str, str, str]:
    """Devuelve ``(fondo, borde, texto_insignia)`` para un nivel estructural."""
    clave = normalizar_nivel_estructural(valor)
    color = COLORES_NIVEL_ESTRUCTURAL.get(clave)
    if color is None:
        return (BG, BG_HUE, MUTED)
    fondo, borde = color
    return (fondo, borde, "#ffffff")


def _pagina_corpus(valor: object) -> int | str:
    """Número de página como entero cuando es numérico; si no, texto limpio."""
    if isinstance(valor, bool):
        return ""
    if isinstance(valor, int):
        return valor if valor >= 0 else ""
    texto = str(valor or "").strip()
    if not texto:
        return ""
    if texto.isdigit():
        return int(texto)
    return texto


def normalizar_orden_corpus(valores: object) -> list[dict]:
    """Limpiar la lista ordenada de títulos/subtítulos del corpus.

    Conserva el orden y guarda por elemento ``{"texto", "pertenencia",
    "pagina"}``. Acepta strings viejos (se convierten con pertenencia y página
    vacías). Las filas sin texto no se guardan (son casillas de trabajo UI).
    """
    if not isinstance(valores, (list, tuple)):
        return []
    salida: list[dict] = []
    for valor in valores:
        anti = False
        nivel = ""
        extra: dict = {}
        if isinstance(valor, str):
            texto = valor.strip()
            pertenencia = ""
            pagina: int | str = ""
            nota = ""
        elif isinstance(valor, dict):
            texto = str(valor.get("texto") or "").strip()
            pertenencia = str(valor.get("pertenencia") or "").strip()
            pagina = _pagina_corpus(valor.get("pagina"))
            nota = str(valor.get("nota") or "").strip()
            anti = bool(valor.get("anti"))
            bruto_nivel = str(valor.get("nivel") or "").strip()
            nivel = (
                normalizar_nivel_estructural(bruto_nivel) or bruto_nivel
            )
            for campo in (
                "categoria_estructura",
                "categoria_contenido",
                "tarjeta_id",
                "anti_tipo",
            ):
                valor_campo = str(valor.get(campo) or "").strip()
                if valor_campo:
                    extra[campo] = valor_campo
            if "padre_id" in valor and isinstance(valor.get("padre_id"), (int, str)):
                extra["padre_id"] = valor["padre_id"]
            if "profundidad" in valor and isinstance(valor.get("profundidad"), (int, str)):
                extra["profundidad"] = valor["profundidad"]
        else:
            continue
        if texto:
            item = {
                "texto": texto,
                "pertenencia": pertenencia,
                "pagina": pagina,
            }
            if nivel:
                item["nivel"] = nivel
            if nota:
                item["nota"] = nota
            if anti:
                item["anti"] = True
            item.update(extra)
            salida.append(item)
    return salida


def normalizar_anti_ejemplos(ejemplos: object) -> list[dict]:
    """Normalizar ejemplos negativos ``{tipo, texto}``.

    Acepta también strings sueltos por compatibilidad con datos escritos a
    mano (se guardan con ``tipo: otro``). El texto vacío no se guarda.
    """
    if not isinstance(ejemplos, (list, tuple)):
        return []
    salida: list[dict] = []
    for ejemplo in ejemplos:
        nota = ""
        if isinstance(ejemplo, str):
            tipo = "otro"
            texto = ejemplo.strip()
        elif isinstance(ejemplo, dict):
            tipo = str(ejemplo.get("tipo") or "otro").strip() or "otro"
            texto = str(ejemplo.get("texto") or "").strip()
            nota = str(ejemplo.get("nota") or "").strip()
        else:
            continue
        if texto:
            item = {"tipo": tipo, "texto": texto}
            if nota:
                item["nota"] = nota
            salida.append(item)
    return salida


def titulo_orden_corpus(abierto: bool, cantidad: int) -> str:
    flecha = "▾" if abierto else "▸"
    return f"Formato del corpus · orden de títulos {flecha} ({cantidad})"


def titulo_anti_ejemplos(abierto: bool, cantidad: int) -> str:
    flecha = "▾" if abierto else "▸"
    return f"Anti-ejemplos · lo que NO es {flecha} ({cantidad})"


def titulo_tarjetas_estructura(cantidad: int) -> str:
    return f"Tarjetas estructurales · orden del documento ({cantidad})"


def titulo_notas(abierto: bool, cantidad: int) -> str:
    flecha = "▾" if abierto else "▸"
    return f"Notas del documento {flecha} ({cantidad})"


def clave_revision(hallazgo: dict) -> str:
    """Clave estable de un hallazgo para recordar que ya se revisó.

    Delega en ``fenix_engine.fiscal`` cuando está disponible y, mientras el
    módulo no exista, usa la misma forma mínima: código, nivel, contexto, ids
    ordenados y mensaje.
    """
    modulo = cargar_modulo_fiscal()
    if modulo is not None:
        try:
            return modulo.clave_hallazgo(hallazgo)
        except Exception:  # noqa: BLE001 - una clave nunca rompe la consola
            pass
    codigo = str(hallazgo.get("codigo", ""))
    nivel = str(hallazgo.get("nivel", ""))
    ids = sorted(
        {
            str(item)
            for item in hallazgo.get("ids") or []
            if str(item)
        }
    )
    if ids:
        return "|".join((codigo, nivel, ",".join(ids)))
    return "|".join(
        (
            codigo,
            nivel,
            str(hallazgo.get("contexto", "")),
            str(hallazgo.get("mensaje", "")),
        )
    )


def items_con_tarjeta(
    hallazgo: dict, tarjetas: list[dict]
) -> list[tuple[int | None, dict | None]]:
    """Pares (ident de tarjeta real, ítem) en el orden del hallazgo.

    ``None`` significa que el ítem no tiene tarjeta (metadato, documento o
    referencia rota). Una tarjeta de cita se resuelve por nodo contenedor y
    texto completo; si el texto ya se editó, se cae al contenedor.
    """
    mapa_nodos = {valor: ident for ident, valor in ids_nodos(tarjetas).items()}
    por_clave: dict[tuple[str, str], list[int]] = {}
    por_texto: dict[str, list[int]] = {}
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") != "cita":
            continue
        texto = _texto_limpio(tarjeta.get("texto"))
        referencias = referencias_cita(tarjeta) or [""]
        for referencia in referencias:
            por_clave.setdefault((referencia, texto), []).append(tarjeta.get("ident"))
        por_texto.setdefault(texto, []).append(tarjeta.get("ident"))

    usadas: set[int] = set()
    pares: list[tuple[int | None, dict | None]] = []
    for item in hallazgo.get("items") or []:
        if not isinstance(item, dict):
            pares.append((None, item))
            continue
        texto = _texto_limpio(item.get("texto"))
        tipo = _texto_limpio(item.get("tipo"))
        if tipo == "cita":
            candidatas = [
                ident
                for ident in por_clave.get((item.get("id"), texto), [])
                if ident not in usadas
            ]
            if not candidatas:
                candidatas = [
                    ident
                    for ident in por_texto.get(texto, [])
                    if ident not in usadas
                ]
            if not candidatas:
                # La tarjeta pudo editarse después de generar el hallazgo:
                # se cae al contenedor para no perder el editor real.
                contenedor = str(item.get("id") or "")
                candidatas = [
                    tarjeta.get("ident")
                    for tarjeta in tarjetas
                    if tarjeta.get("tipo") == "cita"
                    and tarjeta.get("ident") not in usadas
                    and (
                        not contenedor
                        or contenedor in referencias_cita(tarjeta)
                    )
                ]
            ident = candidatas[0] if candidatas else None
        else:
            ident = mapa_nodos.get(str(item.get("id") or ""))
        if ident is not None and ident in usadas:
            ident = None
        if ident is not None:
            usadas.add(ident)
        pares.append((ident, item))
    if not pares:
        for identificador in hallazgo.get("ids") or []:
            ident = mapa_nodos.get(str(identificador))
            if ident is not None and ident not in usadas:
                usadas.add(ident)
                pares.append((ident, None))
    return pares


def tarjetas_del_hallazgo(hallazgo: dict, tarjetas: list[dict]) -> list[int]:
    """Idents de las tarjetas reales implicadas en un hallazgo, en orden."""
    return [
        ident
        for ident, _item in items_con_tarjeta(hallazgo, tarjetas)
        if ident is not None
    ]


def repartir_tarjetas(
    hallazgos: list[dict], tarjetas: list[dict]
) -> list[dict]:
    """Qué tarjetas se dibujan en cada grupo y cuáles solo se referencian.

    Una tarjeta se renderiza una sola vez: si participa de otro hallazgo, el
    segundo grupo muestra el texto completo en modo lectura y «ver en grupo N».
    """
    vistos: dict[int, int] = {}
    reparto: list[dict] = []
    for indice, hallazgo in enumerate(hallazgos):
        mostrar: list[int] = []
        referencias: list[dict] = []
        for ident, item in items_con_tarjeta(hallazgo, tarjetas):
            if ident is None:
                continue
            if ident in vistos:
                referencias.append(
                    {
                        "id": ident,
                        "grupo": vistos[ident],
                        "texto": (item or {}).get("texto", ""),
                    }
                )
            else:
                vistos[ident] = indice
                mostrar.append(ident)
        reparto.append({"mostrar": mostrar, "referencias": referencias})
    return reparto


def separar_revisor(
    hallazgos: list[dict], revision: set[str]
) -> tuple[list[dict], list[dict]]:
    """(pendientes, falsos positivos) según las claves marcadas."""
    pendientes = [
        hallazgo
        for hallazgo in hallazgos
        if clave_revision(hallazgo) not in revision
    ]
    falsos = [
        hallazgo
        for hallazgo in hallazgos
        if clave_revision(hallazgo) in revision
    ]
    return pendientes, falsos


def resumen_revisor(
    hallazgos: list[dict], revision: set[str]
) -> tuple[int, int]:
    """(pendientes, falsos positivos) de los hallazgos actuales."""
    pendientes, falsos = separar_revisor(hallazgos, revision)
    return len(pendientes), len(falsos)


def texto_contador_revisor(pendientes: int, falsos: int) -> str:
    """Contador de la franja: «N pendientes · M falsos positivos»."""
    if pendientes == 0 and falsos == 0:
        return "Sin pendientes"
    def plural(cantidad: int) -> str:
        return "" if cantidad == 1 else "s"

    return (
        f"{pendientes} pendiente{plural(pendientes)} · "
        f"{falsos} falso{plural(falsos)} positivo{plural(falsos)}"
    )


def aplicar_revision(verdad: dict, revision: set[str]) -> dict:
    """Guarda las claves revisadas en ``provenance.revision`` del JSON."""
    provenance = verdad.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {"fecha": "", "autor": "", "nota": ""}
        verdad["provenance"] = provenance
    provenance["revision"] = sorted(revision)
    return verdad


def _revision_de(verdad: dict | None) -> set[str]:
    """Claves de hallazgos ya marcados «revisado» en ``provenance.revision``."""
    datos = verdad if isinstance(verdad, dict) else {}
    provenance = datos.get("provenance")
    if not isinstance(provenance, dict):
        return set()
    valores = provenance.get("revision")
    if not isinstance(valores, list):
        return set()
    return {
        valor for valor in valores if isinstance(valor, str) and valor
    }


def cargar_modulo_fiscal():
    """Importa ``fenix_engine.fiscal`` si existe; None mientras no esté."""
    try:
        from fenix_engine import fiscal as modulo
    except Exception:  # noqa: BLE001 - módulo ausente o a medio escribir
        return None
    return modulo


def cargar_modulo_arbitraje():
    """Importa ``fenix_engine.arbitraje`` si existe; None si no está."""
    try:
        from fenix_engine import arbitraje as modulo
    except Exception:  # noqa: BLE001 - módulo ausente o a medio escribir
        return None
    return modulo


def debe_disparar_aprendizaje(
    anterior: str | None, nuevo: str | None
) -> bool:
    """Solo si el proyecto del documento abandonado cambia de verdad."""
    return bool(anterior) and bool(nuevo) and anterior != nuevo


def comando_aprendizaje(proyecto: str) -> list[str]:
    """Comando desacoplado que genera el expediente del proyecto."""
    return [
        sys.executable,
        str(REPO / "tools" / "aprendizaje.py"),
        proyecto,
    ]


def _proyecto_tiene_plantilla(proyecto: str) -> bool:
    base = fenix_home() / fenix_slug(proyecto) / "verdad"
    return (base / "verdad.json").is_file() or (base / "borrador.json").is_file()


def lanzar_aprendizaje(proyecto: str) -> bool:
    """Lanza ``tools/aprendizaje.py`` en segundo plano; nunca rompe la UI."""
    if not proyecto or not _proyecto_tiene_plantilla(proyecto):
        return False
    try:
        subprocess.Popen(
            comando_aprendizaje(proyecto),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd=str(REPO),
        )
    except OSError:
        return False
    return True


def cargar_modulo_verdad():
    """Importa ``fenix_engine.verdad`` si existe; None mientras no esté.

    Se importa de forma perezosa a propósito: la consola tiene que abrir y
    mostrar «módulo no disponible» aunque el otro agente todavía no lo haya
    escrito.
    """
    try:
        from fenix_engine import verdad as modulo
    except Exception:  # noqa: BLE001 - módulo ausente o a medio escribir
        return None
    return modulo


def ruta_original(documento: Path | None, proyecto: str) -> Path | None:
    """Archivo real del documento: primero la copia de ``raw/``, si no el origen."""
    if documento is None:
        return None
    raiz = fenix_home() / fenix_slug(proyecto)
    candidatos = (
        raiz / "raw" / documento.name,
        raiz / "raw" / f"{documento.stem}.pdf",
    )
    for candidato in candidatos:
        if candidato.is_file():
            return candidato
    if documento.is_file():
        return documento
    return None


def nueva_tarjeta(
    tipo: str,
    ident: int,
    texto: str = "",
    categoria: str = "",
    padre: int | str | None = None,
    *,
    categoria_estructura: str = "",
    pagina: object = "",
    anti: bool = False,
    anti_tipo: str = "",
) -> dict:
    """Tarjeta de la plantilla. ``ident`` la identifica en la UI y en los tests.

    ``tipo`` es la clase de tarjeta (``unidad``/``punto``/``subpunto``/
    ``cita``/``nodo``); ``categoria`` guarda el tipo libre del nodo o la
    categoría de la cita. ``padre`` fija la anidación explícita que crea el
    botón «dentro» o el desplegable «Pertenece a» de las citas (admite un
    ``ident`` o los destinos ``PADRE_RAIZ``/``PADRE_GENERAL``); sin ``padre``
    se usa el orden de inserción de siempre.
    """
    tarjeta = {"ident": ident, "tipo": tipo, "texto": texto, "categoria": categoria}
    if padre is not None:
        tarjeta["padre"] = padre
    if categoria_estructura:
        tarjeta["categoria_estructura"] = categoria_estructura
    if pagina not in ("", None):
        tarjeta["pagina"] = _pagina_corpus(pagina)
    if anti:
        tarjeta["anti"] = True
    if anti_tipo:
        tarjeta["anti_tipo"] = anti_tipo
    return tarjeta


def _padre_ident(valor: object) -> int | None:
    """``ident`` numérico del padre, o None si es un destino sin nodo."""
    if isinstance(valor, bool):
        return None
    try:
        return int(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def tipo_efectivo(tarjeta: dict) -> str:
    """Tipo real del nodo: el libre de ``categoria`` si la tarjeta es ``nodo``.

    Una tarjeta creada con «dentro» es de clase ``nodo`` y lleva su tipo en
    ``categoria`` («bloque», «unidad», …). Para decidir dónde cae un punto hay
    que mirar ese tipo, no la clase de la tarjeta.
    """
    if tarjeta.get("tipo") == "nodo":
        return str(tarjeta.get("categoria") or "").strip().lower()
    if tarjeta.get("tipo") == "estructura":
        return "estructura"
    return str(tarjeta.get("tipo") or "").strip().lower()


def tipo_hijo_sugerido(tipo_padre: object) -> str:
    """Tipo por defecto del hijo que crea «dentro». Es solo una sugerencia.

    La relación clásica es unidad → punto → subpunto; un bloque o un capítulo
    abre unidades. El resultado se puede editar en el combobox de la tarjeta,
    porque los tipos son texto libre.
    """
    tipo = _texto_limpio(tipo_padre).lower()
    if tipo == "estructura":
        return "estructura"
    if tipo in ("punto", "subpunto"):
        return "subpunto"
    if tipo in ("bloque", "bloque temático", "capítulo", "capítulo temático", "guía"):
        return "unidad"
    return "punto"


def _ultimo_por_tipo(tarjetas: list[dict], buscados: tuple[str, ...]) -> int | None:
    for tarjeta in reversed(tarjetas):
        if tipo_efectivo(tarjeta) in buscados:
            return _ident(tarjeta)
    return None


def destino_tarjeta(tarjetas: list[dict], tipo: str) -> str | None:
    """Dónde cae una tarjeta nueva según lo ya insertado.

    Devuelve ``raiz``, ``unidad``, ``punto``, ``subpunto``, ``general`` o
    ``None`` cuando todavía falta el contenedor (un punto sin unidad). El
    botón «dentro» no usa esto: fija el padre a mano.
    """
    if tipo in ("unidad", "nodo"):
        return "raiz"
    if tipo == "punto":
        return "unidad" if _ultimo_por_tipo(tarjetas, ("unidad",)) is not None else None
    if tipo == "subpunto":
        return "punto" if _ultimo_por_tipo(tarjetas, ("punto",)) is not None else None
    if tipo == "cita":
        return "general"
    return None


def autoparentar_estructura(tarjetas: list[dict]) -> None:
    """Regla de orden: los SUBTÍTULO sin padre cuelgan del TÍTULO vigente.

    Si la humana ya fijó un padre con hijo/padre/tío/hermano o el desplegable,
    se respeta. ENCABEZADO, PIE DE PÁGINA y categorías libres no se inventan.
    """
    ultimo_titulo: dict | None = None
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") != "estructura":
            continue
        clave = clave_categoria(tarjeta.get("categoria_estructura"))
        if clave == "subtitulo" and tarjeta.get("padre") is None:
            if ultimo_titulo is not None:
                tarjeta["padre"] = ultimo_titulo.get("ident")
        elif clave == "titulo":
            ultimo_titulo = tarjeta


def armar_arbol(tarjetas: list[dict]) -> dict:
    """Arma el árbol de nodos y citas respetando padres explícitos y orden.

    Cada nodo conserva la referencia a su tarjeta para poder mostrar sangría y
    guardar el texto sin duplicarlo. ``padre`` manda: un nodo o una cita pueden
    colgar de un nodo que aparece **más abajo** en la lista, porque los nodos se
    registran primero y la anidación se resuelve después. Los nodos punto y
    subpunto sin ``padre`` se infieren por orden (unidad → punto → subpunto),
    pero **las citas nunca**: una cita sin ``padre`` explícito va a
    ``citas_generales`` con ``pertenece_a: []``.

    Las citas pueden declarar un destino sin nodo: ``PADRE_GENERAL`` las manda a
    ``citas_generales`` y ``PADRE_RAIZ`` a ``citas_raiz`` (bibliografía de todo
    el documento). En los nodos, ``PADRE_RAIZ`` es la raíz explícita: el nodo no
    se infiere por orden aunque sea un punto. Una cita cuyo ``padre`` ya no
    existe va a la bibliografía general en lugar de perderse.
    """
    autoparentar_estructura(tarjetas)
    arbol: dict = {
        "nodos": [],
        "citas_raiz": [],
        "citas_generales": [],
        "sin_ubicar": [],
    }
    # Paso 1: registrar todos los nodos. Así un ``padre`` puede apuntar hacia
    # adelante sin depender del orden de la lista.
    nodos: dict[int, dict] = {}
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") == "cita":
            continue
        nodos[_ident(tarjeta)] = {"tarjeta": tarjeta, "hijos": [], "citas": []}

    padres: dict[int, int] = {}
    raices: list[int] = []
    ultimo_unidad: dict | None = None
    ultimo_punto: dict | None = None

    # Paso 2: en orden de lectura, resolver el padre de cada nodo.
    for tarjeta in tarjetas:
        tipo = tarjeta.get("tipo")
        ident = _ident(tarjeta)
        if tipo == "cita":
            continue
        nodo = nodos[ident]
        # «raíz» explícita: el nodo va a la raíz aunque sea un punto. Sin esto
        # la inferencia histórica lo colgaría de la última unidad abierta.
        raiz_explicita = tarjeta.get("padre") == PADRE_RAIZ
        padre_id = None if raiz_explicita else _padre_ident(tarjeta.get("padre"))
        padre: dict | None = None
        if padre_id is not None:
            if padre_id != ident:
                padre = nodos.get(padre_id)
        elif raiz_explicita:
            padre = None
        elif tipo == "punto":
            padre = ultimo_unidad
        elif tipo == "subpunto":
            padre = ultimo_punto

        if padre is None:
            # Un punto o un subpunto sin contenedor no se inventa; y un padre
            # declarado que no existe tampoco se adivina: quedan sin ubicar.
            if not raiz_explicita and (
                padre_id is not None or tipo in ("punto", "subpunto")
            ):
                arbol["sin_ubicar"].append(tarjeta)
                continue
            raices.append(ident)
        else:
            padres[ident] = _ident(padre)

        efectivo = tipo_efectivo(tarjeta)
        if efectivo == "unidad":
            ultimo_unidad = nodo
            ultimo_punto = None
        elif efectivo == "punto":
            ultimo_punto = nodo
        elif padre is None and tipo == "nodo":
            # Contenedor raíz (bloque, guía, eje): abre sección nueva y los
            # puntos siguientes no deben colgar de la unidad anterior.
            ultimo_unidad = None
            ultimo_punto = None

    # Paso 3: colgar los hijos en orden de lectura y descartar ciclos: lo que no
    # se alcanza desde una raíz no puede serializarse, así que se avisa.
    for ident, padre_id in padres.items():
        nodos[padre_id]["hijos"].append(nodos[ident])
    alcanzables: set[int] = set()
    pila = list(raices)
    while pila:
        ident = pila.pop()
        if ident in alcanzables:
            continue
        alcanzables.add(ident)
        pila.extend(_ident(hijo) for hijo in nodos[ident]["hijos"])
    for ident in padres:
        if ident not in alcanzables:
            arbol["sin_ubicar"].append(nodos[ident]["tarjeta"])
    arbol["nodos"] = [nodos[ident] for ident in raices]

    # Paso 4: ubicar las citas con el mapa de nodos ya completo.
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") != "cita":
            continue
        destino = tarjeta.get("padre")
        if destino == PADRE_GENERAL:
            arbol["citas_generales"].append(tarjeta)
            continue
        if destino == PADRE_RAIZ:
            arbol["citas_raiz"].append(tarjeta)
            continue
        padre_id = _padre_ident(destino)
        contenedor = (
            nodos.get(padre_id)
            if padre_id is not None and padre_id in alcanzables
            else None
        )
        if contenedor is None:
            arbol["citas_generales"].append(tarjeta)
        else:
            contenedor["citas"].append(tarjeta)
    return arbol


def descendientes_tarjetas(tarjetas: list[dict], ident: object) -> set[int]:
    """Idents de la tarjeta y de todo lo que cuelga de ella (citas incluidas)."""
    try:
        raiz = int(ident)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return set()
    descendientes = {raiz}
    cambio = True
    while cambio:
        cambio = False
        for tarjeta in tarjetas:
            actual = _ident(tarjeta)
            if actual in descendientes:
                continue
            if _padre_ident(tarjeta.get("padre")) in descendientes:
                descendientes.add(actual)
                cambio = True
    return descendientes


def mover_tarjeta(tarjetas: list[dict], ident: object, paso: int) -> list[dict]:
    """Mueve la tarjeta con todo su subárbol un vecino visible (↑/↓).

    El subárbol se toma por ``padre``, así que los hijos y sus citas viajan con
    la tarjeta en lugar de quedar sueltos. Devuelve el orden nuevo de la lista.
    """
    if not paso:
        return list(tarjetas)
    ids = descendientes_tarjetas(tarjetas, ident)
    if not ids:
        return list(tarjetas)
    orden = orden_visible(tarjetas)
    bloque = [tarjeta for tarjeta in orden if _ident(tarjeta) in ids]
    resto = [tarjeta for tarjeta in orden if _ident(tarjeta) not in ids]
    if not bloque or not resto:
        return orden
    inicio = orden.index(bloque[0])
    if paso < 0:
        if inicio == 0:
            return orden
        vecino = orden[inicio - 1]
        destino = resto.index(vecino)
        return resto[:destino] + bloque + resto[destino:]
    fin = orden.index(bloque[-1]) + 1
    if fin >= len(orden):
        return orden
    vecino = orden[fin]
    destino = resto.index(vecino) + 1
    return resto[:destino] + bloque + resto[destino:]


def profundidad_tarjetas(arbol: dict) -> dict[int, int]:
    """Sangría de cada tarjeta: nodos por nivel y citas un escalón más."""
    profundidad: dict[int, int] = {}

    def recorrer(nodos: list[dict], nivel: int) -> None:
        for nodo in nodos:
            profundidad[_ident(nodo)] = nivel
            for cita in nodo.get("citas") or []:
                profundidad[_ident(cita)] = nivel + 1
            recorrer(nodo.get("hijos") or [], nivel + 1)

    recorrer(arbol.get("nodos") or [], 0)
    for cita in arbol.get("citas_raiz") or []:
        profundidad[_ident(cita)] = 0
    for cita in arbol.get("citas_generales") or []:
        profundidad[_ident(cita)] = 0
    for tarjeta in arbol.get("sin_ubicar") or []:
        profundidad[_ident(tarjeta)] = 0
    return profundidad


def _ident(nodo: dict) -> int:
    tarjeta = nodo.get("tarjeta", nodo)
    try:
        return int(tarjeta.get("ident", 0))
    except (TypeError, ValueError):
        return 0


def _texto_limpio(valor: object) -> str:
    if valor is None:
        return ""
    return str(valor).strip()


def aplanar_arbol(arbol: dict) -> list[dict]:
    """Lista plana de lo esperado: la forma fácil de comparar contra el parser."""
    esperado: list[dict] = []

    def agregar(tipo: str, ruta: str, texto: str, categoria: str = "") -> None:
        esperado.append(
            {"tipo": tipo, "ruta": ruta, "texto": texto, "categoria": categoria}
        )

    def recorrer(nodos: list[dict], prefijo: str) -> None:
        for indice, nodo in enumerate(nodos, 1):
            tarjeta = nodo["tarjeta"]
            ruta = f"{prefijo}.{indice}" if prefijo else str(indice)
            tipo_libre = _texto_limpio(tarjeta.get("categoria")) or tarjeta.get("tipo")
            agregar(
                str(tarjeta.get("tipo")),
                ruta,
                _texto_limpio(tarjeta.get("texto")),
                _texto_limpio(tipo_libre),
            )
            recorrer(nodo.get("hijos") or [], ruta)
            for cita in nodo.get("citas") or []:
                agregar(
                    "cita",
                    ruta,
                    _texto_limpio(cita.get("texto")),
                    _texto_limpio(cita.get("categoria")),
                )

    recorrer(arbol.get("nodos") or [], "")
    for cita in arbol.get("citas_raiz") or []:
        agregar(
            "cita",
            "raiz",
            _texto_limpio(cita.get("texto")),
            _texto_limpio(cita.get("categoria")),
        )
    for cita in arbol.get("citas_generales") or []:
        agregar(
            "cita",
            "general",
            _texto_limpio(cita.get("texto")),
            _texto_limpio(cita.get("categoria")),
        )
    return esperado


def ancestros_tarjeta(tarjetas: list[dict], ident: object) -> list[int]:
    """Idents de los ancestros, del padre directo hacia arriba.

    Se corta en la primera tarjeta sin padre (o con ``PADRE_RAIZ``), y los
    padres inexistentes o repetidos no alargan la cadena: una tarjeta no puede
    ser su propio ancestro.
    """
    try:
        actual = int(ident)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return []
    por_ident = {_ident(tarjeta): tarjeta for tarjeta in tarjetas}
    cadena: list[int] = []
    vistos = {actual}
    while True:
        tarjeta = por_ident.get(actual)
        if tarjeta is None:
            break
        padre_id = _padre_ident(tarjeta.get("padre"))
        if padre_id is None or padre_id not in por_ident or padre_id in vistos:
            break
        cadena.append(padre_id)
        vistos.add(padre_id)
        actual = padre_id
    return cadena


def niveles_padre(tarjetas: list[dict], tarjeta: dict) -> list[int]:
    """Niveles que ofrece el botón «padre»: 1 = padre directo, 2 = abuelo…

    Un nodo raíz admite un solo nivel: envolverlo con un padre nuevo. Cuantos
    más ancestros tenga, más arriba se puede insertar el nodo nuevo.
    """
    return list(range(1, len(ancestros_tarjeta(tarjetas, tarjeta.get("ident"))) + 2))


def nombre_nivel_padre(nivel: int) -> str:
    """Etiqueta del menú «padre»: nivel 1 = padre directo, 2 = abuelo…"""
    nombres = ("padre directo", "abuelo", "bisabuelo", "tatarabuelo")
    if 1 <= nivel <= len(nombres):
        return f"{nombres[nivel - 1]} (nivel {nivel})"
    return f"nivel {nivel}"


def tipo_padre_sugerido(tipo_hijo: object) -> str:
    """Tipo por defecto del nodo nuevo que se crea por encima («padre»).

    Es la relación inversa de ``tipo_hijo_sugerido``: un punto cuelga de una
    unidad, un subpunto de un punto y una unidad de un bloque. Sigue siendo
    texto libre: el combobox de la tarjeta lo puede cambiar.
    """
    tipo = _texto_limpio(tipo_hijo).lower()
    if tipo == "estructura":
        return "estructura"
    if tipo == "punto":
        return "unidad"
    if tipo == "subpunto":
        return "punto"
    if tipo in ("unidad", "bolilla", "eje", "núcleo", "nucleo", "taller", "seminario"):
        return "bloque"
    return "unidad"


def insertar_padre(
    tarjetas: list[dict],
    tarjeta: dict,
    nivel: int,
    ident: int,
    categoria: str | None = None,
) -> dict | None:
    """Crea un nodo por encima de ``tarjeta``, en el nivel de ancestro elegido.

    Nivel 1 mete el nodo entre la tarjeta y su padre. Nivel 2 ocupa el lugar
    del abuelo: el padre actual pasa a colgar del nodo nuevo. En general, el
    nivel ``n`` inserta el nodo encima del ancestro ``n-1`` y los ancestros por
    encima se conservan. Devuelve la tarjeta nueva, o None si el nivel no
    existe. La tarjeta nueva queda en la lista justo antes del ancestro que
    envuelve, para no alterar el orden de los hermanos.
    """
    if nivel < 1:
        return None
    cadena = ancestros_tarjeta(tarjetas, tarjeta.get("ident"))
    if nivel > len(cadena) + 1:
        return None
    por_ident = {_ident(actual): actual for actual in tarjetas}
    if nivel == 1:
        objetivo = tarjeta
    else:
        objetivo = por_ident.get(cadena[nivel - 2])
        if objetivo is None:
            return None
    if categoria is None:
        categoria = tipo_padre_sugerido(tipo_efectivo(objetivo))
    padre_objetivo = objetivo.get("padre")
    es_estructura = (
        tarjeta.get("tipo") == "estructura"
        or objetivo.get("tipo") == "estructura"
    )
    if es_estructura:
        nuevo = nueva_tarjeta(
            "estructura",
            ident,
            "",
            "",
            padre=padre_objetivo,
            categoria_estructura=_texto_limpio(
                objetivo.get("categoria_estructura")
            ),
        )
    else:
        nuevo = nueva_tarjeta("nodo", ident, "", categoria, padre=padre_objetivo)
    if padre_objetivo is None:
        nuevo.pop("padre", None)
    objetivo["padre"] = ident
    indice = next(
        (pos for pos, actual in enumerate(tarjetas) if actual is objetivo),
        len(tarjetas),
    )
    tarjetas.insert(indice, nuevo)
    return nuevo


def motivo_pertenece(
    tarjetas: list[dict], tarjeta: dict, destino: int | str
) -> str:
    """Por qué no se puede colgar la tarjeta del destino ("" = se puede)."""
    es_cita = tarjeta.get("tipo") == "cita"
    if destino == PADRE_GENERAL:
        return "" if es_cita else "la bibliografía general es solo para citas"
    if destino == PADRE_RAIZ:
        return ""
    destino_id = _padre_ident(destino)
    if destino_id is None:
        return "el destino elegido no es un nodo del documento"
    nodos = {_ident(actual) for actual in tarjetas if actual.get("tipo") != "cita"}
    if destino_id not in nodos:
        return "el destino elegido no es un nodo del documento"
    if not es_cita and destino_id in descendientes_tarjetas(
        tarjetas, tarjeta.get("ident")
    ):
        return "el destino está dentro de su propio subárbol: sería un ciclo"
    return ""


def mover_a_rama(tarjetas: list[dict], tarjeta: dict, destino: int | str) -> str:
    """Cuelga la tarjeta (con su subárbol) de otra rama. "" si se movió.

    Es la acción del desplegable «Pertenece a»: no toca el texto ni el orden de
    la lista, solo el ``padre``. Un destino dentro del propio subárbol se
    rechaza y la tarjeta queda como estaba.
    """
    motivo = motivo_pertenece(tarjetas, tarjeta, destino)
    if motivo:
        return motivo
    padre_id = _padre_ident(destino)
    tarjeta["padre"] = destino if padre_id is None else padre_id
    return ""


def orden_visible(tarjetas: list[dict], arbol: dict | None = None) -> list[dict]:
    """Tarjetas en el orden exacto de la lista, sin reordenar por árbol.

    La lista es el orden de inserción que la usuaria controla con ↑/↓. La
    profundidad del árbol solo decide la sangría; una cita asignada a una
    unidad no se mueve visualmente de su lugar en la lista.
    """
    return list(tarjetas)


def rutas_nodos(tarjetas: list[dict]) -> list[tuple[int, str]]:
    """Opciones del desplegable «Pertenece a»: ``(ident, ruta legible)``.

    La ruta usa la inicial del tipo efectivo y el número entre sus hermanos,
    así ``B1 · U2 · P3 — Título del punto`` distingue niveles y posición sin
    depender de que los títulos sean únicos.
    """
    opciones: list[tuple[int, str]] = []

    def recorrer(nodos: list[dict], prefijo: str) -> None:
        for indice, nodo in enumerate(nodos, 1):
            tarjeta = nodo["tarjeta"]
            tipo = tipo_efectivo(tarjeta)
            letra = (tipo[:1].upper() if tipo else "N")
            ruta = f"{prefijo} · {letra}{indice}" if prefijo else f"{letra}{indice}"
            titulo = _texto_limpio(tarjeta.get("texto"))
            corto = titulo if len(titulo) <= 40 else f"{titulo[:39].rstrip()}…"
            etiqueta = f"{ruta} — {corto}" if corto else ruta
            opciones.append((_ident(tarjeta), etiqueta))
            recorrer(nodo.get("hijos") or [], ruta)

    recorrer(armar_arbol(tarjetas)["nodos"], "")
    return opciones


def opciones_pertenece(
    tarjetas: list[dict],
    tarjeta: dict | None = None,
    rutas: list[tuple[int, str]] | None = None,
) -> list[tuple[int | str, str]]:
    """Pares ``(valor de padre, etiqueta)`` del desplegable «Pertenece a».

    Sin ``tarjeta`` la lista sirve para una cita: raíz, bibliografía general y
    todos los nodos. Con ``tarjeta`` se arma para esa tarjeta: los nodos
    excluyen el propio nodo y sus descendientes (elegirlos sería un ciclo) y la
    bibliografía general solo aparece para las citas. ``rutas`` permite
    reutilizar la lista de nodos ya calculada en un redibujado.
    """
    es_cita = tarjeta is None or tarjeta.get("tipo") == "cita"
    opciones: list[tuple[int | str, str]] = [(PADRE_RAIZ, "raíz")]
    if es_cita:
        opciones.append((PADRE_GENERAL, "bibliografía general"))
    if rutas is None:
        rutas = rutas_nodos(tarjetas)
    excluidos: set[int] = set()
    if tarjeta is not None and not es_cita:
        excluidos = descendientes_tarjetas(tarjetas, tarjeta.get("ident"))
    opciones.extend(par for par in rutas if par[0] not in excluidos)
    return opciones


def etiqueta_pertenece(tarjeta: dict, opciones: list[tuple[int | str, str]]) -> str:
    """Texto que muestra el desplegable para el ``padre`` actual de la tarjeta."""
    valor = tarjeta.get("padre")
    ident = _padre_ident(valor)
    for candidato, etiqueta in opciones:
        if isinstance(candidato, int):
            if ident is not None and ident == candidato:
                return etiqueta
        elif str(valor) == str(candidato):
            return etiqueta
    if tarjeta.get("tipo") != "cita" and valor is None:
        # Un nodo sin padre está en la raíz: se muestra «raíz», no un hueco.
        for candidato, etiqueta in opciones:
            if candidato == PADRE_RAIZ:
                return etiqueta
    return ""


def ids_nodos(tarjetas: list[dict]) -> dict[int, str]:
    """Mapa ``ident → id estable`` de los nodos (``n1``, ``n2``…).

    El id se asigna una vez y viaja al JSON: es lo que las citas usan en
    ``pertenece_a``. No cambia aunque la tarjeta se mueva de rama. Los ids
    repetidos o vacíos se reemplazan por uno libre.
    """
    usados = {
        _texto_limpio(tarjeta.get("id"))
        for tarjeta in tarjetas
        if tarjeta.get("tipo") != "cita" and _texto_limpio(tarjeta.get("id"))
    }
    mapa: dict[int, str] = {}
    siguiente = 1
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") == "cita":
            continue
        ident = _ident(tarjeta)
        actual = _texto_limpio(tarjeta.get("id"))
        if not actual or actual in mapa.values():
            while f"n{siguiente}" in usados:
                siguiente += 1
            actual = f"n{siguiente}"
            usados.add(actual)
            siguiente += 1
            tarjeta["id"] = actual
        mapa[ident] = actual
    return mapa


def rutas_por_id(tarjetas: list[dict]) -> list[tuple[str, str]]:
    """Opciones del selector múltiple: ``(id del nodo, ruta legible)``."""
    mapa = ids_nodos(tarjetas)
    return [
        (mapa[ident], etiqueta)
        for ident, etiqueta in rutas_nodos(tarjetas)
        if ident in mapa
    ]


def referencias_cita(cita: dict) -> list[str]:
    """Ids de nodo que declara la cita en ``pertenece_a``."""
    return normalizar_pertenece_a(cita.get("pertenece_a"))


def alternar_pertenece(seleccion: list[str], id_nodo: str) -> list[str]:
    """Marca o desmarca un nodo conservando el orden de selección."""
    if id_nodo in seleccion:
        return [actual for actual in seleccion if actual != id_nodo]
    return [*seleccion, id_nodo]


def asignar_pertenece(
    tarjetas: list[dict], cita: dict, refs: list[str]
) -> list[str]:
    """Fija ``pertenece_a`` de una cita y su padre interno (primer nodo).

    La cita se guarda una vez, dentro de las citas del primer nodo referenciado
    (o en la bibliografía general si no queda ninguna referencia). Las
    referencias a ids inexistentes se conservan para que ``comparar`` las
    reporte.
    """
    mapa = ids_nodos(tarjetas)
    por_id = {valor: ident for ident, valor in mapa.items()}
    seleccion = normalizar_pertenece_a(refs)
    cita["pertenece_a"] = seleccion
    primero = next((ref for ref in seleccion if ref in por_id), None)
    cita["padre"] = por_id[primero] if primero else PADRE_GENERAL
    return seleccion


def resumen_etiquetas(etiquetas: dict[str, str], refs: list[str]) -> str:
    """Resumen corto de una selección: ``U1, U2`` o ``bibliografía general``."""
    if not refs:
        return "sin asignar"
    cortos: list[str] = []
    for ref in refs:
        etiqueta = etiquetas.get(ref)
        if etiqueta:
            cortos.append(etiqueta.split(" — ")[0].strip())
        else:
            cortos.append(ref)
    return ", ".join(cortos)


def _ruta_sin_titulo(etiqueta: str | None) -> str:
    """Ruta completa sin el « — Título» que agrega ``rutas_nodos``."""
    return (etiqueta or "").split(" — ")[0].strip()


def _tipo_visible(tarjeta: dict) -> str:
    if tarjeta.get("tipo") == "estructura":
        return _texto_limpio(tarjeta.get("categoria_estructura")) or "estructura"
    return _texto_limpio(tarjeta.get("categoria")) or _texto_limpio(
        tarjeta.get("tipo")
    )


def titulo_tarjeta_plantilla(
    orden: int,
    tarjeta: dict,
    ident: int,
    sin_ubicar: set[int],
    etiquetas_id: dict[str, str] | None = None,
    revisor: bool = False,
) -> str:
    """Texto del encabezado de una tarjeta (orden, tipo, ruta y avisos)."""
    tipo = tarjeta.get("tipo")
    titulo = f"{orden} · {tipo}"
    if tipo == "estructura":
        cat_est = _texto_limpio(tarjeta.get("categoria_estructura"))
        if cat_est:
            titulo += f" · {cat_est}"
    if revisor:
        ruta = ruta_de_tarjeta(tarjeta, etiquetas_id or {})
        if ruta:
            titulo += f" · {ruta}"
    tipo_libre = _texto_limpio(tarjeta.get("categoria"))
    if tipo in ("unidad", "nodo") and tipo_libre:
        titulo += f" · {tipo_libre}"
    if ident in sin_ubicar:
        titulo += "  ⚠ sin contenedor"
    if tipo == "cita":
        marcas = len(referencias_cita(tarjeta))
        if marcas > 1:
            titulo += f"  +{marcas - 1}"
    return titulo


def ruta_de_tarjeta(tarjeta: dict, etiquetas_id: dict[str, str]) -> str:
    """Ruta completa desde la raíz de una tarjeta de nodo o de cita."""
    if tarjeta.get("tipo") == "cita":
        rutas: list[str] = []
        for referencia in referencias_cita(tarjeta):
            ruta = _ruta_sin_titulo(etiquetas_id.get(referencia))
            if ruta and ruta not in rutas:
                rutas.append(ruta)
        return " ↔ ".join(rutas)
    return _ruta_sin_titulo(etiquetas_id.get(str(tarjeta.get("id") or "")))


def contexto_hallazgo(hallazgo: dict, tarjetas: list[dict]) -> str:
    """Rutas de todos los nodos implicados, separadas por « ↔ ».

    Para un hallazgo de un solo nodo devuelve su ruta completa; si cruza dos
    bloques, ``B1 · U1 ↔ B2 · U1``. Cuando el ítem no es un nodo (metadato,
    documento, referencia rota) se conserva el contexto del hallazgo.
    """
    rutas = {
        id_nodo: _ruta_sin_titulo(etiqueta)
        for id_nodo, etiqueta in rutas_por_id(tarjetas)
    }
    vistas: list[str] = []
    for item in hallazgo.get("items") or []:
        if not isinstance(item, dict):
            continue
        ruta = rutas.get(str(item.get("id") or ""))
        if ruta and ruta not in vistas:
            vistas.append(ruta)
    if vistas:
        return " ↔ ".join(vistas)
    return str(hallazgo.get("contexto") or "")


def posicion_entre_hermanos(tarjetas: list[dict], tarjeta: dict) -> int:
    """Posición 0-based de la tarjeta entre sus hermanos del mismo tipo."""
    valor_padre = tarjeta.get("padre")
    es_cita = tarjeta.get("tipo") == "cita"
    hermanos = [
        actual
        for actual in tarjetas
        if actual.get("padre") == valor_padre
        and (actual.get("tipo") == "cita") == es_cita
    ]
    for posicion, actual in enumerate(hermanos):
        if _ident(actual) == _ident(tarjeta):
            return posicion
    return len(hermanos)


def ruta_padre_de_tarjeta(tarjeta: dict, tarjetas: list[dict]) -> str:
    """Ruta completa del padre: ``B2 · U1``, «raíz» o bibliografía general."""
    valor_padre = tarjeta.get("padre")
    padre = _padre_ident(valor_padre)
    if padre is not None:
        mapa = {
            ident: id_estable
            for ident, id_estable in ids_nodos(tarjetas).items()
        }
        rutas = {
            id_estable: _ruta_sin_titulo(etiqueta)
            for id_estable, etiqueta in rutas_por_id(tarjetas)
        }
        return rutas.get(mapa.get(padre, ""), "")
    if valor_padre == PADRE_GENERAL:
        return "bibliografía general"
    if valor_padre == PADRE_RAIZ or valor_padre is None:
        return "raíz"
    return "padre inexistente"


def corregidas_por_desaparicion(
    anteriores: list[dict],
    nuevos: list[dict],
    antes: list[dict],
    actuales: list[dict],
) -> list[dict]:
    """Hallazgos que dejaron de aparecer y sus tarjetas para restaurar.

    ``antes`` es la foto de las tarjetas previa a la corrección. Cada tarjeta
    guarda su dict completo, su padre y su índice original. ``presente`` dice
    si la tarjeta sigue en la plantilla actual; las editadas se listan pero no
    necesitan restauración.
    """
    claves_nuevas = {clave_revision(hallazgo) for hallazgo in nuevos}
    por_ident_antes = {
        _ident(tarjeta): (indice, tarjeta)
        for indice, tarjeta in enumerate(antes)
    }
    por_ident_actual = {_ident(tarjeta): tarjeta for tarjeta in actuales}
    tarjetas_nuevas = [
        set(tarjetas_del_hallazgo(hallazgo, actuales)) for hallazgo in nuevos
    ]
    entradas: list[dict] = []
    for hallazgo in anteriores:
        clave = clave_revision(hallazgo)
        if clave in claves_nuevas:
            continue
        tarjetas: list[dict] = []
        idents_antes = set(tarjetas_del_hallazgo(hallazgo, antes))
        # Un hallazgo que cambió de mensaje/contexto pero sigue apuntando a
        # las mismas tarjetas y al mismo código no es una corrección: es el
        # mismo grupo que se está moviendo o editando.
        if any(
            nuevo.get("codigo") == hallazgo.get("codigo")
            and idents_antes & tarjetas_nuevas[indice]
            for indice, nuevo in enumerate(nuevos)
        ):
            continue
        for ident in tarjetas_del_hallazgo(hallazgo, antes):
            indice_tarjeta = por_ident_antes.get(ident)
            if indice_tarjeta is None:
                continue
            indice, tarjeta_antes = indice_tarjeta
            tarjeta_actual = por_ident_actual.get(ident)
            tarjetas.append(
                {
                    "ident": ident,
                    "indice": indice,
                    "padre": _padre_ident(tarjeta_antes.get("padre")),
                    "padre_valor": tarjeta_antes.get("padre"),
                    "padre_id": ids_nodos(antes).get(
                        _padre_ident(tarjeta_antes.get("padre"))
                    ),
                    "ruta_padre": ruta_padre_de_tarjeta(
                        tarjeta_antes, antes
                    ),
                    "posicion": posicion_entre_hermanos(
                        antes, tarjeta_antes
                    ),
                    "tarjeta": copy.deepcopy(tarjeta_antes),
                    "presente": tarjeta_actual is not None,
                    "actual": (
                        copy.deepcopy(tarjeta_actual)
                        if tarjeta_actual is not None
                        else None
                    ),
                }
            )
        entradas.append(
            {
                "clave": clave,
                "hallazgo": copy.deepcopy(hallazgo),
                "tarjetas": tarjetas,
            }
        )
    return entradas


def purgar_corregidas(corregidas: list[dict], hallazgos: list[dict]) -> list[dict]:
    """Quita de «Ya corregidas» lo que volvió a aparecer como pendiente."""
    claves = {clave_revision(hallazgo) for hallazgo in hallazgos}
    return [entrada for entrada in corregidas if entrada["clave"] not in claves]


def _indice_tarjeta(tarjetas: list[dict], ident: int) -> int | None:
    for indice, tarjeta in enumerate(tarjetas):
        if _ident(tarjeta) == ident:
            return indice
    return None


def _fin_subarbol(tarjetas: list[dict], ident: int) -> int:
    """Índice inmediatamente posterior a la tarjeta y todo lo que cuelga."""
    ids = descendientes_tarjetas(tarjetas, ident)
    indices = [
        indice
        for indice, tarjeta in enumerate(tarjetas)
        if _ident(tarjeta) in ids
    ]
    return max(indices) + 1 if indices else len(tarjetas)


def restaurar_corregidas(
    tarjetas: list[dict], entradas: list[dict]
) -> list[int]:
    """Reinserta las tarjetas ausentes bajo su padre exacto y su posición.

    El padre se identifica por el ident del snapshot, no por la ruta visible:
    dos unidades «U1» de bloques distintos siguen siendo padres distintos. Si
    el padre se restauró antes (orden ascendente por índice original), el hijo
    encuentra su lugar entre sus hermanos.
    """
    insertadas: list[int] = []
    for entrada in sorted(entradas, key=lambda item: item["indice"]):
        ident = entrada["ident"]
        if any(_ident(tarjeta) == ident for tarjeta in tarjetas):
            continue
        tarjeta = copy.deepcopy(entrada["tarjeta"])
        tarjeta["padre"] = entrada.get(
            "padre_valor", tarjeta.get("padre")
        )
        valor_padre = tarjeta.get("padre")
        es_cita = tarjeta.get("tipo") == "cita"
        hermanos = [
            actual
            for actual in tarjetas
            if actual.get("padre") == valor_padre
            and (actual.get("tipo") == "cita") == es_cita
        ]
        posicion = int(entrada.get("posicion", 0))
        indice: int | None = None
        if posicion < len(hermanos):
            indice = _indice_tarjeta(tarjetas, _ident(hermanos[posicion]))
        elif hermanos:
            ultimo = _ident(hermanos[-1])
            indice = (
                (_indice_tarjeta(tarjetas, ultimo) or 0) + 1
                if es_cita
                else _fin_subarbol(tarjetas, ultimo)
            )
        else:
            padre = _padre_ident(valor_padre)
            indice_padre = (
                _indice_tarjeta(tarjetas, padre)
                if padre is not None
                else None
            )
            if indice_padre is not None:
                indice = (
                    _fin_subarbol(tarjetas, padre)
                    if es_cita
                    else indice_padre + 1
                )
        if indice is None:
            indice = int(entrada.get("indice", len(tarjetas)))
        indice = max(0, min(indice, len(tarjetas)))
        tarjetas.insert(indice, tarjeta)
        insertadas.append(ident)
    ids_nodos(tarjetas)
    return insertadas


def resumen_pertenece(tarjetas: list[dict], cita: dict) -> str:
    """Resumen de la tarjeta de cita a partir de sus referencias actuales."""
    return resumen_etiquetas(dict(rutas_por_id(tarjetas)), referencias_cita(cita))


def migrar_pertenece(tarjetas: list[dict]) -> dict[int, str]:
    """Completa ``pertenece_a`` de las citas según su ``padre`` y lo sincroniza.

    Compatibilidad: una cita vieja solo tiene ``padre`` (un ident o
    ``PADRE_GENERAL``); se traduce al id estable del nodo. Las citas sin
    ``padre`` quedan pendientes: su nodo se conoce al armar el árbol, y de eso
    se ocupa ``completar_pertenece``.
    """
    ids = ids_nodos(tarjetas)
    por_id = {valor: ident for ident, valor in ids.items()}
    for tarjeta in tarjetas:
        if tarjeta.get("tipo") != "cita":
            continue
        if "pertenece_a" not in tarjeta:
            padre_id = _padre_ident(tarjeta.get("padre"))
            if padre_id is not None and padre_id in ids:
                tarjeta["pertenece_a"] = [ids[padre_id]]
            elif tarjeta.get("padre") in (PADRE_GENERAL, PADRE_RAIZ):
                tarjeta["pertenece_a"] = []
            else:
                continue
        refs = normalizar_pertenece_a(tarjeta.get("pertenece_a"))
        tarjeta["pertenece_a"] = refs
        primero = next((ref for ref in refs if ref in por_id), None)
        if primero is not None:
            tarjeta["padre"] = por_id[primero]
        elif not refs:
            tarjeta["padre"] = PADRE_GENERAL
        # Con referencias pero sin ningún id existente se conserva el padre
        # actual: la cita no se pierde y comparar reporta la referencia.
    return ids


def completar_pertenece(arbol: dict) -> None:
    """Completa ``pertenece_a`` solo si la cita ya tiene un padre explícito.

    Una cita sin pertenencia explícita está en ``citas_generales`` y queda con
    ``pertenece_a: []``; nunca se le inventa un nodo por cercanía.
    """

    def completar(citas: list[dict], id_nodo: str, padre: int | str) -> None:
        for cita in citas:
            if "pertenece_a" in cita:
                continue
            cita["pertenece_a"] = [id_nodo] if id_nodo else []
            cita["padre"] = padre

    pila = list(arbol.get("nodos") or [])
    while pila:
        nodo = pila.pop()
        tarjeta = nodo.get("tarjeta") or {}
        completar(
            nodo.get("citas") or [],
            _texto_limpio(tarjeta.get("id")),
            _ident(nodo),
        )
        pila.extend(nodo.get("hijos") or [])
    for cita in [*(arbol.get("citas_raiz") or []), *(arbol.get("citas_generales") or [])]:
        completar([cita], "", PADRE_GENERAL)


def _tipo_libre(tarjeta: dict, profundidad: int) -> str:
    """Tipo explícito de la tarjeta o, si falta, el que corresponde al nivel.

    El esquema exige ``tipo`` no vacío, pero en la UI se puede dejar en blanco
    mientras se escribe: al guardar se completa con el nivel.
    """
    explicito = _texto_limpio(tarjeta.get("categoria")).lower()
    if explicito:
        return explicito
    # La clase de la tarjeta manda sobre la profundidad: un punto creado con P
    # es un punto aunque cuelgue de un bloque (profundidad 2).
    clase = str(tarjeta.get("tipo") or "").lower()
    if clase in ("unidad", "punto", "subpunto"):
        return clase
    if 0 <= profundidad < len(TIPO_POR_PROFUNDIDAD):
        return TIPO_POR_PROFUNDIDAD[profundidad]
    return TIPO_POR_PROFUNDIDAD[-1]


def validar_tarjetas(tarjetas: list[dict]) -> list[str]:
    """Errores que impiden guardar. ``verdad.validar`` corre después, encima.

    El tipo es libre: no se valida contra ninguna lista. Solo se exige texto y
    que un nodo que necesita contenedor lo tenga.
    """
    if not tarjetas:
        return ["la plantilla está vacía: empezá con «+ Unidad» o «+ N»"]
    errores: list[str] = []
    arbol = armar_arbol(tarjetas)
    if not arbol["nodos"]:
        errores.append("no hay ningún nodo raíz: empezá con «+ Unidad» o «+ N»")
    ubicados: set[int] = set()
    pila = list(arbol["nodos"])
    while pila:
        nodo = pila.pop()
        ubicados.add(_ident(nodo))
        pila.extend(nodo.get("hijos") or [])
    for tarjeta in tarjetas:
        tipo = tarjeta.get("tipo")
        ident = tarjeta.get("ident")
        if tipo not in TIPOS_TARJETA:
            errores.append(f"tarjeta {ident}: tipo de tarjeta desconocido «{tipo}»")
            continue
        if not _texto_limpio(tarjeta.get("texto")):
            errores.append(f"tarjeta {ident} ({tipo}): sin texto")
        if tipo == "cita" and _texto_limpio(tarjeta.get("categoria")) not in CATEGORIAS_CITA:
            errores.append(f"tarjeta {ident}: categoría de cita desconocida")
        if tipo == "cita":
            padre_id = _padre_ident(tarjeta.get("padre"))
            if padre_id is not None and padre_id not in ubicados:
                errores.append(
                    f"tarjeta {ident}: la cita pertenece a un nodo que no está "
                    "en el árbol; elegí otro en «Pertenece a»"
                )
    for tarjeta in arbol["sin_ubicar"]:
        padre = "unidad" if tarjeta.get("tipo") == "punto" else "punto"
        if tarjeta.get("tipo") == "nodo":
            padre = "nodo contenedor"
        errores.append(
            f"tarjeta {tarjeta.get('ident')} ({tarjeta.get('tipo')}): "
            f"no tiene {padre} que la contenga"
        )
    return errores


def _nota_limpia(tarjeta: dict) -> str:
    """Nota opcional de la tarjeta, sin espacios sobrantes; vacía si no hay."""
    return _texto_limpio(tarjeta.get("nota"))


def resumen_nota(nota: object, maximo: int = 46) -> str:
    """Resumen de una línea para el botón/control de nota de la tarjeta."""
    limpio = " ".join(str(nota or "").split())
    if len(limpio) <= maximo:
        return limpio
    return limpio[: maximo - 1].rstrip() + "…"


def _cita_json(tarjeta: dict) -> dict:
    cita = {
        "texto": _texto_limpio(tarjeta.get("texto")),
        "categoria": _CATEGORIA_VERDAD.get(
            _texto_limpio(tarjeta.get("categoria")), "obligatoria"
        ),
        "paginas": "",
        "pertenece_a": referencias_cita(tarjeta),
    }
    nota = _nota_limpia(tarjeta)
    if nota:
        cita["nota"] = nota
    return cita


def _nodo_json(nodo: dict, profundidad: int) -> dict:
    """Nodo del esquema v2: id estable, tipo libre, título, citas y hijos."""
    tarjeta = nodo.get("tarjeta") or {}
    datos = {
        "id": _texto_limpio(tarjeta.get("id")),
        "tipo": _tipo_libre(tarjeta, profundidad),
        "titulo": _texto_limpio(tarjeta.get("texto")),
        "citas": [_cita_json(cita) for cita in nodo.get("citas") or []],
        "hijos": [
            _nodo_json(hijo, profundidad + 1) for hijo in nodo.get("hijos") or []
        ],
    }
    nota = _nota_limpia(tarjeta)
    if nota:
        datos["nota"] = nota
    categoria_estructura = _texto_limpio(tarjeta.get("categoria_estructura"))
    if categoria_estructura:
        datos["categoria_estructura"] = categoria_estructura
    return datos


def _categoria_estructura_de(tarjeta: dict) -> str:
    categoria = _texto_limpio(tarjeta.get("categoria_estructura"))
    if not categoria and tarjeta.get("tipo") == "estructura":
        categoria = _texto_limpio(tarjeta.get("categoria"))
    return categoria


def _exporta_estructura(tarjeta: dict) -> bool:
    if tarjeta.get("solo_anti"):
        return False
    if tarjeta.get("tipo") == "cita":
        return False
    if tarjeta.get("tipo") == "estructura":
        return True
    return bool(_categoria_estructura_de(tarjeta))


_BASE_NIVEL_ESTRUCTURAL = {
    "titulo": "titulo_principal",
    "subtitulo": "subtitulo",
    "encabezado": "encabezado",
    "pie de pagina": "pie_pagina",
    "seccion": "seccion",
    "subseccion": "subseccion",
    "apartado": "apartado",
    "subapartado": "subapartado",
    "epigrafe": "epigrafe",
    "subepigrafe": "subepigrafe",
    "inciso": "inciso",
    "subinciso": "subinciso",
    "parrafo": "parrafo",
    "subparrafo": "subparrafo",
}


def _nivel_de_categoria_estructural(categoria: str) -> str:
    if not categoria:
        return ""
    canonico = normalizar_nivel_estructural(categoria)
    if canonico:
        return canonico
    return _BASE_NIVEL_ESTRUCTURAL.get(clave_categoria(categoria), "")


def _estructura_desde_tarjetas(tarjetas: list[dict]) -> list[dict]:
    """Deriva ``orden_corpus`` de las tarjetas estructurales/dobles."""
    exportables: dict[int, dict] = {}
    for tarjeta in tarjetas:
        if _exporta_estructura(tarjeta):
            exportables[_ident(tarjeta)] = tarjeta
    if not exportables:
        return []
    por_ident = {_ident(tarjeta): tarjeta for tarjeta in tarjetas}
    ids_por_ident = ids_nodos(tarjetas)

    def padre_estructural(tarjeta: dict) -> tuple[str | None, int]:
        actual = tarjeta.get("padre")
        vistos: set[int] = set()
        profundidad = 0
        while True:
            padre_id = _padre_ident(actual)
            if padre_id is None or padre_id in vistos:
                return None, profundidad
            vistos.add(padre_id)
            ancestro = por_ident.get(padre_id)
            if ancestro is None:
                return None, profundidad
            if padre_id in exportables:
                profundidad += 1
                return (
                    _texto_limpio(ancestro.get("id"))
                    or ids_por_ident.get(padre_id)
                    or f"t{padre_id}",
                    profundidad,
                )
            actual = ancestro.get("padre")

    salida: list[dict] = []
    for tarjeta in tarjetas:
        if not _exporta_estructura(tarjeta):
            continue
        cat_est = _categoria_estructura_de(tarjeta)
        tipo = tarjeta.get("tipo")
        cat_cont = _texto_limpio(tarjeta.get("categoria"))
        padre_id, profundidad = padre_estructural(tarjeta)
        item: dict = {
            "texto": _texto_limpio(tarjeta.get("texto")),
            "pertenencia": cat_cont if tipo != "estructura" else cat_est,
            "pagina": _pagina_corpus(tarjeta.get("pagina")),
        }
        nivel = _nivel_de_categoria_estructural(cat_est)
        if nivel:
            item["nivel"] = nivel
        if cat_est:
            item["categoria_estructura"] = cat_est
        if cat_cont and tipo != "estructura":
            item["categoria_contenido"] = cat_cont
        tarjeta_id = (
            _texto_limpio(tarjeta.get("id"))
            or ids_por_ident.get(_ident(tarjeta))
            or f"t{_ident(tarjeta)}"
        )
        item["tarjeta_id"] = tarjeta_id
        item["profundidad"] = profundidad
        if padre_id:
            item["padre_id"] = padre_id
        if tarjeta.get("anti"):
            item["anti"] = True
            anti_tipo = _texto_limpio(tarjeta.get("anti_tipo"))
            if anti_tipo:
                item["anti_tipo"] = anti_tipo
        if tarjeta.get("nota"):
            item["nota"] = _texto_limpio(tarjeta.get("nota"))
        salida.append(item)
    return salida


def _anti_desde_tarjetas(tarjetas: list[dict]) -> list[dict]:
    salida: list[dict] = []
    for tarjeta in tarjetas:
        if not (tarjeta.get("anti") or tarjeta.get("solo_anti")):
            continue
        texto = _texto_limpio(tarjeta.get("texto"))
        if not texto:
            continue
        tipo = _texto_limpio(tarjeta.get("anti_tipo"))
        if not tipo:
            if tarjeta.get("tipo") == "cita":
                tipo = "cita"
            elif tarjeta.get("tipo") != "estructura":
                tipo = _texto_limpio(tarjeta.get("categoria")) or "otro"
            else:
                tipo = "otro"
        item: dict = {"tipo": tipo, "texto": texto}
        nota = _nota_limpia(tarjeta)
        if nota:
            item["nota"] = nota
        salida.append(item)
    return salida


def _tarjetas_contenido_para_arbol(tarjetas: list[dict]) -> list[dict]:
    """Copia las tarjetas de contenido remapeando padres que cuelgan de estructura."""
    if not any(
        tarjeta.get("tipo") == "estructura" or tarjeta.get("solo_anti")
        for tarjeta in tarjetas
    ):
        return tarjetas
    por_ident = {_ident(tarjeta): tarjeta for tarjeta in tarjetas}

    def es_contenido(tarjeta: dict | None) -> bool:
        return bool(
            tarjeta
            and not tarjeta.get("solo_anti")
            and tarjeta.get("tipo") in ("unidad", "punto", "subpunto", "nodo", "cita")
        )

    def padre_contenido(tarjeta: dict) -> object:
        actual = tarjeta.get("padre")
        if actual is None:
            return None
        if actual in (PADRE_RAIZ, PADRE_GENERAL):
            return actual
        vistos: set[int] = set()
        while True:
            pid = _padre_ident(actual)
            if pid is None:
                return actual
            if pid in vistos:
                return PADRE_RAIZ
            vistos.add(pid)
            ancestro = por_ident.get(pid)
            if ancestro is None:
                return PADRE_RAIZ if tarjeta.get("tipo") != "cita" else PADRE_GENERAL
            if es_contenido(ancestro):
                return pid
            actual = ancestro.get("padre")

    copias: list[dict] = []
    for tarjeta in tarjetas:
        if not es_contenido(tarjeta):
            continue
        copia = copy.deepcopy(tarjeta)
        padre = padre_contenido(tarjeta)
        if padre is None:
            copia.pop("padre", None)
        else:
            copia["padre"] = padre
        copias.append(copia)
    return copias


def construir_verdad(
    tarjetas: list[dict],
    *,
    metadatos: dict | None = None,
    formato: str | dict | None = None,
    documento: str = "",
    proyecto: str = "",
    base: dict | None = None,
    observaciones: str = "",
    orden_corpus: list[str] | None = None,
    anti_ejemplos: list[dict] | None = None,
    notas: list[dict] | None = None,
    tarjetas_ui: list[dict] | None = None,
) -> dict:
    """Plantilla en el esquema v2 de ``engine/fenix_engine/verdad.py``.

    Desde la UI unificada las tarjetas son la fuente única: las de contenido
    alimentan ``nodos``/``citas``, las estructurales (y la categoría
    estructural doble de las de contenido) derivan ``orden_corpus``, las
    marcadas anti derivan ``anti_ejemplos`` y las notas van a ``notas``. Se
    mantienen los parámetros viejos para compatibilidad con pruebas y
    plantillas previas.
    """
    migrar_pertenece(tarjetas)
    ids_nodos(tarjetas)
    contenido = _tarjetas_contenido_para_arbol(tarjetas)
    if contenido is not tarjetas:
        migrar_pertenece(contenido)
    arbol = armar_arbol(contenido)
    completar_pertenece(arbol)
    verdad: dict = dict(base) if isinstance(base, dict) else {}
    verdad.pop("unidades", None)
    verdad["esquema"] = 2
    verdad["plantilla_version"] = PLANTILLA_VERSION
    verdad["documento"] = documento
    verdad["proyecto"] = proyecto
    verdad["metadatos"] = {
        clave: _texto_limpio((metadatos or {}).get(clave))
        for clave, _etiqueta in CAMPOS_METADATOS
    }
    if isinstance(formato, dict):
        formato = formato.get("unidad")
    verdad["formato"] = _texto_limpio(formato) or "unidad"
    verdad["observaciones"] = _texto_limpio(observaciones)
    estructura = _estructura_desde_tarjetas(tarjetas)
    if estructura:
        verdad["orden_corpus"] = normalizar_orden_corpus(estructura)
    else:
        verdad["orden_corpus"] = normalizar_orden_corpus(
            orden_corpus if orden_corpus is not None else verdad.get("orden_corpus")
        )
    anti_base = normalizar_anti_ejemplos(
        anti_ejemplos if anti_ejemplos is not None else verdad.get("anti_ejemplos")
    )
    anti_tarjetas = _anti_desde_tarjetas(tarjetas)
    vistos_anti = {(item["tipo"], item["texto"]) for item in anti_base}
    for item in anti_tarjetas:
        clave_anti = (item["tipo"], item["texto"])
        if clave_anti in vistos_anti:
            continue
        vistos_anti.add(clave_anti)
        anti_base.append(item)
    verdad["anti_ejemplos"] = normalizar_anti_ejemplos(anti_base)
    verdad["notas"] = normalizar_notas(
        notas if notas is not None else verdad.get("notas")
    )
    if tarjetas_ui is not None:
        verdad["tarjetas_ui"] = copy.deepcopy(tarjetas_ui)
    verdad["nodos"] = [_nodo_json(nodo, 0) for nodo in arbol["nodos"]]
    verdad["citas_generales"] = [
        _cita_json(cita)
        for cita in [*arbol["citas_raiz"], *arbol["citas_generales"]]
    ]
    verdad.setdefault(
        "provenance", {"fecha": "", "autor": "", "nota": ""}
    )
    verdad["esperado"] = aplanar_arbol(arbol)
    return verdad

def _nodos_desde_v1(datos: dict) -> list[dict]:
    """Convierte en memoria una plantilla v1 a ``nodos`` (por si llega cruda)."""

    def convertir_sub(sub: dict) -> dict:
        sub = sub if isinstance(sub, dict) else {}
        return {
            "tipo": "subpunto",
            "titulo": _texto_limpio(sub.get("titulo")),
            "citas": [cita for cita in sub.get("citas") or [] if isinstance(cita, dict)],
            "hijos": [
                convertir_sub(hijo) for hijo in sub.get("subpuntos") or []
            ],
        }

    def convertir_punto(punto: dict) -> dict:
        punto = punto if isinstance(punto, dict) else {}
        return {
            "tipo": "punto",
            "titulo": _texto_limpio(punto.get("titulo")),
            "citas": [
                cita for cita in punto.get("citas") or [] if isinstance(cita, dict)
            ],
            "hijos": [
                convertir_sub(sub) for sub in punto.get("subpuntos") or []
            ],
        }

    nodos: list[dict] = []
    for unidad in datos.get("unidades") or []:
        if not isinstance(unidad, dict):
            continue
        nodos.append(
            {
                "tipo": _texto_limpio(unidad.get("tipo")) or "unidad",
                "titulo": _texto_limpio(unidad.get("titulo")),
                "citas": [
                    cita for cita in unidad.get("citas") or [] if isinstance(cita, dict)
                ],
                "hijos": [
                    convertir_punto(punto) for punto in unidad.get("puntos") or []
                ],
            }
        )
    return nodos


def fuente_plantilla(plantilla: Path, borrador: Path) -> Path | None:
    """Qué archivo cargar: el borrador si es más nuevo que la plantilla.

    Un borrador que sobrevive a la plantilla es trabajo sin guardar (cierre
    abrupto); perderlo sería perder lo último que escribió la usuaria.
    """
    if plantilla.is_file():
        if borrador.is_file() and borrador.stat().st_mtime > plantilla.stat().st_mtime:
            return borrador
        return plantilla
    return borrador if borrador.is_file() else None


def tarjetas_desde_verdad(
    verdad: dict | None,
) -> tuple[list[dict], dict, dict]:
    """Inversa de ``construir_verdad``: devuelve tarjetas, metadatos y formato.

    Lee ``nodos`` (v2) o convierte al vuelo ``unidades`` (v1). El tipo de cada
    nodo se guarda en la tarjeta como ``categoria``; las tarjetas de tipos
    desconocidos usan la clase ``nodo`` y conservan el texto libre.
    """
    datos = verdad if isinstance(verdad, dict) else {}
    metadatos = {
        clave: _texto_limpio((datos.get("metadatos") or {}).get(clave))
        for clave, _etiqueta in CAMPOS_METADATOS
    }
    formato_dato = datos.get("formato")
    if isinstance(formato_dato, dict):
        formato_dato = formato_dato.get("unidad")
    formato = {
        "unidad": _UNIDAD_UI.get(_texto_limpio(formato_dato), FORMATOS_UNIDAD[0])
    }

    def categoria_de(cita: dict) -> str:
        return _CATEGORIA_UI.get(
            _texto_limpio(cita.get("categoria")), CATEGORIAS_CITA[0]
        )

    tarjetas: list[dict] = []

    def agregar(
        tipo: str,
        texto: object,
        categoria: str = "",
        padre: int | str | None = None,
        *,
        id_nodo: str = "",
        pertenece: list[str] | None = None,
        nota: object = "",
        categoria_estructura: object = "",
    ) -> dict:
        tarjeta = nueva_tarjeta(
            tipo,
            len(tarjetas) + 1,
            _texto_limpio(texto),
            _texto_limpio(categoria),
            padre,
            categoria_estructura=_texto_limpio(categoria_estructura),
        )
        if id_nodo:
            tarjeta["id"] = id_nodo
        if pertenece is not None:
            tarjeta["pertenece_a"] = list(pertenece)
        nota_limpia = _texto_limpio(nota)
        if nota_limpia:
            tarjeta["nota"] = nota_limpia
        tarjetas.append(tarjeta)
        return tarjeta

    def referencias(cita: dict) -> list[str] | None:
        """``pertenece_a`` del JSON; None si la cita vieja no lo declara."""
        if "pertenece_a" not in cita:
            return None
        return normalizar_pertenece_a(cita.get("pertenece_a"))

    def recorrer(nodos: list, padre: int | None) -> None:
        for nodo in nodos:
            if not isinstance(nodo, dict):
                continue
            tipo_libre = _texto_limpio(nodo.get("tipo"))
            clase = tipo_libre if tipo_libre in ("unidad", "punto", "subpunto") else "nodo"
            tarjeta = agregar(
                clase,
                nodo.get("titulo") or nodo.get("texto"),
                tipo_libre,
                padre,
                id_nodo=_texto_limpio(nodo.get("id")),
                nota=nodo.get("nota"),
                categoria_estructura=nodo.get("categoria_estructura"),
            )
            for cita in nodo.get("citas") or []:
                if isinstance(cita, dict):
                    agregar(
                        "cita",
                        cita.get("texto"),
                        categoria_de(cita),
                        tarjeta["ident"],
                        pertenece=referencias(cita),
                        nota=cita.get("nota"),
                    )
            recorrer(nodo.get("hijos") or [], tarjeta["ident"])

    nodos = datos.get("nodos")
    if not isinstance(nodos, list):
        nodos = _nodos_desde_v1(datos)
    recorrer(nodos, None)
    for cita in datos.get("citas_generales") or []:
        if isinstance(cita, dict):
            agregar(
                "cita",
                cita.get("texto"),
                categoria_de(cita),
                PADRE_GENERAL,
                pertenece=referencias(cita),
                nota=cita.get("nota"),
            )
    if tarjetas or nodos:
        migrar_pertenece(tarjetas)
        return tarjetas, metadatos, formato

    # Plantilla sin árbol (solo ``esperado``): se reconstruye por ruta.
    for item in datos.get("esperado") or []:
        if not isinstance(item, dict):
            continue
        tipo = item.get("tipo")
        if tipo not in TIPOS_TARJETA:
            continue
        agregar(tipo, item.get("texto"), item.get("categoria") or "")
    migrar_pertenece(tarjetas)
    return tarjetas, metadatos, formato


def unificar_tarjetas_ui(
    datos: dict, tarjetas_base: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Reconstruye la lista única de tarjetas y notas desde verdad v2/v3.

    Si la plantilla ya trae ``tarjetas_ui`` se usa tal cual. Si es una
    plantilla anterior, se migra en memoria: contenido + ``orden_corpus`` +
    ``anti_ejemplos`` + notas inline/observaciones, sin modificar el archivo.
    """
    datos = datos if isinstance(datos, dict) else {}
    notas_directas = normalizar_notas(datos.get("notas"))
    if isinstance(datos.get("tarjetas_ui"), list) and datos["tarjetas_ui"]:
        tarjetas: list[dict] = []
        for posicion, bruto in enumerate(datos["tarjetas_ui"], 1):
            if not isinstance(bruto, dict):
                continue
            tarjeta = copy.deepcopy(bruto)
            ident = tarjeta.get("ident")
            if isinstance(ident, bool) or not isinstance(ident, int):
                tarjeta["ident"] = posicion
                ident = posicion
            if not _texto_limpio(tarjeta.get("tipo")):
                tarjeta["tipo"] = "nodo"
            if not isinstance(tarjeta.get("texto"), str):
                tarjeta["texto"] = str(tarjeta.get("texto") or "")
            if not isinstance(tarjeta.get("categoria"), str):
                tarjeta["categoria"] = str(tarjeta.get("categoria") or "")
            tarjetas.append(tarjeta)
        return tarjetas, notas_directas

    tarjetas = copy.deepcopy(tarjetas_base)
    notas = list(notas_directas)
    next_ident = max((_ident(t) for t in tarjetas), default=0) + 1
    contador_nota = len(notas)

    def agregar_nota(texto: object, referencia: dict | None = None) -> None:
        nonlocal contador_nota
        limpio = _texto_limpio(texto)
        if not limpio:
            return
        contador_nota += 1
        nota = {
            "id": f"nota-{contador_nota}",
            "que_vi": limpio,
        }
        if isinstance(referencia, dict) and referencia:
            nota["referencia"] = {
                clave: valor
                for clave, valor in referencia.items()
                if valor not in ("", None)
            }
        notas.append(nota)

    # Notas inline viejas de las tarjetas de contenido.
    for tarjeta in tarjetas:
        nota_vieja = _texto_limpio(tarjeta.get("nota"))
        if nota_vieja:
            referencia = {
                "tarjeta_id": _texto_limpio(tarjeta.get("id"))
                or f"t{_ident(tarjeta)}",
                "texto": _texto_limpio(tarjeta.get("texto"))[:120],
            }
            agregar_nota(nota_vieja, referencia)
            tarjeta.pop("nota", None)

    # orden_corpus: engancharlo a la tarjeta de contenido si coincide, si no
    # crear una tarjeta estructural; también migrar su nota vieja.
    for bruto in datos.get("orden_corpus") or []:
        normalizado = normalizar_orden_corpus([bruto])
        if not normalizado:
            continue
        entrada = normalizado[0]
        texto = entrada["texto"]
        cat_est = _texto_limpio(entrada.get("categoria_estructura"))
        if not cat_est:
            cat_est = etiqueta_nivel_estructural(entrada.get("nivel"))
        if not cat_est:
            cat_est = _texto_limpio(entrada.get("pertenencia"))
        tarjeta_id = _texto_limpio(entrada.get("tarjeta_id"))
        objetivo = None
        if tarjeta_id:
            objetivo = next(
                (
                    t
                    for t in tarjetas
                    if _texto_limpio(t.get("id")) == tarjeta_id
                ),
                None,
            )
        if objetivo is None:
            clave_texto = normalizar_verdad(texto)
            objetivo = next(
                (
                    t
                    for t in tarjetas
                    if t.get("tipo") != "estructura"
                    and normalizar_verdad(t.get("texto")) == clave_texto
                    and not _texto_limpio(t.get("categoria_estructura"))
                ),
                None,
            )
        if entrada.get("nota"):
            agregar_nota(
                entrada["nota"],
                {
                    "tarjeta_id": tarjeta_id
                    or (
                        _texto_limpio(objetivo.get("id"))
                        if objetivo is not None
                        else ""
                    ),
                    "texto": texto[:120],
                    "pagina": entrada.get("pagina"),
                },
            )
        if objetivo is not None:
            if cat_est:
                objetivo["categoria_estructura"] = cat_est
            if entrada.get("pagina") not in ("", None):
                objetivo["pagina"] = entrada["pagina"]
            if entrada.get("anti"):
                objetivo["anti"] = True
                objetivo["anti_tipo"] = (
                    _texto_limpio(entrada.get("anti_tipo"))
                    or _texto_limpio(objetivo.get("categoria"))
                    or "otro"
                )
            continue
        tarjeta = nueva_tarjeta(
            "estructura",
            next_ident,
            texto,
            "",
            categoria_estructura=cat_est,
            pagina=entrada.get("pagina", ""),
            anti=bool(entrada.get("anti")),
            anti_tipo=_texto_limpio(entrada.get("anti_tipo")),
        )
        if tarjeta_id:
            tarjeta["id"] = tarjeta_id
        if entrada.get("anti") and not _texto_limpio(tarjeta.get("anti_tipo")):
            tarjeta["anti_tipo"] = "otro"
        tarjetas.append(tarjeta)
        next_ident += 1

    # anti_ejemplos viejos: marcar la tarjeta con el mismo texto o crear una
    # tarjeta solo-anti (no se exporta a estructura/contenido).
    for anti in normalizar_anti_ejemplos(datos.get("anti_ejemplos")):
        texto = anti["texto"]
        if anti.get("nota"):
            agregar_nota(anti["nota"], {"texto": texto[:120]})
        clave_texto = normalizar_verdad(texto)
        objetivo = next(
            (
                t
                for t in tarjetas
                if t.get("tipo") != "cita"
                and normalizar_verdad(t.get("texto")) == clave_texto
            ),
            None,
        )
        if objetivo is not None:
            objetivo["anti"] = True
            if not _texto_limpio(objetivo.get("anti_tipo")):
                objetivo["anti_tipo"] = anti["tipo"]
            continue
        tarjeta = nueva_tarjeta(
            "estructura",
            next_ident,
            texto,
            "",
            anti=True,
            anti_tipo=anti["tipo"],
        )
        tarjeta["solo_anti"] = True
        tarjetas.append(tarjeta)
        next_ident += 1

    observaciones = _texto_limpio(datos.get("observaciones"))
    if observaciones:
        agregar_nota(observaciones, {"texto": _texto_limpio(datos.get("documento"))[:120]})
    return tarjetas, normalizar_notas(notas)


def filas_auditoria(difs: list[dict] | None) -> list[dict]:
    """Diferencias normalizadas para la UI. Sin diferencias, lista vacía."""
    filas: list[dict] = []
    for dif in difs or []:
        if not isinstance(dif, dict):
            continue
        pagina = dif.get("pagina")
        filas.append(
            {
                "tipo": _texto_limpio(dif.get("tipo")),
                "nivel": _texto_limpio(dif.get("nivel")),
                "contexto": _texto_limpio(dif.get("contexto")),
                "esperado": _texto_limpio(dif.get("esperado")),
                "obtenido": _texto_limpio(dif.get("obtenido")),
                "pagina": pagina if isinstance(pagina, int) and pagina > 0 else None,
                "detalle": _texto_limpio(dif.get("detalle")),
            }
        )
    return filas


def texto_diferencia(fila: dict) -> str:
    """Una línea legible por diferencia: tipo · nivel · contexto · esperado/obtenido."""
    partes = [
        fila.get("tipo") or "diferencia",
        fila.get("nivel") or "",
        fila.get("contexto") or "",
    ]
    if fila.get("esperado"):
        partes.append(f"esperado: {fila['esperado']}")
    if fila.get("obtenido"):
        partes.append(f"obtenido: {fila['obtenido']}")
    if fila.get("detalle"):
        partes.append(fila["detalle"])
    return " · ".join(parte for parte in partes if parte)


def texto_resumen_auditoria(resumen: dict | None) -> str:
    """Resumen legible de ``verdad.resumen`` (totales por nivel)."""
    if not isinstance(resumen, dict):
        return ""
    total = resumen.get("total")
    if total is None:
        total = resumen.get("diferencias")
    try:
        total = int(total or 0)
    except (TypeError, ValueError):
        total = 0
    if total <= 0:
        return "sin diferencias"
    por_nivel = resumen.get("por_nivel")
    por_nivel = por_nivel if isinstance(por_nivel, dict) else {}
    partes = [f"{total} diferencia{'s' if total != 1 else ''}"]
    orden = ("unidad", "punto", "subpunto", "cita", "metadato")
    claves = [clave for clave in orden if clave in por_nivel]
    claves += [clave for clave in por_nivel if clave not in orden]
    for nivel in claves:
        try:
            cantidad = int(por_nivel.get(nivel) or 0)
        except (TypeError, ValueError):
            cantidad = 0
        if cantidad:
            partes.append(f"{cantidad} {nivel}")
    return " · ".join(partes)


def pagina_item(item: dict) -> str:
    """Página de un ítem de hallazgo; los ítems de plantilla no tienen página."""
    pagina = item.get("pagina", -1)
    if isinstance(pagina, int) and pagina >= 0:
        return etiqueta_pagina(pagina + 1)
    return "sin página"


def etiqueta_pagina(pagina: object, total: int | None = None) -> str:
    """«pág. PDF N/M»: la página del visor, no el folio impreso."""
    try:
        numero = int(pagina)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if numero <= 0:
        return ""
    try:
        tope = int(total or 0)
    except (TypeError, ValueError):
        tope = 0
    if tope > 0:
        return f"pág. PDF {numero}/{tope}"
    return f"pág. PDF {numero}"


def comando_visor(ruta: Path) -> tuple[list[str], str]:
    """Visor para el original: el primero de :data:`VISORES_PDF` que exista.

    Devuelve ``(comando, aviso)``. El proceso se lanza con el archivo como
    argumento. Nunca se usa ``xdg-open``: su default puede ser un IDE y la
    usuaria necesita un lector real, con selección y copia.
    """
    if ruta.suffix.lower() == ".pdf":
        for programa in VISORES_PDF:
            if shutil.which(programa):
                return [programa, str(ruta)], ""
        return (
            [],
            "No hay visor de PDF disponible (atril, evince, xreader, zathura, "
            "xpdf, mupdf, okular, qpdfview).",
        )
    if ruta.suffix.lower() in (".docx", ".odt"):
        for programa in VISORES_DOCX:
            if shutil.which(programa):
                return [programa, str(ruta)], ""
    for programa in VISORES_OTROS:
        if shutil.which(programa):
            if programa == "soffice":
                return [programa, "--writer", str(ruta)], ""
            return [programa, str(ruta)], ""
    return ([], f"No hay aplicación para abrir {ruta.suffix}.")


def ventana_contenedora(salida: str) -> str | None:
    """Ventana que administra el WM: el padre de la ventana de Tk."""
    encontrada = re.search(
        r"Parent window id:\s*(0x[0-9a-fA-F]+)", salida or ""
    )
    return encontrada.group(1).lower() if encontrada else None


def geometria_ventanas(
    ancho: int, alto: int, minimo: int = 0
) -> tuple[str, str]:
    """Geometría ``wmctrl -e`` (gravedad,x,y,ancho,alto): 40 % / 60 %.

    ``minimo`` es el ancho mínimo de la consola: en pantallas chicas el 40 %
    no entra y la consola conserva su mínimo; el visor ocupa el resto, sin
    superponerse.
    """
    ancho = max(400, int(ancho or 0))
    alto = max(300, int(alto or 0))
    izquierda = max(int(minimo or 0), int(ancho * 0.4))
    izquierda = min(izquierda, ancho)
    return (
        f"0,0,0,{izquierda},{alto}",
        f"0,{izquierda},0,{ancho - izquierda},{alto}",
    )


def geometria_tk(geometria: str) -> str:
    """Convierte «g,x,y,ancho,alto» de wmctrl en «ANCHOxALTO+X+Y» de Tk."""
    partes = _texto_limpio(geometria).split(",")
    if len(partes) != 5:
        return ""
    _gravedad, x, y, ancho, alto = (parte.strip() for parte in partes)
    return f"{ancho}x{alto}+{x}+{y}"


def geometria_en_listado(salida: str, ventana: str) -> tuple[int, int, int, int] | None:
    """(x, y, ancho, alto) de una ventana en la salida de ``wmctrl -lG``."""
    buscada = _texto_limpio(ventana).lower()
    if not buscada:
        return None
    for linea in (salida or "").splitlines():
        partes = linea.split(None, 7)
        if len(partes) < 8 or partes[0].lower() != buscada:
            continue
        try:
            return (int(partes[2]), int(partes[3]), int(partes[4]), int(partes[5]))
        except ValueError:
            return None
    return None


def ventana_por_pid(salida: str, pid: int) -> str | None:
    """Id de ventana de ``wmctrl -lp`` para un PID."""
    for linea in (salida or "").splitlines():
        partes = linea.split(None, 4)
        if len(partes) < 5:
            continue
        try:
            if int(partes[2]) == int(pid):
                return partes[0]
        except ValueError:
            continue
    return None


def ventana_por_titulo(salida: str, texto: str) -> str | None:
    """Id de ventana de ``wmctrl -lp`` cuyo título contiene ``texto``."""
    aguja = _texto_limpio(texto).casefold()
    if not aguja:
        return None
    for linea in (salida or "").splitlines():
        partes = linea.split(None, 4)
        if len(partes) < 5:
            continue
        if aguja in partes[4].casefold():
            return partes[0]
    return None


# ------------------------------------------------------------------ interfaz
class Verificador(tk.Tk):
    def __init__(
        self,
        documento: Path | None = None,
        proyecto: str | None = None,
        carpeta: Path | None = None,
        empezar_en: str | None = None,
        parser_src: Path | None = None,
    ) -> None:
        super().__init__()
        self.title(TITULO)
        self.geometry(f"{ANCHO_CONSOLA}x{ALTO_CONSOLA}+0+0")
        self.minsize(420, 500)
        self.configure(bg=BG)

        self.carpeta = carpeta
        self.modo_lote = carpeta is not None
        if carpeta is not None:
            self.documentos = listar_documentos(carpeta)
        elif documento is not None:
            self.documentos = [documento]
        else:
            self.documentos = []
        self.indice_documento = 0
        self.documento = self.documentos[0] if self.documentos else None
        # Último documento realmente activo: distingue cambio de arranque.
        self._indice_activo: int | None = None
        self._documento_activo: Path | None = None
        self._proyecto_activo: str | None = None
        self.proyecto_override = proyecto
        self._parser_src = parser_src.expanduser() if parser_src else None
        self.proyecto = fenix_slug(proyecto or (documento.stem if documento else "proyecto"))
        self.pendientes = (
            [doc for doc in self.documentos if not self._ya_revisado(doc)]
            if self.modo_lote
            else []
        )
        self._inicio_forzado: int | None = None
        if empezar_en:
            indice_inicio = indice_documento(self.documentos, empezar_en)
            if indice_inicio is None:
                ruta_inicio = Path(empezar_en).expanduser()
                if ruta_inicio.is_file():
                    self.documentos.append(ruta_inicio)
                    if not self._ya_revisado(ruta_inicio):
                        self.pendientes.append(ruta_inicio)
                    indice_inicio = len(self.documentos) - 1
            if indice_inicio is None:
                self.destroy()
                raise SystemExit(
                    f"[error] --empezar-en no coincide con ningún documento: {empezar_en}"
                )
            self._inicio_forzado = indice_inicio
        self.cargando = False
        self.cargado = False
        self._avance_id: str | None = None
        self._generacion = 0
        self._aviso_reproceso: str | None = None
        self._cierre: ttk.Frame | None = None
        self._resumen_final: dict | None = None

        self.cola: queue.Queue[tuple[str, str]] = queue.Queue()
        self.proceso: subprocess.Popen | None = None
        self.filas_unidades: list[dict] = []
        self.filas_puntos: list[dict] = []
        self.filas_citas: list[dict] = []
        self.filas_encabezado: list[dict] = []
        self.estados_citas: dict[int, dict] = {}
        self._ocurrencias: dict[tuple[str, str | None], int] = {}
        self._por_id: dict[str, list[int]] = {}
        self._ids_referenciados: set[int] = set()
        self._codigos_validos: set[str] = set()
        self._ruta_nomenclaturas = (
            Path.home() / ".fenix-academico" / NOMBRE_ARCHIVO_NOMENCLATURAS
        )
        self.nomenclaturas: dict = {}
        self._registro_previo: dict[str, dict] = {}
        self._sync: dict[str, dict] = {}
        self._desaparecidos: list[dict] = []
        self._version_previa = ""
        self._claves_citas: list[str] = []
        self.activo: dict | None = None
        self.observaciones: tk.Text | None = None
        self._encabezado_abierto = True
        self._caja_encabezado: tk.Frame | None = None
        self._cabecera_encabezado: tk.Frame | None = None
        self._boton_encabezado: tk.Button | None = None
        self._secciones: list[tk.Frame] = []
        self._items_secciones: list[int] = []
        self._contenedor_actual: tk.Frame | None = None
        self._siguiente_y = 0

        self.coincidencias: list[tuple[str, str, int]] = []
        self.historial: HistorialMarcas | None = None
        self.indice_activo = -1
        self._consulta_actual = ""
        self._texto_panel = ""
        self._texto_busqueda = ""
        self._mapa_busqueda: list[int] = []
        self._saltos_busqueda: set[int] = set()
        self._separadores: list[tuple[int, int]] = []
        self._panel_codigo: tk.Toplevel | None = None
        self._codigo_texto: tk.Text | None = None
        self._codigo_lineas: tk.Text | None = None
        self._codigo_selector: ttk.Combobox | None = None
        self.var_codigo_busqueda = tk.StringVar(value="")
        self.var_codigo_contador = tk.StringVar(value="")
        self._codigo_coincidencias: list[tuple[str, str]] = []
        self._codigo_indice = -1
        self._codigo_modulo = "parse.py"
        self._lente_hallazgos: list[dict] = []
        self._lente_lista: tk.Listbox | None = None
        self.var_lente_resumen = tk.StringVar(value="")

        # Visor del original (pestaña derecha): página rasterizada del PDF
        # que produjo la ingesta, con caché en work/pages.
        self.visor_canvas: tk.Canvas | None = None
        self._visor_imagen: tk.PhotoImage | None = None
        self._visor_mostrada: tk.PhotoImage | None = None
        self._visor_total = 0
        self._visor_pagina = 0
        self._visor_pintada = 0
        self._visor_zoom = 1.0
        self._visor_ajuste = True
        self._visor_token = 0
        self._visor_en_curso: set[str] = set()
        self._visor_ancho_pintado = 0
        self._visor_candado = threading.Lock()
        self.var_visor_pagina = tk.StringVar(value="")
        self.var_visor_zoom = tk.StringVar(value="")

        self.var_unidades = tk.StringVar(value="")
        self.var_puntos = tk.StringVar(value="")
        self.var_citas = tk.StringVar(value="")
        self.var_metadatos = tk.StringVar(value="")
        self.var_encabezado_resumen = tk.StringVar(value="")
        self.var_revisado = tk.StringVar(value="")
        self.var_registro = tk.StringVar(value="")
        self.var_desaparecidos = tk.StringVar(value="")
        self.var_citas_sin_categoria = tk.StringVar(value="")
        self.var_guardado = tk.StringVar(value="")
        self.var_doc = tk.StringVar(value="")
        self.var_resumen = tk.StringVar(value="")
        self.var_estado = tk.StringVar(value="iniciando…")

        # Modos de la ventana: Plantilla (la llena la usuaria), Auditoría
        # (diferencias contra la plantilla) y Tarjetas (revisión legada).
        self.modo_actual = os.environ.get("FENIX_MODO") or "Tarjetas"
        if self.modo_actual not in MODOS:
            self.modo_actual = "Tarjetas"
        self.var_modo = tk.StringVar(value="")
        self.var_programa = tk.StringVar(value="")
        self._botones_modo: dict[str, tk.Button] = {}
        self._caja_modos: ttk.Frame | None = None
        self._geometria_guardada = ""
        self._marco_modo_plantilla: ttk.Frame | None = None
        self._panel_observaciones: tk.Toplevel | None = None
        self._lbl_panel_izquierdo: ttk.Label | None = None

        # Plantilla humana del documento.
        self._pl_tarjetas: list[dict] = []
        self._pl_ident = 0
        self._pl_activa: int | None = None
        self._pl_canvas: tk.Canvas | None = None
        self._pl_frames: dict[int, dict] = {}
        self._pl_items: list[int] = []
        self._pl_prof: dict[int, int] = {}
        self._pl_metadatos: dict[str, tk.Text] = {}
        self.var_pl_formato = tk.StringVar(value=FORMATOS_UNIDAD[0])
        self.var_pl_conteo = tk.StringVar(value="")
        self.var_pl_metadatos_titulo = tk.StringVar(value="")
        self.var_pl_observaciones_titulo = tk.StringVar(
            value=titulo_observaciones(False)
        )
        self.var_plantilla_estado = tk.StringVar(value="")
        self.var_pl_estado_visible = tk.StringVar(value="")
        self.var_pl_validar_texto = tk.StringVar(value="Validado por humano")
        self._pl_validacion: dict = validacion_vacia(origen_plantilla_entorno())
        self._pl_estado_visible_label: tk.Label | None = None
        self._pl_boton_validar: ttk.Button | None = None
        self._pl_listo = False
        self._pl_aviso: tk.Label | None = None
        self._pl_marco_metadatos: tk.Frame | None = None
        self._boton_metadatos: tk.Button | None = None
        # Observaciones globales de la plantilla (van a verdad.observaciones).
        self._pl_observaciones: tk.Text | None = None
        self._pl_marco_observaciones: tk.Frame | None = None
        self._pl_cabecera_observaciones: tk.Frame | None = None
        self._boton_observaciones: tk.Button | None = None
        self._pl_observaciones_abierto = False
        # Notas globales del documento: anotaciones humanas separadas del
        # contenido y de la estructura (nunca entran como features).
        self._pl_notas_entradas: list[dict] = []
        self._pl_notas_abierto = False
        self.var_pl_notas_titulo = tk.StringVar(
            value=titulo_notas(False, 0)
        )
        self._pl_cabecera_notas: tk.Frame | None = None
        self._pl_marco_notas: tk.Frame | None = None
        self._pl_notas_canvas: tk.Canvas | None = None
        self._pl_notas_interior: tk.Frame | None = None
        self._pl_notas_ventana: int | None = None
        self._pl_ventana_metadatos: tk.Toplevel | None = None
        self._pl_ventana_notas: tk.Toplevel | None = None
        self._pl_ventana_observaciones: tk.Toplevel | None = None
        # Formulario de formato del corpus (títulos/subtítulos ordenados) y
        # anti-ejemplos (lo que NO debe tomarse como unidad/punto/cita/etc.).
        self.var_pl_orden_corpus_titulo = tk.StringVar(
            value=titulo_orden_corpus(False, 0)
        )
        self.var_pl_anti_titulo = tk.StringVar(
            value=titulo_anti_ejemplos(False, 0)
        )
        self._pl_orden_corpus_abierto = False
        self._pl_anti_abierto = False
        # Modo enfoque: al abrir Formato/Anti se tapan las tarjetas y el panel
        # usa toda la ventana; al cerrar se restaura el layout y la geometría.
        self._pl_enfoque_activo = False
        self._pl_geometria_antes_enfoque = ""
        self._pl_caja_tarjetas: ttk.Frame | None = None
        self._pl_modo_tarjetas = "contenido"
        self._pl_marco_orden_corpus: tk.Frame | None = None
        self._pl_marco_anti: tk.Frame | None = None
        self._pl_orden_corpus_interior: tk.Frame | None = None
        self._pl_orden_corpus_canvas: tk.Canvas | None = None
        self._pl_orden_corpus_ventana: int | None = None
        self._pl_orden_corpus_entradas: list[dict] = []
        self._pl_anti_interior: tk.Frame | None = None
        self._pl_anti_canvas: tk.Canvas | None = None
        self._pl_anti_ventana: int | None = None
        self._pl_anti_entradas: list[dict] = []
        # Revisor previo: reemplaza la lista de tarjetas por grupos reales.
        self.var_pl_revisor_contador = tk.StringVar(
            value=texto_contador_revisor(0, 0)
        )
        self._pl_hallazgos: list[dict] = []
        self._pl_revision: set[str] = set()
        self._pl_revisor_activo = False
        self._pl_revisor_reparto: list[dict] = []
        self._pl_revisor_bloques: list[dict] = []
        self._pl_revisor_grupo_y: dict[int, int] = {}
        self._pl_corregidas: list[dict] = []
        self._pl_corregidas_abierto = False
        self._pl_falsos_abierto = False
        self._pl_snapshot: list[dict] = []
        self._pl_recalculo_id: str | None = None
        self._pl_revisor_falsos_desde = 0
        self._pl_botones_riel: list[tk.Button] = []
        # Abierto/cerrado es preferencia de sesión: nunca va al JSON.
        self._pl_metadatos_abierto = False

        # Auditoría contra la plantilla.
        self._marco_auditoria: ttk.Frame | None = None
        self._aud_canvas: tk.Canvas | None = None
        self._aud_frames: list[tk.Frame] = []
        self._aud_items: list[int] = []
        self._aud_filas: list[dict] = []
        self.var_auditoria_resumen = tk.StringVar(value="")
        self.var_auditoria_estado = tk.StringVar(value="")

        # Visor del sistema para el original, al lado de la consola.
        self._visor_proceso: subprocess.Popen | None = None
        self._visor_sistema_pid: int | None = None
        self._visor_sistema_ventana: str | None = None
        self._visor_sistema_intentos = 0
        self._visor_documento: Path | None = None
        self._pl_nota_visor = ""

        self._estilos()
        self._construir()
        self.protocol("WM_DELETE_WINDOW", self._cerrar)
        self.after(80, self._drenar)
        self.after(120, self._arrancar)

    # ------------------------------------------------------------- estilos
    def _estilos(self) -> None:
        estilo = ttk.Style(self)
        try:
            estilo.theme_use("clam")
        except tk.TclError:
            pass
        estilo.configure(".", background=BG, foreground=FG)
        estilo.configure("TFrame", background=BG)
        estilo.configure("TLabel", background=BG, foreground=FG)
        estilo.configure("Muted.TLabel", foreground=MUTED)
        estilo.configure("Titulo.TLabel", font=("DejaVu Sans", 13, "bold"))
        estilo.configure("Sec.TLabel", font=("DejaVu Sans", 9, "bold"), foreground=MUTED)
        estilo.configure("TButton", padding=(10, 5))
        estilo.configure("TNotebook", background=BG, borderwidth=0)
        estilo.configure("TNotebook.Tab", padding=(12, 4))
        estilo.configure("Guardar.TButton", padding=(14, 6))
        estilo.configure("TEntry", fieldbackground="#ffffff", foreground=FG)
        estilo.configure("TCombobox", fieldbackground="#ffffff", foreground=FG)
        for estado, (bg, fg, _borde) in COLORES_ESTADO.items():
            estilo.configure(
                f"Estado{estado}.TCombobox", fieldbackground=bg, foreground=fg
            )
        self.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.option_add("*TCombobox*Listbox.foreground", FG)

    # -------------------------------------------------------------- layout
    def _construir(self) -> None:
        cab = ttk.Frame(self, padding=(14, 8, 14, 2))
        cab.pack(fill="x")
        fila_titulo = ttk.Frame(cab)
        fila_titulo.pack(fill="x")
        ttk.Label(
            fila_titulo,
            text="Verificación humana del parser",
            style="Titulo.TLabel",
        ).pack(side="left")
        ttk.Label(
            fila_titulo, textvariable=self.var_estado, style="Muted.TLabel"
        ).pack(side="right", padx=(12, 0))
        ttk.Label(cab, textvariable=self.var_doc, style="Muted.TLabel").pack(
            fill="x", anchor="w"
        )

        modos = ttk.Frame(self, padding=(14, 0, 14, 6))
        modos.pack(fill="x")
        ttk.Label(modos, text="modo", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        for nombre in MODOS:
            boton = tk.Button(
                modos,
                text=nombre,
                relief="flat",
                bd=0,
                padx=12,
                pady=3,
                cursor="hand2",
                font=("DejaVu Sans", 10),
                command=lambda n=nombre: self._aplicar_modo(n),
            )
            boton.pack(side="left", padx=(0, 4))
            self._botones_modo[nombre] = boton
        ttk.Label(modos, text="programa", style="Muted.TLabel").pack(
            side="right", padx=(8, 4)
        )
        self._programas_selector: list[tuple[str, Path, dict]] = []
        self._popup_programas: _PopupProgramas | None = None
        self._selector_programa = tk.Button(
            modos,
            textvariable=self.var_programa,
            width=26,
            anchor="w",
            relief="solid",
            bd=1,
            padx=6,
            pady=2,
            cursor="hand2",
            font=("DejaVu Sans", 8),
            bg="#ffffff",
            fg=FG,
            activebackground=BG_HUE,
            activeforeground=FG,
            command=self._abrir_selector_programa_popup,
        )
        self._selector_programa.pack(side="right")
        ttk.Label(modos, textvariable=self.var_modo, style="Muted.TLabel").pack(
            side="right", padx=(0, 8)
        )

        barra = ttk.Frame(self, padding=(14, 4, 14, 8))
        barra.pack(side="bottom", fill="x")
        self._barra_bottom = barra
        barra.columnconfigure(0, weight=1)

        contadores = ttk.Frame(barra)
        contadores.grid(row=0, column=0, sticky="w")
        fila_registro = ttk.Frame(contadores)
        fila_registro.pack(anchor="w", fill="x")
        ttk.Label(
            fila_registro,
            textvariable=self.var_registro,
            font=("DejaVu Sans", 9, "bold"),
        ).pack(side="left")
        ttk.Button(
            fila_registro, text="Observaciones", command=self._abrir_observaciones
        ).pack(side="left", padx=(10, 0))
        for variable in (self.var_metadatos, self.var_unidades, self.var_puntos, self.var_citas):
            ttk.Label(contadores, textvariable=variable).pack(anchor="w")

        derecha = ttk.Frame(barra)
        derecha.grid(row=0, column=1, sticky="e")
        ttk.Label(derecha, textvariable=self.var_revisado).pack(anchor="e")
        ttk.Label(
            derecha,
            textvariable=self.var_desaparecidos,
            foreground="#a34a4a",
        ).pack(anchor="e")
        ttk.Label(
            derecha, textvariable=self.var_citas_sin_categoria, style="Muted.TLabel"
        ).pack(anchor="e")
        acciones = ttk.Frame(derecha)
        acciones.pack(anchor="e", pady=(4, 0))
        ttk.Button(
            acciones,
            text="abrir otro archivo…",
            command=self.abrir_otro,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            acciones,
            text="marcar visibles",
            command=self.marcar_visibles,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(acciones, text="Guardar", style="Guardar.TButton", command=self.guardar).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(acciones, text="Abrir carpeta", command=self.abrir_carpeta).pack(side="left")
        ttk.Button(
            acciones, text="ver parser", command=self._alternar_panel_codigo
        ).pack(side="left", padx=(8, 0))
        ttk.Label(barra, textvariable=self.var_guardado, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 0)
        )

        self._caja_modos = ttk.Frame(self)
        self._caja_modos.pack(fill="both", expand=True)

        paned = ttk.Panedwindow(self._caja_modos, orient="horizontal")
        self._paned = paned
        self._panel_izquierdo(paned)
        self._panel_derecho(paned)
        self._crear_marco_auditoria()

        self._marco_modo_plantilla = ttk.Frame(self._caja_modos)
        self._construir_plantilla(self._marco_modo_plantilla)
        self._construir_panel_observaciones()
        self._aplicar_modo(self.modo_actual)

        # El documento (derecha) ocupa ~60 %; el divisor se puede arrastrar y
        # vuelve a la proporción solo cuando cambia el ancho de la ventana.
        def ajustar_sash_principal(_evento: object | None = None) -> None:
            ancho = paned.winfo_width()
            if ancho <= 1 or abs(ancho - self.__dict__.get("_sash_ancho", 0)) < 3:
                return
            self._sash_ancho = ancho
            try:
                paned.sashpos(0, int(ancho * 0.4))
            except tk.TclError:
                pass

        paned.bind("<Configure>", ajustar_sash_principal)
        self.after(60, ajustar_sash_principal)
        self.after(80, self._refrescar_programas)
        self.after(90000, self._pl_autoguardar_periodico)
        self.bind_all("<Control-s>", self._atajo_guardar)
        self.bind_all("<Control-S>", self._atajo_guardar)
        self.bind_all("<Control-Right>", lambda _e: self._atajo_programa(1))
        self.bind_all("<Control-Left>", lambda _e: self._atajo_programa(-1))

    def _panel_izquierdo(self, paned: ttk.Panedwindow) -> None:
        caja = ttk.Frame(paned)
        paned.add(caja, weight=2)
        caja.rowconfigure(1, weight=1)
        caja.columnconfigure(0, weight=1)
        self._caja_izquierda = caja

        cabecera = ttk.Frame(caja, padding=(0, 0, 0, 4))
        cabecera.grid(row=0, column=0, sticky="ew")
        self._lbl_panel_izquierdo = ttk.Label(
            cabecera, text="LO QUE PRODUJO EL PARSER", style="Sec.TLabel"
        )
        self._lbl_panel_izquierdo.pack(anchor="w")

        marco = ttk.Frame(caja)
        marco.grid(row=1, column=0, sticky="nsew")
        self._marco_arbol = marco
        ttk.Separator(caja, orient="horizontal").grid(
            row=3, column=0, sticky="ew", pady=(4, 0)
        )
        self.lienzo = tk.Canvas(marco, bg=BG, highlightthickness=0)
        barra = ttk.Scrollbar(marco, orient="vertical", command=self.lienzo.yview)
        self.lienzo.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.lienzo.pack(side="left", fill="both", expand=True)

        # El árbol se parte en secciones (marco, una por unidad, general,
        # etc.), cada una como item independiente del canvas. Un único Frame
        # de 38.000 px supera el límite de 32767 px de las ventanas X y las
        # últimas filas quedan inalcanzables.
        self._secciones: list[tk.Frame] = []
        self._items_secciones: list[int] = []
        self._contenedor_actual: tk.Frame | None = None
        self._siguiente_y = 0
        self.lienzo.bind(
            "<Configure>",
            lambda e: [
                self.lienzo.itemconfigure(item, width=e.width)
                for item in self._items_secciones
            ],
        )
        self._enlazar_rueda(self.lienzo)
        self._enlazar_rueda(cabecera)
        self._enlazar_rueda_global()

    def _nueva_seccion(self) -> tk.Frame:
        marco = tk.Frame(self.lienzo, bg=BG)
        self._secciones.append(marco)
        self._contenedor_actual = marco
        return marco

    def _cerrar_seccion(self) -> None:
        marco = self._contenedor_actual
        if marco is None:
            return
        self.update_idletasks()
        alto = max(1, marco.winfo_reqheight())
        ancho = max(1, self.lienzo.winfo_width())
        item = self.lienzo.create_window(
            (0, self._siguiente_y), window=marco, anchor="nw", width=ancho
        )
        self._items_secciones.append(item)
        self._siguiente_y += alto
        self._contenedor_actual = None

    def _reubicar_secciones(self) -> None:
        """Recoloca secciones si cambió la altura de alguna (encabezado)."""
        if not self._secciones:
            return
        self.update_idletasks()
        ancho = max(1, self.lienzo.winfo_width())
        y = 0
        for item, marco in zip(
            self._items_secciones, self._secciones, strict=False
        ):
            alto = max(1, marco.winfo_reqheight())
            self.lienzo.coords(item, 0, y)
            self.lienzo.itemconfigure(item, width=ancho)
            y += alto
        self.lienzo.configure(scrollregion=(0, 0, ancho, y))

    def _panel_derecho(self, paned: ttk.Panedwindow) -> None:
        caja = ttk.Frame(paned)
        paned.add(caja, weight=3)
        ttk.Label(caja, text="DOCUMENTO COMPLETO", style="Sec.TLabel").pack(
            anchor="w", pady=(0, 4)
        )
        self.notebook = ttk.Notebook(caja)
        self.notebook.pack(fill="both", expand=True)

        # Pestaña 1: el texto extraído, intacto: es la fuente de copia manual.
        self._tab_texto = ttk.Frame(self.notebook)
        self.notebook.add(self._tab_texto, text="Texto extraído")
        self._construir_buscador(self._tab_texto)

        marco = ttk.Frame(self._tab_texto)
        marco.pack(fill="both", expand=True)
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)

        self.doc = tk.Text(
            marco,
            wrap="none",
            font=("DejaVu Sans Mono", 10),
            bg="#ffffff",
            fg=FG,
            relief="flat",
            padx=10,
            pady=8,
            selectbackground=SEL_BG,
            selectforeground=FG,
            insertwidth=0,
            highlightthickness=0,
        )
        vsb = ttk.Scrollbar(marco, orient="vertical", command=self.doc.yview)
        hsb = ttk.Scrollbar(marco, orient="horizontal", command=self.doc.xview)
        self.doc.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.doc.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.doc.tag_configure("sep", foreground=SEP_FG)
        self.doc.tag_configure("texto", foreground=FG)
        self.doc.tag_configure("coincidencia", background=COINCIDENCIA_BG)
        self.doc.tag_configure("busqueda_activa", background=ACTIVA_BG)
        # Relleno inferior de layout (no de contenido): permite que una
        # coincidencia cerca del final también quede en el borde superior.
        self.doc.tag_configure("relleno_final", spacing3=900)
        self.doc.configure(state="disabled")
        self.historial = HistorialMarcas(self.doc)

        # Pestaña 2: la página real del documento, para contrastar señales
        # visuales (negritas, tamaños, sangrías) con lo que dijo el parser.
        self._tab_original = ttk.Frame(self.notebook)
        self.notebook.add(self._tab_original, text="Documento original")
        self._construir_visor(self._tab_original)

        for secuencia in ("<Control-Left>", "<Control-Right>"):
            self.bind_all(secuencia, self._visor_tecla_pagina, add="+")

    def _construir_visor(self, padre: ttk.Frame) -> None:
        barra = ttk.Frame(padre)
        barra.pack(fill="x", pady=(6, 4), padx=2)
        ttk.Button(barra, text="‹", width=3, command=self._pagina_anterior).pack(
            side="left"
        )
        ttk.Label(barra, text="pág. PDF", style="Muted.TLabel").pack(
            side="left", padx=(4, 2)
        )
        self.entrada_visor_pagina = ttk.Entry(
            barra, textvariable=self.var_visor_pagina, width=9, justify="center"
        )
        self.entrada_visor_pagina.pack(side="left", padx=4)
        self.entrada_visor_pagina.bind("<Return>", self._visor_pagina_escrita)
        ttk.Button(barra, text="›", width=3, command=self._pagina_siguiente).pack(
            side="left"
        )
        ttk.Label(barra, text="zoom", style="Muted.TLabel").pack(
            side="left", padx=(14, 4)
        )
        ttk.Button(barra, text="ajustar al ancho", command=self._zoom_ajustar).pack(
            side="left"
        )
        ttk.Button(barra, text="100%", command=lambda: self._zoom_fijar(1.0)).pack(
            side="left", padx=(4, 0)
        )
        ttk.Button(barra, text="150%", command=lambda: self._zoom_fijar(1.5)).pack(
            side="left", padx=(4, 0)
        )
        ttk.Label(barra, textvariable=self.var_visor_zoom, style="Muted.TLabel").pack(
            side="left", padx=(8, 0)
        )

        marco = ttk.Frame(padre)
        marco.pack(fill="both", expand=True)
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)
        self.visor_canvas = tk.Canvas(
            marco,
            bg="#e9e9e4",
            highlightthickness=0,
            takefocus=1,
        )
        vsb = ttk.Scrollbar(marco, orient="vertical", command=self.visor_canvas.yview)
        hsb = ttk.Scrollbar(marco, orient="horizontal", command=self.visor_canvas.xview)
        self.visor_canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.visor_canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self.visor_canvas.bind("<Configure>", self._visor_redimension)
        self.visor_canvas.bind("<Button-1>", lambda _e: self.visor_canvas.focus_set())
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.visor_canvas.bind(secuencia, self._visor_rueda)
        for secuencia in ("<Control-MouseWheel>", "<Control-Button-4>", "<Control-Button-5>"):
            self.visor_canvas.bind(secuencia, self._visor_rueda_zoom)
            padre.bind(secuencia, self._visor_rueda_zoom)
        for secuencia in ("<Control-Left>", "<Control-Right>"):
            padre.bind(secuencia, self._visor_tecla_pagina)

    def _construir_buscador(self, padre: ttk.Frame) -> None:
        fila = ttk.Frame(padre)
        fila.pack(fill="x", pady=(0, 4))
        self.var_busqueda = tk.StringVar(value="")
        self.entrada_busqueda = ttk.Entry(fila, textvariable=self.var_busqueda)
        self.entrada_busqueda.pack(side="left", fill="x", expand=True)
        self.entrada_busqueda.bind("<Return>", lambda _e: self.buscar())
        ttk.Button(fila, text="Buscar", command=self.buscar).pack(side="left", padx=(6, 0))
        ttk.Button(fila, text="◀", width=3, command=self.anterior).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(fila, text="▶", width=3, command=self.siguiente).pack(
            side="left", padx=(2, 0)
        )
        ttk.Button(fila, text="limpiar marcas", command=self.limpiar_marcas).pack(
            side="left", padx=(6, 0)
        )
        self.lbl_contador_busqueda = ttk.Label(fila, text="", style="Muted.TLabel")
        self.lbl_contador_busqueda.pack(side="left", padx=(8, 0))

        info = ttk.Frame(padre)
        info.pack(fill="x", pady=(0, 4))
        self.lbl_pagina = ttk.Label(info, text="", style="Sec.TLabel", width=28)
        self.lbl_pagina.pack(side="left", anchor="n")
        self.lbl_contexto = ttk.Label(
            info,
            text="",
            style="Muted.TLabel",
            justify="left",
            anchor="w",
            wraplength=520,
        )
        self.lbl_contexto.pack(side="left", fill="x", expand=True)

    # ----------------------------------------------------- visor original
    def _visor_mensaje(self, texto: str) -> None:
        """Aviso dentro del canvas: nunca un diálogo que trabe la auditoría."""
        canvas = self.visor_canvas
        if canvas is None:
            return
        canvas.delete("mensaje")
        if not texto:
            return
        ancho = max(240, canvas.winfo_width())
        canvas.create_text(
            ancho // 2,
            24,
            text=texto,
            fill=MUTED,
            width=max(240, ancho - 40),
            anchor="n",
            tags="mensaje",
            font=("DejaVu Sans", 10),
        )

    def _visor_reiniciar(self) -> None:
        """Vuelve el visor a cero al cambiar de documento."""
        self._visor_token += 1
        self._visor_total = 0
        self._visor_pagina = 0
        self._visor_pintada = 0
        self._visor_imagen = None
        self._visor_mostrada = None
        self._visor_zoom = 1.0
        self._visor_ajuste = True
        self._visor_en_curso.clear()
        self._visor_ancho_pintado = 0
        self.var_visor_pagina.set("")
        self.var_visor_zoom.set("")
        if self.visor_canvas is not None:
            self.visor_canvas.delete("all")
            self.visor_canvas.configure(scrollregion=(0, 0, 0, 0))
            self._visor_mensaje("")

    def _preparar_visor(self, documento: Path | None, extraido: dict) -> None:
        """Fija cuántas páginas hay y muestra la primera (sin bloquear)."""
        self._visor_reiniciar()
        paginas = fuente_rectora(extraido).get("texto") or []
        self._visor_total = len(paginas)
        if documento is None or not self._visor_total:
            self._visor_mensaje("el documento no tiene páginas para mostrar")
            return
        self.var_visor_pagina.set(f"1/{self._visor_total}")
        self._visor_ir_a(1)

    def _visor_ir_a(self, numero: int) -> None:
        if self._visor_total <= 0:
            return
        destino = max(1, min(int(numero), self._visor_total))
        en_curso = f"p{destino}" in self._visor_en_curso
        if (
            destino == self._visor_pagina
            and (self._visor_pintada == destino or en_curso)
        ):
            return
        self._visor_pagina = destino
        self.var_visor_pagina.set(f"{destino}/{self._visor_total}")
        self._visor_cargar_pagina(destino)

    def _pagina_anterior(self) -> None:
        self._visor_ir_a(self._visor_pagina - 1)

    def _pagina_siguiente(self) -> None:
        self._visor_ir_a(self._visor_pagina + 1)

    def _visor_tecla_pagina(self, evento: tk.Event) -> str | None:
        """Ctrl+←/Ctrl+→ solo cuando la pestaña del original está a la vista."""
        if self.notebook.select() != str(self._tab_original):
            return None
        if evento.keysym == "Left":
            self._pagina_anterior()
        else:
            self._pagina_siguiente()
        return "break"

    def _visor_pagina_escrita(self, _evento: object | None = None) -> str:
        numero = parsear_pagina(self.var_visor_pagina.get(), self._visor_total)
        if numero is None:
            if self._visor_total:
                self.var_visor_pagina.set(
                    f"{self._visor_pagina}/{self._visor_total}"
                )
        else:
            self._visor_ir_a(numero)
        return "break"

    def _visor_cargar_pagina(self, numero: int) -> None:
        if self.documento is None:
            self._visor_mensaje("no hay documento abierto")
            return
        cache = ruta_cache_paginas(self._ruta_proyecto())
        png = ruta_pagina_png(cache, numero)
        if pagina_reutilizable(png):
            self._visor_pintar(self._visor_token, numero, png)
            return
        clave = f"p{numero}"
        if clave in self._visor_en_curso:
            return
        self._visor_en_curso.add(clave)
        token = self._visor_token
        documento = self.documento
        raiz = self._ruta_proyecto()
        self._visor_mensaje(f"renderizando la página {numero}…")

        def trabajo() -> None:
            try:
                # Serializa conversión y rasterizado: dos pdftoppm escribiendo
                # el mismo PNG (o dos LibreOffice sobre el mismo original)
                # dejarían caché corrupta. El candado no toca la UI.
                with self._visor_candado:
                    pdf = self._visor_asegurar_pdf(documento, raiz, cache)
                    destino = ruta_pagina_png(cache, numero)
                    if not pagina_reutilizable(destino):
                        cache.mkdir(parents=True, exist_ok=True)
                        proceso = subprocess.run(
                            comando_render_pagina(pdf, numero, cache),
                            capture_output=True,
                            text=True,
                            timeout=180,
                        )
                        if proceso.returncode != 0 or not destino.is_file():
                            detalle = (proceso.stderr or "").strip().splitlines()
                            motivo = detalle[-1] if detalle else f"código {proceso.returncode}"
                            self.cola.put(
                                (
                                    "visor_error",
                                    (
                                        token,
                                        numero,
                                        f"no se pudo renderizar la página {numero}: {motivo}",
                                    ),
                                )
                            )
                            return
            except Exception as exc:  # noqa: BLE001
                self.cola.put(
                    (
                        "visor_error",
                        (
                            token,
                            numero,
                            f"no se pudo mostrar el original: {type(exc).__name__}: {exc}",
                        ),
                    )
                )
                return
            finally:
                self.cola.put(("visor_fin", (token, numero)))
            self.cola.put(("visor_imagen", (token, numero, destino)))

        threading.Thread(target=trabajo, daemon=True).start()

    def _visor_asegurar_pdf(self, documento: Path, raiz: Path, cache: Path) -> Path:
        """PDF a rasterizar: el de la ingesta o uno convertido y cacheado."""
        fuente = fuente_visual(documento, raiz)
        if not fuente.is_file():
            raise FileNotFoundError(
                f"no se encontró el documento original ({fuente.name})"
            )
        if fuente.suffix.lower() == ".pdf":
            return fuente
        pdf = ruta_pdf_convertido(cache, fuente)
        if pagina_reutilizable(pdf):
            return pdf
        binario = shutil.which("libreoffice") or shutil.which("soffice")
        if binario is None:
            raise RuntimeError("LibreOffice no está instalado para convertir el original")
        cache.mkdir(parents=True, exist_ok=True)
        orden = comando_convertir_pdf(fuente, cache)
        orden[0] = binario
        proceso = subprocess.run(
            orden,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proceso.returncode != 0 or not pdf.is_file():
            raise RuntimeError("LibreOffice no pudo convertir el documento a PDF")
        return pdf

    def _visor_pintar(self, token: int, numero: int, png: Path) -> None:
        """Carga el PNG en el hilo de la UI y lo pinta con el zoom vigente."""
        if token != self._visor_token or numero != self._visor_pagina:
            return
        try:
            imagen = tk.PhotoImage(file=str(png))
        except tk.TclError as exc:
            # Un PNG truncado no debe quedar cacheado para siempre.
            try:
                png.unlink()
            except OSError:
                pass
            self._visor_mensaje(f"no se pudo leer la imagen de la página {numero}: {exc}")
            return
        cambio = numero != self._visor_pintada
        self._visor_imagen = imagen
        self._visor_pintada = numero
        self._visor_mensaje("")
        self._visor_aplicar_zoom()
        if cambio:
            self.visor_canvas.yview_moveto(0)
            self.visor_canvas.xview_moveto(0)

    def _visor_escala(self) -> float:
        base = self._visor_imagen
        if base is None:
            return self._visor_zoom
        if not self._visor_ajuste:
            return self._visor_zoom
        ancho = max(1, self.visor_canvas.winfo_width() - 8)
        return max(0.25, min(2.0, ancho / max(1, base.width())))

    def _visor_aplicar_zoom(self) -> None:
        """Escala la imagen ya cargada: el PDF no se vuelve a renderizar."""
        base = self._visor_imagen
        canvas = self.visor_canvas
        if base is None or canvas is None:
            return
        escala = self._visor_escala()
        zoom, submuestreo = proporcion_escala(escala)
        try:
            imagen = base.zoom(zoom) if zoom > 1 else base
            if submuestreo > 1:
                imagen = imagen.subsample(submuestreo)
        except tk.TclError:
            return
        self._visor_mostrada = imagen
        ancho = max(1, canvas.winfo_width())
        x = max(0, (ancho - imagen.width()) // 2)
        canvas.delete("pagina")
        canvas.create_image(x, 0, anchor="nw", image=imagen, tags="pagina")
        canvas.configure(
            scrollregion=(0, 0, max(ancho, imagen.width()), imagen.height())
        )
        self._visor_ancho_pintado = ancho
        self.var_visor_zoom.set(f"{round(escala * 100)}%")

    def _visor_redimension(self, _evento: tk.Event) -> None:
        """Reajusta al ancho solo si el ancho cambió de verdad."""
        if self._visor_imagen is None:
            return
        ancho = self.visor_canvas.winfo_width()
        if self._visor_ajuste and abs(ancho - self._visor_ancho_pintado) > 2:
            self._visor_aplicar_zoom()

    def _zoom_ajustar(self) -> None:
        self._visor_ajuste = True
        self._visor_aplicar_zoom()

    def _zoom_fijar(self, escala: float) -> None:
        self._visor_ajuste = False
        self._visor_zoom = escala
        self._visor_aplicar_zoom()

    def _visor_rueda(self, evento: tk.Event) -> str:
        arriba = evento.num == 4 or getattr(evento, "delta", 0) > 0
        self.visor_canvas.yview_scroll(-3 if arriba else 3, "units")
        return "break"

    def _visor_rueda_zoom(self, evento: tk.Event) -> str:
        arriba = evento.num == 4 or getattr(evento, "delta", 0) > 0
        actual = self._visor_escala()
        self._visor_ajuste = False
        self._visor_zoom = zoom_siguiente(actual, arriba)
        self._visor_aplicar_zoom()
        return "break"

    # ------------------------------------------------- modos de la ventana
    def _aplicar_modo(self, nombre: str) -> None:
        """Cada modo ocupa la ventana: no se muestran las tres cosas a la vez.

        El documento (pane derecho, con el texto extraído y el visor de la
        página real) queda siempre a la vista; lo que cambia es el panel
        izquierdo: tarjetas, diferencias o plantilla.
        """
        if nombre not in MODOS:
            return
        if self._cierre is not None:
            self.var_modo.set("la revisión terminó; volvé a abrir la consola")
            return
        self.modo_actual = nombre
        self.var_modo.set("")
        if nombre != "Plantilla":
            if self.__dict__.get("_pl_enfoque_activo"):
                self._pl_salir_enfoque_corpus()
            if self.__dict__.get("_pl_revisor_activo"):
                self._pl_desactivar_revisor()
        for modo, boton in self._botones_modo.items():
            activo = modo == nombre
            boton.configure(
                relief="sunken" if activo else "flat",
                bg=ACCENT if activo else BG,
                fg="#ffffff" if activo else FG,
                activebackground=ACCENT if activo else BG_HUE,
                activeforeground="#ffffff" if activo else FG,
            )
        if not self._caja_modos.winfo_manager():
            self._caja_modos.pack(fill="both", expand=True)
        if nombre == "Plantilla":
            # La consola entera es el 40 % izquierdo: riel + tarjetas.
            # Fuera de Plantilla la ventana recupera su ancho de trabajo.
            if not self._geometria_guardada:
                self._geometria_guardada = self.geometry()
            ancho = ANCHO_CONSOLA
            alto = min(ALTO_CONSOLA, self.winfo_screenheight())
            self.geometry(f"{ancho}x{alto}+0+0")
            self._barra_bottom.pack_forget()
            self._paned.pack_forget()
            if self._marco_modo_plantilla is not None:
                self._marco_modo_plantilla.pack(fill="both", expand=True)
            self._plantilla_al_mostrar()
            self.after(150, self._pl_abrir_original_automatico)
            return
        if self._marco_modo_plantilla is not None:
            self._marco_modo_plantilla.pack_forget()
        if self._geometria_guardada:
            self.geometry(self._geometria_guardada)
            self._geometria_guardada = ""
        else:
            ancho = min(1200, self.winfo_screenwidth() - 40)
            self.geometry(f"{ancho}x720+0+0")
        self._paned.pack(fill="both", expand=True, padx=14, pady=(0, 4))
        self._barra_bottom.pack(side="bottom", fill="x", before=self._caja_modos)
        if nombre == "Auditoría":
            self._marco_arbol.grid_remove()
            if self._marco_auditoria is not None:
                self._marco_auditoria.grid(row=1, column=0, sticky="nsew")
            self._lbl_panel_izquierdo.configure(
                text="SOLO DIFERENCIAS CONTRA LA PLANTILLA"
            )
            self._auditoria_actualizar()
        else:
            if self._marco_auditoria is not None:
                self._marco_auditoria.grid_remove()
            self._marco_arbol.grid(row=1, column=0, sticky="nsew")
            self._lbl_panel_izquierdo.configure(text="LO QUE PRODUJO EL PARSER")
            self.notebook.select(self._tab_texto)
            self.after(30, self._reubicar_secciones)

    # ------------------------------------------------------------- plantilla
    def _construir_plantilla(self, padre: ttk.Frame) -> None:
        """Riel angosto + tarjetas: 40 % del ancho de la pantalla, todo el alto."""
        padre.columnconfigure(0, weight=0, minsize=ANCHO_RIEL_PLANTILLA)
        padre.columnconfigure(1, weight=1)
        padre.rowconfigure(0, weight=1)

        riel = tk.Frame(padre, bg=BG, width=ANCHO_RIEL_PLANTILLA)
        riel.grid(row=0, column=0, sticky="ns")
        # Los hijos del riel van con pack: hay que congelar *pack*, no grid.
        riel.pack_propagate(False)
        self._pl_riel = riel

        # Riel mínimo: una letra por botón, apilada en vertical. El resto del
        # ancho queda para las tarjetas.
        for etiqueta, tipo, _ayuda in (
            ("U", "unidad", "unidad"),
            ("P", "punto", "punto"),
            ("S\np", "subpunto", "subpunto"),
            ("B", "cita", "bibliografía"),
            ("N", "nodo", "nodo libre"),
            ("E", "estructura", "estructura"),
        ):
            boton = tk.Button(
                riel,
                text=etiqueta,
                width=2,
                bd=0,
                relief="flat",
                bg=BG_HUE,
                fg=FG,
                activebackground=ACCENT,
                activeforeground="#ffffff",
                font=("DejaVu Sans", 11, "bold"),
                cursor="hand2",
                command=lambda t=tipo: self._pl_agregar(t),
            )
            boton.pack(anchor="n", padx=3, pady=(5, 0))
            self._pl_botones_riel.append(boton)

        columna = ttk.Frame(padre)
        columna.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self._pl_formulario = columna

        # Acciones abajo (ancho del formulario, no del riel).
        barra_inf = tk.Frame(columna, bg=BG)
        barra_inf.pack(side="bottom", fill="x", pady=(4, 2))
        for texto, comando in (
            ("Guardar", self._pl_guardar),
            ("Cargar", self._pl_cargar),
            ("Original", self._pl_abrir_original),
        ):
            ttk.Button(barra_inf, text=texto, width=9, command=comando).pack(
                side="left", padx=(0, 4)
            )

        # Formato de unidad + leyenda del riel.
        barra_formato = tk.Frame(columna, bg=BG)
        barra_formato.pack(side="top", fill="x", pady=(2, 2))
        tk.Label(
            barra_formato,
            text="formato",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left")
        ttk.Combobox(
            barra_formato,
            textvariable=self.var_pl_formato,
            values=FORMATOS_UNIDAD,
            state="readonly",
            width=9,
        ).pack(side="left", padx=(4, 8))
        ttk.Button(
            barra_formato,
            text="Guardar",
            width=9,
            style="Guardar.TButton",
            command=self._pl_guardar,
        ).pack(side="right", padx=(6, 0))
        tk.Label(
            barra_formato,
            text="U unidad · P punto · Sp subpunto · B cita · N nodo · E estructura",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left")

        # Estado visible + validación humana firmada (verde solo tras el botón).
        self._pl_barra_estado = tk.Frame(columna, bg=BG)
        self._pl_barra_estado.pack(side="top", fill="x", pady=(2, 2))
        self._pl_estado_visible_label = tk.Label(
            self._pl_barra_estado,
            textvariable=self.var_pl_estado_visible,
            bg="#ffffff",
            fg=MUTED,
            anchor="w",
            padx=5,
            pady=3,
            font=("DejaVu Sans", 7, "bold"),
        )
        self._pl_estado_visible_label.pack(
            side="left", fill="x", expand=True
        )
        self._pl_boton_validar = ttk.Button(
            self._pl_barra_estado,
            textvariable=self.var_pl_validar_texto,
            command=self._pl_validar_humano,
        )
        self._pl_boton_validar.pack(side="right", padx=(4, 0))

        # Metadatos: cabecera en el panel + ventana flotante movible/redimensionable.
        self._pl_cabecera_meta = tk.Frame(columna, bg=BG)
        self._pl_cabecera_meta.pack(fill="x")
        self._boton_metadatos = tk.Button(
            self._pl_cabecera_meta,
            textvariable=self.var_pl_metadatos_titulo,
            relief="flat",
            bd=0,
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 9, "bold"),
            command=self._pl_alternar_metadatos,
        )
        self._boton_metadatos.pack(fill="x")
        self._pl_ventana_metadatos = self._pl_crear_ventana_flotante(
            "Fénix · Metadatos de la cátedra",
            "500x430+110+80",
            self._pl_cerrar_metadatos,
            (360, 240),
        )
        self._pl_marco_metadatos = tk.Frame(
            self._pl_ventana_metadatos, bg=BG
        )
        self._pl_marco_metadatos.pack(
            fill="both", expand=True, padx=10, pady=10
        )
        self._pl_campos_metadatos(self._pl_marco_metadatos)

        # Notas globales del documento: una sola sección para todo lo que la
        # humana observa (no se mezcla con contenido, estructura ni expertos).
        self._pl_construir_notas(columna)
        # Observaciones para el sistema/humana: bloque colapsable propio.
        self._pl_construir_observaciones(columna)

        # Revisor previo: submodo de la misma columna. No cambia el tamaño de
        # la consola ni del visor: reemplaza la lista de tarjetas por grupos.
        self._pl_barra_revisor = tk.Frame(columna, bg=BG)
        self._pl_barra_revisor.pack(fill="x", pady=(2, 0))
        self._boton_entrar_revisor = tk.Button(
            self._pl_barra_revisor,
            text="Revisor",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            font=("DejaVu Sans", 8, "bold"),
            command=self._pl_activar_revisor,
        )
        self._boton_entrar_revisor.pack(side="left", padx=(0, 4))
        self._boton_volver_revisor = tk.Button(
            self._pl_barra_revisor,
            text="Volver a tarjetas",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            font=("DejaVu Sans", 8, "bold"),
            command=self._pl_desactivar_revisor,
        )
        self._boton_regenerar_revisor = tk.Button(
            self._pl_barra_revisor,
            text="Regenerar",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            font=("DejaVu Sans", 8),
            command=self._pl_regenerar_revisor,
        )
        tk.Label(
            self._pl_barra_revisor,
            textvariable=self.var_pl_revisor_contador,
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 7),
        ).pack(side="right", padx=(4, 0))

        self._pl_aviso = tk.Label(
            columna,
            textvariable=self.var_plantilla_estado,
            bg=BG,
            fg=MUTED,
            anchor="w",
            justify="left",
            wraplength=300,
            font=("DejaVu Sans", 8),
        )
        self._pl_aviso.pack(side="bottom", fill="x", pady=(4, 0))

        self._pl_cabecera_tarjetas = tk.Frame(columna, bg=BG)
        self._pl_cabecera_tarjetas.pack(fill="x", pady=(4, 2))
        self._pl_etiqueta_lista = tk.Label(
            self._pl_cabecera_tarjetas,
            text="TARJETAS",
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 9, "bold"),
        )
        self._pl_etiqueta_lista.pack(fill="x")
        tk.Label(
            self._pl_cabecera_tarjetas,
            textvariable=self.var_pl_conteo,
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(fill="x")

        caja = ttk.Frame(columna)
        caja.pack(fill="both", expand=True)
        self._pl_caja_tarjetas = caja
        self._pl_canvas = tk.Canvas(caja, bg=BG, highlightthickness=0)
        self._pl_alto_total = 0
        self._pl_orden: list[int] = []
        barra_pl = ttk.Scrollbar(caja, orient="vertical", command=self._pl_canvas.yview)
        self._pl_canvas.configure(yscrollcommand=barra_pl.set)
        barra_pl.pack(side="right", fill="y")
        self._pl_canvas.pack(side="left", fill="both", expand=True)
        self._enlazar_rueda_canvas(self._pl_canvas, self._pl_canvas)
        self._pl_canvas.bind("<Configure>", lambda _e: self._pl_reubicar())
        self._pl_actualizar_titulo_metadatos()

    def _pl_crear_ventana_flotante(
        self,
        titulo: str,
        geometria: str,
        al_cerrar,
        minsize: tuple[int, int] = (360, 240),
    ) -> tk.Toplevel:
        """Ventana hija no modal, movible y redimensionable, oculta al inicio."""
        ventana = tk.Toplevel(self)
        ventana.title(titulo)
        ventana.geometry(geometria)
        ventana.minsize(*minsize)
        ventana.configure(bg=BG)
        ventana.resizable(True, True)
        ventana.withdraw()
        ventana.protocol("WM_DELETE_WINDOW", al_cerrar)
        return ventana

    def _pl_mostrar_ventana_flotante(
        self, ventana: tk.Toplevel | None
    ) -> None:
        if ventana is None:
            return
        try:
            ventana.deiconify()
            ventana.lift()
            ventana.focus_set()
        except tk.TclError:
            pass

    def _pl_actualizar_titulos_ventanas(self) -> None:
        nombre = (
            self.documento.name
            if self.__dict__.get("documento") is not None
            else self.__dict__.get("proyecto") or ""
        )
        for atributo, base in (
            ("_pl_ventana_metadatos", "Metadatos de la cátedra"),
            ("_pl_ventana_notas", "Notas del documento"),
            ("_pl_ventana_observaciones", "Observaciones para el sistema"),
        ):
            ventana = self.__dict__.get(atributo)
            if ventana is None:
                continue
            try:
                ventana.title(
                    f"Fénix · {base}" + (f" · {nombre}" if nombre else "")
                )
            except tk.TclError:
                pass

    def _pl_cerrar_ventana(
        self, ventana: tk.Toplevel | None
    ) -> None:
        if ventana is None:
            return
        try:
            ventana.withdraw()
        except tk.TclError:
            pass

    def _pl_campos_metadatos(self, marco: tk.Frame) -> None:
        """Campos del bloque colapsable, en dos columnas para no crecer en alto."""
        marco.columnconfigure(0, weight=1, uniform="metadatos")
        marco.columnconfigure(1, weight=1, uniform="metadatos")
        for posicion, (clave, etiqueta) in enumerate(CAMPOS_METADATOS):
            columna = posicion % 2
            fila = posicion // 2
            caja = tk.Frame(marco, bg=BG)
            caja.grid(
                row=fila,
                column=columna,
                sticky="ew",
                padx=(0, 8) if columna == 0 else (8, 0),
                pady=(0, 4),
            )
            tk.Label(
                caja,
                text=etiqueta,
                bg=BG,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(fill="x")
            campo = tk.Text(
                caja,
                height=2 if clave == "equipo" else 1,
                wrap="word",
                font=("DejaVu Sans", 10),
                bg="#ffffff",
                fg=FG,
                relief="solid",
                bd=1,
                padx=5,
                pady=2,
                undo=True,
                highlightthickness=0,
            )
            campo.pack(fill="x")
            for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                campo.bind(secuencia, lambda e, w=campo: self._rueda_texto(e, w))
            campo.bind(
                "<KeyRelease>",
                lambda _e: self._pl_actualizar_titulo_metadatos(),
            )
            self._pl_metadatos[clave] = campo

    def _pl_construir_observaciones(self, columna: tk.Frame) -> None:
        """Cabecera en el panel + ventana flotante de observaciones globales."""
        self._pl_cabecera_observaciones = tk.Frame(columna, bg=BG)
        self._pl_cabecera_observaciones.pack(fill="x")
        self._boton_observaciones = tk.Button(
            self._pl_cabecera_observaciones,
            textvariable=self.var_pl_observaciones_titulo,
            relief="flat",
            bd=0,
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 9, "bold"),
            command=self._pl_alternar_observaciones,
        )
        self._boton_observaciones.pack(fill="x")
        self._pl_ventana_observaciones = self._pl_crear_ventana_flotante(
            "Fénix · Observaciones para el sistema",
            "520x300+150+120",
            self._pl_cerrar_observaciones,
            (340, 180),
        )
        self._pl_marco_observaciones = tk.Frame(
            self._pl_ventana_observaciones, bg=BG
        )
        self._pl_marco_observaciones.pack(
            fill="both", expand=True, padx=8, pady=8
        )
        self._pl_observaciones = tk.Text(
            self._pl_marco_observaciones,
            height=10,
            wrap="word",
            font=("DejaVu Sans", 10),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=5,
            pady=3,
            undo=True,
            highlightthickness=0,
        )
        barra_scroll = ttk.Scrollbar(
            self._pl_marco_observaciones,
            orient="vertical",
            command=self._pl_observaciones.yview,
        )
        self._pl_observaciones.configure(yscrollcommand=barra_scroll.set)
        barra_scroll.pack(side="right", fill="y")
        self._pl_observaciones.pack(side="left", fill="both", expand=True)
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self._pl_observaciones.bind(
                secuencia,
                lambda e, w=self._pl_observaciones: self._rueda_texto(e, w),
            )

    def _pl_cerrar_metadatos(self) -> None:
        self._pl_metadatos_abierto = False
        self._pl_cerrar_ventana(self.__dict__.get("_pl_ventana_metadatos"))
        self._pl_actualizar_titulo_metadatos()

    def _pl_alternar_metadatos(self) -> None:
        if self.__dict__.get("_pl_metadatos_abierto"):
            self._pl_cerrar_metadatos()
            return
        self._pl_metadatos_abierto = True
        self._pl_mostrar_ventana_flotante(
            self.__dict__.get("_pl_ventana_metadatos")
        )
        self._pl_actualizar_titulo_metadatos()

    def _pl_actualizar_titulo_metadatos(self) -> None:
        self.var_pl_metadatos_titulo.set(
            titulo_metadatos(self._pl_metadatos_texto(), self._pl_metadatos_abierto)
        )
        self._pl_actualizar_titulos_ventanas()

    def _pl_cerrar_observaciones(self) -> None:
        self._pl_observaciones_abierto = False
        self._pl_cerrar_ventana(
            self.__dict__.get("_pl_ventana_observaciones")
        )
        self.var_pl_observaciones_titulo.set(
            titulo_observaciones(False)
        )

    def _pl_alternar_observaciones(self) -> None:
        if self.__dict__.get("_pl_observaciones_abierto"):
            self._pl_cerrar_observaciones()
            return
        self._pl_observaciones_abierto = True
        self._pl_mostrar_ventana_flotante(
            self.__dict__.get("_pl_ventana_observaciones")
        )
        self.var_pl_observaciones_titulo.set(
            titulo_observaciones(True)
        )

    def _pl_observaciones_texto(self) -> str:
        widget = self.__dict__.get("_pl_observaciones")
        if widget is None:
            return ""
        try:
            return widget.get("1.0", "end-1c")
        except (AttributeError, tk.TclError):
            return ""

    # ------------------------------------------------------- notas globales
    def _pl_construir_notas(self, columna: tk.Frame) -> None:
        self._pl_cabecera_notas = tk.Frame(columna, bg=BG)
        self._pl_cabecera_notas.pack(fill="x")
        self._boton_notas = tk.Button(
            self._pl_cabecera_notas,
            textvariable=self.var_pl_notas_titulo,
            relief="flat",
            bd=0,
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 9, "bold"),
            command=self._pl_alternar_notas,
        )
        self._boton_notas.pack(fill="x")
        self._pl_ventana_notas = self._pl_crear_ventana_flotante(
            "Fénix · Notas del documento",
            "640x580+110+80",
            self._pl_cerrar_notas,
            (420, 300),
        )
        marco = tk.Frame(self._pl_ventana_notas, bg=BG)
        marco.pack(fill="both", expand=True)
        self._pl_marco_notas = marco
        barra = tk.Frame(marco, bg=BG)
        barra.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Button(
            barra,
            text="+ nota",
            width=8,
            command=lambda: self._pl_notas_agregar(),
        ).pack(side="left")
        tk.Label(
            barra,
            text=(
                "qué vi · motivo · contenido que demanda · respuesta humana"
                " (anotación humana)"
            ),
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left", padx=(6, 0))
        caja = tk.Frame(marco, bg=BG)
        caja.pack(fill="both", expand=True, padx=4, pady=(0, 6))
        canvas = tk.Canvas(caja, bg=BG, height=220, highlightthickness=0)
        barra_scroll = ttk.Scrollbar(
            caja, orient="vertical", command=canvas.yview
        )
        canvas.configure(yscrollcommand=barra_scroll.set)
        barra_scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        interior = tk.Frame(canvas, bg=BG)
        ventana = canvas.create_window((0, 0), window=interior, anchor="nw")
        interior.bind(
            "<Configure>",
            lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e, c=canvas, w=ventana: c.itemconfigure(
                w, width=max(1, e.width)
            ),
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind(
                secuencia,
                lambda e, c=canvas: self._rueda_canvas(e, c),
            )
        self._pl_notas_canvas = canvas
        self._pl_notas_interior = interior
        self._pl_notas_ventana = ventana
        self._pl_notas_entradas = []

    def _pl_cerrar_notas(self) -> None:
        self._pl_notas_abierto = False
        self._pl_cerrar_ventana(self.__dict__.get("_pl_ventana_notas"))
        self._pl_actualizar_titulo_notas()

    def _pl_alternar_notas(self) -> None:
        if self.__dict__.get("_pl_notas_abierto"):
            self._pl_cerrar_notas()
            return
        self._pl_notas_abierto = True
        self._pl_mostrar_ventana_flotante(
            self.__dict__.get("_pl_ventana_notas")
        )
        self._pl_actualizar_titulo_notas()

    def _pl_actualizar_titulo_notas(self) -> None:
        variable = self.__dict__.get("var_pl_notas_titulo")
        if variable is None:
            return
        cantidad = len(self.__dict__.get("_pl_notas_entradas") or [])
        variable.set(
            titulo_notas(self.__dict__.get("_pl_notas_abierto", False), cantidad)
        )

    def _pl_notas_reempacar(self) -> None:
        for entrada in self.__dict__.get("_pl_notas_entradas") or []:
            try:
                entrada["frame"].pack_forget()
            except tk.TclError:
                pass
        for numero, entrada in enumerate(
            self.__dict__.get("_pl_notas_entradas") or [], 1
        ):
            try:
                entrada["numero"].configure(text=f"Nota {numero}")
                entrada["frame"].pack(fill="x", pady=(0, 5))
            except tk.TclError:
                pass
        self._pl_actualizar_titulo_notas()

    def _pl_notas_agregar(
        self, nota: dict | None = None, *, enfocar: bool = True
    ) -> dict | None:
        interior = self.__dict__.get("_pl_notas_interior")
        if interior is None:
            return None
        datos = nota if isinstance(nota, dict) else {}
        referencia = datos.get("referencia")
        if not isinstance(referencia, dict):
            referencia = (
                {"texto": str(referencia)}
                if isinstance(referencia, str) and referencia.strip()
                else {}
            )
        contenedor = tk.Frame(
            interior,
            bg=BG_HUE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        cabecera = tk.Frame(contenedor, bg=BG_HUE)
        cabecera.pack(fill="x", padx=4, pady=(3, 1))
        numero = tk.Label(
            cabecera,
            text="",
            bg=BG_HUE,
            fg=FG,
            anchor="w",
            font=("DejaVu Sans", 8, "bold"),
        )
        numero.pack(side="left")
        ref_txt = _texto_limpio(referencia.get("texto"))
        if ref_txt:
            tk.Label(
                cabecera,
                text=f" · ref: {ref_txt[:45]}",
                bg=BG_HUE,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 7),
            ).pack(side="left", padx=(2, 0))
        entrada: dict = {"frame": contenedor, "numero": numero, "referencia": referencia}
        tk.Button(
            cabecera,
            text="×",
            width=2,
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            command=lambda e=entrada: self._pl_notas_quitar(e),
        ).pack(side="right")
        entrada["id"] = _texto_limpio(datos.get("id"))
        entrada["tipo"] = _texto_limpio(datos.get("tipo"))
        entrada["campos"] = {}
        for clave, etiqueta, alto in (
            ("que_vi", "qué vi", 2),
            ("motivo", "motivo / por qué", 2),
            ("contenido_demandado", "contenido que demanda", 2),
            ("respuesta_humana", "respuesta humana", 2),
        ):
            es_respuesta = clave == "respuesta_humana"
            tk.Label(
                contenedor,
                text=etiqueta,
                bg=BG_HUE,
                fg="#155c39" if es_respuesta else MUTED,
                anchor="w",
                font=("DejaVu Sans", 7, "bold"),
            ).pack(fill="x", padx=4)
            texto = tk.Text(
                contenedor,
                height=alto,
                wrap="word",
                font=("DejaVu Sans", 9),
                bg="#f7fffa" if es_respuesta else "#ffffff",
                fg=FG,
                relief="solid",
                bd=1,
                padx=4,
                pady=2,
                undo=True,
                highlightthickness=0,
            )
            valor = datos.get(clave)
            if isinstance(valor, str) and valor:
                texto.insert("1.0", valor)
            texto.pack(fill="x", padx=4, pady=(0, 3))
            for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                texto.bind(
                    secuencia, lambda e, w=texto: self._rueda_texto(e, w)
                )
            entrada["campos"][clave] = texto
        self._pl_notas_entradas.append(entrada)
        self._pl_notas_reempacar()
        if self.__dict__.get("_pl_notas_interior") is not None:
            try:
                self._pl_notas_interior.update_idletasks()
                canvas = self.__dict__.get("_pl_notas_canvas")
                if canvas is not None:
                    canvas.configure(scrollregion=canvas.bbox("all"))
            except tk.TclError:
                pass
        if enfocar:
            try:
                entrada["campos"]["que_vi"].focus_set()
            except tk.TclError:
                pass
        return entrada

    def _pl_notas_quitar(self, entrada: dict) -> None:
        try:
            self._pl_notas_entradas.remove(entrada)
        except ValueError:
            return
        try:
            entrada["frame"].destroy()
        except tk.TclError:
            pass
        self._pl_notas_reempacar()

    def _pl_notas_valores(self) -> list[dict]:
        salida: list[dict] = []
        for indice, entrada in enumerate(
            self.__dict__.get("_pl_notas_entradas") or [], 1
        ):
            datos: dict = {}
            if entrada.get("id"):
                datos["id"] = entrada["id"]
            else:
                datos["id"] = f"nota-{indice}"
            if entrada.get("tipo"):
                datos["tipo"] = entrada["tipo"]
            if isinstance(entrada.get("referencia"), dict) and entrada["referencia"]:
                datos["referencia"] = dict(entrada["referencia"])
            for clave, widget in (entrada.get("campos") or {}).items():
                try:
                    texto = widget.get("1.0", "end-1c").strip()
                except (AttributeError, tk.TclError):
                    texto = ""
                if texto:
                    datos[clave] = texto
            salida.append(datos)
        return normalizar_notas(salida)

    def _pl_notas_cargar(self, notas: object) -> None:
        filas = self.__dict__.get("_pl_notas_entradas")
        if filas is None:
            return
        for entrada in list(filas):
            try:
                entrada["frame"].destroy()
            except tk.TclError:
                pass
        self._pl_notas_entradas = []
        for nota in normalizar_notas(notas):
            self._pl_notas_agregar(nota, enfocar=False)
        self._pl_actualizar_titulo_notas()

    def _pl_agregar_nota(self, tarjeta: dict) -> None:
        """Crea una tarjeta de nota global referida a la tarjeta actual."""
        referencia: dict = {
            "tarjeta_id": _texto_limpio(tarjeta.get("id"))
            or f"t{tarjeta.get('ident')}",
        }
        texto = _texto_limpio(tarjeta.get("texto"))
        if texto:
            referencia["texto"] = texto[:180]
        if tarjeta.get("pagina") not in ("", None):
            referencia["pagina"] = _pagina_corpus(tarjeta.get("pagina"))
        entrada = self._pl_notas_agregar({"referencia": referencia})
        if entrada is not None and not self.__dict__.get("_pl_notas_abierto", False):
            self._pl_alternar_notas()
        if entrada is not None:
            try:
                entrada["campos"]["que_vi"].focus_set()
            except tk.TclError:
                pass
        self._pl_avisar(
            f"Nota creada para la tarjeta {tarjeta.get('ident')} (sección Notas)"
        )

    # ------------------------------- formato del corpus y anti-ejemplos
    def _pl_construir_orden_corpus(self, columna: tk.Frame) -> None:
        """Bloque colapsable con filas ordenadas de títulos/subtítulos."""
        self._pl_cabecera_orden_corpus = tk.Frame(columna, bg=BG)
        self._pl_cabecera_orden_corpus.pack(fill="x")
        self._boton_orden_corpus = tk.Button(
            self._pl_cabecera_orden_corpus,
            textvariable=self.var_pl_orden_corpus_titulo,
            relief="flat",
            bd=0,
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 9, "bold"),
            command=self._pl_alternar_orden_corpus,
        )
        self._boton_orden_corpus.pack(fill="x")
        marco = tk.Frame(columna, bg=BG)
        self._pl_marco_orden_corpus = marco
        barra = tk.Frame(marco, bg=BG)
        barra.pack(fill="x", pady=(2, 2))
        ttk.Button(
            barra,
            text="+ estructura",
            width=12,
            command=self._pl_orden_corpus_agregar,
        ).pack(side="left")
        tk.Button(
            barra,
            text="← Volver",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            command=self._pl_alternar_orden_corpus,
        ).pack(side="right", padx=(4, 0))
        tk.Label(
            barra,
            text="nivel · pertenencia · pág. — orden del documento",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left", padx=(6, 0))
        caja = tk.Frame(marco, bg=BG)
        caja.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            caja, bg=BG, height=124, highlightthickness=0
        )
        barra_scroll = ttk.Scrollbar(
            caja, orient="vertical", command=canvas.yview
        )
        canvas.configure(yscrollcommand=barra_scroll.set)
        barra_scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        interior = tk.Frame(canvas, bg=BG)
        ventana = canvas.create_window((0, 0), window=interior, anchor="nw")
        interior.bind(
            "<Configure>",
            lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e, c=canvas, w=ventana: c.itemconfigure(
                w, width=max(1, e.width)
            ),
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind(
                secuencia,
                lambda e, c=canvas: self._rueda_canvas(e, c),
            )
        self._pl_orden_corpus_canvas = canvas
        self._pl_orden_corpus_interior = interior
        self._pl_orden_corpus_ventana = ventana
        self._pl_orden_corpus_entradas = []

    def _pl_construir_anti(self, columna: tk.Frame) -> None:
        """Bloque colapsable de ejemplos negativos (lo que NO es un tipo)."""
        self._pl_cabecera_anti = tk.Frame(columna, bg=BG)
        self._pl_cabecera_anti.pack(fill="x")
        self._boton_anti = tk.Button(
            self._pl_cabecera_anti,
            textvariable=self.var_pl_anti_titulo,
            relief="flat",
            bd=0,
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 9, "bold"),
            command=self._pl_alternar_anti,
        )
        self._boton_anti.pack(fill="x")
        marco = tk.Frame(columna, bg=BG)
        self._pl_marco_anti = marco
        barra = tk.Frame(marco, bg=BG)
        barra.pack(fill="x", pady=(2, 2))
        ttk.Button(
            barra,
            text="+ anti",
            width=8,
            command=self._pl_anti_agregar,
        ).pack(side="left")
        tk.Button(
            barra,
            text="← Volver",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            command=self._pl_alternar_anti,
        ).pack(side="right", padx=(4, 0))
        tk.Label(
            barra,
            text="texto que NO es del tipo indicado",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left", padx=(6, 0))
        caja = tk.Frame(marco, bg=BG)
        caja.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            caja, bg=BG, height=144, highlightthickness=0
        )
        barra_scroll = ttk.Scrollbar(
            caja, orient="vertical", command=canvas.yview
        )
        canvas.configure(yscrollcommand=barra_scroll.set)
        barra_scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        interior = tk.Frame(canvas, bg=BG)
        ventana = canvas.create_window((0, 0), window=interior, anchor="nw")
        interior.bind(
            "<Configure>",
            lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e, c=canvas, w=ventana: c.itemconfigure(
                w, width=max(1, e.width)
            ),
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind(
                secuencia,
                lambda e, c=canvas: self._rueda_canvas(e, c),
            )
        self._pl_anti_canvas = canvas
        self._pl_anti_interior = interior
        self._pl_anti_ventana = ventana
        self._pl_anti_entradas = []

    def _pl_ocultar_para_enfoque(self) -> None:
        """Tapa las tarjetas y todo lo que no hace falta al editar corpus."""
        for atributo in (
            "_pl_cabecera_meta",
            "_pl_cabecera_notas",
            "_pl_cabecera_observaciones",
            "_pl_barra_revisor",
            "_pl_cabecera_tarjetas",
            "_pl_caja_tarjetas",
            "_pl_aviso",
        ):
            widget = self.__dict__.get(atributo)
            if widget is None:
                continue
            try:
                widget.pack_forget()
            except tk.TclError:
                pass

    def _pl_restaurar_layout_plantilla(self) -> None:
        """Vuelve a mostrar tarjetas y controles en su orden habitual."""
        meta_hdr = self.__dict__.get("_pl_cabecera_meta")
        notas_hdr = self.__dict__.get("_pl_cabecera_notas")
        obs_hdr = self.__dict__.get("_pl_cabecera_observaciones")
        orden_hdr = self.__dict__.get("_pl_cabecera_orden_corpus")
        barra_revisor = self.__dict__.get("_pl_barra_revisor")
        cabecera_tarjetas = self.__dict__.get("_pl_cabecera_tarjetas")
        caja = self.__dict__.get("_pl_caja_tarjetas")
        aviso = self.__dict__.get("_pl_aviso")
        for widget in (meta_hdr, notas_hdr, obs_hdr):
            if widget is None:
                continue
            try:
                destino = orden_hdr or barra_revisor or cabecera_tarjetas
                if destino is not None:
                    widget.pack(side="top", fill="x", before=destino)
                else:
                    widget.pack(side="top", fill="x")
            except tk.TclError:
                pass
        if cabecera_tarjetas is not None:
            try:
                cabecera_tarjetas.pack(side="top", fill="x", pady=(4, 2))
            except tk.TclError:
                pass
        if barra_revisor is not None and cabecera_tarjetas is not None:
            try:
                barra_revisor.pack(
                    side="top", fill="x", pady=(2, 0), before=cabecera_tarjetas
                )
            except tk.TclError:
                pass
        if caja is not None:
            try:
                caja.pack(side="top", fill="both", expand=True)
            except tk.TclError:
                pass
        if aviso is not None:
            try:
                aviso.pack(side="bottom", fill="x", pady=(4, 0))
            except tk.TclError:
                pass

    def _pl_actualizar_enfoque_corpus(self) -> None:
        """Abre Formato/Anti a pantalla completa y tapa las tarjetas detrás."""
        foco = bool(
            self.__dict__.get("_pl_orden_corpus_abierto")
            or self.__dict__.get("_pl_anti_abierto")
        )
        marcos = (
            self.__dict__.get("_pl_marco_orden_corpus"),
            self.__dict__.get("_pl_marco_anti"),
        )
        for marco in marcos:
            if marco is not None:
                try:
                    marco.pack_forget()
                except tk.TclError:
                    pass
        if not foco:
            if self.__dict__.get("_pl_enfoque_activo"):
                self._pl_restaurar_layout_plantilla()
                self._pl_geometria_antes_enfoque = ""
                self._pl_enfoque_activo = False
            return
        if not self.__dict__.get("_pl_enfoque_activo"):
            # No se cambia el tamaño de la ventana: el panel de Plantilla ya
            # tiene su espacio; el formulario ocupa todo ese panel tapando
            # las tarjetas que quedan detrás.
            self._pl_enfoque_activo = True
            self._pl_ocultar_para_enfoque()
        if self.__dict__.get("_pl_orden_corpus_abierto"):
            marco = self.__dict__.get("_pl_marco_orden_corpus")
            if marco is not None:
                try:
                    cabecera_anti = self.__dict__.get("_pl_cabecera_anti")
                    if cabecera_anti is not None:
                        marco.pack(
                            side="top",
                            fill="both",
                            expand=True,
                            pady=(2, 4),
                            before=cabecera_anti,
                        )
                    else:
                        marco.pack(side="top", fill="both", expand=True, pady=(2, 4))
                except tk.TclError:
                    pass
        if self.__dict__.get("_pl_anti_abierto"):
            marco = self.__dict__.get("_pl_marco_anti")
            if marco is not None:
                try:
                    marco.pack(side="top", fill="both", expand=True, pady=(2, 4))
                except tk.TclError:
                    pass

    def _pl_salir_enfoque_corpus(self) -> None:
        """Al cambiar de modo, suelta el foco sin pelear con la geometría."""
        if not self.__dict__.get("_pl_enfoque_activo"):
            return
        self._pl_orden_corpus_abierto = False
        self._pl_anti_abierto = False
        for atributo in ("_pl_marco_orden_corpus", "_pl_marco_anti"):
            marco = self.__dict__.get(atributo)
            if marco is not None:
                try:
                    marco.pack_forget()
                except tk.TclError:
                    pass
        self._pl_restaurar_layout_plantilla()
        self._pl_geometria_antes_enfoque = ""
        self._pl_enfoque_activo = False
        self._pl_actualizar_titulos_corpus()

    def _pl_actualizar_botones_modo_tarjetas(self) -> None:
        modo = self.__dict__.get("_pl_modo_tarjetas", "contenido")
        for nombre, boton in (
            ("contenido", self.__dict__.get("_pl_boton_modo_contenido")),
            ("estructura", self.__dict__.get("_pl_boton_modo_estructura")),
        ):
            if boton is None:
                continue
            activo = nombre == modo
            try:
                boton.configure(
                    bg=ACCENT if activo else BG_HUE,
                    fg="#ffffff" if activo else FG,
                    activebackground=ACCENT if activo else BG_HUE,
                    activeforeground="#ffffff" if activo else FG,
                )
            except tk.TclError:
                pass

    def _pl_cambiar_modo_tarjetas(self, modo: str) -> None:
        """Alterna entre tarjetas de contenido y tarjetas estructurales."""
        if modo not in {"contenido", "estructura"}:
            return
        self._pl_modo_tarjetas = modo
        self._pl_actualizar_botones_modo_tarjetas()
        if modo == "estructura":
            self._pl_anti_abierto = False
            self._pl_orden_corpus_abierto = True
            if not self.__dict__.get("_pl_orden_corpus_entradas"):
                self._pl_orden_corpus_agregar(enfocar=False)
        else:
            self._pl_orden_corpus_abierto = False
            self._pl_anti_abierto = False
        self._pl_actualizar_enfoque_corpus()
        self._pl_actualizar_titulos_corpus()
        self.after(30, self._pl_reubicar)

    def _pl_alternar_orden_corpus(self) -> None:
        marco = self.__dict__.get("_pl_marco_orden_corpus")
        if marco is None:
            return
        if self.__dict__.get("_pl_modo_tarjetas") == "estructura":
            # El botón/encabezado «Volver» de las tarjetas estructurales
            # devuelve al modo contenido con sus tarjetas de siempre.
            self._pl_cambiar_modo_tarjetas("contenido")
            return
        abrir = not self.__dict__.get("_pl_orden_corpus_abierto", False)
        self._pl_orden_corpus_abierto = abrir
        if abrir:
            self._pl_anti_abierto = False
            if not self._pl_orden_corpus_entradas:
                self._pl_orden_corpus_agregar()
        self._pl_actualizar_enfoque_corpus()
        self._pl_actualizar_titulos_corpus()
        self.after(30, self._pl_reubicar)

    def _pl_alternar_anti(self) -> None:
        marco = self.__dict__.get("_pl_marco_anti")
        if marco is None:
            return
        abrir = not self.__dict__.get("_pl_anti_abierto", False)
        if abrir and self.__dict__.get("_pl_modo_tarjetas") == "estructura":
            self._pl_modo_tarjetas = "contenido"
            self._pl_actualizar_botones_modo_tarjetas()
        self._pl_anti_abierto = abrir
        if abrir:
            self._pl_orden_corpus_abierto = False
            if not self._pl_anti_entradas:
                self._pl_anti_agregar()
        self._pl_actualizar_enfoque_corpus()
        self._pl_actualizar_titulos_corpus()
        self.after(30, self._pl_reubicar)

    def _pl_actualizar_titulos_corpus(self) -> None:
        variable = self.__dict__.get("var_pl_orden_corpus_titulo")
        if variable is not None:
            cantidad = len(self._pl_orden_corpus_valores())
            if self.__dict__.get("_pl_modo_tarjetas") == "estructura":
                variable.set(titulo_tarjetas_estructura(cantidad))
            else:
                variable.set(
                    titulo_orden_corpus(
                        self.__dict__.get("_pl_orden_corpus_abierto", False),
                        cantidad,
                    )
                )
        variable = self.__dict__.get("var_pl_anti_titulo")
        if variable is not None:
            cantidad = len(self._pl_anti_valores())
            variable.set(
                titulo_anti_ejemplos(
                    self.__dict__.get("_pl_anti_abierto", False),
                    cantidad,
                )
            )

    def _pl_orden_corpus_reempacar(self) -> None:
        for entrada in self._pl_orden_corpus_entradas:
            try:
                entrada["frame"].pack_forget()
            except tk.TclError:
                pass
        for numero, entrada in enumerate(self._pl_orden_corpus_entradas, 1):
            try:
                entrada["numero"].configure(text=f"{numero}.")
                entrada["frame"].pack(fill="x", pady=(0, 5))
            except tk.TclError:
                pass

    def _pl_orden_corpus_agregar(
        self,
        texto: str = "",
        pertenencia: str = "",
        pagina: object = "",
        nota: str = "",
        indice: int | None = None,
        enfocar: bool = True,
        anti: bool = False,
        nivel: str = "",
    ) -> dict | None:
        interior = self.__dict__.get("_pl_orden_corpus_interior")
        if interior is None:
            return None
        contenedor = tk.Frame(
            interior,
            bg=BG_HUE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        fila = tk.Frame(contenedor, bg=BG)
        fila.pack(fill="x", padx=2, pady=(2, 0))
        numero = tk.Label(
            fila,
            text="",
            width=3,
            anchor="e",
            bg=BG_HUE,
            fg=MUTED,
            font=("DejaVu Sans", 8, "bold"),
        )
        numero.pack(side="left")
        var = tk.StringVar(value=str(texto or ""))
        entry = tk.Entry(
            fila,
            textvariable=var,
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(4, 4))
        acciones = tk.Frame(fila, bg=BG)
        acciones.pack(side="right")
        fila_datos = tk.Frame(contenedor, bg=BG)
        fila_datos.pack(fill="x", padx=2, pady=(2, 2))
        nivel_mostrado = etiqueta_nivel_estructural(nivel)
        var_nivel = tk.StringVar(value=nivel_mostrado)
        label_nivel = tk.Label(
            fila_datos,
            text="nivel:",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7, "bold"),
        )
        label_nivel.pack(side="left", padx=(22, 2))
        combo_nivel = ttk.Combobox(
            fila_datos,
            textvariable=var_nivel,
            values=NIVELES_ESTRUCTURALES_ETIQUETAS,
            state="normal",
            width=18,
        )
        combo_nivel.pack(side="left", padx=(0, 3))
        var_pertenencia = tk.StringVar(value=str(pertenencia or ""))
        combo = ttk.Combobox(
            fila_datos,
            textvariable=var_pertenencia,
            values=PERTENENCIAS_CORPUS,
            state="normal",
            width=9,
        )
        combo.pack(side="left", padx=(0, 3))
        var_pagina = tk.StringVar(
            value="" if pagina is None else str(pagina)
        )
        entrada_pagina = tk.Entry(
            fila_datos,
            textvariable=var_pagina,
            width=3,
            justify="center",
            font=("DejaVu Sans", 8),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
        )
        entrada_pagina.pack(side="left", padx=(0, 3))
        boton_nota = tk.Button(
            fila_datos,
            text="nota ✓" if str(nota or "").strip() else "+ nota",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=MUTED,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            font=("DejaVu Sans", 7),
        )
        boton_nota.pack(side="left", padx=(0, 3))
        var_anti = tk.BooleanVar(value=bool(anti))
        check_anti = tk.Checkbutton(
            fila_datos,
            text="anti",
            variable=var_anti,
            bg=BG,
            fg=MUTED,
            activebackground=BG,
            activeforeground=FG,
            selectcolor="#ffffff",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            font=("DejaVu Sans", 7),
        )
        check_anti.pack(side="left", padx=(0, 2))
        entrada = {
            "frame": contenedor,
            "fila": fila,
            "acciones": acciones,
            "fila_datos": fila_datos,
            "numero": numero,
            "label_nivel": label_nivel,
            "var": var,
            "entry": entry,
            "nivel": var_nivel,
            "combo_nivel": combo_nivel,
            "pertenencia": var_pertenencia,
            "combo": combo,
            "pagina": var_pagina,
            "entry_pagina": entrada_pagina,
            "boton_nota": boton_nota,
            "nota_visible": bool(str(nota or "").strip()),
            "var_anti": var_anti,
            "check_anti": check_anti,
            "anti_row": None,
        }
        for texto_boton, delta in (("↑", -1), ("↓", 1)):
            tk.Button(
                acciones,
                text=texto_boton,
                width=2,
                relief="flat",
                bd=0,
                bg=BG_HUE,
                fg=FG,
                command=lambda e=entrada, d=delta: self._pl_orden_corpus_mover(e, d),
            ).pack(side="left", padx=(0, 2))
        tk.Button(
            acciones,
            text="×",
            width=2,
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            command=lambda e=entrada: self._pl_orden_corpus_quitar(e),
        ).pack(side="left")
        marco_nota = tk.Frame(contenedor, bg=BG)
        label_nota = tk.Label(
            marco_nota,
            text="nota:",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7, "bold"),
        )
        label_nota.pack(side="left", padx=(0, 3))
        nota_texto = tk.Text(
            marco_nota,
            height=2,
            wrap="word",
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=4,
            pady=2,
            undo=True,
            highlightthickness=0,
        )
        if str(nota or ""):
            nota_texto.insert("1.0", str(nota))
        nota_texto.pack(side="left", fill="x", expand=True)
        entrada["marco_nota"] = marco_nota
        entrada["label_nota"] = label_nota
        entrada["nota_texto"] = nota_texto
        if entrada["nota_visible"]:
            marco_nota.pack(fill="x", padx=(24, 4), pady=(0, 3))
        boton_nota.configure(
            command=lambda e=entrada: self._pl_orden_corpus_alternar_nota(e)
        )
        for widget in (entry, entrada_pagina, combo_nivel, combo):
            widget.bind(
                "<KeyRelease>",
                lambda _e: self._pl_actualizar_titulos_corpus(),
                add="+",
            )
        combo_nivel.bind(
            "<<ComboboxSelected>>",
            lambda _e, e=entrada: self._pl_orden_corpus_color_cambio(e),
            add="+",
        )
        combo_nivel.bind(
            "<KeyRelease>",
            lambda _e, e=entrada: self._pl_orden_corpus_color_cambio(e),
            add="+",
        )
        combo.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._pl_actualizar_titulos_corpus(),
            add="+",
        )
        check_anti.configure(
            command=lambda e=entrada: self._pl_orden_corpus_anti_toggle(e)
        )
        entry.bind(
            "<KeyRelease>",
            lambda _e, e=entrada: self._pl_orden_corpus_sincronizar_anti(e),
            add="+",
        )
        nota_texto.bind(
            "<KeyRelease>",
            lambda _e, e=entrada: self._pl_orden_corpus_nota_cambio(e),
            add="+",
        )
        nota_texto.bind(
            "<KeyRelease>",
            lambda _e, e=entrada: self._pl_orden_corpus_sincronizar_anti(e),
            add="+",
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            nota_texto.bind(
                secuencia, lambda e, w=nota_texto: self._rueda_texto(e, w)
            )
        entry.bind(
            "<Return>",
            lambda _e, e=entrada: self._pl_orden_corpus_enter(e),
        )
        if indice is None or indice < 0 or indice > len(self._pl_orden_corpus_entradas):
            self._pl_orden_corpus_entradas.append(entrada)
        else:
            self._pl_orden_corpus_entradas.insert(indice, entrada)
        self._pl_orden_corpus_reempacar()
        self._pl_orden_corpus_aplicar_color(entrada)
        self._pl_actualizar_titulos_corpus()
        if enfocar:
            entry.focus_set()
        return entrada

    def _pl_orden_corpus_color_cambio(self, entrada: dict) -> None:
        self._pl_orden_corpus_aplicar_color(entrada)
        self._pl_actualizar_titulos_corpus()

    def _pl_orden_corpus_aplicar_color(self, entrada: dict) -> None:
        """Pinta la tarjeta con el color de su nivel jerárquico actual."""
        var_nivel = entrada.get("nivel")
        nivel = var_nivel.get() if var_nivel is not None else ""
        fondo, borde, fg_insignia = color_nivel_estructural(nivel)
        asignado = bool(normalizar_nivel_estructural(nivel))
        try:
            contenedor = entrada.get("frame")
            if contenedor is not None:
                contenedor.configure(bg=fondo, highlightbackground=borde)
            for clave in (
                "fila",
                "acciones",
                "fila_datos",
                "marco_nota",
                "label_nivel",
                "label_nota",
                "boton_nota",
                "check_anti",
            ):
                widget = entrada.get(clave)
                if widget is not None:
                    widget.configure(bg=fondo)
            check_anti = entrada.get("check_anti")
            if check_anti is not None:
                check_anti.configure(activebackground=fondo)
            numero = entrada.get("numero")
            if numero is not None:
                numero.configure(
                    bg=borde if asignado else BG_HUE,
                    fg=fg_insignia,
                )
            acciones = entrada.get("acciones")
            botones = acciones.winfo_children() if acciones is not None else []
            for boton in botones:
                if isinstance(boton, tk.Button):
                    boton.configure(bg=fondo)
        except tk.TclError:
            pass

    def _pl_orden_corpus_texto_nota(self, entrada: dict) -> str:
        widget = entrada.get("nota_texto")
        if widget is None:
            return ""
        try:
            return widget.get("1.0", "end-1c")
        except tk.TclError:
            return ""

    def _pl_orden_corpus_nota_cambio(self, entrada: dict) -> None:
        texto = self._pl_orden_corpus_texto_nota(entrada).strip()
        boton = entrada.get("boton_nota")
        if boton is not None:
            try:
                boton.configure(text="nota ✓" if texto else "+ nota")
            except tk.TclError:
                pass

    def _pl_anti_tipo_para_orden(self, entrada: dict) -> str:
        pertenencia = str(entrada.get("pertenencia", entrada["var"]).get() or "").strip().lower()
        if pertenencia in ANTI_TIPOS:
            return pertenencia
        return "otro"

    def _pl_orden_corpus_sincronizar_anti(self, entrada: dict) -> None:
        anti = entrada.get("anti_row")
        if anti is None:
            return
        texto = entrada["var"].get()
        nota = self._pl_orden_corpus_texto_nota(entrada)
        try:
            actual = anti["texto"].get("1.0", "end-1c")
            if actual != texto:
                anti["texto"].delete("1.0", "end")
                anti["texto"].insert("1.0", texto)
        except tk.TclError:
            return
        nota_anti = self._pl_anti_texto_nota(anti)
        if nota_anti != nota:
            try:
                anti["nota_texto"].delete("1.0", "end")
                if nota:
                    anti["nota_texto"].insert("1.0", nota)
                if nota and not anti.get("nota_visible"):
                    anti["marco_nota"].pack(fill="x", padx=(4, 4), pady=(2, 3))
                    anti["nota_visible"] = True
                self._pl_anti_nota_cambio(anti)
            except tk.TclError:
                pass

    def _pl_orden_corpus_anti_toggle(self, entrada: dict) -> None:
        activo = bool(entrada["var_anti"].get())
        if activo:
            if entrada.get("anti_row") is not None:
                return
            anti = self._pl_anti_agregar(
                self._pl_anti_tipo_para_orden(entrada),
                entrada["var"].get(),
                self._pl_orden_corpus_texto_nota(entrada),
                enfocar=False,
            )
            entrada["anti_row"] = anti
            if anti is not None:
                anti["origen_orden"] = entrada
            self._pl_actualizar_titulos_corpus()
            return
        anti = entrada.get("anti_row")
        entrada["anti_row"] = None
        if anti is not None:
            anti["origen_orden"] = None
            self._pl_anti_quitar(anti)

    def _pl_vincular_antis_orden(self) -> None:
        """Reconecta checkboxes anti con filas de Anti-ejemplos tras cargar."""
        usados: set[int] = set()
        for orden in self.__dict__.get("_pl_orden_corpus_entradas") or []:
            if not orden.get("var_anti") or not orden["var_anti"].get():
                continue
            if orden.get("anti_row") is not None:
                continue
            texto = orden["var"].get().strip()
            candidato = next(
                (
                    anti
                    for anti in self.__dict__.get("_pl_anti_entradas") or []
                    if id(anti) not in usados
                    and anti.get("origen_orden") is None
                    and anti["texto"].get("1.0", "end-1c").strip() == texto
                ),
                None,
            )
            if candidato is not None:
                usados.add(id(candidato))
                orden["anti_row"] = candidato
                candidato["origen_orden"] = orden
            else:
                anti = self._pl_anti_agregar(
                    self._pl_anti_tipo_para_orden(orden),
                    texto,
                    self._pl_orden_corpus_texto_nota(orden),
                    enfocar=False,
                )
                orden["anti_row"] = anti
                if anti is not None:
                    anti["origen_orden"] = orden

    def _pl_orden_corpus_alternar_nota(self, entrada: dict) -> None:
        marco = entrada.get("marco_nota")
        if marco is None:
            return
        if entrada.get("nota_visible"):
            try:
                marco.pack_forget()
            except tk.TclError:
                pass
            entrada["nota_visible"] = False
        else:
            try:
                marco.pack(fill="x", padx=(24, 4), pady=(2, 3))
                entrada["nota_texto"].focus_set()
            except tk.TclError:
                pass
            entrada["nota_visible"] = True
        self._pl_orden_corpus_nota_cambio(entrada)

    def _pl_orden_corpus_enter(self, entrada: dict) -> None:
        try:
            indice = self._pl_orden_corpus_entradas.index(entrada)
        except ValueError:
            indice = len(self._pl_orden_corpus_entradas) - 1
        self._pl_orden_corpus_agregar(indice=indice + 1)

    def _pl_orden_corpus_mover(self, entrada: dict, delta: int) -> None:
        try:
            indice = self._pl_orden_corpus_entradas.index(entrada)
        except ValueError:
            return
        destino = indice + delta
        if not 0 <= destino < len(self._pl_orden_corpus_entradas):
            return
        otra = self._pl_orden_corpus_entradas[destino]
        for campo in ("var", "nivel", "pertenencia", "pagina"):
            valor_actual = entrada[campo].get()
            entrada[campo].set(otra[campo].get())
            otra[campo].set(valor_actual)
        nota_actual = self._pl_orden_corpus_texto_nota(entrada)
        nota_otra = self._pl_orden_corpus_texto_nota(otra)
        entrada["nota_texto"].delete("1.0", "end")
        entrada["nota_texto"].insert("1.0", nota_otra)
        otra["nota_texto"].delete("1.0", "end")
        otra["nota_texto"].insert("1.0", nota_actual)
        # El estado anti viaja con la fila movida (var_anti y vínculo).
        anti_a, anti_b = entrada.get("anti_row"), otra.get("anti_row")
        var_a, var_b = entrada["var_anti"].get(), otra["var_anti"].get()
        entrada["var_anti"].set(var_b)
        otra["var_anti"].set(var_a)
        entrada["anti_row"], otra["anti_row"] = anti_b, anti_a
        if anti_b is not None:
            anti_b["origen_orden"] = entrada
        if anti_a is not None:
            anti_a["origen_orden"] = otra
        self._pl_orden_corpus_sincronizar_anti(entrada)
        self._pl_orden_corpus_sincronizar_anti(otra)
        for fila in (entrada, otra):
            tiene = bool(self._pl_orden_corpus_texto_nota(fila).strip())
            marco = fila.get("marco_nota")
            visible = bool(fila.get("nota_visible"))
            if marco is not None:
                try:
                    if tiene and not visible:
                        marco.pack(fill="x", padx=(24, 4), pady=(2, 3))
                        fila["nota_visible"] = True
                    elif not tiene and visible:
                        marco.pack_forget()
                        fila["nota_visible"] = False
                except tk.TclError:
                    pass
            self._pl_orden_corpus_nota_cambio(fila)
            self._pl_orden_corpus_aplicar_color(fila)
        self._pl_actualizar_titulos_corpus()

    def _pl_orden_corpus_quitar(self, entrada: dict) -> None:
        try:
            self._pl_orden_corpus_entradas.remove(entrada)
        except ValueError:
            return
        anti = entrada.get("anti_row")
        entrada["anti_row"] = None
        if anti is not None:
            anti["origen_orden"] = None
            self._pl_anti_quitar(anti)
        try:
            entrada["frame"].destroy()
        except tk.TclError:
            pass
        self._pl_orden_corpus_reempacar()
        self._pl_actualizar_titulos_corpus()

    def _pl_orden_corpus_valores(self) -> list[dict]:
        filas = self.__dict__.get("_pl_orden_corpus_entradas") or []
        return normalizar_orden_corpus(
            [
                {
                    "texto": entrada["var"].get(),
                    "nivel": (entrada.get("nivel") or entrada["var"]).get(),
                    "pertenencia": entrada.get("pertenencia", entrada["var"]).get(),
                    "pagina": entrada.get("pagina", entrada["var"]).get(),
                    "nota": self._pl_orden_corpus_texto_nota(entrada),
                    "anti": bool(
                        entrada.get("var_anti")
                        and entrada["var_anti"].get()
                    ),
                }
                for entrada in filas
            ]
        )

    def _pl_orden_corpus_cargar(self, valores: object) -> None:
        filas = self.__dict__.get("_pl_orden_corpus_entradas")
        if filas is None:
            return
        for entrada in list(filas):
            try:
                entrada["frame"].destroy()
            except tk.TclError:
                pass
        self._pl_orden_corpus_entradas = []
        for valor in normalizar_orden_corpus(valores):
            self._pl_orden_corpus_agregar(
                valor.get("texto", ""),
                valor.get("pertenencia", ""),
                valor.get("pagina", ""),
                valor.get("nota", ""),
                enfocar=False,
                anti=bool(valor.get("anti")),
                nivel=valor.get("nivel", ""),
            )
        self._pl_actualizar_titulos_corpus()

    def _pl_anti_reempacar(self) -> None:
        for entrada in self._pl_anti_entradas:
            try:
                entrada["frame"].pack_forget()
            except tk.TclError:
                pass
        for entrada in self._pl_anti_entradas:
            try:
                entrada["frame"].pack(fill="x", pady=(0, 3))
            except tk.TclError:
                pass

    def _pl_anti_texto_nota(self, entrada: dict) -> str:
        widget = entrada.get("nota_texto")
        if widget is None:
            return ""
        try:
            return widget.get("1.0", "end-1c")
        except tk.TclError:
            return ""

    def _pl_anti_nota_cambio(self, entrada: dict) -> None:
        texto = self._pl_anti_texto_nota(entrada).strip()
        boton = entrada.get("boton_nota")
        if boton is not None:
            try:
                boton.configure(text="nota ✓" if texto else "+ nota")
            except tk.TclError:
                pass

    def _pl_anti_alternar_nota(self, entrada: dict) -> None:
        marco = entrada.get("marco_nota")
        if marco is None:
            return
        if entrada.get("nota_visible"):
            try:
                marco.pack_forget()
            except tk.TclError:
                pass
            entrada["nota_visible"] = False
        else:
            try:
                marco.pack(fill="x", padx=(4, 4), pady=(2, 3))
                entrada["nota_texto"].focus_set()
            except tk.TclError:
                pass
            entrada["nota_visible"] = True
        self._pl_anti_nota_cambio(entrada)

    def _pl_anti_agregar(
        self,
        tipo: str = "cita",
        texto: str = "",
        nota: str = "",
        enfocar: bool = True,
    ) -> dict | None:
        interior = self.__dict__.get("_pl_anti_interior")
        if interior is None:
            return None
        contenedor = tk.Frame(interior, bg=BG)
        fila = tk.Frame(contenedor, bg=BG)
        fila.pack(fill="x")
        var_tipo = tk.StringVar(value=(tipo or "cita").strip() or "otro")
        combo = ttk.Combobox(
            fila,
            textvariable=var_tipo,
            values=ANTI_TIPOS,
            state="normal",
            width=12,
        )
        combo.pack(side="left", anchor="n")
        caja_texto = tk.Text(
            fila,
            height=2,
            wrap="word",
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=4,
            pady=2,
            undo=True,
            highlightthickness=0,
        )
        if texto:
            caja_texto.insert("1.0", texto)
        caja_texto.pack(side="left", fill="x", expand=True, padx=(4, 4))
        entrada = {
            "frame": contenedor,
            "fila": fila,
            "tipo": var_tipo,
            "combo": combo,
            "texto": caja_texto,
            "nota_visible": bool(str(nota or "").strip()),
        }
        derecha = tk.Frame(fila, bg=BG)
        derecha.pack(side="right", anchor="n")
        boton_nota = tk.Button(
            derecha,
            text="nota ✓" if str(nota or "").strip() else "+ nota",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=MUTED,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            cursor="hand2",
            font=("DejaVu Sans", 7),
        )
        boton_nota.pack(side="left", padx=(0, 2))
        tk.Button(
            derecha,
            text="×",
            width=2,
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            command=lambda e=entrada: self._pl_anti_quitar(e),
        ).pack(side="left")
        marco_nota = tk.Frame(contenedor, bg=BG)
        tk.Label(
            marco_nota,
            text="nota (por qué no es):",
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 7),
        ).pack(side="left", padx=(0, 3))
        nota_texto = tk.Text(
            marco_nota,
            height=2,
            wrap="word",
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=4,
            pady=2,
            undo=True,
            highlightthickness=0,
        )
        if str(nota or ""):
            nota_texto.insert("1.0", str(nota))
        nota_texto.pack(side="left", fill="x", expand=True)
        entrada["marco_nota"] = marco_nota
        entrada["nota_texto"] = nota_texto
        entrada["boton_nota"] = boton_nota
        if entrada["nota_visible"]:
            marco_nota.pack(fill="x", padx=(4, 4), pady=(2, 3))
        boton_nota.configure(
            command=lambda e=entrada: self._pl_anti_alternar_nota(e)
        )
        caja_texto.bind(
            "<KeyRelease>",
            lambda _e: self._pl_actualizar_titulos_corpus(),
        )
        nota_texto.bind(
            "<KeyRelease>",
            lambda _e, e=entrada: self._pl_anti_nota_cambio(e),
        )
        combo.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._pl_actualizar_titulos_corpus(),
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            caja_texto.bind(
                secuencia, lambda e, w=caja_texto: self._rueda_texto(e, w)
            )
            nota_texto.bind(
                secuencia, lambda e, w=nota_texto: self._rueda_texto(e, w)
            )
        self._pl_anti_entradas.append(entrada)
        self._pl_anti_reempacar()
        self._pl_actualizar_titulos_corpus()
        if enfocar:
            caja_texto.focus_set()
        return entrada

    def _pl_anti_quitar(self, entrada: dict) -> None:
        try:
            self._pl_anti_entradas.remove(entrada)
        except ValueError:
            return
        origen = entrada.get("origen_orden")
        entrada["origen_orden"] = None
        if origen is not None:
            origen["anti_row"] = None
            var = origen.get("var_anti")
            if var is not None:
                try:
                    var.set(False)
                except tk.TclError:
                    pass
        try:
            entrada["frame"].destroy()
        except tk.TclError:
            pass
        self._pl_anti_reempacar()
        self._pl_actualizar_titulos_corpus()

    def _pl_anti_valores(self) -> list[dict]:
        filas = self.__dict__.get("_pl_anti_entradas") or []
        ejemplos: list[dict] = []
        for entrada in filas:
            try:
                texto = entrada["texto"].get("1.0", "end-1c")
                tipo = entrada["tipo"].get()
            except (AttributeError, tk.TclError):
                continue
            ejemplos.append(
                {
                    "tipo": tipo,
                    "texto": texto,
                    "nota": self._pl_anti_texto_nota(entrada),
                }
            )
        return normalizar_anti_ejemplos(ejemplos)

    def _pl_anti_cargar(self, ejemplos: object) -> None:
        filas = self.__dict__.get("_pl_anti_entradas")
        if filas is None:
            return
        for entrada in list(filas):
            try:
                entrada["frame"].destroy()
            except tk.TclError:
                pass
        self._pl_anti_entradas = []
        for ejemplo in normalizar_anti_ejemplos(ejemplos):
            self._pl_anti_agregar(
                ejemplo.get("tipo", "otro"),
                ejemplo.get("texto", ""),
                ejemplo.get("nota", ""),
                enfocar=False,
            )
        self._pl_actualizar_titulos_corpus()

    # --------------------------------------------------------------- revisor
    def _pl_activar_revisor(self) -> None:
        """Muestra los grupos en la misma columna, sin abrir otra ventana."""
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_revisar()
            return
        self._pl_revisor_activo = True
        for boton in self._pl_botones_riel:
            try:
                boton.configure(state="disabled")
            except tk.TclError:
                pass
        etiqueta = self.__dict__.get("_pl_etiqueta_lista")
        if etiqueta is not None:
            etiqueta.configure(text="REVISOR · TARJETAS POR HALLAZGO")
        self._pl_actualizar_barra_revisor()
        if not self._pl_snapshot:
            self._pl_snapshot = copy.deepcopy(self._pl_tarjetas)
        self._pl_revisar()
        if self._pl_canvas is not None:
            try:
                self._pl_canvas.yview_moveto(0)
            except tk.TclError:
                pass

    def _pl_desactivar_revisor(self) -> None:
        if not self.__dict__.get("_pl_revisor_activo", False):
            return
        self._pl_revisor_activo = False
        for boton in self._pl_botones_riel:
            try:
                boton.configure(state="normal")
            except tk.TclError:
                pass
        etiqueta = self.__dict__.get("_pl_etiqueta_lista")
        if etiqueta is not None:
            etiqueta.configure(text="TARJETAS")
        self._pl_actualizar_barra_revisor()
        self._pl_redibujar()

    def _pl_regenerar_revisor(self) -> None:
        if not self.__dict__.get("_pl_revisor_activo", False):
            self._pl_activar_revisor()
            return
        self._pl_revisar()

    def _pl_actualizar_barra_revisor(self) -> None:
        pendientes, falsos = resumen_revisor(
            self._pl_hallazgos, self._pl_revision
        )
        self.var_pl_revisor_contador.set(
            texto_contador_revisor(pendientes, falsos)
        )
        if self.__dict__.get("_pl_revisor_activo", False):
            self._boton_entrar_revisor.pack_forget()
            self._boton_volver_revisor.pack(side="left", padx=(0, 4))
            self._boton_regenerar_revisor.pack(side="left", padx=(0, 4))
        else:
            self._boton_volver_revisor.pack_forget()
            self._boton_regenerar_revisor.pack_forget()
            self._boton_entrar_revisor.pack(side="left", padx=(0, 4))

    def _pl_paginas(self) -> list[dict] | None:
        """Páginas de ``work/extracted.json`` para comprobar presencia textual."""
        if not self.proyecto:
            return None
        ruta = self._ruta_proyecto() / "work" / "extracted.json"
        if not ruta.is_file():
            return None
        try:
            extraido = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        modulo = cargar_modulo_fiscal()
        if modulo is None:
            return None
        try:
            return modulo.paginas_de_extraido(extraido)
        except Exception:  # noqa: BLE001 - un extraído raro no rompe la consola
            return None

    def _pl_revisar(self, redibujar_siempre: bool = True) -> None:
        """Corre el revisor sobre las tarjetas actuales, sin tocar el JSON.

        ``redibujar_siempre=False`` se usa al editar una tarjeta: si el texto
        no cambió los hallazgos, no se destruye el editor y el cursor sigue
        donde estaba. Si el grupo cambia o desaparece, se redibuja igual.
        """
        if not self.__dict__.get("_pl_revisor_activo", False):
            self._pl_activar_revisor()
            return
        modulo = cargar_modulo_fiscal()
        if modulo is None:
            self._pl_hallazgos = []
            self._pl_snapshot = copy.deepcopy(self._pl_tarjetas)
            self._pl_actualizar_barra_revisor()
            self._pl_redibujar_revisor()
            self._pl_avisar(
                "módulo no disponible: falta engine/fenix_engine/fiscal.py; "
                "el revisor no puede correr todavía.",
                error=True,
            )
            return
        if not self._pl_tarjetas:
            self._pl_hallazgos = []
            self._pl_revision.clear()
            self._pl_snapshot = []
            self._pl_actualizar_barra_revisor()
            self._pl_redibujar_revisor()
            self._pl_avisar("La plantilla está vacía: no hay nada que revisar.")
            return
        self._pl_sincronizar()
        anteriores = list(self._pl_hallazgos)
        antes = copy.deepcopy(self._pl_snapshot or self._pl_tarjetas)
        verdad = self._pl_verdad()
        if not isinstance(verdad, dict):
            self._pl_avisar("No se pudo armar la plantilla para revisar.", error=True)
            return
        paginas = self._pl_paginas()
        try:
            hallazgos = modulo.revisar(verdad, paginas)
        except Exception as exc:  # noqa: BLE001 - el revisor nunca borra nada
            self._pl_avisar(f"No se pudo revisar: {exc}", error=True)
            return
        nuevos = [
            hallazgo for hallazgo in hallazgos if isinstance(hallazgo, dict)
        ]
        justificaciones: dict[str, dict] = {}
        arbitraje = cargar_modulo_arbitraje()
        if arbitraje is not None:
            for hallazgo in nuevos:
                try:
                    justificaciones[clave_revision(hallazgo)] = arbitraje.justificar(
                        hallazgo, verdad, paginas
                    )
                except Exception:  # noqa: BLE001 - la justificación nunca rompe la consola
                    continue
        self._pl_justificaciones = justificaciones
        entradas = corregidas_por_desaparicion(
            anteriores, nuevos, antes, self._pl_tarjetas
        )
        for entrada in entradas:
            if not any(
                actual["clave"] == entrada["clave"]
                for actual in self._pl_corregidas
            ):
                self._pl_corregidas.append(entrada)
                self._pl_corregidas_abierto = True
        purgadas = purgar_corregidas(self._pl_corregidas, nuevos)
        se_purgaron = len(purgadas) != len(self._pl_corregidas)
        self._pl_corregidas = purgadas
        claves_antes = {clave_revision(hallazgo) for hallazgo in anteriores}
        claves_nuevas = {clave_revision(hallazgo) for hallazgo in nuevos}
        self._pl_hallazgos = nuevos
        # Las marcas de falsos positivos no se podan: un grupo puede
        # desaparecer un instante al editar y debe conservar su marca.
        self._pl_snapshot = copy.deepcopy(self._pl_tarjetas)
        self._pl_actualizar_barra_revisor()
        if (
            redibujar_siempre
            or claves_antes != claves_nuevas
            or bool(entradas)
            or se_purgaron
        ):
            self._pl_redibujar_revisor()
        pendientes, falsos = resumen_revisor(
            self._pl_hallazgos, self._pl_revision
        )
        nota = "" if paginas is not None else " · sin texto extraído"
        if not self._pl_hallazgos:
            self._pl_avisar("Revisor: sin pendientes.")
        else:
            self._pl_avisar(
                f"Revisor: {len(self._pl_hallazgos)} grupos · "
                f"{pendientes} pendientes · {falsos} falsos positivos{nota}"
            )

    def _pl_programar_recalculo(self) -> None:
        """Recalcula tras una edición, sin tocar el editor en cada tecla."""
        if not self.__dict__.get("_pl_revisor_activo", False):
            return
        if self._pl_recalculo_id is not None:
            try:
                self.after_cancel(self._pl_recalculo_id)
            except tk.TclError:
                pass
        self._pl_recalculo_id = self.after(350, self._pl_recalcular_revisor)

    def _pl_recalcular_revisor(self) -> None:
        self._pl_recalculo_id = None
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_revisar(redibujar_siempre=False)

    def _pl_redibujar_revisor(self, enfocar: dict | None = None) -> None:
        """Dibuja los grupos de hallazgos en el canvas de las tarjetas."""
        canvas = self._pl_canvas
        if canvas is None:
            return
        self._pl_sincronizar()
        try:
            scroll_previo = canvas.yview()[0]
        except tk.TclError:
            scroll_previo = 0.0
        for item in self._pl_items:
            try:
                canvas.delete(item)
            except tk.TclError:
                pass
        self._pl_items = []
        for datos in self._pl_frames.values():
            try:
                datos["frame"].destroy()
            except tk.TclError:
                pass
        self._pl_frames = {}
        self._pl_revisor_bloques = []
        self._pl_revisor_grupo_y = {}

        arbol = armar_arbol(self._pl_tarjetas)
        sin_ubicar = {_ident(tarjeta) for tarjeta in arbol["sin_ubicar"]}
        ids = ids_nodos(self._pl_tarjetas)
        rutas = rutas_nodos(self._pl_tarjetas)
        etiquetas_id = {
            ids[ident]: etiqueta for ident, etiqueta in rutas if ident in ids
        }
        orden = {
            _ident(tarjeta): posicion
            for posicion, tarjeta in enumerate(
                orden_visible(self._pl_tarjetas, arbol), 1
            )
        }
        por_ident = {_ident(tarjeta): tarjeta for tarjeta in self._pl_tarjetas}
        pendientes, falsos = separar_revisor(
            self._pl_hallazgos, self._pl_revision
        )
        particion = [*pendientes, *falsos]
        self._pl_revisor_falsos_desde = len(pendientes)
        self._pl_revisor_reparto = repartir_tarjetas(
            particion, self._pl_tarjetas
        )

        if not pendientes:
            self._pl_bloque_texto(
                canvas,
                "Sin pendientes",
                "No hay hallazgos pendientes. «Volver a tarjetas» restaura "
                "la lista normal.",
            )
        else:
            for indice, hallazgo in enumerate(pendientes):
                self._pl_render_grupo(
                    canvas,
                    indice,
                    hallazgo,
                    self._pl_revisor_reparto[indice],
                    False,
                    orden,
                    por_ident,
                    sin_ubicar,
                    rutas,
                    etiquetas_id,
                )
        if falsos:
            self._pl_bloque_falsos(canvas, len(falsos))
            if self._pl_falsos_abierto:
                for desplazamiento, hallazgo in enumerate(falsos):
                    indice = len(pendientes) + desplazamiento
                    self._pl_render_grupo(
                        canvas,
                        indice,
                        hallazgo,
                        self._pl_revisor_reparto[indice],
                        True,
                        orden,
                        por_ident,
                        sin_ubicar,
                        rutas,
                        etiquetas_id,
                    )
        if self._pl_corregidas:
            self._pl_bloque_corregidas(canvas)
        self._enlazar_rueda_canvas(canvas, canvas)
        self._pl_reubicar_revisor()
        self._pl_restaurar_scroll(scroll_previo, enfocar)

    def _pl_render_grupo(
        self,
        canvas: tk.Canvas,
        indice: int,
        hallazgo: dict,
        reparto: dict,
        falso: bool,
        orden: dict[int, int],
        por_ident: dict[int, dict],
        sin_ubicar: set[int],
        rutas: list[tuple[int, str]],
        etiquetas_id: dict[str, str],
    ) -> None:
        cabecera = self._pl_cabecera_grupo(
            canvas, indice, hallazgo, falso
        )
        self._pl_anadir_bloque(
            canvas, cabecera, grupo=indice, tipo="grupo"
        )
        for ident in reparto["mostrar"]:
            tarjeta = por_ident.get(ident)
            if tarjeta is None:
                continue
            self._pl_crear_tarjeta(
                canvas,
                orden.get(ident, 1),
                tarjeta,
                sin_ubicar,
                rutas,
                etiquetas_id,
                revisor=True,
            )
            datos = self._pl_frames.get(ident)
            if datos is not None:
                self._pl_anadir_bloque(
                    canvas,
                    datos["frame"],
                    item=datos["item"],
                    sangria=8,
                    grupo=indice,
                    ident=ident,
                )
        for referencia in reparto["referencias"]:
            self._pl_bloque_referencia(canvas, referencia, indice)
        self._pl_bloques_sin_tarjeta(canvas, hallazgo)
        if hallazgo.get("codigo") == "no_aparece_en_documento":
            self._pl_bloques_documento(canvas, hallazgo)

    def _pl_anadir_bloque(
        self,
        canvas: tk.Canvas,
        frame: tk.Frame,
        item: int | None = None,
        sangria: int = 0,
        grupo: int | None = None,
        tipo: str = "",
        ident: int | None = None,
    ) -> None:
        if item is None:
            item = canvas.create_window((0, 0), window=frame, anchor="nw")
            self._pl_items.append(item)
        self._pl_revisor_bloques.append(
            {
                "frame": frame,
                "item": item,
                "sangria": sangria,
                "grupo": grupo,
                "tipo": tipo,
                "ident": ident,
            }
        )

    def _pl_reubicar_revisor(self) -> None:
        canvas = self._pl_canvas
        if canvas is None:
            return
        self.update_idletasks()
        ancho = max(1, canvas.winfo_width())
        y = 0
        for bloque in self._pl_revisor_bloques:
            frame = bloque["frame"]
            item = bloque["item"]
            sangria = bloque["sangria"]
            alto = max(1, frame.winfo_reqheight())
            try:
                canvas.coords(item, sangria, y)
                canvas.itemconfigure(item, width=max(1, ancho - sangria - 8))
            except tk.TclError:
                continue
            bloque["y"] = y
            bloque["alto"] = alto
            if bloque.get("tipo") == "grupo" and bloque.get("grupo") is not None:
                self._pl_revisor_grupo_y[bloque["grupo"]] = y
            ident = bloque.get("ident")
            datos = self._pl_frames.get(ident) if ident is not None else None
            if datos is not None:
                datos["y"] = y
                datos["alto"] = alto
            y += alto + 6
        self._pl_alto_total = max(y, 1)
        try:
            canvas.configure(
                scrollregion=(0, 0, ancho, self._pl_alto_total)
            )
        except tk.TclError:
            pass

    def _pl_cabecera_grupo(
        self,
        canvas: tk.Canvas,
        indice: int,
        hallazgo: dict,
        falso: bool = False,
    ) -> tk.Frame:
        clave = clave_revision(hallazgo)
        severidad = str(hallazgo.get("severidad") or "").lower()
        colores = {"alta": "#a34a4a", "media": "#9a6a1f", "baja": MUTED}
        if falso:
            numero = indice - self._pl_revisor_falsos_desde + 1
            prefijo = f"FALSO POSITIVO {numero}"
            color = MUTED
            boton = "Restaurar"
            accion = self._pl_restaurar_falso
        else:
            prefijo = f"GRUPO {indice + 1}"
            color = colores.get(severidad, MUTED)
            boton = "falso positivo"
            accion = self._pl_marcar_falso_positivo
        frame = tk.Frame(
            canvas,
            bg=BG_HUE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        fila = tk.Frame(frame, bg=BG_HUE)
        fila.pack(fill="x", padx=6, pady=(4, 1))
        tk.Label(
            fila,
            text=(
                f"{prefijo} · {severidad.upper() or '—'} · "
                f"{hallazgo.get('codigo') or '—'}"
            ),
            bg=BG_HUE,
            fg=color,
            anchor="w",
            font=("DejaVu Sans", 8, "bold"),
        ).pack(side="left")
        tk.Label(
            fila,
            text=contexto_hallazgo(hallazgo, self._pl_tarjetas),
            bg=BG_HUE,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(side="left", padx=(6, 0))
        tk.Button(
            fila,
            text=boton,
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=ACCENT if falso else MUTED,
            activebackground=BG_ROW,
            cursor="hand2",
            font=("DejaVu Sans", 7),
            command=lambda c=clave, m=accion: m(c),
        ).pack(side="right")
        tk.Label(
            frame,
            text=str(hallazgo.get("mensaje") or ""),
            bg=BG_HUE,
            fg=MUTED if falso else FG,
            anchor="w",
            justify="left",
            wraplength=360,
            font=("DejaVu Sans", 8),
        ).pack(fill="x", padx=6, pady=(0, 4))
        justificacion = (self.__dict__.get("_pl_justificaciones") or {}).get(clave)
        if isinstance(justificacion, dict):
            doc = justificacion.get("evidencia_documento") or {}
            ubicacion = ""
            if doc.get("pagina") is not None:
                ubicacion = f" · documento pág. {doc.get('pagina')}"
                if doc.get("linea") is not None:
                    ubicacion += f" línea {doc.get('linea')}"
            veredicto = str(justificacion.get("veredicto_determinista") or "")
            texto_just = (
                f"Por qué: {justificacion.get('motivo') or ''} "
                f"[{veredicto}{ubicacion}]"
            ).strip()
            tk.Label(
                frame,
                text=texto_just[:500],
                bg=BG_HUE,
                fg=MUTED,
                anchor="w",
                justify="left",
                wraplength=360,
                font=("DejaVu Sans", 7),
            ).pack(fill="x", padx=6, pady=(0, 4))
        return frame

    def _pl_bloque_falsos(self, canvas: tk.Canvas, total: int) -> None:
        flecha = "▾" if self._pl_falsos_abierto else "▸"
        frame = tk.Frame(
            canvas,
            bg=BG_HUE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        tk.Button(
            frame,
            text=f"{flecha} Falsos positivos ({total})",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 8, "bold"),
            command=self._pl_alternar_falsos,
        ).pack(fill="x", padx=4, pady=4)
        self._pl_anadir_bloque(canvas, frame, tipo="falsos")

    def _pl_alternar_falsos(self) -> None:
        self._pl_falsos_abierto = not self._pl_falsos_abierto
        self._pl_redibujar_revisor()

    def _pl_bloque_corregidas(self, canvas: tk.Canvas) -> None:
        flecha = "▾" if self._pl_corregidas_abierto else "▸"
        frame = tk.Frame(
            canvas,
            bg=BG_HUE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        tk.Button(
            frame,
            text=f"{flecha} YA CORREGIDAS ({len(self._pl_corregidas)})",
            relief="flat",
            bd=0,
            bg=BG_HUE,
            fg=FG,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            anchor="w",
            cursor="hand2",
            font=("DejaVu Sans", 8, "bold"),
            command=self._pl_alternar_corregidas,
        ).pack(fill="x", padx=4, pady=4)
        self._pl_anadir_bloque(canvas, frame, tipo="corregidas")
        if not self._pl_corregidas_abierto:
            return
        for entrada in self._pl_corregidas:
            self._pl_bloque_corregida(canvas, entrada)

    def _pl_alternar_corregidas(self) -> None:
        self._pl_corregidas_abierto = not self._pl_corregidas_abierto
        self._pl_redibujar_revisor()

    def _pl_bloque_corregida(
        self, canvas: tk.Canvas, entrada: dict
    ) -> None:
        hallazgo = entrada.get("hallazgo") or {}
        clave = str(entrada.get("clave") or "")
        severidad = str(hallazgo.get("severidad") or "").lower()
        colores = {"alta": "#a34a4a", "media": "#9a6a1f", "baja": MUTED}
        frame = tk.Frame(
            canvas,
            bg=BG_ROW,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        fila = tk.Frame(frame, bg=BG_ROW)
        fila.pack(fill="x", padx=6, pady=(4, 1))
        tk.Label(
            fila,
            text=(
                f"CORREGIDO · {severidad.upper() or '—'} · "
                f"{hallazgo.get('codigo') or '—'}"
            ),
            bg=BG_ROW,
            fg=colores.get(severidad, MUTED),
            anchor="w",
            font=("DejaVu Sans", 8, "bold"),
        ).pack(side="left")
        tarjetas_contexto = list(self._pl_tarjetas)
        presentes = {_ident(tarjeta) for tarjeta in tarjetas_contexto}
        for tarjeta in entrada.get("tarjetas") or []:
            if not tarjeta.get("presente") and tarjeta.get("ident") not in presentes:
                tarjetas_contexto.append(tarjeta.get("tarjeta") or {})
        tk.Label(
            fila,
            text=contexto_hallazgo(hallazgo, tarjetas_contexto),
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(side="left", padx=(6, 0))
        ausentes = [
            tarjeta
            for tarjeta in entrada.get("tarjetas") or []
            if not tarjeta.get("presente")
        ]
        if ausentes:
            tk.Button(
                fila,
                text="Restaurar",
                relief="flat",
                bd=0,
                bg=BG_HUE,
                fg=FG,
                activebackground=ACCENT,
                activeforeground="#ffffff",
                cursor="hand2",
                font=("DejaVu Sans", 7, "bold"),
                command=lambda c=clave: self._pl_restaurar_corregida(c),
            ).pack(side="right")
        tk.Label(
            frame,
            text=str(hallazgo.get("mensaje") or ""),
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            justify="left",
            wraplength=360,
            font=("DejaVu Sans", 8),
        ).pack(fill="x", padx=6, pady=(0, 4))
        self._pl_anadir_bloque(canvas, frame, sangria=8)
        for tarjeta in entrada.get("tarjetas") or []:
            presente = bool(tarjeta.get("presente"))
            actual = tarjeta.get("actual") if presente else None
            antes = tarjeta.get("tarjeta") or {}
            datos = actual or antes
            editada = bool(
                presente
                and actual is not None
                and any(
                    actual.get(campo) != antes.get(campo)
                    for campo in (
                        "texto",
                        "categoria",
                        "tipo",
                        "padre",
                        "pertenece_a",
                    )
                )
            )
            if not presente:
                estado = "eliminada"
            elif editada:
                estado = "presente · editada"
            else:
                estado = "presente"
            ruta_padre = str(tarjeta.get("ruta_padre") or "raíz")
            posicion = int(tarjeta.get("posicion", 0)) + 1
            self._pl_bloque_texto(
                canvas,
                (
                    f"Tarjeta {estado} · padre {ruta_padre} · "
                    f"posición {posicion}"
                ),
                str(datos.get("texto") or ""),
                sangria=16,
            )

    def _pl_restaurar_corregida(self, clave: str) -> None:
        entrada = next(
            (
                actual
                for actual in self._pl_corregidas
                if actual.get("clave") == clave
            ),
            None,
        )
        if entrada is None:
            return
        ausentes = [
            tarjeta
            for tarjeta in entrada.get("tarjetas") or []
            if not tarjeta.get("presente")
        ]
        restaurar_corregidas(self._pl_tarjetas, ausentes)
        self._pl_corregidas = [
            actual
            for actual in self._pl_corregidas
            if actual.get("clave") != clave
        ]
        self._pl_revisar()

    def _pl_bloque_referencia(
        self, canvas: tk.Canvas, referencia: dict, grupo_actual: int
    ) -> None:
        frame = tk.Frame(
            canvas,
            bg=BG_ROW,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        fila = tk.Frame(frame, bg=BG_ROW)
        fila.pack(fill="x", padx=6, pady=(4, 1))
        destino = int(referencia.get("grupo", grupo_actual))
        desde = self._pl_revisor_falsos_desde
        es_falso_destino = destino >= desde
        destino_texto = (
            f"el falso positivo {destino - desde + 1}"
            if es_falso_destino
            else f"el grupo {destino + 1}"
        )
        tk.Label(
            fila,
            text=f"Tarjeta ya mostrada en {destino_texto}",
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 7, "bold"),
        ).pack(side="left")
        if destino != grupo_actual:
            tk.Button(
                fila,
                text=(
                    "ver en falso positivo"
                    if es_falso_destino
                    else "ver en grupo"
                ),
                relief="flat",
                bd=0,
                bg=BG_HUE,
                fg=FG,
                activebackground=ACCENT,
                activeforeground="#ffffff",
                cursor="hand2",
                font=("DejaVu Sans", 7),
                command=lambda d=destino: self._pl_ir_a_grupo(d),
            ).pack(side="right")
        texto = str(referencia.get("texto") or "")
        lineas = max(1, texto.count("\n") + 1)
        caja = tk.Text(
            frame,
            height=max(2, lineas),
            wrap="word",
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=5,
            pady=2,
            highlightthickness=0,
        )
        caja.insert("1.0", texto or "—")
        caja.configure(state="disabled")
        caja.pack(fill="x", padx=6, pady=(0, 6))
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            caja.bind(
                secuencia, lambda e, c=canvas: self._rueda_canvas(e, c)
            )
        self._pl_anadir_bloque(canvas, frame, sangria=8, grupo=grupo_actual)

    def _pl_bloques_sin_tarjeta(
        self, canvas: tk.Canvas, hallazgo: dict
    ) -> None:
        items = hallazgo.get("items") or []
        total = len(items)
        for posicion, item in enumerate(items, 1):
            if not isinstance(item, dict):
                continue
            if tarjetas_del_hallazgo({"items": [item]}, self._pl_tarjetas):
                continue
            etiqueta = (
                f"Ítem {posicion} de {total} · {item.get('tipo') or '—'} · "
                f"{item.get('contexto') or '—'} · {pagina_item(item)}"
            )
            self._pl_bloque_texto(
                canvas, etiqueta, str(item.get("texto") or "")
            )

    def _pl_bloques_documento(
        self, canvas: tk.Canvas, hallazgo: dict
    ) -> None:
        buscado = str(hallazgo.get("buscado") or "")
        encontrado = str(hallazgo.get("en_documento") or "")
        if buscado:
            self._pl_bloque_texto(canvas, "Buscado en la plantilla", buscado)
        if encontrado:
            pagina = hallazgo.get("pagina", -1)
            etiqueta = (
                etiqueta_pagina(pagina + 1)
                if isinstance(pagina, int) and pagina >= 0
                else "sin página"
            )
            self._pl_bloque_texto(
                canvas,
                f"En el documento · {etiqueta}",
                encontrado,
            )

    def _pl_bloque_texto(
        self, canvas: tk.Canvas, titulo: str, texto: str, sangria: int = 8
    ) -> None:
        frame = tk.Frame(
            canvas,
            bg=BG_ROW,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        tk.Label(
            frame,
            text=titulo,
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            justify="left",
            wraplength=360,
            font=("DejaVu Sans", 7, "bold"),
        ).pack(fill="x", padx=6, pady=(4, 1))
        lineas = max(1, texto.count("\n") + 1)
        caja = tk.Text(
            frame,
            height=max(2, lineas),
            wrap="word",
            font=("DejaVu Sans", 9),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=5,
            pady=2,
            highlightthickness=0,
        )
        caja.insert("1.0", texto or "—")
        caja.configure(state="disabled")
        caja.pack(fill="x", padx=6, pady=(0, 6))
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            caja.bind(
                secuencia, lambda e, c=canvas: self._rueda_canvas(e, c)
            )
        self._pl_anadir_bloque(canvas, frame, sangria=sangria)

    def _pl_marcar_falso_positivo(self, clave: str) -> None:
        """Saca el grupo de pendientes y lo manda a «Falsos positivos»."""
        self._pl_revision.add(clave)
        self._pl_falsos_abierto = True
        self._pl_actualizar_barra_revisor()
        self._pl_redibujar_revisor()

    def _pl_restaurar_falso(self, clave: str) -> None:
        """Devuelve el grupo de «Falsos positivos» a pendientes."""
        self._pl_revision.discard(clave)
        self._pl_actualizar_barra_revisor()
        self._pl_redibujar_revisor()

    def _pl_ir_a_grupo(self, indice: int) -> None:
        canvas = self._pl_canvas
        if canvas is None or self._pl_alto_total <= 0:
            return
        y = self._pl_revisor_grupo_y.get(indice)
        if y is None:
            return
        try:
            canvas.yview_moveto(max(0.0, min(1.0, (y - 8) / self._pl_alto_total)))
        except tk.TclError:
            pass

    def _plantilla_al_mostrar(self) -> None:
        if self._pl_listo:
            self._pl_contar()
            self.after(30, self._pl_reubicar)
            return
        self._pl_listo = True
        plantilla = ruta_verdad(self.proyecto)
        borrador = self._pl_borrador()
        fuente = fuente_plantilla(plantilla, borrador)
        if fuente is not None and fuente != plantilla:
            # Borrador posterior a la plantilla (o único): trabajo sin guardar.
            self._pl_cargar_de(fuente, silencioso=True)
            self._pl_avisar(
                "Se recuperó el borrador automático. Revisá y guardá para fijarlo."
            )
        elif fuente is not None:
            self._pl_cargar(silencioso=True)
        self._pl_contar()
        self.after(30, self._pl_reubicar)

    def _pl_reiniciar(self) -> None:
        """Al cambiar de documento la plantilla es otra: no se arrastra la previa."""
        for cerrar in (
            self._pl_cerrar_metadatos,
            self._pl_cerrar_notas,
            self._pl_cerrar_observaciones,
        ):
            try:
                cerrar()
            except tk.TclError:
                pass
        self._pl_tarjetas = []
        self._pl_ident = 0
        self._pl_activa = None
        self._pl_listo = False
        self._pl_validacion = validacion_vacia(origen_plantilla_entorno())
        for widget in self._pl_metadatos.values():
            try:
                widget.delete("1.0", "end")
            except tk.TclError:
                pass
        self._cerrar_visor_sistema()
        self._visor_documento = None
        self._pl_nota_visor = ""
        self.var_pl_formato.set(FORMATOS_UNIDAD[0])
        widget_obs = self.__dict__.get("_pl_observaciones")
        if widget_obs is not None:
            try:
                widget_obs.delete("1.0", "end")
            except tk.TclError:
                pass
        if self.__dict__.get("var_pl_observaciones_titulo") is not None:
            self.var_pl_observaciones_titulo.set(
                titulo_observaciones(self.__dict__.get("_pl_observaciones_abierto", False))
            )
        self._pl_orden_corpus_cargar([])
        self._pl_anti_cargar([])
        self._pl_actualizar_titulos_corpus()
        # El revisor es de este documento: no se arrastran hallazgos ni marcas.
        self._pl_hallazgos = []
        self._pl_revision = set()
        self._pl_revisor_reparto = []
        self._pl_revisor_bloques = []
        self._pl_revisor_grupo_y = {}
        self._pl_revisor_activo = False
        self._pl_corregidas = []
        self._pl_corregidas_abierto = False
        self._pl_falsos_abierto = False
        self._pl_snapshot = []
        self._pl_recalculo_id = None
        self._pl_revisor_falsos_desde = 0
        for boton in self.__dict__.get("_pl_botones_riel", []):
            try:
                boton.configure(state="normal")
            except tk.TclError:
                pass
        etiqueta = self.__dict__.get("_pl_etiqueta_lista")
        if etiqueta is not None:
            etiqueta.configure(text="TARJETAS")
        if self.__dict__.get("var_pl_revisor_contador") is not None:
            self._pl_actualizar_barra_revisor()
        self._pl_actualizar_titulo_metadatos()
        self._pl_avisar("")
        if self._pl_canvas is not None:
            self._pl_redibujar()
        self._pl_actualizar_estado_visible()

    def _pl_avisar(self, texto: str, error: bool = False) -> None:
        """Mensaje de la plantilla; en rojo cuando impide guardar o abrir."""
        self.var_plantilla_estado.set(texto)
        aviso = self.__dict__.get("_pl_aviso")
        if aviso is not None:
            try:
                aviso.configure(fg="#a34a4a" if error else MUTED)
            except tk.TclError:
                pass

    def _pl_agregar(self, tipo: str) -> None:
        if tipo == "estructura":
            self._pl_ident += 1
            tarjeta = nueva_tarjeta("estructura", self._pl_ident, "", "")
            self._pl_tarjetas.append(tarjeta)
            ids_nodos(self._pl_tarjetas)
            self._pl_avisar(f"+ estructura ({self._pl_ident})")
            self._pl_mostrar(tarjeta)
            return
        destino = destino_tarjeta(self._pl_tarjetas, tipo)
        if destino is None:
            faltante = "una unidad" if tipo == "punto" else "un punto"
            self._pl_avisar(
                f"Para agregar un {tipo} primero hace falta {faltante}.", error=True
            )
            return
        self._pl_ident += 1
        categoria = ""
        padre: int | str | None = None
        refs: list[str] = []
        if tipo == "unidad":
            categoria = self.var_pl_formato.get() or TIPOS_UNIDAD[0]
        elif tipo == "cita":
            # La cita nace sin pertenencia: la usuaria decide después con
            # «Pertenece a». No hereda de la tarjeta activa ni del último nodo.
            categoria = CATEGORIAS_CITA[0]
            refs = []
        elif tipo == "punto":
            padre = _ultimo_por_tipo(self._pl_tarjetas, ("unidad",))
        elif tipo == "subpunto":
            padre = _ultimo_por_tipo(self._pl_tarjetas, ("punto",))
        categoria_estructura = ""
        if tipo == "unidad":
            categoria_estructura = "TÍTULO"
        # Puntos/subpuntos ya no nacen como SUBTÍTULO: un cuerpo narrativo
        # puede ser BLOQUE DE TEXTO NARRATIVO y la humana elige el nivel.
        tarjeta = nueva_tarjeta(
            tipo,
            self._pl_ident,
            "",
            categoria,
            padre=padre,
            categoria_estructura=categoria_estructura,
        )
        if tipo == "cita":
            asignar_pertenece(self._pl_tarjetas, tarjeta, refs)
        self._pl_tarjetas.append(tarjeta)
        if tipo != "cita":
            ids_nodos(self._pl_tarjetas)
        if tipo == "cita":
            resumen = resumen_etiquetas(
                dict(rutas_por_id(self._pl_tarjetas)), refs
            )
            self._pl_avisar(f"+ cita · Pertenece a: {resumen}")
        else:
            self._pl_avisar(f"+ {tipo} · {destino}" if destino != "raiz" else f"+ {tipo}")
        self._pl_mostrar(tarjeta)

    def _pl_marcar_activa(self, tarjeta: dict) -> None:
        """Marca la tarjeta como activa y resalta su borde, sin redibujar."""
        ident = tarjeta.get("ident")
        if self.__dict__.get("_pl_activa") == ident:
            return
        self._pl_activa = ident
        por_ident = {_ident(t): t for t in self._pl_tarjetas}
        for actual, datos in self._pl_frames.items():
            try:
                if actual == ident:
                    borde = ACCENT
                elif por_ident.get(actual, {}).get("revisada"):
                    borde = "#7cc49b"
                else:
                    borde = BORDER
                datos["frame"].configure(highlightbackground=borde)
            except tk.TclError:
                pass

    def _pl_marcar_revisada(self, tarjeta: dict, revisada: bool) -> None:
        """Marca/desmarca la tarjeta como revisada por la humana."""
        if revisada:
            tarjeta["revisada"] = True
        else:
            tarjeta.pop("revisada", None)
        datos = self.__dict__.get("_pl_frames", {}).get(_ident(tarjeta))
        if datos is not None:
            actual = self.__dict__.get("_pl_activa") == _ident(tarjeta)
            borde = ACCENT if actual else ("#7cc49b" if revisada else BORDER)
            try:
                datos["frame"].configure(highlightbackground=borde)
                for hijo in datos["frame"].winfo_children():
                    if isinstance(hijo, tk.Frame) and hijo.winfo_children():
                        for nieto in hijo.winfo_children():
                            if isinstance(nieto, tk.Checkbutton) and str(
                                nieto.cget("text")
                            ) == "revisada":
                                nieto.configure(
                                    fg="#155c39" if revisada else MUTED
                                )
            except tk.TclError:
                pass
        self._pl_avisar(
            f"tarjeta {_ident(tarjeta)} · "
            + ("revisada" if revisada else "sin marcar como revisada")
        )
        if self.__dict__.get("var_pl_conteo") is not None:
            self._pl_contar()

    def _pl_descendientes(self, ident: object) -> set[int]:
        """Idents de la tarjeta y todo lo que cuelga de ella (citas incluidas)."""
        return descendientes_tarjetas(self._pl_tarjetas, ident)

    def _pl_fin_subarbol(self, tarjeta: dict) -> int:
        """Índice donde insertar un hijo: justo después de su subárbol."""
        ids = self._pl_descendientes(tarjeta.get("ident"))
        indices = [
            indice
            for indice, actual in enumerate(self._pl_tarjetas)
            if actual.get("ident") in ids
        ]
        return max(indices) + 1 if indices else len(self._pl_tarjetas)

    def _pl_agregar_hijo(self, tarjeta: dict) -> None:
        """Crea un nodo hijo con el tipo heredado del padre (editable)."""
        if tarjeta.get("tipo") == "cita":
            return
        self._pl_ident += 1
        if tarjeta.get("tipo") == "estructura":
            cat_padre = _texto_limpio(tarjeta.get("categoria_estructura"))
            cat_hijo = (
                "SUBTÍTULO"
                if clave_categoria(cat_padre) == "titulo"
                else cat_padre
            )
            hijo = nueva_tarjeta(
                "estructura",
                self._pl_ident,
                "",
                "",
                padre=tarjeta.get("ident"),
                categoria_estructura=cat_hijo,
            )
        else:
            categoria = tipo_hijo_sugerido(tipo_efectivo(tarjeta))
            hijo = nueva_tarjeta(
                "nodo", self._pl_ident, "", categoria, padre=tarjeta.get("ident")
            )
        self._pl_tarjetas.insert(self._pl_fin_subarbol(tarjeta), hijo)
        ids_nodos(self._pl_tarjetas)
        self._pl_avisar(
            f"+ {_tipo_visible(hijo)} como hijo de la tarjeta {tarjeta.get('ident')}"
        )
        self._pl_mostrar(hijo)

    def _pl_agregar_padre(self, tarjeta: dict) -> None:
        """Nodo por encima de la tarjeta: padre directo, abuelo, bisabuelo…

        Se ofrece un menú con todos los niveles posibles; con un solo nivel se
        crea sin preguntar. El nodo nuevo ocupa ese nivel y conserva los
        ancestros que estaban por encima.
        """
        if tarjeta.get("tipo") == "cita":
            return
        niveles = niveles_padre(self._pl_tarjetas, tarjeta)
        if not niveles:
            self._pl_avisar("no se puede crear un padre para esta tarjeta", error=True)
            return
        if len(niveles) == 1:
            self._pl_crear_padre(tarjeta, niveles[0])
            return
        menu = tk.Menu(self, tearoff=0)
        for nivel in niveles:
            menu.add_command(
                label=nombre_nivel_padre(nivel),
                command=lambda n=nivel, t=tarjeta: self._pl_crear_padre(t, n),
            )
        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            menu.grab_release()

    def _pl_crear_padre(self, tarjeta: dict, nivel: int) -> None:
        """Inserta el nodo nuevo en el nivel de ancestro elegido."""
        self._pl_ident += 1
        nuevo = insertar_padre(self._pl_tarjetas, tarjeta, nivel, self._pl_ident)
        if nuevo is None:
            self._pl_avisar(
                f"no hay un ancestro en el nivel {nivel} para esta tarjeta",
                error=True,
            )
            return
        self._pl_avisar(
            f"+ {_texto_limpio(nuevo.get('categoria')) or 'nodo'} "
            f"en el nivel {nivel} sobre la tarjeta {tarjeta.get('ident')}"
        )
        ids_nodos(self._pl_tarjetas)
        self._pl_mostrar(nuevo)

    def _pl_agregar_hermano(self, tarjeta: dict) -> None:
        """Crea una tarjeta del mismo tipo efectivo y mismo padre.

        Se inserta justo después del subárbol del original, así el hermano no
        se mete entre la tarjeta y sus hijos. Si el original es una cita, la
        nueva tarjeta hereda también la categoría y los nodos de pertenencia.
        """
        tipo = tarjeta.get("tipo") if tarjeta.get("tipo") in TIPOS_TARJETA else "nodo"
        categoria = _texto_limpio(tarjeta.get("categoria"))
        if tipo == "cita":
            categoria = categoria if categoria in CATEGORIAS_CITA else CATEGORIAS_CITA[0]
        self._pl_ident += 1
        hermana = nueva_tarjeta(
            str(tipo),
            self._pl_ident,
            "",
            categoria,
            padre=tarjeta.get("padre"),
            categoria_estructura=_texto_limpio(
                tarjeta.get("categoria_estructura")
            ),
        )
        if tipo == "cita":
            # «Hermano» es la excepción explícita: misma categoría, mismo
            # padre y la misma pertenencia que la cita original.
            hermana["pertenece_a"] = referencias_cita(tarjeta)
        elif "pertenece_a" in tarjeta:
            hermana["pertenece_a"] = list(tarjeta.get("pertenece_a") or [])
        self._pl_tarjetas.insert(self._pl_fin_subarbol(tarjeta), hermana)
        if tipo != "cita":
            ids_nodos(self._pl_tarjetas)
        self._pl_avisar(f"+ hermano de la tarjeta {tarjeta.get('ident')}")
        self._pl_mostrar(hermana)

    def _pl_agregar_tio(self, tarjeta: dict) -> None:
        """Hermano del padre de la tarjeta (el «tío»).

        Sirve para abrir la unidad siguiente sin salir del bloque: se crea una
        tarjeta del mismo tipo y categoría que el padre, colgada del abuelo y
        después de todo el subárbol del padre.
        """
        if tarjeta.get("tipo") == "cita":
            return
        padre_id = tarjeta.get("padre")
        padre = next(
            (otra for otra in self._pl_tarjetas if otra.get("ident") == padre_id),
            None,
        )
        if padre is None:
            self._pl_avisar(
                "La tarjeta no tiene padre: no hay tío que crear.", error=True
            )
            return
        tipo = padre.get("tipo") if padre.get("tipo") in TIPOS_TARJETA else "nodo"
        categoria = _texto_limpio(padre.get("categoria"))
        self._pl_ident += 1
        tio = nueva_tarjeta(
            str(tipo),
            self._pl_ident,
            "",
            categoria,
            padre=padre.get("padre"),
            categoria_estructura=_texto_limpio(
                padre.get("categoria_estructura")
            ),
        )
        self._pl_tarjetas.insert(self._pl_fin_subarbol(padre), tio)
        ids_nodos(self._pl_tarjetas)
        self._pl_avisar(f"+ tío de {tarjeta.get('ident')} (hermano de {padre_id})")
        self._pl_mostrar(tio)

    def _pl_abrir_nota(self, boton: tk.Button, editor: tk.Text) -> None:
        """Muestra el editor completo de la nota al pulsar el resumen."""
        try:
            boton.pack_forget()
            editor.pack(fill="x", pady=(2, 0))
            editor.focus_set()
            editor.see("1.0")
            self.after(10, self._pl_reubicar)
        except tk.TclError:
            pass

    def _pl_nota(
        self, tarjeta: dict, editor: tk.Text, boton: tk.Button | None = None
    ) -> None:
        """Autoguarda la nota en la tarjeta, sin redibujar ni mover nada."""
        try:
            nota = editor.get("1.0", "end-1c")
        except tk.TclError:
            return
        if nota.strip():
            tarjeta["nota"] = nota
            if boton is not None:
                try:
                    boton.configure(text=f"nota: {resumen_nota(nota)}")
                except tk.TclError:
                    pass
        else:
            tarjeta.pop("nota", None)
            if boton is not None:
                try:
                    boton.configure(text="+ nota")
                except tk.TclError:
                    pass

    def _pl_texto(self, tarjeta: dict, editor: tk.Text) -> None:
        tarjeta["texto"] = editor.get("1.0", "end-1c")
        lineas = tarjeta["texto"].count("\n") + 1
        alto = max(2, lineas if self.__dict__.get("_pl_revisor_activo", False) else min(9, lineas))
        try:
            if int(editor.cget("height")) != alto:
                editor.configure(height=alto)
                self._pl_reubicar()
        except (tk.TclError, ValueError):
            pass
        self._pl_contar()
        self._pl_programar_recalculo()

    def _pl_categoria(
        self, tarjeta: dict, valor: str, *, registrar: bool = False
    ) -> None:
        limpio = _texto_limpio(valor)
        tarjeta["categoria"] = limpio
        if registrar and limpio and tarjeta.get("tipo") != "cita":
            registrar_categoria(limpio, "contenido")
        self._pl_avisar("")
        self._pl_programar_recalculo()

    def _pl_categoria_estructura(
        self, tarjeta: dict, valor: str, *, registrar: bool = False
    ) -> None:
        limpio = _texto_limpio(valor)
        if limpio:
            tarjeta["categoria_estructura"] = limpio
        else:
            tarjeta.pop("categoria_estructura", None)
        if registrar and limpio:
            registrar_categoria(limpio, "estructura")
        self._pl_avisar("")
        self._pl_programar_recalculo()

    def _pl_marcar_anti(self, tarjeta: dict, activo: bool) -> None:
        if activo:
            tarjeta["anti"] = True
            if not _texto_limpio(tarjeta.get("anti_tipo")):
                tarjeta["anti_tipo"] = (
                    "cita"
                    if tarjeta.get("tipo") == "cita"
                    else _texto_limpio(tarjeta.get("categoria")) or "otro"
                )
        else:
            tarjeta.pop("anti", None)
            tarjeta.pop("anti_tipo", None)
        self._pl_programar_recalculo()

    def _pl_anti_tipo(self, tarjeta: dict, valor: str) -> None:
        limpio = _texto_limpio(valor)
        if limpio:
            tarjeta["anti_tipo"] = limpio
        else:
            tarjeta.pop("anti_tipo", None)
        self._pl_programar_recalculo()

    def _pl_registrar_categorias(self) -> None:
        for tarjeta in self._pl_tarjetas:
            if tarjeta.get("tipo") == "cita":
                continue
            contenido = _texto_limpio(tarjeta.get("categoria"))
            if contenido:
                registrar_categoria(contenido, "contenido")
            estructura = _texto_limpio(tarjeta.get("categoria_estructura"))
            if estructura:
                registrar_categoria(estructura, "estructura")

    def _pl_pertenece(
        self,
        tarjeta: dict,
        etiqueta: str,
        valores: dict[str, int | str],
    ) -> None:
        """Cuelga la tarjeta de otra rama desde el desplegable «Pertenece a».

        En un nodo mueve su rama con todo el subárbol; si el destino cae dentro
        de ese subárbol se rechaza para no armar un ciclo. En una cita deja una
        sola referencia (la tarjeta usa el selector múltiple).
        """
        if etiqueta not in valores:
            return
        destino = valores[etiqueta]
        if tarjeta.get("tipo") == "cita":
            destino_id = _padre_ident(destino)
            mapa = ids_nodos(self._pl_tarjetas)
            refs = [mapa[destino_id]] if destino_id in mapa else []
            asignar_pertenece(self._pl_tarjetas, tarjeta, refs)
            self._pl_avisar(f"cita {tarjeta.get('ident')} → {etiqueta}")
            self.after(10, lambda t=tarjeta: self._pl_mostrar(t))
            self._pl_programar_recalculo()
            return
        motivo = mover_a_rama(self._pl_tarjetas, tarjeta, destino)
        if motivo:
            self._pl_avisar(
                f"no se movió la tarjeta {tarjeta.get('ident')}: {motivo}",
                error=True,
            )
            # El combobox quedó mostrando el destino rechazado: redibujar lo
            # devuelve al valor real de la tarjeta.
            self.after(10, self._pl_redibujar)
            return
        self._pl_avisar(f"tarjeta {tarjeta.get('ident')} → {etiqueta}")
        # El combobox que disparó el evento se destruye al redibujar: se
        # difiere para no romper el manejador de Tk.
        self.after(10, lambda t=tarjeta: self._pl_mostrar(t))
        self._pl_programar_recalculo()

    def _pl_elegir_pertenece(self, tarjeta: dict) -> None:
        """Selector múltiple de nodos para una cita: casillas + general.

        La selección conserva el orden en que se marcaron los nodos: es el
        orden de ``pertenece_a`` y decide bajo qué nodo se dibuja la cita.
        """
        if tarjeta.get("tipo") != "cita":
            return
        etiquetas = rutas_por_id(self._pl_tarjetas)
        estado = {"seleccion": referencias_cita(tarjeta)}
        ventana = tk.Toplevel(self)
        ventana.title("Pertenece a")
        ventana.transient(self)
        marco = tk.Frame(ventana)
        marco.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        caja = tk.Canvas(marco, height=320, highlightthickness=0)
        barra = ttk.Scrollbar(marco, orient="vertical", command=caja.yview)
        caja.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        caja.pack(side="left", fill="both", expand=True)
        lista = tk.Frame(caja)
        caja.create_window((0, 0), window=lista, anchor="nw")
        lista.bind(
            "<Configure>",
            lambda _e: caja.configure(scrollregion=caja.bbox("all")),
        )
        variables: dict[str, tk.BooleanVar] = {}
        var_general = tk.BooleanVar(value=not estado["seleccion"])

        def alternar(id_nodo: str, variable: tk.BooleanVar) -> None:
            estado["seleccion"] = alternar_pertenece(
                estado["seleccion"], id_nodo
            )
            variable.set(id_nodo in estado["seleccion"])
            if estado["seleccion"]:
                var_general.set(False)

        for id_nodo, etiqueta in etiquetas:
            variable = tk.BooleanVar(value=id_nodo in estado["seleccion"])
            variables[id_nodo] = variable
            tk.Checkbutton(
                lista,
                text=etiqueta,
                variable=variable,
                anchor="w",
                command=lambda n=id_nodo, v=variable: alternar(n, v),
            ).pack(fill="x")
        tk.Checkbutton(
            lista,
            text="bibliografía general",
            variable=var_general,
            anchor="w",
            command=lambda: self._pl_solo_general(estado, variables, var_general),
        ).pack(fill="x", pady=(6, 0))

        botones = tk.Frame(ventana)
        botones.pack(fill="x", padx=10, pady=(0, 10))

        def aceptar() -> None:
            refs = [] if var_general.get() else list(estado["seleccion"])
            asignar_pertenece(self._pl_tarjetas, tarjeta, refs)
            ventana.destroy()
            self._pl_mostrar(tarjeta)
            self._pl_programar_recalculo()

        tk.Button(botones, text="Cancelar", command=ventana.destroy).pack(side="right")
        tk.Button(botones, text="Aceptar", command=aceptar).pack(
            side="right", padx=(0, 6)
        )
        try:
            ventana.grab_set()
        except tk.TclError:
            pass

    def _pl_solo_general(
        self,
        estado: dict,
        variables: dict[str, tk.BooleanVar],
        var_general: tk.BooleanVar,
    ) -> None:
        """«bibliografía general» destilda todos los nodos de la cita."""
        if not var_general.get():
            return
        estado["seleccion"] = []
        for variable in variables.values():
            variable.set(False)

    def _pl_mover(self, tarjeta: dict, paso: int) -> None:
        """↑/↓: mueve la tarjeta con todo su subárbol, sin desarmarlo."""
        nuevo = mover_tarjeta(self._pl_tarjetas, tarjeta.get("ident"), paso)
        if [_ident(actual) for actual in nuevo] == [
            _ident(actual) for actual in self._pl_tarjetas
        ]:
            return
        self._pl_tarjetas = nuevo
        # Redibuja dejando la tarjeta movida a la vista.
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_revisar()
        else:
            self._pl_mostrar(tarjeta)

    def _pl_borrar(self, tarjeta: dict) -> None:
        ids = self._pl_descendientes(tarjeta.get("ident"))
        if not ids:
            return
        borradas = sum(1 for t in self._pl_tarjetas if t.get("ident") in ids)
        self._pl_tarjetas = [
            actual for actual in self._pl_tarjetas if actual.get("ident") not in ids
        ]
        if self.__dict__.get("_pl_activa") in ids:
            self._pl_activa = None
        detalle = f" y {borradas - 1} que colgaban" if borradas > 1 else ""
        self._pl_avisar(f"borrada la tarjeta {tarjeta.get('ident')}{detalle}")
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_revisar()
        else:
            self._pl_redibujar()

    def _pl_sincronizar(self) -> None:
        """Todo el texto tipeado vive en las tarjetas antes de redibujar/guardar."""
        for tarjeta in self._pl_tarjetas:
            datos = self._pl_frames.get(tarjeta.get("ident"))
            if datos is None:
                continue
            try:
                tarjeta["texto"] = datos["editor"].get("1.0", "end-1c")
            except tk.TclError:
                pass
            nota_editor = datos.get("nota_editor")
            if nota_editor is not None:
                try:
                    nota = nota_editor.get("1.0", "end-1c")
                except tk.TclError:
                    continue
                if nota.strip():
                    tarjeta["nota"] = nota
                else:
                    tarjeta.pop("nota", None)

    def _pl_redibujar(self, enfocar: dict | None = None) -> None:
        canvas = self._pl_canvas
        if canvas is None:
            return
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_redibujar_revisor(enfocar)
            return
        self._pl_sincronizar()
        try:
            scroll_previo = canvas.yview()[0]
        except tk.TclError:
            scroll_previo = 0.0
        for item in self._pl_items:
            try:
                canvas.delete(item)
            except tk.TclError:
                pass
        self._pl_items = []
        for datos in self._pl_frames.values():
            try:
                datos["frame"].destroy()
            except tk.TclError:
                pass
        self._pl_frames = {}
        arbol = armar_arbol(self._pl_tarjetas)
        self._pl_prof = profundidad_tarjetas(arbol)
        sin_ubicar = {_ident(tarjeta) for tarjeta in arbol["sin_ubicar"]}
        # Una sola lista de rutas de nodos para todos los desplegables.
        ids = ids_nodos(self._pl_tarjetas)
        rutas = rutas_nodos(self._pl_tarjetas)
        etiquetas_id = {
            ids[ident]: etiqueta for ident, etiqueta in rutas if ident in ids
        }
        visibles = orden_visible(self._pl_tarjetas, arbol)
        self._pl_orden = [_ident(tarjeta) for tarjeta in visibles]
        for orden, tarjeta in enumerate(visibles, 1):
            self._pl_crear_tarjeta(
                canvas, orden, tarjeta, sin_ubicar, rutas, etiquetas_id
            )
        self._enlazar_rueda_canvas(self._pl_canvas, self._pl_canvas)
        self._pl_contar()
        self._pl_reubicar()
        self._pl_restaurar_scroll(scroll_previo, enfocar)
        if enfocar is None:
            # Sin tarjeta nueva (mover, borrar): el foco vuelve a la activa.
            self._pl_enfocar_activa()

    def _pl_enfocar_activa(self) -> None:
        """Devuelve el foco al editor de la tarjeta activa tras redibujar."""
        ident = self.__dict__.get("_pl_activa")
        datos = self._pl_frames.get(ident) if ident is not None else None
        if datos is None:
            return
        try:
            datos["editor"].focus_set()
        except tk.TclError:
            pass

    def _pl_actualizar_tarjetas_existentes(
        self,
        ident_nueva: int,
        sin_ubicar: set[int],
        rutas: list[tuple[int, str]],
        etiquetas_id: dict[str, str],
        por_ident: dict[int, dict],
    ) -> None:
        """Refresca sólo textos/opciones de tarjetas vivas, sin recrearlas.

        Se usa al insertar una tarjeta nueva: los widgets existentes conservan
        su editor, su foco y su contenido; únicamente se corrige el número de
        orden, la ruta de «Pertenece a» y las opciones que ahora incluyen a la
        tarjeta nueva.
        """
        for orden, ident in enumerate(self.__dict__.get("_pl_orden", []), 1):
            datos = self._pl_frames.get(ident)
            if datos is None or ident == ident_nueva:
                continue
            tarjeta = por_ident.get(ident)
            if tarjeta is None:
                continue
            etiqueta = datos.get("titulo_label")
            if etiqueta is not None:
                try:
                    etiqueta.configure(
                        text=titulo_tarjeta_plantilla(
                            orden, tarjeta, ident, sin_ubicar, etiquetas_id
                        )
                    )
                except tk.TclError:
                    pass
            boton_pertenece = datos.get("boton_pertenece")
            if boton_pertenece is not None:
                try:
                    boton_pertenece.configure(
                        text="Pertenece a: "
                        + resumen_etiquetas(
                            etiquetas_id, referencias_cita(tarjeta)
                        )
                    )
                except tk.TclError:
                    pass
            selector_padre = datos.get("selector_padre")
            variable_padre = datos.get("variable_padre")
            if selector_padre is not None and variable_padre is not None:
                opciones = opciones_pertenece(
                    self._pl_tarjetas, tarjeta, rutas
                )
                try:
                    selector_padre.configure(
                        values=[etiqueta for _valor, etiqueta in opciones]
                    )
                    variable_padre.set(
                        etiqueta_pertenece(tarjeta, opciones)
                    )
                except tk.TclError:
                    pass
            try:
                datos["frame"].configure(highlightbackground=BORDER)
            except tk.TclError:
                pass

    def _pl_anadir_tarjeta_visible(self, tarjeta: dict) -> bool:
        """Crea sólo la tarjeta nueva y reubica las existentes sin destruirlas.

        Devuelve True si completó la inserción incremental; False obliga a un
        redibujado completo (por ejemplo si falta algún frame o está activo el
        revisor). Es la ruta normal al agregar una tarjeta con los botones.
        """
        canvas = self.__dict__.get("_pl_canvas")
        if canvas is None or self.__dict__.get("_pl_revisor_activo", False):
            return False
        ident = _ident(tarjeta)
        if ident in self._pl_frames:
            return False
        if not any(_ident(actual) == ident for actual in self._pl_tarjetas):
            return False
        visibles = orden_visible(self._pl_tarjetas)
        if any(
            _ident(actual) != ident
            and _ident(actual) not in self._pl_frames
            for actual in visibles
        ):
            return False
        try:
            scroll_previo = canvas.yview()[0]
        except tk.TclError:
            scroll_previo = 0.0
        arbol = armar_arbol(self._pl_tarjetas)
        self._pl_prof = profundidad_tarjetas(arbol)
        sin_ubicar = {_ident(actual) for actual in arbol["sin_ubicar"]}
        ids = ids_nodos(self._pl_tarjetas)
        rutas = rutas_nodos(self._pl_tarjetas)
        etiquetas_id = {
            ids[otro]: etiqueta for otro, etiqueta in rutas if otro in ids
        }
        self._pl_orden = [_ident(actual) for actual in visibles]
        posicion = self._pl_orden.index(ident)
        self._pl_crear_tarjeta(
            canvas,
            posicion + 1,
            tarjeta,
            sin_ubicar,
            rutas,
            etiquetas_id,
        )
        datos = self._pl_frames.get(ident)
        if datos is None:
            return False
        por_ident = {_ident(actual): actual for actual in visibles}
        self._pl_actualizar_tarjetas_existentes(
            ident, sin_ubicar, rutas, etiquetas_id, por_ident
        )
        self._enlazar_rueda_canvas(datos["frame"], canvas)
        self._pl_contar()
        self._pl_reubicar()
        self._pl_restaurar_scroll(scroll_previo, tarjeta)
        return True

    def _pl_mostrar(self, tarjeta: dict) -> None:
        """Muestra la tarjeta nueva sin recrear las anteriores.

        Si la tarjeta ya existía (mover, cambiar pertenencia) o el estado no
        permite inserción incremental, cae al redibujado completo. Al crear una
        tarjeta, sólo se construye su widget y se reubican los existentes.
        """
        ident = tarjeta.get("ident")
        self._pl_activa = ident
        if ident is not None and self._pl_anadir_tarjeta_visible(tarjeta):
            datos = self._pl_frames.get(ident)
            if datos is not None:
                try:
                    datos["editor"].focus_set()
                    datos["editor"].see("1.0")
                except tk.TclError:
                    pass
            return
        self._pl_redibujar(tarjeta)
        datos = self._pl_frames.get(ident)
        if datos is not None:
            try:
                datos["editor"].focus_set()
                datos["editor"].see("1.0")
            except tk.TclError:
                pass

    def _pl_restaurar_scroll(
        self, previo: float, tarjeta: dict | None = None
    ) -> None:
        """Vuelve a la posición previa y, si hay tarjeta nueva, la hace visible."""
        canvas = self._pl_canvas
        if canvas is None:
            return
        self.update_idletasks()
        datos = self._pl_frames.get(tarjeta.get("ident")) if tarjeta else None
        fraccion = scroll_tras_redibujar(
            previo,
            self._pl_alto_total,
            canvas.winfo_height(),
            datos.get("y") if datos else None,
            datos.get("alto", 0) if datos else 0,
            MARGEN_SCROLL_NUEVA if datos else 0.0,
        )
        try:
            canvas.yview_moveto(fraccion)
        except tk.TclError:
            pass

    def _pl_crear_tarjeta(
        self,
        canvas: tk.Canvas,
        orden: int,
        tarjeta: dict,
        sin_ubicar: set[int],
        rutas: list[tuple[int, str]] | None = None,
        etiquetas_id: dict[str, str] | None = None,
        revisor: bool = False,
    ) -> None:
        ident = tarjeta.get("ident")
        activa = ident == self.__dict__.get("_pl_activa")
        frame = tk.Frame(
            canvas,
            bg=BG_ROW,
            highlightthickness=2,
            highlightbackground=(
                ACCENT
                if activa
                else ("#7cc49b" if tarjeta.get("revisada") else BORDER)
            ),
        )
        cabecera = tk.Frame(frame, bg=BG_ROW)
        cabecera.pack(fill="x", padx=8, pady=(6, 2))
        tipo = tarjeta.get("tipo")
        tipo_libre = _texto_limpio(tarjeta.get("categoria"))
        titulo = titulo_tarjeta_plantilla(
            orden, tarjeta, ident, sin_ubicar, etiquetas_id, revisor=revisor
        )
        etiqueta = tk.Label(
            cabecera,
            text=titulo,
            bg=BG_ROW,
            fg="#a34a4a" if ident in sin_ubicar else MUTED,
            anchor="w",
            font=("DejaVu Sans", 9, "bold"),
        )
        etiqueta.pack(side="left")
        for widget in (frame, cabecera, etiqueta):
            widget.bind(
                "<Button-1>", lambda _e, t=tarjeta: self._pl_marcar_activa(t)
            )
        for texto, paso in (("borrar", 0), ("↓", 1), ("↑", -1)):
            tk.Button(
                cabecera,
                text=texto,
                relief="flat",
                bd=0,
                bg=BG_ROW,
                fg=MUTED,
                activebackground=BG_HUE,
                cursor="hand2",
                font=("DejaVu Sans", 8),
                command=(
                    (lambda t=tarjeta: self._pl_borrar(t))
                    if paso == 0
                    else (lambda t=tarjeta, p=paso: self._pl_mover(t, p))
                ),
            ).pack(side="right", padx=(6, 0))
        var_revisada = tk.BooleanVar(value=bool(tarjeta.get("revisada")))
        tk.Checkbutton(
            cabecera,
            text="revisada",
            variable=var_revisada,
            bg=BG_ROW,
            fg="#155c39" if tarjeta.get("revisada") else MUTED,
            activebackground=BG_ROW,
            activeforeground="#155c39",
            selectcolor="#ffffff",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            font=("DejaVu Sans", 8, "bold"),
            command=lambda t=tarjeta, v=var_revisada: self._pl_marcar_revisada(
                t, bool(v.get())
            ),
        ).pack(side="right", padx=(0, 4))
        # Relaciones en su propia fila; la nota también se crea desde aquí,
        # pero vive en la sección global de notas (no se duplica texto).
        if not revisor:
            fila_rel = tk.Frame(frame, bg=BG_ROW)
            fila_rel.pack(fill="x", padx=8, pady=(0, 2))
            if tipo == "cita":
                relaciones = [("hermano", self._pl_agregar_hermano)]
            elif tipo == "estructura":
                relaciones = [
                    ("hijo", self._pl_agregar_hijo),
                    ("padre", self._pl_agregar_padre),
                ]
                if tarjeta.get("padre") is not None:
                    relaciones.append(("tío", self._pl_agregar_tio))
                relaciones.append(("hermano", self._pl_agregar_hermano))
            else:
                relaciones = [
                    ("hijo", self._pl_agregar_hijo),
                    ("padre", self._pl_agregar_padre),
                ]
                if tarjeta.get("padre") is not None:
                    relaciones.append(("tío", self._pl_agregar_tio))
                relaciones.append(("hermano", self._pl_agregar_hermano))
            relaciones.append(("nota", self._pl_agregar_nota))
            for texto, accion in relaciones:
                tk.Button(
                    fila_rel,
                    text=texto,
                    relief="flat",
                    bd=0,
                    bg=BG_ROW,
                    fg=MUTED,
                    activebackground=BG_HUE,
                    cursor="hand2",
                    font=("DejaVu Sans", 8),
                    command=lambda t=tarjeta, a=accion: a(t),
                ).pack(side="left", padx=(0, 6))
        # Categorías: contenido y estructura (doble categoría en unidad, punto,
        # subpunto y nodo). La cita conserva su selector propio.
        if tipo in ("unidad", "punto", "subpunto", "nodo"):
            defecto = tipo_libre or {
                "unidad": "unidad",
                "punto": "punto",
                "subpunto": "subpunto",
            }.get(tipo, "")
            variable = tk.StringVar(value=defecto)
            fila_categoria = tk.Frame(frame, bg=BG_ROW)
            fila_categoria.pack(fill="x", padx=8, pady=(0, 2))
            selector = ttk.Combobox(
                fila_categoria,
                textvariable=variable,
                values=etiquetas_categoria("contenido"),
                width=22,
            )
            selector.pack(side="left")
            selector.bind(
                "<<ComboboxSelected>>",
                lambda _e, t=tarjeta, v=variable: self._pl_categoria(
                    t, v.get(), registrar=True
                ),
            )
            selector.bind(
                "<KeyRelease>",
                lambda _e, t=tarjeta, v=variable: self._pl_categoria(
                    t, v.get(), registrar=False
                ),
            )
            selector.bind(
                "<FocusOut>",
                lambda _e, t=tarjeta, v=variable: self._pl_categoria(
                    t, v.get(), registrar=True
                ),
            )
            selector.bind(
                "<Return>",
                lambda _e, t=tarjeta, v=variable: self._pl_categoria(
                    t, v.get(), registrar=True
                ),
            )
        elif tipo == "cita":
            defecto = tarjeta.get("categoria") or CATEGORIAS_CITA[0]
            variable = tk.StringVar(value=defecto)
            fila_categoria = tk.Frame(frame, bg=BG_ROW)
            fila_categoria.pack(fill="x", padx=8, pady=(0, 2))
            selector = ttk.Combobox(
                fila_categoria,
                textvariable=variable,
                values=CATEGORIAS_CITA,
                state="readonly",
                width=18,
            )
            selector.pack(anchor="w")
            selector.bind(
                "<<ComboboxSelected>>",
                lambda _e, t=tarjeta, v=variable: self._pl_categoria(
                    t, v.get(), registrar=False
                ),
            )
        if tipo in ("unidad", "punto", "subpunto", "nodo", "estructura"):
            estructura_actual = _texto_limpio(
                tarjeta.get("categoria_estructura")
            )
            var_est = tk.StringVar(value=estructura_actual)
            fila_est = tk.Frame(frame, bg=BG_ROW)
            fila_est.pack(fill="x", padx=8, pady=(0, 2))
            tk.Label(
                fila_est,
                text="estructura",
                bg=BG_ROW,
                fg=MUTED,
                font=("DejaVu Sans", 8),
            ).pack(side="left", padx=(0, 4))
            combo_est = ttk.Combobox(
                fila_est,
                textvariable=var_est,
                values=etiquetas_categoria("estructura"),
                width=26,
            )
            combo_est.pack(side="left", fill="x", expand=True)
            combo_est.bind(
                "<<ComboboxSelected>>",
                lambda _e, t=tarjeta, v=var_est: self._pl_categoria_estructura(
                    t, v.get(), registrar=True
                ),
            )
            combo_est.bind(
                "<KeyRelease>",
                lambda _e, t=tarjeta, v=var_est: self._pl_categoria_estructura(
                    t, v.get(), registrar=False
                ),
            )
            combo_est.bind(
                "<FocusOut>",
                lambda _e, t=tarjeta, v=var_est: self._pl_categoria_estructura(
                    t, v.get(), registrar=True
                ),
            )
            combo_est.bind(
                "<Return>",
                lambda _e, t=tarjeta, v=var_est: self._pl_categoria_estructura(
                    t, v.get(), registrar=True
                ),
            )
        # Marca anti en la misma tarjeta, con el tipo que NO es.
        if not revisor:
            fila_anti = tk.Frame(frame, bg=BG_ROW)
            fila_anti.pack(fill="x", padx=8, pady=(0, 2))
            var_anti = tk.BooleanVar(value=bool(tarjeta.get("anti")))
            check_anti = tk.Checkbutton(
                fila_anti,
                text="anti: no es",
                variable=var_anti,
                bg=BG_ROW,
                fg=MUTED,
                activebackground=BG_ROW,
                activeforeground=FG,
                selectcolor="#ffffff",
                highlightthickness=0,
                bd=0,
                cursor="hand2",
                font=("DejaVu Sans", 8),
                command=lambda t=tarjeta, v=var_anti: self._pl_marcar_anti(
                    t, bool(v.get())
                ),
            )
            check_anti.pack(side="left")
            valores_anti = list(ANTI_TIPOS)
            for extra in etiquetas_categoria("contenido"):
                if extra not in valores_anti:
                    valores_anti.append(extra)
            anti_defecto = _texto_limpio(tarjeta.get("anti_tipo"))
            if not anti_defecto and tarjeta.get("anti"):
                anti_defecto = (
                    "cita"
                    if tipo == "cita"
                    else _texto_limpio(tarjeta.get("categoria"))
                    or "otro"
                )
            var_anti_tipo = tk.StringVar(value=anti_defecto)
            combo_anti = ttk.Combobox(
                fila_anti,
                textvariable=var_anti_tipo,
                values=valores_anti,
                width=18,
            )
            combo_anti.pack(side="left", padx=(6, 0))
            combo_anti.bind(
                "<<ComboboxSelected>>",
                lambda _e, t=tarjeta, v=var_anti_tipo: self._pl_anti_tipo(
                    t, v.get()
                ),
            )
            combo_anti.bind(
                "<KeyRelease>",
                lambda _e, t=tarjeta, v=var_anti_tipo: self._pl_anti_tipo(
                    t, v.get()
                ),
            )
            combo_anti.bind(
                "<FocusOut>",
                lambda _e, t=tarjeta, v=var_anti_tipo: self._pl_anti_tipo(
                    t, v.get()
                ),
            )
        # «Pertenece a» en toda tarjeta.
        fila_pertenece = tk.Frame(frame, bg=BG_ROW)
        fila_pertenece.pack(fill="x", padx=8, pady=(0, 2))
        boton_pertenece = None
        selector_padre = None
        variable_padre = None
        if tipo == "cita":
            resumen = resumen_etiquetas(
                etiquetas_id or {}, referencias_cita(tarjeta)
            )
            boton_pertenece = tk.Button(
                fila_pertenece,
                text=f"Pertenece a: {resumen}",
                relief="flat",
                bd=0,
                bg=BG_HUE,
                fg=FG,
                activebackground=ACCENT,
                activeforeground="#ffffff",
                cursor="hand2",
                anchor="w",
                font=("DejaVu Sans", 8),
                command=lambda t=tarjeta: self._pl_elegir_pertenece(t),
            )
            boton_pertenece.pack(side="left", fill="x", expand=True)
        else:
            opciones = opciones_pertenece(self._pl_tarjetas, tarjeta, rutas)
            tk.Label(
                fila_pertenece,
                text="Pertenece a",
                bg=BG_ROW,
                fg=MUTED,
                font=("DejaVu Sans", 8),
            ).pack(side="left", padx=(0, 4))
            etiquetas = [etiqueta for _valor, etiqueta in opciones]
            valores = {etiqueta: valor for valor, etiqueta in opciones}
            variable_padre = tk.StringVar(
                value=etiqueta_pertenece(tarjeta, opciones)
            )
            selector_padre = ttk.Combobox(
                fila_pertenece,
                textvariable=variable_padre,
                values=etiquetas,
                state="readonly",
                width=34,
            )
            selector_padre.pack(side="left", fill="x", expand=True)
            selector_padre.bind(
                "<<ComboboxSelected>>",
                lambda _e, t=tarjeta, v=variable_padre, m=valores: (
                    self._pl_pertenece(t, v.get(), m)
                ),
            )
        editor = tk.Text(
            frame,
            height=2,
            wrap="word",
            font=("DejaVu Sans", 10),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=6,
            pady=3,
            undo=True,
            highlightthickness=0,
        )
        texto_tarjeta = tarjeta.get("texto") or ""
        editor.insert("1.0", texto_tarjeta)
        lineas = texto_tarjeta.count("\n") + 1
        alto = max(2, lineas if revisor else min(9, lineas))
        editor.configure(height=alto)
        editor.pack(fill="x", padx=8, pady=(0, 8))
        editor.mark_set("insert", "1.0")
        editor.see("1.0")
        editor.bind(
            "<KeyRelease>", lambda _e, t=tarjeta, w=editor: self._pl_texto(t, w)
        )
        editor.bind(
            "<Button-1>", lambda _e, t=tarjeta: self._pl_marcar_activa(t)
        )
        editor.bind(
            "<FocusIn>", lambda _e, t=tarjeta: self._pl_marcar_activa(t)
        )
        editor.bind(
            "<<Paste>>",
            lambda _e, t=tarjeta, w=editor: self.after(10, lambda: self._pl_texto(t, w)),
        )
        editor.bind(
            "<<Cut>>",
            lambda _e, t=tarjeta, w=editor: self.after(10, lambda: self._pl_texto(t, w)),
        )
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            editor.bind(secuencia, lambda e, w=editor: self._rueda_texto(e, w))
        item = canvas.create_window((0, 0), window=frame, anchor="nw")
        self._pl_items.append(item)
        self._pl_frames[ident] = {
            "frame": frame,
            "item": item,
            "editor": editor,
            "titulo_label": etiqueta,
            "boton_pertenece": boton_pertenece,
            "selector_padre": selector_padre,
            "variable_padre": variable_padre,
        }

    def _pl_reubicar(self) -> None:
        if self.__dict__.get("_pl_revisor_activo", False):
            self._pl_reubicar_revisor()
            return
        canvas = self._pl_canvas
        if canvas is None:
            return
        self.update_idletasks()
        ancho = max(1, canvas.winfo_width())
        y = 0
        # Se recorre el orden del último redibujado: coincide con los frames
        # vivos y no vuelve a armar el árbol en cada <Configure>.
        for ident in self.__dict__.get("_pl_orden", []):
            datos = self._pl_frames.get(ident)
            if datos is None:
                continue
            sangria = 6 + 26 * self._pl_prof.get(ident, 0)
            alto = max(1, datos["frame"].winfo_reqheight())
            canvas.coords(datos["item"], sangria, y)
            canvas.itemconfigure(
                datos["item"], width=max(1, ancho - sangria - 10)
            )
            # Se guarda la geometría calculada: el widget embebido se mueve
            # con el scroll y su winfo_y no sirve para ubicarlo en el canvas.
            datos["y"] = y
            datos["alto"] = alto
            y += alto + 6
        self._pl_alto_total = max(y, 1)
        canvas.configure(scrollregion=(0, 0, ancho, self._pl_alto_total))

    def _pl_contar(self) -> None:
        arbol = armar_arbol(self._pl_tarjetas)
        nodos = 0
        citas = len(arbol["citas_raiz"]) + len(arbol["citas_generales"])
        pila = list(arbol["nodos"])
        while pila:
            nodo = pila.pop()
            nodos += 1
            citas += len(nodo.get("citas") or [])
            pila.extend(nodo.get("hijos") or [])

        def plural(cantidad: int, singular: str, plural_: str) -> str:
            return f"{cantidad} {singular if cantidad == 1 else plural_}"

        revisadas = sum(
            1 for tarjeta in self._pl_tarjetas if tarjeta.get("revisada")
        )
        self.var_pl_conteo.set(
            " · ".join(
                (
                    plural(len(arbol["nodos"]), "raíz", "raíces"),
                    plural(nodos, "nodo", "nodos"),
                    plural(citas, "cita", "citas"),
                    f"{revisadas}/{len(self._pl_tarjetas)} revisadas",
                )
            )
        )
        if self.__dict__.get("var_pl_estado_visible") is not None:
            self._pl_actualizar_estado_visible()

    def _pl_metadatos_texto(self) -> dict:
        return {
            clave: widget.get("1.0", "end-1c").strip()
            for clave, widget in self._pl_metadatos.items()
        }

    def _pl_verdad(self) -> dict | None:
        """Arma la plantilla con la forma que espera ``fenix_engine.verdad``."""
        base = None
        modulo = cargar_modulo_verdad()
        if modulo is not None:
            try:
                base = modulo.verdad_vacia(
                    self.documento.name if self.documento else "", self.proyecto
                )
            except Exception:  # noqa: BLE001 - verdad_vacia es del otro módulo
                base = None
        verdad = construir_verdad(
            self._pl_tarjetas,
            metadatos=self._pl_metadatos_texto(),
            formato=self.var_pl_formato.get(),
            documento=self.documento.name if self.documento else "",
            proyecto=self.proyecto,
            base=base if isinstance(base, dict) else None,
            observaciones=self._pl_observaciones_texto(),
            orden_corpus=None,
            anti_ejemplos=None,
            notas=self._pl_notas_valores(),
            tarjetas_ui=self._pl_tarjetas,
        )
        # Las marcas del revisor viajan con la plantilla; el resto del JSON las
        # ignora (son claves de trabajo humano, no de estructura).
        verdad = aplicar_revision(
            verdad, self.__dict__.get("_pl_revision", set())
        )
        # Validación humana: si el contenido cambió después de firmar, la
        # firma deja de valer y la plantilla pide revalidación (rojo si es IA).
        origen_defecto = origen_plantilla_entorno()
        val = normalizar_validacion(
            self.__dict__.get("_pl_validacion"),
            origen_defecto=origen_defecto,
        )
        if val.get("validado_por_humano"):
            if val.get("firma") != firma_plantilla(verdad):
                val.update(
                    {
                        "validado_por_humano": False,
                        "fecha_validacion": None,
                        "firma": None,
                        "validado_por": None,
                        "requiere_revalidacion": True,
                    }
                )
            else:
                val["requiere_revalidacion"] = False
        verdad["validacion"] = val
        return verdad

    def _pl_guardar(self, validar_humano: bool = False) -> None:
        self._pl_sincronizar()
        self._pl_registrar_categorias()
        if validar_humano and not self._pl_tarjetas:
            self._pl_avisar(
                "La plantilla está vacía: no hay nada que validar.", error=True
            )
            return
        errores = validar_tarjetas(self._pl_tarjetas)
        modulo = cargar_modulo_verdad()
        if modulo is None:
            self._pl_avisar(
                "módulo no disponible: falta engine/fenix_engine/verdad.py; "
                "la plantilla no se puede guardar todavía.",
                error=True,
            )
            return
        verdad = self._pl_verdad()
        if verdad is None:
            self._pl_avisar("No se pudo armar la plantilla.", error=True)
            return
        if validar_humano:
            marcar_validacion_humana(
                verdad,
                validado_por="humano_ui",
                origen_defecto=origen_plantilla_entorno(),
            )
        try:
            errores_modulo = [str(e) for e in (modulo.validar(verdad) or [])]
        except Exception as exc:  # noqa: BLE001
            self._pl_avisar(f"No se pudo validar: {exc}", error=True)
            return
        errores = errores + errores_modulo
        if errores:
            self._pl_avisar(
                "No se guardó:\n" + "\n".join(f"· {error}" for error in errores[:12]),
                error=True,
            )
            return
        destino = ruta_verdad(self.proyecto)
        # Preservar la plantilla anterior al crear la primera versión nueva.
        if destino.is_file():
            try:
                anterior = modulo.cargar(destino)
                if modulo.version_plantilla(anterior) < PLANTILLA_VERSION:
                    marca = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                    respaldo = destino.with_name(
                        f"verdad.v{modulo.version_plantilla(anterior)}-{marca}.json"
                    )
                    if not respaldo.exists():
                        respaldo.write_bytes(destino.read_bytes())
            except Exception:  # noqa: BLE001 - el respaldo no bloquea guardar
                pass
        try:
            guardado = modulo.guardar(verdad, destino)
        except Exception as exc:  # noqa: BLE001
            self._pl_avisar(f"No se pudo guardar: {exc}", error=True)
            return
        try:
            self._pl_borrador().unlink()
        except OSError:
            pass
        self._pl_validacion = normalizar_validacion(
            verdad.get("validacion"),
            origen_defecto=origen_plantilla_entorno(),
        )
        self._pl_actualizar_estado_visible(verdad)
        val = verdad.get("validacion") or {}
        if validar_humano:
            self._pl_avisar(
                f"Plantilla validada por humano y firmada: {guardado or destino}"
            )
            self._estado("plantilla validada por humano")
        elif val.get("requiere_revalidacion"):
            self._pl_avisar(
                f"Plantilla guardada: {guardado or destino} · "
                "cambió tras validar: requiere revalidación"
            )
            self._estado("plantilla guardada · requiere revalidación")
        else:
            self._pl_avisar(f"Plantilla guardada: {guardado or destino}")
            self._estado("plantilla guardada")
        # La plantilla recién completada cambia de estado en los selectores:
        # el selector la vuelve a pintar con su color visible.
        self._refrescar_programas()

    def _pl_validar_humano(self) -> None:
        """Marca la plantilla como validada por humana y guarda su firma."""
        if not self._pl_tarjetas:
            self._pl_avisar(
                "La plantilla está vacía: no hay nada que validar.", error=True
            )
            return
        pregunta = (
            "¿Marcar esta plantilla como validada por humano?\n\n"
            "Se guardará la firma del contenido actual y el programa pasará a "
            "verde. Si después editás y guardás, volverá a pedir revalidación."
        )
        if not messagebox.askyesno(
            "Validado por humano", pregunta, parent=self
        ):
            return
        self._pl_guardar(validar_humano=True)

    def _pl_actualizar_estado_visible(self, verdad: dict | None = None) -> dict:
        """Pinta el cartel de estado y el botón de validación de Plantilla."""
        if verdad is None:
            try:
                verdad = self._pl_verdad()
            except Exception:  # noqa: BLE001 - el cartel nunca rompe la UI
                verdad = None
        origen_defecto = origen_plantilla_entorno()
        datos_val = (
            verdad.get("validacion")
            if isinstance(verdad, dict)
            else self.__dict__.get("_pl_validacion")
        )
        val = normalizar_validacion(datos_val, origen_defecto=origen_defecto)
        if isinstance(verdad, dict):
            self._pl_validacion = val
        firma_ok = bool(
            isinstance(verdad, dict) and validacion_esta_firmada(verdad)
        )
        tiene = bool(self._pl_tarjetas) or bool(
            isinstance(verdad, dict)
            and (verdad.get("nodos") or verdad.get("citas_generales"))
        )
        estado_tecnico = ESTADO_COMPLETA if tiene else ESTADO_BORRADOR
        info = _clasificar_visible(
            origen=val["origen"],
            validado_por_humano=val["validado_por_humano"],
            firma_ok=firma_ok,
            requiere_revalidacion=val["requiere_revalidacion"],
            estado_tecnico=estado_tecnico,
            tiene_plantilla=tiene,
            es_borrador=not tiene,
        )
        variable = self.__dict__.get("var_pl_estado_visible")
        if variable is not None:
            variable.set(info["etiqueta"])
        etiqueta = self.__dict__.get("_pl_estado_visible_label")
        if etiqueta is not None:
            try:
                etiqueta.configure(
                    bg=info["bg"], fg=info["fg"],
                    highlightbackground=info["borde"],
                )
            except tk.TclError:
                pass
        variable_boton = self.__dict__.get("var_pl_validar_texto")
        if variable_boton is not None:
            if firma_ok:
                variable_boton.set("✓ Validado por humano")
            elif val.get("requiere_revalidacion"):
                variable_boton.set("Revalidar (cambió)")
            else:
                variable_boton.set("Validado por humano")
        boton = self.__dict__.get("_pl_boton_validar")
        if boton is not None:
            try:
                boton.configure(state="disabled" if firma_ok else "normal")
            except tk.TclError:
                pass
        return info

    def _pl_borrador(self) -> Path:
        return ruta_verdad(self.proyecto).with_name("borrador.json")

    def _pl_autoguardar(self, avisar: bool = False) -> None:
        """Borrador automático: es un espejo exacto de lo que hay en pantalla.

        Si la usuaria borra tarjetas, el borrador también las pierde; si deja
        la plantilla vacía, el borrador se elimina (no resucita nada).
        """
        if self.documento is None:
            return
        borrador = self._pl_borrador()
        if not self._pl_tarjetas:
            try:
                borrador.unlink()
            except OSError:
                pass
            return
        modulo = cargar_modulo_verdad()
        if modulo is None:
            return
        try:
            verdad = self._pl_verdad()
            modulo.guardar(verdad, self._pl_borrador())
            self._pl_validacion = normalizar_validacion(
                verdad.get("validacion"),
                origen_defecto=origen_plantilla_entorno(),
            )
            self._pl_actualizar_estado_visible(verdad)
        except Exception:  # noqa: BLE001 - el borrador nunca interrumpe
            return
        if avisar:
            self._pl_avisar("Borrador guardado.")

    def _pl_autoguardar_periodico(self) -> None:
        if self.modo_actual == "Plantilla":
            self._pl_autoguardar()
        self.after(90000, self._pl_autoguardar_periodico)

    def _pl_cargar(self, silencioso: bool = False) -> None:
        self._pl_cargar_de(ruta_verdad(self.proyecto), silencioso=silencioso)

    def _pl_cargar_de(self, destino: Path, silencioso: bool = False) -> None:
        if not destino.is_file():
            if not silencioso:
                self._pl_avisar(f"No hay plantilla todavía: {destino}", error=True)
            return
        modulo = cargar_modulo_verdad()
        if modulo is None:
            self._pl_avisar(
                "módulo no disponible: falta engine/fenix_engine/verdad.py",
                error=True,
            )
            return
        try:
            datos = modulo.cargar(destino)
        except Exception as exc:  # noqa: BLE001
            self._pl_avisar(f"No se pudo leer la plantilla: {exc}", error=True)
            return
        tarjetas_base, metadatos, formato = tarjetas_desde_verdad(datos)
        tarjetas, notas_cargadas = unificar_tarjetas_ui(datos, tarjetas_base)
        self._pl_tarjetas = tarjetas
        self._pl_validacion = normalizar_validacion(
            datos.get("validacion"),
            origen_defecto=(
                "humano"
                if destino.name == "borrador.json"
                and "validacion" not in datos
                else "legado"
            ),
        )
        self._pl_ident = max((tarjeta["ident"] for tarjeta in tarjetas), default=0)
        self._pl_activa = None
        for clave, widget in self._pl_metadatos.items():
            widget.delete("1.0", "end")
            valor = metadatos.get(clave) or ""
            if valor:
                widget.insert("1.0", valor)
        self.var_pl_formato.set(formato.get("unidad") or FORMATOS_UNIDAD[0])
        observaciones = datos.get("observaciones") or ""
        widget_obs = self.__dict__.get("_pl_observaciones")
        if widget_obs is not None:
            widget_obs.delete("1.0", "end")
            if isinstance(observaciones, str) and observaciones:
                widget_obs.insert("1.0", observaciones)
        self.var_pl_observaciones_titulo.set(
            titulo_observaciones(self.__dict__.get("_pl_observaciones_abierto", False))
        )
        self._pl_notas_cargar(notas_cargadas)
        self._pl_actualizar_titulos_corpus()
        self._pl_revision = _revision_de(datos)
        self._pl_hallazgos = []
        self._pl_corregidas = []
        self._pl_corregidas_abierto = False
        self._pl_falsos_abierto = False
        self._pl_snapshot = []
        self._pl_revisor_falsos_desde = 0
        if self.__dict__.get("var_pl_revisor_contador") is not None:
            self._pl_actualizar_barra_revisor()
        self._pl_actualizar_titulo_metadatos()
        self._pl_actualizar_titulos_ventanas()
        self._pl_redibujar()
        self._pl_actualizar_estado_visible()
        self._refrescar_programas()
        self._pl_avisar(
            f"Plantilla cargada: {len(tarjetas)} tarjetas de {destino}"
        )

    # ------------------------------------- original al lado (visor del sistema)
    def _pl_abrir_original(self, automatico: bool = False) -> None:
        ruta = ruta_original(self.documento, self.proyecto)
        if ruta is None:
            self._pl_avisar(
                "No encuentro el original: revisá raw/ del proyecto.", error=True
            )
            return
        comando, aviso = comando_visor(ruta)
        self._pl_nota_visor = aviso
        if not comando:
            self._pl_avisar(aviso, error=True)
            return
        # Un solo visor por documento: si ya hay una ventana con este archivo
        # (de esta app o de una corrida anterior), se reutiliza y se acomoda.
        if ventana_por_titulo(self._wmctrl_lp(), ruta.stem):
            self._visor_documento = self.documento
            self._pl_avisar("El original ya estaba abierto: se reutiliza.")
            self.after(300, self._acomodar_ventanas)
            return
        self._cerrar_visor_sistema()
        try:
            self._visor_proceso = subprocess.Popen(
                comando,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            self._pl_avisar(f"No se pudo abrir el original: {exc}", error=True)
            return
        self._visor_sistema_pid = self._visor_proceso.pid
        self._visor_sistema_ventana = None
        self._visor_sistema_intentos = 0
        self._visor_documento = self.documento
        programa = Path(comando[0]).name
        etiqueta = "Abriendo" if not automatico else "Original abierto con"
        self._pl_avisar(
            f"{etiqueta} {programa} · {ruta.name}…"
            if not automatico
            else (
                f"Original abierto con {programa}: {ruta.name}. "
                "Para copiar: arrastrá sobre el texto y Ctrl+C."
            )
        )
        self.after(700, self._acomodar_ventanas)

    def _pl_abrir_original_automatico(self) -> None:
        """Una vez por documento: al entrar en Plantilla, sin bloquear el form."""
        if self.documento is None:
            return
        if self._visor_documento == self.documento:
            return
        self._pl_abrir_original(automatico=True)

    def _acomodar_ventanas(self) -> None:
        ancho_pantalla = self.winfo_screenwidth()
        alto_pantalla = self.winfo_screenheight()
        alto = min(self.winfo_height() or ALTO_CONSOLA, alto_pantalla)
        geometria_consola, geometria_visor = geometria_ventanas(
            ancho_pantalla, alto
        )
        if shutil.which("wmctrl") is None:
            self._pl_avisar(
                "Original abierto. Sin wmctrl no puedo acomodar las ventanas."
            )
            return
        consola = self._ventana_consola()
        if consola:
            self._mover_ventana(consola, geometria_consola)
        if not consola:
            # Último recurso: Tk mueve su propia ventana (mismo resultado).
            propia = geometria_tk(geometria_consola)
            if propia:
                try:
                    self.geometry(propia)
                except tk.TclError:
                    pass
        visor = None
        if self._visor_sistema_pid is not None:
            visor = ventana_por_pid(self._wmctrl_lp(), self._visor_sistema_pid)
        if visor is None and self.documento is not None:
            visor = ventana_por_titulo(self._wmctrl_lp(), self.documento.stem)
        if visor is None:
            self._visor_sistema_intentos += 1
            if self._visor_sistema_intentos < 8:
                self.after(400, self._acomodar_ventanas)
            else:
                self._pl_avisar(
                    "Original abierto, pero no encontré su ventana para "
                    "acomodarla al 60 %.",
                    error=bool(self._pl_nota_visor),
                )
            return
        self._visor_sistema_ventana = visor
        self._mover_ventana(visor, geometria_visor)
        ancho_esperado = int(geometria_visor.split(",")[3])
        ancho_consola = int(geometria_consola.split(",")[3])
        proporcion = (
            round(ancho_consola * 100 / ancho_pantalla) if ancho_pantalla else 0
        )
        actual = self._geometria_ventana(visor)
        if actual is not None and abs(actual[2] - ancho_esperado) <= 24:
            if proporcion == 40:
                mensaje = (
                    "Original al lado: consola 40 % a la izquierda, "
                    "visor 60 % a la derecha."
                )
            else:
                mensaje = (
                    f"Original al lado: consola {proporcion} % a la izquierda "
                    "(mínimo de la ventana), visor al resto."
                )
        elif actual is not None:
            mensaje = (
                f"Visor abierto, pero quedó en {actual[2]} px de ancho "
                f"(esperaba {ancho_esperado})."
            )
        else:
            mensaje = "Visor abierto; no pude comprobar cómo quedó acomodado."
        if self._pl_nota_visor:
            mensaje = f"{mensaje} {self._pl_nota_visor}"
        self._pl_avisar(mensaje, error=bool(self._pl_nota_visor))

    def _wmctrl_lp(self) -> str:
        """Salida de ``wmctrl -lp`` (ids de ventana con PID); "" si falla."""
        if shutil.which("wmctrl") is None:
            return ""
        try:
            return subprocess.run(
                ["wmctrl", "-lp"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def _contenedor_propio(self) -> str | None:
        """Ventana que administra el WM para la consola (padre de la de Tk)."""
        if shutil.which("xwininfo") is None:
            return None
        try:
            salida = subprocess.run(
                ["xwininfo", "-id", hex(self.winfo_id()), "-all"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return ventana_contenedora(salida)

    def _ventana_consola(self) -> str | None:
        """Id X de la consola para wmctrl, buscando por PID.

        Tk no publica ``_NET_WM_PID``; se lo escribimos al contenedor de la
        ventana para que ``wmctrl -lp`` la encuentre por PID como a cualquier
        otra aplicación.
        """
        pid = os.getpid()
        propia = ventana_por_pid(self._wmctrl_lp(), pid)
        if propia:
            return propia
        contenedor = self._contenedor_propio()
        if contenedor and shutil.which("xprop"):
            try:
                subprocess.run(
                    [
                        "xprop",
                        "-id",
                        contenedor,
                        "-f",
                        "_NET_WM_PID",
                        "32c",
                        "-set",
                        "_NET_WM_PID",
                        str(pid),
                    ],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            propia = ventana_por_pid(self._wmctrl_lp(), pid)
            if propia:
                return propia
        return contenedor

    def _geometria_ventana(self, ventana: str) -> tuple[int, int, int, int] | None:
        try:
            salida = subprocess.run(
                ["wmctrl", "-lG"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return geometria_en_listado(salida, ventana)

    def _mover_ventana(self, ventana: str, geometria: str) -> bool:
        try:
            resultado = subprocess.run(
                ["wmctrl", "-i", "-r", ventana, "-e", geometria],
                capture_output=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return resultado.returncode == 0

    def _cerrar_visor_sistema(self) -> None:
        ventana = self._visor_sistema_ventana
        if ventana and shutil.which("wmctrl"):
            try:
                subprocess.run(
                    ["wmctrl", "-i", "-c", ventana],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        proceso = self._visor_proceso
        if proceso is not None and proceso.poll() is None:
            try:
                proceso.terminate()
            except OSError:
                pass
        self._visor_proceso = None
        self._visor_sistema_pid = None
        self._visor_sistema_ventana = None

    # ------------------------------------------------------------- auditoría
    def _crear_marco_auditoria(self) -> None:
        marco = ttk.Frame(self._caja_izquierda)
        marco.grid(row=1, column=0, sticky="nsew")
        marco.grid_remove()
        self._marco_auditoria = marco
        barra = ttk.Frame(marco)
        barra.pack(fill="x", pady=(0, 4))
        ttk.Button(barra, text="Actualizar", command=self._auditoria_actualizar).pack(
            side="left"
        )
        ttk.Label(
            barra, textvariable=self.var_auditoria_resumen, style="Sec.TLabel"
        ).pack(side="left", padx=(10, 0))
        self._aud_estado = tk.Label(
            marco,
            textvariable=self.var_auditoria_estado,
            bg=BG,
            fg=MUTED,
            anchor="w",
            justify="left",
            wraplength=520,
            font=("DejaVu Sans", 9),
        )
        self._aud_estado.pack(fill="x", pady=(0, 4))
        caja = ttk.Frame(marco)
        caja.pack(fill="both", expand=True)
        self._aud_canvas = tk.Canvas(caja, bg=BG, highlightthickness=0)
        barra_aud = ttk.Scrollbar(
            caja, orient="vertical", command=self._aud_canvas.yview
        )
        self._aud_canvas.configure(yscrollcommand=barra_aud.set)
        barra_aud.pack(side="right", fill="y")
        self._aud_canvas.pack(side="left", fill="both", expand=True)
        self._enlazar_rueda_canvas(self._aud_canvas, self._aud_canvas)
        self._aud_canvas.bind("<Configure>", lambda _e: self._aud_reubicar())

    def _aud_limpiar(self) -> None:
        for item in self._aud_items:
            try:
                self._aud_canvas.delete(item)  # type: ignore[union-attr]
            except (AttributeError, tk.TclError):
                pass
        self._aud_items = []
        for frame in self._aud_frames:
            try:
                frame.destroy()
            except tk.TclError:
                pass
        self._aud_frames = []
        self._aud_filas = []
        self.var_auditoria_resumen.set("")
        self.var_auditoria_estado.set("")

    def _auditoria_actualizar(self) -> None:
        self._aud_limpiar()
        destino = ruta_verdad(self.proyecto)
        if not destino.is_file():
            self.var_auditoria_estado.set(
                "No hay plantilla; creala en el modo Plantilla."
            )
            return
        modulo = cargar_modulo_verdad()
        if modulo is None:
            self.var_auditoria_estado.set(
                "Módulo no disponible: falta engine/fenix_engine/verdad.py."
            )
            return
        if not self.cargado:
            self.var_auditoria_estado.set("Primero hay que cargar un documento.")
            return
        try:
            verdad = modulo.cargar(destino)
            parsed = self._datos_parser_guardados()
            difs = list(modulo.comparar(verdad, parsed) or [])
        except Exception as exc:  # noqa: BLE001
            self.var_auditoria_estado.set(f"No se pudo comparar: {exc}")
            return
        try:
            resumen = modulo.resumen(difs)
        except Exception:  # noqa: BLE001
            resumen = {}
        self.var_auditoria_resumen.set(texto_resumen_auditoria(resumen))
        filas = filas_auditoria(difs)
        self._aud_filas = filas
        if not filas:
            self.var_auditoria_estado.set("sin diferencias")
            return
        for fila in filas:
            self._aud_agregar(fila)
        if self._marco_auditoria is not None and self._aud_canvas is not None:
            self._enlazar_rueda_canvas(self._marco_auditoria, self._aud_canvas)
        self._aud_reubicar()
        self.var_auditoria_estado.set(
            f"{len(filas)} diferencia(s) contra la plantilla. "
            "Solo se muestran las diferencias."
        )

    def _aud_agregar(self, fila: dict) -> None:
        canvas = self._aud_canvas
        if canvas is None:
            return
        marco = tk.Frame(
            canvas, bg=BG_ROW, highlightthickness=1, highlightbackground=BORDER
        )
        cabecera = tk.Frame(marco, bg=BG_ROW)
        cabecera.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(
            cabecera,
            text=texto_diferencia(fila),
            bg=BG_ROW,
            fg=FG,
            anchor="w",
            justify="left",
            wraplength=430,
            font=("DejaVu Sans", 9),
        ).pack(side="left", fill="x", expand=True)
        pagina = fila.get("pagina")
        if pagina:
            tk.Button(
                cabecera,
                text="ir a la página",
                relief="flat",
                bd=0,
                bg=BG_ROW,
                fg=ACCENT,
                activebackground=BG_HUE,
                cursor="hand2",
                font=("DejaVu Sans", 8),
                command=lambda p=pagina: self._ir_a_pagina(p),
            ).pack(side="right", padx=(6, 0))
        etiqueta = etiqueta_pagina(pagina, self._visor_total)
        if etiqueta:
            tk.Label(
                marco,
                text=etiqueta,
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(fill="x", padx=8, pady=(0, 4))
        else:
            tk.Frame(marco, bg=BG_ROW, height=4).pack(fill="x")
        item = canvas.create_window((0, 0), window=marco, anchor="nw")
        self._aud_items.append(item)
        self._aud_frames.append(marco)

    def _aud_reubicar(self) -> None:
        canvas = self._aud_canvas
        if canvas is None:
            return
        self.update_idletasks()
        ancho = max(1, canvas.winfo_width())
        y = 0
        for item, frame in zip(self._aud_items, self._aud_frames, strict=False):
            alto = max(1, frame.winfo_reqheight())
            canvas.coords(item, 0, y)
            canvas.itemconfigure(item, width=ancho)
            y += alto + 6
        canvas.configure(scrollregion=(0, 0, ancho, max(y, 1)))

    def _ir_a_pagina(self, pagina: object) -> None:
        """Usa el visor existente: abre «Documento original» en esa página."""
        try:
            numero = int(pagina)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return
        if numero <= 0:
            return
        self.notebook.select(self._tab_original)
        self._visor_ir_a(numero)

    # ------------------------------------------------------- observaciones
    def _construir_panel_observaciones(self) -> None:
        """Panel flotante: no ocupa lugar en el árbol y guarda el mismo texto."""
        panel = tk.Toplevel(self)
        panel.title("Observaciones generales")
        panel.geometry("560x300+180+160")
        panel.configure(bg=BG)
        panel.protocol("WM_DELETE_WINDOW", panel.withdraw)
        tk.Label(
            panel,
            text="observaciones generales (se guardan en el JSON de verificación)",
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(fill="x", padx=10, pady=(8, 2))
        marco = tk.Frame(panel, bg=BG)
        marco.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        texto = tk.Text(
            marco,
            wrap="word",
            font=("DejaVu Sans", 10),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=6,
            pady=4,
            undo=True,
            highlightthickness=0,
        )
        barra = ttk.Scrollbar(marco, orient="vertical", command=texto.yview)
        texto.configure(yscrollcommand=barra.set)
        texto.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        self.observaciones = texto
        ttk.Button(panel, text="Cerrar", command=panel.withdraw).pack(
            anchor="e", padx=10, pady=(0, 10)
        )
        panel.withdraw()
        self._panel_observaciones = panel

    def _abrir_observaciones(self) -> None:
        panel = self._panel_observaciones
        if panel is None:
            return
        panel.deiconify()
        panel.lift()
        if self.observaciones is not None:
            self.observaciones.focus_set()

    def _cargar_observaciones(self, verificacion: dict | None) -> None:
        if self.observaciones is None:
            return
        texto = ""
        if isinstance(verificacion, dict):
            texto = verificacion.get("observaciones") or ""
        self.observaciones.delete("1.0", "end")
        if texto:
            self.observaciones.insert("1.0", str(texto))

    # ------------------------------------------------ rueda por canvas propio
    def _rueda_canvas(self, evento: tk.Event, canvas: tk.Canvas) -> str:
        arriba = evento.num == 4 or getattr(evento, "delta", 0) > 0
        canvas.yview_scroll(-2 if arriba else 2, "units")
        return "break"

    def _enlazar_rueda_canvas(self, widget: tk.Misc, canvas: tk.Canvas) -> None:
        if debe_scrollear_canvas(widget.winfo_class()):
            for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(
                    secuencia, lambda e, c=canvas: self._rueda_canvas(e, c)
                )
        for hijo in widget.winfo_children():
            self._enlazar_rueda_canvas(hijo, canvas)

    # ------------------------------------------------------------ helpers
    def _cerrar(self) -> None:
        if self.modo_actual == "Plantilla":
            self._pl_autoguardar()
        self._cancelar_avance()
        self._cerrar_visor_sistema()
        if self.proceso and self.proceso.poll() is None:
            self.proceso.terminate()
        self.destroy()

    def _ruta_proyecto(self) -> Path:
        return fenix_home() / fenix_slug(self.proyecto)

    def _ruta_proyecto_documento(self, documento: Path) -> Path:
        """Proyecto que corresponde a ``documento`` (mismo criterio que _ir_a_indice)."""
        if (
            not self.modo_lote
            and self.proyecto_override
            and documento == self.documento
        ):
            return fenix_home() / fenix_slug(self.proyecto_override)
        return fenix_home() / fenix_slug(documento.stem)

    def _estado_plantilla(self, documento: Path) -> str:
        """Estado técnico de la plantilla del documento (respeta --proyecto)."""
        try:
            base = self._ruta_proyecto_documento(documento) / "verdad"
        except Exception:  # noqa: BLE001 - nunca rompe el selector
            base = fenix_home() / fenix_slug(documento.stem) / "verdad"
        return estado_plantilla_en_verdad(base)

    def _info_plantilla(self, documento: Path) -> dict:
        """Estado visible con color (respeta --proyecto)."""
        try:
            base = self._ruta_proyecto_documento(documento) / "verdad"
        except Exception:  # noqa: BLE001 - nunca rompe el selector
            base = fenix_home() / fenix_slug(documento.stem) / "verdad"
        return info_plantilla_en_verdad(base)

    def _enlazar_rueda(self, widget: tk.Misc) -> None:
        """Engancha la rueda del árbol al panel izquierdo completo.

        Los widgets con rueda propia (Text, Listbox, TCombobox, TSpinbox y las
        barras) no se tocan: la rueda sigue scrolleando su contenido. El resto
        —frames, etiquetas, botones y también Entry/Spinbox, que en X11 no
        traen rueda— mueve el canvas. Se recorre el árbol completo, así que las
        tarjetas creadas después del primer enlace también quedan cubiertas.
        """
        if debe_scrollear_canvas(widget.winfo_class()):
            widget.bind("<MouseWheel>", self._rueda)
            widget.bind("<Button-4>", self._rueda)
            widget.bind("<Button-5>", self._rueda)
        for hijo in widget.winfo_children():
            self._enlazar_rueda(hijo)

    def _enlazar_rueda_global(self) -> None:
        """Cubre huecos de bindings por hijo: despacha al canvas bajo el puntero."""
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(secuencia, self._rueda_global, add="+")

    def _rueda_global(self, evento: tk.Event) -> str | None:
        """Red de seguridad para widgets creados después del enlace por árbol."""
        widget = self.winfo_containing(evento.x_root, evento.y_root)
        if widget is None:
            # Eventos sintéticos (tests) sin coordenadas de pantalla válidas.
            widget = getattr(evento, "widget", None)
        if widget is None:
            return None
        if not debe_scrollear_canvas(widget.winfo_class()):
            return None
        actual: tk.Misc | None = widget
        caja = getattr(self, "_caja_izquierda", None)
        while actual is not None:
            if actual is self.lienzo or (caja is not None and actual is caja):
                self._rueda(evento)
                return "break"
            actual = getattr(actual, "master", None)
        return None

    def _rueda_texto(self, evento: tk.Event, widget: tk.Text) -> str:
        """La rueda dentro de un Text scrollea ese Text, nunca el árbol."""
        arriba = evento.num == 4 or getattr(evento, "delta", 0) > 0
        widget.yview_scroll(-2 if arriba else 2, "units")
        return "break"

    def _rueda(self, evento: tk.Event) -> str:
        arriba = evento.num == 4 or getattr(evento, "delta", 0) > 0
        self.lienzo.yview_scroll(-2 if arriba else 2, "units")
        return "break"

    def _estado(self, texto: str) -> None:
        self.var_estado.set(texto)

    def report_callback_exception(self, exc, val, tb):  # noqa: N802 - API de Tk
        detalle = "".join(traceback.format_exception(exc, val, tb)).strip()
        print(detalle, file=sys.stderr)
        ultima = detalle.splitlines()[-1] if detalle else str(val)
        self._estado(f"error: {ultima}")
        self.var_guardado.set(f"Error de interfaz: {ultima}")

    def _drenar(self) -> None:
        try:
            while True:
                tipo, dato = self.cola.get_nowait()
                if tipo == "log":
                    if dato and self._aviso_reproceso is None:
                        self._estado(dato)
                elif tipo == "estado":
                    self._estado(dato)
                elif tipo == "cargar":
                    # Un pipeline viejo puede terminar después de cambiar de
                    # documento: su resultado se descarta.
                    if self._resultado_vigente(dato):
                        generacion, documento, proyecto = dato
                        self._cargar(generacion, documento, proyecto)
                elif tipo == "fallo":
                    if self._resultado_vigente(dato):
                        self._mostrar_fallo(dato[1])
                elif tipo == "fin":
                    if self._resultado_vigente(dato):
                        if self.var_estado.get().startswith("procesando"):
                            self._estado("listo")
                elif tipo == "visor_imagen":
                    token, numero, png = dato
                    self._visor_pintar(token, numero, png)
                elif tipo == "visor_error":
                    token, numero, mensaje = dato
                    if token == self._visor_token and numero == self._visor_pagina:
                        self._visor_mensaje(mensaje)
                elif tipo == "visor_fin":
                    self._visor_en_curso.discard(f"p{dato[1]}")
                elif tipo == "call":
                    dato()
        except queue.Empty:
            pass
        self.after(80, self._drenar)

    def _resultado_vigente(self, dato) -> bool:
        """True solo si el resultado pertenece al documento actual."""
        return (
            isinstance(dato, tuple)
            and len(dato) >= 1
            and dato[0] == self._generacion
        )

    # ----------------------------------------------------------- arranque
    def _arrancar(self) -> None:
        if not self.documentos:
            carpeta = carpeta_programas_por_defecto()
            elegido = elegir_programa_selector(
                self,
                carpeta,
                self._info_plantilla,
                titulo="Elegir programa de cátedra",
            )
            if elegido is None:
                self._estado("sin documento")
                return
            # La carpeta elegida queda como lote: el selector superior muestra
            # todos los programas con su estado y se puede avanzar entre ellos.
            self.carpeta = elegido.parent
            self.modo_lote = True
            self.documentos = listar_documentos(self.carpeta)
            if elegido not in self.documentos:
                self.documentos.append(elegido)
            self.documento = elegido
            self.indice_documento = self.documentos.index(elegido)
            self._inicio_forzado = self.indice_documento
            self.proyecto = fenix_slug(elegido.stem)
            self.pendientes = [
                doc for doc in self.documentos if not self._ya_revisado(doc)
            ]

        if self._inicio_forzado is not None:
            # Arranque explícito: aunque el documento ya tenga JSON.
            self._ir_a_indice(self._inicio_forzado)
            return

        if self.modo_lote:
            primero = self._siguiente_pendiente(0)
            if primero is None:
                self._mostrar_cierre()
                return
            self._ir_a_indice(primero)
            return
        self._ir_a_indice(0)

    def _json_verificacion(self, documento: Path) -> Path:
        return Path.home() / "Desktop" / f"verificacion-{fenix_slug(documento.stem)}.json"

    def _ya_revisado(self, documento: Path) -> bool:
        """True solo si el JSON de verificación es posterior al parseo vigente.

        Si el JSON no existe, o si ``work/parsed.json`` se regeneró después
        (otra versión del parser), el documento vuelve a quedar pendiente y se
        re-audita. Así un JSON viejo no esconde documentos sin revisar.
        """
        ruta_json = self._json_verificacion(documento)
        parsed = self._ruta_proyecto_documento(documento) / "work" / "parsed.json"
        try:
            json_mtime = ruta_json.stat().st_mtime_ns
            parsed_mtime = parsed.stat().st_mtime_ns
        except OSError:
            return False
        return json_mtime > parsed_mtime

    def _cancelar_avance(self) -> None:
        if self._avance_id is not None:
            try:
                self.after_cancel(self._avance_id)
            except tk.TclError:
                pass
            self._avance_id = None

    def _actualizar_doc(self) -> None:
        if not self.documento:
            self.var_doc.set("")
            return
        if self.modo_lote:
            if self.documento in self.pendientes:
                ordinal = self.pendientes.index(self.documento) + 1
                self.var_doc.set(
                    f"documento {ordinal} de {len(self.pendientes)} · {self.documento.name}"
                )
            else:
                ordinal = self.documentos.index(self.documento) + 1
                self.var_doc.set(
                    f"documento {ordinal} de {len(self.documentos)} · "
                    f"{self.documento.name} (ya revisado · segunda pasada)"
                )
        else:
            self.var_doc.set(f"{self.documento.name}  ·  proyecto {self.proyecto}")
        self._refrescar_programas()

    def _atajo_programa(self, paso: int) -> str:
        """Ctrl+→ / Ctrl+← cambia de programa sin abrir archivos a mano."""
        if not self.documentos:
            return "break"
        destino = self.indice_documento + paso
        destino = max(0, min(destino, len(self.documentos) - 1))
        if destino != self.indice_documento:
            self._ir_a_indice(destino)
        return "break"

    def _atajo_guardar(self, _evento: object | None = None) -> str:
        """Ctrl+S guarda lo que corresponda al modo activo."""
        if self.modo_actual == "Plantilla":
            self._pl_guardar()
        else:
            self.guardar()
        return "break"

    def _refrescar_programas(self) -> None:
        """Lista de programas con su color visible en el selector superior."""
        selector = self.__dict__.get("_selector_programa")
        if selector is None:
            return
        self._programas_selector = []
        for documento in self.documentos:
            info = self._info_plantilla(documento)
            texto = f"{info.get('simbolo', '·')} {documento.name}"
            self._programas_selector.append((texto, documento, info))
        if self.documento is not None:
            actual = None
            info_actual = None
            for texto, documento, info in self._programas_selector:
                if documento == self.documento:
                    actual = texto
                    info_actual = info
                    break
            if actual is not None:
                self.var_programa.set(f"{actual} ▾")
                bg, fg, borde = (info_actual or {}).get(
                    "color", COLORES_VISIBLE[VISIBLE_SIN]
                )
                try:
                    selector.configure(
                        bg=bg,
                        fg=fg,
                        activebackground=bg,
                        activeforeground=fg,
                        highlightbackground=borde,
                        highlightcolor=borde,
                    )
                except tk.TclError:
                    pass
            else:
                self.var_programa.set(self.documento.name)

    def _abrir_selector_programa_popup(self) -> None:
        """Abre el popup coloreado del selector superior."""
        popup = self.__dict__.get("_popup_programas")
        if popup is not None:
            try:
                if popup.winfo_exists():
                    popup._cerrar()
            except tk.TclError:
                pass
        # Releer la carpeta al abrir: si se agregaron documentos después de
        # arrancar la ventana, el selector debe mostrarlos todos.
        carpeta = self.__dict__.get("carpeta")
        if carpeta is not None:
            try:
                if Path(carpeta).is_dir():
                    actualizados = listar_documentos(Path(carpeta))
                    for documento in actualizados:
                        if documento not in self.documentos:
                            self.documentos.append(documento)
                    self.documentos.sort(
                        key=lambda d: d.name.casefold()
                    )
            except OSError:
                pass
        if not self.documentos:
            return
        filas = programas_visibles_selector(
            self.documentos,
            self._info_plantilla,
            solo_pendientes=False,
        )
        for fila in filas:
            info = fila.get("info") or {}
            for clave in ("bg", "fg", "etiqueta", "clave", "simbolo"):
                fila.setdefault(clave, info.get(clave))
        selector = self.__dict__.get("_selector_programa")
        if selector is None:
            return
        self._popup_programas = _PopupProgramas(
            self,
            selector,
            filas,
            self.documento,
            self._elegir_programa_popup,
        )

    def _elegir_programa_popup(self, documento: Path) -> None:
        for indice, candidato in enumerate(self.documentos):
            if candidato == documento:
                self._ir_a_indice(indice)
                return

    def _elegir_programa(self, _evento: object | None = None) -> None:
        nombre = self.var_programa.get().removesuffix(" ▾")
        for texto, documento, _info in getattr(self, "_programas_selector", []):
            if texto == nombre:
                for indice, candidato in enumerate(self.documentos):
                    if candidato == documento:
                        self._ir_a_indice(indice)
                        return
        for indice, documento in enumerate(self.documentos):
            if documento.name == nombre:
                self._ir_a_indice(indice)
                return

    def _ir_a_indice(self, indice: int) -> None:
        if not self.documentos:
            return
        nuevo_indice = max(0, min(indice, len(self.documentos) - 1))
        nuevo_documento = self.documentos[nuevo_indice]
        nuevo_proyecto = (
            fenix_slug(self.proyecto_override)
            if not self.modo_lote
            and self.proyecto_override
            and nuevo_indice == 0
            else fenix_slug(nuevo_documento.stem)
        )
        activo = self.__dict__.get("_indice_activo")
        anterior_documento = self.__dict__.get("_documento_activo")
        anterior_proyecto = self.__dict__.get("_proyecto_activo")
        cambio = activo is not None and (
            activo != nuevo_indice
            or anterior_documento != nuevo_documento
            or anterior_proyecto != nuevo_proyecto
        )
        # Antes de cambiar de documento: no perder lo escrito en Plantilla.
        if self.modo_actual == "Plantilla":
            self._pl_autoguardar()
        self._cancelar_avance()
        if cambio and (
            anterior_documento != nuevo_documento
            or debe_disparar_aprendizaje(anterior_proyecto, nuevo_proyecto)
        ):
            # Se dispara por el proyecto que se deja, nunca por guardar.
            lanzar_aprendizaje(str(anterior_proyecto or ""))
        self.indice_documento = nuevo_indice
        self.documento = nuevo_documento
        self.proyecto = nuevo_proyecto
        self._indice_activo = nuevo_indice
        self._documento_activo = nuevo_documento
        self._proyecto_activo = nuevo_proyecto
        if self.modo_lote:
            # La lista de pendientes se recalcula: un JSON viejo (de un parseo
            # anterior) no cuenta como revisado y el ordinal quedaría mal.
            self.pendientes = [
                doc for doc in self.documentos if not self._ya_revisado(doc)
            ]
        # Todo resultado de un pipeline anterior queda invalidado: si termina
        # tarde, no puede pisar el documento actual.
        self._generacion += 1
        self._aviso_reproceso = None
        self.cargando = False
        self.cargado = False
        self._limpiar()
        self._limpiar_documento()
        self._pl_reiniciar()
        self._aud_limpiar()
        self._reiniciar_panel_izquierdo()
        self.var_guardado.set("")
        self._actualizar_doc()
        self._cargar_actual(self._generacion)
        if self.modo_actual == "Plantilla":
            # La plantilla es por documento: recargar la del nuevo y abrir su
            # original en el visor.
            self.after(250, self._pl_recargar_documento)

    def _pl_recargar_documento(self) -> None:
        self._plantilla_al_mostrar()
        self.after(150, self._pl_abrir_original_automatico)

    def _reiniciar_panel_izquierdo(self) -> None:
        """Árbol, scroll y foco del panel izquierdo vuelven al tope."""
        self._reubicar_secciones()
        self.lienzo.yview_moveto(0)
        self.update_idletasks()
        self.lienzo.yview_moveto(0)

    def _siguiente_pendiente(self, desde: int) -> int | None:
        """Primer documento pendiente desde ``desde``, dando la vuelta.

        Primero busca de ``desde`` al final y después desde 0 hasta el
        documento actual (sin incluirlo): si se guardó el último, vuelve a los
        pendientes anteriores. El documento actual nunca se devuelve para no
        entrar en un bucle de recarga.
        """
        total = len(self.documentos)
        if total == 0:
            return None
        actual = max(0, min(self.indice_documento, total))
        for indice in range(max(0, min(desde, total)), total):
            if not self._ya_revisado(self.documentos[indice]):
                return indice
        for indice in range(actual):
            if not self._ya_revisado(self.documentos[indice]):
                return indice
        return None

    def _cargar_actual(self, generacion: int | None = None) -> None:
        if not self.documento:
            return
        if generacion is None:
            generacion = self._generacion
        if generacion != self._generacion:
            return
        self.cargando = True
        ruta = self._ruta_proyecto()
        parsed = ruta / "work" / "parsed.json"
        extra = ruta / "work" / "extracted.json"
        if parsed.exists() and extra.exists():
            if cache_parser_vigente(ruta):
                self._cargar(generacion, self.documento, self.proyecto)
                return
            # El caché es de una versión anterior del parser: no se muestra
            # jamás. Se reprocesa antes de abrir el documento.
            self._ejecutar_pipeline(
                generacion,
                f"parser actualizado: reprocesando {self.documento.name}",
            )
            return
        if not self.documento.is_file():
            self._mostrar_fallo("no se encontró el archivo")
            return
        if self.modo_lote or not ruta.exists():
            self._ejecutar_pipeline(generacion)
            return
        seguir = messagebox.askyesno(
            "Falta parsed.json",
            f"El proyecto “{self.proyecto}” existe, pero no tiene work/parsed.json.\n\n"
            "¿Ejecutar ingest + parse ahora?",
        )
        if seguir:
            self._ejecutar_pipeline(generacion)
        else:
            self._mostrar_fallo("falta work/parsed.json")

    def _mostrar_fallo(self, mensaje: str) -> None:
        self._cancelar_avance()
        self._aviso_reproceso = None
        self.cargando = False
        self.cargado = False
        nombre = self.documento.name if self.documento else "documento"
        self.var_estado.set(f"error: {mensaje}")
        self.var_guardado.set(f"Error en {nombre}: {mensaje}")
        print(f"[error] {nombre}: {mensaje}", file=sys.stderr)
        if self.modo_lote:
            self._avance_id = self.after(2000, self._avanzar_tras_fallo)

    def _avanzar_tras_fallo(self) -> None:
        self._avance_id = None
        siguiente = self._siguiente_pendiente(self.indice_documento + 1)
        if siguiente is None:
            self._mostrar_cierre()
        else:
            self._ir_a_indice(siguiente)

    def abrir_otro(self) -> None:
        if self.cargando:
            messagebox.showinfo("Fénix", "Esperá a que termine la carga actual.")
            return
        if self.modo_lote and self.carpeta and self.carpeta.is_dir():
            carpeta = self.carpeta
        else:
            carpeta = carpeta_programas_por_defecto()
        elegido = elegir_programa_selector(
            self,
            carpeta,
            self._info_plantilla,
            titulo="Abrir otro programa",
        )
        if elegido is None:
            return
        ruta = Path(elegido)
        self._cancelar_avance()
        if not self.modo_lote:
            self.documentos = [ruta]
            self.pendientes = []
            self.proyecto_override = None
            self._ir_a_indice(0)
            return
        if ruta in self.documentos:
            indice = self.documentos.index(ruta)
        else:
            self.documentos.append(ruta)
            if not self._ya_revisado(ruta):
                self.pendientes.append(ruta)
            indice = len(self.documentos) - 1
        self._ir_a_indice(indice)

    def _ejecutar_pipeline(
        self, generacion: int | None = None, aviso: str | None = None
    ) -> None:
        if not self.documento or not self.documento.is_file():
            self._mostrar_fallo("no se encontró el archivo para procesar")
            return
        if generacion is None:
            generacion = self._generacion
        # Capturamos documento y proyecto ahora: si la usuaria cambia de
        # índice mientras corre el pipeline, este no puede procesar otro.
        documento = self.documento
        proyecto = self.proyecto
        destino = self._ruta_proyecto()
        self.cargando = True
        self._aviso_reproceso = aviso
        self._estado(aviso or "procesando…")
        self.var_guardado.set("")

        def trabajo() -> None:
            try:
                (destino / "raw").mkdir(parents=True, exist_ok=True)
                copia = destino / "raw" / documento.name
                if copia.resolve() != documento.resolve():
                    copia.write_bytes(documento.read_bytes())
                self.cola.put(("log", f"$ ingest {documento.name}"))
                codigo = self._correr(
                    [
                        "-m",
                        "fenix_engine.cli",
                        "ingest",
                        str(destino / "raw"),
                        "--proyecto",
                        proyecto,
                        "--catedra",
                        documento.stem,
                    ]
                )
                if codigo != 0:
                    self.cola.put(("fallo", (generacion, f"la ingesta falló (código {codigo})")))
                    return
                self.cola.put(("log", "$ parse"))
                codigo = self._correr(["-m", "fenix_engine.cli", "parse", proyecto])
                if codigo != 0:
                    self.cola.put(("fallo", (generacion, f"el parse falló (código {codigo})")))
                    return
                self.cola.put(("cargar", (generacion, documento, proyecto)))
            except Exception as exc:  # noqa: BLE001
                self.cola.put(
                    ("fallo", (generacion, f"{type(exc).__name__}: {exc}"))
                )
            finally:
                self.cola.put(("fin", (generacion,)))

        threading.Thread(target=trabajo, daemon=True).start()

    def _correr(self, args: list[str]) -> int:
        entorno = dict(os.environ)
        entorno.setdefault("PYTHONUNBUFFERED", "1")
        entorno["PYTHONPATH"] = str(REPO / "engine") + os.pathsep + entorno.get("PYTHONPATH", "")
        procesoS = subprocess.Popen(
            [sys.executable, *args],
            cwd=str(REPO),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=entorno,
        )
        self.proceso = procesoS
        assert procesoS.stdout is not None
        for linea in procesoS.stdout:
            self.cola.put(("log", linea.rstrip()))
        procesoS.wait()
        if procesoS.returncode != 0:
            self.cola.put(("log", f"[el motor terminó con código {procesoS.returncode}]"))
        return procesoS.returncode

    # -------------------------------------------------------------- carga
    def _limpiar(self) -> None:
        for item in self._items_secciones:
            self.lienzo.delete(item)
        self._items_secciones.clear()
        for marco in self._secciones:
            marco.destroy()
        self._secciones.clear()
        self._contenedor_actual = None
        self._siguiente_y = 0
        self.lienzo.configure(scrollregion=(0, 0, 0, 0))
        self.filas_unidades.clear()
        self.filas_puntos.clear()
        self.filas_citas.clear()
        self.filas_encabezado.clear()
        self.estados_citas.clear()
        self._ocurrencias = {}
        self._por_id = {}
        self._ids_referenciados.clear()
        self._codigos_validos = set()
        self.nomenclaturas = {}
        self._registro_previo = {}
        self._sync = {}
        self._desaparecidos = []
        self._version_previa = ""
        self._claves_citas = []
        self.activo = None
        self._encabezado_abierto = True
        self._caja_encabezado = None
        self._cabecera_encabezado = None
        self._boton_encabezado = None
        self.var_encabezado_resumen.set("")
        self.var_registro.set("")
        self.var_desaparecidos.set("")
        self._cargar_observaciones(None)
        self.cargado = False
        self.contar()

    def _limpiar_documento(self) -> None:
        self.doc.configure(state="normal")
        self.doc.delete("1.0", "end")
        self.doc.configure(state="disabled")
        self._texto_panel = ""
        self._texto_busqueda = ""
        self._mapa_busqueda = []
        self._saltos_busqueda = set()
        self._separadores = []
        self._visor_reiniciar()
        self._limpiar_busqueda(
            resetear_entrada=True, limpiar_historial=True
        )

    def _cargar(
        self,
        generacion: int | None = None,
        documento: Path | None = None,
        proyecto: str | None = None,
    ) -> None:
        if generacion is None:
            generacion = self._generacion
        if generacion != self._generacion:
            return
        documento = documento or self.documento
        proyecto = proyecto or self.proyecto
        ruta = fenix_home() / fenix_slug(proyecto)
        parsed_path = ruta / "work" / "parsed.json"
        extra_path = ruta / "work" / "extracted.json"
        if not parsed_path.exists() or not extra_path.exists():
            self._mostrar_fallo("no se generó parsed.json / extracted.json")
            return
        try:
            parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
            extraido = json.loads(extra_path.read_text(encoding="utf-8"))
            verificacion: dict = {}
            ruta_verificacion = self._json_verificacion(documento)
            if ruta_verificacion.exists():
                try:
                    verificacion = json.loads(
                        ruta_verificacion.read_text(encoding="utf-8")
                    )
                except (OSError, json.JSONDecodeError):
                    verificacion = {}
            self._limpiar()
            self._cargar_observaciones(verificacion)
            self._registro_previo = migrar_registro(verificacion)
            plan = plan_registro(
                parsed, documento.name if documento else ""
            )
            comparacion = comparar_registro(plan, self._registro_previo)
            self._sync = comparacion["sincronizacion"]
            self._desaparecidos = comparacion["desaparecidos"]
            versiones = comparacion["versiones_previas"]
            self._version_previa = versiones[0] if len(versiones) == 1 else ""
            self._construir_filas(parsed)
            self._cargar_documento(extraido)
            self._preparar_visor(documento, extraido)
            self._reiniciar_panel_izquierdo()
        except Exception as exc:  # noqa: BLE001
            self._mostrar_fallo(f"no se pudo mostrar: {type(exc).__name__}: {exc}")
            return
        self.cargado = True
        self.cargando = False
        self._aviso_reproceso = None
        self.contar()
        self._estado(
            f"listo · {len(self.filas_unidades)} unidades · {len(self.filas_puntos)} puntos"
        )

    def _bloque(self, titulo: str) -> None:
        tk.Label(
            self._contenedor_actual or self.lienzo,
            text=titulo,
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 9, "bold"),
            anchor="w",
        ).pack(fill="x", padx=6, pady=(12, 4))

    def _fila_base(self, sangria: int = 4, padre: tk.Misc | None = None) -> dict:
        contenedor = (
            padre
            if padre is not None
            else (self._contenedor_actual or self.lienzo)
        )
        marco = tk.Frame(contenedor, bg=BG_ROW, highlightthickness=1,
                         highlightbackground=BORDER)
        marco.pack(fill="x", padx=(max(4, sangria), 4), pady=(0, 6))
        barra = tk.Frame(marco, bg=BG_ROW, width=3)
        barra.pack(side="left", fill="y")
        cuerpo = tk.Frame(marco, bg=BG_ROW)
        cuerpo.pack(side="left", fill="both", expand=True, padx=(7, 8), pady=6)
        return {"frame": marco, "barra": barra, "cuerpo": cuerpo}

    def _editor(self, padre: tk.Frame, alto: int = 3) -> tk.Text:
        marco = tk.Frame(padre, bg=BG_ROW)
        marco.pack(fill="x", pady=(2, 0))
        texto = tk.Text(
            marco,
            height=alto,
            wrap="word",
            font=("DejaVu Sans", 10),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            padx=6,
            pady=4,
            undo=True,
            highlightthickness=0,
        )
        barra = ttk.Scrollbar(marco, orient="vertical", command=texto.yview)
        texto.configure(yscrollcommand=barra.set)
        texto.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            texto.bind(
                secuencia, lambda e, w=texto: self._rueda_texto(e, w)
            )
        return texto

    def _preview(self, padre: tk.Frame) -> tk.Label:
        etiqueta = tk.Label(
            padre,
            text="",
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            justify="left",
            wraplength=0,
        )
        etiqueta.pack(fill="x", pady=(2, 0))
        return etiqueta

    def _activar(self, fila: dict, enfocar: bool = False) -> None:
        anterior = self.activo
        if anterior is not None and anterior is not fila:
            self.activo = None
            self._aplicar_estado(anterior)
        self.activo = fila
        fila["barra"].configure(bg=ACCENT)
        fila["frame"].configure(highlightbackground=ACCENT)
        pagina = fila.get("pagina")
        if isinstance(pagina, int) and pagina > 0:
            self._visor_ir_a(pagina)
        if enfocar and "editor" in fila:
            fila["editor"].focus_set()
            fila["editor"].see("1.0")

    def _actualizar_preview(self, fila: dict) -> None:
        contenido = fila["editor"].get("1.0", "end-1c")
        lineas = contenido.split("\n")
        if not contenido.strip():
            fila["preview"].configure(text="")
            return
        primera = next((linea.strip() for linea in lineas if linea.strip()), "")
        marca = f"  [{len(lineas)} líneas]" if len(lineas) > 1 else ""
        fila["preview"].configure(text=f"contenido: {primera}{marca}")

    def _modificado(self, fila: dict) -> None:
        if not fila["editor"].edit_modified():
            return
        fila["editor"].edit_modified(False)
        self._marcar_tocado(fila, ["texto"])
        self._actualizar_preview(fila)
        self._auto_incompleto(fila)
        self.contar()

    def _auto_incompleto(self, fila: dict) -> None:
        """Una corrección escrita sin casilla marcada pasa a ``incompleto``."""
        if "estado_cita" in fila or "editor" not in fila:
            return
        self._marcar_tocado(fila, ["texto"])
        con_texto = bool(
            fila["editor"].get("1.0", "end-1c").strip()
            or fila["nota"].get().strip()
        )
        cambio = False
        if con_texto:
            if not (
                fila["var_correcto"].get()
                or fila["var_incompleto"].get()
                or fila["var_falso"].get()
            ):
                fila["var_incompleto"].set(True)
                fila["incompleto_auto"] = True
                self._aplicar_estado(fila)
                cambio = True
        elif fila.get("incompleto_auto") and fila["var_incompleto"].get():
            fila["var_incompleto"].set(False)
            fila["incompleto_auto"] = False
            self._aplicar_estado(fila)
            cambio = True
        if cambio:
            self.contar()

    def _pintar_fondo(self, widget: tk.Misc, color: str) -> None:
        clase = widget.winfo_class()
        if clase in {"Frame", "Label", "Checkbutton"}:
            widget.configure(bg=color)
        elif clase == "Button":
            widget.configure(bg=color, activebackground=color)
        for hijo in widget.winfo_children():
            self._pintar_fondo(hijo, color)

    def _cabecera(
        self,
        padre: tk.Frame,
        texto: str,
        texto_busqueda: str,
        negrita: bool = False,
        tamano: int = 10,
    ) -> tuple[tk.Frame, tk.Label, tk.Label]:
        marco = tk.Frame(padre, bg=BG_ROW)
        marco.pack(fill="x")
        etiqueta = tk.Label(
            marco,
            text=texto,
            bg=BG_ROW,
            fg=FG,
            anchor="w",
            justify="left",
            wraplength=490,
            font=("DejaVu Sans", tamano, "bold" if negrita else "normal"),
        )
        etiqueta.pack(side="left", fill="x", expand=True)
        boton = tk.Button(
            marco,
            text="buscar",
            font=("DejaVu Sans", 8),
            relief="flat",
            bg=BG_ROW,
            fg=MUTED,
            activebackground=BG_HUE,
            bd=0,
            cursor="hand2",
            command=lambda: self.buscar_texto(texto_busqueda),
        )
        boton.pack(side="right", padx=(6, 0))
        estado = tk.Label(
            marco,
            text="",
            bg=BG_ROW,
            fg=MUTED,
            font=("DejaVu Sans", 8),
        )
        estado.pack(side="right", padx=(6, 0))
        return marco, etiqueta, estado

    def _checkboxes(
        self,
        controles: tk.Frame,
        fila: dict,
        texto_falso: str,
        variables: tuple[tk.BooleanVar, tk.BooleanVar, tk.BooleanVar] | None = None,
    ) -> None:
        if variables is None:
            var_correcto = tk.BooleanVar(value=False)
            var_incompleto = tk.BooleanVar(value=False)
            var_falso = tk.BooleanVar(value=False)
        else:
            var_correcto, var_incompleto, var_falso = variables
        tk.Checkbutton(
            controles,
            text="es correcto",
            variable=var_correcto,
            command=lambda: self._cambiar_estado(fila, "correcto"),
            bg=BG_ROW,
        ).pack(side="left", padx=(0, 6))
        tk.Checkbutton(
            controles,
            text="incompleto",
            variable=var_incompleto,
            command=lambda: self._cambiar_estado(fila, "incompleto"),
            bg=BG_ROW,
        ).pack(side="left", padx=(0, 6))
        tk.Checkbutton(
            controles,
            text=texto_falso,
            variable=var_falso,
            command=lambda: self._cambiar_estado(fila, "falso"),
            bg=BG_ROW,
        ).pack(side="left", padx=(0, 10))
        fila["var_correcto"] = var_correcto
        fila["var_incompleto"] = var_incompleto
        fila["var_falso"] = var_falso
        fila["incompleto_auto"] = False

    def _estado_cita(
        self, indice: int, cita: dict, clave_registro: str | None = None
    ) -> dict:
        original = (cita.get("categoria") or "").strip()
        clave = nomenclatura_clave(original)
        decision = self.nomenclaturas.get(clave) or {}
        grupo = str(decision.get("grupo") or "").strip()
        if grupo == "ninguna":
            grupo = ""
        previo = (self._sync.get(clave_registro) or {}).get("entry") or {}
        categoria_elegida = previo.get("categoria")
        categoria_mostrada = categoria_efectiva(original, grupo)
        if categoria_elegida not in (None, ""):
            categoria_mostrada = (
                categoria_ui(str(categoria_elegida)) or str(categoria_elegida)
            )
        pertenece = normalizar_pertenece_a(previo.get("pertenece_a"))
        if not pertenece:
            pertenece = normalizar_pertenece_a(cita.get("pertenece_a"))
        if not pertenece:
            pertenece = normalizar_pertenece_a(
                (cita.get("alcance_nodo") or {}).get("codigo")
            )
        estado = {
            "indice": indice,
            "cita": cita,
            "cruda": cita.get("cruda") or "",
            "clave_registro": clave_registro,
            "var_correcto": tk.BooleanVar(value=False),
            "var_incompleto": tk.BooleanVar(value=False),
            "var_falso": tk.BooleanVar(value=False),
            "categoria": categoria_mostrada,
            "categoria_elegida": categoria_elegida,
            "categoria_original": original,
            "categoria_agrupada": grupo,
            "clave_nomenclatura": clave,
            "pertenece": pertenece,
            "pertenece_invalidos": [],
            "asociacion_incorrecta": bool(previo.get("asociacion_incorrecta")),
            "correcto": previo.get("correcto") or "",
            "nota": previo.get("nota") or "",
            "revision": previo.get("revision") or "individual",
            "revision_origen": (
                previo.get("revision_origen") or "declaracion_usuaria"
            ),
            "filas": [],
            "incompleto_auto": False,
            "sugerencia_oculta": False,
            "widget_editor": None,
            "widget_nota": None,
            "widget_categoria": None,
            "widget_pertenece": None,
            "widget_pertenece_entry": None,
            "widget_error_pertenece": None,
            "widget_asociacion": None,
            "widget_grupo": None,
            "widget_badge": None,
            "widget_sugerencia": None,
        }
        self.estados_citas[indice] = estado
        self.filas_citas.append(estado)
        return estado

    def _estado_fila(self, fila: dict) -> str:
        if fila["var_falso"].get():
            return "falso"
        if fila["var_incompleto"].get():
            return "incompleto"
        if fila["var_correcto"].get():
            return "correcto"
        return "sin_revisar"

    def _cambiar_estado(self, fila: dict, cual: str) -> None:
        variables = {
            "correcto": fila["var_correcto"],
            "incompleto": fila["var_incompleto"],
            "falso": fila["var_falso"],
        }
        if variables[cual].get():
            for nombre, variable in variables.items():
                if nombre != cual:
                    variable.set(False)
        fila["incompleto_auto"] = False
        self._marcar_tocado(fila, ["texto"])
        estado_cita = fila.get("estado_cita")
        if estado_cita is not None:
            estado_cita["revision"] = "individual"
            estado_cita["incompleto_auto"] = False
        self._aplicar_estado(fila)
        if estado_cita is not None:
            self._sincronizar_cita(estado_cita)
            con_texto = bool(
                estado_cita["correcto"].strip() or estado_cita["nota"].strip()
            )
            sin_casilla = not (
                estado_cita["var_correcto"].get()
                or estado_cita["var_incompleto"].get()
                or estado_cita["var_falso"].get()
            )
            if con_texto and sin_casilla:
                estado_cita["var_incompleto"].set(True)
                estado_cita["incompleto_auto"] = True
                self._refrescar_cita(estado_cita)
        else:
            self._auto_incompleto(fila)
        self.contar()

    def _aplicar_estado(self, fila: dict, estado: str | None = None) -> None:
        estado = estado or self._estado_fila(fila)
        fondos = {
            "correcto": "#eef7ee",
            "incompleto": "#fbf6e8",
            "falso": "#fbefef",
            "sin_revisar": BG_ROW,
        }
        bordes = {
            "correcto": "#a9c7ad",
            "incompleto": "#d9c08a",
            "falso": "#d6a5a5",
            "sin_revisar": BORDER,
        }
        colores = {
            "correcto": "#2f6f4f",
            "incompleto": "#8a6d2f",
            "falso": "#a34a4a",
            "sin_revisar": MUTED,
        }
        fondo = fondos[estado]
        borde = bordes[estado]
        sincronizacion = fila.get("sync") or {}
        status = sincronizacion.get("status")
        if status in ("campo_nuevo", "cambiado", "nuevo"):
            fondo = "#fbf6e8"
            borde = "#d9c08a"
        elif status == "heredado":
            borde = "#a9c7ad"
        elif status == "sin_dato":
            borde = BORDER
        self._pintar_fondo(fila["cuerpo"], fondo)
        for widget, color in fila.get("badge_widgets") or []:
            try:
                widget.configure(bg=color)
            except tk.TclError:
                pass
        fila["frame"].configure(highlightbackground=borde)
        fila["barra"].configure(bg=ACCENT if self.activo is fila else borde)
        fila["estado_label"].configure(
            text=estado if estado != "sin_revisar" else "",
            fg=colores[estado],
        )
        for campo in fila["campos"]:
            clase = campo.winfo_class()
            if clase == "TCombobox":
                campo.configure(state="disabled" if estado == "correcto" else "readonly")
            else:
                campo.configure(state="disabled" if estado == "correcto" else "normal")

    def _preparar_sync(
        self,
        fila: dict,
        cuerpo: tk.Frame,
        clave: str,
        campos: list[str],
        texto: str,
    ) -> None:
        sincronizacion = self._sync.get(clave) or {
            "status": "sin_dato",
            "pending": list(campos),
            "nuevos": [],
            "diff": None,
            "entry": None,
            "campos_previos": [],
        }
        fila["clave_registro"] = clave
        fila["sync"] = sincronizacion
        fila["campos_registro"] = list(campos)
        fila["texto_registro"] = texto
        fila["tocado"] = False
        fila["auditado_extra"] = set()
        fila["badge_widgets"] = []
        self._crear_badges(cuerpo, fila, sincronizacion, campos)

    def _crear_badges(
        self,
        cuerpo: tk.Frame,
        fila: dict,
        sincronizacion: dict,
        campos: list[str],
    ) -> None:
        marco = tk.Frame(cuerpo, bg=BG_ROW)
        marco.pack(fill="x", pady=(2, 0))
        pendientes = set(sincronizacion.get("pending") or [])
        nuevos = set(sincronizacion.get("nuevos") or [])
        for campo in campos:
            if campo in pendientes:
                texto = f"{campo} · {'nuevo' if campo in nuevos else 'pendiente'}"
                fondo, tinta = "#fff4e0", "#7a5a1f"
            else:
                texto = f"{campo} ✓"
                fondo, tinta = "#e6f4ea", "#1e5b3a"
            etiqueta = tk.Label(
                marco,
                text=texto,
                bg=fondo,
                fg=tinta,
                font=("DejaVu Sans", 8),
                padx=5,
                pady=1,
            )
            etiqueta.pack(side="left", padx=(0, 4))
            fila["badge_widgets"].append((etiqueta, fondo))

        status = sincronizacion.get("status")
        entry = sincronizacion.get("entry") or {}
        version = entry.get("parser_version") or entry.get("heredado_de")
        if status == "heredado":
            texto_estado = (
                f"heredado de v{version}" if version else "heredado"
            )
            fondo_estado, tinta_estado = "#e6f4ea", "#1e5b3a"
        elif status == "cambiado":
            texto_estado, fondo_estado, tinta_estado = (
                "cambiado",
                "#fff4e0",
                "#7a5a1f",
            )
        elif status == "campo_nuevo":
            texto_estado, fondo_estado, tinta_estado = (
                "pendiente",
                "#fff4e0",
                "#7a5a1f",
            )
        elif status == "nuevo":
            texto_estado, fondo_estado, tinta_estado = (
                "nuevo",
                "#fff4e0",
                "#7a5a1f",
            )
        else:
            texto_estado, fondo_estado, tinta_estado = (
                "sin dato",
                BG_HUE,
                MUTED,
            )
        etiqueta_estado = tk.Label(
            marco,
            text=texto_estado,
            bg=fondo_estado,
            fg=tinta_estado,
            font=("DejaVu Sans", 8, "bold"),
            padx=5,
            pady=1,
        )
        etiqueta_estado.pack(side="left", padx=(8, 0))
        fila["badge_widgets"].append((etiqueta_estado, fondo_estado))

        diff = sincronizacion.get("diff")
        if diff:
            fila_diff = tk.Frame(cuerpo, bg=BG_ROW)
            fila_diff.pack(fill="x", pady=(1, 0))
            for titulo, texto in (
                ("antes", diff.get("antes") or ""),
                ("ahora", diff.get("ahora") or ""),
            ):
                etiqueta = tk.Label(
                    fila_diff,
                    text=f"{titulo}: {texto}",
                    bg=BG_ROW,
                    fg="#8a6d2f" if titulo == "ahora" else MUTED,
                    anchor="w",
                    justify="left",
                    wraplength=560,
                    font=("DejaVu Sans", 8),
                )
                etiqueta.pack(fill="x")
                fila["badge_widgets"].append((etiqueta, BG_ROW))

    def _aplicar_veredicto(
        self,
        fila: dict,
        entry: dict | None,
        tipo: str,
        estado_cita: dict | None = None,
    ) -> None:
        if not entry:
            return
        estado = entry.get("estado") or "sin_revisar"
        fila["var_correcto"].set(estado == "correcto")
        fila["var_incompleto"].set(estado == "incompleto")
        fila["var_falso"].set(estado == "falso")
        fila["revision"] = entry.get("revision") or "individual"
        fila["revision_origen"] = (
            entry.get("revision_origen") or "declaracion_usuaria"
        )
        editor = fila.get("editor")
        nota = fila.get("nota")
        if editor is not None:
            editor.configure(state="normal")
            editor.delete("1.0", "end")
            if entry.get("correcto"):
                editor.insert("1.0", entry["correcto"])
            editor.edit_modified(False)
        if nota is not None:
            nota.delete(0, "end")
            if entry.get("nota"):
                nota.insert(0, entry["nota"])
        if tipo == "unidad" and fila.get("tipo") is not None:
            valor = entry.get("tipo_real")
            if valor:
                fila["tipo"].set(str(valor))
        if tipo == "punto" and fila.get("unidad") is not None:
            valor = entry.get("unidad_correcta")
            if valor:
                fila["unidad"].set(str(valor))
        if tipo == "cita" and estado_cita is not None:
            estado_cita["revision"] = fila["revision"]
            estado_cita["revision_origen"] = fila["revision_origen"]

    def _marcar_tocado(self, fila: dict, campos: list[str]) -> None:
        fila["tocado"] = True
        extra = fila.get("auditado_extra")
        if extra is None:
            extra = set()
            fila["auditado_extra"] = extra
        extra.update(campos)
        sincronizacion = fila.get("sync")
        if not sincronizacion:
            return
        entry = sincronizacion.get("entry") or {}
        auditado = set(entry.get("auditado") or []) | extra
        pendiente = [
            campo
            for campo in fila.get("campos_registro") or []
            if campo not in auditado
        ]
        sincronizacion["pending"] = pendiente
        if sincronizacion.get("status") in ("cambiado", "nuevo"):
            sincronizacion["status"] = "campo_nuevo" if pendiente else "heredado"
        elif sincronizacion.get("status") == "campo_nuevo" and not pendiente:
            sincronizacion["status"] = "heredado"

    def _marcar_tocado_cita(self, estado: dict, campos: list[str]) -> None:
        for fila in estado.get("filas") or []:
            self._marcar_tocado(fila, campos)

    def _crear_unidad(
        self, unidad: dict, numeros: list[str], sangria: int = 4
    ) -> None:
        fila = self._fila_base(sangria)
        cuerpo = fila["cuerpo"]
        etiqueta = unidad.get("etiqueta") or ""
        titulo = unidad.get("titulo") or ""
        cabecera = f"U{unidad.get('numero')}"
        if etiqueta:
            cabecera += f" · {etiqueta}"
        if titulo and titulo != etiqueta:
            cabecera += f' · "{titulo}"'
        cabecera_frame, cabecera_label, estado_label = self._cabecera(
            cuerpo, cabecera, titulo or cabecera, negrita=True
        )
        self._preparar_sync(
            fila,
            cuerpo,
            f"unidad:{unidad.get('numero', '')}",
            CAMPOS_REGISTRO["unidad"],
            titulo or etiqueta,
        )

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 2))
        self._checkboxes(controles, fila, "no es unidad")
        tk.Label(controles, text="tipo real", bg=BG_ROW, fg=MUTED).pack(
            side="left", padx=(18, 5)
        )
        tipo = ttk.Combobox(
            controles,
            values=TIPOS_UNIDAD,
            state="readonly",
            width=17,
        )
        tipo.set(tipo_por_etiqueta(etiqueta))
        tipo.pack(side="left")
        bib_ids = unidad.get("bibliografia_unidad") or []
        bib_codigo = str(unidad.get("numero", ""))
        bib_label = tk.Label(
            controles,
            text=self._resumen_bibliografia(bib_ids, bib_codigo),
            bg=BG_ROW,
            fg=MUTED,
            font=("DejaVu Sans", 8),
        )
        bib_label.pack(side="left", padx=(12, 0))

        tk.Label(cuerpo, text="debería decir", bg=BG_ROW, fg=MUTED, anchor="w").pack(
            fill="x", pady=(4, 0)
        )
        editor = self._editor(cuerpo)
        preview = self._preview(cuerpo)

        fila_nota = tk.Frame(cuerpo, bg=BG_ROW)
        fila_nota.pack(fill="x", pady=(4, 0))
        tk.Label(fila_nota, text="nota", bg=BG_ROW, fg=MUTED).pack(side="left")
        nota = tk.Entry(fila_nota, bg="#ffffff", fg=FG, relief="solid", bd=1)
        nota.pack(side="left", fill="x", expand=True, padx=(6, 0))

        fila.update(
            {
                "codigo": str(unidad.get("numero", "")),
                "parser": titulo,
                "tipo": tipo,
                "editor": editor,
                "preview": preview,
                "nota": nota,
                "estado_label": estado_label,
                "campos": [editor, nota, tipo],
                "bib_ids": bib_ids,
                "bib_codigo": bib_codigo,
                "bib_label": bib_label,
                "pagina": unidad.get("pagina"),
            }
        )
        self.filas_unidades.append(fila)

        editor.bind("<<Modified>>", lambda _e, f=fila: self._modificado(f))
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for evento in ("<KeyRelease>", "<<Paste>>", "<<Cut>>", "<FocusOut>"):
            nota.bind(evento, lambda _e, f=fila: self._auto_incompleto(f))
        for widget in (fila["frame"], cuerpo, cabecera_frame, cabecera_label):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        cabecera_label.bind("<Button-1>", lambda _e, f=fila: self._activar(f, True))
        self._enlazar_rueda(cuerpo)
        self._aplicar_veredicto(fila, (fila.get("sync") or {}).get("entry"), "unidad")
        self._aplicar_estado(fila)

    def _crear_punto(
        self, punto: dict, numeros: list[str], unidad: dict, sangria: int = 20
    ) -> None:
        fila = self._fila_base(sangria)
        cuerpo = fila["cuerpo"]
        titulo = punto.get("titulo") or ""
        codigo = str(punto.get("codigo") or "")
        cabecera = f'{codigo} · "{titulo}"'
        cabecera_frame, cabecera_label, estado_label = self._cabecera(
            cuerpo, cabecera, titulo or codigo
        )
        self._preparar_sync(
            fila,
            cuerpo,
            f"punto:{codigo}",
            CAMPOS_REGISTRO["punto"],
            titulo,
        )

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 2))
        self._checkboxes(controles, fila, "no es punto")
        tk.Label(controles, text="unidad correcta", bg=BG_ROW, fg=MUTED).pack(
            side="left", padx=(18, 5)
        )
        unidad_correcta = ttk.Combobox(
            controles,
            values=["", *numeros],
            state="readonly",
            width=4,
        )
        unidad_correcta.set("")
        unidad_correcta.pack(side="left")
        unidad_correcta.bind("<<ComboboxSelected>>", lambda _e: self.contar())
        tk.Label(
            controles,
            text=f"(parser: unidad {unidad.get('numero')})",
            bg=BG_ROW,
            fg=MUTED,
        ).pack(side="left", padx=(8, 0))

        fuente = punto.get("fuente_bibliografia")
        if fuente == "unidad":
            aviso = "↳ hereda bibliografía de la unidad"
        elif fuente == "general":
            aviso = "↳ usa la bibliografía general"
        elif fuente == "subpunto":
            aviso = "↳ bibliografía en los subpuntos"
        elif punto.get("sin_bibliografia"):
            aviso = "sin bibliografía"
        else:
            aviso = ""
        if aviso:
            fila_aviso = tk.Frame(cuerpo, bg=BG_ROW)
            fila_aviso.pack(fill="x", pady=(2, 0))
            tk.Label(
                fila_aviso,
                text=aviso,
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 9),
            ).pack(side="left", fill="x", expand=True)
            tk.Button(
                fila_aviso,
                text="buscar",
                font=("DejaVu Sans", 8),
                relief="flat",
                bg=BG_ROW,
                fg=MUTED,
                activebackground=BG_HUE,
                bd=0,
                cursor="hand2",
                command=lambda: self.buscar_texto(titulo or codigo),
            ).pack(side="right", padx=(6, 0))

        tk.Label(cuerpo, text="debería decir", bg=BG_ROW, fg=MUTED, anchor="w").pack(
            fill="x", pady=(4, 0)
        )
        editor = self._editor(cuerpo)
        preview = self._preview(cuerpo)

        fila_nota = tk.Frame(cuerpo, bg=BG_ROW)
        fila_nota.pack(fill="x", pady=(4, 0))
        tk.Label(fila_nota, text="nota", bg=BG_ROW, fg=MUTED).pack(side="left")
        nota = tk.Entry(fila_nota, bg="#ffffff", fg=FG, relief="solid", bd=1)
        nota.pack(side="left", fill="x", expand=True, padx=(6, 0))

        fila.update(
            {
                "codigo": codigo,
                "parser": titulo,
                "unidad": unidad_correcta,
                "editor": editor,
                "preview": preview,
                "nota": nota,
                "estado_label": estado_label,
                "campos": [editor, nota, unidad_correcta],
                "pagina": punto.get("pagina"),
            }
        )
        self.filas_puntos.append(fila)

        editor.bind("<<Modified>>", lambda _e, f=fila: self._modificado(f))
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for evento in ("<KeyRelease>", "<<Paste>>", "<<Cut>>", "<FocusOut>"):
            nota.bind(evento, lambda _e, f=fila: self._auto_incompleto(f))
        for widget in (fila["frame"], cuerpo, cabecera_frame, cabecera_label):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        cabecera_label.bind("<Button-1>", lambda _e, f=fila: self._activar(f, True))
        self._enlazar_rueda(cuerpo)
        self._aplicar_veredicto(fila, (fila.get("sync") or {}).get("entry"), "punto")
        self._aplicar_estado(fila)

    def _crear_cita(self, estado: dict, sangria: int = 36) -> None:
        fila = self._fila_base(sangria)
        cuerpo = fila["cuerpo"]
        cita = estado["cita"]
        cruda = estado["cruda"]
        pagina = cita.get("pagina")
        # La cita se muestra completa, con wrap: la usuaria decide si está
        # completa leyéndola tal cual la entregó el parser.
        cabecera = (
            f"B{estado['indice'] + 1} · {etiqueta_pagina(pagina, self._visor_total)}"
            f" · {cruda}"
        )
        cabecera_frame, cabecera_label, estado_label = self._cabecera(
            cuerpo, cabecera, cruda, tamano=9
        )
        self._preparar_sync(
            fila,
            cuerpo,
            estado.get("clave_registro") or "",
            CAMPOS_REGISTRO["cita"],
            cruda,
        )

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(3, 2))
        self._checkboxes(
            controles,
            fila,
            "no es cita",
            variables=(
                estado["var_correcto"],
                estado["var_incompleto"],
                estado["var_falso"],
            ),
        )

        meta = tk.Frame(cuerpo, bg=BG_ROW)
        meta.pack(fill="x", pady=(2, 0))
        tk.Label(meta, text="categoría", bg=BG_ROW, fg=MUTED).pack(side="left")
        combo = ttk.Combobox(
            meta,
            values=CATEGORIAS,
            state="readonly",
            width=14,
        )
        combo.set(estado["categoria"])
        combo.pack(side="left", padx=(6, 14))
        tk.Label(meta, text="pertenece a", bg=BG_ROW, fg=MUTED).pack(side="left")
        var_pertenece = tk.StringVar(
            value=formatear_pertenece_a(estado["pertenece"])
        )
        entrada = tk.Entry(
            meta,
            textvariable=var_pertenece,
            width=16,
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
        )
        entrada.pack(side="left", padx=(6, 14))
        var_asociacion = tk.BooleanVar(value=estado["asociacion_incorrecta"])
        check_asociacion = tk.Checkbutton(
            meta,
            text="asociación incorrecta",
            variable=var_asociacion,
            bg=BG_ROW,
        )
        check_asociacion.pack(side="left")

        error_pertenece = tk.Label(
            cuerpo,
            text="",
            bg=BG_ROW,
            fg="#a34a4a",
            anchor="w",
            font=("DejaVu Sans", 8),
        )
        error_pertenece.pack(fill="x", pady=(1, 0))

        fila_sugerencia = tk.Frame(cuerpo, bg=BG_ROW)
        fila_sugerencia.pack(fill="x", pady=(2, 0))
        sugerido = cita.get("punto_sugerido")
        if sugerido:
            try:
                afinidad = float(cita.get("afinidad") or 0)
            except (TypeError, ValueError):
                afinidad = 0.0
            tk.Label(
                fila_sugerencia,
                text=(
                    f"propuesta del parser: {sugerido} "
                    f"(afinidad {afinidad:.2f}) · propuesta, no asignada"
                ),
                bg=BG_ROW,
                fg="#4a6b8a",
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(side="left")
            tk.Button(
                fila_sugerencia,
                text="usar",
                font=("DejaVu Sans", 8),
                relief="flat",
                bg=BG_HUE,
                fg=FG,
                bd=0,
                cursor="hand2",
                command=lambda s=estado: self._usar_sugerencia(s),
            ).pack(side="left", padx=(8, 4))
            tk.Button(
                fila_sugerencia,
                text="descartar",
                font=("DejaVu Sans", 8),
                relief="flat",
                bg=BG_ROW,
                fg=MUTED,
                bd=0,
                cursor="hand2",
                command=lambda s=estado: self._descartar_sugerencia(s),
            ).pack(side="left")
        else:
            tk.Label(
                fila_sugerencia,
                text="sin propuesta de punto",
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(side="left")

        fila_nomenclatura = None
        combo_grupo = None
        badge = None
        if estado["categoria_original"] and not categoria_es_conocida(
            estado["categoria_original"]
        ):
            fila_nomenclatura = tk.Frame(cuerpo, bg=BG_ROW)
            fila_nomenclatura.pack(fill="x", pady=(2, 0))
            tk.Label(
                fila_nomenclatura,
                text=f"categoría del parser: {estado['categoria_original']}",
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(side="left")
            tk.Label(
                fila_nomenclatura,
                text=f"agrupar «{estado['clave_nomenclatura']}» con:",
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(side="left", padx=(10, 4))
            combo_grupo = ttk.Combobox(
                fila_nomenclatura,
                values=OPCIONES_AGRUPACION,
                state="readonly",
                width=14,
            )
            combo_grupo.set(estado["categoria_agrupada"] or "ninguna")
            combo_grupo.pack(side="left")
            combo_grupo.bind(
                "<<ComboboxSelected>>",
                lambda _e, s=estado: self._cita_agrupacion_cambiada(s),
            )
            badge = tk.Label(
                fila_nomenclatura,
                text=self._texto_badge_nomenclatura(estado),
                bg=BG_ROW,
                fg="#4a6b8a",
                anchor="w",
                font=("DejaVu Sans", 8, "bold"),
            )
            badge.pack(side="left", padx=(10, 0))

        tk.Label(cuerpo, text="debería decir", bg=BG_ROW, fg=MUTED, anchor="w").pack(
            fill="x", pady=(4, 0)
        )
        editor = self._editor(cuerpo)

        fila_nota = tk.Frame(cuerpo, bg=BG_ROW)
        fila_nota.pack(fill="x", pady=(4, 0))
        tk.Label(fila_nota, text="nota", bg=BG_ROW, fg=MUTED).pack(side="left")
        nota = tk.Entry(fila_nota, bg="#ffffff", fg=FG, relief="solid", bd=1)
        nota.pack(side="left", fill="x", expand=True, padx=(6, 0))

        fila.update(
            {
                "indice": estado["indice"],
                "cruda": cruda,
                "estado_label": estado_label,
                "editor": editor,
                "nota": nota,
                "campos": [editor, nota],
                "estado_cita": estado,
                "pagina": pagina,
            }
        )
        estado["filas"].append(fila)
        estado["widget_editor"] = editor
        estado["widget_nota"] = nota
        estado["widget_categoria"] = combo
        estado["widget_pertenece"] = var_pertenece
        estado["widget_pertenece_entry"] = entrada
        estado["widget_error_pertenece"] = error_pertenece
        estado["widget_asociacion"] = var_asociacion
        estado["widget_sugerencia"] = fila_sugerencia
        estado["widget_grupo"] = combo_grupo
        estado["widget_badge"] = badge

        combo.bind(
            "<<ComboboxSelected>>",
            lambda _e, s=estado: self._cita_categoria_cambiada(s),
        )
        for evento in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
            entrada.bind(
                evento, lambda _e, s=estado: self._cita_pertenece_cambiada(s)
            )
            nota.bind(evento, lambda _e, s=estado: self._cita_nota_cambiada(s))
        entrada.bind(
            "<FocusOut>",
            lambda _e, s=estado: self._cita_pertenece_normalizada(s),
        )
        nota.bind("<FocusOut>", lambda _e, s=estado: self._cita_nota_cambiada(s))
        check_asociacion.configure(
            command=lambda s=estado: self._cita_asociacion_cambiada(s)
        )
        editor.bind(
            "<<Modified>>", lambda _e, s=estado: self._cita_editor_modificado(s)
        )
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for widget in (fila["frame"], cuerpo, cabecera_frame, cabecera_label):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        self._enlazar_rueda(cuerpo)
        self._aplicar_veredicto(
            fila, (fila.get("sync") or {}).get("entry"), "cita", estado
        )
        self._marcar_pertenece(estado)
        self._aplicar_estado(fila)

    def _cita_editor_modificado(self, estado: dict) -> None:
        editor = estado["widget_editor"]
        if editor is None or not editor.edit_modified():
            return
        editor.edit_modified(False)
        estado["correcto"] = editor.get("1.0", "end-1c")
        self._marcar_tocado_cita(estado, ["texto"])
        self._cita_auto_incompleto(estado)

    def _cita_nota_cambiada(self, estado: dict) -> None:
        nota = estado["widget_nota"]
        if nota is None:
            return
        estado["nota"] = nota.get()
        self._marcar_tocado_cita(estado, ["texto"])
        self._cita_auto_incompleto(estado)

    def _cita_categoria_cambiada(self, estado: dict) -> None:
        combo = estado["widget_categoria"]
        if combo is None:
            return
        estado["categoria"] = combo.get()
        estado["categoria_elegida"] = combo.get()
        self._marcar_tocado_cita(estado, ["categoria", "rotulo"])
        self.contar()

    def _texto_badge_nomenclatura(self, estado: dict) -> str:
        grupo = (estado.get("categoria_agrupada") or "").strip()
        if grupo and grupo != "ninguna":
            return f"{estado['clave_nomenclatura']} → {grupo}"
        return ""

    def _cita_agrupacion_cambiada(self, estado: dict) -> None:
        combo = estado.get("widget_grupo")
        if combo is None:
            return
        valor = combo.get()
        grupo = "" if valor == "ninguna" else valor
        clave = estado.get("clave_nomenclatura") or ""
        if not clave:
            return
        self.nomenclaturas = guardar_decision_nomenclatura(
            self._ruta_nomenclaturas, clave, grupo
        )
        for otro in self.estados_citas.values():
            if otro.get("clave_nomenclatura") != clave:
                continue
            otro["categoria_agrupada"] = grupo
            otro["categoria"] = categoria_efectiva(
                otro.get("categoria_original"), grupo
            )
            otro["categoria_elegida"] = grupo or None
            if otro.get("widget_categoria") is not None:
                otro["widget_categoria"].set(otro["categoria"])
            if otro.get("widget_grupo") is not None:
                otro["widget_grupo"].set(grupo or "ninguna")
            if otro.get("widget_badge") is not None:
                otro["widget_badge"].configure(
                    text=self._texto_badge_nomenclatura(otro)
                )
            self._marcar_tocado_cita(otro, ["categoria", "rotulo"])
        self.contar()
        self.var_guardado.set(
            f"agrupación guardada: {clave} → {grupo or 'ninguna'}"
        )

    def _usar_sugerencia(self, estado: dict) -> None:
        codigo = str((estado.get("cita") or {}).get("punto_sugerido") or "").strip()
        if not codigo:
            return
        codigos = list(estado["pertenece"])
        if codigo not in codigos:
            codigos.append(codigo)
        estado["pertenece"] = codigos
        variable = estado.get("widget_pertenece")
        if variable is not None:
            variable.set(formatear_pertenece_a(codigos))
        self._marcar_pertenece(estado)
        self._marcar_tocado_cita(estado, ["punto_sugerido", "alcance"])
        self.var_guardado.set(
            f"propuesta copiada a pertenece a: {codigo} (revisá antes de guardar)"
        )

    def _descartar_sugerencia(self, estado: dict) -> None:
        estado["sugerencia_oculta"] = True
        self._marcar_tocado_cita(estado, ["punto_sugerido"])
        widget = estado.get("widget_sugerencia")
        if widget is not None:
            widget.pack_forget()

    def _cita_pertenece_cambiada(self, estado: dict) -> None:
        variable = estado["widget_pertenece"]
        if variable is None:
            return
        estado["pertenece"] = normalizar_pertenece_a(variable.get())
        self._marcar_pertenece(estado)
        self._marcar_tocado_cita(estado, ["alcance"])

    def _cita_pertenece_normalizada(self, estado: dict) -> None:
        variable = estado.get("widget_pertenece")
        if variable is None:
            return
        estado["pertenece"] = normalizar_pertenece_a(variable.get())
        variable.set(formatear_pertenece_a(estado["pertenece"]))
        self._marcar_pertenece(estado)
        self._marcar_tocado_cita(estado, ["alcance"])

    def _marcar_pertenece(self, estado: dict) -> list[str]:
        invalidos = [
            codigo
            for codigo in estado.get("pertenece") or []
            if codigo not in self._codigos_validos
        ]
        estado["pertenece_invalidos"] = invalidos
        entrada = estado.get("widget_pertenece_entry")
        if entrada is not None:
            entrada.configure(
                bg="#fdecea" if invalidos else "#ffffff",
                fg="#8a1f1f" if invalidos else FG,
            )
        error = estado.get("widget_error_pertenece")
        if error is not None:
            error.configure(
                text=(
                    "código(s) inexistente(s): " + ", ".join(invalidos)
                    if invalidos
                    else ""
                )
            )
        return invalidos

    def _citas_con_pertenece_invalido(self) -> list[tuple[dict, list[str]]]:
        malas: list[tuple[dict, list[str]]] = []
        for estado in self.filas_citas:
            self._sincronizar_cita(estado)
            invalidos = self._marcar_pertenece(estado)
            if invalidos:
                malas.append((estado, invalidos))
        return malas

    def _cita_asociacion_cambiada(self, estado: dict) -> None:
        variable = estado["widget_asociacion"]
        if variable is None:
            return
        estado["asociacion_incorrecta"] = bool(variable.get())
        self._marcar_tocado_cita(estado, ["alcance"])

    def _sincronizar_cita(self, estado: dict) -> None:
        """Vuelca los widgets inline al estado antes de contar o guardar."""
        editor = estado.get("widget_editor")
        nota = estado.get("widget_nota")
        combo = estado.get("widget_categoria")
        pertenece = estado.get("widget_pertenece")
        asociacion = estado.get("widget_asociacion")
        if editor is not None:
            estado["correcto"] = editor.get("1.0", "end-1c")
        if nota is not None:
            estado["nota"] = nota.get()
        if combo is not None:
            estado["categoria"] = combo.get()
        if pertenece is not None:
            estado["pertenece"] = normalizar_pertenece_a(pertenece.get())
        if asociacion is not None:
            estado["asociacion_incorrecta"] = bool(asociacion.get())

    def _cita_auto_incompleto(self, estado: dict) -> None:
        con_texto = bool(estado["correcto"].strip() or estado["nota"].strip())
        if con_texto:
            if not (
                estado["var_correcto"].get()
                or estado["var_incompleto"].get()
                or estado["var_falso"].get()
            ):
                estado["var_incompleto"].set(True)
                estado["incompleto_auto"] = True
        elif estado.get("incompleto_auto") and estado["var_incompleto"].get():
            estado["var_incompleto"].set(False)
            estado["incompleto_auto"] = False
        self._refrescar_cita(estado)
        self.contar()

    def _refrescar_cita(self, estado: dict) -> None:
        for fila in estado["filas"]:
            self._aplicar_estado(fila)

    def _subtitulo(self, texto: str, sangria: int) -> None:
        tk.Label(
            self._contenedor_actual or self.lienzo,
            text=texto,
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8, "italic"),
        ).pack(fill="x", padx=(sangria, 4), pady=(1, 1))

    def _resolver_cita(self, identificador: str, codigo: str | None = None) -> int | None:
        if codigo is not None:
            indice = self._ocurrencias.get((identificador, codigo))
            if indice is not None:
                return indice
        indices = self._por_id.get(identificador) or []
        return indices[0] if indices else None

    def _crear_bibliografia(
        self,
        ids: list[str],
        sangria: int,
        etiqueta: str,
        codigo: str | None = None,
    ) -> None:
        indices: list[int] = []
        for identificador in ids:
            indice = self._resolver_cita(identificador, codigo)
            if indice is None:
                continue
            tipo = (self.estados_citas[indice]["cita"].get("alcance_nodo") or {}).get(
                "tipo"
            )
            if tipo == "general" and codigo is not None:
                continue
            if indice not in indices and indice not in self._ids_referenciados:
                indices.append(indice)
        if not indices:
            return
        self._subtitulo(etiqueta, sangria)
        for indice in indices:
            self._crear_cita(self.estados_citas[indice], sangria + 8)
            self._ids_referenciados.add(indice)

    def _resumen_bibliografia(
        self, ids: list[str], codigo: str | None = None
    ) -> str:
        if not self._por_id:
            return ""
        indices: list[int] = []
        for identificador in ids:
            indice = self._resolver_cita(identificador, codigo)
            if indice is None:
                continue
            tipo = (self.estados_citas[indice]["cita"].get("alcance_nodo") or {}).get(
                "tipo"
            )
            if tipo == "general" and codigo is not None:
                continue
            if indice not in indices:
                indices.append(indice)
        if not indices:
            return ""
        categorias = [self.estados_citas[indice]["categoria"] for indice in indices]
        if any(not categoria for categoria in categorias):
            return f"bib {len(indices)}"
        conteo: dict[str, int] = {}
        for categoria in categorias:
            conteo[categoria] = conteo.get(categoria, 0) + 1
        abreviaturas = (
            ("específica", "esp"),
            ("complementaria", "comp"),
            ("general", "gen"),
            ("no es cita", "no cita"),
        )
        partes = [
            f"{conteo[categoria]} {abreviatura}"
            for categoria, abreviatura in abreviaturas
            if conteo.get(categoria)
        ]
        return f"bib {len(indices)} " + " + ".join(partes)

    def _crear_subpunto(self, subpunto: dict, sangria: int) -> None:
        marco = tk.Frame(
            self._contenedor_actual or self.lienzo,
            bg=BG_ROW,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        marco.pack(fill="x", padx=(sangria, 4), pady=(0, 4))
        cuerpo = tk.Frame(marco, bg=BG_ROW)
        cuerpo.pack(fill="x", padx=8, pady=5)
        titulo = subpunto.get("titulo") or ""
        codigo = str(subpunto.get("codigo") or "")
        cabecera = tk.Frame(cuerpo, bg=BG_ROW)
        cabecera.pack(fill="x")
        tk.Label(
            cabecera,
            text=f"{codigo} · {titulo}",
            bg=BG_ROW,
            fg=FG,
            anchor="w",
            justify="left",
            wraplength=460,
            font=("DejaVu Sans", 9),
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            cabecera,
            text="buscar",
            font=("DejaVu Sans", 8),
            relief="flat",
            bg=BG_ROW,
            fg=MUTED,
            activebackground=BG_HUE,
            bd=0,
            cursor="hand2",
            command=lambda: self.buscar_texto(titulo or codigo),
        ).pack(side="right", padx=(6, 0))
        pagina_sub = etiqueta_pagina(
            subpunto.get("pagina"), self._visor_total
        ) or "(sin página)"
        tk.Label(
            cuerpo,
            text=f"subpunto · {pagina_sub}",
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8),
        ).pack(fill="x")
        self._enlazar_rueda(cuerpo)

    # ------------------------------------------------------- encabezado
    @staticmethod
    def _texto_valor_encabezado(valor: object) -> str:
        if valor is None:
            return "(sin dato)"
        if isinstance(valor, str):
            return valor if valor.strip() else "(sin dato)"
        if isinstance(valor, (dict, list)):
            return json.dumps(valor, ensure_ascii=False)
        return str(valor)

    @staticmethod
    def _texto_calidad(calidad: object) -> str:
        if not isinstance(calidad, dict):
            return "(sin dato)"
        nivel = calidad.get("nivel")
        motivos = calidad.get("motivos") or []
        texto = f"nivel: {nivel if nivel is not None else '(sin dato)'}"
        if motivos:
            texto += " · motivos: " + "; ".join(str(motivo) for motivo in motivos)
        else:
            texto += " · motivos: (sin motivos)"
        return texto

    def _alternar_encabezado(self) -> None:
        if self._caja_encabezado is None:
            return
        if self._encabezado_abierto:
            self._caja_encabezado.pack_forget()
            self._encabezado_abierto = False
            if self._boton_encabezado is not None:
                self._boton_encabezado.configure(text="▸ ENCABEZADO DEL DOCUMENTO")
        else:
            self._caja_encabezado.pack(
                fill="x", after=self._cabecera_encabezado
            )
            self._encabezado_abierto = True
            if self._boton_encabezado is not None:
                self._boton_encabezado.configure(text="▾ ENCABEZADO DEL DOCUMENTO")
        self._reubicar_secciones()

    def _crear_fila_encabezado(
        self,
        etiqueta: str,
        datos: dict,
        valor_texto: str | None = None,
        extra: str | None = None,
        aviso: str | None = None,
        alto: int = 2,
        padre: tk.Misc | None = None,
        texto_registro: str | None = None,
    ) -> None:
        fila = self._fila_base(4, padre=padre or self._caja_encabezado)
        cuerpo = fila["cuerpo"]
        cab = tk.Frame(cuerpo, bg=BG_ROW)
        cab.pack(fill="x")
        tk.Label(
            cab,
            text=etiqueta,
            bg=BG_ROW,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 9, "bold"),
        ).pack(side="left")
        estado_label = tk.Label(
            cab, text="", bg=BG_ROW, fg=MUTED, font=("DejaVu Sans", 8)
        )
        estado_label.pack(side="right")
        texto_busqueda = texto_busqueda_encabezado(datos, valor_texto)
        if texto_busqueda:
            tk.Button(
                cab,
                text="buscar",
                font=("DejaVu Sans", 8),
                relief="flat",
                bg=BG_ROW,
                fg=MUTED,
                activebackground=BG_HUE,
                bd=0,
                cursor="hand2",
                command=lambda: self.buscar_texto(texto_busqueda),
            ).pack(side="right", padx=(6, 0))
        texto = (
            valor_texto
            if valor_texto is not None
            else self._texto_valor_encabezado(datos.get("valor"))
        )
        tk.Label(
            cuerpo,
            text=texto,
            bg=BG_ROW,
            fg=FG,
            anchor="w",
            justify="left",
            wraplength=560,
            font=("DejaVu Sans", 10),
        ).pack(fill="x", pady=(2, 0))
        tipo_dato = datos.get("tipo")
        if tipo_dato in ("equipo", "rechazada"):
            base = "equipo" if tipo_dato == "equipo" else "citas_rechazadas"
            clave_registro = f"encabezado:{base}:{datos.get('indice')}"
        else:
            clave_registro = f"encabezado:{datos.get('clave')}"
        self._preparar_sync(
            fila,
            cuerpo,
            clave_registro,
            ["texto"],
            texto if texto_registro is None else texto_registro,
        )
        if extra:
            tk.Label(
                cuerpo,
                text=extra,
                bg=BG_ROW,
                fg=MUTED,
                anchor="w",
                justify="left",
                wraplength=560,
                font=("DejaVu Sans", 8),
            ).pack(fill="x", pady=(1, 0))
        if aviso:
            tk.Label(
                cuerpo,
                text=aviso,
                bg=BG_ROW,
                fg="#8a6d2f",
                anchor="w",
                font=("DejaVu Sans", 8),
            ).pack(fill="x", pady=(1, 0))

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 2))
        self._checkboxes(controles, fila, "no corresponde")

        tk.Label(
            cuerpo, text="debería decir", bg=BG_ROW, fg=MUTED, anchor="w"
        ).pack(fill="x", pady=(2, 0))
        editor = self._editor(cuerpo, alto=alto)
        preview = self._preview(cuerpo)

        fila_nota = tk.Frame(cuerpo, bg=BG_ROW)
        fila_nota.pack(fill="x", pady=(4, 0))
        tk.Label(fila_nota, text="nota", bg=BG_ROW, fg=MUTED).pack(side="left")
        nota = tk.Entry(fila_nota, bg="#ffffff", fg=FG, relief="solid", bd=1)
        nota.pack(side="left", fill="x", expand=True, padx=(6, 0))

        fila.update(
            {
                "editor": editor,
                "preview": preview,
                "nota": nota,
                "estado_label": estado_label,
                "campos": [editor, nota],
                "encabezado": datos,
                "texto_busqueda": texto_busqueda,
            }
        )
        self.filas_encabezado.append(fila)

        editor.bind("<<Modified>>", lambda _e, f=fila: self._modificado(f))
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for evento in ("<KeyRelease>", "<<Paste>>", "<<Cut>>", "<FocusOut>"):
            nota.bind(evento, lambda _e, f=fila: self._auto_incompleto(f))
        for widget in (fila["frame"], cuerpo, cab):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        self._enlazar_rueda(cuerpo)
        self._aplicar_veredicto(
            fila, (fila.get("sync") or {}).get("entry"), "encabezado"
        )
        self._aplicar_estado(fila)

    def _crear_encabezado(self, parsed: dict) -> None:
        """Panel de encabezado, armado desde las claves del dict del parser."""
        self._nueva_seccion()
        self._encabezado_abierto = True
        cabecera = tk.Frame(self._contenedor_actual or self.lienzo, bg=BG)
        cabecera.pack(fill="x", padx=6, pady=(10, 2))
        self._cabecera_encabezado = cabecera
        self._boton_encabezado = tk.Button(
            cabecera,
            text="▾ ENCABEZADO DEL DOCUMENTO",
            font=("DejaVu Sans", 9, "bold"),
            relief="flat",
            bg=BG,
            fg=FG,
            activebackground=BG_HUE,
            bd=0,
            cursor="hand2",
            command=self._alternar_encabezado,
        )
        self._boton_encabezado.pack(side="left")
        tk.Label(
            cabecera,
            textvariable=self.var_encabezado_resumen,
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 8),
        ).pack(side="right")

        self._caja_encabezado = tk.Frame(
            self._contenedor_actual or self.lienzo, bg=BG
        )
        self._caja_encabezado.pack(fill="x")
        tk.Label(
            self._caja_encabezado,
            text=(
                f"versión del parser: {PARSER_VERSION} · "
                f"código {PARSER_HASH[:12]}…"
            ),
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("DejaVu Sans", 8, "italic"),
        ).pack(fill="x", padx=8, pady=(0, 4))

        for clave in (
            "tipo_documento",
            "estilo_jerarquia",
            "fuente_rectora",
        ):
            self._crear_fila_encabezado(
                etiqueta_encabezado(clave),
                {"tipo": "campo", "clave": clave, "valor": parsed.get(clave)},
            )

        metadatos = metadatos_para_panel(
            parsed.get("metadatos"),
            self.documento.name if self.documento else "",
        )
        nombre_archivo = metadatos.get("nombre_archivo") or ""
        titulo_interno = metadatos.get("titulo_interno")
        for clave, valor in metadatos.items():
            if clave == "equipo":
                continue
            aviso = None
            if clave == "titulo_interno" and not nombre_titulo_coinciden(
                nombre_archivo, titulo_interno
            ):
                aviso = "externo ≠ interno"
            self._crear_fila_encabezado(
                etiqueta_encabezado(clave),
                {"tipo": "campo", "clave": clave, "valor": valor},
                aviso=aviso,
            )

        equipo = metadatos.get("equipo")
        equipo = equipo if isinstance(equipo, list) else []
        if not equipo:
            self._crear_fila_encabezado(
                etiqueta_encabezado("equipo"),
                {"tipo": "campo", "clave": "equipo", "valor": None},
            )
        for indice, miembro in enumerate(equipo):
            miembro = miembro if isinstance(miembro, dict) else {}
            rol = miembro.get("rol")
            nombre = miembro.get("nombre")
            etiqueta = etiqueta_encabezado("equipo")
            if rol:
                etiqueta += " · " + str(rol).replace("_", " ")
            self._crear_fila_encabezado(
                etiqueta,
                {
                    "tipo": "equipo",
                    "indice": indice,
                    "rol": rol,
                    "nombre": nombre,
                    "valor": {"rol": rol, "nombre": nombre},
                },
                valor_texto=self._texto_valor_encabezado(nombre),
            )

        self._crear_fila_encabezado(
            etiqueta_encabezado("faltan_integrantes"),
            {"tipo": "campo", "clave": "faltan_integrantes", "valor": None},
            valor_texto="(ninguno)",
            alto=3,
        )

        self._cerrar_seccion()

    def _crear_calidad_y_rechazos(self, parsed: dict) -> None:
        """Calidad y citas rechazadas van al final de las tarjetas, no arriba.

        Las claves de registro son las mismas de siempre
        (``encabezado:calidad`` y ``encabezado:citas_rechazadas[:N]``): mover
        la fila no cambia el JSON ni la re-auditoría por firmas.
        """
        calidad = parsed.get("calidad")
        self._crear_fila_encabezado(
            etiqueta_encabezado("calidad"),
            {"tipo": "campo", "clave": "calidad", "valor": calidad},
            valor_texto=self._texto_calidad(calidad),
            padre=self._contenedor_actual,
        )

        rechazadas = parsed.get("citas_rechazadas") or []
        if not rechazadas:
            self._crear_fila_encabezado(
                etiqueta_encabezado("citas_rechazadas"),
                {"tipo": "campo", "clave": "citas_rechazadas", "valor": None},
                valor_texto="0 rechazadas",
                texto_registro=self._texto_valor_encabezado(None),
                padre=self._contenedor_actual,
            )
        for indice, cita in enumerate(rechazadas):
            cita = cita if isinstance(cita, dict) else {}
            cruda = cita.get("cruda")
            motivo = cita.get("motivo")
            pagina = cita.get("pagina")
            etiqueta = f"cita rechazada {indice + 1}"
            pagina_texto = etiqueta_pagina(pagina, self._visor_total)
            if pagina_texto:
                etiqueta += f" · {pagina_texto}"
            self._crear_fila_encabezado(
                etiqueta,
                {
                    "tipo": "rechazada",
                    "indice": indice,
                    "cruda": cruda,
                    "motivo": motivo,
                    "pagina": pagina,
                    "valor": {
                        "cruda": cruda,
                        "motivo": motivo,
                        "pagina": pagina,
                    },
                },
                valor_texto=self._texto_valor_encabezado(cruda),
                extra=f"motivo: {motivo if motivo else '(sin dato)'}",
                padre=self._contenedor_actual,
            )

    def _construir_filas(self, parsed: dict) -> None:
        unidades = parsed.get("unidades") or []
        citas = parsed.get("citas") or []
        numeros = [str(i) for i in range(1, len(unidades) + 1)]
        self.nomenclaturas = leer_decisiones_nomenclaturas(
            self._ruta_nomenclaturas
        )
        self._codigos_validos = set()
        for unidad in unidades:
            self._codigos_validos.add(str(unidad.get("numero", "")))
            for punto in unidad.get("puntos") or []:
                self._codigos_validos.add(str(punto.get("codigo", "")))
                for subpunto in punto.get("subpuntos") or []:
                    self._codigos_validos.add(str(subpunto.get("codigo", "")))
        self._codigos_validos.discard("")
        self._claves_citas = claves_citas(citas)
        self._ocurrencias = {}
        self._por_id = {}
        for indice, cita in enumerate(citas):
            identificador = cita.get("id")
            codigo = (cita.get("alcance_nodo") or {}).get("codigo")
            self._ocurrencias[(identificador, codigo)] = indice
            self._por_id.setdefault(identificador, []).append(indice)
        for indice, cita in enumerate(citas):
            self._estado_cita(indice, cita, self._claves_citas[indice])
        self._ids_referenciados.clear()

        self._crear_encabezado(parsed)

        self._nueva_seccion()
        self._bloque("ESTRUCTURA DEL DOCUMENTO")
        if not unidades:
            tk.Label(
                self._contenedor_actual or self.lienzo,
                text="El parser no detectó unidades.",
                bg=BG,
                fg=MUTED,
                anchor="w",
            ).pack(fill="x", padx=8, pady=4)
        self._cerrar_seccion()

        for unidad in unidades:
            self._nueva_seccion()
            self._crear_unidad(unidad, numeros)
            self._crear_bibliografia(
                unidad.get("bibliografia_unidad") or [],
                20,
                "bibliografía de la unidad",
                str(unidad.get("numero", "")),
            )
            for punto in unidad.get("puntos") or []:
                self._crear_punto(punto, numeros, unidad)
                if punto.get("bibliografia"):
                    self._crear_bibliografia(
                        punto["bibliografia"],
                        36,
                        "bibliografía del punto",
                        punto.get("codigo"),
                    )
                for subpunto in punto.get("subpuntos") or []:
                    self._crear_subpunto(subpunto, 36)
                    if subpunto.get("bibliografia"):
                        self._crear_bibliografia(
                            subpunto["bibliografia"],
                            52,
                            "bibliografía del subpunto",
                            subpunto.get("codigo"),
                        )
            self._cerrar_seccion()

        general: list[int] = []
        for indice, cita in enumerate(citas):
            if (cita.get("alcance_nodo") or {}).get("tipo") == "general":
                general.append(indice)
        for identificador in parsed.get("bibliografia_general") or []:
            indice = self._resolver_cita(identificador, None)
            if indice is not None and indice not in general:
                general.append(indice)
        if general:
            self._nueva_seccion()
            self._bloque("BIBLIOGRAFÍA GENERAL")
            for indice in general:
                if indice in self._ids_referenciados:
                    continue
                self._crear_cita(self.estados_citas[indice], 20)
                self._ids_referenciados.add(indice)
            self._cerrar_seccion()

        sin_ubicar = [
            indice for indice in range(len(citas)) if indice not in self._ids_referenciados
        ]
        if sin_ubicar:
            self._nueva_seccion()
            self._bloque("CITAS SIN UBICAR")
            for indice in sin_ubicar:
                self._crear_cita(self.estados_citas[indice], 20)
                self._ids_referenciados.add(indice)
            self._cerrar_seccion()

        if not citas:
            self._nueva_seccion()
            tk.Label(
                self._contenedor_actual or self.lienzo,
                text="El parser no detectó citas.",
                bg=BG,
                fg=MUTED,
                anchor="w",
            ).pack(fill="x", padx=8, pady=4)
            self._cerrar_seccion()

        self._nueva_seccion()
        self._bloque("CALIDAD Y CITAS RECHAZADAS")
        self._crear_calidad_y_rechazos(parsed)
        self._cerrar_seccion()

        if self._desaparecidos:
            self._nueva_seccion()
            self._bloque("DESAPARECIDOS DEL REGISTRO")
            for entrada in self._desaparecidos:
                marco = tk.Frame(
                    self._contenedor_actual or self.lienzo,
                    bg="#fbefef",
                    highlightthickness=1,
                    highlightbackground="#d6a5a5",
                )
                marco.pack(fill="x", padx=(20, 4), pady=(0, 4))
                tk.Label(
                    marco,
                    text=f"✕ {entrada.get('clave') or '(sin clave)'}",
                    bg="#fbefef",
                    fg="#a34a4a",
                    anchor="w",
                    font=("DejaVu Sans", 9, "bold"),
                ).pack(fill="x", padx=8, pady=(4, 0))
                tk.Label(
                    marco,
                    text=f"antes: {str(entrada.get('texto') or '')[:180]}",
                    bg="#fbefef",
                    fg="#8a1f1f",
                    anchor="w",
                    justify="left",
                    wraplength=560,
                    font=("DejaVu Sans", 8),
                ).pack(fill="x", padx=8, pady=(1, 4))
            self._cerrar_seccion()

        for marco in self._secciones:
            self._enlazar_rueda(marco)
        self._reubicar_secciones()

    def _cargar_documento(self, extraido: dict) -> None:
        self.doc.configure(state="normal")
        self.doc.delete("1.0", "end")
        bloques = bloques_documento(extraido)
        if not bloques:
            self.doc.insert("1.0", "(el documento no tiene texto extraído)\n")
        for texto, tag in bloques:
            self.doc.insert("end", texto, tag)
        self.doc.configure(state="disabled")
        linea_final = int(self.doc.index("end-1c").split(".")[0])
        while linea_final > 1 and not self.doc.get(
            f"{linea_final}.0", f"{linea_final}.end"
        ).strip():
            linea_final -= 1
        if self.doc.get(f"{linea_final}.0", f"{linea_final}.end"):
            self.doc.tag_add(
                "relleno_final", f"{linea_final}.0", f"{linea_final}.end"
            )
        self.doc.yview_moveto(0)
        self._texto_panel = self.doc.get("1.0", "end-1c")
        (
            self._texto_busqueda,
            self._mapa_busqueda,
            self._saltos_busqueda,
        ) = indice_busqueda_flexible(self._texto_panel)
        self._separadores = [
            (coincidencia.start(), int(coincidencia.group(1)))
            for coincidencia in PATRON_PAGINA.finditer(self._texto_panel)
        ]
        self._limpiar_busqueda(
            resetear_entrada=True, limpiar_historial=True
        )

    # ------------------------------------------------------------- buscador
    def _limpiar_busqueda(
        self, resetear_entrada: bool = False, limpiar_historial: bool = False
    ) -> None:
        self.doc.tag_remove("coincidencia", "1.0", "end")
        self.doc.tag_remove("busqueda_activa", "1.0", "end")
        if limpiar_historial and self.historial is not None:
            self.historial.limpiar()
        self.coincidencias = []
        self.indice_activo = -1
        self._consulta_actual = ""
        self.lbl_contador_busqueda.configure(text="")
        self.lbl_pagina.configure(text="")
        self.lbl_contexto.configure(text="")
        if resetear_entrada:
            self.var_busqueda.set("")

    def _archivar_busqueda_actual(self) -> None:
        """La búsqueda vigente pasa a historial antes de la siguiente."""
        if self.coincidencias and self.historial is not None:
            self.historial.archivar(
                [(inicio, fin) for inicio, fin, _offset in self.coincidencias]
            )
        self.doc.tag_remove("coincidencia", "1.0", "end")
        self.doc.tag_remove("busqueda_activa", "1.0", "end")

    def limpiar_marcas(self) -> None:
        """Borra el historial de resaltados; no toca el texto del documento."""
        if self.historial is not None:
            self.historial.limpiar()

    def buscar(self) -> None:
        consulta = normalizar_consulta(self.var_busqueda.get())
        if not consulta or not self._texto_busqueda:
            self._limpiar_busqueda()
            return
        self._archivar_busqueda_actual()
        self._limpiar_busqueda()
        self._consulta_actual = consulta
        encontrados: list[tuple[str, str, int]] = []
        for posicion, fin_normal in _buscar_flexible(
            self._texto_busqueda, consulta, self._saltos_busqueda
        ):
            inicio_caracter = self._mapa_busqueda[posicion]
            fin_caracter = self._mapa_busqueda[fin_normal - 1] + 1
            inicio = self.doc.index(f"1.0 + {inicio_caracter} chars")
            fin = self.doc.index(f"1.0 + {fin_caracter} chars")
            encontrados.append((inicio, fin, inicio_caracter))
        self.coincidencias = encontrados
        if not encontrados:
            self.lbl_contador_busqueda.configure(text="sin coincidencias")
            return
        for inicio, fin, _offset in encontrados:
            self.doc.tag_add("coincidencia", inicio, fin)
        self.indice_activo = 0
        self._mostrar_coincidencia()

    def _mostrar_coincidencia(self) -> None:
        if not self.coincidencias:
            return
        inicio, fin, offset = self.coincidencias[self.indice_activo]
        self.doc.tag_remove("busqueda_activa", "1.0", "end")
        self.doc.tag_add("busqueda_activa", inicio, fin)
        self.doc.tag_raise("busqueda_activa")
        # Solo se mueve el scroll; el contenido del documento no se toca.
        # La línea de la coincidencia queda 3 líneas de display más abajo
        # del borde superior (si hay 3 líneas arriba; si no, lo máximo posible).
        linea = int(self.doc.index(inicio).split(".")[0])
        self.doc.yview(f"{linea_con_margen(linea)}.0")
        total = len(self.coincidencias)
        self.lbl_contador_busqueda.configure(text=f"{self.indice_activo + 1} de {total}")
        pagina = pagina_en(offset, self._separadores)
        tramo = self.doc.get(inicio, fin)
        rango_pagina = etiqueta_pagina(pagina, self._visor_total) or "pág. PDF ?"
        self.lbl_pagina.configure(
            text=f"{rango_pagina} · {len(tramo)} caracteres"
        )
        self._mostrar_contexto(inicio)

    def _mostrar_contexto(self, indice: str) -> None:
        try:
            linea = int(self.doc.index(indice).split(".")[0])
        except (tk.TclError, ValueError):
            self.lbl_contexto.configure(text="")
            return
        lineas = self._texto_panel.split("\n")

        def recorta(texto: str, limite: int = 110) -> str:
            limpio = " ".join(texto.split())
            return limpio[:limite] + ("…" if len(limpio) > limite else "")

        partes: list[str] = []
        if linea >= 2:
            partes.append(recorta(lineas[linea - 2]))
        actual = lineas[linea - 1] if linea - 1 < len(lineas) else ""
        partes.append(">> " + " ".join(actual.split()))
        if linea < len(lineas):
            partes.append(recorta(lineas[linea]))
        self.lbl_contexto.configure(text="\n".join(parte for parte in partes if parte.strip()))

    def anterior(self) -> None:
        self._navegar(-1)

    def siguiente(self) -> None:
        self._navegar(1)

    def _navegar(self, paso: int) -> None:
        consulta = normalizar_consulta(self.var_busqueda.get())
        if not self.coincidencias or consulta != self._consulta_actual:
            self.buscar()
            return
        self.indice_activo = (self.indice_activo + paso) % len(self.coincidencias)
        self._mostrar_coincidencia()

    def buscar_texto(self, texto: str) -> None:
        """Botón chico de cada fila: llena el buscador y busca. No toca el portapapeles."""
        self.var_busqueda.set(texto)
        self.entrada_busqueda.focus_set()
        self.entrada_busqueda.selection_range(0, "end")
        self.buscar()

    # ------------------------------------------------------------ contadores
    def _resumen(self, filas: list[dict]) -> tuple[int, int, int, int, int]:
        total = len(filas)
        correctos = sum(1 for f in filas if f["var_correcto"].get())
        incompletos = sum(1 for f in filas if f["var_incompleto"].get())
        falsos = sum(1 for f in filas if f["var_falso"].get())
        sin_revisar = total - correctos - incompletos - falsos
        return total, correctos, incompletos, falsos, sin_revisar

    def contar(self) -> None:
        tm, cm, im, fm, sm = self._resumen(self.filas_encabezado)
        tu, cu, iu, fu, su = self._resumen(self.filas_unidades)
        tp, cp, ip, fp, sp = self._resumen(self.filas_puntos)
        tc, cc, ic, fc, sc = self._resumen(self.filas_citas)
        resumen, pendientes_bloque = self._actualizar_resumen_registro()

        def sufijo(bloque: str) -> str:
            cantidad = pendientes_bloque.get(bloque, 0)
            return f" · {cantidad} con campos pendientes" if cantidad else ""

        self.var_metadatos.set(
            f"Metadatos {tm} total · {cm} correctos · {im} incompletos · "
            f"{fm} falsos · {sm} sin revisar{sufijo('metadatos')}"
        )
        self.var_encabezado_resumen.set(
            f"metadatos {tm} · {cm + im + fm} revisados{sufijo('metadatos')}"
        )
        self.var_unidades.set(
            f"Unidades {tu} total · {cu} correctos · {iu} incompletos · "
            f"{fu} falsos · {su} sin revisar{sufijo('unidades')}"
        )
        self.var_puntos.set(
            f"Puntos {tp} total · {cp} correctos · {ip} incompletos · "
            f"{fp} falsos · {sp} sin revisar{sufijo('puntos')}"
        )
        self.var_citas.set(
            f"Citas {tc} total · {cc} correctos · {ic} incompletos · "
            f"{fc} falsos · {sc} sin revisar{sufijo('citas')}"
        )
        self.var_revisado.set(f"revisado: {resumen['porcentaje']} %")
        sin_categoria = sum(
            1 for f in self.filas_citas if not (f.get("categoria_elegida") or "").strip()
        )
        self.var_citas_sin_categoria.set(f"citas sin categoría: {sin_categoria}")
        for fila in self.filas_unidades:
            etiqueta = fila.get("bib_label")
            if etiqueta is not None:
                etiqueta.configure(
                    text=self._resumen_bibliografia(
                        fila.get("bib_ids") or [], fila.get("bib_codigo")
                    )
                )

    def _actualizar_resumen_registro(self) -> tuple[dict, dict[str, int]]:
        bloques = {
            "metadatos": list(self.filas_encabezado),
            "unidades": list(self.filas_unidades),
            "puntos": list(self.filas_puntos),
            "citas": [
                fila
                for estado in self.filas_citas
                for fila in estado.get("filas") or []
            ],
        }
        filas = [fila for bloque in bloques.values() for fila in bloque]
        resumen = resumir_registro(filas, len(self._desaparecidos))
        pendientes_bloque = {
            nombre: sum(
                1
                for fila in bloque
                if (fila.get("sync") or {}).get("pending")
            )
            for nombre, bloque in bloques.items()
        }
        desaparecidos = resumen["desaparecidos"]
        self.var_desaparecidos.set(
            f"· {desaparecidos} desaparecida"
            + ("s" if desaparecidos != 1 else "")
            if desaparecidos
            else ""
        )
        if (
            resumen["total"]
            and resumen["pendientes"] == 0
            and desaparecidos == 0
        ):
            version = self._version_previa
            if version:
                self.var_registro.set(f"nada nuevo desde v{version}")
            else:
                self.var_registro.set("nada nuevo desde la versión previa")
            return resumen, pendientes_bloque
        sufijo = ""
        if (
            resumen["pendientes"] == 0
            and resumen["nuevos"] == 0
            and desaparecidos == 0
            and resumen["total"]
        ):
            sufijo = (
                f" · [{resumen['porcentaje']}% auditado con v{PARSER_VERSION}]"
            )
        self.var_registro.set(
            f"auditado {resumen['auditadas']}/{resumen['total']} · "
            f"pendiente {resumen['pendientes']} "
            f"({resumen['cambiados']} cambiados, "
            f"{resumen['campos_nuevos']} campos nuevos) · "
            f"nuevos {resumen['nuevos']} · desaparecidos {desaparecidos}{sufijo}"
        )
        return resumen, pendientes_bloque

    def _filas_visibles(self) -> list[dict]:
        if not hasattr(self, "lienzo"):
            return []
        top = self.lienzo.winfo_rooty()
        bottom = top + self.lienzo.winfo_height()
        filas = self.filas_encabezado + self.filas_unidades + self.filas_puntos
        for estado in self.estados_citas.values():
            filas.extend(estado["filas"])
        return [
            fila
            for fila in filas
            if fila["frame"].winfo_ismapped()
            and fila["frame"].winfo_rooty() < bottom
            and fila["frame"].winfo_rooty() + fila["frame"].winfo_height() > top
        ]

    def marcar_visibles(self) -> None:
        visibles = self._filas_visibles()
        unicos: list[dict] = []
        vistos: set[int] = set()
        for fila in visibles:
            estado = fila.get("estado_cita")
            clave = id(estado) if estado is not None else id(fila)
            if clave in vistos:
                continue
            vistos.add(clave)
            unicos.append(fila)
        if not unicos:
            messagebox.showinfo("Fénix", "No hay filas visibles para marcar.")
            return
        if not messagebox.askyesno(
            "Fénix",
            f"¿Marcar {len(unicos)} fila(s) visibles como correctas?\n\n"
            "Esto desmarca cualquier error en esas filas.",
        ):
            return
        for fila in unicos:
            estado = fila.get("estado_cita")
            if estado is not None:
                estado["var_correcto"].set(True)
                estado["var_incompleto"].set(False)
                estado["var_falso"].set(False)
                estado["incompleto_auto"] = False
                estado["revision"] = "masiva"
                for duplicada in estado["filas"]:
                    self._aplicar_estado(duplicada, "correcto")
            else:
                fila["var_correcto"].set(True)
                fila["var_incompleto"].set(False)
                fila["var_falso"].set(False)
                fila["incompleto_auto"] = False
                self._aplicar_estado(fila, "correcto")
        self.contar()

    # ------------------------------------------------------------- guardado
    def _estado_para_json(self, fila: dict) -> str:
        """Estado final coherente, aunque un evento de edición se haya perdido."""
        if "editor" in fila:
            correcto = fila["editor"].get("1.0", "end-1c")
            nota = fila["nota"].get()
        else:
            correcto = fila.get("correcto", "")
            nota = fila.get("nota", "")
        return estado_verificacion(self._estado_fila(fila), correcto, nota)

    def _entrada_actual(
        self,
        fila: dict,
        tipo: str,
        texto: str,
        campos: list[str],
        estado_cita: dict | None = None,
    ) -> dict:
        soporte = fila
        if estado_cita is not None:
            soporte = estado_cita["filas"][0] if estado_cita.get("filas") else fila
        previo = (soporte.get("sync") or {}).get("entry") if soporte else None
        if "editor" in fila:
            correcto = fila["editor"].get("1.0", "end-1c")
            nota = fila["nota"].get()
        else:
            correcto = fila.get("correcto", "")
            nota = fila.get("nota", "")
        actual = {
            "clave": (soporte.get("clave_registro") if soporte else None)
            or fila.get("clave_registro")
            or "",
            "tipo": tipo,
            "texto": texto,
            "firma_texto": firma_texto(texto),
            "campos": list(campos),
            "estado": self._estado_para_json(fila),
            "correcto": correcto,
            "nota": nota,
            "categoria": fila.get("categoria_elegida")
            if estado_cita is not None
            else fila.get("categoria"),
            "pertenece_a": list(fila.get("pertenece") or [])
            if estado_cita is not None
            else [],
            "asociacion_incorrecta": bool(fila.get("asociacion_incorrecta"))
            if estado_cita is not None
            else False,
            "revision": (
                estado_cita.get("revision")
                if estado_cita is not None
                else fila.get("revision", "individual")
            ),
            "revision_origen": (
                estado_cita.get("revision_origen")
                if estado_cita is not None
                else fila.get("revision_origen", "declaracion_usuaria")
            ),
        }
        tocado = bool(soporte.get("tocado")) if soporte else False
        extra = soporte.get("auditado_extra") if soporte else set()
        return fusionar_entrada(
            previo,
            actual,
            tocado,
            extra,
            PARSER_VERSION,
            PARSER_HASH,
        )

    def _armar_encabezado(self) -> tuple[dict, dict[str, dict]]:
        """Bloque firmable del encabezado, con los valores crudos del parser."""
        encabezado: dict = {}
        entradas: dict[str, dict] = {}
        for fila in self.filas_encabezado:
            info = fila.get("encabezado") or {}
            texto = fila.get("texto_registro") or ""
            entrada = self._entrada_actual(
                fila, "encabezado", texto, CAMPOS_REGISTRO["encabezado"]
            )
            entradas[entrada["clave"]] = entrada
            datos = {
                "valor": info.get("valor"),
                "estado": self._estado_para_json(fila),
                "correcto": fila["editor"].get("1.0", "end-1c"),
                "nota": fila["nota"].get(),
                **entrada,
            }
            tipo = info.get("tipo")
            if tipo in ("equipo", "rechazada"):
                clave = "equipo" if tipo == "equipo" else "citas_rechazadas"
                encabezado.setdefault(clave, {})[str(info.get("indice"))] = datos
            else:
                clave = info.get("clave")
                if not clave:
                    continue
                encabezado[clave] = datos
        return encabezado, entradas

    def _armar(self) -> dict:
        encabezado, entradas = self._armar_encabezado()
        unidades = []
        for f in self.filas_unidades:
            entrada = self._entrada_actual(
                f, "unidad", f.get("texto_registro") or "", ["texto"]
            )
            entradas[entrada["clave"]] = entrada
            unidades.append(
                {
                    "codigo": f["codigo"],
                    "parser": f["parser"],
                    "estado": self._estado_para_json(f),
                    "es_unidad": not f["var_falso"].get(),
                    "tipo_real": f["tipo"].get(),
                    "correcto": f["editor"].get("1.0", "end-1c"),
                    "nota": f["nota"].get(),
                    **entrada,
                }
            )
        puntos = []
        for f in self.filas_puntos:
            entrada = self._entrada_actual(
                f, "punto", f.get("texto_registro") or "", ["texto"]
            )
            entradas[entrada["clave"]] = entrada
            puntos.append(
                {
                    "codigo": f["codigo"],
                    "parser": f["parser"],
                    "estado": self._estado_para_json(f),
                    "es_punto": not f["var_falso"].get(),
                    "unidad_correcta": f["unidad"].get(),
                    "correcto": f["editor"].get("1.0", "end-1c"),
                    "nota": f["nota"].get(),
                    **entrada,
                }
            )
        bibliografia = []
        for f in self.filas_citas:
            self._sincronizar_cita(f)
            entrada = self._entrada_actual(
                f,
                "cita",
                f["cruda"],
                CAMPOS_REGISTRO["cita"],
                estado_cita=f,
            )
            entradas[entrada["clave"]] = entrada
            item = {
                "indice": f["indice"],
                "cruda": f["cruda"],
                "estado": self._estado_para_json(f),
                "revision": f["revision"],
                "categoria": entrada.get("categoria"),
                "pertenece_a": list(f["pertenece"]),
                "asociacion_incorrecta": bool(f["asociacion_incorrecta"]),
                "correcto": f["correcto"],
                "nota": f["nota"],
                **entrada,
            }
            rotulo = (f.get("cita") or {}).get("rotulo")
            if rotulo is not None:
                item["rotulo"] = rotulo
            bibliografia.append(item)
        observaciones = (
            self.observaciones.get("1.0", "end-1c") if self.observaciones is not None else ""
        )
        registro = dict(self._registro_previo)
        registro.update(entradas)
        return construir_salida(
            self.documento.name if self.documento else "",
            self.proyecto,
            unidades,
            puntos,
            bibliografia,
            observaciones,
            encabezado=encabezado,
            registro=registro,
        )

    def guardar(self) -> None:
        if not self.cargado:
            self.var_guardado.set("No hay documento cargado para guardar.")
            return
        self._cancelar_avance()
        malas = self._citas_con_pertenece_invalido()
        if malas:
            estado, invalidos = malas[0]
            detalle = ", ".join(invalidos)
            self.var_guardado.set(
                f"No se guardó: código(s) inexistente(s) en pertenece a: {detalle}"
            )
            messagebox.showwarning(
                "Fénix",
                "Hay códigos que no existen en el documento: "
                f"{detalle}.\n\nCorregí «pertenece a» antes de guardar.",
            )
            if estado["filas"]:
                self._activar(estado["filas"][0])
            entrada = estado.get("widget_pertenece_entry")
            if entrada is not None:
                entrada.focus_set()
                entrada.selection_range(0, "end")
            return
        destino = self._json_verificacion(self.documento) if self.documento else (
            Path.home() / "Desktop" / f"verificacion-{self.proyecto}.json"
        )
        existia = destino.exists()
        respaldo = destino.with_name(destino.name + ".pasada1")
        copiado = False
        if existia:
            try:
                # La primera pasada es la verdad de referencia: solo se copia
                # una vez y nunca se pisa.
                if not respaldo.exists():
                    respaldo.write_bytes(destino.read_bytes())
                    copiado = True
                    print(f"[pasada1] {respaldo}")
            except OSError as exc:
                self.var_guardado.set(
                    f"No se pudo respaldar el JSON anterior: {exc}"
                )
                return
        try:
            destino.parent.mkdir(parents=True, exist_ok=True)
            datos = self._armar()
            destino.write_text(
                json.dumps(datos, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001
            self.var_guardado.set(f"No se pudo guardar: {exc}")
            print(f"[error] al guardar: {exc}", file=sys.stderr)
            return
        if copiado:
            self.var_guardado.set(
                f"Guardado · copia de la pasada 1 en {respaldo.name}"
            )
        elif existia and respaldo.exists():
            self.var_guardado.set(
                f"Guardado · la copia .pasada1 ya existía: {respaldo.name}"
            )
        else:
            self.var_guardado.set(f"Guardado: {destino}")
        print(f"[guardado] {destino}")
        if not self.modo_lote:
            return
        siguiente = self._siguiente_pendiente(self.indice_documento + 1)
        nombre = (
            self.documentos[siguiente].name if siguiente is not None else "fin de la lista"
        )
        self._estado(f"guardado · siguiente: {nombre}")
        self._avance_id = self.after(1200, self._avanzar_tras_guardado)

    def _avanzar_tras_guardado(self) -> None:
        self._avance_id = None
        siguiente = self._siguiente_pendiente(self.indice_documento + 1)
        if siguiente is None:
            self._mostrar_cierre()
        else:
            self._ir_a_indice(siguiente)

    def _resumen_documentos(self) -> dict:
        correctos = incompletos = falsos = sin_revisar = revisados = 0
        metadatos = 0
        detalle = []
        for documento in self.documentos:
            ruta = self._json_verificacion(documento)
            if not ruta.exists():
                detalle.append({"archivo": documento.name, "revisado": False})
                continue
            try:
                datos = json.loads(ruta.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                detalle.append(
                    {"archivo": documento.name, "revisado": False, "error": str(exc)}
                )
                continue
            revisados += 1
            # Se recalculan desde las filas: los JSON viejos traen contadores
            # que no conocían ``incompleto``.
            contadores_doc = contadores(
                datos.get("unidades") or [],
                datos.get("puntos") or [],
                datos.get("bibliografia") or [],
                datos.get("encabezado") or {},
            )
            metadatos += contadores_doc.get("metadatos", 0)
            correctos += (
                contadores_doc.get("unidades_correctas", 0)
                + contadores_doc.get("puntos_correctos", 0)
                + contadores_doc.get("citas_correctas", 0)
                + contadores_doc.get("metadatos_correctos", 0)
            )
            incompletos += (
                contadores_doc.get("unidades_incompletas", 0)
                + contadores_doc.get("puntos_incompletos", 0)
                + contadores_doc.get("citas_incompletas", 0)
                + contadores_doc.get("metadatos_incompletos", 0)
            )
            falsos += (
                contadores_doc.get("unidades_falsas", 0)
                + contadores_doc.get("puntos_falsos", 0)
                + contadores_doc.get("citas_falsas", 0)
                + contadores_doc.get("metadatos_falsos", 0)
            )
            sin_revisar += (
                contadores_doc.get("unidades_sin_revisar", 0)
                + contadores_doc.get("puntos_sin_revisar", 0)
                + contadores_doc.get("citas_sin_revisar", 0)
                + contadores_doc.get("metadatos_sin_revisar", 0)
            )
            detalle.append(
                {
                    "archivo": documento.name,
                    "revisado": True,
                    "contadores": contadores_doc,
                }
            )
        return {
            "documentos": len(self.documentos),
            "revisados": revisados,
            "metadatos": metadatos,
            "correctos": correctos,
            "incompletos": incompletos,
            "falsos": falsos,
            "sin_revisar": sin_revisar,
            "detalle": detalle,
        }

    def _mostrar_cierre(self) -> None:
        self._cancelar_avance()
        self.cargando = False
        self.cargado = False
        self._resumen_final = self._resumen_documentos()
        self._limpiar()
        self._limpiar_documento()
        self._paned.pack_forget()
        self._barra_bottom.pack_forget()
        if self._marco_modo_plantilla is not None:
            self._marco_modo_plantilla.pack_forget()
        if self._caja_modos is not None:
            self._caja_modos.pack_forget()
        if self._cierre is not None:
            self._cierre.destroy()
        resumen = self._resumen_final
        self._cierre = ttk.Frame(self, padding=(30, 24))
        self._cierre.pack(fill="both", expand=True)
        ttk.Label(self._cierre, text="Revisión terminada", style="Titulo.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            self._cierre,
            text=(
                f"{resumen['metadatos']} metadatos · "
                f"{resumen['revisados']} revisados · {resumen['correctos']} correctos · "
                f"{resumen['incompletos']} incompletos · "
                f"{resumen['falsos']} falsos · {resumen['sin_revisar']} sin revisar"
            ),
            font=("DejaVu Sans", 12),
        ).pack(anchor="w", pady=(18, 4))
        ttk.Label(
            self._cierre,
            text=(
                f"{resumen['documentos']} documento(s) en la carpeta · "
                f"{resumen['documentos'] - resumen['revisados']} sin JSON"
            ),
            style="Muted.TLabel",
        ).pack(anchor="w")
        ttk.Button(
            self._cierre, text="Guardar resumen", command=self.guardar_resumen
        ).pack(anchor="w", pady=(18, 6))
        ttk.Label(
            self._cierre, textvariable=self.var_resumen, style="Muted.TLabel"
        ).pack(anchor="w")
        self.var_doc.set("")
        self.var_estado.set("lista terminada")

    def guardar_resumen(self) -> None:
        resumen = self._resumen_final or self._resumen_documentos()
        nombre = fenix_slug(self.carpeta.name if self.carpeta else self.proyecto)
        destino = Path.home() / "Desktop" / f"verificacion-resumen-{nombre}.json"
        datos = {
            "carpeta": str(self.carpeta) if self.carpeta else "",
            "generado": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            **resumen,
        }
        try:
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(
                json.dumps(datos, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            self.var_resumen.set(f"No se pudo guardar el resumen: {exc}")
            return
        self.var_resumen.set(f"Resumen guardado: {destino}")
        print(f"[resumen] {destino}")

    def abrir_carpeta(self) -> None:
        carpeta = Path.home() / "Desktop"
        try:
            subprocess.Popen(["xdg-open", str(carpeta)], start_new_session=True)
        except OSError as exc:
            self.var_guardado.set(f"No se pudo abrir la carpeta: {exc}")

    # -------------------------------------------------------- código parser
    def _datos_parser_guardados(self) -> dict:
        if not self.documento:
            return {}
        ruta = self._ruta_proyecto() / "work" / "parsed.json"
        try:
            return json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _alternar_panel_codigo(self) -> None:
        if self._panel_codigo is not None and self._panel_codigo.winfo_exists():
            self._cerrar_panel_codigo()
            return
        self._crear_panel_codigo()

    def _cerrar_panel_codigo(self) -> None:
        if self._panel_codigo is not None:
            try:
                self._panel_codigo.destroy()
            except tk.TclError:
                pass
        self._panel_codigo = None
        self._codigo_texto = None
        self._codigo_lineas = None
        self._codigo_selector = None
        self.var_codigo_busqueda.set("")
        self.var_codigo_contador.set("")
        self._codigo_coincidencias = []
        self._codigo_indice = -1
        self._lente_hallazgos = []
        self._lente_lista = None
        self._banda_codigo = None
        self._banda_codigo_label = None
        self._banda_codigo_boton = None
        self.var_lente_resumen.set("")

    def _base_codigo(self) -> Path:
        if self._parser_src is not None:
            return self._parser_src.parent
        return REPO / "engine" / "fenix_engine"

    def _modulos_codigo(self) -> list[str]:
        if self._parser_src is not None:
            return [self._parser_src.name]
        return modulos_engine()

    def _actualizar_banda_codigo(self, ruta: Path) -> None:
        datos = self._datos_parser_guardados()
        estado, mensaje = estado_banda_archivo(
            datos.get("parser_version"),
            datos.get("parser_hash"),
            PARSER_VERSION,
            PARSER_HASH,
            ruta,
            RUTA_PARSER,
        )
        colores = {
            "verde": ("#e6f4ea", "#1e5b3a"),
            "rojo": ("#fdecea", "#8a1f1f"),
            "ambar": ("#fff4e0", "#7a5a1f"),
            "ajeno": ("#fdecea", "#8a1f1f"),
        }
        fondo, tinta = colores[estado]
        self._banda_codigo.configure(bg=fondo)
        self._banda_codigo_label.configure(text=mensaje, bg=fondo, fg=tinta)
        if estado in ("rojo", "ambar"):
            self._banda_codigo_boton.pack(side="right", padx=(8, 0))
        else:
            self._banda_codigo_boton.pack_forget()

    def _texto_documento(self) -> str:
        try:
            return self.doc.get("1.0", "end-1c")
        except (AttributeError, tk.TclError):
            return ""

    def _crear_panel_codigo(self) -> None:
        top = tk.Toplevel(self)
        top.title("Código del parser")
        top.geometry("1040x720+80+30")
        top.transient(self)
        top.protocol("WM_DELETE_WINDOW", self._cerrar_panel_codigo)
        self._panel_codigo = top

        self._banda_codigo = tk.Frame(top, padx=10, pady=8)
        self._banda_codigo.pack(fill="x")
        self._banda_codigo_label = tk.Label(
            self._banda_codigo,
            text="",
            anchor="w",
            justify="left",
            wraplength=940,
            font=("DejaVu Sans", 9),
        )
        self._banda_codigo_label.pack(side="left", fill="x", expand=True)
        self._banda_codigo_boton = tk.Button(
            self._banda_codigo,
            text="reprocesar ahora",
            command=self._reprocesar_desde_panel,
        )

        barra = ttk.Frame(top, padding=(8, 6))
        barra.pack(fill="x")
        ttk.Label(barra, text="archivo", style="Muted.TLabel").pack(side="left")
        modulos = self._modulos_codigo()
        selector = ttk.Combobox(barra, values=modulos, state="readonly", width=26)
        actual = self._codigo_modulo if self._codigo_modulo in modulos else modulos[0]
        selector.set(actual)
        selector.pack(side="left", padx=(6, 12))
        selector.bind(
            "<<ComboboxSelected>>", lambda _e: self._cargar_codigo(selector.get())
        )
        self._codigo_selector = selector
        ttk.Label(barra, text="buscar", style="Muted.TLabel").pack(side="left")
        entrada = ttk.Entry(barra, textvariable=self.var_codigo_busqueda)
        entrada.pack(side="left", fill="x", expand=True, padx=(6, 6))
        entrada.bind("<Return>", lambda _e: self._buscar_codigo())
        ttk.Button(barra, text="Buscar", command=self._buscar_codigo).pack(side="left")
        ttk.Label(
            barra, textvariable=self.var_codigo_contador, style="Muted.TLabel"
        ).pack(side="left", padx=(8, 0))
        top.bind("<Control-f>", lambda _e: (entrada.focus_set(), "break"))

        lente = ttk.Frame(top, padding=(8, 0, 8, 4))
        lente.pack(fill="x")
        ttk.Label(
            lente, textvariable=self.var_lente_resumen, style="Muted.TLabel"
        ).pack(anchor="w")
        fila_lista = ttk.Frame(lente)
        fila_lista.pack(fill="x", pady=(2, 0))
        lista = tk.Listbox(
            fila_lista,
            height=4,
            activestyle="none",
            exportselection=False,
            font=("DejaVu Sans", 8),
            bg="#ffffff",
            fg=FG,
            relief="solid",
            bd=1,
            highlightthickness=0,
        )
        lista.pack(side="left", fill="x", expand=True)
        lista_vsb = ttk.Scrollbar(fila_lista, orient="vertical", command=lista.yview)
        lista_vsb.pack(side="right", fill="y")
        lista.configure(yscrollcommand=lista_vsb.set)
        lista.bind("<<ListboxSelect>>", self._ir_a_hallazgo)
        self._lente_lista = lista

        cuerpo = ttk.Frame(top, padding=(8, 0, 8, 8))
        cuerpo.pack(fill="both", expand=True)
        cuerpo.rowconfigure(0, weight=1)
        cuerpo.columnconfigure(1, weight=1)
        lineas = tk.Text(
            cuerpo,
            width=5,
            wrap="none",
            font=("DejaVu Sans Mono", 9),
            bg=BG_HUE,
            fg=MUTED,
            relief="flat",
            padx=4,
            pady=4,
            takefocus=0,
            highlightthickness=0,
        )
        lineas.grid(row=0, column=0, sticky="ns")
        lineas.configure(state="disabled")
        self._codigo_lineas = lineas
        codigo = tk.Text(
            cuerpo,
            wrap="none",
            font=("DejaVu Sans Mono", 9),
            bg="#ffffff",
            fg=FG,
            relief="flat",
            padx=6,
            pady=4,
            highlightthickness=0,
        )
        codigo.grid(row=0, column=1, sticky="nsew")
        vsb = ttk.Scrollbar(cuerpo, orient="vertical")
        hsb = ttk.Scrollbar(cuerpo, orient="horizontal")
        vsb.grid(row=0, column=2, sticky="ns")
        hsb.grid(row=1, column=1, sticky="ew")

        def sincronizar(first: str, last: str) -> None:
            vsb.set(first, last)
            lineas.yview_moveto(first)

        codigo.configure(yscrollcommand=sincronizar, xscrollcommand=hsb.set)
        vsb.configure(command=codigo.yview)
        hsb.configure(command=codigo.xview)
        codigo.configure(state="disabled")
        self._codigo_texto = codigo
        codigo.tag_configure("codigo_match", background=COINCIDENCIA_BG)
        codigo.tag_configure("codigo_activo", background=ACTIVA_BG)
        codigo.tag_configure("lente_comentario", background="#e3ecf5")
        codigo.tag_configure("lente_codigo", background="#fad7d3")
        codigo.tag_configure("lente_identificador", background="#f7e6bf")
        codigo.tag_configure("lente_activo", underline=True)
        for secuencia in ("<<Copy>>", "<Control-c>"):
            codigo.bind(secuencia, lambda _e: "break")
            lineas.bind(secuencia, lambda _e: "break")
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            lineas.bind(
                secuencia, lambda e, w=codigo: self._rueda_texto(e, w)
            )
        self._cargar_codigo(actual)
        top.lift()
        top.focus_set()

    def _cargar_codigo(self, nombre: str) -> None:
        base = self._base_codigo().resolve()
        ruta = (base / nombre).resolve()
        try:
            ruta.relative_to(base)
        except ValueError:
            return
        if not ruta.is_file():
            return
        try:
            contenido = ruta.read_text(encoding="utf-8")
        except OSError:
            return
        self._codigo_modulo = nombre
        self._actualizar_banda_codigo(ruta)
        codigo = self._codigo_texto
        lineas = self._codigo_lineas
        if codigo is None or lineas is None:
            return
        codigo.configure(state="normal")
        codigo.delete("1.0", "end")
        codigo.insert("1.0", contenido)
        codigo.configure(state="disabled")
        cantidad = contenido.count("\n") + 1
        lineas.configure(state="normal")
        lineas.delete("1.0", "end")
        lineas.insert("1.0", "\n".join(str(i) for i in range(1, cantidad + 1)))
        lineas.configure(state="disabled")
        codigo.yview_moveto(0)
        lineas.yview_moveto(0)
        self._codigo_coincidencias = []
        self._codigo_indice = -1
        self.var_codigo_contador.set("")
        if self._codigo_selector is not None:
            self._codigo_selector.set(nombre)
        self._aplicar_lente(contenido)

    def _aplicar_lente(self, contenido: str) -> None:
        codigo = self._codigo_texto
        if codigo is None:
            return
        for clase in ETIQUETA_CLASE:
            codigo.tag_remove(f"lente_{clase}", "1.0", "end")
        codigo.tag_remove("lente_activo", "1.0", "end")
        if self._lente_lista is not None:
            self._lente_lista.delete(0, "end")

        texto_documento = self._texto_documento()
        if not texto_documento:
            self._lente_hallazgos = []
            self.var_lente_resumen.set(
                "documento aún sin cargar: la lente se calcula al abrir el panel"
            )
            return

        hallazgos = analizar_codigo(contenido, texto_documento)
        self._lente_hallazgos = hallazgos
        for hallazgo in hallazgos:
            codigo.tag_add(
                f"lente_{hallazgo['clase']}",
                hallazgo["inicio"],
                hallazgo["fin"],
            )
            if self._lente_lista is not None:
                texto = hallazgo["texto"]
                if len(texto) > 60:
                    texto = texto[:57] + "…"
                self._lente_lista.insert(
                    "end",
                    f"línea {hallazgo['linea']} · {hallazgo['clase']} · «{texto}»",
                )
        if hallazgos:
            self.var_lente_resumen.set(resumen_lente(hallazgos))
        else:
            self.var_lente_resumen.set(
                "sin coincidencias distintivas con el documento abierto"
            )

    def _ir_a_hallazgo(self, _evento: object | None = None) -> None:
        if self._lente_lista is None or self._codigo_texto is None:
            return
        seleccion = self._lente_lista.curselection()
        if not seleccion:
            return
        indice = seleccion[0]
        if not 0 <= indice < len(self._lente_hallazgos):
            return
        hallazgo = self._lente_hallazgos[indice]
        codigo = self._codigo_texto
        codigo.tag_remove("lente_activo", "1.0", "end")
        codigo.tag_add("lente_activo", hallazgo["inicio"], hallazgo["fin"])
        codigo.tag_raise("lente_activo")
        codigo.yview(f"{linea_con_margen(hallazgo['linea'])}.0")
        codigo.focus_set()

    def _buscar_codigo(self) -> None:
        codigo = self._codigo_texto
        if codigo is None:
            return
        codigo.tag_remove("codigo_match", "1.0", "end")
        codigo.tag_remove("codigo_activo", "1.0", "end")
        self._codigo_coincidencias = []
        self._codigo_indice = -1
        consulta = self.var_codigo_busqueda.get().strip()
        if not consulta:
            self.var_codigo_contador.set("")
            return
        contenido = codigo.get("1.0", "end-1c")
        aguja = consulta.casefold()
        base = contenido.casefold()
        posicion = base.find(aguja)
        while posicion >= 0:
            inicio = codigo.index(f"1.0 + {posicion} chars")
            fin = codigo.index(f"1.0 + {posicion + len(consulta)} chars")
            codigo.tag_add("codigo_match", inicio, fin)
            self._codigo_coincidencias.append((inicio, fin))
            posicion = base.find(aguja, posicion + len(consulta))
        if not self._codigo_coincidencias:
            self.var_codigo_contador.set("sin coincidencias")
            return
        self._codigo_indice = 0
        self._mostrar_coincidencia_codigo()

    def _mostrar_coincidencia_codigo(self) -> None:
        codigo = self._codigo_texto
        if codigo is None or not self._codigo_coincidencias:
            return
        inicio, fin = self._codigo_coincidencias[self._codigo_indice]
        codigo.tag_remove("codigo_activo", "1.0", "end")
        codigo.tag_add("codigo_activo", inicio, fin)
        codigo.tag_raise("codigo_activo")
        linea = int(codigo.index(inicio).split(".")[0])
        codigo.yview(f"{linea_con_margen(linea)}.0")
        total = len(self._codigo_coincidencias)
        self.var_codigo_contador.set(
            f"{self._codigo_indice + 1} de {total}"
        )

    def _reprocesar_desde_panel(self) -> None:
        if not self.documento:
            return
        self._cerrar_panel_codigo()
        self._ejecutar_pipeline(
            self._generacion,
            f"parser actualizado: reprocesando {self.documento.name}",
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Verificación humana de unidades, puntos y citas del parser."
    )
    parser.add_argument(
        "ruta",
        nargs="?",
        type=Path,
        help="programa .pdf/.docx/.odt o carpeta con documentos",
    )
    parser.add_argument("--proyecto", help="id del proyecto (por defecto, el nombre del archivo)")
    parser.add_argument(
        "--empezar-en",
        metavar="NOMBRE_O_RUTA",
        help=(
            "documento por el que arrancar aunque ya tenga JSON "
            "(nombre, tallo, slug o ruta)"
        ),
    )
    parser.add_argument(
        "--parser-src",
        metavar="RUTA",
        type=Path,
        help="archivo alternativo del parser (solo para probar la lente)",
    )
    args = parser.parse_args(argv)

    ruta = args.ruta.expanduser() if args.ruta else None
    if ruta is not None and not ruta.exists():
        print(f"[error] no existe la ruta: {ruta}", file=sys.stderr)
        raise SystemExit(2)

    if ruta is not None and ruta.is_dir():
        app = Verificador(
            carpeta=ruta,
            empezar_en=args.empezar_en,
            parser_src=args.parser_src,
        )
    else:
        app = Verificador(
            documento=ruta,
            proyecto=args.proyecto,
            empezar_en=args.empezar_en,
            parser_src=args.parser_src,
        )
    app.mainloop()


if __name__ == "__main__":
    main()
