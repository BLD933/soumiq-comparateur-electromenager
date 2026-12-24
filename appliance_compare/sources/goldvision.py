"""Goldvision collection adapter.

Access basis (verified 2026-12-12): goldvision.store robots.txt returns
HTTP 200 to an identified bot user-agent with ``User-agent: *`` and an empty
``Disallow:`` (all paths allowed). The store (YouCan platform) exposes
server-rendered collection pages; this adapter uses the appliance
collections verified live on that date:

- washing machines: /collections/machine-a-laver
- refrigerators:    /collections/refrigerateur
- ovens (cuisson):  /collections/cuisson

There is no lave-vaisselle (dishwasher) collection among the store's
collections, so dishwashers are not collected from this retailer.
Congelateur, chauffe-eau, petit-electro and TV collections are out of
scope for the major-appliance categories and are not fetched.

Product pages carry JSON-LD ``Product`` data: ``name``, ``category`` and
``offers`` with ``price``/``priceCurrency`` (MAD) and ``availability``.
No SKU/MPN or brand field is published; the offer seller ("GoldVision")
is used as the raw brand fallback and the model reference is extracted
from the product name when present (see jumia.py).

Collection stops the host on HTTP 403/429. Delay 5s = 12 requests/minute.
Retention is user-reported school permission (see config/sources.toml);
written authorization has not been independently reviewed.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport

BASE_URL = "https://goldvision.store/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling

# Appliance collection URLs verified live 2026-12-12 (see module docstring).
CATEGORY_URLS = {
    "washing_machines": "https://goldvision.store/collections/machine-a-laver",
    "refrigerators": "https://goldvision.store/collections/refrigerateur",
    "ovens": "https://goldvision.store/collections/cuisson",
}

TITLE_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge", "lave linge"),
    "refrigerators": ("refrigerateur", "mini-bar", "mini bar"),
    "ovens": ("four encastrable", "four a gaz", "four electrique", "cuisiniere"),
}

# Normalised JSON-LD `category` values accepted per project category.
LD_CATEGORY_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge"),
    "refrigerators": ("refrigerateur",),
    "ovens": ("cuisson",),
}

_MODEL_RE = re.compile(r"\b[A-Z]{1,5}[- ]?\d{2,}[A-Z0-9]{2,}(?:[- ][A-Z0-9]{1,3})?\b")


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _save_raw(raw_dir: Path, slug: str, url: str, content: bytes) -> str:
    day_dir = raw_dir / slug / _now_utc()[:10]
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = _now_utc()[11:19].replace(":", "") + f"{int(time.time() * 1000) % 1000:03d}"
    raw_path = day_dir / f"{stamp}.html"
    raw_path.write_bytes(content)
    import json as _json
    from hashlib import sha256 as _sha256
    try:
        raw_path.with_suffix(".json").write_text(_json.dumps({"requested_url": url, "response_url": url, "status_code": 200, "collected_at_utc": _now_utc(), "sha256": _sha256(content).hexdigest()}, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return str(raw_path)


def _normalize(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _title_matches(category: str, name: str | None, ld_category: str | None) -> bool:
    """Accept when the product title, or its JSON-LD category, is the appliance."""
    title = _normalize(name)
    if any(pattern in title for pattern in TITLE_PATTERNS.get(category, ())):
        return True
    category_text = _normalize(ld_category)
    return any(pattern in category_text for pattern in LD_CATEGORY_PATTERNS.get(category, ()))


def _model_reference(name: str | None) -> str | None:
    if not name:
        return None
    candidates = [m.group(0).strip() for m in _MODEL_RE.finditer(name.upper())]
    candidates = [c for c in candidates if len(c.replace("-", "").replace(" ", "")) >= 5]
    return candidates[0] if candidates else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from the JSON-LD Product node."""
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else []
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict) or node.get("@type") != "Product":
                continue
            offers = node.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            brand = node.get("brand")
            brand_name = brand.get("name") if isinstance(brand, dict) else brand
            price = None
            availability = None
            seller_name = None
            if isinstance(offers, dict):
                if offers.get("priceCurrency") in (None, "MAD"):
                    try:
                        price = int(float(offers["price"]) * 100)
                    except (KeyError, TypeError, ValueError):
                        price = None
                avail = str(offers.get("availability", ""))
                if "InStock" in avail:
                    availability = "available"
                elif "OutOfStock" in avail:
                    availability = "unavailable"
                seller = offers.get("seller")
                if isinstance(seller, dict):
                    seller_name = seller.get("name")
            name = node.get("name")
            return {
                "name": name,
                "brand": brand_name or seller_name,
                "model_reference": _model_reference(name),
                "sku": node.get("sku"),
                "category": node.get("category"),
                "price_mad_cents": price,
                "availability_status": availability,
                "source_url": url,
            }
    return None


