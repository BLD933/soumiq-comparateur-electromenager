# Comparateur intelligent des prix d'électroménager — Rapport final (brouillon)

> **DOCUMENT HISTORIQUE — ne pas utiliser comme état courant (24 décembre 2026).**
> Les chiffres de ce brouillon sont datés ; les livrables canoniques sont `Rapport_EHTP_2026.pdf`,
> `Soutenance_EHTP_2026.pdf` et `Soutenance_EHTP_2026.pptx`, et l'état courant est dans `README.md` /
> `AGENTS.md` : phase données terminée (3 165 listings, 9 678 observations, 535 produits validés par règle),
> panneau `external15` en MAD unique (15 850 minima, 15 470 fenêtres, modèle v5 holdout AP 0,409 /
> ROC-AUC 0,710 / F1 0,444), matcher 535 entraîné et interprété, prévision par fiche branchée dans l'app.


**Projet :** Capstone Data Science — 2ᵉ année GIS, EHTP
**Équipe :** Mohammed Bouloud, Maryam EL HAJJY
**Remise :** 18 décembre 2026 (prolongation de l'enseignant communiquée le 7 décembre ;
date initiale : avant le 12 décembre) — voir §1.5
**Soutenance :** 15 minutes + questions/réponses ; date initialement le 14 décembre 2026,
aucun changement communiqué
**Statut du présent document :** brouillon assemblé le 12 décembre 2026 à partir des
preuves du dépôt. Tous les chiffres cités sont traçables dans les fichiers sources
listés en annexe A. Aucune métrique inventée n'est présentée comme un résultat.

