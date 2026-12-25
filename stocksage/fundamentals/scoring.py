"""
Classic forensic/quality scores and the category report card.

- Piotroski F-score (0-9): financial strength improving year on year.
- Altman Z''-score (emerging-markets version): bankruptcy-risk zones.
- Beneish M-score (8 variables): likelihood of earnings manipulation.
- Report card: each category scored 0-100 from transparent thresholds.
"""

from __future__ import annotations

from stocksage.fundamentals.ratios import _div, fill_derived


def piotroski(cur: dict, prev: dict) -> dict:
    c, p = fill_derived(cur), fill_derived(prev)
    checks = []

    def add(name, ok):
        if ok is not None:
            checks.append({"name": name, "pass": bool(ok)})

    roa_c = _div(c.get("net_profit"), c.get("total_assets"))
    roa_p = _div(p.get("net_profit"), p.get("total_assets"))
    add("Positive net profit (ROA > 0)", roa_c > 0 if roa_c is not None else None)
    add("Positive operating cash flow", c["cfo"] > 0 if c.get("cfo") is not None else None)
    add("ROA improved", roa_c > roa_p if None not in (roa_c, roa_p) else None)
    add("Cash flow exceeds profit (quality earnings)",
        c["cfo"] > c["net_profit"] if None not in (c.get("cfo"), c.get("net_profit")) else None)
    lev_c, lev_p = _div(c.get("total_debt"), c.get("total_assets")), _div(p.get("total_debt"), p.get("total_assets"))
    add("Leverage fell", lev_c <= lev_p if None not in (lev_c, lev_p) else None)
    cr_c = _div(c.get("current_assets"), c.get("current_liabilities"))
    cr_p = _div(p.get("current_assets"), p.get("current_liabilities"))
    add("Current ratio improved", cr_c > cr_p if None not in (cr_c, cr_p) else None)
    sh_c, sh_p = c.get("shares_outstanding"), p.get("shares_outstanding")
    add("No new shares issued", sh_c <= sh_p * 1.005 if None not in (sh_c, sh_p) else None)
    def gm(s):
        if s.get("revenue") and s.get("cogs") is not None:
            return (s["revenue"] - s["cogs"]) / s["revenue"]
        return _div(s.get("ebitda"), s.get("revenue"))
    gm_c, gm_p = gm(c), gm(p)
    add("Margin improved", gm_c > gm_p if None not in (gm_c, gm_p) else None)
    at_c, at_p = _div(c.get("revenue"), c.get("total_assets")), _div(p.get("revenue"), p.get("total_assets"))
    add("Asset turnover improved", at_c > at_p if None not in (at_c, at_p) else None)
    score = sum(1 for x in checks if x["pass"])
    n = len(checks)
    label = None
    if n >= 7:
        ratio = score / n
        label = "Strong" if ratio >= 7 / 9 else "Average" if ratio >= 4 / 9 else "Weak"
    return {"score": score, "max": n, "label": label, "checks": checks}


def altman(cur: dict) -> dict:
    c = fill_derived(cur)
    ta = c.get("total_assets")
    tl = c.get("total_liabilities")
    if not ta or not tl or c.get("current_assets") is None or c.get("current_liabilities") is None or c.get("ebit") is None:
        return {"z": None, "zone": None}
    retained = c.get("reserves")
    if retained is None and c.get("total_equity") is not None:
        retained = c["total_equity"] - (c.get("share_capital") or 0)
    x1 = (c["current_assets"] - c["current_liabilities"]) / ta
    x2 = (retained or 0) / ta
    x3 = c["ebit"] / ta
    x4 = (c.get("total_equity") or 0) / tl
    z = 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4
    zone = "Safe" if z > 2.6 else "Grey" if z >= 1.1 else "Distress"
    return {"z": round(z, 2), "zone": zone}


