// App shell: router, sidebar, topbar (market strip, search, theme), status polling.
import { get, post } from "./api.js";
import { destroyAll, rerenderAll, setupDefaults } from "./charts.js";
import { icon } from "./icons.js";
import { change, clear, fmt, h, symbolSearch, toast } from "./ui.js";
import * as overview from "./pages/overview.js";
import * as watchlist from "./pages/watchlist.js";
import * as stock from "./pages/stock.js";
import * as events from "./pages/events.js";
import * as portfolio from "./pages/portfolio.js";
import * as analyzer from "./pages/analyzer.js";
import * as ipo from "./pages/ipo.js";
import * as settings from "./pages/settings.js";

// Grouped by job: watch the market, research decisions, configure.
const NAV = [
  ["Monitor", [
    ["#/", "overview", "Overview", /^\/$/, null, "#818cf8"],
    ["#/watchlist", "eye", "Watchlist", /^\/(watchlist|stock)/, "watch", "#60a5fa"],
    ["#/events", "activity", "Events & alerts", /^\/events/, null, "#c084fc"],
  ]],
  ["Research", [
    ["#/ipo", "rocket", "IPO Analysis", /^\/ipo/, "ipo", "#fb923c"],
    ["#/portfolio", "briefcase", "Portfolio risk", /^\/portfolio/, null, "#34d399"],
    ["#/analyzer", "report", "Report analyzer", /^\/analyzer/, null, "#f472b6"],
  ]],
  ["System", [
    ["#/settings", "sliders", "Settings", /^\/settings/, null, "#94a3b8"],
  ]],
];
// Phone tab bar: the four most used places + "More" (opens the full menu).
const TABS = [["#/", "overview", "Home", /^\/$/], ["#/watchlist", "eye", "Watchlist", /^\/(watchlist|stock)/],
  ["#/events", "activity", "Events", /^\/events/], ["#/ipo", "rocket", "IPOs", /^\/ipo/, "ipo"]];

// [path, page module, page identity (colour theme in app.css)]
const ROUTES = [
  [/^\/$/, overview, "overview"],
  [/^\/watchlist$/, watchlist, "watchlist"],
  [/^\/stock\/([^/]+)$/, stock, "watchlist"],
  [/^\/events$/, events, "events"],
  [/^\/portfolio$/, portfolio, "portfolio"],
  [/^\/analyzer(?:\/(\d+))?$/, analyzer, "analyzer"],
  [/^\/ipo(?:\/([^/]+))?$/, ipo, "ipo"],
  [/^\/settings$/, settings, "settings"],
];

const view = document.getElementById("view");
let cleanups = [];

/** Per-page context: timers and cleanups are torn down on navigation. */
function makeCtx() {
  return {
    onLeave: (fn) => cleanups.push(fn),
    every(ms, fn) {
      const id = setInterval(() => { if (!document.hidden) fn(); }, ms);
      cleanups.push(() => clearInterval(id));
    },
    refreshShell: () => { loadMarket(); loadStatus(); },
  };
}

function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, query] = raw.split("?");
  return { path: path || "/", query: new URLSearchParams(query || "") };
}

