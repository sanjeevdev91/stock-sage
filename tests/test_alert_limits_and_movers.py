"""Daily alert limit, retention of every list, the 17:00 holdings report, AI cadence. Offline."""

from datetime import date, datetime

import pytest

from stocksage import db, llm, retention, scheduler, settings, timeutil
from stocksage.alerts import dispatcher, movers
from stocksage.events import store
from stocksage.events.sources import google_news
from stocksage.ipo import listing
from stocksage.market import prices
from stocksage.timeutil import IST, ago, iso

DAY = date(2026, 12, 23)  # a Wednesday


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def _stock(sym: str, watch: bool = True) -> None:
    db.execute("INSERT OR IGNORE INTO stocks (symbol, yahoo, name, news_query, aliases, updated_at) "
               "VALUES (?, ?, ?, ?, ?, ?)", (sym, f"{sym}.NS", f"{sym.title()} Industries Ltd", f'"{sym}" share',
                                            db.dumps([sym, f"{sym.title()} Industries"]), iso()))
    if watch:
        db.execute("INSERT OR IGNORE INTO watchlist (symbol, alerts_enabled, added_at) VALUES (?, 1, ?)",
                   (sym, ago(days=3)))


HEADLINES = ["wins ₹900 crore railway contract", "Q3 profit jumps 40% on strong demand", "board approves 1:2 bonus issue",
             "promoter raises stake via open market purchase", "bags defence export deal from Philippines",
             "to acquire German robotics maker", "gets USFDA nod for cancer drug", "CEO resigns with immediate effect",
             "faces GST demand notice", "plans ₹2,000 crore QIP"]


def _event(sym: str, n, *, impact="high", confidence=0.95, hours_ago=1.0, title=None, move=4.0,
           sentiment="bullish") -> int:
    title = title or f"{sym} {HEADLINES[n] if isinstance(n, int) else HEADLINES[len(str(n)) % len(HEADLINES)]}"
    return store.save({
        "symbol": sym, "source_type": "news", "source": "Test", "title": title,
        "url": None, "published_at": ago(hours=hours_ago), "content_hash": store.make_hash(sym, f"cap{n}"),
        "status": "done", "relevant": 1, "impact": impact, "sentiment": sentiment, "confidence": confidence,
        "expected_move": move,
        "category": "order_contract", "reasoning": "Big order.", "fetched_at": iso(),
    })


def _wipe():
    for t in ("alerts", "events", "holdings", "quotes", "job_runs", "analyses", "market_flows", "llm_usage"):
        db.execute(f"DELETE FROM {t}")


@pytest.fixture()
def clean():
    timeutil.set_holidays(set())
    _wipe()
    yield
    _wipe()
    db.execute("DELETE FROM watchlist WHERE symbol LIKE 'CAP%' OR symbol LIKE 'MOV%'")
    db.execute("DELETE FROM stocks WHERE symbol LIKE 'CAP%' OR symbol LIKE 'MOV%'")
    db.execute("DELETE FROM seen_hashes")
    db.execute("DELETE FROM ipos")
    for key in ("alerts.max_per_day", "alerts.price_enabled", "movers.threshold_pct", "alerts.direction",
                "alerts.min_move_pct", "digest.morning_enabled", dispatcher._REPORT_KEY):
        db.execute("DELETE FROM settings WHERE key = ?", (key,))


# ── Only news that can move a stock 3%+ reaches the phone ────────────────

def _logged() -> set:
    return {r["event_id"] for r in db.query("SELECT event_id FROM alerts WHERE kind = 'event' AND status = 'logged'")}


def test_alert_defaults():
    assert settings.get("alerts.min_move_pct") == 3.0
    assert settings.get("alerts.min_confidence") == 0.85
    assert settings.get("alerts.direction") == "both"
    assert settings.get("alerts.max_per_day") == 10                 # only a safety limit
    assert settings.get("alerts.price_enabled") is False           # the 17:00 report covers big moves
    with pytest.raises(ValueError):
        settings.update({"alerts.direction": "up"})


