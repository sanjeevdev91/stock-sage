"""Closed-market days, the morning report after a holiday, mutual funds in the portfolio, IPO GMP. Offline."""

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from stocksage import db, scheduler, timeutil
from stocksage.alerts import dispatcher
from stocksage.events import store
from stocksage.ipo import advisor, listing
from stocksage.market import mutual_funds as mf, prices
from stocksage.portfolio import engine, importer
from stocksage.portfolio.models import AnalyseRequest, Holding
from stocksage.timeutil import IST, ago, iso, ist_today

THU, FRI, SAT, MON = date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28)  # 25th: Christmas


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


@pytest.fixture()
def christmas():
    timeutil.set_holidays({FRI}, {FRI: "Christmas"})
    yield
    timeutil.set_holidays(set())


@pytest.fixture()
def clock(monkeypatch):
    """One clock for timeutil, the scheduler and the dispatcher."""
    now = {"t": at(THU, 12)}
    for mod in (timeutil, scheduler, dispatcher):
        monkeypatch.setattr(mod, "now_ist", lambda: now["t"])
    return now


# ── No "today" change when there is no session today ─────────────────────

def test_session_rules_around_a_holiday(christmas, clock):
    assert timeutil.holiday_name(FRI) == "Christmas" and timeutil.holiday_name(THU) is None
    clock["t"] = at(THU, 9, 10)                               # trading day, before the open
    assert not timeutil.session_started()
    assert timeutil.last_session_date().isoformat() == "2026-12-23"
    clock["t"] = at(THU, 9, 20)
    assert timeutil.session_started() and timeutil.last_session_date() == THU
    assert timeutil.next_session_date() == THU
    clock["t"] = at(THU, 16)
    assert timeutil.next_session_date() == MON                # Fri holiday, then the weekend
    clock["t"] = at(FRI, 11)                                  # Christmas: closed all day
    assert not timeutil.session_started()
    assert timeutil.last_session_date() == THU and timeutil.next_session_date() == MON
    assert timeutil.last_session_close() == at(THU, 15, 45)


def test_a_quote_shows_todays_move_only_during_or_after_todays_session(christmas, clock):
    quote = lambda ts: {"price": 100.0, "prev_close": 100.25, "change_pct": -0.25, "updated_at": iso(ts)}  # noqa: E731
    clock["t"] = at(FRI, 11)
    q = prices.for_display(quote(at(FRI, 10)))               # fetched on the holiday: Thursday's move
    assert q["change_pct"] is None and q["day_live"] is False
    clock["t"] = at(THU, 11)
    q = prices.for_display(quote(at(THU, 10, 55)))
    assert q["change_pct"] == -0.25 and q["day_live"] is True
    clock["t"] = at(THU, 9, 5)                                # before the open: yesterday's close
    assert prices.for_display(quote(at(THU, 9, 0)))["change_pct"] is None
    clock["t"] = at(MON, 11)                                  # Monday, but the quote is still from Thursday
    assert prices.for_display(quote(at(THU, 16)))["change_pct"] is None


def test_market_api_has_no_day_change_on_a_holiday(christmas, clock):
    from fastapi.testclient import TestClient
    from stocksage.api.app import create_app
    db.upsert("quotes", {"symbol": "NIFTY", "price": 25000.0, "prev_close": 25060.0, "change_pct": -0.24,
                         "updated_at": iso(at(THU, 16))}, "symbol")
    try:
        clock["t"] = at(FRI, 11)
        m = TestClient(create_app()).get("/api/market").json()
        nifty = next(i for i in m["indices"] if i["key"] == "NIFTY")
        assert m["session_live"] is False and m["holiday"] == "Christmas"
        assert m["last_session"] == "2026-12-24" and m["next_session"] == "2026-12-28"
        assert nifty["price"] == 25000.0 and nifty["change_pct"] is None and nifty["day_live"] is False
    finally:
        db.execute("DELETE FROM quotes WHERE symbol = 'NIFTY'")


# ── Holidays are quiet; the next morning report covers them ──────────────

def _ok(job: str, when: datetime) -> None:
    db.execute("INSERT INTO job_runs (job, started_at, status) VALUES (?, ?, 'ok')", (job, iso(when)))


