"""Local demo CLI for the exploratory next-check price-drop model.

WARNING: the default artifact (models/next_check_price_drop_exploratory.joblib,
Dec 11) was trained on positives later shown to be parser artefacts
(33/34 fake). It is kept runnable for local experimentation ONLY and is
not a valid predictor: do not present its probabilities as predictions,
do not wire it into the app. For a listing_id it prints the model's
probability of a >=10% drop by the next recorded check (<=3 days).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import joblib
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.train_next_check import FEATURES, build_dataset

DEFAULT_DB = ROOT / "data/processed/catalog_expanded_run14.sqlite"
DEFAULT_MODEL = ROOT / "models/next_check_price_drop_exploratory.joblib"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("listing_ids", nargs="*", help="Listing IDs to score (default: --top only).")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--top", type=int, default=10, help="Show this many highest-probability listings.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print("WARNING: exploratory artifact trained on parser-artefact positives "
          "(invalidated by audit). Local experimentation only.", file=sys.stderr)
    model = joblib.load(args.model)
    cols = list(getattr(model, "feature_names_in_", FEATURES))
    _labeled, _labels, dataset = build_dataset(Path(args.db))
    latest = (
        dataset.sort_values(["listing_id", "baseline_date_utc"], kind="mergesort")
        .groupby("listing_id", sort=False)
        .tail(1)
    )
    latest = latest.loc[latest["log_price"].notna()].copy()
    if args.listing_ids:
        latest = latest.loc[latest["listing_id"].isin(args.listing_ids)]
        missing = set(args.listing_ids) - set(latest["listing_id"])
        for lid in sorted(missing):
            print(f"{lid}: no valid latest price record in DB")
    if latest.empty:
        return 1
    proba = model.predict_proba(latest[cols])
    classes = list(model.classes_)
    latest["prob_drop_next_check"] = proba[:, classes.index(1)]
    show = latest.sort_values("prob_drop_next_check", ascending=False).head(args.top)
    print(show[["listing_id", "baseline_date_utc", "retailer_id", "category", "prob_drop_next_check"]]
          .to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
