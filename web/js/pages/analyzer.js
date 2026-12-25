import { del, get, post, upload } from "../api.js";
import { barChart, lineChart } from "../charts.js";
import { FIELDS, RATIOS, RATIO_GROUPS, fmtRatio } from "../components.js";
import { icon } from "../icons.js";
import {
  clear, confirmDialog, dropzone, empty, errorBox, flag, fmt, gradeBadge, h, section, skeletonRows, statusTag, symbolSearch, toast, pageHero } from "../ui.js";

const VERDICT = { Strong: "good", Good: "good", Mixed: "warning", Weak: "serious", Risky: "critical" };
const STEPS = {
  upload: ["Reading the document", "Extracting financial statements", "Reviewing auditor's report", "Computing ratios and scores", "Writing the AI report card"],
  ticker: ["Downloading", "Computing ratios and scores", "Writing the AI report card"],
};

// ── Home: start an analysis + history ───────────────────────────────────
async function home(view, ctx) {
  const histBody = h("div.card-body.flush", skeletonRows(4));
  const busy = h("div.mt-s");

  const startTicker = async (it) => {
    clear(busy, h("div.row.small", h("span.spinner"), `Starting ${it.symbol}…`));
    try { const r = await post("/analyses/ticker", { symbol: it.symbol }); location.hash = `#/analyzer/${r.id}`; }
    catch (e) { clear(busy, h("div.small.down", e.message)); }
  };
  const zoneOut = h("div.mt-s");
  const zone = dropzone({
    accept: ".pdf,.xlsx,.xls,.csv", title: "Drop an annual report or statements file",
    hint: "Annual report PDF (text-based), or P&L / balance sheet / cash flow in Excel or CSV · up to 40 MB",
    onFile: async (file) => {
      if (file.size > 40 * 1024 * 1024) { clear(zoneOut, h("div.small.down", "That file is larger than 40 MB.")); return; }
      clear(zoneOut, h("div.row.small", h("span.spinner"), `Uploading ${file.name} (${fmt.num(file.size / 1e6, 1)} MB)…`));
      try { const r = await upload("/analyses/upload", file); location.hash = `#/analyzer/${r.id}`; }
      catch (e) { clear(zoneOut, h("div.small.down", e.message)); }
    },
  });

  clear(view,
    pageHero({ icon: "report", eyebrow: "Research", title: "Report analyzer",
      sub: "Ratios, forensic scores (Piotroski, Altman, Beneish), red flags and an AI report card, for any listed company or an annual report you upload." }),
    h("div.grid.cols-2",
      section("Analyse a listed company", "4-5 years of statements from Yahoo Finance · ~10 seconds",
        h("div.card-body", symbolSearch({ placeholder: "Company name or NSE symbol…", large: true, onPick: startTicker }), busy,
          h("div.small.faint.mt", "Works for banks and NBFCs too — they're scored on bank-appropriate ratios."))),
      section("Upload a report", "AI reads the statement pages · 1-3 minutes", h("div.card-body", zone, zoneOut))),
    section("Past analyses", null, histBody));
  histBody.parentElement.classList.add("mt");

  async function loadHistory() {
    try {
      const rows = await get("/analyses");
      if (!rows.length) { clear(histBody, empty("report", "No analyses yet", "Pick a company or upload a report above.")); return; }
      clear(histBody, h("div.table-wrap", h("table.t",
        h("thead", h("tr", h("th", "Company / file"), h("th", "Source"), h("th", "Status"), h("th", "Created"), h("th", ""))),
        h("tbody", rows.map((r) => h("tr.click", { onclick: () => { location.hash = `#/analyzer/${r.id}`; } },
          h("td", h("div.strong", r.title), r.filename && r.filename !== r.title ? h("div.small.faint", r.filename) : null),
          h("td", h("span.badge", r.source === "upload" ? "Uploaded file" : "Listed company")),
          h("td", r.status === "done" ? statusTag("good", "Ready") : r.status === "failed" ? statusTag("critical", "Failed")
            : h("span.row.small", h("span.spinner"), r.progress || "Working…")),
          h("td.nowrap", { title: fmt.dateTime(r.created_at) }, fmt.ago(r.created_at)),
          h("td.num", h("button.btn.ghost.sm.icon", { "aria-label": "Delete", onclick: async (e) => {
            e.stopPropagation();
            if (!(await confirmDialog("Delete this analysis?", r.title, { ok: "Delete", danger: true }))) return;
            try { await del(`/analyses/${r.id}`); loadHistory(); } catch (err) { toast(err.message, "error"); }
          } }, icon("trash")))))))));
    } catch (e) { clear(histBody, errorBox(e, loadHistory)); }
  }
  await loadHistory();
  ctx.every(5000, () => { if (histBody.querySelector(".spinner")) loadHistory(); });
}

