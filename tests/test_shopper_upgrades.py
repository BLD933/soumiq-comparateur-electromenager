"""Shopper upgrade regressions: URLs, unit price, and forecast threshold summaries."""

from pathlib import Path
import unittest

import pandas as pd

from appliance_compare.app_data import catalog_cards
from appliance_compare.laboratory import threshold_summary
from appliance_compare.presentation import unit_price_text
from tests.test_app import listing


class UnitPriceTests(unittest.TestCase):
    def test_sort_places_missing_capacity_last(self):
        rows = [
            listing("a", "one", price_mad_cents="300000", capacity="300"),
            listing("b", "two", price_mad_cents="200000", capacity="500"),
            listing("c", "three", price_mad_cents="100000", capacity=""),
        ]
        for row in rows:
            row.update(prepared_category="refrigerator", capacity_unit="l")
        catalog = {"offers": rows, "confirmed_memberships": {}}
        cards = catalog_cards(catalog, {"category": "refrigerator", "sort": "Prix par unité"})
        self.assertEqual([card["selected"]["listing_id"] for card in cards], ["b", "a", "c"])
        self.assertEqual(unit_price_text(rows[0]), "10 MAD/L")
        self.assertEqual(unit_price_text(rows[2]), "")


class ThresholdSummaryTests(unittest.TestCase):
    def test_base_rate_and_precision_recall_at_selected_cutoff(self):
        cases = pd.DataFrame({
            "price_cents": [100, 100, 100, 100],
            "min_future_cents": [90, 95, 90, 95],
            "probability": [0.9, 0.8, 0.1, 0.0],
        })
        summary = threshold_summary(cases, 0.5)
        self.assertEqual((summary["n"], summary["positives"], summary["alerts"]), (4, 2, 2))
        self.assertEqual((summary["base_rate"], summary["precision"], summary["recall"]), (0.5, 0.5, 0.5))


class SharedStateTests(unittest.TestCase):

    def test_shared_comparator_url_opens_comparator(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
        app.query_params["cmp"] = "seed_015ea8042b6e92c1c630"
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio(key="nav").value, "Comparateur")
    def test_shared_catalogue_url_restores_filters_and_shortlist(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
        app.query_params["cat"] = "refrigerator"
        app.query_params["sort"] = "Prix par unité"
        app.query_params["fav"] = "seed_015ea8042b6e92c1c630"
        app.query_params["cmp"] = "seed_015ea8042b6e92c1c630"
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio(key="nav").value, "Comparateur")
        self.assertEqual(app.session_state["filters"]["sort"], "Prix par unité")
        self.assertIn("seed_015ea8042b6e92c1c630", app.session_state["shortlist_favorite_ids"])
        self.assertIn("seed_015ea8042b6e92c1c630", app.session_state["shortlist_compare_ids"])


if __name__ == "__main__":
    unittest.main()
