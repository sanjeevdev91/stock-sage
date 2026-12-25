"""
Minimal client for NSE India's public website APIs (free, no key).

NSE expects browser-like headers and the cookies its homepage sets, so the
session "warms up" on the homepage first and again whenever a call is refused.
Calls are throttled (~1/s) to stay polite. Everything degrades gracefully:
callers get [] / {} and the health record says why.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from stocksage.config import config
from stocksage.timeutil import iso

log = logging.getLogger(__name__)

BASE = "https://www.nseindia.com"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


class NSEClient:
    def __init__(self) -> None:
        self._session: requests.Session | None = None
        self._warmed_at = 0.0
        self._last_call = 0.0
        self._lock = threading.Lock()
        self.health = {"ok": None, "last_error": None, "last_success": None}

    def _warm(self, force: bool = False) -> None:
        if self._session and not force and time.time() - self._warmed_at < 600:
            return
        s = requests.Session()
        s.headers.update(HEADERS)
        s.get(BASE + "/", timeout=15)
        self._session, self._warmed_at = s, time.time()

    def get(self, path: str, params: dict | None = None):
        if not config.nse_fetch:  # this host is blocked by NSE: the nse_feed job brings the data in
            self.health.update(ok=None, last_error=OFF_NOTE)
            return None
        with self._lock:
            for attempt in range(3):
                try:
                    self._warm(force=attempt > 0)
                    wait = 1.0 - (time.time() - self._last_call)
                    if wait > 0:
                        time.sleep(wait)
                    self._last_call = time.time()
                    resp = self._session.get(BASE + path, params=params, timeout=20)
                    if resp.status_code in (401, 403):
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    self.health.update(ok=True, last_success=iso())
                    return data
                except (requests.RequestException, ValueError) as e:
                    err = f"{type(e).__name__}: {e}"[:200]
                    if attempt == 2:
                        self.health.update(ok=False, last_error=err)
                        log.warning("NSE %s failed: %s", path, err)
                    time.sleep(1.5 * (attempt + 1))
            self.health.update(ok=False, last_error=f"{path}: refused (403)")
            return None


OFF_NOTE = "not fetched on this host (NSE_FETCH=false): the nse_feed job on GitHub Actions brings NSE data in"
_client = NSEClient()


def health() -> dict:
    return dict(_client.health)


def _d(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def announcements(symbol: str, days: int = 3) -> list[dict]:
    today = date.today()
    data = _client.get("/api/corporate-announcements", {
        "index": "equities", "symbol": symbol,
        "from_date": _d(today - timedelta(days=days)), "to_date": _d(today),
    })
    return data if isinstance(data, list) else []


def insider_trades(symbol: str, days: int = 10) -> list[dict]:
    today = date.today()
    data = _client.get("/api/corporates-pit", {
        "index": "equities", "symbol": symbol,
        "from_date": _d(today - timedelta(days=days)), "to_date": _d(today),
    })
    return (data or {}).get("data", []) if isinstance(data, dict) else []


def large_deals() -> dict:
    data = _client.get("/api/snapshot-capital-market-largedeal")
    return data if isinstance(data, dict) else {}


def historical_deals(kind: str, symbol: str, start: date, end: date) -> list[dict]:
    """Past bulk or block deals in one stock (kind: 'bulk_deals' | 'block_deals'), oldest data first.

    The endpoint returns at most ~70 rows per request, so it is queried per stock.
    """
    data = _client.get("/api/historicalOR/bulk-block-short-deals",
                       {"optionType": kind, "symbol": symbol, "from": _d(start), "to": _d(end)})
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def fii_dii() -> list[dict]:
    data = _client.get("/api/fiidiiTradeReact")
    return data if isinstance(data, list) else []


def trading_holidays() -> dict[date, str]:
    """NSE equity-market trading holidays, {date: name}, for this year and next (NSE publishes the next
    year's list in December, so late-December reports already know January's holidays)."""
    from stocksage.timeutil import ist_today
    year = ist_today().year
    out: dict[date, str] = {}
    for params in ({"type": "trading"}, {"type": "trading", "year": str(year + 1)}):
        data = _client.get("/api/holiday-master", params)
        for row in (data or {}).get("CM", []) if isinstance(data, dict) else []:
            try:
                out[datetime.strptime(row["tradingDate"], "%d-%b-%Y").date()] = str(row.get("description") or "").strip()
            except (KeyError, ValueError):
                continue
    return out


_BUNDLED = Path(__file__).with_name("nse_holidays.json")


def bundled_holidays() -> dict[date, str]:
    """The holiday list shipped with the code (nse_holidays.json), for hosts that NSE blocks."""
    try:
        rows = json.loads(_BUNDLED.read_text(encoding="utf-8")).get("holidays", {})
        return {date.fromisoformat(d): n for d, n in rows.items()}
    except (OSError, ValueError) as e:
        log.warning("Bundled holiday list unreadable: %s", e)
        return {}


ARCHIVE_LISTS = {
    "equity": "https://archives.nseindia.com/content/equities/EQUITY_L.csv",               # main board
    "sme": "https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv",    # NSE Emerge (SME)
    "etf": "https://archives.nseindia.com/content/equities/eq_etfseclist.csv",
    "symbol_changes": "https://archives.nseindia.com/content/equities/symbolchange.csv",  # ZOMATO → ETERNAL
    "name_changes": "https://archives.nseindia.com/content/equities/namechange.csv",
}


def archive_csv(kind: str) -> str | None:
    """One of NSE's public CSV lists (see ARCHIVE_LISTS) as text, or None."""
    if not config.nse_fetch:
        return None
    try:
        resp = requests.get(ARCHIVE_LISTS[kind], headers=HEADERS, timeout=30)
        resp.raise_for_status()
        return resp.content.decode("utf-8-sig", errors="replace")
    except requests.RequestException as e:
        log.warning("NSE %s list download failed: %s", kind, e)
        return None


