"""
classifier/groq_classifier.py
-------------------------------
Groq LLM classifier for Stock Sage.

Architecture:
- One classification call per event (not batched) — easier to debug,
  Groq free tier is fast enough at ~1-2s per call
- System prompt has three layers:
    1. Stock-specific context — what each company actually does,
       what kinds of events move it, sector sensitivities
    2. Precise impact definitions — tied to real price-move thresholds
    3. Rich few-shot examples — one per stock, covering both directions
- JSON-mode prompting — LLM returns only valid JSON, no prose
- Retry logic — one automatic retry on transient API failures
- Conservative fallback — on parse failure, stores neutral/low rather
  than crashing the pipeline
"""

import json
import time
from groq import Groq

from config import GROQ_API_KEY
from database.db_manager import get_unclassified_events, insert_classified_event

# ─────────────────────────────────────────────────────────────────────
# Model config
# ─────────────────────────────────────────────────────────────────────

MODEL              = "llama-3.3-70b-versatile"
TEMPERATURE        = 0.1    # low = consistent JSON, less hallucination
MAX_TOKENS         = 400    # enough for reasoning + JSON
SLEEP_BETWEEN_CALLS = 2.0  # Groq free tier: 30 req/min → 2s is safe
MAX_RETRIES        = 1      # retry once on transient API errors


# ─────────────────────────────────────────────────────────────────────
# Stock context — baked into the prompt
# This is what makes the classifier stock-aware rather than generic.
# Each entry describes: what the company does, what moves its stock,
# and what sector-level macro factors matter.
# ─────────────────────────────────────────────────────────────────────

