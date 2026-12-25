"""
Rebalancing suggestions.

Target weights = half current weights + half inverse-volatility weights (so
calmer stocks get a bit more room), then the per-stock and per-sector caps are
enforced by repeatedly clipping and redistributing the excess. Output is a
trade list (₹ and shares) that keeps total equity unchanged.
"""

from __future__ import annotations

import math


def _cap_and_redistribute(w: dict[str, float], caps: dict[str, float], groups: dict[str, list[str]] | None,
                          group_cap: float | None, iterations: int = 100) -> dict[str, float]:
    w = dict(w)
    for _ in range(iterations):
        changed = False
        # Per-stock cap
        excess = sum(max(0.0, w[s] - caps[s]) for s in w)
        if excess > 1e-9:
            for s in w:
                w[s] = min(w[s], caps[s])
            room = {s: caps[s] - w[s] for s in w if caps[s] - w[s] > 1e-9}
            total_room = sum(room.values())
            if total_room > 1e-9:
                for s, r in room.items():
                    w[s] += excess * r / total_room
            changed = True
        # Per-group (sector) cap
        if groups and group_cap:
            for members in groups.values():
                gw = sum(w[s] for s in members)
                if gw > group_cap + 1e-9:
                    scale = group_cap / gw
                    freed = gw - group_cap
                    for s in members:
                        w[s] *= scale
                    others = {s: caps[s] - w[s] for s in w if s not in members and caps[s] - w[s] > 1e-9}
                    tot = sum(others.values())
                    if tot > 1e-9:
                        for s, r in others.items():
                            w[s] += min(freed * r / tot, r)
                    changed = True
        if not changed:
            break
    total = sum(w.values())
    return {s: v / total for s, v in w.items()} if total > 0 else w


def suggest(holdings: list[dict], max_stock: float, max_sector: float, min_trade_pct: float = 0.01) -> dict:
    """
    holdings: [{symbol, sector, value, price, weight, volatility}]
    max_stock / max_sector: fractions (0.20 = 20%).
    """
    total = sum(h["value"] for h in holdings)
    n = len(holdings)
    notes = []
    if n == 0 or total <= 0:
        return {"trades": [], "notes": ["Nothing to rebalance."]}
    if n * max_stock < 1:
        notes.append(f"With {n} holdings the {max_stock:.0%} per-stock cap can't be met — "
                     f"the minimum possible is {1 / n:.0%}. Consider adding more stocks.")
        max_stock = 1 / n
    sectors: dict[str, list[str]] = {}
    for h in holdings:
        sectors.setdefault(h.get("sector") or "Other", []).append(h["symbol"])
    if len(sectors) * max_sector < 1:
        notes.append(f"Only {len(sectors)} sector(s): the {max_sector:.0%} sector cap can't be met without "
                     "adding stocks from other sectors.")
        max_sector = None

    cur = {h["symbol"]: h["value"] / total for h in holdings}
    vols = {h["symbol"]: h.get("volatility") for h in holdings}
    valid = {s: v for s, v in vols.items() if v and v > 0 and not math.isnan(v)}
    if valid:
        inv = {s: 1 / valid[s] if s in valid else 0 for s in cur}
        inv_total = sum(inv.values())
        # Stocks without vol data keep their current weight; the rest blend.
        no_vol_weight = sum(cur[s] for s in cur if s not in valid)
        blend = {}
        for s in cur:
            if s in valid:
                iv = inv[s] / inv_total * (1 - no_vol_weight)
                blend[s] = 0.5 * cur[s] + 0.5 * iv
            else:
                blend[s] = cur[s]
    else:
        blend = dict(cur)
    target = _cap_and_redistribute(blend, {s: max_stock for s in cur}, sectors, max_sector)

    trades = []
    for h in holdings:
        s = h["symbol"]
        delta_value = (target[s] - cur[s]) * total
        shares = int(delta_value / h["price"]) if h.get("price") else 0
        if abs(target[s] - cur[s]) < min_trade_pct or shares == 0:
            action = "Hold"
            shares, delta_value = 0, 0.0
        else:
            action = "Buy" if delta_value > 0 else "Sell"
            delta_value = shares * h["price"]  # whole shares only
        reason = []
        if cur[s] > max_stock + 1e-9:
            reason.append(f"above {max_stock:.0%} single-stock cap")
        if max_sector and sum(cur[x] for x in sectors.get(h.get("sector") or "Other", [])) > max_sector + 1e-9:
            reason.append(f"{h.get('sector') or 'Other'} sector above {max_sector:.0%}")
        if s in valid and action != "Hold":
            avg_vol = sum(valid.values()) / len(valid)
            reason.append("more volatile than your average holding" if valid[s] > avg_vol * 1.15 and action == "Sell"
                          else "calmer than your average holding" if valid[s] < avg_vol * 0.85 and action == "Buy" else "")
        trades.append({
            "symbol": s, "action": action,
            "current_weight": cur[s], "target_weight": target[s],
            "trade_value": round(delta_value, 2), "shares": shares,
            "reason": "; ".join(r for r in reason if r) or ("within limits" if action == "Hold" else "risk balancing"),
        })
    trades.sort(key=lambda t: -abs(t["trade_value"]))
    turnover = sum(abs(t["trade_value"]) for t in trades) / 2 / total
    return {"trades": trades, "turnover_pct": turnover, "max_stock_pct": max_stock,
            "max_sector_pct": max_sector, "notes": notes}
