-- database/schema.sql
-- Run via init_db() — safe to run multiple times (IF NOT EXISTS everywhere)

-- ── 1. Watchlist ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS watchlist (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT    NOT NULL UNIQUE,   -- e.g. RELIANCE.NS
    company_name TEXT    NOT NULL,
    sector       TEXT,
    issuer_name  TEXT,                      -- exact NSE issuer string (for NSE API param)
    is_active    INTEGER NOT NULL DEFAULT 1,
    added_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ── 2. Raw events (append-only — never update/delete rows here) ───────────────
CREATE TABLE IF NOT EXISTS raw_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT    NOT NULL,
    source       TEXT    NOT NULL,          -- 'Google News', 'NSE', etc.
    title        TEXT    NOT NULL,
    description  TEXT,
    url          TEXT,
    published_at TEXT,                      -- ISO 8601 string from source
    event_type   TEXT    NOT NULL DEFAULT 'news',  -- 'news' | 'announcement'
    content_hash TEXT    NOT NULL UNIQUE,   -- SHA-256(symbol::title) — dedup key
    scraped_at   TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (symbol) REFERENCES watchlist(symbol)
);

CREATE INDEX IF NOT EXISTS idx_raw_events_symbol
    ON raw_events(symbol);

CREATE INDEX IF NOT EXISTS idx_raw_events_scraped_at
    ON raw_events(scraped_at);

-- ── 3. Classified events (1-to-1 with raw_events) ────────────────────────────
CREATE TABLE IF NOT EXISTS classified_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id      INTEGER NOT NULL UNIQUE,   -- UNIQUE = one classification per event
    sentiment         TEXT    NOT NULL CHECK (sentiment IN ('bullish','bearish','neutral')),
    impact_level      TEXT    NOT NULL CHECK (impact_level IN ('low','medium','high')),
    confidence_score  REAL,                      -- 0.0–1.0 from LLM
    reasoning         TEXT,                      -- plain-English explanation
    llm_model         TEXT,                      -- e.g. 'llama-3.3-70b-versatile'
    classified_at     TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (raw_event_id) REFERENCES raw_events(id)
);

CREATE INDEX IF NOT EXISTS idx_classified_impact
    ON classified_events(impact_level);

-- ── 4. Alerts sent ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS alerts_sent (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    classified_event_id  INTEGER NOT NULL,
    telegram_message_id  INTEGER,              -- message id returned by Telegram API
    alert_text           TEXT,
    sent_at              TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (classified_event_id) REFERENCES classified_events(id)
);

-- ── 5. Price snapshots ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS price_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT    NOT NULL,
    price           REAL,
    previous_close  REAL,
    day_change_pct  REAL,
    week_52_high    REAL,
    week_52_low     REAL,
    market_cap      REAL,
    volume          INTEGER,
    fetched_at      TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (symbol) REFERENCES watchlist(symbol)
);