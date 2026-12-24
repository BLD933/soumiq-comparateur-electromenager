"""OceanMaroc collection adapter.

Access basis (verified 2026-12-12): oceanmaroc.com robots.txt returns HTTP 200
to an identified bot user-agent with ``Allow: /`` for product/collection pages
(Shopify storefront; disallows are /admin, /cart/, /checkout, /account and
AJAX endpoints). This adapter therefore uses an identified bot UA only and
waits 5s between requests (12 requests/minute ceiling). Retention is
user-reported school permission (see config/sources.toml); written
authorization has not been independently reviewed.

Discovery uses the Shopify collections linked from the homepage nav on
2026-12-12: /refrigeration (also /refrigerateurs), /machines-a-laver and
/lave-vaisselle, following /products/<slug> links (collection-prefixed hrefs
such as /collections/refrigeration/products/<slug> are normalized to the
canonical product URL). OceanMaroc is a refrigeration-led retailer; the
/refrigeration collection holds refrigerators, chest freezers, combined
fridge-freezers, table-top units and mini-bars, all of which are in scope as
``refrigerators`` here. Only accessories/non-target items are rejected by
title. Collection stops the host on HTTP 403/429.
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
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport

BASE_URL = "https://oceanmaroc.com/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling

# Shopify collection URLs, verified from homepage nav 2026-12-12.
# /collections/refrigeration verified HTTP 200 (12 products) on 2026-12-12;
# the others are nav-linked from the verified HTTP 200 homepage.
CATEGORY_URLS: dict[str, list[str]] = {
    "refrigerators": [
        "https://oceanmaroc.com/collections/refrigeration",
        "https://oceanmaroc.com/collections/refrigerateurs",
    ],
    "washing_machines": ["https://oceanmaroc.com/collections/machines-a-laver"],
    "dishwashers": ["https://oceanmaroc.com/collections/lave-vaisselle"],
}

# Accessories only: mini-bars/mini fridges are refrigerators in scope for
# OceanMaroc's refrigeration collection, so they are not rejected here.
TITLE_ACCESSORY_MARKERS = ("base mobile", "brosse", "poele", "etagere", "support anti", "sel regenerant", " sel ", "sac pour", "sac de", "panier de", "robinet", "ampoule", "chapeaux de", "protection de", "lot de", "filtre", "housse", "detergent", "nettoyant", "mini four", "cafetiere", "batteur", "distributeur d'eau", "distributeur d eau", "aimant", "thermometre", "desodorisant", "detartrant", "tuyau")
TITLE_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge", "lave linge", "lavante-sechante", "lavante sechante"),
    "refrigerators": ("refrigerateur", "congelateur", "combine", "table top", "table-top", "mini-bar", "mini bar", "cave a vin", "frigo"),
    "dishwashers": ("lave-vaisselle", "lave vaisselle"),
}
_MODEL_RE = re.compile(r"\b[A-Z]{1,5}[- ]?\d{2,}[A-Z0-9]{2,}(?:[- ][A-Z0-9]{1,3})?\b")
_PRODUCT_HREF_RE = re.compile(r"/products/([^/?#]+)")


def _title_matches(category: str, name: str | None) -> bool:
    """Reject accessory/non-target titles whose name is not the appliance."""
    if not name:
        return False
    text = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    if any(marker in text for marker in TITLE_ACCESSORY_MARKERS):
        return False
    return any(pattern in text for pattern in TITLE_PATTERNS.get(category, ()))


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


def _model_reference(name: str | None) -> str | None:
    if not name:
        return None
    candidates = [m.group(0).strip() for m in _MODEL_RE.finditer(name.upper())]
    candidates = [c for c in candidates if len(c.replace("-", "").replace(" ", "")) >= 5]
    return candidates[0] if candidates else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from JSON-LD (@graph Product or bare Product).

    Price is priceSpecification-aware (electrokoban v2 / electroplace fix):
    ListPrice specs are skipped and only MAD prices are accepted.
    """
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        if isinstance(data, list):
            nodes = data
        elif isinstance(data, dict):
            nodes = data.get("@graph", [data])
        else:
            continue
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict):
                continue
            node_type = node.get("@type")
            if node_type != "Product" and not (isinstance(node_type, list) and "Product" in node_type):
                continue
            offers = node.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            brand = node.get("brand")
            price = None
            availability = None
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
                avail = str(offers.get("availability", ""))
                if "InStock" in avail:
                    availability = "available"
                elif "OutOfStock" in avail:
                    availability = "unavailable"
            name = node.get("name")
            return {
                "name": name,
                "brand": brand.get("name") if isinstance(brand, dict) else brand,
                "model_reference": _model_reference(name) or node.get("sku"),
                "sku": node.get("sku"),
                "price_mad_cents": price,
                "availability_status": availability,
                "source_url": url,
            }
    return None


def _fetch_product_links(session: requests.Session, category_url: str) -> tuple[list[str], str | None]:
    """Fetch a Shopify collection page; return (canonical /products/ links, error)."""
    resp = session.get(category_url, headers=HEADERS, timeout=30)
    time.sleep(REQUEST_DELAY_S)
    if resp.status_code in (403, 429):
        return [], f"{category_url}: HTTP {resp.status_code} - stopping host"
    if resp.status_code != 200:
        return [], f"{category_url}: HTTP {resp.status_code}"
    soup = BeautifulSoup(resp.content, "html.parser")
    links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        m = _PRODUCT_HREF_RE.search(urlsplit(href).path)
        if m and m.group(1):
            links.add(f"https://oceanmaroc.com/products/{m.group(1)}")
    return sorted(links), None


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
        (listing["listing_id"], "oceanmaroc", listing.get("source_product_id") or listing["listing_id"],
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
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "oceanmaroc_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect OceanMaroc listings via Shopify collections."""
    raw_dir, db_path = Path(raw_dir), Path(db_path)
    session = requests.Session()
    listing_count = observation_count = 0
    errors: list[str] = []
    stopped = False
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
                ("oceanmaroc", "OceanMaroc", BASE_URL, "retailer", run_at_utc),
            )
            for category, urls in CATEGORY_URLS.items():
                if stopped:
                    break
                accepted = 0
                seen: set[str] = set()
                for category_url in urls:
                    if stopped or accepted >= max_per_category:
                        break
                    try:
                        links, error = _fetch_product_links(session, category_url)
                    except Exception as exc:
                        errors.append(f"{category_url}: {exc}")
                        continue
                    if error:
                        errors.append(error)
                        if "stopping host" in error:
                            stopped = True
                        continue
                    for product_url in links:
                        if stopped or accepted >= max_per_category:
                            break
                        if product_url in seen:
                            continue
                        seen.add(product_url)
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
                            raw_path = _save_raw(raw_dir, "oceanmaroc", product_url, resp.content)
                            product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                            if product is None:
                                errors.append(f"{product_url}: no structured product data")
                                continue
                            if not _title_matches(category, product.get("name")):
                                continue
                            listing_id = f"oc_{sha256(product_url.encode()).hexdigest()[:12]}"
                            _upsert_listing(db, {
                                "listing_id": listing_id,
                                "source_product_id": product.get("sku") or product.get("model_reference"),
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
                            accepted += 1
                            if obs.get("price_mad_cents") is not None:
                                observation_count += 1
                        except Exception as exc:
                            errors.append(f"{product_url}: {exc}")
                            continue
            db.commit()
    except Exception as exc:
        return CollectionReport("oceanmaroc", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"oceanmaroc: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("oceanmaroc", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]
