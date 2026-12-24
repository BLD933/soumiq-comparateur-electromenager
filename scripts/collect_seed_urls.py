"""Collect explicit retailer product seeds into a NEW SQLite staging snapshot.

Never changes the source catalog, creates canonical assignments or backfills dates.
Run from the repository root; source access/retention/rate gates apply to every host.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import csv
import json
from pathlib import Path
import sqlite3
import sys
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appliance_compare.collection import gate_error, load_sources, utc_now
from appliance_compare.preparation import CORE_CATEGORIES, EXPANDED_CATEGORIES, prepare_listing
from appliance_compare.refresh import HEADERS, parse_primary_offer

PARSER_VERSION = "seed_primary_offer_v1"


def host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.").lower()


def identity(url):
    parts = urlsplit(url)
    return host(url), parts.path.rstrip("/"), parts.query


def require_allowed_url(url, source):
    parts = urlsplit(url)
    if (parts.scheme != "https" or host(url) != host(source["source_url"])
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError("insecure or off-host retailer seed/redirect")
    if parts.query:
        raise ValueError("query-bearing seed/redirect; canonical query-free product URLs only")


def product_nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from product_nodes(item)
    elif isinstance(value, dict):
        kinds = value.get("@type", [])
        if "Product" in ([kinds] if isinstance(kinds, str) else kinds):
            yield value
        yield from product_nodes(value.get("@graph", []))


def parse_seed_product(html, url):
    """Require primary identity, MAD offer and comparable tax treatment."""
    observation = parse_primary_offer(html, url, "retailer")
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("h1")
    if host(url) == "electroclub.ma":
        from appliance_compare.sources.electroclub import _extract_product_data
        product = _extract_product_data(soup, url)
        return dict(raw_title=product["name"], raw_brand=product["brand"],
                    raw_model=product["model_reference"], raw_category=product["breadcrumb_category"], **observation)
    metadata = set()
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            nodes = product_nodes(json.loads(script.get_text()))
            for node in nodes:
                product_url = node.get("url") or node.get("@id")
                if product_url:
                    if identity(urljoin(url, product_url)) != identity(url):
                        continue
                elif not heading or " ".join(heading.get_text().split()).casefold() != " ".join(str(node.get("name", "")).split()).casefold():
                    continue
                offers = node.get("offers", [])
                for offer in offers if isinstance(offers, list) else [offers]:
                    if not isinstance(offer, dict):
                        continue
                    specifications = offer.get("priceSpecification", [])
                    specifications = specifications if isinstance(specifications, list) else [specifications]
                    if offer.get("valueAddedTaxIncluded") in (False, "false") or any(
                        isinstance(spec, dict) and spec.get("valueAddedTaxIncluded") in (False, "false")
                        for spec in specifications
                    ):
                        raise ValueError("explicit tax-exclusive offer; TTC comparability unresolved")
                brand = node.get("brand")
                brand = brand.get("name") if isinstance(brand, dict) else brand
                title = node.get("name")
                if not isinstance(title, str) or not title.strip():
                    continue
                model = node.get("mpn") or node.get("sku")
                category = node.get("category")
                metadata.add((title, str(brand) if brand else None,
                              str(model) if model else None, json.dumps(category, ensure_ascii=False) if category else None))
        except (json.JSONDecodeError, TypeError):
            continue
    if len(metadata) != 1:
        raise ValueError("missing or ambiguous primary product identity")
    title, brand, model, category = next(iter(metadata))
    return dict(raw_title=title, raw_brand=brand, raw_model=model, raw_category=category, **observation)


def collect_seeds(base_db, output_db, seeds, sources, raw_dir, report_path, max_per_retailer=150,
                  allowed_categories=None, expanded=False):
    if not base_db.is_file():
        raise FileNotFoundError(base_db)
    if output_db.exists() or output_db.resolve() == base_db.resolve():
        raise ValueError("choose a NEW output database; source and existing stages are never overwritten")
    if max_per_retailer < 1:
        raise ValueError("max_per_retailer must be positive")
    scope_categories = frozenset(EXPANDED_CATEGORIES if expanded else CORE_CATEGORIES)
    if allowed_categories is not None:
        allowed_categories = frozenset(allowed_categories)
        if not allowed_categories or allowed_categories - scope_categories:
            raise ValueError("choose a nonempty subset of the configured scope categories")
    source_map = {source["retailer_id"]: source for source in sources}
    with sqlite3.connect(base_db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        existing = {identity(row[0]) for row in db.execute("SELECT product_url FROM listings")}
    grouped, rejected, seen = defaultdict(list), [], set()
    for row in seeds:
        retailer, url = row.get("retailer_id"), row.get("target_url", "")
        source = source_map.get(retailer)
        reason = "unconfigured retailer" if source is None else gate_error(source)
        if source and source["source_type"] != "retailer":
            reason = "not a retailer source"
        try:
            if not reason:
                require_allowed_url(url, source)
        except ValueError as exc:
            reason = str(exc)
        if reason:
            rejected.append(dict(retailer_id=retailer, target_url=url, reason=reason))
            continue
        key = identity(url)
        if key not in existing and key not in seen:
            grouped[retailer].append(row)
            seen.add(key)
    if not grouped:
        raise ValueError("no new, enabled-retailer seeds; no staging database created")
    output_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(base_db.resolve().as_uri() + "?mode=ro", uri=True) as original, sqlite3.connect(output_db) as staged:
        original.backup(staged)
        for retailer in sorted(grouped):
            source = source_map[retailer]
            staged.execute(
                "INSERT OR IGNORE INTO retailers (retailer_id,name,source_url,source_type,access_checked_at) VALUES (?,?,?,?,?)",
                (retailer, source["name"], source["source_url"], source["source_type"], source.get("access_checked_at")),
            )
        staged.commit()
    started, run_id = utc_now(), uuid4().hex

    def collect_retailer(retailer):
        source = source_map[retailer]
        delay, next_request = max(3.05, 60.0 / source["allowed_requests_per_minute"]), 0.0
        outcomes = []
        known = set(existing)
        with sqlite3.connect(output_db, timeout=30) as db, requests.Session() as session:
            db.execute("PRAGMA foreign_keys=ON")
            for seed in grouped[retailer][:max_per_retailer]:
                url, target, raw_path, stop = seed["target_url"], seed["target_url"], None, False
                outcome = dict(retailer_id=retailer, target_url=url)
                try:
                    for _ in range(5):
                        require_allowed_url(target, source)
                        time.sleep(max(0, next_request - time.monotonic()))
                        next_request = time.monotonic() + delay
                        response = session.get(target, headers=HEADERS, timeout=(5, 20), allow_redirects=False)
                        observed = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
                        directory = raw_dir / retailer / observed[:10]
                        directory.mkdir(parents=True, exist_ok=True)
                        raw_path = directory / (observed[11:19].replace(":", "") + "_" + uuid4().hex + ".html")
                        with raw_path.open("xb") as file:
                            file.write(response.content)
                        with raw_path.with_suffix(".json").open("x", encoding="utf-8") as file:
                            json.dump(dict(requested_url=url, response_url=target, status_code=response.status_code,
                                           collected_at_utc=observed, sha256=sha256(response.content).hexdigest(),
                                           discovery_evidence=seed), file, ensure_ascii=False)
                        outcome.update(raw_path=str(raw_path), observed_at_utc=observed)
                        stop = response.status_code in (403, 429)
                        response.raise_for_status()
                        if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                            target = urljoin(target, response.headers["Location"])
                            continue
                        if response.status_code != 200:
                            raise ValueError(f"unexpected HTTP {response.status_code}")
                        break
                    else:
                        raise ValueError("too many redirects")
                    if identity(target) in known:
                        outcome.update(status="already_known_redirect", resolved_url=target)
                        outcomes.append(outcome)
                        continue
                    product = parse_seed_product(response.content, target)
                    scoped = prepare_listing(dict(listing_id="seed", source_type="retailer", **product), expanded=expanded)
                    if scoped["scope_status"] != "in_scope":
                        outcome.update(status="scope_excluded", scope_reason=scoped["scope_reason"], raw_title=product["raw_title"])
                        outcomes.append(outcome)
                        continue
                    if allowed_categories is not None and scoped["prepared_category"] not in allowed_categories:
                        outcome.update(status="scope_excluded", scope_reason="category_not_selected",
                                       prepared_category=scoped["prepared_category"], raw_title=product["raw_title"])
                        outcomes.append(outcome)
                        continue
                    listing_id = "seed_" + sha256(f"{retailer}:{identity(target)}".encode()).hexdigest()[:20]
                    observation_id = sha256(f"{listing_id}:{observed}".encode()).hexdigest()[:24]
                    with db:
                        db.execute("INSERT INTO listings (listing_id,retailer_id,source_product_id,product_url,raw_title,raw_brand,raw_model,raw_category,first_seen_at_utc,last_seen_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                   (listing_id, retailer, listing_id, target, product["raw_title"], product["raw_brand"], product["raw_model"], product["raw_category"], observed, observed))
                        db.execute("INSERT INTO price_observations (observation_id,listing_id,observed_at_utc,price_mad_cents,availability_status,source_url,raw_path,collected_at_utc,parser_version) VALUES (?,?,?,?,?,?,?,?,?)",
                                   (observation_id, listing_id, observed, product["price_mad_cents"], product["availability_status"], target, str(raw_path), observed, PARSER_VERSION))
                    known.add(identity(target))
                    outcome.update(status="accepted", listing_id=listing_id, resolved_url=target,
                                   availability_status=product["availability_status"])
                except (requests.RequestException, ValueError) as exc:
                    outcome.update(status="collection_failed", error=f"{type(exc).__name__}: {exc}")
                outcome["raw_path"] = str(raw_path) if raw_path else None
                outcomes.append(outcome)
                if stop:
                    break
                if len(outcomes) % 25 == 0:
                    print(f"{retailer}: checked {len(outcomes)}, accepted {sum(item['status']=='accepted' for item in outcomes)}", flush=True)
            counts = dict(Counter(item["status"] for item in outcomes))
            status = "partial" if counts.get("collection_failed") else "success" if counts.get("accepted") else "no_new_listings"
            result = dict(retailer_id=retailer, status=status, counts=counts, discovered_seeds=len(grouped[retailer]),
                          stopped_on_access_response=stop if outcomes else False, outcomes=outcomes)
            with db:
                db.execute("INSERT INTO collection_runs VALUES (?,?,?,?,?,?)", (run_id + "_" + retailer, retailer, started, utc_now(), status, json.dumps(result, ensure_ascii=False)))
            print(f"{retailer}: {counts}", flush=True)
            return result

    with ThreadPoolExecutor(max_workers=max(1, len(grouped))) as pool:
        reports = list(pool.map(collect_retailer, sorted(grouped)))
    report = dict(started_at_utc=started, finished_at_utc=utc_now(), source_db=str(base_db),
                  output_db=str(output_db), canonical_assignments_created=0, historical_outcomes_created=0,
                  allowed_categories=sorted(allowed_categories) if allowed_categories is not None else None,
                  expanded_scope=bool(expanded), rejected_seeds=rejected, retailers=reports)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog.sqlite"))
    parser.add_argument("--output-db", type=Path, required=True)
    parser.add_argument("--seeds", type=Path, nargs="+", required=True)
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--report", type=Path, default=Path("data/processed/discovery/collection_report.json"))
    parser.add_argument("--max-per-retailer", type=int, default=150)
    parser.add_argument("--categories", nargs="+", choices=EXPANDED_CATEGORIES,
                        help="restrict parsed product categories; seed category hints never override product evidence")
    parser.add_argument("--expanded", action="store_true",
                        help="allow all supported électroménager categories from EXPANDED_CATEGORIES")
    args = parser.parse_args(argv)
    seeds = []
    for path in args.seeds:
        with path.open(encoding="utf-8", newline="") as file:
            seeds.extend(csv.DictReader(file))
    report = collect_seeds(args.db, args.output_db, seeds, load_sources(args.config), args.raw_dir,
                           args.report, args.max_per_retailer, args.categories, expanded=args.expanded)
    print(args.report)
    accepted = sum(row["counts"].get("accepted", 0) for row in report["retailers"])
    return 0 if accepted and all(row["status"] == "success" for row in report["retailers"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
