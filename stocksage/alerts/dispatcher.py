"""
Decides what deserves a phone notification, formats it, sends it once.

Every alert goes through `deliver`, which records it in the `alerts` table under
a dedup key ("event:123", "price:BEL:2026-12-14:up:1"…) — so each rule fires
exactly once even if the scheduler runs every few minutes. Alerts are also
shown on the website, so they are logged even when Telegram isn't configured.
"""

from __future__ import annotations

import logging
from datetime import datetime, time as dtime, timedelta

from stocksage import db, settings
from stocksage.alerts import telegram
from stocksage.alerts.telegram import esc
from stocksage.config import config
from stocksage.events import store
from stocksage.timeutil import (IST, ago, holiday_name, is_todays_quote, is_trading_day, iso, now_ist, now_utc,
                                parse_iso)

log = logging.getLogger(__name__)

SENT_EMOJI = {"bullish": "📈", "bearish": "📉", "neutral": "➖"}
IMPACT_EMOJI = {"high": "🔴", "medium": "🟠", "low": "⚪"}
CATEGORY_LABEL = {
    "results": "Results", "order_contract": "Order / contract", "corporate_action": "Corporate action",
    "m_and_a": "M&A", "capex_expansion": "Expansion / capex", "management_governance": "Management / governance",
    "regulatory_legal": "Regulatory / legal", "insider_promoter": "Insider / promoter trade",
    "institutional_deal": "Bulk / block deal", "analyst_rating": "Analyst action", "policy_macro": "Policy / macro",
    "operational_update": "Operational update", "other": "Update",
}
SOURCE_LABEL = {"news": "News", "filing": "NSE filing", "insider": "Insider trade", "deal": "NSE deal"}


# ─────────────────────────────────────────────────────────────────────────────
# Delivery
# ─────────────────────────────────────────────────────────────────────────────

def in_quiet_hours(at: datetime | None = None) -> bool:
    if not settings.get("quiet.enabled"):
        return False
    t = (at or now_ist()).time()
    start = dtime.fromisoformat(settings.get("quiet.start"))
    end = dtime.fromisoformat(settings.get("quiet.end"))
    return (start <= t or t < end) if start > end else (start <= t < end)


def already(dedup_key: str) -> bool:
    return bool(db.one("SELECT 1 FROM alerts WHERE dedup_key = ?", (dedup_key,)))


def deliver(kind: str, title: str, message: str, dedup_key: str, symbol: str | None = None,
            event_id: int | None = None) -> str:
    """Send (or log) one alert. Returns sent | logged | duplicate | failed."""
    if already(dedup_key):
        return "duplicate"
    status, msg_id = "logged", None
    if config.telegram_enabled:
        msg_id = telegram.send(message)
        if msg_id is None:
            log.warning("Telegram send failed for %s — will retry next run", dedup_key)
            return "failed"
        status = "sent"
    db.insert_or_ignore("alerts", {
        "kind": kind, "symbol": symbol, "event_id": event_id, "title": title[:300], "message": message,
        "dedup_key": dedup_key, "status": status, "telegram_msg_id": msg_id, "created_at": iso(),
    })
    return status


# What reaches the phone: only news the AI expects to move a stock by
# `alerts.min_move_pct` (3%) or more, up or down, with high confidence. From
# 08:30 to 17:00 on trading days such news is sent as it comes in. Anything
# found after 17:00 (or over a weekend or holiday) waits for ONE morning report
# at 08:30, sent only when there is something in it. A safety limit caps the
# instant alerts per day in case something goes wrong.
ALERT_START, ALERT_END = dtime(8, 30), dtime(17, 0)
REPORT_FALLBACK = dtime(8, 45)   # if the 08:30 job didn't run (PC off), the next round sends the report
REPORT_LOOKBACK_DAYS = 6         # covers a long weekend
REPORT_ITEMS = 8                 # keeps the report inside one Telegram message
STOCK_KINDS = ("event", "price")
_REPORT_KEY = "_internal.morning_report"


def in_alert_hours(at: datetime | None = None) -> bool:
    at = at or now_ist()
    return is_trading_day(at.date()) and ALERT_START <= at.time() < ALERT_END


