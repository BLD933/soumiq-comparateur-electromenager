# Comparateur intelligent des prix d’électroménager

**URL Streamlit Community Cloud :** https://comparateur-electromenager-jagerwbzvziutucregdalv.streamlit.app/ (branche `main`, fichier `app.py`). Accès public, catalogue, prévisions, carte et parcours d'accueil vérifiés dans un navigateur le 20 décembre 2026 après réveil de l'application.

**Prévisions — devise unique MAD :** tous les prix sont exprimés en **dirham marocain (MAD)**. Le panneau historique `external15` a été converti une fois en MAD aux taux fixes du 7 février 2025 (EUR 10,3835 ; GBP 12,4575 ; USD 10,0109 MAD, arrondi au centime), les doublons produit-jour ont été réduits au minimum quotidien, puis le modèle v5 a été réentraîné et le rejeu régénéré ; aucun EUR, GBP ou USD ne subsiste dans les données livrées.

Projet de fin de module **Data Science — 2ᵉ année GIS, EHTP**.

**Équipe :** Mohammed Bouloud et Maryam EL HAJJY.

## Objectif

Développer une application web permettant de comparer les prix d’un même appareil électroménager entre plusieurs enseignes et d’estimer la probabilité d’une baisse de prix, afin d’aider les consommateurs à choisir **où et quand acheter**.

## Sujet et fonctionnalités attendues

Le sujet n° 5 du capstone comporte deux tâches de modélisation :

1. **Appariement des produits :** déterminer si deux fiches provenant d’enseignes différentes décrivent le même produit, malgré des noms ou descriptions différents.
2. **Prédiction des baisses de prix :** prédire si le prix d’un produit diminuera d’au moins **10 % dans les 15 jours**.

L’application doit permettre de rechercher ou sélectionner un produit, de comparer ses offres et d’afficher les prédictions séparément des prix observés.

Une **carte géospatiale** doit être intégrée à l’application déployée. Le sujet propose une carte des magasins proches de l’utilisateur. Seules les coordonnées auditées pourront être affichées comme **« verified store locations »**. Avertissement à reprendre dans l’application et le rapport : **les prix et stocks en ligne ne sont pas garantis dans ce magasin sans vérification spécifique à cette adresse**. Une adresse ou des coordonnées vérifiées ne prouvent ni le prix ni la disponibilité en magasin.

## Données

- **Volume attendu :** 500 à 1 000 produits avec leurs prix dans différentes enseignes, et non simplement 500 à 1 000 observations.
- **Collecte :** données réelles issues de sources hétérogènes ; le sujet prévoit un scraping quotidien.
- **Enseignes citées à titre d’exemple :** Electroplanet, Jumia, Marjane et Biougnach. Leur intégration reste à vérifier.
- **Variables indicatives :** marque, référence, capacité, classe énergétique, prix, prix barré, enseigne, période promotionnelle et historique des prix.

L’équipe prévoit d’utiliser des **observations historiques horodatées** pour entraîner et évaluer la prédiction à 15 jours sans attendre de nouveaux résultats futurs. Leur disponibilité, leur provenance et leur couverture restent à valider. Un prix barré ne constitue pas, à lui seul, un historique vérifié.

Les règles de calcul de la baisse — prix de référence, enseigne, frais, promotions et limites de la fenêtre — devront être explicites. Les fenêtres historiques incomplètes seront traitées comme inconnues, pas comme des absences de baisse.

## Démarche et évaluation

Le travail suivra les six phases **CRISP-DM** : compréhension du métier, compréhension des données, préparation, modélisation, évaluation et déploiement.

Le cahier des charges demande :

- la comparaison d’au moins **trois modèles** ; le texte ne précise pas si ce minimum vaut par tâche ou globalement. Par choix conservateur de l’équipe, le plan vise désormais **au moins trois approches distinctes par tâche**, sous réserve de données réellement évaluables ;
- une validation croisée et des métriques justifiées ;
- une interprétation des résultats, par exemple avec SHAP ou l’importance des variables.

L’évaluation devra éviter les fuites liées aux doublons de produits et à l’utilisation d’informations futures pour prédire les prix.

## Livrables et échéances

- Rapport comprenant la note de cadrage et l’ensemble des phases CRISP-DM.
- Jeu de données structuré.
- Application web déployée et documentée.
- Dépôt GitHub contenant les livrables et le lien de l’application.
- Présentation éditable : `Soutenance_EHTP_2026.pptx` ; version PDF : `Soutenance_EHTP_2026.pdf`.
- Soutenance de **15 minutes**.

**Remise : le 18 décembre 2026**, après prolongation de l'enseignant communiquée par Mohammed le 7 décembre (date initiale : avant le 12 décembre). Le chef d’équipe transmet le lien GitHub dans l’espace de conversation Teams à `fadil@ehtp.ac.ma`.

**Soutenance et contrôle d’évaluation du cours : initialement le 14 décembre 2026 ; aucun changement communiqué.** La prolongation de remise ne confirme pas un report de ces événements.

## État des exigences — contrôle du 24 décembre 2026

