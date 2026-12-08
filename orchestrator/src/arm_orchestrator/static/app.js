"use strict";
// ARM chat page. Every node is built with createElement/textContent; no HTML strings are parsed.

const ERPNEXT_BASE = "http://localhost:8080";
const AUDIT_URL = ERPNEXT_BASE + "/app/arm-recommendation-log";
const SVG_NS = "http://www.w3.org/2000/svg";
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const DEMO_QUERIES = [
  "¿Qué hago con el polipropileno PP-300?",
  "¿Qué hago con el polietileno PE-200?",
  "¿Cuánto compro CT-48?",
  "¿Qué hago con el polietileno?",
  "¿Cuánto vendimos este mes?",
];

const ICONS = {
  ext: ["M14 4h6v6", "M20 4l-9 9", "M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"],
  doc: ["M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z", "M14 3v5h5"],
  docPlus: ["M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z", "M14 3v5h5", "M12 11v6", "M9 14h6"],
  log: ["M8 6h12", "M8 12h12", "M8 18h12", "M4 6h.01", "M4 12h.01", "M4 18h.01"],
  shield: ["M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z", "M9 12l2 2 4-4"],
  warn: ["M12 3l10 18H2z", "M12 10v5", "M12 18h.01"],
  check: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M8 12l3 3 5-6"],
  dash: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M8 12h8"],
  question: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6", "M12 17h.01"],
  searchX: ["M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z", "M20 20l-4-4", "M9 9l4 4", "M13 9l-4 4"],
  compass: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M15.5 8.5l-2 5-5 2 2-5z"],
  plugOff: ["M9 3v4", "M15 3v4", "M7 7h10v4a5 5 0 0 1-10 0z", "M12 16v5", "M3 3l18 18"],
  cpuOff: ["M7 7h10v10H7z", "M10 3v4", "M14 3v4", "M10 17v4", "M14 17v4", "M3 10h4", "M3 14h4", "M17 10h4", "M17 14h4", "M3 3l18 18"],
  octagon: ["M8 3h8l5 5v8l-5 5H8l-5-5V8z", "M12 8v5", "M12 16h.01"],
  dbX: ["M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z", "M4 6v12c0 1.7 3.6 3 8 3", "M20 6v5", "M16 16l5 5", "M21 16l-5 5"],
  cloudOff: ["M7 18h10a4 4 0 0 0 .7-7.9A6 6 0 0 0 7 9a4.5 4.5 0 0 0 0 9z", "M3 3l18 18"],
  wifiOff: ["M2 9a15 15 0 0 1 20 0", "M5 12.5a10 10 0 0 1 14 0", "M8.5 16a5 5 0 0 1 7 0", "M12 19.5h.01", "M3 3l18 18"],
};

const BRAND_BARS = [[5, 15, true], [13.5, 24, false], [22, 24, false]];

const KIND_STATES = {
  clarification: ["state--ask", "question", "Indique el código o el nombre completo del artículo."],
  not_found: ["state--notfound", "searchX", "Pruebe con el código, por ejemplo PE-200."],
  out_of_scope: ["state--scope", "compass", "ARM responde sobre reposición de artículos, no sobre reportes de ventas."],
  llm_unavailable: ["state--sys", "plugOff", "El asistente de lenguaje no responde. Reintente en unos segundos."],
  engine_unavailable: ["state--sys", "cpuOff", "El motor de simulación no está disponible."],
  engine_error: ["state--err", "octagon", "El motor no pudo calcular la recomendación."],
  erp_data_error: ["state--err", "dbX", "Faltan o son inválidos datos del artículo en ERPNext."],
  erp_unavailable: ["state--sys", "cloudOff", "No hay conexión con ERPNext."],
};

const WARNINGS = {
  SHORT_HISTORY: ["Historial corto.", "Hay pocas semanas de ventas; el pronóstico es menos confiable.", false],
  MAX_STOCK_BLOCKS_ORDERS: ["Stock máximo alcanzado.", "El límite de stock máximo impide algunas cantidades de pedido.", false],
  SERVICE_LEVEL_NOT_ACHIEVABLE: ["Nivel de servicio no alcanzable.", "Ninguna opción llega al 95 % sin quiebre; se muestra la de menor riesgo.", true],
};

const METHODS = { flat: "plano", trend: "tendencia", seasonal: "estacional", "trend+seasonal": "tendencia + estacional" };