def stock_alerts_today() -> int:
    """Instant stock alerts sent today: price alerts, and event alerts for news the AI sized up."""
    start = datetime.combine(now_ist().date(), dtime(0, 0), tzinfo=IST)
    return db.scalar(
        """SELECT COUNT(*) FROM alerts a LEFT JOIN events e ON e.id = a.event_id
           WHERE a.kind IN ('event', 'price') AND a.status IN ('sent', 'logged') AND a.created_at >= ?
             AND (a.kind = 'price' OR e.expected_move IS NOT NULL)""", (iso(start),)) or 0


def room_today() -> int:
    """How many more instant stock alerts the safety limit allows today."""
    return max(0, int(settings.get("alerts.max_per_day")) - stock_alerts_today())


def _note(e: dict, key: str, status: str, why: str | None = None) -> None:
    db.insert_or_ignore("alerts", {"kind": "event", "symbol": e["symbol"], "event_id": e["id"],
                                   "title": e["title"][:300], "message": why, "dedup_key": key,
                                   "status": status, "created_at": iso()})


def _skip(e: dict, key: str, why: str | None = None) -> None:
    _note(e, key, "skipped", why)


def candidates(since: str, limit: int = 50) -> list[dict]:
    """Classified news, not alerted yet, that the AI expects to move the stock ≥ N% (strongest first)."""
    down_only = settings.get("alerts.direction") == "down"
    return db.query(
        f"""SELECT e.*, s.name, w.added_at, q.price, q.change_pct, q.updated_at AS quote_at
            FROM events e
            JOIN watchlist w ON w.symbol = e.symbol AND w.alerts_enabled = 1
            JOIN stocks s ON s.symbol = e.symbol
            LEFT JOIN quotes q ON q.symbol = e.symbol
            WHERE e.status = 'done' AND e.relevant = 1 AND e.duplicate_of IS NULL
              AND e.sentiment IN ({"'bearish'" if down_only else "'bullish', 'bearish'"})
              AND COALESCE(e.expected_move, 0) >= ? AND e.confidence >= ?
              AND e.published_at >= ?
              AND NOT EXISTS (SELECT 1 FROM alerts a WHERE a.dedup_key = 'event:' || e.id)
            ORDER BY e.expected_move DESC, e.confidence DESC, e.published_at ASC
            LIMIT ?""",
        (settings.get("alerts.min_move_pct"), settings.get("alerts.min_confidence"), since, limit))


def _backfill(e: dict) -> bool:
    """Published well before the stock was added: history, not news for the phone."""
    added, published = parse_iso(e["added_at"]), parse_iso(e["published_at"])
    return bool(added and published and published < added - timedelta(hours=2))


# ─────────────────────────────────────────────────────────────────────────────
# Event alerts
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_time(ts: str | None) -> str:
    dt = parse_iso(ts)
    return dt.astimezone(IST).strftime("%d %b %H:%M") if dt else ""


def _move_line(e: dict) -> str:
    down = e.get("sentiment") == "bearish"
    move = e.get("expected_move") or 0
    return (f"{'⚠️ <b>Could fall' if down else '🚀 <b>Could rise'} ~{move:g}%</b> · "
            f"{round((e.get('confidence') or 0) * 100)}% confidence")


def format_event(e: dict) -> str:
    sent = e.get("sentiment") or "neutral"
    lines = [
        f"{SENT_EMOJI.get(sent, '')} <b>{esc(e['symbol'])}</b> · {esc(e.get('name') or '')}",
        _move_line(e),
        f"<i>{esc(CATEGORY_LABEL.get(e.get('category'), 'Update'))} · "
        f"{esc(SOURCE_LABEL.get(e['source_type'], e['source_type']))}"
        f"{' · ' + esc(e['source']) if e.get('source') and e['source_type'] == 'news' else ''}</i>",
        "",
        f"<b>{esc(e['title'])}</b>",
        "",
        esc(e.get("reasoning") or ""),
    ]
    if e.get("price") is not None:
        chg = e.get("change_pct") if is_todays_quote(e.get("quote_at")) else None
        lines += ["", f"₹{e['price']:,.2f}" + (f" ({chg:+.2f}% today)" if chg is not None else "")]
    meta = _fmt_time(e.get("published_at"))
    if e.get("url"):
        lines.append(f'<a href="{esc(e["url"])}">Open source</a> · {meta} IST')
    elif meta:
        lines.append(f"{meta} IST")
    return "\n".join(lines)


