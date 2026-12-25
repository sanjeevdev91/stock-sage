"""
The 24x7 background monitor.

One "monitor round" runs every N minutes (Settings → Monitoring, default 60):
prices + price alerts → Google News → NSE filings → insider trades → AI
classification + event alerts → keep every list to its newest 15 entries
(stocksage/retention.py). Hourly rounds keep free sources, free AI quotas and
a scale-to-zero cloud database (Neon) comfortably in their free limits.
The AI classifies new headlines every round from 08:00 to 17:00 on trading
days; at other times every 3 hours, so news piles into fewer, fuller AI calls
(and always before the 08:30 morning report). Instant alerts go out only from
08:30 to 17:00 on trading days; later news waits for the morning report.

Weekends and NSE holidays are quiet: prices are fetched once (the last close
is all there is), news and filings every 3 hours and the AI every 6 hours, only
to have the holiday's news judged and ready. Nothing is sent: the next trading
day's 08:30 morning report covers everything since the last report. Deals,
FII/DII, IPOs, digests and the 17:00 report don't run at all.

Fixed-time jobs (IST):
  bulk/block      17:45 & 19:45 on trading days
  FII/DII         18:30 & 20:30 on trading days
  morning report  08:30 on trading days (news since the last report that could move a stock 3%+)
  evening digest  15:45 on trading days
  holdings movers 17:00 on trading days (±3% moves and why)
  IPOs            hourly 09:10-19:10 on trading days (list, subscription, last-day alert if good)
  stock profiles  every 6 hours
  maintenance     daily 02:30 (NSE stock list, holidays, trim lists, compact + back up the DB)
Each run is recorded in `job_runs` (visible on Settings → System).
"""

from __future__ import annotations

import logging
import threading
import traceback
from datetime import datetime, time as dtime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from stocksage import db, retention, settings, timeutil
from stocksage.config import config
from stocksage.alerts import dispatcher, movers
from stocksage.events import pipeline, store
from stocksage.events.sources import nse_feeds
from stocksage.ipo import advisor as ipo_advisor, listing as ipo_listing, prospectus
from stocksage.market import nse, prices, symbols as symbol_master
from stocksage.timeutil import IST, ago, iso, ist_today, market_phase, now_ist, now_utc, parse_iso
from stocksage.watchlist import service as watchlist, stocks

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
_running: set[str] = set()
_lock = threading.Lock()


class Skip(Exception):
    """Raise inside a job to record it as skipped (not an error)."""


def _last_ok(job: str) -> str | None:
    return db.scalar("SELECT MAX(started_at) FROM job_runs WHERE job = ? AND status = 'ok'", (job,))


def _due(job: str, minutes: float) -> bool:
    last = _last_ok(job)
    return not last or last < ago(hours=minutes / 60)


def _overnight() -> bool:
    t = now_ist().time()
    return t >= dtime(23, 0) or t < dtime(7, 0)


OFF_HOURS_AI_MINUTES = 175   # classify about every 3 hours outside 08:00-17:00 on trading days
HOLIDAY_FETCH_MINUTES = 175  # news / filings / insider trades every 3 hours on weekends and holidays
HOLIDAY_AI_MINUTES = 355     # the AI every 6 hours on weekends and holidays (nothing is sent anyway)


def _holiday() -> bool:
    """A weekend or NSE holiday (all day): the market is shut and no alert goes out."""
    return not timeutil.is_trading_day(now_ist().date())


def _quiet_fetch(job: str) -> None:
    """News-type sources: every round on trading days (hourly overnight), every 3 hours on holidays."""
    if _holiday() and not _due(job, HOLIDAY_FETCH_MINUTES):
        raise Skip("weekend / holiday: every 3 hours")
    if _overnight() and not _due(job, 55):
        raise Skip("overnight cadence")


