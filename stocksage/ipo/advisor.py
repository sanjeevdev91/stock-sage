"""
IPO advisor: should I apply, and if so, sell on listing or hold for the long term?

Inputs, all free:
  NSE            issue facts and category-wise subscription (QIB / NII / retail)
  the RHP        business, financials, objects, basis for price + peers, risks
  Google News    recent headlines, including the grey-market premium (GMP)

Rule-based signals (subscription, GMP, how much of the issue is promoters
selling, SME risk) are always computed, so there is a verdict even with no AI
key. With a free Groq / Gemini key the AI reads everything and writes the
full view: listing prospects and long-term merit separately, with a plan.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from urllib.parse import quote_plus

import feedparser
import requests

from stocksage import background, db, llm, settings
from stocksage.alerts import dispatcher
from stocksage.alerts.telegram import esc
from stocksage.events.sources.google_news import RSS, UA
from stocksage.ipo import listing, prospectus
from stocksage.timeutil import ago, iso, ist_today, now_ist, parse_any, parse_iso

log = logging.getLogger(__name__)

VERDICTS = ("apply", "apply_small", "avoid", "wait")
HORIZONS = ("listing_gain", "long_term", "both", "none")
VERDICT_LABEL = {"apply": "Apply", "apply_small": "Apply small (1 lot)", "avoid": "Avoid",
                 "wait": "Wait for more data"}
HORIZON_LABEL = {"listing_gain": "Sell on listing", "long_term": "Hold for the long term",
                 "both": "Book part on listing, hold the rest", "none": "—"}
ALERT_FROM_HOUR = 10        # last-day verdicts go out once day-3 demand is visible
STALE_HOURS = 3             # re-analyse before an alert if the verdict is older than this
GOOD = ("apply", "apply_small")  # only these reach Telegram: worth applying, at least for listing gains
PRESCREEN_MIN = 1           # rule score needed before the AI is asked (weak demand never alerts)

SYSTEM = """You are a seasoned Indian IPO analyst advising a retail investor whether to apply for an IPO
on NSE and, if so, whether to sell on listing day or hold for the long term.
You get the issue facts (price band, lot, size, fresh issue vs offer for sale), subscription so far in
times (QIB = institutions, NII = HNIs, retail), grey-market premium (GMP) headlines, recent news, and
excerpts of the Red Herring Prospectus (business, summary financials, objects of the issue, basis for
issue price with listed peers, risk factors, litigation). Rules:
- Use ONLY these inputs. Never invent numbers; if something is missing, say so briefly.
- Write money in ₹ crore (₹10 million = ₹1 crore), e.g. "revenue ₹255.8 Cr".
- Listing prospects: mainly subscription (QIB and NII demand matter most) and GMP. GMP is unofficial and
  moves fast; treat it as a hint.
- Long-term merit: business quality, revenue and profit growth and margins over the years shown, debt,
  valuation (P/E or P/B at the upper band vs listed peers), use of the money (growth capex vs promoters
  selling through an OFS or repaying debt) and red flags (litigation, customer concentration, losses,
  negative cash flow).
- SME IPOs are small companies with big lots, thin trading after listing and higher manipulation risk:
  be stricter.
- Before or on day 1 of bidding, subscription says little: lean on fundamentals and say demand is unknown.
- verdict: "apply" (strong case), "apply_small" (moderate case: one lot, usually for listing gains),
  "avoid", or "wait" (only when day-2/3 subscription would change the call).
- horizon: "listing_gain" (sell on listing), "long_term" (hold 1-3 years), "both" (book part on
  listing, hold the rest), "none" (when avoiding).
Return JSON only:
{"verdict": "...", "horizon": "...", "confidence": "high" | "medium" | "low",
 "one_liner": "<one sentence a busy investor can act on>",
 "listing_view": "<2-3 sentences on the likely listing, citing subscription and GMP>",
 "long_term_view": "<2-4 sentences on business quality, growth, balance sheet, what would make it worth holding>",
 "valuation": "<1-2 sentences: P/E or P/B at the upper band vs peers; cheap, fair or expensive>",
 "positives": ["<3-5 specific points with numbers>"],
 "risks": ["<3-5 specific points>"],
 "plan": "<what to do now, step by step, e.g. apply 1 lot at cut-off; on listing day sell if it opens below
          X, else hold with a stop-loss at the issue price>",
 "key_numbers": [{"label": "<e.g. P/E at upper band>", "value": "<e.g. 32x vs peers 45x>"}]}
