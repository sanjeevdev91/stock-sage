"""Stock search over the NSE and BSE lists, BSE-only stocks, and the per-stock limit on the event log. Offline."""

import pytest

from stocksage import db
from stocksage.events import store
from stocksage.market import bse, nse, symbols
from stocksage.timeutil import ago, iso

EQUITY = """SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
ETERNAL,ETERNAL LIMITED,EQ,23-JUL-2021,1,1,INE758T01015,1
M&M,Mahindra & Mahindra Limited,EQ,17-NOV-1995,5,1,INE101A01026,5
M&MFIN,Mahindra & Mahindra Financial Services Limited,EQ,19-FEB-2006,2,1,INE774D01024,2
DRREDDY,Dr. Reddy's Laboratories Limited,EQ,05-APR-1995,1,1,INE089A01031,1
LT,Larsen & Toubro Limited,EQ,23-JUN-2004,2,1,INE018A01030,2
LTF,L&T Finance Limited,EQ,12-AUG-2011,10,1,INE498L01015,10
POLICYBZR,PB Fintech Limited,EQ,15-NOV-2021,2,1,INE417T01026,2
TMPV,Tata Motors Passenger Vehicles Limited,EQ,22-JUL-1998,2,1,INE155A01022,2
TMCV,Tata Motors Limited,EQ,12-NOV-2025,2,1,INE1TAE01010,2
HINDUNILVR,Hindustan Unilever Limited,EQ,12-NOV-1995,1,1,INE030A01027,1
RELIANCE,Reliance Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10
ABCD-RE,Abcd Limited-RE,EQ,01-JAN-2026,10,1,INE000X01011,10
"""
SME = """SYMBOL,NAME_OF_COMPANY,SERIES,DATE_OF_LISTING,PAID_UP_VALUE,ISIN_NUMBER,FACE_VALUE,
PUSHPA,Pushpa Jewellers Limited,SM,30-JUN-2025,10,INE0AB101011,10,
WCART-RE,Womancart Ltd-RE,ST,17-DEC-2026,10,INE0Q9620016,10,
"""
ETF = """Symbol,Underlying Asset,SecurityName,DateofListing,MarketLot,ISINNumber,FaceValue,ETF Underlying,Underlying Key
NIFTYBEES,Nifty 50,NIPINDETFNIFTYBEES,08-Jan-02,1,INF204KB14I2,1,EQUITY,Nifty 50
"""
SYMBOL_CHANGES = """NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE
ETERNAL LIMITED,ZOMATO,ETERNAL,09-APR-2025
Tata Motors Limited,TELCO,TATAMOTORS,26-DEC-2003
Tata Motors Passenger Vehicles Limited,TATAMOTORS,TMPV,24-OCT-2025
"""
NAME_CHANGES = """SYMBOL,OLD NAME OF THE COMPANY,NEW NAME OF THE COMPANY,EFFECTIVE DATE
ETERNAL,Zomato Limited,ETERNAL LIMITED,09-APR-2025
"""


def _bse(code, sid, name, isin, segment="Equity"):
    return {"SCRIP_CD": code, "scrip_id": sid, "Issuer_Name": name, "Scrip_Name": name[:30], "ISIN_NUMBER": isin,
            "Segment": segment, "Status": "Active", "GROUP": "X"}


BSE_LIST = [
    _bse("500325", "RELIANCE", "Reliance Industries Ltd", "INE002A01018"),        # also on NSE: same ISIN
    _bse("532911", "PARLEIND", "PARLE INDUSTRIES LIMITED", "INE272G01018"),       # BSE only
    _bse("543312", "LT", "Little Things Ltd", "INE0XX101010"),                    # BSE id = another NSE code
    _bse("590001", "08MPD", "Nippon India Mutual Fund", "INF204K01ZZ1"),          # MF unit: not a stock
    _bse("590002", "PREFX", "Prefco Ltd", "INE0YY101010", segment="PreferenceShares"),
]


@pytest.fixture
def master(monkeypatch):
    lists = {"equity": EQUITY, "sme": SME, "etf": ETF, "symbol_changes": SYMBOL_CHANGES, "name_changes": NAME_CHANGES}
    monkeypatch.setattr(nse, "archive_csv", lambda kind: lists[kind])
    monkeypatch.setattr(bse, "scrip_list", lambda: lists["bse"])
    lists["bse"] = BSE_LIST
    monkeypatch.setattr(symbols, "MIN_MAIN_ROWS", 1)
    monkeypatch.setattr(symbols, "_yahoo_search", lambda q, limit, idx: [])  # stay offline
    db.execute("INSERT INTO symbols_master (symbol, name, series) VALUES ('GONE', 'Delisted Limited', 'EQ')")
    assert symbols.refresh_master() == 15  # 13 on NSE + 2 BSE-only
    yield lists
    db.execute("DELETE FROM symbols_master")
    db.execute("DELETE FROM settings WHERE key = ?", (symbols.REFRESHED_KEY,))
    symbols.invalidate()


