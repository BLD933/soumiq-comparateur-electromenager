# SoumIQ: can the current catalog support 500 products?

**No.** Run13 has 120 products with structurally valid declarations and at least two available, positively priced retailers. Another 104 distinct identities merit review. Even if every one passes and all 120 stand, **224 leaves 276 products missing**. Acquiring qualifying second-retailer evidence for existing single-retailer identities is the shortest route, but neither its yield nor the time to review it is established. Freeze on December 17, 2026; submit on December 18. Report only the independently reviewed, validated count at freeze. [1–4]

**Manual offline report, December 15, 2026.** This report uses the original exports and separate read-only audits. The draft CLI failed. **Do not use `../final/`**: its report is empty and its data partial. [Checkpoint 2](../stage_checkpoint_2.json) supersedes checkpoint 1, including the fresh subgroup arithmetic and the recovered run14 range. This work added **zero confirmations**.

## What counts on run13

One identity is one normalized brand, category and complete reference, preserving digits and suffixes. Extra listings, observations, pair comparisons and alternate subsets do not create products. Count distinct retailers: **loose** requires two irrespective of price; **priced** requires two positive prices; **strict** requires two available positive prices. Unknown stock is not available. A compatible subset must pass every pair, including same-retailer duplicates. Unknown attributes are not proof of agreement. Identity splits require independent evidence of distinct variants. [1–3]

| Run13 basis | Strict | Gap to 500 strict | Priced | Loose |
|---|---:|---:|---:|---:|
| Merged declarations passing the structural gate | 120 | 380 | 121 | 121 |
| Whole clean parents only | 195 | 305 | 197 | 329 |
| Pure historical tie selection | 218 | 282 | 220 | 372 |
| Preserve accepted memberships, then use tie selection | 221 | 279 | 223 | 372 |
| Any compatible qualifying subset exists | 224 | 276 | 226 | 372 |

Only the first row describes declarations. The other rows are conditional opportunities, not additions to the first row. Even ignoring availability, the best priced case falls short by 274; ignoring prices as well leaves 128. [2–3]

Run13 contains 3,165 listings and 4,842 observations. The primary export accepts 2,292 listings across seven retailers, including 1,496 priced and 1,480 usable offers. Of 2,074 complete-key listings, category, brand-conflict and invalid-reference filters remove 0, 2 and 58 respectively. Multi-retailer identity counts remain 406 → 406 → 406 → 406. The retained 994 multi-retailer listings form 329 clean and 77 contradictory parents. Before variant checks, 248 parents have two priced retailers and 246 have two usable retailers. The 813 pair checks include 810 cross-retailer comparisons and 118 blocking pairs. [1–2]

### Why 218, 221 and 224 differ

- **218:** Select the largest compatible subset per parent, breaking ties by smallest sorted listing-ID tuple. This yields 195 whole clean strict identities plus 23 strict subgroups in contradictory parents. [1–3]
- **221:** Of the 120 strict accepted identities, 107 are in clean parents and 13 in contradictory parents. Only **10** of those 13 also qualify under the historical tie selection. Preserve all 120, then add 195 − 107 = 88 fresh clean and 23 − 10 = 13 fresh subgroup opportunities. The earlier estimate of 10 fresh confused the intersection with the difference. [2–3]
- **224:** Six parents have equally large alternatives that qualify where the historical choice does not. Three already have accepted subgroups. Thus 29 − 13 = 16 fresh subgroups, and 120 + 88 + 16 = 224. For `exact_4c0bd151cbfb5079a3d8`, choosing `seed_b616da8e380656d1d0b6` instead of `seed_25f773d2c0f70fec1ec8` with `sw_17c7b0f0f7d8` preserves the strict `CAN-azb2h00bk` membership. [3]

The one priced-only declaration, Candy dishwasher `CAN-cf3e9l0b`, has Electromall `em_7054202984e7` at 289400 MAD cents with unknown availability and SWITCH Electro `sw_d8a557ec18e7` at 329900 available. A stock update could change its tier, not create another product. [3]

## Review work and acquisition

The earlier gap queue excluded 60 exact membership matches from 246 parents. Of the remaining **186 parents / 524 pairs**, a different 60 are expanded memberships of represented identities, 88 are fresh clean, 16 have a fresh compatible strict subgroup and 22 have none. In 82 rows, `offers_json` omits some parent members. We reconstructed retained keys from the scoped catalog and checked every parent against the original paired endpoints. The [reconciliation](existing_gap_queue_reconciliation.csv) preserves conflicts, alternatives and exclusions. [2–4]