def _window_days(job: str, default: int, cap: int = 7) -> int:
    """How far back to look: further when the last good run is old (PC off over a long weekend)."""
    last = parse_iso(_last_ok(job))
    if not last:
        return default
    gap = (now_ist() - last).total_seconds() / 86400
    return max(default, min(cap, int(gap) + 1)) if gap > default - 0.25 else default


def _ai_hours() -> bool:
    """When new events are classified (and alerted) every round: around the 08:30-17:00 alert hours."""
    now = now_ist()
    return timeutil.is_trading_day(now.date()) and dtime(8, 0) <= now.time() < dtime(17, 0)


# ─────────────────────────────────────────────────────────────────────────────
# Jobs
# ─────────────────────────────────────────────────────────────────────────────

def job_quotes() -> dict:
    phase = market_phase()
    if phase == "closed":
        # Closed (evening, night, weekend, holiday): one fetch after the last session settled is enough.
        last = parse_iso(_last_ok("quotes"))
        if last and last >= timeutil.last_session_close():
            raise Skip("market closed; closing prices already fetched")
    syms = watchlist.symbols() + list(symbol_master.INDICES)
    quotes = prices.update_quotes(syms)
    alerts = dispatcher.dispatch_price_alerts()
    return {"quotes": len(quotes), "of": len(syms), "phase": phase, "alerts": alerts}


def job_news() -> dict:
    _quiet_fetch("news")
    days = _window_days("news", 1)
    return pipeline.ingest_news(window=f"{days}d")


NSE_ELSEWHERE = "NSE data comes from the nse_feed job (NSE_FETCH=false on this host)"


def _nse_here() -> None:
    if not config.nse_fetch:
        raise Skip(NSE_ELSEWHERE)


def job_filings() -> dict:
    _quiet_fetch("filings")
    if not config.nse_fetch:  # only the BSE-only stocks here; NSE filings arrive through nse_feed
        bse_only = [s for s in watchlist.symbols() if symbol_master.exchange(s) == "BSE"]
        if not bse_only:
            raise Skip(NSE_ELSEWHERE)
        return pipeline.ingest_filings(bse_only, days=_window_days("filings", 2))
    return pipeline.ingest_filings(days=_window_days("filings", 2))


def job_insider() -> dict:
    _nse_here()
    _quiet_fetch("insider")
    return pipeline.ingest_insider()


def job_deals() -> dict:
    _nse_here()
    if _holiday() and not _missed("deals", _last_slot(17, 45)):
        raise Skip("not a trading day")  # (a trading day's deals missed while the PC was off are still fetched)
    # Off for more than a day (PC shut down)? Also fetch the deals of the days missed.
    last = parse_iso(_last_ok("deals"))
    backfill = None
    if last and last < now_utc() - timedelta(hours=30):
        backfill = max(last.astimezone(IST).date(), ist_today() - timedelta(days=14))
    return pipeline.ingest_deals(backfill_from=backfill)


def job_fii_dii() -> dict:
    _nse_here()
    latest = db.scalar("SELECT MAX(date) FROM market_flows")
    expected = expected_flow_date()
    if _holiday() and latest and expected and latest >= expected:
        raise Skip("not a trading day; the latest figures are in")
    return {"rows": nse_feeds.ingest_fii_dii()}


def _classify_all() -> dict:
    # A round can bring in a lot of news at once: keep classifying (in batches)
    # until nothing is pending, the AI is unavailable, or ~200 events are done.
    total: dict = {"classified": 0, "llm_calls": 0}
    for _ in range(4):
        part = pipeline.classify_pending()
        if "skipped" in part:
            total["skipped"] = part["skipped"]
            break
        total["classified"] += part.get("classified", 0)
        total["llm_calls"] += part.get("llm_calls", 0)
        # Stop when a batch made no progress (AI busy) or nothing is left.
        if not part.get("classified") or not db.scalar("SELECT COUNT(*) FROM events WHERE status = 'pending'"):
            break
    return total


