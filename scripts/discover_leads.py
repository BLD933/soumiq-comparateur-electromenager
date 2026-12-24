"""Discover explicit offline retailer seeds; never fetch or modify the catalog.

Run from the repository root with .venv/bin/python scripts/discover_leads.py.
Comparator hints are not offers; inspect summary.json for unresolved redirects
and source gates before using an eligible lead in a separate collection step.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.discovery import discover_catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog.sqlite"))
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/discovery"))
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--prepared", type=Path, default=Path("data/processed/matching_review/scoped_listings.csv"))
    args = parser.parse_args(argv)
    summary = discover_catalog(args.db, args.config, args.output_dir,
                               project_root=args.project_root, prepared_path=args.prepared)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
