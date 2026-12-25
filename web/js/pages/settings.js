import { get, post, put } from "../api.js";
import { icon } from "../icons.js";
import { clear, errorBox, fmt, h, section, skeletonRows, statusTag, toast, toggle, withBusy, pageHero } from "../ui.js";

const GROUPS = [
  ["Monitoring", "How often Stock Sage checks prices, news, NSE filings and insider trades, and how much history it keeps", ["monitor.interval_minutes", "storage.keep_entries"]],
  ["Event alerts", "Only news the AI expects to move a stock a lot, up or down: sent as it comes in from 8:30 am to 5 pm on trading days", ["alerts.events_enabled", "alerts.min_move_pct", "alerts.min_confidence", "alerts.direction", "alerts.max_per_day", "alerts.max_event_age_hours"]],
  ["Price alerts", "Intraday, while the market is open, within the same daily limit. Off by default: the 17:00 report covers big moves", ["alerts.price_enabled", "alerts.price_move_pct", "alerts.week52_enabled", "alerts.volume_spike_x"]],
  ["Holdings report", "At 17:00 IST on trading days: holdings that moved a lot, your ₹ gain or loss, and the likely reason", ["movers.enabled", "movers.threshold_pct"]],
  ["Morning report & digest", "News found after 5 pm waits for one 8:30 am report; nothing is sent in between", ["digest.morning_enabled", "digest.evening_enabled"]],
  ["IPO alerts", "Only good IPOs: on the last bidding day (from 10 am), when it's worth applying, at least for the listing gain", ["ipo.alerts"]],
  ["Quiet hours", "Hold alerts overnight; they're sent when quiet hours end", ["quiet.enabled", "quiet.start", "quiet.end"]],
  ["Data sources", "Turn monitoring sources on or off", ["sources.news", "sources.filings", "sources.insider", "sources.deals"]],
  ["Portfolio", "Limits used for rebalancing and risk maths", ["portfolio.max_stock_pct", "portfolio.max_sector_pct", "portfolio.risk_free_pct"]],
];
const UNITS = { "monitor.interval_minutes": "min", "alerts.max_event_age_hours": "hours", "alerts.price_move_pct": "%", "alerts.volume_spike_x": "×",
  "alerts.max_per_day": "/ day", "movers.threshold_pct": "%", "alerts.min_move_pct": "%",
  "portfolio.max_stock_pct": "%", "portfolio.max_sector_pct": "%", "portfolio.risk_free_pct": "%" };
const isConf = (k) => k.includes("confidence");
const CHOICES = {
  "ipo.alerts": [["off", "Off"], ["mainboard", "Main-board IPOs"], ["all", "Main board + SME"]],
  "alerts.direction": [["both", "Rises and falls"], ["down", "Only falls (exit warnings)"]],
};

/** One setting as a row: label left, control right. mark(key, value) records the change and highlights the row. */
function field(item, mark) {
  const { key, value, description } = item;
  const row = h("div.set-row");
  const set = (v) => { mark(key, v, row); };
  let ctrl;
  if (typeof value === "boolean") {
    ctrl = toggle(value, (on) => set(on), description);
  } else if (CHOICES[key]) {
    ctrl = h("select.select", { style: { width: "210px" }, "aria-label": description },
      CHOICES[key].map(([v, label]) => h("option", { value: v, selected: v === value }, label)));
    ctrl.addEventListener("change", () => set(ctrl.value));
  } else if (typeof value === "string" && /^\d\d:\d\d$/.test(value)) {
    ctrl = h("input.input", { type: "time", value, style: { width: "130px" }, "aria-label": description });
    ctrl.addEventListener("change", () => set(ctrl.value));
  } else if (typeof value === "number") {
    const shown = isConf(key) ? Math.round(value * 100) : value;
    const input = h("input.input.num", { type: "number", value: shown, "aria-label": description, style: { width: "92px" },
      step: isConf(key) || key.includes("minutes") ? "5" : key.includes("hours") || key.startsWith("storage.") || key === "alerts.max_per_day" ? "1" : "0.5" });
    input.addEventListener("change", () => { const v = Number(input.value); set(isConf(key) ? v / 100 : v); });
    ctrl = h("div.row", input, h("span.unit", isConf(key) ? "%" : UNITS[key] || ""));
  } else {
    return null;
  }
  row.append(h("div.set-label", description), h("div.set-ctrl", ctrl));
  return row;
}

