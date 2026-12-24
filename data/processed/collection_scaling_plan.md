# Collection Scaling Plan

Goal: reach 500–1000 matched cross-retailer products (from 125 currently confirmed).

## 1. Current verified state

From human review of labeled data:

- 170 confirmed positive products (matches across retailers).
- 207 hard negatives.
- 377 labeled pairs.
- 125 confirmed cross-retailer products already matched.
- Baseline snapshot DB: `data/processed/catalog.sqlite` (exists).
- Baseline catalog harvest DB: `data/processed/catalog_topup.sqlite` (exists).
- Known scoped listing output: `data/processed/matching_review/scoped_listings.csv`.

## 2. Enabled retailers and expected product coverage

Seven enabled/selected sources (from `config/sources.toml`):

| Retailer | Expected product coverage | Notes |
|---|---|---|
| Electromall | 470+ product links (WooCommerce) | large catalog, first priority |
| SWITCH Electro | Shopify catalogue (electromall-style harvest order per task: SWITCH Electro next) | Shopify sitemaps |
| Electroplus | WooCommerce catalogue | second priority |
| Tangerois | product pages with structured data | third priority |
| Electro Bousfiha | product category pages present | fourth priority |
| ElectroKoban | WooCommerce product pages | fifth priority |
| Leprix | 352 major appliances; price comparator | data reuse permission reported granted (CGU note: user reports school-granted permission) |

Harvestable retailers (for `harvest_catalog_urls.py`): electromall, electroplus, switch_electro, electrokoban, electro_bousfiha, tangerois (leprix excluded: price comparator, not Shopify/WooCommerce sitemap-based).

## 3. Harvesting order (largest catalog first)

1. Electromall (470+ links)
2. SWITCH Electro (Shopify)
3. Electroplus (WooCommerce)
4. Tangerois
5. Electro Bousfiha
6. ElectroKoban

`harvest_catalog_urls.py` internally schedules one worker per host (all six hosts distinct).

## 4. Step-by-step CLI commands

All paths relative to project root. Every step uses a NEW output directory (the scripts enforce "NEW directory" and never overwrite).

Prerequisites: baseline DB `data/processed/catalog_topup.sqlite` and prepared scoping input must exist.

### Step 1 — Harvest catalog inventories (per retailer, in order)

Baseline DB must exist. Create fresh dir per run.

```bash
python scripts/harvest_catalog_urls.py \
  --db data/processed/catalog_topup.sqlite \
  --config config/sources.toml \
  --output-dir data/processed/catalog_harvest_run1 \
  --raw-dir data/raw/catalog_harvest \
  --prepared data/processed/matching_review_topup/scoped_listings.csv
```

Outputs (new dir each time): `inventory.csv`, `excluded_urls.csv`, `endpoints.csv`, `prioritized_seeds.csv`, `summary.json`.

### Step 2 — Collect seed URLs into a NEW staging SQLite snapshot

Use `prioritized_seeds.csv` as seeds; a new output DB each time.

```bash
python scripts/collect_seed_urls.py \
  --db data/processed/catalog_topup.sqlite \
  --output-db data/processed/catalog_topup_seeds1.sqlite \
  --seeds data/processed/catalog_harvest_run1/prioritized_seeds.csv \
  --config config/sources.toml \
  --raw-dir data/raw \
  --report data/processed/discovery/collection_report.json \
  --max-per-retailer 150
```

Note: `--max-per-retailer 150` default; raise to reach full seed set (e.g. 500) if needed, respecting per-retailer bounds.

### Step 3 — Export unlabelled matching review queue

```bash
python scripts/prepare_review.py \
  --db data/processed/catalog_topup_seeds1.sqlite \
  --output-dir data/processed/collection_scaling_review1 \
  --top-k 5
```

Repeat Step 2/3 per retailer in harvest order if needed to gather more candidates; each repeat must use a new output dir / output db / report.

## 5. Rate-limit compliance

- 20 requests/minute per retailer (from `config/sources.toml` `allowed_requests_per_minute = 20`).
- HTTP 429/403 stops a host immediately (stop-on-403/429 enforced by `collect_seed_urls.py`; harvest script logs status codes and errors per endpoint).
- Sequential per-host workers: `harvest_catalog_urls.py` uses `ThreadPoolExecutor(max_workers=len(sources))` with one worker per distinct host.
- No parallel requests against the same host; do not run multiple commands for the same retailer concurrently.

## 6. Success criteria

Target: 500–1000 matched cross-retailer products.

- After collection, run review of the exported queue (Step 3) until review yields ≥500 confirmed cross-retailer matches (currently 125 baseline; need +375 to +875 new matches).
- Match quality check: matched pairs must pass existing preparation gates (URL/action checks, same-host HTTPS redirects, category evidence).
- Stop condition: matched cross-retailer product count (from confirmed review + automated matching audit) reaches 500 or 1000.
- Each stage's `summary.json` must show no DB modification (`database_unchanged=true`) and request logs without unhandled 429/403.

## 7. Blockers

- ComptoirElectro: pending reuse permission (selected=false). Access verified, retention_status "not_approved". Needed for Leprix-like product coverage or comparator-based matching; blocked.
- Electroplanet, Jumia Maroc, Marjane: HTTP 403 (direct fetch blocked; robots.txt accessible). access_status blocked_http_403, allowed_requests_per_minute 0.
- Biougnach, Carrefour Maroc: no online catalogue (brochure/directory only).
- Goldvision, Aswak Assalam, Cosmos Electro: selected=false (not part of target list).

Non-blocking notes: Electromall structured data incomplete on sample pages; ElectroKoban some placeholder prices (0,00 DH).
