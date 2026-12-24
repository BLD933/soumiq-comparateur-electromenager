# Annotation-first handoff — frozen overlap snapshot

## Decision and scope

Stop collection and archive probing. The earlier 1,200-priced-listing objective is retired, not achieved. Work from the existing `catalog_overlap.sqlite` and `overlap_catalog/` exports; preserve earlier databases and review files. `snapshot_manifest.json` records their SHA-256 hashes and the retained discovery ledger. This is a tamper-evident freeze, not filesystem immutability or a deployment/publication authorization.

The frozen cohort contains 1,657 accepted in-scope retailer listings, including 1,076 positive-priced listings and 1,064 explicitly available positive-priced offers. There are 345 provisional cross-retailer exact-key groups overall, 211 when both sides must have a positive price, and 209 when explicit availability is also required. The priced cohort has 337 cross-retailer pairs. Positive price does not establish availability, TTC treatment, equivalent variants or a confirmed product.

Independently confirmed products and valid 15-day outcomes remain **zero**. Even confirmation of every priced group would yield at most 211 groups from this cohort, not the 500–1,000 confirmed-product target. Existing database canonical assignments are legacy assignments, not independent confirmations.

## Active review files

All paths below are relative to the repository root.

- `data/processed/exact_key_audit_overlap/priced_evidence_review/human_review.csv`: working-copy template for the 337 priced pairs, with original identity/variant fields and separate assistant proposal/evidence columns. All independent annotation fields are blank.
- `group_proposals.csv` in the same directory: 211 priced-only group summaries, member IDs, conflicting pair IDs and proposal counts. An unpriced member of the original bucket is not promoted by a priced-only proposal.
- `all_exact_pairs_review.csv`: assistant first-pass pair proposals for the selected priced cohort, despite the legacy filename; not all 673 pairs of the unfiltered audit.
- `primary_listing_evidence.json`: retained primary JSON-LD, complete structured references, explicit specification claims and extraction locators.
- `raw_hashes.csv`: hashes of retained evidence used in the review. Hashes establish byte integrity, not correctness or independence of retailer claims.
- `sample_review.csv`: the original 100-pair audit sample intersected with the priced cohort. It is not a new representative random sample of the 337 priced pairs.
- `summary.json`: exact proposal counts, input hashes, cohort definition and unresolved-group lists. Assistant proposals are not measured model performance.

The wider unlabelled pool remains `overlap_catalog/review_candidates.csv` and `exact_key_audit_overlap/borderline_variant_queue.csv`. Exact-key review alone cannot establish matching recall or representative negative-class performance.

## Independent-human annotation procedure

1. Make a working copy of `human_review.csv`; keep the generated template and frozen inputs unchanged. Review raw titles, URLs, full normalized brand/category/reference, capacity, finish and retained primary evidence on both sides. Preserve every model suffix. For washing machines, review spin speed as well. Unknown is not equal; stainless interiors do not establish an inox exterior, and net/gross/component refrigerator volumes are not interchangeable.
2. Review without the assistant proposal columns visible first where practical, then inspect `proposal`, `proposal_reasons`, `evidence_conflicts`, `unknown_core_specs` and `proposed_group_id`. These are aids, not verdicts. Copied or contradictory retailer JSON-LD may require independent corroboration; do not force a decision when evidence is insufficient.
3. Use the existing intake schema, not the words `positive`/`negative` in the `label` column:
   - Confirmed same variant: `label=1`, `variant_mismatch=0`, and a stable, shared, nonempty `canonical_group_id` for all confirmed members.
   - Confirmed different variant/SKU/specification: `label=0`, `variant_mismatch=1`, and an empty `canonical_group_id`.
   - Confirmed nonmatch for another reason: `label=0`, `variant_mismatch=0`, and an empty `canonical_group_id`.
   - Unresolved or insufficient evidence: leave the independent confirmation fields blank. Record working notes without inventing a confirmed decision.
4. For each completed decision, enter the actual `reviewer`, `review_status=confirmed`, `confirmation_basis=independent_human_review`, an actual ISO UTC `reviewed_at_utc`, and useful `review_notes` identifying the evidence checked. Do not use an assistant identity, invented reviewer or fabricated timestamp. The optional legacy `gold_label`/`gold_group_id` columns are not intake fields and need not be filled.
5. A group must span at least two retailers, have coherent complete identity, contain no known variant contradiction or negative edge, and be connected by positive reviewed pairs. Review group-level conflicts before assigning an ID; do not join a clean pair through an unresolved or contradictory third listing. Known audit conflicts require a documented, versioned correction before promotion; a note does not override the validator.
6. Export only completed confirmations into a separate CSV for `--confirmed-annotations`; partially blank rows do not pass the confirmation gate. Retain unresolved rows in the working sheet. Never rename proposal columns into confirmation columns or bulk-promote assistant output. CSV declarations are checked for coherence but cannot authenticate the human reviewer.

## Governance and limitations — retain in the CRISP-DM report

### Data preparation and source governance

The earlier discovery ledger contains **62 SWITCH Electro endpoint requests retrospectively disallowed by the saved robots rules**, plus four unadvertised sitemap probes. They preceded the current enforcement and guessed-probe removal. Current enforcement does not retroactively make those requests compliant. No prioritized product seed was disallowed by the saved robots rules. Preserve `data/processed/catalog_harvest/summary.json` and `endpoints.csv`; do not rewrite or bury the earlier request history.

Discovery is **incomplete**. The bounded expansion left unattempted candidates and failed requests; its catalogue is not a complete retailer inventory. No further collection or archive probing is performed for this annotation handoff. Explicit tax-exclusive ElectroKoban offers remain excluded, while tax treatment of silent sources is not independently established. Shipping/coupon treatment is not normalized. Retention/access statements and dataset publication rights are separate; deployment/publication remains unestablished.

### Historical outcomes and evaluation

Known 15-day outcomes remain **0**. A crossed-out price, current-price comparison, missing future observation or short observation window is not a valid retrospective label. Missing/incomplete windows must not become negative examples. The price-drop target remains a drop of at least 10% within the defined 15-day horizon, not a substitute regression or short-horizon task.

Three matching implementations exist: character TF-IDF cosine, Logistic Regression and HistGradientBoostingClassifier. `data/processed/matching_evaluation_overlap/report.json` uses the frozen overlap inputs and remains blocked without independent human positives/negatives and adequate family-disjoint coverage; no model scores or fitted artifacts are claimed. The requested three-model price-task comparison cannot be evaluated with zero outcomes. The assignment's per-task versus overall model-count wording is not treated as settled by an implementation claim.

For matching, use the existing family/identity/duplicate-aware split gate, including unlabelled bridging members; review enough positive and negative families outside the exact-key bucket before claiming recall/generalization. Never reuse assistant proposals as evaluation gold.

## Application safeguards and next handoff

`app.py` now reads `overlap_catalog/` and `catalog_overlap.sqlite`. Its price section remains **Unknown / Insufficient History**, with no probability, buy/wait advice or inferred negative outcome. Its map explicitly states that online offers do not guarantee branch price or stock; only evidence-gated official branch markers are plotted. The evidence tab downloads the new blank priced-group human review template and displays the overlap-specific blocked evaluation report.

The internal freeze is December 11, 2026; it does not change the documented submission requirement before December 12 or the December 14 presentation. Before freeze, report actual independently confirmed products, reviewed class/family coverage, eligible historical windows and deployment/publication status. Do not substitute listing totals, provisional groups or code availability for these gates.