def beneish(cur: dict, prev: dict) -> dict:
    c, p = fill_derived(cur), fill_derived(prev)
    nonzero = ["revenue", "receivables", "total_assets", "current_assets", "fixed_assets"]
    if (any(not c.get(k) for k in nonzero) or any(not p.get(k) for k in nonzero)
            or c.get("net_profit") is None or c.get("cfo") is None):
        return {"m": None, "flag": None}
    approx = []
    dsri = (c["receivables"] / c["revenue"]) / (p["receivables"] / p["revenue"])
    if c.get("cogs") is not None and p.get("cogs") is not None:
        gm_c = (c["revenue"] - c["cogs"]) / c["revenue"]
        gm_p = (p["revenue"] - p["cogs"]) / p["revenue"]
        gmi = gm_p / gm_c if gm_c else 1.0
    else:
        gmi = 1.0
        approx.append("gross margin")
    aq_c = 1 - (c["current_assets"] + c["fixed_assets"]) / c["total_assets"]
    aq_p = 1 - (p["current_assets"] + p["fixed_assets"]) / p["total_assets"]
    aqi = aq_c / aq_p if aq_p else 1.0
    sgi = c["revenue"] / p["revenue"]
    if c.get("depreciation") and p.get("depreciation"):
        depi = (p["depreciation"] / (p["depreciation"] + p["fixed_assets"])) / (
            c["depreciation"] / (c["depreciation"] + c["fixed_assets"]))
    else:
        depi = 1.0
        approx.append("depreciation")
    if c.get("sga") and p.get("sga"):
        sgai = (c["sga"] / c["revenue"]) / (p["sga"] / p["revenue"])
    else:
        sgai = 1.0
        approx.append("SG&A")
    lev = lambda s: ((s.get("current_liabilities") or 0) + (s.get("total_debt") or 0)) / s["total_assets"]  # noqa: E731
    lvgi = lev(c) / lev(p) if lev(p) else 1.0
    tata = (c["net_profit"] - c["cfo"]) / c["total_assets"]
    m = (-4.84 + 0.92 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi + 0.115 * depi
         - 0.172 * sgai + 4.679 * tata - 0.327 * lvgi)
    return {"m": round(m, 2), "flag": m > -1.78, "approximate": approx,
            "components": {k: round(v, 3) for k, v in
                           dict(DSRI=dsri, GMI=gmi, AQI=aqi, SGI=sgi, DEPI=depi, SGAI=sgai, TATA=tata, LVGI=lvgi).items()}}


# ─────────────────────────────────────────────────────────────────────────────
# Report card
# ─────────────────────────────────────────────────────────────────────────────

def _lin(x, bad, good):
    """Map x onto 0-100 where `bad`→0 and `good`→100 (works for either direction)."""
    if x is None:
        return None
    t = (x - bad) / (good - bad)
    return max(0.0, min(100.0, t * 100))


def grade(score: float | None) -> str | None:
    if score is None:
        return None
    return "A" if score >= 80 else "B" if score >= 65 else "C" if score >= 50 else "D" if score >= 35 else "E"


