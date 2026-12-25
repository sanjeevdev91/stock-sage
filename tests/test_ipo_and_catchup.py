"""IPO Analysis (NSE feeds → list → verdict → last-day alert) and catch-up of missed daily jobs. Offline."""

import io
import zipfile
from datetime import date, datetime

import pytest

from stocksage import db, llm, scheduler, settings, timeutil
from stocksage.events.sources import nse_feeds
from stocksage.ipo import advisor, listing, prospectus
from stocksage.market import nse
from stocksage.timeutil import IST

TODAY = date(2026, 12, 23)  # a Wednesday


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


# ── NSE samples (trimmed real shapes) ────────────────────────────────────

CURRENT = [{"companyName": "Krishna Buildspace Limited", "issueEndDate": "23-Dec-2026", "issuePrice": "Rs.129 to Rs.136",
            "issueStartDate": "19-Dec-2026", "issueType": "Offer for Sale + Fresh Issue", "segment": "Equity", "series": "EQ",
            "status": "Active", "symbol": "KBUILD", "noOfTime": "1.22", "noOfTotalMeantcons": "1.986"}]
UPCOMING = [{"companyName": "Oswal Cables Limited", "issueEndDate": "30-Dec-2026", "issuePrice": "Rs.100 to Rs.106",
             "issueStartDate": "28-Dec-2026", "issueType": "Fresh Issue", "segment": None, "series": "Equity",
             "symbol": "OSWALCABLE"},
            {"companyName": "Conceptia Limited", "issueEndDate": "30-Dec-2026", "issuePrice": "Rs.77 to Rs.81",
             "issueStartDate": "28-Dec-2026", "issueType": "Fresh Issue", "series": "SME", "symbol": "CONCEPTIA"}]
PAST = [
    {"company": "Eco Fuel Systems (India) Limited", "ipoEndDate": "22-DEC-2026", "ipoStartDate": "18-DEC-2026",
     "issuePrice": "-", "issueType": "Fresh Issue", "listingDate": "-", "priceRange": "Rs.102 to Rs.108",
     "securityType": "SME", "symbol": "ECOFUEL"},
    {"company": "NDR InvIT Trust", "ipoEndDate": "22-DEC-2026", "ipoStartDate": "18-DEC-2026", "issuePrice": "-",
     "listingDate": "-", "priceRange": "Rs.144 to Rs.145", "securityType": "InvIT", "symbol": "NDRINVIT"},
    {"company": "Hotel Polo Limited", "ipoEndDate": "17-DEC-2026", "ipoStartDate": "15-DEC-2026", "issuePrice": "   268",
     "issueType": "Offer for Sale + Fresh Issue", "listingDate": "22-DEC-2026", "priceRange": "Rs.255 to Rs.268",
     "securityType": "Equity", "symbol": "HOTELPOLO"},
    {"company": "Old Co Limited", "ipoEndDate": "01-OCT-2026", "ipoStartDate": "28-SEP-2026", "issuePrice": "50",
     "listingDate": "06-OCT-2026", "priceRange": "Rs.48 to Rs.50", "securityType": "Equity", "symbol": "OLDCO"},
    {"company": "9AEL Bond", "ipoEndDate": "21-DEC-2026", "ipoStartDate": "19-DEC-2026", "issuePrice": "1000",
     "listingDate": "-", "priceRange": "Rs.1000", "securityType": "DEBT", "symbol": "9AEL29"},
]
DETAIL_MAIN = {
    "issueInfo": {"dataList": [
        {"title": "Issue Size", "value": '"Initial Public Offer comprising of Fresh Issue of up to 90,00,000 Equity Shares '
                                         'and offer for sale of up to 9,00,000 Equity Shares"'},
        {"title": "Bid Lot", "value": "110 Equity Shares and in multiples thereof"},
        {"title": "Book Running Lead Managers", "value": "Mefcom Capital Markets Limited"},
        {"title": "Red Herring Prospectus", "value": "https://nsearchives.nseindia.com/content/ipo/RHP_KBUILD.zip"},
    ]},
    "activeCat": {"updateTime": "Updated as on 23-Dec-2026 12:12:00", "dataList": [
        {"category": "Category", "noOfTotalMeant": "No. of times of total meant for the category"},
        {"category": "Qualified Institutional Buyers(QIBs)", "noOfTotalMeant": "1.0046"},
        {"category": "Foreign Institutional Investors(FIIs)", "noOfTotalMeant": ""},
        {"category": "Non Institutional Investors", "noOfTotalMeant": "1.6976"},
        {"category": "Non Institutional Investors(Bid amount of more than Ten Lakh Rupees)", "noOfTotalMeant": "1.2476"},
        {"category": "Non Institutional Investors(Bid amount of more than Two Lakh Rupees upto Ten Lakh Rupees)",
         "noOfTotalMeant": "2.5975"},
        {"category": "Individuals(Other than RIIs)", "noOfTotalMeant": ""},
        {"category": "Retail Individual Investors(RIIs)", "noOfTotalMeant": "2.6703"},
        {"category": "Total", "noOfTotalMeant": "1.986"},
    ]},
}
DETAIL_SME = {  # SME issues publish no category split; the bid book has the total
    "issueInfo": {"dataList": [{"title": "Lot Size", "value": "1200 Equity Shares"}]},
    "activeCat": {"dataList": [{"category": "Qualified Institutional Buyers(QIBs)", "noOfTotalMeant": "0.00"},
                               {"category": "Total", "noOfTotalMeant": "0.00"}]},
    "demandGraphALL": {"noOfTimesIssueSubscribed": "3.75", "timestamp": "As on 22-Dec-2026 19:00:00 IST"},
}


