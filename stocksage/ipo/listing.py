"""
IPO list and issue details from NSE (main board and NSE Emerge / SME).

NSE has no single "all IPOs" feed, so three are merged:
  ipo-current-issue    main-board IPOs open now, with total subscription
  all-upcoming-issues  IPOs announced but not open yet (main board and SME)
  public-past-issues   every issue NSE has run, including ones that closed but
                       have not listed yet, and SME IPOs
Status (upcoming / open / closed / listed) is worked out from the dates each
time it is read, so the page is right on any day without a refresh.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from stocksage import db, settings
from stocksage.market import nse
from stocksage.timeutil import ago, is_trading_day, iso, ist_today, now_ist, parse_iso

log = logging.getLogger(__name__)

KEEP_DAYS = 30          # show IPOs that closed in the last month
DELETE_DAYS = 120       # forget them after this
REFRESH_MINUTES = 30
CLOSE_HOUR = 17         # bidding ends at 5 pm IST on the last day
KINDS = {"Equity": "mainboard", "EQ": "mainboard", "SME": "sme"}
ORDER = {"open": 0, "upcoming": 1, "closed": 2, "listed": 3}

_refresh_lock = threading.Lock()
_last_refresh = 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Parsing helpers
# ─────────────────────────────────────────────────────────────────────────────

def _date(value) -> str | None:
    """'24-Dec-2026' / '24-DEC-2026' / '2026-12-24 00:00:00' → '2026-12-24'."""
    v = (value or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(v.title() if "%b" in fmt else v, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _num(value) -> float | None:
    try:
        v = float(str(value).replace(",", "").strip())
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _prices(text: str | None) -> tuple[float | None, float | None]:
    """'Rs.129 to Rs.136' → (129, 136); 'Rs.81' → (81, 81)."""
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", (text or "").replace(",", ""))]
    if not nums:
        return None, None
    return min(nums[:2]), max(nums[:2])


def _band(lo: float | None, hi: float | None) -> str | None:
    if lo is None:
        return None
    f = lambda v: f"₹{v:,.0f}" if v == int(v) else f"₹{v:,.2f}"  # noqa: E731
    return f(lo) if lo == hi else f"{f(lo)} – {f(hi)}"


def _issue_type(text: str | None) -> str | None:
    t = (text or "").lower()
    fresh, ofs = "fresh" in t, "offer for sale" in t
    return "Fresh issue + OFS" if fresh and ofs else "Offer for sale" if ofs else "Fresh issue" if fresh else None


def status(row: dict, now: datetime | None = None) -> str:
    """upcoming | open | closed (allotment / awaiting listing) | listed."""
    now = now or now_ist()
    today = now.date().isoformat()
    start, end, listing = row.get("start_date"), row.get("end_date"), row.get("listing_date")
    if listing and listing <= today:
        return "listed"
    if start and today < start:
        return "upcoming"
    if end and (today < end or (today == end and now.hour < CLOSE_HOUR)):
        return "open"
    return "closed"


def _done(row: dict) -> bool:
    """Listed, or bidding ended long ago and the feed never gave a listing date."""
    st = status(row)
    old = (ist_today() - timedelta(days=10)).isoformat()
    return st == "listed" or (st == "closed" and (row.get("end_date") or "") < old)


def _finished(row: dict) -> str:
    return row.get("listing_date") or row.get("end_date") or ""


def keep_count() -> int:
    """Listed IPOs kept (Settings → Monitoring → entries kept); open, upcoming and closed ones always stay."""
    return int(settings.get("storage.keep_entries"))


def trim(keep: int | None = None) -> int:
    """Forget all but the newest `keep` listed IPOs, and drop the RHP text of listed ones."""
    keep = keep_count() if keep is None else keep
    done = sorted((r for r in db.query("SELECT symbol, start_date, end_date, listing_date FROM ipos") if _done(r)),
                  key=_finished, reverse=True)
    deleted = 0
    for r in done[keep:]:
        deleted += db.execute("DELETE FROM ipos WHERE symbol = ?", (r["symbol"],))
    for r in done[:keep]:  # the offer document matters only until the shares list
        db.execute("UPDATE ipos SET prospectus = NULL WHERE symbol = ? AND prospectus IS NOT NULL", (r["symbol"],))
    return deleted


def expected_listing(end_date: str | None) -> str | None:
    """SEBI's T+3 timeline: shares list on the third working day after bidding closes."""
    if not end_date:
        return None
    d, left = date.fromisoformat(end_date), 3
    while left:
        d += timedelta(days=1)
        left -= is_trading_day(d)
    return d.isoformat()