def test_only_news_likely_to_move_the_stock_3pct_is_alerted(clean, monkeypatch):
    monkeypatch.setattr(dispatcher, "now_ist", lambda: at(11))
    dispatcher._report_done(DAY)                                    # this morning's report went out
    _stock("CAPA")
    fall = _event("CAPA", 0, move=4, sentiment="bearish", confidence=0.9)
    rise = _event("CAPA", 1, move=6, confidence=0.88)
    small = _event("CAPA", 2, move=2.5, sentiment="bearish", confidence=0.95)   # too small a move
    unsure = _event("CAPA", 3, move=8, confidence=0.80)                         # AI not sure enough
    flat = _event("CAPA", 4, move=5, sentiment="neutral")                       # no direction
    out = dispatcher.dispatch_events()
    assert out["logged"] == 2 and _logged() == {fall, rise}         # Telegram off in tests: logged
    first = db.one("SELECT message FROM alerts WHERE status = 'logged' ORDER BY id LIMIT 1")["message"]
    assert "🚀 <b>Could rise ~6%</b> · 88% confidence" in first     # biggest move first
    fall_msg = db.one("SELECT message FROM alerts WHERE event_id = ?", (fall,))["message"]
    assert "⚠️ <b>Could fall ~4%</b>" in fall_msg
    assert not db.one("SELECT 1 FROM alerts WHERE event_id IN (?, ?, ?)", (small, unsure, flat))
    assert dispatcher.dispatch_events()["logged"] == 0              # never twice

    # Exit warnings only.
    settings.update({"alerts.direction": "down"})
    up = _event("CAPA", 5, move=7)
    down = _event("CAPA", 6, move=3.5, sentiment="bearish")
    dispatcher.dispatch_events()
    assert down in _logged() and up not in _logged()

    # The safety limit stops a flood.
    settings.update({"alerts.direction": "both", "alerts.max_per_day": 3})
    _event("CAPA", 7, move=9)
    out = dispatcher.dispatch_events()                              # 3 already sent: the rise and this one wait
    assert out.get("limited") == 2 and "safety limit of 3" in db.one(
        "SELECT message FROM alerts WHERE status = 'skipped' ORDER BY id DESC LIMIT 1")["message"]


def test_after_5pm_news_waits_for_one_morning_report(clean, monkeypatch):
    clock = {"now": at(18)}
    monkeypatch.setattr(dispatcher, "now_ist", lambda: clock["now"])
    _stock("CAPA")
    _stock("CAPB")
    fall = _event("CAPA", 0, move=5, sentiment="bearish", confidence=0.92)
    rise = _event("CAPB", 1, move=4, confidence=0.9)
    _event("CAPB", 2, move=1.5)                                     # not worth a move: left out
    assert dispatcher.dispatch_events()["held"] == "for the 08:30 morning report"
    assert not db.one("SELECT 1 FROM alerts")

    clock["now"] = at(8, 31, day=date(2026, 12, 24))                # next trading morning
    assert dispatcher.dispatch_events()["held"] == "the morning report goes first"
    assert dispatcher.morning_report() == {"result": "logged", "items": 2}
    msg = db.one("SELECT message FROM alerts WHERE kind = 'digest'")["message"]
    assert "Morning report" in msg and "News since Wed 8:30 am" in msg
    assert msg.index("Could fall") < msg.index("Could rise")        # exit warnings first
    assert "<b>CAPA</b> ~5% · 92% sure" in msg and "<b>CAPB</b> ~4%" in msg
    assert db.scalar("SELECT COUNT(*) FROM alerts WHERE status = 'reported'") == 2
    assert dispatcher.morning_report() == {"result": "duplicate"}
    clock["now"] = at(9, 30, day=date(2026, 12, 24))
    assert dispatcher.dispatch_events()["logged"] == 0              # not sent again one by one
    assert {fall, rise} == {r["event_id"] for r in db.query("SELECT event_id FROM alerts WHERE status = 'reported'")}


def test_a_quiet_night_sends_nothing_and_a_missed_report_is_sent_later(clean, monkeypatch):
    clock = {"now": at(8, 30, day=date(2026, 12, 24))}
    monkeypatch.setattr(dispatcher, "now_ist", lambda: clock["now"])
    _stock("CAPA")
    _event("CAPA", 0, move=1.0)
    assert dispatcher.morning_report() == {"result": "nothing worth a move", "items": 0}
    assert not db.one("SELECT 1 FROM alerts")

    # Next day the PC was off at 08:30: the first round after 08:45 sends the report.
    clock["now"] = at(10, day=date(2026, 12, 25))                    # (no holidays set in tests)
    late = _event("CAPA", 1, move=6, sentiment="bearish")
    out = dispatcher.dispatch_events()
    assert out["logged"] == 0
    assert db.one("SELECT 1 FROM alerts WHERE dedup_key = 'report:morning:2026-12-25'")
    assert db.one("SELECT status FROM alerts WHERE event_id = ?", (late,))["status"] == "reported"


