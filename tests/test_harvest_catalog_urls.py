"""Security and uncertain discovery decisions at the harvester's public seams."""
import json
from pathlib import Path
from urllib.robotparser import RobotFileParser
import tempfile
import unittest
from unittest.mock import patch

from scripts.harvest_catalog_urls import (
    RetailerHarvest, allowed_url, bounded_reference, category_evidence,
    rank_candidate, sitemap_entries,
)

SOURCE = dict(retailer_id="switch_electro", source_url="https://switchelectro.ma/", allowed_requests_per_minute=20)


class HarvestContractTests(unittest.TestCase):
    def test_request_gate_rejects_queries_credentials_ports_and_host_confusion(self):
        for url in ("http://switchelectro.ma/products/oven", "https://switchelectro.ma.evil.test/",
                    "https://user@switchelectro.ma/", "https://switchelectro.ma:444/",
                    "https://switchelectro.ma/products/oven?variant=123", "https://switchelectro.ma/products/oven?",
                    "https://switchelectro.ma:bad/", "https://switchelectro.ma/products/oven#buy"):
            with self.subTest(url=url):
                self.assertIsNotNone(allowed_url(url, SOURCE))
        self.assertIsNone(allowed_url("https://www.switchelectro.ma/products/four-bosch", SOURCE))

    def test_sitemap_keeps_image_title_but_never_image_or_video_locations(self):
        body = b'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1" xmlns:video="http://www.google.com/schemas/sitemap-video/1.1"><url><loc>https://switchelectro.ma/products/ref123</loc><image:image><image:loc>https://cdn.test/a.jpg</image:loc><image:title>Refrigerateur Bosch</image:title></image:image><video:video><video:loc>https://cdn.test/a.mp4</video:loc></video:video></url></urlset>'''
        self.assertEqual(list(sitemap_entries(body)), [("urlset", "https://switchelectro.ma/products/ref123", "Refrigerateur Bosch")])

    def test_entity_definitions_are_refused(self):
        with self.assertRaises(ValueError):
            list(sitemap_entries(b'<!DOCTYPE x [<!ENTITY x "boom">]><urlset/>'))

    def test_category_requires_explicit_evidence_and_excludes_unsafe_products(self):
        for slug in ("filtre-refrigerateur-bosch", "refrigerateur-congelateur-bosch", "four-micro-ondes-bosch",
                     "pack-four-lave-vaisselle", "cuisiniere-bosch", "bosch-abc123", "lave-linge-seche-linge-bosch"):
            with self.subTest(slug=slug):
                self.assertFalse(category_evidence("https://switchelectro.ma/products/" + slug, [])["eligible"])
        row = category_evidence("https://switchelectro.ma/products/abc123", [dict(title="BOSCH ABC123", product_type="Lave linge", tags="")])
        self.assertTrue(row["eligible"])
        self.assertEqual(row["category"], "washing_machine")
    def test_query_bearing_sitemap_location_is_not_rewritten(self):
        loc = "https://switchelectro.ma/sitemap_products_1.xml?from=100&to=200"
        body = ("<sitemapindex xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">"
                f"<sitemap><loc>{loc.replace('&', '&amp;')}</loc></sitemap></sitemapindex>").encode()
        entries = list(sitemap_entries(body))
        self.assertEqual(entries[0][1], loc)
        self.assertEqual(allowed_url(entries[0][1], SOURCE), "query_string")

    def test_reference_requires_all_tokens_without_variant_collapse(self):
        self.assertTrue(bounded_reference("four-bosch-hbg-7341-b1-inox", "HBG7341B1"))
        for slug in ("four-bosch-hbg7341b10", "four-bosch-xhbg7341b1", "four-bosch-hbg7341b1x",
                     "four-bosch-hbg7341b1-x", "four-bosch-hbg7341"):
            with self.subTest(slug=slug):
                self.assertFalse(bounded_reference(slug, "HBG7341B1"))
        self.assertFalse(bounded_reference("four-lg-12", "12"))

    def test_priority_needs_other_eligible_retailer_brand_and_full_reference(self):
        base = dict(retailer_id="switch_electro", target_url="https://switchelectro.ma/products/four-bosch-hbg7341b1", category="oven", brand="bosch")
        refs = {("bosch", "oven", "hbg7341b1"): {"switch_electro"}}
        self.assertEqual(rank_candidate(dict(base), refs, {})["priority_tier"], 3)
        refs[("bosch", "oven", "hbg7341b1")].add("electroplus")
        result = rank_candidate(dict(base), refs, {})
        self.assertEqual(result["priority_tier"], 1)
        self.assertEqual(result["matched_source_retailers"], "electroplus")
        base["target_url"] += "x"
        self.assertEqual(rank_candidate(dict(base), refs, {})["priority_tier"], 3)

        base["target_url"] = "https://switchelectro.ma/products/four-beko-hbg7341b1"
        self.assertEqual(rank_candidate(dict(base), refs, {})["priority_tier"], 3)
    def test_robots_disallow_is_audited_and_never_requested(self):
        with tempfile.TemporaryDirectory() as temporary:
            harvest = RetailerHarvest(SOURCE, Path(temporary), set())
            robots = RobotFileParser()
            robots.parse(["User-agent: *", "Disallow: /private/"])
            harvest.robots = robots
            self.assertFalse(harvest.validate("https://switchelectro.ma/private/products/oven", "sitemap"))
            self.assertEqual(harvest.exclusions[0]["reason"], "robots_disallow")
            self.assertTrue(harvest.validate("https://switchelectro.ma/products/oven", "sitemap"))
            harvest.session.close()

    def test_blocked_redirect_is_recorded_and_never_requested(self):
        class Response:
            status_code = 302
            headers = {"Location": "https://switchelectro.ma/products/four?variant=1"}
            def iter_content(self, size):
                yield b"redirect evidence"
            def close(self):
                pass
        with tempfile.TemporaryDirectory() as temporary:
            harvest = RetailerHarvest(SOURCE, Path(temporary), set())
            with patch.object(harvest.session, "get", return_value=Response()) as get:
                self.assertIsNone(harvest.fetch(SOURCE["source_url"], "test"))
                self.assertEqual(get.call_count, 1)
            self.assertEqual(len(harvest.exclusions), 1)
            self.assertEqual(harvest.exclusions[0]["reason"], "query_string")
            records = list(Path(temporary).rglob("*.json"))
            self.assertEqual(len(records), 1)
            self.assertEqual(json.loads(records[0].read_text())["status_code"], 302)
            self.assertEqual(next(Path(temporary).rglob("*.body")).read_bytes(), b"redirect evidence")
            harvest.session.close()

    def test_access_denial_stops_host_and_retains_failure_body(self):
        class Response:
            status_code = 429
            headers = {}
            def iter_content(self, size):
                yield b"slow down"
            def close(self):
                pass
        with tempfile.TemporaryDirectory() as temporary:
            harvest = RetailerHarvest(SOURCE, Path(temporary), set())
            with patch.object(harvest.session, "get", return_value=Response()) as get:
                self.assertIsNone(harvest.fetch(SOURCE["source_url"], "test"))
                self.assertIsNone(harvest.fetch(SOURCE["source_url"] + "products.json", "test"))
                self.assertEqual(get.call_count, 1)
            self.assertTrue(harvest.stopped)
            self.assertEqual(harvest.requests[0]["error"], "HTTP 429")
            self.assertEqual(next(Path(temporary).rglob("*.body")).read_bytes(), b"slow down")
            harvest.session.close()


if __name__ == "__main__":
    unittest.main()