| Exigence | État |
|---|---|
| CRISP-DM (six phases) | Documentées dans le rapport et la présentation ; leurs analyses historiques sont datées et leurs statuts courants sont mis à jour au 24 décembre 2026. |
| 500–1 000 produits multi-enseignes | **Atteint par validation automatique acceptée par l'enseignant (rapporté par l'équipe, 21 décembre 2026).** **535 produits validés par règle** dans 13 catégories d'électroménager (316 avec ≥3 enseignes, 498 avec ≥2 offres disponibles prix), fichier `data/processed/second_retailer_acquisition_20261221/rule_validation/rule_validated_products_v4_integrated/rule_validated_products.csv` produit par `scripts/validate_rule_based_products.py` : référence marque/catégorie/modèle exacte, ≥2 enseignes avec prix positif, ≥2 preuves brutes hash-vérifiées, conflits non résolus exclus, 82 résolutions de conflits et 69 réaffectations de référence de titre tracées, 3 groupes variant mismatch exclus. L'intégration Electroplanet/Marjane (285 annonces collectées par navigateur avec 4 preuves HTML hash-vérifiées ; 100 correspondances exactes sans conflit, 95 offres retenues) ajoute **35 nouveaux produits** et renforce 60 groupes déjà validés. Ce n'est pas une confirmation humaine indépendante : les 125 produits confirmés par revue humaine et l'ancien plafond de 275 identités restent la borne de revue humaine. |
| Phase données | **Terminée (24 décembre 2026).** Catalogue marocain collecté et validé par règle : 3 165 listings, 9 678 observations (13 enseignes, dernière observation 2026-12-22), 2 303 listings acceptés et 1 486 offres utilisables dans run14, et **535 produits multi-enseignes validés par règle**. Le panneau marocain de prix historiques `data/processed/external15/panel.csv` (15 850 minima quotidiens, 19 produits électroménager, 2018-05-03 → 2026-11-01, `country=Maroc`, **devise unique MAD**) fournit 15 470 fenêtres 15 jours complètes (2 418 positives). La validation par règle reste distincte de la confirmation humaine indépendante (125 produits). |
| Prévision de baisse 15 jours | Modèle **`external15_price_drop_v5.joblib`** entraîné sur le panneau marocain MAD (`data/processed/external15/panel.csv`), vote régularisé RF+ET+LR calibré (seuil 0,20). Holdout chronologique (4 359 lignes, 797 positives) : AP 0,409, ROC-AUC 0,710, précision 0,416, rappel 0,476, F1 0,444. Artéfact, rapport et rejeu (4 345 lignes MAD) inclus dans le paquet ; l'application affiche la prévision par fiche dans la page produit (section séparée des prix observés) et le rejeu historique dans Prévisions/Démo 15 jours. |
| Comparaison et interprétation | TF-IDF, régression logistique et HistGradientBoosting sont comparés en validation groupée. Le matcher expédié (`training_rule_based_535_v1`, régression logistique) est entraîné sur les 535 produits marocains validés par règle (534 utilisés, 4 166 paires : 2 083 positives / 2 083 négatives) et obtient F1 0,985 en CV et 0,970 au test (précision 0,993, rappel 0,949, ROC-AUC 0,992) ; face aux mêmes 720 paires de test, l'ancien artefact donne F1 0,939. Ces scores mesurent l'accord avec la règle, pas avec une gold humaine. L'évaluation stricte sur déclarations humaines demeure bloquée par une contradiction d'annotation ; `reference_equal` reste un raccourci dominant. Interprétation du modèle expédié : `data/processed/interpretation_shipped_models_20261224.json` — décomposition linéaire exacte (log-odds) + importance par permutation (`reference_equal` en tête : 4,81 en |contribution| et 1,27 en perte de log-loss), complétée pour le modèle prix par l'importance par permutation du holdout (`price_vs_alltime_max`, `prev_drop_depth_15` en tête). Les exports scoped manquants limitent l'interprétation matching à un sous-ensemble reconstruit (2 858 paires, 441 produits) ; ce n'est pas le split de test exact. |
| Jeu de données structuré | Le dépôt contient des snapshots SQLite et exports d'offres documentés ; le compteur courant run14 est de **3 165 listings**, **9 678 observations** et **13 enseignes** (dernière observation 2026-12-22T08:36:52Z), avec 2 303 listings acceptés et 1 486 offres utilisables. Les huit tables sont exportées en CSV dans `data/processed/run14_catalog/raw_tables/` (vérifié) ; le CSV et le résumé des 535 produits rule-validés, le rapport et l'artefact du matcher, le panneau MAD et le modèle de baisse 15 jours sont versionnés. `scripts/build_snapshot.py --check` passe sur `catalog.sqlite` et `catalog_expanded_run14.sqlite`. |
| Application déployée et documentée | L'URL publique a répondu **HTTP 200** le 24 décembre (sonde `curl` de la coquille Streamlit ; navigation complète et catalogue servi non revérifiés dans cette sonde). L'entrée locale et le paquet utilisent run14 et incluent le matcher rule-based, le modèle de baisse 15 jours external15 v5 (score par fiche dans la page produit + rejeu), et le marqueur magasin vérifié via `verified_store_frozen.json` (fallback sans `data/raw`). Le CSV des 535 groupes reste séparé du snapshot catalogue. |
| Carte des magasins | Carte publique chargée le 20 décembre; les positions approximatives sont signalées. Les prix en ligne ne prouvent ni prix ni stock en magasin. |

### Corrections d'audit — 24 décembre 2026

- **Devise unique MAD** : panneau, rejeu et application sans EUR/GBP/USD (conversion documentée dans `config/external15.toml` et `data/processed/external15/audit.json`) ; modèle v5 réentraîné sur 15 850 minima quotidiens MAD.
- **Validation snapshot** : règle `unavailable` + prix corrigée dans `scripts/build_snapshot.py` ; `--check` passe sur les deux bases ; les huit tables run14 sont exportées dans `data/processed/run14_catalog/raw_tables/`.
- **Marqueur magasin vérifié** : `data/processed/verified_store_frozen.json` + `data/processed/verified_store_locations.csv` embarqués dans le paquet ; le loader accepte le repli gelé sans `data/raw`, tout en refusant un hash modifié.
- **Prévision par fiche branchée** : section « Prévision de baisse à 15 jours (modèle v5 — exploratoire) » sur la page produit ; le rejeu historique reste dans Prévisions/Démo 15 jours.
- **Interprétation des modèles expédiés** : `data/processed/interpretation_shipped_models_20261224.json` (décomposition linéaire exacte + importance par permutation matching et prix) ; SHAP historique des modèles antérieurs conservé séparément.
- **Automatisation** : CI ajoutée (`.github/workflows/ci.yml` : compileall, `build_snapshot --check`, 316 tests, staging paquet) ; `scripts/backtest_price_alerts.py` et `scripts/audit_review_alignment.py` restaurés.
- **Résidu opérationnel** : le dépôt distant `BLD933/soumiq-comparateur-electromenager` n'a aucun run Actions alors que l'ancien dépôt `BLD933/comparateur-electromenager` en compte 34 (dernier recheck ciblé en échec sur « Commit panel DB + reports ») ; confirmer le dépôt canonique de soumission et le dépôt source Streamlit Cloud.

## Organisation du travail

- [Liste complète des tâches](TASKS.md).
- [Tâches de Mohammed Bouloud](Mohammed_Bouloud.md) : collecte, historiques, prédiction des baisses et déploiement.
- [Tâches de Maryam EL HAJJY](Maryam_EL_HAJJY.md) : appariement, interface, carte et assemblage du rapport/de la présentation.

Les fichiers individuels précisent les responsabilités partagées et les échanges nécessaires entre les deux membres.
## Project runtime and data status