STOCK_CONTEXT = {
    "BEL.NS": {
        "name": "Bharat Electronics Limited (BEL)",
        "sector": "Defence & Aerospace (PSU)",
        "business": "India's primary defence electronics PSU. Makes radar systems, sonar, electronic warfare equipment, communication systems for Army/Navy/Air Force.",
        "bullish_triggers": [
            "Large defence order wins from Ministry of Defence (MoD) — especially orders >₹500 crore",
            "New MoD procurement policy favouring Make-in-India / indigenisation",
            "Budget allocation increase for defence capital expenditure",
            "Export order wins (Israel, Southeast Asia — BEL is expanding exports)",
            "Technology transfer agreements with global defence OEMs",
            "Strong quarterly results: order book growth, revenue guidance raise",
            "Clearance of strategic defence systems (AESA radar, EW suites)",
        ],
        "bearish_triggers": [
            "MoD order cancellation or deferral of major programme",
            "Import licence granted for equipment BEL was expected to supply indigenously",
            "Margin pressure from raw material costs or manpower costs",
            "Slower-than-expected execution of existing order book",
            "Geopolitical de-escalation reducing defence budget urgency",
        ],
        "key_metric": "Order book size and order inflow — BEL is an order-book driven business. Order wins >₹1000 crore are high-impact.",
        "ignore": "Generic 'defence sector' news not mentioning BEL directly. Share price articles. Broker targets without new triggers.",
    },
    "HAL.NS": {
        "name": "Hindustan Aeronautics Limited (HAL)",
        "sector": "Defence Aerospace — Aircraft Manufacturing (PSU)",
        "business": "India's sole military aircraft manufacturer and MRO provider. Makes Tejas LCA, Dhruv ALH helicopters, Su-30 MKI under licence, HTT-40 trainer.",
        "bullish_triggers": [
            "Tejas Mk1A order expansion or delivery milestone",
            "New aircraft order from IAF, Navy, or export customers",
            "MoD clearing helicopter programmes (IMRH, LUH) for production",
            "HAL getting MRO contract for existing fleet (recurring revenue)",
            "Defence export policy changes enabling HAL to export aircraft",
            "Budget allocation for aviation segment of defence capex",
            "Aero India show order announcements",
        ],
        "bearish_triggers": [
            "Tejas programme delays or quality issues reported by IAF",
            "IAF importing foreign aircraft instead of ordering from HAL",
            "Engine supply disruption (HAL depends on GE/Kaveri for Tejas engines)",
            "Delivery delays causing revenue recognition to slip quarters",
            "Government audit findings or CAG report on HAL inefficiencies",
        ],
        "key_metric": "Delivery schedule adherence and order book. HAL has a ₹90,000+ crore order book — news affecting delivery timelines is high-impact.",
        "ignore": "General aviation news. Airport infrastructure. Civil aviation ministry news unrelated to HAL contracts.",
    },
    "ICICIBANK.NS": {
        "name": "ICICI Bank",
        "sector": "Private Sector Banking",
        "business": "India's second-largest private bank by assets. Strong retail banking, home loans, credit cards, SME lending. Known for digital banking platform iMobile.",
        "bullish_triggers": [
            "Quarterly results: NII growth >15% YoY, NIM expansion, low slippages",
            "Asset quality improvement — GNPA/NNPA ratio declining",
            "RBI rate cut cycle beginning — boosts NIM and loan demand",
            "Strong loan book growth, especially retail/home loans",
            "Credit card market share gains or digital banking milestone",
            "Subsidiary performance: ICICI Prudential, ICICI Securities doing well",
            "RBI removing any existing restrictions or granting new licences",
        ],
        "bearish_triggers": [
            "NPA spike — especially in unsecured retail or SME segment",
            "RBI regulatory action, penalty, or compliance notice",
            "NIM compression from rising deposit costs",
            "Management change — CEO/MD departure or governance concerns",
            "Loan growth slowdown in key segments",
            "RBI rate hike cycle — compresses NIMs short-term",
            "Macro stress: rising unemployment affecting retail loan repayments",
        ],
        "key_metric": "NIM (Net Interest Margin), GNPA%, credit cost, and loan growth. Any quarterly metric outside ±1% of estimates is high-impact.",
        "ignore": "General banking sector commentary not specific to ICICI. HDFC Bank/SBI news. Generic RBI policy unless it disproportionately affects private banks.",
    },
    "ITC.NS": {
        "name": "ITC Limited",
        "sector": "FMCG / Conglomerate (Cigarettes, Hotels, Agri, Paper)",
        "business": "Diversified conglomerate. Cigarettes (~40% of revenue, ~85% of profit), FMCG brands (Aashirvaad, Sunfeast, Bingo, Fiama), Hotels, Agribusiness, Paperboards.",
        "bullish_triggers": [
            "Budget: no cigarette excise duty hike (market relief rally typical)",
            "Strong cigarette volume growth in quarterly results",
            "FMCG segment turning profitable or margin expansion",
            "Hotels business recovery — occupancy and RevPAR improvement",
            "ITC Hotels demerger progress — unlocks value for shareholders",
            "Dividend announcement above expectations",
            "Rural consumption recovery boosting Agri and FMCG segments",
        ],
        "bearish_triggers": [
            "Budget: cigarette excise duty hike — directly compresses margins",
            "Graphic health warning regulation tightening",
            "GST council increasing tobacco/cigarette tax",
            "FMCG competitive pressure from HUL/Nestle eroding market share",
            "Legal challenges to cigarette business",
            "Agri business commodity price volatility hurting margins",
        ],
        "key_metric": "Cigarette volume and realisations are the single most important metric. FMCG margin trajectory is the second. Budget day is the highest-risk single day for ITC.",
        "ignore": "Generic FMCG sector news. Hotel industry occupancy data not linked to ITC specifically. Share price commentary.",
    },
    "JSWENERGY.NS": {
        "name": "JSW Energy",
        "sector": "Renewable & Thermal Power Generation",
        "business": "Power generation company under JSW Group. Mix of thermal (coal) and growing renewable capacity (solar, wind, hydro). Target: 20 GW renewable by 2030.",
        "bullish_triggers": [
            "New renewable energy capacity wins (solar/wind project awards)",
            "Long-term PPA (Power Purchase Agreement) signing with DISCOMS or C&I clients",
            "Government renewable energy tender wins",
            "Capacity addition milestones and commissioning news",
            "Green hydrogen or energy storage project announcements",
            "Favourable tariff orders from CERC/SERC",
            "Strong PLF (Plant Load Factor) and generation numbers",
            "JSW Group capex plans benefiting group power demand",
        ],
        "bearish_triggers": [
            "Coal price spike increasing thermal generation costs",
            "Renewable project delays due to land/grid connectivity issues",
            "DISCOM payment delays or receivables building up",
            "Tariff disputes or renegotiation attempts by state utilities",
            "Curtailment of renewable power by grid operators",
            "Interest rate environment hurting capital-intensive expansion",
        ],
        "key_metric": "GW capacity addition pipeline and PPA wins. JSW Energy is in heavy investment phase — project wins and commissioning news are high-impact.",
        "ignore": "Generic power sector news. Oil/gas prices (irrelevant to JSW Energy's generation mix). Unrelated JSW Group (Steel/Cement) news.",
    },
    "LT.NS": {
        "name": "Larsen & Toubro (L&T)",
        "sector": "Engineering, Construction & Technology Conglomerate",
        "business": "India's largest engineering and construction company. Segments: Infrastructure, Energy (hydrocarbon + green), Hi-Tech Manufacturing (defence, aerospace, nuclear), IT&TS (LTIMindtree), Financial Services.",
        "bullish_triggers": [
            "Large order wins — especially infrastructure, defence, or energy orders >₹5000 crore",
            "Quarterly order inflow beat — L&T guides for order inflow growth each year",
            "Government capex push: roads, railways, metro, defence — L&T is prime beneficiary",
            "Middle East order wins (L&T has large GCC presence)",
            "Nuclear power programme expansion — L&T makes reactor equipment",
            "Data centre/semiconductor fab construction orders (new high-growth segment)",
            "LTIMindtree strong deal wins boosting IT segment",
        ],
        "bearish_triggers": [
            "Order win miss vs guidance — signals demand slowdown",
            "Margin pressure in execution phase (commodity costs, labour)",
            "Government infrastructure spending slowdown or budget cuts",
            "Working capital stress from slow government payments",
            "Geopolitical issues affecting Middle East business",
            "LTIMindtree revenue or deal flow disappointment",
        ],
        "key_metric": "Order inflow is the single most important metric for L&T. Quarterly order wins vs guidance. An order book >3x revenue is L&T's safety net.",
        "ignore": "Larsen & Toubro Infotech (LTI) news unless it directly affects consolidated L&T. Small orders <₹500 crore. Generic construction sector.",
    },
    "M&M.NS": {
        "name": "Mahindra & Mahindra (M&M)",
        "sector": "Automobile — SUVs, Tractors, Electric Vehicles",
        "business": "India's leading SUV manufacturer and tractor market leader. Key products: Scorpio, Thar, XUV700, XUV3XO, BE 6, XEV 9e (EVs). Tractor segment is #1 in India by volume.",
        "bullish_triggers": [
            "Strong monthly auto sales numbers — especially SUV segment",
            "New model launch or booking opening (Thar, XUV series have high demand)",
            "EV launch milestone or booking numbers for BE 6 / XEV 9e",
            "Tractor industry volume recovery (linked to rural economy/monsoon)",
            "Good monsoon forecast — directly boosts tractor demand and rural sentiment",
            "Export order wins for SUVs or tractors",
            "Farm loan waiver or MSP hike — boosts rural purchasing power for tractors",
            "M&M group subsidiary value unlocking (Tech Mahindra, Mahindra Finance)",
        ],
        "bearish_triggers": [
            "Monthly sales miss — especially if market share loss to Tata/Hyundai in SUVs",
            "Poor monsoon forecast — directly hurts tractor segment",
            "EV adoption slower than expected or competition from Tata EV",
            "Input cost inflation (steel, semiconductors) compressing margins",
            "Waiting period reduction suggesting demand normalisation",
            "Rural distress — farm income pressure hurting tractor replacement cycle",
        ],
        "key_metric": "Monthly retail sales data (released around 1st of every month) and tractor volumes. Monsoon forecast is a macro trigger unique to M&M.",
        "ignore": "Two-wheeler market news (not M&M's segment). Generic auto sector commentary. Commercial vehicle data (CV is not M&M's focus).",
    },
    "NTPC.NS": {
        "name": "NTPC Limited",
        "sector": "Power Generation — Thermal & Renewable (Maharatna PSU)",
        "business": "India's largest power generator. ~70 GW installed capacity. Primarily coal-based thermal (legacy) but aggressively adding renewables via NTPC Renewable Energy Ltd (NREL). Target: 60 GW renewable by 2032.",
        "bullish_triggers": [
            "New renewable capacity commissioning or tendering milestone",
            "Government tariff revision or fuel cost pass-through approval",
            "Coal availability improvement (linkage coal supply from Coal India)",
            "Strong Plant Availability Factor (PAF) and generation numbers",
            "NREL IPO or value unlocking of renewable subsidiary",
            "Budget: increased allocation for power sector / green energy",
            "PPA signing for new capacity with state utilities",
            "Dividend announcement — NTPC is a dividend yield stock",
        ],
        "bearish_triggers": [
            "Coal supply disruption causing generation shortfall",
            "DISCOM non-payment / receivables from state electricity boards building up",
            "Tariff order adverse to NTPC by CERC",
            "Renewable project delays affecting capacity addition timeline",
            "Merchant power price crash hurting uncontracted capacity",
            "Environmental compliance issues at thermal plants",
        ],
        "key_metric": "Generation volumes (units sold), PAF%, renewable capacity addition, and receivables from DISCOMs. NTPC is a volume + regulatory tariff business.",
        "ignore": "Oil & gas price news. Unrelated PSU energy companies. Generic electricity demand data not linked to NTPC performance.",
    },
}

