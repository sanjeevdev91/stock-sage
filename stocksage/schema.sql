-- Stock Sage schema. Idempotent: safe to run on every start.
-- Timestamps are UTC ISO-8601 strings ("2026-12-14T10:30:00Z") unless noted.

PRAGMA journal_mode = WAL;

-- Stock master list: NSE main board, SME and ETFs, plus BSE-only companies
-- (refreshed daily) — powers the "add stock" search.
CREATE TABLE IF NOT EXISTS symbols_master (
    symbol      TEXT PRIMARY KEY,          -- NSE code (BEL, M&M); BSE id for BSE-only companies
    name        TEXT NOT NULL,
    isin        TEXT,
    series      TEXT,                      -- EQ/BE/BZ main board · SM/ST/SZ SME · ETF · BSE (BSE only)
    listed_on   TEXT,
    aka         TEXT,                      -- JSON [[kind, text]]: former names/codes, ETF names
    yahoo       TEXT,                      -- Yahoo ticker when not the usual CODE.NS (BSE-only: ID.BO)
    bse_code    TEXT                       -- BSE scrip code, e.g. 500325
);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols_master(name);

-- Metadata cache for any stock we have looked at (watchlist or portfolio).
-- Kept when a stock leaves the watchlist so re-adding it is instant.
CREATE TABLE IF NOT EXISTS stocks (
    symbol          TEXT PRIMARY KEY,      -- NSE code
    yahoo           TEXT NOT NULL,         -- Yahoo ticker, e.g. BEL.NS
    name            TEXT NOT NULL,
    isin            TEXT,
    sector          TEXT,
    industry        TEXT,
    market_cap_cr   REAL,                  -- ₹ crore
    revenue_cr      REAL,                  -- trailing revenue, ₹ crore
    aliases         TEXT,                  -- JSON list of names used to match news
    news_query      TEXT,                  -- Google News search query
    profile         TEXT,                  -- JSON: business, bullish/bearish triggers…
    profile_source  TEXT,                  -- seed | ai | basic
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS watchlist (
    symbol            TEXT PRIMARY KEY REFERENCES stocks(symbol),
    alerts_enabled    INTEGER NOT NULL DEFAULT 1,
    price_alert_pct   REAL,                -- per-stock override; NULL = global setting
    notes             TEXT,
    added_at          TEXT NOT NULL
);

-- Latest quote per symbol (watchlist stocks + indices). One row each.
CREATE TABLE IF NOT EXISTS quotes (
    symbol          TEXT PRIMARY KEY,      -- NSE code or index key (NIFTY, SENSEX…)
    price           REAL,
    prev_close      REAL,
    change_pct      REAL,
    day_high        REAL,
    day_low         REAL,
    volume          REAL,
    avg_volume      REAL,
    year_high       REAL,
    year_low        REAL,
    market_cap      REAL,
    updated_at      TEXT
);

-- Every event the monitor sees (news, exchange filings, insider trades, deals)
-- plus its AI classification. One table keeps the feed queries simple.
CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT NOT NULL,
    source_type     TEXT NOT NULL,         -- news | filing | insider | deal
    source          TEXT,                  -- publisher / NSE
    title           TEXT NOT NULL,
    summary         TEXT,
    url             TEXT,
    published_at    TEXT,
    fetched_at      TEXT NOT NULL,
    content_hash    TEXT NOT NULL UNIQUE,
    -- classification
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending | done | filtered | failed
    relevant        INTEGER,
    sentiment       TEXT,                  -- bullish | bearish | neutral
    impact          TEXT,                  -- high | medium | low
    expected_move   REAL,                  -- AI's estimate of the price reaction, % either way
    confidence      REAL,
    category        TEXT,                  -- results | order | corporate_action | …
    reasoning       TEXT,
    classified_by   TEXT,                  -- model id or "rules"
    classified_at   TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    duplicate_of    INTEGER                -- same story as an earlier event (other outlet)
);
CREATE INDEX IF NOT EXISTS idx_events_symbol_pub ON events(symbol, published_at);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(status);
CREATE INDEX IF NOT EXISTS idx_events_published ON events(published_at);

-- Hashes of events deleted to keep each stock's log short, so the next round
-- doesn't fetch (and pay the AI for) the same story again. Kept 14 days.
CREATE TABLE IF NOT EXISTS seen_hashes (
    content_hash    TEXT PRIMARY KEY,
    seen_at         TEXT NOT NULL
);

-- Every alert we sent (or tried to). dedup_key makes "once per X" rules exact.
CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL,         -- event | price | digest | system | ipo | movers
    symbol          TEXT,
    event_id        INTEGER,
    title           TEXT,
    message         TEXT,
    dedup_key       TEXT UNIQUE,
    status          TEXT NOT NULL,         -- sent | failed | skipped
    telegram_msg_id INTEGER,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_created ON alerts(created_at);

-- FII / DII cash-market flows (₹ crore), one row per date & category.
CREATE TABLE IF NOT EXISTS market_flows (
    date        TEXT NOT NULL,             -- YYYY-MM-DD
    category    TEXT NOT NULL,             -- FII | DII
    buy         REAL,
    sell        REAL,
    net         REAL,
    PRIMARY KEY (date, category)
);

-- IPOs on NSE (main board and SME) from a month back to the ones announced.
-- Status (upcoming/open/closed/listed) is derived from the dates when read.
CREATE TABLE IF NOT EXISTS ipos (
    symbol            TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    kind              TEXT NOT NULL,       -- mainboard | sme
    start_date        TEXT,                -- YYYY-MM-DD (IST)
    end_date          TEXT,
    listing_date      TEXT,
    price_band        TEXT,
    price_low         REAL,
    price_high        REAL,
    issue_price       REAL,                -- final price, once fixed
    issue_type        TEXT,                -- Fresh issue | Offer for sale | Fresh issue + OFS
    subscription      REAL,                -- times subscribed in total (latest seen)
    details           TEXT,                -- JSON: lot, size, category subscription, RHP link, listing returns
    details_at        TEXT,
    prospectus        TEXT,                -- JSON: excerpts of the offer document, kept for re-analysis
    analysis          TEXT,                -- JSON: the verdict
    analysis_status   TEXT,                -- running | done | failed
    analysis_progress TEXT,
    analysis_error    TEXT,
    analysis_at       TEXT,
    updated_at        TEXT NOT NULL
);

-- The user's saved portfolio (single-user app).
CREATE TABLE IF NOT EXISTS holdings (
    symbol      TEXT PRIMARY KEY,
    qty         REAL NOT NULL,
    avg_cost    REAL NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Function 3 company analyses (uploaded statements or ticker lookups).
CREATE TABLE IF NOT EXISTS analyses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    symbol      TEXT,
    source      TEXT NOT NULL,             -- upload | ticker
    filename    TEXT,
    status      TEXT NOT NULL,             -- processing | done | failed
    progress    TEXT,
    result      TEXT,                      -- JSON
    error       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- User-tunable settings (JSON values).
CREATE TABLE IF NOT EXISTS settings (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

-- Background job history (shown on the Settings → System page).
CREATE TABLE IF NOT EXISTS job_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job         TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,             -- running | ok | error | skipped
    summary     TEXT,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_runs_job ON job_runs(job, started_at);

-- Daily LLM usage per model (to stay inside free tiers).
CREATE TABLE IF NOT EXISTS llm_usage (
    day         TEXT NOT NULL,
    provider    TEXT NOT NULL,
    model       TEXT NOT NULL,
    requests    INTEGER NOT NULL DEFAULT 0,
    failures    INTEGER NOT NULL DEFAULT 0,
    tokens      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider, model)
);
