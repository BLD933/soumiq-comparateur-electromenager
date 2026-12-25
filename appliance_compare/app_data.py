"""Read-only presentation contracts; unreviewed identities never become products."""

from __future__ import annotations
from contextlib import closing
import csv
import os
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import math
import sqlite3
from pathlib import Path
import re
from urllib.parse import urlsplit
import warnings

import joblib
import pandas as pd

from appliance_compare.normalize import normalize_energy_class, normalize_text
from appliance_compare.preparation import is_accessory_title
from scripts.audit_matching import comparison, confirmed_counts, exact_key, load_inputs

CATEGORIES = {"refrigerator", "washing_machine", "dishwasher", "oven", "cooker"}
CATEGORIES_EXPANDED = ("refrigerator", "washing_machine", "dishwasher", "oven", "air_fryer",
                       "coffee_machine", "vacuum_cleaner", "microwave", "blender", "iron",
                       "cooktop", "air_conditioner", "freezer")
CATALOG_SNAPSHOT_ENV = "APPLIANCE_CATALOG_SNAPSHOT"
DEFAULT_CATALOG_SNAPSHOT = "run13"
CATALOG_SNAPSHOTS = {
    "run13": {"catalog_dir": "run13_catalog", "db_filename": "catalog_expanded_run13.sqlite",
              "categories": frozenset(CATEGORIES)},
    "run14": {"catalog_dir": "run14_catalog", "db_filename": "catalog_expanded_run14.sqlite",
              "categories": frozenset(CATEGORIES)},
    "smart16": {"catalog_dir": "smart16_catalog", "db_filename": "catalog_smart16.sqlite",
                "categories": frozenset(CATEGORIES_EXPANDED)},
    "smart17": {"catalog_dir": "smart17_catalog", "db_filename": "catalog_smart17.sqlite",
                "categories": frozenset(CATEGORIES_EXPANDED)},
}
LISTING_PRICE_STATS_NOT_CALCULABLE = "Non calculable : aucun prix valide relevé pour cette fiche."
PROVISIONAL_STATUS = "Provisional — not confirmed"
MATCHING_ARTIFACT_RELATIVE = Path("data/processed/training_rule_based_535_v1/models/matcher_pipeline.joblib")
MATCHING_MANIFEST_RELATIVE = Path("data/processed/training_rule_based_535_v1/models/model_manifest.json")
MATCHING_DATA_VERSIONS = {"audit-gated-confirmed-annotations", "rule_validated_535_v1_automated_not_human_gold"}
MATCHING_ADVISORY_RULE_VERSION = "evaluated_matching_signal_not_confirmation_v1"
PROMOTION_DEPTH_RULE_VERSION = "promotion_depth_now_10pct_vs_struck_v1"
PROMOTION_DEPTH_ABSENT_TEXT = ("Aucun prix barré affiché sur cette fiche — profondeur de remise "
                               "non mesurable (ne signifie pas sans promotion).")
MARKET_POSITION_NOT_CALCULABLE = "Non calculable"


def _positive_cents(value) -> int | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number > 0 and number == int(number) else None


def promotion_depth_display(row: dict) -> dict:
    """Deterministic observed discount vs the retailer-displayed barred price.

    Describes the promotion displayed at observation time only; never a
    future-drop prediction and never an ML probability.
    """
    price = _positive_cents(row.get("price_mad_cents"))
    struck = _positive_cents(row.get("struck_price_mad_cents"))
    if row.get("usable_available_offer") != "1" or price is None or struck is None or not (struck > price):
        return {"present": False, "badge": False, "discount_pct": None,
                "rule_version": PROMOTION_DEPTH_RULE_VERSION, "text": PROMOTION_DEPTH_ABSENT_TEXT}
    discount_pct = 100.0 * (1.0 - price / struck)
    date_text = str(row.get("observed_at_utc") or "")[:10]
    z_text = f"{discount_pct:.1f}".replace(".", ",")
    text = (f"Prix barré affiché par l'enseigne : {struck / 100:.2f} MAD — "
            f"prix actuel : {price / 100:.2f} MAD (−{z_text} % sous le prix barré, "
            f"relevé le {date_text}). Promotion affichée en cours ; "
            "ceci ne prédit pas une baisse future.")
    return {"present": True, "badge": bool(struck * 9 >= price * 10), "discount_pct": discount_pct,
            "rule_version": PROMOTION_DEPTH_RULE_VERSION, "text": text}


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))

def resolve_catalog_snapshot(snapshot: str | None = None) -> str:
    """Resolve the opt-in snapshot name; unset/empty env means run13, never smart.

    ``snapshot=None`` reads ``APPLIANCE_CATALOG_SNAPSHOT``. Unknown names raise
    instead of silently falling back to another snapshot's data.
    """
    raw = os.environ.get(CATALOG_SNAPSHOT_ENV) if snapshot is None else snapshot
    if raw is None:
        return DEFAULT_CATALOG_SNAPSHOT
    if not isinstance(raw, str):
        raise ValueError(f"Unknown catalog snapshot: {raw!r}")
    name = raw.strip().casefold()
    if not name:
        return DEFAULT_CATALOG_SNAPSHOT
    if name not in CATALOG_SNAPSHOTS:
        expected = ", ".join(sorted(CATALOG_SNAPSHOTS))
        raise ValueError(f"Unknown catalog snapshot {raw!r}: expected one of {expected} or unset for {DEFAULT_CATALOG_SNAPSHOT}")
    return name


