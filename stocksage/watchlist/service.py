"""Watchlist: add / remove / list / configure the stocks being monitored."""

from __future__ import annotations

import logging

from stocksage import background, db
from stocksage.market import prices
from stocksage.timeutil import ago, iso
from stocksage.watchlist import stocks

log = logging.getLogger(__name__)

DEFAULT_WATCHLIST = ["BEL", "HAL", "ICICIBANK", "ITC", "JSWENERGY", "LT", "M&M", "NTPC"]


def symbols() -> list[str]:
    return [r["symbol"] for r in db.query("SELECT symbol FROM watchlist ORDER BY symbol")]


def entries() -> list[dict]:
    """Watchlist joined with metadata, latest quote and 24h event stats."""
    rows = db.query(
        """SELECT w.symbol, w.alerts_enabled, w.price_alert_pct, w.notes, w.added_at,
                  s.name, s.yahoo, s.sector, s.industry, s.market_cap_cr, s.aliases, s.news_query,
                  s.profile_source,
                  q.price, q.prev_close, q.change_pct, q.day_high, q.day_low, q.volume, q.avg_volume,
                  q.year_high, q.year_low, q.updated_at AS quote_at,
                  (SELECT COUNT(*) FROM events e WHERE e.symbol = w.symbol AND e.status = 'done'
                       AND e.relevant = 1 AND e.duplicate_of IS NULL AND e.published_at >= ?) AS events_24h,
                  (SELECT COUNT(*) FROM events e WHERE e.symbol = w.symbol AND e.status = 'done'
                       AND e.relevant = 1 AND e.duplicate_of IS NULL AND e.impact IN ('high','medium')
                       AND e.published_at >= ?) AS important_24h,
                  (SELECT e.sentiment FROM events e WHERE e.symbol = w.symbol AND e.status = 'done'
                       AND e.relevant = 1 AND e.impact IN ('high','medium')
                       ORDER BY e.published_at DESC LIMIT 1) AS last_sentiment
           FROM watchlist w
           JOIN stocks s ON s.symbol = w.symbol
           LEFT JOIN quotes q ON q.symbol = w.symbol
           ORDER BY w.symbol""",
        (ago(hours=24), ago(hours=24)),
    )
    for r in rows:
        r["aliases"] = db.loads(r["aliases"], [])
        prices.for_display(r, "quote_at")  # no "today" change on holidays / before the open
    return rows


def add(symbol: str) -> dict:
    stock = stocks.ensure(symbol)
    sym = stock["symbol"]
    created = db.insert_or_ignore("watchlist", {"symbol": sym, "alerts_enabled": 1, "added_at": iso()})
    if created:
        prices.update_quotes([sym])
        background.submit(_after_add, sym)
    return {"symbol": sym, "name": stock["name"], "added": bool(created)}


def _after_add(symbol: str) -> None:
    stocks.enrich(symbol)
    # Pull recent news/filings right away so the stock page isn't empty.
    from stocksage.events import pipeline
    pipeline.ingest_for([symbol])
    pipeline.classify_pending()


def remove(symbol: str) -> bool:
    return db.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol.upper(),)) > 0


def update(symbol: str, changes: dict) -> dict:
    symbol = symbol.upper()
    if not db.one("SELECT 1 FROM watchlist WHERE symbol = ?", (symbol,)):
        raise KeyError(symbol)
    if "alerts_enabled" in changes:
        db.execute("UPDATE watchlist SET alerts_enabled = ? WHERE symbol = ?",
                   (1 if changes["alerts_enabled"] else 0, symbol))
    if "price_alert_pct" in changes:
        v = changes["price_alert_pct"]
        v = None if v in (None, "") else float(v)
        if v is not None and not 0.5 <= v <= 20:
            raise ValueError("price_alert_pct must be between 0.5 and 20")
        db.execute("UPDATE watchlist SET price_alert_pct = ? WHERE symbol = ?", (v, symbol))
    if "notes" in changes:
        db.execute("UPDATE watchlist SET notes = ? WHERE symbol = ?", ((changes["notes"] or "")[:1000], symbol))
    if "aliases" in changes or "news_query" in changes:
        stocks.update_matching(symbol, changes.get("aliases"), changes.get("news_query"))
    if changes.get("regenerate_profile"):
        db.execute("UPDATE stocks SET profile_source = 'basic' WHERE symbol = ?", (symbol,))
        background.submit(stocks.enrich, symbol)
    return next((e for e in entries() if e["symbol"] == symbol), {})


def seed_defaults_once() -> None:
    """First run only: start with the original 8-stock watchlist."""
    if db.one("SELECT 1 FROM settings WHERE key = '_internal.seeded'"):
        return
    for sym in DEFAULT_WATCHLIST:
        try:
            stocks.ensure(sym)
            db.insert_or_ignore("watchlist", {"symbol": sym, "alerts_enabled": 1, "added_at": iso()})
        except Exception as e:
            log.warning("Seeding %s failed: %s", sym, e)
    db.upsert("settings", {"key": "_internal.seeded", "value": "true"}, "key")
    background.submit(_enrich_all)


def _enrich_all() -> None:
    for sym in symbols():
        stocks.enrich(sym, with_profile=True)
