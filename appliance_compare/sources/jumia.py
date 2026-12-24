"""Jumia Maroc collection adapter.

Access basis (verified 2026-12-11): jumia.ma robots.txt returns HTTP 200 to an
identified bot user-agent and permits scraping below 200 requests/minute for
bots that clearly identify themselves with an owner URL. Direct fetch with a
browser-like user-agent is Cloudflare-challenged (403); this adapter therefore
uses an identified bot UA only. robots.txt disallows */catalog/ for all
crawlers, so discovery does NOT use catalog search: product URLs come from
allowed landing pages and the published product sitemaps
(static.jumia.ma/index-sitemap.xml), filtered to major appliances.
Retention is user-reported school permission (see config/sources.toml);
written authorization has not been independently reviewed.

Collection stops the host on HTTP 403/429. Delay 5s = 12 requests/minute.
"""

from __future__ import annotations

import unicodedata
import gzip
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

BASE_URL = "https://www.jumia.ma/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling (robots allows <200)
LANDING_URLS = [
    "https://www.jumia.ma/mlp-electromenager/",
    "https://www.jumia.ma/maison-cuisine-jardin/",
    "https://www.jumia.ma/",
]
SITEMAP_INDEX_URL = "https://static.jumia.ma/index-sitemap.xml"
ACCESSORY_MARKERS = (
    "aimant", "support", "boite-de-rangement", "thermometre", "housse",
    "nettoyant", "tablette", "filtre", "tuyau", "detartrant", "desodorisant",
    "detergent", "mini-four", "grillade", "passe-au-lave", "etagere",
    "micro-ondes", "air-fryer", "airfryer", "friteuse", "mini-machine",
    "machine-a-laver-portable", "mini-frigo", "petit-refrigerateur",
    "outil", "nettoyage", "nettoage", "gants", "passe-au-four", "piece-detachee",
)

TITLE_ACCESSORY_MARKERS = ("base mobile", "brosse", "poele", "etagere", "support anti", "sel regenerant", " sel ", "sac pour", "sac de", "panier de", "robinet", "ampoule", "chapeaux de", "protection de", "lot de", "filtre", "housse", "detergent", "nettoyant")
TITLE_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge", "lave linge"),
    "refrigerators": ("refrigerateur",),
    "dishwashers": ("lave-vaisselle", "lave vaisselle"),
    "ovens": ("four encastrable", "four a gaz", "four electrique", "cuisiniere"),
}


def _title_matches(category: str, name: str | None) -> bool:
    """Reject keyword-stuffed accessory slugs whose product title is not the appliance."""
    if not name:
        return False
    text = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    if any(marker in text for marker in TITLE_ACCESSORY_MARKERS):
        return False
    return any(pattern in text for pattern in TITLE_PATTERNS.get(category, ()))
