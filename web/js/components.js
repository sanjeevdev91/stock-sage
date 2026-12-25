// Shared domain components: event cards, ratio/field labels.
import { get } from "./api.js";
import { icon } from "./icons.js";
import { clear, fmt, h, symChip } from "./ui.js";

export const CATEGORY = {
  results: "Results", order_contract: "Order / contract", corporate_action: "Corporate action", m_and_a: "M&A",
  capex_expansion: "Expansion / capex", management_governance: "Management", regulatory_legal: "Regulatory / legal",
  insider_promoter: "Insider trade", institutional_deal: "Bulk / block deal", analyst_rating: "Analyst action",
  policy_macro: "Policy / macro", operational_update: "Operations", other: "Update",
};
export const SOURCE = { news: "News", filing: "NSE filing", insider: "Insider trade", deal: "NSE deal" };

const IMPACT = { high: ["High impact", 3], medium: ["Medium impact", 2], low: ["Low impact", 1] };

/** "▲ Could rise ~2.2%" when the AI estimated a real move, else "▲ Bullish" / "Neutral". Icon + words, never colour alone. */
export function moveSignal(e) {
  if (e.relevant === 0) return h("span.move-pill", "Not relevant");
  const s = e.sentiment;
  const ic = s === "bullish" ? "up" : s === "bearish" ? "down" : "minus";
  const text = e.expected_move >= 1 && s !== "neutral"
    ? `${s === "bearish" ? "Could fall" : "Could rise"} ~${e.expected_move}%`
    : s === "bullish" ? "Bullish" : s === "bearish" ? "Bearish" : "Neutral";
  return h(`span.move-pill${s ? `.${s}` : ""}`, { title: e.expected_move >= 1 ? "The AI's estimate of the likely price move" : "Sentiment" }, icon(ic), text);
}

// The alert bar (Settings → Event alerts), sent by the API with event lists.
let RULES = null;
let IN_ALERT_HOURS = null;
export function setAlertRules(rules, inAlertHours = null) { if (rules) RULES = rules; if (inAlertHours !== null) IN_ALERT_HOURS = inAlertHours; }

const clearsBar = (e) => RULES && e.relevant === 1 && e.status === "done" && (e.expected_move || 0) >= RULES.min_move
  && (e.confidence || 0) >= RULES.min_confidence && (RULES.direction === "down" ? e.sentiment === "bearish" : e.sentiment !== "neutral");

/** What happened on the phone side: sent, in the morning report, waiting for it, or held back (and why). */
export function alertChip(e) {
  const at = e.alert_at ? ` · ${fmt.ago(e.alert_at)}` : "";
  const chip = (cls, ic, text, title) => h(`span.alert-chip.${cls}`, { title: title || text }, icon(ic), text);
  switch (e.alert_status) {
    case "sent": return chip("sent", "bell", `Sent to Telegram${at}`);
    case "logged": return chip("sent", "bell", `Alert logged${at}`, "Logged as an alert (Telegram isn't set up)");
    case "reported": return chip("report", "file", `In the morning report${at}`);
    case "skipped": return chip("held", "minus", e.alert_note ? e.alert_note.replace(/^Not sent: /, "Not sent: ") : "Not sent: older than when the stock was added",
      e.alert_note || "Back-filled history from when the stock was added: never sent");
    case "failed": return chip("held", "alert", "Telegram send failed · retrying");
    default:
      if (!clearsBar(e)) return null;
      return IN_ALERT_HOURS
        ? chip("queued", "clock", "Alert queued", "Clears the alert bar: goes out with the next check")
        : chip("queued", "clock", "For the 08:30 morning report", "Found outside 8:30 am–5 pm on a trading day: it goes into the next morning report");
  }
}

export function impactLabel(impact) {
  const [label, n] = IMPACT[impact] || [];
  if (!label) return null;
  return h("span.impact", h("span.bars", { "aria-hidden": "true" },
    [1, 2, 3].map((i) => h(`i${i <= n ? ".on" : ""}`, { style: { height: `${3 + i * 3}px` } }))), label);
}

