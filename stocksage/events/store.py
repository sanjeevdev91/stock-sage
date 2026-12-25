"""
Saving events with two layers of de-duplication:

1. exact: content_hash (UNIQUE) — same story id / same normalized title
2. fuzzy: the same story re-published by another outlet with a slightly
   different headline (token-set Jaccard similarity over the last 72h)

Fuzzy de-dup matters because every duplicate we skip is an LLM call saved.

prune() keeps each stock's event log short (15 stories by default). Hashes of
deleted events go into seen_hashes so the same story isn't fetched again.
"""

from __future__ import annotations

import hashlib
import re

from stocksage import db, settings
from stocksage.timeutil import ago, iso

NOISE_HOURS = 24  # filtered-out / irrelevant headlines: kept a day for the Filtered view
SEEN_DAYS = 14    # longer than any source looks back (news 1-2 days, filings 3, insider trades 10)
COPIES_PER_STORY = 3  # "also reported by" copies kept with each story
# Typical price reaction (%) for each impact level, when no estimate was made.
IMPACT_MOVE = {"high": 2.0, "medium": 1.0, "low": 0.3}

_STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "with", "at", "by", "from", "as",
         "is", "are", "its", "it", "after", "over", "into", "ltd", "limited", "share", "shares", "stock",
         "stocks", "says", "say", "be", "has", "have", "will", "this", "that", "rs", "inr", "crore", "cr"}


def normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w%₹.& ]+", " ", title.lower())).strip()


def tokens(title: str) -> set[str]:
    return {t for t in normalize_title(title).split() if t not in _STOP and len(t) > 1}


def make_hash(*parts: str) -> str:
    return hashlib.sha256("|".join(p.strip().lower() for p in parts).encode()).hexdigest()


def is_near_duplicate(symbol: str, title: str, threshold: float = 0.6) -> bool:
    new = tokens(title)
    if len(new) < 3:
        return False
    recent = db.query("SELECT title FROM events WHERE symbol = ? AND source_type = 'news' AND fetched_at >= ?",
                      (symbol, ago(hours=72)))
    for r in recent:
        old = tokens(r["title"])
        if old and len(new & old) / len(new | old) >= threshold:
            return True
    return False


def save(event: dict, *, fuzzy: bool = False) -> int | None:
    """
    event keys: symbol, source_type, source, title, summary, url, published_at,
                content_hash, and optionally status/relevant/sentiment/impact/
                confidence/category/reasoning/classified_by (pre-classified by rules).
    Returns the new id, or None when it's a duplicate.
    """
    h = event["content_hash"]
    if db.one("SELECT 1 FROM events WHERE content_hash = ? UNION ALL "
              "SELECT 1 FROM seen_hashes WHERE content_hash = ?", (h, h)):
        return None  # already stored, or stored and later pruned
    if fuzzy and is_near_duplicate(event["symbol"], event["title"]):
        return None
    row = {"fetched_at": iso(), "status": "pending", **event}
    if row["status"] != "pending":
        row.setdefault("classified_at", iso())
    return db.insert_or_ignore("events", row)


