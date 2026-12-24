"""Offline, provenance-linked discovery; comparator data never becomes an offer.

Only explicit destinations are resolved. Opaque redirects remain unresolved.
Source gates are reused unchanged; no module in this file makes requests.
"""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from appliance_compare.collection import gate_error, load_sources

RULE_VERSION = "offline_discovery_v1"
PROVENANCE_FIELDS = ("discovery_listing_id", "comparator_listing_id", "comparator_url",
                     "evidence_source_url", "evidence_raw_path", "evidence_sha256",
                     "evidence_observation_id", "evidence_observed_at_utc", "evidence_collected_at_utc")
LEAD_FIELDS = (*PROVENANCE_FIELDS, "retailer_id", "target_url", "target_host", "gate_status",
               "gate_reason", "fetch_eligible", "already_in_catalog", "brand_hint", "model_hint",
               "hint_method", "overlap_listing_ids", "overlap_retailer_ids", "priority",
               "extraction_methods", "link_evidence_json")
HINT_FIELDS = (*PROVENANCE_FIELDS, "name_hint", "brand_hint", "model_hint", "hint_method",
               "overlap_listing_ids", "overlap_retailer_ids", "priority")
SEED_FIELDS = (*PROVENANCE_FIELDS, "retailer_id", "target_url", "target_host", "gate_status",
               "gate_reason", "fetch_eligible", "appliance_scope_hint", "priority",
               "brand_hint", "model_hint", "hint_method", "overlap_listing_ids", "overlap_retailer_ids",
               "extraction_methods", "link_evidence_json", "evidence_json")
SOCIAL_HOSTS = {"wa.me", "facebook.com", "x.com", "twitter.com", "t.me", "instagram.com",
                "youtube.com", "linkedin.com", "pinterest.com"}
WRAPPER_KEYS = {"url", "u", "target", "dest", "destination", "redirect", "redirect_url", "redirect_uri", "to"}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _key(value):
    value = unicodedata.normalize("NFKD", value or "").casefold()
    return "".join(c for c in value if c.isalnum() and not unicodedata.combining(c))


def _host(url):
    try:
        host = urlsplit(url).hostname or ""
        return host.lower().removeprefix("www.")
    except ValueError:
        return ""


