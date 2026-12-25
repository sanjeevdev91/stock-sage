"""Financial ratios per fiscal year, from standardised statements (₹ crore)."""

from __future__ import annotations


def _div(a, b):
    try:
        if a is None or b is None or b == 0:
            return None
        return a / b
    except TypeError:
        return None


def _avg(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (a + b) / 2


def _g(cur, prev):
    """Growth rate; undefined when the base is ≤ 0."""
    if cur is None or prev is None or prev <= 0:
        return None
    return cur / prev - 1


def fill_derived(st: dict) -> dict:
    """Fill fields that can be derived from others (works on a copy)."""
    s = dict(st)
    if s.get("ebit") is None and s.get("pbt") is not None and s.get("interest") is not None:
        s["ebit"] = s["pbt"] + s["interest"]
    if s.get("ebitda") is None and s.get("ebit") is not None and s.get("depreciation") is not None:
        s["ebitda"] = s["ebit"] + s["depreciation"] - (s.get("other_income") or 0)
    if s.get("total_liabilities") is None and s.get("total_assets") is not None and s.get("total_equity") is not None:
        s["total_liabilities"] = s["total_assets"] - s["total_equity"]
    if s.get("cfo") is not None and s.get("capex") is not None:
        s["fcf"] = s["cfo"] - abs(s["capex"])
    return s


def compute(statements: dict[str, dict]) -> dict[str, dict]:
    years = sorted(statements)
    filled = {y: fill_derived(statements[y]) for y in years}
    out: dict[str, dict] = {}
    for i, y in enumerate(years):
        s = filled[y]
        p = filled[years[i - 1]] if i > 0 else {}
        avg_eq = _avg(s.get("total_equity"), p.get("total_equity"))
        avg_assets = _avg(s.get("total_assets"), p.get("total_assets"))
        cap_employed = None
        if s.get("total_equity") is not None:
            cap_employed = s["total_equity"] + (s.get("total_debt") or 0)
        rev = s.get("revenue")
        cogs_or_rev = s.get("cogs") or rev
        r = {
            "revenue_growth": _g(rev, p.get("revenue")),
            "ebitda_growth": _g(s.get("ebitda"), p.get("ebitda")),
            "profit_growth": _g(s.get("net_profit"), p.get("net_profit")),
            "eps_growth": _g(s.get("eps"), p.get("eps")),
            "gross_margin": _div((rev - s["cogs"]) if (rev is not None and s.get("cogs") is not None) else None, rev),
            "ebitda_margin": _div(s.get("ebitda"), rev),
            "ebit_margin": _div(s.get("ebit"), rev),
            "net_margin": _div(s.get("net_profit"), rev),
            "roe": _div(s.get("net_profit"), avg_eq),
            "roa": _div(s.get("net_profit"), avg_assets),
            "roce": _div(s.get("ebit"), cap_employed),
            "asset_turnover": _div(rev, avg_assets),
            "current_ratio": _div(s.get("current_assets"), s.get("current_liabilities")),
            "quick_ratio": _div((s["current_assets"] - (s.get("inventory") or 0)) if s.get("current_assets") is not None else None,
                                s.get("current_liabilities")),
            "cash_ratio": _div(s.get("cash"), s.get("current_liabilities")),
            "debt_equity": _div(s.get("total_debt"), s.get("total_equity")),
            "net_debt": (s["total_debt"] - (s.get("cash") or 0)) if s.get("total_debt") is not None else None,
            "net_debt_ebitda": _div((s["total_debt"] - (s.get("cash") or 0)) if s.get("total_debt") is not None else None,
                                    s.get("ebitda")),
            "interest_coverage": _div(s.get("ebit"), s.get("interest")) if (s.get("interest") or 0) > 0 else None,
            "cfo_to_profit": _div(s.get("cfo"), s.get("net_profit")) if (s.get("net_profit") or 0) > 0 else None,
            "fcf": s.get("fcf"),
            "fcf_margin": _div(s.get("fcf"), rev),
            "receivable_days": (_div(s.get("receivables"), rev) * 365) if _div(s.get("receivables"), rev) is not None else None,
            "inventory_days": (_div(s.get("inventory"), cogs_or_rev) * 365) if _div(s.get("inventory"), cogs_or_rev) is not None else None,
            "payable_days": (_div(s.get("payables"), cogs_or_rev) * 365) if _div(s.get("payables"), cogs_or_rev) is not None else None,
            "effective_tax_rate": _div(s.get("tax"), s.get("pbt")) if (s.get("pbt") or 0) > 0 else None,
            "other_income_share": _div(s.get("other_income"), s.get("pbt")) if (s.get("pbt") or 0) > 0 else None,
            "dividend_payout": _div(s.get("dividends_paid"), s.get("net_profit")) if (s.get("net_profit") or 0) > 0 else None,
            "share_change": _g(s.get("shares_outstanding"), p.get("shares_outstanding")),
            "debt_growth": _g(s.get("total_debt"), p.get("total_debt")),
            "receivables_growth": _g(s.get("receivables"), p.get("receivables")),
        }
        if r["receivable_days"] is not None and r["inventory_days"] is not None and r["payable_days"] is not None:
            r["cash_conversion_cycle"] = r["receivable_days"] + r["inventory_days"] - r["payable_days"]
        out[y] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}
    return out


def cagr(statements: dict[str, dict], field: str) -> tuple[float | None, int]:
    years = [y for y in sorted(statements) if statements[y].get(field) is not None]
    if len(years) < 2:
        return None, 0
    first, last = statements[years[0]][field], statements[years[-1]][field]
    n = int(years[-1][2:]) - int(years[0][2:])
    if n <= 0 or first <= 0 or last <= 0:
        return None, n
    return (last / first) ** (1 / n) - 1, n


def valuation(latest: dict, market: dict) -> dict:
    mcap = market.get("market_cap_cr")
    if not mcap:
        return {}
    s = fill_derived(latest)
    ev = mcap + (s.get("total_debt") or 0) - (s.get("cash") or 0)
    out = {
        "market_cap_cr": mcap,
        "pe": market.get("pe") or (_div(mcap, s.get("net_profit")) if (s.get("net_profit") or 0) > 0 else None),
        "pb": market.get("pb") or (_div(mcap, s.get("total_equity")) if (s.get("total_equity") or 0) > 0 else None),
        "ev_ebitda": _div(ev, s.get("ebitda")) if (s.get("ebitda") or 0) > 0 else None,
        "fcf_yield": _div(s.get("fcf"), mcap),
        "earnings_yield": _div(s.get("net_profit"), mcap),
        "dividend_yield": market.get("dividend_yield"),
    }
    return out
