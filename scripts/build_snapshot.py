"""Validate normalized SQLite snapshot without changing it."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from appliance_compare.schema import initialize_database


def validate_snapshot(path: Path, *, create_if_missing: bool = False) -> list[str]:
    if not path.exists():
        if not create_if_missing:
            raise FileNotFoundError(f"prepared snapshot not found: {path}")
        initialize_database(path)
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA foreign_keys = ON")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"retailers", "stores", "listings", "canonical_products", "price_observations", "price_labels", "model_predictions", "collection_runs"}
        missing = required - tables
        if missing:
            raise ValueError(f"snapshot missing tables: {sorted(missing)}")
        foreign_key_errors = db.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise ValueError(f"foreign key violations: {foreign_key_errors[:5]}")
        errors = db.execute("PRAGMA integrity_check").fetchone()[0]
        if errors != "ok":
            raise ValueError(f"SQLite integrity check failed: {errors}")
        for observation in db.execute("SELECT observation_id, source_url, observed_at_utc, collected_at_utc, price_mad_cents, struck_price_mad_cents, availability_status, parser_version FROM price_observations"):
            observation_id, url, observed, collected, price, struck, status, parser = observation
            parsed_url = urlsplit(url or "")
            if parsed_url.scheme != "https" or not parsed_url.hostname:
                raise ValueError(f"{observation_id}: invalid HTTPS source URL")
            for value in (observed, collected):
                try:
                    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except (ValueError, AttributeError) as exc:
                    raise ValueError(f"{observation_id}: invalid UTC timestamp") from exc
                if timestamp.utcoffset() != timedelta(0):
                    raise ValueError(f"{observation_id}: timestamp must explicitly use UTC")
            if any(value is not None and (type(value) is not int or value <= 0) for value in (price, struck)):
                raise ValueError(f"{observation_id}: prices must be positive integer MAD cents")
            if status not in {"available", "unavailable", "unknown", "collection_failed"} or not parser:
                raise ValueError(f"{observation_id}: invalid status or missing parser version")
            # A positive observed price may be retained on an unavailable page for
            # traceability (it is not a usable offer). Only an available check
            # without a price, or a failed check with a price, is contradictory.
            if (status == "available" and price is None) or (status == "collection_failed" and price is not None):
                raise ValueError(f"{observation_id}: price contradicts availability")
        for table, key in (("retailers", "retailer_id"), ("stores", "store_id"), ("listings", "listing_id"), ("canonical_products", "canonical_product_id"), ("price_observations", "observation_id")):
            if db.execute(f"SELECT COUNT(*) FROM {table} WHERE {key} IS NULL OR TRIM({key}) = ''").fetchone()[0]:
                raise ValueError(f"{table}: missing stable ID")
        invalid_assignments = db.execute("SELECT COUNT(*) FROM listings WHERE canonical_product_id IS NOT NULL AND canonical_product_id NOT IN (SELECT canonical_product_id FROM canonical_products)").fetchone()[0]
        if invalid_assignments:
            raise ValueError(f"{invalid_assignments} invalid canonical assignments")
        counts = [f"{table}={db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]}" for table in sorted(required)]
        return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data/processed/catalog.sqlite")
    parser.add_argument("--check", action="store_true", help="validate existing read-only snapshot; no creation")
    args = parser.parse_args(argv)
    counts = validate_snapshot(args.db, create_if_missing=not args.check)
    print("schema valid (row counts do not establish dataset readiness); " + ", ".join(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
