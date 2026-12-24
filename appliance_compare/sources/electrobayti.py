"""Electrobayti collection adapter (seed-onboarding phase 1).

Access basis (verified 2026-12-15): electrobayti.ma robots.txt and homepage
return HTTP 200 for the identified bot user-agent; product paths allowed.
Retention per user-reported permission granted 2026-12-15; written
authorization not independently reviewed.

Phase 1 ingests explicit canonical product seeds through
scripts/collect_seed_urls.py (generic JSON-LD primary parser). A tested
category-panel collect() adapter is pending; collect() below makes no
network request so untested panel collection can never run silently.
"""
from __future__ import annotations

from pathlib import Path

from appliance_compare.collection import CollectionReport

BASE_URL = "https://electrobayti.ma/"

CATEGORY_URLS = {
    "refrigerators": "https://electrobayti.ma/gros-electromenager/refrigerateur",
    "washing_machines": "https://electrobayti.ma/gros-electromenager/lave-linge-auto",
    "dishwashers": "https://electrobayti.ma/gros-electromenager/lave-vaisselle/",
    "ovens": "https://electrobayti.ma/gros-electromenager/four-micro-encastre",
}


def collect(run_at_utc: str, raw_dir: Path, db_path: Path) -> CollectionReport:
    return CollectionReport(
        retailer_id="electrobayti",
        source_url=BASE_URL,
        run_at_utc=run_at_utc,
        request_status="failed",
        availability_status="collection_failed",
        listing_count=0,
        observation_count=0,
        error="electrobayti: seed-only phase 1; category panel adapter pending; no request made",
    )