def job_classify_alert() -> dict:
    every = HOLIDAY_AI_MINUTES if _holiday() else OFF_HOURS_AI_MINUTES
    if not _ai_hours() and not _due("classify_alert", every):
        pending = db.scalar("SELECT COUNT(*) FROM events WHERE status = 'pending'")
        raise Skip(f"outside market hours the AI runs every {round(every / 60)} hours ({pending} waiting)")
    total = _classify_all()
    total["alerts"] = dispatcher.dispatch_events()
    return total


# The steps of one monitor round, in order: fresh data first, then AI + alerts.
CYCLE_STEPS = ("quotes", "news", "filings", "insider", "classify_alert")


def job_cycle() -> dict:
    out = {}
    for name in CYCLE_STEPS:
        res = run_job(name)
        out[name] = res["status"]
    try:
        trimmed = retention.trim()  # every list to its newest 15 entries
        if trimmed:
            out["trimmed"] = trimmed
    except Exception as e:
        log.error("Trimming old rows failed: %s", e)
    caught_up = catch_up()
    if caught_up:
        out["caught_up"] = caught_up
    failed = [k for k, v in out.items() if v == "error"]
    if failed:
        raise RuntimeError(f"step(s) failed: {', '.join(failed)} (see their rows below)")
    return out


# ── Catch-up: fixed-time jobs missed while the PC was off or asleep ──────────

def _last_slot(hour: int, minute: int, trading: bool = True) -> datetime | None:
    """The latest hour:minute IST at or before now (only on trading days if `trading`)."""
    now = now_ist()
    for back in range(10):
        d = now.date() - timedelta(days=back)
        if trading and not timeutil.is_trading_day(d):
            continue
        slot = datetime.combine(d, dtime(hour, minute), tzinfo=IST)
        if slot <= now:
            return slot
    return None


def _missed(job: str, slot: datetime | None) -> bool:
    last = _last_ok(job)
    return slot is not None and (not last or last < iso(slot))


def expected_flow_date() -> str | None:
    """The day whose FII/DII figures should be out by now (NSE publishes them in the evening)."""
    slot = _last_slot(19, 0)
    return slot.date().isoformat() if slot else None


def catch_up() -> list[str]:
    """
    Run the fixed-time jobs whose time passed while Stock Sage wasn't running,
    so today's dashboard shows yesterday's (or today's) FII/DII figures, deals
    and backups even if the PC was off at 18:30. Called at the end of every
    monitor round; each check is a cheap database read.
    """
    todo = []
    latest_flow = db.scalar("SELECT MAX(date) FROM market_flows")
    expected = expected_flow_date()
    if expected and (not latest_flow or latest_flow < expected) and _due("fii_dii", 30):
        todo.append("fii_dii")
    if _missed("deals", _last_slot(17, 45)):
        todo.append("deals")
    if _missed("maintenance", _last_slot(2, 30, trading=False)):
        todo.append("maintenance")
    now = now_ist()
    # (The 08:30 morning report needs no entry here: the first round after 08:45 sends it if it's missing.)
    for job, (h, m), until in (("digest_evening", (15, 45), dtime(21, 0)), ("movers", (17, 0), dtime(21, 0))):
        slot = _last_slot(h, m)
        if slot and slot.date() == now.date() and now.time() < until and _missed(job, slot):
            todo.append(job)  # only the same day, while it's still useful
    for job in todo:
        run_job(job)
    if todo:
        log.info("Caught up on missed jobs: %s", ", ".join(todo))
    return todo


def job_digest_morning() -> dict:
    """08:30: fetch the latest news, let the AI judge everything new, send the one morning report."""
    if not timeutil.is_trading_day():
        raise Skip("not a trading day")
    if settings.get("alerts.events_enabled") and settings.get("digest.morning_enabled"):
        for step in ("news", "filings"):
            run_job(step)
        _classify_all()
    return dispatcher.morning_report()


