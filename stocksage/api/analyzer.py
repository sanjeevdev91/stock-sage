"""Function 3 — financial report analyzer (upload or ticker), run as background jobs."""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from stocksage.fundamentals import service

router = APIRouter(prefix="/analyses", tags=["analyzer"])

ALLOWED = (".pdf", ".xlsx", ".xls", ".csv")


class TickerRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)


@router.get("")
def list_analyses(limit: int = 30):
    return service.list_recent(min(limit, 100))


@router.post("/ticker", status_code=202)
def analyse_ticker(body: TickerRequest):
    try:
        return {"id": service.start_ticker(body.symbol)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/upload", status_code=202)
async def analyse_upload(file: UploadFile = File(...)):
    name = file.filename or "report"
    if not name.lower().endswith(ALLOWED):
        raise HTTPException(400, "Upload an annual report PDF, an Excel file or a CSV.")
    data = await file.read()
    if not data:
        raise HTTPException(400, "The file is empty.")
    try:
        return {"id": service.start_upload(data, name)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/{aid}")
def get_analysis(aid: int):
    row = service.get(aid)
    if not row:
        raise HTTPException(404, "Analysis not found")
    return row


@router.delete("/{aid}")
def delete_analysis(aid: int):
    if not service.delete(aid):
        raise HTTPException(404, "Analysis not found")
    return {"deleted": aid}
