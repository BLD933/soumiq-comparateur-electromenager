"""ElectroExpert collection adapter (panel, phase 2, offline-tested).

Access basis (verified 2026-12-15): electroexpert.ma robots.txt and homepage
return HTTP 200 for the identified bot user-agent; product paths allowed.
Retention per user-reported permission granted 2026-12-15; written
authorization not independently reviewed.

IMPORTANT (2026-12-15): bounded discovery stopped this host after HTTP 429
at request 5 (no Retry-After recorded). No live panel run may start until
an explicit cooldown decision is recorded; this adapter is tested offline
only (retained sitemap/homepage evidence and synthetic fixtures).

Product parsing mirrors scripts/collect_seed_urls.py: a unique JSON-LD
Product identity matching the requested URL, a comparable MAD offer, and
rejection of explicit tax-exclusive pricing. Collection stops the host on
HTTP 403/429, uses one worker at 12 requests/minute, and writes raw HTML
plus a JSON sidecar for every response for offline re-verification.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, unquote
from urllib.robotparser import RobotFileParser
from uuid import uuid4

import requests
from bs4 import BeautifulSoup, SoupStrainer

from appliance_compare.collection import CollectionReport, utc_now
from appliance_compare.preparation import prepare_listing, valid_gtin
from appliance_compare.refresh import HEADERS, parse_primary_offer

BASE_URL = "https://electroexpert.ma/"
RETAILER_ID = "electroexpert"
PARSER_VERSION = "electroexpert_v1"
REQUEST_DELAY_S = 5.0
CATEGORY_URLS = {
    "refrigerators": "https://electroexpert.ma/collections/refrigerateurs",
    "washing_machines": "https://electroexpert.ma/collections/machine-a-laver",
    "dishwashers": "https://electroexpert.ma/collections/lave-vaisselle",
    "ovens": "https://electroexpert.ma/collections/fours",
}
_PRODUCT_PATH = re.compile(r"^/products/[^/]+/?$")
_ACTIONS = {"cart", "checkout", "wishlist", "compare", "search", "action", "wc-ajax", "add-to-cart", "add-to-wishlist", "panier", "login", "commande", "my-account"}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.").lower()


def _identity(url: str):
    parts = urlsplit(url)
    return _host(url), parts.path.rstrip("/"), parts.query


def _allowed(url: str, robots: RobotFileParser | None) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "https" or _host(url) != _host(BASE_URL):
        return False
    if parts.username is not None or parts.password is not None or parts.port not in (None, 443):
        return False
    if "?" in url or "#" in url:
        return False
    if any(33 > ord(c) or c == chr(92) for c in url):
        return False
    if _ACTIONS.intersection(unquote(parts.path).lower().split("/")):
        return False
    return robots is None or robots.can_fetch(HEADERS["User-Agent"], url)


def _product_nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from _product_nodes(item)
    elif isinstance(value, dict):
        kinds = value.get("@type", [])
        if "Product" in ([kinds] if isinstance(kinds, str) else kinds):
            yield value
        yield from _product_nodes(value.get("@graph", []))


def _parse_product(html: bytes, url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser", parse_only=SoupStrainer(["h1", "script"]))
    observation = parse_primary_offer(soup, url, "retailer")
    heading = soup.select_one("h1")
    metadata = set()
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            nodes = _product_nodes(json.loads(script.get_text()))
        except (json.JSONDecodeError, TypeError):
            continue
        for node in nodes:
            product_url = node.get("url") or node.get("@id")
            if product_url:
                if _identity(urljoin(url, str(product_url))) != _identity(url):
                    continue
            elif not heading or " ".join(heading.get_text().split()).casefold() != " ".join(str(node.get("name", "")).split()).casefold():
                continue
            offers = node.get("offers", [])
            for offer in offers if isinstance(offers, list) else [offers]:
                if not isinstance(offer, dict):
                    continue
                specs = offer.get("priceSpecification", [])
                specs = specs if isinstance(specs, list) else [specs]
                if offer.get("valueAddedTaxIncluded") in (False, "false") or any(isinstance(s, dict) and s.get("valueAddedTaxIncluded") in (False, "false") for s in specs):
                    raise ValueError("explicit tax-exclusive offer; TTC comparability unresolved")
            brand = node.get("brand")
            brand = brand.get("name") if isinstance(brand, dict) else brand
            title = node.get("name")
            if not isinstance(title, str) or not title.strip():
                continue
            model = node.get("mpn") or node.get("sku")
            if not model:
                alt = node.get("model")
                model = alt.get("name") if isinstance(alt, dict) else alt
            if not model:
                codes = {str(node.get(f, "")) for f in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14")}
                valid = [c for c in codes if valid_gtin(c)]
                if len(valid) == 1:
                    model = valid[0]
            category = node.get("category")
            metadata.add((title, str(brand) if brand else None, str(model) if model else None, json.dumps(category, ensure_ascii=False) if category else None))
    if len(metadata) != 1:
        raise ValueError("missing or ambiguous primary product identity")
    title, brand, model, category = next(iter(metadata))
    return dict(raw_title=title, raw_brand=brand, raw_model=model, raw_category=category, **observation)


def _save_raw(raw_dir: Path, url: str, requested: str, status: int, content: bytes, collected: str) -> str:
    day = raw_dir / RETAILER_ID / collected[:10]
    day.mkdir(parents=True, exist_ok=True)
    path = day / (collected[11:19].replace(":", "") + "_" + uuid4().hex + ".html")
    with path.open("xb") as fh:
        fh.write(content)
    with path.with_suffix(".json").open("x", encoding="utf-8") as fh:
        json.dump(dict(requested_url=requested, response_url=url, status_code=status, collected_at_utc=collected, sha256=sha256(content).hexdigest()), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return str(path)


def _fetch(session, url: str, robots, raw_dir: Path, state: dict):
    target = url
    for _jump in range(5):
        if not _allowed(target, robots):
            raise ValueError("URL outside validated policy: " + target)
        time.sleep(REQUEST_DELAY_S)
        resp = session.get(target, headers=HEADERS, timeout=(5, 20), allow_redirects=False)
        observed = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        raw_path = _save_raw(raw_dir, target, url, resp.status_code, resp.content, observed)
        state["raw_path"] = raw_path
        if resp.status_code in (403, 429):
            state["stopped"] = True
            raise ValueError(f"HTTP {resp.status_code} for url: {target}")
        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
            target = urljoin(target, resp.headers["Location"])
            continue
        resp.raise_for_status()
        if resp.status_code != 200:
            raise ValueError(f"unexpected HTTP {resp.status_code}")
        return resp.content, target, observed, raw_path
    raise ValueError("too many redirects")


def _product_links(body: bytes, base: str, robots) -> list[str]:
    soup = BeautifulSoup(body, "html.parser", parse_only=SoupStrainer(["a"]))
    links = set()
    for node in soup.select("a[href]"):
        loc = urljoin(base, node["href"])
        if _PRODUCT_PATH.fullmatch(urlsplit(loc).path) and _allowed(loc, robots):
            links.add(loc)
    return sorted(links)


def collect(run_at_utc: str, raw_dir: Path, db_path: Path, max_per_category: int = 50) -> CollectionReport:
    raw_dir = Path(raw_dir); db_path = Path(db_path)
    errors: list[str] = []; listings = 0; observations = 0
    session = requests.Session()
    try:
        robots_res = session.get(urljoin(BASE_URL, "robots.txt"), headers=HEADERS, timeout=(5, 20))
        if robots_res.status_code in (403, 429):
            return CollectionReport(RETAILER_ID, BASE_URL, run_at_utc, "failed", "collection_failed", 0, 0, f"electroexpert: robots HTTP {robots_res.status_code}; no further requests")
        robots = None
        if robots_res.status_code == 200:
            robots = RobotFileParser()
            robots.parse(robots_res.text.splitlines())
        with sqlite3.connect(str(db_path)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("INSERT INTO retailers VALUES (?, ?, ?, ?, ?) ON CONFLICT(retailer_id) DO UPDATE SET name = excluded.name, access_checked_at = excluded.access_checked_at", (RETAILER_ID, "ElectroExpert", BASE_URL, "retailer", run_at_utc))
            for category, category_url in CATEGORY_URLS.items():
                state = {"stopped": False}
                try:
                    body, resolved, _obs, _raw = _fetch(session, category_url, robots, raw_dir, state)
                except Exception as exc:
                    errors.append(f"{category}: {type(exc).__name__}: {exc}")
                    if state.get("stopped"): break
                    continue
                for product_url in _product_links(body, resolved, robots)[:max_per_category]:
                    state = {"stopped": False}
                    try:
                        content, final_url, observed, raw_path = _fetch(session, product_url, robots, raw_dir, state)
                        product = _parse_product(content, final_url)
                        scoped = prepare_listing(dict(listing_id="panel", source_type="retailer", **product), expanded=True)
                        if scoped["scope_status"] != "in_scope":
                            errors.append(f"{product_url}: scope_excluded {scoped['scope_reason']}")
                            continue
                        listing_id = "ee_" + sha256(final_url.encode()).hexdigest()[:12]
                        with db:
                            db.execute("INSERT INTO listings (listing_id, retailer_id, seller_id, source_product_id, canonical_product_id, product_url, raw_title, raw_brand, raw_model, raw_category, raw_capacity, raw_energy_class, first_seen_at_utc, last_seen_at_utc) VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, ?, NULL, NULL, ?, ?) ON CONFLICT(listing_id) DO UPDATE SET last_seen_at_utc = excluded.last_seen_at_utc, raw_title = COALESCE(excluded.raw_title, listings.raw_title), raw_brand = COALESCE(excluded.raw_brand, listings.raw_brand), raw_model = COALESCE(excluded.raw_model, listings.raw_model)", (listing_id, RETAILER_ID, listing_id, final_url, product["raw_title"], product["raw_brand"], product["raw_model"], product["raw_category"], observed, observed))
                            obs_id = sha256(f"{listing_id}:{observed}".encode()).hexdigest()[:24]
                            db.execute("INSERT INTO price_observations (observation_id, listing_id, observed_at_utc, price_mad_cents, struck_price_mad_cents, promotion_flag, availability_status, source_url, raw_path, collected_at_utc, parser_version) VALUES (?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?) ON CONFLICT(listing_id, observed_at_utc) DO NOTHING", (obs_id, listing_id, observed, product["price_mad_cents"], product["availability_status"], final_url, raw_path, observed, PARSER_VERSION))
                        listings += 1; observations += 1
                    except Exception as exc:
                        errors.append(f"{product_url}: {type(exc).__name__}: {exc}")
                        if state.get("stopped"): break
                if any("HTTP 403" in e or "HTTP 429" in e for e in errors[-2:]):
                    break
    except Exception as exc:
        return CollectionReport(RETAILER_ID, BASE_URL, run_at_utc, "failed", "collection_failed", listings, observations, f"electroexpert: {type(exc).__name__}: {exc}")
    finally:
        session.close()
    status = "success" if listings and not errors else "partial" if listings else "failed"
    return CollectionReport(RETAILER_ID, BASE_URL, run_at_utc, status, "available" if listings else "collection_failed", listings, observations, "; ".join(errors[:5]) if errors else None)


__all__ = ["collect"]