"""
Keeps the database small: every list holds only its newest N entries
(Settings → Monitoring → "Entries kept", 15 by default).

  events        newest N stories per stock (3 "also reported by" copies each), newest N filtered-out headlines
                per stock (those for a day at most); stocks no longer watched lose
                their log. Deleted headlines are remembered for SEEN_DAYS so they
                aren't fetched and classified again (no AI wasted).
  alerts        newest N, plus everything from the last ALERT_HOURS (so nothing is
                sent twice) and 52-week alerts for 5 days (their repeat window)
  job runs      newest N per job (the last good run of each job always stays:
                catch-up and cadences need it)
  analyses      newest N finished company analyses
  IPOs          open, upcoming and closed ones, plus the newest N listed ones;
                the offer-document text is dropped once shares list
  FII / DII     newest N days
  AI usage      newest N days

trim() runs at the end of every monitor round (a few quick deletes) and in the
nightly maintenance, which also compacts the SQLite file when a lot was freed.
"""

from __future__ import annotations

import logging

from stocksage import db, settings
from stocksage.events import store
from stocksage.ipo import listing as ipo_listing
from stocksage.timeutil import ago

log = logging.getLogger(__name__)

ALERT_HOURS = 48


def keep_entries() -> int:
    return int(settings.get("storage.keep_entries"))


def trim(keep: int | None = None) -> dict:
    """Delete everything beyond the newest `keep` entries of each list. Returns counts (only non-zero)."""
    keep = keep_entries() if keep is None else int(keep)
    out = {
        "events": store.prune(keep),
        "alerts": db.execute(
            """DELETE FROM alerts
               WHERE id NOT IN (SELECT id FROM (SELECT id FROM alerts ORDER BY id DESC LIMIT ?) newest)
                 AND created_at < ?
                 AND NOT (dedup_key LIKE '52w%' AND created_at >= ?)""",
            (keep, ago(hours=ALERT_HOURS), ago(days=5))),
        "job_runs": db.execute(
            """DELETE FROM job_runs
               WHERE status <> 'running'
                 AND id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY job ORDER BY id DESC) AS rn
                                            FROM job_runs) ranked WHERE rn > ?)
                 AND id NOT IN (SELECT last_ok FROM (SELECT MAX(id) AS last_ok FROM job_runs
                                                     WHERE status = 'ok' GROUP BY job) good)""",
            (keep,)),
        "analyses": db.execute(
            """DELETE FROM analyses
               WHERE status NOT IN ('processing', 'running')
                 AND id NOT IN (SELECT id FROM (SELECT id FROM analyses ORDER BY id DESC LIMIT ?) newest)""",
            (keep,)),
        "ipos": ipo_listing.trim(keep),
        "market_flows": db.execute(
            """DELETE FROM market_flows
               WHERE date NOT IN (SELECT date FROM (SELECT DISTINCT date FROM market_flows
                                                    ORDER BY date DESC LIMIT ?) newest)""", (keep,)),
        "llm_usage": db.execute(
            """DELETE FROM llm_usage
               WHERE day NOT IN (SELECT day FROM (SELECT DISTINCT day FROM llm_usage
                                                  ORDER BY day DESC LIMIT ?) newest)""", (keep,)),
    }
    return {k: v for k, v in out.items() if v}


def compact() -> str:
    """Give freed space back to the disk (SQLite only; hosted Postgres does this itself)."""
    if db.is_postgres():
        return "skipped: Postgres"
    free, total = db.free_space()
    if not total or (free < 512 * 1024 and free < total * 0.25):
        return "not needed"
    db.vacuum()
    log.info("Database compacted: %.1f MB freed", free / 1e6)
    return f"freed {free / 1e6:.1f} MB"
