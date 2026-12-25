"""Function 1 pipeline steps. Each is safe to call any time (idempotent)."""

from __future__ import annotations

import logging
import time

from stocksage import settings
from stocksage.events import classifier
from stocksage.events.sources import bse_feeds, google_news, nse_feeds
from stocksage.market import symbols as symbol_master
from stocksage.watchlist import service as watchlist, stocks

log = logging.getLogger(__name__)


def _add(total: dict, part: dict) -> None:
    for k, v in part.items():
        if isinstance(v, (int, float)):
            total[k] = total.get(k, 0) + v


def ingest_news(symbols: list[str] | None = None, window: str = "1d") -> dict:
    if not settings.get("sources.news"):
        return {"disabled": True}
    total: dict = {}
    for sym in symbols if symbols is not None else watchlist.symbols():
        stock = stocks.get(sym)
        if stock:
            _add(total, google_news.ingest(stock, window))
            time.sleep(2.5)  # polite pacing: Google rate-limits quick bursts
    return total


def ingest_filings(symbols: list[str] | None = None, days: int = 2) -> dict:
    if not settings.get("sources.filings"):
        return {"disabled": True}
    total: dict = {}
    for sym in symbols if symbols is not None else watchlist.symbols():
        if symbol_master.exchange(sym) == "BSE":  # listed only on BSE: its filings are on BSE
            code = symbol_master.bse_code(sym)
            if code:
                _add(total, bse_feeds.ingest_filings(sym, code, days=days))
        else:
            _add(total, nse_feeds.ingest_filings(sym, days=days))
    return total


def ingest_insider(symbols: list[str] | None = None) -> dict:
    if not settings.get("sources.insider"):
        return {"disabled": True}
    total: dict = {}
    for sym in symbols if symbols is not None else watchlist.symbols():
        if symbol_master.exchange(sym) == "NSE":  # BSE-only: insider disclosures come in as BSE filings
            _add(total, nse_feeds.ingest_insider(sym))
    return total


def ingest_deals(backfill_from=None) -> dict:
    if not settings.get("sources.deals"):
        return {"disabled": True}
    nse_listed = [s for s in watchlist.symbols() if symbol_master.exchange(s) == "NSE"]
    return nse_feeds.ingest_deals(nse_listed, backfill_from=backfill_from)


def ingest_for(symbols: list[str]) -> dict:
    """Back-fill a newly added stock: last 2 days of news, 3 days of filings."""
    return {"news": ingest_news(symbols, window="2d"), "filings": ingest_filings(symbols, days=3),
            "insider": ingest_insider(symbols)}


def classify_pending() -> dict:
    return classifier.classify_pending()
