"""
Google News RSS — free, real-time, covers ET, Moneycontrol, Business Standard,
Mint, CNBC-TV18, Reuters… One query per stock using its news_query.
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import quote_plus

import feedparser
import requests

from stocksage.events import store
from stocksage.timeutil import iso, parse_any
from stocksage.watchlist import stocks

log = logging.getLogger(__name__)

RSS = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}

health = {"ok": None, "last_error": None, "last_success": None}

# Headlines that are never worth an LLM call: quote pages, market wraps, lists.
NOISE = [re.compile(p, re.I) for p in (
    r"\b(share|stock) price (today|live)\b",
    r"\bshare price\b.*\b(live|updates?|chart)\b",
    r"\bstocks? to (buy|watch|track)\b",
    r"\b(top|biggest) (gainers|losers)\b",
    r"\bbuzzing stocks\b", r"\bstocks in (the )?news\b", r"\bstocks? in focus\b",
    r"\bmarket (live|today|highlights|wrap|closing)\b",
    r"\b(sensex|nifty)\b.*\b(today|live|ends?|closes?|opens?|settles?)\b",
    r"\bstock market (today|live|update)\b",
    r"\b(intraday|technical) (picks?|calls?|view|outlook)\b",
    r"\bf&o\b", r"\boption chain\b", r"\bq\d fy\d+ results? (date|preview) list\b",
    # Recruitment / exam notices (e.g. "RRB NTPC admit card") — never stock news.
    r"\bRRB\b", r"\b(admit card|recruitment|vacanc(y|ies)|answer key|syllabus|exam (date|city)|city (intimation )?slip)\b",
)]


def _split_title(raw: str) -> tuple[str, str | None]:
    """'Headline - Publisher' → (headline, publisher)."""
    if " - " in raw:
        head, pub = raw.rsplit(" - ", 1)
        if len(pub) <= 60:
            return head.strip(), pub.strip()
    return raw.strip(), None


def fetch(stock: dict, window: str = "1d") -> list[dict]:
    url = RSS.format(q=quote_plus(f"{stock['news_query']} when:{window}"))
    try:
        resp = requests.get(url, headers=UA, timeout=20)
        if resp.status_code == 429:  # rate limited: back off once, then retry
            time.sleep(20)
            resp = requests.get(url, headers=UA, timeout=20)
        resp.raise_for_status()
        health.update(ok=True, last_success=iso())
    except requests.RequestException as e:
        health.update(ok=False, last_error=str(e)[:200])
        log.warning("Google News fetch failed for %s: %s", stock["symbol"], e)
        return []
    feed = feedparser.parse(resp.text)
    return list(feed.entries or [])


def ingest(stock: dict, window: str = "1d") -> dict:
    """Fetch + store new headlines for one stock. Returns counts."""
    counts = {"seen": 0, "new": 0, "filtered": 0, "dupes": 0}
    for entry in fetch(stock, window):
        counts["seen"] += 1
        title, publisher = _split_title(entry.get("title", ""))
        if not title:
            continue
        publisher = (entry.get("source") or {}).get("title") or publisher or "Google News"
        published = parse_any(entry.get("published"))
        event = {
            "symbol": stock["symbol"],
            "source_type": "news",
            "source": publisher,
            "title": title[:400],
            "summary": None,
            "url": entry.get("link"),
            "published_at": iso(published) if published else iso(),
            "content_hash": store.make_hash(stock["symbol"], "news", store.normalize_title(title)),
        }
        reason = None
        if not stocks.mentions(title, stock["aliases"]):
            reason = "Headline does not name the company (search match only)."
        elif any(p.search(title) for p in NOISE):
            reason = "Quote page, market wrap or stock list — not company news."
        if reason:
            event.update(store.rule_result(False, "neutral", "low", 0.9, "other", reason, status="filtered"))
        new_id = store.save(event, fuzzy=reason is None)
        if new_id:
            counts["filtered" if reason else "new"] += 1
        else:
            counts["dupes"] += 1
    return counts
