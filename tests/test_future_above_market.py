"""Narrow checks for the fenced future above-market trainer (no DB training)."""

import math
import unittest

import pandas as pd

from scripts.train_future_above_market import (
    ABLATION_FEATURES,
    ABLATION_LABEL,
    EXCLUDED_COMPETITOR_FEATURES,
    FEATURES,
    HEADLINE_NUMERIC_FEATURES,
    future_above_market_label,
)


class FutureAboveMarketLabelTests(unittest.TestCase):
    def test_exact_boundary_110x_is_positive(self):
        # 11000 == 1.10 * 10000 exactly -> 1 (integer arithmetic, no float drift)
        self.assertEqual(future_above_market_label(11000, 10000, 1), 1)
        self.assertEqual(future_above_market_label(11001, 10000, 3), 1)

    def test_just_below_boundary_is_negative(self):
        self.assertEqual(future_above_market_label(10999, 10000, 1), 0)
        self.assertEqual(future_above_market_label(10000, 10000, 2), 0)

    def test_missing_competitor_is_null_never_zero(self):
        for cmin, count in [(None, 1), (float("nan"), 1), (10000, 0), (10000, None),
                            (10000, float("nan")), (0, 1), (None, None)]:
            with self.subTest(cmin=cmin, count=count):
                self.assertTrue(pd.isna(future_above_market_label(11000, cmin, count)))

    def test_invalid_prices_are_null(self):
        for price, cmin in [(None, 10000), (11000.5, 10000), (-5, 10000), (11000, 10000.5)]:
            with self.subTest(price=price, cmin=cmin):
                self.assertTrue(pd.isna(future_above_market_label(price, cmin, 1)))


class ExclusionEnforcementTests(unittest.TestCase):
    def test_headline_excludes_all_competitor_features(self):
        self.assertFalse(set(FEATURES) & set(EXCLUDED_COMPETITOR_FEATURES))
        for col in EXCLUDED_COMPETITOR_FEATURES:
            self.assertNotIn(col, FEATURES)
            self.assertIn(col, ABLATION_FEATURES)

    def test_headline_is_exactly_the_allowed_list(self):
        self.assertEqual(
            HEADLINE_NUMERIC_FEATURES,
            ["log_price", "n_prior_checks", "n_prior_valid", "days_since_first_seen",
             "prev_gap_days", "prev_change_pct", "price_vs_prior_mean_pct",
             "price_vs_prior_min_pct", "days_since_last_change",
             "promotion_flag_latest", "capacity_value"],
        )
        self.assertEqual(FEATURES[-4:], ["retailer_id", "category", "brand", "energy_class"])
        self.assertNotIn("struck_discount_pct", FEATURES)

    def test_ablation_labeled_as_leakage_sensitivity_only(self):
        self.assertIn("autocorrelation leakage", ABLATION_LABEL)
        self.assertIn("sensitivity only", ABLATION_LABEL)


if __name__ == "__main__":
    unittest.main()
