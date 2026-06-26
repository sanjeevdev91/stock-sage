"""
scheduler/pipeline.py
----------------------
The main pipeline runner. Wires together all stages:
  1. Price fetch + price movement alerts (>=3% day move)
  2. Google News scrape
  3. Groq LLM classification
  4. Telegram news alerts (high-impact events only)
"""

import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

import time
import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.events import EVENT_JOB_ERROR

from config import POLL_INTERVAL_MINUTES, PRICE_ALERT_THRESHOLD_PCT
from scrapers.news_scraper import scrape_all_watchlist_news
from scrapers.price_fetcher import fetch_all_watchlist_prices
from classifier.groq_classifier import classify_pending_events
from alerts.telegram_alerts import dispatch_pending_alerts, send_telegram_message
from alerts.price_alerts import check_and_send_price_alerts
from database.db_manager import init_db, insert_price_snapshot

logging.getLogger("apscheduler").setLevel(logging.WARNING)


# ─────────────────────────────────────────────
# Pipeline
# ─────────────────────────────────────────────

def run_pipeline_once() -> dict:
    run_start = datetime.now()
    print(f"\n{'='*60}")
    print(f"🚀 Pipeline run starting — {run_start.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}")

    summary = {}

    # ── Stage 1: Price fetch ─────────────────────────────────────
    print("\n📊 Stage 1 — Price fetch")
    try:
        snapshots = fetch_all_watchlist_prices()
        for snap in snapshots:
            insert_price_snapshot(snap)
        summary["prices"] = {"fetched": len(snapshots)}
        print(f"   ✅ {len(snapshots)} price snapshots stored")
    except Exception as e:
        print(f"   ❌ Price fetch failed: {e}")
        summary["prices"] = {"error": str(e)}

    # ── Stage 1b: Price movement alerts ──────────────────────────
    # Runs immediately after price fetch while data is fresh.
    # Fires Telegram alert if any stock moved >=3% today (once per day per stock).
    print("\n💰 Stage 1b — Price movement alerts")
    try:
        price_alert_summary = check_and_send_price_alerts(
            threshold_pct=PRICE_ALERT_THRESHOLD_PCT
        )
        summary["price_alerts"] = price_alert_summary
    except Exception as e:
        print(f"   ❌ Price alert check failed: {e}")
        summary["price_alerts"] = {"error": str(e)}

    # ── Stage 2: News scrape ─────────────────────────────────────
    print("\n📰 Stage 2 — Google News scrape")
    try:
        news_summary = scrape_all_watchlist_news()
        summary["news"] = news_summary
    except Exception as e:
        print(f"   ❌ News scrape failed: {e}")
        summary["news"] = {"error": str(e)}

    # ── Stage 3: LLM classification ──────────────────────────────
    print("\n🤖 Stage 3 — LLM classification")
    try:
        classify_summary = classify_pending_events(batch_size=20)
        summary["classify"] = classify_summary
    except Exception as e:
        print(f"   ❌ Classification failed: {e}")
        summary["classify"] = {"error": str(e)}

    # ── Stage 4: Telegram news alerts ────────────────────────────
    print("\n📲 Stage 4 — Telegram news alerts")
    try:
        alert_summary = dispatch_pending_alerts()
        summary["alerts"] = alert_summary
    except Exception as e:
        print(f"   ❌ Alert dispatch failed: {e}")
        summary["alerts"] = {"error": str(e)}

    # ── Summary ───────────────────────────────────────────────────
    elapsed = (datetime.now() - run_start).total_seconds()
    print(f"\n{'='*60}")
    print(f"✅ Pipeline complete in {elapsed:.1f}s")
    print(f"   Prices fetched    : {summary.get('prices', {}).get('fetched', '?')}")
    print(f"   Price alerts sent : {summary.get('price_alerts', {}).get('sent', '?')}")
    print(f"   News inserted     : {summary.get('news', {}).get('total_inserted', '?')}")
    print(f"   Events classified : {summary.get('classify', {}).get('classified', '?')}")
    print(f"   News alerts sent  : {summary.get('alerts', {}).get('sent', '?')}")
    print(f"   Next run in {POLL_INTERVAL_MINUTES} minutes")
    print(f"{'='*60}\n")

    return summary


# ─────────────────────────────────────────────
# Scheduler
# ─────────────────────────────────────────────

def _on_job_error(event):
    print(f"❌ Scheduled job crashed: {event.exception}")


def run_forever():
    init_db()

    # Startup ping
    send_telegram_message(
        "🟢 <b>Stock Sage is online</b>\n"
        f"Monitoring 8 stocks every {POLL_INTERVAL_MINUTES} minutes.\n"
        f"📰 News alerts: high-impact events only\n"
        f"💰 Price alerts: moves ≥{PRICE_ALERT_THRESHOLD_PCT}% in a day (once per stock per day)"
    )

    run_pipeline_once()

    scheduler = BackgroundScheduler()
    scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
    scheduler.add_job(
        run_pipeline_once,
        trigger="interval",
        minutes=POLL_INTERVAL_MINUTES,
        id="main_pipeline",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    print(f"⏰ Scheduler started. Pipeline runs every {POLL_INTERVAL_MINUTES} minutes.")
    print("   Press Ctrl+C to stop.\n")

    try:
        while True:
            time.sleep(30)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        send_telegram_message("🔴 <b>Stock Sage stopped.</b>")
        print("\n🛑 Scheduler stopped.")


if __name__ == "__main__":
    run_forever()