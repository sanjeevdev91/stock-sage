"""
Read uploaded financial documents and pick out the parts worth sending to AI.

An Indian annual report is 200-400 pages; the statements are ~10 of them.
Pages are scored by the headings and line items that appear on financial
statements, auditor's reports, contingent-liability notes and MD&A, and only
the best pages are sent — fast, cheap and within free-tier limits.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pandas as pd

MAX_STATEMENT_CHARS = 60_000
MAX_QUAL_CHARS = 30_000
MAX_QUAL_PAGE_CHARS = 6_000


@dataclass
class Document:
    kind: str                       # pdf | spreadsheet
    pages: int = 0
    statement_text: str = ""
    qualitative_text: str = ""
    scanned_pdf: bytes | None = None  # image-only PDF small enough to send whole
    notes: list[str] = field(default_factory=list)


_STATEMENT_HINTS = {
    "balance": [r"balance sheet", r"total assets", r"equity and liabilities", r"total equity", r"non-current assets",
                r"current liabilities", r"borrowings", r"trade receivables", r"inventories"],
    "pnl": [r"statement of profit and loss", r"revenue from operations", r"total income", r"finance costs",
            r"profit before tax", r"tax expense", r"earnings per (equity )?share", r"depreciation and amortisation"],
    "cash": [r"cash flow", r"operating activities", r"investing activities", r"financing activities",
             r"net cash (generated|used|flow)", r"purchase of property"],
}
_QUAL_HINTS = {
    "auditor": [r"independent auditor", r"basis for (qualified )?opinion", r"emphasis of matter", r"key audit matters?",
                r"material uncertainty", r"going concern", r"qualified opinion", r"true and fair view"],
    "contingent": [r"contingent liabilit", r"claims against the (company|group) not acknowledged", r"guarantees",
                   r"commitments"],
    "related": [r"related party (transactions|disclosures)", r"key management personnel"],
    "mdna": [r"management discussion", r"outlook", r"opportunities", r"threats", r"risks and concerns",
             r"segment(-| )wise performance", r"order book", r"capacity utili[sz]ation"],
}


def _score(text: str, patterns: list[str]) -> int:
    t = text.lower()
    return sum(1 for p in patterns if re.search(p, t))


def _numeric_density(text: str) -> float:
    nums = re.findall(r"\d[\d,]{2,}(?:\.\d+)?", text)
    return len(nums) / max(1, len(text) / 1000)


def read_pdf(data: bytes) -> Document:
    import pymupdf

    doc = pymupdf.open(stream=data, filetype="pdf")
    texts = [p.get_text("text") for p in doc]
    out = Document(kind="pdf", pages=len(texts))
    total_chars = sum(len(t) for t in texts)
    if total_chars < 200 * max(1, len(texts)) * 0.2:
        # Image-only (scanned) PDF.
        if len(data) <= 15 * 1024 * 1024 and len(texts) <= 40:
            out.scanned_pdf = data
            out.notes.append("Scanned PDF — reading it with AI vision.")
            return out
        raise ValueError("This PDF looks scanned (no text layer) and is too large to read. "
                         "Upload just the financial statement pages, or a text-based PDF.")

    consolidated_bonus = [1 if re.search(r"consolidated", t[:600], re.I) else 0 for t in texts]
    scored = []
    for i, t in enumerate(texts):
        if len(t) < 300:
            continue
        s = sum(_score(t, pats) for pats in _STATEMENT_HINTS.values())
        density = _numeric_density(t)
        if s >= 3 and density > 4:
            scored.append((s + min(density, 30) / 10 + consolidated_bonus[i] * 2, i))
    scored.sort(reverse=True)
    pick = sorted(i for _, i in scored[:14])
    chunks, used = [], 0
    for i in pick:
        chunk = f"\n--- PAGE {i + 1} ---\n{texts[i]}"
        if used + len(chunk) > MAX_STATEMENT_CHARS:
            break
        chunks.append(chunk)
        used += len(chunk)
    out.statement_text = "".join(chunks)
    if not out.statement_text:
        # Short statement-only PDFs: just send everything.
        out.statement_text = "".join(f"\n--- PAGE {i + 1} ---\n{t}" for i, t in enumerate(texts))[:MAX_STATEMENT_CHARS]

    # Narrative pages: take the best page of each kind in turn (auditor first) so
    # one verbose section can't crowd the others out of the budget.
    ranked = {}
    for key, pats in _QUAL_HINTS.items():
        best = sorted(((_score(t, pats), i) for i, t in enumerate(texts) if len(t) > 300), reverse=True)
        need = 1 if key == "contingent" else 2  # the contingent-liability note has few distinctive phrases
        ranked[key] = [i for s, i in best[:3] if s >= need]
    chosen, used = {}, 0
    for rank in range(3):
        for key in ("auditor", "contingent", "mdna", "related"):
            if rank >= len(ranked[key]) or ranked[key][rank] in chosen:
                continue
            i = ranked[key][rank]
            text = texts[i][:MAX_QUAL_PAGE_CHARS]
            if used + len(text) > MAX_QUAL_CHARS:
                continue
            chosen[i] = (key, text)
            used += len(text)
    q_chunks = [f"\n--- PAGE {i + 1} ({key}) ---\n{text}" for i, (key, text) in sorted(chosen.items())]
    out.qualitative_text = "".join(q_chunks)
    out.notes.append(f"Read {len(texts)} pages; used {len(pick)} statement pages and {len(q_chunks)} narrative pages.")
    return out


def read_spreadsheet(data: bytes, filename: str) -> Document:
    if filename.lower().endswith((".xlsx", ".xls")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None)
    else:
        sheets = {"data": pd.read_csv(io.BytesIO(data), header=None, sep=None, engine="python")}
    parts = []
    for name, df in sheets.items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.empty:
            continue
        parts.append(f"\n--- SHEET: {name} ---\n" + df.head(300).to_csv(index=False, header=False))
    text = "".join(parts)
    if not text.strip():
        raise ValueError("The spreadsheet is empty.")
    return Document(kind="spreadsheet", statement_text=text[:MAX_STATEMENT_CHARS],
                    notes=[f"Read {len(sheets)} sheet(s)."])


def read(data: bytes, filename: str) -> Document:
    name = filename.lower()
    if name.endswith(".pdf"):
        return read_pdf(data)
    if name.endswith((".xlsx", ".xls", ".csv")):
        return read_spreadsheet(data, filename)
    raise ValueError("Upload a PDF (annual report / results), an Excel file or a CSV.")
