# New-retailer onboarding check — 2026-12-15

Desk research only. No product pages fetched, no config changed, no retailer enabled.
Evidence: `policy_latest.json` + retained `robots.txt`/home captures in this directory.
User-Agent: `EHTP-Academic-Collection/1.0 (educational research)`.

## Policy check (robots + home only, 2026-12-15T10:34Z)

| Retailer | robots.txt | Home | Products allowed | Crawl-delay | Platform (indexed) | CGV page indexed |
|---|---|---|---|---|---|---|
| ElectroExpert | 200 | 200 | yes | none | Shopify | yes (contents unverified) |
| Electrobayti | 200 | 200 | yes | none | WooCommerce | delivery/returns + warranty indexed |
| N&N électro (enandn.com) | 200 | 200 | yes | none | PrestaShop | not verified |

No 403/429, no Retry-After. Robots allowing the identified UA is **not** retention permission.
Home captures for ElectroExpert and Electrobayti were capped at 600,000 bytes (truncated reads); N&N home was complete at 122,984 bytes. Robots files are complete.

## Exact-model leads vs current targets (search snippets only)

| Retailer | Model | Current status | Potential |
|---|---|---|---|
| ElectroExpert | Samsung DW80H73YBFF dishwasher | one usable retailer (Electromall) | **+1 strict candidate** if available/priced/clean + human-confirmed |
| ElectroExpert | Bosch WGB2560XME washer | incompatible retailers (Electromall+Switch) | possible +1 via a clean compatible subgroup; uncertain |
| ElectroExpert | Bosch KGN362LDF, HUA736ER0, LG F2X5PYNY6 | already strict | +0 |
| N&N | Samsung WW80TA046AX1MF washer | one usable (Switch, title-inferred) | **+1** (same identity also at Electrobayti — count once) |
| N&N | Whirlpool W6W045SRFR washer | one usable (Electromall) | **+1** |
| N&N | Bosch WAN282X1MA washer | one usable (Electromall) | snippet says out of stock → likely +0 usable |
| Electrobayti | Samsung WW80TA046AX1MF washer | as above | duplicate of N&N identity |

Sampled ceiling from these pages alone: core strict 270 → at most 273–274; expanded 294 → at most 297–298
(probabilities not assessed; every gain still needs primary-gate pass + independent human confirmation).
Distinct overall counts (991 core / 1,107 expanded) do not change — all models already counted.

Real value would come from a full catalogue intersection per retailer (as done for the current 10),
not from these sampled pages. That requires inventory discovery + product collection.

## Blockers before any collection

1. **Retention permission not recorded** for ElectroExpert, Electrobayti, N&N. Project gate needs
   user-reported school permission (or written authorization) per retailer, as for the current 10.
   User-reported permission is not independently reviewed written authorization.
2. CGV contents unverified (only indexed existence). Read CGV before enabling.
3. Add `config/sources.toml` entries (rate ≤20 RPM, robots URL, selected=true only after permission)
   and platform adapters (Shopify/WooCommerce/PrestaShop patterns already exist in codebase).
4. Seed URLs must be query-free canonical product URLs; stop host on 403/429; new staging DB only.

## Recommendation

1. User confirms/reports permission for ElectroExpert + N&N first (snippet evidence strongest).
2. Add config + adapters, run bounded catalogue discovery, intersect with the 687 core targets.
3. Collect second offers into a **new** staging snapshot; re-export (core + expanded separately);
   prepare blank grouped review pairs. Frozen stage2/supplement snapshots stay read-only.
