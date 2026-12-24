# Data feasibility — 2026-12-04

## Decision

**Data-only expansion and bounded top-up completed with partial collection failures. The original and first staged catalogs are preserved. The latest stage has separate raw table CSVs, primary-parser-accepted listings, and unlabelled matching/audit queues. The required validated matched-product and historical-outcome coverage is not achieved.**

Enabled sources: Electro Bousfiha, Tangerois, SWITCH Electro, Electroplus, ElectroKoban, Electromall, and the leprix comparator. Collection relies on user-reported school permission, not independently reviewed written authorization. Existing canonical assignments cover 8 listings across 2 retailer pairs; this refresh did not create or validate matches.

Data-only phase. No application, modeling, or deployment work this session.

## Original catalog refresh (unchanged)

| Source | Raw listings | All observation records | Parsed on December 4 | Failed on December 4 | Distinct observed UTC dates |
|--------|--------------|-------------------------|----------------------|----------------------|-----------------------------|
| electro_bousfiha | 6 | 74 | 5 | 1 | 2026-12-01, 02, 03, 04 (4 dates) |
| tangerois | 7 | 75 | 7 | 0 | 2026-12-01, 02, 03, 04 (4 dates) |
| switch_electro | 81 | 242 | 80 | 1 | 2026-12-01, 03, 04 (3 dates) |
| electroplus | 60 | 210 | 60 | 0 | 2026-12-01, 03, 04 (3 dates) |
| electrokoban | 27 | 162 | 27 | 0 | 2026-12-02, 03, 04 (3 dates) |
| electromall | 50 | 150 | 49 | 1 | 2026-12-02, 04 (2 dates) |
| leprix | 129 | 258 | 129 | 0 | 2026-12-01, 04 (2 dates) |

The refresh added **360 check records: 357 parsed and 3 collection failures**. Parsed outcomes comprise 192 available offers, 35 unavailable listings, and 130 unknown-availability observations; 129 of the latter are comparator aggregates, not verified retailer stock. Counts of observations are not counts of distinct products.

Observation dates: 2026-12-01 (282 records), 2026-12-02 (172), 2026-12-03 (357), and 2026-12-04 (360). No new listing identities were added.

Run report: `data/processed/collection_runs/refresh_2026-12-04.json`. The command returned exit code 2 to expose partial collection, not to indicate an empty run. Failures were a closed connection on an Electro Bousfiha headphone page, an existing Electromall category URL incorrectly stored as a product listing, and HTTP 404 for SWITCH Electro's Schneider WQP6-3602H dishwasher URL. None was converted into a zero price or silently retried.

Fresh raw evidence includes 359 HTML responses with verified URL/timestamp/SHA-256 metadata under ignored `data/raw/<source>/2026-12-04/`; the connection failure produced no response body. A pre-refresh SQLite backup is under ignored `data/raw/collection_backups/2026-12-04/`. Only unambiguous primary JSON-LD offers were parsed. Struck list prices and related-product prices were excluded. Legacy observations were preserved, not revalidated under the new parser; apparent changes across parser versions are not evidence of historical price drops.

Stored raw scope remains intentionally mixed: sinks, cookware, headphones, air fryers and a category URL are retained for traceability, not counted as verified appliance models. The separate, reversible review export now proposes **166 in-scope retailer listings and 194 exclusions**, with zero unresolved scope rows. Four ambiguous records were excluded from retained primary evidence (standalone freezer, category page, surveillance camera, standalone microwave); their source records were not deleted. Explicit `raw_model` fields remain empty in the original snapshot. Primary structured references were inspected separately for the annotation proposals; this does not silently rewrite or validate legacy source identities or prices. In the feasibility CSV, blank reference counts mean not fully audited and blank daily-coverage counts mean not established for a fixed validated listing universe.

## Cross-retailer matching status

**4 existing canonical assignments across 2 retailer pairs; independent match validation remains pending:**

| Canonical ID | Brand | Model | Category | Retailers | Listings | Recorded rule score (not calibrated probability) |
|--------------|-------|-------|----------|-----------|----------|-------------------------------------------------|
| canon_sw_a768be00a | Candy | FCT612X | four | electroplus, switch_electro | 2 | 0.95 |
| canon_sw_45f4d689f | Bosch | HBA736EA0T | four | electroplus, switch_electro | 2 | 0.95 |
| canon_sw_2a1ab7a16 | Arthur Martin | AFF1360VSA | lave_vaisselle | electromall, switch_electro | 2 | 0.95 |
| canon_sw_6c12d88b1 | Bosch | SMS46NI20V | lave_vaisselle | electromall, switch_electro | 2 | 0.75 |