key_numbers: up to 6 of the most decision-relevant figures."""

# A second, smaller request that fits Groq's free per-minute token cap when the
# long-document models (Gemini) are busy: characters kept per prospectus section.
COMPACT = {"business": 1800, "financials": 2500, "objects": 1200, "basis": 3500, "risks": 1200, "litigation": 600}

STAGE_NOTE = {
    "upcoming": "Bidding has not opened yet: there is no subscription data.",
    "open": "Bidding is open now.",
    "closed": "Bidding is over and the shares are not listed yet: frame the plan as what to do if allotted "
              "(sell on listing or hold).",
    "listed": "The shares are already listed (see listing): frame the plan as hold, book profit or exit now.",
}


# ─────────────────────────────────────────────────────────────────────────────
# News and grey-market premium
# ─────────────────────────────────────────────────────────────────────────────

_SUFFIX = re.compile(r"(\(india\)|\b(limited|ltd\.?|private|pvt\.?))\s*$", re.I)


def short_name(name: str) -> str:
    """'Eco Fuel Systems (India) Limited' → 'Eco Fuel Systems'."""
    out = name.strip()
    for _ in range(3):
        out = _SUFFIX.sub("", out).strip(" ,.")
    return out or name


def headlines(name: str, limit: int = 15, extra: str = "", days: int = 30) -> list[dict]:
    url = RSS.format(q=quote_plus(f'"{short_name(name)}" IPO {extra} when:{days}d'.replace("  ", " ")))
    try:
        resp = requests.get(url, headers=UA, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as e:
        log.warning("IPO news fetch failed for %s: %s", name, e)
        return []
    out = []
    for entry in feedparser.parse(resp.text).entries or []:
        title = (entry.get("title") or "").strip()
        source = (entry.get("source") or {}).get("title")
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].strip()
        published = parse_any(entry.get("published"))
        out.append({"title": title, "source": source, "url": entry.get("link"),
                    "published_at": iso(published) if published else None})
    out.sort(key=lambda h: h["published_at"] or "", reverse=True)
    return out[:limit]


_GMP_WORD = r"(?:GMP|grey[\s-]market\s+premium)"
_GMP_RS = re.compile(_GMP_WORD + r"[^₹%\d]{0,40}?(?:₹|Rs\.?|INR)\s?(-?\d+(?:\.\d+)?)", re.I)
_GMP_PCT = re.compile(_GMP_WORD + r"[^%\d]{0,40}?(-?\d+(?:\.\d+)?)\s?(?:%|per\s*cent)", re.I)
_GMP_ZERO = re.compile(_GMP_WORD + r".{0,30}\b(nil|zero|flat|negative|discount)\b", re.I)
# "GMP points to ₹78 listing", "GMP signals ₹180.5 listing view": the figure is the expected listing price.
_AS_LISTING_PRICE = re.compile(r"\s*(?:per\s+share\s+)?(?:expected\s+|likely\s+|estimated\s+)?(?:listing|list\b)", re.I)


_GENERIC_FIRST = {"shree", "shri", "sree", "india", "indian", "bharat", "national", "global", "royal", "super",
                  "united", "hindustan", "new", "first", "prime", "star", "city", "smart", "green", "modern",
                  "western", "eastern", "southern", "northern", "asian", "universal", "standard", "jai", "maa"}


def names_ipo(title: str, name: str | None, symbol: str | None = None) -> bool:
    """Does the headline name this IPO? (Searches also return other IPOs' GMP headlines.)"""
    if not name:
        return True
    words = [w for w in re.findall(r"[A-Za-z0-9&]+", short_name(name)) if len(w) > 1]
    key = " ".join(words[:2]) if len(words) >= 2 else (words[0] if words and len(words[0]) >= 4 else None)
    t = " ".join(re.findall(r"[A-Za-z0-9&]+", title))
    if key and re.search(r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])", t, re.I):
        return True
    # Short form "Atomberg IPO …": a distinctive first word straight before "IPO".
    first = words[0] if words else ""
    if len(first) >= 4 and first.lower() not in _GENERIC_FIRST and re.search(
            r"(?<![A-Za-z0-9])" + re.escape(first) + r"\s+(?:SME\s+)?IPO\b", t, re.I):
        return True
    return bool(symbol) and len(symbol) >= 3 and re.search(rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])", title) is not None


