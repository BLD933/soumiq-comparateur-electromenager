# Priced-first review completion

## Result

Collection and archive probing remained stopped. The 1,200-priced-listing scrape objective is retired. Existing data files were not rewritten; all 31 files in the freeze manifest still match their recorded hashes.

Assistant evidence proposals now cover every one of the 337 priced cross-retailer pairs in 211 provisional groups, involving 477 listings and 637 verified retained evidence files. The original 100-pair audit sample contributes 50 pairs to this priced cohort; that intersection is not a new random sample.

| Assistant pair proposal | Pairs |
| --- | ---: |
| Positive | 0 |
| Variant mismatch | 46 |
| Other nonmatch | 5 |
| Uncertain | 286 |

All 211 groups remain unresolved: 43 have conflict flags and 168 lack sufficient evidence under the existing rules. No proposal-only positive group was assigned. Independent-human annotation fields remain blank in every row; no canonical assignment or human label was created. Independently confirmed cross-retailer products remain **0**.

## Why no automatic positive promotion occurred

Condition is unknown on at least one side of all 337 pairs. Finish is missing/ambiguous in 199 pairs, capacity in 131, and washing-machine spin speed in 48. These counters overlap. The existing conservative core-specification policy was not weakened to manufacture clean matches. Independent reviewers may resolve missing facts using adequate evidence; the assistant did not claim to have done independent human review.

Three retained-evidence spot checks illustrate the distinction:

- **TCL F120SD**, pair `pair_b64c790b7d6b22e7e7d0`: the exact-key titles disagree at 90 L versus 95 L; the second primary record itself contains 95 L and 120 L claims. This remains uncertain, not a confirmed negative or an assumed gross/net conversion.
- **Haier HPR5718ENMX**, pair `pair_a472ace88380dce2e8d6`: both records explicitly say 464 L and the full reference agrees, but primary finish claims are inox versus grey. This is only a proposed variant mismatch pending source/human resolution.
- **Bosch SMS6EMI62V**, pair `pair_b4391e4d942595fcca05`: complete reference and 14-place capacity agree, but the current extraction leaves one finish and one condition unknown. “Acier brossé” was not silently made equivalent to inox. This is uncertain, not a gold positive.

The spot checks are assistant evidence review, not an independent audit. Their extracted claims, IDs and full file hashes are retained in `validation.json` and the primary-evidence JSON.

## Review handoff

Start with `data/processed/exact_key_audit_overlap/priced_evidence_review/human_review.csv`. It carries original pair identity, category/reference/capacity/finish fields, source titles and URLs, retained-evidence locators, separate assistant proposals and blank independent fields. Review in a working copy; enter the existing numeric label schema (1/0), variant_mismatch (0/1), coherent shared canonical_group_id, actual reviewer, confirmed status, independent-human basis and actual review timestamp. Export completed confirmations separately; retain unknowns without forcing a decision. Detailed instructions are in this directory's `README.md`.

The 211 priced groups are not all explicitly available: the availability-restricted cohort has 209 groups. Even confirming every priced group would not meet the 500–1,000 product target. Exact-key-only labels also cannot establish recall or representative negative-class performance; the wider retained candidate queue still needs independent annotation.

## Governance and history

The handoff and project README explicitly retain **62 earlier SWITCH Electro endpoint requests retrospectively disallowed by saved robots rules**, four unadvertised sitemap probes, and **incomplete discovery**. Current enforcement does not erase the earlier request history. Explicit tax-exclusive ElectroKoban offers remain excluded; silent-source tax treatment and shipping/coupons are not independently normalized. Access/retention statements do not establish dataset publication rights.

Known 15-day outcomes remain **0**. No further archive request, fabricated history, negative label for missing future coverage, model score or deployment claim was introduced. The overlap-specific matching report at `data/processed/matching_evaluation_overlap/report.json` remains blocked without independent positives/negatives and sufficient disjoint families; no fitted model artifacts were written. Three matching implementations exist, but code availability is not measured model performance and does not unblock the price task.

## Application and verification

The app now reads the overlap snapshot instead of the earlier top-up snapshot. Browser inspection verified rendered counts of 1,657 accepted listings, 1,064 available positive-priced offers, 345 provisional groups and zero confirmed products; the **Unknown / Insufficient History** warning; the explicit branch-price/stock disclaimer; the official Al Oulfa marker; and the new blank review-template download button. No personal browser tab was navigated.

Post-edit targeted check:

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 .venv/bin/python -m unittest tests.test_review_exact_sample tests.test_app tests.test_audit_matching -v
```

**43 tests passed in 1.809 seconds.** The end-to-end data check separately verified exact coverage of all 337 expected pairs, all 211 group memberships, preservation of original row fields, blank independent annotations, every recorded evidence hash, the 31-file freeze, the blocked overlap evaluation and app data counts. Machine-readable results: `data/processed/annotation_handoff_20261204/validation.json`.

The first evidence-generation attempt hit its 120-second deadline before creating an output directory. Partial state was inspected before restarting as a bounded background job; the completed run took 129.28 seconds and required no additional collection. The generated review and evaluation directories were created once and earlier outputs were preserved.
