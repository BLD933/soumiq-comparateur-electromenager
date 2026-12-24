"""Panel-run helpers for the scheduled collection workflows.

Implements the three subcommands invoked by
``.github/workflows/daily-collect.yml`` and
``.github/workflows/daily-targeted-recheck.yml``:

- ``prepare``: split a fixed panel CSV into the primary selection consumed
  by ``collect_daily.py --refresh-known --listing-selection`` and an
  expected-coverage JSON. Dedicated and deferred retailers are excluded
  from the primary selection; primary retailers that fail the configured
  access gates are moved to deferred (gate reason recorded) because
  selection mode rejects gated sources outright.
- ``dedicated``: run the gated discovery adapters (goldvision,
  electroclub) excluded from the primary selection. A report is written
  for every retailer, including blocked ones; no request is made unless
  the config gates pass and the rate sustains the adapters' fixed 5s
  pacing (a 12/min ceiling).
- ``coverage``: compare expected retailers against per-source reports and
  record successful parses today. Listings skipped because already parsed
  today (refresh ``skipped`` reports) count as successful today. Exit 1
  only with ``--fail-on-zero`` when a failure is found.
"""

from __future__ import annotations

import argparse
import csv
import importlib
import inspect
import json
import sys
from collections import Counter
from pathlib import Path

# Support the documented direct script invocation from repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.collection import gate_error, load_sources, utc_now

DEDICATED_MIN_RPM = 12


def _parse_csv_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _read_panel(panel_path: Path) -> list[dict[str, str]]:
    with panel_path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    if not rows or not {"listing_id", "retailer_id"}.issubset(rows[0]):
        raise ValueError(f"{panel_path}: panel CSV must contain listing_id and retailer_id columns")
    cleaned, seen = [], set()
    for row in rows:
        listing_id = (row.get("listing_id") or "").strip()
        retailer_id = (row.get("retailer_id") or "").strip()
        if not listing_id or not retailer_id:
            raise ValueError(f"{panel_path}: panel row with empty listing_id or retailer_id")
        if listing_id in seen:
            raise ValueError(f"{panel_path}: duplicate listing_id {listing_id}")
        seen.add(listing_id)
        cleaned.append({"listing_id": listing_id, "retailer_id": retailer_id})
    return cleaned


def cmd_prepare(args: argparse.Namespace) -> int:
    config_path = Path(args.config)
    if not config_path.is_file():
        print(f"error: config not found: {config_path}", file=sys.stderr)
        return 2
    sources = {s["retailer_id"]: s for s in load_sources(config_path)}
    rows = _read_panel(Path(args.panel))
    counts = Counter(row["retailer_id"] for row in rows)
    dedicated = _parse_csv_list(args.dedicated)
    deferred_names = _parse_csv_list(args.deferred)

    deferred_expected: dict[str, dict] = {}
    for retailer_id in deferred_names:
        reason = "deferred_by_workflow"
        source = sources.get(retailer_id)
        if source is not None and gate_error(source):
            reason = f"deferred_by_workflow; gate: {gate_error(source)}"
        deferred_expected[retailer_id] = {
            "expected_listings": counts.get(retailer_id, 0),
            "mode": "deferred",
            "reason": reason,
        }
    dedicated_expected = {
        retailer_id: {
            "expected_listings": counts.get(retailer_id, 0),
            "mode": "dedicated_discovery",
            "panel_listings_refreshed": 0,
        }
        for retailer_id in dedicated
    }

    excluded = set(dedicated) | set(deferred_names)
    primary_rows, primary_expected = [], {}
    for row in rows:
        retailer_id = row["retailer_id"]
        if retailer_id in excluded:
            continue
        source = sources.get(retailer_id)
        gate = gate_error(source) if source is not None else "retailer not in config"
        if gate:
            entry = deferred_expected.setdefault(retailer_id, {
                "expected_listings": 0, "mode": "deferred", "reason": f"gate: {gate}"})
            entry["expected_listings"] += 1
            continue
        primary_rows.append(row)
        entry = primary_expected.setdefault(retailer_id, {
            "expected_listings": 0, "mode": "primary_refresh"})
        entry["expected_listings"] += 1

    primary_out = Path(args.primary_out)
    primary_out.parent.mkdir(parents=True, exist_ok=True)
    with primary_out.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["listing_id", "retailer_id"])
        writer.writeheader()
        writer.writerows(primary_rows)

    expected = {
        "panel_csv": str(args.panel),
        "generated_at_utc": utc_now(),
        "primary": primary_expected,
        "dedicated": dedicated_expected,
        "deferred": deferred_expected,
    }
    expected_out = Path(args.expected_out)
    expected_out.parent.mkdir(parents=True, exist_ok=True)
    expected_out.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"primary: {len(primary_rows)} listings across {len(primary_expected)} retailers")
    print(f"dedicated (discovery only, panel not refreshed): {sorted(dedicated_expected)}")
    print(f"deferred: {sorted(deferred_expected)}")
    return 0