def catalog_snapshot_paths(root: Path, snapshot: str | None = None) -> dict:
    """Single source for the DB/export pair belonging to one snapshot name."""
    name = resolve_catalog_snapshot(snapshot)
    spec = CATALOG_SNAPSHOTS[name]
    processed = Path(root) / "data/processed"
    catalog_dir = processed / spec["catalog_dir"]
    return {"snapshot": name, "snapshot_label": name, "catalog_dir": catalog_dir,
            "scoped_listings": catalog_dir / "scoped_listings.csv",
            "primary_offer_listings": catalog_dir / "primary_offer_listings.csv",
            "summary": catalog_dir / "summary.json",
            "db": processed / spec["db_filename"], "db_filename": spec["db_filename"],
            "categories": spec["categories"]}


def load_product_images(root: Path, snapshot: str | None = None) -> dict[str, str]:
    """Accepted source-page photo references, keyed by listing; never fetches the web."""
    path = catalog_snapshot_paths(root, snapshot)["catalog_dir"] / "product_images.csv"
    try:
        rows = read_rows(path)
    except (OSError, csv.Error):
        return {}
    images = {}
    for row in rows:
        listing_id, url = row.get("listing_id", ""), row.get("image_url", "")
        try:
            source = urlsplit(url)
        except ValueError:
            continue
        if (listing_id and source.scheme == "https" and source.hostname
                and not source.username and not source.password and len(url) <= 2048):
            images[listing_id] = url
    return images


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_export_summary(paths: dict) -> dict:
    """Refuse a wrong/stale export summary; legacy run13 fixtures may omit it.

    Non-default snapshots must carry the matching ``summary.json`` whose input
    DB basename and hash describe the DB paired by name, so an export from
    another snapshot (or a DB changed after export) is never presented.
    """
    summary_path = paths["summary"]
    if not summary_path.is_file():
        if paths["snapshot"] != DEFAULT_CATALOG_SNAPSHOT:
            raise ValueError(f"Missing export summary for snapshot {paths['snapshot']}: {summary_path}")
        return {}
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Unreadable export summary for snapshot {paths['snapshot']}: {summary_path}") from exc
    if not isinstance(summary, dict):
        raise ValueError(f"Invalid export summary for snapshot {paths['snapshot']}: {summary_path}")
    if Path(str(summary.get("input_db") or "")).name != paths["db_filename"]:
        raise ValueError(f"Export in {paths['catalog_dir'].name} was not produced from {paths['db_filename']}; refusing mismatched snapshot")
    if paths["snapshot"] == DEFAULT_CATALOG_SNAPSHOT:
        return summary
    expected_hash = summary.get("input_db_sha256_after") or summary.get("input_db_sha256_before")
    if not expected_hash:
        raise ValueError(f"Export summary for snapshot {paths['snapshot']} carries no input DB hash")
    if _file_sha256(paths["db"]) != expected_hash:
        raise ValueError(f"Stale export for snapshot {paths['snapshot']}: {paths['db_filename']} changed after export")
    return summary


def load_catalog(root: Path, annotations: Path | None = None, snapshot: str | None = None) -> dict:
    """Validate clean offers against scoped identity and optional human declarations.

    ``snapshot=None`` resolves ``APPLIANCE_CATALOG_SNAPSHOT`` (default run13).
    Non-default snapshots are fail-closed: the DB/export pair matched by name
    and its ``summary.json`` must exist and describe that DB, never run13 data.
    Unconfirmed exact-key matches stay provisional; annotations are validated
    against the matched DB/scoped pair via ``load_inputs`` as before.
    """
    paths = catalog_snapshot_paths(root, snapshot)
    snapshot_name = paths["snapshot"]
    if snapshot_name != DEFAULT_CATALOG_SNAPSHOT and not paths["db"].is_file():
        raise ValueError(f"Missing catalog database for snapshot {snapshot_name}: {paths['db']}")
    summary = _validate_export_summary(paths)
    scoped = read_rows(paths["scoped_listings"])
    eligible = {row["listing_id"]: row for row in scoped
                if row["scope_status"] == "in_scope" and row["source_type"] in {"retailer", "marketplace"}}
    offers = read_rows(paths["primary_offer_listings"])
    if snapshot_name != DEFAULT_CATALOG_SNAPSHOT:
        counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
        if counts.get("accepted") != len(offers) or counts.get("raw") != len(scoped):
            raise ValueError(f"Stale export for snapshot {snapshot_name}: summary counts disagree with {paths['catalog_dir'].name}")
    seen = set()
    for row in offers:
        listing_id = row["listing_id"]
        if listing_id in seen or listing_id not in eligible:
            raise ValueError(f"Duplicate or ineligible clean offer: {listing_id}")
        seen.add(listing_id)
        for field in ("retailer_id", "product_url", "raw_title", "raw_model",
                      "normalized_brand", "prepared_category", "prepared_reference"):
            if row[field] != eligible[listing_id][field]:
                raise ValueError(f"Offer identity disagrees with scope: {listing_id}.{field}")
        if row["primary_offer_status"] != "primary_parser_accepted" or row["prepared_category"] not in paths["categories"]:
            raise ValueError(f"Unaccepted offer in presentation export: {listing_id}")
        if row["availability_status"] not in {"available", "unavailable", "unknown", "collection_failed"}:
            raise ValueError(f"Invalid availability: {listing_id}")
        price = row["price_mad_cents"]
        if price and (not re.fullmatch(r"[0-9]+", price) or int(price) <= 0):
            raise ValueError(f"Invalid positive integer MAD cents: {listing_id}")
        expected = row["availability_status"] == "available" and bool(price)
        if row["usable_available_offer"] != str(int(expected)):
            raise ValueError(f"Contradictory usable-offer flag: {listing_id}")
        if urlsplit(row["product_url"]).scheme != "https":
            raise ValueError(f"Non-HTTPS product source: {listing_id}")
    accepted_count = len(offers)
    excluded_accessory_ids = {row["listing_id"] for row in offers if is_accessory_title(row.get("raw_title"))}
    offers = [row for row in offers if row["listing_id"] not in excluded_accessory_ids]
    eligible = {listing_id: row for listing_id, row in eligible.items() if listing_id not in excluded_accessory_ids}
    confirmed = {}
    if annotations is not None:
        _, checked_eligible, _, _ = load_inputs(paths["db"], paths["scoped_listings"])
        _, audit = confirmed_counts(annotations, checked_eligible)
        confirmed = {listing_id: group["canonical_group_id"]
                     for group in audit["groups"] for listing_id in group["listing_ids"] if listing_id in eligible}
    struck_by_listing = _latest_struck_by_listing(paths["db"])
    for row in offers:
        row.setdefault("struck_price_mad_cents", "")
        if not row["struck_price_mad_cents"]:
            row["struck_price_mad_cents"] = struck_by_listing.get(row["listing_id"], "")
    buckets = {}
    for listing_id, row in eligible.items():
        key = exact_key(row)
        if all(key):
            buckets.setdefault(key, set()).add(row["retailer_id"])
    return {"offers": offers, "eligible": eligible, "confirmed_memberships": confirmed,
            "snapshot": snapshot_name, "snapshot_label": snapshot_name,
            "counts": {"in_scope_listings": len(eligible), "primary_parser_accepted": accepted_count,
                       "excluded_accessories": len(excluded_accessory_ids),
                       "available_priced_offers": sum(row["usable_available_offer"] == "1" for row in offers),
                       "provisional_exact_groups": sum(len(retailers) >= 2 for retailers in buckets.values()),
                       "confirmed_products": len(set(confirmed.values()))}}
