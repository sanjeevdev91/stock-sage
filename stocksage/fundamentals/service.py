"""
Function 3 — AI Financial Intelligence & Red-Flag Detection.

Two entry points, both run in the background with progress updates:
  start_upload(file)   annual report PDF / statements Excel / CSV
  start_ticker(symbol) any NSE stock, statements from Yahoo Finance

Pipeline: statements → ratios → scores (Piotroski, Altman, Beneish) →
red flags → report card → AI narrative (pros, cons, strengths, weaknesses).
Everything numeric is computed deterministically; the AI only extracts
numbers from documents and writes the explanation.
"""

from __future__ import annotations

import json
import logging

from stocksage import background, db, llm
from stocksage.fundamentals import documents, extract, ratios as R, redflags, scoring, yahoo
from stocksage.market import prices as market, symbols
from stocksage.portfolio.analytics import clean
from stocksage.timeutil import iso

log = logging.getLogger(__name__)

FINANCIAL_HINTS = ("bank", "financial", "insurance", "credit", "capital markets", "nbfc", "asset management")
# Ratios that don't mean anything for a lender's balance sheet (deposits ≠ debt,
# interest is the cost of goods, no "current" assets…).
NON_FINANCIAL_ONLY = ("gross_margin", "ebitda_margin", "ebit_margin", "ebitda_growth", "roce", "asset_turnover",
                      "current_ratio", "quick_ratio", "cash_ratio", "debt_equity", "net_debt", "net_debt_ebitda",
                      "interest_coverage", "cfo_to_profit", "fcf", "fcf_margin", "receivable_days", "inventory_days",
                      "payable_days", "cash_conversion_cycle", "debt_growth", "receivables_growth", "other_income_share")

NARRATIVE_SYSTEM = """You are an experienced equity research analyst writing a company report card for a
retail investor in India. You receive computed figures (₹ crore), ratios, scores and red flags, plus
optional notes from the annual report. Use ONLY these inputs — never invent numbers. Be specific: cite
the metric and year. Plain English, short sentences.
Return JSON only:
{"verdict": "Strong" | "Good" | "Mixed" | "Weak" | "Risky",
 "one_liner": "<one sentence a busy investor can read>",
 "summary": "<4-6 sentences: business quality, growth, balance sheet, cash flows, valuation if given>",
 "strengths": ["<3-5>"], "weaknesses": ["<2-5>"],
 "pros": ["<3-5 reasons an investor might like it>"], "cons": ["<3-5 reasons for caution>"],
 "red_flag_commentary": ["<one line per red flag: how serious it really is and what to check>"],
 "what_to_watch": ["<3-4 things to track in the next results>"]}"""


def _set(aid: int, **fields) -> None:
    fields["updated_at"] = iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    db.execute(f"UPDATE analyses SET {sets} WHERE id = ?", (*fields.values(), aid))


def _is_financial(sector: str | None, industry: str | None) -> bool:
    """Banks, NBFCs, insurers, AMCs — their balance sheets need different ratios."""
    if (sector or "").lower() == "financial services":
        return True
    return any(h in (industry or "").lower() for h in FINANCIAL_HINTS)


def _quality_checks(statements: dict) -> list[str]:
    notes = []
    for y, s in statements.items():
        ta, te, tl = s.get("total_assets"), s.get("total_equity"), s.get("total_liabilities")
        if ta and te is not None and tl is not None and abs(te + tl - ta) > 0.03 * ta:
            notes.append(f"{y}: assets (₹{ta:,.0f} Cr) don't equal equity + liabilities (₹{te + tl:,.0f} Cr) — "
                         "some figures may be misread.")
        if s.get("revenue") and s.get("net_profit") and s["net_profit"] > s["revenue"] * 1.2:
            notes.append(f"{y}: profit exceeds revenue — check for one-off gains or misread units.")
    return notes


def build(base: dict, progress=lambda msg: None) -> dict:
    """base: {company, statements, market, qualitative, source_notes} → full analysis."""
    st = base["statements"]
    company = base["company"]
    fin = _is_financial(company.get("sector"), company.get("industry"))
    progress("Computing ratios and scores…")
    rat = R.compute(st)
    if fin:
        for y in rat:
            for k in NON_FINANCIAL_ONLY:
                rat[y].pop(k, None)
    years = sorted(st)
    cagrs = {}
    spans = {}
    for f in ("revenue", "net_profit", "ebitda", "total_equity"):
        cagrs[f], spans[f] = R.cagr(st, f)
    scores = {}
    if len(years) >= 2:
        scores["piotroski"] = scoring.piotroski(st[years[-1]], st[years[-2]])
        scores["beneish"] = scoring.beneish(st[years[-1]], st[years[-2]]) if not fin else {"m": None}
    scores["altman"] = scoring.altman(st[years[-1]]) if not fin else {"z": None, "zone": None}
    val = R.valuation(st[years[-1]], base.get("market") or {})
    flags = redflags.detect(st, rat, scores, base.get("qualitative") or {}, fin)
    card = scoring.report_card(rat, cagrs, scores, val, fin)
    penalty = min(25, sum({"critical": 10, "serious": 5, "warning": 2}[f["severity"]] for f in flags))
    if card["overall"]["score"] is not None:
        adj = max(0, card["overall"]["score"] - penalty)
        card["overall"].update(adjusted=adj, adjusted_grade=scoring.grade(adj), penalty=penalty)

    statements_out = {y: R.fill_derived(s) for y, s in st.items()}
    if fin:  # EBITDA / EBIT / FCF are not meaningful for lenders
        for s in statements_out.values():
            for k in ("ebitda", "ebit", "fcf"):
                s.pop(k, None)
    result = {
        "company": {**company, "is_financial": fin},
        "years": years,
        "statements": statements_out,
        "ratios": rat,
        "growth": {"cagr": cagrs, "span_years": spans},
        "scores": scores,
        "valuation": val,
        "scorecard": card,
        "red_flags": flags,
        "qualitative": base.get("qualitative") or {},
        "data_quality": _quality_checks(st) + base.get("source_notes", []),
    }
    progress("Writing the AI report card…")
    result["narrative"] = narrative(result)
    return clean(result)


