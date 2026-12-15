#!/usr/bin/env python3
"""Consola de operador de Fénix Académico.

Ventana única para probar la pre-ingesta a mano:

  - elegir un documento y un modelo (solo texto)
  - ejecutar ingest + parse viendo el proceso en vivo
  - ver el resultado estructurado (unidades, puntos, citas, calidad)
  - opcional: mandar el esqueleto a un modelo y comparar su propuesta
  - abrir el documento original al lado para revisar a ojo

No contiene lógica del motor: cada botón invoca un verbo de la CLI.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import messagebox, ttk

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.paths import home as fenix_home  # noqa: E402
from fenix_engine.paths import slug as fenix_slug  # noqa: E402
from verificador import (  # noqa: E402
    carpeta_programas_por_defecto,
    elegir_programa_selector,
    estado_plantilla_documento,
)

TITULO = "Fénix · Consola de pre-ingesta"
# Visores de PDF por orden de preferencia. xdg-open no sirve: el default del
# sistema puede ser un IDE (Qoder) y no abre nada visible.
VISORES_PDF = ("qpdfview", "evince", "okular", "atril", "zathura", "mupdf", "firefox")
GATEWAY_DEFECTO = "http://127.0.0.1:8766"
NO_TEXTO = re.compile(
    r"whisper|tts|embed|image|audio|vision|/vl|guard|rerank|moderation", re.I
)


class Consola(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(TITULO)
        self.geometry("1280x760")
        self.minsize(640, 520)
        self.configure(bg="#1b1b1f")

        self.cola: queue.Queue[tuple[str, str]] = queue.Queue()
        self.proceso: subprocess.Popen | None = None
        self.sesion = 0
        self.proyecto_actual: str | None = None
        self.documento: Path | None = None
        self.modelos: list[str] = []

        self._estilos()
        self._construir()
        self.protocol("WM_DELETE_WINDOW", self._cerrar)
        self.after(80, self._drenar)

    # ---------------------------------------------------------------- estilos
    def _estilos(self) -> None:
        estilo = ttk.Style(self)
        try:
            estilo.theme_use("clam")
        except tk.TclError:
            pass
        estilo.configure(".", background="#1b1b1f", foreground="#e6e6e6",
                         fieldbackground="#26262c", borderwidth=0)
        estilo.configure("TFrame", background="#1b1b1f")
        estilo.configure("TLabel", background="#1b1b1f", foreground="#b9b9c3")
        estilo.configure("Titulo.TLabel", foreground="#f2f2f5", font=("DejaVu Sans", 15, "bold"))
        estilo.configure("Sec.TLabel", foreground="#8f8fa3", font=("DejaVu Sans", 9, "bold"))
        estilo.configure("TButton", background="#2d2d36", foreground="#e6e6e6", padding=(10, 6))
        estilo.map("TButton", background=[("active", "#3a3a46")])
        estilo.configure("Accion.TButton", background="#2f6f4f", foreground="#ffffff",
                         padding=(12, 8))
        estilo.map("Accion.TButton", background=[("active", "#3b8a63")])
        estilo.configure("TCombobox", padding=4)
        estilo.configure("Treeview", background="#202027", fieldbackground="#202027",
                         foreground="#dcdce4", rowheight=24)
        estilo.configure("Treeview.Heading", background="#2d2d36", foreground="#c9c9d4")
        estilo.configure("TNotebook", background="#1b1b1f", borderwidth=0, tabmargins=(0, 4, 0, 0))
        estilo.configure("TNotebook.Tab", background="#24242b", foreground="#a8a8b8",
                         padding=(14, 7), borderwidth=0)
        estilo.map("TNotebook.Tab",
                   background=[("selected", "#3d3d4a"), ("active", "#33333e")],
                   foreground=[("selected", "#ffffff"), ("active", "#dcdce4")])
        estilo.configure("TEntry", fieldbackground="#26262c", foreground="#e6e6e6")
        estilo.configure("TCombobox", fieldbackground="#26262c", foreground="#e6e6e6",
                         background="#2d2d36", arrowcolor="#c9c9d4", selectbackground="#3a3a46",
                         selectforeground="#ffffff")
        estilo.map("TCombobox",
                   fieldbackground=[("readonly", "#26262c")],
                   foreground=[("readonly", "#e6e6e6")],
                   selectbackground=[("readonly", "#26262c")])
        self.option_add("*TCombobox*Listbox.background", "#202027")
        self.option_add("*TCombobox*Listbox.foreground", "#e6e6e6")
        self.option_add("*TCombobox*Listbox.selectBackground", "#3a3a46")
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    # ---------------------------------------------------------------- layout
    def _construir(self) -> None:
        barra = ttk.Frame(self, padding=(16, 12, 16, 6))
        barra.pack(fill="x")
        ttk.Label(barra, text="Fénix · Consola de pre-ingesta",
                  style="Titulo.TLabel").pack(side="left")
        self.estado = ttk.Label(barra, text="listo", style="TLabel")
        self.estado.pack(side="right")
        self.btn_controles = ttk.Button(barra, text="◀ controles", width=12,
                                        command=self.alternar_controles)
        self.btn_controles.pack(side="right", padx=(0, 10))
        self.btn_controles.state(["disabled"])

        cuerpo = ttk.Frame(self, padding=(16, 6, 16, 12))
        cuerpo.pack(fill="both", expand=True)
        self._cuerpo = cuerpo
        cuerpo.columnconfigure(0, weight=0, minsize=330)
        cuerpo.columnconfigure(1, weight=3)
        cuerpo.columnconfigure(2, weight=3)
        cuerpo.rowconfigure(0, weight=1)

        self._panel_controles(cuerpo)
        self._panel_proceso(cuerpo)
        self._panel_resultado(cuerpo)

    def alternar_controles(self) -> None:
        if self._controles.winfo_manager():
            self._controles.grid_remove()
            self.btn_controles.configure(text="▶ controles")
        else:
            self._controles.grid()
            self.btn_controles.configure(text="◀ controles")

    def _panel_controles(self, padre: ttk.Frame) -> None:
        caja = ttk.Frame(padre)
        caja.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self._controles = caja

        ttk.Label(caja, text="DOCUMENTO", style="Sec.TLabel").pack(anchor="w", pady=(0, 4))
        self.lbl_doc = ttk.Label(caja, text="ninguno", wraplength=330)
        self.lbl_doc.pack(anchor="w")
        ttk.Button(caja, text="Elegir programa…", command=self.elegir).pack(fill="x", pady=6)

        ttk.Label(caja, text="PROYECTO", style="Sec.TLabel").pack(anchor="w", pady=(12, 4))
        self.var_proyecto = tk.StringVar(value="")
        ttk.Entry(caja, textvariable=self.var_proyecto).pack(fill="x")

        ttk.Label(caja, text="GATEWAY (OpenAI-compatible)", style="Sec.TLabel").pack(
            anchor="w", pady=(12, 4))
        self.var_gateway = tk.StringVar(value=GATEWAY_DEFECTO)
        ttk.Entry(caja, textvariable=self.var_gateway).pack(fill="x")

        ttk.Label(caja, text="MODELO (solo texto)", style="Sec.TLabel").pack(
            anchor="w", pady=(12, 4))
        self.var_modelo = tk.StringVar(value="")
        self.combo = ttk.Combobox(caja, textvariable=self.var_modelo, values=[],
                                  state="readonly")
        self.combo.pack(fill="x")
        ttk.Button(caja, text="Actualizar modelos", command=self.cargar_modelos).pack(
            fill="x", pady=6)

        ttk.Separator(caja).pack(fill="x", pady=12)

        self.btn_ejecutar = ttk.Button(caja, text="▶  Ejecutar ingesta",
                                       style="Accion.TButton", command=self.ejecutar)
        self.btn_ejecutar.pack(fill="x", pady=(0, 6))
        self.btn_modelo = ttk.Button(caja, text="Enviar esqueleto al modelo",
                                     command=self.analizar_con_modelo, state="disabled")
        self.btn_modelo.pack(fill="x", pady=(0, 6))
        ttk.Button(caja, text="Exportar .md", command=self.exportar).pack(fill="x", pady=(0, 6))
        ttk.Button(caja, text="Nueva sesión", command=self.nueva_sesion).pack(fill="x")

        ttk.Separator(caja).pack(fill="x", pady=12)
        ttk.Button(caja, text="Abrir original",
                   command=self.abrir_original).pack(fill="x", pady=(0, 6))
        ttk.Button(caja, text="Lado a lado", command=self.lado_a_lado).pack(fill="x")

        self.lbl_calidad = ttk.Label(caja, text="", wraplength=330)
        self.lbl_calidad.pack(anchor="w", pady=(16, 0))

    def _panel_proceso(self, padre: ttk.Frame) -> None:
        caja = ttk.Frame(padre)
        caja.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        ttk.Label(caja, text="PROCESO (en vivo)", style="Sec.TLabel").pack(anchor="w", pady=(0, 4))
        marco = ttk.Frame(caja)
        marco.pack(fill="both", expand=True)
        self.log = tk.Text(marco, bg="#141418", fg="#c8c8d0", insertbackground="#c8c8d0",
                           font=("DejaVu Sans Mono", 9), wrap="word", padx=10, pady=10,
                           relief="flat")
        barra = ttk.Scrollbar(marco, command=self.log.yview)
        self.log.configure(yscrollcommand=barra.set)
        self.log.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        self.log.tag_config("ok", foreground="#6fdc9a")
        self.log.tag_config("err", foreground="#ff7b72")
        self.log.tag_config("info", foreground="#7fb8ff")
        self.log.tag_config("ia", foreground="#d2a8ff")

    def _panel_resultado(self, padre: ttk.Frame) -> None:
        caja = ttk.Frame(padre)
        caja.grid(row=0, column=2, sticky="nsew")
        ttk.Label(caja, text="RESULTADO", style="Sec.TLabel").pack(anchor="w", pady=(0, 4))
        self.pestanas = ttk.Notebook(caja)
        self.pestanas.pack(fill="both", expand=True)

        marco_arbol = ttk.Frame(self.pestanas)
        self.arbol = ttk.Treeview(marco_arbol, columns=("pag",), show="tree headings")
        self.arbol.heading("#0", text="estructura")
        self.arbol.heading("pag", text="pág.")
        self.arbol.column("#0", width=330)
        self.arbol.column("pag", width=50, anchor="center")
        barra = ttk.Scrollbar(marco_arbol, command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=barra.set)
        self.arbol.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        self.pestanas.add(marco_arbol, text="Estructura")

        marco_txt = ttk.Frame(self.pestanas)
        self.detalle = tk.Text(marco_txt, bg="#141418", fg="#c8c8d0", wrap="word",
                               font=("DejaVu Sans", 10), padx=10, pady=10, relief="flat")
        barra2 = ttk.Scrollbar(marco_txt, command=self.detalle.yview)
        self.detalle.configure(yscrollcommand=barra2.set)
        self.detalle.pack(side="left", fill="both", expand=True)
        barra2.pack(side="right", fill="y")
        self.pestanas.add(marco_txt, text="Resumen")

        marco_ia = ttk.Frame(self.pestanas)
        self.texto_ia = tk.Text(marco_ia, bg="#141418", fg="#d2a8ff", wrap="word",
                                font=("DejaVu Sans Mono", 9), padx=10, pady=10, relief="flat")
        barra3 = ttk.Scrollbar(marco_ia, command=self.texto_ia.yview)
        self.texto_ia.configure(yscrollcommand=barra3.set)
        self.texto_ia.pack(side="left", fill="both", expand=True)
        barra3.pack(side="right", fill="y")
        self.pestanas.add(marco_ia, text="Modelo")

    # ---------------------------------------------------------------- helpers
    def _cerrar(self) -> None:
        if self.proceso and self.proceso.poll() is None:
            self.proceso.terminate()
        self.destroy()

    def escribir(self, texto: str, tag: str = "") -> None:
        self.log.insert("end", texto + "\n", tag)
        self.log.see("end")

    def report_callback_exception(self, exc, val, tb):  # noqa: N802 - API de Tk
        import traceback
        lineas = "".join(traceback.format_exception(exc, val, tb)).strip().splitlines()
        self.escribir("[error de interfaz] " + (lineas[-1] if lineas else str(val)), "err")
        self.estado.configure(text="error")

    def _drenar(self) -> None:
        try:
            while True:
                tipo, dato = self.cola.get_nowait()
                if tipo == "log":
                    self.escribir(dato)
                elif tipo == "ok":
                    self.escribir(dato, "ok")
                elif tipo == "err":
                    self.escribir(dato, "err")
                elif tipo == "ia":
                    self.escribir(dato, "ia")
                elif tipo == "info":
                    self.escribir(dato, "info")
                elif tipo == "fin":
                    self.btn_ejecutar.configure(state="normal")
                    self.estado.configure(text="listo")
                    self.btn_modelo.configure(
                        state="normal" if self.proyecto_actual else "disabled"
                    )
                elif tipo == "estado":
                    self.estado.configure(text=dato)
                elif tipo == "call":
                    dato()
        except queue.Empty:
            pass
        self.after(80, self._drenar)

    def elegir(self) -> None:
        carpeta = (
            self.documento.parent
            if self.documento is not None and self.documento.parent.is_dir()
            else carpeta_programas_por_defecto()
        )
        ruta = elegir_programa_selector(
            self,
            carpeta,
            estado_plantilla_documento,
            titulo="Elegir programa de cátedra",
        )
        if ruta is None:
            return
        self.documento = Path(ruta)
        self.lbl_doc.configure(text=self.documento.name)
        self.var_proyecto.set(fenix_slug(self.documento.stem)[:40])

    def cargar_modelos(self) -> None:
        url = self.var_gateway.get().rstrip("/")

        def trabajo() -> None:
            try:
                with urllib.request.urlopen(f"{url}/v1/models", timeout=8) as r:
                    datos = json.loads(r.read().decode())
                ids = [m.get("id", "") for m in datos.get("data", [])]
                textos = sorted(i for i in ids if i and not NO_TEXTO.search(i))
                self.cola.put(("info", f"[gateway] {len(textos)} modelos de texto en {url}"))
                self.modelos = textos
                self.cola.put(("call", lambda: self.combo.configure(values=textos)))
                if textos:
                    self.cola.put(("call", lambda: self.var_modelo.set(textos[0])))
            except Exception as exc:  # noqa: BLE001
                self.cola.put(("err", f"[gateway] no se pudo leer {url}/v1/models: {exc}"))

        threading.Thread(target=trabajo, daemon=True).start()

    def nueva_sesion(self) -> None:
        self.sesion += 1
        self.log.delete("1.0", "end")
        self.detalle.delete("1.0", "end")
        self.texto_ia.delete("1.0", "end")
        self.arbol.delete(*self.arbol.get_children())
        self.lbl_calidad.configure(text="")
        self.proyecto_actual = None
        self.btn_modelo.configure(state="disabled")
        semilla = (self.documento.stem if self.documento else "prueba").lower()
        base = fenix_slug(semilla)[:32]
        self.var_proyecto.set(f"{base}-s{self.sesion}")
        self.escribir(f"--- sesión {self.sesion} ---", "info")

    # ---------------------------------------------------------------- pipeline
    def ejecutar(self) -> None:
        if not self.documento:
            messagebox.showwarning("Fénix", "Elegí un documento primero.")
            return
        proyecto = fenix_slug(self.var_proyecto.get().strip() or "prueba")
        self.proyecto_actual = proyecto
        self.var_proyecto.set(proyecto)
        self.btn_ejecutar.configure(state="disabled")
        self.arbol.delete(*self.arbol.get_children())
        self.lbl_calidad.configure(text="")
        self.escribir(
            f"$ ingest {self.documento.name} → proyecto {proyecto}", "info"
        )
        self.cola.put(("estado", "procesando…"))

        def trabajo() -> None:
            try:
                # ingest: se copia el archivo al proyecto del motor
                destino = self._proyecto_dir(proyecto)
                destino.mkdir(parents=True, exist_ok=True)
                (destino / "raw").mkdir(exist_ok=True)
                shutil.copy2(self.documento, destino / "raw" / self.documento.name)
                codigo = self._correr(["-m", "fenix_engine.cli", "ingest",
                                       str(destino / "raw"), "--proyecto", proyecto,
                                       "--catedra", self.documento.stem])
                if codigo != 0:
                    self.cola.put(("err", "[ingesta] no se pudo extraer texto; no sigo"))
                    return
                self._correr(["-m", "fenix_engine.cli", "parse", proyecto])
                self.cola.put(("call", lambda: self.mostrar_resultado(proyecto)))
            except Exception as exc:  # noqa: BLE001
                self.cola.put(("err", f"[error] {type(exc).__name__}: {exc}"))
            finally:
                self.cola.put(("fin", ""))

        threading.Thread(target=trabajo, daemon=True).start()

    def _proyecto_dir(self, proyecto: str) -> Path:
        # Misma raíz y normalización que el motor.
        return fenix_home() / fenix_slug(proyecto)

    def _correr(self, args: list[str]) -> int:
        entorno = dict(os.environ)
        entorno.setdefault("PYTHONUNBUFFERED", "1")
        entorno["PYTHONPATH"] = str(REPO / "engine") + os.pathsep + entorno.get("PYTHONPATH", "")
        proc = subprocess.Popen(
            [sys.executable, *args],
            cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=entorno,
        )
        self.proceso = proc
        assert proc.stdout is not None
        for linea in proc.stdout:
            self.cola.put(("log", linea.rstrip()))
        proc.wait()
        if proc.returncode != 0:
            self.cola.put(("err", f"[el motor terminó con error (código {proc.returncode})]"))
        return proc.returncode

    # ---------------------------------------------------------------- resultado
    def mostrar_resultado(self, proyecto: str) -> None:
        ruta = self._proyecto_dir(proyecto) / "work" / "parsed.json"
        if not ruta.exists():
            self.cola.put(("err", "[error] no se generó parsed.json"))
            return
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        calidad = datos.get("calidad", {})
        nivel = calidad.get("nivel", "?")
        color = {"ok": "#6fdc9a", "dudoso": "#e3c06b", "fallido": "#ff7b72",
                 "no_aplica": "#8f8fa3"}.get(nivel, "#c8c8d0")
        motivos = ", ".join(calidad.get("motivos", [])) or "sin observaciones"
        self.lbl_calidad.configure(text=f"calidad: {nivel}\n{motivos}", foreground=color)

        for unidad in datos.get("unidades", []):
            etiqueta = unidad["etiqueta"]
            if unidad["titulo"] and unidad["titulo"] != etiqueta:
                etiqueta += f" — {unidad['titulo'][:52]}"
            nodo = self.arbol.insert("", "end", text=etiqueta, values=(unidad["pagina"],),
                                     open=True)
            for punto in unidad["puntos"]:
                self.arbol.insert(nodo, "end", text=f"  {punto['codigo']} {punto['titulo'][:58]}",
                                  values=(punto["pagina"],))

        self.detalle.delete("1.0", "end")
        citas = datos.get("citas", [])
        rech = datos.get("citas_rechazadas", [])
        self.detalle.insert("end", f"Tipo: {datos.get('tipo_documento')}\n")
        self.detalle.insert("end", f"Jerarquía: {datos.get('estilo_jerarquia')}\n")
        self.detalle.insert("end", f"Unidades: {len(datos['unidades'])} · "
                                   f"Puntos: {sum(len(u['puntos']) for u in datos['unidades'])}\n")
        self.detalle.insert("end", f"Citas: {len(citas)} aceptadas · {len(rech)} rechazadas\n\n")
        for c in citas[:40]:
            marca = "✓" if c.get("confianza") == "alta" else "?"
            self.detalle.insert(
                "end", f"{marca} p.{c['pagina']} {c.get('anio') or 's/f'} — "
                       f"{c['autores'][0] if c['autores'] else '—'}: {c['titulo'][:80]}\n")
        if rech:
            self.detalle.insert("end", f"\nRechazadas (para revisar): {len(rech)}\n")
            for r in rech[:15]:
                self.detalle.insert("end", f"  p.{r['pagina']} [{r['motivo']}] {r['cruda'][:70]}\n")

        segs = datos.get("segmentos") or []
        if segs:
            self.detalle.insert("end", f"\nSegmentos detectados: {len(segs)}\n")
            for s in segs:
                self.detalle.insert("end", f"  {s['nivel']:8} {s['asignatura'][:60]}\n")
        self.cola.put(("ok", f"[listo] {len(datos['unidades'])} unidades · calidad {nivel}"))
        self.pestanas.select(0)

    # ---------------------------------------------------------------- modelo
    def analizar_con_modelo(self) -> None:
        if not self.proyecto_actual:
            return
        modelo = self.var_modelo.get().strip()
        if not modelo:
            messagebox.showwarning("Fénix", "Elegí un modelo (Actualizar modelos).")
            return
        url = self.var_gateway.get().strip().rstrip("/")

        self.btn_modelo.configure(state="disabled")
        self.cola.put(("estado", f"consultando {modelo}…"))

        def trabajo() -> None:
            try:
                self.cola.put(("ia", f"[modelo] {modelo}"))
                ruta = self._proyecto_dir(self.proyecto_actual) / "work" / "extracted.json"
                datos = json.loads(ruta.read_text(encoding="utf-8"))
                paginas = datos["fuentes"][0].get("texto", [])
                esqueleto = self._esqueleto(paginas)
                if not esqueleto.strip():
                    self.cola.put(("err", "[modelo] el documento no tiene texto extraído"))
                    return
                self.cola.put(("ia", f"[esqueleto] {len(esqueleto)} chars"))
                respuesta = self._llamar_modelo(url, modelo, esqueleto)
                self.cola.put(("call", lambda: self._pintar_ia(respuesta)))
            except Exception as exc:  # noqa: BLE001
                self.cola.put(("err", f"[modelo] {type(exc).__name__}: {exc}"))
            finally:
                self.cola.put(("call", lambda: self.btn_modelo.configure(state="normal")))
                self.cola.put(("estado", "listo"))

        threading.Thread(target=trabajo, daemon=True).start()

    @staticmethod
    def _esqueleto(paginas: list[dict]) -> str:
        """Candidatos + contexto: lo mismo que usa el experimento de adapters."""
        # Candidatos: contenedores, puntos numerados y TODO lo que parece bibliografía.
        candidato = re.compile(
            r"^\s*(UNIDAD|BOLILLA|M[OÓ]DULO|EJE|CAP[IÍ]TULO|TEMA|PARTE|SECCI[OÓ]N|BLOQUE)\b"
            r"|^\s*\d{1,2}\.\d{1,2}\.?"
            r"|^\s*[A-Z]\s*[-–]\s+\S"
            r"|BIBLIOGRAF|REFERENCIAS\s+BIBLIOGR|OBRAS\s+CITADAS|LECTURAS\s+RECOMENDADAS"
            r"|^\s*[-•*]\s+\S"
            r"|\b(19|20)\d{2}\b",
            re.IGNORECASE,
        )
        lineas = [linea.strip() for pag in paginas
                  for linea in pag.get("texto", "").split("\n") if linea.strip()]
        keep: set[int] = set()
        for i, linea in enumerate(lineas):
            if candidato.match(linea):
                keep.update({i - 1, i, i + 1})
        sel = [i for i in sorted(keep) if 0 <= i < len(lineas)]
        texto = "\n".join(lineas[i] for i in sel)
        return texto[:6000]

    def _llamar_modelo(self, url: str, modelo: str, esqueleto: str) -> str:
        prompt = (
            "Sos un analista de programas analíticos universitarios argentinos.\n"
            "Te paso solo las líneas candidatas a estructura, con una de contexto.\n"
            "Devolvé un informe breve en texto: qué tipo de contenedor usa el documento "
            "(unidad, bolilla, módulo, sección letrada), cómo numera los puntos, si la "
            "bibliografía está por unidad o al final, y qué líneas te parecen ruido. "
            "No inventes líneas.\n\nPROGRAMA:\n" + esqueleto
        )
        cuerpo = json.dumps({
            "model": modelo,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 900,
        }).encode()
        req = urllib.request.Request(
            f"{url}/v1/chat/completions", data=cuerpo,
            headers={"Content-Type": "application/json",
                     "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) FenixConsole/1.0"},
        )
        with urllib.request.urlopen(req, timeout=240) as r:
            datos = json.loads(r.read().decode())
        ch = datos["choices"][0]
        return (ch.get("message") or {}).get("content") or "(respuesta vacía)"

    def _pintar_ia(self, texto: str) -> None:
        self.texto_ia.delete("1.0", "end")
        self.texto_ia.insert("end", texto)
        self.pestanas.select(2)
        self.cola.put(("ia", "[modelo] respuesta recibida"))

    # ---------------------------------------------------------------- ventanas
    def exportar(self) -> None:
        if not self.proyecto_actual:
            messagebox.showinfo("Fénix", "Primero ejecutá una ingesta.")
            return

        def trabajo() -> None:
            self.cola.put(("estado", "exportando…"))
            self._correr(["-m", "fenix_engine.cli", "export", self.proyecto_actual])
            self.cola.put(("estado", "listo"))

        threading.Thread(target=trabajo, daemon=True).start()

    @staticmethod
    def _comando_visor(ruta: Path) -> list[str]:
        if ruta.suffix.lower() == ".pdf":
            for nombre in VISORES_PDF:
                binario = shutil.which(nombre)
                if binario:
                    return [binario, str(ruta)]
        return ["xdg-open", str(ruta)]

    def abrir_original(self) -> None:
        if not self.documento:
            messagebox.showwarning("Fénix", "Elegí un documento primero.")
            return
        orden = self._comando_visor(self.documento)
        subprocess.Popen(orden, start_new_session=True)
        self.escribir(f"[abrir] {' '.join(orden)}", "info")

    def lado_a_lado(self) -> None:
        """Consola a la izquierda, documento a la derecha, mitad y mitad."""
        if not self.documento:
            messagebox.showwarning("Fénix", "Elegí un documento primero.")
            return
        ancho, alto = self._pantalla()
        self._controles.grid_remove()
        self.btn_controles.configure(text="▶ controles")
        self.btn_controles.state(["!disabled"])
        self.update_idletasks()
        self._mover(TITULO, 0, 0, ancho // 2, alto)
        orden = self._comando_visor(self.documento)
        subprocess.Popen(orden, start_new_session=True)
        self.escribir(f"[tiling] {orden[0]}", "info")
        # Se busca la ventana por el nombre del archivo: más robusto que el diff de ids,
        # porque el visor puede crear una splash antes de la ventana real.
        pista = self.documento.stem[:24].lower()
        visor = Path(orden[0]).name.lower()
        for _ in range(48):
            time.sleep(0.25)
            for ident, titulo in self._ventanas_con_titulo():
                t = titulo.lower()
                if pista in t or visor in t:
                    self._mover(ident, ancho // 2, 0, ancho - ancho // 2, alto)
                    self.escribir(f"[tiling] acomodado: {titulo[:50]}", "info")
                    return
        self.escribir("[tiling] no encontré la ventana del documento", "err")

    @staticmethod
    def _pantalla() -> tuple[int, int]:
        salida = subprocess.run(["xwininfo", "-root"], capture_output=True, text=True).stdout
        ancho = int(re.search(r"Width:\s+(\d+)", salida).group(1))
        alto = int(re.search(r"Height:\s+(\d+)", salida).group(1))
        return ancho, alto

    @staticmethod
    def _ventanas_con_titulo() -> list[tuple[str, str]]:
        salida = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True).stdout
        pares = []
        for linea in salida.splitlines():
            partes = linea.split(None, 3)
            if len(partes) == 4:
                pares.append((partes[0], partes[3]))
        return pares

    @staticmethod
    def _mover(ventana, x, y, w, h) -> None:
        # wmctrl -i trabaja con IDs (0x...); -r con títulos.
        es_id = isinstance(ventana, int) or (isinstance(ventana, str) and ventana.startswith("0x"))
        objetivo = f"0x{ventana:x}" if isinstance(ventana, int) else ventana
        bandera = "-i" if es_id else "-r"
        subprocess.run(["wmctrl", bandera, objetivo, "-b",
                        "remove,maximized_vert,maximized_horz"], capture_output=True)
        time.sleep(0.35)   # el WM aplica el "desmaximizar" de forma asíncrona
        for _ in range(3):
            subprocess.run(["wmctrl", bandera, objetivo, "-e", f"0,{x},{y},{w},{h}"],
                           capture_output=True)
            time.sleep(0.15)


def main() -> None:
    app = Consola()
    # Uso: python consola.py [documento]  -> precarga el archivo y el nombre de proyecto
    if len(sys.argv) > 1:
        ruta = Path(sys.argv[1]).expanduser()
        if ruta.is_file():
            app.documento = ruta
            app.lbl_doc.configure(text=ruta.name)
            app.var_proyecto.set(fenix_slug(ruta.stem)[:40])
            app.escribir(f"[precargado] {ruta}", "info")
    app.mainloop()


if __name__ == "__main__":
    main()
