"""
Telegram bot commands — manage the watchlist from your phone.

Long-polls getUpdates in a daemon thread. Only messages from the configured
TELEGRAM_CHAT_ID are answered, so nobody else can control your instance.
"""

from __future__ import annotations

import logging
import threading
import time

from stocksage import db
from stocksage.alerts import dispatcher, telegram
from stocksage.alerts.telegram import esc
from stocksage.config import config
from stocksage.watchlist import service as watchlist

log = logging.getLogger(__name__)

HELP = """<b>Stock Sage commands</b>
/list — watchlist with prices
/add SYMBOL — start monitoring (e.g. /add TATAPOWER)
/remove SYMBOL — stop monitoring
/events [SYMBOL] — latest important events
/digest — market summary now
/status — is everything running?"""

_thread: threading.Thread | None = None


def _cmd_list(_: str) -> str:
    rows = watchlist.entries()
    if not rows:
        return "Your watchlist is empty. Add one with /add SYMBOL"
    live = any(r.get("day_live") for r in rows)
    lines = ["<b>Watchlist</b>" + ("" if live else " · market closed, last close prices")]
    for r in rows:
        chg = r.get("change_pct")  # None on weekends, holidays and before 9:15 (no session today)
        price = f"₹{r['price']:,.2f}" if r.get("price") else "—"
        dot = "⚪" if chg is None else "🟢" if chg >= 0 else "🔴"
        lines.append(f"{dot} <b>{esc(r['symbol'])}</b> {price}"
                     + (f" ({chg:+.2f}%)" if chg is not None else "")
                     + ("" if r["alerts_enabled"] else " 🔕"))
    return "\n".join(lines)


def _cmd_add(arg: str) -> str:
    if not arg:
        return "Usage: /add SYMBOL (NSE code, e.g. /add TATAPOWER)"
    try:
        res = watchlist.add(arg.split()[0])
        return (f"✅ Added <b>{esc(res['symbol'])}</b> — {esc(res['name'])}. Fetching news and filings now."
                if res["added"] else f"{esc(res['symbol'])} is already on your watchlist.")
    except ValueError as e:
        return f"❌ {esc(e)}"


def _cmd_remove(arg: str) -> str:
    if not arg:
        return "Usage: /remove SYMBOL"
    sym = arg.split()[0].upper().replace(".NS", "")
    return f"🗑 Removed {esc(sym)}." if watchlist.remove(sym) else f"{esc(sym)} isn't on your watchlist."


def _cmd_events(arg: str) -> str:
    params: list = []
    where = "e.status='done' AND e.relevant=1 AND e.duplicate_of IS NULL AND e.impact IN ('high','medium')"
    if arg:
        where += " AND e.symbol = ?"
        params.append(arg.split()[0].upper())
    rows = db.query(f"SELECT e.* FROM events e WHERE {where} ORDER BY e.published_at DESC LIMIT 6", params)
    if not rows:
        return "No important events recently."
    return "\n\n".join(f"{dispatcher.SENT_EMOJI.get(r['sentiment'], '')}{dispatcher.IMPACT_EMOJI.get(r['impact'], '')} "
                       f"<b>{esc(r['symbol'])}</b>: {esc(r['title'][:200])}\n<i>{esc((r['reasoning'] or '')[:220])}</i>"
                       for r in rows)


def _cmd_status(_: str) -> str:
    from stocksage import scheduler
    lines = ["<b>System status</b>"]
    for j in scheduler.status():
        last = j["last"]
        mark = "✅" if last and last["status"] == "ok" else ("❌" if last and last["status"] == "error" else "⏳")
        when = (last or {}).get("started_at", "never")[:16].replace("T", " ")
        lines.append(f"{mark} {esc(j['label'])} — {when} UTC")
    return "\n".join(lines)


def _cmd_digest(_: str) -> str:
    dispatcher.send_digest("evening", force=True)
    return ""


COMMANDS = {"/list": _cmd_list, "/watchlist": _cmd_list, "/add": _cmd_add, "/remove": _cmd_remove,
            "/events": _cmd_events, "/status": _cmd_status, "/digest": _cmd_digest,
            "/help": lambda _: HELP, "/start": lambda _: HELP}


def handle(text: str) -> str:
    parts = (text or "").strip().split(maxsplit=1)
    if not parts:
        return ""
    cmd = parts[0].split("@")[0].lower()
    fn = COMMANDS.get(cmd)
    if not fn:
        return HELP
    try:
        return fn(parts[1] if len(parts) > 1 else "")
    except Exception as e:  # never let one bad command kill the loop
        log.exception("bot command failed")
        return f"⚠️ {esc(e)}"


def _loop() -> None:
    row = db.one("SELECT value FROM settings WHERE key = '_internal.tg_offset'")
    offset = int(row["value"]) if row else None
    while True:
        try:
            updates = telegram.get_updates(offset)
        except Exception:
            updates = []
            time.sleep(10)
        for u in updates:
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != str(config.telegram_chat_id):
                continue
            reply = handle(msg.get("text", ""))
            if reply:
                telegram.send(reply)
        if updates:
            db.upsert("settings", {"key": "_internal.tg_offset", "value": str(offset)}, "key")
        if not updates:
            time.sleep(1)


def start() -> None:
    global _thread
    if _thread or not config.telegram_enabled:
        return
    _thread = threading.Thread(target=_loop, daemon=True, name="telegram-bot")
    _thread.start()
    log.info("Telegram bot listening for commands")
