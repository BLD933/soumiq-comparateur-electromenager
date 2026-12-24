# Exploratory next-check price-drop model

Status: `exploratory_not_validated` (not validated for buy/wait decisions).

- Target: next recorded check price drop of at least 10% (next_price_cents * 10 denominator rule via drop_fraction=0.90) within max_gap_days=3
- Rule version: `listing_next_check_10pct_3d_v1`
- Database: `data/processed/catalog_expanded_run2.sqlite`
- Selected (refit) model: `logistic_regression`

## Counts

- total_baselines: 2473
- labeled_rows: 269
- positive: 34
- negative: 235
- unknown_rows: 2204
- distinct_listings_total: 2024
- distinct_listings_labeled: 204
- distinct_listings_positive: 31
- distinct_listings_negative: 186

## Dates

- baseline_date_labeled: 2026-12-01 to 2026-12-03
- next_check_date_labeled: 2026-12-02 to 2026-12-04
- baseline_date_all: 2026-12-01 to 2026-12-10

## Out-of-fold metrics (StratifiedGroupKFold by listing_id, pooled OOF)

| model | AP | ROC-AUC | Brier | P@0.5 | R@0.5 | F1@0.5 |
|---|---:|---:|---:|---:|---:|---:|
| dummy_prior | 0.1131 | 0.4429 | 0.1107 | 0.0000 | 0.0000 | 0.0000 |
| logistic_regression | 0.6696 | 0.8843 | 0.0639 | 1.0000 | 0.4706 | 0.6400 |
| hist_gradient_boosting | 0.7089 | 0.9078 | 0.0666 | 0.6667 | 0.4706 | 0.5517 |

## Limitations

- Exploratory only (status exploratory_not_validated): tiny labeled sample with very few positives; metrics are unstable and support no buy/wait recommendation.
- Same-listing next-recorded-check target only, not the original 15-day cross-retailer market-minimum target; no canonical product identity is inferred.
- Database snapshot spans only a few dates; temporal drift, seasonality, and future retailer behaviour are untested. No holdout by time was performed.
- Only available-to-available pairs with valid positive integer-cent prices and gap of at most 3 days are labeled; all other baselines are unknown and excluded from training.
- Preprocessing (median/constant imputation, scaling, one-hot) is fit on training folds only for OOF metrics; final pipeline is refit on all labeled rows.
- promotion_flag is missing in this snapshot, so promotion_flag_latest is effectively uninformative here.
- Prices are used exactly as recorded in MAD cents; no tax, shipping, promotion, or currency normalization is applied.
- Listing metadata is joined as recorded stable listing fields only; no title/url features are used.