def nse_series(row: dict) -> str:
    return "SME" if row.get("kind") == "sme" else "EQ"


def yahoo_ticker(row: dict) -> str:
    return f"{row['symbol']}-SM.NS" if row.get("kind") == "sme" else f"{row['symbol']}.NS"


# ─────────────────────────────────────────────────────────────────────────────
# List refresh
# ─────────────────────────────────────────────────────────────────────────────

def _from_feed(r: dict, kind_key: str) -> dict | None:
    kind = KINDS.get((r.get(kind_key) or "").strip())
    symbol = (r.get("symbol") or "").strip().upper()
    if not kind or not symbol:
        return None
    lo, hi = _prices(r.get("priceRange") or r.get("issuePrice"))
    final = _num(r.get("issuePrice")) if r.get("priceRange") else None
    return {
        "symbol": symbol,
        "name": (r.get("companyName") or r.get("company") or symbol).strip(),
        "kind": kind,
        "start_date": _date(r.get("ipoStartDate") or r.get("issueStartDate")),
        "end_date": _date(r.get("ipoEndDate") or r.get("issueEndDate")),
        "listing_date": _date(r.get("listingDate")),
        "price_band": _band(lo, hi), "price_low": lo, "price_high": hi,
        "issue_price": final,
        "issue_type": _issue_type(r.get("issueType")),
    }


def fetch_list() -> dict[str, dict]:
    """Merge NSE's three IPO feeds → {symbol: row}. Later feeds fill gaps, never blank a value."""
    rows: dict[str, dict] = {}
    cutoff = (ist_today() - timedelta(days=KEEP_DAYS)).isoformat()

    def add(row: dict | None, subscription: float | None = None) -> None:
        if not row or (row["end_date"] and row["end_date"] < cutoff):
            return
        cur = rows.setdefault(row["symbol"], row)
        if cur is not row:
            for k, v in row.items():
                if v is not None and cur.get(k) is None:
                    cur[k] = v
        if subscription is not None:
            cur["subscription"] = subscription

    for r in nse.ipo_current():
        # noOfTotalMeantcons = NSE + BSE bids together (noOfTime is NSE only)
        add(_from_feed(r, "segment") or _from_feed({**r, "segment": r.get("series")}, "segment"),
            _num(r.get("noOfTotalMeantcons")) or _num(r.get("noOfTime")))
    for r in nse.ipo_upcoming():
        add(_from_feed(r, "series"))
    for r in nse.ipo_past()[:250]:  # newest first; 250 covers well over a month
        add(_from_feed(r, "securityType"))
    # Of the IPOs already listed, keep only the newest few (the rest would be trimmed anyway).
    for r in sorted((r for r in rows.values() if _done(r)), key=_finished, reverse=True)[keep_count():]:
        rows.pop(r["symbol"], None)
    return rows


def refresh_list() -> int:
    """Store NSE's current IPO list (fast: three calls). Returns how many IPOs it holds."""
    global _last_refresh
    found = fetch_list()
    if not found:
        return 0
    now = iso()
    for row in found.values():  # a blank in the feed never wipes a value seen earlier
        db.upsert("ipos", {**{k: v for k, v in row.items() if v is not None}, "updated_at": now}, "symbol")
    db.execute("DELETE FROM ipos WHERE end_date < ?", ((ist_today() - timedelta(days=DELETE_DAYS)).isoformat(),))
    trim()
    _last_refresh = time.time()
    return len(found)


def refresh(force: bool = False) -> dict:
    """List, then issue details and listing returns (at most every REFRESH_MINUTES unless forced)."""
    if not _refresh_lock.acquire(blocking=False):
        return {"skipped": "already refreshing"}
    try:
        if not force and not is_stale():
            return {"skipped": "fresh"}
        n = refresh_list()
        if not n:
            return {"error": "NSE returned no IPO data"}
        return {"ipos": n, "details": refresh_details(), "listing": refresh_listing_returns()}
    finally:
        _refresh_lock.release()


