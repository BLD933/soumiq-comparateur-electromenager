"""Export hash-verified latest primary offers without changing a catalog or raw evidence.

All paths in retained evidence and scope decisions retain their original meaning
(relative to the working directory). Run from the repository root for catalog data.
Unknown VAT treatment passes the existing parser, but is NOT independent TTC proof.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from contextlib import closing
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
import sqlite3
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.preparation import CORE_CATEGORIES, EXPANDED_CATEGORIES, build_review_candidates, prepare_listing
from scripts.collect_seed_urls import identity, parse_seed_product, require_allowed_url
from scripts.prepare_review import QUEUE_FIELDS, apply_scope_decisions


CATEGORIES = CORE_CATEGORIES
RETAILERS = ("electromall", "electroplus", "switch_electro", "electrokoban", "electro_bousfiha", "tangerois",
             "digitronics", "electroclub", "electroplace", "electromax", "goldvision", "daiko", "oceanmaroc",
             "electroexpert", "electrobayti", "enandn", "jumia", "leprix")
RETAILER_HOSTS = dict(zip(RETAILERS, ("electromall.ma", "electroplus.ma", "switchelectro.ma",
                                     "electrokoban.ma", "electrobousfiha.com", "tangerois.ma",
                                     "digitronics.ma", "electroclub.ma", "electroplace.ma",
                                     "electromax.ma", "goldvision.store", "daiko.ma", "oceanmaroc.com",
                                     "electroexpert.ma", "electrobayti.ma", "enandn.com", "jumia.ma", "leprix.ma")))
DEFAULT_SCOPE_DECISIONS = Path("data/processed/matching_review/scope_decisions.csv")
EXPORT_VERSION = "primary_offer_export_v1"

# The tie-break includes collection time and never filters failed/unknown checks.
LATEST_QUERY = """
SELECT l.*, r.source_type, r.source_url AS retailer_source_url,
       o.observation_id, o.price_mad_cents, o.availability_status,
       o.observed_at_utc, o.collected_at_utc, o.source_url, o.raw_path, o.parser_version
FROM listings l JOIN retailers r USING (retailer_id)
LEFT JOIN price_observations o ON o.observation_id = (
    SELECT p.observation_id FROM price_observations p
    WHERE p.listing_id = l.listing_id
    ORDER BY p.observed_at_utc DESC, p.collected_at_utc DESC, p.observation_id DESC LIMIT 1
)
ORDER BY l.listing_id
"""

# Start with the existing app-data header, then retain every prepared/identity field.
PRIMARY_FIELDS = (
    "listing_id", "retailer_id", "product_url", "raw_title", "raw_brand", "raw_model",
    "normalized_brand", "prepared_category", "prepared_reference", "reference_source",
    "prepared_capacity", "capacity_unit", "finish_tokens", "review_flags", "observation_id",
    "price_mad_cents", "availability_status", "usable_available_offer", "observed_at_utc",
    "collected_at_utc", "source_url", "raw_path", "parser_version", "primary_offer_status", "evidence_sha256",
)


def file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_timestamp(value, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"missing {field} timestamp")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid {field} timestamp: {value!r}") from exc
    if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
        raise ValueError(f"{field} timestamp is not UTC: {value!r}")
    return stamp


def apply_relevant_scope_decisions(prepared: list[dict], path: Path | None) -> int:
    """Reuse the existing evidence/identity checks, ignoring other snapshots' IDs."""
    if path is None:
        return apply_scope_decisions(prepared, None)
    ids = {row["listing_id"] for row in prepared}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        if not fields or "listing_id" not in fields:
            raise ValueError(f"scope ledger lacks listing_id: {path}")
        relevant = [row for row in reader if row["listing_id"] in ids]
    with TemporaryDirectory(prefix="primary-scope-") as temporary:
        filtered = Path(temporary) / "scope_decisions.csv"
        with filtered.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(relevant)
        return apply_scope_decisions(prepared, filtered, quarantine_missing=True)


