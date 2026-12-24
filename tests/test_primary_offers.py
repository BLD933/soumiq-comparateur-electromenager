"""Synthetic retained evidence exercises the public read-only exporter seam."""

import csv
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from appliance_compare.schema import initialize_database
from scripts.audit_matching import load_inputs
from scripts.export_primary_offers import export_primary_offers, main


@contextmanager
def database_connection(path):
    connection = sqlite3.connect(path)
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_closed(path):
    opened = []
    original_connect = sqlite3.connect

    def tracked_connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        opened.append(connection)
        return connection

    with patch("appliance_compare.schema.sqlite3.connect", tracked_connect):
        initialize_database(path)
    for connection in opened:
        connection.close()


STAMP = "2026-12-04T10:00:00Z"


class PrimaryOffersExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "catalog.sqlite"
        initialize_closed(self.database)
        with database_connection(self.database) as db:
            for retailer, host in (("electromall", "electromall.ma"), ("electroplus", "electroplus.ma")):
                db.execute("INSERT INTO retailers VALUES (?,?,?,?,?)",
                           (retailer, retailer, f"https://{host}/", "retailer", STAMP))

    def add_listing(self, identifier="washer", retailer="electromall", *,
                    title="Lave-linge LG F4V5VYP2T 9 kg blanc", state="available",
                    price=499900, tax=None, metadata_changes=None, query=""):
        host = {"electromall": "electromall.ma", "electroplus": "electroplus.ma"}[retailer]
        url = f"https://{host}/products/{identifier}{query}"
        offer = {"@type": "Offer", "price": "4999.00", "priceCurrency": "MAD"}
        if state != "unknown":
            offer["availability"] = "https://schema.org/" + ("OutOfStock" if state == "unavailable" else "InStock")
        if tax is not None:
            offer["valueAddedTaxIncluded"] = tax
        product = {"@type": "Product", "url": url, "name": title, "brand": {"name": "LG"},
                   "mpn": "F4V5VYP2T", "offers": offer}
        raw = self.root / f"{identifier}.html"
        raw.write_bytes((f'<h1>{title}</h1><script type="application/ld+json">'
                         + json.dumps(product) + "</script>").encode())
        metadata = dict(requested_url=url, response_url=url, status_code=200,
                        collected_at_utc=STAMP, sha256=sha256(raw.read_bytes()).hexdigest())
        metadata.update(metadata_changes or {})
        raw.with_suffix(".json").write_text(json.dumps(metadata), encoding="utf-8")
        with database_connection(self.database) as db:
            db.execute("""INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,
                       raw_title,raw_brand,raw_model,first_seen_at_utc,last_seen_at_utc)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                       (identifier, retailer, identifier, url, title, "LG", "F4V5VYP2T", STAMP, STAMP))
            db.execute("""INSERT INTO price_observations (observation_id,listing_id,observed_at_utc,
                       price_mad_cents,availability_status,source_url,raw_path,collected_at_utc,parser_version)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                       (identifier + "_o", identifier, STAMP, None if state == "unavailable" else price,
                        state, url, str(raw), STAMP, "primary_offer_v1"))
        return raw

    def export(self, directory="output", **kwargs):
        return export_primary_offers(self.database, self.root / directory, scope_decisions=None, **kwargs)

    def rows(self, filename, directory="output"):
        with (self.root / directory / filename).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_valid_offer_preserves_identity_schema_hashes_and_database(self):
        raw = self.add_listing()
        before = self.database.read_bytes()
        summary = self.export()
        row, = self.rows("primary_offer_listings.csv")
        self.assertEqual(row["price_mad_cents"], "499900")
        self.assertEqual(row["usable_available_offer"], "1")
        self.assertEqual(row["raw_model"], "F4V5VYP2T")
        self.assertEqual(row["latest_price_mad_cents"], "499900")
        self.assertEqual(row["evidence_sha256"], sha256(raw.read_bytes()).hexdigest())
        self.assertEqual(row["primary_offer_status"], "primary_parser_accepted")
        self.assertEqual(row["vat_treatment"], "not_independently_verified")
        self.assertEqual(summary["counts"]["accepted"], 1)
        self.assertEqual(summary["counts"]["usable"], 1)
        self.assertEqual(summary["input_db_sha256_before"], summary["input_db_sha256_after"])
        self.assertEqual(self.database.read_bytes(), before)
        _, eligible, _, _ = load_inputs(self.database, self.root / "output/scoped_listings.csv")
        self.assertEqual(set(eligible), {"washer"})

    def test_cooker_is_excluded_and_never_forms_candidates(self):
        self.add_listing("cooker", title="Cuisinière LG F4V5VYP2T 60 L")
        self.add_listing()
        summary = self.export()
        self.assertEqual(summary["counts"]["raw"], 2)
        self.assertEqual(summary["counts"]["scoped"], 1)
        self.assertEqual([r["listing_id"] for r in self.rows("primary_offer_listings.csv")], ["washer"])
        excluded = {r["listing_id"]: r for r in self.rows("scoped_listings.csv")}["cooker"]
        self.assertEqual(excluded["scope_status"], "excluded")
        self.assertEqual(self.rows("review_candidates.csv"), [])

    def test_explicit_ht_is_quarantined_with_context_not_silently_accepted(self):
        self.add_listing(tax=False)
        summary = self.export()
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])
        quality, = self.rows("primary_offer_quality.csv")
        self.assertIn("tax-exclusive", quality["quarantine_reason"])
        self.assertEqual(quality["listing_id"], "washer")
        self.assertEqual(quality["observation_id"], "washer_o")
        self.assertEqual(summary["counts"]["quarantine"], 1)
        _, eligible, _, _ = load_inputs(self.database, self.root / "output/scoped_listings.csv")
        self.assertEqual(eligible, {})

    def test_latest_failed_check_has_no_successful_observation_fallback(self):
        self.add_listing()
        with database_connection(self.database) as db:
            db.execute("""INSERT INTO price_observations (observation_id,listing_id,observed_at_utc,
                       availability_status,source_url,collected_at_utc,parser_version)
                       VALUES (?,?,?,?,?,?,?)""",
                       ("latest_failure", "washer", "2026-12-04T11:00:00Z", "collection_failed",
                        "https://electromall.ma/products/washer", "2026-12-04T11:00:00Z", "primary_offer_v1"))
        self.export()
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])
        quality, = self.rows("primary_offer_quality.csv")
        self.assertEqual(quality["observation_id"], "latest_failure")
        self.assertEqual(quality["latest_price_mad_cents"], "")
        self.assertEqual(quality["availability_status"], "collection_failed")
        self.assertIn("latest observation failed", quality["quarantine_reason"])

    def test_changed_raw_fingerprint_cannot_supply_an_offer(self):
        raw = self.add_listing()
        raw.write_bytes(raw.read_bytes() + b" changed")
        self.export()
        quality, = self.rows("primary_offer_quality.csv")
        self.assertIn("hash mismatch", quality["quarantine_reason"])
        self.assertEqual(quality["usable_available_offer"], "0")
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])

    def test_reparsed_primary_identity_must_match_listing(self):
        self.add_listing()
        with database_connection(self.database) as db:
            db.execute("UPDATE listings SET raw_model=? WHERE listing_id=?", ("OTHER-123", "washer"))
        self.export()
        quality, = self.rows("primary_offer_quality.csv")
        self.assertIn("raw_model disagrees", quality["quarantine_reason"])
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])

    def test_status_timestamp_url_and_price_must_match_retained_evidence(self):
        cases = (({"status_code": 403}, "HTTP status"),
                 ({"collected_at_utc": "2026-12-04T09:00:00Z"}, "timestamp"),
                 ({"response_url": "https://evil.example/washer"}, "off-host"),
                 ({"requested_url": "https://electromall.ma/products/washer?variant=2"}, "query"))
        for index, (changes, reason) in enumerate(cases):
            with self.subTest(reason=reason):
                identifier = "invalid" + str(index)
                self.add_listing(identifier, metadata_changes=changes)
        self.add_listing("wrongprice", price=400000)
        self.export()
        quality = {r["listing_id"]: r for r in self.rows("primary_offer_quality.csv")}
        for index, (_, reason) in enumerate(cases):
            self.assertIn(reason, quality["invalid" + str(index)]["quarantine_reason"])
        self.assertIn("price", quality["wrongprice"]["quarantine_reason"])
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])

    def test_unknown_and_unavailable_remain_explicit_not_usable(self):
        self.add_listing("unknown", state="unknown")
        self.add_listing("unavailable", state="unavailable")
        summary = self.export()
        rows = {r["listing_id"]: r for r in self.rows("primary_offer_listings.csv")}
        self.assertEqual(rows["unavailable"]["price_mad_cents"], "")
        self.assertEqual(rows["unknown"]["price_mad_cents"], "499900")
        self.assertTrue(all(r["usable_available_offer"] == "0" for r in rows.values()))
        self.assertEqual(summary["counts"]["unknown"], 1)
        self.assertEqual(summary["counts"]["unavailable"], 1)
        self.assertEqual(summary["counts"]["positive_priced"], 1)

    def test_relevant_reviewed_exclusion_survives_and_unrelated_ledger_rows_are_ignored(self):
        raw = self.add_listing()
        ledger = self.root / "decisions.csv"
        fields = ("listing_id", "raw_title", "product_url", "scope_status", "scope_reason", "reviewer",
                  "review_notes", "evidence_raw_path", "evidence_sha256", "evidence_observed_at_utc")
        with ledger.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            row = dict(listing_id="washer", raw_title="Lave-linge LG F4V5VYP2T 9 kg blanc",
                       product_url="https://electromall.ma/products/washer", scope_status="excluded",
                       scope_reason="reviewed_out_of_scope", reviewer="fixture", review_notes="Fixture exclusion",
                       evidence_raw_path=str(raw), evidence_sha256=sha256(raw.read_bytes()).hexdigest(),
                       evidence_observed_at_utc=STAMP)
            writer.writerow(row)
            writer.writerow(dict(row, listing_id="not_in_this_snapshot"))
        summary = export_primary_offers(self.database, self.root / "output", scope_decisions=ledger)
        self.assertEqual(summary["reviewed_scope_exclusions"], 1)
        row, = self.rows("scoped_listings.csv")
        self.assertEqual(row["scope_reason"], "reviewed_out_of_scope")
        self.assertEqual(self.rows("primary_offer_listings.csv"), [])
        raw.unlink()
        summary = export_primary_offers(self.database, self.root / "missing", scope_decisions=ledger)
        self.assertEqual(summary["reviewed_scope_exclusions"], 0)
        with (self.root / "missing/scoped_listings.csv").open(newline="") as stream:
            missing, = list(csv.DictReader(stream))
        self.assertEqual(missing["scope_status"], "excluded")
        self.assertEqual(missing["scope_reason"], "scope_review_evidence_missing")
        with (self.root / "missing/primary_offer_listings.csv").open(newline="") as stream:
            self.assertEqual(list(csv.DictReader(stream)), [])

    def test_verified_prior_reuses_only_identical_observations(self):
        raw = self.add_listing()
        self.export()
        prior = self.root / "output/primary_offer_listings.csv"
        digest = sha256(prior.read_bytes()).hexdigest()
        raw.unlink()
        summary = export_primary_offers(self.database, self.root / "reused", scope_decisions=None,
                                       verified_prior=prior, verified_prior_sha256=digest)
        self.assertEqual(summary["counts"]["usable"], 1)
        self.assertEqual(summary["reused_verified_observations"], 1)
        with database_connection(self.database) as db:
            db.execute("UPDATE price_observations SET price_mad_cents=123 WHERE listing_id='washer'")
        summary = export_primary_offers(self.database, self.root / "changed", scope_decisions=None,
                                       verified_prior=prior, verified_prior_sha256=digest)
        self.assertEqual(summary["counts"]["accepted"], 0)
        with self.assertRaisesRegex(ValueError, "prior export hash mismatch"):
            export_primary_offers(self.database, self.root / "bad_prior", scope_decisions=None,
                                  verified_prior=prior, verified_prior_sha256="bad")

    def test_candidates_use_only_accepted_rows_and_leave_annotations_blank(self):
        self.add_listing("a")
        self.add_listing("b", "electroplus")
        self.add_listing("ht", "electroplus", tax=False)
        self.export()
        pair, = self.rows("review_candidates.csv")
        self.assertEqual({pair["listing_id_a"], pair["listing_id_b"]}, {"a", "b"})
        self.assertTrue(all(pair[field] == "" for field in
                            ("label", "variant_mismatch", "canonical_group_id", "reviewer", "review_notes")))

    def test_existing_directory_and_changed_scope_are_refused(self):
        self.add_listing()
        self.export()
        with self.assertRaises(FileExistsError):
            self.export()
        with self.assertRaisesRegex(ValueError, "exactly"):
            self.export("bad", categories=("cooker",))
        with self.assertRaisesRegex(ValueError, "exactly"):
            self.export("bad-retailers", retailers=("electromall",))
        self.assertFalse((self.root / "bad").exists())

    def test_cli_requires_explicit_input_and_new_output(self):
        self.add_listing()
        self.assertEqual(main(["--db", str(self.database), "--output-dir", str(self.root / "cli"),
                               "--scope-decisions", "none"]), 0)
        self.assertTrue((self.root / "cli/summary.json").is_file())


if __name__ == "__main__":
    unittest.main()
