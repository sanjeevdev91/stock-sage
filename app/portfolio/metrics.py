"""
app/portfolio/metrics.py
-------------------------
Computes all 8 portfolio risk metrics from holdings + investor age.

All metrics are pure functions — no side effects, no DB access.
Input: list of ManualHolding objects + age integer
Output: structured dict ready for JSON serialisation and charting

Data source: yfinance (free, no API key needed)
- Current prices: fast_info.last_price
- Historical returns: ticker.history(period="1y")
- Market cap: fast_info.market_cap
- Beta vs Nifty: computed from daily returns covariance

Metric computation order matches priority list:
1. Sector exposure
2. Single-stock concentration
3. Market cap split
4. Age-based allocation
5. Maximum drawdown
6. Beta
7. Sharpe ratio
8. VaR + CVaR
"""

import numpy as np
import pandas as pd
import yfinance as yf
import time
from app.models import ManualHolding

# Risk-free rate for Sharpe ratio — approximate India 10Y Gsec yield
RISK_FREE_RATE_ANNUAL = 0.068   # 6.8% as of mid-2026

# Nifty 50 ticker on Yahoo Finance
NIFTY_TICKER = "^NSEI"

# Market cap thresholds (INR crore — NSE SEBI classification)
LARGE_CAP_THRESHOLD = 20_000 * 1e7   # ₹20,000 crore in rupees
MID_CAP_THRESHOLD   =  5_000 * 1e7   # ₹5,000 crore in rupees

# Sector mapping for watchlist stocks + common Indian stocks
# yfinance sector data is unreliable for Indian stocks — use manual map
SECTOR_MAP = {
    "BEL.NS":        "Defence",
    "HAL.NS":        "Defence",
    "ICICIBANK.NS":  "Banking & Finance",
    "ITC.NS":        "FMCG",
    "JSWENERGY.NS":  "Energy",
    "LT.NS":         "Infrastructure",
    "M&M.NS":        "Automobile",
    "NTPC.NS":       "Energy",
    "RELIANCE.NS":   "Conglomerate",
    "HDFCBANK.NS":   "Banking & Finance",
    "TCS.NS":        "IT",
    "INFY.NS":       "IT",
    "WIPRO.NS":      "IT",
    "TATAMOTORS.NS": "Automobile",
    "MARUTI.NS":     "Automobile",
    "SUNPHARMA.NS":  "Pharma",
    "DRREDDY.NS":    "Pharma",
    "CIPLA.NS":      "Pharma",
    "AXISBANK.NS":   "Banking & Finance",
    "KOTAKBANK.NS":  "Banking & Finance",
    "SBIN.NS":       "Banking & Finance",
    "BAJFINANCE.NS": "Banking & Finance",
    "ADANIENT.NS":   "Conglomerate",
    "ADANIPORTS.NS": "Infrastructure",
    "TATASTEEL.NS":  "Metals",
    "HINDALCO.NS":   "Metals",
    "ONGC.NS":       "Energy",
    "BPCL.NS":       "Energy",
    "COALINDIA.NS":  "Energy",
    "POWERGRID.NS":  "Energy",
    "TITAN.NS":      "Consumer Discretionary",
    "NESTLEIND.NS":  "FMCG",
    "HINDUNILVR.NS": "FMCG",
    "ASIANPAINT.NS": "Consumer Discretionary",
    "ULTRACEMCO.NS": "Cement",
    "GRASIM.NS":     "Cement",
    "TECHM.NS":      "IT",
    "HCLTECH.NS":    "IT",
}


# ─────────────────────────────────────────────
# Data fetching — batched to minimise API calls
# ─────────────────────────────────────────────

def _fetch_market_data(symbols: list[str]) -> dict:
    """
    Fetch current price, market cap, and 1-year daily history
    for all symbols in one batch. Returns dict keyed by symbol.

    Returns:
    {
      "RELIANCE.NS": {
        "price": 2900.0,
        "market_cap": 1.96e13,
        "history": pd.DataFrame (Date, Close columns),
        "name": "Reliance Industries Ltd"
      }, ...
    }
    """
    data = {}

    for symbol in symbols:
        try:
            ticker = yf.Ticker(symbol)

            # Price and market cap from fast_info (light endpoint)
            fi          = ticker.fast_info
            price       = fi.last_price or fi.previous_close
            market_cap  = getattr(fi, "market_cap", None)

            # 1 year daily history for drawdown, beta, sharpe, VaR
            hist = ticker.history(period="1y", interval="1d")

            if hist.empty or price is None:
                print(f"  [metrics] No data for {symbol} — skipping")
                continue

            data[symbol] = {
                "price":      price,
                "market_cap": market_cap,
                "history":    hist[["Close"]].copy(),
                "name":       getattr(fi, "display_name", symbol.replace(".NS", "")),
            }

            time.sleep(0.5)   # be polite to Yahoo Finance

        except Exception as e:
            print(f"  [metrics] Error fetching {symbol}: {e}")
            continue

    return data


