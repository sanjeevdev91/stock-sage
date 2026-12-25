"""
Prices from Yahoo Finance via yfinance (free, no key).

- fetch_quotes / update_quotes: latest quote per symbol (stored in `quotes`)
- history: daily/weekly close history, batched, with a small in-memory cache
- chart: series for the stock chart on the website
- company_info: sector, market cap, revenue, business summary, valuation
"""

from __future__ import annotations

import logging
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from stocksage import db
from stocksage.market.symbols import yahoo_symbol
from stocksage.timeutil import is_todays_quote, iso, last_session_date

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

import yfinance as yf  # noqa: E402  (after warning filters)

from stocksage.config import config  # noqa: E402

log = logging.getLogger(__name__)

# yfinance keeps small caches (timezones, cookies) in the user's home folder by
# default. Keep them in the data folder instead: the home folder is read-only
# for the locked-down server user and inside the Docker image.
try:
    (config.data_dir / "cache").mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(config.data_dir / "cache" / "yfinance"))
except Exception as e:  # never fatal: yfinance works without its cache
    log.warning("yfinance cache folder not set: %s", e)

_cache: dict[tuple, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key: tuple, ttl: float, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _cache_lock:
        _cache[key] = (time.time(), value)
        if len(_cache) > 300:  # crude bound
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(k, None)
    return value


def _f(v):
    try:
        v = float(v)
        return None if v != v else v  # NaN → None
    except (TypeError, ValueError):
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Quotes
# ─────────────────────────────────────────────────────────────────────────────

def _quote_one(symbol: str) -> dict | None:
    try:
        fi = yf.Ticker(yahoo_symbol(symbol)).fast_info
        price = _f(fi.last_price)
        if price is None:
            return None
        prev = _f(fi.previous_close)
        return {
            "symbol": symbol,
            "price": round(price, 2),
            "prev_close": prev,
            "change_pct": round((price - prev) / prev * 100, 2) if prev else None,
            "day_high": _f(getattr(fi, "day_high", None)),
            "day_low": _f(getattr(fi, "day_low", None)),
            "volume": _f(getattr(fi, "last_volume", None)),
            "avg_volume": _f(getattr(fi, "ten_day_average_volume", None)),
            "year_high": _f(getattr(fi, "year_high", None)),
            "year_low": _f(getattr(fi, "year_low", None)),
            "market_cap": _f(getattr(fi, "market_cap", None)),
            "updated_at": iso(),
        }
    except Exception as e:
        log.debug("quote %s failed: %s", symbol, e)
        return None


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    if not symbols:
        return {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_quote_one, symbols))
    return {q["symbol"]: q for q in results if q}


def update_quotes(symbols: list[str]) -> dict[str, dict]:
    """Fetch and store. Returns the previous stored quotes too (for alert logic)."""
    quotes = fetch_quotes(symbols)
    for q in quotes.values():
        db.upsert("quotes", q, "symbol")
    return quotes


def for_display(q: dict | None, ts_key: str = "updated_at") -> dict | None:
    """
    A quote as the website and Telegram show it. Its "today" change is kept only
    when it really is today's move: on weekends, NSE holidays and before 09:15 on
    a trading day the change Yahoo reports is the previous session's, so it is
    cleared (and `day_live` is False) instead of being shown as today's.
    """
    if q is None:
        return None
    live = is_todays_quote(q.get(ts_key))
    q["day_live"] = live
    if not live:
        q["change_pct"] = None
    return q


def stored_quotes(symbols: list[str] | None = None) -> dict[str, dict]:
    if symbols is None:
        rows = db.query("SELECT * FROM quotes")
    else:
        if not symbols:
            return {}
        marks = ",".join("?" for _ in symbols)
        rows = db.query(f"SELECT * FROM quotes WHERE symbol IN ({marks})", symbols)
    return {r["symbol"]: r for r in rows}


