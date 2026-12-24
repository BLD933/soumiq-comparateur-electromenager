"""Read-only diagnostic: align declared annotations with the selected catalog.

Does not enable annotations, does not promote labels, and does not modify any
snapshot or evidence file. Writes a new directory containing ``summary.json``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from appliance_compare.app_data import (  # noqa: E402
    catalog_snapshot_paths, declared_group_coverage, load_catalog, resolve_catalog_snapshot,
)
from scripts.audit_matching import confirmed_counts, load_inputs  # noqa: E402

ANNOTATIONS = (
    "paires_confirmees.csv",
    "data/processed/matching_review_needed_20261211/confirmed_annotations_merged.csv",
    "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11.csv",
    "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv",
    "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run14_v2.csv",
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--snapshot", default=None, help="snapshot name (default run13 unless env set)")
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        parser.error(f"refusing to overwrite existing output directory: {args.output_dir}")
    root = ROOT
    snapshot = resolve_catalog_snapshot(args.snapshot)
    paths = catalog_snapshot_paths(root, snapshot)
    catalog = load_catalog(root, annotations=None, snapshot=snapshot)
    _, eligible, _, _ = load_inputs(paths["db"], paths["scoped_listings"])
    results = {}
    for relative in ANNOTATIONS:
        path = root / relative
        if not path.is_file():
            results[relative] = {"present": False}
            continue
        try:
            groups_count, audit = confirmed_counts(path, eligible)
            results[relative] = {
                "present": True,
                "accepted": True,
                "groups_count": groups_count,
                "positive_pairs": audit.get("positive_pairs"),
                "negative_pairs": audit.get("negative_pairs"),
                "reviewers": audit.get("reviewers", []),
            }
        except (ValueError, KeyError, TypeError) as error:
            results[relative] = {"present": True, "accepted": False, "error": str(error)}
    summary = {
        "audit_version": "review_alignment_v1",
        "snapshot": snapshot,
        "counts": catalog.get("counts"),
        "declared_group_coverage": declared_group_coverage(catalog),
        "annotations": results,
        "annotations_enabled": False,
        "15_day_labels_supported": False,
        "notes": [
            "Confirmation gates validate declarations, not reviewer identity.",
            "No annotation file, snapshot, or raw evidence is modified; no label is promoted.",
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=False)
    (args.output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["annotations"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