def narrative(result: dict) -> dict:
    years = result["years"][-5:]
    compact = {
        "company": result["company"],
        "statements": {y: result["statements"][y] for y in years},
        "ratios": {y: {k: v for k, v in result["ratios"][y].items() if v is not None} for y in years},
        "growth": result["growth"], "scores": result["scores"], "valuation": result["valuation"],
        "scorecard": result["scorecard"], "red_flags": result["red_flags"],
        "annual_report_notes": result["qualitative"],
    }
    if result["company"].get("is_financial"):
        compact["analyst_note"] = ("This is a bank / financial company. Deposits and borrowings are its raw "
                                   "material, so do NOT discuss debt/equity, net cash, EBITDA, current ratio or "
                                   "free cash flow. Focus on ROE, ROA, profit and revenue growth, net margin, "
                                   "P/B and P/E, and any red flags.")
    def validate(r):
        if not isinstance(r, dict) or not r.get("summary") or not isinstance(r.get("pros"), list):
            raise ValueError("incomplete narrative")
    try:
        text = json.dumps(compact, default=str)
        task = "document" if len(text) > 18000 else "text"
        out, model = llm.complete_json(NARRATIVE_SYSTEM, text, task=task, max_tokens=2500, validate=validate)
        out["model"] = model
        return out
    except llm.LLMError as e:
        log.warning("Narrative failed: %s", e)
        card = result["scorecard"]["overall"]
        return {"verdict": None, "one_liner": "AI summary unavailable right now — the scores and flags below are complete.",
                "summary": f"Overall score {card.get('score')} ({card.get('grade')}). {len(result['red_flags'])} red flag(s) found.",
                "strengths": [], "weaknesses": [], "pros": [], "cons": [], "red_flag_commentary": [],
                "what_to_watch": [], "model": None, "error": str(e)[:300]}


# ─────────────────────────────────────────────────────────────────────────────
# Jobs
# ─────────────────────────────────────────────────────────────────────────────

def _new(title: str, source: str, symbol: str | None = None, filename: str | None = None) -> int:
    return db.execute("INSERT INTO analyses (title, symbol, source, filename, status, progress, created_at, updated_at) "
                      "VALUES (?, ?, ?, ?, 'processing', 'Queued…', ?, ?)",
                      (title, symbol, source, filename, iso(), iso()))


def _run(aid: int, fn) -> None:
    try:
        result = fn(lambda msg: _set(aid, progress=msg))
        _set(aid, status="done", progress="Done", result=db.dumps(result),
             title=result["company"].get("name") or "Company analysis", symbol=result["company"].get("symbol"))
    except (ValueError, llm.LLMError) as e:
        _set(aid, status="failed", error=str(e)[:500], progress="Failed")
    except Exception as e:
        log.exception("Analysis %s crashed", aid)
        _set(aid, status="failed", error=f"Unexpected error: {e}"[:500], progress="Failed")


def start_ticker(symbol: str) -> int:
    symbol = symbols.nse_symbol(symbol)
    if not symbols.is_known(symbol):
        raise ValueError(f"'{symbol}' is not a listed NSE equity symbol.")
    aid = _new(f"{symbol} — fundamentals", "ticker", symbol=symbol)

    def work(progress):
        progress("Downloading 4-5 years of statements from Yahoo Finance…")
        base = yahoo.statements(symbol)
        return build(base, progress)

    background.submit(_run, aid, work)
    return aid


def start_upload(data: bytes, filename: str) -> int:
    if len(data) > 40 * 1024 * 1024:
        raise ValueError("File is larger than 40 MB.")
    aid = _new(filename, "upload", filename=filename)

    def work(progress):
        progress("Reading the document…")
        doc = documents.read(data, filename)
        progress("Extracting financial statements with AI…")
        ext, model = extract.statements(doc)
        progress("Reviewing auditor's report, contingent liabilities and MD&A…")
        qual = extract.qualitative(doc)
        name = ext.get("company") or filename
        company = {"name": name, "symbol": None, "sector": None, "industry": None,
                   "basis": ext.get("basis"), "source": f"Uploaded file ({filename})", "extracted_by": model,
                   "unit_found": ext.get("unit_found")}
        market_data = {}
        hits = symbols.search(name, limit=1) if name else []
        if hits:
            sym = hits[0]["symbol"]
            info = market.company_info(sym)
            company.update(symbol=sym, sector=info.get("sector"), industry=info.get("industry"))
            market_data = {"market_cap_cr": info["market_cap"] / 1e7 if info.get("market_cap") else None}
        return build({"company": company, "statements": ext["years"], "market": market_data,
                      "qualitative": qual, "source_notes": doc.notes}, progress)

    background.submit(_run, aid, work)
    return aid


def get(aid: int) -> dict | None:
    row = db.one("SELECT * FROM analyses WHERE id = ?", (aid,))
    if row:
        row["result"] = db.loads(row["result"])
    return row


def list_recent(limit: int = 30) -> list[dict]:
    return db.query("SELECT id, title, symbol, source, filename, status, progress, error, created_at "
                    "FROM analyses ORDER BY id DESC LIMIT ?", (limit,))


def delete(aid: int) -> bool:
    return db.execute("DELETE FROM analyses WHERE id = ?", (aid,)) > 0
