import json
import unittest

from bs4 import BeautifulSoup

from appliance_compare.sources.jumia import (
    _classify,
    _extract_product_data,
    _model_reference,
    _save_raw,
)


def _soup_with_jsonld(payload) -> BeautifulSoup:
    html = (
        "<html><head><title>fixture</title>"
        '<script type="application/ld+json">'
        + json.dumps(payload)
        + "</script></head><body></body></html>"
    )
    return BeautifulSoup(html, "html.parser")


class ClassifyTests(unittest.TestCase):
    def test_maps_appliance_slugs_to_categories(self):
        cases = {
            "https://www.jumia.ma/machine-a-laver-candy-gd49b10gc15.html": "washing_machines",
            "https://www.jumia.ma/lave-linge-bosch-wan28281.html": "washing_machines",
            "https://www.jumia.ma/lave-vaisselle-bosch-sms46ni20v.html": "dishwashers",
            "https://www.jumia.ma/refrigerateur-nexon-combine-380l.html": "refrigerators",
            "https://www.jumia.ma/refrigerateur-lg-gcb-287.html": "refrigerators",
            "https://www.jumia.ma/four-encastrable-bosch-hba534.html": "ovens",
            "https://www.jumia.ma/cuisiniere-gaz-4-feux-inox.html": "ovens",
            "https://www.jumia.ma/four-a-gaz-60cm.html": "ovens",
            "https://www.jumia.ma/four-electrique-45l.html": "ovens",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(_classify(url), expected)

    def test_dishwasher_slug_takes_precedence_over_washing(self):
        # "lave-vaisselle" must not be treated as a washing machine.
        url = "https://www.jumia.ma/lave-vaisselle-bosch.html"
        self.assertEqual(_classify(url), "dishwashers")

    def test_rejects_accessories_and_small_appliances(self):
        urls = [
            # aimant (magnet) for a refrigerator/dishwasher
            "https://www.jumia.ma/aimant-refrigerateur-deco.html",
            "https://www.jumia.ma/aimants-lave-vaisselle.html",
            # support-roulant (rolling stand) for a washing machine
            "https://www.jumia.ma/lave-vaisselle-support-roulant.html",
            "https://www.jumia.ma/machine-a-laver-support-roulant.html",
            # thermometre (thermometer)
            "https://www.jumia.ma/four-encastrable-thermometre-cuisine.html",
            "https://www.jumia.ma/refrigerateur-thermometre.html",
            # air-fryer (even if slug also mentions an oven type)
            "https://www.jumia.ma/air-fryer-four-electrique.html",
            "https://www.jumia.ma/friteuse-air-fryer-cuisiniere.html",
            # micro-ondes (microwave)
            "https://www.jumia.ma/micro-ondes-four-encastrable.html",
            "https://www.jumia.ma/refrigerateur-micro-ondes.html",
            # other accessory / mini markers listed in ACCESSORY_MARKERS
            "https://www.jumia.ma/machine-a-laver-portable-mini.html",
            "https://www.jumia.ma/mini-frigo-refrigerateur.html",
            "https://www.jumia.ma/filtre-machine-a-laver.html",
            "https://www.jumia.ma/housse-refrigerateur.html",
            "https://www.jumia.ma/outil-de-nettoage-gants-pour-lave-vaisselle.html",
            "https://www.jumia.ma/poele-passe-au-fourlave-vaisselle.html",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertIsNone(_classify(url))

    def test_rejects_non_product_and_non_html_urls(self):
        urls = [
            # category / landing URLs (no .html product suffix)
            "https://www.jumia.ma/mlp-electromenager/",
            "https://www.jumia.ma/mlp-electromenager/machine-a-laver/",
            "https://www.jumia.ma/maison-cuisine-jardin/",
            "https://www.jumia.ma/machine-a-laver",
            "https://www.jumia.ma/refrigerateur/",
            # .html only in the query string does not make it a product URL
            "https://www.jumia.ma/machine-a-laver/?redirect=x.html",
            # product-shaped URL with no major-appliance keyword
            "https://www.jumia.ma/smartphone-samsung-galaxy.html",
            "https://www.jumia.ma/television-55-pouces-4k.html",
            "https://www.jumia.ma/",
            "",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertIsNone(_classify(url))


    def test_saved_evidence_uses_observation_timestamp(self):
        import tempfile
        from pathlib import Path
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as tmp:
            observed = "2026-12-18T01:41:21Z"
            path = Path(_save_raw(Path(tmp), "jumia", "https://www.jumia.ma/x.html", b"<html/>", observed))
            metadata = json.loads(path.with_suffix(".json").read_text())
            self.assertEqual(metadata["collected_at_utc"], observed)
            self.assertEqual(metadata["sha256"], sha256(b"<html/>").hexdigest())
            self.assertEqual(path.parent.name, "2026-12-18")


class ExtractProductDataTests(unittest.TestCase):
    PRODUCT_URL = "https://www.jumia.ma/lave-vaisselle-bosch-sms46ni20v.html"

    def test_parses_graph_product_json_ld(self):
        payload = {
            "@context": "https://schema.org",
            "@graph": [
                {"@type": "WebSite", "name": "Jumia"},
                {"@type": "WebPage", "name": "Lave-vaisselle"},
                {
                    "@type": "Product",
                    "name": "Lave-Vaisselle Bosch SMS46NI20V Inox 14 Couverts",
                    "brand": {"@type": "Brand", "name": "Bosch"},
                    "sku": "SMS46NI20V",
                    "offers": {
                        "@type": "Offer",
                        "price": "3999.00",
                        "priceCurrency": "MAD",
                        "availability": "https://schema.org/InStock",
                    },
                },
            ],
        }
        result = _extract_product_data(_soup_with_jsonld(payload), self.PRODUCT_URL)
        self.assertEqual(
            result,
            {
                "name": "Lave-Vaisselle Bosch SMS46NI20V Inox 14 Couverts",
                "brand": "Bosch",
                "model_reference": "SMS46NI20V",
                "sku": "SMS46NI20V",
                "price_mad_cents": 399900,
                "availability_status": "available",
                "source_url": self.PRODUCT_URL,
            },
        )

    def test_parses_bare_product_json_ld(self):
        payload = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Machine A Laver Candy GD-49B10GC-15 Frontale 9 Kg",
            "brand": "Candy",
            "sku": "GD-49B10GC-15",
            "offers": {
                "@type": "Offer",
                "price": 3299.5,
                "priceCurrency": "MAD",
                "availability": "https://schema.org/OutOfStock",
            },
        }
        url = "https://www.jumia.ma/machine-a-laver-candy-gd-49b10gc-15.html"
        result = _extract_product_data(_soup_with_jsonld(payload), url)
        self.assertEqual(
            result,
            {
                "name": "Machine A Laver Candy GD-49B10GC-15 Frontale 9 Kg",
                "brand": "Candy",
                "model_reference": "GD-49B10GC-15",
                "sku": "GD-49B10GC-15",
                "price_mad_cents": 329950,
                "availability_status": "unavailable",
                "source_url": url,
            },
        )

    def test_price_in_mad_converted_to_cents(self):
        for price, expected_cents in [("4999", 499900), ("4999.00", 499900), ("0.99", 99), (1200, 120000)]:
            payload = {
                "@type": "Product",
                "name": "Refrigerateur Nexon 380L",
                "brand": {"name": "Nexon"},
                "sku": "NEX-380",
                "offers": {
                    "price": price,
                    "priceCurrency": "MAD",
                    "availability": "InStock",
                },
            }
            with self.subTest(price=price):
                result = _extract_product_data(
                    _soup_with_jsonld(payload), "https://www.jumia.ma/refrigerateur-nexon.html"
                )
                self.assertIsNotNone(result)
                self.assertEqual(result["price_mad_cents"], expected_cents)
                self.assertEqual(result["availability_status"], "available")

    def test_non_mad_price_is_not_treated_as_mad_cents(self):
        payload = {
            "@type": "Product",
            "name": "Four Encastrable Bosch HBA534",
            "offers": {"price": "100.00", "priceCurrency": "EUR", "availability": "InStock"},
        }
        result = _extract_product_data(
            _soup_with_jsonld(payload), "https://www.jumia.ma/four-encastrable-bosch.html"
        )
        self.assertIsNotNone(result)
        self.assertIsNone(result["price_mad_cents"])

    def test_offers_list_uses_first_offer(self):
        payload = {
            "@type": "Product",
            "name": "Cuisiniere Gaz 4 Feux",
            "offers": [
                {"price": "2500.00", "priceCurrency": "MAD", "availability": "InStock"},
                {"price": "2400.00", "priceCurrency": "MAD", "availability": "OutOfStock"},
            ],
        }
        result = _extract_product_data(
            _soup_with_jsonld(payload), "https://www.jumia.ma/cuisiniere-gaz.html"
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["price_mad_cents"], 250000)
        self.assertEqual(result["availability_status"], "available")

    def test_returns_none_without_product_json_ld(self):
        for html in [
            "<html><body><h1>No structured data</h1></body></html>",
            "<html><head><script type='text/javascript'>var x=1;</script></head></html>",
        ]:
            with self.subTest(html=html[:40]):
                soup = BeautifulSoup(html, "html.parser")
                self.assertIsNone(_extract_product_data(soup, self.PRODUCT_URL))

    def test_returns_none_for_malformed_or_non_product_json_ld(self):
        malformed = BeautifulSoup(
            '<html><head><script type="application/ld+json">{not json</script></head></html>',
            "html.parser",
        )
        self.assertIsNone(_extract_product_data(malformed, self.PRODUCT_URL))

        non_product = _soup_with_jsonld({"@type": "Article", "headline": "News"})
        self.assertIsNone(_extract_product_data(non_product, self.PRODUCT_URL))

        graph_without_product = _soup_with_jsonld(
            {"@graph": [{"@type": "WebSite", "name": "Jumia"}]}
        )
        self.assertIsNone(_extract_product_data(graph_without_product, self.PRODUCT_URL))


class ModelReferenceTests(unittest.TestCase):
    def test_extracts_bosch_style_token(self):
        self.assertEqual(
            _model_reference("Lave-Vaisselle Bosch SMS46NI20V Inox 14 Couverts"),
            "SMS46NI20V",
        )

    def test_extracts_hyphenated_candy_style_token(self):
        self.assertEqual(
            _model_reference("Machine A Laver Candy GD-49B10GC-15 Frontale 9 Kg"),
            "GD-49B10GC-15",
        )

    def test_returns_none_for_title_without_model_code(self):
        self.assertIsNone(_model_reference("Refrigerateur Nexon Combine Inox No Frost"))
        self.assertIsNone(_model_reference("Lave-Vaisselle Bosch Inox 14 Couverts"))
        self.assertIsNone(_model_reference("Machine A Laver Frontale Blanche"))

    def test_returns_none_for_empty_or_missing_name(self):
        self.assertIsNone(_model_reference(None))
        self.assertIsNone(_model_reference(""))

    def test_returns_first_candidate(self):
        self.assertEqual(
            _model_reference("Bosch SMS46NI20V remplace SMS46NI20V-B"),
            "SMS46NI20V",
        )


if __name__ == "__main__":
    unittest.main()