// ── Progress ────────────────────────────────────────────────────────────
function progressCard(a) {
  const steps = STEPS[a.source] || STEPS.ticker;
  const p = (a.progress || "").toLowerCase();
  let idx = steps.findIndex((s) => p.startsWith(s.toLowerCase().split(" ")[0]) && p.includes(s.toLowerCase().split(" ")[1] || ""));
  if (idx < 0) idx = 0;
  return h("div.card", h("div.card-body.stack", { style: { gap: "18px", padding: "28px" } },
    h("div.row", { style: { gap: "14px" } }, h("span.spinner.lg"), h("div", h("h2", a.title), h("div.muted", a.progress || "Queued…"))),
    h("div.progress-steps", steps.map((s, i) => h(`div.st${i < idx ? ".done" : i === idx ? ".now" : ""}`,
      i < idx ? icon("check") : i === idx ? h("span.spinner") : icon("minus"), s))),
    h("div.small.faint", a.source === "upload" ? "Large annual reports take 1-3 minutes on the free AI tier. You can leave this page — it keeps running." : "Usually ready in about 10 seconds.")));
}

// ── Report ──────────────────────────────────────────────────────────────
function scoreHero(card, company) {
  const o = card.overall;
  const score = o.adjusted ?? o.score;
  return h("div.stack", { style: { gap: "10px" } },
    h("div.hero-score", h("div", h("span.big", score ?? "—"), h("span.of", " / 100")), gradeBadge(o.adjusted_grade || o.grade, true)),
    o.penalty ? h("div.small.muted", `Base score ${o.score} (${o.grade}) minus ${o.penalty} points for red flags.`) : h("div.small.muted", "No red-flag penalty."),
    company.is_financial ? h("div.callout", icon("info"), h("div", "Scored as a bank / financial company: debt, EBITDA, cash-flow and working-capital ratios don't apply.")) : null);
}

function categories(card) {
  return h("div.score-bars", card.categories.map((c) => {
    const details = h("div.small.muted.hidden", { style: { gridColumn: "1 / -1", paddingLeft: "4px" } },
      c.metrics.map((m) => h("div", `${m.name}: ${fmtRatio(m.value, m.format === "pct" ? "pct" : m.format === "x" ? "x" : m.format === "days" ? "days" : "num")}`,
        m.score !== null && m.score !== undefined ? h("span.faint", ` · ${m.score}/100`) : null)));
    return h("div.score-row", { style: { cursor: "pointer" }, title: "Show the metrics", onclick: () => details.classList.toggle("hidden") },
      h("div.lbl", c.name),
      c.score === null ? h("div.small.faint", "Not enough data") : h("div.bar-track", h("div.bar-fill", { style: { width: `${c.score}%` } })),
      h("div.val", c.score === null ? "—" : String(c.score), gradeBadge(c.grade)), details);
  }));
}

function bullets(title, items, cls) {
  if (!items || !items.length) return null;
  return h("div.pc-col", h(`h3${cls ? `.${cls}` : ""}`, title), h("ul.bullets", items.map((x) => h("li", x))));
}

function forensic(scores, fin) {
  const p = scores.piotroski || {}, a = scores.altman || {}, b = scores.beneish || {};
  const zoneSev = { Safe: "good", Grey: "warning", Distress: "critical" }[a.zone];
  return h("div.grid.cols-3",
    section("Piotroski F-score", "9 checks of financial strength", h("div.card-body",
      p.score === undefined ? h("div.muted", "Needs two years of data.") : h("div",
        h("div.row", { style: { gap: "10px", marginBottom: "10px" } }, h("span", { style: { fontSize: "28px", fontWeight: 750 } }, `${p.score}/${p.max || 9}`),
          statusTag(p.score >= 7 ? "good" : p.score >= 4 ? "warning" : "critical", p.label)),
        h("ul.check-list", (p.checks || []).map((c) => h("li", h(`span.${c.pass ? "ok" : "no"}`, icon(c.pass ? "check" : "x")), h("span", c.name))))))),
    section("Altman Z''-score", "Bankruptcy risk (emerging-markets version)", h("div.card-body",
      fin || a.z === null || a.z === undefined ? h("div.muted", fin ? "Not meaningful for banks and lenders." : "Not enough data.") : h("div.stack", { style: { gap: "10px" } },
        h("div.row", { style: { gap: "10px" } }, h("span", { style: { fontSize: "28px", fontWeight: 750 } }, fmt.num(a.z, 2)), statusTag(zoneSev || "neutral", a.zone ? `${a.zone} zone` : "—")),
        h("div.small.muted", "Above 2.6 = safe · 1.1-2.6 = grey zone · below 1.1 = distress.")))),
    section("Beneish M-score", "Earnings-manipulation screen", h("div.card-body",
      fin || b.m === null || b.m === undefined ? h("div.muted", fin ? "Not meaningful for banks and lenders." : "Needs two years of data.") : h("div.stack", { style: { gap: "10px" } },
        h("div.row", { style: { gap: "10px" } }, h("span", { style: { fontSize: "28px", fontWeight: 750 } }, fmt.num(b.m, 2)),
          b.flag ? statusTag(b.m > -1 ? "serious" : "warning", "Possible manipulation") : statusTag("good", "Unlikely manipulator")),
        h("div.small.muted", "Above −1.78 suggests possible earnings manipulation. A screen, not proof."),
        b.components ? h("div.small.faint", Object.entries(b.components).map(([k, v]) => `${k} ${fmt.num(v, 2)}`).join(" · ")) : null,
        b.approximate && b.approximate.length ? h("div.small.faint", `Approximate — missing ${b.approximate.join(", ")}`) : null))));
}

