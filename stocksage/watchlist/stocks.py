"""
Stock metadata: names, aliases for news matching, and the per-stock "profile"
(business model + what moves the stock) that makes the event classifier
stock-aware. Profiles come from hand-written seeds, or are written once by the
AI when a new stock is added, then cached in the `stocks` table.
"""

from __future__ import annotations

import json
import logging
import re

from stocksage import db, llm
from stocksage.config import SEED_DIR
from stocksage.market import prices, symbols
from stocksage.timeutil import iso

log = logging.getLogger(__name__)

_SEEDS: dict | None = None
_SUFFIX = re.compile(r"\s*(\(the\)|limited|ltd\.?|corporation ltd|\(india\))\s*$", re.I)
_COMMON_WORDS = {"IDEA", "GOLD", "STAR", "HOME", "SAFE", "CARE", "BEST", "GOOD", "TRUST", "ZEN", "ACE", "SUN",
                 "IRON", "CASH", "FIVE", "ONE", "ALL", "NEW", "ART", "LUX", "PAGE", "RAIN", "OIL", "MAP"}


def seeds() -> dict:
    global _SEEDS
    if _SEEDS is None:
        _SEEDS = json.loads((SEED_DIR / "profiles.json").read_text(encoding="utf-8"))
    return _SEEDS


def short_name(name: str) -> str:
    prev = None
    while prev != name:
        prev, name = name, _SUFFIX.sub("", name).strip()
    return name


def default_aliases(symbol: str, name: str) -> list[str]:
    out = [short_name(name)]
    if symbol.isalpha() and len(symbol) >= 3 and symbol not in _COMMON_WORDS and symbol != short_name(name).upper():
        out.append(symbol)
    return out


def alias_patterns(aliases: list[str]) -> list[re.Pattern]:
    """Short all-caps aliases (ITC, HAL) match case-sensitively; others don't."""
    pats = []
    for a in aliases:
        a = a.strip()
        if not a:
            continue
        flags = 0 if (a.isupper() and len(a) <= 5) else re.I
        # "NSE" / "BSE" as a name, not the exchange prefix of another company's ticker ("NSE:SWARAJ").
        tail = r"(?![\w&])(?!\s*:\s*[A-Z0-9])" if a.upper() in ("NSE", "BSE") else r"(?![\w&])"
        pats.append(re.compile(r"(?<![\w&])" + re.escape(a) + tail, flags))
    return pats


def mentions(text: str, aliases: list[str]) -> bool:
    return any(p.search(text or "") for p in alias_patterns(aliases))


def get(symbol: str) -> dict | None:
    row = db.one("SELECT * FROM stocks WHERE symbol = ?", (symbol,))
    if row:
        row["aliases"] = db.loads(row["aliases"], [])
        row["profile"] = db.loads(row["profile"])
    return row


def ensure(symbol: str) -> dict:
    """Create the stocks row if missing (fast path, no AI). Raises ValueError for unknown symbols."""
    symbol = symbols.nse_symbol(symbol)
    existing = get(symbol)
    if existing:
        return existing
    master = symbols.lookup(symbol)
    found = None
    if not master and db.scalar("SELECT COUNT(*) FROM symbols_master"):
        # Not in NSE's list (yet): a stock listed since the last daily refresh is still on Yahoo.
        found = symbols.yahoo_lookup(symbol)
        if not found:
            raise ValueError(f"'{symbol}' is not a listed NSE stock or ETF")
    seed = seeds().get(symbol)
    name = (master or {}).get("name") or (found or {}).get("name") or (seed or {}).get("name")
    if not name:  # symbol master unavailable: ask Yahoo
        name = prices.company_info(symbol).get("name")
    if not name:
        raise ValueError(f"Could not find '{symbol}' on NSE")
    aliases = seed["aliases"] if seed else default_aliases(symbol, name)
    row = {
        "symbol": symbol,
        "yahoo": (found or {}).get("yahoo") or symbols.yahoo_symbol(symbol),
        "name": name,
        "isin": (master or {}).get("isin"),
        "sector": (seed or {}).get("sector"),
        "industry": None,
        "aliases": db.dumps(aliases),
        "news_query": seed["news_query"] if seed else f'"{short_name(name)}"',
        "profile": db.dumps(seed["profile"]) if seed else None,
        "profile_source": "seed" if seed else "basic",
        "updated_at": iso(),
    }
    db.upsert("stocks", row, "symbol")
    symbols.invalidate()  # pick up a non-standard Yahoo ticker (e.g. an SME stock found on Yahoo)
    return get(symbol)


