"""Annual statements for any NSE stock from Yahoo Finance (free), in ₹ crore."""

from __future__ import annotations

import logging
import math

import pandas as pd

from stocksage.market import prices as market
from stocksage.market.symbols import yahoo_symbol

log = logging.getLogger(__name__)

# canonical field → Yahoo row names in order of preference
MAP = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "sga": ["Selling General And Administration"],
    "ebitda": ["EBITDA", "Normalized EBITDA"],
    "depreciation": ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement",
                     "Depreciation Amortization Depletion"],
    "ebit": ["EBIT", "Operating Income"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
    "pbt": ["Pretax Income"],
    "tax": ["Tax Provision"],
    "net_profit": ["Net Income Common Stockholders", "Net Income", "Net Income From Continuing Operation Net Minority Interest"],
    "eps": ["Diluted EPS", "Basic EPS"],
    "other_income": ["Other Non Operating Income Expenses"],
    "total_assets": ["Total Assets"],
    "current_assets": ["Current Assets"],
    "cash": ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"],
    "receivables": ["Accounts Receivable", "Receivables"],
    "inventory": ["Inventory"],
    "fixed_assets": ["Net PPE"],
    "current_liabilities": ["Current Liabilities"],
    "payables": ["Accounts Payable", "Payables"],
    "total_debt": ["Total Debt"],
    "total_liabilities": ["Total Liabilities Net Minority Interest"],
    "total_equity": ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"],
    "share_capital": ["Capital Stock", "Common Stock"],
    "reserves": ["Retained Earnings"],
    "shares_outstanding": ["Ordinary Shares Number", "Share Issued"],
    "cfo": ["Operating Cash Flow"],
    "capex": ["Capital Expenditure"],
    "cfi": ["Investing Cash Flow"],
    "cff": ["Financing Cash Flow"],
    "dividends_paid": ["Cash Dividends Paid", "Common Stock Dividend Paid"],
}
NOT_MONEY = {"eps"}
COUNT_FIELDS = {"shares_outstanding"}
POSITIVE = {"capex", "dividends_paid", "interest"}


def _fy(col) -> str:
    ts = pd.Timestamp(col)
    # Indian FY ends in March: year ending 2026-03-31 → FY2026
    return f"FY{ts.year if ts.month <= 6 else ts.year + 1}"


def statements(symbol: str) -> dict:
    from stocksage.market.prices import yf
    tk = yf.Ticker(yahoo_symbol(symbol))
    frames = []
    for attr in ("income_stmt", "balance_sheet", "cashflow"):
        try:
            df = getattr(tk, attr)
            if df is not None and not df.empty:
                frames.append(df)
        except Exception as e:
            log.warning("Yahoo %s for %s failed: %s", attr, symbol, e)
    if not frames:
        raise ValueError(f"Yahoo Finance has no financial statements for {symbol}.")
    years: dict[str, dict] = {}
    for df in frames:
        for col in df.columns:
            fy = _fy(col)
            bucket = years.setdefault(fy, {})
            for field, names in MAP.items():
                if field in bucket:
                    continue
                for n in names:
                    if n in df.index:
                        v = df.at[n, col]
                        try:
                            v = float(v)
                        except (TypeError, ValueError):
                            continue
                        if math.isnan(v):
                            continue
                        if field in COUNT_FIELDS:
                            v = v / 1e7
                        elif field not in NOT_MONEY:
                            v = v / 1e7
                        if field in POSITIVE:
                            v = abs(v)
                        bucket[field] = round(v, 2)
                        break
    # Drop near-empty years (Yahoo sometimes returns a stub column).
    years = {y: d for y, d in years.items() if len(d) >= 8}
    if not years:
        raise ValueError(f"Statements for {symbol} were too incomplete to analyse.")
    info = market.company_info(symbol)
    return {
        "company": {"name": info.get("name") or symbol, "symbol": symbol, "sector": info.get("sector"),
                    "industry": info.get("industry"), "basis": "consolidated", "source": "Yahoo Finance"},
        "statements": dict(sorted(years.items())),
        "market": {"market_cap_cr": info["market_cap"] / 1e7 if info.get("market_cap") else None,
                   "pe": info.get("pe"), "pb": info.get("pb"), "ev_ebitda": info.get("ev_ebitda"),
                   "dividend_yield": info.get("dividend_yield")},
        "qualitative": {},
    }
