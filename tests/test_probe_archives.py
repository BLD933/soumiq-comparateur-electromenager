"""Offline checks for bounded metadata probing; no archive requests in tests."""
from datetime import datetime
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts.probe_archives import (
    capture_span, enabled_retailers, fetch_metadata, parse_archive_response,
    query_plan, recent_indexes, run_probe,
)


class ArchiveProbeTests(unittest.TestCase):
    def test_enabled_domains_exclude_comparator_and_disabled_sources(self):
        config = {"sources": {
            "retailer": {"selected": True, "source_type": "retailer", "allowed_requests_per_minute": 20,
                         "source_url": "https://www.shop.ma/"},
            "comparator": {"selected": True, "source_type": "price_comparator", "allowed_requests_per_minute": 20},
            "disabled": {"selected": False, "source_type": "retailer", "allowed_requests_per_minute": 20},
            "blocked": {"selected": True, "source_type": "retailer", "allowed_requests_per_minute": 0},
        }}
        self.assertEqual(enabled_retailers(config), [
            {"retailer_id": "retailer", "domain": "shop.ma", "source_url": "https://www.shop.ma/"}])

    def test_recent_indexes_are_discovered_not_guessed_and_before_cutoff(self):
        def index(identifier, start):
            return {"id": identifier, "from": start, "cdx-api": f"https://index.commoncrawl.org/{identifier}-index"}
        rows = [index("CC-MAIN-2026-43", "2026-10-05T10:56:23"),
                index("CC-MAIN-2026-47", "2026-11-06T12:17:38"),
                index("CC-MAIN-2026-50", "2026-12-01T00:00:00"),
                index("CC-MAIN-2025-47", "2025-11-01T00:00:00")]
        available, selected = recent_indexes(json.dumps(rows).encode())
        self.assertEqual([row["id"] for row in available], ["CC-MAIN-2026-47", "CC-MAIN-2026-43"])
        self.assertEqual(len(selected), 2)

    def test_query_plan_covers_domains_before_older_index_and_rejects_cutoff(self):
        retailers = [{"retailer_id": "a", "domain": "a.ma"}, {"retailer_id": "b", "domain": "b.ma"}]
        indexes = [{"id": "recent", "cdx-api": "https://index.commoncrawl.org/recent-index"},
                   {"id": "prior", "cdx-api": "https://index.commoncrawl.org/prior-index"}]
        plan = query_plan(retailers, indexes)
        self.assertEqual([(row["retailer_id"], row["index_id"]) for row in plan],
                         [("a", None), ("b", None), ("a", "recent"), ("b", "recent"), ("a", "prior"), ("b", "prior")])
        for row in plan:
            params = parse_qs(urlsplit(row["url"]).query)
            self.assertEqual(params["matchType"], ["domain"])
            self.assertEqual(params["to"], ["20261125235959"])

    def test_only_explicit_empty_results_count_as_zero(self):
        self.assertEqual(parse_archive_response("wayback", 200, b"[]")["outcome"], "zero_results")
        self.assertEqual(parse_archive_response("commoncrawl_index", 404,
                         b'{"message":"No Captures found for: shop.ma"}')["outcome"], "zero_results")
        for service, status, body, expected in [
            ("wayback", 429, b"slow down", "http_error"),
            ("commoncrawl_index", 404, b"upstream unavailable", "http_error"),
            ("wayback", 200, b"<html>blocked</html>", "parse_error"),
            ("commoncrawl_index", 200, b"", "zero_results"),
        ]:
            self.assertEqual(parse_archive_response(service, status, body)["outcome"], expected)
        self.assertEqual(parse_archive_response("commoncrawl_index", 200, b"", True)["outcome"], "truncated_response")

    def test_capture_cutoff_is_strict_and_sample_span_is_not_daily_labels(self):
        body = json.dumps([["original", "timestamp"], ["https://shop.ma/a", "20261101000000"],
                           ["https://shop.ma/b", "20261125235959"],
                           ["https://shop.ma/c", "20261126000000"]]).encode()
        result = parse_archive_response("wayback", 200, body)
        self.assertEqual(result["outcome"], "captures")
        self.assertEqual(len(result["capture_metadata"]), 2)
        self.assertEqual(result["rejected_records"], 1)
        span = capture_span(result["capture_metadata"])
        self.assertTrue(span["sample_span_at_least_15_days"])
        self.assertEqual(span["distinct_capture_dates_in_sample"], 2)
        self.assertEqual(span["sample_last_timestamp"], "20261125235959")
        self.assertNotIn("usable_price_labels", span)

    def test_timeout_retains_empty_body_hash_and_never_becomes_zero_results(self):
        with tempfile.TemporaryDirectory() as directory:
            query = {"service": "wayback", "url": "https://web.archive.org/cdx/search/cdx", "retailer_id": "a"}
            with patch("scripts.probe_archives.subprocess.run", side_effect=subprocess.TimeoutExpired("curl", 8)) as call:
                result = fetch_metadata(query, 1, 1, Path(directory), time.monotonic() + 20, time.monotonic() - 2)
            self.assertEqual(result["outcome"], "timeout")
            self.assertEqual(result["body_sha256"], "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
            self.assertLessEqual(call.call_args.kwargs["timeout"], 8)
            self.assertTrue(Path(directory, "001_wayback_attempt1.metadata.json").exists())

    def test_expired_budget_skips_request_and_existing_evidence_refuses_rerun(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            with patch("scripts.probe_archives.subprocess.run") as call:
                self.assertIsNone(fetch_metadata({}, 1, 1, path, time.monotonic() - 1, time.monotonic()))
                call.assert_not_called()
            with self.assertRaises(FileExistsError):
                run_probe(path / "not-read.toml", path / "out.json", path, 270)
            with self.assertRaises(ValueError):
                run_probe(path / "not-read.toml", path / "out.json", path / "raw", 301)


if __name__ == "__main__":
    unittest.main()
