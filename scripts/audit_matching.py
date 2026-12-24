"""Reproducible, read-only exact-key review aids and conservative product counts.

From the repository root (Python 3.12 / pinned .venv):
    .venv/bin/python scripts/audit_matching.py
    .venv/bin/python scripts/audit_matching.py --count-only

Outputs are proposals, not labels, canonical assignments or leakage-safe groups.
An audit sample does not validate its population or constitute human review.
Existing output directories are never overwritten: select a new --output-dir.

Optional --confirmed-annotations accepts a CSV with listing_id_a, listing_id_b,
label (1/0), variant_mismatch (0/1), canonical_group_id, reviewer, review_status
(exactly confirmed), confirmation_basis (exactly independent_human_review), and
reviewed_at_utc (ISO UTC). Positive edges require variant_mismatch=0 and a group;
negative edges require no group. Every group must be connected by positive edges,
have a single complete exact identity, no known variant conflicts, disjoint
membership and at least two eligible retailer IDs. Negative edges inside a group
are rejected. Unknown metadata is not equality, but explicit human confirmation
can cover it. CSV declarations cannot authenticate the named human reviewer.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import random
import re
import shlex
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.normalize import normalize_reference, normalize_text


RULE_VERSION = "exact_key_audit_v1"
LISTINGS_QUERY = """SELECT l.*, r.source_type FROM listings l
JOIN retailers r USING (retailer_id) ORDER BY l.listing_id"""
OBSERVATIONS_QUERY = """SELECT observation_id, listing_id, observed_at_utc, price_mad_cents,
source_url, raw_path, collected_at_utc, parser_version, availability_status
FROM price_observations ORDER BY listing_id, observed_at_utc, observation_id"""
ASSIGNMENTS_QUERY = """SELECT l.canonical_product_id, l.listing_id, l.retailer_id
FROM listings l JOIN retailers r USING (retailer_id)
WHERE r.source_type = 'retailer' AND l.canonical_product_id IS NOT NULL
AND TRIM(l.canonical_product_id) != ''
ORDER BY l.canonical_product_id, l.listing_id"""
ATTRIBUTES = ("capacity", "finish", "dimensions", "power", "edition", "spin_speed", "energy_class")
ANNOTATION_FIELDS = ("label", "variant_mismatch", "canonical_group_id", "reviewer",
                     "review_status", "confirmation_basis", "reviewed_at_utc", "review_notes")
CONFIRMATION_FIELDS = ("listing_id_a", "listing_id_b", *ANNOTATION_FIELDS[:-1])
SIDE_FIELDS = ("retailer_id", "product_url", "raw_title", "raw_model", "prepared_reference",
               "reference_source", "normalized_brand", "prepared_category", "review_flags",
               "prepared_capacity", "capacity_unit", "finish_tokens")
PAIR_FIELDS = ("pair_id", "listing_id_a", "listing_id_b", "provisional_group_id", "population_origin",
               "identity_status", "risk_flags",
               *(f"{attribute}_{field}" for attribute in ATTRIBUTES for field in ("status", "a", "b")),
               *(f"{field}_{side}" for side in ("a", "b") for field in SIDE_FIELDS),
               "evidence_a", "evidence_b", *ANNOTATION_FIELDS)
GROUP_FIELDS = ("provisional_group_id", "normalized_brand", "normalized_category", "full_normalized_reference",
                "listing_ids", "retailer_ids", "listing_count", "retailer_count", "pair_count",
                "conflicting_pairs", "unknown_attribute_pairs", "interpretation")
SCOPED_REQUIRED = ("listing_id", "retailer_id", "source_type", "scope_status", "normalized_brand",
                   "prepared_category", "prepared_reference", "raw_model", "raw_title", "product_url")
NUMBER = r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
DIMENSIONS = re.compile(rf"(?<![\d.])({NUMBER})\s*[x×]\s*({NUMBER})(?:\s*[x×]\s*({NUMBER}))?\s*(mm|cm|m)\b", re.I)
POWER = re.compile(rf"\b({NUMBER})\s*(kw|watts?|w)\b", re.I)
SPEED = re.compile(rf"\b({NUMBER})\s*(?:tr(?:s)?(?:\s*/\s*min)?|rpm|tours?\s*/\s*min)\b", re.I)
EDITION = re.compile(r"\b(?:serie|series|generation|edition)\s+([a-z0-9]+)\b")
CONDITION = re.compile(r"\b(?:reconditionne\w*|occasion|open box|refurbished|deball\w*|exposition|pack|bundle|lot de|ensemble de)\b")


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_csv(path: Path, required: tuple[str, ...]) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"missing or duplicate header: {path}")
        missing = set(required) - set(reader.fieldnames)
        if missing:
            raise ValueError(f"missing fields in {path}: {sorted(missing)}")
        result = []
        for line, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"malformed CSV row {path}:{line}")
            result.append(row)
    return result


def exact_key(row: dict) -> tuple[str, str, str]:
    # Keep every digit and suffix; never truncate/approximate a model reference.
    return (normalize_text(row.get("normalized_brand")) or "",
            normalize_text(row.get("prepared_category")) or "",
            normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or "")


def decimal_value(value) -> Decimal | None:
    try:
        cleaned = str(value).replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
        number = Decimal(cleaned)
        return number if number.is_finite() and number > 0 else None
    except InvalidOperation:
        return None


def number_string(number: Decimal) -> str:
    return format(number.normalize(), "f")


def variant_signals(row: dict) -> tuple[dict, list[str]]:
    """Compare observed signals only; do not fill unknowns from another listing."""
    flags = set(filter(None, row.get("review_flags", "").split("|")))
    signals = {attribute: None for attribute in ATTRIBUTES}
    capacity = decimal_value(row.get("prepared_capacity", ""))
    unit = row.get("capacity_unit", "")
    if capacity is not None and unit in {"kg", "l", "places"} and "capacity_ambiguous" not in flags:
        signals["capacity"] = number_string(capacity) + " " + unit
    finishes = sorted(set(filter(None, row.get("finish_tokens", "").split("|"))))
    if finishes:
        signals["finish"] = "|".join(finishes)
    title = str(row.get("raw_title") or "").casefold()
    # The current schema has no dedicated dimension/power/edition fields. Use
    # retained title evidence; optional explicit raw_* fields support future CSVs.
    dimension_text = str(row.get("raw_dimensions") or title).casefold()
    dimensions = set()
    for match in DIMENSIONS.finditer(dimension_text):
        scale = {"mm": Decimal(1), "cm": Decimal(10), "m": Decimal(1000)}[match[4].casefold()]
        amounts = [decimal_value(match[index]) for index in (1, 2, 3) if match[index]]
        if all(amount is not None for amount in amounts):
            dimensions.add("x".join(number_string(amount * scale) for amount in amounts) + " mm")
    if len(dimensions) == 1:
        signals["dimensions"] = next(iter(dimensions))
    elif len(dimensions) > 1:
        flags.add("dimensions_ambiguous")
    powers = set()
    for amount, unit in POWER.findall(str(row.get("raw_power") or title)):
        number = decimal_value(amount)
        if number is not None:
            powers.add(number_string(number * (1000 if unit.casefold() == "kw" else 1)) + " W")
    if len(powers) == 1:
        signals["power"] = next(iter(powers))
    elif len(powers) > 1:
        flags.add("power_ambiguous")
    speeds = {number_string(number) + " rpm" for value in SPEED.findall(title)
              if (number := decimal_value(value)) is not None}
    if len(speeds) == 1:
        signals["spin_speed"] = next(iter(speeds))
    elif len(speeds) > 1:
        flags.add("spin_speed_ambiguous")
    edition_text = normalize_text(row.get("raw_edition") or title) or ""
    editions = set(EDITION.findall(edition_text))
    if row.get("raw_edition") and not editions:
        editions.add(edition_text)
    if len(editions) == 1:
        signals["edition"] = next(iter(editions))
    elif len(editions) > 1:
        flags.add("edition_ambiguous")
    signals["energy_class"] = normalize_reference(row.get("raw_energy_class"))
    explicit = normalize_reference(row.get("raw_model"))
    prepared = normalize_reference(row.get("prepared_reference"))
    if explicit and prepared and explicit != prepared:
        flags.add("reference_evidence_conflict")
    if row.get("reference_source") == "title_inferred":
        flags.add("title_inferred_reference")
    if CONDITION.search(normalize_text(title) or "") or " + " in title:
        flags.add("condition_or_bundle_risk")
    return signals, sorted(flags)


def comparison(a: dict, b: dict) -> tuple[dict, list[str]]:
    signals_a, flags_a = variant_signals(a)
    signals_b, flags_b = variant_signals(b)
    result = {}
    flags = set(flags_a + flags_b)
    for name, left, right in zip(("brand", "category", "reference"), exact_key(a), exact_key(b)):
        if not left or not right:
            flags.add(name + "_unknown")
        elif left != right:
            flags.add(name + "_conflict")
    for attribute in ATTRIBUTES:
        left, right = signals_a[attribute], signals_b[attribute]
        if left is None and right is None:
            status = "unknown_both"
        elif left is None:
            status = "unknown_a"
        elif right is None:
            status = "unknown_b"
        else:
            status = "equal" if left == right else "conflict"
        result[attribute + "_status"] = status
        result[attribute + "_a"] = left or ""
        result[attribute + "_b"] = right or ""
        if status != "equal":
            flags.add(attribute + "_" + status)
    return result, sorted(flags)


def confirmed_counts(path: Path | None, eligible: dict[str, dict]) -> tuple[int, dict]:
    if path is None:
        return 0, {"supplied": False, "positive_pairs": 0, "negative_pairs": 0, "groups": []}
    rows = read_csv(path, CONFIRMATION_FIELDS)
    memberships = {}
    groups = defaultdict(set)
    edges = defaultdict(list)
    negatives = []
    seen = set()
    reviewers = set()
    for line, row in enumerate(rows, 2):
        def reject(reason):
            raise ValueError(f"invalid confirmation {path}:{line}: {reason}")

        row = {key: value.strip() for key, value in row.items()}
        a, b = row["listing_id_a"], row["listing_id_b"]
        if a == b or a not in eligible or b not in eligible:
            reject("pair must contain two distinct eligible retailer listings")
        if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
            reject("pair must span distinct retailer IDs")
        pair = tuple(sorted((a, b)))
        if pair in seen:
            reject("duplicate/contradictory pair")
        seen.add(pair)
        reviewer = normalize_text(row["reviewer"]) or ""
        if not reviewer or re.search(r"\b(?:assistant|automated|bot|chatgpt|llm|model|proposal|proposed)\b", reviewer):
            reject("named human reviewer provenance is required")
        if row["review_status"] != "confirmed" or row["confirmation_basis"] != "independent_human_review":
            reject("explicit independent human confirmation is required")
        try:
            stamp = datetime.fromisoformat(row["reviewed_at_utc"].replace("Z", "+00:00"))
            if "T" not in row["reviewed_at_utc"] or stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
                reject("reviewed_at_utc must be a UTC datetime")
        except ValueError:
            reject("reviewed_at_utc must be a UTC datetime")
        if row["label"] not in {"0", "1"} or row["variant_mismatch"] not in {"0", "1"}:
            reject("labels and variant_mismatch must be explicit 0 or 1")
        reviewers.add(row["reviewer"])
        group = row["canonical_group_id"]
        if row["label"] == "0":
            if group:
                reject("negative/variant pairs cannot be assigned a positive group")
            negatives.append(pair)
            continue
        if not group or row["variant_mismatch"] != "0":
            reject("positive pair requires a group and no variant mismatch")
        for listing_id in pair:
            if listing_id in memberships and memberships[listing_id] != group:
                reject("overlapping group membership")
            memberships[listing_id] = group
            groups[group].add(listing_id)
        edges[group].append(pair)
    for a, b in negatives:
        if a in memberships and memberships.get(b) == memberships[a]:
            raise ValueError("negative/variant pair lies inside a positive group")
    audited_groups = []
    for group, members in sorted(groups.items()):
        retailers = {eligible[member]["retailer_id"] for member in members}
        if len(retailers) < 2:
            raise ValueError(f"confirmation group {group} lacks two distinct eligible retailers")
        keys = {exact_key(eligible[member]) for member in members}
        if len(keys) != 1 or not all(next(iter(keys))):
            raise ValueError(f"confirmation group {group} lacks a coherent complete exact identity")
        adjacent = defaultdict(set)
        for a, b in edges[group]:
            adjacent[a].add(b)
            adjacent[b].add(a)
        reached = set()
        pending = [min(members)]
        while pending:
            member = pending.pop()
            if member not in reached:
                reached.add(member)
                pending.extend(adjacent[member] - reached)
        if reached != members:
            raise ValueError(f"confirmation group {group} has disconnected positive memberships")
        for a, b in combinations(sorted(members), 2):
            _, flags = comparison(eligible[a], eligible[b])
            if any("conflict" in flag or "ambiguous" in flag or flag == "condition_or_bundle_risk" for flag in flags):
                raise ValueError(f"confirmation group {group} has contradictory identity/variant evidence: {flags}")
        audited_groups.append({"canonical_group_id": group, "listing_ids": sorted(members),
                               "retailer_ids": sorted(retailers)})
    return len(groups), {"supplied": True, "positive_pairs": sum(map(len, edges.values())),
                         "negative_pairs": len(negatives), "reviewers": sorted(reviewers),
                         "groups": audited_groups,
                         "limitation": "Explicit CSV reviewer declarations are not authentication of the human reviewer."}


def load_inputs(db_path: Path, scoped_path: Path) -> tuple[dict, dict, list, list]:
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        listings = {row["listing_id"]: dict(row) for row in db.execute(LISTINGS_QUERY)}
        observations = [dict(row) for row in db.execute(OBSERVATIONS_QUERY)]
        assignments = [dict(row) for row in db.execute(ASSIGNMENTS_QUERY)]
    scoped = {}
    for row in read_csv(scoped_path, SCOPED_REQUIRED):
        listing_id = row["listing_id"]
        if not listing_id or listing_id in scoped or listing_id not in listings:
            raise ValueError(f"unknown/duplicate scoped listing: {listing_id}")
        source = listings[listing_id]
        for field in ("retailer_id", "source_type", "product_url", "raw_model", "raw_title"):
            if row.get(field, "") != (source.get(field) or ""):
                raise ValueError(f"scoped field disagrees with DB: {listing_id}.{field}")
        scoped[listing_id] = row
    eligible = {listing_id: row for listing_id, row in scoped.items()
                if row["scope_status"] == "in_scope" and row["source_type"] in {"retailer", "marketplace"}}
    return scoped, eligible, observations, assignments


def assigned_count(assignments: list[dict], eligible_ids: set[str] | None = None) -> int:
    groups = defaultdict(set)
    for row in assignments:
        if eligible_ids is None or row["listing_id"] in eligible_ids:
            groups[row["canonical_product_id"]].add(row["retailer_id"])
    return sum(len(retailers) >= 2 for retailers in groups.values())


def raw_evidence(observations: list[dict], eligible: dict) -> tuple[dict, dict]:
    evidence = defaultdict(list)
    cache = {}
    statuses = Counter()
    for observation in observations:
        if observation["listing_id"] not in eligible:
            continue
        record = dict(observation)
        raw_path = record["raw_path"]
        if raw_path not in cache:
            path = Path(raw_path) if raw_path else None
            if path is None:
                cache[raw_path] = (None, "missing_path")
            elif not path.is_file():
                cache[raw_path] = (None, "file_unavailable")
            else:
                cache[raw_path] = (file_hash(path), "hashed_retained_bytes")
        record["sha256"], record["hash_status"] = cache[raw_path]
        statuses[record["hash_status"]] += 1
        evidence[record["listing_id"]].append(record)
    return dict(evidence), dict(sorted(statuses.items()))


def pair_row(a: dict, b: dict, group_id: str, origin: str, evidence: dict) -> dict:
    signals, flags = comparison(a, b)
    same_key = exact_key(a) == exact_key(b) and all(exact_key(a))
    ids = (a["listing_id"], b["listing_id"])
    result = {"pair_id": "pair_" + sha256(compact(ids).encode()).hexdigest()[:20],
              "listing_id_a": ids[0], "listing_id_b": ids[1], "provisional_group_id": group_id,
              "population_origin": origin, "identity_status": "exact_key" if same_key else "different_or_unresolved_key",
              "risk_flags": "|".join(flags), **signals}
    for side, listing in (("a", a), ("b", b)):
        result.update({field + "_" + side: listing.get(field, "") for field in SIDE_FIELDS})
        result["evidence_" + side] = compact(evidence.get(listing["listing_id"], []))
    result.update(dict.fromkeys(ANNOTATION_FIELDS, ""))
    return result


def write_csv(path: Path, rows: list[dict], fields: tuple[str, ...]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_expanded.sqlite"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/matching_review_expanded/scoped_listings.csv"))
    parser.add_argument("--review-candidates", type=Path, default=Path("data/processed/matching_review_expanded/review_candidates.csv"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/exact_key_audit"))
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--confirmed-annotations", type=Path)
    parser.add_argument("--count-only", action="store_true", help="print reproducible counts; write no artifacts")
    args = parser.parse_args(args_list)
    if not 0 <= args.sample_size <= 100:
        raise ValueError("sample-size must be between 0 and 100")
    if not args.count_only and args.output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {args.output_dir}")
    scoped, eligible, observations, assignments = load_inputs(args.db, args.scoped_listings)
    confirmed, confirmation_audit = confirmed_counts(args.confirmed_annotations, eligible)
    groups = defaultdict(list)
    for listing_id, row in sorted(eligible.items()):
        key = exact_key(row)
        if all(key):
            groups[key].append(listing_id)
    groups = {key: members for key, members in sorted(groups.items())
              if len({eligible[member]["retailer_id"] for member in members}) >= 2}
    pair_groups = {}
    group_ids = {}
    for key, members in groups.items():
        group_id = "exact_" + sha256(compact(key).encode()).hexdigest()[:20]
        group_ids[key] = group_id
        for a, b in combinations(members, 2):
            if eligible[a]["retailer_id"] != eligible[b]["retailer_id"]:
                pair_groups[(a, b)] = group_id
    candidates = read_csv(args.review_candidates, ("listing_id_a", "listing_id_b"))
    candidate_pairs = set()
    excluded_candidates = 0
    for row in candidates:
        a, b = row["listing_id_a"], row["listing_id_b"]
        if a == b or a not in scoped or b not in scoped:
            raise ValueError(f"malformed/unknown candidate pair: {a}, {b}")
        if a not in eligible or b not in eligible:
            excluded_candidates += 1
            continue
        if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
            raise ValueError(f"candidate pair does not span retailer IDs: {a}, {b}")
        candidate_pairs.add(tuple(sorted((a, b))))
    population = sorted(set(pair_groups) | candidate_pairs)
    evidence, hash_statuses = raw_evidence(observations, eligible)
    all_pairs = []
    for a, b in population:
        origin = "exact_key_and_review_candidate" if (a, b) in pair_groups and (a, b) in candidate_pairs else "exact_key" if (a, b) in pair_groups else "review_candidate"
        all_pairs.append(pair_row(eligible[a], eligible[b], pair_groups.get((a, b), ""), origin, evidence))
    exact_pairs = [row for row in all_pairs if row["provisional_group_id"]]
    queue = [row for row in all_pairs if row["risk_flags"] or row["identity_status"] != "exact_key"]
    sampled_indices = sorted(random.Random(args.seed).sample(range(len(all_pairs)), min(args.sample_size, len(all_pairs))))
    sample = [all_pairs[index] for index in sampled_indices]
    exact_sampled_indices = sorted(random.Random(args.seed).sample(range(len(exact_pairs)), min(args.sample_size, len(exact_pairs))))
    exact_sample = [exact_pairs[index] for index in exact_sampled_indices]
    grouped_pairs = defaultdict(list)
    for row in exact_pairs:
        grouped_pairs[row["provisional_group_id"]].append(row)
    group_rows = []
    for key, members in groups.items():
        group_id = group_ids[key]
        pairs = grouped_pairs[group_id]
        group_rows.append(dict(provisional_group_id=group_id, normalized_brand=key[0], normalized_category=key[1],
                               full_normalized_reference=key[2], listing_ids=compact(members),
                               retailer_ids=compact(sorted({eligible[member]["retailer_id"] for member in members})),
                               listing_count=len(members), retailer_count=len({eligible[member]["retailer_id"] for member in members}),
                               pair_count=len(pairs), conflicting_pairs=sum("conflict" in row["risk_flags"] for row in pairs),
                               unknown_attribute_pairs=sum(any(row[attribute + "_status"].startswith("unknown") for attribute in ATTRIBUTES) for row in pairs),
                               interpretation="Unvalidated exact-key bucket; not a canonical product or leakage-safe group."))
    input_paths = {"db": args.db, "scoped_listings": args.scoped_listings, "review_candidates": args.review_candidates}
    if args.confirmed_annotations:
        input_paths["confirmed_annotations"] = args.confirmed_annotations
    summary = {
        "rule_version": RULE_VERSION,
        "counts": {
            "scoped_input_listings": len(scoped), "eligible_in_scope_retailer_listings": len(eligible),
            "eligible_listings_missing_exact_key": sum(not all(exact_key(row)) for row in eligible.values()),
            "provisional_exact_key_groups": len(groups), "listings_in_provisional_groups": sum(map(len, groups.values())),
            "exact_key_pairs": len(exact_pairs), "exact_pairs_with_known_conflicts": sum("conflict" in row["risk_flags"] for row in exact_pairs),
            "exact_pairs_with_unknown_attributes": sum(any(row[attribute + "_status"].startswith("unknown") for attribute in ATTRIBUTES) for row in exact_pairs),
            "eligible_review_candidate_pairs": len(candidate_pairs), "excluded_ineligible_candidate_rows": excluded_candidates,
            "borderline_variant_queue_pairs": len(queue),
            "db_assigned_cross_retailer_groups": assigned_count(assignments),
            "db_assigned_eligible_cross_retailer_groups": assigned_count(assignments, set(eligible)),
            "independently_confirmed_cross_retailer_products": confirmed,
            "canonical_assignments_created": 0, "human_labels_created": 0,
        },
        "sampling": {
            "population_definition": "Unique eligible cross-retailer input review pairs union all complete exact-key cross-retailer pairs (not the complete brand/category Cartesian product).",
            "population_pairs": len(all_pairs), "sample_pairs": len(sample), "requested_maximum": args.sample_size,
            "seed": args.seed, "algorithm": "Python random.Random(seed).sample on lexicographically sorted listing-ID pairs; selected rows sorted by population index.",
            "sample_exact_key_pairs": sum(bool(row["provisional_group_id"]) for row in sample),
            "sample_risk_pairs": sum(bool(row["risk_flags"]) for row in sample),
            "interpretation": "Random audit selection only: not validation of a bucket/population, not an independent human review, not human-labelled gold.",
        },
        "exact_key_sampling": {
            "population_definition": "All complete exact-key cross-retailer pairs, including flagged conflicts and unknown attributes; not a high-confidence or validated bucket.",
            "population_pairs": len(exact_pairs), "sample_pairs": len(exact_sample), "requested_maximum": args.sample_size,
            "seed": args.seed, "is_census": len(exact_sample) == len(exact_pairs),
            "algorithm": "Python random.Random(seed).sample on sorted exact-key listing-ID pairs; selected rows sorted by population index.",
            "interpretation": "Prioritized review selection only; neither a completed audit nor independent human labels.",
        },
        "confirmed_annotation_audit": confirmation_audit,
        "evidence": {"observations_for_eligible_listings": sum(map(len, evidence.values())),
                     "raw_path_hash_status_counts": hash_statuses,
                     "eligible_listings_without_observations": len(set(eligible) - set(evidence)),
                     "hash_semantics": "SHA-256 of currently retained raw file bytes; unavailable paths retain URL/path and a null hash, never an invented digest."},
        "provenance": {
            "cli": shlex.join([sys.executable, "scripts/audit_matching.py", *args_list]),
            "resolved_arguments": {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()},
            "working_directory": str(Path.cwd()), "python": sys.version.split()[0],
            "inputs": {name: {"path": str(path), "sha256": file_hash(path)} for name, path in input_paths.items()},
            "queries": {"listings": LISTINGS_QUERY, "observations": OBSERVATIONS_QUERY, "db_assignments": ASSIGNMENTS_QUERY},
            "db_assignment_count_operation": "Group db_assignments rows by canonical_product_id; count groups with >=2 distinct retailer_id values. Eligible variant first filters rows to supplied in_scope retailer listing IDs. Neither operation establishes human validation.",
            "confirmed_count_operation": "Count disjoint coherent positive groups in explicitly supplied independent-human-confirmation CSV after strict validation; absent CSV => 0. Negative/variant edges cannot belong to a positive group.",
            "eligibility_operation": "scope_status == in_scope and source_type == retailer; CSV listing ID, retailer ID, source type, URL, title and raw model must agree with read-only DB.",
            "identity_operation": "Identical nonempty normalized_brand, prepared_category, and full normalized raw_model (fallback prepared_reference); normalize_reference removes punctuation/spacing, not digits/suffixes.",
        },
        "limitations": [
            "Scope and exact-key groups are deterministic proposals, not independently validated products.",
            "No DB writes, canonical assignments, model fitting, labels, history backfill or fold assignments occur.",
            "Provisional buckets and sampled pairs must not be described as leakage-safe or independent human review.",
            "Missing capacity, finish, dimensions, power, edition, speed and energy are unknown, never equal. Known conflicting attributes remain visible even within identical-reference buckets.",
            "Dimension axis order is retained; only explicit 2/3-axis unit-bearing dimensions are compared. Finish token sets are conservative, not assumed synonyms. Multiple distinct extracted values are ambiguous/unknown.",
            "Human counts require explicit independent-review declarations; this offline tool cannot authenticate reviewers. Conservative confirmations must resolve known identity/variant contradictions before inclusion.",
            "Distinct eligible retailer listing count is not a product count: 500 products across >=2 retailers require at least 1000 distinct listings, even before independent validation.",
        ],
    }
    if not args.count_only:
        # Do not overwrite human edits or prior generated evidence on reruns.
        args.output_dir.mkdir(parents=True, exist_ok=False)
        write_csv(args.output_dir / "exact_key_groups.csv", group_rows, GROUP_FIELDS)
        write_csv(args.output_dir / "exact_key_pairs.csv", exact_pairs, PAIR_FIELDS)
        write_csv(args.output_dir / "audit_sample.csv", sample, PAIR_FIELDS)
        write_csv(args.output_dir / "exact_key_audit_sample.csv", exact_sample, PAIR_FIELDS)
        write_csv(args.output_dir / "borderline_variant_queue.csv", queue, PAIR_FIELDS)
        (args.output_dir / "listing_evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
