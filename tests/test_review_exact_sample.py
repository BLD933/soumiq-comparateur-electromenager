"""Proposal-boundary checks: never promote missing/conflicting evidence to gold."""
import copy
import json
import unittest

from scripts.review_exact_sample import extract_specs, primary_products, propose_pair


class ExactEvidenceProposalTests(unittest.TestCase):
    def setUp(self):
        self.pair = {
            "pair_id": "pair_fixture", "prepared_category_a": "dishwasher",
            "risk_flags": "", "label": "", "reviewer": "", "canonical_group_id": "",
            "review_status": "", "reviewed_at_utc": "", "confirmation_basis": "",
        }
        self.evidence = {
            "identity": {"brands": ["bosch"], "full_references": ["sms46ni20v"], "categories": ["dishwasher"]},
            "specs": {"capacity": ["14 places"], "finish": ["inox"], "condition": ["NewCondition"]},
            "errors": [], "raw_path": "retained.html", "sha256": "retained-digest",
        }

    def propose(self, right=None):
        return propose_pair(self.pair, self.evidence, right or copy.deepcopy(self.evidence), True)

    def test_complete_equal_core_specs_are_only_an_assistant_proposal(self):
        result = self.propose()
        self.assertEqual(result["proposal"], "proposed_positive")
        self.assertEqual(result["review_basis"], "assistant_evidence_review")
        self.assertEqual(result["proposed_group_id"], "")
        for key in ("label", "reviewer", "canonical_group_id", "review_status", "reviewed_at_utc", "confirmation_basis"):
            self.assertEqual(result[key], "")

    def test_both_missing_core_values_are_uncertain_not_equal(self):
        self.evidence["specs"].pop("capacity")
        result = self.propose()
        self.assertEqual(result["proposal"], "uncertain")
        self.assertIn("capacity", json.loads(result["unknown_core_specs"]))

    def test_missing_one_core_value_is_uncertain(self):
        right = copy.deepcopy(self.evidence)
        right["specs"].pop("finish")
        self.assertEqual(self.propose(right)["proposal"], "uncertain")

    def test_unknown_condition_is_not_implicitly_new(self):
        self.evidence["specs"].pop("condition")
        self.assertEqual(self.propose()["proposal"], "uncertain")

    def test_full_suffix_conflict_is_not_silently_truncated(self):
        right = copy.deepcopy(self.evidence)
        right["identity"]["full_references"] = ["sms46ni20vma"]
        result = self.propose(right)
        self.assertEqual(result["proposal"], "proposed_variant_mismatch")
        self.assertIn("sms46ni20vma", result["evidence_conflicts"])
        self.assertEqual(result["label"], "")

    def test_brand_disagreement_proposes_negative_without_gold_label(self):
        right = copy.deepcopy(self.evidence)
        right["identity"]["brands"] = ["candy"]
        result = self.propose(right)
        self.assertEqual(result["proposal"], "proposed_negative")
        self.assertEqual(result["label"], "")

    def test_observed_capacity_disagreement_remains_explicit(self):
        right = copy.deepcopy(self.evidence)
        right["specs"]["capacity"] = ["13 places"]
        self.assertEqual(self.propose(right)["proposal"], "proposed_variant_mismatch")

    def test_internally_ambiguous_capacity_blocks_positive(self):
        self.evidence["specs"]["capacity"] = ["13 places", "14 places"]
        self.assertEqual(self.propose()["proposal"], "uncertain")

    def test_original_audit_conflict_cannot_be_silently_overruled(self):
        self.pair["risk_flags"] = "finish_conflict"
        self.assertEqual(self.propose()["proposal"], "uncertain")

    def test_structured_reference_conflicting_with_original_key_blocks_positive(self):
        self.evidence["errors"] = ["primary_full_reference_vs_exact_key_conflict"]
        self.assertEqual(self.propose()["proposal"], "uncertain")

    def test_missing_primary_record_is_uncertain(self):
        result = self.propose({"identity": {}, "specs": {}, "errors": ["no_primary_parser_accepted_listing"]})
        self.assertEqual(result["proposal"], "uncertain")

    def test_washing_machine_requires_spin_speed(self):
        self.pair["prepared_category_a"] = "washing_machine"
        self.evidence["identity"]["categories"] = ["washing_machine"]
        self.evidence["specs"]["capacity"] = ["8 kg"]
        self.assertEqual(self.propose()["proposal"], "uncertain")
        self.evidence["specs"]["spin_speed"] = ["1200 rpm"]
        self.assertEqual(self.propose()["proposal"], "proposed_positive")

    def test_refurbished_or_bundle_condition_blocks_positive(self):
        self.evidence["specs"]["condition"] = ["RefurbishedCondition"]
        self.assertEqual(self.propose()["proposal"], "uncertain")

    def test_absent_noncore_values_are_not_recorded_as_equal(self):
        result = self.propose()
        self.assertEqual(result["proposal"], "proposed_positive")
        self.assertNotIn("dimensions", json.loads(result["primary_specs_a"]))


