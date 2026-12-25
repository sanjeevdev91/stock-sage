import { del, get, patch, post } from "../api.js";
import { lineChart } from "../charts.js";
import { eventItem, setAlertRules } from "../components.js";
import { icon } from "../icons.js";
import { change, clear, confirmDialog, empty, errorBox, fmt, h, pageHero, section, segmented, skeletonRows, toast, toggle, withBusy } from "../ui.js";

const slug = (name) => (name || "stock").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

const RANGES = [["1d", "1D"], ["5d", "5D"], ["1mo", "1M"], ["6mo", "6M"], ["1y", "1Y"], ["5y", "5Y"]];

const priceFmt = (v) => fmt.num(v, v >= 1000 ? 0 : 2);

/** Bullet list showing the first few items, with "Show all" for the rest. */
function list(items, first = 3) {
  if (!items) return null;
  const arr = Array.isArray(items) ? items : [items];
  const ul = h("ul.bullets", arr.slice(0, first).map((t) => h("li", t)));
  if (arr.length <= first) return ul;
  const btn = h("button.btn.ghost.sm", { style: { marginLeft: "-10px" }, onclick: () => { arr.slice(first).forEach((t) => ul.append(h("li", t))); btn.remove(); } },
    `Show all ${arr.length}`, icon("chevronDown"));
  return h("div", ul, btn);
}

function profileCard(stock, watching, reload, summary) {
  const p = stock.profile;
  const src = { seed: "Curated profile", ai: "AI-written profile", basic: "Basic profile" }[stock.profile_source] || "Profile";
  const regen = watching ? h("button.btn.ghost.sm", {
    onclick: async (e) => {
      await withBusy(e.currentTarget, async () => {
        try { await patch(`/watchlist/${encodeURIComponent(stock.symbol)}`, { regenerate_profile: true }); toast("Regenerating the profile with AI — refresh in a minute.", "success"); }
        catch (err) { toast(err.message, "error"); }
      });
      setTimeout(reload, 20000);
    } }, icon("sparkles"), "Regenerate") : null;
  if (!p) {
    return section("Company profile", src, h("div.card-body", summary ? h("p", { style: { marginBottom: "10px" } }, summary.length > 600 ? `${summary.slice(0, 600)}…` : summary) : null,
      h("div.muted", "The AI profile is being prepared. It tells the classifier which news actually moves this stock."),
      watching ? null : h("div.small.faint.mt-s", "Add the stock to your watchlist to generate one.")), regen);
  }
  return section("Company profile", `${src} · the AI uses it to judge news`, h("div.card-body.stack", { style: { gap: "16px" } },
    p.business ? h("p", { style: { lineHeight: 1.55 } }, p.business) : null,
    p.key_metric ? h("div.callout", icon("eye"), h("div", h("div.strong", "What the market watches"), h("div.muted", p.key_metric))) : null,
    p.bullish_triggers ? h("div.trig", h("h3.up", icon("up"), "What moves it up"), list(p.bullish_triggers)) : null,
    p.bearish_triggers ? h("div.trig", h("h3.down", icon("down"), "What moves it down"), list(p.bearish_triggers)) : null), regen);
}

