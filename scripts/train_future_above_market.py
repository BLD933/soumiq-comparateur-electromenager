"""Train an exploratory FUTURE cross-retailer above-market position model.

Target ``future_above_market_10pct_next_check_v1``: unit = (listing, baseline
UTC date t) with a recorded next check t' (gap 1-3d, both available, valid
integer cents -- exactly the labeled rows of
``scripts.train_next_check.build_dataset``). y=1 iff at t' the listing's own
price is >= 1.10 x the cross-retailer competitor minimum at t'.

Competitor scope is exactly the computation reused from
``scripts.competitor_features.build_competitor_features`` (the same code that
produces competitor features inside ``build_dataset``):

* groups from the run11 intake file
  ``data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv``
  via ``load_intake_groups`` (canonical_group_id -> member listing_ids);
* competitors = OTHER members of every intake group the listing belongs to;
* each competitor price as-of a date = its latest valid daily-collapsed
  price at/before that date (available, positive; latest record per
  (listing, UTC day); quarantined parsers excluded);
* ``competitor_min_price_cents`` = minimum over priced competitors as-of,
  ``competitor_count`` = number priced; NaN if no/singleton group or none
  priced as-of.

Evaluated at t' here. If competitor_min at t' is unavailable or
competitor_count < 1 the label is NULL (pd.NA), never 0.

Headline features are leak-safe: they encode only the listing's own history
at/before t and stable listing metadata. Every baseline competitor/market
feature is excluded from the headline (see EXCLUDED_COMPETITOR_FEATURES);
an ablation adding them back is reported only as "autocorrelation leakage --
sensitivity only".

Status: exploratory_future_retailer_position_not_drop_prediction.
This is NOT a price-drop prediction and NOT brief target-2 (15-day >=10% drop).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.competitor_features import build_competitor_features, load_intake_groups  # noqa: E402
from scripts.train_next_check import (  # noqa: E402
    build_dataset,
    connect_read_only,
    load_observations,
    quarantine_observations,
)

TARGET_NAME = "future_above_market_10pct_next_check_v1"
RULE_VERSION = TARGET_NAME
STATUS = "exploratory_future_retailer_position_not_drop_prediction"
DEFAULT_DB = Path("data/processed/catalog_expanded_run14.sqlite")
DEFAULT_MODEL_PATH = Path("models/future_above_market_v1.joblib")
DEFAULT_MANIFEST_PATH = Path("models/future_above_market_manifest.json")
DEFAULT_CUTOFF = "2026-12-11"
ROOT = Path(__file__).resolve().parents[1]
GROUPS_PATH = ROOT / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv"

HEADLINE_NUMERIC_FEATURES = [
    "log_price",
    "n_prior_checks",
    "n_prior_valid",
    "days_since_first_seen",
    "prev_gap_days",
    "prev_change_pct",
    "price_vs_prior_mean_pct",
    "price_vs_prior_min_pct",
    "days_since_last_change",
    "promotion_flag_latest",
    "capacity_value",
]
CATEGORICAL_FEATURES = ["retailer_id", "category", "brand", "energy_class"]
FEATURES = HEADLINE_NUMERIC_FEATURES + CATEGORICAL_FEATURES

EXCLUDED_COMPETITOR_FEATURES = [
    "competitor_min_price_cents",
    "competitor_mean_price_cents",
    "price_above_market_pct",
    "price_rank_among_competitors",
    "market_price_dispersion_pct",
    "competitor_count",
    "competitor_recent_drop",
]
# Ablation only: headline + baseline (at t) competitor features.
ABLATION_FEATURES = FEATURES + EXCLUDED_COMPETITOR_FEATURES
ABLATION_LABEL = "autocorrelation leakage — sensitivity only"

MIN_POSITIVE = 20
MIN_POSITIVE_PER_SPLIT = 5

NON_CLAIMS = [
    "not a price-drop prediction",
    "not brief target-2 (15-day >=10% drop)",
    "predicts future cross-retailer position risk only",
    "intake-restricted population with competitor data",
    "exploratory_not_validated",
]

COMPETITOR_SCOPE = (
    "Intake groups from data/processed/matching_review_needed_20261211/"
    "confirmed_annotations_merged_run11_fullsign.csv via load_intake_groups "
    "(canonical_group_id -> member listing_ids). Competitors of a listing are "
    "the OTHER members of every intake group containing it. Each competitor "
    "price as-of date d is its latest valid daily-collapsed price at/before d "
    "(availability_status=='available', positive price, latest record per "
    "(listing, UTC day) after quarantine_observations removing "
    "electrokoban_v1/electromall_v1). competitor_min_price_cents at d is the "
    "minimum over priced competitors as-of d; competitor_count is their "
    "number; both undefined (NaN) for singleton/no-group listings or when no "
    "competitor is priced as-of. The label evaluates this identical "
    "computation at t' (next check date), not at t."
)


def _valid_int_cents(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number <= 0 or number != int(number):
        return None
    return int(number)


def future_above_market_label(next_price_cents: object, competitor_min_cents: object,
                              competitor_count: object = 1):
    """1 iff next_price >= 1.10 * competitor_min (exact integer arithmetic).

    Returns pd.NA (never 0) when the competitor minimum at t' is unavailable,
    competitor_count < 1, or either price is not a valid positive integer
    cent amount. Boundary (exactly 1.10x) is positive: 10*price >= 11*min.
    """
    price = _valid_int_cents(next_price_cents)
    cmin = _valid_int_cents(competitor_min_cents)
    try:
        count = float(competitor_count)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return pd.NA
    if price is None or cmin is None or math.isnan(count) or count < 1:
        return pd.NA
    return 1 if price * 10 >= cmin * 11 else 0


def derive_future_labels(db_path: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Labeled pairs from build_dataset(run14 by default) + competitor-at-t'.

    Returns (frame_with_future_label_and_all_pairs_counts_frame, all_pairs, raw_labels).
    ``frame`` rows = next-check labeled pairs joined to competitor features
    computed at their next_check_date_utc; future_label is pd.NA when the
    competitor minimum at t' is unavailable.
    """
    labeled, labels, _dataset = build_dataset(db_path)
    with connect_read_only(db_path) as con:
        observations = quarantine_observations(load_observations(con))
    groups = load_intake_groups(GROUPS_PATH)
    baselines = (
        labeled[["listing_id", "next_check_date_utc"]]
        .drop_duplicates()
        .rename(columns={"next_check_date_utc": "baseline_date_utc"})
    )
    comp_next = build_competitor_features(observations, groups, baselines=baselines)
    comp_next = comp_next.rename(
        columns={
            "baseline_date_utc": "next_check_date_utc",
            "competitor_min_price_cents": "future_competitor_min_price_cents",
            "competitor_mean_price_cents": "future_competitor_mean_price_cents",
            "competitor_count": "future_competitor_count",
        }
    )[["listing_id", "next_check_date_utc", "future_competitor_min_price_cents",
       "future_competitor_mean_price_cents", "future_competitor_count"]]
    frame = labeled.merge(comp_next, on=["listing_id", "next_check_date_utc"],
                          how="left", validate="many_to_one")
    frame["future_label"] = [
        future_above_market_label(p, m, c)
        for p, m, c in zip(frame["next_price_cents"], frame["future_competitor_min_price_cents"],
                           frame["future_competitor_count"])
    ]
    return frame, labeled, labels