async function telegramCard() {
  const body = h("div.card-body", skeletonRows(2));
  const card = section("Telegram", "Where alerts are delivered", body);
  try {
    const t = await get("/telegram");
    if (t.enabled) {
      clear(body, h("div.stack", { style: { gap: "12px" } },
        h("div.row", statusTag("good", t.bot ? `Connected to @${t.bot}` : "Connected")),
        h("div.small.muted", "Bot commands from your phone: ", ["/list", "/add SYMBOL", "/remove SYMBOL", "/events", "/digest", "/status"].map((c) => h("span.code", { style: { marginRight: "4px" } }, c))),
        h("div.row", h("button.btn", { onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await post("/telegram/test"); toast("Test message sent — check Telegram", "success"); } catch (err) { toast(err.message, "error"); }
        }) }, icon("send"), "Send test message"))));
    } else {
      clear(body, h("div.stack", { style: { gap: "10px" } },
        statusTag("warning", t.chat_configured ? "Bot token missing" : "Not set up"),
        h("ol.steps",
          h("li", h("span", "In Telegram, message ", h("strong", "@BotFather"), ", send ", h("span.code", "/newbot"), " and copy the token.")),
          h("li", h("span", "Send any message to your new bot, then message ", h("strong", "@userinfobot"), " to get your chat id.")),
          h("li", h("span", "Add ", h("span.code", "TELEGRAM_BOT_TOKEN"), " and ", h("span.code", "TELEGRAM_CHAT_ID"), " to the ", h("span.code", ".env"), " file and restart Stock Sage."))),
        h("div.small.faint", "Both are free. Until then, alerts are logged on the Events page.")));
    }
  } catch (e) { clear(body, errorBox(e)); }
  return card;
}

function summaryText(sum) {
  if (!sum || typeof sum !== "object") return "";
  return Object.entries(sum).filter(([, v]) => v !== null && typeof v !== "object").slice(0, 5).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(" · ");
}

function duration(run) {
  if (!run.finished_at) return "";
  const s = (new Date(run.finished_at) - new Date(run.started_at)) / 1000;
  return s < 1 ? "<1 s" : s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
}

