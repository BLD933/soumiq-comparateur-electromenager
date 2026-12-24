"""ElectroClub collection adapter.

Access basis (verified 2026-12-12): electroclub.ma robots.txt returns HTTP 200
to an identified bot user-agent. It disallows sorting/search URLs
(/*?order=, /*?tag=, /*?search_query=, /*&order=, ...), so discovery uses
only clean PrestaShop category URLs and product URLs, never ?order=/?tag=
links. Category pages carry no usable pagination links and ?p=2 returns the
same listing set as page 1 (verified 2026-12-12), so each category is read
once from its first page. The broader /47-froid category (verified HTTP 200)
is not used: it duplicates /48-refrigerateur and adds separate freezers,
outside the refrigerator category. Retention is user-reported school
permission; written authorization has not been independently reviewed.

Product pages carry no JSON-LD. Fields come from Open Graph/product meta
(og:title, product:price:amount/currency=MAD), the #product-availability
stock span, and the #product-details block (Marque brand, data-product
reference). Collection stops the host on HTTP 403/429. Delay 5s = 12
requests/minute.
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

BASE_URL = "https://electroclub.ma/"
HEADERS = {
    "User-Agent": "ApplianceCompareBot/1.0 (+https://www.ehtp.ac.ma/)",
    "Accept": "text/html,application/xhtml+xml",
}
REQUEST_DELAY_S = 5.0  # 12 requests/minute ceiling
CATEGORY_URLS = {
    "refrigerators": "https://electroclub.ma/48-refrigerateur",
    "washing_machines": "https://electroclub.ma/74-machine-alaver",
    "dishwashers": "https://electroclub.ma/73-lave-vaisselle",
    "ovens": "https://electroclub.ma/82-four",
}
_PRODUCT_URL_RE = re.compile(r"^https://electroclub\.ma/[^/]+/\d+-[^/]+\.html$")
_PRODUCT_ID_RE = re.compile(r"/(\d+)-[^/]+\.html$")

TITLE_ACCESSORY_MARKERS = ("base mobile", "brosse", "poele", "etagere", "support anti", "sel regenerant", " sel ", "sac pour", "sac de", "panier de", "robinet", "ampoule", "chapeaux de", "protection de", "lot de", "filtre", "housse", "detergent", "nettoyant", "micro-ondes", "micro ondes")
TITLE_PATTERNS = {
    "washing_machines": ("machine a laver", "lave-linge", "lave linge", "lavante"),
    "refrigerators": ("refrigerateur",),
    "dishwashers": ("lave-vaisselle", "lave vaisselle"),
    "ovens": ("four", "cuisiniere"),
}


def _title_matches(category: str, name: str | None) -> bool:
    """Reject keyword-stuffed accessory titles whose product title is not the appliance."""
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


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def _meta(soup: BeautifulSoup, key: str) -> str | None:
    tag = soup.find("meta", property=key) or soup.find("meta", attrs={"name": key})
    content = tag.get("content") if tag else None
    return content.strip() if content and content.strip() else None


def _price_mad_cents(soup: BeautifulSoup) -> int | None:
    """Price from product:price:amount meta (MAD), falling back to .current-price."""
    amount = _meta(soup, "product:price:amount")
    currency = _meta(soup, "product:price:currency")
    if amount and currency in (None, "MAD"):
        try:
            return int(round(float(amount) * 100))
        except ValueError:
            pass
    el = soup.select_one(".current-price") or soup.select_one(".product-price .price")
    if el:
        text = el.get_text(" ", strip=True).replace("\u202f", "").replace("\xa0", "").replace(" ", "")
        text = text.replace("MAD", "").replace("DH", "").replace(",", ".")
        try:
            return int(round(float(text) * 100))
        except ValueError:
            return None
    return None


def _brand(soup: BeautifulSoup) -> str | None:
    """Brand from the #product-details definition list (Marque), else manufacturer URL."""
    for container in (soup.select_one("#product-details"), soup.select_one(".product-information")):
        if not container:
            continue
        pairs = zip(container.find_all("dt"), container.find_all("dd"))
        for dt, dd in pairs:
            if _normalize(dt.get_text(strip=True)).rstrip(":").strip() == "marque":
                value = dd.get_text(" ", strip=True)
                if value:
                    return value
    link = soup.select_one(".product-manufacturer a[href]")
    if link:
        slug = urlsplit(link["href"]).path.rstrip("/").rsplit("-", 1)[-1]
        if slug and not slug.isdigit():
            return slug.replace("-", " ").title()
    return None


