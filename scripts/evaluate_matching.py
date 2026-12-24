"""Compare three matching approaches without treating candidate proposals as gold.

Example (no supplied human gold -> honest blocked report, no scores/artifacts):
    .venv/bin/python scripts/evaluate_matching.py

A later human-confirmed CSV uses the exact scripts.audit_matching confirmation
schema. Every run requires a NEW output directory; inputs are never rewritten.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.matching_evaluation import evaluate_matching, load_confirmed_pairs
from scripts.audit_matching import (CONFIRMATION_FIELDS, comparison, exact_key,
                                    file_hash, load_inputs, read_csv)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_topup.sqlite"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/matching_review_topup/scoped_listings.csv"))
    parser.add_argument("--review-candidates", type=Path, default=Path("data/processed/matching_review_topup/review_candidates.csv"),
                        help="unlabelled queue used for coverage counts only, never model labels")
    parser.add_argument("--confirmed-annotations", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/matching_evaluation"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cv-folds", type=int, default=3)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {args.output_dir}")
    scoped, eligible, _, _ = load_inputs(args.db, args.scoped_listings)
    try:
        pairs, confirmation_audit = load_confirmed_pairs(args.confirmed_annotations, eligible)
    except ValueError as exc:
        if args.confirmed_annotations is None:
            raise
        report = {
            "schema_version": "human_family_matching_evaluation_v1",
            "status": "blocked",
            "blocked_reasons": [f"confirmed annotation gate rejected input: {exc}"],
            "counts": {"eligible_listings": len(eligible), "pairs": 0, "positive_pairs": 0,
                       "negative_pairs": 0},
            "confirmation_intake": {"status": "rejected", "error": str(exc)},
            "inputs": {"database": {"path": str(args.db), "sha256": file_hash(args.db)},
                       "scoped_listings": {"path": str(args.scoped_listings), "sha256": file_hash(args.scoped_listings)},
                       "review_candidates": {"path": str(args.review_candidates), "sha256": file_hash(args.review_candidates)},
                       "confirmed_annotations": {"path": str(args.confirmed_annotations),
                                                   "sha256": file_hash(args.confirmed_annotations)}},
            "input_policy": "SQLite opened mode=ro; no catalog or annotation mutations. No model artifacts are written.",
            "model_artifacts_written": [],
        }
        args.output_dir.mkdir(parents=True, exist_ok=False)
        with (args.output_dir / "report.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        print(json.dumps({"status": report["status"], "report": str(args.output_dir / "report.json"),
                          "blocked_reasons": report["blocked_reasons"]}, ensure_ascii=False, indent=2))
        return 0
    candidates = read_csv(args.review_candidates, ("listing_id_a", "listing_id_b"))
    candidate_pairs = set()
    excluded_candidates = 0
    for row in candidates:
        a, b = row["listing_id_a"], row["listing_id_b"]
        if a == b or a not in scoped or b not in scoped:
            raise ValueError(f"invalid candidate endpoints: {a}, {b}")
        if a not in eligible or b not in eligible:
            excluded_candidates += 1
            continue
        if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
            raise ValueError("candidate endpoints must span retailers")
        candidate_pairs.add(tuple(sorted((a, b))))
    exact_groups = defaultdict(list)
    for key, row in sorted(eligible.items()):
        identity = exact_key(row)
        if all(identity):
            exact_groups[identity].append(key)
    exact_pairs = {tuple(sorted((a, b))) for members in exact_groups.values() for a, b in combinations(members, 2)
                   if eligible[a]["retailer_id"] != eligible[b]["retailer_id"]}
    gold_keys = {tuple(sorted((pair["listing_id_a"], pair["listing_id_b"]))) for pair in pairs}
    statuses = Counter()
    for a, b in sorted(candidate_pairs | exact_pairs):
        fields, _ = comparison(eligible[a], eligible[b])
        statuses.update(value for field, value in fields.items() if field.endswith("_status"))
    report = evaluate_matching(eligible, pairs, seed=args.seed, n_splits=args.cv_folds)
    report["confirmation_intake"] = confirmation_audit
    report["confirmation_csv_required_fields"] = list(CONFIRMATION_FIELDS)
    report["confirmed_pairs"] = [{"pair_index": index, **pair} for index, pair in enumerate(pairs)]
    report["counts"].update({"scoped_listings": len(scoped),
                             "excluded_or_nonretailer_listings": len(scoped) - len(eligible),
                             "review_candidate_pairs": len(candidate_pairs),
                             "excluded_candidate_rows": excluded_candidates,
                             "provisional_exact_key_pairs": len(exact_pairs),
                             "unlabelled_candidate_or_exact_pairs": len((candidate_pairs | exact_pairs) - gold_keys),
                             "unlabelled_eligible_listing_pairs_not_enumerated": True,
                             "candidate_spec_status_counts": dict(sorted(statuses.items()))})
    inputs = {"database": args.db, "scoped_listings": args.scoped_listings,
              "review_candidates": args.review_candidates, "confirmed_annotations": args.confirmed_annotations}
    report["inputs"] = {name: {"path": str(path), "sha256": file_hash(path)} if path else None
                        for name, path in inputs.items()}
    report["input_policy"] = "SQLite opened mode=ro; no catalog or annotation mutations. No untrusted serialized model artifacts are deserialized. New output directories only."
    report["model_artifacts_written"] = []
    # Directory reservation is exclusive; no supplied input or existing artifact can be overwritten.
    args.output_dir.mkdir(parents=True, exist_ok=False)
    with (args.output_dir / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps({"status": report["status"], "report": str(args.output_dir / "report.json"),
                      "counts": report["counts"], "blocked_reasons": report["blocked_reasons"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
