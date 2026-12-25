"""
NSE symbol master + search (the "add stock" boxes, portfolio and report matching).

The master merges NSE's public lists: main-board equities, SME (NSE Emerge)
stocks and ETFs, plus companies listed only on BSE (from BSE's scrip list;
priced through Yahoo's 'ID.BO' tickers). NSE's symbol- and name-change lists
are folded in as former names, so a company is still found by what people
used to call it (Zomato → ETERNAL, TATAMOTORS → TMPV, McDowell → UNITDSPR).

Search runs in memory over a cached copy of the master (a few thousand rows).
Word order and punctuation don't matter ("mahindra and mahindra" finds
Mahindra & Mahindra, "dr reddys" finds Dr. Reddy's, "L&T" finds LT), a few
well-known brand names map to their listed company (HUL, Policybazaar), small
typos are forgiven, and Yahoo Finance is asked when nothing matches (e.g. a
stock that listed after the master was last refreshed).
"""

from __future__ import annotations

import csv
import difflib
import io
import logging
import re
import threading
import time
from datetime import datetime

from stocksage import db
from stocksage.market import bse, nse
from stocksage.timeutil import ago, iso

log = logging.getLogger(__name__)

INDICES = {
    "NIFTY": ("^NSEI", "Nifty 50"),
    "SENSEX": ("^BSESN", "Sensex"),
    "BANKNIFTY": ("^NSEBANK", "Nifty Bank"),
    "INDIAVIX": ("^INDIAVIX", "India VIX"),
}

MAIN_SERIES = ("EQ", "BE", "BZ")
SME_SERIES = ("SM", "ST", "SZ")
ETF_SERIES = "ETF"
BSE_SERIES = "BSE"            # listed only on BSE
MIN_MAIN_ROWS = 1000          # a smaller main-board list is a bad download: don't prune with it
REFRESHED_KEY = "_internal.symbols_refreshed.v2"  # new suffix = refresh at once after an upgrade (v2: BSE)

# Names people search by that the registered company name doesn't contain.
BRANDS: dict[str, list[str]] = {
    "HINDUNILVR": ["HUL"],
    "SBIN": ["SBI"],
    "LT": ["L&T"],
    "ETERNAL": ["Zomato", "Blinkit"],
    "POLICYBZR": ["Policybazaar", "Paisabazaar"],
    "LICI": ["LIC"],
    "BANKBARODA": ["BoB"],
    "HINDPETRO": ["HPCL"],
    "INDHOTEL": ["Taj Hotels"],
    "TRENT": ["Zudio", "Westside"],
    "EICHERMOT": ["Royal Enfield"],
    "JUBLFOOD": ["Domino's"],
    "DEVYANI": ["KFC", "Pizza Hut"],
    "PAGEIND": ["Jockey"],
    "NYKAA": ["Nykaa"],
    "PAYTM": ["Paytm"],
    "TMPV": ["Tata Motors"],
}

_STOP = {"LTD", "LIMITED", "THE", "AND"}


# ─────────────────────────────────────────────────────────────────────────────
# Symbols
# ─────────────────────────────────────────────────────────────────────────────

def yahoo_symbol(symbol: str) -> str:
    """NSE code → Yahoo ticker. Index keys map to their Yahoo symbols; SME stocks are 'CODE-SM.NS'."""
    symbol = symbol.strip().upper()
    if symbol in INDICES:
        return INDICES[symbol][0]
    if symbol.endswith((".NS", ".BO")) or symbol.startswith("^"):
        return symbol
    idx = _index_or_none()
    if idx:
        if symbol in idx.yahoo:
            return idx.yahoo[symbol]
        if symbol in idx.sme:
            return f"{symbol}-SM.NS"
    return f"{symbol}.NS"


def exchange(symbol: str) -> str:
    """'BSE' for a company listed only on BSE, otherwise 'NSE'."""
    return "BSE" if yahoo_symbol(symbol).endswith(".BO") else "NSE"


