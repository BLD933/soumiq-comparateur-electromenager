# Full-protocol next-check price-drop model (exploratory)

Status: `exploratory_not_validated` · protocol `course_tp2_tp3_grouped_v1` · rule `listing_next_check_10pct_3d_v1`
Selected family: `random_forest`

## Counts
- labeled: 373
- positive: 12
- negative: 361
- train_rows: 299
- train_positive: 9
- test_rows: 74
- test_positive: 3
- distinct_listings: 324
- train_test_listing_overlap: 0

## Train CV (untuned, grouped)

| model | accuracy | balanced acc | F1 | AP | ROC-AUC | Brier | tuned CV F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| dummy_prior | 0.970 | 0.600 | 0.000 | 0.030 | nan | 0.030 | nan |
| logistic_regression | 0.970 | 0.600 | 0.000 | 0.309 | nan | 0.026 | 0.314 |
| random_forest | 0.960 | 0.670 | 0.213 | 0.307 | nan | 0.034 | 0.367 |
| hist_gradient_boosting | 0.964 | 0.672 | 0.213 | 0.349 | nan | 0.031 | 0.213 |

## Test (opened once, grouped holdout)

- accuracy: 0.919
- balanced_accuracy: 0.798
- f1: 0.400
- precision_at_0.5: 0.286
- recall_at_0.5: 0.667
- average_precision: 0.364
- roc_auc: 0.850
- brier: 0.068

Confusion matrix [TN FP; FN TP]: [[66, 5], [1, 2]]

## Permutation importance on test (F1 drop)

- retailer_id: 0.270 ± 0.108
- log_price: 0.024 ± 0.129
- n_prior_checks: 0.000 ± 0.000
- n_prior_valid: 0.000 ± 0.000
- days_since_first_seen: 0.000 ± 0.000
- prev_gap_days: 0.000 ± 0.000
- prev_change_pct: 0.000 ± 0.000
- price_vs_prior_mean_pct: 0.000 ± 0.000
- price_vs_prior_min_pct: 0.000 ± 0.000
- days_since_last_change: 0.000 ± 0.000
- promotion_flag_latest: 0.000 ± 0.000
- category: 0.000 ± 0.000

## Limitations
- Exploratory only: 34 positives total, tiny grouped test fold; metrics unstable, support no buy/wait recommendation.
- No temporal holdout: labeled baselines span only a few December 2026 dates.
- Same-listing next-check target, not the original 15-day cross-retailer market-minimum target.
- promotion_flag_latest is effectively uninformative (missing in snapshot); permutation importance on a tiny test fold is noisy.
- Prices used as recorded in MAD cents; no tax/shipping/promotion normalization.
- Deployed artifact refit on 100% labeled rows with the CV-selected configuration; test metrics describe the train-fit twin, opened once.