def test_rule_based_insider_trades_alert_only_when_big(clean):
    from stocksage.events.sources import nse_feeds
    sell = {"personCategory": "Promoters", "acqMode": "Market Sale", "tdpTransactionType": "Sell"}
    assert nse_feeds._insider_move(sell, "high", -1.5) == 3.0       # promoter sold 1.5% of the company
    assert nse_feeds._insider_move(sell, "high", -0.3) < 3
    assert nse_feeds._insider_move({**sell, "acqMode": "Invocation of pledge"}, "high", 0) == 5.0
    assert store.rule_result(True, "neutral", "low", 0.8, "other", "x")["expected_move"] < 1


def test_price_alerts_are_off_by_default_and_share_the_limit(clean, monkeypatch):
    monkeypatch.setattr(dispatcher, "now_ist", lambda: at(11))
    _stock("CAPP")
    db.upsert("quotes", {"symbol": "CAPP", "price": 110.0, "prev_close": 100.0, "change_pct": 10.0,
                         "volume": 50.0, "avg_volume": 10.0, "updated_at": iso()}, "symbol")
    assert dispatcher.dispatch_price_alerts() == {"sent": 0, "disabled": True}
    settings.update({"alerts.price_enabled": True, "alerts.max_per_day": 1})
    out = dispatcher.dispatch_price_alerts()
    assert out["logged"] == 1 and out["limited"] == 1                 # big move sent, volume spike over the limit
    assert db.scalar("SELECT COUNT(*) FROM alerts WHERE kind = 'price'") == 1


# ── Every list keeps its newest 15 ────────────────────────────────────────

def _alert(key: str, created_at: str) -> None:
    db.execute("INSERT INTO alerts (kind, title, dedup_key, status, created_at) VALUES ('event', 't', ?, 'sent', ?)",
               (key, created_at))


def test_trim_keeps_the_newest_entries_of_every_list(clean):
    for n in range(30):
        _alert(f"old:{n}", ago(days=10 - n * 0.1))
    _alert("52wh:X:1", ago(days=3))
    _alert("price:X:1", ago(days=3))
    for n in range(20):                                   # a busy two days
        _alert(f"new:{n}", ago(hours=40 - n * 2))
    db.execute("INSERT INTO job_runs (job, started_at, status) VALUES ('deals', ?, 'ok')", (ago(days=5),))
    for n in range(20):
        db.execute("INSERT INTO job_runs (job, started_at, status) VALUES ('deals', ?, 'error')", (ago(hours=20 - n),))
        db.execute("INSERT INTO job_runs (job, started_at, status) VALUES ('news', ?, 'ok')", (ago(hours=20 - n),))
        db.execute("INSERT INTO analyses (title, source, status, created_at, updated_at) VALUES ('a', 'ticker', ?, ?, ?)",
                   ("processing" if n == 0 else "done", iso(), iso()))
        db.execute("INSERT INTO market_flows (date, category, net) VALUES (?, 'FII', 1)", (f"2026-11-{n + 1:02d}",))
        db.execute("INSERT INTO llm_usage (day, provider, model, requests, failures, tokens) VALUES (?, 'groq', 'm', 1, 0, 1)",
                   (f"2026-11-{n + 1:02d}",))

    out = retention.trim(keep=15)

    assert db.scalar("SELECT COUNT(*) FROM alerts WHERE dedup_key LIKE 'new:%'") == 20  # last 48 h: dedup
    assert db.one("SELECT 1 FROM alerts WHERE dedup_key = '52wh:X:1'")                  # 52-week repeat window
    assert db.scalar("SELECT COUNT(*) FROM alerts") == 21
    assert db.scalar("SELECT COUNT(*) FROM job_runs WHERE job = 'news'") == 15
    # Twenty failures in a row don't erase the last good run (catch-up needs it).
    assert db.scalar("SELECT COUNT(*) FROM job_runs WHERE job = 'deals'") == 16
    assert scheduler._last_ok("deals") is not None
    assert db.scalar("SELECT COUNT(*) FROM analyses") == 16                             # + the one still running
    assert db.scalar("SELECT MIN(date) FROM market_flows") == "2026-11-06"
    assert db.scalar("SELECT COUNT(DISTINCT day) FROM llm_usage") == 15
    assert out["alerts"] == 31 and out["job_runs"] == 10 and out["analyses"] == 4
    assert retention.trim(keep=15) == {}