_MODEL_RE = re.compile(r"\b[A-Z]{1,5}[- ]?\d{2,}[A-Z0-9]{2,}(?:[- ][A-Z0-9]{1,3})?\b")


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _save_raw(raw_dir: Path, slug: str, url: str, content: bytes, observed_at_utc: str | None = None) -> str:
    recorded = observed_at_utc or _now_utc()
    day_dir = raw_dir / slug / recorded[:10]
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = _now_utc()[11:19].replace(":", "") + f"{int(time.time() * 1000) % 1000:03d}"
    raw_path = day_dir / f"{stamp}.html"
    raw_path.write_bytes(content)
    import json as _json
    from hashlib import sha256 as _sha256
    try:
        raw_path.with_suffix(".json").write_text(_json.dumps({"requested_url": url, "response_url": url, "status_code": 200, "collected_at_utc": recorded, "sha256": _sha256(content).hexdigest()}, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return str(raw_path)


def _classify(url: str) -> str | None:
    """Map a jumia.ma product URL slug to a project category, or None."""
    slug = urlsplit(url).path.lower()
    if ".html" not in slug or any(marker in slug for marker in ACCESSORY_MARKERS):
        return None
    if "lave-vaisselle" in slug:
        return "dishwashers"
    if "machine-a-laver" in slug or "lave-linge" in slug:
        return "washing_machines"
    if "refrigerateur" in slug:
        return "refrigerators"
    if "four-encastrable" in slug or "cuisiniere" in slug or "four-a-gaz" in slug or "four-electrique" in slug:
        return "ovens"
    return None


def _model_reference(name: str | None) -> str | None:
    if not name:
        return None
    candidates = [m.group(0).strip() for m in _MODEL_RE.finditer(name.upper())]
    candidates = [c for c in candidates if len(c.replace("-", "").replace(" ", "")) >= 5]
    return candidates[0] if candidates else None


def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from JSON-LD (@graph Product or bare Product)."""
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
            price = None
            availability = None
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
            name = node.get("name")
            return {
                "name": name,
                "brand": brand.get("name") if isinstance(brand, dict) else brand,
                "model_reference": _model_reference(name),
                "sku": node.get("sku"),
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
        if full.startswith("https://www.jumia.ma/") and ".html" in full:
            links.add(full)
    return sorted(links)


def _sitemap_urls(session: requests.Session, max_per_category: int, found: dict[str, list[str]]) -> list[str]:
    """Scan published product sitemaps until every category cap is filled."""
    errors: list[str] = []
    try:
        resp = session.get(SITEMAP_INDEX_URL, headers=HEADERS, timeout=30)
        time.sleep(REQUEST_DELAY_S)
        if resp.status_code != 200:
            return [f"sitemap index HTTP {resp.status_code}"]
        locs = re.findall(r"<loc>([^<]+)</loc>", resp.text)
    except Exception as exc:
        return [f"sitemap index fetch failed: {exc}"]
    product_sitemaps = sorted(loc for loc in locs if "products-sitemap" in loc)
    for sitemap_url in product_sitemaps:
        if all(len(urls) >= max_per_category for urls in found.values()):
            break
        try:
            resp = session.get(sitemap_url, headers=HEADERS, timeout=60)
            time.sleep(REQUEST_DELAY_S)
            if resp.status_code in (403, 429):
                errors.append(f"{sitemap_url}: HTTP {resp.status_code} - stopping host")
                break
            if resp.status_code != 200:
                errors.append(f"{sitemap_url}: HTTP {resp.status_code}")
                continue
            try:
                text = gzip.decompress(resp.content).decode("utf-8", "replace")
            except OSError:
                text = resp.text
        except Exception as exc:
            errors.append(f"{sitemap_url}: {exc}")
            continue
        for url in re.findall(r"<loc>([^<]+)</loc>", text):
            category = _classify(url)
            if category and url not in found[category] and len(found[category]) < max_per_category:
                found[category].append(url)
    return errors


def _discover(session: requests.Session, max_per_category: int) -> tuple[dict[str, list[str]], list[str]]:
    found: dict[str, list[str]] = {"washing_machines": [], "refrigerators": [], "dishwashers": [], "ovens": []}
    errors: list[str] = []
    stopped = False
    for landing in LANDING_URLS:
        if stopped or all(len(urls) >= max_per_category for urls in found.values()):
            break
        try:
            resp = session.get(landing, headers=HEADERS, timeout=30)
            time.sleep(REQUEST_DELAY_S)
            if resp.status_code in (403, 429):
                errors.append(f"{landing}: HTTP {resp.status_code} - stopping host")
                stopped = True
                break
            if resp.status_code != 200:
                errors.append(f"{landing}: HTTP {resp.status_code}")
                continue
            soup = BeautifulSoup(resp.content, "html.parser")
        except Exception as exc:
            errors.append(f"{landing}: {exc}")
            continue
        for url in _product_links(soup):
            category = _classify(url)
            if category and url not in found[category] and len(found[category]) < max_per_category:
                found[category].append(url)
    if not stopped:
        errors.extend(_sitemap_urls(session, max_per_category, found))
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
        (listing["listing_id"], "jumia", listing.get("source_product_id") or listing["listing_id"],
         listing["product_url"], listing.get("raw_title"), listing.get("raw_brand"),
         listing.get("raw_model"), now, now),
    )


def _upsert_observation(db: sqlite3.Connection, listing_id: str, obs: dict[str, Any]) -> None:
    now = obs["observed_at_utc"]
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
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "jumia_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect Jumia major-appliance listings via landing pages + sitemaps."""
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
                ("jumia", "Jumia Maroc", BASE_URL, "marketplace", run_at_utc),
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
                        raw_path = _save_raw(raw_dir, "jumia", product_url, resp.content, run_at_utc)
                        product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                        if product is None:
                            errors.append(f"{product_url}: no structured product data")
                            continue
                        if not _title_matches(category, product.get("name")):
                            errors.append(f"{product_url}: title does not match category {category}: {product.get('name')}")
                            continue
                        listing_id = f"jm_{sha256(product_url.encode()).hexdigest()[:12]}"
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
        return CollectionReport("jumia", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"jumia: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("jumia", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]
