# Repository Guidelines

## Project Overview

Build **Comparateur intelligent des prix d’électroménager**, a Data Science/GIS capstone by Mohammed Bouloud and Maryam EL HAJJY. Match equivalent appliances across retailers and predict price drops of **at least 10% within 15 days**. The brief expects 500–1,000 products with cross-retailer prices, not merely that many observations.

**Current state (2026-12-24):** The Moroccan data phase is complete: 3,165 listings and 9,678 observations across 13 retailers (latest observation 2026-12-22T08:36:52Z), 2,303 accepted listings / 1,486 usable offers in the run14 export, and 535 rule-validated multi-retailer products across 13 categories (automated rule validation, not independent human gold; the 125 human-confirmed products remain separately recorded). Python 3.12 runtime, pinned dependencies, SQLite schema, source adapters, permission gates, normalization and isolated SQLite/CSV snapshots exist. The shipped matching model is trained on the 535 Moroccan rule-validated products (`data/processed/training_rule_based_535_v1`, Logistic Regression; 4,166 pairs; CV F1 0.985 / test F1 0.970). The shipped 15-day price-drop model `models/external15_price_drop_v5.joblib` is trained on the Moroccan 15-day price panel in **MAD only** (`data/processed/external15/panel.csv`, 15,850 daily minima, 19 products, 2018-05-03 → 2026-11-01; 15,470 complete windows, 2,418 positives; holdout AP 0.409 / ROC-AUC 0.710 / F1 0.444 at threshold 0.20). The app shows the per-listing prediction in the product page and retrospective replay in Prévisions/Démo 15 jours. A local read-only Streamlit search/comparison app, a staged deployment package with frozen verified-store evidence (`verified_store_frozen.json`) and one evidence-verified branch marker exist; the public URL returned HTTP 200 on 2026-12-24 (shell probe; full in-app navigation still to re-verify). Never describe rule-validated or provisional groups as independently human-confirmed gold.

Follow all six CRISP-DM phases. Required outputs include a report, structured dataset, documented deployed web application with a geospatial map, and a 15-minute presentation. Compare at least three models with cross-validation, justified metrics, and interpretation. The brief does not clarify whether three models are required per task or overall; do not silently claim either interpretation is settled.

## Architecture & Data Flow

**Data-flow boundaries (partly implemented):** automated collection → raw timestamped observations → normalization/validation → cross-retailer matching → canonical products and retailer-specific histories → historical features/15-day labels → training/evaluation → comparison application and store map. Existing helpers do not establish validated inputs, outcomes or completed evaluation.

- Keep canonical products, retailer listings, price observations, and physical stores separate. Price changes must not change product identity.
- Preserve source URLs, original references, retailer, observation timestamps, currency, and raw values for traceability.
- Retained ChofPrix chart samples contain provider-reported dated prices, but no verified usable historical-label coverage exists yet. Chart entries lack historical stock and timezone; a crossed-out price alone is not a dated price history. Preserve provider identities separately from confirmed canonical products.
- Define the target's reference price, retailer scope, shipping/coupon treatment, availability rules, and horizon boundaries before generating labels. Do not silently mix same-retailer drops with changes in the cheapest cross-retailer offer.
- Build features using only information available at prediction time. Separate training and evaluation chronologically and prevent overlapping label windows from leaking outcomes across the boundary.
- Do not present online offers as confirmed physical-store prices or stock without supporting data.

## Key Directories

`appliance_compare/` contains shared SQLite schema and model-result contracts. `tests/` contains standard-library unittest checks. Raw evidence belongs under ignored `data/raw/`; derived outputs belong under `data/processed/` when collection is established.

## Development Commands

Use Python 3.12 in `.venv`: `python3.12 -m venv .venv`, then `.venv/bin/python -m pip install -r requirements.txt`. Data checks: `.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v`. Gate inspection: `.venv/bin/python scripts/collect_daily.py --dry-run --config config/sources.toml`; disabled candidates are reported as blocked. No source may fetch unless its configured access, retention and rate gates pass. User-reported permission is not independently reviewed written authorization.

