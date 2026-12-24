"""ElectroKoban collection adapter.

Fetches appliance product listings from electrokoban.ma.
Raw HTML evidence is appended under data/raw/electrokoban/<YYYY-MM-DD>/.
Listings and observations are upserted into the project SQLite database.

Permissions: user reports school-granted collection permission. CGU restricts
reproduction without prior authorization — written documentation recommended
before repository publication.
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

BASE_URL = "https://electrokoban.ma/"
HEADERS = {
    "User-Agent": "EHTP-Academic-Collection/1.0 (educational research; contact via repository)",
}
REQUEST_DELAY_S = 3.0  # 20 requests/minute ceiling

# WooCommerce category URLs for appliance categories
CATEGORY_URLS = {
    "refrigerators": "https://electrokoban.ma/product-category/gros-electromenager/froid/refrigerateurs-et-congelateurs/",
    "washing_machines": "https://electrokoban.ma/product-category/gros-electromenager/lavage/",
    "dishwashers": "https://electrokoban.ma/product-category/gros-electromenager/lave-vaisselle/",
    "ovens": "https://electrokoban.ma/product-category/gros-electromenager/cuisson/",
}

PRICE_RE = re.compile(r'[\d\u202f\s][\d\u202f\s.,]*[\d\u202f\s]')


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
    """Parse price in European formats:
    - '1.200,00 DH' → 120000 (dot thousands, comma decimal)
    - '3,099 MAD' → 309900 (comma thousands, no decimal)
    - '850,00 DH' → 85000 (comma decimal)
    - '990 MAD' → 99000 (no separator)
    Returns the median of all prices found in text.
    """
    matches = PRICE_RE.findall(text)
    if not matches:
        return None
    amounts = []
    for m in matches:
        raw = m.strip().replace("\u202f", "").replace(" ", "")
        if not raw or not re.search(r'\d', raw):
            continue
        # Detect decimal separator: last comma or dot followed by exactly 2 digits
        dec = re.search(r'[.,]\d{2}$', raw)
        if dec:
            normalized = raw.replace(".", "").replace(",", ".")
            try:
                value = float(normalized)
                cents = int(round(value * 100))
                if cents > 0:
                    amounts.append(cents)
                continue
            except ValueError:
                pass
        # No decimal part: treat as whole number, remove all separators
        int_part = raw.replace(".", "").replace(",", "").replace(" ", "")
        if int_part:
            try:
                cents = int(int_part) * 100
                if cents > 0:
                    amounts.append(cents)
            except ValueError:
                pass
    if not amounts:
        return None
    amounts.sort()
    n = len(amounts)
    return amounts[n // 2] if n % 2 == 1 else amounts[n // 2 - 1]


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from WooCommerce product page (v2).

    v2 fix (2026-12-12): JSON-LD Product offers first, then main-product
    summary price only. v1 took lower-median over ALL price elements on the
    page (incl. related products) with broken comma-decimal parsing, which
    fabricated observations quarantined after raw-HTML verification.
    """
    name = None
    brand = None
    model_ref = None
    price = None
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else []
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict) or node.get("@type") != "Product":
                continue
            name = node.get("name")
            b = node.get("brand")
            brand = b.get("name") if isinstance(b, dict) else b
            model_ref = node.get("sku")
            offers = node.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if isinstance(offers, dict):
                specs = offers.get("priceSpecification") or [offers]
                for spec in specs if isinstance(specs, list) else []:
                    if not isinstance(spec, dict) or spec.get("priceCurrency") not in (None, "MAD"):
                        continue
                    if "ListPrice" in str(spec.get("priceType", "")):
                        continue
                    try:
                        price = int(round(float(spec["price"]) * 100))
                        break
                    except (KeyError, TypeError, ValueError):
                        continue
            break
        if name is not None:
            break
    if price is None:
        summary = soup.select_one(".summary .woocommerce-Price-amount, .product-info .woocommerce-Price-amount")
        if summary is not None:
            price = _parse_price(summary.get_text(" ", strip=True))
    if price is None:
        price_els = soup.select(".price .woocommerce-Price-amount")
        if price_els:
            price = _parse_price(price_els[0].get_text(" ", strip=True))


    # Fallback: extract from H1
    if name is None:
        title_tag = soup.find("h1")
        name = title_tag.get_text(" ", strip=True) if title_tag else None

    # Fallback: extract brand from breadcrumb
    if brand is None:
        breadcrumb = soup.select(".breadcrumb a, .woocommerce-breadcrumb a")
        if breadcrumb:
            for crumb in breadcrumb:
                crumb_text = crumb.get_text(" ", strip=True)
                if crumb_text and crumb_text.lower() not in (
                    "accueil", "home", "boutique", "shop", "produits", "products",
                    "gros électroménager", "froid", "lavage", "cuisson",
                    "petit électroménager",
                ):
                    brand = crumb_text
                    break

    if name is None and price is None:
        return None

    return {
        "name": name,
        "brand": brand,
        "model_reference": model_ref,
        "price_mad_cents": price,
        "availability_status": "available" if price is not None else "unknown",
        "source_url": url,
    }


def _fetch_product_links(session: requests.Session, category_url: str) -> list[str]:
    """Fetch a WooCommerce category page and return individual product page URLs."""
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
        if "/product/" in full:
            links.add(full.rstrip("/").split("#")[0] + "/")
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
            "electrokoban_v2",
        ),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 30) -> CollectionReport:
    """Collect ElectroKoban appliance listings and observations."""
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
                ("electrokoban", "ElectroKoban", BASE_URL, "retailer", run_at_utc),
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

                        raw_path = _save_raw(raw_dir, "electrokoban", product_url, resp.content)
                        soup = BeautifulSoup(resp.content, "html.parser")
                        product = _extract_product_data(soup, product_url)
                        if product is None:
                            errors.append(f"{product_url}: no product data")
                            continue

                        model_ref = product.get("model_reference")
                        if not model_ref:
                            model_ref = product_url.rstrip("/").split("/")[-1]

                        listing_id = f"ek_{sha256(product_url.encode()).hexdigest()[:12]}"
                        listing = {
                            "listing_id": listing_id,
                            "source_product_id": model_ref,
                            "product_url": product_url,
                            "raw_title": product.get("name"),
                            "raw_brand": product.get("brand"),
                            "raw_model": model_ref,
                        }
                        _upsert_listing(db, "electrokoban", listing)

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
            "electrokoban", BASE_URL, run_at_utc,
            "failed", "collection_failed", 0, 0,
            f"electrokoban: database error: {exc}",
        )

    status = "success" if not errors else "partial"
    error_text = "; ".join(errors[:5]) if errors else None
    return CollectionReport(
        "electrokoban", BASE_URL, run_at_utc,
        status, "available" if listing_count > 0 else "collection_failed",
        listing_count, observation_count, error_text,
    )


__all__ = ["collect"]
