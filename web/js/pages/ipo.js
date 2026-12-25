// IPO Analysis: NSE main-board & SME IPOs, and per IPO: apply or not, sell on listing or hold.
import { get, post } from "../api.js";
import { icon } from "../icons.js";
import { change, clear, empty, errorBox, fmt, h, section, segmented, skeletonRows, statusTag, toast, withBusy, pageHero } from "../ui.js";

const VERDICT = {
  apply: ["good", "Apply"],
  apply_small: ["warning", "Apply small (1 lot)"],
  avoid: ["critical", "Avoid"],
  wait: ["neutral", "Wait for more data"],
};
const HORIZON = {
  listing_gain: "Sell on listing",
  long_term: "Hold for the long term",
  both: "Book part on listing, hold the rest",
  none: "",
};
const STAGE = { open: "Open now", upcoming: "Upcoming", closed: "Closed · awaiting listing", listed: "Listed" };
const CATS = [["qib", "QIB (institutions)"], ["nii", "NII (HNIs)"], ["bnii", "  NII above ₹10 L"], ["snii", "  NII ₹2–10 L"],
  ["retail", "Retail"], ["employee", "Employees"], ["shareholder", "Shareholders"], ["total", "Total"]];

const day = (d) => (d ? new Date(`${d}T00:00:00+05:30`).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" }) : "—");
const todayIST = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const daysTo = (d) => Math.round((new Date(`${d}T00:00:00+05:30`) - new Date(`${todayIST()}T00:00:00+05:30`)) / 864e5);
const board = (it) => h("span.badge.kind", it.kind === "sme" ? "SME" : "Main board");

function closesText(it) {
  if (it.status === "upcoming") {
    const n = daysTo(it.start_date);
    return n <= 1 ? `Opens ${n === 1 ? "tomorrow" : "today"}` : `Opens ${day(it.start_date)}`;
  }
  if (it.status === "open") {
    const n = daysTo(it.end_date);
    return n <= 0 ? "Closes today, 5 pm" : n === 1 ? "Closes tomorrow" : `Closes ${day(it.end_date)}`;
  }
  if (it.status === "closed") {
    return it.listing_date ? `Lists ${day(it.listing_date)}` : it.expected_listing ? `Lists ~${day(it.expected_listing)}` : `Closed ${day(it.end_date)}`;
  }
  return `Listed ${day(it.listing_date)}`;
}

function verdictTag(v) {
  if (!v || !v.verdict) return null;
  const [sev, label] = VERDICT[v.verdict] || ["neutral", v.verdict];
  return statusTag(sev, label);
}

const subText = (it) => (typeof it.subscription === "number" ? fmt.x(it.subscription, it.subscription >= 10 ? 1 : 2) : "—");
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
/** GMP as a short cell: "+12.5%" coloured, with the ₹ premium as a tooltip. */
function gmpCell(g) {
  if (!g || (!isNum(g.pct) && !isNum(g.rs))) return h("span.faint", { title: "No grey-market premium in recent headlines" }, "—");
  return h("span", { title: `${isNum(g.rs) ? `GMP ₹${fmt.num(g.rs, 0)}` : "GMP"}${g.published_at ? ` · ${fmt.ago(g.published_at)}` : ""} · unofficial` },
    isNum(g.pct) ? change(g.pct, { d: 1 }) : `₹${fmt.num(g.rs, 0)}`);
}

// ── List ────────────────────────────────────────────────────────────────
function openCard(it) {
  const c = it.categories || {};
  const parts = [["QIB", c.qib], ["NII", c.nii], ["Retail", c.retail]].filter(([, v]) => typeof v === "number");
  return h("a.card.ipo-card", { href: `#/ipo/${encodeURIComponent(it.symbol)}` },
    h("div.ipo-card-top",
      h("div", { style: { minWidth: 0 } }, h("div.ipo-name", it.name), h("div.row.small.muted.mt-s", h("span.strong", it.symbol), board(it))),
      h("span.badge.accent.nowrap", icon("clock"), closesText(it))),
    h("div.kv.ipo-kv",
      h("div", h("div.k", "Price band"), h("div.v", it.price_band || "—")),
      h("div", h("div.k", "Min. investment"), h("div.v", it.min_investment ? fmt.inr(it.min_investment, 0) : "—"),
        it.lot ? h("div.small.faint", `${it.lot} shares a lot`) : null),
      h("div", h("div.k", "Subscribed"), h("div.v", subText(it)),
        parts.length ? h("div.small.faint", parts.map(([k, v]) => `${k} ${fmt.x(v, v >= 10 ? 0 : 1)}`).join(" · ")) : null),
      h("div", h("div.k", "GMP"), h("div.v", gmpCell(it.gmp)),
        it.gmp && isNum(it.gmp.est_listing) ? h("div.small.faint", `Est. listing ${fmt.inr(it.gmp.est_listing, 0)}`) : h("div.small.faint", "Grey market, unofficial"))),
    h("div.ipo-card-foot",
      it.verdict ? h("div.row.wrap", verdictTag(it.verdict),
        it.verdict.horizon && it.verdict.horizon !== "none" ? h("span.small.muted", HORIZON[it.verdict.horizon]) : null)
        : it.analysis_status === "running" ? h("span.row.small.muted", h("span.spinner"), "Analysing…")
          : h("span.small.muted", "No verdict yet — open to analyse"),
      h("span.spacer"), icon("chevronRight")));
}

function ipoTable(items, kind) {
  const go = (it) => { location.hash = `#/ipo/${encodeURIComponent(it.symbol)}`; };
  const cols = {
    upcoming: [["Company"], ["Opens"], ["Closes", "hide-sm"], ["Price band", "num"], ["Min. investment", "num hide-sm"], ["Issue size", "num hide-sm"], ["GMP", "num"]],
    closed: [["Company"], ["Closed", "hide-sm"], ["Lists on"], ["Subscribed", "num"], ["GMP", "num"], ["Verdict", "hide-sm"]],
    listed: [["Company"], ["Listed", "hide-sm"], ["Issue price", "num hide-sm"], ["Subscribed", "num hide-sm"], ["GMP before", "num hide-sm"], ["Listing gain", "num"], ["Now", "num"]],
  }[kind];
  const row = (it) => {
    const name = h("td", h("div.sym", it.name), h("div.row.small.muted", it.symbol, board(it)));
    const l = it.listing || {};
    const cells = {
      upcoming: [h("td.nowrap", day(it.start_date)), h("td.nowrap.hide-sm", day(it.end_date)), h("td.num", it.price_band || "—"),
        h("td.num.hide-sm", it.min_investment ? fmt.inr(it.min_investment, 0) : "—"),
        h("td.num.hide-sm", it.issue_size_cr ? fmt.crore(it.issue_size_cr) : "—"), h("td.num", gmpCell(it.gmp))],
      closed: [h("td.nowrap.hide-sm", day(it.end_date)),
        h("td.nowrap", it.listing_date ? day(it.listing_date) : it.expected_listing ? `~${day(it.expected_listing)}` : "—"), h("td.num", subText(it)),
        h("td.num", gmpCell(it.gmp)), h("td.hide-sm", verdictTag(it.verdict) || h("span.faint", "—"))],
      listed: [h("td.nowrap.hide-sm", day(it.listing_date)), h("td.num.hide-sm", fmt.inr(it.issue_price || it.price_high, 0)), h("td.num.hide-sm", subText(it)),
        h("td.num.hide-sm", gmpCell(it.gmp)),
        h("td.num", { title: "Listing-day open vs the issue price" }, change(l.gain_open_pct, { d: 1 })), h("td.num", change(l.gain_now_pct, { d: 1 }))],
    }[kind];
    return h("tr.click", { onclick: () => go(it) }, name, ...cells);
  };
  return h("div.table-wrap", h("table.t.compact",
    h("thead", h("tr", cols.map(([label, cls]) => h("th", { class: cls || "" }, label)))),
    h("tbody", items.map(row))));
}

function listedSection(listed) {
  const LIMIT = 10;
  const body = h("div", ipoTable(listed.slice(0, LIMIT), "listed"));
  const more = listed.length > LIMIT ? h("button.btn.ghost.sm", { onclick: () => { clear(body, ipoTable(listed, "listed")); more.remove(); } },
    `Show all ${listed.length}`, icon("chevronDown")) : null;
  return section("Recently listed", "Listing gain = listing-day open vs the issue price; Now = last close vs the issue price", body, more);
}

async function renderList(view, query, ctx) {
  let filter = query.get("board") || "all";
  const status = h("span.small.faint");
  const refreshBtn = h("button.btn.sm", { onclick: async () => {
    await withBusy(refreshBtn, () => post("/ipos/refresh"));
    toast("Refreshing from NSE — new numbers appear in a minute", "info");
    setTimeout(load, 20_000);
  } }, icon("refresh"), "Refresh");
  const body = h("div", skeletonRows(4));
  clear(view,
    pageHero({ icon: "rocket", eyebrow: "Research", title: "IPO Analysis",
      sub: "NSE main-board and SME IPOs: whether to apply, and whether to sell on listing or hold.",
      actions: [status, segmented([["all", "All"], ["mainboard", "Main board"], ["sme", "SME"]], filter, (v) => { filter = v; draw(); }), refreshBtn] }),
    body);

  let data = null;
  function draw() {
    if (!data) return;
    const items = data.items.filter((it) => filter === "all" || it.kind === filter);
    const by = (s) => items.filter((it) => it.status === s);
    const open = by("open"), upcoming = by("upcoming"), closed = by("closed"), listed = by("listed");
    clear(status, data.refreshing ? "Updating from NSE…" : "");
    if (!items.length) {
      clear(body, empty("info", "No IPOs right now", "NSE has no open or upcoming IPOs on this board. Check back later."));
      return;
    }
    clear(body,
      open.length ? h("div", h("h2.section-title", "Open now", h("span.count", String(open.length))),
        h("div.grid.ipo-grid", open.map(openCard))) : null,
      upcoming.length ? h("div.mt", section("Upcoming", "Announced on NSE, bidding not open yet", ipoTable(upcoming, "upcoming"))) : null,
      closed.length ? h("div.mt", section("Closed · awaiting listing", "Allotment and listing usually follow within 3 working days", ipoTable(closed, "closed"))) : null,
      listed.length ? h("div.mt", listedSection(listed)) : null,
      h("p.small.faint.mt", "Data: NSE (issue details, subscription), RHP offer documents, Google News (grey-market premium). ",
        "Grey-market premium is unofficial. This is research help, not investment advice."));
  }
  async function load() {
    try {
      data = await get("/ipos");
      draw();
      if (data.refreshing) setTimeout(() => { if (location.hash.startsWith("#/ipo")) load(); }, 15_000);
    } catch (e) {
      clear(body, errorBox(e, load));
    }
  }
  await load();
  ctx.every(5 * 60_000, load);
}

// ── Detail ──────────────────────────────────────────────────────────────
function subscriptionBars(cats) {
  const rows = CATS.filter(([k]) => typeof cats[k] === "number");
  if (!rows.length) return empty("clock", "No subscription data yet", "NSE publishes bids once bidding opens.");
  const max = Math.max(...rows.map(([k]) => cats[k]), 1);
  return h("div.sub-bars",
    rows.map(([k, label]) => h(`div.sub-row${k === "total" ? ".total" : ""}`,
      h("div.sub-label", { class: label.startsWith("  ") ? "indent" : "" }, label.trim()),
      h("div.sub-track", h("div.sub-fill", { style: { width: `${Math.max(1.5, (cats[k] / max) * 100)}%` } })),
      h("div.sub-val", fmt.x(cats[k], cats[k] >= 10 ? 1 : 2)))),
    cats.as_of ? h("div.small.faint.mt-s", `NSE${cats.qib === undefined ? "" : " + BSE"} bids, as of ${cats.as_of} IST · times the shares on offer`) : null);
}

function facts(d) {
  const x = d.details || {};
  const kv = (k, v, note) => h("div", h("div.k", k), h("div.v", v ?? "—"), note ? h("div.small.faint", note) : null);
  return h("div.kv",
    kv("Price band", d.price_band, d.issue_price ? `Final price ${fmt.inr(d.issue_price, 0)}` : null),
    kv("Lot", x.lot ? `${x.lot} shares` : null, x.min_investment ? `${fmt.inr(x.min_investment, 0)} per lot` : null),
    kv("Issue size", x.issue_size_cr ? fmt.crore(x.issue_size_cr) : null, d.issue_type),
    kv("Fresh issue / OFS", typeof x.ofs_pct === "number" ? `${100 - x.ofs_pct}% / ${x.ofs_pct}%` : null,
      "Fresh = money for the company; OFS = existing holders selling"),
    kv("Bidding", `${day(d.start_date)} – ${day(d.end_date)}`),
    kv("Listing", d.listing_date ? day(d.listing_date) : d.expected_listing ? `~${day(d.expected_listing)}` : "Not fixed yet",
      d.listing_date ? null : "Expected: 3rd working day after bidding closes"),
    kv("Lead managers", x.lead_managers),
    kv("Registrar", x.registrar, "Check your allotment here"));
}

function listingCard(l, d) {
  const price = d.issue_price || d.price_high;
  const g = d.gmp;
  const lot = d.details && d.details.lot;
  const perLot = lot && isNum(l.listing_open) && price ? (l.listing_open - price) * lot : null;
  const vsGmp = g && isNum(g.pct) && isNum(l.gain_open_pct)
    ? `The grey market expected about ${g.pct > 0 ? "+" : ""}${fmt.num(g.pct, 1)}%; it listed at ${l.gain_open_pct > 0 ? "+" : ""}${fmt.num(l.gain_open_pct, 1)}%${
      Math.abs(l.gain_open_pct - g.pct) < 3 ? " — close to the GMP." : l.gain_open_pct > g.pct ? " — better than the GMP." : " — below the GMP."}` : null;
  return section("Listing performance", `vs the issue price of ${fmt.inr(price, 0)}`, h("div.card-body",
    h("div.kv",
      h("div", h("div.k", "Listing gain (open)"), h("div.v.strong", change(l.gain_open_pct, { d: 1, pill: true })), h("div.small.faint", l.open_missing ? `No opening trade on record; day-one close ${fmt.inr(l.listing_open)}` : `Opened at ${fmt.inr(l.listing_open)}`)),
      h("div", h("div.k", "Listing-day close"), h("div.v", change(l.gain_close_pct, { d: 1 })), h("div.small.faint", fmt.inr(l.listing_close))),
      h("div", h("div.k", `Now (${day(l.last_date)} close)`), h("div.v", change(l.gain_now_pct, { d: 1 })), h("div.small.faint", fmt.inr(l.last_close))),
      perLot !== null ? h("div", h("div.k", "Per lot at the open"), h("div.v", { class: perLot >= 0 ? "up" : "down" }, `${perLot >= 0 ? "+" : "−"}${fmt.inr(Math.abs(perLot), 0)}`),
        h("div.small.faint", `${lot} shares a lot`)) : null),
    vsGmp ? h("div.callout.mt", icon("info"), h("div", vsGmp)) : null));
}

/** "14 Dec · ₹65 (+51%)", or "14 Dec · +51%" when the headline gave only a percentage. */
function gmpChip(x) {
  const pct = isNum(x.pct) ? `${x.pct > 0 ? "+" : ""}${fmt.num(x.pct, 0)}%` : "";
  const value = isNum(x.rs) ? `₹${fmt.num(x.rs, 0)}${pct ? ` (${pct})` : ""}` : pct;
  return [x.published_at ? day(x.published_at.slice(0, 10)) : null, value].filter(Boolean).join(" · ");
}

function gmpCard(g, d) {
  const price = d.issue_price || d.price_high;
  const body = !g || (!isNum(g.pct) && !isNum(g.rs))
    ? h("div", h("span.faint", d.refreshing && d.refreshing.includes("gmp") ? "Checking the latest headlines…" : "No grey-market premium mentioned in recent headlines."),
      g && g.checked_at ? h("div.small.faint.mt-s", `Checked ${fmt.ago(g.checked_at)}`) : null)
    : h("div",
      h("div.gmp-value", isNum(g.rs) ? `₹${fmt.num(g.rs, 0)}` : "—",
        isNum(g.pct) ? h("span.muted", ` ≈ ${g.pct > 0 ? "+" : ""}${fmt.num(g.pct, 1)}% over ${d.issue_price ? "the issue price" : "the upper band"}`) : null),
      isNum(g.est_listing) && price ? h("div.small.mt-s", "Estimated listing price ", h("strong", fmt.inr(g.est_listing, 0)), ` (issue ${fmt.inr(price, 0)})`) : null,
      g.headline ? h("div.small.muted.mt-s", `“${g.headline}”`) : null,
      h("div.small.faint", [g.published_at ? fmt.ago(g.published_at) : null, g.checked_at ? `checked ${fmt.ago(g.checked_at)}` : null].filter(Boolean).join(" · ")),
      (g.history || []).length > 1 ? h("div.gmp-trend.mt-s", h("div.k.small.muted", "Recent GMP"),
        h("div.row.wrap", { style: { gap: "6px" } }, [...g.history].reverse().map((x) => h("span.badge", { title: x.headline || "" },
          gmpChip(x))))) : null);
  return section("Grey-market premium (GMP)", d.status === "listed" ? "The last figure before listing · unofficial" : "From news headlines, rechecked every 3 hours · unofficial, treat as a hint",
    h("div.card-body", body));
}

/** The banner's figure: listing gain once listed, else the GMP. */
function heroFigure(d) {
  const l = d.listing, g = d.gmp;
  if (d.status === "listed") {
    if (l && isNum(l.gain_open_pct)) {
      return h("div.quote-hero", h("span.px", `${l.gain_open_pct > 0 ? "+" : ""}${fmt.num(l.gain_open_pct, 1)}%`),
        h("span.chg-pill.chg", { class: l.gain_now_pct >= 0 ? "up" : "down" }, `Now ${l.gain_now_pct > 0 ? "+" : ""}${fmt.num(l.gain_now_pct, 1)}%`),
        h("span.small.faint", `Listing gain on ${day(d.listing_date)} (${l.open_missing ? "day-one close" : "open"} ${fmt.inr(l.listing_open)} vs issue ${fmt.inr(d.issue_price || d.price_high, 0)})`));
    }
    return h("div.quote-hero", h("span.small", "Listing prices are being fetched…"));
  }
  if (g && isNum(g.pct)) {
    return h("div.quote-hero", h("span.px", `GMP ${g.pct > 0 ? "+" : ""}${fmt.num(g.pct, 1)}%`),
      isNum(g.rs) ? h("span.chg-pill.chg", { class: g.rs >= 0 ? "up" : "down" }, `₹${fmt.num(g.rs, 0)} a share`) : null,
      isNum(g.est_listing) ? h("span.small.faint", `Est. listing ${fmt.inr(g.est_listing, 0)} · unofficial`) : null);
  }
  return null;
}

function verdictCard(d, onAnalyse) {
  const a = d.analysis;
  const running = d.analysis_status === "running";
  const btn = h(`button.btn${a ? "" : ".primary"}`, { onclick: () => onAnalyse(btn), disabled: running },
    icon(a ? "refresh" : "sparkles"), a ? "Re-analyse" : "Get the verdict");
  if (running) {
    return h("div.card.verdict-card", h("div.card-body.row", h("span.spinner"),
      h("div", h("div.strong", "Analysing…"), h("div.small.muted", d.analysis_progress || "Working"))));
  }
  if (!a) {
    return h("div.card.verdict-card", h("div.card-body.row.wrap",
      h("div", { style: { flex: 1, minWidth: "240px" } }, h("div.strong", "Should you apply? Sell on listing or hold?"),
        h("div.small.muted", d.ai
          ? "Reads the live subscription, the grey-market premium and the offer document (RHP), then gives a verdict. Takes about 30 seconds."
          : "No AI key is set, so the verdict uses subscription, grey-market premium and issue structure only. Add a free Groq or Gemini key for the full view."),
        d.analysis_error ? h("div.small.down.mt-s", d.analysis_error) : null),
      btn));
  }
  const [sev, label] = VERDICT[a.verdict] || ["neutral", a.verdict];
  const when = a.stage === "open" && typeof a.subscription === "number" ? ` when it was ${fmt.x(a.subscription)} subscribed` : "";
  return h(`div.card.verdict-card.${sev}`,
    h("div.card-body",
      h("div.row.wrap", { style: { gap: "12px" } },
        h("div.verdict-main", statusTag(sev, label),
          a.horizon && a.horizon !== "none" ? h("span.badge.accent", HORIZON[a.horizon]) : null,
          h("span.badge", `${a.confidence || "low"} confidence`)),
        h("span.spacer"), btn),
      h("div.verdict-line", a.one_liner),
      a.plan ? h("div.plan", h("div.k", icon("check"), "What to do"), h("div", a.plan)) : null,
      h("div.small.faint.mt-s",
        `Analysed ${fmt.ago(d.analysis_at)}${when}`,
        a.model ? ` · ${a.model.split(":").pop()}` : " · rule-based (no AI)",
        a.ai_error ? " · AI unavailable, rule-based fallback" : "")));
}

/** One line with a tone dot: good ▲, bad ▼, neutral –. The icon carries the meaning, not only the colour. */
const signal = (tone, text) => h("div.signal", h(`span.sig-dot.${tone}`, icon(tone === "good" ? "up" : tone === "bad" ? "down" : "minus")), h("span", text));

function textCard(title, text, ic) {
  return text ? section(title, null, h("div.card-body", h("p.prose", text)), ic ? icon(ic) : null) : null;
}

async function renderDetail(view, symbol, ctx) {
  const holder = h("div", skeletonRows(6));
  clear(view, holder);
  let poll = null;

  async function analyse(btn) {
    try {
      await withBusy(btn, () => post(`/ipos/${encodeURIComponent(symbol)}/analyse`));
      await load();
    } catch (e) { toast(e.message, "error"); }
  }

  async function load() {
    let d;
    try {
      d = await get(`/ipos/${encodeURIComponent(symbol)}`);
    } catch (e) {
      clear(holder, errorBox(e, load));
      return;
    }
    const a = d.analysis || {};
    const sig = (a.signals && a.signals.points) || [];
    const g = d.gmp || a.gmp;
    clear(holder,
      pageHero({ icon: "rocket", back: ["#/ipo", "All IPOs"], eyebrow: [STAGE[d.status], " · ", closesText(d)], title: d.name,
        sub: h("div.row.wrap", h("span.badge.sym-chip", d.symbol), board(d), d.price_band ? h("span.badge", `Band ${d.price_band}`) : null),
        actions: [
          d.details?.rhp_url ? h("a.btn.sm", { href: d.details.rhp_url, target: "_blank", rel: "noopener" }, icon("file"), "Offer document") : null,
          h("a.btn.sm", { href: `https://www.nseindia.com/market-data/issue-information?symbol=${encodeURIComponent(d.symbol)}&series=${d.kind === "sme" ? "SME" : "EQ"}&type=Active`, target: "_blank", rel: "noopener" }, icon("external"), "NSE")],
        extra: heroFigure({ ...d, gmp: g }) }),
      d.status === "listed" && d.listing ? h("div", listingCard(d.listing, { ...d, gmp: g })) : null,
      h(d.status === "listed" && d.listing ? "div.mt" : "div", verdictCard(d, analyse)),
      h("div.grid.cols-2.mt",
        section("Subscription", d.status === "open" ? "Live — updates hourly while bidding is open" : "Times subscribed by investor category",
          h("div.card-body", subscriptionBars(d.categories || {}))),
        section("Issue facts", null, h("div.card-body", facts(d)))),
      a.listing_view || a.long_term_view ? h("div.grid.cols-2.mt",
        textCard("Listing prospects", a.listing_view, null), textCard("Long-term view", a.long_term_view, null)) : null,
      a.valuation || (a.key_numbers || []).length ? h("div.grid.cols-2.mt",
        textCard("Valuation", a.valuation),
        (a.key_numbers || []).length ? section("Key numbers", "From the offer document and NSE", h("div.card-body",
          h("div.kv", a.key_numbers.map((k) => h("div", h("div.k", k.label), h("div.v", k.value)))))) : null) : null,
      (a.positives || []).length || (a.risks || []).length ? h("div.grid.cols-2.mt",
        section("Positives", null, h("div.card-body", (a.positives || []).length ? a.positives.map((p) => signal("good", p)) : h("span.faint", "—"))),
        section("Risks", null, h("div.card-body", (a.risks || []).length ? a.risks.map((p) => signal("bad", p)) : h("span.faint", "—")))) : null,
      h("div.grid.cols-2.mt",
        gmpCard(g, d),
        sig.length ? section("Quick signals", "Rule-based: subscription, grey market, issue structure", h("div.card-body",
          sig.map((p) => signal(p.tone, p.text)))) : null),
      (a.headlines || []).length ? h("div.mt", section("In the news", "Last 30 days", h("ul.list-plain.news-list",
        a.headlines.map((n) => h("li", h("a", { href: n.url, target: "_blank", rel: "noopener" }, n.title),
          h("div.small.faint", `${n.source || ""} · ${fmt.ago(n.published_at)}`)))))) : null,
      h("p.small.faint.mt", d.prospectus?.pages ? `Offer document read: ${d.prospectus.pages} pages. ` : "",
        "Research help, not investment advice. Apply only with money you can keep invested if the listing disappoints."));
    clearTimeout(poll);
    // Analysing: poll every 3 s. A GMP / listing refresh just started: look again once, in 8 s.
    poll = d.analysis_status === "running" ? setTimeout(load, 3000)
      : (d.refreshing || []).length && !load.refetched ? setTimeout(() => { load.refetched = true; poll = null; load(); }, 8000) : null;
  }
  ctx.onLeave(() => clearTimeout(poll));
  await load();
  ctx.every(5 * 60_000, () => { if (!poll) load(); });
}

export async function render(view, { params, query }, ctx) {
  if (params[0]) return renderDetail(view, params[0], ctx);
  return renderList(view, query, ctx);
}
