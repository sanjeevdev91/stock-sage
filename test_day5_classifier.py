"""
test_day5_classifier.py
------------------------
Tests the Groq classifier in isolation.

Prerequisites:
- GROQ_API_KEY set in .env
- raw_events table has some rows (run test_day4_news.py first)

What to look for:
- Every event gets a sentiment + impact_level
- JSON parsing succeeds (no ❌ errors)
- Reasoning is coherent — read a few manually
- Second run classifies 0 events (dedup via unique raw_event_id)
"""
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

from database.db_manager import init_db, get_connection
from classifier.groq_classifier import classify_pending_events

if __name__ == "__main__":
    init_db()

    # ── Classify ──────────────────────────────────────────────────
    print("=" * 60)
    print("RUN 1 — classifying all unclassified events")
    print("=" * 60)
    summary = classify_pending_events(batch_size=10)   # small batch for first test

    # ── Show results ──────────────────────────────────────────────
    print("\n📋 Classified events in DB:")
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT
                c.sentiment,
                c.impact_level,
                c.confidence_score,
                r.symbol,
                substr(r.title, 1, 50) AS short_title,
                substr(c.reasoning, 1, 80) AS short_reasoning
            FROM   classified_events c
            JOIN   raw_events r ON r.id = c.raw_event_id
            ORDER  BY c.classified_at DESC
            LIMIT  15
        """).fetchall()

    print(f"\n{'SYMBOL':<18} {'SENTIMENT':<10} {'IMPACT':<8} {'CONF':>5}  TITLE")
    print("-" * 100)
    for row in rows:
        conf = f"{row['confidence_score']:.2f}" if row['confidence_score'] else " N/A"
        print(f"{row['symbol']:<18} {row['sentiment']:<10} {row['impact_level']:<8} {conf}  {row['short_title']}")

    # ── Distribution check ────────────────────────────────────────
    print("\n📊 Sentiment distribution:")
    with get_connection() as conn:
        dist = conn.execute("""
            SELECT sentiment, impact_level, COUNT(*) as cnt
            FROM   classified_events
            GROUP  BY sentiment, impact_level
            ORDER  BY sentiment, impact_level
        """).fetchall()
    for row in dist:
        print(f"   {row['sentiment']:<10} {row['impact_level']:<8} → {row['cnt']} events")

    # ── High-impact events (these will trigger Telegram alerts) ───
    print("\n🔴 HIGH-impact events (will trigger alerts):")
    with get_connection() as conn:
        highs = conn.execute("""
            SELECT c.sentiment, r.symbol, r.title, c.reasoning
            FROM   classified_events c
            JOIN   raw_events r ON r.id = c.raw_event_id
            WHERE  c.impact_level = 'high'
            ORDER  BY c.classified_at DESC
        """).fetchall()

    if highs:
        for row in highs:
            print(f"\n   {row['symbol']} — {row['sentiment'].upper()}")
            print(f"   Title: {row['title'][:70]}")
            print(f"   Why:   {row['reasoning'][:100]}")
    else:
        print("   (none yet — try with more articles or a busier news day)")

    # ── Run 2 (should classify 0) ─────────────────────────────────
    print("\n" + "=" * 60)
    print("RUN 2 — should classify 0 (already done)")
    print("=" * 60)
    summary2 = classify_pending_events(batch_size=10)
    if summary2["classified"] == 0:
        print("✅ Classifier dedup working — no re-classification")

    print("\n✅ Day 5 classifier test complete.")