def declared_group_coverage(catalog: dict) -> dict:
    """Count declarations only when at least two usable offers from distinct retailers remain."""
    offers = {row["listing_id"]: row for row in catalog.get("offers") or []}
    by_group: dict[str, list[dict]] = {}
    for listing_id, group_id in (catalog.get("confirmed_memberships") or {}).items():
        if listing_id in offers:
            by_group.setdefault(str(group_id), []).append(offers[listing_id])
    usable_sets = set()
    for members in by_group.values():
        usable = [row for row in members if row.get("usable_available_offer") == "1"]
        if len({row["retailer_id"] for row in usable}) >= 2:
            usable_sets.add(frozenset(row["listing_id"] for row in usable))
    count = len(usable_sets)
    return {
        "usable_multi_retailer_sets": count,
        "gap_to_500_multi_usable_products": max(0, 500 - count),
    }


def filter_offers(offers: list[dict], query: str = "", category: str = "", brand: str = "",
                  available_only: bool = True) -> list[dict]:
    terms = (normalize_text(query) or "").split()
    return [row for row in offers
            if (not category or row["prepared_category"] == category)
            and (not brand or row["normalized_brand"] == brand)
            and (not available_only or row["usable_available_offer"] == "1")
            and all(term in (normalize_text(" ".join(row.get(field, "") for field in
                         ("raw_title", "normalized_brand", "prepared_reference"))) or "") for term in terms)]


@lru_cache(maxsize=2)
def load_matching_advisor(root_text: str) -> dict | None:
    """Load the evaluated matcher as a display-only signal, failing closed."""
    root = Path(root_text)
    artifact_path = root / MATCHING_ARTIFACT_RELATIVE
    manifest_path = root / MATCHING_MANIFEST_RELATIVE
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (manifest.get("prediction_status") != "evaluated"
                or manifest.get("data_version") not in MATCHING_DATA_VERSIONS
                or manifest.get("selected_model") not in {"logistic_regression", "hist_gradient_boosting", "tfidf_cosine"}):
            return None
        artifact = joblib.load(artifact_path)
        features = artifact.get("features") if isinstance(artifact, dict) else None
        if features is None or not hasattr(features, "transform"):
            return None
        return {"artifact": artifact, "manifest": manifest,
                "artifact_sha256": _file_sha256(artifact_path),
                "rule_version": MATCHING_ADVISORY_RULE_VERSION}
    except Exception:
        return None


def matching_model_score(advisor: dict | None, left: dict, right: dict) -> dict | None:
    """Return a non-authoritative pair signal for a compatible provisional row."""
    if not advisor or left.get("listing_id") == right.get("listing_id"):
        return None
    listings = {left["listing_id"]: left, right["listing_id"]: right}
    return _matching_signals(advisor, listings, [(left["listing_id"], right["listing_id"])])[0]


def _matching_signals(advisor, listings, ids):
    """Batch the feature transform once when building the preview index."""
    try:
        artifact = advisor["artifact"]
        pairs = [{"listing_id_a": a, "listing_id_b": b} for a, b in ids]
        matrix = artifact["features"].transform(listings, pairs)
        classifier = artifact.get("classifier")
        if classifier is None:
            values, kind = matrix[:, 0], "similarity"
        else:
            positive = list(classifier.classes_).index(1)
            values, kind = classifier.predict_proba(matrix)[:, positive], "probability"
        return [{"value": float(v), "kind": kind, "rule_version": advisor["rule_version"]}
                if math.isfinite(v) and 0 <= v <= 1 else None for v in values]
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, RuntimeError):
        return [None] * len(ids)