def morning_report_done(day=None) -> bool:
    day = (day or now_ist().date()).isoformat()
    return db.scalar("SELECT value FROM settings WHERE key = ?", (_REPORT_KEY,)) == db.dumps(day)


def _report_done(day) -> None:
    db.upsert("settings", {"key": _REPORT_KEY, "value": db.dumps(day.isoformat())}, "key")


def _report_since(day) -> datetime:
    """
    Where today's report starts: the previous trading day's 08:30, or the last
    report's day if that is earlier (the PC was off and a report was missed), so
    a weekend, a holiday or a missed day is always covered. Everything after it
    that wasn't alerted on its own is in today's report.
    """
    d = day - timedelta(days=1)
    for _ in range(REPORT_LOOKBACK_DAYS):
        if is_trading_day(d):
            break
        d -= timedelta(days=1)
    last = db.loads(db.scalar("SELECT value FROM settings WHERE key = ?", (_REPORT_KEY,)), None)
    try:
        last_day = datetime.fromisoformat(last).date() if last else None
    except (TypeError, ValueError):
        last_day = None
    if last_day and last_day < d:
        d = max(last_day, day - timedelta(days=REPORT_LOOKBACK_DAYS))
    return datetime.combine(d, ALERT_START, tzinfo=IST)


def _closed_days(since: datetime, day) -> list:
    """Weekends and holidays between the report's start and today (what the report also covers)."""
    out, d = [], since.date() + timedelta(days=1)
    while d < day:
        if not is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def _covers_line(since: datetime, day) -> str | None:
    closed = _closed_days(since, day)
    holidays = [d for d in closed if d.weekday() < 5]
    if not holidays:
        return None  # an ordinary Monday needs no note
    names = [f"{d.strftime('%a %d %b')}" + (f" ({holiday_name(d)})" if holiday_name(d) else "") for d in holidays]
    weekend = " and the weekend" if len(closed) > len(holidays) else ""
    return f"🏖 Includes the market holiday{'s' if len(holidays) > 1 else ''}: {', '.join(names)}{weekend}."


def morning_report(force: bool = False) -> dict:
    """
    08:30 on trading days: one message with the news since the last report
    that could move your stocks by N% or more, falls first. Nothing is sent
    when there is no such news. Each included story is marked so it never
    comes again as a separate alert.
    """
    now = now_ist()
    day = now.date()
    if not force and not is_trading_day(day):
        return {"result": "skipped", "reason": "not a trading day"}
    if not force and morning_report_done(day):
        return {"result": "duplicate"}
    if not force and not (settings.get("alerts.events_enabled") and settings.get("digest.morning_enabled")):
        _report_done(day)  # the news is then sent one by one during the day
        return {"result": "disabled"}
    since = _report_since(day)
    rows = [e for e in candidates(iso(since)) if not _backfill(e)]
    if not rows:
        _report_done(day)
        return {"result": "nothing worth a move", "items": 0}
    rows.sort(key=lambda e: (e["sentiment"] != "bearish", -(e["expected_move"] or 0), -(e["confidence"] or 0)))
    # The same story from several outlets (or a filing and its news) goes in once.
    unique, repeats = [], []
    for e in rows:
        toks = store.tokens(e["title"])
        same = next((u for u in unique if u["symbol"] == e["symbol"] and u["sentiment"] == e["sentiment"] and toks
                     and len(toks & store.tokens(u["title"])) / max(1, len(toks | store.tokens(u["title"]))) >= 0.5), None)
        (repeats if same else unique).append(e)
    shown = unique[:REPORT_ITEMS]
    min_move = settings.get("alerts.min_move_pct")
    lines = [f"☀️ <b>Morning report</b> · {now.strftime('%a %d %b')}",
             f"News since {since.strftime('%a %d %b') if (day - since.date()).days > 6 else since.strftime('%a')} "
             f"8:30 am that could move your stocks by {min_move:g}% or more."]
    covers = _covers_line(since, day)
    if covers:
        lines.append(covers)
    flows = _flows_line()
    nifty = db.one("SELECT * FROM quotes WHERE symbol = 'NIFTY'")
    if flows or (nifty and nifty.get("price")):
        lines.append("")
    if flows:
        lines.append(flows)
    if nifty and nifty.get("price"):
        lines.append(f"📊 Nifty 50 last close {nifty['price']:,.0f} ({(nifty.get('change_pct') or 0):+.2f}%)")
    for down in (True, False):
        group = [e for e in shown if (e["sentiment"] == "bearish") == down]
        if not group:
            continue
        lines += ["", "⚠️ <b>Could fall</b>" if down else "🚀 <b>Could rise</b>"]
        for e in group:
            src = esc(SOURCE_LABEL.get(e["source_type"], e["source_type"]))
            link = f'<a href="{esc(e["url"])}">{src}</a>' if e.get("url") else src
            lines += [f"{'🔴' if down else '🟢'} <b>{esc(e['symbol'])}</b> ~{(e['expected_move'] or 0):g}% · "
                      f"{round((e['confidence'] or 0) * 100)}% sure · {link}",
                      f"{esc(e['title'][:200])}",
                      f"<i>{esc((e.get('reasoning') or '')[:260])}</i>"]
    if len(unique) > len(shown):
        lines += ["", f"…and {len(unique) - len(shown)} more on the Events page."]
    title = "Morning report: " + ", ".join(f"{e['symbol']} {'↓' if e['sentiment'] == 'bearish' else '↑'}"
                                           for e in shown)
    status = deliver("digest", title, "\n".join(lines),
                     f"report:morning:{day.isoformat()}" + (f":{iso()}" if force else ""))
    if status != "failed":
        for e in rows:
            _note(e, f"event:{e['id']}", "reported", "In the 08:30 morning report." if e not in repeats
                  else "In the 08:30 morning report (same story as another headline).")
        _report_done(day)
    return {"result": status, "items": len(unique)}


