import sqlite3
import tempfile
import unittest
from pathlib import Path

from appliance_compare.schema import initialize_database
from scripts.build_snapshot import validate_snapshot


class SnapshotTests(unittest.TestCase):
    def test_missing_snapshot_is_not_created_by_check(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.sqlite"
            with self.assertRaises(FileNotFoundError):
                validate_snapshot(path)
            self.assertFalse(path.exists())

    def test_availability_price_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.sqlite"
            initialize_database(path)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO retailers VALUES ('r', 'Fixture', 'https://example.test', 'retailer', NULL)")
                db.execute("INSERT INTO listings (listing_id, retailer_id, source_product_id, product_url, first_seen_at_utc, last_seen_at_utc) VALUES ('l', 'r', 'source-l', 'https://example.test/l', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')")
                # An unavailable page may retain its observed displayed price for traceability.
                db.execute("INSERT INTO price_observations VALUES ('o_ok', 'l', '2026-01-01T00:00:00Z', 10000, NULL, NULL, 'unavailable', 'https://example.test/l', NULL, '2026-01-01T00:00:00Z', 'fixture-v1')")
                # The schema itself rejects contradictory available/collection_failed rows.
                for oid, price, status in [("o_bad1", None, "available"), ("o_bad2", 1000, "collection_failed")]:
                    with self.subTest(oid=oid), self.assertRaises(sqlite3.IntegrityError):
                        db.execute("INSERT INTO price_observations VALUES (?, 'l', '2026-01-02T00:00:00Z', ?, NULL, NULL, ?, 'https://example.test/l', NULL, '2026-01-02T00:00:00Z', 'fixture-v1')", (oid, price, status))
            self.assertIn("price_observations=1", validate_snapshot(path))

    def test_snapshot_preserves_data_and_rejects_bad_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.sqlite"
            initialize_database(path)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO retailers VALUES ('r', 'Fixture', 'https://example.test', 'retailer', NULL)")
                db.execute("INSERT INTO listings (listing_id, retailer_id, source_product_id, product_url, first_seen_at_utc, last_seen_at_utc) VALUES ('l', 'r', 'source-l', 'https://example.test/l', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')")
                db.execute("INSERT INTO price_observations VALUES ('o', 'l', '2026-01-01T00:00:00Z', 10000, NULL, NULL, 'available', 'https://example.test/l', NULL, '2026-01-01T00:00:00Z', 'fixture-v1')")
            before = path.read_bytes()
            self.assertIn("price_observations=1", validate_snapshot(path))
            self.assertEqual(path.read_bytes(), before)
            for field, value in [("observed_at_utc", "invalid"), ("observed_at_utc", "2026-01-01T00:00:00"), ("source_url", "https://")]:
                with self.subTest(field=field, value=value):
                    with sqlite3.connect(path) as db:
                        original = db.execute(f"SELECT {field} FROM price_observations").fetchone()[0]
                        db.execute(f"UPDATE price_observations SET {field} = ?", (value,))
                    with self.assertRaises(ValueError):
                        validate_snapshot(path)
                    with sqlite3.connect(path) as db:
                        db.execute(f"UPDATE price_observations SET {field} = ?", (original,))


if __name__ == "__main__":
    unittest.main()