function settingsCard(stock, watch, reload) {
  const sym = encodeURIComponent(stock.symbol);
  let aliases = [...(stock.aliases || [])];
  const chips = h("div.chips");
  const drawChips = () => clear(chips, aliases.map((a, i) => h("span.chip", a,
    h("button", { title: `Remove ${a}`, "aria-label": `Remove ${a}`, onclick: () => { aliases.splice(i, 1); drawChips(); } }, icon("x")))));
  drawChips();
  const aliasIn = h("input.input", { placeholder: "Add a name the press uses…", style: { height: "32px" } });
  aliasIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && aliasIn.value.trim()) { aliases.push(aliasIn.value.trim()); aliasIn.value = ""; drawChips(); e.preventDefault(); }
  });
  const query = h("input.input", { value: stock.news_query || "" });
  const notes = h("textarea.input", { rows: "2", placeholder: "Your notes (why you track it, targets…)" }, watch.notes || "");
  const pct = h("input.input.num", { type: "number", min: "0.5", max: "20", step: "0.5", value: watch.price_alert_pct ?? "", placeholder: "Global", style: { width: "100px" } });

  const save = h("button.btn.primary.sm", {
    onclick: (e) => withBusy(e.currentTarget, async () => {
      try {
        await patch(`/watchlist/${sym}`, { aliases, news_query: query.value.trim(), notes: notes.value,
          price_alert_pct: pct.value === "" ? null : Number(pct.value) });
        toast("Saved", "success");
        reload();
      } catch (err) { toast(err.message, "error"); }
    }) }, "Save");

  const state = `${watch.alerts_enabled ? "Alerts on" : "Alerts off"} · ${aliases.length} news name${aliases.length === 1 ? "" : "s"}${watch.price_alert_pct ? ` · ±${watch.price_alert_pct}% move alert` : ""}`;
  return h("details.card",
    h("summary.card-head", { style: { cursor: "pointer" } }, h("span.head-ic", icon("bell")),
      h("div", h("h2", "Alert settings"), h("div.sub", state)), h("span.chev", icon("chevronDown"))),
    h("div.card-body.stack", { style: { gap: "14px" } },
    h("div.row", toggle(!!watch.alerts_enabled, async (on, input) => {
      try { await patch(`/watchlist/${sym}`, { alerts_enabled: on }); toast(`Alerts ${on ? "on" : "off"}`, "success"); }
      catch (err) { input.checked = !on; toast(err.message, "error"); }
    }, "Telegram alerts"), h("span.strong", "Telegram alerts for this stock")),
    h("div.field", h("label", "Daily move alert (%)"), h("div.row", pct, h("span.small.faint", "Blank uses the global setting"))),
    h("div.field", h("label", "Names matched in news"), chips, aliasIn, h("div.hint", "Headlines that don't mention one of these are ignored. Press Enter to add.")),
    h("div.field", h("label", "Google News search"), query, h("div.hint", 'Use quotes and OR, e.g. "Tata Power" OR "TPREL".')),
    h("div.field", h("label", "Notes"), notes),
    h("div.row", save)));
}

function stats(info, q) {
  const kv = (k, v, title) => h("div", { title }, h("div.k", k), h("div.v", v));
  const volX = q && q.volume && q.avg_volume ? q.volume / q.avg_volume : null;
  return h("div.kv",
    kv("Market cap", info.market_cap ? fmt.crore(info.market_cap / 1e7) : "—"),
    kv("P/E (trailing)", fmt.num(info.pe, 1)),
    kv("P/B", fmt.num(info.pb, 1)),
    kv("EV / EBITDA", fmt.num(info.ev_ebitda, 1)),
    kv("Dividend yield", fmt.pct(info.dividend_yield, { d: 2 })),
    kv("Beta", fmt.num(info.beta, 2), "Sensitivity to the market (Yahoo)"),
    kv(q && q.day_live === false ? "Last session range" : "Day range", q && q.day_low ? `${priceFmt(q.day_low)} – ${priceFmt(q.day_high)}` : "—"),
    h("div", h("div.k", "52-week range"), h("div.v", q && q.year_low ? `${priceFmt(q.year_low)} – ${priceFmt(q.year_high)}` : "—"),
      q && q.year_low && q.year_high > q.year_low && q.price ? h("div.range52", { style: { marginTop: "8px" }, title: "Where today's price sits in the 52-week range" },
        h("div.mark", { style: { left: `${Math.max(0, Math.min(1, (q.price - q.year_low) / (q.year_high - q.year_low))) * 100}%` } })) : null),
    kv("Volume vs 10-day avg", volX ? fmt.x(volX, 1) : "—"));
}

