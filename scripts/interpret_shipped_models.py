"""Interpretation for the shipped matching and 15-day price models.

Writes ``data/processed/interpretation_shipped_models_20261224.json`` with:

* matching: exact linear (log-odds) contributions of the shipped rule-based
  LogisticRegression matcher on its held-out test pairs, plus permutation
  importance (neg log-loss), aggregated to the 29 raw pair features;
* price: permutation importance (neg log-loss) of the shipped external15 v5
  calibrated ensemble on the chronological holdout baselines.

The shap library is not required; the matching decomposition is explicitly
labelled as a linear decomposition (mathematically equal to LinearExplainer
SHAP for a linear model), not as a shap-library output.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from appliance_compare.matching_evaluation import FEATURE_NAMES, PairFeatures  # noqa: E402
from scripts.retrain_rule_based_matcher import build_pairs, load_eligible  # noqa: E402
from scripts.train_external15 import (  # noqa: E402
    CATEGORICAL_FEATURES, NUMERIC_FEATURES, build_baselines, chronological_splits,
)

DEFAULT_OUTPUT = ROOT / "data/processed/interpretation_shipped_models_20261224.json"
MATCHER_REPORT = ROOT / "data/processed/training_rule_based_535_v1/report.json"
MATCHER_MODEL = ROOT / "data/processed/training_rule_based_535_v1/models/matcher_pipeline.joblib"
PRICE_MODEL = ROOT / "models/external15_price_drop_v5.joblib"
PRICE_MANIFEST = ROOT / "models/external15_price_drop_v5_manifest.json"
PRICE_PANEL = ROOT / "data/processed/external15/panel.csv"


def _f(value) -> float:
    return float(value)


def matching_interpretation(seed: int, repeats: int) -> dict:
    report = json.loads(MATCHER_REPORT.read_text(encoding="utf-8"))
    inputs = report["inputs"]
    validated_path = ROOT / inputs["validated_products"]["path"]
    scoped_paths = [ROOT / source["path"] for source in inputs["scoped_listings"]["sources"]]
    missing_inputs = [str(p.relative_to(ROOT)) for p in scoped_paths if not p.is_file()]
    if missing_inputs:
        all_scoped = sorted(ROOT.glob("data/processed/**/scoped_listings.csv"))
        seen = set(scoped_paths)
        scoped_paths = [p for p in scoped_paths if p.is_file()] + [p for p in all_scoped if p not in seen]
    eligible, _ = load_eligible(scoped_paths)
    pairs, stats = build_pairs(validated_path, eligible, 3, int(inputs.get("seed", 42)))
    exact_split = len(pairs) == report["counts"]["pairs"]
    y = np.asarray([pair["label"] for pair in pairs], dtype=int)
    bundle = joblib.load(MATCHER_MODEL)
    features = bundle["features"]
    classifier = bundle["classifier"]
    x = np.asarray(features.transform(eligible, pairs), dtype=float)
    if x.shape[1] != len(FEATURE_NAMES):
        raise ValueError(f"unexpected feature matrix shape {x.shape}")

    if exact_split:
        test_indices = np.asarray(report["partitions"]["held_out"]["test_pair_indices"], dtype=int)
    else:
        # Missing scoped exports: explain the available reconstructed pairs and say so.
        test_indices = np.arange(len(pairs), dtype=int)
    x_test, y_test = x[test_indices], y[test_indices]
    imputer = classifier.named_steps["simpleimputer"]
    scaler = classifier.named_steps["standardscaler"]
    lr = classifier.named_steps["logisticregression"]
    coef = np.ravel(lr.coef_).astype(float)
    x_test_scaled = np.asarray(classifier[:-1].transform(x_test), dtype=float)
    indicator_src = [int(i) for i in imputer.indicator_.features_]
    contributions = coef * (x_test_scaled - x_test_scaled.mean(axis=0))
    raw_contrib = contributions[:, :len(FEATURE_NAMES)].copy()
    n_raw = len(FEATURE_NAMES)
    for k, src in enumerate(indicator_src):
        raw_contrib[:, src] += contributions[:, n_raw + k]
    decision = lr.decision_function(x_test_scaled)
    expected = float(np.ravel(lr.decision_function(x_test_scaled.mean(axis=0, keepdims=True)))[0])
    additivity = float(np.max(np.abs(raw_contrib.sum(axis=1) + expected - decision)))

    perm = permutation_importance(classifier, x_test, y_test, n_repeats=repeats,
                                  random_state=seed, scoring="neg_log_loss")
    rows = []
    for j, name in enumerate(FEATURE_NAMES):
        rows.append({
            "feature": name,
            "mean_abs_linear_contribution_log_odds": _f(np.abs(raw_contrib[:, j]).mean()),
            "permutation_importance_neg_log_loss_mean": _f(perm.importances_mean[j]),
            "permutation_importance_neg_log_loss_std": _f(perm.importances_std[j]),
            "missing_rate_test": _f(np.isnan(x_test[:, j]).mean()),
        })
    rows.sort(key=lambda r: r["mean_abs_linear_contribution_log_odds"], reverse=True)
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    test_scores = classifier.predict_proba(x_test)[:, 1]
    return {
        "model": str(MATCHER_MODEL.relative_to(ROOT)),
        "label_provenance": report["label_provenance"],
        "dataset": stats,
        "missing_scoped_inputs": missing_inputs,
        "exact_training_split_reconstructed": exact_split,
        "evaluation_pairs": "held-out test pairs" if exact_split else "all reconstructed rule-validated pairs (subset)",
        "test_pairs": int(len(test_indices)),
        "test_positive": int(y_test.sum()),
        "test_average_precision": _f(average_precision_score(y_test, test_scores)),
        "test_roc_auc": _f(roc_auc_score(y_test, test_scores)),
        "method": "exact linear log-odds decomposition (LinearExplainer-equivalent, shap library not required) "
                  "plus permutation importance (scoring neg_log_loss) on the evaluation pairs",
        "linear_decomposition_additivity_max_abs_error": additivity,
        "top_features": rows[:15],
        "all_features": rows,
    }


def price_interpretation(seed: int, repeats: int, max_rows: int) -> dict:
    manifest = json.loads(PRICE_MANIFEST.read_text(encoding="utf-8"))
    panel = pd.read_csv(PRICE_PANEL, parse_dates=["day"])
    if set(panel.currency.astype(str).str.upper()) != {"MAD"}:
        raise ValueError("price panel must be MAD-only")
    baselines = build_baselines(panel)
    holdout = chronological_splits(baselines)["segments"]["holdout"]
    features = NUMERIC_FEATURES + CATEGORICAL_FEATURES
    if len(holdout) > max_rows:
        holdout = holdout.sample(n=max_rows, random_state=seed).sort_values("day")
    model = joblib.load(PRICE_MODEL)
    x, y = holdout[features], holdout["label"].to_numpy()
    proba = model.predict_proba(x)[:, 1]
    perm = permutation_importance(model, x, y, n_repeats=repeats, random_state=seed,
                                  scoring="neg_log_loss")
    rows = [{
        "feature": name,
        "permutation_importance_neg_log_loss_mean": _f(perm.importances_mean[j]),
        "permutation_importance_neg_log_loss_std": _f(perm.importances_std[j]),
    } for j, name in enumerate(features)]
    rows.sort(key=lambda r: r["permutation_importance_neg_log_loss_mean"], reverse=True)
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return {
        "model": str(PRICE_MODEL.relative_to(ROOT)),
        "panel": str(PRICE_PANEL.relative_to(ROOT)),
        "panel_sha256": manifest["panel_sha256"],
        "selected_model": manifest["selected_model"],
        "holdout_rows_used": int(len(x)),
        "holdout_rows_total": int(len(holdout)),
        "holdout_average_precision_sample": _f(average_precision_score(y, proba)),
        "holdout_roc_auc_sample": _f(roc_auc_score(y, proba)),
        "method": f"permutation importance (scoring neg_log_loss, n_repeats={repeats}) "
                  f"on a deterministic chronological holdout sample (max {max_rows} rows)",
        "top_features": rows[:15],
        "all_features": rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-rows", type=int, default=1500)
    args = parser.parse_args(argv)
    output = {
        "generated_at_utc": "2026-12-24",
        "matching": matching_interpretation(args.seed, args.repeats),
        "price": price_interpretation(args.seed, args.repeats, args.max_rows),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("matching top features:")
    for row in output["matching"]["top_features"][:8]:
        print("  ", row["feature"], row["mean_abs_linear_contribution_log_odds"], row["permutation_importance_neg_log_loss_mean"])
    print("price top features:")
    for row in output["price"]["top_features"][:8]:
        print("  ", row["feature"], row["permutation_importance_neg_log_loss_mean"])
    print("wrote", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
