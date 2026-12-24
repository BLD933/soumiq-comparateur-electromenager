"""Assistant semantic review of ALL run11 exact-key pairs (not yet human-signed).

Reads data/processed/exact_key_audit_run11/exact_key_pairs.csv (1465 pairs)
and exact_key_groups.csv (529 provisional groups), excludes every pair already
labeled in existing gold (paires_confirmees.csv positives, split_paires.csv,
and negative_reviewer_sheet_SIGNED.csv negatives; deduped by sorted listing
pair), and judges each remaining pair by evidence:

  * exact-key already guarantees normalized brand + category + full
    normalized reference are equal on both sides;
  * any *_conflict status on capacity/finish/dimensions/power/edition/
    spin_speed/energy_class  ->  DIFFERENT_VARIANT (suggested label 0,
    variant_mismatch 1, high confidence);
  * no conflict and at least one spec "equal"  ->  SAME_PRODUCT candidate
    (label 1, variant_mismatch 0, canonical = provisional group id, high);
  * no conflict and no spec equal at all (unknown-only evidence) ->
    SAME_PRODUCT candidate with confidence=low (the "uncertain" bucket).

Human signature fields (reviewer, review_status, confirmation_basis,
reviewed_at_utc) stay BLANK on every output row: this is an assistant
review only and a named human must sign before rows count as confirmed.

Outputs (data/processed/matching_review_needed_20261211/):
  run11_semantic_review.csv  pair-level verdicts for unlabeled pairs
  run11_group_review.csv     per-provisional-group proposed action
  run11_review_summary.json  counts (also printed)

Usage: .venv/bin/python scripts/review_exact_pairs_run11.py
No network; runs in seconds.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAIRS_PATH = ROOT / "data/processed/exact_key_audit_run11/exact_key_pairs.csv"
GROUPS_PATH = ROOT / "data/processed/exact_key_audit_run11/exact_key_groups.csv"
OUT_DIR = ROOT / "data/processed/matching_review_needed_20261211"
PAIR_OUT = OUT_DIR / "run11_semantic_review.csv"
GROUP_OUT = OUT_DIR / "run11_group_review.csv"
SUMMARY_OUT = OUT_DIR / "run11_review_summary.json"

# Existing gold, excluded by sorted listing-pair key.
GOLD_SOURCES = [
    ("paires_confirmees", ROOT / "paires_confirmees.csv", "listing_id_a", "listing_id_b"),
    ("split_paires", ROOT / "split_paires.csv", "listing_a", "listing_b"),
    ("negative_reviewer_sheet_SIGNED", OUT_DIR / "negative_reviewer_sheet_SIGNED.csv",
     "listing_id_a", "listing_id_b"),
]

ATTRIBUTES = ("capacity", "finish", "dimensions", "power", "edition",
              "spin_speed", "energy_class")
HUMAN_FIELDS = ("reviewer", "review_status", "confirmation_basis", "reviewed_at_utc")
NOTES_PREFIX = "ASSISTANT REVIEW - not human confirmed."

PAIR_FIELDS = [
    "pair_id", "listing_id_a", "listing_id_b", "retailer_a", "retailer_b",
    "title_a", "title_b", "url_a", "url_b",
    "normalized_brand", "normalized_category", "full_normalized_reference",
    "provisional_group_id", "spec_evidence_summary", "conflicting_attributes",
    "equal_attributes", "unknown_attributes",
    "assistant_verdict", "confidence",
    "suggested_label", "suggested_variant_mismatch", "suggested_canonical_group_id",
    *HUMAN_FIELDS, "review_notes", "risk_flags",
]
GROUP_FIELDS = [
    "provisional_group_id", "normalized_brand", "normalized_category",
    "full_normalized_reference", "listing_ids", "retailer_ids",
    "listing_count", "retailer_count",
    "total_pair_count", "already_labeled_pair_count", "reviewed_pair_count",
    "same_pair_count", "different_variant_pair_count",
    "low_confidence_same_pair_count", "conflict_pairs",
    "connected_by_same_and_gold_positive", "proposed_action",
    "proposed_canonical_group_id",
    *HUMAN_FIELDS, "review_notes",
]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def pair_key(a: str, b: str) -> tuple[str, str]:
    return tuple(sorted((a.strip(), b.strip())))


def spec_summary(row: dict) -> tuple[str, list[str], list[str], list[str]]:
    parts, conflicts, equals, unknowns = [], [], [], []
    for attr in ATTRIBUTES:
        status = row[f"{attr}_status"].strip()
        va, vb = row[f"{attr}_a"].strip(), row[f"{attr}_b"].strip()
        if status == "equal":
            equals.append(attr)
            parts.append(f"{attr}:equal({va}={vb})")
        elif status == "conflict":
            conflicts.append(attr)
            parts.append(f"{attr}:conflict({va}!={vb})")
        elif status.startswith("unknown"):
            unknowns.append(attr)
            known = va or vb
            parts.append(f"{attr}:{status}({known})" if known else f"{attr}:{status}")
        else:  # pragma: no cover - unexpected status value, surface it verbatim
            unknowns.append(attr)
            parts.append(f"{attr}:{status}({va}|{vb})")
    return "; ".join(parts), conflicts, equals, unknowns


def verdict_for(row: dict) -> dict:
    summary, conflicts, equals, unknowns = spec_summary(row)
    ref = row["prepared_reference_a"].strip()
    base = f"Same exact key (brand={row['normalized_brand_a'].strip()}, " \
           f"category={row['prepared_category_a'].strip()}, full reference={ref}); "
    if conflicts:
        verdict, confidence = "DIFFERENT_VARIANT", "high"
        label, vm, canonical = "0", "1", ""
        reason = (f"conflicting spec attribute(s) {', '.join(conflicts)} "
                  f"despite identical full reference.")
    elif equals:
        verdict, confidence = "SAME_PRODUCT", "high"
        label, vm, canonical = "1", "0", row["provisional_group_id"].strip()
        reason = (f"no spec conflict; corroborated by equal attribute(s) "
                  f"{', '.join(equals)} (unknowns are not treated as equal).")
    else:
        verdict, confidence = "SAME_PRODUCT", "low"
        label, vm, canonical = "1", "0", row["provisional_group_id"].strip()
        reason = ("no spec conflict but NO corroborating equal attribute "
                  "(unknown-only evidence on all specs); proposed same-product "
                  "on exact reference alone, low confidence.")
    return {
        "spec_evidence_summary": summary,
        "conflicting_attributes": "|".join(conflicts),
        "equal_attributes": "|".join(equals),
        "unknown_attributes": "|".join(unknowns),
        "assistant_verdict": verdict,
        "confidence": confidence,
        "suggested_label": label,
        "suggested_variant_mismatch": vm,
        "suggested_canonical_group_id": canonical,
        "review_notes": f"{NOTES_PREFIX} {base}{reason} Spec: {summary}",
    }


class DSU:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def connected(self) -> bool:
        return len({self.find(x) for x in self.parent}) == 1


def main() -> int:
    pairs = read_csv(PAIRS_PATH)
    groups = read_csv(GROUPS_PATH)
    group_by_id = {g["provisional_group_id"]: g for g in groups}
    if len(group_by_id) != len(groups):
        raise ValueError("duplicate provisional_group_id in exact_key_groups.csv")

    # --- already-labeled gold (excluded, deduped by sorted listing pair) ---
    gold_keys: set[tuple[str, str]] = set()
    gold_per_source: dict[str, int] = {}
    gold_rows_by_key: dict[tuple[str, str], dict] = {}
    for name, path, ka, kb in GOLD_SOURCES:
        rows = read_csv(path)
        keys = {pair_key(r[ka], r[kb]) for r in rows if r.get(ka) and r.get(kb)}
        gold_per_source[name] = len(keys)
        gold_keys |= keys
        if name == "paires_confirmees":
            for r in rows:
                gold_rows_by_key[pair_key(r[ka], r[kb])] = r
    baseline_canonical_ids = {r["canonical_group_id"].strip()
                              for r in gold_rows_by_key.values()
                              if r.get("canonical_group_id", "").strip()}

    # --- pair-level review ---
    reviewed: list[dict] = []
    excluded_keys: set[tuple[str, str]] = set()
    per_group: dict[str, dict] = defaultdict(
        lambda: {"reviewed": [], "excluded": [], "gold_positive_edges": []})
    verdict_counts: Counter = Counter()
    for row in pairs:
        key = pair_key(row["listing_id_a"], row["listing_id_b"])
        gid = row["provisional_group_id"].strip()
        if key in gold_keys:
            excluded_keys.add(key)
            per_group[gid]["excluded"].append(row)
            gold_row = gold_rows_by_key.get(key)
            if gold_row and gold_row.get("label", "").strip() == "1" \
                    and gold_row.get("variant_mismatch", "").strip() == "0":
                per_group[gid]["gold_positive_edges"].append(
                    (row["listing_id_a"].strip(), row["listing_id_b"].strip()))
            continue
        v = verdict_for(row)
        out = {
            "pair_id": row["pair_id"].strip(),
            "listing_id_a": row["listing_id_a"].strip(),
            "listing_id_b": row["listing_id_b"].strip(),
            "retailer_a": row["retailer_id_a"].strip(),
            "retailer_b": row["retailer_id_b"].strip(),
            "title_a": row["raw_title_a"].strip(),
            "title_b": row["raw_title_b"].strip(),
            "url_a": row["product_url_a"].strip(),
            "url_b": row["product_url_b"].strip(),
            "normalized_brand": row["normalized_brand_a"].strip(),
            "normalized_category": row["prepared_category_a"].strip(),
            "full_normalized_reference": row["prepared_reference_a"].strip(),
            "provisional_group_id": gid,
            "risk_flags": row.get("risk_flags", "").strip(),
            **{f: "" for f in HUMAN_FIELDS},
            **v,
        }
        reviewed.append(out)
        per_group[gid]["reviewed"].append(out)
        verdict_counts[out["assistant_verdict"]] += 1
        verdict_counts[f"{out['assistant_verdict']}_{out['confidence']}"] += 1

    # --- group-level review (every provisional group) ---
    group_rows: list[dict] = []
    action_counts: Counter = Counter()
    confirm_groups: set[str] = set()
    for g in groups:
        gid = g["provisional_group_id"].strip()
        info = per_group.get(gid, {"reviewed": [], "excluded": [],
                                   "gold_positive_edges": []})
        rev = info["reviewed"]
        diffs = [r for r in rev if r["assistant_verdict"] == "DIFFERENT_VARIANT"]
        sames = [r for r in rev if r["assistant_verdict"] == "SAME_PRODUCT"]
        members = [x.strip() for x in json.loads(g["listing_ids"])]
        dsu = DSU(members)
        for a, b in info["gold_positive_edges"]:
            if a in dsu.parent and b in dsu.parent:
                dsu.union(a, b)
        for r in sames:
            dsu.union(r["listing_id_a"], r["listing_id_b"])
        connected = dsu.connected() if members else False
        conflict_pairs = ";".join(
            f"{r['listing_id_a']}~{r['listing_id_b']}"
            f"[{r['conflicting_attributes']}]" for r in diffs)

        if diffs:
            action = "SPLIT_OR_EXCLUDE_CONFLICT_PAIRS"
            canonical = ""
            note = ("Contains DIFFERENT_VARIANT pair(s); do not confirm the "
                    "group as one product - split/exclude those pairs.")
        elif rev and connected:
            action = "CONFIRM_GROUP_PROPOSED"
            canonical = gid
            confirm_groups.add(gid)
            note = ("All reviewed internal pairs SAME_PRODUCT and members "
                    "connected via SAME + already-confirmed positive edges.")
        elif rev:
            action = "HOLD_DISCONNECTED"
            canonical = ""
            note = ("No DIFFERENT_VARIANT pair, but members are not fully "
                    "connected by SAME_PRODUCT edges; hold for human review.")
        elif info["gold_positive_edges"] and connected:
            action = "ALREADY_LABELED_CONFIRMED_NO_NEW_REVIEW"
            canonical = gid
            note = ("No unlabeled pairs; already covered by confirmed gold "
                    "positive pairs.")
        else:
            action = "NO_REVIEWED_PAIRS"
            canonical = ""
            note = "No pairs to review (singleton or fully excluded without gold-positive cover)."

        action_counts[action] += 1
        group_rows.append({
            "provisional_group_id": gid,
            "normalized_brand": g["normalized_brand"].strip(),
            "normalized_category": g["normalized_category"].strip(),
            "full_normalized_reference": g["full_normalized_reference"].strip(),
            "listing_ids": g["listing_ids"].strip(),
            "retailer_ids": g["retailer_ids"].strip(),
            "listing_count": g["listing_count"].strip(),
            "retailer_count": g["retailer_count"].strip(),
            "total_pair_count": len(rev) + len(info["excluded"]),
            "already_labeled_pair_count": len(info["excluded"]),
            "reviewed_pair_count": len(rev),
            "same_pair_count": len(sames),
            "different_variant_pair_count": len(diffs),
            "low_confidence_same_pair_count":
                sum(1 for r in sames if r["confidence"] == "low"),
            "conflict_pairs": conflict_pairs,
            "connected_by_same_and_gold_positive": "1" if connected else "0",
            "proposed_action": action,
            "proposed_canonical_group_id": canonical,
            **{f: "" for f in HUMAN_FIELDS},
            "review_notes": f"{NOTES_PREFIX} {note} Conflicts: {conflict_pairs or 'none'}",
        })

    # --- projected confirmed products if a human signs all proposed groups ---
    baseline_groups = {gid for gid, info in per_group.items()
                       if info["gold_positive_edges"]}
    projected_groups = baseline_groups | confirm_groups

    summary = {
        "inputs": {
            "exact_key_pairs": str(PAIRS_PATH.relative_to(ROOT)),
            "exact_key_groups": str(GROUPS_PATH.relative_to(ROOT)),
            "gold_sources": {name: gold_per_source[name]
                             for name, _, _, _ in GOLD_SOURCES},
            "gold_union_unique_pairs": len(gold_keys),
        },
        "total_exact_key_pairs": len(pairs),
        "already_labeled_excluded_from_exact_pairs": len(excluded_keys),
        "reviewed_pairs": len(reviewed),
        "same_product": verdict_counts["SAME_PRODUCT"],
        "same_product_high_confidence": verdict_counts["SAME_PRODUCT_high"],
        "same_product_low_confidence_uncertain_unknown_only":
            verdict_counts["SAME_PRODUCT_low"],
        "different_variant": verdict_counts["DIFFERENT_VARIANT"],
        "different_variant_high_confidence": verdict_counts["DIFFERENT_VARIANT_high"],
        "groups_total_provisional": len(groups),
        "groups_with_reviewed_pairs":
            sum(1 for r in group_rows if int(r["reviewed_pair_count"]) > 0),
        "groups_fully_proposed_confirm": action_counts["CONFIRM_GROUP_PROPOSED"],
        "groups_conflicted_split_or_exclude":
            action_counts["SPLIT_OR_EXCLUDE_CONFLICT_PAIRS"],
        "groups_hold_disconnected": action_counts["HOLD_DISCONNECTED"],
        "groups_already_labeled_no_new_review":
            action_counts["ALREADY_LABELED_CONFIRMED_NO_NEW_REVIEW"],
        "groups_no_reviewed_pairs": action_counts["NO_REVIEWED_PAIRS"],
        "baseline_confirmed_canonical_products_in_paires_confirmees":
            len(baseline_canonical_ids),
        "baseline_provisional_groups_touched_by_gold_positives":
            len(baseline_groups),
        "new_groups_added_if_human_signs_all_proposed":
            len(projected_groups) - len(baseline_groups),
        "projected_confirmed_products_if_human_signs_all_same_groups":
            len(projected_groups),
        "projected_definition": (
            "|baseline gold-positive provisional groups UNION fully-proposed "
            "CONFIRM_GROUP_PROPOSED groups|; signing only the new proposals "
            "adds new_groups_added_if_human_signs_all_proposed products. "
            "Human signature fields are blank everywhere (assistant review)."),
        "outputs": {
            "pair_level": str(PAIR_OUT.relative_to(ROOT)),
            "group_level": str(GROUP_OUT.relative_to(ROOT)),
        },
    }

    # --- write outputs ---
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with PAIR_OUT.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=PAIR_FIELDS)
        writer.writeheader()
        writer.writerows(reviewed)
    with GROUP_OUT.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=GROUP_FIELDS)
        writer.writeheader()
        writer.writerows(group_rows)
    SUMMARY_OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"wrote {PAIR_OUT} ({len(reviewed)} rows)")
    print(f"wrote {GROUP_OUT} ({len(group_rows)} rows)")
    print(f"wrote {SUMMARY_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
