import math
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.competitor_features import (
    FEATURE_COLUMNS,
    build_competitor_features,
    load_intake_groups,
)

GROUPS = {"g1": ["A", "B", "C"], "solo": ["S"]}


def obs(listing_id, day, price, parser="parser_v2", status="available"):
    return {
        "listing_id": listing_id,
        "observed_at_utc": f"2026-01-{day:02d}T12:00:00Z",
        "price_mad_cents": price,
        "availability_status": status,
        "parser_version": parser,
        "observation_id": f"{listing_id}-{day}-{price}",
    }


def base_observations():
    return pd.DataFrame([
        obs("A", 1, 10000), obs("A", 5, 9000),
        obs("B", 1, 12000), obs("B", 4, 8000),
        obs("C", 2, 15000), obs("C", 5, 15000),
        obs("S", 1, 5000), obs("S", 5, 4000),
    ])


def row_for(frame, listing_id, day):
    rows = frame[(frame["listing_id"] == listing_id) & (frame["baseline_date_utc"] == day)]
    assert len(rows) == 1, rows
    return rows.iloc[0]


class CompetitorFeatureTests(unittest.TestCase):
    def test_known_values_three_listing_group(self):
        out = build_competitor_features(base_observations(), GROUPS, [("A", "2026-01-05")])
        r = row_for(out, "A", "2026-01-05")
        self.assertEqual(r["canonical_group_id"], "g1")
        self.assertAlmostEqual(r["competitor_min_price_cents"], 8000.0)
        self.assertAlmostEqual(r["competitor_mean_price_cents"], 11500.0)
        self.assertAlmostEqual(r["price_above_market_pct"], 12.5)
        self.assertAlmostEqual(r["price_rank_among_competitors"], 2.0)
        self.assertAlmostEqual(r["competitor_count"], 2.0)
        self.assertAlmostEqual(r["competitor_recent_drop"], 1.0)  # B: 12000 -> 8000 on Jan 4
        self.assertAlmostEqual(r["market_price_dispersion_pct"], 7000 / (32000 / 3) * 100)

    def test_cheapest_self_negative_above_and_rank_one(self):
        out = build_competitor_features(base_observations(), GROUPS, [("B", "2026-01-05"), ("A", "2026-01-02")])
        rb = row_for(out, "B", "2026-01-05")
        self.assertAlmostEqual(rb["competitor_min_price_cents"], 9000.0)
        self.assertAlmostEqual(rb["competitor_mean_price_cents"], 12000.0)
        self.assertAlmostEqual(rb["price_above_market_pct"], 100 * (8000 - 9000) / 9000)
        self.assertAlmostEqual(rb["price_rank_among_competitors"], 1.0)
        self.assertAlmostEqual(rb["competitor_recent_drop"], 1.0)  # A: exactly -10% on Jan 5
        ra = row_for(out, "A", "2026-01-02")
        # As of Jan 2: A=10000, B=12000 (Jan 1), C=15000 (Jan 2); no drop yet.
        self.assertAlmostEqual(ra["competitor_min_price_cents"], 12000.0)
        self.assertAlmostEqual(ra["competitor_mean_price_cents"], 13500.0)
        self.assertAlmostEqual(ra["price_rank_among_competitors"], 1.0)
        self.assertAlmostEqual(ra["competitor_recent_drop"], 0.0)
        self.assertAlmostEqual(ra["market_price_dispersion_pct"], 5000 / (37000 / 3) * 100)

    def test_leakage_future_observations_excluded(self):
        base = build_competitor_features(base_observations(), GROUPS, [("A", "2026-01-05"), ("A", "2026-01-02")])
        leaked = pd.concat([base_observations(), pd.DataFrame([
            obs("B", 6, 100), obs("C", 6, 200), obs("A", 6, 50),
        ])], ignore_index=True)
        out = build_competitor_features(leaked, GROUPS, [("A", "2026-01-05"), ("A", "2026-01-02")])
        pd.testing.assert_frame_equal(base.reset_index(drop=True), out.reset_index(drop=True))

    def test_single_member_group_all_nan(self):
        out = build_competitor_features(base_observations(), GROUPS, [("S", "2026-01-05")])
        r = row_for(out, "S", "2026-01-05")
        for col in FEATURE_COLUMNS:
            self.assertTrue(math.isnan(r[col]), col)

    def test_competitor_not_yet_priced_and_quarantine(self):
        frame = pd.concat([base_observations(), pd.DataFrame([
            obs("C", 1, 1, parser="electrokoban_v1"),
            obs("B", 5, 7000, parser="electrokoban_v1"),
        ])], ignore_index=True)
        out = build_competitor_features(frame, GROUPS, [("A", "2026-01-01")])
        r = row_for(out, "A", "2026-01-01")
        self.assertAlmostEqual(r["competitor_count"], 1.0)
        self.assertAlmostEqual(r["competitor_min_price_cents"], 12000.0)
        self.assertAlmostEqual(r["competitor_recent_drop"], 0.0)

    def test_recent_drop_older_than_7d_not_counted(self):
        out = build_competitor_features(base_observations(), GROUPS, [("A", "2026-01-12")])
        r = row_for(out, "A", "2026-01-12")
        self.assertAlmostEqual(r["competitor_recent_drop"], 0.0)
        self.assertAlmostEqual(r["competitor_min_price_cents"], 8000.0)

    def test_default_baselines_and_load_intake_groups(self):
        out = build_competitor_features(base_observations(), GROUPS)
        self.assertIn(("A", "2026-01-05"), set(zip(out["listing_id"], out["baseline_date_utc"])))
        self.assertTrue(set(FEATURE_COLUMNS).issubset(out.columns))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "intake.csv"
            path.write_text(
                "listing_id_a,listing_id_b,canonical_group_id\nA,B,g1\nB,C,g1\nS,S2,solo\n",
                encoding="utf-8",
            )
            groups = load_intake_groups(path)
        self.assertEqual(groups, {"g1": ["A", "B", "C"], "solo": ["S", "S2"]})


if __name__ == "__main__":
    unittest.main()