Matching method: blocking by normalized brand + category, then rule-based scoring (reference equality = 0.95, brand+model equality = 0.90, brand+jaccard+price_ratio = 0.75). 1,672 candidate pairs evaluated; 4 cross-retailer matches accepted.

Only SWITCH Electro currently has canonical assignments shared with Electroplus or Electromall. The absence of assignments involving other sources does not establish that their catalogues have no equivalent products. Rule scores are not measured match accuracy; the lower-scored Bosch assignment particularly requires review before use as ground truth.

The refreshed review queue contains **274 unique cross-retailer candidates**, with final annotation fields still blank. `matching_review/assistant_review_proposals.csv` separately records 20 proposed positives, 195 proposed negatives and 59 uncertain cases against primary structured evidence and raw hashes; all require independent confirmation. Its 14 proposed positive group IDs are not validated canonical products or usable validation-fold groups. The source-code conflict for Samsung DW60M5070F/DW60M5070FS and the contradictory 66 L/71 L Bosch HBF512BS1T descriptions remain unresolved, despite high similarity/exact-reference signals.

## Historical data / 15-day labels

Observations span 2026-12-01 through 2026-12-04.

Historical-data request drafts/scripts exist for leprix.ma (`contact@leprix.ma`) and toko.ma (`contact@toko.ma`); successful sending is not verified here. No historical export was imported in this refresh.

Current-price refreshes support the comparison dataset, but waiting another 15 days is not the agreed history fallback. Existing dated history is still required for the prediction target.

`history_audit.json` inventories retained evidence, available backups and reachable dataset history. Conditional on the four unvalidated canonical assignments, the inspected minimum-price target has seven valid baselines across 16 product/date rows. These are conditional audit counts, not generated labels. One retained Electrokoban primary offer is 8,750 MAD (875,000 cents), whereas a legacy parser stored 53,110,000 cents; that contradiction cannot establish a historical price collapse. Sampled Electrokoban structured offers explicitly declare tax excluded, so TTC comparability remains unresolved. Do not treat parser changes or scattered comparator dates as 15-day history.

## ComptoirElectro (request reported; source disabled)

Adapter created at `appliance_compare/sources/comptoirelectro.py` but **not selected** (`selected = false`) awaiting data reuse permission. A permission request on December 3, 2026 is recorded as user-reported, not independently verified SMTP delivery or a permission grant.

ComptoirElectro is a price comparator with 1,214 electromenager products across 27+ sellers:
- Réfrigérateurs: 203 products (10+ sellers)
- Machines à laver: 295 products
- Congélateurs: 188 products
- Climatiseurs: 528 products

Product pages show multiple seller offers with collection date ("Prix relevés le 18 avril 2026 auprès de 3 vendeurs") and source URLs. Methodology page confirms sources include Electroplanet, Cosmos Electro, Jumia Maroc, Bricoma, Marjane/Marjane Mall, Aswak Assalam.

Email draft: `data/raw/user_supplied/2026-12-03/comptoirelectro_data_request_draft.md`. If permission is confirmed, its offers can be assessed for collection and overlap. Previously recorded catalogue totals are not proof of 500–1,000 in-scope matched products or usable historical windows; do not enable the source merely because its adapter exists.

## Product count status

- Original snapshot: 360 raw listings across 6 retailers and 1 comparator; 166 proposed in-scope retailer listings, not 166 distinct matched products.
- 8 listings assigned to 4 canonical products across retailers; assignments unchanged by this refresh.
- 500–1,000 matched products target: **not achieved**.

## Isolated retailer expansion

| Metric | Original catalog | Staged catalog |
|--------|------------------|----------------|
| Raw listings, including comparator records | 360 | 622 |
| Proposed in-scope retailer listings | 166 | 428 |
| All observation records | 1,171 | 1,433 |
| Unlabelled matching candidate pairs | 274 | 1,409 |
| Existing canonical products | 4 | 4 |

The seed run attempted 657 query-free retailer URLs: 262 accepted, 293 excluded from scope and 102 failed or rejected. New availability records contain 222 available offers and 40 unavailable products; unavailable products have no usable numeric market price. ElectroKoban contributed no new listings: 86 explicit tax-exclusive offers were rejected because TTC comparability remains unresolved, and two pages lacked an unambiguous primary offer. Exit code 2 reports partial failures; it is not an empty success.

