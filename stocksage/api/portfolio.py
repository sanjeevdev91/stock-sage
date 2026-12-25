"""Function 2 — portfolio import, risk analysis, AI explanation and PDF report."""

from __future__ import annotations

import re
import threading
import uuid
from collections import OrderedDict
from datetime import date

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from stocksage import llm
from stocksage.market import mutual_funds, symbols
from stocksage.portfolio import engine, importer, insights, report_pdf
from stocksage.portfolio.models import AnalyseRequest

router = APIRouter(prefix="/portfolio", tags=["portfolio"])

MAX_UPLOAD = 10 * 1024 * 1024
CHART_KEYS = ("chart-perf", "chart-dd", "chart-sector")

# The last few analyses stay in memory so the AI summary and the PDF can be
# produced without the browser posting the whole result back.
_cache: OrderedDict[str, dict] = OrderedDict()
_lock = threading.Lock()


def _remember(result: dict) -> str:
    aid = uuid.uuid4().hex[:12]
    with _lock:
        _cache[aid] = {"analysis": result, "insights": None}
        while len(_cache) > 8:
            _cache.popitem(last=False)
    return aid


def _recall(aid: str) -> dict:
    with _lock:
        item = _cache.get(aid)
    if not item:
        raise HTTPException(410, "This analysis has expired — run it again.")
    return item


@router.get("/search")
def search(q: str, limit: int = 10):
    """Stocks and mutual funds for the holdings editor (funds from AMFI's daily list)."""
    q = q.strip()
    if not q:
        return []
    limit = max(2, min(limit, 20))
    stocks = symbols.search(q, limit=limit) if not mutual_funds.is_fund(q) else []
    funds = mutual_funds.search(q, limit=limit) if len(q) >= 3 else []
    # A query that names a fund ("... fund", "direct", "growth") lists funds first.
    fund_first = bool(re.search(r"(?i)\b(fund|mf|direct|growth|idcw|index|flexi|elss|liquid)\b", q)) or not stocks
    half = limit // 2
    picked = (funds[:half] + stocks + funds[half:]) if fund_first else (stocks[:half] + funds + stocks[half:])
    return [{**r, "kind": r.get("kind") or "stock"} for r in picked][:limit]


@router.get("")
def get_portfolio():
    return engine.saved_portfolio()


@router.put("")
def save_portfolio(req: AnalyseRequest):
    engine.save_portfolio(req)
    return engine.saved_portfolio()


@router.post("/import")
async def import_file(file: UploadFile = File(...)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "The file is empty.")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 10 MB.")
    try:
        rows = await run_in_threadpool(importer.from_file, data, file.filename or "upload", file.content_type)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except llm.LLMError as e:
        raise HTTPException(503, f"The AI reader is unavailable right now: {e}") from e
    return {"holdings": rows, "unmatched": [r for r in rows if r.get("matched") in (None, "none")]}


@router.post("/analyse")
def analyse(req: AnalyseRequest):
    try:
        result = engine.analyse(req)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"id": _remember(result), **result}


@router.post("/{aid}/insights")
def ai_insights(aid: str):
    item = _recall(aid)
    if item["insights"]:
        return item["insights"]
    try:
        item["insights"] = insights.explain(item["analysis"])
    except llm.LLMError as e:
        raise HTTPException(503, f"AI summary unavailable right now: {e}") from e
    return item["insights"]


class ReportRequest(BaseModel):
    charts: dict[str, str] = Field(default_factory=dict)  # chart id → PNG data URL / base64


@router.post("/{aid}/report")
def pdf_report(aid: str, body: ReportRequest):
    item = _recall(aid)
    charts = {k: v.split(",", 1)[-1] for k, v in body.charts.items() if k in CHART_KEYS and v}
    pdf = report_pdf.generate(item["analysis"], charts, item["insights"])
    name = f"stocksage-portfolio-{date.today().isoformat()}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