# Build a compact reference string to inject per-stock context into the prompt
def _get_stock_context(symbol: str) -> str:
    ctx = STOCK_CONTEXT.get(symbol)
    if not ctx:
        return f"Symbol: {symbol}. No specific context available — use general Indian equity market judgment."

    bullish = "\n    • ".join(ctx["bullish_triggers"])
    bearish = "\n    • ".join(ctx["bearish_triggers"])

    return f"""
STOCK: {ctx['name']}
SECTOR: {ctx['sector']}
BUSINESS: {ctx['business']}

EVENTS THAT MOVE THIS STOCK UP (bullish/high):
    • {bullish}

EVENTS THAT MOVE THIS STOCK DOWN (bearish/high):
    • {bearish}

KEY METRIC TO WATCH: {ctx['key_metric']}

IGNORE (mark low impact): {ctx['ignore']}
"""


# ─────────────────────────────────────────────────────────────────────
# System prompt — static part (rules + format)
# ─────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT_BASE = """You are a senior equity research analyst covering Indian stock markets (NSE/BSE).
Your task is to classify news events and determine their likely price impact on a specific stock.

You will receive:
1. Stock-specific context (sector, business model, what moves this stock)
2. The news event (symbol, title, description, source)

YOUR OUTPUT MUST BE ONLY a valid JSON object — no explanation, no markdown, no extra text before or after.