def enrich(symbol: str, with_profile: bool = True) -> dict | None:
    """Fill sector / size from Yahoo and (for non-seeded stocks) an AI profile."""
    stock = get(symbol)
    if not stock:
        return None
    info = prices.company_info(symbol)
    updates = {
        "sector": stock.get("sector") or info.get("sector"),
        "industry": info.get("industry"),
        "market_cap_cr": round(info["market_cap"] / 1e7) if info.get("market_cap") else None,
        "revenue_cr": round(info["revenue"] / 1e7) if info.get("revenue") else None,
        "updated_at": iso(),
    }
    if with_profile and stock.get("profile_source") != "seed" and llm.client.any_configured():
        try:
            profile = generate_profile(stock, info)
            updates["profile"] = db.dumps({k: profile[k] for k in
                                           ("business", "bullish_triggers", "bearish_triggers", "key_metric", "ignore")})
            updates["profile_source"] = "ai"
            extra = [a for a in profile.get("aliases", []) if isinstance(a, str) and 2 <= len(a) <= 60]
            if extra:
                updates["aliases"] = db.dumps(list(dict.fromkeys(stock["aliases"] + extra))[:6])
        except Exception as e:
            log.warning("AI profile for %s failed: %s", symbol, e)
    sets = ", ".join(f"{k} = ?" for k in updates)
    db.execute(f"UPDATE stocks SET {sets} WHERE symbol = ?", (*updates.values(), symbol))
    return get(symbol)


PROFILE_SYSTEM = """You are an Indian equity research analyst. Write a compact profile of a listed
company that will be used to judge how news affects its share price. Be specific to this company
(products, customers, regulators, segments, numbers you are confident about). Output JSON only:
{
 "business": "2 sentences: what the company does and where profits come from",
 "bullish_triggers": ["5-7 concrete event types that typically move this stock UP"],
 "bearish_triggers": ["5-7 concrete event types that typically move this stock DOWN"],
 "key_metric": "1-2 sentences: the metrics/events the market watches most for this stock",
 "ignore": "1 sentence: news that looks related but should be treated as noise",
 "aliases": ["2-4 names the press uses for this company, e.g. brand or short names; no generic words"]
}"""


def generate_profile(stock: dict, info: dict) -> dict:
    user = json.dumps({
        "symbol": stock["symbol"], "name": stock["name"],
        "sector": info.get("sector"), "industry": info.get("industry"),
        "market_cap_crore": round(info["market_cap"] / 1e7) if info.get("market_cap") else None,
        "description": (info.get("summary") or "")[:1500],
    }, ensure_ascii=False)

    def validate(r):
        if not isinstance(r, dict) or not r.get("business") or not isinstance(r.get("bullish_triggers"), list):
            raise ValueError("incomplete profile")

    result, _ = llm.complete_json(PROFILE_SYSTEM, user, max_tokens=1500, validate=validate)
    result.setdefault("key_metric", "")
    result.setdefault("ignore", "")
    result.setdefault("bearish_triggers", [])
    return result


def update_matching(symbol: str, aliases: list[str] | None = None, news_query: str | None = None) -> None:
    if aliases is not None:
        clean = [a.strip() for a in aliases if a and a.strip()][:8]
        if not clean:
            raise ValueError("at least one alias is required")
        db.execute("UPDATE stocks SET aliases = ? WHERE symbol = ?", (db.dumps(clean), symbol))
    if news_query is not None:
        q = news_query.strip()
        if not q:
            raise ValueError("news query cannot be empty")
        db.execute("UPDATE stocks SET news_query = ? WHERE symbol = ?", (q[:200], symbol))
