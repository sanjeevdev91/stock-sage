// Overview: "what needs my attention today", then my stocks, then market context.
import { get, post } from "../api.js";
import { barChart } from "../charts.js";
import { eventItem, setAlertRules } from "../components.js";
import { icon } from "../icons.js";
import { change, clear, countUp, empty, errorBox, fmt, h, pageHero, section, skeletonRows, toast, withBusy } from "../ui.js";

const todayIST = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

function greeting() {
  const hr = Number(new Date().toLocaleString("en-IN", { hour: "numeric", hour12: false, timeZone: "Asia/Kolkata" }));
  return hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : "Good evening";
}

const PHASE_TEXT = { open: "Market open till 3:30 pm", "pre-open": "Pre-open session", closed: "Market closed" };
const isWeekend = () => ["Sat", "Sun"].includes(new Date().toLocaleDateString("en-US", { weekday: "short", timeZone: "Asia/Kolkata" }));
const dayStatus = (m) => (m.trading_day ? PHASE_TEXT[m.phase] || m.phase : isWeekend() ? "Weekend, market closed"
  : `NSE holiday${m.holiday ? ` (${m.holiday})` : ""}, market closed`);
const shortDay = (d) => (d ? new Date(`${d}T00:00:00+05:30`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "Asia/Kolkata" }) : "");
/** "Prices are Thu 24 Dec's close · next session Mon 28 Dec" when there is no live session. */
const closedNote = (m) => `Prices are the ${shortDay(m.last_session)} close · next session ${m.next_session === todayIST() ? "today 9:15 am" : shortDay(m.next_session)}`;

let animateNumbers = true;   // count tiles up once per page visit, not on every refresh

/** A number that counts up on first paint; later refreshes just set it. */
function num(v, format) {
  const el = h("span");
  if (animateNumbers) countUp(el, v, format); else el.textContent = (format || String)(v);
  return el;
}

function tile({ label, ic, tone, value, note, href, extra }) {
  return h(`${href ? "a.tile.link" : "div.tile"}.tone-${tone}`, href ? { href } : {},
    h("div.label", h("span.chip-ic", icon(ic)), label), href ? h("span.go", icon("chevronRight")) : null,
    h("div.value", value), extra || null, note ? h("div.note", note) : null);
}

function breadth(up, down, flat) {
  const total = up + down + flat || 1;
  return h("div.breadth", { role: "img", "aria-label": `${up} up, ${down} down, ${flat} unchanged` },
    up ? h("span.b-up", { style: { width: `${(up / total) * 100}%` } }) : null,
    flat ? h("span.b-flat", { style: { width: `${(flat / total) * 100}%` } }) : null,
    down ? h("span.b-down", { style: { width: `${(down / total) * 100}%` } }) : null);
}

function tiles(o, ipos, m) {
  const w = o.watchlist;
  const live = !m || m.session_live;
  const priced = w.filter((r) => typeof r.change_pct === "number");
  const up = priced.filter((r) => r.change_pct > 0).length, down = priced.filter((r) => r.change_pct < 0).length;
  const avg = priced.length ? priced.reduce((s, r) => s + r.change_pct, 0) / priced.length : null;

  const items = (ipos && ipos.items) || [];
  const open = items.filter((i) => i.status === "open");
  const closing = open.filter((i) => i.end_date === todayIST()).length;
  const upcoming = items.filter((i) => i.status === "upcoming").length;
  const worth = open.filter((i) => i.verdict && ["apply", "apply_small"].includes(i.verdict.verdict)).length;

  return [
    live ? tile({ label: "Watchlist today", ic: "eye", tone: "blue", href: "#/watchlist",
      value: !w.length ? "No stocks" : priced.length ? h("span", h("span.up", num(up)), h("span.unit", " up  "), h("span.down", num(down)), h("span.unit", " down")) : `${w.length} stocks`,
      extra: priced.length ? breadth(up, down, priced.length - up - down) : null,
      note: !w.length ? "Add stocks to begin" : priced.length ? h("span", "Average move ", change(avg)) : "Prices arrive within a few minutes" })
      : tile({ label: "Watchlist", ic: "eye", tone: "blue", href: "#/watchlist",
        value: !w.length ? "No stocks" : h("span", num(w.length), h("span.unit", ` stock${w.length > 1 ? "s" : ""}`)),
        note: !w.length ? "Add stocks to begin" : closedNote(m) }),
    tile({ label: "Important · 24h", ic: "activity", tone: "violet", href: "#/events", value: num(o.stats.important_24h),
      note: `${o.stats.events_24h} relevant in total` }),
    tile({ label: "Alerts · 24h", ic: "bell", tone: "amber", href: "#/events?tab=alerts", value: num(o.stats.alerts_24h),
      note: o.stats.pending ? `${o.stats.pending} events awaiting AI review` : "Every event reviewed" }),
    tile({ label: "IPOs", ic: "rocket", tone: "orange", href: "#/ipo", value: open.length ? h("span", num(open.length), h("span.unit", " open")) : "None open",
      note: [closing ? `${closing} closing today` : null, worth ? `${worth} worth applying` : null, upcoming ? `${upcoming} upcoming` : null]
        .filter(Boolean).join(" · ") || "See recent listings" }),
  ];
}

