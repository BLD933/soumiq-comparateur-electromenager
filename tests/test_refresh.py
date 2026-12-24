import hashlib
import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import requests

from appliance_compare.refresh import parse_primary_offer, refresh_known_sources
from appliance_compare.schema import initialize_database
from scripts.collect_daily import main
from scripts.build_snapshot import validate_snapshot


URL = "https://example.test/products/oven"


def document(offers, *, product_url=URL, related=False):
    product = {"@type": "Product", "name": "Oven", "offers": offers}
    if product_url is not None:
        product["url"] = product_url
    graph = [product]
    if related:
        graph.append({"@type": "Product", "name": "Related", "url": "https://example.test/products/other",
                      "offers": {"price": "1", "priceCurrency": "MAD"}})
    return ('<h1>Oven</h1><script type="application/ld+json">' + json.dumps({"@graph": graph}) + '</script>').encode()


def offer(price="1999.00", **extra):
    return {"@type": "Offer", "price": price, "priceCurrency": "MAD", **extra}


class PrimaryOfferTests(unittest.TestCase):
    def test_primary_price_excludes_related_products_and_marketing_price(self):
        data = offer(availability="https://schema.org/InStock")
        del data["price"]
        data["priceSpecification"] = [
            {"price": "1999.00", "priceCurrency": "MAD"},
            {"price": "2999.00", "priceCurrency": "MAD", "priceType": "https://schema.org/ListPrice"},
        ]
        self.assertEqual(parse_primary_offer(document(data, related=True), URL, "retailer"),
                         {"price_mad_cents": 199900, "availability_status": "available",
                          "struck_price_mad_cents": 299900, "promotion_flag": 1})

    def test_absent_stock_and_comparator_stock_remain_unknown(self):
        for data, source_type in [
            (offer(), "retailer"),
            ({"@type": "AggregateOffer", "priceCurrency": "MAD", "lowPrice": "1999", "highPrice": "2999",
              "availability": "https://schema.org/InStock"}, "price_comparator"),
        ]:
            with self.subTest(source_type=source_type):
                self.assertEqual(parse_primary_offer(document(data), URL, source_type),
                                 {"price_mad_cents": 199900, "availability_status": "unknown",
                                  "struck_price_mad_cents": None, "promotion_flag": 0})

    def test_unavailable_price_is_not_a_valid_daily_minimum(self):
        self.assertEqual(parse_primary_offer(document(offer(availability="https://schema.org/OutOfStock")), URL, "retailer"),
                         {"price_mad_cents": None, "availability_status": "unavailable",
                          "struck_price_mad_cents": None, "promotion_flag": 0})

    def test_missing_product_url_requires_matching_primary_heading(self):
        self.assertEqual(parse_primary_offer(document(offer(), product_url=None), URL, "retailer")["price_mad_cents"], 199900)
        with self.assertRaises(ValueError):
            parse_primary_offer(document(offer(), product_url=None).replace(b'<h1>Oven</h1>', b'<h1>Other product</h1>'), URL, "retailer")

    def test_zero_fractional_cents_wrong_currency_and_variant_ranges_fail_closed(self):
        for data in [offer("0"), offer("123.456"), offer("NaN"), offer("inf"), offer(True),
                     offer("12", priceCurrency="EUR"), [offer("1999"), offer("2999")]]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_primary_offer(document(data), URL, "retailer")
        with self.assertRaises(ValueError):
            parse_primary_offer(document(offer(), product_url="https://example.test/products/other"), URL, "retailer")


class RefreshPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "catalog.sqlite"
        self.raw = self.root / "raw"
        self.report = self.root / "latest.json"
        self.source = {"retailer_id": "retailer", "source_url": "https://example.test/", "source_type": "retailer",
                       "access_status": "verified_accessible", "retention_status": "user_reported_granted",
                       "selected": True, "allowed_requests_per_minute": 20}
        initialize_database(self.db)
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO retailers VALUES ('retailer','Fixture','https://example.test/','retailer',NULL)")
            db.execute("""INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,first_seen_at_utc,last_seen_at_utc)
                          VALUES ('listing','retailer','source-listing',?,'2020-01-01T00:00:00Z','2020-01-01T00:00:00Z')""", (URL,))
            db.execute("""INSERT INTO price_observations VALUES ('old','listing','2020-01-01T00:00:00Z',250000,
                          NULL,NULL,'available',?,NULL,'2020-01-01T00:00:00Z','original')""", (URL,))

    def response(self, content, status=200, **headers):
        response = requests.Response()
        response.status_code = status
        response._content = content
        response.url = URL
        response.headers.update(headers)
        return response

    def cli(self):
        return main(["--refresh-known", "--db", str(self.db), "--raw-dir", str(self.raw), "--report", str(self.report)])

    def test_failed_checks_persist_retry_succeeds_and_completed_day_is_not_refetched(self):
        blocked = {**self.source, "retailer_id": "blocked", "source_url": "https://blocked.test/", "selected": False}
        body = document(offer(availability="https://schema.org/InStock"))
        with patch("scripts.collect_daily.load_sources", return_value=[self.source, blocked]), \
             patch("requests.Session.get", side_effect=[self.response(b'no product data'), self.response(body)]) as fetch:
            self.assertEqual(self.cli(), 2)
            backup = next(self.raw.glob("collection_backups/*/*.sqlite"))
            with sqlite3.connect(self.db) as db:
                self.assertEqual(db.execute("SELECT availability_status,price_mad_cents FROM price_observations WHERE observation_id!='old'").fetchone(),
                                 ("collection_failed", None))
                self.assertEqual(db.execute("SELECT last_seen_at_utc FROM listings").fetchone()[0], "2020-01-01T00:00:00Z")
            self.assertEqual(self.cli(), 0)
            self.assertEqual(self.cli(), 0)
            self.assertEqual(fetch.call_count, 2)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT price_mad_cents,parser_version FROM price_observations WHERE observation_id='old'").fetchone(), (250000, "original"))
            raw_path, source_url, observed, collected = db.execute("SELECT raw_path,source_url,observed_at_utc,collected_at_utc FROM price_observations WHERE price_mad_cents=199900").fetchone()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM price_observations").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM price_labels").fetchone()[0], 0)
        evidence = Path(raw_path)
        self.assertEqual(evidence.read_bytes(), body)
        metadata = json.loads(evidence.with_suffix(".json").read_text())
        self.assertEqual(metadata["sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual((source_url, metadata["requested_url"], metadata["collected_at_utc"]), (URL, URL, observed))
        self.assertEqual(observed, collected)
        self.assertIn("price_observations=3", validate_snapshot(self.db))
        with sqlite3.connect(backup) as db:
            self.assertEqual(db.execute("SELECT observation_id FROM price_observations").fetchall(), [("old",)])

    def test_same_day_success_without_raw_evidence_is_refetched(self):
        body = document(offer(availability="https://schema.org/InStock"))
        with patch("requests.Session.get", return_value=self.response(body)) as fetch:
            refresh_known_sources([self.source], self.raw, self.db, self.report)
            with sqlite3.connect(self.db) as db:
                path = db.execute("SELECT raw_path FROM price_observations WHERE parser_version='primary_offer_v2'").fetchone()[0]
            Path(path).unlink()
            refresh_known_sources([self.source], self.raw, self.db, self.report)
            self.assertEqual(fetch.call_count, 2)

    def test_redirect_cannot_escape_authorized_host(self):
        with patch("requests.Session.get", return_value=self.response(b'redirect', 302, Location="https://other.test/product")) as fetch:
            reports = refresh_known_sources([self.source], self.raw, self.db, self.report)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(reports[0].request_status, "failed")
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT availability_status,price_mad_cents FROM price_observations WHERE observation_id!='old'").fetchone(),
                             ("collection_failed", None))


    def test_403_and_429_stop_the_host_without_extra_requests(self):
        with sqlite3.connect(self.db) as db:
            db.execute("""INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,first_seen_at_utc,last_seen_at_utc)
                          VALUES ('second','retailer','second-listing','https://example.test/products/second',
                                  '2020-01-01T00:00:00Z','2020-01-01T00:00:00Z')""")
        for status in (403, 429):
            with self.subTest(status=status), sqlite3.connect(self.db) as db:
                db.execute("DELETE FROM price_observations WHERE listing_id='second'")
                db.execute("DELETE FROM price_observations WHERE listing_id='listing' AND observation_id!='old'")
            with patch("requests.Session.get", return_value=self.response(b"blocked", status)) as fetch:
                counts = {}
                reports = refresh_known_sources([self.source], self.raw, self.db, self.report,
                                                listing_ids={"listing", "second"},
                                                max_requests_per_source=10, request_counts=counts)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(counts, {"retailer": 1})
            self.assertEqual(reports[0].observation_count, 1)
            with sqlite3.connect(self.db) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM price_observations WHERE availability_status='collection_failed'").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM price_observations WHERE listing_id='second'").fetchone()[0], 0)

    def test_hard_http_request_cap_stops_before_the_next_listing(self):
        with sqlite3.connect(self.db) as db:
            db.execute("""INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,first_seen_at_utc,last_seen_at_utc)
                          VALUES ('second','retailer','second-listing','https://example.test/products/second',
                                  '2020-01-01T00:00:00Z','2020-01-01T00:00:00Z')""")
        body = document(offer(availability="https://schema.org/InStock"))
        with patch("requests.Session.get", return_value=self.response(body)) as fetch:
            counts = {}
            reports = refresh_known_sources([self.source], self.raw, self.db, self.report,
                                            listing_ids={"listing", "second"},
                                            max_requests_per_source=1, request_counts=counts)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(counts, {"retailer": 1})
        self.assertEqual(reports[0].observation_count, 1)
    def test_selection_caps_default_reject_and_raised_caps_accept(self):
        ids = [f"sel-{index}" for index in range(81)]
        selection = self.root / "selection.csv"
        selection.write_text("listing_id,retailer_id\n" + "".join(f"{listing_id},retailer\n" for listing_id in ids), encoding="utf-8")
        with sqlite3.connect(self.db) as db:
            db.executemany("INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,first_seen_at_utc,last_seen_at_utc) VALUES (?,?,?,?,?,?)",
                           [(listing_id, "retailer", listing_id, f"https://example.test/products/{listing_id}", "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z") for listing_id in ids])
        base = ["--refresh-known", "--db", str(self.db), "--raw-dir", str(self.raw), "--report", str(self.report),
                "--listing-selection", str(selection), "--max-requests-per-source", "400"]
        with patch("scripts.collect_daily.load_sources", return_value=[self.source]):
            stderr = io.StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                main(base)
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("selection is capped at 80 listings per retailer and 300 total", stderr.getvalue())
            with patch("scripts.collect_daily.refresh_known_sources", return_value=[SimpleNamespace(request_status="success")]) as refresh:
                self.assertEqual(main(base + ["--max-selection-per-source", "300", "--max-selection-total", "1000"]), 0)
            refresh.assert_called_once()
            stderr = io.StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                main(base + ["--max-selection-per-source", "0"])
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("--max-selection-per-source must be positive", stderr.getvalue())
    def test_cli_dry_run_does_not_create_backup_or_fetch(self):
        with patch("scripts.collect_daily.load_sources", return_value=[self.source]), patch("requests.Session.get") as fetch:
            self.assertEqual(main(["--refresh-known", "--dry-run", "--db", str(self.db), "--raw-dir", str(self.raw)]), 0)
        fetch.assert_not_called()
        self.assertFalse(self.raw.exists())


if __name__ == "__main__":
    unittest.main()
