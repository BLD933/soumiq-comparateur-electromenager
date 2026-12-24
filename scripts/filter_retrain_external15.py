"""Filter external15 to household appliances and retrain the 15-day model.

The source panel is a general-retail price history. This script keeps
only household appliance categories, preserves the original panel as
``panel_all_categories.csv``, retrains external15 v5 on the filtered panel,
and regenerates the replay/report artifacts consumed by the app.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import joblib
import pandas as pd

from scripts.train_external15 import (
    HORIZON_DAYS,
    build_baselines,
    chronological_splits,
    features_from_daily_series,
    main as train_main,
)

APPLIANCE_CATEGORIES = (
    "refrigerator",
    "dishwasher",
    "microwave",
    "toaster oven",
    "coffee maker",
    "air fryer",
    "blender",
    "pressure cooker",
    "stand mixer",
    "robot vacuum",
    "cordless vacuum",
    "humidifier",
    "space heater",
)


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def generate_replay(panel: pd.DataFrame, model) -> pd.DataFrame:
    baselines = build_baselines(panel)
    split = chronological_splits(baselines)
    holdout = split["segments"]["holdout"]
    rows = []
    for _, row in holdout.iterrows():
        day = pd.Timestamp(row["day"])
        currency = panel.loc[
            (panel.country == row["country"]) & (panel.product_id == row["product_id"])
        ].currency.iloc[0]
        group = panel.loc[
            (panel.country == row["country"])
            & (panel.product_id == row["product_id"])
            & (panel.currency == currency)
        ].sort_values("day").set_index("day")
        future = group.reindex(pd.date_range(day + pd.Timedelta(days=1), periods=HORIZON_DAYS))
        if future["price_cents"].isna().any() or day not in group.index:
            continue
        future_prices = future.price_cents.astype("int64")
        rows.append({
            "country": row["country"],
            "product_id": row["product_id"],
            "name": group.iloc[0]["name"],
            "currency": currency,
            "day": day.strftime("%Y-%m-%d"),
            "price_cents": int(group.loc[day, "price_cents"]),
            "min_future_cents": int(future_prices.min()),
        })
    replay = pd.DataFrame(rows)
    if replay.empty:
        raise RuntimeError("No complete holdout replay windows found")
    features = []
    for _, row in replay.iterrows():
        day = pd.Timestamp(row["day"])
        history = panel.loc[
            (panel.country == row["country"])
            & (panel.product_id == row["product_id"])
            & (panel.currency == row["currency"])
            & (panel.day <= day)
        ].sort_values("day")
        feature = features_from_daily_series(
            history.day.tolist(), history.price_cents.to_numpy() / 100.0,
            row["country"], str(history.category.iloc[0]),
        )
        if feature is None:
            raise RuntimeError("Replay row lacks the trainer's minimum history")
        features.append(feature)
    frame = pd.DataFrame(features, columns=list(model.feature_names_in_))
    replay["probability"] = model.predict_proba(frame)[:, list(model.classes_).index(1)]
    return replay.sort_values(["country", "name", "product_id", "day"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--external-dir", type=Path, default=Path("data/processed/external15"))
    parser.add_argument("--model-path", type=Path, default=Path("models/external15_price_drop_v5.joblib"))
    parser.add_argument("--manifest-path", type=Path, default=Path("models/external15_price_drop_v5_manifest.json"))
    parser.add_argument("--train-report-path", type=Path, default=Path("data/processed/external15_v5/report.json"))
    parser.add_argument("--app-report-path", type=Path, default=Path("data/processed/external15/report.json"))
    args = parser.parse_args(argv)

    external = args.external_dir
    panel_path = external / "panel.csv"
    backup_path = external / "panel_all_categories.csv"
    if not backup_path.exists():
        shutil.copyfile(panel_path, backup_path)
    source = pd.read_csv(backup_path)
    filtered = source.loc[source.category.isin(APPLIANCE_CATEGORIES)].copy()
    if filtered.empty:
        raise RuntimeError("No appliance categories found in the source panel")
    if set(filtered.currency.astype(str).str.upper()) != {"MAD"}:
        raise RuntimeError("external15 panel must be MAD-only; run scripts/normalize_external15_currency.py first")
    # One daily minimum per product and day after currency harmonization.
    filtered = (filtered.sort_values(["country", "product_id", "currency", "day", "price_cents", "shop"], kind="mergesort")
                        .drop_duplicates(["country", "product_id", "currency", "day"], keep="first")
                        .reset_index(drop=True))
    filtered.to_csv(panel_path, index=False)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        temp_model = tmp / "model.joblib"
        temp_manifest = tmp / "manifest.json"
        temp_report = tmp / "report.json"
        code = train_main([
            "--panel", str(panel_path),
            "--model-path", str(temp_model),
            "--manifest-path", str(temp_manifest),
            "--report-path", str(temp_report),
        ])
        if code != 0:
            return code
        model = joblib.load(temp_model)
        manifest = json.loads(temp_manifest.read_text(encoding="utf-8"))
        replay = generate_replay(filtered.assign(day=pd.to_datetime(filtered.day)), model)
        replay_path = external / "replay.csv"
        replay.to_csv(replay_path, index=False)

        baselines = build_baselines(filtered.assign(day=pd.to_datetime(filtered.day)))
        split = chronological_splits(baselines)
        countries = sorted(filtered.country.unique().tolist())
        currencies = sorted(filtered.currency.unique().tolist())
        panel_dates = pd.to_datetime(filtered.day)
        panel_meta = {
            "path": str(panel_path),
            "sha256": digest(panel_path),
            "rows": int(len(filtered)),
            "products": int(filtered.product_id.nunique()),
            "countries": countries,
            "currencies": currencies,
            "date_min": str(panel_dates.min().date()),
            "date_max": str(panel_dates.max().date()),
            "valid_rows": int(len(filtered)),
            "daily_minimum_rows": int(len(filtered)),
        }
        labels = {
            "complete_windows": int(len(baselines)),
            "positives": int(baselines.label.sum()),
            "negatives": int(len(baselines) - baselines.label.sum()),
            "prevalence": float(baselines.label.mean()),
            "positive_products": int(baselines.loc[baselines.label == 1, "product_id"].nunique()),
        }
        report = {
            "status": "trained",
            "reason": None,
            "target": "any_daily_minimum_at_most_90pct_of_baseline_within_15_days",
            "horizon_days": HORIZON_DAYS,
            "drop_fraction": 0.1,
            "selected_model": manifest["selected_model"],
            "selected_threshold": float(manifest["threshold"]),
            "panel": panel_meta,
            "labels": labels,
            "splits": {
                "test_start": str(split["segments"]["holdout"].day.min().date()),
                "calibration_start": str(split["segments"]["calibration"].day.min().date()),
                "test": {"n": int(len(replay))},
            },
            "holdout_metrics": manifest["holdout_metrics"],
            "numeric_features": manifest["numeric_features"],
            "categorical_features": manifest["categorical_features"],
            "allowed_appliance_categories": list(APPLIANCE_CATEGORIES),
            "scope_note": "Historical household-appliance price subset.",
            "artifacts": {
                "model": str(args.model_path),
                "model_sha256": digest(temp_model),
                "replay": str(replay_path),
                "replay_sha256": digest(replay_path),
                "report": str(args.app_report_path),
            },
        }
        args.model_path.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        args.train_report_path.parent.mkdir(parents=True, exist_ok=True)
        args.app_report_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(temp_model, args.model_path)
        args.manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        args.train_report_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        args.app_report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"appliance panel rows={len(filtered)} products={filtered.product_id.nunique()} replay={len(replay)}")
    print(f"selected={manifest['selected_model']} threshold={manifest['threshold']:.2f} "
          f"holdout_AP={manifest['holdout_metrics']['average_precision']:.4f} "
          f"ROC_AUC={manifest['holdout_metrics']['roc_auc']:.4f} "
          f"F1={manifest['holdout_metrics']['f1']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