def test_trim_keeps_the_newest_listed_ipos(clean, monkeypatch):
    monkeypatch.setattr(listing, "ist_today", lambda: DAY)
    monkeypatch.setattr(listing, "now_ist", lambda: at(11))
    for n in range(18):
        d = f"2026-12-{n + 1:02d}"
        db.upsert("ipos", {"symbol": f"OLD{n}", "name": f"Old {n}", "kind": "mainboard", "start_date": d,
                           "end_date": d, "listing_date": d, "prospectus": '{"sections": {}}', "updated_at": iso()},
                  "symbol")
    db.upsert("ipos", {"symbol": "OPENNOW", "name": "Open", "kind": "mainboard", "start_date": "2026-12-22",
                       "end_date": "2026-12-24", "prospectus": '{"sections": {}}', "updated_at": iso()}, "symbol")
    assert listing.trim(15) == 3
    left = {r["symbol"] for r in db.query("SELECT symbol FROM ipos")}
    assert "OPENNOW" in left and {"OLD0", "OLD1", "OLD2"}.isdisjoint(left) and len(left) == 16
    assert db.scalar("SELECT COUNT(*) FROM ipos WHERE prospectus IS NOT NULL") == 1   # only the open one keeps it


def test_compact_gives_space_back_only_when_worth_it(clean):
    if db.is_postgres():
        assert retention.compact() == "skipped: Postgres"
        return
    retention.compact()
    db.executemany("INSERT INTO alerts (kind, title, message, dedup_key, status, created_at) "
                   "VALUES ('event', 't', ?, ?, 'sent', ?)", [("x" * 2000, f"big:{n}", iso()) for n in range(1500)])
    db.execute("DELETE FROM alerts")
    assert retention.compact().startswith("freed")
    assert retention.compact() == "not needed"


# ── 17:00 holdings report ─────────────────────────────────────────────────

def _quotes(**changes):
    out = {"NIFTY": {"symbol": "NIFTY", "price": 25000.0, "prev_close": 25100.0, "change_pct": -0.4}}
    for sym, chg in changes.items():
        prev = 100.0
        out[sym] = {"symbol": sym, "price": round(prev * (1 + chg / 100), 2), "prev_close": prev, "change_pct": chg}
    return out


@pytest.fixture()
def holdings(clean, monkeypatch):
    for sym, qty in (("MOVUP", 10), ("MOVDN", 4), ("MOVFLAT", 100)):
        _stock(sym)
        db.execute("INSERT INTO holdings (symbol, qty, avg_cost, updated_at) VALUES (?, ?, 90, ?)", (sym, qty, iso()))
    monkeypatch.setattr(movers, "now_ist", lambda: at(17))
    monkeypatch.setattr(prices, "update_quotes", lambda syms: _quotes(MOVUP=4.5, MOVDN=-3.2, MOVFLAT=1.1))
    monkeypatch.setattr(google_news, "fetch", lambda stock, window="1d": [
        {"title": f"{stock['symbol']} share price today live updates - Site"},           # noise: ignored
        {"title": f"{stock['symbol']} bags Rs 500 crore defence order - Mint"}] if stock["symbol"] == "MOVUP" else [])
    _event("MOVDN", "q3", impact="high", title="MOVDN Q3 profit falls 30% on weak demand", hours_ago=3)


def test_movers_report_explains_each_big_move(holdings, monkeypatch):
    seen = {}

    def fake(system, user, *, task, max_tokens, validate):
        seen["payload"] = db.loads(user)
        answer = {"items": [{"symbol": "MOVUP", "why": "Won a ₹500 crore defence order today."},
                            {"symbol": "MOVDN", "why": "Q3 profit fell 30% on weak demand."}]}
        validate(answer)
        return answer, "groq:test"
    monkeypatch.setattr(llm, "any_configured", lambda: True)
    monkeypatch.setattr(llm, "complete_json", fake)

    out = movers.send_report()
    assert out == {"result": "logged", "movers": 2, "ai": "groq:test"}
    stocks_sent = seen["payload"]["stocks"]
    assert [s["symbol"] for s in stocks_sent] == ["MOVUP", "MOVDN"]                  # biggest move first
    assert stocks_sent[0]["headlines_and_filings"] == ["News: MOVUP bags Rs 500 crore defence order"]
    assert stocks_sent[1]["headlines_and_filings"] == ["News: MOVDN Q3 profit falls 30% on weak demand"]
    assert seen["payload"]["nifty_50_change_pct"] == -0.4
    msg = db.one("SELECT message FROM alerts WHERE kind = 'movers'")["message"]
    assert "MOVFLAT" not in msg and "Nifty 50 25,000 (-0.40%)" in msg
    assert "🟢 <b>MOVUP</b> +4.50%" in msg and "Your 10 shares: +₹45 today" in msg
    assert "🔴 <b>MOVDN</b> -3.20%" in msg and "Your 4 shares: −₹13 today" in msg
    assert "defence order" in msg and "Net effect of these moves: <b>+₹32</b>" in msg
    assert movers.send_report() == {"result": "duplicate"}                            # once a day