Python 3.12 runtime, SQLite schema and source adapters are configured. The current catalog is `data/processed/catalog_expanded_run14.sqlite` (3,165 listings, 9,678 observations, 13 retailers, latest observation 2026-12-22T08:36:52Z); earlier snapshots are preserved. Configured collection uses user-reported school permission, not independently reviewed written authorization. ComptoirElectro remains disabled pending its data-reuse response. The local read-only Streamlit app, deployment package and three matching approaches are in place; the current matcher is trained on the 535 Moroccan rule-validated products and the 15-day price-drop model on the Moroccan `external15` panel in MAD. The product page shows the per-listing prediction separately from observed prices, with retrospective replay in Prévisions. The public URL returned HTTP 200 on 24 December (shell probe; full in-app navigation to re-verify). See `data/processed/feasibility_report.md` for dated coverage limitations.

### Data phase status

**Completed (24 December 2026).** The Moroccan data phase is complete: 3,165 listings and 9,678 observations across 13 retailers (latest observation 2026-12-22), run14 export with 2,303 accepted listings / 1,486 usable offers, and **535 rule-validated multi-retailer products** in `data/processed/second_retailer_acquisition_20261221/rule_validation/rule_validated_products_v4_integrated/` (13 categories; 316 with ≥3 retailers, 498 with ≥2 usable priced offers). The Moroccan 15-day price panel `data/processed/external15/panel.csv` supplies the historical training/evaluation data in MAD only (15,850 daily minima, 19 products, 2018-05-03 → 2026-11-01, 15,470 complete 15-day windows, 2,418 positives). Rule validation is not independent human confirmation; the human-confirmed count remains 125. The bullets below are historical snapshots from 4–12 December and are superseded by this completion status.

- **125 groups declared** in `paires_confirmees.csv` across four target categories: dishwasher 40, washing machine 44, refrigerator 27, oven 13, plus one uncategorized product. This is a declaration, not a validated count: the file fails the run13 checks (finish conflicts in four groups), and the run13 UI currently leaves `APPLIANCE_CONFIRMED_ANNOTATIONS` unset.
- **5 retailers:** electro_bousfiha, electromall, electroplus, switch_electro, tangerois.
- **377 labeled pairs:** 170 confirmed positives (Maryam EL HAJJY, independent_human_review, 2026-12-05) plus 207 hard negatives generated as assistant proposals (not human-confirmed; reviewer fields blank).
- **Train/validation/test split:** 236 / 79 / 62.








- **Matching model — strict-gate artifact trained (2026-12-11, disclosed provenance):** negative sheet signed by Mohammed Bouloud at his instruction after spot-check, with assistant semantic review disclosed in-row (`negative_reviewer_sheet_SIGNED.csv`, 207 rows); merged with Maryam's positives excluding 16 pairs in 4 gate-conflicting groups (154 positives kept, `confirmed_annotations_merged.csv`) → `scripts/train.py` status `evaluated`, artifact `data/processed/training_human_gold_v1/models/matcher_pipeline.joblib` (Logistic selected). Perfect LR/HistGB CV/test F1 (1.000) remain a construction artifact (`reference_equal` separates by dataset design); TF-IDF cosine test F1 0.69. Four conflict groups still need documented reviewer resolution before inclusion; assistant semantic review must not be described as independent manual review of all 207 pairs. Ablation 2026-12-15 (`data/processed/matching_ablation_run14.json`, script `scripts/ablation_matching_run14.py`): the `reference_equal` rule alone scores test F1 0.976 (full intake 0.964; positives ref-equal 1018/1018, negatives 76/200); LR/HistGB reject all 23 run14-v2 test negatives (13 ref-equal + 10 ref-unequal) while TF-IDF cosine rejects 0/23 (specificity 0). Recall on genuinely different-reference positives remains unmeasured by construction.
- **New retailer collection (2026-12-11/12, identified-bot, robots-verified):** adapters added and enabled for Jumia (`catalog_jumia_20261212.sqlite`, 23 priced listings after accessory cleanup), Goldvision (20/20 priced+available), Digitronics (33/33 priced), Electroplace (35/35 priced), Electroclub (40/40 priced) — each in its own staging DB, pending merge into the next expanded snapshot (normalization/scope/matching-review rerun required; staging listings are not yet in the 2,204-listing run3 snapshot). Electromall seed tranche collected into `catalog_expanded_run3.sqlite` (+180 listings, +101 priced, run2 untouched). Electroplanet and Marjane remain blocked (Cloudflare 403 to identified bot; Marjane/Marjanemall CGU requires prior written authorization) — see `config/sources.toml` notes.
- **Product numbers on `catalog_expanded_run11.sqlite` (2026-12-12):** 3,165 listings (12 retailers inc. marketplace jumia), 4,723 observations, exact-key audit: **529 provisional cross-retailer exact-key groups** (1,465 exact pairs, 1,429 listings in groups) — meets the brief 500–1,000 range as *provisional* (unreviewed exact-key) products. **Signed confirmed products: 440 groups in final strict intake** (1,240 rows: 1,033 positive pairs in 440 groups + 207 negatives; full-sign intake of all 1,295 reviewed run11 pairs + Maryam gold + v1 negatives, minus 94 intra-group DIFFERENT_VARIANT pairs dropped as contradictory and ~60 gate-incoherent groups excluded iteratively) → strict `scripts/train.py` status `evaluated` at `data/processed/training_run11_fullsign_v82/` (Logistic selected; LR/HistGB test F1 1.000 still construction artifact via `reference_equal`, TF-IDF test F1 0.936). Earlier conservative high-confidence-only intake (319 groups, `training_run11_gold_v13/`) superseded by this full-sign run at Mohammed Bouloud instruction with assistant semantic review disclosed in-row. Jumia excluded from provisional groups by preparation source_type rule.
- **Historical note:** the run11 numbers in this bullet (and the run11-based sections below) are explicitly historical (12 December intake/snapshot) and must not be read as the current run13/run14 state summarised in the matrix above.

