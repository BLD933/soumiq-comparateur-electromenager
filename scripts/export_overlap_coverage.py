"""Auditable exact-key overlap coverage from a primary-offer catalog export.

Reads a SQLite snapshot read-only plus the ``export_primary_offers`` output
directory (``scoped_listings.csv`` / ``primary_offer_listings.csv``) and writes,
into a NEW output directory:

* ``summary.json`` -- the provisional funnel plus priced / usable / clean /
  conflicting group counts (>= 2 and >= 3 distinct retailers), with
  out-of-stock and unknown-availability priced retailers reported separately.
* ``products.csv`` -- one deduplicated row per provisional exact-key group
  that has >= 2 distinct retailers with a usable (available, positive-priced)
  offer after the eligibility/reference/variant checks. Per-retailer priced
  offers are embedded in ``offers_json`` with exact integer cents, URL,
  observation/collection times and retained-evidence references. Every row is
  ``provisional_reviewable_not_confirmed`` unless it exactly matches a group
  in an explicitly supplied, gate-validated confirmation file.
* ``human_review.csv`` -- a blank independent-review queue (project pair
  schema, all annotation fields empty) with side-by-side evidence for every
  cross-retailer pair inside the exported groups.
  Exported groups are prioritized (clean usable groups first, then conflicting,
  smallest retained groups first; see ``priority_tier``/``priority_rank`` in
  ``products.csv`` and the ``priority`` definition in ``summary.json``). With
  ``--exclude-confirmed-groups`` (requires ``--confirmed-annotations``) groups
  exactly matching gate-validated confirmations are omitted, yielding a
  deduplicated gap queue; the default export is unchanged.

Candidates are never confirmations. No human label is inferred: the optional
``--confirmed-annotations`` file is only passed through the existing
``audit_matching.confirmed_counts`` gate and reported, never created here.
Conflicting groups are exported, flagged and counted -- contradictions are
never silently dropped to inflate a group count, and no subgroup salvage is
performed. The provisional funnel stage replicates ``audit_matching``'s
exact-key grouping on the scoped eligible listings so it stays comparable to
earlier runs (e.g. run13's 406 provisional groups).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from itertools import combinations
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.preparation import valid_model_reference
from scripts.audit_matching import (
    PAIR_FIELDS,
    compact,
    comparison,
    confirmed_counts,
    exact_key,
    file_hash,
    load_inputs,
    pair_row,
    raw_evidence,
    read_csv,
)

RULE_VERSION = "overlap_coverage_v1"

# The 13 target appliance categories for the expanded catalog, in the
# normalized form produced by audit_matching.exact_key (normalize_text maps
# "_" to " ", so prepared_category "washing_machine" keys as "washing machine").
# A catalog exported with export_primary_offers restricted to these categories
# already satisfies this; anything else is counted and excluded, never
# silently kept.
ALLOWED_CATEGORIES = (
    "refrigerator", "washing machine", "dishwasher", "oven", "air fryer",
    "coffee machine", "vacuum cleaner", "microwave", "blender", "iron",
    "cooktop", "air conditioner", "freezer",
)

REQUIRED_PRIMARY_FIELDS = (
    "listing_id", "retailer_id", "product_url", "raw_title", "raw_model",
    "normalized_brand", "prepared_category", "prepared_reference",
    "reference_source", "review_flags", "primary_offer_status",
    "observation_id", "price_mad_cents", "availability_status",
    "usable_available_offer", "observed_at_utc", "collected_at_utc",
    "source_url", "raw_path", "parser_version", "evidence_sha256",
)

# Fields that must agree between primary_offer_listings.csv and the scoped
# (eligible) row for the same listing; disagreement means the catalog
# directory does not describe the supplied database snapshot.
COHERENCE_FIELDS = (
    "retailer_id", "product_url", "raw_title", "raw_model", "normalized_brand",
    "prepared_category", "prepared_reference",
)

PRODUCT_FIELDS = (
    "provisional_group_id", "normalized_brand", "normalized_category",
    "full_normalized_reference", "export_status", "variant_check_status",
    "risk_flags", "conflicting_pair_count", "all_pairs_checked",
    "cross_retailer_pair_count", "listing_count_retained",
    "retailer_count_retained", "priced_listing_count", "usable_listing_count",
    "priced_retailer_count", "priced_retailer_ids", "usable_retailer_count",
    "usable_retailer_ids", "priced_unavailable_retailer_count",
    "priced_unavailable_retailer_ids",
    "priced_unknown_availability_retailer_count",
    "priced_unknown_availability_retailer_ids",
    "min_usable_price_mad_cents", "max_usable_price_mad_cents",
    "cheapest_usable_retailer_id", "cheapest_usable_listing_id",
    "offers_json", "human_confirmation_status", "priority_tier", "priority_rank",
)


def group_id_for(key: tuple[str, str, str]) -> str:
    """Same provisional group ID scheme as scripts/audit_matching.py."""
    from hashlib import sha256

    return "exact_" + sha256(compact(key).encode()).hexdigest()[:20]


def has_flag(row: dict, token: str) -> bool:
    return token in set(filter(None, (row.get("review_flags") or "").split("|")))


def parse_cents(value) -> int | None:
    if value is None or value == "":
        return None
    if type(value) is int:
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def usable_flag(value) -> bool:
    text = str(value or "").strip().casefold()
    if text in {"1", "true"}:
        return True
    if text in {"0", "false", ""}:
        return False
    raise ValueError(f"unrecognized usable_available_offer value: {value!r}")


def pair_is_clean(flags: list[str]) -> bool:
    """The confirmed_counts contradiction test: unknowns never block."""
    return not any(
        "conflict" in flag or "ambiguous" in flag or flag == "condition_or_bundle_risk"
        for flag in flags
    )


def groups_ge2_retailers(members_by_key: dict, eligible: dict) -> dict:
    return {
        key: members for key, members in sorted(members_by_key.items())
        if len({eligible[m]["retailer_id"] for m in members}) >= 2
    }


def latest_observations(observations: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for observation in observations:
        ranking = (
            observation.get("observed_at_utc") or "",
            observation.get("collected_at_utc") or "",
            observation.get("observation_id") or "",
        )
        current = latest.get(observation["listing_id"])
        if current is None or ranking > current[0]:
            latest[observation["listing_id"]] = (ranking, observation)
    return {listing_id: row for listing_id, (_, row) in latest.items()}


def validate_primary_rows(primary: dict, eligible: dict, latest: dict) -> None:
    """Fail loudly when the catalog directory and the DB are not one snapshot."""
    if set(primary) != set(eligible):
        only_primary = sorted(set(primary) - set(eligible))[:5]
        only_eligible = sorted(set(eligible) - set(primary))[:5]
        raise ValueError(
            "incoherent snapshot: primary_offer_listings.csv accepted IDs differ from "
            f"scoped eligible IDs (only in primary={only_primary}, only in scoped={only_eligible})"
        )
    for listing_id, row in sorted(primary.items()):
        scoped_row = eligible[listing_id]
        if row.get("primary_offer_status") != "primary_parser_accepted":
            raise ValueError(
                f"{listing_id}: primary_offer_listings.csv contains a non-accepted row "
                f"({row.get('primary_offer_status')!r}); expected primary_parser_accepted"
            )
        for field in COHERENCE_FIELDS:
            if (row.get(field) or "") != (scoped_row.get(field) or ""):
                raise ValueError(f"incoherent snapshot: {listing_id}.{field} differs between catalog and scoped listings")
        observation = latest.get(listing_id)
        if observation is None:
            raise ValueError(f"incoherent snapshot: {listing_id} has no price observation in the database")
        price = parse_cents(row.get("price_mad_cents"))
        if price is None and (row.get("price_mad_cents") or "") != "":
            raise ValueError(f"{listing_id}: price_mad_cents is not an integer: {row.get('price_mad_cents')!r}")
        if price != observation.get("price_mad_cents"):
            raise ValueError(f"incoherent snapshot: {listing_id} catalog price differs from latest DB observation")
        for field in ("observation_id", "availability_status", "observed_at_utc",
                      "collected_at_utc", "source_url", "raw_path"):
            expected = observation.get(field)
            expected = "" if expected is None else str(expected)
            if (row.get(field) or "") != expected:
                raise ValueError(f"incoherent snapshot: {listing_id}.{field} differs from latest DB observation")
        expected_usable = row.get("availability_status") == "available" and price is not None and price > 0
        if usable_flag(row.get("usable_available_offer")) != expected_usable:
            raise ValueError(f"incoherent snapshot: {listing_id} usable_available_offer disagrees with price/availability")


def validate_catalog_summary(catalog_dir: Path, db_hash: str) -> dict | None:
    path = catalog_dir / "summary.json"
    if not path.is_file():
        return None
    summary = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(summary, dict):
        raise ValueError(f"catalog summary is not a JSON object: {path}")
    for field in ("input_db_sha256_before", "input_db_sha256_after"):
        recorded = summary.get(field)
        if recorded is not None and recorded != db_hash:
            raise ValueError(
                f"incoherent snapshot: catalog summary {field} does not match --db hash"
            )
    return {"path": str(path), "sha256": file_hash(path)}


def write_csv_new(path: Path, rows: list[dict], fields: tuple[str, ...]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(fields), extrasaction="ignore", restval=""
        )
        writer.writeheader()
        writer.writerows(rows)


def export_overlap_coverage(
    db_path: Path,
    catalog_dir: Path,
    output_dir: Path,
    *,
    confirmed_annotations: Path | None = None,
    exclude_confirmed_groups: bool = False,
) -> dict:
    """Export auditable overlap coverage; see the module docstring for semantics."""
    db_path, catalog_dir, output_dir = Path(db_path), Path(catalog_dir), Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"choose a NEW output directory; refusing to overwrite {output_dir}")
    if exclude_confirmed_groups and confirmed_annotations is None:
        raise ValueError("--exclude-confirmed-groups requires --confirmed-annotations (fail closed: no dedup without a gate-validated file)")
    scoped_path = catalog_dir / "scoped_listings.csv"
    primary_path = catalog_dir / "primary_offer_listings.csv"
    for required in (scoped_path, primary_path):
        if not required.is_file():
            raise FileNotFoundError(f"catalog directory lacks {required.name}: {catalog_dir}")
    db_hash_before = file_hash(db_path)
    catalog_summary = validate_catalog_summary(catalog_dir, db_hash_before)

    scoped, eligible, observations, _assignments = load_inputs(db_path, scoped_path)
    latest = latest_observations(observations)

    primary_rows = read_csv(primary_path, REQUIRED_PRIMARY_FIELDS)
    primary: dict[str, dict] = {}
    for row in primary_rows:
        listing_id = row["listing_id"]
        if not listing_id or listing_id in primary:
            raise ValueError(f"unknown/duplicate primary listing: {listing_id}")
        primary[listing_id] = row
    validate_primary_rows(primary, eligible, latest)

    # Existing human-confirmation gate, reused unchanged. Absent file => 0.
    confirmed, confirmation_audit = confirmed_counts(confirmed_annotations, eligible)
    confirmed_sets = {
        frozenset(group["listing_ids"]) for group in confirmation_audit.get("groups", [])
    }

    evidence, hash_statuses = raw_evidence(observations, eligible)

    def priced(row: dict) -> bool:
        price = parse_cents(row.get("price_mad_cents"))
        return price is not None and price > 0

    def usable(row: dict) -> bool:
        return usable_flag(row.get("usable_available_offer"))

    # --- Provisional funnel (run13-comparable first stage) -------------------
    complete = {
        listing_id: exact_key(row)
        for listing_id, row in eligible.items() if all(exact_key(row))
    }
    by_key_complete: dict[tuple, list[str]] = defaultdict(list)
    for listing_id, key in complete.items():
        by_key_complete[key].append(listing_id)
    provisional = groups_ge2_retailers(by_key_complete, eligible)

    excluded = Counter()
    excluded["incomplete_exact_key_eligible_listings"] = len(eligible) - len(complete)

    complete_ids = set(complete)
    allowed_ids = {i for i in complete_ids if complete[i][1] in ALLOWED_CATEGORIES}
    excluded_ids = complete_ids - allowed_ids
    excluded["category_not_allowed_complete_key_listings"] = len(excluded_ids)
    no_brand_ids = {i for i in allowed_ids if not has_flag(eligible[i], "brand_conflict")}
    excluded["brand_conflict_listings"] = len(allowed_ids) - len(no_brand_ids)
    retained_ids = {i for i in no_brand_ids if valid_model_reference(complete[i][2])}
    excluded["implausible_model_reference_listings"] = len(no_brand_ids) - len(retained_ids)

    allowed_by_key: dict[tuple, list[str]] = defaultdict(list)
    for i in allowed_ids:
        allowed_by_key[complete[i]].append(i)
    brand_by_key: dict[tuple, list[str]] = defaultdict(list)
    for i in no_brand_ids:
        brand_by_key[complete[i]].append(i)
    retained_by_key: dict[tuple, list[str]] = defaultdict(list)
    for i in retained_ids:
        retained_by_key[complete[i]].append(i)

    funnel_groups = {
        "provisional_exact_key_groups_ge2_retailers": len(provisional),
        "after_allowed_category_groups_ge2_retailers": len(groups_ge2_retailers(allowed_by_key, eligible)),
        "after_brand_conflict_exclusion_groups_ge2_retailers": len(groups_ge2_retailers(brand_by_key, eligible)),
        "after_valid_model_reference_groups_ge2_retailers": len(groups_ge2_retailers(retained_by_key, eligible)),
    }

    retained_groups = groups_ge2_retailers(retained_by_key, eligible)

    # --- Per-group priced / usable / availability / variant analysis ---------
    group_stats: dict[tuple, dict] = {}
    flag_counts: Counter = Counter()
    for key, members in retained_groups.items():
        members = sorted(members)
        priced_retailers = sorted({eligible[m]["retailer_id"] for m in members if priced(primary[m])})
        usable_retailers = sorted({eligible[m]["retailer_id"] for m in members if usable(primary[m])})
        unavailable_priced = sorted({
            eligible[m]["retailer_id"] for m in members
            if priced(primary[m]) and primary[m].get("availability_status") == "unavailable"
        })
        unknown_priced = sorted({
            eligible[m]["retailer_id"] for m in members
            if priced(primary[m]) and primary[m].get("availability_status") not in {"available", "unavailable"}
        })
        pair_flags: list[list[str]] = []
        conflicting_pairs = 0
        cross_retailer_pairs = 0
        for a, b in combinations(members, 2):
            _, flags = comparison(eligible[a], eligible[b])
            pair_flags.append(flags)
            flag_counts.update(flags)
            if not pair_is_clean(flags):
                conflicting_pairs += 1
            if eligible[a]["retailer_id"] != eligible[b]["retailer_id"]:
                cross_retailer_pairs += 1
        group_stats[key] = {
            "members": members,
            "priced_retailers": priced_retailers,
            "usable_retailers": usable_retailers,
            "unavailable_priced_retailers": unavailable_priced,
            "unknown_priced_retailers": unknown_priced,
            "clean": conflicting_pairs == 0,
            "conflicting_pairs": conflicting_pairs,
            "all_pairs": len(pair_flags),
            "cross_retailer_pairs": cross_retailer_pairs,
            "risk_flags": sorted({flag for flags in pair_flags for flag in flags if not pair_is_clean(flags)}),
        }

    def count(predicate) -> int:
        return sum(1 for stats in group_stats.values() if predicate(stats))

    def priority_of(key):
        stats = group_stats[key]
        return (1 if stats["clean"] else 2, len(stats["members"]), -len(stats["usable_retailers"]), key)

    exported_keys = sorted(
        (key for key, stats in group_stats.items() if len(stats["usable_retailers"]) >= 2),
        key=priority_of,
    )

    products: list[dict] = []
    human_review: list[dict] = []
    exported_usable_listings = 0
    exported_priced_listings = 0
    groups_exactly_confirmed = 0
    excluded_confirmed_groups = 0
    priority_rank = 0
    for key in exported_keys:
        stats = group_stats[key]
        members = stats["members"]
        priced_members = [m for m in members if priced(primary[m])]
        usable_members = [m for m in members if usable(primary[m])]
        exactly_confirmed = frozenset(members) in confirmed_sets
        if exactly_confirmed:
            groups_exactly_confirmed += 1
        if exactly_confirmed and exclude_confirmed_groups:
            excluded_confirmed_groups += 1
            continue
        exported_priced_listings += len(priced_members)
        exported_usable_listings += len(usable_members)
        priority_rank += 1
        priority_tier = 1 if stats["clean"] else 2
        offers = []
        for m in priced_members:
            row = primary[m]
            offers.append({
                "listing_id": m,
                "retailer_id": row["retailer_id"],
                "price_mad_cents": parse_cents(row.get("price_mad_cents")),
                "availability_status": row.get("availability_status") or "",
                "usable_available_offer": int(usable(row)),
                "product_url": row.get("product_url") or "",
                "source_url": row.get("source_url") or "",
                "observed_at_utc": row.get("observed_at_utc") or "",
                "collected_at_utc": row.get("collected_at_utc") or "",
                "observation_id": row.get("observation_id") or "",
                "raw_path": row.get("raw_path") or "",
                "parser_version": row.get("parser_version") or "",
                "evidence_sha256": row.get("evidence_sha256") or "",
                "raw_title": row.get("raw_title") or "",
                "raw_model": row.get("raw_model") or "",
            })
        offers.sort(key=lambda offer: (offer["retailer_id"], offer["listing_id"]))
        usable_prices = [parse_cents(primary[m].get("price_mad_cents")) for m in usable_members]
        cheapest = min(
            usable_members,
            key=lambda m: (parse_cents(primary[m].get("price_mad_cents")), m),
        )
        products.append({
            "provisional_group_id": group_id_for(key),
            "normalized_brand": key[0],
            "normalized_category": key[1],
            "full_normalized_reference": key[2],
            "export_status": "provisional_reviewable_not_confirmed",
            "variant_check_status": "clean" if stats["clean"] else "conflicting",
            "risk_flags": "|".join(stats["risk_flags"]),
            "conflicting_pair_count": stats["conflicting_pairs"],
            "all_pairs_checked": stats["all_pairs"],
            "cross_retailer_pair_count": stats["cross_retailer_pairs"],
            "listing_count_retained": len(members),
            "retailer_count_retained": len({eligible[m]["retailer_id"] for m in members}),
            "priced_listing_count": len(priced_members),
            "usable_listing_count": len(usable_members),
            "priced_retailer_count": len(stats["priced_retailers"]),
            "priced_retailer_ids": compact(stats["priced_retailers"]),
            "usable_retailer_count": len(stats["usable_retailers"]),
            "usable_retailer_ids": compact(stats["usable_retailers"]),
            "priced_unavailable_retailer_count": len(stats["unavailable_priced_retailers"]),
            "priced_unavailable_retailer_ids": compact(stats["unavailable_priced_retailers"]),
            "priced_unknown_availability_retailer_count": len(stats["unknown_priced_retailers"]),
            "priced_unknown_availability_retailer_ids": compact(stats["unknown_priced_retailers"]),
            "min_usable_price_mad_cents": min(usable_prices),
            "max_usable_price_mad_cents": max(usable_prices),
            "cheapest_usable_retailer_id": eligible[cheapest]["retailer_id"],
            "cheapest_usable_listing_id": cheapest,
            "offers_json": compact(offers),
            "human_confirmation_status": (
                "confirmed_by_supplied_annotations_gate_passed" if exactly_confirmed
                else "not_confirmed"
            ),
            "priority_tier": priority_tier,
            "priority_rank": priority_rank,
        })
        for a, b in combinations(members, 2):
            if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
                continue
            human_review.append(pair_row(
                eligible[a], eligible[b], group_id_for(key),
                "exact_key_overlap_coverage", evidence,
            ))

    by_category: dict[str, dict] = {}
    for key, stats in group_stats.items():
        bucket = by_category.setdefault(key[1], Counter())
        bucket["retained_groups_ge2_retailers"] += 1
        if len(stats["priced_retailers"]) >= 2:
            bucket["priced_ge2_groups"] += 1
        if len(stats["priced_retailers"]) >= 3:
            bucket["priced_ge3_groups"] += 1
        if len(stats["usable_retailers"]) >= 2:
            bucket["usable_ge2_groups"] += 1
            bucket["exported_products"] += 1
            if stats["clean"]:
                bucket["clean_usable_ge2_groups"] += 1
            else:
                bucket["conflicting_usable_ge2_groups"] += 1
        if len(stats["usable_retailers"]) >= 3:
            bucket["usable_ge3_groups"] += 1
    for key in provisional:
        by_category.setdefault(key[1], Counter())["provisional_groups_ge2_retailers"] += 1

    conflicting_detail = [
        {
            "provisional_group_id": group_id_for(key),
            "normalized_brand": key[0],
            "normalized_category": key[1],
            "full_normalized_reference": key[2],
            "listing_ids": stats["members"],
            "retailer_ids": sorted({eligible[m]["retailer_id"] for m in stats["members"]}),
            "priced_retailer_count": len(stats["priced_retailers"]),
            "usable_retailer_count": len(stats["usable_retailers"]),
            "conflicting_pair_count": stats["conflicting_pairs"],
            "all_pairs_checked": stats["all_pairs"],
            "risk_flags": stats["risk_flags"],
            "exported": len(stats["usable_retailers"]) >= 2,
        }
        for key, stats in sorted(group_stats.items()) if not stats["clean"]
    ]

    summary = {
        "rule_version": RULE_VERSION,
        "interpretation": (
            "Provisional exact-key overlap candidates only. A candidate group, an exported "
            "product row, or a blank review-queue pair is NOT a human confirmation, a "
            "canonical product, or a leakage-safe group. Human-confirmed counts come only "
            "from the existing confirmed_counts gate on an explicitly supplied file."
        ),
        "definitions": {
            "eligible": "scoped_listings.csv scope_status == in_scope and source_type == retailer (audit_matching.load_inputs), DB field agreement enforced.",
            "accepted": "present in primary_offer_listings.csv with primary_offer_status == primary_parser_accepted; the accepted ID set must equal the scoped eligible ID set and match the latest DB observation per listing.",
            "provisional_exact_key_groups_ge2_retailers": "Complete exact_key (normalized brand + prepared category + full normalized reference) buckets over eligible listings with >= 2 distinct retailers, before brand/reference/price filters. This is the run13-comparable funnel stage.",
            "retained": "Complete-key eligible listings in an allowed category, without a brand_conflict review flag, and whose normalized reference passes appliance_compare.preparation.valid_model_reference.",
            "priced_retailer": "Distinct retailer with >= 1 retained listing whose catalog price_mad_cents is a positive integer (any availability).",
            "usable_retailer": "Distinct retailer with >= 1 retained listing that is priced and availability_status == available (usable_available_offer == 1 in the catalog export).",
            "priced_unavailable_retailer": "Distinct retailer with >= 1 retained priced listing whose availability_status == unavailable (out of stock). Reported separately; never counted as usable.",
            "priced_unknown_availability_retailer": "Distinct retailer with >= 1 retained priced listing whose availability is neither available nor unavailable. Whitespace-free unknown stock is never treated as available or out of stock.",
            "clean": "Group where every within-group pair passes comparison() with no *_conflict, *_ambiguous or condition_or_bundle_risk flag (the confirmed_counts contradiction test). Unknown attributes do not block cleanliness and are not treated as equal.",
            "conflicting": "Group with at least one non-clean pair. Conflicting groups with >= 2 usable retailers are still exported, flagged variant_check_status=conflicting, listed in conflicting_groups_detail, and queued for review; they are never counted in clean_* totals and no subgroup is silently salvaged.",
            "products_csv": "One row per retained group with >= 2 usable distinct retailers. offers_json lists every priced retained listing in the group (usable, unavailable and unknown-availability separated by availability_status/usable_available_offer) with integer price_mad_cents, product/source URL, observed/collected UTC times, observation ID, raw_path, parser version and evidence_sha256.",
            "human_review_csv": "audit_matching PAIR_FIELDS pair schema (includes every CONFIRMATION_FIELDS column) for all cross-retailer pairs in exported groups, with comparison signals and retained-evidence hashes. All annotation fields (label, variant_mismatch, canonical_group_id, reviewer, review_status, confirmation_basis, reviewed_at_utc, review_notes) are blank; a reviewer must fill them independently before confirmed_counts can accept them.",
            "priority": "Exported groups are ordered tier 1 (clean, >=2 usable retailers) before tier 2 (conflicting, >=2 usable retailers); within a tier by retained listing count ascending (fastest reviews first), then usable retailer count descending, then (brand, category, reference). priority_rank is the 1-based rank in that order among exported (gap-queue) groups. Priced groups with <2 usable retailers are counted in out_of_stock/priced counts but never exported: that would lower the usable-price gate.",
            "gap_queue_exclusion": "Only with --exclude-confirmed-groups AND --confirmed-annotations: groups whose retained member set exactly equals a gate-validated confirmed group are omitted from products.csv/human_review.csv and counted in already_confirmed_groups_excluded_from_gap_queue. Without the flag (default) behaviour is unchanged: confirmed groups are exported and marked. Subset/superset overlaps are never partially salvaged.",
        },
        "counts": {
            "scoped_listings": len(scoped),
            "eligible_scoped_retailer_listings": len(eligible),
            "primary_parser_accepted_listings": len(primary),
            "complete_exact_key_eligible_listings": len(complete),
            "funnel_groups": funnel_groups,
            "funnel_listings_excluded": {
                "incomplete_exact_key": excluded["incomplete_exact_key_eligible_listings"],
                "category_not_allowed_complete_key": excluded["category_not_allowed_complete_key_listings"],
                "brand_conflict": excluded["brand_conflict_listings"],
                "implausible_model_reference": excluded["implausible_model_reference_listings"],
            },
            "retained_groups_ge2_retailers": len(retained_groups),
            "priced_ge2_groups": count(lambda s: len(s["priced_retailers"]) >= 2),
            "priced_ge3_groups": count(lambda s: len(s["priced_retailers"]) >= 3),
            "usable_ge2_groups": count(lambda s: len(s["usable_retailers"]) >= 2),
            "usable_ge3_groups": count(lambda s: len(s["usable_retailers"]) >= 3),
            "clean_groups": count(lambda s: s["clean"]),
            "conflicting_groups": count(lambda s: not s["clean"]),
            "clean_priced_ge2_groups": count(lambda s: s["clean"] and len(s["priced_retailers"]) >= 2),
            "clean_priced_ge3_groups": count(lambda s: s["clean"] and len(s["priced_retailers"]) >= 3),
            "clean_usable_ge2_groups": count(lambda s: s["clean"] and len(s["usable_retailers"]) >= 2),
            "clean_usable_ge3_groups": count(lambda s: s["clean"] and len(s["usable_retailers"]) >= 3),
            "conflicting_usable_ge2_groups": count(lambda s: not s["clean"] and len(s["usable_retailers"]) >= 2),
            "out_of_stock": {
                "groups_with_any_priced_unavailable_retailer": count(lambda s: bool(s["unavailable_priced_retailers"])),
                "priced_ge2_but_usable_lt2_groups": count(
                    lambda s: len(s["priced_retailers"]) >= 2 and len(s["usable_retailers"]) < 2
                ),
                "group_retailer_pairs_priced_unavailable": sum(len(s["unavailable_priced_retailers"]) for s in group_stats.values()),
            },
            "unknown_availability_priced": {
                "groups_with_any_priced_unknown_retailer": count(lambda s: bool(s["unknown_priced_retailers"])),
                "group_retailer_pairs_priced_unknown": sum(len(s["unknown_priced_retailers"]) for s in group_stats.values()),
            },
            "pairs_in_retained_groups": {
                "all_pairs_checked": sum(s["all_pairs"] for s in group_stats.values()),
                "cross_retailer_pairs": sum(s["cross_retailer_pairs"] for s in group_stats.values()),
                "conflicting_pairs": sum(s["conflicting_pairs"] for s in group_stats.values()),
            },
            "risk_flag_counts_in_retained_groups": dict(sorted(flag_counts.items())),
            "evidence_raw_path_hash_status_counts": hash_statuses,
            "by_category": {
                category: dict(sorted(values.items()))
                for category, values in sorted(by_category.items())
            },
            "exported_products": len(products),
            "already_confirmed_groups_excluded_from_gap_queue": excluded_confirmed_groups,
            "exported_priced_listings_in_products": exported_priced_listings,
            "exported_usable_listings_in_products": exported_usable_listings,
            "human_review_pairs": len(human_review),
            "independently_confirmed_cross_retailer_products_gate": confirmed,
            "exported_groups_exactly_matching_supplied_confirmations": groups_exactly_confirmed,
        },
        "confirmed_annotation_audit": confirmation_audit,
        "conflicting_groups_detail": conflicting_detail,
        "provenance": {
            "cli": shlex.join([sys.executable, "scripts/export_overlap_coverage.py", *sys.argv[1:]]),
            "working_directory": str(Path.cwd()),
            "inputs": {
                "db": {"path": str(db_path), "sha256": db_hash_before},
                "catalog_dir": str(catalog_dir),
                "scoped_listings": {"path": str(scoped_path), "sha256": file_hash(scoped_path)},
                "primary_offer_listings": {"path": str(primary_path), "sha256": file_hash(primary_path)},
                "catalog_summary": catalog_summary,
                "confirmed_annotations": (
                    {"path": str(confirmed_annotations), "sha256": file_hash(Path(confirmed_annotations))}
                    if confirmed_annotations is not None else None
                ),
            },
            "output_dir": str(output_dir),
            "operations": (
                "audit_matching.load_inputs (read-only DB + scoped CSV agreement); "
                "audit_matching.exact_key/comparison for identity and variant checks; "
                "valid_model_reference for reference plausibility; "
                "audit_matching.confirmed_counts only when --confirmed-annotations is supplied; "
                "audit_matching.raw_evidence for retained-evidence hashes in the review queue."
            ),
        },
        "limitations": [
            "Exact-key groups are deterministic proposals, not independently validated products; unknown attributes remain unknown, never equal.",
            "A clean group is only confirmable in principle: it still needs explicit independent human annotations passing confirmed_counts.",
            "Conflicting groups are reported and queued, never subgroup-salvaged or silently dropped.",
            "Prices are the latest catalog observation per listing (integer MAD cents); VAT treatment is whatever the primary-offer export recorded, not independently verified here.",
            "No DB writes, canonical assignments, labels, folds, or network requests occur. Prior output directories are never overwritten.",
        ],
    }

    if file_hash(db_path) != db_hash_before:
        raise ValueError("input database hash changed during export; no outputs written")
    summary["provenance"]["inputs"]["db"]["sha256_after"] = db_hash_before

    output_dir.mkdir(parents=True, exist_ok=False)
    write_csv_new(output_dir / "products.csv", products, PRODUCT_FIELDS)
    write_csv_new(output_dir / "human_review.csv", human_review, PAIR_FIELDS)
    with (output_dir / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, required=True, help="catalog SQLite snapshot (opened read-only)")
    parser.add_argument("--catalog-dir", type=Path, required=True,
                        help="export_primary_offers output directory (scoped_listings.csv, primary_offer_listings.csv, summary.json)")
    parser.add_argument("--output-dir", type=Path, required=True, help="NEW output directory; never overwritten")
    parser.add_argument("--confirmed-annotations", type=Path,
                        help="optional independent-human confirmation CSV, validated with audit_matching.confirmed_counts; never inferred")
    parser.add_argument("--exclude-confirmed-groups", action="store_true",
                        help="omit groups exactly matching gate-validated supplied confirmations from the export (gap queue only; requires --confirmed-annotations)")
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    summary = export_overlap_coverage(
        args.db, args.catalog_dir, args.output_dir,
        confirmed_annotations=args.confirmed_annotations,
        exclude_confirmed_groups=args.exclude_confirmed_groups,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
