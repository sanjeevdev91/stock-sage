import { del, get, patch, post } from "../api.js";
import { icon } from "../icons.js";
import { change, clear, confirmDialog, empty, errorBox, fmt, h, skeletonRows, sortableTable, symbolSearch, toast, toggle, pageHero } from "../ui.js";

export async function render(view, _route, ctx) {
  const tableBody = h("div.card-body.flush", skeletonRows(6));
  const filter = h("input.input", { type: "search", placeholder: "Filter by name or sector…", style: { width: "220px", height: "32px" }, "aria-label": "Filter watchlist" });
  const countEl = h("span.sub");
  let rows = [], table = null, defaultPct = 3;

  const add = async (it) => {
    try {
      const r = await post("/watchlist", { symbol: it.symbol });
      toast(r.added ? `${r.symbol} added — collecting news, filings and an AI profile…` : `${r.symbol} is already on your watchlist`, "success");
      await load();
      ctx.refreshShell();
    } catch (e) { toast(e.message, "error"); }
  };
  const search = symbolSearch({ placeholder: "Add a stock or ETF — name, brand or code (e.g. Tata Power, Zomato, INFY)", large: true, onPick: add });

  const refreshBtn = h("button.btn.sm", {
    onclick: async () => {
      try { await post("/jobs/quotes/run"); toast("Refreshing prices…"); setTimeout(load, 5000); } catch (e) { toast(e.message, "error"); }
    },
  }, icon("refresh"), "Refresh prices");

  clear(view,
    pageHero({ icon: "eye", eyebrow: "Monitor", title: "Watchlist",
      sub: "Monitored around the clock: Google News, NSE filings, insider trades, bulk and block deals. News likely to move a stock reaches you on Telegram.",
      actions: refreshBtn,
      extra: h("div", search, h("div.small.faint.mt-s", "NSE, SME, ETF and BSE-only listings. Press ", h("span.code", "/"), " anywhere to search. A new stock gets an AI profile and its recent news within a minute or two.")) }),
    h("div.card", h("div.card-head", h("div", h("h2", "Monitored stocks"), countEl), h("div.actions", filter)), tableBody));

  const cols = [
    { key: "symbol", label: "Stock" },
    { key: "price", label: "Price", num: true },
    { key: "change_pct", label: "Today", num: true },
    { key: "range", label: "52-week range", cls: "hide-sm", sort: (r) => pos52(r) },
    { key: "vol", label: "Volume vs avg", num: true, cls: "hide-sm", sort: (r) => (r.volume && r.avg_volume ? r.volume / r.avg_volume : null) },
    { key: "events_24h", label: "Events 24h", num: true, cls: "hide-sm", sort: (r) => r.important_24h * 100 + r.events_24h },
    { key: "alerts_enabled", label: "Alerts" },
    { key: "price_alert_pct", label: "Move alert", nosort: true, cls: "hide-sm" },
    { key: "x", label: "", nosort: true, cls: "hide-sm" },
  ];

  function pos52(r) {
    return r.year_high && r.year_low && r.price && r.year_high > r.year_low ? (r.price - r.year_low) / (r.year_high - r.year_low) : null;
  }

  function renderRow(r) {
    const p = pos52(r);
    const pctInput = h("input.input.num", { type: "number", min: "0.5", max: "20", step: "0.5", value: r.price_alert_pct ?? "",
      placeholder: `${defaultPct}`, style: { width: "74px", height: "30px" }, title: "Alert when the stock moves this % in a day (blank = global setting)",
      onclick: (e) => e.stopPropagation() });
    pctInput.addEventListener("change", async () => {
      const v = pctInput.value === "" ? null : Number(pctInput.value);
      try { await patch(`/watchlist/${encodeURIComponent(r.symbol)}`, { price_alert_pct: v }); toast(`${r.symbol}: move alert ${v === null ? "uses global setting" : `at ±${v}%`}`, "success"); }
      catch (e) { toast(e.message, "error"); pctInput.value = r.price_alert_pct ?? ""; }
    });
    return h("tr.click", { onclick: () => { location.hash = `#/stock/${encodeURIComponent(r.symbol)}`; } },
      h("td", h("div.sym", r.symbol, (r.yahoo || "").endsWith(".BO") ? h("span.badge.kind", { style: { marginLeft: "6px" } }, "BSE") : null),
        h("div.name", { title: r.name }, r.name), r.sector ? h("div.small.faint.hide-sm", r.sector) : null),
      h("td.num", fmt.inr(r.price), r.quote_at ? h("div.small.faint.hide-sm", r.day_live === false ? "last close" : fmt.time(r.quote_at)) : null),
      h("td.num", r.day_live === false
        ? h("span.small.faint", { title: "No session today yet: the price is the last close. Today's move shows from 9:15 am on a trading day." }, "Closed")
        : change(r.change_pct, { pill: true })),
      h("td.hide-sm", p === null ? h("span.faint", "—") : h("div", { style: { minWidth: "120px" } },
        h("div.range52", h("div.mark", { style: { left: `${Math.max(0, Math.min(1, p)) * 100}%` } })),
        h("div.row.small.faint", { style: { justifyContent: "space-between", marginTop: "5px" } }, h("span", fmt.num(r.year_low, 0)), h("span", fmt.num(r.year_high, 0))))),
      h("td.num.hide-sm", r.volume && r.avg_volume ? h("span", { class: r.volume / r.avg_volume >= 2 ? "strong" : "" }, fmt.x(r.volume / r.avg_volume, 1)) : h("span.faint", "—")),
      h("td.num.hide-sm", r.important_24h ? h("span.badge.accent", `${r.important_24h} important`) : String(r.events_24h || 0)),
      h("td", toggle(!!r.alerts_enabled, async (on, input) => {
        try { await patch(`/watchlist/${encodeURIComponent(r.symbol)}`, { alerts_enabled: on }); toast(`${r.symbol}: alerts ${on ? "on" : "off"}`, "success"); }
        catch (e) { input.checked = !on; toast(e.message, "error"); }
      }, `Alerts for ${r.symbol}`)),
      h("td.hide-sm", pctInput),
      h("td.num.hide-sm", h("button.btn.ghost.sm.icon", { title: `Remove ${r.symbol}`, "aria-label": `Remove ${r.symbol}`,
        onclick: async (e) => {
          e.stopPropagation();
          if (!(await confirmDialog(`Remove ${r.symbol}?`, "It will no longer be monitored and you won't get alerts for it. Past events are kept.", { ok: "Remove", danger: true }))) return;
          try { await del(`/watchlist/${encodeURIComponent(r.symbol)}`); toast(`${r.symbol} removed`, "success"); await load(); ctx.refreshShell(); }
          catch (err) { toast(err.message, "error"); }
        } }, icon("trash"))));
  }

  const applyFilter = () => {
    const q = filter.value.trim().toLowerCase();
    const shown = q ? rows.filter((r) => `${r.symbol} ${r.name} ${r.sector || ""}`.toLowerCase().includes(q)) : rows;
    if (table) table.update(shown);
  };
  filter.addEventListener("input", applyFilter);

  async function load() {
    try {
      const [list, settings] = await Promise.all([get("/watchlist"), get("/settings")]);
      defaultPct = (settings.find((s) => s.key === "alerts.price_move_pct") || {}).value ?? 3;
      rows = list;
      const closed = rows.length && rows.every((r) => r.day_live === false);
      countEl.textContent = `${rows.length} stock${rows.length === 1 ? "" : "s"}${closed ? " · market closed: prices are the last close" : ""}`;
      if (!rows.length) {
        table = null;
        clear(tableBody, empty("eye", "Nothing on your watchlist yet", "Search above to add your first stock.", null));
        return;
      }
      if (!table || !table.isConnected) {
        table = sortableTable({ cols, rows, renderRow, initial: { key: "change_pct", dir: "desc" } });
        clear(tableBody, h("div.table-wrap", table));
      }
      applyFilter();
    } catch (e) { clear(tableBody, errorBox(e, load)); }
  }
  await load();
  search.focus();
  ctx.every(60_000, () => { if (!document.activeElement || document.activeElement.tagName !== "INPUT") load(); });
  const onChange = () => load();
  window.addEventListener("watchlist-changed", onChange);
  ctx.onLeave(() => window.removeEventListener("watchlist-changed", onChange));
}
