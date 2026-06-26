"""
test_day6_telegram.py
----------------------
Tests Telegram bot connectivity + alert dispatch.

Step 1: Connectivity test — sends a simple "bot is alive" message.
Step 2: Alert dispatch — sends any pending high-impact alerts.

Prerequisites:
- TELEGRAM_BOT_TOKEN set in .env
- TELEGRAM_CHAT_ID set in .env
  (get this by messaging @userinfobot on Telegram — it replies with your chat_id)

How to get a Bot Token:
  1. Message @BotFather on Telegram
  2. /newbot → choose name → choose username
  3. Copy the token it gives you → paste into .env
"""
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

from database.db_manager import init_db, get_connection
from alerts.telegram_alerts import send_test_message, dispatch_pending_alerts

if __name__ == "__main__":
    init_db()

    # ── Step 1: Connectivity test ─────────────────────────────────
    print("=" * 60)
    print("STEP 1 — Telegram connectivity test")
    print("=" * 60)
    ok = send_test_message()

    if not ok:
        print("\n⚠️  Fix your Telegram credentials before continuing.")
        print("   Check: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
        exit(1)

    # ── Step 2: Dispatch real alerts ──────────────────────────────
    print("\n" + "=" * 60)
    print("STEP 2 — dispatching pending high-impact alerts")
    print("=" * 60)
    summary = dispatch_pending_alerts()

    if summary["sent"] == 0:
        print("\nℹ️  No high-impact events to alert right now.")
        print("   This is normal — high-impact events are intentionally rare.")
        print("   You can test with a manual insert (see below):")
        print("""
  # Inject a fake high-impact event to test the full alert flow:
  with get_connection() as conn:
      conn.execute(\"\"\"
          INSERT OR IGNORE INTO raw_events
              (symbol, source, title, description, url, event_type, content_hash)
          VALUES
              ('RELIANCE.NS', 'Test', 'Reliance Q4 profit up 40% YoY beats all estimates',
               'Strong beat on all metrics', 'https://example.com', 'news',
               'test_hash_reliance_q4_beat_001')
      \"\"\")
      conn.commit()
        """)
    else:
        print(f"\n✅ {summary['sent']} alert(s) sent to Telegram.")

    # ── Show alerts_sent log ──────────────────────────────────────
    print("\n📋 alerts_sent table:")
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT a.sent_at, a.telegram_message_id, r.symbol, r.title
            FROM   alerts_sent a
            JOIN   classified_events c ON c.id = a.classified_event_id
            JOIN   raw_events r ON r.id = c.raw_event_id
            ORDER  BY a.sent_at DESC
            LIMIT  10
        """).fetchall()

    if rows:
        for row in rows:
            print(f"   [{row['sent_at'][:16]}] msg_id={row['telegram_message_id']} "
                  f"{row['symbol']} — {row['title'][:50]}")
    else:
        print("   (empty — no alerts sent yet)")

    print("\n✅ Day 6 Telegram test complete.")