def _blocked_report(retailer_id, source_url, run_at, reason, panel_listings, max_per_category):
    return {
        "retailer_id": retailer_id,
        "source_url": source_url,
        "run_at_utc": run_at,
        "mode": "dedicated_discovery",
        "max_per_category": max_per_category,
        "panel_listings": panel_listings,
        "panel_listings_refreshed_by_discovery": 0,
        "listing_count": 0,
        "observation_count": 0,
        "successful_parses": 0,
        "attempted_listings": 0,
        "request_status": "blocked",
        "error": reason,
    }


def cmd_dedicated(args: argparse.Namespace) -> int:
    sources = {s["retailer_id"]: s for s in load_sources(Path(args.config))}
    panel_counts = Counter(row["retailer_id"] for row in _read_panel(Path(args.panel)))
    report_dir = Path(args.source_report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    run_at = utc_now()
    db_path, raw_dir = Path(args.db), Path(args.raw_dir)

    for retailer_id in _parse_csv_list(args.retailers):
        panel_listings = panel_counts.get(retailer_id, 0)
        source = sources.get(retailer_id)
        if source is None:
            report = _blocked_report(retailer_id, "", run_at,
                                     "retailer not in config; no request made",
                                     panel_listings, args.max_per_category)
        elif gate_error(source):
            report = _blocked_report(retailer_id, source["source_url"], run_at,
                                     f"gate: {gate_error(source)}; no request made",
                                     panel_listings, args.max_per_category)
        elif DEDICATED_MIN_RPM > source["allowed_requests_per_minute"]:
            report = _blocked_report(
                retailer_id, source["source_url"], run_at,
                f"config rate {source['allowed_requests_per_minute']}/min below the "
                f"dedicated {DEDICATED_MIN_RPM}/min ceiling (fixed 5s pacing); no request made",
                panel_listings, args.max_per_category)
        else:
            try:
                adapter = importlib.import_module(source["parser_module"])
                kwargs = {}
                if "max_per_category" in inspect.signature(adapter.collect).parameters:
                    kwargs["max_per_category"] = args.max_per_category
                collected = adapter.collect(run_at, raw_dir, db_path, **kwargs)
                report = {
                    "retailer_id": retailer_id,
                    "source_url": source["source_url"],
                    "run_at_utc": run_at,
                    "mode": "dedicated_discovery",
                    "max_per_category": args.max_per_category,
                    "panel_listings": panel_listings,
                    "panel_listings_refreshed_by_discovery": 0,
                    "listing_count": collected.listing_count,
                    "observation_count": collected.observation_count,
                    "successful_parses": collected.listing_count,
                    "attempted_listings": collected.observation_count,
                    "request_status": collected.request_status,
                    "error": collected.error,
                }
            except Exception as exc:
                report = _blocked_report(retailer_id, source["source_url"], run_at,
                                         f"adapter failed: {type(exc).__name__}: {exc}",
                                         panel_listings, args.max_per_category)
                report["request_status"] = "failed"
        path = report_dir / f"{retailer_id}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{retailer_id}: {report['request_status']} "
              f"({report['successful_parses']} discovery parses; panel gap {panel_listings} not refreshed)")
    return 0