def dispatch_events(limit: int = 15) -> dict:
    """
    Instant alerts, 08:30-17:00 on trading days, for news likely to move a
    stock ≥ N% (strongest first, within the daily safety limit). Outside those
    hours nothing is sent: the news waits for the 08:30 morning report.
    """
    if not settings.get("alerts.events_enabled"):
        return {"sent": 0, "disabled": True}
    now = now_ist()
    if not in_alert_hours(now):
        return {"sent": 0, "held": "for the 08:30 morning report"}
    if in_quiet_hours():
        return {"sent": 0, "held": "quiet hours"}
    if not morning_report_done(now.date()):
        if now.time() < REPORT_FALLBACK:
            return {"sent": 0, "held": "the morning report goes first"}
        report = morning_report()  # the 08:30 job didn't run (PC was off): send it now
        if report.get("result") == "failed":
            return {"sent": 0, "failed": 1, "held": "morning report not delivered"}
    rows = candidates(ago(hours=settings.get("alerts.max_event_age_hours")), limit)
    counts = {"sent": 0, "logged": 0, "skipped": 0, "failed": 0}
    room = room_today()
    for e in rows:
        key = f"event:{e['id']}"
        # Don't flood the phone with back-filled history when a stock is first added.
        if _backfill(e):
            _skip(e, key)
            counts["skipped"] += 1
            continue
        # Same story already alerted for this stock in the last 12h (another outlet)?
        recent = db.query("SELECT title FROM alerts WHERE kind='event' AND symbol=? AND status IN ('sent','logged') "
                          "AND created_at >= ?", (e["symbol"], ago(hours=12)))
        toks = store.tokens(e["title"])
        if toks and any(len(toks & store.tokens(r["title"] or "")) / max(1, len(toks | store.tokens(r["title"] or ""))) >= 0.5
                        for r in recent):
            _skip(e, key, "Not sent: the same story was already alerted.")
            counts["skipped"] += 1
            continue
        if room <= 0:
            _skip(e, key, f"Not sent: the safety limit of {settings.get('alerts.max_per_day')} alerts a day "
                          "was reached (Settings → Event alerts).")
            counts["limited"] = counts.get("limited", 0) + 1
            continue
        result = deliver("event", e["title"], format_event(e), key, e["symbol"], e["id"])
        counts[result if result in counts else "skipped"] += 1
        if result in ("sent", "logged"):
            room -= 1
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# Price alerts
# ─────────────────────────────────────────────────────────────────────────────