def test_holiday_cadence(christmas, clock, monkeypatch):
    db.execute("DELETE FROM job_runs")
    calls = []
    monkeypatch.setattr(scheduler.pipeline, "ingest_news", lambda window="1d": calls.append(("news", window)) or {})
    monkeypatch.setattr(scheduler.prices, "update_quotes", lambda syms: calls.append(("quotes",)) or {})
    monkeypatch.setattr(scheduler.dispatcher, "dispatch_price_alerts", lambda: {})
    try:
        clock["t"] = at(FRI, 12)
        _ok("news", datetime.now(IST) - timedelta(hours=2))           # (cadence checks use the real clock)
        assert scheduler.run_job("news")["status"] == "skipped"       # holiday: every 3 hours
        db.execute("UPDATE job_runs SET started_at = ? WHERE job = 'news'", (iso(datetime.now(IST) - timedelta(hours=3)),))
        assert scheduler.run_job("news")["status"] == "ok"

        _ok("quotes", at(THU, 16, 5))                                 # Thursday's close already fetched
        assert scheduler.run_job("quotes")["status"] == "skipped"
        db.execute("UPDATE job_runs SET started_at = ? WHERE job = 'quotes'", (iso(at(THU, 15, 10)),))
        assert scheduler.run_job("quotes")["status"] == "ok"          # once, for the closing prices
        assert scheduler.run_job("quotes")["status"] == "skipped"

        _ok("deals", at(THU, 17, 45))
        assert scheduler.run_job("deals")["status"] == "skipped"      # no deals on a holiday
        assert scheduler.run_job("digest_evening")["status"] == "skipped"
        assert [c[0] for c in calls] == ["news", "quotes"]
    finally:
        db.execute("DELETE FROM job_runs")


def test_news_window_widens_after_a_long_gap(clock):
    db.execute("DELETE FROM job_runs")
    try:
        clock["t"] = at(MON, 8, 30)
        _ok("news", at(FRI, 20))                                      # PC off over the weekend
        assert scheduler._window_days("news", 1) == 3
        _ok("news", at(MON, 7, 30))
        assert scheduler._window_days("news", 1) == 1
    finally:
        db.execute("DELETE FROM job_runs")


def _watch(sym: str) -> None:
    db.execute("INSERT OR IGNORE INTO stocks (symbol, yahoo, name, news_query, aliases, updated_at) VALUES (?,?,?,?,?,?)",
               (sym, f"{sym}.NS", f"{sym.title()} Ltd", f'"{sym}"', db.dumps([sym]), iso()))
    db.execute("INSERT OR IGNORE INTO watchlist (symbol, alerts_enabled, added_at) VALUES (?, 1, ?)", (sym, ago(days=20)))


def _news(sym: str, title: str, when: datetime, move=5.0, sentiment="bearish") -> int:
    return store.save({"symbol": sym, "source_type": "news", "source": "Test", "title": title, "url": None,
                       "published_at": iso(when), "content_hash": store.make_hash(sym, title), "status": "done",
                       "relevant": 1, "impact": "high", "sentiment": sentiment, "confidence": 0.92, "expected_move": move,
                       "category": "results", "reasoning": "Big news.", "fetched_at": iso(when)})


@pytest.fixture()
def report_db():
    for t in ("alerts", "events"):
        db.execute(f"DELETE FROM {t}")
    db.execute("DELETE FROM settings WHERE key = ?", (dispatcher._REPORT_KEY,))
    yield
    for t in ("alerts", "events"):
        db.execute(f"DELETE FROM {t}")
    db.execute("DELETE FROM settings WHERE key = ?", (dispatcher._REPORT_KEY,))
    db.execute("DELETE FROM watchlist WHERE symbol LIKE 'HOL%'")
    db.execute("DELETE FROM stocks WHERE symbol LIKE 'HOL%'")