def job_digest_evening() -> dict:
    if _holiday():
        raise Skip("not a trading day")
    return {"result": dispatcher.send_digest("evening")}


def job_movers() -> dict:
    """17:00: holdings that moved ±3% today, each with the likely reason."""
    if not timeutil.is_trading_day():
        raise Skip("not a trading day")
    if not settings.get("movers.enabled"):
        raise Skip("turned off in Settings")
    out = movers.send_report()
    if out.get("result") == "failed":  # an error run is retried by the next round's catch-up (until 21:00)
        raise RuntimeError("Telegram didn't accept the report; retrying next round")
    return out


def job_ipos() -> dict:
    """NSE IPO list and live subscription; on an IPO's last day, the verdict on Telegram."""
    if not timeutil.is_trading_day():
        raise Skip("not a trading day")
    out = ipo_listing.refresh(force=True) if config.nse_fetch else {"list": NSE_ELSEWHERE}
    out["gmp"] = ipo_advisor.refresh_gmp()   # grey-market premium of the IPOs not listed yet (every 3 hours)
    out["alerts"] = ipo_advisor.alert_closing()
    return out


def job_profiles() -> dict:
    """Give stocks added while the AI was unavailable their proper profile."""
    rows = db.query("SELECT s.symbol FROM stocks s JOIN watchlist w ON w.symbol = s.symbol "
                    "WHERE s.profile_source = 'basic' OR s.sector IS NULL LIMIT 5")
    for r in rows:
        stocks.enrich(r["symbol"])
    return {"enriched": len(rows)}


def _nse_calendar() -> dict:
    """The stock list (when a day old) and NSE's holiday list, saved in the database."""
    out = {}
    if symbol_master.is_stale():
        out["symbols"] = symbol_master.refresh_master()  # daily: new listings, renames, SME, ETFs
    fetched = nse.trading_holidays()
    out["holidays_from_nse"] = len(fetched)
    hol = {**nse.bundled_holidays(), **fetched}  # NSE's live list wins; the bundled one covers a blocked NSE
    if hol:
        timeutil.set_holidays(hol)
        db.upsert("settings", {"key": "_internal.holidays", "value": db.dumps(sorted(d.isoformat() for d in hol))}, "key")
        db.upsert("settings", {"key": "_internal.holiday_names",
                               "value": db.dumps({d.isoformat(): n for d, n in hol.items() if n})}, "key")
        out["holidays"] = len(hol)
    return out


def _read_offer_documents(limit: int = 2) -> dict:
    """Read the offer document (RHP) of IPOs not listed yet, so the verdict can use it on a host NSE blocks."""
    done = []
    for row in db.query("SELECT * FROM ipos WHERE listing_date IS NULL ORDER BY start_date DESC"):
        if len(done) >= limit:
            break
        url = (db.loads(row.get("details"), {}) or {}).get("rhp_url")
        if not url or (db.loads(row.get("prospectus"), {}) or {}).get("sections"):
            continue
        pros = prospectus.read(url)
        if pros.get("sections"):
            db.execute("UPDATE ipos SET prospectus = ? WHERE symbol = ?", (db.dumps(pros), row["symbol"]))
            done.append(row["symbol"])
    return {"read": len(done)}