Refresh existing listing URLs: `.venv/bin/python scripts/collect_daily.py --refresh-known`. This mode backs up SQLite, rate-limits one worker per host to at most 20 requests/minute, commits individual observations, records failed checks, and skips completed primary-offer checks for the current UTC day. It does not discover products or backfill history. Validate data: `.venv/bin/python scripts/build_snapshot.py --check`. Export the eight database tables to CSV with integer cents and empty nulls: `.venv/bin/python scripts/export_snapshot.py`. Export is read-only against SQLite and does not publish data. Narrow checks for these commands: `.venv/bin/python -m unittest tests.test_refresh -v` and `.venv/bin/python -m unittest tests.test_export_snapshot -v`.

Prepare a local, unlabelled matching review queue: `.venv/bin/python scripts/prepare_review.py`. `appliance_compare/preparation.py` performs reversible scope filtering, conservative title/brand/reference extraction and top-k cross-retailer TF-IDF ranking within brand/category blocks. The command writes `scoped_listings.csv`, `review_candidates.csv` and `summary.json` under `data/processed/matching_review/`, preserving raw columns and refusing to overwrite human annotations. It does not fetch, modify SQLite, create canonical assignments, validate matches or assign folds. Comparator aggregates cannot count as retailer offers. Run `.venv/bin/python -m unittest tests.test_preparation -v` for the narrow regression check. See README for annotation semantics and field descriptions.

Discover retailer targets from retained comparator and retailer pages offline with `.venv/bin/python scripts/discover_leads.py`; outputs under `data/processed/discovery/` are provenance-linked leads, not offers. Collect explicit new eligible URLs only into a new staging database with `.venv/bin/python scripts/collect_seed_urls.py --seeds data/processed/discovery/retailer_leads.csv data/processed/discovery/retailer_page_seeds.csv --output-db data/processed/catalog_expanded.sqlite`. The original database is read-only; existing stages are not overwritten. Host/rate/source gates apply, HTTP 403/429 stop that host, explicit tax-exclusive prices are not imported, and no dates are backfilled. Narrow check: `.venv/bin/python -m unittest tests.test_seed_collection -v`.

Seed collection accepts only query-free canonical product/redirect URLs: reject action/cart URLs before requests and never strip query parameters to invent a canonical identity. Query-bearing variant pages are unsupported by this collector.

The matching queue now uses `label`, `variant_mismatch`, `canonical_group_id`, `reviewer` and `review_notes`. `scope_decisions.csv` holds four hash-checked reviewed exclusions without editing raw records. Separate `assistant_review_proposals.csv`/`pair_evidence.json` contain provisional metadata-rule suggestions, never independent human gold or evaluation group assignments. `data/processed/history_audit.json` records the zero supported 15-day outcomes, limited observation dates, legacy parser contradictions and unresolved tax comparability. The team plans at least three approaches per task, while preserving the brief’s ambiguity; price prediction is binary classification, not regression. Do not train or claim leakage-safe folds from provisional suggestions.

Audit exact-key groups and confirmed-product counts read-only with `scripts/audit_matching.py --db <snapshot> --scoped-listings <scoped.csv> --review-candidates <candidates.csv> --count-only` under `.venv/bin/python`. Without `--count-only`, choose a new `--output-dir`; prior files are never overwritten. Separate seeded exact-key/general review samples retain conflicts and unknowns; groups are proposals, not human labels or leakage-safe folds. Optional confirmations require explicit independent-human declarations and coherent disjoint multi-retailer groups; the tool cannot authenticate reviewers. Narrow check: `.venv/bin/python -m unittest tests.test_audit_matching -v`.

The frozen baseline is `data/processed/catalog_overlap.sqlite`; accepted/priced CSVs are under `data/processed/overlap_catalog/`, and the active priced-first independent review sheet is `exact_key_audit_overlap/priced_evidence_review/human_review.csv`. Earlier `catalog_topup.sqlite`, `topup_catalog/`, `matching_review_topup/` and `exact_key_audit_topup/` remain preserved historical stages. The derived primary-offer export excludes quarantined legacy tax/primary-price defects but does not validate matches or prove silent tax treatment. `archive_probe_final.json` records the final 270-second, 30-request metadata probe: one catalog response, 27 timeouts and two HTTP 503s; no capture records or successful empty capture query. Coverage is unknown, not absent; do not restart history probing without a new reason.

The evidence review under `data/processed/exact_key_evidence_review/` proposes 19 variant mismatches/81 uncertain pairs in the fixed 100-pair sample, and 24/103 across all 127 exact-key pairs. There are no positive proposals or confirmed products. Human annotation fields remain blank. Preserve assistant provenance and never promote these files to independent gold or use them to claim recall beyond the exact-key population.

