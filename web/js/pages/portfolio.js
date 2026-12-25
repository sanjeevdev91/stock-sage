import { get, post, put, upload } from "../api.js";
import { barChart, diverging, exportPng, lineChart } from "../charts.js";
import { icon } from "../icons.js";
import {
  attachTip, change, clear, dropzone, empty, flag, fmt, gradeBadge, h, section, skeletonRows, sortableTable,
  statusTag, symbolSearch, toast, withBusy, pageHero } from "../ui.js";

let last = null;          // last analysis result (kept while the tab is open)
let lastInsights = null;

const LOOKBACKS = [["6mo", "6 months"], ["1y", "1 year"], ["2y", "2 years"], ["3y", "3 years"], ["5y", "5 years"]];
const SEV = (s) => (["good", "warning", "serious", "critical"].includes(s) ? s : s === "info" ? "good" : "warning");

// ── Input ───────────────────────────────────────────────────────────────
const isFund = (r) => r.kind === "fund" || String(r.symbol || "").startsWith("MF:");
/** "Parag Parikh Flexi Cap Fund - Direct Plan - Growth" → "Parag Parikh Flexi Cap" */
const shortFund = (name) => String(name || "").split(" - ")[0].replace(/\b(Fund|Scheme)\b/gi, "").replace(/\s+/g, " ").trim().slice(0, 30);
function holdingName(r) {
  if (!isFund(r)) return h("span.sym", r.symbol);
  return h("div", { title: r.name || r.symbol }, h("div.strong.small", shortFund(r.name) || r.symbol),
    h("div.name", [h("span.badge.kind", "Fund"), " ", (r.name || "").split(" - ").slice(1).join(" · ") || r.category || ""]));
}

function holdingsEditor(state, onChange) {
  const tbody = h("tbody");
  const totalEl = h("span.strong");
  const draw = () => {
    clear(tbody, state.holdings.length ? state.holdings.map((r, i) => {
      const qty = h("input.input.num", { type: "number", min: "0", step: "any", value: r.qty, "aria-label": `${r.symbol} quantity` });
      const cost = h("input.input.num", { type: "number", min: "0", step: "any", value: r.avg_cost, "aria-label": `${r.symbol} average cost` });
      const inv = h("td.num.muted", fmt.inr(r.qty * r.avg_cost, 0));
      const upd = () => { r.qty = Number(qty.value) || 0; r.avg_cost = Number(cost.value) || 0; inv.textContent = fmt.inr(r.qty * r.avg_cost, 0); total(); onChange(); };
      qty.addEventListener("input", upd); cost.addEventListener("input", upd);
      return h("tr", h("td", holdingName(r)), h("td.input-cell", qty), h("td.input-cell", cost), inv,
        h("td.num", h("button.btn.ghost.sm.icon", { "aria-label": `Remove ${r.symbol}`, onclick: () => { state.holdings.splice(i, 1); draw(); onChange(); } }, icon("trash"))));
    }) : h("tr", h("td", { colspan: "5" }, h("div.muted", { style: { padding: "14px 0" } }, "No holdings yet — add stocks or mutual funds below, or import a broker file."))));
    total();
  };
  const total = () => { totalEl.textContent = fmt.inr(state.holdings.reduce((s, r) => s + r.qty * r.avg_cost, 0), 0); };

  const qtyIn = h("input.input.num", { type: "number", min: "0", step: "any", placeholder: "Qty / units" });
  const costIn = h("input.input.num", { type: "number", min: "0", step: "any", placeholder: "Avg cost / NAV ₹" });
  let picked = null;
  const pickedEl = h("span.badge.sym-chip.hidden");
  const search = symbolSearch({ placeholder: "Stock or mutual fund…", endpoint: "/portfolio/search",
    emptyText: "No matching stock or fund. Try the NSE code, or the fund's name (e.g. parag parikh flexi direct).",
    onPick: (it) => {
      picked = { symbol: it.symbol, name: it.name, kind: it.kind === "fund" ? "fund" : "stock", category: it.category };
      pickedEl.textContent = it.kind === "fund" ? shortFund(it.name) : it.symbol; pickedEl.title = it.name || it.symbol;
      pickedEl.classList.remove("hidden");
      qtyIn.placeholder = it.kind === "fund" ? "Units" : "Qty"; costIn.placeholder = it.kind === "fund" ? "Avg NAV ₹" : "Avg cost ₹";
      qtyIn.focus();
    } });
  const addRow = () => {
    const q = Number(qtyIn.value), c = Number(costIn.value);
    if (!picked) return toast("Pick a stock or fund first", "error");
    if (!(q > 0) || !(c > 0)) return toast("Enter the quantity (units) and average cost (NAV)", "error");
    const existing = state.holdings.find((x) => x.symbol === picked.symbol);
    if (existing) {
      const nq = existing.qty + q;
      existing.avg_cost = (existing.qty * existing.avg_cost + q * c) / nq; existing.qty = nq;
    } else state.holdings.push({ ...picked, qty: q, avg_cost: c });
    picked = null; pickedEl.classList.add("hidden"); qtyIn.value = ""; costIn.value = "";
    draw(); onChange(); search.focus();
  };
  costIn.addEventListener("keydown", (e) => { if (e.key === "Enter") addRow(); });
  draw();
  return h("div",
    h("div.table-wrap", h("table.t.compact",
      h("thead", h("tr", h("th", "Holding"), h("th.num", "Qty / units"), h("th.num", "Avg cost / NAV (₹)"), h("th.num", "Invested"), h("th", ""))),
      tbody)),
    h("div.row.wrap", { style: { padding: "12px 0 0", gap: "8px" } },
      h("div", { style: { width: "260px" } }, search), pickedEl,
      h("div", { style: { width: "110px" } }, qtyIn), h("div", { style: { width: "130px" } }, costIn),
      h("button.btn", { onclick: addRow }, icon("plus"), "Add"), h("span.spacer"), h("span.muted", "Total invested "), totalEl));
}