def canonical_url(url: str) -> str:
    """Normalize identity, not destination: never infer a path or follow a URL."""
    try:
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return ""
        port = parts.port
        if port not in {None, 80 if parts.scheme.lower() == "http" else 443}:
            return ""
        host = _host(url).encode("idna").decode("ascii")
        # Tracking parameters and fragments do not identify a different product.
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        action_keys = {"addtocart", "removefromcart", "removeitem", "addtowishlist", "wishlistaction",
                       "addtocompare", "compare", "action", "wcajax", "ajax", "token", "quickview", "quantity"}
        if any(_key(k) in action_keys or (k.lower() == "controller" and v.lower() != "product") for k, v in pairs):
            return ""
        query = [(k, v) for k, v in pairs
                 if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"}]
        return urlunsplit((parts.scheme.lower(), host, parts.path.rstrip("/") or "/", urlencode(sorted(query)), ""))
    except (ValueError, UnicodeError):
        return ""


def _source_for(url, sources):
    # Exact host equality (plus www alias) deliberately excludes arbitrary subdomains.
    return next((s for s in sources if _host(url) == _host(s["source_url"])), None)


def _gate(url, sources):
    source = _source_for(url, sources)
    if source is None:
        return dict(retailer_id="", gate_status="unconfigured", gate_reason="target host not configured", fetch_eligible=0)
    error = gate_error(source)
    if source["source_type"] != "retailer":
        reason = "source_type=" + source["source_type"]
    else:
        reason = error or ""
    return dict(retailer_id=source["retailer_id"], gate_status="eligible" if not reason else "blocked",
                gate_reason=reason, fetch_eligible=int(not reason))


def _is_product(url):
    parts = urlsplit(url)
    path = parts.path
    identity_keys = {"variant", "id_product", "id_product_attribute", "product_id", "p", "lang", "currency", "controller"}
    if any(k.lower() not in identity_keys and not k.lower().startswith("attribute_")
           for k, _ in parse_qsl(parts.query)):
        return False
    if re.fullmatch(r"/(?:products|produit|product)/[^/]+/?", path, re.I):
        return not re.search(r"\.(?:jpg|jpeg|png|gif|webp|pdf|js|css|json)$", path, re.I)
    return bool(re.fullmatch(r"/(?:[^/]+/)*\d+-[^/]+\.html", path, re.I))


def _is_nonproduct(url):
    path = urlsplit(url).path.rstrip("/")
    return (not path or _host(url) in SOCIAL_HOSTS or
            bool(re.search(r"/(?:collections?|categories?|category|product-category|pages|contact|about|login|cart|checkout|search)(?:/|$)", path, re.I)) or
            bool(re.search(r"\.(?:jpg|jpeg|png|svg|gif|webp|pdf|js|css|ico|xml|json)$", path, re.I)))


def _resolve_explicit(value, base_url):
    """Unwrap only literal URL query values, including those inside data-go."""
    current = urljoin(base_url, value.strip())
    chain = [value]
    for _ in range(5):
        try:
            candidates = [v for k, v in parse_qsl(urlsplit(current).query)
                          if k.lower() in WRAPPER_KEYS and v.startswith(("http://", "https://", "//"))]
        except ValueError:
            return "", chain
        if len(set(candidates)) != 1:
            break
        next_url = urljoin(current, candidates[0])
        if next_url == current:
            break
        current = next_url
        chain.append(current)
    return canonical_url(current), chain


def _json_nodes(value, path="$"):
    if isinstance(value, dict):
        yield value, path
        for key, child in value.items():
            yield from _json_nodes(child, path + "." + key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _json_nodes(child, f"{path}[{index}]")


def extract_comparator(content: bytes, comparator_url: str) -> dict:
    """Inspect retained HTML; return hints, explicit targets and opaque redirects."""
    soup = BeautifulSoup(content, "html.parser")
    products, structured_links, history = [], [], []
    for index, script in enumerate(soup.find_all("script")):
        if script.get("type") not in {"application/ld+json", "application/json"}:
            continue
        try:
            payload = json.loads(script.get_text())
        except (ValueError, TypeError):
            continue
        for node, path in _json_nodes(payload):
            kind = node.get("@type", [])
            types = kind if isinstance(kind, list) else [kind]
            if "Product" in types:
                products.append(node)
                for offer, offer_path in _json_nodes(node.get("offers", {}), path + ".offers"):
                    if isinstance(offer.get("url"), str):
                        structured_links.append((offer["url"], f"jsonld:{index}:{offer_path}.url"))
            for key, value in node.items():
                if _key(key) in {"pricehistory", "historicalprices", "history"} and isinstance(value, list) and value:
                    if any(isinstance(v, dict) and any("date" in k.lower() or "time" in k.lower() for k in v)
                           and any("price" in k.lower() for k in v) for v in value):
                        history.append(dict(script_index=index, json_path=path + "." + key, payload=value))
    hints = []
    for product in products:
        brand = product.get("brand")
        brand = _text(brand.get("name")) if isinstance(brand, dict) else _text(brand)
        name = _text(product.get("name"))
        model = _text(product.get("model")) or _text(product.get("sku")) or _text(product.get("mpn"))
        method = "jsonld_model_sku_mpn"
        if not model and name and brand and name.casefold().startswith(brand.casefold() + " "):
            model, method = name[len(brand):].strip(), "jsonld_name_minus_brand_hint"
        hints.append(dict(name_hint=name, brand_hint=brand, model_hint=model, hint_method=method))
    if not hints:
        h1 = soup.find("h1")
        if h1:
            hints.append(dict(name_hint=h1.get_text(" ", strip=True), brand_hint="", model_hint="", hint_method="html_h1_only"))
    targets, unresolved = [], []
    links = [(value, method, None) for value, method in structured_links]
    for element in soup.select("a[href], [data-go], [data-url], [data-href]"):
        if element.find_parent(["header", "footer", "nav"]) or element.find_parent(class_=re.compile(r"share", re.I)):
            continue
        for attr in ("href", "data-url", "data-href", "data-go"):
            value = element.get(attr)
            if not isinstance(value, str) or not value.strip() or value.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            method = "html_" + attr
            if attr == "data-go":
                try:
                    value = base64.b64decode(value + "=" * (-len(value) % 4), validate=True).decode("utf-8")
                    method += "_base64"
                except (ValueError, UnicodeError):
                    continue
            links.append((value, method, element))
    for value, method, element in links:
        target, chain = _resolve_explicit(value, comparator_url)
        if not target:
            continue
        if _host(target) == _host(comparator_url):
            if urlsplit(target).path.startswith(("/go/", "/redirect", "/out/")):
                offer = element.find_parent(class_="offer") if element else None
                store = offer.select_one(".store") if offer else None
                desc = offer.select_one(".desc") if offer else None
                icon = store.find("img") if store else None
                icon_host = Path(urlsplit(icon.get("src", "")).path).stem if icon else ""
                unresolved.append(dict(wrapper_url=target, extraction_method=method,
                                       encoded_value=element.get("data-go", "") if element else "",
                                       store_name_hint=store.get_text(" ", strip=True) if store else "",
                                       store_host_hint=icon_host,
                                       description_hint=desc.get_text(" ", strip=True) if desc else ""))
            continue
        if _is_nonproduct(target):
            continue
        # An offer context or recognized product path is necessary; arbitrary external anchors are not product evidence.
        offer_context = element is None or bool(element.find_parent(class_=re.compile("offer", re.I)))
        if not offer_context and not _is_product(target):
            continue
        targets.append(dict(target_url=target, extraction_method=method, literal_value=value, resolution_chain=chain))
    return dict(hints=hints, targets=targets, unresolved=unresolved, history_payloads=history,
                structure=dict(jsonld_product_count=len(products), offer_row_count=len(soup.select("li.offer")),
                               data_go_count=len(soup.select("[data-go]"))))


def _provenance(listing, observation, digest):
    comparator = listing["retailer_id"] == "leprix"
    return dict(discovery_listing_id=listing["listing_id"], comparator_listing_id=listing["listing_id"] if comparator else "",
                comparator_url=listing["product_url"] if comparator else "", evidence_source_url=observation["source_url"],
                evidence_raw_path=observation["raw_path"], evidence_sha256=digest,
                evidence_observation_id=observation["observation_id"], evidence_observed_at_utc=observation["observed_at_utc"],
                evidence_collected_at_utc=observation["collected_at_utc"])


def _latest_evidence(listing, observations, root, skips):
    for observation in observations:
        reason = ""
        raw_path = observation["raw_path"]
        path = (root / raw_path).resolve() if raw_path else None
        if observation["availability_status"] == "collection_failed":
            reason = "collection_failed"
        elif path is None or not path.is_relative_to(root):
            reason = "missing_or_outside_project_raw_path"
        elif not path.is_file():
            reason = "raw_file_missing"
        if not reason:
            content = path.read_bytes()
            digest = sha256(content).hexdigest()
            sidecar = path.with_suffix(".json")
            if sidecar.exists():
                try:
                    meta = json.loads(sidecar.read_text(encoding="utf-8"))
                    if meta.get("status_code", 200) != 200 or meta.get("sha256", digest) != digest:
                        reason = "sidecar_status_or_sha256_mismatch"
                except (ValueError, OSError):
                    reason = "invalid_sidecar"
            if not reason and not re.search(br"<(?:html|h1|script)\b", content, re.I):
                reason = "not_html"
            if not reason:
                soup = BeautifulSoup(content, "html.parser")
                if not soup.find("h1") and not soup.select_one('script[type="application/ld+json"]'):
                    reason = "no_product_markup"
            if not reason:
                return content, _provenance(listing, observation, digest)
        skips.append(dict(listing_id=listing["listing_id"], observation_id=observation["observation_id"], raw_path=raw_path or "", reason=reason))
    return None


def _overlap(hint, references):
    matches = references.get(_key(hint["model_hint"]), []) if hint["model_hint"] else []
    matches = [r for r in matches if not hint["brand_hint"] or not r.get("normalized_brand") or _key(r["normalized_brand"]) == _key(hint["brand_hint"])]
    return dict(overlap_listing_ids="|".join(sorted({r["listing_id"] for r in matches})),
                overlap_retailer_ids="|".join(sorted({r["retailer_id"] for r in matches})),
                priority="overlap_reference" if matches else "unmatched_hint")


def _seed_overlap(target, references):
    path = unquote(urlsplit(target).path).casefold()
    matches, matched_references = [], []
    for reference, rows in references.items():
        # Separators may differ, but a reference must end at an identifier boundary.
        pattern = r"(?<![a-z0-9])" + r"[-_. ]*".join(re.escape(c) for c in reference) + r"(?![a-z0-9])"
        if re.search(pattern, path):
            matches.extend(rows)
            matched_references.append(reference)
    return dict(model_hint="|".join(sorted(matched_references)),
                brand_hint="|".join(sorted({r.get("normalized_brand", "") for r in matches} - {""})),
                hint_method="catalog_reference_in_url_hint" if matches else "",
                overlap_listing_ids="|".join(sorted({r["listing_id"] for r in matches})),
                overlap_retailer_ids="|".join(sorted({r["retailer_id"] for r in matches})))


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def discover_catalog(db_path: Path, config_path: Path, output_dir: Path, *, project_root: Path,
                     prepared_path: Path | None = None) -> dict:
    """Export reproducible discovery evidence without modifying the input catalog."""
    root, db_path = Path(project_root).resolve(), Path(db_path).resolve()
    sources = load_sources(Path(config_path))
    before = sha256(db_path.read_bytes()).hexdigest()
    with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        listings = [dict(r) for r in db.execute("SELECT l.*,r.source_type FROM listings l JOIN retailers r USING(retailer_id) ORDER BY listing_id")]
        observations = defaultdict(list)
        for row in db.execute("SELECT * FROM price_observations ORDER BY observed_at_utc DESC,collected_at_utc DESC,observation_id DESC"):
            observations[row["listing_id"]].append(dict(row))
    existing = {canonical_url(l["product_url"]) for l in listings}
    by_id = {l["listing_id"]: l for l in listings}
    references = defaultdict(list)
    if prepared_path and Path(prepared_path).exists():
        with Path(prepared_path).open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                actual = by_id.get(row["listing_id"])
                if actual and row.get("scope_status") == "in_scope" and row.get("prepared_reference") and row.get("product_url") == actual["product_url"] and row.get("raw_title") == (actual["raw_title"] or ""):
                    source = next((s for s in sources if s["retailer_id"] == actual["retailer_id"]), None)
                    if source and source["source_type"] == "retailer" and gate_error(source) is None:
                        references[_key(row["prepared_reference"])].append(row)
    hints, leads, skips, manifest, unresolved, histories = [], [], [], [], [], []
    seed_groups = {}
    structure = Counter()
    for listing in listings:
        if listing["retailer_id"] != "leprix" and listing["source_type"] != "retailer":
            continue
        evidence = _latest_evidence(listing, observations[listing["listing_id"]], root, skips)
        if evidence is None:
            continue
        content, provenance = evidence
        manifest.append(provenance)
        if listing["retailer_id"] == "leprix":
            parsed = extract_comparator(content, listing["product_url"])
            structure.update(parsed["structure"])
            page_hints = [{**provenance, **h, **_overlap(h, references)} for h in parsed["hints"]]
            hints.extend(page_hints)
            best_hint = min(page_hints, key=lambda h: h["priority"] != "overlap_reference") if page_hints else {}
            grouped = defaultdict(list)
            for target in parsed["targets"]:
                grouped[target["target_url"]].append(target)
            for target, links in sorted(grouped.items()):
                leads.append({**provenance, **_gate(target, sources), "target_url": target, "target_host": _host(target),
                              "already_in_catalog": int(target in existing),
                              **{k: best_hint.get(k, "") for k in ("brand_hint", "model_hint", "hint_method", "overlap_listing_ids", "overlap_retailer_ids", "priority")},
                              "extraction_methods": "|".join(sorted({l["extraction_method"] for l in links})),
                              "link_evidence_json": json.dumps(links, ensure_ascii=False, sort_keys=True)})
            opaque = defaultdict(list)
            for item in parsed["unresolved"]:
                opaque[item["wrapper_url"]].append(item)
            for wrapper, items in sorted(opaque.items()):
                item = next((i for i in items if i["store_host_hint"]), items[0])
                hinted_gate = _gate("https://" + item["store_host_hint"], sources) if item["store_host_hint"] else _gate("", sources)
                unresolved.append({**provenance, **hinted_gate, "fetch_eligible": 0, "wrapper_url": wrapper,
                                   "resolution_status": "opaque_redirect_no_explicit_destination", "store_name_hint": item["store_name_hint"],
                                   "store_host_hint": item["store_host_hint"], "description_hint": item["description_hint"],
                                   "link_evidence_json": json.dumps(items, ensure_ascii=False, sort_keys=True)})
            histories.extend({**provenance, **item} for item in parsed["history_payloads"])
        else:
            soup = BeautifulSoup(content, "html.parser")
            for anchor in soup.select("a[href]"):
                href = anchor["href"]
                if not isinstance(href, str) or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue
                target = canonical_url(urljoin(listing["product_url"], href))
                if not target or target in existing or _host(target) != _host(listing["product_url"]) or not _is_product(target):
                    continue
                gate = _gate(target, sources)
                if gate["retailer_id"] != listing["retailer_id"]:
                    continue
                key = (listing["retailer_id"], target)
                if key not in seed_groups:
                    seed_groups[key] = dict(gate=gate, evidence=[], links=[])
                group = seed_groups[key]
                if provenance not in group["evidence"]:
                    group["evidence"].append(provenance)
                group["links"].append(dict(discovery_listing_id=listing["listing_id"], href=href,
                                           anchor_text_hint=anchor.get_text(" ", strip=True), extraction_method="retailer_html_href"))
    seeds = []
    for (retailer, target), group in sorted(seed_groups.items()):
        scope_hint = bool(re.search(r"refrigerat|congelat|frigo|lave[-_ ]?linge|machine[-_ ]?a[-_ ]?laver|lave[-_ ]?vaisselle|\bfour", urlsplit(target).path, re.I))
        scope_hint = scope_hint and not bool(re.search(r"micro[-_ ]?ondes|accessoire|filtre|(?:^|/|[-_])(?:pack|bundle)(?:/|[-_])", urlsplit(target).path, re.I))
        overlap = _seed_overlap(target, references)
        seeds.append({**group["evidence"][0], **group["gate"], "target_url": target, "target_host": _host(target),
                      **overlap, "appliance_scope_hint": int(scope_hint),
                      "priority": "overlap_reference_url_hint" if scope_hint and overlap["model_hint"] else "target_category_url_hint" if scope_hint else "scope_unverified",
                      "extraction_methods": "retailer_html_href", "link_evidence_json": json.dumps(group["links"], ensure_ascii=False, sort_keys=True),
                      "evidence_json": json.dumps(group["evidence"], ensure_ascii=False, sort_keys=True)})
    hints.sort(key=lambda r: (r["priority"] != "overlap_reference", r["comparator_listing_id"], r["model_hint"]))
    leads.sort(key=lambda r: (not r["fetch_eligible"], r["priority"] != "overlap_reference", r["already_in_catalog"], r["comparator_listing_id"], r["target_url"]))
    seeds.sort(key=lambda r: (not r["fetch_eligible"], r["priority"] != "overlap_reference_url_hint", not r["appliance_scope_hint"], r["retailer_id"], r["target_url"]))
    after = sha256(db_path.read_bytes()).hexdigest()
    if before != after:
        raise RuntimeError("Input catalog changed during discovery; outputs were not written")
    summary = dict(rule_version=RULE_VERSION, catalog_sha256_before=before, catalog_sha256_after=after, catalog_unchanged=True,
                   input_catalog=str(db_path.relative_to(root)) if db_path.is_relative_to(root) else str(db_path),
                   config_sha256=sha256(Path(config_path).read_bytes()).hexdigest(),
                   prepared_input_sha256=sha256(Path(prepared_path).read_bytes()).hexdigest() if prepared_path and Path(prepared_path).exists() else None,
                   listing_count=len(listings), comparator_listings=sum(l["retailer_id"] == "leprix" for l in listings),
                   selected_comparator_pages=sum(bool(p["comparator_listing_id"]) for p in manifest),
                   selected_retailer_pages=sum(not p["comparator_listing_id"] for p in manifest), skipped_evidence_records=len(skips),
                   retailer_leads=len(leads), model_hints=len(hints), overlap_model_hints=sum(h["priority"] == "overlap_reference" for h in hints),
                   unresolved_redirects=len(unresolved), history_payloads=len(histories), markup_structure=dict(structure),
                   lead_counts_by_source_gate=dict(Counter((r["retailer_id"] or r["target_host"]) + ":" + r["gate_status"] for r in leads)),
                   unresolved_store_hints_by_source_gate=dict(Counter((r["retailer_id"] or r["store_host_hint"] or "unknown") + ":" + r["gate_status"] for r in unresolved)),
                   retailer_page_seed_counts_by_source_gate=dict(Counter(r["retailer_id"] + ":" + r["gate_status"] for r in seeds)),
                   retailer_page_seed_target_category_hints=sum(r["appliance_scope_hint"] for r in seeds),
                   retailer_page_seed_overlap_reference_hints=sum(r["priority"] == "overlap_reference_url_hint" for r in seeds),
                   limits=["Offline only: no target requests, redirects, access tests or permission changes.",
                           "Comparator hints and store icons are not validated retailer offers, model matches, prices, availability or physical-store stock.",
                           "Opaque /go identifiers do not encode retailer destinations; they cannot become fetch seeds without explicit retained destination evidence.",
                           "Only latest usable retained HTML per catalog listing is inspected; older evidence is fallback only for missing, failed or malformed latest evidence.",
                           "Retailer-page seeds are new same-host explicit product paths with product-identity query parameters only; cart/action links are excluded. Anchor text and category URL hints are unvalidated, not new catalog products.",
                           "Overlap priority uses normalized model/reference hints in unchanged in-scope preparation rows, or reference-boundary matches in seed URL paths; neither assigns canonical products.",
                           "History payloads, if any, are evidence only and are not integrated or approved for reuse."])
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    _write_csv(output / "retailer_leads.csv", LEAD_FIELDS, leads)
    _write_csv(output / "model_hints.csv", HINT_FIELDS, hints)
    _write_csv(output / "retailer_page_seeds.csv", SEED_FIELDS, seeds)
    _write_csv(output / "evidence_manifest.csv", PROVENANCE_FIELDS, manifest)
    _write_csv(output / "evidence_skips.csv", ("listing_id", "observation_id", "raw_path", "reason"), skips)
    _write_csv(output / "unresolved_redirects.csv", (*PROVENANCE_FIELDS, "retailer_id", "gate_status", "gate_reason", "fetch_eligible", "wrapper_url", "resolution_status", "store_name_hint", "store_host_hint", "description_hint", "link_evidence_json"), unresolved)
    (output / "history_payloads.json").write_text(json.dumps(histories, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary
