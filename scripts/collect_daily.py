"""Report feasibility failures without collecting from unapproved sources."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

# Support the documented direct script invocation from repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.collection import collect_source, gate_error, load_sources, utc_now, write_run_report
from appliance_compare.refresh import PARSER_VERSION, refresh_known_sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog.sqlite"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--report", type=Path, default=Path("data/processed/collection_runs/latest.json"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--listing-selection", type=Path, help="CSV with listing_id and retailer_id columns")
    parser.add_argument("--max-requests-per-source", type=int, help="hard HTTP request ceiling per source, including redirects")
    parser.add_argument("--max-selection-per-source", type=int, default=80, help="selection cap: max listings per retailer (default 80)")
    parser.add_argument("--max-selection-total", type=int, default=300, help="selection cap: max listings total (default 300)")
    parser.add_argument("--source-report-dir", type=Path, help="write one detailed JSON report per source")
    parser.add_argument("--refresh-known", action="store_true", help="refresh known URLs; resume completed daily primary-offer checks")
    parser.add_argument("--allow-same-day-recheck", action="store_true",
                        help="targeted reruns only: recheck selected listings even if parsed successfully today (UTC)")
    args = parser.parse_args(argv)

    sources = load_sources(args.config)
    run_at_utc = utc_now()
    if args.dry_run:
        decisions = [{"retailer_id": source["retailer_id"], "source_url": source["source_url"],
                      "reason": gate_error(source)} for source in sources]
        print(json.dumps({"dry_run": True, "gate_status": "failed" if any(row["reason"] for row in decisions) else "ready",
                          "sources": decisions}, ensure_ascii=False, indent=2))
        return 0

    if args.refresh_known:
        if args.listing_selection and not args.max_requests_per_source:
            parser.error("--listing-selection requires a positive --max-requests-per-source")
        if args.max_requests_per_source is not None and 1 > args.max_requests_per_source:
            parser.error("--max-requests-per-source must be positive")
        if 1 > args.max_selection_per_source:
            parser.error("--max-selection-per-source must be positive")
        if 1 > args.max_selection_total:
            parser.error("--max-selection-total must be positive")
        listing_ids = None
        selected_by_source = {}
        selected_sources = sources
        if args.listing_selection:
            with args.listing_selection.open(newline="", encoding="utf-8") as file:
                selections = list(csv.DictReader(file))
            if not selections or not {"listing_id", "retailer_id"}.issubset(selections[0]):
                parser.error("selection CSV must contain listing_id and retailer_id columns")
            for row in selections:
                listing_id, retailer_id = row["listing_id"].strip(), row["retailer_id"].strip()
                if not listing_id or not retailer_id:
                    parser.error("selection CSV contains an empty listing_id or retailer_id")
                selected_by_source.setdefault(retailer_id, []).append(listing_id)
            if len({listing for ids in selected_by_source.values() for listing in ids}) != len(selections):
                parser.error("selection CSV contains duplicate listing IDs")
            if len(selections) > args.max_selection_total or any(len(ids) > args.max_selection_per_source for ids in selected_by_source.values()):
                parser.error(f"selection is capped at {args.max_selection_per_source} listings per retailer and {args.max_selection_total} total")
            sources_by_id = {source["retailer_id"]: source for source in sources}
            for retailer_id in selected_by_source:
                if retailer_id not in sources_by_id or gate_error(sources_by_id[retailer_id]):
                    parser.error(f"selection source is not enabled by configured access/retention/rate gates: {retailer_id}")
            with sqlite3.connect(args.db) as db:
                for retailer_id, ids in selected_by_source.items():
                    placeholders = ",".join("?" for _ in ids)
                    existing = db.execute(f"SELECT listing_id FROM listings WHERE retailer_id=? AND listing_id IN ({placeholders})",
                                          [retailer_id, *ids]).fetchall()
                    if len(existing) != len(ids):
                        parser.error(f"selection contains unknown listings for {retailer_id}")
            listing_ids = {listing for ids in selected_by_source.values() for listing in ids}
            selected_sources = [sources_by_id[retailer_id] for retailer_id in selected_by_source]
        counts = {}
        reports = refresh_known_sources(selected_sources, args.raw_dir, args.db, args.report,
                                        listing_ids=listing_ids,
                                        max_requests_per_source=args.max_requests_per_source,
                                        request_counts=counts,
                                        allow_same_day_recheck=args.allow_same_day_recheck)
        if args.source_report_dir and listing_ids is not None:
            args.source_report_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(args.db) as db:
                for report in reports:
                    retailer_id = report.retailer_id
                    ids = selected_by_source[retailer_id]
                    placeholders = ",".join("?" for _ in ids)
                    dates = db.execute(
                        f"SELECT MIN(substr(observed_at_utc,1,10)),MAX(substr(observed_at_utc,1,10)) FROM price_observations "
                        f"WHERE listing_id IN ({placeholders}) AND parser_version=? AND observed_at_utc>=?",
                        [*ids, PARSER_VERSION, run_at_utc],
                    ).fetchone()
                    successful_today = db.execute(
                        f"SELECT COUNT(DISTINCT listing_id) FROM price_observations WHERE listing_id IN ({placeholders}) "
                        "AND parser_version=? AND substr(observed_at_utc,1,10)=? AND availability_status!='collection_failed'",
                        [*ids, PARSER_VERSION, report.run_at_utc[:10]],
                    ).fetchone()[0]
                    requested = len(ids)
                    detail = {"retailer_id": retailer_id, "source_url": report.source_url,
                              "run_at_utc": report.run_at_utc, "selected_listings": requested,
                              "http_requests": counts.get(retailer_id, 0), "attempted_listings": report.observation_count,
                              "successful_parses": report.listing_count,
                              "successful_today_listings": successful_today,
                              "failed_listings": report.observation_count - report.listing_count,
                              "skipped_listings": requested - report.observation_count,
                              "request_status": report.request_status, "error": report.error,
                              "observed_date_range_this_run": list(dates)}
                    path = args.source_report_dir / f"{retailer_id}.json"
                    path.write_text(json.dumps(detail, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(args.report)
        return 0 if reports and all(report.request_status in {"success", "skipped"} for report in reports) else 2

    reports = [collect_source(source, run_at_utc, args.raw_dir, args.db) for source in sources]
    for report in reports:
        status = report.request_status
        extra = f" - {report.error}" if report.error else ""
        print(f"{report.retailer_id}: {status} ({report.listing_count} listings, {report.observation_count} observations){extra}")
    write_run_report(args.report, reports)
    print(args.report)
    return 0 if all(report.request_status == "success" for report in reports) else 2


if __name__ == "__main__":
    raise SystemExit(main())