// ---------- DOM helpers ----------
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const d of ICONS[name]) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
  }
  return svg;
}
function brandGlyph(cls) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 32 32");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", cls);
  for (const [y, w, filled] of BRAND_BARS) {
    const outline = document.createElementNS(SVG_NS, "rect");
    for (const [k, v] of [["x", 4], ["y", y], ["width", 24], ["height", 5], ["rx", 1.5]]) outline.setAttribute(k, v);
    svg.appendChild(outline);
    if (filled) {
      const fill = document.createElementNS(SVG_NS, "rect");
      for (const [k, v] of [["x", 4], ["y", y], ["width", w], ["height", 5], ["rx", 1.5], ["fill", "#1F4FD1"], ["stroke", "none"]]) fill.setAttribute(k, v);
      svg.appendChild(fill);
    }
  }
  return svg;
}
function safeUrl(url) {
  return typeof url === "string" && /^https?:\/\//i.test(url) ? url : null;
}
function extLink(text, href, cls) {
  const a = el("a", cls);
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  a.appendChild(el("span", null, text));
  const ext = icon("ext");
  ext.classList.add("ext");
  a.appendChild(ext);
  return a;
}

// ---------- formatting (es locale) ----------
const fmtInt = new Intl.NumberFormat("es", { maximumFractionDigits: 0 });
const fmtQty = new Intl.NumberFormat("es", { maximumFractionDigits: 2 });
const fmtPct = new Intl.NumberFormat("es", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const fmtMoney = new Intl.NumberFormat("es", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function pct(p) { return fmtPct.format(p * 100) + " %"; }
function money(v, cur) { return fmtMoney.format(Number(v)) + " " + cur; }
function parseDate(iso) {
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(y, m - 1, d);
}
function dateLong(iso) { return new Intl.DateTimeFormat("es", { day: "numeric", month: "long" }).format(parseDate(iso)); }
function dateShort(iso) { return new Intl.DateTimeFormat("es", { day: "2-digit", month: "2-digit", year: "numeric" }).format(parseDate(iso)); }
function band(p) { return p >= 0.95 ? "ok" : p >= 0.8 ? "warn" : "risk"; }

// ---------- state ----------
const log = document.getElementById("log");
const form = document.getElementById("form");
const input = document.getElementById("message");
const sendBtn = document.getElementById("send");
let info = { erp_provider: null, drafts_enabled: false };
let pending = false;

// ---------- sidebar ----------
function setConn(state, text) {
  const conn = document.getElementById("conn");
  conn.className = "conn conn--" + state;
  document.getElementById("conn-text").textContent = text;
}
async function pollInfo() {
  try {
    const response = await fetch("/v1/info");
    if (!response.ok) throw new Error("info " + response.status);
    info = await response.json();
    if (info.erp_provider === "ERPNext") setConn("erpnext", "Conectado a ERPNext");
    else setConn("fixture", "Datos de demostración (sin ERP)");
    document.getElementById("conn-sub").hidden = Boolean(info.drafts_enabled);
  } catch (error) {
    setConn("down", "Sin conexión con el servicio");
  }
}

function buildSidebar() {
  const nav = document.getElementById("erp-links");
  for (const [label, path, name] of [
    ["Solicitudes de material", "/app/material-request", "doc"],
    ["Registro de recomendaciones", "/app/arm-recommendation-log", "log"],
  ]) {
    const a = extLink(label, ERPNEXT_BASE + path, "erp-link");
    a.insertBefore(icon(name), a.firstChild);
    nav.appendChild(a);
  }
  const toggle = document.getElementById("menu-toggle");
  toggle.addEventListener("click", () => {
    const open = nav.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(open));
  });
  const list = document.getElementById("demo-list");
  for (const query of DEMO_QUERIES) {
    const button = el("button", "demo-q", query);
    button.type = "button";
    button.addEventListener("click", () => {
      if (pending) return;
      for (const b of list.children) b.classList.remove("is-sent");
      button.classList.add("is-sent");
      input.value = query;
      send(query);
    });
    list.appendChild(button);
  }
}
function setPending(value) {
  pending = value;
  sendBtn.disabled = value;
  for (const b of document.querySelectorAll(".demo-q")) b.setAttribute("aria-disabled", String(value));
}

// ---------- messages ----------
function clearEmpty() {
  const empty = document.getElementById("empty");
  if (empty) empty.remove();
}
function scrollTo(node) {
  node.scrollIntoView({ behavior: reducedMotion.matches ? "auto" : "smooth", block: "start" });
}
function addYou(text) {
  clearEmpty();
  log.appendChild(el("div", "msg msg--you", text));
}
function armRow(bubble) {
  const row = el("div", "arm-row");
  row.appendChild(brandGlyph("avatar"));
  row.appendChild(bubble);
  log.appendChild(row);
  return row;
}
function addLoading() {
  const bubble = el("div", "msg msg--arm loading");
  bubble.setAttribute("role", "status");
  const bars = el("span", "loader");
  bars.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i++) bars.appendChild(el("span"));
  bubble.appendChild(bars);
  bubble.appendChild(el("span", null, "Consultando inventario en ERPNext y simulando escenarios..."));
  return armRow(bubble);
}
function addArm(body) {
  const bubble = el("div", "msg msg--arm");
  bubble.appendChild(document.createTextNode(body.text || ""));
  if (body.used_fallback) {
    const tag = el("span", "tag-safe");
    tag.title = "Texto generado con plantilla verificada a partir de las cifras del motor.";
    const shield = icon("shield");
    tag.appendChild(shield);
    tag.appendChild(el("span", null, "Plantilla segura"));
    bubble.appendChild(document.createTextNode("\n"));
    bubble.appendChild(tag);
  }
  return armRow(bubble);
}
function addState(kind, text) {
  const [cls, iconName, hint] = KIND_STATES[kind] || ["state--err", "wifiOff", null];
  const bubble = el("div", "msg msg--arm state " + cls);
  bubble.appendChild(icon(iconName));
  const content = el("div");
  content.appendChild(el("span", null, text));
  if (hint) content.appendChild(el("span", "msg-hint", hint));
  bubble.appendChild(content);
  if (kind === "erp_unavailable") setConn("down", "Sin conexión con ERPNext");
  return armRow(bubble);
}

