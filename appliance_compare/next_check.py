"""Next-recorded-day price-drop labels for a single merchant listing.

Independent of the original 15-day market-minimum labels in
``appliance_compare/labels.py``, which is deliberately left untouched.
"""

from __future__ import annotations

from fractions import Fraction
from math import isfinite
from numbers import Real
from typing import Any

import pandas as pd

NEXT_CHECK_RULE_VERSION = "listing_next_check_10pct_3d_v1"

ALLOWED_AVAILABILITY = {"available", "unavailable", "unknown", "collection_failed"}
_REQUIRED_COLUMNS = (
    "listing_id",
    "observed_at_utc",
    "price_mad_cents",
    "availability_status",
    "promotion_flag",
)
_OUTPUT_COLUMNS = (
    "listing_id",
    "baseline_date_utc",
    "next_check_date_utc",
    "baseline_price_cents",
    "next_price_cents",
    "gap_days",
    "label",
    "baseline_status",
    "next_check_status",
    "rule_version",
)


def _frame(value: Any) -> pd.DataFrame:
    frame = value.copy() if isinstance(value, pd.DataFrame) else pd.DataFrame(value)
    missing = [name for name in _REQUIRED_COLUMNS if name not in frame.columns]
    if missing:
        raise ValueError(f"observations missing columns: {missing}")
    statuses = frame["availability_status"]
    if statuses.isna().any():
        raise ValueError("availability_status contains missing values")
    invalid = [status for status in sorted(set(statuses.tolist())) if status not in ALLOWED_AVAILABILITY]
    if invalid:
        raise ValueError(f"invalid availability status: {invalid}")
    return frame


def _valid_price(value: Any) -> bool:
    """Positive integer MAD cents only, mirroring labels.py price semantics."""
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    if not isfinite(value) or value != int(value):
        return False
    return abs(int(value)) == int(value) and int(value) != 0


def _parse_dates(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    observed = pd.to_datetime(frame["observed_at_utc"], utc=True, errors="coerce", format="ISO8601")
    if observed.isna().any():
        raise ValueError("observations contains invalid observed_at_utc")
    frame["_observed"] = observed
    if "collected_at_utc" in frame.columns:
        collected = pd.to_datetime(frame["collected_at_utc"], utc=True, errors="coerce", format="ISO8601")
        frame["_collected"] = collected.fillna(frame["_observed"])
    else:
        frame["_collected"] = frame["_observed"]
    if "observation_id" in frame.columns:
        frame["_obs_id"] = frame["observation_id"].astype("string").fillna("")
    else:
        frame["_obs_id"] = ""
    frame["_day"] = frame["_observed"].dt.normalize()
    return frame


def _latest_daily_records(frame: pd.DataFrame) -> pd.DataFrame:
    """Collapse to the latest record per (listing_id, UTC calendar date).

    Tie-breaking: observed_at_utc DESC, then collected_at_utc DESC, then
    observation_id DESC.
    """
    frame = _parse_dates(frame)
    frame = frame.sort_values(
        ["listing_id", "_day", "_observed", "_collected", "_obs_id"],
        kind="mergesort",
    )
    return frame.drop_duplicates(["listing_id", "_day"], keep="last")


def _empty_result() -> pd.DataFrame:
    return pd.DataFrame({name: pd.Series(dtype=object) for name in _OUTPUT_COLUMNS})


def build_next_check_labels(
    observations: Any,
    max_gap_days: int = 3,
    drop_fraction: float = 0.90,
) -> pd.DataFrame:
    """Build next-recorded-day price-drop labels.

    One output row per listing/day baseline record, including baselines with no
    subsequent check. A baseline is valid only when its status is
    ``available`` with a positive integer price in MAD cents; the same holds
    for the next check.

    Only the immediately subsequent recorded daily check for the same listing
    is used; nothing is skipped or imputed. A missing, unavailable,
    unknown, collection_failed, invalid, or farther-than-``max_gap_days``
    next check yields a NULL label (``pd.NA``), never 0.

    The drop test uses exact rational arithmetic:
    ``label == 1`` iff ``next_price * denominator <= baseline_price * numerator``
    where the fraction is derived from ``drop_fraction`` (default 0.90).
    """
    if isinstance(max_gap_days, bool) or not isinstance(max_gap_days, int) or max_gap_days < 1:
        raise ValueError("max_gap_days must be an integer greater than or equal to 1")
    try:
        fraction = Fraction(str(drop_fraction))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"drop_fraction must be a real number, got {drop_fraction!r}") from exc
    if not (0 < fraction <= 1):
        raise ValueError("drop_fraction must be in the interval (0, 1]")

    frame = _frame(observations)
    if frame.empty:
        return _empty_result()

    latest = _latest_daily_records(frame)
    latest = latest.sort_values(["listing_id", "_day"], kind="mergesort").reset_index(drop=True)

    grouped = latest.groupby("listing_id", sort=False)
    next_day = grouped["_day"].shift(-1)
    next_price = grouped["price_mad_cents"].shift(-1)
    next_status = grouped["availability_status"].shift(-1)

    numerator = fraction.numerator
    denominator = fraction.denominator

    rows: list[dict[str, Any]] = []
    for position in range(len(latest)):
        row = latest.iloc[position]
        listing_id = row["listing_id"]
        day = row["_day"]
        baseline_price = row["price_mad_cents"]
        baseline_status = row["availability_status"]

        baseline_valid = baseline_status == "available" and _valid_price(baseline_price)

        candidate_day = next_day.iloc[position]
        candidate_price = next_price.iloc[position]
        candidate_status = next_status.iloc[position]

        label = pd.NA
        gap_days = pd.NA
        if pd.notna(candidate_day):
            gap_days = (candidate_day - day).days
            comparable = (
                baseline_valid
                and candidate_status == "available"
                and _valid_price(candidate_price)
                and gap_days in range(1, max_gap_days + 1)
            )
            if comparable:
                left = int(candidate_price) * denominator
                right = int(baseline_price) * numerator
                label = 1 if min(left, right) == left else 0

        rows.append(
            {
                "listing_id": str(listing_id),
                "baseline_date_utc": day.date().isoformat(),
                "next_check_date_utc": (
                    candidate_day.date().isoformat() if pd.notna(candidate_day) else pd.NA
                ),
                "baseline_price_cents": (
                    int(baseline_price) if _valid_price(baseline_price) else pd.NA
                ),
                "next_price_cents": (
                    int(candidate_price) if _valid_price(candidate_price) else pd.NA
                ),
                "gap_days": gap_days,
                "label": label,
                "baseline_status": baseline_status,
                "next_check_status": (
                    candidate_status if pd.notna(candidate_status) else pd.NA
                ),
                "rule_version": NEXT_CHECK_RULE_VERSION,
            }
        )

    return pd.DataFrame(rows, columns=list(_OUTPUT_COLUMNS))
