"""
The 17:00 holdings report: which holdings moved ±3% or more today, and why.

After the close, fresh prices are fetched for the stocks in your portfolio (or
the watchlist when no holdings are imported). For each big mover the AI reads
today's headlines and NSE filings and explains the move in 2-3 lines. One AI
call covers all movers. With no AI available, or no news, the report still
goes out with the move, your ₹ gain / loss and the top headline. Nothing is
sent on a quiet day.
"""

from __future__ import annotations

import logging

from stocksage import db, llm, settings
from stocksage.alerts import dispatcher
from stocksage.alerts.telegram import esc
from stocksage.events import store
from stocksage.events.sources import google_news
from stocksage.market import prices
from stocksage.timeutil import MARKET_CLOSE, ago, is_todays_quote, is_trading_day, now_ist
from stocksage.watchlist import stocks

log = logging.getLogger(__name__)

WHY_CHARS = 330        # keeps ten movers inside one Telegram message
HEADLINES_PER_STOCK = 8

SYSTEM = """You explain the day's stock moves to an Indian retail investor in plain words.
For each stock you get today's % move, the Nifty 50's move, and its headlines and NSE filings from the
last day. For each stock write "why": 2-3 short sentences (at most 55 words) on the most likely reason
for today's move.
Rules:
- Use ONLY the given headlines and filings. Never invent news, numbers, targets or reasons.
- If they explain the move (results, an order win, a block deal, a rating change, regulatory news, a
  sector rally or sell-off), say so and cite the fact.
- If nothing company-specific explains it, say no company news was found and that it most likely moved
  with the market or its sector (mention the Nifty move).
- No buy / sell advice.
Return JSON only: {"items": [{"symbol": "<symbol>", "why": "<2-3 sentences>"}]}"""


def _holdings() -> list[dict]:
    rows = db.query("SELECT h.symbol, h.qty, s.name FROM holdings h LEFT JOIN stocks s ON s.symbol = h.symbol "
                    "WHERE h.qty > 0 AND h.symbol NOT LIKE 'MF:%' ORDER BY h.symbol")  # funds: no intraday price
    if rows:
        return rows
    return db.query("SELECT w.symbol, NULL AS qty, s.name FROM watchlist w LEFT JOIN stocks s ON s.symbol = w.symbol "
                    "ORDER BY w.symbol")


def _similar(a: str, b: str) -> bool:
    ta, tb = store.tokens(a), store.tokens(b)
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= 0.6


def context(symbol: str) -> list[str]:
    """Today's headlines and filings for one stock: stored events first, then a fresh Google News search."""
    items: list[str] = []
    for e in db.query(
            """SELECT source_type, title FROM events
               WHERE symbol = ? AND COALESCE(published_at, fetched_at) >= ? AND duplicate_of IS NULL
                 AND status IN ('pending', 'done', 'failed') AND COALESCE(relevant, 1) = 1
               ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT ?""",
            (symbol, ago(hours=30), HEADLINES_PER_STOCK)):
        label = {"filing": "NSE filing", "insider": "Insider trade", "deal": "NSE deal"}.get(e["source_type"], "News")
        items.append(f"{label}: {e['title']}")
    stock = stocks.get(symbol)
    if stock and stock.get("news_query"):
        for entry in google_news.fetch(stock, "1d"):
            title, _ = google_news._split_title(entry.get("title", ""))
            if (not title or not stocks.mentions(title, stock["aliases"])
                    or any(p.search(title) for p in google_news.NOISE)
                    or any(_similar(title, seen.split(": ", 1)[-1]) for seen in items)):
                continue
            items.append(f"News: {title}")
            if len(items) >= HEADLINES_PER_STOCK:
                break
    return items[:HEADLINES_PER_STOCK]


def _fallback(m: dict, nifty: float | None) -> str:
    market = f" (Nifty {nifty:+.1f}%)" if nifty is not None else ""
    news = [h.split(": ", 1)[-1] for h in m["context"]]
    if news:
        return f"No AI summary right now. Latest: {news[0]}"
    return f"No company news found today; it most likely moved with the market or its sector{market}."


def _validate(r) -> None:
    if not isinstance(r, dict) or not isinstance(r.get("items"), list):
        raise ValueError("items missing")


