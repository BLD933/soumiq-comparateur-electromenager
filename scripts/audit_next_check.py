"""Read-only exploratory next-day price-drop audit for one merchant listing history.

Opens the SQLite database read-only, inspects ``price_observations``, keeps the
latest record per listing/day (deterministic ``observed_at_utc`` /
``collected_at_utc`` / ``observation_id`` tie-breaking), pairs each available
baseline with the immediately next recorded day for the same listing (never
skipping days), and classifies available-to-available pairs with an inclusive
10% price drop in integer cents.

Writes exactly ``summary.json`` and ``report.md`` into a new output directory.
Never writes to the database. This audit does not validate the assignment's
original 15-day market-minimum target.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import pandas as pd

OBSERVATION_COLUMNS = (
    "observation_id",
    "listing_id",
    "observed_at_utc",
    "price_mad_cents",
    "availability_status",
    "collected_at_utc",
)

AVAILABLE = "available"
THRESHOLD_PCT = 10
MAX_GAP_DAYS = 3
STATUS_INSUFFICIENT = "exploratory_insufficient_for_modeling"
STATUS_SUPPORTED = "exploratory_supported_not_original_15d"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only exploratory audit of same-listing next recorded daily "
            "checks (>=10% lower, max gap 3 calendar days)."
        )
    )
    parser.add_argument(
        "--db",
        required=True,
        help="Path to the source SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        help="New directory receiving exactly summary.json and report.md.",
    )
    return parser.parse_args(argv)


def to_utc_date(value: object) -> date | None:
    """Parse an ISO-8601 UTC timestamp into a date; never infer timezones."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def connect_read_only(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def load_observations(con: sqlite3.Connection) -> pd.DataFrame:
    columns = ", ".join(OBSERVATION_COLUMNS)
    query = f"SELECT {columns} FROM price_observations"
    df = pd.read_sql_query(query, con)
    for column in OBSERVATION_COLUMNS:
        if column not in df.columns:
            raise ValueError(f"price_observations is missing column: {column}")
    return df


def prepare_daily_latest(df: pd.DataFrame) -> pd.DataFrame:
    """Latest record per listing/day with deterministic tie-breaking."""
    work = df.copy()
    work["obs_date"] = work["observed_at_utc"].map(to_utc_date)
    work = work.dropna(subset=["obs_date"]).copy()

    price = pd.to_numeric(work["price_mad_cents"], errors="coerce")
    work["price_cents"] = price.where(
        price.notna() & (price % 1 == 0) & (price > 0)
    ).astype("Int64")

    work["observed_at_utc"] = work["observed_at_utc"].astype(str)
    work["collected_at_utc"] = work["collected_at_utc"].astype(str)
    work["observation_id"] = work["observation_id"].astype(str)

    work = work.sort_values(
        ["listing_id", "obs_date", "observed_at_utc", "collected_at_utc", "observation_id"],
        kind="mergesort",
    )
    daily = work.drop_duplicates(["listing_id", "obs_date"], keep="last").copy()
    daily = daily.sort_values(["listing_id", "obs_date"], kind="mergesort").reset_index(drop=True)
    return daily


def add_next_check(daily: pd.DataFrame) -> pd.DataFrame:
    """Attach the immediately next recorded day per listing (no skipping)."""
    daily["next_date"] = daily.groupby("listing_id")["obs_date"].shift(-1)
    daily["next_status"] = daily.groupby("listing_id")["availability_status"].shift(-1)
    daily["next_price_cents"] = daily.groupby("listing_id")["price_cents"].shift(-1)
    obs_ts = pd.to_datetime(daily["obs_date"].astype(str))
    next_ts = pd.to_datetime(daily["next_date"].astype(str))
    daily["gap_days"] = (next_ts - obs_ts).dt.days
    return daily