def test_holiday_news_waits_for_the_next_trading_mornings_report(christmas, clock, report_db):
    _watch("HOLA")
    _watch("HOLB")
    dispatcher._report_done(THU)                                       # Thursday's report went out
    clock["t"] = at(FRI, 11)                                          # Christmas: nothing is sent
    fall = _news("HOLA", "HOLA Q3 profit falls 40% on weak demand", at(FRI, 10))
    again = _news("HOLA", "HOLA Q3 profit falls 40% as demand weakens", at(FRI, 10, 30))   # same story, other outlet
    rise = _news("HOLB", "HOLB wins Rs 900 crore railway order", at(SAT, 9), sentiment="bullish")
    assert dispatcher.dispatch_events()["held"] == "for the 08:30 morning report"
    assert dispatcher.morning_report()["result"] == "skipped"          # no report on a holiday
    assert not db.one("SELECT 1 FROM alerts")

    clock["t"] = at(MON, 8, 30)
    assert dispatcher.morning_report() == {"result": "logged", "items": 2}
    msg = db.one("SELECT message FROM alerts WHERE kind = 'digest'")["message"]
    assert "News since Thu 8:30 am" in msg
    assert "Includes the market holiday: Fri 25 Dec (Christmas) and the weekend." in msg
    assert msg.count("<b>HOLA</b>") == 1                              # the repeat is folded in
    reported = {r["event_id"] for r in db.query("SELECT event_id FROM alerts WHERE status = 'reported'")}
    assert reported == {fall, again, rise}


def test_a_missed_trading_day_is_covered_by_the_next_report(clock, report_db):
    timeutil.set_holidays(set())
    _watch("HOLA")
    dispatcher._report_done(date(2026, 12, 22))                        # Tue's report; Wed the PC was off all day
    old = _news("HOLA", "HOLA promoter pledges 30% stake", at(date(2026, 12, 22), 19))
    clock["t"] = at(THU, 8, 30)
    out = dispatcher.morning_report()
    assert out["items"] == 1 and db.one("SELECT status FROM alerts WHERE event_id = ?", (old,))["status"] == "reported"
    assert "News since Tue 8:30 am" in db.one("SELECT message FROM alerts WHERE kind = 'digest'")["message"]


# ── Mutual funds ─────────────────────────────────────────────────────────

NAVALL = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date

Open Ended Schemes(Equity Scheme - Flexi Cap Fund)

PPFAS Mutual Fund

122639;INF879O01027;-;Parag Parikh Flexi Cap Fund;Direct Plan;Growth;95.6431;24-Dec-2026
122640;INF879O01019;-;Parag Parikh Flexi Cap Fund;Regular Plan;Growth;86.9819;24-Dec-2026

Open Ended Schemes(Debt Scheme - Liquid Fund)

HDFC Mutual Fund

119091;INF179KB1HP9;-;HDFC Liquid Fund;Direct Plan;Growth Option;5012.11;24-Dec-2026

Open Ended Schemes(Hybrid Scheme - Aggressive Hybrid Fund)

SBI Mutual Fund

119609;INF200K01T28;-;SBI Equity Hybrid Fund;Direct Plan;Growth;320.5;24-Dec-2026

Open Ended Schemes(Other Scheme - Index Funds)

UTI Mutual Fund

120716;INF789F01XA0;-;UTI Nifty 50 Index Fund;Direct Plan;Growth;180.2;24-Dec-2026

Open Ended Schemes(Other Scheme - FoF Domestic)

SBI Mutual Fund

119788;INF200K01UB8;-;SBI Gold Fund;Direct Plan;Growth;30.1;24-Dec-2026

Close Ended Schemes(Income)

Old Mutual Fund

