"""Canonical financial-statement fields. All money values are ₹ crore."""

INCOME = {
    "revenue": "Revenue from operations",
    "other_income": "Other income",
    "cogs": "Cost of materials / goods sold",
    "employee_cost": "Employee benefit expense",
    "sga": "Selling, general & admin expenses",
    "ebitda": "EBITDA (operating profit before depreciation)",
    "depreciation": "Depreciation & amortisation",
    "ebit": "EBIT (operating profit)",
    "interest": "Finance costs",
    "pbt": "Profit before tax",
    "tax": "Tax expense",
    "net_profit": "Net profit (attributable to owners)",
    "eps": "Diluted EPS (₹)",
}
BALANCE = {
    "total_assets": "Total assets",
    "current_assets": "Current assets",
    "cash": "Cash, bank & liquid investments",
    "receivables": "Trade receivables",
    "inventory": "Inventories",
    "fixed_assets": "Net fixed assets (PPE incl. CWIP)",
    "current_liabilities": "Current liabilities",
    "payables": "Trade payables",
    "total_debt": "Total borrowings (long + short term)",
    "total_liabilities": "Total liabilities (excl. equity)",
    "total_equity": "Total equity (net worth)",
    "share_capital": "Equity share capital",
    "reserves": "Reserves & surplus / retained earnings",
    "shares_outstanding": "Shares outstanding (crore)",
}
CASHFLOW = {
    "cfo": "Cash flow from operations",
    "capex": "Capital expenditure (positive number)",
    "cfi": "Cash flow from investing",
    "cff": "Cash flow from financing",
    "dividends_paid": "Dividends paid (positive number)",
}
ALL = {**INCOME, **BALANCE, **CASHFLOW}