def audit(daily: pd.DataFrame) -> dict:
    baseline_mask = (
        (daily["availability_status"] == AVAILABLE)
        & daily["price_cents"].notna()
        & daily["next_date"].notna()
    )
    next_valid = daily["next_status"].eq(AVAILABLE) & daily["next_price_cents"].notna()
    comparable_mask = baseline_mask & next_valid & (daily["gap_days"] <= MAX_GAP_DAYS)

    baseline = daily[baseline_mask]
    comparable = daily[comparable_mask].copy()

    base_price = comparable["price_cents"].astype("int64")
    next_price = comparable["next_price_cents"].astype("int64")
    positive_mask = next_price * 100 <= base_price * 90  # inclusive 10% drop

    positive = comparable[positive_mask]
    negative = comparable[~positive_mask]

    unknown = daily[baseline_mask & ~comparable_mask]
    unknown_reasons: Counter[str] = Counter()
    for _, row in unknown.iterrows():
        gap = row["gap_days"]
        if pd.isna(gap):
            unknown_reasons["no_next_recorded_day"] += 1
        elif gap > MAX_GAP_DAYS:
            unknown_reasons["gap_greater_than_3_days"] += 1
        else:
            unknown_reasons["next_not_available_or_invalid"] += 1

    listings = daily["listing_id"]
    listings_ge2_dates = int(
        daily.groupby("listing_id")["obs_date"].nunique().ge(2).sum()
    )
    valid_available = daily[
        (daily["availability_status"] == AVAILABLE) & daily["price_cents"].notna()
    ]
    listings_ge2_valid_available = int(
        valid_available.groupby("listing_id").size().ge(2).sum()
    )

    gap_distribution = {
        str(int(gap)): int(count)
        for gap, count in sorted(comparable["gap_days"].value_counts().items())
    }

    comparable_count = int(len(comparable))
    positive_count = int(len(positive))
    negative_count = int(len(negative))
    unknown_count = int(len(unknown))

    if (
        comparable_count < 100
        or positive_count < 20
        or negative_count < 20
    ):
        status = STATUS_INSUFFICIENT
    else:
        status = STATUS_SUPPORTED

    return {
        "baseline_rows": int(len(baseline)),
        "comparable_next_check_rows": comparable_count,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "unknown_count": unknown_count,
        "unknown_reasons": dict(unknown_reasons),
        "gap_distribution": gap_distribution,
        "listings_ge2_observed_dates": listings_ge2_dates,
        "listings_ge2_valid_available_prices": listings_ge2_valid_available,
        "status": status,
    }


def build_summary(
    db_path: Path,
    raw: pd.DataFrame,
    daily: pd.DataFrame,
    result: dict,
) -> dict:
    obs_dates = raw["obs_date"].dropna() if "obs_date" in raw.columns else pd.Series(dtype=object)
    return {
        "database_path": str(db_path.resolve()),
        "audit_kind": "exploratory_next_check_available_to_available",
        "threshold": {
            "percent": THRESHOLD_PCT,
            "rule_integer_cents": "next_price_cents * 100 <= baseline_price_cents * 90",
            "inclusive": True,
        },
        "max_gap_days": MAX_GAP_DAYS,
        "counts": {
            "observation_rows": int(len(raw)),
            "distinct_listings": int(raw["listing_id"].nunique()),
            "distinct_dates": int(obs_dates.nunique()) if len(obs_dates) else 0,
            "daily_latest_rows": int(len(daily)),
        },
        "listings": {
            "with_ge2_observed_dates": result["listings_ge2_observed_dates"],
            "with_ge2_valid_available_prices": result[
                "listings_ge2_valid_available_prices"
            ],
        },
        "classification": {
            "baseline_rows": result["baseline_rows"],
            "comparable_next_check_rows": result["comparable_next_check_rows"],
            "positive_count": result["positive_count"],
            "negative_count": result["negative_count"],
            "unknown_count": result["unknown_count"],
            "unknown_reasons": result["unknown_reasons"],
        },
        "gap_distribution_days": result["gap_distribution"],
        "date_range": {
            "min_utc": str(obs_dates.min()) if len(obs_dates) else None,
            "max_utc": str(obs_dates.max()) if len(obs_dates) else None,
        },
        "status": result["status"],
        "status_rule": (
            "exploratory_insufficient_for_modeling if fewer than 100 comparable "
            "pairs OR fewer than 20 positives OR fewer than 20 negatives; "
            "otherwise exploratory_supported_not_original_15d"
        ),
        "limitations": [
            "Read-only audit of one database snapshot; no writes to the database.",
            "Same merchant listing only; not cross-retailer market minima.",
            "Pairs connect consecutive recorded dates only; no day is skipped and "
            "no missing day is imputed.",
            "Only available -> available pairs with valid integer-cent prices are "
            "comparable; missing, invalid, unavailable, unknown, collection_failed, "
            "or gap > 3 calendar days are unknown, never negative.",
            "The observation span covers only a few distinct dates (see date_range); "
            "several consecutive listings are separated by gaps above the 3-day maximum.",
            "This is an exploratory next-check audit. It does not validate the "
            "assignment's original 15-day market-minimum target and supports no "
            "price-drop model, probability, threshold, or buy/wait recommendation.",
            "Prices are used exactly as recorded in MAD cents; no tax, shipping, "
            "promotion or currency normalization is applied.",
        ],
    }