def report_card(ratios: dict[str, dict], cagrs: dict, scores: dict, valuation: dict, is_financial: bool) -> dict:
    years = sorted(ratios)
    latest = ratios[years[-1]] if years else {}
    recent = [ratios[y] for y in years[-3:]]

    def avg(key):
        vals = [r[key] for r in recent if r.get(key) is not None]
        return sum(vals) / len(vals) if vals else None

    fcf_pos = [r["fcf"] > 0 for r in recent if r.get("fcf") is not None]
    cats = {
        "Profitability": [
            ("ROE", latest.get("roe"), _lin(latest.get("roe"), 0.04, 0.20), "pct"),
            ("ROCE", latest.get("roce"), _lin(latest.get("roce"), 0.06, 0.22), "pct"),
            ("Net margin", latest.get("net_margin"), _lin(latest.get("net_margin"), 0.0, 0.15), "pct"),
            ("EBITDA margin", latest.get("ebitda_margin"), _lin(latest.get("ebitda_margin"), 0.05, 0.25), "pct"),
        ],
        "Growth": [
            ("Revenue CAGR", cagrs.get("revenue"), _lin(cagrs.get("revenue"), 0.0, 0.15), "pct"),
            ("Profit CAGR", cagrs.get("net_profit"), _lin(cagrs.get("net_profit"), 0.0, 0.18), "pct"),
            ("Revenue growth (latest)", latest.get("revenue_growth"), _lin(latest.get("revenue_growth"), -0.05, 0.15), "pct"),
        ],
        "Financial strength": [
            ("Debt / equity", latest.get("debt_equity"), _lin(latest.get("debt_equity"), 2.0, 0.1), "x"),
            ("Interest coverage", latest.get("interest_coverage"), _lin(latest.get("interest_coverage"), 1.5, 10), "x"),
            ("Net debt / EBITDA", latest.get("net_debt_ebitda"), _lin(latest.get("net_debt_ebitda"), 4.0, 0.0), "x"),
            ("Altman Z''", scores.get("altman", {}).get("z"), _lin(scores.get("altman", {}).get("z"), 1.1, 3.5), "num"),
        ],
        "Liquidity": [
            ("Current ratio", latest.get("current_ratio"), _lin(latest.get("current_ratio"), 0.8, 2.0), "x"),
            ("Quick ratio", latest.get("quick_ratio"), _lin(latest.get("quick_ratio"), 0.5, 1.3), "x"),
            ("Cash ratio", latest.get("cash_ratio"), _lin(latest.get("cash_ratio"), 0.05, 0.6), "x"),
        ],
        "Cash-flow quality": [
            ("Cash flow / profit (3y avg)", avg("cfo_to_profit"), _lin(avg("cfo_to_profit"), 0.5, 1.1), "x"),
            ("FCF margin", latest.get("fcf_margin"), _lin(latest.get("fcf_margin"), -0.05, 0.12), "pct"),
            ("Years with positive FCF", (sum(fcf_pos) / len(fcf_pos)) if fcf_pos else None,
             (sum(fcf_pos) / len(fcf_pos) * 100) if fcf_pos else None, "pct"),
        ],
        "Efficiency": [
            ("Asset turnover", latest.get("asset_turnover"), _lin(latest.get("asset_turnover"), 0.3, 1.5), "x"),
            ("ROA", latest.get("roa"), _lin(latest.get("roa"), 0.01, 0.12), "pct"),
            ("Receivable days", latest.get("receivable_days"), _lin(latest.get("receivable_days"), 150, 30), "days"),
        ],
    }
    if valuation:
        cats["Valuation"] = [
            ("P/E", valuation.get("pe"), _lin(valuation.get("pe"), 70, 12), "x"),
            ("P/B", valuation.get("pb"), _lin(valuation.get("pb"), 12, 1.5), "x"),
            ("EV / EBITDA", valuation.get("ev_ebitda"), _lin(valuation.get("ev_ebitda"), 40, 8), "x"),
            ("FCF yield", valuation.get("fcf_yield"), _lin(valuation.get("fcf_yield"), -0.01, 0.06), "pct"),
        ]
    if is_financial:
        # Bank/NBFC balance sheets make liquidity, leverage and FCF ratios meaningless.
        for k in ("Liquidity", "Financial strength", "Cash-flow quality"):
            cats.pop(k, None)
        cats["Efficiency"] = [m for m in cats["Efficiency"] if m[0] == "ROA"]
        cats["Profitability"] = [m for m in cats["Profitability"] if m[0] in ("ROE", "Net margin")]

    weights = {"Profitability": 1.3, "Growth": 1.0, "Financial strength": 1.2, "Liquidity": 0.6,
               "Cash-flow quality": 1.2, "Efficiency": 0.7, "Valuation": 0.8}
    out, total, wsum = [], 0.0, 0.0
    for name, metrics in cats.items():
        scored = [m[2] for m in metrics if m[2] is not None]
        score = sum(scored) / len(scored) if scored else None
        out.append({"name": name, "score": round(score) if score is not None else None, "grade": grade(score),
                    "metrics": [{"name": m[0], "value": m[1], "score": round(m[2]) if m[2] is not None else None,
                                 "format": m[3]} for m in metrics]})
        if score is not None:
            total += score * weights.get(name, 1)
            wsum += weights.get(name, 1)
    overall = total / wsum if wsum else None
    return {"categories": out, "overall": {"score": round(overall) if overall is not None else None,
                                           "grade": grade(overall)}}
