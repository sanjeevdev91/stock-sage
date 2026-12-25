// DOM helpers, formatting and small UI components. All text goes in via textContent.
import { get } from "./api.js";
import { icon } from "./icons.js";

// ── Element builder ─────────────────────────────────────────────────────
export function h(tag, attrs, ...children) {
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name || "div");
  if (classes.length) el.className = classes.join(" ");
  if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) {
    children.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = [el.className, v].filter(Boolean).join(" ");
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function clear(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

// ── Formatting ──────────────────────────────────────────────────────────
const nf = {};
function n(v, d) {
  const key = d;
  nf[key] ||= new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
  return nf[key].format(v);
}
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const DASH = "—";

export const fmt = {
  num: (v, d = 2) => (isNum(v) ? n(v, d) : DASH),
  inr: (v, d = 2) => (isNum(v) ? `${v < 0 ? "-" : ""}₹${n(Math.abs(v), d)}` : DASH),
  inrCompact(v) {
    if (!isNum(v)) return DASH;
    const a = Math.abs(v), s = v < 0 ? "-" : "";
    if (a >= 1e7) return `${s}₹${n(a / 1e7, 2)} Cr`;
    if (a >= 1e5) return `${s}₹${n(a / 1e5, 2)} L`;
    return `${s}₹${n(a, 0)}`;
  },
  crore(v, d = 0) {
    if (!isNum(v)) return DASH;
    const a = Math.abs(v), s = v < 0 ? "-" : "";
    if (a >= 1e5) return `${s}₹${n(a / 1e5, 2)} L Cr`;
    return `${s}₹${n(a, d)} Cr`;
  },
  pct(v, { d = 1, sign = false } = {}) {          // v is a fraction (0.12 = 12%)
    if (!isNum(v)) return DASH;
    return `${sign && v > 0 ? "+" : ""}${n(v * 100, d)}%`;
  },
  pctPts(v, { d = 2, sign = true } = {}) {       // v already in percent
    if (!isNum(v)) return DASH;
    return `${sign && v > 0 ? "+" : ""}${n(v, d)}%`;
  },
  x: (v, d = 2) => (isNum(v) ? `${n(v, d)}×` : DASH),
  days: (v) => (isNum(v) ? `${n(v, 0)} d` : DASH),
  ago(iso) {
    if (!iso) return DASH;
    const t = new Date(iso).getTime();
    const s = Math.round((Date.now() - t) / 1000);
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)}m ago`;
    if (s < 86400) return `${Math.round(s / 3600)}h ago`;
    if (s < 7 * 86400) return `${Math.round(s / 86400)}d ago`;
    return fmt.date(iso);
  },
  date: (iso) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" }) : DASH),
  dateTime: (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : DASH),
  time: (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : DASH),
};

export const dirClass = (v) => (isNum(v) && v !== 0 ? (v > 0 ? "up" : "down") : "");

/** Change shown with an arrow glyph so direction never relies on colour alone. */
export function change(v, { pts = true, pill = false, d = 2 } = {}) {
  if (!isNum(v)) return h("span.faint", DASH);
  const arrow = v > 0 ? "▲ " : v < 0 ? "▼ " : "";
  const text = arrow + (pts ? fmt.pctPts(Math.abs(v), { d, sign: false }) : fmt.pct(Math.abs(v), { d }));
  return h(`span.chg${pill ? ".chg-pill" : ""}`, { class: dirClass(v) }, text);
}

// ── Badges & status ─────────────────────────────────────────────────────
const SENT = { bullish: ["Bullish", "up"], bearish: ["Bearish", "down"], neutral: ["Neutral", "minus"] };
export function sentimentBadge(s) {
  if (!s) return null;
  const [label, ic] = SENT[s] || [s, "minus"];
  return h(`span.badge.${s}`, icon(ic), label);
}
export function impactBadge(impact) {
  if (!impact) return null;
  const label = { high: "High impact", medium: "Medium impact", low: "Low impact" }[impact] || impact;
  const filled = { high: 3, medium: 2, low: 1 }[impact] || 0;
  const bars = h("span", { style: { display: "inline-flex", gap: "2px", alignItems: "flex-end" }, "aria-hidden": "true" },
    [1, 2, 3].map((i) => h("span", { style: { width: "3px", height: `${4 + i * 3}px`, borderRadius: "1px",
      background: i <= filled ? "var(--accent)" : "var(--border-strong)" } })));
  return h("span.badge", bars, label);
}
export const symChip = (sym) => h("a.badge.sym-chip", { href: `#/stock/${encodeURIComponent(sym)}`, onclick: (e) => e.stopPropagation() }, sym);

const SEV_ICON = { good: "check", warning: "alert", serious: "bang", critical: "x", neutral: "minus" };
const SEV_LABEL = { good: "Good", warning: "Warning", serious: "Serious", critical: "Critical", neutral: "Info" };
export function statusTag(sev, label) {
  return h(`span.status.${sev}`, h("span.ico", icon(SEV_ICON[sev] || "info")), label ?? SEV_LABEL[sev]);
}
export function flag(sev, title, detail, extra) {
  return h(`div.flag.${sev}`, h("span.ico", icon(SEV_ICON[sev] || "info")),
    h("div", h("div.sev", SEV_LABEL[sev] || sev), h("div.t1", title), detail ? h("div.t2", detail) : null, extra || null));
}
export const gradeBadge = (g, big = false) => (g ? h(`span.grade.${g}${big ? ".lg" : ""}`, { title: `Grade ${g}` }, g) : null);

// ── Feedback ────────────────────────────────────────────────────────────
export function toast(message, type = "info", ms = 3800) {
  const box = document.getElementById("toasts");
  const ic = type === "error" ? "alert" : type === "success" ? "check" : "info";
  const el = h(`div.toast.${type}`, icon(ic), h("span", message));
  box.append(el);
  setTimeout(() => el.remove(), ms);
}

export function confirmDialog(title, text, { ok = "Confirm", danger = false } = {}) {
  return new Promise((resolve) => {
    const close = (v) => { bg.remove(); document.removeEventListener("keydown", onKey); resolve(v); };
    const onKey = (e) => { if (e.key === "Escape") close(false); };
    const okBtn = h(`button.btn${danger ? ".danger" : ".primary"}`, { onclick: () => close(true) }, ok);
    const bg = h("div.modal-bg", { onclick: (e) => { if (e.target === bg) close(false); } },
      h("div.modal", { role: "dialog", "aria-modal": "true" },
        h("div.card-head", h("h2", title)),
        h("div.card-body", text),
        h("div.foot", h("button.btn", { onclick: () => close(false) }, "Cancel"), okBtn)));
    document.body.append(bg);
    document.addEventListener("keydown", onKey);
    okBtn.focus();
  });
}

export function empty(ic, title, text, action) {
  return h("div.empty", icon(ic), h("div.t1", title), text ? h("div", text) : null, action || null);
}
export function skeletonRows(n = 4) {
  return h("div.card-body.stack", { style: { gap: "12px" } },
    Array.from({ length: n }, (_, i) => h("div.skel", { style: { width: `${90 - (i % 3) * 18}%` } })));
}
export function errorBox(err, retry) {
  return h("div.empty", icon("alert"), h("div.t1", "Something went wrong"), h("div", err.message || String(err)),
    retry ? h("button.btn", { onclick: retry }, icon("refresh"), "Try again") : null);
}

export async function withBusy(btn, fn) {
  const old = [...btn.childNodes];
  btn.disabled = true;
  btn.replaceChildren(h("span.spinner"), h("span", btn.textContent.trim() || "Working"));
  try { return await fn(); } finally { btn.disabled = false; btn.replaceChildren(...old); }
}

// ── Controls ────────────────────────────────────────────────────────────
export function segmented(options, value, onChange) {
  const el = h("div.seg", { role: "tablist" });
  const render = (v) => clear(el, options.map(([val, label]) =>
    h("button", { class: val === v ? "on" : "", type: "button", role: "tab", "aria-selected": String(val === v),
      onclick: () => { render(val); onChange(val); } }, label)));
  render(value);
  return el;
}

export function toggle(checked, onChange, label) {
  const input = h("input", { type: "checkbox", checked, "aria-label": label || "toggle" });
  input.addEventListener("change", () => onChange(input.checked, input));
  return h("label.switch", { onclick: (e) => e.stopPropagation() }, input, h("span"));
}

export function debounce(fn, ms = 200) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

/** Floating tooltip for non-canvas marks (heatmap cells, bars). */
let tipEl;
export function attachTip(el, content) {
  el.addEventListener("mouseenter", () => {
    tipEl ||= document.body.appendChild(h("div.tooltip"));
    clear(tipEl, typeof content === "function" ? content() : content);
    tipEl.style.display = "block";
  });
  el.addEventListener("mousemove", (e) => {
    if (!tipEl) return;
    const x = Math.min(e.clientX + 14, window.innerWidth - tipEl.offsetWidth - 8);
    tipEl.style.left = `${x}px`;
    tipEl.style.top = `${e.clientY + 14}px`;
  });
  el.addEventListener("mouseleave", () => { if (tipEl) tipEl.style.display = "none"; });
}

/** NSE symbol search with keyboard navigation. */
export function symbolSearch({ placeholder = "Search NSE stocks…", large = false, onPick, rowAction, endpoint = "/symbols/search", emptyText }) {
  const input = h(`input.input${large ? ".lg" : ""}`, { type: "search", placeholder, autocomplete: "off", spellcheck: "false",
    "aria-label": placeholder });
  const list = h("div.ac-list.hidden", { role: "listbox" });
  const wrap = h("div.search", icon("search"), input, list);
  let items = [], active = -1, seq = 0;

  const close = () => { list.classList.add("hidden"); active = -1; };
  const pick = (item) => { close(); input.value = ""; onPick(item); };
  const render = () => {
    clear(list, items.length ? items.map((it, i) => {
      const row = h("div.ac-item", { class: i === active ? "active" : "", role: "option",
        onmousedown: (e) => { e.preventDefault(); pick(it); } },
        it.kind === "fund" ? null : h("span.sym", it.symbol),
        h("span.name", it.name || "", it.note ? h("span.note", ` · ${it.note}`) : null,
          it.kind === "fund" ? h("span.note", ` · ${[it.category, it.nav ? `NAV ₹${fmt.num(it.nav, 2)}` : null].filter(Boolean).join(" · ")}`) : null),
        ["sme", "etf", "bse", "fund"].includes(it.kind) ? h("span.badge.kind", it.kind === "bse" ? "BSE only" : it.kind === "fund" ? "Fund" : it.kind.toUpperCase()) : null,
        it.watching ? h("span.badge.accent", icon("eye"), "Watching") : (rowAction ? rowAction(it, close) : null));
      return row;
    }) : h("div.ac-empty", emptyText || "No matching NSE or BSE stock. Try its exchange code or registered company name."));
    list.classList.remove("hidden");
  };
  const search = debounce(async () => {
    const q = input.value.trim();
    if (!q) return close();
    const my = ++seq;
    try {
      const res = await get(`${endpoint}?q=${encodeURIComponent(q)}&limit=8`);
      if (my !== seq) return;
      items = res; active = res.length ? 0 : -1; render();
    } catch { /* offline — ignore */ }
  }, 160);

  input.addEventListener("input", search);
  input.addEventListener("keydown", (e) => {
    if (list.classList.contains("hidden")) return;
    if (e.key === "ArrowDown") { active = Math.min(items.length - 1, active + 1); render(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(0, active - 1); render(); e.preventDefault(); }
    else if (e.key === "Enter" && items[active]) { pick(items[active]); e.preventDefault(); }
    else if (e.key === "Escape") close();
  });
  input.addEventListener("blur", () => setTimeout(close, 120));
  wrap.focus = () => input.focus();
  return wrap;
}

/** Make a <table> sortable by clicking headers. cols: [{key, label, num, sort:(row)=>value}] */
export function sortableTable({ cols, rows, renderRow, initial, compact = false }) {
  let sortKey = initial?.key, dir = initial?.dir || "desc";
  const table = h(`table.t${compact ? ".compact" : ""}`);
  const draw = () => {
    const col = cols.find((c) => c.key === sortKey);
    const sorted = col ? [...rows].sort((a, b) => {
      const va = col.sort ? col.sort(a) : a[col.key], vb = col.sort ? col.sort(b) : b[col.key];
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      return (va > vb ? 1 : -1) * (dir === "asc" ? 1 : -1);
    }) : rows;
    clear(table,
      h("thead", h("tr", cols.map((c) => h("th", {
        class: [c.num ? "num" : "", c.nosort ? "" : "sortable", c.cls || ""].join(" "),
        onclick: c.nosort ? null : () => { dir = sortKey === c.key && dir === "desc" ? "asc" : "desc"; sortKey = c.key; draw(); },
      }, c.label, sortKey === c.key ? h("span.arrow", dir === "asc" ? "▲" : "▼") : null)))),
      h("tbody", sorted.map(renderRow)));
  };
  draw();
  table.update = (newRows) => { rows = newRows; draw(); };
  return table;
}

/**
 * Coloured page banner. The colours come from the page identity (body[data-page] in app.css).
 * { icon, eyebrow, title, titleExtra, sub, actions, extra, back: [href, label] }
 */
export function pageHero({ icon: ic, eyebrow, title, titleExtra, sub, actions, extra, back }) {
  return h("section.hero",
    h("div.dots", { "aria-hidden": "true" }),
    back ? h("a.back", { href: back[0] }, icon("chevronRight"), back[1]) : null,
    h("div.hero-row",
      h("div.hero-main",
        ic ? h("span.hero-ic", { "aria-hidden": "true" }, icon(ic)) : null,
        h("div", { style: { minWidth: 0 } },
          eyebrow ? h("div.eyebrow", eyebrow) : null,
          h("div.row", { style: { gap: "12px", flexWrap: "wrap", alignItems: "baseline" } }, h("h1", title), titleExtra || null),
          sub ? h("div.sub", sub) : null)),
      actions ? h("div.actions", actions) : null),
    extra ? h("div.hero-extra", extra) : null);
}

const reduceMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Count a number up from 0 once (about 0.7 s, browser-only). format(v) renders each frame. */
export function countUp(el, to, format = (v) => String(Math.round(v))) {
  if (typeof to !== "number" || !Number.isFinite(to) || reduceMotion() || to === 0) { el.textContent = format(to); return el; }
  const t0 = performance.now(), dur = 700;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / dur);
    el.textContent = format(to * (1 - (1 - k) ** 3));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  return el;
}

export function section(title, sub, body, actions) {
  return h("div.card", h("div.card-head", h("div", h("h2", title), sub ? h("div.sub", sub) : null),
    actions ? h("div.actions", actions) : null), body);
}

export function dropzone({ accept, title, hint, onFile }) {
  const input = h("input", { type: "file", accept, class: "hidden" });
  const zone = h("div.dropzone", { tabindex: "0", role: "button", onclick: () => input.click(),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } } },
    icon("upload"), h("div.t1", title), h("div.small", hint), input);
  input.addEventListener("change", () => { if (input.files[0]) onFile(input.files[0]); input.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault(); zone.classList.remove("over");
    if (e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]);
  });
  return zone;
}
