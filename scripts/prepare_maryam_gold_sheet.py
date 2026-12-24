"""Prepare Maryam's independent gold sheet (80 pairs, stratified, seed 42).

Independent human-review sample for Maryam EL HAJJY. No pair and no verdict
in this sheet is human-confirmed: every human field is written blank and
Maryam must fill label / variant_mismatch / canonical_group_id / reviewer /
review_status / confirmation_basis / reviewed_at_utc / review_notes herself.

Strata (default sizes, total 80):
  * 30 SAME high-confidence   -- run11 semantic review SAME_PRODUCT/high,
                                 excluding every pair already in Maryam's
                                 gold (paires_confirmees.csv, by pair_id and
                                 by sorted listing pair).
  * 20 DIFFERENT_VARIANT      -- run11 semantic review DIFFERENT_VARIANT
                                 (suggested label 0, variant_mismatch 1),
                                 same gold exclusion.
  * 15 SAME low-confidence    -- run11 semantic review SAME_PRODUCT/low
                                 (no spec equal -- unknown-only evidence),
                                 same gold exclusion. Maryam has to decide
                                 from titles/URLs whether specs are truly
                                 unknown or simply unextracted.
  * 15 missing-reference      -- run11 review candidates where at least one
                                 side has no prepared reference, label is
                                 blank, bucket is high_similarity or
                                 borderline (plausible matches a human can
                                 judge from titles), not in gold and not in
                                 any other stratum. Assistant proposal is
                                 TBD_PENDING_HUMAN_REVIEW: no verdict is
                                 suggested for these.

Deterministic: pools are sorted by (listing_id_a, listing_id_b) and then
shuffled with random.Random(42) before truncation, so the sample does not
depend on input row order. Rows are emitted grouped by stratum with a
sheet_row_id (M001..M080) in that deterministic stratum order.

The assistant proposal lives in exactly one column,
ASSISTANT_PROPOSAL_NOT_VERDICT, clearly marked as not a verdict. Capacity /
finish evidence is carried per side plus a combined evidence column (the
run11 *_status/value triples for exact-key pairs; prepared capacity/finish
tokens with tfidf/bucket for missing-reference pairs).

Outputs:
  data/processed/maryam_gold_sheet_20261212.csv   (80 rows, human cols blank)
  data/processed/maryam_gold_sheet_20261212.json  (summary + instructions)

Usage: .venv/bin/python scripts/prepare_maryam_gold_sheet.py
Fails closed (exit 2, no partial files) if any pool is too small.
No network; runs in seconds.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMANTIC_PATH = ROOT / "data/processed/matching_review_needed_20261211/run11_semantic_review.csv"
EXACT_PAIRS_PATH = ROOT / "data/processed/exact_key_audit_run11/exact_key_pairs.csv"
CANDIDATES_PATH = ROOT / "data/processed/matching_review_run11/review_candidates.csv"
GOLD_PATH = ROOT / "paires_confirmees.csv"
CSV_OUT = ROOT / "data/processed/maryam_gold_sheet_20261212.csv"
JSON_OUT = ROOT / "data/processed/maryam_gold_sheet_20261212.json"

SEED = 42
HUMAN_FIELDS = (
    "label", "variant_mismatch", "canonical_group_id", "reviewer",
    "review_status", "confirmation_basis", "reviewed_at_utc", "review_notes",
)

FIELDS = [
    "sheet_row_id", "stratum", "pair_id",
    "listing_id_a", "retailer_a", "title_a", "url_a",
    "prepared_reference_a", "capacity_a", "finish_a",
    "listing_id_b", "retailer_b", "title_b", "url_b",
    "prepared_reference_b", "capacity_b", "finish_b",
    "capacity_evidence", "finish_evidence", "spec_evidence_summary",
    "full_normalized_reference", "provisional_group_id",
    "ASSISTANT_PROPOSAL_NOT_VERDICT", "assistant_confidence", "assistant_notes",
    *HUMAN_FIELDS,
]

STRATA = (  # (name, default size)
    ("same_high_confidence", 30),
    ("different_variant", 20),
    ("same_low_confidence_unknown_specs", 15),
    ("missing_reference_tbd", 15),
)


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def pair_key(a: str, b: str) -> tuple[str, str]:
    return tuple(sorted((a.strip(), b.strip())))


def make_pair_id(a: str, b: str) -> str:
    """Same scheme as scripts/audit_matching.py: sha256 of compact JSON id tuple."""
    payload = json.dumps((a.strip(), b.strip()), ensure_ascii=False,
                         sort_keys=True, separators=(",", ":"))
    return "pair_" + hashlib.sha256(payload.encode()).hexdigest()[:20]


def sample(pool: list[dict], n: int, seed: int) -> list[dict]:
    """Sort by listing pair, shuffle with a fresh Random(seed), truncate.

    Sorting first makes the result independent of input row order; a fresh
    Random(seed) per stratum keeps strata independent of each other's sizes.
    """
    ordered = sorted(pool, key=lambda r: pair_key(r["listing_id_a"], r["listing_id_b"]))
    rng = random.Random(seed)
    rng.shuffle(ordered)
    return ordered[:n]


def evidence_from_exact(exact_by_pair: dict, pair_id: str) -> tuple[str, str, str, str, str]:
    row = exact_by_pair.get(pair_id)
    if row is None:
        return "", "", "", "", ""
    cap_ev = f"capacity:{row['capacity_status']}(a={row['capacity_a']!r} b={row['capacity_b']!r})"
    fin_ev = f"finish:{row['finish_status']}(a={row['finish_a']!r} b={row['finish_b']!r})"
    return (row.get("capacity_a", ""), row.get("finish_a", ""),
            row.get("capacity_b", ""), row.get("finish_b", ""),
            f"{cap_ev}; {fin_ev}")


def sheet_row(sem: dict, exact_by_pair: dict, stratum: str) -> dict:
    cap_a, fin_a, cap_b, fin_b, _ = evidence_from_exact(exact_by_pair, sem["pair_id"])
    proposal = (
        f"{sem['assistant_verdict']} "
        f"(suggested_label={sem['suggested_label']}, "
        f"suggested_variant_mismatch={sem['suggested_variant_mismatch']}, "
        f"suggested_canonical_group_id={sem['suggested_canonical_group_id'] or 'blank'})"
    )
    return {
        "stratum": stratum,
        "pair_id": sem["pair_id"],
        "listing_id_a": sem["listing_id_a"], "retailer_a": sem["retailer_a"],
        "title_a": sem["title_a"], "url_a": sem["url_a"],
        "prepared_reference_a": sem["full_normalized_reference"],
        "capacity_a": cap_a, "finish_a": fin_a,
        "listing_id_b": sem["listing_id_b"], "retailer_b": sem["retailer_b"],
        "title_b": sem["title_b"], "url_b": sem["url_b"],
        "prepared_reference_b": sem["full_normalized_reference"],
        "capacity_b": cap_b, "finish_b": fin_b,
        "capacity_evidence": (
            f"capacity_a={cap_a!r} capacity_b={cap_b!r} "
            f"(see spec_evidence_summary for equal/conflict/unknown status)"),
        "finish_evidence": (
            f"finish_a={fin_a!r} finish_b={fin_b!r} "
            f"(see spec_evidence_summary for equal/conflict/unknown status)"),
        "spec_evidence_summary": sem["spec_evidence_summary"],
        "full_normalized_reference": sem["full_normalized_reference"],
        "provisional_group_id": sem["provisional_group_id"],
        "ASSISTANT_PROPOSAL_NOT_VERDICT": proposal,
        "assistant_confidence": sem["confidence"],
        "assistant_notes": (
            "Assistant proposal only -- NOT a verdict. Same exact normalized "
            "brand+category+full reference on both sides. "
            f"Assistant review_notes: {sem['review_notes']}"),
        **{f: "" for f in HUMAN_FIELDS},
    }


def sheet_row_missing(cand: dict, stratum: str) -> dict:
    ref_a, ref_b = cand["prepared_reference_a"].strip(), cand["prepared_reference_b"].strip()
    missing_side = ("both sides" if not ref_a and not ref_b
                    else "side A" if not ref_a else "side B")
    cap_a = " ".join(p for p in (cand["prepared_capacity_a"], cand["capacity_unit_a"]) if p)
    cap_b = " ".join(p for p in (cand["prepared_capacity_b"], cand["capacity_unit_b"]) if p)
    return {
        "stratum": stratum,
        "pair_id": make_pair_id(cand["listing_id_a"], cand["listing_id_b"]),
        "listing_id_a": cand["listing_id_a"], "retailer_a": cand["retailer_id_a"],
        "title_a": cand["raw_title_a"], "url_a": cand["product_url_a"],
        "prepared_reference_a": ref_a,
        "capacity_a": cap_a, "finish_a": cand["finish_tokens_a"],
        "listing_id_b": cand["listing_id_b"], "retailer_b": cand["retailer_id_b"],
        "title_b": cand["raw_title_b"], "url_b": cand["product_url_b"],
        "prepared_reference_b": ref_b,
        "capacity_b": cap_b, "finish_b": cand["finish_tokens_b"],
        "capacity_evidence": f"capacity_a={cap_a!r} capacity_b={cap_b!r}",
        "finish_evidence": f"finish_a={cand['finish_tokens_a']!r} finish_b={cand['finish_tokens_b']!r}",
        "spec_evidence_summary": (
            f"missing_reference({missing_side}); tfidf_cosine={cand['tfidf_cosine']}; "
            f"review_bucket={cand['review_bucket']}; "
            f"variant_review_flags={cand['variant_review_flags'] or 'none'}; "
            f"blocking_brand={cand['blocking_brand']}; blocking_category={cand['blocking_category']}"),
        "full_normalized_reference": "",
        "provisional_group_id": "",
        "ASSISTANT_PROPOSAL_NOT_VERDICT": "TBD_PENDING_HUMAN_REVIEW",
        "assistant_confidence": "n/a_missing_reference",
        "assistant_notes": (
            "No assistant verdict: at least one side has no prepared reference. "
            "Verdict TBD by Maryam from titles/URLs/capacity/finish evidence. "
            "ASSISTANT_PROPOSAL_NOT_VERDICT is intentionally TBD here."),
        **{f: "" for f in HUMAN_FIELDS},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--n-same-high", type=int, default=30)
    parser.add_argument("--n-different-variant", type=int, default=20)
    parser.add_argument("--n-same-low", type=int, default=15)
    parser.add_argument("--n-missing-ref", type=int, default=15)
    args = parser.parse_args(argv)
    sizes = {
        "same_high_confidence": args.n_same_high,
        "different_variant": args.n_different_variant,
        "same_low_confidence_unknown_specs": args.n_same_low,
        "missing_reference_tbd": args.n_missing_ref,
    }

    semantic = read_csv(SEMANTIC_PATH)
    exact_by_pair = {r["pair_id"]: r for r in read_csv(EXACT_PAIRS_PATH)}
    candidates = read_csv(CANDIDATES_PATH)
    gold = read_csv(GOLD_PATH)

    gold_pair_ids = {r["pair_id"].strip() for r in gold if r.get("pair_id", "").strip()}
    gold_keys = {pair_key(r["listing_id_a"], r["listing_id_b"]) for r in gold}

    def in_gold(pair_id: str, a: str, b: str) -> bool:
        return pair_id.strip() in gold_pair_ids or pair_key(a, b) in gold_keys

    # sanity: pair_id scheme must reproduce the semantic review's ids
    for r in semantic[:50]:
        if make_pair_id(r["listing_id_a"], r["listing_id_b"]) != r["pair_id"]:
            print(f"ERROR: pair_id scheme mismatch at {r['pair_id']}", file=sys.stderr)
            return 2

    pools: dict[str, list[dict]] = {
        "same_high_confidence": [
            r for r in semantic
            if r["assistant_verdict"] == "SAME_PRODUCT" and r["confidence"] == "high"
            and not in_gold(r["pair_id"], r["listing_id_a"], r["listing_id_b"])],
        "different_variant": [
            r for r in semantic
            if r["assistant_verdict"] == "DIFFERENT_VARIANT"
            and not in_gold(r["pair_id"], r["listing_id_a"], r["listing_id_b"])],
        "same_low_confidence_unknown_specs": [
            r for r in semantic
            if r["assistant_verdict"] == "SAME_PRODUCT" and r["confidence"] == "low"
            and not in_gold(r["pair_id"], r["listing_id_a"], r["listing_id_b"])],
        "missing_reference_tbd": [
            r for r in candidates
            if (not r["prepared_reference_a"].strip() or not r["prepared_reference_b"].strip())
            and not r["label"].strip()
            and r["review_bucket"] in ("high_similarity", "borderline")
            and not in_gold(make_pair_id(r["listing_id_a"], r["listing_id_b"]),
                            r["listing_id_a"], r["listing_id_b"])],
    }

    for name, n in sizes.items():
        if n > len(pools[name]):
            print(f"ERROR: pool {name} has {len(pools[name])} rows, need {n}", file=sys.stderr)
            return 2

    chosen: dict[str, list[dict]] = {name: sample(pools[name], sizes[name], args.seed) for name in sizes}

    # strata must be pairwise disjoint by listing pair and by pair_id
    seen_keys: set[tuple[str, str]] = set()
    seen_ids: set[str] = set()
    rows: list[dict] = []
    for stratum, _default in STRATA:
        for r in chosen[stratum]:
            key = pair_key(r["listing_id_a"], r["listing_id_b"])
            pid = r["pair_id"] if "pair_id" in r else make_pair_id(r["listing_id_a"], r["listing_id_b"])
            if key in seen_keys or pid in seen_ids:
                print(f"ERROR: duplicate pair across strata: {pid}", file=sys.stderr)
                return 2
            seen_keys.add(key)
            seen_ids.add(pid)
            if stratum == "missing_reference_tbd":
                rows.append(sheet_row_missing(r, stratum))
            else:
                rows.append(sheet_row(r, exact_by_pair, stratum))

    for i, row in enumerate(rows, start=1):
        row["sheet_row_id"] = f"M{i:03d}"
        if any(row[f].strip() for f in HUMAN_FIELDS):
            print("ERROR: human field non-blank", file=sys.stderr)
            return 2
    ordered_rows = [{f: row[f] for f in FIELDS} for row in rows]

    summary = {
        "sheet": "Maryam independent gold sheet (independent human review sample)",
        "reviewer_expected": "Maryam EL HAJJY",
        "seed": args.seed,
        "total_rows": len(ordered_rows),
        "strata_requested": sizes,
        "strata_counts": dict(Counter(r["stratum"] for r in ordered_rows)),
        "pool_sizes_before_sampling": {k: len(v) for k, v in pools.items()},
        "pool_definitions": {
            "same_high_confidence": "run11 semantic review SAME_PRODUCT + confidence=high, excluding paires_confirmees.csv by pair_id and sorted listing pair",
            "different_variant": "run11 semantic review DIFFERENT_VARIANT, same gold exclusion",
            "same_low_confidence_unknown_specs": "run11 semantic review SAME_PRODUCT + confidence=low (no spec equal, unknown-only evidence), same gold exclusion",
            "missing_reference_tbd": "run11 review_candidates with at least one side prepared_reference blank, label blank, review_bucket in (high_similarity, borderline), not in gold; proposal is TBD",
        },
        "inputs": {
            "semantic_review": str(SEMANTIC_PATH.relative_to(ROOT)),
            "exact_key_pairs": str(EXACT_PAIRS_PATH.relative_to(ROOT)),
            "review_candidates_run11": str(CANDIDATES_PATH.relative_to(ROOT)),
            "maryam_gold_excluded": str(GOLD_PATH.relative_to(ROOT)),
            "maryam_gold_rows": len(gold),
        },
        "assistant_proposal_counts": dict(Counter(r["ASSISTANT_PROPOSAL_NOT_VERDICT"].split(" ")[0] for r in ordered_rows)),
        "human_fields": list(HUMAN_FIELDS),
        "human_fields_nonblank_cells": sum(1 for r in ordered_rows for f in HUMAN_FIELDS if r[f].strip()),
        "unique_pair_ids": len({r['pair_id'] for r in ordered_rows}),
        "deterministic_sampling": "per stratum: sort by sorted listing pair, random.Random(seed).shuffle, truncate; fresh Random(seed) per stratum",
        "instructions": [
            "Fill ONLY the blank human columns: label, variant_mismatch, canonical_group_id, reviewer, review_status, confirmation_basis, reviewed_at_utc, review_notes.",
            "ASSISTANT_PROPOSAL_NOT_VERDICT is an assistant proposal, NOT a verdict. Judge independently from titles, URLs, references and capacity/finish evidence; open the URLs when evidence is missing or conflicting.",
            "label: 1 = same product, 0 = different product/variant. variant_mismatch: 1 only when a variant attribute (capacity, finish, dimensions, power, edition, spin, energy class, ...) differs in a way that makes them different products, else 0.",
            "canonical_group_id: for label=1 rows in the same product, use one shared id (the provisional_group_id is a starting hint only, not a confirmed canonical id); leave blank or use a distinct id per product for label=0 rows per project convention.",
            "reviewer: your full name. review_status: confirmed only when you personally verified the row. confirmation_basis: independent_human_review (or state what you opened/checked). reviewed_at_utc: ISO-8601 UTC timestamp of your review.",
            "same_low_confidence_unknown_specs: specs are unknown on at least one side, not equal. Decide from title/URL evidence; if you cannot verify, say so in review_notes and do not confirm.",
            "missing_reference_tbd: at least one side has no reference. No assistant verdict is suggested (TBD_PENDING_HUMAN_REVIEW); label these entirely yourself.",
            "Do not edit pair/listing/title/url/reference/evidence columns; put disagreements with the assistant proposal in review_notes.",
        ],
        "outputs": {
            "csv": str(CSV_OUT.relative_to(ROOT)),
            "json_summary": str(JSON_OUT.relative_to(ROOT)),
        },
    }

    CSV_OUT.parent.mkdir(parents=True, exist_ok=True)
    with CSV_OUT.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(ordered_rows)
    JSON_OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())