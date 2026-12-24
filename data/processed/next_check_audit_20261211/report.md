# Next-Day Price-Drop Audit (Exploratory)

## Scope
- Database: `/home/bld/Courses_Vault/40-Data-and-Databases/Data-Science/project/data/processed/catalog_expanded_run2.sqlite`
- Table: `price_observations` (opened read-only, only SELECT)
- Kind: same merchant listing, baseline -> immediately next recorded day

## Counts
- Observation rows: 2835
- Distinct listings: 2024
- Distinct dates: 5
- Daily latest rows (latest per listing/day): 2473
- Listings with >= 2 observed dates: 360
- Listings with >= 2 valid available prices: 204

## Classification
- Baseline rows (available, valid price, has a next recorded day): 284
- Comparable next-check rows (available -> available, gap <= 3 days): 269
- Positive (drop >= 10%, inclusive): 34
- Negative (drop < 10%): 235
- Unknown (not comparable): 15

### Unknown reasons
- next_not_available_or_invalid: 15

### Gap distribution (comparable pairs, calendar days)

| gap_days | rows |
|----------|------|
| 1 | 102 |
| 2 | 80 |
| 3 | 87 |

## Date range (observed_at_utc)
- Min: 2026-12-01
- Max: 2026-12-10

## Rule
- Threshold: 10% lower, inclusive.
- Integer cents: `next_price_cents * 100 <= baseline_price_cents * 90`.
- Maximum gap between consecutive recorded dates: 3 days.
- Missing/invalid/unavailable/unknown/collection_failed or gap > 3 days: unknown, never negative.

## Status
- `exploratory_supported_not_original_15d`
- Rule: exploratory_insufficient_for_modeling if fewer than 100 comparable pairs OR fewer than 20 positives OR fewer than 20 negatives; otherwise exploratory_supported_not_original_15d

## Limitations
- Read-only audit of one database snapshot; no writes to the database.
- Same merchant listing only; not cross-retailer market minima.
- Pairs connect consecutive recorded dates only; no day is skipped and no missing day is imputed.
- Only available -> available pairs with valid integer-cent prices are comparable; missing, invalid, unavailable, unknown, collection_failed, or gap > 3 calendar days are unknown, never negative.
- The observation span covers only a few distinct dates (see date_range); several consecutive listings are separated by gaps above the 3-day maximum.
- This is an exploratory next-check audit. It does not validate the assignment's original 15-day market-minimum target and supports no price-drop model, probability, threshold, or buy/wait recommendation.
- Prices are used exactly as recorded in MAD cents; no tax, shipping, promotion or currency normalization is applied.

This audit does not validate the assignment's original 15-day market-minimum target.
