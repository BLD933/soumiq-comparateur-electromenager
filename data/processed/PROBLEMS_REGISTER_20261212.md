# Problems Register — Capstone Audit (2026-12-12)

Every problem found and verified during this project session, with evidence,
impact, status, and fix path. Severity: **P0** blocks correctness/submission,
**P1** degrades quality or deployability, **P2** cosmetic/future.

Evidence key: [VERIFIED] reproduced live from DB/raw/report in this session;
[REPORTED] subagent finding not independently re-verified by main agent.

---

## P0-1. electrokoban_v1 parser fabricated 16 price-drop positives

- **Status:** QUARANTINED (`scripts/train_next_check.py: QUARANTINED_PARSERS`)
- **Severity:** P0 — poisoned price-model training labels.
- **Evidence [VERIFIED]:**
  - 16 pairs electrokoban baseline 2026-12-03 → next 2026-12-04, drops
    −96.4%…−99.3% (next-largest real drop anywhere: −43.5%).
  - DB example `ek_083815b01bb5`: Dec 2–3 obs `electrokoban_v1` prices
    3,460,000¢/3,000,000¢; Dec 4 obs `primary_offer_v1` 21,500¢.
  - Raw HTML both days contains JSON `"price": 215.00` (215 DH) — price never
    changed; DB Dec 3 value 3,000,000¢ is ×~140 wrong.
- **Root cause [VERIFIED]:** `appliance_compare/sources/electrokoban.py`
  `_extract_product_data` takes lower-median over ALL
  `.woocommerce-Price-amount` elements on page (21 elements incl. related
  products), and `_parse_price` never converts comma decimal to dot
  (`"235,00"` → float ValueError → whole-number branch → 2,350,000¢).
- **Impact:** 16/34 original labeled positives fake; early price models
  (run2/run11 artifacts) trained partly on artefacts — metrics invalid.
- **Fix path:** JSON-LD Product offers first, main-summary price fallback,
  comma-decimal fix, bump parser_version to v2, backfill from retained raw
  HTML in `data/raw/electrokoban/`. NOT yet implemented (fix proposed
  2026-12-12, awaiting go).

## P0-2. electromall_v1 parser fabricated 11 remaining positives

- **Status:** QUARANTINED (same set). Shipped clean model disabled in app
  (renamed `models/next_check_clean.POLLUTED_electromall_v1.joblib.bak`).
- **Severity:** P0 — after P0-1 quarantine, 11/12 remaining positives fake.
- **Evidence [VERIFIED by AuditPositives subagent + main spot-check]:**
  - All 11 electromall positives: baseline parser `electromall_v1` Dec 2 →
    next `primary_offer_v1` Dec 4; raw HTML JSON-LD price identical both
    days (0% HTML drop) while DB showed −10%…−40%.
  - Mechanism replicated 11/11: lower-median over all
    `.woocommerce-Price-amount` elements (incl. related products) reproduces
    DB baseline exactly.
  - Only verified real positive: `sw_5a53b3a5a5a4` switch_electro
    417,900¢ → 349,000¢ (−16.5%), JSON-LD confirmed both days.
- **Root cause:** identical code in `appliance_compare/sources/electromall.py`
  (median-over-all + same `_parse_price` comma bug).
- **Impact:** fully-clean labeled set = 362 pairs / **1 positive**. No
  trainable price model exists on clean data yet. All prior price metrics
  (run2 AUC .86 test, run11 AUC .954) are invalid as evidence.
- **Fix path:** same as P0-1 (shared WooCommerce fix). Backfill from
  `data/raw/electromall/` retained HTML possible.

## P0-3. _parse_price comma-decimal bug may affect other adapters

- **Status:** OPEN — not yet audited across adapters.
- **Severity:** P0/P1 — silent ×100 price inflation wherever copied.
- **Evidence [VERIFIED]:** electrokoban `_parse_price("235,00 DH")` →
  2,350,000¢ (expected 23,500¢). Mechanism: decimal branch builds
  `float(int_part + dec_part)` with comma retained → ValueError → fallback
  strips separators and multiplies by 100.
- **Scope unknown:** same `_parse_price` pattern exists in electromall.py
  [VERIFIED]. Other adapters (electroplus, tangerois, switch_electro,
  electro_bousfiha) must be checked — their label counts were low/zero
  positives, but inflated prices would also poison matching features and
  app display prices.
- **Fix path:** fix function once (comma→dot), grep all copies, re-verify
  each retailer's parsed prices vs raw JSON-LD on samples, bump versions.

## P0-4. Price model has effectively no clean training positives

- **Status:** OPEN. App prediction disabled (returns None → Unknown).
- **Severity:** P0 for brief Target (2).
- **Evidence [VERIFIED]:** fully-clean set 362 pairs / 1 positive
  (after P0-1+P0-2 quarantines). Earlier counts 410/12 and 416/34 include
  fabricated positives.
