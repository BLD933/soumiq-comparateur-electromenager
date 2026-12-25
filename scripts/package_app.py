"""Stage the read-only Streamlit runtime in a new directory, without raw captures."""

import argparse
import os
from pathlib import Path
from shutil import copyfile


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = {
    'run13': ('catalog_expanded_run13.sqlite', 'run13_catalog'),
    'run14': ('catalog_expanded_run14.sqlite', 'run14_catalog'),
    'smart16': ('catalog_smart16.sqlite', 'smart16_catalog'),
    'smart17': ('catalog_smart17.sqlite', 'smart17_catalog'),
}
DEFAULT_SNAPSHOT = 'run14'
BASE_FILES = (
    'app.py', 'app.css', '.streamlit/config.toml', 'requirements.txt',
    'appliance_compare/__init__.py', 'appliance_compare/app_data.py',
    'appliance_compare/matching_evaluation.py', 'appliance_compare/branches.py',
    'appliance_compare/locator.html',
    'appliance_compare/laboratory.py', 'appliance_compare/next_check.py',
    'appliance_compare/normalize.py', 'appliance_compare/presentation.py',
    'appliance_compare/review_audit.py', 'appliance_compare/shopping_search.py',
    'appliance_compare/shortlist.py', 'appliance_compare/showrooms.py',
    'appliance_compare/storefront.py', 'appliance_compare/thresholds.py',
    'scripts/audit_matching.py', 'scripts/train_next_check.py',
    'scripts/competitor_features.py', 'scripts/train_external15.py',
    'models/external15_price_drop_v5.joblib', 'models/external15_price_drop_v5_manifest.json',
    'paires_confirmees.csv',
    'data/processed/morocco_store_candidates.csv',
    'data/processed/store_coordinates_resolved.json',
    'data/processed/verified_store_locations.csv',
    'data/processed/verified_store_frozen.json',
    'data/processed/matching_review_run11/scoped_listings.csv',
    'data/processed/matching_review_needed_20261211/confirmed_annotations_merged.csv',
    'data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11.csv',
    'data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv',
    'data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run14_v2.csv',
    'data/processed/matching_evaluation_overlap/report.json',
    'data/processed/exact_key_audit_overlap/priced_evidence_review/human_review.csv',
    'data/processed/training_rule_based_535_v1/models/matcher_pipeline.joblib',
    'data/processed/training_rule_based_535_v1/models/model_manifest.json',
    'data/processed/training_rule_based_535_v1/report.json',
    'data/processed/external15/panel.csv', 'data/processed/external15/replay.csv',
    'data/processed/external15/report.json', 'data/processed/external15/policy_backtest.json',
)


def snapshot_files(snapshot):
    db_filename, catalog_dir = SNAPSHOTS[snapshot]
    files = (f'data/processed/{db_filename}',
             f'data/processed/{catalog_dir}/primary_offer_listings.csv',
             f'data/processed/{catalog_dir}/scoped_listings.csv')
    # Only the legacy run13 export may omit its summary.
    return files + ((f'data/processed/{catalog_dir}/summary.json',) if snapshot != 'run13' else ())


FILES = BASE_FILES + snapshot_files(DEFAULT_SNAPSHOT)


def resolve_snapshot(value=None):
    raw = os.environ.get('APPLIANCE_CATALOG_SNAPSHOT') if value is None else value
    name = (raw or '').strip().casefold() or DEFAULT_SNAPSHOT
    if name not in SNAPSHOTS:
        raise ValueError(f"Unknown catalog snapshot {raw!r}: expected one of {', '.join(sorted(SNAPSHOTS))}")
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='New local directory; nothing is published')
    parser.add_argument('--snapshot', choices=sorted(SNAPSHOTS), default=None,
                        help='Catalog snapshot to stage (default: APPLIANCE_CATALOG_SNAPSHOT or run14)')
    args = parser.parse_args()
    try:
        snapshot = resolve_snapshot(args.snapshot)
    except ValueError as exc:
        parser.error(str(exc))
    files = BASE_FILES + snapshot_files(snapshot)
    optional_images = f'data/processed/{SNAPSHOTS[snapshot][1]}/product_images.csv'
    if (ROOT / optional_images).is_file() and optional_images not in files:
        files += (optional_images,)
    missing = [name for name in files if not (ROOT / name).is_file()]
    if missing:
        parser.error('Missing runtime files: ' + ', '.join(missing))
    destination = args.destination
    destination.mkdir(parents=True, exist_ok=False)
    for name in files:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / name, target)
    print(f'{len(files)} files staged at {destination} (snapshot {snapshot}). Check redistribution rights before publication.')


if __name__ == '__main__':
    main()
