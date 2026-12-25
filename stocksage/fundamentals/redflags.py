"""
Red-flag rules. Each returns evidence in plain language so the user can check
the numbers themselves. Severity: critical > serious > warning.
"""

from __future__ import annotations


def _pct(x):
    return f"{x * 100:.0f}%"


def detect(statements: dict, ratios: dict, scores: dict, qualitative: dict, is_financial: bool) -> list[dict]:
    years = sorted(ratios)
    if not years:
        return []
    flags: list[dict] = []
    L, ly = ratios[years[-1]], years[-1]
    P = ratios[years[-2]] if len(years) > 1 else {}
    S = statements[ly]
    recent = years[-3:]

    def add(fid, severity, title, detail):
        flags.append({"id": fid, "severity": severity, "title": title, "detail": detail})

    # ── Earnings quality ─────────────────────────────────────────────────
    np_sum = sum(statements[y].get("net_profit") or 0 for y in recent)
    cfo_vals = [statements[y].get("cfo") for y in recent]
    # A lender's operating cash flow swings with loan growth, so this test is for non-financials.
    if not is_financial and np_sum > 0 and all(v is not None for v in cfo_vals) and len(recent) >= 2:
        ratio = sum(cfo_vals) / np_sum
        if ratio < 0.7:
            add("cash_conversion", "serious" if ratio < 0.4 else "warning", "Profits are not turning into cash",
                f"Operating cash flow was only {ratio:.2f}× reported profit over {len(recent)} years "
                f"({recent[0]}–{recent[-1]}). Healthy businesses are usually near or above 1×.")
    if not is_financial:
        rd, prd = L.get("receivable_days"), P.get("receivable_days")
        if rd and prd and rd > 60 and rd > prd * 1.25:
            add("receivables", "serious" if rd > prd * 1.5 else "warning", "Customers are paying more slowly",
                f"Receivable days rose from {prd:.0f} to {rd:.0f} in {ly}. Rising receivables can mean aggressive "
                "revenue recognition or weak customers.")
        rg, revg = L.get("receivables_growth"), L.get("revenue_growth")
        if rg is not None and revg is not None and rg > revg + 0.25 and rg > 0.2:
            add("receivables_vs_sales", "warning", "Receivables growing much faster than sales",
                f"Receivables grew {_pct(rg)} vs revenue {_pct(revg)} in {ly}.")
        idays, pidays = L.get("inventory_days"), P.get("inventory_days")
        if idays and pidays and idays > 45 and idays > pidays * 1.3:
            add("inventory", "warning", "Inventory is piling up",
                f"Inventory days rose from {pidays:.0f} to {idays:.0f} — demand may be slowing or stock may be obsolete.")
    ois = L.get("other_income_share")
    if not is_financial and ois is not None and ois > 0.3:
        add("other_income", "warning", "Profit leans on other income",
            f"Other income is {_pct(ois)} of profit before tax in {ly}; core operations earn less than headline profit suggests.")
    etr = L.get("effective_tax_rate")
    if etr is not None and (etr < 0.10 or etr > 0.40):
        add("tax_rate", "warning", "Unusual tax rate",
            f"Effective tax rate was {_pct(etr)} in {ly} (India's corporate rate is ~25%). Check for one-offs.")

    # ── Leverage & solvency ──────────────────────────────────────────────
    if not is_financial:
        de = L.get("debt_equity")
        if de is not None and de > 1.5:
            add("leverage", "serious", "High debt", f"Debt is {de:.2f}× equity in {ly}.")
        elif de is not None and de > 1.0 and (P.get("debt_equity") or 0) < de:
            add("leverage_rising", "warning", "Debt rising", f"Debt/equity rose to {de:.2f}× in {ly}.")
        ic = L.get("interest_coverage")
        if ic is not None and ic < 1.5:
            add("coverage", "critical", "Struggling to cover interest",
                f"Operating profit covers interest only {ic:.1f}× in {ly}.")
        elif ic is not None and ic < 3:
            add("coverage_low", "warning", "Thin interest cover", f"Interest coverage is {ic:.1f}× in {ly} (comfortable is 3×+).")
        cr = L.get("current_ratio")
        if cr is not None and cr < 1:
            add("liquidity", "warning", "Short-term obligations exceed short-term assets",
                f"Current ratio is {cr:.2f} in {ly}.")
        dg, rvg = L.get("debt_growth"), L.get("revenue_growth")
        material = (de or 0) > 0.3 or (S.get("total_debt") or 0) > 0.1 * (S.get("total_assets") or float("inf"))
        if dg is not None and rvg is not None and dg > rvg + 0.2 and dg > 0.25 and material:
            add("debt_vs_sales", "warning", "Borrowing faster than growing",
                f"Debt grew {_pct(dg)} while revenue grew {_pct(rvg)} in {ly}.")
        fcfs = [ratios[y].get("fcf") for y in recent]
        if len(fcfs) >= 3 and all(f is not None and f < 0 for f in fcfs):
            add("fcf_negative", "serious" if (L.get("debt_growth") or 0) > 0.1 else "warning",
                "Burning cash for 3 years", "Free cash flow (operating cash flow minus capex) was negative every year "
                f"from {recent[0]} to {recent[-1]}" + (", funded by more debt." if (L.get("debt_growth") or 0) > 0.1 else "."))
        z = scores.get("altman", {})
        if z.get("zone") == "Distress":
            add("altman", "critical", "Altman Z-score in distress zone", f"Z'' = {z['z']} (below 1.1) — elevated bankruptcy risk.")
    if (S.get("total_equity") or 0) < 0:
        add("negative_equity", "critical", "Negative net worth", f"Accumulated losses exceed share capital in {ly}.")

    # ── Profitability trend ──────────────────────────────────────────────
    if (S.get("net_profit") or 0) < 0:
        add("loss", "serious", "Loss-making", f"Net loss of ₹{abs(S['net_profit']):,.0f} Cr in {ly}.")
    pg = [ratios[y].get("profit_growth") for y in years[-2:]]
    if len(pg) == 2 and all(g is not None and g < 0 for g in pg):
        add("profit_decline", "warning", "Profits fell two years running", f"Net profit declined in {years[-2]} and {ly}.")
    em, pem = L.get("ebitda_margin"), P.get("ebitda_margin")
    if not is_financial and em is not None and pem is not None and pem - em > 0.04:
        add("margin_squeeze", "warning", "Margins squeezed",
            f"EBITDA margin fell from {_pct(pem)} to {_pct(em)} in {ly}.")
    rev_g = L.get("revenue_growth")
    cfo_now, cfo_prev = S.get("cfo"), statements[years[-2]].get("cfo") if len(years) > 1 else None
    if (not is_financial and rev_g and rev_g > 0.1 and cfo_now is not None and cfo_prev
            and cfo_now < cfo_prev * 0.8):
        add("growth_without_cash", "warning", "Sales up, cash flow down",
            f"Revenue grew {_pct(rev_g)} but operating cash flow fell {_pct(1 - cfo_now / cfo_prev)} in {ly}.")

    # ── Shareholder dilution ─────────────────────────────────────────────
    sc = L.get("share_change")
    if sc is not None and sc > 0.05:
        add("dilution", "warning", "Shareholders diluted", f"Share count rose {_pct(sc)} in {ly}.")

    # ── Forensic score ───────────────────────────────────────────────────
    b = scores.get("beneish", {})
    if b.get("flag"):
        # Just over the line is common in fast-growing, receivable-heavy businesses.
        add("beneish", "serious" if b["m"] > -1.0 else "warning", "Earnings-manipulation risk (Beneish M-score)",
            f"M-score {b['m']} is above the −1.78 threshold" +
            (f" (approximate: missing {', '.join(b['approximate'])})" if b.get("approximate") else "") +
            ". Statistically associated with earnings manipulation — dig deeper, it is not proof.")

    # ── From the annual report text ──────────────────────────────────────
    q = qualitative or {}
    op = (q.get("auditor_opinion") or "").lower()
    concerns = q.get("auditor_concerns") or []
    if op in ("qualified", "adverse", "disclaimer"):
        add("auditor", "critical", f"Auditor gave a {op} opinion",
            "; ".join(concerns) or "The auditor did not give a clean opinion.")
    elif concerns:
        add("auditor_concerns", "warning", "Auditor raised concerns", "; ".join(concerns)[:600])
    if q.get("going_concern_doubt"):
        add("going_concern", "critical", "Going-concern doubt", "The report mentions material uncertainty about continuing operations.")
    cl = q.get("contingent_liabilities_cr")
    eq = S.get("total_equity")
    try:
        cl = float(cl) if cl is not None else None
    except (TypeError, ValueError):
        cl = None
    if cl and eq and eq > 0 and cl > 0.25 * eq:
        add("contingent", "serious" if cl > 0.5 * eq else "warning", "Large contingent liabilities",
            f"₹{cl:,.0f} Cr of contingent liabilities = {_pct(cl / eq)} of net worth.")
    if q.get("related_party_concerns"):
        add("related_party", "warning", "Notable related-party transactions", "; ".join(q["related_party_concerns"])[:600])

    order = {"critical": 0, "serious": 1, "warning": 2}
    return sorted(flags, key=lambda f: order[f["severity"]])
