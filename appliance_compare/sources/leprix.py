"""leprix.ma collection adapter.

Fetches appliance product listings from leprix.ma.
Raw HTML evidence is appended under data/raw/leprix/<YYYY-MM-DD>/.
Listings and observations are upserted into the project SQLite database.

leprix.ma is a Moroccan price comparator with daily price updates and
historical price tracking across 352 major appliances and 3,377 products.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
import json

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport, utc_now

BASE_URL = "https://www.leprix.ma/"
HEADERS = {
    "User-Agent": "EHTP-Academic-Collection/1.0 (educational research; contact via repository)",
}
REQUEST_DELAY_S = 3.0  # 20 requests/minute ceiling

# Category URLs for appliance categories
CATEGORY_URLS = {
    "refrigerators": "https://www.leprix.ma/gros-electromenager/refrigerateurs/",
    "washing_machines": "https://www.leprix.ma/gros-electromenager/machines-a-laver/",
    "dishwashers": "https://www.leprix.ma/gros-electromenager/lave-vaisselle/",
    "ovens": "https://www.leprix.ma/gros-electromenager/fours-encastrables/",
}

PRICE_RE = re.compile(r"([\d\u202f\s]+[,.]\d{2})\s*(DH|MAD)", re.IGNORECASE)


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _save_raw(raw_dir: Path, slug: str, url: str, content: bytes) -> str:
    day_dir = raw_dir / slug / _now_utc()[:10]
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = _now_utc()[11:19].replace(":", "") + f"{int(time.time() * 1000) % 1000:03d}"
    raw_path = day_dir / f"{stamp}.html"
    raw_path.write_bytes(content)
    return str(raw_path)


def _parse_price(text: str) -> int | None:
    match = PRICE_RE.search(text)
    if not match:
        return None
    amount = match.group(1).replace("\u202f", "").replace(" ", "").replace(",", ".")
    try:
        cents = int(float(amount) * 100)
    except ValueError:
        return None
    return cents if cents > 0 else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from leprix.ma product page."""
    # leprix.ma uses JSON-LD or meta tags for structured data
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            offers = data.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            brand = data.get("brand")
            brand_name = brand.get("name") if isinstance(brand, dict) else brand
            price = None
            # leprix uses AggregateOffer with lowPrice/highPrice
            if isinstance(offers, dict):
                price_raw = offers.get("lowPrice") or offers.get("price")
                if price_raw is not None:
                    try:
                        price = int(float(price_raw) * 100)
                    except (TypeError, ValueError):
                        price = None
                availability = None
                avail = offers.get("availability", "")
                if "InStock" in str(avail):
                    availability = "available"
                elif "OutOfStock" in str(avail):
                    availability = "unavailable"
            # Fallback: try .price CSS selector
            if price is None:
                price_els = soup.select('.price')
                for el in price_els[:3]:
                    p = _parse_price(el.get_text(" ", strip=True))
                    if p is not None:
                        price = p
                        break
            return {
                "name": data.get("name"),
                "brand": brand_name,
                "model_reference": data.get("sku"),
                "price_mad_cents": price,
                "availability_status": availability,
                "source_url": url,
            }

    # Fallback: extract from page text patterns
    title_tag = soup.find("h1")
    title = title_tag.get_text(" ", strip=True) if title_tag else None

    text = soup.get_text(" ", strip=True)
    price_cents = _parse_price(text)

    # Try .price CSS selector
    if price_cents is None:
        price_els = soup.select('.price')
        for el in price_els[:3]:
            p = _parse_price(el.get_text(" ", strip=True))
            if p is not None:
                price_cents = p
                break

    # Try to find brand from breadcrumb or heading
    brand = None
    breadcrumb = soup.select(".breadcrumb a, nav ol a, .breadcrumbs a")
    if breadcrumb:
        for crumb in breadcrumb:
            crumb_text = crumb.get_text(" ", strip=True)
            if crumb_text and crumb_text.lower() not in ("accueil", "home", "gros électroménager", "réfrigérateurs", "machines à laver", "lave-vaisselle", "fours encastrables"):
                brand = crumb_text
                break

    if title is None and price_cents is None:
        return None

    return {
        "name": title,
        "brand": brand,
        "model_reference": None,
        "price_mad_cents": price_cents,
        "availability_status": "available" if price_cents is not None else "unknown",
        "source_url": url,
    }