Run the local research app with `.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8511 --server.headless true --browser.gatherUsageStats false`. `requirements.txt` is the Streamlit/collection runtime; SHAP belongs only in optional `requirements-analysis.txt`. Stage a clean deployment copy with `scripts/package_app.py` into a new directory, then verify it without `data/raw/` and resolve publication rights before any push. `app_data.py` enforces clean-offer and full-reference/metadata-variant gates. Official store rows must match candidate retailer, city and source URL, with their retained-page hash checked when that page is present; frozen processed records keep source URL, digest and check date for clean deployments. Approximate address geocodes are limited to official retailer/manufacturer candidates and never prove branch price or stock. Local preview is not deployment.

Run matching evaluation with `.venv/bin/python scripts/evaluate_matching.py --output-dir <new-directory>`; add `--confirmed-annotations` only for independent human confirmations. The gate validates declarations/coherent groups, not reviewer identity. Three approaches are implemented: TF-IDF cosine, Logistic Regression and HistGradientBoostingClassifier. Family/identity components, including unlabelled bridging listings, are split before pair selection; cross-partition pairs and unknown/conflicting identities cannot leak into evaluation. Preprocessing/thresholds are training-only. `matching_evaluation/report.json` currently has null scores and blocked status. No model artifacts are saved or loaded. `scripts/train.py` trains leakage-safe matching models only from audit-gated human labels; its gate rejects `human_review_compact_REMPLI.csv` at row 4 due to unreviewed blank rows and reports `insufficient_data`, saving no model artifacts.

Focused checks: `.venv/bin/python -m unittest tests.test_app tests.test_audit_matching -v` (20 passed); `.venv/bin/python -m unittest tests.test_matching_evaluation -v` (11 passed); `.venv/bin/python -m unittest discover -s tests -p 'test_probe_archives.py' -v` (7 passed); `.venv/bin/python -m unittest tests.test_review_exact_sample -v` (23 passed). Browser verification covered actual reference search, provisional offers, unknown predictions, the evidence tab and the verified marker popup; a missing Leaflet pin asset was replaced by a native vector marker and visually rechecked.

Audit the bounded retained ChofPrix sample offline with `.venv/bin/python scripts/audit_chofprix_history.py --manifest data/raw/chofprix/2026-12-07/history_sample/manifest.json --output-dir <new-directory>`. No network, SQLite import, canonical assignment or label generation occurs. Preserve raw point values, reject malformed records visibly, hash-check retained HTML, and report merchant-specific provider-local date runs for 15/7/3-day horizons separately from supported labels. Stock, timezone, fixed-retailer daily minima, identities and publication rights remain unresolved. Narrow check: `.venv/bin/python -m unittest tests.test_chofprix_history -v`. The December 7 parallel acquisition artifacts are `data/processed/chofprix_history_20261207/`, `history_provider_research_20261207/` and `history_refresh_20261207/`; earlier annotation/data freezes are not overwrite targets.

The bounded December 7 refresh snapshot is `data/processed/history_refresh_20261207/catalog_overlap_refresh.sqlite`; the frozen overlap baseline SHA256 was preserved. The 50-listing selection produced 41 requests, 39 primary parses (35 available/four unavailable), two failed checks and nine skipped listings after SWITCH Electro's first HTTP 429 stopped that host. This is one observation pass, not a scheduler or complete daily coverage. `collect_daily.py --refresh-known --listing-selection <CSV> --max-requests-per-source <n> --source-report-dir <new-directory>` enforces selected IDs/configured gates, query/action URL rejection, same-host HTTPS redirects, per-source HTTP bounds (redirects included), and stop-on-403/429. Selection mode caps ten listings per source/60 overall. Preserve raw failures; no immediate protection retries, tax-comparability claim or automatic canonical/label assignment. The provider follow-up found no explicit major-appliance category among HybridEcom's 18 reported electronics categories; the dataset remains a conditional export lead, not acquired appliance history.
Scheduled collection: the nightly workflow specifies 808 listings (311 primary-refresh, 227 Goldvision/Electroclub dedicated discovery, 270 Digitronics deferred after HTTP 403) and the targeted workflow specifies 102 (95 primary same-day rechecks via explicit `--allow-same-day-recheck`, 7 deferred). Dedicated coverage counts only panel listing IDs, never unrelated discoveries. Both workflows share one concurrency group, commit partial successes, and fail after commit on zero successful panel coverage; they never resolve a moved binary SQLite database by picking a side. Digitronics stays paused in `config/sources.toml` until access is explicitly rechecked.