@pytest.fixture()
def feeds(monkeypatch):
    monkeypatch.setattr(nse, "ipo_current", lambda: CURRENT)
    monkeypatch.setattr(nse, "ipo_upcoming", lambda: UPCOMING)
    monkeypatch.setattr(nse, "ipo_past", lambda: PAST)
    monkeypatch.setattr(nse, "ipo_detail", lambda sym, series="EQ": DETAIL_SME if series == "SME" else DETAIL_MAIN)
    monkeypatch.setattr(listing, "_listing_returns", lambda row: {
        "listing_open": 300.0, "listing_close": 290.0, "last_close": 280.0, "last_date": "2026-12-23",
        "gain_open_pct": 11.9, "gain_close_pct": 8.2, "gain_now_pct": 4.5, "at": timeutil.iso()})
    monkeypatch.setattr(listing, "ist_today", lambda: TODAY)
    monkeypatch.setattr(listing, "now_ist", lambda: at(TODAY, 11))
    monkeypatch.setattr(listing, "_last_refresh", 0.0)
    db.execute("DELETE FROM ipos")
    yield
    db.execute("DELETE FROM ipos")
    db.execute("DELETE FROM alerts WHERE kind = 'ipo'")


def test_status_follows_the_dates():
    row = {"start_date": "2026-12-19", "end_date": "2026-12-23", "listing_date": "2026-12-26"}
    assert listing.status(row, at(date(2026, 12, 18), 12)) == "upcoming"
    assert listing.status(row, at(TODAY, 16, 59)) == "open"
    assert listing.status(row, at(TODAY, 17)) == "closed"      # bidding ends at 5 pm
    assert listing.status(row, at(date(2026, 12, 26), 9)) == "listed"
    assert listing.status({**row, "listing_date": None}, at(date(2026, 12, 29), 9)) == "closed"


def test_feeds_merge_into_one_list(feeds):
    rows = listing.fetch_list()
    assert set(rows) == {"KBUILD", "OSWALCABLE", "CONCEPTIA", "ECOFUEL", "HOTELPOLO"}  # no InvIT, bond or old IPO
    k = rows["KBUILD"]
    assert k["kind"] == "mainboard" and k["price_low"] == 129 and k["price_high"] == 136
    assert k["subscription"] == 1.986                       # NSE + BSE, not NSE alone
    assert k["issue_type"] == "Fresh issue + OFS" and k["price_band"] == "₹129 – ₹136"
    assert rows["CONCEPTIA"]["kind"] == "sme" and rows["ECOFUEL"]["kind"] == "sme"
    assert rows["HOTELPOLO"]["issue_price"] == 268 and rows["HOTELPOLO"]["listing_date"] == "2026-12-22"
    assert rows["ECOFUEL"]["listing_date"] is None and rows["ECOFUEL"]["issue_price"] is None


