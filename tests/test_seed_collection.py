"""Seed collection contracts; all HTTP data here is synthetic, not price history."""
import json
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from requests import Response
from appliance_compare.schema import initialize_database
from scripts.collect_seed_urls import collect_seeds, parse_seed_product, require_allowed_url


def page(url="https://shop.example/products/washer", price="4999.00", **changes):
    product = {"@type": "Product", "url": url, "name": "Lave-linge LG F4V5VYP2T 9 kg blanc",
               "brand": {"name": "LG"}, "sku": "F4V5VYP2T",
               "offers": {"@type": "Offer", "price": price, "priceCurrency": "MAD",
                          "availability": "https://schema.org/InStock"}}
    product.update(changes)
    return ('<h1>Lave-linge LG F4V5VYP2T 9 kg blanc</h1><script type="application/ld+json">'
            + json.dumps(product) + "</script>").encode()


def source(identifier="shop", **changes):
    value = dict(retailer_id=identifier, name=identifier, source_url=f"https://{identifier}.example/",
                 source_type="retailer", selected=True, access_status="verified_accessible",
                 retention_status="user_reported_granted", allowed_requests_per_minute=20)
    value.update(changes)
    return value


class SeedCollectionTests(unittest.TestCase):
    def test_primary_product_price_and_identity_are_retained(self):
        parsed = parse_seed_product(page(), "https://shop.example/products/washer")
        self.assertEqual(parsed["price_mad_cents"], 499900)
        self.assertEqual(parsed["raw_model"], "F4V5VYP2T")
        self.assertEqual(parsed["raw_brand"], "LG")
        self.assertEqual(parsed["availability_status"], "available")

    def test_electroclub_primary_metadata_requires_product_currency_and_details(self):
        url = "https://electroclub.ma/lave-linge/123-lg-f4v5vyp2t.html"
        html = b'<h1>Lave-linge LG F4V5VYP2T 9 kg</h1><meta property="product:price:amount" content="4999.00"><meta property="product:price:currency" content="MAD"><div id="product-details" data-product=\'{"reference":"F4V5VYP2T"}\'></div><span id="product-availability">En stock</span>'
        parsed = parse_seed_product(html, url)
        self.assertEqual(parsed["price_mad_cents"], 499900)
        self.assertEqual(parsed["availability_status"], "available")
        self.assertEqual(parsed["raw_model"], "F4V5VYP2T")
        for bad, target in [(html.replace(b'MAD', b'EUR'), url),
                            (html.replace(b'4999.00', b'4999.001'), url),
                            (html.replace(b'id="product-details"', b'id="related-details"'), url),
                            (html + b'<p>Prix HT</p>', url), (html, "https://electroclub.ma/lave-linge")]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                parse_seed_product(bad, target)

    def test_related_product_cannot_supply_seed_identity_or_price(self):
        with self.assertRaisesRegex(ValueError, "primary product offer"):
            parse_seed_product(page(url="https://shop.example/products/another"), "https://shop.example/products/washer")

    def test_tax_exclusive_aggregate_and_foreign_currency_cannot_be_imported(self):
        offers = (
            {"@type": "Offer", "price": "4999", "priceCurrency": "MAD", "valueAddedTaxIncluded": False},
            {"@type": "Offer", "price": "4999", "priceCurrency": "MAD", "priceSpecification": {"valueAddedTaxIncluded": False}},
            {"@type": "AggregateOffer", "lowPrice": "4999", "priceCurrency": "MAD"},
            {"@type": "Offer", "price": "4999", "priceCurrency": "EUR"},
        )
        for offer in offers:
            with self.subTest(offer=offer), self.assertRaises(ValueError):
                parse_seed_product(page(offers=offer), "https://shop.example/products/washer")

    def test_out_of_stock_is_not_an_available_market_price(self):
        parsed = parse_seed_product(page(offers={"@type": "Offer", "price": "4999", "priceCurrency": "MAD",
                                                "availability": "https://schema.org/OutOfStock"}),
                                    "https://shop.example/products/washer")
        self.assertIsNone(parsed["price_mad_cents"])
        self.assertEqual(parsed["availability_status"], "unavailable")

    def test_allowed_host_cannot_be_confused_with_suffix_or_credentials(self):
        for url in ("https://shop.example.evil.test/products/a", "http://shop.example/products/a",
                    "https://user@shop.example/products/a", "https://shop.example:444/products/a",
                    "https://shop.example/products/a?add-to-cart=1", "https://shop.example/products/a?variant=2"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                require_allowed_url(url, source())

    def test_staging_adds_one_new_offer_without_mutating_source_or_canonicals(self):
        class Response:
            status_code, headers, content = 200, {}, page()

            def raise_for_status(self):
                pass

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url, **kwargs):
                if url != "https://shop.example/products/washer":
                    raise AssertionError(f"unexpected fetch: {url}")
                return Response()

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, stage = root / "base.sqlite", root / "stage.sqlite"
            initialize_database(base)
            with sqlite3.connect(base) as db:
                db.execute("INSERT INTO retailers VALUES ('shop','shop','https://shop.example/','retailer',NULL)")
                db.execute("INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,raw_title,first_seen_at_utc,last_seen_at_utc) VALUES ('old','shop','old','https://shop.example/products/old','Existing original','2026-12-01T00:00:00Z','2026-12-01T00:00:00Z')")
            before = sha256(base.read_bytes()).hexdigest()
            seeds = [dict(retailer_id="shop", target_url="https://shop.example/products/washer")]*2
            seeds += [dict(retailer_id="blocked", target_url="https://blocked.example/products/a"),
                      dict(retailer_id="shop", target_url="https://shop.example.evil.test/products/a")]
            with patch("scripts.collect_seed_urls.requests.Session", Session):
                report = collect_seeds(base, stage, seeds, [source(), source("blocked", selected=False)],
                                       root / "raw", root / "report.json")
            self.assertEqual(sha256(base.read_bytes()).hexdigest(), before)
            with sqlite3.connect(stage) as db:
                self.assertEqual(db.execute("SELECT raw_title FROM listings WHERE listing_id='old'").fetchone()[0], "Existing original")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM listings").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT price_mad_cents,availability_status FROM price_observations").fetchone(), (499900, "available"))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM canonical_products").fetchone()[0], 0)
            self.assertEqual(report["retailers"][0]["counts"], {"accepted": 1})
            self.assertEqual(len(report["rejected_seeds"]), 2)
            with self.assertRaisesRegex(ValueError, "NEW output database"):
                collect_seeds(base, stage, seeds, [source()], root / "raw", root / "report.json")

    def test_closed_gates_create_no_empty_staging_dataset(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, stage = root / "base.sqlite", root / "stage.sqlite"
            initialize_database(base)
            with self.assertRaisesRegex(ValueError, "no new, enabled-retailer seeds"):
                collect_seeds(base, stage, [dict(retailer_id="shop", target_url="https://shop.example/products/a")],
                              [source(selected=False)], root / "raw", root / "report.json")
            self.assertFalse(stage.exists())

    def test_staging_registers_a_configured_retailer_missing_from_base(self):
        class Response:
            status_code, headers, content = 200, {}, page("https://newshop.example/products/washer")

            def raise_for_status(self):
                pass

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url, **kwargs):
                self.asserted_url = url
                return Response()

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, stage = root / "base.sqlite", root / "stage.sqlite"
            initialize_database(base)
            new_source = source("newshop")
            with patch("scripts.collect_seed_urls.requests.Session", Session):
                report = collect_seeds(
                    base, stage,
                    [dict(retailer_id="newshop", target_url="https://newshop.example/products/washer")],
                    [new_source], root / "raw", root / "report.json",
                )
            self.assertEqual(report["retailers"][0]["counts"], {"accepted": 1})
            with sqlite3.connect(stage) as db:
                self.assertEqual(db.execute("SELECT name FROM retailers WHERE retailer_id='newshop'").fetchone(), ("newshop",))
                self.assertEqual(db.execute("SELECT retailer_id FROM listings").fetchone(), ("newshop",))

    def test_access_blocks_redirects_and_scope_rejections_preserve_evidence(self):
        cases = ((403, "", 2), (429, "", 2), (302, "https://other.example/products/a", 1), (200, "", 1))
        for status, redirect, seed_count in cases:
            with self.subTest(status=status), TemporaryDirectory() as temporary:
                root = Path(temporary)
                base, stage = root / "base.sqlite", root / "stage.sqlite"
                initialize_database(base)
                with sqlite3.connect(base) as db:
                    db.execute("INSERT INTO retailers VALUES ('shop','shop','https://shop.example/','retailer',NULL)")
                seeds = [dict(retailer_id="shop", target_url=f"https://shop.example/products/{index}")
                         for index in range(seed_count)]
                response = Response()
                response.status_code = status
                response.url = seeds[0]["target_url"]
                response._content = page(url=response.url, name="Micro-ondes LG MS2595 25 L", sku="MS2595")
                if redirect:
                    response.headers["Location"] = redirect
                with patch("scripts.collect_seed_urls.requests.Session") as session:
                    get = session.return_value.__enter__.return_value.get
                    get.return_value = response
                    report = collect_seeds(base, stage, seeds, [source()], root / "raw", root / "report.json")
                get.assert_called_once()
                self.assertEqual(get.call_args.args[0], seeds[0]["target_url"])
                retailer = report["retailers"][0]
                self.assertEqual(retailer["stopped_on_access_response"], status in (403, 429))
                outcome = retailer["outcomes"][0]
                self.assertEqual(outcome["status"], "scope_excluded" if status == 200 else "collection_failed")
                evidence = Path(outcome["raw_path"])
                self.assertEqual(evidence.read_bytes(), response.content)
                metadata = json.loads(evidence.with_suffix(".json").read_text())
                self.assertEqual(metadata["sha256"], sha256(response.content).hexdigest())
                with sqlite3.connect(stage) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM price_observations").fetchone()[0], 0)

    def test_selected_categories_use_product_evidence_and_preserve_priority_order(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, stage = root / "base.sqlite", root / "stage.sqlite"
            initialize_database(base)
            with sqlite3.connect(base) as db:
                db.execute("INSERT INTO retailers VALUES ('shop','shop','https://shop.example/','retailer',NULL)")
            before = sha256(base.read_bytes()).hexdigest()
            urls = ["https://shop.example/products/z-cooker", "https://shop.example/products/a-washer"]
            responses = []
            for url, name in zip(urls, ("Cuisiniere LG F4V5VYP2T", "Lave-linge LG F4V5VYP2T 9 kg blanc")):
                response = Response()
                response.status_code = 200
                response._content = page(url=url, name=name)
                responses.append(response)
            seeds = [dict(retailer_id="shop", target_url=url, prepared_category="washing_machine") for url in urls]
            with patch("scripts.collect_seed_urls.requests.Session.get", side_effect=responses) as get, \
                    patch("scripts.collect_seed_urls.time.sleep"):
                report = collect_seeds(base, stage, seeds, [source()], root / "raw", root / "report.json",
                                       allowed_categories=("refrigerator", "dishwasher", "oven", "washing_machine"))
            self.assertEqual([call.args[0] for call in get.call_args_list], urls)
            self.assertEqual(report["retailers"][0]["counts"], {"scope_excluded": 1, "accepted": 1})
            self.assertEqual(report["retailers"][0]["outcomes"][0]["scope_reason"], "category_not_selected")
            with sqlite3.connect(stage) as db:
                self.assertEqual(db.execute("SELECT product_url FROM listings").fetchall(), [(urls[1],)])
            self.assertEqual(sha256(base.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