def render_report(summary: dict) -> str:
    c = summary["counts"]
    cl = summary["classification"]
    gap = summary["gap_distribution_days"] or {"note": "no comparable pairs"}
    dr = summary["date_range"]
    lines = [
        "# Next-Day Price-Drop Audit (Exploratory)",
        "",
        "## Scope",
        "- Database: `" + summary["database_path"] + "`",
        "- Table: `price_observations` (opened read-only, only SELECT)",
        "- Kind: same merchant listing, baseline -> immediately next recorded day",
        "",
        "## Counts",
        f"- Observation rows: {c['observation_rows']}",
        f"- Distinct listings: {c['distinct_listings']}",
        f"- Distinct dates: {c['distinct_dates']}",
        f"- Daily latest rows (latest per listing/day): {c['daily_latest_rows']}",
        f"- Listings with >= 2 observed dates: {summary['listings']['with_ge2_observed_dates']}",
        f"- Listings with >= 2 valid available prices: {summary['listings']['with_ge2_valid_available_prices']}",
        "",
        "## Classification",
        f"- Baseline rows (available, valid price, has a next recorded day): {cl['baseline_rows']}",
        f"- Comparable next-check rows (available -> available, gap <= 3 days): {cl['comparable_next_check_rows']}",
        f"- Positive (drop >= 10%, inclusive): {cl['positive_count']}",
        f"- Negative (drop < 10%): {cl['negative_count']}",
        f"- Unknown (not comparable): {cl['unknown_count']}",
        "",
        "### Unknown reasons",
    ]
    for reason, count in (cl["unknown_reasons"] or {}).items():
        lines.append(f"- {reason}: {count}")
    if not cl["unknown_reasons"]:
        lines.append("- none")
    lines.extend(
        [
            "",
            "### Gap distribution (comparable pairs, calendar days)",
            "",
            "| gap_days | rows |",
            "|----------|------|",
        ]
    )
    for key in sorted(gap, key=lambda k: int(k) if k.isdigit() else k):
        if key == "note":
            lines.append(f"| - | {gap[key]} |")
        else:
            lines.append(f"| {key} | {gap[key]} |")
    lines.extend(
        [
            "",
            "## Date range (observed_at_utc)",
            f"- Min: {dr['min_utc']}",
            f"- Max: {dr['max_utc']}",
            "",
            "## Rule",
            f"- Threshold: {summary['threshold']['percent']}% lower, inclusive.",
            "- Integer cents: `next_price_cents * 100 <= baseline_price_cents * 90`.",
            f"- Maximum gap between consecutive recorded dates: {summary['max_gap_days']} days.",
            "- Missing/invalid/unavailable/unknown/collection_failed or gap > 3 days: unknown, never negative.",
            "",
            "## Status",
            f"- `{summary['status']}`",
            f"- Rule: {summary['status_rule']}",
            "",
            "## Limitations",
        ]
    )
    for limitation in summary["limitations"]:
        lines.append(f"- {limitation}")
    lines.extend(
        [
            "",
            "This audit does not validate the assignment's original 15-day "
            "market-minimum target.",
            "",
        ]
    )
    return "\n".join(lines)


def write_outputs(output_dir: Path, summary: dict, report: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "report.md").write_text(report, encoding="utf-8")


def run_audit(db_path: Path, output_dir: Path) -> dict:
    with connect_read_only(db_path) as con:
        raw = load_observations(con)
    raw["obs_date"] = raw["observed_at_utc"].map(to_utc_date)
    daily = prepare_daily_latest(raw)
    daily = add_next_check(daily)
    result = audit(daily)
    summary = build_summary(db_path, raw, daily, result)
    report = render_report(summary)
    return summary, report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    db_path = Path(args.db)
    output_dir = Path(args.output_dir)
    summary, report = run_audit(db_path, output_dir)
    write_outputs(output_dir, summary, report)
    print(
        "audit_next_check: status={status} comparable={comparable} "
        "positive={positive} negative={negative} unknown={unknown} "
        "output={output}".format(
            status=summary["status"],
            comparable=summary["classification"]["comparable_next_check_rows"],
            positive=summary["classification"]["positive_count"],
            negative=summary["classification"]["negative_count"],
            unknown=summary["classification"]["unknown_count"],
            output=output_dir,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
