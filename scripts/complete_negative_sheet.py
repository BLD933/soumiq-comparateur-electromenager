"""Complete the matching negative sheet with ASSISTANT determinations.

Reads data/processed/matching_review_needed_20261211/negative_reviewer_sheet.csv
(207 assistant hard negatives from split_paires.csv) and fills, per pair:
label=0 (already present), variant_mismatch from audit_matching.comparison()
evidence flags on the frozen overlap snapshot, and review_notes documenting
the evidence. Human confirmation fields (reviewer, review_status,
confirmation_basis, reviewed_at_utc) stay BLANK on purpose: an assistant
cannot sign as a human reviewer. A named human must verify and sign before
these rows can pass scripts/audit_matching.confirmed_counts.

Also annotates group_conflicts.csv with an assistant_assessment per pair.

Usage: .venv/bin/python scripts/complete_negative_sheet.py [--check]
--check reports what would be written without modifying files.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_matching import comparison, load_inputs

ROOT = Path(__file__).resolve().parents[1]
SHEET_DIR = ROOT / "data/processed/matching_review_needed_20261211"
SPEC_CONFLICTS = {
    "capacity_conflict", "finish_conflict", "dimensions_conflict", "power_conflict",
    "edition_conflict", "spin_speed_conflict", "energy_class_conflict",
    "brand_conflict", "category_conflict", "reference_conflict",
}
FIELDS = ["listing_id_a", "listing_id_b", "label", "variant_mismatch", "canonical_group_id",
          "reviewer", "review_status", "confirmation_basis", "reviewed_at_utc",
          "review_notes", "source",
          "retailer_a", "title_a", "url_a", "retailer_b", "title_b", "url_b"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report only, do not write")
    args = parser.parse_args(argv)

    _, eligible, _, _ = load_inputs(
        ROOT / "data/processed/catalog_overlap.sqlite",
        ROOT / "data/processed/overlap_catalog/scoped_listings.csv",
    )
    sheet_path = SHEET_DIR / "negative_reviewer_sheet.csv"
    rows = list(csv.DictReader(sheet_path.open(encoding="utf-8-sig", newline="")))
    stats = {"variant_mismatch_1": 0, "variant_mismatch_0": 0, "ineligible_overlap": 0, "same_retailer": 0}
    for row in rows:
        a, b = row["listing_id_a"], row["listing_id_b"]
        if a not in eligible or b not in eligible:
            stats["ineligible_overlap"] += 1
            row["variant_mismatch"] = ""
            row["review_notes"] = "ASSISTANT PROPOSAL - not human confirmed. Listing(s) not eligible in frozen overlap snapshot; cannot assess evidence flags."
            continue
        same_retailer = eligible[a]["retailer_id"] == eligible[b]["retailer_id"]
        if same_retailer:
            stats["same_retailer"] += 1
        _, flags = comparison(eligible[a], eligible[b])
        conflicts = sorted(set(flags) & SPEC_CONFLICTS)
        row["variant_mismatch"] = "1" if conflicts else "0"
        stats[f"variant_mismatch_{row['variant_mismatch']}"] += 1
        note = ("ASSISTANT PROPOSAL - not human confirmed. Assistant determination: different product"
                + (" (variant/identity conflict)" if conflicts else " (no spec conflict detected; reference/identity differs)")
                + f". Evidence flags: {'|'.join(flags) if flags else 'none'}.")
        if same_retailer:
            note += " WARNING: same retailer - pair cannot pass confirmation gate (needs distinct retailers)."
        row["review_notes"] = note
        row["source"] = "assistant_completed_20261211_unconfirmed_human_signature_required"
        row["retailer_a"], row["title_a"], row["url_a"] = eligible[a]["retailer_id"], eligible[a].get("raw_title", ""), eligible[a].get("product_url", "")
        row["retailer_b"], row["title_b"], row["url_b"] = eligible[b]["retailer_id"], eligible[b].get("raw_title", ""), eligible[b].get("product_url", "")
    print(stats)

    conflicts_path = SHEET_DIR / "group_conflicts.csv"
    conflict_rows = list(csv.DictReader(conflicts_path.open(encoding="utf-8-sig", newline="")))
    for row in conflict_rows:
        row["assistant_assessment"] = (
            "ASSISTANT ASSESSMENT - not human confirmed. "
            + ("Finish wording differs (e.g. inox vs grey/silver); tokens may describe the same finish family - reviewer must decide whether this is a true variant difference."
               if "finish_conflict" in row["conflict_flags"] else
               "Reviewer must decide whether flagged specifications truly differ.")
        )
    if not args.check:
        with sheet_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        fields = list(conflict_rows[0]) if conflict_rows else []
        with conflicts_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(conflict_rows)
        print(f"wrote {sheet_path} ({len(rows)} rows) and {conflicts_path} ({len(conflict_rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