| Review order | Unconfirmed identities | Selected listings | Minimum connected pairs | Exhaustive cross-retailer pairs |
|---|---:|---:|---:|---:|
| Clean first | 88 | 209 | 121 | 161 |
| Contradictory parents, inspect exclusions | 16 | 40 | 24 | 33 |
| Total per pass | 104 | 249 | 145 | 194 |

Use [fresh identities](fresh_review_identities.csv) with either the [exhaustive sheet](human_review.csv) or its [spanning subset](human_review_spanning.csv), not both as additive work. The sheets retain original evidence and eight blank annotation columns. Selection maximizes usable, priced and total retailer counts, then member count, then uses the smallest listing-ID tuple. One pair per identity would cover only two members; a connected membership of size n needs at least n − 1 positive cross-retailer edges. Connectivity does not settle contradictory evidence. Reviewers should work blind on separate copies, inspect all members, document exclusions and actual review times, withhold unresolved cases, and validate the assembled file. Independently recheck prior declarations separately. [3–4]

Run13 has 1,007 retained single-retailer keys across 1,020 listings; 635 keys are priced and [621 have a usable offer](acquisition_singletons.csv). The earlier 655 figure counts usable **listings before filtering**, not target identities. For the 276 gap, target one eligible, matching, available second-retailer offer per distinct usable key. If a current opportunity fails, increase the gap accordingly. [1–3]

| Assumed joint evidence and independent acceptance yield | Distinct targets needed for 276 successes |
|---:|---:|
| 100% | 276 |
| 80% | 345 |
| 60% | 460 |
| 50% | 552 |

These are arithmetic scenarios, not observed rates or guarantees. The endpoints require 44.4% and 88.9% of the 621-key pool. No second offer is guaranteed. Starting entirely new products instead needs at least **552 qualifying offers** at perfect yield: two retailers × 276 products. That is not the 552 attempts at 50% yield. Use only permitted new evidence in a new snapshot; do not reclassify quarantines or backfill timestamps. [3]

## Evidence limits and snapshot separation

Maryam EL HAJJY’s December 5 independent review recorded 125 products and 170 positive pairs. Four groups fail run13 finish checks. The merged file retains 154 positive pairs and 207 assisted negatives; the negatives are not independent gold. The gate checks declarations and coherent memberships, not reviewer independence. Individual survivors of a rejected file are diagnostics, never imported confirmations. [1–3,5]

| Annotation file | Declared groups | Run13 full file | Individually structural on run13 |
|---|---:|---|---:|
| `paires_confirmees.csv` | 125 | Fail: finish | 121 |
| `confirmed_annotations_merged.csv` | 121 | Pass | 121 |
| `confirmed_annotations_merged_run11_fullsign.csv` | 440 | Fail: ineligible | 228 |
| `confirmed_annotations_merged_run14_v2.csv` | 442 | Fail: ineligible | 227 |

Run11’s historical 529 buckets used a different scope. Of 90 unrepresented buckets, none was entirely clean; only 50 had compatible cross-retailer subsets and 34 had two usable retailers. Adding 90 to 440 is invalid. Separately, the assistant batch has 23,519 suggestions: 652 positive, 278 negative and 22,589 uncertain. Its 652 positive unordered pairs equal the exact-reference sheet. On run13, 625 are compatible, 16 conflict and 11 are ineligible; 356 retained keys, **zero incremental**. Recovered run14 gives 512, 16 and 124 respectively across 321 retained keys, also zero incremental. Neither proposals nor deterministic matches are human labels, evaluation data or leakage-safe folds. [3,5]

**Historical run14 only.** The dated primary export matches Git blob `18c3afdb8057f2951633743ee960b7c2924962e4:data/processed/catalog_expanded_run14.sqlite` (SHA256 `edfc53a7…`), not working SQLite `dd70efe4…`. Accepted primary rows remain coherent with the recovered snapshot. Do not pool snapshots. Among 2,095 accepted listings, 1,311 are usable. The multi-retailer funnel is 371 → 371 → 371 → 369. Of 301 clean and 68 contradictory parents, 163 clean qualify strictly; adding 16 tie-selected or 20 existence-based subgroups gives **179–183 strict and priced**, 335 loose. All four historical files fail the full-file gate here. The recovered 203 exported parents and 452 blank pairs are not confirmations. [3,6]

