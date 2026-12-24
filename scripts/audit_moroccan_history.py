"""Read-only Moroccan primary-history readiness audit for the 15-day target.

Evaluates the fixed contract in ``appliance_compare.labels``
(``market_minimum_10pct_15d_v1``: >=10% drop of the fixed selected-listing
daily market minimum within (t, t+15 days]) on the freshest observations in a
nightly SQLite DB, without touching the DB, workflows, snapshots or models.
Also reports per-listing/per-retailer daily continuity of the scheduled
panels so collection gaps are exact and actionable.

No network access. The DB is opened ``mode=ro``. Timestamps in the DB use
several shapes (plain ``Z``, fractional ``Z``, ``+00:00``); pandas 2.2.3
``to_datetime`` without ``format="mixed"`` coerces some shapes to NaT, which
makes ``labels._latest_daily_records`` raise on a raw feed. This audit
normalizes the *format only* (values unchanged) before calling the contract,
and reports the shape counts as a defect for the producers to fix.

Usage (from repository root):
    .venv/bin/python scripts/audit_moroccan_history.py \
        --db data/processed/catalog_expanded_run14.sqlite \
        --output-dir data/processed/moroccan_history_audit/run14_2026-12-13

Exit code 0 only when the contract yields at least one supported positive
and one supported negative outcome; otherwise 2 (blocked/insufficient).
Output directories are never overwritten.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.collection import gate_error, load_sources
from appliance_compare.labels import LABEL_RULE_VERSION, build_daily_minimum, build_price_labels

HORIZON_DAYS = 15
REQUIRED_DAYS = HORIZON_DAYS + 1  # baseline day + 15 future days


def _shape(value: str) -> str:
    return re.sub(r"\d", "#", str(value))


def _day(text: str) -> date:
    return date.fromisoformat(str(text)[:10])


def _is_valid_price(price) -> bool:
    return (
        price is not None
        and not isinstance(price, bool)
        and float(price) > 0
        and float(price) == int(float(price))
    )


def classify_day(status: str | None, price) -> str:
    """Latest-per-day classification mirroring labels.build_daily_minimum."""
    if status is None:
        return "missing"
    if status == "available":
        return "valid_available" if _is_valid_price(price) else "invalid_price"
    if status == "unavailable":
        return "valid_unavailable" if price is None else "invalid_price"
    if status == "collection_failed":
        return "collection_failed"
    return "unknown"


def longest_run(valid_days: set[date]) -> tuple[int, date | None, date | None]:
    best, best_start, best_end = 0, None, None
    run, start, prev = 0, None, None
    for day in sorted(valid_days):
        if prev is not None and (day - prev).days == 1:
            run += 1
        else:
            run, start = 1, day
        if run > best:
            best, best_start, best_end = run, start, day
        prev = day
    return best, best_start, best_end


def trailing_run(valid_days: set[date], end: date) -> int:
    run, day = 0, end
    while day in valid_days:
        run += 1
        day -= timedelta(days=1)
    return run


def read_panel(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        if not row.get("listing_id") or not row.get("retailer_id"):
            raise ValueError(f"{path}: panel rows need listing_id and retailer_id")
    return rows


def load_db(db_path: Path):
    """Read the DB read-only; return listings, observations, label count."""
    if not db_path.exists():
        raise FileNotFoundError(db_path)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        listings = {}
        for lid, rid, canon, first_seen in con.execute(
            "SELECT listing_id, retailer_id, canonical_product_id, first_seen_at_utc FROM listings"
        ):
            listings[lid] = {
                "retailer_id": rid,
                "canonical_product_id": canon,
                "first_seen_at_utc": first_seen,
            }
        observations = []
        for lid, observed, price, status, promo in con.execute(
            "SELECT listing_id, observed_at_utc, price_mad_cents, availability_status, promotion_flag "
            "FROM price_observations"
        ):
            observations.append(
                {"listing_id": lid, "observed_at_utc": observed, "price_mad_cents": price,
                 "availability_status": status, "promotion_flag": promo}
            )
        stored_labels = con.execute("SELECT COUNT(*) FROM price_labels").fetchone()[0]
    finally:
        con.close()
    return listings, observations, stored_labels


def audit_history(db_path, panel_paths, config_path, dedicated=(), deferred=()):
    """Pure audit over a read-only DB. Returns (summary, panel_rows, retailer_rows, contract frames)."""
    import pandas as pd

    sources = load_sources(Path(config_path))
    primary_retailers = {s["retailer_id"] for s in sources if s["source_type"] == "retailer"}
    gates = {
        s["retailer_id"]: {
            "source_type": s["source_type"],
            "selected": s["selected"],
            "allowed_requests_per_minute": s["allowed_requests_per_minute"],
            "access_status": s["access_status"],
            "retention_status": s["retention_status"],
            "gate_error": gate_error(s),
        }
        for s in sources
    }

    listings, observations, stored_labels = load_db(Path(db_path))
    if not observations:
        raise ValueError(f"{db_path}: no price observations")

    shapes = Counter(_shape(o["observed_at_utc"]) for o in observations)
    parsed = pd.to_datetime(pd.Series([o["observed_at_utc"] for o in observations]),
                            utc=True, format="mixed", errors="coerce")
    if parsed.isna().any():
        raise ValueError(f"{db_path}: {int(parsed.isna().sum())} unparseable observed_at_utc values")
    for obs, ts in zip(observations, parsed):
        obs["_ts"] = ts
        obs["_day"] = ts.date()
        obs["_normalized"] = ts.strftime("%Y-%m-%dT%H:%M:%SZ")

    primary_obs = [o for o in observations if (listings.get(o["listing_id"]) or {}).get("retailer_id") in primary_retailers]
    if not primary_obs:
        raise ValueError(f"{db_path}: no observations from primary retailers ({sorted(primary_retailers)})")
    global_min = min(o["_day"] for o in primary_obs)
    global_max = max(o["_day"] for o in primary_obs)
    all_days = [global_min + timedelta(days=i) for i in range((global_max - global_min).days + 1)]
    observed_days = {o["_day"] for o in primary_obs}
    global_gaps = [d.isoformat() for d in all_days if d not in observed_days]

    # Latest record per listing per UTC day (same rule as labels._latest_daily_records).
    latest: dict[tuple[str, date], dict] = {}
    for obs in sorted(observations, key=lambda o: o["_ts"]):
        latest[(obs["listing_id"], obs["_day"])] = obs

    # --- Scheduled panels: union of panel files, per-file counts retained. ---
    panel_retailer: dict[str, str] = {}
    panel_files: dict[str, dict] = {}
    retailer_mismatch = 0
    for path in panel_paths:
        rows = read_panel(Path(path))
        panel_files[str(path)] = {
            "listings": len(rows),
            "retailers": dict(Counter(r["retailer_id"] for r in rows)),
        }
        for row in rows:
            lid = row["listing_id"]
            existing = panel_retailer.get(lid)
            if existing is not None and existing != row["retailer_id"]:
                retailer_mismatch += 1
            panel_retailer.setdefault(lid, row["retailer_id"])
            db_row = listings.get(lid)
            if db_row and db_row["retailer_id"] != row["retailer_id"]:
                retailer_mismatch += 1

    panel_rows = []
    for lid in sorted(panel_retailer):
        rid = panel_retailer[lid]
        info = listings.get(lid) or {}
        start = max(global_min, _day(info["first_seen_at_utc"])) if info.get("first_seen_at_utc") else global_min
        classes: dict[date, str] = {}
        for day in all_days:
            if day < start:
                continue
            rec = latest.get((lid, day))
            classes[day] = classify_day(rec["availability_status"], rec["price_mad_cents"]) if rec else "missing"
        valid = {d for d, c in classes.items() if c.startswith("valid_")}
        best, best_start, best_end = longest_run(valid)
        trail = trailing_run(valid, global_max)
        earliest_completion = global_max + timedelta(days=REQUIRED_DAYS - trail) if trail else global_max + timedelta(days=REQUIRED_DAYS)
        counts = Counter(classes.values())
        panel_rows.append({
            "listing_id": lid,
            "retailer_id": rid,
            "in_db": bool(info),
            "canonical_product_id": info.get("canonical_product_id") or "",
            "window_start": start.isoformat(),
            "window_end": global_max.isoformat(),
            "valid_days": len(valid),
            "valid_available_days": counts.get("valid_available", 0),
            "valid_unavailable_days": counts.get("valid_unavailable", 0),
            "missing_days": counts.get("missing", 0),
            "unknown_days": counts.get("unknown", 0),
            "collection_failed_days": counts.get("collection_failed", 0),
            "invalid_price_days": counts.get("invalid_price", 0),
            "first_valid_date": min(valid).isoformat() if valid else "",
            "last_valid_date": max(valid).isoformat() if valid else "",
            "longest_valid_run_days": best,
            "longest_run_start": best_start.isoformat() if best_start else "",
            "longest_run_end": best_end.isoformat() if best_end else "",
            "trailing_valid_run_at_window_end": trail,
            "days_since_last_valid": (global_max - max(valid)).days if valid else "",
            "earliest_completion_if_perfect_daily_from_next_day": earliest_completion.isoformat(),
            "missing_dates": ";".join(d.isoformat() for d in sorted(classes) if classes[d] == "missing"),
            "nonvalid_dates": ";".join(f"{d.isoformat()}:{classes[d]}" for d in sorted(classes) if not classes[d].startswith("valid_")),
        })

    by_retailer: dict[str, list[dict]] = defaultdict(list)
    for row in panel_rows:
        by_retailer[row["retailer_id"]].append(row)
    retailer_rows = []
    for rid in sorted(set(panel_retailer.values()) | {r["retailer_id"] for r in panel_rows}):
        rows = by_retailer.get(rid, [])
        valid_on_max = [r for r in rows if r["last_valid_date"] == global_max.isoformat()]
        retailer_rows.append({
            "retailer_id": rid,
            "panel_listings": len(rows),
            "schedule_path": "deferred" if rid in deferred else "dedicated_discovery" if rid in dedicated else "primary",
            "gate_error": gates.get(rid, {}).get("gate_error"),
            "listings_in_db": sum(1 for r in rows if r["in_db"]),
            "listings_ever_valid": sum(1 for r in rows if r["valid_days"] > 0),
            "listings_never_valid": sum(1 for r in rows if r["valid_days"] == 0),
            "listings_valid_on_window_end": len(valid_on_max),
            "max_longest_valid_run_days": max((r["longest_valid_run_days"] for r in rows), default=0),
            "listings_with_full_16day_run": sum(1 for r in rows if r["longest_valid_run_days"] >= REQUIRED_DAYS),
            "last_observation_date": max(
                (o["_day"].isoformat() for o in primary_obs
                 if (listings.get(o["listing_id"]) or {}).get("retailer_id") == rid), default=""),
            "invalid_price_days_total": sum(r["invalid_price_days"] for r in rows),
            "unknown_days_total": sum(r["unknown_days"] for r in rows),
            "collection_failed_days_total": sum(r["collection_failed_days"] for r in rows),
            "missing_days_total": sum(r["missing_days"] for r in rows),
            "earliest_completion_if_perfect_daily_from_next_day": min(
                (r["earliest_completion_if_perfect_daily_from_next_day"] for r in rows), default=""),
        })

    # --- Contract evaluation on DB canonical assignments only. ---
    selected: dict[str, list[str]] = defaultdict(list)
    for lid, info in listings.items():
        if info.get("canonical_product_id"):
            selected[info["canonical_product_id"]].append(lid)
    contract_labels = pd.DataFrame()
    contract_daily = pd.DataFrame()
    contract_counts = {"positive": 0, "negative": 0, "unknown": 0, "rows": 0}
    canonical_earliest: dict[str, str] = {}
    if selected:
        canon_ids = {lid for ids in selected.values() for lid in ids}
        frame = pd.DataFrame([
            {"listing_id": o["listing_id"], "observed_at_utc": o["_normalized"],
             "price_mad_cents": o["price_mad_cents"], "availability_status": o["availability_status"],
             "promotion_flag": o["promotion_flag"]}
            for o in observations if o["listing_id"] in canon_ids
        ])
        contract_daily = build_daily_minimum(
            frame, dict(selected), f"{global_min.isoformat()}T00:00:00Z", f"{global_max.isoformat()}T00:00:00Z")
        contract_labels = build_price_labels(contract_daily, horizon_days=HORIZON_DAYS)
        contract_counts = {
            "positive": int((contract_labels["label"] == 1).sum()),
            "negative": int((contract_labels["label"] == 0).sum()),
            "unknown": int(contract_labels["label"].isna().sum()),
            "rows": int(len(contract_labels)),
            "complete_product_days": int(contract_daily["complete_coverage"].sum()),
            "product_days": int(len(contract_daily)),
        }
        for pid, group in contract_daily.groupby("canonical_product_id"):
            complete_days = {date.fromisoformat(d) for d in group.loc[group["complete_coverage"], "date_utc"]}
            trail = trailing_run(complete_days, global_max)
            completion = global_max + timedelta(days=REQUIRED_DAYS - trail) if trail else global_max + timedelta(days=REQUIRED_DAYS)
            canonical_earliest[str(pid)] = completion.isoformat()

    panel_with_canonical = sum(1 for r in panel_rows if r["canonical_product_id"])
    supported = contract_counts["positive"] > 0 and contract_counts["negative"] > 0
    blockers = []
    if global_gaps:
        blockers.append(f"global primary-observation gaps inside span: {', '.join(global_gaps)} (windows crossing them can never complete)")
    if len(selected) == 0:
        blockers.append("no canonical_product_id assignments in DB; market-minimum contract cannot be built")
    elif contract_counts["positive"] == 0 and contract_counts["negative"] == 0:
        blockers.append("contract yields zero supported outcomes on DB canonical assignments")
    if panel_rows and panel_with_canonical < len(panel_rows):
        blockers.append(f"{len(panel_rows) - panel_with_canonical}/{len(panel_rows)} scheduled panel listings have no canonical_product_id in the nightly DB and cannot enter the contract")
    for row in retailer_rows:
        if row["schedule_path"] == "deferred":
            blockers.append(f"{row['retailer_id']}: deferred in schedule ({row['panel_listings']} panel listings, gate_error={row['gate_error']})")
        if row["invalid_price_days_total"] > 0:
            blockers.append(f"{row['retailer_id']}: {row['invalid_price_days_total']} latest-per-day records violate price semantics (available without valid price or unavailable with price); those days are incomplete")
    if len(shapes) > 1:
        blockers.append(f"observed_at_utc uses {len(shapes)} shapes {sorted(shapes)}; raw feeds fail labels timestamp parsing in pandas 2.2.3 (producers must emit one UTC shape)")

    summary = {
        "audit": "moroccan_history_readiness_v1",
        "db": str(db_path),
        "rule_version": LABEL_RULE_VERSION,
        "horizon_days": HORIZON_DAYS,
        "decision": "supported" if supported else "insufficient_history",
        "primary_retailers_from_config": sorted(primary_retailers),
        "observation_span_primary": {"start": global_min.isoformat(), "end": global_max.isoformat()},
        "global_missing_dates": global_gaps,
        "timestamp_shapes": dict(sorted(shapes.items())),
        "observations_total": len(observations),
        "observations_primary": len(primary_obs),
        "stored_price_label_rows": stored_labels,
        "contract_on_db_canonical": {
            "canonical_products": len(selected),
            "selected_listings_per_product": {k: sorted(v) for k, v in sorted(selected.items())},
            **contract_counts,
            "earliest_completion_if_perfect_daily_from_next_day": canonical_earliest,
        },
        "scheduled_panels": panel_files,
        "panel_listings_unique": len(panel_rows),
        "panel_listings_in_db": sum(1 for r in panel_rows if r["in_db"]),
        "panel_listings_with_canonical_in_db": panel_with_canonical,
        "panel_retailer_mismatches": retailer_mismatch,
        "continuity_support": {
            "listings_ever_valid": sum(1 for r in panel_rows if r["valid_days"] > 0),
            "listings_valid_on_window_end": sum(1 for r in panel_rows if r["last_valid_date"] == global_max.isoformat()),
            "listings_with_full_16day_valid_run": sum(1 for r in panel_rows if r["longest_valid_run_days"] >= REQUIRED_DAYS),
            "max_longest_valid_run_days": max((r["longest_valid_run_days"] for r in panel_rows), default=0),
            "earliest_listing_completion_if_perfect_daily_from_next_day": min(
                (r["earliest_completion_if_perfect_daily_from_next_day"] for r in panel_rows), default=""),
        },
        "retailers": retailer_rows,
        "gates": gates,
        "blockers": blockers,
        "notes": [
            "Listing-level continuity is not a contract label: the contract is the fixed selected-listing daily market minimum per canonical product (labels.build_daily_minimum/build_price_labels).",
            "A positive contract outcome may complete before day 15; a negative requires all 15 future daily minima complete and none qualifying.",
            "Earliest-completion dates assume every subsequent day is valid-complete; any missed/invalid day pushes completion out by restarting the count.",
            "No international or comparator observations are substituted for Moroccan primary-retailer history.",
            "Dedicated/deferred defaults mirror .github/workflows/daily-collect.yml; pass flags to reproduce the targeted workflow view.",
        ],
    }
    return summary, panel_rows, retailer_rows, contract_daily, contract_labels


def write_outputs(output_dir: Path, summary, panel_rows, retailer_rows, contract_daily, contract_labels) -> None:
    output_dir = Path(output_dir)
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"refusing to overwrite existing audit output: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def write_csv(path: Path, rows: list[dict]) -> None:
        if not rows:
            path.write_text("", encoding="utf-8")
            return
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    write_csv(output_dir / "panel_listing_coverage.csv", panel_rows)
    write_csv(output_dir / "retailer_coverage.csv", retailer_rows)
    contract_daily.to_csv(output_dir / "canonical_daily_minimum.csv", index=False)
    contract_labels.to_csv(output_dir / "canonical_contract_labels.csv", index=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/processed/catalog_expanded_run14.sqlite"))
    parser.add_argument("--panel", type=Path, action="append",
                        help="scheduled panel CSV (repeatable; default: nightly + targeted panels)")
    parser.add_argument("--config", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--output-dir", type=Path,
                        help="new output directory (default: data/processed/moroccan_history_audit/<db-stem>_<max-date>; never overwritten)")
    parser.add_argument("--dedicated", default="goldvision,electroclub",
                        help="retailers run via dedicated discovery instead of primary panel refresh (nightly workflow default)")
    parser.add_argument("--deferred", default="digitronics",
                        help="retailers deferred in the schedule (nightly workflow default)")
    args = parser.parse_args(argv)

    panels = args.panel or [
        Path("data/processed/refresh_panel_300.csv"),
        Path("data/processed/refresh_panel_targeted.csv"),
    ]
    dedicated = {x for x in args.dedicated.split(",") if x}
    deferred = {x for x in args.deferred.split(",") if x}
    summary, panel_rows, retailer_rows, daily, labels = audit_history(
        args.db, panels, args.config, dedicated=dedicated, deferred=deferred)

    out = args.output_dir
    if out is None:
        end = summary["observation_span_primary"]["end"]
        out = Path("data/processed/moroccan_history_audit") / f"{Path(args.db).stem}_{end}"
    write_outputs(out, summary, panel_rows, retailer_rows, daily, labels)

    print(json.dumps({
        "decision": summary["decision"],
        "span": summary["observation_span_primary"],
        "global_missing_dates": summary["global_missing_dates"],
        "contract": {k: summary["contract_on_db_canonical"][k]
                     for k in ("canonical_products", "positive", "negative", "unknown", "complete_product_days", "product_days")},
        "continuity": summary["continuity_support"],
        "output_dir": str(out),
    }, ensure_ascii=False, indent=2))
    return 0 if summary["decision"] == "supported" else 2


if __name__ == "__main__":
    raise SystemExit(main())
