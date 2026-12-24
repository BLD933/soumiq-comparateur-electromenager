# Note de cadrage — Comparateur intelligent des prix d'électroménager

**Projet :** Capstone Data Science — 2ᵉ année GIS, EHTP
**Équipe :** Mohammed Bouloud, Maryam EL HAJJY
**Phase CRISP-DM :** 1 — Business Understanding (tâches T01, T02, T03, T04)
**Version :** 1.0 — 30/11/2026
**Remise :** 12/12/2026 · **Soutenance :** 14/12/2026

---

## 1. Contexte et problème

L'achat d'un appareil électroménager au Maroc se fait sur un marché fragmenté : chaque enseigne (spécialistes, grande distribution, marketplaces) publie ses propres fiches produits, avec ses propres noms, références et politiques promotionnelles. Un même réfrigérateur peut être vendu sous trois libellés différents, à des prix qui varient de 15 à 30 %, et dont l'évolution est opaque pour l'acheteur.

Le consommateur n'a aujourd'hui aucun outil pour répondre à deux questions simples :

1. **Où** acheter cet appareil au meilleur prix, maintenant ?
2. **Quand** acheter — le prix va-t-il baisser dans les prochains jours ?

Les comparateurs existants se limitent à une recherche par mots-clés, sans reconnaissance que deux fiches décrivent le même produit, et sans aucune anticipation des promotions.

## 2. Problème traité

> Étant donné un appareil électroménager vendu dans plusieurs enseignes marocaines, identifier automatiquement les fiches qui désignent le **même produit**, comparer leurs prix, et **estimer la probabilité d'une baisse de prix d'au moins 10 % dans les 15 jours**.

Le problème se décompose en deux tâches d'apprentissage supervisé distinctes, définies en §5.

## 3. Utilisateurs et cas d'usage

| Utilisateur | Besoin | Usage de l'application |
|---|---|---|
| **Consommateur en phase d'achat** (cible principale) | Choisir où et quand acheter | Recherche un appareil, voit les offres appariées classées par prix, lit la prédiction de baisse et la carte des magasins proches |
| **Consommateur en veille** | Ne pas rater une promotion | Consulte la probabilité de baisse avant de se déplacer |
| **Analyste / étudiant** (usage secondaire) | Comprendre le marché | Consulte l'historique de prix et les écarts entre enseignes |

Hors cible : acheteurs professionnels, revendeurs, achats en gros.

## 4. Objectifs

**Objectif métier.** Réduire l'incertitude d'achat en fournissant une comparaison fiable entre enseignes et un signal d'anticipation des promotions.

**Objectifs techniques.**

| # | Objectif | Indicateur |
|---|---|---|
| O1 | Constituer un jeu de données multi-enseignes | ≥ 500 produits canoniques présents dans ≥ 3 enseignes |
| O2 | Apparier les fiches d'un même produit | F1 ≥ 0,90 sur les paires ambiguës |
| O3 | Prédire les baisses de prix à 15 jours | ROC-AUC ≥ 0,70, supérieur à une baseline naïve |
| O4 | Exposer le tout dans une application déployée | App accessible par URL, carte fonctionnelle |
| O5 | Respecter la démarche CRISP-DM | 6 phases documentées, ≥ 3 modèles comparés, interprétation SHAP |

## 5. Les deux cibles (T03)

### Cible 1 — Appariement de fiches