function watchTable(rows, live = true) {
  if (!rows.length) {
    return empty("eye", "Your watchlist is empty", "Add NSE or BSE stocks to monitor their news, filings and price moves.",
      h("a.btn.primary", { href: "#/watchlist" }, icon("plus"), "Add stocks"));
  }
  // Biggest movers first, either direction: that's what you scan for.
  // (No session today: alphabetical, and no "Today" column; the change would be the last session's.)
  const sorted = live ? [...rows].sort((a, b) => Math.abs(b.change_pct ?? 0) - Math.abs(a.change_pct ?? 0)) : rows;
  return h("div.table-wrap", h("table.t.compact",
    h("thead", h("tr", h("th", "Stock"), h("th.num", live ? "Price" : "Last close"), live ? h("th.num", "Today") : null, h("th.hide-sm", "52-week range"), h("th.num.hide-sm", "Events 24h"))),
    h("tbody", sorted.map((r) => {
      const pos = r.year_high && r.year_low && r.price && r.year_high > r.year_low ? (r.price - r.year_low) / (r.year_high - r.year_low) : null;
      return h("tr.click", { onclick: () => { location.hash = `#/stock/${encodeURIComponent(r.symbol)}`; } },
        h("td", h("div.sym", r.symbol), h("div.name", r.name)),
        h("td.num", fmt.inr(r.price)),
        live ? h("td.num", change(r.change_pct, { pill: true })) : null,
        h("td.hide-sm", pos === null ? h("span.faint", "—") : h("div.range52", { title: `Low ${fmt.inr(r.year_low)} · High ${fmt.inr(r.year_high)}` },
          h("div.mark", { style: { left: `${Math.max(0, Math.min(1, pos)) * 100}%` } }))),
        h("td.num.hide-sm", r.important_24h ? h("span.badge.accent", `${r.important_24h} important`) : r.events_24h ? String(r.events_24h) : h("span.faint", "0")));
    }))));
}

const KIND_ICON = { event: "activity", price: "trendUp", digest: "file", system: "server", ipo: "rocket", movers: "trendUp" };
const DELIVERY = { sent: "Sent to Telegram", logged: "Logged (Telegram off)", skipped: "Not sent", reported: "In morning report" };

function alertList(alerts) {
  if (!alerts.length) return empty("bell", "No alerts yet", "Alerts land here and on Telegram when something important happens.");
  return h("ul.mini-list", alerts.slice(0, 6).map((a) => h("li",
    h(`span.li-ic.k-${a.kind}`, icon(KIND_ICON[a.kind] || "bell")),
    h("div.li-main", h("div.li-title", a.title || a.kind),
      h("div.li-sub", [a.symbol, DELIVERY[a.status] || a.status, fmt.ago(a.created_at)].filter(Boolean).join(" · "))))));
}