### Data checks

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
.venv/bin/python scripts/collect_daily.py --dry-run --config config/sources.toml
.venv/bin/python scripts/build_snapshot.py --check
```

The snapshot command validates the existing database without modifying it. Without `--check`, it can initialize an **empty schema only**, not build a dataset from raw evidence. An empty schema passing validation is not a completed data deliverable.

Refresh already-known product URLs with `.venv/bin/python scripts/collect_daily.py --refresh-known`. This mode does not discover new products. It backs up SQLite under ignored `data/raw/collection_backups/`, observes the configured permission gates and a ceiling of 20 requests/minute per host, and commits each observation immediately. Completed `primary_offer_v1` checks are skipped on repeat runs that UTC day; failed checks can be retried. Only unambiguous primary JSON-LD offers are accepted; related products and struck list prices cannot become the current price. Missing stock stays unknown, and comparator aggregates never establish retailer availability. Failed fetches/parses are recorded as `collection_failed`, not zero prices. Raw responses and URL/timestamp/hash metadata are retained locally. Exit code 2 means at least one enabled source failed or was partial, or no source was enabled. `--dry-run` takes precedence and performs no refresh.

After validation, export the database tables with `.venv/bin/python scripts/export_snapshot.py`. All eight CSVs are read from one SQLite snapshot; integer MAD cents stay integers and nulls stay empty. The database is not modified. Exports include failed checks and raw listing scope; they are not a cleaned, fully matched training dataset and do not establish publication rights.

`labels.build_daily_minimum` uses each selected listing's latest UTC-day observation; missing, unknown, or failed checks invalidate that day's market minimum. `labels.build_price_labels` uses `(t, t+15 days]`: an observed qualifying drop proves a positive even with other gaps; a negative needs all 15 valid future minima. Daily rows are available only after the UTC day closes. Listing sets and matches must be fixed before building labels; helpers do not establish matching or source approval.

`price_features.build_price_features` uses only closed daily rows through baseline date. Prior-seven-day counts use `[t-7 days, t)`; the seven-day comparator is the latest valid price at or before `t-7 days`, without filling gaps. Current-day price changes reset days-since-change to zero. Missing baseline prices remain unknown. See `data/processed/field_dictionary.csv` for field lineage. Synthetic test fixtures are not collected retailer history.


### Listing scope and human matching review

```bash
.venv/bin/python scripts/prepare_review.py
.venv/bin/python -m unittest tests.test_preparation -v
```

The preparation command reads one SQLite snapshot and writes local, unpublished review files under `data/processed/matching_review/`. It never changes the database, canonical assignments or price labels, and makes no network requests. Use `--db`, `--output-dir` and `--top-k` to select a snapshot, a new review directory and the number of neighbours per other retailer (default 5). Existing annotations, including columns from an older schema, prevent overwriting the queue. `--scope-decisions` defaults to `data/processed/matching_review/scope_decisions.csv` when present. This exclusion ledger preserves the original title/URL, retained response hash, observation timestamp, reviewer and reason; changed identities or evidence hashes abort the export. The four initial unresolved records were excluded after inspecting retained evidence: standalone freezer, category page, surveillance camera and standalone microwave. These are assistant evidence reviews, not human approvals.

- `scoped_listings.csv` retains every input listing and its raw attributes, URLs and timestamps. `scope_status` is `in_scope`, `excluded` or `review`; `scope_reason` records the rule. Accessories, bundles, non-new conditions, recognised non-target categories and non-retailer comparator aggregates are excluded from the proposed retailer matching pool, not deleted from evidence. Unknown/ambiguous categories need review. The target categories are refrigerators, washing machines, dishwashers, cookers and ovens; no broader category is silently substituted to inflate coverage.
- `normalized_brand` uses a conservative appliance-brand dictionary, falling back to a recognisable title brand when a category was incorrectly stored as the brand. Unresolved or conflicting brands cannot generate candidates. `prepared_reference` is a normalized `raw_model`, or a single model-like title token; `reference_source` distinguishes `raw_model` from `title_inferred`. Title inference is not verified SKU/MPN provenance. `prepared_capacity` is a positive numeric value with `capacity_unit` (`kg`, `l`, or dishwasher `places`); ambiguous capacities stay empty. `finish_tokens` contains possible finish signals, not verified variant attributes. `review_flags` records metadata issues. Broad price guardrails (100–100,000 MAD) flag review only; they do not remove cheap/premium offers or decide identity.
- `review_candidates.csv` contains unique cross-retailer pairs blocked by resolved brand and category, ranked using character TF-IDF cosine plus explicit reference/variant review signals. Exact-reference pairs come first, followed by high/mid-similarity candidates and then weaker candidates; scores descend within each review bucket. Same-retailer pairs and comparator aggregates are excluded. Exact-reference pairs are retained even outside top-k. All row-side titles, URLs, reference provenance and latest price/availability are supplied for inspection. A latest failed check does not fall back to an older successful price. `tfidf_cosine` is a similarity score, not a calibrated probability. Review buckets and their thresholds remain uncalibrated prioritisation heuristics.
- Final annotation columns are deliberately empty: `label` (`positive`, `negative`, `uncertain`), `variant_mismatch` (`true`, `false`, or blank when unknown), `canonical_group_id`, `reviewer`, and `review_notes`. Positive means the same exact product/variant, not merely similar names. Assign a shared stable group only after evidence review; a negative pair involves two products, so one pair-level group ID alone cannot prevent product leakage. Maintain final listing-to-family membership separately before assigning folds. Unknown capacity/color/edition/bundle relationships stay unknown. An exact model code does not override contradictory specifications. Keep annotations and IDs out of training features.
- `summary.json` records scope/review counts, limitations, rule version and a deterministic fingerprint of the input rows. Scope inclusion and exact-reference equality do not establish human validation or increase the canonical-product count. Top-k and strict blocking may miss true matches. No folds are assigned until reviewed canonical/product-family groups exist; downstream preprocessing must be fit inside training folds, not reused from this exploratory review ranking.

`assistant_review_proposals.csv` is a separate, provisional pass over the original 274 candidates, linked to retained primary-product JSON-LD, timestamps and raw SHA-256 hashes in `pair_evidence.json`. It proposes 20 positives, 195 negatives and 59 uncertain pairs; these are **metadata-rule suggestions, not independent human gold labels**. Every row requires independent confirmation. Proposed positive group IDs have a `proposal_` prefix and must not be used to construct evaluation folds. Similarity scores are not inputs to these decision rules. In particular, conflicting 66 L/71 L claims for Bosch HBF512BS1T and a Samsung DW60M5070F/DW60M5070FS prefix discrepancy remain uncertain. No canonical assignment or price label is created by these files.

### Retailer discovery and isolated collection

```bash
.venv/bin/python scripts/discover_leads.py
.venv/bin/python scripts/collect_seed_urls.py --seeds data/processed/discovery/retailer_leads.csv data/processed/discovery/retailer_page_seeds.csv --output-db data/processed/catalog_expanded.sqlite
.venv/bin/python scripts/prepare_review.py --db data/processed/catalog_expanded.sqlite --output-dir data/processed/matching_review_expanded
```

Discovery reads retained evidence offline: comparator model hints and merchant links are research leads, never retailer observations. Opaque outbound redirects are not resolved by guessing destinations. The seed collector independently enforces configured retailer access, retention, HTTPS/host and rate gates; collection stops for a host on HTTP 403/429. It reads the source SQLite snapshot read-only and refuses to overwrite any existing output database. Each newly accepted in-scope retailer product needs an unambiguous primary MAD offer; explicit tax-exclusive prices are excluded pending comparable TTC semantics. Failed/ambiguous/non-target fetches remain in append-only raw evidence and the collection report, not invented product offers. The source catalog and existing review/annotation files remain unchanged. New collection is current evidence only, not a substitute for 15-day existing history.

Only query-free canonical retailer URLs may be fetched by the seed collector. Cart/action query links are rejected before any request, independently of discovery; query-bearing variant pages also remain unsupported rather than silently losing their variant identity.

`data/processed/history_audit.json` records the inspected observation dates, raw/metadata hashes, available backup/git evidence and public research leads. The initial snapshot spans December 1–4, 2026. Legacy parsing contradictions and unresolved HT/TTC treatment prevent interpreting parser corrections as real price falls. Public archive/comparator leads and date ranges are not usable outcome coverage.

### Staged expansion and CSV outputs

The December 4 query-free seed run retained 262 new target-category retailer listings in `data/processed/catalog_expanded.sqlite`, leaving the original catalog unchanged. The staged database contains 622 raw listings and 1,433 observation records; preparation retains 428 proposed in-scope retailer listings. These are not validated distinct matched products. The run also recorded 293 scope exclusions and 102 failed or rejected seeds; exit code 2 exposes partial failure. ElectroKoban tax-exclusive offers were not imported as comparable TTC prices.

The eight staged table CSVs are in `data/processed/expanded_catalog/`. The expanded scoped listings and 1,409 unlabelled candidate pairs are in `data/processed/matching_review_expanded/`; human labels and evaluation groups remain blank. Prior provisional metadata-rule proposals stay separate in `data/processed/matching_review/`. No new canonical assignments or historical outcomes were created; existing legacy prices and canonical assignments still require independent review.

Reproduce the exports without modifying the original catalog:

```bash
.venv/bin/python scripts/export_snapshot.py --db data/processed/catalog_expanded.sqlite --output-dir data/processed/expanded_catalog
.venv/bin/python scripts/prepare_review.py --db data/processed/catalog_expanded.sqlite --output-dir data/processed/matching_review_expanded
```

Collection outcomes: `data/processed/discovery/collection_report.json`. Verification counts, original database hash, CSV equality and retained response-body hashes: `data/processed/discovery/expansion_validation.json`. Neither an available current price nor a comparator aggregate supplies a dated 15-day outcome.

### Bounded top-up and exact-key review aids

The earlier isolated top-up stage is `data/processed/catalog_topup.sqlite`: 793 raw listings, 1,604 observations and 599 proposed in-scope retailer listings after a further 171 accepted listings. Raw table CSVs are under `data/processed/topup_catalog/`. Its derived `primary_offer_listings.csv` retains 586 primary-parser-accepted listings; 476 have explicit availability and a positive price. `discovery_round2/primary_offer_quality.csv` separately quarantines 12 explicit HT legacy offers and one ambiguous primary offer, without deleting source records. Parser acceptance is not independent identity, tax or match validation; missing stock is not confirmed availability.

The earlier unlabelled queue is `data/processed/matching_review_topup/`. Its matching audit under `data/processed/exact_key_audit_topup/` contains 89 provisional exact-key groups and 127 cross-retailer pairs, retaining full reference suffixes, observed variant conflicts and unknown attributes. These historical artifacts are preserved. The active frozen overlap queue and priced-first review are documented below; neither queue constitutes completed human review or gold labels.

```bash
.venv/bin/python scripts/audit_matching.py --db data/processed/catalog_topup.sqlite --scoped-listings data/processed/matching_review_topup/scoped_listings.csv --review-candidates data/processed/matching_review_topup/review_candidates.csv --count-only
.venv/bin/python -m unittest tests.test_audit_matching -v
```

For new audit files, replace `--count-only` with `--output-dir <new-directory> --seed 20261204 --sample-size 100`; the exporter refuses existing directories. Optional `--confirmed-annotations` counts only explicitly declared independent-human, coherent, disjoint, multi-retailer confirmations after contradiction checks; reviewer declarations cannot authenticate a person. Without this input, the confirmed count is zero, regardless of legacy assignments or exact-key counts. Input hashes, SQL and CLI provenance are in the audit summary.

`data/processed/exact_key_evidence_review/` now contains a separate assistant evidence review: the fixed 100-pair sample proposes 19 variant mismatches and leaves 81 uncertain; the full 127-pair census proposes 24 variant mismatches and leaves 103 uncertain. No positive or ordinary-negative proposal is established. All 89 group proposals remain unresolved (21 conflict groups, 68 insufficient-evidence groups). Full-reference claims, primary specification excerpts and 360 distinct retained-file hashes support the review. `human_review.csv` prepopulates all 127 pair identities/evidence links and sample membership, but every independent annotation field remains blank. These are **assistant proposals, not human gold**, measured precision/recall or canonical assignments; confirmed-product count stays zero.

`data/processed/discovery_round2/` records the bounded collection, primary-offer quality ledger and final validation. The initial `archive_probe.json` remains preserved. The expanded-scope final probe is `data/processed/archive_probe_final.json`: 30 requests in 270.001 seconds, one index-catalog success, 27 timeouts and two HTTP 503 responses. All six enabled retailer domains were queried; no capture query returned records or a successful empty result. Coverage remains unknown, not proven absent; no snapshots or outcomes were imported and no further probing is planned. The 500–1,000 validated multi-retailer-product target remains unmet: 500 such products require at least 1,000 distinct retailer listings, before validation.

### Overlap-prioritized expansion (data only)

`scripts/harvest_catalog_urls.py` discovers query-free catalogue URLs for the existing six retailers and four categories, ranks full-reference/brand overlap candidates, and does not import prices. `scripts/collect_seed_urls.py` collects selected seeds into a separate copy, `data/processed/catalog_overlap.sqlite`; the earlier databases and derived review files remain the baseline, not overwrite targets. The completed pass and its per-URL outcomes are recorded in `data/processed/catalog_overlap_run/collection_report.json`; a partial run exits with code 2 rather than claiming complete success.

The strict export is `data/processed/overlap_catalog/`: `primary_offer_listings.csv` contains evidence-gated accepted listings, while `priced_primary_offer_listings.csv` is its positive-price subset. Neither acceptance nor a positive price establishes availability; usable offers additionally require explicit `available` status. `primary_offer_quality.csv` retains quarantine reasons and `scoped_listings.csv`/`review_candidates.csv` are the inputs to `data/processed/exact_key_audit_overlap/`. Raw SQLite tables are exported separately under `overlap_catalog/raw_tables/`. Counts, comparable cohorts and preservation checks belong in `catalog_overlap_run/`, not inferred from raw listing totals. Exact-key groups and assistant-generated review queues remain provisional, not independently confirmed products or human labels.

The discovery run's retained provenance records incomplete endpoint coverage, four unadvertised sitemap probes and 62 SWITCH Electro endpoint requests that preceded robots enforcement and were retrospectively disallowed. No prioritized product seed was disallowed by the saved robots rules. The current harvester enforces robots rules and removes the guessed probes; these fixes do not erase or recharacterize the earlier request ledger. See `data/processed/catalog_harvest/summary.json` and `endpoints.csv`. Explicit tax-exclusive ElectroKoban offers remain excluded; no tax-inclusive prices are invented.

Primary-offer, raw-table and exact-key export commands (choose new output directories), using the repository root and Python 3.12:

```bash
.venv/bin/python scripts/export_primary_offers.py --db data/processed/catalog_overlap.sqlite --output-dir data/processed/overlap_catalog_next
.venv/bin/python scripts/export_snapshot.py --db data/processed/catalog_overlap.sqlite --output-dir data/processed/overlap_catalog_next/raw_tables
.venv/bin/python scripts/audit_matching.py --db data/processed/catalog_overlap.sqlite --scoped-listings data/processed/overlap_catalog_next/scoped_listings.csv --review-candidates data/processed/overlap_catalog_next/review_candidates.csv --output-dir data/processed/exact_key_audit_overlap_next --seed 20261204 --sample-size 100
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 .venv/bin/python -m unittest tests.test_harvest_catalog_urls tests.test_primary_offers tests.test_audit_matching -v
```
### Annotation-first freeze (December 4, 2026)

Collection and archive probing are stopped for this handoff; 1,200 priced listings is no longer an active objective. `data/processed/annotation_handoff_20261204/snapshot_manifest.json` records a tamper-evident hash freeze of the existing databases, catalogue/audit exports and discovery-governance evidence. It does not make the filesystem immutable. The frozen overlap cohort has 1,657 accepted listings, 1,076 positive-priced listings and 1,064 available positive-priced offers. Its 345 all-listing groups, 211 priced groups and 209 available-priced groups remain provisional, not 500–1,000 independently confirmed products. Known 15-day outcomes remain zero.

The active priced-first review is `data/processed/exact_key_audit_overlap/priced_evidence_review/`: `human_review.csv` carries 337 cross-retailer pairs spanning the 211 priced groups, source titles/URLs, variant signals and separate assistant proposals. Independent annotation fields are deliberately blank. `group_proposals.csv` and retained evidence locators support review; unknown specifications are not equality, and contradictory retailer claims are not automatically gold negatives. The intersected audit sample is not a fresh random sample of the priced cohort. See `data/processed/annotation_handoff_20261204/README.md` for the exact confirmation schema and governance limitations.

To reproduce evidence proposals in a **new** directory without fetching any pages:

```bash
.venv/bin/python scripts/review_exact_sample.py --db data/processed/catalog_overlap.sqlite --scoped-listings data/processed/overlap_catalog/scoped_listings.csv --primary-listings data/processed/overlap_catalog/primary_offer_listings.csv --audit-dir data/processed/exact_key_audit_overlap --priced-only --output-dir data/processed/exact_key_audit_overlap/priced_evidence_review_next
```


### Resumed history acquisition (December 7, 2026)

The user resumed **data-only** work after the deadline extension to December 18. Keep three routes separate: retained ChofPrix chart research, existing dataset/provider export requests, and prospective refreshes of a bounded known-listing cohort. Preserve the December 4 annotation freeze and earlier databases; none of these routes assigns human matching labels. The mandatory target remains at least 10% within 15 days over the fixed eligible retailer set. Seven- and three-day horizons are separate, explicitly labelled fallback experiments requiring instructor agreement, not replacements for that target.

The bounded ChofPrix sample is retained under ignored `data/raw/chofprix/2026-12-07/history_sample/`: six explicit appliance pages, four category hints and a URL/time/status/SHA256 manifest. Its 38 chart entries are provider-reported dated prices, not confirmed historical retailer offers. Prior user-reported provider permission is not independently reviewed authorization; publication remains unconfirmed. No `/go/` redirects or merchant pages were followed from these charts. Historical stock, timezone and merchant offer URLs are missing; present-day aggregate stock cannot fill historical stock. The sample is purposive, not representative of the full catalogue or Maryam's future confirmed products.

Audit retained evidence offline, from the repository root, into a **new** directory:

```bash
.venv/bin/python scripts/audit_chofprix_history.py --manifest data/raw/chofprix/2026-12-07/history_sample/manifest.json --output-dir data/processed/chofprix_history_20261207
.venv/bin/python -m unittest tests.test_chofprix_history -v
```

The audit verifies raw hashes and writes `history_points.csv`, `merchant_date_coverage.csv` and `summary.json`. Rejected chart entries stay visible. Merchant date runs use distinct provider-local dates, never UTC assumptions, duplicate points, interpolation or dates borrowed from another merchant. Date-complete merchant windows are only coverage diagnostics, not eligible fixed-market labels. Supported labels stay zero while historical stock, identity, timezone, fixed-market coverage and reuse gates are unresolved. Provider research belongs under `data/processed/history_provider_research_20261207/`; the isolated bounded refresh belongs under `data/processed/history_refresh_20261207/`. Neither research nor a prepared email means a provider export was obtained or a message sent. No model, UI or deployment work is part of this acquisition pass.

The first resumed refresh selected 50 provisional overlap listings across five retailers and issued 41 requests: 39 primary parses (35 available, four unavailable), two failed checks and nine selected listings skipped. SWITCH Electro returned HTTP 429 on its first request; its host was stopped without retry. Electro Bousfiha had one connection failure. The new snapshot is `history_refresh_20261207/catalog_overlap_refresh.sqlite`; the frozen `catalog_overlap.sqlite` SHA256 was unchanged. This is one bounded observation pass, not continuous daily coverage, a complete-catalogue refresh or validated tax comparability. No scheduler was installed and no labels were generated.

`collect_daily.py --refresh-known` now accepts `--listing-selection <CSV>` (`listing_id`, `retailer_id`), requiring `--max-requests-per-source <positive-int>`. Selections are capped at 10 listings per retailer and 60 total; unknown listings, disabled sources, action/query URLs and off-host redirects are rejected. The request ceiling includes redirects; HTTP 403/429 stops the host. `--source-report-dir <new-directory>` writes per-source attempted/parsed/failed/skipped/request counts. Keep using the isolated refresh snapshot for a deliberately scheduled next observation; choose dated report paths, respect protection responses rather than immediately retrying, and never overwrite the frozen baseline or infer prices for skipped days. The focused collector check is `.venv/bin/python -m unittest tests.test_refresh -v`.

Public export research did not acquire a usable historical dataset. The HybridEcom analytics README claims May–June coverage, but its committed notebook category table lists computing/phone categories rather than explicit major appliances. `history_provider_research_20261207/dataset_scope_followup.json` records the category-scope problem and maintainer route; confirm a separate appliance subset before pursuing a full export. `findings.json` contains a French request prepared but **not sent**, with sample/schema, stock/timezone, 16 consecutive dates and distinct local-retention/publication permissions requested.

### Matching evaluation and local application

`appliance_compare/matching_evaluation.py` implements character TF-IDF cosine with training-only threshold selection, Logistic Regression and HistGradientBoostingClassifier. It joins shared normalized identities/model families, exact-title duplicates and positive endpoints before partitioning, includes unlabelled bridging listings, excludes cross-partition pairs, and blocks unknown/conflicting identities. Both classes must exist in every grouped CV and held-out partition. TF-IDF, imputation, scaling and thresholds are fit only on training data. `scripts/evaluate_matching.py` accepts only declaration-checked independent-human confirmations; declarations are not authentication. The real `data/processed/matching_evaluation/report.json` is blocked with zero human-gold positives/negatives and null metrics. Synthetic fitting tests are not deliverable scores; no model artifact is saved.

The price task remains **binary: at least 10% reduction within `(t, t+15 days]`**, using the frozen eligible retailer set and target definition, not price regression or a short-window proxy. Planned comparisons are DummyClassifier (prior), Logistic Regression and HistGradientBoostingClassifier, only if sufficient real outcomes and both classes exist. Features use information available at `t`; validation uses chronological boundaries purged of overlapping 15-day label windows and product-family separation for the stated generalization experiment. Report classification discrimination, recall/precision and probability calibration where estimable; missing outcomes remain unknown. Neither nominal accuracy nor fabricated metrics can unblock an unevaluable task. At the December 11 freeze, report exact eligible product and baseline-window counts even if below 100.

Run the local app from the repository root:

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8511 --server.headless true --browser.gatherUsageStats false
```

