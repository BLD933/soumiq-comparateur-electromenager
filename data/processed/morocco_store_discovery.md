# Morocco appliance-store discovery — 2026-12-01

## Result and limits

163 **candidate branch entries**, spanning 29 source-derived city/locality labels and 59 retailer-name labels. This is a discovery catalogue, **not a census of every store in Morocco**, not 163 independently verified operating shops, not product data, and not a count of approved scraping sources. Four unresolved possible-duplicate pairs remain, so the entry count is not a proven distinct-store count. City labels are not administrative-boundary verification.

Three research subagents handled manufacturer-listed branches, named chain locators, and regional independent stores. Parent research added Goldvision and Aswak Assalam. Manufacturer locators favour retailers stocking that manufacturer's products; directories are incomplete and may be stale. Product prices, present-day inventory, opening hours, coordinates, API access, and website-collection permission were not established by this exercise.

## Outputs

- `morocco_store_candidates.csv`: merged candidate entries with deterministic IDs, address, evidence URL(s), source level, permission status, and source-record references.
- `morocco_store_evidence.csv`: all 199 evidence records, including 19 user-supplied records; 196 included records and 3 excluded leads. Original address/name variants and inclusion decisions preserved here.
- `morocco_store_coverage.csv`: candidate counts and evidence tiers by city/locality label.
- `morocco_store_identity_conflicts.csv`: four unresolved identity pairs retained separately, not silently merged.
- `store_discovery_manufacturer.csv`: 86 rows from the official Dyson Morocco locator.
- `store_discovery_retailers.csv`: 27 rows from named chain sources; furniture-only Electro Bousfiha Meknès branch excluded from the merged appliance catalogue.
- `store_discovery_regional.csv`: 49 regional rows, including official-site evidence and explicitly unverified directories.
- `store_discovery_parent.csv`: 18 rows from Goldvision and Aswak Assalam official locators.

Source-record prefixes: M = manufacturer; R = retailer locators; G = regional discovery; P = parent locator research; U = user-supplied permission list. Number is one-based CSV data-row number, excluding header. U records map to original JSON store order. Each evidence row also retains its source-file path.

## Evidence tiers in merged candidates

| Strongest source per candidate | Entries |
|---|---:|
| Official retailer page | 51 |
| Official manufacturer locator | 67 |
| Directory; not independently verified | 41 |
| Official-site search snippet; incomplete address | 1 |
| User-supplied only; no external corroboration | 3 |

Official-source evidence supports the published branch claim, not a recent physical visit, freshness guarantee, stock claim, or collection licence. Some linked websites in directory records are unverified associations, including social profiles; `official_website` retains the discovery schema name but must be read together with `evidence_level` and notes.

## Permissions

17 entries link explicitly to user-reported branch permission. The other 146 remain `not_established`. No user permission was extended to another branch, a chain-wide website, third-party platform, or public redistribution. All public-redistribution fields remain unestablished; no product collector was enabled by store discovery.

The 19 original user records remain intact in ignored `data/raw/user_supplied/2026-12-01/store_permissions.json`. Two have city-only addresses and remain leads rather than located branches: Easy Way Technology Rabat and the unspecified Electroplanet Tangier branch. The third excluded evidence record is the furniture-only Meknès branch. Of the 17 located user entries, 14 were reconciled with external evidence and 3 remain user-only.

## Reconciliation policy

Only explicit, reviewed same-branch evidence was merged; brand/city equality alone was insufficient. A retailer's own locator was preferred to manufacturer evidence, while both original records remain in the evidence CSV. NFKD/case/punctuation normalization was used only for deterministic IDs, not as proof that different addresses refer to the same premises. Tanger/Tangier and Béni Mellal/Beni Mellal spelling variants were normalized without inventing coordinates.

Unresolved examples:

- Electro Bousfiha Tanger: manufacturer lists number 66; retailer locator and user list number 9 on Moulay Youssef. No relocation or second-branch conclusion assumed.
- Electro Bousfiha Rabat: manufacturer and retailer address wording not independently reconciled.
- Electroplanet Marrakech Targa/Massira: locator provides two names with potentially overlapping premises.
- User Electroplanet Marrakech Marjane Square versus manufacturer Menara: same road does not establish identical premises.

Electromall is described by its official page as a pickup point, not assumed to be a full showroom. Wholesale-only/retail uncertainty is retained in directory notes. The Biougnach Béni Mellal search snippet has an incomplete address. Aswak Assalam's 'Essaouira El Jadida' branch is assigned the locator city Essaouira, not El Jadida city. City/locality conflicts, including Zenata and Aïn Attig, need geospatial review before mapping. All coordinates remain blank and `location_verified=0`.

## Primary discovery sources

- Dyson Morocco manufacturer locator: https://www.dyson.ma/where-to-buy.aspx
- Electro Bousfiha locator: https://electrobousfiha.com/content/7-nos-magasins
- Biougnach stores/about page: https://www.biougnach.ma/site/about-us
- Tangerois locator: https://tangerois.ma/index.php?controller=stores
- Goldvision locator: https://goldvision.store/pages/nos-magasins
- Aswak Assalam locator: https://aswakassalam.com/nos-magasins/
- Regional source URLs appear individually in the evidence CSV. Directory-derived facts are leads, not official confirmations; their inclusion does not establish database republication rights. Review source reuse terms before external redistribution of the catalogue.

## Remaining geographic and acquisition gaps

Coverage extends beyond the four user-supplied cities to locations including Fès, Meknès, Oujda, Nador, Agadir, Kénitra, Tétouan, Safi, Settat, Taza, Errachidia, Ouarzazate, Laâyoune, and Boujdour. This does not mean all shops in those cities were found. Dakhla had no sufficiently specific named shop/address accepted in this pass. Rural areas, small towns, informal shops, social-only sellers, branches missing from inspected locators, and recently opened/closed stores remain undercovered. No absence claim is made for any city.

Next data work: verify candidate identities and retailer domains; resolve address conflicts; establish website-specific collection scope before source activation; inspect actual appliance listings; geocode only with traceable location evidence. Discovery alone does not resolve daily historical price coverage or create 15-day labels.