def gmp(news: list[dict], price: float | None, name: str | None = None, symbol: str | None = None) -> dict | None:
    """The latest grey-market premium mentioned in a headline that names the IPO (newest first)."""
    for item in news:
        t = item["title"]
        if not names_ipo(t, name, symbol):
            continue
        rs = _GMP_RS.search(t)
        pct = _GMP_PCT.search(t)
        if rs and _AS_LISTING_PRICE.match(t, rs.end()):
            if not price:
                continue  # a listing price is useless without the issue price
            value = round(float(rs.group(1)) - price, 2)
            return {"rs": value, "pct": round(value / price * 100, 1), "headline": t,
                    "published_at": item["published_at"], "from_listing_price": True}
        if rs or pct:
            value = float(rs.group(1)) if rs else None
            share = float(pct.group(1)) if pct else (round(value / price * 100, 1) if value is not None and price else None)
            return {"rs": value, "pct": share, "headline": t, "published_at": item["published_at"]}
        if _GMP_ZERO.search(t):
            return {"rs": 0.0, "pct": 0.0, "headline": t, "published_at": item["published_at"], "weak": True}
    return None


def gmp_history(news: list[dict], price: float | None, limit: int = 6, name: str | None = None,
                symbol: str | None = None) -> list[dict]:
    """Every grey-market premium quoted in the headlines that name the IPO, newest first (one per day and value)."""
    out, seen = [], set()
    news = sorted(news, key=lambda n: n.get("published_at") or "", reverse=True)
    for item in news:
        g = gmp([item], price, name, symbol)
        if not g:
            continue
        key = ((g.get("published_at") or "")[:10], g.get("rs"), g.get("pct"))
        if key in seen:
            continue
        seen.add(key)
        out.append(g)
        if len(out) >= limit:
            break
    return out


GMP_HOURS = 3  # re-read the grey market at most this often per IPO


def _listed(row: dict) -> bool:
    return bool(row.get("listing_date")) and row["listing_date"] <= ist_today().isoformat()


def track_gmp(row: dict, news: list[dict] | None = None) -> dict | None:
    """Fetch and store an IPO's latest GMP (and its recent trend) in its details. Returns the GMP block.

    Once listed the pre-listing GMP is frozen. An IPO that listed before it was ever tracked gets one
    look back at the headlines published before its listing day, so its GMP can sit beside the real gain."""
    details = db.loads(row.get("details"), {}) or {}
    listed = _listed(row)
    if listed and details.get("gmp"):
        return details["gmp"]  # listed: keep the pre-listing GMP for comparison, no more searches
    price = row.get("issue_price") or row.get("price_high")
    news = headlines(row["name"]) if news is None else news
    # A second search aimed at GMP stories: their headlines quote the figure more often.
    seen = {n["title"] for n in news}
    news = news + [n for n in headlines(row["name"], extra="GMP", days=30 if listed else 14)
                   if n["title"] not in seen]
    if listed:
        news = [n for n in news if (n.get("published_at") or "9")[:10] < row["listing_date"]]
    hist = gmp_history(news, price, name=row["name"], symbol=row.get("symbol"))
    block = {**hist[0], "history": hist} if hist else {"rs": None, "pct": None, "history": []}
    block["checked_at"] = iso()
    if not hist and (details.get("gmp") or {}).get("history"):
        block = {**details["gmp"], "checked_at": iso()}  # keep the last known GMP when headlines go quiet
    details["gmp"] = block
    db.execute("UPDATE ipos SET details = ? WHERE symbol = ?", (db.dumps(details), row["symbol"]))
    return block


