"""Convert the external15 panel and replay to Moroccan dirham (MAD) only.

The source panel stored EUR, GBP and USD prices. The capstone targets the
Moroccan market, so all prices are converted to MAD using the fixed
Frankfurter rates of 2025-02-07 (scaled by 10,000) and every ``currency``
cell becomes ``MAD``. The conversion is deterministic; it is applied once
to ``panel_all_categories.csv``, ``panel.csv``, ``replay.csv`` and the
retained audit metadata, then ``scripts/filter_retrain_external15.py``
retrains the v5 artifact and refreshes hashes/reports.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TARGET_CURRENCY = "MAD"
FX_DATE = "2025-02-07"
# Frankfurter rates of 2025-02-07 scaled by 10,000: 1 EUR/GBP/USD -> MAD.
RATE_10000 = {"EUR": 103835, "GBP": 124575, "USD": 100109, "MAD": 10000}


def to_mad_cents(cents, currency: str):
    """Convert integer source cents to integer MAD cents, rounding half up."""
    rate = RATE_10000.get(str(currency).strip().upper())
    if rate is None:
        raise ValueError(f"unsupported currency: {currency!r}")
    return (cents * rate + 5000) // 10000


def convert_frame(frame: pd.DataFrame, price_columns: list[str], *, dedupe: bool = False) -> pd.DataFrame:
    if "currency" not in frame.columns:
        raise ValueError("frame has no currency column")
    out = frame.copy()
    currencies = out["currency"].astype(str).str.strip().str.upper()
    unknown = sorted(set(currencies) - set(RATE_10000))
    if unknown:
        raise ValueError(f"unsupported currencies: {unknown}")
    for column in price_columns:
        if column not in out.columns:
            raise ValueError(f"missing price column: {column}")
        values = out[column].astype("int64")
        converted = pd.Series([to_mad_cents(int(v), c) for v, c in zip(values, currencies)],
                              index=out.index, dtype="int64")
        out[column] = converted
    out["currency"] = TARGET_CURRENCY
    if dedupe:
        # Once all currencies are MAD, a product-day must have a single daily
        # minimum. Keep the cheapest shop row (deterministic tie-break).
        sort_columns = ["country", "product_id", "currency", "day",
                        *price_columns, "shop", "name", "category"]
        sort_columns = [c for c in sort_columns if c in out.columns]
        out = (out.sort_values(sort_columns, kind="mergesort")
                  .drop_duplicates(["country", "product_id", "currency", "day"], keep="first"))
    return out.reset_index(drop=True)


def update_audit(path: Path, panel_all_path: Path) -> None:
    audit = json.loads(path.read_text(encoding="utf-8"))
    frame = pd.read_csv(panel_all_path, usecols=["currency"])
    audit.setdefault("contract", {}).setdefault("notes", []).append(
        f"All prices were converted to MAD on {FX_DATE} using fixed Frankfurter rates "
        f"(scaled by 10,000: {RATE_10000}); only {TARGET_CURRENCY} is retained."
    )
    audit["currency_conversion"] = {
        "target": TARGET_CURRENCY,
        "fx_date": FX_DATE,
        "rates_scaled_10000": RATE_10000,
        "rounding": "integer cents, round half up",
    }
    summary = audit.get("panel_summary", {})
    if isinstance(summary, dict):
        summary["currencies"] = {TARGET_CURRENCY: int(summary.get("rows", len(frame)))}
    path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--external-dir", type=Path, default=ROOT / "data/processed/external15")
    parser.add_argument("--audit", type=Path, default=None)
    args = parser.parse_args(argv)
    folder = args.external_dir
    audit_path = args.audit or folder / "audit.json"

    for name, price_columns in (
        ("panel_all_categories.csv", ["price_cents"]),
        ("panel.csv", ["price_cents"]),
    ):
        path = folder / name
        if not path.exists():
            print(f"skip missing {path}")
            continue
        frame = pd.read_csv(path)
        currencies = set(frame["currency"].astype(str).str.strip().str.upper())
        if currencies == {TARGET_CURRENCY} and not frame.duplicated(
                ["country", "product_id", "currency", "day"]).any():
            print(f"{name}: already MAD-only daily minima; skipped")
            continue
        converted = convert_frame(frame, price_columns, dedupe=True)
        converted.to_csv(path, index=False)
        print(f"{name}: {len(frame)} -> {len(converted)} daily-minimum rows in {TARGET_CURRENCY}")

    replay_path = folder / "replay.csv"
    if replay_path.exists():
        replay = pd.read_csv(replay_path)
        replay_currencies = set(replay["currency"].astype(str).str.strip().str.upper())
        if replay_currencies == {TARGET_CURRENCY}:
            print("replay.csv: already MAD-only; skipped")
        else:
            # Replay is regenerated from the converted panel by
            # filter_retrain_external15.py; remove the stale multi-currency file.
            replay_path.unlink()
            print(f"removed stale replay.csv (regenerated in {TARGET_CURRENCY})")

    if audit_path.exists():
        update_audit(audit_path, folder / "panel_all_categories.csv")
        print(f"audit updated: {audit_path}")
    print("done; rerun scripts/filter_retrain_external15.py to refresh model/replay/report hashes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
