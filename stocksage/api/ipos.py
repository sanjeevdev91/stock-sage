"""IPO Analysis: the NSE IPO list, one IPO's details, and the apply / hold verdict."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from stocksage import background, llm
from stocksage.ipo import advisor, listing

router = APIRouter(prefix="/ipos", tags=["ipo"])


@router.get("")
def list_ipos():
    """Stored list at once; details and a refresh from NSE run in the background."""
    first = not listing.list_all()
    if first:
        listing.refresh_list()                 # first visit: the list itself is quick
        background.submit(listing.refresh, True)
    elif listing.is_stale():
        background.submit(listing.refresh)
    if any(advisor.gmp_stale(r) for r in listing.raw_all()):
        background.submit(advisor.refresh_gmp)  # grey-market premium, at most every 3 hours per IPO
    return {"items": listing.list_all(), "refreshing": first or listing.refreshing() or listing.is_stale(),
            "ai": llm.any_configured()}


@router.post("/refresh", status_code=202)
def refresh_ipos():
    background.submit(listing.refresh, True)
    return {"refreshing": True}


@router.get("/{symbol}")
def get_ipo(symbol: str):
    row = listing.get(symbol)
    if not row:
        raise HTTPException(404, "IPO not found")
    refreshing = []
    if advisor.gmp_stale(row):
        advisor.track_gmp_later(row["symbol"])
        refreshing.append("gmp")
    if listing.status(row) == "listed" and listing.listing_stale(row):
        background.submit(listing.refresh_listing_returns_once)
        refreshing.append("listing")
    return {**listing.public(row, full=True), "ai": llm.any_configured(), "refreshing": refreshing}


@router.post("/{symbol}/analyse", status_code=202)
def analyse_ipo(symbol: str):
    try:
        return advisor.start(symbol)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
