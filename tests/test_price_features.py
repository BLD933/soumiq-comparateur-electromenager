import unittest

import pandas as pd

from appliance_compare.price_features import build_price_features


class PriceFeatureTests(unittest.TestCase):
    def test_features_use_only_observations_at_or_before_baseline(self):
        daily = pd.DataFrame([
            {"canonical_product_id": "p", "date_utc": f"2026-01-{day:02d}", "complete_coverage": True,
             "minimum_price_cents": price, "maximum_price_cents": price + 100,
             "price_spread_cents": 100, "available_store_count": 2, "promotion_flag": 0}
            for day, price in [(1, 1000), (2, 1000), (3, 900), (4, 900), (5, 800)]
        ] + [{"canonical_product_id": "p", "date_utc": "2026-01-06", "complete_coverage": False,
              "minimum_price_cents": None, "maximum_price_cents": None,
              "price_spread_cents": None, "available_store_count": None, "promotion_flag": None}])
        features = build_price_features(daily).set_index("baseline_date_utc")
        self.assertEqual(features.loc["2026-01-05", "current_minimum_price_cents"], 800)
        self.assertEqual(features.loc["2026-01-05", "valid_observations_prior_7d"], 4)
        self.assertAlmostEqual(features.loc["2026-01-05", "change_from_prior_valid_price"], -1 / 9)
        self.assertEqual(features.loc["2026-01-05", "days_since_last_valid_change"], 0)
        prefix = build_price_features(daily.iloc[:4]).set_index("baseline_date_utc")
        pd.testing.assert_frame_equal(features.loc[:"2026-01-04"], prefix, check_dtype=False)
        self.assertTrue(pd.isna(features.loc["2026-01-06", "current_minimum_price_cents"]))
        self.assertTrue(pd.isna(features.loc["2026-01-06", "change_from_prior_valid_price"]))
        self.assertTrue(pd.isna(features.loc["2026-01-06", "days_since_last_valid_change"]))
        week = daily.iloc[:5].copy()
        week["date_utc"] = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-08"]
        last = build_price_features(week).iloc[-1]
        self.assertEqual(last["valid_observations_prior_7d"], 4)
        self.assertEqual(last["change_from_7d_prior_valid_price"], -0.2)


if __name__ == "__main__":
    unittest.main()