function importPanel(state, onDone) {
  const out = h("div.mt");
  const zone = dropzone({
    accept: ".csv,.xlsx,.xls,.png,.jpg,.jpeg,.webp",
    title: "Drop a broker holdings export or screenshot",
    hint: "Zerodha / Groww / Upstox / Angel / Kuvera CSV or Excel (stocks and mutual funds), or a screenshot (read by AI)",
    onFile: async (file) => {
      clear(out, h("div.row", h("span.spinner"), `Reading ${file.name}…`));
      try {
        const r = await upload("/portfolio/import", file);
        const rows = r.holdings.map((x) => ({ ...x }));
        const body = h("tbody", rows.map((x) => {
          const symIn = h("input.input", { value: x.symbol, style: { height: "30px", width: "130px" } });
          symIn.addEventListener("input", () => { x.symbol = symIn.value.trim().toUpperCase(); });
          return h("tr", h("td", x.source_name), h("td.input-cell", symIn),
            h("td", x.matched === "exact" ? statusTag("good", "Exact") : x.matched === "fund" ? statusTag("good", `Fund: ${shortFund(x.matched_name)}`)
              : x.matched === "name" ? statusTag("warning", `By name: ${x.matched_name || ""}`) : statusTag("critical", "Not found")),
            h("td.num", fmt.num(x.qty, 0)), h("td.num", fmt.inr(x.avg_cost)));
        }));
        const use = (mode) => {
          const clean = rows.filter((x) => x.symbol && x.qty > 0 && x.avg_cost > 0).map((x) => ({ symbol: x.symbol, qty: x.qty, avg_cost: x.avg_cost,
            kind: x.kind, name: x.kind === "fund" ? x.matched_name : undefined }));
          if (mode === "replace") state.holdings.splice(0, state.holdings.length, ...clean);
          else clean.forEach((c) => state.holdings.push(c));
          toast(`${clean.length} holdings loaded`, "success");
          clear(out);
          onDone();
        };
        clear(out,
          r.unmatched.length ? h("div.callout.warn", icon("alert"), h("div", `${r.unmatched.length} row(s) couldn't be matched to a stock or fund — fix the symbol (or MF:scheme code) or they'll be skipped.`)) : null,
          h("div.table-wrap.mt", h("table.t.compact", h("thead", h("tr", h("th", "In file"), h("th", "Symbol"), h("th", "Match"), h("th.num", "Qty"), h("th.num", "Avg cost"))), body)),
          h("div.row.mt", h("button.btn.primary", { onclick: () => use("replace") }, "Replace my holdings"), h("button.btn", { onclick: () => use("add") }, "Add to holdings")));
      } catch (e) { clear(out, h("div.callout.warn", icon("alert"), h("div", e.message))); }
    },
  });
  return h("div", zone, out);
}

