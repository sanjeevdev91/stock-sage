"""Request models for the portfolio API."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class Holding(BaseModel):
    symbol: str
    qty: float = Field(gt=0)
    avg_cost: float = Field(gt=0)

    @field_validator("symbol")
    @classmethod
    def normalise(cls, v: str) -> str:
        v = v.strip().upper()
        for suffix in (".NS", ".BO"):
            if v.endswith(suffix):
                v = v[: -len(suffix)]
        if not v:
            raise ValueError("symbol is required")
        return v


class OtherAssets(BaseModel):
    debt: float = Field(default=0, ge=0)
    gold: float = Field(default=0, ge=0)
    cash: float = Field(default=0, ge=0)


class AnalyseRequest(BaseModel):
    holdings: list[Holding] = Field(min_length=1, max_length=100)
    age: int = Field(ge=10, le=100)
    other_assets: OtherAssets = OtherAssets()
    lookback: str = Field(default="1y", pattern="^(6mo|1y|2y|3y|5y)$")
    save: bool = True
