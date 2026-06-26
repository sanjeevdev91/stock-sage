"""
alerts/price_alerts.py
-----------------------
Fires a Telegram alert when any watchlist stock moves >=3% in a single day.

Design decisions:
- Threshold is configurable in config.py (PRICE_ALERT_THRESHOLD_PCT)
- One alert per stock per calendar day — enforced by the price_alerts_sent table
- Uses the price_snapshots table already being populated by price_fetcher.py
  so no extra API calls needed
- Direction matters: +3% and -3% both alert, with different emoji/language
- Checks run every pipeline cycle (every 30 min) but the once-per-day
  dedup means you'll never get spammed even if the stock stays above 3%
"""

from datetime import date
from alerts.telegram_alerts import send_telegram_message
from database.db_manager import get_connection, get_watchlist


# ─────────────────────────────────────────────
# Ensure the dedup table exists
# ─────────────────────────────────────────────

CREATE_PRICE_ALERTS_TABLE = """
CREATE TABLE IF NOT EXISTS price_alerts_sent (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT    NOT NULL,
    alert_date  TEXT    NOT NULL,          -- YYYY-MM-DD — one alert per stock per day
    direction   TEXT    NOT NULL,          -- 'up' or 'down'
    change_pct  REAL    NOT NULL,
    price       REAL    NOT NULL,
    sent_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (symbol, alert_date)            -- hard constraint: one row per stock per day
);
"""

def _ensure_table():
    with get_connection() as conn:
        conn.execute(CREATE_PRICE_ALERTS_TABLE)
        conn.commit()


# ─────────────────────────────────────────────
# Check if already alerted today
# ─────────────────────────────────────────────

def _already_alerted_today(symbol: str) -> bool:
    today = date.today().isoformat()   # e.g. "2026-06-25"
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM price_alerts_sent WHERE symbol = ? AND alert_date = ?",
            (symbol, today)
        ).fetchone()
    return row is not None


def _log_alert(symbol: str, direction: str, change_pct: float, price: float):
    today = date.today().isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO price_alerts_sent
               (symbol, alert_date, direction, change_pct, price)
               VALUES (?, ?, ?, ?, ?)""",
            (symbol, today, direction, change_pct, price)
        )
        conn.commit()


# ─────────────────────────────────────────────
# Message formatting
# ─────────────────────────────────────────────

def _format_price_alert(symbol: str, company_name: str, price: float,
                         change_pct: float, direction: str) -> str:
    """Build the Telegram HTML message for a price movement alert."""

    if direction == "up":
        header  = "🚀 <b>Price Surge Alert</b>"
        arrow   = "▲"
        verdict = "Stock is up significantly today. Check for catalysts."
    else:
        header  = "🔻 <b>Price Drop Alert</b>"
        arrow   = "▼"
        verdict = "Stock is down significantly today. Check for news."

    clean_symbol = symbol.replace(".NS", "")
    change_str   = f"{arrow} {abs(change_pct):.2f}%"

    return (
        f"{header}\n"
        f"\n"
        f"<b>Stock:</b> {clean_symbol} ({company_name})\n"
        f"<b>Current Price:</b> ₹{price:,.2f}\n"
        f"<b>Day Change:</b> {change_str}\n"
        f"\n"
        f"<i>{verdict}</i>"
    )


# ─────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────

def check_and_send_price_alerts(threshold_pct: float = 3.0) -> dict:
    """
    Called by the pipeline after every price fetch.
    Reads the latest price snapshot for each watchlist stock,
    checks if day_change_pct >= threshold, sends alert if so.

    One alert per stock per calendar day — guaranteed by UNIQUE constraint
    on (symbol, alert_date) in price_alerts_sent.

    Returns summary dict: {"sent": int, "checked": int}
    """
    _ensure_table()

    stocks  = {s["symbol"]: s["company_name"] for s in get_watchlist()}
    sent    = 0
    checked = 0

    print(f"\n💰 Price movement check (threshold: ±{threshold_pct}%)")
    print("-" * 55)

    for symbol, company_name in stocks.items():

        # Get the most recent price snapshot for this symbol
        with get_connection() as conn:
            row = conn.execute(
                """SELECT price, day_change_pct
                   FROM   price_snapshots
                   WHERE  symbol = ?
                   ORDER  BY fetched_at DESC
                   LIMIT  1""",
                (symbol,)
            ).fetchone()

        if not row or row["day_change_pct"] is None:
            print(f"   {symbol:<18} — no price data, skipping")
            continue

        price      = row["price"]
        change_pct = row["day_change_pct"]
        checked   += 1

        change_str = f"{change_pct:+.2f}%"

        # Is the move large enough to alert?
        if abs(change_pct) < threshold_pct:
            print(f"   {symbol:<18} {change_str:>8}  — below threshold")
            continue

        # Already sent an alert for this stock today?
        if _already_alerted_today(symbol):
            print(f"   {symbol:<18} {change_str:>8}  ⏭  already alerted today")
            continue

        # Send the alert
        direction = "up" if change_pct > 0 else "down"
        message   = _format_price_alert(symbol, company_name, price, change_pct, direction)
        msg_id    = send_telegram_message(message)

        if msg_id:
            _log_alert(symbol, direction, change_pct, price)
            icon = "🚀" if direction == "up" else "🔻"
            print(f"   {symbol:<18} {change_str:>8}  {icon} ALERT SENT")
            sent += 1
        else:
            print(f"   {symbol:<18} {change_str:>8}  ❌ send failed")

    print("-" * 55)
    print(f"   Checked: {checked}  |  Alerts sent: {sent}\n")

    return {"sent": sent, "checked": checked}