// ── Results ─────────────────────────────────────────────────────────────
const RISK_ROWS = [
  ["Annual return", "annual_return", "pct", "Growth per year over the period"],
  ["Volatility", "volatility", "pct", "How much returns swing (annualised)"],
  ["Sharpe ratio", "sharpe", "num", "Return above the risk-free rate per unit of risk (>1 is good)"],
  ["Sortino ratio", "sortino", "num", "Like Sharpe, but only counts downside swings"],
  ["Beta", "beta", "num", "Moves vs Nifty: 1.2 means ~12% when Nifty moves 10%"],
  ["Alpha (Jensen)", "alpha", "pct", "Return beyond what beta explains"],
  ["Max drawdown", "max_drawdown", "pct", "Worst peak-to-trough fall"],
  ["VaR 95% (1 day)", "var_95", "pct", "Loss exceeded on 1 day in 20"],
  ["CVaR 95% (1 day)", "cvar_95", "pct", "Average loss on those worst days"],
];

function riskTable(risk) {
  const b = risk.benchmark || {};
  const val = (k, kind, src) => {
    let v = src[k];
    if (k === "max_drawdown" && v && typeof v === "object") v = v.pct;
    return kind === "pct" ? fmt.pct(v) : fmt.num(v, 2);
  };
  return h("div.table-wrap", h("table.t.compact",
    h("thead", h("tr", h("th", "Metric"), h("th.num", "Your portfolio"), h("th.num", "Nifty 50"), h("th.hide-sm", "What it means"))),
    h("tbody", RISK_ROWS.map(([label, k, kind, meaning]) => {
      const money = { var_95: "var_95_value", cvar_95: "cvar_95_value" }[k];
      return h("tr", h("td.strong", label),
        h("td.num", val(k, kind, risk), money && risk[money] ? h("div.small.faint", fmt.inr(risk[money], 0)) : null),
        h("td.num", k in b ? val(k, kind, b) : (k === "beta" ? "1.00" : h("span.faint", "—"))),
        h("td.small.muted.hide-sm", meaning));
    }))));
}

function healthBlock(health) {
  return h("div.stack", { style: { gap: "14px" } },
    h("div.hero-score", h("div", h("span.big", String(health.score)), h("span.of", " / 100")), gradeBadge(health.grade, true),
      h("div", h("div.strong", { style: { fontSize: "16px" } }, health.label), h("div.small.muted", "Portfolio health score"))),
    h("div.score-bars", health.components.map((c) => h("div.score-row",
      h("div.lbl", c.name),
      h("div.bar-track", { title: `${c.score} of ${c.max}` }, h("div.bar-fill", { style: { width: `${(c.score / c.max) * 100}%` } })),
      h("div.val.small", `${fmt.num(c.score, 1)} / ${c.max}`)))));
}

function heatmap(corr) {
  const names = corr.labels || corr.symbols;
  const n = names.length;
  const showNums = n <= 10;
  const grid = h("div.heatmap", { style: { gridTemplateColumns: `minmax(64px, auto) repeat(${n}, minmax(28px, 1fr))` } });
  grid.append(h("div"));
  names.forEach((s) => grid.append(h("div.hm-top", { title: s }, s.length > 8 ? `${s.slice(0, 7)}…` : s)));
  corr.matrix.forEach((row, i) => {
    grid.append(h("div.hm-lbl", { title: names[i] }, names[i].length > 14 ? `${names[i].slice(0, 13)}…` : names[i]));
    row.forEach((v, j) => {
      const { bg, fg } = diverging(i === j ? 0 : v);
      const cell = h("div.hm-cell", { style: { background: i === j ? "var(--surface-2)" : bg, color: fg } }, showNums && i !== j ? fmt.num(v, 2) : "");
      if (i !== j) attachTip(cell, () => h("div", h("div.strong", `${names[i]} × ${names[j]}`), `Correlation ${fmt.num(v, 2)}`,
        h("div.faint", v > 0.7 ? "Move almost together — little diversification" : v > 0.4 ? "Moderately linked" : v < 0 ? "Tend to move opposite" : "Fairly independent")));
      grid.append(cell);
    });
  });
  return h("div", h("div.hm-scroll", grid), h("div.hm-scale", h("span", "−1 opposite"), h("span.grad"), h("span", "+1 move together")));
}

