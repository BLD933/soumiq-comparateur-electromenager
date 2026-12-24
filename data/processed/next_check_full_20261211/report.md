# Full-protocol next-check price-drop model (exploratory)

Status: `exploratory_not_validated` · protocol `course_tp2_tp3_grouped_v1` · rule `listing_next_check_10pct_3d_v1`
Selected family: `hist_gradient_boosting`

## Counts
- labeled: 269
- positive: 34
- negative: 235
- train_rows: 211
- train_positive: 26
- test_rows: 58
- test_positive: 8
- distinct_listings: 204
- train_test_listing_overlap: 0

## Train CV (untuned, grouped)

| model | accuracy | balanced acc | F1 | AP | ROC-AUC | Brier | tuned CV F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| dummy_prior | 0.877 | 0.500 | 0.000 | 0.123 | 0.500 | 0.108 | nan |
| logistic_regression | 0.938 | 0.745 | 0.639 | 0.732 | 0.930 | 0.057 | 0.639 |
| random_forest | 0.915 | 0.790 | 0.625 | 0.788 | 0.961 | 0.060 | 0.611 |
| hist_gradient_boosting | 0.919 | 0.749 | 0.597 | 0.722 | 0.932 | 0.063 | 0.670 |

## Test (opened once, grouped holdout)

- accuracy: 0.879
- balanced_accuracy: 0.667
- f1: 0.462
- precision_at_0.5: 0.600
- recall_at_0.5: 0.375
- average_precision: 0.551
- roc_auc: 0.860
- brier: 0.090

Confusion matrix [TN FP; FN TP]: [[48, 2], [5, 3]]

## Permutation importance on test (F1 drop)

- log_price: 0.307 ± 0.131
- n_prior_checks: 0.101 ± 0.136
- retailer_id: 0.068 ± 0.075
- n_prior_valid: 0.000 ± 0.000
- prev_gap_days: 0.000 ± 0.000
- prev_change_pct: 0.000 ± 0.000
- price_vs_prior_mean_pct: 0.000 ± 0.000
- price_vs_prior_min_pct: 0.000 ± 0.000
- days_since_last_change: 0.000 ± 0.000
- promotion_flag_latest: 0.000 ± 0.000
- category: 0.000 ± 0.000
- days_since_first_seen: -0.015 ± 0.019

## Limitations
- Exploratory only: 34 positives total, tiny grouped test fold; metrics unstable, support no buy/wait recommendation.
- No temporal holdout: labeled baselines span only a few December 2026 dates.
- Same-listing next-check target, not the original 15-day cross-retailer market-minimum target.
- promotion_flag_latest is effectively uninformative (missing in snapshot); permutation importance on a tiny test fold is noisy.
- Prices used as recorded in MAD cents; no tax/shipping/promotion normalization.
- Deployed artifact refit on 100% labeled rows with the CV-selected configuration; test metrics describe the train-fit twin, opened once.
