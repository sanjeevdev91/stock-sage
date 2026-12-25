"""
Crash scenarios.

- Hypothetical: "Nifty falls X%" → each holding moves β×X (β from history,
  clamped to a sane range), plus "your largest sector falls 25%".
- Historical replay: how today's holdings actually moved during real Indian
  market crashes. A stock that wasn't listed then is estimated as β × Nifty.
"""

from __future__ import annotations

import logging
import math

import pandas as pd

from stocksage.market import mutual_funds as mf, prices as market

log = logging.getLogger(__name__)

NIFTY = "^NSEI"

HYPOTHETICAL = [-0.05, -0.10, -0.20, -0.30]

HISTORICAL = [
    ("2008 Global Financial Crisis", "2008-01-08", "2008-10-27"),
    ("2020 COVID crash", "2020-02-19", "2020-03-23"),
    ("2021-22 rate-hike sell-off", "2021-10-18", "2022-06-17"),
    ("2024-25 correction", "2024-09-27", "2025-04-07"),
]


def _beta(b, h: dict | None = None) -> float:
    """A holding's market sensitivity, kept in a sane range (a debt or gold fund may sit near 0)."""
    fund = bool(h) and h.get("kind") in ("fund", "etf")
    if b is None or (isinstance(b, float) and math.isnan(b)):
        return float(h.get("equity_share", 1.0)) if fund else 1.0
    return max(0.0 if fund else 0.3, min(2.5, float(b)))


def hypothetical(holdings: list[dict]) -> list[dict]:
    total = sum(h["value"] for h in holdings)
    out = []
    for shock in HYPOTHETICAL:
        loss = sum(h["value"] * _beta(h.get("beta"), h) * shock for h in holdings)
        out.append({"name": f"Nifty falls {abs(shock):.0%}", "market_move": shock,
                    "portfolio_move": loss / total if total else 0, "value_change": loss})
    sectors: dict[str, float] = {}
    for h in holdings:
        if h.get("kind") in ("fund", "etf"):
            continue  # a fund spreads across sectors
        sectors[h.get("sector") or "Other"] = sectors.get(h.get("sector") or "Other", 0) + h["value"]
    if sectors:
        top, val = max(sectors.items(), key=lambda kv: kv[1])
        loss = -0.25 * val
        out.append({"name": f"{top} sector falls 25%", "market_move": None,
                    "portfolio_move": loss / total if total else 0, "value_change": loss})
    return out


def _move(series: pd.Series, start: str, end: str) -> float | None:
    s = series.dropna()
    if s.empty:
        return None
    a = s.loc[:start]
    b = s.loc[:end]
    if a.empty or b.empty:
        return None
    # Require prices close to both ends (the stock existed then).
    if (pd.Timestamp(start) - a.index[-1]).days > 7 or (pd.Timestamp(end) - b.index[-1]).days > 7:
        return None
    return float(b.iloc[-1] / a.iloc[-1] - 1)


def historical(holdings: list[dict]) -> list[dict]:
    total = sum(h["value"] for h in holdings)
    tickers = [h["yahoo"] for h in holdings if h.get("kind") != "fund"] + [NIFTY]
    navs = {h["symbol"]: mf.history(mf.code_of(h["symbol"])) for h in holdings if h.get("kind") == "fund"}
    out = []
    for name, start, end in HISTORICAL:
        start_fetch = (pd.Timestamp(start) - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
        end_fetch = (pd.Timestamp(end) + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        try:
            df = market.history(tickers, period=None, start=start_fetch, end=end_fetch, ttl=24 * 3600)
        except Exception as e:
            log.warning("Stress history %s failed: %s", name, e)
            continue
        if df.empty or NIFTY not in df.columns:
            continue
        nifty = _move(df[NIFTY], start, end)
        if nifty is None:
            continue
        change, estimated = 0.0, []
        for h in holdings:
            if h.get("kind") == "fund":
                nav = navs.get(h["symbol"])
                mv = _move(nav, start, end) if nav is not None and len(nav) else None
            else:
                mv = _move(df[h["yahoo"]], start, end) if h["yahoo"] in df.columns else None
            if mv is None:
                mv = _beta(h.get("beta"), h) * nifty
                estimated.append(h.get("label") or h["symbol"])
            change += h["value"] * mv
        out.append({"name": name, "period": f"{start} → {end}", "market_move": nifty,
                    "portfolio_move": change / total if total else 0, "value_change": change,
                    "estimated": estimated})
    return out