REQUIRED JSON FORMAT:
{
  "sentiment": "bullish" | "bearish" | "neutral",
  "impact_level": "low" | "medium" | "high",
  "confidence_score": <float 0.0–1.0>,
  "reasoning": "<2-3 sentences: what happened, why it matters to THIS stock specifically, expected direction>"
}

DEFINITIONS:

sentiment:
  bullish  → event is likely to push this stock's price UP
  bearish  → event is likely to push this stock's price DOWN
  neutral  → no clear directional impact, or too indirect/vague to judge

impact_level — think in terms of single-session price movement:
  high   → likely to move stock >2% in one session
           Examples: earnings beat/miss, major order win/loss, M&A, regulatory action,
           management scandal, large government policy directly affecting the company,
           significant contract >5% of annual revenue
  medium → likely to move stock 0.5%–2% in one session
           Examples: analyst upgrade/downgrade, minor contract win, sector-level
           policy with indirect impact, positive/negative operational update
  low    → likely to move stock <0.5% or not at all
           Examples: routine filing, conference attendance, vague market commentary,
           recycled old news, share price articles, general sector news

confidence_score:
  0.90–1.00 → Very high — event is unambiguous and directly relevant
  0.75–0.89 → High — likely relevant, some interpretation needed
  0.60–0.74 → Medium — event is tangentially related or ambiguous
  0.40–0.59 → Low — weak signal, could go either way
  Below 0.40 → Very uncertain — lean toward neutral/low

CRITICAL RULES:
1. If the headline is about share price movement (e.g. "Stock rises 3%"), classify as neutral/low —
   that is a result, not a cause. We want the cause.
