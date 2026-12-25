"""
Indian mutual funds, from two free public sources (no key):

- AMFI's daily NAV file (portal.amfiindia.com/spages/NAVAll.txt): every scheme
  with its AMFI category, fund house and latest NAV. Downloaded at most once a
  day, kept in memory and in data/cache (about 1.5 MB, ~14,500 schemes), and
  searched in memory, so it never adds rows to the database.
- mfapi.in: a scheme's full daily NAV history, for the risk analysis.

A fund holding is stored in the portfolio as "MF:<AMFI scheme code>", e.g.
MF:122639 for Parag Parikh Flexi Cap Fund - Direct - Growth. Its AMFI category
decides its asset class (equity / debt / hybrid / gold), its size class
(large / mid / small / multi cap) and how much of it counts as equity.
"""

from __future__ import annotations

import gzip
import logging
import re
import threading
import time
from datetime import datetime

import pandas as pd
import requests

from stocksage.config import config

log = logging.getLogger(__name__)

NAV_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"
HISTORY_URL = "https://api.mfapi.in/mf/{code}"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StockSage/2; personal portfolio tool)"}
PREFIX = "MF:"
MAX_AGE = 20 * 3600          # refresh the scheme list about once a day
HISTORY_TTL = 6 * 3600

_lock = threading.Lock()
_funds: dict[int, dict] = {}
_loaded_at = 0.0
_history: dict[int, tuple[float, pd.Series]] = {}


def is_fund(symbol: str | None) -> bool:
    return bool(symbol) and str(symbol).upper().startswith(PREFIX)


def code_of(symbol: str) -> int | None:
    m = re.fullmatch(r"MF:(\d{3,7})", str(symbol).strip().upper())
    return int(m.group(1)) if m else None


def symbol_for(code: int | str) -> str:
    return f"{PREFIX}{int(code)}"


# ─────────────────────────────────────────────────────────────────────────────
# The AMFI scheme list
# ─────────────────────────────────────────────────────────────────────────────

def _cache_file():
    return config.data_dir / "cache" / "amfi_navall.txt.gz"


def parse_navall(text: str) -> dict[int, dict]:
    """
    AMFI's NAVAll.txt → {scheme code: fund}. Lines are either a category header
    ("Open Ended Schemes(Equity Scheme - Flexi Cap Fund)"), a fund-house name,
    or a scheme: code;ISIN;ISIN;name;[plan;option;]NAV;date (6 or 8 fields).
    """
    funds: dict[int, dict] = {}
    category, amc, kind = "", "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("Scheme Code"):
            continue
        if ";" not in line:
            m = re.match(r"(Open Ended|Close Ended|Interval Fund) Schemes?\s*\((.*)\)\s*$", line)
            if m:
                kind, category = m.group(1), m.group(2).strip()
            else:
                amc = line
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) == 8:
            code, isin1, isin2, name, plan, option, nav, day = parts
        elif len(parts) == 6:
            code, isin1, isin2, name, nav, day = parts
            plan = option = ""
        else:
            continue
        try:
            code_i = int(code)
        except ValueError:
            continue
        try:
            nav_f = float(nav)
        except ValueError:
            nav_f = None
        try:
            nav_date = datetime.strptime(day, "%d-%b-%Y").date().isoformat()
        except ValueError:
            nav_date = None
        extra = [x for x in (plan, option) if x and x != "-" and x.lower() not in name.lower()]
        full = " - ".join([name, *extra])
        funds[code_i] = {
            "code": code_i, "symbol": symbol_for(code_i), "name": full or name, "scheme": name,
            "plan": plan, "option": option, "amc": amc, "category": category,
            "isin": next((i for i in (isin1, isin2) if i and i != "-"), None),
            "nav": nav_f, "nav_date": nav_date,
            "closed_end": kind != "Open Ended",
        }
        funds[code_i]["words"] = _words(f"{funds[code_i]['name']} {amc}")
    return funds


