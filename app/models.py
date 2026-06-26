"""
app/models.py
-------------
Pydantic models for all API request/response validation.
FastAPI uses these to auto-validate incoming JSON and generate docs.

Why Pydantic here:
- Catches bad input (wrong types, missing fields) before it reaches metric code
- Auto-generates clear error messages back to the browser
- Documents the API contract clearly
"""

from pydantic import BaseModel, field_validator
from typing import Optional


class ManualHolding(BaseModel):
    """
    One stock holding — either from manual entry or image extraction.

    symbol:   NSE ticker with .NS suffix (e.g. RELIANCE.NS)
    qty:      number of shares held (must be > 0)
    avg_cost: average buy price per share in INR (must be > 0)
    """
    symbol:   str
    qty:      float
    avg_cost: float

    @field_validator("symbol")
    @classmethod
    def normalise_symbol(cls, v: str) -> str:
        """
        Ensure symbol always has .NS suffix.
        Groq extraction may return 'RELIANCE' — this fixes it silently.
        """
        v = v.strip().upper()
        if not v.endswith(".NS") and not v.endswith(".BO"):
            v = v + ".NS"
        return v

    @field_validator("qty")
    @classmethod
    def qty_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Quantity must be greater than 0")
        return v

    @field_validator("avg_cost")
    @classmethod
    def cost_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Average cost must be greater than 0")
        return v


class PortfolioAnalyseRequest(BaseModel):
    """
    Full request body for /api/portfolio/analyse.

    holdings: list of ManualHolding objects
    age:      investor age (10–100) — used for metric #4
    """
    holdings: list[ManualHolding]
    age:      int

    @field_validator("holdings")
    @classmethod
    def at_least_one_holding(cls, v):
        if len(v) == 0:
            raise ValueError("Portfolio must have at least one holding")
        return v