import sqlite3
import hashlib
import os
from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    """
    Returns a SQLite connection with:
    - row_factory = sqlite3.Row  (access columns by name, not index)
    - foreign keys enforced       (SQLite disables them by default)
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """
    Reads schema.sql and executes it.
    Safe to call multiple times — all tables use CREATE IF NOT EXISTS.
    """
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r") as f:
        schema_sql = f.read()
    with get_connection() as conn:
        conn.executescript(schema_sql)
    print("✅ Database initialised at:", DB_PATH)


def make_content_hash(symbol: str, title: str) -> str:
    """
    SHA-256 fingerprint of symbol + title.
    Used as the dedup key in raw_events — identical event = identical hash
    = INSERT OR IGNORE silently skips it. No try/except needed at call sites.
    """
    raw = f"{symbol.upper()}::{title.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def insert_raw_event(
    symbol: str,
    source: str,
    title: str,
    description: str = None,
    url: str = None,
    published_at: str = None,
) -> int | None:
    """
    Insert one scraped event into raw_events.
    Returns the new row's id, or None if it was a duplicate (already seen).
    """
    content_hash = make_content_hash(symbol, title)
    sql = """
        INSERT OR IGNORE INTO raw_events
            (symbol, source, title, description, url, published_at, content_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(
            sql,
            (symbol, source, title, description, url, published_at, content_hash),
        )
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None


def get_watchlist() -> list[dict]:
    """Returns all active stocks as a list of plain dicts."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM watchlist WHERE is_active = 1 ORDER BY symbol"
        ).fetchall()
        return [dict(row) for row in rows]


def insert_price_snapshot(snapshot: dict) -> None:
    """
    Store one price snapshot row.
    Called after every successful fetch in price_fetcher.py.
    """
    sql = """
        INSERT INTO price_snapshots
            (symbol, price, previous_close, day_change_pct,
             week_52_high, week_52_low, market_cap, volume, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        conn.execute(
            sql,
            (
                snapshot["symbol"],
                snapshot["price"],
                snapshot["previous_close"],
                snapshot["day_change_pct"],
                snapshot["week_52_high"],
                snapshot["week_52_low"],
                snapshot["market_cap"],
                snapshot["volume"],
                snapshot["fetched_at"],
            ),
        )
        conn.commit()


def insert_classified_event(
    raw_event_id: int,
    symbol: str,
    category: str,
    sentiment: str,
    impact_level: str,
    reasoning: str,
    confidence_score: float = None,
) -> int | None:
    """
    Store the AI classifier's output for one raw event.
    One-to-one with raw_events via raw_event_id foreign key.
    Added now so Week 2 (classifier) doesn't require schema changes.
    """
    sql = """
        INSERT INTO classified_events
            (raw_event_id, symbol, category, sentiment,
             impact_level, reasoning, confidence_score)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(
            sql,
            (raw_event_id, symbol, category, sentiment,
             impact_level, reasoning, confidence_score),
        )
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None


def insert_alert_sent(
    classified_event_id: int,
    chat_id: str,
    message_text: str,
) -> None:
    """
    Log every Telegram message that was actually dispatched.
    Lets you audit 'why did I get that alert?' and prevents duplicate sends.
    """
    sql = """
        INSERT INTO alerts_sent
            (classified_event_id, chat_id, message_text)
        VALUES (?, ?, ?)
    """
    with get_connection() as conn:
        conn.execute(sql, (classified_event_id, chat_id, message_text))
        conn.commit()


def get_unclassified_events() -> list[dict]:
    """
    Returns raw events that have no matching row in classified_events yet.
    This is the queue the Week 2 classifier will drain on each scheduler run.
    """
    sql = """
        SELECT r.*
        FROM   raw_events r
        LEFT JOIN classified_events c ON c.raw_event_id = r.id
        WHERE  c.id IS NULL
        ORDER  BY r.scraped_at ASC
    """
    with get_connection() as conn:
        rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]