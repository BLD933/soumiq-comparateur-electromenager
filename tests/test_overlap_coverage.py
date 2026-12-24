"""Overlap-coverage exporter edges; fixtures are provisional, never human labels.

``valid_model_reference`` is patched to a deterministic stand-in so these
tests pin *this* script's filtering behavior without depending on the exact
plausibility rules of the shared preparation helper.
"""

from contextlib import redirect_stdout
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from appliance_compare.schema import initialize_database
from scripts.audit_matching import ANNOTATION_FIELDS, CONFIRMATION_FIELDS
import scripts.export_overlap_coverage as coverage
from scripts.export_overlap_coverage import REQUIRED_PRIMARY_FIELDS, main

TIMESTAMP = "2026-12-04T00:00:00Z"


class OverlapCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = self.root / "catalog.sqlite"
        initialize_database(self.db)
        self.catalog = self.root / "catalog"
        self.catalog.mkdir()
        self.scoped_rows = []
        self.primary_rows = []
        self.raw = self.root / "evidence.html"
        self.raw.write_text("<h1>retained fixture evidence</h1>", encoding="utf-8")
        with sqlite3.connect(self.db) as db:
            for retailer in ("a", "b", "c"):
                db.execute("INSERT INTO retailers VALUES (?, ?, ?, ?, NULL)",
                           (retailer, retailer, f"https://{retailer}.test", "retailer"))
        self.reference_patch = patch(
            "scripts.export_overlap_coverage.valid_model_reference",
            side_effect=lambda value: bool(value) and "bad999" not in str(value).casefold(),
        )
        self.reference_patch.start()
        self.addCleanup(self.reference_patch.stop)

    def listing(self, listing_id, retailer, reference="DVN04321S", *,
                price=100000, availability="available", **changes):
        row = dict(
            listing_id=listing_id, retailer_id=retailer, source_type="retailer",
            scope_status="in_scope", normalized_brand="beko",
            prepared_category="dishwasher", prepared_reference=reference.casefold(),
            raw_model=reference, reference_source="raw_model",
            raw_title=f"Beko lave-vaisselle {reference}",
            product_url=f"https://{retailer}.test/{listing_id}",
            prepared_capacity="13", capacity_unit="places", finish_tokens="silver",
            review_flags="", raw_energy_class="",
        )
        row.update(changes)
        self.scoped_rows.append(row)
        usable = availability == "available" and price is not None and price > 0
        self.primary_rows.append({
            "listing_id": listing_id, "retailer_id": retailer,
            "product_url": row["product_url"], "raw_title": row["raw_title"],
            "raw_model": row["raw_model"], "normalized_brand": row["normalized_brand"],
            "prepared_category": row["prepared_category"],
            "prepared_reference": row["prepared_reference"],
            "reference_source": row["reference_source"],
            "review_flags": row["review_flags"],
            "primary_offer_status": "primary_parser_accepted",
            "observation_id": "observation_" + listing_id,
            "price_mad_cents": "" if price is None else str(price),
            "availability_status": availability,
            "usable_available_offer": "1" if usable else "0",
            "observed_at_utc": TIMESTAMP, "collected_at_utc": TIMESTAMP,
            "source_url": row["product_url"], "raw_path": str(self.raw),
            "parser_version": "fixture", "evidence_sha256": "f" * 64,
        })
        with sqlite3.connect(self.db) as db:
            db.execute(
                """INSERT INTO listings(listing_id, retailer_id, source_product_id,
                   canonical_product_id, product_url, raw_title, raw_model,
                   first_seen_at_utc, last_seen_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (listing_id, retailer, listing_id, None, row["product_url"],
                 row["raw_title"], row["raw_model"], TIMESTAMP, TIMESTAMP),
            )
            db.execute(
                """INSERT INTO price_observations(observation_id, listing_id, observed_at_utc,
                   price_mad_cents, availability_status, source_url, raw_path,
                   collected_at_utc, parser_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fixture')""",
                ("observation_" + listing_id, listing_id, TIMESTAMP, price,
                 availability, row["product_url"], str(self.raw), TIMESTAMP),
            )
        return row

    @staticmethod
    def write_csv(path, rows, fields):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def run_export(self, output="out", extra=()):
        self.write_csv(self.catalog / "scoped_listings.csv", self.scoped_rows,
                       list(self.scoped_rows[0]))
        self.write_csv(self.catalog / "primary_offer_listings.csv", self.primary_rows,
                       list(REQUIRED_PRIMARY_FIELDS))
        db_hash = hashlib.sha256(self.db.read_bytes()).hexdigest()
        (self.catalog / "summary.json").write_text(json.dumps({
            "input_db_sha256_before": db_hash, "input_db_sha256_after": db_hash,
            "counts": {"accepted": len(self.primary_rows)},
        }), encoding="utf-8")
        stdout = io.StringIO()
        args = ["--db", str(self.db), "--catalog-dir", str(self.catalog),
                "--output-dir", str(self.root / output), *extra]
        with redirect_stdout(stdout):
            self.assertEqual(main(args), 0)
        return json.loads(stdout.getvalue())

    def output_rows(self, filename, output="out"):
        with (self.root / output / filename).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def assert_annotations_blank(self, rows):
        for row in rows:
            for field in ANNOTATION_FIELDS:
                self.assertEqual(row[field], "", f"{field} must stay blank")

    def test_clean_two_retailer_group_exported_reviewable_not_confirmed(self):
        self.listing("one", "a")
        self.listing("two", "b")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["funnel_groups"]["provisional_exact_key_groups_ge2_retailers"], 1)
        self.assertEqual(counts["clean_usable_ge2_groups"], 1)
        self.assertEqual(counts["usable_ge2_groups"], 1)
        self.assertEqual(counts["usable_ge3_groups"], 0)
        self.assertEqual(counts["independently_confirmed_cross_retailer_products_gate"], 0)
        self.assertIn("NOT a human confirmation", summary["interpretation"])

        products = self.output_rows("products.csv")
        self.assertEqual(len(products), 1)
        product = products[0]
        self.assertEqual(product["variant_check_status"], "clean")
        self.assertEqual(product["export_status"], "provisional_reviewable_not_confirmed")
        self.assertEqual(product["human_confirmation_status"], "not_confirmed")
        self.assertEqual(int(product["usable_retailer_count"]), 2)
        self.assertEqual(int(product["min_usable_price_mad_cents"]), 100000)
        offers = json.loads(product["offers_json"])
        self.assertEqual(len(offers), 2)
        self.assertTrue(all(offer["price_mad_cents"] == 100000 for offer in offers))
        self.assertTrue(all(offer["evidence_sha256"] == "f" * 64 for offer in offers))
        self.assertTrue(all(offer["observed_at_utc"] == TIMESTAMP for offer in offers))

        queue = self.output_rows("human_review.csv")
        self.assertEqual(len(queue), 1)
        self.assertEqual({queue[0]["listing_id_a"], queue[0]["listing_id_b"]}, {"one", "two"})
        self.assertEqual(queue[0]["provisional_group_id"], product["provisional_group_id"])
        self.assert_annotations_blank(queue)
        for field in CONFIRMATION_FIELDS:
            self.assertIn(field, queue[0])

    def test_out_of_stock_priced_retailer_separated_from_usable(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.listing("three", "c", price=90000, availability="unavailable")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["priced_ge3_groups"], 1)
        self.assertEqual(counts["usable_ge2_groups"], 1)
        self.assertEqual(counts["usable_ge3_groups"], 0)
        self.assertEqual(counts["out_of_stock"]["group_retailer_pairs_priced_unavailable"], 1)
        product = self.output_rows("products.csv")[0]
        self.assertEqual(int(product["priced_retailer_count"]), 3)
        self.assertEqual(int(product["usable_retailer_count"]), 2)
        self.assertEqual(json.loads(product["priced_unavailable_retailer_ids"]), ["c"])
        offers = json.loads(product["offers_json"])
        self.assertEqual(len(offers), 3)
        self.assertEqual({o["retailer_id"] for o in offers if not o["usable_available_offer"]}, {"c"})

    def test_unknown_availability_priced_retailer_is_neither_usable_nor_out_of_stock(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.listing("three", "c", availability="unknown")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["priced_ge3_groups"], 1)
        self.assertEqual(counts["usable_ge3_groups"], 0)
        self.assertEqual(counts["unknown_availability_priced"]["group_retailer_pairs_priced_unknown"], 1)
        self.assertEqual(counts["out_of_stock"]["group_retailer_pairs_priced_unavailable"], 0)
        product = self.output_rows("products.csv")[0]
        self.assertEqual(json.loads(product["priced_unknown_availability_retailer_ids"]), ["c"])

    def test_conflicting_group_exported_flagged_but_never_clean(self):
        self.listing("one", "a")
        self.listing("two", "b", prepared_capacity="14")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["usable_ge2_groups"], 1)
        self.assertEqual(counts["conflicting_groups"], 1)
        self.assertEqual(counts["clean_usable_ge2_groups"], 0)
        self.assertEqual(counts["conflicting_usable_ge2_groups"], 1)
        self.assertEqual(len(summary["conflicting_groups_detail"]), 1)
        self.assertIn("capacity_conflict", summary["conflicting_groups_detail"][0]["risk_flags"])

        product = self.output_rows("products.csv")[0]
        self.assertEqual(product["variant_check_status"], "conflicting")
        self.assertIn("capacity_conflict", product["risk_flags"])
        queue = self.output_rows("human_review.csv")
        self.assertIn("capacity_conflict", queue[0]["risk_flags"])
        self.assert_annotations_blank(queue)

    def test_brand_conflict_listing_excluded_from_retained_population(self):
        self.listing("one", "a")
        self.listing("two", "b", review_flags="brand_conflict")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["funnel_groups"]["provisional_exact_key_groups_ge2_retailers"], 1)
        self.assertEqual(counts["funnel_groups"]["after_brand_conflict_exclusion_groups_ge2_retailers"], 0)
        self.assertEqual(counts["funnel_listings_excluded"]["brand_conflict"], 1)
        self.assertEqual(counts["exported_products"], 0)
        self.assertEqual(self.output_rows("products.csv"), [])
        self.assertEqual(self.output_rows("human_review.csv"), [])

    def test_implausible_reference_excluded_after_provisional_funnel(self):
        self.listing("one", "a", reference="BAD999X")
        self.listing("two", "b", reference="BAD999X")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["funnel_groups"]["provisional_exact_key_groups_ge2_retailers"], 1)
        self.assertEqual(counts["funnel_groups"]["after_valid_model_reference_groups_ge2_retailers"], 0)
        self.assertEqual(counts["funnel_listings_excluded"]["implausible_model_reference"], 2)
        self.assertEqual(counts["exported_products"], 0)

    def test_incomplete_exact_key_never_forms_provisional_group(self):
        self.listing("one", "a", normalized_brand="")
        self.listing("two", "b")
        summary = self.run_export()
        counts = summary["counts"]
        self.assertEqual(counts["funnel_listings_excluded"]["incomplete_exact_key"], 1)
        self.assertEqual(counts["funnel_groups"]["provisional_exact_key_groups_ge2_retailers"], 0)
        self.assertEqual(counts["exported_products"], 0)

    def test_duplicate_same_retailer_listings_count_retailer_once(self):
        self.listing("one", "a")
        self.listing("one-bis", "a")
        self.listing("two", "b")
        summary = self.run_export()
        self.assertEqual(summary["counts"]["exported_products"], 1)
        product = self.output_rows("products.csv")[0]
        self.assertEqual(int(product["listing_count_retained"]), 3)
        self.assertEqual(int(product["retailer_count_retained"]), 2)
        self.assertEqual(int(product["usable_retailer_count"]), 2)
        self.assertEqual(len(json.loads(product["offers_json"])), 3)
        queue = self.output_rows("human_review.csv")
        self.assertEqual(len(queue), 2)  # cross-retailer pairs only

    def test_supplied_confirmations_pass_existing_gate_without_filtering(self):
        self.listing("one", "a")
        self.listing("two", "b")
        annotations = self.root / "confirmed.csv"
        self.write_csv(annotations, [dict(
            listing_id_a="one", listing_id_b="two", label="1", variant_mismatch="0",
            canonical_group_id="human-product-1", reviewer="fixture-human-reviewer",
            review_status="confirmed", confirmation_basis="independent_human_review",
            reviewed_at_utc="2026-12-04T10:00:00Z",
        )], list(CONFIRMATION_FIELDS))
        summary = self.run_export(extra=("--confirmed-annotations", str(annotations)))
        self.assertEqual(summary["counts"]["independently_confirmed_cross_retailer_products_gate"], 1)
        self.assertEqual(summary["counts"]["exported_groups_exactly_matching_supplied_confirmations"], 1)
        product = self.output_rows("products.csv")[0]
        self.assertEqual(product["human_confirmation_status"],
                         "confirmed_by_supplied_annotations_gate_passed")

    def test_invalid_confirmations_rejected_and_nothing_written(self):
        self.listing("one", "a")
        self.listing("two", "b")
        annotations = self.root / "confirmed.csv"
        self.write_csv(annotations, [dict(
            listing_id_a="one", listing_id_b="two", label="1", variant_mismatch="0",
            canonical_group_id="human-product-1", reviewer="assistant-bot",
            review_status="confirmed", confirmation_basis="independent_human_review",
            reviewed_at_utc="2026-12-04T10:00:00Z",
        )], list(CONFIRMATION_FIELDS))
        with self.assertRaises(ValueError):
            self.run_export(extra=("--confirmed-annotations", str(annotations)))
        self.assertFalse((self.root / "out").exists())

    def test_existing_output_directory_never_overwritten(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.run_export()
        with self.assertRaises(FileExistsError):
            self.run_export()

    def test_incoherent_primary_price_rejected_before_writing(self):
        self.listing("one", "a")
        self.listing("two", "b")
        self.primary_rows[0]["price_mad_cents"] = "999"
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse((self.root / "out").exists())

    def test_priority_tiers_clean_before_conflicting_smallest_first(self):
        self.listing("c1", "a", reference="AAA00001")
        self.listing("c2", "b", reference="AAA00001")
        self.listing("k1", "a", reference="BBB00002")
        self.listing("k2", "b", reference="BBB00002", prepared_capacity="14")
        self.listing("t1", "a", reference="CCC00003")
        self.listing("t2", "b", reference="CCC00003")
        self.listing("t3", "c", reference="CCC00003")
        self.run_export()
        products = self.output_rows("products.csv")
        self.assertEqual([p["full_normalized_reference"] for p in products],
                         ["aaa00001", "ccc00003", "bbb00002"])
        self.assertEqual([p["priority_tier"] for p in products], ["1", "1", "2"])
        self.assertEqual([p["priority_rank"] for p in products], ["1", "2", "3"])
        queue = self.output_rows("human_review.csv")
        self.assertEqual(queue[0]["provisional_group_id"],
                         products[0]["provisional_group_id"])
        self.assert_annotations_blank(queue)

    def test_exclude_confirmed_groups_dedupes_gap_queue(self):
        self.listing("one", "a", reference="AAA00001")
        self.listing("two", "b", reference="AAA00001")
        self.listing("three", "a", reference="BBB00002")
        self.listing("four", "b", reference="BBB00002")
        annotations = self.root / "confirmed.csv"
        self.write_csv(annotations, [dict(
            listing_id_a="one", listing_id_b="two", label="1", variant_mismatch="0",
            canonical_group_id="human-product-1", reviewer="fixture-human-reviewer",
            review_status="confirmed", confirmation_basis="independent_human_review",
            reviewed_at_utc="2026-12-04T10:00:00Z",
        )], list(CONFIRMATION_FIELDS))
        summary = self.run_export(extra=("--confirmed-annotations", str(annotations),
                                        "--exclude-confirmed-groups"))
        counts = summary["counts"]
        self.assertEqual(counts["already_confirmed_groups_excluded_from_gap_queue"], 1)
        self.assertEqual(counts["exported_groups_exactly_matching_supplied_confirmations"], 1)
        self.assertEqual(counts["exported_products"], 1)
        products = self.output_rows("products.csv")
        self.assertEqual(products[0]["full_normalized_reference"], "bbb00002")
        self.assertEqual(products[0]["priority_rank"], "1")
        queue = self.output_rows("human_review.csv")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["provisional_group_id"],
                         products[0]["provisional_group_id"])
        self.assert_annotations_blank(queue)

    def test_exclude_confirmed_without_annotations_fails_closed(self):
        self.listing("one", "a")
        self.listing("two", "b")
        with self.assertRaises(ValueError):
            self.run_export(extra=("--exclude-confirmed-groups",))
        self.assertFalse((self.root / "out").exists())

    def test_multiword_category_retained_in_normalized_form(self):
        # exact_key normalizes prepared_category "washing_machine" to
        # "washing machine"; the allowed-category gate must compare in that
        # normalized form or every multi-word category is silently dropped.
        self.listing("one", "a", prepared_category="washing_machine")
        self.listing("two", "b", prepared_category="washing_machine")
        summary = self.run_export()
        self.assertEqual(summary["counts"]["exported_products"], 1)
        product = self.output_rows("products.csv")[0]
        self.assertEqual(product["normalized_category"], "washing machine")
        self.assertIn("washing machine", coverage.ALLOWED_CATEGORIES)
        self.assertNotIn("washing_machine", coverage.ALLOWED_CATEGORIES)

    def test_shared_reference_helper_is_imported(self):
        self.assertTrue(callable(coverage.valid_model_reference))


if __name__ == "__main__":
    unittest.main()