export function eventItem(e, { compact = false, showSymbol = true } = {}) {
  const sep = () => h("span.sep");
  const src = `${SOURCE[e.source_type] || e.source_type}${e.source && e.source !== "NSE" ? ` · ${e.source}` : ""}`;
  const meta = h("div.ev-meta",
    showSymbol ? symChip(e.symbol) : null,
    e.category ? h("span", CATEGORY[e.category] || e.category) : null,
    e.category ? sep() : null,
    h("span", src), sep(),
    h("span", { title: fmt.dateTime(e.published_at) }, fmt.ago(e.published_at)));
  const title = e.url
    ? h("a.ev-title", { href: e.url, target: "_blank", rel: "noopener noreferrer" }, e.title)
    : h("div.ev-title", e.title);
  const signal = h("div.ev-signal", moveSignal(e), e.relevant === 0 ? null : impactLabel(e.impact),
    !compact && e.confidence ? h("span.faint", `${Math.round(e.confidence * 100)}% confident · ${e.classified_by === "rules" ? "rule-based" : "AI"}`) : null,
    alertChip(e));
  const body = h("div.ev-body", meta, title, signal);
  // Filings carry real detail in the summary; for news it mostly repeats the headline, so the AI's reason replaces it.
  if (!compact && e.summary && e.summary.trim() && e.summary.trim() !== e.title.trim() && (!e.reasoning || e.source_type !== "news")) {
    body.append(h("div.ev-sum", e.summary.length > 280 ? `${e.summary.slice(0, 280)}…` : e.summary));
  }
  if (!compact && e.reasoning) {
    body.append(h("div.ev-why", icon("sparkles"), h("span", e.reasoning)));
  }
  if (e.also_reported > 0) {
    const more = h("div.mt-s");
    const btn = h("button.btn.ghost.sm", {
      style: { marginLeft: "-10px" },
      onclick: async () => {
        btn.disabled = true;
        try {
          const d = await get(`/events/${e.id}`);
          clear(more, h("ul.list-plain.small", d.duplicates.map((x) =>
            h("li", h("a", { href: x.url, target: "_blank", rel: "noopener noreferrer" }, x.title),
              h("span.faint", ` · ${x.source || ""} · ${fmt.ago(x.published_at)}`)))));
        } catch (err) { clear(more, h("span.small.down", err.message)); }
      },
    }, icon("link"), `+${e.also_reported} more source${e.also_reported > 1 ? "s" : ""}`);
    more.append(btn);
    body.append(more);
  }
  const cls = [compact ? "ev-compact" : "", e.relevant === 0 ? "irrelevant" : e.impact || "", e.relevant === 0 ? "" : e.sentiment || ""].filter(Boolean).join(".");
  return h(`div.ev${cls ? `.${cls}` : ""}`, h("div.rail"), body);
}

export const RATIOS = {
  revenue_growth: ["Revenue growth", "pct"], ebitda_growth: ["EBITDA growth", "pct"], profit_growth: ["Profit growth", "pct"],
  eps_growth: ["EPS growth", "pct"], gross_margin: ["Gross margin", "pct"], ebitda_margin: ["EBITDA margin", "pct"],
  ebit_margin: ["EBIT margin", "pct"], net_margin: ["Net margin", "pct"], roe: ["Return on equity (ROE)", "pct"],
  roa: ["Return on assets (ROA)", "pct"], roce: ["Return on capital (ROCE)", "pct"], asset_turnover: ["Asset turnover", "x"],
  current_ratio: ["Current ratio", "x"], quick_ratio: ["Quick ratio", "x"], cash_ratio: ["Cash ratio", "x"],
  debt_equity: ["Debt / equity", "x"], net_debt: ["Net debt", "cr"], net_debt_ebitda: ["Net debt / EBITDA", "x"],
  interest_coverage: ["Interest coverage", "x"], cfo_to_profit: ["Operating cash flow / profit", "x"], fcf: ["Free cash flow", "cr"],
  fcf_margin: ["FCF margin", "pct"], receivable_days: ["Receivable days", "days"], inventory_days: ["Inventory days", "days"],
  payable_days: ["Payable days", "days"], cash_conversion_cycle: ["Cash conversion cycle", "days"],
  effective_tax_rate: ["Effective tax rate", "pct"], other_income_share: ["Other income / pre-tax profit", "pct"],
  dividend_payout: ["Dividend payout", "pct"], share_change: ["Change in share count", "pct"], debt_growth: ["Debt growth", "pct"],
  receivables_growth: ["Receivables growth", "pct"],
};
export const RATIO_GROUPS = [
  ["Growth", ["revenue_growth", "ebitda_growth", "profit_growth", "eps_growth"]],
  ["Profitability", ["gross_margin", "ebitda_margin", "ebit_margin", "net_margin", "roe", "roa", "roce"]],
  ["Balance sheet", ["debt_equity", "net_debt", "net_debt_ebitda", "interest_coverage", "current_ratio", "quick_ratio", "cash_ratio", "debt_growth"]],
  ["Cash flow", ["cfo_to_profit", "fcf", "fcf_margin", "dividend_payout"]],
  ["Efficiency", ["asset_turnover", "receivable_days", "inventory_days", "payable_days", "cash_conversion_cycle", "receivables_growth"]],
  ["Other", ["effective_tax_rate", "other_income_share", "share_change"]],
];

export const FIELDS = [
  ["Income statement", { revenue: "Revenue from operations", other_income: "Other income", cogs: "Cost of materials / goods",
    employee_cost: "Employee cost", sga: "Other expenses (SG&A)", ebitda: "EBITDA", depreciation: "Depreciation",
    ebit: "EBIT", interest: "Finance costs", pbt: "Profit before tax", tax: "Tax", net_profit: "Net profit", eps: "EPS (₹)" }],
  ["Balance sheet", { total_assets: "Total assets", current_assets: "Current assets", cash: "Cash & liquid investments",
    receivables: "Trade receivables", inventory: "Inventories", fixed_assets: "Fixed assets", current_liabilities: "Current liabilities",
    payables: "Trade payables", total_debt: "Total borrowings", total_liabilities: "Total liabilities", total_equity: "Net worth",
    share_capital: "Share capital", reserves: "Reserves", shares_outstanding: "Shares outstanding (crore)" }],
  ["Cash flow", { cfo: "Operating cash flow", capex: "Capital expenditure", fcf: "Free cash flow", cfi: "Investing cash flow",
    cff: "Financing cash flow", dividends_paid: "Dividends paid" }],
];

export function fmtRatio(v, kind) {
  if (kind === "pct") return fmt.pct(v);
  if (kind === "x") return fmt.x(v);
  if (kind === "cr") return fmt.crore(v);
  if (kind === "days") return fmt.days(v);
  return fmt.num(v);
}