def gmp_stale(row: dict) -> bool:
    g = (db.loads(row.get("details"), {}) or {}).get("gmp")
    if _listed(row) or listing.status(row) == "listed":
        # Frozen once listed; an untracked recent listing gets a single look back.
        return g is None and (row.get("listing_date") or "") >= (ist_today() - timedelta(days=30)).isoformat()
    g = g or {}
    at = parse_iso(g.get("checked_at"))
    return not at or at < parse_iso(ago(hours=GMP_HOURS))


_gmp_lock = __import__("threading").Lock()
_gmp_inflight: set[str] = set()


def track_gmp_later(symbol: str) -> bool:
    """Refresh one IPO's GMP in the background (once at a time per IPO). True if started."""
    if symbol in _gmp_inflight:
        return False
    _gmp_inflight.add(symbol)

    def run():
        try:
            row = listing.get(symbol)
            if row:
                track_gmp(row)
        finally:
            _gmp_inflight.discard(symbol)
    background.submit(run)
    return True


def refresh_gmp(limit: int = 12) -> int:
    """GMP for the open, upcoming and awaiting-listing IPOs whose figure is older than GMP_HOURS."""
    if not _gmp_lock.acquire(blocking=False):
        return 0  # already running
    try:
        return _refresh_gmp(limit)
    finally:
        _gmp_lock.release()


def _refresh_gmp(limit: int) -> int:
    import time as _time
    done = 0
    for row in db.query("SELECT * FROM ipos ORDER BY start_date DESC"):
        if done >= limit:
            break
        if gmp_stale(row):
            track_gmp(listing.get(row["symbol"]) or row)
            done += 1
            _time.sleep(1.5)  # polite pacing for Google News
    return done


# ─────────────────────────────────────────────────────────────────────────────
# Rule-based signals (no AI needed)
# ─────────────────────────────────────────────────────────────────────────────

def signals(row: dict, details: dict, gmp_info: dict | None) -> dict:
    st = listing.status(row)
    sub = details.get("subscription") or {}
    total, qib, nii = sub.get("total"), sub.get("qib"), sub.get("nii")
    points: list[dict] = []
    score = 0

    def note(text: str, tone: str, delta: int = 0) -> None:
        nonlocal score
        points.append({"text": text, "tone": tone})
        score += delta

    final_day = st != "open" or (row.get("end_date") == ist_today().isoformat())
    if total is None or st == "upcoming":
        note("No subscription data yet — demand is unknown.", "neutral")
    else:
        when = "in total" if final_day else "so far"
        if total >= 50:
            note(f"Very strong demand: {total:,.1f}× subscribed {when}.", "good", 3)
        elif total >= 15:
            note(f"Strong demand: {total:,.1f}× subscribed {when}.", "good", 2)
        elif total >= 3:
            note(f"Moderate demand: {total:,.1f}× subscribed {when}.", "neutral", 1)
        elif not final_day:
            note(f"Demand is still building: {total:,.2f}× subscribed {when}.", "neutral")
        elif total < 1.2:
            note(f"Weak demand: only {total:,.2f}× subscribed.", "bad", -2)
        else:
            note(f"Lukewarm demand: {total:,.2f}× subscribed {when}.", "neutral")
        if qib is not None and final_day:
            if qib >= 30:
                note(f"Institutions want it: QIB portion {qib:,.1f}×.", "good", 2)
            elif qib < 1:
                note(f"Institutions stayed away: QIB portion {qib:,.2f}×.", "bad", -2)
        if nii is not None and final_day and nii >= 30:
            note(f"HNIs bid heavily: NII portion {nii:,.1f}×.", "good", 1)
    if gmp_info and gmp_info.get("pct") is not None:
        p = gmp_info["pct"]
        if p >= 30:
            note(f"Grey-market premium about {p:.0f}% — the market expects a strong listing.", "good", 2)
        elif p >= 10:
            note(f"Grey-market premium about {p:.0f}%.", "good", 1)
        elif p <= 2:
            note("Grey-market premium is flat or negative — little listing gain expected.", "bad", -1)
        else:
            note(f"Grey-market premium about {p:.0f}% — a modest listing gain at best.", "neutral")
    ofs = details.get("ofs_pct")
    if ofs is not None and ofs >= 75:
        note(f"{ofs}% of the issue is existing holders selling (OFS); the company raises little.", "bad", -1)
    elif ofs is not None and ofs <= 10:
        note("Almost all of the money goes to the company (fresh issue).", "good")
    if row.get("kind") == "sme":
        note("SME IPO: small company, large lot, thin trading after listing.", "bad", -1)
    ret = details.get("listing")
    if st == "listed" and ret and ret.get("gain_now_pct") is not None:
        g = ret["gain_now_pct"]
        note(f"Now {g:+.1f}% vs the issue price (listed {ret.get('gain_open_pct', 0):+.1f}%).",
             "good" if g > 0 else "bad")

    if total is None and st in ("upcoming", "open"):
        verdict, horizon = "wait", "none"
    elif score >= 4:
        verdict, horizon = "apply", "listing_gain"
    elif score >= 2:
        verdict, horizon = "apply_small", "listing_gain"
    elif score <= 0 and final_day:
        verdict, horizon = "avoid", "none"
    else:
        verdict, horizon = "wait", "none"
    return {"score": score, "points": points, "verdict": verdict, "horizon": horizon}


