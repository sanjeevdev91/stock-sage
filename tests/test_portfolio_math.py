import numpy as np
import pandas as pd
import pytest

from stocksage.portfolio import analytics as A
from stocksage.portfolio import rebalance


def _series(values, start="2025-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def test_daily_returns_and_portfolio_returns():
    prices = pd.DataFrame({"A": [100, 110, 121], "B": [50, 50, 55]}, index=pd.bdate_range("2025-01-01", periods=3))
    r = A.daily_returns(prices)
    assert r["A"].tolist() == pytest.approx([0.10, 0.10])
    port = A.portfolio_returns(r, pd.Series({"A": 0.5, "B": 0.5}))
    assert port.tolist() == pytest.approx([0.05, 0.10])


def test_volatility_is_zero_for_constant_returns():
    r = _series([0.001] * 100)
    assert A.volatility(r) == pytest.approx(0, abs=1e-12)
    assert A.annualised_return(r) > 0


def test_max_drawdown_finds_peak_trough_and_recovery():
    prices = _series([100, 120, 90, 95, 130])
    dd = A.max_drawdown(prices.pct_change().dropna())
    assert dd["pct"] == pytest.approx(90 / 120 - 1)
    assert dd["peak"] == prices.index[1].strftime("%Y-%m-%d")
    assert dd["trough"] == prices.index[2].strftime("%Y-%m-%d")
    assert dd["recovered_on"] == prices.index[4].strftime("%Y-%m-%d")


def test_var_cvar_are_tail_losses():
    r = _series(np.linspace(-0.05, 0.05, 201))
    var, cvar = A.var_cvar(r, 0.95)
    assert var == pytest.approx(-0.045, abs=1e-3)
    assert cvar < var < 0


def test_concentration():
    c = A.concentration(pd.Series({"A": 0.5, "B": 0.5}))
    assert c["hhi"] == 5000 and c["effective_n"] == 2 and c["count"] == 2
    one = A.concentration(pd.Series({"A": 1.0}))
    assert one["hhi"] == 10000 and one["effective_n"] == 1


def test_beta_of_leveraged_copy_is_two():
    rng = np.random.default_rng(7)
    bench = _series(rng.normal(0.0005, 0.01, 300))
    res = A.beta_alpha(bench * 2, bench, 0.065)
    assert res["beta"] == pytest.approx(2.0, rel=1e-6)


def test_risk_contributions_sum_to_one():
    rng = np.random.default_rng(1)
    rets = pd.DataFrame(rng.normal(0, 0.01, (250, 3)), columns=["A", "B", "C"])
    rc = A.risk_contributions(rets, pd.Series({"A": 0.5, "B": 0.3, "C": 0.2}))
    assert rc.sum() == pytest.approx(1.0)


def test_clean_replaces_nan_and_numpy_types():
    out = A.clean({"a": float("nan"), "b": np.float64(1.5), "c": [np.int64(2), None]})
    assert out == {"a": None, "b": 1.5, "c": [2, None]}


def _holding(sym, sector, value, vol=0.25, price=100.0):
    return {"symbol": sym, "sector": sector, "value": value, "price": price, "volatility": vol}


def test_rebalance_respects_stock_cap():
    holdings = [_holding("A", "S1", 50_000), _holding("B", "S2", 20_000), _holding("C", "S3", 15_000),
                _holding("D", "S4", 10_000), _holding("E", "S5", 5_000)]
    res = rebalance.suggest(holdings, max_stock=0.30, max_sector=0.50)
    targets = {t["symbol"]: t["target_weight"] for t in res["trades"]}
    assert targets["A"] <= 0.30 + 0.01
    sell = next(t for t in res["trades"] if t["symbol"] == "A")
    assert sell["action"] == "Sell" and sell["shares"] < 0
    # Whole shares: the traded value is shares × price.
    for t in res["trades"]:
        assert t["trade_value"] == pytest.approx(t["shares"] * 100.0)


def test_rebalance_explains_impossible_cap():
    res = rebalance.suggest([_holding("A", "S1", 60_000), _holding("B", "S1", 40_000)], max_stock=0.20, max_sector=0.35)
    assert any("can't be met" in n for n in res["notes"])