def test_subscription_and_issue_details_are_parsed():
    sub = listing.parse_subscription(DETAIL_MAIN)
    assert sub == {"qib": 1.0, "nii": 1.7, "bnii": 1.25, "snii": 2.6, "retail": 2.67, "total": 1.99,
                   "as_of": "23-Dec-2026 12:12:00"}
    assert listing.parse_subscription(DETAIL_SME) == {"total": 3.75, "as_of": "22-Dec-2026 19:00:00"}
    assert listing.parse_subscription({}) == {}
    info = listing.parse_info(DETAIL_MAIN)
    assert info["lot"] == 110 and info["fresh_shares"] == 9_000_000 and info["ofs_shares"] == 900_000
    assert info["rhp_url"].endswith("RHP_KBUILD.zip")
    assert listing.parse_info(DETAIL_SME)["lot"] == 1200
    rupees = listing.parse_info({"issueInfo": {"dataList": [{"title": "Issue Size", "value": (
        '"Initial Public offering comprising of Fresh issue aggregating up to Rs. 12,000 million and Offer for sale '
        'aggregating up to Rs. 22,095 million (Including Anchor reservation portion of 153,905,452 Equity Shares)"')}]}})
    assert rupees["fresh_cr"] == 1200 and rupees["ofs_cr"] == 2209.5 and "fresh_shares" not in rupees
    mixed = listing.parse_info({"issueInfo": {"dataList": [{"title": "Issue Size", "value": (
        "Fresh issue aggregating up to Rs. 3,000.00 million and Offer for Sale of up to 12,736,000 Equity shares")}]}})
    assert mixed["fresh_cr"] == 300 and mixed["ofs_shares"] == 12_736_000
    only_ofs = listing.parse_info({"issueInfo": {"dataList": [{"title": "Issue Size", "value":
                                  "Initial Public Offering comprising of Offer of sale up to 16,191,500 Equity Shares."}]}})
    assert only_ofs["ofs_shares"] == 16_191_500


def test_refresh_stores_details_and_orders_the_list(feeds):
    out = listing.refresh(force=True)
    assert out["ipos"] == 5 and out["listing"] == 1
    items = listing.list_all()
    assert [i["status"] for i in items] == ["open", "upcoming", "upcoming", "closed", "listed"]
    k = items[0]
    assert k["symbol"] == "KBUILD" and k["lot"] == 110 and k["min_investment"] == 14960
    assert k["issue_size_cr"] == round(9_900_000 * 136 / 1e7, 1) and k["ofs_pct"] == 9
    assert k["categories"]["qib"] == 1.0 and k["subscription"] == 1.99
    eco = next(i for i in items if i["symbol"] == "ECOFUEL")
    assert eco["subscription"] == 3.75 and eco["lot"] == 1200
    assert items[-1]["listing"]["gain_open_pct"] == 11.9
    # a later feed without a value never blanks one seen before
    db.execute("UPDATE ipos SET listing_date = '2026-12-29' WHERE symbol = 'ECOFUEL'")
    listing.refresh_list()
    assert listing.get("ECOFUEL")["listing_date"] == "2026-12-29"


def test_gmp_is_read_from_headlines():
    h = lambda *titles: [{"title": t, "published_at": None} for t in titles]  # noqa: E731
    assert advisor.gmp(h("Krishna Buildspace IPO Day 3: GMP Holds at Rs 10"), 136)["pct"] == 7.4
    assert advisor.gmp(h("XYZ IPO GMP today: ₹45, subscription 20x"), 150) == {
        "rs": 45.0, "pct": 30.0, "headline": "XYZ IPO GMP today: ₹45, subscription 20x", "published_at": None}
    assert advisor.gmp(h("XYZ IPO grey market premium signals 18% listing gain"), 100)["pct"] == 18.0
    assert advisor.gmp(h("XYZ IPO GMP turns negative ahead of listing"), 100)["weak"] is True
    assert advisor.gmp(h("XYZ IPO opens today: price band, lot size"), 100) is None
    assert advisor.short_name("Eco Fuel Systems (India) Limited") == "Eco Fuel Systems"


