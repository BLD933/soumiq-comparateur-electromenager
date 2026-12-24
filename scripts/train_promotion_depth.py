"""Train the fenced auxiliary contemporaneous promotion-depth demonstrator.

Target ``promotion_depth_now_10pct_vs_struck_v1``: at the baseline check, is
the displayed price at least 10% below the retailer-displayed barred
(ListPrice) price? y = 1 iff ``price_cents * 10 <= struck_cents * 9``
(exact integer rule, equivalent to ``struck_discount_pct >= 10``).

This is a *contemporaneous* description of a promotion already displayed on
the listing page. It is NOT a future price-drop prediction and NOT progress
toward the brief's 15-day cross-retailer target 2. No ML probability from
this model is shipped in the app (status
``exploratory_auxiliary_not_shipped_probability``); the app shows the
deterministic observed discount only.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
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
    roc_auc_score,
)
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.train_next_check import (  # noqa: E402
    _daily_records,
    build_dataset,
    connect_read_only,
    load_observations,
    quarantine_observations,
)

TARGET_NAME = "promotion_depth_now_10pct_vs_struck_v1"
STATUS = "exploratory_auxiliary_not_shipped_probability"
DEFAULT_DB = Path("data/processed/catalog_expanded_run14.sqlite")
DEFAULT_MODEL_PATH = Path("models/promotion_depth_now_v1.joblib")
DEFAULT_MANIFEST_PATH = Path("models/promotion_depth_now_manifest.json")

NUMERIC_FEATURES = [
    "capacity_value",
    "n_prior_checks",
    "n_prior_valid",
    "days_since_first_seen",
    "prev_gap_days",
]
CATEGORICAL_FEATURES = ["retailer_id", "category", "brand", "energy_class"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
ABLATION_FEATURES = [f for f in FEATURES if f != "retailer_id"]

# Hard leak exclusions: anything derived from the barred price at baseline
# (struck_discount_pct is algebraically the label), the promotion flag
# (1 iff a struck price is present), contemporaneous competitor aggregates,
# and same-instant price/history transforms reserved for the nowcast fence.
HARD_EXCLUDED = [
    "struck_discount_pct",
    "promotion_flag_latest",
    "competitor_min_price_cents",
    "competitor_mean_price_cents",
    "price_above_market_pct",
    "price_rank_among_competitors",
    "competitor_count",
    "competitor_recent_drop",
    "market_price_dispersion_pct",
    "log_price",
    "prev_change_pct",
    "price_vs_prior_mean_pct",
    "price_vs_prior_min_pct",
    "days_since_last_change",
]

MIN_POSITIVE_LISTINGS = 20
MIN_NEGATIVE_LISTINGS = 20

NON_CLAIMS = [
    "Contemporaneous description of a promotion already displayed on the listing page; "
    "not a future price-drop prediction.",
    "Not progress toward the brief's topic-5 target 2 (drop of at least 10% within "
    "15 days at cross-retailer market-minimum level); that target remains at "
    "0 supported labels (insufficient_data).",
    "No buy/wait recommendation and no ML probability is shipped in the app from "
    "this model; the app displays only the deterministic observed discount.",
    "The barred price is the retailer-asserted ListPrice, not a verified former "
    "transaction price; depth below it is not by itself a 'good deal' claim.",
    "Listings without a barred price are excluded (unknown), never labeled 0: "
    "most parsers never extract ListPrice, so absence of a struck price does "
    "not mean absence of promotion.",
    "Today's positives are dominated by a single retailer (electromall); "
    "cross-retailer generalization is unproven and retailer_id is a known "
    "shortcut risk (see no-retailer ablation and leave-one-retailer-out).",
]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--model-path", default=str(DEFAULT_MODEL_PATH))
    parser.add_argument("--manifest-path", default=str(DEFAULT_MANIFEST_PATH))
    return parser.parse_args(argv)


def make_preprocessor(features: list[str], scale_numeric: bool) -> ColumnTransformer:
    numeric = [f for f in features if f in NUMERIC_FEATURES]
    categorical = [f for f in features if f in CATEGORICAL_FEATURES]
    numeric_steps: list[tuple[str, object]] = [("imputer", SimpleImputer(strategy="median"))]
    if scale_numeric:
        numeric_steps.append(("scaler", StandardScaler()))
    transformers: list[tuple[str, object, list[str]]] = []
    if numeric:
        transformers.append(("num", Pipeline(numeric_steps), numeric))
    if categorical:
        transformers.append(
            (
                "cat",
                Pipeline(
                    [
                        ("imputer", SimpleImputer(strategy="constant", fill_value="missing")),
                        ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                    ]
                ),
                categorical,
            )
        )
    return ColumnTransformer(transformers)


def make_candidates(features: list[str]) -> dict[str, Pipeline]:
    return {
        "dummy_prior": Pipeline(
            [("preprocess", make_preprocessor(features, scale_numeric=False)),
             ("model", DummyClassifier(strategy="prior"))]
        ),
        "logistic_regression": Pipeline(
            [("preprocess", make_preprocessor(features, scale_numeric=True)),
             ("model", LogisticRegression(max_iter=1000))]
        ),
        "hist_gradient_boosting": Pipeline(
            [("preprocess", make_preprocessor(features, scale_numeric=False)),
             ("model", HistGradientBoostingClassifier(random_state=42))]
        ),
    }


def compute_metrics(y_true: np.ndarray, y_prob: np.ndarray, dummy_brier: float | None = None) -> dict:
    y_pred = (y_prob >= 0.5).astype(int)
    out: dict[str, float | list[list[int]]] = {
        "roc_auc": float(roc_auc_score(y_true, y_prob)) if len(set(y_true)) == 2 else None,
        "average_precision": float(average_precision_score(y_true, y_prob)),
        "f1_at_0.5": float(f1_score(y_true, y_pred, zero_division=0)),
        "balanced_accuracy_at_0.5": float(balanced_accuracy_score(y_true, y_pred)),
        "brier": float(brier_score_loss(y_true, y_prob)),
        "confusion_at_0.5": confusion_matrix(y_true, y_pred, labels=[0, 1]).tolist(),
    }
    if dummy_brier is not None:
        out["brier_minus_dummy"] = float(out["brier"]) - float(dummy_brier)
    return out


def _oof_probs(template: Pipeline, X: pd.DataFrame, y: np.ndarray, splits) -> np.ndarray:
    oof = np.full(len(X), np.nan)
    for train_idx, test_idx in splits:
        model = clone(template)
        model.fit(X.iloc[train_idx], y[train_idx])
        proba = model.predict_proba(X.iloc[test_idx])
        classes = list(model.classes_)
        col = classes.index(1) if 1 in classes else 1
        oof[test_idx] = proba[:, col] if proba.shape[1] > col else 0.0
    if np.isnan(oof).any():
        raise RuntimeError("OOF predictions incomplete")
    return oof


def evaluate(X: pd.DataFrame, y: np.ndarray, splits, features: list[str]) -> dict[str, dict]:
    results: dict[str, dict] = {}
    dummy_brier = None
    for name, template in make_candidates(features).items():
        oof = _oof_probs(template, X, y, splits)
        metrics = compute_metrics(y, oof, dummy_brier)
        if name == "dummy_prior":
            dummy_brier = float(metrics["brier"])
            metrics["brier_minus_dummy"] = 0.0
        elif dummy_brier is not None:
            metrics["brier_minus_dummy"] = float(metrics["brier"]) - dummy_brier
        results[name] = metrics
    return results


def build_frame(db_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (daily struck-present frame, headline latest-per-listing frame)."""
    _, _, dataset = build_dataset(db_path)
    with connect_read_only(db_path) as con:
        observations = quarantine_observations(load_observations(con))
    daily = _daily_records(observations)
    daily["baseline_date_utc"] = daily["_day"].dt.date.astype(str)
    struck = daily[["listing_id", "baseline_date_utc", "price_mad_cents",
                    "struck_price_mad_cents", "parser_version"]].rename(
        columns={"price_mad_cents": "daily_price_cents"}
    )
    frame = dataset.merge(
        struck, on=["listing_id", "baseline_date_utc"], how="left", validate="one_to_one"
    )
    frame = frame.loc[frame["struck_discount_pct"].notna()].copy()
    frame = frame.loc[
        frame["daily_price_cents"].notna() & frame["struck_price_mad_cents"].notna()
    ].copy()
    price = frame["daily_price_cents"].astype(int)
    struck_cents = frame["struck_price_mad_cents"].astype(int)
    frame["label_exact"] = (price * 10 <= struck_cents * 9).astype(int)
    frame["label_float"] = (frame["struck_discount_pct"] >= 10.0).astype(int)
    mismatches = int((frame["label_exact"] != frame["label_float"]).sum())
    if mismatches:
        raise RuntimeError(f"exact/float label mismatches: {mismatches}")
    frame["label"] = frame["label_exact"]
    frame = frame.sort_values(
        ["listing_id", "baseline_date_utc"], kind="mergesort"
    ).reset_index(drop=True)
    headline = frame.groupby("listing_id", sort=False).tail(1).copy()
    headline = headline.sort_values("listing_id", kind="mergesort").reset_index(drop=True)
    return frame, headline


