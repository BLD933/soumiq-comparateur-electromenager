"""Public data-preparation behavior; fixtures are not collected price history."""

import csv
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from appliance_compare.preparation import build_review_candidates, prepare_listing
from appliance_compare.schema import initialize_database
from scripts.prepare_review import ANNOTATION_FIELDS, apply_scope_decisions, export_review


def listing(identifier, retailer="shop_a", title="Lave-linge LG F4V5VYP2T 9 kg blanc", **changes):
    row = dict(listing_id=identifier, retailer_id=retailer, source_type="retailer",
               raw_title=title, raw_brand="LG", raw_model=None, raw_capacity=None,
               product_url=f"https://{retailer}.example/{identifier}",
               latest_price_mad_cents=499_900, latest_availability_status="available")
    row.update(changes)
    return row


class PreparationTests(unittest.TestCase):
    def test_exclusions_retain_evidence_and_ambiguous_titles_need_review(self):
        cases = (
            (listing("accessory", title="Filtre pour lave-linge LG F4V5VYP2T"), "excluded", "accessory"),
            (listing("bundle", title="Lave-linge LG F4V5VYP2T + sèche-linge"), "excluded", "bundle"),
            (listing("used", title="Réfrigérateur LG GRB34 reconditionné"), "excluded", "used_refurbished_or_open_box"),
            (listing("small", title="Friteuse LG AIR400"), "excluded", "out_of_scope"),
            (listing("tv", title="Smart TV TCL 75P7K QLED 75 pouces"), "excluded", "out_of_scope"),
            (listing("climate", title="Climatiseur Split Daiko 12000 BTU"), "excluded", "out_of_scope"),
            (listing("cookware", title="Cocotte Celar 5l aluminium"), "excluded", "out_of_scope"),
            (listing("unknown", title="Appareil LG ABC123"), "review", "category_unresolved"),
            (listing("micro", title="Four micro-ondes LG MH6535"), "review", "microwave_oven_ambiguous"),
            (listing("comparator", source_type="price_comparator"), "excluded", "not_a_retailer_offer"),
            (listing("jumia", retailer="jumia", source_type="marketplace"), "in_scope", "target_category"),
        )
        for raw, status, reason in cases:
            with self.subTest(raw["listing_id"]):
                prepared = prepare_listing(raw)
                self.assertEqual((prepared["scope_status"], prepared["scope_reason"]), (status, reason))
                self.assertTrue(all(prepared[key] == value for key, value in raw.items()))

    def test_category_as_brand_is_recovered_but_dimensions_are_not_model_codes(self):
        prepared = prepare_listing(listing("washer", raw_brand="Machine a laver"))
        self.assertEqual(prepared["normalized_brand"], "lg")
        self.assertEqual((prepared["prepared_reference"], prepared["reference_source"]), ("f4v5vyp2t", "title_inferred"))
        self.assertEqual((prepared["prepared_capacity"], prepared["capacity_unit"]), (9.0, "kg"))
        fridge = prepare_listing(listing("fridge", title="Réfrigérateur Bosch 60x60cm 400L", raw_brand="Bosch"))
        self.assertIsNone(fridge["prepared_reference"])
        self.assertEqual((fridge["prepared_capacity"], fridge["capacity_unit"]), (400.0, "l"))
        unknown = prepare_listing(listing("unknown-brand", title="Lave-linge Vortex XX123 8 kg", raw_brand="Machine a laver"))
        self.assertIsNone(unknown["normalized_brand"])
        self.assertEqual(build_review_candidates([prepared, unknown]), [])

    def test_dual_capacity_washer_dryers_are_ambiguous_not_conflicting(self):
        first = prepare_listing(listing("washer_a", title="Lave-linge séchant LG F2V5PGP2T 8/5 kg"))
        second = prepare_listing(listing(
            "washer_b", retailer="shop_b", title="Machine a laver LG 8KG-5KG1400 TRS F2V5PGP2T",
        ))
        for row in (first, second):
            self.assertIsNone(row["prepared_capacity"])
            self.assertIsNone(row["capacity_unit"])
            self.assertIn("capacity_ambiguous", row["review_flags"].split("|"))
        pairs = build_review_candidates([first, second], top_k=1)
        self.assertEqual(len(pairs), 1)
        self.assertNotIn("capacity_conflict", pairs[0]["variant_review_flags"].split("|"))

    def test_candidates_are_cross_retailer_symmetric_unlabelled_and_flag_variants(self):
        raw = [listing("a"), listing("b", retailer="shop_b", title="Lave-linge LG F4V5VYP2T 8 kg noir"),
               listing("c", title="Lave-linge LG F4V5VYP2T 9 kg blanc"),
               listing("d", retailer="comparator", source_type="price_comparator")]
        prepared = [prepare_listing(row) for row in raw]
        pairs = build_review_candidates(prepared, top_k=1)
        self.assertEqual(pairs, build_review_candidates(list(reversed(prepared)), top_k=1))
        self.assertEqual({(row["listing_id_a"], row["listing_id_b"]) for row in pairs}, {("a", "b"), ("b", "c")})
        for pair in pairs:
            self.assertEqual(pair["reference_equal"], 1)
            self.assertEqual(pair["variant_review_flags"], "capacity_conflict|finish_conflict")
            self.assertTrue(all(pair[key] == "" for key in ANNOTATION_FIELDS))
            self.assertNotEqual(pair["retailer_id_a"], pair["retailer_id_b"])

    def test_observed_brand_spellings_and_longer_names_resolve_consistently(self):
        cases = (
            ("Taurus", "Four Taurus HARMONY 60L", "taurus"),
            ("Kelon", "Lave-linge Kelon WFVB7012MU 7 kg", "kelon"),
            ("Echolink", "Machine à laver Echolink MALXQG80-1214", "echolink"),
            ("Goldenstar", "Lave-linge Goldenstar XQB90-1690", "golden star"),
            ("General Electric", "Réfrigérateur General Electric GSS25", "general electric"),
        )
        for raw_brand, title, expected in cases:
            with self.subTest(raw_brand):
                row = prepare_listing(listing("brand", raw_brand=raw_brand, title=title))
                self.assertEqual(row["normalized_brand"], expected)
                self.assertNotIn("brand_conflict", row["review_flags"])

    def test_identical_titles_have_cosine_one_without_becoming_labels(self):
        pairs = build_review_candidates([prepare_listing(listing("a")), prepare_listing(listing("b", "shop_b"))])
        self.assertEqual(pairs[0]["tfidf_cosine"], 1.0)
        self.assertTrue(all(pairs[0][field] == "" for field in ANNOTATION_FIELDS))

    def test_export_preserves_database_latest_failure_and_human_annotations(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, output = root / "catalog.sqlite", root / "review"
            initialize_database(db_path)
            with sqlite3.connect(db_path) as db:
                for retailer in ("shop_a", "shop_b"):
                    db.execute("INSERT INTO retailers VALUES (?,?,?,?,?)", (retailer, retailer, f"https://{retailer}.example", "retailer", None))
                for identifier, retailer in (("a", "shop_a"), ("b", "shop_b")):
                    db.execute("INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,raw_title,raw_brand,first_seen_at_utc,last_seen_at_utc) VALUES (?,?,?,?,?,?,?,?)",
                               (identifier, retailer, identifier, f"https://{retailer}.example/{identifier}", listing(identifier)["raw_title"], "LG", "2026-12-03T10:00:00Z", "2026-12-04T10:00:00Z"))
                for identifier, timestamp, price, status in (("old", "2026-12-03T10:00:00Z", 499900, "available"), ("failed", "2026-12-04T10:00:00Z", None, "collection_failed")):
                    db.execute("INSERT INTO price_observations (observation_id,listing_id,observed_at_utc,price_mad_cents,availability_status,source_url,collected_at_utc,parser_version) VALUES (?,?,?,?,?,?,?,?)",
                               (identifier, "a", timestamp, price, status, "https://shop_a.example/a", timestamp, "fixture"))
            before = sha256(db_path.read_bytes()).hexdigest()
            summary = export_review(db_path, output)
            self.assertEqual(summary["scope_counts"], {"in_scope": 2})
            self.assertEqual(summary["review_pairs"], 1)
            self.assertEqual(sha256(db_path.read_bytes()).hexdigest(), before)
            queue = output / "review_candidates.csv"
            with queue.open(encoding="utf-8", newline="") as file:
                reader = csv.DictReader(file)
                fields, rows = reader.fieldnames, list(reader)
            self.assertEqual(rows[0]["latest_price_mad_cents_a"], "")
            self.assertEqual(rows[0]["latest_availability_status_a"], "collection_failed")
            rows[0]["reviewer"], rows[0]["label"] = "human-reviewer", "positive"
            with queue.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            annotated = queue.read_bytes()
            with self.assertRaisesRegex(ValueError, "contains annotations"):
                export_review(db_path, output)
            self.assertEqual(queue.read_bytes(), annotated)

    def test_reviewed_scope_exclusions_require_unchanged_identity_and_evidence(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = root / "camera.html"
            evidence.write_text("<h1>Caméra de surveillance</h1>", encoding="utf-8")
            raw = listing("camera", title="UNV IPC3526LE-ADF28K-WP")
            decision = dict(listing_id="camera", raw_title=raw["raw_title"], product_url=raw["product_url"],
                            scope_status="excluded", scope_reason="reviewed_surveillance_camera",
                            reviewer="assistant_evidence_review", review_notes="Retained h1 identifies a surveillance camera.",
                            evidence_raw_path=str(evidence), evidence_sha256=sha256(evidence.read_bytes()).hexdigest(),
                            evidence_observed_at_utc="2026-12-04T10:00:00Z")
            decisions = root / "scope_decisions.csv"

            def save():
                with decisions.open("w", encoding="utf-8", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=list(decision))
                    writer.writeheader()
                    writer.writerow(decision)

            save()
            rows = [prepare_listing(raw)]
            self.assertEqual(apply_scope_decisions(rows, decisions), 1)
            self.assertEqual(rows[0]["scope_status"], "excluded")
            self.assertEqual(rows[0]["raw_title"], raw["raw_title"])
            self.assertEqual(rows[0]["scope_review_sha256"], decision["evidence_sha256"])
            decision["product_url"] += "/changed"
            save()
            with self.assertRaisesRegex(ValueError, "identity changed"):
                apply_scope_decisions([prepare_listing(raw)], decisions)
            decision["product_url"] = raw["product_url"]
            save()
            evidence.write_text("changed evidence", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "fingerprint changed"):
                apply_scope_decisions([prepare_listing(raw)], decisions)

    def test_missing_database_does_not_create_empty_outputs(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(FileNotFoundError):
                export_review(root / "missing.sqlite", root / "review")
            self.assertFalse((root / "missing.sqlite").exists())
            self.assertFalse((root / "review").exists())


if __name__ == "__main__":
    unittest.main()