def prune(keep: int | None = None) -> int:
    """
    Keep each stock's event log to its `keep` newest stories (classified,
    relevant, not a repeat of another one). Older stories are deleted together
    with their "also reported by" copies; a kept story keeps its newest
    COPIES_PER_STORY copies. Filtered-out and irrelevant headlines
    are kept the same way (newest `keep` per stock) and for NOISE_HOURS at most.
    The events of stocks no longer on the watchlist (or in the portfolio) go too.

    Never deleted: events still waiting for the AI, and stories that may still
    need their alert (e.g. held during quiet hours). Returns the number deleted.
    Deleted headlines are remembered (seen_hashes) so the sources don't bring them back.
    """
    keep = int(settings.get("storage.keep_entries") if keep is None else keep)
    # Stories that may still go out (as an alert or in the next morning report).
    awaiting = {r["id"] for r in db.query(
        """SELECT e.id FROM events e JOIN watchlist w ON w.symbol = e.symbol AND w.alerts_enabled = 1
           WHERE e.status = 'done' AND e.relevant = 1 AND e.duplicate_of IS NULL
             AND COALESCE(e.expected_move, 0) >= ? AND e.published_at >= ?
             AND NOT EXISTS (SELECT 1 FROM alerts a WHERE a.dedup_key = 'event:' || e.id)""",
        (settings.get("alerts.min_move_pct"), ago(days=6)))}
    older = db.query(
        """SELECT id FROM (
               SELECT id, ROW_NUMBER() OVER (PARTITION BY symbol
                          ORDER BY COALESCE(published_at, fetched_at) DESC, id DESC) AS rn
               FROM events WHERE status = 'done' AND relevant = 1 AND duplicate_of IS NULL) ranked
           WHERE rn > ?""", (keep,))
    noise = db.query(
        """SELECT id FROM (
               SELECT id, fetched_at, ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY fetched_at DESC, id DESC) AS rn
               FROM events
               WHERE status IN ('filtered','failed') OR (status = 'done' AND COALESCE(relevant, 0) = 0)) ranked
           WHERE rn > ? OR fetched_at < ?""", (keep, ago(hours=NOISE_HOURS)))
    unwatched = db.query(
        """SELECT id FROM events e
           WHERE NOT EXISTS (SELECT 1 FROM watchlist w WHERE w.symbol = e.symbol)
             AND NOT EXISTS (SELECT 1 FROM holdings h WHERE h.symbol = e.symbol)""")
    copies = db.query(
        """SELECT id FROM (
               SELECT id, ROW_NUMBER() OVER (PARTITION BY duplicate_of
                          ORDER BY COALESCE(published_at, fetched_at) DESC, id DESC) AS rn
               FROM events WHERE duplicate_of IS NOT NULL) ranked
           WHERE rn > ?""", (COPIES_PER_STORY,))
    ids = list({r["id"] for r in older if r["id"] not in awaiting}
               | {r["id"] for r in noise} | {r["id"] for r in unwatched} | {r["id"] for r in copies})
    deleted = 0
    with db.connect() as c:
        deleted += _forget(c, ids)
        # Copies of a story that is gone (just now or earlier) go too.
        orphans = c.execute("""SELECT d.id FROM events d WHERE d.duplicate_of IS NOT NULL
                               AND NOT EXISTS (SELECT 1 FROM events p WHERE p.id = d.duplicate_of)""").fetchall()
        deleted += _forget(c, [r["id"] for r in orphans])
    return deleted


def _forget(c, ids: list[int]) -> int:
    """Delete events, remembering their hashes so the sources don't bring them back."""
    now, n = iso(), 0
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" for _ in part)
        c.execute(f"INSERT OR IGNORE INTO seen_hashes (content_hash, seen_at) "
                  f"SELECT content_hash, ? FROM events WHERE id IN ({marks})", (now, *part))
        n += c.execute(f"DELETE FROM events WHERE id IN ({marks})", part).rowcount
    return n


def forget_old_hashes() -> int:
    return db.execute("DELETE FROM seen_hashes WHERE seen_at < ?", (ago(days=SEEN_DAYS),))


def rule_result(relevant: bool, sentiment: str, impact: str, confidence: float, category: str,
                reasoning: str, status: str = "done", expected_move: float | None = None) -> dict:
    """Fields for an event classified by deterministic rules instead of the LLM."""
    if expected_move is None:
        expected_move = IMPACT_MOVE.get(impact, 0.0) if relevant else 0.0
    return {"status": status, "relevant": 1 if relevant else 0, "sentiment": sentiment, "impact": impact,
            "expected_move": expected_move, "confidence": confidence, "category": category,
            "reasoning": reasoning, "classified_by": "rules"}
