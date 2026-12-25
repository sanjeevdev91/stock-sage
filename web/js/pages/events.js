import { get, post, qs } from "../api.js";
import { eventItem, setAlertRules } from "../components.js";
import { icon } from "../icons.js";
import { clear, debounce, empty, errorBox, fmt, h, segmented, skeletonRows, toast, withBusy, pageHero } from "../ui.js";

const VIEWS = [["alertable", "Alert-worthy"], ["important", "Important"], ["relevant", "All relevant"], ["all", "Everything reviewed"], ["filtered", "Filtered out"]];
const VIEW_HINT = {
  alertable: "News the AI expects to move the stock by your alert threshold or more, with high confidence: what reaches your phone.",
  important: "High and medium impact events — the ones that can trigger alerts.",
  relevant: "Every event the AI judged relevant to the stock, including low impact.",
  all: "Everything reviewed, including items the AI marked not relevant.",
  filtered: "Headlines dropped before AI review (no stock mention, market roundups, duplicates) — check here if you think something was missed.",
};

const KIND_LABEL = { event: "Event", price: "Price", ipo: "IPO", movers: "Holdings", digest: "Report", system: "System" };
const plainText = (html) => new DOMParser().parseFromString(html || "", "text/html").body.textContent;

function select(options, value, label) {
  return h("select.select", { "aria-label": label, style: { width: "auto", minWidth: "130px" } },
    options.map(([v, l]) => h("option", { value: v, selected: v === value ? "selected" : null }, l)));
}

