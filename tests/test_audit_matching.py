"""Consumer-facing exact-key audit/count behavior; fixtures are not human review."""

from contextlib import redirect_stdout
import csv
import io
from itertools import combinations
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from appliance_compare.schema import initialize_database
from scripts.audit_matching import main


class AuditMatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = self.root / "catalog.sqlite"
        initialize_database(self.db)
        self.scoped = self.root / "scoped.csv"
        self.candidates = self.root / "candidates.csv"
        self.annotations = self.root / "confirmed.csv"
        self.rows = []
        self.pairs = []
        self.raw = self.root / "evidence.html"
        self.raw.write_text("<h1>retained fixture evidence</h1>", encoding="utf-8")
        with sqlite3.connect(self.db) as db:
            for retailer, source_type in (("a", "retailer"), ("b", "retailer"),
                                          ("c", "retailer"), ("comparator", "comparator")):
                db.execute("INSERT INTO retailers VALUES (?, ?, ?, ?, NULL)",
                           (retailer, retailer, f"https://{retailer}.test", source_type))

    def listing(self, listing_id, retailer, reference="DVN04321S", **changes):
        row = dict(listing_id=listing_id, retailer_id=retailer,
                   source_type="comparator" if retailer == "comparator" else "retailer",
                   scope_status="in_scope", normalized_brand="beko", prepared_category="dishwasher",
                   prepared_reference=reference.casefold(), raw_model=reference,
                   reference_source="raw_model", raw_title=f"Beko lave-vaisselle {reference}",
                   product_url=f"https://{retailer}.test/{listing_id}", prepared_capacity="13",
                   capacity_unit="places", finish_tokens="silver", review_flags="",
                   raw_energy_class="", canonical_product_id="")
        row.update(changes)
        self.rows.append(row)
        with sqlite3.connect(self.db) as db:
            canonical = row["canonical_product_id"] or None
            if canonical:
                db.execute("INSERT OR IGNORE INTO canonical_products(canonical_product_id) VALUES (?)", (canonical,))
            db.execute("""INSERT INTO listings(listing_id, retailer_id, source_product_id,
                       canonical_product_id, product_url, raw_title, raw_model,
                       first_seen_at_utc, last_seen_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (listing_id, retailer, listing_id, canonical, row["product_url"], row["raw_title"],
                        row["raw_model"], "2026-12-04T00:00:00Z", "2026-12-04T00:00:00Z"))
            db.execute("""INSERT INTO price_observations(observation_id, listing_id, observed_at_utc,
                       price_mad_cents, availability_status, source_url, raw_path,
                       collected_at_utc, parser_version) VALUES (?, ?, ?, 100000, 'available', ?, ?, ?, 'fixture')""",
                       ("observation_" + listing_id, listing_id, "2026-12-04T00:00:00Z", row["product_url"],
                        str(self.raw), "2026-12-04T00:00:00Z"))
        return row

    @staticmethod
    def write_csv(path, rows, fields):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def run_audit(self, output="out", extra=()):
        self.write_csv(self.scoped, self.rows, list(self.rows[0]))
        self.write_csv(self.candidates, self.pairs, ["listing_id_a", "listing_id_b"])
        stdout = io.StringIO()
        args = ["--db", str(self.db), "--scoped-listings", str(self.scoped),
                "--review-candidates", str(self.candidates), "--output-dir", str(self.root / output), *extra]
        with redirect_stdout(stdout):
            self.assertEqual(main(args), 0)
        return json.loads(stdout.getvalue())

    def output_rows(self, filename, output="out"):
        with (self.root / output / filename).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def confirmation(self, a, b, group="human-product-1", **changes):
        row = dict(listing_id_a=a, listing_id_b=b, label="1", variant_mismatch="0",
                   canonical_group_id=group, reviewer="fixture-human-reviewer", review_status="confirmed",
                   confirmation_basis="independent_human_review", reviewed_at_utc="2026-12-04T10:00:00Z")
        row.update(changes)
        return row

    def confirmed_run(self, confirmations, **kwargs):
        self.write_csv(self.annotations, confirmations, list(confirmations[0]))
        return self.run_audit(extra=("--confirmed-annotations", str(self.annotations), "--count-only"), **kwargs)

    def test_full_reference_variant_conflicts_and_missing_signals_remain_unlabelled(self):
        self.listing("one", "a", raw_title="Beko DVN04321S 2000 W Série 4 85x60x60 cm")
        self.listing("two", "b", prepared_capacity="14", finish_tokens="black",
                     raw_title="Beko DVN04321S 2.4 kW Série 6 85x60x65 cm")
        self.listing("three", "c", reference="DVN05321S")
        self.pairs = [{"listing_id_a": "one", "listing_id_b": "three"}]
        summary = self.run_audit()
        self.assertEqual(summary["counts"]["provisional_exact_key_groups"], 1)
        self.assertEqual(summary["counts"]["exact_key_pairs"], 1)
        self.assertEqual(summary["counts"]["independently_confirmed_cross_retailer_products"], 0)
        pair = self.output_rows("exact_key_pairs.csv")[0]
        for attribute in ("capacity", "finish", "dimensions", "power", "edition"):
            self.assertEqual(pair[attribute + "_status"], "conflict")
        self.assertEqual(pair["energy_class_status"], "unknown_both")
        for name in ("label", "reviewer", "canonical_group_id", "variant_mismatch"):
            self.assertEqual(pair[name], "")
        evidence = json.loads(pair["evidence_a"])
        self.assertEqual(evidence[0]["source_url"], "https://a.test/one")
        self.assertEqual(len(evidence[0]["sha256"]), 64)
        self.assertEqual([row["pair_id"] for row in self.output_rows("exact_key_audit_sample.csv")], [pair["pair_id"]])
        self.assertEqual(summary["exact_key_sampling"]["population_pairs"], 1)
        self.assertTrue(summary["exact_key_sampling"]["is_census"])
        risk = self.output_rows("borderline_variant_queue.csv")
        self.assertEqual(len(risk), 2)
        self.assertTrue(any("reference_conflict" in row["risk_flags"] for row in risk))
        self.assertTrue(all(row["canonical_group_id"] == "" for row in risk))

    def test_unknown_attributes_are_not_equal_and_equivalent_units_are_equal(self):
        self.listing("one", "a", prepared_capacity="", capacity_unit="", finish_tokens="",
                     raw_title="Beko DVN04321S 2 kW 85x60x60 cm")
        self.listing("two", "b", prepared_capacity="", capacity_unit="", finish_tokens="",
                     raw_title="Beko DVN04321S 2000 W 850x600x600 mm")
        self.run_audit()
        pair = self.output_rows("exact_key_pairs.csv")[0]
        self.assertEqual(pair["capacity_status"], "unknown_both")
        self.assertEqual(pair["finish_status"], "unknown_both")
        self.assertEqual(pair["dimensions_status"], "equal")
        self.assertEqual(pair["power_status"], "equal")
        self.assertIn("capacity_unknown_both", pair["risk_flags"])

    def test_spin_speed_space_thousand_separator_is_not_a_conflict(self):
        self.listing("one", "a", raw_title="Beko DVN04321S 1400 tr/min")
        self.listing("two", "b", raw_title="Beko DVN04321S 1 400 tr/min")
        self.run_audit()
        pair = self.output_rows("exact_key_pairs.csv")[0]
        self.assertEqual(pair["spin_speed_status"], "equal")
        self.assertEqual(pair["spin_speed_a"], "1400 rpm")
        self.assertNotIn("spin_speed_conflict", pair["risk_flags"])

    def test_seeded_sample_has_explicit_population_and_is_order_independent(self):
        for number in range(24):
            self.listing(f"item-{number:02d}", "a" if number % 2 else "b", reference="MODEL001")
        self.pairs = [dict(listing_id_a=a["listing_id"], listing_id_b=b["listing_id"])
                      for a, b in combinations(self.rows, 2) if a["retailer_id"] != b["retailer_id"]]
        summary = self.run_audit(extra=("--seed", "17"))
        first = (self.root / "out/audit_sample.csv").read_bytes()
        exact_first = (self.root / "out/exact_key_audit_sample.csv").read_bytes()
        self.rows.reverse()
        self.pairs.reverse()
        self.run_audit(output="second", extra=("--seed", "17"))
        self.assertEqual(first, (self.root / "second/audit_sample.csv").read_bytes())
        self.assertEqual(exact_first, (self.root / "second/exact_key_audit_sample.csv").read_bytes())
        self.assertEqual(summary["exact_key_sampling"]["population_pairs"], 144)
        self.assertEqual(summary["exact_key_sampling"]["sample_pairs"], 100)
        self.assertFalse(summary["exact_key_sampling"]["is_census"])
        self.assertEqual(summary["sampling"]["population_pairs"], 144)
        self.assertEqual(summary["sampling"]["sample_pairs"], 100)
        self.assertEqual(summary["sampling"]["seed"], 17)
        self.assertIn("not", summary["sampling"]["interpretation"])

    def test_database_assignments_do_not_count_as_independent_confirmation(self):
        self.listing("one", "a", canonical_product_id="legacy")
        self.listing("two", "b", canonical_product_id="legacy")
        summary = self.run_audit(extra=("--count-only",))
        self.assertEqual(summary["counts"]["db_assigned_cross_retailer_groups"], 1)
        self.assertEqual(summary["counts"]["independently_confirmed_cross_retailer_products"], 0)
        self.assertFalse((self.root / "out").exists())
        self.assertIn("SELECT", summary["provenance"]["queries"]["db_assignments"])

    def test_confirmations_count_products_across_distinct_eligible_retailers(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.listing("three", "a", reference="MODEL222")
        self.listing("four", "c", reference="MODEL222")
        summary = self.confirmed_run([self.confirmation("one", "two"),
                                      self.confirmation("three", "four", "human-product-2"),
                                      self.confirmation("one", "four", "", label="0", variant_mismatch="1")])
        self.assertEqual(summary["counts"]["independently_confirmed_cross_retailer_products"], 2)
        self.assertEqual(summary["confirmed_annotation_audit"]["negative_pairs"], 1)

    def test_invalid_confirmations_are_rejected_not_inferred(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.listing("three", "c")
        self.listing("same-store", "a")
        self.listing("aggregate", "comparator")
        bad_cases = [
            [self.confirmation("one", "same-store")],
            [self.confirmation("one", "aggregate")],
            [self.confirmation("one", "two", reviewer="")],
            [self.confirmation("one", "two", reviewer="assistant")],
            [self.confirmation("one", "two", review_status="proposed")],
            [self.confirmation("one", "two", confirmation_basis="database_assignment")],
            [self.confirmation("one", "two", reviewed_at_utc="yesterday")],
            [self.confirmation("one", "two", label="yes")],
            [self.confirmation("one", "two", variant_mismatch="1")],
            [self.confirmation("one", "two", label="0", variant_mismatch="1")],
            [self.confirmation("one", "two"), self.confirmation("two", "one", label="0", canonical_group_id="")],
            [self.confirmation("one", "two"), self.confirmation("two", "three", "another-group")],
            [self.confirmation("one", "two"), self.confirmation("two", "three"),
             self.confirmation("one", "three", "", label="0", variant_mismatch="1")],
        ]
        for number, rows in enumerate(bad_cases):
            with self.subTest(case=number), self.assertRaises(ValueError):
                self.confirmed_run(rows)

    def test_positive_groups_reject_known_variant_conflicts_and_disconnected_members(self):
        self.listing("one", "a")
        self.listing("two", "b", prepared_capacity="14")
        with self.assertRaises(ValueError):
            self.confirmed_run([self.confirmation("one", "two")])
        self.rows[1]["prepared_capacity"] = "13"
        self.listing("three", "a")
        self.listing("four", "c")
        with self.assertRaises(ValueError):
            self.confirmed_run([self.confirmation("one", "two"), self.confirmation("three", "four")])

    def test_existing_artifacts_are_never_overwritten(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.run_audit()
        path = self.root / "out/audit_sample.csv"
        content = path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.run_audit()
        self.assertEqual(path.read_bytes(), content)


    def test_different_brands_categories_and_missing_references_do_not_form_groups(self):
        self.listing("one", "a")
        self.listing("other-brand", "b", normalized_brand="bosch")
        self.listing("other-category", "c", prepared_category="washing_machine")
        self.listing("no-reference", "b", reference="")
        self.pairs = [dict(listing_id_a="one", listing_id_b=other)
                      for other in ("other-brand", "other-category", "no-reference")]
        summary = self.run_audit()
        self.assertEqual(summary["counts"]["provisional_exact_key_groups"], 0)
        self.assertEqual(summary["counts"]["eligible_listings_missing_exact_key"], 1)
        self.assertEqual(summary["counts"]["borderline_variant_queue_pairs"], 3)

    def test_one_sided_missing_attribute_is_not_equal(self):
        self.listing("one", "a", prepared_capacity="", capacity_unit="")
        self.listing("two", "b")
        self.run_audit()
        row = self.output_rows("exact_key_pairs.csv")[0]
        self.assertEqual(row["capacity_status"], "unknown_a")
        self.assertEqual(row["finish_status"], "equal")

    def test_duplicate_store_members_count_once_in_a_connected_confirmed_product(self):
        self.listing("one", "a")
        self.listing("duplicate-store", "a")
        self.listing("two", "b")
        summary = self.confirmed_run([self.confirmation("one", "two"),
                                      self.confirmation("duplicate-store", "two")])
        self.assertEqual(summary["counts"]["independently_confirmed_cross_retailer_products"], 1)
        group = summary["confirmed_annotation_audit"]["groups"][0]
        self.assertEqual(group["retailer_ids"], ["a", "b"])
        self.assertEqual(len(group["listing_ids"]), 3)


if __name__ == "__main__":
    unittest.main()
