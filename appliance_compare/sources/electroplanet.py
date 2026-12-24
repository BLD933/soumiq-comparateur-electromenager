"""Electroplanet collection adapter.

Access basis (claimed 2026-12-18): retailer approval reported by the project team.
Category URLs confirmed against live site on 2026-12-21 via browser navigation.

Category structure confirmed:
  gros-electromenager/refrigerateur        -> refrigerators (subcategories: mini-bar, petit-refrigerateur, etc.)
  gros-electromenager/machine-a-laver      -> washing machines
  gros-electromenager/lave-vaisselle       -> dishwashers
  gros-electromenager/encastrable/four-encastrable -> ovens

Retention per user-reported permission granted 2026-12-18; written authorization
not independently reviewed.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport, utc_now

BASE_URL = "https://www.electroplanet.ma/"
HEADERS = {
    "User-Agent": "EHTP-Academic-Collection/1.0 (educational research; contact via repository)",
}
REQUEST_DELAY_S = 3.0  # 20 requests/minute ceiling

# Category URLs confirmed against live site (gros-electromenager major appliances).
# Subcategory pages are followed automatically; product pages are linked from them.
CATEGORY_URLS = {
    "refrigerators": "https://www.electroplanet.ma/gros-electromenager/refrigerateur",
    "washing_machines": "https://www.electroplanet.ma/gros-electromenager/machine-a-laver",
    "dishwashers": "https://www.electroplanet.ma/gros-electromenager/lave-vaisselle",
    "ovens": "https://www.electroplanet.ma/gros-electromenager/encastrable/four-encastrable",
}

PRICE_RE = re.compile(r"([\d\u202f\s]+[,.]\d{2})\s*(DH|MAD)", re.IGNORECASE)
PARSER_VERSION = "electroplanet-v1"


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _save_raw(raw_dir: Path, slug: str, url: str, content: bytes) -> str:
    day_dir = raw_dir / slug / _now_utc()[:10]
    day_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", url)
    raw_path = day_dir / f"{safe[:120]}.html"
    raw_path.write_bytes(content)
    return str(raw_path)


def _parse_price(text: str) -> int | None:
    match = PRICE_RE.search(text or "")
    if not match:
        return None
    cents = int(re.sub(r"[^0-9]", "", match.group(1)))
    return cents if cents > 0 else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from JSON-LD structured data."""
    import json

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict):
            continue
        if data.get("@type") in {"Product", "Offer"} or "offers" in data:
            title = data.get("name") or (soup.title.string if soup.title else None)
            offers = data.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = None
            if isinstance(offers, dict):
                price = _parse_price(str(offers.get("price", ""))) or _parse_price(
                    str(offers.get("priceSpecification", {}).get("price", ""))
                )
            availability = "unknown"
            if isinstance(offers, dict):
                av = offers.get("availability", "")
                availability = "available" if "InStock" in str(av) else "unavailable"
            return {
                "raw_title": title,
                "raw_brand": data.get("brand") if isinstance(data.get("brand"), str) else None,
                "price_mad_cents": price,
                "availability_status": availability,
            }
    return None


def _fetch_product_links(session: requests.Session, category_url: str) -> list[str]:
    """Fetch a category/subcategory page and return individual product page URLs.

    Electroplanet category pages list subcategories; individual products live on
    subcategory pages.  Product URLs match /p<id>-<slug>.html.  Subcategory
    pages (e.g. refrigerateur-avec-congelateur-en-bas) are followed so products
    nested under them are discovered.  Pagination (?p=N) is followed up to 2
    pages per category.
    """
    PRODUCT_RE = re.compile(r"^/p\d+-.*\.html$")

    def _page_links(url: str) -> list[str]:
        try:
            resp = session.get(url, headers=HEADERS, timeout=20)
        except requests.RequestException:
            return []
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        base = BASE_URL.rstrip("/")
        out: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            full = href if href.startswith("http") else base + href
            path = full.replace(base, "").rstrip("/")
            if PRODUCT_RE.match(path):
                out.add(full)
        return sorted(out)

    product_links: set[str] = set()

    # First try the category page directly (some category pages list products).
    product_links.update(_page_links(category_url))

    # If no products, the page lists subcategories — follow each subcategory.
    if not product_links:
        try:
            resp = session.get(category_url, headers=HEADERS, timeout=20)
        except requests.RequestException:
            resp = None
        if resp and resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            base = BASE_URL.rstrip("/")
            cat_path = category_url.replace(base, "").rstrip("/")
            subcat_urls: set[str] = set()
            for anchor in soup.find_all("a", href=True):
                href = anchor["href"]
                full = href if href.startswith("http") else base + href
                path = full.replace(base, "").rstrip("/")
                if path.startswith(cat_path + "/") and path != cat_path:
                    # Subcategory index pages have no product_id in the path
                    subcat_urls.add(full)
            for subcat_url in sorted(subcat_urls):
                # Follow up to 2 paginated pages per subcategory
                for page in (1, 2):
                    url = subcat_url if page == 1 else f"{subcat_url}?p={page}"
                    product_links.update(_page_links(url))

    return sorted(product_links)


