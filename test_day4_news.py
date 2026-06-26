"""
test_day4_news.py
-----------------
Tests the Google News scraper in isolation.
Run this before anything else on Day 4.

Expected output:
- 9 stocks queried
- Several articles per stock (depending on news volume that day)
- Second run shows 0 new inserts (dedup working)
"""
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

from database.db_manager import init_db, get_connection
from scrapers.news_scraper import scrape_all_watchlist_news

if __name__ == "__main__":
    init_db()

    # ── Run 1 ─────────────────────────────────────────────────────
    print("=" * 60)
    print("RUN 1 — expecting new articles to be inserted")
    print("=" * 60)
    summary = scrape_all_watchlist_news()

    # ── Show what's in DB ─────────────────────────────────────────
    print("\n📋 Raw events in DB:")
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT symbol, source, event_type,
                   substr(title, 1, 60) AS short_title,
                   published_at
            FROM   raw_events
            ORDER  BY scraped_at DESC
            LIMIT  20
        """).fetchall()

    print(f"{'SYMBOL':<18} {'SOURCE':<15} {'TITLE':<62} PUBLISHED")
    print("-" * 110)
    for row in rows:
        print(f"{row['symbol']:<18} {row['source']:<15} {row['short_title']:<62} {row['published_at'] or 'N/A'}")

    print(f"\nTotal raw_events rows: ", end="")
    with get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0]
    print(count)

    # ── Run 2 (dedup check) ───────────────────────────────────────
    print("\n" + "=" * 60)
    print("RUN 2 — all inserts should be 0 (dedup working)")
    print("=" * 60)
    summary2 = scrape_all_watchlist_news()

    if summary2["total_inserted"] == 0:
        print("✅ Dedup working correctly — no duplicates inserted")
    else:
        print(f"⚠️  {summary2['total_inserted']} unexpected inserts on second run — check content_hash logic")

    print("\n✅ Day 4 news scraper test complete.")