def make_preprocessor(features: list[str], scale_numeric: bool) -> ColumnTransformer:
    numeric = [f for f in features if f in HEADLINE_NUMERIC_FEATURES + EXCLUDED_COMPETITOR_FEATURES]
    categorical = [f for f in features if f in CATEGORICAL_FEATURES]
    steps: list[tuple[str, object]] = [("imputer", SimpleImputer(strategy="median"))]
    if scale_numeric:
        steps.append(("scaler", StandardScaler()))
    transformers: list[tuple[str, object, list[str]]] = []
    if numeric:
        transformers.append(("num", Pipeline(steps), numeric))
    if categorical:
        transformers.append(("cat", Pipeline([
            ("imputer", SimpleImputer(strategy="constant", fill_value="missing")),
            ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]), categorical))
    return ColumnTransformer(transformers)


def make_candidates(features: list[str]) -> dict[str, Pipeline]:
    return {
        "dummy_prior": Pipeline([("preprocess", make_preprocessor(features, scale_numeric=False)),
                                 ("model", DummyClassifier(strategy="prior"))]),
        "logistic_regression": Pipeline([("preprocess", make_preprocessor(features, scale_numeric=True)),
                                         ("model", LogisticRegression(max_iter=1000))]),
        "hist_gradient_boosting": Pipeline([("preprocess", make_preprocessor(features, scale_numeric=False)),
                                            ("model", HistGradientBoostingClassifier(random_state=42))]),
    }


