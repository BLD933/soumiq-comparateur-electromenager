"""Export all catalog tables from one read-only SQLite snapshot to UTF-8 CSV."""

import argparse
import csv
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


TABLES = (
    ("retailers", "retailer_id"),
    ("stores", "store_id"),
    ("canonical_products", "canonical_product_id"),
    ("listings", "listing_id"),
    ("price_observations", "observation_id"),
    ("price_labels", "canonical_product_id, baseline_date_utc"),
    ("model_predictions", "prediction_id"),
    ("collection_runs", "run_id"),
)


def _csv_safe(value):
    """Neutralize spreadsheet formula injection in retailer-controlled text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def export_snapshot(db_path: Path, output_dir: Path) -> dict[str, int]:
    """Preserve integer cents and empty nulls; never create a missing database."""
    if not db_path.is_file():
        raise FileNotFoundError(f"snapshot not found: {db_path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as db, \
         TemporaryDirectory(prefix=".csv-export-", dir=output_dir) as temporary:
        db.execute("BEGIN")
        staging = Path(temporary)
        for table, key in TABLES:
            cursor = db.execute(f"SELECT * FROM {table} ORDER BY {key}")
            count = 0
            with (staging / f"{table}.csv").open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow([column[0] for column in cursor.description])
                for row in cursor:
                    writer.writerow([_csv_safe(value) for value in row])
                    count += 1
            counts[table] = count
        # All reads succeed before any previous CSV snapshot is replaced.
        for table, _ in TABLES:
            (staging / f"{table}.csv").replace(output_dir / f"{table}.csv")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog.sqlite"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed"))
    args = parser.parse_args(argv)
    print(json.dumps(export_snapshot(args.db, args.output_dir), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
