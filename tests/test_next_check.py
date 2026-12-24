import unittest

import pandas as pd

from appliance_compare.next_check import NEXT_CHECK_RULE_VERSION, build_next_check_labels

EXPECTED_COLUMNS = [
    "listing_id",
    "baseline_date_utc",
    "next_check_date_utc",
    "baseline_price_cents",
    "next_price_cents",
    "gap_days",
    "label",
    "baseline_status",
    "next_check_status",
    "rule_version",
]


def _observation(listing_id, day, price, status="available", observed_at_utc=None, collected_at_utc=None, observation_id=None, promotion_flag=None):
    return {
        "listing_id": listing_id,
        "observed_at_utc": observed_at_utc or f"2026-01-{day:02d}T12:00:00Z",
        "price_mad_cents": price,
        "availability_status": status,
        "promotion_flag": promotion_flag,
        "collected_at_utc": collected_at_utc,
        "observation_id": observation_id,
    }


class NextCheckLabelTests(unittest.TestCase):
    def only_row(self, frame, listing_id, baseline_date):
        rows = frame[(frame["listing_id"] == listing_id) & (frame["baseline_date_utc"] == baseline_date)]
        self.assertEqual(len(rows), 1)
        return rows.iloc[0]

    def test_exact_ten_percent_drop_is_positive(self):
        result = build_next_check_labels([_observation("l1", 1, 10000), _observation("l1", 2, 9000)])
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertEqual(row["label"], 1)
        self.assertEqual(row["baseline_price_cents"], 10000)
        self.assertEqual(row["next_price_cents"], 9000)
        self.assertEqual(row["next_check_date_utc"], "2026-01-02")
        self.assertEqual(row["gap_days"], 1)
        self.assertEqual(row["baseline_status"], "available")
        self.assertEqual(row["next_check_status"], "available")
        second = self.only_row(result, "l1", "2026-01-02")
        self.assertTrue(pd.isna(second["label"]))
        self.assertTrue(pd.isna(second["next_check_date_utc"]))

    def test_mixed_fractional_second_timestamps_parse(self):
        cases = [
            ("2026-01-01T12:00:00Z", "2026-01-02T12:00:00.123456Z"),
            ("2026-01-01T12:00:00.123456Z", "2026-01-02T12:00:00Z"),
        ]
        for baseline, nxt in cases:
            with self.subTest(baseline=baseline, next=nxt):
                result = build_next_check_labels([
                    _observation("l1", 1, 10000, observed_at_utc=baseline),
                    _observation("l1", 2, 9000, observed_at_utc=nxt),
                ])
                row = self.only_row(result, "l1", "2026-01-01")
                self.assertEqual(row["label"], 1)
                self.assertEqual(row["baseline_date_utc"], "2026-01-01")
                self.assertEqual(row["next_check_date_utc"], "2026-01-02")
                self.assertEqual(row["gap_days"], 1)

    def test_just_below_ten_percent_is_negative(self):
        # 10000 -> 9001 is a 9.99% drop: available -> available, but not >=10%.
        result = build_next_check_labels([_observation("l1", 1, 10000), _observation("l1", 2, 9001)])
        self.assertEqual(self.only_row(result, "l1", "2026-01-01")["label"], 0)

    def test_first_unavailable_next_is_null_even_if_later_drops(self):
        result = build_next_check_labels([
            _observation("l1", 1, 10000),
            _observation("l1", 2, None, status="unavailable"),
            _observation("l1", 3, 8000),
        ])
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertTrue(pd.isna(row["label"]))
        self.assertEqual(row["next_check_date_utc"], "2026-01-02")
        self.assertEqual(row["next_check_status"], "unavailable")
        self.assertTrue(pd.isna(row["next_price_cents"]))

    def test_gap_beyond_max_is_null_and_boundary_is_comparable(self):
        observations = [_observation("l1", 1, 10000), _observation("l1", 5, 5000)]
        result = build_next_check_labels(observations)
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertTrue(pd.isna(row["label"]))
        self.assertEqual(row["gap_days"], 4)
        widened = build_next_check_labels(observations, max_gap_days=4)
        self.assertEqual(self.only_row(widened, "l1", "2026-01-01")["label"], 1)
        boundary = build_next_check_labels([_observation("l1", 1, 10000), _observation("l1", 4, 5000)])
        self.assertEqual(self.only_row(boundary, "l1", "2026-01-01")["label"], 1)

    def test_no_next_check_row_is_visible_null(self):
        result = build_next_check_labels([_observation("l1", 1, 10000)])
        self.assertEqual(len(result), 1)
        row = result.iloc[0]
        self.assertTrue(pd.isna(row["label"]))
        self.assertTrue(pd.isna(row["next_check_date_utc"]))
        self.assertTrue(pd.isna(row["next_price_cents"]))
        self.assertTrue(pd.isna(row["gap_days"]))
        self.assertTrue(pd.isna(row["next_check_status"]))

    def test_invalid_baseline_prices_are_null(self):
        for price in (0, None, 100.5, True, -100):
            with self.subTest(price=repr(price)):
                result = build_next_check_labels([_observation("l1", 1, price), _observation("l1", 2, 5000)])
                row = self.only_row(result, "l1", "2026-01-01")
                self.assertTrue(pd.isna(row["label"]))
                self.assertTrue(pd.isna(row["baseline_price_cents"]))

    def test_invalid_next_prices_are_null(self):
        for price in (0, None, 9000.5, True):
            with self.subTest(price=repr(price)):
                result = build_next_check_labels([_observation("l1", 1, 10000), _observation("l1", 2, price)])
                self.assertTrue(pd.isna(self.only_row(result, "l1", "2026-01-01")["label"]))

    def test_collection_failed_and_unknown_next_are_null(self):
        for status in ("collection_failed", "unknown", "unavailable"):
            with self.subTest(status=status):
                result = build_next_check_labels([_observation("l1", 1, 10000), _observation("l1", 2, None, status=status)])
                row = self.only_row(result, "l1", "2026-01-01")
                self.assertTrue(pd.isna(row["label"]))
                self.assertEqual(row["next_check_status"], status)

    def test_same_day_uses_latest_observation(self):
        result = build_next_check_labels([
            _observation("l1", 1, 10000, observed_at_utc="2026-01-01T10:00:00Z"),
            _observation("l1", 1, 9000, observed_at_utc="2026-01-01T12:00:00Z"),
            _observation("l1", 2, 8000),
        ])
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertEqual(row["baseline_price_cents"], 9000)
        self.assertEqual(row["label"], 1)

    def test_same_day_collected_at_breaks_observed_tie(self):
        result = build_next_check_labels([
            _observation("l1", 1, 10000, observed_at_utc="2026-01-01T12:00:00Z", collected_at_utc="2026-01-01T12:00:00Z"),
            _observation("l1", 1, 9500, observed_at_utc="2026-01-01T12:00:00Z", collected_at_utc="2026-01-01T13:00:00Z"),
            _observation("l1", 2, 9000),
        ])
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertEqual(row["baseline_price_cents"], 9500)
        self.assertEqual(row["label"], 0)

    def test_same_day_observation_id_breaks_remaining_tie(self):
        result = build_next_check_labels([
            _observation("l1", 1, 9000, observed_at_utc="2026-01-01T12:00:00Z", collected_at_utc="2026-01-01T12:00:00Z", observation_id="a"),
            _observation("l1", 1, 10000, observed_at_utc="2026-01-01T12:00:00Z", collected_at_utc="2026-01-01T12:00:00Z", observation_id="z"),
            _observation("l1", 2, 8000),
        ])
        row = self.only_row(result, "l1", "2026-01-01")
        self.assertEqual(row["baseline_price_cents"], 10000)
        self.assertEqual(row["label"], 1)

    def test_listings_are_independent(self):
        result = build_next_check_labels([
            _observation("b", 1, 10000),
            _observation("a", 1, 10000),
            _observation("a", 3, 9000),
            _observation("b", 2, 10000),
        ])
        self.assertEqual(self.only_row(result, "a", "2026-01-01")["label"], 1)
        self.assertEqual(self.only_row(result, "a", "2026-01-01")["gap_days"], 2)
        self.assertEqual(self.only_row(result, "b", "2026-01-01")["label"], 0)

    def test_output_columns_and_rule_version(self):
        result = build_next_check_labels([_observation("l1", 1, 10000, promotion_flag=1), _observation("l1", 2, 9000)])
        self.assertEqual(list(result.columns), EXPECTED_COLUMNS)
        self.assertEqual(NEXT_CHECK_RULE_VERSION, "listing_next_check_10pct_3d_v1")
        self.assertTrue((result["rule_version"] == NEXT_CHECK_RULE_VERSION).all())

    def test_empty_input_returns_typed_columns(self):
        result = build_next_check_labels(pd.DataFrame(columns=["listing_id", "observed_at_utc", "price_mad_cents", "availability_status", "promotion_flag"]))
        self.assertEqual(list(result.columns), EXPECTED_COLUMNS)
        self.assertEqual(len(result), 0)

    def test_custom_drop_fraction_exact_arithmetic(self):
        observations = [_observation("l1", 1, 10000), _observation("l1", 2, 9500)]
        self.assertEqual(self.only_row(build_next_check_labels(observations, drop_fraction=0.95), "l1", "2026-01-01")["label"], 1)
        self.assertEqual(self.only_row(build_next_check_labels(observations, drop_fraction=0.94), "l1", "2026-01-01")["label"], 0)

    def test_parameter_validation(self):
        observations = [_observation("l1", 1, 10000)]
        for value in (0, -1, 2.5, "3", None, True):
            with self.subTest(max_gap_days=repr(value)):
                with self.assertRaises(ValueError):
                    build_next_check_labels(observations, max_gap_days=value)
        for value in (0, -0.1, 1.1, "abc", None, True, float("inf"), float("nan")):
            with self.subTest(drop_fraction=repr(value)):
                with self.assertRaises(ValueError):
                    build_next_check_labels(observations, drop_fraction=value)

    def test_status_datetime_and_column_validation(self):
        with self.assertRaises(ValueError):
            build_next_check_labels([_observation("l1", 1, 10000, status="out_of_stock")])
        with self.assertRaises(ValueError):
            build_next_check_labels([_observation("l1", 1, 10000, status=None)])
        with self.assertRaises(ValueError):
            build_next_check_labels([_observation("l1", 1, 10000, observed_at_utc="not-a-date")])
        missing = _observation("l1", 1, 10000)
        del missing["promotion_flag"]
        with self.assertRaises(ValueError):
            build_next_check_labels([missing])


if __name__ == "__main__":
    unittest.main()
