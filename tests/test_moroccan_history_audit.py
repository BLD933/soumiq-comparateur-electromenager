import csv
import hashlib
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from appliance_compare.schema import initialize_database
from scripts.audit_moroccan_history import audit_history, main, write_outputs

CONFIG = """
[sources.shop_a]
retailer_id = "shop_a"
name = "Shop A"
source_url = "https://shop-a.test/"
source_type = "retailer"
allowed_requests_per_minute = 20
parser_module = "appliance_compare.sources.shop_a"
access_status = "verified_accessible"
retention_status = "user_reported_granted"
selected = true

[sources.shop_b]
retailer_id = "shop_b"
name = "Shop B"
source_url = "https://shop-b.test/"
source_type = "retailer"
allowed_requests_per_minute = 20
parser_module = "appliance_compare.sources.shop_b"
access_status = "verified_accessible"
retention_status = "user_reported_granted"
selected = true

[sources.comparator]
retailer_id = "comparator"
name = "Comparator"
source_url = "https://comparator.test/"
source_type = "price_comparator"
allowed_requests_per_minute = 20
parser_module = "appliance_compare.sources.comparator"
access_status = "verified_accessible"
retention_status = "user_reported_granted"
selected = true
"""


def _days(start: str, count: int) -> list[str]:
    base = date.fromisoformat(start)
    return [(base + timedelta(days=i)).isoformat() for i in range(count)]


