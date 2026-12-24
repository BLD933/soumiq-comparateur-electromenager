"""Offline historical evidence edges; fixtures are not provider observations."""
from datetime import date, timedelta
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import tempfile
import unittest

from scripts.audit_chofprix_history import audit_manifest, date_coverage, parse_chart

URL = "https://www.chofprix.ma/produit/fixture"


def chart(points, currency="MAD"):
    product = {"@type": "Product", "url": URL, "name": "Fixture", "sku": "FIXTURE",
               "offers": {"priceCurrency": currency, "availability": "https://schema.org/InStock"}}
    return (f'<script type="application/ld+json">{json.dumps(product)}</script>'
            f'<canvas data-history="{escape(json.dumps(points), quote=True)}"></canvas>').encode()


def page(body):
    return {"source_url": URL, "http_status": 200, "raw_path": "fixture.html",
            "sha256": sha256(body).hexdigest(), "fetched_at_utc": "2026-12-07T12:00:00Z"}


def point(day, merchant="Retailer", price="100.00"):
    return {"merchant_name": merchant, "collected_at": f"{day} 12:00:00", "price": price}


class ChofprixHistoryTests(unittest.TestCase):
    def test_current_stock_does_not_become_historical_stock_or_timezone(self):
        body = chart([point("2026-11-01", price="123.45")])
        rows, status = parse_chart(body, page(body))
        self.assertEqual(status, "parsed")
        self.assertEqual(rows[0]["price_mad_cents"], 12345)
        self.assertEqual(rows[0]["provider_timestamp_raw"], "2026-11-01 12:00:00")
        self.assertEqual(rows[0]["availability_status"], "unknown")
        self.assertEqual(rows[0]["timestamp_timezone"], "unknown")

    def test_bad_entries_are_retained_not_silently_dropped(self):
        points = [point("2026-02-30"), point("2026-11-01", price=True),
                  point("2026-11-01", price="NaN"), point("2026-11-01", price="0"),
                  point("2026-11-01", price="1.001"), "bad-entry"]
        body = chart(points)
        rows, _ = parse_chart(body, page(body))
        self.assertEqual([row["record_status"] for row in rows], ["rejected"] * 6)
        self.assertEqual(rows[2]["price_raw"], "NaN")
        self.assertEqual(date_coverage(rows), [])
        non_mad = chart([point("2026-11-01")], currency="EUR")
        self.assertIn("non_MAD", parse_chart(non_mad, page(non_mad))[0][0]["rejection_reason"])

    def test_different_merchants_and_duplicate_points_do_not_complete_a_window(self):
        points = [point("2026-11-01"), point("2026-11-01"), point("2026-11-03"),
                  point("2026-11-02", merchant="Other"), point("2026-11-04", merchant="Other")]
        body = chart(points)
        series = date_coverage(parse_chart(body, page(body))[0])
        self.assertTrue(all(row["date_complete_3d_windows"] == 0 for row in series))
        retailer = next(row for row in series if row["merchant_name_raw"] == "Retailer")
        self.assertEqual(retailer["distinct_provider_dates"], 2)
        self.assertEqual(retailer["missing_dates_in_span"], 1)
        self.assertEqual(retailer["longest_consecutive_date_run"], 1)

    def test_date_complete_windows_require_baseline_plus_horizon_and_are_not_labels(self):
        points = [point((date(2026, 11, 1) + timedelta(days=n)).isoformat()) for n in range(16)]
        body = chart(points)
        series = date_coverage(parse_chart(body, page(body))[0])[0]
        self.assertEqual(series["date_complete_15d_windows"], 1)
        self.assertEqual(series["date_complete_7d_windows"], 9)
        self.assertEqual(series["date_complete_3d_windows"], 13)
        self.assertEqual(series["supported_15d_labels"], 0)

    def test_empty_missing_and_malformed_charts_remain_distinct(self):
        self.assertEqual(parse_chart(chart([]), page(b""))[1], "observed_empty_chart")
        self.assertEqual(parse_chart(b"<html></html>", page(b""))[1], "missing_or_ambiguous_chart")
        self.assertEqual(parse_chart(b'<canvas data-history="broken"></canvas>', page(b""))[1], "malformed_chart")

    def test_manifest_hash_and_existing_output_protect_retained_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            body = chart([point("2026-11-01")])
            raw = root / "raw.html"
            raw.write_bytes(body)
            metadata = page(body)
            metadata["raw_path"] = str(raw)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"pages": [metadata]}))
            output = root / "audit"
            summary = audit_manifest(manifest, output)
            self.assertEqual(summary["supported_labels"], {"15": 0, "7": 0, "3": 0})
            self.assertEqual(summary["parsed_research_points"], 1)
            with self.assertRaises(FileExistsError):
                audit_manifest(manifest, output)
            raw.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                audit_manifest(manifest, root / "rejected")
            self.assertFalse((root / "rejected").exists())


if __name__ == "__main__":
    unittest.main()
