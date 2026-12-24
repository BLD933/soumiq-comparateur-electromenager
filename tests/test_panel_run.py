"""Offline tests for scripts/panel_run.py (prepare/dedicated/coverage).

No network: dedicated is exercised only on gate-blocked retailers, which
must be rejected before any adapter import or request.
"""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.panel_run import main


def _source(slug, *, selected=True, rpm=20):
    return (
        f"[sources.{slug}]\n"
        f'retailer_id = "{slug}"\n'
        f'name = "{slug}"\n'
        f'source_url = "https://{slug}.example/"\n'
        f'source_type = "retailer"\n'
        f"allowed_requests_per_minute = {rpm}\n"
        f'parser_module = "appliance_compare.sources.{slug}"\n'
        f'has_traceable_history_endpoint = false\n'
        f'access_status = "verified_accessible"\n'
        f'retention_status = "user_reported_granted"\n'
        f"selected = {str(selected).lower()}\n\n"
    )


class PanelRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "sources.toml"
        self.config.write_text(
            _source("shop_a") + _source("shop_b") + _source("ded_shop")
            + _source("blocked_shop", selected=False) + _source("lowrate", rpm=5),
            encoding="utf-8",
        )
        self.panel = self.root / "panel.csv"
        self._write_panel([
            ("a1", "shop_a"), ("a2", "shop_a"), ("b1", "shop_b"),
            ("d1", "ded_shop"), ("x1", "blocked_shop"),
        ])

    def _write_panel(self, rows):
        with self.panel.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["listing_id", "retailer_id"])
            writer.writerows(rows)

    def _prepare(self):
        primary = self.root / "primary.csv"
        expected = self.root / "expected.json"
        code = main(["prepare", "--panel", str(self.panel), "--primary-out", str(primary),
                     "--expected-out", str(expected), "--config", str(self.config),
                     "--dedicated", "ded_shop"])
        self.assertEqual(code, 0)
        with primary.open(newline="", encoding="utf-8") as file:
            primary_rows = list(csv.DictReader(file))
        return primary_rows, json.loads(expected.read_text(encoding="utf-8"))

    def test_prepare_splits_primary_dedicated_and_gate_deferred(self):
        primary_rows, expected = self._prepare()
        self.assertEqual([r["listing_id"] for r in primary_rows], ["a1", "a2", "b1"])
        self.assertEqual(expected["primary"]["shop_a"]["expected_listings"], 2)
        self.assertEqual(expected["dedicated"]["ded_shop"]["expected_listings"], 1)
        self.assertEqual(expected["dedicated"]["ded_shop"]["panel_listings_refreshed"], 0)
        deferred = expected["deferred"]["blocked_shop"]
        self.assertEqual(deferred["expected_listings"], 1)
        self.assertIn("gate:", deferred["reason"])

    def test_prepare_rejects_duplicate_listing(self):
        self._write_panel([("a1", "shop_a"), ("a1", "shop_a")])
        with self.assertRaises(ValueError):
            self._prepare()

    def _report(self, directory, retailer_id, **extra):
        directory.mkdir(parents=True, exist_ok=True)
        payload = {"retailer_id": retailer_id, "request_status": "success",
                   "successful_parses": 1, "error": None}
        payload.update(extra)
        (directory / f"{retailer_id}.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_coverage_counts_skipped_today_and_dedicated_parses(self):
        _, expected = self._prepare()
        expected_path = self.root / "expected.json"
        reports = self.root / "reports"
        self._report(reports, "shop_a", successful_parses=2)
        self._report(reports, "shop_b", request_status="skipped",
                     successful_parses=0, skipped_listings=1)
        self._report(reports, "ded_shop", successful_parses=0, listing_count=3)
        out = self.root / "coverage.json"
        code = main(["coverage", "--expected", str(expected_path),
                     "--source-report-dir", str(reports), "--output", str(out),
                     "--fail-on-zero"])
        self.assertEqual(code, 0)
        coverage = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(coverage["ok"])
        self.assertEqual(coverage["retailers"]["shop_b"]["successful_today_listings"], 1)
        self.assertEqual(coverage["retailers"]["ded_shop"]["panel_listings_not_refreshed"], 1)
        self.assertIn("blocked_shop", coverage["deferred"])

    def test_zero_expected_dedicated_source_does_not_fail_guard(self):
        expected_path = self.root / "zero-expected.json"
        expected_path.write_text(json.dumps({"primary": {}, "dedicated": {
            "jumia": {"expected_listings": 0, "mode": "dedicated_discovery"}}, "deferred": {}}),
                                 encoding="utf-8")
        out = self.root / "zero-expected-coverage.json"
        code = main(["coverage", "--expected", str(expected_path),
                     "--source-report-dir", str(self.root / "missing-reports"),
                     "--output", str(out), "--fail-on-zero"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["ok"])

    def test_partial_failure_counts_verified_today_not_unattempted_skips(self):
        from scripts.panel_run import _successful_today
        self.assertEqual(_successful_today({"request_status": "failed", "successful_parses": 0,
                                           "skipped_listings": 122, "successful_today_listings": 122}), 122)
        self.assertEqual(_successful_today({"request_status": "failed", "successful_parses": 0,
                                           "skipped_listings": 122, "successful_today_listings": 0}), 0)

    def test_coverage_fail_on_zero_exit_code(self):
        self._prepare()
        reports = self.root / "reports"
        self._report(reports, "shop_a", successful_parses=1)
        base = ["coverage", "--expected", str(self.root / "expected.json"),
                "--source-report-dir", str(reports), "--output", str(self.root / "c.json")]
        self.assertEqual(main(base), 0)
        self.assertEqual(main(base + ["--fail-on-zero"]), 1)

    def test_dedicated_blocked_retailers_get_reports_without_network(self):
        reports = self.root / "dedicated_reports"
        code = main(["dedicated", "--config", str(self.config),
                     "--db", str(self.root / "catalog.sqlite"),
                     "--raw-dir", str(self.root / "raw"),
                     "--source-report-dir", str(reports),
                     "--retailers", "blocked_shop,lowrate",
                     "--panel", str(self.panel), "--max-per-category", "10"])
        self.assertEqual(code, 0)
        for retailer_id in ("blocked_shop", "lowrate"):
            report = json.loads((reports / f"{retailer_id}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["request_status"], "blocked")
            self.assertEqual(report["successful_parses"], 0)
        lowrate = json.loads((reports / "lowrate.json").read_text(encoding="utf-8"))
        self.assertIn("12/min ceiling", lowrate["error"])


if __name__ == "__main__":
    unittest.main()
