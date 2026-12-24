"""Read-only evidence proposals for a recorded exact-key audit sample and census.

No proposal is a gold label, independent confirmation, or canonical assignment.
The human_review.csv handoff deliberately leaves every annotation field blank.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urljoin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bs4 import BeautifulSoup
from appliance_compare.normalize import normalize_reference, normalize_text
from appliance_compare.preparation import prepare_listing
from appliance_compare.refresh import _identity, _nodes, parse_primary_offer
from scripts.audit_matching import (
    ANNOTATION_FIELDS, compact, confirmed_counts, file_hash, load_inputs, read_csv, write_csv,
)

RULE_VERSION = "assistant_primary_identity_review_v1"
OUTCOMES = ("proposed_positive", "proposed_negative", "proposed_variant_mismatch", "uncertain")
CORE_SPECS = {
    "refrigerator": ("capacity", "finish"),
    "dishwasher": ("capacity", "finish"),
    "washing_machine": ("capacity", "spin_speed", "finish"),
    "oven": ("capacity", "finish"),
}
SPEC_NAMES = ("capacity", "finish", "spin_speed", "dimensions", "power", "edition", "energy_class", "condition")
FINISHES = {"blanc": "white", "blanche": "white", "white": "white", "noir": "black", "noire": "black", "black": "black", "gris": "grey", "grise": "grey", "grey": "grey", "gray": "grey", "inox": "inox", "silver": "silver", "argent": "silver"}
NUMBER = r"\d+(?:[.,]\d+)?"
CONDITION_RISK = re.compile(r"\b(?:reconditionne\w*|occasion|open box|refurbished|deball\w*|exposition|bundle|lot de|ensemble de|pack)\b|\s\+\s")
PROPOSAL_FIELDS = (
    "sample_membership", "proposal", "review_basis", "proposal_reasons", "core_spec_policy",
    "primary_identity_a", "primary_identity_b", "primary_specs_a", "primary_specs_b",
    "primary_evidence_a", "primary_evidence_b", "evidence_conflicts", "unknown_core_specs",
    "proposed_group_id",
)


def text(value) -> str:
    """Retain decimals, suffixes and units while removing accents/HTML markup."""
    if value is None:
        return ""
    raw = BeautifulSoup(str(value), "html.parser").get_text(" ") if "<" in str(value) else str(value)
    raw = unicodedata.normalize("NFKD", raw)
    return " ".join("".join(c for c in raw if not unicodedata.combining(c)).casefold().split())


def value_text(value) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("value") or "")
    return "" if value is None else str(value)


def numeric(value: str) -> str:
    # Extraction is bounded to short decimal numbers; avoid float equality.
    from decimal import Decimal
    return format(Decimal(value.replace(",", ".")).normalize(), "f")


def extract_specs(products: list[dict], category: str) -> tuple[dict, dict]:
    """Extract only explicit claims; preserve ambiguous values and their locators.

    Descriptions can contain component/total volumes: multiple capacities are
    ambiguous, never silently summed or treated as net/gross synonyms. Finish
    comes from the product name/color field, not a stainless-steel interior.
    """
    claims = defaultdict(list)

    def add(name, value, locator, excerpt):
        record = {"value": value, "locator": locator, "excerpt": str(excerpt)}
        if record not in claims[name]:
            claims[name].append(record)

    for product in products:
        node, root = product["node"], product["locator"]
        sources = [(field, value_text(node[field])) for field in ("name", "description") if node.get(field)]
        props = node.get("additionalProperty", [])
        for index, prop in enumerate(props if isinstance(props, list) else [props]):
            if isinstance(prop, dict):
                sources.append((f"additionalProperty[{index}]", f"{value_text(prop.get('name'))}: {value_text(prop.get('value'))} {prop.get('unitText', '')}"))
        for field, raw in sources:
            content = text(raw)
            locator = root + "." + field
            expected = {"washing_machine": "kg", "dishwasher": "places", "refrigerator": "l", "oven": "l"}.get(category)
            for match in re.finditer(rf"(?<![\w.,])({NUMBER})\s*(kg\b|litres?\b|l\b|couverts?|places?\b|c(?:v|vrt)?\b)", content):
                unit = match[2]
                unit = "kg" if unit == "kg" else "places" if unit.startswith(("couvert", "place")) or unit in {"c", "cv", "cvrt"} else "l"
                preceding = content[max(0, match.start() - 35):match.start()]
                if unit == "kg" and re.search(r"\b(?:poids|weight)\b[^.;\n]*$", preceding):
                    continue
                if unit == expected and float(match[1].replace(",", ".")) > 0:
                    add("capacity", numeric(match[1]) + " " + unit, locator, raw)
            for match in re.finditer(r"(?<![\w.,])((?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?)\s*(?:tr(?:s)?\s*/?\s*min|rpm|tours?\s*/?\s*min)\b", content):
                add("spin_speed", numeric(match[1].replace(" ", "")) + " rpm", locator, raw)
            for match in re.finditer(rf"(?<![\d.])({NUMBER})\s*[x×*]\s*({NUMBER})\s*[x×*]\s*({NUMBER})\s*(mm|cm|m)\b", content):
                from decimal import Decimal
                scale = {"mm": 1, "cm": 10, "m": 1000}[match[4]]
                dimensions = "x".join(format((Decimal(v.replace(",", ".")) * scale).normalize(), "f") for v in match.group(1, 2, 3))
                add("dimensions", dimensions + " mm (source axis order)", locator, raw)
            for match in re.finditer(rf"\b({NUMBER})\s*(kw|watts?|w)\b", content):
                from decimal import Decimal
                watts = Decimal(match[1].replace(",", ".")) * (1000 if match[2] == "kw" else 1)
                add("power", format(watts.normalize(), "f") + " W", locator, raw)
            for match in re.finditer(r"\b(?:serie|series|generation|edition)\s+([a-z]*\d+[a-z0-9]*)\b", content):
                add("edition", match[1], locator, raw)
            for match in re.finditer(r"\bclasse\s+(?:energetique\s*[:–-]?\s*)?([a-g](?:\+{1,3})?)(?![a-z+])", content):
                add("energy_class", match[1].upper(), locator, raw)
        for field in ("name", "color"):
            raw = value_text(node.get(field))
            finishes = sorted({FINISHES[word] for word in (normalize_text(raw) or "").split() if word in FINISHES})
            if finishes:
                add("finish", "|".join(finishes), root + "." + field, raw)
        if CONDITION_RISK.search(text(node.get("name"))):
            add("condition", "condition_or_bundle_risk", root + ".name", node["name"])
        owners = [(root, node)]
        offers = node.get("offers", [])
        owners += [(root + f".offers[{index}]", offer) for index, offer in enumerate(offers if isinstance(offers, list) else [offers]) if isinstance(offer, dict)]
        for locator, owner in owners:
            if owner.get("itemCondition"):
                condition = str(owner["itemCondition"]).rsplit("/", 1)[-1]
                add("condition", condition, locator + ".itemCondition", owner["itemCondition"])
    specs = {name: sorted({claim["value"] for claim in claims[name]}) for name in SPEC_NAMES}
    return specs, {name: claims[name] for name in SPEC_NAMES}


def primary_products(html: bytes, url: str) -> list[dict]:
    """Mirror the existing primary-offer selector, retaining JSON-LD locators."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("h1")
    heading_text = " ".join(heading.get_text().split()).casefold() if heading else None
    products = []
    for script_index, script in enumerate(soup.select('script[type="application/ld+json"]')):
        try:
            nodes = list(_nodes(json.loads(script.get_text())))
        except (ValueError, TypeError):
            continue
        for node_index, node in enumerate(nodes):
            types = node.get("@type", [])
            if "Product" not in ([types] if isinstance(types, str) else types):
                continue
            product_url = node.get("url") or node.get("@id")
            if product_url:
                if _identity(urljoin(url, str(product_url))) != _identity(url):
                    continue
            elif heading_text != " ".join(str(node.get("name", "")).split()).casefold():
                continue
            # Sparse duplicate Product nodes are retained, not confused with a
            # separate product; they can contribute a conflicting explicit brand.
            products.append({"locator": f"script[type=application/ld+json][{script_index}].primary_nodes[{node_index}]", "node": node})
    return products