function ipoList(ipos) {
  const items = ((ipos && ipos.items) || []).filter((i) => i.status === "open" || i.status === "upcoming")
    .sort((a, b) => (a.status === b.status ? (a.status === "open" ? a.end_date : a.start_date).localeCompare(b.status === "open" ? b.end_date : b.start_date) : a.status === "open" ? -1 : 1))
    .slice(0, 4);
  if (!items.length) return empty("rocket", "No open or upcoming IPOs", null);
  const day = (d) => new Date(`${d}T00:00:00+05:30`).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
  const V = { apply: ["up", "Apply"], apply_small: ["up", "Apply small"], avoid: ["down", "Avoid"], wait: ["faint", "Wait"] };
  return h("ul.mini-list", items.map((i) => {
    const v = i.verdict && V[i.verdict.verdict];
    return h("li", h("a.li-link", { href: `#/ipo/${encodeURIComponent(i.symbol)}` },
      h(`span.li-ic.k-ipo${i.status === "open" ? "-open" : ""}`, icon(i.status === "open" ? "clock" : "rocket")),
      h("div.li-main", h("div.li-title", i.name),
        h("div.li-sub", `${i.kind === "sme" ? "SME" : "Main board"} · ${i.status === "open" ? (i.end_date === todayIST() ? "Closes today" : `Closes ${day(i.end_date)}`) : `Opens ${day(i.start_date)}`}`)),
      h("div.li-end", v ? h(`span.verdict-mini.${v[0]}`, v[1]) : h("span.small.faint", i.status === "open" ? "No verdict" : ""))));
  }));
}

function flowsChart(canvas, flows) {
  const days = [...new Set(flows.map((f) => f.date))].sort().slice(-10);
  const val = (d, c) => { const r = flows.find((f) => f.date === d && f.category === c); return r ? r.net : null; };
  barChart(canvas, {
    labels: days,
    series: [{ label: "FII net", data: days.map((d) => val(d, "FII")), slot: 0 }, { label: "DII net", data: days.map((d) => val(d, "DII")), slot: 1 }],
    yFormat: (v) => fmt.crore(v),
    xFormat: (d) => new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "short" }),
    tooltipTitle: (d) => fmt.date(d),
  });
}

function marketBody(m, canvas) {
  const idx = m.indices.filter((i) => i.price);
  const last = m.flows.reduce((d, f) => (f.date > d ? f.date : d), "");
  const short = (d) => fmt.date(d).replace(/ \d{4}$/, "");
  const net = (c) => (m.flows.find((f) => f.date === last && f.category === c) || {}).net;
  const flowVal = (v) => (typeof v === "number" ? h("span.chg", { class: v >= 0 ? "up" : "down" }, `${v >= 0 ? "▲" : "▼"} ${fmt.crore(Math.abs(v))}`) : "—");
  return h("div",
    idx.length ? h("div.pulse-idx", idx.map((i) => h("div", { title: `Updated ${fmt.ago(i.updated_at)}` }, h("div.n", i.label),
      h("div.v", fmt.num(i.price, i.key === "INDIAVIX" ? 2 : 0), i.day_live ? change(i.change_pct) : h("span.faint.small", " close"))))) : null,
    h("div.card-body",
      h("div.row", { style: { justifyContent: "space-between", marginBottom: "10px" } }, h("h3", "FII / DII net flows"),
        h("span.small.faint", last ? `Cash market · ${short(last)}` : "Cash market")),
      m.flows.length ? [
        h("div.flow-nums",
          h("div", h("div.k", "FII net"), h("div.v", flowVal(net("FII")))),
          h("div", h("div.k", "DII net"), h("div.v", flowVal(net("DII"))))),
        m.flows_expected && last < m.flows_expected ? h("div.small.faint.mb-s", `${short(m.flows_expected)} figures not fetched from NSE yet`) : null,
        h("div.chart-box.sm", canvas),
      ] : empty("clock", "No flow data yet", "NSE publishes FII/DII figures after 6 pm on trading days.")));
}

function summaryLine(o) {
  const n = o.stats.important_24h, a = o.stats.alerts_24h, w = o.watchlist.length;
  if (!w) return "Add the stocks you own or follow, and Stock Sage will watch their news, filings and price moves for you.";
  return `${n ? `${n} important event${n > 1 ? "s" : ""}` : "No important events"} in the last 24 hours across your ${w} stock${w > 1 ? "s" : ""}` +
    `${a ? `, ${a} alert${a > 1 ? "s" : ""} sent.` : ". No alerts sent."}`;
}