The staged database is `data/processed/catalog_expanded.sqlite`; its eight table CSVs are in `data/processed/expanded_catalog/`. Prepared scope rows and the expanded review queue are in `data/processed/matching_review_expanded/`. The queue includes 66 same-reference candidate pairs; 52 multi-retailer brand/category/reference hint groups are not confirmed distinct matched products. All new human annotation and evaluation-group fields remain blank. Existing provisional proposals remain separate in the original matching-review directory.

`data/processed/discovery/collection_report.json` preserves per-URL outcomes. `data/processed/discovery/expansion_validation.json` records successful database-integrity, foreign-key, original-row preservation, CSV equality and evidence checks. The original database SHA-256 is unchanged. All 262 new URL/timestamp links and 853 retained response-body hashes, including redirects, were checked; three attempts ended without response bodies. Legacy observations remain preserved, not semantically revalidated.

Verification for the collector and preparation changes: `.venv/bin/python -m unittest tests.test_preparation tests.test_seed_collection -v` — 16 passed. The discovery handoff separately reported eight narrow tests passed. No additional history, independent human gold labels or canonical assignments were created.

## Bounded top-up and exact-key audit

All 657 original seed URLs had already been attempted. Offline rediscovery from retained pages produced 181 genuinely unvisited target-category URL/anchor leads across five eligible retailers. The bounded run accepted **171 new listings**, excluded 6 pages from scope and recorded 4 collection failures. It did not retry ElectroKoban tax-exclusive offers, change permission gates or broaden the product categories. Exit code 2 exposes partial collection.

| Latest-stage metric | Count |
|---------------------|-------|
| Raw listings, including comparator records | 793 |
| All observation records | 1,604 |
| Proposed in-scope retailer listings | 599 |
| Primary-parser-accepted in-scope listings | 586 |
| Available, positively priced primary-parser-accepted offers | 476 |
| Unlabelled review candidate pairs | 2,554 |
| Provisional multi-retailer exact-key groups | 89 |
| Full-reference exact-key cross-retailer pairs | 127 |
| Independently confirmed cross-retailer products | 0 |

The latest database is `data/processed/catalog_topup.sqlite`; the eight raw table CSVs and derived `primary_offer_listings.csv` are under `data/processed/topup_catalog/`. The derived export preserves integer MAD cents, evidence paths/hashes, timestamps and reference provenance. Its `usable_available_offer` flag requires explicit availability and a positive price. Unavailable/unknown availability does not establish a usable market price. These remain retailer listings, not independently validated distinct products.

`data/processed/discovery_round2/primary_offer_quality.csv` accounts for all 599 scoped listings. It quarantines 13 preserved legacy records from the primary-parser export: 12 explicit tax-exclusive offers and one record without an unambiguous primary offer. It uses the retained strict-parser legacy audit plus hash-linked accepted seed outcomes, without modifying SQLite. Parser acceptance excludes explicit HT evidence; it does not independently prove tax-inclusive treatment where the source is silent or establish match accuracy. Latest observations are used without an older-price fallback.

`data/processed/matching_review_topup/` contains the current scope and candidate exports. `data/processed/exact_key_audit_topup/` contains 89 provisional groups, all 127 exact-key pairs, a seeded 100-pair exact-key review sample, a separate general 100-pair sample, variant-risk queue, retained evidence hashes and reproducible count provenance. Fifteen exact-key pairs have known attribute conflicts and all 127 have some unknown attributes; none is promoted to a high-confidence match or human label. Full digits/suffixes are retained. Independent confirmations and canonical assignments remain untouched; the four legacy DB assignments are not independent confirmation. The exact-key sample is a review selection, not a completed human audit.

Reproduce matching counts read-only with `.venv/bin/python scripts/audit_matching.py --db data/processed/catalog_topup.sqlite --scoped-listings data/processed/matching_review_topup/scoped_listings.csv --review-candidates data/processed/matching_review_topup/review_candidates.csv --count-only`. To export review aids, replace `--count-only` with `--output-dir <new-directory> --seed 20261204 --sample-size 100`; existing output directories are refused. Optional confirmation CSVs require explicit independent-human provenance and coherent, conflict-free groups; declarations cannot authenticate a reviewer. Narrow regression command: `.venv/bin/python -m unittest tests.test_audit_matching -v`.

The initial bounded archive probe remains preserved in `data/processed/archive_probe.json`. The expanded December 4 scope authorized one final metadata-only probe, recorded in `data/processed/archive_probe_final.json`: **30 requests in 270.001 seconds**, with one Common Crawl index-catalog response, 27 timeouts and two HTTP 503s. All six enabled retailer domains were queried through Wayback CDX and the discovered `CC-MAIN-2026-47`/`CC-MAIN-2026-43` indexes using a cutoff before November 26. Six older-index retries were skipped when the budget expired. No capture records or successful empty capture queries were returned. **Archive coverage remains unknown, not proven absent.** No snapshots, historical offers or outcomes were imported; probing is closed.

