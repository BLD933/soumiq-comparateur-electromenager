"""Point-in-time price features; no future observation enters a row."""

from __future__ import annotations

from typing import Any

import pandas as pd


_REQUIRED = {
    "canonical_product_id",
    "date_utc",
    "complete_coverage",
    "minimum_price_cents",
    "maximum_price_cents",
    "price_spread_cents",
    "available_store_count",
    "promotion_flag",
}


def build_price_features(daily_minimum: Any) -> pd.DataFrame:
    frame = daily_minimum.copy() if isinstance(daily_minimum, pd.DataFrame) else pd.DataFrame(daily_minimum)
    missing = _REQUIRED - set(frame.columns)
    if missing:
        raise ValueError(f"daily_minimum missing columns: {sorted(missing)}")
    frame = frame.copy()
    frame["date_utc"] = pd.to_datetime(frame["date_utc"], utc=True, errors="coerce")
    if frame["date_utc"].isna().any():
        raise ValueError("date_utc contains invalid UTC timestamps")
    if frame.duplicated(["canonical_product_id", "date_utc"]).any():
        raise ValueError("daily_minimum has duplicate product/date rows")
    frame = frame.sort_values(["canonical_product_id", "date_utc"], kind="stable")
    result: list[dict[str, Any]] = []
    for product_id, group in frame.groupby("canonical_product_id", sort=False):
        history: list[dict[str, Any]] = []
        for row in group.to_dict(orient="records"):
            date = pd.Timestamp(row["date_utc"])
            valid = bool(row["complete_coverage"]) and pd.notna(row["minimum_price_cents"]) and row["minimum_price_cents"] > 0
            price = int(row["minimum_price_cents"]) if valid else None
            prior_valid = [item for item in history if item["price"] is not None]
            prior_week = [item for item in prior_valid if item["date"] <= date - pd.Timedelta(days=7, unit="D")]
            last_change = None
            last_change_day = None
            for previous, current in zip(prior_valid, prior_valid[1:]):
                if previous["price"] != current["price"]:
                    last_change_day = current["date"]
            if price is not None and prior_valid:
                previous_price = prior_valid[-1]["price"]
                last_change = (price - previous_price) / previous_price
                if price != previous_price:
                    last_change_day = date
            prior_7d = [item for item in prior_valid if date - pd.Timedelta(days=7, unit="D") <= item["date"] < date]
            prior_baseline = prior_week[-1]["price"] if prior_week else None
            result.append({
                "canonical_product_id": product_id,
                "baseline_date_utc": date.strftime("%Y-%m-%d"),
                "current_minimum_price_cents": price,
                "current_maximum_price_cents": int(row["maximum_price_cents"]) if valid and pd.notna(row["maximum_price_cents"]) else None,
                "price_spread_cents": int(row["price_spread_cents"]) if valid and pd.notna(row["price_spread_cents"]) else None,
                "available_store_count": int(row["available_store_count"]) if valid and pd.notna(row["available_store_count"]) else None,
                "valid_observations_prior_7d": len(prior_7d),
                "change_from_prior_valid_price": last_change,
                "change_from_7d_prior_valid_price": ((price - prior_baseline) / prior_baseline) if price is not None and prior_baseline else None,
                "days_since_last_valid_change": ((date - last_change_day).days if price is not None and last_change_day is not None else None),
                "promotion_flag": row["promotion_flag"] if valid and pd.notna(row["promotion_flag"]) and row["promotion_flag"] in (0, 1) else None,
            })
            history.append({"date": date, "price": price})
    return pd.DataFrame(result)
