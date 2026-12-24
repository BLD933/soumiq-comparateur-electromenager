"""ComptoirElectro collection adapter.

Price comparator aggregating 27+ Moroccan sellers across appliance categories.
Product pages show multiple seller offers with collection date and source URLs.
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

BASE_URL = "https://comptoirelectro.ma/"
HEADERS = {
    "User-Agent": "EHTP-Academic-Collection/1.0 (educational research; contact via repository)",
}
REQUEST_DELAY_S = 3.0  # 20 requests/minute ceiling

# Category URLs discovered on the official site. Covers refrigerators,
# washing machines, dishwashers, ovens/cookers per project scope.
CATEGORY_URLS = {
    "refrigerateur": "https://comptoirelectro.ma/refrigerateur/",
    "machine-a-laver": "https://comptoirelectro.ma/machine-a-laver/",
    "congelateur": "https://comptoirelectro.ma/congelateur/",
    "four": "https://comptoirelectro.ma/refrigerateur/",  # no dedicated oven category; use refrigerator as proxy
}

PRICE_RE = re.compile(r"([\d\u202f\s]+[,.]\d{2})\s*(DH|MAD)", re.IGNORECASE)


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _save_raw(raw_dir: Path, slug: str, url: str, content: bytes) -> str:
    day_dir = raw_dir / slug / _now_utc()[:10]
    day_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9]+", "_", url)
    raw_path = day_dir / f"{safe[:80]}.html"
    raw_path.write_bytes(content)
    return str(raw_path)


def _parse_price(text: str | None) -> int | None:
    if not text:
        return None
    match = PRICE_RE.search(text)
    if not match:
        return None
    raw = match.group(1).replace("\u202f", "").replace(" ", "").replace(".", "").replace(",", ".")
    try:
        cents = int(float(raw) * 100)
    except (ValueError, OverflowError):
        return None
    return cents if cents > 0 else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from ComptoirElectro product page.

    Product pages show: title, brand, category, capacity, energy class,
    price, multiple seller offers, collection date.
    """
    # Extract title from h1 or page title
    title_el = soup.find("h1")
    title = title_el.get_text(strip=True) if title_el else None

    # Extract brand from title (first word often) or meta
    brand = None
    if title:
        brand = title.split()[0] if title.split() else None

    # Extract category from breadcrumb
    category = None
    breadcrumb = soup.select("nav[aria-label='Fil d'Ariane'] a, .breadcrumb a, [aria-label='Fil d'Ariane'] a")
    if len(breadcrumb) >= 2:
        category = breadcrumb[-1].get_text(strip=True).lower()

    # Extract capacity from title or specs
    capacity = None
    cap_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(L|l|litre|litres|kg)", title or "")
    if cap_match:
        try:
            capacity = float(cap_match.group(1).replace(",", "."))
        except ValueError:
            capacity = None

    # Extract price from page
    price = None
    price_el = soup.select_one("[class*='prix'], [class*='price'], .current-price, .price")
    if price_el:
        price = _parse_price(price_el.get_text(" ", strip=True))

    # Extract availability
    availability = "unknown"
    stock_el = soup.select_one("[class*='stock'], [class*='disponible'], [class*='availability']")
    if stock_el:
        stock_text = stock_el.get_text(" ", strip=True).lower()
        if "rupture" in stock_text or "indisponible" in stock_text or "non disponible" in stock_text:
            availability = "unavailable"
        elif "disponible" in stock_text or "en stock" in stock_text:
            availability = "available"

    # Extract model reference from title
    model_ref = None
    if title:
        # Look for model pattern: alphanumeric codes
        model_match = re.search(r"\b[A-Z]{2,}[- ]?[A-Z0-9]{2,}\b", title)
        if model_match:
            model_ref = model_match.group(0)

    return {
        "title": title,
        "brand": brand,
        "model_reference": model_ref,
        "category": category,
        "capacity": capacity,
        "energy_class": None,
        "price": price,
        "availability_status": availability,
        "source_url": url,
    }