| Élément | Définition |
|---|---|
| **Unité d'observation** | Une paire de fiches `(fiche_a, fiche_b)` issues de deux enseignes différentes |
| **Variable cible** | `1` si les deux fiches décrivent le même produit commercial ; `0` sinon |
| **Critère d'identité** | Même marque **et** même référence commerciale (ou même modèle) **et** mêmes caractéristiques discriminantes (capacité, dimensions, classe énergétique) |
| **Ne sont pas le même produit** | Variantes de capacité, coloris, lots/packs, générations différentes, modèles reconditionnés |
| **Tâche ML** | Classification binaire supervisée sur paires |
| **Construction du jeu** | Toutes les paires positives détectées + échantillon de négatifs difficiles (même catégorie, marque proche, prix proche) ; pas de produit cartésien complet |
| **Métrique principale** | F1-score sur la classe positive ; précision surveillée en priorité (un faux positif affiche une comparaison fausse à l'utilisateur) |

### Cible 2 — Baisse de prix à 15 jours

| Élément | Définition |
|---|---|
| **Unité d'observation** | Un couple `(produit canonique, date d'observation t)` |
| **Variable cible** | `1` s'il existe au moins une observation de prix, dans l'intervalle `]t ; t+15 jours]`, telle que `prix ≤ 0,90 × prix_référence(t)` ; `0` sinon |
| **`prix_référence(t)`** | Prix effectivement affiché à la date `t` (promotion incluse), hors prix barré — voir §6 |
| **Fenêtre incomplète** | Si l'historique s'arrête avant `t+15 jours` → **inconnu**, exclu de l'entraînement. Jamais étiqueté `0` |
| **Tâche ML** | Classification binaire supervisée sur série temporelle |
| **Métrique principale** | ROC-AUC et precision@seuil ; rappel de la classe positive pour ne pas rater les vraies baisses |

## 6. Règles de traitement des prix (T04)

Ces règles sont **normatives** : elles s'appliquent à la collecte, à l'étiquetage et à l'affichage.

| Règle | Décision |
|---|---|
| **Devise** | MAD, toutes taxes comprises (TTC) |
| **Prix de comparaison** | Prix affiché à la date `t`, promotion appliquée |
| **Prix barré** | Information marketing uniquement. **Jamais** utilisé comme prix historique, ni comme base de calcul de remise |
| **Calcul d'une remise** | `(prix_référence(t) − prix(t')) / prix_référence(t)`, jamais sur le prix barré |
| **Frais de livraison** | Exclus du prix comparé (variables selon la zone) ; affichés séparément lorsqu'ils sont connus |
| **Coupons / codes promo** | Non modélisés en v1 ; limitation documentée dans le rapport |
| **Prix multi-vendeurs (marketplace)** | Une fiche = un vendeur ; les offres d'un même produit canonique restent des observations distinctes |
| **Valeurs manquantes** | Conservées telles quelles, jamais imputées par 0 ni par la moyenne dans les données brutes |
| **Arrondis** | Prix conservés en centimes (entier), pas en flottant |

## 7. Périmètre (T02)

### Catégories

| Priorité | Catégories | Statut |
|---|---|---|
| **P1 — garanti** | Réfrigérateurs, lave-linge | Périmètre minimum livrable à la remise |
| **P2 — cible** | Cuisson (four, table de cuisson) | Ajouté si P1 est stabilisé |
| **P3 — extension** | Petit électroménager, climatisation | Documenté comme extension, non bloquant |

> **Décision de cadrage :** le périmètre cible est de 5 catégories, mais la note engage un **plancher garanti** sur 2 catégories. Toute catégorie non traitée est déclarée comme telle dans le rapport — aucun résultat partiel n'est présenté comme complet.

### Enseignes

| Enseigne | Type | Rôle dans l'étude |
|---|---|---|
| **Electroplanet** | Spécialiste | Source de référence : fiches structurées (référence, classe énergétique) |
| **Marjane** | Grande distribution | Couverture nationale, magasins physiques (carte) |
| **Jumia** | Marketplace | Robustesse : doublons internes, vendeurs multiples |
| **Biougnach** | Spécialiste | Complète le maillage magasins |
| **Carrefour Maroc** | Grande distribution | Magasins physiques, comparaison des prix grande distribution |
| **Cosmos Électro** | Spécialiste | Enseigne spécialisée supplémentaire |

L'accessibilité technique de chaque source (scraping, `robots.txt`, protection anti-bot) est **à valider** (tâche T05) avant tout engagement sur le volume. Une enseigne inaccessible est retirée et le retrait est documenté.

### Hors périmètre

- Commande, paiement, réservation en ligne
- Comptes utilisateurs, alertes e-mail ou push
- Produits d'occasion ou reconditionnés
- Service après-vente, garanties, installation
- Application mobile native

## 8. Critères de réussite

Le projet est considéré réussi si, à la remise :

1. **Données** — au moins 500 produits canoniques, chacun présent dans au moins 3 enseignes, avec observations horodatées.
2. **Appariement** — F1 ≥ 0,90 sur le jeu de test, précision ≥ 0,95 (priorité absolue à l'absence de fausse comparaison).
3. **Prédiction** — ROC-AUC ≥ 0,70 et gain mesurable par rapport à la baseline « pas de baisse », sur un découpage temporel sans fuite.
4. **Interprétation** — importance des variables ou SHAP présentés pour les deux tâches.
5. **Application** — recherche, comparaison appariée, prédiction affichée séparément des prix observés, carte géospatiale, URL publique fonctionnelle.
6. **Conformité** — 6 phases CRISP-DM dans le rapport, ≥ 3 modèles comparés, dépôt GitHub complet pour le 18/12/2026 (prolongation de l'enseignant communiquée par Mohammed le 07/12/2026).

## 9. Contraintes et risques

| Risque | Impact | Mitigation |
|---|---|---|
| Source historique de prix indisponible (T08) | La cible 2 devient non entraînable | Démarrage immédiat de la collecte quotidienne ; à défaut, périmètre réduit à la cible 1 et limitation déclarée explicitement |
| Blocage anti-scraping sur une enseigne | Perte de couverture | Minimum 3 enseignes garanties ; sources de repli listées |
| Volume insuffisant (500 produits) | Critère O1 non atteint | Élargir les catégories P2/P3 plutôt que d'accepter moins de produits par catégorie |
| Volume d'annotation des paires trop élevé | Retard sur T15/T19 | Échantillonnage actif : annoter en priorité les paires ambiguës, pas les évidences |
| Stock magasin non vérifiable | Carte non fiable | Afficher « non vérifié » plutôt que déduire un stock d'un prix en ligne |
| Délai : 12 jours | Livrables incomplets | Phasage P1/P2/P3 ; rapport rédigé au fil de l'eau, pas à la fin |
| Ambiguïté du sujet sur « 3 modèles » | Charge de modélisation doublée | Question posée à l'enseignant (T23) ; planning dimensionné sur l'hypothèse la plus lourde |

## 10. Jalons

| Date | Jalon |
|---|---|
| 30/11/2026 | Note de cadrage validée par les deux membres · question T23 envoyée à l'enseignant |
| 01/12/2026 | Accès aux sources validé (T05) · schéma de données figé (T14) |
| 03/12/2026 | Échantillon exploitable + exploration initiale (T07, T11) |
| 06/12/2026 | Appariement opérationnel (T19) · partitionnement anti-fuite (T18) |
| 08/12/2026 | Application + carte fonctionnelles (T30–T33) |
| 10/12/2026 | Comparaison des modèles et interprétation (T21–T29) |
| 11/12/2026 | Rapport assemblé (T35) |
| 12/12/2026 | **Remise** : lien GitHub envoyé sur Teams à `fadil@ehtp.ac.ma` |
| 14/12/2026 | **Soutenance** 15 min + contrôle d'évaluation |

## 11. Livrables

1. Rapport CRISP-DM complet (note de cadrage + 6 phases)
2. Jeu de données structuré (produits canoniques, fiches, observations horodatées, magasins)
3. Application web déployée et documentée
4. Dépôt GitHub avec le lien de l'application
5. Soutenance de 15 minutes

---

## Annexe — Décisions à confirmer

| # | Décision | Responsable | Échéance |
|---|---|---|---|
| A1 | Accessibilité réelle des 6 enseignes | Mohammed (T05) | 01/12/2026 |
| A2 | Disponibilité d'un historique de prix horodaté | Mohammed (T08) | 01/12/2026 |
| A3 | « 3 modèles » : par tâche ou global ? | Maryam (T23) | 30/11/2026 |
| A4 | Schéma de données définitif (produits / fiches / observations / magasins) | Les deux (T14) | 01/12/2026 |
| A5 | Validation du phasage P1/P2/P3 | Les deux | 01/12/2026 |
