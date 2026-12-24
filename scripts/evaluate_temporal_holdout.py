"""Temporal holdout evaluation for the same-listing next-check price-drop model.

Trains on labeled baselines dated on/before a cutoff and tests on baselines
after it, so the test period is strictly in the future relative to training.
Data come from ``scripts.train_next_check.build_dataset``, which already
applies the parser quarantine (electrokoban_v1 / electromall_v1) and keeps
clean labels only; this script adds no unquarantined rows and writes nothing
(no model saving, no database writes) -- it only prints a JSON report.

Fails closed: unless there are at least 20 positives overall, at least 5
positives in each split, and at least 2 classes in each split, it prints an
``insufficient_data`` JSON report and exits 2 without training anything.

Run from the repository root (pinned .venv):
    .venv/bin/python scripts/evaluate_temporal_holdout.py
    .venv/bin/python scripts/evaluate_temporal_holdout.py --db <path> --cutoff 2026-12-10
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from scripts.train_next_check import FEATURES, build_dataset, make_candidates, make_preprocessor
except Exception:  # run from inside scripts/
    from train_next_check import FEATURES, build_dataset, make_candidates, make_preprocessor  # type: ignore

DEFAULT_DB = ROOT / "data/processed/catalog_expanded_run14.sqlite"
MIN_POSITIVES_TOTAL = 20
MIN_POSITIVES_PER_SPLIT = 5


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Temporal holdout evaluation of the next-check price-drop model: "
            "train on baselines <= cutoff, test on baselines > cutoff. "
            "Fails closed (exit 2, insufficient_data JSON) until there are "
            ">=20 positives total and >=5 positives in each split."
        )
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Source SQLite database opened read-only (default: {DEFAULT_DB}).",
    )
    parser.add_argument(
        "--cutoff",
        type=lambda value: pd.Timestamp(value),
        default=None,
        help="Cutoff date: train baselines <= cutoff, test baselines > cutoff. "
        "Default: median labeled baseline_date_utc.",
    )
    parser.add_argument(
        "--min-positives-total",
        type=int,
        default=MIN_POSITIVES_TOTAL,
        help=f"Minimum positives overall to train/evaluate (default: {MIN_POSITIVES_TOTAL}).",
    )
    parser.add_argument(
        "--min-positives-per-split",
        type=int,
        default=MIN_POSITIVES_PER_SPLIT,
        help=f"Minimum positives required in each split (default: {MIN_POSITIVES_PER_SPLIT}).",
    )
    return parser.parse_args(argv)


def _split_counts(frame: pd.DataFrame) -> dict[str, object]:
    positives = int((frame["label"] == 1).sum()) if len(frame) else 0
    negatives = int((frame["label"] == 0).sum()) if len(frame) else 0
    classes = sorted(int(c) for c in frame["label"].unique()) if len(frame) else []
    return {
        "n": int(len(frame)),
        "positives": positives,
        "negatives": negatives,
        "classes": classes,
        "n_classes": len(classes),
    }


def _temporal_candidates() -> dict[str, Pipeline]:
    """Logistic regression + random forest templates, preprocessing in-pipeline.

    Uses ``make_candidates()`` clones where available; ``train_next_check``
    currently ships no random-forest candidate, so that one is assembled from
    its ``make_preprocessor`` (same convention as
    ``train_next_check_full.make_candidates``), keeping preprocessing inside
    the fitted pipeline either way.
    """
    candidates = make_candidates()
    selected: dict[str, Pipeline] = {}
    if "logistic_regression" in candidates:
        selected["logistic_regression"] = candidates["logistic_regression"]
    if "random_forest" in candidates:
        selected["random_forest"] = candidates["random_forest"]
    else:
        selected["random_forest"] = Pipeline(
            [
                ("preprocess", make_preprocessor(scale_numeric=False)),
                ("model", RandomForestClassifier(n_estimators=300, random_state=42, n_jobs=-1)),
            ]
        )
    return selected


def _metrics(y_true: np.ndarray, y_prob: np.ndarray) -> dict[str, object]:
    y_pred = (y_prob >= 0.5).astype(int)
    metrics: dict[str, object] = {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "precision_at_0.5": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall_at_0.5": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1_at_0.5": float(f1_score(y_true, y_pred, zero_division=0)),
        "brier": float(brier_score_loss(y_true, y_prob)),
        "confusion_matrix": confusion_matrix(y_true, y_pred, labels=[0, 1]).astype(int).tolist(),
    }
    # AP/AUC need both classes in the test split; the sufficiency gate
    # guarantees this, but stay defensive rather than crash on odd inputs.
    if len(np.unique(y_true)) == 2:
        metrics["average_precision"] = float(average_precision_score(y_true, y_prob))
        metrics["roc_auc"] = float(roc_auc_score(y_true, y_prob))
    else:
        metrics["average_precision"] = None
        metrics["roc_auc"] = None
    return metrics


def _evaluate_models(train: pd.DataFrame, test: pd.DataFrame) -> dict[str, dict[str, object]]:
    X_train = train.reindex(columns=FEATURES)
    X_test = test.reindex(columns=FEATURES)
    y_train = train["label"].astype(int).to_numpy()
    y_test = test["label"].astype(int).to_numpy()
    results: dict[str, dict[str, object]] = {}
    for name, template in _temporal_candidates().items():
        model = clone(template)
        model.fit(X_train, y_train)
        proba = model.predict_proba(X_test)
        classes = list(model.classes_)
        positive_column = classes.index(1) if 1 in classes else 1
        y_prob = proba[:, positive_column] if proba.shape[1] > positive_column else np.zeros(len(X_test))
        results[name] = _metrics(y_test, np.asarray(y_prob, dtype=float))
    return results


def evaluate(args: argparse.Namespace) -> tuple[dict[str, object], int]:
    labeled, _labels, _dataset = build_dataset(Path(args.db))

    dates = pd.to_datetime(labeled["baseline_date_utc"], errors="coerce") if len(labeled) else pd.Series(dtype="datetime64[ns]")
    valid_dates = dates.dropna()
    cutoff = args.cutoff if args.cutoff is not None else (valid_dates.median() if len(valid_dates) else None)
    cutoff_iso = None if cutoff is None or pd.isna(cutoff) else pd.Timestamp(cutoff).isoformat()

    if cutoff is None or pd.isna(cutoff) or not len(valid_dates):
        train = labeled.iloc[0:0]
        test = labeled.iloc[0:0]
    else:
        cutoff_ts = pd.Timestamp(cutoff)
        in_train = (dates <= cutoff_ts).fillna(False)
        train = labeled.loc[in_train]
        test = labeled.loc[~in_train & dates.notna()]

    train_counts = _split_counts(train)
    test_counts = _split_counts(test)
    total_positives = int((labeled["label"] == 1).sum()) if len(labeled) else 0
    total_negatives = int((labeled["label"] == 0).sum()) if len(labeled) else 0

    reasons: list[str] = []
    if total_positives < args.min_positives_total:
        reasons.append(
            f"only {total_positives} clean positive(s); need >= {args.min_positives_total} total"
        )
    for split_name, counts in (("train", train_counts), ("test", test_counts)):
        if int(counts["positives"]) < args.min_positives_per_split:  # type: ignore[arg-type]
            reasons.append(
                f"{split_name} split has only {counts['positives']} positive(s); "
                f"need >= {args.min_positives_per_split}"
            )
        if int(counts["n_classes"]) < 2:  # type: ignore[arg-type]
            reasons.append(f"{split_name} split has {counts['n_classes']} class(es); need >= 2")

    base_report: dict[str, object] = {
        "db": str(args.db),
        "cutoff": cutoff_iso,
        "cutoff_source": "argument" if args.cutoff is not None else "median_labeled_baseline_date_utc",
        "n_labeled": int(len(labeled)),
        "n_undated_or_missing": int(len(labeled) - len(valid_dates)),
        "positives_total": total_positives,
        "negatives_total": total_negatives,
        "train": train_counts,
        "test": test_counts,
        "requirements": {
            "min_positives_total": int(args.min_positives_total),
            "min_positives_per_split": int(args.min_positives_per_split),
            "min_classes_per_split": 2,
        },
    }

    if reasons:
        report = {
            "status": "insufficient_data",
            "message": (
                "Temporal holdout not run: insufficient clean labeled data. "
                + "; ".join(reasons)
                + ". Accumulate more labeled positives (panel collection) and re-run."
            ),
            "reasons": reasons,
            **base_report,
        }
        return report, 2

    report = {
        "status": "ok",
        "message": "Temporal holdout evaluated (train baselines <= cutoff, test baselines > cutoff).",
        **base_report,
        "models": _evaluate_models(train, test),
    }
    return report, 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report, exit_code = evaluate(args)
    print(json.dumps(report, indent=2, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