# ─────────────────────────────────────────────────────────────────────────────
# The analysis
# ─────────────────────────────────────────────────────────────────────────────

def _set(symbol: str, **fields) -> None:
    db.execute(f"UPDATE ipos SET {', '.join(f'{k} = ?' for k in fields)} WHERE symbol = ?",
               (*fields.values(), symbol))


def _validate(r) -> None:
    if not isinstance(r, dict) or r.get("verdict") not in VERDICTS or r.get("horizon") not in HORIZONS:
        raise ValueError("verdict / horizon missing")
    if not r.get("one_liner") or not isinstance(r.get("positives"), list) or not isinstance(r.get("risks"), list):
        raise ValueError("incomplete answer")


def _facts(row: dict, details: dict) -> dict:
    keep = ("lot", "min_investment", "issue_size_cr", "ofs_pct", "fresh_shares", "ofs_shares", "face_value",
            "book_type", "lead_managers", "issue_size_text", "subscription", "listing", "retail_max")
    return {
        "company": row["name"], "symbol": row["symbol"],
        "board": "SME (NSE Emerge)" if row["kind"] == "sme" else "Main board",
        "stage": listing.status(row), "stage_note": STAGE_NOTE[listing.status(row)],
        "bidding": f"{row.get('start_date')} to {row.get('end_date')}", "listing_date": row.get("listing_date"),
        "price_band": row.get("price_band"), "final_issue_price": row.get("issue_price"),
        "issue_type": row.get("issue_type"), "today": ist_today().isoformat(),
        **{k: details[k] for k in keep if details.get(k) is not None},
    }


def _rule_based(sig: dict) -> dict:
    good = [p["text"] for p in sig["points"] if p["tone"] == "good"]
    bad = [p["text"] for p in sig["points"] if p["tone"] == "bad"]
    v = sig["verdict"]
    one = {"apply": "Signals point to a strong listing — apply, and plan to book gains on listing.",
           "apply_small": "Signals are positive but not overwhelming — one lot for listing gains at most.",
           "avoid": "Signals are weak — skip this one.",
           "wait": "Not enough demand data yet — check again on the last bidding day."}[v]
    return {"verdict": v, "horizon": sig["horizon"], "confidence": "low", "one_liner": one,
            "listing_view": " ".join(p["text"] for p in sig["points"][:3]), "long_term_view": None,
            "valuation": None, "positives": good, "risks": bad, "plan": None, "key_numbers": [],
            "rule_based": True}