def _successful_today(report: dict) -> int:
    if "successful_today_listings" in report:
        return int(report["successful_today_listings"])
    successful = max(report.get("successful_parses") or 0, report.get("listing_count") or 0)
    if report.get("request_status") == "skipped":
        # Refresh skipped every selected listing because it was already
        # parsed successfully today (UTC); those count as today's parses.
        successful += report.get("skipped_listings") or 0
    return int(successful)


def cmd_coverage(args: argparse.Namespace) -> int:
    expected_path = Path(args.expected)
    if not expected_path.is_file():
        print(f"error: expected coverage file not found: {expected_path}", file=sys.stderr)
        return 2
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    report_dir = Path(args.source_report_dir)
    retailers, failures = {}, []
    for section in ("primary", "dedicated"):
        for retailer_id, spec in (expected.get(section) or {}).items():
            detail = {"mode": spec.get("mode", section),
                      "expected_listings": spec.get("expected_listings", 0)}
            if section == "dedicated":
                detail["panel_listings_not_refreshed"] = spec.get("expected_listings", 0)
            report_path = report_dir / f"{retailer_id}.json"
            if report_path.is_file():
                report = json.loads(report_path.read_text(encoding="utf-8"))
                detail.update({
                    "report_present": True,
                    "request_status": report.get("request_status"),
                    "successful_parses": report.get("successful_parses", report.get("listing_count", 0)),
                    "successful_today_listings": _successful_today(report),
                    "error": report.get("error"),
                })
            else:
                detail.update({"report_present": False, "request_status": None,
                               "successful_today_listings": 0, "error": "no source report"})
            detail["ok"] = (detail["expected_listings"] == 0
                            or detail["successful_today_listings"] > 0)
            if not detail["ok"]:
                failures.append(retailer_id)
            retailers[retailer_id] = detail
    output = {
        "generated_at_utc": utc_now(),
        "expected_file": str(args.expected),
        "source_report_dir": str(args.source_report_dir),
        "retailers": retailers,
        "deferred": expected.get("deferred") or {},
        "failures": failures,
        "ok": not failures,
    }
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for retailer_id, detail in sorted(retailers.items()):
        print(f"{retailer_id} [{detail['mode']}]: {'ok' if detail['ok'] else 'FAIL'} "
              f"successful_today={detail['successful_today_listings']} expected={detail['expected_listings']}")
    if failures:
        print(f"coverage failures: {', '.join(sorted(failures))}")
    if failures and args.fail_on_zero:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="split panel CSV into primary selection + expected coverage")
    prep.add_argument("--panel", type=Path, required=True)
    prep.add_argument("--primary-out", type=Path, required=True)
    prep.add_argument("--expected-out", type=Path, required=True)
    prep.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    prep.add_argument("--dedicated", default="")
    prep.add_argument("--deferred", default="")
    prep.set_defaults(func=cmd_prepare)

    ded = sub.add_parser("dedicated", help="run gated discovery adapters, one report per retailer")
    ded.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    ded.add_argument("--db", type=Path, required=True)
    ded.add_argument("--raw-dir", type=Path, required=True)
    ded.add_argument("--source-report-dir", type=Path, required=True)
    ded.add_argument("--retailers", required=True)
    ded.add_argument("--panel", type=Path, required=True)
    ded.add_argument("--max-per-category", type=int, default=10)
    ded.set_defaults(func=cmd_dedicated)

    cov = sub.add_parser("coverage", help="record per-retailer successful parses today vs expected")
    cov.add_argument("--expected", type=Path, required=True)
    cov.add_argument("--source-report-dir", type=Path, required=True)
    cov.add_argument("--output", type=Path, required=True)
    cov.add_argument("--fail-on-zero", action="store_true")
    cov.set_defaults(func=cmd_coverage)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
