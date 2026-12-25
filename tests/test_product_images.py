"""Source-page product image references and safe presentation fallbacks."""

from pathlib import Path
import tempfile
import unittest

from appliance_compare.app_data import load_product_images
from appliance_compare.presentation import product_picture
from scripts.extract_product_images import clean_image_url, extract_image_url, resolve_raw_path


class ProductImageExtractionTests(unittest.TestCase):
    def test_prefers_open_graph_product_image(self):
        body = (b'<meta property="og:image" content="https://cdn.example/a.webp">'
                b'<meta name="twitter:image" content="https://cdn.example/twitter.webp">')
        self.assertEqual(extract_image_url(body, "https://retailer.example/p/1"),
                         ("https://cdn.example/a.webp", "og:image"))

    def test_uses_json_ld_product_image_when_meta_is_absent(self):
        body = (b'<script type="application/ld+json">'
                b'{"@type":"Product","image":[{"url":"/images/a.jpg"}]}</script>')
        self.assertEqual(extract_image_url(body, "https://retailer.example/p/1"),
                         ("https://retailer.example/images/a.jpg", "json-ld-product"))

    def test_rejects_placeholders_and_insecure_urls(self):
        for url in ("https://retailer.example/placeholder/neutral.png",
                    "https://retailer.example/og-default.png",
                    "http://retailer.example/product.jpg",
                    "https://user:password@retailer.example/product.jpg"):
            with self.subTest(url=url):
                self.assertIsNone(clean_image_url(url, "https://retailer.example/p"))
        self.assertEqual(clean_image_url("/product.jpg?v=1", "https://retailer.example/p/1"),
                         "https://retailer.example/product.jpg?v=1")

    def test_raw_resolution_stays_inside_given_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "raw"
            (root / "retailer").mkdir(parents=True)
            raw = root / "retailer/page.html"
            raw.write_bytes(b"<html></html>")
            self.assertEqual(resolve_raw_path("data/raw/retailer/page.html", root), raw.resolve())
            self.assertIsNone(resolve_raw_path("../outside.html", root))

    def test_loader_only_accepts_remote_https_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "data/processed/run14_catalog"
            folder.mkdir(parents=True)
            (folder / "product_images.csv").write_text(
                "listing_id,image_url\na,https://cdn.example/a.webp\nb,http://cdn.example/b.jpg\n"
                "c,https://user:pass@cdn.example/c.jpg\n", encoding="utf-8")
            self.assertEqual(load_product_images(root, "run14"), {"a": "https://cdn.example/a.webp"})

    def test_picture_keeps_illustration_fallback_and_escapes_source_url(self):
        remote = product_picture("washing_machine", 'https://cdn.example/a.jpg?x="><img>')
        self.assertIn("class=\"appliance\"", remote)
        self.assertIn("class=\"product-photo\"", remote)
        self.assertNotIn('"><img>', remote)
        self.assertNotIn("product-photo", product_picture("washing_machine"))


if __name__ == "__main__":
    unittest.main()
