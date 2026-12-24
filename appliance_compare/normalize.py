"""Deterministic normalization for retailer listing fields."""

from __future__ import annotations

import re
import unicodedata
from typing import Any


_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w]+", re.UNICODE)
_CAPACITY_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*(kg|g|ml|l|litres?|liters?|lt)\b", re.IGNORECASE)


def normalize_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.casefold().replace("_", " ")
    text = _PUNCT_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text or None


def normalize_reference(value: str | None) -> str | None:
    text = normalize_text(value)
    if text is None:
        return None
    return text.replace(" ", "")


def normalize_energy_class(value: str | None) -> str | None:
    """Preserve '+' distinctions (A vs A+ vs A++) that normalize_text erases."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = _SPACE_RE.sub("", text.casefold())
    return text or None


def normalize_capacity(value: str | None) -> float | None:
    if value is None:
        return None
    matches = list(_CAPACITY_RE.finditer(str(value)))
    if len(matches) != 1:
        return None
    match = matches[0]
    amount = float(match.group(1).replace(",", "."))
    if amount <= 0:
        return None
    # Base units: kg for mass, litres for volume. Never compare across categories.
    return amount / 1000 if match.group(2).casefold() in {"g", "ml"} else amount


def normalize_listing(raw_listing: dict[str, Any]) -> dict[str, Any]:
    """Normalize known fields while preserving missing values as None."""
    result = dict(raw_listing)
    result["brand"] = normalize_text(raw_listing.get("brand"))
    result["model_reference"] = normalize_reference(
        raw_listing.get("model_reference", raw_listing.get("model"))
    )
    result["category"] = normalize_text(raw_listing.get("category"))
    result["title"] = normalize_text(raw_listing.get("title"))
    result["capacity"] = normalize_capacity(raw_listing.get("capacity"))
    result["energy_class"] = normalize_energy_class(raw_listing.get("energy_class"))
    return result