def analyse(symbol: str, progress=lambda msg: None) -> dict:
    """Run the full analysis now (blocking) and store it. Returns the analysis."""
    row = listing.get(symbol)
    if not row:
        raise ValueError(f"No IPO called {symbol}")
    progress("Reading the latest issue details and subscription from NSE…")
    details = listing.refresh_detail(row)
    row = listing.get(symbol)

    pros = db.loads(row.get("prospectus"), {}) or {}
    if not pros.get("sections") and details.get("rhp_url"):
        progress("Downloading and reading the offer document (RHP) — about 20 seconds…")
        pros = prospectus.read(details["rhp_url"])
        if pros.get("sections"):
            _set(symbol, prospectus=db.dumps(pros))

    progress("Reading news and the grey-market premium…")
    news = headlines(row["name"])
    try:
        tracked = track_gmp(row, news)  # also feeds the GMP card on the IPO page
    except Exception as e:  # never fatal for the verdict
        log.debug("GMP tracking for %s failed: %s", row["symbol"], e)
        tracked = None
    gmp_info = ({k: v for k, v in tracked.items() if k not in ("history", "checked_at")}
                if tracked and (tracked.get("rs") is not None or tracked.get("pct") is not None)
                else gmp(news, row.get("issue_price") or row.get("price_high"), row["name"], row.get("symbol")))
    sig = signals(row, details, gmp_info)

    result, model, error = None, None, None
    if llm.any_configured():
        progress("Asking the AI for a verdict…")
        sections = pros.get("sections") or {}

        def payload(limits: dict | None) -> str:
            excerpts = {k: v["text"][: limits[k] if limits else None] for k, v in sections.items()}
            return db.dumps({"issue": _facts(row, details), "rule_based_signals": sig["points"],
                             "grey_market_premium": gmp_info,
                             "news_headlines": [f"{h['published_at'] or ''} · {h['source'] or ''} · {h['title']}"
                                                for h in news[: 10 if limits else 15]],
                             "prospectus": excerpts or "Offer document not available."})
        for task, limits in (("document", None), ("text", COMPACT)):
            try:
                result, model = llm.complete_json(SYSTEM, payload(limits), task=task, max_tokens=2200,
                                                  validate=_validate)
                error = None
                break
            except llm.LLMError as e:
                error = str(e)[:300]
                log.warning("IPO analysis AI (%s) failed for %s: %s", task, symbol, e)
    if result is None:
        result = _rule_based(sig)
    if result["verdict"] == "avoid":
        result["horizon"] = "none"
    result["key_numbers"] = [k for k in (result.get("key_numbers") or [])
                             if isinstance(k, dict) and k.get("label") and k.get("value")][:6]
    result.update(model=model, ai_error=error, signals=sig, gmp=gmp_info, headlines=news[:8],
                  stage=listing.status(row), subscription=(details.get("subscription") or {}).get("total"),
                  prospectus_pages=pros.get("pages"), prospectus_error=pros.get("error"))
    _set(symbol, analysis=db.dumps(result), analysis_status="done", analysis_progress="Done",
         analysis_error=None, analysis_at=iso())
    return result


def _run(symbol: str) -> None:
    try:
        analyse(symbol, lambda msg: _set(symbol, analysis_progress=msg))
    except Exception as e:
        log.exception("IPO analysis %s failed", symbol)
        _set(symbol, analysis_status="failed", analysis_progress="Failed", analysis_error=str(e)[:300])


def start(symbol: str) -> dict:
    """Queue an analysis in the background. Returns {"status": "running"}."""
    row = listing.get(symbol)
    if not row:
        raise ValueError(f"No IPO called {symbol.upper()}")
    started = parse_iso(row.get("analysis_at"))
    if row.get("analysis_status") == "running" and started and started > parse_iso(ago(hours=0.25)):
        return {"status": "running"}
    _set(row["symbol"], analysis_status="running", analysis_progress="Queued…", analysis_error=None,
         analysis_at=iso())
    background.submit(_run, row["symbol"])
    return {"status": "running"}


# ─────────────────────────────────────────────────────────────────────────────
# Telegram: a verdict on the last day of bidding
# ─────────────────────────────────────────────────────────────────────────────

