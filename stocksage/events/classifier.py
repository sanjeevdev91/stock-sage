"""
LLM event classification.

Pending events are grouped by stock and sent in batches (≤8 per call) with
that stock's profile, so one call classifies several headlines and the model
can judge materiality (e.g. order value vs annual revenue). Results are
validated field-by-field; anything malformed is retried later, up to 3 times.
"""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict

from stocksage import db, llm
from stocksage.events import store
from stocksage.timeutil import ago, is_trading_day, iso, now_ist
from stocksage.watchlist import stocks

log = logging.getLogger(__name__)

BATCH = 8
MAX_ATTEMPTS = 3
CATEGORIES = ["results", "order_contract", "corporate_action", "m_and_a", "capex_expansion",
              "management_governance", "regulatory_legal", "insider_promoter", "institutional_deal",
              "analyst_rating", "policy_macro", "operational_update", "other"]

SYSTEM = """You are a senior equity research analyst covering Indian stocks (NSE/BSE).
For each event about the company below, decide (1) whether it is genuinely about THIS company and
(2) which way and how far it is likely to move its share price. The investor uses your answer to decide
whether to exit (or stay in) the stock, so only real, sizeable price movers count.

Return JSON only:
{"results": [{"id": <event id>, "relevant": true|false, "sentiment": "bullish"|"bearish"|"neutral",
  "impact": "high"|"medium"|"low", "expected_move_pct": <number>, "confidence": <0.0-1.0>,
  "category": "<category>", "duplicate_of": <id or null>,
  "reasoning": "<max 2 short sentences in plain English: what happened and why it matters for this stock>"}]}

expected_move_pct: your best estimate of the SIZE (not the direction) of the share-price reaction, in %,
over the next 1-3 sessions, or over the next few weeks if the news is likely to start a sustained rally
or slide (a guidance cut, a large new order pipeline, a ban or licence loss, a re-rating). 0 for noise.
Scale it to the company: a large cap rarely moves 3% on one piece of news; a small cap can move 10% on
one big order. Use the market cap and revenue below.

duplicate_of: if an event reports the same underlying development as one listed in "already_known" or
as an EARLIER event in this batch (same order, same deal, same result — just another outlet or
headline), give that event's id; otherwise null. Still classify duplicates normally.

relevant=false when: it is about another company/person with a similar name, a market wrap or list that
merely mentions the stock, or generic sector news with no company-specific angle.

impact follows expected_move_pct:
- high: 3% or more — results clearly above/below expectations, orders/contracts large vs annual revenue
  (roughly >10% for big companies, >5% for small ones), M&A, regulatory/legal action, fraud or
  governance issues, guidance change, credit-rating downgrade, lenders selling pledged promoter shares,
  big promoter buying/selling.
- medium: 1-3% — analyst upgrade/downgrade or target change, mid-size order (2-10% of revenue),
  management commentary with numbers, policy with a direct effect, notable operational update.
- low: under 1% or noise — routine filings, articles that only describe a price move, recycled/old news,
  vague commentary, small orders.

Rules: a headline that only reports a price move ("shares jump 4%") is an effect, not a cause — rate the
cause if one is stated, else neutral/low. News published more than 2 days before TODAY, or already
reported earlier, is mostly priced in: lower expected_move and confidence. Routine filings (trading-window
closure, board-meeting intimation, investor-meet schedule, newspaper ads, certificates) are low, 0. When torn between two impact levels pick the lower one; it is
worse to cry wolf than to miss a borderline event. Confidence = how sure you are of the direction and
of a move at least that big: 0.85 or more only when the news is clear, fresh, specific to this company
and large for its size. Categories: """ + ", ".join(CATEGORIES) + """.

Examples:
- "BEL bags ₹440 crore Navy order" (revenue ~₹23,000 Cr ⇒ ~2%) → relevant, bullish, low, 0.5, 0.85, order_contract
- "Small-cap XYZ wins ₹900 crore order" (revenue ~₹1,500 Cr ⇒ 60%) → relevant, bullish, high, 8, 0.9, order_contract
- "ICICI Bank shares rise 2% in a strong market" → relevant, neutral, low, 0, 0.8, other
- "RBI fines ICICI Bank ₹12 crore for KYC lapses" (profit ~₹45,000 Cr) → relevant, bearish, low, 0.5, 0.85, regulatory_legal
- "SEBI bars XYZ promoters, orders forensic audit" → relevant, bearish, high, 10, 0.9, regulatory_legal
- "Strand Larsen misses penalty" for Larsen & Toubro → relevant=false, neutral, low, 0, 0.95, other
(values in order: relevance, sentiment, impact, expected_move_pct, confidence, category)"""


def _context(stock: dict) -> str:
    p = stock.get("profile") or {}
    now = now_ist()
    lines = [f"TODAY: {now:%a %d %b %Y, %H:%M} IST" + ("" if is_trading_day(now.date()) else " (market closed today)"),
             f"COMPANY: {stock['name']} (NSE: {stock['symbol']})",
             f"SECTOR: {stock.get('sector') or 'n/a'} / {stock.get('industry') or 'n/a'}"]
    if stock.get("market_cap_cr"):
        lines.append(f"MARKET CAP: ₹{stock['market_cap_cr']:,.0f} crore")
    if stock.get("revenue_cr"):
        lines.append(f"ANNUAL REVENUE: ₹{stock['revenue_cr']:,.0f} crore")
    if p:
        lines.append(f"BUSINESS: {p.get('business', '')}")
        if p.get("bullish_triggers"):
            lines.append("MOVES IT UP: " + "; ".join(p["bullish_triggers"]))
        if p.get("bearish_triggers"):
            lines.append("MOVES IT DOWN: " + "; ".join(p["bearish_triggers"]))
        if p.get("key_metric"):
            lines.append(f"KEY METRIC: {p['key_metric']}")
        if p.get("ignore"):
            lines.append(f"TREAT AS NOISE: {p['ignore']}")
    lines.append("Names the press uses: " + ", ".join(stock.get("aliases") or []))
    return "\n".join(lines)