def top(q, n=3):
    return [r["symbol"] for r in symbols.search(q, n)]


def test_master_merges_main_board_sme_and_etfs(master):
    assert symbols.lookup("PUSHPA")["series"] == "SM"
    assert symbols.lookup("NIFTYBEES")["name"] == "Nifty 50 ETF"
    assert symbols.lookup("ABCD-RE") is None and symbols.lookup("WCART-RE") is None  # rights entitlements
    assert symbols.lookup("GONE") is None  # no longer on NSE's list
    assert db.loads(symbols.lookup("TMPV")["aka"]) == [["name", "Tata Motors Limited"], ["symbol", "TELCO"]]
    assert not symbols.is_stale()


def test_failed_sme_or_bse_download_keeps_their_rows(master):
    master["sme"], master["bse"] = None, []
    symbols.refresh_master()
    assert symbols.lookup("PUSHPA") and symbols.lookup("PARLEIND")


def test_bse_only_companies(master):
    row = symbols.lookup("PARLEIND")
    assert row["series"] == "BSE" and row["name"] == "Parle Industries Limited" and row["bse_code"] == "532911"
    assert symbols.yahoo_symbol("PARLEIND") == "PARLEIND.BO" and symbols.exchange("PARLEIND") == "BSE"
    # Dual-listed: stays an NSE stock, but knows its BSE code.
    assert symbols.exchange("RELIANCE") == "NSE" and symbols.bse_code("RELIANCE") == "500325"
    # A BSE id that is already another company's NSE code is keyed by the BSE scrip code.
    assert symbols.lookup("LT")["name"] == "Larsen & Toubro Limited"
    assert symbols.lookup("543312")["name"] == "Little Things Ltd"
    assert symbols.yahoo_symbol("543312") == "LT.BO"
    assert symbols.lookup("08MPD") is None and symbols.lookup("PREFX") is None
    hit = symbols.search("parle industries")[0]
    assert (hit["symbol"], hit["kind"]) == ("PARLEIND", "bse")
    assert top("little things") == ["543312"]


def test_bse_only_stock_gets_bse_filings_not_nse(master, monkeypatch):
    from stocksage.events import pipeline
    from stocksage.events.sources import nse_feeds
    asked = []
    monkeypatch.setattr(nse_feeds, "ingest_filings", lambda sym, days=2: asked.append(("nse", sym)) or {})
    monkeypatch.setattr(nse_feeds, "ingest_insider", lambda sym, days=10: asked.append(("nse-insider", sym)) or {})
    monkeypatch.setattr(bse, "announcements", lambda code, days=2: [
        {"NEWSID": "n-1", "NEWSSUB": "Announcement under Regulation 30 (LODR)-Order Win", "HEADLINE":
         "Company bags Rs 120 crore order from NHAI", "MORE": "", "CATEGORYNAME": "Company Update",
         "SUBCATNAME": "Award of Order / Receipt of Order", "NEWS_DT": "2026-12-18T14:38:27.427",
         "DissemDT": "2026-12-18T14:38:27.427", "ATTACHMENTNAME": "abc.pdf"},
        {"NEWSID": "n-2", "NEWSSUB": "Closure of Trading Window", "HEADLINE": "Please refer enclosed file",
         "CATEGORYNAME": "Insider Trading / SAST", "SUBCATNAME": "Closure of Trading Window",
         "NEWS_DT": "2026-12-17T10:00:00", "ATTACHMENTNAME": ""},
    ] if code == "532911" else [])
    out = pipeline.ingest_filings(["PARLEIND", "RELIANCE"])
    pipeline.ingest_insider(["PARLEIND", "RELIANCE"])
    assert out == {"seen": 2, "new": 1, "routine": 1}
    assert asked == [("nse", "RELIANCE"), ("nse-insider", "RELIANCE")]
    rows = {r["title"]: r for r in db.query("SELECT * FROM events WHERE symbol = 'PARLEIND'")}
    order = rows["Order Win"]
    assert order["source"] == "BSE" and order["status"] == "pending"
    assert order["summary"] == "[Company Update / Award of Order / Receipt of Order] Company bags Rs 120 crore order from NHAI"
    assert order["url"] == "https://www.bseindia.com/xml-data/corpfiling/AttachLive/abc.pdf"
    assert order["published_at"] == "2026-12-18T09:08:27Z"  # 14:38 IST
    window = rows["Closure of Trading Window"]
    assert window["status"] == "done" and window["impact"] == "low" and window["url"] is None
    assert pipeline.ingest_filings(["PARLEIND"]) == {"seen": 2, "new": 0, "routine": 0}  # nothing new the second time
    db.execute("DELETE FROM events WHERE symbol = 'PARLEIND'")