def test_movers_report_without_ai_and_on_a_quiet_day(holdings, monkeypatch):
    monkeypatch.setattr(llm, "any_configured", lambda: False)
    assert movers.send_report()["result"] == "logged"
    msg = db.one("SELECT message FROM alerts WHERE kind = 'movers'")["message"]
    assert "Latest: MOVUP bags Rs 500 crore defence order" in msg
    db.execute("DELETE FROM alerts")
    monkeypatch.setattr(prices, "update_quotes", lambda syms: _quotes(MOVUP=1.0, MOVDN=-0.5, MOVFLAT=2.9))
    assert movers.send_report() == {"result": "quiet day", "movers": 0}               # nothing sent
    assert not db.one("SELECT 1 FROM alerts")
    settings.update({"movers.threshold_pct": 2.5})
    monkeypatch.setattr(google_news, "fetch", lambda stock, window="1d": [])
    assert movers.send_report()["movers"] == 1
    msg = db.one("SELECT message FROM alerts WHERE kind = 'movers'")["message"]
    assert "No company news found today; it most likely moved with the market" in msg and "Nifty -0.4%" in msg


def test_movers_job_runs_on_trading_days_and_is_caught_up(clean, monkeypatch):
    monkeypatch.setattr(scheduler.timeutil, "is_trading_day", lambda d=None: True)
    monkeypatch.setattr(scheduler, "now_ist", lambda: at(18))
    ran = []
    monkeypatch.setattr(scheduler, "run_job", lambda name: ran.append(name) or {"status": "ok"})
    db.execute("INSERT INTO market_flows (date, category, net) VALUES ('2026-12-23', 'FII', 1)")
    for job in ("deals", "maintenance", "digest_morning", "digest_evening"):
        db.execute("INSERT INTO job_runs (job, started_at, status) VALUES (?, ?, 'ok')", (job, iso(at(17, 50))))
    assert scheduler.catch_up() == ["movers"]                                          # missed 17:00, before 21:00
    monkeypatch.setattr(scheduler, "now_ist", lambda: at(21, 30))
    assert scheduler.catch_up() == []                                                  # too late to be useful
    assert "movers" in scheduler.JOBS


# ── AI cadence: every round in market hours, every 3 hours otherwise ──────

def test_classification_is_batched_outside_market_hours(clean, monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler.pipeline, "classify_pending", lambda: calls.append(1) or {"classified": 0})
    monkeypatch.setattr(scheduler.dispatcher, "dispatch_events", lambda: {"sent": 0})
    monkeypatch.setattr(scheduler.timeutil, "is_trading_day", lambda d=None: True)
    monkeypatch.setattr(scheduler, "now_ist", lambda: at(22))
    assert scheduler.run_job("classify_alert")["status"] == "ok"         # never ran: runs now
    assert scheduler.run_job("classify_alert")["status"] == "skipped"    # then waits ~3 h
    db.execute("UPDATE job_runs SET started_at = ? WHERE job = 'classify_alert'", (ago(hours=3),))
    assert scheduler.run_job("classify_alert")["status"] == "ok"
    monkeypatch.setattr(scheduler, "now_ist", lambda: at(10))
    assert scheduler.run_job("classify_alert")["status"] == "ok"         # market hours: every round
    assert len(calls) == 3


def test_classifier_reads_the_expected_move():
    from stocksage.events import classifier
    base = {"relevant": True, "sentiment": "bearish", "impact": "high", "confidence": 0.9, "category": "results"}
    assert classifier._clean({**base, "expected_move_pct": "-6.5"})["expected_move"] == 6.5   # size, either way
    assert classifier._clean(base)["expected_move"] == 2.0          # no estimate: typical for "high", below 3%
    assert classifier._clean({**base, "relevant": False, "expected_move_pct": 9})["expected_move"] == 0.0
    assert "expected_move_pct" in classifier.SYSTEM