def match_order(row):
    return -row.get("matching_advisory", {}).get("value", -1)


def _variant_conflict(flags):
    return any("conflict" in flag or "ambiguous" in flag or flag == "condition_or_bundle_risk" for flag in flags)


def comparable_offers(selected: dict, catalog: dict) -> tuple[list[dict], list[dict]]:
    """Return exact-key candidates separately from explicit contradictory variants."""
    key = exact_key(selected)
    memberships = catalog["confirmed_memberships"]
    group = memberships.get(selected["listing_id"])
    compatible, conflicts = [], []
    for row in catalog["offers"]:
        if row["listing_id"] == selected["listing_id"]:
            compatible.append(dict(row, match_status="Selected listing", match_flags=""))
            continue
        is_confirmed = bool(group and memberships.get(row["listing_id"]) == group)
        if not is_confirmed and (not all(key) or exact_key(row) != key):
            continue
        if row["retailer_id"] == selected["retailer_id"]:
            continue
        _, flags = comparison(selected, row)
        conflict = _variant_conflict(flags)
        status = ("Conflicting variant — do not compare" if conflict else
                  "Human-confirmed declaration" if is_confirmed else PROVISIONAL_STATUS)
        item = dict(row, match_status=status, match_flags="|".join(flags))
        if status == PROVISIONAL_STATUS:
            advisory = matching_model_score(catalog.get("matching_advisor"), selected, row)
            if advisory is not None:
                item["matching_advisory"] = advisory
        (conflicts if conflict else compatible).append(item)
    return compatible, conflicts


def provisional_prices(catalog: dict) -> dict[str, list[dict]]:
    """Index priced leads for display only, never as card members or price minima."""
    buckets = {}
    for row in filter_offers(catalog["offers"]):
        key = exact_key(row)
        if all(key):
            buckets.setdefault(key, []).append(row)

    previews = {}
    for rows in buckets.values():
        if len({r["retailer_id"] for r in rows}) < 2:
            continue
        # Limit candidate scans to the exact key, keeping the detail page's variant checks.
        subset = {"offers": rows, "confirmed_memberships": catalog["confirmed_memberships"]}
        for row in rows:
            matches, _ = comparable_offers(row, subset)
            possible = [r for r in matches if r["match_status"] == PROVISIONAL_STATUS]
            if possible:
                previews[row["listing_id"]] = possible
    advisor = catalog.get("matching_advisor")
    if advisor and previews:
        listings = {r["listing_id"]: r for r in catalog["offers"]}
        leads = [(key, r) for key, group in previews.items() for r in group]
        ids = [(key, r["listing_id"]) for key, r in leads]
        for (_, row), signal in zip(leads, _matching_signals(advisor, listings, ids)):
            if signal is not None:
                row["matching_advisory"] = signal
        for group in previews.values():
            group.sort(key=match_order)
    return previews


def offer_table(rows: list[dict]) -> list[dict]:
    table = []
    for row in rows:
        depth = promotion_depth_display(row)
        table.append({"Retailer": row["retailer_id"], "Title": row["raw_title"],
                      "Reference": row["prepared_reference"] or "Unknown",
                      "Price (MAD)": int(row["price_mad_cents"]) / 100 if row["price_mad_cents"] else None,
                      "Promotion vs prix barré": (f"−{depth['discount_pct']:.1f} %" if depth["present"] else "Non mesurable"),
                      "Availability": row["availability_status"], "Observed (UTC)": row["observed_at_utc"],
                      "Match status": row.get("match_status", "Unreviewed listing"),
                      "Evidence flags": row.get("match_flags", row["review_flags"]), "Source": row["product_url"]})
    return table


def _latest_struck_by_listing(db_path: Path) -> dict[str, str]:
    """Latest barred price per listing from the app snapshot DB; {} if absent."""
    if not db_path.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT listing_id, struck_price_mad_cents FROM price_observations "
                "WHERE struck_price_mad_cents IS NOT NULL "
                "ORDER BY listing_id, observed_at_utc DESC, observation_id DESC"
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    latest: dict[str, str] = {}
    for listing_id, struck in rows:
        latest.setdefault(str(listing_id), str(struck))
    return latest

# ponytail: process-lifetime caches; restart app to pick up a new snapshot or model.
@lru_cache(maxsize=4)
def _next_check_latest(root_text: str, snapshot_name: str) -> dict[str, dict]:
    from scripts.train_next_check import build_dataset

    db = catalog_snapshot_paths(Path(root_text), snapshot_name)["db"]
    if not db.exists():
        return {}
    _, _, dataset = build_dataset(db)
    latest = {}
    for _, row in dataset.sort_values("baseline_date_utc", kind="mergesort").iterrows():
        latest[str(row["listing_id"])] = row.to_dict()
    return latest


def listing_price_stats(root: Path, row: dict, snapshot: str | None = None) -> dict | None:
    """Descriptive stats over the listing's own quarantined daily price history.

    Deterministic contrasts only (current vs recorded minimum, last change):
    no model is trained or loaded — genuine ≥10% drops are too rare in the
    snapshot (1 labelled positive at 2026-12-15) to support an honest
    classifier. Returns None when no valid price was ever recorded.
    """
    try:
        history = listing_history(root, row, snapshot=snapshot)
    except Exception:
        return None
    if not history:
        return None
    dates = [day for day, _ in history]
    prices = [value for _, value in history]
    minimum = min(prices)
    last_change = None
    last_drop = None
    for i in range(1, len(prices)):
        if prices[i] != prices[i - 1]:
            pct = 100 * (prices[i] - prices[i - 1]) / prices[i - 1]
            last_change = (dates[i], pct)
            if prices[i].__lt__(prices[i - 1]):
                last_drop = (dates[i], pct)
    current = prices[-1]
    return {"n_days": len(history), "first_date": dates[0], "last_date": dates[-1],
            "current_cents": current, "min_cents": minimum,
            "min_date": dates[prices.index(minimum)], "max_cents": max(prices),
            "pct_vs_min": 100 * (current - minimum) / minimum if minimum else 0.0,
            "last_change_date": last_change[0] if last_change else None,
            "last_change_pct": last_change[1] if last_change else None,
            "last_drop_date": last_drop[0] if last_drop else None,
            "last_drop_pct": last_drop[1] if last_drop else None}