def test_search_finds_names_people_actually_type(master):
    assert top("zomato")[:1] == ["ETERNAL"]
    assert symbols.search("zomato")[0]["note"] == "formerly Zomato Limited"
    assert top("mahindra and mahindra")[:1] == ["M&M"]
    assert top("M&M")[:1] == ["M&M"]
    assert top("dr reddys") == ["DRREDDY"]
    assert top("Dr. Reddy's Lab") == ["DRREDDY"]
    assert top("L&T")[:1] == ["LT"]
    assert top("policybazaar") == ["POLICYBZR"]
    assert top("hul") == ["HINDUNILVR"]
    assert set(top("tata motors")) == {"TMCV", "TMPV"}
    assert top("telco") == ["TMPV"]
    hits = {r["symbol"]: r["note"] for r in symbols.search("tatamotors")}  # the old code: both halves of the demerger
    assert hits == {"TMCV": None, "TMPV": "formerly Tata Motors Limited"}
    assert top("industries reliance") == ["RELIANCE"]   # word order doesn't matter
    assert top("reliace") == ["RELIANCE"]               # small typo
    assert top("pushpa jewel") == ["PUSHPA"]
    assert top("PUSHPA-SM.NS") == ["PUSHPA"]            # pasted Yahoo ticker
    assert top("niftybees") == ["NIFTYBEES"]
    assert symbols.search("pushpa")[0]["kind"] == "sme"
    assert symbols.search("niftybees")[0]["kind"] == "etf"
    assert top("qqqzzz") == []


def test_sme_stocks_use_yahoos_sme_ticker(master):
    assert symbols.yahoo_symbol("PUSHPA") == "PUSHPA-SM.NS"
    assert symbols.yahoo_symbol("RELIANCE") == "RELIANCE.NS"
    assert symbols.yahoo_symbol("NIFTY") == "^NSEI"
    assert symbols.nse_symbol("pushpa-sm.ns") == "PUSHPA"
    assert symbols.nse_symbol("BEL.NS") == "BEL"


def test_adding_a_stock_missing_from_the_master_asks_yahoo(master, monkeypatch):
    from stocksage.watchlist import stocks
    monkeypatch.setattr(symbols, "yahoo_lookup",
                        lambda s: {"symbol": s, "yahoo": f"{s}-SM.NS", "name": "Brand New Listing Ltd"}
                        if s == "NEWSME" else None)
    row = stocks.ensure("NEWSME")
    assert row["name"] == "Brand New Listing Ltd" and row["yahoo"] == "NEWSME-SM.NS"
    assert symbols.yahoo_symbol("NEWSME") == "NEWSME-SM.NS"
    assert symbols.is_known("NEWSME")
    with pytest.raises(ValueError):
        stocks.ensure("NOSUCHCODE")
    db.execute("DELETE FROM stocks WHERE symbol = 'NEWSME'")


# ── Event log retention ───────────────────────────────────────────────────

def _event(symbol, n, *, hours_ago, status="done", relevant=1, impact="low", duplicate_of=None, fetched_days_ago=0):
    return store.save({
        "symbol": symbol, "source_type": "news", "source": "Test", "title": f"{symbol} story {n}",
        "url": None, "published_at": ago(hours=hours_ago), "content_hash": store.make_hash(symbol, str(n)),
        "status": status, "relevant": relevant, "impact": impact, "sentiment": "neutral",
        "confidence": 0.9, "duplicate_of": duplicate_of, "fetched_at": ago(days=fetched_days_ago),
        "expected_move": 4.0 if impact == "high" else 0.3,
    })


def _ids(symbol):
    return {r["id"] for r in db.query("SELECT id FROM events WHERE symbol = ?", (symbol,))}


def _watch(*syms):
    for sym in syms:
        db.execute("INSERT OR IGNORE INTO stocks (symbol, yahoo, name, updated_at) VALUES (?, ?, ?, ?)",
                   (sym, f"{sym}.NS", f"{sym} Ltd", iso()))
        db.execute("INSERT OR IGNORE INTO watchlist (symbol, alerts_enabled, added_at) VALUES (?, 1, ?)", (sym, iso()))


