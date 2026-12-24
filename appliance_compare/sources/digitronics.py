"""Digitronics collection adapter.

Access basis (verified 2026-12-12): digitronics.ma robots.txt returns
HTTP 200 to an identified bot user-agent and allows / for this bot
(general disallows are /admin/, /api/ and WordPress paths, plus
account/cart/checkout paths); this adapter therefore uses an
identified bot UA only. Category pages live under /fr/categorie/ and
product pages under /fr/produit/
; there is no dedicated fours/cuisinieres category (those slugs 404),
so ovens/cookers are discovered from the parent cuisine category page
and filtered by slug markers plus title validation below.
Retention is user-reported school permission (see config/sources.toml);
written authorization has not been independently reviewed.

Pagination (verified 2026-12-12): category pages carry 24 product
cards and a "Page suivante" link to ?page=N+1 (e.g. /fr/categorie/
machines-a-laver?page=2 -> page=3); page 2 has 24 disjoint cards.
?page= is not disallowed in robots.txt for this bot. Discovery follows
that next-page link up to MAX_PAGES_PER_CATEGORY pages per category,
stopping early once max_per_category links are collected.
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
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport

BASE_URL = "https://digitronics.ma/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling
MAX_PAGES_PER_CATEGORY = 12
CATEGORY_URLS = {
    "washing_machines": "https://digitronics.ma/fr/categorie/machines-a-laver",
    "refrigerators": "https://digitronics.ma/fr/categorie/refrigerateurs",
    "dishwashers": "https://digitronics.ma/fr/categorie/lave-vaisselle",
    "ovens": "https://digitronics.ma/fr/categorie/cuisine",
}
# Cuisine also lists microwaves, hoods and hobs; only oven/cooker slugs
# are queued for category "ovens" (title validation is the final gate).
OVEN_SLUG_MARKERS = ("four-encastrable", "four-a-gaz", "four-electrique", "cuisiniere", "cuisinere")

TITLE_ACCESSORY_MARKERS = ("base mobile", "brosse", "poele", "etagere", "support anti", "sel regenerant", " sel ", "sac pour", "sac de", "panier de", "robinet", "ampoule", "chapeaux de", "protection de", "lot de", "filtre", "housse", "detergent", "nettoyant", "micro-ondes", "hotte", "plaque de cuisson", "mini four")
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
    text = name.lower().replace("‑", "-").replace("‐", "-").replace("–", "-")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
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



def _energy_class(soup: BeautifulSoup) -> str | None:
    text = soup.get_text(" ", strip=True)
    m = re.search(r"Classe\s*[\u00e9e]nerg[\u00e9e]tique\s*:?\s*(A\+{0,3}|[A-G])\b", text, re.I)
    return m.group(1).upper() if m else None

def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from JSON-LD (bare Product, @graph, or list)."""
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except Exception:
            continue
        if isinstance(data, dict):
            nodes = data.get("@graph", [data])
        elif isinstance(data, list):
            nodes = data
        else:
            continue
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
                "energy_class": _energy_class(soup),
                "source_url": url,
            }
    return None


def _product_links(soup: BeautifulSoup, category: str) -> list[str]:
    # Only links inside product cards: the header/nav also carries
    # featured /fr/produit/ links that are not category products.
    cards = soup.select("article.product-card")
    scopes = cards or ([soup.find("main")] if soup.find("main") else [soup])
    links: list[str] = []
    seen: set[str] = set()
    for scope in scopes:
        for a in scope.find_all("a", href=True):
            href = a["href"].split("?")[0].split("#")[0]
            full = href if href.startswith("http") else BASE_URL.rstrip("/") + href
            if not full.startswith("https://digitronics.ma/fr/produit/"):
                continue
            if category == "ovens" and not any(m in urlsplit(full).path for m in OVEN_SLUG_MARKERS):
                continue
            if full not in seen:
                seen.add(full)
                links.append(full)
    return links

