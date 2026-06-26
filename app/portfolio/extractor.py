"""
app/portfolio/extractor.py
---------------------------
Extracts stock holdings from a broker screenshot using Groq vision.

Why Groq vision over Tesseract OCR:
- Broker UIs vary wildly (Zerodha, Groww, Angel, Upstox all look different)
- Traditional OCR requires a separate parsing/regex layer per broker
- Groq vision understands table structure semantically — one prompt works for all
- Returns structured JSON directly, no post-processing needed

Supported broker formats (tested):
- Zerodha Kite (Instrument / Qty / Avg cost / LTP / Invested)
- Should work for any tabular holdings view
"""

import json
from groq import Groq
from config import GROQ_API_KEY

# Groq's vision-capable model
VISION_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"

EXTRACTION_PROMPT = """You are a financial data extraction assistant.

The image shows a stock portfolio holdings table from an Indian stock broker app.
The table may have columns like: Instrument/Stock, Qty/Quantity, Avg Cost/Buy Price, LTP/Current Price, Invested/Value.

Extract ALL stock holdings from this table and return ONLY a valid JSON array.
No explanation, no markdown, no extra text — just the JSON array.

Rules:
1. symbol: use the instrument name exactly as shown, WITHOUT any .NS suffix (I will add it)
2. qty: the quantity/number of shares (numeric, no commas)
3. avg_cost: the average buy price per share (numeric, no commas, no ₹ symbol)
4. If a column is missing or unclear, make your best guess from context
5. Skip any row that is clearly a total/summary row, not an individual stock

Required output format:
[
  {"symbol": "RELIANCE", "qty": 10, "avg_cost": 2800.00},
  {"symbol": "HDFCBANK", "qty": 20, "avg_cost": 1650.00}
]

Extract every stock row visible in the image now:"""


def extract_holdings_from_image(
    image_base64: str,
    content_type: str = "image/png"
) -> list[dict]:
    """
    Send broker screenshot to Groq vision model.
    Returns list of dicts: [{symbol, qty, avg_cost}, ...]

    Raises ValueError if extraction fails or returns no holdings.
    """
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY not set in .env")

    client = Groq(api_key=GROQ_API_KEY)

    response = client.chat.completions.create(
        model=VISION_MODEL,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type":      "image_url",
                        "image_url": {
                            "url": f"data:{content_type};base64,{image_base64}"
                        }
                    },
                    {
                        "type": "text",
                        "text": EXTRACTION_PROMPT
                    }
                ]
            }
        ],
        max_tokens=1000,
        temperature=0.1,
    )

    raw = response.choices[0].message.content.strip()

    # Strip markdown fences if present
    clean = raw
    if clean.startswith("```"):
        clean = clean.split("\n", 1)[-1] if "\n" in clean else clean[3:]
    if clean.endswith("```"):
        clean = clean.rsplit("```", 1)[0]
    clean = clean.strip()

    # Parse JSON
    try:
        holdings = json.loads(clean)
    except json.JSONDecodeError:
        # Try to find array within response
        start = clean.find("[")
        end   = clean.rfind("]") + 1
        if start != -1 and end > start:
            holdings = json.loads(clean[start:end])
        else:
            raise ValueError(f"Could not parse holdings JSON from response: {raw[:300]}")

    if not isinstance(holdings, list) or len(holdings) == 0:
        raise ValueError("No holdings found in image")

    # Validate and normalise each holding
    cleaned = []
    for h in holdings:
        if not isinstance(h, dict):
            continue
        symbol   = str(h.get("symbol", "")).strip().upper()
        qty      = float(h.get("qty", 0))
        avg_cost = float(h.get("avg_cost", 0))

        if not symbol or qty <= 0 or avg_cost <= 0:
            continue

        # Add .NS suffix — extractor prompt removes it to avoid confusion
        if not symbol.endswith(".NS") and not symbol.endswith(".BO"):
            symbol += ".NS"

        cleaned.append({
            "symbol":   symbol,
            "qty":      qty,
            "avg_cost": avg_cost,
        })

    if not cleaned:
        raise ValueError("All extracted holdings were invalid — check image quality")

    return cleaned