def refreshing() -> bool:
    return _refresh_lock.locked()


def is_stale() -> bool:
    return time.time() - _last_refresh > REFRESH_MINUTES * 60


# ─────────────────────────────────────────────────────────────────────────────
# Issue details and subscription
# ─────────────────────────────────────────────────────────────────────────────

INFO_FIELDS = {
    "issue size": "issue_size_text", "issue type": "book_type", "price range": "price_range_text",
    "face value": "face_value", "bid lot": "lot", "lot size": "lot", "minimum order quantity": "lot",
    "book running lead managers": "lead_managers", "name of the registrar": "registrar",
    "red herring prospectus": "rhp_url", "maximum subscription amount for retail investor": "retail_max",
}


def _category(name: str) -> str | None:
    n = name.lower()
    if "qualified institutional" in n:
        return "qib"
    if "non institutional" in n:
        return "bnii" if "ten lakh rupees)" in n and "upto" not in n else "snii" if "two lakh" in n else "nii"
    if "retail" in n or n.startswith("individual investors"):
        return "retail"
    if "employee" in n:
        return "employee"
    if "shareholder" in n:
        return "shareholder"
    if n.strip() == "total":
        return "total"
    return None


def parse_subscription(detail: dict) -> dict:
    """Times subscribed per category (NSE + BSE where NSE gives it). Empty if bidding hasn't started."""
    for block, ratio_key in (("activeCat", "noOfTotalMeant"), ("bidDetails", "noOfTime")):
        src = detail.get(block)
        rows = src.get("dataList") if isinstance(src, dict) else src
        out: dict = {}
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            key, times = _category(r.get("category") or ""), _num(r.get(ratio_key))
            if key and times is not None and key not in out:
                out[key] = round(times, 2)
        if out.get("total"):
            if isinstance(src, dict) and src.get("updateTime"):
                out["as_of"] = re.sub(r"^\D+", "", src["updateTime"]).strip()
            return out
    # SME issues don't publish a category split: the bid book still gives the total.
    for block in ("demandGraphALL", "demandGraph"):
        graph = detail.get(block)
        total = _num(graph.get("noOfTimesIssueSubscribed")) if isinstance(graph, dict) else None
        if total:
            return {"total": round(total, 2), "as_of": re.sub(r"^\D+|\s*IST$", "", graph.get("timestamp") or "").strip()}
    return {}


def parse_info(detail: dict) -> dict:
    out: dict = {}
    for r in (detail.get("issueInfo") or {}).get("dataList", []):
        title = re.sub(r"\s+", " ", (r.get("title") or "")).strip().lower()
        key = INFO_FIELDS.get(title)
        value = (r.get("value") or "").strip().strip('"').strip()
        if key and value and key not in out:
            out[key] = value
    text = out.get("issue_size_text", "")
    # NSE states each part either in shares ("Fresh Issue of up to 90,00,000 Equity Shares")
    # or in rupees ("Offer for sale aggregating up to Rs. 22,095 million").
    for key, head in (("fresh", r"fresh\s+issue"), ("ofs", r"offer\s+(?:for|of)\s+sale")):
        m = re.search(head + r"\s+(?:of\s+)?(?:up\s*to\s+)?([\d,]+)\s+equity", text, re.I)
        if m:
            out[f"{key}_shares"] = int(m.group(1).replace(",", ""))
            continue
        m = re.search(head + r"\s+(?:of\s+)?aggregating\s+(?:up\s*to\s+)?(?:Rs\.?|₹|INR)\s*([\d,]+(?:\.\d+)?)\s*"
                      r"(million|billion|crores?|lakhs?)", text, re.I)
        if m:
            amount = float(m.group(1).replace(",", ""))
            unit = m.group(2).lower().rstrip("s")
            out[f"{key}_cr"] = round(amount * {"million": 0.1, "billion": 100, "crore": 1, "lakh": 0.01}[unit], 2)
    lot = re.search(r"\d[\d,]*", out.get("lot", ""))
    out["lot"] = int(lot.group().replace(",", "")) if lot else None
    return out