// ---------- decision card ----------
function chip(label, value, numeric) {
  const wrap = el("div", "chip");
  wrap.appendChild(el("dt", null, label));
  wrap.appendChild(el("dd", numeric ? "num" : null, value));
  return wrap;
}
function animateGauge(fill, valueNode, meter, p) {
  const target = p * 100;
  const finish = () => { valueNode.textContent = pct(p); };
  if (reducedMotion.matches) { fill.style.width = target + "%"; finish(); return; }
  requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = target + "%"; }));
  const start = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - start) / 900);
    const eased = 1 - Math.pow(1 - t, 3);
    valueNode.textContent = fmtPct.format(target * eased) + " %";
    if (t < 1) requestAnimationFrame(step); else finish();
  };
  requestAnimationFrame(step);
}
function buildGauge(p) {
  const wrap = el("div", "gauge");
  wrap.appendChild(el("div", "kpi-label", "Probabilidad de no quedarse sin stock"));
  const row = el("div", "gauge-row");
  const track = el("div", "gauge-track");
  track.setAttribute("role", "meter");
  track.setAttribute("aria-valuemin", "0");
  track.setAttribute("aria-valuemax", "100");
  track.setAttribute("aria-valuenow", String(Math.round(p * 1000) / 10));
  track.setAttribute("aria-valuetext", pct(p));
  track.setAttribute("aria-label", "Probabilidad de no quedarse sin stock");
  const fill = el("div", "gauge-fill fill-" + band(p));
  track.appendChild(fill);
  for (let i = 10; i < 100; i += 10) {
    const tick = el("span", "gauge-tick");
    tick.style.left = i + "%";
    track.appendChild(tick);
  }
  const target = el("span", "gauge-tick gauge-tick--target");
  target.style.left = "95%";
  track.appendChild(target);
  const label = el("span", "gauge-target num", "95 %");
  label.style.left = "95%";
  track.appendChild(label);
  const value = el("span", "gauge-value", "0 %");
  row.appendChild(track);
  row.appendChild(value);
  wrap.appendChild(row);
  return { wrap, fill, value, track };
}

