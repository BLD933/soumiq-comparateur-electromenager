"""Build hard matching test sets (A/B/C/D) from run14 eligible listings and
score every pair with the shipped run11 matcher (threshold 0.5).

Sets (all cross-retailer, all pair-disjoint from the intake annotations in
confirmed_annotations_merged_run11_fullsign.csv, and mutually disjoint):
  A same-ref variant conflicts  -- exact_key equal but comparison() conflict
                                    on capacity/finish/edition/spin -> label 0
                                    (provisional construction, not human labels)
  B near-ref                    -- same brand+category, normalized refs at
                                    edit distance 1-2 -> label 0 (provisional;
                                    assumes different products)
  C missing-ref                 -- review candidates with one/both
                                    prepared_reference empty -> UNKNOWN
                                    (model P distribution only, no accuracy)
  D format-variant same         -- normalize_reference(raw_model) equal but
                                    raw_model strings differ -> label 1
                                    (provisional construction)

Read-only inputs; writes only the JSON report. Offline.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.normalize import normalize_reference, normalize_text
from scripts.audit_matching import comparison, exact_key, load_inputs

PROJECT = Path(__file__).resolve().parents[1]
SPEC4 = ("capacity", "finish", "edition", "spin_speed")
THRESHOLD = 0.5


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def edit_distance(x: str, y: str, cutoff: int = 2) -> int:
    """Exact Levenshtein distance, early-returning cutoff+1 once exceeded."""
    if abs(len(x) - len(y)) > cutoff:
        return cutoff + 1
    prev = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        cur = [i] + [0] * len(y)
        best = cur[0]
        for j, cy in enumerate(y, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (cx != cy))
            best = min(best, cur[j])
        if best > cutoff:
            return cutoff + 1
        prev = cur
    return prev[-1]


def ref_of(row: dict) -> str:
    return normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or ""


def side(row: dict) -> dict:
    return {
        "listing_id": row.get("listing_id", ""),
        "retailer_id": row.get("retailer_id", ""),
        "raw_title": row.get("raw_title", ""),
        "raw_model": row.get("raw_model", ""),
        "prepared_reference": row.get("prepared_reference", ""),
        "normalized_reference": ref_of(row),
        "normalized_brand": row.get("normalized_brand", ""),
        "prepared_category": row.get("prepared_category", ""),
        "product_url": row.get("product_url", ""),
    }


def make_record(set_name, label, a_id, b_id, eligible, extra=None):
    record = {
        "set": set_name,
        "label": label,
        "listing_id_a": a_id,
        "listing_id_b": b_id,
        "a": side(eligible[a_id]),
        "b": side(eligible[b_id]),
    }
    if extra:
        record["extra"] = extra
    return record


def spec_conflicts(a: dict, b: dict) -> tuple[dict, list[str]]:
    statuses, _flags = comparison(a, b)
    return statuses, [s for s in SPEC4 if statuses.get(f"{s}_status") == "conflict"]


def build_sets(eligible, intake_pairs, exact_pairs_path, review_candidates_path):
    claimed: set[tuple[str, str]] = set()
    stats: dict[str, Counter] = defaultdict(Counter)
    sets: dict[str, list[dict]] = {name: [] for name in ("A", "B", "C", "D")}

    def claim(set_name, pair) -> bool:
        if pair in intake_pairs:
            stats[set_name]["excluded_intake"] += 1
            return False
        if pair in claimed:
            stats[set_name]["excluded_other_set"] += 1
            return False
        claimed.add(pair)
        return True

    def cross_retailer(set_name, a_id, b_id) -> bool:
        if eligible[a_id].get("retailer_id") == eligible[b_id].get("retailer_id"):
            stats[set_name]["excluded_same_retailer"] += 1
            return False
        return True

    # --- A: same exact_key, spec conflict (capacity/finish/edition/spin) ---
    for row in read_rows(exact_pairs_path):
        stats["A"]["source_rows"] += 1
        a_id, b_id = row.get("listing_id_a", ""), row.get("listing_id_b", "")
        if a_id not in eligible or b_id not in eligible:
            stats["A"]["excluded_not_eligible_run14"] += 1
            continue
        if not cross_retailer("A", a_id, b_id):
            continue
        key_a, key_b = exact_key(eligible[a_id]), exact_key(eligible[b_id])
        if key_a != key_b or not all(key_a):
            stats["A"]["excluded_not_exact_key"] += 1
            continue
        statuses, conflicts = spec_conflicts(eligible[a_id], eligible[b_id])
        if not conflicts:
            stats["A"]["excluded_no_spec4_conflict"] += 1
            continue
        pair = tuple(sorted((a_id, b_id)))
        if not claim("A", pair):
            continue
        stats["A"]["selected"] += 1
        sets["A"].append(make_record("A", 0, pair[0], pair[1], eligible, {
            "source": "exact_key_audit_run11/exact_key_pairs.csv",
            "source_pair_id": row.get("pair_id", ""),
            "source_risk_flags": row.get("risk_flags", ""),
            "conflicting_specs": conflicts,
            "statuses": {s: statuses.get(f"{s}_status", "") for s in SPEC4},
            "exact_key": list(key_a),
        }))
    # --- D: format-variant same (exact_key equal, raw_model strings differ,
    #        normalize_reference(raw_model) equal, no spec4 conflict) ---
    by_key: dict[tuple, list[str]] = defaultdict(list)
    for listing_id, row in eligible.items():
        key = exact_key(row)
        if all(key):
            by_key[key].append(listing_id)
    for key, ids in sorted(by_key.items()):
        ids = sorted(ids)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a_id, b_id = ids[i], ids[j]
                stats["D"]["exact_key_cross_pairs_scanned"] += 1
                if not cross_retailer("D", a_id, b_id):
                    continue
                raw_a = eligible[a_id].get("raw_model") or ""
                raw_b = eligible[b_id].get("raw_model") or ""
                if not raw_a or not raw_b or raw_a == raw_b:
                    stats["D"]["excluded_raw_model_identical_or_missing"] += 1
                    continue
                norm_a = normalize_reference(raw_a) or ""
                norm_b = normalize_reference(raw_b) or ""
                if not norm_a or norm_a != norm_b:
                    stats["D"]["excluded_normalized_raw_model_differs"] += 1
                    continue
                _statuses, conflicts = spec_conflicts(eligible[a_id], eligible[b_id])
                if conflicts:
                    stats["D"]["excluded_spec4_conflict"] += 1
                    continue
                pair = tuple(sorted((a_id, b_id)))
                if not claim("D", pair):
                    continue
                stats["D"]["selected"] += 1
                sets["D"].append(make_record("D", 1, pair[0], pair[1], eligible, {
                    "raw_model_a": raw_a,
                    "raw_model_b": raw_b,
                    "normalized_reference": norm_a,
                    "exact_key": list(key),
                }))

    # --- B: near-ref (same brand+category, ref edit distance 1-2) -> 0 ---
    by_block: dict[tuple[str, str], list[str]] = defaultdict(list)
    for listing_id, row in eligible.items():
        brand = normalize_text(row.get("normalized_brand")) or ""
        category = normalize_text(row.get("prepared_category")) or ""
        if brand and category and ref_of(row):
            by_block[(brand, category)].append(listing_id)
    for (brand, category), ids in sorted(by_block.items()):
        ids = sorted(ids)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a_id, b_id = ids[i], ids[j]
                stats["B"]["brand_category_cross_pairs_scanned"] += 1
                ref_a, ref_b = ref_of(eligible[a_id]), ref_of(eligible[b_id])
                if ref_a == ref_b:
                    continue
                dist = edit_distance(ref_a, ref_b, cutoff=2)
                if dist < 1 or dist > 2:
                    continue
                if not cross_retailer("B", a_id, b_id):
                    continue
                pair = tuple(sorted((a_id, b_id)))
                if not claim("B", pair):
                    continue
                stats["B"]["selected"] += 1
                sets["B"].append(make_record("B", 0, pair[0], pair[1], eligible, {
                    "edit_distance": dist,
                    "reference_a": ref_a,
                    "reference_b": ref_b,
                    "blocking_brand": brand,
                    "blocking_category": category,
                    "assumption": "edit distance 1-2 on normalized ref is taken to mean different products",
                }))

    # --- C: missing-ref review candidates -> UNKNOWN ---
    seen_c: set[tuple[str, str]] = set()
    for row in read_rows(review_candidates_path):
        stats["C"]["source_rows"] += 1
        a_id, b_id = row.get("listing_id_a", ""), row.get("listing_id_b", "")
        if (row.get("prepared_reference_a") or "").strip() and (row.get("prepared_reference_b") or "").strip():
            continue
        if a_id not in eligible or b_id not in eligible:
            stats["C"]["excluded_not_eligible_run14"] += 1
            continue
        pair = tuple(sorted((a_id, b_id)))
        if pair in seen_c:
            stats["C"]["excluded_duplicate_candidate"] += 1
            continue
        seen_c.add(pair)
        if not cross_retailer("C", a_id, b_id):
            continue
        if not claim("C", pair):
            continue
        stats["C"]["selected"] += 1
        sets["C"].append(make_record("C", None, pair[0], pair[1], eligible, {
            "source": "matching_review_run11/review_candidates.csv",
            "prepared_reference_a_candidate": row.get("prepared_reference_a", ""),
            "prepared_reference_b_candidate": row.get("prepared_reference_b", ""),
            "review_bucket": row.get("review_bucket", ""),
            "tfidf_cosine_candidate": row.get("tfidf_cosine", ""),
            "missing_side": ("a" if not (row.get("prepared_reference_a") or "").strip() else "")
            + ("b" if not (row.get("prepared_reference_b") or "").strip() else ""),
        }))

    for name in sets:
        sets[name].sort(key=lambda r: (r["listing_id_a"], r["listing_id_b"]))
    return sets, {name: dict(stats[name]) for name in sorted(stats)}


def predict(sets, eligible, model_path):
    import joblib

    bundle = joblib.load(model_path)
    if isinstance(bundle, dict) and "features" in bundle and "classifier" in bundle:
        features, classifier = bundle["features"], bundle["classifier"]
    else:  # bare pipeline fallback
        features, classifier = None, bundle
    threshold = float(bundle.get("threshold", THRESHOLD)) if isinstance(bundle, dict) else THRESHOLD
    classes = list(getattr(classifier, "classes_", [0, 1]))
    pos_idx = classes.index(1) if 1 in classes else 1

    all_pairs = [rec for name in ("A", "B", "C", "D") for rec in sets[name]]
    pair_dicts = [{"listing_id_a": r["listing_id_a"], "listing_id_b": r["listing_id_b"]} for r in all_pairs]
    if features is not None:
        matrix = features.transform(eligible, pair_dicts)
    else:
        raise ValueError("model bundle has no PairFeatures; refusing to guess a feature mapping")
    proba = classifier.predict_proba(matrix)
    probs = [float(row[pos_idx]) for row in proba]
    for record, prob in zip(all_pairs, probs):
        record["model_probability"] = round(prob, 6)
        record["model_predicted_label"] = 1 if prob >= threshold else 0
    return threshold


def summarize_set(name, records):
    probs = [r["model_probability"] for r in records]
    summary = {
        "n": len(records),
        "label": (records[0]["label"] if records else {"A": 0, "B": 0, "C": None, "D": 1}[name]),
        "mean_probability": round(sum(probs) / len(probs), 6) if probs else None,
        "predicted_positive_n": sum(1 for r in records if r["model_predicted_label"] == 1),
        "predicted_negative_n": sum(1 for r in records if r["model_predicted_label"] == 0),
    }
    if name == "C":
        bins = [0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.000001]
        histogram = []
        for lo, hi in zip(bins, bins[1:]):
            histogram.append({
                "range": f"[{lo:g}, {min(hi, 1.0):g}{']' if hi <= 1.0 else ')'}",
                "n": sum(1 for p in probs if lo <= p < hi),
            })
        summary["probability_distribution"] = {
            "min": min(probs) if probs else None,
            "max": max(probs) if probs else None,
            "fraction_ge_threshold": round(summary["predicted_positive_n"] / len(records), 6) if records else None,
            "histogram": histogram,
        }
        summary["accuracy"] = None
        summary["errors"] = []
        return summary
    errors = []
    correct = 0
    for record in records:
        if record["model_predicted_label"] == record["label"]:
            correct += 1
        else:
            kind = "FP" if record["model_predicted_label"] == 1 else "FN"
            errors.append({"error_type": kind, **record})
    summary["accuracy"] = round(correct / len(records), 6) if records else None
    summary["correct_n"] = correct
    summary["fp_n"] = sum(1 for e in errors if e["error_type"] == "FP")
    summary["fn_n"] = sum(1 for e in errors if e["error_type"] == "FN")
    summary["errors"] = errors
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=PROJECT / "data/processed/catalog_expanded_run14.sqlite")
    parser.add_argument("--scoped-listings", type=Path, default=PROJECT / "data/processed/matching_review_run11/scoped_listings.csv")
    parser.add_argument("--intake", type=Path, default=PROJECT / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv")
    parser.add_argument("--exact-key-pairs", type=Path, default=PROJECT / "data/processed/exact_key_audit_run11/exact_key_pairs.csv")
    parser.add_argument("--review-candidates", type=Path, default=PROJECT / "data/processed/matching_review_run11/review_candidates.csv")
    parser.add_argument("--model", type=Path, default=PROJECT / "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib")
    parser.add_argument("--output", type=Path, default=PROJECT / "data/processed/hard_matching_test_20261212.json")
    args = parser.parse_args(argv)

    _scoped, eligible, _obs, _assign = load_inputs(args.db, args.scoped_listings)

    intake_pairs: set[tuple[str, str]] = set()
    for row in read_rows(args.intake):
        a, b = row.get("listing_id_a", ""), row.get("listing_id_b", "")
        if a and b and a != b:
            intake_pairs.add(tuple(sorted((a, b))))

    sets, construction_stats = build_sets(eligible, intake_pairs, args.exact_key_pairs, args.review_candidates)
    threshold = predict(sets, eligible, args.model)

    summaries = {name: summarize_set(name, sets[name]) for name in ("A", "B", "C", "D")}
    report = {
        "report": "hard_matching_test",
        "generated_from": {
            "db_run14": str(args.db.relative_to(PROJECT)) if args.db.is_relative_to(PROJECT) else str(args.db),
            "scoped_listings": str(args.scoped_listings.relative_to(PROJECT)) if args.scoped_listings.is_relative_to(PROJECT) else str(args.scoped_listings),
            "intake_annotations_excluded": str(args.intake.relative_to(PROJECT)) if args.intake.is_relative_to(PROJECT) else str(args.intake),
            "exact_key_pairs_source_A": str(args.exact_key_pairs.relative_to(PROJECT)) if args.exact_key_pairs.is_relative_to(PROJECT) else str(args.exact_key_pairs),
            "review_candidates_source_C": str(args.review_candidates.relative_to(PROJECT)) if args.review_candidates.is_relative_to(PROJECT) else str(args.review_candidates),
            "model": str(args.model.relative_to(PROJECT)) if args.model.is_relative_to(PROJECT) else str(args.model),
            "threshold": threshold,
            "eligible_run14_listings": len(eligible),
            "intake_pairs_excluded": len(intake_pairs),
        },
        "input_sha256": {
            str(p.relative_to(PROJECT)) if p.is_relative_to(PROJECT) else str(p): file_hash(p)
            for p in (args.db, args.scoped_listings, args.intake, args.exact_key_pairs, args.review_candidates, args.model)
        },
        "construction_stats": construction_stats,
        "sets": {
            name: {
                "description": {
                    "A": "Same exact_key (brand+category+normalized ref) with comparison() conflict on capacity/finish/edition/spin_speed; sourced from exact_key_audit_run11 DIFFERENT_VARIANT-style exact-key pairs still valid (eligible, cross-retailer) in run14. Label 0 provisional.",
                    "B": "Same brand+category, normalized refs differ by edit distance 1-2, cross-retailer. Label 0 provisional ASSUMING different products.",
                    "C": "Review candidates with one/both prepared_reference empty, cross-retailer, eligible in run14. Label UNKNOWN: probability distribution only, no accuracy.",
                    "D": "Same exact_key and normalize_reference(raw_model) equal and non-empty, but raw_model strings differ (format-only variant); no capacity/finish/edition/spin conflict (A claims such pairs first). Label 1 provisional.",
                }[name],
                "metrics": {k: v for k, v in summaries[name].items() if k != "errors"},
                "errors": summaries[name]["errors"],
                "pairs": sets[name],
            }
            for name in ("A", "B", "C", "D")
        },
        "overall": {
            "labeled_sets_ABD": {
                "n": sum(summaries[n]["n"] for n in ("A", "B", "D")),
                "correct_n": sum(summaries[n].get("correct_n", 0) for n in ("A", "B", "D")),
                "accuracy": round(
                    sum(summaries[n].get("correct_n", 0) for n in ("A", "B", "D"))
                    / max(1, sum(summaries[n]["n"] for n in ("A", "B", "D"))),
                    6,
                ),
                "fp_n": sum(summaries[n].get("fp_n", 0) for n in ("A", "B", "D")),
                "fn_n": sum(summaries[n].get("fn_n", 0) for n in ("A", "B", "D")),
            },
            "unlabeled_set_C_n": summaries["C"]["n"],
        },
        "caveats": [
            "A/B/D labels are provisional construction rules, NOT independent human labels; accuracy against them measures shortcut-breaking behaviour of the shipped matcher, not verified product correctness.",
            "B assumption: a normalized-reference edit distance of 1-2 is taken to mean different products. Retailer typos or format quirks of the same product can also produce distance 1-2, so some B 'errors' may be correct matches; inspect titles/refs in the error list.",
            "A assumes any capacity/finish/edition/spin conflict under an identical exact_key means different variants (label 0); a noisy retailer title (e.g. wrong capacity token) can create a false conflict.",
            "D assumes normalized-reference equality with only raw format differences means same product (label 1); it does not exclude conflicts on dimensions/power/energy_class, and only 4-spec-conflicting pairs are excluded (claimed by A).",
            "C is unlabeled: prepared_reference is empty on one/both sides in matching_review_run11/review_candidates.csv. Only the model probability distribution is reported; no accuracy, FP or FN is defined for C.",
            "Disjointness is pair-level: no hard-test unordered pair appears in the intake CSV or in another hard set, but individual listings may also occur in intake pairs with other partners.",
            "Sets are built from the same run14 eligible population the shipped matcher was trained around (run11 intake); this is a hard constructed probe, not an external or future-data validation.",
            "Prediction uses the shipped matcher_pipeline.joblib (PairFeatures + classifier) at threshold 0.5; probabilities are model scores, not calibrated error rates on these constructed sets.",
        ],
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for name in ("A", "B", "C", "D"):
        m = summaries[name]["metrics"] if "metrics" in summaries[name] else summaries[name]
        if name == "C":
            print(f"C (unlabeled): n={m['n']} mean_P={m['mean_probability']} ge_threshold_n={m['predicted_positive_n']}")
        else:
            print(f"{name}: n={m['n']} accuracy={m['accuracy']} mean_P={m['mean_probability']} FP={m.get('fp_n')} FN={m.get('fn_n')}")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