def test_rule_based_signals(monkeypatch):
    monkeypatch.setattr(advisor, "ist_today", lambda: TODAY)
    monkeypatch.setattr(listing, "now_ist", lambda: at(TODAY, 11))
    base = {"symbol": "X", "kind": "mainboard", "start_date": "2026-12-19", "end_date": "2026-12-23"}
    strong = advisor.signals(base, {"subscription": {"total": 80, "qib": 150, "nii": 90}, "ofs_pct": 20},
                             {"pct": 40})
    assert (strong["verdict"], strong["horizon"]) == ("apply", "listing_gain")
    weak = advisor.signals(base, {"subscription": {"total": 0.8, "qib": 0.3}, "ofs_pct": 100}, None)
    assert weak["verdict"] == "avoid" and any(p["tone"] == "bad" for p in weak["points"])
    early = advisor.signals({**base, "start_date": "2026-12-28", "end_date": "2026-12-30"}, {}, None)
    assert early["verdict"] == "wait"
    sme = advisor.signals({**base, "kind": "sme"}, {"subscription": {"total": 20}}, {"pct": 15})
    assert any("SME" in p["text"] for p in sme["points"])


def _quiet_inputs(monkeypatch):
    monkeypatch.setattr(prospectus, "read", lambda url: {"pages": 3, "error": None,
                                                         "sections": {"basis": {"page": 2, "text": "P/E 21x"}}})
    monkeypatch.setattr(advisor, "headlines", lambda name, **kw: [{"title": f"{name} IPO GMP at ₹30", "source": "X",
                                                             "url": None, "published_at": "2026-12-23T04:00:00Z"}])
    monkeypatch.setattr(advisor, "ist_today", lambda: TODAY)


def test_analysis_without_ai_is_rule_based(feeds, monkeypatch):
    _quiet_inputs(monkeypatch)
    listing.refresh(force=True)
    a = advisor.analyse("KBUILD")
    assert a["rule_based"] and a["verdict"] in advisor.VERDICTS and a["gmp"]["rs"] == 30
    assert a["prospectus_pages"] == 3
    row = listing.public(listing.get("KBUILD"), full=True)
    assert row["analysis_status"] == "done" and row["verdict"]["verdict"] == a["verdict"]
    assert row["prospectus"]["sections"] == {"basis": 2}      # excerpts are kept, but not sent to the page


def test_analysis_falls_back_to_a_compact_request(feeds, monkeypatch):
    _quiet_inputs(monkeypatch)
    listing.refresh(force=True)
    calls = []

    def fake(system, user, *, task, max_tokens, validate):
        calls.append(task)
        if task == "document":
            raise llm.LLMError("busy")
        answer = {"verdict": "avoid", "horizon": "long_term", "confidence": "medium", "one_liner": "Skip it.",
                  "positives": [], "risks": ["Pricey"], "key_numbers": [{"label": "P/E", "value": "21x"}, {"x": 1}]}
        validate(answer)
        return answer, "groq:test"
    monkeypatch.setattr(llm, "any_configured", lambda: True)
    monkeypatch.setattr(llm, "complete_json", fake)
    a = advisor.analyse("KBUILD")
    assert calls == ["document", "text"]
    assert a["model"] == "groq:test" and a["ai_error"] is None
    assert a["horizon"] == "none"                             # "avoid" never comes with a holding plan
    assert a["key_numbers"] == [{"label": "P/E", "value": "21x"}]
    with pytest.raises(ValueError):
        advisor._validate({"verdict": "buy", "horizon": "none", "one_liner": "x", "positives": [], "risks": []})


def _gmp_news(monkeypatch, rs):
    monkeypatch.setattr(advisor, "headlines", lambda name, **kw: [{"title": f"{name} IPO GMP at ₹{rs}", "source": "X",
                                                             "url": None, "published_at": "2026-12-23T04:00:00Z"}])


