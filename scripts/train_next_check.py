"""Train an exploratory same-listing next-check price-drop classifier.

Point-in-time features use only daily records dated on or before each
baseline date. The target is the next-recorded-check label from
``appliance_compare.next_check.build_next_check_labels`` (default:
>=10% drop within 3 days), not the original 15-day market-minimum target.
This is exploratory and not validated for any buy/wait recommendation.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from numbers import Real
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.next_check import NEXT_CHECK_RULE_VERSION, build_next_check_labels

NUMERIC_FEATURES = [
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
    "struck_discount_pct",
    "capacity_value",
    "competitor_min_price_cents",
    "competitor_mean_price_cents",
    "price_above_market_pct",
    "price_rank_among_competitors",
    "competitor_count",
    "competitor_recent_drop",
    "market_price_dispersion_pct",
]
CATEGORICAL_FEATURES = ["retailer_id", "category", "brand", "energy_class"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
FORBIDDEN_FEATURES = {"gap_days", "title", "url"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Train exploratory next-check price-drop classifier "
            "(candidates: prior dummy, logistic regression, "
            "histogram gradient boosting) with StratifiedGroupKFold OOF metrics."
        )
    )
    parser.add_argument(
        "--db",
        default="data/processed/catalog_expanded_run2.sqlite",
        help="Source SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--output-dir",
        default="data/processed/next_check_model_20261211",
        help="New directory receiving report.json and report.md.",
    )
    parser.add_argument(
        "--model-path",
        default="models/next_check_price_drop_exploratory.joblib",
        help="Path for the refit logistic-regression pipeline artifact.",
    )
    parser.add_argument(
        "--manifest-path",
        default="models/next_check_price_drop_manifest.json",
        help="Path for the model manifest JSON.",
    )
    return parser.parse_args(argv)


def connect_read_only(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)


def table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()]


def load_observations(con: sqlite3.Connection, *, listing_id: str | None = None) -> pd.DataFrame:
    available = set(table_columns(con, "price_observations"))
    wanted = [
        "listing_id",
        "observed_at_utc",
        "price_mad_cents",
        "availability_status",
        "promotion_flag",
        "struck_price_mad_cents",
        "collected_at_utc",
        "observation_id",
        "parser_version",
    ]
    columns = [name for name in wanted if name in available]
    required = {"listing_id", "observed_at_utc", "price_mad_cents", "availability_status", "promotion_flag"}
    missing = required - set(columns)
    if missing:
        raise ValueError(f"price_observations is missing columns: {sorted(missing)}")
    query = f"SELECT {', '.join(columns)} FROM price_observations"
    if listing_id is not None:
        return pd.read_sql_query(query + " WHERE listing_id = ?", con, params=(listing_id,))
    return pd.read_sql_query(query, con)

# Quarantined 2026-12-12 (verified vs raw HTML):
# - electrokoban_v1: WooCommerce prices misread x~10000 (Dec 2-3 obs).
# - electromall_v1: lower-median over ALL .woocommerce-Price-amount elements
#   incl. related products inflated baselines on 11/11 audited positives
#   (HTML current price identical Dec 2 vs Dec 4; DB showed -10%..-40% drops).
# Excluded from every price dataset built here (labels + features + app).
QUARANTINED_PARSERS = {"electrokoban_v1", "electromall_v1"}


def quarantine_observations(observations: pd.DataFrame) -> pd.DataFrame:
    if "parser_version" not in observations.columns:
        return observations
    return observations.loc[~observations["parser_version"].isin(QUARANTINED_PARSERS)].copy()


def load_listing_metadata(con: sqlite3.Connection) -> pd.DataFrame:
    available = set(table_columns(con, "listings"))
    if "listing_id" not in available:
        return pd.DataFrame(columns=["listing_id", "retailer_id", "raw_category", "raw_brand", "raw_capacity", "raw_energy_class"])
    columns = ["listing_id"] + [
        name for name in ("retailer_id", "raw_category", "raw_brand", "raw_capacity", "raw_energy_class") if name in available
    ]
    frame = pd.read_sql_query(f"SELECT {', '.join(columns)} FROM listings", con)
    for column in ("retailer_id", "raw_category", "raw_brand", "raw_capacity", "raw_energy_class"):
        if column not in frame.columns:
            frame[column] = pd.NA
    return frame.drop_duplicates("listing_id", keep="first")


def _valid_price(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    if not math.isfinite(value) or value != int(value):
        return False
    return int(value) > 0


def _promotion_value(value: object) -> float:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, Real) and math.isfinite(value):
        return float(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "y"}:
            return 1.0
        if lowered in {"0", "false", "no", "n"}:
            return 0.0
    return float("nan")


def _daily_records(observations: pd.DataFrame) -> pd.DataFrame:
    """Latest daily record per (listing_id, UTC date), mirroring labels."""
    frame = observations.copy()
    observed = pd.to_datetime(frame["observed_at_utc"], utc=True, errors="coerce", format="ISO8601")
    if observed.isna().any():
        raise ValueError("observations contains invalid observed_at_utc")
    frame["_observed"] = observed
    if "collected_at_utc" in frame.columns:
        collected = pd.to_datetime(
            frame["collected_at_utc"], utc=True, errors="coerce", format="ISO8601"
        )
        frame["_collected"] = collected.fillna(frame["_observed"])
    else:
        frame["_collected"] = frame["_observed"]
    if "observation_id" in frame.columns:
        frame["_obs_id"] = frame["observation_id"].astype("string").fillna("")
    else:
        frame["_obs_id"] = ""
    frame["_day"] = frame["_observed"].dt.normalize()
    frame = frame.sort_values(
        ["listing_id", "_day", "_observed", "_collected", "_obs_id"], kind="mergesort"
    )
    return frame.drop_duplicates(["listing_id", "_day"], keep="last").sort_values(
        ["listing_id", "_day"], kind="mergesort"
    ).reset_index(drop=True)


def build_point_in_time_features(observations: pd.DataFrame) -> pd.DataFrame:
    """One feature row per daily record, using only records dated on or before baseline.
    Histories are daily-collapsed records with date on or before the
    baseline date (the baseline check itself is included in counts and
    in prior mean/min aggregates; prev_* refer to the previous daily
    record before baseline).
    """
    daily = _daily_records(observations)
    rows: list[dict[str, object]] = []
    for listing_id, group in daily.groupby("listing_id", sort=False):
        days = list(group["_day"])
        prices = list(group["price_mad_cents"])
        statuses = list(group["availability_status"])
        strucks = list(group["struck_price_mad_cents"]) if "struck_price_mad_cents" in group else [None] * len(days)
        promotions = list(group["promotion_flag"])
        valid = [
            status == "available" and _valid_price(price)
            for status, price in zip(statuses, prices)
        ]
        first_day = days[0]
        valid_prices_so_far: list[float] = []
        valid_sequence: list[tuple[object, float]] = []  # (day, price)
        for index in range(len(days)):
            day = days[index]
            price = prices[index]
            is_valid = valid[index]
            if is_valid:
                valid_prices_so_far.append(float(price))
                valid_sequence.append((day, float(price)))
            prev_gap_days = float((day - days[index - 1]).days) if index > 0 else float("nan")
            prev_change_pct = float("nan")
            if index > 0 and is_valid and valid[index - 1]:
                prev_change_pct = (float(price) - float(prices[index - 1])) / float(prices[index - 1]) * 100.0
            if is_valid and valid_prices_so_far:
                current = float(price)
                mean_prior = sum(valid_prices_so_far) / len(valid_prices_so_far)
                price_vs_prior_mean_pct = (current - mean_prior) / mean_prior * 100.0
                min_prior = min(valid_prices_so_far)
                price_vs_prior_min_pct = (current - min_prior) / min_prior * 100.0
            else:
                price_vs_prior_mean_pct = float("nan")
                price_vs_prior_min_pct = float("nan")
            days_since_last_change = float("nan")
            for seq_index in range(1, len(valid_sequence)):
                if valid_sequence[seq_index][1] != valid_sequence[seq_index - 1][1]:
                    days_since_last_change = float((day - valid_sequence[seq_index][0]).days)
            rows.append(
                {
                    "listing_id": str(listing_id),
                    "baseline_date_utc": day.date().isoformat(),
                    "log_price": math.log(float(price)) if is_valid else float("nan"),
                    "n_prior_checks": index + 1,
                    "n_prior_valid": sum(valid[: index + 1]),
                    "days_since_first_seen": float((day - first_day).days),
                    "prev_gap_days": prev_gap_days,
                    "prev_change_pct": prev_change_pct,
                    "price_vs_prior_mean_pct": price_vs_prior_mean_pct,
                    "price_vs_prior_min_pct": price_vs_prior_min_pct,
                    "days_since_last_change": days_since_last_change,
                    "promotion_flag_latest": _promotion_value(promotions[index]),
                    "struck_discount_pct": (100.0 * (1.0 - float(price) / float(strucks[index]))
                    if is_valid and strucks[index] is not None and _valid_price(strucks[index]) and float(strucks[index]) > float(price) else float("nan")),
                }
            )
    return pd.DataFrame(rows)


def _category(value: object) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "missing"
    try:
        if pd.isna(value):
            return "missing"
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return text if text else "missing"

#: run11 matching-review scoped listings carry a normalized
#: ``prepared_category`` even where run12 ``listings.raw_category`` is NULL
#: (all 410 clean labeled rows are in the latter situation; see
#: data/processed/price_feature_audit_20261212.json).
SCOPED_CATEGORY_RELATIVE_PATH = Path("matching_review_run11") / "scoped_listings.csv"


def _resolve_scoped_path(scoped_path: Path | None, db_path: Path) -> Path | None:
    """Explicit path if given, else auto-detect the run11 scoped listings.

    Auto-detection checks alongside the database first
    (db_path.parent / SCOPED_CATEGORY_RELATIVE_PATH), then the canonical
    project location data/processed/matching_review_run11/scoped_listings.csv.
    Returns None when no scoped file is present (raw_category fallback only).
    """
    if scoped_path is not None:
        candidate = Path(scoped_path)
        return candidate if candidate.exists() else None
    candidates = [
        Path(db_path).parent / SCOPED_CATEGORY_RELATIVE_PATH,
        Path(__file__).resolve().parents[1] / "data" / "processed" / SCOPED_CATEGORY_RELATIVE_PATH,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_scoped_categories(scoped_path: Path) -> pd.DataFrame:
    """listing_id -> prepared_category/brand/capacity/energy from scoped CSV."""
    header = pd.read_csv(scoped_path, nrows=0)
    wanted = [c for c in ("listing_id", "prepared_category", "normalized_brand", "prepared_capacity", "capacity_unit", "raw_energy_class") if c in header.columns]
    if "listing_id" not in wanted or "prepared_category" not in wanted:
        return pd.DataFrame(columns=["listing_id", "prepared_category"])
    frame = pd.read_csv(scoped_path, usecols=wanted, dtype=str)
    for col in ("normalized_brand", "prepared_capacity", "capacity_unit", "raw_energy_class"):
        if col not in frame.columns:
            frame[col] = pd.NA
    if "raw_energy_class" in frame.columns:
        frame = frame.rename(columns={"raw_energy_class": "scoped_energy_class"})
    return frame.drop_duplicates("listing_id", keep="first").reset_index(drop=True)


def build_dataset(
    db_path: Path, scoped_path: Path | None = None
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    resolved_scoped = _resolve_scoped_path(scoped_path, db_path)
    scoped = load_scoped_categories(resolved_scoped) if resolved_scoped is not None else None
    with connect_read_only(db_path) as con:
        observations = quarantine_observations(load_observations(con))
        metadata = load_listing_metadata(con)
    labels = build_next_check_labels(observations, max_gap_days=3, drop_fraction=0.90)
    features = build_point_in_time_features(observations)
    dataset = labels.merge(features, on=["listing_id", "baseline_date_utc"], how="left", validate="one_to_one")
    dataset = dataset.merge(metadata, on="listing_id", how="left", validate="many_to_one")
    if scoped is not None:
        dataset = dataset.merge(scoped, on="listing_id", how="left", validate="many_to_one")
    else:
        for col in ("prepared_category", "normalized_brand", "prepared_capacity", "capacity_unit", "raw_energy_class"):
            dataset[col] = pd.NA
    dataset["retailer_id"] = dataset["retailer_id"].map(_category)
    raw = dataset["raw_category"] if "raw_category" in dataset else pd.Series(pd.NA, index=dataset.index)
    prepared = dataset["prepared_category"]
    dataset["category"] = [
        _category(r) if _category(r) != "missing" else _category(p) for r, p in zip(raw, prepared)
    ]
    dataset["brand"] = [
        _category(b) if _category(b) != "missing" else _category(nb)
        for b, nb in zip(dataset["raw_brand"], dataset["normalized_brand"])
    ]
    def _cap_num(v):
        try:
            x = float(str(v).replace(",", "."))
            return x if x > 0 else float("nan")
        except (TypeError, ValueError):
            return float("nan")
    caps = []
    for c, pc in zip(dataset["raw_capacity"], dataset["prepared_capacity"]):
        v = _cap_num(c)
        caps.append(v if v == v else _cap_num(pc))
    dataset["capacity_value"] = caps
    scoped_energy = dataset["scoped_energy_class"] if "scoped_energy_class" in dataset else pd.Series(pd.NA, index=dataset.index)
    dataset["energy_class"] = [_category(e) if _category(e) != "missing" else _category(se) for e, se in zip(dataset["raw_energy_class"], scoped_energy)]
    dataset = dataset.drop(columns=["prepared_category", "normalized_brand", "prepared_capacity", "capacity_unit", "scoped_energy_class"], errors="ignore")
    # Competitor features (leakage-safe as-of baseline) from intake groups.
    try:
        from scripts.competitor_features import FEATURE_COLUMNS, build_competitor_features, load_intake_groups
        groups_path = Path(__file__).resolve().parents[1] / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv"
        if groups_path.exists():
            comp = build_competitor_features(observations, load_intake_groups(groups_path),
                                             baselines=dataset[["listing_id", "baseline_date_utc"]])
            dataset = dataset.merge(comp.drop(columns=["canonical_group_id"]), on=["listing_id", "baseline_date_utc"], how="left", validate="one_to_one")
        else:
            for c in FEATURE_COLUMNS:
                dataset[c] = float("nan")
    except Exception:
        for c in ("competitor_min_price_cents", "competitor_mean_price_cents", "price_above_market_pct",
                  "price_rank_among_competitors", "competitor_count", "competitor_recent_drop", "market_price_dispersion_pct"):
            dataset[c] = float("nan")
    labeled = dataset.loc[dataset["label"].notna()].copy()
    labeled["label"] = labeled["label"].astype(int)
    labeled = labeled.sort_values(["listing_id", "baseline_date_utc"], kind="mergesort").reset_index(drop=True)
    return labeled, labels, dataset


def make_preprocessor(scale_numeric: bool) -> ColumnTransformer:
    numeric_steps: list[tuple[str, object]] = [("imputer", SimpleImputer(strategy="median"))]
    if scale_numeric:
        numeric_steps.append(("scaler", StandardScaler()))
    return ColumnTransformer(
        [
            ("num", Pipeline(numeric_steps), NUMERIC_FEATURES),
            (
                "cat",
                Pipeline(
                    [
                        ("imputer", SimpleImputer(strategy="constant", fill_value="missing")),
                        ("onehot", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                CATEGORICAL_FEATURES,
            ),
        ],
        remainder="drop",
    )


def make_candidates() -> dict[str, Pipeline]:
    return {
        "dummy_prior": Pipeline(
            [("preprocess", make_preprocessor(scale_numeric=False)), ("model", DummyClassifier(strategy="prior"))]
        ),
        "logistic_regression": Pipeline(
            [
                ("preprocess", make_preprocessor(scale_numeric=True)),
                ("model", LogisticRegression(max_iter=1000)),
            ]
        ),
        "hist_gradient_boosting": Pipeline(
            [
                ("preprocess", make_preprocessor(scale_numeric=False)),
                ("model", HistGradientBoostingClassifier(random_state=42)),
            ]
        ),
    }


def compute_metrics(y_true: np.ndarray, y_prob: np.ndarray) -> dict[str, float]:
    y_pred = (y_prob >= 0.5).astype(int)
    return {
        "average_precision": float(average_precision_score(y_true, y_prob)),
        "roc_auc": float(roc_auc_score(y_true, y_prob)),
        "brier": float(brier_score_loss(y_true, y_prob)),
        "precision_at_0.5": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall_at_0.5": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1_at_0.5": float(f1_score(y_true, y_pred, zero_division=0)),
    }


def evaluate_oof(X: pd.DataFrame, y: np.ndarray, groups: pd.Series) -> dict[str, dict[str, float]]:
    splitter = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
    folds = list(splitter.split(X, y, groups))
    results: dict[str, dict[str, float]] = {}
    for name, template in make_candidates().items():
        oof_prob = np.full(len(X), np.nan)
        for train_idx, test_idx in folds:
            model = clone(template)
            model.fit(X.iloc[train_idx], y[train_idx])
            proba = model.predict_proba(X.iloc[test_idx])
            classes = list(model.classes_)
            positive_column = classes.index(1) if 1 in classes else 1
            oof_prob[test_idx] = proba[:, positive_column] if proba.shape[1] > positive_column else 0.0
        if np.isnan(oof_prob).any():
            raise RuntimeError(f"OOF predictions incomplete for {name}")
        results[name] = compute_metrics(y, oof_prob)
    return results


def _date_range(series: pd.Series) -> dict[str, str | None]:
    values = [str(v) for v in series.dropna().tolist()]
    return {"min": min(values) if values else None, "max": max(values) if values else None}


def build_manifest(
    *,
    db_path: Path,
    labeled: pd.DataFrame,
    all_labels: pd.DataFrame,
    metrics: dict[str, dict[str, float]],
    self_check: dict[str, object],
    model_path: Path,
) -> dict[str, object]:
    y = labeled["label"]
    return {
        "status": "exploratory_not_validated",
        "rule_version": NEXT_CHECK_RULE_VERSION,
        "target": "next recorded check price drop of at least 10% (next_price_cents * 10 denominator rule via drop_fraction=0.90) within max_gap_days=3",
        "parameters": {"max_gap_days": 3, "drop_fraction": 0.90},
        "database_path": str(db_path),
        "model_path": str(model_path),
        "selected_model": "logistic_regression",
        "features": {
            "numeric": NUMERIC_FEATURES,
            "categorical": CATEGORICAL_FEATURES,
            "definitions": {
                "log_price": "natural log of baseline valid price in MAD cents",
                "n_prior_checks": "daily-collapsed checks for listing with date on or before baseline (including baseline, prior to next check)",
                "n_prior_valid": "valid (available, positive integer-cent) daily checks on or before baseline",
                "days_since_first_seen": "baseline date minus first daily-record date for listing",
                "prev_gap_days": "baseline date minus previous daily-record date; NaN if none",
                "prev_change_pct": "100*(baseline-prev daily price)/prev daily price; NaN if previous/current invalid or no previous",
                "price_vs_prior_mean_pct": "100*(baseline-mean valid price on or before baseline)/mean; NaN if no valid price",
                "price_vs_prior_min_pct": "100*(baseline-min valid price on or before baseline)/min; NaN if no valid price",
                "days_since_last_change": "days from baseline to most recent valid-price change on or before baseline; NaN if never changed",
                "promotion_flag_latest": "promotion flag of latest daily record at baseline, numeric (1/0), NaN if missing/unparseable",
                "retailer_id": "listing retailer_id as recorded, 'missing' if absent",
                "category": "listing raw_category as recorded when present, else run11 scoped prepared_category joined by listing_id, else 'missing'",
            },
            "forbidden": sorted(FORBIDDEN_FEATURES) + ["next_* (any column starting with next_)"],
        },
        "counts": {
            "total_baselines": int(len(all_labels)),
            "labeled_rows": int(len(labeled)),
            "positive": int((y == 1).sum()),
            "negative": int((y == 0).sum()),
            "unknown_rows": int(all_labels["label"].isna().sum()),
            "distinct_listings_total": int(all_labels["listing_id"].nunique()),
            "distinct_listings_labeled": int(labeled["listing_id"].nunique()),
            "distinct_listings_positive": int(labeled.loc[y == 1, "listing_id"].nunique()),
            "distinct_listings_negative": int(labeled.loc[y == 0, "listing_id"].nunique()),
        },
        "dates": {
            "baseline_date_labeled": _date_range(labeled["baseline_date_utc"]),
            "next_check_date_labeled": _date_range(labeled["next_check_date_utc"]),
            "baseline_date_all": _date_range(all_labels["baseline_date_utc"]),
        },
        "cross_validation": {
            "method": "StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42) by listing_id",
            "group_column": "listing_id",
            "metrics": "pooled out-of-fold predictions",
        },
        "metrics": metrics,
        "self_check": self_check,
        "limitations": [
            "Exploratory only (status exploratory_not_validated): tiny labeled sample with very few positives; metrics are unstable and support no buy/wait recommendation.",
            "Same-listing next-recorded-check target only, not the original 15-day cross-retailer market-minimum target; no canonical product identity is inferred.",
            "Database snapshot spans only a few dates; temporal drift, seasonality, and future retailer behaviour are untested. No holdout by time was performed.",
            "Only available-to-available pairs with valid positive integer-cent prices and gap of at most 3 days are labeled; all other baselines are unknown and excluded from training.",
            "Preprocessing (median/constant imputation, scaling, one-hot) is fit on training folds only for OOF metrics; final pipeline is refit on all labeled rows.",
            "promotion_flag is missing in this snapshot, so promotion_flag_latest is effectively uninformative here.",
            "Prices are used exactly as recorded in MAD cents; no tax, shipping, promotion, or currency normalization is applied.",
            "Listing metadata is joined as recorded stable listing fields only; no title/url features are used.",
        ],
    }


def render_report(manifest: dict[str, object]) -> str:
    metrics: dict[str, dict[str, float]] = manifest["metrics"]  # type: ignore[assignment]
    lines = [
        "# Exploratory next-check price-drop model",
        "",
        f"Status: `{manifest['status']}` (not validated for buy/wait decisions).",
        "",
        f"- Target: {manifest['target']}",
        f"- Rule version: `{manifest['rule_version']}`",
        f"- Database: `{manifest['database_path']}`",
        f"- Selected (refit) model: `{manifest['selected_model']}`",
        "",
        "## Counts",
        "",
    ]
    for key, value in manifest["counts"].items():  # type: ignore[union-attr]
        lines.append(f"- {key}: {value}")
    lines += ["", "## Dates", ""]
    for key, value in manifest["dates"].items():  # type: ignore[union-attr]
        lines.append(f"- {key}: {value['min']} to {value['max']}")
    lines += [
        "",
        "## Out-of-fold metrics (StratifiedGroupKFold by listing_id, pooled OOF)",
        "",
        "| model | AP | ROC-AUC | Brier | P@0.5 | R@0.5 | F1@0.5 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in metrics.items():
        lines.append(
            f"| {name} | {row['average_precision']:.4f} | {row['roc_auc']:.4f} | "
            f"{row['brier']:.4f} | {row['precision_at_0.5']:.4f} | {row['recall_at_0.5']:.4f} | {row['f1_at_0.5']:.4f} |"
        )
    lines += ["", "## Limitations", ""]
    for item in manifest["limitations"]:  # type: ignore[union-attr]
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def train(args: argparse.Namespace) -> dict[str, object]:
    db_path = Path(args.db)
    output_dir = Path(args.output_dir)
    model_path = Path(args.model_path)
    manifest_path = Path(args.manifest_path)
    for existing in (output_dir, model_path, manifest_path):
        if existing.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {existing}")
    if set(FEATURES) & FORBIDDEN_FEATURES or any(c.startswith("next_") for c in FEATURES):
        raise ValueError("forbidden feature present in feature list")
    labeled, all_labels, _dataset = build_dataset(db_path)
    if labeled.empty:
        raise ValueError("no labeled rows")
    if labeled["label"].nunique() != 2:
        raise ValueError("labeled rows must contain both classes")
    X = labeled[FEATURES].copy()
    y = labeled["label"].to_numpy(dtype=int)
    groups = labeled["listing_id"]
    metrics = evaluate_oof(X, y, groups)
    final_model = make_candidates()["logistic_regression"]
    final_model.fit(X, y)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_model, model_path)
    reloaded = joblib.load(model_path)
    first_row = X.iloc[[0]]
    first_proba = reloaded.predict_proba(first_row)[0]
    classes = list(reloaded.classes_)
    prob_positive = float(first_proba[classes.index(1)]) if 1 in classes else float(first_proba[-1])
    self_check = {
        "row_index": 0,
        "listing_id": str(labeled.iloc[0]["listing_id"]),
        "baseline_date_utc": str(labeled.iloc[0]["baseline_date_utc"]),
        "predicted_label": int(reloaded.predict(first_row)[0]),
        "prob_positive": prob_positive,
        "true_label": int(y[0]),
    }
    manifest = build_manifest(db_path=db_path, labeled=labeled, all_labels=all_labels, metrics=metrics, self_check=self_check, model_path=model_path)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / "report.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output_dir / "report.md").write_text(render_report(manifest), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest = train(args)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    counts = manifest["counts"]
    print(
        f"wrote model to {args.model_path} and manifest to {args.manifest_path}; "
        f"reports in {args.output_dir} "
        f"(labeled={counts['labeled_rows']}, positive={counts['positive']}, negative={counts['negative']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())