def _download() -> str | None:
    try:
        resp = requests.get(NAV_URL, headers=HEADERS, timeout=40)
        resp.raise_for_status()
        try:
            return resp.content.decode("utf-8")
        except UnicodeDecodeError:
            return resp.content.decode("cp1252", errors="replace")  # AMFI's file is usually Windows-1252
    except requests.RequestException as e:
        log.warning("AMFI NAV list download failed: %s", e)
        return None


def _load(force: bool = False) -> dict[int, dict]:
    """The scheme list: memory → today's cached file → a fresh download (→ an older file)."""
    global _funds, _loaded_at
    with _lock:
        if _funds and not force and time.time() - _loaded_at < MAX_AGE:
            return _funds
        path = _cache_file()
        text = None
        fresh = path.exists() and time.time() - path.stat().st_mtime < MAX_AGE
        if fresh and not force:
            text = gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace")
        if text is None:
            text = _download()
            if text and text.count(";") > 5000:  # a real list, not an error page
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(gzip.compress(text.encode("utf-8")))
                except OSError as e:
                    log.debug("AMFI cache not written: %s", e)
            elif path.exists():  # offline: an older list is better than none
                text = gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace")
        parsed = parse_navall(text) if text else {}
        if parsed:
            _funds, _loaded_at = parsed, time.time()
        return _funds


def get(code_or_symbol) -> dict | None:
    code = code_or_symbol if isinstance(code_or_symbol, int) else code_of(code_or_symbol)
    if code is None:
        return None
    fund = _load().get(code)
    return {**fund, **classify(fund)} if fund else None


def _words(text: str) -> list[str]:
    t = re.sub(r"['’`]", "", (text or "").upper().replace("&", " AND "))
    return [w for w in re.split(r"[^A-Z0-9]+", t) if w and w not in {"FUND", "THE", "AND", "OF", "PLAN", "OPTION", "MF"}]


def search(q: str, limit: int = 10) -> list[dict]:
    """Funds whose name has every word of the query (direct growth plans first)."""
    raw = (q or "").strip()
    if re.fullmatch(r"(?i)(MF:)?\d{5,7}", raw):
        f = get(int(raw.split(":")[-1]))
        return [_result(f)] if f else []
    tokens = _words(raw)
    if not tokens:
        return []
    hits = []
    for f in _load().values():
        if f["closed_end"]:
            continue
        words = f["words"]
        if all(any(w.startswith(t) for w in words) for t in tokens):
            plan = f"{f['plan']} {f['name']}".lower()
            option = f"{f['option']} {f['name']}".lower()
            rank = (0 if "direct" in plan else 1) + (0 if "growth" in option else 2)
            hits.append((rank, len(f["name"]), f["name"], f))
    hits.sort(key=lambda h: h[:3])
    return [_result({**f, **classify(f)}) for *_, f in hits[:limit]]


def _result(f: dict) -> dict:
    return {"symbol": f["symbol"], "name": f["name"], "kind": "fund", "category": f["category"],
            "amc": f["amc"], "nav": f["nav"], "nav_date": f["nav_date"], "asset_class": f.get("asset_class"),
            "exchange": "AMFI", "group": "fund"}


# ─────────────────────────────────────────────────────────────────────────────
# Category → asset class, size class, equity share
# ─────────────────────────────────────────────────────────────────────────────

HYBRID_EQUITY = [  # rough equity share of each hybrid category (SEBI ranges, mid-points)
    ("conservative hybrid", 0.2), ("equity savings", 0.35), ("arbitrage", 0.0),
    ("balanced advantage", 0.6), ("dynamic asset", 0.6), ("balanced hybrid", 0.5),
    ("multi asset", 0.5), ("aggressive hybrid", 0.75),
]