| Primary quality rows by reason | Run13 | Recovered run14 |
|---|---:|---:|
| Input | 2,888 | 2,902 |
| Accepted | 2,292 | 2,095 |
| Timestamp mismatch | 566 | 445 |
| FileNotFoundError | 0 | 337 |
| Explicit tax-exclusive offer | 22 | 21 |
| Model disagreement | 6 | 3 |
| Title disagreement | 1 | 0 |
| Failed latest observation | 1 | 1 |
| Total excluded | 596 | 807 |

The dated quality CSV contains **337 missing-file rows, not 341**. Count reason classes, not distinct messages with paths. Run13’s contradictory parents carry overlapping flags: capacity conflict 39, finish conflict 37, ambiguous capacity 10, edition conflict 2 and spin conflict 1. For Arthur Martin `AN5184JOX`, Electromall reports 510 L while SWITCH specifies 437 L net (309 + 128). A URL containing 510 L cannot resolve different capacity definitions. Keep the conflict. [2,6–7]

Run13 remains the application default. No annotations were enabled, no canonical assignments or training changes made, and no deployment is claimed. Moroccan prediction still has zero supported 15-day outcomes; international replay is separate. [8]

## Draft execution record

From project root, the same focused command before and after implementation was `.venv/bin/python -m unittest tests.test_product_ceiling -v`. Initially `ModuleNotFoundError: No module named 'scripts.audit_product_ceiling'` caused one expected import error. After implementation, six tests passed in 0.001s. The single integration launch was:

```bash
source .venv/bin/activate && PYTHONPATH=. python -u scripts/audit_product_ceiling.py --run14-db /tmp/run14_recovered_18c3afd.sqlite --output-dir data/processed/feasibility_500_audit_20261215/final
```

**Exit 1 after 15.11 seconds.** After both snapshot gates, `_build_report` at `scripts/audit_product_ceiling.py:923` raised `KeyError: 'annotation_summary'`. The draft remains incomplete. No rerun or repair; this manual replacement uses none of its partial measurements. See [execution record and source hashes](summary.json).

## Local sources

Paths below are relative to the project root. The [775-row identity mapping](identity_mapping.csv) separates the 406 run13 and 369 recovered run14 identities; `summary.json` records input and derived CSV hashes.

1. `data/processed/PLAN_500_PRODUCTS.md` §§1, 4–5 and 7; `Capstone Project Data-Science GIS-v2026.pdf` p. 2; `instructions.md`. The membership intersections above correct the plan’s assumption that every accepted group belongs to a clean parent.
2. `data/processed/run13_catalog/{scoped_listings,primary_offer_listings,primary_offer_quality}.csv`, `data/processed/overlap_coverage_run13_v2_20261215/summary.json`, `scripts/audit_matching.py` and `scripts/export_overlap_coverage.py`.
3. [Summary and source digests](summary.json), [identity mapping](identity_mapping.csv), [singleton evidence](acquisition_singletons.csv) and [review reconciliation](existing_gap_queue_reconciliation.csv).
4. `data/processed/overlap_gap_queue_run13_20261215/{summary.json,products.csv,human_review.csv}` and `data/processed/matching_review_needed_20261211/confirmed_annotations_merged.csv`.
5. `paires_confirmees.csv`, `data/processed/matching_review_needed_20261211/`, `data/processed/exact_key_audit_run11/exact_key_groups.csv`, `data/processed/assistant_proposals_batch2.csv` and `data/processed/exact_reference_review_sheet.csv`.
6. `data/processed/run14_primary_export_20261215/primary_offer_quality.csv` and `data/processed/overlap_coverage_run14_recovered_v2_20261215/{summary.json,products.csv,human_review.csv}`.
7. `data/raw/catalog_overlap/electromall/2026-12-04/182618_00eaafe2c3dc46e9b60b2ddffc98b436.html:2161–2272` and `data/raw/catalog_overlap/switch_electro/2026-12-04/175701_db67d584c9a842faab8eee3cf8bc4e07.html:3188–3669`.
8. `appliance_compare/app_data.py:29–38`, `data/processed/history_audit.json` and `data/processed/training_run_20261210/report.json`.
