> **AUDIT HISTORIQUE (@ da9d68c, avant les correctifs du 24/12/2026).** Plusieurs constats sont déjà corrigés : `scripts/panel_run.py`, `.python-version`, CI, validateur snapshot, marqueur vérifié gelé, devise MAD, interprétation des modèles expédiés. Lire `README.md` et `AGENTS.md` pour l'état courant.

# Audit — 72 findings — `BLD933/comparateur-electromenager` @ `da9d68c`

Read-only audit by 5 parallel agents: Hygiene/CI (9) · App/UI (18) · Data pipeline (21) · ML (16) · Security (8) = **72 raw, ~65 unique** after dedup (overlaps flagged inline: F08≈F10, F11≈F51, F43≈F66, F68≈F08). Env note: audit ran under Python 3.13 without pandas; repo pins Python 3.12 — test suite itself was not executed.

## A. Hygiene, automation, CI, docs (9)

**F01 [P0] Both cron workflows call a script that does not exist** — `.github/workflows/daily-collect.yml:73,97,109,157`, `daily-targeted-recheck.yml:71,97,145` invoke `scripts/panel_run.py`, absent at HEAD and in every commit (rewritten in `22b61a6`). Next scheduled runs collect nothing; run14 DB frozen at Dec 14. Same pattern: `README.md:275` references missing `scripts/audit_review_alignment.py`. Fix: restore pre-`22b61a6` inline logic or implement `panel_run.py` (`prepare`/`dedicated`/`coverage`) + CI existence check. Effort S/M.

**F02 [P1] No test/lint CI at all** — `.github/workflows/` has only the 2 collectors (`schedule`+`workflow_dispatch` only); 284 test functions never run automatically (`AGENTS.md:83` admits it). Fix: `ci.yml` on push/PR (py3.12 → compileall → unittest → YAML script-existence → staged-package AppTest). Effort S.