function valuation(v, growth) {
  const kv = (k, val) => h("div", h("div.k", k), h("div.v", val));
  const g = growth.cagr || {}, sp = growth.span_years || {};
  const cg = (f) => (g[f] === null || g[f] === undefined ? "—" : `${fmt.pct(g[f])}${sp[f] ? ` (${sp[f]}y)` : ""}`);
  return h("div.grid.cols-2",
    section("Valuation", "At today's price", h("div.card-body", h("div.kv",
      kv("Market cap", fmt.crore(v.market_cap_cr)), kv("P/E", fmt.num(v.pe, 1)), kv("P/B", fmt.num(v.pb, 1)), kv("EV / EBITDA", fmt.num(v.ev_ebitda, 1)),
      kv("Earnings yield", fmt.pct(v.earnings_yield)), kv("FCF yield", fmt.pct(v.fcf_yield)), kv("Dividend yield", fmt.pct(v.dividend_yield, { d: 2 }))))),
    section("Growth (CAGR)", "Compound annual growth over the years available", h("div.card-body", h("div.kv",
      kv("Revenue", cg("revenue")), kv("Net profit", cg("net_profit")), kv("EBITDA", cg("ebitda")), kv("Net worth", cg("total_equity"))))));
}

function trendCharts(r) {
  const years = r.years;
  if (years.length < 2) return null;
  const st = r.statements, rt = r.ratios;
  const c1 = h("canvas", { role: "img", "aria-label": "Revenue and net profit by year" });
  const c2 = h("canvas", { role: "img", "aria-label": "Margins and returns by year" });
  const c3 = h("canvas", { role: "img", "aria-label": "Net profit versus operating cash flow" });
  const box = h("div.grid.cols-3.mt",
    section("Revenue & profit", "₹ crore", h("div.card-body", h("div.chart-box", c1))),
    section("Margins & returns", "Percent", h("div.card-body", h("div.chart-box", c2))),
    section("Profit vs cash", "Is profit turning into cash? ₹ crore", h("div.card-body", h("div.chart-box", c3))));
  requestAnimationFrame(() => {
    barChart(c1, { labels: years, series: [{ label: "Revenue", data: years.map((y) => st[y]?.revenue ?? null) }, { label: "Net profit", data: years.map((y) => st[y]?.net_profit ?? null), slot: 1 }],
      yFormat: (v) => fmt.crore(v), tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.crore(v)}` });
    const lines = [["ROE", "roe", 0], ["Net margin", "net_margin", 1], ["EBITDA margin", "ebitda_margin", 2]]
      .filter(([, k]) => years.some((y) => rt[y] && rt[y][k] !== null && rt[y][k] !== undefined));
    lineChart(c2, { labels: years, series: lines.map(([label, k, slot]) => ({ label, slot, data: years.map((y) => rt[y]?.[k] ?? null) })),
      yFormat: (v) => fmt.pct(v, { d: 0 }), tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.pct(v)}` });
    if (r.company.is_financial) {
      barChart(c3, { labels: years, series: [{ label: "Net profit", data: years.map((y) => st[y]?.net_profit ?? null), slot: 1 }],
        yFormat: (v) => fmt.crore(v), tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.crore(v)}` });
    } else {
      barChart(c3, { labels: years, series: [{ label: "Net profit", data: years.map((y) => st[y]?.net_profit ?? null), slot: 1 }, { label: "Operating cash flow", data: years.map((y) => st[y]?.cfo ?? null), slot: 2 }],
        yFormat: (v) => fmt.crore(v), tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.crore(v)}` });
    }
  });
  return box;
}