def listing_price_stats_display(stats: dict | None) -> dict:
    """Display contract: descriptive facts only, never a probability."""
    if not stats:
        return {"available": False, "text": LISTING_PRICE_STATS_NOT_CALCULABLE}
    parts = [f"Prix actuel relevé : {format_price(stats['current_cents'])} (le {stats['last_date']}).",
             f"Minimum relevé : {format_price(stats['min_cents'])} (le {stats['min_date']}).",
             f"Écart actuel au minimum : {stats['pct_vs_min']:+.1f} % sur "
             f"{stats['n_days']} relevé(s) (du {stats['first_date']} au {stats['last_date']})."]
    if stats.get("last_change_date"):
        parts.append(f"Dernier changement le {stats['last_change_date']} ({stats['last_change_pct']:+.1f} %).")
    elif stats["n_days"] > 1:
        parts.append("Aucun changement de prix relevé.")
    parts.append("Constat descriptif — pas une prédiction de baisse.")
    return {"available": True, "text": " ".join(parts)}


def market_position(root: Path, listing_id: str, snapshot: str | None = None) -> dict | None:
    """Descriptive gap vs the cheapest competitor offer at the latest record.

    Deterministic contrast from competitor features already computed for the
    snapshot — no model, no probability. Returns None (caller shows
    "Non calculable") when competitor data is absent. Never raises.
    """
    try:
        row = _next_check_latest(str(root), resolve_catalog_snapshot(snapshot)).get(listing_id)
        if row is None:
            return None
        gap = row.get("price_above_market_pct")
        count = row.get("competitor_count")
        comp_min = row.get("competitor_min_price_cents")
        if (gap is None or count is None or comp_min is None or pd.isna(gap)
                or pd.isna(count) or pd.isna(comp_min) or 1 > float(count)):
            return None
        return {"gap_pct": float(gap), "competitor_count": int(float(count)),
                "baseline_date": str(row["baseline_date_utc"])}
    except Exception:
        return None


def market_position_display(position: dict | None) -> dict:
    """Display contract: descriptive gap only, never a probability."""
    if position is None or position.get("gap_pct") is None:
        return {"available": False, "gap_pct": None, "text": MARKET_POSITION_NOT_CALCULABLE}
    gap = float(position["gap_pct"])
    return {"available": True, "gap_pct": gap,
            "text": (f"{gap:+.1f} % par rapport à l'offre concurrente la moins chère relevée "
                     f"({position.get('competitor_count')} concurrent(s), au {position.get('baseline_date')}) "
                     "— constat au dernier relevé, pas une prédiction.")}


@lru_cache(maxsize=1)
def _external15_v5_bundle(root_text: str):
    try:
        import joblib
        root = Path(root_text)
        model = joblib.load(root / "models/external15_price_drop_v5.joblib")
        manifest = json.loads((root / "models/external15_price_drop_v5_manifest.json").read_text(encoding="utf-8"))
        modes = []
        for key, mode in sorted(manifest.get("precision_modes", {}).items(), key=lambda pair: float(pair[0])):
            calibration = mode.get("calibration", {})
            holdout = mode.get("holdout", {})
            confusion = holdout.get("confusion", {})
            modes.append({
                "precision_target": float(mode.get("precision_target", float(key))),
                "threshold": float(mode.get("threshold", 1.0)),
                "calibration_precision": float(calibration.get("precision", 0.0)),
                "holdout_precision": float(holdout.get("precision", 0.0)),
                "holdout_recall": float(holdout.get("recall", 0.0)),
                "holdout_tp": int(confusion.get("TP", 0)),
                "holdout_alerts": int(confusion.get("TP", 0)) + int(confusion.get("FP", 0)),
            })
        holdout_metrics = manifest.get("holdout_metrics", {})
        balanced = {
            "threshold": float(manifest["threshold"]),
            "precision": float(holdout_metrics.get("precision", 0.0)),
            "recall": float(holdout_metrics.get("recall", 0.0)),
        }
        return model, float(manifest["threshold"]), modes, balanced
    except Exception:
        return None


def score_replay_v5(root, panel, row):
    """Recompute a historical probability from the prefix only, not replay scores or outcomes."""
    from scripts.train_external15 import features_from_daily_series

    bundle = _external15_v5_bundle(str(root))
    if bundle is None:
        raise ValueError("Missing price model")
    model, threshold, _, _ = bundle
    history = panel.loc[(panel.country == row.country) & (panel.product_id == row.product_id)
                        & (panel.currency == row.currency) & (panel.day <= row.day)].sort_values("day")
    if history.empty or history.day.iloc[-1] != row.day or history.price_cents.iloc[-1] != row.price_cents:
        raise ValueError("Missing price baseline")
    features = features_from_daily_series(history.day.tolist(), history.price_cents.to_numpy() / 100,
                                          row.country, str(history.category.iloc[0]))
    if features is None or not set(model.feature_names_in_).issubset(features):
        raise ValueError("Unsupported model inputs")
    frame = pd.DataFrame([features], columns=model.feature_names_in_)
    probability = float(model.predict_proba(frame)[0, list(model.classes_).index(1)])
    if not (0 <= probability <= 1 and 0 <= threshold <= 1):
        raise ValueError("Invalid model output")
    return probability, threshold


