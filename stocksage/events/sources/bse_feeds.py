"""
BSE corporate announcements → events, for companies listed only on BSE.

Companies also listed on NSE get their filings from NSE (nse_feeds); the
same filing is published on both exchanges, so fetching both would only
duplicate it. Insider / SAST disclosures of BSE-only companies arrive here too,
as announcements, and are judged by the AI like any other filing.
"""

from __future__ import annotations

import re

from stocksage.events import store
from stocksage.events.sources.nse_feeds import ROUTINE_FILINGS
from stocksage.market import bse
from stocksage.timeutil import iso, parse_any

_BOILERPLATE = re.compile(r"^(please\s+(find|refer|see)|pfa\b|enclosed|attached)", re.I)
_REG30 = re.compile(r"^announcement\s+under\s+regulation\s+30\s*\(lodr\)\s*-\s*", re.I)


def ingest_filings(symbol: str, code: str, days: int = 2) -> dict:
    counts = {"seen": 0, "new": 0, "routine": 0}
    for a in bse.announcements(code, days=days):
        counts["seen"] += 1
        subject = _REG30.sub("", re.sub(r"\s+", " ", a.get("NEWSSUB") or "").strip()) or "Announcement"
        headline = max((re.sub(r"\s+", " ", a.get(k) or "").strip() for k in ("HEADLINE", "MORE")), key=len)
        detail = "" if _BOILERPLATE.match(headline) else headline
        kind = " / ".join(x.strip() for x in (a.get("CATEGORYNAME"), a.get("SUBCATNAME")) if x and x.strip())
        published = parse_any(a.get("DissemDT") or a.get("NEWS_DT"))
        attachment = (a.get("ATTACHMENTNAME") or "").strip()
        event = {
            "symbol": symbol,
            "source_type": "filing",
            "source": "BSE",
            "title": subject[:400],
            "summary": (f"[{kind}] {detail}" if kind else detail).strip()[:2000] or None,
            "url": bse.ATTACHMENT_URL.format(attachment) if attachment else None,
            "published_at": iso(published) if published else iso(),
            "content_hash": store.make_hash("bse-filing", str(a.get("NEWSID") or f"{code}|{subject}|{a.get('NEWS_DT')}")),
        }
        routine = bool(ROUTINE_FILINGS.search(f"{subject} | {a.get('SUBCATNAME') or ''}"))
        if routine:
            event.update(store.rule_result(True, "neutral", "low", 0.85, "other",
                                           f"Routine compliance filing ({subject[:80]})."))
        if store.save(event):
            counts["routine" if routine else "new"] += 1
    return counts