## Code Conventions & Common Patterns

No language-specific formatting, naming, async, dependency-injection, or state-management conventions exist yet. For new implementation:

- Keep collection, normalization, matching, label construction, model evaluation, and presentation separate; avoid embedding training or scraping in UI rendering.
- Keep collection and normalization separate; expose failures with source context. Missing is unknown, not zero. No collection pipeline is usable until source and retention permissions are verified.
- Preserve raw observations separately from derived outputs. Record source URLs, collection time, and parser provenance for each retained row.
- Keep credentials out of committed files. Establish one formatting/naming convention with the chosen stack, then reuse it rather than introducing competing patterns.

## Important Files

- `instructions.md`: submission **December 18, 2026**, following the professor's extension reported by Mohammed on December 7 (supersedes the original before-December-12 deadline). Presentations and course assessment were originally **December 14, 2026**; no revised date has been communicated. The original message is preserved with an appended update.
- `Capstone Project Data-Science GIS-v2026.pdf`: authoritative assignment; general requirements on PDF page 1 and selected topic 5 on PDF page 2. Preserve the original.
- `AGENTS.md`: assistant-facing repository guidance; update when real entry points and configurations are introduced.

Electroplanet, Jumia, Marjane, and Biougnach are example retailers in the brief, not verified integrations. Deliverables belong on GitHub with the deployed application URL; the team leader submits the repository link through Teams as instructed in the PDF.

## Runtime/Tooling Preferences

Python 3.12, SQLite, pandas/scikit-learn and Streamlit/Folium are selected by the approved plan. Direct dependencies are pinned in `requirements.txt`. Activate `.venv` before running documented `python` commands; do not use host Python 3.14. No credentials or environment variables are required for shared contracts.

## Testing & QA

Use Python standard-library `unittest`; no CI or coverage target exists yet. Data checks: `.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v`. Recommended checks as implementation grows:

- **Matching:** labeled positive/negative pairs, ambiguous references, capacity/variant differences, unit normalization, duplicates, and pair-order consistency. Group evaluation by canonical product to avoid duplicate leakage.
- **Price labels:** below/exactly/above 10% drops, the exact 15-day boundary, missing future observations, invalid prices, and unavailable products. Incomplete outcome windows are unknown, not negative labels; define adequate observation coverage explicitly.
- **Evaluation:** fit preprocessing on training folds only; justify metrics for each task and report both matching and price-drop results. Do not fabricate historical observations or outcomes.
- **Application:** verify comparison results and map behavior on the deployed interface; distinguish observed prices/availability from predictions.

Run the narrowest relevant checks after changes and report the exact commands and results. Add verified build/test/lint/run commands here when they become available.

## Current Verified Requirement Audit — December 24, 2026 (scope clarification 2026-12-21)

This section supersedes older status snapshots above when they conflict with current evidence. It records the latest repository, workflow and live-browser audit; it does not promote provisional matches to validated evidence.

### Current evidence

- Full test suite: `.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -q` — **316 passed** (final count after audit tests; re-run before submission).
- Current `data/processed/catalog_expanded_run14.sqlite`: **3,165 listings**, **9,678 observations**, **13 retailers**, latest observation `2026-12-22T08:36:52Z`.
- Current hash-verified `data/processed/run14_catalog/summary.json`: **2,303 accepted listings**, **1,486 usable offers**, **606 quarantined listings**, **2,909 scoped listings**. These are listings/offers, not validated canonical multi-retailer products.
- Current public URL `https://comparateur-electromenager-jagerwbzvziutucregdalv.streamlit.app/` returned **HTTP 200** on 2026-12-24 after 3 redirects (curl shell probe; in-app browser navigation was not re-run in this check). Earlier browser verification (2026-12-20) loaded Accueil, Catalogue, Prévisions and Magasins; Streamlit Cloud may sleep when inactive.
- After commit `f9656a1`, the public map still served the previous shorter store notice on reload; the stronger online-only disclosure is present in `appliance_compare/branches.py`, but Streamlit Cloud has not visibly refreshed that code yet. No deployment-console credentials were available to force a reboot.
- Required files are present: `Rapport_EHTP_2026.pdf`, `Soutenance_EHTP_2026.pdf`, `rapport.tex`, `soutenance.tex`, the SQLite snapshot, structured CSV exports, `app.py` and `appliance_compare/locator.html`.