async function route() {
  cleanups.forEach((fn) => { try { fn(); } catch { /* ignore */ } });
  cleanups = [];
  destroyAll();
  const { path, query } = parseHash();
  document.querySelectorAll("#nav a, #bottom-nav a").forEach((a) => {
    const on = a._re.test(path);
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  setDrawer(false);
  document.getElementById("topbar").classList.remove("searching");
  for (const [re, page, key] of ROUTES) {
    const m = path.match(re);
    if (m) {
      document.body.dataset.page = key;
      clear(view);
      window.scrollTo(0, 0);
      // Entrance animation for this page's sections; removed again so later refreshes don't replay it.
      view.classList.remove("enter");
      void view.offsetWidth;
      view.classList.add("enter");
      clearTimeout(route.enterTimer);
      route.enterTimer = setTimeout(() => view.classList.remove("enter"), 1400);
      try {
        await page.render(view, { params: m.slice(1).map((p) => p && decodeURIComponent(p)), query }, makeCtx());
      } catch (e) {
        console.error(e);
        clear(view, h("div.empty", icon("alert"), h("div.t1", "This page failed to load"), h("div", e.message)));
      }
      return;
    }
  }
  clear(view, h("div.empty", icon("info"), h("div.t1", "Page not found"), h("a.btn", { href: "#/" }, "Go to overview")));
}

// ── Shell ───────────────────────────────────────────────────────────────
const counters = {};   // nav count pills, keyed by NAV id ("watch", "ipo")

function setDrawer(open) {
  document.getElementById("sidebar").classList.toggle("open", open);
  document.body.style.overflow = open ? "hidden" : "";
}

function buildNav() {
  const nav = document.getElementById("nav");
  for (const [section, items] of NAV) {
    nav.append(h("div.nav-section", section));
    for (const [href, ic, label, re, id, colour] of items) {
      const count = id ? h("span.count.hidden") : null;
      const a = h("a", { href }, icon(ic), h("span", label), count);
      a.style.setProperty("--nc", colour);
      a._re = re;
      if (id) (counters[id] ||= []).push(count);
      nav.append(a);
    }
  }
  const bottom = document.getElementById("bottom-nav");
  for (const [href, ic, label, re, id] of TABS) {
    const dot = id ? h("span.dotc.hidden") : null;
    const a = h("a", { href }, icon(ic), h("span", label), dot);
    a._re = re;
    if (id) (counters[`${id}-dot`] ||= []).push(dot);
    bottom.append(a);
  }
  bottom.append(h("button", { type: "button", onclick: () => setDrawer(true), "aria-label": "More pages" }, icon("menu"), h("span", "More")));
  document.getElementById("brand-mark").append(icon("logo"));
  document.getElementById("brand-mark-sm").append(icon("logo"));
  document.getElementById("drawer-bg").addEventListener("click", () => setDrawer(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") setDrawer(false); });
}

function setCount(id, value, hot = false) {
  for (const el of counters[id] || []) {
    el.textContent = value ? String(value) : "";
    el.classList.toggle("hidden", !value);
    el.classList.toggle("hot", hot);
  }
}

const lastPrices = {};
const PHASE = { open: "Market open", "pre-open": "Pre-open", closed: "Market closed" };

async function loadMarket() {
  const strip = document.getElementById("market-strip");
  try {
    const m = await get("/market");
    clear(strip,
      h(`span.mkt-phase.${m.phase}`, { title: m.trading_day ? "NSE trading day" : m.holiday !== null && m.holiday !== undefined ? `NSE holiday${m.holiday ? `: ${m.holiday}` : ""}` : "Weekend" },
        h("span.dot"), m.trading_day ? PHASE[m.phase] || m.phase : m.holiday !== null && m.holiday !== undefined ? "Holiday · closed" : "Weekend · closed"),
      m.indices.filter((i) => i.price).map((i, n) => {
        // Flash green/red when a value changed since the last poll.
        const before = lastPrices[i.key];
        lastPrices[i.key] = i.price;
        const flash = before && before !== i.price ? (i.price > before ? ".flash-up" : ".flash-down") : "";
        return h(`span.idx${n > 1 ? ".opt" : ""}${flash}`, { title: `Updated ${fmt.ago(i.updated_at)}` },
          h("span.n", i.label), h("span.v", fmt.num(i.price, i.key === "INDIAVIX" ? 2 : 0)),
          // On weekends, holidays and before 9:15 there is no "today": just the last close.
          i.day_live ? change(i.change_pct) : h("span.faint.small", "close"));
      }));
  } catch {
    clear(strip, h("span.mkt-phase", h("span.dot"), "Offline"));
  }
}

async function loadStatus() {
  const foot = document.getElementById("sys-foot");
  try {
    const s = await get("/status");
    const failing = s.jobs.filter((j) => j.last && j.last.status === "error").length;
    const ok = s.scheduler.running && !failing;
    const news = s.jobs.find((j) => j.job === "news");
    setCount("watch", s.counts.watchlist);
    clear(foot,
      h("div.row", h(`span.health-dot${!s.scheduler.running ? "" : ok ? ".ok" : ".warn"}`),
        h("span.strong", { style: { color: "var(--ink)" } }, !s.scheduler.running ? "Monitor paused" : ok ? "Monitoring" : `${failing} job${failing > 1 ? "s" : ""} failing`),
        s.scheduler.running ? h("span.faint", { style: { marginLeft: "auto" } }, `every ${s.scheduler.interval_minutes}m`) : null),
      news && news.last ? h("div.row.faint", icon("clock"), `Last check ${fmt.ago(news.last.finished_at || news.last.started_at)}`) : null,
      h("div.row", icon("send"), s.telegram.enabled ? h("span", "Telegram on") : h("a", { href: "#/settings" }, "Set up Telegram")),
      h("a.row.faint", { href: "#/settings?tab=system", style: { color: "inherit" } }, icon("server"), `System health · v${s.version}`));
  } catch {
    clear(foot, h("div.row", h("span.health-dot.warn"), h("span.strong", "Server unreachable")));
  }
  try {
    const ipos = await get("/ipos");
    const today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
    const open = ipos.items.filter((i) => i.status === "open");
    const closing = open.some((i) => i.end_date === today);
    setCount("ipo", open.length, closing);
    setCount("ipo-dot", open.length, closing);
  } catch { /* the IPO page shows its own error */ }
}

function setupTheme() {
  const btn = document.getElementById("theme-btn");
  const paint = () => clear(btn, icon(document.documentElement.dataset.theme === "dark" ? "sun" : "moon"));
  paint();
  btn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("ss-theme", next);
    paint();
    rerenderAll();
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    if ((localStorage.getItem("ss-theme") || "system") !== "system") return;
    document.documentElement.dataset.theme = e.matches ? "dark" : "light";
    paint();
    rerenderAll();
  });
}

function setupSearch() {
  const box = symbolSearch({
    placeholder: "Search any NSE stock…",
    onPick: (it) => { location.hash = `#/stock/${encodeURIComponent(it.symbol)}`; },
    rowAction: (it, close) => h("button.btn.sm", {
      onmousedown: async (e) => {
        e.preventDefault(); e.stopPropagation(); close();
        try {
          const r = await post("/watchlist", { symbol: it.symbol });
          toast(r.added ? `${r.symbol} added — collecting news & filings…` : `${r.symbol} is already on your watchlist`, "success");
          window.dispatchEvent(new CustomEvent("watchlist-changed"));
          loadStatus();
        } catch (err) { toast(err.message, "error"); }
      },
    }, icon("plus"), "Watch"),
  });
  box.append(h("span.kbd", { "aria-hidden": "true" }, "/"));
  document.getElementById("global-search").append(box);
  const bar = document.getElementById("topbar");
  const sbtn = document.getElementById("search-btn");
  sbtn.append(icon("search"));
  sbtn.addEventListener("click", () => { bar.classList.add("searching"); box.focus(); });
  box.addEventListener("focusout", () => setTimeout(() => { if (!box.contains(document.activeElement)) bar.classList.remove("searching"); }, 150));
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      e.preventDefault(); box.focus();
    }
  });
}

setupDefaults();
buildNav();
setupTheme();
setupSearch();
window.addEventListener("hashchange", route);
route();
loadMarket();
loadStatus();
setInterval(() => { if (!document.hidden) loadMarket(); }, 60_000);
setInterval(() => { if (!document.hidden) loadStatus(); }, 120_000);
