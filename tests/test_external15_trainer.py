"""Tests for the reconstructed external15 v5 trainer and its app display."""

import json
import tempfile
import unittest
from pathlib import Path

import joblib
import pandas as pd

from appliance_compare.app_data import external15_v5_display
from scripts.train_external15 import features_from_daily_series, main


def _synthetic_panel() -> pd.DataFrame:
    days = pd.date_range("2025-01-01", periods=170, freq="D")
    specs = [
        ("France", "prod_a", "webcam", "EUR", [10000] * 40 + [8000] * 130),
        ("France", "prod_b", "webcam", "EUR", [5000] * 70 + [4000] * 100),
        ("Spain", "prod_c", "refrigerator", "EUR",
         [10000 - (i % 20) * 50 for i in range(170)]),
        ("Germany", "prod_d", "washing_machine", "EUR", [20000] * 55 + [15000] * 115),
        ("Italy", "prod_e", "oven", "EUR", [7000] * 170),
        ("France", "prod_f", "television", "EUR", [30000] * 115 + [20000] * 55),
        ("Spain", "prod_g", "dishwasher", "EUR",
         [8000 - (i % 15) * 80 for i in range(170)]),
        ("Germany", "prod_h", "oven", "EUR", [9000] * 85 + [7000] * 85),
    ]
    rows = []
    for country, product_id, category, currency, prices in specs:
        for day, price in zip(days, prices):
            rows.append({"country": country, "product_id": product_id, "name": product_id,
                         "category": category, "currency": currency, "day": day,
                         "price_cents": price, "shop": "synthetic"})
    return pd.DataFrame(rows)


class External15FeatureTests(unittest.TestCase):
    def test_constant_series_features_are_zero(self):
        days = pd.date_range("2026-12-01", periods=10, freq="D")
        feats = features_from_daily_series(days, [100.0] * 10, "Maroc", "unknown")
        self.assertIsNotNone(feats)
        for key in ("price_vs_mean7", "price_vs_min7", "price_vs_max7",
                    "price_vs_mean14", "momentum_1d", "momentum_7d", "volatility7"):
            self.assertAlmostEqual(feats[key], 0.0, places=9, msg=key)
        self.assertEqual(feats["change_freq_7"], 0.0)
        self.assertEqual(feats["n_obs_7"], 7.0)
        self.assertEqual(feats["days_since_last_change"], 9.0)
        for key in ("price_vs_mean30", "price_vs_min30", "price_vs_max30", "volatility30",
                    "momentum_14d", "trend30", "price_vs_ewma21", "price_vs_alltime_min",
                    "price_vs_alltime_max", "last_change_pct", "max_down_15"):
            self.assertAlmostEqual(feats[key], 0.0, places=9, msg=key)
        self.assertEqual(feats["range_position_alltime"], 0.5)

    def test_step_series_mean_feature(self):
        days = pd.date_range("2026-12-01", periods=8, freq="D")
        feats = features_from_daily_series(days, [100.0] * 7 + [80.0], "Maroc", "unknown")
        self.assertAlmostEqual(feats["price_vs_mean7"], 80.0 / ((100.0 * 6 + 80.0) / 7) - 1, places=9)
        self.assertAlmostEqual(feats["prev_drop_depth_15"], 0.2, places=9)
        self.assertAlmostEqual(feats["price_vs_alltime_min"], 0.0, places=9)
        self.assertAlmostEqual(feats["price_vs_alltime_max"], -0.2, places=9)
        self.assertAlmostEqual(feats["range_position_alltime"], 0.0, places=9)
        self.assertAlmostEqual(feats["last_change_pct"], -0.2, places=9)
        self.assertAlmostEqual(feats["max_down_15"], -0.2, places=9)

    def test_insufficient_history_returns_none(self):
        days = pd.date_range("2026-12-01", periods=3, freq="D")
        self.assertIsNone(features_from_daily_series(days, [100.0] * 3, "Maroc", "unknown"))


