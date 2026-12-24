"""Tests for appliance_compare.shopping_search pure helpers."""

import copy
import unittest

from appliance_compare.shopping_search import parse_search, suggest_search


def offer(identity, category, brand, reference, capacity="", unit="", energy=""):
    return dict(
        listing_id=identity, retailer_id="shop", raw_title=f"{brand} {reference}",
        raw_model=reference, normalized_brand=brand, prepared_category=category,
        prepared_reference=reference, prepared_capacity=capacity, capacity_unit=unit,
        raw_energy_class=energy, price_mad_cents="100000", usable_available_offer="1",
        availability_status="available", observed_at_utc="2026-12-04T12:00:00Z",
    )


OFFERS = [
    offer("w-bosch", "washing_machine", "Bosch", "BOSCH9", "9", "kg", "A+++"),
    offer("w-samsung", "washing_machine", "Samsung", "SAM8", "8", "kg", "A++"),
    offer("f-samsung", "refrigerator", "Samsung", "SAM400", "400", "l", "A+"),
    offer("d-bosch", "dishwasher", "Bosch", "DW14", "14", "places", "A++"),
    offer("o-bosch", "oven", "Bosch", "OVEN1", "", "", "A"),
    offer("c-beko", "cooker", "Beko", "COOK60", "60", "l", ""),
]


class ParseSearchTests(unittest.TestCase):
    def test_machine_a_laver_capacity_and_budget(self):
        result = parse_search("machine à laver 9kg moins de 4000 dh", OFFERS)
        self.assertEqual(result["category"], "washing_machine")
        self.assertEqual(result["capacity"], "9 kg")
        self.assertEqual(result["bounds"], (None, 4000.0))
        self.assertNotIn("query", result)

    def test_refrigerator_brand_and_volume(self):
        result = parse_search("réfrigérateur Samsung 400L", OFFERS)
        self.assertEqual(result["category"], "refrigerator")
        self.assertEqual(result["brand"], "Samsung")
        self.assertEqual(result["capacity"], "400 l")

    def test_dishwasher_brand_and_couverts(self):
        result = parse_search("lave vaisselle Bosch 14 couverts", OFFERS)
        self.assertEqual(result["category"], "dishwasher")
        self.assertEqual(result["brand"], "Bosch")
        self.assertEqual(result["capacity"], "14 couverts")

    def test_darija_latin_query(self):
        result = parse_search("bghit tlaja samsung rkhisa bqal men 4000 dh", OFFERS)
        self.assertEqual(result["category"], "refrigerator")
        self.assertEqual(result["brand"], "Samsung")
        self.assertEqual(result["bounds"], (None, 4000.0))
        self.assertNotIn("query", result)

    def test_moroccan_arabic_query(self):
        result = parse_search("بغيت تلاجة سامسونج رخيصة بأقل من 4000 درهم", OFFERS)
        self.assertEqual(result["category"], "refrigerator")
        self.assertEqual(result["brand"], "Samsung")
        self.assertEqual(result["bounds"], (None, 4000.0))
        self.assertNotIn("query", result)

    def test_darija_washing_machine_kilo(self):
        result = parse_search("كنقلب على غسالة 9 كيلو", OFFERS)
        self.assertEqual(result["category"], "washing_machine")
        self.assertEqual(result["capacity"], "9 kg")

    def test_price_range_and_sorts(self):
        ranged = parse_search("cuisinière entre 2000 et 4000 dh", OFFERS)
        self.assertEqual(ranged["bounds"], (2000.0, 4000.0))
        self.assertEqual(ranged["category"], "cooker")
        self.assertEqual(parse_search("frigo pas cher", OFFERS),
                         {"category": "refrigerator", "sort": "Prix croissant"})
        descending = parse_search("four prix décroissant", OFFERS)
        self.assertEqual(descending["sort"], "Prix décroissant")
        retailers = parse_search("four plus d'enseignes", OFFERS)
        self.assertEqual(retailers["sort"], "Plus d’enseignes")

    def test_bare_thousands_price_and_symbol_bound(self):
        bare = parse_search("réfrigérateur 4 000 DH", OFFERS)
        self.assertEqual(bare["bounds"], (None, 4000.0))
        symbol = parse_search("frigo " + chr(60) + "4000 dh", OFFERS)
        self.assertEqual(symbol["bounds"], (None, 4000.0))

    def test_energy_class_present_in_offers(self):
        result = parse_search("lave-linge classe A+++", OFFERS)
        self.assertEqual(result["energy"], "A+++")
        self.assertEqual(result["category"], "washing_machine")

    def test_unknown_energy_stays_in_residual_query(self):
        result = parse_search("lave-linge classe C", OFFERS)
        self.assertNotIn("energy", result)
        self.assertIn("classe", result["query"])

    def test_unknown_terms_are_never_dropped(self):
        result = parse_search("frigo camping 123ZZZ inconnu", OFFERS)
        self.assertEqual(result["category"], "refrigerator")
        self.assertEqual(result["query"], "camping 123zzz inconnu")

    def test_absent_capacity_stays_as_searchable_residual(self):
        result = parse_search("machine à laver 12kg", OFFERS)
        self.assertEqual(result["category"], "washing_machine")
        self.assertNotIn("capacity", result)
        self.assertEqual(result["query"], "12 kg")

    def test_no_fuzzy_auto_alias_in_parse(self):
        result = parse_search("lave linge samsng", OFFERS)
        self.assertEqual(result["category"], "washing_machine")
        self.assertNotIn("brand", result)
        self.assertEqual(result["query"], "samsng")

    def test_invalid_zero_price_is_not_consumed(self):
        result = parse_search("frigo moins de 0 dh", OFFERS)
        self.assertNotIn("bounds", result)
        self.assertIn("0", result["query"])

    def test_reversed_range_bounds_are_preserved_for_ui_warning(self):
        result = parse_search("four entre 4000 et 2000 dh", OFFERS)
        self.assertEqual(result["bounds"], (4000.0, 2000.0))

    def test_empty_query_and_empty_offers(self):
        self.assertEqual(parse_search("   ", OFFERS), {})
        self.assertEqual(parse_search("frigo", []), {"query": "frigo"})

    def test_parse_is_pure_and_repeatable(self):
        offers = copy.deepcopy(OFFERS)
        first = parse_search("frigo Samsung 400L", offers)
        second = parse_search("frigo Samsung 400L", offers)
        self.assertEqual(first, second)
        self.assertEqual(offers, OFFERS)


