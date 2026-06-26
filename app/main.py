"""
app/main.py — Stock Sage FastAPI backend
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import base64
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware

from app.models import PortfolioAnalyseRequest
from database.db_manager import get_connection, init_db

app = FastAPI(title="Stock Sage", version="1.0.0")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.on_event("startup")
def startup():
    init_db()

# ── HTML ────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
def serve_index():
    html_path = os.path.join(os.path.dirname(__file__), "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()

# ── Function 1 APIs ─────────────────────────────────────────────
@app.get("/api/events")
def get_events():
    sql = """
        SELECT r.symbol, r.title, r.url, r.source, r.published_at,
               c.sentiment, c.impact_level, c.confidence_score,
               c.reasoning, c.classified_at
        FROM   classified_events c
        JOIN   raw_events r ON r.id = c.raw_event_id
        ORDER  BY c.classified_at DESC LIMIT 30
    """
    try:
        with get_connection() as conn:
            rows = conn.execute(sql).fetchall()
        return {"events": [dict(r) for r in rows]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/watchlist/prices")
def get_watchlist_prices():
    sql = """
        SELECT p.symbol, p.price, p.day_change_pct, p.fetched_at
        FROM   price_snapshots p
        INNER JOIN (
            SELECT symbol, MAX(fetched_at) AS latest
            FROM   price_snapshots GROUP BY symbol
        ) l ON p.symbol = l.symbol AND p.fetched_at = l.latest
        ORDER BY p.symbol
    """
    try:
        with get_connection() as conn:
            rows = conn.execute(sql).fetchall()
        return {"prices": [dict(r) for r in rows]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/intraday/{symbol}")
def get_intraday(symbol: str):
    """
    Fetch today's intraday price data for a symbol.
    Returns OHLC data at 5-minute intervals from market open to now.
    Used to render the intraday chart in the left panel.
    """
    import warnings
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    import yfinance as yf

    try:
        ticker = yf.Ticker(symbol)
        hist   = ticker.history(period="1d", interval="5m")

        if hist.empty:
            return {"symbol": symbol, "data": [], "error": "No intraday data"}

        data = []
        for ts, row in hist.iterrows():
            # Convert timestamp to ISO string, strip timezone
            t = ts.strftime("%H:%M") if hasattr(ts, 'strftime') else str(ts)
            data.append({
                "time":  t,
                "open":  round(float(row["Open"]),  2),
                "high":  round(float(row["High"]),  2),
                "low":   round(float(row["Low"]),   2),
                "close": round(float(row["Close"]), 2),
            })

        prev_close = None
        try:
            prev_close = round(float(ticker.fast_info.previous_close), 2)
        except Exception:
            pass

        return {
            "symbol":     symbol,
            "prev_close": prev_close,
            "data":       data,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/price-alerts")
def get_price_alerts():
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT symbol, direction, change_pct, price, sent_at FROM price_alerts_sent ORDER BY sent_at DESC LIMIT 10"
            ).fetchall()
        return {"alerts": [dict(r) for r in rows]}
    except Exception:
        return {"alerts": []}

# ── Function 2 APIs ─────────────────────────────────────────────
@app.post("/api/portfolio/upload")
async def upload_portfolio_image(file: UploadFile = File(...)):
    from app.portfolio.extractor import extract_holdings_from_image

    allowed = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
    if file.content_type not in allowed:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file.content_type}")

    image_bytes  = await file.read()
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")

    try:
        holdings = extract_holdings_from_image(image_base64, file.content_type)
        return {"holdings": holdings, "source": "image"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Extraction failed: {str(e)}")

@app.post("/api/portfolio/analyse")
def analyse_portfolio(request: PortfolioAnalyseRequest):
    from app.portfolio.metrics import compute_all_metrics

    if not request.holdings:
        raise HTTPException(status_code=400, detail="Holdings list cannot be empty.")
    if not (10 <= request.age <= 100):
        raise HTTPException(status_code=400, detail="Age must be between 10 and 100.")
    try:
        return compute_all_metrics(request.holdings, request.age)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")