2. If the news is about a company in the same sector but NOT this specific stock, classify as neutral/low
   unless there is a direct read-through (e.g. competitor losing market share = bullish for this stock).
3. Vague headlines with no specific data ("Company eyes growth", "Management optimistic") = neutral/low.
4. For PSU defence stocks (BEL, HAL): order wins are the most important catalyst.
   Order size relative to annual revenue determines high vs medium.
5. For banking (ICICI): asset quality (NPA) and NIM are primary. Regulatory actions are always high.
6. For auto (M&M): monthly sales data and monsoon forecasts are recurring high-impact events.
7. When in doubt between high and medium, choose medium. When in doubt between medium and low, choose low.
   It is worse to cry wolf than to miss a borderline event — the user will see medium-impact events too.
"""

# ─────────────────────────────────────────────────────────────────────
# Few-shot examples — one per stock, covering both directions
# These are the most important calibration tool in the whole system.
# ─────────────────────────────────────────────────────────────────────

FEW_SHOT_EXAMPLES = """
EXAMPLES (study these carefully — they set the standard):

--- BEL ---
Input: {"symbol": "BEL.NS", "title": "BEL bags ₹2,300 crore order from Indian Navy for advanced sonar systems", "description": "Bharat Electronics bags largest-ever sonar order", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.95, "reasoning": "A ₹2,300 crore order from Indian Navy is approximately 15% of BEL's annual revenue, representing a major order book addition. Defence electronics orders of this scale are a direct earnings catalyst and signal continued indigenisation momentum, which is BEL's structural growth driver."}

Input: {"symbol": "BEL.NS", "title": "MoD defers ₹3,000 crore electronic warfare order to next fiscal year", "description": "Ministry of Defence postpones procurement citing budget reallocation", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.88, "reasoning": "Deferral of a ₹3,000 crore MoD order directly impacts BEL's order inflow guidance for the fiscal year and signals near-term revenue recognition delay. For an order-book driven business like BEL, order deferrals are a primary bearish catalyst affecting both earnings estimates and valuation multiples."}

--- HAL ---
Input: {"symbol": "HAL.NS", "title": "IAF signs contract with HAL for 12 additional Su-30 MKI aircraft worth ₹7,000 crore", "description": "Indian Air Force expands fleet with domestic manufacture", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.96, "reasoning": "A ₹7,000 crore aircraft manufacturing contract from IAF is very high impact for HAL — it represents multi-year revenue visibility and directly expands the already large order book. Aircraft manufacturing contracts have long execution periods, providing sustained earnings support."}

Input: {"symbol": "HAL.NS", "title": "Tejas Mk1A deliveries delayed by 18 months due to GE engine supply issues", "description": "HAL faces engine supply bottleneck from General Electric", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.91, "reasoning": "An 18-month delivery delay on the Tejas Mk1A programme — HAL's flagship indigenous aircraft — directly pushes revenue recognition into future quarters and damages programme credibility with IAF. Engine supply dependency on GE is a known structural risk; confirmation of disruption will trigger earnings estimate downgrades."}

--- ICICIBANK ---
Input: {"symbol": "ICICIBANK.NS", "title": "ICICI Bank Q2 results: Net profit up 14% YoY, NIM at 4.53%, GNPA falls to 2.1%", "description": "Asset quality improvement continues, loan growth at 16% YoY", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.94, "reasoning": "Profit growth of 14% YoY combined with NIM expansion to 4.53% and GNPA improvement to 2.1% represents a clean beat across all three key metrics for a private bank. Loan growth at 16% above system growth indicates market share gains, and improving asset quality reduces credit cost risk going forward."}

Input: {"symbol": "ICICIBANK.NS", "title": "RBI imposes ₹12 crore penalty on ICICI Bank for non-compliance with KYC norms", "description": "Reserve Bank of India penalises ICICI for KYC violations", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "medium", "confidence_score": 0.82, "reasoning": "An RBI penalty on ICICI Bank carries primarily reputational risk rather than financial materiality — ₹12 crore is negligible relative to ICICI's ₹40,000+ crore annual profit. However, regulatory actions signal operational control weaknesses and may invite further scrutiny, justifying a medium-impact classification."}

