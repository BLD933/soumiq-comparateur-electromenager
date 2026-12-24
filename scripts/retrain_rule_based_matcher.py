"""Retrain matching models on rule-validated products and compare with old artifact.

Labels are automated rule-validated groups (not independent human gold):
- positives: cross-retailer listing pairs inside each rule-validated product;
- negatives: deterministic same-brand/category hard negatives with different keys;
- splits: family-first grouped development/test and KFold, using
  appliance_compare.matching_evaluation.

The old model artifact is evaluated on the identical held-out test pairs.
A new artifact is written to a fresh output directory; the old one is untouched.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from itertools import combinations
from pathlib import Path
import random
import sys

import joblib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.matching_evaluation import (
    FEATURE_NAMES, PairFeatures, classification_metrics, evaluate_matching,
    learn_cosine_threshold,
)
from appliance_compare.normalize import normalize_reference, normalize_text
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_eligible(paths: list[Path]) -> tuple[dict[str, dict], dict]:
    rows: dict[str, dict] = {}
    sources = []
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(path)
        count = 0
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv_dict_reader(handle):
                if row.get("scope_status") != "in_scope":
                    continue
                listing_id = row["listing_id"]
                if listing_id in rows:
                    continue
                # Keep rows with usable identity in the labelled universe; bridge
                # rows outside pairs can still participate in family grouping.
                rows[listing_id] = dict(row)
                count += 1
        sources.append({"path": str(path), "sha256": file_sha256(path), "in_scope_rows_added": count})
    return rows, {"sources": sources, "unique_in_scope_listings": len(rows)}


def csv_dict_reader(handle):
    import csv
    return csv.DictReader(handle)


def identity_ok(row: dict) -> bool:
    brand = normalize_text(row.get("normalized_brand")) or ""
    reference = normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or ""
    title = (row.get("raw_title") or "").strip()
    if not (brand and reference and title):
        return False
    raw_model = normalize_reference(row.get("raw_model")) or ""
    prepared = normalize_reference(row.get("prepared_reference")) or ""
    if raw_model and prepared and raw_model != prepared:
        return False
    return True


def build_pairs(validated_path: Path, eligible: dict[str, dict], negatives_per_product: int, seed: int):
    import csv
    validated = list(csv.DictReader(validated_path.open(encoding="utf-8", newline="")))
    rng = random.Random(seed)
    group_of: dict[str, set[int]] = defaultdict(set)
    positive_pairs: dict[tuple[str, str], dict] = {}
    products = []
    skipped_products = 0
    for product_index, product in enumerate(validated):
        members = [lid for lid in (product.get("listing_ids") or "").split("|") if lid in eligible and identity_ok(eligible[lid])]
        members = sorted(set(members))
        by_retailer = defaultdict(list)
        for lid in members:
            by_retailer[eligible[lid]["retailer_id"]].append(lid)
            group_of[lid].add(product_index)
        if len(by_retailer) < 2:
            skipped_products += 1
            continue
        products.append((product_index, product, members))
        retailer_ids = sorted(by_retailer)
        for a_ret, b_ret in combinations(retailer_ids, 2):
            for a in by_retailer[a_ret]:
                for b in by_retailer[b_ret]:
                    pair_key = tuple(sorted((a, b)))
                    if pair_key in positive_pairs:
                        continue
                    positive_pairs[pair_key] = {
                        "listing_id_a": pair_key[0], "listing_id_b": pair_key[1], "label": 1,
                        "label_source": "rule_validated_v1",
                    }
    # Hard negative pool: same brand/category, different exact key, distinct retailers.
    universe_by_brand_cat = defaultdict(list)
    for lid, row in eligible.items():
        if not identity_ok(row):
            continue
        brand = normalize_text(row.get("normalized_brand")) or ""
        category = normalize_text(row.get("prepared_category")) or ""
        universe_by_brand_cat[(brand, category)].append(lid)

    def listing_key(lid: str):
        row = eligible[lid]
        return (
            normalize_text(row.get("normalized_brand")) or "",
            normalize_text(row.get("prepared_category")) or "",
            normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or "",
        )

    negative_pairs: dict[tuple[str, str], dict] = {}
    for product_index, product, members in products:
        product_keys = {listing_key(lid) for lid in members}
        candidate_lids = []
        for lid in members:
            row = eligible[lid]
            brand = normalize_text(row.get("normalized_brand")) or ""
            category = normalize_text(row.get("prepared_category")) or ""
            for other in universe_by_brand_cat.get((brand, category), []):
                if other in members or eligible[other]["retailer_id"] == row["retailer_id"]:
                    continue
                if group_of.get(other, set()) & group_of.get(lid, set()):
                    continue
                if listing_key(other) in product_keys:
                    continue
                # Avoid choosing an identical key from a different group.
                if listing_key(other) == listing_key(lid) and lid not in members:
                    continue
                pair_key = tuple(sorted((lid, other)))
                if pair_key in positive_pairs:
                    continue
                candidate_lids.append(pair_key)
        candidate_lids = sorted(set(candidate_lids))
        rng.shuffle(candidate_lids)
        for pair_key in candidate_lids[:negatives_per_product]:
            if pair_key in negative_pairs:
                continue
            if pair_key in positive_pairs:
                continue
            negative_pairs[pair_key] = {
                "listing_id_a": pair_key[0], "listing_id_b": pair_key[1], "label": 0,
                "label_source": "rule_validated_hard_negative",
            }
    # Fill quota if hard negatives are scarce with additional deterministic same-brand/category pairs.
    target_negatives = max(len(positive_pairs), 500)
    all_candidates = []
    for (brand, category), lids in sorted(universe_by_brand_cat.items()):
        lids = sorted(lids)
        if len(lids) < 2:
            continue
        for _ in range(min(len(lids) * 2, 2000)):
            if len(negative_pairs) >= target_negatives:
                break
            a, b = rng.sample(lids, 2)
            if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
                continue
            pair_key = tuple(sorted((a, b)))
            if pair_key in positive_pairs or pair_key in negative_pairs:
                continue
            if listing_key(a) == listing_key(b):
                continue
            if group_of.get(a, set()) & group_of.get(b, set()):
                continue
            negative_pairs[pair_key] = {
                "listing_id_a": pair_key[0], "listing_id_b": pair_key[1], "label": 0,
                "label_source": "rule_validated_hard_negative",
            }
        if len(negative_pairs) >= target_negatives:
            break
    pairs = [positive_pairs[key] for key in sorted(positive_pairs)] + [
        negative_pairs[key] for key in sorted(negative_pairs)
    ]
    rng.shuffle(pairs)
    stats = {
        "validated_products": len(validated),
        "products_used": len(products),
        "products_skipped_insufficient_identity_endpoints": skipped_products,
        "positive_pairs": len(positive_pairs),
        "negative_pairs": len(negative_pairs),
        "pairs_total": len(pairs),
        "negative_sampling": f"up to {negatives_per_product} same-brand/category hard negatives per validated product + quota",
    }
    return pairs, stats


def evaluate_old_model(old_artifact: Path, eligible: dict[str, dict], pairs: list[dict], test_pair_indices: list[int]):
    pipeline = joblib.load(old_artifact)
    test_pairs = [pairs[index] for index in test_pair_indices]
    features = pipeline["features"].transform(eligible, test_pairs)
    classifier = pipeline.get("classifier")
    if classifier is None:
        scores = features[:, 0]
        threshold = float(pipeline["threshold"])
    else:
        scores = classifier.predict_proba(features)[:, 1]
        threshold = float(pipeline.get("threshold", 0.5))
    labels = [pair["label"] for pair in test_pairs]
    metrics = classification_metrics(labels, scores, threshold)
    metrics["threshold"] = threshold
    metrics["test_pairs"] = len(test_pairs)
    return metrics


def train_and_save(args, eligible, pairs, evaluation, old_metrics, old_manifest, dataset_stats, inputs, output_dir: Path):
    model_names = ("tfidf_cosine", "logistic_regression", "hist_gradient_boosting")
    selected = max(model_names, key=lambda name: (
        evaluation["models"][name]["cv_mean_metrics"]["f1"],
        evaluation["models"][name]["cv_mean_metrics"]["precision"],
        -model_names.index(name),
    ))
    features = PairFeatures().fit(eligible, pairs)
    x = features.transform(eligible, pairs)
    y = np.asarray([pair["label"] for pair in pairs])
    if selected == "tfidf_cosine":
        threshold = learn_cosine_threshold(y, x[:, 0])
        pipeline = {"features": features, "classifier": None, "decision": "tfidf_cosine_threshold", "threshold": threshold}
    else:
        classifier = (
            make_pipeline(SimpleImputer(strategy="constant", fill_value=0, add_indicator=True, keep_empty_features=True),
                          StandardScaler(), LogisticRegression(max_iter=1000, random_state=args.seed))
            if selected == "logistic_regression" else
            HistGradientBoostingClassifier(max_iter=100, min_samples_leaf=5, early_stopping=False, random_state=args.seed)
        )
        classifier.fit(x, y)
        pipeline = {"features": features, "classifier": classifier,
                    "decision": "positive_probability_ge_0.5", "threshold": 0.5}
    model_dir = output_dir / "models"
    model_dir.mkdir(parents=True, exist_ok=False)
    artifact = model_dir / "matcher_pipeline.joblib"
    joblib.dump(pipeline, artifact)
    selected_metrics = evaluation["models"][selected]
    comparison = {}
    for name in model_names:
        comparison[name] = {
            "cv_mean_metrics": evaluation["models"][name]["cv_mean_metrics"],
            "test_metrics": evaluation["models"][name]["test"]["metrics"],
            "test_threshold": evaluation["models"][name]["test"]["threshold"],
        }
    comparison["old_model_on_new_heldout"] = old_metrics
    comparison["old_model_manifest_reported_metrics"] = old_manifest.get("metrics", {})
    manifest = {
        "feature_names": list(FEATURE_NAMES),
        "training_cutoff": None,
        "data_version": "rule_validated_535_v1_automated_not_human_gold",
        "label_rule_version": evaluation["schema_version"],
        "selected_model": selected,
        "metrics": selected_metrics,
        "prediction_status": "evaluated",
        "old_model_artifact": str(args.old_model),
        "old_model_test_on_new_split": old_metrics,
        "limits": (
            "Labels are automated rule-validated groups plus deterministic hard negatives, "
            "not independent human gold. The reference_equal feature is a construction "
            "shortcut for exact-reference groups; treat scores as comparative diagnostics, "
            "not deployment evidence."
        ),
        "limitations": (
            "Selected by grouped-CV F1 (never test labels); final refit includes former "
            "test pairs, so reported test metrics describe the pre-refit evaluation."
        ),
    }
    with (model_dir / "model_manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    report = {
        "schema_version": "rule_based_matching_evaluation_v1",
        "status": "evaluated",
        "label_provenance": "automated_rule_validated_v1_not_human_gold",
        "dataset": dataset_stats,
        "inputs": inputs,
        "protocol": evaluation.get("protocol", {}),
        "counts": evaluation.get("counts", {}),
        "partitions": {k: v for k, v in evaluation.get("partitions", {}).items()
                       if k in ("seed", "requested_cv_folds", "labelled_family_count", "held_out", "blocked_reasons")},
        "models": evaluation["models"],
        "model_comparison": comparison,
        "selected_model": selected,
        "old_model_test_on_new_split": old_metrics,
        "model_artifacts_written": [str(artifact), str(model_dir / "model_manifest.json")],
        "limitations": [
            "Automated rule-validated labels, not independent human gold; do not pass to --confirmed-annotations.",
            "reference_equal is a construction shortcut for exact-reference groups; scores are comparative diagnostics.",
            "Old model was evaluated on the identical held-out test pair indices from this new split.",
        ],
    }
    report["protocol"]["gold"] = "Automated rule-validated product groups (rule_validated_v1), NOT independent human confirmation."
    report["protocol"]["negatives"] = "Deterministic same-brand/category hard negatives with different exact keys; generated with seed."
    with (output_dir / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    with (output_dir / "model_comparison.json").open("x", encoding="utf-8") as stream:
        json.dump(comparison, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--validated-products", type=Path, required=True)
    parser.add_argument("--scoped-listings", type=Path, action="append", required=True)
    parser.add_argument("--old-model", type=Path, default=Path("data/processed/training_run14_v2_14/models/matcher_pipeline.joblib"))
    parser.add_argument("--old-manifest", type=Path, default=Path("data/processed/training_run14_v2_14/models/model_manifest.json"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cv-folds", type=int, default=3)
    parser.add_argument("--negatives-per-product", type=int, default=3)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {args.output_dir}")
    eligible, input_info = load_eligible(args.scoped_listings)
    pairs, dataset_stats = build_pairs(args.validated_products, eligible, args.negatives_per_product, args.seed)
    evaluation = evaluate_matching(eligible, pairs, seed=args.seed, n_splits=args.cv_folds)
    if evaluation["status"] != "evaluated":
        raise RuntimeError(f"evaluation blocked: {evaluation.get('blocked_reasons')}")
    old_metrics = evaluate_old_model(args.old_model, eligible, pairs,
                                     evaluation["partitions"]["held_out"]["test_pair_indices"])
    old_manifest = json.loads(args.old_manifest.read_text(encoding="utf-8")) if args.old_manifest.is_file() else {}
    args.output_dir.mkdir(parents=True, exist_ok=False)
    inputs = {
        "validated_products": {"path": str(args.validated_products), "sha256": file_sha256(args.validated_products)},
        "scoped_listings": input_info,
        "old_model": {"path": str(args.old_model), "sha256": file_sha256(args.old_model)},
        "seed": args.seed, "cv_folds": args.cv_folds,
    }
    report = train_and_save(args, eligible, pairs, evaluation, old_metrics, old_manifest, dataset_stats, inputs, args.output_dir)
    print(json.dumps({
        "status": report["status"],
        "selected_model": report["selected_model"],
        "dataset": dataset_stats,
        "selected_test_metrics": report["model_comparison"][report["selected_model"]]["test_metrics"],
        "old_model_test_on_new_split": old_metrics,
        "report": str(args.output_dir / "report.json"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
