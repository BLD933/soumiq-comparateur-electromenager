"""One bounded, metadata-only archive probe; never imports offers or labels.

Run once from the repository root:
    .venv/bin/python scripts/probe_archives.py --budget-seconds 270

Selected, permitted-rate retailer domains (not comparators) receive domain-wide
Wayback and two freshly catalogued recent 2026 Common Crawl index queries before
any retry. Response samples are not exhaustive history or daily-price coverage.
Existing output/evidence paths are refused, including after a partial run.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import time
import tomllib
from urllib.parse import urlencode, urlsplit

CUTOFF = "20261126000000"
LAST_ALLOWED = "20261125235959"
CATALOG_URL = "https://index.commoncrawl.org/collinfo.json"
WAYBACK_URL = "https://web.archive.org/cdx/search/cdx"
BODY_LIMIT = 524288
REQUEST_SECONDS = 8.0
PACE_SECONDS = 1.0


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def enabled_retailers(config):
    result = []
    for key, source in config["sources"].items():
        if (not source.get("selected")
                or source.get("source_type") not in {"retailer", "retailer_catalogue", "marketplace"}
                or source.get("allowed_requests_per_minute", 0) <= 0):
            continue
        domain = (urlsplit(source["source_url"]).hostname or "").removeprefix("www.")
        if not domain:
            raise ValueError(f"Missing retailer domain: {key}")
        result.append({"retailer_id": key, "domain": domain, "source_url": source["source_url"]})
    return result


def recent_indexes(body):
    catalog = json.loads(body)
    if not isinstance(catalog, list):
        raise ValueError("Official index catalog is not a list")
    valid = []
    for row in catalog:
        if not isinstance(row, dict) or not re.fullmatch(r"CC-MAIN-2026-\d{2}", str(row.get("id", ""))):
            continue
        api = urlsplit(str(row.get("cdx-api", "")))
        if api.scheme != "https" or api.netloc != "index.commoncrawl.org":
            continue
        start = datetime.fromisoformat(row["from"]).replace(tzinfo=timezone.utc)
        if start >= datetime(2026, 11, 26, tzinfo=timezone.utc):
            continue
        valid.append(row)
    valid.sort(key=lambda row: row["from"], reverse=True)
    return valid, valid[:2]


def query_plan(retailers, indexes):
    # First cover every domain in both services; only then broaden CC indexes.
    plan = []
    for retailer in retailers:
        params = [("url", retailer["domain"]), ("matchType", "domain"), ("output", "json"),
                  ("fl", "original,timestamp,statuscode,mimetype,digest"),
                  ("filter", "statuscode:200"), ("filter", "mimetype:text/html"),
                  ("to", LAST_ALLOWED), ("collapse", "timestamp:8"), ("limit", "1000")]
        plan.append(dict(retailer, service="wayback", index_id=None,
                         url=WAYBACK_URL + "?" + urlencode(params)))
    for index in indexes:
        for retailer in retailers:
            params = [("url", retailer["domain"]), ("matchType", "domain"), ("output", "json"),
                      ("filter", "status:200"), ("filter", "mime:text/html"),
                      ("from", "20260101000000"), ("to", LAST_ALLOWED),
                      ("pageSize", "1"), ("page", "0")]
            plan.append(dict(retailer, service="commoncrawl_index", index_id=index["id"],
                             url=index["cdx-api"] + "?" + urlencode(params)))
    return plan


def parse_archive_response(service, status, body, truncated=False):
    """Distinguish returned captures, explicit empty results, and failed queries."""
    result = {"outcome": "http_error", "capture_metadata": [], "rejected_records": 0,
              "sample_incomplete": truncated, "parse_error": None}
    text = body.decode("utf-8", errors="replace")
    if (service == "commoncrawl_index" and status == 404
            and "no captures found for:" in text.casefold() and not truncated):
        result["outcome"] = "zero_results"
        return result
    if status != 200:
        return result
    if service == "commoncrawl_catalog":
        try:
            recent_indexes(body)
            result["outcome"] = "catalog_success" if not truncated else "truncated_response"
        except (ValueError, KeyError, TypeError) as exc:
            result.update(outcome="parse_error", parse_error=str(exc))
        return result
    try:
        if service == "wayback":
            rows = json.loads(text)
            if not isinstance(rows, list):
                raise ValueError("Wayback response is not a row list")
            if rows:
                if not isinstance(rows[0], list) or "timestamp" not in rows[0] or "original" not in rows[0]:
                    raise ValueError("Wayback response lacks expected columns")
                header = rows[0]
                records = [dict(zip(header, row, strict=True)) for row in rows[1:]]
            else:
                records = []
        else:
            lines = text.splitlines()
            if truncated and lines:
                lines = lines[:-1]  # Last line may have been cut mid-record.
            records = [json.loads(line) for line in lines if line.strip()]
        for record in records:
            timestamp = str(record.get("timestamp", ""))
            if not re.fullmatch(r"\d{14}", timestamp):
                raise ValueError("Capture timestamp missing or malformed")
            datetime.strptime(timestamp, "%Y%m%d%H%M%S")
            if timestamp >= CUTOFF:
                result["rejected_records"] += 1
                continue
            result["capture_metadata"].append(record)
        result["outcome"] = ("captures" if result["capture_metadata"] else
                             "truncated_response" if truncated else
                             "outside_cutoff" if result["rejected_records"] else "zero_results")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        result.update(outcome="parse_error", parse_error=str(exc))
    return result


def capture_span(records):
    timestamps = sorted({str(row["timestamp"]) for row in records})
    if not timestamps:
        return {"sample_first_timestamp": None, "sample_last_timestamp": None,
                "sample_span_days": None, "sample_span_at_least_15_days": False,
                "distinct_capture_dates_in_sample": 0}
    first = datetime.strptime(timestamps[0], "%Y%m%d%H%M%S")
    last = datetime.strptime(timestamps[-1], "%Y%m%d%H%M%S")
    days = (last - first).total_seconds() / 86400
    return {"sample_first_timestamp": timestamps[0], "sample_last_timestamp": timestamps[-1],
            "sample_span_days": round(days, 6), "sample_span_at_least_15_days": days >= 15,
            "distinct_capture_dates_in_sample": len({value[:8] for value in timestamps})}


def fetch_metadata(query, number, attempt, raw_dir, deadline, previous_end):
    delay = max(0.0, previous_end + PACE_SECONDS - time.monotonic())
    if time.monotonic() + delay + 0.25 >= deadline:
        return None
    time.sleep(delay)
    remaining = deadline - time.monotonic()
    hard_timeout = min(REQUEST_SECONDS, remaining - 0.1)
    if hard_timeout < 0.1:
        return None
    stem = raw_dir / f"{number:03d}_{query['service']}_attempt{attempt}"
    body_path = stem.with_suffix(".body")
    header_path = stem.with_suffix(".headers")
    # Empty files explicitly mean no response bytes retained, not an empty result.
    body_path.write_bytes(b"")
    header_path.write_bytes(b"")
    started = time.monotonic()
    entry = dict(query, request_number=number, attempt=attempt, requested_at_utc=utc_now(),
                 hard_timeout_seconds=round(hard_timeout, 3), response_status=None,
                 body_path=str(body_path), headers_path=str(header_path), error=None)
    command = ["curl", "--silent", "--show-error", "--retry", "0", "--proto", "=https",
               "--max-redirs", "0", "--connect-timeout", str(min(3, hard_timeout)),
               "--max-time", str(hard_timeout), "--max-filesize", str(BODY_LIMIT),
               "--user-agent", "ApplianceCompare-ArchiveFeasibility/1.0 (metadata-only academic probe)",
               "--output", str(body_path), "--dump-header", str(header_path),
               "--write-out", "%{http_code}", query["url"]]
    try:
        completed = subprocess.run(command, capture_output=True, timeout=hard_timeout, check=False)
        code = completed.stdout.decode(errors="replace").strip()
        entry["response_status"] = int(code) if code.isdigit() and int(code) else None
        entry["curl_exit_code"] = completed.returncode
        entry["error"] = completed.stderr.decode(errors="replace").strip() or None
        if completed.returncode == 28:
            entry["outcome"] = "timeout"
        elif completed.returncode not in (0, 63):
            entry["outcome"] = "network_error"
    except subprocess.TimeoutExpired as exc:
        entry.update(outcome="timeout", curl_exit_code=None, error=str(exc))
    body = body_path.read_bytes()
    headers = header_path.read_bytes()
    truncated = entry.get("curl_exit_code") == 63 or len(body) >= BODY_LIMIT
    if "outcome" not in entry:
        entry.update(parse_archive_response(query["service"], entry["response_status"], body, truncated))
    entry.setdefault("capture_metadata", [])
    entry.setdefault("sample_incomplete", truncated)
    entry.update(body_sha256=sha256(body).hexdigest(), body_bytes=len(body),
                 headers_sha256=sha256(headers).hexdigest(), received_at_utc=utc_now(),
                 elapsed_seconds=round(time.monotonic() - started, 3))
    # Capture metadata spans refer to returned samples, never to complete coverage.
    entry.update(capture_span(entry["capture_metadata"]))
    stem.with_suffix(".metadata.json").write_text(json.dumps(entry, indent=2) + "\n")
    return entry


def run_probe(config_path, output, raw_dir, budget_seconds):
    if not 1 <= budget_seconds <= 290:
        raise ValueError("Budget must be between 1 and 290 seconds (absolute assignment cap: 300)")
    if output.exists() or raw_dir.exists():
        raise FileExistsError("Final probe output/evidence already exists; refusing another network run")
    config_bytes = config_path.read_bytes()
    retailers = enabled_retailers(tomllib.loads(config_bytes.decode()))
    if not retailers:
        raise ValueError("No enabled retailer domains")
    raw_dir.mkdir(parents=True)
    started = time.monotonic()
    deadline = started + budget_seconds
    report = {"probe_version": "bounded_archive_metadata_final_v1", "started_at_utc": utc_now(),
              "source_config": str(config_path), "source_config_sha256": sha256(config_bytes).hexdigest(),
              "intended_scope": retailers, "requests": [], "unattempted_queries": [],
              "bounds": {"total_budget_seconds": budget_seconds, "per_request_hard_timeout_seconds": REQUEST_SECONDS,
                         "minimum_interrequest_delay_seconds": PACE_SECONDS, "maximum_retries_per_query": 1,
                         "maximum_response_bytes": BODY_LIMIT, "redirects_followed": False,
                         "wayback_capture_end_inclusive": LAST_ALLOWED, "wayback_capture_start": "unbounded",
                         "wayback_row_limit": 1000, "wayback_daily_timestamp_collapse": True,
                         "commoncrawl_capture_start": "20260101000000", "commoncrawl_pages_per_index_domain": 1},
              "official_index_catalog": {"status": "not_retrieved", "available_2026_indexes": [], "selected_indexes": []}}
    previous_end = started - PACE_SECONDS
    catalog_query = {"service": "commoncrawl_catalog", "url": CATALOG_URL, "retailer_id": None, "index_id": None}

    def execute(query, attempt):
        nonlocal previous_end
        entry = fetch_metadata(query, len(report["requests"]) + 1, attempt, raw_dir, deadline, previous_end)
        if entry is not None:
            report["requests"].append(entry)
            previous_end = time.monotonic()
        return entry

    catalog = execute(catalog_query, 1)
    if catalog and (catalog["outcome"] == "timeout" or catalog["response_status"] == 429):
        time.sleep(min(2, max(0, deadline - time.monotonic())))
        retry = execute(catalog_query, 2)
        if retry is not None:
            catalog = retry
    indexes = []
    if catalog and catalog["outcome"] == "catalog_success":
        available, indexes = recent_indexes(Path(catalog["body_path"]).read_bytes())
        report["official_index_catalog"].update(status="catalog_success_not_capture_coverage",
                                               available_2026_indexes=available, selected_indexes=indexes)
    elif catalog:
        report["official_index_catalog"]["status"] = catalog["outcome"]
    if not indexes:
        report["unattempted_queries"].append({"service": "commoncrawl_index", "reason": "no_verified_recent_2026_index_endpoint"})
    retries = []
    for query in query_plan(retailers, indexes):
        entry = execute(query, 1)
        if entry is None:
            report["unattempted_queries"].append(dict(query, reason="total_budget_exhausted"))
        elif entry["outcome"] == "timeout" or entry["response_status"] == 429:
            retries.append(query)
    # Broad first-pass domain/index coverage takes priority over every query retry.
    for query in retries:
        time.sleep(min(2, max(0, deadline - time.monotonic())))
        if execute(query, 2) is None:
            report["unattempted_queries"].append(dict(query, attempt=2, reason="total_budget_exhausted"))
    summaries = []
    all_records = []
    for retailer in retailers:
        entries = [row for row in report["requests"] if row["retailer_id"] == retailer["retailer_id"]]
        records = [record for row in entries for record in row["capture_metadata"]]
        all_records.extend(records)
        summaries.append(dict(retailer, requests=len(entries), outcomes=dict(Counter(row["outcome"] for row in entries)),
                              metadata_records_in_received_samples=len(records), **capture_span(records)))
    report.update(finished_at_utc=utc_now(), elapsed_seconds=round(time.monotonic() - started, 3),
                  decision="no_validated_historical_offers_or_daily_labels", domain_results=summaries,
                  request_outcomes=dict(Counter(row["outcome"] for row in report["requests"])),
                  counts={"actual_http_requests": len(report["requests"]),
                          "metadata_records_in_received_samples_including_retries": len(all_records),
                          "unique_url_timestamp_captures_in_samples": len({(row.get("url", row.get("original")), row["timestamp"]) for row in all_records}),
                          "snapshots_fetched": 0, "validated_historical_price_observations": 0,
                          "usable_price_labels": 0, "known_15_day_outcomes": 0},
                  limitations=["Timeouts, HTTP errors, unattempted and truncated queries do not establish absent history.",
                               "Catalog success establishes index availability only, never retailer capture coverage.",
                               "Spans describe returned bounded samples, not exhaustive domain or per-product coverage.",
                               "Domain capture rows may be non-product pages; identity, primary price, availability, currency/tax and retention permission are not validated.",
                               "A span of at least 15 days is not usable daily labels: every fixed selected retailer needs valid checks for each required daily minimum.",
                               "No snapshots imported, no matching confirmations created, no existing catalog or annotation changed."])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output", type=Path, default=Path("data/processed/archive_probe_final.json"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/archive_probe_final"))
    parser.add_argument("--budget-seconds", type=float, default=270)
    args = parser.parse_args(argv)
    report = run_probe(args.config, args.output, args.raw_dir, args.budget_seconds)
    print(json.dumps({key: report[key] for key in ("elapsed_seconds", "counts", "request_outcomes", "decision")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
