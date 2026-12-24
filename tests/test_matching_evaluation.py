"""Synthetic fixtures exercise runnable evaluation, never supply deliverable gold."""

from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from appliance_compare.matching_evaluation import (
    FEATURE_NAMES, MODEL_NAMES, PairFeatures, build_partitions,
    classification_metrics, evaluate_matching, family_groups,
    learn_cosine_threshold, load_confirmed_pairs,
)
from appliance_compare.schema import initialize_database
from scripts.audit_matching import CONFIRMATION_FIELDS
from scripts.evaluate_matching import main


def listing(key, reference, retailer="a", **changes):
    row = dict(listing_id=key, retailer_id=retailer, source_type="retailer",
               scope_status="in_scope", normalized_brand="fixturebrand", prepared_category="washer",
               raw_model=reference, prepared_reference=reference.casefold(),
               raw_title=f"Fixturebrand lave linge {reference} 8 kg 1200 rpm",
               reference_source="raw_model", product_url=f"https://{retailer}.test/{key}",
               prepared_capacity="8", capacity_unit="kg", review_flags="", finish_tokens="white",
               raw_energy_class="A")
    row.update(changes)
    return row


def fixture_population(number=20):
    listings, pairs = {}, []
    for index in range(number):
        a, b, c = (f"{index}_{suffix}" for suffix in "abc")
        listings[a] = listing(a, f"WX{index}AA", "a")
        listings[b] = listing(b, f"WX{index}AA", "b")
        listings[c] = listing(c, f"WX{index}BB", "b", prepared_capacity="9",
                              raw_title=f"Fixturebrand lave linge WX{index}BB 9 kg 1400 rpm")
        pairs.extend(({"listing_id_a": a, "listing_id_b": b, "label": 1},
                      {"listing_id_a": a, "listing_id_b": c, "label": 0}))
    return listings, pairs