def _price_msg(header: str, row: dict, body: str) -> str:
    chg = row.get("change_pct")
    return (f"{header}\n\n<b>{esc(row['symbol'])}</b> · {esc(row['name'])}\n"
            f"₹{row['price']:,.2f}" + (f"  ({chg:+.2f}% today)" if chg is not None else "") +
            f"\n\n<i>{esc(body)}</i>")


def dispatch_price_alerts() -> dict:
    """Intraday alerts: big moves, 52-week highs / lows, volume spikes (within the daily limit)."""
    counts = {"sent": 0, "logged": 0}
    if not settings.get("alerts.price_enabled"):
        return {"sent": 0, "disabled": True}
    now = now_ist()
    if not is_trading_day(now.date()) or not dtime(9, 20) <= now.time() <= dtime(15, 45):
        return {"sent": 0, "skipped": "market closed"}
    w52_on = settings.get("alerts.week52_enabled")
    vol_x = settings.get("alerts.volume_spike_x")
    default_pct = settings.get("alerts.price_move_pct")
    today = now.date().isoformat()
    rows = db.query(
        """SELECT w.symbol, w.price_alert_pct, s.name, q.* FROM watchlist w
           JOIN stocks s ON s.symbol = w.symbol JOIN quotes q ON q.symbol = w.symbol
           WHERE w.alerts_enabled = 1 AND q.updated_at >= ?""", (ago(hours=0.5),))
    room = room_today()

    def send(title: str, message: str, key: str, symbol: str) -> str:
        nonlocal room
        if already(key):
            return "duplicate"
        if room <= 0:
            return "limited"
        result = deliver("price", title, message, key, symbol)
        if result in ("sent", "logged"):
            room -= 1
        return result

    for r in rows:
        chg, price = r.get("change_pct"), r.get("price")
        if price is None:
            continue
        results = []
        if chg is not None:
            threshold = r.get("price_alert_pct") or default_pct
            band = int(abs(chg) // threshold)
            if band >= 1:
                up = chg > 0
                header = ("🚀 <b>Big move up</b>" if up else "🔻 <b>Big move down</b>") + (f" (level {band})" if band > 1 else "")
                body = (f"Moved {chg:+.2f}% today (alert threshold ±{threshold:g}%). "
                        "Check the Events tab for a likely cause.")
                results.append(send(f"{r['symbol']} {chg:+.2f}%", _price_msg(header, r, body),
                                    f"price:{r['symbol']}:{today}:{'up' if up else 'down'}:{band}", r["symbol"]))
        if w52_on and r.get("year_high") and price >= r["year_high"] * 0.999:
            if not db.one("SELECT 1 FROM alerts WHERE dedup_key LIKE ? AND created_at >= ?",
                          (f"52wh:{r['symbol']}:%", ago(days=5))):
                results.append(send(f"{r['symbol']} at 52-week high",
                                    _price_msg("🏔 <b>New 52-week high</b>", r,
                                               f"Trading at its highest level in a year (₹{r['year_high']:,.2f})."),
                                    f"52wh:{r['symbol']}:{today}", r["symbol"]))
        if w52_on and r.get("year_low") and price <= r["year_low"] * 1.001:
            if not db.one("SELECT 1 FROM alerts WHERE dedup_key LIKE ? AND created_at >= ?",
                          (f"52wl:{r['symbol']}:%", ago(days=5))):
                results.append(send(f"{r['symbol']} at 52-week low",
                                    _price_msg("🕳 <b>New 52-week low</b>", r,
                                               f"Trading at its lowest level in a year (₹{r['year_low']:,.2f})."),
                                    f"52wl:{r['symbol']}:{today}", r["symbol"]))
        if (now.time() >= dtime(11, 0) and r.get("volume") and r.get("avg_volume")
                and r["volume"] >= vol_x * r["avg_volume"]):
            ratio = r["volume"] / r["avg_volume"]
            results.append(send(f"{r['symbol']} volume spike {ratio:.1f}x",
                                _price_msg("📊 <b>Unusual volume</b>", r,
                                           f"Volume is {ratio:.1f}× the 10-day average — something may be happening."),
                                f"vol:{r['symbol']}:{today}", r["symbol"]))
        for res in results:
            if res in counts or res == "limited":
                counts[res] = counts.get(res, 0) + 1
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# Digests
# ─────────────────────────────────────────────────────────────────────────────

def _flows_line() -> str | None:
    rows = db.query("SELECT * FROM market_flows WHERE date = (SELECT MAX(date) FROM market_flows)")
    if not rows:
        return None
    parts = [f"{r['category']} {'+' if r['net'] >= 0 else ''}₹{r['net']:,.0f} Cr" for r in rows]
    return f"💰 {rows[0]['date']}: " + " · ".join(parts)


def _event_lines(since: str, limit: int = 8) -> list[str]:
    rows = db.query(
        """SELECT e.symbol, e.title, e.sentiment, e.impact FROM events e JOIN watchlist w ON w.symbol = e.symbol
           WHERE e.status='done' AND e.relevant=1 AND e.duplicate_of IS NULL
             AND e.impact IN ('high','medium') AND e.published_at >= ?
           ORDER BY CASE e.impact WHEN 'high' THEN 0 ELSE 1 END, e.published_at DESC LIMIT ?""", (since, limit))
    return [f"{SENT_EMOJI.get(r['sentiment'], '')}{IMPACT_EMOJI.get(r['impact'], '')} <b>{esc(r['symbol'])}</b>: "
            f"{esc(r['title'][:140])}" for r in rows]


def send_digest(kind: str, force: bool = False) -> str:
    now = now_ist()
    if not force and not is_trading_day(now.date()):
        return "skipped"
    if not force and not settings.get(f"digest.{kind}_enabled"):
        return "disabled"
    if kind == "morning":
        since = iso(now_utc() - timedelta(hours=18))
        lines = [f"☀️ <b>Stock Sage morning briefing</b> · {now.strftime('%a %d %b')}"]
        flows = _flows_line()
        if flows:
            lines += ["", flows]
        nifty = db.one("SELECT * FROM quotes WHERE symbol = 'NIFTY'")
        if nifty and nifty.get("price"):
            lines.append(f"📊 Nifty 50 last close {nifty['price']:,.0f} ({(nifty.get('change_pct') or 0):+.2f}%)")
        ev = _event_lines(since)
        lines += ["", "<b>Overnight events on your watchlist</b>"] + (ev or ["No important events. 😌"])
    else:
        lines = [f"🔔 <b>Market close</b> · {now.strftime('%a %d %b')}"]
        # Only today's prices: a quote left over from an earlier day would show that day's move as today's.
        rows = [r for r in db.query("""SELECT q.symbol, q.price, q.change_pct, q.updated_at FROM watchlist w
                                       JOIN quotes q ON q.symbol = w.symbol
                                       WHERE q.change_pct IS NOT NULL ORDER BY q.change_pct DESC""")
                if is_todays_quote(r["updated_at"])]
        idx = [r for r in db.query("SELECT symbol, price, change_pct, updated_at FROM quotes "
                                   "WHERE symbol IN ('NIFTY','SENSEX','BANKNIFTY')") if is_todays_quote(r["updated_at"])]
        if not is_trading_day(now.date()):
            name = holiday_name(now.date())
            lines.append(f"Market closed today ({f'NSE holiday: {name}' if name else 'weekend / NSE holiday'}).")
        if idx:
            lines.append(" · ".join(f"{r['symbol']} {r['price']:,.0f} ({(r['change_pct'] or 0):+.2f}%)" for r in idx))
        if rows:
            lines += ["", "<b>Your watchlist</b>"]
            lines += [f"{'🟢' if r['change_pct'] >= 0 else '🔴'} {esc(r['symbol'])}  ₹{r['price']:,.2f}  "
                      f"{r['change_pct']:+.2f}%" for r in rows]
        ev = _event_lines(iso(now_utc() - timedelta(hours=10)))
        if ev:
            lines += ["", "<b>Today's important events</b>"] + ev
    message = "\n".join(lines)
    key = f"digest:{kind}:{now.date().isoformat()}" + (f":{iso()}" if force else "")
    return deliver("digest", f"{kind.capitalize()} digest", message, key)