def test_last_day_alert_only_for_a_good_ipo(feeds, monkeypatch):
    _quiet_inputs(monkeypatch)
    listing.refresh(force=True)
    monkeypatch.setattr(advisor, "now_ist", lambda: at(TODAY, 11))
    asked = []
    monkeypatch.setattr(llm, "any_configured", lambda: True)

    def fake_ai(system, user, *, task, max_tokens, validate):
        asked.append(task)
        raise llm.LLMError("busy")  # → the rule-based verdict
    monkeypatch.setattr(llm, "complete_json", fake_ai)

    # Weak demand (2× subscribed, no grey-market premium): screened out without asking the AI.
    _gmp_news(monkeypatch, 0)
    assert advisor.alert_closing() == {"sent": 0, "logged": 0, "failed": 0, "not_good": 1}
    assert asked == [] and not db.one("SELECT 1 FROM alerts WHERE kind = 'ipo'")

    # A strong grey-market premium makes it worth one lot for the listing gain: alerted, once.
    _gmp_news(monkeypatch, 60)
    assert advisor.alert_closing() == {"sent": 0, "logged": 1, "failed": 0, "not_good": 0}  # Telegram off: logged
    assert asked == ["document", "text"]
    assert advisor.alert_closing() == {"sent": 0, "logged": 0, "failed": 0, "not_good": 0}  # never twice
    msg = db.one("SELECT message FROM alerts WHERE dedup_key = 'ipo:KBUILD:2026-12-23'")["message"]
    assert "Good IPO, bidding closes today" in msg and "Subscribed 2.0×" in msg and "Apply small" in msg

    # The AI says avoid: no alert, and no second AI call within STALE_HOURS.
    db.execute("DELETE FROM alerts WHERE kind = 'ipo'")
    db.execute("UPDATE ipos SET analysis_at = NULL")
    asked.clear()
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: (asked.append("x") or {
        "verdict": "avoid", "horizon": "none", "confidence": "high", "one_liner": "Pricey.", "positives": [],
        "risks": ["P/E 80x"]}, "groq:test"))
    assert advisor.alert_closing()["not_good"] == 1
    assert advisor.alert_closing()["not_good"] == 1
    assert asked == ["x"] and not db.one("SELECT 1 FROM alerts WHERE kind = 'ipo'")
    monkeypatch.setattr(advisor, "now_ist", lambda: at(TODAY, 8))
    db.execute("DELETE FROM alerts WHERE kind = 'ipo'")
    assert advisor.alert_closing() == {"sent": 0}                # too early: day-3 demand not visible yet
    settings.update({"ipo.alerts": "off"})
    try:
        monkeypatch.setattr(advisor, "now_ist", lambda: at(TODAY, 11))
        assert advisor.alert_closing() == {"sent": 0}
    finally:
        settings.update({"ipo.alerts": "mainboard"})
    with pytest.raises(ValueError):
        settings.update({"ipo.alerts": "sometimes"})


def test_ipo_api(feeds, monkeypatch):
    from fastapi.testclient import TestClient

    from stocksage.api import app as app_module
    monkeypatch.setattr(app_module, "_bootstrap", lambda: None)              # no symbol-list download
    monkeypatch.setattr(advisor.background, "submit", lambda fn, *a, **k: None)
    monkeypatch.setattr("stocksage.api.ipos.background.submit", lambda fn, *a, **k: None)
    with TestClient(app_module.create_app()) as client:
        body = client.get("/api/ipos").json()
        assert body["refreshing"] and [i["symbol"] for i in body["items"]][:1] == ["KBUILD"]
        assert client.get("/api/ipos/NOPE").status_code == 404
        assert client.post("/api/ipos/KBUILD/analyse").json() == {"status": "running"}
        assert client.get("/api/ipos/kbuild").json()["analysis_status"] == "running"
        assert client.post("/api/ipos/NOPE/analyse").status_code == 404


# ── Offer document ───────────────────────────────────────────────────────

def test_prospectus_sections_skip_the_contents_page():
    toc = "TABLE OF CONTENTS\n" + "\n".join(f"SECTION {i} .......... {i * 10}" for i in range(8))
    pages = ["cover", "notice", "glossary", toc,
             "SECTION II: RISK FACTORS\nInvesting in equity involves risk.",
             "OBJECTS OF THE ISSUE\nRepay debt of ₹40 Cr.",
             "More about objects.",
             "BASIS FOR ISSUE PRICE\nEPS ₹6.5; P/E 21x; peers 30x.",
             "Our business sells cement. The Objects of the Issue are above."]
    found = prospectus.find_sections(pages)
    assert {k: v["page"] for k, v in found.items()} == {"risks": 5, "objects": 6, "basis": 8}
    assert "More about objects" in found["objects"]["text"]