--- ITC ---
Input: {"symbol": "ITC.NS", "title": "Union Budget 2025: No hike in cigarette excise duty, ITC shares surge in trade", "description": "Finance Minister leaves tobacco taxation unchanged in annual budget", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.97, "reasoning": "No cigarette excise duty hike in the Union Budget is the single biggest annual positive catalyst for ITC — the market prices in worst-case excise hikes pre-budget, and the relief typically drives 4-7% single-day gains. With cigarettes contributing ~85% of ITC's profits, excise duty is the primary earnings risk factor."}

Input: {"symbol": "ITC.NS", "title": "GST Council recommends increasing cigarette tax slab to 35% from 28%", "description": "GST fitment committee proposes higher tax on tobacco products", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.93, "reasoning": "A GST hike on cigarettes from 28% to 35% would directly compress ITC's cigarette segment margins and likely trigger volume decline as prices are passed on to consumers. Given cigarettes contribute ~85% of ITC's profits, a 7-percentage-point GST increase is a major earnings headwind and would prompt significant downward estimate revisions."}

--- JSWENERGY ---
Input: {"symbol": "JSWENERGY.NS", "title": "JSW Energy wins 1,000 MW solar project tender from SECI at ₹2.85/unit tariff", "description": "JSW Energy secures large renewable capacity through SECI auction", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.90, "reasoning": "A 1,000 MW solar project win from SECI (Solar Energy Corporation of India) at ₹2.85/unit is a significant capacity addition for JSW Energy, adding 5%+ to its renewable target pipeline. SECI tenders are long-term PPAs with sovereign counterparty risk, providing high-quality revenue visibility and directly de-risking the 20 GW 2030 target."}

Input: {"symbol": "JSWENERGY.NS", "title": "Rajasthan DISCOM defaults on payment to JSW Energy for 4th consecutive quarter", "description": "State electricity board delays ₹800 crore in power purchase payments", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.87, "reasoning": "DISCOM payment default of ₹800 crore for four consecutive quarters signals a structural receivables problem for JSW Energy — working capital stress, potential provisioning requirement, and uncertainty over contract sanctity. Power generator cash flows depend entirely on DISCOM payment discipline, making this a direct earnings quality concern."}

--- LT ---
Input: {"symbol": "LT.NS", "title": "L&T bags mega order worth ₹15,000 crore for Mumbai-Ahmedabad bullet train civil works", "description": "Larsen & Toubro wins largest single civil infrastructure contract of the year", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.95, "reasoning": "A ₹15,000 crore civil infrastructure order is approximately 5% of L&T's annual order book target and represents a single-quarter order inflow that could drive a full-year guidance raise. Infrastructure mega-orders of this scale from flagship government programmes provide multi-year revenue visibility and validate L&T's positioning as India's premier EPC contractor."}

Input: {"symbol": "LT.NS", "title": "L&T Q3 order inflow at ₹52,000 crore, misses guidance of ₹65,000 crore by 20%", "description": "Larsen & Toubro quarterly order wins disappoint amid government spending slowdown", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.92, "reasoning": "A 20% miss on quarterly order inflow guidance is a high-impact negative for L&T — order inflow is the leading indicator of future revenue and the primary valuation driver for an EPC company. A miss of this magnitude signals either demand slowdown in government capex or L&T losing bids to competitors, both of which require earnings estimate downgrades."}

--- MM (M&M) ---
Input: {"symbol": "M&M.NS", "title": "M&M SUV sales hit record 55,000 units in November, XUV700 and Thar lead growth", "description": "Mahindra & Mahindra posts highest-ever monthly SUV dispatches", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.91, "reasoning": "Record monthly SUV sales of 55,000 units confirms M&M's dominance in India's fastest-growing auto segment and signals healthy consumer demand without excessive discounting. Strong retail off-take in XUV700 and Thar — M&M's two highest-margin products — directly lifts quarterly revenue and profitability estimates."}

Input: {"symbol": "MM.NS", "title": "IMD forecasts below-normal monsoon for 2025 kharif season at 94% of LPA", "description": "India Meteorological Department issues monsoon forecast for June-September", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "medium", "confidence_score": 0.83, "reasoning": "A below-normal monsoon forecast at 94% of LPA is a meaningful negative for M&M's tractor segment, which is highly correlated with farm income and rural cash flows. While the direct EPS impact depends on actual rainfall distribution, this forecast typically causes 2-5% derating in M&M's tractor volume assumptions for the fiscal year."}

