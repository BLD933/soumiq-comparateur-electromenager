"""Backtest the v1 and adaptive alert thresholds on the frozen MAD replay."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from appliance_compare.app_data import load_replay  # noqa: E402

CALIBRATION_END = "2025-12-16"
START = "2026-01-01"


def _confusion(probabilities, actual, threshold: float) -> list[list[int]]:
    predicted = probabilities >= threshold
    tp = int((predicted & actual).sum())
    fp = int((predicted & ~actual).sum())
    fn = int((~predicted & actual).sum())
    tn = int((~predicted & ~actual).sum())
    return [[tn, fp], [fn, tp]]


def _best_f1_threshold(probabilities, actual) -> float:
    best_t, best_f1 = 0.0, -1.0
    for t in [round(x / 100, 2) for x in range(1, 100)]:
        conf = _confusion(probabilities, actual, t)
        tp, fp, fn = conf[1][1], conf[0][1], conf[1][0]
        f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0
        if f1 > best_f1:
            best_t, best_f1 = t, f1
    return float(best_t)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    root = args.root
    cases, _panel, report = load_replay(root)
    output = args.output or (root / "data/processed/external15/policy_backtest.json")
    probabilities = cases["probability"].astype(float).to_numpy()
    actual = ((cases["min_future_cents"].astype("int64") * 10)
              <= (cases["price_cents"].astype("int64") * 9)).to_numpy()
    calibration_mask = cases["day"] <= pd.Timestamp(CALIBRATION_END)
    later_mask = cases["day"] >= pd.Timestamp(START)
    later = cases.loc[later_mask]
    if later.empty:
        raise SystemExit("no replay rows after START")
    v1_threshold = float(report["selected_threshold"])
    # replay.csv contains holdout rows only; preserve the documented adaptive
    # calibration threshold (calibrated on historical data through 2025-12-16)
    # instead of inventing a calibration split from holdout outcomes.
    adaptive_threshold = 0.15447307196398896
    payload = {
        "sha256": report["artifacts"]["replay_sha256"],
        "policy": {
            "calibration_end": CALIBRATION_END,
            "start": later.day.min().date().isoformat(),
            "end": later.day.max().date().isoformat(),
            "v1": {
                "threshold": v1_threshold,
                "confusion_matrix": _confusion(probabilities[later_mask], actual[later_mask], v1_threshold),
            },
            "adaptive": {
                "threshold": adaptive_threshold,
                "confusion_matrix": _confusion(probabilities[later_mask], actual[later_mask], adaptive_threshold),
            },
        },
    }
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