def compute_metrics(y_true: np.ndarray, y_prob: np.ndarray) -> dict:
    y_true = np.asarray(y_true, dtype=int)
    y_prob = np.asarray(y_prob, dtype=float)
    y_pred = (y_prob >= 0.5).astype(int)
    two = len(set(y_true.tolist())) == 2
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    return {
        "roc_auc": float(roc_auc_score(y_true, y_prob)) if two else None,
        "average_precision": float(average_precision_score(y_true, y_prob)) if two else None,
        "f1_at_0.5": float(f1_score(y_true, y_pred, zero_division=0)),
        "precision_at_0.5": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall_at_0.5": float(recall_score(y_true, y_pred, zero_division=0)),
        "balanced_accuracy_at_0.5": float(balanced_accuracy_score(y_true, y_pred)) if two else None,
        "brier": float(brier_score_loss(y_true, y_prob)),
        "confusion_at_0.5": [[int(v) for v in row] for row in cm.tolist()],
        "n": int(len(y_true)),
        "n_positive": int((y_true == 1).sum()),
    }


def _proba_positive(model: Pipeline, X: pd.DataFrame) -> np.ndarray:
    proba = model.predict_proba(X)
    classes = list(model.classes_)
    col = classes.index(1) if 1 in classes else proba.shape[1] - 1
    return proba[:, col].astype(float)


def _grouped_oof(template: Pipeline, X: pd.DataFrame, y: np.ndarray, groups: pd.Series,
                 n_splits: int) -> tuple[np.ndarray, list]:
    splitter = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=42)
    folds = list(splitter.split(X, y, groups))
    oof = np.full(len(X), np.nan)
    for tr, te in folds:
        model = clone(template)
        model.fit(X.iloc[tr], y[tr])
        oof[te] = _proba_positive(model, X.iloc[te])
    return oof, folds


def per_retailer_breakdown(frame: pd.DataFrame, y_prob: np.ndarray) -> dict:
    out: dict[str, dict] = {}
    y = frame["future_label"].to_numpy(dtype=int)
    for retailer, idx in frame.groupby("retailer_id", sort=True).groups.items():
        mask = (frame["retailer_id"].astype(str) == str(retailer)).to_numpy()
        entry = {"n": int(mask.sum()), "n_positive": int((y[mask] == 1).sum()),
                 "n_negative": int((y[mask] == 0).sum())}
        if len(set(y[mask].tolist())) == 2 and mask.sum() >= 2:
            entry["metrics"] = compute_metrics(y[mask], y_prob[mask])
        else:
            entry["metrics"] = None
            entry["note"] = "ROC-AUC/AP not computable: single class or n<2 in this retailer slice"
        out[str(retailer)] = entry
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default=str(DEFAULT_DB))
    p.add_argument("--model-path", default=str(DEFAULT_MODEL_PATH))
    p.add_argument("--manifest-path", default=str(DEFAULT_MANIFEST_PATH))
    p.add_argument("--cutoff", default=DEFAULT_CUTOFF,
                   help="Temporal split cutoff (inclusive) on baseline_date_utc.")
    return p.parse_args(argv)