100001;-;-;Old Fixed Term Plan Series 1;-;-;10.2;01-Jan-2020
"""


@pytest.fixture()
def funds(monkeypatch):
    monkeypatch.setattr(mf, "_funds", mf.parse_navall(NAVALL))
    monkeypatch.setattr(mf, "_loaded_at", __import__("time").time())


def test_amfi_list_is_parsed_and_classified(funds):
    f = mf.get("MF:122639")
    assert f["name"] == "Parag Parikh Flexi Cap Fund - Direct Plan - Growth" and f["amc"] == "PPFAS Mutual Fund"
    assert f["nav"] == 95.6431 and f["nav_date"] == "2026-12-24"
    assert (f["asset_class"], f["cap_class"], f["equity_share"]) == ("Equity", "Multi cap", 1.0)
    assert mf.get("MF:119091")["asset_class"] == "Debt"
    hybrid = mf.get("MF:119609")
    assert hybrid["asset_class"] == "Hybrid" and hybrid["equity_share"] == 0.75
    assert mf.get("MF:120716")["cap_class"] == "Large cap"
    assert mf.get("MF:119788")["asset_class"] == "Gold"
    assert [r["symbol"] for r in mf.search("parag parikh flexi")] == ["MF:122639", "MF:122640"]   # direct first
    assert mf.search("old fixed term") == []                         # closed-ended: not offered
    assert mf.search("122639")[0]["symbol"] == "MF:122639"


def test_broker_fund_rows_are_matched_to_schemes(funds):
    assert importer.resolve("Parag Parikh Flexi Cap Fund - Direct Plan - Growth")["symbol"] == "MF:122639"
    assert importer.resolve("PARAG PARIKH FLEXI CAP FUND DIRECT GROWTH")["matched"] == "fund"
    rows = importer._frame_to_rows(pd.DataFrame({"Scheme Name": ["HDFC Liquid Fund Direct Growth"],
                                                 "Units": [10.0], "Invested Value": [49000.0]}))
    assert rows == [{"name": "HDFC Liquid Fund Direct Growth", "qty": 10.0, "avg_cost": 4900.0}]


def test_portfolio_with_stocks_and_funds(funds, monkeypatch):
    days = pd.bdate_range("2025-12-01", "2026-12-24")
    n = len(days)
    import numpy as np
    rng = np.random.default_rng(7)
    nifty = pd.Series(20000 * np.cumprod(1 + rng.normal(0.0004, 0.01, n)), index=days)
    stock = pd.Series(500 * np.cumprod(1 + rng.normal(0.0005, 0.02, n)), index=days)
    flexi = pd.Series(80 * np.cumprod(1 + rng.normal(0.0004, 0.009, n)), index=days)
    liquid = pd.Series(4800 * np.cumprod(1 + np.full(n, 0.00025)), index=days)
    monkeypatch.setattr(engine.stocks, "ensure", lambda s: {"symbol": s, "name": "Test Stock Ltd", "sector": "Industrials"})
    monkeypatch.setattr(engine.market, "company_info", lambda s: {"sector": "Industrials", "market_cap": 5e11})
    monkeypatch.setattr(engine.market, "fetch_quotes", lambda syms: {})
    monkeypatch.setattr(engine.market, "history", lambda t, **k: pd.DataFrame({"TST.NS": stock, "^NSEI": nifty}))
    monkeypatch.setattr(engine, "yahoo_symbol", lambda s: "TST.NS")
    monkeypatch.setattr(mf, "history", lambda code: {122639: flexi, 119091: liquid}[code])
    monkeypatch.setattr(engine.stress, "historical", lambda rows: [])
    req = AnalyseRequest(holdings=[Holding(symbol="TST", qty=100, avg_cost=400),
                                   Holding(symbol="MF:122639", qty=1000, avg_cost=70),
                                   Holding(symbol="MF:119091", qty=10, avg_cost=4700)], age=30, save=False)
    a = engine.analyse(req)
    kinds = {h["symbol"]: h["kind"] for h in a["holdings"]}
    assert kinds == {"TST": "stock", "MF:122639": "fund", "MF:119091": "fund"}
    fund = next(h for h in a["holdings"] if h["symbol"] == "MF:122639")
    assert fund["label"] == "Parag Parikh Flexi Cap" and fund["price"] == 95.6431 and fund["day_change_pct"] is None
    classes = {c["name"]: c["value"] for c in a["allocation"]["asset_classes"]}
    assert classes["Debt"] == pytest.approx(50121.1)                  # the liquid fund counts as debt
    assert a["summary"]["equity_exposure"] == pytest.approx(classes["Equity"])
    assert a["diversification"]["effective_n"] > 3                    # a fund counts as ~10 holdings
    assert [t["symbol"] for t in a["rebalance"]["trades"]] == ["TST"]  # funds are not traded
    assert "Overweight" not in " ".join(fund["flags"])
    assert a["correlation"]["labels"][0] in ("Parag Parikh Flexi Cap", "HDFC Liquid", "TST")


def test_an_etf_is_priced_like_a_stock_but_weighed_like_a_fund(funds, monkeypatch):
    days = pd.bdate_range("2025-12-01", "2026-12-24")
    import numpy as np
    rng = np.random.default_rng(3)
    nifty = pd.Series(20000 * np.cumprod(1 + rng.normal(0.0004, 0.01, len(days))), index=days)
    stock = pd.Series(500 * np.cumprod(1 + rng.normal(0.0005, 0.02, len(days))), index=days)
    gold = pd.Series(20 * np.cumprod(1 + rng.normal(0.0003, 0.008, len(days))), index=days)
    names = {"TST": "Test Stock Ltd", "GOLDX": "Gold ETF"}
    monkeypatch.setattr(engine.stocks, "ensure", lambda s: {"symbol": s, "name": names[s], "sector": "Industrials"})
    monkeypatch.setattr(engine, "symbol_lookup", lambda s: {"series": "ETF"} if s == "GOLDX" else {"series": "EQ"})
    monkeypatch.setattr(engine.market, "company_info", lambda s: {"sector": "Industrials", "market_cap": 5e11})
    monkeypatch.setattr(engine.market, "fetch_quotes", lambda syms: {})
    monkeypatch.setattr(engine.market, "history", lambda t, **k: pd.DataFrame({"TST.NS": stock, "GOLDX.NS": gold, "^NSEI": nifty}))
    monkeypatch.setattr(engine, "yahoo_symbol", lambda s: f"{s}.NS")
    monkeypatch.setattr(engine.stress, "historical", lambda rows: [])
    a = engine.analyse(AnalyseRequest(holdings=[Holding(symbol="TST", qty=10, avg_cost=400),
                                                Holding(symbol="GOLDX", qty=2000, avg_cost=18)], age=30, save=False))
    etf = next(h for h in a["holdings"] if h["symbol"] == "GOLDX")
    assert etf["kind"] == "etf" and etf["asset_class"] == "Gold" and etf["price"] == pytest.approx(float(gold.iloc[-1]))
    assert "Gold" in {c["name"] for c in a["allocation"]["asset_classes"]}
    assert "GOLDX" not in [t["symbol"] for t in a["rebalance"]["trades"]]   # not sold to "rebalance" stocks
    assert a["summary"]["funds"] == 1 and a["summary"]["stocks"] == 1


# ── IPO grey-market premium ──────────────────────────────────────────────

def test_gmp_history_and_summary():
    news = [{"title": "Oswal Cables IPO GMP today rises to ₹60", "published_at": "2026-12-27T05:00:00Z"},
            {"title": "Oswal Cables IPO GMP at ₹45, 42% premium", "published_at": "2026-12-26T05:00:00Z"},
            {"title": "Oswal Cables IPO opens: check GMP ₹45", "published_at": "2026-12-26T06:00:00Z"},
            {"title": "Oswal Cables IPO review: should you apply?", "published_at": "2026-12-25T05:00:00Z"}]
    hist = advisor.gmp_history(news, 106)
    assert [h["rs"] for h in hist] == [60.0, 45.0]
    assert hist[0]["pct"] == pytest.approx(56.6, abs=0.1) and hist[1]["pct"] == 42.5
    summary = listing._gmp_summary({**hist[0], "history": hist}, {"price_high": 106})
    assert summary["est_listing"] == 166.0 and len(summary["history"]) == 2
    assert advisor.gmp_history(news + [{"title": "Atomberg IPO GMP ₹180", "published_at": "2026-12-28T05:00:00Z"}],
                               106, name="Oswal Cables Limited")[0]["rs"] == 60.0   # another IPO's figure is skipped
    assert advisor.names_ipo("Sagar Defence IPO GMP Falls to ₹9", "Sagar Defence Engineering Limited")


def test_gmp_is_tracked_and_frozen_after_listing(monkeypatch):
    db.execute("DELETE FROM ipos WHERE symbol = 'GMPTEST'")
    db.upsert("ipos", {"symbol": "GMPTEST", "name": "Gmp Test Limited", "kind": "mainboard", "start_date": "2026-12-28",
                       "end_date": "2026-12-30", "price_high": 100.0, "updated_at": iso()}, "symbol")
    try:
        monkeypatch.setattr(advisor, "headlines", lambda name, **kw: [
            {"title": "Other Co IPO GMP ₹90", "published_at": iso()}])     # another IPO's GMP: ignored
        row = listing.get("GMPTEST")
        assert advisor.gmp_stale(row)
        g = advisor.track_gmp(row, [{"title": "Gmp Test IPO GMP ₹25", "published_at": iso()}])
        assert g["rs"] == 25.0 and g["pct"] == 25.0
        assert not advisor.gmp_stale(listing.get("GMPTEST"))
        assert listing.public(listing.get("GMPTEST"))["gmp"]["est_listing"] == 125.0
        db.execute("UPDATE ipos SET listing_date = '2026-12-01' WHERE symbol = 'GMPTEST'")
        g2 = advisor.track_gmp(listing.get("GMPTEST"), [{"title": "Gmp Test IPO GMP ₹5", "published_at": iso()}])
        assert g2["rs"] == 25.0                                        # listed: the pre-listing GMP stays
    finally:
        db.execute("DELETE FROM ipos WHERE symbol = 'GMPTEST'")


def test_a_quoted_listing_price_is_turned_into_a_premium():
    g = advisor.gmp([{"title": "Sillverton Industries Limited IPO GMP Points to ₹78 Listing", "published_at": "x"}],
                    72, "Sillverton Industries Limited")
    assert g["rs"] == 6.0 and g["pct"] == 8.3 and g["from_listing_price"]
    assert advisor.gmp([{"title": "Atomberg IPO GMP signals ₹180.5 listing view", "published_at": "x"}],
                       127, "Atomberg Technologies Limited")["rs"] == 53.5
    assert advisor.gmp([{"title": "Supreet Chemicals IPO Day 3: 9.79x Booked, GMP Rs 15", "published_at": "x"}],
                       142, "Supreet Chemicals Limited")["rs"] == 15.0   # a plain premium is untouched


def test_an_untracked_listed_ipo_looks_back_once_at_pre_listing_headlines(monkeypatch):
    listed_on = (ist_today() - timedelta(days=3)).isoformat()
    db.execute("DELETE FROM ipos WHERE symbol = 'GMPOLD'")
    db.upsert("ipos", {"symbol": "GMPOLD", "name": "Gmp Old Limited", "kind": "mainboard", "start_date": "2026-11-20",
                       "end_date": "2026-11-24", "listing_date": listed_on, "price_high": 100.0,
                       "updated_at": iso()}, "symbol")
    calls = []
    monkeypatch.setattr(advisor, "headlines", lambda name, **kw: calls.append(kw) or [
        {"title": "Gmp Old IPO lists, GMP was ₹40", "published_at": listed_on + "T06:00:00Z"},     # after listing
        {"title": "Gmp Old IPO GMP ₹20 on last day", "published_at": "2026-11-24T06:00:00Z"}])
    try:
        assert advisor.gmp_stale(listing.get("GMPOLD"))
        assert advisor.track_gmp(listing.get("GMPOLD"))["rs"] == 20.0      # only headlines before listing day
        n = len(calls)
        assert not advisor.gmp_stale(listing.get("GMPOLD"))
        assert advisor.track_gmp(listing.get("GMPOLD"))["rs"] == 20.0 and len(calls) == n   # frozen, no new search
    finally:
        db.execute("DELETE FROM ipos WHERE symbol = 'GMPOLD'")


# ── Events show what happened to their alert ─────────────────────────────

def test_events_api_alert_status_and_alertable_view(report_db, clock):
    from fastapi.testclient import TestClient
    from stocksage.api.app import create_app
    timeutil.set_holidays(set())
    _watch("HOLA")
    big = _news("HOLA", "HOLA loses its biggest licence", at(THU, 10))
    small = _news("HOLA", "HOLA opens a new office", at(THU, 10, 5), move=1.0)
    dispatcher._note({"id": big, "symbol": "HOLA", "title": "x"}, f"event:{big}", "reported", "In the 08:30 morning report.")
    clock["t"] = at(THU, 12)
    c = TestClient(create_app())
    r = c.get("/api/events", params={"view": "alertable", "days": 30}).json()
    assert [e["id"] for e in r["items"]] == [big]
    assert r["items"][0]["alert_status"] == "reported" and r["alert_rules"]["min_move"] == 3.0
    allr = c.get("/api/events", params={"view": "relevant", "days": 30, "symbol": "HOLA"}).json()
    assert {e["id"]: e["alert_status"] for e in allr["items"]} == {big: "reported", small: None}


# ── Holidays when NSE can't be reached (cloud hosts) ─────────────────────

def test_bundled_holidays_cover_a_host_that_nse_blocks(monkeypatch):
    from stocksage.market import nse
    bundled = nse.bundled_holidays()
    assert bundled[date(2026, 12, 25)] == "Christmas" and date(2027, 1, 26) in bundled
    db.execute("DELETE FROM settings WHERE key IN ('_internal.holidays', '_internal.holiday_names')")
    try:
        scheduler.load_holidays()                       # nothing saved: the shipped list is used
        assert not timeutil.is_trading_day(date(2026, 12, 25))
        assert timeutil.holiday_name(date(2026, 12, 25)) == "Christmas"
        assert timeutil.is_trading_day(date(2026, 12, 24))
    finally:
        timeutil.set_holidays(set())


def test_nse_holidays_are_fetched_for_this_year_and_next(monkeypatch):
    from stocksage.market import nse
    asked = []

    def fake_get(path, params=None):
        asked.append(dict(params or {}))
        day = "25-Dec-2026" if "year" not in (params or {}) else "26-Jan-2027"
        return {"CM": [{"tradingDate": day, "description": "X"}]}
    monkeypatch.setattr(nse._client, "get", fake_get)
    monkeypatch.setattr(timeutil, "ist_today", lambda: date(2026, 12, 25))
    got = nse.trading_holidays()
    assert set(got) == {date(2026, 12, 25), date(2027, 1, 26)}
    assert asked[1].get("year") == "2027"


# ── A cloud host that NSE blocks (NSE_FETCH=false) and the nse_feed job ──

def _nse_off(monkeypatch):
    import dataclasses
    from stocksage import config as cfg
    from stocksage.market import nse
    off = dataclasses.replace(cfg.config, nse_fetch=False)
    for mod in (cfg, nse, scheduler):
        monkeypatch.setattr(mod, "config", off)
    return nse


def test_nse_calls_stop_on_a_host_nse_blocks(monkeypatch):
    nse = _nse_off(monkeypatch)
    monkeypatch.setattr(nse.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network call")))
    assert nse._client.get("/api/holiday-master", {"type": "trading"}) is None
    assert nse.archive_csv("equity") is None
    assert nse.archive_file("https://nsearchives.nseindia.com/x.zip") is None
    assert "nse_feed" in nse.health()["last_error"]


def test_the_cloud_skips_nse_jobs_but_keeps_its_own(monkeypatch):
    _nse_off(monkeypatch)
    for job in ("insider", "deals", "fii_dii"):
        assert scheduler.run_job(job)["status"] == "skipped"
    monkeypatch.setattr(scheduler.watchlist, "symbols", lambda: ["TCS"])
    monkeypatch.setattr(scheduler, "_quiet_fetch", lambda job: None)
    assert scheduler.run_job("filings")["status"] == "skipped"   # no BSE-only stock: nothing to do here
    monkeypatch.setattr(scheduler.timeutil, "is_trading_day", lambda d=None: True)
    monkeypatch.setattr(scheduler.ipo_advisor, "refresh_gmp", lambda: 0)
    monkeypatch.setattr(scheduler.ipo_advisor, "alert_closing", lambda: {"sent": 0})
    monkeypatch.setattr(scheduler.ipo_listing, "refresh", lambda force=False: (_ for _ in ()).throw(AssertionError))
    res = scheduler.run_job("ipos")
    assert res["status"] == "ok" and res["summary"]["gmp"] == 0      # GMP and the last-day alert still run
    assert scheduler.run_job("nse_feed")["status"] == "skipped"


def test_nse_feed_runs_every_step_and_survives_one_failing(monkeypatch):
    monkeypatch.setattr(scheduler.watchlist, "symbols", lambda: ["TCS", "500001"])
    monkeypatch.setattr(scheduler.symbol_master, "exchange", lambda s: "BSE" if s.isdigit() else "NSE")
    seen = {}
    monkeypatch.setattr(scheduler.pipeline, "ingest_filings", lambda syms, days=2: seen.setdefault("filings", syms) and {"new": 1})
    monkeypatch.setattr(scheduler.pipeline, "ingest_insider", lambda: {"new": 0})
    monkeypatch.setattr(scheduler.pipeline, "ingest_deals", lambda backfill_from=None: {"new": 2})
    monkeypatch.setattr(scheduler.nse_feeds, "ingest_fii_dii", lambda: (_ for _ in ()).throw(RuntimeError("NSE down")))
    monkeypatch.setattr(scheduler.ipo_listing, "refresh", lambda force=False: {"ipos": 3})
    monkeypatch.setattr(scheduler, "_read_offer_documents", lambda: {"read": 0})
    monkeypatch.setattr(scheduler, "_nse_calendar", lambda: {"holidays": 38})
    res = scheduler.run_job("nse_feed")
    assert res["status"] == "ok"
    assert seen["filings"] == ["TCS"]                                 # BSE-only stocks are left to the website
    assert res["summary"]["deals"] == {"new": 2} and "error" in res["summary"]["fii_dii"]