def counts_block(frame: pd.DataFrame) -> dict:
    def by_counter(col: str) -> dict:
        return {str(k): int(v) for k, v in sorted(Counter(frame[col].astype(str)).items())}

    return {
        "rows": int(len(frame)),
        "listings": int(frame["listing_id"].nunique()),
        "positive_rows": int((frame["label"] == 1).sum()),
        "negative_rows": int((frame["label"] == 0).sum()),
        "positive_listings": int(frame.loc[frame["label"] == 1, "listing_id"].nunique()),
        "negative_listings": int(frame.loc[frame["label"] == 0, "listing_id"].nunique()),
        "by_retailer": by_counter("retailer_id"),
        "by_parser_version": by_counter("parser_version"),
        "positive_by_retailer": {
            str(k): int(v)
            for k, v in sorted(
                Counter(frame.loc[frame["label"] == 1, "retailer_id"].astype(str)).items()
            )
        },
        "positive_by_parser_version": {
            str(k): int(v)
            for k, v in sorted(
                Counter(frame.loc[frame["label"] == 1, "parser_version"].astype(str)).items()
            )
        },
    }


def per_retailer_breakdown(frame: pd.DataFrame, headline_metrics_oof: dict[str, np.ndarray]) -> dict:
    out: dict[str, dict] = {}
    y_all = frame["label"].to_numpy(dtype=int)
    retailers = frame["retailer_id"].astype(str)
    for retailer in sorted(retailers.unique()):
        mask = (retailers == retailer).to_numpy()
        entry: dict = {
            "rows": int(mask.sum()),
            "positive": int(y_all[mask].sum()),
            "negative": int(mask.sum() - y_all[mask].sum()),
        }
        if len(set(y_all[mask])) == 2:
            entry["metrics"] = {
                name: compute_metrics(y_all[mask], probs[mask])
                for name, probs in headline_metrics_oof.items()
            }
        else:
            entry["metrics"] = "n/a (single class in this retailer subset)"
        out[str(retailer)] = entry
    return out


