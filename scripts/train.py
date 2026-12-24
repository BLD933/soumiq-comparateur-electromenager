"""Train leakage-safe matching models only from audit-gated human labels.

Example:
    .venv/bin/python scripts/train.py --confirmed-annotations human_review_compact_REMPLI.csv \
        --output-dir data/processed/training_run

Every run reserves a new output directory. Invalid or insufficient labels produce
only an insufficiency report; unreviewed rows are never converted to negatives.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.matching_evaluation import evaluate_matching, load_confirmed_pairs
from scripts.audit_matching import load_inputs


def _write_report(path: Path, report: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_topup.sqlite"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/matching_review_topup/scoped_listings.csv"))
    parser.add_argument("--confirmed-annotations", type=Path, default=Path("human_review_compact_REMPLI.csv"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cv-folds", type=int, default=3)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {args.output_dir}")

    args.output_dir.mkdir(parents=True, exist_ok=False)
    report = {
        "status": "insufficient_data",
        "blocked_reasons": [],
        "confirmed_annotations": str(args.confirmed_annotations),
        "model_artifacts_written": [],
        "price": {"status": "insufficient_data", "supported_15_day_labels": 0,
                  "blocked_reasons": ["zero supported 15-day labels"]},
    }
    try:
        _, eligible, _, _ = load_inputs(args.db, args.scoped_listings)
        pairs, audit = load_confirmed_pairs(args.confirmed_annotations, eligible)
        report["confirmation_intake"] = audit
        labels = {pair["label"] for pair in pairs}
        if labels != {0, 1}:
            report["blocked_reasons"] = [
                "only one target class present; no confirmed negatives for binary evaluation"
                if labels == {1} else "both independently confirmed target classes are required"
            ]
        else:
            evaluation = evaluate_matching(eligible, pairs, seed=args.seed, n_splits=args.cv_folds)
            report["matching_evaluation"] = evaluation
            if evaluation["status"] != "evaluated":
                report["blocked_reasons"] = evaluation["blocked_reasons"]
            else:
                _train_and_save(args, eligible, pairs, evaluation, report)
    except ValueError as error:
        report["blocked_reasons"] = [
            "confirmation audit gate rejected the annotation CSV; unreviewed rows with blank labels prevent exact-gate validation",
            f"confirmation_gate_error: {error}",
        ]
        report["confirmation_intake"] = {"status": "rejected", "error": str(error)}

    _write_report(args.output_dir / "report.json", report)
    print(json.dumps({"status": report["status"], "report": str(args.output_dir / "report.json"),
                      "blocked_reasons": report["blocked_reasons"],
                      "model_artifacts_written": report["model_artifacts_written"]},
                     ensure_ascii=False, indent=2))
    return 0


def _train_and_save(args, listings, pairs, evaluation, report):
    """Train and persist only after all grouped evaluation gates have passed."""
    from joblib import dump
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from appliance_compare.matching_evaluation import FEATURE_NAMES, PairFeatures, learn_cosine_threshold

    model_names = ("tfidf_cosine", "logistic_regression", "hist_gradient_boosting")
    # Selection by grouped-CV F1 only (never test labels); refit below includes test.
    selected = max(model_names, key=lambda name: (
        evaluation["models"][name]["cv_mean_metrics"]["f1"],
        evaluation["models"][name]["cv_mean_metrics"]["precision"],
        -model_names.index(name)))
    features = PairFeatures().fit(listings, pairs)
    x = features.transform(listings, pairs)
    y = np.asarray([pair["label"] for pair in pairs])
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

    model_dir = args.output_dir / "models"
    evaluation_dir = args.output_dir / "data" / "processed" / "evaluation"
    model_dir.mkdir(parents=True, exist_ok=False)
    evaluation_dir.mkdir(parents=True, exist_ok=False)
    artifact = model_dir / "matcher_pipeline.joblib"
    dump(pipeline, artifact)
    manifest = {
        "feature_names": list(FEATURE_NAMES), "training_cutoff": max(
            pair.get("reviewed_at_utc", "") for pair in pairs) if pairs else None,
        "data_version": "audit-gated-confirmed-annotations",
        "label_rule_version": evaluation["schema_version"], "selected_model": selected,
        "metrics": evaluation["models"][selected], "prediction_status": "evaluated",
        "limitations": ("Selected by grouped-CV F1 (never test labels); final refit includes "
                        "former test pairs, so reported test metrics describe the pre-refit "
                        "evaluation, not the shipped refit artifact."),
    }
    with (model_dir / "model_manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    with (evaluation_dir / "matching_metrics.json").open("x", encoding="utf-8") as stream:
        json.dump(evaluation, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    report["status"] = "evaluated"
    report["blocked_reasons"] = []
    report["model_artifacts_written"] = [str(artifact), str(model_dir / "model_manifest.json")]


if __name__ == "__main__":
    raise SystemExit(main())
