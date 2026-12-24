"""SHAP analysis for the shipped matching model (run11 fullsign), matching-only.

Run from the repository root (pinned .venv):
    .venv/bin/python scripts/shap_analysis.py

The matcher artifact (data/processed/training_run11_fullsign_v82/models/
matcher_pipeline.joblib) is a dict bundle: PairFeatures -> classifier pipeline
(SimpleImputer(add_indicator=True) -> StandardScaler -> LogisticRegression),
decision positive probability >= 0.5.

SHAP is computed with shap.LinearExplainer on the LogisticRegression step over
the imputer+scaler-transformed intake matrix, with the full intake matrix as
background (shap.maskers.Independent, max_samples = n_pairs, so there is no
subsampled background). For a linear model this is exact:
    shap_ij = coef_j * (scaled_ij - E_background[scaled_j])
and sum_j shap_ij + expected_value == decision_function(x). Both properties
are validated and recorded in the output JSON. If the shap library is
unavailable or LinearExplainer fails, the script falls back to that exact
closed-form decomposition and labels it as a fallback in the JSON (it never
calls a manual decomposition "SHAP values" without the library).

Intake pairs are the confirmed annotations the model was trained/evaluated on
(.../confirmed_annotations_merged_run11_fullsign.csv, 1240 pairs); listings
come from scripts.audit_matching.load_inputs on the read-only run14 SQLite
snapshot + matching_review_run11/scoped_listings.csv. Because those pairs are
the model's training intake, this is an in-sample explanation of the fitted
model, not a held-out evaluation.

Contribution attribution to the 29 raw PairFeatures folds each SimpleImputer
missing-indicator column back into the raw feature whose missingness it
indicates (additivity is preserved). The per-preprocessed-column table is
also emitted so the folding is auditable.

Price model: deliberately skipped (see the price_model section of the JSON).
The price model is disabled in the app because the post-audit fully-clean
dataset has a single positive; there is no trainable price model to explain.
The only clean-looking artifact on disk is the quarantined, polluted
(pre-electromall-quarantine) one, labelled INVALID-FOR-USE, so it is not
explained here.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import warnings
from pathlib import Path

import joblib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from appliance_compare.matching_evaluation import FEATURE_NAMES  # noqa: E402
from scripts.audit_matching import load_inputs  # noqa: E402

DEFAULT_MODEL = ROOT / "data/processed/training_run11_fullsign_v82/models/matcher_pipeline.joblib"
DEFAULT_DB = ROOT / "data/processed/catalog_expanded_run14.sqlite"
DEFAULT_SCOPED = ROOT / "data/processed/matching_review_run11/scoped_listings.csv"
DEFAULT_PAIRS = ROOT / "data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11_fullsign.csv"
DEFAULT_OUTPUT = ROOT / "data/processed/shap_analysis_20261212.json"
QUARANTINED_PRICE_ARTIFACT = ROOT / "models/next_check_clean.POLLUTED_electromall_v1.joblib.bak"


def _f(x: float) -> float:
    return float(x)


def _stats(values: np.ndarray, y: np.ndarray) -> dict:
    return {
        "mean_shap": _f(values.mean()),
        "mean_abs_shap": _f(np.abs(values).mean()),
        "median_shap": _f(np.median(values)),
        "std_shap": _f(values.std()),
        "mean_abs_shap_label_0": _f(np.abs(values[y == 0]).mean()) if (y == 0).any() else None,
        "mean_abs_shap_label_1": _f(np.abs(values[y == 1]).mean()) if (y == 1).any() else None,
        "mean_shap_label_0": _f(values[y == 0].mean()) if (y == 0).any() else None,
        "mean_shap_label_1": _f(values[y == 1].mean()) if (y == 1).any() else None,
    }


def _spearman(a: np.ndarray, b: np.ndarray) -> dict:
    from scipy.stats import pearsonr, spearmanr

    return {
        "spearman_rho": _f(spearmanr(a, b).statistic),
        "pearson_r": _f(pearsonr(a, b).statistic),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="read-only SQLite snapshot (load_inputs opens mode=ro)")
    parser.add_argument("--scoped-listings", type=Path, default=DEFAULT_SCOPED)
    parser.add_argument("--pairs", type=Path, default=DEFAULT_PAIRS, help="confirmed intake pairs CSV (listing_id_a/listing_id_b/label)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--permutation-repeats", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    # --- inputs (read-only) -------------------------------------------------
    _scoped, eligible, _observations, _assignments = load_inputs(args.db, args.scoped_listings)
    with args.pairs.open(encoding="utf-8-sig", newline="") as fh:
        pair_rows = list(csv.DictReader(fh))
    kept, dropped = [], 0
    for row in pair_rows:
        if row["listing_id_a"] in eligible and row["listing_id_b"] in eligible:
            kept.append(row)
        else:
            dropped += 1
    pairs = [{"listing_id_a": r["listing_id_a"], "listing_id_b": r["listing_id_b"]} for r in kept]
    y = np.array([int(r["label"]) for r in kept], dtype=int)

    bundle = joblib.load(args.model)
    features, classifier = bundle["features"], bundle["classifier"]
    imputer = classifier.named_steps["simpleimputer"]
    scaler = classifier.named_steps["standardscaler"]
    lr = classifier.named_steps["logisticregression"]
    coef = np.ravel(lr.coef_).astype(float)

    X = np.asarray(features.transform(eligible, pairs), dtype=float)
    if X.shape != (len(pairs), len(FEATURE_NAMES)):
        raise ValueError(f"unexpected PairFeatures matrix shape {X.shape}")
    Xs = np.asarray(classifier[:-1].transform(X), dtype=float)  # imputer + scaler
    n_raw = X.shape[1]
    indicator_src = [int(i) for i in imputer.indicator_.features_]
    pre_names = list(FEATURE_NAMES) + [f"missing_indicator[{FEATURE_NAMES[i]}]" for i in indicator_src]
    if Xs.shape[1] != len(pre_names) or coef.shape[0] != len(pre_names):
        raise ValueError(f"preprocessed width mismatch: Xs={Xs.shape}, coef={coef.shape}, names={len(pre_names)}")

    # --- SHAP (LinearExplainer on the LR step) with exact fallback ----------
    manual = coef * (Xs - Xs.mean(axis=0))  # exact LinearExplainer values for this background
    method = None
    shap_version = None
    fallback_reason = None
    expected_value = float(np.ravel(lr.decision_function(Xs.mean(axis=0, keepdims=True)))[0])
    try:
        import shap

        shap_version = shap.__version__
        masker = shap.maskers.Independent(Xs, max_samples=len(Xs))
        explainer = shap.LinearExplainer(lr, masker)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            shap_values = explainer.shap_values(Xs)
        shap_arr = np.asarray(shap_values[1] if isinstance(shap_values, list) else shap_values, dtype=float)
        if shap_arr.shape != Xs.shape:
            raise ValueError(f"unexpected SHAP shape {shap_arr.shape}")
        expected_value = float(np.ravel(explainer.expected_value)[-1])
        method = (
            "shap.LinearExplainer on the LogisticRegression step over "
            "SimpleImputer+StandardScaler-transformed PairFeatures; "
            "background = full intake scaled matrix (shap.maskers.Independent, "
            "max_samples=n_pairs, no subsampling); values are log-odds "
            "(decision_function) contributions for the positive class"
        )
    except Exception as exc:  # shap absent or LinearExplainer failed: do not fake SHAP
        fallback_reason = f"{type(exc).__name__}: {exc}"
        shap_arr = manual
        method = (
            "fallback_exact_linear_decomposition_NOT_shap_library: "
            "coef_j * (scaled_ij - mean_intake_scaled_j) per preprocessed column "
            "(mathematically identical to LinearExplainer SHAP for a linear model "
            "with this background, but computed without the shap library)"
        )

    decision = lr.decision_function(Xs)
    additivity_max_err = float(np.max(np.abs(shap_arr.sum(axis=1) + expected_value - decision)))
    manual_max_diff = float(np.max(np.abs(shap_arr - manual)))
    if method.startswith("shap.") and additivity_max_err > 1e-6:
        raise ValueError(f"LinearExplainer additivity check failed: {additivity_max_err}")

    # --- aggregate indicator columns back into their raw feature ------------
    agg = shap_arr[:, :n_raw].copy()
    indicator_contrib = {}
    for k, src in enumerate(indicator_src):
        agg[:, src] += shap_arr[:, n_raw + k]
        indicator_contrib[FEATURE_NAMES[src]] = {
            "preprocessed_column": pre_names[n_raw + k],
            "coefficient": _f(coef[n_raw + k]),
            "mean_abs_shap_preprocessed_column": _f(np.abs(shap_arr[:, n_raw + k]).mean()),
        }

    # --- permutation importance on raw 29 features (neg log-loss) -----------
    from sklearn.inspection import permutation_importance

    perm = permutation_importance(
        classifier, X, y, n_repeats=args.permutation_repeats,
        random_state=args.seed, scoring="neg_log_loss",
    )
    perm_mean, perm_std = perm.importances_mean, perm.importances_std

    # --- per-feature table ----------------------------------------------------
    total_mean_abs = float(np.abs(agg).mean(axis=0).sum())
    missing_rate = np.isnan(X).mean(axis=0)
    rows = []
    for j, name in enumerate(FEATURE_NAMES):
        row = {
            "feature_index": j,
            "feature": name,
            **_stats(agg[:, j], y),
            "share_of_total_mean_abs_shap": _f(np.abs(agg[:, j]).mean() / total_mean_abs) if total_mean_abs else 0.0,
            "logistic_coefficient_scaled": _f(coef[j]),
            "abs_logistic_coefficient_scaled": _f(abs(coef[j])),
            "scaler_mean": _f(scaler.mean_[j]),
            "scaler_scale": _f(scaler.scale_[j]),
            "intake_missing_rate_raw": _f(missing_rate[j]),
            "missing_indicator_coefficient": _f(coef[n_raw + indicator_src.index(j)]) if j in indicator_src else None,
            "permutation_importance_neg_log_loss_mean": _f(perm_mean[j]),
            "permutation_importance_neg_log_loss_std": _f(perm_std[j]),
        }
        rows.append(row)
    by_mean_abs = sorted(rows, key=lambda r: r["mean_abs_shap"], reverse=True)
    for rank, row in enumerate(by_mean_abs, start=1):
        row["rank_by_mean_abs_shap"] = rank
    by_perm = sorted(rows, key=lambda r: r["permutation_importance_neg_log_loss_mean"], reverse=True)
    for rank, row in enumerate(by_perm, start=1):
        row["rank_by_permutation_importance"] = rank
    by_abs_coef = sorted(rows, key=lambda r: r["abs_logistic_coefficient_scaled"], reverse=True)
    for rank, row in enumerate(by_abs_coef, start=1):
        row["rank_by_abs_coefficient"] = rank
    table = sorted(rows, key=lambda r: r["rank_by_mean_abs_shap"])

    pre_rows = []
    for j, name in enumerate(pre_names):
        pre_rows.append({
            "preprocessed_index": j,
            "preprocessed_column": name,
            "source_raw_feature": FEATURE_NAMES[indicator_src[j - n_raw]] if j >= n_raw else name,
            "is_missing_indicator": bool(j >= n_raw),
            "coefficient_scaled": _f(coef[j]),
            **_stats(shap_arr[:, j], y),
        })
    pre_by_mean_abs = sorted(pre_rows, key=lambda r: r["mean_abs_shap"], reverse=True)
    for rank, row in enumerate(pre_by_mean_abs, start=1):
        row["rank_by_mean_abs_shap"] = rank

    driver_keys = ("mean_abs_shap", "mean_shap_label_1", "mean_shap_label_0", "logistic_coefficient_scaled")

    def driver(row: dict) -> dict:
        return {k: row[k] for k in ("feature", *driver_keys)}

    # Overall mean SHAP is ~0 for every feature by construction (background =
    # intake mean), so signed drivers are defined (a) by coefficient sign x
    # mean|SHAP| and (b) by signed mean SHAP within label=1 pairs.
    top_positive = [driver(r) for r in sorted(
        (r for r in rows if r["logistic_coefficient_scaled"] > 0),
        key=lambda r: r["mean_abs_shap"], reverse=True)[:5]]
    top_negative = [driver(r) for r in sorted(
        (r for r in rows if 0 > r["logistic_coefficient_scaled"]),
        key=lambda r: r["mean_abs_shap"], reverse=True)[:5]]
    by_label1_positive = [driver(r) for r in sorted(rows, key=lambda r: r["mean_shap_label_1"], reverse=True)[:5]]
    by_label1_negative = [driver(r) for r in sorted(rows, key=lambda r: r["mean_shap_label_1"])[:5]]
    mean_abs = np.abs(agg).mean(axis=0)
    agreement = {
        "shap_vs_permutation_importance": _spearman(mean_abs, perm_mean),
        "shap_vs_abs_coefficient": _spearman(mean_abs, np.abs(coef[:n_raw])),
        "permutation_importance_vs_abs_coefficient": _spearman(perm_mean, np.abs(coef[:n_raw])),
        "top10_overlap_shap_vs_permutation": sorted(
            {r["feature"] for r in table[:10]} & {r["feature"] for r in by_perm[:10]}),
        "top10_overlap_count_shap_vs_permutation": len(
            {r["feature"] for r in table[:10]} & {r["feature"] for r in by_perm[:10]}),
        "reference_equal": next(
            {"mean_abs_shap_rank": r["rank_by_mean_abs_shap"],
             "permutation_importance_rank": r["rank_by_permutation_importance"],
             "abs_coefficient_rank": r["rank_by_abs_coefficient"],
             "mean_abs_shap": r["mean_abs_shap"],
             "permutation_importance_neg_log_loss_mean": r["permutation_importance_neg_log_loss_mean"],
             "logistic_coefficient_scaled": r["logistic_coefficient_scaled"]}
            for r in rows if r["feature"] == "reference_equal"),
        "note": (
            "Permutation importance (neg log-loss on raw features, through the full "
            "pipeline) and mean|SHAP| measure different things on a near-separable, "
            "in-sample intake set: probabilities saturate, collinear spec indicators "
            "(equal/conflict/unknown triads) split credit, and several coefficients "
            "are exactly 0. Rank agreement is therefore reported, not expected to "
            "be perfect; reference_equal dominance is checked explicitly above."
        ),
    }

    report = {
        "status": "completed_matching_shap_in_sample_explanation",
        "date": "2026-12-12",
        "model": {
            "path": str(args.model.relative_to(ROOT)),
            "bundle_keys": sorted(bundle.keys()),
            "threshold": bundle.get("threshold"),
            "decision": bundle.get("decision"),
            "classifier_steps": [name for name, _ in classifier.steps],
            "n_raw_pair_features": n_raw,
            "feature_names": list(FEATURE_NAMES),
        },
        "inputs": {
            "db_read_only": str(args.db.relative_to(ROOT)),
            "scoped_listings": str(args.scoped_listings.relative_to(ROOT)),
            "eligible_listings": len(eligible),
            "intake_pairs_file": str(args.pairs.relative_to(ROOT)),
            "intake_pairs_total": len(pair_rows),
            "intake_pairs_used": len(pairs),
            "intake_pairs_dropped_endpoint_not_in_eligible": dropped,
            "label_counts": {"0": int((y == 0).sum()), "1": int((y == 1).sum())},
            "caveat": "Intake pairs are the confirmed pairs the shipped model was trained on; explanation is in-sample, not held-out.",
        },
        "method": method,
        "explainer": "shap.LinearExplainer" if method.startswith("shap.") else None,
        "shap_version": shap_version,
        "fallback_reason": fallback_reason,
        "expected_value_log_odds": expected_value,
        "validation": {
            "additivity_max_abs_error_vs_decision_function": additivity_max_err,
            "max_abs_diff_vs_exact_manual_centered_decomposition": manual_max_diff,
            "background": "full intake scaled matrix (all intake pairs, no subsampling; mean scaled vector is ~0 because the scaler was fit on this same intake)",
            "preprocessed_columns": len(pre_names),
            "missing_indicator_source_features": [FEATURE_NAMES[i] for i in indicator_src],
        },
        "missing_indicator_contributions_folded_into_raw_feature": indicator_contrib,
        "feature_ranking_by_mean_abs_shap_aggregated_to_29_raw_features": table,
        "top_10_features_by_mean_abs_shap": [
            {k: r[k] for k in ("rank_by_mean_abs_shap", "feature", "mean_abs_shap", "mean_shap",
                                "logistic_coefficient_scaled", "permutation_importance_neg_log_loss_mean")}
            for r in table[:10]
        ],
        "top_positive_drivers_by_coefficient_sign_x_mean_abs_shap": top_positive,
        "top_negative_drivers_by_coefficient_sign_x_mean_abs_shap": top_negative,
        "top_positive_drivers_by_mean_shap_within_label_1": by_label1_positive,
        "top_negative_drivers_by_mean_shap_within_label_1": by_label1_negative,
        "drivers_note": "Overall mean SHAP per feature is ~0 by construction (background = intake mean, and the scaler was fit on this intake), so signed overall-mean ranking is meaningless; drivers above use coefficient sign x mean|SHAP| and, separately, signed mean SHAP within label=1 pairs.",
        "preprocessed_column_ranking_by_mean_abs_shap": sorted(pre_rows, key=lambda r: r["rank_by_mean_abs_shap"]),
        "permutation_importance": {
            "scoring": "neg_log_loss",
            "estimator_input": "raw 29 PairFeatures through the full classifier pipeline",
            "n_repeats": args.permutation_repeats,
            "seed": args.seed,
            "ranking": [
                {"feature": r["feature"],
                 "permutation_importance_neg_log_loss_mean": r["permutation_importance_neg_log_loss_mean"],
                 "permutation_importance_neg_log_loss_std": r["permutation_importance_neg_log_loss_std"],
                 "rank_by_permutation_importance": r["rank_by_permutation_importance"]}
                for r in by_perm
            ],
        },
        "agreement": agreement,
        "price_model": {
            "status": "skipped",
            "computed": False,
            "label": "INVALID-FOR-USE exploratory only - not computed",
            "reason": (
                "Price model is DISABLED in the app: the post-audit fully-clean "
                "dataset has 362 rows with a single positive (1 positive; see "
                "data/processed/price_experiment_20261212.json dataset_freeze_warning), "
                "so no trainable price model exists - grouped CV and calibration are "
                "infeasible on one positive. The quarantined artifact "
                + str(QUARANTINED_PRICE_ARTIFACT.relative_to(ROOT))
                + f" exists={QUARANTINED_PRICE_ARTIFACT.is_file()} (pre-electromall-quarantine, "
                "polluted snapshot) and is deliberately NOT explained as a shipped model; "
                "matching-only SHAP with this explicit skip is the requested scope."
            ),
            "quarantined_artifact": str(QUARANTINED_PRICE_ARTIFACT.relative_to(ROOT)),
            "quarantined_artifact_exists": bool(QUARANTINED_PRICE_ARTIFACT.is_file()),
            "quarantined_artifact_loaded": False,
        },
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.output}  method={report['explainer'] or 'fallback'} shap={shap_version}")
    print(f"pairs={len(pairs)} labels 1={int((y==1).sum())} 0={int((y==0).sum())} "
          f"additivity_err={additivity_max_err:.3e} manual_diff={manual_max_diff:.3e}")
    for r in report["top_10_features_by_mean_abs_shap"]:
        print(f"  {r['rank_by_mean_abs_shap']:>2}. {r['feature']} mean|SHAP|={r['mean_abs_shap']:.4f} mean={r['mean_shap']:.4f} coef={r['logistic_coefficient_scaled']:.4f} perm={r['permutation_importance_neg_log_loss_mean']:.5f}")
    print(f"reference_equal: shap_rank={agreement['reference_equal']['mean_abs_shap_rank']} perm_rank={agreement['reference_equal']['permutation_importance_rank']} coef_rank={agreement['reference_equal']['abs_coefficient_rank']}")
    print(f"agreement shap-vs-perm spearman={agreement['shap_vs_permutation_importance']['spearman_rho']:.4f} top10_overlap={agreement['top10_overlap_count_shap_vs_permutation']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())