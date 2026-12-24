"""Train the 15-day price-drop model (external15 v5).

Reconstruction note: the original v1 trainer was never committed to this
repository, so its exact feature definitions are lost (reverse-engineering
them from the stored replay scores only reaches corr ~0.5). This script
therefore defines the features explicitly, here, once — the same
``features_from_daily_series`` function is used for training baselines
and for scoring Moroccan listings in the app, which makes the v5 model
self-consistent by construction. v1 artifacts stay untouched as the
historical record; nothing here overwrites them.

Target: on baseline day t, does the daily-minimum price fall by at least
10% at some point in (t, t+15 days]? Baselines require a complete future
window (an observation exactly at t+15) and at least MIN_HISTORY
observations up to t.

Protocol: chronological fit/calibration-pool/holdout split (40/30/30 by
baseline day) with 15-day embargoes between segments; candidate
selection by grouped (product) CV average precision inside the fit segment;
winner fitted on the fit segment then isotonic-calibrated (prefit) on the calibration segment; threshold
by F1 on the calibration slice; holdout evaluated once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier, VotingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, brier_score_loss,
                             f1_score, precision_recall_curve, precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import GroupKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAMILY = "household_15d_drop_ge10pct_v5"
NUMERIC_FEATURES = [
    "price_vs_mean7", "price_vs_min7", "price_vs_max7", "price_vs_mean14",
    "volatility7", "momentum_1d", "momentum_7d", "days_since_last_change",
    "prev_drop_depth_15", "change_freq_7", "n_obs_7",
    "weekday_sin", "weekday_cos", "month_sin", "month_cos",
    "price_vs_mean30", "price_vs_min30", "price_vs_max30", "volatility30",
    "momentum_14d", "trend30", "price_vs_ewma21",
    "price_vs_alltime_min", "price_vs_alltime_max", "range_position_alltime",
    "last_change_pct", "max_down_15",
]
CATEGORICAL_FEATURES = ["country", "category"]
MIN_HISTORY = 4
HORIZON_DAYS = 15
DROP_FRACTION = 0.90


def features_from_daily_series(days, prices, country, category) -> dict | None:
    """Feature dict for one baseline (last element of the series) or None.

    days/prices: observed daily-minimum amounts (currency units), sorted,
    ending at the baseline day. Windows are observation-count based
    (last 7/14/15 observations), truncated when history is short.
    """
    prices = np.asarray(prices, dtype=float)
    if MIN_HISTORY > len(prices) or not np.all(np.isfinite(prices)) or not np.all(prices > 0):
        return None
    day = pd.Timestamp(days[-1])
    price = float(prices[-1])
    w7, w14, w15 = prices[-7:], prices[-14:], prices[-15:]
    rets = np.diff(w7) / w7[:-1] if len(w7) > 1 else np.array([])
    start = int(np.where(np.diff(prices) != 0)[0][0]) if np.any(np.diff(prices) != 0) else 0
    change_idx = np.where(np.diff(prices) != 0)[0]
    if len(change_idx):
        last_change_day = pd.Timestamp(days[int(change_idx[-1]) + 1])
        days_since = float((day - last_change_day).days)
    else:
        days_since = float((day - pd.Timestamp(days[start])).days)
    if len(prices) >= 8:
        momentum_7d = price / float(prices[-8]) - 1
    else:
        momentum_7d = price / float(prices[0]) - 1
    changes7 = int(np.sum(np.diff(w7) != 0)) if len(w7) > 1 else 0
    w30 = prices[-30:]
    rets30 = np.diff(w30) / w30[:-1] if len(w30) > 1 else np.array([])
    ewma = float(prices[0])
    for value in prices[1:]:
        ewma = (2 / 22) * float(value) + (1 - 2 / 22) * ewma
    diffs = np.diff(prices)
    change_idx = np.where(diffs != 0)[0]
    last_change_pct = float(diffs[change_idx[-1]] / prices[change_idx[-1]]) if len(change_idx) else 0.0
    rets15 = np.diff(prices[-15:]) / prices[-15:][:-1] if len(prices) >= 2 else np.array([])
    cummin_t = float(np.min(prices))
    cummax_t = float(np.max(prices))
    span = cummax_t - cummin_t
    return {
        "price_vs_mean7": price / float(np.mean(w7)) - 1,
        "price_vs_min7": price / float(np.min(w7)) - 1,
        "price_vs_max7": price / float(np.max(w7)) - 1,
        "price_vs_mean14": price / float(np.mean(w14)) - 1,
        "volatility7": float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0,
        "momentum_1d": price / float(prices[-2]) - 1,
        "momentum_7d": float(momentum_7d),
        "days_since_last_change": days_since,
        "prev_drop_depth_15": 1 - float(np.min(w15)) / float(np.max(w15)),
        "change_freq_7": changes7 / max(len(w7) - 1, 1),
        "n_obs_7": float(len(w7)),
        "weekday_sin": math.sin(2 * math.pi * day.dayofweek / 7),
        "weekday_cos": math.cos(2 * math.pi * day.dayofweek / 7),
        "month_sin": math.sin(2 * math.pi * day.month / 12),
        "month_cos": math.cos(2 * math.pi * day.month / 12),
        "price_vs_mean30": price / float(np.mean(w30)) - 1,
        "price_vs_min30": price / float(np.min(w30)) - 1,
        "price_vs_max30": price / float(np.max(w30)) - 1,
        "volatility30": float(np.std(rets30, ddof=1)) if len(rets30) > 1 else 0.0,
        "momentum_14d": price / float(prices[-15]) - 1 if len(prices) >= 15 else price / float(prices[0]) - 1,
        "trend30": float(np.polyfit(np.arange(len(w30)), np.log(w30), 1)[0]) if len(w30) > 2 else 0.0,
        "price_vs_ewma21": price / ewma - 1,
        "price_vs_alltime_min": price / cummin_t - 1,
        "price_vs_alltime_max": price / cummax_t - 1,
        "range_position_alltime": (price - cummin_t) / span if span > 0 else 0.5,
        "last_change_pct": last_change_pct,
        "max_down_15": float(np.min(rets15)) if len(rets15) else 0.0,
        "country": country,
        "category": category,
    }


def build_baselines(panel: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (country, product_id, currency), group in panel.groupby(["country", "product_id", "currency"]):
        g = group.sort_values("day")
        days = list(g["day"])
        prices = (g["price_cents"].to_numpy(dtype=float) / 100.0)
        category = str(g["category"].iloc[0])
        day_index = {d: i for i, d in enumerate(days)}
        for i, day in enumerate(days):
            future_day = day + pd.Timedelta(days=HORIZON_DAYS)
            if future_day not in day_index:
                continue
            feats = features_from_daily_series(days[: i + 1], prices[: i + 1], country, category)
            if feats is None:
                continue
            future = prices[i + 1: day_index[future_day] + 1]
            feats.update({
                "day": day, "product_id": product_id, "country": country,
                "label": int(DROP_FRACTION >= float(np.min(future)) / float(prices[i])),
            })
            rows.append(feats)
    return pd.DataFrame(rows)


def chronological_splits(df: pd.DataFrame) -> dict:
    days = df["day"].sort_values()
    t1, t2 = days.quantile(0.40), days.quantile(0.70)
    embargo = pd.Timedelta(days=HORIZON_DAYS)
    segments = {
        "fit": df.loc[df["day"].le(t1)],
        "calibration": df.loc[df["day"].gt(t1 + embargo) & df["day"].le(t2)],
        "holdout": df.loc[df["day"].gt(t2 + embargo)],
    }
    return {"segments": segments, "fit_end": t1, "calibration_end": t2}


def make_pipelines() -> dict:
    numeric = Pipeline([("imputer", SimpleImputer(strategy="median"))])
    categorical = Pipeline([("imputer", SimpleImputer(strategy="most_frequent")),
                            ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False))])
    pre = ColumnTransformer([("num", numeric, NUMERIC_FEATURES),
                             ("cat", categorical, CATEGORICAL_FEATURES)])
    scaled = ColumnTransformer([("num", Pipeline([("imputer", SimpleImputer(strategy="median")),
                                                    ("scaler", StandardScaler())]), NUMERIC_FEATURES),
                                ("cat", categorical, CATEGORICAL_FEATURES)])
    return {
        "logistic_regression": Pipeline([("pre", scaled),
                                         ("model", LogisticRegression(max_iter=1000, class_weight="balanced"))]),
        "random_forest": Pipeline([("pre", pre),
                                   ("model", RandomForestClassifier(n_estimators=400, min_samples_leaf=2,
                                                                    class_weight="balanced_subsample",
                                                                    n_jobs=-1, random_state=42))]),
        "hist_gradient_boosting": Pipeline([("pre", pre),
                                            ("model", HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06,
                                                                                       random_state=42))]),
        "rf_lr_soft_vote": VotingClassifier(
            estimators=[("rf", Pipeline([("pre", pre),
                                         ("model", RandomForestClassifier(n_estimators=400, min_samples_leaf=2,
                                                                        class_weight="balanced_subsample",
                                                                        n_jobs=-1, random_state=42))])),
                        ("lr", Pipeline([("pre", scaled),
                                         ("model", LogisticRegression(max_iter=1000, class_weight="balanced"))]))],
            voting="soft", weights=[1, 1]),
        "rf_et_lr_soft_vote": VotingClassifier(
            estimators=[("rf", Pipeline([("pre", pre),
                                         ("model", RandomForestClassifier(n_estimators=400, min_samples_leaf=2,
                                                                        class_weight="balanced_subsample",
                                                                        n_jobs=-1, random_state=42))])),
                        ("et", Pipeline([("pre", pre),
                                         ("model", ExtraTreesClassifier(n_estimators=400, min_samples_leaf=2,
                                                                      class_weight="balanced",
                                                                      n_jobs=-1, random_state=42))])),
                        ("lr", Pipeline([("pre", scaled),
                                         ("model", LogisticRegression(max_iter=1000, class_weight="balanced"))]))],
            voting="soft", weights=[1, 1, 1]),
        "rf_et_lr_soft_vote_reg": VotingClassifier(
            estimators=[("rf", Pipeline([("pre", pre),
                                         ("model", RandomForestClassifier(n_estimators=200, max_depth=10,
                                                                        min_samples_leaf=15,
                                                                        class_weight="balanced_subsample",
                                                                        n_jobs=-1, random_state=42))])),
                        ("et", Pipeline([("pre", pre),
                                         ("model", ExtraTreesClassifier(n_estimators=200, max_depth=10,
                                                                      min_samples_leaf=15,
                                                                      class_weight="balanced",
                                                                      n_jobs=-1, random_state=42))])),
                        ("lr", Pipeline([("pre", scaled),
                                         ("model", LogisticRegression(max_iter=1000, class_weight="balanced"))]))],
            voting="soft", weights=[1, 1, 1]),
    }


def metrics_block(y, proba, threshold) -> dict:
    y = np.asarray(y)
    proba = np.asarray(proba)
    pred = (proba >= threshold).astype(int)
    tp = int(np.sum((y == 1) & (pred == 1)))
    fp = int(np.sum((y == 0) & (pred == 1)))
    fn = int(np.sum((y == 1) & (pred == 0)))
    tn = int(np.sum((y == 0) & (pred == 0)))
    return {
        "n": int(len(y)), "positives": int(y.sum()), "prevalence": float(np.mean(y)),
        "accuracy": float(accuracy_score(y, pred)),
        "average_precision": float(average_precision_score(y, proba)) if len(np.unique(y)) > 1 else 0.0,
        "roc_auc": float(roc_auc_score(y, proba)) if len(np.unique(y)) > 1 else 0.5,
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "brier": float(brier_score_loss(y, proba)),
        "confusion": {"TP": tp, "FP": fp, "FN": fn, "TN": tn},
    }


FEATURE_DEFINITIONS = {
    "price_vs_mean7": "baseline price / mean(last up to 7 observation prices) - 1",
    "price_vs_min7": "baseline price / min(last up to 7 observation prices) - 1",
    "price_vs_max7": "baseline price / max(last up to 7 observation prices) - 1",
    "price_vs_mean14": "baseline price / mean(last up to 14 observation prices) - 1",
    "volatility7": "sample std of daily pct returns inside the last-7-observation window (0 if under 2 returns)",
    "momentum_1d": "baseline price / previous observation price - 1",
    "momentum_7d": "baseline price / price 7 observations earlier - 1 (first observation if history is shorter)",
    "days_since_last_change": "calendar days since the last observation whose price differed from its predecessor; days since first observation if never changed",
    "prev_drop_depth_15": "1 - min(last up to 15 observation prices) / max(last up to 15 observation prices)",
    "change_freq_7": "share of adjacent observation pairs with a price change inside the last-7-observation window",
    "n_obs_7": "number of observations in the last-7-observation window (at most 7)",
    "weekday_sin/weekday_cos": "sin/cos(2*pi*weekday/7), Monday = 0",
    "month_sin/month_cos": "sin/cos(2*pi*month/12)",
    "price_vs_mean30/min30/max30": "baseline price vs mean/min/max of last up to 30 observation prices, - 1",
    "volatility30": "sample std of daily pct returns inside the last-30-observation window",
    "momentum_14d": "baseline price / price 14 observations earlier - 1 (first observation if history is shorter)",
    "trend30": "slope of linear fit on log prices over the last up to 30 observations",
    "price_vs_ewma21": "baseline price / EWMA(alpha=2/22 over full history) - 1",
    "price_vs_alltime_min/max": "baseline price / expanding min/max over full history up to baseline - 1",
    "range_position_alltime": "(price - expanding min) / (expanding max - expanding min); 0.5 when span is 0",
    "last_change_pct": "pct change of the most recent price change (0 if never changed)",
    "max_down_15": "most negative daily pct return inside the last up to 15 observations",
    "history_rule": "windows are observation-count based and truncated when history is short; baselines require at least 4 observations",
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=Path("data/processed/external15/panel.csv"))
    parser.add_argument("--model-path", type=Path, default=Path("models/external15_price_drop_v5.joblib"))
    parser.add_argument("--manifest-path", type=Path, default=Path("models/external15_price_drop_v5_manifest.json"))
    parser.add_argument("--report-path", type=Path, default=Path("data/processed/external15_v5/report.json"))
    args = parser.parse_args(argv)
    for path in (args.model_path, args.manifest_path, args.report_path):
        if path.exists():
            print(f"refusing to overwrite existing artifact: {path}", file=sys.stderr)
            return 2

    panel = pd.read_csv(args.panel, parse_dates=["day"])
    baselines = build_baselines(panel)
    if baselines.empty or 1 >= int(baselines["label"].nunique()):
        print("error: baselines do not contain both classes", file=sys.stderr)
        return 2
    split_info = chronological_splits(baselines)
    segments = split_info["segments"]
    fit_segment, calibration_segment, holdout = segments["fit"], segments["calibration"], segments["holdout"]
    features = NUMERIC_FEATURES + CATEGORICAL_FEATURES
    groups = fit_segment["product_id"].to_numpy()
    candidates = make_pipelines()
    oof = {}
    for name, model in candidates.items():
        oof[name] = cross_val_predict(model, fit_segment[features], fit_segment["label"], groups=groups,
                                      cv=GroupKFold(n_splits=5), method="predict_proba")[:, 1]
    selected = max(candidates, key=lambda n: (average_precision_score(fit_segment["label"], oof[n]),
                                              -list(candidates).index(n)))
    base = candidates[selected]
    base.fit(fit_segment[features], fit_segment["label"])
    calibrated = CalibratedClassifierCV(base, method="isotonic", cv="prefit")
    calibrated.fit(calibration_segment[features], calibration_segment["label"])
    calibration_proba = calibrated.predict_proba(calibration_segment[features])[:, 1]
    thresholds = np.arange(0.01, 1.0, 0.01)
    threshold = float(max(thresholds, key=lambda t: (f1_score(calibration_segment["label"], (calibration_proba >= t).astype(int), zero_division=0), -float(t))))
    hp_precision, hp_recall, hp_thresholds = precision_recall_curve(
        calibration_segment["label"], calibration_proba)
    precision_modes = {}
    for target in (0.70, 0.75, 0.80, 0.85):
        hp_idx = np.where(hp_precision >= target)[0]
        if len(hp_idx):
            hp_best = hp_idx[np.argmax(hp_recall[hp_idx])]
            mode_threshold = float(hp_thresholds[min(hp_best, len(hp_thresholds) - 1)])
        else:
            mode_threshold = 1.0
        precision_modes[str(target)] = {
            "precision_target": target,
            "threshold": mode_threshold,
            "calibration": metrics_block(calibration_segment["label"], calibration_proba, mode_threshold),
            "holdout": metrics_block(holdout["label"], calibrated.predict_proba(holdout[features])[:, 1], mode_threshold),
        }
    high_precision_threshold = precision_modes["0.7"]["threshold"]
    holdout_proba = calibrated.predict_proba(holdout[features])[:, 1]
    dummy_proba = np.full(len(holdout), float(fit_segment["label"].mean()))
    segment_summary = {}
    for name, segment in segments.items():
        segment_summary[name] = {"n": int(len(segment)), "positives": int(segment["label"].sum()),
                                 "day_min": str(segment["day"].min().date()), "day_max": str(segment["day"].max().date())}
    payload = {
        "family": FAMILY,
        "status": "trained_reconstructed_definitions_v5",
        "panel": str(args.panel),
        "panel_sha256": hashlib.sha256(args.panel.read_bytes()).hexdigest(),
        "n_baselines": int(len(baselines)),
        "positives": int(baselines["label"].sum()),
        "prevalence": float(baselines["label"].mean()),
        "min_history_observations": MIN_HISTORY,
        "horizon_days": HORIZON_DAYS,
        "drop_fraction": DROP_FRACTION,
        "numeric_features": NUMERIC_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "feature_definitions": FEATURE_DEFINITIONS,
        "candidates_grouped_cv_average_precision": {
            name: float(average_precision_score(fit_segment["label"], proba)) for name, proba in oof.items()},
        "selected_model": selected,
        "selection_rule": "grouped (product) CV average precision inside the fit segment; winner base model fit on the fit segment, isotonic calibration (prefit) on the calibration segment, holdout evaluated once",
        "threshold": threshold,
        "threshold_rule": "maximises F1 on the calibration segment with calibrated probabilities (ties resolved to the smallest threshold); accuracy-max is degenerate at 17% prevalence (all-negative wins)",
        "high_precision_threshold": high_precision_threshold,
        "high_precision_rule": "maximises recall on the calibration segment subject to precision >= 0.70 (calibrated probabilities)",
        "high_precision_calibration_metrics": metrics_block(calibration_segment["label"], calibration_proba, high_precision_threshold),
        "high_precision_holdout_metrics": metrics_block(holdout["label"], holdout_proba, high_precision_threshold),
        "precision_modes": precision_modes,
        "splits": segment_summary,
        "embargo_days": HORIZON_DAYS,
        "holdout_metrics": metrics_block(holdout["label"], holdout_proba, threshold),
        "holdout_dummy_metrics": metrics_block(holdout["label"], dummy_proba, threshold),
        "calibration_metrics_selected": metrics_block(calibration_segment["label"], calibration_proba, threshold),
        "sklearn_version": __import__("sklearn").__version__,
        "protocol_note": "Reconstructed trainer (original v1 trainer absent from repo). Definitions above are normative for v5: training and application share features_from_daily_series. v5 compares six candidates (RF, ET, LR, RF+LR, RF+ET+LR, regularized RF+ET+LR soft vote) by grouped (product) CV average precision inside the fit segment only; the selected model is calibrated on the calibration segment and evaluated once on the chronological holdout. Superseded: v2 artifact (single RF, holdout AP 0.319) and two pre-application v2 threshold runs (accuracy-max 0.89 all-negative; pool-OOF 0.59 recall 0.028), both replaced by calibration-slice F1 thresholding before any holdout evaluation of the shipped artifact.",
    }
    args.model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(calibrated, args.model_path, compress=3)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    args.manifest_path.write_text(text, encoding="utf-8")
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(text, encoding="utf-8")
    holdout_metrics = payload["holdout_metrics"]
    print(f"baselines={len(baselines)} positives={int(baselines['label'].sum())} prevalence={float(baselines['label'].mean()):.4f}")
    print(f"selected={selected} threshold={threshold:.2f}")
    print(f"holdout n={holdout_metrics['n']} AP={holdout_metrics['average_precision']:.4f} "
          f"ROC-AUC={holdout_metrics['roc_auc']:.4f} F1={holdout_metrics['f1']:.4f} Brier={holdout_metrics['brier']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main()) 