### Requirement status

- **Met:** binôme, CRISP-DM documentation, heterogeneous real-data pipeline, structured dataset, three matching approaches, grouped/chronological validation code, metrics and interpretation, report, presentation file, deployed web application and geospatial map.
- **Data phase — completed (2026-12-24):** Moroccan catalog collected and rule-validated (3,165 listings, 9,678 observations, 13 retailers, latest observation 2026-12-22; 2,303 accepted listings, 1,486 usable offers; 535 rule-validated multi-retailer products across 13 categories). The Moroccan 15-day price panel `data/processed/external15/panel.csv` is MAD-only and provides 15,850 daily minima / 19 household-appliance products / 15,470 complete 15-day windows (2,418 positives).
- **Met under instructor-accepted automated rule validation (reported by the team, 2026-12-21):** the subject's **500–1,000 multi-retailer products with prices** target is met by **535 rule-validated products** in `data/processed/second_retailer_acquisition_20261221/rule_validation/rule_validated_products_v4_integrated/rule_validated_products.csv`, spanning 13 électroménager categories (316 with ≥3 retailers, 498 with ≥2 available priced retailers). After integrating the browser-collected Electroplanet/Marjane staging data (285 listings, 4 hash-verified category-page HTML snapshots; 100 conflict-free exact-key matches, 95 admitted offers: **35 new products** and 60 existing validated groups strengthened), the deterministic rule (`scripts/validate_rule_based_products.py`, `rule_validated_v1`) requires exact normalized brand/category/model reference, ≥2 distinct positive-priced retailers, ≥2 hash-verified priced retailer observations, zero unresolved known conflicts (82 recorded evidence conflict resolutions), 69 title-reference reassignments to existing exact keys, and excludes assistant variant-mismatch groups. This is **not** independent human confirmation: the 125 human-confirmed products and the earlier 275-identity human-review ceiling remain separately recorded; `human_labels_created: 0`.
- **Met (automated-rule labels, disclosed provenance):** matching model `data/processed/training_rule_based_535_v1/models/matcher_pipeline.joblib` is trained on the 535 Moroccan rule-validated products (534 used, 4,166 pairs: 2,083 positives / 2,083 hard negatives). TF-IDF, Logistic Regression and HistGradientBoosting are compared under family-grouped CV; the selected Logistic Regression achieves CV F1 **0.985** and held-out test F1 **0.970** (precision 0.993, recall 0.949, ROC-AUC 0.992). Interpretation of the shipped matcher is in `data/processed/interpretation_shipped_models_20261224.json` (exact linear log-odds decomposition plus permutation importance; `reference_equal` dominates). Some training scoped exports are absent from the checkout, so the interpretation uses a reconstructed subset (2,858 pairs / 441 products), not the exact held-out split. These scores measure agreement with the automated rule, not human gold; the strict human-gold gate on `paires_confirmees.csv` remains blocked by a finish-evidence conflict and `reference_equal` is a dominant construction shortcut.
- **Met (Moroccan 15-day price panel, MAD only):** `models/external15_price_drop_v5.joblib` is trained on the Moroccan `external15` panel converted to MAD. Chronological holdout (4,359 baselines, 797 positives): accuracy 0.782, average precision **0.409**, ROC-AUC **0.710**, precision 0.416, recall 0.476, F1 **0.444**, threshold 0.20. Artifacts and MAD replay (4,345 rows) are in the repo and included in the deployment package; the app shows a per-listing prediction block in the product detail (separate from observed prices) and retrospective replay in Prévisions/Démo 15 jours. Permutation importance on the holdout (`interpretation_shipped_models_20261224.json`) ranks `price_vs_alltime_max` and `prev_drop_depth_15` first among the shipped features.
- **Audit fixes (2026-12-24):** `scripts/build_snapshot.py --check` passes on both snapshots; `run14_catalog/raw_tables/` exports all eight tables; verified-store marker works via `verified_store_frozen.json`; CI workflow added; `scripts/backtest_price_alerts.py`, `scripts/audit_review_alignment.py` restored; policy backtest refreshed. Residual operational issue: remote `BLD933/soumiq-comparateur-electromenager` has 0 Actions runs while old `BLD933/comparateur-electromenager` has 34 runs (latest targeted recheck fails on the binary-DB commit guard); confirm the canonical submission/Streamlit repository.
- **Partial:** map requirement. Store locations and online-offer context are shown, but branch-level price and stock are not verified and must not be claimed.
- **Unverified:** 15-minute presentation timing and the team's Teams submission receipt.