def bse_code(symbol: str) -> str | None:
    """BSE scrip code (e.g. '500325'), when the company is listed on BSE."""
    idx = _index_or_none()
    return idx.bse_codes.get(symbol.strip().upper()) if idx else None


def nse_symbol(value: str) -> str:
    """Accept 'BEL', 'bel.ns', 'BEL.NS', 'PUSHPA-SM.NS' → the NSE code."""
    v = value.strip().upper()
    for suffix in (".NS", ".BO"):
        if v.endswith(suffix):
            v = v[: -len(suffix)]
            if v.endswith("-SM"):  # Yahoo's suffix for NSE SME stocks
                v = v[:-3]
            break
    return v


def lookup(symbol: str) -> dict | None:
    return db.one("SELECT * FROM symbols_master WHERE symbol = ?", (nse_symbol(symbol),))


def is_known(symbol: str) -> bool:
    """In the NSE master, already added (e.g. found on Yahoo), or the master isn't loaded yet."""
    symbol = nse_symbol(symbol)
    return bool(lookup(symbol) or db.one("SELECT 1 FROM stocks WHERE symbol = ?", (symbol,))
                or not db.scalar("SELECT COUNT(*) FROM symbols_master"))


def yahoo_lookup(symbol: str) -> dict | None:
    """Ask Yahoo Finance about an NSE code that isn't in the master (e.g. listed this week)."""
    symbol = nse_symbol(symbol)
    if not re.fullmatch(r"[A-Z0-9&\-]{1,20}", symbol):
        return None
    tickers = (f"{symbol}.NS", f"{symbol}-SM.NS", f"{symbol}.BO")
    from stocksage.market.prices import yf  # late import: prices imports this module
    try:
        for x in yf.Search(symbol, max_results=10).quotes or []:
            if x.get("symbol") in tickers:
                return {"symbol": symbol, "yahoo": x["symbol"],
                        "name": x.get("longname") or x.get("shortname") or symbol}
    except Exception as e:
        log.debug("Yahoo search for %s failed: %s", symbol, e)
    for t in tickers:  # Yahoo's search index can lag: try the tickers directly
        try:
            info = yf.Ticker(t).info or {}
        except Exception:
            continue
        name = info.get("longName") or info.get("shortName")
        if name and info.get("quoteType") in ("EQUITY", "ETF"):
            return {"symbol": symbol, "yahoo": t, "name": name}
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Master list (downloaded daily)
# ─────────────────────────────────────────────────────────────────────────────

def _csv_rows(text: str | None) -> list[dict]:
    """CSV text → rows with keys upper-cased and '_' → ' ' (NSE's lists aren't consistent)."""
    if not text:
        return []
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        out.append({k.strip().upper().replace("_", " "): (v or "").strip()
                    for k, v in r.items() if isinstance(k, str) and k.strip()})
    return out


