"""Time helpers. Storage is UTC; market logic is IST."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)

# NSE trading holidays get refreshed into settings by the market job; this set
# is only a fallback so weekends/holidays are handled even when offline.
_holidays: set[date] = set()
_holiday_names: dict[date, str] = {}


def set_holidays(days, names: dict[date, str] | None = None) -> None:
    """The NSE trading holidays (a set of dates, or {date: name})."""
    global _holidays, _holiday_names
    _holidays = set(days)
    _holiday_names = dict(names if names is not None else (days if isinstance(days, dict) else {}))


def holiday_name(d: date) -> str | None:
    """"Christmas" for an NSE trading holiday, "" if its name isn't known, None on other days."""
    return (_holiday_names.get(d) or "") if d in _holidays else None


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_ist() -> datetime:
    return datetime.now(IST)


def iso(dt: datetime | None = None) -> str:
    """UTC ISO string with Z suffix, second precision."""
    dt = (dt or now_utc()).astimezone(UTC)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def parse_any(value: str | None, ist_default: bool = True) -> datetime | None:
    """Parse the date formats our sources use (RFC-822, ISO, NSE '10-Dec-2026 15:14:45')."""
    if not value:
        return None
    value = value.strip()
    for parser in (_rfc822, _iso_local(ist_default), _nse):
        dt = parser(value)
        if dt:
            return dt.astimezone(UTC)
    return None


def _rfc822(v: str) -> datetime | None:
    try:
        dt = parsedate_to_datetime(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError, IndexError):
        return None


def _iso_local(ist_default: bool):
    def parse(v: str) -> datetime | None:
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST if ist_default else UTC)
        return dt
    return parse


def _nse(v: str) -> datetime | None:
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def is_trading_day(d: date | None = None) -> bool:
    d = d or now_ist().date()
    return d.weekday() < 5 and d not in _holidays


def market_is_open(at: datetime | None = None) -> bool:
    at = (at or now_ist()).astimezone(IST)
    return is_trading_day(at.date()) and MARKET_OPEN <= at.time() <= MARKET_CLOSE


def market_phase(at: datetime | None = None) -> str:
    """pre-open | open | closed — used by the UI badge and job cadences."""
    at = (at or now_ist()).astimezone(IST)
    if not is_trading_day(at.date()):
        return "closed"
    t = at.time()
    if time(9, 0) <= t < MARKET_OPEN:
        return "pre-open"
    if MARKET_OPEN <= t <= MARKET_CLOSE:
        return "open"
    return "closed"


def session_started(at: datetime | None = None) -> bool:
    """Today's session has begun (09:15 IST on a trading day). Before that, and on
    weekends and holidays, a quote's "change" is the previous session's move."""
    at = (at or now_ist()).astimezone(IST)
    return is_trading_day(at.date()) and at.time() >= MARKET_OPEN


def is_todays_quote(updated_at: str | None, at: datetime | None = None) -> bool:
    """A quote fetched during or after today's session: its change is today's move."""
    at = (at or now_ist()).astimezone(IST)
    ts = parse_iso(updated_at)
    if not ts or not session_started(at):
        return False
    ts = ts.astimezone(IST)
    return ts.date() == at.date() and ts.time() >= MARKET_OPEN


def last_session_date(at: datetime | None = None) -> date:
    """The trading day whose close the latest prices show (today once the session has begun)."""
    at = (at or now_ist()).astimezone(IST)
    if session_started(at):
        return at.date()
    d = at.date() - timedelta(days=1)
    for _ in range(15):
        if is_trading_day(d):
            return d
        d -= timedelta(days=1)
    return d


def next_session_date(at: datetime | None = None) -> date:
    """The trading day of the next session to open (today until 15:30 on a trading day)."""
    at = (at or now_ist()).astimezone(IST)
    d = at.date()
    if is_trading_day(d) and at.time() <= MARKET_CLOSE:
        return d
    d += timedelta(days=1)
    for _ in range(15):
        if is_trading_day(d):
            return d
        d += timedelta(days=1)
    return d


def last_session_close(at: datetime | None = None, settle: time = time(15, 45)) -> datetime:
    """When the latest finished session's closing prices were settled (15:45 IST by default)."""
    at = (at or now_ist()).astimezone(IST)
    d = at.date()
    for _ in range(15):
        slot = datetime.combine(d, settle, tzinfo=IST)
        if is_trading_day(d) and slot <= at:
            return slot
        d -= timedelta(days=1)
    return datetime.combine(d, settle, tzinfo=IST)


def ago(hours: float = 0, days: float = 0) -> str:
    return iso(now_utc() - timedelta(hours=hours, days=days))


def ist_today() -> date:
    return now_ist().date()