SoumIQ (`app.py`, `app.css`) opens on **Accueil**. Search by title, brand or full model reference, or browse a category. **Catalogue** shows available listings with prices, prioritizing results with multiple prices. Try `SMS46NI20V`: compatible same-reference listings can appear together, and similar offers marked **Offre similaire** never count toward a lowest price or price gap. Those require compatible reviewer-declared offers at two or more available retailers. **Voir les offres** opens the retailer comparison without a shortlist. Search filters apply to the displayed prices until you choose **Voir aussi les offres hors filtres**. Unavailable offers and conflicting variants have separate disclosures. Recent items last only for the session.

**Historique des prix** shows observed prices on each product page. **Voir la carte des magasins** carries the reference and visible retailers’ online observations to mapped locations. Filter by city or retailer, use **Me localiser** or enter a position manually. **Retour aux offres** restores the listing; **Tous les magasins** removes the product context. Published locations and approximate address geocodes are labeled separately.

The local Streamlit entry point defaults to the hash-matched run14 export; the shared resolver falls back to run13 when called without the entry-point override. `scripts/package_app.py` defaults to run14. The rule-validated 535-group product CSV is separate from both catalog snapshots. The 18 December verified export contains 2,305 accepted listings, 1,489 usable offers and 190 accepted observations dated 18 December (163 usable), including 14 usable Jumia marketplace offers. Missing evidence remains quarantined; no older-price fallback. Coverage counts distinct selected listings successfully parsed today, including same-day skips. Jumia is collected via its identified-bot landing pages and product sitemaps at 12 requests/minute. Marketplace offers are now scope-eligible as storefront offers, separately from confirmed canonical matches. Electroplanet and Marjane remain blocked by Cloudflare HTTP 403 (no public product API; no bypass attempted). Electroclub and SWITCH Electro are paused after HTTP 429; Digitronics remains paused after HTTP 403. Their panels are explicitly deferred, not successful. Scheduled workflows export while captures still exist and commit DB/export together. Raw artifacts are retained only in private repositories.

