"""Robot-policy preflight for new exact-model retailer leads.

Reads the web-search lead CSV, checks one robots.txt per explicitly allowlisted
new retailer, and exports only query-free HTTPS product URLs permitted for the
project's collection user-agent. No product pages are fetched. Sites that
return 403/429, fail robots retrieval, disallow a URL, or explicitly signal
``ai-train=no`` are blocked. A one-time source config and seed CSV are written
for a subsequent gated collection run; the repository-wide source config is
not modified.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appliance_compare.collection import load_sources

RULE_VERSION = "second_retailer_robots_preflight_v1"
USER_AGENT = "EHTP-Academic-Collection/1.0 (educational research)"
RATE_LIMIT = 8

# New direct retailer domains with exact-model product-page leads. Brand sites,
# comparators, marketplaces and already-configured hosts are intentionally out.
RETAILERS = {
    "bricomim.com": ("bricomim", "Bricomim"),
    "electroest.ma": ("electroest", "Electro Est"),
    "electroromanos.ma": ("electroromanos", "Electro Romanos"),
    "wisdomelectronic.ma": ("wisdomelectronic", "Wisdom Electronic"),
    "prograd.ma": ("prograd", "Prograd"),
    "electro-agapro.com": ("electro_agapro", "Electro Agapro"),
    "easyway.ma": ("easyway", "Easyway"),
    "electrotoufik.com": ("electrotoufik", "Electro Toufik"),
    "equipements-zakaria.ma": ("equipements_zakaria", "Equipements Zakaria"),
    "electrolexpert.com": ("electrolexpert", "Electrolexpert"),
    "barrabah.com": ("barrabah", "Electro Barrabah"),
    "electronejma.ma": ("electronejma", "Electro Nejma"),
    "oueldar.store": ("oueldar", "Oueldar"),
    "mondialelectromenager.com": ("mondialelectromenager", "Mondial Electroménager"),
    "technopro-online.com": ("technopro_online", "TechnoPro Online"),
    "zorona.ma": ("zorona", "Zorona"),
    "alimara.ma": ("alimara", "Alimara"),
    "electroone.ma": ("electroone", "ElectroOne"),
    "electroatef.com": ("electroatef", "Electro Atef"),
    "fournipro.ma": ("fournipro", "Fournipro"),
    "kandjietfreres.com": ("kandjietfreres", "Kandji et Frères"),
    "darti.ma": ("darti", "Darti"),
    "micromagma.ma": ("micromagma", "Micromagma"),
    "novdistyep.myshopify.com": ("novdistyep", "Novdis Type"),
}

SEED_FIELDS = (
    "retailer_id", "target_url", "target_listing_id", "discovery_query",
    "discovery_result_rank", "discovery_result_title", "search_cache_file",
    "search_result_sha256", "candidate_source_url", "candidate_source_type",
    "robots_sha256", "robots_url", "authorization_basis",
)


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def digest(content: bytes) -> str:
    return sha256(content).hexdigest()


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def write_csv(path: Path, rows: list[dict[str, str]], fields: tuple[str, ...]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def fetch_robots(domain: str, raw_dir: Path) -> tuple[int, str, bytes, str]:
    url = f"https://{domain}/robots.txt"
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/plain,*/*;q=0.5"},
        timeout=(5, 15),
        allow_redirects=False,
    )
    status = response.status_code
    if 300 <= status < 400:
        location = response.headers.get("Location", "")
        if location:
            from urllib.parse import urljoin
            redirected = urljoin(url, location)
            if host(redirected) != domain or urlsplit(redirected).scheme != "https":
                return status, url, response.content, "off-host-or-insecure-robots-redirect"
            response = requests.get(
                redirected,
                headers={"User-Agent": USER_AGENT, "Accept": "text/plain,*/*;q=0.5"},
                timeout=(5, 15),
                allow_redirects=False,
            )
            status = response.status_code
            url = redirected
    content = response.content
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_dir / f"{domain.replace('.', '_')}_robots.txt"
    path.write_bytes(content)
    return status, url, content, str(path)


def content_signals(robots_text: str) -> dict[str, str]:
    signals = {}
    for line in robots_text.splitlines():
        if line.strip().casefold().startswith("content-signal:"):
            for item in line.split(":", 1)[1].split(","):
                if "=" in item:
                    key, value = item.split("=", 1)
                    signals[key.strip().casefold()] = value.strip().casefold()
    return signals


def build_preflight(leads_path: Path, config_path: Path, output_dir: Path, raw_dir: Path) -> dict:
    if output_dir.exists():
        raise FileExistsError(f"choose a new output directory; refusing to overwrite {output_dir}")
    all_leads = read_csv(leads_path)
    configured = {host(source["source_url"]) for source in load_sources(config_path)}
    candidates = [
        row for row in all_leads
        if row.get("candidate_host") in RETAILERS
        and row.get("candidate_url_status") == "query_free_https"
        and row.get("lead_status") == "new_retailer_lead_needs_source_configuration"
        and row.get("candidate_host") not in configured
    ]
    by_domain: dict[str, list[dict[str, str]]] = {}
    for row in candidates:
        by_domain.setdefault(row["candidate_host"], []).append(row)

    output_dir.mkdir(parents=True, exist_ok=False)
    source_reports = []
    seed_rows = []
    configs = []
    for domain in RETAILERS:
        rows = by_domain.get(domain, [])
        if not rows:
            continue
        time.sleep(0.3)
        robots_url = f"https://{domain}/robots.txt"
        slug, name = RETAILERS[domain]
        report = {
            "retailer_id": slug,
            "name": name,
            "domain": domain,
            "lead_rows": len(rows),
            "unique_candidate_urls": len({row["candidate_url"] for row in rows}),
            "robots_url": robots_url,
            "status": "blocked",
            "robots_http_status": None,
            "robots_sha256": "",
            "allowed_seed_urls": 0,
            "disallowed_seed_urls": 0,
            "content_signals": {},
            "reason": "",
        }
        try:
            status, final_url, content, raw_path = fetch_robots(domain, raw_dir)
            report.update(robots_http_status=status, robots_final_url=final_url,
                          robots_raw_path=raw_path, robots_sha256=digest(content))
            text = content.decode("utf-8-sig", errors="replace")
            signals = content_signals(text)
            report["content_signals"] = signals
            if status in {403, 429}:
                report["reason"] = f"robots_http_{status}; no product requests"
                source_reports.append(report)
                continue
            if status != 200:
                report["reason"] = f"robots_http_{status}; fail closed"
                source_reports.append(report)
                continue
            if signals.get("ai-train") == "no":
                report["reason"] = "Content-Signal ai-train=no; excluded"
                source_reports.append(report)
                continue

            parser = RobotFileParser()
            parser.set_url(robots_url)
            parser.parse(text.splitlines())
            allowed = []
            disallowed = []
            unique_rows = {}
            for row in sorted(rows, key=lambda item: (int(item.get("result_rank") or 999), item["candidate_url"])):
                unique_rows.setdefault(row["candidate_url"], row)
            for url, row in unique_rows.items():
                if parser.can_fetch(USER_AGENT, url):
                    allowed.append((url, row))
                else:
                    disallowed.append((url, row))
            report["allowed_seed_urls"] = len(allowed)
            report["disallowed_seed_urls"] = len(disallowed)
            report["reason"] = "" if allowed else "no exact-model URLs allowed by robots"
            report["status"] = "verified_accessible" if allowed else "blocked"
            if allowed:
                configs.append((slug, name, domain, report["robots_sha256"], robots_url))
                for url, row in allowed:
                    seed_rows.append({
                        "retailer_id": slug,
                        "target_url": url,
                        "target_listing_id": row.get("anchor_listing_id", ""),
                        "discovery_query": row.get("search_query", ""),
                        "discovery_result_rank": row.get("result_rank", ""),
                        "discovery_result_title": row.get("result_title", ""),
                        "search_cache_file": row.get("search_cache_file", ""),
                        "search_result_sha256": row.get("search_result_sha256", ""),
                        "candidate_source_url": f"https://{domain}/",
                        "candidate_source_type": "retailer",
                        "robots_sha256": report["robots_sha256"],
                        "robots_url": robots_url,
                        "authorization_basis": "user stated all target retailers are authorized (2026-12-21)",
                    })
        except requests.RequestException as exc:
            report["reason"] = f"{type(exc).__name__}: fail closed; no product requests"
        source_reports.append(report)

    # Keep one product URL per target/source; repeated rows are search duplicates.
    seeds_by_url = {}
    for row in seed_rows:
        seeds_by_url.setdefault((row["retailer_id"], row["target_url"]), row)
    seed_rows = sorted(seeds_by_url.values(), key=lambda row: (row["retailer_id"], row["target_url"]))

    config_lines = []
    for slug, name, domain, robots_hash, robots_url in configs:
        config_lines.extend([
            f"[sources.{slug}]",
            f"retailer_id = {quote(slug)}",
            f"name = {quote(name)}",
            f"source_url = {quote(f'https://{domain}/')}",
            'source_type = "retailer"',
            f"allowed_requests_per_minute = {RATE_LIMIT}",
            f"parser_module = {quote(f'appliance_compare.sources.{slug}')}",
            'has_traceable_history_endpoint = false',
            'access_status = "verified_accessible"',
            'retention_status = "user_reported_granted"',
            'selected = true',
            f"access_evidence_url = {quote(robots_url)}",
            f"robots_url = {quote(robots_url)}",
            f"notes = {quote('One-time seed collection only. User stated all target retailers are authorized on 2026-12-21; robots.txt was checked and URLs must remain allowed. Robots SHA-256: ' + robots_hash)}",
            "",
        ])
    config_path_out = output_dir / "one_time_sources.toml"
    config_path_out.write_text("\n".join(config_lines), encoding="utf-8")
    seed_path = output_dir / "collection_seeds.csv"
    write_csv(seed_path, seed_rows, SEED_FIELDS)
    report_path = output_dir / "source_preflight.json"
    report = {
        "status": "preflight_complete",
        "rule_version": RULE_VERSION,
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "user_agent": USER_AGENT,
        "authorization_basis": "User explicitly stated all retailers are authorized; technical access and robots policies remain enforced.",
        "network_requests": len(source_reports),
        "inputs": {
            "leads_path": str(leads_path),
            "leads_sha256": digest(leads_path.read_bytes()),
            "main_config_path": str(config_path),
            "main_config_sha256": digest(config_path.read_bytes()),
        },
        "counts": {
            "candidate_lead_rows": len(candidates),
            "candidate_domains": len(by_domain),
            "verified_new_sources": len(configs),
            "allowed_seed_urls": len(seed_rows),
            "blocked_sources": sum(row["status"] == "blocked" for row in source_reports),
        },
        "sources": source_reports,
        "outputs": {
            "one_time_sources.toml": {"sha256": digest(config_path_out.read_bytes()), "sources": len(configs)},
            "collection_seeds.csv": {"sha256": digest(seed_path.read_bytes()), "rows": len(seed_rows)},
        },
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leads", type=Path, default=Path("data/processed/second_retailer_acquisition_20261220/web_search/new_retailer_leads.csv"))
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/second_retailer_acquisition_20261221/preflight"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/second_retailer_acquisition_20261221/robots"))
    args = parser.parse_args(argv)
    report = build_preflight(args.leads, args.config, args.output_dir, args.raw_dir)
    print(json.dumps(report["counts"], ensure_ascii=False, indent=2))
    print(f"output_dir={args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