async function systemCards() {
  const jobsBody = h("div.card-body.flush", skeletonRows(6));
  const srcBody = h("div.card-body", skeletonRows(2));
  const llmBody = h("div.card-body.flush", skeletonRows(4));
  async function load() {
    try {
      const s = await get("/status");
      clear(jobsBody, h("div.table-wrap", h("table.t.compact",
        h("thead", h("tr", h("th", "Job"), h("th", "Last run"), h("th.hide-sm", "Result"), h("th", "Next"), h("th", ""))),
        h("tbody", s.jobs.map((j) => {
          const l = j.last;
          const st = j.running ? h("span.row.small", h("span.spinner"), "Running") : !l ? h("span.faint", "Never")
            : l.status === "ok" ? statusTag("good", fmt.ago(l.finished_at || l.started_at)) : l.status === "skipped" ? statusTag("neutral", `Skipped ${fmt.ago(l.started_at)}`)
              : statusTag("critical", `Failed ${fmt.ago(l.started_at)}`);
          return h("tr", h("td.strong", j.label), h("td", st, l && l.finished_at ? h("div.small.faint", duration(l)) : null),
            h("td.small.muted.hide-sm", l ? (l.status === "error" ? h("span.down", (l.error || "").split("\n").slice(-2).join(" ").slice(0, 160)) : summaryText(l.summary)) : ""),
            h("td.small.nowrap", j.next_run ? [fmt.time(j.next_run), j.in_cycle ? h("div.faint", "with the round") : null] : h("span.faint", "—")),
            h("td.num", h("button.btn.sm", { disabled: j.running ? "disabled" : null, onclick: async (e) => {
              e.currentTarget.disabled = true;
              try { await post(`/jobs/${j.job}/run`); toast(`${j.label}: started`, "success"); setTimeout(load, 3000); } catch (err) { toast(err.message, "error"); }
            } }, icon("play"), "Run")));
        })))));
      const src = (name, x) => h("div.row", { style: { justifyContent: "space-between", padding: "6px 0" } }, h("span.strong", name),
        x.ok === null ? statusTag("neutral", "Not used yet") : x.ok ? statusTag("good", `OK · ${fmt.ago(x.last_success)}`) : statusTag("critical", (x.last_error || "Error").slice(0, 80)));
      clear(srcBody, (s.warnings || []).map((w) => h("div.mb-s", statusTag("critical", "Data will be lost"), h("div.small.mt-s", w))),
        src("NSE (filings, insider, deals, flows)", s.sources.nse), src("BSE (BSE-only stocks)", s.sources.bse || {}), src("Google News", s.sources.google_news),
        h("div.small.faint.mt-s", `Monitor round every ${s.scheduler.interval_minutes} min (${s.scheduler.running ? "running" : "stopped"}) · ${s.database} database · market ${s.market_phase} · ${s.counts.events_total} events stored · ${s.counts.events_pending} awaiting AI · ${s.counts.symbols_master} NSE & BSE listings`));
      const chain = s.llm.chains.text;
      clear(llmBody, !s.llm.configured ? h("div.card-body", statusTag("critical", "No AI key set — add GROQ_API_KEY and/or GEMINI_API_KEY to .env (both free)")) : h("div",
        h("div.table-wrap", h("table.t.compact", h("thead", h("tr", h("th", "Model (in fallback order)"), h("th", "Status"), h("th.num", "Requests today"), h("th.num", "Failures"))),
          h("tbody", chain.map((m) => {
            const u = s.llm.usage_today.find((x) => x.provider === m.provider && x.model === m.model) || {};
            return h("tr", h("td", h("span.strong", m.provider), ` ${m.model}`),
              h("td", !m.configured ? statusTag("neutral", "No key") : m.cooling_down_s ? statusTag("warning", `Cooling down ${Math.ceil(m.cooling_down_s / 60)} min`) : statusTag("good", "Ready"),
                m.last_error ? h("div.small.faint", { title: m.last_error }, m.last_error.slice(0, 70)) : null),
              h("td.num", fmt.num(u.requests ?? 0, 0)), h("td.num", fmt.num(u.failures ?? 0, 0)));
          })))),
        h("div.card-foot", "Free tiers: Groq ~1,000 requests/day per model, Gemini Flash-Lite ~1,000/day. Stock Sage batches events and falls back automatically.")));
    } catch (e) { clear(jobsBody, errorBox(e, load)); }
  }
  await load();
  return { load, cards: [
    section("Background jobs", "The 24×7 monitor — times in IST", jobsBody, h("button.btn.ghost.sm", { onclick: load }, icon("refresh"))),
    h("div.grid.cols-2.mt", section("Data sources", null, srcBody), section("AI models", "Free tiers with automatic fallback", llmBody)),
  ] };
}

