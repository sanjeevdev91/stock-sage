"""
NSE exchange data → events:

- corporate announcements (results, orders, M&A, dividends, credit ratings…)
- insider / promoter trades (SEBI PIT disclosures) — classified by rules
- bulk & block deals — classified by the LLM (it knows who the funds are)
- FII / DII daily flows — stored for the dashboard and digests (market-wide)
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime

from stocksage import db
from stocksage.events import store
from stocksage.market import nse
from stocksage.timeutil import ist_today, iso, parse_any

log = logging.getLogger(__name__)

# Filing types that are pure compliance paperwork → stored as low/neutral without an LLM call.
ROUTINE_FILINGS = re.compile("|".join([
    r"trading window", r"regulation 74\s*\(5\)", r"certificate under sebi", r"newspaper publication",
    r"loss of share certificate", r"duplicate share", r"share certificate", r"registrar",
    r"compliance certificate", r"investor complaints?", r"statement of deviation", r"reg\. ?7\s*\(3\)",
    r"esop|esos|employee stock", r"change in director'?s? contact", r"book closure", r"secretarial",
    r"intimation of (analyst|investor) meet", r"analysts?/institutional investor meet", r"con\.? ?call updates",
    r"analyst\s*/\s*investor meet",
    r"record date", r"postal ballot", r"notice of (agm|egm)", r"annual report", r"business responsibility",
    r"shareholders meeting", r"voting results", r"scrutinizer", r"copy of",
]), re.I)


def _cr(value) -> float:
    try:
        return float(value) / 1e7
    except (TypeError, ValueError):
        return 0.0


def _first_sentence(text: str, limit: int = 220) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[: limit - 1].rsplit(" ", 1)[0] + "…"


# ─────────────────────────────────────────────────────────────────────────────
# Corporate announcements
# ─────────────────────────────────────────────────────────────────────────────

def ingest_filings(symbol: str, days: int = 2) -> dict:
    counts = {"seen": 0, "new": 0, "routine": 0}
    for a in nse.announcements(symbol, days=days):
        counts["seen"] += 1
        desc = (a.get("desc") or "Announcement").strip()
        detail = (a.get("voiceSummary") or a.get("attchmntText") or "").strip()
        title = _first_sentence(detail) if a.get("voiceSummary") else f"{desc}"
        published = parse_any(a.get("sort_date") or a.get("an_dt"))
        event = {
            "symbol": symbol,
            "source_type": "filing",
            "source": "NSE",
            "title": title[:400],
            "summary": f"[{desc}] {detail}"[:2000],
            "url": a.get("attchmntFile"),
            "published_at": iso(published) if published else iso(),
            "content_hash": store.make_hash("filing", str(a.get("seq_id") or (symbol + desc + str(a.get("an_dt"))))),
        }
        routine = bool(ROUTINE_FILINGS.search(desc))
        if routine:
            event.update(store.rule_result(True, "neutral", "low", 0.85, "other",
                                           f"Routine compliance filing ({desc})."))
        if store.save(event):
            counts["routine" if routine else "new"] += 1
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# Insider / promoter trades (rules — direction and size are explicit in the data)
# ─────────────────────────────────────────────────────────────────────────────

_INSIDERS = re.compile(r"promoter|director|key managerial|kmp", re.I)


def _classify_insider(t: dict, value_cr: float, stake_change: float) -> tuple[str, str, str, str]:
    mode = (t.get("acqMode") or "").lower()
    kind = (t.get("tdpTransactionType") or "").lower()
    who = (t.get("personCategory") or "").lower()
    promoter = "promoter" in who
    if any(w in mode for w in ("esop", "gift", "inter-se", "inter se", "transmission", "scheme")):
        return "neutral", "low", "corporate_action", f"{t.get('acqMode')} — not an open-market trade."
    if "invocation" in mode or "invocation" in kind:
        impact = "high" if promoter else "medium"
        return "bearish", impact, "insider_promoter", "Lenders invoked pledged shares — a sign of promoter financial stress."
    if "pledge" in mode or "pledge" in kind:
        if "revoc" in mode or "revok" in mode or "release" in mode:
            return "bullish", "low", "insider_promoter", "Pledge released — reduces forced-selling risk."
        return "bearish", "medium" if promoter else "low", "insider_promoter", "New share pledge — raises risk of forced selling."
    buy = "buy" in kind or "purchase" in mode or "acquisition" in kind
    sell = "sell" in kind or "sale" in mode or "disposal" in kind
    if not (buy or sell):
        return "neutral", "low", "insider_promoter", "Insider disclosure without a clear buy or sell."
    big = value_cr >= 25 or abs(stake_change) >= 0.25
    mid = value_cr >= 2
    impact = "high" if (big and promoter) else "medium" if (big or (mid and promoter)) else "low"
    if buy:
        return "bullish", impact, "insider_promoter", (
            f"{'Promoter' if promoter else 'Insider'} bought shares in the open market (₹{value_cr:,.1f} Cr) — "
            "insiders buying is usually read as confidence in the business.")
    return "bearish", impact, "insider_promoter", (
        f"{'Promoter' if promoter else 'Insider'} sold shares (₹{value_cr:,.1f} Cr) — "
        "can signal reduced confidence or add supply.")


def _insider_move(t: dict, impact: str, stake_change: float) -> float:
    """Likely price reaction (%): only lenders selling a promoter's pledged shares, or a promoter
    buying / selling 1% or more of the company, is expected to move the stock 3% or more."""
    text = f"{t.get('acqMode') or ''} {t.get('tdpTransactionType') or ''}".lower()
    promoter = "promoter" in (t.get("personCategory") or "").lower()
    if promoter and "invocation" in text:
        return 5.0
    if promoter and impact == "high" and abs(stake_change) >= 1.0:
        return 3.0
    return store.IMPACT_MOVE.get(impact, 0.3)


def ingest_insider(symbol: str, days: int = 10) -> dict:
    counts = {"seen": 0, "new": 0}
    for t in nse.insider_trades(symbol, days=days):
        counts["seen"] += 1
        if not _INSIDERS.search(t.get("personCategory") or ""):
            continue
        value_cr = _cr(t.get("secVal"))
        try:
            stake_change = float(t.get("afterAcqSharesPer") or 0) - float(t.get("befAcqSharesPer") or 0)
        except ValueError:
            stake_change = 0.0
        sentiment, impact, category, why = _classify_insider(t, value_cr, stake_change)
        move = _insider_move(t, impact, stake_change)
        try:
            qty = int(float(t.get("secAcq") or 0))
        except ValueError:
            qty = 0
        action = (t.get("tdpTransactionType") or t.get("acqMode") or "traded").strip()
        title = (f"{t.get('personCategory')}: {t.get('acqName')} — {action} {qty:,} shares"
                 f" (₹{value_cr:,.1f} Cr, {t.get('acqMode')})")
        published = parse_any(t.get("date") or t.get("intimDt"))
        event = {
            "symbol": symbol, "source_type": "insider", "source": "NSE (SEBI PIT)",
            "title": title[:400],
            "summary": f"Holding {t.get('befAcqSharesPer')}% → {t.get('afterAcqSharesPer')}%. "
                       f"Period {t.get('acqfromDt')} to {t.get('acqtoDt')}.",
            "url": t.get("xbrl"),
            "published_at": iso(published) if published else iso(),
            "content_hash": store.make_hash("insider", str(t.get("did") or t.get("pid") or title)),
            **store.rule_result(True, sentiment, impact, 0.8 if move < 3 else 0.9, category, why,
                                expected_move=move),
        }
        if store.save(event):
            counts["new"] += 1
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# Bulk & block deals (whole market snapshot, filtered to the watchlist)
# ─────────────────────────────────────────────────────────────────────────────

def _save_deal(d: dict, label: str) -> bool:
    """d: symbol, clientName, buySell, qty, watp, date (NSE snapshot field names)."""
    sym = (d.get("symbol") or "").upper()
    try:
        qty, price = float(d.get("qty") or 0), float(d.get("watp") or 0)
    except (TypeError, ValueError):
        return False
    value_cr = qty * price / 1e7
    side = "bought" if (d.get("buySell") or "").upper() == "BUY" else "sold"
    title = f"{label} deal: {d.get('clientName')} {side} {int(qty):,} shares @ ₹{price:,.2f} (₹{value_cr:,.1f} Cr)"
    published = parse_any(d.get("date"))
    event = {
        "symbol": sym, "source_type": "deal", "source": "NSE",
        "title": title[:400], "summary": None, "url": None,
        "published_at": iso(published) if published else iso(),
        "content_hash": store.make_hash("deal", sym, d.get("date") or "", d.get("clientName") or "",
                                        d.get("buySell") or "", str(int(qty))),
    }
    if value_cr < 5:  # tiny deals: keep for the record, skip the LLM
        event.update(store.rule_result(True, "neutral", "low", 0.7, "institutional_deal",
                                       "Small bulk/block trade — unlikely to move the price."))
    return bool(store.save(event))


def ingest_deals(watch_symbols: list[str], backfill_from: date | None = None) -> dict:
    """Today's deals for the watchlist; with `backfill_from`, also days missed while the app was off."""
    counts = {"seen": 0, "new": 0}
    snap = nse.large_deals()
    wanted = set(watch_symbols)
    for key, label in (("BULK_DEALS_DATA", "Bulk"), ("BLOCK_DEALS_DATA", "Block")):
        for d in snap.get(key) or []:
            counts["seen"] += 1
            if (d.get("symbol") or "").upper() in wanted and _save_deal(d, label):
                counts["new"] += 1
    if backfill_from:
        today = ist_today()
        for sym in watch_symbols:
            for kind, label in (("bulk_deals", "Bulk"), ("block_deals", "Block")):
                for r in nse.historical_deals(kind, sym, backfill_from, today):
                    counts["seen"] += 1
                    d = {"symbol": r.get("BD_SYMBOL"), "clientName": r.get("BD_CLIENT_NAME"),
                         "buySell": r.get("BD_BUY_SELL"), "qty": r.get("BD_QTY_TRD"),
                         "watp": r.get("BD_TP_WATP"), "date": r.get("BD_DT_DATE")}
                    if (d["symbol"] or "").upper() == sym and _save_deal(d, label):
                        counts["new"] += 1
        counts["backfilled_from"] = backfill_from.isoformat()
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# FII / DII flows
# ─────────────────────────────────────────────────────────────────────────────

def ingest_fii_dii() -> int:
    rows = 0
    for r in nse.fii_dii():
        try:
            day = datetime.strptime((r.get("date") or "").strip(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
        cat = "FII" if "FII" in (r.get("category") or "").upper() else "DII"
        try:
            db.upsert("market_flows", {
                "date": day,
                "category": cat,
                "buy": float(r.get("buyValue") or 0), "sell": float(r.get("sellValue") or 0),
                "net": float(r.get("netValue") or 0),
            }, ["date", "category"])
            rows += 1
        except (TypeError, ValueError):
            continue
    return rows
