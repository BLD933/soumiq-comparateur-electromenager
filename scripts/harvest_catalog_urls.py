"""Harvest official, query-free catalogue inventories without importing offers.

Every response is append-only evidence. The baseline database is opened read-only;
priorities are discovery hints, never assertions that two offers are identical.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import unquote, urljoin, urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appliance_compare.collection import gate_error, load_sources, utc_now
from appliance_compare.normalize import normalize_text, normalize_reference
from appliance_compare.preparation import prepare_listing
from appliance_compare.refresh import HEADERS

RETAILERS = {"electromall", "electroplus", "switch_electro", "electrokoban", "electro_bousfiha", "tangerois"}
CATEGORIES = {"refrigerator", "dishwasher", "oven", "washing_machine"}
MAX_DOCUMENTS = 10000
SHOPIFY_DEFAULT_PAGE_SIZE = 30
MAX_BYTES = 64 * 1024 * 1024
ASSET = re.compile(r"\.(?:jpg|jpeg|png|gif|webp|svg|mp4|pdf|css|js)(?:$|/)", re.I)
EXCLUDED = re.compile(r"\b(?:accessoires?|pieces?|joints?|tuyaux|housses?|kits?|supports?|resistances?|pompes?|moteurs?|filtres?|paniers?|bundle|pack|lot de|ensemble de|micro ondes?|microwaves?|congelateurs?|freezers?|cuisinieres?|cookers?|seche linges?)\b")
COLLECTION = re.compile(r"^/collections/([^/]+?)(?:\.json)?/?$")


def file_sha256(path):
    digest = sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def host(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def allowed_url(url, source):
    """Validate before requests, including every individual redirect hop."""
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or host(url) != host(source["source_url"])
                or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or not parts.hostname):
            return "insecure_credentials_port_or_off_host"
        if parts.query or "?" in url.split("#", 1)[0]:
            return "query_string"
        if parts.fragment:
            return "fragment"
        if any(ord(c) < 33 or c == "\\" for c in url):
            return "invalid_url_characters"
    except ValueError:
        return "malformed_url"
    return None


def identity(url):
    parts = urlsplit(url)
    return host(url), parts.path.rstrip("/")


def slug_text(url):
    name = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    return re.sub(r"\.(?:html?|json)$", "", name, flags=re.I)


def bounded_reference(text, reference):
    """A complete sequence of slug tokens, never an alphanumeric substring."""
    wanted = normalize_reference(reference) or ""
    if len(wanted) < 4 or not any(c.isalpha() for c in wanted) or not any(c.isdigit() for c in wanted):
        return False
    tokens = (normalize_text(text) or "").split()
    for start in range(len(tokens)):
        value = ""
        for end in range(start, len(tokens)):
            value += tokens[end]
            if len(value) > len(wanted):
                break
            if value == wanted:
                # A detached one-character variant suffix/prefix is ambiguous.
                if end + 1 < len(tokens) and len(tokens[end + 1]) == 1:
                    continue
                if start and len(tokens[start - 1]) == 1:
                    continue
                return True
    return False


def has_brand(text, brand):
    tokens = (normalize_text(text) or "").split()
    wanted = (normalize_text(brand) or "").split()
    return bool(wanted) and any(tokens[i:i + len(wanted)] == wanted for i in range(len(tokens)))


def category_evidence(url, evidences):
    """Use explicit product fields/slug, then the existing preparation gate."""
    slug = slug_text(url)
    pieces = [slug]
    for item in evidences:
        pieces.extend(str(item.get(key) or "") for key in ("title", "product_type", "tags"))
    combined = " ".join(pieces)
    normalized = normalize_text(combined) or ""
    if EXCLUDED.search(normalized) or "+" in combined:
        return dict(eligible=False, exclusion_reason="excluded_accessory_bundle_or_category", category="", brand="")
    prepared = prepare_listing(dict(raw_title=combined, source_type="retailer"))
    eligible = prepared["scope_status"] == "in_scope" and prepared["prepared_category"] in CATEGORIES
    return dict(eligible=eligible, exclusion_reason="" if eligible else prepared["scope_reason"],
                category=prepared["prepared_category"] or "", brand=prepared["normalized_brand"] or "")


def sitemap_entries(body):
    """Read only direct sitemap loc children; image/video locs are not pages."""
    if body[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
            body = stream.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("sitemap exceeds 64 MiB uncompressed safety bound; inventory incomplete")
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise ValueError("DTD/entity declarations refused")
    root = ET.fromstring(body)
    kind = root.tag.rsplit("}", 1)[-1]
    if kind not in {"sitemapindex", "urlset"}:
        raise ValueError("not a sitemap XML document")
    namespace = root.tag[:-len(kind)]
    for entry in root:
        expected = "sitemap" if kind == "sitemapindex" else "url"
        if entry.tag != namespace + expected:
            continue
        loc = entry.find(namespace + "loc")
        if loc is None or not loc.text:
            continue
        titles = [node.text for node in entry.iter()
                  if node.tag.rsplit("}", 1)[-1] in {"title", "caption"} and node.text]
        yield kind, loc.text.strip(), " ".join(titles)


def read_baseline(db_path, prepared_path):
    prepared = {}
    if prepared_path.exists():
        with prepared_path.open(encoding="utf-8", newline="") as file:
            prepared = {row["listing_id"]: row for row in csv.DictReader(file)}
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT l.*,r.source_type FROM listings l JOIN retailers r USING(retailer_id)")]
    known, references, brands = set(), defaultdict(set), defaultdict(set)
    for row in rows:
        known.add(identity(row["product_url"]))
        if row["retailer_id"] not in RETAILERS:
            continue
        scoped = prepared.get(row["listing_id"]) or prepare_listing(row)
        brand, category, reference = (scoped.get(key) for key in ("normalized_brand", "prepared_category", "prepared_reference"))
        if scoped.get("scope_status") != "in_scope" or category not in CATEGORIES or not brand:
            continue
        if "brand_conflict" in (scoped.get("review_flags") or ""):
            continue
        brands[brand, category].add(row["retailer_id"])
        if reference:
            references[brand, category, reference].add(row["retailer_id"])
    return known, references, brands, len(rows)


def rank_candidate(row, references, brands):
    matches = []
    slug = slug_text(row["target_url"])
    for (brand, category, reference), retailers in references.items():
        others = retailers - {row["retailer_id"]}
        if (others and category == row["category"] and has_brand(slug, brand)
                and bounded_reference(slug, reference)):
            matches.append((brand, reference, sorted(others)))
    row.update(matched_brand="", matched_reference="", matched_source_retailers="")
    if matches:
        row.update(priority_tier=1, ranking_reason="bounded_full_brand_reference_in_other_eligible_baseline_retailer",
                   matched_brand="|".join(sorted({item[0] for item in matches})),
                   matched_reference="|".join(sorted({item[1] for item in matches})),
                   matched_source_retailers="|".join(sorted({retailer for item in matches for retailer in item[2]})))
    elif brands.get((row["brand"], row["category"]), set()) - {row["retailer_id"]}:
        row.update(priority_tier=2, ranking_reason="same_brand_category_in_other_eligible_baseline_retailer")
    else:
        row.update(priority_tier=3, ranking_reason="remaining_strict_category_discovery")
    return row


class RetailerHarvest:
    """Exactly one sequential worker/session per retailer host."""
    def __init__(self, source, raw_dir, known):
        self.source, self.known = source, known
        self.retailer = source["retailer_id"]
        self.raw_dir = raw_dir / self.retailer
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.next_request = 0.0
        self.delay = max(3.05, 60 / source["allowed_requests_per_minute"])
        self.stopped = False
        self.inventory, self.exclusions, self.requests, self.gaps = {}, [], [], []
        self.sitemaps, self.seen_sitemaps = deque(), set()
        self.collections, self.seen_collections = set(), set()
        self.shopify = False
        self.sitemap_successes = 0
        self.feed_handles = set()
        self.sitemap_handles = set()
        self.robots = None

    def reject(self, url, provenance, reason):
        self.exclusions.append(dict(retailer_id=self.retailer, target_url=url, provenance=provenance, reason=reason))

    def validate(self, url, provenance):
        reason = allowed_url(url, self.source)
        if reason:
            self.reject(url, provenance, reason)
            if reason == "query_string":
                self.gaps.append(dict(kind="excluded_query_string", url=url, provenance=provenance))
            return False
        if self.robots is not None and not self.robots.can_fetch(HEADERS["User-Agent"], url):
            self.reject(url, provenance, "robots_disallow")
            return False
        return True

    def fetch(self, url, purpose):
        original = url
        for _ in range(8):
            if not self.validate(url, purpose):
                return None
            if self.stopped:
                self.gaps.append(dict(kind="untraversed_after_access_stop", url=url, purpose=purpose))
                return None
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + self.delay
            observed = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            token = observed.replace(":", "").replace("+", "_") + "_" + uuid4().hex
            path = self.raw_dir / (token + ".body")
            record = dict(retailer_id=self.retailer, requested_url=original, response_url=url, purpose=purpose,
                          observed_at_utc=observed, status_code=None, error="", raw_path=str(path))
            response, body, chunks = None, b"", []
            try:
                response = self.session.get(url, headers=HEADERS, timeout=(10, 40), allow_redirects=False, stream=True)
                record.update(status_code=response.status_code, headers=dict(response.headers))
                self.stopped = response.status_code in {403, 429}
                size = 0
                for chunk in response.iter_content(64 * 1024):
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > MAX_BYTES:
                        record["truncated_body"] = True
                        break
                body = b"".join(chunks)
                if record.get("truncated_body"):
                    raise ValueError("response exceeds 64 MiB safety bound; incomplete body preserved")
                if not 200 <= response.status_code < 400:
                    record["error"] = f"HTTP {response.status_code}"
            except (requests.RequestException, ValueError) as exc:
                record["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                body = b"".join(chunks)
                if response is not None:
                    response.close()
                record.update(sha256=sha256(body).hexdigest(), bytes=len(body))
                with path.open("xb") as file:
                    file.write(body)
                with path.with_suffix(".json").open("x", encoding="utf-8") as file:
                    json.dump(record, file, ensure_ascii=False, indent=2)
                self.requests.append(record)
            if record["error"]:
                self.gaps.append(dict(kind="endpoint_failure", url=url, error=record["error"]))
                return None
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    self.gaps.append(dict(kind="redirect_without_location", url=url))
                    return None
                url = urljoin(url, location)
                continue
            if response.status_code != 200:
                self.gaps.append(dict(kind="unexpected_status", url=url, status=response.status_code))
                return None
            return body, url, str(path)
        self.gaps.append(dict(kind="redirect_limit", url=url))
        return None

    def add_product(self, url, provenance, title="", product_type="", tags="", kind="product"):
        if not self.validate(url, provenance):
            return
        if ASSET.search(urlsplit(url).path):
            return
        key = identity(url)
        if key not in self.inventory:
            self.inventory[key] = dict(retailer_id=self.retailer, target_url=url, kind=kind, evidences=[])
        row = self.inventory[key]
        if kind == "product":
            row["kind"] = kind
        if "/products/" in urlsplit(url).path or "/collections/" in urlsplit(url).path:
            self.shopify = True
        evidence = dict(provenance=provenance, title=title, product_type=product_type, tags=tags)
        if evidence not in row["evidences"]:
            row["evidences"].append(evidence)

    def collection(self, url):
        match = COLLECTION.fullmatch(urlsplit(url).path)
        if match and self.validate(url, "collection_discovery"):
            self.collections.add(match.group(1))

    def sitemap(self, url, provenance):
        if self.validate(url, provenance) and url not in self.seen_sitemaps:
            self.sitemaps.append(url)
            self.seen_sitemaps.add(url)

    def traverse_sitemaps(self):
        count = 0
        while self.sitemaps and not self.stopped and count < MAX_DOCUMENTS:
            url = self.sitemaps.popleft()
            count += 1
            result = self.fetch(url, "sitemap")
            if not result:
                continue
            body, resolved, raw = result
            try:
                entries = list(sitemap_entries(body))
            except (ET.ParseError, ValueError, OSError) as exc:
                self.gaps.append(dict(kind="invalid_sitemap", url=url, error=str(exc)))
                continue
            self.sitemap_successes += 1
            for kind, loc, title in entries:
                loc = urljoin(resolved, loc)
                if kind == "sitemapindex":
                    self.sitemap(loc, resolved)
                    continue
                if not self.validate(loc, resolved):
                    continue
                path = urlsplit(loc).path
                self.collection(loc)
                product = (bool(re.search(r"/(?:products?|produits?)/", path))
                           or bool(re.search(r"/\d+[-/].*\.html$", path))
                           or bool(re.search(r"(?:product|produit)", urlsplit(resolved).path, re.I)))
                self.add_product(loc, raw, title=title, kind="product" if product else "non_product_page")
                if product and "/products/" in path:
                    self.shopify = True
                    self.sitemap_handles.add(slug_text(loc))
        if self.sitemaps:
            self.gaps.append(dict(kind="untraversed_sitemaps", count=len(self.sitemaps), urls=list(self.sitemaps),
                                  reason="access_stop" if self.stopped else "10000_document_safety_bound"))

    def product_feed(self, url):
        result = self.fetch(url, "shopify_products_feed")
        if not result:
            return
        body, resolved, raw = result
        try:
            payload = json.loads(body)
            products = payload["products"]
            if not isinstance(products, list):
                raise ValueError("products is not a list")
            for product in products:
                handle = product.get("handle")
                if not isinstance(handle, str) or not handle or re.search(r"[/\\?#]", handle):
                    self.reject(str(handle), raw, "invalid_product_handle")
                    continue
                self.feed_handles.add(handle)
                self.add_product(urljoin(self.source["source_url"], "/products/" + handle), raw,
                                 title=product.get("title", ""), product_type=product.get("product_type", ""),
                                 tags=" ".join(product.get("tags", [])) if isinstance(product.get("tags"), list) else product.get("tags", ""))
            if len(products) >= SHOPIFY_DEFAULT_PAGE_SIZE:
                self.gaps.append(dict(kind="query_only_feed_truncation", url=resolved,
                                      returned_products=len(products), reason="Shopify public JSON pagination requires a query string"))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.gaps.append(dict(kind="invalid_product_feed", url=url, error=str(exc)))

    def shopify_feeds(self):
        self.product_feed(urljoin(self.source["source_url"], "/products.json"))
        result = self.fetch(urljoin(self.source["source_url"], "/collections.json"), "shopify_collections_feed")
        if result:
            body, resolved, raw = result
            try:
                collections = json.loads(body)["collections"]
                for item in collections:
                    handle = item.get("handle")
                    if isinstance(handle, str) and handle and not re.search(r"[/\\?#]", handle):
                        self.collections.add(handle)
                if isinstance(collections, list) and len(collections) >= SHOPIFY_DEFAULT_PAGE_SIZE:
                    self.gaps.append(dict(kind="query_only_collection_feed_truncation", url=resolved,
                                          returned_collections=len(collections), reason="Shopify public JSON pagination requires a query string"))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                self.gaps.append(dict(kind="invalid_collection_feed", url=resolved, error=str(exc)))
        pending = deque(sorted(self.collections))
        while pending and not self.stopped:
            handle = pending.popleft()
            self.seen_collections.add(handle)
            base = urljoin(self.source["source_url"], "/collections/" + handle)
            self.fetch(base + ".json", "shopify_collection_metadata")
            self.product_feed(base + "/products.json")
        if pending:
            self.gaps.append(dict(kind="untraversed_collections", handles=list(pending)))

    def run(self):
        try:
            robots_url = self.source.get("robots_url") or urljoin(self.source["source_url"], "/robots.txt")
            result = self.fetch(robots_url, "robots")
            if result:
                robots = RobotFileParser()
                robots.set_url(robots_url)
                robots.parse(result[0].decode("utf-8", errors="replace").splitlines())
                self.robots = robots
                if not robots.can_fetch(HEADERS["User-Agent"], self.source["source_url"]):
                    self.gaps.append(dict(kind="robots_disallows_homepage", url=self.source["source_url"]))
                for line in result[0].decode("utf-8", errors="replace").splitlines():
                    if line.lower().startswith("sitemap:"):
                        self.sitemap(urljoin(result[1], line.split(":", 1)[1].strip()), robots_url)
            # One official homepage is needed for platform and endpoint discovery.
            result = self.fetch(self.source["source_url"], "official_endpoint_discovery")
            if result:
                body, resolved, raw = result
                self.shopify = bool(re.search(rb"(?:cdn\.shopify\.com|Shopify\.|shopify-section)", body, re.I))
                soup = BeautifulSoup(body, "html.parser")
                for node in soup.select("a[href],link[href]"):
                    loc = urljoin(resolved, node.get("href", ""))
                    if "sitemap" in urlsplit(loc).path.lower():
                        self.sitemap(loc, resolved)
                    if "/collections/" in urlsplit(loc).path:
                        self.collection(loc)
                    if re.search(r"/(?:products?|produits?)/|/\d+[-/].*\.html$", urlsplit(loc).path):
                        self.add_product(loc, raw, title=node.get_text(" ", strip=True))
            self.sitemap(urljoin(self.source["source_url"], "/sitemap.xml"), "standard_official_endpoint")
            self.traverse_sitemaps()
            if not self.sitemap_successes and not self.stopped:
                for name in ("sitemap_index.xml", "wp-sitemap.xml", "1_index_sitemap.xml"):
                    self.sitemap(urljoin(self.source["source_url"], "/" + name), "standard_official_endpoint_fallback")
                self.traverse_sitemaps()
            if self.shopify and not self.stopped:
                self.shopify_feeds()
            rows = []
            for row in self.inventory.values():
                evidence = category_evidence(row["target_url"], row["evidences"])
                if row["kind"] != "product":
                    evidence.update(eligible=False, exclusion_reason="non_product_page")
                row.update(evidence, already_known=identity(row["target_url"]) in self.known)
                rows.append(row)
            report = dict(retailer_id=self.retailer, inventory_count=len(rows),
                          product_inventory_count=sum(row["kind"] == "product" for row in rows),
                          eligible_count=sum(row["eligible"] for row in rows),
                          new_eligible_count=sum(row["eligible"] and not row["already_known"] for row in rows),
                          requests=len(self.requests), failures=sum(bool(row["error"]) for row in self.requests),
                          excluded_query_strings=sum(row["reason"] == "query_string" for row in self.exclusions),
                          stopped_on_403_429=self.stopped, successful_sitemap_documents=self.sitemap_successes,
                          discovered_sitemap_documents=len(self.seen_sitemaps), shopify_evidence=self.shopify,
                          discovered_collections=len(self.collections), traversed_collections=len(self.seen_collections),
                          sitemap_product_handles=len(self.sitemap_handles), feed_product_handles=len(self.feed_handles),
                          feed_handles_not_in_query_free_sitemaps=sorted(self.feed_handles - self.sitemap_handles),
                          endpoint_coverage="incomplete" if self.gaps else "exposed_query_free_inventory_traversed",
                          complete_catalogue_claim=False, gaps=self.gaps)
            return rows, self.exclusions, self.requests, report
        finally:
            self.session.close()


def write_csv(path, rows, fields):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value
                             for key, value in row.items()})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_topup.sqlite"))
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/catalog_harvest"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/catalog_harvest"))
    parser.add_argument("--prepared", type=Path, default=Path("data/processed/matching_review_topup/scoped_listings.csv"))
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        parser.error("--output-dir must be a NEW directory; existing harvests are never overwritten")
    if not args.db.is_file():
        parser.error("baseline database does not exist")
    before = file_sha256(args.db)
    known, references, brands, count = read_baseline(args.db, args.prepared)
    sources = [source for source in load_sources(args.config) if source["retailer_id"] in RETAILERS]
    if {source["retailer_id"] for source in sources} != RETAILERS:
        parser.error("configuration must contain all six authorized retailers")
    for source in sources:
        error = gate_error(source)
        if error or source["source_type"] != "retailer" or allowed_url(source["source_url"], source):
            parser.error(f"{source['retailer_id']}: source permission/URL gate failed: {error}")
    if len({host(source["source_url"]) for source in sources}) != len(sources):
        parser.error("retailer hosts must be distinct for one-worker-per-host scheduling")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    run_raw = args.raw_dir / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex)
    started = utc_now()
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        results = list(pool.map(lambda source: RetailerHarvest(source, run_raw, known).run(), sources))
    inventory, excluded, requests_log, reports = [], [], [], []
    for rows, exclusions, logs, report in results:
        inventory.extend(rows)
        excluded.extend(exclusions)
        requests_log.extend(logs)
        reports.append(report)
    seeds = [rank_candidate(dict(row), references, brands) for row in inventory if row["eligible"] and not row["already_known"]]
    seeds.sort(key=lambda row: (row["retailer_id"], row["priority_tier"], row["target_url"]))
    positions = Counter()
    for row in seeds:
        positions[row["retailer_id"]] += 1
        row["retailer_rank"] = positions[row["retailer_id"]]
        row["provenance"] = "|".join(sorted({item["provenance"] for item in row["evidences"]}))
    for report in reports:
        subset = [row for row in seeds if row["retailer_id"] == report["retailer_id"]]
        report["priority_counts"] = dict(Counter(row["priority_tier"] for row in subset))
        report["seed_count"] = len(subset)
    write_csv(args.output_dir / "inventory.csv", inventory,
              ["retailer_id", "target_url", "kind", "eligible", "already_known", "category", "brand", "exclusion_reason", "evidences"])
    write_csv(args.output_dir / "excluded_urls.csv", excluded, ["retailer_id", "target_url", "provenance", "reason"])
    write_csv(args.output_dir / "endpoints.csv", requests_log,
              ["retailer_id", "requested_url", "response_url", "purpose", "observed_at_utc", "status_code", "error", "raw_path", "sha256", "bytes"])
    write_csv(args.output_dir / "prioritized_seeds.csv", seeds,
              ["retailer_id", "target_url", "retailer_rank", "priority_tier", "category", "brand", "ranking_reason", "matched_reference", "matched_brand", "matched_source_retailers", "provenance", "evidences"])
    after = file_sha256(args.db)
    summary = dict(started_at_utc=started, finished_at_utc=utc_now(), source_db=str(args.db), baseline_listing_count=count,
                   prepared_input=str(args.prepared), raw_dir=str(run_raw), database_sha256_before=before,
                   database_sha256_after=after, database_unchanged=before == after,
                   inventory_count=len(inventory), eligible_count=sum(row["eligible"] for row in inventory),
                   new_seed_count=len(seeds), requests=len(requests_log), failures=sum(bool(row["error"]) for row in requests_log),
                   complete_catalogue_claim=False, retailers=reports)
    with (args.output_dir / "summary.json").open("x", encoding="utf-8") as file:
        json.dump(summary, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(json.dumps({key: value for key, value in summary.items() if key != "retailers"}, ensure_ascii=False, indent=2))
    for report in reports:
        print(f"{report['retailer_id']}: inventory={report['inventory_count']} eligible={report['eligible_count']} new={report['seed_count']} priorities={report['priority_counts']} requests={report['requests']} failures={report['failures']} coverage={report['endpoint_coverage']}")
    return 0 if before == after else 2


if __name__ == "__main__":
    raise SystemExit(main())