function stressTable(rows, historical) {
  const maxAbs = Math.max(...rows.map((r) => Math.abs(r.portfolio_move || 0)), 0.01);
  return h("div.table-wrap", h("table.t.compact",
    h("thead", h("tr", h("th", "Scenario"), h("th.num", "Nifty"), h("th.num", "Your portfolio"), h("th.hide-sm", ""), h("th.num", "Value change"))),
    h("tbody", rows.map((r) => h("tr",
      h("td", h("div.strong", r.name), historical && r.period ? h("div.small.faint", r.period) : null,
        r.estimated && r.estimated.length ? h("div.small.faint", `Estimated for ${r.estimated.join(", ")} (not listed then)`) : null),
      h("td.num", fmt.pct(r.market_move)),
      h("td.num.strong", { class: r.portfolio_move < 0 ? "down" : "up" }, fmt.pct(r.portfolio_move)),
      h("td.hide-sm", { style: { width: "28%" } }, h("div.bar-track", h("div.bar-fill", { style: { width: `${(Math.abs(r.portfolio_move || 0) / maxAbs) * 100}%` } }))),
      h("td.num", fmt.inr(r.value_change, 0)))))));
}

function rebalanceTable(rb) {
  if (!rb.trades.length) return h("div.card-body.muted", rb.notes && rb.notes.length ? rb.notes.join(" ") : "No changes needed — your weights are within the limits.");
  return h("div",
    h("div.table-wrap", h("table.t.compact",
      h("thead", h("tr", h("th", "Action"), h("th", "Stock"), h("th.num", "Now"), h("th.num", "Target"), h("th.num", "Shares"), h("th.num", "Amount"), h("th.hide-sm", "Why"))),
      h("tbody", rb.trades.map((t) => h("tr",
        h("td", t.action === "Buy" || t.action === "Sell"
          ? h(`span.badge.${t.action === "Buy" ? "bullish" : "bearish"}`, icon(t.action === "Buy" ? "up" : "down"), t.action)
          : h("span.badge", icon("minus"), t.action)),
        h("td.sym", t.symbol), h("td.num", fmt.pct(t.current_weight)), h("td.num.strong", fmt.pct(t.target_weight)),
        h("td.num", fmt.num(Math.abs(t.shares), 0)), h("td.num", fmt.inr(Math.abs(t.trade_value), 0)), h("td.small.muted.hide-sm", t.reason)))))),
    h("div.card-foot", `Turnover ${fmt.pct(rb.turnover_pct)} of the portfolio · caps: ${fmt.pct(rb.max_stock_pct, { d: 0 })} per stock, ${fmt.pct(rb.max_sector_pct, { d: 0 })} per sector (change in Settings).`,
      rb.notes && rb.notes.length ? h("div", rb.notes.join(" ")) : null));
}

function insightsBody(ins) {
  return h("div.stack", { style: { gap: "12px" } },
    h("div.strong", { style: { fontSize: "15px" } }, ins.headline),
    h("p", ins.summary),
    h("div.grid.cols-3",
      h("div", h("h3.down", { style: { marginBottom: "6px" } }, "Key risks"), h("ul.bullets", (ins.key_risks || []).map((x) => h("li", x)))),
      h("div", h("h3", { style: { marginBottom: "6px" } }, "Suggested actions"), h("ul.bullets", (ins.actions || []).map((x) => h("li", x)))),
      h("div", h("h3.up", { style: { marginBottom: "6px" } }, "Doing well"), h("ul.bullets", (ins.good_points || []).map((x) => h("li", x))))),
    h("div.small.faint", `Written by ${ins.model} from the numbers above · educational, not investment advice.`));
}