### Collection and deployment status

- Latest targeted workflow [#50548952439](https://github.com/BLD933/comparateur-electromenager/actions/runs/50548952439) succeeded.
- Latest nightly workflow [#50459809092](https://github.com/BLD933/comparateur-electromenager/actions/runs/50459809092) completed collection, export, commit and artifact upload but failed only at the coverage guard because Jumia had `successful_today=0 expected=0`. The guard bug is fixed in commit `ef50327`.
- Post-fix manual workflow [#50561381236](https://github.com/BLD933/comparateur-electromenager/actions/runs/50561381236) succeeded in **10m24s**: panel refresh, gated dedicated adapters, coverage recording, export, commit and guard all passed. It produced remote commit `9227af6`.
- `README.md` now reflects the refreshed 2,303/1,487/606 counts. Historical PDF sections retain their dated run14 figures; the current status addendum must be kept separate from those historical experiment numbers.
- `scripts/evaluate_matching.py` now emits a `status: blocked` report with the rejected annotation reason and no artifacts when a supplied gold CSV fails the shared confirmation gate; it never silently filters or promotes invalid rows.
- Electroplanet and Marjane are enabled for collection per retailer approval (2026-12-18). Adapters `appliance_compare/sources/electroplanet.py` and `appliance_compare/sources/marjane.py` are untested against the live sites pending first successful fetch; both previously returned HTTP 403 Cloudflare challenge on robots.txt.

Before submission, present the project as a deployed, tested capstone prototype. Under reported instructor acceptance of the automated criterion (2026-12-21), the 500–1,000 multi-retailer priced-product target is met by **535 rule-validated products** in `data/processed/second_retailer_acquisition_20261221/rule_validation/rule_validated_products_v4_integrated/` (including 35 new products and 60 strengthened groups from Electroplanet/Marjane); this is automated rule validation, not independent human confirmation (human-confirmed count remains 125). Never present rule-validated, provisional or assistant-reviewed groups as independently human-confirmed gold.

## Session Context — December 11, 2026

### Data collection scaling
- 2,024 listings across 7 retailers (electromall 899, tangerois 397, switch_electro 260, electroplus 211, leprix 129, electro_bousfiha 101, electrokoban 27)
- 23,519 candidate pairs for matching review (data/processed/collection_scaling_review2/)
- 652 exact_reference pairs ready for human review (data/processed/exact_reference_review_sheet.csv)
- 23,519 assistant proposals generated (data/processed/assistant_proposals_batch2.csv) — NOT human-confirmed, cannot be used for training/evaluation

### Matching labels (verified human review)
- 125 confirmed cross-retailer products across 4 categories (dishwasher 40, washing machine 44, refrigerator 27, oven 13 + 1 uncategorized)
- 170 confirmed positives (Maryam EL HAJJY, independent_human_review, 2026-12-05)
- 207 hard negatives (assistant-generated, NOT human-confirmed)
- 377 total labeled pairs (train 236 / validation 79 / test 62)

### Price modeling — BLOCKED
- External drop websites cannot substitute for 15-day labels per plan

### New scripts
- scripts/train.py — leakage-safe matching trainer from audit-gated human labels
- scripts/generate_assistant_proposals.py — deterministic proposal generator for review queue
- .github/workflows/daily-collect.yml — scheduled daily collection + snapshot + commit

### Verification (all pass)
- .venv/bin/python -m compileall -q appliance_compare app.py scripts → COMPILE OK
- .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v → 136 passed, 0 failed
- Git commit c7d8438: "feat: data collection scaling progress - 2024 listings, 23.5K candidate pairs, 652 exact_reference review sheet, train.py, daily-collect workflow"