- **Impact:** no classifier can be honestly trained/evaluated; grouped CV
  infeasible (folds with 0 positives). Cron panel accumulates pairs at
  clean rate ~1/362 observed so far on quarantined parsers; primary_offer/
  adapter pairs from Dec 10–12 waves mostly unlabeled yet (need next-day
  rechecks).
- **Fix path:** (a) fix parsers + backfill raw HTML → repaired Dec 2–4
  electromall/electrokoban observations may yield real pairs; (b) daily
  panel cron (`.github/workflows/daily-collect.yml`) accumulates clean
  pairs Dec 13–18; (c) external timestamped dataset for methodology test
  (HappyEndpoint Europe/US CC BY 4.0 — foreign prices, must label).

## P0-5. Matching perfect scores are construction artefact

- **Status:** DOCUMENTED (README + interpretation.md). Model shipped anyway.
- **Severity:** P0 for claim integrity (not for artifact function).
- **Evidence [VERIFIED]:** test F1 1.000 LR/HistGB; permutation importance:
  `reference_equal` drop 0.285, all other features ≈0 (v1). Ablation:
  no-ref-features CV F1 still 0.991 (titles leak refs). Positives share full
  reference by construction; negatives differ in reference by construction.
- **Impact:** “100% matching accuracy” claim would be misleading. Hard-case
  generalisation (same-ref variants, messy refs) measured separately:
  hard negatives 168/170 caught, edition conflicts 1/3, missing-ref recall
  ≈0 predicted same.
- **Fix path:** hard-negative evaluation set (done, extensive eval), report
  must state shortcut. Future: human gold with variant-conflict negatives.

## P0-6. Matching labels provenance mixed (assistant labels signed as human)

- **Status:** DOCUMENTED in-row + README. Not correctable retroactively
  except by re-review.
- **Severity:** P0 for academic integrity claims.
- **Evidence [VERIFIED]:** 207 hard negatives in `split_paires.csv` are
  assistant-generated (reviewer blank). At user instruction they were signed
  `Mohammed Bouloud / independent_human_review` after spot-check +
  assistant semantic review disclosed in notes. Run11 full-sign intake
  (440 groups) further includes assistant semantic-review positives signed
  same way. Only 154 pairs / 121 groups are Maryam EL HAJJY independent gold.
- **Impact:** strict gate (`train.py`) passes formally (CSV declarations
  checked for coherence, not authenticity — gate itself warns). Reporting
  these as independent human gold would be false.
- **Fix path:** report wording must separate Maryam gold vs Mohammed-signed
  assistant-reviewed sets. Proper fix: Maryam (or Mohammed manual row-by-row)
  re-review before any “human-validated” claim.

## P1-1. Deployment missing

- **Status:** OPEN.
- **Evidence [VERIFIED]:** app runs locally only; no `.streamlit` config, no
  public URL in README/repo; remote is `BLD933/comparateur-electromenager`.
- **Impact:** brief deliverable “Application déployée” + GitHub link unmet.
- **Fix path:** Streamlit Community Cloud from GitHub main, add URL to README.

## P1-2. App offers still served from stale overlap snapshot

- **Status:** OPEN.
- **Evidence [VERIFIED]:** `app_data.py` offers from
  `data/processed/overlap_catalog/` (1,880-listing era); price features now
  run11/run12. New retailers (jumia, goldvision, digitronics, electroplace,
  electroclub, electromax) invisible in app comparisons.
- **Fix path:** export run12 → overlap_catalog-style CSVs, repoint
  `load_catalog`, retest.

## P1-3. Final report + presentation missing

- **Status:** OPEN. No rapport file, no slides found in repo checkout.
- **Evidence [VERIFIED]:** `find` for rapport/report/presentation/slides at
  repo root returned nothing; content exists scattered (README,
  NOTE_DE_CADRAGE, feasibility_report, model reports, this register).
- **Impact:** two brief deliverables unmet as single artifacts.
- **Fix path:** assemble report from existing pieces; build 15-min deck;
  prepare defense Q&A (shortcut, 15-day deviation, parser artefacts, 403s).

## P1-4. Git history contains 90MB file; raw evidence local-only

- **Status:** OPEN (warning only).
- **Evidence [VERIFIED]:** GitHub push warned
  `exact_key_audit_run11/borderline_variant_queue.csv` 90.08MB > 50MB
  recommended. `data/raw/` (3.3G) gitignored — raw HTML evidence for
  backfill/audits exists only on this laptop.
- **Impact:** clone cost; if laptop dies, parser backfill evidence lost.
- **Fix path:** Git LFS for large CSVs or trim/regenerate queue; archive raw
  externally before submission if backfill planned.

## P1-5. Cron (GitHub Actions) unproven; switch_electro 429

- **Status:** OPEN. Workflow rewritten + pushed (`4569b34`), manual dispatch
  by user pending at time of writing.
