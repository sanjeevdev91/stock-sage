"""
Pure portfolio-risk math (no I/O) — easy to unit test.

Conventions
- `prices`: DataFrame of daily closes, one column per holding, DatetimeIndex.
- `weights`: Series of current market-value weights (sum to 1), same columns.
- Portfolio returns are *constant-weight* returns, r_p = Σ wᵢ·rᵢ — the standard
  ex-ante way to ask "how risky is the portfolio I hold today?".
- Annualisation uses 252 trading days.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def daily_returns(prices: pd.DataFrame) -> pd.DataFrame:
    """Aligned daily returns. Short gaps (holidays/missing ticks) are forward-filled
    instead of becoming fake 0-price crashes; leading NaNs (recent IPOs) stay NaN."""
    filled = prices.sort_index().ffill(limit=5)
    return filled.pct_change(fill_method=None).iloc[1:]


def portfolio_returns(returns: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Constant-weight returns; a stock with no data yet on a day contributes 0
    and the remaining weights are re-normalised for that day."""
    w = weights.reindex(returns.columns).fillna(0.0)
    avail = returns.notna()
    eff = avail.mul(w, axis=1)
    norm = eff.sum(axis=1).replace(0, np.nan)
    port = returns.fillna(0.0).mul(w, axis=1).sum(axis=1) / norm
    return port.dropna()


def annualised_return(r: pd.Series) -> float:
    if len(r) < 2:
        return float("nan")
    growth = float((1 + r).prod())
    years = len(r) / TRADING_DAYS
    return growth ** (1 / years) - 1 if growth > 0 else -1.0


def volatility(r: pd.Series) -> float:
    return float(r.std(ddof=1) * math.sqrt(TRADING_DAYS)) if len(r) > 2 else float("nan")


def sharpe(r: pd.Series, rf: float) -> float:
    vol = volatility(r)
    return (annualised_return(r) - rf) / vol if vol and vol > 0 else float("nan")


def downside_deviation(r: pd.Series, rf: float) -> float:
    mar = (1 + rf) ** (1 / TRADING_DAYS) - 1
    down = np.minimum(r - mar, 0.0)
    return float(np.sqrt((down ** 2).mean()) * math.sqrt(TRADING_DAYS)) if len(r) > 2 else float("nan")


def sortino(r: pd.Series, rf: float) -> float:
    dd = downside_deviation(r, rf)
    return (annualised_return(r) - rf) / dd if dd and dd > 0 else float("nan")


def beta_alpha(r: pd.Series, bench: pd.Series, rf: float) -> dict:
    df = pd.concat([r, bench], axis=1, join="inner").dropna()
    if len(df) < 30:
        return {"beta": float("nan"), "alpha": float("nan"), "r_squared": float("nan"), "correlation": float("nan")}
    x, y = df.iloc[:, 1].values, df.iloc[:, 0].values
    var = np.var(x, ddof=1)
    beta = float(np.cov(y, x, ddof=1)[0, 1] / var) if var > 0 else float("nan")
    corr = float(np.corrcoef(y, x)[0, 1])
    # Jensen's alpha (annualised): Rp - [Rf + β(Rm - Rf)]
    alpha = annualised_return(df.iloc[:, 0]) - (rf + beta * (annualised_return(df.iloc[:, 1]) - rf))
    return {"beta": beta, "alpha": alpha, "r_squared": corr ** 2, "correlation": corr}


def drawdown_series(r: pd.Series) -> pd.Series:
    wealth = (1 + r).cumprod()
    return wealth / wealth.cummax() - 1


def max_drawdown(r: pd.Series) -> dict:
    if len(r) < 2:
        return {"pct": float("nan")}
    dd = drawdown_series(r)
    trough = dd.idxmin()
    wealth = (1 + r).cumprod()
    peak = wealth.loc[:trough].idxmax()
    after = wealth.loc[trough:]
    recovered = after[after >= wealth.loc[peak]]
    rec_date = recovered.index[0] if len(recovered) else None
    return {
        "pct": float(dd.min()),
        "peak": peak.strftime("%Y-%m-%d"),
        "trough": trough.strftime("%Y-%m-%d"),
        "recovered_on": rec_date.strftime("%Y-%m-%d") if rec_date is not None else None,
        "days_to_trough": int((trough - peak).days),
        "current_pct": float(dd.iloc[-1]),
    }