def _availability(soup: BeautifulSoup) -> str | None:
    """Stock from #product-availability only (related-product lists are ignored)."""
    el = soup.select_one("#product-availability")
    if el:
        if el.select_one(".out-of-stock"):
            return "unavailable"
        if el.select_one(".in-stock"):
            return "available"
        text = _normalize(el.get_text(" ", strip=True))
        if any(marker in text for marker in ("rupture", "indisponible", "epuise", "out of stock")):
            return "unavailable"
        if any(marker in text for marker in ("en stock", "disponible", "in stock")):
            return "available"
        return None
    button = soup.select_one("button.add-to-cart")
    if button and button.has_attr("disabled"):
        return "unavailable"
    return "available" if button else None


def _reference(soup: BeautifulSoup, name: str | None) -> str | None:
    """Supplier reference from the data-product JSON, else a model token in the title."""
    container = soup.select_one("#product-details[data-product]")
    if container:
        try:
            data = json.loads(container["data-product"])
        except (ValueError, TypeError):
            data = {}
        reference = str(data.get("reference") or "").strip()
        if len(reference.replace("-", "").replace(" ", "")) >= 5:
            return reference
    for container in (soup.select_one("#product-details"), soup.select_one(".product-information")):
        if not container:
            continue
        for dt, dd in zip(container.find_all("dt"), container.find_all("dd")):
            if "reference fournisseur" in _normalize(dt.get_text(strip=True)):
                value = dd.get_text(" ", strip=True)
                if value:
                    return value
    return _model_reference(name)


def _energy_class(soup) -> str | None:
    text = soup.get_text(" ", strip=True)
    m = re.search(r"Classe\s*[\u00e9e]nerg[\u00e9e]tique\s*:?\s*(A\+{0,3}|[A-G])\b", text, re.I)
    return m.group(1).upper() if m else None

def _extract_product_data(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Extract product fields from og/product meta + details block (no JSON-LD)."""
    h1 = soup.select_one("h1[itemprop='name']") or soup.find("h1")
    name = (h1.get_text(" ", strip=True) if h1 else None) or _meta(soup, "og:title")
    if soup.title:
        name = name or soup.title.get_text(" ", strip=True)
    price = _price_mad_cents(soup)
    if not name and price is None:
        return None
    crumbs = [e.get_text(" ", strip=True) for e in soup.select('[itemprop="itemListElement"] [itemprop="name"]')]
    breadcrumb_category = next((c for c in reversed(crumbs) if c != name), None)
    match = _PRODUCT_ID_RE.search(urlsplit(url).path)
    return {
        "name": name,
        "brand": _brand(soup),
        "model_reference": _reference(soup, name),
        "sku": match.group(1) if match else None,
        "price_mad_cents": price,
        "availability_status": _availability(soup),
        "breadcrumb_category": breadcrumb_category,
        "energy_class": _energy_class(soup),
        "source_url": url,
    }


def _product_links(soup: BeautifulSoup) -> list[str]:
    """Product URLs in document order, query/fragment stripped (no ?order=/?p=)."""
    links: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        full = href if href.startswith("http") else BASE_URL.rstrip("/") + "/" + href.lstrip("/")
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
        ) VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)
        ON CONFLICT(listing_id) DO UPDATE SET
            last_seen_at_utc = excluded.last_seen_at_utc,
            raw_title = COALESCE(excluded.raw_title, listings.raw_title),
            raw_brand = COALESCE(excluded.raw_brand, listings.raw_brand),
            raw_model = COALESCE(excluded.raw_model, listings.raw_model),
            raw_energy_class = COALESCE(excluded.raw_energy_class, listings.raw_energy_class)
        """,
        (listing["listing_id"], "electroclub", listing.get("source_product_id") or listing["listing_id"],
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
         obs["availability_status"], obs["source_url"], obs.get("raw_path"), now, "electroclub_v1"),
    )


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 10) -> CollectionReport:
    """Collect ElectroClub major-appliance listings via PrestaShop category pages."""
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
                ("electroclub", "ElectroClub", BASE_URL, "retailer", run_at_utc),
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
                        raw_path = _save_raw(raw_dir, "electroclub", product_url, resp.content)
                        product = _extract_product_data(BeautifulSoup(resp.content, "html.parser"), product_url)
                        if product is None:
                            errors.append(f"{product_url}: no structured product data")
                            continue
                        if not _title_matches(category, product.get("name")) and not _title_matches(category, product.get("breadcrumb_category")):
                            errors.append(f"{product_url}: title does not match category {category}: {product.get('name')}")
                            continue
                        listing_id = f"ec_{sha256(product_url.encode()).hexdigest()[:12]}"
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
        return CollectionReport("electroclub", BASE_URL, run_at_utc, "failed", "collection_failed",
                                0, 0, f"electroclub: database error: {exc}")
    status = "success" if not errors else "partial"
    return CollectionReport("electroclub", BASE_URL, run_at_utc, status,
                            "available" if listing_count else "collection_failed",
                            listing_count, observation_count,
                            "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]
