"""Export reversible listing scope decisions and an unlabelled matching queue.

Run from the repository root: .venv/bin/python scripts/prepare_review.py
No fetching, canonical assignment, human labels or database writes occur.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

# Match the root-invoked collection script; no package installation is required.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.preparation import RULE_VERSION, build_review_candidates, prepare_listing


ANNOTATION_FIELDS = ("label", "variant_mismatch", "canonical_group_id", "reviewer", "review_notes")
SIDE_FIELDS = ("retailer_id", "raw_title", "product_url", "prepared_reference", "reference_source", "prepared_capacity", "capacity_unit", "finish_tokens", "latest_price_mad_cents", "latest_availability_status")
QUEUE_FIELDS = (
    "listing_id_a", "listing_id_b", "blocking_brand", "blocking_category",
    "tfidf_cosine", "reference_equal", "variant_review_flags", "review_bucket",
    *(f"{key}_{side}" for side in ("a", "b") for key in SIDE_FIELDS),
    *ANNOTATION_FIELDS,
)


def apply_scope_decisions(prepared: list[dict], decisions_path: Path | None, *, quarantine_missing=False) -> int:
    """Apply reviewed exclusions only when identity and retained evidence agree."""
    for row in prepared:
        row.update(scope_review_evidence="", scope_review_sha256="", scope_reviewer="", scope_review_notes="")
    if decisions_path is None:
        return 0
    by_id = {row["listing_id"]: row for row in prepared}
    seen = set()
    verified = 0
    with decisions_path.open(encoding="utf-8", newline="") as file:
        decisions = list(csv.DictReader(file))
    for decision in decisions:
        identifier = decision["listing_id"]
        if identifier in seen or identifier not in by_id:
            raise ValueError(f"duplicate or unknown scope decision: {identifier}")
        seen.add(identifier)
        row = by_id[identifier]
        if any(decision[key] != row[key] for key in ("raw_title", "product_url")):
            raise ValueError(f"scope decision identity changed: {identifier}")
        if decision["scope_status"] != "excluded" or not all(decision[key].strip() for key in (
            "scope_reason", "reviewer", "review_notes", "evidence_observed_at_utc",
        )):
            raise ValueError(f"scope decisions require an explained reviewed exclusion: {identifier}")
        evidence = Path(decision["evidence_raw_path"])
        try:
            fingerprint = sha256(evidence.read_bytes()).hexdigest()
        except FileNotFoundError:
            if not quarantine_missing:
                raise
            row.update(scope_status="excluded", scope_reason="scope_review_evidence_missing",
                       scope_review_evidence=str(evidence), scope_review_sha256=decision["evidence_sha256"],
                       scope_review_notes="Prior exclusion retained conservatively; evidence unavailable for verification.")
            continue
        if fingerprint != decision["evidence_sha256"]:
            raise ValueError(f"scope evidence fingerprint changed: {identifier}")
        verified += 1
        row.update(scope_status="excluded", scope_reason=decision["scope_reason"],
                   scope_review_evidence=str(evidence), scope_review_sha256=decision["evidence_sha256"],
                   scope_reviewer=decision["reviewer"], scope_review_notes=decision["review_notes"])
    return verified


def export_review(db_path: Path, output_dir: Path, top_k: int = 5,
                  scope_decisions: Path | None = None, expanded: bool = False) -> dict:
    """Read one snapshot; refuse to overwrite any human review work."""
    if not db_path.is_file():
        raise FileNotFoundError(f"catalog not found: {db_path}")
    if top_k < 1:
        raise ValueError("top_k must be positive")
    queue_path = output_dir / "review_candidates.csv"
    if queue_path.exists():
        with queue_path.open(encoding="utf-8", newline="") as file:
            generated = set(QUEUE_FIELDS) - set(ANNOTATION_FIELDS)
            if any(any(value for key, value in row.items() if key not in generated) for row in csv.DictReader(file)):
                raise ValueError("review queue contains annotations; choose a new --output-dir")
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        rows = [dict(row) for row in db.execute("""
            SELECT l.*, r.source_type,
                   o.price_mad_cents AS latest_price_mad_cents,
                   o.availability_status AS latest_availability_status,
                   o.observed_at_utc AS latest_observed_at_utc
            FROM listings l JOIN retailers r USING (retailer_id)
            LEFT JOIN price_observations o ON o.observation_id = (
                SELECT p.observation_id FROM price_observations p
                WHERE p.listing_id = l.listing_id
                ORDER BY p.observed_at_utc DESC, p.observation_id DESC LIMIT 1
            )
            ORDER BY l.listing_id
        """)]
    if not rows:
        raise ValueError("catalog has no listings; no review files were written")
    prepared = [prepare_listing(row, expanded=expanded) for row in rows]
    reviewed_exclusions = apply_scope_decisions(prepared, scope_decisions)
    candidates = build_review_candidates(prepared, top_k)
    counts = dict(Counter(row["scope_status"] for row in prepared))
    reasons = dict(sorted(Counter(row["scope_reason"] for row in prepared).items()))
    buckets = dict(sorted(Counter(row["review_bucket"] for row in candidates).items()))
    summary = {
        "rule_version": "matching_review_expanded_v1" if expanded else RULE_VERSION,
        "expanded_scope": bool(expanded),
        "input_rows_sha256": sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest(),
        "raw_listings": len(rows), "scope_counts": counts, "scope_reasons": reasons,
        "in_scope_by_retailer": dict(sorted(Counter(row["retailer_id"] for row in prepared if row["scope_status"] == "in_scope").items())),
        "in_scope_by_category": dict(sorted(Counter(row["prepared_category"] for row in prepared if row["scope_status"] == "in_scope").items())),
        "in_scope_with_resolved_brand": sum(row["scope_status"] == "in_scope" and row["normalized_brand"] is not None and "brand_conflict" not in row["review_flags"] for row in prepared),
        "review_pairs": len(candidates), "review_buckets": buckets, "top_k_per_other_retailer": top_k,
        "annotations": 0, "canonical_assignments_created": 0,
        "reviewed_scope_exclusions": reviewed_exclusions,
        "scope_decisions_path": str(scope_decisions) if scope_decisions else None,
        "limitations": [
            "Scope decisions are deterministic proposals, not human validation.",
            "Non-retailer comparator aggregates are excluded from retailer matching.",
            "Title-inferred references and finish/capacity signals need review; raw values are retained.",
            "TF-IDF cosine scores are not probabilities; bucket thresholds are uncalibrated review heuristics.",
            "Top-k blocking can miss matches, especially when brand or category is unresolved.",
            "No fold assignments: establish reviewed product-family groups before model evaluation.",
            "Latest failed or unknown checks remain missing/unknown; no older-price fallback.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".review-", dir=output_dir) as temporary:
        staging = Path(temporary)
        for name, data, columns in (
            ("scoped_listings.csv", prepared, list(prepared[0])),
            ("review_candidates.csv", candidates, QUEUE_FIELDS),
        ):
            with (staging / name).open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=columns)
                writer.writeheader()
                writer.writerows(data)
        (staging / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name in ("scoped_listings.csv", "review_candidates.csv", "summary.json"):
            (staging / name).replace(output_dir / name)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog.sqlite"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/matching_review"))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--scope-decisions", type=Path, default=Path("data/processed/matching_review/scope_decisions.csv"))
    parser.add_argument("--expanded", action="store_true",
                        help="use the expanded électroménager category set")
    args = parser.parse_args(argv)
    decisions = args.scope_decisions if args.scope_decisions.is_file() else None
    print(json.dumps(export_review(args.db, args.output_dir, args.top_k, decisions, expanded=args.expanded), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
