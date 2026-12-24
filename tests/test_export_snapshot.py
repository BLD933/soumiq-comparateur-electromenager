import csv
from pathlib import Path
import sqlite3
import tempfile
import unittest

from appliance_compare.schema import initialize_database
from scripts.export_snapshot import export_snapshot


class SnapshotExportTests(unittest.TestCase):
    def test_csv_preserves_unicode_integer_cents_nulls_and_original_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "catalog.sqlite"
            initialize_database(path)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO retailers VALUES ('r','Électro, Maroc','https://example.test/','retailer',NULL)")
                db.execute("""INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,raw_title,first_seen_at_utc,last_seen_at_utc)
                    VALUES ('l','r','model','https://example.test/l','Four\nencastrable','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')""")
                db.execute("""INSERT INTO price_observations VALUES ('o','l','2026-01-01T00:00:00Z',199900,NULL,NULL,
                    'available','https://example.test/l',NULL,'2026-01-01T00:00:00Z','fixture')""")
            original = path.read_bytes()
            output = root / "csv"
            counts = export_snapshot(path, output)
            with (output / "price_observations.csv").open(encoding="utf-8", newline="") as file:
                row = next(csv.DictReader(file))
            self.assertEqual((row["price_mad_cents"], row["struck_price_mad_cents"], row["raw_path"]), ("199900", "", ""))
            with (output / "retailers.csv").open(encoding="utf-8", newline="") as file:
                self.assertEqual(next(csv.DictReader(file))["name"], "Électro, Maroc")
            with (output / "listings.csv").open(encoding="utf-8", newline="") as file:
                self.assertEqual(next(csv.DictReader(file))["raw_title"], "Four\nencastrable")
            self.assertEqual(counts["price_observations"], 1)
            self.assertEqual(counts["price_labels"], 0)
            self.assertEqual(path.read_bytes(), original)

    def test_missing_database_is_not_created_or_existing_exports_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sentinel = root / "retailers.csv"
            sentinel.write_text("previous snapshot")
            with self.assertRaises(FileNotFoundError):
                export_snapshot(root / "missing.sqlite", root)
            self.assertEqual(sentinel.read_text(), "previous snapshot")
            self.assertFalse((root / "missing.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