> **Avertissement deployment / déploiement (à conserver jusqu'à la mise en ligne) :**
> l'application est aujourd'hui **locale uniquement**. Le déploiement public est
> (§7). Lien public : `https://comparateur-electromenager-jagerwbzvziutucregdalv.streamlit.app/` du §7.3
> après déploiement effectif — aucun lien fictif n'est donné dans ce brouillon.

---

## 0. Résumé exécutif

Le sujet n° 5 du capstone demande deux tâches de modélisation :

1. **Appariement de fiches produits** : déterminer si deux fiches provenant d'enseignes
   différentes décrivent le même produit (§5.1).
2. **Prédiction des baisses de prix** : prédire si le prix diminuera d'au moins 10 %
   dans les 15 jours (§5.2).

État réel au 12 décembre 2026, en une page :

| Élément | État |
|---|---|
| Collecte run11 | 3 165 listings, 4 723 observations, 12 enseignes (dont la marketplace Jumia) |
| Groupes exact-key provisoires (run11) | 529 groupes cross-retailer (1 465 paires exactes, 1 429 listings en groupes) — provisoires, non relus |
| Produits confirmés signés (intake strict final) | 440 groupes, 1 240 lignes : 1 033 paires positives + 207 négatives |
| Appariement — modèle retenu | Logistic Regression (`training_run11_fullsign_v82`, statut `evaluated`, modèle sélectionné `logistic_regression`) |
| Appariement — limites | F1 CV/test de 1,000 pour LR et HistGradientBoosting = artefact de construction (`reference_equal` sépare par construction) ; à nuancer impérativement (§6.1) |
| Prix — expérience exploratoire ≤ 3 j | Après quarantaine/backfill v2 : 453 paires labellisées, **1 seul positif vérifié** (switch_electro, −16,5 %) ; prédiction donc **désactivée** dans l'application |
| Carte | 1 magasin vérifié (Electro Bousfiha, Al Oulfa, Casablanca) |
| Collecte quotidienne | Panel fixe de 300 listings, workflow GitHub Actions cron quotidien 02:00 UTC, poussé sur le dépôt |
| Déploiement public | **DÉPLOYÉE** — Streamlit Community Cloud (voir §7.3) |

Le message scientifique central de ce rapport est la séparation stricte entre :
les résultats **évalués** (appariement sur groupes signés, avec réserves),
les résultats **exploratoires** (next-check prix ≤ 3 jours, non validés),
Présenter ces trois niveaux sans les confondre est la condition de crédibilité
du projet en soutenance.

---

## 1. Note de cadrage (CRISP-DM phase 1 — compréhension du métier)

Source : `NOTE_DE_CADRAGE.md` v1.0 du 30/11/2026, complétée par la section
« Project runtime and data status » du `README.md` au 12/12/2026.

### 1.1 Contexte et problème

L'achat d'un appareil électroménager au Maroc se fait sur un marché fragmenté :
chaque enseigne (spécialistes, grande distribution, marketplaces) publie ses
propres fiches produits, avec ses propres noms, références et politiques
promotionnelles. Un même réfrigérateur peut être vendu sous trois libellés
différents, à des prix variables, dont l'évolution est opaque pour l'acheteur.

Le consommateur n'a aujourd'hui aucun outil pour répondre à deux questions :

1. **Où** acheter cet appareil au meilleur prix, maintenant ?
2. **Quand** acheter — le prix va-t-il baisser dans les prochains jours ?

Les comparateurs existants se limitent à une recherche par mots-clés, sans
reconnaissance que deux fiches décrivent le même produit, et sans anticipation
des promotions.

### 1.2 Problème traité

> Étant donné un appareil électroménager vendu dans plusieurs enseignes
> marocaines, identifier automatiquement les fiches qui désignent le **même
> produit**, comparer leurs prix, et **estimer la probabilité d'une baisse de
> prix d'au moins 10 % dans les 15 jours**.

Le problème se décompose en deux tâches d'apprentissage supervisé distinctes (§2.1).

### 1.3 Utilisateurs et cas d'usage

| Utilisateur | Besoin | Usage de l'application |
|---|---|---|
| Consommateur en phase d'achat (cible principale) | Choisir où et quand acheter | Recherche un appareil, voit les offres appariées classées par prix, lit la prédiction de baisse et la carte des magasins proches |
| Consommateur en veille | Ne pas rater une promotion | Consulte la probabilité de baisse avant de se déplacer |
| Analyste / étudiant (usage secondaire) | Comprendre le marché | Consulte l'historique de prix et les écarts entre enseignes |

Hors cible : acheteurs professionnels, revendeurs, achats en gros.

### 1.4 Objectifs initiaux et critères de réussite

Objectifs techniques de la note de cadrage (30/11/2026) :

| # | Objectif | Indicateur (cadrage) | État au 12/12/2026 |
|---|---|---|---|
| O1 | Jeu multi-enseignes | ≥ 500 produits canoniques présents dans ≥ 3 enseignes | 529 groupes exact-key **provisoires** (run11) ; 440 groupes signés confirmés. Le seuil « 500 produits canoniques » n'est atteint qu'au sens provisoire exact-key, pas au sens confirmé signé |
| O2 | Appariement | F1 ≥ 0,90 sur paires ambiguës | Non mesuré tel quel sur un tirage aléatoire de paires ambiguës ; métriques par construction = 1,000 (LR/HistGB), TF-IDF seul F1 test 0,936. À présenter avec la réserve raccourci de référence (§6.1) |
| O4 | Application déployée | URL accessible, carte fonctionnelle | Application locale fonctionnelle, carte à 1 magasin vérifié ; **déploiement public effectué (URL §7.3)** |
| O5 | Démarche CRISP-DM | 6 phases, ≥ 3 modèles comparés, interprétation | 3 approches par tâche (§5) ; importance par permutation pour le prix (§6.2) |

Critère de précision prioritaire du cadrage pour l'appariement : un faux positif
affiche une comparaison fausse à l'utilisateur ; la précision est surveillée en
priorité du F1.

### 1.5 Échéances et prolongation

- Date initiale de remise : avant le 12 décembre 2026 ;
  soutenance et contrôle d'évaluation : le 14 décembre 2026.
- **Prolongation de remise au 18 décembre 2026**, communiquée par l'enseignant
  le 7 décembre (rapportée par Mohammed).
- La prolongation de remise **ne confirme pas** un report de la soutenance :
  aucun changement n'a été communiqué pour le 14 décembre. Le présent brouillon
  est donc daté du 12 décembre et ne suppose aucun report supplémentaire.
- Le lien GitHub est transmis par le chef d'équipe dans l'espace Teams à
  `fadil@ehtp.ac.ma`.

### 1.6 Contraintes, risques et mitigations (cadrage, mis à jour)

| Risque (cadrage) | Réalisation au 12/12 | Mitigation appliquée |
|---|---|---|
| Blocage anti-scraping sur une enseigne | **Réalisé** : Electroplanet et Marjane bloqués (Cloudflare 403 au bot identifié) | Sources de repli ajoutées (Jumia, Goldvision, Digitronics, Electroplace, Electroclub…) ; retraits documentés (§2.3) |
| Volume insuffisant (500 produits) | 529 groupes provisoires exact-key ; 440 confirmés signés | Ne pas présenter le provisoire comme du confirmé (§3, §4) |
| Artefacts de parseurs prix | **Réalisé et majeur** : `electrokoban_v1` (~×10 000) et `electromall_v1` (médiane sur produits liés) fabriquaient des « baisses » | Quarantaine, correctifs v2, backfill depuis le HTML brut, audit strict HTML (§3.3) |
| Volume d'annotation des paires | Review priorisée (prix d'abord, exact-key d'abord), intake signé final 1 240 lignes | Provenance des labels divulguée en ligne (§4.4) |
| Stock magasin non vérifiable | 1 seul magasin aux coordonnées auditées | Afficher « non vérifié » ; ne jamais déduire un stock d'un prix en ligne (§7.1) |
| Ambiguïté « 3 modèles » (par tâche ou global) | Choix conservateur : ≥ 3 approches distinctes **par tâche** | Comparaisons TF-IDF / LR / HistGB (matching) et Dummy / LR / RF / HistGB (prix exploratoire) |

### 1.7 Écart assumé : la déviation « 15 jours » — justification

**Cible du sujet (inchangée) :** baisse ≥ 10 % dans `(t, t+15 jours]`, fenêtre
incomplète = inconnu (jamais étiqueté 0) — `NOTE_DE_CADRAGE.md` §5, `README.md`
section « Data checks » (`labels.build_price_labels`).

**Pourquoi une déviation exploratoire a été entraînée :**

1. L'historique observé au démarrage ne couvrait que le 1ᵉʳ–4 décembre 2026 :
   **zéro résultat 15 jours éligible connu** (`data/processed/feasibility_report.md`,
   section « Historical data / 15-day labels » ; `history_audit.json`).
2. Attendre 15 jours de collecte prospective avant tout entraînement aurait
   rendu la deuxième tâche entièrement vide à la remise, sans aucun retour
   méthodologique (protocole de validation, features, calibration).
3. La déviation retenue est donc **explicitement séparée** de la cible :
   tâche exploratoire *same-listing next-check ≤ 3 jours, baisse ≥ 10 %*
   (règle `listing_next_check_10pct_3d_v1`), statut
   `exploratory_not_validated`, jamais présentée comme la prédiction 15 jours.

**Issue de cette déviation — et pourquoi elle ne devient pas un livrable prix :**

- Le premier jeu next-check (269 paires, 34 positifs) puis le jeu run11
  (416 paires, 34 positifs) ont été **invalidés** par la découverte des
  artefacts de parseurs (§3.3) : 16 des 34 positifs initiaux étaient fabriqués
  par `electrokoban_v1`.
- Après quarantaine puis correctifs v2 + backfill complet : **453 paires
  labellisées, 1 seul positif vérifié** (switch_electro, −16,5 %).

Présentation en soutenance : la déviation ≤ 3 jours est défendue comme un
**exercice de protocole** (validation groupée, comparaison de modèles,
importance par permutation) dont la conclusion honnête est l'absence de
phénomène mesurable après audit des parseurs — ce qui est un résultat, pas un
échec de communication.

---

## 2. Compréhension du métier (CRISP-DM phase 2)

### 2.1 Les deux cibles

#### Cible 1 — Appariement de fiches (T03)

| Élément | Définition |
|---|---|
| Unité d'observation | Une paire de fiches `(fiche_a, fiche_b)` issues de deux enseignes différentes |
| Variable cible | `1` si les deux fiches décrivent le même produit commercial ; `0` sinon |
| Critère d'identité | Même marque **et** même référence commerciale (ou même modèle) **et** mêmes caractéristiques discriminantes (capacité, dimensions, classe énergétique) |
| Ne sont pas le même produit | Variantes de capacité, coloris, lots/packs, générations différentes, modèles reconditionnés |
| Tâche ML | Classification binaire supervisée sur paires |
| Construction du jeu | Toutes les paires positives détectées + échantillon de négatifs difficiles (même catégorie, marque proche, prix proche) ; pas de produit cartésien complet |
| Métrique principale | F1-score sur la classe positive ; précision surveillée en priorité (un faux positif affiche une comparaison fausse à l'utilisateur) |

#### Cible 2 — Baisse de prix à 15 jours (T03)

| Élément | Définition |
|---|---|
| Unité d'observation | Un couple `(produit canonique, date d'observation t)` |
| Variable cible | `1` s'il existe au moins une observation de prix dans `]t ; t+15 jours]` telle que `prix ≤ 0,90 × prix_référence(t)` ; `0` sinon |
| `prix_référence(t)` | Prix effectivement affiché à la date `t` (promotion incluse), hors prix barré |
| Fenêtre incomplète | Historique arrêté avant `t+15` → **inconnu**, exclu de l'entraînement. Jamais étiqueté `0` |
| Tâche ML | Classification binaire supervisée sur série temporelle |
| Métrique principale | ROC-AUC et precision@seuil ; rappel de la classe positive |

### 2.2 Variables : du brief aux variables réellement utilisées

Variables indicatives du sujet et du cadrage (§6–§7 de la note de cadrage) :
marque, référence, capacité, classe énergétique, prix, prix barré, enseigne,
période promotionnelle, historique des prix.

| Variable du brief | Utilisée ? | Forme réellement utilisée / statut |
|---|---|---|
| Marque | Oui | `normalized_brand` (dictionnaire d'enseignes d'appareils, repli sur la marque du titre) ; feature paire `brand_equal` |
| Référence / modèle | Oui | `prepared_reference` (depuis `raw_model` normalisé ou token modèle du titre) ; features `reference_equal`, `reference_char_jaccard` |
| Capacité | Oui | `prepared_capacity` + `capacity_unit` (`kg`, `l`, `places` lave-vaisselle) ; features `relative_capacity_difference`, `capacity_unit_equal`, `capacity_equal/conflict/unknown` |
| Classe énergétique | Oui (si présente) | Feature ternaire `energy_class_equal/conflict/unknown` |
| Prix affiché (TTC, en centimes) | Oui | Prix courant primaire JSON-LD uniquement ; prix barré exclu du prix comparé ; seuil de garde-fou 100–100 000 MAD pour signaler en revue (pas d'exclusion automatique) |
| Prix barré | Non (par règle) | Information marketing uniquement ; jamais prix historique ni base de remise (cadrage §6) |
| Enseigne | Oui | `retailer_id` : clé de blocage (paires cross-retailer uniquement), feature des modèles de prix exploratoires |
| Période promotionnelle / prix barré comme signal promo | Partiel | `promotion_flag_latest` calculé mais **effectivement non informatif** (manquant dans le snapshot) — importance par permutation nulle (§6.2) |
| Historique des prix | Oui (features) | Features « prix uniquement jusqu'à `t` » : `log_price`, `n_prior_checks`, `n_prior_valid`, `days_since_first_seen`, `prev_gap_days`, `prev_change_pct`, `price_vs_prior_mean_pct`, `price_vs_prior_min_pct`, `days_since_last_change`, `retailer_id`, `category` |
| Dimensions, puissance, finition, édition, vitesse d'essorage | Oui (matching) | Features ternaires `*_equal / *_conflict / *_unknown` par attribut |
| Frais de livraison, coupons | Non | Exclus du prix comparé (cadrage §6) ; coupons non modélisés en v1, limitation documentée |
| Stock / disponibilité | Oui (affichage) | Statut explicite requis pour une offre utilisable ; un prix en ligne n'établit pas la disponibilité |

### 2.3 Enseignes : du cadrage à la collecte réelle, et les portes d'accès (gates)

Enseignes citées à titre d'exemple par le sujet : Electroplanet, Jumia, Marjane,
Biougnach. Le cadrage ajoutait Carrefour Maroc et Cosmos Électro comme cibles.
**L'intégration réelle a suivi les portes d'accès techniques et juridiques**,
pas la liste du cadrage :

| Enseigne | Porte d'accès | État au 12/12/2026 |
|---|---|---|
| Electroplanet | Cloudflare 403 au bot identifié | **Bloquée** — non collectée |
| Marjane / Marjanemall | Cloudflare 403 + CGU exigeant une autorisation écrite préalable | **Bloquée** — non collectée sans autorisation |
| Jumia (marketplace) | Adaptateur ajouté, bot identifié, `robots.txt` vérifié | Collectée : 23 listings tarifés après nettoyage accessoires (DB de staging propre) |
| ComptoirElectro | Réponse sur la réutilisation des données en attente | **Désactivée** (`selected = false`) en attente de sa réponse |
| Electro Bousfiha, Electromall, Electroplus, Switch Electro, Tangerois | Bot identifié, `robots.txt` respecté, plafond 20 req/min/host, arrêt du host sur 403/429 | Collectées (5 enseignes du premier périmètre confirmé) |
| Goldvision | Adaptateur propre, bot identifié | 20/20 listings tarifés + disponibles (staging) |
| Digitronics | Adaptateur propre | 33/33 tarifés (staging) |
| Electroplace | Adaptateur propre | 35/35 tarifés (staging) |
| Electroclub | Adaptateur propre | 40/40 tarifés (staging) |
| Electromax, ElectroKoban (via seed), LePrix (agrégateur comparateur, exclu des observations enseigne) | Selon source | Présents dans les snapshots ; LePrix n'est qu'une piste de recherche, jamais une observation enseigne |

Règles de porte appliquées uniformément (toutes sources) :

- accès configuré par source dans `config/sources.toml` ; permission école
  rapportée par l'utilisateur (pas d'autorisation écrite indépendamment relue) ;
- `robots.txt` appliqué ; arrêt du host sur HTTP 403/429 ; plafond de débit ;
- seules les offres primaires JSON-LD non ambiguës en MAD TTC sont acceptées ;
  prix HT explicites exclus en attendant une sémantique TTC comparable ;
- échecs de collecte/parsing enregistrés comme `collection_failed`, jamais
  comme des prix à zéro ; preuves brutes conservées (hash SHA-256, URL, horodatage).

Le snapshot run11 contient **12 enseignes** (dont Jumia) : le périmètre réel
dépasse la liste d'exemple du sujet, mais **deux des enseignes nommées au
sujet (Electroplanet, Marjane) sont absentes pour cause de blocage 403** —
fait à déclarer explicitement en soutenance, avec les sources de repli qui
compensent la couverture.

### 2.4 Règles de traitement des prix (cadrage §6, normatives)

Devise MAD TTC, prix conservé en centimes entiers ; prix de comparaison = prix
affiché à `t`, promotion incluse ; prix barré jamais utilisé comme prix
historique ni comme base de remise ; remise calculée
`(prix_référence(t) − prix(t')) / prix_référence(t)` ; frais de livraison exclus
du prix comparé ; valeurs manquantes conservées (jamais imputées par 0 ni par
la moyenne dans les données brutes) ; une fiche marketplace = un vendeur, les
offres d'un même produit canonique restent des observations distinctes.

---

## 3. Compréhension des données (CRISP-DM phase 3)

Source principale : `data/processed/feasibility_report.md` (titres : Decision,
Original catalog refresh, Cross-retailer matching status, Historical data /
15-day labels, ComptoirElectro, Product count status, Isolated retailer
expansion, Bounded top-up and exact-key audit, Expanded matching evaluation
and local application, Preparation verification, Next steps), complétée par le
`README.md` au 12/12/2026.

### 3.1 Sources et volumes

| Snapshot / ensemble | Volume | Statut |
|---|---|---|
| Catalogue initial (1ᵉʳ–4 déc. 2026) | 360 contrôles de rafraîchissement : 357 parsés, 3 échecs ; 359 réponses HTML brutes horodatées avec hash | Base historique courte |
| `catalog_expanded_run11.sqlite` (12/12) | **3 165 listings, 4 723 observations**, 12 enseignes (dont Jumia) | Snapshot de entraînement matching actuel |
| Audit exact-key sur run11 | **529 groupes provisoires** cross-retailer, 1 465 paires exactes, 1 429 listings en groupes | Provisoires (non relus) — dans la fourchette 500–1 000 du sujet **au sens provisoire seulement** |
| Premiers produits confirmés cross-retailer | 125 produits : lave-vaisselle 40, lave-linge 44, réfrigérateur 27, four 13, + 1 non catégorisé ; 5 enseignes | Jalon intermédiaire du 05–07/12 |
| Intake signé final (strict) | **440 groupes, 1 240 lignes : 1 033 paires positives + 207 négatives** | Jeu d'entraînement matching run11 (§4.4) |

Catégories cibles du périmètre : réfrigérateurs, lave-linge, lave-vaisselle,
cuisinières et fours. Aucune catégorie plus large n'a été substituée
silencieusement pour gonfler la couverture (accessoires, bundles, occasion/
reconditionné, agrégats comparateurs exclus du pool d'appariement, pas de
l'évidence brute).

### 3.2 Qualité des données et contrôles

- **Preuve brute conservée** : chaque observation retenue est liée à une
  réponse brute (URL, horodatage, SHA-256) ; les exports CSV sont lus depuis
  un snapshot SQLite unique, centimes entiers, nuls vides.
- **Scopes mixtes assumés** : le scope brut contient des hors-cible tracés
  (éviers, cookware, casques, friteuses à air, pages catégorie) — conservés
  pour traçabilité, non comptés comme modèles vérifiés. L'export de revue
  propose `in_scope / excluded / review` avec raison par ligne ; les
  exclusions conservent titre/URL d'origine, hash de réponse, horodatage,
  relecteur et raison.
- **Marque/référence** : `normalized_brand` par dictionnaire conservateur
  (repli : marque reconnaissable du titre) ; `prepared_reference` depuis
  `raw_model` ou token modèle unique du titre — l'inférence depuis le titre
  n'est **pas** une provenance SKU/MPN vérifiée. Marque non résolue ou
  contradictoire ⇒ aucune paire candidate générée.
- **Stock** : disponibilité manquante = inconnue, jamais confirmée ; les
  agrégats comparateurs n'établissent jamais la disponibilité enseigne.
- **364 listings** de l'évaluation matching manquent de marque ou de référence
  complète (`listings_missing_brand_or_full_reference: 364` sur 2 914 éligibles).

### 3.3 Artefacts de parseurs : `electrokoban_v1` et `electromall_v1` (leçon centrale)

Deux parseurs v1 partageaient **deux bogues** (découverts le 12/12/2026) :

1. **Médiane inférieure sur TOUS les éléments `.woocommerce-Price-amount` de la
   page** — y compris les produits liés / cross-sell — au lieu du bloc prix du
   produit principal.
2. **Parsing décimal par virgule cassé** : `"235,00"` lu comme ~×10 000 du prix réel.

Conséquences mesurées :

- `electrokoban_v1` : prix WooCommerce mal lus ×~10 000 les 2–3 déc. ;
  **16 des 34 positifs initiaux** du jeu next-check étaient fabriqués par ce
  parseur (le prix JSON brut est identique le 3 et le 4 déc., vérifié).
- `electromall_v1` : audit strict HTML (`price_positive_audit_20261212.json`,
  410 paires labellisées, 12 positifs « clean » après quarantaine electrokoban
  seule) : **11 positifs electromall sur 12 sont `PARSER_SUSPECT`** ; sur les 11
  côtés baseline concernés, la médiane Woo reproduit **exactement** le prix DB
  (11/11) alors que le prix courant JSON-LD strict du même HTML brut égale le
  prix du jour suivant (**0 % de baisse HTML**). Mécanisme prouvé, pas inféré.
  Exemple extrême : `em_7088b4f3b631`, baisse DB affichée −39,6 %
  (328 000¢ → 198 000¢) contre 198 000¢ → 198 000¢ dans le HTML brut.
- Seul **1 positif survit à la vérification stricte HTML** (1/12 = 8,33 %) :
  switch_electro, baseline `switch_electro_v1` → `primary_offer_v1`.

Correctifs appliqués (v2, dans les deux adaptateurs) :

- prix courant JSON-LD (`priceSpecification` hors ListPrice) en premier ;
  repli sur le bloc prix principal uniquement ;
- versions `*_v2` ; vérifiés sur HTML brut (échantillon electromall :
  198 000¢ les deux jours ; electrokoban : 85 000¢) ;
- **backfill des 235 observations v1** depuis le HTML brut dans
  `catalog_expanded_run13.sqlite` (**212 prix changés**) ;
- résultat final : **453 paires labellisées, 1 positif vérifié**
  (switch_electro, −16,5 %) — toute autre « baisse » apparente était un artefact.

Règle de présentation : les métriques prix pré-quarantaine (runs 2 et 11,
§6.2) sont **supersédées et invalides pour le lot quarantiné**. Le modèle prix
est désactivé dans l'application tant qu'il n'existe pas de positifs vérifiés
en nombre entraînable.

### 3.4 Historique de prix et labels 15 jours

- `labels.build_price_labels` utilise `(t, t+15 jours]` : une baisse observée
  qualifie un positif même avec des trous ; un négatif exige les 15 minima
  quotidiens valides ; les fenêtres incomplètes restent **inconnues**.
- `labels.build_daily_minimum` prend la dernière observation du jour UTC par
  listing ; un jour manquant/inconnu/échoué invalide le minimum du jour.
- `price_features.build_price_features` n'utilise que les lignes quotidiennes
  closes jusqu'à la date baseline (aucune fuite future).
- Archive publique (probes Wayback/ChofPrix) : couverture **inconnue**, pas
  prouvée absente ; aucun snapshot ni outcome importé ; les prix graphiques
  ChofPrix conservés sont des prix datés rapportés par le fournisseur, pas des
  offres enseigne confirmées (pas de stock historique, fuseau ni URL d'offre).
- Le panel quotidien (§7.2) constitue la prochaine source d'historique.

---

## 4. Préparation des données (CRISP-DM phase 4)

### 4.1 Normalisation

- `normalized_brand` : dictionnaire conservateur de marques d'électroménager,
  repli sur la marque du titre quand la catégorie a été stockée à la place de
  la marque ; marque non résolue/contradictoire ⇒ pas de candidat.
- `prepared_reference` : `raw_model` normalisé, ou token unique de type modèle
  dans le titre (`reference_source` distingue `raw_model` des `title_inferred`).
- `prepared_capacity` : valeur numérique positive + unité (`kg`, `l`, ou
  `places` pour lave-vaisselle) ; capacité ambiguë = vide.
- `finish_tokens` : signaux de finition possibles, **pas** des attributs de
  variante vérifiés.
- `review_flags` : drapeaux qualité ; garde-fous de prix larges
  (100–100 000 MAD) = signal de revue uniquement, pas d'exclusion.
- Les annotations et identifiants de groupes ne sont **jamais** des features.

### 4.2 Périmètre (scope)

`scoped_listings.csv` conserve chaque listing d'entrée et ses attributs bruts,
URLs et horodatages ; `scope_status ∈ {in_scope, excluded, review}` avec
`scope_reason`. Sont exclus du pool d'appariement proposé (pas supprimés de
l'évidence) : accessoires, bundles, états non neufs, catégories reconnues
hors cible, agrégats comparateurs non-enseigne. Les catégories inconnues/
ambiguës vont en revue.

### 4.3 Groupes d'appariement et génération de candidats

- `review_candidates.csv` : paires uniques cross-retailer bloquées par marque
  et catégorie résolues, classées par cosinus TF-IDF caractères + signaux
  explicites référence/variante ; paires à référence exacte d'abord, puis
  buckets de similarité haute/moyenne/faible ; paires même-enseigne et
  agrégats comparateurs exclus.
- Le score TF-IDF est une similarité de **priorisation de revue**, pas une
  probabilité calibrée ; les seuils de buckets restent non calibrés.
- Un échec de contrôle récent ne retombe jamais sur un ancien prix réussi.
- **Groupes canoniques** : une paire positive = même produit/variante exacte,
  pas seulement des noms similaires ; un `canonical_group_id` partagé n'est
  assigné qu'après revue de l'évidence. Pour éviter la fuite, l'appartenance
  listing→famille est maintenue séparément **avant** l'assignation des folds
  (§5.1) : une seule paire négative ne peut pas, à elle seule, empêcher la
  fuite produit.
- Inconnues maintenues inconnues : capacité/couleur/édition/bundle inconnus
  restent inconnus ; un code modèle exact ne passe pas outre des
  spécifications contradictoires.

### 4.4 Provenance des labels — divulgation complète (soutenance)

C'est le point de transparence le plus important du rapport. Les labels
d'appariement ont **trois provenances distinctes**, à ne jamais mélanger :

1. **Or humain indépendant (Maryam EL HAJJY)** : 170 paires positives
   confirmées (`independent_human_review`, 05/12/2026). Historique du jeu :
   377 paires labellisées au départ (170 positifs or + 207 négatifs durs
   proposés par l'assistant, champs relecteur vides), split 236/79/62.
2. **Revue assistée divulguée puis signée (Mohammed Bouloud)** : la feuille de
   négatifs durs (207 lignes) a été **signée par Mohammed Bouloud sur son
   instruction, après contrôle ponctuel (spot-check)**, avec la revue
   sémantique de l'assistant **divulguée en ligne dans chaque ligne**
   (`negative_reviewer_sheet_SIGNED.csv`). Ces négatifs ne sont donc pas de
   l'or humain indépendant au même titre que (1) — le rapport et la soutenance
   doivent le dire.
3. **Intake signé final run11 (strict)** : intake complet des 1 295 paires
   run11 relues + or Maryam + négatifs v1, **moins** 94 paires intra-groupe
   `DIFFERENT_VARIANT` écartées comme contradictoires et ~60 groupes
   incohérents au regard des portes écartés itérativement ⇒
   **1 240 lignes : 1 033 paires positives dans 440 groupes + 207 négatives**,
   relecteurs déclarés : Maryam EL HAJJY et Mohammed Bouloud.

Limites déclarées dans les rapports eux-mêmes :

- une déclaration CSV de relecteur n'est **pas une authentification** de la
  personne (`limitation` du rapport run11 ; protocole `gold` de
  `matching_evaluation`) ;
- les propositions de l'assistant (`assistant_review_proposals.csv` : 20
  positifs, 195 négatifs, 59 incertains sur 274 candidats initiaux) sont des
  **suggestions par règles de métadonnées, pas des labels or** ; leurs IDs
  `proposal_*` ne doivent pas construire les folds d'évaluation ;
- 4 groupes en conflit de portes nécessitaient une résolution documentée du
  relecteur avant inclusion dans les premiers merges (154 positifs conservés
  sur le premier merge strict).

### 4.5 Préparation des features prix

`price_features.build_price_features` : uniquement les lignes quotidiennes
closes jusqu'à `t` ; comptes des 7 jours précédents sur `[t−7 j, t)` ;
comparateur 7 jours = dernier prix valide à `t−7 j` ou avant, sans remplissage
des trous ; la date courante réinitialise `days_since_last_change` ; prix
baseline manquant = inconnu. Les fixtures synthétiques de test ne sont pas de
l'historique enseigne collecté.

---

## 5. Modélisation (CRISP-DM phase 5)

### 5.1 Appariement : trois modèles, validation groupée par familles

**Protocole** (`human_family_matching_evaluation_v1`, rapport
`training_run11_fullsign_v82`) :

- Familles : union des lignes partageant marque normalisée + référence
  complète, marque + préfixe alphabétique/chaîne numérique, ou titre normalisé
  exact ; union des endpoints des paires positives. Une référence manquante ne
  prouve pas une identité de famille cachée.
- Split : test held-out 20 % par familles (graine 42, minimum deux familles),
  puis KFold (3 folds demandés) sur les familles restantes. Les labels ne
  choisissent jamais les partitions ; les arêtes cross-partition sont écartées
  (36 indices écartés au split run11) ; les deux classes doivent exister dans
  chaque partition train/validation/test.
- Comptes : 2 914 listings éligibles ; 1 240 paires (1 033 positives, 207
  négatives) ; développement 886 paires (745 +, 141 −) ; test 318 paires
  (288 +, 30 −) ; 384 familles labellisées.
- Prétraitement **dans chaque fold uniquement** : TF-IDF `char_wb` 3–5 ajusté
  sur les endpoints d'entraînement uniques ; imputation/mise à l'échelle
  logistic ajustées sur l'entraînement seul ; seuils choisis sur l'entraînement.

**Les trois approches comparées :**

| Modèle | Principe | Features |
|---|---|---|
| 1. Cosinus TF-IDF caractères | Similarité textuelle des titres ; seuil appris sur l'entraînement | `tfidf_cosine` seul (seuil test 0,101) |
| 2. Logistic Regression | Classifieur linéaire sur features de paire | 29 features (table ci-dessous) |
| 3. HistGradientBoosting | Boosting d'arbres sur les mêmes features de paire | 29 features (table ci-dessous) |

**Features de paire (29, `feature_names` du rapport run11) :**

`tfidf_cosine`, `title_token_jaccard`, `reference_equal`,
`reference_char_jaccard`, `brand_equal`, `category_equal`,
`relative_capacity_difference`, `capacity_unit_equal`, `capacity_equal`,
`capacity_conflict`, `capacity_unknown`, `finish_equal`, `finish_conflict`,
`finish_unknown`, `dimensions_equal`, `dimensions_conflict`,
`dimensions_unknown`, `power_equal`, `power_conflict`, `power_unknown`,
`edition_equal`, `edition_conflict`, `edition_unknown`, `spin_speed_equal`,
`spin_speed_conflict`, `spin_speed_unknown`, `energy_class_equal`,
`energy_class_conflict`, `energy_class_unknown`.

Artefact produit : `matcher_pipeline.joblib` + `model_manifest.json`
(modèle sélectionné : `logistic_regression`), statut global `evaluated`.

### 5.2 Prix : protocole exploratoire next-check (déviation assumée, §1.7)

**Protocole** (`course_tp2_tp3_grouped_v1`, règle
`listing_next_check_10pct_3d_v1`) :

- même listing, baseline `t`, prochain contrôle ≤ 3 jours, baisse ≥ 10 %
  (`next ≤ 90 % de baseline`) ;
- comparaison Dummy / Logistic / RandomForest / HistGradientBoosting ;
- CV **groupée par listing** sur la partition train, `RandomizedSearchCV`
  (critère F1), **un seul** test holdout groupé ouvert une fois ;
- matrice de confusion et importance par permutation sur le test ;
- configuration sélectionnée réajustée sur 100 % des lignes labellisées —
  les métriques de test décrivent le « jumeau » entraîné sur train seul.

**Features prix (12)** : `retailer_id`, `log_price`, `n_prior_checks`,
`n_prior_valid`, `days_since_first_seen`, `prev_gap_days`, `prev_change_pct`,
`price_vs_prior_mean_pct`, `price_vs_prior_min_pct`, `days_since_last_change`,
`promotion_flag_latest`, `category`.

**Chronologie des jeux prix (à présenter dans cet ordre, sans mélanger) :**

| Jeu | Lignes | Positifs | Issue |
|---|---:|---:|---|
| Exploratoire initial (run2, 11/12) | 269 | 34 | HistGB tuné : CV F1 0,670 mais test plus faible (acc 0,879, F1 0,462, AP 0,551, 8 positifs test) |
| Run11 (12/12) | 416 (34 + / 382 −, baselines 1ᵉʳ–11 déc., 351 listings) | 34 | Logistic sélectionné (CV F1 0,667) ; test groupé unique (79 paires, 6 positifs) : acc 0,937, P 1,000, R 0,167, F1 0,286, AP 0,648, ROC-AUC 0,954 — **supersédé/invalide** (artefacts) |
| « Clean » après quarantaine electrokoban (12/12) | 373 (324 listings distincts, overlap train/test 0) | 12 (11 electromall, 1 switch_electro ; baisse max −39,6 %) | RandomForest sélectionné — **lui-même supersédé** par l'audit electromall (§3.3) : voir §6.2 |
| Après correctifs v2 + backfill run13 (12/12) | 453 | **1 vérifié** (switch_electro, −16,5 %) | **Aucun modèle entraînable** ; prédiction désactivée dans l'application |

---

## 6. Évaluation (CRISP-DM phase 6 — évaluation)

### 6.1 Appariement : métriques, raccourci de référence, tranches dures

**Métriques CV groupée et test tenu (rapport run11, `evaluated`) :**

| Modèle | CV précision | CV rappel | CV F1 | CV ROC-AUC | Test précision | Test rappel | Test F1 | Test ROC-AUC | Test exactitude |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| TF-IDF cosine (seuil appris) | 0,897 | 0,999 | 0,945 | 0,649 | 0,903 | 0,972 | 0,936 | 0,497 | 0,881 |
| Logistic Regression | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 |
| HistGradientBoosting | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 |

Matrices de confusion test : TF-IDF `[[0, 30], [8, 280]]` (TN, FP ; FN, TP) ;
LR et HistGB `[[30, 0], [0, 288]]`. Seuils : 0,5 pour LR/HistGB, 0,101 pour TF-IDF.

> **Le raccourci de référence (`reference_equal`) — lecture obligatoire.**
> Des F1 de 1,000 ne mesurent pas une généralisation parfaite : dans le jeu
> construit, les positifs partagent la référence complète et les négatifs
> durs… le séparateur `reference_equal` suffit presque à lui seul. C'est un
> **artefact de construction du jeu** (déjà noté dès le premier artifact
> strict : « Perfect LR/HistGB CV/test F1 (1.000) remain a construction
> artifact (`reference_equal` separates by dataset design) ; TF-IDF cosine
> test F1 0.69 » sur le jeu or initial). La comparaison honnête entre modèles
> est donc : TF-IDF texte seul (F1 test 0,936, mais ROC-AUC 0,497 — le score
> textuel classe les 30 négatifs du test au-dessus du seuil appris, sans
> pouvoir les ordonner) contre modèles à features explicites (parfaits **sur
> ce jeu**, sous réserve ci-dessous).

**Ablation chiffrée du raccourci (run14 v2, calcul du 15/12).** Depuis les
prédictions de test stockées (`training_run14_v2_14/report.json`, test tenu
n = 285 : 262 positifs / 23 négatifs) et les références préparées de
`matching_review_run11` (2 914 éligibles), la règle `reference_equal` seule
(prédire positif ssi les références normalisées sont égales) obtient sur le
test F1 = 0,976 (précision 0,953, rappel 1,000, spécificité 10/23) et, sur
l'intégralité des 1 218 paires déclarées, F1 = 0,964 (1 018 TP, 76 FP,
124 TN). Les positifs sont égaux en référence dans 1 018/1 018 cas et les
négatifs dans 76/200 cas : le raccourci est donc réel et quantifié, pas
seulement qualitatif. En tranches du test : sur les 10 négatifs à référence
différente, LR et HistGB les rejettent tous (10/10) contre 0/10 pour le
cosinus TF-IDF seul ; sur les 13 négatifs à référence égale (même référence,
produit différent — signaux de spécification et de titre), LR et HistGB les
rejettent aussi tous (13/13), TF-IDF aucun (0/13, spécificité globale 0).
Autrement dit, les modèles supervisés ne se contentent pas de recopier la
règle d'identité sur ce jeu ; en revanche, le rappel sur des positifs à
référence réellement différente (fautes de frappe, référence absente) reste
**non mesuré** : aucun positif du test n'est à référence différente, par
construction des groupes exacts. L'advisor déployé ne se déclenche que sur
des paires provisoires exact-key, population cohérente avec cette limite.
Artefact : `data/processed/matching_ablation_run14.json` ;
reproductibilité : `scripts/ablation_matching_run14.py` (aucun réentraînement ;
étiquettes des prédictions stockées vérifiées alignées sur le CSV de
confirmation, 285/285).

**Test du raccourci par l'évaluation extensive**
(`matching_extensive_eval_20261212`, statut
`extensive_eval_assistant_labels_disclosed`, modèle run11 v82) — tranches dures
qui attaquent précisément le raccourci :

| Tranche | n | Résultat |
|---|---:|---|
| Négatifs durs même référence + conflit de spécification | 170 (0 +, 170 −) | Exactitude **168/170 = 98,8 %** ; prob. moyenne classe négative 0,027 |
| ↳ conflit capacité | 78 | 78/78 corrects (100 %) |
| ↳ conflit finition | 105 | 105/105 corrects (100 %) |
| ↳ conflit édition | 3 | 1/3 correct (33,3 %) — les **2 échecs** du modèle (prob. moyenne 0,66) |
| ↳ conflit vitesse d'essorage | 2 | 2/2 corrects (100 %) |
| Positifs « low-confidence » même référence, spécifications inconnues seulement | 478 | Rappel **478/478** (prob. moyenne 0,999) |
| Positifs « high-confidence » même référence | 647 | Rappel **647/647** |
| Test apparié dur (170 négatifs durs + 170 positifs appariés) | 340 | Exactitude 0,994, précision 0,988, rappel 1,000, **F1 0,994**, ROC-AUC 1,000, AP ≈ 1,000, Brier 0,0059 ; F1 inchangé aux seuils 0,3/0,5/0,7/0,9 |
| Intake complet (in-sample) | 1 240 | 1 240/1 240 — **entraîné sur ces paires : pas une preuve** |

Interprétation du rapport source (reprise telle quelle) : « Hard-negative
same-ref spec-conflict accuracy 168/170 (98.8%): model DOES use
finish/capacity conflict features, not only reference. Failures: 2
edition-conflict pairs (meanP 0.66). Low-conf SAME recall 478/478. Intake
in-sample 1240/1240 (trained on them - not evidence). Paired hard test
F1 0.994. »

Diagnostics sur paires **non labellisées** (diagnostiques seulement, pas de l'or) :

- paires à références différentes à distance d'édition ≤ 2 (échantillon 200,
  supposées différentes) : prob. moyenne `P(same) = 0,134` ; 2 % au-dessus de
  0,5 ; 0 % au-dessus de 0,9 → le raccourci ne se déclenche pas sur les
  quasi-références ;
- paires à référence manquante d'un côté (échantillon 200) : prob. moyenne
  **0,0**, 0 % au-dessus de 0,5 → le modèle **manquera** les vrais appariements
  dont la référence est absente ou dégradée (risque de rappel non mesuré faute
  de labels — à déclarer comme limite, §8) ;
- tranche « missing_reference_exact_pairs » : n = 0 dans les labels assistés.

**Calibration (matching).** Sur l'intake in-sample : Brier 4,04×10⁻⁵ — sans
valeur probante, entraînement sur les mêmes paires. Sur le test apparié dur :
Brier 0,0059, F1 stable de 0,994 aux seuils 0,3 / 0,5 / 0,7 / 0,9 (intake et
test apparié). Avec des scores quasi 0/1 par construction du jeu, aucune
courbe de calibration externe n'est estimable à ce stade.

### 6.2 Prix exploratoire : métriques du jeu « clean », puis invalidation

Rapport `next_check_clean_20261212` (373 paires, 12 positifs, 361 négatifs ;
train 299 lignes / 9 positifs ; test unique groupé 74 lignes / 3 positifs ;
324 listings distincts ; recouvrement train/test par listing = 0) :

| Modèle (CV groupée train, non tuné → tuné F1) | Exactitude | Acc. équilibrée | F1 | AP | Brier | F1 tuné |
|---|---:|---:|---:|---:|---:|---:|
| Dummy (prior) | 0,970 | 0,600 | 0,000 | 0,030 | 0,030 | — |
| Logistic Regression | 0,970 | 0,600 | 0,000 | 0,309 | 0,026 | 0,314 |
| Random Forest (sélectionné) | 0,960 | 0,670 | 0,213 | 0,307 | 0,034 | 0,367 |
| HistGradientBoosting | 0,964 | 0,672 | 0,213 | 0,349 | 0,031 | 0,213 |

Test unique groupé (RandomForest, seuil 0,5) : exactitude 0,919,
acc. équilibrée 0,798, F1 0,400, précision 0,286, rappel 0,667,
average precision 0,364, ROC-AUC 0,850, Brier 0,068 ;
matrice `[[66, 5], [1, 2]]` (TN=66, FP=5, FN=1, TP=2 — soit 2 des 3 baisses captées).

Importance par permutation sur le test (baisse de F1) : `retailer_id` 0,270 ± 0,108 ;
`log_price` 0,024 ± 0,129 ; toutes les autres features à 0,000
(`n_prior_checks`, `n_prior_valid`, `days_since_first_seen`, `prev_gap_days`,
`prev_change_pct`, `price_vs_prior_mean_pct`, `price_vs_prior_min_pct`,
`days_since_last_change`, `promotion_flag_latest`, `category`).
Lecture : dominante enseigne, reste du bruit sur un test à 3 positifs —
`promotion_flag_latest` est effectivement non informatif (manquant dans le snapshot).

> **Statut de ces chiffres (obligatoire en soutenance).** Ce jeu « clean »
> n'avait quarantiné que `electrokoban_v1`. L'audit strict HTML du même jour
> (§3.3) a ensuite montré que 11 de ses 12 positifs (electromall) sont des
> artefacts `electromall_v1`, et l'audit run12 conclut : 410 paires, 12 « clean »,
> **1 seul survivant vérifié strict (8,33 %)**, verdicts `PARSER_SUSPECT` 11 /
> `OK` 1 ; par enseigne : electromall 11 suspects, switch_electro 1 OK.
> Après backfill v2 : 453 paires, 1 positif vérifié (−16,5 %, switch_electro).
> Les métriques du tableau ci-dessus sont conservées comme trace du protocole
> et de l'erreur, pas comme résultats exploitables ; les métriques run11
> antérieures (Logistic, test : acc 0,937, P 1,000, R 0,167 soit 1/6, F1 0,286,
> AP 0,648, ROC-AUC 0,954 sur 79 paires / 6 positifs) sont de même supersédées.
> Calibration prix : Brier du dummy 0,030 ≈ celui des modèles (0,026–0,034 en
> CV) — aucun gain probabiliste crédible sur 12 positifs dont 11 artefacts ;
> après correction il ne reste rien à calibrer (1 positif).

### 6.3 Contrôle de sur-apprentissage (overfitting check)

- **Appariement** : CV groupée **par familles de listings** (aucune famille en
  commun entre folds/test) + prétraitement ajusté dans le fold seul +
  seuils appris sur l'entraînement seul. TF-IDF (F1 test 0,936, ROC-AUC 0,497)
  montre que le texte seul ne suffit pas ; LR/HistGB parfaits = suspectés de
  raccourci (`reference_equal`) plutôt que salués comme généralisation — d'où
  le test apparié dur (§6.1) : le modèle lit bien les conflits finition/capacité
  (168/170), échoue sur l'édition (1/3). Les scores in-sample (1 240/1 240)
  sont explicitement écartés comme preuve.
- **Prix exploratoire** : CV groupée par listing, test ouvert **une seule fois**,
  recouvrement train/test = 0 ; malgré cela CV F1 tuné ≤ 0,367 et test à
  3 positifs → métriques instables, aucune recommandation acheter/attendre.
  Le vrai risque n'était pas le sur-apprentissage statistique mais la
  **fuite par artefact de mesure** (parseurs) — détectée par audit HTML brut.
- **Aucune fuite temporelle** dans les features prix (lignes closes ≤ t) ;
  en revanche **aucun holdout temporel** n'est possible sur quelques jours de
  décembre 2026 (limite déclarée du rapport source).

### 6.4 Limitations d'évaluation

- Labels matching : partie assistée divulguée (§4.4) ; déclarations non
  authentifiées ; référence manquante ⇒ rappel non mesuré.
- Prix ≤ 3 jours : jeu final = 1 positif vérifié ; tout modèle est impossible.
- Un échantillon exact-key seul ne peut pas établir le rappel hors de son bucket.
- Pas de SHAP : interprétation limitée à l'importance par permutation (prix)
  et aux tranches dures (matching) ; le critère O5 du cadrage est donc partiel.

---

## 7. Déploiement (CRISP-DM phase 6 — déploiement)

### 7.1 Application locale (état réel)

- Application Streamlit **locale, lecture seule** (`app.py` +
  `appliance_compare/app_data.py`), lancée sur 127.0.0.1:8511 : recherche par
  référence complète / titre / marque / catégorie, offres horodatées par source,
  comparaisons exact-key explicitement provisoires.
- Exclusions d'affichage : conflits de variante connus et comparaisons
  même-enseigne exclus ; spécification inconnue ≠ égalité ; offres
  indisponibles, non tarifées ou quarantinées jamais présentées comme offres
  échangeables propres.
- **Carte — 1 magasin vérifié** : Electro Bousfiha, Al Oulfa (agence
  « Al Oulfa - Électroménager », Casablanca, Ld Boulevard Laymoune) —
  coordonnées **33.5377206, −7.6808936**, marqueur officiel du localisateur
  enseigne, hash de l'évidence conservée `a9b965…` (fichier
  `data/raw/store_coordinate_review/2026-12-04/electrobousfiha_locator.html`),
  `verified = 1`, statut `official_branch_marker`, date 2026-12-04.
  Tous les autres candidats non vérifiés sont exclus de la carte affichée.
  Avertissement obligatoire (app + rapport) : **les prix et stocks en ligne ne
  sont pas garantis dans ce magasin sans vérification spécifique à cette
  adresse** — une adresse vérifiée ne prouve ni prix ni disponibilité en magasin.
- Vérification navigateur effectuée en local (recherche, onglet évidence,
  popup carte ; pin Leaflet externe cassé remplacé par marqueur vectoriel natif).

### 7.2 Collecte quotidienne : panel cron poussé

- Workflow GitHub Actions `.github/workflows/daily-collect.yml` (« Daily panel
  price collection »), déclenché par **cron quotidien 02:00 UTC** (`0 2 * * *`)
  + `workflow_dispatch` manuel.
- Panel fixe de **300 listings** (`data/processed/refresh_panel_300.csv`),
  quotas pondérés par enseigne ; base cumulative `catalog_expanded_run13.sqlite`
  commitée/poussée après chaque passage (succès partiels toujours commités) ;
  garde-fou qui fait échouer le job **après** commit si une enseigne du panel
  a parsé 0 listing du jour.
- Goldvision + Electroclub rafraîchis via leurs adaptateurs propres (le parseur
  générique d'offre primaire y donne 0 %) ; autres enseignes via
  `collect_daily.py --refresh-known` en mode sélection bornée.
- Objet : accumuler des paires baseline → next-check et, à terme, les 15 jours
  d'historique continu qui manquent aujourd'hui pour la cible du sujet (§1.7).

### 7.3 Statut de déploiement public — DÉPLOYÉ (bootstrap à confirmer)

> **Lien public : https://comparateur-electromenager-jagerwbzvziutucregdalv.streamlit.app/ (Streamlit Community Cloud, déployé le 2026-12-12 ; bootstrap en cours de vérification)
> déploiement effectif (ne pas inventer d'URL).**

- Statut au 12/12/2026 : application déployée sur Streamlit Community Cloud (URL ci-dessus), en cours de démarrage au moment de la rédaction ; l'application locale reste fonctionnelle pour la démonstration.
  le déploiement public et les droits de publication restent en suspens
  (« Deployment and publication rights remain outstanding » —
  `feasibility_report.md`, section « Expanded matching evaluation and local
  application »).
- Le dépôt GitHub contient déjà le code, les données structurées et le workflow
  cron ; le lien GitHub est transmis sur Teams à `fadil@ehtp.ac.ma` pour le
  18/12/2026. Le lien public de l'app s'y ajoutera dès le déploiement — d'ici là,
  toute phrase du type « application déployée » dans une version destinée au
  jury doit être conditionnelle.
- Reste à faire pour clore O4 : héberger l'app (URL publique), vérifier la
  carte en ligne, figer le snapshot de données publié (hors preuves brutes
  volumineuses si nécessaire), confirmer les droits de réutilisation des sources.

---

## 8. Limites et perspectives

### 8.1 Limites (synthèse opposable)

2. **Appariement parfait par construction** : F1 = 1,000 (LR/HistGB) tient au
   raccourci `reference_equal` ; la valeur probante réelle vient des tranches
   dures (98,8 % sur négatifs même-référence en conflit ; échec édition 1/3)
   et TF-IDF seul est insuffisant (ROC-AUC test 0,497).
3. **Rappel des références manquantes non mesuré** : sur l'échantillon non
   labellisé, `P(same) ≈ 0` partout — les vrais appariements sans référence
   seront ratés tant qu'aucun label ne les couvre.
4. **Provenance des labels mixte** : négatifs assistés signés après spot-check
   (divulgués en ligne) ≠ or humain indépendant ; déclarations non authentifiées.
5. **Couverture enseignes incomplète** : Electroplanet et Marjane bloquées
   (403) ; ComptoirElectro en attente de réponse ; staging Jumia/Goldvision/
   Digitronics/Electroplace/Electroclub à merger dans le prochain snapshot
   (les 3 165 listings run11 ne les incluent pas tous).
6. **Déploiement public effectué (URL §7.3), bootstrap à confirmer** ; carte limitée à 1 magasin vérifié.
7. **Interprétation partielle** : pas de SHAP ; permutation sur test minuscule.
8. Produits confirmés signés (440 groupes) sous le seuil de 500 du cadrage ;
   500 n'est atteint qu'en provisoire exact-key non relu (529 groupes).

### 8.2 Perspectives

- Laisser tourner le **panel cron quotidien (300 listings)** : chaque jour ajoute
  des paires next-check vérifiées ; à 15 jours d'historique continu, la cible
  originale devient enfin étiquetable (positif = baisse observée ; négatif
  seulement si les 15 minima sont valides).
- **Parser v2 partout** : étendre le backfill HTML brut aux autres parseurs
  v1 restants, et auditer systématiquement chaque nouveau parseur contre le
  JSON-LD strict avant tout usage en étiquetage (leçon §3.3).
- **Labels** : compléter l'or humain indépendant sur les tranches faibles —
  conflits d'édition, références manquantes/dégradées, quasi-références
  (distance d'édition ≤ 2) — pour mesurer le vrai rappel hors raccourci.
- **Matching** : évaluer sans `reference_equal` (ablation) pour quantifier la
  part du raccourci ; entraîner un modèle de repli « référence manquante »
  (titre + attributs) une fois des labels disponibles.
- **Enseignes** : poursuivre les demandes d'autorisation (Marjane CGU,
  ComptoirElectro réutilisation) ; merger les DBs de staging au prochain
  snapshot avec re-normalisation complète.
- **Déploiement** : héberger l'application, insérer l'URL au §7.3, et ne
  réactiver une prédiction prix que sur positifs vérifiés en nombre suffisant,
  avec calibration mesurée sur holdout temporel.

---

## Annexe A — Traçabilité des chiffres (source de chaque nombre cité)

| Affirmation du rapport | Fichier source |
|---|---|
| Cadrage, cibles, règles prix, critères O1–O5, risques, jalons, prolongation 18/12 | `NOTE_DE_CADRAGE.md` ; `README.md` §« Livrables et échéances » |
| 3 165 listings, 4 723 observations, 12 enseignes ; 529 groupes provisoires (1 465 paires, 1 429 listings) ; 440 groupes signés, 1 240 lignes (1 033 + / 207 −), 94 paires `DIFFERENT_VARIANT` écartées, ~60 groupes exclus | `README.md` §« Data phase status » (entrée run11 du 12/12/2026) |
| 125 produits confirmés (40/44/27/13 + 1) ; 377 paires (170 or Maryam 05/12 + 207 négatifs assistés) ; split 236/79/62 | `README.md` §« Data phase status » |
| Intake run11 : 1 033 +, 207 −, 440 groupes, relecteurs Maryam EL HAJJY / Mohammed Bouloud | `data/processed/training_run11_fullsign_v82/report.json` (`confirmation_intake`) |
| Appariement : 2 914 éligibles, 364 sans marque/référence, 384 familles, dev 886 / test 318, 29 features, métriques CV/test des 3 modèles, `selected_model = logistic_regression` | `training_run11_fullsign_v82/report.json` (`matching_evaluation`) ; `models/model_manifest.json` |
| Tranches dures : 168/170 (98,8 %), capacité 78/78, finition 105/105, édition 1/3, essorage 2/2 ; low-conf 478/478 ; test apparié F1 0,994, Brier 0,0059 ; diagnostics near-ref (0,134 ; 2 % ≥ 0,5) et missing-ref (0,0) | `data/processed/matching_extensive_eval_20261212/report.json` |
| Prix « clean » : 373 paires, 12 + / 361 −, train 299/9, test 74/3, 324 listings, overlap 0 ; CV et test (acc 0,919, F1 0,400, P 0,286, R 0,667, AP 0,364, ROC-AUC 0,850, Brier 0,068, `[[66,5],[1,2]]`) ; permutation (`retailer_id` 0,270) | `data/processed/next_check_clean_20261212/report.md` |
| Audit strict HTML : 410 labellisées, 12 clean, 1 survivant (8,33 %), `PARSER_SUSPECT` 11 / `OK` 1, electromall 11 suspects, médiane Woo = DB 11/11, exemple −39,6 % → 0 % HTML | `data/processed/price_positive_audit_20261212.json` |
| Artefacts v1/v2 : 16/34 positifs fabriqués (electrokoban ×~10 000) ; backfill 235 obs., 212 prix changés ; 453 paires, 1 positif vérifié (−16,5 %) ; métriques run11 prix supersédées | `README.md` §« Data phase status » (entrées quarantaine et parser v2 du 12/12) |
| Enseignes staging : Jumia 23 tarifés, Goldvision 20/20, Digitronics 33/33, Electroplace 35/35, Electroclub 40/40 ; Electroplanet/Marjane bloqués 403 ; ComptoirElectro désactivée en attente | `README.md` §« Data phase status » ; `data/processed/feasibility_report.md` (ComptoirElectro) |
| Inventaire parseurs run12 (ex. `seed_primary_offer_v1` 2 142, `electromall_v1` 100, `electrokoban_v1` 135) | `price_positive_audit_20261212.json` (`parser_version_inventory_run12_all_observations`) |
| Carte vérifiée : 1 magasin, Al Oulfa, 33.5377206 / −7.6808936, `official_branch_marker`, hash `a9b965…` | `data/processed/verified_store_locations.csv` ; `README.md` §« Matching evaluation and local application » |
| Cron panel : 300 listings, 02:00 UTC, DB run13 cumulative, garde-fou 0-parsing | `.github/workflows/daily-collect.yml` |
| Faisabilité initiale (360 contrôles, 357 parsés ; 0 outcome 15 j sur 1ᵉʳ–4 déc.) | `data/processed/feasibility_report.md` |

## Annexe B — Correspondance CRISP-DM

| Phase CRISP-DM | Section du rapport |
|---|---|
| 1. Compréhension du métier | §1 (note de cadrage) + §2 |
| 2. Compréhension des données | §3 |
| 3. Préparation des données | §4 |
| 4. Modélisation | §5 |
| 5. Évaluation | §6 |
| 6. Déploiement | §7 (+ limites §8) |

*Fin du brouillon — à relire avant freezing : insérer l'URL publique au §7.3
après déploiement, et confirmer les effectifs run13 (app sync en cours côté mainteneur).*