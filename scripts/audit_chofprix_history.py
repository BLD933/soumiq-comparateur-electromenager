"""Audit retained ChofPrix charts offline; never import offers or create labels.

The manifest records bounded research acquisition and unverified reuse rights.
Provider product identities and chart timestamps remain provider claims. No
network requests, timezone inference, stock imputation or price interpolation.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import csv
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup

HORIZONS = (15, 7, 3)
POINT_FIELDS = (
    "provider_product_url", "provider_title", "provider_reference", "category_hint",
    "merchant_name_raw", "provider_timestamp_raw", "provider_date", "price_raw",
    "price_mad_cents", "currency", "availability_status", "timestamp_timezone",
    "record_status", "rejection_reason", "point_index", "fetched_at_utc",
    "raw_path", "raw_sha256",
)


def parse_chart(body: bytes, page: dict) -> tuple[list[dict], str]:
    """Retain every chart entry, including rejected entries and original values."""
    soup = BeautifulSoup(body, "html.parser")
    products = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            product = json.loads(script.get_text())
        except (ValueError, TypeError):
            continue
        if (isinstance(product, dict) and product.get("@type") == "Product"
                and product.get("url") == page["source_url"]):
            products.append(product)
    product = products[0] if len(products) == 1 else {}
    offers = product.get("offers", {})
    currency = offers.get("priceCurrency", "") if isinstance(offers, dict) else ""
    charts = soup.select("[data-history]")
    if len(charts) != 1:
        return [], "missing_or_ambiguous_chart"
    try:
        points = json.loads(charts[0]["data-history"])
    except (ValueError, TypeError):
        return [], "malformed_chart"
    if not isinstance(points, list):
        return [], "malformed_chart"
    rows = []
    for index, point in enumerate(points):
        errors = []
        row = dict.fromkeys(POINT_FIELDS, "")
        row.update(
            provider_product_url=page["source_url"],
            provider_title=product.get("name", ""),
            provider_reference=product.get("sku", ""),
            category_hint=page.get("category_hint", ""),
            currency=currency, availability_status="unknown",
            timestamp_timezone="unknown", point_index=index,
            fetched_at_utc=page["fetched_at_utc"], raw_path=page["raw_path"],
            raw_sha256=page["sha256"],
        )
        if not isinstance(point, dict):
            errors.append("entry_not_object")
            point = {}
        merchant = point.get("merchant_name")
        stamp = point.get("collected_at")
        price = point.get("price")
        row.update(merchant_name_raw=merchant, provider_timestamp_raw=stamp, price_raw=price)
        if not isinstance(merchant, str) or not merchant.strip():
            errors.append("missing_merchant")
        try:
            if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", stamp):
                raise ValueError("unsupported provider timestamp")
            row["provider_date"] = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").date().isoformat()
        except ValueError:
            errors.append("invalid_or_unsupported_timestamp")
        try:
            if isinstance(price, bool) or not isinstance(price, (str, int, float)):
                raise ValueError("invalid price")
            cents = Decimal(str(price)) * 100
            if not cents.is_finite() or cents <= 0 or cents != cents.to_integral_value():
                raise ValueError("invalid price")
            row["price_mad_cents"] = int(cents)
        except (InvalidOperation, ValueError):
            errors.append("invalid_price")
        if currency != "MAD":
            errors.append("missing_or_non_MAD_product_currency")
        row["record_status"] = "rejected" if errors else "parsed_research_only"
        row["rejection_reason"] = ";".join(errors)
        rows.append(row)
    return rows, "parsed" if points else "observed_empty_chart"


def date_coverage(rows: list[dict]) -> list[dict]:
    """Count provider-local date runs per merchant, never across merchants."""
    groups = defaultdict(list)
    for row in rows:
        if row["record_status"] == "parsed_research_only":
            groups[row["provider_product_url"], row["merchant_name_raw"]].append(row)
    result = []
    for (product, merchant), points in sorted(groups.items()):
        days = sorted({datetime.fromisoformat(row["provider_date"]).date() for row in points})
        runs = []
        run = 0
        previous = None
        for day in days:
            run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
            runs.append(run)
            previous = day
        span = (days[-1] - days[0]).days + 1
        entry = {
            "provider_product_url": product, "merchant_name_raw": merchant,
            "parsed_points": len(points), "distinct_provider_dates": len(days),
            "first_provider_date": days[0].isoformat(), "last_provider_date": days[-1].isoformat(),
            "calendar_span_days": span, "missing_dates_in_span": span - len(days),
            "longest_consecutive_date_run": max(runs),
        }
        for horizon in HORIZONS:
            entry[f"date_complete_{horizon}d_windows"] = sum(run >= horizon + 1 for run in runs)
            entry[f"supported_{horizon}d_labels"] = 0
        result.append(entry)
    return result


def audit_manifest(manifest_path: Path, output_dir: Path) -> dict:
    """Verify retained bodies before exporting into a new directory."""
    if output_dir.exists():
        raise FileExistsError(f"Refusing existing output directory: {output_dir}")
    manifest_body = manifest_path.read_bytes()
    manifest = json.loads(manifest_body)
    pages = manifest["pages"]
    if not pages or len({page["source_url"] for page in pages}) != len(pages):
        raise ValueError("Manifest needs distinct, nonempty product pages")
    rows, page_results = [], []
    for page in pages:
        result = {"source_url": page["source_url"], "http_status": page.get("http_status")}
        if page.get("raw_path"):
            body = Path(page["raw_path"]).read_bytes()
            if sha256(body).hexdigest() != page["sha256"]:
                raise ValueError(f"Raw evidence hash mismatch: {page['raw_path']}")
        elif page.get("http_status") == 200:
            raise ValueError("Successful page lacks raw evidence")
        if page.get("http_status") != 200:
            result.update(status="request_failed", error=page.get("error", ""), chart_points=0)
        else:
            points, status = parse_chart(body, page)
            rows.extend(points)
            result.update(status=status, chart_points=len(points))
        page_results.append(result)
    coverage = date_coverage(rows)
    summary = {
        "audit_version": "chofprix_retained_chart_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": str(manifest_path), "input_manifest_sha256": sha256(manifest_body).hexdigest(),
        "permission_basis": manifest.get("permission_basis", "unknown"),
        "selection": manifest.get("selection", "unknown"),
        "pages": page_results, "chart_points": len(rows),
        "parsed_research_points": sum(row["record_status"] == "parsed_research_only" for row in rows),
        "rejected_points": sum(row["record_status"] == "rejected" for row in rows),
        "product_merchant_series": len(coverage), "network_requests": 0,
        "database_imports": 0, "canonical_assignments": 0,
        "date_complete_merchant_windows": {
            str(h): sum(row[f"date_complete_{h}d_windows"] for row in coverage) for h in HORIZONS
        },
        "supported_labels": {str(h): 0 for h in HORIZONS},
        "label_blockers": [
            "No historical availability in chart entries; current aggregate stock is not past stock.",
            "Timestamp timezone and historical retailer offer URLs are not supplied by charts.",
            "Provider product identities are unconfirmed, not independent human canonical assignments.",
            "Merchant date runs are not complete daily minima over a fixed selected retailer set.",
            "Shipping, coupons, tax comparability and dataset publication rights remain unverified.",
            "No interpolation, forward-fill or cross-merchant substitution is permitted.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    for filename, records, fields in (
        ("history_points.csv", rows, POINT_FIELDS),
        ("merchant_date_coverage.csv", coverage, tuple(coverage[0]) if coverage else (
            "provider_product_url", "merchant_name_raw", "distinct_provider_dates")),
    ):
        with (output_dir / filename).open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(records)
    with (output_dir / "summary.json").open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="Retained manifest; raw paths resolve from working directory")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    summary = audit_manifest(args.manifest, args.output_dir)
    print(json.dumps({key: summary[key] for key in (
        "chart_points", "parsed_research_points", "rejected_points", "product_merchant_series",
        "date_complete_merchant_windows", "supported_labels", "network_requests",
    )}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
