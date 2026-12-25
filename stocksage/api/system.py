"""Health, system status, market snapshot, symbol search, settings, jobs, Telegram."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from stocksage import __version__, db, llm, scheduler, settings
from stocksage.alerts import telegram
from stocksage.config import STORAGE_WARNING, config
from stocksage.events.sources import google_news
from stocksage.market import bse, nse, prices, symbols
from stocksage.timeutil import (ago, holiday_name, iso, is_trading_day, ist_today, last_session_date, market_phase,
                                next_session_date, now_ist, session_started)

router = APIRouter(tags=["system"])

INDEX_LABELS = {"NIFTY": "Nifty 50", "SENSEX": "Sensex", "BANKNIFTY": "Bank Nifty", "INDIAVIX": "India VIX"}


@router.get("/health")
def health():
    """Unauthenticated liveness probe for uptime monitors."""
    return {"ok": True, "version": __version__, "time": iso()}


def _warnings() -> list[str]:
    return [STORAGE_WARNING] if config.ephemeral_disk and not db.is_postgres() else []


@router.get("/status")
def status():
    tg = {"enabled": config.telegram_enabled, "chat_configured": bool(config.telegram_chat_id),
          "token_configured": bool(config.telegram_token)}
    counts = {
        "watchlist": db.scalar("SELECT COUNT(*) FROM watchlist"),
        "symbols_master": db.scalar("SELECT COUNT(*) FROM symbols_master"),
        "events_total": db.scalar("SELECT COUNT(*) FROM events"),
        "events_pending": db.scalar("SELECT COUNT(*) FROM events WHERE status = 'pending'"),
        "events_failed": db.scalar("SELECT COUNT(*) FROM events WHERE status = 'failed'"),
        "alerts_sent_24h": db.scalar("SELECT COUNT(*) FROM alerts WHERE status = 'sent' AND created_at >= ?",
                                     (ago(hours=24),)),
        "analyses": db.scalar("SELECT COUNT(*) FROM analyses"),
    }
    return {
        "version": __version__,
        "time": iso(),
        "market_phase": market_phase(),
        "scheduler": {"enabled": config.run_scheduler, "running": scheduler.is_running(),
                      "interval_minutes": scheduler.interval_minutes()},
        "database": db.backend_name(),
        "warnings": _warnings(),
        "jobs": scheduler.status(),
        "sources": {"nse": nse.health(), "bse": dict(bse.health), "google_news": dict(google_news.health)},
        "llm": {"configured": llm.any_configured(), **llm.status()},
        "telegram": tg,
        "auth_enabled": bool(config.dashboard_password),
        "counts": counts,
    }


@router.get("/market")
def market():
    quotes = {r["symbol"]: r for r in db.query(
        "SELECT * FROM quotes WHERE symbol IN ({})".format(",".join("?" * len(INDEX_LABELS))), list(INDEX_LABELS))}
    indices = []
    for k, label in INDEX_LABELS.items():
        q = prices.for_display(dict(quotes[k])) if k in quotes else {}
        indices.append({"key": k, "label": label, **{f: q.get(f) for f in
                                                     ("price", "change_pct", "prev_close", "updated_at", "day_live")}})
    flows = db.query("SELECT date, category, buy, sell, net FROM market_flows ORDER BY date DESC LIMIT 20")
    return {"phase": market_phase(), "trading_day": is_trading_day(ist_today()), "time_ist": now_ist().isoformat(),
            # False on weekends, holidays and before 09:15: prices are then the last session's close
            "session_live": session_started(),
            "last_session": last_session_date().isoformat(),
            "next_session": next_session_date().isoformat(),
            "holiday": holiday_name(ist_today()),
            "indices": indices, "flows": flows,
            # the trading day whose FII/DII figures should be out by now (NSE publishes them each evening)
            "flows_expected": scheduler.expected_flow_date()}


@router.get("/symbols/search")
def symbol_search(q: str, limit: int = 8):
    if len(q.strip()) < 1:
        return []
    watch = {r["symbol"] for r in db.query("SELECT symbol FROM watchlist")}
    return [{**r, "watching": r["symbol"] in watch} for r in symbols.search(q, limit=min(limit, 20))]


# ── Settings ──────────────────────────────────────────────────────────────

@router.get("/settings")
def get_settings():
    return settings.describe()


@router.put("/settings")
def put_settings(changes: dict):
    try:
        settings.update(changes)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if "monitor.interval_minutes" in changes:
        scheduler.reschedule_cycle()
    return settings.describe()


# ── Jobs ──────────────────────────────────────────────────────────────────

@router.get("/jobs")
def jobs():
    return scheduler.status()


@router.post("/jobs/{name}/run", status_code=202)
def run_job(name: str):
    if name not in scheduler.JOBS:
        raise HTTPException(404, f"Unknown job '{name}'")
    if scheduler.is_job_running(name):
        return {"started": False, "message": "Already running"}
    scheduler.run_in_background(name)
    return {"started": True}


@router.get("/jobs/{name}/runs")
def job_runs(name: str, limit: int = 20):
    rows = db.query("SELECT * FROM job_runs WHERE job = ? ORDER BY id DESC LIMIT ?", (name, min(limit, 100)))
    for r in rows:
        r["summary"] = db.loads(r["summary"])
    return rows


# ── Telegram ──────────────────────────────────────────────────────────────

class TelegramTest(BaseModel):
    text: str | None = None


@router.get("/telegram")
def telegram_info():
    info = telegram.bot_info() if config.telegram_token else None
    return {"enabled": config.telegram_enabled, "bot": (info or {}).get("username"),
            "chat_configured": bool(config.telegram_chat_id)}


@router.post("/telegram/test")
def telegram_test(body: TelegramTest | None = None):
    if not config.telegram_enabled:
        raise HTTPException(400, "Telegram isn't configured. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env "
                                 "and restart.")
    text = (body.text if body and body.text else None) or "✅ <b>Stock Sage</b> test message — alerts will arrive here."
    msg_id = telegram.send(text)
    if not msg_id:
        raise HTTPException(502, "Telegram rejected the message — check the bot token and chat id.")
    return {"ok": True, "message_id": msg_id}