def _fetch_product_links(session: requests.Session, category_url: str) -> list[str]:
    """Fetch a category page and return individual product page URLs."""
    try:
        resp = session.get(category_url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return []
    except Exception:
        return []
    soup = BeautifulSoup(resp.content, "html.parser")
    links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        full = href if href.startswith("http") else BASE_URL.rstrip("/") + href
        # leprix.ma product pages: /gros-electromenager/brand/model.htm
        if "/gros-electromenager/" in full and full.endswith(".htm"):
            links.add(full.split("#")[0])
    return sorted(links)


def _upsert_listing(db: sqlite3.Connection, retailer_id: str, listing: dict[str, Any]) -> None:
    now = _now_utc()
    listing_id = listing["listing_id"]
    db.execute(
        """
        INSERT INTO listings (
            listing_id, retailer_id, seller_id, source_product_id,
            canonical_product_id, product_url, raw_title, raw_brand, raw_model,
            raw_category, raw_capacity, raw_energy_class,
            first_seen_at_utc, last_seen_at_utc
        ) VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?)
        ON CONFLICT(listing_id) DO UPDATE SET
            last_seen_at_utc = excluded.last_seen_at_utc,
            raw_title = COALESCE(excluded.raw_title, listings.raw_title),
            raw_brand = COALESCE(excluded.raw_brand, listings.raw_brand),
            raw_model = COALESCE(excluded.raw_model, listings.raw_model)
        """,
        (
            listing_id,
            retailer_id,
            listing.get("source_product_id") or listing_id,
            listing["product_url"],
            listing.get("raw_title"),
            listing.get("raw_brand"),
            listing.get("raw_model"),
            now,
            now,
        ),
    )


def _upsert_observation(db: sqlite3.Connection, listing_id: str, obs: dict[str, Any]) -> None:
    now = _now_utc()
    obs_id = sha256(f"{listing_id}:{obs['observed_at_utc']}:{obs.get('price_mad_cents')}".encode()).hexdigest()[:24]
    db.execute(
        """
        INSERT INTO price_observations (
            observation_id, listing_id, observed_at_utc, price_mad_cents,
            struck_price_mad_cents, promotion_flag, availability_status,
            source_url, raw_path, collected_at_utc, parser_version
        ) VALUES (?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)
        ON CONFLICT(listing_id, observed_at_utc) DO NOTHING
        """,
        (
            obs_id,
            listing_id,
            obs["observed_at_utc"],
            obs.get("price_mad_cents"),
            obs["availability_status"],
            obs["source_url"],
            obs.get("raw_path"),
            now,
            "leprix_v1",
        ),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 50) -> CollectionReport:
    """Collect leprix.ma appliance listings and observations."""
    raw_dir = Path(raw_dir)
    db_path = Path(db_path)
    session = requests.Session()

    listing_count = 0
    observation_count = 0
    errors: list[str] = []

    try:
        with sqlite3.connect(str(db_path)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """
                INSERT INTO retailers (retailer_id, name, source_url, source_type, access_checked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(retailer_id) DO UPDATE SET
                    name = excluded.name,
                    access_checked_at = excluded.access_checked_at
                """,
                ("leprix", "leprix.ma", BASE_URL, "price_comparator", run_at_utc),
            )
            for category, category_url in CATEGORY_URLS.items():
                try:
                    product_links = _fetch_product_links(session, category_url)
                    time.sleep(REQUEST_DELAY_S)
                except Exception as exc:
                    errors.append(f"{category}: category fetch failed: {exc}")
                    continue

                for product_url in product_links[:max_per_category]:
                    try:
                        resp = session.get(product_url, headers=HEADERS, timeout=30)
                        time.sleep(REQUEST_DELAY_S)
                        if resp.status_code != 200:
                            errors.append(f"{product_url}: HTTP {resp.status_code}")
                            continue

                        raw_path = _save_raw(raw_dir, "leprix", product_url, resp.content)
                        soup = BeautifulSoup(resp.content, "html.parser")
                        product = _extract_product_data(soup, product_url)
                        if product is None:
                            errors.append(f"{product_url}: no product data")
                            continue

                        model_ref = product.get("model_reference")
                        # leprix product pages don't always expose SKU; use URL slug as fallback
                        if not model_ref:
                            model_ref = product_url.rstrip("/").split("/")[-1].replace(".htm", "")

                        listing_id = f"lp_{sha256(product_url.encode()).hexdigest()[:12]}"
                        listing = {
                            "listing_id": listing_id,
                            "source_product_id": model_ref,
                            "product_url": product_url,
                            "raw_title": product.get("name"),
                            "raw_brand": product.get("brand"),
                            "raw_model": model_ref,
                        }
                        _upsert_listing(db, "leprix", listing)

                        obs = {
                            "observed_at_utc": run_at_utc,
                            "price_mad_cents": product.get("price_mad_cents"),
                            "availability_status": product.get("availability_status") or "unknown",
                            "source_url": product_url,
                            "raw_path": raw_path,
                        }
                        _upsert_observation(db, listing_id, obs)

                        listing_count += 1
                        if obs.get("price_mad_cents") is not None:
                            observation_count += 1

                    except Exception as exc:
                        errors.append(f"{product_url}: {exc}")
                        continue

            db.commit()
    except Exception as exc:
        return CollectionReport(
            "leprix", BASE_URL, run_at_utc,
            "failed", "collection_failed", 0, 0,
            f"leprix: database error: {exc}",
        )

    status = "success" if not errors else "partial"
    error_text = "; ".join(errors[:5]) if errors else None
    return CollectionReport(
        "leprix", BASE_URL, run_at_utc,
        status, "available" if listing_count > 0 else "collection_failed",
        listing_count, observation_count, error_text,
    )


__all__ = ["collect"]
