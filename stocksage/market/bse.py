"""
Minimal client for BSE India's public website API (free, no key).

Used for companies listed only on BSE: the list of active scrips (for search)
and corporate announcements (for the event feed). Calls are throttled (~1/s)
and degrade gracefully: callers get [] and the health record says why.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

import requests

from stocksage.timeutil import iso, now_ist

log = logging.getLogger(__name__)

API = "https://api.bseindia.com/BseIndiaAPI/api"
ATTACHMENT_URL = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/{}"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

health = {"ok": None, "last_error": None, "last_success": None}
_lock = threading.Lock()
_last_call = 0.0


def _get(path: str, params: dict, timeout: float = 30):
    global _last_call
    with _lock:
        wait = 1.0 - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
    try:
        resp = requests.get(f"{API}/{path}", params=params, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        health.update(ok=False, last_error=f"{path}: {e}"[:200])
        raise
    health.update(ok=True, last_success=iso())
    return data


def scrip_list() -> list[dict]:
    """Every active BSE equity: SCRIP_CD (500325), scrip_id (RELIANCE), Issuer_Name, ISIN_NUMBER, GROUP…"""
    try:
        data = _get("ListofScripData/w", {"Group": "", "Scripcode": "", "industry": "", "segment": "Equity",
                                          "status": "Active"}, timeout=90)
    except (requests.RequestException, ValueError) as e:
        log.warning("BSE scrip list download failed: %s", e)
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def announcements(code: str, days: int = 2) -> list[dict]:
    """Corporate announcements for one BSE scrip code over the last `days` days (newest first)."""
    today = now_ist().date()
    params = {"pageno": 1, "strCat": -1, "strPrevDate": (today - timedelta(days=days)).strftime("%Y%m%d"),
              "strScrip": code, "strSearch": "P", "strToDate": today.strftime("%Y%m%d"), "strType": "C",
              "subcategory": -1}
    try:
        data = _get("AnnSubCategoryGetData/w", params)
    except (requests.RequestException, ValueError) as e:
        log.warning("BSE announcements for %s failed: %s", code, e)
        return []
    rows = data.get("Table") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
