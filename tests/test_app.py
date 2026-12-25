"""Presentation safety checks; synthetic identities are not product confirmations."""

from contextlib import closing
import base64
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest


from unittest import mock
from appliance_compare.app_data import (
    catalog_snapshot_paths, resolve_catalog_snapshot,
    catalog_cards, format_price, listing_history, load_replay, replay_window, search_results, shopper_offers,
    comparable_offers, filter_offers, market_position, market_position_display, provisional_prices, _filtered_offers,
    listing_price_stats, listing_price_stats_display, load_catalog, load_verified_stores, offer_table, promotion_depth_display,
)


def listing(identity, retailer, reference="MODEL900X", capacity="9", **extra):
    row = dict(listing_id=identity, retailer_id=retailer, product_url=f"https://{retailer}.example/{identity}",
               raw_title="Lave-linge modèle 9 kg", raw_model=reference, normalized_brand="example",
               prepared_category="washing_machine", prepared_reference=reference, reference_source="raw_model",
               prepared_capacity=capacity, capacity_unit="kg", finish_tokens="white", review_flags="",
               primary_offer_status="primary_parser_accepted", availability_status="available",
               price_mad_cents="123450", usable_available_offer="1", observed_at_utc="2026-12-04T12:00:00Z")
    row.update(extra)
    return row


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class ComparisonTests(unittest.TestCase):
    def test_full_reference_suffixes_and_same_retailer_do_not_merge(self):
        a = listing("a", "one")
        rows = [a, listing("b", "two", reference="MODEL900XS"), listing("c", "one")]
        matches, conflicts = comparable_offers(a, {"offers": rows, "confirmed_memberships": {}})
        self.assertEqual([row["listing_id"] for row in matches], ["a"])
        self.assertFalse(conflicts)

    def test_known_variant_conflict_is_excluded_and_unknown_is_provisional(self):
        a = listing("a", "one")
        b = listing("b", "two", capacity="10")
        c = listing("c", "three", capacity="")
        matches, conflicts = comparable_offers(a, {"offers": [a, b, c], "confirmed_memberships": {}})
        self.assertEqual([row["listing_id"] for row in conflicts], ["b"])
        self.assertEqual(matches[1]["match_status"], "Provisional — not confirmed")
        self.assertIn("capacity_unknown_b", matches[1]["match_flags"])

    def test_missing_reference_is_not_equality(self):
        a = listing("a", "one", reference="")
        b = listing("b", "two", reference="")
        matches, _ = comparable_offers(a, {"offers": [a, b], "confirmed_memberships": {}})
        self.assertEqual([row["listing_id"] for row in matches], ["a"])

    def test_search_handles_accents_and_never_treats_unavailable_as_free(self):
        a = listing("a", "one", raw_title="Réfrigérateur modèle 900")
        b = listing("b", "two", availability_status="unavailable", price_mad_cents="", usable_available_offer="0")
        self.assertEqual(filter_offers([a, b], query="REFRIGERATEUR 900"), [a])
        self.assertEqual(filter_offers([a, b], available_only=True), [a])
        self.assertIsNone(offer_table([b])[0]["Price (MAD)"])
        self.assertEqual(offer_table([a])[0]["Price (MAD)"], 1234.5)


