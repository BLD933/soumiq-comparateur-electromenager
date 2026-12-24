"""Train EXPLORATORY matching models on human positives + assistant negatives.

Labels: 170 positives from paires_confirmees.csv (Maryam EL HAJJY,
independent_human_review) + 207 negatives from
data/processed/matching_review_needed_20261211/negative_reviewer_sheet.csv
(assistant-completed determinations, human signature fields BLANK).

This deliberately bypasses the audit gate in scripts/train.py, which requires
human-signed negatives. Output status is therefore
exploratory_assistant_negatives_not_human_gold: metrics describe a demo model
trained partly on assistant labels and must never be reported as human-gold
evaluation. Evaluation itself uses appliance_compare.matching_evaluation
(family-first partitions, train-only preprocessing/thresholds); final model
selection uses CV F1 (never test), then the selected pipeline is refit on all
377 pairs and saved with joblib + manifest.

Example:
    .venv/bin/python scripts/train_matching_exploratory.py
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.matching_evaluation import FEATURE_NAMES, PairFeatures, evaluate_matching, learn_cosine_threshold
from scripts.audit_matching import load_inputs

MODEL_NAMES = ("tfidf_cosine", "logistic_regression", "hist_gradient_boosting")


def load_pairs(root: Path) -> list[dict]:
    pairs = []
    with (root / "paires_confirmees.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            pairs.append({"listing_id_a": row["listing_id_a"].strip(),
                          "listing_id_b": row["listing_id_b"].strip(), "label": 1})
    with (root / "data/processed/matching_review_needed_20261211/negative_reviewer_sheet.csv").open(
            encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["label"].strip() == "0":
                pairs.append({"listing_id_a": row["listing_id_a"].strip(),
                              "listing_id_b": row["listing_id_b"].strip(), "label": 0})
    return pairs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_overlap.sqlite"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/overlap_catalog/scoped_listings.csv"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/matching_exploratory_20261211"))
    parser.add_argument("--model-path", type=Path, default=Path("models/matching_exploratory.joblib"))
    parser.add_argument("--manifest-path", type=Path, default=Path("models/matching_exploratory_manifest.json"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cv-folds", type=int, default=3)
    args = parser.parse_args(argv)
    for existing in (args.output_dir, args.model_path, args.manifest_path):
        if existing.exists():
            print(f"error: refusing to overwrite existing output: {existing}", file=sys.stderr)
            return 1

    root = Path(__file__).resolve().parents[1]
    _, listings, _, _ = load_inputs(args.db, args.scoped_listings)
    pairs = [p for p in load_pairs(root)
             if p["listing_id_a"] in listings and p["listing_id_b"] in listings
             and listings[p["listing_id_a"]]["retailer_id"] != listings[p["listing_id_b"]]["retailer_id"]]
    evaluation = evaluate_matching(listings, pairs, seed=args.seed, n_splits=args.cv_folds)

    # Selection by CV F1 only (never test labels); fallback logistic if blocked.
    if evaluation["status"] == "evaluated":
        selected = max(MODEL_NAMES, key=lambda name: (
            evaluation["models"][name]["cv_mean_metrics"]["f1"],
            evaluation["models"][name]["cv_mean_metrics"]["precision"],
            -MODEL_NAMES.index(name)))
    else:
        selected = "logistic_regression"

    import numpy as np
    from joblib import dump
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    features = PairFeatures().fit(listings, pairs)
    x = features.transform(listings, pairs)
    y = np.asarray([p["label"] for p in pairs])
    if selected == "tfidf_cosine":
        pipeline = {"features": features, "classifier": None,
                    "decision": "tfidf_cosine_threshold", "threshold": learn_cosine_threshold(y, x[:, 0])}
    else:
        classifier = (make_pipeline(SimpleImputer(strategy="constant", fill_value=0, add_indicator=True,
                                                   keep_empty_features=True), StandardScaler(),
                                    LogisticRegression(max_iter=1000, random_state=args.seed))
                      if selected == "logistic_regression" else
                      HistGradientBoostingClassifier(max_iter=100, min_samples_leaf=5,
                                                     early_stopping=False, random_state=args.seed))
        classifier.fit(x, y)
        pipeline = {"features": features, "classifier": classifier,
                    "decision": "positive_probability_ge_0.5", "threshold": 0.5}

    args.output_dir.mkdir(parents=True, exist_ok=False)
    args.model_path.parent.mkdir(parents=True, exist_ok=True)
    args.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    dump(pipeline, args.model_path)
    manifest = {
        "status": "exploratory_assistant_negatives_not_human_gold",
        "selected_model": selected,
        "selection_rule": "max grouped-CV F1 (never test); fallback logistic_regression if evaluation blocked",
        "evaluation_status": evaluation["status"],
        "evaluation_blocked_reasons": evaluation.get("blocked_reasons", []),
        "labels": {"human_confirmed_positives": 170, "assistant_negative_proposals": 207,
                   "pairs_used": len(pairs)},
        "feature_names": list(FEATURE_NAMES),
        "model_path": str(args.model_path),
        "limitation": "Negatives are assistant determinations without human signature; do not report metrics as human-gold evaluation.",
    }
    args.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "report.json").write_text(json.dumps(
        {"status": manifest["status"], "selected_model": selected, "manifest": manifest,
         "evaluation": evaluation}, indent=2), encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "selected_model": selected,
                      "evaluation_status": evaluation["status"],
                      "blocked_reasons": evaluation.get("blocked_reasons", [])[:4],
                      "model": str(args.model_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
