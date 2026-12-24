"""Full course-protocol trainer for the exploratory next-check price-drop model.

Protocol (Course Lab_05 TP2+TP3, adapted to grouped data):
1. Grouped stratified holdout (by listing): fold 0 of StratifiedGroupKFold is the
   test set, opened once at the end. Same listing never crosses train/test.
2. On the train partition only: 5-fold grouped cross-validation comparing a
   dummy baseline, Logistic Regression, Random Forest and HistGradientBoosting,
   scored with accuracy / balanced accuracy / F1 / average precision / ROC-AUC /
   Brier (course metrics plus imbalance-aware ranking metrics).
3. RandomizedSearchCV per real model family on the train partition
   (grouped CV, scoring="f1"), refit on full train partition.
4. Selected family = best train-CV F1 (ties: average precision, then balanced
   accuracy). Test set evaluated once: metrics, confusion matrix (raw and
   row-normalized), classification report, permutation importance (F1, 5 repeats).
5. Selected configuration refit on 100% of labeled rows, saved with joblib plus
   a model-card manifest; reload assert checks identical predictions.

Target remains the exploratory same-listing next-check rule
(>=10% drop within <=3 days), NOT the brief's 15-day cross-retailer target,
for which zero supported outcomes exist. Status stays
exploratory_not_validated: labeled positives are few and no temporal holdout exists.
Quarantined parsers (see scripts/train_next_check.py) are excluded from labels.

Example:
    .venv/bin/python scripts/train_next_check_full.py
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import loguniform, randint
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import RandomizedSearchCV, StratifiedGroupKFold, cross_validate
from sklearn.pipeline import Pipeline

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.next_check import NEXT_CHECK_RULE_VERSION
from scripts.train_next_check import FEATURES, build_dataset, make_preprocessor

SEED = 42
SCORING = {
    "accuracy": "accuracy",
    "balanced_accuracy": "balanced_accuracy",
    "f1": "f1",
    "average_precision": "average_precision",
    "roc_auc": "roc_auc",
    "neg_brier": "neg_brier_score",
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default="data/processed/catalog_expanded_run2.sqlite")
    parser.add_argument("--output-dir", default="data/processed/next_check_full_20261211")
    parser.add_argument("--model-path", default="models/next_check_full.joblib")
    parser.add_argument("--manifest-path", default="models/next_check_full_manifest.json")
    return parser.parse_args(argv)


def make_candidates() -> dict[str, Pipeline]:
    return {
        "dummy_prior": Pipeline(
            [("preprocess", make_preprocessor(scale_numeric=False)), ("model", DummyClassifier(strategy="prior"))]
        ),
        "logistic_regression": Pipeline(
            [("preprocess", make_preprocessor(scale_numeric=True)),
             ("model", LogisticRegression(max_iter=1000, random_state=SEED))]
        ),
        "random_forest": Pipeline(
            [("preprocess", make_preprocessor(scale_numeric=False)),
             ("model", RandomForestClassifier(n_estimators=300, random_state=SEED, n_jobs=-1))]
        ),
        "hist_gradient_boosting": Pipeline(
            [("preprocess", make_preprocessor(scale_numeric=False)),
             ("model", HistGradientBoostingClassifier(random_state=SEED))]
        ),
    }


def make_search_spaces() -> dict[str, dict]:
    return {
        "logistic_regression": {"model__C": loguniform(0.01, 10), "model__class_weight": [None, "balanced"]},
        "random_forest": {
            "model__max_depth": [None, 4, 8, 12, 20],
            "model__min_samples_leaf": randint(1, 10),
            "model__class_weight": [None, "balanced_subsample"],
        },
        "hist_gradient_boosting": {
            "model__learning_rate": loguniform(0.03, 0.3),
            "model__max_leaf_nodes": randint(7, 63),
            "model__min_samples_leaf": randint(5, 40),
            "model__l2_regularization": loguniform(1e-3, 10),
        },
    }


def prob_positive(model, X: pd.DataFrame) -> np.ndarray:
    proba = model.predict_proba(X)
    return proba[:, list(model.classes_).index(1)]


def metric_set(y_true: np.ndarray, y_prob: np.ndarray) -> dict[str, float]:
    y_pred = (y_prob >= 0.5).astype(int)
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
        "precision_at_0.5": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall_at_0.5": float(recall_score(y_true, y_pred, zero_division=0)),
        "average_precision": float(average_precision_score(y_true, y_prob)) if len(set(y_true)) > 1 else None,
        "roc_auc": float(roc_auc_score(y_true, y_prob)) if len(set(y_true)) > 1 else None,
        "brier": float(brier_score_loss(y_true, y_prob)),
    }


def cv_means(result) -> dict[str, float]:
    out = {}
    for key in SCORING:
        values = result[f"test_{key}"]
        out[key] = float(np.mean(values))
        out[f"{key}_std"] = float(np.std(values))
    out["neg_brier"] = -out["neg_brier"]
    out["brier"] = out.pop("neg_brier")
    out["brier_std"] = out.pop("neg_brier_std")
    return out


def select_family(cv_table: dict[str, dict]) -> str:
    ranked = sorted(
        cv_table,
        key=lambda name: (cv_table[name]["f1"], cv_table[name]["average_precision"], cv_table[name]["balanced_accuracy"]),
        reverse=True,
    )
    return ranked[0]


def train(args: argparse.Namespace) -> dict[str, object]:
    db_path, output_dir = Path(args.db), Path(args.output_dir)
    model_path, manifest_path = Path(args.model_path), Path(args.manifest_path)
    for existing in (output_dir, model_path, manifest_path):
        if existing.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {existing}")

    labeled, _labels, _dataset = build_dataset(db_path)
    X, y = labeled[FEATURES].copy(), labeled["label"].to_numpy(dtype=int)
    groups = labeled["listing_id"]

    # 1) Grouped stratified holdout: fold 0 = test, opened once below.
    splitter = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED)
    folds = list(splitter.split(X, y, groups))
    test_idx = np.array(folds[0][1])
    train_idx = np.array(folds[0][0])
    assert not set(groups.iloc[train_idx]) & set(groups.iloc[test_idx]), "listing leakage across holdout"
    X_train, y_train, groups_train = X.iloc[train_idx], y[train_idx], groups.iloc[train_idx]
    X_test, y_test = X.iloc[test_idx], y[test_idx]
    train_folds = list(StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED).split(X_train, y_train, groups_train))

    # 2) Untuned candidate comparison on train partition only.
    candidates = make_candidates()
    cv_table: dict[str, dict] = {}
    for name, model in candidates.items():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            result = cross_validate(model, X_train, y_train, cv=train_folds, scoring=SCORING, n_jobs=-1)
        cv_table[name] = cv_means(result)

    # 3) RandomizedSearchCV per real family on train partition (f1), refit=True.
    searches = {}
    for name, space in make_search_spaces().items():
        search = RandomizedSearchCV(
            candidates[name], space, n_iter=10, cv=train_folds, scoring="f1",
            random_state=SEED, n_jobs=-1, refit=True,
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            search.fit(X_train, y_train)
        searches[name] = search
        cv_table[name]["tuned_best_cv_f1"] = float(search.best_score_)
        cv_table[name]["best_params"] = {k: (float(v) if isinstance(v, float) else v) for k, v in search.best_params_.items()}

    tuned_table = {name: {**cv_table[name], "f1": cv_table[name]["tuned_best_cv_f1"]} for name in searches}
    selected = select_family(tuned_table)
    final_train_model = searches[selected].best_estimator_

    # 4) Test opened once.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        test_prob = prob_positive(final_train_model, X_test)
        permutation = permutation_importance(
            final_train_model, X_test, y_test, scoring="f1", n_repeats=5, random_state=SEED, n_jobs=-1
        )
    test_pred = (test_prob >= 0.5).astype(int)
    test_metrics = metric_set(y_test, test_prob)
    importance = sorted(
        ({"feature": name, "importance_mean": float(m), "importance_std": float(s)}
         for name, m, s in zip(FEATURES, permutation.importances_mean, permutation.importances_std)),
        key=lambda row: row["importance_mean"], reverse=True,
    )

    # 5) Refit selected configuration on 100% of labeled rows for deployment.
    deployed = clone(final_train_model)
    deployed.fit(X, y)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(deployed, model_path)
    reloaded = joblib.load(model_path)
    assert (reloaded.predict(X) == deployed.predict(X)).all(), "reload prediction mismatch"

    manifest: dict[str, object] = {
        "status": "exploratory_not_validated",
        "protocol_version": "course_tp2_tp3_grouped_v1",
        "rule_version": NEXT_CHECK_RULE_VERSION,
        "target": "same listing, first next recorded valid check within 3 days, price <=90% of baseline -> 1",
        "brief_target_deviation": "Not the brief 15-day cross-retailer market-minimum target; zero supported 15-day outcomes exist in snapshot.",
        "database_path": str(db_path),
        "model_path": str(model_path),
        "selected_family": selected,
        "selection_rule": "best train-partition grouped-CV F1 after RandomizedSearchCV; ties by average precision, then balanced accuracy; test not used for selection",
        "counts": {
            "labeled": int(len(y)), "positive": int(y.sum()), "negative": int((1 - y).sum()),
            "train_rows": int(len(y_train)), "train_positive": int(y_train.sum()),
            "test_rows": int(len(y_test)), "test_positive": int(y_test.sum()),
            "distinct_listings": int(groups.nunique()),
            "train_test_listing_overlap": 0,
        },
        "dates": {
            "baseline_labeled_min": str(labeled["baseline_date_utc"].min()),
            "baseline_labeled_max": str(labeled["baseline_date_utc"].max()),
        },
        "holdout": {"method": "StratifiedGroupKFold(5, shuffle, seed=42) fold 0 by listing_id", "test_listing_count": int(groups.iloc[test_idx].nunique())},
        "cv_on_train_untuned": cv_table,
        "test_metrics_once": test_metrics,
        "test_confusion_matrix": confusion_matrix(y_test, test_pred, labels=[0, 1]).tolist(),
        "test_confusion_matrix_row_normalized": confusion_matrix(y_test, test_pred, labels=[0, 1], normalize="true").tolist(),
        "test_classification_report": classification_report(y_test, test_pred, labels=[0, 1], output_dict=True, zero_division=0),
        "permutation_importance_test_f1": importance,
        "features": list(FEATURES),
        "limitations": [
            "Exploratory only: very few labeled positives (see counts), tiny grouped test fold; metrics unstable, support no buy/wait recommendation.",
            "No temporal holdout: labeled baselines span only a few December 2026 dates.",
            "Same-listing next-check target, not the original 15-day cross-retailer market-minimum target.",
            "promotion_flag_latest is effectively uninformative (missing in snapshot); permutation importance on a tiny test fold is noisy.",
            "Prices used as recorded in MAD cents; no tax/shipping/promotion normalization.",
            "Deployed artifact refit on 100% labeled rows with the CV-selected configuration; test metrics describe the train-fit twin, opened once.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / "report.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output_dir / "report.md").write_text(render_report(manifest), encoding="utf-8")
    return manifest


def render_report(m: dict[str, object]) -> str:
    lines = [
        "# Full-protocol next-check price-drop model (exploratory)",
        "",
        f"Status: `{m['status']}` · protocol `{m['protocol_version']}` · rule `{m['rule_version']}`",
        f"Selected family: `{m['selected_family']}`",
        "",
        "## Counts",
        *[f"- {k}: {v}" for k, v in m["counts"].items()],  # type: ignore[union-attr]
        "",
        "## Train CV (untuned, grouped)",
        "",
        "| model | accuracy | balanced acc | F1 | AP | ROC-AUC | Brier | tuned CV F1 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in m["cv_on_train_untuned"].items():  # type: ignore[union-attr]
        lines.append(
            f"| {name} | {row['accuracy']:.3f} | {row['balanced_accuracy']:.3f} | {row['f1']:.3f} "
            f"| {row['average_precision']:.3f} | {row['roc_auc']:.3f} | {row['brier']:.3f} | {row.get('tuned_best_cv_f1', float('nan')):.3f} |"
        )
    t = m["test_metrics_once"]  # type: ignore[assignment]
    lines += [
        "",
        "## Test (opened once, grouped holdout)",
        "",
        *[f"- {k}: {v:.3f}" if isinstance(v, float) else f"- {k}: {v}" for k, v in t.items()],
        "",
        f"Confusion matrix [TN FP; FN TP]: {m['test_confusion_matrix']}",
        "",
        "## Permutation importance on test (F1 drop)",
        "",
        *[f"- {r['feature']}: {r['importance_mean']:.3f} ± {r['importance_std']:.3f}" for r in m["permutation_importance_test_f1"]],  # type: ignore[union-attr]
        "",
        "## Limitations",
        *[f"- {item}" for item in m["limitations"]],  # type: ignore[union-attr]
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest = train(args)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": manifest["status"], "selected_family": manifest["selected_family"],
                      "test_metrics": manifest["test_metrics_once"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