On **Accueil**, choose **Tout le catalogue** to clear filters, or select a category with priced offers. Cards lead with brand, appliance type and known capacity; the full model reference remains visible underneath. Similar offers sit in a separate muted section with a compact **Offre similaire** label and never set the headline price. Observation dates and their age remain under **Détails de l’offre**, not beside every price. Prices older than seven days are visually secondary, not removed from the dataset. This is a presentation warning, not a validated freshness policy or proof of current stock. Missing comparison specifications read **Non renseigné**. Product cards and product pages show the source page’s Open Graph or Product JSON-LD photo when retained markup supplies one; otherwise the category illustration remains visible. The references are extracted without downloading images or contacting sources: `.venv/bin/python scripts/extract_product_images.py --raw-root <capture-root>` writes `product_images.csv` beside the selected catalog export. Image presence does not prove exact variant appearance or publication rights. The appliance drawings in `appliance_compare/storefront.py` illustrate categories, not the finish or appearance of a particular model. Budget shortcuts follow the discovery cards.

Try `machine à laver 9kg moins de 4000 dh` or `تلاجة سامسونج`. Remove individual filters or reset the search. **Comparer les modèles** adds a listing to **Comparateur**; **Favori** saves it under **Favoris**. Filters, sort, page and shortlist IDs are encoded in the URL so shared links restore the same view; favorites therefore survive reloads and bookmarks without an account. The Catalogue offers a **Prix par unité** sort when capacity is available, with prices only shown for litres or kilograms. In **Prévisions**, use Explorer to share a case or play five rounds; a collapsible threshold control shows the holdout base rate, precision and recall at the selected alert cutoff. The verdict is hidden until the final reveal.


