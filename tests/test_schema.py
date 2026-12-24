import sqlite3
import tempfile
import unittest
from pathlib import Path

from appliance_compare.schema import initialize_database


class SchemaTests(unittest.TestCase):
    def test_initialization_creates_tables_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "catalog.sqlite"
            initialize_database(path)
            initialize_database(path)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({"retailers", "stores", "listings", "canonical_products", "price_observations", "price_labels", "model_predictions", "collection_runs"} <= tables)
                columns = {row[1] for row in db.execute("PRAGMA table_info(price_observations)")}
                self.assertIn("price_mad_cents", columns)

    def test_prices_reject_fractional_cents_zero_and_invalid_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.sqlite"
            initialize_database(path)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO retailers VALUES ('r', 'Retailer', 'https://example.test', 'retailer', NULL)")
                db.execute("""INSERT INTO listings(listing_id, retailer_id, source_product_id, product_url,
                              first_seen_at_utc, last_seen_at_utc) VALUES
                              ('l', 'r', 'sku', 'https://example.test/sku', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')""")
                statement = """INSERT INTO price_observations(observation_id, listing_id, observed_at_utc,
                    price_mad_cents, availability_status, source_url, collected_at_utc, parser_version)
                    VALUES (?, 'l', ?, ?, ?, 'https://example.test/sku', '2026-12-01T00:00:00Z', 'test')"""
                for price, status in [(12.5, 'available'), (0, 'available'), (-1, 'available'),
                                      (100, 'invented'), (None, 'available'), (100, 'collection_failed')]:
                    with self.subTest(price=price, status=status), self.assertRaises(sqlite3.IntegrityError):
                        db.execute(statement, ('invalid', '2026-12-01T00:00:00Z', price, status))
                db.execute(statement, ('valid', '2026-12-01T00:00:00Z', 1250, 'available'))
                db.execute(statement, ('missing', '2026-12-02T00:00:00Z', None, 'unknown'))
                self.assertEqual(db.execute("SELECT price_mad_cents FROM price_observations ORDER BY observation_id").fetchall(), [(None,), (1250,)])


if __name__ == "__main__":
    unittest.main()
