"""Matching ablation: reference_equal rule baseline + per-slice test metrics.

Recomputes, from stored run14 v2 test predictions and the scoped-listing
references actually used by the evaluation (matching_review_run11,
2914 eligible), how much of the matching score the identity shortcut
alone explains. No model is retrained; per-pair labels are checked
against the stored predictions before any metric is reported.

Usage:
    python scripts/ablation_matching_run14.py [--output PATH]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from appliance_compare.normalize import normalize_reference

CONFIRMATION = Path("data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run14_v2.csv")
REPORT = Path("data/processed/training_run14_v2_14/report.json")
SCOPED = Path("data/processed/matching_review_run11/scoped_listings.csv")
DEFAULT_OUTPUT = Path("data/processed/matching_ablation_run14.json")


def load_pairs(confirmation: Path, scoped: Path) -> list[dict]:
    refs = {}
    with scoped.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            refs[row["listing_id"]] = normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or ""
    pairs = []
    with confirmation.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            a, b = row["listing_id_a"].strip(), row["listing_id_b"].strip()
            ra, rb = refs.get(a, ""), refs.get(b, "")
            ref_eq = 1 if ra and rb and ra == rb else 0
            char_jac = (len(set(ra) & set(rb)) / len(set(ra) | set(rb))) if ra and rb else 0.0
            missing = a not in refs or b not in refs or not ra or not rb
            pairs.append({"a": a, "b": b, "label": int(row["label"]), "ref_eq": ref_eq,
                          "char_jac": char_jac, "missing_ref": missing})
    return pairs


def metrics(items, predict):
    tp = sum(1 for p in items if p["label"] == 1 and predict(p) == 1)
    fp = sum(1 for p in items if p["label"] == 0 and predict(p) == 1)
    fn = sum(1 for p in items if p["label"] == 1 and predict(p) == 0)
    tn = sum(1 for p in items if p["label"] == 0 and predict(p) == 0)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    tpr = tp / (tp + fn) if tp + fn else 0.0
    tnr = tn / (tn + fp) if tn + fp else 0.0
    return {"n": len(items), "pos": tp + fn, "neg": tn + fp, "TP": tp, "FP": fp, "FN": fn, "TN": tn,
            "precision": round(prec, 4), "recall": round(rec, 4), "F1": round(f1, 4),
            "balanced_acc": round((tpr + tnr) / 2, 4)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmation", type=Path, default=CONFIRMATION)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--scoped", type=Path, default=SCOPED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    pairs = load_pairs(args.confirmation, args.scoped)
    pos = [p for p in pairs if p["label"] == 1]
    neg = [p for p in pairs if p["label"] == 0]

    def rule(p):
        return p["ref_eq"]

    full_rule = metrics(pairs, rule)
    evaluation = json.loads(args.report.read_text(encoding="utf-8"))["matching_evaluation"]
    results = {}
    for name, model in evaluation["models"].items():
        preds = {pr["pair_index"]: pr for pr in model["test"]["predictions"]}
        if not all(pairs[i]["label"] == preds[i]["label"] for i in preds):
            raise ValueError(f"{name}: stored prediction labels do not align with confirmation CSV")
        test_pairs = []
        for i in sorted(preds):
            item = dict(pairs[i])
            item["_pred"] = preds[i]["predicted_label"]
            test_pairs.append(item)

        def mpred(p):
            return p["_pred"]

        hard = [p for p in test_pairs if not p["ref_eq"] and 0.5 > p["char_jac"]]
        results[name] = {
            "test_rule_ref_eq": metrics(test_pairs, rule),
            "test_model_overall": metrics(test_pairs, mpred),
            "test_model_ref_unequal": metrics([p for p in test_pairs if not p["ref_eq"]], mpred),
            "test_model_ref_equal": metrics([p for p in test_pairs if p["ref_eq"]], mpred),
            "test_model_hard_ref_unequal_char_lt_05": metrics(hard, mpred),
        }

    out = {
        "provenance": {
            "confirmation": str(args.confirmation),
            "report": str(args.report),
            "scoped_listings": str(args.scoped),
            "method": "reference_equal rule baseline + stored test predictions sliced by ref_eq/char_jaccard; no retraining",
            "limitation": "ref-unequal test slice contains 0 positives by construction; recall on different-reference positives unmeasured",
        },
        "pairs": len(pairs), "pos": len(pos), "neg": len(neg),
        "pos_ref_eq": sum(p["ref_eq"] for p in pos), "neg_ref_eq": sum(p["ref_eq"] for p in neg),
        "pairs_missing_a_reference": sum(1 for p in pairs if p["missing_ref"]),
        "full_rule_ref_eq": full_rule,
        "models": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