def _fetch_nifty_history() -> pd.DataFrame:
    """Fetch Nifty 50 1-year daily history for beta calculation."""
    try:
        nifty = yf.Ticker(NIFTY_TICKER)
        hist  = nifty.history(period="1y", interval="1d")
        return hist[["Close"]].copy()
    except Exception as e:
        print(f"  [metrics] Could not fetch Nifty data: {e}")
        return pd.DataFrame()


# ─────────────────────────────────────────────
# Metric 1 — Sector exposure
# ─────────────────────────────────────────────

def compute_sector_exposure(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    % of portfolio value allocated to each sector.
    Uses SECTOR_MAP for known stocks, falls back to 'Other' for unknowns.
    """
    sector_values = {}
    total_value   = 0

    for h in holdings:
        mdata = market_data.get(h.symbol)
        price = mdata["price"] if mdata else h.avg_cost   # fallback to cost if no live price
        value = price * h.qty

        sector = SECTOR_MAP.get(h.symbol, "Other")
        sector_values[sector] = sector_values.get(sector, 0) + value
        total_value += value

    if total_value == 0:
        return {"error": "Could not compute sector exposure — no valid prices"}

    breakdown = {
        sector: round((val / total_value) * 100, 2)
        for sector, val in sorted(sector_values.items(), key=lambda x: -x[1])
    }

    # Flag if any single sector > 40% (concentration risk)
    max_sector     = max(breakdown, key=breakdown.get)
    max_sector_pct = breakdown[max_sector]
    warning        = f"{max_sector} is {max_sector_pct}% of portfolio" if max_sector_pct > 40 else None

    return {
        "breakdown":   breakdown,
        "max_sector":  max_sector,
        "max_pct":     max_sector_pct,
        "warning":     warning,
        "total_value": round(total_value, 2),
    }


# ─────────────────────────────────────────────
# Metric 2 — Single-stock concentration
# ─────────────────────────────────────────────

def compute_concentration(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    Each stock as % of total portfolio value, ranked largest first.
    Flags if any single stock > 30% (over-concentrated).
    """
    stock_values = {}
    total_value  = 0

    for h in holdings:
        mdata = market_data.get(h.symbol)
        price = mdata["price"] if mdata else h.avg_cost
        value = price * h.qty
        stock_values[h.symbol] = value
        total_value += value

    if total_value == 0:
        return {"error": "No valid prices to compute concentration"}

    breakdown = {
        sym: round((val / total_value) * 100, 2)
        for sym, val in sorted(stock_values.items(), key=lambda x: -x[1])
    }

    max_stock     = max(breakdown, key=breakdown.get)
    max_pct       = breakdown[max_stock]
    warning       = f"{max_stock.replace('.NS','')} is {max_pct}% of portfolio — consider reducing" if max_pct > 30 else None

    return {
        "breakdown": breakdown,
        "max_stock": max_stock,
        "max_pct":   max_pct,
        "warning":   warning,
    }


# ─────────────────────────────────────────────
# Metric 3 — Market cap split
# ─────────────────────────────────────────────

def compute_market_cap_split(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    Classifies each holding as large/mid/small cap by market cap.
    Returns % of portfolio value in each cap category.
    """
    cap_values  = {"Large Cap": 0, "Mid Cap": 0, "Small Cap": 0, "Unknown": 0}
    total_value = 0

    cap_detail = []
    for h in holdings:
        mdata = market_data.get(h.symbol)
        if not mdata:
            cap_values["Unknown"] += h.avg_cost * h.qty
            total_value           += h.avg_cost * h.qty
            continue

        price      = mdata["price"]
        market_cap = mdata.get("market_cap")
        value      = price * h.qty
        total_value += value

        if market_cap is None:
            cap_cat = "Unknown"
        elif market_cap >= LARGE_CAP_THRESHOLD:
            cap_cat = "Large Cap"
        elif market_cap >= MID_CAP_THRESHOLD:
            cap_cat = "Mid Cap"
        else:
            cap_cat = "Small Cap"

        cap_values[cap_cat] += value
        cap_detail.append({
            "symbol":     h.symbol,
            "cap_cat":    cap_cat,
            "market_cap": round(market_cap / 1e7, 0) if market_cap else None,  # in crore
        })

    breakdown = {
        cat: round((val / total_value) * 100, 2) if total_value > 0 else 0
        for cat, val in cap_values.items()
        if val > 0
    }

    small_pct = breakdown.get("Small Cap", 0)
    warning   = f"{small_pct}% in small caps — higher volatility and liquidity risk" if small_pct > 30 else None

    return {
        "breakdown": breakdown,
        "detail":    cap_detail,
        "warning":   warning,
    }


# ─────────────────────────────────────────────
# Metric 4 — Age-based allocation
# ─────────────────────────────────────────────

def compute_age_allocation(
    holdings: list[ManualHolding],
    market_data: dict,
    age: int
) -> dict:
    """
    Compares actual equity allocation vs recommended allocation for the investor's age.
    Rule: recommended equity % = 100 - age (classic Indian financial planning guideline)

    Since this is a stock-only portfolio, we treat 100% as equity.
    The insight here is whether the RISK LEVEL of the equity is appropriate:
    - Young investors (age <30) can afford high-beta, small-cap, concentrated bets
    - Older investors (age >50) should have large-cap, diversified, low-beta portfolios
    """
    recommended_equity_pct = max(0, min(100, 100 - age))
    # Since all holdings are equity, actual equity = 100%
    actual_equity_pct = 100.0

    # Compute average market cap category as a proxy for risk level
    cap_result      = compute_market_cap_split(holdings, market_data)
    small_cap_pct   = cap_result["breakdown"].get("Small Cap", 0)
    mid_cap_pct     = cap_result["breakdown"].get("Mid Cap", 0)
    large_cap_pct   = cap_result["breakdown"].get("Large Cap", 0)

    # Risk profile based on age
    if age < 30:
        risk_profile   = "Aggressive"
        guidance       = "Your age supports higher risk. Small/mid-cap exposure is acceptable."
        suggested_caps = "Up to 40% small cap, 40% mid cap, 20% large cap"
    elif age < 45:
        risk_profile   = "Moderate"
        guidance       = "Balanced approach recommended. Limit small caps to 20% or less."
        suggested_caps = "Up to 20% small cap, 40% mid cap, 40% large cap"
    elif age < 60:
        risk_profile   = "Conservative"
        guidance       = "Capital preservation matters more now. Large caps should dominate."
        suggested_caps = "Up to 10% small cap, 25% mid cap, 65% large cap"
    else:
        risk_profile   = "Very Conservative"
        guidance       = "Focus on dividend-paying large caps. Consider shifting some equity to debt."
        suggested_caps = "Minimal small cap, 15% mid cap, 85% large cap"

    # Warning if risk level doesn't match age
    warning = None
    if age >= 45 and small_cap_pct > 20:
        warning = f"You're {age} years old with {small_cap_pct}% in small caps — consider reducing risk"
    elif age >= 60 and (small_cap_pct + mid_cap_pct) > 25:
        warning = f"High small+mid cap exposure ({small_cap_pct + mid_cap_pct}%) may be too risky at age {age}"

    return {
        "age":                   age,
        "risk_profile":          risk_profile,
        "recommended_equity_pct": recommended_equity_pct,
        "actual_equity_pct":     actual_equity_pct,
        "guidance":              guidance,
        "suggested_caps":        suggested_caps,
        "current_large_cap_pct": large_cap_pct,
        "current_mid_cap_pct":   mid_cap_pct,
        "current_small_cap_pct": small_cap_pct,
        "warning":               warning,
    }


# ─────────────────────────────────────────────
# Metric 5 — Maximum drawdown
# ─────────────────────────────────────────────

def compute_max_drawdown(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    Maximum peak-to-trough decline of the portfolio over the past 1 year.

    Method:
    1. Build a daily portfolio value series from individual stock histories
    2. Compute the running peak at each day
    3. Drawdown = (current value - peak) / peak
    4. Max drawdown = worst single trough

    Returns: max_drawdown %, worst period start/end dates
    """
    # Build combined portfolio daily value series
    portfolio_series = None

    for h in holdings:
        mdata = market_data.get(h.symbol)
        if not mdata or mdata["history"].empty:
            continue

        hist   = mdata["history"]["Close"] * h.qty
        hist.index = pd.to_datetime(hist.index).tz_localize(None)

        if portfolio_series is None:
            portfolio_series = hist
        else:
            portfolio_series = portfolio_series.add(hist, fill_value=0)

    if portfolio_series is None or len(portfolio_series) < 5:
        return {"error": "Insufficient historical data for drawdown calculation"}

    portfolio_series = portfolio_series.sort_index().dropna()

    # Compute drawdown series
    running_peak = portfolio_series.cummax()
    drawdown     = (portfolio_series - running_peak) / running_peak * 100

    max_dd       = round(drawdown.min(), 2)
    max_dd_date  = drawdown.idxmin()

    # Find the peak before the worst trough
    peak_date = running_peak[:max_dd_date].idxmax()

    # Recovery check — has it recovered since?
    post_trough    = portfolio_series[max_dd_date:]
    trough_value   = portfolio_series[max_dd_date]
    peak_value     = portfolio_series[peak_date]
    recovered      = any(post_trough >= peak_value)

    # Severity label
    if max_dd > -10:
        severity = "Low"
    elif max_dd > -20:
        severity = "Moderate"
    elif max_dd > -35:
        severity = "High"
    else:
        severity = "Severe"

    # Build series for chart (last 1 year, weekly)
    chart_data = drawdown.resample("W").min().reset_index()
    chart_data.columns = ["date", "drawdown"]
    chart_data["date"] = chart_data["date"].dt.strftime("%Y-%m-%d")

    return {
        "max_drawdown_pct":  max_dd,
        "peak_date":         str(peak_date.date()),
        "trough_date":       str(max_dd_date.date()),
        "recovered":         recovered,
        "severity":          severity,
        "chart_data":        chart_data.to_dict(orient="records"),
        "warning":           f"Max drawdown of {abs(max_dd)}% — {severity} risk" if abs(max_dd) > 15 else None,
    }


# ─────────────────────────────────────────────
# Metric 6 — Beta vs Nifty
# ─────────────────────────────────────────────

def compute_beta(
    holdings: list[ManualHolding],
    market_data: dict,
    nifty_history: pd.DataFrame
) -> dict:
    """
    Portfolio beta vs Nifty 50.
    Beta = covariance(portfolio returns, nifty returns) / variance(nifty returns)

    Beta > 1: portfolio moves more than the market (higher risk/reward)
    Beta < 1: portfolio moves less than the market (more defensive)
    Beta = 1: moves in line with market
    """
    if nifty_history.empty:
        return {"error": "Could not fetch Nifty data for beta calculation"}

    # Build daily portfolio value series
    portfolio_series = None
    total_value      = sum(
        (market_data[h.symbol]["price"] if h.symbol in market_data else h.avg_cost) * h.qty
        for h in holdings
    )

    for h in holdings:
        mdata = market_data.get(h.symbol)
        if not mdata or mdata["history"].empty:
            continue

        weight = (mdata["price"] * h.qty) / total_value if total_value > 0 else 1 / len(holdings)
        hist   = mdata["history"]["Close"] * weight
        hist.index = pd.to_datetime(hist.index).tz_localize(None)

        if portfolio_series is None:
            portfolio_series = hist
        else:
            portfolio_series = portfolio_series.add(hist, fill_value=0)

    if portfolio_series is None:
        return {"error": "No valid historical data for beta calculation"}

    # Daily returns
    port_returns  = portfolio_series.pct_change().dropna()
    nifty_close   = nifty_history["Close"].copy()
    nifty_close.index = pd.to_datetime(nifty_close.index).tz_localize(None)
    nifty_returns = nifty_close.pct_change().dropna()

    # Align on common dates
    common_idx    = port_returns.index.intersection(nifty_returns.index)
    if len(common_idx) < 30:
        return {"error": "Insufficient overlapping trading days for beta calculation"}

    port_ret  = port_returns[common_idx]
    nifty_ret = nifty_returns[common_idx]

    # Beta formula
    cov_matrix = np.cov(port_ret.values, nifty_ret.values)
    beta       = round(cov_matrix[0, 1] / cov_matrix[1, 1], 3)

    # Interpretation
    if beta < 0:
        interpretation = "Inverse correlation with market — portfolio moves opposite to Nifty"
    elif beta < 0.7:
        interpretation = "Defensive portfolio — moves less than market"
    elif beta < 1.0:
        interpretation = "Slightly defensive — moves less than market"
    elif beta < 1.2:
        interpretation = "Market-like — moves roughly in line with Nifty"
    elif beta < 1.5:
        interpretation = "Moderately aggressive — moves more than market"
    else:
        interpretation = "Highly aggressive — large amplified moves vs Nifty"

    return {
        "beta":           beta,
        "interpretation": interpretation,
        "trading_days":   len(common_idx),
        "warning":        f"High beta of {beta} — portfolio is {beta:.1f}x more volatile than Nifty" if beta > 1.5 else None,
    }


# ─────────────────────────────────────────────
# Metric 7 — Sharpe ratio
# ─────────────────────────────────────────────

def compute_sharpe_ratio(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    Sharpe Ratio = (Annualised Portfolio Return - Risk Free Rate) / Annualised Std Dev

    Uses 1-year daily returns for the portfolio.
    Risk-free rate: India 10Y G-sec yield (~6.8%)

    Sharpe > 1:    Good — adequate return for risk taken
    Sharpe 0.5–1:  Acceptable
    Sharpe < 0.5:  Poor — not enough return for risk
    Sharpe < 0:    Negative — would have been better in FD/Gsec
    """
    portfolio_series = None
    total_value      = sum(
        (market_data[h.symbol]["price"] if h.symbol in market_data else h.avg_cost) * h.qty
        for h in holdings
    )

    for h in holdings:
        mdata = market_data.get(h.symbol)
        if not mdata or mdata["history"].empty:
            continue

        weight = (mdata["price"] * h.qty) / total_value if total_value > 0 else 1 / len(holdings)
        hist   = mdata["history"]["Close"] * weight
        hist.index = pd.to_datetime(hist.index).tz_localize(None)

        if portfolio_series is None:
            portfolio_series = hist
        else:
            portfolio_series = portfolio_series.add(hist, fill_value=0)

    if portfolio_series is None or len(portfolio_series) < 30:
        return {"error": "Insufficient data for Sharpe ratio calculation"}

    daily_returns     = portfolio_series.pct_change().dropna()
    annual_return     = daily_returns.mean() * 252
    annual_std        = daily_returns.std() * np.sqrt(252)
    sharpe            = (annual_return - RISK_FREE_RATE_ANNUAL) / annual_std if annual_std > 0 else 0

    sharpe = round(sharpe, 3)

    if sharpe > 1.5:
        label = "Excellent"
    elif sharpe > 1.0:
        label = "Good"
    elif sharpe > 0.5:
        label = "Acceptable"
    elif sharpe > 0:
        label = "Poor"
    else:
        label = "Negative — underperforming risk-free rate"

    return {
        "sharpe_ratio":      sharpe,
        "label":             label,
        "annual_return_pct": round(annual_return * 100, 2),
        "annual_std_pct":    round(annual_std * 100, 2),
        "risk_free_rate_pct": round(RISK_FREE_RATE_ANNUAL * 100, 2),
        "warning":           f"Sharpe of {sharpe} — returns may not justify the risk taken" if sharpe < 0.5 else None,
    }


# ─────────────────────────────────────────────
# Metric 8 — VaR + CVaR (Historical Simulation)
# ─────────────────────────────────────────────

def compute_var_cvar(holdings: list[ManualHolding], market_data: dict) -> dict:
    """
    Value at Risk (VaR) and Conditional VaR (CVaR) at 95% confidence.

    Method: Historical simulation (non-parametric — no distribution assumption)
    - Use 1-year daily returns of the actual portfolio
    - VaR 95%: worst daily loss not exceeded 95% of the time
      i.e. "On 95% of days, I won't lose more than X%"
    - CVaR 95%: average of the worst 5% of days (expected shortfall)
      i.e. "When things go bad, I lose X% on average"

    CVaR is more useful than VaR for tail risk — it tells you what happens
    in the worst scenarios, not just the boundary.
    """
    portfolio_series = None
    total_value      = sum(
        (market_data[h.symbol]["price"] if h.symbol in market_data else h.avg_cost) * h.qty
        for h in holdings
    )

    for h in holdings:
        mdata = market_data.get(h.symbol)
        if not mdata or mdata["history"].empty:
            continue

        weight = (mdata["price"] * h.qty) / total_value if total_value > 0 else 1 / len(holdings)
        hist   = mdata["history"]["Close"] * weight
        hist.index = pd.to_datetime(hist.index).tz_localize(None)

        if portfolio_series is None:
            portfolio_series = hist
        else:
            portfolio_series = portfolio_series.add(hist, fill_value=0)

    if portfolio_series is None or len(portfolio_series) < 30:
        return {"error": "Insufficient data for VaR/CVaR calculation"}

    daily_returns = portfolio_series.pct_change().dropna().values
    daily_returns_sorted = np.sort(daily_returns)

    # 95% VaR — the 5th percentile of returns
    var_95  = round(float(np.percentile(daily_returns, 5)) * 100, 3)

    # 95% CVaR — mean of all returns below VaR threshold
    threshold = np.percentile(daily_returns, 5)
    tail      = daily_returns[daily_returns <= threshold]
    cvar_95   = round(float(tail.mean()) * 100, 3) if len(tail) > 0 else var_95

    # In rupee terms based on total portfolio value
    var_inr  = round(abs(var_95 / 100) * total_value, 2)
    cvar_inr = round(abs(cvar_95 / 100) * total_value, 2)

    # Return distribution for chart (histogram bins)
    hist_counts, hist_edges = np.histogram(daily_returns * 100, bins=30)
    chart_data = [
        {"bin": round(float(hist_edges[i]), 2), "count": int(hist_counts[i])}
        for i in range(len(hist_counts))
    ]

    return {
        "var_95_pct":   var_95,
        "cvar_95_pct":  cvar_95,
        "var_95_inr":   var_inr,
        "cvar_95_inr":  cvar_inr,
        "total_value":  round(total_value, 2),
        "trading_days": len(daily_returns),
        "chart_data":   chart_data,
        "interpretation": (
            f"On a typical bad day (5% of trading days), expect to lose {abs(var_95):.1f}% "
            f"(₹{var_inr:,.0f}). In extreme scenarios, average loss is {abs(cvar_95):.1f}% "
            f"(₹{cvar_inr:,.0f})."
        ),
        "warning": f"High tail risk — CVaR of {abs(cvar_95):.1f}% on bad days" if abs(cvar_95) > 4 else None,
    }


# ─────────────────────────────────────────────
# Master function — compute all 8 metrics
# ─────────────────────────────────────────────

def compute_all_metrics(holdings: list[ManualHolding], age: int) -> dict:
    """
    Entry point called by /api/portfolio/analyse.
    Fetches all market data once, then computes all 8 metrics.

    Returns structured dict with all metrics + metadata.
    """
    symbols = [h.symbol for h in holdings]
    print(f"[metrics] Fetching market data for: {symbols}")

    market_data    = _fetch_market_data(symbols)
    nifty_history  = _fetch_nifty_history()

    print(f"[metrics] Got data for {len(market_data)}/{len(symbols)} symbols")
    print(f"[metrics] Computing 8 metrics...")

    # Compute current portfolio value for summary
    total_invested = sum(h.qty * h.avg_cost for h in holdings)
    total_current  = sum(
        market_data[h.symbol]["price"] * h.qty
        if h.symbol in market_data else h.avg_cost * h.qty
        for h in holdings
    )
    total_pnl      = total_current - total_invested
    total_pnl_pct  = (total_pnl / total_invested * 100) if total_invested > 0 else 0

    return {
        "summary": {
            "total_invested":  round(total_invested, 2),
            "total_current":   round(total_current, 2),
            "total_pnl":       round(total_pnl, 2),
            "total_pnl_pct":   round(total_pnl_pct, 2),
            "num_stocks":      len(holdings),
            "age":             age,
        },
        "metrics": {
            "sector_exposure":   compute_sector_exposure(holdings, market_data),
            "concentration":     compute_concentration(holdings, market_data),
            "market_cap_split":  compute_market_cap_split(holdings, market_data),
            "age_allocation":    compute_age_allocation(holdings, market_data, age),
            "max_drawdown":      compute_max_drawdown(holdings, market_data),
            "beta":              compute_beta(holdings, market_data, nifty_history),
            "sharpe_ratio":      compute_sharpe_ratio(holdings, market_data),
            "var_cvar":          compute_var_cvar(holdings, market_data),
        }
    }