Top-up collection outcomes and data-verification results are recorded under `data/processed/discovery_round2/`; the final verification artifact is `topup_validation.json`. New evidence and derived CSVs remain local/unpublished; this work does not establish publication rights.

## Expanded matching evaluation and local application

`data/processed/exact_key_evidence_review/` records assistant evidence proposals, not independent labels. The fixed 100-pair sample has 19 proposed variant mismatches and 81 uncertain pairs; the full 127-pair census has 24 and 103 respectively. There are no positive or ordinary-negative proposals. All 89 groups remain unresolved: 21 conflict groups and 68 insufficient-evidence groups. Review covered 196 listings and 360 distinct raw-file hashes. The separate `human_review.csv` has all independent annotation fields blank. No confirmation, canonical assignment, measured precision/recall or outside-bucket false-negative estimate is created.

The December 4 expanded scope adds three runnable matching approaches: training-fitted character TF-IDF cosine, Logistic Regression and HistGradientBoostingClassifier. Their evaluation code partitions normalized identities/model families and positive endpoints before selecting pairs, accounts for unlabelled bridging listings, excludes cross-partition pairs and fits preprocessing/thresholds inside training only. Unknown/conflicting identities or missing classes block scoring. The real `data/processed/matching_evaluation/report.json` has **zero human-gold positive and negative pairs**, blocked status and null model metrics. Synthetic training tests are implementation checks, not measured project results; no model artifact is written.

`app.py` is a local read-only Streamlit preview with search, explicitly provisional full-reference offer comparison, source timestamps, clean-price gates and **Unknown / Insufficient History** predictions. One Al Oulfa store location is supported by an official branch marker, retained evidence hash and exact marker coordinates in `verified_store_locations.csv`; unverified candidates are excluded. Online prices/availability are not confirmed physical-store prices/stock. Browser verification exercised search, the evidence tab and the actual map popup. A broken external Leaflet pin-image asset was replaced by a native vector marker and visually rechecked. Deployment and publication rights remain outstanding.

Verification: `.venv/bin/python -m unittest tests.test_app tests.test_audit_matching -v` — 20 passed; `.venv/bin/python -m unittest tests.test_matching_evaluation -v` — 11 passed; `.venv/bin/python -m unittest discover -s tests -p 'test_probe_archives.py' -v` — 7 passed; `.venv/bin/python -m unittest tests.test_review_exact_sample -v` — 23 passed. Streamlit emitted a benign bare-mode context warning; sklearn/SciPy emitted four `Unknown solver options: iprint` warnings during synthetic fitting. No full-suite rerun or real-data model score is claimed.


## Preparation verification

Verified commands: `.venv/bin/python -m unittest tests.test_refresh -v` (8 passed), `.venv/bin/python -m unittest tests.test_export_snapshot -v` (2 passed), and `.venv/bin/python scripts/build_snapshot.py --check` (passed). The full existing test suite was not rerun in this refresh.

`.venv/bin/python scripts/export_snapshot.py` regenerated the eight database-table CSVs. Every exported header and value was checked against SQLite, including integer MAD cents and empty nulls. All fresh raw response hashes, requested URLs and observation/collection timestamps were checked. Database integrity does not establish semantic correctness of legacy prices, category scope or matching.

## Next steps

1. Preserve the reviewed scope exclusions and original evidence; independently confirm source identities and legacy price semantics.
2. Independently review the evidence-linked proposals and all four legacy canonical assignments. Assistant decisions, exact references and blank review templates are not independent confirmations.
3. Supply coherent independent positive/negative labels across product families, then run grouped CV and held-out evaluation into a new output directory. Exact-key-only labels cannot establish recall outside that selection bucket.
4. Keep ComptoirElectro disabled until its data-reuse permission is confirmed.
5. Obtain existing dated price history before constructing 15-day labels; do not fabricate coverage or treat comparator aggregates as retailer stock.
6. Use the latest `data/processed/topup_catalog/` CSVs with their quality flags and `data/processed/matching_review_topup/` for annotation. Preserve earlier snapshots; no export is a ready-to-train validated matched dataset.
7. Before the December 11 freeze, verify sufficient independent label coverage and actual deployment with permitted data/evidence. Retain the unknown prediction state unless real, adequately covered 15-day outcomes exist; a working local app does not remove the dataset, evaluation or publication gates.