Keep the evidence populations separate:

- The app reads the paired verified run14 export by default; run13 remains an explicit baseline opt-in. With `APPLIANCE_CONFIRMED_ANNOTATIONS` unset, no reviewer groups are active. Annotation opt-in requires declarations validated against the selected snapshot; older counts cannot be transferred to run14. Assisted negatives are not independent human gold.
- The report retains dated run11/run14 studies: 440 signed groups, then 442 declared groups. The curated 535-product rule-validation CSV and summary are versioned result artifacts, separate from the public catalog snapshot. The local app and deployment package use the rule-based matcher report/model. The public deployment still requires a final reload check before claiming that this package is live. The scheduled workflow specifies 808 listings (311 primary, 227 dedicated discovery, 270 Digitronics deferred after HTTP 403), despite the historical `refresh_panel_300.csv` name. A schedule does not prove successful daily coverage; dedicated coverage now counts only panel listing IDs.
- **Magasins** sorts by optional straight-line distance. Pins come from `load_verified_stores`, hash-pinned showroom captures, and `data/processed/store_coordinates_resolved.json`. Official rows must match a candidate’s retailer, city and source URL; when the retained raw page is present its hash must also match, while a clean deployment can use the frozen processed record with its source URL, digest and check date. Address geocodes are shown only for official retailer/manufacturer candidates and remain approximate; directory-unverified geocodes are excluded. Resolve retention and publication permissions before provisioning evidence; never publish raw captures by default.
- Before submission, check the public URL and map without a logged-in session, reconcile the PDF and talk with the selected snapshots, verify the structured data and deliverables on GitHub, and have the team lead submit the repository link through Teams per the brief and `instructions.md`.

