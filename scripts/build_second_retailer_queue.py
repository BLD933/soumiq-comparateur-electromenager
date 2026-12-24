"""Build a provenance-preserving second-retailer acquisition queue.

The input is the frozen core target export produced by the 500-product audit.
This command filters the 632 ``1_explicit_model_clean`` anchors, then creates
one search task per anchor and configured retailer/marketplace other than the
anchor retailer. It performs no network requests and never changes the source
catalog or the frozen audit files.

Blocked or unselected sources stay in the queue with their current gate reason;
this records work that needs an access recheck without bypassing HTTP or source
controls. Price-comparator, directory-only and catalogue-only sources are not
second retailer offers and are excluded from the task queue.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.collection import gate_error, load_sources, utc_now
from appliance_compare.normalize import normalize_reference, normalize_text

RULE_VERSION = "second_retailer_acquisition_queue_v1"
TARGET_PRIORITY = "1_explicit_model_clean"
OFFER_SOURCE_TYPES = frozenset({"retailer", "marketplace"})
EXCLUDED_SOURCE_TYPES = frozenset({"price_comparator", "business_directory_only", "retailer_catalogue"})

REQUIRED_TARGET_FIELDS = (
    "priority",
    "provisional_group_id",
    "normalized_brand",
    "normalized_category",
    "full_normalized_reference",
    "retailer_id",
    "raw_model",
    "raw_title",
    "reference_source",
    "price_mad_cents",
    "observed_at_utc",
    "product_url",
    "listing_id",
    "observation_id",
    "evidence_sha256",
    "raw_path",
)

REQUIRED_CATALOG_FIELDS = (
    "listing_id",
    "retailer_id",
    "product_url",
    "raw_title",
    "raw_model",
    "normalized_brand",
    "prepared_category",
    "prepared_reference",
    "price_mad_cents",
    "availability_status",
    "usable_available_offer",
    "observed_at_utc",
    "primary_offer_status",
    "evidence_sha256",
    "raw_path",
)

QUEUE_FIELDS = (
    "queue_id",
    "target_rank",
    "target_priority",
    "provisional_group_id",
    "normalized_brand",
    "normalized_category",
    "full_normalized_reference",
    "anchor_retailer_id",
    "anchor_retailer_name",
    "anchor_listing_id",
    "anchor_raw_model",
    "anchor_raw_title",
    "anchor_reference_source",
    "anchor_price_mad_cents",
    "anchor_observed_at_utc",
    "anchor_product_url",
    "anchor_observation_id",
    "anchor_evidence_sha256",
    "anchor_raw_path",
    "candidate_retailer_id",
    "candidate_retailer_name",
    "candidate_source_type",
    "candidate_source_url",
    "candidate_access_status",
    "candidate_retention_status",
    "candidate_selected",
    "candidate_allowed_requests_per_minute",
    "candidate_gate_status",
    "candidate_gate_reason",
    "candidate_fetch_eligible",
    "candidate_search_query",
    "candidate_search_strategy",
    "candidate_listing_id",
    "candidate_raw_model",
    "candidate_raw_title",
    "candidate_price_mad_cents",
    "candidate_availability_status",
    "candidate_usable_available_offer",
    "candidate_observed_at_utc",
    "candidate_observation_id",
    "candidate_evidence_sha256",
    "candidate_raw_path",
    "candidate_url",
    "candidate_provenance",
    "acquisition_status",
    "review_status",
    "review_notes",
)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def stable_id(*parts: str) -> str:
    payload = "\x1f".join(parts).encode("utf-8")
    return "sra_" + hashlib.sha256(payload).hexdigest()[:24]


def parse_json_list(value: str) -> set[str]:
    if not value:
        return set()
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    return {str(item).strip() for item in parsed if str(item).strip()}


def search_query(row: dict[str, str]) -> str:
    brand = (row.get("normalized_brand") or "").strip()
    model = (row.get("raw_model") or "").strip()
    if not model:
        model = (row.get("full_normalized_reference") or "").strip()
    return " ".join(value for value in (brand, model) if value)


def read_targets(path: Path) -> tuple[list[dict[str, str]], list[str], int]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = list(reader.fieldnames or [])
        missing = [field for field in REQUIRED_TARGET_FIELDS if field not in fields]
        if missing:
            raise ValueError(f"target export is missing required fields: {missing}")
        rows = [dict(row) for row in reader]
    selected = [row for row in rows if row.get("priority") == TARGET_PRIORITY]
    if not selected:
        raise ValueError(f"no targets with priority {TARGET_PRIORITY!r}")
    listing_ids = [row.get("listing_id", "") for row in selected]
    if not all(listing_ids) or len(set(listing_ids)) != len(listing_ids):
        raise ValueError("selected targets must have unique non-empty listing_id values")
    for row in selected:
        if row.get("reference_source") != "raw_model":
            raise ValueError(f"{row['listing_id']}: explicit-model target lacks raw_model provenance")
        if not row.get("raw_model") or not row.get("full_normalized_reference"):
            raise ValueError(f"{row['listing_id']}: explicit-model target lacks model/reference")
        if not row.get("retailer_id"):
            raise ValueError(f"{row['listing_id']}: target lacks anchor retailer")
    return selected, fields, len(rows)


def read_catalog(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = set(reader.fieldnames or ())
        missing = [field for field in REQUIRED_CATALOG_FIELDS if field not in fields]
        if missing:
            raise ValueError(f"catalog export is missing required fields: {missing}")
        return [dict(row) for row in reader]


def reference_variants(row: dict[str, str]) -> set[str]:
    brand = normalize_reference(row.get("normalized_brand"))
    values = {
        normalize_reference(row.get("raw_model")),
        normalize_reference(row.get("full_normalized_reference")),
    }
    values.discard(None)
    if brand:
        values.update(
            value[len(brand):]
            for value in tuple(values)
            if value.startswith(brand) and len(value) > len(brand) + 2
        )
    return {value for value in values if value}


def build_catalog_index(rows: list[dict[str, str]]) -> dict[tuple[str, str, str], list[dict[str, str]]]:
    index: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    for row in rows:
        brand = normalize_text(row.get("normalized_brand")) or ""
        category = normalize_text(row.get("prepared_category")) or ""
        reference = normalize_reference(row.get("prepared_reference")) or ""
        if brand and category and reference:
            index.setdefault((brand, category, reference), []).append(row)
    return index


def positive_price(value: str) -> bool:
    try:
        return int(value) > 0
    except (TypeError, ValueError):
        return False


def usable_offer(row: dict[str, str]) -> bool:
    value = (row.get("usable_available_offer") or "").strip().casefold()
    return value in {"1", "true"}


def best_exact_candidates(
    target: dict[str, str],
    index: dict[tuple[str, str, str], list[dict[str, str]]],
) -> dict[str, dict[str, str]]:
    brand = normalize_text(target.get("normalized_brand")) or ""
    category = normalize_text(target.get("normalized_category")) or ""
    rows_by_listing: dict[str, dict[str, str]] = {}
    for reference in reference_variants(target):
        for row in index.get((brand, category, reference), ()):
            if row.get("retailer_id") != target.get("retailer_id") and row.get("listing_id"):
                rows_by_listing[row["listing_id"]] = row

    def rank(row: dict[str, str]) -> tuple[int, int, int, int, str, str]:
        return (
            int(usable_offer(row)),
            int(row.get("primary_offer_status") == "primary_parser_accepted"),
            int(row.get("availability_status") == "available"),
            int(positive_price(row.get("price_mad_cents", ""))),
            row.get("observed_at_utc", ""),
            row.get("listing_id", ""),
        )

    best_by_retailer: dict[str, dict[str, str]] = {}
    for row in rows_by_listing.values():
        retailer = row["retailer_id"]
        current = best_by_retailer.get(retailer)
        if current is None or rank(row) > rank(current):
            best_by_retailer[retailer] = row
    return best_by_retailer


def candidate_sources(config_path: Path) -> tuple[list[dict], list[dict]]:
    sources = load_sources(config_path)
    included, excluded = [], []
    for source in sources:
        if source.get("source_type") in OFFER_SOURCE_TYPES:
            included.append(source)
        elif source.get("source_type") in EXCLUDED_SOURCE_TYPES:
            excluded.append(source)
    if not included:
        raise ValueError("no retailer or marketplace sources configured")
    included.sort(key=lambda source: source["retailer_id"])
    excluded.sort(key=lambda source: source["retailer_id"])
    return included, excluded


def write_csv(path: Path, fields: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_queue(target_path: Path, config_path: Path, catalog_path: Path, output_dir: Path) -> dict:
    if output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {output_dir}")
    if not target_path.is_file():
        raise FileNotFoundError(target_path)
    if not config_path.is_file():
        raise FileNotFoundError(config_path)
    if not catalog_path.is_file():
        raise FileNotFoundError(catalog_path)

    targets, target_fields, source_row_count = read_targets(target_path)
    catalog_rows = read_catalog(catalog_path)
    catalog_index = build_catalog_index(catalog_rows)
    sources, excluded_sources = candidate_sources(config_path)
    source_map = {source["retailer_id"]: source for source in sources}
    config_sha256 = file_sha256(config_path)
    target_sha256 = file_sha256(target_path)
    catalog_sha256 = file_sha256(catalog_path)

    target_rows: list[dict[str, str]] = []
    queue_rows: list[dict[str, str]] = []
    tasks_by_candidate: Counter[str] = Counter()
    tasks_by_category: Counter[str] = Counter()
    tasks_by_anchor: Counter[str] = Counter()
    gated_tasks = 0
    eligible_tasks = 0
    exact_lead_tasks = 0
    targets_with_exact_leads: set[str] = set()
    target_rank = 0

    for row in targets:
        target_rank += 1
        target_copy = dict(row)
        target_copy["queue_target_rank"] = str(target_rank)
        target_rows.append(target_copy)
        anchor_id = row["retailer_id"]
        anchor_name = source_map.get(anchor_id, {}).get("name", anchor_id)
        query = search_query(row)
        hinted_retailers = parse_json_list(row.get("other_retailers_without_usable_price", ""))
        exact_candidates = best_exact_candidates(row, catalog_index)

        for source in sources:
            candidate_id = source["retailer_id"]
            if candidate_id == anchor_id:
                continue
            gate_reason = gate_error(source)
            gate_status = "eligible" if not gate_reason else "blocked"
            fetch_eligible = int(gate_reason is None)
            if fetch_eligible:
                eligible_tasks += 1
            else:
                gated_tasks += 1
            queue_id = stable_id(row["listing_id"], candidate_id)
            hinted = candidate_id in hinted_retailers
            candidate = exact_candidates.get(candidate_id)
            if candidate is not None:
                exact_lead_tasks += 1
                targets_with_exact_leads.add(row["listing_id"])
                candidate_status = (
                    "existing_exact_lead_ready_for_review"
                    if usable_offer(candidate)
                    else "existing_exact_lead_needs_refresh"
                )
                candidate_strategy = "exact_model_reference;existing_catalog_exact"
                candidate_url = candidate.get("product_url", "")
                candidate_provenance = "run14_scoped_listings_exact_reference"
            else:
                candidate_status = "pending_url"
                candidate_strategy = "exact_model_reference" + (";existing_lead" if hinted else "")
                candidate_url = ""
                candidate_provenance = ""
            queue_rows.append({
                "queue_id": queue_id,
                "target_rank": str(target_rank),
                "target_priority": TARGET_PRIORITY,
                "provisional_group_id": row.get("provisional_group_id", ""),
                "normalized_brand": row.get("normalized_brand", ""),
                "normalized_category": row.get("normalized_category", ""),
                "full_normalized_reference": row.get("full_normalized_reference", ""),
                "anchor_retailer_id": anchor_id,
                "anchor_retailer_name": anchor_name,
                "anchor_listing_id": row.get("listing_id", ""),
                "anchor_raw_model": row.get("raw_model", ""),
                "anchor_raw_title": row.get("raw_title", ""),
                "anchor_reference_source": row.get("reference_source", ""),
                "anchor_price_mad_cents": row.get("price_mad_cents", ""),
                "anchor_observed_at_utc": row.get("observed_at_utc", ""),
                "anchor_product_url": row.get("product_url", ""),
                "anchor_observation_id": row.get("observation_id", ""),
                "anchor_evidence_sha256": row.get("evidence_sha256", ""),
                "anchor_raw_path": row.get("raw_path", ""),
                "candidate_retailer_id": candidate_id,
                "candidate_retailer_name": source.get("name", candidate_id),
                "candidate_source_type": source.get("source_type", ""),
                "candidate_source_url": source.get("source_url", ""),
                "candidate_access_status": source.get("access_status", ""),
                "candidate_retention_status": source.get("retention_status", ""),
                "candidate_selected": str(int(bool(source.get("selected")))),
                "candidate_allowed_requests_per_minute": str(source.get("allowed_requests_per_minute", "")),
                "candidate_gate_status": gate_status,
                "candidate_gate_reason": gate_reason or "",
                "candidate_fetch_eligible": str(fetch_eligible),
                "candidate_search_query": query,
                "candidate_search_strategy": candidate_strategy,
                "candidate_listing_id": candidate.get("listing_id", "") if candidate else "",
                "candidate_raw_model": candidate.get("raw_model", "") if candidate else "",
                "candidate_raw_title": candidate.get("raw_title", "") if candidate else "",
                "candidate_price_mad_cents": candidate.get("price_mad_cents", "") if candidate else "",
                "candidate_availability_status": candidate.get("availability_status", "") if candidate else "",
                "candidate_usable_available_offer": candidate.get("usable_available_offer", "") if candidate else "",
                "candidate_observed_at_utc": candidate.get("observed_at_utc", "") if candidate else "",
                "candidate_observation_id": candidate.get("observation_id", "") if candidate else "",
                "candidate_evidence_sha256": candidate.get("evidence_sha256", "") if candidate else "",
                "candidate_raw_path": candidate.get("raw_path", "") if candidate else "",
                "candidate_url": candidate_url,
                "candidate_provenance": candidate_provenance,
                "acquisition_status": candidate_status,
                "review_status": "not_started",
                "review_notes": "",
            })
            tasks_by_candidate[candidate_id] += 1
            tasks_by_category[row.get("normalized_category", "")] += 1
            tasks_by_anchor[anchor_id] += 1

    output_dir.mkdir(parents=True, exist_ok=False)
    target_output = output_dir / "targets_632.csv"
    queue_output = output_dir / "acquisition_queue.csv"
    exact_leads_output = output_dir / "existing_exact_leads.csv"
    search_output = output_dir / "url_search_queue.csv"
    exact_lead_rows = [row for row in queue_rows if row["candidate_url"]]
    search_rows = [row for row in queue_rows if not row["candidate_url"]]
    write_csv(target_output, tuple(target_fields) + ("queue_target_rank",), target_rows)
    write_csv(queue_output, QUEUE_FIELDS, queue_rows)
    write_csv(exact_leads_output, QUEUE_FIELDS, exact_lead_rows)
    write_csv(search_output, QUEUE_FIELDS, search_rows)

    summary = {
        "status": "queue_built",
        "rule_version": RULE_VERSION,
        "generated_at_utc": utc_now(),
        "network_requests": 0,
        "input": {
            "targets_path": str(target_path),
            "targets_sha256": target_sha256,
            "config_path": str(config_path),
            "config_sha256": config_sha256,
            "catalog_path": str(catalog_path),
            "catalog_sha256": catalog_sha256,
            "target_filter": {"priority": TARGET_PRIORITY, "reference_source": "raw_model"},
        },
        "counts": {
            "source_rows_in_input": source_row_count,
            "target_count": len(targets),
            "acquisition_task_count": len(queue_rows),
            "candidate_source_count": len(sources),
            "eligible_fetch_tasks": eligible_tasks,
            "gated_tasks": gated_tasks,
            "current_catalog_rows": len(catalog_rows),
            "targets_with_existing_exact_leads": len(targets_with_exact_leads),
            "existing_exact_lead_tasks": exact_lead_tasks,
            "pending_url_tasks": len(queue_rows) - exact_lead_tasks,
        },
        "candidate_sources": [
            {
                "retailer_id": source["retailer_id"],
                "name": source["name"],
                "source_type": source["source_type"],
                "access_status": source["access_status"],
                "retention_status": source["retention_status"],
                "selected": source["selected"],
                "gate_reason": gate_error(source) or "",
            }
            for source in sources
        ],
        "excluded_sources": [
            {"retailer_id": source["retailer_id"], "source_type": source["source_type"], "reason": "not_an_offer_source"}
            for source in excluded_sources
        ],
        "tasks_by_candidate_retailer": dict(sorted(tasks_by_candidate.items())),
        "tasks_by_category": dict(sorted(tasks_by_category.items())),
        "tasks_by_anchor_retailer": dict(sorted(tasks_by_anchor.items())),
        "limitations": [
            "Existing exact-reference rows are acquisition leads, not independent match confirmations.",
            "Tasks without an existing exact lead still require a candidate URL from the configured retailer.",
            "No network requests were made and no SQLite database was changed.",
            "Current source gates are recorded; HTTP 403/429 and disabled sources require an access recheck before collection.",
            "A candidate URL must be a query-free canonical product URL from the configured source before seed collection.",
            "Exact model equality is a search prioritization signal, not a product-match confirmation.",
        ],
    }
    summary["outputs"] = {
        "targets_632.csv": {"sha256": file_sha256(target_output), "rows": len(target_rows)},
        "acquisition_queue.csv": {"sha256": file_sha256(queue_output), "rows": len(queue_rows)},
        "existing_exact_leads.csv": {"sha256": file_sha256(exact_leads_output), "rows": len(exact_lead_rows)},
        "url_search_queue.csv": {"sha256": file_sha256(search_output), "rows": len(search_rows)},
    }
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--targets",
        type=Path,
        default=Path("data/processed/review_500_supplement_20261215/core/second_retailer_targets.csv"),
    )
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path("data/processed/run14_catalog/scoped_listings.csv"),
        help="current scoped listing export used to prefill exact-reference leads",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed/second_retailer_acquisition_20261220"),
    )
    args = parser.parse_args(argv)
    summary = build_queue(args.targets, args.config, args.catalog, args.output_dir)
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=2))
    print(f"output_dir={args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