def classify(f: dict) -> dict:
    """{asset_class, cap_class, equity_share, label} for one fund."""
    cat = (f.get("category") or "").lower()
    name = (f.get("name") or "").lower()
    both = f"{cat} {name}"
    label = (f.get("category") or "Mutual fund").split(" - ")[-1].strip() or "Mutual fund"

    def out(asset, cap, share):
        return {"asset_class": asset, "cap_class": cap, "equity_share": share, "label": label}

    if re.search(r"\b(gold|silver|precious metals?)\b", both) and "equity scheme" not in cat:
        return out("Gold", "Not equity", 0.0)   # gold / silver ETFs and their fund-of-funds
    if "arbitrage" in cat:
        return out("Debt", "Not equity", 0.0)   # hedged: behaves like a short-term debt fund
    if "hybrid" in cat or "asset allocation" in cat or "equity savings" in cat or "balanced" in cat:
        share = next((s for k, s in HYBRID_EQUITY if k in cat), 0.5)
        return out("Hybrid", "Multi cap", share)
    if re.search(r"debt|income|gilt|liquid|money market|overnight|fixed term|duration|bond|credit risk|"
                 r"floating|banking and psu|target maturity", cat) and "equity" not in cat:
        return out("Debt", "Not equity", 0.0)
    if "equity scheme" not in cat and re.search(
            r"\b(liquid|gilt|g-?sec|sdl|bond|money market|overnight|1d rate|crisil|ibx|psu debt|t-?bill|"
            r"debt|income|treasury|target maturity|corporate|floater)\b", name):
        return out("Debt", "Not equity", 0.0)   # debt index funds, ETFs and fund-of-funds
    # Equity from here on.
    if "overseas" in both or "international" in both or re.search(r"nasdaq|s&p 500|us equity|global", name):
        return out("Equity", "International", 1.0)
    if "large & mid" in cat or "large and mid" in cat:
        return out("Equity", "Large & mid cap", 1.0)
    for key, cap in (("large cap", "Large cap"), ("mid cap", "Mid cap"), ("small cap", "Small cap")):
        if key in cat:
            return out("Equity", cap, 1.0)
    if "index" in cat or "etf" in cat or "fof" in cat:
        if re.search(r"small ?cap|microcap", name):
            return out("Equity", "Small cap", 1.0)
        if re.search(r"mid ?cap|midsmall", name):
            return out("Equity", "Mid cap", 1.0)
        if re.search(r"nifty 50\b|nifty50|sensex|nifty 100\b|next 50|bank|top 100|bse 100", name):
            return out("Equity", "Large cap", 1.0)
    return out("Equity", "Multi cap", 1.0)  # flexi / multi cap, ELSS, focused, value, thematic…


# ─────────────────────────────────────────────────────────────────────────────
# NAV history (mfapi.in)
# ─────────────────────────────────────────────────────────────────────────────

def history(code: int) -> pd.Series:
    """Daily NAVs, oldest first, indexed by date (naive). Empty if unavailable."""
    hit = _history.get(code)
    if hit and time.time() - hit[0] < HISTORY_TTL:
        return hit[1]
    series = pd.Series(dtype=float)
    try:
        resp = requests.get(HISTORY_URL.format(code=int(code)), headers=HEADERS, timeout=30)
        resp.raise_for_status()
        data = resp.json().get("data") or []
        pts = {}
        for row in data:
            try:
                pts[datetime.strptime(row["date"], "%d-%m-%Y")] = float(row["nav"])
            except (KeyError, TypeError, ValueError):
                continue
        if pts:
            series = pd.Series(pts).sort_index()
            series = series[series > 0]
    except (requests.RequestException, ValueError) as e:
        log.warning("NAV history for scheme %s failed: %s", code, e)
        if hit:
            return hit[1]
    _history[code] = (time.time(), series)
    if len(_history) > 60:
        for k in sorted(_history, key=lambda k: _history[k][0])[:20]:
            _history.pop(k, None)
    return series


def latest_nav(code: int) -> tuple[float | None, str | None]:
    """The newest NAV and its date, from AMFI's list or the history, whichever is newer."""
    f = _load().get(code) or {}
    nav, day = f.get("nav"), f.get("nav_date")
    hist = history(code)
    if len(hist):
        h_day = hist.index[-1].date().isoformat()
        if not day or h_day > day:
            nav, day = float(hist.iloc[-1]), h_day
    return nav, day