export async function render(view, { params }, ctx) {
  const symbol = params[0].toUpperCase();
  clear(view, h("div.card", skeletonRows(8)));
  let d;
  try {
    d = await get(`/stocks/${encodeURIComponent(symbol)}`);
  } catch (e) {
    clear(view, errorBox(e, () => render(view, { params }, ctx)));
    return;
  }
  const reload = () => render(view, { params }, ctx);
  const s = d.stock, q = d.quote || {}, info = d.info || {};
  setAlertRules(d.alert_rules);

  // Header
  const watchBtn = d.watching
    ? h("button.btn", { title: "Watching: click to stop monitoring", onclick: async () => {
        if (!(await confirmDialog(`Remove ${symbol} from your watchlist?`, "You'll stop getting alerts for it.", { ok: "Remove", danger: true }))) return;
        try { await del(`/watchlist/${encodeURIComponent(symbol)}`); toast(`${symbol} removed`, "success"); ctx.refreshShell(); reload(); } catch (e) { toast(e.message, "error"); }
      } }, icon("check"), "Watching")
    : h("button.btn.primary", { onclick: async (e) => withBusy(e.currentTarget, async () => {
        try { await post("/watchlist", { symbol }); toast(`${symbol} added — collecting news…`, "success"); ctx.refreshShell(); reload(); } catch (err) { toast(err.message, "error"); }
      }) }, icon("plus"), "Add to watchlist");
  const analyseBtn = h("button.btn", { onclick: async (e) => withBusy(e.currentTarget, async () => {
    try { const r = await post("/analyses/ticker", { symbol }); location.hash = `#/analyzer/${r.id}`; } catch (err) { toast(err.message, "error"); }
  }) }, icon("report"), "Analyse financials");

  // No session today (weekend, holiday, before 9:15): the last close, without the previous day's move.
  const live = q.day_live !== false;
  const priceBlock = h("div.quote-hero",
    h("span.px", fmt.inr(q.price)),
    live ? change(q.change_pct, { pill: true }) : h("span.chg-pill.chg", "Market closed"),
    live && q.prev_close && q.price && typeof q.change_pct === "number" ? h("span.muted.strong", `${q.price - q.prev_close >= 0 ? "+" : "−"}${fmt.num(Math.abs(q.price - q.prev_close), 2)} today`) : null,
    q.updated_at ? h("span.small.faint", live ? `as of ${fmt.dateTime(q.updated_at)}` : "Last close · today's move shows from 9:15 am on the next trading day") : null);

  // Chart
  const canvas = h("canvas", { role: "img", "aria-label": `${symbol} price chart` });
  const chartBox = h("div.chart-box.lg", canvas);
  const chartNote = h("div.small.faint");
  let range = "1d";
  async function drawChart() {
    chartNote.textContent = "Loading…";
    try {
      const c = await get(`/stocks/${encodeURIComponent(symbol)}/chart?range=${range}`);
      if (!c.points.length) { chartNote.textContent = range === "1d" ? "No intraday data yet today — try 5D." : "No price data."; return; }
      const first = c.points[0].v, last = c.points[c.points.length - 1].v;
      const base = range === "1d" && c.prev_close ? c.prev_close : first;
      const session = c.session_date ? new Date(`${c.session_date}T00:00:00+05:30`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "Asia/Kolkata" }) : "";
      chartNote.textContent = range === "1d"
        ? (c.live === false ? `Last session · ${session} (market closed today)` : c.prev_close ? `Previous close ₹${priceFmt(c.prev_close)}` : "")
        : `${RANGES.find((r) => r[0] === range)[1]} change: ${last - base >= 0 ? "+" : ""}${fmt.pct((last - base) / base, { d: 2 })}`;
      lineChart(canvas, {
        labels: c.points.map((p) => p.t),
        series: [{ label: symbol, data: c.points.map((p) => p.v), area: true }],
        yFormat: priceFmt,
        xFormat: (t) => (range === "1y" || range === "6mo" || range === "1mo" || range === "5y"
          ? new Date(t).toLocaleDateString("en-IN", range === "5y" ? { month: "short", year: "2-digit" } : { day: "numeric", month: "short" }) : t),
        tooltipLabel: (_c, v) => `₹${priceFmt(v)}`,
        ref: range === "1d" && c.prev_close ? { value: c.prev_close, label: `Prev close ${priceFmt(c.prev_close)}` } : null,
      });
    } catch (e) { chartNote.textContent = e.message; }
  }

  const important = d.events.filter((e) => e.impact === "high" || e.impact === "medium");
  let evView = important.length ? "important" : "all";
  const evBody = h("div.card-body.flush");
  const drawEvents = () => {
    const rows = evView === "important" ? important : d.events;
    clear(evBody, rows.length ? h("div.feed", rows.map((e) => eventItem(e, { showSymbol: false })))
      : empty("activity", evView === "important" ? "No important events" : "No relevant events yet",
        d.watching ? "News, filings and deals appear here as they're found." : "Add this stock to your watchlist to monitor it."));
  };
  drawEvents();
  const evFilter = segmented([["important", `Important (${important.length})`], ["all", `All (${d.events.length})`]], evView, (v) => { evView = v; drawEvents(); });

  const KIND = { event: "activity", price: "trendUp", movers: "trendUp", digest: "file", ipo: "rocket" };
  const alertsList = d.alerts.length
    ? h("ul.mini-list", d.alerts.map((a) => h("li", h("span.li-ic", icon(KIND[a.kind] || "bell")),
        h("div.li-main", h("div.li-title", a.title), h("div.li-sub", `${a.status === "sent" ? "Sent to Telegram" : a.status} · ${fmt.ago(a.created_at)}`)))))
    : empty("bell", "No alerts for this stock yet", null);
  if (!d.alerts.length) alertsList.classList.add("sm");

  const bseHref = d.bse_code ? `https://www.bseindia.com/stock-share-price/${slug(s.name)}/${encodeURIComponent((s.yahoo || symbol).replace(/(-SM)?\.(BO|NS)$/, "").toLowerCase())}/${d.bse_code}/` : null;
  clear(view,
    pageHero({ icon: "trendUp", back: ["#/watchlist", "Watchlist"], eyebrow: [s.sector || "Stock", d.exchange === "BSE" ? " · BSE only" : ""],
      title: symbol, titleExtra: h("span", { style: { fontSize: "17px", fontWeight: 550, opacity: 0.9 } }, s.name),
      sub: h("div.row.wrap", d.watching ? h("span.badge", icon("eye"), "On your watchlist") : null,
        s.industry && s.industry !== s.sector ? h("span.badge.hide-phone", s.industry) : null,
        d.exchange === "BSE" ? null : h("a.badge", { href: `https://www.nseindia.com/get-quotes/equity?symbol=${encodeURIComponent(symbol)}`, target: "_blank", rel: "noopener noreferrer" }, "NSE", icon("external")),
        bseHref ? h("a.badge", { href: bseHref, target: "_blank", rel: "noopener noreferrer" }, "BSE", icon("external")) : null,
        info.website ? h("a.badge", { href: info.website, target: "_blank", rel: "noopener noreferrer" }, "Website", icon("external")) : null),
      actions: [d.latest_analysis ? h("a.btn", { href: `#/analyzer/${d.latest_analysis.id}` }, icon("file"), "Report card") : null, analyseBtn, watchBtn],
      extra: priceBlock }),
    h("div.grid.cols-main.stock-layout",
      h("div.stack",
        h("div.card.o1", h("div.card-body",
          h("div.row.wrap", segmented(RANGES, range, (r) => { range = r; drawChart(); }), h("span.spacer"), chartNote),
          h("div.mt", chartBox))),
        h("div.o3", section("Events", `News, NSE filings, insider trades and deals the AI judged relevant · newest ${d.events_kept ?? 15} kept`, evBody,
          [evFilter, h("a.btn.ghost.sm.hide-phone", { href: `#/events?symbol=${encodeURIComponent(symbol)}&view=all` }, "Open in feed", icon("chevronRight"))]))),
      h("div.stack",
        h("div.o2", section("Key numbers", "Yahoo Finance", h("div.card-body", stats(info, q)))),
        d.watching ? h("div.o4", settingsCard(s, d.watch, reload)) : null,
        h("div.o5", profileCard(s, d.watching, reload, info.summary)),
        h("div.o6", section("Alerts sent", null, h("div.card-body.flush", alertsList))))));
  drawChart();
  ctx.every(120_000, () => { if (range === "1d") drawChart(); });
}