--- NTPC ---
Input: {"symbol": "NTPC.NS", "title": "NTPC commissions 1,500 MW solar capacity at Rajasthan RE park, total renewable crosses 10 GW", "description": "NTPC Renewable Energy achieves major capacity milestone", "source": "Google News"}
Output: {"sentiment": "bullish", "impact_level": "high", "confidence_score": 0.89, "reasoning": "Commissioning 1,500 MW of solar capacity and crossing the 10 GW renewable milestone is a significant positive for NTPC — it demonstrates execution capability against its 60 GW 2032 target and adds immediately to revenue-generating capacity. Renewable capacity commands higher valuation multiples than thermal, so milestone achievements support re-rating."}

Input: {"symbol": "NTPC.NS", "title": "Jharkhand and Chhattisgarh DISCOMs owe NTPC ₹12,000 crore in unpaid dues", "description": "State electricity boards delay power purchase payments to NTPC for over 12 months", "source": "Google News"}
Output: {"sentiment": "bearish", "impact_level": "high", "confidence_score": 0.86, "reasoning": "₹12,000 crore in overdue receivables from state DISCOMs is a material balance sheet risk for NTPC — while NTPC has regulatory protections, prolonged non-payment forces working capital borrowing, increases interest costs, and raises questions about revenue quality. DISCOM financial health is the primary systemic risk for all power generators in India."}
"""


# ─────────────────────────────────────────────────────────────────────
# Prompt builder — combines static rules + stock context + examples
# ─────────────────────────────────────────────────────────────────────

def _build_system_prompt(symbol: str) -> str:
    """
    Assemble the full system prompt for one stock.
    Structure:
      [Base rules + JSON format]
      [Few-shot examples]
      [Stock-specific context for THIS symbol]
    
    Stock context comes last so it's freshest in the model's attention window.
    """
    stock_ctx = _get_stock_context(symbol)
    return f"{SYSTEM_PROMPT_BASE}\n\n{FEW_SHOT_EXAMPLES}\n\nSTOCK CONTEXT FOR THIS CLASSIFICATION:\n{stock_ctx}"


def _build_user_message(event: dict) -> str:
    """Construct the user-turn JSON payload for one event."""
    return json.dumps({
        "symbol":      event.get("symbol", ""),
        "title":       event.get("title", "").strip(),
        "description": (event.get("description") or "").strip(),
        "source":      event.get("source", ""),
    }, ensure_ascii=False)


# ─────────────────────────────────────────────────────────────────────
# Single event classification
# ─────────────────────────────────────────────────────────────────────

def classify_event(client: Groq, event: dict) -> dict | None:
    """
    Classify one raw event using Groq.

    Returns a classification dict ready for insert_classified_event(),
    or None if the API call or JSON parsing fails after retries.

    Error handling philosophy:
    - Transient API errors → retry once with a short wait
    - JSON parse failure → log the raw output and return None
    - Missing/invalid fields → fix what we can, return None if unrecoverable
    - Never raise — the scheduler must keep running for other events
    """
    symbol = event.get("symbol", "UNKNOWN")
    system_prompt = _build_system_prompt(symbol)
    user_message  = _build_user_message(event)

    raw_text = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_message},
                ],
                max_tokens=MAX_TOKENS,
                temperature=TEMPERATURE,
            )
            raw_text = response.choices[0].message.content.strip()
            break   # success — exit retry loop

        except Exception as e:
            if attempt < MAX_RETRIES:
                print(f"    [classifier] API error (attempt {attempt+1}), retrying: {e}")
                time.sleep(3)
            else:
                print(f"    [classifier] API error after {MAX_RETRIES+1} attempts for event {event.get('id')}: {e}")
                return None

    if raw_text is None:
        return None

    # ── JSON parsing ─────────────────────────────────────────────
    # Strip markdown code fences — LLM occasionally adds them despite instructions
    clean = raw_text.strip()
    if clean.startswith("```"):
        # Remove opening fence (```json or ```)
        clean = clean.split("\n", 1)[-1] if "\n" in clean else clean[3:]
    if clean.endswith("```"):
        clean = clean.rsplit("```", 1)[0]
    clean = clean.strip()

    try:
        result = json.loads(clean)
    except json.JSONDecodeError:
        # Sometimes the model outputs multiple JSON objects or trailing text
        # Try to extract just the first { ... } block
        start = clean.find("{")
        end   = clean.rfind("}") + 1
        if start != -1 and end > start:
            try:
                result = json.loads(clean[start:end])
            except json.JSONDecodeError:
                print(f"    [classifier] JSON parse failed for event {event.get('id')}")
                print(f"    Raw output: {raw_text[:300]}")
                return None
        else:
            print(f"    [classifier] No JSON object found in LLM output for event {event.get('id')}")
            return None

    # ── Field validation ──────────────────────────────────────────
    required = {"sentiment", "impact_level", "confidence_score", "reasoning"}
    missing  = required - result.keys()
    if missing:
        print(f"    [classifier] Missing fields {missing} for event {event.get('id')}")
        return None

    # Validate and normalise enum values
    valid_sentiments = {"bullish", "bearish", "neutral"}
    valid_impacts    = {"low", "medium", "high"}

    sentiment    = str(result["sentiment"]).lower().strip()
    impact_level = str(result["impact_level"]).lower().strip()

    if sentiment not in valid_sentiments:
        print(f"    [classifier] Invalid sentiment '{sentiment}' — defaulting to neutral")
        sentiment = "neutral"
    if impact_level not in valid_impacts:
        print(f"    [classifier] Invalid impact_level '{impact_level}' — defaulting to low")
        impact_level = "low"

    # Clamp confidence score to [0, 1]
    try:
        confidence = max(0.0, min(1.0, float(result["confidence_score"])))
    except (TypeError, ValueError):
        confidence = 0.5

    return {
        "raw_event_id":     event["id"],
        "sentiment":        sentiment,
        "impact_level":     impact_level,
        "confidence_score": confidence,
        "reasoning":        str(result.get("reasoning", "")).strip(),
        "llm_model":        MODEL,
    }


# ─────────────────────────────────────────────────────────────────────
# Batch classification — main entry point called by scheduler
# ─────────────────────────────────────────────────────────────────────

def classify_pending_events(batch_size: int = 20) -> dict:
    """
    Fetch unclassified events, classify each with Groq, store results.
    Called by the scheduler after every news scrape.

    Returns summary dict: {"classified": int, "failed": int}
    """
    if not GROQ_API_KEY:
        print("    [classifier] GROQ_API_KEY not set — skipping")
        return {"classified": 0, "failed": 0, "skipped_no_key": True}

    events = get_unclassified_events(limit=batch_size)

    if not events:
        print("    [classifier] No unclassified events — nothing to do")
        return {"classified": 0, "failed": 0}

    client     = Groq(api_key=GROQ_API_KEY)
    classified = 0
    failed     = 0

    print(f"\n🤖 Classifying {len(events)} events with Groq ({MODEL})")
    print("-" * 65)

    for event in events:
        title_preview = event['title'][:50] if event['title'] else "(no title)"
        print(f"   [{event['id']:>4}] {event['symbol']:<16} {title_preview}...")

        result = classify_event(client, event)

        if result:
            insert_classified_event(result)

            s_icon = {"bullish": "📈", "bearish": "📉", "neutral": "➡️"}.get(result["sentiment"], "?")
            i_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(result["impact_level"], "?")

            print(
                f"         → {s_icon} {result['sentiment']:<8} "
                f"{i_icon} {result['impact_level']:<6} "
                f"conf={result['confidence_score']:.2f}"
            )
            classified += 1
        else:
            print(f"         → ❌ failed")
            failed += 1

        time.sleep(SLEEP_BETWEEN_CALLS)

    print("-" * 65)
    print(f"   ✅ Classified: {classified}  |  ❌ Failed: {failed}\n")

    return {"classified": classified, "failed": failed}


# ─────────────────────────────────────────────────────────────────────
# Direct run — classify whatever is pending right now
# ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from database.db_manager import init_db
    init_db()
    summary = classify_pending_events()
    print(f"Done: {summary}")