**F03 [P1] 747 MiB of snapshots/review queues committed** — `data/processed/` = 747.5 of 756.7 MiB; 33 SQLite = only 101 MiB, rest is review CSVs (`borderline_variant_queue.csv` 91+32 MB, `matching_review_run*/review_candidates.csv` 12–19 MB ×6), superseded run2–run12 DBs, unwired Dec-15 staging (~230 MB), tracked junk (LibreOffice lock, `.POLLUTED_.bak`). `.gitignore:28-29` excludes only `/data/raw/`. Fix: forward-purge superseded queues/DBs, bulk to dated Release assets by SHA-256 (not LFS — Streamlit Cloud doesn't materialise it), size guard. Effort M/L.

**F04 [P1] Nightly automation updates run14, app reads run13; smart16/17 phantom** — workflows mutate only `catalog_expanded_run14.sqlite` (+977 obs vs run13); `appliance_compare/app_data.py:30` defaults to run13, `scripts/package_app.py:11-15` duplicates the registry; `catalog_smart16/17.sqlite` absent (dead branches). Fix: promote run14 with regenerated export+summary hash, or freeze run13 and stop bot run14 updates; single-source registry; ship or delete smart16/17. Effort M.

**F05 [P1] Bot commits binary DB to `main` before coverage guard; errors swallowed** — collect `|| true` → commit → push → guard (`daily-collect.yml:86,105,120,134,157`). A parser regression on main is executed that night and auto-committed — the electromall_v1 pollution pattern. Fix: `build_snapshot.py --check` + tests/smoke before commit; move `--fail-on-zero` guard before push (keep concurrency group, fast-forward-only). Effort S/M.

**F06 [P2] Test gaps: workflows, live fixtures, packaged-app smoke** — no test references workflow YAML; no `tests/fixtures/` (parsers tested on hand-written inline HTML encoding same assumptions as Dec-12 bugs); `AppTest` (`tests/test_app.py:511,556,572,607`) only against repo root, never staged package. Fix: sanitized retained-HTML fixture per retailer; CI AppTest on `package_app.py` output. Effort M.

**F07 [P2] Doc drift — three sources of truth contradict each other and the DB** — "DÉPLOYÉE" (`REPORT_DRAFT.md:42,736`) vs "Error running app" (`README.md:3,68`); map 1 vs 77 vs 92 pins; panel 300 vs 808; "12 retailers" vs 13 in DB; `AGENTS.md:7` "six retailers" vs 15 selected; `AGENTS.md:119` "136 passed" vs 284 tests; `README.md:80` still `catalog.sqlite`; `TASKS.md` 41 unchecked/0 checked. Fix: README Dec-15 matrix as canonical status, date-stamp report §7, correct counts. Effort S/M.

**F08 [P2] Fresh-clone reproducibility rests on prose** — no `pyproject.toml`/`.python-version`/lockfile; `requirements.txt:1-10` pins top-level only (transitives float); unpinned `pip install --upgrade pip` (`daily-collect.yml:64`); documented commands need gitignored `data/raw/`. Overlaps F10/F68. Fix: `.python-version`=3.12, minimal `pyproject.toml`, hashed lock. Effort S.

**F09 [P3] Snapshot naming/versioning: no registry, no tags, duplicated pointers** — 33 overlapping DBs, `git tag -l` empty, pointer duplicated `app_data.py:30-38` vs `package_app.py:11-15`; `build_snapshot.py` without `--check` creates empty DB that passes validation. Fix: generated `SNAPSHOTS.md` registry, single-source in code, tag submission freeze, explicit `--init-empty`. Effort S.

## B. App / UI — SoumIQ Streamlit (18)

**F10 [P1] No in-repo Python pin; `pandas==2.2.3` is a 3.12-era pin** — `requirements.txt:1`; no `.python-version`/`runtime.txt`; `.streamlit/config.toml:1-13` sets no runtime. Defaulted 3.13 → install fails (no cp313 wheels), consistent with broken Cloud deploy. Fix: `.python-version`=`3.12`, confirm in Cloud dialog. Effort S.

**F11 [P2] Next-check indicator can never work: model file exists nowhere** — `appliance_compare/app_data.py:412` loads `models/next_check_clean.joblib`; only `.POLLUTED_.bak` exists; packager ships only future-above-market model. UI blames "insufficient history" (`app.py:551`) for missing artifact. Same root as F51. Fix: ship retrained clean artifact or gate copy on presence. Effort M/S.

**F12 [P2] Verified stores silently lost without `data/raw`, all-or-nothing** — `app_data.py:519-529` raises on missing/mismatched evidence; `appliance_compare/branches.py:72-74` drops all verified rows; packager excludes raw captures, doesn't stage `verified_store_locations.csv`; `showrooms.py` already tolerates missing evidence. Fix: align policies, skip bad rows individually, stage CSV. Effort M.

**F13 [P2] "Include provisional offers" choice on map ignored on return** — saved to `store_origin` (`app.py:117,785`) but checkbox fixed key `show_provisional_offers` (`app.py:488`) session value wins; `navigate()` (`app.py:780-792`) never pops it. Fix: pop key in `open_listing` on mismatch or key by listing id. Effort S.

**F14 [P2] Shortlist shows headline prices for offers with no usable price** — `appliance_compare/shortlist.py:150,186` never checks `usable_available_offer` (16/2,292 run13 offers; structural). Fix: gate both sites. Effort S.

**F15 [P2] Store city/retailer selectboxes lack out-of-options guard** — `branches.py:182,185` verbatim session values vs guard at `:188-190` for sort; options shrink in product-map mode → Streamlit raises. Fix: same reset for city/retailer. Effort S.

**F16 [P2] Magasins page reloads evidence and rebuilds map every rerun** — no caching in `branches.py`: `_load_stores` (`:72`) re-reads/decodes + re-hashes per interaction; ~92 pins + `st_folium` (`:267`) rebuilt even for filter changes; marker clicks do nothing (`returned_objects=[]`). Fix: `@st.cache_data` stamp-keyed like `app.py:65`. Effort M.

**F17 [P3] Promotion badge can render for unavailable offers** — `promotion_depth_display` (`app_data.py:65`) checks only struck>price; badge in unavailable container (`app.py:517,536`). Fix: require `usable_available_offer=="1"`. Effort S.

**F18 [P3] Struck price from latest barred observation, not displayed price's** — `_latest_struck_by_listing` (`app_data.py:374-382`) no date constraint vs offer row (0/33 mismatches today, latent). Fix: constrain to row date or print struck date. Effort S.

**F19 [P3] Price-bound inputs preset session state then pass `value=None`** — `app.py:177-180`, unlike sibling widgets. Fix: drop `value=None`. Effort S.

**F20 [P3] Retailer with two matching offers vanishes from product map** — `_map_quotes` skips match-count≠1 (`branches.py:115`). Fix: deterministic pick (confirmed first, then lowest usable). Effort S.

**F21 [P3] Inverted NL price ranges passed through unordered** — `_extract_bounds` (`appliance_compare/shopping_search.py:291,408`) returns as typed. Fix: `(min,max)`. Effort S.

**F22 [P3] Duplicated helper + double computation in `app_data`** — `_variant_conflict` identical at `app_data.py:259` and `:309` (first dead); `promotion_depth_display` twice per row (`:367`). Fix: delete first, compute once. Effort S.

**F23 [P3] Offer-details toggle 36px under app's own 44px rule** — `app.css:173` vs `app.css:25`. Fix: 44px. Effort S.

**F24 [P3] Hero copy promises "magasins proches" with no proximity source** — `app.py:258`; distance only from manual coordinates. Fix: reword. Effort S.

**F25 [P3] "Autres modèles" caption understates inherited filter scope** — `app.py:459,462`: offer filters silently survive. Fix: category-only scope or name filters. Effort S.

**F26 [P3] Budget shortcuts double-count exactly 4 000 DH** — `app.py:295-298` inclusive bounds (7 000 correctly uses `7000.01`). Fix: `4000.01`. Effort S.

**F27 [P3] Search paths rebuild normalization/facets per call** — `filter_offers` re-normalizes per term (`app_data.py:248-254`); `suggest_search` rescans ×3 (`shopping_search.py:349,544-545`); Levenshtein vs every reference, no length prefilter (`:494`). Fix: hoist haystack, pass facets, bucket by length. Effort M.

## C. Data pipeline & scrapers (21)

Baseline: 19 adapters, 5,638 lines; `_now_utc`×16, `_upsert_listing`×7 byte-identical; similarity ≤0.93; per-site delta ≈ BASE/UA/categories/link-regex/parser fallback. Gen-3 (`electroexpert`/`enandn`, ~25 lines apart) proves target shape.

**F28 [P1] ElectroExpert live-enabled against its own no-live-run note** — `appliance_compare/sources/electroexpert.py:9-12` (429 at request 5, "no live panel run" until cooldown recorded), no guard in `collect()` (`:181-232`), `config/sources.toml:342` `selected=true`. Fix: `selected=false` until dated cooldown or enforced `cooldown_until`. Effort S.

**F29 [P1] `selected` conflates seed vs panel; Electrobayti panel always fails** — `electrobayti.py:29-39` always returns `failed` (seed-only) yet `selected=true` (`sources.toml:357`) → panel exit 2 forever (`scripts/collect_daily.py:119-120`); flipping false blocks seeds too (shared gate `collection.py:59-68`). Toml notes stale for electroexpert/enandn. Fix: `seed_selected`/`panel_selected` split; seed-only → `blocked`. Effort M.

**F30 [P1] Eight gen-1 adapters never stop on 403/429; errors swallowed as empty success** — `tangerois.py:110-117` pattern (electroplus, switch_electro, electro_bousfiha, electrokoban, electromall, leprix, comptoirelectro): non-200/exception→`[]`, success with 0 listings; product loop keeps hitting refusing host. Gen-2/3 already stop (`daiko.py:154-158`). Fix: propagate error + host-stop flag. Effort M (S in F34 base).

**F31 [P1] Price parsers still ×100 / ÷1000 / truncated (executed proof)** — `comptoirelectro.py:51-62` (`1299.00 DH`→12,990,000¢); `electrokoban.py:58-99`=`electromall.py:56-97` (`1299.00`→×100, `1,299.00`→130¢, `1299,9`→×10); `leprix.py:57-66` (`1.299,00`→29,900); `int(float*100)` truncation (`jumia.py:139`). Correct: `refresh.py:45-54`, `daiko.py:131` rounding. Fix: one shared Decimal parser (fr + dot-decimal, reject else) + unit table. Effort S/M.

**F32 [P1] Comptoirelectro latently catastrophic if enabled** (paused today) — `listing_id` from Python `hash()` randomized per process (`comptoirelectro.py:242`); `REQUEST_DELAY_S` (:24) never slept on; no `retailers` row inserted (orphans JOIN-dropped); ovens URL = fridge page (`:32`). Fix: sha256 ids, throttled shared fetcher, retailer row. Effort S.

**F33 [P1] Leprix stores cross-seller minima + page-wide first prices as own available offers** — `leprix.py:84-89,119-149`: `AggregateOffer lowPrice` as own price, aggregate availability→`available`; fallback = first price anywhere on page. Fabricated `available if price` also `electrokoban.py:182`, `electromall.py:179`; refresh opposite (`refresh.py:109-121`). Fix: aggregate→`unknown` or panel-off; delete page-wide fallback; availability only from stock signals. Effort M.

**F34 [P2] Extract shared collection base (root cause)** — `appliance_compare/sources/*.py`; gen-3/refresh/harvest fixes (robots, per-hop allowlist, per-obs transactions, struck/promo, monotonic scheduling) never backported to gen-1/2. Fix: `sources/_base.py` PolicyFetcher+upserts+Decimal cents; per-site ~50–70 lines; ~5,638→~1,600 lines. Retires wiring halves of F30/F31/F33/F36/F38/F40/F41/F42/F43. Effort L.

**F35 [P2] Gen-1 adapters never store `raw_model`** — identical `_upsert_listing` ×7 passes literal `NULL` (`tangerois.py:136-148`); 360/360 NULL in `catalog.sqlite`; matching falls back to title-inferred refs (`preparation.py:138`). Fix: add missing `?`. Effort S.

**F36 [P2] First-Product/`offers[0]` parsing, no identity check; Electromax ListPrice-as-sale** — `daiko.py:98-126`; `electromax.py:105-138` fallback `specs[0]` no priceType check. Contrast `refresh.py:66-76`, `electroexpert.py:82-96`. Fix: reuse `parse_primary_offer` in base; skip ListPrice. Effort M.

**F37 [P2] Struck/promo discarded by panel+seed paths** — `scripts/collect_seed_urls.py:204`, `electroexpert.py:218` insert `NULL,NULL` despite parser returning them; run14 `seed_primary_offer_v1` 2,142 obs/0 struck vs refresh 270/857. Training requires `promotion_flag` (`train_next_check.py:124`). Fix: pass through; record ListPrice as struck. Effort M.

**F38 [P2] Unavailable offers stored with price** — `daiko.py:118-131` (324 electroclub obs run14) vs `refresh.py:120-121` nulling. Fix: price=None if unavailable. Effort S in base.

**F39 [P2] Schema identity dead** — `schema.py:57,59-76`: `UNIQUE(retailer_id,seller_id,source_product_id)` never fires (`seller_id` always NULL); dedup = `sha256(exact_url)` → www/scheme/query variants duplicate listings, split history; no `struck>price` CHECK. Fix: backfill/drop seller_id, canonical identity (`refresh.py:29-31`), CHECKs. Effort M.

**F40 [P2] Whole-run transaction; no `collection_runs` row; errors truncated to 5** — `tangerois.py:196,264` ×16: crash rolls back entire run (orphan raw HTML), early CHECK failure commits ghost listings; panel writes no audit row. Fix: per-product `with db:` + `collection_runs` full errors. Effort M.

**F41 [P2] Config RPM decorative; sleep-after-request bursts on exception** — hardcoded module delays, toml rate never reaches runtime (`collection.py:68-79`); sleep after `get` skipped on raise. Precedents `refresh.py:162-190`, `harvest_catalog_urls.py:240-247`. Fix: pass source config, sleep-before monotonic, `max(60/rpm, crawl-delay)`. Effort M.

**F42 [P2] Runtime robots in only 2 adapters+harvest; gen-3 fails open on 5xx; UA split** — `electroexpert.py:63-75` twin enandn: 5xx→allow-all; gen-2 UA `ApplianceCompareBot/1.0` vs robots-check UA `EHTP-Academic-Collection/1.0` (`refresh.py:21`) — checks a UA crawlers don't send; other 16 rely on static toml notes. Fix: one UA constant, robots in shared fetcher, fail-closed 5xx. Effort M.

**F43 [P2] Blind redirects + off-host substring links (gen-1/2)** — `tangerois.py:113,122-125`, `electrokoban.py:199-202`; default redirect-following, final URL unrecorded, redirected page stored under original URL. Security framing = F66. Fix: `allow_redirects=False`, per-hop https+exact-host, final-URL identity. Effort M.

**F44 [P2] Energy `A+`/`A++`/`A` collapse to `"a"`** — `normalize.py:14,57` strips punctuation; `matching.py:153-154` compares equal, losing variant-conflict signal. Fix: preserve `+` count. Effort S.

**F45 [P3] Caps bias coverage to first-N forever; category URL defects** — only digitronics paginates, jumia sitemaps; page-1 first 3/10/30/50 (`tangerois.py:216`, `daiko.py:212`, `electroclub.py:238-262`); same URL ×3 categories (`tangerois.py:36-38`); electromall "refrigerators"=`/congelateur/` (`electromall.py:34`). Fix: paginate/rotate offset, dedupe+fix URLs. Effort M.

**F46 [P3] No Retry-After; no 5xx circuit-breaker (refresh)** — zero hits in target files; `refresh.py:200-210` continues through catalog on 5xx. Precedent sidecar headers `harvest_catalog_urls.py:254`. Fix: persist Retry-After/status, stop after N consecutive 5xx. Effort S.

**F47 [P3] 6 config sources have no adapter; notes stale** — biougnach/aswak_assalam/carrefour_maroc/cosmos_electro/electroplanet/marjane (25 config vs 19 modules); `load_sources` validates naming not existence (`collection.py:47-53`); two claim `verified_accessible` while notes say no catalogue. Fix: importability check for selected or `collectable:false`. Effort S.

**F48 [P3] Unbounded bodies; gen-2 sidecars hardcode status/URL** — `jumia.py:195` unbounded gzip; `_save_raw` always `"status_code":200`/requested URL even post-redirect (provenance trusts it). Contrast `harvest_catalog_urls.py:256-272` 64 MiB cap. Fix: capped streaming, actual final URL/status in sidecar. Effort S.

## D. ML / data science (16)

Verified sound: family-first partitions, train-only TF-IDF/thresholds, unknown-not-zero labels, quarantine narrative, app fences. Problems are claims/artifacts around the core.

**F49 [P1] Matching F1=1.000 entailed by gate construction; test population redefined** — `matching_evaluation.py:37-40,99-114,130-140`; root `scripts/audit_matching.py:276-288`. Positives 1018/1018 reference-equal, negatives 76/200 → ref-equal-only rule F1=0.964; all dropped cross-partition pairs are negatives; test 262 pos/23 neg (92% vs 84% intake); TF-IDF confusion `[[0,23],[3,259]]` still F1=0.952. Fix (S): ablation without `reference_equal`/`reference_char_jaccard`; print ref-only baseline + drops + prevalence beside every F1=1.000.

**F50 [P1] `train.py` selects shipped matcher by test F1, refits on test** — `scripts/train.py:95-99,104` vs protocol `matching_evaluation.py:341-343`; correct pattern `train_matching_exploratory.py:70-76`; shipped via `app_data.py:41`. Fix (S): select by CV means; manifest limitation "refit includes former test".

**F51 [P1] Invalidated next-check models still tracked/quotable; clean artifact missing** — pre-quarantine manifests (269/416 pairs, 34 pos); clean manifest says "34 positives" vs counts 12; after v2 backfill exactly 1 verified positive/453; `README.md:89-91` still presents F1 .462/.286/.400. App fails closed (Unknown) — doc/artifact risk. Same root as F11. Fix (S): remove/banner `*_INVALIDATED_*`, strike README bullets, regenerate manifest text.

**F52 [P2] "0 supported 15-day labels": evidence stale, pipeline unwired** — blocker cites Dec-4 audit on `catalog.sqlite`; run14: 9 dates, max 7d/listing, `price_labels`=0, `canonical_product_id` = 4 products — 442 intake groups never feed `build_daily_minimum` (`labels.py:118,170-178`; negatives need 15/15 days). Fix: rerun audit on run14 (S); populate canonical ids in nightly build (M), windows completable ~Dec 28+.

**F53 [P1] Shipped future-above-market is temporally worst + miscalibrated** — `train_future_above_market.py:365-368,377-382` picks LR by train OOF AP; temporal test LR Brier .631 (dummy .218) vs HGB .140/AP .722; app shows refit-LR % (`app_data.py:442-490`). Fix (M): temporal fold inside train for selection; calibration if positives allow else rank/tercile. Never select on existing test.

**F54 [P2] Promotion-depth headlines are prevalence artefacts** — `train_promotion_depth.py:339` ungrouped KFold headline; 73% prevalence: dummy F1 .847 vs LR .851; LOTO electromall balanced-acc .5 (=dummy, all-positive); no-retailer ablation AP .883 > headline .867. Fix (S): no-retailer ablation as headline, prevalence+dummy Δ printed, LOTO=chance stated.

**F55 [P2] Temporal holdout: no purge/embargo, no overlap control** — `evaluate_temporal_holdout.py:3-5,154-167,176-187`: ≤3d labels realised inside test period; same listing both sides unreported; median-inferred cutoff. Fix (S): purge `next_check_date>cutoff`, report overlap.

**F56 [P2] Deployment-realistic populations unevaluated** — eval blocks missing ref (`matching_evaluation.py:326-327`), drops cross-family negatives (F49); advisor scored only on easy exact-key pairs; no recall bound. Fix (M, bundle F49): stress slices blank/typo/spec-corrupted positives.

**F57 [P2] Thresholds 0.5 fixed; F1 selection on ≤9 positives** — `matching_evaluation.py:287-295`; `train_next_check_full.py:192-208,156-161` (9 train pos → F1 granular 0/.33/.5; test 3 pos); no calibration in Moroccan trainers. Fix (S): ≥20-positive gate before F1 search; always dummy baseline; calibration only past gate else ranks.

**F58 [P2] Reproducibility: manifests not rerun-identifiable; replay trainer absent; DB defaults differ** — no git/db SHA/versions/argv in manifests; defaults run2 vs run14 vs overlap (+hardcoded 170/207 `train_matching_exploratory.py:118`); `laboratory.py:379` consumes external15 with no trainer in scripts/; clean manifest text absent from HEAD code. Fix: manifest helper (S); unify default run14; restore/archive replay trainer (M).

**F59 [P2] Artifact sprawl: 13 joblibs, 91 `training_*` dirs** — incl. `fullsign_v21…v82`; shipped matcher buried in `data/processed/` (`app_data.py:41`). Fix: `models/INDEX.md`, remove invalidated/superseded (keep reports), move shipped matcher to `models/`. Effort S–M.

**F60 [P2] Cheapest matching gains: URL/source-id/typo features, not embeddings** — `matching_evaluation.py:37-40` no URL features though schema has `product_url`/`source_product_id`. Fix (M): `url_slug_ref_equal`, `source_product_id_equal`, `ref_edit_distance_le2`, evaluated on F56 slices.

**F61 [P2] Blocking recall unmeasured; dead duplicate code** — queue = brand×category top-k (`preparation.py:190-215`), missed rate unbounded; `matching.py:230-245,166,263-264` unused (no importer; `ref_eq→0.95` fallback ignores conflicts); `price_features.py` test-only import while trainers use `train_next_check.build_point_in_time_features`. Fix: cross-block recall bound (M); delete/wire duplicates (S).

**F62 [P3] Replay stats overstate effective n; slider tunes on eval set** — 33,265 windows from 60 products/948 episodes (`thresholds.py:81-112,224-245,292-310`; `laboratory.py:296` hardcoded "Random Forest v1"). Fix (S): print n_products/episodes, block-bootstrap CI, optimism disclaimer.

**F63 [P3] `discovery_score` weights hand-set, unvalidated** — `review_audit.py:56-79,325-331`. Fix (S): validate vs `catalog_quality` or label arbitrary in-app.

**F64 [P3] Competitor features stale; silent all-NaN fallback** — `_price_asof` unbounded (`scripts/competitor_features.py`); bare except→all-NaN (`train_next_check.py:375-390`), manifest unchanged. Fix (S): `days_since_competitor_obs`, log/raise + record source.

## E. Security (8)

Checked clean: SQL fully parameterized; no `verify=False`; no committed secrets in bounded history (clone shallow — run gitleaks on full history pre-submission); no eval/exec/subprocess/upload in app; param validation (`safe_fiche_parameter` `app.py:61-62`); guarded fetchers (refresh/seed/gen-3/harvest); exact direct pins.

**F65 [P1] Pickle `.joblib` auto-loaded, no integrity check (RCE by clone)** — `app_data.py:275` loads then hashes (`:280-281`), no manifest has a hash; `:413` no try/except/hash, `:450` unchecked; 8 binaries staged via `package_app.py:27,38`. Fix (M): pin SHA-256/code-signed, verify before `joblib.load`, fail closed; long-term ONNX/safetensors or restricted unpickler.

**F66 [P2] SSRF/open-fetch in legacy adapters** — all `sources/*.py` except electroexpert/enandn: redirects on, substring link filters (`electromall.py:187,196-198,291`, `jumia.py:174-186` any-host sitemaps, `digitronics.py:190-204`), unbounded `resp.content`. Compromised site → `169.254.169.254`/LAN fetch + memory exhaustion. Overlaps F43. Fix (M): port `refresh.py:190-214` guarded pattern everywhere + body cap.

**F67 [P2] Permission gate accepts self-reported CGU grants** — `collection.py:59-62` passes `user_reported_granted` (22 entries, "written authorization not independently reviewed"); `package_app.py:88` warn-only. Public redistribution of CGU-restricted catalogues. Fix (M): evidence fields (doc/date/granter/scope); split `approved` (fetch+publish) vs `user_reported_granted` (local-only, excluded from package).

**F68 [P3] Supply-chain pinning gaps** — transitive deps float (no hashes/lock), actions by `@v4/@v5` mutable tags, unpinned `pip --upgrade` (`daily-collect.yml:53,58,64,145` + twin) with `contents: write`. Fix (M/S): action SHAs, hashed lock `--require-hashes`. Overlaps F08.

**F69 [P3] SMTP credential hygiene** — `scripts/request_historical_data.py:25-26,8,136`: personal Gmail hardcoded, generic env `mypassword` (shell history/collisions); no secret committed. Fix (S): rename env, getpass/keyring/gitignored `.env`, service account.

**F70 [P3] `raw_path` from DB read unconfined** — `scripts/export_primary_offers.py:125-130` arbitrary local-file read + SHA written to export (oracle); guard exists `showrooms.py:102-110`. Fix (S): require under raw-evidence root.

**F71 [P3] CSV formula injection** — `export_snapshot.py:37-40`, `export_primary_offers.py:210-214`: scraped titles verbatim (`=…` executes in spreadsheets). Fix (S): prefix `^[=+\-@\t\r]` cells with `'`.

**F72 [P3] Store URL as `href` without scheme allowlist** — `branches.py:257,260`: escape ≠ neutralize `javascript:`/`data:`; `resolved_showrooms` never checks scheme. Fix (S): require https, no credentials, at acceptance.

## Highest-value fix per agent

- Hygiene: **F01** restore `panel_run.py`/revert workflows + F02 CI — all other automation is moot until collection runs.
- App: **F10** `.python-version=3.12` (5 min, targets the only known-broken surface).
- Data: **F34** shared `_base.py` (retires ~10 findings); flip F28/F29 config gates before any live run.
- ML: **F49+F56** ablation/stress experiment (~1 day) converts F1=1.000 from kill-shot into demonstrated insight.
- Security: **F65** verify-before-load on every pickle — only RCE-by-clone path.

## Suggested order

1. Tonight (S): F01 fix path, F10, F28, F35, F44, F70–F72, F22, F26, F51 banners/removals.
2. Before Dec-18 submission: F49 ablation in report/slides, F54/F53 headline corrections, F52 audit rerun on run14, F07 doc single-sourcing, F02 minimal CI, F11–F16 app fixes, F31 shared price parser + tests.
3. After submission: F34 `_base.py` refactor, F03 repo purge (filter-repo + Release assets), F04 run14 promotion decision, F65 pickle→non-pickle/hash, F42/F66 runtime robots+SSRF hardening.

## Status update (2026-12-15, post-audit fixes)

Applied and test-verified (Python 3.12 venv, pinned requirements): F01 (`scripts/panel_run.py` implemented), F10, F11 (copy), F12 not applied, F13, F14, F15, F17, F19, F22, F23, F24, F25, F26, F28, F35, F44, F50, F51 (manifest banners + polluted `.bak` removed), F52 not applied, F53 (above-market probability removed from app, replaced by descriptive competitor gap `market_position`; model no longer staged by `package_app.py`), F70, F71, F72. Matching ablation added (`scripts/ablation_matching_run14.py`, `data/processed/matching_ablation_run14.json`; README/report/presentation updated, invalidated bullets bannered). Full suite: **289 tests OK** (284 original + 5 new `tests/test_panel_run.py`).

**Corrections to this audit:** F20 and F21 were reverted after the test suite showed both behaviors are intentional pinned contracts (ambiguous stores excluded from map quotes; reversed price bounds preserved for the UI warning at `app.py:192`). The audit findings F20/F21 above describe the pre-fix code accurately but their "fix" direction was wrong; the original behavior stands. F14 required a fixture update in `tests/test_shortlist.py` (real catalog rows always carry `usable_available_offer`).

**Retrain attempt (2026-12-15):** `scripts/train_next_check.py` on `catalog_expanded_run14.sqlite` (quarantine by `parser_version`) yields 1,035 labeled rows with **1 positive** (1,034 negative, 3,713 unknown); grouped OOF folds go single-class and the trainer aborts before writing any artifact. A clean ≤3-day model therefore cannot be trained honestly yet — positives must accumulate via the now-fixed nightly panel (`panel_run.py`). The app's fail-closed "Unknown" for `next_check_clean.joblib` (manifest present, joblib absent) is the correct state until then; force-fitting on 1 positive would only ever output ≈0 %. Follow-up (same day, user choice A): the app's dead predictor section was replaced by descriptive `listing_price_stats` (current/min/+% vs min, n readings, last change — from the quarantined daily history, no model); `next_check_prediction` removed. Suite: 290 OK.

**15-day-on-listings attempt (2026-12-15):** wiring the saved 15-day model onto listing series was prototyped and reverse-validated against stored replay probabilities; the original trainer was absent, so feature definitions could not be reproduced reliably. Nothing was wired: the replay page keeps its precomputed scores, listing pages keep descriptive stats.