def train(args: argparse.Namespace) -> dict:
    db_path, cutoff = Path(args.db), str(args.cutoff)
    model_path, manifest_path = Path(args.model_path), Path(args.manifest_path)
    for existing in (model_path, manifest_path):
        if existing.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {existing}")
    if set(FEATURES) & set(EXCLUDED_COMPETITOR_FEATURES):
        raise ValueError("excluded competitor feature present in headline features")

    frame, all_pairs, _labels = derive_future_labels(db_path)
    labeled = frame.loc[frame["future_label"].notna()].copy().reset_index(drop=True)
    labeled["future_label"] = labeled["future_label"].astype(int)
    train_mask = (labeled["baseline_date_utc"].astype(str) <= cutoff).to_numpy()
    test_mask = ~train_mask
    train_df = labeled.loc[train_mask].reset_index(drop=True)
    test_df = labeled.loc[test_mask].reset_index(drop=True)
    n_pos = int((labeled["future_label"] == 1).sum())
    train_pos = int((train_df["future_label"] == 1).sum()) if len(train_df) else 0
    test_pos = int((test_df["future_label"] == 1).sum()) if len(test_df) else 0
    gate = {
        "rule": f">= {MIN_POSITIVE} positives AND >= {MIN_POSITIVE_PER_SPLIT} positives per temporal split",
        "cutoff": cutoff,
        "n_positive": n_pos,
        "train_positive": train_pos,
        "test_positive": test_pos,
        "passed": bool(n_pos >= MIN_POSITIVE and train_pos >= MIN_POSITIVE_PER_SPLIT
                       and test_pos >= MIN_POSITIVE_PER_SPLIT),
    }
    if not gate["passed"]:
        print(json.dumps({"status": STATUS, "target": TARGET_NAME, "gate": gate,
                          "saved": False}, indent=2))
        return {"status": STATUS, "target": TARGET_NAME, "gate": gate, "saved": False}

    # Grouped CV within train (5 folds if counts allow, else largest feasible >=2).
    y_train = train_df["future_label"].to_numpy(dtype=int)
    groups_train = train_df["listing_id"]
    min_class = int(min((y_train == 0).sum(), (y_train == 1).sum()))
    distinct_pos_groups = int(train_df.loc[train_df["future_label"] == 1, "listing_id"].nunique())
    distinct_neg_groups = int(train_df.loc[train_df["future_label"] == 0, "listing_id"].nunique())
    n_splits = max(2, min(5, min_class, distinct_pos_groups, distinct_neg_groups)) if min_class >= 2 else 2

    def evaluate_block(features: list[str]) -> dict:
        Xtr, Xte = train_df[features].copy(), test_df[features].copy()
        candidates = make_candidates(features)
        oof_metrics, temporal_metrics, oof_probs = {}, {}, {}
        for name, template in candidates.items():
            oof, _folds = _grouped_oof(template, Xtr, y_train, groups_train, n_splits)
            oof_probs[name] = oof
            oof_metrics[name] = compute_metrics(y_train, oof)
            fitted = clone(template)
            fitted.fit(Xtr, y_train)
            temporal_metrics[name] = compute_metrics(
                test_df["future_label"].to_numpy(dtype=int), _proba_positive(fitted, Xte))
        return {"grouped_oof_train": oof_metrics, "temporal_test": temporal_metrics}, oof_probs

    headline_eval, _oof = evaluate_block(FEATURES)
    ablation_eval, _oof_a = evaluate_block(ABLATION_FEATURES)

    # Selection by grouped-OOF average precision on train (non-dummy), as in promotion trainer.
    cand = {n: m["average_precision"] for n, m in headline_eval["grouped_oof_train"].items()
            if n != "dummy_prior" and m["average_precision"] is not None}
    selected = max(cand, key=cand.get) if cand else "logistic_regression"

    # Temporal test probs for the selected train-fit model -> per-retailer breakdown.
    sel_template = make_candidates(FEATURES)[selected]
    sel_fitted = clone(sel_template)
    sel_fitted.fit(train_df[FEATURES].copy(), y_train)
    test_prob = _proba_positive(sel_fitted, test_df[FEATURES].copy())

    # Shipped artifact: selected architecture refit on ALL labeled rows.
    final_model = clone(make_candidates(FEATURES)[selected])
    X_all = labeled[FEATURES].copy()
    y_all = labeled["future_label"].to_numpy(dtype=int)
    final_model.fit(X_all, y_all)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_model, model_path)
    reloaded = joblib.load(model_path)
    self_check_prob = float(_proba_positive(reloaded, X_all.iloc[[0]])[0])

    def counts(df: pd.DataFrame) -> dict:
        return {"pairs": int(len(df)), "positive": int((df["future_label"] == 1).sum()),
                "negative": int((df["future_label"] == 0).sum()),
                "distinct_listings": int(df["listing_id"].nunique()),
                "distinct_positive_listings": int(df.loc[df["future_label"] == 1, "listing_id"].nunique()),
                "distinct_negative_listings": int(df.loc[df["future_label"] == 0, "listing_id"].nunique())}

    manifest: dict = {
        "status": STATUS,
        "target": TARGET_NAME,
        "rule_version": RULE_VERSION,
        "target_definition": (
            "y=1 iff next_price_cents(t') * 10 >= future_competitor_min_price_cents(t') * 11 "
            "(own price at recorded next check t', gap 1-3d, >= 1.10x the cross-retailer "
            "competitor minimum at t'); NULL (excluded, never 0) if competitor minimum at t' "
            "unavailable or competitor_count(t') < 1"
        ),
        "competitor_scope": COMPETITOR_SCOPE,
        "database_path": str(db_path),
        "model_path": str(model_path),
        "selected_model": selected,
        "selection_rule": "highest grouped-OOF average precision on train among non-dummy candidates; shipped artifact refit on all labeled rows",
        "temporal_split": {"cutoff_inclusive": cutoff, "train": counts(train_df), "test": counts(test_df)},
        "counts": {
            "next_check_pairs_total": int(len(all_pairs)),
            "labeled_future_pairs": int(len(labeled)),
            "positive": n_pos,
            "negative": int((labeled["future_label"] == 0).sum()),
            "null_future_label_excluded": int(frame["future_label"].isna().sum()),
            "distinct_positive_listings": int(labeled.loc[labeled["future_label"] == 1, "listing_id"].nunique()),
            "distinct_negative_listings": int(labeled.loc[labeled["future_label"] == 0, "listing_id"].nunique()),
            "distinct_listings_labeled": int(labeled["listing_id"].nunique()),
        },
        "gate": gate,
        "features": FEATURES,
        "numeric_features": HEADLINE_NUMERIC_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "excluded_features": EXCLUDED_COMPETITOR_FEATURES,
        "ablation": {"label": ABLATION_LABEL, "features": ABLATION_FEATURES,
                     "note": "adds baseline (at t) competitor features; quantifies persistence/autocorrelation only, never headline"},
        "metrics_headline": headline_eval,
        "metrics_ablation_leakage_sensitivity_only": ablation_eval,
        "per_retailer_test_selected_temporal": per_retailer_breakdown(test_df, test_prob),
        "grouped_cv": {"method": f"StratifiedGroupKFold(n_splits={n_splits}, shuffle=True, random_state=42) by listing_id within train",
                       "requested_n_splits": 5, "used_n_splits": n_splits},
        "protocol": {
            "preprocessing": "median imputation (+scaling for logistic), constant imputation + one-hot for categoricals; fit on training folds/rows only",
            "models": ["dummy_prior", "logistic_regression", "hist_gradient_boosting"],
        },
        "non_claims": NON_CLAIMS,
        "fence": ("not a price-drop prediction; not brief target-2 (15-day >=10% drop); "
                  "predicts future cross-retailer position risk only; intake-restricted "
                  "population with competitor data; exploratory_not_validated"),
        "self_check": {"listing_id": str(labeled.iloc[0]["listing_id"]),
                       "baseline_date_utc": str(labeled.iloc[0]["baseline_date_utc"]),
                       "prob_positive": self_check_prob,
                       "true_label": int(y_all[0])},
        "limitations": [
            "Exploratory only (exploratory_not_validated): small labeled sample (see counts); metrics unstable, support no buy/wait or drop recommendation.",
            "Population is intake-restricted: only listings in signed intake groups with competitor data at t' receive a label; other listings are excluded (NULL), never 0.",
            "Temporal test is a single cutoff split on a snapshot spanning a few dates; drift/seasonality untested.",
            "Competitor as-of price may be stale (latest valid price at/before t'); no same-day competitor observation is required by the reused computation.",
            "Shipped artifact is refit on all labeled rows (train+temporal test) after protocol evaluation; temporal metrics correspond to the train-fit clones.",
        ],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest = train(args)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not manifest["gate"]["passed"]:
        return 2
    print(json.dumps({"status": manifest["status"], "selected_model": manifest["selected_model"],
                      "counts": manifest["counts"], "gate": manifest["gate"],
                      "model_path": str(args.model_path), "manifest_path": str(args.manifest_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
