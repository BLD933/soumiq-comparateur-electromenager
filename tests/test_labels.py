import unittest

import pandas as pd

from appliance_compare.labels import build_daily_minimum, build_price_labels


class PriceDataPreparationTests(unittest.TestCase):
    def test_daily_coverage_and_fifteen_day_boundaries(self):
        observations = []
        products = {
            "drop_125": (10000, 8750, None),
            "drop_exact": (10000, 9000, None),
            "no_drop": (10000, 9001, None),
            "gap": (10000, 9001, 8),
        }
        for product_id, (baseline, day15, missing_day) in products.items():
            listings = [f"{product_id}_available", f"{product_id}_unavailable"]
            for day in range(16):
                for listing_id in listings:
                    if day == missing_day and listing_id.endswith("unavailable"):
                        continue
                    available = listing_id.endswith("_available")
                    price = baseline if day == 0 else (day15 if day == 15 else baseline)
                    observations.append({
                        "listing_id": listing_id,
                        "observed_at_utc": f"2026-01-{day + 1:02d}T12:00:00Z",
                        "price_mad_cents": price if available else None,
                        "availability_status": "available" if available else "unavailable",
                        "promotion_flag": None,
                    })
        daily = build_daily_minimum(
            pd.DataFrame(observations),
            {product_id: [f"{product_id}_available", f"{product_id}_unavailable"] for product_id in products},
            "2026-01-01T00:00:00Z",
            "2026-01-16T23:59:59Z",
        )
        labels = build_price_labels(daily)
        first = labels.set_index(["canonical_product_id", "baseline_date_utc"])
        self.assertEqual(first.loc[("drop_125", "2026-01-01"), "label"], 1)
        self.assertEqual(first.loc[("drop_exact", "2026-01-01"), "label"], 1)
        self.assertEqual(first.loc[("drop_exact", "2026-01-01"), "qualifying_date_utc"], "2026-01-16")
        self.assertEqual(first.loc[("no_drop", "2026-01-01"), "label"], 0)
        self.assertTrue(pd.isna(first.loc[("gap", "2026-01-01"), "label"]))
        failed_obs = pd.concat([pd.DataFrame(observations), pd.DataFrame([{
            "listing_id": "drop_125_unavailable",
            "observed_at_utc": "2026-01-02T23:00:00Z",
            "price_mad_cents": None,
            "availability_status": "collection_failed",
            "promotion_flag": None,
        }])], ignore_index=True)
        failed_minimum = build_daily_minimum(
            failed_obs,
            {"drop_125": ["drop_125_available", "drop_125_unavailable"]},
            "2026-01-02T00:00:00Z",
            "2026-01-02T00:00:00Z",
        )
        self.assertFalse(bool(failed_minimum.iloc[0]["complete_coverage"]))
        self.assertTrue(pd.isna(failed_minimum.iloc[0]["minimum_price_cents"]))


    def test_mixed_iso8601_timestamp_shapes_are_supported(self):
        observations = []
        for day in range(16):
            stamp = f"2026-02-{day + 1:02d}T12:00:00"
            if day % 3 == 0:
                stamp += "Z"
            elif day % 3 == 1:
                stamp += ".500000Z"
            else:
                stamp += "+00:00"
            for listing_id, status, price in (("available", "available", 10000),
                                               ("unavailable", "unavailable", None)):
                observations.append({"listing_id": listing_id, "observed_at_utc": stamp,
                                     "price_mad_cents": price, "availability_status": status,
                                     "promotion_flag": None})
        daily = build_daily_minimum(observations, {"product": ["available", "unavailable"]},
                                    "2026-02-01T00:00:00Z", "2026-02-16T23:59:59Z")
        labels = build_price_labels(daily)
        self.assertEqual(int(daily["complete_coverage"].sum()), 16)
        self.assertEqual(int(labels["label"].notna().sum()), 1)
    def test_positive_survives_gaps_but_day_sixteen_is_excluded(self):
        rows = [
            {"canonical_product_id": "p", "date_utc": "2026-01-01", "complete_coverage": True, "minimum_price_cents": 10000},
            {"canonical_product_id": "p", "date_utc": "2026-01-16", "complete_coverage": True, "minimum_price_cents": 9000},
        ]
        self.assertEqual(build_price_labels(rows).iloc[0]["label"], 1)
        rows[1]["date_utc"] = "2026-01-17"
        self.assertTrue(pd.isna(build_price_labels(rows).iloc[0]["label"]))

    def test_fractional_boolean_and_missing_available_prices_are_invalid(self):
        for price in (100.5, True, None, 0, -100):
            with self.subTest(price=price):
                daily = build_daily_minimum([{
                    "listing_id": "l", "observed_at_utc": "2026-01-01T12:00:00Z",
                    "price_mad_cents": price, "availability_status": "available", "promotion_flag": None,
                }], {"p": ["l"]}, "2026-01-01", "2026-01-01")
                self.assertFalse(daily.iloc[0]["complete_coverage"])
                self.assertTrue(pd.isna(daily.iloc[0]["minimum_price_cents"]))


if __name__ == "__main__":
    unittest.main()