class External15DisplayTests(unittest.TestCase):
    def test_non_calculable_text_mentions_minimum_history(self):
        display = external15_v5_display(None)
        self.assertFalse(display["available"])
        self.assertIn("4 relevés minimum", display["text"])

    def test_foreign_score_is_labelled_exploratory(self):
        display = external15_v5_display({"probability": 0.42, "threshold": 0.2,
                                         "baseline_date": "2026-12-04", "n_days": 9})
        self.assertTrue(display["available"])
        self.assertIn("42.0 %", display["text"])
        self.assertIn("au-dessus du seuil", display["text"])
        self.assertIn("exploratoire", display["text"])
        self.assertEqual(display["modes"], [])
        self.assertIsNone(display["mode_reached"])

    def test_precision_modes_and_reached_mode(self):
        modes = [
            {"precision_target": 0.75, "threshold": 0.667, "calibration_precision": 0.768,
             "holdout_precision": 0.817, "holdout_recall": 0.023, "holdout_tp": 49, "holdout_alerts": 60},
            {"precision_target": 0.70, "threshold": 0.646, "calibration_precision": 0.718,
             "holdout_precision": 0.687, "holdout_recall": 0.032, "holdout_tp": 68, "holdout_alerts": 99},
        ]
        display = external15_v5_display({
            "probability": 0.65, "threshold": 0.21, "precision_modes": modes,
            "balanced": {"threshold": 0.21, "precision": 0.3015, "recall": 0.5645},
        })
        self.assertTrue(display["available"])
        self.assertEqual(display["mode_reached"]["precision_target"], 0.70)
        self.assertIn("Mode haute précision atteint", display["text"])
        self.assertIn("68.7 %", display["text"])
        self.assertEqual(len(display["modes"]), 2)
        self.assertEqual(display["balanced"]["precision"], 0.3015)
        below = external15_v5_display({"probability": 0.30, "threshold": 0.21, "precision_modes": modes})
        self.assertIsNone(below["mode_reached"])
        self.assertNotIn("Mode haute précision", below["text"])
        top = external15_v5_display({"probability": 0.80, "threshold": 0.21, "precision_modes": modes})
        self.assertEqual(top["mode_reached"]["precision_target"], 0.75)


class External15TrainerEndToEndTests(unittest.TestCase):
    def test_trainer_writes_model_manifest_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel_path = root / "panel.csv"
            _synthetic_panel().to_csv(panel_path, index=False)
            model_path = root / "model.joblib"
            manifest_path = root / "manifest.json"
            report_path = root / "report.json"
            code = main(["--panel", str(panel_path), "--model-path", str(model_path),
                         "--manifest-path", str(manifest_path), "--report-path", str(report_path)])
            self.assertEqual(code, 0)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertIn(manifest["selected_model"], manifest["candidates_grouped_cv_average_precision"])
            self.assertGreater(manifest["threshold"], 0.0)
            self.assertLess(manifest["threshold"], 1.0)
            self.assertGreater(manifest["holdout_metrics"]["n"], 0)
            self.assertGreater(manifest["positives"], 0)
            model = joblib.load(model_path)
            days = pd.date_range("2026-12-01", periods=10, freq="D")
            feats = features_from_daily_series(days, [100.0] * 10, "Maroc", "unknown")
            frame = pd.DataFrame([feats], columns=list(model.feature_names_in_))
            proba = model.predict_proba(frame)[0]
            self.assertAlmostEqual(float(proba.sum()), 1.0, places=6)
            self.assertTrue(all(1.0 >= float(p) >= 0.0 for p in proba))

    def test_trainer_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel_path = root / "panel.csv"
            _synthetic_panel().to_csv(panel_path, index=False)
            existing = root / "model.joblib"
            existing.write_bytes(b"old")
            code = main(["--panel", str(panel_path), "--model-path", str(existing),
                         "--manifest-path", str(root / "m.json"), "--report-path", str(root / "r.json")])
            self.assertEqual(code, 2)
            self.assertEqual(existing.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
