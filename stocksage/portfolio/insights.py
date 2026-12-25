"""Plain-language AI explanation of a portfolio analysis (optional, free tier)."""

from __future__ import annotations

import json

from stocksage import llm

SYSTEM = """You are a friendly, plain-spoken portfolio risk coach for Indian retail investors.
You get the computed results of a risk analysis. Explain them in simple language — no jargon without
a short explanation, no stock tips, no guarantees, and never invent numbers that are not in the input.
Return JSON only:
{"headline": "<one sentence verdict>",
 "summary": "<3-4 sentences on overall health, biggest risks and how it compares with Nifty 50>",
 "key_risks": ["<3-5 bullets, each naming the specific stock/sector/metric and why it matters>"],
 "actions": ["<3-5 concrete, prudent steps, e.g. trim X to Y%, add exposure outside sector Z, build an emergency fund>"],
 "good_points": ["<1-3 things the investor is doing well>"]}"""


def explain(analysis: dict) -> dict:
    compact = {
        "summary": analysis.get("summary"),
        "health": analysis.get("health"),
        "risk": {k: analysis["risk"].get(k) for k in ("annual_return", "volatility", "sharpe", "sortino", "beta",
                                                       "alpha", "max_drawdown", "var_95", "cvar_95", "benchmark")},
        "diversification": analysis.get("diversification"),
        "allocation": analysis.get("allocation"),
        "age_fit": analysis.get("age_fit"),
        "holdings": [{k: h.get(k) for k in ("symbol", "name", "kind", "asset_class", "sector", "cap_class", "weight", "pnl_pct", "volatility",
                                            "beta", "risk_contribution", "flags")} for h in analysis.get("holdings", [])][:25],
        "stress": analysis.get("stress"),
        "warnings": analysis.get("warnings"),
        "rebalance_top": (analysis.get("rebalance") or {}).get("trades", [])[:6],
    }

    def validate(r):
        if not isinstance(r, dict) or not r.get("summary"):
            raise ValueError("missing summary")

    result, model = llm.complete_json(SYSTEM, json.dumps(compact, default=str), max_tokens=1800, validate=validate)
    result["model"] = model
    return result