def _date(value: str) -> str:
    for fmt in ("%d-%b-%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(value.strip().title(), fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _etf_name(r: dict) -> str:
    asset = r.get("UNDERLYING ASSET") or ""
    if not asset or len(asset) > 40:
        key = r.get("UNDERLYING KEY") or ""
        asset = (key.title() if key.isupper() else key) or asset or r["SYMBOL"]
    return asset if "ETF" in asset.upper() else f"{asset} ETF"


def _former_names(master: dict[str, dict], sym_rows: list[dict], name_rows: list[dict]) -> None:
    """Attach old symbols and old company names (newest first) to today's symbols."""
    moves = sorted((_date(r.get("EFFECTIVE DATE", "")), r.get("OLD SYMBOL", "").upper(),
                    r.get("NEW SYMBOL", "").upper(), r.get("NAME OF THE COMPANY", "")) for r in sym_rows)
    new_of = {old: new for _, old, new, _ in moves if old and new and old != new}

    def current(sym: str) -> str | None:
        seen = set()
        while sym not in master and sym in new_of and sym not in seen:
            seen.add(sym)
            sym = new_of[sym]
        return sym if sym in master else None

    found: dict[str, list[tuple[str, str, str]]] = {}  # symbol → [(date, kind, text)]
    for d, old, new, company in moves:
        target = current(new)
        if target and old not in master:  # an old code NSE later gave to another company is not a former name
            found.setdefault(target, []).append((d, "symbol", old))
            found[target].append((d, "name", company))
    for r in name_rows:
        sym = r.get("SYMBOL", "").upper()
        target = sym if sym in master else current(sym)
        if target:
            d = _date(r.get("EFFECTIVE DATE", ""))
            found.setdefault(target, []).append((d, "name", r.get("OLD NAME OF THE COMPANY", "")))
            found[target].append((d, "name", r.get("NEW NAME OF THE COMPANY", "")))
    for sym, items in found.items():
        entry = master[sym]
        seen = {_compact(" ".join(_words(entry["name"]))), _compact(sym)}
        # Names before codes (an old code that reads like an old name adds nothing), newest first.
        for _, kind, text in sorted(items, key=lambda t: (t[1] == "name", t[0]), reverse=True):
            key = _compact(" ".join(_words(text)))
            if text and key and key not in seen:
                seen.add(key)
                entry["aka"].append([kind, text[:100]])
        entry["aka"] = entry["aka"][:8]


def _add_bse(master: dict[str, dict], rows: list[dict]) -> None:
    """BSE codes for stocks also on NSE (matched by ISIN), and BSE-only companies as rows of their own."""
    by_isin = {m["isin"]: m for m in master.values() if m.get("isin")}
    for r in rows:
        code = str(r.get("SCRIP_CD") or "").strip()
        sid = str(r.get("scrip_id") or "").strip().upper()
        isin = str(r.get("ISIN_NUMBER") or "").strip()
        if not code.isdigit() or r.get("Segment") != "Equity":
            continue
        if isin in by_isin:
            by_isin[isin]["bse_code"] = code
            continue
        name = re.sub(r"\s+", " ", str(r.get("Issuer_Name") or r.get("Scrip_Name") or sid)).strip()
        if not re.fullmatch(r"[A-Z0-9&\-]{1,20}", sid) or re.search(r"mutual fund", name, re.I):
            continue  # BSE's equity list also carries mutual-fund scheme units
        if name.isupper():
            name = name.title()  # "NISUS FINANCE SERVICES CO LIMITED" → "Nisus Finance Services Co Limited"
        sym = sid if sid not in master else code  # a BSE id that is another company's NSE code
        master[sym] = {"symbol": sym, "name": name[:100],
                       "isin": isin or None, "series": BSE_SERIES, "listed_on": None, "aka": [],
                       "yahoo": f"{sid}.BO", "bse_code": code}


def refresh_master() -> int:
    """Download the NSE and BSE lists into symbols_master. Returns the number of symbols, 0 on failure."""
    main = _csv_rows(nse.archive_csv("equity"))
    if not main:
        return 0
    sme = _csv_rows(nse.archive_csv("sme"))
    etf = _csv_rows(nse.archive_csv("etf"))
    master: dict[str, dict] = {}
    for r in etf:
        sym = r.get("SYMBOL", "").upper()
        if sym:
            extra = [x for x in dict.fromkeys((r.get("UNDERLYING ASSET"), r.get("SECURITYNAME"))) if x]
            master[sym] = {"symbol": sym, "name": _etf_name(r)[:100], "isin": r.get("ISINNUMBER"),
                           "series": ETF_SERIES, "listed_on": r.get("DATEOFLISTING"),
                           "aka": [["etf", x[:100]] for x in extra]}
    for rows in (sme, main):  # main board last: it wins for a stock that moved up from SME
        for r in rows:
            sym, series = r.get("SYMBOL", "").upper(), r.get("SERIES", "")
            if not sym or sym.endswith("-RE") or series not in MAIN_SERIES + SME_SERIES:
                continue  # -RE = rights entitlements, not shares
            master[sym] = {"symbol": sym, "name": r.get("NAME OF COMPANY") or sym, "isin": r.get("ISIN NUMBER"),
                           "series": series, "listed_on": r.get("DATE OF LISTING"), "aka": []}
    if not master:
        return 0
    _former_names(master, _csv_rows(nse.archive_csv("symbol_changes")),
                  _csv_rows(nse.archive_csv("name_changes")))
    bse_rows = bse.scrip_list()
    _add_bse(master, bse_rows)

    rows = [(m["symbol"], m["name"], m["isin"], m["series"], m["listed_on"], db.dumps(m["aka"]) if m["aka"] else None,
             m.get("yahoo"), m.get("bse_code")) for m in master.values()]
    db.executemany(
        """INSERT INTO symbols_master (symbol, name, isin, series, listed_on, aka, yahoo, bse_code)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(symbol) DO UPDATE SET name=excluded.name, isin=excluded.isin, series=excluded.series,
           listed_on=excluded.listed_on, aka=excluded.aka, yahoo=excluded.yahoo, bse_code=excluded.bse_code""", rows)

    # Drop codes no longer listed (renamed, merged, delisted), but only from lists that downloaded.
    if sum(1 for m in master.values() if m["series"] in MAIN_SERIES) >= MIN_MAIN_ROWS:
        got = {"main": True, "sme": bool(sme), "etf": bool(etf), "bse": bool(bse_rows)}
        stale = [r["symbol"] for r in db.query("SELECT symbol, series FROM symbols_master")
                 if r["symbol"] not in master and got[_group(r["series"])]]
        for i in range(0, len(stale), 500):
            part = stale[i:i + 500]
            db.execute(f"DELETE FROM symbols_master WHERE symbol IN ({','.join('?' for _ in part)})", part)
        if stale:
            log.info("Symbol master: removed %d codes no longer listed", len(stale))
    db.upsert("settings", {"key": REFRESHED_KEY, "value": db.dumps(iso())}, "key")
    invalidate()
    log.info("Symbol master refreshed: %d main board, %d SME, %d ETFs, %d BSE-only",
             *(sum(1 for m in master.values() if _group(m["series"]) == g) for g in ("main", "sme", "etf", "bse")))
    return len(master)


def is_stale() -> bool:
    """Empty, or last downloaded most of a day ago (so a daily job always refreshes it)."""
    row = db.one("SELECT value FROM settings WHERE key = ?", (REFRESHED_KEY,))
    last = db.loads(row["value"], None) if row else None
    return not last or last < ago(hours=20) or not db.scalar("SELECT COUNT(*) FROM symbols_master")


def ensure_master() -> None:
    if is_stale():
        refresh_master()


def _group(series: str | None) -> str:
    if series in SME_SERIES:
        return "sme"
    return {ETF_SERIES: "etf", BSE_SERIES: "bse"}.get(series or "", "main")


# ─────────────────────────────────────────────────────────────────────────────
# In-memory search index
# ─────────────────────────────────────────────────────────────────────────────

def _words(text: str | None) -> list[str]:
    """'Dr. Reddy's Laboratories Ltd' → ['DR', 'REDDYS', 'LABORATORIES']; '&' reads as 'and' and is dropped."""
    t = re.sub(r"['’`]", "", (text or "").upper().replace("&", " AND "))
    return [w for w in re.split(r"[^A-Z0-9]+", t) if w and w not in _STOP]


def _compact(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


class _Alias:
    __slots__ = ("note", "compact", "words")

    def __init__(self, kind: str, text: str):
        self.words = _words(text)
        self.compact = "".join(self.words)
        if kind == "name":
            self.note = f"formerly {text}"
        elif kind == "symbol":
            self.note = f"formerly NSE: {text}"
        elif kind == "brand":
            self.note = f"also known as {text}"
        else:
            self.note = None


class _Entry:
    __slots__ = ("symbol", "name", "isin", "series", "kind", "order", "sym_c", "name_n", "name_c",
                 "name_words", "aliases", "words")

    def __init__(self, row: dict):
        self.symbol, self.name, self.isin, self.series = row["symbol"], row["name"], row.get("isin"), row.get("series")
        self.kind = {"main": "equity", "sme": "sme", "etf": "etf", "bse": "bse"}[_group(self.series)]
        self.order = {"equity": 0, "sme": 1, "bse": 1, "etf": 2}[self.kind]
        self.sym_c = _compact(self.symbol)
        words = _words(self.name)
        self.name_n, self.name_c = " ".join(words), "".join(words)
        self.name_words = words + [self.sym_c]
        aka = [tuple(a) for a in db.loads(row.get("aka"), []) if isinstance(a, list) and len(a) == 2]
        aka += [("brand", b) for b in BRANDS.get(self.symbol, [])]
        self.aliases = [a for a in (_Alias(k, t) for k, t in aka) if a.compact]
        self.words = self.name_words + [w for a in self.aliases for w in a.words]


class _Index:
    def __init__(self, rows: list[dict], yahoo: dict[str, str]):
        self.count = len(rows)
        self.entries = [_Entry(r) for r in rows]
        self.by_symbol = {e.symbol: e for e in self.entries}
        self.sme = {e.symbol for e in self.entries if e.kind == "sme"}
        # Non-standard Yahoo tickers: BSE-only rows ('ID.BO'), then stocks added from Yahoo (not in the master).
        self.yahoo = {r["symbol"]: r["yahoo"] for r in rows if r.get("yahoo")} | yahoo
        self.bse_codes = {r["symbol"]: r["bse_code"] for r in rows if r.get("bse_code")}
        self.vocab = sorted({w for e in self.entries for w in e.words if len(w) >= 3})
        self.checked = time.monotonic()


_index: _Index | None = None
_index_lock = threading.Lock()


def invalidate() -> None:
    global _index
    _index = None


def _get_index(check: bool = False) -> _Index:
    """The cached index; rebuilt when the master changes (checked at most every 30 s unless `check`)."""
    global _index
    idx = _index
    if idx and not check and time.monotonic() - idx.checked < 30:
        return idx
    with _index_lock:
        count = db.scalar("SELECT COUNT(*) FROM symbols_master") or 0
        if _index is None or _index.count != count:
            rows = db.query("SELECT symbol, name, isin, series, aka, yahoo, bse_code FROM symbols_master")
            yahoo = {r["symbol"]: r["yahoo"] for r in db.query("SELECT symbol, yahoo FROM stocks")
                     if r["yahoo"] and r["yahoo"] != f"{r['symbol']}.NS"}
            _index = _Index(rows, yahoo)
        _index.checked = time.monotonic()
        return _index


def _index_or_none() -> _Index | None:
    try:
        return _get_index()
    except Exception as e:  # database not ready: callers fall back to plain '.NS'
        log.debug("symbol index unavailable: %s", e)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Search
# ─────────────────────────────────────────────────────────────────────────────

def _prefix_all(tokens: list[str], words: list[str]) -> bool:
    return all(any(w.startswith(t) for w in words) for t in tokens)


def _score(e: _Entry, tokens: list[str], qn: str, qc_raw: str, qc: str) -> tuple[int, str | None] | None:
    """(rank, note) for a match, lower rank = better; None if it doesn't match."""
    if e.sym_c in (qc_raw, qc):
        return 0, None                                   # the NSE code itself (M&M, BAJAJ-AUTO, "m and m")
    if e.name_c == qc:
        return 1, None                                   # the full company name
    for a in e.aliases:
        if a.compact == qc:
            return 1, a.note                             # a former name / code or a brand name
    if e.sym_c.startswith(qc_raw) or (qc and e.sym_c.startswith(qc)):
        return 2, None
    if e.name_n.startswith(qn):
        return 3, None
    if _prefix_all(tokens, e.name_words):
        return 4, None                                   # every word matches, any order
    if _prefix_all(tokens, e.words):
        return 5, next((a.note for a in e.aliases if any(w.startswith(t) for w in a.words for t in tokens)), None)
    if len(qc) >= 3:
        if qc in e.name_c:
            return 6, None                               # "physics wallah" → PHYSICSWALLAH
        for a in e.aliases:
            if qc in a.compact:
                return 6, a.note
    return None


def _fuzzy(idx: _Index, tokens: list[str]) -> list[tuple]:
    """Forgive small typos ('reliace', 'infosis'): swap unknown words for close known ones."""
    options: list[set[str] | None] = []
    for t in tokens:
        if len(t) < 4 or any(w.startswith(t) for w in idx.vocab):
            options.append(None)  # short or known: must match as typed
            continue
        close = set(difflib.get_close_matches(t, idx.vocab, n=4, cutoff=0.75))
        if not close:
            return []
        options.append(close)
    if all(o is None for o in options):
        return []
    hits = []
    for e in idx.entries:
        if all(any(w.startswith(t) for w in e.words) if o is None else any(w in o for w in e.words)
               for t, o in zip(tokens, options)):
            hits.append((7, e.order, len(e.name), e.symbol, None, e))
    return hits


def _result(e: _Entry, note: str | None) -> dict:
    return {"symbol": e.symbol, "name": e.name, "isin": e.isin, "series": e.series, "kind": e.kind, "note": note}


_yahoo_cache: dict[str, tuple[float, list[dict]]] = {}


def _yahoo_search(q: str, limit: int, idx: _Index) -> list[dict]:
    """Last resort when nothing local matches (cached for an hour per query)."""
    key = q.upper()
    hit = _yahoo_cache.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    from stocksage.market.prices import yf  # late import: prices imports this module
    try:
        quotes = yf.Search(q, max_results=limit).quotes or []
    except Exception as e:
        log.debug("Yahoo search for %r failed: %s", q, e)
        return []
    out, seen = [], set()
    for x in sorted(quotes, key=lambda x: not str(x.get("symbol") or "").endswith(".NS")):  # NSE before BSE
        ticker = str(x.get("symbol") or "")
        sym = nse_symbol(ticker)
        if not ticker.endswith((".NS", ".BO")) or sym in seen:
            continue
        seen.add(sym)
        e = idx.by_symbol.get(sym)
        kind = "bse" if ticker.endswith(".BO") else "sme" if ticker.endswith("-SM.NS") else "equity"
        out.append(_result(e, None) if e else
                   {"symbol": sym, "name": x.get("longname") or x.get("shortname") or sym, "isin": None,
                    "series": None, "kind": kind, "note": "found on Yahoo Finance"})
    if len(_yahoo_cache) > 200:
        _yahoo_cache.clear()
    _yahoo_cache[key] = (time.time(), out)
    return out


def search(q: str, limit: int = 10) -> list[dict]:
    raw = (q or "").strip()
    if re.fullmatch(r"[A-Za-z0-9&\-]+\.(NS|BO|ns|bo)", raw):
        raw = nse_symbol(raw)                            # pasted Yahoo ticker: BEL.NS, PUSHPA-SM.NS
    tokens = _words(raw)
    if not tokens:
        return []
    qn, qc, qc_raw = " ".join(tokens), "".join(tokens), _compact(raw)
    idx = _get_index(check=True)
    hits = []
    for e in idx.entries:
        s = _score(e, tokens, qn, qc_raw, qc)
        if s:
            hits.append((s[0], e.order, len(e.name), e.symbol, s[1], e))
    if not hits:
        hits = _fuzzy(idx, tokens)
    hits.sort(key=lambda h: h[:4])
    out = [_result(e, note) for *_, note, e in hits[:limit]]
    if not out and len(qc) >= 3:
        out = _yahoo_search(raw, limit, idx)
    return out