def external15_v5_score(root: Path, row: dict, snapshot: str | None = None) -> dict | None:
    """15-day drop model (v5) applied to this listing's history.

    Exploratory and uncalibrated — display must say so.
    Returns None when history is under the trainer minimum or model absent.
    """
    try:
        bundle = _external15_v5_bundle(str(root))
        if bundle is None:
            return None
        model, threshold, modes, balanced = bundle
        from scripts.train_external15 import features_from_daily_series
        history = listing_history(root, row, snapshot=snapshot)
        category = str(row.get("prepared_category") or row.get("raw_category") or "unknown")
        feats = features_from_daily_series([day for day, _ in history],
                                           [cents / 100 for _, cents in history],
                                           "Maroc", category)
        if feats is None:
            return None
        frame = pd.DataFrame([feats], columns=list(model.feature_names_in_))
        probability = float(model.predict_proba(frame)[0, list(model.classes_).index(1)])
        return {"probability": probability, "threshold": threshold,
                "precision_modes": modes, "balanced": balanced,
                "baseline_date": history[-1][0], "n_days": len(history)}
    except Exception:
        return None


def external15_v5_display(score: dict | None) -> dict:
    """Display contract: exploratory score, never a probability claim."""
    if not score:
        return {"available": False, "modes": [], "mode_reached": None, "balanced": None,
                "text": "Non calculable : 4 relevés minimum ou modèle indisponible."}
    probability = float(score["probability"])
    threshold = float(score["threshold"])
    sense = "au-dessus" if probability >= threshold else "en dessous"
    modes = list(score.get("precision_modes") or [])
    mode_reached = next((m for m in sorted(modes, key=lambda mode: mode["threshold"], reverse=True)
                         if probability >= m["threshold"]), None)
    text = (f"Score modèle v5 : {100 * probability:.1f} % "
            f"({sense} du seuil {100 * threshold:.0f} %) — exploratoire.")
    if mode_reached:
        text += (f" Mode haute précision atteint : cible {100 * mode_reached['precision_target']:.0f} %"
                 f" (seuil {100 * mode_reached['threshold']:.1f} %, précision holdout "
                 f"{100 * mode_reached['holdout_precision']:.1f} %, rappel holdout "
                 f"{100 * mode_reached['holdout_recall']:.1f} %).")
    return {"available": True, "modes": modes, "mode_reached": mode_reached,
            "balanced": score.get("balanced"), "probability": probability,
            "threshold": threshold, "text": text}


def load_verified_stores(root: Path) -> list[dict]:
    """Accept retained official branch markers, never map-centre/geocoder guesses."""
    path = root / "data/processed/verified_store_locations.csv"
    if not path.exists():
        return []
    accepted = []
    seen = set()
    frozen_path = root / "data/processed/verified_store_frozen.json"
    frozen = {}
    if frozen_path.is_file():
        try:
            frozen = json.loads(frozen_path.read_text(encoding="utf-8")).get("stores", {})
        except (OSError, ValueError, TypeError):
            frozen = {}
    for row in read_rows(path):
        if row["location_verified"] != "1":
            continue
        if row["store_id"] in seen:
            raise ValueError("Duplicate verified store identity")
        seen.add(row["store_id"])
        lat, lon = float(row["latitude"]), float(row["longitude"])
        marker = re.search(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)", row["source_map_url"])
        source, map_url = urlsplit(row["source_url"]), urlsplit(row["source_map_url"])
        evidence_path = (root / row["evidence_path"]).resolve()
        if not evidence_path.is_relative_to(root.resolve() / "data/raw"):
            raise ValueError("Verified store evidence is missing, changed, or outside raw evidence")
        if evidence_path.is_file():
            if sha256(evidence_path.read_bytes()).hexdigest() != row["evidence_sha256"]:
                raise ValueError("Verified store evidence is missing, changed, or outside raw evidence")
        else:
            entry = frozen.get(row["store_id"]) if isinstance(frozen, dict) else None
            if (not isinstance(entry, dict)
                    or entry.get("evidence_sha256") != row["evidence_sha256"]
                    or entry.get("evidence_path") != row["evidence_path"]
                    or entry.get("source_url") != row["source_url"]):
                raise ValueError("Verified store evidence is missing, changed, or outside raw evidence")
        if (row["verification_basis"] != "official_branch_marker" or source.scheme != "https"
                or source.hostname != row["official_host"] or map_url.scheme != "https"
                or map_url.hostname != "www.google.com" or not marker
                or not all(math.isfinite(x) for x in (lat, lon))
                or not 20 <= lat <= 37 or not -18 <= lon <= 0
                or abs(float(marker[1]) - lat) > 1e-7 or abs(float(marker[2]) - lon) > 1e-7):
            raise ValueError("Invalid official branch-marker verification")
        accepted.append(dict(row, latitude=lat, longitude=lon))
    return accepted


def format_price(cents: int | None, currency: str = "MAD") -> str:
    if type(cents) is not int or cents <= 0:
        return "Prix indisponible"
    whole, fraction = divmod(cents, 100)
    amount = f"{whole:,}".replace(",", " ")
    if fraction:
        amount += f",{fraction:02d}"
    display_currency = "MAD" if currency in ("MAD", "DH") else currency
    return f"{amount} {display_currency}"


