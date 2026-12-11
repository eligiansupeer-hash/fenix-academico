#!/usr/bin/env python3
"""Verificador humano de lo que produjo el parser.

Ventana de dos paneles:

  - izquierda: una fila por unidad y por punto, con casillas para marcar
    errores, un editor multilínea para la corrección y una nota;
  - derecha: el texto completo del documento, legible, seleccionable y
    copiable (la copia la hace la usuaria con Ctrl+C: la app no toca el
    portapapeles).

Abajo, contadores en vivo y dos botones: guardar el JSON de verificación y
abrir la carpeta donde quedó. La UI no procesa: llama a los verbos del motor
en un hilo y muestra lo que reportan.

Uso:
    python console/verificador.py <archivo.pdf|docx> [--proyecto nombre]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import traceback
import unicodedata
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.paths import home as fenix_home  # noqa: E402
from fenix_engine.paths import slug as fenix_slug  # noqa: E402

TITULO = "Fénix · Verificación"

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


# --------------------------------------------------------------------- datos
def contadores(unidades: list[dict], puntos: list[dict], bibliografia: list[dict]) -> dict:
    """Cuenta el estado actual. Función pura: la usa la UI y los tests."""
    return {
        "unidades": len(unidades),
        "unidades_falsas": sum(1 for u in unidades if not u.get("es_unidad", True)),
        "puntos": len(puntos),
        "puntos_falsos": sum(1 for p in puntos if not p.get("es_punto", True)),
        "puntos_corregidos": sum(
            1
            for p in puntos
            if (p.get("correcto") or "").strip() or (p.get("unidad_correcta") or "").strip()
        ),
        "citas_sin_categoria": sum(
            1 for b in bibliografia if not (b.get("categoria") or "").strip()
        ),
    }


def construir_salida(
    documento: str,
    proyecto: str,
    unidades: list[dict],
    puntos: list[dict],
    bibliografia: list[dict],
    observaciones: str,
    generado: str | None = None,
) -> dict:
    """Arma el JSON de verificación con el esquema fijo. No toca la UI."""
    return {
        "documento": documento,
        "proyecto": proyecto,
        "generado": generado or dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "unidades": unidades,
        "puntos": puntos,
        "bibliografia": bibliografia,
        "contadores": contadores(unidades, puntos, bibliografia),
        "observaciones": observaciones,
    }


def fuente_rectora(extraido: dict) -> dict:
    """Misma fuente que elige el parser: la que dice 'programa', si la hay."""
    fuentes = extraido.get("fuentes") or []
    for fuente in fuentes:
        if "programa" in (fuente.get("archivo") or "").lower() and fuente.get("texto"):
            return fuente
    for fuente in fuentes:
        if fuente.get("texto"):
            return fuente
    return fuentes[0] if fuentes else {}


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


# ------------------------------------------------------------------ interfaz
class Verificador(tk.Tk):
    def __init__(self, documento: Path | None = None, proyecto: str | None = None) -> None:
        super().__init__()
        self.title(TITULO)
        self.geometry("1340x700+8+8")
        self.minsize(980, 600)
        self.configure(bg=BG)

        self.documento = documento
        self.proyecto = fenix_slug(proyecto or (documento.stem if documento else "proyecto"))
        self.cola: queue.Queue[tuple[str, str]] = queue.Queue()
        self.proceso: subprocess.Popen | None = None
        self.filas_unidades: list[dict] = []
        self.filas_puntos: list[dict] = []
        self.filas_citas: list[dict] = []
        self.activo: dict | None = None

        self.var_contadores = tk.StringVar(value="")
        self.var_guardado = tk.StringVar(value="")
        self.var_doc = tk.StringVar(value="")
        self.var_estado = tk.StringVar(value="iniciando…")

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
        estilo.configure("Guardar.TButton", padding=(14, 6))
        estilo.configure("TEntry", fieldbackground="#ffffff", foreground=FG)
        estilo.configure("TCombobox", fieldbackground="#ffffff", foreground=FG)
        self.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.option_add("*TCombobox*Listbox.foreground", FG)

    # -------------------------------------------------------------- layout
    def _construir(self) -> None:
        cab = ttk.Frame(self, padding=(14, 10, 14, 6))
        cab.pack(fill="x")
        ttk.Label(cab, text="Verificación humana del parser", style="Titulo.TLabel").pack(
            side="left"
        )
        ttk.Label(cab, textvariable=self.var_estado, style="Muted.TLabel").pack(
            side="right", padx=(12, 0)
        )
        ttk.Label(cab, textvariable=self.var_doc, style="Muted.TLabel").pack(side="right")

        barra = ttk.Frame(self, padding=(14, 6, 14, 10))
        barra.pack(side="bottom", fill="x")
        barra.columnconfigure(0, weight=1)
        ttk.Label(barra, textvariable=self.var_contadores).grid(
            row=0, column=0, sticky="w"
        )
        acciones = ttk.Frame(barra)
        acciones.grid(row=0, column=1, sticky="e")
        ttk.Button(acciones, text="Guardar", style="Guardar.TButton", command=self.guardar).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(acciones, text="Abrir carpeta", command=self.abrir_carpeta).pack(side="left")
        ttk.Label(barra, textvariable=self.var_guardado, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=14, pady=(0, 4))
        self._panel_izquierdo(paned)
        self._panel_derecho(paned)

    def _panel_izquierdo(self, paned: ttk.Panedwindow) -> None:
        caja = ttk.Frame(paned)
        paned.add(caja, weight=1)

        cabecera = ttk.Frame(caja, padding=(0, 0, 0, 4))
        cabecera.pack(fill="x")
        ttk.Label(cabecera, text="LO QUE PRODUJO EL PARSER", style="Sec.TLabel").pack(
            anchor="w"
        )

        marco = ttk.Frame(caja)
        marco.pack(fill="both", expand=True)
        self.lienzo = tk.Canvas(marco, bg=BG, highlightthickness=0, width=640)
        barra = ttk.Scrollbar(marco, orient="vertical", command=self.lienzo.yview)
        self.lienzo.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.lienzo.pack(side="left", fill="both", expand=True)

        self.interior = tk.Frame(self.lienzo, bg=BG)
        self._ventana = self.lienzo.create_window((0, 0), window=self.interior, anchor="nw")
        self.interior.bind(
            "<Configure>",
            lambda _e: self.lienzo.configure(scrollregion=self.lienzo.bbox("all")),
        )
        self.lienzo.bind(
            "<Configure>",
            lambda e: self.lienzo.itemconfigure(self._ventana, width=e.width),
        )
        for widget in (self.lienzo, self.interior):
            self._enlazar_rueda(widget)

    def _panel_derecho(self, paned: ttk.Panedwindow) -> None:
        caja = ttk.Frame(paned)
        paned.add(caja, weight=2)
        ttk.Label(caja, text="DOCUMENTO COMPLETO", style="Sec.TLabel").pack(
            anchor="w", pady=(0, 4)
        )

        marco = ttk.Frame(caja)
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
        self.doc.configure(state="disabled")

    # ------------------------------------------------------------ helpers
    def _cerrar(self) -> None:
        if self.proceso and self.proceso.poll() is None:
            self.proceso.terminate()
        self.destroy()

    def _ruta_proyecto(self) -> Path:
        return fenix_home() / fenix_slug(self.proyecto)

    def _enlazar_rueda(self, widget: tk.Misc) -> None:
        """Rueda sobre el panel izquierdo; no se engancha a Text/Entry/Combobox."""
        if widget.winfo_class() not in {
            "Text",
            "Entry",
            "TEntry",
            "TCombobox",
            "TScrollbar",
            "Spinbox",
        }:
            widget.bind("<MouseWheel>", self._rueda)
            widget.bind("<Button-4>", self._rueda)
            widget.bind("<Button-5>", self._rueda)
        for hijo in widget.winfo_children():
            self._enlazar_rueda(hijo)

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
                    if dato:
                        self._estado(dato)
                elif tipo == "estado":
                    self._estado(dato)
                elif tipo == "cargar":
                    self._cargar()
                elif tipo == "fin":
                    if self.var_estado.get().startswith("procesando"):
                        self._estado("listo")
                elif tipo == "call":
                    dato()
        except queue.Empty:
            pass
        self.after(80, self._drenar)

    # ----------------------------------------------------------- arranque
    def _arrancar(self) -> None:
        if not self.documento and not (self._ruta_proyecto() / "work" / "parsed.json").exists():
            elegido = filedialog.askopenfilename(
                title="Elegir programa de cátedra",
                filetypes=[("Programas", "*.pdf *.docx *.odt"), ("Todos", "*.*")],
            )
            if not elegido:
                self._estado("sin documento")
                return
            self.documento = Path(elegido)
            self.proyecto = fenix_slug(self.documento.stem)

        if self.documento:
            self.var_doc.set(f"{self.documento.name}  ·  proyecto {self.proyecto}")
        else:
            self.var_doc.set(f"proyecto {self.proyecto}")

        ruta = self._ruta_proyecto()
        if (ruta / "work" / "parsed.json").exists():
            self._cargar()
            return

        if ruta.exists():
            seguir = messagebox.askyesno(
                "Falta parsed.json",
                f"El proyecto “{self.proyecto}” existe, pero no tiene work/parsed.json.\n\n"
                "¿Ejecutar ingest + parse ahora?",
            )
            if not seguir:
                self._estado("falta work/parsed.json")
                return
        self._ejecutar_pipeline()

    def _ejecutar_pipeline(self) -> None:
        if not self.documento or not self.documento.is_file():
            messagebox.showerror("Fénix", "No encuentro el documento para procesar.")
            return
        self._estado("procesando…")
        self.var_guardado.set("")

        def trabajo() -> None:
            try:
                destino = self._ruta_proyecto()
                (destino / "raw").mkdir(parents=True, exist_ok=True)
                copia = destino / "raw" / self.documento.name
                if copia.resolve() != self.documento.resolve():
                    copia.write_bytes(self.documento.read_bytes())
                self.cola.put(("log", f"$ ingest {self.documento.name}"))
                codigo = self._correr(
                    [
                        "-m",
                        "fenix_engine.cli",
                        "ingest",
                        str(destino / "raw"),
                        "--proyecto",
                        self.proyecto,
                        "--catedra",
                        self.documento.stem,
                    ]
                )
                if codigo != 0:
                    self.cola.put(("log", "la ingesta falló; no sigo con parse"))
                    return
                self.cola.put(("log", "$ parse"))
                self._correr(["-m", "fenix_engine.cli", "parse", self.proyecto])
                self.cola.put(("cargar", ""))
            except Exception as exc:  # noqa: BLE001
                self.cola.put(("log", f"error: {type(exc).__name__}: {exc}"))
            finally:
                self.cola.put(("fin", ""))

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
        for widget in self.interior.winfo_children():
            widget.destroy()
        self.filas_unidades.clear()
        self.filas_puntos.clear()
        self.filas_citas.clear()
        self.activo = None

    def _cargar(self) -> None:
        ruta = self._ruta_proyecto()
        parsed_path = ruta / "work" / "parsed.json"
        extra_path = ruta / "work" / "extracted.json"
        if not parsed_path.exists():
            self._estado("falta work/parsed.json")
            messagebox.showwarning(
                "Fénix",
                f"No existe {parsed_path}.\n\nEjecutá ingest + parse para este proyecto.",
            )
            return
        if not extra_path.exists():
            messagebox.showwarning(
                "Fénix",
                f"No existe {extra_path}.\n\nSin el texto extraído no puedo mostrar el "
                "documento de la derecha.",
            )
            return
        parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
        extraido = json.loads(extra_path.read_text(encoding="utf-8"))
        self._limpiar()
        self._construir_filas(parsed)
        self._cargar_documento(extraido)
        self.contar()
        self._estado(f"listo · {len(self.filas_unidades)} unidades · "
                     f"{len(self.filas_puntos)} puntos")

    def _bloque(self, titulo: str) -> None:
        tk.Label(
            self.interior,
            text=titulo,
            bg=BG,
            fg=MUTED,
            font=("DejaVu Sans", 9, "bold"),
            anchor="w",
        ).pack(fill="x", padx=6, pady=(12, 4))

    def _fila_base(self) -> dict:
        marco = tk.Frame(self.interior, bg=BG_ROW, highlightthickness=1,
                         highlightbackground=BORDER)
        marco.pack(fill="x", padx=4, pady=(0, 6))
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
        return texto

    def _preview(self, padre: tk.Frame) -> tk.Label:
        etiqueta = tk.Label(padre, text="", bg=BG_ROW, fg=MUTED, anchor="w",
                            justify="left", wraplength=560)
        etiqueta.pack(fill="x", pady=(2, 0))
        return etiqueta

    def _activar(self, fila: dict, enfocar: bool = False) -> None:
        if self.activo is not None and self.activo is not fila:
            self.activo["barra"].configure(bg=BG_ROW)
            self.activo["frame"].configure(highlightbackground=BORDER)
        self.activo = fila
        fila["barra"].configure(bg=ACCENT)
        fila["frame"].configure(highlightbackground=ACCENT)
        if enfocar:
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
        if len(primera) > 90:
            primera = primera[:90] + "…"
        fila["preview"].configure(text=f"contenido: {primera}{marca}")

    def _modificado(self, fila: dict) -> None:
        if not fila["editor"].edit_modified():
            return
        fila["editor"].edit_modified(False)
        self._actualizar_preview(fila)
        self.contar()

    def _crear_unidad(self, unidad: dict, numeros: list[str]) -> None:
        fila = self._fila_base()
        cuerpo = fila["cuerpo"]
        etiqueta = unidad.get("etiqueta") or ""
        titulo = unidad.get("titulo") or ""
        cabecera = f"U{unidad.get('numero')}"
        if etiqueta:
            cabecera += f" · {etiqueta}"
        if titulo and titulo != etiqueta:
            cabecera += f' · "{titulo}"'
        tk.Label(cuerpo, text=cabecera, bg=BG_ROW, fg=FG, anchor="w", justify="left",
                 wraplength=560, font=("DejaVu Sans", 10, "bold")).pack(fill="x")

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 2))
        variable = tk.BooleanVar(value=False)
        casilla = tk.Checkbutton(
            controles,
            text="no es unidad",
            variable=variable,
            command=self.contar,
            bg=BG_ROW,
        )
        casilla.pack(side="left", padx=(0, 8))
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
                "falsa": variable,
                "tipo": tipo,
                "editor": editor,
                "preview": preview,
                "nota": nota,
            }
        )
        self.filas_unidades.append(fila)

        editor.bind("<<Modified>>", lambda _e, f=fila: self._modificado(f))
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for widget in (fila["frame"], cuerpo):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        for widget in cuerpo.winfo_children():
            if isinstance(widget, tk.Label):
                widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f, True))
        self._enlazar_rueda(cuerpo)

    def _crear_punto(self, punto: dict, numeros: list[str], unidad: dict) -> None:
        fila = self._fila_base()
        cuerpo = fila["cuerpo"]
        titulo = punto.get("titulo") or ""
        codigo = str(punto.get("codigo") or "")
        cabecera = f'{codigo} · "{titulo}"'
        tk.Label(cuerpo, text=cabecera, bg=BG_ROW, fg=FG, anchor="w", justify="left",
                 wraplength=560, font=("DejaVu Sans", 10)).pack(fill="x")

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 2))
        variable = tk.BooleanVar(value=False)
        tk.Checkbutton(
            controles,
            text="no es punto",
            variable=variable,
            command=self.contar,
            bg=BG_ROW,
        ).pack(side="left", padx=(0, 8))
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
                "falsa": variable,
                "unidad": unidad_correcta,
                "editor": editor,
                "preview": preview,
                "nota": nota,
            }
        )
        self.filas_puntos.append(fila)

        editor.bind("<<Modified>>", lambda _e, f=fila: self._modificado(f))
        for widget in (editor, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for widget in (fila["frame"], cuerpo):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        for widget in cuerpo.winfo_children():
            if isinstance(widget, tk.Label):
                widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f, True))
        self._enlazar_rueda(cuerpo)

    def _crear_cita(self, cita: dict, indice: int) -> None:
        fila = self._fila_base()
        cuerpo = fila["cuerpo"]
        cruda = cita.get("cruda") or ""
        tk.Label(
            cuerpo,
            text=f"B{indice + 1} · {cruda}",
            bg=BG_ROW,
            fg=FG,
            anchor="w",
            justify="left",
            wraplength=560,
            font=("DejaVu Sans", 9),
        ).pack(fill="x")

        controles = tk.Frame(cuerpo, bg=BG_ROW)
        controles.pack(fill="x", pady=(4, 0))
        tk.Label(controles, text="categoría", bg=BG_ROW, fg=MUTED).pack(side="left")
        categoria = ttk.Combobox(
            controles,
            values=["", *CATEGORIAS],
            state="readonly",
            width=15,
        )
        categoria.set("")
        categoria.pack(side="left", padx=(6, 14))
        categoria.bind("<<ComboboxSelected>>", lambda _e: self.contar())

        tk.Label(controles, text="pertenece a", bg=BG_ROW, fg=MUTED).pack(side="left")
        pertenece = tk.Entry(controles, bg="#ffffff", fg=FG, relief="solid", bd=1, width=12)
        pertenece.pack(side="left", padx=(6, 14))

        tk.Label(controles, text="nota", bg=BG_ROW, fg=MUTED).pack(side="left")
        nota = tk.Entry(controles, bg="#ffffff", fg=FG, relief="solid", bd=1)
        nota.pack(side="left", fill="x", expand=True, padx=(6, 0))

        fila.update(
            {
                "indice": indice,
                "cruda": cruda,
                "categoria": categoria,
                "pertenece": pertenece,
                "nota": nota,
            }
        )
        self.filas_citas.append(fila)
        for widget in (categoria, pertenece, nota):
            widget.bind("<FocusIn>", lambda _e, f=fila: self._activar(f))
        for widget in (fila["frame"], cuerpo):
            widget.bind("<Button-1>", lambda _e, f=fila: self._activar(f))
        self._enlazar_rueda(cuerpo)

    def _crear_observaciones(self) -> None:
        marco = tk.Frame(self.interior, bg=BG_ROW, highlightthickness=1,
                         highlightbackground=BORDER)
        marco.pack(fill="x", padx=4, pady=(0, 12))
        cuerpo = tk.Frame(marco, bg=BG_ROW)
        cuerpo.pack(fill="both", expand=True, padx=8, pady=8)
        tk.Label(cuerpo, text="observaciones generales", bg=BG_ROW, fg=MUTED,
                 anchor="w").pack(fill="x")
        self.observaciones = self._editor(cuerpo, alto=4)
        self._enlazar_rueda(cuerpo)

    def _construir_filas(self, parsed: dict) -> None:
        unidades = parsed.get("unidades") or []
        numeros = [str(i) for i in range(1, len(unidades) + 1)]
        self._bloque("UNIDADES Y PUNTOS")
        if not unidades:
            tk.Label(
                self.interior,
                text="El parser no detectó unidades.",
                bg=BG,
                fg=MUTED,
                anchor="w",
            ).pack(fill="x", padx=8, pady=4)
        for unidad in unidades:
            self._crear_unidad(unidad, numeros)
            for punto in unidad.get("puntos") or []:
                self._crear_punto(punto, numeros, unidad)

        self._bloque("BIBLIOGRAFÍA")
        citas = parsed.get("citas") or []
        if not citas:
            tk.Label(
                self.interior,
                text="El parser no detectó citas.",
                bg=BG,
                fg=MUTED,
                anchor="w",
            ).pack(fill="x", padx=8, pady=4)
        for indice, cita in enumerate(citas):
            self._crear_cita(cita, indice)

        self._bloque("OBSERVACIONES")
        self._crear_observaciones()
        self._enlazar_rueda(self.interior)

    def _cargar_documento(self, extraido: dict) -> None:
        self.doc.configure(state="normal")
        self.doc.delete("1.0", "end")
        bloques = bloques_documento(extraido)
        if not bloques:
            self.doc.insert("1.0", "(el documento no tiene texto extraído)\n")
        for texto, tag in bloques:
            self.doc.insert("end", texto, tag)
        self.doc.configure(state="disabled")
        self.doc.yview_moveto(0)

    # ------------------------------------------------------------ contadores
    def contar(self) -> None:
        unidades = self.filas_unidades
        puntos = self.filas_puntos
        falsas = sum(1 for f in unidades if f["falsa"].get())
        falsos = sum(1 for f in puntos if f["falsa"].get())
        corregidos = sum(
            1
            for f in puntos
            if f["editor"].get("1.0", "end-1c").strip() or f["unidad"].get().strip()
        )
        sin_categoria = sum(1 for f in self.filas_citas if not f["categoria"].get().strip())
        self.var_contadores.set(
            f"Unidades {len(unidades)} · falsas {falsas}   |   "
            f"Puntos {len(puntos)} · falsos {falsos} · corregidos {corregidos}   |   "
            f"Citas sin categoría {sin_categoria}"
        )

    # ------------------------------------------------------------- guardado
    def _armar(self) -> dict:
        unidades = [
            {
                "codigo": f["codigo"],
                "parser": f["parser"],
                "es_unidad": not f["falsa"].get(),
                "tipo_real": f["tipo"].get(),
                "correcto": f["editor"].get("1.0", "end-1c"),
                "nota": f["nota"].get(),
            }
            for f in self.filas_unidades
        ]
        puntos = [
            {
                "codigo": f["codigo"],
                "parser": f["parser"],
                "es_punto": not f["falsa"].get(),
                "unidad_correcta": f["unidad"].get(),
                "correcto": f["editor"].get("1.0", "end-1c"),
                "nota": f["nota"].get(),
            }
            for f in self.filas_puntos
        ]
        bibliografia = [
            {
                "indice": f["indice"],
                "cruda": f["cruda"][:60],
                "categoria": f["categoria"].get(),
                "pertenece_a": f["pertenece"].get(),
                "nota": f["nota"].get(),
            }
            for f in self.filas_citas
        ]
        return construir_salida(
            self.documento.name if self.documento else "",
            self.proyecto,
            unidades,
            puntos,
            bibliografia,
            self.observaciones.get("1.0", "end-1c"),
        )

    def guardar(self) -> None:
        destino = Path.home() / "Desktop" / f"verificacion-{self.proyecto}.json"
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
        self.var_guardado.set(f"Guardado: {destino}")
        print(f"[guardado] {destino}")

    def abrir_carpeta(self) -> None:
        carpeta = Path.home() / "Desktop"
        try:
            subprocess.Popen(["xdg-open", str(carpeta)], start_new_session=True)
        except OSError as exc:
            self.var_guardado.set(f"No se pudo abrir la carpeta: {exc}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Verificación humana de unidades, puntos y citas del parser."
    )
    parser.add_argument("archivo", nargs="?", type=Path, help="programa .pdf o .docx")
    parser.add_argument("--proyecto", help="id del proyecto (por defecto, el nombre del archivo)")
    args = parser.parse_args(argv)

    documento = args.archivo.expanduser() if args.archivo else None
    if documento is not None and not documento.is_file():
        print(f"[error] no existe el archivo: {documento}", file=sys.stderr)
        raise SystemExit(2)

    app = Verificador(documento, args.proyecto)
    app.mainloop()


if __name__ == "__main__":
    main()
