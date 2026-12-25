"""
User-tunable settings stored in SQLite and editable from the website.

Every key has a default and a validator, so the UI can only store sane values
and code can always call get("key") without worrying about missing rows.
"""

from __future__ import annotations

from typing import Any, Callable

from stocksage import db


def _num(lo: float, hi: float) -> Callable[[Any], float]:
    def check(v: Any) -> float:
        v = float(v)
        if not lo <= v <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return v
    return check


def _int(lo: int, hi: int) -> Callable[[Any], int]:
    def check(v: Any) -> int:
        f = float(v)
        if not f.is_integer():
            raise ValueError("must be a whole number")
        if not lo <= f <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return int(f)
    return check


def _bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.lower() in {"1", "true", "yes", "on"}
    return bool(v)


def _hhmm(v: Any) -> str:
    h, m = str(v).split(":")
    if not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
        raise ValueError("use HH:MM")
    return f"{int(h):02d}:{int(m):02d}"


def _choice(*options: str) -> Callable[[Any], str]:
    def check(v: Any) -> str:
        if v not in options:
            raise ValueError(f"must be one of {options}")
        return v
    return check


# key: (default, validator, description)
SCHEMA: dict[str, tuple[Any, Callable[[Any], Any], str]] = {
    # Monitoring
    "monitor.interval_minutes":   (60, _num(10, 240), "Check prices, news and filings every"),
    "storage.keep_entries":       (15, _int(5, 100), "Entries kept in each list: every stock's events, alerts, job runs, IPOs, analyses (older ones are deleted)"),
    # News/event alerts
    "alerts.events_enabled":      (True, _bool, "Send Telegram alerts for news that can really move your stocks"),
    "alerts.min_move_pct":        (3.0, _num(1, 20), "Alert only on news likely to move the stock at least this much (%)"),
    "alerts.min_confidence":      (0.85, _num(0.5, 1), "Alert only when the AI is at least this sure"),
    "alerts.direction":           ("both", _choice("both", "down"), "Which moves to alert on"),
    "alerts.max_per_day":         (10, _int(1, 50), "Safety limit: never more than this many stock alerts in a day"),
    "alerts.max_event_age_hours": (24, _num(1, 168), "During the day, never alert on news older than this"),
    # Price alerts
    "alerts.price_enabled":       (False, _bool, "Intraday price alerts: big moves, 52-week highs / lows, volume spikes"),
    "alerts.price_move_pct":      (3.0, _num(0.5, 20), "Daily move (%) that triggers a price alert"),
    "alerts.week52_enabled":      (True, _bool, "Alert on new 52-week highs / lows"),
    "alerts.volume_spike_x":      (3.0, _num(1.5, 20), "Alert when volume exceeds N× the 10-day average"),
    # Digests
    "digest.morning_enabled":     (True, _bool, "08:30 IST morning report on trading days: news since the last report (evenings, weekends, holidays) that could move your stocks (only sent if there is some)"),
    "digest.evening_enabled":     (False, _bool, "Market-close summary of every watchlist price at 15:45 IST (off: the 17:00 holdings report covers the big moves)"),
    "movers.enabled":             (True, _bool, "17:00 IST report: holdings that moved a lot today, and why"),
    "movers.threshold_pct":       (3.0, _num(1, 20), "Daily move (%) that puts a holding in the 17:00 report"),
    # Quiet hours (IST). Alerts raised during quiet hours are sent when they end.
    "quiet.enabled":              (False, _bool, "Hold alerts during quiet hours"),
    "quiet.start":                ("23:00", _hhmm, "Quiet hours start (IST)"),
    "quiet.end":                  ("07:00", _hhmm, "Quiet hours end (IST)"),
    # Sources
    "sources.news":               (True, _bool, "Google News monitoring"),
    "sources.filings":            (True, _bool, "NSE corporate announcements"),
    "sources.insider":            (True, _bool, "NSE insider / promoter trades"),
    "sources.deals":              (True, _bool, "NSE bulk & block deals"),
    # IPOs
    "ipo.alerts":                 ("mainboard", _choice("off", "mainboard", "all"), "Telegram alert on an IPO's last bidding day, only when it is worth applying"),
    # Portfolio
    "portfolio.age":              (30, _num(10, 100), "Investor age"),
    "portfolio.other_assets":     ({"debt": 0, "gold": 0, "cash": 0}, lambda v: {k: float(v.get(k, 0) or 0) for k in ("debt", "gold", "cash")}, "Non-equity assets (₹)"),
    "portfolio.max_stock_pct":    (20.0, _num(5, 100), "Rebalancing cap per stock (%)"),
    "portfolio.max_sector_pct":   (35.0, _num(10, 100), "Rebalancing cap per sector (%)"),
    "portfolio.risk_free_pct":    (6.5, _num(0, 15), "Risk-free rate (India 10Y G-Sec, %)"),
    # UI
    "ui.theme":                   ("system", _choice("system", "light", "dark"), "Website theme"),
}


def get(key: str) -> Any:
    default = SCHEMA[key][0]
    row = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return db.loads(row["value"], default) if row else default


def get_all() -> dict[str, Any]:
    stored = {r["key"]: db.loads(r["value"]) for r in db.query("SELECT key, value FROM settings")}
    return {k: stored.get(k, d) for k, (d, _, _) in SCHEMA.items()}


def describe() -> list[dict]:
    values = get_all()
    return [{"key": k, "value": values[k], "default": d, "description": desc}
            for k, (d, _, desc) in SCHEMA.items()]


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Validate then store. Raises ValueError naming the first bad key."""
    clean = {}
    for key, value in changes.items():
        if key not in SCHEMA:
            raise ValueError(f"Unknown setting: {key}")
        try:
            clean[key] = SCHEMA[key][1](value)
        except (TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"{key}: {e}") from e
    for key, value in clean.items():
        db.upsert("settings", {"key": key, "value": db.dumps(value)}, "key")
    return get_all()