@pytest.fixture
def clean_events():
    yield
    for table in ("alerts", "events", "watchlist", "stocks"):  # watchlist before stocks (foreign key)
        db.execute(f"DELETE FROM {table} WHERE symbol LIKE 'PRUNE%'")
    db.execute("DELETE FROM seen_hashes")


def test_prune_keeps_the_newest_stories_per_stock(clean_events):
    sym = "PRUNEA"
    _watch(sym, "PRUNEB")
    # 20 stories, story 0 is the oldest.
    log_ids = [_event(sym, n, hours_ago=200 - n) for n in range(20)]
    dup_of_oldest = _event(sym, "dup-old", hours_ago=199, duplicate_of=log_ids[0])
    dup_of_newest = _event(sym, "dup-new", hours_ago=1, duplicate_of=log_ids[-1])
    old_noise = _event(sym, "noise-old", hours_ago=100, status="filtered", relevant=0, fetched_days_ago=4)
    new_noise = _event(sym, "noise-new", hours_ago=10, status="filtered", relevant=0)
    waiting = _event(sym, "pending", hours_ago=300, status="pending", relevant=None, fetched_days_ago=9)
    other = _event("PRUNEB", 0, hours_ago=500)  # another stock's single story is untouched

    deleted = store.prune(keep=15)

    left = _ids(sym)
    assert deleted == 5 + 1 + 1  # 5 oldest stories, the copy of the oldest, the old filtered headline
    assert set(log_ids[5:]) <= left and not set(log_ids[:5]) & left
    assert dup_of_newest in left and dup_of_oldest not in left
    assert new_noise in left and old_noise not in left
    assert waiting in left and other in _ids("PRUNEB")
    # A pruned story isn't fetched (or classified) again...
    assert _event(sym, 0, hours_ago=200) is None
    # ...until its hash is forgotten.
    db.execute("UPDATE seen_hashes SET seen_at = ?", (ago(days=30),))
    assert store.forget_old_hashes() >= 7
    assert store.prune(keep=15) == 0


def test_prune_caps_filtered_headlines_and_drops_unwatched_stocks(clean_events):
    _watch("PRUNED")
    noise = [_event("PRUNED", f"n{n}", hours_ago=20 - n * 0.1, status="filtered", relevant=0) for n in range(18)]
    gone = [_event("PRUNEX", n, hours_ago=1) for n in range(3)]   # PRUNEX left the watchlist
    story = _event("PRUNED", "big", hours_ago=1)
    copies = [_event("PRUNED", f"copy{n}", hours_ago=1 - n * 0.1, duplicate_of=story) for n in range(5)]
    store.prune(keep=15)
    assert _ids("PRUNED") == set(noise[3:]) | {story} | set(copies[2:])  # newest 15 filtered, newest 3 copies
    assert not _ids("PRUNEX") and gone
    assert _event("PRUNEX", 0, hours_ago=1) is None              # and they don't come back


def test_prune_waits_for_alerts_that_are_still_due(clean_events):
    sym = "PRUNEC"
    db.execute("INSERT INTO stocks (symbol, yahoo, name, updated_at) VALUES (?, ?, ?, ?)",
               (sym, f"{sym}.NS", "Prune C Ltd", iso()))
    db.execute("INSERT INTO watchlist (symbol, alerts_enabled, added_at) VALUES (?, 1, ?)", (sym, iso()))
    ids = [_event(sym, n, hours_ago=5 - n * 0.1, impact="high") for n in range(4)]
    store.prune(keep=2)
    assert _ids(sym) == set(ids)  # e.g. held during quiet hours: not alerted yet, so kept
    for i in ids:
        db.execute("INSERT INTO alerts (kind, symbol, event_id, dedup_key, status, created_at) "
                   "VALUES ('event', ?, ?, ?, 'sent', ?)", (sym, i, f"event:{i}", iso()))
    store.prune(keep=2)
    assert _ids(sym) == set(ids[2:])


def test_keep_entries_setting_is_validated():
    from stocksage import settings
    assert settings.get("storage.keep_entries") == 15
    with pytest.raises(ValueError):
        settings.update({"storage.keep_entries": 2})
    with pytest.raises(ValueError):
        settings.update({"storage.keep_entries": 15.5})
    assert settings.update({"storage.keep_entries": "20"})["storage.keep_entries"] == 20
    settings.update({"storage.keep_entries": 15})
