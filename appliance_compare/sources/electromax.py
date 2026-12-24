"""Electromax collection adapter.

Access basis (verified 2026-12-12): electromax.ma robots.txt returns HTTP 200
to an identified bot user-agent and disallows only /wp-admin/, cart, checkout,
my-account, filter/order/search query parameters, and sensitive files.
Category and product pages are permitted. This adapter uses an identified bot
UA only, a 5s delay (12 requests/minute ceiling), and stops the host on
HTTP 403/429. Category slugs use the site spelling refrigirateur (not
refrigerateur) and lave-linge (machine-a-laver redirects to the shop hub).
Product data comes from the nested JSON-LD Product node, falling back to
WooCommerce product:* meta tags.
"""

from __future__ import annotations

import unicodedata
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport

BASE_URL = "https://electromax.ma/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling
CATEGORY_URLS = {
    "refrigerators": "https://electromax.ma/product-category/gros-electromenager/refrigirateur/",
    "washing_machines": "https://electromax.ma/product-category/gros-electromenager/lave-linge/",
    "dishwashers": "https://electromax.ma/product-category/gros-electromenager/lave-vaisselle/",
    "ovens": "https://electromax.ma/product-category/gros-electromenager/four/",
}
_PRODUCT_URL_RE = re.compile(r"^https://electromax\.ma/product/[^/]+/$")

TITLE_ACCESSORY_MARKERS = ("base mobile", "brosse", "poele", "etagere", "support anti", "sel regenerant", " sel ", "sac pour", "sac de", "panier de", "robinet", "ampoule", "chapeaux de", "protection de", "lot de", "filtre", "housse", "detergent", "nettoyant", "micro-ondes", "micro ondes", "micro-onde", "micro onde")
TITLE_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge", "lave linge", "lavante", "mal "),
    "refrigerators": ("refrigerateur",),
    "dishwashers": ("lave-vaisselle", "lave vaisselle"),
    "ovens": ("four", "cuisiniere"),
}


def _title_matches(category: str, name: str | None) -> bool:
    """Reject keyword-stuffed accessory titles whose product title is not the appliance."""
    if not name:
        return False
    text = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    if any(marker in text for marker in TITLE_ACCESSORY_MARKERS):
        return False
    return any(pattern in text for pattern in TITLE_PATTERNS.get(category, ()))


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


def _model_reference(name: str | None) -> str | None:
    if not name:
        return None
    candidates = [m.group(0).strip() for m in _MODEL_RE.finditer(name.upper())]
    candidates = [c for c in candidates if len(c.replace("-", "").replace(" ", "")) >= 5]
    return candidates[0] if candidates else None


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def _meta(soup: BeautifulSoup, key: str) -> str | None:
    tag = soup.find("meta", property=key) or soup.find("meta", attrs={"name": key})
    content = tag.get("content") if tag else None
    return content.strip() if content and content.strip() else None


def _find_product_node(node: Any) -> dict[str, Any] | None:
    """First schema.org Product node, searching nested @graph structures."""
    if isinstance(node, dict):
        if node.get("@type") == "Product":
            return node
        for value in node.values():
            found = _find_product_node(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_product_node(value)
            if found is not None:
                return found
    return None


def _offer_price_cents(offers: Any) -> int | None:
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if not isinstance(offers, dict):
        return None
    if offers.get("priceCurrency") not in (None, "MAD"):
        return None
    try:
        return int(round(float(offers["price"]) * 100))
    except (KeyError, TypeError, ValueError):
        specs = offers.get("priceSpecification")
        if isinstance(specs, list) and specs and isinstance(specs[0], dict) and specs[0].get("priceCurrency") in (None, "MAD"):
            try:
                return int(round(float(specs[0]["price"]) * 100))
            except (KeyError, TypeError, ValueError):
                pass
    return None


def _offer_availability(offers: Any) -> str | None:
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if not isinstance(offers, dict):
        return None
    avail = str(offers.get("availability", ""))
    if "InStock" in avail:
        return "available"
    if "OutOfStock" in avail:
        return "unavailable"
    return None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from nested JSON-LD Product, falling back to Woo meta."""
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        node = _find_product_node(data)
        if node is None:
            continue
        brand = node.get("brand")
        name = node.get("name")
        return {
            "name": name,
            "brand": brand.get("name") if isinstance(brand, dict) else brand,
            "model_reference": _model_reference(name),
            "sku": node.get("sku"),
            "price_mad_cents": _offer_price_cents(node.get("offers")),
            "availability_status": _offer_availability(node.get("offers")),
            "source_url": url,
        }
    h1 = soup.find("h1")
    name = (h1.get_text(" ", strip=True) if h1 else None) or _meta(soup, "og:title")
    price = None
    amount = _meta(soup, "product:price:amount")
    if amount and _meta(soup, "product:price:currency") in (None, "MAD"):
        try:
            price = int(round(float(amount) * 100))
        except ValueError:
            price = None
    avail_meta = (_meta(soup, "product:availability") or "").lower()
    availability = "available" if avail_meta == "instock" else "unavailable" if avail_meta == "outofstock" else None
    if not name and price is None:
        return None
    sku_el = soup.select_one(".sku")
    return {
        "name": name,
        "brand": _meta(soup, "product:brand"),
        "model_reference": _model_reference(name),
        "sku": sku_el.get_text(" ", strip=True) if sku_el else None,
        "price_mad_cents": price,
        "availability_status": availability,
        "source_url": url,
    }


def _product_links(soup: BeautifulSoup) -> list[str]:
    """Product URLs in document order, query/fragment stripped."""
    links: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        full = href if href.startswith("http") else BASE_URL.rstrip("/") + "/" + href.lstrip("/")
        if full.startswith("https://www.electromax.ma/"):
            full = "https://electromax.ma/" + full[len("https://www.electromax.ma/"):]
        if _PRODUCT_URL_RE.match(full) and full not in seen:
            seen.add(full)
            links.append(full)
    return links


def _discover(session: requests.Session, max_per_category: int) -> tuple[dict[str, list[str]], list[str]]:
    found: dict[str, list[str]] = {category: [] for category in CATEGORY_URLS}
    errors: list[str] = []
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
            if resp.url.rstrip("/") != category_url.rstrip("/"):
                errors.append(f"{category_url}: redirected to {resp.url} - skipping")
                continue
            soup = BeautifulSoup(resp.content, "html.parser")
        except Exception as exc:
            errors.append(f"{category_url}: {exc}")
            continue
        for url in _product_links(soup):
            if len(found[category]) < max_per_category:
                found[category].append(url)
    return found, errors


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
        (listing["listing_id"], "electromax", listing.get("source_product_id") or listing["listing_id"],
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
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "electromax_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect Electromax major-appliance listings via WooCommerce category pages."""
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
                ("electromax", "Electromax", BASE_URL, "retailer", run_at_utc),
            )
            found, discover_errors = _discover(session, max_per_category)
            errors.extend(discover_errors)
            stopped = any("stopping host" in e for e in errors)
            for category, urls in found.items():
                if stopped:
                    break
                for product_url in urls:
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
                        raw_path = _save_raw(raw_dir, "electromax", product_url, resp.content)
                        product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                        if product is None:
                            errors.append(f"{product_url}: no structured product data")
                            continue
                        if not _title_matches(category, product.get("name")):
                            errors.append(f"{product_url}: title does not match category {category}: {product.get('name')}")
                            continue
                        listing_id = f"emx_{sha256(product_url.encode()).hexdigest()[:12]}"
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
        return CollectionReport("electromax", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"electromax: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("electromax", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]
