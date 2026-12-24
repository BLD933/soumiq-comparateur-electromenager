"""Leakage-safe competitor features from canonical product groups.

For each (listing_id, baseline_date), features use ONLY observations
dated on or before baseline (after quarantine_observations). A price
as of baseline is the latest valid daily price at or before baseline:
observations are collapsed to latest record per (listing, UTC day),
mirroring train_next_check._daily_records, and valid means price > 0
and, when the column exists, availability_status == "available".
Future observations never enter any row.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pandas as pd

try:
    from scripts.train_next_check import quarantine_observations
except Exception:  # script run from scripts/ directory
    try:
        from train_next_check import quarantine_observations  # type: ignore
    except Exception:  # pragma: no cover - fallback mirrors train_next_check
        def quarantine_observations(observations: pd.DataFrame) -> pd.DataFrame:
            if "parser_version" not in observations.columns:
                return observations
            return observations.loc[
                ~observations["parser_version"].isin({"electrokoban_v1"})
            ].copy()


FEATURE_COLUMNS = [
    "competitor_min_price_cents",
    "competitor_mean_price_cents",
    "price_above_market_pct",
    "price_rank_among_competitors",
    "competitor_count",
    "competitor_recent_drop",
    "market_price_dispersion_pct",
]
OUTPUT_COLUMNS = ["listing_id", "canonical_group_id", "baseline_date_utc"] + FEATURE_COLUMNS
RECENT_DROP_WINDOW_DAYS = 7
RECENT_DROP_THRESHOLD_PCT = 10.0


def _valid_price(value: object) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return int(float(value)) > 0 and float(value) > 0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _as_day(value: object) -> pd.Timestamp:
    ts = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(ts):
        raise ValueError(f"invalid baseline date: {value!r}")
    stamp = pd.Timestamp(ts)
    return stamp.normalize()


def _daily_records(observations: pd.DataFrame) -> pd.DataFrame:
    """Latest daily record per (listing_id, UTC date), mirroring labels."""
    frame = observations.copy()
    observed = pd.to_datetime(frame["observed_at_utc"], utc=True, errors="coerce", format="ISO8601")
    if observed.isna().any():
        raise ValueError("observations contains invalid observed_at_utc")
    frame["_observed"] = observed
    if "collected_at_utc" in frame.columns:
        frame["_collected"] = pd.to_datetime(
            frame["collected_at_utc"], utc=True, errors="coerce", format="ISO8601"
        ).fillna(frame["_observed"])
    else:
        frame["_collected"] = frame["_observed"]
    frame["_obs_id"] = (
        frame["observation_id"].astype("string").fillna("")
        if "observation_id" in frame.columns
        else ""
    )
    frame["_day"] = frame["_observed"].dt.normalize()
    frame = frame.sort_values(
        ["listing_id", "_day", "_observed", "_collected", "_obs_id"], kind="mergesort"
    )
    return frame.drop_duplicates(["listing_id", "_day"], keep="last").sort_values(
        ["listing_id", "_day"], kind="mergesort"
    ).reset_index(drop=True)


def load_intake_groups(path: str | Path) -> dict[str, list[str]]:
    """canonical_group_id -> sorted member listing_ids from the intake CSV.

    Accepts columns listing_id_a/listing_id_b + canonical_group_id
    (confirmed_annotations_merged_run11_fullsign.csv) or
    listing_id + canonical_group_id. Rows with a blank group are skipped.
    """
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    if "canonical_group_id" not in frame.columns:
        raise ValueError("intake file missing canonical_group_id column")
    groups: dict[str, set[str]] = {}
    if {"listing_id_a", "listing_id_b"}.issubset(frame.columns):
        pairs = frame[["listing_id_a", "listing_id_b", "canonical_group_id"]]
        for row in pairs.itertuples(index=False):
            gid = str(row.canonical_group_id).strip()
            if not gid:
                continue
            for lid in (row.listing_id_a, row.listing_id_b):
                lid = str(lid).strip()
                if lid:
                    groups.setdefault(gid, set()).add(lid)
    elif "listing_id" in frame.columns:
        for row in frame[["listing_id", "canonical_group_id"]].itertuples(index=False):
            gid = str(row.canonical_group_id).strip()
            lid = str(row.listing_id).strip()
            if gid and lid:
                groups.setdefault(gid, set()).add(lid)
    else:
        raise ValueError("intake file needs listing_id or listing_id_a/listing_id_b")
    return {gid: sorted(members) for gid, members in sorted(groups.items())}


def _normalize_groups(groups: Any) -> dict[str, list[str]]:
    if isinstance(groups, pd.DataFrame):
        if {"listing_id_a", "listing_id_b", "canonical_group_id"}.issubset(groups.columns):
            out_ab: dict[str, set[str]] = {}
            for a, b, gid in zip(groups["listing_id_a"].astype(str), groups["listing_id_b"].astype(str), groups["canonical_group_id"].astype(str)):
                if gid.strip():
                    for lid in (a.strip(), b.strip()):
                        if lid:
                            out_ab.setdefault(gid.strip(), set()).add(lid)
            return {k: sorted(v) for k, v in sorted(out_ab.items())}
        if {"listing_id", "canonical_group_id"}.issubset(groups.columns):
            out: dict[str, set[str]] = {}
            for lid, gid in zip(groups["listing_id"].astype(str), groups["canonical_group_id"].astype(str)):
                if gid.strip() and lid.strip():
                    out.setdefault(gid.strip(), set()).add(lid.strip())
            return {k: sorted(v) for k, v in sorted(out.items())}
        raise ValueError("groups DataFrame needs listing_id[_a/_b] + canonical_group_id")
    if isinstance(groups, Mapping):
        return {str(k): sorted({str(x) for x in v}) for k, v in groups.items()}
    raise TypeError("groups must be a mapping canonical_group_id -> listing_ids or a DataFrame")


def _normalize_baselines(baselines, daily, member_of):
    """Return list of (listing_id, day Timestamp) rows to compute."""
    if baselines is None:
        rows = []
        for lid in sorted(member_of):
            sub = daily.loc[daily["listing_id"].astype(str) == lid, "_day"]
            for day in sorted(sub.unique()):
                rows.append((lid, pd.Timestamp(day)))
        return rows
    if isinstance(baselines, pd.DataFrame):
        date_col = next(
            (c for c in ("baseline_date_utc", "baseline_date", "date_utc", "date") if c in baselines.columns),
            None,
        )
        if "listing_id" not in baselines.columns or date_col is None:
            raise ValueError("baselines DataFrame needs listing_id and a date column")
        return [
            (str(lid), _as_day(day))
            for lid, day in zip(baselines["listing_id"], baselines[date_col])
        ]
    return [(str(lid), _as_day(day)) for lid, day in baselines]


def build_competitor_features(
    observations: pd.DataFrame,
    groups: Mapping[str, Iterable[str]] | pd.DataFrame,
    baselines: Iterable[tuple[str, Any]] | pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One row per (listing_id, baseline_date) with leakage-safe features.

    groups: canonical_group_id -> member listing_ids (or intake DataFrame).
    baselines: iterable of (listing_id, date) or DataFrame with
    listing_id + baseline_date_utc; when None, one row per daily record
    date for each grouped listing.

    Features (all float; NaN when undefined):
    competitor_min_price_cents / competitor_mean_price_cents: over other
      group members priced as of baseline.
    price_above_market_pct: 100*(self-min_competitor)/min_competitor
      (negative when self is cheaper than every competitor).
    price_rank_among_competitors: 1 + #(competitors priced below self),
      i.e. rank of self among self+competitors, 1 = cheapest, ties share.
    competitor_count: #(other members priced as of baseline).
    competitor_recent_drop: 1.0 if any competitor had a consecutive
      daily valid-record drop of at least 10% with the later day in
      (baseline-7d, baseline], else 0.0 (NaN if no priced competitor).
    market_price_dispersion_pct: 100*(max-min)/mean over priced
      members including self; NaN if fewer than 2 priced members.
    Single-member (or unknown) groups yield NaN for every feature.
    """
    group_map = _normalize_groups(groups)
    member_of: dict[str, set[str]] = {}
    member_groups: dict[str, set[str]] = {}
    for gid, members in group_map.items():
        for lid in members:
            member_of.setdefault(lid, set()).update(members)
            member_groups.setdefault(lid, set()).add(gid)
    if observations is None or len(observations) == 0:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    obs = quarantine_observations(observations)
    daily = _daily_records(obs)
    daily["listing_id"] = daily["listing_id"].astype(str)
    has_status = "availability_status" in daily.columns
    valid_by_listing: dict[str, list[tuple[pd.Timestamp, float]]] = {}
    all_days_by_listing: dict[str, list[pd.Timestamp]] = {}
    for lid, grp in daily.groupby("listing_id", sort=False):
        grp = grp.sort_values("_day", kind="mergesort")
        all_days_by_listing[str(lid)] = [pd.Timestamp(d) for d in grp["_day"]]
        seq = []
        for day, price, status in zip(grp["_day"], grp["price_mad_cents"], grp["availability_status"] if has_status else [None] * len(grp)):
            if _valid_price(price) and (not has_status or status == "available"):
                seq.append((pd.Timestamp(day), float(price)))
        valid_by_listing[str(lid)] = seq
    return _build_rows(valid_by_listing, all_days_by_listing, member_of, member_groups, baselines, daily)


