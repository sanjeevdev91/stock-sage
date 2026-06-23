-- ── 1. WATCHLIST ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS watchlist (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT    NOT NULL UNIQUE,
    company_name TEXT    NOT NULL,
    sector       TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1,
    added_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ── 2. RAW EVENTS ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol        TEXT    NOT NULL,
    source        TEXT    NOT NULL,
    title         TEXT    NOT NULL,
    description   TEXT,
    url           TEXT,
    published_at  TEXT,
    scraped_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    content_hash  TEXT    NOT NULL UNIQUE
);

-- ── 3. CLASSIFIED EVENTS ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS classified_events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id     INTEGER NOT NULL REFERENCES raw_events(id),
    symbol           TEXT    NOT NULL,
    category         TEXT,
    sentiment        TEXT    NOT NULL,
    impact_level     TEXT    NOT NULL,
    reasoning        TEXT    NOT NULL,
    confidence_score REAL,
    classified_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ── 4. ALERTS SENT ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS alerts_sent (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    classified_event_id INTEGER NOT NULL REFERENCES classified_events(id),
    chat_id             TEXT    NOT NULL,
    message_text        TEXT    NOT NULL,
    sent_at             TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ── 5. PRICE SNAPSHOTS ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS price_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol         TEXT    NOT NULL,
    price          REAL,
    previous_close REAL,
    day_change_pct REAL,
    week_52_high   REAL,
    week_52_low    REAL,
    market_cap     INTEGER,
    volume         INTEGER,
    fetched_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ── INDEXES ───────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_raw_events_symbol  ON raw_events(symbol);
CREATE INDEX IF NOT EXISTS idx_classified_symbol  ON classified_events(symbol);
CREATE INDEX IF NOT EXISTS idx_raw_events_scraped ON raw_events(scraped_at);