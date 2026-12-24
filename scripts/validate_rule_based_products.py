"""Validate multi-retailer product identities with deterministic evidence rules.

The course instructor accepted an automated validation criterion in place of an
independent human sign-off (reported by the team on 2026-12-21). This script
produces a clearly labelled rule-validated table; it never writes human
confirmation fields into audit/confirmation inputs.

Rule v1 for a product identity:
- normalized brand + normalized category + valid manufacturer/model reference
  match across the merged catalogs;
- at least two distinct retailers have a positive-priced offer;
- no known exact-key attribute conflict is recorded;
- the group is not listed in a supplied assistant variant-mismatch exclusion;
- at least two distinct positive-priced retailers have hash-verified retained
  raw evidence (raw file exists and sidecar SHA-256 matches the file bytes).

Run from the repository root.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appliance_compare.normalize import normalize_reference, normalize_text
from appliance_compare.preparation import valid_model_reference
try:
    from scripts.audit_matching import comparison
except ImportError:  # pragma: no cover - direct script execution
    from audit_matching import comparison

RULE_VERSION = "rule_validated_v1"
_RULE_BASIS = (
    "exact_brand_category_model_reference + at_least_2_priced_retailers + "
    "zero_known_conflicts + hash_verified_raw_evidence + "
    "instructor_accepted_automated_criterion_user_reported_2026-12-21"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_catalog(spec: str) -> dict:
    """Parse label=groups_csv,scoped_csv,db_path (paths may be relative)."""
    label, _, raw_paths = spec.partition("=")
    parts = [item.strip() for item in raw_paths.split(",")]
    if not label or len(parts) != 3:
        raise ValueError("--catalog must be label=groups_csv,scoped_csv,db_path")
    groups_path, scoped_path, db_path = (Path(item) for item in parts)
    for path in (groups_path, scoped_path, db_path):
        if not path.is_file():
            raise FileNotFoundError(path)
    return dict(label=label, groups=groups_path, scoped=scoped_path, db=db_path)


def verify_raw_evidence(project_root: Path, raw_path: str, cache: dict[str, dict]) -> dict:
    if raw_path in cache:
        return cache[raw_path]
    if not raw_path:
        result = dict(verified=False, reason="missing_raw_path", sha256="")
    else:
        path = (project_root / raw_path).resolve()
        if not path.is_relative_to(project_root) or not path.is_file():
            result = dict(verified=False, reason="raw_file_missing", sha256="")
        else:
            actual = file_sha256(path)
            sidecar = path.with_suffix(".json")
            expected = ""
            try:
                metadata = json.loads(sidecar.read_text(encoding="utf-8"))
                expected = metadata.get("sha256", "")
                if metadata.get("status_code", 200) != 200:
                    expected = ""
            except (OSError, ValueError):
                expected = ""
            if expected and expected == actual:
                result = dict(verified=True, reason="sidecar_sha256_match", sha256=actual)
            else:
                result = dict(verified=False, reason="sidecar_sha256_missing_or_mismatch", sha256=actual)
    cache[raw_path] = result
    return result


def load_catalog(spec: dict, project_root: Path, evidence_cache: dict[str, dict]) -> dict:
    db_path = spec["db"].resolve()
    con = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    latest_raw = {
        row["listing_id"]: (row["raw_path"] or "")
        for row in con.execute("""
            SELECT l.listing_id, o.raw_path
            FROM listings l LEFT JOIN price_observations o ON o.observation_id = (
                SELECT p.observation_id FROM price_observations p
                WHERE p.listing_id = l.listing_id
                ORDER BY p.observed_at_utc DESC, p.observation_id DESC LIMIT 1
            )
        """)
    }
    con.close()
    scoped_rows = {}
    with spec["scoped"].open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        price_col = "latest_price_mad_cents" if "latest_price_mad_cents" in columns else "price_mad_cents"
        avail_col = "latest_availability_status" if "latest_availability_status" in columns else "availability_status"
        for row in reader:
            if row.get("scope_status") != "in_scope":
                continue
            listing_id = row["listing_id"]
            raw_path = (row.get("raw_path") or "").strip() or latest_raw.get(listing_id, "")
            evidence = verify_raw_evidence(project_root, raw_path, evidence_cache)
            try:
                price = int(row.get(price_col) or 0)
            except (TypeError, ValueError):
                price = 0
            scoped_rows[listing_id] = {
                "listing_id": listing_id,
                "retailer_id": row.get("retailer_id", ""),
                "title": row.get("raw_title", ""),
                "raw_model": row.get("raw_model", ""),
                "product_url": row.get("product_url", ""),
                "price_mad_cents": price,
                "availability_status": row.get(avail_col, ""),
                "evidence_verified": evidence["verified"],
                "evidence_reason": evidence["reason"],
                "evidence_sha256": evidence["sha256"],
                "raw_path": raw_path,
                "brand": normalize_text(row.get("normalized_brand")) or "",
                "category": normalize_text(row.get("prepared_category")) or "",
                "reference": normalize_reference(row.get("prepared_reference")) or "",
                "raw_row": dict(row),
            }
    groups = {}
    with spec["groups"].open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            brand = normalize_text(row.get("normalized_brand")) or ""
            category = normalize_text(row.get("normalized_category")) or ""
            reference = normalize_reference(row.get("full_normalized_reference")) or ""
            if not (brand and category and reference):
                continue
            key = (brand, category, reference)
            try:
                listing_ids = json.loads(row.get("listing_ids") or "[]")
            except ValueError:
                listing_ids = []
            groups[key] = {
                "catalog": spec["label"],
                "provisional_group_id": row.get("provisional_group_id", ""),
                "conflicting_pairs": int(row.get("conflicting_pairs") or 0),
                "listing_ids": listing_ids,
                "retailer_count": int(row.get("retailer_count") or 0),
            }
    return {"label": spec["label"], "groups": groups, "scoped": scoped_rows}


def load_conflict_resolutions(path: Path | None) -> dict[tuple[str, str, str], dict]:
    resolved = {}
    if path is None:
        return resolved
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if (row.get("resolution_verdict") or "").strip() != "RESOLVED_SAME_PRODUCT":
                continue
            brand = normalize_text(row.get("normalized_brand")) or ""
            category = normalize_text(row.get("normalized_category")) or ""
            reference = normalize_reference(row.get("full_normalized_reference")) or ""
            if brand and category and reference:
                resolved[(brand, category, reference)] = row
    return resolved


def load_exclusions(path: Path | None) -> set[tuple[str, str, str]]:
    excluded = set()
    if path is None:
        return excluded
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            verdict = (row.get("combined_assistant_verdict") or row.get("assistant_verdict") or "").strip()
            if verdict == "LIKELY_VARIANT_MISMATCH":
                brand = normalize_text(row.get("normalized_brand")) or ""
                category = normalize_text(row.get("normalized_category")) or ""
                reference = normalize_reference(row.get("full_normalized_reference")) or ""
                if brand and category and reference:
                    excluded.add((brand, category, reference))
    return excluded


def load_reassignments(path: Path | None) -> dict[str, tuple[str, str, str]]:
    assignments = {}
    if path is None:
        return assignments
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            listing_id = (row.get("listing_id") or "").strip()
            brand = normalize_text(row.get("brand")) or ""
            category = normalize_text(row.get("category")) or ""
            reference = normalize_reference(row.get("reference")) or ""
            if listing_id and brand and category and reference:
                assignments[listing_id] = (brand, category, reference)
    return assignments


def apply_reassignments(catalogs: list[dict], reassignments: dict[str, tuple[str, str, str]]) -> None:
    if not reassignments:
        return
    affected_keys = set(reassignments.values())
    for catalog in catalogs:
        for listing_id, member in catalog["scoped"].items():
            raw_row = dict(member["raw_row"])
            if listing_id in reassignments:
                brand, category, reference = reassignments[listing_id]
                member["brand"], member["category"], member["reference"] = brand, category, reference
                raw_row["normalized_brand"] = brand
                raw_row["prepared_category"] = category
                raw_row["prepared_reference"] = reference
                raw_row["raw_model"] = reference
            member["comparison_row"] = raw_row
        for key in list(catalog["groups"]):
            group = catalog["groups"][key]
            group["listing_ids"] = [lid for lid in group["listing_ids"] if lid not in reassignments]
            if not group["listing_ids"]:
                del catalog["groups"][key]
    for key in sorted(affected_keys):
        members = {}
        existing_conflict = None
        existing_gid = ""
        for catalog in catalogs:
            for group_key, group in catalog["groups"].items():
                if group_key == key:
                    if existing_conflict is None:
                        existing_conflict = int(group.get("conflicting_pairs") or 0)
                    existing_gid = group.get("provisional_group_id") or existing_gid
                    break
            for listing_id, member in catalog["scoped"].items():
                if (member["brand"], member["category"], member["reference"]) == key:
                    members.setdefault(listing_id, member)
        unique = list(members.values())
        conflict_count = existing_conflict or 0
        if not conflict_count:
            for i in range(len(unique)):
                for j in range(i + 1, len(unique)):
                    if unique[i]["retailer_id"] == unique[j]["retailer_id"]:
                        continue
                    result, _ = comparison(unique[i]["comparison_row"], unique[j]["comparison_row"])
                    if any(result.get(attr + "_status") == "conflict" for attr in
                           ("capacity", "finish", "dimensions", "power", "edition", "spin_speed", "energy_class")):
                        conflict_count = 1
                        break
                if conflict_count:
                    break
        gid = existing_gid or ("reassigned_" + sha256("|".join(key).encode()).hexdigest()[:20])
        for catalog in catalogs:
            listing_ids = [
                lid for lid, member in catalog["scoped"].items()
                if (member["brand"], member["category"], member["reference"]) == key
            ]
            if listing_ids:
                if key not in catalog["groups"]:
                    catalog["groups"][key] = {
                        "catalog": catalog["label"],
                        "provisional_group_id": gid,
                        "conflicting_pairs": conflict_count,
                        "listing_ids": listing_ids,
                        "retailer_count": 0,
                    }
                else:
                    catalog["groups"][key]["listing_ids"] = listing_ids
                    catalog["groups"][key]["conflicting_pairs"] = conflict_count


def merge_catalogs(catalogs: list[dict]) -> dict:
    """Union member listings per exact key; first listed catalog controls conflicts."""
    merged = {}
    for catalog in catalogs:
        for key, group in catalog["groups"].items():
            entry = merged.setdefault(key, {"members": {}, "sources": [], "group_candidates": []})
            entry["sources"].append(catalog["label"])
            entry["group_candidates"].append(group)
            for listing_id in group["listing_ids"]:
                member = catalog["scoped"].get(listing_id)
                if not member:
                    continue
                identity = (member["retailer_id"], listing_id)
                existing = entry["members"].get(identity)
                if existing is None:
                    entry["members"][identity] = member
                else:
                    # Prefer hash-verified evidence, then positive price, then available.
                    rank = lambda item: (
                        bool(item["evidence_verified"]),
                        item["price_mad_cents"] > 0,
                        item["availability_status"] == "available",
                    )
                    if rank(member) > rank(existing):
                        entry["members"][identity] = member
    for key, entry in merged.items():
        entry["control_group"] = entry["group_candidates"][0]
        entry["conflicting_pairs"] = entry["control_group"]["conflicting_pairs"]
        entry["any_catalog_conflict"] = any(g["conflicting_pairs"] > 0 for g in entry["group_candidates"])
    return merged


def summarize_group(key: tuple[str, str, str], entry: dict) -> dict:
    brand, category, reference = key
    members = list(entry["members"].values())
    retailers = {m["retailer_id"] for m in members}
    priced = {m["retailer_id"] for m in members if m["price_mad_cents"] > 0}
    usable = {m["retailer_id"] for m in members if m["price_mad_cents"] > 0 and m["availability_status"] == "available"}
    verified_priced = {
        m["retailer_id"] for m in members
        if m["price_mad_cents"] > 0 and m["evidence_verified"]
    }
    return {
        "key": key,
        "brand": brand,
        "category": category,
        "reference": reference,
        "retailer_count": len(retailers),
        "priced_retailer_count": len(priced),
        "usable_available_retailer_count": len(usable),
        "evidence_verified_priced_retailer_count": len(verified_priced),
        "conflicting_pairs": entry["conflicting_pairs"],
        "any_catalog_conflict": entry["any_catalog_conflict"],
        "sources": entry["sources"],
        "members": members,
        "retailers": retailers,
        "priced_retailers": priced,
        "usable_retailers": usable,
        "verified_priced_retailers": verified_priced,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", action="append", required=True,
                        help="label=exact_key_groups.csv,scoped_listings.csv,db.sqlite; list highest priority first")
    parser.add_argument("--exclude-review", type=Path, default=None,
                        help="CSV with combined_assistant_verdict / assistant_verdict; LIKELY_VARIANT_MISMATCH keys excluded")
    parser.add_argument("--conflict-resolutions", type=Path, default=None,
                        help="CSV with resolution_verdict; RESOLVED_SAME_PRODUCT keys are admitted despite recorded conflicts")
    parser.add_argument("--reference-reassignments", type=Path, default=None,
                        help="CSV listing_id,brand,category,reference; reassigns title-model matches to existing exact keys")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--min-priced-retailers", type=int, default=2)
    parser.add_argument("--min-evidence-retailers", type=int, default=2)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError("choose a new output directory; rule-validation outputs are never overwritten")
    project_root = Path(__file__).resolve().parents[1]
    specs = [parse_catalog(item) for item in args.catalog]
    evidence_cache: dict[str, dict] = {}
    catalogs = [load_catalog(spec, project_root, evidence_cache) for spec in specs]
    reassignments = load_reassignments(args.reference_reassignments)
    apply_reassignments(catalogs, reassignments)
    merged = merge_catalogs(catalogs)
    exclusions = load_exclusions(args.exclude_review)
    conflict_resolutions = load_conflict_resolutions(args.conflict_resolutions)

    accepted, rejected = [], []
    for key, entry in sorted(merged.items()):
        summary = summarize_group(key, entry)
        reasons = []
        if not valid_model_reference(summary["reference"]):
            reasons.append("invalid_model_reference")
        if summary["retailer_count"] < 2:
            reasons.append("lt2_retailers")
        conflict_resolved = key in conflict_resolutions
        if summary["conflicting_pairs"] > 0 and not conflict_resolved:
            reasons.append("known_conflict_pairs")
        if key in exclusions:
            reasons.append("assistant_variant_mismatch_excluded")
        if summary["priced_retailer_count"] < args.min_priced_retailers:
            reasons.append("lt2_priced_retailers")
        if summary["evidence_verified_priced_retailer_count"] < args.min_evidence_retailers:
            reasons.append("lt2_evidence_verified_priced_retailers")
        row_base = {
            "brand": summary["brand"],
            "category": summary["category"],
            "reference": summary["reference"],
            "retailer_count": summary["retailer_count"],
            "priced_retailer_count": summary["priced_retailer_count"],
            "usable_available_retailer_count": summary["usable_available_retailer_count"],
            "evidence_verified_priced_retailer_count": summary["evidence_verified_priced_retailer_count"],
            "conflicting_pairs": summary["conflicting_pairs"],
            "any_catalog_conflict": int(summary["any_catalog_conflict"]),
            "conflict_resolution": "assistant_evidence_resolved_same_product" if conflict_resolved else "",
            "reassigned_listing_ids": "|".join(sorted(
                m["listing_id"] for m in summary["members"] if m["listing_id"] in reassignments
            )),
            "retailer_ids": "|".join(sorted(summary["retailers"])),
            "priced_retailers": "|".join(sorted(summary["priced_retailers"])),
            "listing_ids": "|".join(sorted(m["listing_id"] for m in summary["members"])),
            "source_catalogs": "|".join(sorted(set(summary["sources"]))),
            "failure_reasons": "|".join(reasons),
        }
        if reasons:
            rejected.append(row_base)
            continue
        offers = []
        for member in sorted(summary["members"], key=lambda item: (item["retailer_id"], item["listing_id"])):
            if member["price_mad_cents"] <= 0:
                continue
            offers.append({
                "retailer_id": member["retailer_id"],
                "listing_id": member["listing_id"],
                "title": member["title"],
                "raw_model": member["raw_model"],
                "price_mad_cents": member["price_mad_cents"],
                "availability_status": member["availability_status"],
                "product_url": member["product_url"],
                "evidence_verified": member["evidence_verified"],
                "evidence_sha256": member["evidence_sha256"],
            })
        rule_product_id = "rv_" + sha256(
            f"{summary['brand']}|{summary['category']}|{summary['reference']}".encode()
        ).hexdigest()[:16]
        accepted.append({
            "rule_product_id": rule_product_id,
            "rule_version": RULE_VERSION,
            "validation_status": "rule_validated_v1",
            "validation_basis": _RULE_BASIS,
            **row_base,
            "offers_json": json.dumps(offers, ensure_ascii=False),
        })

    args.output_dir.mkdir(parents=True, exist_ok=True)
    accepted_fields = [
        "rule_product_id", "rule_version", "validation_status", "validation_basis",
        "brand", "category", "reference", "retailer_count", "priced_retailer_count",
        "usable_available_retailer_count", "evidence_verified_priced_retailer_count",
        "conflicting_pairs", "any_catalog_conflict", "conflict_resolution", "reassigned_listing_ids",
        "retailer_ids", "priced_retailers",
        "listing_ids", "source_catalogs", "failure_reasons", "offers_json",
    ]
    rejected_fields = [
        "brand", "category", "reference", "retailer_count", "priced_retailer_count",
        "usable_available_retailer_count", "evidence_verified_priced_retailer_count",
        "conflicting_pairs", "any_catalog_conflict", "conflict_resolution", "reassigned_listing_ids",
        "retailer_ids", "priced_retailers",
        "listing_ids", "source_catalogs", "failure_reasons",
    ]
    products_path = args.output_dir / "rule_validated_products.csv"
    with products_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=accepted_fields)
        writer.writeheader()
        writer.writerows(accepted)
    rejected_path = args.output_dir / "rule_rejected_groups.csv"
    with rejected_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rejected_fields)
        writer.writeheader()
        writer.writerows(rejected)
    by_category = dict(sorted(Counter(row["category"] for row in accepted).items()))
    by_detail = dict(sorted(Counter(
        reason for row in rejected for reason in row["failure_reasons"].split("|") if reason
    ).items()))
    summary = {
        "generated_at_utc": utc_now(),
        "rule_version": RULE_VERSION,
        "rule_definition": {
            "same_exact_key": "normalized brand + normalized category + normalized full model reference",
            "valid_model_reference": True,
            "min_distinct_retailers": 2,
            "min_priced_retailers": args.min_priced_retailers,
            "min_evidence_verified_priced_retailers": args.min_evidence_retailers,
            "known_conflicting_pairs_allowed": "0 unless admitted by supplied evidence conflict resolutions",
            "assistant_variant_mismatch_exclusions": sorted("|".join(key) for key in exclusions),
            "evidence_conflict_resolutions_admitted": sorted("|".join(key) for key in conflict_resolutions),
            "reference_reassignments_file": str(args.reference_reassignments) if args.reference_reassignments else None,
            "reference_reassignments_count": len(reassignments),
            "reference_reassignment_rule": "new listing raw title contains a unique valid model token matching an existing same-brand/category exact key",
            "evidence_rule": "latest observation raw file exists and sidecar sha256 equals file sha256",
        },
        "instructor_acceptance": (
            "User-reported instructor acceptance of automated criterion on 2026-12-21; "
            "this is rule validation, not independent human sign-off."
        ),
        "inputs": [
            {"label": spec["label"], "groups_csv": str(spec["groups"]), "groups_sha256": file_sha256(spec["groups"]),
             "scoped_csv": str(spec["scoped"]), "scoped_sha256": file_sha256(spec["scoped"]),
             "db": str(spec["db"]), "db_sha256": file_sha256(spec["db"])}
            for spec in specs
        ],
        "counts": {
            "merged_exact_key_groups": len(merged),
            "rule_validated_products": len(accepted),
            "rejected_groups": len(rejected),
            "accepted_by_category": by_category,
            "rejected_failure_reasons": by_detail,
            "accepted_with_ge3_retailers": sum(1 for row in accepted if row["retailer_count"] >= 3),
            "accepted_with_usable_available_ge2": sum(1 for row in accepted if row["usable_available_retailer_count"] >= 2),
            "accepted_with_conflict_in_other_catalog": sum(1 for row in accepted if row["any_catalog_conflict"] == 1),
            "accepted_with_evidence_conflict_resolution": sum(1 for row in accepted if row["conflict_resolution"]),
            "accepted_with_title_reference_reassignment": sum(1 for row in accepted if row["reassigned_listing_ids"]),
        },
        "outputs": {
            "rule_validated_products_csv": {
                "path": str(products_path),
                "sha256": file_sha256(products_path),
                "rows": len(accepted),
            },
            "rule_rejected_groups_csv": {
                "path": str(rejected_path),
                "sha256": file_sha256(rejected_path),
                "rows": len(rejected),
            },
        },
        "limitations": [
            "Automated rule validation, not independent human confirmation; the 125 historical human-confirmed products remain separately recorded.",
            "This does not create canonical_product_id assignments, human labels, or training folds.",
            "Rule depends on exact normalized model references and retained evidence hashes; rounded/gross-net/dual-capacity ambiguities are excluded where conflicts are flagged.",
        ],
    }
    summary_path = args.output_dir / "rule_validated_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
