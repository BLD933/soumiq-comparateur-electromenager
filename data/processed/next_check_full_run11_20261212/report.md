# Full-protocol next-check price-drop model (exploratory)

Status: `exploratory_not_validated` · protocol `course_tp2_tp3_grouped_v1` · rule `listing_next_check_10pct_3d_v1`
Selected family: `logistic_regression`

## Counts
- labeled: 416
- positive: 34
- negative: 382
- train_rows: 337
- train_positive: 28
- test_rows: 79
- test_positive: 6
- distinct_listings: 351
- train_test_listing_overlap: 0

## Train CV (untuned, grouped)

| model | accuracy | balanced acc | F1 | AP | ROC-AUC | Brier | tuned CV F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| dummy_prior | 0.917 | 0.500 | 0.000 | 0.083 | 0.500 | 0.077 | nan |
| logistic_regression | 0.958 | 0.754 | 0.667 | 0.764 | 0.940 | 0.040 | 0.667 |
| random_forest | 0.922 | 0.735 | 0.528 | 0.720 | 0.932 | 0.053 | 0.631 |
| hist_gradient_boosting | 0.934 | 0.723 | 0.538 | 0.661 | 0.902 | 0.050 | 0.641 |

## Test (opened once, grouped holdout)

- accuracy: 0.937
- balanced_accuracy: 0.583
- f1: 0.286
- precision_at_0.5: 1.000
- recall_at_0.5: 0.167
- average_precision: 0.648
- roc_auc: 0.954
- brier: 0.045

Confusion matrix [TN FP; FN TP]: [[73, 0], [5, 1]]

## Permutation importance on test (F1 drop)

- price_vs_prior_min_pct: 0.007 ± 0.014
- n_prior_checks: 0.000 ± 0.000
- n_prior_valid: 0.000 ± 0.000
- prev_gap_days: 0.000 ± 0.000
- days_since_last_change: 0.000 ± 0.000
- promotion_flag_latest: 0.000 ± 0.000
- category: 0.000 ± 0.000
- log_price: -0.043 ± 0.086
- retailer_id: -0.044 ± 0.096
- days_since_first_seen: -0.214 ± 0.000
- prev_change_pct: -0.214 ± 0.000
- price_vs_prior_mean_pct: -0.214 ± 0.000

## Limitations
- Exploratory only: 34 positives total, tiny grouped test fold; metrics unstable, support no buy/wait recommendation.
- No temporal holdout: labeled baselines span only a few December 2026 dates.
- Same-listing next-check target, not the original 15-day cross-retailer market-minimum target.
- promotion_flag_latest is effectively uninformative (missing in snapshot); permutation importance on a tiny test fold is noisy.
- Prices used as recorded in MAD cents; no tax/shipping/promotion normalization.
- Deployed artifact refit on 100% labeled rows with the CV-selected configuration; test metrics describe the train-fit twin, opened once.