function ratioTable(r) {
  const years = r.years;
  const rows = [];
  for (const [group, keys] of RATIO_GROUPS) {
    const present = keys.filter((k) => years.some((y) => r.ratios[y] && r.ratios[y][k] !== null && r.ratios[y][k] !== undefined));
    if (!present.length) continue;
    rows.push(h("tr", h("td.strong", { colspan: String(years.length + 1), style: { background: "var(--surface-2)" } }, group)));
    for (const k of present) {
      const [label, kind] = RATIOS[k] || [k, "num"];
      rows.push(h("tr", h("td", label), years.map((y) => h("td.num", fmtRatio(r.ratios[y]?.[k], kind)))));
    }
  }
  return h("div.table-wrap", h("table.t.compact", h("thead", h("tr", h("th", "Ratio"), years.map((y) => h("th.num", y)))), h("tbody", rows)));
}

function statementTable(r) {
  const years = r.years;
  const rows = [];
  for (const [group, fields] of FIELDS) {
    const present = Object.keys(fields).filter((k) => years.some((y) => r.statements[y] && r.statements[y][k] !== null && r.statements[y][k] !== undefined));
    if (!present.length) continue;
    rows.push(h("tr", h("td.strong", { colspan: String(years.length + 1), style: { background: "var(--surface-2)" } }, group)));
    for (const k of present) {
      rows.push(h("tr", h("td", fields[k]), years.map((y) => {
        const v = r.statements[y]?.[k];
        return h("td.num", k === "eps" ? fmt.num(v, 2) : k === "shares_outstanding" ? fmt.num(v, 2) : fmt.num(v, 0));
      })));
    }
  }
  return h("div.table-wrap", h("table.t.compact", h("thead", h("tr", h("th", "₹ crore"), years.map((y) => h("th.num", y)))), h("tbody", rows)));
}

function reportNotes(q) {
  if (!q || !Object.keys(q).length) return null;
  const op = (q.auditor_opinion || "unknown").toLowerCase();
  const opTag = op === "unmodified" ? statusTag("good", "Clean (unmodified) opinion")
    : ["qualified", "adverse", "disclaimer"].includes(op) ? statusTag("critical", `${op[0].toUpperCase()}${op.slice(1)} opinion`) : statusTag("neutral", "Opinion not found in the pages read");
  const concerns = q.auditor_concerns || q.auditor_remarks || [];
  return section("From the annual report", "Auditor's report, notes and management discussion — extracted by AI", h("div.card-body.stack", { style: { gap: "16px" } },
    h("div.row.wrap", { style: { gap: "16px" } }, h("div", h("div.label-text", "Auditor"), opTag),
      h("div", h("div.label-text", "Going concern"), q.going_concern_doubt ? statusTag("critical", "Doubt raised") : statusTag("good", "No doubt raised")),
      q.contingent_liabilities_cr ? h("div", h("div.label-text", "Contingent liabilities"), h("div.strong", fmt.crore(q.contingent_liabilities_cr))) : null),
    h("div.pro-con",
      bullets("Auditor concerns", concerns.length ? concerns : null, "down") || h("div.pc-col", h("h3", "Auditor concerns"), h("div.muted.small", "None found.")),
      bullets("Key audit matters (routine)", q.key_audit_matters)),
    h("div.pro-con", bullets("Management highlights", q.management_highlights), bullets("Risks disclosed", q.risks_disclosed)),
    q.related_party_concerns && q.related_party_concerns.length ? bullets("Related-party items to check", q.related_party_concerns, "down") : null));
}

