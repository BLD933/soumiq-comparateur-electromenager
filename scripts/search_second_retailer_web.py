"""Search exact-model targets for retailer product-page leads via agent-reach/Exa.

This is a discovery step only. It does not treat search snippets as offers,
make canonical assignments, or modify SQLite. Raw Exa responses are cached
outside the repository under ``~/.agent-reach``; derived lead CSVs are written
to a new repository output directory.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.collection import gate_error, load_sources
from appliance_compare.normalize import normalize_reference, normalize_text

RULE_VERSION = "second_retailer_web_search_v1"
OFFER_SOURCE_TYPES = frozenset({"retailer", "marketplace"})
URL_RE = re.compile(r"https?://[^\s<>\"']+")

LEAD_FIELDS = (
    "anchor_listing_id",
    "anchor_retailer_id",
    "anchor_product_url",
    "normalized_brand",
    "normalized_category",
    "full_normalized_reference",
    "anchor_raw_model",
    "anchor_raw_title",
    "search_query",
    "result_rank",
    "result_title",
    "candidate_url",
    "candidate_host",
    "candidate_retailer_id",
    "candidate_retailer_name",
    "candidate_source_type",
    "candidate_gate_status",
    "candidate_gate_reason",
    "candidate_url_status",
    "model_match_signal",
    "current_catalog_known",
    "search_cache_file",
    "search_result_sha256",
    "lead_status",
)

REJECT_FIELDS = (
    "anchor_listing_id",
    "search_query",
    "result_rank",
    "result_title",
    "candidate_url",
    "candidate_host",
    "reason",
    "search_cache_file",
    "search_result_sha256",
)

SEED_FIELDS = (
    "retailer_id",
    "target_url",
    "target_listing_id",
    "discovery_query",
    "discovery_result_rank",
    "discovery_result_title",
    "candidate_source_url",
    "candidate_source_type",
    "discovery_provenance",
)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def stable_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def url_status(url: str) -> tuple[str, str]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return "invalid_url", ""
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return "insecure_or_invalid_url", host(url)
    if parts.port not in (None, 443):
        return "nonstandard_port", host(url)
    if parts.query or parts.fragment:
        return "query_or_fragment_url", host(url)
    return "query_free_https", host(url)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def write_csv(path: Path, fields: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def reference_variants(row: dict[str, str]) -> set[str]:
    brand = normalize_reference(row.get("normalized_brand"))
    values = {
        normalize_reference(row.get("anchor_raw_model")),
        normalize_reference(row.get("full_normalized_reference")),
    }
    values.discard(None)
    if brand:
        values.update(
            value[len(brand):]
            for value in tuple(values)
            if value.startswith(brand) and len(value) > len(brand) + 2
        )
    return {value for value in values if value and len(value) >= 4}


def result_title(text: str, url: str) -> str:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if url in line:
            for previous in reversed(lines[max(0, index - 4):index]):
                if previous.strip().lower().startswith("title:"):
                    return previous.split(":", 1)[1].strip()
            break
    return ""


def extract_results(payload: dict) -> list[dict[str, str]]:
    texts = [
        block.get("text", "")
        for block in payload.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    text = "\n".join(texts)
    results = []
    seen = set()
    for raw_url in URL_RE.findall(text):
        url = raw_url.rstrip(".,;:)]}>\u201d\u2019")
        if url in seen:
            continue
        seen.add(url)
        results.append({"url": url, "title": result_title(text, url)})
    return results


def search_one(row: dict[str, str], cache_dir: Path, results_per_query: int, refresh: bool) -> dict:
    query = " ".join(
        value for value in (
            row.get("normalized_brand", "").strip(),
            row.get("anchor_raw_model", "").strip(),
            row.get("normalized_category", "").replace("_", " ").strip(),
            "Maroc retailer prix",
        ) if value
    )
    cache_path = cache_dir / f"{stable_id(row['anchor_listing_id'])}.json"
    if cache_path.exists() and not refresh:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        payload["cache_hit"] = True
        return payload

    args = json.dumps({"query": query, "numResults": results_per_query}, ensure_ascii=False)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    command = [
        "mcporter", "call", "exa.web_search_exa", "--args", args,
        "--output", "json", "--timeout", "60000",
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
        raw = completed.stdout.encode("utf-8")
        result_hash = sha256_bytes(raw)
        if completed.returncode != 0:
            payload = {
                "anchor_listing_id": row["anchor_listing_id"],
                "query": query,
                "started_at_utc": started,
                "status": "search_failed",
                "returncode": completed.returncode,
                "stderr": completed.stderr[-2000:],
                "results": [],
                "result_sha256": result_hash,
            }
        else:
            try:
                response = json.loads(completed.stdout)
                results = extract_results(response)
                payload = {
                    "anchor_listing_id": row["anchor_listing_id"],
                    "query": query,
                    "started_at_utc": started,
                    "status": "ok",
                    "returncode": completed.returncode,
                    "results": results,
                    "result_sha256": result_hash,
                }
            except json.JSONDecodeError as exc:
                payload = {
                    "anchor_listing_id": row["anchor_listing_id"],
                    "query": query,
                    "started_at_utc": started,
                    "status": "search_invalid_json",
                    "returncode": completed.returncode,
                    "stderr": str(exc),
                    "results": [],
                    "result_sha256": result_hash,
                }
    except (OSError, subprocess.TimeoutExpired) as exc:
        payload = {
            "anchor_listing_id": row["anchor_listing_id"],
            "query": query,
            "started_at_utc": started,
            "status": "search_failed",
            "returncode": None,
            "stderr": f"{type(exc).__name__}: {exc}",
            "results": [],
            "result_sha256": "",
        }

    payload["cache_hit"] = False
    temporary = cache_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(cache_path)
    return payload


def build_leads(
    queue_path: Path,
    config_path: Path,
    output_dir: Path,
    cache_dir: Path,
    workers: int,
    results_per_query: int,
    max_targets: int | None,
    refresh: bool,
) -> dict:
    if output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {output_dir}")
    rows = read_csv(queue_path)
    by_target: dict[str, dict[str, str]] = {}
    for row in rows:
        by_target.setdefault(row["anchor_listing_id"], row)
    targets = list(by_target.values())
    targets.sort(key=lambda row: int(row.get("target_rank") or 0))
    if max_targets is not None:
        targets = targets[:max_targets]
    if not targets:
        raise ValueError("queue contains no target rows")

    sources = load_sources(config_path)
    source_by_host = {}
    source_by_id = {}
    for source in sources:
        source_by_host[host(source["source_url"])] = source
        source_by_id[source["retailer_id"]] = source
    known_urls = {
        row.get("candidate_url", "")
        for row in rows
        if row.get("candidate_url")
    }
    known_urls.update(row.get("anchor_product_url", "") for row in rows)

    cache_dir.mkdir(parents=True, exist_ok=True)
    payloads: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(search_one, row, cache_dir, results_per_query, refresh): row["anchor_listing_id"]
            for row in targets
        }
        for future in as_completed(futures):
            listing_id = futures[future]
            payloads[listing_id] = future.result()

    leads: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    query_status = Counter()
    for row in targets:
        payload = payloads[row["anchor_listing_id"]]
        query_status[payload.get("status", "unknown")] += 1
        result_hash = payload.get("result_sha256", "")
        cache_path = str(cache_dir / f"{stable_id(row['anchor_listing_id'])}.json")
        variants = reference_variants(row)
        anchor_host = host(row.get("anchor_product_url", ""))
        seen_urls = set()
        for rank, item in enumerate(payload.get("results", []), start=1):
            candidate_url = item.get("url", "")
            status, candidate_host = url_status(candidate_url)
            if candidate_url in seen_urls:
                continue
            seen_urls.add(candidate_url)
            if status != "query_free_https":
                rejected.append({
                    "anchor_listing_id": row["anchor_listing_id"],
                    "search_query": payload.get("query", ""),
                    "result_rank": str(rank),
                    "result_title": item.get("title", ""),
                    "candidate_url": candidate_url,
                    "candidate_host": candidate_host,
                    "reason": status,
                    "search_cache_file": cache_path,
                    "search_result_sha256": result_hash,
                })
                continue
            if not candidate_host or candidate_host == anchor_host:
                continue
            normalized_candidate = normalize_reference(
                f"{candidate_url} {item.get('title', '')}"
            ) or ""
            matched_variant = next((variant for variant in variants if variant in normalized_candidate), "")
            if not matched_variant:
                continue
            source = source_by_host.get(candidate_host)
            if source is None:
                candidate_id = ""
                candidate_name = ""
                source_type = "unknown"
                gate_status = "unconfigured"
                gate_reason = "candidate host is not configured"
                lead_status = "new_retailer_lead_needs_source_configuration"
            else:
                candidate_id = source["retailer_id"]
                candidate_name = source["name"]
                source_type = source["source_type"]
                gate_reason = gate_error(source) or ""
                gate_status = "eligible" if not gate_reason else "blocked"
                if source_type not in OFFER_SOURCE_TYPES:
                    lead_status = "configured_non_offer_source"
                elif candidate_url in known_urls:
                    lead_status = "existing_catalog_url_lead"
                elif gate_reason:
                    lead_status = "configured_lead_blocked_by_gate"
                else:
                    lead_status = "configured_new_url_ready_for_collection"
            leads.append({
                "anchor_listing_id": row["anchor_listing_id"],
                "anchor_retailer_id": row.get("anchor_retailer_id", ""),
                "anchor_product_url": row.get("anchor_product_url", ""),
                "normalized_brand": row.get("normalized_brand", ""),
                "normalized_category": row.get("normalized_category", ""),
                "full_normalized_reference": row.get("full_normalized_reference", ""),
                "anchor_raw_model": row.get("anchor_raw_model", ""),
                "anchor_raw_title": row.get("anchor_raw_title", ""),
                "search_query": payload.get("query", ""),
                "result_rank": str(rank),
                "result_title": item.get("title", ""),
                "candidate_url": candidate_url,
                "candidate_host": candidate_host,
                "candidate_retailer_id": candidate_id,
                "candidate_retailer_name": candidate_name,
                "candidate_source_type": source_type,
                "candidate_gate_status": gate_status,
                "candidate_gate_reason": gate_reason,
                "candidate_url_status": status,
                "model_match_signal": matched_variant,
                "current_catalog_known": str(int(candidate_url in known_urls)),
                "search_cache_file": cache_path,
                "search_result_sha256": result_hash,
                "lead_status": lead_status,
            })

    # One URL may appear in several search results for one target. Keep the
    # first-ranked result for a target/host pair, retaining the rank evidence.
    deduped: dict[tuple[str, str], dict[str, str]] = {}
    for lead in sorted(leads, key=lambda item: (item["anchor_listing_id"], int(item["result_rank"]), item["candidate_url"])):
        key = (lead["anchor_listing_id"], lead["candidate_url"])
        deduped.setdefault(key, lead)
    leads = list(deduped.values())
    leads.sort(key=lambda item: (int(item["result_rank"]), item["anchor_listing_id"], item["candidate_url"]))

    output_dir.mkdir(parents=True, exist_ok=False)
    all_output = output_dir / "web_search_leads.csv"
    configured_output = output_dir / "configured_retailer_leads.csv"
    new_output = output_dir / "new_retailer_leads.csv"
    rejected_output = output_dir / "rejected_search_results.csv"
    seed_output = output_dir / "collection_seeds.csv"
    write_csv(all_output, LEAD_FIELDS, leads)
    write_csv(configured_output, LEAD_FIELDS, [row for row in leads if row["candidate_retailer_id"]])
    write_csv(new_output, LEAD_FIELDS, [row for row in leads if not row["candidate_retailer_id"]])
    write_csv(rejected_output, REJECT_FIELDS, rejected)
    seed_rows_by_key = {}
    for row in leads:
        if row["lead_status"] != "configured_new_url_ready_for_collection":
            continue
        key = (row["candidate_retailer_id"], row["candidate_url"])
        seed_rows_by_key.setdefault(key, {
            "retailer_id": row["candidate_retailer_id"],
            "target_url": row["candidate_url"],
            "target_listing_id": row["anchor_listing_id"],
            "discovery_query": row["search_query"],
            "discovery_result_rank": row["result_rank"],
            "discovery_result_title": row["result_title"],
            "candidate_source_url": source_by_id[row["candidate_retailer_id"]]["source_url"],
            "candidate_source_type": row["candidate_source_type"],
            "discovery_provenance": row["search_cache_file"],
        })
    seed_rows = sorted(seed_rows_by_key.values(), key=lambda row: (row["retailer_id"], row["target_url"]))
    write_csv(seed_output, SEED_FIELDS, seed_rows)

    summary = {
        "status": "search_complete",
        "rule_version": RULE_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "network_requests": sum(1 for payload in payloads.values() if not payload.get("cache_hit") and payload.get("status") in {"ok", "search_failed", "search_invalid_json"}),
        "cache_hits": sum(bool(payload.get("cache_hit")) for payload in payloads.values()),
        "inputs": {
            "queue_path": str(queue_path),
            "queue_sha256": sha256_bytes(queue_path.read_bytes()),
            "config_path": str(config_path),
            "config_sha256": sha256_bytes(config_path.read_bytes()),
            "target_count": len(targets),
            "results_per_query": results_per_query,
            "workers": workers,
            "cache_dir": str(cache_dir),
        },
        "counts": {
            "queries": len(targets),
            "query_status": dict(sorted(query_status.items())),
            "all_model_matched_leads": len(leads),
            "configured_retailer_leads": sum(bool(row["candidate_retailer_id"]) for row in leads),
            "new_retailer_leads": sum(not row["candidate_retailer_id"] for row in leads),
            "rejected_results": len(rejected),
            "existing_catalog_url_leads": sum(row["lead_status"] == "existing_catalog_url_lead" for row in leads),
            "configured_collection_ready_leads": sum(row["lead_status"] == "configured_new_url_ready_for_collection" for row in leads),
            "deduplicated_collection_seeds": len(seed_rows),
        },
        "lead_status_counts": dict(sorted(Counter(row["lead_status"] for row in leads).items())),
        "candidate_retailer_counts": dict(sorted(Counter(row["candidate_retailer_id"] or "new_host" for row in leads).items())),
        "limitations": [
            "Search results are leads only; no price, availability or product identity was accepted from snippets.",
            "Only query-free HTTPS URLs were retained as leads; action/query URLs were written to the rejected file.",
            "Configured leads still require source collection and parser validation before they can become offers.",
            "Unknown domains require source configuration and authorization review before collection.",
            "The search cache is stored outside the repository under the agent-reach cache directory.",
        ],
    }
    for name in (all_output, configured_output, new_output, rejected_output, seed_output):
        summary.setdefault("outputs", {})[name.name] = {
            "sha256": sha256_bytes(name.read_bytes()),
            "rows": sum(1 for _ in name.open(encoding="utf-8")) - 1,
        }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/url_search_queue.csv"))
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/web_search"))
    parser.add_argument("--cache-dir", type=Path, default=Path.home() / ".agent-reach" / "soumiq_second_retailer_20261220")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--results-per-query", type=int, default=10)
    parser.add_argument("--max-targets", type=int)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    summary = build_leads(
        args.queue, args.config, args.output_dir, args.cache_dir,
        args.workers, args.results_per_query, args.max_targets, args.refresh,
    )
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=2))
    print(f"output_dir={args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