def _next_page_url(soup: BeautifulSoup, current_url: str) -> str | None:
    """Return the following ?page=N link for the same category path, if any."""
    current = urlsplit(current_url)
    try:
        current_page = int(parse_qs(current.query).get("page", ["1"])[0])
    except ValueError:
        current_page = 1
    best: tuple[int, str] | None = None
    for a in soup.find_all("a", href=True):
        full = urljoin(BASE_URL, a["href"])
        parts = urlsplit(full)
        if parts.path != current.path:
            continue
        raw_page = parse_qs(parts.query).get("page")
        if not raw_page:
            continue
        try:
            page_no = int(raw_page[0])
        except ValueError:
            continue
        if page_no > current_page and (best is None or page_no < best[0]):
            best = (page_no, full)
    return best[1] if best else None


def _discover(session: requests.Session, max_per_category: int) -> tuple[dict[str, list[str]], list[str]]:
    found: dict[str, list[str]] = {c: [] for c in CATEGORY_URLS}
    errors: list[str] = []
    stopped = False
    for category, category_url in CATEGORY_URLS.items():
        if stopped or len(found[category]) >= max_per_category:
            continue
        seen: set[str] = set()
        visited: set[str] = set()
        page_url: str | None = category_url
        for _page in range(MAX_PAGES_PER_CATEGORY):
            if page_url is None or page_url in visited or len(found[category]) >= max_per_category:
                break
            visited.add(page_url)
            try:
                resp = session.get(page_url, headers=HEADERS, timeout=30)
                time.sleep(REQUEST_DELAY_S)
                if resp.status_code in (403, 429):
                    errors.append(f"{page_url}: HTTP {resp.status_code} - stopping host")
                    stopped = True
                    break
                if resp.status_code != 200:
                    errors.append(f"{page_url}: HTTP {resp.status_code}")
                    break
                soup = BeautifulSoup(resp.content, "html.parser")
            except Exception as exc:
                errors.append(f"{page_url}: {exc}")
                break
            for url in _product_links(soup, category):
                if url not in seen:
                    seen.add(url)
                    if len(found[category]) < max_per_category:
                        found[category].append(url)
            page_url = _next_page_url(soup, page_url)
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
        ) VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)
        ON CONFLICT(listing_id) DO UPDATE SET
            last_seen_at_utc = excluded.last_seen_at_utc,
            raw_title = COALESCE(excluded.raw_title, listings.raw_title),
            raw_brand = COALESCE(excluded.raw_brand, listings.raw_brand),
            raw_model = COALESCE(excluded.raw_model, listings.raw_model),
            raw_energy_class = COALESCE(excluded.raw_energy_class, listings.raw_energy_class)
        """,
        (listing["listing_id"], "digitronics", listing.get("source_product_id") or listing["listing_id"],
         listing["product_url"], listing.get("raw_title"), listing.get("raw_brand"),
         listing.get("raw_model"), listing.get("energy_class"), now, now),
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
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "digitronics_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect Digitronics major-appliance listings via category pages."""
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
                ("digitronics", "Digitronics", BASE_URL, "retailer", run_at_utc),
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
                        raw_path = _save_raw(raw_dir, "digitronics", product_url, resp.content)
                        product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                        if product is None:
                            errors.append(f"{product_url}: no structured product data")
                            continue
                        if not _title_matches(category, product.get("name")):
                            errors.append(f"{product_url}: title does not match category {category}: {product.get('name')}")
                            continue
                        listing_id = f"dg_{sha256(product_url.encode()).hexdigest()[:12]}"
                        _upsert_listing(db, {
                            "listing_id": listing_id,
                            "source_product_id": product.get("sku"),
                            "product_url": product_url,
                            "raw_title": product.get("name"),
                            "raw_brand": product.get("brand"),
                            "raw_model": product.get("model_reference"),
                            "energy_class": product.get("energy_class"),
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
        return CollectionReport("digitronics", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"digitronics: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("digitronics", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]