function renderDecision(item, rec) {
  const options = [...rec.options].sort((x, y) => x.rank - y.rank);
  const recOpt = options.find((o) => o.option_id === rec.recommended_option_id) || options[0];
  const noOrder = options.find((o) => o.action.type !== "order");
  const recIsOrder = recOpt.action.type === "order";
  const p = recOpt.metrics.probability_no_stockout;
  const draftsOn = Boolean(info.drafts_enabled);

  const card = el("article", "decision");
  card.setAttribute("aria-label", "Recomendación para " + item.item_name);

  const head = el("header", "decision-head");
  head.appendChild(el("h3", null, item.item_name));
  const chips = el("dl", "chips");
  chips.appendChild(chip("Código", item.item_id, true));
  chips.appendChild(chip("Unidad", rec.uom));
  chips.appendChild(chip("Moneda", rec.currency));
  chips.appendChild(chip("Motor", "v" + rec.engine_version, true));
  head.appendChild(chips);
  card.appendChild(head);

  const kpi = el("div", "kpi");
  const bin = el("div", "binlabel");
  bin.appendChild(el("div", "kpi-label", "Acción recomendada"));
  if (recIsOrder) {
    bin.appendChild(el("div", "bin-verb", "Pedir"));
    const qty = el("div", "bin-qty", fmtQty.format(recOpt.action.order_qty));
    qty.appendChild(el("span", "bin-uom", rec.uom));
    bin.appendChild(qty);
    const d = parseDate(recOpt.action.order_date);
    const dateLine = el("div", "bin-date", "antes del ");
    dateLine.appendChild(el("span", "num", String(d.getDate())));
    dateLine.appendChild(document.createTextNode(" de " + new Intl.DateTimeFormat("es", { month: "long" }).format(d)));
    bin.appendChild(dateLine);
  } else {
    bin.appendChild(el("div", "bin-verb", "No pedir por ahora"));
    const qty = el("div", "bin-qty is-zero", "0");
    qty.appendChild(el("span", "bin-uom", rec.uom));
    bin.appendChild(qty);
    bin.appendChild(el("div", "bin-date", "El stock actual cubre el horizonte"));
  }
  kpi.appendChild(bin);

  const right = el("div");
  const gauge = buildGauge(p);
  right.appendChild(gauge.wrap);
  if (noOrder && noOrder !== recOpt) {
    const saving = noOrder.metrics.expected_total_cost - recOpt.metrics.expected_total_cost;
    if (saving > 0) {
      const sv = el("div", "savings");
      sv.appendChild(el("div", "kpi-label", "Ahorro estimado frente a no pedir"));
      sv.appendChild(el("div", "savings-value", "+" + money(saving, rec.currency)));
      right.appendChild(sv);
    }
  }
  kpi.appendChild(right);
  card.appendChild(kpi);

  const body = el("div", "card-body");
  for (const code of rec.warnings || []) {
    const [title, text, risk] = WARNINGS[code] || [code, "", false];
    const alert = el("div", risk ? "alert alert--risk" : "alert");
    alert.setAttribute("role", "note");
    alert.appendChild(icon("warn"));
    const content = el("div");
    content.appendChild(el("strong", null, title));
    if (text) content.appendChild(document.createTextNode(" " + text));
    alert.appendChild(content);
    body.appendChild(alert);
  }

  const a = rec.assumptions || {};
  const assume = el("details", "assume");
  assume.open = true;
  assume.appendChild(el("summary", null, "Supuestos de la simulación"));
  const dl = el("dl");
  if (a.seed !== undefined) dl.title = "Semilla: " + a.seed;
  const pair = (k, v) => { const d = el("div"); d.appendChild(el("dt", null, k)); d.appendChild(el("dd", null, v)); dl.appendChild(d); };
  pair("Horizonte", fmtInt.format(a.horizon_weeks) + " semanas");
  pair("Historial", fmtInt.format(a.history_weeks) + " semanas");
  pair("Demanda semanal", fmtQty.format(a.forecast_weekly_demand_mean) + " " + rec.uom + " (p10 "
    + fmtQty.format(a.forecast_weekly_demand_p10) + " – p90 " + fmtQty.format(a.forecast_weekly_demand_p90) + ")");
  pair("Entrega media", fmtQty.format(a.lead_time_days_mean) + " días");
  if (a.forecast_method) pair("Pronóstico", METHODS[a.forecast_method] || a.forecast_method);
  if (a.scenarios !== undefined) pair("Escenarios", fmtInt.format(a.scenarios));
  assume.appendChild(dl);
  if (window.matchMedia("(max-width: 1023px)").matches) assume.open = false;
  body.appendChild(assume);

  const bannerSlot = el("div");
  body.appendChild(bannerSlot);

  const table = el("table", "options");
  const thead = el("thead");
  const hr = el("tr");
  const cols = ["Opción", "Acción", "Cantidad", "Fecha", "Prob. sin quiebre", "Costo operativo esperado"];
  if (draftsOn) cols.push("");
  cols.forEach((title, i) => {
    const th = el("th", i >= 2 && i <= 5 ? "n" : null, title);
    th.scope = "col";
    if (!title) th.appendChild(el("span", "sr-only", "Acción en ERPNext"));
    hr.appendChild(th);
  });
  thead.appendChild(hr);
  table.appendChild(thead);
  const tbody = el("tbody");
  const ctx = { buttons: [], bannerSlot, item, rec };
  for (const option of options) {
    const isOrder = option.action.type === "order";
    const isRec = option === recOpt;
    const tr = el("tr", [isRec ? "is-rec" : "", isOrder ? "" : "is-noorder"].join(" ").trim() || null);
    const idCell = el("td", "num", option.option_id);
    idCell.dataset.label = "Opción";
    if (isRec) idCell.appendChild(el("span", "pill-rec", "Recomendada"));
    tr.appendChild(idCell);
    const actCell = el("td");
    actCell.dataset.label = "Acción";
    const act = el("span", "act");
    if (!isOrder) act.appendChild(icon("dash"));
    act.appendChild(el("span", null, isOrder ? "Pedir" : "No pedir"));
    actCell.appendChild(act);
    tr.appendChild(actCell);
    const cell = (label, text) => { const td = el("td", "n", text); td.dataset.label = label; tr.appendChild(td); return td; };
    cell("Cantidad", isOrder ? fmtQty.format(option.action.order_qty) + " " + rec.uom : "—");
    cell("Fecha", isOrder ? dateShort(option.action.order_date) : "—");
    const probTd = cell("Prob. sin quiebre", pct(option.metrics.probability_no_stockout));
    const mini = el("span", "mini");
    mini.setAttribute("aria-hidden", "true");
    const bar = el("span", "fill-" + band(option.metrics.probability_no_stockout));
    bar.style.width = option.metrics.probability_no_stockout * 100 + "%";
    mini.appendChild(bar);
    probTd.appendChild(mini);
    cell("Costo operativo esperado", money(option.metrics.expected_total_cost, rec.currency));
    if (draftsOn) {
      const td = el("td");
      if (isOrder) {
        const button = el("button", "btn btn-draft " + (isRec ? "btn--primary" : "btn--secondary"));
        button.type = "button";
        setDraftLabel(button, "Crear borrador en ERPNext", false);
        button.addEventListener("click", () => draftFlow.confirm(ctx, option, button, td));
        ctx.buttons.push(button);
        td.appendChild(button);
      }
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  body.appendChild(table);
  if (!draftsOn) body.appendChild(el("p", "drafts-off", "La creación de borradores está desactivada en este entorno."));
  body.appendChild(el("p", "footnote", "El costo operativo esperado incluye emisión del pedido, mantenimiento de inventario y faltantes; excluye el costo de compra de la mercadería."));
  card.appendChild(body);

  log.appendChild(card);
  animateGauge(gauge.fill, gauge.value, gauge.track, p);
  const bandCls = recIsOrder ? "band-" + band(p) : "band-neutral";
  if (reducedMotion.matches) card.classList.add(bandCls);
  else requestAnimationFrame(() => card.classList.add(bandCls));
  return head;
}

function setDraftLabel(button, text, busy) {
  while (button.firstChild) button.firstChild.remove();
  button.classList.toggle("is-busy", busy);
  if (busy) {
    const s = el("span", "spinner");
    s.setAttribute("aria-hidden", "true");
    button.appendChild(s);
  } else {
    button.appendChild(icon("docPlus"));
  }
  button.appendChild(el("span", null, text));
}

// ---------- confirmation modal ----------
const dialog = document.getElementById("confirm");
const confirmOk = document.getElementById("confirm-ok");
const confirmCancel = document.getElementById("confirm-cancel");
let confirmState = null;

function openConfirm(ctx, option, button, cell) {
  const { item, rec } = ctx;
  const facts = document.getElementById("confirm-facts");
  while (facts.firstChild) facts.firstChild.remove();
  const fact = (k, v, cls) => { facts.appendChild(el("dt", null, k)); facts.appendChild(el("dd", cls, v)); };
  fact("Artículo", item.item_name + " (" + item.item_id + ")");
  fact("Cantidad", fmtQty.format(option.action.order_qty) + " " + rec.uom, "num big");
  fact("Fecha requerida", dateShort(option.action.order_date), "num");
  fact("Costo operativo esperado", money(option.metrics.expected_total_cost, rec.currency), "num");
  fact("Prob. sin quiebre", pct(option.metrics.probability_no_stockout), "num");
  confirmState = { ctx, option, button, cell };
  dialog.showModal();
  confirmCancel.focus();
}
// Draft buttons ask through the custom modal, never through the browser's blocking dialog.
const draftFlow = { confirm(ctx, option, button, cell) { openConfirm(ctx, option, button, cell); } };
function closeConfirm() {
  const origin = confirmState && confirmState.button;
  if (dialog.open) dialog.close();
  confirmState = null;
  if (origin && !origin.disabled) origin.focus();
}
confirmCancel.addEventListener("click", closeConfirm);
dialog.addEventListener("cancel", (event) => { event.preventDefault(); closeConfirm(); });
dialog.addEventListener("keydown", (event) => {
  if (event.key !== "Tab") return;
  const order = [confirmCancel, confirmOk];
  const idx = order.indexOf(document.activeElement);
  event.preventDefault();
  order[(idx + (event.shiftKey ? order.length - 1 : 1)) % order.length].focus();
});
dialog.addEventListener("click", (event) => { if (event.target === dialog) closeConfirm(); });
confirmOk.addEventListener("click", () => {
  const state = confirmState;
  closeConfirm();
  if (state) createDraft(state);
});

// ---------- drafts ----------
async function createDraft({ ctx, option, button, cell }) {
  const old = cell.querySelector(".draft-err");
  if (old) old.remove();
  for (const b of ctx.buttons) b.disabled = true;
  setDraftLabel(button, "Creando borrador…", true);
  const fail = (message) => {
    for (const b of ctx.buttons) b.disabled = false;
    setDraftLabel(button, "Crear borrador en ERPNext", false);
    const err = el("div", "draft-err", message);
    err.setAttribute("role", "alert");
    cell.appendChild(err);
    button.focus();
  };
  let response;
  let body = null;
  try {
    response = await fetch("/v1/drafts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: ctx.rec.request_id, option_id: option.option_id, confirmed: true }),
    });
  } catch (error) {
    fail("No se pudo conectar con el servicio. Inténtelo de nuevo.");
    return;
  }
  try { body = await response.json(); } catch (error) { body = null; }
  if (!response.ok || !body) {
    const detail = body && typeof body.detail === "string" ? body.detail : null;
    fail(detail || "No se pudo crear el borrador. Inténtelo de nuevo.");
    return;
  }
  setDraftLabel(button, body.created ? "Borrador creado" : "Borrador recuperado", false);
  for (const b of ctx.buttons) b.disabled = true;
  ctx.bannerSlot.appendChild(draftBanner(body));
}
function draftBanner(body) {
  const box = el("div", "draft-ok");
  box.setAttribute("role", "status");
  box.appendChild(icon("check"));
  const content = el("div");
  const title = el("div", null, body.created ? "Borrador creado: " : "Borrador recuperado: ");
  title.appendChild(el("strong", "num", body.material_request));
  content.appendChild(title);
  if (!body.created) {
    content.appendChild(el("div", "draft-ok-sub", "Borrador recuperado (ya existía). Ya existía un borrador para esta recomendación; no se creó un duplicado."));
  }
  const links = el("div", "draft-ok-links");
  const url = safeUrl(body.url);
  if (url) links.appendChild(extLink("Abrir borrador en ERPNext", url));
  links.appendChild(extLink("Ver registro de auditoría", AUDIT_URL));
  content.appendChild(links);
  content.appendChild(el("div", "draft-ok-body", "Queda en borrador hasta que alguien lo apruebe en ERPNext."));
  box.appendChild(content);
  return box;
}

// ---------- chat ----------
async function send(message) {
  if (pending) return;
  setPending(true);
  addYou(message);
  input.value = "";
  const loading = addLoading();
  scrollTo(loading);
  let result;
  try {
    const response = await fetch("/v1/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    let body = null;
    try { body = await response.json(); } catch (error) { body = null; }
    loading.remove();
    if (!response.ok || !body) {
      const detail = body && typeof body.detail === "string" ? body.detail : "No se pudo conectar con el servicio.";
      result = addState("http", detail);
    } else if (body.kind === "recommendation" && body.recommendation && body.item) {
      addArm(body);
      result = renderDecision(body.item, body.recommendation);
    } else if (body.kind === "recommendation") {
      result = addArm(body);
    } else {
      result = addState(body.kind, body.text);
    }
  } catch (error) {
    loading.remove();
    result = addState("http", "No se pudo conectar con el servicio.");
  }
  setPending(false);
  scrollTo(result);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (message) send(message);
});

buildSidebar();
pollInfo();
setInterval(pollInfo, 15000);
