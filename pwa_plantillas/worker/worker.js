/* Fénix Académico · backend de plantillas para revisión móvil.
 *
 * Cloudflare Worker + un Durable Object SQLite ("FenixDO") que guarda de forma
 * atómica el índice, las verdades, las páginas renderizadas y los dispositivos.
 * Dos móviles autorizados (movil-1 / movil-2), asignación exclusiva por
 * programa desde el primer cambio hasta completar la validación humana.
 *
 * Los secretos no viajan al navegador: ADMIN_TOKEN_HASH se inyecta como
 * binding plain_text al desplegar y sólo se guarda el SHA-256 de cada token
 * de dispositivo. El frontend y el CLI son la única puerta de edición.
 */
const ASSETS = __ASSETS_JSON__;
const SLOTS = ["movil-1", "movil-2"];
const SOURCE_KEYS = [
  "documento",
  "proyecto",
  "metadatos",
  "formato",
  "observaciones",
  "notas",
  "tarjetas_ui",
];
const SLUG_RE = /^[a-z0-9][a-z0-9-]{0,100}$/;
const MAX_JSON_CHARS = 15_000_000;
const MAX_IMAGE_BYTES = 1_900_000; // margen bajo el límite de fila SQLite
const MAX_TRUTH_BYTES = 1_900_000;

function nowIso() {
  return new Date().toISOString();
}

function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      ...extraHeaders,
    },
  });
}

function fail(message, status = 400, extra = {}) {
  return json({ error: message, ...extra }, status);
}

function plainText(message, status = 404) {
  return new Response(message, {
    status,
    headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
  });
}

function bearer(request) {
  const h = request.headers.get("authorization") || "";
  const m = /^Bearer\s+(.+)$/i.exec(h.trim());
  return m ? m[1].trim() : "";
}

function sanitizeLabel(value) {
  const s = String(value ?? "").replace(/\s+/g, " ").trim().slice(0, 70);
  return s || "Móvil";
}