def refresh_detail(row: dict) -> dict:
    """Fetch one IPO's issue information + subscription and store it. Returns the details dict."""
    detail = nse.ipo_detail(row["symbol"], nse_series(row))
    if not detail:
        return db.loads(row.get("details"), {}) or {}
    details = {**(db.loads(row.get("details"), {}) or {}), **parse_info(detail)}
    sub = parse_subscription(detail)
    if sub:
        details["subscription"] = sub
    price = row.get("issue_price") or row.get("price_high")
    part = {k: details.get(f"{k}_cr") or ((details.get(f"{k}_shares") or 0) * (price or 0) / 1e7) for k in ("fresh", "ofs")}
    if part["fresh"] + part["ofs"] > 0:
        details["issue_size_cr"] = round(part["fresh"] + part["ofs"], 1)
        details["ofs_pct"] = round(part["ofs"] / (part["fresh"] + part["ofs"]) * 100)
    if details.get("lot") and price:
        details["min_investment"] = round(details["lot"] * price)
    fields = {"details": db.dumps(details), "details_at": iso()}
    if sub.get("total") is not None:
        fields["subscription"] = sub["total"]
    db.execute(f"UPDATE ipos SET {', '.join(f'{k} = ?' for k in fields)} WHERE symbol = ?",
               (*fields.values(), row["symbol"]))
    return details


def _needs_detail(row: dict) -> bool:
    st = status(row)
    at = parse_iso(row.get("details_at"))
    if st == "open" or not at:
        return True                         # subscription moves every hour
    if st == "closed" and row.get("end_date"):  # one more read after bidding ends, for the final numbers
        closed_at = datetime.fromisoformat(row["end_date"]).replace(hour=CLOSE_HOUR, tzinfo=now_ist().tzinfo)
        return at < closed_at + timedelta(hours=2)
    return st == "upcoming" and at < parse_iso(ago(hours=12))


def refresh_details(limit: int = 15) -> int:
    """Issue details for the IPOs that need them, open ones first (NSE allows ~1 call a second)."""
    rows = sorted((r for r in db.query("SELECT * FROM ipos") if _needs_detail(r)),
                  key=lambda r: (ORDER[status(r)], r.get("end_date") or ""))
    for row in rows[:limit]:
        try:
            refresh_detail(row)
        except Exception as e:
            log.warning("IPO detail %s failed: %s", row["symbol"], e)
    return min(len(rows), limit)


# ─────────────────────────────────────────────────────────────────────────────
# After listing: how did it do?
# ─────────────────────────────────────────────────────────────────────────────

def _listing_returns(row: dict) -> dict | None:
    import yfinance as yf  # imported lazily: heavy, and only needed here
    try:
        hist = yf.Ticker(yahoo_ticker(row)).history(start=row["listing_date"], auto_adjust=False)
    except Exception as e:
        log.debug("listing history %s failed: %s", row["symbol"], e)
        return None
    if hist is None or hist.empty:
        return None
    hist = hist[hist["Close"] > 0]  # Yahoo sometimes has a 0 row on day one
    if hist.empty:
        return None
    price = row.get("issue_price") or row.get("price_high")
    first, last = hist.iloc[0], hist.iloc[-1]
    # Small SME listings often come with Open = 0 on day one: fall back to that day's close.
    opened = float(first["Open"]) if float(first["Open"]) > 0 else float(first["Close"])
    pct = lambda v: round((float(v) / price - 1) * 100, 1) if price else None  # noqa: E731
    return {
        "listing_open": round(opened, 2), "listing_close": round(float(first["Close"]), 2),
        "last_close": round(float(last["Close"]), 2), "last_date": hist.index[-1].date().isoformat(),
        "gain_open_pct": pct(opened), "gain_close_pct": pct(first["Close"]), "gain_now_pct": pct(last["Close"]),
        "open_missing": float(first["Open"]) <= 0,  # "listing gain" then uses the day-one close
        "at": iso(),
    }


def listing_stale(row: dict) -> bool:
    """Listed, and its listing-day / current return is missing or older than 6 hours."""
    if not row.get("listing_date") or row["listing_date"] > ist_today().isoformat():
        return False
    at = parse_iso(((db.loads(row.get("details"), {}) or {}).get("listing") or {}).get("at"))
    return not at or at < parse_iso(ago(hours=6))


_listing_lock = threading.Lock()


def refresh_listing_returns_once() -> int:
    """refresh_listing_returns, unless it is already running (several page views at once)."""
    if not _listing_lock.acquire(blocking=False):
        return 0
    try:
        return refresh_listing_returns()
    finally:
        _listing_lock.release()