def capacity_label(row: dict) -> str:
    amount = row.get("prepared_capacity", "").removesuffix(".0")
    unit = row.get("capacity_unit", "")
    if not amount or not unit:
        return ""
    return amount + " " + ("couverts" if unit == "places" else unit)


def _declared_group(rows, memberships):
    if len({row["retailer_id"] for row in rows}) != len(rows):
        return False
    subset = {"offers": rows, "confirmed_memberships": memberships}
    for row in rows:
        compatible, _ = comparable_offers(row, subset)
        if sum(r["match_status"] == "Human-confirmed declaration" for r in compatible) != len(rows) - 1:
            return False
    return True


def _filtered_offers(offers, filters):
    rows = filter_offers(offers, filters.get("query", ""), filters.get("category", ""),
                         filters.get("brand", ""), filters.get("available_only", True))
    bounds = filters.get("bounds")
    low, high = (None if v is None else round(Decimal(str(v)) * 100) for v in bounds or (None, None))
    for row in rows:
        if filters.get("capacity") and capacity_label(row) != filters["capacity"]:
            continue
        if filters.get("energy") and normalize_energy_class(row.get("raw_energy_class")) != normalize_energy_class(filters["energy"]):
            continue
        if bounds:
            price = _positive_cents(row["price_mad_cents"])
            if price is None or (low is not None and price < low) or (high is not None and price > high):
                continue
        yield row


def _unit_price_cents(row):
    try:
        amount = Decimal(str(row.get("prepared_capacity", "")).strip())
    except (ValueError, ArithmeticError):
        return None
    if amount <= 0 or row.get("capacity_unit") not in {"l", "kg"} or not _positive_cents(row["price_mad_cents"]):
        return None
    return Decimal(_positive_cents(row["price_mad_cents"])) / amount


def catalog_cards(catalog: dict, filters: dict) -> list[dict]:
    """Filter before grouping; declarations never override variant conflicts."""
    memberships = catalog["confirmed_memberships"]
    declared, groups = {}, []
    for row in _filtered_offers(catalog["offers"], filters):
        group = memberships.get(row["listing_id"])
        if group:
            declared.setdefault(group, []).append(row)
        else:
            groups.append([row])
    for members in declared.values():
        if _declared_group(members, memberships):
            groups.append(members)
        else:
            groups.extend([r] for r in members)

    cards = []
    minimum = filters.get("min_retailers", 1)
    for members in groups:
        usable = [r for r in members if r["usable_available_offer"] == "1" and _positive_cents(r["price_mad_cents"])]
        if minimum > 1 and len(usable) < minimum:
            continue
        if usable:
            selected = min(usable, key=lambda r: (int(r["price_mad_cents"]), r["listing_id"]))
        else:
            selected = min(members, key=lambda r: r["listing_id"])
        cards.append(dict(selected=selected, members=members, retailer_count=len(usable)))

    def order(card):
        row = card["selected"]
        value = _positive_cents(row["price_mad_cents"])
        sort = filters.get("sort")
        if sort == "Prix par unité":
            return None, _unit_price_cents(row) is None, _unit_price_cents(row) or 0, row["listing_id"]
        retailers = -card["retailer_count"] if sort == "Plus d’enseignes" else 0
        price = -(value or 0) if sort == "Prix décroissant" else value or 0
        return value is None, retailers, price, row["listing_id"]

    return sorted(cards, key=order)


def search_results(catalog: dict, filters: dict) -> list[dict]:
    """Fold repeated search hits for display, never into confirmed card members."""
    cards = catalog_cards(catalog, filters)
    # Filters apply to every displayed price. A missing attribute must not bridge
    # two conflicting variants, so require all pairs, not just the first match.
    singles = {c["selected"]["listing_id"] for c in cards if len(c["members"]) == 1
               and c["selected"]["listing_id"] not in catalog["confirmed_memberships"]}
    leads = {key: {r["listing_id"]: r for r in rows if r["listing_id"] in singles}
             for key, rows in catalog["provisional_prices"].items() if key in singles}
    displayed = []
    seen = set()
    for card in cards:
        key = card["selected"]["listing_id"]
        if key in seen:
            continue
        possible = []
        for other, row in leads.get(key, {}).items():
            if other not in seen and all(r["listing_id"] in leads.get(other, {}) for r in possible):
                possible.append(row)
                seen.add(other)
        seen.add(key)
        displayed.append(dict(card, possible=possible))
    if filters.get("sort") == "Plusieurs prix d’abord":
        displayed.sort(key=lambda card: (card["retailer_count"] < 2, not card["possible"]))
    return displayed