class MatchingEvaluationTests(unittest.TestCase):
    def test_no_human_labels_produces_only_null_metrics(self):
        listings, _ = fixture_population(2)
        report = evaluate_matching(listings, [])
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("no_independent_human_gold" in reason for reason in report["blocked_reasons"]))
        self.assertEqual(set(report["models"]), set(MODEL_NAMES))
        for model in report["models"].values():
            self.assertTrue(all(value is None for value in model["test"]["metrics"].values()))
            self.assertEqual(model["cv"], [])
        json.dumps(report, allow_nan=False)

    def test_grouping_unions_full_identities_families_and_unlabelled_bridges(self):
        listings = {
            "a": listing("a", "WW90TA046AX"),
            "b": listing("b", "ww-90-ta046ax", "b"),
            "c": listing("c", "WW90TA046AE", "b"),
            "d": listing("d", "OTHER12", raw_title="Shared observed title"),
            "e": listing("e", "WW90XX", raw_title="Shared observed title"),
            "f": listing("f", "WW90TA046AX", normalized_brand="differentbrand"),
        }
        groups = family_groups(listings)
        self.assertEqual(len({groups[key] for key in "abcde"}), 1)
        self.assertNotEqual(groups["a"], groups["f"])

    def test_endpoints_and_family_variants_never_cross_split_boundaries(self):
        listings, pairs = fixture_population()
        # A legitimate cross-family negative is discarded, never forced into a side.
        pairs.append({"listing_id_a": "0_a", "listing_id_b": "1_b", "label": 0})
        result = build_partitions(listings, pairs)
        groups = result["listing_families"]
        held = result["held_out"]
        self.assertFalse(set(held["development_groups"]) & set(held["test_groups"]))
        for partition, side_a, side_b in [(held, "development", "test"),
                                        *[(fold, "train", "validation") for fold in result["cv_folds"]]]:
            self.assertFalse(set(partition[f"{side_a}_groups"]) & set(partition[f"{side_b}_groups"]))
            for side in (side_a, side_b):
                allowed = set(partition[f"{side}_groups"])
                for index in partition[f"{side}_pair_indices"]:
                    pair = pairs[index]
                    self.assertIn(groups[pair["listing_id_a"]], allowed)
                    self.assertIn(groups[pair["listing_id_b"]], allowed)
        all_dropped = held["dropped_cross_partition_pair_indices"] + [
            index for fold in result["cv_folds"] for index in fold["dropped_cross_partition_pair_indices"]]
        self.assertIn(len(pairs) - 1, all_dropped)
        reordered = build_partitions(dict(reversed(list(listings.items()))), pairs)
        self.assertEqual(result, reordered)

    def test_tfidf_vocabulary_and_spec_features_fit_training_endpoints_only(self):
        listings, pairs = fixture_population(2)
        feature_builder = PairFeatures().fit(listings, pairs[:2])
        vocabulary = dict(feature_builder.vectorizer.vocabulary_)
        listings["1_a"]["raw_title"] = "zzzzvalidationonlytoken"
        matrix = feature_builder.transform(listings, pairs)
        self.assertEqual(vocabulary, feature_builder.vectorizer.vocabulary_)
        self.assertFalse(any("zzz" in token for token in vocabulary))
        self.assertEqual(matrix.shape, (4, len(FEATURE_NAMES)))
        self.assertEqual(matrix[0, FEATURE_NAMES.index("reference_equal")], 1)
        self.assertEqual(matrix[1, FEATURE_NAMES.index("reference_equal")], 0)
        self.assertAlmostEqual(matrix[1, FEATURE_NAMES.index("relative_capacity_difference")], 1 / 9)
        self.assertEqual(matrix[1, FEATURE_NAMES.index("capacity_conflict")], 1)
        before = feature_builder.transform(listings, pairs)
        for row in listings.values():
            row.update(latest_price_mad_cents=1, retailer_id="changed", canonical_product_id="leak", label="leak")
        np.testing.assert_allclose(before, feature_builder.transform(listings, pairs), equal_nan=True)
        self.assertFalse(any("price" in name or "retailer" in name for name in FEATURE_NAMES))

    def test_missing_specs_stay_unknown_and_pair_order_is_symmetric(self):
        listings, pairs = fixture_population(1)
        listings["0_b"].update(prepared_capacity="", raw_energy_class="", finish_tokens="")
        builder = PairFeatures().fit(listings, pairs)
        original = builder.transform(listings, pairs[:1])
        reversed_pair = [{"listing_id_a": "0_b", "listing_id_b": "0_a", "label": 1}]
        np.testing.assert_allclose(original, builder.transform(listings, reversed_pair), equal_nan=True)
        self.assertTrue(np.isnan(original[0, FEATURE_NAMES.index("relative_capacity_difference")]))
        self.assertEqual(original[0, FEATURE_NAMES.index("capacity_unknown")], 1)

    def test_threshold_uses_only_supplied_training_labels_and_metrics_have_known_meaning(self):
        threshold = learn_cosine_threshold([0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9])
        self.assertEqual(threshold, 0.8)
        metrics = classification_metrics([0, 1, 1, 0], [0.1, 0.9, 0.2, 0.8], 0.5)
        self.assertEqual(metrics["confusion_matrix"], [[1, 1], [1, 1]])
        self.assertEqual(metrics["f1"], 0.5)
        with self.assertRaises(ValueError):
            learn_cosine_threshold([1, 1], [0.8, 0.9])

    def test_three_models_really_fit_grouped_cv_and_separate_test_on_synthetic_data(self):
        listings, pairs = fixture_population()
        report = evaluate_matching(listings, pairs)
        self.assertEqual(report["blocked_reasons"], [])
        self.assertEqual(report["status"], "evaluated")
        for model in report["models"].values():
            self.assertEqual(len(model["cv"]), 3)
            self.assertIsNotNone(model["test"]["metrics"]["pr_auc"])
            self.assertEqual(len(model["test"]["predictions"]), report["partitions"]["held_out"]["test_counts"]["pairs"])
            self.assertTrue(all(0 <= value <= 1 for value in model["cv_mean_metrics"].values()))
        json.dumps(report, allow_nan=False)

    def test_insufficient_classes_or_families_never_produce_scores(self):
        listings, pairs = fixture_population()
        for subset in (pairs[:2], [pair for pair in pairs if pair["label"] == 1]):
            report = evaluate_matching(listings, subset)
            self.assertEqual(report["status"], "blocked")
            self.assertTrue(report["blocked_reasons"])
            self.assertIsNone(report["models"]["logistic_regression"]["test"]["metrics"]["f1"])

    def test_unknown_identity_on_confirmed_negative_blocks_family_claims(self):
        listings, pairs = fixture_population()
        listings["0_c"].update(raw_model="", prepared_reference="")
        report = evaluate_matching(listings, pairs)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["unknown_or_conflicting_identity_listing_ids"]["missing"], ["0_c"])
        self.assertTrue(any("cannot guarantee family isolation" in reason for reason in report["blocked_reasons"]))

    def test_confirmation_intake_rejects_proposals_and_checks_shared_audit_gate(self):
        listings, _ = fixture_population(1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "gold.csv"
            row = dict(listing_id_a="0_a", listing_id_b="0_b", label="1", variant_mismatch="0",
                       canonical_group_id="fixture", reviewer="fixture-human", review_status="confirmed",
                       confirmation_basis="independent_human_review", reviewed_at_utc="2026-12-04T12:00:00Z")
            def save():
                with path.open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=CONFIRMATION_FIELDS)
                    writer.writeheader()
                    writer.writerow(row)
            save()
            pairs, audit = load_confirmed_pairs(path, listings)
            self.assertEqual(len(pairs), 1)
            self.assertIn("not authentication", audit["limitation"])
            row["reviewer"] = "assistant proposal"
            save()
            with self.assertRaisesRegex(ValueError, "human reviewer"):
                load_confirmed_pairs(path, listings)
            row["reviewer"] = "fixture-human"
            row["confirmation_basis"] = "metadata_rules"
            save()
            with self.assertRaisesRegex(ValueError, "independent human"):
                load_confirmed_pairs(path, listings)

    def test_cli_writes_blocked_report_read_only_and_refuses_existing_outputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            db_path, scoped_path, candidates_path = root / "catalog.sqlite", root / "scoped.csv", root / "queue.csv"
            output = root / "output"
            initialize_database(db_path)
            listings, _ = fixture_population(1)
            with sqlite3.connect(db_path) as db:
                for retailer in ("a", "b"):
                    db.execute("INSERT INTO retailers VALUES (?, ?, ?, 'retailer', NULL)",
                               (retailer, retailer, f"https://{retailer}.test"))
                for key, row in listings.items():
                    db.execute("""INSERT INTO listings(listing_id, retailer_id, source_product_id, product_url,
                               raw_title, raw_model, first_seen_at_utc, last_seen_at_utc)
                               VALUES (?, ?, ?, ?, ?, ?, '2026-12-04T00:00:00Z', '2026-12-04T00:00:00Z')""",
                               (key, row["retailer_id"], key, row["product_url"], row["raw_title"], row["raw_model"]))
            with scoped_path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(next(iter(listings.values()))))
                writer.writeheader()
                writer.writerows(listings.values())
            candidates_path.write_text("listing_id_a,listing_id_b\n0_a,0_b\n", encoding="utf-8")
            original = {path: path.read_bytes() for path in (db_path, scoped_path, candidates_path)}
            args = ["--db", str(db_path), "--scoped-listings", str(scoped_path),
                    "--review-candidates", str(candidates_path), "--output-dir", str(output)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
            report = json.loads((output / "report.json").read_text())
            self.assertEqual(report["status"], "blocked")
            self.assertEqual(report["counts"]["unlabelled_candidate_or_exact_pairs"], 1)
            self.assertEqual(report["model_artifacts_written"], [])
            for path, content in original.items():
                self.assertEqual(path.read_bytes(), content)

            confirmed_path = root / "invalid_gold.csv"
            with confirmed_path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=CONFIRMATION_FIELDS)
                writer.writeheader()
                writer.writerow({"listing_id_a": "0_a", "listing_id_b": "0_a", "label": "1",
                                 "variant_mismatch": "0", "canonical_group_id": "fixture",
                                 "reviewer": "fixture-human", "review_status": "confirmed",
                                 "confirmation_basis": "independent_human_review",
                                 "reviewed_at_utc": "2026-12-04T12:00:00Z"})
            blocked_output = root / "blocked_gold"
            blocked_args = ["--db", str(db_path), "--scoped-listings", str(scoped_path),
                            "--review-candidates", str(candidates_path),
                            "--confirmed-annotations", str(confirmed_path),
                            "--output-dir", str(blocked_output)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(blocked_args), 0)
            blocked_report = json.loads((blocked_output / "report.json").read_text())
            self.assertEqual(blocked_report["status"], "blocked")
            self.assertIn("confirmed annotation gate rejected input", blocked_report["blocked_reasons"][0])
            self.assertEqual(blocked_report["model_artifacts_written"], [])

            with self.assertRaises(FileExistsError):
                main(args)
            with self.assertRaises(FileExistsError):
                main([*args[:-1], str(db_path)])


if __name__ == "__main__":
    unittest.main()
