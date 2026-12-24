"""Read-only row-level export of exploratory same-listing next-check labels.

Opens the SQLite database read-only (--mode=ro), loads price_observations,
labels them with appliance_compare.next_check.build_next_check_labels
(default max_gap_days=3, drop_fraction=0.90), left-joins stable listings
metadata when those fields exist, and writes exactly labels.csv and
summary.json into a new output directory. Unknown labels stay empty in the
CSV, never 0. This is listing-level exploratory data, not the original
15-day market-minimum target; no canonical identity is inferred or matched.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.next_check import NEXT_CHECK_RULE_VERSION, build_next_check_labels

OBSERVATION_COLUMNS = (
    "observation_id",
    "listing_id",
    "observed_at_utc",
    "price_mad_cents",
    "availability_status",
    "promotion_flag",
    "collected_at_utc",
)
REQUIRED_OBSERVATION_COLUMNS = (
    "listing_id",
    "observed_at_utc",
    "price_mad_cents",
    "availability_status",
    "promotion_flag",
)
LISTING_METADATA_COLUMNS = ("retailer_id", "product_url", "raw_title", "raw_category")


def _to_datetime(value: object) -> datetime | None:
    """Parse an ISO-8601 UTC timestamp; return None if unparseable.

    build_next_check_labels calls pd.to_datetime without a format, which
    infers one format from the first value and coerces mixed fractional-
    second timestamps to NaT. Handing it datetime objects preserves the
    exact recorded times (including tie-breaking) without touching it.
    """
    if value is None or (isinstance(value, float) and value != value):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export read-only exploratory same-listing next-check labels "
            "(>=10% drop, max gap 3 days) to labels.csv and summary.json."
        )
    )
    parser.add_argument("--db", required=True, help="Source SQLite database (opened read-only).")
    parser.add_argument(
        "--output-dir",
        required=True,
        help="New directory receiving exactly labels.csv and summary.json.",
    )
    return parser.parse_args(argv)


def connect_read_only(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)


def table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()]


def load_observations(con: sqlite3.Connection) -> pd.DataFrame:
    available = set(table_columns(con, "price_observations"))
    columns = [name for name in OBSERVATION_COLUMNS if name in available]
    missing = [name for name in REQUIRED_OBSERVATION_COLUMNS if name not in columns]
    if missing:
        raise ValueError(f"price_observations is missing columns: {missing}")
    return pd.read_sql_query(f"SELECT {', '.join(columns)} FROM price_observations", con)


def load_listing_metadata(con: sqlite3.Connection) -> pd.DataFrame | None:
    available = set(table_columns(con, "listings"))
    if "listing_id" not in available:
        return None
    columns = ["listing_id"] + [name for name in LISTING_METADATA_COLUMNS if name in available]
    if len(columns) == 1:
        return None
    frame = pd.read_sql_query(f"SELECT {', '.join(columns)} FROM listings", con)
    return frame.drop_duplicates("listing_id", keep="first")


def build_summary(labels: pd.DataFrame, db_path: Path, metadata_columns: list[str]) -> dict:
    labeled = labels["label"].notna()
    positive = labels["label"] == 1
    negative = labels["label"] == 0
    unknown = labels["label"].isna()

    # Comparable baseline = valid available baseline with a next recorded
    # check; unknown among those (unavailable/invalid next or gap > 3d).
    comparable_baseline = (
        labels["baseline_status"].eq("available")
        & labels["baseline_price_cents"].notna()
        & labels["next_check_date_utc"].notna()
    )
    comparable_baseline_unknown = int((comparable_baseline & unknown).sum())

    gap_distribution = {
        str(int(gap)): int(count)
        for gap, count in sorted(labels.loc[labeled, "gap_days"].value_counts().items())
    }

    def distinct(mask: pd.Series) -> int:
        return int(labels.loc[mask, "listing_id"].nunique())

    labeled_per_listing = labels.loc[labeled].groupby("listing_id").size()
    dates = pd.concat(
        [labels["baseline_date_utc"], labels["next_check_date_utc"]], ignore_index=True
    ).dropna()

    return {
        "rule_version": NEXT_CHECK_RULE_VERSION,
        "database_path": str(db_path.resolve()),
        "parameters": {"max_gap_days": 3, "drop_fraction": 0.90},
        "scope": (
            "Listing-level exploratory next-check labels only; not the "
            "original 15-day market-minimum target."
        ),
        "total_output_rows": int(len(labels)),
        "labeled_positive_count": int(positive.sum()),
        "labeled_negative_count": int(negative.sum()),
        "unknown_rows": int(unknown.sum()),
        "comparable_baseline_unknown_count": comparable_baseline_unknown,
        "gap_distribution_days_labeled": gap_distribution,
        "distinct_listings": {
            "overall": int(labels["listing_id"].nunique()),
            "positive": distinct(positive),
            "negative": distinct(negative),
            "unknown": distinct(unknown),
        },
        "listings_with_positives": distinct(positive),
        "max_labeled_pairs_per_listing": int(labeled_per_listing.max()) if len(labeled_per_listing) else 0,
        "date_range": {
            "min_utc": str(dates.min()) if len(dates) else None,
            "max_utc": str(dates.max()) if len(dates) else None,
        },
        "listings_metadata_columns": metadata_columns,
        "limitations": [
            "Listing-level exploratory data only, not the original 15-day "
            "market-minimum target: same merchant listing, consecutive "
            "recorded checks only, no cross-retailer market minima.",
            "No canonical identity is inferred or matched; listings metadata "
            "(retailer_id, product_url, raw_title, raw_category), when "
            "present, is joined as recorded stable listing fields only.",
            "Only available -> available pairs with valid positive "
            "integer-cent prices and gap <= 3 calendar days are labeled; "
            "missing, invalid, unavailable, unknown, collection_failed, "
            "or gap > 3 days yield unknown (empty in CSV), never negative.",
            "One row per latest daily record per listing/day "
            "(build_next_check_labels collapse), including baselines with "
            "no subsequent check.",
            "Read-only export of one database snapshot spanning only a few "
            "dates; supports no price-drop model, probability, threshold, "
            "or buy/wait recommendation.",
            "Prices are used exactly as recorded in MAD cents; no tax, "
            "shipping, promotion, or currency normalization is applied.",
        ],
    }


def export_labels(db_path: Path, output_dir: Path) -> dict:
    if output_dir.exists():
        raise FileExistsError(f"output directory already exists: {output_dir}")
    with connect_read_only(db_path) as con:
        observations = load_observations(con)
        metadata = load_listing_metadata(con)

    for column in ("observed_at_utc", "collected_at_utc"):
        if column in observations.columns:
            observations[column] = observations[column].map(_to_datetime)

    labels = build_next_check_labels(observations, max_gap_days=3, drop_fraction=0.90)
    metadata_columns: list[str] = []
    if metadata is not None:
        metadata_columns = [name for name in metadata.columns if name != "listing_id"]
        labels = labels.merge(metadata, on="listing_id", how="left", validate="many_to_one")

    labels = labels.sort_values(
        ["listing_id", "baseline_date_utc"], kind="mergesort"
    ).reset_index(drop=True)
    summary = build_summary(labels, db_path, metadata_columns)

    output_dir.mkdir(parents=True, exist_ok=False)
    labels.to_csv(output_dir / "labels.csv", index=False)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    output_dir = Path(args.output_dir)
    if output_dir.exists():
        print(f"error: output directory already exists: {output_dir}", file=sys.stderr)
        return 1
    try:
        summary = export_labels(Path(args.db), output_dir)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"wrote {summary['total_output_rows']} rows "
        f"(positive={summary['labeled_positive_count']}, "
        f"negative={summary['labeled_negative_count']}, "
        f"unknown={summary['unknown_rows']}) to {output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
