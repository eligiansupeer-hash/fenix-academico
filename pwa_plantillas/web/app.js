/* Fénix Académico · PWA móvil de revisión de plantillas (local-first) */
(() => {
  "use strict";

  const METADATA_FIELDS = [
    ["tipo_documento", "Tipo de documento"],
    ["institucion", "Institución"],
    ["facultad", "Facultad"],
    ["carrera", "Carrera"],
    ["catedra", "Cátedra"],
    ["anio", "Año"],
    ["anio_cursada", "Año de cursada"],
    ["vigencia", "Vigencia"],
    ["regimen", "Régimen"],
    ["carga_horaria", "Carga horaria"],
    ["equipo", "Equipo"],
  ];
  const CONTENT_CATS = [
    "unidad", "bolilla", "eje", "núcleo", "bloque temático", "bloque",
    "capítulo", "guía", "punto", "subpunto", "contenido", "otro",
  ];
  const CITA_CATS = ["obligatoria", "complementaria", "especifica", "ampliatoria", "especial", "general"];
  const STRUCT_LEVELS = [
    "TÍTULO", "TÍTULO PRINCIPAL", "SUBTÍTULO", "BLOQUE DE TEXTO NARRATIVO",
    "SECCIÓN", "SUBSECCIÓN", "APARTADO", "SUBAPARTADO", "EPÍGRAFE", "SUBEPÍGRAFE",
    "INCISO", "SUBINCISO", "PÁRRAFO", "SUBPÁRRAFO", "ENCABEZADO", "PIE DE PÁGINA",
  ];
  const CARD_TYPES = [
    ["unidad", "U · unidad", "unidad", "SUBSECCIÓN"],
    ["punto", "P · punto", "punto", "BLOQUE DE TEXTO NARRATIVO"],
    ["subpunto", "Sp · subpunto", "subpunto", "BLOQUE DE TEXTO NARRATIVO"],
    ["cita", "B · cita", "general", ""],
    ["nodo", "N · nodo libre", "nodo", ""],
    ["estructura", "E · estructura", "", "SECCIÓN"],
  ];
  const TYPE_LABELS = {
    unidad: "U", punto: "P", subpunto: "Sp", cita: "B", nodo: "N", estructura: "E",
  };
  const TYPE_NAMES = {
    unidad: "unidad", punto: "punto", subpunto: "subpunto", cita: "cita", nodo: "nodo", estructura: "estructura",
  };
  const STATE_LABELS = {
    ia_pendiente: "IA · PENDIENTE DE REVISIÓN",
    faltan_datos: "FALTAN DATOS · SIN VALIDAR",
    validado_humano: "VALIDADO POR HUMANO",
    sin_plantilla: "SIN PLANTILLA",
  };

  const S = {
    token: localStorage.getItem("fenix_mobile_token") || "",
    device: readJsonLocal("fenix_mobile_device", null),
    programs: readJsonLocal("fenix_mobile_programs", []),
    programsLoaded: false,
    tabPrograms: "unassigned",
    slug: null,
    record: null,
    truth: null,
    baseVersion: null,
    pending: false,
    section: "documento",
    expanded: new Set(),
    notesFilter: "all",
    notesCardFilter: null,
    modalParentIdent: null,
    perteneceCardIdent: null,
    online: navigator.onLine !== false,
    syncing: false,
    conflict: null,
    savingLocalTimer: null,
    syncTimer: null,
    pageUrls: new Map(),
    pageWaiters: new Map(),
    pageLoading: new Set(),
    modal: null,
    modalPage: null,
    modalCardIdent: null,
    viewer: null,
    toastTimer: null,
    booting: true,
  };

  function readJsonLocal(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }
  function writeJsonLocal(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) {}
  }
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }
  function nowIso() { return new Date().toISOString(); }
  function $(sel) { return document.querySelector(sel); }
  function uid(prefix) { return prefix + Math.random().toString(36).slice(2, 9); }
  function uniq(values) { return [...new Set(values.filter((v) => v !== null && v !== undefined && String(v) !== ""))]; }
  function textoCorto(value, max = 220) {
    const s = String(value ?? "").replace(/\s+/g, " ").trim();
    return s.length > max ? s.slice(0, max - 1) + "…" : s;
  }
  function valorVisible(value) {
    if (value === null || value === undefined) return "—";
    const s = String(value);
    return s.trim() ? s : "—";
  }
  function datalistHtml(id, values) {
    return `<datalist id="${esc(id)}">${uniq(values).map((v) => `<option value="${esc(v)}"></option>`).join("")}</datalist>`;
  }
  function allCardCategories() {
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    return uniq([
      ...CONTENT_CATS,
      ...STRUCT_LEVELS,
      ...cards.flatMap((c) => [c && c.categoria, c && c.categoria_estructura]),
      ...((S.truth && S.truth.orden_corpus) || []).flatMap((o) => [o && o.categoria_contenido, o && o.categoria_estructura]),
    ].map((v) => String(v || "").trim()));
  }
  function antiSuggestions(card) {
    return uniq([
      "no contiene material útil", "otro", "cita", "tabla", "tabla_cronograma",
      "cronograma", "portada_metadatos", "portada", "encabezado repetido",
      "encabezado_repetido", "pie_repetido", "pie de página repetido",
      "figura_imagen", "firma", "encabezado_tabla", "leyenda_tabla",
      ...CONTENT_CATS,
      card && card.categoria,
      card && card.anti_tipo,
      ...((S.truth && S.truth.tarjetas_ui) || []).map((c) => c && c.anti_tipo),
    ]);
  }
  function nodeIdForCard(card) {
    return String(card.id || ("t" + card.ident));
  }
  function nodeLabelForCard(card) {
    return `[${TYPE_LABELS[card.tipo] || card.tipo || "?"}] ${nodeIdForCard(card)} · ${textoCorto(card.texto, 70)}`;
  }
  function refsForCard(card) {
    if (!card || !Array.isArray(card.pertenece_a)) return [];
    return card.pertenece_a.map((v) => String(v)).filter(Boolean);
  }
  function refsSummary(card) {
    const refs = refsForCard(card);
    if (!refs.length) return "sin nodo (bibliografía general)";
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    return refs.map((ref) => {
      const node = cards.find((c) => c && c.tipo !== "cita" && nodeIdForCard(c) === ref);
      return node ? `[${TYPE_LABELS[node.tipo] || node.tipo}] ${textoCorto(node.texto, 38)} (${ref})` : ref;
    }).join(" · ");
  }
  function syncViewportInsets() {
    // En Chrome Android la barra inferior del navegador puede superponerse al
    // layout viewport. Anclamos la nav al borde visible real con
    // visualViewport (top + height) y calculamos el inset inferior del layout
    // con una sonda de 100vh para el padding del contenido y los avisos.
    const vv = window.visualViewport;
    const top = vv ? vv.offsetTop : 0;
    const height = vv ? vv.height : window.innerHeight;
    const root = document.documentElement;
    root.style.setProperty("--vv-top", `${Math.round(top)}px`);
    root.style.setProperty("--vv-height", `${Math.round(height)}px`);
    let bottom = 0;
    if (vv) {
      let probe = document.getElementById("fenix-vh-probe");
      if (!probe) {
        probe = document.createElement("div");
        probe.id = "fenix-vh-probe";
        probe.style.cssText = "position:fixed;left:-9999px;top:0;width:1px;height:100vh;visibility:hidden;pointer-events:none;";
        document.body.appendChild(probe);
      }
      const layoutH = probe.getBoundingClientRect().height;
      const visibleBottom = vv.offsetTop + vv.height;
      bottom = Math.max(0, Math.min(180, Math.round(layoutH - visibleBottom)));
    }
    root.style.setProperty("--browser-bottom", `${bottom}px`);
  }

  /* ---------------- IndexedDB cache ---------------- */
  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("fenix-plantillas-mobile", 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("programs")) db.createObjectStore("programs", { keyPath: "slug" });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  async function idbGet(slug) {
    try {
      const db = await openDb();
      return await new Promise((resolve) => {
        const tx = db.transaction("programs", "readonly");
        const req = tx.objectStore("programs").get(slug);
        req.onsuccess = () => resolve(req.result || null);
        req.onerror = () => resolve(null);
      });
    } catch (_) { return null; }
  }
  async function idbPut(entry) {
    try {
      const db = await openDb();
      return await new Promise((resolve) => {
        const tx = db.transaction("programs", "readwrite");
        tx.objectStore("programs").put(entry);
        tx.oncomplete = () => resolve(true);
        tx.onerror = () => resolve(false);
      });
    } catch (_) { return false; }
  }
  async function cacheCurrent() {
    if (!S.slug || !S.truth) return;
    await idbPut({
      slug: S.slug,
      truth: S.truth,
      record: S.record,
      baseVersion: S.baseVersion,
      pending: !!S.pending,
      updatedAt: Date.now(),
    });
  }
  async function persistLocalNow() {
    if (S.savingLocalTimer) { clearTimeout(S.savingLocalTimer); S.savingLocalTimer = null; }
    await cacheCurrent();
  }
  function scheduleLocalSave() {
    if (S.savingLocalTimer) clearTimeout(S.savingLocalTimer);
    S.savingLocalTimer = setTimeout(() => {
      S.savingLocalTimer = null;
      cacheCurrent();
    }, 150);
  }

  /* ---------------- API ---------------- */
  async function apiFetch(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (S.token) headers.Authorization = "Bearer " + S.token;
    if (options.body && typeof options.body === "string" && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    let resp;
    try {
      resp = await fetch(path, { ...options, headers });
    } catch (err) {
      S.online = false;
      const e = new Error("sin_conexion");
      e.status = 0;
      e.cause = err;
      throw e;
    }
    let data = null;
    const text = await resp.text();
    if (text) { try { data = JSON.parse(text); } catch (_) { data = { raw: text }; } }
    if (!resp.ok) {
      const e = new Error((data && data.error) || ("http_" + resp.status));
      e.status = resp.status;
      e.data = data || {};
      throw e;
    }
    return data || {};
  }
  function apiJson(path, options = {}) {
    return apiFetch(path, options);
  }

  /* ---------------- local state helpers ---------------- */
  function computeState(val) {
    val = val || {};
    const firmado = !!val.validado_por_humano && !val.requiere_revalidacion;
    if (firmado) return { estado: "validado_humano", etiqueta: "VALIDADO POR HUMANO", validado: true };
    if (val.origen === "ia") {
      return {
        estado: "ia_pendiente",
        etiqueta: (val.requiere_revalidacion || val.validado_por_humano)
          ? "IA · CAMBIÓ TRAS VALIDAR · REVISAR"
          : "IA · PENDIENTE DE REVISIÓN",
        validado: false,
      };
    }
    return {
      estado: "faltan_datos",
      etiqueta: (val.requiere_revalidacion || val.validado_por_humano)
        ? "CAMBIÓ TRAS VALIDAR · REVALIDAR"
        : "FALTAN DATOS · SIN VALIDAR",
      validado: false,
    };
  }

  function statsFromTruth(truth) {
    const tarjetas = Array.isArray(truth.tarjetas_ui) ? truth.tarjetas_ui : [];
    const notas = Array.isArray(truth.notas) ? truth.notas : [];
    const meta = truth.metadatos && typeof truth.metadatos === "object" ? truth.metadatos : {};
    const state = computeState(truth.validacion || {});
    const val = truth.validacion || {};
    return {
      titulo: String(meta.catedra || truth.documento || S.slug || "").trim(),
      catedra: String(meta.catedra || "").trim(),
      institucion: String(meta.institucion || "").trim(),
      anio: String(meta.anio || "").trim(),
      tipo_documento: String(meta.tipo_documento || "").trim(),
      documento: String(truth.documento || "").trim(),
      estado: state.estado,
      etiqueta: state.etiqueta,
      origen: String(val.origen || "legado"),
      validado: state.validado,
      validado_por: val.validado_por || null,
      validado_fecha: val.fecha_validacion || null,
      tarjetas_total: tarjetas.length,
      revisadas: tarjetas.filter((t) => t && t.revisada === true).length,
      notas_total: notas.length,
      notas_respondidas: notas.filter((n) => n && String(n.respuesta_humana || "").trim()).length,
    };
  }

  function updateLocalRecord() {
    if (!S.truth || !S.record) return;
    const stats = statsFromTruth(S.truth);
    S.record = { ...S.record, ...stats, actualizado: nowIso() };
    const idx = S.programs.findIndex((p) => p.slug === S.slug);
    if (idx >= 0) {
      S.programs[idx] = { ...S.programs[idx], ...S.record,
        asignado_a_mi: !!S.record.asignado_a && S.record.asignado_a === (S.device && S.device.slot),
        disponible: !S.record.asignado_a,
      };
    }
    writeJsonLocal("fenix_mobile_programs", S.programs);
  }

  function updateSyncUi() {
    let text = "Guardado";
    let cls = "";
    if (S.conflict) { text = "Conflicto"; cls = "conflict"; }
    else if (S.syncing) { text = "Sincronizando…"; cls = "saving"; }
    else if (S.pending) { text = S.online ? "Guardando local" : "Guardado local"; cls = S.online ? "saving" : "offline"; }
    else if (!S.online) { text = "Sin conexión"; cls = "offline"; }
    const el = document.getElementById("sync-status");
    if (el) { el.textContent = text; el.className = "sync-pill " + cls; }
    const dev = document.getElementById("device-chip");
    if (dev && S.device) dev.textContent = "📱 " + (S.device.label || S.device.slot);
    const pill = document.getElementById("active-status-pill");
    if (pill && S.record) {
      pill.textContent = S.record.etiqueta || STATE_LABELS[S.record.estado] || S.record.estado || "";
      pill.className = "chip status-pill status-" + (S.record.estado || "faltan_datos");
    }
  }

  function updateAssignmentBanner() {
    const el = document.getElementById("assignment-banner");
    if (!el || !S.record) return;
    if (S.record.asignado_a) {
      el.className = "banner info";
      el.innerHTML = S.record.asignado_a === (S.device && S.device.slot)
        ? `🔒 <span class="bold">Asignado a este móvil:</span> ${esc(S.record.asignado_label || S.device.label)}. Solo este móvil puede auditarlo hasta completar la validación humana.`
        : `🔒 Asignado a ${esc(S.record.asignado_label || S.record.asignado_a)}.`;
    } else {
      el.className = "banner warn";
      const aviso = S.truth && S.truth.validacion && S.truth.validacion.validado_por_humano && !S.truth.validacion.requiere_revalidacion
        ? "Esta plantilla está validada y liberada. Si editás contenido, se invalida la firma y el programa queda asignado a este móvil hasta revalidarlo."
        : `Tu primer cambio (editar, marcar revisada o responder una nota) asigna este programa a <span class="bold">${esc((S.device && S.device.label) || "este móvil")}</span> hasta completar la validación humana.`;
      el.innerHTML = `◻️ <span class="bold">Sin asignar.</span> ${aviso}`;
    }
  }

  function updateValidationBanner() {
    const el = document.getElementById("validation-banner");
    if (!el || !S.truth) return;
    const val = S.truth.validacion || {};
    if (val.validado_por_humano && !val.requiere_revalidacion) {
      el.className = "banner green";
      el.innerHTML = `✓ Validada por humano${val.validado_por ? ` · ${esc(val.validado_por)}` : ""}. Si editás contenido, volverá a pedir revalidación.`;
    } else if (val.requiere_revalidacion) {
      el.className = "banner warn";
      el.textContent = "Esta plantilla cambió después de validar: requiere revalidación.";
    } else {
      el.className = "banner hidden";
      el.innerHTML = "";
    }
  }

  function showToast(message, type = "", ms = 2800) {
    const old = document.getElementById("toast");
    if (old) old.remove();
    if (S.toastTimer) clearTimeout(S.toastTimer);
    const div = document.createElement("div");
    div.id = "toast";
    div.className = "toast " + type;
    div.textContent = message;
    document.body.appendChild(div);
    S.toastTimer = setTimeout(() => { div.remove(); S.toastTimer = null; }, ms);
  }

  /* ---------------- save & sync ---------------- */
  function markTruthEdited(invalidateContent = true) {
    if (!S.truth) return;
    if (invalidateContent && S.truth.validacion && S.truth.validacion.validado_por_humano) {
      S.truth.validacion = {
        ...S.truth.validacion,
        validado_por_humano: false,
        fecha_validacion: null,
        firma: null,
        validado_por: null,
        requiere_revalidacion: true,
      };
    }
    updateLocalRecord();
    S.pending = true;
    updateSyncUi();
    if (document.getElementById("validation-banner")) updateValidationBanner();
    scheduleLocalSave();
    scheduleSync();
  }

  function scheduleSync(delay = 1200) {
    if (S.syncTimer) clearTimeout(S.syncTimer);
    if (!S.slug || !S.truth || !S.pending) return;
    if (!S.online) { updateSyncUi(); return; }
    S.syncTimer = setTimeout(() => {
      S.syncTimer = null;
      syncActive();
    }, delay);
  }

  async function syncActive() {
    if (!S.slug || !S.truth || !S.pending || S.syncing) return;
    if (!S.online) {
      S.pending = true;
      updateSyncUi();
      return;
    }
    S.syncing = true;
    S.conflict = null;
    updateSyncUi();
    try {
      const resp = await apiJson(`/api/programs/${encodeURIComponent(S.slug)}`, {
        method: "PUT",
        body: JSON.stringify({ truth: S.truth, base_version: S.baseVersion }),
      });
      S.record = resp.record;
      S.truth = resp.truth || S.truth;
      S.baseVersion = resp.record.version;
      S.pending = false;
      const idx = S.programs.findIndex((p) => p.slug === S.slug);
      if (idx >= 0) {
        S.programs[idx] = { ...S.programs[idx], ...S.record,
          asignado_a_mi: !!S.record.asignado_a && S.record.asignado_a === (S.device && S.device.slot),
          disponible: !S.record.asignado_a,
        };
        writeJsonLocal("fenix_mobile_programs", S.programs);
      }
      await cacheCurrent();
      if (resp.asignado_nuevo) {
        showToast(`Programa asignado a ${S.device ? S.device.label : "este móvil"}.`);
        updateAssignmentBanner();
      }
      updateSyncUi();
    } catch (e) {
      if (e.status === 409) {
        S.conflict = { record: e.data.record || {} };
        S.pending = true;
        updateSyncUi();
        render();
        showToast("El programa cambió en la nube. Elegí cómo resolver el conflicto.", "error", 4200);
      } else if (e.status === 403) {
        showToast("Programa asignado a otro móvil.", "error");
        S.conflict = null;
      } else if (e.status === 401) {
        logoutDevice();
      } else {
        S.pending = true;
        updateSyncUi();
        if (e.status !== 0) showToast("No se pudo guardar en la nube; quedó local.", "error");
      }
    } finally {
      S.syncing = false;
      updateSyncUi();
    }
  }

  function logoutDevice() {
    S.token = "";
    S.device = null;
    localStorage.removeItem("fenix_mobile_token");
    localStorage.removeItem("fenix_mobile_device");
    S.slug = null; S.truth = null; S.record = null; S.programs = [];
    render();
  }

  /* ---------------- images ---------------- */
  function hydrateImages() {
    const imgs = [...document.querySelectorAll("img.page-img[data-slug][data-page]")];
    if (!imgs.length) return;
    const load = (img) => loadPageImage(img.dataset.slug, Number(img.dataset.page), img);
    if ("IntersectionObserver" in window) {
      const obs = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            obs.unobserve(entry.target);
            load(entry.target);
          }
        }
      }, { rootMargin: "700px 0px" });
      imgs.forEach((img) => obs.observe(img));
    } else {
      imgs.forEach(load);
    }
  }

  function prefetchProgramPages(slug, pagesCount) {
    if (!S.online || !pagesCount || pagesCount > 200) return;
    (async () => {
      for (let page = 1; page <= pagesCount; page += 1) {
        if (S.slug !== slug) return;
        const key = `${slug}:${page}`;
        if (S.pageUrls.has(key)) continue;
        try {
          const url = new URL(`/api/programs/${encodeURIComponent(slug)}/pages/${page}`, location.href).href;
          const cache = await caches.open("fenix-pages-v1");
          const hit = await cache.match(url);
          if (hit) continue;
          const resp = await fetch(url, { headers: { Authorization: "Bearer " + S.token } });
          if (!resp.ok) return;
          await cache.put(url, resp.clone());
        } catch (_) {
          return;
        }
      }
    })();
  }

  async function loadPageImage(slug, page, img) {
    const key = `${slug}:${page}`;
    if (S.pageUrls.has(key)) {
      img.src = S.pageUrls.get(key);
      img.classList.remove("loading");
      return;
    }
    const waiters = S.pageWaiters.get(key) || [];
    waiters.push(img);
    S.pageWaiters.set(key, waiters);
    if (S.pageLoading.has(key)) return;
    S.pageLoading.add(key);
    try {
      const url = new URL(`/api/programs/${encodeURIComponent(slug)}/pages/${page}`, location.href).href;
      const cache = await caches.open("fenix-pages-v1");
      let resp = await cache.match(url);
      if (!resp && S.online) {
        resp = await fetch(url, { headers: { Authorization: "Bearer " + S.token } });
        if (!resp.ok) throw new Error("img_http_" + resp.status);
        await cache.put(url, resp.clone());
      }
      if (!resp) throw new Error("sin_cache");
      const blob = await resp.blob();
      const objUrl = URL.createObjectURL(blob);
      S.pageUrls.set(key, objUrl);
      for (const im of S.pageWaiters.get(key) || []) {
        im.src = objUrl;
        im.classList.remove("loading");
      }
    } catch (_) {
      for (const im of S.pageWaiters.get(key) || []) {
        im.classList.remove("loading");
        im.alt = "Imagen no disponible sin conexión";
      }
    } finally {
      S.pageWaiters.delete(key);
      S.pageLoading.delete(key);
    }
  }

  /* ---------------- render shell ---------------- */
  function render() {
    const app = document.getElementById("app");
    if (!S.token) {
      app.innerHTML = renderAuth();
      return;
    }
    if (!S.slug) {
      app.innerHTML = renderProgramsShell();
      updateSyncUi();
      return;
    }
    app.innerHTML = renderActiveShell();
    updateSyncUi();
    if (S.section === "documento") {
      updateAssignmentBanner();
      updateValidationBanner();
      setTimeout(hydrateImages, 0);
    }
  }

  function renderAuth() {
    return `
      <div class="auth">
        <h1>Fénix · Plantillas</h1>
        <p class="muted" style="margin:0 0 14px">Revisión humana de plantillas desde el móvil. Solo se admiten dos móviles vinculados.</p>
        <div class="card stack">
          <div>
            <label for="activation-code">Código de vinculación de este móvil</label>
            <input id="activation-code" autocomplete="one-time-code" autocapitalize="characters" placeholder="Ej. K7M9P2QX" maxlength="12">
          </div>
          <button class="action-btn primary full" data-action="activate" id="activate-btn">Vincular este móvil</button>
          <div id="auth-error" class="error hidden"></div>
          <p class="small muted" style="margin:0">Pedí el código en la compu: <code>python tools/nube.py codigo --slot movil-1 --label "Mi móvil"</code>. Cada código sirve una sola vez y no vence.</p>
          <p class="small" style="margin:12px 0 0"><a href="/" style="color:var(--accent);font-weight:700">¿Tenés un programa de cátedra? Subilo al asistente →</a></p>
        </div>
      </div>`;
  }

  function renderProgramsShell() {
    const unassigned = S.programs.filter((p) => p.disponible);
    const assigned = S.programs.filter((p) => p.asignado_a_mi);
    const list = S.tabPrograms === "unassigned" ? unassigned : assigned;
    const rows = list.slice().sort((a, b) => String(a.titulo || a.slug).localeCompare(String(b.titulo || b.slug), "es"));
    return `
      <div class="shell programs">
        <div class="topbar">
          <div class="grow">
            <div class="title">Fénix · Plantillas</div>
            <div class="subtitle">Revisión humana desde el móvil</div>
          </div>
          <span class="chip device" id="device-chip">📱 ${esc((S.device && S.device.label) || "Móvil")}</span>
          <span class="sync-pill" id="sync-status">Guardado</span>
        </div>
        <div class="programs-head">
          <div class="segment">
            <button class="${S.tabPrograms === "unassigned" ? "active" : ""}" data-action="set-prog-tab" data-tab="unassigned">
              Sin asignar <span class="count">${unassigned.length} programa${unassigned.length === 1 ? "" : "s"}</span>
            </button>
            <button class="${S.tabPrograms === "assigned" ? "active" : ""}" data-action="set-prog-tab" data-tab="assigned">
              Asignados a este móvil <span class="count">${assigned.length} programa${assigned.length === 1 ? "" : "s"}</span>
            </button>
          </div>
          <p class="small muted" style="margin:0 0 8px">Al hacer un cambio en un programa sin asignar, queda asignado a este móvil y el otro ya no puede auditarlo.</p>
          ${!S.online ? `<div class="banner warn">Sin conexión: mostrando la última lista guardada en este teléfono.</div>` : ""}
        </div>
        <div class="main">
          ${rows.length ? rows.map(renderProgramRow).join("") : `<div class="panel center muted">${S.tabPrograms === "unassigned" ? "No hay programas sin asignar." : "Todavía no tenés programas asignados. Abrí uno sin asignar y hacé tu primer cambio."}</div>`}
        </div>
      </div>`;
  }

  function renderProgramRow(p) {
    const estado = p.estado || "faltan_datos";
    const parts = [p.institucion, p.anio]
      .map((v) => String(v || "").trim())
      .filter((v) => v && v.toLowerCase() !== "no informado")
      .join(" · ");
    return `
      <button class="program-row estado-${esc(estado)}" data-action="open-program" data-slug="${esc(p.slug)}">
        <div class="p-title">${esc(p.titulo || p.catedra || p.slug)}</div>
        <div class="p-meta">${esc(parts || p.documento || "")}</div>
        <div class="row wrap">
          <span class="chip status-pill status-${esc(estado)}">${esc(p.etiqueta || STATE_LABELS[estado] || estado)}</span>
          ${p.validado ? `<span class="done-mark">✓ Validada</span>` : ""}
          ${p.asignado_a_mi ? `<span class="chip">🔒 ${esc(S.device ? S.device.label : "Este móvil")}</span>` : `<span class="chip">Sin asignar</span>`}
        </div>
        <div class="p-foot">
          <span class="progress">✓ ${Number(p.revisadas || 0)}/${Number(p.tarjetas_total || 0)} tarjetas revisadas</span>
          <span class="progress">· notas ${Number(p.notas_respondidas || 0)}/${Number(p.notas_total || 0)}</span>
        </div>
      </button>`;
  }

  function renderActiveShell() {
    const rec = S.record || {};
    const estado = rec.estado || "faltan_datos";
    const notesPending = (S.truth && S.truth.notas || []).filter((n) => !String(n.respuesta_humana || "").trim()).length;
    const conflictHtml = S.conflict ? `
      <div class="main" style="padding-bottom:0">
        <div class="banner red">
          <div class="bold">Este programa cambió en la nube mientras lo editabas.</div>
          <div class="small" style="margin-top:3px">Tu copia local quedó guardada. Podés recargar la versión nube o conservar tu copia local.</div>
          <div class="row wrap" style="margin-top:7px">
            <button class="action-btn small-btn" data-action="conflict-reload">Recargar nube</button>
            <button class="action-btn small-btn primary" data-action="conflict-keep">Conservar mi copia</button>
          </div>
        </div>
      </div>` : "";
    return `
      <div class="shell">
        <div class="topbar">
          <button class="back" data-action="go-programs" aria-label="Volver a programas">←</button>
          <div class="grow">
            <div class="title truncate">${esc(rec.titulo || rec.catedra || S.slug)}</div>
            <div class="row wrap" style="margin-top:2px">
              <span class="chip status-pill status-${esc(estado)}" id="active-status-pill">${esc(rec.etiqueta || STATE_LABELS[estado] || estado)}</span>
              <span class="chip device" id="device-chip">📱 ${esc((S.device && S.device.label) || "Móvil")}</span>
              <span class="sync-pill" id="sync-status">Guardado</span>
            </div>
          </div>
        </div>
        ${conflictHtml}
        <main class="main" id="main">
          ${S.section === "documento" ? renderDocumento() : ""}
          ${S.section === "notas" ? renderNotas() : ""}
          ${S.section === "datos" ? renderDatos() : ""}
          ${S.section === "validar" ? renderValidar() : ""}
        </main>
        <nav class="bottom-nav">
          <button class="${S.section === "documento" ? "active" : ""}" data-action="set-section" data-section="documento"><span class="nav-ico">📄</span>Documento</button>
          <button class="${S.section === "notas" ? "active" : ""}" data-action="set-section" data-section="notas"><span class="nav-ico">📝</span>Notas ${notesPending ? `<span class="badge">${notesPending}</span>` : ""}</button>
          <button class="${S.section === "datos" ? "active" : ""}" data-action="set-section" data-section="datos"><span class="nav-ico">🗂️</span>Datos</button>
          <button class="${S.section === "validar" ? "active" : ""}" data-action="set-section" data-section="validar"><span class="nav-ico">✅</span>Validar</button>
        </nav>
      </div>`;
  }

  /* ---------------- document / cards ---------------- */
  function cardPageStart(card) {
    const raw = card.pagina;
    if (raw !== null && raw !== undefined && String(raw).trim() !== "") {
      const m = String(raw).match(/\d+/);
      return m ? Number(m[0]) : null;
    }
    // Si la humana borró explícitamente la página (cadena vacía), se respeta.
    if (raw !== null && raw !== undefined && String(raw).trim() === "") return null;
    // Las plantillas más viejas no guardan pagina en la tarjeta, pero sí en
    // orden_corpus (misma tarjeta_id). Se usa como página efectiva sin mutar
    // la verdad hasta que la humana edite la tarjeta.
    const ids = [card.id, "t" + card.ident, card.ident]
      .filter((v) => v !== null && v !== undefined && String(v) !== "")
      .map(String);
    const orden = (S.truth && S.truth.orden_corpus) || [];
    for (const o of orden) {
      if (!o || typeof o !== "object") continue;
      if (ids.includes(String(o.tarjeta_id ?? ""))) {
        const mm = String(o.pagina ?? "").match(/\d+/);
        if (mm) return Number(mm[0]);
      }
    }
    return null;
  }
  function cardsForPage(page) {
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    return cards.filter((c) => cardPageStart(c) === page);
  }
  function cardsWithoutPage() {
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    return cards.filter((c) => cardPageStart(c) === null);
  }
  function linkedNotes(card) {
    const notes = (S.truth && S.truth.notas) || [];
    return notes.filter((n) => {
      const ref = n && n.referencia;
      if (!ref || typeof ref !== "object") return false;
      const tid = String(ref.tarjeta_id || "");
      if (tid && (tid === String(card.id || "") || tid === "t" + String(card.ident))) return true;
      const rt = String(ref.texto || "");
      const ct = String(card.texto || "");
      return !!rt && !!ct && (ct === rt || ct.startsWith(rt));
    });
  }
  function noteCountForCard(card) {
    return linkedNotes(card).length;
  }

  function renderDocumento() {
    const rec = S.record || {};
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    const pagesCount = Math.max(0, Number(rec.pages_count || 0));
    let maxPage = pagesCount;
    for (const c of cards) {
      const p = cardPageStart(c);
      if (p && p > maxPage) maxPage = p;
    }
    if (maxPage === 0 && cards.length) maxPage = 1;
    const noPage = cardsWithoutPage();
    let html = `<div id="assignment-banner"></div><div id="validation-banner"></div>`;
    if (!S.online) html += `<div class="banner warn">Sin conexión: podés editar y se guarda en este teléfono; los cambios se sincronizan cuando vuelva la señal.</div>`;
    if (maxPage === 0) {
      html += `<div class="panel center muted">Este programa no tiene páginas cargadas. Podés revisar las tarjetas desde la sección Notas/Datos o avisar en la compu.</div>`;
    }
    for (let page = 1; page <= maxPage; page += 1) {
      const pageCards = cardsForPage(page);
      const hasImage = page <= pagesCount;
      html += `
        <section class="page-block" data-page="${page}">
          <div class="page-head">
            <span class="page-title">Página ${page} de ${maxPage}</span>
            ${hasImage ? `<button class="action-btn small-btn" data-action="open-viewer" data-page="${page}">🔍 Ampliar original</button>` : `<span class="tiny muted">Sin imagen</span>`}
          </div>
          ${hasImage ? `<div class="page-image-wrap"><img class="page-img loading" data-slug="${esc(S.slug)}" data-page="${page}" alt="Página original ${page}"></div>` : `<div class="page-empty">Imagen no disponible para esta página.</div>`}
          <div class="page-cards">
            ${pageCards.length ? pageCards.map((c) => renderCardHtml(c)).join("") : `<div class="page-empty">Sin tarjetas en esta página.</div>`}
          </div>
          <button class="add-card-btn" data-action="add-card" data-page="${page}">+ Tarjeta en esta página</button>
        </section>`;
    }
    if (noPage.length) {
      html += `
        <section class="page-block" data-page="sin-pagina">
          <div class="page-head"><span class="page-title">Tarjetas sin página asignada</span></div>
          <div class="page-cards">${noPage.map((c) => renderCardHtml(c)).join("")}</div>
        </section>`;
    }
    if (!cards.length && maxPage === 0) {
      html += `<button class="add-card-btn" data-action="add-card" data-page="1">+ Agregar primera tarjeta</button>`;
    }
    return html;
  }

  function optionList(values, current) {
    const list = values.slice();
    if (current && !list.includes(current)) list.unshift(current);
    return list.map((v) => `<option value="${esc(v)}" ${v === current ? "selected" : ""}>${esc(v)}</option>`).join("");
  }

  function parentOptions(card) {
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    const current = card.padre === null || card.padre === undefined ? "" : String(card.padre);
    let opts = `<option value="" ${current === "" ? "selected" : ""}>raíz (sin padre)</option>`;
    opts += `<option value="general" ${current === "general" ? "selected" : ""}>bibliografía general</option>`;
    const seen = new Set();
    for (const c of cards) {
      if (String(c.ident) === String(card.ident)) continue;
      const val = String(c.ident);
      if (seen.has(val)) continue;
      seen.add(val);
      const label = `[${TYPE_LABELS[c.tipo] || c.tipo || "?"}] ${String(c.texto || "").slice(0, 52).replace(/\s+/g, " ")}`;
      opts += `<option value="${esc(val)}" ${current === val ? "selected" : ""}>${esc(label)}</option>`;
    }
    if (current && current !== "general" && !seen.has(current)) {
      opts += `<option value="${esc(current)}" selected>${esc("actual: " + current)}</option>`;
    }
    return opts;
  }

  function renderCardHtml(card) {
    const ident = String(card.ident);
    const expanded = S.expanded.has(ident);
    const reviewed = !!card.revisada;
    const tipo = card.tipo || "nodo";
    const rawText = String(card.texto || "");
    const preview = textoCorto(rawText.replace(/\s+/g, " "), 190);
    const notesCount = noteCountForCard(card);
    const isCita = tipo === "cita";
    const catList = isCita ? CITA_CATS : allCardCategories();
    const currentCat = String(card.categoria ?? "");
    const currentEst = String(card.categoria_estructura ?? "");
    const effectivePage = cardPageStart(card);
    const ownNote = String(card.nota || "");
    const refs = refsForCard(card);
    const typeOptions = CARD_TYPES.map(([value, label]) => `<option value="${esc(value)}" ${value === tipo ? "selected" : ""}>${esc(label)}</option>`).join("");
    const catListId = `cat-list-${ident}`;
    const estListId = `est-list-${ident}`;
    const antiListId = `anti-list-${ident}`;
    return `
      <div class="article-card type-${esc(tipo)} ${reviewed ? "reviewed" : ""}" data-card-wrap="${esc(ident)}">
        <div class="card-head">
          <div class="card-summary" data-action="toggle-card" data-ident="${esc(ident)}">
            <span class="type-badge t-${esc(tipo)}">${esc(TYPE_LABELS[tipo] || "?")}</span>
            <div class="grow">
              <div class="card-title-preview">${esc(expanded ? (textoCorto(rawText, 160) || "—") : (preview || "—"))}</div>
              <div class="card-sub">
                ${card.categoria ? `cont: ${esc(card.categoria)}` : ""}
                ${card.categoria_estructura ? ` · estr: ${esc(card.categoria_estructura)}` : ""}
                ${effectivePage !== null ? ` · pág. ${esc(effectivePage)}` : (card.pagina ? ` · pág. ${esc(card.pagina)}` : "")}
                ${card.anti ? ` · ⛔ anti (${esc(card.anti_tipo || "otro")})` : ""}
                ${card.solo_anti ? " · sólo anti" : ""}
                ${isCita ? ` · pertenece_a: ${esc(refs.length ? refs.join(", ") : "general")}` : ""}
              </div>
              ${ownNote ? `<div class="card-note-preview">📝 Nota de la tarjeta: ${esc(textoCorto(ownNote, expanded ? 700 : 230))}</div>` : ""}
            </div>
            <span class="tiny muted">${expanded ? "▴" : "▾"}</span>
          </div>
          <div class="card-actions">
            <button class="review-toggle ${reviewed ? "on" : ""}" data-action="toggle-review" data-ident="${esc(ident)}">${reviewed ? "✓ Revisada" : "○ Marcar revisada"}</button>
            ${notesCount ? `<button class="note-chip" data-action="show-card-notes" data-ident="${esc(ident)}">📝 Ver notas (${notesCount})</button>` : ""}
            <button class="note-chip" data-action="add-note-card" data-ident="${esc(ident)}">${notesCount ? "＋ nota" : "📝 + nota"}</button>
          </div>
        </div>
        ${expanded ? `
          <div class="card-editor">
            <div class="field">
              <label>Texto de la tarjeta</label>
              <textarea rows="4" data-card-field="texto" data-ident="${esc(ident)}">${esc(rawText)}</textarea>
            </div>
            <div class="grid2">
              <div class="field">
                <label>Tipo de tarjeta</label>
                <select data-card-field="tipo" data-ident="${esc(ident)}">${typeOptions}</select>
              </div>
              <div class="field">
                <label>Página (ej. 3 o 1-2)</label>
                <input type="text" inputmode="numeric" data-card-field="pagina" data-ident="${esc(ident)}" value="${esc(card.pagina ?? (effectivePage !== null ? effectivePage : ""))}" placeholder="sin página">
              </div>
            </div>
            <div class="grid2">
              <div class="field">
                <label>${isCita ? "Categoría de cita (editable)" : "Categoría de contenido (editable)"}</label>
                <input type="text" list="${esc(catListId)}" data-card-field="categoria" data-ident="${esc(ident)}" value="${esc(currentCat)}" placeholder="elegí o escribí una categoría">
              </div>
              <div class="field">
                <label>Categoría estructural (editable)</label>
                <input type="text" list="${esc(estListId)}" data-card-field="categoria_estructura" data-ident="${esc(ident)}" value="${esc(currentEst)}" placeholder="—">
              </div>
            </div>
            <div class="field">
              <label>Pertenece a / padre</label>
              <select data-card-field="padre" data-ident="${esc(ident)}">${parentOptions(card)}</select>
              ${isCita ? `
                <button class="action-btn small-btn full" style="margin-top:6px" data-action="open-pertenece" data-ident="${esc(ident)}">Pertenece a (varios nodos): ${esc(refsSummary(card))}</button>
                <div class="tiny muted" style="margin-top:4px">En citas, «padre» es el primer nodo de pertenece_a; si no hay ninguno queda en bibliografía general.</div>` :
                (refs.length ? `<div class="tiny muted" style="margin-top:4px">pertenece_a: ${esc(refs.join(", "))}</div>` : "")}
            </div>
            <div class="anti-box">
              <div class="check-row">
                <input type="checkbox" id="anti-${esc(ident)}" data-card-field="anti" data-ident="${esc(ident)}" ${card.anti ? "checked" : ""}>
                <label for="anti-${esc(ident)}">anti: no es contenido/estructura útil</label>
              </div>
              <div class="field" style="margin-top:6px">
                <label>Tipo de anti (editable)</label>
                <input type="text" list="${esc(antiListId)}" data-card-field="anti_tipo" data-ident="${esc(ident)}" value="${esc(card.anti_tipo || "")}" placeholder="no contiene material útil, otro, tabla, cita…">
                <div class="help">«otro» suele ser encabezado, pie o metadato de portada; mirá la nota interna para saber por qué se marcó.</div>
              </div>
              <div class="check-row" style="margin-top:4px">
                <input type="checkbox" id="soloanti-${esc(ident)}" data-card-field="solo_anti" data-ident="${esc(ident)}" ${card.solo_anti ? "checked" : ""}>
                <label for="soloanti-${esc(ident)}">solo_anti: tarjeta creada sólo como anti (no se exporta al árbol)</label>
              </div>
            </div>
            <div class="field" style="margin-top:9px">
              <label>Nota interna de la tarjeta (explica el razonamiento / por qué es anti)</label>
              <textarea rows="3" data-card-field="nota" data-ident="${esc(ident)}" placeholder="Sin nota interna">${esc(ownNote)}</textarea>
            </div>
            <datalist id="${esc(catListId)}">${uniq(catList).map((v) => `<option value="${esc(v)}"></option>`).join("")}</datalist>
            <datalist id="${esc(estListId)}">${uniq(STRUCT_LEVELS).map((v) => `<option value="${esc(v)}"></option>`).join("")}</datalist>
            <datalist id="${esc(antiListId)}">${antiSuggestions(card).map((v) => `<option value="${esc(v)}"></option>`).join("")}</datalist>
            <div class="editor-actions">
              <button class="action-btn small-btn" data-action="move-card" data-dir="-1" data-ident="${esc(ident)}">↑ Subir</button>
              <button class="action-btn small-btn" data-action="move-card" data-dir="1" data-ident="${esc(ident)}">↓ Bajar</button>
              <button class="action-btn small-btn" data-action="add-child-card" data-ident="${esc(ident)}" data-page="${esc(effectivePage ?? 1)}">＋ tarjeta hija</button>
              <button class="action-btn small-btn red" data-action="delete-card" data-ident="${esc(ident)}">Borrar tarjeta</button>
            </div>
            <div class="tiny muted" style="margin-top:7px">ident ${esc(ident)} · id ${esc(card.id || "—")} · tipo ${esc(tipo)}${reviewed ? " · revisada" : ""}</div>
          </div>` : ""}
      </div>`;
  }

  /* ---------------- notes ---------------- */
  function renderNotas() {
    const allNotes = (S.truth && S.truth.notas) || [];
    const filterCard = S.notesCardFilter ? getCard(S.notesCardFilter) : null;
    const baseNotes = filterCard ? linkedNotes(filterCard) : allNotes;
    const filtered = baseNotes.filter((n) => {
      const answered = !!String(n.respuesta_humana || "").trim();
      if (S.notesFilter === "pending") return !answered;
      if (S.notesFilter === "answered") return answered;
      return true;
    });
    const pending = baseNotes.filter((n) => !String(n.respuesta_humana || "").trim()).length;
    const cardBanner = S.notesCardFilter ? `
      <div class="banner info">
        <div class="row wrap" style="justify-content:space-between">
          <div class="grow small">${filterCard ? `Mostrando sólo notas de la tarjeta: <span class="bold">${esc(textoCorto(filterCard.texto, 120))}</span> · pág. ${esc(cardPageStart(filterCard) ?? "—")}` : "La tarjeta filtrada ya no existe."}</div>
          <button class="action-btn small-btn" data-action="clear-notes-card-filter">Ver todas las notas</button>
        </div>
      </div>` : "";
    return `
      <div class="row" style="justify-content:space-between;margin-bottom:4px">
        <div class="section-title" style="margin:0">Notas del documento (${baseNotes.length}${filterCard ? ` de ${allNotes.length}` : ""})</div>
        <button class="action-btn small-btn primary" data-action="add-note">+ nota</button>
      </div>
      ${cardBanner}
      <div class="filter-row">
        <button class="${S.notesFilter === "all" ? "active" : ""}" data-action="set-note-filter" data-filter="all">Todas (${baseNotes.length})</button>
        <button class="${S.notesFilter === "pending" ? "active" : ""}" data-action="set-note-filter" data-filter="pending">Pendientes (${pending})</button>
        <button class="${S.notesFilter === "answered" ? "active" : ""}" data-action="set-note-filter" data-filter="answered">Con respuesta (${baseNotes.length - pending})</button>
      </div>
      ${!filtered.length ? `<div class="panel center muted">No hay notas en este filtro. Podés agregar una con “+ nota”.</div>` : ""}
      ${filtered.map(renderNoteCard).join("")}`;
  }

  function noteRefPreview(n) {
    if (!n || !n.referencia) return "";
    if (typeof n.referencia === "string") return n.referencia;
    if (typeof n.referencia === "object") {
      return [n.referencia.tarjeta_id, n.referencia.texto, n.referencia.pagina ? "pág. " + n.referencia.pagina : ""].filter(Boolean).join(" · ");
    }
    return "";
  }

  function renderNoteCard(n) {
    const id = String(n.id || "");
    const answered = !!String(n.respuesta_humana || "").trim();
    const refObj = n.referencia && typeof n.referencia === "object" && !Array.isArray(n.referencia) ? n.referencia : null;
    const refStr = typeof n.referencia === "string" ? n.referencia : "";
    const knownRef = new Set(["tarjeta_id", "texto", "pagina"]);
    const extraRef = refObj ? Object.keys(refObj).filter((k) => !knownRef.has(k)) : [];
    const refInputs = refStr
      ? `<div class="field"><label>Referencia (texto)</label><input type="text" data-note-id="${esc(id)}" data-note-ref-string value="${esc(refStr)}"></div>`
      : `<div class="note-fields">
          <div class="field"><label>Referencia · tarjeta_id</label><input type="text" data-note-id="${esc(id)}" data-note-ref-field="tarjeta_id" value="${esc(refObj ? (refObj.tarjeta_id ?? "") : "")}" placeholder="n1 / t1"></div>
          <div class="field"><label>Referencia · página</label><input type="text" inputmode="numeric" data-note-id="${esc(id)}" data-note-ref-field="pagina" value="${esc(refObj ? (refObj.pagina ?? "") : "")}" placeholder="1"></div>
        </div>
        <div class="field"><label>Referencia · texto</label><input type="text" data-note-id="${esc(id)}" data-note-ref-field="texto" value="${esc(refObj ? (refObj.texto ?? "") : "")}" placeholder="texto o título de referencia"></div>`;
    return `
      <div class="card note-card ${answered ? "answered" : "pending"}" data-note-card="${esc(id)}">
        <div class="note-head">
          <div class="bold small">${esc(id || "nota")}${noteRefPreview(n) ? ` · ref: ${esc(textoCorto(noteRefPreview(n), 70))}` : ""}</div>
          <span class="chip ${answered ? "status-validado_humano status-pill" : "status-faltan_datos status-pill"}">${answered ? "Respondida" : "Pendiente"}</span>
        </div>
        <div class="note-fields">
          <div class="field">
            <label>Tipo</label>
            <input type="text" data-note-id="${esc(id)}" data-note-field="tipo" value="${esc(n.tipo || "")}" placeholder="metadato_ausente, anti_ejemplo, texto_parser…">
          </div>
          <div class="field">
            <label>ID (estable)</label>
            <input type="text" value="${esc(id)}" disabled>
          </div>
        </div>
        ${refInputs}
        ${extraRef.length ? `<div class="tiny muted" style="margin-bottom:6px">Otras claves de referencia: <span class="meta-code">${esc(JSON.stringify(Object.fromEntries(extraRef.map((k) => [k, refObj[k]]))))}</span></div>` : ""}
        <div class="field">
          <label>Qué vi</label>
          <textarea rows="3" data-note-id="${esc(id)}" data-note-field="que_vi" placeholder="Lo observado en el documento/parser">${esc(n.que_vi || "")}</textarea>
        </div>
        <div class="field">
          <label>Motivo / por qué</label>
          <textarea rows="3" data-note-id="${esc(id)}" data-note-field="motivo" placeholder="Por qué se tomó esta decisión">${esc(n.motivo || "")}</textarea>
        </div>
        <div class="field">
          <label>Contenido que demanda</label>
          <textarea rows="2" data-note-id="${esc(id)}" data-note-field="contenido_demandado" placeholder="Qué confirmación o corrección se pide">${esc(n.contenido_demandado || "")}</textarea>
        </div>
        <div class="field">
          <label>Respuesta humana</label>
          <textarea class="note-response" rows="3" data-note-id="${esc(id)}" data-note-field="respuesta_humana" placeholder="Escribí tu respuesta para la IA…">${esc(n.respuesta_humana || "")}</textarea>
        </div>
        <div class="row wrap" style="justify-content:flex-end">
          <button class="action-btn small-btn red" data-action="delete-note" data-note-id="${esc(id)}">Borrar nota</button>
        </div>
      </div>`;
  }

  /* ---------------- datos ---------------- */
  function infoRow(label, value) {
    return `<div class="info-row"><div class="k">${esc(label)}</div><div class="v">${esc(valorVisible(value))}</div></div>`;
  }

  function renderDatos() {
    const truth = S.truth || {};
    const meta = truth.metadatos || {};
    const filled = METADATA_FIELDS.filter(([k]) => String(meta[k] || "").trim()).length;
    const val = truth.validacion || {};
    const prov = truth.provenance || {};
    const cards = Array.isArray(truth.tarjetas_ui) ? truth.tarjetas_ui : [];
    const notes = Array.isArray(truth.notas) ? truth.notas : [];
    const byType = cards.reduce((acc, c) => {
      const k = (c && c.tipo) || "sin tipo";
      acc[k] = (acc[k] || 0) + 1;
      return acc;
    }, {});
    const tiposResumen = Object.entries(byType).map(([k, n]) => `${TYPE_LABELS[k] || k}: ${n}`).join(" · ");
    const antiCount = cards.filter((c) => c && (c.anti || c.solo_anti)).length;
    const soloAntiCount = cards.filter((c) => c && c.solo_anti).length;
    const revisadas = cards.filter((c) => c && c.revisada === true).length;
    const respondidas = notes.filter((n) => n && String(n.respuesta_humana || "").trim()).length;
    const esperado = truth.esperado;
    const esperadoTxt = esperado === undefined ? "" : JSON.stringify(esperado, null, 2);
    const validacionTxt = JSON.stringify(val, null, 2);
    const provenanceTxt = JSON.stringify(prov, null, 2);
    const extraKeys = Object.keys(truth).filter((k) => ![
      "esquema", "plantilla_version", "documento", "proyecto", "metadatos",
      "observaciones", "formato", "nodos", "citas_generales", "orden_corpus",
      "anti_ejemplos", "notas", "validacion", "provenance", "tarjetas_ui", "esperado",
    ].includes(k));
    return `
      <div class="section-title">Metadatos de la cátedra · ${filled}/11</div>
      <div class="panel">
        ${METADATA_FIELDS.map(([key, label]) => `
          <div class="meta-field">
            <label for="meta-${esc(key)}">${esc(label)}</label>
            <input id="meta-${esc(key)}" type="text" data-meta-field="${esc(key)}" value="${esc(meta[key] || "")}" placeholder="no informado">
          </div>`).join("")}
      </div>
      <div class="section-title" style="margin-top:14px">Observaciones para el sistema</div>
      <div class="panel">
        <textarea rows="4" data-obs placeholder="Resumen libre para el sistema/humana">${esc(truth.observaciones || "")}</textarea>
      </div>

      <div class="section-title" style="margin-top:14px">Información de la plantilla (todo visible)</div>
      <div class="panel info-panel">
        ${infoRow("Documento", truth.documento)}
        ${infoRow("Proyecto", truth.proyecto || S.slug)}
        ${infoRow("Esquema / versión plantilla", `${valorVisible(truth.esquema)} / ${valorVisible(truth.plantilla_version)}`)}
        ${infoRow("Formato", truth.formato)}
        ${infoRow("Tarjetas", `${cards.length} · ${tiposResumen}`)}
        ${infoRow("Marcas anti", `${antiCount} (solo_anti: ${soloAntiCount})`)}
        ${infoRow("Revisadas / notas", `${revisadas}/${cards.length} tarjetas · ${respondidas}/${notes.length} notas respondidas`)}
        ${infoRow("Origen de la validación", val.origen)}
        ${infoRow("Validado por humano", val.validado_por_humano === true ? "Sí" : "No")}
        ${infoRow("Validado por", val.validado_por)}
        ${infoRow("Fecha de validación", val.fecha_validacion)}
        ${infoRow("Requiere revalidación", val.requiere_revalidacion === true ? "Sí" : "No")}
        ${infoRow("Firma SHA-256", val.firma || "— (se sella al traer a la compu)")}
        ${infoRow("Modelo generador", val.modelo_generador)}
        ${infoRow("Fecha de generación", val.fecha_generacion)}
        ${infoRow("Provenance · fecha", prov.fecha)}
        ${infoRow("Provenance · autor", prov.autor)}
        ${infoRow("Provenance · nota", prov.nota)}
        ${extraKeys.length ? infoRow("Otras claves de la verdad", extraKeys.join(", ")) : ""}
        ${infoRow("Estructura técnica", `nodos: ${Array.isArray(truth.nodos) ? truth.nodos.length : "—"} · citas_generales: ${Array.isArray(truth.citas_generales) ? truth.citas_generales.length : "—"} · orden_corpus: ${Array.isArray(truth.orden_corpus) ? truth.orden_corpus.length : "—"} · anti_ejemplos: ${Array.isArray(truth.anti_ejemplos) ? truth.anti_ejemplos.length : "—"} · esperado: ${Array.isArray(esperado) ? esperado.length + " elementos" : valorVisible(esperado)}`)}
        <details class="raw-details">
          <summary>Ver validación completa (JSON)</summary>
          <pre>${esc(validacionTxt)}</pre>
        </details>
        <details class="raw-details">
          <summary>Ver provenance completo (JSON)</summary>
          <pre>${esc(provenanceTxt)}</pre>
        </details>
        ${esperadoTxt ? `<details class="raw-details"><summary>Ver esperado técnico (${Array.isArray(esperado) ? esperado.length + " elementos" : "JSON"})</summary><pre>${esc(esperadoTxt)}</pre></details>` : ""}
      </div>`;
  }

  /* ---------------- validar ---------------- */
  function renderValidar() {
    const rec = S.record || {};
    const truth = S.truth || {};
    const val = truth.validacion || {};
    const stats = statsFromTruth(truth);
    const firmada = !!val.validado_por_humano && !val.requiere_revalidacion;
    const pendientes = Math.max(0, stats.notas_total - stats.notas_respondidas);
    const dev = S.device || {};
    const estado = rec.estado || stats.estado || "faltan_datos";
    let banner = `<div class="banner info">Cuando tocás <span class="bold">Validado por humano</span>, este contenido queda firmado por tu móvil. Si después se edita contenido, la validación se invalida y vuelve a pedir revalidación.</div>`;
    if (firmada) {
      banner = `<div class="banner green"><span class="bold">✓ Plantilla validada por humano</span><br>${esc(val.validado_por || rec.validado_por || "")}${val.fecha_validacion ? " · " + esc(val.fecha_validacion) : ""}<br>La firma criptográfica final se sella al traerla a la compu.</div>`;
    } else if (val.requiere_revalidacion) {
      banner = `<div class="banner warn"><span class="bold">Requiere revalidación:</span> hubo cambios después de la validación anterior.</div>`;
    }
    let asignacionTexto;
    if (rec.asignado_a) {
      asignacionTexto = `Programa asignado a <span class="bold">${esc(rec.asignado_label || rec.asignado_a)}</span>${rec.asignado_a === dev.slot ? " (este móvil)" : ""}.`;
    } else if (firmada) {
      asignacionTexto = "Programa liberado tras la validación humana. Si editás contenido, queda asignado a este móvil y vuelve a pedir revalidación.";
    } else {
      asignacionTexto = "Programa todavía sin asignar: al validar o editar queda asignado a este móvil.";
    }
    return `
      <div class="device-card">
        <div class="name">📱 ${esc(dev.label || "Móvil")}</div>
        <div class="small muted">Cupo: ${esc(dev.slot || "—")} · Este es el móvil que está auditando y validando.</div>
        <div class="small" style="margin-top:4px">${asignacionTexto}</div>
        <button class="action-btn small-btn" style="margin-top:8px" data-action="rotate-token">🔄 Cambiar código de acceso de este móvil</button>
        <div class="tiny muted" style="margin-top:4px">Renueva el código interno de este móvil sin perder la vinculación ni los programas asignados; el código anterior deja de servir.</div>
      </div>
      <div class="row" style="margin-bottom:8px">
        <span class="chip status-pill status-${esc(estado)}">${esc(rec.etiqueta || stats.etiqueta || STATE_LABELS[estado] || estado)}</span>
        ${rec.publicado === false ? `<span class="chip">Borrador de publicación</span>` : ""}
      </div>
      ${banner}
      <div class="summary-grid">
        <div class="stat"><div class="n">${stats.tarjetas_total}</div><div class="l">tarjetas totales</div></div>
        <div class="stat"><div class="n">${stats.revisadas}/${stats.tarjetas_total}</div><div class="l">tarjetas revisadas</div></div>
        <div class="stat"><div class="n">${pendientes}</div><div class="l">notas sin respuesta</div></div>
        <div class="stat"><div class="n">${filledMetaCount()}/11</div><div class="l">metadatos cargados</div></div>
      </div>
      <button class="big-validate" data-action="validate-human" ${firmada ? "disabled" : ""}>${firmada ? "✓ Validado por humano" : "Validado por humano"}</button>
      <p class="small muted center" style="margin-top:8px">${S.online ? "Se valida el contenido actual tal como está guardado." : "Sin conexión: para validar necesitás señal."}</p>`;
  }
  function filledMetaCount() {
    const meta = (S.truth && S.truth.metadatos) || {};
    return METADATA_FIELDS.filter(([k]) => String(meta[k] || "").trim()).length;
  }

  /* ---------------- modals / viewer ---------------- */
  function openModal(html) {
    closeModal();
    const overlay = document.createElement("div");
    overlay.className = "overlay";
    overlay.id = "modal";
    overlay.innerHTML = `<div class="sheet">
      <div class="sheet-head"><h2 id="modal-title"></h2><button class="sheet-close" data-action="close-modal" aria-label="Cerrar">×</button></div>
      <div id="modal-body"></div>
    </div>`;
    document.body.appendChild(overlay);
    S.modal = overlay;
    return overlay;
  }
  function closeModal() {
    const old = document.getElementById("modal");
    if (old) old.remove();
    S.modal = null;
  }

  function openAddCardModal(page, parentIdent = null) {
    S.modalPage = page;
    S.modalParentIdent = parentIdent;
    const defaultType = parentIdent ? "nodo" : "punto";
    const options = CARD_TYPES.map(([t, label]) => `<option value="${t}" ${t === defaultType ? "selected" : ""}>${esc(label)}</option>`).join("");
    const overlay = openModal();
    overlay.querySelector("#modal-title").textContent = parentIdent
      ? `Nueva tarjeta hija · página ${page}`
      : `Nueva tarjeta · página ${page}`;
    overlay.querySelector("#modal-body").innerHTML = `
      <div class="stack">
        <div><label for="new-card-type">Tipo de tarjeta</label><select id="new-card-type">${options}</select></div>
        <div><label for="new-card-text">Texto</label><textarea id="new-card-text" rows="4" placeholder="Texto tal como aparece en el documento…"></textarea></div>
        <div><label for="new-card-parent">Pertenece a / padre</label><select id="new-card-parent"><option value="">raíz (sin padre)</option></select></div>
        <div class="row">
          <button class="action-btn full" data-action="close-modal">Cancelar</button>
          <button class="action-btn primary full" data-action="save-new-card">Agregar tarjeta</button>
        </div>
      </div>`;
    const typeSel = overlay.querySelector("#new-card-type");
    const parentSel = overlay.querySelector("#new-card-parent");
    const fillParents = () => {
      const cards = (S.truth && S.truth.tarjetas_ui) || [];
      const t = typeSel.value;
      let def = "";
      if (t === "cita") def = "general";
      else {
        const want = t === "punto" ? "unidad" : t === "subpunto" ? "punto" : null;
        if (want) {
          const last = [...cards].reverse().find((c) => c.tipo === want);
          if (last) def = String(last.ident);
        }
      }
      parentSel.innerHTML = `<option value="">raíz (sin padre)</option><option value="general">bibliografía general</option>` +
        cards.map((c) => `<option value="${esc(c.ident)}">[${esc(TYPE_LABELS[c.tipo] || c.tipo)}] ${esc(textoCorto(c.texto, 52))}</option>`).join("");
      if (S.modalParentIdent && [...parentSel.options].some((o) => o.value === String(S.modalParentIdent))) {
        parentSel.value = String(S.modalParentIdent);
      } else {
        parentSel.value = def;
      }
    };
    typeSel.addEventListener("change", fillParents);
    fillParents();
  }

  function openAddNoteModal(cardIdent = null) {
    S.modalCardIdent = cardIdent;
    const card = cardIdent ? ((S.truth && S.truth.tarjetas_ui) || []).find((c) => String(c.ident) === String(cardIdent)) : null;
    const title = card ? "Nueva nota para esta tarjeta" : "Nueva nota del documento";
    const overlay = openModal();
    overlay.querySelector("#modal-title").textContent = title;
    overlay.querySelector("#modal-body").innerHTML = `
      <div class="stack">
        ${card ? `<div class="banner info small">Tarjeta: ${esc(textoCorto(card.texto, 140))}${card.pagina ? " · pág. " + esc(card.pagina) : ""}</div>` : `
        <div><label for="new-note-ref-texto">Referencia · texto (opcional)</label><input id="new-note-ref-texto" type="text" placeholder="título, sección o texto de referencia"></div>
        <div><label for="new-note-ref-pagina">Referencia · página (opcional)</label><input id="new-note-ref-pagina" type="text" inputmode="numeric" placeholder="1"></div>`}
        <div><label for="new-note-tipo">Tipo (opcional)</label><input id="new-note-tipo" type="text" value="otro" placeholder="metadato_ausente, ambiguidad_estructura, formato_vinetas, texto_parser…"></div>
        <div><label for="new-note-quevi">Qué vi</label><textarea id="new-note-quevi" rows="2"></textarea></div>
        <div><label for="new-note-motivo">Motivo / por qué</label><textarea id="new-note-motivo" rows="2"></textarea></div>
        <div><label for="new-note-demanda">Contenido que demanda</label><textarea id="new-note-demanda" rows="2"></textarea></div>
        <div class="row">
          <button class="action-btn full" data-action="close-modal">Cancelar</button>
          <button class="action-btn primary full" data-action="save-new-note">Guardar nota</button>
        </div>
      </div>`;
  }

  function openPerteneceModal(cardIdent) {
    const card = getCard(cardIdent);
    if (!card) return;
    S.perteneceCardIdent = cardIdent;
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    const nodes = cards.filter((c) => c && c.tipo !== "cita");
    const selected = refsForCard(card);
    const body = nodes.length
      ? nodes.map((node) => {
          const nodeId = nodeIdForCard(node);
          const on = selected.includes(nodeId);
          return `<button type="button" class="pertenece-row ${on ? "on" : ""}" data-action="toggle-pertenece-node" data-ident="${esc(cardIdent)}" data-node-id="${esc(nodeId)}">
            <span class="box">${on ? "☑" : "☐"}</span>
            <span class="txt">${esc(nodeLabelForCard(node))}</span>
          </button>`;
        }).join("")
      : `<div class="panel center muted">No hay nodos todavía. La cita quedará en bibliografía general.</div>`;
    const overlay = openModal();
    overlay.querySelector("#modal-title").textContent = "Pertenece a (varios nodos)";
    overlay.querySelector("#modal-body").innerHTML = `
      <div class="stack">
        <div class="banner info small">Cita: ${esc(textoCorto(card.texto, 160))}</div>
        <div class="small muted">El orden en que marcás los nodos es el orden de <span class="bold">pertenece_a</span>; el primero queda como padre. Sin nodos marcados va a bibliografía general.</div>
        <div>${body}</div>
        <button class="action-btn full" data-action="pertenece-general" data-ident="${esc(cardIdent)}">Dejar en bibliografía general (sin nodo)</button>
        <div class="row">
          <button class="action-btn primary full" data-action="close-modal">Listo</button>
        </div>
      </div>`;
  }

  function nextCardIdent() {
    const cards = (S.truth && S.truth.tarjetas_ui) || [];
    return cards.reduce((m, c) => Math.max(m, Number(c.ident) || 0), 0) + 1;
  }
  function nextNumericSuffix(prefix, values) {
    let n = 0;
    for (const v of values) {
      const m = new RegExp("^" + prefix + "(\\d+)$").exec(String(v || ""));
      if (m) n = Math.max(n, Number(m[1]));
    }
    return n + 1;
  }

  function openViewer(page) {
    closeViewer();
    const key = `${S.slug}:${page}`;
    const url = S.pageUrls.get(key) || "";
    const div = document.createElement("div");
    div.className = "viewer";
    div.id = "viewer";
    div.innerHTML = `
      <div class="viewer-bar">
        <button data-action="close-viewer" aria-label="Cerrar">×</button>
        <div class="grow small">Página ${page}${S.record && S.record.pages_count ? ` de ${S.record.pages_count}` : ""} · original</div>
        <button data-action="viewer-zoom" data-delta="-1" aria-label="Alejar">−</button>
        <button data-action="viewer-zoom" data-delta="1" aria-label="Acercar">+</button>
      </div>
      <div class="viewer-scroll"><img id="viewer-img" src="${esc(url)}" alt="Página ${page}" style="width:${S.viewerZoom || 100}%"></div>`;
    document.body.appendChild(div);
    S.viewer = div;
    if (!url) loadViewerImage(page);
  }
  async function loadViewerImage(page) {
    const key = `${S.slug}:${page}`;
    if (S.pageUrls.has(key)) {
      const img = document.getElementById("viewer-img");
      if (img) img.src = S.pageUrls.get(key);
      return;
    }
    try {
      const url = new URL(`/api/programs/${encodeURIComponent(S.slug)}/pages/${page}`, location.href).href;
      const cache = await caches.open("fenix-pages-v1");
      let resp = await cache.match(url);
      if (!resp && S.online) {
        resp = await fetch(url, { headers: { Authorization: "Bearer " + S.token } });
        if (!resp.ok) throw new Error("http");
        await cache.put(url, resp.clone());
      }
      if (!resp) throw new Error("cache");
      const objUrl = URL.createObjectURL(await resp.blob());
      S.pageUrls.set(key, objUrl);
      const img = document.getElementById("viewer-img");
      if (img) img.src = objUrl;
    } catch (_) {
      showToast("No se pudo cargar la imagen original", "error");
    }
  }
  function closeViewer() {
    const old = document.getElementById("viewer");
    if (old) old.remove();
    S.viewer = null;
  }
  function adjustViewerZoom(delta) {
    S.viewerZoom = Math.min(400, Math.max(75, (S.viewerZoom || 100) + delta * 25));
    const img = document.getElementById("viewer-img");
    if (img) img.style.width = S.viewerZoom + "%";
  }

  /* ---------------- data mutations ---------------- */
  function getCard(ident) {
    return ((S.truth && S.truth.tarjetas_ui) || []).find((c) => String(c.ident) === String(ident));
  }
  function getNote(id) {
    return ((S.truth && S.truth.notas) || []).find((n) => String(n.id) === String(id));
  }
  function parseParentValue(value) {
    if (value === "" || value === null || value === undefined) return null;
    if (value === "general") return "general";
    if (/^\d+$/.test(String(value))) return Number(value);
    return value;
  }
  function updateCardField(target) {
    const card = getCard(target.dataset.ident);
    if (!card) return;
    const field = target.dataset.cardField;
    const ident = String(card.ident);
    if (field === "anti") {
      if (target.checked) {
        card.anti = true;
        if (!String(card.anti_tipo || "").trim()) {
          card.anti_tipo = card.tipo === "cita" ? "cita" : (String(card.categoria || "").trim() || "otro");
        }
      } else {
        delete card.anti;
        delete card.anti_tipo;
      }
      markTruthEdited(true);
      return;
    }
    if (field === "solo_anti") {
      if (target.checked) card.solo_anti = true;
      else delete card.solo_anti;
      markTruthEdited(true);
      return;
    }
    if (field === "nota") {
      if (String(target.value || "").trim()) card.nota = target.value;
      else delete card.nota;
      markTruthEdited(true);
      return;
    }
    if (field === "padre") {
      let pv = parseParentValue(target.value);
      if (card.tipo === "cita") {
        if (pv === null || pv === undefined) pv = "general";
        card.padre = pv;
        if (typeof pv === "number") {
          const cards = (S.truth && S.truth.tarjetas_ui) || [];
          const parent = cards.find((c) => c && Number(c.ident) === pv);
          card.pertenece_a = parent ? [nodeIdForCard(parent)] : [];
        } else {
          card.pertenece_a = [];
        }
      } else {
        card.padre = pv;
      }
      markTruthEdited(true);
      render();
      return;
    }
    if (field === "tipo") {
      card.tipo = target.value;
      if (card.tipo === "cita") {
        if (!Array.isArray(card.pertenece_a)) card.pertenece_a = [];
        if (!card.pertenece_a.length) {
          const pv = parseParentValue(card.padre);
          const cards = (S.truth && S.truth.tarjetas_ui) || [];
          const parentCard = typeof pv === "number" ? cards.find((c) => c && Number(c.ident) === pv) : null;
          if (parentCard) card.pertenece_a = [nodeIdForCard(parentCard)];
        }
        if (card.padre === null || card.padre === undefined || card.padre === "raiz") card.padre = "general";
      } else if (card.padre === "general" && !refsForCard(card).length) {
        card.padre = null;
      }
      markTruthEdited(true);
      render();
      return;
    }
    if (field === "texto") {
      card.texto = target.value;
      const wrap = target.closest("[data-card-wrap]");
      const preview = wrap && wrap.querySelector(".card-title-preview");
      if (preview && !S.expanded.has(ident)) preview.textContent = textoCorto(String(target.value || ""), 160);
      if (document.getElementById("validation-banner")) updateValidationBanner();
      markTruthEdited(true);
      return;
    }
    if (field === "categoria" || field === "categoria_estructura" || field === "anti_tipo" || field === "pagina") {
      const v = String(target.value ?? "");
      if (field === "categoria_estructura" || field === "anti_tipo") {
        if (v.trim()) card[field] = v;
        else delete card[field];
      } else {
        card[field] = v;
      }
      markTruthEdited(true);
      return;
    }
    // Campo genérico de texto/checkbox no listado.
    if (target.type === "checkbox") {
      if (target.checked) card[field] = true;
      else delete card[field];
    } else {
      card[field] = target.value;
    }
    markTruthEdited(true);
  }
  function updateNoteField(target) {
    const note = getNote(target.dataset.noteId);
    if (!note) return;
    const field = target.dataset.noteField;
    note[field] = target.value;
    if (field === "respuesta_humana") {
      const card = target.closest(".note-card");
      const answered = !!String(note.respuesta_humana || "").trim();
      if (card) {
        card.classList.toggle("answered", answered);
        card.classList.toggle("pending", !answered);
        const pill = card.querySelector(".chip");
        if (pill) {
          pill.className = "chip status-pill " + (answered ? "status-validado_humano" : "status-faltan_datos");
          pill.textContent = answered ? "Respondida" : "Pendiente";
        }
      }
    }
    markTruthEdited(true);
  }
  function updateNoteRefField(target) {
    const note = getNote(target.dataset.noteId);
    if (!note) return;
    const key = target.dataset.noteRefField;
    const ref = note.referencia && typeof note.referencia === "object" && !Array.isArray(note.referencia)
      ? { ...note.referencia }
      : {};
    const value = target.value.trim();
    if (value) ref[key] = value;
    else delete ref[key];
    if (Object.keys(ref).length) note.referencia = ref;
    else delete note.referencia;
    markTruthEdited(true);
  }
  function updateNoteRefString(target) {
    const note = getNote(target.dataset.noteId);
    if (!note) return;
    if (target.value.trim()) note.referencia = target.value;
    else delete note.referencia;
    markTruthEdited(true);
  }
  function updateMetaField(target) {
    if (!S.truth) return;
    if (!S.truth.metadatos || typeof S.truth.metadatos !== "object") S.truth.metadatos = {};
    S.truth.metadatos[target.dataset.metaField] = target.value;
    markTruthEdited(true);
  }
  function updateObs(target) {
    if (!S.truth) return;
    S.truth.observaciones = target.value;
    markTruthEdited(true);
  }

  async function activateDevice() {
    const input = document.getElementById("activation-code");
    const err = document.getElementById("auth-error");
    const btn = document.getElementById("activate-btn");
    const code = (input && input.value ? input.value : "").trim();
    if (!code) { if (err) { err.textContent = "Ingresá el código."; err.classList.remove("hidden"); } return; }
    if (btn) btn.disabled = true;
    try {
      const resp = await apiJson("/api/activate", {
        method: "POST", body: JSON.stringify({ code }), headers: {},
      });
      S.token = resp.token;
      S.device = { slot: resp.slot, label: resp.label };
      localStorage.setItem("fenix_mobile_token", S.token);
      writeJsonLocal("fenix_mobile_device", S.device);
      S.online = navigator.onLine !== false;
      await loadPrograms();
      render();
    } catch (e) {
      if (btn) btn.disabled = false;
      if (err) {
        err.textContent = e.status === 0 ? "Sin conexión. Probá de nuevo cuando haya señal." : (e.message === "Código inválido o ya usado" ? "Código inválido o ya usado." : (e.data && e.data.error) || "No se pudo vincular este móvil.");
        err.classList.remove("hidden");
      }
    }
  }

  async function loadPrograms() {
    try {
      const resp = await apiJson("/api/programs");
      S.programs = Array.isArray(resp.programs) ? resp.programs : [];
      if (resp.device) {
        S.device = { ...(S.device || {}), ...resp.device };
        writeJsonLocal("fenix_mobile_device", S.device);
      }
      S.programsLoaded = true;
      writeJsonLocal("fenix_mobile_programs", S.programs);
      S.online = true;
    } catch (e) {
      if (e.status === 401) { logoutDevice(); return; }
      if (!S.programs.length) {
        S.programs = readJsonLocal("fenix_mobile_programs", []) || [];
      }
      if (e.status === 0) S.online = false;
    }
    updateSyncUi();
  }

  async function bootstrap() {
    if (!S.token) { render(); return; }
    if (!S.device) S.device = readJsonLocal("fenix_mobile_device", null);
    S.programs = readJsonLocal("fenix_mobile_programs", []) || [];
    render();
    await loadPrograms();
    if (S.token) render();
    S.booting = false;
  }

  async function openProgram(slug) {
    S.slug = slug;
    S.section = "documento";
    S.expanded = new Set();
    S.notesFilter = "all";
    S.notesCardFilter = null;
    S.modalCardIdent = null;
    S.modalParentIdent = null;
    S.perteneceCardIdent = null;
    S.conflict = null;
    S.pageUrls = new Map();
    S.pageWaiters = new Map();
    S.pageLoading = new Set();
    S.pending = false;
    S.truth = null; S.record = null; S.baseVersion = null;
    const cached = await idbGet(slug);
    if (cached) {
      S.truth = cached.truth;
      S.record = cached.record;
      S.baseVersion = cached.baseVersion;
      S.pending = !!cached.pending;
    }
    render();
    if (S.online) {
      try {
        const resp = await apiJson(`/api/programs/${encodeURIComponent(slug)}`);
        if (cached && cached.pending) {
          if (Number(resp.record.version) > Number(cached.baseVersion)) {
            S.conflict = { record: resp.record };
          } else {
            S.record = resp.record;
            S.baseVersion = resp.record.version;
          }
        } else {
          S.truth = resp.truth;
          S.record = resp.record;
          S.baseVersion = resp.record.version;
          S.pending = false;
          await cacheCurrent();
        }
        const idx = S.programs.findIndex((p) => p.slug === slug);
        if (idx >= 0) {
          S.programs[idx] = { ...S.programs[idx], ...resp.record,
            asignado_a_mi: !!resp.record.asignado_a && resp.record.asignado_a === (S.device && S.device.slot),
            disponible: !resp.record.asignado_a,
          };
          writeJsonLocal("fenix_mobile_programs", S.programs);
        }
      } catch (e) {
        if (e.status === 403) {
          showToast("Este programa está asignado a otro móvil.", "error");
          S.slug = null; render(); return;
        }
        if (!cached) {
          showToast("No se pudo abrir el programa.", "error");
          S.slug = null; render(); return;
        }
      }
    } else if (!cached) {
      showToast("Sin conexión y sin copia local de este programa.", "error");
      S.slug = null; render(); return;
    }
    if (!S.truth || !S.record) {
      S.slug = null; render(); return;
    }
    render();
    if (S.pending && S.online && !S.conflict) scheduleSync(200);
    if (S.online && S.record) prefetchProgramPages(slug, Number(S.record.pages_count || 0));
  }

  async function goPrograms() {
    await persistLocalNow();
    if (S.pending && S.online && S.slug) {
      await syncActive();
    }
    S.slug = null; S.truth = null; S.record = null; S.conflict = null;
    S.notesCardFilter = null;
    S.expanded = new Set();
    S.tabPrograms = "unassigned";
    render();
    if (S.online) {
      await loadPrograms();
      if (S.token && !S.slug) render();
    }
  }

  async function rotateDeviceToken() {
    if (!S.online) {
      showToast("Necesitás conexión para cambiar el código de acceso.", "error");
      return;
    }
    const label = (S.device && S.device.label) || "este móvil";
    const ok = window.confirm(`¿Cambiar el código de acceso de ${label}?\n\nEl código anterior deja de servir de inmediato. Este móvil sigue vinculado en el mismo cupo y conserva sus programas asignados.`);
    if (!ok) return;
    try {
      const resp = await apiJson("/api/me/rotate", { method: "POST", body: JSON.stringify({}) });
      S.token = resp.token;
      localStorage.setItem("fenix_mobile_token", S.token);
      if (resp.device) {
        S.device = { ...(S.device || {}), ...resp.device };
        writeJsonLocal("fenix_mobile_device", S.device);
      }
      showToast("Código de acceso renovado. Este móvil sigue vinculado.", "ok", 3400);
      render();
    } catch (e) {
      if (e.status === 0) {
        S.online = false;
        updateSyncUi();
        showToast("Sin conexión: no se cambió el código.", "error");
      } else if (e.status === 401) {
        logoutDevice();
        showToast("La sesión ya no era válida; vinculá este móvil de nuevo.", "error");
      } else {
        showToast((e.data && e.data.error) || "No se pudo cambiar el código de acceso.", "error");
      }
    }
  }

  async function validateHuman() {
    if (!S.online) { showToast("Necesitás conexión para validar.", "error"); return; }
    if (!S.truth || !S.record) return;
    const label = (S.device && S.device.label) || "este móvil";
    const ok = window.confirm(`¿Marcar como validada por humano?\n\nQueda firmada por ${label} (${S.device ? S.device.slot : ""}) con el contenido actual. Si después editás contenido, vuelve a pedir revalidación.`);
    if (!ok) return;
    try {
      if (S.pending) await syncActive();
      const resp = await apiJson(`/api/programs/${encodeURIComponent(S.slug)}/validate`, {
        method: "POST",
        body: JSON.stringify({ base_version: S.baseVersion }),
      });
      S.record = resp.record;
      S.truth = resp.truth;
      S.baseVersion = resp.record.version;
      S.pending = false;
      await cacheCurrent();
      const idx = S.programs.findIndex((p) => p.slug === S.slug);
      if (idx >= 0) {
        S.programs[idx] = {
          ...S.programs[idx], ...S.record,
          asignado_a_mi: false, disponible: true,
        };
      }
      writeJsonLocal("fenix_mobile_programs", S.programs);
      showToast("Plantilla validada por humano ✓ · asignación liberada", "ok", 3600);
      render();
    } catch (e) {
      if (e.status === 409) {
        S.conflict = { record: e.data.record || {} };
        render();
        showToast("La plantilla cambió en la nube; resolvé el conflicto antes de validar.", "error");
      } else if (e.status === 0) {
        S.online = false; updateSyncUi();
        showToast("Sin conexión: no se pudo validar.", "error");
      } else {
        showToast((e.data && e.data.error) || "No se pudo validar.", "error");
      }
    }
  }

  /* ---------------- event handling ---------------- */
  async function handleAction(action, el) {
    if (!action) return;
    switch (action) {
      case "activate": await activateDevice(); break;
      case "set-prog-tab":
        S.tabPrograms = el.dataset.tab || "unassigned"; render(); break;
      case "open-program":
        if (el.dataset.slug) await openProgram(el.dataset.slug);
        break;
      case "go-programs": await goPrograms(); break;
      case "set-section":
        S.section = el.dataset.section || "documento";
        if (S.section === "notas") {
          S.notesFilter = S.notesFilter || "all";
          S.notesCardFilter = null;
        }
        render();
        break;
      case "set-note-filter":
        S.notesFilter = el.dataset.filter || "all"; render(); break;
      case "show-card-notes": {
        S.section = "notas";
        S.notesCardFilter = String(el.dataset.ident || "");
        S.notesFilter = "all";
        render();
        break;
      }
      case "clear-notes-card-filter":
        S.notesCardFilter = null;
        render();
        break;
      case "open-pertenece":
        openPerteneceModal(String(el.dataset.ident || ""));
        break;
      case "toggle-pertenece-node": {
        const ident = String(el.dataset.ident || "");
        const card = getCard(ident);
        if (!card) break;
        const nodeId = String(el.dataset.nodeId || "");
        const refs = refsForCard(card);
        const nextRefs = refs.includes(nodeId) ? refs.filter((r) => r !== nodeId) : [...refs, nodeId];
        card.pertenece_a = nextRefs;
        const cards = (S.truth && S.truth.tarjetas_ui) || [];
        const firstNode = nextRefs.length
          ? cards.find((c) => c && c.tipo !== "cita" && nodeIdForCard(c) === nextRefs[0])
          : null;
        card.padre = firstNode ? firstNode.ident : "general";
        markTruthEdited(true);
        render();
        openPerteneceModal(ident);
        break;
      }
      case "pertenece-general": {
        const ident = String(el.dataset.ident || "");
        const card = getCard(ident);
        if (!card) break;
        card.pertenece_a = [];
        card.padre = "general";
        markTruthEdited(true);
        render();
        openPerteneceModal(ident);
        break;
      }
      case "move-card": {
        const ident = String(el.dataset.ident || "");
        const dir = Number(el.dataset.dir || 0);
        const cards = S.truth && S.truth.tarjetas_ui;
        if (!Array.isArray(cards) || !dir) break;
        const idx = cards.findIndex((c) => String(c.ident) === ident);
        const target = idx + dir;
        if (idx < 0 || target < 0 || target >= cards.length) {
          showToast(dir < 0 ? "Ya está al principio." : "Ya está al final.");
          break;
        }
        [cards[idx], cards[target]] = [cards[target], cards[idx]];
        markTruthEdited(true);
        render();
        break;
      }
      case "toggle-card": {
        const ident = String(el.dataset.ident || "");
        if (S.expanded.has(ident)) S.expanded.delete(ident); else S.expanded.add(ident);
        const wrap = el.closest("[data-card-wrap]");
        const card = getCard(ident);
        if (wrap && card) wrap.outerHTML = renderCardHtml(card);
        else render();
        break;
      }
      case "toggle-review": {
        const ident = String(el.dataset.ident || "");
        const card = getCard(ident);
        if (!card) break;
        card.revisada = !card.revisada;
        markTruthEdited(false);
        const wrap = el.closest("[data-card-wrap]");
        if (wrap) {
          wrap.classList.toggle("reviewed", !!card.revisada);
          el.classList.toggle("on", !!card.revisada);
          el.textContent = card.revisada ? "✓ Revisada" : "○ Marcar revisada";
        }
        updateSyncUi();
        break;
      }
      case "delete-card": {
        const ident = String(el.dataset.ident || "");
        const card = getCard(ident);
        if (!card) break;
        if (!window.confirm("¿Borrar esta tarjeta de la plantilla?")) break;
        S.truth.tarjetas_ui = (S.truth.tarjetas_ui || []).filter((c) => String(c.ident) !== ident);
        S.expanded.delete(ident);
        if (S.notesCardFilter === ident) S.notesCardFilter = null;
        markTruthEdited(true);
        render();
        break;
      }
      case "add-card": openAddCardModal(el.dataset.page || "1", null); break;
      case "add-child-card":
        openAddCardModal(el.dataset.page || "1", el.dataset.ident || null);
        break;
      case "save-new-card": {
        const overlay = S.modal;
        if (!overlay) break;
        const type = overlay.querySelector("#new-card-type").value;
        const text = overlay.querySelector("#new-card-text").value.trim();
        if (!text) { showToast("Escribí el texto de la tarjeta.", "error"); break; }
        let parent = parseParentValue(overlay.querySelector("#new-card-parent").value);
        const defs = CARD_TYPES.find((x) => x[0] === type) || ["nodo", "", "nodo", ""];
        const ident = nextCardIdent();
        const cards = Array.isArray(S.truth.tarjetas_ui) ? S.truth.tarjetas_ui : [];
        const ids = cards.map((c) => c.id);
        const id = "n" + nextNumericSuffix("n", ids);
        const card = {
          ident, id, tipo: type,
          texto: text,
          categoria: defs[2] || "",
          categoria_estructura: defs[3] || "",
          pagina: S.modalPage === "sin-pagina" ? "" : String(S.modalPage || "1"),
          revisada: false,
        };
        if (type === "cita") {
          let refs = [];
          if (typeof parent === "number") {
            const parentCard = cards.find((c) => c && Number(c.ident) === parent);
            if (parentCard) {
              refs = [nodeIdForCard(parentCard)];
              parent = parentCard.ident;
            } else {
              parent = "general";
            }
          } else {
            parent = "general";
          }
          card.pertenece_a = refs;
        }
        if (parent !== null && parent !== undefined) card.padre = parent;
        if (!Array.isArray(S.truth.tarjetas_ui)) S.truth.tarjetas_ui = [];
        S.truth.tarjetas_ui.push(card);
        closeModal();
        markTruthEdited(true);
        render();
        showToast("Tarjeta agregada.");
        break;
      }
      case "add-note": openAddNoteModal(null); break;
      case "add-note-card": openAddNoteModal(el.dataset.ident || null); break;
      case "delete-note": {
        const noteId = String(el.dataset.noteId || "");
        const notes = (S.truth && S.truth.notas) || [];
        const idx = notes.findIndex((n) => String(n.id) === noteId);
        if (idx < 0) break;
        if (!window.confirm("¿Borrar esta nota de la plantilla?")) break;
        notes.splice(idx, 1);
        S.truth.notas = notes;
        markTruthEdited(true);
        render();
        showToast("Nota borrada.");
        break;
      }
      case "save-new-note": {
        const overlay = S.modal;
        if (!overlay) break;
        const tipo = overlay.querySelector("#new-note-tipo").value.trim() || "otro";
        const queVi = overlay.querySelector("#new-note-quevi").value.trim();
        const motivo = overlay.querySelector("#new-note-motivo").value.trim();
        const demanda = overlay.querySelector("#new-note-demanda").value.trim();
        if (!queVi && !motivo && !demanda) { showToast("Completá al menos un campo de la nota.", "error"); break; }
        const notes = Array.isArray(S.truth.notas) ? S.truth.notas : [];
        const nid = "nota-" + nextNumericSuffix("nota-", notes.map((n) => n.id));
        const note = {
          id: nid, tipo, que_vi: queVi, motivo, contenido_demandado: demanda,
          respuesta_humana: "",
        };
        const fromCard = S.modalCardIdent;
        if (fromCard) {
          const card = getCard(fromCard);
          if (card) {
            note.referencia = {
              tarjeta_id: card.id || "t" + card.ident,
              texto: String(card.texto || "").slice(0, 180),
            };
            const effectivePage = cardPageStart(card);
            if (effectivePage !== null) note.referencia.pagina = String(effectivePage);
          }
        } else {
          const refTexto = overlay.querySelector("#new-note-ref-texto") ? overlay.querySelector("#new-note-ref-texto").value.trim() : "";
          const refPagina = overlay.querySelector("#new-note-ref-pagina") ? overlay.querySelector("#new-note-ref-pagina").value.trim() : "";
          if (refTexto || refPagina) {
            note.referencia = {};
            if (refTexto) note.referencia.texto = refTexto;
            if (refPagina) note.referencia.pagina = refPagina;
          }
        }
        if (!Array.isArray(S.truth.notas)) S.truth.notas = [];
        S.truth.notas.push(note);
        closeModal();
        S.modalCardIdent = null;
        S.section = "notas";
        S.notesCardFilter = fromCard ? String(fromCard) : null;
        S.notesFilter = "all";
        markTruthEdited(true);
        render();
        showToast("Nota agregada.");
        break;
      }
      case "open-viewer": openViewer(Number(el.dataset.page || 1)); break;
      case "close-viewer": closeViewer(); break;
      case "viewer-zoom": adjustViewerZoom(Number(el.dataset.delta || 0)); break;
      case "close-modal": closeModal(); break;
      case "validate-human": await validateHuman(); break;
      case "rotate-token": await rotateDeviceToken(); break;
      case "conflict-reload":
        if (!S.slug) break;
        try {
          const resp = await apiJson(`/api/programs/${encodeURIComponent(S.slug)}`);
          S.truth = resp.truth;
          S.record = resp.record;
          S.baseVersion = resp.record.version;
          S.pending = false;
          S.conflict = null;
          await cacheCurrent();
          updateSyncUi();
          render();
          showToast("Se recargó la versión de la nube.");
        } catch (e) { showToast("No se pudo recargar la nube.", "error"); }
        break;
      case "conflict-keep":
        if (!S.conflict) break;
        S.baseVersion = S.conflict.record.version;
        S.conflict = null;
        S.pending = true;
        updateSyncUi();
        syncActive();
        break;
      default: break;
    }
  }

  document.addEventListener("click", async (event) => {
    const actionEl = event.target.closest("[data-action]");
    if (!actionEl) {
      if (event.target.id === "modal") { closeModal(); }
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    try { await handleAction(actionEl.dataset.action, actionEl); }
    catch (err) { showToast(err && err.message ? err.message : "Error inesperado", "error"); }
  });

  document.addEventListener("input", (event) => {
    const t = event.target;
    if (!(t instanceof Element)) return;
    if (t.matches("textarea[data-card-field], input[data-card-field]")) {
      if (t.type !== "checkbox" && t.tagName !== "SELECT") updateCardField(t);
    } else if (t.matches("textarea[data-note-field], input[data-note-field]")) {
      updateNoteField(t);
    } else if (t.matches("[data-note-ref-field]")) {
      updateNoteRefField(t);
    } else if (t.matches("[data-note-ref-string]")) {
      updateNoteRefString(t);
    } else if (t.matches("[data-meta-field]")) {
      updateMetaField(t);
    } else if (t.matches("[data-obs]")) {
      updateObs(t);
    }
  });

  document.addEventListener("change", (event) => {
    const t = event.target;
    if (!(t instanceof Element)) return;
    if (t.matches("select[data-card-field], input[type=checkbox][data-card-field]")) {
      updateCardField(t);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target && event.target.id === "activation-code") {
      event.preventDefault();
      activateDevice();
    }
  });

  window.addEventListener("online", () => {
    S.online = true;
    updateSyncUi();
    if (S.token) {
      if (S.slug && S.pending && !S.conflict) scheduleSync(250);
      else if (!S.slug) loadPrograms().then(() => { if (S.token && !S.slug) render(); });
    }
  });
  window.addEventListener("offline", () => {
    S.online = false;
    updateSyncUi();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (S.token && S.slug && S.pending && S.online && !S.conflict) scheduleSync(400);
      else if (S.token && !S.slug && S.online) loadPrograms().then(() => { if (S.token && !S.slug) render(); });
    } else if (S.slug) {
      persistLocalNow();
    }
  });

  window.addEventListener("resize", syncViewportInsets);
  window.addEventListener("orientationchange", () => setTimeout(syncViewportInsets, 250));
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", syncViewportInsets);
    window.visualViewport.addEventListener("scroll", syncViewportInsets);
  }
  syncViewportInsets();

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  bootstrap();
})();