function renderResults(box, a) {
  const s = a.summary, risk = a.risk, div = a.diversification;
  const perf = h("canvas", { id: "chart-perf", role: "img", "aria-label": "Portfolio vs Nifty 50, indexed to 100" });
  const dd = h("canvas", { id: "chart-dd", role: "img", "aria-label": "Portfolio drawdown" });
  const sector = h("canvas", { id: "chart-sector", role: "img", "aria-label": "Sector allocation" });
  const riskShare = h("canvas", { role: "img", "aria-label": "Weight versus share of risk" });
  const capC = h("canvas", { role: "img", "aria-label": "Market-cap mix" });
  const assetC = h("canvas", { role: "img", "aria-label": "Asset classes" });
  const hist = h("canvas", { role: "img", "aria-label": "Distribution of daily returns" });

  const insBox = h("div.card-body", lastInsights ? insightsBody(lastInsights) : h("div.row.wrap",
    h("span.muted", "Get a plain-English explanation of these results, the biggest risks and what to do about them."),
    h("button.btn.primary", { onclick: (e) => withBusy(e.currentTarget, async () => {
      try { lastInsights = await post(`/portfolio/${a.id}/insights`); clear(insBox, insightsBody(lastInsights)); }
      catch (err) { toast(err.message, "error"); }
    }) }, icon("sparkles"), "Explain with AI")));

  const pdfBtn = h("button.btn", { onclick: (e) => withBusy(e.currentTarget, async () => {
    try {
      const charts = {};
      for (const c of [perf, dd, sector]) { const png = exportPng(c); if (png) charts[c.id] = png; }
      const blob = await (await fetch(`/api/portfolio/${a.id}/report`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ charts }) })).blob();
      if (blob.type !== "application/pdf") throw new Error("Report expired — run the analysis again.");
      const url = URL.createObjectURL(blob);
      h("a", { href: url, download: `stocksage-portfolio-${new Date().toISOString().slice(0, 10)}.pdf` }).click();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err) { toast(err.message, "error"); }
  }) }, icon("download"), "PDF report");

  const holdCols = [
    { key: "label", label: "Holding" }, { key: "sector", label: "Sector / type", cls: "hide-sm" }, { key: "weight", label: "Weight", num: true },
    { key: "value", label: "Value", num: true }, { key: "pnl_pct", label: "Gain / loss", num: true }, { key: "volatility", label: "Volatility", num: true, cls: "hide-sm" },
    { key: "beta", label: "Beta", num: true, cls: "hide-sm" }, { key: "risk_contribution", label: "Share of risk", num: true }, { key: "flags", label: "Flags", nosort: true },
  ];
  const holdTable = sortableTable({
    cols: holdCols, rows: a.holdings, initial: { key: "weight", dir: "desc" }, compact: true,
    renderRow: (r) => h("tr", h("td", isFund(r)
      ? h("div", { title: r.name }, h("span.strong", r.label), h("div.name", [h("span.badge.kind", "Fund"), " ", r.category || r.cap_class || ""]))
      : h("div", h("a.sym", { href: `#/stock/${encodeURIComponent(r.symbol)}` }, r.symbol),
        h("div.name", r.kind === "etf" ? [h("span.badge.kind", "ETF"), " ", r.category || ""] : r.cap_class || ""))),
      h("td.small.hide-sm", r.sector || "—"), h("td.num.strong", fmt.pct(r.weight)), h("td.num", fmt.inr(r.value, 0)),
      h("td.num", change(r.pnl_pct, { pts: false, d: 1 })), h("td.num.hide-sm", fmt.pct(r.volatility, { d: 0 })), h("td.num.hide-sm", fmt.num(r.beta, 2)),
      h("td.num", fmt.pct(r.risk_contribution)), h("td.small", r.flags && r.flags.length ? r.flags.join(" · ") : h("span.faint", "—"))),
  });

  const fit = a.age_fit;
  const top3 = a.correlation.high_pairs || [];
  clear(box,
    h("div.page-head", { style: { marginTop: "28px" } }, h("div", h("h1", "Risk report"), h("div.sub", `As of ${fmt.dateTime(a.as_of)} · ${s.funds ? `${s.stocks} stocks + ${s.funds} funds` : `${s.holdings} holdings`} · ${LOOKBACKS.find((l) => l[0] === a.lookback)?.[1] || a.lookback} of prices`)),
      h("div.actions", pdfBtn)),
    h("div.grid.cols-main",
      h("div.card", h("div.card-body", healthBlock(a.health))),
      h("div.tiles", { style: { gridTemplateColumns: "1fr 1fr" } },
        h("div.tile", h("div.label", "Invested"), h("div.value", fmt.inrCompact(s.invested))),
        h("div.tile", h("div.label", "Current value"), h("div.value", fmt.inrCompact(s.current))),
        h("div.tile", h("div.label", "Gain / loss"), h("div.value", { class: s.pnl >= 0 ? "up" : "down" }, fmt.inrCompact(s.pnl)), h("div.note", change(s.pnl_pct, { pts: false, d: 1 }))),
        h("div.tile", h("div.label", "Total wealth"), h("div.value", fmt.inrCompact(s.total_wealth)), h("div.note", s.other_assets ? `incl. ${fmt.inrCompact(s.other_assets)} debt/gold/cash` : "equity only")))),
    a.warnings.length ? h("div.mt", a.warnings.map((w) => flag(SEV(w.severity), w.title, w.detail))) : null,
    h("div.card.mt", h("div.card-head", h("div", h("h2", "AI explanation"), h("div.sub", "Free AI model, using only the computed figures"))), insBox),
    h("div.grid.cols-2.mt",
      section("Performance vs Nifty 50", "Today's holdings over the lookback, both indexed to 100", h("div.card-body", h("div.chart-box", perf))),
      section("Drawdown", `Fall from the previous peak · worst ${fmt.pct(risk.max_drawdown?.pct)}${risk.max_drawdown?.recovered_on ? "" : " · not yet recovered"}`, h("div.card-body", h("div.chart-box", dd)))),
    h("div.grid.cols-2.mt",
      section("Risk metrics", `Risk-free rate ${fmt.pct(risk.risk_free_rate)} · ${risk.trading_days} trading days`, h("div.card-body.flush", riskTable(risk))),
      section("Where your risk comes from", "Weight in the portfolio vs share of total volatility", h("div.card-body", h("div.chart-box", { style: { height: `${Math.max(220, a.holdings.length * 44 + 60)}px` } }, riskShare)))),
    section("Holdings", "Click a column to sort", h("div.card-body.flush", h("div.table-wrap", holdTable))),
    h("div.grid.cols-3.mt",
      section("Sectors", `Largest: ${a.allocation.sectors[0]?.name || "—"}`, h("div.card-body", h("div.chart-box", { style: { height: `${Math.max(160, a.allocation.sectors.length * 34 + 30)}px` } }, sector))),
      section("Market-cap mix", fit.suggested_cap_mix ? `Suggested for you: ${fit.suggested_cap_mix}` : null, h("div.card-body", h("div.chart-box.sm", capC))),
      section("Asset classes", `${fit.profile} profile at age ${fit.age}`, h("div.card-body", h("div.chart-box.sm", assetC),
        h("div.callout.mt", icon("info"), h("div", fit.advice))))),
    h("div.grid.cols-2.mt",
      section("Correlation", `Average ${fmt.num(div.avg_correlation, 2)} · effective holdings ${fmt.num(div.effective_n, 1)} of ${div.count} · diversification ratio ${fmt.num(div.diversification_ratio, 2)}`,
        h("div.card-body", heatmap(a.correlation),
          top3.length ? h("div.mt.small", h("strong", "Highly correlated pairs: "), top3.map((p) => `${p.a} & ${p.b} (${fmt.num(p.corr, 2)})`).join(", ")) : null)),
      section("Daily returns", `Best day ${fmt.pct(risk.best_day)} · worst ${fmt.pct(risk.worst_day)} · ${fmt.pct(risk.positive_days, { d: 0 })} of days positive`, h("div.card-body", h("div.chart-box", hist)))),
    h("div.grid.cols-2.mt",
      section("Stress test — what if the market falls?", "Based on your portfolio's beta", h("div.card-body.flush", stressTable(a.stress.hypothetical, false))),
      section("Stress test — past crashes replayed", "Your current holdings through real market falls", h("div.card-body.flush", stressTable(a.stress.historical, true)))),
    section("Rebalancing suggestions", "Moves towards balanced risk within your stock and sector caps", h("div.card-body.flush", rebalanceTable(a.rebalance))),
    a.notes && a.notes.length ? h("div.small.faint.mt", a.notes.join(" ")) : null,
    h("div.small.faint.mt", "Educational analysis based on past prices — not investment advice."));
  box.querySelectorAll(":scope > .card").forEach((c) => c.classList.add("mt"));

  // Charts
  const P = a.series.performance;
  lineChart(perf, {
    labels: P.map((p) => p.date),
    series: [{ label: "Portfolio", data: P.map((p) => p.portfolio) }, { label: "Nifty 50", data: P.map((p) => p.nifty), slot: 1 }],
    yFormat: (v) => fmt.num(v, 0), endLabels: true, endFormat: (v) => fmt.num(v, 0),
    xFormat: (d) => new Date(d).toLocaleDateString("en-IN", { month: "short", year: "2-digit" }),
    tooltipTitle: (d) => fmt.date(d), maxXTicks: 7,
    tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.num(v, 1)} (${v >= 100 ? "+" : ""}${fmt.num(v - 100, 1)}%)`,
  });
  const D = a.series.drawdown;
  lineChart(dd, {
    labels: D.map((p) => p.date), series: [{ label: "Drawdown", data: D.map((p) => p.value), area: true, fillTo: "origin" }],
    yFormat: (v) => fmt.pct(v, { d: 0 }), xFormat: (d) => new Date(d).toLocaleDateString("en-IN", { month: "short", year: "2-digit" }),
    tooltipTitle: (d) => fmt.date(d), tooltipLabel: (_c, v) => `Below peak: ${fmt.pct(v)}`, maxXTicks: 7, yMax: 0,
  });
  const byRisk = [...a.holdings].sort((x, y) => y.risk_contribution - x.risk_contribution);
  barChart(riskShare, {
    labels: byRisk.map((r) => r.label || r.symbol), horizontal: true,
    series: [{ label: "Weight", data: byRisk.map((r) => r.weight) }, { label: "Share of risk", data: byRisk.map((r) => r.risk_contribution), slot: 1 }],
    yFormat: (v) => fmt.pct(v, { d: 0 }), tooltipLabel: (c, v) => `${c.dataset.label}: ${fmt.pct(v)}`,
  });
  const secs = a.allocation.sectors;
  barChart(sector, { labels: secs.map((x) => x.name), horizontal: true, series: [{ label: "Weight", data: secs.map((x) => x.weight) }],
    yFormat: (v) => fmt.pct(v, { d: 0 }), labelsOnBars: true, barFormat: (v) => fmt.pct(v, { d: 0 }), tooltipLabel: (_c, v) => fmt.pct(v) });
  const caps = a.allocation.market_cap;
  barChart(capC, { labels: caps.map((x) => x.name), horizontal: true, series: [{ label: "Weight", data: caps.map((x) => x.weight) }],
    yFormat: (v) => fmt.pct(v, { d: 0 }), labelsOnBars: true, barFormat: (v) => fmt.pct(v, { d: 0 }), tooltipLabel: (_c, v) => fmt.pct(v), yMax: 1, yMin: 0 });
  const assets = a.allocation.asset_classes.filter((x) => x.weight > 0);
  barChart(assetC, { labels: assets.map((x) => x.name), horizontal: true, series: [{ label: "Weight", data: assets.map((x) => x.weight) }],
    yFormat: (v) => fmt.pct(v, { d: 0 }), labelsOnBars: true, barFormat: (v) => fmt.pct(v, { d: 0 }), yMax: 1, yMin: 0,
    tooltipLabel: (c, v) => `${fmt.pct(v)} · ${fmt.inrCompact(assets[c.dataIndex].value)}` });
  const Hh = a.series.returns_histogram;
  barChart(hist, {
    labels: Hh.map((b) => `${fmt.num(b.from, 1)}%`), series: [{ label: "Days", data: Hh.map((b) => b.count) }], histogram: true,
    yFormat: (v) => fmt.num(v, 0), maxXTicks: 8,
    tooltipTitle: (_l, items) => { const b = Hh[items[0].dataIndex]; return `${fmt.num(b.from, 2)}% to ${fmt.num(b.to, 2)}%`; },
    tooltipLabel: (_c, v) => `${v} day${v === 1 ? "" : "s"}`,
  });
}

// ── Page ────────────────────────────────────────────────────────────────
export async function render(view, _route, ctx) {
  const results = h("div");
  const editorBox = h("div", skeletonRows(4));
  clear(view,
    pageHero({ icon: "briefcase", eyebrow: "Research", title: "Portfolio risk",
      sub: "Risk, diversification, stress tests and rebalancing for your stocks and mutual funds, from free NSE prices and AMFI NAVs." }),
    h("div.card", editorBox), results);

  let saved;
  try { saved = await get("/portfolio"); } catch (e) { clear(editorBox, h("div.card-body", e.message)); return; }
  const state = { holdings: saved.holdings.map((x) => ({ symbol: x.symbol, qty: x.qty, avg_cost: x.avg_cost, kind: x.kind, name: x.name, category: x.category })),
    age: saved.age, other: { ...saved.other_assets }, lookback: "1y" };
  let dirty = false;

  const ageIn = h("input.input.num", { type: "number", min: "10", max: "100", value: state.age });
  const otherIn = Object.fromEntries(["debt", "gold", "cash"].map((k) => [k, h("input.input.num", { type: "number", min: "0", step: "1000", value: state.other[k] || 0 })]));
  const lookSel = h("select.select", LOOKBACKS.map(([v, l]) => h("option", { value: v, selected: v === state.lookback ? "selected" : null }, l)));
  const payload = () => ({
    holdings: state.holdings.filter((x) => x.qty > 0 && x.avg_cost > 0).map((x) => ({ symbol: x.symbol, qty: x.qty, avg_cost: x.avg_cost })),
    age: Number(ageIn.value) || 30,
    other_assets: Object.fromEntries(Object.entries(otherIn).map(([k, el]) => [k, Number(el.value) || 0])), lookback: lookSel.value,
  });

  const tabBody = h("div.card-body");
  let tab = "holdings";
  const tabs = h("div.tabs");
  const drawTabs = () => {
    clear(tabs, [["holdings", "Holdings"], ["import", "Import from broker"]].map(([k, l]) => h("button", { class: tab === k ? "on" : "", onclick: () => { tab = k; drawTabs(); } }, l)));
    clear(tabBody, tab === "holdings" ? holdingsEditor(state, () => { dirty = true; }) : importPanel(state, () => { tab = "holdings"; dirty = true; drawTabs(); }));
  };
  drawTabs();

  const analyseBtn = h("button.btn.primary", { onclick: (e) => withBusy(e.currentTarget, async () => {
    const p = payload();
    if (!p.holdings.length) return toast("Add at least one holding", "error");
    clear(results, h("div.card.mt", h("div.card-body.row", h("span.spinner"), "Downloading price history and computing risk… (5-15 s)")));
    try {
      last = await post("/portfolio/analyse", { ...p, save: true });
      lastInsights = null;
      dirty = false;
      renderResults(results, last);
      results.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) { clear(results, h("div.card.mt", h("div.card-body", h("div.callout.warn", icon("alert"), h("div", err.message))))); }
  }) }, icon("play"), "Analyse risk");
  const saveBtn = h("button.btn", { onclick: (e) => withBusy(e.currentTarget, async () => {
    const p = payload();
    if (!p.holdings.length) return toast("Add at least one holding", "error");
    try { await put("/portfolio", { ...p, save: true }); dirty = false; toast("Portfolio saved", "success"); } catch (err) { toast(err.message, "error"); }
  }) }, "Save");

  clear(editorBox,
    h("div.card-head", h("div", h("h2", "Your holdings"), h("div.sub", saved.holdings.length ? `Saved ${fmt.ago(saved.holdings[0].updated_at)}` : "Not saved yet"))),
    tabs, tabBody,
    h("div.card-body", { style: { borderTop: "1px solid var(--border)" } },
      h("div.form-grid",
        h("div.field", h("label", "Your age"), ageIn, h("div.hint", "Sets the equity / cap-size guideline")),
        h("div.field", h("label", "Debt & FDs (₹)"), otherIn.debt),
        h("div.field", h("label", "Gold (₹)"), otherIn.gold),
        h("div.field", h("label", "Cash / emergency fund (₹)"), otherIn.cash),
        h("div.field", h("label", "Price history"), lookSel)),
      h("div.row.mt", analyseBtn, saveBtn, h("span.small.faint", "Your holdings are stored only on your own server."))));

  const warn = (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", warn);
  ctx.onLeave(() => window.removeEventListener("beforeunload", warn));
  if (last) renderResults(results, last);
  else if (!state.holdings.length) results.append(h("div.card.mt", empty("briefcase", "Add your holdings to get a risk report",
    "Enter stocks and mutual funds above, or import your broker's holdings file (Zerodha, Groww, Upstox, Kuvera…) or a screenshot.")));
}