function report(view, a) {
  const r = a.result, c = r.company, n = r.narrative || {}, card = r.scorecard;
  const flags = r.red_flags || [];
  const verdictSev = VERDICT[n.verdict];
  const years = r.years;

  clear(view,
    pageHero({ icon: "report", back: ["#/analyzer", "Report analyzer"], eyebrow: "Report card", title: c.name || a.title,
      sub: h("div.row.wrap",
          c.symbol ? h("a.badge.sym-chip", { href: `#/stock/${encodeURIComponent(c.symbol)}` }, c.symbol) : null,
          c.sector ? h("span.badge", c.sector) : null, c.industry ? h("span.badge", c.industry) : null,
          c.basis ? h("span.badge", c.basis === "consolidated" ? "Consolidated" : "Standalone") : null,
          h("span.badge", years.length > 1 ? `${years[0]} – ${years[years.length - 1]}` : years[0] || ""),
          h("span.small.faint", c.source || "")),
      actions: h("div.row.no-print",
        h("button.btn", { onclick: () => window.print() }, icon("download"), "Print / PDF"),
        h("button.btn.ghost.icon", { "aria-label": "Delete analysis", onclick: async () => {
          if (!(await confirmDialog("Delete this analysis?", c.name || a.title, { ok: "Delete", danger: true }))) return;
          await del(`/analyses/${a.id}`); location.hash = "#/analyzer";
        } }, icon("trash"))) }),
    h("div.grid.cols-main",
      h("div.card", h("div.card-body.stack", { style: { gap: "10px" } },
        h("div.row.wrap", verdictSev ? statusTag(verdictSev, `Verdict: ${n.verdict}`) : null, n.model ? h("span.small.faint", `AI: ${n.model}`) : null),
        n.one_liner ? h("div.strong", { style: { fontSize: "16px", lineHeight: 1.4 } }, n.one_liner) : null,
        n.summary ? h("p.muted", n.summary) : null)),
      h("div.card", h("div.card-body", scoreHero(card, c)))),
    section("Report card", "Click a category to see its metrics", h("div.card-body", categories(card))),
    section(`Red flags (${flags.length})`, "Rule-based checks on the numbers and the annual-report text",
      h("div.card-body", flags.length ? flags.map((f) => flag(f.severity, f.title, f.detail)) : flag("good", "No red flags found", "None of the 20+ checks fired."),
        n.red_flag_commentary && n.red_flag_commentary.length ? h("div.mt", h("h3", { style: { marginBottom: "6px" } }, h("span", icon("sparkles")), " AI view on these flags"),
          h("ul.bullets.small.muted", n.red_flag_commentary.map((x) => h("li", x)))) : null)),
    (n.pros?.length || n.cons?.length) ? section("Pros & cons", "AI, from the numbers above", h("div.card-body.stack",
      h("div.pro-con", bullets("▲ Pros", n.pros, "up"), bullets("▼ Cons", n.cons, "down")),
      h("div.pro-con", bullets("Strengths", n.strengths), bullets("Weaknesses", n.weaknesses)),
      bullets("What to watch next", n.what_to_watch))) : null,
    h("div.mt", forensic(r.scores || {}, c.is_financial)),
    h("div.mt", valuation(r.valuation || {}, r.growth || {})),
    trendCharts(r),
    section("Ratios", "By fiscal year", h("div.card-body.flush", ratioTable(r))),
    h("details.card.mt", h("summary.card-head", { style: { cursor: "pointer" } }, h("h2", "Financial statements"), h("span.sub", "Standardised, ₹ crore")),
      h("div.card-body.flush", statementTable(r))),
    reportNotes(r.qualitative),
    r.data_quality && r.data_quality.length ? h("div.small.faint.mt", r.data_quality.join(" ")) : null,
    h("div.small.faint.mt", `${c.extracted_by ? `Statements extracted by ${c.extracted_by}. ` : ""}Scores are computed by fixed formulas; the AI writes only the commentary. Educational, not investment advice.`));
  view.querySelectorAll(":scope > .card").forEach((el) => el.classList.add("mt"));
}

async function detail(view, id, ctx) {
  clear(view, h("div.card", skeletonRows(6)));
  let timer = null;
  ctx.onLeave(() => clearTimeout(timer));
  const poll = async () => {
    try {
      const a = await get(`/analyses/${id}`);
      if (a.status === "processing") {
        clear(view, h("a.back", { href: "#/analyzer" }, icon("chevronRight"), "Report analyzer"), h("div.mt", progressCard(a)));
        timer = setTimeout(poll, 2000);
      } else if (a.status === "failed") {
        clear(view, h("a.back", { href: "#/analyzer" }, icon("chevronRight"), "Report analyzer"),
          h("div.card.mt", h("div.card-body", flag("critical", `Couldn't analyse ${a.title}`, a.error || "Unknown error"),
            h("div.row.mt", h("a.btn", { href: "#/analyzer" }, "Back"), a.symbol ? h("button.btn.primary", { onclick: async () => {
              try { const r = await post("/analyses/ticker", { symbol: a.symbol }); location.hash = `#/analyzer/${r.id}`; } catch (e) { toast(e.message, "error"); }
            } }, icon("refresh"), "Try again") : null))));
      } else {
        report(view, a);
      }
    } catch (e) {
      clear(view, errorBox(e, poll));
    }
  };
  await poll();
}

export async function render(view, { params }, ctx) {
  if (params[0]) return detail(view, params[0], ctx);
  return home(view, ctx);
}