def job_nse_feed() -> dict:
    """
    Everything that needs NSE, for a cloud copy that NSE blocks (NSE_FETCH=false there). Run it hourly
    where NSE answers, against the same database: .github/workflows/nse-feed.yml does that on GitHub's
    servers. Filings, insider trades, deals, FII/DII, the IPO list and offer documents, the stock list and
    holidays land in the database; the website's own monitor round then has the AI judge them and alerts.
    """
    if not config.nse_fetch:
        raise Skip("NSE_FETCH=false on this host")
    last = parse_iso(_last_ok("nse_feed"))
    backfill = None
    if last and last < now_utc() - timedelta(hours=30):  # the feed was off for a while: fetch the missed deals
        backfill = max(last.astimezone(IST).date(), ist_today() - timedelta(days=14))
    nse_listed = [s for s in watchlist.symbols() if symbol_master.exchange(s) != "BSE"]
    steps = {
        "filings": lambda: pipeline.ingest_filings(nse_listed, days=_window_days("nse_feed", 2)),
        "insider": pipeline.ingest_insider,
        "deals": lambda: pipeline.ingest_deals(backfill_from=backfill),
        "fii_dii": lambda: {"rows": nse_feeds.ingest_fii_dii()},
        "ipos": lambda: ipo_listing.refresh(force=True),
        "offer_documents": _read_offer_documents,
        "calendar": _nse_calendar,
    }
    out, failed = {}, []
    for name, fn in steps.items():
        try:
            out[name] = fn()
        except Exception as e:  # one source failing must not stop the others
            log.warning("nse_feed %s failed: %s", name, e)
            out[name] = {"error": f"{type(e).__name__}: {e}"[:200]}
            failed.append(name)
    if len(failed) == len(steps):
        raise RuntimeError("every NSE step failed: " + "; ".join(out[n]["error"] for n in failed))
    return out


def job_maintenance() -> dict:
    out = {}
    if config.nse_fetch:
        out.update(_nse_calendar())
    else:
        load_holidays()  # the nse_feed job saves NSE's holiday list in the database
        out["holidays"] = NSE_ELSEWHERE
    out["trimmed"] = retention.trim()
    out["forgotten_hashes"] = store.forget_old_hashes()
    out["compact"] = retention.compact()
    out["backup"] = db.backup()
    return out


JOBS = {
    "cycle": (job_cycle, "Monitor round"),
    "quotes": (job_quotes, "Prices & price alerts"),
    "news": (job_news, "Google News"),
    "filings": (job_filings, "NSE announcements"),
    "insider": (job_insider, "Insider / promoter trades"),
    "deals": (job_deals, "Bulk & block deals"),
    "fii_dii": (job_fii_dii, "FII / DII flows"),
    "classify_alert": (job_classify_alert, "AI classification & alerts"),
    "digest_morning": (job_digest_morning, "Morning report (08:30)"),
    "digest_evening": (job_digest_evening, "Evening digest"),
    "movers": (job_movers, "Holdings movers (17:00)"),
    "ipos": (job_ipos, "IPOs"),
    "profiles": (job_profiles, "Stock profiles"),
    "maintenance": (job_maintenance, "Maintenance"),
    "nse_feed": (job_nse_feed, "NSE data feed (for hosts NSE blocks)"),
}


def run_job(name: str) -> dict:
    fn, _ = JOBS[name]
    with _lock:
        if name in _running:
            return {"status": "already running"}
        _running.add(name)
    run_id = db.execute("INSERT INTO job_runs (job, started_at, status) VALUES (?, ?, 'running')", (name, iso()))
    status, summary, error = "ok", None, None
    try:
        summary = fn()
    except Skip as s:
        status, summary = "skipped", {"reason": str(s)}
    except Exception as e:
        status, error = "error", f"{type(e).__name__}: {e}"
        log.error("Job %s failed: %s\n%s", name, e, traceback.format_exc())
    finally:
        with _lock:
            _running.discard(name)
    db.execute("UPDATE job_runs SET finished_at = ?, status = ?, summary = ?, error = ? WHERE id = ?",
               (iso(), status, db.dumps(summary) if summary is not None else None, error, run_id))
    if status == "skipped":  # keep the history readable: drop skip noise
        db.execute("DELETE FROM job_runs WHERE id = ?", (run_id,))
    return {"status": status, "summary": summary, "error": error}


def is_running() -> bool:
    return _scheduler is not None


def is_job_running(name: str) -> bool:
    return name in _running


def run_in_background(name: str) -> None:
    threading.Thread(target=run_job, args=(name,), daemon=True, name=f"job-{name}").start()


