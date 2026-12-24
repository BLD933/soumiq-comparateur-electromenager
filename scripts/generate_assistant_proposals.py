#!/usr/bin/env python3
"""Generate deterministic assistant proposals for appliance matching review pairs.

Reads candidate pairs and scoped listings from
``data/processed/collection_scaling_review2/`` and applies a fixed, ordered set
of metadata rules to propose a review label for every pair.

Outputs (new files only, inputs are read-only):
    data/processed/assistant_proposals_batch2.csv
    data/processed/assistant_proposals_batch2_summary.json

These are ASSISTANT PROPOSALS produced by deterministic rules. They are NOT
human-confirmed labels: ``reviewer`` and ``review_status`` are left blank, no
``canonical_group_id`` is assigned, and they MUST NOT be used for training or
evaluation.
"""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from pathlib import Path

# Resolve paths relative to the project root (parent of this script's directory).
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REVIEW_DIR = PROJECT_ROOT / "data" / "processed" / "collection_scaling_review2"
CANDIDATES_PATH = REVIEW_DIR / "review_candidates.csv"
SCOPED_LISTINGS_PATH = REVIEW_DIR / "scoped_listings.csv"
OUTPUT_CSV_PATH = PROJECT_ROOT / "data" / "processed" / "assistant_proposals_batch2.csv"
OUTPUT_SUMMARY_PATH = PROJECT_ROOT / "data" / "processed" / "assistant_proposals_batch2_summary.json"

OUTPUT_FIELDNAMES = [
    "listing_id_a",
    "listing_id_b",
    "blocking_brand",
    "blocking_category",
    "tfidf_cosine",
    "reference_equal",
    "variant_review_flags",
    "review_bucket",
    "label",
    "variant_mismatch",
    "canonical_group_id",
    "reviewer",
    "review_status",
    "review_notes",
    "assistant_proposal",
    "assistant_notes",
]

# Rule precedence (first match wins). Rules are documented in TASKS.md.
RULE_CAPACITY_CONFLICT = "same reference but conflicting capacity"
RULE_VARIANT_RISK = "variant_risk bucket - manual review needed"
RULE_EXACT_REFERENCE = "exact normalized reference match across retailers"
RULE_DIFFERENT_REF_OR_BRAND = "different reference/brand"
RULE_NO_MATCH = "no deterministic rule matched - manual review needed"

POSITIVE = "positive"
NEGATIVE = "negative"
UNCERTAIN = "uncertain"


def load_scoped_listings(path: Path) -> dict[str, dict[str, str]]:
    """Index scoped listings by listing_id, keeping fields needed for rules."""
    listings: dict[str, dict[str, str]] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            listings[row["listing_id"]] = {
                "normalized_brand": row.get("normalized_brand", "") or "",
                "prepared_category": row.get("prepared_category", "") or "",
                "prepared_reference": row.get("prepared_reference", "") or "",
                "prepared_capacity": row.get("prepared_capacity", "") or "",
                "capacity_unit": row.get("capacity_unit", "") or "",
            }
    return listings


def classify(row: dict[str, str], listings: dict[str, dict[str, str]]) -> tuple[str, str, str]:
    """Return (label, variant_mismatch, assistant_notes) for one candidate pair.

    Precedence:
      1. same reference + both capacities known + different capacity  -> uncertain
      2. variant_risk review bucket                                  -> uncertain
      3. same reference + brand + category across retailers           -> positive
      4. different reference or brand                                -> negative
      5. nothing matched                                             -> uncertain (fallback)
    """
    listing_a = listings[row["listing_id_a"]]
    listing_b = listings[row["listing_id_b"]]

    ref_a = row.get("prepared_reference_a", "") or listing_a["prepared_reference"]
    ref_b = row.get("prepared_reference_b", "") or listing_b["prepared_reference"]
    ref_same = bool(ref_a) and ref_a == ref_b

    cap_a = row.get("prepared_capacity_a", "") or listing_a["prepared_capacity"]
    cap_b = row.get("prepared_capacity_b", "") or listing_b["prepared_capacity"]
    cap_conflict = ref_same and bool(cap_a) and bool(cap_b) and cap_a != cap_b

    brand_a = listing_a["normalized_brand"]
    brand_b = listing_b["normalized_brand"]
    brand_same = bool(brand_a) and brand_a == brand_b

    cat_a = listing_a["prepared_category"]
    cat_b = listing_b["prepared_category"]
    cat_same = bool(cat_a) and cat_a == cat_b

    if cap_conflict:
        return UNCERTAIN, "true", RULE_CAPACITY_CONFLICT
    if row.get("review_bucket") == "variant_risk":
        return UNCERTAIN, "", RULE_VARIANT_RISK
    if ref_same and brand_same and cat_same:
        return POSITIVE, "false", RULE_EXACT_REFERENCE
    if (not ref_same) or (not brand_same):
        return NEGATIVE, "false", RULE_DIFFERENT_REF_OR_BRAND
    return UNCERTAIN, "", RULE_NO_MATCH


