"""
scrapers/news_scraper.py
------------------------
Fetches Google News RSS for each stock in the watchlist.
No session warm-up needed — Google News RSS is public and unauthenticated.

Google News RSS URL format:
  https://news.google.com/rss/search?q={QUERY}&hl=en-IN&gl=IN&ceid=IN:en

We build a tight query like: "Reliance Industries stock NSE"
so we get financial news, not general mentions.
"""

import feedparser
import hashlib
import time
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime   # RSS dates are RFC 2822 format

from config import NEWS_LOOKBACK_HOURS
from database.db_manager import get_connection, insert_raw_event, get_watchlist

# How many articles to pull per stock per run (keeps noise low)
MAX_ARTICLES_PER_STOCK = 8


def _build_rss_url(company_name: str) -> str:
    """
    Build a Google News RSS URL for a company.
    We append 'stock NSE' to bias toward financial news.
    urlencode isn't needed — feedparser handles spaces in URLs fine.
    """
    query = f'"{company_name}" NSE India stock'
    query_encoded = query.replace(" ", "+")
    return (
        f"https://news.google.com/rss/search"
        f"?q={query_encoded}&hl=en-IN&gl=IN&ceid=IN%3Aen"
    )


def _parse_rss_date(date_str: str) -> datetime | None:
    """
    Parse RFC 2822 date strings from RSS (e.g. 'Tue, 24 Jun 2025 10:30:00 GMT').
    Returns a timezone-aware datetime in UTC, or None if unparseable.
    """
    try:
        return parsedate_to_datetime(date_str)
    except Exception:
        return None


def _is_recent(pub_date: datetime | None, lookback_hours: int) -> bool:
    """Return True if pub_date is within the lookback window."""
    if pub_date is None:
        return True   # if we can't parse the date, include it anyway (safe default)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    return pub_date >= cutoff


def fetch_news_for_stock(symbol: str, company_name: str) -> list[dict]:
    """
    Fetch Google News RSS for one stock. Returns a list of article dicts.
    Each dict has: symbol, title, description, url, published_at, source
    """
    url = _build_rss_url(company_name)

    try:
        # feedparser is tolerant — handles network errors by returning empty feed
        feed = feedparser.parse(url)
    except Exception as e:
        print(f"    [news] feedparser exception for {symbol}: {e}")
        return []

    articles = []
    for entry in feed.entries[:MAX_ARTICLES_PER_STOCK]:
        pub_date = _parse_rss_date(entry.get("published", ""))

        # Skip articles outside our lookback window
        if not _is_recent(pub_date, NEWS_LOOKBACK_HOURS):
            continue

        # Google News RSS puts the source in entry.source.title
        source = "Google News"
        if hasattr(entry, "source") and hasattr(entry.source, "title"):
            source = entry.source.title

        articles.append({
            "symbol":       symbol,
            "source":       source,
            "title":        entry.get("title", "").strip(),
            "description":  entry.get("summary", "").strip(),
            "url":          entry.get("link", "").strip(),
            "published_at": pub_date.isoformat() if pub_date else None,
            "event_type":   "news",           # distinguishes from NSE filings
        })

    return articles


def store_articles(articles: list[dict]) -> tuple[int, int]:
    """
    Insert articles into raw_events. Uses insert_raw_event's INSERT OR IGNORE
    dedup — if we've seen this title before, it's silently skipped.
    Returns (inserted_count, skipped_count).
    """
    inserted = 0
    skipped  = 0
    for article in articles:
        row_id = insert_raw_event(article)
        if row_id:
            inserted += 1
        else:
            skipped += 1
    return inserted, skipped


def scrape_all_watchlist_news() -> dict:
    """
    Main entry point. Loops through every stock in the watchlist,
    fetches Google News, stores new articles.
    Returns a summary dict for logging/scheduler use.
    """
    stocks = get_watchlist()
    total_inserted = 0
    total_skipped  = 0
    results = {}

    print(f"\n📰 Google News scrape — {len(stocks)} stocks")
    print(f"   Lookback window: {NEWS_LOOKBACK_HOURS} hours | Max per stock: {MAX_ARTICLES_PER_STOCK}")
    print("-" * 55)

    for stock in stocks:
        symbol       = stock["symbol"]
        company_name = stock["company_name"]

        articles = fetch_news_for_stock(symbol, company_name)
        inserted, skipped = store_articles(articles)

        total_inserted += inserted
        total_skipped  += skipped
        results[symbol] = {"fetched": len(articles), "inserted": inserted, "skipped": skipped}

        status = f"✅ {inserted} new" if inserted > 0 else "⏭  all seen"
        print(f"   {symbol:<18} fetched={len(articles):>2}  {status}")

        # Be polite to Google — short pause between stocks
        time.sleep(1.0)

    print("-" * 55)
    print(f"   Total new: {total_inserted}  |  Already seen: {total_skipped}\n")

    return {
        "total_inserted": total_inserted,
        "total_skipped":  total_skipped,
        "per_stock":      results,
    }


if __name__ == "__main__":
    # Quick smoke test — run this file directly to verify scraping works
    from database.db_manager import init_db
    init_db()
    summary = scrape_all_watchlist_news()
    print(f"Done. {summary['total_inserted']} articles stored.")