Frontend corrections (16 December): submitting a replacement search replaces its inferred facets while retaining explicitly selected filters; the input keeps the original search text. Product query parameters follow native Back/Forward. Pagination moves scroll and keyboard focus to the new result heading. A small same-origin Streamlit component sets the document language to French (Arabic suggestion labels carry Arabic metadata) and handles pagination focus; verify this bridge on the public host as well as locally. Demo captions distinguish the 14 intermediate steps from the final 15-day reveal and update after revealing the outcome.

The homepage is a search-first price index: a plain title, search field, freshness line, three current offers, and a static list of retailer-claimed struck-price discounts. Those discounts are commercial claims, not observed historical decreases. Category tiles use up to four source product photos with the original illustration as fallback, catalogue results show a small price-distribution histogram, product cards carry observation-age dots, and the comparateur draws relative bars for price, capacity and unit price when those values are comparable. Product history charts mark the observed minimum and maximum range; the replay panel draws holdout precision and recall across thresholds.
The homepage includes a pause-on-hover ticker: it uses the strongest eligible two-observation drops when current catalog listings support them, otherwise the top current retailer-claimed struck-price discounts. Those discounts are commercial claims, not observed historical decreases. The animation is disabled for reduced-motion users. Category tiles use up to four source product photos with the original illustration as fallback, catalogue results show a small price-distribution histogram, product cards carry observation-age dots, and the comparateur draws relative bars for price, capacity and unit price when those values are comparable. Product history charts mark the observed minimum and maximum range; the replay panel draws holdout precision and recall across thresholds.
The homepage includes a pause-on-hover ticker: it uses the strongest eligible two-observation drops when current catalog listings support them, otherwise the top current retailer-claimed struck-price discounts. Those discounts are commercial claims, not observed historical decreases. The animation is disabled for reduced-motion users.
The storefront includes Accueil, Catalogue, Comparateur, Prévisions, Magasins and URL-restorable Favoris. Comparateur ranks up to three selected listings using transparent rules, not a trained quality model. It requires two available priced offers of the same category, preserves ties and only ranks capacity, unit cost or energy classes when comparable. Custom mode selects the lowest observed price within the budget and minimum capacity. Online observations do not establish in-store stock or price.

Prévisions is a retrospective demonstration. Home price drops compare the last two available daily observations of a listing, not promotional reference prices. Developer diagnostics and methodology require `APPLIANCE_RESEARCH_UI=1`.

To generate another evaluation report, select a **new** directory; existing outputs are never overwritten:

```bash
.venv/bin/python scripts/evaluate_matching.py --db data/processed/catalog_overlap.sqlite --scoped-listings data/processed/overlap_catalog/scoped_listings.csv --review-candidates data/processed/overlap_catalog/review_candidates.csv --output-dir data/processed/matching_evaluation_overlap_next
```

Supply `--confirmed-annotations` only with genuinely independent reviewed CSV labels using the required schema recorded in the report. Before the December 11 freeze, the outstanding gates are independent product/pair confirmation, adequate positive/negative family-disjoint evaluation coverage, existing dated 15-day history, publication permission and actual deployment. Implemented code and a working local preview do not satisfy those data/evaluation/deployment gates.

Diagnostic d’alignement des révisions (lecture seule, **ni or ni activation**) : ce contrôle recharge le catalogue run13 avec `load_catalog(root, annotations=None)`, puis réévalue `paires_confirmees.csv` et `data/processed/matching_review_needed_20261211/confirmed_annotations_merged.csv` avec les mêmes contrôles que la page méthodologie (`confirmed_counts` + diagnostic par groupe). Il consigne les comptes, les causes de rejet, les groupes actifs/multi-utilisables, la provenance déclarée des réviseurs et les signaux de qualité du catalogue, avec `annotations_enabled` et `15_day_labels_supported` explicitement à `false` ; aucun fichier d’annotations, snapshot SQLite ni preuve brute n’est modifié et aucun label n’est promu. Les noms de réviseurs déclarés dans un CSV n’authentifient pas une personne. Sans `--output-dir`, le JSON va sur stdout et rien n’est écrit (aucune écriture par défaut dans `data/processed/`) ; avec `--output-dir`, choisissez un **nouveau** répertoire, jamais réutilisé :

```bash
.venv/bin/python scripts/audit_review_alignment.py --output-dir <nouveau-répertoire>
```


## Documents de référence

- [Sujet officiel du capstone](Capstone%20Project%20Data-Science%20GIS-v2026.pdf) : consignes générales et sujet n° 5.
- [Consignes et dates](instructions.md).
- [Guide du dépôt pour les assistants de développement](AGENTS.md).
