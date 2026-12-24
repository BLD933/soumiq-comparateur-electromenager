# Overlap-prioritized catalogue expansion

## Result and comparable counts

The bounded expansion produced 1,087 new accepted retailer listings in `data/processed/catalog_overlap.sqlite`. The original databases were not modified.
The comparison below uses the fresh strict baseline export, not the older legacy
571-listing baseline. Listings are not canonical products.

| Metric | Strict baseline | Expanded snapshot |
| --- | ---: | ---: |
| Evidence-gated accepted listings | 570 | 1,657 |
| Positive-priced listings | 462 | 1,076 |
| Available positive-priced offers | 461 | 1,064 |
| Provisional exact-key groups, all accepted listings | 85 | 345 |
| Provisional exact-key groups, positive-priced listings only | 59 | 211 |
| Provisional exact-key groups, available positive-priced offers only | 58 | 209 |
| Independently confirmed cross-retailer products | 0 | 0 |
| Known 15-day price-drop outcomes | 0 | 0 |

The 1,200-priced-listing objective remains **124 short**. Accepted listings exceed
1,200 only because acceptance also preserves 581 listings without a positive
current price. No older-price fallback or zero imputation is used. Twelve priced
listings have unknown availability; they are not usable offers.

## Retailer and category coverage

| Retailer | Accepted listings | Positive-priced listings | Available positive-priced offers |
| --- | ---: | ---: | ---: |
| Electro Bousfiha | 94 | 73 | 73 |
| ElectroKoban | 0 | 0 | 0 |
| Electromall | 742 | 533 | 521 |
| Electroplus | 206 | 124 | 124 |
| SWITCH Electro | 237 | 236 | 236 |
| Tangerois | 378 | 110 | 110 |

The positive-priced subset contains 291 refrigerators, 194 dishwashers, 211 ovens,
and 380 washing machines. Cookers and comparator aggregates are excluded from
these offer and overlap counts. Online availability is not verified branch stock.

## Collection outcomes and limits

The inventory contains 18,551 discovered URLs, including 2,585 eligible category
candidates and 2,270 new prioritized seeds. Coverage is incomplete, not a full
retailer-catalogue claim. The bounded pass attempted 1,650 seeds: 1,087 accepted,
23 scope-excluded and 540 failed collection or primary-offer gates. The ceiling
left 620 Electromall seeds unattempted; no additional pass was started.

ElectroKoban contributed no accepted offers: 532 attempts exposed explicit
tax-exclusive prices and four had no unambiguous primary offer. Four other
attempts failed primary-offer parsing across the remaining retailers. The collector
returned exit code 2 for this partial result, not complete success.

Fourteen existing scoped listings remain quarantined: 12 explicit tax-exclusive
offers, one latest HTTP-404 failure and one raw-title/identity discrepancy. No
quarantined record contributes to accepted-offer counts. The parser excludes
explicit HT but cannot independently establish TTC treatment where sources are
silent; no tax-inclusive values are invented.

Discovery provenance retains 378 requests and 180 HTTP failures, four unadvertised
sitemap probes, and 62 SWITCH Electro endpoint requests retrospectively disallowed
by saved robots rules. That run preceded robots enforcement and guessed-probe
removal. The current harvester is hardened, but this does not retroactively make
the earlier ledger compliant. No prioritized product seed was disallowed by the
saved robots rules. Product-response metadata has no query-bearing requested or
response URLs. Query-bearing discovery locations were excluded, not rewritten.

## Matching interpretation

The all-accepted audit contains 673 cross-retailer exact-key pairs, including 88
with known variant conflicts; all 673 retain at least one unknown compared
attribute. The priced-only cohort contains 337 exact-key pairs, including 43
known-conflict pairs. These are review candidates, not equivalent-product claims.
The two seeded 100-pair review exports remain unlabelled selections, not measured
precision/recall or independent human gold. Existing canonical assignments were
preserved; no new assignments, human labels, historical outcomes, models or
application changes were created.

## Artifacts and verification

- Positive-price CSV: `data/processed/overlap_catalog/priced_primary_offer_listings.csv`.
- All accepted listings, scoped ledger, quality/quarantine ledger and review candidates: `data/processed/overlap_catalog/`.
- All eight raw SQLite tables as CSV: `data/processed/overlap_catalog/raw_tables/`.
- Exact-key groups, pairs, evidence and review samples: `data/processed/exact_key_audit_overlap/`.
- Cohort definitions/counts: `strict_baseline_cohorts.json` and `strict_final_cohorts.json` beside this report.
- Collection outcomes: `collection_report.json` beside this report.
- Integrity proof: `final_validation.json` beside this report.

Integrity verification passed: all seven recorded input hashes are unchanged;
all earlier rows across eight tables are preserved; every raw CSV header/row
matches the staging database; SQLite integrity and foreign keys pass; all 1,651
retained raw-response metadata/body pairs and 1,657 accepted-offer evidence hashes
verify. The priced CSV exactly equals the positive-price subset of accepted rows.
The read-only validator increased its CSV field-size limit to handle retained raw
fields exceeding Python's default 131,072-character limit.

Targeted verification after the final source changes:

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 .venv/bin/python -m unittest tests.test_harvest_catalog_urls tests.test_primary_offers tests.test_audit_matching -v
```

**Result: 33 tests passed (0.424 seconds).** No full suite, new archive probe,
publication, deployment or additional collection was performed for this pass.