def build_listing_evidence(row: dict, scoped: dict, verify_hash) -> dict:
    path = Path(row["raw_path"])
    origin = "primary_offer_listings" if row["primary_offer_status"] == "primary_parser_accepted" else "fallback_retained_evidence"
    digest = verify_hash(path, row["evidence_sha256"], origin)
    html = path.read_bytes()
    products = primary_products(html, row["product_url"])
    errors = []
    if row["primary_offer_status"] != "primary_parser_accepted":
        errors.append("no_primary_parser_accepted_listing; retained_identity_inspected_only")
    try:
        parse_primary_offer(html, row["product_url"], "retailer")
    except ValueError as exc:
        errors.append("primary_offer_reparse: " + str(exc))
    brands, references, categories = set(), set(), set()
    ref_claims = []
    for product in products:
        node, locator = product["node"], product["locator"]
        brand = normalize_text(value_text(node.get("brand")))
        if brand:
            brands.add(brand)
        for field in ("model", "mpn", "sku"):
            raw = value_text(node.get(field))
            reference = normalize_reference(raw)
            if reference:
                references.add(reference)
                ref_claims.append({"field": field, "raw": raw, "full_normalized_reference": reference, "locator": locator + "." + field})
        if node.get("name"):
            prepared = prepare_listing({"raw_title": node["name"], "source_type": "retailer"})
            if prepared["prepared_category"]:
                categories.add(prepared["prepared_category"])
    specs, claims = extract_specs(products, scoped["prepared_category"])
    if not products:
        errors.append("no_primary_jsonld_product")
    for name, values in (("brand", brands), ("full_reference", references), ("category", categories)):
        if len(values) != 1:
            errors.append(name + ("_missing" if not values else "_ambiguous"))
    if brands and brands != {scoped["normalized_brand"]}:
        errors.append("primary_brand_vs_scoped_conflict")
    if categories and categories != {scoped["prepared_category"]}:
        errors.append("primary_category_vs_scoped_conflict")
    # A structured reference disagreeing with the title/key is not truncated or
    # repaired by prefix matching. Keep it unresolved even when both shops copy it.
    prepared_ref = normalize_reference(scoped.get("raw_model") or scoped.get("prepared_reference"))
    if references and references != {prepared_ref}:
        errors.append("primary_full_reference_vs_exact_key_conflict")
    return {
        "listing_id": row["listing_id"], "retailer_id": row["retailer_id"],
        "source_url": row["source_url"], "product_url": row["product_url"],
        "raw_path": row["raw_path"], "sha256": digest, "hash_status": "verified_retained_bytes",
        "observation_id": row["observation_id"], "observed_at_utc": row["observed_at_utc"],
        "primary_offer_status": row["primary_offer_status"],
        "identity": {"brands": sorted(brands), "full_references": sorted(references), "categories": sorted(categories), "reference_claims": ref_claims},
        "specs": specs, "spec_claims": claims, "errors": sorted(errors),
        "primary_jsonld_products": products,
    }