def _clean(item: dict) -> dict | None:
    try:
        sentiment = str(item["sentiment"]).lower().strip()
        impact = str(item["impact"]).lower().strip()
        if sentiment not in ("bullish", "bearish", "neutral") or impact not in ("high", "medium", "low"):
            return None
        conf = max(0.0, min(1.0, float(item.get("confidence", 0.5))))
        try:
            move = abs(float(item["expected_move_pct"]))
        except (KeyError, TypeError, ValueError):
            move = store.IMPACT_MOVE[impact]  # no estimate: the typical move for its impact level
        category = str(item.get("category") or "other").strip().lower()
        relevant = item.get("relevant", True)
        relevant = relevant if isinstance(relevant, bool) else str(relevant).lower() == "true"
        try:
            dup = int(item["duplicate_of"]) if item.get("duplicate_of") not in (None, "", "null") else None
        except (TypeError, ValueError):
            dup = None
        return {
            "relevant": 1 if relevant else 0,
            "sentiment": sentiment if relevant else "neutral",
            "impact": impact if relevant else "low",
            "expected_move": round(min(move, 50.0), 1) if relevant else 0.0,
            "confidence": round(conf, 2),
            "category": category if category in CATEGORIES else "other",
            "reasoning": str(item.get("reasoning") or "").strip()[:600],
            "duplicate_of": dup,
        }
    except (KeyError, TypeError, ValueError):
        return None


def _known_stories(symbol: str, exclude: set[int]) -> list[dict]:
    """Recent relevant stories for this stock, so the model can spot repeats."""
    rows = db.query(
        """SELECT id, title FROM events WHERE symbol = ? AND status = 'done' AND relevant = 1
           AND duplicate_of IS NULL AND impact IN ('high','medium') AND published_at >= ?
           ORDER BY published_at DESC LIMIT 12""", (symbol, ago(hours=72)))
    return [{"id": r["id"], "title": r["title"]} for r in rows if r["id"] not in exclude]


def classify_batch(stock: dict, events: list[dict]) -> int:
    ids = {e["id"] for e in events}
    events = sorted(events, key=lambda e: e.get("published_at") or "")
    payload = {
        "already_known": _known_stories(stock["symbol"], ids),
        "events": [{
            "id": e["id"], "type": e["source_type"], "source": e.get("source"),
            "published": (e.get("published_at") or "")[:16],
            "title": e["title"], "details": (e.get("summary") or "")[:600] or None,
        } for e in events],
    }
    system = SYSTEM + "\n\n" + _context(stock)
    valid_dups = ids | {k["id"] for k in payload["already_known"]}

    def validate(r):
        if not isinstance(r, dict) or not isinstance(r.get("results"), list):
            raise ValueError("missing results list")

    db.executemany("UPDATE events SET attempts = attempts + 1 WHERE id = ?", [(i,) for i in ids])
    try:
        result, model = llm.complete_json(system, json.dumps(payload, ensure_ascii=False),
                                          max_tokens=350 * len(events) + 600, validate=validate)
    except llm.LLMError as e:
        log.warning("Classification failed for %s: %s", stock["symbol"], str(e)[:200])
        _fail_exhausted(ids)
        return 0

    done = 0
    for item in result["results"]:
        try:
            eid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if eid not in ids:
            continue
        clean = _clean(item)
        if not clean:
            continue
        dup = clean["duplicate_of"]
        if dup == eid or dup not in valid_dups:
            dup = None
        db.execute(
            """UPDATE events SET status='done', relevant=?, sentiment=?, impact=?, expected_move=?, confidence=?,
               category=?, reasoning=?, classified_by=?, classified_at=?, duplicate_of=?
               WHERE id=? AND status='pending'""",
            (clean["relevant"], clean["sentiment"], clean["impact"], clean["expected_move"], clean["confidence"],
             clean["category"], clean["reasoning"], model, iso(), dup, eid))
        done += 1
    _fail_exhausted(ids)
    return done


def _fail_exhausted(ids: set[int]) -> None:
    db.executemany("UPDATE events SET status='failed' WHERE id=? AND status='pending' AND attempts >= ?",
                   [(i, MAX_ATTEMPTS) for i in ids])


def classify_pending(limit: int = 48) -> dict:
    if not llm.client.any_configured():
        return {"classified": 0, "skipped": "no AI key configured"}
    pending = db.query("SELECT * FROM events WHERE status = 'pending' ORDER BY published_at DESC LIMIT ?",
                       (limit,))
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for e in pending:
        by_symbol[e["symbol"]].append(e)
    classified = calls = 0
    for symbol, evs in by_symbol.items():
        stock = stocks.get(symbol) or {"symbol": symbol, "name": symbol, "aliases": [symbol]}
        for i in range(0, len(evs), BATCH):
            if calls:
                time.sleep(1.5)  # spread load across the per-minute token limits
            classified += classify_batch(stock, evs[i:i + BATCH])
            calls += 1
    return {"pending": len(pending), "classified": classified, "llm_calls": calls}