class SuggestSearchTests(unittest.TestCase):
    def test_typo_brand_suggestion(self):
        self.assertEqual(suggest_search("lave linge samsng", OFFERS),
                         ["lave linge Samsung"])

    def test_brand_prefix_suggestion(self):
        self.assertEqual(suggest_search("frigo sams", OFFERS),
                         ["refrigerateur Samsung"])

    def test_unique_reference_typo_suggestion(self):
        suggestions = suggest_search("réfrigérateur SAM401", OFFERS)
        self.assertEqual(suggestions, ["refrigerateur SAM400"])

    def test_tied_reference_suggestions_are_suppressed(self):
        tied = [
            offer("a", "washing_machine", "Example", "MODEL1", "9", "kg"),
            offer("b", "washing_machine", "Example", "MODEL2", "9", "kg"),
        ]
        self.assertEqual(suggest_search("MODEL3", tied), [])

    def test_relaxed_single_facet_suggestions_for_empty_combination(self):
        self.assertEqual(suggest_search("Samsung four", OFFERS), ["Samsung", "four"])

    def test_no_suggestion_for_unrelated_unknown_token(self):
        self.assertEqual(suggest_search("zxqwunknown", OFFERS), [])

    def test_empty_inputs_have_no_suggestions(self):
        self.assertEqual(suggest_search("", OFFERS), [])
        self.assertEqual(suggest_search("frigo", []), [])


if __name__ == "__main__":
    unittest.main()
