import unittest

import pandas as pd

from appliance_compare.thresholds import (
    calibration_table, compare_to_frozen, confusion_counts, country_breakdown,
    metrics_at, pr_roc_curves, replay_outcomes,
)


class ThresholdSandboxTests(unittest.TestCase):
    def test_outcome_uses_integer_ten_percent_boundary(self):
        cases = pd.DataFrame({"price_cents": [1000, 1000, 999],
                              "min_future_cents": [900, 901, 900]})
        self.assertEqual(list(replay_outcomes(cases)), [True, False, False])

    def test_confusion_and_metrics_at_cutoff(self):
        probs, outcomes = [0.9, 0.6, 0.4, 0.1], [True, False, True, False]
        self.assertEqual(confusion_counts(probs, outcomes, 0.5),
                         {"tn": 1, "fp": 1, "fn": 1, "tp": 1})
        metrics = metrics_at(probs, outcomes, 0.5)
        self.assertAlmostEqual(metrics["precision"], 0.5)
        self.assertAlmostEqual(metrics["recall"], 0.5)
        self.assertAlmostEqual(metrics["f1"], 0.5)
        self.assertEqual(metrics["alerts"], 2)

    def test_undefined_metrics_are_none_not_zero(self):
        metrics = metrics_at([0.1], [False], 0.5)
        self.assertIsNone(metrics["precision"])
        self.assertIsNone(metrics["f1"])
        self.assertAlmostEqual(metrics["specificity"], 1.0)

    def test_compare_to_frozen_reports_signed_deltas(self):
        probs, outcomes = [0.9, 0.6, 0.4, 0.1], [True, False, True, False]
        delta = compare_to_frozen(metrics_at(probs, outcomes, 0.3),
                                  metrics_at(probs, outcomes, 0.5))
        self.assertEqual((delta["tp"], delta["fp"], delta["fn"], delta["tn"]), (1, 0, -1, 0))
        self.assertEqual(delta["alerts"], 1)

    def test_pr_roc_perfect_and_single_class(self):
        pr, roc, ap, auc = pr_roc_curves([0.9, 0.8, 0.2, 0.1], [True, True, False, False])
        self.assertAlmostEqual(ap, 1.0)
        self.assertAlmostEqual(auc, 1.0)
        self.assertEqual(pr_roc_curves([0.9, 0.1], [True, True]), ([], [], None, None))

    def test_calibration_and_country_breakdown(self):
        cases = pd.DataFrame({
            "country": ["France", "France", "Germany"],
            "probability": [0.9, 0.1, 0.8],
            "price_cents": [1000, 1000, 1000],
            "min_future_cents": [800, 1000, 950],
        })
        outcomes = replay_outcomes(cases)
        table = calibration_table(cases["probability"], outcomes)
        self.assertEqual([row["Cas"] for row in table], [1, 1, 1])
        breakdown = {row["Pays"]: row for row in country_breakdown(cases, outcomes, 0.5)}
        self.assertEqual(breakdown["France"]["Baisses"], 1)
        self.assertEqual(breakdown["Allemagne"]["Alertes"], 1)
        self.assertIsNone(breakdown["Allemagne"]["Rappel"])


if __name__ == "__main__":
    unittest.main()