def test_prospectus_zip_skips_the_general_information_document():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("RHP_X/X LIMITED - GID.pdf", b"%PDF gid" * 1000)
        z.writestr("RHP_X/Red Herring Prospectus.pdf", b"%PDF rhp")
    assert prospectus._pdfs(buf.getvalue()) == [b"%PDF rhp"]


# ── Catch-up of daily jobs missed while the PC was off ───────────────────

@pytest.fixture()
def clock(monkeypatch):
    def set_now(dt):
        monkeypatch.setattr(scheduler, "now_ist", lambda: dt)
    timeutil.set_holidays(set())
    db.execute("DELETE FROM job_runs")
    db.execute("DELETE FROM market_flows")
    yield set_now
    db.execute("DELETE FROM job_runs")
    db.execute("DELETE FROM market_flows")


def test_expected_flow_date_is_the_last_evening(clock):
    clock(at(TODAY, 10))                         # Wednesday morning → Tuesday's figures
    assert scheduler.expected_flow_date() == "2026-12-22"
    clock(at(TODAY, 19, 30))                     # after 7 pm → today's
    assert scheduler.expected_flow_date() == "2026-12-23"
    clock(at(date(2026, 12, 28), 9))             # Monday morning → Friday's
    assert scheduler.expected_flow_date() == "2026-12-25"
    timeutil.set_holidays({date(2026, 12, 25)})
    assert scheduler.expected_flow_date() == "2026-12-24"


def test_catch_up_runs_missed_jobs_once(clock, monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "run_job", lambda name: ran.append(name) or {"status": "ok"})
    clock(at(TODAY, 10))
    db.execute("INSERT INTO market_flows (date, category, net) VALUES ('2026-12-11', 'FII', 1)")
    assert scheduler.catch_up() == ["fii_dii", "deals", "maintenance"]

    # once they have run, nothing is repeated
    for job in ran:
        db.execute("INSERT INTO job_runs (job, started_at, status) VALUES (?, ?, 'ok')", (job, timeutil.iso()))
    db.execute("INSERT INTO market_flows (date, category, net) VALUES ('2026-12-22', 'FII', 1)")
    ran.clear()
    assert scheduler.catch_up() == []

    clock(at(TODAY, 16))                         # the evening digest is caught up the same day…
    assert scheduler.catch_up() == ["digest_evening"]
    clock(at(TODAY, 21, 30))                     # …until 21:00
    assert "digest_evening" not in scheduler.catch_up()


def test_deals_backfill_fetches_missed_days(monkeypatch):
    monkeypatch.setattr(nse, "large_deals", lambda: {})
    asked = []

    def hist(kind, sym, start, end):
        asked.append((kind, sym, start))
        return [{"BD_SYMBOL": sym, "BD_CLIENT_NAME": "Big Fund", "BD_BUY_SELL": "BUY", "BD_QTY_TRD": 2_000_000,
                 "BD_TP_WATP": 500, "BD_DT_DATE": "19-Dec-2026"}] if kind == "bulk_deals" else []
    monkeypatch.setattr(nse, "historical_deals", hist)
    try:
        out = nse_feeds.ingest_deals(["DEALTEST"], backfill_from=date(2026, 12, 15))
        assert out["new"] == 1 and out["backfilled_from"] == "2026-12-15"
        assert {k for k, _, _ in asked} == {"bulk_deals", "block_deals"}
        ev = db.one("SELECT title FROM events WHERE symbol = 'DEALTEST'")
        assert ev["title"].startswith("Bulk deal: Big Fund bought 2,000,000 shares")
        assert nse_feeds.ingest_deals(["DEALTEST"], backfill_from=date(2026, 12, 15))["new"] == 0  # no duplicates
    finally:
        db.execute("DELETE FROM events WHERE symbol = 'DEALTEST'")


def test_expected_listing_is_three_working_days_later():
    timeutil.set_holidays(set())
    assert listing.expected_listing("2026-12-23") == "2026-12-28"      # Wed → Thu, Fri, Mon
    timeutil.set_holidays({date(2026, 12, 25)})
    try:
        assert listing.expected_listing("2026-12-23") == "2026-12-29"  # Christmas is not a working day
    finally:
        timeutil.set_holidays(set())
    assert listing.expected_listing(None) is None
