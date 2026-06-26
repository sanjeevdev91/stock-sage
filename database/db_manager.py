"""
database/db_manager.py
-----------------------
Single source of truth for all DB access.
Every function either returns a value or None — never raises into callers.

Connection note: row_factory = sqlite3.Row means rows behave like dicts
(row["column_name"] works). Foreign key enforcement is on by default.
"""

import hashlib
import sqlite3
import os

from config import DB_PATH

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")


# ─────────────────────────────────────────────
# Core connection
# ─────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    """
    Return a connection with:
    - row_factory so columns are accessible by name
    - foreign key enforcement (SQLite disables this by default — bad default)
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """
    Run schema.sql against the DB. Safe to call multiple times —
    every CREATE TABLE uses IF NOT EXISTS.
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with open(SCHEMA_PATH, "r") as f:
        sql = f.read()
    with get_connection() as conn:
        conn.executescript(sql)
    print(f"✅ DB initialised at {DB_PATH}")


# ─────────────────────────────────────────────
# Watchlist
# ─────────────────────────────────────────────

def get_watchlist() -> list[dict]:
    """Return all active stocks as a list of plain dicts."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM watchlist WHERE is_active = 1"
        ).fetchall()
    return [dict(row) for row in rows]


# ─────────────────────────────────────────────
# Deduplication
# ─────────────────────────────────────────────

def make_content_hash(symbol: str, title: str) -> str:
    """
    SHA-256 fingerprint used as UNIQUE dedup key.
    Same symbol + same title = same hash = INSERT OR IGNORE skips it.
    Lowercasing + stripping prevents 'Reliance' vs 'reliance' creating duplicates.
    """
    raw = f"{symbol.lower().strip()}::{title.lower().strip()}"
    return hashlib.sha256(raw.encode()).hexdigest()


# ─────────────────────────────────────────────
# Raw events
# ─────────────────────────────────────────────

def insert_raw_event(event: dict) -> int | None:
    """
    Insert one raw event. Returns the new row id, or None if it was a duplicate.

    Expected keys in event dict:
        symbol, source, title, description, url, published_at, event_type

    content_hash is computed here — callers don't need to think about it.
    """
    content_hash = make_content_hash(
        event.get("symbol", ""),
        event.get("title", "")
    )

    sql = """
        INSERT OR IGNORE INTO raw_events
            (symbol, source, title, description, url, published_at,
             event_type, content_hash)
        VALUES
            (?, ?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(sql, (
            event.get("symbol"),
            event.get("source"),
            event.get("title"),
            event.get("description"),
            event.get("url"),
            event.get("published_at"),
            event.get("event_type", "news"),
            content_hash,
        ))
        conn.commit()
        # lastrowid is 0 when INSERT OR IGNORE skips — treat 0 as None
        return cursor.lastrowid if cursor.lastrowid else None


def get_unclassified_events(limit: int = 50) -> list[dict]:
    """
    Return raw events that haven't been classified yet.
    The LEFT JOIN + WHERE classified_events.id IS NULL finds the gap.
    limit=50 keeps each LLM batch manageable.
    """
    sql = """
        SELECT r.*
        FROM   raw_events r
        LEFT JOIN classified_events c ON c.raw_event_id = r.id
        WHERE  c.id IS NULL
        ORDER  BY r.scraped_at ASC
        LIMIT  ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [dict(row) for row in rows]


# ─────────────────────────────────────────────
# Classified events
# ─────────────────────────────────────────────

def insert_classified_event(classification: dict) -> int | None:
    """
    Store one LLM classification result.

    Expected keys:
        raw_event_id, sentiment, impact_level, confidence_score,
        reasoning, llm_model
    """
    sql = """
        INSERT OR IGNORE INTO classified_events
            (raw_event_id, sentiment, impact_level,
             confidence_score, reasoning, llm_model)
        VALUES (?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(sql, (
            classification.get("raw_event_id"),
            classification.get("sentiment"),
            classification.get("impact_level"),
            classification.get("confidence_score"),
            classification.get("reasoning"),
            classification.get("llm_model"),
        ))
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None


def get_unalerted_high_impact_events(limit: int = 20) -> list[dict]:
    """
    Return classified HIGH-impact events that haven't triggered a Telegram alert yet.
    Joins raw_events to get title/url/symbol alongside the classification.
    """
    sql = """
        SELECT
            c.id            AS classified_id,
            c.raw_event_id,
            c.sentiment,
            c.impact_level,
            c.confidence_score,
            c.reasoning,
            r.symbol,
            r.title,
            r.url,
            r.source,
            r.published_at
        FROM   classified_events c
        JOIN   raw_events r ON r.id = c.raw_event_id
        LEFT JOIN alerts_sent a ON a.classified_event_id = c.id
        WHERE  c.impact_level = 'high'
            AND  c.confidence_score >= 0.80
            AND  a.id IS NULL
        ORDER  BY c.classified_at ASC
        LIMIT  ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [dict(row) for row in rows]


# ─────────────────────────────────────────────
# Alerts
# ─────────────────────────────────────────────

def insert_alert_sent(alert: dict) -> int | None:
    """
    Log a dispatched Telegram alert.

    Expected keys:
        classified_event_id, telegram_message_id, alert_text
    """
    sql = """
        INSERT INTO alerts_sent
            (classified_event_id, telegram_message_id, alert_text)
        VALUES (?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(sql, (
            alert.get("classified_event_id"),
            alert.get("telegram_message_id"),
            alert.get("alert_text"),
        ))
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None


# ─────────────────────────────────────────────
# Price snapshots
# ─────────────────────────────────────────────

def insert_price_snapshot(snap: dict) -> int | None:
    """
    Store one price snapshot row.

    Expected keys:
        symbol, price, previous_close, day_change_pct,
        week_52_high, week_52_low, market_cap, volume
    """
    sql = """
        INSERT INTO price_snapshots
            (symbol, price, previous_close, day_change_pct,
             week_52_high, week_52_low, market_cap, volume)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(sql, (
            snap.get("symbol"),
            snap.get("price"),
            snap.get("previous_close"),
            snap.get("day_change_pct"),
            snap.get("week_52_high"),
            snap.get("week_52_low"),
            snap.get("market_cap"),
            snap.get("volume"),
        ))
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None