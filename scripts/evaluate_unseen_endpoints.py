#!/usr/bin/env python3
"""Offline unseen-endpoint test for shipped run11 matcher (no network, no edits to model).

Unseen = eligible listing (run11 load_inputs) whose id is NOT an endpoint of any pair in
confirmed_annotations_merged_run11_fullsign.csv (1240 pairs).
Sets (all cross-retailer, >=1 unseen endpoint, deterministic cap 200/set, disjoint):
 A exact-key SAME (label 1): same complete exact_key, no spec conflict in comparison()
 B near-ref DIFFERENT (label 0): same brand+category, refs differ, Levenshtein<=2
 C same-ref spec-conflict DIFFERENT (label 0): same complete exact_key but comparison()
   flags a spec-attribute conflict.
A and C partition the exact-key candidate pool by spec-conflict status (clean positives
vs conflicted), matching how training positives were audited (no conflicts allowed).
"""
import csv, json, sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from appliance_compare.normalize import normalize_reference  # noqa: E402
from scripts.audit_matching import ATTRIBUTES, comparison, exact_key, load_inputs  # noqa: E402

DB = ROOT / "data/processed/catalog_expanded_run11.sqlite"
SCOPED = ROOT / "data/processed/matching_review_run11/scoped_listings.csv"
CONFIRMED = ROOT / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv"
MODEL = ROOT / "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib"
OUT = ROOT / "data/processed/fresh_test_eval2_20261212.json"
CAP = 200
SPEC_CONFLICT_PREFIXES = set(ATTRIBUTES)


def lev(a, b):
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 99
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def spec_conflicts(flags):
    return sorted(f for f in flags if f.endswith("_conflict") and f[:-9] in SPEC_CONFLICT_PREFIXES)


def cap_round_robin(pairs_with_key, cap=CAP):
    """Deterministic cap: sort pairs, round-robin across group keys for diversity."""
    groups = defaultdict(list)
    for item in pairs_with_key:
        groups[item[0]].append(item)
    for k in groups:
        groups[k].sort(key=lambda x: (x[1], x[2]))
    keys = sorted(groups)
    out, idx = [], 0
    while len(out) < cap:
        progressed = False
        for k in keys:
            if idx < len(groups[k]) and len(out) < cap:
                out.append(groups[k][idx]); progressed = True
        if not progressed:
            break
        idx += 1
    return out


