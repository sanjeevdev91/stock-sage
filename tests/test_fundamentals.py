import pytest

from stocksage.fundamentals import ratios as R
from stocksage.fundamentals import redflags, scoring


def company(revenue, profit, cfo, *, equity=1000.0, debt=200.0, receivables=150.0, assets=2000.0, cash=100.0):
    """A plain manufacturing company, ₹ crore."""
    return {
        "revenue": revenue, "cogs": revenue * 0.55, "other_income": revenue * 0.01, "depreciation": revenue * 0.04,
        "interest": debt * 0.09, "pbt": profit / 0.75, "tax": profit / 0.75 - profit, "net_profit": profit,
        "eps": profit / 10, "total_assets": assets, "current_assets": assets * 0.45, "current_liabilities": assets * 0.25,
        "cash": cash, "receivables": receivables, "inventory": revenue * 0.12, "payables": revenue * 0.08,
        "fixed_assets": assets * 0.45, "total_debt": debt, "total_equity": equity, "share_capital": 100.0,
        "reserves": equity - 100.0, "total_liabilities": assets - equity, "shares_outstanding": 10.0,
        "cfo": cfo, "capex": revenue * 0.05, "dividends_paid": profit * 0.3,
    }


def test_ratios_basic_definitions():
    st = {"FY2025": company(1000, 100, 120), "FY2026": company(1200, 130, 150, equity=1200)}
    rat = R.compute(st)["FY2026"]
    near = lambda v: pytest.approx(v, abs=1e-4)  # noqa: E731 — ratios are stored to 4 decimals
    assert rat["revenue_growth"] == near(0.20)
    assert rat["net_margin"] == near(130 / 1200)
    assert rat["roe"] == near(130 / 1100)          # average equity
    assert rat["debt_equity"] == near(200 / 1200)


def test_cagr():
    st = {"FY2023": {"revenue": 100.0}, "FY2024": {"revenue": 121.0}, "FY2025": {"revenue": 121.0}}
    value, years = R.cagr(st, "revenue")
    assert years == 2 and value == pytest.approx(0.10)


def test_altman_zones():
    healthy = company(1500, 200, 220, equity=1500, debt=50)
    assert scoring.altman(healthy)["zone"] == "Safe"
    stressed = company(800, -50, -20, equity=100, debt=1500, assets=2000)
    stressed.update(current_assets=300.0, current_liabilities=900.0, reserves=-400.0)
    assert scoring.altman(stressed)["zone"] == "Distress"


def test_piotroski_rewards_improvement():
    prev = company(1000, 60, 50, debt=400)
    cur = company(1300, 120, 160, debt=300)
    res = scoring.piotroski(cur, prev)
    assert res["score"] >= 7 and res["max"] == 9


def test_beneish_flags_receivables_blowout():
    prev = company(1000, 100, 110, receivables=100)
    cur = company(1100, 140, 20, receivables=400)
    m = scoring.beneish(cur, prev)
    assert m["m"] is not None and m["flag"] is True


def test_redflag_cash_conversion_and_financial_skip():
    st = {"FY2025": company(1000, 100, 30), "FY2026": company(1100, 120, 20)}
    rat = R.compute(st)
    flags = {f["id"] for f in redflags.detect(st, rat, {}, {}, is_financial=False)}
    assert "cash_conversion" in flags
    # Lenders' cash flows swing with loan growth: never flagged for banks.
    bank_flags = {f["id"] for f in redflags.detect(st, rat, {}, {}, is_financial=True)}
    assert "cash_conversion" not in bank_flags


def test_redflag_auditor_concerns_vs_key_audit_matters():
    st = {"FY2025": company(1000, 100, 110), "FY2026": company(1100, 115, 125)}
    rat = R.compute(st)
    routine = {"auditor_opinion": "unmodified", "auditor_concerns": [], "key_audit_matters": ["Revenue recognition"]}
    assert not [f for f in redflags.detect(st, rat, {}, routine, False) if f["id"].startswith("auditor")]
    qualified = {"auditor_opinion": "qualified", "auditor_concerns": ["Unreconciled balances"]}
    hit = [f for f in redflags.detect(st, rat, {}, qualified, False) if f["id"] == "auditor"]
    assert hit and hit[0]["severity"] == "critical"


def test_report_card_is_bounded():
    st = {"FY2025": company(1000, 100, 110), "FY2026": company(1200, 130, 150, equity=1200)}
    rat = R.compute(st)
    cagrs = {f: R.cagr(st, f)[0] for f in ("revenue", "net_profit", "ebitda", "total_equity")}
    scores = {"piotroski": scoring.piotroski(st["FY2026"], st["FY2025"]), "altman": scoring.altman(st["FY2026"]),
              "beneish": scoring.beneish(st["FY2026"], st["FY2025"])}
    card = scoring.report_card(rat, cagrs, scores, R.valuation(st["FY2026"], {"market_cap_cr": 5000}), False)
    assert 0 <= card["overall"]["score"] <= 100
    assert card["overall"]["grade"] in "ABCDE"
    assert all(c["score"] is None or 0 <= c["score"] <= 100 for c in card["categories"])


@pytest.mark.parametrize("score,g", [(95, "A"), (80, "A"), (70, "B"), (55, "C"), (40, "D"), (10, "E")])
def test_grade_bands(score, g):
    assert scoring.grade(score) == g
