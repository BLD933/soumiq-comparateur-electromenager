"""Leakage-safe daily market-minimum construction and price labels."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from math import isfinite
from numbers import Real
from typing import Any

import pandas as pd

LABEL_RULE_VERSION = "market_minimum_10pct_15d_v1"
ALLOWED_AVAILABILITY = {"available", "unavailable", "unknown", "collection_failed"}
_OBSERVATION_COLUMNS = {"listing_id", "observed_at_utc", "price_mad_cents", "availability_status", "promotion_flag"}


def _frame(value: Any) -> pd.DataFrame:
    frame = value.copy() if isinstance(value, pd.DataFrame) else pd.DataFrame(value)
    missing = _OBSERVATION_COLUMNS - set(frame.columns)
    if missing:
        raise ValueError(f"observations missing columns: {sorted(missing)}")
    invalid = set(frame["availability_status"].dropna()) - ALLOWED_AVAILABILITY
    if invalid or frame["availability_status"].isna().any():
        raise ValueError(f"invalid availability status: {sorted(invalid)}")
    return frame


def _dates(values: Any, field: str) -> pd.Series:
    parsed = pd.to_datetime(values, utc=True, errors="coerce", format="ISO8601")
    if parsed.isna().any():
        raise ValueError(f"{field} contains invalid UTC timestamps")
    return parsed.dt.normalize()


def _selected_map(selected_listing_ids: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    if not isinstance(selected_listing_ids, Mapping) or not selected_listing_ids:
        raise ValueError("selected_listing_ids must map canonical product IDs to listing IDs")
    result: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for product_id, listing_ids in selected_listing_ids.items():
        if isinstance(listing_ids, (str, bytes)):
            raise ValueError(f"{product_id}: listing IDs must be a sequence, not a string")
        values = list(listing_ids)
        if not values or len(values) != len(set(values)):
            raise ValueError(f"{product_id}: selected listings must be nonempty and unique")
        for listing_id in values:
            owner = seen.setdefault(str(listing_id), str(product_id))
            if owner != str(product_id):
                raise ValueError(f"listing {listing_id} selected for multiple canonical products")
        result[str(product_id)] = [str(listing_id) for listing_id in values]
    return result


def _latest_daily_records(observations: pd.DataFrame) -> dict[tuple[str, date], dict[str, Any]]:
    frame = observations.copy()
    frame["_observed"] = pd.to_datetime(frame["observed_at_utc"], utc=True, errors="coerce", format="ISO8601")
    if frame["_observed"].isna().any():
        raise ValueError("observations contains invalid observed_at_utc")
    frame["_day"] = frame["_observed"].dt.normalize()
    frame = frame.sort_values(["listing_id", "_observed"], kind="stable")
    latest = frame.drop_duplicates(["listing_id", "_day"], keep="last")
    return {(str(row["listing_id"]), row["_day"].date()): row for row in latest.to_dict(orient="records")}


def build_daily_minimum(
    observations: Any,
    selected_listing_ids: Mapping[str, Sequence[str]],
    start_utc: str,
    end_utc: str,
) -> pd.DataFrame:
    """Aggregate fixed selected listings into complete daily market minima.

    A day is complete only when every selected listing has a latest daily record
    with status ``available`` or ``unavailable`` and valid price semantics.
    """
    frame = _frame(observations)
    selected = _selected_map(selected_listing_ids)
    start = pd.to_datetime(start_utc, utc=True, errors="coerce")
    end = pd.to_datetime(end_utc, utc=True, errors="coerce")
    if pd.isna(start) or pd.isna(end):
        raise ValueError("start_utc and end_utc must be valid UTC timestamps")
    start = start.normalize()
    end = end.normalize()
    if end < start:
        raise ValueError("end_utc precedes start_utc")
    records = _latest_daily_records(frame)
    rows: list[dict[str, Any]] = []
    for product_id, listing_ids in selected.items():
        for day in pd.date_range(start, end, freq="D", tz="UTC"):
            available_prices: list[int] = []
            missing_ids: list[str] = []
            failed_ids: list[str] = []
            unknown_ids: list[str] = []
            promotions: list[int | None] = []
            complete = True
            for listing_id in listing_ids:
                record = records.get((listing_id, day.date()))
                if record is None:
                    complete = False
                    missing_ids.append(listing_id)
                    continue
                status = record["availability_status"]
                price = record["price_mad_cents"]
                if status == "available":
                    if isinstance(price, bool) or not isinstance(price, Real) or not isfinite(price) or price <= 0 or price != int(price):
                        complete = False
                    else:
                        available_prices.append(int(price))
                elif status == "unavailable":
                    if pd.notna(price):
                        complete = False
                else:
                    complete = False
                    (failed_ids if status == "collection_failed" else unknown_ids).append(listing_id)
                promotion = record.get("promotion_flag")
                promotions.append(int(promotion) if pd.notna(promotion) and promotion in (0, 1) else None)
            valid_minimum = min(available_prices) if complete and available_prices else None
            valid_maximum = max(available_prices) if complete and available_prices else None
            known_promotion = None
            if complete and any(value == 1 for value in promotions):
                known_promotion = 1
            elif complete and all(value == 0 for value in promotions):
                known_promotion = 0
            rows.append({
                "canonical_product_id": product_id,
                "date_utc": day.strftime("%Y-%m-%d"),
                "complete_coverage": bool(complete),
                "expected_store_count": len(listing_ids),
                "available_store_count": len(available_prices) if complete else None,
                "minimum_price_cents": valid_minimum,
                "maximum_price_cents": valid_maximum,
                "price_spread_cents": (valid_maximum - valid_minimum) if valid_minimum is not None else None,
                "promotion_flag": known_promotion,
                "missing_listing_ids": ";".join(missing_ids),
                "failed_listing_ids": ";".join(failed_ids),
                "unknown_listing_ids": ";".join(unknown_ids),
            })
    return pd.DataFrame(rows)


def build_price_labels(daily_minimum: Any, horizon_days: int = 15) -> pd.DataFrame:
    """Build positive, negative, or unknown labels without imputing outcomes."""
    if horizon_days != 15:
        raise ValueError("project target horizon is fixed at 15 days")
    frame = daily_minimum.copy() if isinstance(daily_minimum, pd.DataFrame) else pd.DataFrame(daily_minimum)
    required = {"canonical_product_id", "date_utc", "complete_coverage", "minimum_price_cents"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"daily_minimum missing columns: {sorted(missing)}")
    frame = frame.copy()
    frame["_date"] = _dates(frame["date_utc"], "date_utc")
    if frame.duplicated(["canonical_product_id", "_date"]).any():
        raise ValueError("daily_minimum has duplicate product/date rows")
    lookup = {(str(row["canonical_product_id"]), row["_date"]): row for row in frame.to_dict(orient="records")}
    rows: list[dict[str, Any]] = []
    for product_id, group in frame.groupby("canonical_product_id", sort=True):
        for row in group.sort_values("_date").to_dict(orient="records"):
            baseline = pd.Timestamp(row["_date"])
            price = row["minimum_price_cents"]
            reference = int(price) if row["complete_coverage"] and pd.notna(price) and price > 0 else None
            valid_future: list[tuple[pd.Timestamp, int]] = []
            for offset in range(1, horizon_days + 1):
                future = lookup.get((str(product_id), baseline + pd.Timedelta(offset, unit="D")))
                if future is None:
                    continue
                future_price = future["minimum_price_cents"]
                if future["complete_coverage"] and pd.notna(future_price) and future_price > 0:
                    valid_future.append((baseline + pd.Timedelta(offset, unit="D"), int(future_price)))
            qualifying = next((day for day, future_price in valid_future if reference is not None and future_price * 10 <= reference * 9), None)
            if reference is None:
                label = None
            elif qualifying is not None:
                label = 1
            elif len(valid_future) == horizon_days:
                label = 0
            else:
                label = None
            rows.append({
                "canonical_product_id": product_id,
                "baseline_date_utc": baseline.strftime("%Y-%m-%d"),
                "reference_price_cents": reference,
                "minimum_future_price_cents": min((price for _, price in valid_future), default=None),
                "qualifying_date_utc": qualifying.strftime("%Y-%m-%d") if qualifying is not None else None,
                "coverage_days": len(valid_future),
                "expected_days": horizon_days,
                "label": label,
                "rule_version": LABEL_RULE_VERSION,
            })
    return pd.DataFrame(rows)