export async function render(view, _route, ctx) {
  animateNumbers = true;
  const dateLine = h("span", new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", timeZone: "Asia/Kolkata" }));
  const sub = h("span", "Loading today's picture…");
  const checkBtn = h("button.btn", { onclick: (e) => withBusy(e.currentTarget, async () => {
    try { await post("/jobs/cycle/run"); toast("Checking prices, news and NSE filings now. New events appear after AI review.", "success"); setTimeout(load, 60_000); }
    catch (err) { toast(err.message, "error"); }
  }) }, icon("refresh"), "Check now");
  const heroStats = h("div.hero-stats");
  const head = pageHero({ icon: "sparkles", eyebrow: dateLine, title: greeting(), sub,
    actions: [checkBtn, h("a.btn.primary", { href: "#/watchlist" }, icon("plus"), "Add stocks")], extra: heroStats });
  const tilesBox = h("div.tiles", [0, 1, 2, 3].map(() => h("div.tile", h("div.skel", { style: { width: "50%" } }), h("div.skel.mt-s", { style: { height: "26px", width: "70%" } }))));
  const evBody = h("div.card-body.flush", skeletonRows(5));
  const watchBody = h("div.card-body.flush", skeletonRows(5));
  const marketBox = h("div.card-body.flush", skeletonRows(4));
  const alertsBody = h("div.card-body.flush", skeletonRows(3));
  const ipoBody = h("div.card-body.flush", skeletonRows(2));
  const flowsCanvas = h("canvas", { role: "img", "aria-label": "FII and DII net flows, last 10 trading days" });
  const marketSub = h("div.sub", "Indices and institutional flows");
  const watchSub = h("span", "Biggest moves first");

  const more = (href, label) => h("a.btn.ghost.sm", { href }, label, icon("chevronRight"));
  clear(view, head, tilesBox,
    h("div.grid.cols-main.mt.top",
      h("div.stack",
        section("Needs your attention", "High & medium impact events · last 3 days", evBody, more("#/events", "All events")),
        section("Your stocks", watchSub, watchBody, more("#/watchlist", "Manage"))),
      h("div.stack",
        section("Market", marketSub, marketBox),
        section("Recent alerts", null, alertsBody, more("#/events?tab=alerts", "History")),
        section("IPOs", "Open and upcoming", ipoBody, more("#/ipo", "All IPOs")))));

  async function load() {
    try {
      const [o, m, ipos] = await Promise.all([get("/overview"), get("/market"), get("/ipos").catch(() => null)]);
      clear(dateLine, `${new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", timeZone: "Asia/Kolkata" })} · ${dayStatus(m)}`);
      clear(sub, summaryLine(o));
      setAlertRules(o.alert_rules);
      const idx = m.indices.filter((i) => i.price && i.key !== "INDIAVIX").slice(0, 3);
      clear(heroStats, idx.map((i) => h("div.hero-stat", h("div.k", i.label),
        h("div.v", fmt.num(i.price, 0), " ", h("span", { style: { fontSize: "12.5px", fontWeight: 650, opacity: .9 } },
          i.day_live ? `${i.change_pct > 0 ? "▲" : i.change_pct < 0 ? "▼" : ""} ${fmt.pctPts(Math.abs(i.change_pct ?? 0), { sign: false })}` : "close")))),
        o.stats.holdings ? h("div.hero-stat", h("div.k", "Holdings tracked"), h("div.v", String(o.stats.holdings))) : null);
      clear(tilesBox, tiles(o, ipos, m));
      clear(evBody, o.important_events.length
        ? h("div.feed", o.important_events.slice(0, 6).map((e) => eventItem(e, { compact: true })))
        : empty("check", "All quiet", "No high or medium impact news in the last 3 days."));
      clear(watchBody, watchTable(o.watchlist, m.session_live));
      clear(watchSub, m.session_live ? "Biggest moves first" : closedNote(m));
      clear(alertsBody, alertList(o.recent_alerts));
      clear(ipoBody, ipoList(ipos));
      clear(marketSub, m.trading_day && m.phase !== "closed" ? dayStatus(m) : `${dayStatus(m)} · last close shown`);
      clear(marketBox, marketBody(m, flowsCanvas));
      if (m.flows.length) flowsChart(flowsCanvas, m.flows);
      animateNumbers = false;
    } catch (e) {
      clear(evBody, errorBox(e, load));
    }
  }
  await load();
  ctx.every(60_000, load);
  const onChange = () => load();
  window.addEventListener("watchlist-changed", onChange);
  ctx.onLeave(() => window.removeEventListener("watchlist-changed", onChange));
}