def leave_one_retailer_out(frame: pd.DataFrame, features: list[str]) -> dict:
    retailers = sorted(frame["retailer_id"].astype(str).unique())
    y = frame["label"].to_numpy(dtype=int)
    results: dict[str, dict] = {}
    for held in retailers:
        test_mask = (frame["retailer_id"].astype(str) == held).to_numpy()
        train_mask = ~test_mask
        if len(set(y[test_mask])) < 2 or len(set(y[train_mask])) < 2:
            results[held] = (
                "n/a (held-out retailer or remaining training pool is single-class)"
            )
            continue
        entry: dict[str, dict] = {}
        for name, template in make_candidates(features).items():
            model = clone(template)
            model.fit(
                frame.loc[train_mask, features], y[train_mask]
            )
            proba = model.predict_proba(frame.loc[test_mask, features])
            classes = list(model.classes_)
            col = classes.index(1) if 1 in classes else 1
            probs = proba[:, col] if proba.shape[1] > col else np.zeros(int(test_mask.sum()))
            entry[name] = compute_metrics(y[test_mask], probs)
        results[held] = entry
    return results


def train(args: argparse.Namespace) -> dict:
    db_path = Path(args.db)
    model_path = Path(args.model_path)
    manifest_path = Path(args.manifest_path)
    for existing in (model_path, manifest_path):
        if existing.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {existing}")
    if set(FEATURES) & set(HARD_EXCLUDED):
        raise ValueError("hard-excluded feature present in headline feature list")

    daily, headline = build_frame(db_path)
    y_head = headline["label"].to_numpy(dtype=int)
    pos_listings = int(headline.loc[headline["label"] == 1, "listing_id"].nunique())
    neg_listings = int(headline.loc[headline["label"] == 0, "listing_id"].nunique())
    gate_passed = pos_listings >= MIN_POSITIVE_LISTINGS and neg_listings >= MIN_NEGATIVE_LISTINGS

    # Headline: one row per listing -> stratified 5-fold (groups are rows).
    X_head = headline[FEATURES].copy()
    head_splits = list(
        StratifiedKFold(n_splits=5, shuffle=True, random_state=42).split(X_head, y_head)
    )
    headline_metrics = evaluate(X_head, y_head, head_splits, FEATURES)
    headline_oof = {
        name: _oof_probs(t, X_head, y_head, head_splits)
        for name, t in make_candidates(FEATURES).items()
    }
    # No-retailer ablation on the same headline splits.
    ablation_splits = head_splits
    ablation_metrics = evaluate(
        headline[ABLATION_FEATURES].copy(), y_head, ablation_splits, ABLATION_FEATURES
    )

    # Daily-row sensitivity: grouped by listing.
    y_daily = daily["label"].to_numpy(dtype=int)
    daily_splits = list(
        StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42).split(
            daily[FEATURES], y_daily, groups=daily["listing_id"]
        )
    )
    daily_metrics = evaluate(daily[FEATURES].copy(), y_daily, daily_splits, FEATURES)

    loto = leave_one_retailer_out(headline, FEATURES)

    manifest: dict = {
        "status": STATUS,
        "target": TARGET_NAME,
        "target_definition": (
            "y=1 iff daily_price_cents * 10 <= struck_price_mad_cents * 9 at the "
            "baseline check (displayed price at least 10% below the "
            "retailer-displayed barred/ListPrice price, observed at prediction time)"
        ),
        "database_path": str(db_path),
        "features_headline": FEATURES,
        "features_ablation_no_retailer": ABLATION_FEATURES,
        "hard_excluded_features": HARD_EXCLUDED,
        "gate": {
            "rule": f">= {MIN_POSITIVE_LISTINGS} positive AND >= {MIN_NEGATIVE_LISTINGS} "
                    "negative listings (headline, latest row per listing)",
            "positive_listings": pos_listings,
            "negative_listings": neg_listings,
            "passed": bool(gate_passed),
        },
        "counts_headline_listings": counts_block(headline),
        "counts_daily_rows_sensitivity": counts_block(daily),
        "dates_headline": {
            "min": str(headline["baseline_date_utc"].min()),
            "max": str(headline["baseline_date_utc"].max()),
        },
        "metrics_headline_listing_level": headline_metrics,
        "metrics_ablation_no_retailer_id": ablation_metrics,
        "metrics_daily_rows_grouped_by_listing": daily_metrics,
        "per_retailer_headline_oof": per_retailer_breakdown(headline, headline_oof),
        "leave_one_retailer_out_headline": loto,
        "protocol": {
            "headline": "one latest row per listing; StratifiedKFold(5, shuffle=True, random_state=42)",
            "daily_sensitivity": "all struck-present daily rows; StratifiedGroupKFold(5, shuffle=True, random_state=42) by listing_id",
            "preprocessing": "imputation/scaling/one-hot fit on training folds only",
            "models": ["dummy_prior", "logistic_regression", "hist_gradient_boosting"],
            "selection": "highest pooled OOF average precision among non-dummy candidates",
        },
        "fence": (
            "Auxiliary contemporaneous demonstrator only. This target describes a "
            "promotion already displayed at baseline; it is not a price-drop "
            "prediction, not the brief's 15-day target, and no probability from "
            "this model is shipped in the app."
        ),
        "non_claims": NON_CLAIMS,
        "selected_model": None,
        "model_path": str(model_path),
    }

    if not gate_passed:
        manifest["selected_model"] = None
        print(
            f"Gate NOT passed (pos_listings={pos_listings}, neg_listings={neg_listings}); "
            "no artifact saved.",
            file=sys.stderr,
        )
        return manifest

    candidates = {
        name: m["average_precision"]
        for name, m in headline_metrics.items()
        if name != "dummy_prior"
    }
    selected_name = max(candidates, key=candidates.get)
    final_model = clone(make_candidates(FEATURES)[selected_name])
    final_model.fit(X_head, y_head)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_model, model_path)
    manifest["selected_model"] = selected_name
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = train(args)
    gate = manifest["gate"]
    print(
        f"gate_passed={gate['passed']} pos_listings={gate['positive_listings']} "
        f"neg_listings={gate['negative_listings']} selected_model={manifest['selected_model']}"
    )
    if gate["passed"]:
        print(f"model: {args.model_path}")
        print(f"manifest: {args.manifest_path}")
    return 0 if gate["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