def propose_pair(pair: dict, evidence_a: dict, evidence_b: dict, in_sample: bool) -> dict:
    """Public proposal boundary: missing or contradictory core claims never match."""
    a, b = evidence_a, evidence_b
    conflicts, unknown, reasons = [], [], []
    identity = ("brands", "full_references", "categories")
    for key in identity:
        left, right = a.get("identity", {}).get(key, []), b.get("identity", {}).get(key, [])
        if len(left) == len(right) == 1 and left != right:
            conflicts.append(key + ": " + compact(left) + " != " + compact(right))
    category = pair["prepared_category_a"]
    core = CORE_SPECS.get(category, ())
    for name in SPEC_NAMES:
        left, right = a.get("specs", {}).get(name, []), b.get("specs", {}).get(name, [])
        if len(left) > 1 or len(right) > 1:
            reasons.append(name + "_ambiguous: a=" + compact(left) + "; b=" + compact(right))
        elif left and right and left != right:
            conflicts.append(name + ": " + compact(left) + " != " + compact(right))
        if name in (*core, "condition") and (len(left) != 1 or len(right) != 1):
            unknown.append(name)
    errors = ["a:" + error for error in a.get("errors", [])] + ["b:" + error for error in b.get("errors", [])]
    condition_values = a.get("specs", {}).get("condition", []) + b.get("specs", {}).get("condition", [])
    condition_risk = any(value not in {"NewCondition"} for value in condition_values)
    if condition_risk:
        reasons.append("explicit_non_new_or_bundle_condition_requires_human_resolution")
    # Existing audit conflicts remain visible and unresolved. Richer snippets do
    # not silently overrule conservative audit policy (including finish tokens).
    original_conflicts = [flag for flag in pair.get("risk_flags", "").split("|") if "conflict" in flag or "ambiguous" in flag or flag == "condition_or_bundle_risk"]
    reasons += errors
    if any(item.startswith(("brands:", "categories:")) for item in conflicts):
        proposal = "proposed_negative"
    elif any(item.startswith("full_references:") for item in conflicts):
        proposal = "proposed_variant_mismatch"
    elif conflicts:
        proposal = "proposed_variant_mismatch"
    elif errors or unknown or reasons or condition_risk or original_conflicts or not core:
        proposal = "uncertain"
    else:
        proposal = "proposed_positive"
        reasons.append("matching explicit primary brand, complete reference and category; all category core specs and explicit condition observed and equal; no observed variant conflict")
    if unknown:
        reasons.append("unknown_or_ambiguous_core_specs: " + ", ".join(unknown))
    if original_conflicts:
        reasons.append("unresolved_original_audit_flags: " + ", ".join(original_conflicts))
    if conflicts:
        reasons.append("observed contradictions require source/human resolution; not a gold negative: " + "; ".join(conflicts))
    if not condition_values:
        reasons.append("item_condition_unknown; absence of used/bundle signals is not proof of new condition")
    elif not a.get("specs", {}).get("condition") or not b.get("specs", {}).get("condition"):
        reasons.append("item_condition_unknown_on_one_side")
    result = dict(pair)
    result.update({
        "sample_membership": "fixed_exact_key_sample_100" if in_sample else "census_only_not_in_sample",
        "proposal": proposal, "review_basis": "assistant_evidence_review", "proposal_reasons": compact(reasons),
        "core_spec_policy": compact([*core, "condition"]),
        "primary_identity_a": compact(a.get("identity", {})), "primary_identity_b": compact(b.get("identity", {})),
        "primary_specs_a": compact(a.get("specs", {})), "primary_specs_b": compact(b.get("specs", {})),
        "primary_evidence_a": compact({k: a.get(k) for k in ("raw_path", "sha256", "source_url", "observation_id", "observed_at_utc", "hash_status", "errors")}),
        "primary_evidence_b": compact({k: b.get(k) for k in ("raw_path", "sha256", "source_url", "observation_id", "observed_at_utc", "hash_status", "errors")}),
        "evidence_conflicts": compact(conflicts), "unknown_core_specs": compact(unknown), "proposed_group_id": "",
    })
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_topup.sqlite"))
    parser.add_argument("--scoped-listings", type=Path, default=Path("data/processed/matching_review_topup/scoped_listings.csv"))
    parser.add_argument("--primary-listings", type=Path, default=Path("data/processed/topup_catalog/primary_offer_listings.csv"))
    parser.add_argument("--audit-dir", type=Path, default=Path("data/processed/exact_key_audit_topup"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/exact_key_evidence_review"))
    parser.add_argument("--priced-only", action="store_true",
                        help="review only pairs with positive primary prices on both sides; availability is separate")
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(f"refusing to overwrite review output: {args.output_dir}")
    paths = {"db": args.db, "scoped_listings": args.scoped_listings, "primary_listings": args.primary_listings,
             "sample": args.audit_dir / "exact_key_audit_sample.csv", "census": args.audit_dir / "exact_key_pairs.csv", "audit_summary": args.audit_dir / "summary.json"}
    input_hashes = {key: {"path": str(path), "sha256": file_hash(path)} for key, path in paths.items()}
    audit_summary = json.loads(paths["audit_summary"].read_text())
    for key in ("db", "scoped_listings"):
        if input_hashes[key]["sha256"] != audit_summary["provenance"]["inputs"][key]["sha256"]:
            raise ValueError(f"input no longer matches original audit: {key}")
    _, eligible, observations, _ = load_inputs(args.db, args.scoped_listings)
    sample = read_csv(paths["sample"], ("pair_id", "listing_id_a", "listing_id_b", *ANNOTATION_FIELDS))
    census = read_csv(paths["census"], ("pair_id", "listing_id_a", "listing_id_b", *ANNOTATION_FIELDS))
    source_sample_count = audit_summary["exact_key_sampling"]["sample_pairs"]
    source_census_count = audit_summary["counts"]["exact_key_pairs"]
    if len(sample) != source_sample_count or len(census) != source_census_count:
        raise ValueError("pair counts disagree with the recorded audit")
    by_pair = {row["pair_id"]: row for row in census}
    if len(by_pair) != len(census) or len({row["pair_id"] for row in sample}) != len(sample):
        raise ValueError("duplicate audit pair IDs")
    for row in sample:
        if by_pair.get(row["pair_id"]) != row:
            raise ValueError("sample row is not identical to census row")
    if any(row[field] for row in census for field in ANNOTATION_FIELDS):
        raise ValueError("existing annotations found; do not overwrite or reinterpret human input")
    primary_rows = read_csv(args.primary_listings, ("listing_id", "raw_path", "evidence_sha256", "primary_offer_status"))
    primary = {row["listing_id"]: row for row in primary_rows}
    if len(primary) != len(primary_rows):
        raise ValueError("duplicate primary listing IDs")
    if args.priced_only:
        priced_ids = {listing_id for listing_id, row in primary.items()
                      if re.fullmatch(r"[0-9]+", row.get("price_mad_cents", ""))
                      and int(row["price_mad_cents"]) > 0}
        census = [row for row in census
                  if row["listing_id_a"] in priced_ids and row["listing_id_b"] in priced_ids]
        selected_pairs = {row["pair_id"] for row in census}
        sample = [row for row in sample if row["pair_id"] in selected_pairs]
    if not census:
        raise ValueError("no exact-key pairs in the selected review cohort")
    hashed = {}
    checks = Counter()

    def verify_hash(path, expected, origin):
        key = str(path)
        if key not in hashed:
            hashed[key] = file_hash(path)
        if not expected or hashed[key] != expected:
            raise ValueError(f"raw evidence hash mismatch: {origin}: {path}")
        checks[origin] += 1
        return hashed[key]

    ids = {row["listing_id_" + side] for row in census for side in ("a", "b")}
    for row in census:
        for side in ("a", "b"):
            listing_id = row["listing_id_" + side]
            if listing_id not in eligible:
                raise ValueError("pair no longer eligible: " + listing_id)
            for field in ("retailer_id", "product_url", "raw_title", "raw_model", "prepared_reference", "normalized_brand", "prepared_category"):
                if row[field + "_" + side] != eligible[listing_id].get(field, ""):
                    raise ValueError("pair identity differs from current scoped input: " + listing_id + "." + field)
            for record in json.loads(row["evidence_" + side]):
                verify_hash(Path(record["raw_path"]), record["sha256"], "original_pair_evidence")
    observation_keys = {(row["listing_id"], row["observation_id"], row["raw_path"]) for row in observations}
    evidence = {}
    for listing_id in sorted(ids):
        row = primary.get(listing_id)
        if row is None:
            retained = sorted((item for item in observations if item["listing_id"] == listing_id and item["raw_path"]), key=lambda item: (item["observed_at_utc"], item["observation_id"]))
            if not retained:
                evidence[listing_id] = {"listing_id": listing_id, "errors": ["no_retained_primary_evidence"], "identity": {}, "specs": {}}
                continue
            latest = retained[-1]
            row = {**eligible[listing_id], **latest, "primary_offer_status": "not_primary_parser_accepted", "evidence_sha256": hashed[latest["raw_path"]]}
        elif row["primary_offer_status"] != "primary_parser_accepted":
            raise ValueError("primary status disagrees: " + listing_id)
        if row["product_url"] != eligible[listing_id]["product_url"] or (listing_id, row["observation_id"], row["raw_path"]) not in observation_keys:
            raise ValueError("primary evidence is not linked to original listing/observation: " + listing_id)
        evidence[listing_id] = build_listing_evidence(row, eligible[listing_id], verify_hash)
    sample_ids = {row["pair_id"] for row in sample}
    proposals = [propose_pair(row, evidence[row["listing_id_a"]], evidence[row["listing_id_b"]], row["pair_id"] in sample_ids) for row in census]
    grouped = defaultdict(list)
    for row in proposals:
        grouped[row["provisional_group_id"]].append(row)
    groups = []
    for group_id, rows in sorted(grouped.items()):
        all_positive = all(row["proposal"] == "proposed_positive" for row in rows)
        proposed_id = "proposal_" + group_id if all_positive else ""
        if proposed_id:
            for row in rows:
                row["proposed_group_id"] = proposed_id
        conflicts = [row["pair_id"] for row in rows if json.loads(row["evidence_conflicts"]) or any("conflict" in flag or "ambiguous" in flag or flag == "condition_or_bundle_risk" for flag in row["risk_flags"].split("|"))]
        groups.append({"provisional_group_id": group_id, "proposed_group_id": proposed_id,
                       "status": "proposal_only_not_confirmed" if all_positive else "unresolved_conflict" if conflicts else "unresolved_insufficient_evidence",
                       "listing_ids": compact(sorted({row["listing_id_" + side] for row in rows for side in ("a", "b")})),
                       "pair_ids": compact([row["pair_id"] for row in rows]), "conflicting_pair_ids": compact(conflicts),
                       "outcome_counts": compact(dict(sorted(Counter(row["proposal"] for row in rows).items()))), "review_basis": "assistant_evidence_review"})
    sampled = [row for row in proposals if row["pair_id"] in sample_ids]
    confirmed, confirmation_audit = confirmed_counts(None, eligible)
    unchanged = {key: file_hash(path) == input_hashes[key]["sha256"] for key, path in paths.items()}
    if not all(unchanged.values()):
        raise ValueError("input changed during evidence review")
    counts = lambda rows: {outcome: sum(row["proposal"] == outcome for row in rows) for outcome in OUTCOMES}
    summary = {
        "rule_version": RULE_VERSION, "review_basis": "assistant_evidence_review",
        "sample": {"pairs": len(sampled), "outcomes": counts(sampled),
                   "original_sample_pairs": source_sample_count,
                   "seed": audit_summary["exact_key_sampling"]["seed"],
                   "definition": "Original audit sample intersected with the selected cohort; not a new random sample of that cohort."},
        "census": {"pairs": len(proposals), "outcomes": counts(proposals),
                   "source_pairs": source_census_count, "groups": len(groups),
                   "cohort": "positive_primary_price_both_sides" if args.priced_only else "all_exact_key_pairs",
                   "definition": "All exact-key pairs within the selected cohort; not the general review-candidate population. Group proposals apply only to included members; no unpriced member is promoted."},
        "groups": {"proposed_positive_only": sum(row["status"] == "proposal_only_not_confirmed" for row in groups), "remaining_conflict_group_ids": [row["provisional_group_id"] for row in groups if row["status"] == "unresolved_conflict"], "remaining_insufficient_evidence_group_ids": [row["provisional_group_id"] for row in groups if row["status"] == "unresolved_insufficient_evidence"]},
        "evidence": {"listings": len(ids), "primary_accepted_listings": len(ids & primary.keys()), "without_primary_parser_accepted_listing": sorted(ids - primary.keys()), "fallback_retained_identity_inspected": len(ids - primary.keys()), "unique_raw_files_verified": len(hashed), "hash_comparisons": dict(sorted(checks.items())), "all_input_hashes_unchanged": unchanged},
        "independently_confirmed_cross_retailer_products": confirmed, "confirmed_annotation_audit": confirmation_audit,
        "human_labels_created": 0, "canonical_assignments_created": 0,
        "inputs": input_hashes,
        "policy": {"core_specs_by_category": {key: [*value, "condition"] for key, value in CORE_SPECS.items()}, "reference": "Compare complete normalized structured model/mpn/sku strings; no suffix truncation or prefix equivalence. Conflict with the original key remains uncertain unless opposing full references explicitly differ.", "unknown": "Missing or multiple core values are uncertain, never equal. No title price or guessed retailer stock used as identity evidence.", "conflicts": "Observed core/variant disagreements produce proposals for mismatch, not human negatives; contradictions within one listing remain uncertain. Original audit conflict/ambiguity flags block positive grouping.", "grouping": "Only complete exact-key buckets whose every cross-retailer pair is proposed_positive get a proposal-only group; no DB/canonical writes.", "human_template": "All original label, variant_mismatch, canonical_group_id, reviewer, review_status, confirmation_basis, reviewed_at_utc and review_notes remain blank; extra gold_label/gold_group_id are blank as well."},
        "limitations": ["Assistant evidence proposals are not independent human gold and provide no measured precision, recall or model performance.", "This sample/census covers exact-key pairs only; false negatives outside the exact-key candidate set cannot be estimated.", "Retailer JSON-LD may contain copied, stale or erroneous metadata. Hashes prove retained bytes, not manufacturer truth.", "Multiple refrigerator volumes are not resolved into gross/net/component totals. Finish sets are conservative, not assumed synonyms; dimension axis order is retained.", "Missing non-core dimensions, power, edition or energy class remains explicitly unknown even when a positive proposal is possible; no equality is inferred from missing.", "The handoff file is not valid independent confirmation until a real reviewer supplies labels, coherent groups, provenance and UTC review time under audit_matching.confirmed_counts."],
    }
    args.output_dir.mkdir(parents=True, exist_ok=False)
    fields = (*census[0].keys(), *PROPOSAL_FIELDS)
    write_csv(args.output_dir / "sample_review.csv", sampled, fields)
    write_csv(args.output_dir / "all_exact_pairs_review.csv", proposals, fields)
    human = [{**row, "gold_label": "", "gold_group_id": ""} for row in proposals]
    write_csv(args.output_dir / "human_review.csv", human, (*fields, "gold_label", "gold_group_id"))
    write_csv(args.output_dir / "group_proposals.csv", groups, tuple(groups[0]))
    write_csv(args.output_dir / "raw_hashes.csv", [{"raw_path": path, "sha256": digest, "status": "verified_retained_bytes"} for path, digest in sorted(hashed.items())], ("raw_path", "sha256", "status"))
    (args.output_dir / "primary_listing_evidence.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