def equity_master_csv() -> str | None:
    """NSE's full list of listed equities (symbol, name, ISIN…) as CSV text."""
    return archive_csv("equity")


# ─────────────────────────────────────────────────────────────────────────────
# IPOs (main board and NSE Emerge / SME)
# ─────────────────────────────────────────────────────────────────────────────

ARCHIVE_HOSTS = ("https://nsearchives.nseindia.com/", "https://archives.nseindia.com/")


def ipo_current() -> list[dict]:
    """Main-board IPOs open for bidding now, with the total subscription so far."""
    data = _client.get("/api/ipo-current-issue")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def ipo_upcoming() -> list[dict]:
    data = _client.get("/api/all-upcoming-issues", {"category": "ipo"})
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def ipo_past() -> list[dict]:
    """Every issue NSE has run, newest first — including closed (and SME) IPOs not listed yet."""
    data = _client.get("/api/public-past-issues")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def ipo_detail(symbol: str, series: str = "EQ") -> dict:
    """Issue information, category-wise subscription and bid book for one IPO (series EQ | SME)."""
    data = _client.get("/api/ipo-detail", {"symbol": symbol, "series": series})
    return data if isinstance(data, dict) else {}


def archive_file(url: str, max_bytes: int = 60 * 1024 * 1024) -> bytes | None:
    """Download one file from NSE's document archive (e.g. an IPO's offer document zip), in memory."""
    if not url.startswith(ARCHIVE_HOSTS):
        raise ValueError("Not an NSE archive link")
    if not config.nse_fetch:
        return None
    try:
        with requests.get(url, headers=HEADERS, timeout=60, stream=True) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            for chunk in resp.iter_content(256 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    log.warning("NSE archive file too large, skipped: %s", url)
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except requests.RequestException as e:
        log.warning("NSE archive download failed (%s): %s", url, e)
        return None
