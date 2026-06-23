import sqlite3
import hashlib
import os
from config import DB_PATH

def get_connection() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r") as f:
        schema_sql = f.read()
    with get_connection() as conn:
        conn.executescript(schema_sql)
    print("✅ Database initialised at:", DB_PATH)

def make_content_hash(symbol: str, title: str) -> str:
    raw = f"{symbol.upper()}::{title.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()

def insert_raw_event(symbol: str, source: str, title: str,
                     description: str = None, url: str = None,
                     published_at: str = None) -> int | None:
    content_hash = make_content_hash(symbol, title)
    sql = """
        INSERT OR IGNORE INTO raw_events
            (symbol, source, title, description, url, published_at, content_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        cursor = conn.execute(sql, (symbol, source, title, description,
                                    url, published_at, content_hash))
        conn.commit()
        return cursor.lastrowid if cursor.lastrowid else None

def get_watchlist() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM watchlist WHERE is_active = 1 ORDER BY symbol"
        ).fetchall()
        return [dict(row) for row in rows]