def shopper_offers(selected: dict, catalog: dict, filters: dict | None = None):
    """Use the same price and variant scope for the detail view and its map."""
    rows, conflicts = comparable_offers(selected, catalog)
    total = len(rows) + len(conflicts)
    if filters:
        # Keep unavailable sources in their disclosure, never as priced offers.
        scope = dict(filters, available_only=False)
        rows = list(_filtered_offers(rows, scope))
        conflicts = list(_filtered_offers(conflicts, scope))
        if filters.get("min_retailers", 1) > 1:
            rows = [r for r in rows if r["match_status"] != PROVISIONAL_STATUS]
    filtered = len(rows) + len(conflicts) < total
    primary = [r for r in rows if r["match_status"] != PROVISIONAL_STATUS]
    if len(primary) > 2 and not _declared_group(primary, catalog["confirmed_memberships"]):
        conflicts.extend(dict(r, match_status="Conflicting variant — do not compare")
                         for r in primary if r["match_status"] != "Selected listing")
        primary = [r for r in primary if r["match_status"] == "Selected listing"]
    # Check priced leads first, in the same order as the card. An unavailable
    # variant must not displace the price that led the shopper here.
    possible = [r for r in rows if r["match_status"] == PROVISIONAL_STATUS]
    possible.sort(key=lambda r: (r["usable_available_offer"] != "1", match_order(r)))
    for row in possible:
        for other in primary:
            if other["match_status"] == "Selected listing":
                continue  # Already checked by comparable_offers.
            _, flags = comparison(row, other)
            if _variant_conflict(flags):
                conflicts.append(dict(row, match_status="Conflicting variant — do not compare",
                                      match_flags="|".join(flags)))
                break
        else:
            primary.append(row)
    return primary, conflicts, filtered


def listing_history(root: Path, selected: dict, snapshot: str | None = None) -> list[tuple[str, int]]:
    from scripts.train_next_check import (
        _daily_records, connect_read_only, load_observations, quarantine_observations,
    )

    try:
        with closing(connect_read_only(catalog_snapshot_paths(root, snapshot)["db"])) as con:
            rows = load_observations(con, listing_id=selected["listing_id"])
        rows["parser_version"] = rows["parser_version"].fillna("").str.strip()
        rows = quarantine_observations(rows.loc[rows.parser_version != ""])
        cutoff = pd.to_datetime(selected["observed_at_utc"], utc=True, format="ISO8601")
        observed = pd.to_datetime(rows.observed_at_utc, utc=True, format="ISO8601")
        daily = _daily_records(rows.loc[observed <= cutoff])
        result = []
        for day, status, value in zip(daily["_day"], daily.availability_status, daily.price_mad_cents):
            if status == "available" and pd.notna(value) and (amount := _positive_cents(value)):
                result.append((day.date().isoformat(), amount))
        return result
    except (OSError, sqlite3.Error, pd.errors.DatabaseError, KeyError, ValueError, TypeError, OverflowError, AttributeError):
        return []


def load_replay(root: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Validate the frozen external demo independently of Moroccan observations."""
    folder = root / "data/processed/external15"
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    cutoff = report["selected_threshold"]
    expected_countries = {"Maroc"}
    expected_currencies = {"MAD"}
    panel_meta = report.get("panel") if isinstance(report.get("panel"), dict) else {}
    labels = report.get("labels") if isinstance(report.get("labels"), dict) else {}
    artifacts = report.get("artifacts") if isinstance(report.get("artifacts"), dict) else {}
    if (report["status"] != "trained"
            or not isinstance(report.get("selected_model"), str)
            or not report["selected_model"]
            or type(cutoff) not in (float, int) or not 0 <= cutoff <= 1
            or report.get("target") != "any_daily_minimum_at_most_90pct_of_baseline_within_15_days"
            or report.get("drop_fraction") != 0.1 or report.get("horizon_days") != 15):
        raise ValueError("Invalid replay target")

    def validated_csv(name, digest, prices):
        raw = (folder / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Invalid hash: {name}")
        frame = pd.read_csv(BytesIO(raw), dtype=str, keep_default_na=False)
        keys = ["country", "product_id", "currency", "day"]
        if (frame.empty
                or any(frame[k].str.strip().eq("").any() for k in keys + ["name"])
                or not frame.day.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}").all()):
            raise ValueError("Invalid daily keys")
        frame["day"] = pd.to_datetime(frame.day, format="%Y-%m-%d")
        for column in prices:
            if not frame[column].str.fullmatch("[0-9]+").all():
                raise ValueError("Expected integer cents")
            frame[column] = frame[column].astype("int64")
            if not frame[column].between(1, 2**63 // 10).all():
                raise ValueError("Invalid price")
        return frame

    cases = validated_csv("replay.csv", artifacts.get("replay_sha256"), ["price_cents", "min_future_cents"])
    panel = validated_csv("panel.csv", panel_meta.get("sha256"), ["price_cents"])
    # The hashed panel precedes the training run's removal of isolated glitches.
    if (len(cases) != report["splits"]["test"]["n"] or len(panel) != panel_meta.get("rows")
            or not len(cases) <= labels["complete_windows"] <= panel_meta["daily_minimum_rows"] <= len(panel)
            or set(panel_meta["countries"]) != expected_countries or set(panel_meta["currencies"]) != expected_currencies
            or any(set(frame.country) != expected_countries or set(frame.currency) != expected_currencies
                   for frame in (cases, panel))):
        raise ValueError("Invalid replay scope")
    cases["probability"] = pd.to_numeric(cases.probability)
    if not cases.probability.between(0, 1).all():
        raise ValueError("Invalid replay score")
    keys = ["country", "product_id", "currency", "day"]
    cases = cases.drop_duplicates(keys, keep="first")
    panel = panel.drop_duplicates(keys, keep="first")
    return cases.sort_values(["country", "name", "product_id", "day"]), panel, report


def replay_window(panel: pd.DataFrame, row: pd.Series) -> pd.Series:
    series = panel.loc[(panel.country == row.country) & (panel.product_id == row.product_id)
                       & (panel.currency == row.currency)].set_index("day").price_cents
    window = series.reindex(pd.date_range(row.day - pd.Timedelta(29, unit="D"), periods=45))
    future = window.iloc[30:]
    if window.iloc[29] != row.price_cents or future.isna().any() or future.min() != row.min_future_cents:
        raise ValueError("Replay and observations disagree")
    return window
