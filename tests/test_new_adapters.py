"""Offline tests for the ElectroExpert and N&N panel adapters.

No network: product parsing uses synthetic JSON-LD fixtures and collect()
runs against a fake session. These guard the phase-2 panel adapters added
2026-12-15 (seed collection in stage 3 already proved both parsers live).
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from appliance_compare.schema import initialize_database
from appliance_compare.sources import electroexpert, enandn

NN_URL = "https://enandn.com/fr/8-kg/882-machine-a-laver-samsung-ecobubble-ww80ta046ax1mf.html"
EE_URL = "https://electroexpert.ma/products/samsung-dw80h73ybff-lave-vaisselle"


def product_html(url, name="Machine a laver Samsung WW80TA046AX1MF", brand="Samsung", sku="WW80TA046AX1MF", price=4700, tax=None):
    offer = {"@type": "Offer", "priceCurrency": "MAD", "price": price, "availability": "https://schema.org/InStock"}
    if tax is not None:
        offer["valueAddedTaxIncluded"] = tax
    node = {"@type": "Product", "name": name, "brand": {"@type": "Brand", "name": brand}, "sku": sku, "url": url, "offers": offer}
    return ("\x3chtml\x3e\x3cbody\x3e\x3ch1\x3e" + name + "\x3c/h1\x3e\x3cscript type=\"application/ld+json\"\x3e" + json.dumps(node) + "\x3c/script\x3e\x3c/body\x3e\x3c/html\x3e").encode()


class FakeResponse:
    def __init__(self, status_code=200, content=b"", text=""):
        self.status_code = status_code
        self.content = content
        self.text = text or content.decode("utf-8", "replace")
        self.headers = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.requested = []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.requested.append(url)
        for needle, response in self.routes.items():
            if needle in url:
                return response
        return FakeResponse(404, b"not found")

    def close(self):
        pass


CATEGORY_HTML = (
    "\x3ca href=\"/fr/8-kg/882-machine-a-laver-samsung-ecobubble-ww80ta046ax1mf.html\"\x3ea\x3c/a\x3e"
    "\x3ca href=\"/fr/8-kg/999-autre.html?x=1\"\x3eq\x3c/a\x3e"
    "\x3ca href=\"https://enandn.com/fr/16-lave-vaisselle\"\x3ec\x3c/a\x3e"
).encode()


class ParserTests(unittest.TestCase):
    def test_enandn_parses_jsonld_product(self):
        parsed = enandn._parse_product(product_html(NN_URL), NN_URL)
        self.assertEqual(parsed["raw_brand"], "Samsung")
        self.assertEqual(parsed["raw_model"], "WW80TA046AX1MF")
        self.assertEqual(parsed["price_mad_cents"], 470000)
        self.assertEqual(parsed["availability_status"], "available")

    def test_electroexpert_parses_jsonld_product(self):
        parsed = electroexpert._parse_product(product_html(EE_URL, name="Lave-vaisselle Samsung DW80H73YBFF", sku="DW80H73YBFF"), EE_URL)
        self.assertEqual(parsed["raw_model"], "DW80H73YBFF")
        self.assertEqual(parsed["price_mad_cents"], 470000)

    def test_tax_exclusive_offer_rejected(self):
        with self.assertRaises(ValueError):
            enandn._parse_product(product_html(NN_URL, tax=False), NN_URL)

    def test_enandn_links_reject_query_and_category(self):
        links = enandn._product_links(CATEGORY_HTML, "https://enandn.com/fr/30-machine-a-laver-frontale", None)
        self.assertEqual(links, [NN_URL])


def three_link_category():
    hrefs = [NN_URL, "https://enandn.com/fr/8-kg/883-autre.html", "https://enandn.com/fr/8-kg/884-troisieme.html"]
    return "".join("\x3ca href=\"" + h + "\"\x3ex\x3c/a\x3e" for h in hrefs).encode()


class CollectStopTests(unittest.TestCase):
    def test_enandn_collect_stops_on_429(self):
        routes = {
            "robots.txt": FakeResponse(200, b"User-agent: *\nAllow: /\n"),
            "30-machine-a-laver-frontale": FakeResponse(200, three_link_category()),
            "882-machine": FakeResponse(200, product_html(NN_URL)),
            "883-autre": FakeResponse(429, b"slow down"),
        }
        session = FakeSession(routes)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "db.sqlite"
            initialize_database(db_path)
            with patch.object(enandn.requests, "Session", lambda: session), patch.object(enandn.time, "sleep", lambda *_a: None):
                report = enandn.collect("2026-12-15T00:00:00Z", Path(tmp) / "raw", db_path)
            self.assertEqual(report.listing_count, 1)
            self.assertEqual(report.request_status, "partial")
            self.assertEqual(sum("884-troisieme" in u for u in session.requested), 0)
            with sqlite3.connect(str(db_path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM listings").fetchone()[0], 1)

    def test_electroexpert_collect_robots_429_makes_no_further_requests(self):
        session = FakeSession({"robots.txt": FakeResponse(429, b"slow down")})
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "db.sqlite"
            initialize_database(db_path)
            with patch.object(electroexpert.requests, "Session", lambda: session), patch.object(electroexpert.time, "sleep", lambda *_a: None):
                report = electroexpert.collect("2026-12-15T00:00:00Z", Path(tmp) / "raw", db_path)
            self.assertEqual(report.request_status, "failed")
            self.assertEqual(report.listing_count, 0)
            self.assertEqual(len(session.requested), 1)
            self.assertIn("robots.txt", session.requested[0])


if __name__ == "__main__":
    unittest.main()