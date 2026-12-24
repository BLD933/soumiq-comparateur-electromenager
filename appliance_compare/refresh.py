"""Refresh known listing URLs without rediscovery or whole-source transactions.

One sequential worker per source host, resumable by UTC day. Only primary
product offers are parsed; comparator aggregates never imply retailer stock.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import requests
from bs4 import BeautifulSoup

from appliance_compare.collection import CollectionReport, gate_error, utc_now, write_run_report

PARSER_VERSION = "primary_offer_v2"
HEADERS = {"User-Agent": "EHTP-Academic-Collection/1.0 (educational research)"}


def _host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _identity(url):
    parts = urlsplit(url)
    return _host(url), parts.path.rstrip("/")


def _nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from _nodes(item)
    elif isinstance(value, dict):
        yield value
        yield from _nodes(value.get("@graph", []))


def _cents(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("missing or invalid price")
    try:
        amount = Decimal(str(value)) * 100
        if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
            raise ValueError("price must be positive whole MAD cents")
        return int(amount)
    except InvalidOperation as exc:
        raise ValueError("invalid price") from exc


def parse_primary_offer(html: bytes | BeautifulSoup, url: str, source_type: str) -> dict:
    """Parse an unambiguous primary offer; missing stock remains unknown."""
    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, "html.parser")
    products = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            nodes = _nodes(json.loads(script.get_text()))
            for node in nodes:
                types = node.get("@type", [])
                if "Product" not in ([types] if isinstance(types, str) else types):
                    continue
                product_url = node.get("url") or node.get("@id")
                if product_url:
                    if _identity(urljoin(url, product_url)) != _identity(url):
                        continue
                else:
                    heading = soup.select_one("h1")
                    if not heading or " ".join(heading.get_text().split()).casefold() != " ".join(str(node.get("name", "")).split()).casefold():
                        continue
                products.append(node)
        except (json.JSONDecodeError, TypeError):
            continue
    offers = set()
    names = set()
    for product in products:
        if not product.get("name"):
            continue
        raw_offers = product.get("offers", [])
        for offer in raw_offers if isinstance(raw_offers, list) else [raw_offers]:
            if not isinstance(offer, dict):
                continue
            specs = offer.get("priceSpecification", [])
            specs = specs if isinstance(specs, list) else [specs]
            list_specs = [s for s in specs if isinstance(s, dict) and str(s.get("priceType", "")).endswith("ListPrice")]
            sale_specs = [s for s in specs if isinstance(s, dict) and not str(s.get("priceType", "")).endswith("ListPrice")]
            currency = offer.get("priceCurrency")
            price = offer.get("price")
            struck = None
            if list_specs:
                lvals = {(str(s.get("price")), s.get("priceCurrency")) for s in list_specs}
                if len(lvals) == 1:
                    lprice, lcurrency = next(iter(lvals))
                    if lcurrency in (None, "MAD"):
                        try:
                            struck = _cents(lprice)
                        except ValueError:
                            struck = None
            if price is None and sale_specs:
                values = {(str(s.get("price")), s.get("priceCurrency")) for s in sale_specs}
                if len(values) != 1:
                    raise ValueError("ambiguous current price specifications")
                price, currency = next(iter(values))
            aggregate = offer.get("@type") == "AggregateOffer"
            if aggregate:
                if source_type != "price_comparator":
                    raise ValueError("retailer aggregate is not one listing offer")
                price = offer.get("lowPrice")
            if currency != "MAD":
                raise ValueError("missing or non-MAD offer currency")
            state = str(offer.get("availability", "")).rsplit("/", 1)[-1]
            status = {"InStock": "available", "OutOfStock": "unavailable", "SoldOut": "unavailable", "Discontinued": "unavailable"}.get(state, "unknown")
            if source_type == "price_comparator":
                status = "unknown"
            # Keep displayed out-of-stock prices only in raw evidence, not valid minima.
            cents = None if status == "unavailable" else _cents(price)
            struck_cents = struck if (struck is not None and cents is not None and struck > cents) else None
            offers.add((cents, status, struck_cents))
            names.add(product["name"])
    if len(offers) == 1 and len(names) == 1:
        price, status, struck_cents = next(iter(offers))
        return {"price_mad_cents": price, "availability_status": status,
                "struck_price_mad_cents": struck_cents,
                "promotion_flag": 1 if struck_cents else 0}
    if offers:
        raise ValueError("ambiguous product or variant offers")

    if source_type == "retailer" and _host(url) == "electroclub.ma":
        from appliance_compare.sources.electroclub import _extract_product_data
        import re
        if not re.fullmatch(r"/[^/]+/\d+-[^/]+\.html", urlsplit(url).path):
            raise ValueError("not an Electroclub product URL")
        currency = soup.select_one('meta[property="product:price:currency"]')
        amount = soup.select_one('meta[property="product:price:amount"]')
        if not currency or currency.get("content") != "MAD" or not amount:
            raise ValueError("missing or non-MAD primary product metadata")
        product = _extract_product_data(soup, url)
        if not product or not product["name"] or not soup.select_one("#product-details"):
            raise ValueError("missing primary product details")
        if re.search(r"\b(?:HT|hors\s+taxes)\b", soup.get_text(" ", strip=True), re.I):
            raise ValueError("explicit tax-exclusive offer")
        status = product["availability_status"] or "unknown"
        return {"price_mad_cents": None if status == "unavailable" else _cents(amount.get("content")),
                "availability_status": status, "struck_price_mad_cents": None, "promotion_flag": 0}

    raise ValueError("no unambiguous primary product offer")


def refresh_known_sources(sources: list[dict], raw_dir: Path, db_path: Path, report_path: Path,
                          listing_ids: set[str] | None = None,
                          max_requests_per_source: int | None = None,
                         request_counts: dict[str, int] | None = None, allow_same_day_recheck: bool = False) -> list[CollectionReport]:
    """Persist observations immediately, optionally restricting listings and HTTP requests."""
    if max_requests_per_source is not None and max_requests_per_source < 1:
        raise ValueError("max_requests_per_source must be positive")
    if not db_path.exists():
        raise FileNotFoundError(f"snapshot not found: {db_path}")
    enabled = [s for s in sources if gate_error(s) is None]
    if len({_host(s["source_url"]) for s in enabled}) != len(enabled):
        raise ValueError("refresh requires one selected source per host")
    started = utc_now()
    run_id = started.replace(":", "") + "_" + uuid4().hex[:8]
    backup = raw_dir / "collection_backups" / started[:10] / (run_id + ".sqlite")
    backup.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db, sqlite3.connect(backup) as saved:
        db.backup(saved)

    def refresh(source):
        source_id = source["retailer_id"]
        errors = []
        count = 0
        attempted = 0
        delay = max(3.05, 60.0 / source["allowed_requests_per_minute"])
        next_request = 0.0
        with sqlite3.connect(db_path, timeout=30) as db, requests.Session() as session:
            db.execute("PRAGMA foreign_keys=ON")
            db.create_function("raw_present", 1, lambda path: int(bool(path) and Path(path).is_file()
                                                               and Path(path).with_suffix(".json").is_file()))
            query = "SELECT listing_id, product_url FROM listings l WHERE retailer_id=?"
            params = [source_id]
            if not allow_same_day_recheck:
                query += """ AND NOT EXISTS (SELECT 1 FROM price_observations o WHERE o.listing_id=l.listing_id
                    AND substr(o.observed_at_utc,1,10)=? AND o.availability_status!='collection_failed'
                    AND o.parser_version=? AND raw_present(o.raw_path)=1)"""
                params.extend([started[:10], PARSER_VERSION])
            if listing_ids is not None:
                if not listing_ids:
                    rows = []
                else:
                    query += " AND listing_id IN (" + ",".join("?" for _ in listing_ids) + ")"
                    params.extend(sorted(listing_ids))
                    rows = db.execute(query + " ORDER BY (canonical_product_id IS NULL), last_seen_at_utc, listing_id", params).fetchall()
            else:
                rows = db.execute(query + " ORDER BY (canonical_product_id IS NULL), last_seen_at_utc, listing_id", params).fetchall()
            request_count = 0
            stop_host = False
            for listing_id, url in rows:
                if stop_host or (max_requests_per_source is not None and request_count >= max_requests_per_source):
                    break
                attempted += 1
                raw_path = None
                observed = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
                try:
                    target = url
                    for redirect in range(5):
                        if urlsplit(target).scheme != "https" or _host(target) != _host(source["source_url"]):
                            raise ValueError("off-host or insecure product URL")
                        parts = urlsplit(target)
                        if parts.query or parts.fragment or any(part.lower() in {"cart", "checkout", "search", "action", "wishlist", "compare", "add-to-cart", "add-to-wishlist", "wc-ajax"} for part in parts.path.split("/")):
                            raise ValueError("query-bearing or action URL is not eligible for refresh")
                        time.sleep(max(0, next_request - time.monotonic()))
                        next_request = time.monotonic() + delay
                        if max_requests_per_source is not None and request_count >= max_requests_per_source:
                            raise ValueError("HTTP request bound reached while following redirect")
                        request_count += 1
                        response = session.get(target, headers=HEADERS, timeout=(5, 20), allow_redirects=False)
                        observed = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
                        directory = raw_dir / source_id / observed[:10]
                        directory.mkdir(parents=True, exist_ok=True)
                        raw_path = directory / (observed[11:19].replace(":", "") + "_" + uuid4().hex + ".html")
                        with raw_path.open("xb") as evidence:
                            evidence.write(response.content)
                        with raw_path.with_suffix(".json").open("x", encoding="utf-8") as metadata:
                            json.dump({"requested_url": url, "response_url": target, "status_code": response.status_code,
                                       "collected_at_utc": observed, "sha256": sha256(response.content).hexdigest()}, metadata)
                        if response.status_code in {403, 429}:
                            stop_host = True
                        if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                            target = urljoin(target, response.headers["Location"])
                            continue
                        response.raise_for_status()
                        if response.status_code != 200:
                            raise ValueError(f"unexpected HTTP {response.status_code}")
                        break
                    else:
                        raise ValueError("too many redirects")
                    parsed = parse_primary_offer(response.content, target, source["source_type"])
                    status = parsed["availability_status"]
                    price = parsed["price_mad_cents"]
                    struck = parsed.get("struck_price_mad_cents")
                    promo = parsed.get("promotion_flag")
                except (requests.RequestException, ValueError) as exc:
                    status, price, struck, promo = "collection_failed", None, None, None
                    errors.append(f"{url}: {type(exc).__name__}: {exc}")
                observation_id = sha256(f"{listing_id}:{observed}:{PARSER_VERSION}".encode()).hexdigest()[:24]
                with db:
                    db.execute("""INSERT INTO price_observations VALUES (?,?,?,?,?,?,?, ?,?,?,?)""",
                        (observation_id, listing_id, observed, price, struck, promo, status, url, str(raw_path) if raw_path else None, observed, PARSER_VERSION))
                    if status != "collection_failed":
                        db.execute("UPDATE listings SET last_seen_at_utc=? WHERE listing_id=?", (observed, listing_id))
                if status != "collection_failed":
                    count += 1
                if attempted % 25 == 0:
                    print(f"{source_id}: checked {attempted}/{len(rows)}, parsed {count}", flush=True)
            if request_counts is not None:
                request_counts[source_id] = request_count
            report = CollectionReport(source_id, source["source_url"], started,
                "success" if count and not errors else "partial" if count else "skipped" if not rows else "failed",
                "unknown" if count or not rows else "collection_failed", count, attempted,
                "; ".join(errors) or None, None)
            with db:
                db.execute("INSERT INTO collection_runs VALUES (?,?,?,?,?,?)", (
                    run_id + "_" + source_id, source_id, started, utc_now(), report.request_status,
                    json.dumps({"attempted": attempted, "parsed": count, "failures": errors, "skipped_today": not rows})))
            print(f"{source_id}: {report.request_status}; {count} parsed, {len(errors)} failed", flush=True)
            return report

    with ThreadPoolExecutor(max_workers=max(1, len(enabled))) as pool:
        reports = list(pool.map(refresh, enabled))
    write_run_report(report_path, reports)
    return reports
