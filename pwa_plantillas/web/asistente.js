/* Fénix · Asistente local de carga de programas
 *
 * Todo el procesamiento pesado (render PDF/DOCX, extracción de texto, OCR,
 * parser guiado) corre en el navegador del usuario. El original nunca se sube:
 * al enviar sólo viaja texto plano + pistas + borrador a la bandeja de ingesta.
 * Después del envío exitoso se libera la memoria local y se revocan URLs.
 */
(() => {
  "use strict";

  const PDFJS_URL = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.min.mjs";
  const PDFJS_WORKER_URL = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.worker.min.mjs";
  const MAMMOTH_URL = "https://cdn.jsdelivr.net/npm/mammoth@1.8.0/mammoth.browser.min.js";
  const TESSERACT_URL = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js";
  const TESSERACT_WORKER_URL = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/worker.min.js";
  const TESSERACT_CORE_URL = "https://cdn.jsdelivr.net/npm/tesseract.js-core@5.1.1";
  const TESSERACT_LANG_URL = "https://tessdata.projectnaptha.com/4.0.0";
  const MAX_FILE_MB = 30;

  const META_FIELDS = [
    { key: "institucion", label: "Universidad / institución" },
    { key: "facultad", label: "Facultad" },
    { key: "catedra", label: "Cátedra / asignatura" },
    { key: "carrera", label: "Carrera" },
    { key: "anio", label: "Año" },
    { key: "equipo", label: "Equipo docente / profesores" },
    { key: "regimen", label: "Régimen / carga horaria (opcional)" },
    { key: "otros_visibles", label: "¿Qué otro dato de la portada querés agregar? (opcional)", libre: true },
  ];
  const STRUCT_TYPES = ["bloque temático", "unidad", "parte", "módulo", "punto", "subpunto"];
  const BIBLIO_TYPES = [
    { key: "obligatoria", label: "Obligatoria" },
    { key: "complementaria", label: "Complementaria" },
    { key: "general", label: "General" },
    { key: "especifica", label: "Específica" },
    { key: "ampliatoria", label: "Ampliatoria" },
  ];

  const A = {
    fileName: "",
    fileKind: "",
    originalSize: 0,
    fileRef: null,
    pdfDoc: null,
    pages: [],
    linesFlat: [],
    lineById: new Map(),
    materialFiles: [],
    detectedMeta: {},
    pistas: defaultPistas(),
    temp: defaultTemp(),
    ui: {
      pageIndex: 0,
      mode: null,
      renderToken: 0,
      currentCanvas: null,
      objectUrls: [],
      documentRendered: false,
    },
  };

  const W = {
    step: "upload",
    metaIndex: 0,
    structTypes: [],
    structIndex: 0,
    parentOptions: [],
    parentChoice: "nivel_principal",
    biblioTypes: [],
    biblioIndex: 0,
    biblioLocChoice: "",
    metaEditing: false,
    sendError: "",
    sending: false,
    receipt: null,
  };

  const state = {
    pdfjs: null,
    mammothPromise: null,
    tesseractPromise: null,
    toastTimer: null,
    processingDepth: 0,
    avatarSize: null,
  };

  function defaultPistas() {
    return {
      version: 1,
      metadatos: {},
      estructura: { contenedores: [] },
      contenido: { inicio_offset: 1, ejemplo_rango: null, rangos: [] },
      bibliografia: { tipos: [] },
      materiales: [],
    };
  }
  function defaultTemp() {
    return {
      exampleId: null,
      candidateIds: new Set(),
      parentTipo: null,
      contentOffset: 1,
      contentAnchorId: null,
      contentStartId: null,
      contentEndId: null,
    };
  }
  function resetWizard() {
    W.step = "upload";
    W.metaIndex = 0;
    W.structTypes = [];
    W.structIndex = 0;
    W.parentOptions = [];
    W.parentChoice = "nivel_principal";
    W.biblioTypes = [];
    W.biblioIndex = 0;
    W.biblioLocChoice = "";
    W.metaEditing = false;
    W.sendError = "";
    W.sending = false;
  }

  const $ = (id) => document.getElementById(id);
  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }
  function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }
  function yieldUI() { return new Promise((r) => setTimeout(r, 0)); }
  function round(n, d = 1) {
    const f = 10 ** d;
    return Math.round(Number(n || 0) * f) / f;
  }
  function uniq(arr) { return [...new Set(arr)]; }
  function norm(s) {
    return String(s ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
      .toLowerCase().replace(/\s+/g, " ").trim();
  }
  function normKey(s) {
    return norm(s).replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "otro";
  }
  function escapeRegExp(s) { return String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  function wordCount(s) { const t = String(s || "").trim(); return t ? t.split(/\s+/).length : 0; }
  function shortText(s, max = 70) {
    const t = String(s || "").replace(/\s+/g, " ").trim();
    return t.length > max ? t.slice(0, max - 1) + "…" : t;
  }
  function showProcessing(text) {
    state.processingDepth += 1;
    $("processing-text").textContent = text || "Procesando en tu dispositivo…";
    $("processing").classList.remove("hidden");
  }
  function updateProcessing(text) { $("processing-text").textContent = text; }
  function hideProcessing() {
    state.processingDepth = Math.max(0, state.processingDepth - 1);
    if (state.processingDepth === 0) $("processing").classList.add("hidden");
  }
  function toast(msg, kind = "", ms = 3000) {
    const el = $("a-toast");
    if (!el) return;
    el.textContent = msg;
    el.className = "a-toast " + kind;
    el.classList.remove("hidden");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
  }

  /* ------------------------------------------------------------------ */
  /* Carga de librerías locales en el navegador (CDN open source)       */
  /* ------------------------------------------------------------------ */

  async function loadPdfJs() {
    if (state.pdfjs) return state.pdfjs;
    try {
      const mod = await import(PDFJS_URL);
      mod.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
      state.pdfjs = mod;
      return mod;
    } catch (err) {
      throw new Error("No pudimos abrir el documento. Revisá la conexión e intentá de nuevo.");
    }
  }
  function loadScriptOnce(url, globalName, existingCheck) {
    if (existingCheck && existingCheck()) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = url;
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => reject(new Error("No se pudo cargar " + globalName));
      document.head.appendChild(script);
    });
  }
  async function loadMammoth() {
    if (window.mammoth) return window.mammoth;
    if (!state.mammothPromise) {
      state.mammothPromise = loadScriptOnce(MAMMOTH_URL, "Mammoth").then(() => window.mammoth);
    }
    await state.mammothPromise;
    return window.mammoth;
  }
  async function loadTesseract() {
    if (window.Tesseract) return window.Tesseract;
    if (!state.tesseractPromise) {
      state.tesseractPromise = loadScriptOnce(TESSERACT_URL, "Tesseract.js").then(() => window.Tesseract);
    }
    await state.tesseractPromise;
    return window.Tesseract;
  }

  /* ------------------------------------------------------------------ */
  /* Extracción / render local                                          */
  /* ------------------------------------------------------------------ */

  function linesFromTextContent(items, viewport, pageNum) {
    const lib = state.pdfjs;
    const raw = [];
    for (const item of items || []) {
      const str = String(item.str || "");
      if (!str.trim()) continue;
      const tx = lib.Util.transform(viewport.transform, item.transform);
      const fontH = Math.max(5, Math.hypot(tx[2], tx[3]) || Math.hypot(tx[0], tx[1]) || 9);
      const left = tx[4];
      const top = tx[5] - fontH;
      const width = (Number(item.width) || fontH * str.length * 0.45) * viewport.scale;
      raw.push({ str, left, top, right: left + width, bottom: top + fontH, fontH });
    }
    raw.sort((a, b) => (a.top - b.top) || (a.left - b.left));
    const groups = [];
    for (const r of raw) {
      let g = groups.find((gr) => Math.abs(r.top - gr.top) <= Math.max(2, gr.fontH * 0.35));
      if (g) {
        g.items.push(r);
        g.top = Math.min(g.top, r.top);
        g.bottom = Math.max(g.bottom, r.bottom);
        g.left = Math.min(g.left, r.left);
        g.right = Math.max(g.right, r.right);
        g.fontH = Math.max(g.fontH, r.fontH);
      } else {
        groups.push({ ...r, items: [r] });
      }
    }
    groups.sort((a, b) => (a.top - b.top) || (a.left - b.left));
    const lines = [];
    let idx = 0;
    for (const g of groups) {
      g.items.sort((a, b) => a.left - b.left);
      let text = "";
      let prevRight = null;
      for (const it of g.items) {
        const s = it.str;
        if (!text) text = s;
        else {
          const gap = prevRight !== null ? it.left - prevRight : 0;
          const needSpace = gap > Math.max(1.2, g.fontH * 0.13) && !/\s$/.test(text) && !/^\s/.test(s);
          text += (needSpace ? " " : "") + s;
        }
        prevRight = it.right;
      }
      text = text.replace(/\s+/g, " ").trim();
      if (!text) continue;
      idx += 1;
      const letters = text.replace(/[^\p{L}]/gu, "");
      const upper = letters.length > 1 && letters === letters.toUpperCase();
      lines.push({
        id: `p${pageNum}-l${idx}`,
        page: pageNum,
        pageIndex: pageNum - 1,
        idx: idx - 1,
        texto: text,
        x: g.left,
        y: g.top,
        w: Math.max(1, g.right - g.left),
        h: Math.max(4, g.bottom - g.top),
        font_size: round(g.fontH, 2),
        upper,
        order: 0,
      });
    }
    return lines;
  }

  function rebuildLineIndex() {
    let order = 0;
    A.lineById = new Map();
    for (const page of A.pages) {
      page.lines = page.lines || [];
      page.lines.forEach((line, idx) => {
        line.page = page.n;
        line.pageIndex = page.n - 1;
        line.idx = idx;
        line.order = order++;
        if (!line.id) line.id = `p${page.n}-l${idx + 1}`;
        A.lineById.set(line.id, line);
      });
      page.texto = page.lines.map((l) => l.texto).join("\n");
    }
    A.linesFlat = A.pages.flatMap((p) => p.lines);
  }

  async function procesarPdf(file) {
    const lib = await loadPdfJs();
    const buffer = await file.arrayBuffer();
    const pdf = await lib.getDocument({ data: buffer, isEvalSupported: false }).promise;
    A.pdfDoc = pdf;
    const pages = [];
    for (let n = 1; n <= pdf.numPages; n += 1) {
      updateProcessing(`Preparando tu documento · página ${n} de ${pdf.numPages}…`);
      const page = await pdf.getPage(n);
      const viewport = page.getViewport({ scale: 1.5 });
      const tc = await page.getTextContent();
      const lines = linesFromTextContent(tc.items, viewport, n);
      pages.push({
        n,
        width: viewport.width,
        height: viewport.height,
        kind: "pdf",
        lines,
        texto: lines.map((l) => l.texto).join("\n"),
        ocr: false,
      });
      await yieldUI();
    }
    A.pages = pages;
    A.fileKind = "pdf";
    rebuildLineIndex();
  }

  function sanitizeDocxHtml(html) {
    try {
      const doc = new DOMParser().parseFromString(`<div id="root">${html}</div>`, "text/html");
      const root = doc.getElementById("root");
      if (!root) return "";
      root.querySelectorAll("script, iframe, object, embed, link, style, form, input, button").forEach((el) => el.remove());
      root.querySelectorAll("*").forEach((el) => {
        [...el.attributes].forEach((attr) => {
          const name = attr.name.toLowerCase();
          if (name.startsWith("on") || name === "srcdoc") el.removeAttribute(attr.name);
        });
        if (el.tagName === "A") {
          el.removeAttribute("href");
        }
      });
      return root.innerHTML;
    } catch (_) {
      return "";
    }
  }

  async function procesarDocx(file) {
    updateProcessing("Preparando tu documento…");
    const mammoth = await loadMammoth();
    if (!mammoth) throw new Error("No se pudo cargar el lector DOCX local.");
    const buffer = await file.arrayBuffer();
    const htmlRes = await mammoth.convertToHtml({ arrayBuffer: buffer });
    const rawRes = await mammoth.extractRawText({ arrayBuffer: buffer });
    const raw = String(rawRes.value || "");
    const rawLines = raw.split(/\n+/).map((s) => s.replace(/\s+/g, " ").trim()).filter(Boolean);
    const lines = rawLines.map((text, idx) => {
      const letters = text.replace(/[^\p{L}]/gu, "");
      return {
        id: `p1-l${idx + 1}`,
        page: 1,
        pageIndex: 0,
        idx,
        texto: text,
        x: 0, y: 0, w: 1, h: 1,
        font_size: 12,
        upper: letters.length > 1 && letters === letters.toUpperCase(),
        order: idx,
      };
    });
    A.pages = [{
      n: 1,
      width: 800,
      height: 1000,
      kind: "docx",
      html: sanitizeDocxHtml(htmlRes.value || ""),
      lines,
      texto: lines.map((l) => l.texto).join("\n"),
      ocr: false,
    }];
    A.fileKind = "docx";
    rebuildLineIndex();
  }

  async function handleFileInput(file) {
    if (!file) return;
    limpiarDocumentoLocal();
    resetWizard();
    W.receipt = null;
    collapseAvatar();
    showProcessing("Preparando tu documento…");
    try {
      if (file.size > MAX_FILE_MB * 1024 * 1024) {
        throw new Error(`El archivo pesa ${(file.size / 1024 / 1024).toFixed(1)} MB; el máximo es ${MAX_FILE_MB} MB.`);
      }
      const name = String(file.name || "programa");
      const ext = (name.toLowerCase().split(".").pop() || "");
      A.fileName = name;
      A.originalSize = file.size;
      A.fileRef = file; // sólo en memoria mientras dura la sesión de trabajo
      if (ext === "pdf" || file.type === "application/pdf") {
        await procesarPdf(file);
      } else if (ext === "docx" || String(file.type || "").includes("wordprocessingml")) {
        await procesarDocx(file);
      } else {
        throw new Error("Por ahora aceptamos PDF o DOCX. Si tenés otro formato, guardalo como PDF y volvé a intentar.");
      }
      A.fileRef = null; // el original no se conserva en la app; sólo lo necesario en memoria
      if (!A.pages.length) throw new Error("No pudimos leer páginas del documento.");
      // Las páginas que son sólo imagen se leen automáticamente en el dispositivo,
      // sin exponer botones ni jerga técnica al usuario.
      await autoOcrPages();
      A.detectedMeta = detectMetadata();
      A.ui.pageIndex = 0;
      A.ui.mode = null;
      W.step = "metadatos";
      W.metaIndex = 0;
      renderAll();
      await renderCurrentDocumentPage();
      const paginas = A.pages.length === 1 ? "1 página" : `${A.pages.length} páginas`;
      setWizardMessage(`Listo, ya tengo tu documento (${paginas}).`, "ok");
      // Recién ahora, con el documento cargado, se despliega la tarjeta del
      // avatar con las primeras indicaciones.
      expandAvatar(true);
    } catch (err) {
      limpiarDocumentoLocal();
      resetWizard();
      W.receipt = null;
      renderAll();
      setWizardMessage(String(err && err.message ? err.message : err), "error");
      expandAvatar(true);
      toast(String(err && err.message ? err.message : err), "error", 4500);
    } finally {
      hideProcessing();
    }
  }

  /* ------------------------------------------------------------------ */
  /* Parser local determinista + pistas                                 */
  /* ------------------------------------------------------------------ */

  function detectMetadata() {
    const lines = [];
    for (const page of A.pages.slice(0, 2)) for (const line of page.lines) lines.push(line.texto);
    const text = lines.join("\n");
    const clean = (s) => String(s || "").replace(/\s+/g, " ").trim().slice(0, 220);
    const firstLine = (re) => {
      for (const t of lines) if (re.test(t)) return clean(t);
      return "";
    };
    const afterLabel = (re) => {
      for (const t of lines) {
        const m = t.match(re);
        if (m && m[1] && m[1].trim()) return clean(m[1]);
      }
      return "";
    };
    const out = {};
    let inst = afterLabel(/^(?:UNIVERSIDAD|INSTITUCI[OÓ]N|INSTITUTO|COLEGIO)\s*[:\-]\s*(.+)$/i);
    if (!inst) inst = firstLine(/^(?:UNIVERSIDAD|INSTITUTO\s+(?:UNIVERSITARIO|SUPERIOR)|COLEGIO\s+UNIVERSITARIO)\b/i);
    if (inst.length > 150) inst = "";
    if (inst) out.institucion = inst;

    let fac = afterLabel(/^FACULTAD\s*[:\-]\s*(.+)$/i);
    if (!fac) fac = firstLine(/^FACULTAD\b/i);
    if (fac) out.facultad = fac;

    let cat = afterLabel(/^(?:ASIGNATURA|MATERIA|C[ÁA]TEDRA|ESPACIO CURRICULAR|UNIDAD CURRICULAR)\s*[:\-]\s*(.+)$/i);
    if (!cat) {
      for (let i = 0; i < lines.length - 1; i += 1) {
        if (/^PROGRAMA\s+(?:DE|DE LA)\s+(?:ASIGNATURA|MATERIA|C[ÁA]TEDRA)/i.test(lines[i]) && lines[i + 1].length < 130) {
          cat = clean(lines[i + 1]);
          break;
        }
      }
    }
    if (cat) out.catedra = cat;

    let carrera = afterLabel(/^CARRERA\s*[:\-]\s*(.+)$/i);
    if (!carrera) carrera = firstLine(/^CARRERA\b/i);
    if (carrera) out.carrera = carrera;

    const anioMatch = text.match(/(?:A[ÑN]O|CICLO LECTIVO|A[ÑN]O ACAD[ÉE]MICO)[^\n\d]{0,25}((?:19|20)\d{2})/i)
      || lines.slice(0, 14).join(" ").match(/\b((?:19|20)\d{2})\b/);
    if (anioMatch) out.anio = anioMatch[1];

    const equipo = lines
      .filter((t) => /(?:PROFESOR|DOCENTE|TITULAR|ADJUNTO|JTP|AYUDANTE|EQUIPO DOCENTE|JEFE DE TRABAJOS)/i.test(t) && t.length < 140)
      .slice(0, 6)
      .map(clean);
    if (equipo.length) out.equipo = equipo.join(" · ").slice(0, 260);

    let regimen = afterLabel(/^(?:R[ÉE]GIMEN|MODALIDAD)\s*[:\-]\s*(.+)$/i);
    if (!regimen) regimen = firstLine(/^(?:CUATRIMESTRAL|SEMESTRAL|ANUAL)\b/i);
    if (regimen) out.regimen = regimen;
    return out;
  }

  function candidateKey(line) { return line.id; }

  function headingMarker(text) {
    const t = String(text || "").trim();
    let m = t.match(/^(\d+(?:\.\d+)*)([).:\-–—])?\s+/);
    if (m) return { kind: "num", depth: m[1].split(".").length, delim: m[2] || "", token: m[1] };
    m = t.match(/^([IVXLCDM]+)([).:\-–—])?\s+/);
    if (m) return { kind: "roman", depth: 1, delim: m[2] || "", token: m[1] };
    m = t.match(/^([a-zA-Z])([).:\-–—])\s+/);
    if (m) return { kind: "letter", depth: 1, delim: m[2], token: m[1].toLowerCase() };
    m = t.match(/^([•●○▪▫◦·*\-–—])\s+/);
    if (m) return { kind: "bullet", depth: 1, delim: m[1], token: m[1] };
    return null;
  }

  function headingKeyword(text) {
    const n = norm(text);
    const m = n.match(/^(unidad|modulo|parte|bloque|punto|subpunto|capitulo|eje|nucleo|tema|apartado|seccion|guia)\b/);
    return m ? m[1] : null;
  }

  function parentIntervals(parentTipo) {
    if (!parentTipo) return null;
    const layout = computeLayout();
    return layout.containers
      .filter((c) => c.tipo === parentTipo)
      .map((c) => ({ start: c.orden + 1, end: c.fin_orden }));
  }

  function inParentIntervals(line, parentTipo) {
    if (!parentTipo) return true;
    if (!line) return false;
    const intervals = parentIntervals(parentTipo);
    return Boolean(intervals && intervals.some((iv) => line.order >= iv.start && line.order <= iv.end));
  }

  function findStructureCandidates(example, tipo, parentTipo = null) {
    // El ejemplo lo elige la persona: acá sólo se buscan líneas con el MISMO
    // patrón documental (marcador/numeración, palabra de nivel, estilo y
    // sangría) y, si hay jerarquía, únicamente dentro de los contenedores
    // padre ya confirmados. Nunca se inventan puntos en cualquier lugar por
    // tener "dos líneas de texto".
    const confirmedHeadings = new Set();
    for (const c of ((A.pistas.estructura && A.pistas.estructura.contenedores) || [])) {
      for (const id of c.lineas || []) confirmedHeadings.add(id);
    }
    if (parentTipo && !inParentIntervals(example, parentTipo)) return [];
    const parentRanges = parentTipo
      ? computeLayout().containers.filter((c) => c.tipo === parentTipo).map((c) => ({ start: c.orden + 1, end: c.fin_orden }))
      : null;
    const inRange = (l) => !parentRanges || parentRanges.some((iv) => l.order >= iv.start && l.order <= iv.end);
    const lines = (A.linesFlat || []).filter((l) => l.texto.length <= 190);
    const exMarker = headingMarker(example.texto);
    const exKeyword = headingKeyword(example.texto);
    const exFont = Number(example.font_size) || 0;
    const exUpper = Boolean(example.upper);
    const exPageW = (A.pages[example.pageIndex] && A.pages[example.pageIndex].width) || 800;
    const exRelX = example.x / exPageW;

    const matches = lines.filter((l) => {
      if (l.id === example.id) return inRange(l);
      if (!inRange(l)) return false;
      if (confirmedHeadings.has(l.id)) return false;
      if (!l.texto || l.texto.length < 2) return false;

      const marker = headingMarker(l.texto);
      if (exMarker) {
        if (!marker) return false;
        if (marker.kind !== exMarker.kind || marker.depth !== exMarker.depth) return false;
        if (exMarker.delim && marker.delim !== exMarker.delim) return false;
        if (l.texto.length > Math.max(150, example.texto.length * 2.2)) return false;
        return true;
      }

      if (exKeyword) {
        return headingKeyword(l.texto) === exKeyword;
      }

      const page = A.pages[l.pageIndex];
      const relX = l.x / ((page && page.width) || 800);
      if (Math.abs(relX - exRelX) > 0.045) return false;
      if (Boolean(l.upper) !== exUpper) return false;
      if (exFont && l.font_size && Math.abs(Number(l.font_size) - exFont) > Math.max(1.2, exFont * 0.18)) return false;
      const len = l.texto.length;
      if (len > Math.max(130, example.texto.length * 1.8)) return false;
      if (len > 45 && /[.;,]$/.test(l.texto.trim())) return false;
      return true;
    });

    // Patrón de numeración jerárquica aprendido del ejemplo: si el ejemplo es
    // "1.1" dentro de "UNIDAD 1" (el número mayor coincide con el del padre),
    // y en todos los contenedores padre hay candidatos que respetan esa
    // relación, se descartan numeraciones ajenas como "9.9" dentro de la
    // Unidad 3. Si el documento numera de forma continua, no se fuerza.
    let result = matches;
    if (parentTipo && parentRanges && exMarker && exMarker.kind === "num" && exMarker.depth >= 2 && exMarker.token.includes(".")) {
      const byOrder = new Map((A.linesFlat || []).map((l) => [l.order, l]));
      const parentNumberOf = (iv) => {
        const heading = byOrder.get(iv.start - 1);
        if (!heading) return null;
        const m = String(heading.texto).match(/(?:^|\D)(\d+)(?:\D|$)/);
        return m ? Number(m[1]) : null;
      };
      const exIv = parentRanges.find((iv) => example.order >= iv.start && example.order <= iv.end);
      const exMajor = Number(exMarker.token.split(".")[0]);
      const exParentNum = exIv ? parentNumberOf(exIv) : null;
      if (exParentNum !== null && exParentNum === exMajor) {
        const affected = parentRanges.filter((iv) => result.some((l) => l.order >= iv.start && l.order <= iv.end));
        const matching = result.filter((l) => {
          const iv = parentRanges.find((r) => l.order >= r.start && l.order <= r.end);
          if (!iv) return false;
          const pn = parentNumberOf(iv);
          const m = headingMarker(l.texto);
          if (pn === null || !m) return false;
          return Number(m.token.split(".")[0]) === pn;
        });
        if (affected.length && affected.every((iv) => matching.some((l) => l.order >= iv.start && l.order <= iv.end))) {
          result = matching;
        }
      }
    }
    return result.slice(0, 80);
  }

  function findBiblioCandidates(example, tipoLabel) {
    const lines = A.linesFlat || [];
    const exNorm = norm(example.texto);
    const tipoNorm = norm(tipoLabel);
    const typeWords = tipoNorm.split(/\s+/).filter((w) => w.length > 3 && !["otra", "otro"].includes(w));
    const exHasType = typeWords.some((w) => exNorm.includes(w));
    const keywordRe = /(bibliograf|referenc|fuentes|lecturas|textos)/;
    const matches = lines.filter((l) => {
      if (l.texto.length > 180) return false;
      const n = norm(l.texto);
      if (l.id === example.id) return true;
      if (!keywordRe.test(n)) return false;
      if (exHasType) return typeWords.some((w) => n.includes(w));
      return true;
    });
    if (matches.length > 1) return matches;
    const firstWords = exNorm.split(/\s+/).slice(0, 2).join(" ");
    const fallback = lines.filter((l) => l.id === example.id || (firstWords && norm(l.texto).includes(firstWords)));
    return fallback.slice(0, 80);
  }

  function containerLevelMap() {
    const conts = (A.pistas.estructura && A.pistas.estructura.contenedores) || [];
    const parentByType = new Map(conts.map((c) => [c.tipo, c.padre_tipo || null]));
    const cache = new Map();
    function levelOf(tipo, guard = new Set()) {
      if (!tipo) return 0;
      if (cache.has(tipo)) return cache.get(tipo);
      if (guard.has(tipo)) return 0;
      guard.add(tipo);
      const parent = parentByType.get(tipo) || null;
      const lv = parent ? levelOf(parent, guard) + 1 : 0;
      cache.set(tipo, lv);
      return lv;
    }
    return { parentByType, levelOf };
  }

  function computeLayout() {
    const flat = A.linesFlat || [];
    const byOrder = new Map(flat.map((l) => [l.order, l]));
    const lastOrder = flat.length ? flat[flat.length - 1].order : 0;
    const conts = (A.pistas.estructura && A.pistas.estructura.contenedores) || [];
    const { parentByType, levelOf } = containerLevelMap();
    const containerOccs = [];
    for (const c of conts) {
      const ids = Array.isArray(c.lineas) ? c.lineas : [];
      const lines = ids.map((id) => A.lineById.get(id)).filter(Boolean).sort((a, b) => a.order - b.order);
      const level = levelOf(c.tipo);
      lines.forEach((line) => {
        containerOccs.push({
          kind: "container",
          lineId: line.id,
          linea_id: line.id,
          order: line.order,
          tipo: c.tipo,
          etiqueta: c.etiqueta || c.tipo,
          level,
          titulo: line.texto,
          padre_tipo: parentByType.get(c.tipo) || null,
          ownerId: `${c.tipo}:${line.id}`,
        });
      });
    }
    containerOccs.sort((a, b) => a.order - b.order);
    for (let i = 0; i < containerOccs.length; i += 1) {
      const cur = containerOccs[i];
      const next = containerOccs.slice(i + 1).find((o) => o.level <= cur.level);
      cur.endOrder = next ? next.order - 1 : lastOrder;
    }

    const biblioHeads = [];
    for (const b of ((A.pistas.bibliografia && A.pistas.bibliografia.tipos) || [])) {
      const ids = Array.isArray(b.lineas) ? b.lineas : [];
      const lines = ids.map((id) => A.lineById.get(id)).filter(Boolean).sort((x, y) => x.order - y.order);
      const loc = b.ubicacion || { modo: "no_se", contenedor_tipo: null };
      for (const line of lines) {
        let owner = null;
        if (loc.modo === "bajo_contenedor" && loc.contenedor_tipo) {
          owner = containerOccs.filter((o) => o.tipo === loc.contenedor_tipo && o.order < line.order).pop() || null;
        } else if (loc.modo === "mixta") {
          owner = containerOccs.filter((o) => o.order < line.order).pop() || null;
        }
        biblioHeads.push({
          kind: "biblio",
          lineId: line.id,
          order: line.order,
          tipo: b.tipo,
          etiqueta: b.etiqueta || b.tipo,
          ubicacion: loc,
          owner,
          titulo: line.texto,
        });
      }
    }
    biblioHeads.sort((a, b) => a.order - b.order);
    const biblioExclude = [];
    for (let i = 0; i < biblioHeads.length; i += 1) {
      const cur = biblioHeads[i];
      let ownerEnd = cur.owner ? cur.owner.endOrder : lastOrder;
      if (!cur.owner) {
        const nextContainer = containerOccs.find((o) => o.order > cur.order);
        if (nextContainer) ownerEnd = nextContainer.order - 1;
      }
      const nextBib = biblioHeads.slice(i + 1).find((b) => b.order > cur.order);
      if (nextBib && nextBib.order <= ownerEnd) ownerEnd = nextBib.order - 1;
      cur.endOrder = Math.max(cur.order, ownerEnd);
      cur.inicioOrden = cur.order;
      cur.finOrden = cur.endOrder;
      const citas = [];
      for (let o = cur.order + 1; o <= cur.endOrder; o += 1) {
        const l = byOrder.get(o);
        if (l && l.texto) citas.push(l.texto);
      }
      cur.citasTexto = citas.join("\n");
      biblioExclude.push({ start: cur.order, end: cur.endOrder });
    }

    const offset = Math.max(1, Number((A.pistas.contenido && A.pistas.contenido.inicio_offset) || 1));
    const ejRange = (A.pistas.contenido && A.pistas.contenido.ejemplo_rango) || null;
    const containersOut = containerOccs.map((occ) => {
      let startOrder = occ.order + offset;
      let endOrder = Math.max(occ.order, occ.endOrder);
      if (ejRange && ejRange.contenedor_linea_id === occ.lineId && ejRange.inicio_linea_id && ejRange.fin_linea_id) {
        const sLine = A.lineById.get(ejRange.inicio_linea_id);
        const eLine = A.lineById.get(ejRange.fin_linea_id);
        if (sLine && eLine && sLine.order > occ.order && eLine.order >= sLine.order) {
          startOrder = sLine.order;
          endOrder = Math.min(occ.endOrder, eLine.order);
        }
      }
      const lineasContenido = [];
      for (let o = startOrder; o <= endOrder; o += 1) {
        if (biblioExclude.some((r) => o >= r.start && o <= r.end)) continue;
        const l = byOrder.get(o);
        if (l) lineasContenido.push(l);
      }
      const texto = lineasContenido.map((l) => l.texto).join(" ").trim();
      return {
        linea_id: occ.lineId,
        titulo: occ.titulo,
        tipo: occ.tipo,
        etiqueta: occ.etiqueta,
        nivel: occ.level,
        padre_tipo: occ.padre_tipo,
        orden: occ.order,
        inicio_orden: startOrder,
        fin_orden: endOrder,
        inicio_linea_id: lineasContenido.length ? lineasContenido[0].id : null,
        fin_linea_id: lineasContenido.length ? lineasContenido[lineasContenido.length - 1].id : null,
        contenido_lineas: lineasContenido.length,
        texto_preview: shortText(texto, 240),
      };
    });

    const bibliografiasOut = biblioHeads.map((h) => ({
      linea_id: h.lineId,
      titulo: h.titulo,
      tipo: h.tipo,
      etiqueta: h.etiqueta,
      ubicacion_modo: h.ubicacion.modo,
      contenedor_tipo: h.ubicacion.contenedor_tipo || null,
      contenedor_linea_id: h.owner ? h.owner.lineId : null,
      contenedor_etiqueta: h.owner ? h.owner.etiqueta : null,
      inicio_orden: h.inicioOrden,
      fin_orden: h.finOrden,
      citas_caracteres: h.citasTexto.length,
      citas_texto: h.citasTexto,
    }));

    return {
      containers: containersOut,
      bibliografias: bibliografiasOut,
      total_lineas: flat.length,
      ocr_paginas: A.pages.filter((p) => p.ocr).map((p) => p.n),
    };
  }

  function firstContainerOccurrence() {
    const conts = (A.pistas.estructura && A.pistas.estructura.contenedores) || [];
    let best = null;
    for (const c of conts) {
      for (const id of c.lineas || []) {
        const line = A.lineById.get(id);
        if (line && (!best || line.order < best.line.order)) best = { line, tipo: c.tipo };
      }
    }
    return best;
  }

  function isConfirmedContainerHeading(lineId) {
    return ((A.pistas.estructura && A.pistas.estructura.contenedores) || [])
      .some((c) => (c.lineas || []).includes(lineId));
  }
  function isConfirmedBiblioHeading(lineId) {
    return ((A.pistas.bibliografia && A.pistas.bibliografia.tipos) || [])
      .some((b) => (b.lineas || []).includes(lineId));
  }

  /* ------------------------------------------------------------------ */
  /* Render documento y overlay de líneas                                */
  /* ------------------------------------------------------------------ */

  function renderVisibility() {
    const upload = $("upload-screen");
    const workspace = $("workspace");
    const receipt = $("upload-receipt");
    if (W.receipt) {
      upload.classList.remove("hidden");
      workspace.classList.add("hidden");
      receipt.classList.remove("hidden");
      receipt.innerHTML = `<strong>✅ Recibido · tu programa ya está en camino</strong>
        <div>Recibimos tu programa para analizarlo. Podés cerrar esta pantalla cuando quieras.</div>
        <div class="tiny" style="margin-top:5px">El documento original no se subió ni se guardó en la app: sigue en tu teléfono.</div>`;
      $("upload-label-content").innerHTML = `<span>📂</span> Procesar otro programa`;
    } else if (A.pages.length) {
      upload.classList.add("hidden");
      workspace.classList.remove("hidden");
      receipt.classList.add("hidden");
    } else {
      upload.classList.remove("hidden");
      workspace.classList.add("hidden");
      receipt.classList.add("hidden");
      $("upload-label-content").innerHTML = `<span>📂</span> Elegir archivo (PDF o DOCX)`;
    }
  }

  function renderDocToolbar() {
    const nameEl = $("doc-name");
    if (!nameEl) return;
    if (!A.pages.length) {
      nameEl.textContent = "—";
      $("doc-meta").textContent = "—";
      $("doc-page-indicator").textContent = "1 / 1";
      return;
    }
    nameEl.textContent = A.fileName || "Documento";
    const paginas = A.pages.length === 1 ? "1 página" : `${A.pages.length} páginas`;
    $("doc-meta").textContent = `${paginas} · ${A.fileKind.toUpperCase()}`;
    $("doc-page-indicator").textContent = `${A.ui.pageIndex + 1} / ${A.pages.length}`;
    $("doc-prev").disabled = A.ui.pageIndex <= 0;
    $("doc-next").disabled = A.ui.pageIndex >= A.pages.length - 1;
  }

  function lineClasses(line) {
    let cls = "";
    const mode = A.ui.mode;
    if (mode === "pick_example") {
      if (A.temp.exampleId === line.id) cls += " example";
    } else if (mode === "confirm_candidates") {
      if (A.temp.exampleId === line.id) cls += " example";
      if (A.temp.candidateIds && A.temp.candidateIds.has(line.id)) cls += " candidate selected";
    } else if (mode === "content_anchor") {
      const start = A.temp.contentStartId ? A.lineById.get(A.temp.contentStartId) : null;
      const end = A.temp.contentEndId ? A.lineById.get(A.temp.contentEndId) : null;
      if (start && !end && line.id === start.id) cls += " example";
      if (start && end) {
        if (line.order >= start.order && line.order <= end.order) cls += " content-range";
        if (line.id === start.id || line.id === end.id) cls += " example";
      }
    }
    if (isConfirmedContainerHeading(line.id)) cls += " heading";
    if (isConfirmedBiblioHeading(line.id)) cls += " biblio-heading";
    return cls;
  }

  function renderOverlay(page) {
    const overlay = $("doc-overlay");
    if (!overlay) return;
    const clickable = !!A.ui.mode;
    overlay.innerHTML = (page.lines || []).map((line) => {
      const left = Math.max(0, (line.x / page.width) * 100);
      const top = Math.max(0, (line.y / page.height) * 100);
      const width = Math.max(1.5, (line.w / page.width) * 100);
      const height = Math.max(1.8, (line.h / page.height) * 100);
      const cls = lineClasses(line);
      const label = esc(shortText(line.texto, 110));
      return `<div class="line-hit${clickable ? " clickable" : ""}${cls}" data-line-id="${esc(line.id)}" title="${label}" aria-label="${label}" style="left:${left.toFixed(3)}%;top:${top.toFixed(3)}%;width:${width.toFixed(3)}%;height:${height.toFixed(3)}%"></div>`;
    }).join("");
  }

  function updateOverlay() {
    if (!A.pages.length) return;
    const clickable = !!A.ui.mode;
    document.querySelectorAll("#doc-page-host [data-line-id]").forEach((el) => {
      const line = A.lineById.get(el.dataset.lineId);
      if (!line) return;
      const cls = lineClasses(line);
      if (el.classList.contains("docx-line")) {
        el.className = `docx-line${clickable ? " clickable" : ""}${cls}`;
      } else {
        el.className = `line-hit${clickable ? " clickable" : ""}${cls}`;
      }
    });
  }

  async function renderCurrentDocumentPage() {
    const host = $("doc-page-host");
    if (!host) return;
    if (!A.pages.length) {
      host.innerHTML = `<div class="doc-empty">Cargando documento…</div>`;
      return;
    }
    const page = A.pages[A.ui.pageIndex];
    if (!page) return;
    const token = ++A.ui.renderToken;
    if (page.kind === "pdf") {
      host.innerHTML = `<div class="doc-page-wrap"><canvas id="doc-canvas"></canvas><div id="doc-overlay" class="doc-overlay"></div></div>`;
      if (!A.pdfDoc) return;
      try {
        const pdfPage = await A.pdfDoc.getPage(page.n);
        const viewport = pdfPage.getViewport({ scale: 1.5 });
        if (token !== A.ui.renderToken) return;
        const canvas = $("doc-canvas");
        if (!canvas) return;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        const ctx = canvas.getContext("2d", { alpha: false });
        await pdfPage.render({ canvasContext: ctx, viewport }).promise;
        if (token !== A.ui.renderToken) return;
        A.ui.currentCanvas = canvas;
        renderOverlay(page);
      } catch (err) {
        host.innerHTML = `<div class="doc-empty">No se pudo renderizar esta página: ${esc(err.message || err)}</div>`;
      }
    } else if (page.kind === "docx") {
      host.innerHTML = `<div class="docx-wrap">
        <div class="docx-preview">${page.html || "<em>(Sin vista previa HTML; usá las líneas de abajo.)</em>"}</div>
        <div class="docx-lines">
          <div class="docx-lines-title">Líneas del documento (tocá una para usarla como ejemplo):</div>
          ${(page.lines || []).map((l) => `<div class="docx-line" data-line-id="${esc(l.id)}">${esc(l.texto)}</div>`).join("")}
        </div>
      </div>`;
      A.ui.currentCanvas = null;
      updateOverlay();
    }
    renderDocToolbar();
  }

  function setPage(index) {
    if (!A.pages.length) return;
    const bounded = Math.max(0, Math.min(A.pages.length - 1, index));
    if (bounded === A.ui.pageIndex) return;
    A.ui.pageIndex = bounded;
    renderDocToolbar();
    renderCurrentDocumentPage().then(updateOverlay);
  }

  async function ocrCanvasToLines(canvas, page) {
    const Tesseract = await loadTesseract();
    if (!Tesseract) throw new Error("No se pudo cargar el lector de imágenes");
    const worker = await Tesseract.createWorker("spa", 1, {
      workerPath: TESSERACT_WORKER_URL,
      corePath: TESSERACT_CORE_URL,
      langPath: TESSERACT_LANG_URL,
      logger: (m) => {
        if (m && m.status) updateProcessing("Leyendo una página que es imagen…");
      },
    });
    let result;
    try {
      result = await worker.recognize(canvas);
    } finally {
      try { await worker.terminate(); } catch (_) {}
    }
    const text = String(result && result.data && result.data.text || "");
    const rawLines = text.split(/\n+/).map((s) => s.replace(/\s+/g, " ").trim()).filter(Boolean);
    if (!rawLines.length) return [];
    const height = page.height || 1000;
    const width = page.width || 800;
    const lineH = (height * 0.86) / Math.max(1, rawLines.length);
    return rawLines.map((lineText, idx) => {
      const letters = lineText.replace(/[^\p{L}]/gu, "");
      return {
        id: `p${page.n}-ocr${idx + 1}`,
        page: page.n,
        pageIndex: page.n - 1,
        idx,
        texto: lineText,
        x: width * 0.06,
        y: height * 0.06 + idx * lineH,
        w: width * 0.88,
        h: Math.max(8, lineH * 0.85),
        font_size: round(Math.max(7, lineH * 0.45), 2),
        upper: letters.length > 1 && letters === letters.toUpperCase(),
        order: 0,
      };
    });
  }

  async function autoOcrPages() {
    if (!A.pdfDoc) return;
    const pendientes = A.pages.filter((p) => p.kind === "pdf" && wordCount(p.texto) < 4);
    for (const page of pendientes) {
      updateProcessing(`Leyendo una página que es imagen (${page.n} de ${A.pages.length})…`);
      try {
        const pdfPage = await A.pdfDoc.getPage(page.n);
        const viewport = pdfPage.getViewport({ scale: 1.5 });
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        const ctx = canvas.getContext("2d", { alpha: false });
        await pdfPage.render({ canvasContext: ctx, viewport }).promise;
        const lines = await ocrCanvasToLines(canvas, page);
        canvas.width = 1;
        canvas.height = 1;
        if (lines.length) {
          page.lines = lines;
          page.ocr = true;
          page.texto = lines.map((l) => l.texto).join("\n");
          rebuildLineIndex();
        }
      } catch (err) {
        console.warn("No se pudo leer una página en imagen", page.n, err);
      }
    }
  }

  /* ------------------------------------------------------------------ */
  /* Documento: click en líneas (ejemplo / candidatos / contenido)       */
  /* ------------------------------------------------------------------ */

  function onDocLineClick(line) {
    const mode = A.ui.mode;
    if (mode === "pick_example") {
      pickExampleLine(line);
    } else if (mode === "confirm_candidates") {
      toggleCandidate(line.id, false);
    } else if (mode === "content_anchor") {
      chooseContentAnchor(line);
    }
  }

  function pickExampleLine(line) {
    A.temp.exampleId = line.id;
    if (W.step === "estructura_ejemplo") {
      const tipo = W.structTypes[W.structIndex] || "";
      const prevTypes = uniq(((A.pistas.estructura && A.pistas.estructura.contenedores) || []).map((c) => c.tipo));
      A.temp.candidateIds = new Set();
      A.temp.parentTipo = null;
      if (prevTypes.length) {
        // Primero la jerarquía: recién después se buscan ejemplos dentro del
        // contenedor padre elegido, nunca en cualquier parte del documento.
        W.parentOptions = prevTypes;
        W.parentChoice = "nivel_principal";
        W.step = "estructura_padre";
        renderWizard();
        updateOverlay();
        return;
      }
      const matches = findStructureCandidates(line, tipo, null);
      A.temp.candidateIds = new Set(matches.map((l) => l.id));
      W.step = "estructura_confirmar";
      renderWizard();
      updateOverlay();
    } else if (W.step === "biblio_ejemplo") {
      const tipo = W.biblioTypes[W.biblioIndex] || "";
      const matches = findBiblioCandidates(line, tipo);
      A.temp.candidateIds = new Set(matches.map((l) => l.id));
      W.step = "biblio_confirmar";
      renderWizard();
      updateOverlay();
    }
  }

  function toggleCandidate(lineId, jumpPage) {
    if (!A.temp.candidateIds) return;
    const line = A.lineById.get(lineId);
    if (!A.temp.candidateIds.has(lineId) && A.temp.parentTipo && !inParentIntervals(line, A.temp.parentTipo)) {
      toast(`Esa línea no está dentro de ${A.temp.parentTipo}. Sólo se agregan líneas dentro del contenedor padre.`, "error", 3600);
      return;
    }
    if (A.temp.candidateIds.has(lineId)) A.temp.candidateIds.delete(lineId);
    else A.temp.candidateIds.add(lineId);
    if (jumpPage && line) {
      if (line.pageIndex !== A.ui.pageIndex) {
        A.ui.pageIndex = line.pageIndex;
        renderDocToolbar();
        renderCurrentDocumentPage().then(() => { updateOverlay(); renderWizard(); });
      }
    }
    renderWizard();
    updateOverlay();
    if (line && jumpPage && line.pageIndex !== A.ui.pageIndex) setPage(line.pageIndex);
  }

  function chooseContentAnchor(line) {
    const first = firstContainerOccurrence();
    if (!first) { toast("No hay contenedores confirmados.", "error"); return; }
    if (line.order <= first.line.order) {
      toast("Tocá una línea del contenido, debajo del título de " + first.tipo + ".", "error");
      return;
    }
    if (!A.temp.contentStartId || A.temp.contentEndId) {
      A.temp.contentStartId = line.id;
      A.temp.contentEndId = null;
      A.temp.contentOffset = Math.max(1, line.order - first.line.order);
      A.pistas.contenido.inicio_offset = A.temp.contentOffset;
      A.pistas.contenido.ejemplo_rango = {
        contenedor_linea_id: first.line.id,
        inicio_linea_id: line.id,
        fin_linea_id: null,
      };
      renderWizard();
      updateOverlay();
      toast("Inicio marcado. Ahora tocá la última línea del contenido.", "ok");
      return;
    }
    const start = A.lineById.get(A.temp.contentStartId);
    if (!start || line.order < start.order) {
      toast("El fin debe estar en la misma línea o después del inicio.", "error");
      return;
    }
    A.temp.contentEndId = line.id;
    A.pistas.contenido.ejemplo_rango = {
      contenedor_linea_id: first.line.id,
      inicio_linea_id: start.id,
      fin_linea_id: line.id,
    };
    renderWizard();
    updateOverlay();
    toast(`Rango marcado: ${line.order - start.order + 1} línea(s) de ejemplo.`, "ok");
  }

  /* ------------------------------------------------------------------ */
  /* Wizard: render de preguntas y acciones                             */
  /* ------------------------------------------------------------------ */

  function progressForStep() {
    switch (W.step) {
      case "upload": return { pct: 0, text: "Inicio" };
      case "metadatos": return { pct: 8 + Math.round((W.metaIndex / META_FIELDS.length) * 32), text: `Metadatos ${Math.min(W.metaIndex + 1, META_FIELDS.length)}/${META_FIELDS.length}` };
      case "estructura_tipos": return { pct: 44, text: "Estructura" };
      case "estructura_ejemplo":
      case "estructura_confirmar":
      case "estructura_padre": return { pct: 50 + Math.round((W.structIndex / Math.max(1, W.structTypes.length)) * 12), text: "Contenedores" };
      case "contenido": return { pct: 64, text: "Contenido" };
      case "biblio_tipos": return { pct: 69, text: "Bibliografía" };
      case "biblio_ejemplo":
      case "biblio_confirmar":
      case "biblio_ubicacion": return { pct: 73 + Math.round((W.biblioIndex / Math.max(1, W.biblioTypes.length)) * 12), text: "Bibliografía" };
      case "materiales": return { pct: 88, text: "Material de cátedra" };
      case "resumen": return { pct: 96, text: "Resumen" };
      case "enviado": return { pct: 100, text: "Enviado" };
      default: return { pct: 0, text: "" };
    }
  }

  function setModeForStep() {
    const step = W.step;
    if (step === "estructura_ejemplo" || step === "biblio_ejemplo") A.ui.mode = "pick_example";
    else if (step === "estructura_confirmar" || step === "biblio_confirmar") A.ui.mode = "confirm_candidates";
    else if (step === "contenido") A.ui.mode = "content_anchor";
    else A.ui.mode = null;
  }

  function renderWizard() {
    setModeForStep();
    const prog = progressForStep();
    $("wizard-progress").innerHTML = `
      <div class="wp-text"><span>${esc(prog.text)}</span><span>${prog.pct}%</span></div>
      <div class="wp-bar"><div class="wp-fill" style="width:${prog.pct}%"></div></div>`;
    const stateEl = $("avatar-state");
    if (stateEl) stateEl.textContent = prog.text || "Asistente local";
    const host = $("wizard-content");
    if (!host) return;
    let html = "";
    switch (W.step) {
      case "upload":
        html = `<h2>¡Hola! Soy Fénix 👋</h2>
          <p>Subí tu <strong>programa de cátedra</strong> y te voy a acompañar con preguntas cortas para que nuestros expertos neuronales entiendan tu documento.</p>
          <p class="hint">No tenés que llenar una plantilla enorme: vos me mostrás los datos y un ejemplo de cada parte; el resto lo propongo yo y vos confirmás.</p>
          <p class="hint">Todo se procesa en tu dispositivo. El archivo original no se sube ni se queda guardado en la app.</p>`;
        break;

      case "metadatos": {
        const field = META_FIELDS[Math.min(W.metaIndex, META_FIELDS.length - 1)];
        const saved = A.pistas.metadatos[field.key];
        const detected = A.detectedMeta[field.key] || "";
        const savedIsCorrection = Boolean(saved && saved.confirmado && saved.aparece && typeof saved.valor === "string" && saved.valor.trim() && saved.valor !== detected);
        const value = saved && typeof saved.valor === "string" ? saved.valor : detected;
        const hasValue = Boolean(String(value || "").trim());
        const suggestionLabel = savedIsCorrection ? "Tu corrección" : "Sugerido por Fénix";
        if (field.libre) {
          if (W.metaEditing) {
            html = `<h2>Agregar otro dato</h2>
              <p>Escribilo acá. Si preferís no agregar nada, cancelá.</p>
              <div class="w-label">Otros datos visibles en la portada</div>
              <textarea id="w-meta-otros" rows="3" placeholder="Ej.: resolución, plan de estudios, cantidad de horas, observaciones…">${esc(value)}</textarea>
              <div class="wizard-actions">
                ${W.metaIndex > 0 ? `<button type="button" class="w-btn" data-a="meta-back">← Atrás</button>` : ""}
                <button type="button" class="w-btn" data-a="meta-edit-cancel">Cancelar</button>
                <button type="button" class="w-btn primary" data-a="meta-confirm">Guardar y continuar</button>
              </div>`;
          } else {
            html = `<h2>¿Qué otro dato aparece?</h2>
              <p>Además de los anteriores, mirá la portada. ¿Hay algún otro dato que Fénix debería tener en cuenta?</p>
              ${hasValue ? `<div class="detected"><span class="k">Otros datos</span><span class="detected-value">${esc(value)}</span></div>` : `<p class="hint">No agregaste otros datos todavía.</p>`}
              <div class="wizard-actions">
                ${W.metaIndex > 0 ? `<button type="button" class="w-btn" data-a="meta-back">← Atrás</button>` : ""}
                <button type="button" class="w-btn" data-a="meta-skip-otros">No hay más datos</button>
                <button type="button" class="w-btn primary" data-a="meta-edit">✎ ${hasValue ? "Corregir" : "Agregar dato"}</button>
              </div>`;
          }
        } else if (W.metaEditing) {
          html = `<h2>Corregir ${esc(field.label.toLowerCase())}</h2>
            <p>Escribí el dato tal como aparece en el documento y guardalo.</p>
            <div class="w-label">${esc(field.label)}</div>
            <input type="text" id="w-meta-input" value="${esc(value)}" placeholder="Escribí el dato tal como aparece en el documento…" autocomplete="off">
            <div class="wizard-actions">
              ${W.metaIndex > 0 ? `<button type="button" class="w-btn" data-a="meta-back">← Atrás</button>` : ""}
              <button type="button" class="w-btn" data-a="meta-edit-cancel">Cancelar</button>
              <button type="button" class="w-btn primary" data-a="meta-confirm">Guardar</button>
            </div>`;
        } else {
          html = `<h2>Mirá la página 1: ¿aparece ${esc(field.label.toLowerCase())}?</h2>
            ${hasValue ? `<div class="detected"><span class="k">${esc(suggestionLabel)}</span><span class="detected-value">${esc(value)}</span></div>` : `<p class="hint">No encontramos una sugerencia automática. Podés escribir el dato o marcar que no aparece.</p>`}
            <p class="hint">Si está bien, confirmalo. Si Fénix lo detectó mal o no aparece, usá las opciones de abajo.</p>
            <div class="wizard-actions">
              ${W.metaIndex > 0 ? `<button type="button" class="w-btn" data-a="meta-back">← Atrás</button>` : ""}
              <button type="button" class="w-btn" data-a="meta-absent">No aparece</button>
              <button type="button" class="w-btn" data-a="meta-edit">✎ ${hasValue ? "Corregir" : "Escribir dato"}</button>
              ${hasValue ? `<button type="button" class="w-btn primary" data-a="meta-confirm">✓ Sí, es este</button>` : ""}
            </div>`;
        }
        break;
      }

      case "estructura_tipos":
        html = `<h2>¿Cómo se dividen los contenidos?</h2>
          <p>Marcá todos los niveles que aparezcan en el documento. Después vas a tocar un ejemplo de cada uno en la página.</p>
          ${STRUCT_TYPES.map((t) => `<label class="w-check"><input type="checkbox" name="w-struct-type" value="${esc(t)}" ${W.structTypes.includes(t) ? "checked" : ""}><span>${esc(t)}</span></label>`).join("")}
          <div class="w-label">¿Aparece con otro nombre? Escribilo acá</div>
          <input type="text" id="w-struct-custom" value="${esc(W.customStruct || "")}" placeholder="Ej.: eje, núcleo, capítulo, tema…" autocomplete="off">
          <p class="hint">No hace falta contar cantidades a mano: elegís un ejemplo y Fénix busca los parecidos para que confirmes.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="struct-types-skip">No aparece / no sé</button>
            <button type="button" class="w-btn primary" data-a="struct-types-continue">Buscar ejemplos →</button>
          </div>`;
        break;

      case "estructura_ejemplo": {
        const tipo = W.structTypes[W.structIndex] || "";
        html = `<h2>Marcá un ejemplo de ${esc(tipo)}</h2>
          <p>Tocá en el documento el <strong>título</strong> de una ${esc(tipo)}. Por ejemplo, si ves «Unidad 1: …», tocá esa línea.</p>
          <p class="hint">Estoy listo para recibir tu clic. Podés cambiar de página con ◀ ▶. Si el título está partido en varias líneas, elegí la línea que lo identifica mejor.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="struct-back-types">← Cambiar tipos</button>
            <button type="button" class="w-btn" data-a="struct-skip-type">Saltar este tipo</button>
          </div>`;
        break;
      }

      case "estructura_confirmar": {
        const tipo = W.structTypes[W.structIndex] || "";
        const parentTxt = A.temp.parentTipo ? ` dentro de ${esc(A.temp.parentTipo)}` : "";
        const lines = [...A.temp.candidateIds].map((id) => A.lineById.get(id)).filter(Boolean).sort((a, b) => a.order - b.order);
        html = `<h2>Encontré ${lines.length} posible(s) ${esc(tipo)}${parentTxt}</h2>
          <p>Comparé el patrón de tu ejemplo (numeración/etiqueta, formato, tamaño y ubicación). Tocá una línea resaltada en el documento o de la lista para agregarla o quitarla. Cuando esté bien, confirmá.</p>
          <div class="w-list">${lines.length ? lines.map((l) => `
            <button type="button" class="w-list-item on" data-a="toggle-candidate" data-line-id="${esc(l.id)}">
              <span class="box">☑</span><span>${esc(shortText(l.texto, 84))}</span><span class="pg">p. ${l.page}</span>
            </button>`).join("") : `<div class="w-message">No seleccionaste ninguna línea. Volvé a elegir un ejemplo o tocá una línea del documento.</div>`}</div>
          <p class="hint">${A.temp.parentTipo ? `Sólo se muestran y agregan líneas dentro de <strong>${esc(A.temp.parentTipo)}</strong>; Fénix no inventa ${esc(tipo)} en otras secciones.` : "Sólo se muestran líneas con un patrón parecido al ejemplo que marcaste."} El orden se toma del documento.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="struct-repick">Volver a elegir ejemplo</button>
            <button type="button" class="w-btn primary" data-a="struct-confirm" ${lines.length ? "" : "disabled"}>Confirmar estas ${lines.length}</button>
          </div>`;
        break;
      }

      case "estructura_padre": {
        const tipo = W.structTypes[W.structIndex] || "";
        const options = [...W.parentOptions, "nivel_principal"];
        html = `<h2>¿${esc(tipo)} está debajo de qué?</h2>
          <p>Ya marcaste: ${esc(W.parentOptions.join(", "))}. Elegí dónde vive <strong>${esc(tipo)}</strong>; después buscamos el ejemplo y los parecidos <strong>sólo dentro</strong> de ese contenedor.</p>
          <div class="w-scale">${options.map((opt) => {
            const label = opt === "nivel_principal" ? "Es el nivel principal" : `Debajo de ${opt}`;
            const on = (W.parentChoice || "nivel_principal") === opt;
            return `<button type="button" class="${on ? "on" : ""}" data-a="struct-parent-set" data-parent="${esc(opt)}">${esc(label)}</button>`;
          }).join("")}</div>
          <p class="hint">Sólo se muestran los niveles que ya marcaste. Un ${esc(tipo)} nunca se busca debajo de cualquier sección: respeta la jerarquía que elijas.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn primary" data-a="struct-parent-confirm">Confirmar jerarquía</button>
          </div>`;
        break;
      }

      case "contenido": {
        const layout = computeLayout();
        const first = firstContainerOccurrence();
        const firstTitle = first ? shortText(first.line.texto, 80) : "";
        const start = A.temp.contentStartId ? A.lineById.get(A.temp.contentStartId) : null;
        const end = A.temp.contentEndId ? A.lineById.get(A.temp.contentEndId) : null;
        let marksHtml = "";
        if (first) {
          if (!start) {
            marksHtml = `<div class="w-message">Tocá en el documento la <strong>primera línea</strong> que querés que sea contenido de <strong>${esc(first.tipo)}</strong> («${esc(firstTitle)}»). Después te pido la última.</div>`;
          } else if (!end) {
            marksHtml = `<div class="w-message">Inicio marcado: «${esc(shortText(start.texto, 70))}». Ahora tocá la <strong>última línea</strong> del contenido que querés incluir.</div>`;
          } else {
            marksHtml = `<div class="w-message ok">Rango de ejemplo marcado: «${esc(shortText(start.texto, 45))}» → «${esc(shortText(end.texto, 45))}» · ${end.order - start.order + 1} línea(s).</div>`;
          }
        }
        html = `<h2>Marcá el contenido de ejemplo</h2>
          ${first ? `<p>Vos elegís las coordenadas del material: tocá la primera y la última línea del contenido de <strong>${esc(first.tipo)}</strong> («${esc(firstTitle)}»). Con ese rango de ejemplo, Fénix busca el mismo patrón en los demás contenedores confirmados.</p>${marksHtml}` : `<p>No hay contenedores confirmados; podés seguir con la bibliografía.</p>`}
          <div class="w-summary">
            <div class="row-s"><div class="k">Contenedores confirmados</div><div class="v">${layout.containers.length}</div></div>
            <div class="row-s"><div class="k">Líneas de contenido resultantes</div><div class="v">${layout.containers.reduce((n, c) => n + (c.contenido_lineas || 0), 0)}</div></div>
            ${first ? `<div class="row-s"><div class="k">Rango de ejemplo</div><div class="v">${start && end ? `${start.order} → ${end.order} (${end.order - start.order + 1} líneas)` : "Sin terminar de marcar"}</div></div>` : ""}
          </div>
          <p class="hint">Las líneas intermedias quedan dentro del rango. El resto de los contenedores usa tu ejemplo como patrón dentro de su propia jerarquía; las bibliografías se excluyen cuando las marquemos.</p>
          <div class="wizard-actions">
            ${start && end ? `<button type="button" class="w-btn primary" data-a="content-continue">Usar este rango y seguir →</button>
              <button type="button" class="w-btn" data-a="content-reset">Reiniciar marcas</button>
              <button type="button" class="w-btn ghost" data-a="content-auto">Usar propuesta automática</button>` : `${start ? `<button type="button" class="w-btn" data-a="content-reset">Reiniciar marcas</button>` : ""}
              <button type="button" class="w-btn primary" data-a="content-auto">Usar propuesta automática</button>`}
          </div>`;
        break;
      }

      case "biblio_tipos":
        html = `<h2>Tipos de bibliografía del documento</h2>
          <p>Marcá todos los tipos que aparezcan. Después tocás un ejemplo de cada tipo y me decís dónde aparece.</p>
          ${BIBLIO_TYPES.map((b) => `<label class="w-check"><input type="checkbox" name="w-biblio-type" value="${esc(b.label)}" ${W.biblioTypes.includes(b.label) ? "checked" : ""}><span>${esc(b.label)}</span></label>`).join("")}
          <div class="w-label">¿Otra categoría? Escribila acá</div>
          <input type="text" id="w-biblio-custom" value="${esc(W.customBiblio || "")}" placeholder="Ej.: crítica, anexos documentales, lecturas previas…" autocomplete="off">
          <p class="hint">Opciones frecuentes: obligatoria, complementaria, general, específica, ampliatoria u otra que use tu documento.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="biblio-types-skip">No aparece / saltar</button>
            <button type="button" class="w-btn primary" data-a="biblio-types-continue">Elegir ejemplos →</button>
          </div>`;
        break;

      case "biblio_ejemplo": {
        const tipo = W.biblioTypes[W.biblioIndex] || "";
        html = `<h2>Marcá un ejemplo de bibliografía ${esc(tipo)}</h2>
          <p>Tocá en el documento el <strong>título</strong> que anuncia esa bibliografía, por ejemplo «Bibliografía obligatoria», «Referencias» o «Bibliografía complementaria».</p>
          <p class="hint">Elegí una línea de título, no una cita suelta. Fénix buscará los demás lugares parecidos para que los confirmes.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="biblio-back-types">← Cambiar tipos</button>
            <button type="button" class="w-btn" data-a="biblio-skip-type">Saltar este tipo</button>
          </div>`;
        break;
      }

      case "biblio_confirmar": {
        const tipo = W.biblioTypes[W.biblioIndex] || "";
        const lines = [...A.temp.candidateIds].map((id) => A.lineById.get(id)).filter(Boolean).sort((a, b) => a.order - b.order);
        html = `<h2>Encontré ${lines.length} lugar(es) de bibliografía ${esc(tipo)}</h2>
          <p>Tocá líneas del documento o de la lista para agregar o quitar lugares. Después confirmá.</p>
          <div class="w-list">${lines.length ? lines.map((l) => `
            <button type="button" class="w-list-item on" data-a="toggle-candidate" data-line-id="${esc(l.id)}">
              <span class="box">☑</span><span>${esc(shortText(l.texto, 84))}</span><span class="pg">p. ${l.page}</span>
            </button>`).join("") : `<div class="w-message">No hay lugares seleccionados. Volvé a elegir el ejemplo o tocá el título en el documento.</div>`}</div>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="biblio-repick">Volver a elegir ejemplo</button>
            <button type="button" class="w-btn primary" data-a="biblio-confirm" ${lines.length ? "" : "disabled"}>Confirmar estos ${lines.length}</button>
          </div>`;
        break;
      }

      case "biblio_ubicacion": {
        const tipo = W.biblioTypes[W.biblioIndex] || "";
        const contTypes = uniq((A.pistas.estructura.contenedores || []).map((c) => c.tipo));
        const loc = W.biblioLocChoice || "";
        const opts = [];
        for (const t of contTypes) opts.push({ value: `bajo:${t}`, label: `Debajo de ${t}` });
        opts.push({ value: "final", label: "Al final del programa" });
        opts.push({ value: "mixta", label: "En varios lugares / mixta" });
        opts.push({ value: "no_se", label: "No estoy seguro/a" });
        html = `<h2>¿Dónde aparece la bibliografía ${esc(tipo)}?</h2>
          <p>Elegí una opción. Sólo te muestro los contenedores que marcaste antes.</p>
          <div class="w-scale">${opts.map((o) => `<button type="button" class="${loc === o.value ? "on" : ""}" data-a="biblio-loc-set" data-loc="${esc(o.value)}">${esc(o.label)}</button>`).join("")}</div>
          <p class="hint">Si está debajo de cada ${contTypes[0] || "unidad"}, Fénix lo asocia a ese contenedor. Si aparece en otro lugar, también lo tiene en cuenta.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn primary" data-a="biblio-loc-confirm" ${loc ? "" : "disabled"}>Confirmar ubicación</button>
          </div>`;
        break;
      }

      case "materiales": {
        const mats = A.materialFiles || [];
        html = `<h2>Material de cátedra (opcional)</h2>
          <p>Si querés, sumá también textos de cátedra, apuntes o documentos bibliográficos. Se procesan directamente en tu dispositivo; el original no se sube ni se guarda.</p>
          <div class="w-label">Agregar material (PDF, DOCX, TXT o MD)</div>
          <input type="file" id="material-input" multiple accept=".pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown">
          ${mats.length ? `<div class="w-summary">${mats.map((m) => `<div class="row-s"><div class="k">${esc(shortText(m.nombre, 30))}</div><div class="v">${m.palabras} palabras${m.tipo ? " · " + esc(m.tipo) : ""}</div></div>`).join("")}</div>` : `<p class="hint">Todavía no agregaste material. Podés continuar sin material y enviar sólo el programa.</p>`}
          <p class="hint">Al enviar, sólo se comparte la información necesaria para analizar tu programa. Tus archivos originales quedan en tu teléfono.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn primary" data-a="materials-continue">${mats.length ? "Continuar con " + mats.length + " material(es) →" : "Continuar sin material →"}</button>
          </div>`;
        break;
      }

      case "resumen": {
        const layout = computeLayout();
        const meta = A.pistas.metadatos || {};
        const conts = A.pistas.estructura.contenedores || [];
        const bibs = A.pistas.bibliografia.tipos || [];
        const counts = {};
        for (const c of conts) counts[c.tipo] = (c.lineas || []).length + (counts[c.tipo] || 0);
        html = `<h2>Esto entendí del documento</h2>
          <p>Revisá el resumen. Si algo no coincide, podés volver atrás; si está bien, lo enviamos.</p>
          <div class="w-summary">
            <div class="row-s"><div class="k">Archivo</div><div class="v">${esc(A.fileName)} · ${A.pages.length} pág.</div></div>
            <div class="row-s"><div class="k">Metadatos</div><div class="v">${Object.entries(meta).filter(([, v]) => v && v.confirmado).map(([k, v]) => `${esc({institucion:"Universidad",facultad:"Facultad",catedra:"Cátedra / asignatura",carrera:"Carrera",anio:"Año",equipo:"Equipo docente",regimen:"Régimen / carga horaria",otros_visibles:"Otros datos"}[k] || k)}: ${esc(v.aparece ? (v.valor || "—") : "no aparece")}`).join("<br>") || "Sin confirmar"}</div></div>
            <div class="row-s"><div class="k">Contenedores</div><div class="v">${conts.length ? conts.map((c) => `${esc(c.tipo)}: ${(c.lineas || []).length}${c.padre_tipo ? ` (debajo de ${esc(c.padre_tipo)})` : ""}`).join("<br>") : "No se marcaron contenedores"}</div></div>
            <div class="row-s"><div class="k">Contenido</div><div class="v">${layout.containers.length} bloque(s) · ${layout.containers.reduce((n, c) => n + (c.contenido_lineas || 0), 0)} líneas de contenido</div></div>
            <div class="row-s"><div class="k">Bibliografía</div><div class="v">${bibs.length ? bibs.map((b) => { const u = b.ubicacion || {}; const uTxt = u.modo === "bajo_contenedor" ? "debajo de " + (u.contenedor_tipo || "unidad") : u.modo === "final" ? "al final" : u.modo === "mixta" ? "en varios lugares" : "sin ubicación"; return `${esc(b.etiqueta || b.tipo)}: ${(b.lineas || []).length} lugar(es) · ${esc(uTxt)}`; }).join("<br>") : "No se marcó bibliografía"}</div></div>
            <div class="row-s"><div class="k">Material extra</div><div class="v">${(A.materialFiles || []).length} archivo(s) adicionales</div></div>
          </div>
          ${W.sendError ? `<div class="w-message error">${esc(W.sendError)}</div>` : ""}
          <p class="hint">Al enviar, tu archivo original queda en tu teléfono: no se sube ni se guarda en la aplicación.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn" data-a="back-to-materiales">← Material</button>
            <button type="button" class="w-btn primary" data-a="send" ${W.sending ? "disabled" : ""}>${W.sending ? "Enviando…" : "🚀 Enviar al sistema"}</button>
          </div>`;
        break;
      }

      case "enviado":
        html = `<h2>¡Listo! Recibido ✅</h2>
          <p>Recibimos tu programa. Ya está en camino para ser analizado.</p>
          <p class="hint">El documento original no se guardó en la app: sigue en tu teléfono, donde lo tenías.</p>
          <div class="wizard-actions">
            <button type="button" class="w-btn primary" data-a="nuevo">Procesar otro programa</button>
          </div>`;
        break;

      default:
        html = `<p class="hint">Estado desconocido. Tocá «Procesar otro programa».</p>
          <div class="wizard-actions"><button type="button" class="w-btn primary" data-a="nuevo">Reiniciar</button></div>`;
    }
    host.innerHTML = html;
    const msg = $("wizard-content .w-message");
    if (msg && msg.dataset && msg.dataset.temp) {
      // los mensajes temporales se manejan por setWizardMessage; nada extra
    }
  }

  function setWizardMessage(text, kind = "") {
    // Muestra un aviso breve en la tarjeta sin romper el paso actual.
    const host = $("wizard-content");
    if (!host) return;
    const old = host.querySelector(".w-message[data-floating='1']");
    if (old) old.remove();
    const div = document.createElement("div");
    div.className = "w-message " + kind;
    div.dataset.floating = "1";
    div.textContent = text;
    host.prepend(div);
  }

  function renderAll() {
    renderVisibility();
    renderDocToolbar();
    renderWizard();
    updateOverlay();
  }

  /* ------------------------------------------------------------------ */
  /* Acciones del wizard                                                */
  /* ------------------------------------------------------------------ */

  function advanceMeta() {
    W.metaEditing = false;
    W.metaIndex += 1;
    if (W.metaIndex >= META_FIELDS.length) {
      W.step = "estructura_tipos";
      A.ui.pageIndex = 0;
      renderAll();
      renderCurrentDocumentPage().then(updateOverlay);
    } else {
      renderAll();
    }
  }

  function advanceStructType() {
    W.structIndex += 1;
    A.temp.exampleId = null;
    A.temp.candidateIds = new Set();
    A.temp.parentTipo = null;
    if (W.structIndex >= W.structTypes.length) {
      if ((A.pistas.estructura.contenedores || []).length) {
        W.step = "contenido";
        A.temp.contentOffset = 1;
        A.temp.contentAnchorId = null;
        A.temp.contentStartId = null;
        A.temp.contentEndId = null;
        A.pistas.contenido.inicio_offset = 1;
        A.pistas.contenido.ejemplo_rango = null;
      } else {
        W.step = "biblio_tipos";
      }
    } else {
      W.step = "estructura_ejemplo";
    }
    renderAll();
  }

  function finishContentStep() {
    A.pistas.contenido.rangos = computeLayout().containers.map((c) => ({
      linea_id: c.linea_id,
      inicio_linea_id: c.inicio_linea_id,
      fin_linea_id: c.fin_linea_id,
      lineas: c.contenido_lineas,
    }));
    W.step = "biblio_tipos";
    renderAll();
  }

  function advanceBiblioType() {
    W.biblioIndex += 1;
    W.biblioLocChoice = "";
    A.temp.exampleId = null;
    A.temp.candidateIds = new Set();
    if (W.biblioIndex >= W.biblioTypes.length) {
      W.step = "materiales";
    } else {
      W.step = "biblio_ejemplo";
    }
    renderAll();
  }

  function handleWizardClick(e) {
    const target = e.target.closest("[data-a]");
    if (!target) return;
    const action = target.dataset.a;
    e.preventDefault();
    switch (action) {
      case "meta-confirm": {
        const field = META_FIELDS[Math.min(W.metaIndex, META_FIELDS.length - 1)];
        const det = A.detectedMeta[field.key] || "";
        let val = "";
        if (W.metaEditing) {
          const input = field.libre ? $("w-meta-otros") : $("w-meta-input");
          val = String(input && input.value || "").trim();
          if (!field.libre && !val) { toast("Escribí el dato o tocá «No aparece».", "error"); return; }
        } else {
          const saved = A.pistas.metadatos[field.key];
          val = String(saved && typeof saved.valor === "string" ? saved.valor : det).trim();
          if (!val) { toast("No hay un dato sugerido para confirmar. Tocá «Escribir dato» o «No aparece».", "error"); return; }
        }
        A.pistas.metadatos[field.key] = {
          valor: val,
          aparece: Boolean(val),
          confirmado: true,
          fuente: det && det === val ? "parser+usuario" : "usuario",
          pagina: 1,
        };
        if (field.libre && val) {
          // además de guardar el texto libre, dejamos una pista legible
          A.pistas.metadatos[field.key].etiqueta = "otros_visibles";
        }
        W.metaEditing = false;
        advanceMeta();
        break;
      }
      case "meta-edit": {
        W.metaEditing = true;
        renderWizard();
        setTimeout(() => {
          const el = $("w-meta-input") || $("w-meta-otros");
          if (el) { try { el.focus(); } catch (_) {} }
        }, 40);
        break;
      }
      case "meta-edit-cancel":
        W.metaEditing = false;
        renderWizard();
        break;
      case "meta-absent": {
        const field = META_FIELDS[Math.min(W.metaIndex, META_FIELDS.length - 1)];
        A.pistas.metadatos[field.key] = { valor: "", aparece: false, confirmado: true, fuente: "usuario", pagina: 1 };
        W.metaEditing = false;
        advanceMeta();
        break;
      }
      case "meta-skip-otros": {
        A.pistas.metadatos.otros_visibles = { valor: "", aparece: false, confirmado: true, fuente: "usuario", pagina: 1 };
        W.metaEditing = false;
        advanceMeta();
        break;
      }
      case "meta-back": {
        if (W.metaIndex > 0) { W.metaEditing = false; W.metaIndex -= 1; renderAll(); }
        break;
      }
      case "struct-types-continue": {
        const checked = [...document.querySelectorAll('input[name="w-struct-type"]:checked')].map((x) => x.value);
        const custom = String(($("w-struct-custom") || {}).value || "").trim();
        W.customStruct = custom;
        W.structTypes = uniq([...checked, custom].filter(Boolean));
        if (!W.structTypes.length) { toast("Marcá al menos un tipo, o tocá «No aparece / no sé».", "error"); return; }
        W.structIndex = 0;
        A.temp = defaultTemp();
        W.step = "estructura_ejemplo";
        renderAll();
        break;
      }
      case "struct-types-skip":
        W.structTypes = [];
        W.structIndex = 0;
        A.temp = defaultTemp();
        W.step = "biblio_tipos";
        renderAll();
        break;
      case "struct-back-types":
        W.step = "estructura_tipos";
        A.temp = defaultTemp();
        renderAll();
        break;
      case "struct-skip-type":
        advanceStructType();
        break;
      case "struct-repick":
        A.temp.exampleId = null;
        A.temp.candidateIds = new Set();
        A.temp.parentTipo = null;
        W.step = "estructura_ejemplo";
        renderAll();
        break;
      case "toggle-candidate": {
        const lineId = target.dataset.lineId;
        const line = A.lineById.get(lineId);
        toggleCandidate(lineId, false);
        if (line && line.pageIndex !== A.ui.pageIndex) setPage(line.pageIndex);
        break;
      }
      case "struct-confirm": {
        const tipo = W.structTypes[W.structIndex] || "";
        const lines = [...A.temp.candidateIds].map((id) => A.lineById.get(id)).filter(Boolean).sort((a, b) => a.order - b.order);
        if (!lines.length) { toast("Agregá al menos una línea o volvé a elegir el ejemplo.", "error"); return; }
        A.pistas.estructura.contenedores.push({
          tipo,
          etiqueta: tipo,
          ejemplo_linea_id: A.temp.exampleId,
          lineas: lines.map((l) => l.id),
          padre_tipo: A.temp.parentTipo || null,
        });
        advanceStructType();
        break;
      }
      case "struct-parent-set":
        W.parentChoice = target.dataset.parent || "nivel_principal";
        renderAll();
        break;
      case "struct-parent-confirm": {
        const tipo = W.structTypes[W.structIndex] || "";
        const parentTipo = W.parentChoice === "nivel_principal" ? null : W.parentChoice;
        const example = A.temp.exampleId ? A.lineById.get(A.temp.exampleId) : null;
        if (!example) { toast("Volvé a tocar un ejemplo en el documento.", "error"); return; }
        if (parentTipo && !inParentIntervals(example, parentTipo)) {
          toast(`Ese ejemplo no está dentro de ${parentTipo}. Tocá un ejemplo dentro de ${parentTipo}.`, "error", 3800);
          A.temp.exampleId = null;
          A.temp.candidateIds = new Set();
          A.temp.parentTipo = null;
          W.step = "estructura_ejemplo";
          renderAll();
          updateOverlay();
          return;
        }
        A.temp.parentTipo = parentTipo;
        const matches = findStructureCandidates(example, tipo, parentTipo);
        A.temp.candidateIds = new Set(matches.map((l) => l.id));
        W.step = "estructura_confirmar";
        renderAll();
        updateOverlay();
        break;
      }
      case "content-auto":
        A.temp.contentOffset = 1;
        A.temp.contentAnchorId = null;
        A.temp.contentStartId = null;
        A.temp.contentEndId = null;
        A.pistas.contenido.inicio_offset = 1;
        A.pistas.contenido.ejemplo_rango = null;
        finishContentStep();
        toast("Usando la propuesta automática de contenido.", "ok");
        break;
      case "content-reset":
        A.temp.contentOffset = 1;
        A.temp.contentStartId = null;
        A.temp.contentEndId = null;
        A.pistas.contenido.inicio_offset = 1;
        A.pistas.contenido.ejemplo_rango = null;
        renderWizard();
        updateOverlay();
        break;
      case "content-continue": {
        const first = firstContainerOccurrence();
        const start = A.temp.contentStartId ? A.lineById.get(A.temp.contentStartId) : null;
        const end = A.temp.contentEndId ? A.lineById.get(A.temp.contentEndId) : null;
        if (!first || !start || !end) { toast("Marcá primero la línea inicial y la última línea del contenido de ejemplo.", "error"); return; }
        A.temp.contentOffset = Math.max(1, start.order - first.line.order);
        A.pistas.contenido.inicio_offset = A.temp.contentOffset;
        A.pistas.contenido.ejemplo_rango = {
          contenedor_linea_id: first.line.id,
          inicio_linea_id: start.id,
          fin_linea_id: end.id,
        };
        finishContentStep();
        break;
      }
      case "biblio-back-types":
        W.step = "biblio_tipos";
        A.temp = defaultTemp();
        renderAll();
        break;
      case "biblio-types-continue": {
        const checked = [...document.querySelectorAll('input[name="w-biblio-type"]:checked')].map((x) => x.value);
        const custom = String(($("w-biblio-custom") || {}).value || "").trim();
        W.customBiblio = custom;
        W.biblioTypes = uniq([...checked, custom].filter(Boolean));
        if (!W.biblioTypes.length) { toast("Marcá al menos un tipo de bibliografía, o tocá «No aparece / saltar».", "error"); return; }
        W.biblioIndex = 0;
        A.temp = defaultTemp();
        W.step = "biblio_ejemplo";
        renderAll();
        break;
      }
      case "biblio-types-skip":
        W.biblioTypes = [];
        W.biblioIndex = 0;
        A.temp = defaultTemp();
        W.step = "materiales";
        renderAll();
        break;
      case "biblio-skip-type":
        advanceBiblioType();
        break;
      case "biblio-repick":
        A.temp.exampleId = null;
        A.temp.candidateIds = new Set();
        W.step = "biblio_ejemplo";
        renderAll();
        break;
      case "biblio-confirm": {
        const label = W.biblioTypes[W.biblioIndex] || "";
        const lines = [...A.temp.candidateIds].map((id) => A.lineById.get(id)).filter(Boolean).sort((a, b) => a.order - b.order);
        if (!lines.length) { toast("Agregá al menos un lugar o volvé a elegir el ejemplo.", "error"); return; }
        A.pistas.bibliografia.tipos.push({
          tipo: normKey(label),
          etiqueta: label,
          ejemplo_linea_id: A.temp.exampleId,
          lineas: lines.map((l) => l.id),
          ubicacion: null,
        });
        W.biblioLocChoice = "";
        W.step = "biblio_ubicacion";
        renderAll();
        break;
      }
      case "biblio-loc-set":
        W.biblioLocChoice = target.dataset.loc || "";
        renderAll();
        break;
      case "biblio-loc-confirm": {
        const label = W.biblioTypes[W.biblioIndex] || "";
        const choice = W.biblioLocChoice || "";
        if (!choice) { toast("Elegí dónde aparece la bibliografía.", "error"); return; }
        let ubicacion;
        if (choice.startsWith("bajo:")) ubicacion = { modo: "bajo_contenedor", contenedor_tipo: choice.slice(5) };
        else if (choice === "final") ubicacion = { modo: "final", contenedor_tipo: null };
        else if (choice === "mixta") ubicacion = { modo: "mixta", contenedor_tipo: null };
        else ubicacion = { modo: "no_se", contenedor_tipo: null };
        const entry = [...(A.pistas.bibliografia.tipos || [])].reverse().find((b) => b.tipo === normKey(label));
        if (entry) entry.ubicacion = ubicacion;
        advanceBiblioType();
        break;
      }
      case "materials-continue":
        W.step = "resumen";
        W.sendError = "";
        renderAll();
        break;
      case "back-to-materiales":
        W.step = "materiales";
        renderAll();
        break;
      case "send":
        enviarSistema();
        break;
      case "nuevo":
        W.receipt = null;
        resetWizard();
        A.temp = defaultTemp();
        collapseAvatar();
        renderAll();
        break;
      default:
        break;
    }
  }

  function handleWizardChange(e) {
    const target = e.target;
    if (!target) return;
    if (target.id === "material-input") {
      const files = [...(target.files || [])];
      target.value = "";
      if (files.length) procesarMateriales(files);
    }
  }

  async function procesarMateriales(files) {
    showProcessing("Preparando el material…");
    try {
      for (const file of files) {
        try {
          updateProcessing("Preparando el material…");
          const ext = (String(file.name).toLowerCase().split(".").pop() || "");
          let texto = "";
          let tipo = ext;
          if (ext === "txt" || ext === "md") {
            texto = await file.text();
          } else if (ext === "docx") {
            const mammoth = await loadMammoth();
            const buffer = await file.arrayBuffer();
            const raw = await mammoth.extractRawText({ arrayBuffer: buffer });
            texto = String(raw.value || "");
          } else if (ext === "pdf") {
            const lib = await loadPdfJs();
            const buffer = await file.arrayBuffer();
            const pdf = await lib.getDocument({ data: buffer, isEvalSupported: false }).promise;
            const partes = [];
            const maxPages = Math.min(pdf.numPages, 120);
            for (let n = 1; n <= maxPages; n += 1) {
              const page = await pdf.getPage(n);
              const tc = await page.getTextContent();
              const txt = (tc.items || []).map((it) => it.str || "").join(" ");
              if (txt.trim()) partes.push(txt.replace(/\s+/g, " ").trim());
              await yieldUI();
            }
            try { await pdf.destroy(); } catch (_) {}
            texto = partes.join("\n\n");
          } else {
            throw new Error("formato no soportado para material");
          }
          texto = String(texto || "").trim();
          if (!texto) throw new Error("no se extrajo texto");
          A.materialFiles.push({
            nombre: file.name,
            tipo,
            palabras: wordCount(texto),
            texto: texto.slice(0, 400000),
          });
        } catch (err) {
          toast(`No se pudo procesar ${file.name}: ${err && err.message ? err.message : err}`, "error", 4000);
        }
      }
      renderWizard();
    } finally {
      hideProcessing();
    }
  }

  /* ------------------------------------------------------------------ */
  /* Envío a la bandeja en la nube (sólo texto plano)                    */
  /* ------------------------------------------------------------------ */

  function buildPayload() {
    const layout = computeLayout();
    const pistas = JSON.parse(JSON.stringify(A.pistas));
    pistas.estructura = pistas.estructura || { contenedores: [] };
    pistas.bibliografia = pistas.bibliografia || { tipos: [] };
    pistas.contenido = pistas.contenido || { inicio_offset: 1, rangos: [] };
    pistas.contenido.rangos = layout.containers.map((c) => ({
      linea_id: c.linea_id, tipo: c.tipo, inicio_linea_id: c.inicio_linea_id,
      fin_linea_id: c.fin_linea_id, lineas: c.contenido_lineas,
    }));
    const borrador = {
      metadatos: Object.fromEntries(Object.entries(A.pistas.metadatos || {}).map(([k, v]) => [k, v && v.aparece ? (v.valor || "") : ""])),
      contenedores: layout.containers,
      bibliografias: layout.bibliografias,
      total_lineas: layout.total_lineas,
      ocr_paginas: layout.ocr_paginas,
    };
    const paginas = A.pages.map((p) => ({
      numero: p.n,
      ancho: round(p.width, 1),
      alto: round(p.height, 1),
      ocr: Boolean(p.ocr),
      texto: p.texto,
      lineas: (p.lines || []).map((l) => ({
        id: l.id,
        orden: l.order,
        pagina: p.n,
        texto: l.texto,
        x: round(l.x, 1),
        y: round(l.y, 1),
        w: round(l.w, 1),
        h: round(l.h, 1),
        font_size: round(l.font_size || 0, 1),
        upper: Boolean(l.upper),
      })),
    }));
    const programa = {
      nombre_archivo: A.fileName,
      tipo_archivo: A.fileKind,
      total_paginas: A.pages.length,
      texto_plano: A.pages.map((p) => p.texto).join("\n\n"),
      paginas,
      pistas,
      borrador,
    };
    const materiales = (A.materialFiles || []).map((m) => ({
      nombre: m.nombre, tipo: m.tipo, palabras: m.palabras, texto: m.texto,
    }));
    return {
      version: 1,
      generado_por: "pwa_local_asistente",
      sin_originales: true,
      meta: {
        creado: new Date().toISOString(),
        ocr_paginas: A.pages.filter((p) => p.ocr).map((p) => p.n),
        palabras_programa: wordCount(programa.texto_plano),
        origen_local: true,
      },
      programa,
      materiales,
    };
  }

  async function enviarSistema() {
    if (W.sending) return;
    if (!A.pages.length) { toast("No hay documento para enviar.", "error"); return; }
    W.sending = true;
    W.sendError = "";
    renderWizard();
    showProcessing("Enviando tu programa…");
    try {
      const payload = buildPayload();
      const resp = await fetch("/api/ingesta", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify(payload),
      });
      let data = null;
      const raw = await resp.text();
      try { data = raw ? JSON.parse(raw) : {}; } catch (_) { data = { error: raw.slice(0, 300) }; }
      if (!resp.ok || !data || !data.ok) {
        throw new Error((data && data.error) || `HTTP ${resp.status}`);
      }
      const receipt = {
        id: data.id,
        creado: data.creado,
        mensaje: data.mensaje,
        bytes: data.bytes,
        resumen: data.resumen || payload.meta,
      };
      limpiarDocumentoLocal();
      resetWizard();
      W.receipt = receipt;
      W.step = "enviado";
      renderAll();
      collapseAvatar();
      toast("Enviado. Tu documento original sigue en tu teléfono.", "ok", 4200);
    } catch (err) {
      const detail = String(err && err.message ? err.message : err);
      W.sendError = detail === "sin_conexion"
        ? "No hay conexión. Tu documento sigue en esta sesión: probá de nuevo cuando vuelva la señal."
        : "No se pudo enviar: " + detail;
      W.sending = false;
      renderWizard();
      toast(W.sendError, "error", 5000);
    } finally {
      hideProcessing();
    }
  }

  /* ------------------------------------------------------------------ */
  /* Limpieza local (al enviar o reiniciar)                              */
  /* ------------------------------------------------------------------ */

  function limpiarDocumentoLocal() {
    try { if (A.pdfDoc && typeof A.pdfDoc.destroy === "function") A.pdfDoc.destroy(); } catch (_) {}
    for (const url of A.ui.objectUrls || []) {
      try { URL.revokeObjectURL(url); } catch (_) {}
    }
    const host = $("doc-page-host");
    if (host) host.innerHTML = "";
    const canvas = $("doc-canvas");
    if (canvas) { try { canvas.width = 1; canvas.height = 1; } catch (_) {} }
    A.fileRef = null;
    A.pdfDoc = null;
    A.pages = [];
    A.linesFlat = [];
    A.lineById = new Map();
    A.materialFiles = [];
    A.detectedMeta = {};
    A.pistas = defaultPistas();
    A.temp = defaultTemp();
    A.ui.pageIndex = 0;
    A.ui.mode = null;
    A.ui.currentCanvas = null;
    A.ui.objectUrls = [];
    A.ui.renderToken += 1;
    A.ui.documentRendered = false;
    A.fileName = "";
    A.fileKind = "";
    A.originalSize = 0;
  }

  /* ------------------------------------------------------------------ */
  /* Avatar (DiceBear API gratuita) y arrastre de la tarjeta             */
  /* ------------------------------------------------------------------ */

  function syncVisualViewport() {
    const vv = window.visualViewport;
    const top = vv ? vv.offsetTop : 0;
    const height = vv ? vv.height : window.innerHeight;
    const root = document.documentElement.style;
    root.setProperty("--vv-top", `${Math.round(top)}px`);
    root.setProperty("--vv-height", `${Math.round(height)}px`);
  }

  function setAvatarToggleState(collapsed) {
    const toggle = $("avatar-toggle");
    if (!toggle) return;
    toggle.textContent = collapsed ? "▢" : "—";
    toggle.setAttribute("aria-label", collapsed ? "Expandir asistente" : "Minimizar asistente");
  }

  function expandAvatar(launch = true) {
    const card = $("avatar-card");
    if (!card) return;
    const wasCollapsed = card.classList.contains("collapsed");
    card.classList.remove("collapsed", "detached");
    card.style.left = "";
    card.style.top = "";
    card.style.right = "";
    card.style.bottom = "";
    if (state.avatarSize) {
      card.style.width = state.avatarSize.w + "px";
      card.style.height = state.avatarSize.h + "px";
      card.classList.add("resized");
    }
    setAvatarToggleState(false);
    if (launch && wasCollapsed) {
      card.classList.remove("launching");
      void card.offsetWidth;
      card.classList.add("launching");
      setTimeout(() => card.classList.remove("launching"), 420);
    }
  }

  function collapseAvatar() {
    const card = $("avatar-card");
    if (!card) return;
    if (!card.classList.contains("collapsed") && card.classList.contains("resized")) {
      state.avatarSize = { w: card.offsetWidth, h: card.offsetHeight };
    }
    card.classList.add("collapsed");
    card.classList.remove("detached", "launching", "dragging", "resizing", "resized");
    card.style.left = "";
    card.style.top = "";
    card.style.right = "";
    card.style.bottom = "";
    card.style.width = "";
    card.style.height = "";
    setAvatarToggleState(true);
  }

  function initAvatar() {
    let seed = "";
    try { seed = localStorage.getItem("fenix_asistente_avatar_seed") || ""; } catch (_) {}
    if (!seed) {
      seed = "Fenix-" + Math.random().toString(36).slice(2, 10);
      try { localStorage.setItem("fenix_asistente_avatar_seed", seed); } catch (_) {}
    }
    const img = $("avatar-img");
    if (img) {
      img.src = "https://api.dicebear.com/9.x/notionists/svg?seed=" + encodeURIComponent(seed) + "&backgroundColor=f6f4ef";
      img.onerror = () => { img.style.display = "none"; };
    }
    const card = $("avatar-card");
    const handle = $("avatar-drag-handle");
    if (!card || !handle) return;
    card.classList.add("collapsed");
    setAvatarToggleState(true);
    let drag = null;
    handle.addEventListener("pointerdown", (e) => {
      if (card.classList.contains("collapsed")) return;
      if (e.target.closest("button")) return;
      const rect = card.getBoundingClientRect();
      drag = { x: e.clientX, y: e.clientY, rect };
      try { handle.setPointerCapture(e.pointerId); } catch (_) {}
      card.classList.add("dragging");
    });
    handle.addEventListener("pointermove", (e) => {
      if (!drag) return;
      if (!card.classList.contains("detached")) card.classList.add("detached");
      const w = card.offsetWidth;
      const h = card.offsetHeight;
      const vv = window.visualViewport;
      const visTop = vv ? vv.offsetTop : 0;
      const visBottom = vv ? vv.offsetTop + vv.height : window.innerHeight;
      const maxLeft = Math.max(0, window.innerWidth - w);
      const maxTop = Math.max(visTop, visBottom - h);
      const left = Math.min(maxLeft, Math.max(0, drag.rect.left + e.clientX - drag.x));
      const top = Math.min(maxTop, Math.max(visTop, drag.rect.top + e.clientY - drag.y));
      card.style.left = left + "px";
      card.style.top = top + "px";
      card.style.right = "auto";
      card.style.bottom = "auto";
    });
    const endDrag = (e) => {
      if (!drag) return;
      drag = null;
      card.classList.remove("dragging");
      try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
    };
    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);
    const toggle = $("avatar-toggle");
    if (toggle) {
      toggle.addEventListener("click", (e) => {
        e.stopPropagation();
        if (card.classList.contains("collapsed")) expandAvatar(true);
        else collapseAvatar();
      });
    }
    card.addEventListener("click", (e) => {
      if (!card.classList.contains("collapsed")) return;
      e.preventDefault();
      expandAvatar(true);
    });
    const resize = $("avatar-resize");
    if (resize) {
      let resizing = null;
      resize.addEventListener("pointerdown", (e) => {
        if (card.classList.contains("collapsed")) return;
        e.preventDefault();
        e.stopPropagation();
        const rect = card.getBoundingClientRect();
        resizing = {
          x: e.clientX, y: e.clientY,
          w: rect.width, h: rect.height,
          right: rect.right, bottom: rect.bottom,
        };
        card.classList.add("resizing");
        try { resize.setPointerCapture(e.pointerId); } catch (_) {}
      });
      resize.addEventListener("pointermove", (e) => {
        if (!resizing) return;
        e.preventDefault();
        const vv = window.visualViewport;
        const visTop = vv ? vv.offsetTop : 0;
        const dx = e.clientX - resizing.x;
        const dy = e.clientY - resizing.y;
        const minW = 250;
        const minH = 190;
        const maxW = Math.max(minW, Math.min(window.innerWidth - 8, resizing.right) - 8);
        const maxH = Math.max(minH, resizing.bottom - visTop - 8);
        const w = Math.min(maxW, Math.max(minW, resizing.w - dx));
        const h = Math.min(maxH, Math.max(minH, resizing.h - dy));
        card.classList.add("detached", "resized");
        card.style.width = w + "px";
        card.style.height = h + "px";
        card.style.left = (resizing.right - w) + "px";
        card.style.top = (resizing.bottom - h) + "px";
        card.style.right = "auto";
        card.style.bottom = "auto";
      });
      const endResize = (e) => {
        if (!resizing) return;
        resizing = null;
        card.classList.remove("resizing");
        state.avatarSize = { w: card.offsetWidth, h: card.offsetHeight };
        try { resize.releasePointerCapture(e.pointerId); } catch (_) {}
      };
      resize.addEventListener("pointerup", endResize);
      resize.addEventListener("pointercancel", endResize);
    }
  }

  /* ------------------------------------------------------------------ */
  /* Init y listeners                                                    */
  /* ------------------------------------------------------------------ */

  function init() {
    syncVisualViewport();
    window.addEventListener("resize", syncVisualViewport);
    window.addEventListener("orientationchange", () => setTimeout(syncVisualViewport, 250));
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", syncVisualViewport);
      window.visualViewport.addEventListener("scroll", syncVisualViewport);
    }
    initAvatar();
    $("file-input").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (file) {
        W.receipt = null;
        A.temp = defaultTemp();
        handleFileInput(file);
      }
    });
    $("doc-prev").addEventListener("click", () => setPage(A.ui.pageIndex - 1));
    $("doc-next").addEventListener("click", () => setPage(A.ui.pageIndex + 1));
    $("doc-page-host").addEventListener("click", (e) => {
      const el = e.target.closest("[data-line-id]");
      if (!el) return;
      const line = A.lineById.get(el.dataset.lineId);
      if (line) onDocLineClick(line);
    });
    $("wizard-content").addEventListener("click", handleWizardClick);
    $("wizard-content").addEventListener("change", handleWizardChange);
    if ("serviceWorker" in navigator) {
      window.addEventListener("load", () => {
        navigator.serviceWorker.register("/sw.js").catch(() => {});
      });
    }
    renderAll();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