def explain(movers: list[dict], nifty: float | None) -> tuple[dict[str, str], str | None]:
    """{symbol: why} for every mover, from one AI call (rule-based fallback). Returns (whys, model)."""
    whys, model = {}, None
    if llm.any_configured():
        payload = {"date": now_ist().date().isoformat(),
                   "nifty_50_change_pct": nifty,
                   "stocks": [{"symbol": m["symbol"], "name": m.get("name"), "change_pct": m["change_pct"],
                               "headlines_and_filings": m["context"] or ["(no company news found today)"]}
                              for m in movers]}
        try:
            result, model = llm.complete_json(SYSTEM, db.dumps(payload), task="text", max_tokens=1200,
                                              validate=_validate)
            for item in result["items"]:
                if isinstance(item, dict) and item.get("symbol") and item.get("why"):
                    whys[str(item["symbol"]).upper()] = " ".join(str(item["why"]).split())
        except llm.LLMError as e:
            log.warning("Movers summary AI failed: %s", e)
    for m in movers:
        why = whys.get(m["symbol"]) or _fallback(m, nifty)
        whys[m["symbol"]] = why if len(why) <= WHY_CHARS else why[: WHY_CHARS - 1].rsplit(" ", 1)[0] + "…"
    return whys, model


def _rupees(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}₹{abs(v):,.0f}"


def message(movers: list[dict], whys: dict[str, str], nifty_row: dict | None, threshold: float) -> str:
    now = now_ist()
    lines = [f"📊 <b>Your holdings that moved ±{threshold:g}% today</b> · {now.strftime('%a %d %b')}"]
    if nifty_row and nifty_row.get("price"):
        lines.append(f"Nifty 50 {nifty_row['price']:,.0f} ({(nifty_row.get('change_pct') or 0):+.2f}%)")
    total = 0.0
    for m in movers:
        up = m["change_pct"] >= 0
        lines += ["", f"{'🟢' if up else '🔴'} <b>{esc(m['symbol'])}</b> {m['change_pct']:+.2f}% · ₹{m['price']:,.2f}"]
        if m.get("impact") is not None:
            total += m["impact"]
            lines.append(f"Your {m['qty']:g} shares: {_rupees(m['impact'])} today")
        lines.append(f"<i>{esc(whys.get(m['symbol'], ''))}</i>")
    if sum(1 for m in movers if m.get("impact") is not None) > 1:
        lines += ["", f"Net effect of these moves: <b>{_rupees(total)}</b>"]
    return "\n".join(lines)


def find_movers(threshold: float) -> tuple[list[dict], dict | None]:
    """Fresh quotes for the holdings → those that moved at least `threshold` % today, biggest first."""
    held = _holdings()
    quotes = prices.update_quotes([h["symbol"] for h in held] + ["NIFTY"])
    movers = []
    for h in held:
        q = quotes.get(h["symbol"])
        if not q:  # the fresh fetch failed: a stored quote only if it is from today's session
            q = prices.stored_quotes([h["symbol"]]).get(h["symbol"])
            if q and not is_todays_quote(q.get("updated_at"), now_ist()):
                continue
        if not q or q.get("price") is None or q.get("change_pct") is None or abs(q["change_pct"]) < threshold:
            continue
        prev = q.get("prev_close") or q["price"] / (1 + q["change_pct"] / 100)
        qty = h.get("qty")
        movers.append({"symbol": h["symbol"], "name": h.get("name"), "qty": qty, "price": q["price"],
                       "change_pct": q["change_pct"],
                       "impact": round(qty * (q["price"] - prev), 2) if qty else None})
    movers.sort(key=lambda m: abs(m["change_pct"]), reverse=True)
    nifty = quotes.get("NIFTY") or prices.stored_quotes(["NIFTY"]).get("NIFTY")
    return movers, nifty


def send_report(force: bool = False) -> dict:
    """The 17:00 report. Returns what happened (sent / logged / duplicate / failed / no movers)."""
    now = now_ist()
    if not force and not is_trading_day(now.date()):
        return {"result": "skipped", "reason": "not a trading day"}
    if not force and not settings.get("movers.enabled"):
        return {"result": "disabled"}
    key = f"movers:{now.date().isoformat()}"
    if now.time() < MARKET_CLOSE:  # a manual run during market hours doesn't use up the 17:00 report
        key += f":{now:%H%M}"
    if not force and dispatcher.already(key):
        return {"result": "duplicate"}
    threshold = float(settings.get("movers.threshold_pct"))
    movers, nifty = find_movers(threshold)
    if not movers:
        return {"result": "quiet day", "movers": 0}
    for m in movers:
        m["context"] = context(m["symbol"])
    nifty_chg = nifty.get("change_pct") if nifty else None
    whys, model = explain(movers, nifty_chg)
    text = message(movers, whys, nifty, threshold)
    title = "Holdings movers: " + ", ".join(f"{m['symbol']} {m['change_pct']:+.1f}%" for m in movers[:6])
    status = dispatcher.deliver("movers", title, text, key + (f":{now.isoformat()}" if force else ""))
    return {"result": status, "movers": len(movers), "ai": model}
