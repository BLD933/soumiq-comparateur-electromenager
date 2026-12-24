"""Stable in-process result shapes for matching and price predictions."""

from typing import Literal, NamedTuple


class MatchResult(NamedTuple):
    same_product_probability: float
    same_product: bool


class PricePrediction(NamedTuple):
    drop_probability: float | None
    prediction_status: Literal["available", "unknown"]
    as_of_utc: str
    horizon_days: int = 15