class PrimaryExtractionTests(unittest.TestCase):
    def product(self, **values):
        return {"locator": "script[0].primary_nodes[0]", "node": values}

    def test_recommendation_product_is_not_primary_evidence(self):
        html = b'''<h1>Bosch Dishwasher</h1><script type="application/ld+json">
        {"@graph": [{"@type":"Product","name":"Bosch Dishwasher","url":"https://shop.test/item","sku":"SMS46NI20V"},
        {"@type":"Product","name":"Other Dishwasher","url":"https://shop.test/other","sku":"SMS46NI20VMA"}]}
        </script>'''
        products = primary_products(html, "https://shop.test/item")
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["node"]["sku"], "SMS46NI20V")

    def test_url_less_product_requires_heading_match(self):
        html = b'''<h1>Primary item</h1><script type="application/ld+json">[
        {"@type":"Product","name":"Primary item"}, {"@type":"Product","name":"Recommendation"}]
        </script>'''
        self.assertEqual(len(primary_products(html, "https://shop.test/item")), 1)

    def test_multiple_fridge_volumes_remain_ambiguous(self):
        specs, claims = extract_specs([self.product(name="Frigo inox", description="Volume total 300 L, volume net 280 L")], "refrigerator")
        self.assertEqual(specs["capacity"], ["280 l", "300 l"])
        self.assertEqual(len(claims["capacity"]), 2)
        self.assertIn("description", claims["capacity"][0]["locator"])

    def test_stainless_steel_interior_is_not_exterior_finish(self):
        specs, _ = extract_specs([self.product(name="Lave-vaisselle 14 couverts", description="Cuve inox")], "dishwasher")
        self.assertEqual(specs["capacity"], ["14 places"])
        self.assertEqual(specs["finish"], [])

    def test_reference_digits_are_never_capacity_claims(self):
        specs, _ = extract_specs([self.product(name="Four FIDCP N615 L noir")], "oven")
        self.assertEqual(specs["capacity"], [])
        specs, _ = extract_specs([self.product(name="Lave-vaisselle WQP14-W7633C 14 couverts")], "dishwasher")
        self.assertEqual(specs["capacity"], ["14 places"])

    def test_machine_weight_is_not_wash_capacity(self):
        specs, _ = extract_specs([self.product(name="Lave-linge 8 kg", description="Poids net: 69.8 kg")], "washing_machine")
        self.assertEqual(specs["capacity"], ["8 kg"])

    def test_thousand_separator_in_spin_speed_is_preserved(self):
        specs, _ = extract_specs([self.product(name="Lave-linge", description="Essorage 1 400 tr/min")], "washing_machine")
        self.assertEqual(specs["spin_speed"], ["1400 rpm"])

    def test_edition_requires_an_explicit_alphanumeric_number(self):
        specs, _ = extract_specs([self.product(description="Cette serie qui lave; Serie 6; generation B100")], "washing_machine")
        self.assertEqual(specs["edition"], ["6", "b100"])

    def test_speed_dimensions_units_and_condition_retain_evidence(self):
        specs, claims = extract_specs([self.product(name="Lave-linge 8 kg blanc", description="1200 tr/min, 60*55*85 cm, classe energetique A+++", offers={"itemCondition": "https://schema.org/NewCondition"})], "washing_machine")
        self.assertEqual(specs["capacity"], ["8 kg"])
        self.assertEqual(specs["spin_speed"], ["1200 rpm"])
        self.assertEqual(specs["dimensions"], ["600x550x850 mm (source axis order)"])
        self.assertEqual(specs["energy_class"], ["A+++"])
        self.assertEqual(specs["condition"], ["NewCondition"])
        self.assertIn("offers[0].itemCondition", claims["condition"][0]["locator"])


if __name__ == "__main__":
    unittest.main()