def _csv_safe(value):
    """Neutralize spreadsheet formula injection in retailer-controlled text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def validate_evidence(row: dict, *, expanded=False, raw_root=None) -> None:
    """Validate the actual seed/refresh sidecar schema, then reparse its bytes.

    Both collectors write requested_url, response_url, status_code,
    collected_at_utc and sha256 in raw_path.with_suffix('.json'). Seed sidecars
    may additionally contain discovery_evidence; it is not an acceptance claim.
    """
    if not row["observation_id"]:
        raise ValueError("no latest observation")
    if row["availability_status"] == "collection_failed" and not row["raw_path"]:
        raise ValueError("latest observation failed; no older observation fallback; no retained raw_path")
    source = {"source_url": "https://" + RETAILER_HOSTS[row["retailer_id"]] + "/"}
    for field in ("retailer_source_url", "product_url", "source_url"):
        require_allowed_url(row[field] or "", source)
    if identity(row["source_url"]) != identity(row["product_url"]):
        raise ValueError("latest source URL identity differs from listing product URL")
    if not row["raw_path"] or row["raw_path"] == "None":
        raise ValueError("latest observation has no retained raw_path")
    path = Path(row["raw_path"]).resolve()
    if raw_root is not None and not path.is_relative_to(Path(raw_root).resolve()):
        raise ValueError("retained raw_path escapes the raw evidence root")
    metadata_path = path.with_suffix(".json")
    row["evidence_metadata_path"] = str(metadata_path)
    raw = path.read_bytes()
    row["evidence_sha256"] = sha256(raw).hexdigest()
    metadata_bytes = metadata_path.read_bytes()
    row["evidence_metadata_sha256"] = sha256(metadata_bytes).hexdigest()
    metadata = json.loads(metadata_bytes)
    if not isinstance(metadata, dict):
        raise ValueError("raw metadata is not an object")
    expected_hash = metadata.get("sha256")
    row["metadata_evidence_sha256"] = expected_hash if isinstance(expected_hash, str) else ""
    if expected_hash != row["evidence_sha256"]:
        raise ValueError("retained raw hash mismatch or missing metadata sha256")
    row["evidence_hash_status"] = "verified_retained_bytes"
    for key in ("requested_url", "response_url"):
        value = metadata.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"raw metadata missing {key}")
        row["evidence_" + key] = value
        require_allowed_url(value, source)
    # Seeds store final URLs; refreshes retain the original requested listing URL.
    # Both schemas explicitly retain the actual same-host response identity.
    if identity(row["source_url"]) not in {identity(metadata["requested_url"]), identity(metadata["response_url"])}:
        raise ValueError("raw requested/response identity does not support latest source URL")
    status = metadata.get("status_code")
    row["evidence_status_code"] = status
    if row["availability_status"] != "collection_failed" and (type(status) is not int or status != 200):
        raise ValueError(f"raw metadata HTTP status is not 200: {status!r}")
    evidence_time = utc_timestamp(metadata.get("collected_at_utc"), "metadata collection")
    row["evidence_collected_at_utc"] = metadata["collected_at_utc"]
    if (evidence_time != utc_timestamp(row["collected_at_utc"], "observation collection")
            or evidence_time != utc_timestamp(row["observed_at_utc"], "observation")):
        raise ValueError("raw metadata timestamp differs from latest observation/collection timestamp")
    if row["availability_status"] == "collection_failed":
        raise ValueError(f"latest observation failed; no older observation fallback (HTTP {status!r})")
    parsed = parse_seed_product(raw, metadata["response_url"])
    row["reparsed_price_mad_cents"] = parsed["price_mad_cents"]
    row["reparsed_availability_status"] = parsed["availability_status"]
    stored_price = row["price_mad_cents"]
    if stored_price is not None and type(stored_price) is not int:
        raise ValueError("stored price is not integer MAD cents")
    if parsed["price_mad_cents"] != stored_price:
        raise ValueError("reparsed/stored latest price mismatch")
    if parsed["availability_status"] != row["availability_status"]:
        raise ValueError("reparsed/stored latest availability mismatch")
    primary_scope = prepare_listing(dict(parsed, source_type="retailer"), expanded=expanded)
    for field in ("raw_title", "raw_brand", "raw_model"):
        expected, observed = row.get(field), parsed.get(field)
        if expected and observed and str(expected).strip().casefold() != str(observed).strip().casefold():
            raise ValueError(f"primary evidence {field} disagrees with listing identity")
    row["primary_evidence_title"] = parsed["raw_title"]
    row["primary_evidence_category"] = primary_scope["prepared_category"]
    if (primary_scope["scope_status"] != "in_scope"
            or primary_scope["prepared_category"] != row["prepared_category"]):
        raise ValueError("primary evidence scope/category disagrees with eligible listing")
    row["primary_offer_status"] = "primary_parser_accepted"
    # Existing parser rejects explicit HT; it does not independently establish TTC.
    row["vat_treatment"] = "not_independently_verified"
    row["usable_available_offer"] = int(row["availability_status"] == "available"
                                       and type(stored_price) is int and stored_price > 0)


def check_primary_row(row, *, expanded, raw_root=None):
    try:
        validate_evidence(row, expanded=expanded, raw_root=raw_root)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        row.update(primary_offer_status="quarantined", scope_status="excluded",
                   scope_reason="latest_primary_evidence_quarantined",
                   quarantine_reason=f"{type(exc).__name__}: {exc}", usable_available_offer=0)
    return row


def row_counts(rows: list[dict]) -> dict:
    accepted = [row for row in rows if row["primary_offer_status"] == "primary_parser_accepted"]
    return dict(raw=len(rows), scoped=sum(row["eligible_scoped_listing"] for row in rows),
                accepted=len(accepted),
                positive_priced=sum(type(row["price_mad_cents"]) is int and row["price_mad_cents"] > 0 for row in accepted),
                usable=sum(row["usable_available_offer"] for row in accepted),
                available=sum(row["availability_status"] == "available" for row in accepted),
                unknown=sum(row["availability_status"] == "unknown" for row in accepted),
                unavailable=sum(row["availability_status"] == "unavailable" for row in accepted),
                quarantine=sum(row["primary_offer_status"] == "quarantined" for row in rows))


def write_csv(path: Path, rows: list[dict], fields: tuple | list) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows([{key: _csv_safe(value) for key, value in row.items()} for row in rows])


def export_primary_offers(db_path: Path, output_dir: Path, *, categories=CATEGORIES,
                          retailers=RETAILERS, scope_decisions: Path | None = DEFAULT_SCOPE_DECISIONS,
                          raw_root: Path | None = None, verified_prior: Path | None = None, verified_prior_sha256: str | None = None) -> dict:
    """Export one read-only snapshot, retaining all rows in the scope audit.

    Only accepted rows are in_scope for downstream audit_matching.load_inputs.
    Quality includes every eligible scoped row, even when its latest evidence is
    quarantined. Empty CSV cells encode None, never an imputed zero or old price.
    Available/unknown/unavailable summary counts describe accepted offers only;
    latest-state counts also report the quarantined/scoped population separately.
    """
    db_path, output_dir = Path(db_path), Path(output_dir)
    if tuple(sorted(categories)) not in (tuple(sorted(CATEGORIES)), tuple(sorted(EXPANDED_CATEGORIES))):
        raise ValueError("categories must be exactly the core or expanded permitted set (no cooker)")
    expanded = set(categories) == set(EXPANDED_CATEGORIES)
    if len(retailers) != len(RETAILERS) or set(retailers) != set(RETAILERS):
        raise ValueError("retailers must be exactly the permitted retailer set")
    if output_dir.exists():
        raise FileExistsError(f"choose a NEW output directory: {output_dir}")
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    if raw_root is None:
        _db = db_path.resolve()
        raw_root = _db.parent.parent / "raw" if _db.parent.name == "processed" else _db.parent
    before = file_hash(db_path)
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        rows = [dict(row) for row in db.execute(LATEST_QUERY)]
        listing_count = db.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
    if listing_count != len(rows):
        raise ValueError("listings missing retailer identity; cannot silently omit raw listings")
    prepared = []
    for row in rows:
        row.update(latest_price_mad_cents=row["price_mad_cents"],
                   latest_availability_status=row["availability_status"],
                   latest_observed_at_utc=row["observed_at_utc"])
        prepared.append(prepare_listing(row, expanded=expanded))
    reviewed = apply_relevant_scope_decisions(prepared, Path(scope_decisions) if scope_decisions is not None else None)
    for row in prepared:
        row.update(prepared_scope_status=row["scope_status"], prepared_scope_reason=row["scope_reason"],
                   primary_offer_status="scope_excluded", usable_available_offer=0,
                   eligible_scoped_listing=0, evidence_sha256="", evidence_hash_status="not_verified",
                   evidence_metadata_path="", evidence_metadata_sha256="", metadata_evidence_sha256="",
                   evidence_requested_url="", evidence_response_url="", evidence_status_code=None,
                   evidence_collected_at_utc="", reparsed_price_mad_cents=None,
                   reparsed_availability_status="", primary_evidence_title="", primary_evidence_category="",
                   quarantine_reason="", vat_treatment="not_verified")
        if row["retailer_id"] not in retailers:
            row.update(scope_status="excluded", scope_reason="retailer_not_permitted")
        elif row["prepared_category"] not in categories:
            row.update(scope_status="excluded")
            if row["prepared_scope_status"] == "in_scope":
                row["scope_reason"] = "category_not_permitted"
        elif row["scope_status"] != "in_scope":
            row["scope_status"] = "excluded"
        else:
            row["eligible_scoped_listing"] = 1
    # Only retained files are processed in parallel; SQLite was closed above.
    quality = [row for row in prepared if row["eligible_scoped_listing"]]
    check = partial(check_primary_row, expanded=expanded, raw_root=raw_root)
    if len(quality) >= 100:
        with ProcessPoolExecutor(max_workers=4) as pool:
            for target, checked in zip(quality, pool.map(check, quality, chunksize=12)):
                target.update(checked)
    else:
        for row in quality:
            check(row)
    reused = 0
    if verified_prior is not None:
        if file_hash(Path(verified_prior)) != verified_prior_sha256:
            raise ValueError("verified prior export hash mismatch")
        with Path(verified_prior).open(encoding="utf-8", newline="") as stream:
            prior = {r["listing_id"]: r for r in csv.DictReader(stream)}
        keys = ("listing_id", "retailer_id", "product_url", "raw_title", "raw_brand", "raw_model",
                "prepared_category", "prepared_reference", "observation_id", "price_mad_cents",
                "availability_status", "observed_at_utc", "collected_at_utc", "source_url", "raw_path", "parser_version")
        for row in quality:
            old = prior.get(row["listing_id"])
            if (old and row["primary_offer_status"] == "quarantined"
                    and row["quarantine_reason"].startswith("FileNotFoundError:")
                    and old.get("primary_offer_status") == "primary_parser_accepted"
                    and old.get("evidence_hash_status") in {"verified_retained_bytes", "verified_prior_export"}
                    and len(old.get("evidence_sha256", "")) == 64
                    and all(str(row.get(k) if row.get(k) is not None else "") == old.get(k, "") for k in keys)):
                for key in row:
                    if key in old:
                        row[key] = old[key]
                row["price_mad_cents"] = int(old["price_mad_cents"]) if old["price_mad_cents"] else None
                row["usable_available_offer"] = int(old["usable_available_offer"])
                row["eligible_scoped_listing"] = 1
                row["evidence_hash_status"] = "verified_prior_export"
                reused += 1
    accepted = [row for row in prepared if row["primary_offer_status"] == "primary_parser_accepted"]
    candidates = build_review_candidates(accepted)
    fields = list(PRIMARY_FIELDS) + sorted(set().union(*(row.keys() for row in prepared)) - set(PRIMARY_FIELDS))
    if not prepared:
        # Keep audit input validation possible even for a completely empty snapshot.
        fields += ["source_type", "scope_status", "scope_reason", "latest_price_mad_cents",
                   "latest_availability_status", "latest_observed_at_utc", "quarantine_reason"]
    summary = dict(
        export_version=EXPORT_VERSION, input_db=str(db_path), input_db_sha256_before=before,
        database_open_mode="SQLite URI mode=ro; one BEGIN snapshot; no writes",
        latest_order=["observed_at_utc DESC", "collected_at_utc DESC", "observation_id DESC"],
        categories=list(categories), retailers=list(RETAILERS), counts=row_counts(prepared),
        by_retailer={key: row_counts([row for row in prepared if row["retailer_id"] == key])
                     for key in sorted(set(RETAILERS) | {row["retailer_id"] for row in prepared})},
        by_category={key: row_counts([row for row in prepared if (row["prepared_category"] or "unresolved") == key])
                     for key in sorted(set(categories) | {row["prepared_category"] or "unresolved" for row in prepared})},
        quarantine_reasons=dict(sorted(Counter(row["quarantine_reason"] for row in quality
                                               if row["primary_offer_status"] == "quarantined").items())),
        scope_reasons=dict(sorted(Counter(row["scope_reason"] for row in prepared).items())),
        scoped_latest_availability=dict(sorted(Counter(row["availability_status"] or "no_observation" for row in quality).items())),
        reviewed_scope_exclusions=reviewed, scope_decisions_path=str(scope_decisions) if scope_decisions is not None else None,
        review_candidates=len(candidates), annotations=0, canonical_assignments_created=0,
        labels_created=0, network_requests=0, reused_verified_observations=reused,
        limitations=["Unknown VAT treatment is allowed by the existing parser, NOT independent TTC proof; explicit HT is excluded.",
                     "Accepted listings/offers are not independently validated canonical products or cross-retailer matches.",
                     "No older observation fallback, price backfill, canonical assignments, labels, or network requests.",
                     "Missing or incompatible seed/refresh metadata quarantines a listing, even if a legacy parser accepted it.",
                     "Retained raw paths and scope-decision evidence paths resolve relative to the current working directory.",
                     "Unknown stock and unavailable prices remain explicit; only available positive-priced accepted offers are usable.",
                     "Exact-key candidate/product counts must be computed separately with scripts/audit_matching.py."],
    )
    after = file_hash(db_path)
    if before != after:
        raise ValueError("input database hash changed during export; no outputs written")
    summary["input_db_sha256_after"] = after
    output_dir.mkdir(parents=True, exist_ok=False)
    write_csv(output_dir / "primary_offer_listings.csv", accepted, fields)
    write_csv(output_dir / "primary_offer_quality.csv", quality, fields)
    write_csv(output_dir / "scoped_listings.csv", prepared, fields)
    write_csv(output_dir / "review_candidates.csv", candidates, QUEUE_FIELDS)
    with (output_dir / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True, help="NEW output directory; never overwritten")
    parser.add_argument("--expanded", action="store_true", help="include the nine additional appliance categories")
    parser.add_argument("--raw-root", type=Path, default=None,
                        help="confine retained evidence to this root (default: sibling data/raw of the DB's data dir)")
    parser.add_argument("--scope-decisions", default=str(DEFAULT_SCOPE_DECISIONS),
                        help="reviewed scope exclusion CSV; use 'none' only when intentionally not applying a ledger")
    parser.add_argument("--verified-prior", type=Path, help="Previously hash-validated export; reuse only identical observations")
    parser.add_argument("--verified-prior-sha256", help="Hash captured after validating the prior DB/export pair")
    args = parser.parse_args(argv)
    decisions = None if args.scope_decisions.lower() == "none" else Path(args.scope_decisions)
    summary = export_primary_offers(args.db, args.output_dir, scope_decisions=decisions, raw_root=args.raw_root,
                                    categories=EXPANDED_CATEGORIES if args.expanded else CATEGORIES, verified_prior=args.verified_prior, verified_prior_sha256=args.verified_prior_sha256)
    print(json.dumps(summary["counts"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