def message(row: dict, a: dict) -> str:
    details = db.loads(row.get("details"), {}) or {}
    sub = details.get("subscription") or {}
    icon = {"apply": "✅", "apply_small": "🟡", "avoid": "⛔", "wait": "⏳"}.get(a["verdict"], "")
    lines = [f"🆕 <b>Good IPO, bidding closes today: {esc(row['name'])}</b>",
             f"<i>{esc(row['symbol'])} · {'SME' if row['kind'] == 'sme' else 'Main board'} · "
             f"{esc(row.get('price_band') or '')}"
             + (f" · lot {details['lot']} (₹{details['min_investment']:,})" if details.get("min_investment") else "")
             + "</i>", "",
             f"{icon} <b>{VERDICT_LABEL[a['verdict']]}</b>"
             + (f" · {HORIZON_LABEL[a['horizon']]}" if a["horizon"] != "none" else "")
             + f" · {a.get('confidence', 'low')} confidence"]
    if sub.get("total") is not None:
        parts = [f"{k.upper()} {sub[k]:,.1f}×" for k in ("qib", "nii", "retail") if sub.get(k) is not None]
        lines.append(f"Subscribed {sub['total']:,.1f}×" + (f" ({' · '.join(parts)})" if parts else ""))
    g = a.get("gmp")
    if g and g.get("pct") is not None:
        lines.append(f"GMP ~{g['pct']:.0f}%" + (f" (₹{g['rs']:,.0f})" if g.get("rs") else "") + " — unofficial")
    lines += ["", esc(a.get("one_liner") or "")]
    if a.get("plan"):
        lines += ["", f"<b>Plan:</b> {esc(a['plan'])}"]
    return "\n".join(lines)


def prescreen(row: dict) -> dict:
    """The rule-based signals with the latest NSE demand and GMP: no AI call."""
    details = listing.refresh_detail(row)
    row = listing.get(row["symbol"]) or row
    news = headlines(row["name"])
    return signals(row, details, gmp(news + headlines(row["name"], extra="GMP", days=14),
                                     row.get("issue_price") or row.get("price_high"), row["name"], row.get("symbol")))


def alert_closing() -> dict:
    """
    On an IPO's last bidding day, alert only if it is worth applying.

    Each hour the free rule-based signals are checked first (NSE subscription,
    GMP). Only when they look promising is the AI asked for the full verdict
    (at most once every STALE_HOURS per IPO), and only an "apply" or
    "apply small" verdict is sent. Weak or doubtful IPOs never reach Telegram.
    """
    mode = settings.get("ipo.alerts")
    now = now_ist()
    if mode == "off" or now.hour < ALERT_FROM_HOUR or now.hour >= listing.CLOSE_HOUR:
        return {"sent": 0}
    if dispatcher.in_quiet_hours():
        return {"sent": 0, "held": "quiet hours"}
    today = now.date().isoformat()
    counts = {"sent": 0, "logged": 0, "failed": 0, "not_good": 0}
    for row in db.query("SELECT * FROM ipos WHERE end_date = ?", (today,)):
        if mode == "mainboard" and row["kind"] != "mainboard":
            continue
        key = f"ipo:{row['symbol']}:{today}"
        if dispatcher.already(key):
            continue
        at = parse_iso(row.get("analysis_at"))
        if row.get("analysis_status") == "running" and at and at > now - timedelta(minutes=15):
            continue  # someone is analysing it on the website right now: check next hour
        a = db.loads(row.get("analysis"), None)
        if not a or not at or at < now - timedelta(hours=STALE_HOURS) or row.get("analysis_status") != "done":
            if prescreen(row)["score"] < PRESCREEN_MIN:
                counts["not_good"] += 1  # weak demand: no AI call, no alert (checked again next hour)
                continue
            a = analyse(row["symbol"])
            row = listing.get(row["symbol"])
        if a.get("verdict") not in GOOD:
            counts["not_good"] += 1
            continue
        status = dispatcher.deliver("ipo", f"IPO {row['symbol']}: {VERDICT_LABEL[a['verdict']]}",
                                    message(row, a), key)
        counts[status] = counts.get(status, 0) + 1
    return counts
