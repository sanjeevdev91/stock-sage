"""Function 1 — watchlist, stock pages, the event feed and alert history."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from stocksage import db, scheduler, settings
from stocksage.alerts import dispatcher
from stocksage.market import prices, symbols
from stocksage.timeutil import ago
from stocksage.watchlist import service as watchlist, stocks

router = APIRouter(tags=["monitor"])

EVENT_COLS = """e.id, e.symbol, e.source_type, e.source, e.title, e.summary, e.url, e.published_at, e.fetched_at,
                e.status, e.relevant, e.sentiment, e.impact, e.expected_move, e.confidence, e.category, e.reasoning,
                e.classified_by, e.duplicate_of,
                (SELECT COUNT(*) FROM events d WHERE d.duplicate_of = e.id) AS also_reported,
                (SELECT a.status FROM alerts a WHERE a.dedup_key = 'event:' || e.id) AS alert_status,
                (SELECT CASE WHEN a.status IN ('skipped', 'reported') THEN a.message END FROM alerts a
                  WHERE a.dedup_key = 'event:' || e.id) AS alert_note,
                (SELECT a.created_at FROM alerts a WHERE a.dedup_key = 'event:' || e.id) AS alert_at"""


def alert_rules() -> dict:
    """The bar an event must clear to reach the phone (Settings → Event alerts)."""
    return {"min_move": settings.get("alerts.min_move_pct"), "min_confidence": settings.get("alerts.min_confidence"),
            "direction": settings.get("alerts.direction"), "enabled": settings.get("alerts.events_enabled")}


# ── Overview ──────────────────────────────────────────────────────────────

@router.get("/overview")
def overview():
    since24 = ago(hours=24)
    important = db.query(
        f"""SELECT {EVENT_COLS}, s.name FROM events e JOIN stocks s ON s.symbol = e.symbol
            WHERE e.status = 'done' AND e.relevant = 1 AND e.duplicate_of IS NULL
              AND e.impact IN ('high','medium') AND e.published_at >= ?
            ORDER BY e.published_at DESC LIMIT 12""", (ago(hours=72),))
    alerts = db.query("SELECT id, kind, symbol, title, status, created_at FROM alerts "
                      "ORDER BY id DESC LIMIT 8")
    jobs = scheduler.status()
    failing = [j["label"] for j in jobs if j["last"] and j["last"]["status"] == "error"]
    return {
        "watchlist": watchlist.entries(),
        "important_events": important,
        "alert_rules": alert_rules(),
        "recent_alerts": alerts,
        "stats": {
            "events_24h": db.scalar("SELECT COUNT(*) FROM events WHERE status='done' AND relevant=1 "
                                    "AND duplicate_of IS NULL AND published_at >= ?", (since24,)),
            "important_24h": db.scalar("SELECT COUNT(*) FROM events WHERE status='done' AND relevant=1 "
                                       "AND duplicate_of IS NULL AND impact IN ('high','medium') "
                                       "AND published_at >= ?", (since24,)),
            "alerts_24h": db.scalar("SELECT COUNT(*) FROM alerts WHERE created_at >= ? AND kind != 'digest'",
                                    (since24,)),
            "pending": db.scalar("SELECT COUNT(*) FROM events WHERE status = 'pending'"),
            "holdings": db.scalar("SELECT COUNT(*) FROM holdings"),
        },
        "system": {"scheduler_running": scheduler.is_running(), "failing_jobs": failing,
                   "last_news_run": next((j["last"] for j in jobs if j["job"] == "news"), None)},
    }


# ── Watchlist ─────────────────────────────────────────────────────────────

class AddStock(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)


class UpdateStock(BaseModel):
    alerts_enabled: bool | None = None
    price_alert_pct: float | None = None  # null clears the per-stock override
    notes: str | None = None
    aliases: list[str] | None = None
    news_query: str | None = None
    regenerate_profile: bool = False


@router.get("/watchlist")
def get_watchlist():
    return watchlist.entries()


@router.post("/watchlist", status_code=201)
def add_stock(body: AddStock):
    try:
        return watchlist.add(body.symbol)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/watchlist/{symbol}")
def remove_stock(symbol: str):
    if not watchlist.remove(symbol):
        raise HTTPException(404, f"{symbol} is not on the watchlist")
    return {"removed": symbol.upper()}


@router.patch("/watchlist/{symbol}")
def update_stock(symbol: str, body: UpdateStock):
    changes = body.model_dump(exclude_unset=True)
    if "aliases" in changes:
        changes["aliases"] = [a.strip() for a in changes["aliases"] if a and a.strip()][:20]
        if not changes["aliases"]:
            raise HTTPException(400, "Keep at least one name to match news against.")
    if "news_query" in changes and not (changes["news_query"] or "").strip():
        raise HTTPException(400, "The news search query can't be empty.")
    try:
        return watchlist.update(symbol, changes)
    except KeyError as e:
        raise HTTPException(404, f"{symbol} is not on the watchlist") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ── Stock pages ───────────────────────────────────────────────────────────

def _stock_or_404(symbol: str) -> dict:
    stock = stocks.get(symbol.upper())
    if stock:
        return stock
    try:
        return stocks.ensure(symbol)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/stocks/{symbol}")
def stock_detail(symbol: str):
    stock = _stock_or_404(symbol)
    sym = stock["symbol"]
    entry = next((e for e in watchlist.entries() if e["symbol"] == sym), None)
    quote = prices.for_display(prices.stored_quotes([sym]).get(sym) or prices.fetch_quotes([sym]).get(sym))
    info = prices.company_info(sym)
    events = db.query(
        f"""SELECT {EVENT_COLS} FROM events e
            WHERE e.symbol = ? AND e.status = 'done' AND e.relevant = 1 AND e.duplicate_of IS NULL
            ORDER BY e.published_at DESC LIMIT 100""", (sym,))
    alerts = db.query("SELECT id, kind, title, status, created_at FROM alerts WHERE symbol = ? "
                      "ORDER BY id DESC LIMIT 15", (sym,))
    analysis = db.one("SELECT id, title, status, created_at FROM analyses WHERE symbol = ? AND status = 'done' "
                      "ORDER BY id DESC LIMIT 1", (sym,))
    return {"stock": stock, "watching": entry is not None, "watch": entry, "quote": quote, "alert_rules": alert_rules(),
            "info": {k: info.get(k) for k in ("summary", "market_cap", "pe", "forward_pe", "pb", "ev_ebitda",
                                              "dividend_yield", "beta", "website", "sector", "industry")},
            "exchange": symbols.exchange(sym), "bse_code": symbols.bse_code(sym),
            "events": events, "events_kept": settings.get("storage.keep_entries"),
            "alerts": alerts, "latest_analysis": analysis}


@router.get("/stocks/{symbol}/chart")
def stock_chart(symbol: str, range: str = Query("1d", pattern="^(1d|5d|1mo|6mo|1y|5y)$")):  # noqa: A002
    return prices.chart(symbol.upper(), range)


# ── Events & alerts ───────────────────────────────────────────────────────

@router.get("/events")
def events(symbol: str | None = None,
           view: str = Query("relevant", pattern="^(alertable|important|relevant|all|filtered)$"),
           sentiment: str | None = Query(None, pattern="^(bullish|bearish|neutral)$"),
           source: str | None = Query(None, pattern="^(news|filing|insider|deal)$"),
           days: int = Query(7, ge=1, le=90),
           q: str | None = None,
           duplicates: bool = False,
           limit: int = Query(50, ge=1, le=200),
           offset: int = Query(0, ge=0)):
    where, params = ["e.published_at >= ?"], [ago(days=days)]
    rules = alert_rules()
    if view == "alertable":  # cleared the alert bar: sent, in a morning report, waiting for one, or held back
        where.append("e.status = 'done' AND e.relevant = 1 AND COALESCE(e.expected_move, 0) >= ? AND e.confidence >= ? "
                     + ("AND e.sentiment = 'bearish'" if rules["direction"] == "down" else "AND e.sentiment IN ('bullish', 'bearish')"))
        params += [rules["min_move"], rules["min_confidence"]]
    elif view == "important":
        where.append("e.status = 'done' AND e.relevant = 1 AND e.impact IN ('high','medium')")
    elif view == "relevant":
        where.append("e.status = 'done' AND e.relevant = 1")
    elif view == "all":
        where.append("e.status = 'done'")
    if view != "filtered" and not duplicates:
        where.append("e.duplicate_of IS NULL")
    if view == "filtered":
        where.append("(e.status IN ('filtered','failed','pending') OR e.relevant = 0)")
    if symbol:
        where.append("e.symbol = ?")
        params.append(symbol.upper())
    if sentiment:
        where.append("e.sentiment = ?")
        params.append(sentiment)
    if source:
        where.append("e.source_type = ?")
        params.append(source)
    if q and q.strip():
        where.append("(e.title LIKE ? OR e.summary LIKE ?)")
        params += [f"%{q.strip()}%"] * 2
    cond = " AND ".join(where)
    total = db.scalar(f"SELECT COUNT(*) FROM events e WHERE {cond}", params)
    items = db.query(f"""SELECT {EVENT_COLS}, s.name FROM events e LEFT JOIN stocks s ON s.symbol = e.symbol
                         WHERE {cond} ORDER BY e.published_at DESC LIMIT ? OFFSET ?""",
                     [*params, limit, offset])
    return {"items": items, "total": total, "limit": limit, "offset": offset, "alert_rules": rules,
            "alert_hours": dispatcher.in_alert_hours()}


@router.get("/events/{event_id}")
def event_detail(event_id: int):
    row = db.one(f"SELECT {EVENT_COLS} FROM events e WHERE e.id = ?", (event_id,))
    if not row:
        raise HTTPException(404, "Event not found")
    row["duplicates"] = db.query("SELECT id, source, title, url, published_at FROM events WHERE duplicate_of = ? "
                                 "ORDER BY published_at", (event_id,))
    return row


@router.get("/alerts")
def alerts(kind: str | None = Query(None, pattern="^(event|price|digest|system|ipo|movers)$"),
           symbol: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    where, params = ["1=1"], []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if symbol:
        where.append("symbol = ?")
        params.append(symbol.upper())
    cond = " AND ".join(where)
    return {"items": db.query(f"SELECT * FROM alerts WHERE {cond} ORDER BY id DESC LIMIT ? OFFSET ?",
                              [*params, limit, offset]),
            "total": db.scalar(f"SELECT COUNT(*) FROM alerts WHERE {cond}", params)}
