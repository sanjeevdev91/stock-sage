"""
alerts/telegram_alerts.py
--------------------------
Sends Telegram messages for high-impact classified events.

Uses the Bot API's sendMessage endpoint directly via requests —
no need to import python-telegram-bot for this simple use case.
(python-telegram-bot is async-first; using it for a simple send
adds unnecessary complexity at this stage.)

Bot API endpoint:
  POST https://api.telegram.org/bot{TOKEN}/sendMessage
  Body: { chat_id, text, parse_mode }

parse_mode='HTML' lets us use <b>bold</b>, <i>italic</i>, and hyperlinks
in the Telegram message without Markdown escaping headaches.
"""

import requests
from database.db_manager import (
    get_unalerted_high_impact_events,
    insert_alert_sent,
)
from config import TELEGRAM_TOKEN, TELEGRAM_CHAT_ID

TELEGRAM_API_BASE = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"


# ─────────────────────────────────────────────
# Message formatting
# ─────────────────────────────────────────────

SENTIMENT_EMOJI = {
    "bullish": "📈",
    "bearish": "📉",
    "neutral": "➡️",
}

IMPACT_LABEL = {
    "high":   "🔴 HIGH",
    "medium": "🟡 MEDIUM",
    "low":    "🟢 LOW",
}


def format_alert_message(event: dict) -> str:
    """
    Build the Telegram message HTML for one event.
    Telegram HTML supports: <b>, <i>, <a href="...">, <code>, <pre>
    """
    sentiment = event.get("sentiment", "neutral")
    impact    = event.get("impact_level", "low")
    symbol    = event.get("symbol", "").replace(".NS", "")   # cleaner display
    title     = event.get("title", "")
    reasoning = event.get("reasoning", "")
    url       = event.get("url", "")
    source    = event.get("source", "")
    conf      = event.get("confidence_score", 0)
    pub_at    = (event.get("published_at") or "")[:16]       # trim to YYYY-MM-DDTHH:MM

    emoji = SENTIMENT_EMOJI.get(sentiment, "➡️")
    impact_str = IMPACT_LABEL.get(impact, impact.upper())

    # Build message line by line
    lines = [
        f"{emoji} <b>Stock Sage Alert</b>",
        f"",
        f"<b>Stock:</b> {symbol}",
        f"<b>Sentiment:</b> {sentiment.capitalize()}  |  <b>Impact:</b> {impact_str}",
        f"<b>Confidence:</b> {conf:.0%}",
        f"",
        f"<b>Event:</b> {title}",
        f"",
        f"<b>Why it matters:</b>",
        f"{reasoning}",
    ]

    if url:
        lines += ["", f'<a href="{url}">Read full article →</a>']

    if source:
        lines += [f"<i>Source: {source}</i>"]

    if pub_at:
        lines += [f"<i>Published: {pub_at}</i>"]

    return "\n".join(lines)


# ─────────────────────────────────────────────
# Sending
# ─────────────────────────────────────────────

def send_telegram_message(text: str) -> int | None:
    """
    POST a message to the Telegram Bot API.
    Returns the Telegram message_id on success, None on failure.
    message_id is stored in alerts_sent so we can reference it later.
    """
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("    [alerts] TELEGRAM_TOKEN or TELEGRAM_CHAT_ID not set — skipping send")
        return None

    url     = f"{TELEGRAM_API_BASE}/sendMessage"
    payload = {
        "chat_id":    TELEGRAM_CHAT_ID,
        "text":       text,
        "parse_mode": "HTML",
        # Disable link preview to keep alerts compact
        "link_preview_options": {"is_disabled": True},
    }

    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("ok"):
            return data["result"]["message_id"]
        else:
            print(f"    [alerts] Telegram API error: {data}")
            return None
    except requests.RequestException as e:
        print(f"    [alerts] HTTP error sending Telegram message: {e}")
        return None


# ─────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────

def dispatch_pending_alerts() -> dict:
    """
    Fetch high-impact events that haven't been alerted yet, send each one.
    Called by the scheduler after classify_pending_events().

    Returns summary dict.
    """
    events = get_unalerted_high_impact_events(limit=20)

    if not events:
        print("    [alerts] No new high-impact events to alert")
        return {"sent": 0, "failed": 0}

    sent   = 0
    failed = 0

    print(f"\n📲 Dispatching {len(events)} Telegram alerts")
    print("-" * 55)

    for event in events:
        alert_text = format_alert_message(event)
        msg_id     = send_telegram_message(alert_text)

        if msg_id is not None:
            insert_alert_sent({
                "classified_event_id":  event["classified_id"],
                "telegram_message_id":  msg_id,
                "alert_text":           alert_text,
            })
            print(f"   ✅ Sent alert for {event['symbol']} — msg_id={msg_id}")
            sent += 1
        else:
            print(f"   ❌ Failed to send alert for {event['symbol']}")
            failed += 1

    print("-" * 55)
    print(f"   Sent: {sent}  |  Failed: {failed}\n")

    return {"sent": sent, "failed": failed}


def send_test_message() -> bool:
    """
    Send a simple connectivity test message to your Telegram chat.
    Run this once after setting TELEGRAM_TOKEN and TELEGRAM_CHAT_ID
    to confirm the bot is working.
    """
    text = (
        "✅ <b>Stock Sage bot connected!</b>\n\n"
        "This is a test message. If you see this, your Telegram alerts are working."
    )
    msg_id = send_telegram_message(text)
    if msg_id:
        print(f"✅ Test message sent — Telegram message_id={msg_id}")
        return True
    else:
        print("❌ Test message failed — check your TELEGRAM_TOKEN and TELEGRAM_CHAT_ID")
        return False


if __name__ == "__main__":
    # Run this file directly to test your Telegram bot connection
    send_test_message()