export async function render(view, { query }, ctx) {
  const tab = query.get("tab") === "system" ? "system" : "prefs";
  const body = h("div");
  clear(view,
    pageHero({ icon: "sliders", eyebrow: "System", title: "Settings",
      sub: "What reaches your phone, how often Stock Sage checks, and whether everything is running." }),
    h("div.tabs.page-tabs",
      h("button", { class: tab === "prefs" ? "on" : "", onclick: () => { location.hash = "#/settings"; } }, icon("sliders"), "Alerts & preferences"),
      h("button", { class: tab === "system" ? "on" : "", onclick: () => { location.hash = "#/settings?tab=system"; } }, icon("server"), "System health")),
    body);

  if (tab === "system") {
    clear(body, skeletonRows(6));
    const sys = await systemCards();
    clear(body, sys.cards);
    ctx.every(15_000, sys.load);
    return;
  }

  clear(body, skeletonRows(6));
  let items;
  try { items = await get("/settings"); } catch (e) { clear(body, errorBox(e)); return; }
  const byKey = Object.fromEntries(items.map((i) => [i.key, i]));
  const changes = {};
  const changedRows = new Map();
  const countEl = h("span.strong");
  const saveBtn = h("button.btn.primary.sm", { onclick: (e) => withBusy(e.currentTarget, async () => {
    try {
      await put("/settings", changes);
      Object.keys(changes).forEach((k) => delete changes[k]);
      changedRows.forEach((row) => row.classList.remove("changed"));
      changedRows.clear();
      bar.classList.add("hidden");
      toast("Settings saved. They apply within a few minutes.", "success");
    } catch (err) { toast(err.message, "error"); }
  }) }, icon("check"), "Save changes");
  const bar = h("div.save-bar.hidden", { role: "status" }, icon("edit"), countEl, h("span.spacer"),
    h("button.btn.sm", { onclick: () => render(view, { query }, ctx) }, "Discard"), saveBtn);
  const mark = (key, value, row) => {
    const original = byKey[key].value;
    if (value === original) { delete changes[key]; changedRows.delete(key); row.classList.remove("changed"); }
    else { changes[key] = value; changedRows.set(key, row); row.classList.add("changed"); }
    const n = Object.keys(changes).length;
    countEl.textContent = `${n} unsaved change${n === 1 ? "" : "s"}`;
    bar.classList.toggle("hidden", !n);
  };

  const cards = GROUPS.map(([title, sub, keys]) => {
    const card = section(title, sub, h("div.card-body.flush", keys.filter((k) => byKey[k]).map((k) => field(byKey[k], mark))));
    card.style.scrollMarginTop = "80px";
    return [title, card];
  });
  const toc = h("nav.toc", { "aria-label": "Settings sections" }, cards.map(([title, card]) =>
    h("a", { href: "#/settings", onclick: (e) => { e.preventDefault(); card.scrollIntoView({ behavior: "smooth", block: "start" }); } }, title)));

  const tg = await telegramCard();
  const v = (k, d) => byKey[k]?.value ?? d;
  clear(body,
    h("div.grid.cols-main",
      h("div", h("div.stack", cards.map(([, c]) => c)), bar),
      h("div.stack.sticky-side",
        tg,
        h("div.card.hide-phone", h("div.card-head", h("h2", "Jump to")), toc),
        section("How alerts work", null, h("div.card-body.prose-sm",
          h("p", `Every ${v("monitor.interval_minutes", 60)} minutes Stock Sage collects new headlines and filings for your stocks. A free AI model that knows each company reviews them: relevance, sentiment, impact and the likely price move. Outside 8 am to 5 pm on trading days it reviews every 3 hours instead.`),
          h("p", `Only news likely to move a stock ${v("alerts.min_move_pct", 3)}% or more, with at least ${Math.round(v("alerts.min_confidence", 0.85) * 100)}% confidence, reaches Telegram. From 8:30 am to 5 pm on trading days it comes straight away; anything found later waits for one 8:30 am morning report.`),
          h("p", `At 5 pm on trading days, one report lists holdings that moved ±${v("movers.threshold_pct", 3)}% or more and the likely reason. IPOs alert only when worth applying, on the last bidding day.`),
          h("p", `Each list keeps its newest ${v("storage.keep_entries", 15)} entries; older ones are deleted to save space.`))))));
}
