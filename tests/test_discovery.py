"""Offline discovery seam tests; all HTML and SQLite rows below are fixtures."""
import base64
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import quote

from appliance_compare.discovery import canonical_url, discover_catalog, extract_comparator
from appliance_compare.schema import initialize_database
from scripts.discover_leads import main


def encoded(value):
    return base64.b64encode(value.encode()).decode().rstrip("=")


def csv_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def source_config(identifier, url, selected=True, access="verified_accessible", kind="retailer"):
    return f'''[sources.{identifier}]
retailer_id = "{identifier}"
name = "{identifier}"
source_url = "{url}"
source_type = "{kind}"
allowed_requests_per_minute = 20
parser_module = "appliance_compare.sources.{identifier}"
access_status = "{access}"
retention_status = "user_reported_granted"
selected = {str(selected).lower()}
'''


class DiscoveryTests(unittest.TestCase):
    def test_extracts_graph_product_hints_and_explicit_urls_not_aggregate_prices(self):
        data = {"@graph": [{"@type": "Product", "name": "LG F4V5VYP2T", "brand": {"name": "LG"},
                           "offers": {"@type": "AggregateOffer", "lowPrice": 4999, "offers": [
                               {"@type": "Offer", "url": "https://shop.example/products/lg-f4v5vyp2t"}]}}]}
        parsed = extract_comparator(f'<h1>LG</h1><script type="application/ld+json">{json.dumps(data)}</script>'.encode(), "https://leprix.example/lg.htm")
        self.assertEqual(parsed["hints"], [{"name_hint": "LG F4V5VYP2T", "brand_hint": "LG", "model_hint": "F4V5VYP2T", "hint_method": "jsonld_name_minus_brand_hint"}])
        self.assertEqual([r["target_url"] for r in parsed["targets"]], ["https://shop.example/products/lg-f4v5vyp2t"])
        self.assertFalse(any("price" in k or "availability" in k for r in parsed["hints"] + parsed["targets"] for k in r))

    def test_decodes_explicit_query_and_data_go_without_guessing_opaque_destination(self):
        destination = "https://shop.example/products/lg-abc123?variant=red&utm_source=leprix#details"
        wrapper = "/out/?url=" + quote(destination, safe="")
        html = f'''<h1>LG ABC123</h1><ul><li class="offer"><span class="store"><img src="/imgs/stores/shop.example.png">Shop</span>
        <span class="desc">Lave-linge LG ABC123</span><span data-go="{encoded('/go/42-71')}">Voir</span>
        <span data-go="{encoded(wrapper)}">Voir direct</span></li></ul>
        <a href="https://shop.example/">home</a><a href="https://shop.example/collections/washers">category</a>
        <nav><a href="https://shop.example/products/menu-item">menu</a></nav>
        <div class="share"><a href="https://facebook.com/share?url={quote(destination, safe='')}">share</a></div>
        <a href="https://other.example/file.pdf">asset</a>'''
        parsed = extract_comparator(html.encode(), "https://leprix.example/product.htm")
        self.assertEqual([r["target_url"] for r in parsed["targets"]], ["https://shop.example/products/lg-abc123?variant=red"])
        self.assertEqual(parsed["unresolved"][0]["wrapper_url"], "https://leprix.example/go/42-71")
        self.assertEqual(parsed["unresolved"][0]["store_host_hint"], "shop.example")
        self.assertEqual(parsed["unresolved"][0]["description_hint"], "Lave-linge LG ABC123")

    def test_extracts_only_obvious_structured_history_not_promotional_text(self):
        html = b'''<h1>Price history available</h1><script type="application/json">{"priceHistory":[{"date":"2026-12-01","price":123}],"history":["See prices"]}</script>'''
        parsed = extract_comparator(html, "https://leprix.example/a.htm")
        self.assertEqual(len(parsed["history_payloads"]), 1)
        self.assertEqual(parsed["history_payloads"][0]["payload"], [{"date": "2026-12-01", "price": 123}])
        self.assertEqual(parsed["hints"][0]["hint_method"], "html_h1_only")
        self.assertEqual(parsed["targets"], [])

    def test_url_identity_preserves_variants_and_rejects_malformed_credentials(self):
        self.assertEqual(canonical_url("https://www.shop.example/products/a/?utm_source=x&variant=2#x"), "https://shop.example/products/a?variant=2")
        for url in ("javascript:alert(1)", "https://user:pass@shop.example/products/a", "https://shop.example:bad/a", "https://[broken",
                    "https://shop.example/product/a?add-to-cart=123", "https://shop.example/product/a?add_to_wishlist=123",
                    "https://shop.example/product/a?controller=cart&add=1"):
            with self.subTest(url=url):
                self.assertEqual(canonical_url(url), "")

    def setup_catalog(self, root):
        db_path = root / "catalog.sqlite"
        initialize_database(db_path)
        config = root / "sources.toml"
        config.write_text(source_config("leprix", "https://leprix.example/", kind="price_comparator") +
                          source_config("shop", "https://www.shop.example/") +
                          source_config("blocked", "https://blocked.example/", access="blocked_http_403") +
                          source_config("unselected", "https://unselected.example/", selected=False) +
                          source_config("market", "https://market.example/", kind="marketplace"), encoding="utf-8")
        with sqlite3.connect(db_path) as db:
            for retailer, kind in (("leprix", "price_comparator"), ("shop", "retailer")):
                db.execute("INSERT INTO retailers VALUES (?,?,?,?,?)", (retailer, retailer, f"https://{retailer}.example/", kind, None))
            for identifier, retailer, url, title in (("lp", "leprix", "https://leprix.example/lg.htm", "LG ABC123"),
                                                     ("retail", "shop", "https://shop.example/products/existing", "Lave-linge LG ABC123")):
                db.execute("INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,raw_title,first_seen_at_utc,last_seen_at_utc) VALUES (?,?,?,?,?,?,?)",
                           (identifier, retailer, identifier, url, title, "2026-12-01T10:00:00Z", "2026-12-04T10:00:00Z"))
        return db_path, config

    def add_observation(self, root, db_path, identifier, listing, timestamp, html=None, status="unknown", sidecar=None):
        raw_path = "data/raw/" + identifier + ".html"
        path = root / raw_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if html is not None:
            path.write_text(html, encoding="utf-8")
        if sidecar is not None:
            path.with_suffix(".json").write_text(json.dumps(sidecar), encoding="utf-8")
        with sqlite3.connect(db_path) as db:
            db.execute("INSERT INTO price_observations (observation_id,listing_id,observed_at_utc,availability_status,source_url,raw_path,collected_at_utc,parser_version) VALUES (?,?,?,?,?,?,?,?)",
                       (identifier, listing, timestamp, status, "https://leprix.example/lg.htm" if listing == "lp" else "https://shop.example/products/existing", raw_path, timestamp, "fixture"))
        return path

    def test_readonly_export_gates_hosts_deduplicates_and_preserves_every_link(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, config = self.setup_catalog(root)
            product = '<script type="application/ld+json">{"@type":"Product","name":"LG ABC123","brand":{"name":"LG"}}</script>'
            html = '<h1>LG ABC123</h1>' + product + '''
            <li class="offer"><a href="https://www.shop.example/products/new/?utm_source=x#one">first</a>
              <a href="https://shop.example/products/new">second</a></li>
            <a href="https://blocked.example/products/blocked">blocked</a>
            <a href="https://unselected.example/products/unselected">unselected</a>
            <a href="https://market.example/products/market">market</a>
            <a href="https://shop.example.evil.test/products/trap">trap</a>
            <a href="https://unconfigured.example/products/unknown">unknown</a>
            <a href="https://shop.example/products/existing/">existing</a>'''
            evidence = self.add_observation(root, db_path, "older", "lp", "2026-12-02T10:00:00Z", html)
            self.add_observation(root, db_path, "missing", "lp", "2026-12-03T10:00:00Z")
            self.add_observation(root, db_path, "failed", "lp", "2026-12-04T10:00:00Z", "<h1>Error</h1>", "collection_failed")
            prepared = root / "scoped.csv"
            prepared.write_text("listing_id,retailer_id,product_url,raw_title,scope_status,prepared_reference,normalized_brand\nretail,shop,https://shop.example/products/existing,Lave-linge LG ABC123,in_scope,abc123,lg\n", encoding="utf-8")
            before = db_path.read_bytes()
            output = root / "out"
            summary = discover_catalog(db_path, config, output, project_root=root, prepared_path=prepared)
            self.assertEqual(db_path.read_bytes(), before)
            self.assertTrue(summary["catalog_unchanged"])
            self.assertEqual(summary["skipped_evidence_records"], 2)
            self.assertEqual(summary["overlap_model_hints"], 1)
            leads = csv_rows(output / "retailer_leads.csv")
            self.assertEqual(len(leads), 7)
            by_url = {r["target_url"]: r for r in leads}
            new = by_url["https://shop.example/products/new"]
            self.assertEqual(new["fetch_eligible"], "1")
            self.assertEqual(new["already_in_catalog"], "0")
            self.assertEqual(new["overlap_listing_ids"], "retail")
            self.assertEqual(len(json.loads(new["link_evidence_json"])), 2)
            self.assertEqual(new["evidence_raw_path"], "data/raw/older.html")
            self.assertEqual(new["evidence_sha256"], sha256(evidence.read_bytes()).hexdigest())
            self.assertEqual(new["evidence_observed_at_utc"], "2026-12-02T10:00:00Z")
            self.assertEqual(by_url["https://shop.example/products/existing"]["already_in_catalog"], "1")
            for host in ("blocked.example", "unselected.example", "market.example", "shop.example.evil.test", "unconfigured.example"):
                row = next(r for r in leads if r["target_host"] == host)
                self.assertEqual(row["fetch_eligible"], "0")
            self.assertEqual(by_url["https://shop.example.evil.test/products/trap"]["gate_status"], "unconfigured")
            self.assertEqual(by_url["https://market.example/products/market"]["gate_reason"], "source_type=marketplace")
            first_outputs = {p.name: p.read_bytes() for p in output.iterdir()}
            discover_catalog(db_path, config, output, project_root=root, prepared_path=prepared)
            self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, first_outputs)

    def test_latest_usable_evidence_rejects_sidecar_hash_and_opaque_wrappers_never_fetch(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, config = self.setup_catalog(root)
            html = f'<h1>LG ABC123</h1><li class="offer"><span class="store"><img src="/imgs/stores/shop.example.png">Shop</span><span data-go="{encoded("/go/123-9")}">Voir</span></li>'
            self.add_observation(root, db_path, "old", "lp", "2026-12-02T10:00:00Z", html)
            self.add_observation(root, db_path, "bad", "lp", "2026-12-04T10:00:00Z", '<h1>Wrong</h1>', sidecar={"status_code": 200, "sha256": "wrong"})
            output = root / "out"
            summary = discover_catalog(db_path, config, output, project_root=root)
            self.assertEqual(summary["retailer_leads"], 0)
            self.assertEqual(summary["unresolved_redirects"], 1)
            unresolved = csv_rows(output / "unresolved_redirects.csv")[0]
            self.assertEqual(unresolved["fetch_eligible"], "0")
            self.assertEqual(unresolved["retailer_id"], "shop")
            self.assertEqual(unresolved["evidence_observation_id"], "old")
            self.assertEqual(csv_rows(output / "evidence_skips.csv")[0]["reason"], "sidecar_status_or_sha256_mismatch")

    def test_retailer_seeds_only_new_same_host_product_paths_with_all_provenance(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, config = self.setup_catalog(root)
            html = '''<h1>Existing</h1><a href="/products/refrigerateur-lg-abc123">LG fridge</a>
            <a href="/products/refrigerateur-lg-abc123?utm_source=x#two">duplicate</a>
            <a href="/products/refrigerateur-lg-abc1234">Different reference</a>
            <a href="/produit/four-bosch-hbf123/">Oven</a><a href="/category/123-refrigerateur.html">Presta product</a>
            <a href="/products/existing/">existing</a><a href="/collections/products/not-product">collection</a>
            <a href="/product-category/fridge">category</a><a href="/products/asset.jpg">asset</a>
            <a href="/products/refrigerateur-lg-abc123?add-to-cart=999">cart action</a>
            <a href="/products/refrigerateur-lg-abc123?add_to_wishlist=999">wishlist action</a>
            <a href="/products/refrigerateur-lg-abc123?navigation=unknown">unknown query</a>
            <a href="https://shop.example.evil.test/products/spoof">spoof</a><a href="https://other.example/products/x">foreign</a>'''
            self.add_observation(root, db_path, "retailhtml", "retail", "2026-12-04T10:00:00Z", html)
            prepared = root / "scoped.csv"
            prepared.write_text("listing_id,retailer_id,product_url,raw_title,scope_status,prepared_reference,normalized_brand\nretail,shop,https://shop.example/products/existing,Lave-linge LG ABC123,in_scope,abc123,lg\n", encoding="utf-8")
            output = root / "out"
            discover_catalog(db_path, config, output, project_root=root, prepared_path=prepared)
            rows = csv_rows(output / "retailer_page_seeds.csv")
            self.assertEqual(len(rows), 4)
            fridge = next(r for r in rows if r["target_url"].endswith("lg-abc123"))
            self.assertEqual(fridge["appliance_scope_hint"], "1")
            self.assertEqual(fridge["retailer_id"], "shop")
            self.assertEqual(fridge["fetch_eligible"], "1")
            self.assertEqual(fridge["comparator_url"], "")
            self.assertEqual(len(json.loads(fridge["link_evidence_json"])), 2)
            self.assertEqual(json.loads(fridge["evidence_json"])[0]["evidence_observation_id"], "retailhtml")
            self.assertEqual(fridge["model_hint"], "abc123")
            self.assertEqual(fridge["overlap_listing_ids"], "retail")
            self.assertEqual(fridge["priority"], "overlap_reference_url_hint")
            variant = next(r for r in rows if r["target_url"].endswith("lg-abc1234"))
            self.assertEqual(variant["model_hint"], "")

    def test_cli_and_missing_database_never_create_database(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, config = self.setup_catalog(root)
            self.assertEqual(main(["--db", str(db_path), "--config", str(config), "--output-dir", str(root / "out"),
                                   "--project-root", str(root), "--prepared", str(root / "absent.csv")]), 0)
            with self.assertRaises(FileNotFoundError):
                discover_catalog(root / "missing.sqlite", config, root / "never", project_root=root)
            self.assertFalse((root / "missing.sqlite").exists())
            self.assertFalse((root / "never").exists())


if __name__ == "__main__":
    unittest.main()