def main():
    _, eligible, _, _ = load_inputs(DB, SCOPED)
    with CONFIRMED.open(encoding="utf-8-sig", newline="") as fh:
        confirmed = list(csv.DictReader(fh))
    training_endpoints = {r["listing_id_a"] for r in confirmed} | {r["listing_id_b"] for r in confirmed}
    unseen = {lid for lid in eligible if lid not in training_endpoints}

    keys = {lid: exact_key(row) for lid, row in eligible.items()}

    # --- candidate generation ---
    exact_groups = defaultdict(list)
    brandcat_groups = defaultdict(list)
    for lid, row in eligible.items():
        k = keys[lid]
        if all(k):
            exact_groups[k].append(lid)
        if k[0] and k[1] and k[2]:
            brandcat_groups[(k[0], k[1])].append(lid)

    candA, candC = [], []  # (groupkey, a, b)
    for k, members in exact_groups.items():
        for a, b in combinations(sorted(members), 2):
            if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
                continue
            if a not in unseen and b not in unseen:
                continue
            _, flags = comparison(eligible[a], eligible[b])
            (candC if spec_conflicts(flags) else candA).append((k, a, b))

    candB = []
    for (brand, cat), members in brandcat_groups.items():
        by_ref = defaultdict(list)
        for lid in members:
            by_ref[keys[lid][2]].append(lid)
        refs = sorted(by_ref)
        for i, ra in enumerate(refs):
            for rb in refs[i + 1:]:
                if lev(ra, rb) > 2:
                    continue
                for a in sorted(by_ref[ra]):
                    for b in sorted(by_ref[rb]):
                        if eligible[a]["retailer_id"] == eligible[b]["retailer_id"]:
                            continue
                        if a not in unseen and b not in unseen:
                            continue
                        x, y = sorted((a, b))
                        candB.append(((brand, cat), x, y))

    sets = {
        "A_exact_key_same": (cap_round_robin(candA), 1, len(candA)),
        "B_near_ref_different": (cap_round_robin(candB), 0, len(candB)),
        "C_same_ref_spec_conflict_different": (cap_round_robin(candC), 0, len(candC)),
    }

    import joblib
    bundle = joblib.load(MODEL)
    features, classifier = bundle["features"], bundle["classifier"]
    classes = [int(c) for c in classifier.classes_]
    pos_idx = classes.index(1)
    threshold = float(bundle.get("threshold", 0.5))

    def describe(lid):
        r = eligible[lid]; k = keys[lid]
        return {"listing_id": lid, "retailer_id": r.get("retailer_id", ""),
                "title": r.get("raw_title", ""), "brand": k[0], "category": k[1], "reference": k[2],
                "unseen_endpoint": lid in unseen}

    report_sets, all_errors = {}, []
    for name, (sel, label, cand_total) in sets.items():
        pairs = [{"listing_id_a": a, "listing_id_b": b} for _, a, b in sel]
        probs = []
        errors = []
        if pairs:
            X = features.transform(eligible, pairs)
            probs = [float(p) for p in classifier.predict_proba(X)[:, pos_idx]]
        tp = fp = tn = fn = 0
        for (_, a, b), p in zip(sel, probs):
            pred = 1 if p >= threshold else 0
            if label == 1 and pred == 1: tp += 1
            elif label == 1 and pred == 0: fn += 1
            elif label == 0 and pred == 1: fp += 1
            else: tn += 1
            if pred != label:
                _, flags = comparison(eligible[a], eligible[b])
                err = {"set": name, "label": label, "predicted": pred, "probability": round(p, 6),
                       "a": describe(a), "b": describe(b),
                       "spec_conflicts": spec_conflicts(flags), "flags": flags}
                errors.append(err); all_errors.append(err)
        n = len(pairs)
        report_sets[name] = {
            "label": label, "candidate_pairs_before_cap": cand_total, "n": n,
            "accuracy": round((tp + tn) / n, 6) if n else None,
            "TP": tp, "FP": fp, "TN": tn, "FN": fn,
            "mean_probability": round(sum(probs) / n, 6) if n else None,
            "errors": errors,
        }

    unseen_by_retailer = Counter(eligible[l]["retailer_id"] for l in unseen)
    report = {
        "status": "completed_offline_unseen_endpoint_test",
        "model": "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib",
        "classifier_classes": classes, "positive_index": pos_idx, "threshold": threshold,
        "decision": bundle.get("decision"),
        "definition": {
            "eligible_source": "load_inputs(catalog_expanded_run11.sqlite, matching_review_run11/scoped_listings.csv)",
            "confirmed_pairs": len(confirmed),
            "training_endpoint_count": len(training_endpoints),
            "unseen_definition": "eligible listing id not among confirmed-pair endpoints (practical proxy; exact PairFeatures-fit endpoint set not reconstructable)",
        },
        "counts": {
            "eligible_listings": len(eligible),
            "training_endpoint_listings_in_eligible": len(training_endpoints & set(eligible)),
            "unseen_listings_total": len(unseen),
            "unseen_by_retailer": dict(sorted(unseen_by_retailer.items())),
            "unseen_with_complete_exact_key": sum(1 for l in unseen if all(keys[l])),
            "eligible_by_retailer": dict(sorted(Counter(r["retailer_id"] for r in eligible.values()).items())),
        },
        "methodology": {
            "cap_per_set": CAP,
            "cap_method": "deterministic round-robin across sorted group keys (exact_key for A/C, brand+category for B), pairs sorted by (id_a,id_b) within group",
            "A": "same complete exact_key (brand+category+full ref), cross-retailer, >=1 unseen, no spec-conflict flag from comparison()",
            "B": "same brand+category, refs differ with Levenshtein<=2, cross-retailer, >=1 unseen",
            "C": "same complete exact_key but comparison() reports a spec-attribute conflict (capacity/finish/dimensions/power/edition/spin_speed/energy_class); disjoint from A",
            "overlap_between_sets": "none by construction (B refs differ; A/C partition exact-key pool by spec conflict)",
        },
        "sets": report_sets,
        "overall": {
            "n": sum(s["n"] for s in report_sets.values()),
            "correct": sum(s["TP"] + s["TN"] for s in report_sets.values()),
            "accuracy": round(sum(s["TP"] + s["TN"] for s in report_sets.values()) /
                              max(1, sum(s["n"] for s in report_sets.values())), 6),
            "FP": sum(s["FP"] for s in report_sets.values()),
            "FN": sum(s["FN"] for s in report_sets.values()),
            "mean_probability": round(sum(e.get("probability", 0) for s in report_sets.values() for e in []) or
                                       sum(s["mean_probability"] * s["n"] for s in report_sets.values() if s["mean_probability"] is not None) /
                                       max(1, sum(s["n"] for s in report_sets.values())), 6) if any(s["n"] for s in report_sets.values()) else None,
        },
        "limitations": [
            "PROVISIONAL LABELS: exact-key pairs (A label 1, C label 0) use the same construction as training positives/negatives (exact full reference identity; training positives additionally required no spec conflict) — this measures endpoint-generalisation to listings never used as training-pair endpoints, NOT performance on independent gold labels.",
            "B labels assume near-identical references (edit<=2) within brand+category are different products; some may be reference typos for the same product, which would count against the model.",
            "C labels assume any spec conflict between same-ref listings means different products/variants; a listing data error could make a true same-product pair a C 'different' pair.",
            "TF-IDF in shipped PairFeatures was fit only on training endpoints, so unseen titles may be partially out-of-vocabulary — that is part of what this test measures.",
            "Unseen defined by confirmed-pair endpoints only; a listing could still have contributed via other training artefacts (e.g. exploratory pairs) not in this file.",
        ],
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "errors"} for k, v in report_sets.items()}, indent=2))
    print("unseen:", len(unseen), dict(sorted(unseen_by_retailer.items())))
    print("overall:", report["overall"])
    print("written:", OUT)


if __name__ == "__main__":
    main()