def refresh_listing_returns() -> int:
    """Listing-day and current return vs the issue price for recently listed IPOs (refreshed every 6 h)."""
    today = ist_today().isoformat()
    todo = []
    for r in db.query("SELECT * FROM ipos WHERE listing_date IS NOT NULL AND listing_date <= ?", (today,)):
        listing = (db.loads(r.get("details"), {}) or {}).get("listing") or {}
        at = parse_iso(listing.get("at"))
        if not at or at < parse_iso(ago(hours=6)):
            todo.append(r)
    if not todo:
        return 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_listing_returns, todo))
    done = 0
    for row, ret in zip(todo, results):
        if ret:
            details = db.loads(row.get("details"), {}) or {}
            details["listing"] = ret
            db.execute("UPDATE ipos SET details = ? WHERE symbol = ?", (db.dumps(details), row["symbol"]))
            done += 1
    return done


# ─────────────────────────────────────────────────────────────────────────────
# Read side
# ─────────────────────────────────────────────────────────────────────────────



def public(row: dict, full: bool = False) -> dict:
    details = db.loads(row.get("details"), {}) or {}
    analysis = db.loads(row.get("analysis"), None)
    out = {
        "symbol": row["symbol"], "name": row["name"], "kind": row["kind"], "status": status(row),
        "start_date": row.get("start_date"), "end_date": row.get("end_date"), "listing_date": row.get("listing_date"),
        "expected_listing": None if row.get("listing_date") else expected_listing(row.get("end_date")),
        "price_band": row.get("price_band"), "price_high": row.get("price_high"), "issue_price": row.get("issue_price"),
        "issue_type": row.get("issue_type"), "subscription": row.get("subscription"),
        "categories": details.get("subscription") or {},
        "lot": details.get("lot"), "min_investment": details.get("min_investment"),
        "issue_size_cr": details.get("issue_size_cr"), "ofs_pct": details.get("ofs_pct"),
        "listing": details.get("listing"),
        "gmp": _gmp_summary(details.get("gmp"), row),
        "analysis_status": row.get("analysis_status"), "analysis_at": row.get("analysis_at"),
        "verdict": {k: analysis.get(k) for k in ("verdict", "horizon", "confidence", "one_liner")} if analysis else None,
    }
    if full:
        prospectus = db.loads(row.get("prospectus"), {}) or {}
        out.update(details=details, analysis=analysis, analysis_progress=row.get("analysis_progress"),
                   analysis_error=row.get("analysis_error"), details_at=row.get("details_at"),
                   prospectus={"pages": prospectus.get("pages"), "error": prospectus.get("error"),
                               "sections": {k: v.get("page") for k, v in (prospectus.get("sections") or {}).items()}})
    return out


def _gmp_summary(g: dict | None, row: dict) -> dict | None:
    """The GMP as the website shows it, with the estimated listing price."""
    if not g:
        return None
    price = row.get("issue_price") or row.get("price_high")
    out = {k: g.get(k) for k in ("rs", "pct", "headline", "published_at", "checked_at", "weak")}
    if out["rs"] is None and out["pct"] is not None and price:
        out["rs"] = round(price * out["pct"] / 100, 1)
    out["est_listing"] = round(price + out["rs"], 2) if price and out["rs"] is not None else None
    out["history"] = [{k: h.get(k) for k in ("rs", "pct", "published_at", "headline")} for h in g.get("history") or []]
    return out


def _day(d: str | None) -> int:
    try:
        return date.fromisoformat(d).toordinal() if d else 0
    except ValueError:
        return 0


def list_all() -> list[dict]:
    """Open first (closing soonest on top), then upcoming, then closed and listed (newest on top)."""
    rows = [public(r) for r in db.query("SELECT * FROM ipos")]
    rows.sort(key=lambda r: (ORDER[r["status"]],
                             _day(r["end_date"]) if r["status"] in ("open", "upcoming")
                             else -_day(r["listing_date"] or r["end_date"])))
    return rows


def raw_all() -> list[dict]:
    return db.query("SELECT symbol, start_date, end_date, listing_date, details FROM ipos")


def get(symbol: str) -> dict | None:
    return db.one("SELECT * FROM ipos WHERE symbol = ?", (symbol.upper(),))