def _price_asof(seq, day):
    price = None
    for d, p in seq:
        if d > day:
            break
        price = p
    return price


def _recent_drop(seq, day) -> bool:
    start = pd.Timestamp(day) - pd.Timedelta(int(RECENT_DROP_WINDOW_DAYS), unit="D")
    for (d0, p0), (d1, p1) in zip(seq, seq[1:]):
        if d1 > day:
            break
        if d1 > start and (p0 - p1) * 100.0 >= RECENT_DROP_THRESHOLD_PCT * p0:
            return True
    return False


def _build_rows(valid_by_listing, all_days_by_listing, member_of, member_groups, baselines, daily):
    nan = float("nan")
    if baselines is None:
        targets = []
        for lid in sorted(member_of):
            for day in all_days_by_listing.get(lid, []):
                targets.append((lid, day))
    elif isinstance(baselines, pd.DataFrame):
        targets = _normalize_baselines(baselines, daily, member_of)
    else:
        targets = [(str(lid), _as_day(d)) for lid, d in baselines]
    rows = []
    for lid, day in targets:
        members = member_of.get(lid, set())
        gids = sorted(member_groups.get(lid, set()))
        row = {
            "listing_id": lid,
            "canonical_group_id": ";".join(gids),
            "baseline_date_utc": day.date().isoformat(),
        }
        if lid not in members or len(members) == 1 or len(members) == 0:
            row.update({c: nan for c in FEATURE_COLUMNS})
            rows.append(row)
            continue
        self_price = _price_asof(valid_by_listing.get(lid, []), day)
        comp_prices = []
        recent = False
        for other in sorted(members - {lid}):
            seq = valid_by_listing.get(other, [])
            p = _price_asof(seq, day)
            if p is not None:
                comp_prices.append(p)
            if _recent_drop(seq, day):
                recent = True
        count = float(len(comp_prices))
        if comp_prices:
            cmin = min(comp_prices)
            cmean = sum(comp_prices) / len(comp_prices)
        else:
            cmin = nan
            cmean = nan
        if self_price is not None and comp_prices:
            above = 100.0 * (self_price - cmin) / cmin
            rank = float(1 + sum(1 for p in comp_prices if self_price > p))
        else:
            above = nan
            rank = nan
        priced = list(comp_prices)
        if self_price is not None:
            priced.append(self_price)
        if len(priced) >= 2:
            mean_all = sum(priced) / len(priced)
            dispersion = 100.0 * (max(priced) - min(priced)) / mean_all if mean_all > 0 else nan
        else:
            dispersion = nan
        row.update({
            "competitor_min_price_cents": float(cmin) if comp_prices else nan,
            "competitor_mean_price_cents": float(cmean) if comp_prices else nan,
            "price_above_market_pct": float(above),
            "price_rank_among_competitors": float(rank),
            "competitor_count": count,
            "competitor_recent_drop": (1.0 if recent else 0.0) if comp_prices else nan,
            "market_price_dispersion_pct": float(dispersion),
        })
        rows.append(row)
    out = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    for c in FEATURE_COLUMNS:
        out[c] = pd.to_numeric(out[c], errors="coerce") if len(out) else out[c].astype(float)
    return out
