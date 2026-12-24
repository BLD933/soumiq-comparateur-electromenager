import unittest
from pathlib import Path

from appliance_compare.app_data import load_matching_advisor, matching_model_score


class MatchingAdvisorTests(unittest.TestCase):
    def test_evaluated_matcher_is_available_as_a_non_authoritative_signal(self):
        root = Path(__file__).resolve().parents[1]
        advisor = load_matching_advisor(str(root))
        self.assertIsNotNone(advisor)
        left = {
            "listing_id": "left",
            "raw_title": "Bosch SMS46NI20V lave-vaisselle",
            "raw_model": "SMS46NI20V",
            "prepared_reference": "SMS46NI20V",
            "normalized_brand": "bosch",
            "prepared_category": "dishwasher",
            "prepared_capacity": "13",
            "capacity_unit": "places",
            "finish_tokens": "white",
            "review_flags": "",
        }
        right = dict(left, listing_id="right", raw_title="Bosch SMS46NI20V dishwasher")
        signal = matching_model_score(advisor, left, right)
        self.assertIsNotNone(signal)
        self.assertIn(signal["kind"], {"probability", "similarity"})
        self.assertGreaterEqual(signal["value"], 0)
        self.assertLessEqual(signal["value"], 1)
        self.assertTrue(signal["rule_version"].endswith("not_confirmation_v1"))

    def test_missing_artifact_fails_closed(self):
        self.assertIsNone(load_matching_advisor("/tmp/no-soumiq-matcher"))


if __name__ == "__main__":
    unittest.main()