def _product_links(soup: BeautifulSoup) -> list[str]:
    links = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        full = href if href.startswith("http") else BASE_URL.rstrip("/") + href
        if full.startswith(BASE_URL) and "/products/" in full:
            links.add(full)
    return sorted(links)


def _upsert_listing(db: sqlite3.Connection, listing: dict[str, Any]) -> None:
    now = _now_utc()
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
        (listing["listing_id"], "goldvision", listing.get("source_product_id") or listing["listing_id"],
         listing["product_url"], listing.get("raw_title"), listing.get("raw_brand"),
         listing.get("raw_model"), now, now),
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
        (obs_id, listing_id, obs["observed_at_utc"], obs.get("price_mad_cents"),
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "goldvision_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect Goldvision appliance listings from its collection pages."""
    raw_dir, db_path = Path(raw_dir), Path(db_path)
    session = requests.Session()
    listing_count = observation_count = 0
    errors: list[str] = []
    try:
        with sqlite3.connect(str(db_path)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """
                INSERT INTO retailers (retailer_id, name, source_url, source_type, access_checked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(retailer_id) DO UPDATE SET
                    name = excluded.name, access_checked_at = excluded.access_checked_at
                """,
                ("goldvision", "Goldvision", BASE_URL, "retailer", run_at_utc),
            )
            stopped = False
            for category, category_url in CATEGORY_URLS.items():
                if stopped:
                    break
                try:
                    resp = session.get(category_url, headers=HEADERS, timeout=30)
                    time.sleep(REQUEST_DELAY_S)
                    if resp.status_code in (403, 429):
                        errors.append(f"{category_url}: HTTP {resp.status_code} - stopping host")
                        stopped = True
                        break
                    if resp.status_code != 200:
                        errors.append(f"{category_url}: HTTP {resp.status_code}")
                        continue
                    soup = BeautifulSoup(resp.content, "html.parser")
                except Exception as exc:
                    errors.append(f"{category_url}: {exc}")
                    continue
                for product_url in _product_links(soup)[:max_per_category]:
                    try:
                        resp = session.get(product_url, headers=HEADERS, timeout=30)
                        time.sleep(REQUEST_DELAY_S)
                        if resp.status_code in (403, 429):
                            errors.append(f"{product_url}: HTTP {resp.status_code} - stopping host")
                            stopped = True
                            break
                        if resp.status_code != 200:
                            errors.append(f"{product_url}: HTTP {resp.status_code}")
                            continue
                        raw_path = _save_raw(raw_dir, "goldvision", product_url, resp.content)
                        product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                        if product is None:
                            errors.append(f"{product_url}: no structured product data")
                            continue
                        if not _title_matches(category, product.get("name"), product.get("category")):
                            errors.append(f"{product_url}: title does not match category {category}: {product.get('name')}")
                            continue
                        listing_id = f"gv_{sha256(product_url.encode()).hexdigest()[:12]}"
                        _upsert_listing(db, {
                            "listing_id": listing_id,
                            "source_product_id": product.get("sku"),
                            "product_url": product_url,
                            "raw_title": product.get("name"),
                            "raw_brand": product.get("brand"),
                            "raw_model": product.get("model_reference"),
                        })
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
        return CollectionReport("goldvision", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"goldvision: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("goldvision", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]
