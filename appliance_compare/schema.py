"""SQLite schema for traceable appliance listings and price history."""

from pathlib import Path
import sqlite3


def initialize_database(path: Path) -> None:
    """Create project tables without replacing existing data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS retailers (
                retailer_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                source_type TEXT NOT NULL,
                access_checked_at TEXT
            );
            CREATE TABLE IF NOT EXISTS stores (
                store_id TEXT PRIMARY KEY,
                retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
                name TEXT NOT NULL,
                address TEXT,
                city TEXT,
                latitude REAL,
                longitude REAL,
                location_source_url TEXT,
                location_verified INTEGER NOT NULL DEFAULT 0 CHECK(location_verified IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS canonical_products (
                canonical_product_id TEXT PRIMARY KEY,
                brand TEXT,
                model_reference TEXT,
                category TEXT,
                capacity REAL,
                dimensions TEXT,
                energy_class TEXT
            );
            CREATE TABLE IF NOT EXISTS listings (
                listing_id TEXT PRIMARY KEY,
                retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
                seller_id TEXT,
                source_product_id TEXT NOT NULL,
                canonical_product_id TEXT REFERENCES canonical_products(canonical_product_id),
                product_url TEXT NOT NULL,
                raw_title TEXT,
                raw_brand TEXT,
                raw_model TEXT,
                raw_category TEXT,
                raw_capacity TEXT,
                raw_energy_class TEXT,
                first_seen_at_utc TEXT NOT NULL,
                last_seen_at_utc TEXT NOT NULL,
                UNIQUE(retailer_id, seller_id, source_product_id)
            );
            CREATE TABLE IF NOT EXISTS price_observations (
                observation_id TEXT PRIMARY KEY,
                listing_id TEXT NOT NULL REFERENCES listings(listing_id),
                observed_at_utc TEXT NOT NULL,
                price_mad_cents INTEGER CHECK(price_mad_cents IS NULL OR (typeof(price_mad_cents) = 'integer' AND price_mad_cents > 0)),
                struck_price_mad_cents INTEGER CHECK(struck_price_mad_cents IS NULL OR (typeof(struck_price_mad_cents) = 'integer' AND struck_price_mad_cents > 0)),
                promotion_flag INTEGER CHECK(promotion_flag IS NULL OR promotion_flag IN (0, 1)),
                availability_status TEXT NOT NULL CHECK(availability_status IN ('available', 'unavailable', 'unknown', 'collection_failed')),
                source_url TEXT NOT NULL,
                raw_path TEXT,
                collected_at_utc TEXT NOT NULL,
                parser_version TEXT NOT NULL,
                UNIQUE(listing_id, observed_at_utc),
                CHECK(availability_status != 'available' OR price_mad_cents IS NOT NULL),
                CHECK(availability_status != 'collection_failed' OR price_mad_cents IS NULL)
            );
            CREATE TABLE IF NOT EXISTS price_labels (
                canonical_product_id TEXT NOT NULL REFERENCES canonical_products(canonical_product_id),
                baseline_date_utc TEXT NOT NULL,
                reference_price_cents INTEGER,
                minimum_future_price_cents INTEGER,
                qualifying_date_utc TEXT,
                coverage_days INTEGER NOT NULL,
                expected_days INTEGER NOT NULL,
                label INTEGER CHECK(label IS NULL OR label IN (0, 1)),
                rule_version TEXT NOT NULL,
                PRIMARY KEY(canonical_product_id, baseline_date_utc)
            );
            CREATE TABLE IF NOT EXISTS model_predictions (
                prediction_id TEXT PRIMARY KEY,
                canonical_product_id TEXT NOT NULL REFERENCES canonical_products(canonical_product_id),
                as_of_utc TEXT NOT NULL,
                drop_probability REAL CHECK(drop_probability IS NULL OR (drop_probability >= 0 AND drop_probability <= 1)),
                prediction_status TEXT NOT NULL CHECK(prediction_status IN ('available', 'unknown')),
                horizon_days INTEGER NOT NULL CHECK(horizon_days = 15),
                model_version TEXT
            );
            CREATE TABLE IF NOT EXISTS collection_runs (
                run_id TEXT PRIMARY KEY,
                retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
                started_at_utc TEXT NOT NULL,
                finished_at_utc TEXT,
                status TEXT NOT NULL,
                report_json TEXT
            );
            CREATE INDEX IF NOT EXISTS listings_canonical_idx ON listings(canonical_product_id);
            CREATE INDEX IF NOT EXISTS observations_listing_date_idx ON price_observations(listing_id, observed_at_utc);
            """
        )
