"""Shortlist pruning and differences-only specs; fixtures are synthetic listings."""

import unittest

from appliance_compare.shortlist import _CUSTOM, _ENERGY, _PRICE, _SIZE, _VALUE, _prune, _rank, _spec_rows


def listing(listing_id, retailer, price_cents, capacity="9", energy="A",
            observed="2026-12-04T12:00:00Z"):
    return dict(
        listing_id=listing_id, retailer_id=retailer, raw_title="Lave-linge modèle",
        normalized_brand="example", prepared_category="washing_machine",
        prepared_reference="MODEL900X", prepared_capacity=capacity,
        capacity_unit="kg", raw_energy_class=energy,
        availability_status="available", price_mad_cents=str(price_cents),
        usable_available_offer="1",
        observed_at_utc=observed,
    )


class PruneTests(unittest.TestCase):
    def test_drops_stale_and_duplicate_ids_and_caps_at_three(self):
        self.assertEqual(
            _prune(["a", "missing", "a", "b", "c", "d"], {"a", "b", "c", "d"}, 3),
            ["a", "b", "c"],
        )

    def test_favorites_are_not_capped(self):
        self.assertEqual(
            _prune(["a", "b", "c", "d"], {"a", "b", "c", "d"}),
            ["a", "b", "c", "d"],
        )


class SpecRowTests(unittest.TestCase):
    def rows(self):
        return [
            listing("a", "one", 123450),
            listing("b", "two", 99900, observed="2026-12-05T12:00:00Z"),
        ]

    def test_differences_only_hides_shared_characteristics(self):
        labels = [label for label, _ in _spec_rows(self.rows(), True)]
        self.assertEqual(labels, ["Enseigne", "Prix observé", "Disponibilité"])

    def test_all_specs_shown_by_default(self):
        labels = [label for label, _ in _spec_rows(self.rows())]
        self.assertEqual(
            labels,
            ["Catégorie", "Capacité", "Classe d’énergie", "Enseigne",
             "Prix observé", "Disponibilité"],
        )


class RecommendationTests(unittest.TestCase):
    def test_tradeoffs_and_inclusive_limits(self):
        cheap = listing("a", "one", 300000, "6", "A+")
        value = listing("b", "two", 360000, "9", "A+++")
        large = listing("c", "three", 500000, "10", "A++")
        rows = [cheap, value, large]
        self.assertEqual(_rank(rows, _PRICE), [cheap])
        self.assertEqual(_rank(rows, _VALUE), [value])
        self.assertEqual(_rank(rows, _SIZE), [large])
        self.assertEqual(_rank(rows, _ENERGY), [value])
        self.assertEqual(_rank(rows, _CUSTOM, 360000, 9), [value])
        self.assertFalse(_rank(rows, _CUSTOM, 359999, 9))

    def test_ties_and_incomplete_evidence(self):
        a, b = listing("a", "one", 10000), listing("b", "two", 10000)
        self.assertEqual(_rank([a, b], _PRICE), [a, b])
        self.assertFalse(_rank([a, b], _ENERGY))
        self.assertFalse(_rank([a, dict(b, prepared_capacity="")], _VALUE))
        self.assertFalse(_rank([a, dict(b, capacity_unit="l")], _SIZE))
        self.assertFalse(_rank([a, dict(b, prepared_category="oven")], _PRICE))
        self.assertFalse(_rank([a, dict(b, availability_status="unavailable")], _PRICE))


if __name__ == "__main__":
    unittest.main()
