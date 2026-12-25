"""
Turn a broker export into holdings.

- CSV / Excel (Zerodha Console, Groww, Upstox, Angel… exports): parsed
  deterministically by recognising column names; AI is only a fallback.
- Screenshot (PNG/JPG/WEBP): read by a free Gemini vision model.
Names are mapped to NSE / BSE symbols via the symbol master, and mutual-fund
scheme names (Groww, Zerodha Coin, Kuvera, CAMS exports) to AMFI schemes.
"""

from __future__ import annotations

import io
import re

import pandas as pd

from stocksage import llm
from stocksage.llm.client import Attachment
from stocksage.market import mutual_funds, symbols

SYMBOL_COLS = ["symbol", "tradingsymbol", "trading symbol", "instrument", "scrip", "stock", "stock name",
               "company", "company name", "security", "scheme name", "scheme", "fund name", "fund", "name",
               "scrip name"]
QTY_COLS = ["quantity available", "qty", "quantity", "shares", "units", "net qty", "holding qty", "free qty",
            "qty.", "available qty"]
COST_COLS = ["average price", "avg cost", "avg. cost", "avg price", "average cost", "buy avg", "buy average",
             "avg buy price", "average buy price", "buy price", "cost price", "avg. price", "avg nav",
             "average nav", "avg. nav", "purchase nav", "buy nav"]
INVESTED_COLS = ["invested value", "invested amount", "amount invested", "invested", "total cost", "cost value",
                 "buy value", "purchase value", "investment"]

VISION_PROMPT = """The image shows a stock portfolio holdings table from an Indian broker app
(Zerodha, Groww, Upstox, Angel One, Kuvera, etc.). Extract every stock AND mutual-fund row.
Return JSON only: {"holdings": [{"name": "<symbol, company name or full fund scheme name exactly as shown>",
"qty": <shares or fund units, number>, "avg_cost": <average buy price per share or average NAV, number>}]}
If only the invested amount is shown, set avg_cost to invested amount / qty. Skip total/summary rows.
Numbers without commas or ₹."""

TEXT_PROMPT = """Below is a broker holdings export converted to text. Extract every stock and mutual-fund holding.
Return JSON only: {"holdings": [{"name": "<symbol, company name or full fund scheme name>", "qty": <shares or units>,
"avg_cost": <average buy price per share or average NAV>}]}. Skip totals."""


def _num(v) -> float | None:
    if v is None or (isinstance(v, float) and v != v):
        return None
    s = re.sub(r"[₹,\s]", "", str(v))
    try:
        return float(s)
    except ValueError:
        return None


def _find(cols: dict[str, str], options: list[str]) -> str | None:
    for o in options:
        if o in cols:
            return cols[o]
    for o in options:  # partial match ("Avg. cost (₹)")
        for k, orig in cols.items():
            if o in k:
                return orig
    return None


def _frame_to_rows(df: pd.DataFrame) -> list[dict] | None:
    # Some exports have a few title lines before the header row: find it.
    for skip in range(0, min(15, len(df))):
        frame = df.iloc[skip:] if skip else df
        if skip:
            frame = frame.copy()
            frame.columns = [str(c) for c in df.iloc[skip - 1]]
        cols = {str(c).strip().lower(): c for c in frame.columns}
        s, q, c = _find(cols, SYMBOL_COLS), _find(cols, QTY_COLS), _find(cols, COST_COLS)
        inv = None if c else _find(cols, INVESTED_COLS)  # fund exports often give the amount, not the NAV
        if s and q and (c or inv):
            out = []
            for _, row in frame.iterrows():
                name, qty = str(row[s]).strip(), _num(row[q])
                cost = _num(row[c]) if c else ((_num(row[inv]) or 0) / qty if qty else None)
                if name and name.lower() not in ("nan", "total") and qty and qty > 0 and cost and cost > 0:
                    out.append({"name": name, "qty": qty, "avg_cost": cost})
            if out:
                return out
    return None


FUND_WORDS = re.compile(r"(?i)\b(fund|direct|regular|growth|idcw|dividend option|plan|fof|tax saver|elss)\b")


def resolve(name: str) -> dict:
    """Map a broker label ('RELIANCE', 'Reliance Industries Ltd', 'BEL-EQ', a fund's scheme name) to a holding."""
    raw = name.strip().upper()
    if mutual_funds.is_fund(raw) and mutual_funds.get(raw):
        return {"symbol": raw, "matched": "exact", "kind": "fund", "matched_name": mutual_funds.get(raw)["name"]}
    if FUND_WORDS.search(name) and not raw.endswith(" ETF"):
        q = _fund_query(name)
        hits = mutual_funds.search(q, limit=1) or mutual_funds.search(  # then without the plan words
            re.sub(r"(?i)\b(direct|regular|growth|idcw|dividend|payout|reinvestment|dir|gr)\b", " ", q), limit=1)
        if hits:
            return {"symbol": hits[0]["symbol"], "matched": "fund", "kind": "fund", "matched_name": hits[0]["name"]}
    cand = re.sub(r"(-EQ|-BE|\.NS|\.BO|\s+EQ)$", "", raw).strip()
    if symbols.lookup(cand):
        return {"symbol": cand, "matched": "exact"}
    hits = symbols.search(cand, limit=1)
    if hits:
        return {"symbol": hits[0]["symbol"], "matched": "name", "matched_name": hits[0]["name"]}
    return {"symbol": cand, "matched": "none"}


def _fund_query(name: str) -> str:
    """'Parag Parikh Flexi Cap Fund - Direct Plan - Growth' → the words that pick the scheme and its plan."""
    q = re.sub(r"(?i)\b(option|plan|fund|scheme|-)\b", " ", name)
    return " ".join(q.split())


def _finish(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        qty, cost = _num(r.get("qty")), _num(r.get("avg_cost"))
        if not r.get("name") or not qty or qty <= 0 or not cost or cost <= 0:
            continue
        res = resolve(str(r["name"]))
        out.append({"symbol": res["symbol"], "qty": qty, "avg_cost": round(cost, 4 if res.get("kind") == "fund" else 2),
                    "source_name": r["name"], "matched": res["matched"], "matched_name": res.get("matched_name"),
                    "kind": res.get("kind", "stock")})
    if not out:
        raise ValueError("No holdings could be read from this file.")
    return out


def from_file(data: bytes, filename: str, content_type: str | None) -> list[dict]:
    name = filename.lower()
    symbols.ensure_master()
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")) or (content_type or "").startswith("image/"):
        mime = content_type if (content_type or "").startswith("image/") else "image/png"
        result, _ = llm.complete_json("You extract structured data from images. JSON only.", VISION_PROMPT,
                                      attachments=[Attachment(mime, data)], max_tokens=3000)
        return _finish(result.get("holdings", []) if isinstance(result, dict) else result)
    if name.endswith((".xlsx", ".xls")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=0)
        frames = list(sheets.values())
    elif name.endswith((".csv", ".txt")):
        frames = [pd.read_csv(io.BytesIO(data), header=0, sep=None, engine="python")]
    else:
        raise ValueError("Upload a CSV, Excel file or a screenshot (PNG/JPG).")
    for df in frames:
        rows = _frame_to_rows(df)
        if rows:
            return _finish(rows)
    # Unknown layout → let the AI read it.
    text = "\n\n".join(df.head(200).to_csv(index=False) for df in frames)[:20000]
    result, _ = llm.complete_json("You extract structured data. JSON only.", TEXT_PROMPT + "\n\n" + text,
                                  max_tokens=3000)
    return _finish(result.get("holdings", []) if isinstance(result, dict) else [])