async function sha256hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function randomHex(bytes = 32) {
  const a = new Uint8Array(bytes);
  crypto.getRandomValues(a);
  return [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function randomCode(length = 8) {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const a = new Uint8Array(length);
  crypto.getRandomValues(a);
  return [...a].map((b) => alphabet[b % alphabet.length]).join("");
}

function stableStringify(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map((v) => stableStringify(v)).join(",") + "]";
  const keys = Object.keys(value).sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + stableStringify(value[k])).join(",") + "}";
}

function sourcePayload(truth) {
  const out = {};
  for (const key of SOURCE_KEYS) {
    if (Object.prototype.hasOwnProperty.call(truth, key)) out[key] = truth[key];
  }
  if (Array.isArray(out.tarjetas_ui)) {
    out.tarjetas_ui = out.tarjetas_ui.map((t) => {
      if (t && typeof t === "object" && !Array.isArray(t)) {
        const c = { ...t };
        delete c.revisada;
        return c;
      }
      return t;
    });
  }
  return out;
}

async function sourceHash(truth) {
  return sha256hex(stableStringify(sourcePayload(truth)));
}

function textoLimpio(value) {
  return String(value ?? "").trim();
}

function datoUtil(value) {
  const s = textoLimpio(value);
  return s && s.toLowerCase() !== "no informado" ? s : "";
}

function baseValidacion(origen = "legado") {
  return {
    origen: origen === "ia" || origen === "humano" || origen === "legado" ? origen : "legado",
    validado_por_humano: false,
    fecha_validacion: null,
    firma: null,
    firma_version: 1,
    validado_por: null,
    modelo_generador: "",
    fecha_generacion: "",
    requiere_revalidacion: false,
  };
}

function leerValidacion(raw) {
  const base = baseValidacion(raw && raw.origen);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return base;
  return { ...base, ...raw, origen: base.origen, firma_version: 1 };
}

function invalidarValidacion(oldVal) {
  return {
    ...oldVal,
    validado_por_humano: false,
    fecha_validacion: null,
    firma: null,
    validado_por: null,
    requiere_revalidacion: true,
  };
}

function computeState(truth) {
  const val = leerValidacion(truth.validacion);
  const firmado = !!val.validado_por_humano && !val.requiere_revalidacion;
  if (firmado) return { estado: "validado_humano", etiqueta: "VALIDADO POR HUMANO", validado: true };
  if (val.origen === "ia") {
    return {
      estado: "ia_pendiente",
      etiqueta: val.requiere_revalidacion || val.validado_por_humano
        ? "IA · CAMBIÓ TRAS VALIDAR · REVISAR"
        : "IA · PENDIENTE DE REVISIÓN",
      validado: false,
    };
  }
  return {
    estado: "faltan_datos",
    etiqueta: val.requiere_revalidacion || val.validado_por_humano
      ? "CAMBIÓ TRAS VALIDAR · REVALIDAR"
      : "FALTAN DATOS · SIN VALIDAR",
    validado: false,
  };
}

function statsFromTruth(truth) {
  const tarjetas = Array.isArray(truth.tarjetas_ui) ? truth.tarjetas_ui : [];
  const notas = Array.isArray(truth.notas) ? truth.notas : [];
  const revisadas = tarjetas.filter((t) => t && t.revisada === true).length;
  const meta = truth.metadatos && typeof truth.metadatos === "object" ? truth.metadatos : {};
  const state = computeState(truth);
  const val = leerValidacion(truth.validacion);
  const catedra = textoLimpio(meta.catedra);
  const documento = textoLimpio(truth.documento);
  return {
    titulo: datoUtil(catedra) || datoUtil(documento) || catedra || documento,
    catedra,
    institucion: textoLimpio(meta.institucion),
    anio: textoLimpio(meta.anio),
    tipo_documento: textoLimpio(meta.tipo_documento),
    documento,
    estado: state.estado,
    etiqueta: state.etiqueta,
    origen: val.origen,
    validado: state.validado,
    validado_por: val.validado_por || null,
    validado_fecha: val.fecha_validacion || null,
    tarjetas_total: tarjetas.length,
    revisadas,
    notas_total: notas.length,
    notas_respondidas: notas.filter((n) => n && String(n.respuesta_humana || "").trim()).length,
  };
}

function buildRecord(slug, truth, hash, prev = {}) {
  const stats = statsFromTruth(truth);
  const now = nowIso();
  return {
    slug,
    ...stats,
    source_hash: hash,
    version: prev.version || 1,
    pages_count: prev.pages_count || 0,
    publicado: prev.publicado === true,
    seed_hash: prev.seed_hash || null,
    seed_version: prev.seed_version || null,
    asignado_a: prev.asignado_a || null,
    asignado_label: prev.asignado_label || null,
    asignado_fecha: prev.asignado_fecha || null,
    creado: prev.creado || now,
    actualizado: now,
  };
}

function validTruthShape(truth) {
  return (
    truth &&
    typeof truth === "object" &&
    !Array.isArray(truth) &&
    Array.isArray(truth.tarjetas_ui)
  );
}

function textByteLength(value) {
  return new TextEncoder().encode(value).byteLength;
}

function toArrayBuffer(value) {
  if (value instanceof ArrayBuffer) return value;
  if (ArrayBuffer.isView(value)) {
    return value.buffer.slice(value.byteOffset, value.byteOffset + value.byteLength);
  }
  if (Array.isArray(value)) return new Uint8Array(value).buffer;
  if (value === null || value === undefined) return new ArrayBuffer(0);
  return new TextEncoder().encode(String(value)).buffer;
}

async function readJson(request, maxChars = MAX_JSON_CHARS) {
  const text = await request.text();
  if (text.length > maxChars) throw new Error("payload_demasiado_grande");
  let data;
  try {
    data = JSON.parse(text);
  } catch (_) {
    throw new Error("json_invalido");
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("json_invalido");
  return data;
}

/* ------------------------------------------------------------------------- */
/* Durable Object: fuente de verdad secuencial y atómica para los dos móviles */
/* ------------------------------------------------------------------------- */

export class FenixDO {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.sql = ctx.storage.sql;
    this.sql.exec(
      "CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)"
    );
    this.sql.exec(
      "CREATE TABLE IF NOT EXISTS pages (" +
        "slug TEXT NOT NULL, n INTEGER NOT NULL, ct TEXT NOT NULL, body BLOB NOT NULL, " +
        "PRIMARY KEY (slug, n))"
    );
    // Bandeja de ingesta desde la PWA local: SOLO texto plano/JSON pequeño, nunca
    // el archivo original. Si la compu está apagada, los paquetes quedan acá
    // (almacenamiento SQLite del Durable Object, sin costo extra) hasta que el
    // poller de la compu los retira y confirma con ack.
    this.sql.exec(
      "CREATE TABLE IF NOT EXISTS ingesta (" +
        "id TEXT PRIMARY KEY, creado TEXT NOT NULL, estado TEXT NOT NULL, " +
        "resumen TEXT NOT NULL, payload TEXT NOT NULL)"
    );
  }

  /* ---- almacenamiento sincrónico ---- */
  kvGet(key) {
    const rows = [...this.sql.exec("SELECT v FROM kv WHERE k = ?", key)];
    if (!rows.length) return null;
    try {
      return JSON.parse(rows[0].v);
    } catch (_) {
      return null;
    }
  }

  kvPut(key, value) {
    this.sql.exec(
      "INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)",
      key,
      JSON.stringify(value)
    );
  }

  kvDel(key) {
    this.sql.exec("DELETE FROM kv WHERE k = ?", key);
  }

  getIndex() {
    const raw = this.kvGet("index:programs");
    return Array.isArray(raw) ? raw : [];
  }

  putIndex(records) {
    this.kvPut("index:programs", records);
  }

  upsertRecord(record) {
    const index = this.getIndex();
    const i = index.findIndex((r) => r.slug === record.slug);
    if (i >= 0) index[i] = record;
    else index.push(record);
    this.putIndex(index);
  }

  getRecord(slug) {
    if (!SLUG_RE.test(slug)) return null;
    return this.kvGet(`program:${slug}`);
  }

  putProgram(slug, record, truth) {
    this.kvPut(`truth:${slug}`, truth);
    this.kvPut(`program:${slug}`, record);
    this.upsertRecord(record);
  }

  deleteProgram(slug) {
    this.kvDel(`truth:${slug}`);
    this.kvDel(`program:${slug}`);
    this.sql.exec("DELETE FROM pages WHERE slug = ?", slug);
    this.putIndex(this.getIndex().filter((r) => r.slug !== slug));
  }

  putPage(slug, n, ct, buf) {
    this.sql.exec(
      "INSERT OR REPLACE INTO pages (slug, n, ct, body) VALUES (?, ?, ?, ?)",
      slug,
      n,
      ct,
      buf
    );
  }

  getPage(slug, n) {
    const rows = [...this.sql.exec("SELECT ct, body FROM pages WHERE slug = ? AND n = ?", slug, n)];
    return rows.length ? rows[0] : null;
  }

  /* ---- autenticación ---- */
  async isAdmin(request) {
    const token = bearer(request);
    if (!token) return false;
    const expected = String(this.env.ADMIN_TOKEN_HASH || "");
    if (!expected) return false;
    return (await sha256hex(token)) === expected;
  }

  async authDevice(request) {
    const token = bearer(request);
    if (!token) return null;
    const hash = await sha256hex(token);
    for (const slot of SLOTS) {
      const dev = this.kvGet(`device:${slot}`);
      if (dev && dev.token_hash === hash) return dev;
    }
    return null;
  }

  /* ---- activación de dispositivos ---- */
  async handleActivate(request) {
    let body;
    try {
      body = await readJson(request, 200_000);
    } catch (_) {
      return fail("Solicitud inválida", 400);
    }
    const code = String(body.code || "").trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (!code) return fail("Ingresá el código de vinculación", 400);
    const first = this.kvGet(`activation:${code}`);
    if (!first) return fail("Código inválido o ya usado", 404);
    // Los códigos nuevos no vencen (expires_at null). Se conserva el chequeo
    // sólo para códigos viejos que hubieran quedado con vencimiento.
    if (first.expires_at && Date.parse(first.expires_at) < Date.now()) {
      this.kvDel(`activation:${code}`);
      return fail("El código venció; pedí uno nuevo", 410);
    }
    if (!SLOTS.includes(first.slot)) return fail("Cupo de móvil inválido", 400);
    if (this.kvGet(`device:${first.slot}`)) return fail("Ese cupo de móvil ya está ocupado", 409);
    const token = randomHex(32);
    const tokenHash = await sha256hex(token);
    // Releer después del await: el código es de un solo uso y el cupo es único.
    const act = this.kvGet(`activation:${code}`);
    if (!act) return fail("Código inválido o ya usado", 404);
    if (act.expires_at && Date.parse(act.expires_at) < Date.now()) {
      this.kvDel(`activation:${code}`);
      return fail("El código venció; pedí uno nuevo", 410);
    }
    if (!SLOTS.includes(act.slot)) return fail("Cupo de móvil inválido", 400);
    if (this.kvGet(`device:${act.slot}`)) return fail("Ese cupo de móvil ya está ocupado", 409);
    const device = {
      slot: act.slot,
      label: sanitizeLabel(act.label),
      token_hash: tokenHash,
      activated_at: nowIso(),
      last_seen: nowIso(),
    };
    this.kvPut(`device:${device.slot}`, device);
    this.kvDel(`activation:${code}`);
    return json({ ok: true, token, slot: device.slot, label: device.label });
  }

  /* ---- bandeja de ingesta de la PWA local (texto plano, sin originales) ---- */
  async handleIngesta(request) {
    let body;
    try {
      body = await readJson(request, 1_300_000);
    } catch (e) {
      const msg = String(e && e.message ? e.message : "Solicitud inválida");
      if (msg === "payload_demasiado_grande") {
        return fail("El texto plano supera el máximo de la bandeja (1,3 MB de caracteres)", 413);
      }
      return fail("Solicitud inválida", 400);
    }
    let serialized;
    try {
      serialized = JSON.stringify(body);
    } catch (_) {
      return fail("Paquete no serializable", 400);
    }
    if (textByteLength(serialized) > 1_500_000) {
      return fail("El paquete de texto plano supera 1,5 MB; dividí el material o reducí páginas", 413);
    }
    // Defensa explícita: la PWA local manda texto/JSON; nunca binarios ni base64
    // de documentos originales. Si aparece un campo de archivo, se rechaza.
    if (
      Object.prototype.hasOwnProperty.call(body, "archivo") ||
      Object.prototype.hasOwnProperty.call(body, "original_base64") ||
      Object.prototype.hasOwnProperty.call(body, "pdf_base64")
    ) {
      return fail("La bandeja sólo acepta texto plano, no documentos originales", 400);
    }
    const rowCount = [...this.sql.exec("SELECT COUNT(*) AS n FROM ingesta WHERE estado = 'pendiente'")];
    const pendientes = Number(rowCount.length ? rowCount[0].n : 0);
    if (pendientes >= 100) {
      return fail("La bandeja de ingesta está llena; reintentá más tarde", 429);
    }
    const programa = body.programa && typeof body.programa === "object" ? body.programa : {};
    const paginas = Array.isArray(programa.paginas) ? programa.paginas : [];
    const texto = String(programa.texto_plano || "");
    const palabras = texto.trim() ? texto.trim().split(/\s+/).length : 0;
    const materiales = Array.isArray(body.materiales) ? body.materiales : [];
    const pistas = programa.pistas && typeof programa.pistas === "object" ? programa.pistas : {};
    const estructura = pistas.estructura && typeof pistas.estructura === "object" ? pistas.estructura : {};
    const bibliografia = pistas.bibliografia && typeof pistas.bibliografia === "object" ? pistas.bibliografia : {};
    const resumen = {
      programa: String(programa.nombre_archivo || "programa"),
      paginas: paginas.length,
      palabras,
      materiales: materiales.length,
      contenedores: Array.isArray(estructura.contenedores) ? estructura.contenedores.length : 0,
      bibliografias: Array.isArray(bibliografia.tipos) ? bibliografia.tipos.length : 0,
    };
    const id = "ing_" + Date.now().toString(36) + "_" + randomHex(4);
    const creado = nowIso();
    this.sql.exec(
      "INSERT INTO ingesta (id, creado, estado, resumen, payload) VALUES (?, ?, ?, ?, ?)",
      id,
      creado,
      "pendiente",
      JSON.stringify(resumen),
      serialized
    );
    return json({
      ok: true,
      id,
      estado: "pendiente",
      destino: "bandeja_nube",
      creado,
      bytes: textByteLength(serialized),
      resumen,
      mensaje: "Recibido en la bandeja de texto plano. Si la compu está encendida se retira automáticamente; si no, queda guardado en la nube para cuando vuelva.",
    });
  }

  /* ---- administración (compu) ---- */
  async handleAdmin(request, url) {
    if (!(await this.isAdmin(request))) return fail("No autorizado", 401);
    const path = url.pathname;
    if (path === "/api/admin/ingesta/pendientes" && request.method === "GET") {
      const rows = [...this.sql.exec(
        "SELECT id, creado, estado, resumen FROM ingesta WHERE estado = 'pendiente' ORDER BY creado LIMIT 20"
      )];
      const pendientes = rows.map((r) => ({
        id: r.id,
        creado: r.creado,
        estado: r.estado,
        resumen: (() => {
          try { return JSON.parse(r.resumen); } catch (_) { return {}; }
        })(),
      }));
      return json({ pendientes, total: pendientes.length });
    }
    const ingestMatch = /^\/api\/admin\/ingesta\/([a-z0-9_]+)(?:\/(ack))?$/.exec(path);
    if (ingestMatch) {
      const id = ingestMatch[1];
      const sub = ingestMatch[2] || "";
      if (!sub && request.method === "GET") {
        const rows = [...this.sql.exec(
          "SELECT id, creado, estado, resumen, payload FROM ingesta WHERE id = ?",
          id
        )];
        if (!rows.length) return fail("Ingesta inexistente", 404);
        const r = rows[0];
        let payload = null;
        try { payload = JSON.parse(r.payload); } catch (_) { payload = null; }
        let resumen = {};
        try { resumen = JSON.parse(r.resumen); } catch (_) { resumen = {}; }
        return json({ id: r.id, creado: r.creado, estado: r.estado, resumen, payload });
      }
      if (sub === "ack" && request.method === "POST") {
        const rows = [...this.sql.exec("SELECT id FROM ingesta WHERE id = ?", id)];
        if (!rows.length) return fail("Ingesta inexistente", 404);
        this.sql.exec("DELETE FROM ingesta WHERE id = ?", id);
        return json({ ok: true, id, eliminado_en_nube: true });
      }
      return fail("No encontrado", 404);
    }
    if (path === "/api/admin/devices" && request.method === "GET") {
      const slots = {};
      for (const slot of SLOTS) {
        const d = this.kvGet(`device:${slot}`);
        slots[slot] = d
          ? {
              slot,
              label: d.label,
              activated_at: d.activated_at,
              last_seen: d.last_seen,
              rotated_at: d.rotated_at || null,
            }
          : null;
      }
      return json({ slots });
    }
    if (path === "/api/admin/activation-codes" && request.method === "POST") {
      let body;
      try {
        body = await readJson(request, 100_000);
      } catch (_) {
        return fail("Solicitud inválida", 400);
      }
      const slot = String(body.slot || "");
      if (!SLOTS.includes(slot)) return fail("slot inválido (movil-1 o movil-2)", 400);
      if (this.kvGet(`device:${slot}`)) return fail("Ese cupo ya está activado; revocalo primero", 409);
      const code = randomCode(8);
      const label = sanitizeLabel(body.label);
      const created = nowIso();
      // Un código nuevo invalida cualquier código anterior pendiente del mismo cupo.
      // Los códigos de vinculación son de un solo uso y NO vencen por tiempo:
      // quedan vigentes hasta que se usan o se reemplazan por otro código.
      const index = this.kvGet("index:activation-codes") || [];
      for (const old of Array.isArray(index) ? index : []) {
        const rec = this.kvGet(`activation:${old}`);
        if (rec && rec.slot === slot) this.kvDel(`activation:${old}`);
      }
      this.kvPut(`activation:${code}`, {
        slot,
        label,
        created_at: created,
        expires_at: null,
        sin_vencimiento: true,
      });
      const codes = (Array.isArray(index) ? index : []).filter((c) => {
        const rec = this.kvGet(`activation:${c}`);
        return Boolean(rec) && (!rec.expires_at || Date.parse(rec.expires_at) >= Date.now());
      });
      codes.push(code);
      this.kvPut("index:activation-codes", codes.slice(-20));
      return json({
        ok: true,
        code,
        slot,
        label,
        created_at: created,
        expires_at: null,
        sin_vencimiento: true,
      });
    }
    if (path === "/api/admin/revoke" && request.method === "POST") {
      let body;
      try {
        body = await readJson(request, 100_000);
      } catch (_) {
        return fail("Solicitud inválida", 400);
      }
      const slot = String(body.slot || "");
      if (!SLOTS.includes(slot)) return fail("slot inválido", 400);
      this.kvDel(`device:${slot}`);
      let liberados = 0;
      if (body.liberar_programas === true) {
        const index = this.getIndex();
        for (let i = 0; i < index.length; i += 1) {
          const rec = index[i];
          if (rec.asignado_a === slot) {
            const next = { ...rec, asignado_a: null, asignado_label: null, asignado_fecha: null, actualizado: nowIso() };
            this.kvPut(`program:${rec.slug}`, next);
            index[i] = next;
            liberados += 1;
          }
        }
        this.putIndex(index);
      }
      return json({ ok: true, slot, liberados });
    }
    if (path === "/api/admin/programs" && request.method === "GET") {
      return json({ programs: this.getIndex() });
    }
    const m = /^\/api\/admin\/programs\/([a-z0-9-]+)(?:\/(.*))?$/.exec(path);
    if (!m) return fail("No encontrado", 404);
    const slug = m[1];
    const sub = m[2] || "";
    if (!SLUG_RE.test(slug)) return fail("slug inválido", 400);

    if (!sub && request.method === "GET") {
      const record = this.getRecord(slug);
      if (!record) return fail("Programa inexistente", 404);
      const truth = this.kvGet(`truth:${slug}`);
      return json({ record, truth });
    }
    if (!sub && request.method === "PUT") {
      let body;
      try {
        body = await readJson(request, MAX_JSON_CHARS);
      } catch (e) {
        return fail(String(e.message || "Solicitud inválida"), 400);
      }
      if (!validTruthShape(body.truth)) return fail("truth inválida", 400);
      const truth = body.truth;
      let serialized;
      try {
        serialized = JSON.stringify(truth);
      } catch (_) {
        return fail("truth no serializable", 400);
      }
      if (textByteLength(serialized) > MAX_TRUTH_BYTES) {
        return fail("truth demasiado grande para el almacenamiento", 413);
      }
      const newHash = await sourceHash(truth);
      // Desde acá hasta terminar: todo sincrónico (atómico dentro del DO).
      const prev = this.getRecord(slug);
      if (prev && !body.force) return fail("ya_existe", 409, { record: prev });
      const now = nowIso();
      const version = prev ? (Number(prev.version) || 0) + 1 : 1;
      const base = {
        version,
        pages_count: 0,
        publicado: false,
        creado: prev ? prev.creado : now,
        seed_hash: newHash,
        seed_version: version,
        asignado_a: null,
        asignado_label: null,
        asignado_fecha: null,
      };
      const record = buildRecord(slug, truth, newHash, base);
      record.creado = base.creado;
      record.actualizado = now;
      this.sql.exec("DELETE FROM pages WHERE slug = ?", slug);
      this.putProgram(slug, record, truth);
      return json({ ok: true, record });
    }
    if (!sub && request.method === "DELETE") {
      const prev = this.getRecord(slug);
      if (!prev) return fail("Programa inexistente", 404);
      this.deleteProgram(slug);
      return json({ ok: true, deleted: slug });
    }
    if (sub === "finalize" && request.method === "POST") {
      let body = {};
      try {
        body = await readJson(request, 100_000);
      } catch (_) {
        body = {};
      }
      const record = this.getRecord(slug);
      if (!record) return fail("Programa inexistente", 404);
      const truth = this.kvGet(`truth:${slug}`);
      if (!truth) return fail("Falta truth", 409);
      const count = Math.max(0, Math.floor(Number(body.pages_count ?? record.pages_count ?? 0) || 0));
      const prev = { ...record, pages_count: count, publicado: true, version: Number(record.version) || 1 };
      const next = buildRecord(slug, truth, record.source_hash || "", prev);
      next.creado = record.creado;
      next.publicado = true;
      next.asignado_a = record.asignado_a || null;
      next.asignado_label = record.asignado_label || null;
      next.asignado_fecha = record.asignado_fecha || null;
      next.seed_hash = record.seed_hash || record.source_hash || "";
      next.seed_version = record.seed_version || 1;
      next.actualizado = nowIso();
      this.sql.exec("DELETE FROM pages WHERE slug = ? AND n > ?", slug, count);
      this.putProgram(slug, next, truth);
      return json({ ok: true, record: next });
    }
    const pm = /^pages\/(\d{1,4})$/.exec(sub);
    if (pm && request.method === "PUT") {
      const n = Number(pm[1]);
      if (n < 1 || n > 5000) return fail("número de página inválido", 400);
      const ct = (request.headers.get("content-type") || "image/jpeg").split(";")[0].trim().toLowerCase();
      if (!/^image\/(jpeg|png|webp|avif)$/.test(ct)) return fail("tipo de imagen inválido", 400);
      let buf;
      try {
        buf = await request.arrayBuffer();
      } catch (_) {
        return fail("no se pudo leer la imagen", 400);
      }
      if (buf.byteLength === 0) return fail("imagen vacía", 400);
      if (buf.byteLength > MAX_IMAGE_BYTES) return fail("imagen demasiado grande", 413);
      // Releer después del await de lectura.
      const record = this.getRecord(slug);
      if (!record) return fail("Programa inexistente", 404);
      this.putPage(slug, n, ct, buf);
      return json({ ok: true, page: n, bytes: buf.byteLength });
    }
    return fail("No encontrado", 404);
  }

  /* ---- dispositivo móvil autorizado ---- */
  async handleDevice(request, url) {
    const device = await this.authDevice(request);
    if (!device) return fail("Móvil no autorizado", 401);
    const path = url.pathname;
    if (path === "/api/me" && request.method === "GET") {
      device.last_seen = nowIso();
      this.kvPut(`device:${device.slot}`, device);
      return json({
        device: {
          slot: device.slot,
          label: device.label,
          activated_at: device.activated_at,
          rotated_at: device.rotated_at || null,
        },
      });
    }
    if (path === "/api/me/rotate" && request.method === "POST") {
      // El móvil renueva su propio código interno de acceso sin perder la
      // vinculación, el cupo ni los programas asignados. El token anterior
      // deja de servir inmediatamente.
      const previousHash = device.token_hash;
      const newToken = randomHex(32);
      const newHash = await sha256hex(newToken);
      const fresh = this.kvGet(`device:${device.slot}`);
      if (!fresh || fresh.token_hash !== previousHash) {
        return fail("Móvil no autorizado", 401);
      }
      const now = nowIso();
      fresh.token_hash = newHash;
      fresh.last_seen = now;
      fresh.rotated_at = now;
      this.kvPut(`device:${fresh.slot}`, fresh);
      return json({
        ok: true,
        token: newToken,
        slot: fresh.slot,
        label: fresh.label,
        device: {
          slot: fresh.slot,
          label: fresh.label,
          activated_at: fresh.activated_at,
          rotated_at: fresh.rotated_at,
        },
      });
    }
    if (path === "/api/programs" && request.method === "GET") {
      const index = this.getIndex();
      const visibles = index
        .filter((r) => r.publicado === true)
        .filter((r) => !r.asignado_a || r.asignado_a === device.slot)
        .map((r) => ({
          ...r,
          asignado_a_mi: r.asignado_a === device.slot,
          disponible: !r.asignado_a,
        }));
      return json({ programs: visibles, device: { slot: device.slot, label: device.label } });
    }
    const m = /^\/api\/programs\/([a-z0-9-]+)(?:\/(.*))?$/.exec(path);
    if (!m) return fail("No encontrado", 404);
    const slug = m[1];
    const sub = m[2] || "";
    if (!SLUG_RE.test(slug)) return fail("slug inválido", 400);
    const record = this.getRecord(slug);
    if (!record || !record.publicado) return fail("Programa inexistente", 404);
    if (record.asignado_a && record.asignado_a !== device.slot) {
      return fail("Programa asignado a otro móvil", 403, {
        asignado_a: record.asignado_a,
        asignado_label: record.asignado_label,
      });
    }
    if (!sub && request.method === "GET") {
      const truth = this.kvGet(`truth:${slug}`);
      if (!truth) return fail("Falta truth", 409);
      return json({ record, truth });
    }
    if (!sub && request.method === "PUT") {
      let body;
      try {
        body = await readJson(request, MAX_JSON_CHARS);
      } catch (e) {
        return fail(String(e.message || "Solicitud inválida"), 400);
      }
      if (!validTruthShape(body.truth)) return fail("truth inválida", 400);
      const incoming = body.truth;
      let serialized;
      try {
        serialized = JSON.stringify(incoming);
      } catch (_) {
        return fail("truth no serializable", 400);
      }
      if (textByteLength(serialized) > MAX_TRUTH_BYTES) {
        return fail("truth demasiado grande para el almacenamiento", 413);
      }
      const newHash = await sourceHash(incoming);
      // Bloque sincrónico: leer-estado -> verificar -> escribir sin interleaving.
      const current = this.getRecord(slug);
      if (!current || !current.publicado) return fail("Programa inexistente", 404);
      if (current.asignado_a && current.asignado_a !== device.slot) {
        return fail("Programa asignado a otro móvil", 403, {
          asignado_a: current.asignado_a,
          asignado_label: current.asignado_label,
        });
      }
      if (body.base_version != null && Number(body.base_version) !== Number(current.version)) {
        return fail("conflicto_version", 409, { record: current });
      }
      const oldTruth = this.kvGet(`truth:${slug}`);
      if (!oldTruth) return fail("Falta truth", 409);
      const oldVal = leerValidacion(oldTruth.validacion);
      const oldHash = current.source_hash || "";
      const wasValid = !!oldVal.validado_por_humano && !oldVal.requiere_revalidacion;
      let val;
      if (wasValid) {
        val = newHash === oldHash ? oldVal : invalidarValidacion(oldVal);
      } else if (oldVal.validado_por_humano) {
        // Marca inconsistente (validado + requiere revalidación): nunca se da por válida.
        val = invalidarValidacion(oldVal);
      } else {
        // Sin validación vigente: no se acepta una validación enviada por el cliente.
        val = oldVal;
      }
      // El cliente no puede fabricar ni alterar el bloque validacion: manda el servidor.
      incoming.validacion = val;
      const asignadoNuevo = !current.asignado_a;
      const prev = {
        ...current,
        version: (Number(current.version) || 0) + 1,
        asignado_a: current.asignado_a || device.slot,
        asignado_label: current.asignado_label || device.label,
        asignado_fecha: current.asignado_fecha || nowIso(),
      };
      const next = buildRecord(slug, incoming, newHash, prev);
      next.creado = current.creado;
      this.putProgram(slug, next, incoming);
      return json({
        ok: true,
        record: next,
        truth: incoming,
        asignado_nuevo: asignadoNuevo,
        device: { slot: device.slot, label: device.label },
      });
    }
    if (sub === "validate" && request.method === "POST") {
      let body = {};
      try {
        body = await readJson(request, 100_000);
      } catch (_) {
        body = {};
      }
      // Todo sincrónico desde acá: validar y liberar la asignación es atómico.
      const current = this.getRecord(slug);
      if (!current || !current.publicado) return fail("Programa inexistente", 404);
      if (current.asignado_a && current.asignado_a !== device.slot) {
        return fail("Programa asignado a otro móvil", 403, {
          asignado_a: current.asignado_a,
          asignado_label: current.asignado_label,
        });
      }
      if (body.base_version != null && Number(body.base_version) !== Number(current.version)) {
        return fail("conflicto_version", 409, { record: current });
      }
      const truth = this.kvGet(`truth:${slug}`);
      if (!truth) return fail("Falta truth", 409);
      const tarjetas = Array.isArray(truth.tarjetas_ui) ? truth.tarjetas_ui : [];
      if (!tarjetas.length) return fail("La plantilla está vacía: no hay nada que validar", 400);
      const oldVal = leerValidacion(truth.validacion);
      const fecha = nowIso();
      truth.validacion = {
        ...oldVal,
        origen: oldVal.origen || "humano",
        validado_por_humano: true,
        fecha_validacion: fecha,
        firma: null,
        firma_version: 1,
        validado_por: `humano_ui:${device.slot}:${device.label}`,
        requiere_revalidacion: false,
      };
      const prev = {
        ...current,
        version: (Number(current.version) || 0) + 1,
        asignado_a: null,
        asignado_label: null,
        asignado_fecha: null,
      };
      const next = buildRecord(slug, truth, current.source_hash || "", prev);
      next.creado = current.creado;
      next.publicado = true;
      next.validado_por_movil = { slot: device.slot, label: device.label, fecha };
      this.putProgram(slug, next, truth);
      return json({ ok: true, record: next, truth, asignacion_liberada: true });
    }
    const pm = /^pages\/(\d{1,4})$/.exec(sub);
    if (pm && request.method === "GET") {
      const n = Number(pm[1]);
      if (n < 1 || n > 5000) return fail("página inválida", 400);
      const got = this.getPage(slug, n);
      if (!got) return fail("Página no encontrada", 404);
      const ct = got.ct || "image/jpeg";
      const body = toArrayBuffer(got.body);
      return new Response(body, {
        headers: {
          "content-type": ct,
          "cache-control": "private, max-age=86400",
          "x-content-type-options": "nosniff",
        },
      });
    }
    return fail("No encontrado", 404);
  }

  async handleRequest(request) {
    const url = new URL(request.url);
    const path = url.pathname;
    if (request.method === "OPTIONS") return new Response(null, { status: 204 });
    if (path === "/api/ingesta" && request.method === "POST") return await this.handleIngesta(request);
    if (path === "/api/activate" && request.method === "POST") return await this.handleActivate(request);
    if (path.startsWith("/api/admin/")) return await this.handleAdmin(request, url);
    if (
      path === "/api/me" ||
      path.startsWith("/api/me/") ||
      path === "/api/programs" ||
      path.startsWith("/api/programs/")
    ) {
      return await this.handleDevice(request, url);
    }
    return fail("No encontrado", 404);
  }

  async fetch(request) {
    try {
      return await this.handleRequest(request);
    } catch (e) {
      return json(
        { error: "error_interno", detail: String(e && e.message ? e.message : e) },
        500
      );
    }
  }
}

/* ------------------------------------------------------------------------- */
/* Activos estáticos embebidos y entrada del Worker                          */
/* ------------------------------------------------------------------------- */

function serveAsset(path, headOnly = false) {
  let key = path;
  if (path === "/" || path === "/asistente" || path === "/asistente.html" || path === "/usuario" || path === "/subir") {
    key = "/asistente.html";
  } else if (path === "/revision" || path === "/revision.html") {
    key = "/index.html";
  }
  const asset = Object.prototype.hasOwnProperty.call(ASSETS, key) ? ASSETS[key] : null;
  if (!asset) return null;
  return new Response(headOnly ? null : asset.body, {
    headers: {
      "content-type": asset.type,
      "cache-control":
        key === "/sw.js" ||
        key === "/index.html" ||
        key === "/app.js" ||
        key === "/styles.css" ||
        key === "/asistente.html" ||
        key === "/asistente.js" ||
        key === "/asistente.css"
          ? "no-cache"
          : "public, max-age=300",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer",
    },
  });
}

function withSecurity(resp) {
  const headers = new Headers(resp.headers);
  headers.set("x-content-type-options", "nosniff");
  headers.set("referrer-policy", "no-referrer");
  if (!headers.has("content-security-policy")) {
    headers.set(
      "content-security-policy",
      "default-src 'self'; img-src 'self' data: blob: https://api.dicebear.com; style-src 'self' 'unsafe-inline'; script-src 'self' 'wasm-unsafe-eval' https://cdn.jsdelivr.net; connect-src 'self' https://cdn.jsdelivr.net https://tessdata.projectnaptha.com; manifest-src 'self'; worker-src 'self' blob: https://cdn.jsdelivr.net; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    );
  }
  headers.set("permissions-policy", "camera=(), microphone=(), geolocation=()");
  return new Response(resp.body, { status: resp.status, statusText: resp.statusText, headers });
}

export default {
  async fetch(request, env, ctx) {
    try {
      const url = new URL(request.url);
      const path = url.pathname;
      if (request.method === "OPTIONS") return withSecurity(new Response(null, { status: 204 }));
      if (path === "/api/health" && request.method === "GET") {
        return withSecurity(json({ ok: true, service: "fenix-plantillas", now: nowIso() }));
      }
      if (!path.startsWith("/api/") && (request.method === "GET" || request.method === "HEAD")) {
        const asset = serveAsset(path, request.method === "HEAD");
        if (asset) return withSecurity(asset);
        return withSecurity(plainText("No encontrado", 404));
      }
      const id = env.FENIX_DO.idFromName("global");
      const stub = env.FENIX_DO.get(id);
      const resp = await stub.fetch(request);
      return withSecurity(resp);
    } catch (e) {
      return withSecurity(
        json({ error: "error_interno", detail: String(e && e.message ? e.message : e) }, 500)
      );
    }
  },
};