def var_cvar(r: pd.Series, level: float) -> tuple[float, float]:
    """Historical VaR / CVaR as (negative) daily returns at `level` (e.g. 0.95)."""
    if len(r) < 20:
        return float("nan"), float("nan")
    q = float(np.quantile(r.values, 1 - level))
    tail = r[r <= q]
    return q, float(tail.mean()) if len(tail) else q


def concentration(weights: pd.Series, pieces: dict | None = None, stocks: list | None = None) -> dict:
    """
    HHI and "effective number of holdings". `pieces` lets one holding count as
    several equal ones (a diversified mutual fund holds dozens of stocks); the
    top weights are those of single stocks when `stocks` is given.
    """
    w = weights[weights > 0]
    k = pd.Series({s: float((pieces or {}).get(s, 1) or 1) for s in w.index}, dtype=float)
    hhi = float((w ** 2 / k).sum()) if len(w) else 0.0
    single = w[[s for s in w.index if s in set(stocks)]] if stocks is not None else w
    return {
        "hhi": round(hhi * 10000),                   # 0-10,000 (antitrust convention)
        "effective_n": round(1 / hhi, 1) if hhi > 0 else 0,
        "top_weight": float(single.max()) if len(single) else 0,
        "top3_weight": float(single.sort_values(ascending=False).head(3).sum()),
        "count": int(len(w)),
    }


def diversification_ratio(returns: pd.DataFrame, weights: pd.Series) -> float:
    """Σ wᵢσᵢ / σₚ — 1 means no diversification benefit; higher is better."""
    cols = [c for c in returns.columns if returns[c].notna().sum() > 30]
    if len(cols) < 2:
        return 1.0
    w = weights.reindex(cols).fillna(0)
    w = w / w.sum()
    cov = returns[cols].cov()
    port_vol = math.sqrt(float(w.values @ cov.values @ w.values))
    weighted_vol = float((returns[cols].std() * w).sum())
    return weighted_vol / port_vol if port_vol > 0 else 1.0


def risk_contributions(returns: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Share of portfolio variance each holding is responsible for (sums to 1)."""
    cols = [c for c in returns.columns if returns[c].notna().sum() > 30]
    if not cols:
        return pd.Series(dtype=float)
    w = weights.reindex(cols).fillna(0)
    w = w / w.sum()
    cov = returns[cols].cov().values
    port_var = float(w.values @ cov @ w.values)
    if port_var <= 0:
        return pd.Series(0.0, index=cols)
    return pd.Series(w.values * (cov @ w.values) / port_var, index=cols)


def correlation(returns: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in returns.columns if returns[c].notna().sum() > 30]
    return returns[cols].corr() if len(cols) >= 2 else pd.DataFrame()


def histogram(r: pd.Series, bins: int = 30) -> list[dict]:
    if len(r) < 10:
        return []
    counts, edges = np.histogram(r.values * 100, bins=bins)
    return [{"from": round(float(edges[i]), 2), "to": round(float(edges[i + 1]), 2), "count": int(c)}
            for i, c in enumerate(counts)]


def stock_stats(prices: pd.Series, bench_r: pd.Series, rf: float) -> dict:
    """Per-holding statistics over the lookback."""
    s = prices.dropna()
    if len(s) < 30:
        return {}
    r = s.pct_change(fill_method=None).dropna()
    ba = beta_alpha(r, bench_r, rf)
    return {
        "period_return": float(s.iloc[-1] / s.iloc[0] - 1),
        "volatility": volatility(r),
        "beta": ba["beta"],
        "max_drawdown": max_drawdown(r)["pct"],
    }


def clean(x):
    """Make numbers JSON-safe (NaN/inf → None) and round floats."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.floating, float)):
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else round(x, 6)
    if isinstance(x, np.integer):
        return int(x)
    return x
