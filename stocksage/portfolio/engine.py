"""
Function 2 — Portfolio Risk Intelligence Engine.

analyse(request) → one JSON-ready dict with: summary, per-holding table,
risk metrics (vs Nifty 50), diversification, allocation (sector / size /
asset class), age fit, correlation, stress tests, rebalancing trades,
warnings and an overall health score.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

import pandas as pd

from stocksage import db, settings
from stocksage.market import mutual_funds as mf, prices as market
from stocksage.market.symbols import ETF_SERIES, lookup as symbol_lookup, yahoo_symbol
from stocksage.portfolio import analytics as A, rebalance, stress
from stocksage.portfolio.models import AnalyseRequest
from stocksage.timeutil import iso, now_ist
from stocksage.watchlist import stocks

log = logging.getLogger(__name__)

NIFTY = "^NSEI"
LOOKBACK_DAYS = {"6mo": 183, "1y": 365, "2y": 730, "3y": 1095, "5y": 1826}
# Approximate AMFI size cut-offs (₹ crore). AMFI ranks by market cap twice a
# year: top 100 = large, 101-250 = mid. These thresholds mirror recent lists.
LARGE_CAP_CR = 100_000
MID_CAP_CR = 33_000
# A fund holds dozens of stocks or bonds: for diversification it counts as this
# many equal holdings (a sector or theme fund as fewer, a gold fund as two).
FUND_PIECES = {"thematic": 4, "Gold": 2, "default": 10}
FUND_KINDS = ("fund", "etf")  # diversified holdings: no single-stock caps, no stock rebalancing


def _fund_meta(sym: str) -> dict | None:
    f = mf.get(sym)
    if not f:
        return None
    return _diversified_meta(f, kind="fund", label=None, yahoo=sym)


def _etf_meta(sym: str, name: str) -> dict:
    """An exchange-traded fund: priced like a stock (Yahoo), weighed like a fund (gold, debt, index…)."""
    f = {"name": name, "category": "ETF", "scheme": name, "amc": None, "code": None}
    f.update(mf.classify(f))
    kind_label = {"Gold": "Gold / silver ETF", "Debt": "Debt ETF"}.get(f["asset_class"]) or (
        "International ETF" if f["cap_class"] == "International" else "Equity ETF")
    f["label"] = kind_label
    return _diversified_meta(f, kind="etf", label=sym, yahoo=yahoo_symbol(sym))


def _diversified_meta(f: dict, kind: str, label: str | None, yahoo: str) -> dict:
    label_text = f["label"].lower()
    thematic = "sector" in label_text or "thematic" in label_text or (
        kind == "etf" and f["asset_class"] == "Equity" and bool(re.search(
            r"\b(bank|it|pharma|auto|psu|infra|energy|fmcg|metal|realty|defence|healthcare|consumption)\b",
            f["name"].lower())))
    asset = f["asset_class"]
    sector = {"Debt": "Debt funds", "Gold": "Gold & silver funds", "Hybrid": "Hybrid funds"}.get(asset) or (
        "Sector / theme funds" if thematic else "International funds" if f["cap_class"] == "International"
        else "Diversified equity funds")
    short = label or re.sub(r"\s+", " ", re.sub(r"(?i)\b(fund|scheme)\b", "", f["scheme"])).strip(" -")[:28]
    return {"kind": kind, "name": f["name"], "label": short, "yahoo": yahoo, "sector": sector,
            "fund_sector": True, "cap_class": f["cap_class"], "asset_class": asset,
            "equity_share": f["equity_share"], "category": f["label"], "amc": f["amc"], "code": f["code"],
            "pieces": FUND_PIECES["thematic"] if thematic else FUND_PIECES.get(asset, FUND_PIECES["default"])}


def _cap_class(mcap_cr: float | None) -> str:
    if not mcap_cr:
        return "Unknown"
    return "Large cap" if mcap_cr >= LARGE_CAP_CR else "Mid cap" if mcap_cr >= MID_CAP_CR else "Small cap"


def _age_profile(age: int) -> tuple[str, str]:
    if age < 30:
        return "Aggressive", "Up to 30% small cap, 30% mid cap, 40%+ large cap"
    if age < 45:
        return "Moderately aggressive", "Up to 20% small cap, 30% mid cap, 50%+ large cap"
    if age < 60:
        return "Moderate", "Up to 10% small cap, 25% mid cap, 65%+ large cap"
    return "Conservative", "Mostly large caps and dividend payers; under 15% mid/small cap"


def save_portfolio(req: AnalyseRequest) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM holdings")
        conn.executemany("INSERT INTO holdings (symbol, qty, avg_cost, updated_at) VALUES (?, ?, ?, ?)",
                         [(h.symbol, h.qty, h.avg_cost, iso()) for h in req.holdings])
    settings.update({"portfolio.age": req.age, "portfolio.other_assets": req.other_assets.model_dump()})


def saved_portfolio() -> dict:
    rows = db.query("SELECT symbol, qty, avg_cost, updated_at FROM holdings ORDER BY symbol")
    for r in rows:
        if mf.is_fund(r["symbol"]):
            f = mf.get(r["symbol"]) or {}
            r.update({"kind": "fund", "name": f.get("name"), "category": f.get("label")})
    return {
        "holdings": rows,
        "age": int(settings.get("portfolio.age")),
        "other_assets": settings.get("portfolio.other_assets"),
    }


def analyse(req: AnalyseRequest) -> dict:
    # Merge duplicate rows of the same stock (weighted average cost).
    merged: dict[str, dict] = {}
    for h in req.holdings:
        m = merged.setdefault(h.symbol, {"qty": 0.0, "cost": 0.0})
        m["qty"] += h.qty
        m["cost"] += h.qty * h.avg_cost

    rf = settings.get("portfolio.risk_free_pct") / 100
    notes, unknown = [], []
    meta = {}
    for sym in merged:
        if mf.is_fund(sym):
            fm = _fund_meta(sym)
            if fm:
                meta[sym] = fm
            else:
                unknown.append(sym)
            continue
        try:
            st = stocks.ensure(sym)
        except ValueError:
            unknown.append(sym)
            continue
        master = symbol_lookup(sym) or {}
        if master.get("series") == ETF_SERIES:
            meta[sym] = _etf_meta(sym, st["name"])
            continue
        info = market.company_info(sym)
        mcap = (info["market_cap"] / 1e7) if info.get("market_cap") else st.get("market_cap_cr")
        meta[sym] = {
            "kind": "stock", "name": st["name"], "label": sym, "yahoo": yahoo_symbol(sym),
            "sector": info.get("sector") or st.get("sector") or "Other", "fund_sector": False,
            "mcap_cr": mcap, "cap_class": _cap_class(mcap), "asset_class": "Equity", "equity_share": 1.0, "pieces": 1,
        }
    if unknown:
        notes.append(f"Not found and skipped: {', '.join(unknown)}")
    if not meta:
        raise ValueError("None of the holdings were recognised as NSE / BSE stocks or mutual funds.")

    stock_syms = [s for s, m in meta.items() if m["kind"] in ("stock", "etf")]  # traded: Yahoo prices
    fund_syms = [s for s, m in meta.items() if m["kind"] == "fund"]  # NAV from AMFI / mfapi.in
    quotes = market.fetch_quotes(stock_syms)
    start = (now_ist().date() - timedelta(days=LOOKBACK_DAYS[req.lookback])).isoformat()
    hist = market.history([meta[s]["yahoo"] for s in stock_syms] + [NIFTY], period=None, start=start)
    if hist.empty or NIFTY not in hist.columns:
        raise RuntimeError("Could not download price history from Yahoo Finance — try again shortly.")
    hist = hist.copy()  # (the cached frame is shared)
    navs = {}
    for sym in fund_syms:  # daily NAVs (mfapi.in), lined up with the market's trading days
        code = meta[sym]["code"]
        series = mf.history(code)
        navs[sym] = mf.latest_nav(code)
        hist[sym] = series.reindex(hist.index, method="ffill") if len(series) else float("nan")
        if not len(series):
            notes.append(f"No NAV history for {meta[sym]['label']}; its risk is not measured.")

    # ── Per-holding values ────────────────────────────────────────────────
    rows = []
    for sym, m in meta.items():
        qty, cost = merged[sym]["qty"], merged[sym]["cost"]
        q = market.for_display(quotes.get(sym)) or {}  # no "today" move on holidays / before the open
        series = hist[m["yahoo"]].dropna() if m["yahoo"] in hist.columns else pd.Series(dtype=float)
        nav, nav_date = navs.get(sym, (None, None))
        price = (nav if m["kind"] == "fund" else q.get("price")) or (float(series.iloc[-1]) if len(series) else None)
        if price is None:
            notes.append(f"No price available for {m['label']}; valued at cost.")
            price = cost / qty
        rows.append({
            "symbol": sym, "kind": m["kind"], "label": m["label"], "name": m["name"], "yahoo": m["yahoo"],
            "sector": m["sector"], "fund_sector": m["fund_sector"],
            "cap_class": m["cap_class"], "market_cap_cr": m.get("mcap_cr"), "asset_class": m["asset_class"],
            "equity_share": m["equity_share"], "category": m.get("category"), "pieces": m["pieces"],
            "qty": qty, "avg_cost": cost / qty, "price": price, "value": price * qty, "invested": cost,
            "pnl": price * qty - cost, "pnl_pct": (price * qty - cost) / cost if cost else None,
            "day_change_pct": q.get("change_pct") if m["kind"] != "fund" else None,
            "nav_date": nav_date,
        })
    equity = sum(r["value"] for r in rows)  # everything held here: stocks and funds
    invested = sum(r["invested"] for r in rows)
    for r in rows:
        r["weight"] = r["value"] / equity if equity else 0
    stock_rows = [r for r in rows if r["kind"] == "stock"]
    fund_rows = [r for r in rows if r["kind"] in FUND_KINDS]

    # ── Return series ─────────────────────────────────────────────────────
    cols = {r["yahoo"]: r["symbol"] for r in rows if r["yahoo"] in hist.columns}
    px = hist[list(cols)].rename(columns=cols)
    rets = A.daily_returns(px)
    bench_r = A.daily_returns(hist[[NIFTY]])[NIFTY].dropna()
    weights = pd.Series({r["symbol"]: r["weight"] for r in rows})
    port_r = A.portfolio_returns(rets, weights)
    if len(port_r) < 30:
        raise RuntimeError("Not enough price history to measure risk (need ~30 trading days).")
    short = [s for s in rets.columns if rets[s].notna().sum() < 0.5 * len(port_r)]
    if short:
        notes.append(f"Short price history (recent listing?): {', '.join(short)} — its risk is under-measured.")

    rc = A.risk_contributions(rets, weights)
    for r in rows:
        st = A.stock_stats(px[r["symbol"]], bench_r, rf) if r["symbol"] in px.columns else {}
        r.update({"period_return": st.get("period_return"), "volatility": st.get("volatility"),
                  "beta": st.get("beta"), "max_drawdown": st.get("max_drawdown"),
                  "risk_contribution": float(rc.get(r["symbol"], float("nan")))})

    # ── Portfolio risk ────────────────────────────────────────────────────
    ba = A.beta_alpha(port_r, bench_r, rf)
    var95, cvar95 = A.var_cvar(port_r, 0.95)
    var99, cvar99 = A.var_cvar(port_r, 0.99)
    bench_aligned = bench_r.loc[port_r.index.min():]
    risk = {
        "annual_return": A.annualised_return(port_r), "volatility": A.volatility(port_r),
        "sharpe": A.sharpe(port_r, rf), "sortino": A.sortino(port_r, rf),
        "downside_deviation": A.downside_deviation(port_r, rf),
        **ba, "risk_free_rate": rf,
        "max_drawdown": A.max_drawdown(port_r),
        "var_95": var95, "cvar_95": cvar95, "var_99": var99, "cvar_99": cvar99,
        "var_95_value": var95 * equity, "cvar_95_value": cvar95 * equity,
        "var_99_value": var99 * equity, "cvar_99_value": cvar99 * equity,
        "best_day": float(port_r.max()), "worst_day": float(port_r.min()),
        "positive_days": float((port_r > 0).mean()), "trading_days": int(len(port_r)),
        "benchmark": {"name": "Nifty 50", "annual_return": A.annualised_return(bench_aligned),
                      "volatility": A.volatility(bench_aligned), "sharpe": A.sharpe(bench_aligned, rf),
                      "max_drawdown": A.max_drawdown(bench_aligned).get("pct")},
    }

    conc = A.concentration(weights, {r["symbol"]: r["pieces"] for r in rows},
                           stocks=[r["symbol"] for r in stock_rows])
    corr = A.correlation(rets)
    avg_corr = None
    high_pairs = []
    if not corr.empty:
        vals = corr.values
        n = len(corr)
        pairs = [(corr.index[i], corr.columns[j], vals[i, j]) for i in range(n) for j in range(i + 1, n)]
        avg_corr = float(sum(p[2] for p in pairs) / len(pairs)) if pairs else None
        high_pairs = [{"a": a, "b": b, "corr": float(c)} for a, b, c in sorted(pairs, key=lambda p: -p[2]) if c >= 0.6][:6]
    diversification = {**conc, "avg_correlation": avg_corr,
                       "diversification_ratio": A.diversification_ratio(rets, weights)}

    # ── Allocation ────────────────────────────────────────────────────────
    def group(key):
        out: dict[str, float] = {}
        for r in rows:
            out[r[key]] = out.get(r[key], 0) + r["weight"]
        return [{"name": k, "weight": v} for k, v in sorted(out.items(), key=lambda kv: -kv[1])]

    def stock_sector_weights() -> dict[str, float]:
        out: dict[str, float] = {}
        for r in stock_rows:
            out[r["sector"]] = out.get(r["sector"], 0) + r["weight"]
        return out

    other = req.other_assets.model_dump()
    wealth = equity + sum(other.values())
    # Asset classes: a hybrid fund counts partly as equity, debt / gold funds as debt / gold.
    by_class = {"Equity": 0.0, "Debt": other["debt"], "Gold": other["gold"], "Cash": other["cash"]}
    for r in rows:
        share = r["equity_share"]
        by_class["Equity"] += r["value"] * share
        rest = "Gold" if r["asset_class"] == "Gold" else "Debt"
        by_class[rest] += r["value"] * (1 - share)
    equity_exposure = by_class["Equity"]
    asset_classes = [{"name": k, "value": v} for k, v in by_class.items() if v > 0 or k == "Equity"]
    for a in asset_classes:
        a["weight"] = a["value"] / wealth if wealth else 0

    profile, cap_mix = _age_profile(req.age)
    target_equity = max(20, min(90, 100 - req.age)) / 100
    actual_equity = equity_exposure / wealth if wealth else 1
    age_fit = {
        "age": req.age, "profile": profile, "suggested_cap_mix": cap_mix,
        "target_equity": target_equity, "actual_equity": actual_equity,
        "gap_value": (actual_equity - target_equity) * wealth,
        "has_other_assets": sum(other.values()) > 0 or any(r["equity_share"] < 1 for r in fund_rows),
    }
    caps = {c["name"]: c["weight"] for c in group("cap_class")}
    if actual_equity > target_equity + 0.1:
        age_fit["advice"] = (f"About {actual_equity:.0%} of your wealth is in equity (stocks and equity funds) vs a guideline of "
                             f"{target_equity:.0%} for age {req.age}. Consider moving roughly "
                             f"₹{age_fit['gap_value']:,.0f} into debt / gold over time.")
    elif actual_equity < target_equity - 0.15:
        age_fit["advice"] = (f"Only {actual_equity:.0%} of your wealth is in equity vs a guideline of "
                             f"{target_equity:.0%}; at {req.age} you can usually afford more growth assets.")
    else:
        age_fit["advice"] = f"Your equity share ({actual_equity:.0%}) is in line with the guideline for age {req.age}."
    if not age_fit["has_other_assets"]:
        age_fit["advice"] += " (Add your debt / gold / cash amounts for an accurate picture.)"

    # ── Stress tests & rebalancing ────────────────────────────────────────
    stress_res = {"hypothetical": stress.hypothetical(rows), "historical": stress.historical(rows)}
    if stock_rows:  # funds are already diversified: rebalancing covers the direct stocks
        # The caps are shares of the whole portfolio; within the stocks alone they are proportionally looser.
        stock_share = sum(r["weight"] for r in stock_rows) or 1
        reb = rebalance.suggest(stock_rows, min(1.0, settings.get("portfolio.max_stock_pct") / 100 / stock_share),
                                min(1.0, settings.get("portfolio.max_sector_pct") / 100 / stock_share))
        if fund_rows:  # report the caps and turnover against the whole portfolio, as Settings defines them
            reb["max_stock_pct"] = settings.get("portfolio.max_stock_pct") / 100
            if reb.get("max_sector_pct"):
                reb["max_sector_pct"] = settings.get("portfolio.max_sector_pct") / 100
            reb["turnover_pct"] = (reb.get("turnover_pct") or 0) * stock_share
            reb["notes"] = reb.get("notes", []) + [f"Covers your direct stocks only ({stock_share:.0%} of the portfolio); "
                                                   "weights here are shares of your stocks, and your mutual funds "
                                                   "are left as they are."]
    else:
        reb = {"trades": [], "notes": ["You hold only mutual funds, so there are no stock trades to suggest."]}

    # ── Flags, warnings, health score ─────────────────────────────────────
    max_stock = settings.get("portfolio.max_stock_pct") / 100
    max_sector = settings.get("portfolio.max_sector_pct") / 100
    bench_ret = risk["benchmark"]["annual_return"]
    for r in rows:
        flags = []
        fund = r["kind"] in FUND_KINDS
        if r["weight"] > max_stock and not fund:
            flags.append(f"Overweight ({r['weight']:.0%} of portfolio)")
        rcv = r["risk_contribution"]
        if rcv == rcv and rcv > 0.15 and rcv > 1.5 * r["weight"]:
            flags.append(f"Drives {rcv:.0%} of portfolio risk")
        if r.get("max_drawdown") is not None and r["max_drawdown"] == r["max_drawdown"] and r["max_drawdown"] < -0.35:
            flags.append(f"Fell {abs(r['max_drawdown']):.0%} from its peak")
        if r.get("volatility") and r["volatility"] > 0.45:
            flags.append("Very volatile")
        if r.get("beta") and r["beta"] == r["beta"] and r["beta"] > 1.4:
            flags.append(f"High beta ({r['beta']:.2f})")
        if r["pnl_pct"] is not None and r["pnl_pct"] < -0.25:
            flags.append(f"Down {abs(r['pnl_pct']):.0%} from your cost")
        if (r.get("period_return") is not None and bench_ret == bench_ret and r["equity_share"] >= 1
                and r["period_return"] < bench_ret - 0.20):
            flags.append("Lagging Nifty by 20+ points")
        r["flags"] = flags

    warnings = []
    def warn(sev, title, detail):
        warnings.append({"severity": sev, "title": title, "detail": detail})
    secs = stock_sector_weights()  # sector limits apply to direct stocks (a fund spreads across sectors)
    top_name, top_w = max(secs.items(), key=lambda kv: kv[1]) if secs else ("", 0.0)
    top_sector = {"name": top_name, "weight": top_w}
    if top_w > max_sector:
        warn("serious", f"{top_name} stocks are {top_w:.0%} of your portfolio",
             f"Above your {max_sector:.0%} sector limit — one bad sector event would hit you hard.")
    if stock_rows and conc["top_weight"] > max_stock:
        top = max(stock_rows, key=lambda r: r["weight"])
        warn("serious", f"{top['symbol']} is {top['weight']:.0%} of your portfolio",
             f"Above your {max_stock:.0%} single-stock limit.")
    if conc["effective_n"] < 5:
        warn("warning", f"Effectively only {conc['effective_n']} holdings",
             "Your weights behave like a portfolio of very few names; aim for 8-15 effective holdings "
             "(a diversified mutual fund counts as about 10).")
    if avg_corr is not None and avg_corr > 0.5:
        warn("warning", "Holdings move together", f"Average correlation is {avg_corr:.2f}; they tend to fall together.")
    if caps.get("Small cap", 0) > (0.3 if req.age < 45 else 0.1):
        warn("warning", f"{caps['Small cap']:.0%} in small caps", f"High for the '{profile}' profile at age {req.age}.")
    if risk["beta"] == risk["beta"] and risk["beta"] > 1.2:
        warn("warning", f"Beta {risk['beta']:.2f}", "Your portfolio amplifies market moves.")
    if risk["max_drawdown"]["pct"] < -0.25:
        warn("serious", f"Max drawdown {risk['max_drawdown']['pct']:.0%}", "A deep peak-to-trough fall in the period.")
    if risk["sharpe"] == risk["sharpe"] and risk["sharpe"] < 0:
        warn("warning", "Negative Sharpe ratio", "Returns were below the risk-free rate for the risk taken.")
    if actual_equity > target_equity + 0.1 and age_fit["has_other_assets"]:
        warn("warning", "Equity-heavy for your age", age_fit["advice"])
    weak = [r["symbol"] for r in rows if len(r["flags"]) >= 2]
    if weak:
        warn("warning", "Positions to review", ", ".join(weak) + " show several risk flags.")

    health = _health(conc, avg_corr, risk, top_sector["weight"], actual_equity, target_equity, age_fit["has_other_assets"])

    # ── Series for charts ─────────────────────────────────────────────────
    wealth_p = (1 + port_r).cumprod() * 100
    wealth_b = (1 + bench_r.reindex(port_r.index).fillna(0)).cumprod() * 100
    step = max(1, len(port_r) // 160)
    perf = [{"date": d.strftime("%Y-%m-%d"), "portfolio": float(wealth_p.iloc[i]), "nifty": float(wealth_b.iloc[i])}
            for i, d in enumerate(port_r.index) if i % step == 0 or i == len(port_r) - 1]
    dd = A.drawdown_series(port_r)
    dd_series = [{"date": d.strftime("%Y-%m-%d"), "value": float(dd.iloc[i])}
                 for i, d in enumerate(dd.index) if i % step == 0 or i == len(dd) - 1]
    show = [r["symbol"] for r in sorted(rows, key=lambda r: -r["weight"])][:15]
    labels = {r["symbol"]: r["label"] for r in rows}
    for p in high_pairs:
        p["a"], p["b"] = labels.get(p["a"], p["a"]), labels.get(p["b"], p["b"])
    corr_out = {"symbols": [s for s in show if s in corr.columns],
                "labels": [labels.get(s, s) for s in show if s in corr.columns],
                "matrix": corr.loc[[s for s in show if s in corr.columns], [s for s in show if s in corr.columns]].values.tolist()
                if not corr.empty else [], "high_pairs": high_pairs}

    result = {
        "as_of": iso(), "lookback": req.lookback,
        "summary": {
            "invested": invested, "current": equity, "pnl": equity - invested,
            "pnl_pct": (equity - invested) / invested if invested else None,
            "day_change_value": sum(r["value"] * (r["day_change_pct"] or 0) / (100 + (r["day_change_pct"] or 0))
                                    for r in rows),
            "holdings": len(rows), "stocks": len(stock_rows), "funds": len(fund_rows),
            "equity_exposure": equity_exposure, "other_assets": sum(other.values()), "total_wealth": wealth, "age": req.age,
        },
        "holdings": sorted(rows, key=lambda r: -r["weight"]),
        "risk": risk, "diversification": diversification,
        "allocation": {"sectors": group("sector"), "market_cap": group("cap_class"), "asset_classes": asset_classes},
        "age_fit": age_fit, "correlation": corr_out, "stress": stress_res, "rebalance": reb,
        "warnings": warnings, "health": health, "notes": notes,
        "series": {"performance": perf, "drawdown": dd_series, "returns_histogram": A.histogram(port_r)},
    }
    if req.save:
        save_portfolio(req)
    return A.clean(result)


def _health(conc, avg_corr, risk, top_sector_w, actual_eq, target_eq, has_other) -> dict:
    """0-100 score from five components, each 0-20."""
    def lin(x, bad, good):
        if x is None or x != x:
            return 10.0
        t = (x - bad) / (good - bad)
        return 20.0 * max(0.0, min(1.0, t))
    comps = {
        "Diversification": lin(conc["effective_n"], 3, 12),
        "Concentration": lin(-top_sector_w, -0.6, -0.25) * 0.5 + lin(-conc["top_weight"], -0.35, -0.10) * 0.5,
        "Correlation": lin(-(avg_corr if avg_corr is not None else 0.4), -0.7, -0.25),
        "Downside risk": lin(risk["max_drawdown"]["pct"], -0.40, -0.10) * 0.5 + lin(risk["cvar_95"], -0.045, -0.015) * 0.5,
        "Risk-adjusted return": lin(risk["sortino"], -0.5, 1.5),
    }
    if has_other:
        comps["Diversification"] = comps["Diversification"] * 0.75 + lin(-abs(actual_eq - target_eq), -0.4, 0) * 0.25
    score = round(sum(comps.values()))
    grade = "A" if score >= 80 else "B" if score >= 65 else "C" if score >= 50 else "D" if score >= 35 else "E"
    label = {"A": "Excellent", "B": "Good", "C": "Fair", "D": "Weak", "E": "Poor"}[grade]
    return {"score": score, "grade": grade, "label": label,
            "components": [{"name": k, "score": round(v, 1), "max": 20} for k, v in comps.items()]}