def interval_minutes() -> int:
    return int(settings.get("monitor.interval_minutes"))


def _next_run(name: str) -> str | None:
    j = _scheduler.get_job(name) if _scheduler else None
    return iso(j.next_run_time) if j and j.next_run_time else None


def status() -> list[dict]:
    out = []
    cycle_next = _next_run("cycle")
    for name, (_, label) in JOBS.items():
        last = db.one("SELECT * FROM job_runs WHERE job = ? ORDER BY id DESC LIMIT 1", (name,))
        if last:
            last["summary"] = db.loads(last["summary"])
        in_cycle = name in CYCLE_STEPS
        out.append({"job": name, "label": label, "running": name in _running, "last": last,
                    "next_run": cycle_next if in_cycle else _next_run(name), "in_cycle": in_cycle})
    return out


def reschedule_cycle() -> None:
    """Apply a new Settings → Monitoring interval without a restart."""
    if _scheduler and _scheduler.get_job("cycle"):
        _scheduler.reschedule_job("cycle", trigger="interval", minutes=interval_minutes())
        log.info("Monitor round now every %d minutes", interval_minutes())


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle
# ─────────────────────────────────────────────────────────────────────────────

def load_holidays() -> None:
    """NSE holidays: the list saved by the last calendar refresh, merged with the one shipped with the code
    (so a host that NSE blocks still knows them). Also used in website-only mode."""
    from datetime import date
    saved = db.loads((db.one("SELECT value FROM settings WHERE key='_internal.holidays'") or {}).get("value"), [])
    names = db.loads((db.one("SELECT value FROM settings WHERE key='_internal.holiday_names'") or {}).get("value"), {})
    hol = nse.bundled_holidays()
    for d in saved or []:
        hol.setdefault(date.fromisoformat(d), "")
    hol.update({date.fromisoformat(d): n for d, n in (names or {}).items() if n})
    if hol:
        timeutil.set_holidays(hol)


def start() -> BackgroundScheduler:
    global _scheduler
    if _scheduler:
        return _scheduler
    load_holidays()

    s = BackgroundScheduler(timezone=IST, job_defaults={"coalesce": True, "max_instances": 1,
                                                        "misfire_grace_time": 300})
    weekdays = "mon-fri"
    add = lambda name, trigger, **kw: s.add_job(run_job, trigger, args=[name], id=name, replace_existing=True, **kw)  # noqa: E731
    # First round shortly after start-up, then every N minutes.
    # misfire_grace_time: after the PC wakes from sleep, run one round straight away instead of waiting
    # for the next slot (coalesce keeps it to one round however many were missed).
    add("cycle", "interval", minutes=interval_minutes(), next_run_time=now_ist() + timedelta(seconds=15),
        misfire_grace_time=6 * 3600)
    add("profiles", "interval", hours=6)
    add("deals", "cron", day_of_week=weekdays, hour="17,19", minute=45)
    add("fii_dii", "cron", day_of_week=weekdays, hour="18,20", minute=30)
    add("digest_morning", "cron", day_of_week=weekdays, hour=8, minute=30)
    add("digest_evening", "cron", day_of_week=weekdays, hour=15, minute=45)
    add("movers", "cron", day_of_week=weekdays, hour=17, minute=0)
    add("ipos", "cron", day_of_week=weekdays, hour="9-19", minute=10)
    add("maintenance", "cron", hour=2, minute=30)
    s.start()
    _scheduler = s
    # First start ever: fetch symbol list, holidays, flows right away.
    if not db.scalar("SELECT COUNT(*) FROM symbols_master"):
        run_in_background("maintenance")
    if not db.scalar("SELECT COUNT(*) FROM market_flows"):
        run_in_background("fii_dii")
    log.info("Scheduler started: monitor round every %d min, %d jobs", interval_minutes(), len(s.get_jobs()))
    return s


def stop() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