def main() -> None:
    if OUTPUT_CSV_PATH.exists():
        raise FileExistsError(f"refusing to overwrite existing file: {OUTPUT_CSV_PATH}")
    if OUTPUT_SUMMARY_PATH.exists():
        raise FileExistsError(f"refusing to overwrite existing file: {OUTPUT_SUMMARY_PATH}")

    listings = load_scoped_listings(SCOPED_LISTINGS_PATH)

    label_counts: Counter[str] = Counter()
    bucket_counts: Counter[str] = Counter()
    label_bucket_counts: Counter[tuple[str, str]] = Counter()
    mismatch_true = 0
    no_match = 0

    with CANDIDATES_PATH.open(newline="", encoding="utf-8") as src, \
            OUTPUT_CSV_PATH.open("w", newline="", encoding="utf-8") as dst:
        reader = csv.DictReader(src)
        writer = csv.DictWriter(dst, fieldnames=OUTPUT_FIELDNAMES)
        writer.writeheader()
        for row in reader:
            label, mismatch, notes = classify(row, listings)
            if label == UNCERTAIN and notes == RULE_NO_MATCH:
                no_match += 1
            if mismatch == "true":
                mismatch_true += 1

            writer.writerow({
                "listing_id_a": row["listing_id_a"],
                "listing_id_b": row["listing_id_b"],
                "blocking_brand": row.get("blocking_brand", ""),
                "blocking_category": row.get("blocking_category", ""),
                "tfidf_cosine": row.get("tfidf_cosine", ""),
                "reference_equal": row.get("reference_equal", ""),
                "variant_review_flags": row.get("variant_review_flags", ""),
                "review_bucket": row.get("review_bucket", ""),
                "label": label,
                "variant_mismatch": mismatch,
                "canonical_group_id": "",
                "reviewer": "",
                "review_status": "",
                "review_notes": "",
                "assistant_proposal": "true",
                "assistant_notes": notes,
            })

            label_counts[label] += 1
            bucket_counts[row.get("review_bucket", "")] += 1
            label_bucket_counts[(label, row.get("review_bucket", ""))] += 1

    label_and_bucket = {
        label: {bucket: label_bucket_counts[(label, bucket)] for bucket in sorted(bucket_counts)
                if label_bucket_counts[(label, bucket)] > 0}
        for label in (POSITIVE, NEGATIVE, UNCERTAIN)
    }

    summary = {
        "assistant_proposals": True,
        "human_confirmed": False,
        "notice": (
            "These rows are assistant proposals generated by deterministic rules "
            "in scripts/generate_assistant_proposals.py. They are NOT "
            "human-confirmed labels (gold data): reviewer and review_status are "
            "left blank on every row, and no canonical_group_id is assigned. "
            "They CANNOT be used for training or evaluation."
        ),
        "inputs": {
            "candidates": str(CANDIDATES_PATH),
            "scoped_listings": str(SCOPED_LISTINGS_PATH),
        },
        "outputs": {
            "proposals_csv": str(OUTPUT_CSV_PATH),
            "summary_json": str(OUTPUT_SUMMARY_PATH),
        },
        "total_pairs": sum(label_counts.values()),
        "proposals_by_label": {label: int(label_counts[label]) for label in (POSITIVE, NEGATIVE, UNCERTAIN)},
        "proposals_by_bucket": {bucket: int(count) for bucket, count in sorted(bucket_counts.items())},
        "proposals_by_label_and_bucket": label_and_bucket,
        "variant_mismatch_true": int(mismatch_true),
        "rules_applied": [
            "1. same prepared_reference with both prepared_capacity known and differing -> label=uncertain, variant_mismatch=true, "
            "assistant_notes='same reference but conflicting capacity'",
            "2. review_bucket == variant_risk -> label=uncertain, assistant_notes='variant_risk bucket - manual review needed'",
            "3. same prepared_reference AND same normalized_brand AND same prepared_category -> label=positive, "
            "variant_mismatch=false, assistant_notes='exact normalized reference match across retailers'",
            "4. different prepared_reference OR different normalized_brand -> label=negative, variant_mismatch=false, "
            "assistant_notes='different reference/brand'",
            "5. no rule matched -> label=uncertain, assistant_notes='no deterministic rule matched - manual review needed'",
        ],
        "reviewer_filled": False,
        "review_status_confirmed": False,
        "canonical_group_id_assigned": False,
        "no_rule_matched_rows": int(no_match),
    }

    with OUTPUT_SUMMARY_PATH.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    print(f"wrote {OUTPUT_CSV_PATH} ({summary['total_pairs']} rows)")
    print(f"wrote {OUTPUT_SUMMARY_PATH}")
    print("proposals_by_label:", dict(summary["proposals_by_label"]))


if __name__ == "__main__":
    main()
