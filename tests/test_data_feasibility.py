import tempfile
import unittest
from pathlib import Path

from appliance_compare.collection import collect_source, load_sources
from appliance_compare.normalize import normalize_capacity, normalize_listing, normalize_reference, normalize_text


ROOT = Path(__file__).resolve().parents[1]


class DataFeasibilityTests(unittest.TestCase):
    def test_missing_and_units_stay_explicit(self):
        self.assertIsNone(normalize_text(None))
        self.assertIsNone(normalize_capacity(None))
        self.assertEqual(normalize_capacity("8,5 kg"), 8.5)
        self.assertEqual(normalize_capacity("8500 g"), 8.5)
        self.assertEqual(normalize_capacity("750 ml"), 0.75)
        self.assertIsNone(normalize_capacity("-5 kg"))
        self.assertIsNone(normalize_capacity("8 kg / 5 kg"))
        self.assertEqual(normalize_capacity("355 L"), 355.0)
        self.assertEqual(normalize_reference("Réf. AB-123"), "refab123")
        listing = normalize_listing({"brand": "Électro", "capacity": None})
        self.assertIsNone(listing["capacity"])

    def test_sources_load_and_blocked_source_never_fetches_or_writes(self):
        sources = load_sources(ROOT / "config" / "sources.toml")
        self.assertEqual(len(sources), 25)
        slugs = {s["retailer_id"] for s in sources}
        self.assertIn("electroplanet", slugs)
        self.assertIn("electro_bousfiha", slugs)
        self.assertIn("biougnach", slugs)
        blocked = [s for s in sources if s["retailer_id"] == "electroplanet"][0]
        self.assertEqual(blocked["access_status"], "blocked_http_403")
        self.assertEqual(blocked["allowed_requests_per_minute"], 0)
        digitronics = [s for s in sources if s["retailer_id"] == "digitronics"][0]
        self.assertEqual(digitronics["access_status"], "blocked_http_403")
        self.assertFalse(digitronics["selected"])
        self.assertEqual(digitronics["allowed_requests_per_minute"], 0)
        with tempfile.TemporaryDirectory() as directory:
            report = collect_source(blocked, "2026-12-01T00:00:00Z", Path(directory) / "raw", Path(directory) / "db.sqlite")
            self.assertEqual(report.request_status, "blocked")
            self.assertEqual(report.availability_status, "collection_failed")
            self.assertIn("blocked_http_403", report.error)
            self.assertEqual(list(Path(directory).rglob("*")), [])


if __name__ == "__main__":
    unittest.main()