async function renderEvents(body, query) {
  const state = {
    view: query.get("view") || "important",
    symbol: query.get("symbol") || "",
    sentiment: query.get("sentiment") || "",
    source: query.get("source") || "",
    days: query.get("days") || "7",
    q: query.get("q") || "",
  };
  let offset = 0;
  const feed = h("div.feed");
  const listBody = h("div.card-body.flush", skeletonRows(6));
  const countEl = h("span.sub");
  const hint = h("div.small.faint");
  const moreBtn = h("button.btn.hidden", { onclick: () => load(true) }, icon("chevronDown"), "Load more");

  const syncUrl = () => {
    const params = qs({ view: state.view !== "important" ? state.view : "", symbol: state.symbol, sentiment: state.sentiment,
      source: state.source, days: state.days !== "7" ? state.days : "", q: state.q });
    history.replaceState(null, "", `#/events${params}`);
  };

  async function load(append = false) {
    if (!append) { offset = 0; clear(listBody, skeletonRows(5)); }
    hint.textContent = VIEW_HINT[state.view];
    syncUrl();
    try {
      const r = await get(`/events${qs({ view: state.view, symbol: state.symbol, sentiment: state.sentiment, source: state.source, days: state.days, q: state.q, limit: 40, offset })}`);
      if (!append) clear(feed);
      setAlertRules(r.alert_rules, r.alert_hours);
      if (state.view === "alertable" && r.alert_rules) {
        hint.textContent = `Expected move ${r.alert_rules.min_move}%+ ${r.alert_rules.direction === "down" ? "down" : "up or down"} with ${Math.round(r.alert_rules.min_confidence * 100)}%+ confidence. `
          + "Sent at once from 8:30 am to 5 pm on trading days; anything found later, on weekends or holidays goes into the next 08:30 morning report.";
      }
      r.items.forEach((e) => feed.append(eventItem(e)));
      offset += r.items.length;
      countEl.textContent = `${r.total} event${r.total === 1 ? "" : "s"}`;
      moreBtn.classList.toggle("hidden", offset >= r.total);
      if (!append) clear(listBody, r.total ? feed : empty("activity", "No events match", state.view === "alertable"
        ? "Nothing in this period was big and certain enough for an alert. That's normal: alerts are rare by design."
        : state.view === "important" ? "Nothing important in this period — try “All relevant” or a longer range." : "Try widening the filters."));
    } catch (e) { clear(listBody, errorBox(e, () => load())); }
  }

  const watch = await get("/watchlist").catch(() => []);
  const symSel = select([["", "All stocks"], ...watch.map((w) => [w.symbol, w.symbol])], state.symbol, "Stock");
  const sentSel = select([["", "Any sentiment"], ["bullish", "Bullish"], ["bearish", "Bearish"], ["neutral", "Neutral"]], state.sentiment, "Sentiment");
  const srcSel = select([["", "All sources"], ["news", "News"], ["filing", "NSE filings"], ["insider", "Insider trades"], ["deal", "Bulk / block deals"]], state.source, "Source");
  const daySel = select([["1", "Last 24 hours"], ["3", "Last 3 days"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"]], state.days, "Period");
  const search = h("input.input", { type: "search", placeholder: "Search headlines…", value: state.q, "aria-label": "Search headlines" });
  for (const [el, key] of [[symSel, "symbol"], [sentSel, "sentiment"], [srcSel, "source"], [daySel, "days"]]) {
    el.addEventListener("change", () => { state[key] = el.value; load(); });
  }
  search.addEventListener("input", debounce(() => { state.q = search.value.trim(); load(); }, 300));

  const runBtn = h("button.btn.sm", { onclick: (e) => withBusy(e.currentTarget, async () => {
    try {
      await post("/jobs/cycle/run");
      toast("Checking prices, news and NSE filings now. New events appear after AI review (1-3 min).", "success");
      setTimeout(() => load(), 60000); setTimeout(() => load(), 150000);
    } catch (err) { toast(err.message, "error"); }
  }) }, icon("refresh"), "Check now");

  search.style.width = "220px";
  clear(body,
    h("div.card",
      h("div.card-head", h("div", h("h2", "Event feed"), countEl), h("div.actions", segmented(VIEWS, state.view, (v) => { state.view = v; load(); }))),
      h("div.toolbar", symSel, sentSel, srcSel, daySel, search, h("span.spacer"), runBtn),
      h("div.card-body", { style: { paddingTop: "10px", paddingBottom: "10px", borderBottom: "1px solid var(--border)" } }, h("div.row", icon("info"), hint)),
      listBody,
      h("div.card-foot.row", { style: { justifyContent: "center" } }, moreBtn)));
  await load();
}

async function renderAlerts(body) {
  const listBody = h("div.card-body.flush", skeletonRows(6));
  let kind = "";
  const kinds = [["", "All"], ["event", "Events"], ["price", "Price"], ["ipo", "IPO"], ["movers", "Holdings"], ["digest", "Digests"]];
  async function load() {
    try {
      const r = await get(`/alerts${qs({ kind, limit: 100 })}`);
      if (!r.items.length) { clear(listBody, empty("bell", "No alerts yet", "Alerts are sent when an important event or price move happens on your watchlist.")); return; }
      clear(listBody, h("div.table-wrap", h("table.t",
        h("thead", h("tr", h("th", "When"), h("th.hide-sm", "Type"), h("th", "Stock"), h("th", "Alert"), h("th.hide-sm", "Delivery"))),
        h("tbody", r.items.map((a) => {
          const detail = h("tr.hidden", h("td", { colspan: "5" }, h("pre", { style: { whiteSpace: "pre-wrap", margin: 0, font: "inherit", color: "var(--ink-2)" } }, plainText(a.message))));
          const row = h("tr.click", { onclick: () => detail.classList.toggle("hidden") },
            h("td.nowrap", { title: fmt.dateTime(a.created_at) }, fmt.ago(a.created_at)),
            h("td.hide-sm", h("span.badge", KIND_LABEL[a.kind] || a.kind)),
            h("td", a.symbol ? h("a.sym", { href: `#/stock/${encodeURIComponent(a.symbol)}`, onclick: (e) => e.stopPropagation() }, a.symbol) : h("span.faint", "—")),
            h("td", a.title || ""),
            h("td.nowrap.hide-sm", a.status === "sent" ? h("span.up", "✓ Telegram") : a.status === "logged" ? h("span.faint", "Logged only") : a.status === "skipped" ? h("span.faint", "Not sent") : a.status === "reported" ? h("span.faint", "In morning report") : h("span.down", a.status)));
          return [row, detail];
        })))));
    } catch (e) { clear(listBody, errorBox(e, load)); }
  }
  clear(body,
    h("div.card",
      h("div.card-head", h("div", h("h2", "Alert history"), h("div.sub", "Everything sent to Telegram or held back. Click a row to read the full message.")),
        h("div.actions", segmented(kinds, kind, (k) => { kind = k; load(); }))),
      listBody));
  await load();
}

export async function render(view, { query }) {
  const tab = query.get("tab") === "alerts" ? "alerts" : "events";
  const body = h("div");
  clear(view,
    pageHero({ icon: "activity", eyebrow: "Monitor", title: "Events & alerts",
      sub: "Everything Stock Sage found about your stocks, how the AI judged it, and what was sent to you." }),
    h("div.tabs.page-tabs",
      h("button", { class: tab === "events" ? "on" : "", onclick: () => { location.hash = "#/events"; } }, icon("activity"), "Events"),
      h("button", { class: tab === "alerts" ? "on" : "", onclick: () => { location.hash = "#/events?tab=alerts"; } }, icon("bell"), "Alert history")),
    body);
  if (tab === "alerts") await renderAlerts(body);
  else await renderEvents(body, query);
}