def _upsert_listing(db: sqlite3.Connection, retailer_id: str, listing: dict[str, Any]) -> None:
    now = _now_utc()
    db.execute(
        """
        INSERT INTO listings (listing_id, retailer_id, seller_id, source_product_id,
                              product_url, raw_title, raw_brand, raw_category,
                              first_seen_at_utc, last_seen_at_utc)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(listing_id) DO UPDATE SET
            last_seen_at_utc = excluded.last_seen_at_utc,
            raw_title = COALESCE(excluded.raw_title, listings.raw_title),
            raw_brand = COALESCE(excluded.raw_brand, listings.raw_brand)
        """,
        (
            listing["listing_id"],
            retailer_id,
            listing.get("seller_id"),
            listing["source_product_id"],
            listing["product_url"],
            listing.get("raw_title"),
            listing.get("raw_brand"),
            listing.get("raw_category"),
            now,
            now,
        ),
    )


def _upsert_observation(db: sqlite3.Connection, listing_id: str, obs: dict[str, Any]) -> None:
    obs_id = f"{listing_id}:{obs['observed_at_utc']}"
    db.execute(
        """
        INSERT INTO price_observations (observation_id, listing_id, observed_at_utc,
                                        price_mad_cents, struck_price_mad_cents,
                                        promotion_flag, availability_status, source_url,
                                        raw_path, collected_at_utc, parser_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(observation_id) DO NOTHING
        """,
        (
            obs_id,
            listing_id,
            obs["observed_at_utc"],
            obs.get("price_mad_cents"),
            obs.get("struck_price_mad_cents"),
            obs.get("promotion_flag"),
            obs["availability_status"],
            obs["source_url"],
            obs.get("raw_path"),
            obs["collected_at_utc"],
            PARSER_VERSION,
        ),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path) -> CollectionReport:
    """Collect Electroplanet appliance listings and observations."""
    listing_count = 0
    observation_count = 0
    errors: list[str] = []

    with sqlite3.connect(db_path) as db:
        with requests.Session() as session:
            session.headers.update(HEADERS)
            for category, category_url in CATEGORY_URLS.items():
                try:
                    product_urls = _fetch_product_links(session, category_url)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{category}: {exc}")
                    continue
                for product_url in product_urls:
                    try:
                        resp = session.get(product_url, headers=HEADERS, timeout=20)
                    except requests.RequestException as exc:
                        errors.append(f"{product_url}: {exc}")
                        continue
                    if resp.status_code != 200:
                        errors.append(f"{product_url}: HTTP {resp.status_code}")
                        continue
                    raw_path = _save_raw(raw_dir, "electroplanet", product_url, resp.content)
                    soup = BeautifulSoup(resp.text, "html.parser")
                    data = _extract_product_data(soup, product_url) or {}
                    price = data.get("price_mad_cents")
                    availability = data.get("availability_status", "unknown")
                    if availability == "available" and price is None:
                        availability = "unknown"
                    source_product_id = product_url.rstrip("/").split("/")[-1]
                    listing_id = f"electroplanet:{source_product_id}"
                    _upsert_listing(
                        db,
                        "electroplanet",
                        {
                            "listing_id": listing_id,
                            "seller_id": None,
                            "source_product_id": source_product_id,
                            "product_url": product_url,
                            "raw_title": data.get("raw_title"),
                            "raw_brand": data.get("raw_brand"),
                            "raw_category": category,
                        },
                    )
                    listing_count += 1
                    _upsert_observation(
                        db,
                        listing_id,
                        {
                            "observed_at_utc": run_at_utc,
                            "price_mad_cents": price,
                            "availability_status": availability,
                            "source_url": product_url,
                            "raw_path": raw_path,
                            "collected_at_utc": _now_utc(),
                        },
                    )
                    observation_count += 1

    status = "success" if not errors else "failed"
    error = "; ".join(errors) if errors else None
    return CollectionReport(
        retailer_id="electroplanet",
        source_url=BASE_URL,
        run_at_utc=run_at_utc,
        request_status=status,
        availability_status="collection_failed" if errors else "unknown",
        listing_count=listing_count,
        observation_count=observation_count,
        error=error,
    )


__all__ = ["collect"]
