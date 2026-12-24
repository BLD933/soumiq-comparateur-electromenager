"""Link newly accepted seed offers to the 632 exact-model anchors.

The output is a provisional pair-review queue only. Exact model equality is
not promoted to an independent human confirmation or a canonical assignment.
The collection report restricts candidates to listings accepted by the current
seed run, so pre-existing catalog rows are not relabeled as new acquisitions.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.normalize import normalize_reference, normalize_text
from scripts.build_second_retailer_queue import reference_variants

RULE_VERSION = "second_retailer_collected_links_v1"

FIELDS = (
    "target_listing_id",
    "target_retailer_id",
    "target_brand",
    "target_category",
    "target_model",
    "target_price_mad_cents",
    "target_availability_status",
    "target_evidence_status",
    "target_observed_at_utc",
    "target_product_url",
    "target_evidence_sha256",
    "target_raw_path",
    "target_is_usable_available_offer",
    "candidate_listing_id",
    "candidate_retailer_id",
    "candidate_brand",
    "candidate_category",
    "candidate_model",
    "candidate_prepared_reference",
    "candidate_price_mad_cents",
    "candidate_availability_status",
    "candidate_is_usable_available_offer",
    "candidate_observed_at_utc",
    "candidate_product_url",
    "candidate_observation_id",
    "candidate_collected_at_utc",
    "candidate_source_url",
    "candidate_evidence_status",
    "candidate_evidence_sha256",
    "candidate_raw_path",
    "matched_reference",
    "candidate_is_positive_priced",
    "match_status",
    "review_status",
    "review_notes",
)


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(FIELDS), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def positive_price(value: str) -> bool:
    try:
        return int(value) > 0
    except (TypeError, ValueError):
        return False


def usable_available(row: dict[str, str]) -> bool:
    return (
        row.get("availability_status") == "available"
        and positive_price(row.get("price_mad_cents", ""))
        and row.get("evidence_status") == "verified"
    )


def load_latest_evidence(db_path: Path, listing_ids: set[str], project_root: Path) -> dict[str, dict[str, str]]:
    if not listing_ids:
        return {}
    placeholders = ",".join("?" for _ in listing_ids)
    query = f"""
        SELECT l.listing_id, l.retailer_id, l.product_url, l.raw_title, l.raw_brand, l.raw_model,
               r.source_type, o.observation_id, o.observed_at_utc, o.collected_at_utc,
               o.price_mad_cents, o.availability_status, o.source_url, o.raw_path
        FROM listings AS l
        JOIN retailers AS r USING (retailer_id)
        LEFT JOIN price_observations AS o ON o.observation_id = (
            SELECT p.observation_id FROM price_observations AS p
            WHERE p.listing_id = l.listing_id
            ORDER BY p.observed_at_utc DESC, p.observation_id DESC LIMIT 1
        )
        WHERE l.listing_id IN ({placeholders})
    """
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute(query, sorted(listing_ids))]
    result = {}
    for row in rows:
        raw_path = row.get("raw_path") or ""
        evidence_status = "missing"
        evidence_sha256 = ""
        if raw_path:
            path = (project_root / raw_path).resolve()
            if path.is_relative_to(project_root) and path.is_file():
                evidence_sha256 = file_sha256(path)
                sidecar = path.with_suffix(".json")
                try:
                    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
                    valid = (
                        metadata.get("sha256") == evidence_sha256
                        and metadata.get("status_code", 200) == 200
                        and metadata.get("response_url", row.get("source_url")) == row.get("source_url")
                    )
                except (OSError, ValueError):
                    valid = False
                evidence_status = "verified" if valid else "sidecar_mismatch"
        row["evidence_status"] = evidence_status
        row["evidence_sha256"] = evidence_sha256
        result[row["listing_id"]] = row
    return result


def verify_export_evidence(row: dict[str, str], project_root: Path) -> tuple[str, str]:
    raw_path = row.get("raw_path") or ""
    expected = row.get("evidence_sha256") or ""
    path = (project_root / raw_path).resolve()
    if not raw_path or not expected or not path.is_relative_to(project_root) or not path.is_file():
        return "missing", ""
    actual = file_sha256(path)
    return ("verified" if actual == expected else "mismatch"), actual


def build_links(db_path: Path, target_path: Path, report_path: Path, scoped_path: Path, output_dir: Path) -> dict:
    if output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {output_dir}")
    targets = read_csv(target_path)
    targets = [row for row in targets if row.get("priority") == "1_explicit_model_clean"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    accepted_ids = {
        outcome["listing_id"]
        for retailer in report.get("retailers", [])
        for outcome in retailer.get("outcomes", [])
        if outcome.get("status") == "accepted" and outcome.get("listing_id")
    }
    target_ids = {row.get("listing_id", "") for row in targets}
    project_root = Path(__file__).resolve().parents[1]
    latest_by_listing = load_latest_evidence(db_path, accepted_ids | target_ids, project_root)
    missing_targets = sorted(target_ids - latest_by_listing.keys())
    present_targets = [row for row in targets if row.get("listing_id") in latest_by_listing]
    missing_accepted = sorted(accepted_ids - latest_by_listing.keys())
    if missing_accepted:
        raise ValueError(f"accepted listings are missing from staging database: {missing_accepted[:5]}")
    scoped_rows = [row for row in read_csv(scoped_path) if row.get("listing_id") in accepted_ids]
    scoped_by_key: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    for row in scoped_rows:
        if row.get("scope_status") != "in_scope":
            continue
        key = (
            normalize_text(row.get("normalized_brand")) or "",
            normalize_text(row.get("prepared_category")) or "",
            normalize_reference(row.get("prepared_reference")) or "",
        )
        if all(key):
            scoped_by_key.setdefault(key, []).append(row)

    links: list[dict[str, str]] = []
    for target in present_targets:
        target_offer = latest_by_listing[target["listing_id"]]
        target_evidence_status, target_evidence_sha256 = verify_export_evidence(target, project_root)
        brand = normalize_text(target.get("normalized_brand")) or ""
        category = normalize_text(target.get("normalized_category")) or ""
        for reference in reference_variants(target):
            for candidate in scoped_by_key.get((brand, category, reference), ()):
                if candidate.get("retailer_id") == target.get("retailer_id"):
                    continue
                candidate_offer = latest_by_listing[candidate["listing_id"]]
                if candidate_offer.get("source_type") != "retailer":
                    continue
                links.append({
                    "target_listing_id": target.get("listing_id", ""),
                    "target_retailer_id": target.get("retailer_id", ""),
                    "target_brand": target.get("normalized_brand", ""),
                    "target_category": target.get("normalized_category", ""),
                    "target_model": target.get("raw_model", ""),
                    "target_price_mad_cents": target_offer.get("price_mad_cents") or target.get("price_mad_cents", ""),
                    "target_availability_status": target_offer.get("availability_status") or "",
                    "target_evidence_status": target_evidence_status,
                    "target_observed_at_utc": target_offer.get("observed_at_utc") or target.get("observed_at_utc", ""),
                    "target_product_url": target_offer.get("product_url") or target.get("product_url", ""),
                    "target_evidence_sha256": target_evidence_sha256,
                    "target_raw_path": target.get("raw_path", ""),
                    "target_is_usable_available_offer": str(int(
                        target_evidence_status == "verified"
                        and target_offer.get("availability_status") == "available"
                        and positive_price(target_offer.get("price_mad_cents") or target.get("price_mad_cents", ""))
                    )),
                    "candidate_listing_id": candidate.get("listing_id", ""),
                    "candidate_retailer_id": candidate.get("retailer_id", ""),
                    "candidate_brand": candidate.get("normalized_brand", ""),
                    "candidate_category": candidate.get("prepared_category", ""),
                    "candidate_model": candidate.get("raw_model", ""),
                    "candidate_prepared_reference": candidate.get("prepared_reference", ""),
                    "candidate_price_mad_cents": candidate_offer.get("price_mad_cents") or "",
                    "candidate_availability_status": candidate_offer.get("availability_status") or "",
                    "candidate_observed_at_utc": candidate_offer.get("observed_at_utc") or "",
                    "candidate_product_url": candidate_offer.get("product_url") or "",
                    "candidate_observation_id": candidate_offer.get("observation_id") or "",
                    "candidate_collected_at_utc": candidate_offer.get("collected_at_utc") or "",
                    "candidate_source_url": candidate_offer.get("source_url") or "",
                    "candidate_evidence_status": candidate_offer.get("evidence_status", "missing"),
                    "candidate_evidence_sha256": candidate_offer.get("evidence_sha256") or "",
                    "candidate_raw_path": candidate_offer.get("raw_path") or "",
                    "matched_reference": reference,
                    "candidate_is_positive_priced": str(int(positive_price(candidate_offer.get("price_mad_cents") or ""))),
                    "candidate_is_usable_available_offer": str(int(usable_available(candidate_offer))),
                    "match_status": "provisional_exact_reference_lead",
                    "review_status": "not_started",
                    "review_notes": "",
                })

    deduped = {}
    for row in links:
        deduped[(row["target_listing_id"], row["candidate_listing_id"])] = row
    links = sorted(deduped.values(), key=lambda row: (row["target_listing_id"], row["candidate_retailer_id"], row["candidate_listing_id"]))
    priced = [
        row for row in links
        if row["candidate_is_usable_available_offer"] == "1"
        and row["target_is_usable_available_offer"] == "1"
    ]
    evidence_verified = [
        row for row in links
        if row["target_evidence_status"] == "verified"
        and row["candidate_evidence_status"] == "verified"
    ]

    output_dir.mkdir(parents=True, exist_ok=False)
    all_output = output_dir / "collected_pair_leads.csv"
    priced_output = output_dir / "priced_usable_pair_leads.csv"
    write_csv(all_output, links)
    write_csv(priced_output, priced)
    summary = {
        "status": "provisional_links_built",
        "rule_version": RULE_VERSION,
        "network_requests": 0,
        "inputs": {
            "targets_path": str(target_path),
            "targets_sha256": file_sha256(target_path),
            "collection_report": str(report_path),
            "collection_report_sha256": file_sha256(report_path),
            "scoped_listings": str(scoped_path),
            "scoped_listings_sha256": file_sha256(scoped_path),
            "staging_database": str(db_path),
            "staging_database_sha256": file_sha256(db_path),
        },
        "counts": {
            "target_count": len(targets),
            "targets_missing_from_staging_database": len(missing_targets),
            "accepted_new_listing_count": len(accepted_ids),
            "accepted_new_in_scope_listing_count": sum(row.get("scope_status") == "in_scope" for row in scoped_rows),
            "provisional_pair_links": len(links),
            "targets_with_links": len({row["target_listing_id"] for row in links}),
            "both_evidence_files_verified_pair_links": len(evidence_verified),
            "priced_usable_pair_links": len(priced),
            "targets_with_priced_usable_links": len({row["target_listing_id"] for row in priced}),
            "independently_confirmed_products": 0,
            "canonical_assignments_created": 0,
        },
        "by_candidate_retailer": dict(sorted(Counter(row["candidate_retailer_id"] for row in links).items())),
        "by_category": dict(sorted(Counter(row["target_category"] for row in links).items())),
        "limitations": [
            "Exact-reference equality is a provisional lead, not human confirmation.",
            "No canonical product assignment or label was created.",
            "Unavailable candidates are retained as evidence but are not priced usable offers.",
            "Every link requires independent review of model variant, price comparability and retained evidence.",
        ],
    }
    for path, rows in ((all_output, links), (priced_output, priced)):
        summary.setdefault("outputs", {})[path.name] = {"sha256": file_sha256(path), "rows": len(rows)}
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/catalog_web_seed_stage_v2.sqlite"))
    parser.add_argument("--targets", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/targets_632.csv"))
    parser.add_argument("--collection-report", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/collection_report_v2.json"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/matching_review_v2/scoped_listings.csv"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/collected_links_v2"))
    args = parser.parse_args(argv)
    summary = build_links(args.db, args.targets, args.collection_report, args.scoped_listings, args.output_dir)
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=2))
    print(f"output_dir={args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