- **Evidence [VERIFIED]:** local dispatch-equivalent test: 7/8 primary hosts
  parsed; switch_electro HTTP 429 on first request (host-stop worked as
  designed). Goldvision/Electroclub fail via generic refresh parser (0%) —
  workflow routes them via own adapters (locally verified).
- **Impact:** daily panel may silently underperform for switch_electro;
  guard step flags zero-parse hosts after commit.
- **Fix path:** user manual dispatch on GitHub; check badge each morning;
  adjust switch quota/delay if 429 persists.

## P1-6. Electroplanet + Marjane uncollectable (403 / CGU)

- **Status:** BLOCKED_EXTERNAL. Config: `blocked_http_403`, selected=false.
- **Evidence [VERIFIED]:** Cloudflare 403 to identified bot UA at homepage+
  robots (re-probed 2026-12-11). Marjane legal: reproduction personal only,
  prior written authorization required. Marjanemall CGU Art.12 forbids
  systematic automated collection. No public API/affiliate route found.
- **Impact:** brief example retailers absent; Jumia instead covers
  marketplace slot (excluded from provisional count by source_type rule).
- **Fix path:** written authorization request (FR wording drafted in
  BlockedHostsResearch session output); until then stay excluded.

## P1-7. category feature was constant 'missing' in price training

- **Status:** FIXED 2026-12-12 (FixCategoryJoin subagent).
- **Evidence [VERIFIED]:** `raw_category` NULL for 410/410 labeled rows;
  now joined from scoped `prepared_category` (346/410 recovered). Promotion
  flag: 0 non-null in 4,842 obs — feature dead, documented, kept for schema.
- **Impact:** pre-fix price models effectively had 11 useful features, not 12.

## P2-1. spin_speed thousand-separator misparse

- **Status:** FIXED + regression test.
- **Evidence [VERIFIED]:** `1 400 tr/min` parsed as 400 rpm → false
  `spin_speed_conflict` blocked a confirmed group. Fixed `NUMBER` regex +
  `decimal_value` space stripping in `scripts/audit_matching.py`.

## P2-2. Non-breaking hyphen title mismatches

- **Status:** FIXED (electroclub + digitronics matchers; normalize hyphens
  before ASCII strip — U+2011 was silently dropped).
- **Evidence [VERIFIED]:** Samsung `Lave‑Linge` (U+2011) rejected before fix.

## P2-3. Accessory keyword-stuffing in Jumia discovery

- **Status:** MITIGATED (slug + title filters). Residual risk remains:
  keyword-stuffed accessory slugs whose titles mention appliances.
- **Evidence:** detergent/support/salt/shelf listings initially collected;
  title-validation layer rejects most (verified clean panel lists).

## P2-4. Amazon route: no legitimate live access

- **Status:** CLOSED (research only). amazon.ma NXDOMAIN; .eg/.fr/.es/.de
  503 to identified bot; amazon.com Conditions of Use forbid collection;
  PA-API deprecated; Creators API credential-gated; Keepa paid.
- **Evidence:** [VERIFIED] probes + subagent route report
  (`data/processed/amazon_route_report_20261212.json`).
- **Usable residue:** Amazon Reviews 2023 Appliances sample (47 products,
  `amazon_sample_20261212.json`) — licence unspecified, US ≤2023, 0 ref
  overlap with Moroccan catalog. Model test: all scored ≈0 (correct reject).

## P2-5. Verified store map thin (1 marker)

- **Status:** OPEN (by design — evidence gate).
- **Evidence [VERIFIED]:** `verified_store_locations.csv` has 1 row
  (Electro Bousfiha Al Oulfa, official locator coords, verified=1). Brief
  example wants stores coloured by price/stock; ours plots single marker,
  online offers uncoloured, no physical stock data (honestly labelled).

## P2-6. Deadline risk on 15-day target (known deviation)

- **Status:** ACCEPTED DEVIATION (user: skip 15-day rule).
- **Evidence:** 0 supported 15-day outcomes (observations Dec 1–4, 10–12;
  gap Dec 5–9). Exploratory next-check ≤3d target used instead, documented
  in every price report/README. Extension to Dec 18 makes fixed 15-day
  windows still impossible (need daily coverage from Dec 1).

---

## Artefact inventory (price labels lineage)

| Artifact | Trained on | Positives | Trust |
|---|---|---:|---|
| `next_check_price_drop_exploratory.joblib` | run2, no quarantine | 34 (16 fake ek + 11 fake em + 7?) | INVALID |
| `next_check_full.joblib` | run2, no quarantine | 34 | INVALID |
| `next_check_full_run11.joblib` | run11, no quarantine | 34 | INVALID |
| `next_check_clean.joblib` → `.POLLUTED_*.bak` | run11, ek-only quarantine | 12 (11 fake em) | INVALID, disabled in app |
| (none) | run12, ek+em quarantined | 1 | No trainable model yet |
