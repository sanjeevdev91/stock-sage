"""
Read the parts of an IPO's Red Herring Prospectus (RHP) that matter for a decision.

NSE publishes the RHP as a zip of one or more PDFs (often 400-700 pages). Only a
few sections are needed: the business overview, the summary of financials,
the objects of the issue (where the money goes), the basis for the issue price
(EPS, P/E, RoNW, NAV and listed peers), the start of the risk factors and of the
litigation section. Everything is read in memory; nothing is written to disk.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile

import fitz  # pymupdf

from stocksage.market import nse

log = logging.getLogger(__name__)

MAX_PAGES = 1500
_SECTION_NO = r"(SECTION\s*[-–:]?\s*[IVXL]+\s*[-–:.]?\s*)?"
# (key, heading, characters to keep) — in the order they are given to the AI
SECTIONS = (
    ("business", r"(OUR\s+BUSINESS|BUSINESS\s+OVERVIEW)", 7000),
    ("financials", r"SUMMARY\s+OF\s+(THE\s+)?(RESTATED\s+)?FINANCIAL\s+(INFORMATION|STATEMENTS?)", 6000),
    ("objects", r"OBJECTS?\s+OF\s+THE\s+(OFFER|ISSUE)", 4500),
    ("basis", r"BASIS\s+(FOR|OF)\s+(THE\s+)?(OFFER|ISSUE)\s+PRICE", 9000),
    ("risks", r"RISK\s+FACTORS", 5000),
    ("litigation", r"OUTSTANDING\s+LITIGATIONS?(\s+AND\s+MATERIAL\s+DEVELOPMENTS)?", 2500),
)
_TOC_LINE = re.compile(r"(\.{4,}|…{2,})\s*\d+\s*$|\s{2,}\d{1,4}\s*$")
# The zip also carries SEBI's generic "General Information Document" and ads.
_NOT_RHP = re.compile(r"\bGID\b|general\s+information|corrigendum|addendum|\bad\b", re.I)


def _pdfs(data: bytes) -> list[bytes]:
    """The prospectus PDF inside an NSE zip (or the bytes themselves if it is already a PDF)."""
    if data[:4] == b"%PDF":
        return [data]
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if i.filename.lower().endswith(".pdf")]
            main = [i for i in infos if not _NOT_RHP.search(i.filename.rsplit("/", 1)[-1])] or infos
            main.sort(key=lambda i: i.file_size, reverse=True)
            return [z.read(main[0])] if main else []
    except zipfile.BadZipFile:
        return []


def _pages(data: bytes) -> list[str]:
    pages: list[str] = []
    for pdf in _pdfs(data):
        try:
            with fitz.open(stream=pdf, filetype="pdf") as doc:
                for page in doc:
                    if len(pages) >= MAX_PAGES:
                        break
                    pages.append(page.get_text("text") or "")
        except Exception as e:  # damaged part: keep what was read
            log.warning("Could not read part of the prospectus: %s", e)
    return pages


def _is_toc(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    hits = sum(1 for ln in lines if _TOC_LINE.search(ln))
    return hits >= 6 or "TABLE OF CONTENTS" in text[:400].upper()


def _clean(text: str) -> str:
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not re.fullmatch(r"\d{1,4}", ln)]
    return re.sub(r"\n{2,}", "\n", "\n".join(lines))


def _starts_section(page: str, rx: re.Pattern) -> bool:
    """A section's first page carries its title, in capitals, on a line of its own near the top."""
    lines = [ln.strip() for ln in page.splitlines() if ln.strip()][:10]
    return any(ln.isupper() and len(ln) < 100 and rx.fullmatch(re.sub(r"\s+", " ", ln)) for ln in lines)


def find_sections(pages: list[str]) -> dict[str, dict]:
    """{key: {"page": first page (1-based), "text": excerpt}} for each section found."""
    out: dict[str, dict] = {}
    for key, pattern, budget in SECTIONS:
        rx = re.compile(_SECTION_NO + pattern)
        for i, page in enumerate(pages):
            if i < 3 or not _starts_section(page, rx) or _is_toc(page):
                continue
            text, j = "", i
            while j < len(pages) and len(text) < budget:
                text += _clean(pages[j]) + "\n"
                j += 1
            out[key] = {"page": i + 1, "text": text[:budget]}
            break
    return out


def read(url: str) -> dict:
    """Download and excerpt an RHP. Returns {"pages", "sections", "error"}."""
    data = nse.archive_file(url)
    if not data:
        return {"pages": 0, "sections": {}, "error": "The offer document could not be downloaded."}
    pages = _pages(data)
    if not pages:
        return {"pages": 0, "sections": {}, "error": "The offer document could not be read."}
    sections = find_sections(pages)
    if not sections and sum(len(p) for p in pages) < 2000:
        return {"pages": len(pages), "sections": {}, "error": "The offer document is a scanned image."}
    return {"pages": len(pages), "sections": sections, "error": None}
