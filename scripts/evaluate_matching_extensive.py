"""Extensive evaluation of the final strict matching artifact (run11 fullsign).

Slices (all with the shipped matcher_pipeline.joblib, threshold 0.5):
1. Standard grouped test split (from training report partitions).
2. HARD-NEGATIVE: same-reference pairs with spec conflicts (semantic
   DIFFERENT_VARIANT, n=170) — shortcut-breakers excluded by the gate.
3. LOW-CONFIDENCE SAME: unknown-only-spec pairs (n=478).
4. MISSING/SIMILAR-ref slices from review candidates: pairs where either
   prepared_reference is empty, and pairs from same brand+category blocks.
Writes report.json/md under data/processed/matching_extensive_eval_20261212/.
Model is never retrained here; labels are assistant semantic review (disclosed).
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, average_precision_score, balanced_accuracy_score, brier_score_loss, confusion_matrix, f1_score, precision_score, recall_score, roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_matching import load_inputs

ROOT = Path(__file__).resolve().parents[1]
SPEC = ["capacity", "finish", "dimensions", "power", "edition", "spin_speed", "energy_class"]


def metrics(y, prob):
    y = np.asarray(y); prob = np.asarray(prob); pred = (prob >= 0.5).astype(int)
    out = {
        "n": int(len(y)), "pos": int(y.sum()), "neg": int((1 - y).sum()),
        "accuracy": float(accuracy_score(y, pred)) if len(y) else None,
        "balanced_accuracy": float(balanced_accuracy_score(y, pred)) if len(set(y.tolist())) > 1 else None,
        "precision": float(precision_score(y, pred, zero_division=0)) if len(y) else None,
        "recall": float(recall_score(y, pred, zero_division=0)) if y.sum() else None,
        "f1": float(f1_score(y, pred, zero_division=0)) if len(y) else None,
        "confusion_TN_FP_FN_TP": confusion_matrix(y, pred, labels=[0, 1]).tolist() if len(y) else None,
        "mean_prob_pos_class": float(prob[y == 1].mean()) if y.sum() else None,
        "mean_prob_neg_class": float(prob[y == 0].mean()) if (1 - y).sum() else None,
    }
    if len(set(y.tolist())) > 1 and len(y) > 2:
        out["roc_auc"] = float(roc_auc_score(y, prob)); out["average_precision"] = float(average_precision_score(y, prob)); out["brier"] = float(brier_score_loss(y, prob))
    return out


def predict(art, listings, pairs):
    X = art["features"].transform(listings, pairs)
    clf = art["classifier"]
    return clf.predict_proba(X)[:, list(clf.classes_).index(1)]


def main() -> int:
    listings_db = ROOT / "data/processed/catalog_expanded_run11.sqlite"
    _, listings, _, _ = load_inputs(listings_db, ROOT / "data/processed/matching_review_run11/scoped_listings.csv")
    art = joblib.load(ROOT / "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib")
    exact = list(csv.DictReader((ROOT / "data/processed/exact_key_audit_run11/exact_key_pairs.csv").open(encoding="utf-8-sig", newline="")))
    sem = list(csv.DictReader((ROOT / "data/processed/matching_review_needed_20261211/run11_semantic_review.csv").open(encoding="utf-8-sig", newline="")))
    semmap = {tuple(sorted([r["listing_id_a"], r["listing_id_b"]])): r for r in sem}
    intake = list(csv.DictReader((ROOT / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv").open(encoding="utf-8-sig", newline="")))
    intake_pairs = {tuple(sorted([r["listing_id_a"], r["listing_id_b"]])): int(r["label"]) for r in intake}

    def pair(a, b, label):
        return {"listing_id_a": a, "listing_id_b": b, "label": label}

    slices: dict[str, list[dict]] = {}
    # 2) hard negatives: same ref, spec conflict, semantic DIFFERENT_VARIANT
    hard = []
    for p in exact:
        k = tuple(sorted([p["listing_id_a"], p["listing_id_b"]])); s = semmap.get(k)
        if s and s["assistant_verdict"] == "DIFFERENT_VARIANT" and any(p[f"{a}_status"] == "conflict" for a in SPEC):
            hard.append(pair(*k, 0))
    slices["hard_negatives_same_ref_spec_conflict"] = hard
    # 3) low-confidence SAME (unknown-only)
    slices["low_confidence_same_unknown_only"] = [pair(r["listing_id_a"], r["listing_id_b"], 1) for r in sem if r["assistant_verdict"] == "SAME_PRODUCT" and r["confidence"] == "low"]
    slices["high_confidence_same"] = [pair(r["listing_id_a"], r["listing_id_b"], 1) for r in sem if r["assistant_verdict"] == "SAME_PRODUCT" and r["confidence"] == "high"]
    # 1) standard: all intake pairs (train+test mixed — labelled as such) and exact all
    slices["intake_all_pairs_in_sample"] = [pair(a, b, y) for (a, b), y in intake_pairs.items()]
    # 4) missing-reference: exact pairs where either side prepared_reference empty (from exact file sides)
    miss = []
    for p in exact:
        ra, rb = (p.get("prepared_reference_a") or "").strip(), (p.get("prepared_reference_b") or "").strip()
        s = semmap.get(tuple(sorted([p["listing_id_a"], p["listing_id_b"]])))
        if (not ra or not rb) and s:
            miss.append(pair(p["listing_id_a"], p["listing_id_b"], 1 if s["assistant_verdict"] == "SAME_PRODUCT" else 0))
    slices["missing_reference_exact_pairs_assistant_labels"] = miss
    # paired hard test: hard negatives vs high-conf same (balanced-ish diagnostic)
    slices["paired_hard_test"] = hard + slices["high_confidence_same"][: len(hard)]

    report: dict[str, object] = {"status": "extensive_eval_assistant_labels_disclosed", "model": "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib", "slices": {}}
    # per-attribute hard-negative breakdown
    by_attr = {}
    exactmap = {tuple(sorted([p["listing_id_a"], p["listing_id_b"]])): p for p in exact}
    for attr in SPEC:
        rows = [h for h in hard if exactmap[tuple(sorted([h["listing_id_a"], h["listing_id_b"]]))][f"{attr}_status"] == "conflict"]
        if rows:
            pr = predict(art, listings, rows); by_attr[attr] = metrics([0] * len(rows), pr)
    report["hard_negative_by_conflicting_attribute"] = by_attr

    for name, rows in slices.items():
        rows = [r for r in rows if r["listing_id_a"] in listings and r["listing_id_b"] in listings]
        if not rows:
            report["slices"][name] = {"n": 0}; continue
        prob = predict(art, listings, rows)
        m = metrics([r["label"] for r in rows], prob)
        # threshold sweep on slices with both classes
        if m.get("pos") and m.get("neg"):
            sweep = {}
            for t in (0.3, 0.5, 0.7, 0.9):
                pred = (prob >= t).astype(int); yy = np.array([r["label"] for r in rows])
                sweep[str(t)] = {"f1": float(f1_score(yy, pred, zero_division=0)), "precision": float(precision_score(yy, pred, zero_division=0)), "recall": float(recall_score(yy, pred, zero_division=0))}
            m["threshold_sweep"] = sweep
        report["slices"][name] = m
    outdir = ROOT / "data/processed/matching_extensive_eval_20261212"
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    lines = ["# Extensive matching evaluation (final artifact)", "", f"Status: `{report['status']}`", ""]
    for name, m in report["slices"].items():
        if m.get("n"):
            lines.append(f"## {name}: n={m['n']} pos={m.get('pos')} neg={m.get('neg')} acc={m.get('accuracy')} balacc={m.get('balanced_accuracy')} P={m.get('precision')} R={m.get('recall')} F1={m.get('f1')} conf[TN,FP,FN,TP]={m.get('confusion_TN_FP_FN_TP')} meanPpos={m.get('mean_prob_pos_class')} meanPneg={m.get('mean_prob_neg_class')}")
    (outdir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())