# Guide d’annotation (français)

Fichier à annoter : `data/processed/annotation_handoff_20261204/human_review_compact.csv`.

## 1. Préparer le fichier

Faites une copie de travail du CSV. Ne modifiez pas le modèle original. Il contient 337 paires de produits provenant de deux vendeurs. Les propositions de l’assistant sont indicatives, jamais des décisions confirmées.

Pour chaque paire, comparez les deux fiches à partir des titres, références complètes, capacités, finitions et liens vers les pages produits. Ouvrez les liens lorsque les informations du tableau ne suffisent pas. Une information absente ou ambiguë reste **inconnue** : ne la considérez pas comme identique. Ne tronquez pas les suffixes de modèle. Pour un réfrigérateur, ne supposez pas que des volumes brut, net ou compartiment sont comparables. Pour une machine à laver, vérifiez aussi la vitesse d’essorage.

## 2. Remplir les champs de décision

| Situation vérifiée | `label` | `variant_mismatch` | `canonical_group_id` |
| --- | ---: | ---: | --- |
| Même produit et même variante | `1` | `0` | Même identifiant stable pour toutes les paires confirmées de ce produit |
| Variante différente confirmée (par exemple capacité ou finition incompatible) | `0` | `1` | Laisser vide |
| Produits différents pour une autre raison confirmée | `0` | `0` | Laisser vide |
| Preuves insuffisantes ou contradictoires | Laisser vide | Laisser vide | Laisser vide |

Un `canonical_group_id` ne regroupe que des fiches confirmées comme étant le même produit et doit relier au moins deux vendeurs. Utilisez le même identifiant pour toutes les paires confirmées de ce produit. Ne reliez pas des fiches en passant par une paire non résolue ou contradictoire.

## 3. Déclarer une confirmation humaine

Pour chaque ligne décidée, renseignez aussi :

- `reviewer` : votre véritable identifiant de relecteur ;
- `review_status` : `confirmed` ;
- `confirmation_basis` : `independent_human_review` ;
- `reviewed_at_utc` : date et heure réelles en UTC, au format ISO 8601, par exemple `2026-12-04T16:30:00Z` ;
- `review_notes` : courte justification et éléments vérifiés, comme la référence complète, la capacité ou la source officielle.

Laissez ces champs vides pour une paire non résolue. Ne remplissez pas `assistant_proposal` ou `assistant_notes` : ce sont des suggestions produites automatiquement, pas des annotations humaines. Les anciennes colonnes `gold_label` et `gold_group_id` ne sont pas nécessaires.

## 4. Ce que ces étiquettes signifient

`label` indique si deux annonces concernent **le même produit et la même variante**. Ce n’est pas une étiquette de baisse de prix. Les résultats à 15 jours restent inconnus et ne doivent pas être déduits de ce fichier.

Ne forcez pas une décision pour compléter le tableau. Conservez les lignes incertaines sans étiquette. Les confirmations complètes doivent être exportées séparément pour l’évaluation ; gardez les lignes non résolues dans la copie de travail.
