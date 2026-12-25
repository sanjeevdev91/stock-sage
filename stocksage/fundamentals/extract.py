"""AI extraction of standardised statements (and audit/risk notes) from documents."""

from __future__ import annotations

import re

from stocksage import llm
from stocksage.fundamentals import fields
from stocksage.fundamentals.documents import Document
from stocksage.llm.client import Attachment

FIELD_LIST = "\n".join(f"  {k}: {v}" for k, v in fields.ALL.items())

STATEMENTS_SYSTEM = f"""You are a meticulous financial analyst who extracts numbers from Indian company
financial statements (Ind AS). Extract every fiscal year shown (usually current and previous year).

Rules:
- Convert ALL money values to ₹ crore (1 crore = 100 lakh = 10 million). Statements are often in
  ₹ lakh, ₹ million or ₹ thousand — read the "(₹ in …)" note and convert. EPS stays in ₹ per share.
  shares_outstanding is in crore shares.
- Prefer CONSOLIDATED statements when both consolidated and standalone appear.
- Use a fiscal-year label like "FY2026" for the year ended 31 March 2026.
- capex, dividends_paid and interest are positive numbers. Cash flows keep their sign (outflow negative).
- ebitda = profit before tax + finance costs + depreciation − other income, if not shown directly.
- ebit = profit before tax + finance costs, if not shown directly.
- total_debt = long-term + short-term borrowings (exclude lease liabilities unless only total shown).
- total_liabilities = total equity and liabilities − total equity.
- If a value is not present, omit it. Never guess.

Fields:
{FIELD_LIST}

Return JSON only:
{{"company": "<name>", "basis": "consolidated|standalone", "unit_found": "<unit as written>",
  "years": {{"FY2026": {{"revenue": 123.4, ...}}, "FY2025": {{...}}}}}}"""

QUAL_SYSTEM = """You review Indian annual-report pages for an investor. Using ONLY the text given, return JSON:
{"auditor_opinion": "unmodified|qualified|adverse|disclaimer|unknown",
 "auditor_concerns": ["<ONLY real concerns: qualifications / basis for qualified opinion, emphasis of matter,
                      material uncertainty, adverse CARO remarks. Short. [] if none>"],
 "key_audit_matters": ["<titles of key audit matters, short — these are routine, not concerns>"],
 "going_concern_doubt": true|false,
 "contingent_liabilities_cr": <total contingent liabilities in ₹ crore, or null>,
 "related_party_concerns": ["<ONLY unusual items: loans, guarantees or advances to promoter-group entities;
                            large purchases, sales or royalties with promoter-owned companies; anything not at
                            arm's length. Ignore routine dealings with subsidiaries and joint ventures, and with
                            the government / government entities for public-sector companies. [] if none>"],
 "management_highlights": ["<3-6 concrete points from management discussion: growth drivers, order book, capacity, guidance>"],
 "risks_disclosed": ["<3-6 key risks management discusses>"]}
Opinion: an audit report whose opinion says the statements "give a true and fair view" with no "except for" /
"basis for qualified opinion" is "unmodified". Key audit matters do NOT make an opinion modified.
Convert amounts to ₹ crore (statements are often in ₹ lakh or million). Use [] / null / "unknown" when the
text doesn't say."""


def _validate_statements(r):
    if not isinstance(r, dict) or not isinstance(r.get("years"), dict) or not r["years"]:
        raise ValueError("no years extracted")


def _clean_years(years: dict) -> dict:
    out = {}
    for label, vals in years.items():
        m = re.search(r"(20\d\d|19\d\d)", str(label))
        if not m or not isinstance(vals, dict):
            continue
        y = m.group(1)
        if re.search(r"(20\d\d)\s*[-–/]\s*(\d\d)\b", str(label)):  # "2025-26" → FY2026
            a, b = re.search(r"(20\d\d)\s*[-–/]\s*(\d\d)\b", str(label)).groups()
            y = a[:2] + b
        row = {}
        for k, v in vals.items():
            if k in fields.ALL and v is not None:
                try:
                    row[k] = round(float(str(v).replace(",", "")), 2)
                except ValueError:
                    continue
        if len(row) >= 4:
            out[f"FY{y}"] = row
    return dict(sorted(out.items()))


def statements(doc: Document) -> tuple[dict, str]:
    if doc.scanned_pdf:
        result, model = llm.complete_json(STATEMENTS_SYSTEM, "Extract the statements from this PDF.",
                                          attachments=[Attachment("application/pdf", doc.scanned_pdf)],
                                          max_tokens=6000, validate=_validate_statements)
    else:
        result, model = llm.complete_json(STATEMENTS_SYSTEM, doc.statement_text, task="document",
                                          max_tokens=6000, validate=_validate_statements)
    years = _clean_years(result["years"])
    if not years:
        raise ValueError("Couldn't find financial statement figures in this file.")
    return {"company": result.get("company"), "basis": result.get("basis"),
            "unit_found": result.get("unit_found"), "years": years}, model


def qualitative(doc: Document) -> dict:
    if not doc.qualitative_text:
        return {}
    try:
        result, _ = llm.complete_json(QUAL_SYSTEM, doc.qualitative_text, task="document", max_tokens=2500)
        return result if isinstance(result, dict) else {}
    except llm.LLMError:
        return {}