class MoroccanHistoryAuditTests(unittest.TestCase):
    def build(self, directory, observations, panel_rows, canonical=None):
        """observations: (listing_id, retailer, day, status, price) tuples."""
        root = Path(directory)
        db_path = root / "catalog.sqlite"
        initialize_database(db_path)
        retailers = {r for _, r, *_ in observations} | {r for _, r in panel_rows}
        with sqlite3.connect(db_path) as db:
            for rid in retailers:
                db.execute(
                    "INSERT INTO retailers VALUES (?,?,?,?,NULL)",
                    (rid, rid, f"https://{rid}.test/", "retailer"),
                )
            listing_retailer = {lid: rid for lid, rid, *_ in observations}
            listing_retailer.update({lid: rid for lid, rid in panel_rows})
            for lid, rid in listing_retailer.items():
                db.execute(
                    "INSERT INTO listings (listing_id, retailer_id, source_product_id, "
                    "canonical_product_id, product_url, first_seen_at_utc, last_seen_at_utc) "
                    "VALUES (?,?,'src',?,?,?,?)",
                    (lid, rid, (canonical or {}).get(lid), f"https://{rid}.test/{lid}",
                     "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
                )
            for i, (lid, _rid, day, status, price) in enumerate(observations):
                db.execute(
                    "INSERT INTO price_observations (observation_id, listing_id, observed_at_utc, "
                    "price_mad_cents, availability_status, source_url, collected_at_utc, parser_version) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (f"obs{i}", lid, f"{day}T01:00:00Z" if i % 2 == 0 else f"{day}T01:00:00.500000Z",
                     price, status, f"https://{listing_retailer[lid]}.test/{lid}",
                     f"{day}T01:00:00Z", f"{listing_retailer[lid]}_v1"),
                )
        panel = root / "panel.csv"
        with panel.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["listing_id", "retailer_id"])
            writer.writerows(panel_rows)
        config = root / "sources.toml"
        config.write_text(CONFIG, encoding="utf-8")
        return db_path, panel, config

    def test_global_gap_breaks_contract_and_is_reported_exactly(self):
        with tempfile.TemporaryDirectory() as td:
            obs = []
            for lid, rid in (("a1", "shop_a"), ("b1", "shop_b")):
                for day in _days("2026-01-01", 4) + _days("2026-01-10", 1):
                    obs.append((lid, rid, day, "available", 100000))
            db, panel, config = self.build(
                td, obs, [("a1", "shop_a"), ("b1", "shop_b")],
                canonical={"a1": "prod1", "b1": "prod1"})
            summary, rows, _r, daily, labels = audit_history(db, [panel], config)
            self.assertEqual(summary["decision"], "insufficient_history")
            self.assertEqual(summary["global_missing_dates"], _days("2026-01-05", 5))
            self.assertEqual(summary["contract_on_db_canonical"]["positive"], 0)
            self.assertEqual(summary["contract_on_db_canonical"]["negative"], 0)
            self.assertEqual(summary["continuity_support"]["max_longest_valid_run_days"], 4)
            by_id = {r["listing_id"]: r for r in rows}
            self.assertEqual(by_id["a1"]["missing_dates"], ";".join(_days("2026-01-05", 5)))
            self.assertEqual(len(labels), 10)

    def test_perfect_history_supports_positive_and_negative(self):
        with tempfile.TemporaryDirectory() as td:
            obs = []
            for lid, rid, prices in (
                ("a1", "shop_a", [100000] * 16),
                ("b1", "shop_b", [100000] * 16),
                ("a2", "shop_a", [200000] * 10 + [170000] * 6),
                ("b2", "shop_b", [200000] * 10 + [170000] * 6),
            ):
                for day, price in zip(_days("2026-01-01", 16), prices):
                    obs.append((lid, rid, day, "available", price))
            panel = [("a1", "shop_a"), ("b1", "shop_b"), ("a2", "shop_a"), ("b2", "shop_b")]
            db, panel_csv, config = self.build(
                td, obs, panel, canonical={"a1": "prod_neg", "b1": "prod_neg", "a2": "prod_pos", "b2": "prod_pos"})
            summary, rows, _r, _d, labels = audit_history(db, [panel_csv], config)
            self.assertEqual(summary["decision"], "supported")
            self.assertEqual(summary["global_missing_dates"], [])
            self.assertEqual(summary["contract_on_db_canonical"]["positive"], 10)
            self.assertEqual(summary["contract_on_db_canonical"]["negative"], 1)
            self.assertEqual(summary["continuity_support"]["listings_with_full_16day_valid_run"], 4)
            # main() exit code agrees, into a fresh output dir.
            code = main(["--db", str(db), "--panel", str(panel_csv), "--config", str(config),
                         "--output-dir", str(Path(td) / "out"), "--dedicated", "", "--deferred", ""])
            self.assertEqual(code, 0)

    def test_latest_per_day_semantics_invalid_and_unknown_break_runs(self):
        with tempfile.TemporaryDirectory() as td:
            obs = [
                ("a1", "shop_a", "2026-01-01", "available", 50000),
                # unavailable carrying a price is invalid price semantics.
                ("a1", "shop_a", "2026-01-02", "unavailable", 50000),
                ("a1", "shop_a", "2026-01-03", "unknown", None),
                ("a1", "shop_a", "2026-01-04", "unavailable", None),
                ("a1", "shop_a", "2026-01-05", "available", 50000),
            ]
            db, panel, config = self.build(td, obs, [("a1", "shop_a")])
            summary, rows, retailers, _d, _l = audit_history(db, [panel], config)
            row = rows[0]
            self.assertEqual(row["valid_days"], 3)
            self.assertEqual(row["invalid_price_days"], 1)
            self.assertEqual(row["unknown_days"], 1)
            self.assertEqual(row["longest_valid_run_days"], 2)
            self.assertEqual(summary["contract_on_db_canonical"]["canonical_products"], 0)
            # trailing valid run Jan4-Jan5 (2 days): Jan5 + (16-2) = Jan19
            self.assertEqual(retailers[0]["earliest_completion_if_perfect_daily_from_next_day"], "2026-01-19")

    def test_comparator_observations_do_not_extend_primary_span(self):
        with tempfile.TemporaryDirectory() as td:
            obs = [
                ("a1", "shop_a", "2026-01-02", "available", 50000),
                ("c1", "comparator", "2025-12-20", "available", 40000),
                ("c1", "comparator", "2026-01-05", "available", 40000),
            ]
            db, panel, config = self.build(td, obs, [("a1", "shop_a")])
            summary, _rows, _r, _d, _l = audit_history(db, [panel], config)
            self.assertEqual(summary["observation_span_primary"], {"start": "2026-01-02", "end": "2026-01-02"})

    def test_read_only_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            obs = [("a1", "shop_a", day, "available", 50000) for day in _days("2026-01-01", 3)]
            db, panel, config = self.build(td, obs, [("a1", "shop_a")])
            before = hashlib.sha256(db.read_bytes()).hexdigest()
            summary, rows, retailers, daily, labels = audit_history(db, [panel], config)
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)
            out = Path(td) / "out"
            write_outputs(out, summary, rows, retailers, daily, labels)
            self.assertTrue((out / "panel_listing_coverage.csv").exists())
            with self.assertRaises(FileExistsError):
                write_outputs(out, summary, rows, retailers, daily, labels)


if __name__ == "__main__":
    unittest.main()
