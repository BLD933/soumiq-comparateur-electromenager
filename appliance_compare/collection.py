"""Feasibility-gated adapter dispatch; no network access before approval."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import importlib
import json
from pathlib import Path
import re
import tomllib
from typing import Any

ALLOWED_AVAILABILITY = {"available", "unavailable", "unknown", "collection_failed"}


@dataclass(frozen=True)
class CollectionReport:
    retailer_id: str
    source_url: str
    run_at_utc: str
    request_status: str
    availability_status: str
    listing_count: int
    observation_count: int
    error: str | None = None
    raw_path: str | None = None

    def __post_init__(self) -> None:
        if self.availability_status not in ALLOWED_AVAILABILITY:
            raise ValueError(f"invalid availability status: {self.availability_status}")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_sources(path: Path) -> list[dict[str, Any]]:
    with path.open("rb") as file:
        sources = tomllib.load(file)["sources"]
    if not isinstance(sources, dict) or not sources:
        raise ValueError(f"{path}: sources must be a nonempty table")
    for slug, source in sources.items():
        if source.get("retailer_id") != slug or not re.fullmatch(r"[a-z][a-z0-9_]*", slug):
            raise ValueError(f"{path}: invalid retailer ID {slug!r}")
        for field in ("name", "source_url", "source_type", "access_status", "retention_status", "parser_module"):
            if not isinstance(source.get(field), str) or not source[field]:
                raise ValueError(f"{slug}: missing {field}")
        if not source["source_url"].startswith("https://"):
            raise ValueError(f"{slug}: source URL must use HTTPS")
        if source["parser_module"] != f"appliance_compare.sources.{slug}":
            raise ValueError(f"{slug}: unexpected adapter module")
        rate = source.get("allowed_requests_per_minute")
        if isinstance(rate, bool) or not isinstance(rate, (float, int)) or not 0 <= rate <= 60:
            raise ValueError(f"{slug}: request rate must be between 0 and 60")
        if not isinstance(source.get("selected"), bool):
            raise ValueError(f"{slug}: selected must be boolean")
    return list(sources.values())


def gate_error(source: dict[str, Any]) -> str | None:
    if source["access_status"] not in {"verified", "verified_accessible"}:
        return f"access_status={source['access_status']}"
    if source["retention_status"] not in {"approved", "user_reported_granted"}:
        return f"retention_status={source['retention_status']}"
    if not source["selected"]:
        return "source not selected for pilot"
    if source["allowed_requests_per_minute"] <= 0:
        return "requests disabled"
    return None


def collect_source(source_config: dict[str, Any], run_at_utc: str, raw_dir: Path, db_path: Path) -> CollectionReport:
    """Dispatch only verified adapters; blocked sources never fetch or mutate DB."""
    reason = gate_error(source_config)
    if reason:
        return CollectionReport(
            source_config["retailer_id"], source_config["source_url"], run_at_utc,
            "blocked", "collection_failed", 0, 0,
            f"{source_config['retailer_id']}: {reason}; no request made",
        )
    try:
        adapter = importlib.import_module(source_config["parser_module"])
        return adapter.collect(run_at_utc, raw_dir, db_path)
    except (ImportError, AttributeError) as exc:
        return CollectionReport(
            source_config["retailer_id"], source_config["source_url"], run_at_utc,
            "failed", "collection_failed", 0, 0,
            f"{source_config['retailer_id']}: adapter unavailable: {exc}",
        )



def write_run_report(path: Path, reports: list[CollectionReport]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(report) for report in reports], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")