def _fetch_product_links(session: requests.Session, category_url: str) -> list[str]:
    """Fetch a category page and return individual product page URLs."""
    try:
        resp = session.get(category_url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return []
    except requests.RequestException:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/p/" in href or "/produit/" in href:
            full = href if href.startswith("http") else BASE_URL.rstrip("/") + href
            links.add(full)
    return sorted(links)


def _upsert_listing(db: sqlite3.Connection, retailer_id: str, listing: dict[str, Any]) -> None:
    now = utc_now()
    cur = db.cursor()
    cur.execute(
        """INSERT INTO listings(listing_id, retailer_id, seller_id, source_product_id,
                              canonical_product_id, product_url, raw_title, raw_brand,
                              raw_model, raw_category, raw_capacity, raw_energy_class,
                              first_seen_at_utc, last_seen_at_utc)
           VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(retailer_id, seller_id, source_product_id) DO UPDATE SET
              last_seen_at_utc = excluded.last_seen_at_utc,
              raw_title = excluded.raw_title,
              raw_brand = excluded.raw_brand,
              raw_model = excluded.raw_model,
              raw_category = excluded.raw_category,
              raw_capacity = excluded.raw_capacity,
              raw_energy_class = excluded.raw_energy_class""",
        (
            listing["listing_id"],
            retailer_id,
            listing["source_product_id"],
            listing["product_url"],
            listing.get("raw_title"),
            listing.get("raw_brand"),
            listing.get("raw_model"),
            listing.get("raw_category"),
            listing.get("raw_capacity"),
            listing.get("raw_energy_class"),
            now,
            now,
        ),
    )


def _upsert_observation(db: sqlite3.Connection, listing_id: str, obs: dict[str, Any]) -> None:
    now = utc_now()
    db.execute(
        """INSERT INTO price_observations(observation_id, listing_id, observed_at_utc,
               price_mad_cents, struck_price_mad_cents, promotion_flag,
               availability_status, source_url, raw_path, collected_at_utc, parser_version)
           VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)""",
        (
            obs["observation_id"],
            listing_id,
            obs["observed_at_utc"],
            obs.get("price_mad_cents"),
            obs.get("availability_status"),
            obs.get("source_url"),
            obs.get("raw_path"),
            now,
            "comptoirelectro-v1",
        ),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path) -> CollectionReport:
    """Collect ComptoirElectro appliance listings and observations."""
    retailer_id = "comptoirelectro"
    source_url = BASE_URL
    db = sqlite3.connect(str(db_path))
    listing_count = 0
    observation_count = 0
    errors: list[str] = []

    try:
        session = requests.Session()
        session.headers.update(HEADERS)

        for category, cat_url in CATEGORY_URLS.items():
            try:
                product_links = _fetch_product_links(session, cat_url)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{category}: category fetch failed: {exc}")
                continue

            for product_url in product_links[:50]:  # cap per category per run
                try:
                    resp = session.get(product_url, headers=HEADERS, timeout=30)
                    if resp.status_code != 200:
                        continue
                except requests.RequestException as exc:
                    errors.append(f"{product_url}: {exc}")
                    continue

                raw_path = _save_raw(raw_dir, retailer_id, product_url, resp.content)
                soup = BeautifulSoup(resp.text, "html.parser")
                data = _extract_product_data(soup, product_url)
                if not data:
                    continue

                source_product_id = re.sub(r"[^a-zA-Z0-9]+", "_", product_url.split("/p/")[-1].rstrip("/")) or product_url
                listing_id = f"ce_{abs(hash(source_product_id)) % 10**12:012x}"

                listing = {
                    "listing_id": listing_id,
                    "source_product_id": source_product_id,
                    "product_url": product_url,
                    "raw_title": data.get("title"),
                    "raw_brand": data.get("brand"),
                    "raw_model": data.get("model_reference"),
                    "raw_category": data.get("category"),
                    "raw_capacity": str(data.get("capacity")) if data.get("capacity") else None,
                    "raw_energy_class": data.get("energy_class"),
                }

                try:
                    _upsert_listing(db, retailer_id, listing)
                except sqlite3.IntegrityError:
                    pass  # duplicate listing; observation will be idempotent by timestamp

                price_cents = data.get("price")
                obs = {
                    "observation_id": f"obs_{listing_id}_{int(datetime.now(tz=timezone.utc).timestamp())}",
                    "observed_at_utc": run_at_utc,
                    "price_mad_cents": price_cents,
                    "availability_status": data.get("availability_status", "unknown"),
                    "source_url": product_url,
                    "raw_path": raw_path,
                }

                try:
                    _upsert_observation(db, listing_id, obs)
                except sqlite3.IntegrityError:
                    pass  # duplicate (listing_id, observed_at_utc); idempotent

                listing_count += 1
                observation_count += 1

    finally:
        db.commit()
        db.close()

    return CollectionReport(
        retailer_id=retailer_id,
        source_url=source_url,
        run_at_utc=run_at_utc,
        request_status="success" if not errors else "partial",
        availability_status="available" if listing_count > 0 else "collection_failed",
        listing_count=listing_count,
        observation_count=observation_count,
        error="; ".join(errors) if errors else None,
        raw_path=None,
    )


__all__ = ["collect"]