# ─────────────────────────────────────────────────────────────────────────────
# History
# ─────────────────────────────────────────────────────────────────────────────

def _download(tickers: tuple[str, ...], period: str | None, start: str | None, end: str | None,
              interval: str) -> pd.DataFrame:
    df = yf.download(list(tickers), period=period, start=start, end=end, interval=interval,
                     auto_adjust=True, progress=False, threads=True, group_by="column")
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        close = df["Close"] if "Close" in df.columns.get_level_values(0) else df.xs("Close", axis=1, level=1)
    else:
        close = df[["Close"]].rename(columns={"Close": tickers[0]})
    close = close.copy()
    idx = pd.to_datetime(close.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None) if interval.endswith(("m", "h")) else idx.tz_localize(None)
    close.index = idx
    return close.dropna(how="all")


def history(yahoo_tickers: list[str], period: str | None = "1y", start: str | None = None,
            end: str | None = None, interval: str = "1d", ttl: float = 1800) -> pd.DataFrame:
    """Close prices: one column per Yahoo ticker, DatetimeIndex (naive)."""
    tickers = tuple(sorted(set(yahoo_tickers)))
    if not tickers:
        return pd.DataFrame()
    key = ("hist", tickers, period, start, end, interval)
    return _cached(key, ttl, lambda: _download(tickers, period, start, end, interval))


CHART_RANGES = {
    "1d": ("1d", "5m"), "5d": ("5d", "30m"), "1mo": ("1mo", "1d"),
    "6mo": ("6mo", "1d"), "1y": ("1y", "1d"), "5y": ("5y", "1wk"),
}


def chart(symbol: str, rng: str = "1d") -> dict:
    period, interval = CHART_RANGES.get(rng, CHART_RANGES["1d"])
    ticker = yahoo_symbol(symbol)
    df = history([ticker], period=period, interval=interval, ttl=120 if rng in ("1d", "5d") else 1800)
    if df.empty or ticker not in df.columns:
        return {"symbol": symbol, "range": rng, "points": []}
    s = df[ticker].dropna()
    fmt = "%H:%M" if rng == "1d" else ("%d %b %H:%M" if rng == "5d" else "%Y-%m-%d")
    points = [{"t": ts.strftime(fmt), "v": round(float(v), 2)} for ts, v in s.items()]
    q = stored_quotes([symbol]).get(symbol) or {}
    out = {"symbol": symbol, "range": rng, "points": points, "prev_close": q.get("prev_close")}
    if rng == "1d" and len(s):
        # On a holiday or before 09:15 the "1 day" chart is the last session's, not today's.
        day = s.index[-1].date()
        out["session_date"] = day.isoformat()
        out["live"] = day == last_session_date() and is_todays_quote(q.get("updated_at"))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Company info
# ─────────────────────────────────────────────────────────────────────────────

def company_info(symbol: str) -> dict:
    def load():
        try:
            info = yf.Ticker(yahoo_symbol(symbol)).info or {}
        except Exception as e:
            log.debug("info %s failed: %s", symbol, e)
            info = {}
        return {
            "name": info.get("longName") or info.get("shortName"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "summary": info.get("longBusinessSummary"),
            "market_cap": _f(info.get("marketCap")),
            "revenue": _f(info.get("totalRevenue")),
            "pe": _f(info.get("trailingPE")),
            "forward_pe": _f(info.get("forwardPE")),
            "pb": _f(info.get("priceToBook")),
            "ev_ebitda": _f(info.get("enterpriseToEbitda")),
            # Yahoo reports dividendYield in percent (5.24 = 5.24%); store a fraction.
            "dividend_yield": (_f(info.get("dividendYield")) or 0) / 100 or None,
            "beta": _f(info.get("beta")),
            "website": info.get("website"),
            "shares_outstanding": _f(info.get("sharesOutstanding")),
        }
    return _cached(("info", symbol), 6 * 3600, load)