class InputValidationTests(unittest.TestCase):

    def test_accessory_listing_is_excluded_from_appliance_catalog(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            appliance = listing("machine", "one")
            accessory = listing("raccord", "two", raw_title="RACCORD POUR MACHINE A LAVER WPRO",
                                price_mad_cents="5000")
            self.write_catalog(root, appliance)
            write_csv(root / "data/processed/run13_catalog/scoped_listings.csv",
                      [dict(appliance, scope_status="in_scope", source_type="retailer"),
                       dict(accessory, scope_status="in_scope", source_type="retailer")])
            write_csv(root / "data/processed/run13_catalog/primary_offer_listings.csv", [appliance, accessory])
            catalog = load_catalog(root)
            self.assertEqual([row["listing_id"] for row in catalog["offers"]], ["machine"])
            self.assertEqual(catalog["counts"]["excluded_accessories"], 1)

    def write_catalog(self, root, offer, scope_status="in_scope"):
        processed = root / "data/processed"
        scoped = dict(offer, scope_status=scope_status, source_type="retailer")
        write_csv(processed / "run13_catalog/scoped_listings.csv", [scoped])
        write_csv(processed / "run13_catalog/primary_offer_listings.csv", [offer])

    def test_energy_filter_matches_normalized_values(self):
        rows = [listing("a", "one", raw_energy_class=" A "),
                listing("b", "two", raw_energy_class="A+")]
        selected = list(_filtered_offers(rows, {"energy": "a", "available_only": True}))
        self.assertEqual([row["listing_id"] for row in selected], ["a"])

    def test_tax_quarantine_and_scope_exclusions_cannot_enter_clean_offers(self):
        for changes, scope in [({"primary_offer_status": "quarantined"}, "in_scope"), ({}, "excluded")]:
            with self.subTest(changes=changes, scope=scope), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.write_catalog(root, listing("a", "one", **changes), scope)
                with self.assertRaises(ValueError):
                    load_catalog(root)

    def test_fractional_cents_and_contradictory_stock_flags_fail_closed(self):
        for changes in [{"price_mad_cents": "1234.5"}, {"availability_status": "unavailable"}]:
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.write_catalog(root, listing("a", "one", **changes))
                with self.assertRaises(ValueError):
                    load_catalog(root)

    def store_fixture(self, root):
        evidence = root / "data/raw/official/locator.html"
        evidence.parent.mkdir(parents=True)
        evidence.write_text("official branch marker evidence", encoding="utf-8")
        row = dict(store_id="branch", location_verified="1", latitude="33.5377206", longitude="-7.6808936",
                   verification_basis="official_branch_marker", official_host="retailer.example",
                   source_url="https://retailer.example/stores", source_map_url="https://www.google.com/maps/place/Branch/!3d33.5377206!4d-7.6808936",
                   evidence_path="data/raw/official/locator.html", evidence_sha256=sha256(evidence.read_bytes()).hexdigest())
        return evidence, row

    def test_map_viewport_and_changed_evidence_cannot_verify_location(self):
        for defect in ["viewport", "changed_bytes"]:
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                evidence, row = self.store_fixture(root)
                if defect == "viewport":
                    row["source_map_url"] = "https://www.google.com/maps/@33.5377206,-7.6808936,12z"
                else:
                    evidence.write_text("changed evidence", encoding="utf-8")
                write_csv(root / "data/processed/verified_store_locations.csv", [row])
                with self.assertRaises(ValueError):
                    load_verified_stores(root)

    def test_official_place_marker_round_trips_exactly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, row = self.store_fixture(root)
            write_csv(root / "data/processed/verified_store_locations.csv", [row])
            self.assertEqual(load_verified_stores(root)[0]["latitude"], 33.5377206)

    def test_frozen_verified_evidence_accepts_clean_deployment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence, row = self.store_fixture(root)
            evidence.unlink()
            write_csv(root / "data/processed/verified_store_locations.csv", [row])
            frozen = {"stores": {row["store_id"]: {
                "evidence_path": row["evidence_path"],
                "evidence_sha256": row["evidence_sha256"],
                "source_url": row["source_url"],
            }}}
            (root / "data/processed/verified_store_frozen.json").write_text(json.dumps(frozen), encoding="utf-8")
            self.assertEqual(len(load_verified_stores(root)), 1)
            # A changed CSV hash must not be trusted from the frozen record.
            row["evidence_sha256"] = "0" * 64
            write_csv(root / "data/processed/verified_store_locations.csv", [row])
            with self.assertRaises(ValueError):
                load_verified_stores(root)

class CatalogSnapshotTests(unittest.TestCase):
    def write_snapshot(self, root, snapshot="smart17", rows=None, db_bytes=b"smart-fixture", *,
                       input_db=None, digest=None, omit_summary=False, omit_db=False):
        rows = rows or [listing("a", "one", prepared_category="air_fryer")]
        paths = catalog_snapshot_paths(root, snapshot)
        paths["db"].parent.mkdir(parents=True, exist_ok=True)
        paths["catalog_dir"].mkdir(parents=True, exist_ok=True)
        write_csv(paths["scoped_listings"],
                  [dict(row, scope_status="in_scope", source_type="retailer") for row in rows])
        write_csv(paths["primary_offer_listings"], rows)
        if not omit_db:
            paths["db"].write_bytes(db_bytes)
        if not omit_summary:
            summary = {"input_db": input_db or f"data/processed/{paths['db_filename']}",
                       "input_db_sha256_after": digest or sha256(db_bytes).hexdigest(),
                       "counts": {"accepted": len(rows), "raw": len(rows)}}
            paths["summary"].write_text(json.dumps(summary), encoding="utf-8")
        return paths

    def write_snapshot_db(self, root, snapshot, rows):
        paths = self.write_snapshot(root, snapshot, rows, omit_summary=True, omit_db=True)
        with closing(sqlite3.connect(paths["db"])) as con, con:
            con.execute("CREATE TABLE retailers (retailer_id TEXT, source_type TEXT)")
            con.execute("CREATE TABLE listings (listing_id TEXT, retailer_id TEXT, product_url TEXT,"
                        " raw_title TEXT, raw_model TEXT, canonical_product_id TEXT)")
            con.execute("CREATE TABLE price_observations (listing_id TEXT, observed_at_utc TEXT,"
                        " price_mad_cents INTEGER, availability_status TEXT, promotion_flag INTEGER,"
                        " parser_version TEXT, struck_price_mad_cents INTEGER, source_url TEXT,"
                        " raw_path TEXT, collected_at_utc TEXT, observation_id INTEGER)")
            for retailer in sorted({row["retailer_id"] for row in rows}):
                con.execute("INSERT INTO retailers VALUES (?, 'retailer')", (retailer,))
            for index, row in enumerate(rows, 1):
                con.execute("INSERT INTO listings VALUES (?,?,?,?,?,NULL)",
                            (row["listing_id"], row["retailer_id"], row["product_url"],
                             row["raw_title"], row["raw_model"]))
                con.execute("INSERT INTO price_observations VALUES (?,?,?,?,0,'clean',NULL,?,?,?,?)",
                            (row["listing_id"], row["observed_at_utc"], int(row["price_mad_cents"]),
                             row["availability_status"], row["product_url"], "", row["observed_at_utc"], index))
        summary = {"input_db": f"data/processed/{paths['db_filename']}",
                   "input_db_sha256_after": sha256(paths["db"].read_bytes()).hexdigest(),
                   "counts": {"accepted": len(rows), "raw": len(rows)}}
        paths["summary"].write_text(json.dumps(summary), encoding="utf-8")
        return paths

    def test_default_is_run13_env_opt_in_and_unknown_snapshot_refused(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_catalog_snapshot(), "run13")
            paths = catalog_snapshot_paths(Path("root"))
            self.assertEqual(paths["db"].name, "catalog_expanded_run13.sqlite")
            self.assertEqual(paths["catalog_dir"].name, "run13_catalog")
        with mock.patch.dict(os.environ, {"APPLIANCE_CATALOG_SNAPSHOT": " smart17 "}):
            self.assertEqual(resolve_catalog_snapshot(), "smart17")
            paths = catalog_snapshot_paths(Path("root"))
            self.assertEqual(paths["db"].name, "catalog_smart17.sqlite")
            self.assertEqual(paths["catalog_dir"].name, "smart17_catalog")
        with mock.patch.dict(os.environ, {"APPLIANCE_CATALOG_SNAPSHOT": "smart16"}):
            self.assertEqual(catalog_snapshot_paths(Path("root"))["db"].name, "catalog_smart16.sqlite")
        for bad in ("smart18", "run15", "smart17_catalog"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                resolve_catalog_snapshot(bad)

    def test_run14_requires_matching_export_and_preserves_unknown_identities(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = [listing("a", "one", prepared_category="oven")]
            paths = self.write_snapshot(root, snapshot="run14", rows=rows)
            catalog = load_catalog(root, snapshot="run14")
            self.assertEqual(catalog["snapshot_label"], "run14")
            self.assertEqual(catalog["counts"]["confirmed_products"], 0)
            paths["db"].write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Stale export"):
                load_catalog(root, snapshot="run14")

    def test_smart17_loads_expanded_category_and_keeps_matches_provisional(self):
        from appliance_compare.presentation import CATEGORY_NAMES
        from appliance_compare.storefront import illustration
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = [listing("a", "one", prepared_category="air_fryer"),
                    listing("b", "two", prepared_category="air_fryer", price_mad_cents="99000")]
            self.write_snapshot(root, rows=rows)
            self.assertFalse((root / "data/processed/run13_catalog/scoped_listings.csv").exists())
            catalog = load_catalog(root, snapshot="smart17")
            self.assertEqual(catalog["snapshot_label"], "smart17")
            self.assertEqual(catalog["counts"]["confirmed_products"], 0)
            matches, _ = comparable_offers(rows[0], catalog)
            self.assertEqual(matches[1]["match_status"], "Provisional — not confirmed")
        for category in ("refrigerator", "washing_machine", "dishwasher", "oven", "air_fryer",
                         "coffee_machine", "vacuum_cleaner", "microwave", "blender", "iron",
                         "cooktop", "air_conditioner", "freezer"):
            self.assertIn(category, CATEGORY_NAMES)
            svg = illustration(category)
            self.assertIn("data:image/svg+xml;base64,", svg)
            self.assertIn(chr(60) + "svg", base64.b64decode(svg.split(",", 1)[1]).decode("utf-8"))

    def test_smart_refuses_missing_wrong_and_stale_exports(self):
        defects = ["missing_summary", "missing_db", "wrong_db", "stale_hash", "stale_counts"]
        for defect in defects:
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                kwargs = {}
                if defect == "missing_summary":
                    kwargs["omit_summary"] = True
                elif defect == "missing_db":
                    kwargs["omit_db"] = True
                elif defect == "wrong_db":
                    kwargs["input_db"] = "data/processed/catalog_smart16.sqlite"
                elif defect == "stale_hash":
                    kwargs["digest"] = sha256(b"changed-after-export").hexdigest()
                paths = self.write_snapshot(root, **kwargs)
                if defect == "stale_counts":
                    summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
                    summary["counts"]["accepted"] = 99
                    paths["summary"].write_text(json.dumps(summary), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_catalog(root, snapshot="smart17")

    def test_run13_rejects_expanded_only_category(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            InputValidationTests().write_catalog(
                root, listing("a", "one", prepared_category="air_fryer"))
            with self.assertRaises(ValueError):
                load_catalog(root)

    def test_smart_annotations_validated_against_matched_db_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = [listing("a", "one", prepared_category="air_fryer"),
                    listing("b", "two", prepared_category="air_fryer", price_mad_cents="99000")]
            self.write_snapshot_db(root, "smart17", rows)
            fields = ["listing_id_a", "listing_id_b", "label", "variant_mismatch", "canonical_group_id",
                      "reviewer", "review_status", "confirmation_basis", "reviewed_at_utc"]
            def annotations(second):
                path = root / "annotations.csv"
                write_csv(path, [dict(zip(fields, ("a", second, "1", "0", "g1", "Reviewer One",
                        "confirmed", "independent_human_review", "2026-12-12T10:00:00Z")))])
                return path
            catalog = load_catalog(root, annotations("b"), snapshot="smart17")
            self.assertEqual(catalog["counts"]["confirmed_products"], 1)
            matches, _ = comparable_offers(rows[0], catalog)
            self.assertEqual(matches[1]["match_status"], "Human-confirmed declaration")
            with self.assertRaises(ValueError):
                load_catalog(root, annotations("run13-only"), snapshot="smart17")

    def test_listing_history_never_mixes_snapshots(self):
        def history_db(path, first_price, second_price):
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("CREATE TABLE price_observations (listing_id, observed_at_utc, price_mad_cents,"
                            " availability_status, promotion_flag, parser_version)")
                con.executemany("INSERT INTO price_observations VALUES (?, ?, ?, 'available', 0, 'clean')",
                                [("a", "2026-11-29T12:00Z", first_price), ("a", "2026-12-04T12:00Z", second_price)])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            processed = root / "data/processed"
            history_db(processed / "catalog_expanded_run13.sqlite", 100, 70)
            history_db(processed / "catalog_smart17.sqlite", 555, 444)
            selected = listing("a", "one")
            self.assertEqual(listing_history(root, selected, snapshot="smart17"),
                             [("2026-11-29", 555), ("2026-12-04", 444)])
            self.assertEqual(listing_history(root, selected, snapshot="smart16"), [])
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(listing_history(root, selected),
                                 [("2026-11-29", 100), ("2026-12-04", 70)])

    def test_packaging_stages_exactly_one_matched_snapshot(self):
        import importlib.util
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("package_app", root / "scripts/package_app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        smart = module.snapshot_files("smart17")
        self.assertIn("data/processed/catalog_smart17.sqlite", smart)
        self.assertIn("appliance_compare/matching_evaluation.py", module.BASE_FILES)
        self.assertIn("data/processed/training_rule_based_535_v1/models/matcher_pipeline.joblib", module.BASE_FILES)
        self.assertIn("data/processed/training_rule_based_535_v1/models/model_manifest.json", module.BASE_FILES)
        self.assertIn("data/processed/training_rule_based_535_v1/report.json", module.BASE_FILES)
        self.assertIn("data/processed/smart17_catalog/summary.json", smart)
        self.assertFalse(any("run13" in name or "smart16" in name for name in smart))
        refreshed = module.snapshot_files("run14")
        self.assertIn("data/processed/run14_catalog/summary.json", refreshed)
        self.assertIn("data/processed/catalog_expanded_run14.sqlite", refreshed)
        legacy = module.snapshot_files("run13")
        self.assertEqual(legacy, ("data/processed/catalog_expanded_run13.sqlite",
                                  "data/processed/run13_catalog/primary_offer_listings.csv",
                                  "data/processed/run13_catalog/scoped_listings.csv"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(module.resolve_snapshot(), "run14")


class PromotionDepthTests(unittest.TestCase):
    def test_present_at_least_10pct_shows_badge_text_without_prediction_claim(self):
        row = listing("a", "one", price_mad_cents="90000", struck_price_mad_cents="100000")
        depth = promotion_depth_display(row)
        self.assertTrue(depth["present"])
        self.assertTrue(depth["badge"])  # exact boundary: 90000*10 == 100000*9
        self.assertAlmostEqual(depth["discount_pct"], 10.0)
        self.assertIn("Prix barré affiché par l'enseigne : 1000.00 MAD", depth["text"])
        self.assertIn("prix actuel : 900.00 MAD", depth["text"])
        self.assertIn("relevé le 2026-12-04", depth["text"])
        self.assertIn("ne prédit pas une baisse future", depth["text"])
        self.assertEqual(offer_table([row])[0]["Promotion vs prix barré"], "−10.0 %")

    def test_present_below_10pct_has_no_badge(self):
        row = listing("a", "one", price_mad_cents="95000", struck_price_mad_cents="100000")
        depth = promotion_depth_display(row)
        self.assertTrue(depth["present"])
        self.assertFalse(depth["badge"])

    def test_absent_or_invalid_struck_is_not_measurable_never_zero_discount(self):
        for changes in ({}, {"struck_price_mad_cents": ""}, {"struck_price_mad_cents": "1000"},
                        {"struck_price_mad_cents": "123450"}, {"price_mad_cents": ""}):
            with self.subTest(changes=changes):
                row = listing("a", "one", **changes)
                depth = promotion_depth_display(row)
                self.assertFalse(depth["present"])
                self.assertIsNone(depth["discount_pct"])
                self.assertIn("ne signifie pas sans promotion", depth["text"])
                self.assertEqual(offer_table([row])[0]["Promotion vs prix barré"], "Non mesurable")

class MarketPositionDisplayTests(unittest.TestCase):
    def test_non_calculable_when_no_position(self):
        for position in (None, {}, {"gap_pct": None}):
            with self.subTest(position=position):
                display = market_position_display(position)
                self.assertFalse(display["available"])
                self.assertIsNone(display["gap_pct"])
                self.assertEqual(display["text"], "Non calculable")

    def test_descriptive_gap_never_a_probability(self):
        display = market_position_display({"gap_pct": 12.34, "competitor_count": 3,
                                           "baseline_date": "2026-12-12"})
        self.assertTrue(display["available"])
        self.assertAlmostEqual(display["gap_pct"], 12.34)
        self.assertIn("+12.3 %", display["text"])
        self.assertIn("3 concurrent", display["text"])
        self.assertIn("pas une prédiction", display["text"])
        self.assertNotIn("Probabilité", display["text"])

    def test_missing_listing_is_non_calculable_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(market_position(Path(tmp), "no-such-listing"))


class ShopperTests(unittest.TestCase):
    def test_only_compatible_declarations_combine_prices(self):
        a, b = listing("a", "one"), listing("b", "two", price_mad_cents="99000")
        missing = listing("c", "three", price_mad_cents="", usable_available_offer="0")
        catalog = {"offers": [a, b, missing], "confirmed_memberships": {}}
        self.assertEqual(format_price(123450), "1 234,50 MAD")
        self.assertEqual(format_price(123450, "DH"), "1 234,50 MAD")
        self.assertEqual(format_price(0), "Prix indisponible")
        self.assertEqual([c["retailer_count"] for c in catalog_cards(catalog, {})], [1, 1])
        catalog["confirmed_memberships"] = {"a": "g", "b": "g"}
        cards = catalog_cards(catalog, {"available_only": False, "sort": "Prix décroissant"})
        self.assertEqual([(c["selected"]["listing_id"], c["retailer_count"]) for c in cards], [("b", 2), ("c", 0)])
        self.assertEqual(catalog_cards(catalog, {"bounds": (990, 990)})[0]["members"], [b])
        b["prepared_capacity"] = "10"
        self.assertFalse(catalog_cards(catalog, {"min_retailers": 2}))
        self.assertEqual(len(catalog_cards(catalog, {})), 2)
        b.update(prepared_capacity="9", retailer_id="one")
        self.assertEqual(len(catalog_cards(catalog, {})), 2)

    def test_preview_excludes_confirmed_unavailable_and_conflicting_prices(self):
        rows = [listing("a", "one"), listing("b", "two"), listing("c", "three", price_mad_cents="90000"),
                listing("d", "four", capacity="10"), listing("e", "five", availability_status="unavailable",
                                                            usable_available_offer="0", price_mad_cents="")]
        catalog = {"offers": rows, "confirmed_memberships": {"a": "g", "b": "g"}}
        previews = provisional_prices(catalog)
        self.assertEqual([r["listing_id"] for r in previews["a"]], ["c"])
        self.assertNotIn("d", previews)
        self.assertNotIn("e", previews)
        card, = catalog_cards(catalog, {"min_retailers": 2})
        self.assertEqual(card["retailer_count"], 2)
        self.assertEqual(card["selected"]["price_mad_cents"], "123450")

    def test_search_does_not_bridge_conflicting_variants_or_leak_filtered_prices(self):
        rows = [listing("a", "one", capacity="", price_mad_cents="90000"),
                listing("b", "two"), listing("c", "three", capacity="10", price_mad_cents="180000")]
        catalog = {"offers": rows, "confirmed_memberships": {}}
        catalog["provisional_prices"] = provisional_prices(catalog)
        results = search_results(catalog, {})
        self.assertEqual([c["retailer_count"] for c in results], [1, 1])
        self.assertEqual([r["listing_id"] for r in results[0]["possible"]], ["b"])
        self.assertEqual(results[1]["selected"], rows[2])
        filtered, = search_results(catalog, {"bounds": (None, 1000)})
        self.assertFalse(filtered["possible"])
        matches, excluded, _ = shopper_offers(rows[0], catalog)
        self.assertEqual([r["listing_id"] for r in matches], ["a", "b"])
        self.assertEqual([r["listing_id"] for r in excluded], ["c"])
        matches, excluded, hidden = shopper_offers(rows[0], catalog, {"bounds": (None, 1000)})
        self.assertTrue(hidden)
        self.assertEqual([r["listing_id"] for r in matches], ["a"])
        self.assertFalse(excluded)
        rows.insert(1, listing("d", "four", capacity="10", price_mad_cents="",
                               availability_status="unavailable", usable_available_offer="0"))
        matches, _, _ = shopper_offers(rows[0], catalog)
        self.assertEqual([r["listing_id"] for r in matches], ["a", "b"])

    def test_retailer_filter_keeps_automatic_price_comparison_separate_from_leads(self):
        from streamlit.testing.v1 import AppTest

        rows = [listing("a", "one"), listing("b", "two", price_mad_cents="99000"),
                listing("c", "three", price_mad_cents="105000"), listing("d", "four", price_mad_cents="80000")]
        catalog = {"offers": rows, "confirmed_memberships": {"a": "g", "b": "g", "c": "g"}}
        app = AppTest.from_string(f"""
from app import facets, prepare_shopping, provisional_prices, show_products
catalog = {catalog!r}
catalog['facets'] = facets(catalog)
catalog['provisional_prices'] = provisional_prices(catalog)
prepare_shopping(catalog)
show_products(catalog)
""").run()
        app.selectbox(key="search_min_retailers").set_value(3).run()
        prices = "".join(el.proto.body for el in app.get("html"))
        self.assertIn("244,50 MAD", prices)
        self.assertLess(prices.index("990 MAD"), prices.index("1 050 MAD"))
        self.assertLess(prices.index("1 050 MAD"), prices.index("1 234,50 MAD"))
        self.assertNotIn("800 MAD", prices)

    def test_latest_clean_daily_check_before_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "data/processed/catalog_expanded_run13.sqlite"
            db.parent.mkdir(parents=True)
            with closing(sqlite3.connect(db)) as con, con:
                con.execute("CREATE TABLE price_observations (listing_id, observed_at_utc, price_mad_cents, "
                            "availability_status, promotion_flag, parser_version)")
                con.executemany("INSERT INTO price_observations VALUES (?,?,?,?,0,?)", [
                    ("a", "2026-11-29T12:00Z", 100, "available", "clean"),
                    ("a", "2026-11-30T12:00Z", 90, "available", "electromall_v1"),
                    ("a", "2026-12-01T12:00Z", 80, "available", "clean"),
                    ("a", "2026-12-01T14:00Z", None, "unavailable", "clean"),
                    ("a", "2026-12-03T12:00Z", 50, "available", None),
                    ("b", "2026-12-03T13:00Z", 60, "available", "clean"),
                    ("a", "2026-12-04T12:00Z", 70, "available", "clean"),
                    ("a", "2026-12-04T13:00Z", 20, "available", "clean")])
            self.assertEqual(listing_history(root, listing("a", "one")), [("2026-11-29", 100), ("2026-12-04", 70)])

    def test_invalid_demo_cutoff_is_rejected_before_reading_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "data/processed/external15"
            folder.mkdir(parents=True)
            report = json.loads((Path(__file__).resolve().parents[1] / "data/processed/external15/report.json").read_text())
            for cutoff in (-0.01, 1.01, True, "0.25"):
                with self.subTest(cutoff=cutoff):
                    (folder / "report.json").write_text(json.dumps(dict(report, selected_threshold=cutoff)))
                    with self.assertRaisesRegex(ValueError, "Invalid replay target"):
                        load_replay(root)

    def test_replay_inconsistency_and_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                load_replay(Path(tmp))
        cases, panel, _ = load_replay(Path(__file__).resolve().parents[1])
        case = cases.iloc[0].copy()
        case.min_future_cents += 1
        with self.assertRaises(ValueError):
            replay_window(panel, case)

    def test_replay_currency_is_mad_only(self):
        import pandas as pd
        from appliance_compare.laboratory import _mad_cents

        self.assertEqual(_mad_cents(10000, "MAD"), 10000)
        prices = pd.Series([200, None, 10000])
        converted = _mad_cents(prices, "MAD")
        self.assertEqual(converted.iloc[0], 200)
        self.assertTrue(pd.isna(converted.iloc[1]))
        self.assertEqual(converted.iloc[2], 10000)
        with self.assertRaises(ValueError):
            _mad_cents(10000, "EUR")

    def test_live_replay_ignores_future_and_archived_probability(self):
        from appliance_compare.app_data import score_replay_v5
        root = Path(__file__).resolve().parents[1]
        cases, panel, _ = load_replay(root)
        row = cases.loc[cases.day >= "2026-03-22"].iloc[-1].copy()
        series = panel.loc[(panel.country == row.country) & (panel.product_id == row.product_id)
                           & (panel.currency == row.currency)].copy()
        probability, cutoff = score_replay_v5(root, series, row)
        self.assertTrue(0 <= probability <= 1)
        self.assertAlmostEqual(cutoff, 0.20)
        row["probability"] = -1
        row["min_future_cents"] = 1
        series.loc[series.day > row.day, "price_cents"] = 1
        self.assertAlmostEqual(score_replay_v5(root, series, row)[0], probability)
        with self.assertRaises(ValueError):
            score_replay_v5(root, series.loc[series.day == row.day], row)

    def test_map_quotes_exclude_ambiguous_stores_and_never_rank_provisional_prices(self):
        from appliance_compare.branches import _map_quotes

        stores = [dict(store_id="a", retailer_name="Electromall.ma"),
                  dict(store_id="b", retailer_name="Showroom", retailer_id="switch_electro"),
                  dict(store_id="c", retailer_name="Electroplus")]
        rows = [listing("a", "electromall"), listing("b", "switch_electro", price_mad_cents="90000"),
                listing("c", "electroplus", price_mad_cents="", availability_status="unavailable",
                        usable_available_offer="0")]
        catalog = {"offers": rows, "confirmed_memberships": {}}
        offers, _, _ = shopper_offers(rows[0], catalog)
        quotes = _map_quotes(stores, offers)
        self.assertIn("1 234,50 MAD", quotes["a"][2])
        self.assertNotIn("Meilleur prix", quotes["a"][2])
        self.assertIn("900 MAD", quotes["b"][2])
        self.assertIn("Offre similaire", quotes["b"][2])
        self.assertIn("Indisponible au relevé", quotes["c"][2])
        self.assertNotIn("b", _map_quotes(stores, offers + [dict(offers[1], listing_id="other")]))
        catalog["confirmed_memberships"] = {"a": "g", "b": "g"}
        offers, _, _ = shopper_offers(rows[0], catalog)
        self.assertIn("Meilleur prix observé", _map_quotes(stores, offers)["b"][2])

    def test_missing_map_evidence_never_renders_directions(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence, row = InputValidationTests().store_fixture(root)
            write_csv(root / "data/processed/verified_store_locations.csv", [row])
            evidence.unlink()
            app = AppTest.from_string(f"from appliance_compare.branches import show_stores\n"
                                      f"from pathlib import Path\nshow_stores(Path({tmp!r}))")
            app.run(timeout=30)
            self.assertIn("Aucun magasin à afficher.", [m.value for m in app.info])
            self.assertFalse(app.get("component_instance"))
            self.assertFalse(app.get("link_button"))

    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "1"})
    def test_challenge_reveals_only_current_round(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
        app.radio(key="nav").set_value("Prédictions").run()
        app.radio(key="mode").set_value("Testez votre intuition").run()
        product = app.selectbox(key="market_product")
        product.set_value(("Maroc", "3369165710", "MAD")).run()
        self.assertEqual(len([m for m in app.metric if m.value.endswith("MAD")]), 2)
        self.assertTrue(any(m.label == "Précision au seuil" for m in app.metric))
        chart = json.loads(app.get("plotly_chart")[0].proto.spec)
        self.assertEqual(chart["layout"]["yaxis"]["title"]["text"], "Prix (MAD)")
        self.assertEqual(len(chart["data"]), 1)
        self.assertEqual(chart["data"][0]["x"][-1][:10], "2026-02-26")
        self.assertNotIn("reveal_next_day", [b.key for b in app.button])
        app.button(key="drop").click().run()
        self.assertTrue(app.metric[-1].value.endswith("%"))
        self.assertFalse(app.success)
        self.assertEqual(str(app.selectbox(key="forecast_day").value)[:10], "2026-02-26")
        app.button(key="reveal_next_day").click().run()
        chart = json.loads(app.get("plotly_chart")[0].proto.spec)
        self.assertEqual(len(chart["data"]), 2)
        self.assertEqual(chart["data"][1]["x"][-1][:10], "2026-02-27")
        self.assertFalse(any("Minimum le" in m.value for m in app.markdown))
        app.button(key="reveal_next_day").click().run()
        chart = json.loads(app.get("plotly_chart")[0].proto.spec)
        self.assertEqual(chart["data"][1]["x"][-1][:10], "2026-02-28")
        self.assertEqual(str(app.selectbox(key="forecast_day").value)[:10], "2026-02-26")
        app.button(key="reveal").click().run()
        self.assertTrue(app.success or app.warning)
        app.selectbox(key="market_product").set_value(("Maroc", "3405094270", "MAD")).run()
        self.assertEqual(len([m for m in app.metric if m.value.endswith("MAD")]), 2)
        self.assertTrue(any(m.label == "Précision au seuil" for m in app.metric))
        self.assertFalse(app.success)
        self.assertNotIn("reveal_next_day", [b.key for b in app.button])
        self.assertFalse(any("Minimum le" in m.value for m in app.markdown))
        app.button(key="drop").click().run()
        self.assertTrue(app.metric[-1].value.endswith("%"))
        app.button(key="reveal").click().run()
        self.assertTrue(any("Minimum le" in m.value for m in app.markdown))

    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "1"})
    def test_explorer_progressive_reveal_hides_verdict_until_reveal(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
        app.radio(key="nav").set_value("Prédictions").run()
        app.selectbox(key="market_product").set_value(("Maroc", "3369165710", "MAD")).run()
        forecast_day = str(app.selectbox(key="forecast_day").value)[:10]
        self.assertEqual(forecast_day, "2026-02-26")
        app.button(key="reveal_next_day").click().run()
        chart = json.loads(app.get("plotly_chart")[0].proto.spec)
        self.assertEqual(len(chart["data"]), 2)
        self.assertEqual(chart["data"][1]["x"][-1][:10], "2026-02-27")
        self.assertFalse(any("Minimum le" in m.value for m in app.markdown))
        self.assertEqual(str(app.selectbox(key="forecast_day").value)[:10], "2026-02-26")
        app.button(key="reveal").click().run()
        self.assertTrue(any("Minimum le" in m.value for m in app.markdown))
        self.assertFalse(any("reste masqué" in c.value or "restent masqués" in c.value for c in app.caption))
        self.assertFalse(any("/ 15 jours visibles" in c.value for c in app.caption))

    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "1"})
    def test_deck_progression_locks_forecast_date(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
        app.radio(key="nav").set_value("Prédictions").run()
        app.radio(key="mode").set_value("Défi en cinq manches").run()
        self.assertFalse({"lab_prev_day", "lab_next_day", "reveal_next_day"} & {b.key for b in app.button})
        forecast_caption = next(c.value for c in app.caption if "prévision du" in c.value)
        app.button(key="drop").click().run()
        app.button(key="reveal_next_day").click().run()
        self.assertIn(forecast_caption, [c.value for c in app.caption])
        self.assertFalse(app.success)
        self.assertFalse(any(' : incorrect' in w.value for w in app.warning))
        self.assertFalse(any("Minimum le" in m.value for m in app.markdown))
        app.button(key="reveal").click().run()
        self.assertTrue(app.success or any(' : incorrect' in w.value for w in app.warning))
        self.assertTrue(app.button(key="lab_next_round"))
        app.button(key="lab_next_round").click().run()
        self.assertNotIn("reveal_next_day", [b.key for b in app.button])
        self.assertFalse(app.success)
        self.assertFalse(any("Minimum le" in m.value for m in app.markdown))


class AppSurfaceTests(unittest.TestCase):
    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "0", "APPLIANCE_CATALOG_SNAPSHOT": "run13"})
    def test_shopper_sees_prices_and_history_without_research_diagnostics(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
        app.query_params["mode"] = "explorer"
        app.run()
        self.assertEqual(app.radio(key="nav").options, ["Accueil", "Catalogue", "Comparateur", "Prévisions", "Magasins", "Favoris"])
        app.button(key="quick_SMS46NI20V").click().run()
        app.button(key="open_results_em_14939cc23414").click().run()
        text = "\n".join(el.value for el in (*app.markdown, *app.caption, *app.warning))
        self.assertNotIn("Historique insuffisant", text)
        self.assertNotIn("Quand acheter ?", [h.value for h in app.header])
        self.assertIn("Même prix aux 2 relevés", text)
        self.assertNotIn("show_experiments", [c.key for c in app.checkbox])
        self.assertFalse(app.exception)
        self.assertTrue(app.get("link_button"))

    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "0", "APPLIANCE_CATALOG_SNAPSHOT": "run13"})
    def test_home_project_path_routes_to_all_feature_pages(self):
        from streamlit.testing.v1 import AppTest

        root = Path(__file__).resolve().parents[1]
        app = AppTest.from_file(str(root / "app.py"), default_timeout=30).run()
        visible = "\n".join([el.proto.body for el in app.get("html")] +
                             [el.value for el in (*app.header, *app.markdown, *app.caption)])
        self.assertIn("Offre à la une", visible)
        self.assertIn("Explorer par catégorie", visible)
        self.assertNotIn("Parcours du projet", visible)

        for page in ("Produits", "Comparateur", "Magasins", "Prévisions"):
            app.radio(key="nav").set_value(page).run()
            self.assertEqual(app.radio(key="nav").value, page)
            self.assertFalse(app.exception)
        self.assertFalse(app.exception)
        self.assertEqual(len([m for m in app.metric if m.value.endswith(" MAD")]), 2)
        self.assertTrue(any("Prix en MAD" in c.value for c in app.caption))

    def test_replacement_search_releases_inferred_facets_but_keeps_manual_budget(self):
        from streamlit.testing.v1 import AppTest

        rows = [listing("bosch", "one", reference="SMS46NI20V", normalized_brand="bosch"),
                listing("samsung", "two", reference="WW70T3010BS", normalized_brand="samsung")]
        catalog = {"offers": rows, "confirmed_memberships": {}}
        app = AppTest.from_string(f"""
from app import facets, prepare_shopping, provisional_prices, show_products
catalog = {catalog!r}
catalog['facets'] = facets(catalog)
catalog['provisional_prices'] = provisional_prices(catalog)
prepare_shopping(catalog)
show_products(catalog)
""").run()
        app.number_input(key="min_dh").set_value(1000.0).run()
        app.text_input(key="search_query").set_value("Samsung").run()
        self.assertEqual(app.text_input(key="search_query").value, "Samsung")
        self.assertEqual([b.key for b in app.button if (b.key or "").startswith("open_results_")],
                         ["open_results_samsung"])
        app.text_input(key="search_query").set_value("SMS46NI20V").run()
        self.assertEqual([b.key for b in app.button if (b.key or "").startswith("open_results_")],
                         ["open_results_bosch"])
        self.assertEqual(app.number_input(key="min_dh").value, 1000.0)
        self.assertEqual(app.selectbox(key="search_brand").value, "")
        app.text_input(key="search_query").set_value("").run()
        self.assertEqual(len([b for b in app.button if (b.key or "").startswith("open_results_")]), 2)

    def test_listing_price_stats_display_formatting(self):
        self.assertFalse(listing_price_stats_display(None)["available"])
        stats = {"n_days": 4, "first_date": "2026-12-01", "last_date": "2026-12-04",
                 "current_cents": 449900, "min_cents": 409900, "min_date": "2026-12-03",
                 "max_cents": 449900, "pct_vs_min": 9.76,
                 "last_change_date": "2026-12-04", "last_change_pct": -1.2,
                 "last_drop_date": "2026-12-04", "last_drop_pct": -1.2}
        display = listing_price_stats_display(stats)
        self.assertTrue(display["available"])
        self.assertIn("4 499 MAD", display["text"])
        self.assertIn("+9.8 %", display["text"])
        self.assertIn("Dernier changement le 2026-12-04 (-1.2 %)", display["text"])
        self.assertIn("pas une prédiction", display["text"])
        self.assertNotIn("Probabilité", display["text"])

    @mock.patch.dict(os.environ, {"APPLIANCE_RESEARCH_UI": "1", "APPLIANCE_CATALOG_SNAPSHOT": "run13"})
    def test_search_and_exploratory_prediction_on_real_read_only_snapshot(self):
        root = Path(__file__).resolve().parents[1]
        # Descriptive stats replace the disabled predictor (2026-12-15): the
        # quarantined next-check dataset has a single genuine positive, so no
        # honest classifier can train yet. Stats must stay factual.
        stats = listing_price_stats(root, {"listing_id": "seed_9905862fcbd72dba7ee2",
                                           "observed_at_utc": "2099-01-01T00:00:00Z"})
        self.assertIsNotNone(stats)
        self.assertGreaterEqual(stats["n_days"], 1)
        display = listing_price_stats_display(stats)
        self.assertTrue(display["available"])
        self.assertIn("pas une prédiction", display["text"])
        self.assertNotIn("Probabilité", display["text"])
        self.assertIsNone(listing_price_stats(root, {"listing_id": "no-such-listing-xyz",
                                                     "observed_at_utc": "2099-01-01T00:00:00Z"}))
        from streamlit.testing.v1 import AppTest

        def visible():
            return "\n".join([el.proto.body for el in app.get("html")] +
                             [el.value for el in (*app.caption, *app.warning, *app.markdown, *app.info)])

        app = AppTest.from_file(str(root / "app.py"), default_timeout=30).run()
        self.assertFalse(app.metric)
        app.text_input(key="home_query").set_value("no-such-appliance-xyz-900")
        next(b for b in app.button if b.label == "Rechercher").click().run()
        self.assertFalse([b for b in app.button if (b.key or "").startswith("open_results_")])
        self.assertTrue(app.button(key="reset"))
        app.button(key="reset").click().run()
        self.assertEqual(app.text_input(key="search_query").value, "")
        app.text_input(key="search_query").set_value("SMS46NI20V").run()
        self.assertIn("BOSCH", visible().upper())
        for text in ("4 499 MAD", "5 599 MAD", "Electromall", "SWITCH Electro"):
            self.assertIn(text, visible())
        self.assertEqual([b.key for b in app.button if (b.key or "").startswith("open_results_")],
                         ["open_results_em_14939cc23414"])
        self.assertNotIn("Meilleur prix observé", visible())
        self.assertNotIn("Écart entre les offres", visible())
        app.button(key="open_results_em_14939cc23414").click().run()
        self.assertFalse(app.exception)
        app.query_params.clear()
        app.run()
        self.assertEqual(app.text_input(key="search_query").value, "SMS46NI20V")
        self.assertNotIn("fiche", app.query_params)
        app.query_params["fiche"] = "em_14939cc23414"
        app.run()
        self.assertTrue(app.button(key="back"))
        for text in ("4 499 MAD", "5 599 MAD", "04/12/2026 UTC", "Offre similaire", "Prix indisponible",
                     "Indisponible au relevé", "prix barré"):
            self.assertIn(text, visible())
        self.assertFalse(app.metric)
        self.assertNotIn("Écart entre les offres", visible())
        app.button(key="choose_sw_6c12d88b1b0f").click().run()
        self.assertIn("Prix relevés chez SWITCH Electro", [e.label for e in app.expander])
        app.button(key="choose_em_14939cc23414").click().run()
        app.checkbox(key="show_provisional_offers").set_value(False).run()
        self.assertIn("4 499 MAD", visible())
        for text in ("5 599 MAD", "Meilleur prix observé", "Écart entre les offres"):
            self.assertNotIn(text, visible())
        self.assertNotIn("choose_sw_6c12d88b1b0f", [b.key for b in app.button])
        app.button(key="nearby").click().run()
        self.assertIn("En ligne : 4 499 MAD", visible())
        self.assertNotIn("5 599 MAD", visible())
        self.assertNotIn("Meilleur prix observé", visible())
        app.button(key="map_back").click().run()
        self.assertIn("Prix relevés chez Electromall", [e.label for e in app.expander])
        self.assertNotIn("5 599 MAD", visible())
        app.button(key="back").click().run()
        self.assertEqual(app.text_input(key="search_query").value, "SMS46NI20V")
        app.radio(key="nav").set_value("Accueil").run()
        app.button(key="open_recent_em_14939cc23414").click().run()
        self.assertIn("4 499 MAD", visible())
        self.assertIn("5 599 MAD", visible())
        self.assertTrue(app.get("link_button"))
        app.radio(key="nav").set_value("Méthodologie").run()
        self.assertFalse(app.exception)
        self.assertEqual([m.label for m in app.metric[:4]], ["Fiches dans le périmètre", "Offres disponibles avec prix",
                         "Groupes provisoires", "Produits déclarés par les réviseurs"])


if __name__ == "__main__":
    unittest.main()
