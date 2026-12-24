# SoumIQ — plan complet de soutenance

> **DOCUMENT HISTORIQUE — ne pas utiliser comme état courant (24 décembre 2026).**
> Les chiffres de ce brouillon sont datés ; les livrables canoniques sont `Rapport_EHTP_2026.pdf`,
> `Soutenance_EHTP_2026.pdf` et `Soutenance_EHTP_2026.pptx`, et l'état courant est dans `README.md` /
> `AGENTS.md` : phase données terminée (3 165 listings, 9 678 observations, 535 produits validés par règle),
> panneau `external15` en MAD unique (15 850 minima, 15 470 fenêtres, modèle v5 holdout AP 0,409 /
> ROC-AUC 0,710 / F1 0,444), matcher 535 entraîné et interprété, prévision par fiche branchée dans l'app.


## Version de travail

- **Format :** 14 diapositives principales, 15 minutes, puis 3 annexes facultatives pour les questions.
- **Langue :** français.
- **Fil narratif :** un comparateur utile doit d'abord prouver l'identité du produit, ensuite montrer le prix observé, puis séparer clairement ce qui est prédictible de ce qui ne l'est pas encore.
- **Promesse à tenir :** SoumIQ aide à répondre à « où acheter ? » avec des offres datées et des preuves visibles. La question « quand acheter ? » reste inconnue pour le Maroc faute de fenêtres historiques supportées.
- **Population à distinguer pendant toute la présentation :**
  - le catalogue marocain utilisé par l'application ;
  - les produits validés par règle pour atteindre le volume demandé ;
  - les paires utilisées pour l'étude d'appariement ;

## Chronométrage principal

| # | Diapositive | Message à retenir | Temps | Cumul |
|---:|---|---|---:|---:|
| 1 | Le même produit, plusieurs prix | Le problème comporte deux décisions distinctes. | 0:40 | 0:40 |
| 2 | Le cadre de décision | Comparer exige une identité ; prédire exige une fenêtre complète. | 0:55 | 1:35 |
| 3 | L'empreinte des données | Le pipeline a une taille mesurable et plusieurs niveaux de comptage. | 1:00 | 2:35 |
| 4 | Une collecte qui laisse des preuves | Chaque prix reste relié à une source, une date et un contrôle. | 0:55 | 3:30 |
| 5 | Reconnaître le même appareil | Les variantes et les inconnus sont traités avant la comparaison. | 1:00 | 4:30 |
| 6 | Mesurer l'appariement proprement | Les familles restent séparées entre apprentissage et test. | 1:05 | 5:35 |
| 7 | Trois modèles, un signal dominant | La référence explique une grande partie du score. | 1:15 | 6:50 |
| 8 | Les erreurs qui comptent | Le faux rapprochement coûte plus cher qu'un résultat parfait sur le papier. | 0:50 | 7:40 |
| 10 | SoumIQ en situation | L'application montre les offres et leurs preuves jusqu'à la décision. | 1:20 | 11:40 |
| 11 | La carte et les limites d'usage | Un magasin localisé n'est pas un stock confirmé. | 1:15 | 12:55 |
| 12 | Verdict et suite | Le produit est démontré ; l'historique marocain reste la prochaine condition. | 2:05 | 15:00 |

Les annexes 15 à 16 ne font pas partie du rythme principal. Elles servent à répondre aux questions sur les volumes et le matching.

---

## Déroulé détaillé

### 1 — Le même produit, plusieurs prix

**Rôle :** ouvrir par le problème concret et annoncer la séparation des deux tâches.

**À l'écran :**

- SoumIQ — comparateur intelligent des prix d'électroménager.
- Question 1 : deux fiches décrivent-elles exactement le même appareil ?
- Question 2 : le prix passera-t-il sous 90 % dans les 15 jours ?
- Équipe : Mohammed Bouloud · Maryam EL HAJJY.

**Preuve visuelle :** un appareil central, deux tickets de prix, une ligne temporelle courte.

**À dire :** le projet ne compare pas des titres ressemblants ; il cherche une identité de produit, puis un historique exploitable.

**À ne pas dire :** ne pas annoncer dès le titre une prévision marocaine réussie.

### 2 — Le cadre de décision

**Rôle :** fixer les définitions avant les chiffres.

**À l'écran :**

- « Où acheter ? » → offres observées, datées et reliées à une source.
- « Quand acheter ? » → minimum futur ≤ 90 % du prix de référence dans `(t, t+15 jours]`.
- Une fenêtre incomplète = **inconnue**, jamais un négatif.
- Les six phases CRISP-DM en une ligne : comprendre → collecter → préparer → modéliser → évaluer → déployer.

**Preuve visuelle :** une seule frise qui relie une fiche produit à une fenêtre de 15 jours.

**À dire :** ces règles empêchent de convertir une absence d'observation en absence de baisse.

### 3 — L'empreinte des données

**Rôle :** donner une vue chiffrée du pipeline et expliquer les niveaux de comptage.

**À l'écran :**

- **3 165** listings collectés.
- **8 338** observations horodatées.
- **2 303** listings acceptés dans le run courant.
- **1 487** offres utilisables.
- **535** produits rule-validés selon le critère automatisé accepté par l'enseignant.
- **316** produits présents chez au moins trois enseignes.
- **13** catégories couvertes.

**Caveat visible :** « rule-validé ≠ confirmation humaine indépendante ».

**Preuve visuelle :** une cascade `listings → observations → offres → groupes rule-validés`.

**À dire :** une observation n'est pas un produit et une fiche acceptée par le parseur n'est pas une identité validée. Le nombre de 535 correspond à la validation automatique avec preuves de prix et absence de conflits connus.

### 4 — Une collecte qui laisse des preuves

**Rôle :** montrer pourquoi les données sont auditables.

**À l'écran :**

- URL source conservée.
- Date et heure du relevé conservées.
- Prix courant primaire en MAD TTC conservé en centimes.
- HTML brut et empreinte SHA-256 conservés lorsque disponibles.
- Arrêt de l'hôte sur HTTP 403/429.
- Les sources bloquées ou non autorisées restent exclues ; aucun contournement.

**Preuve visuelle :** un extrait de page source relié à une ligne de données et à son empreinte.

**À dire :** le HTML brut a permis de relire les anciennes pages quand un parseur a été corrigé. Une erreur de lecture peut ainsi être corrigée sans transformer un ancien prix en vérité.

### 5 — Reconnaître le même appareil

**Rôle :** expliquer le cœur produit avant de parler des modèles.

**À l'écran :**

- Marque.
- Catégorie.
- Référence : `raw_model` ou référence inférée du titre, avec provenance séparée.
- Capacité et unité.
- Finition, dimensions, édition et variantes.
- Trois états par attribut : égal / conflit / inconnu.
- **Inconnu ne vaut jamais égal.**

**Caveat visible :** les 535 groupes sont rule-validés ; `human_labels_created = 0` pour ce volume.

**Preuve visuelle :** deux fiches qui s'alignent champ par champ, avec un conflit de variante qui bloque la fusion.

**À dire :** une référence identique ne suffit pas si la capacité ou la finition contredit l'autre fiche. Les groupes admissibles suivent une règle explicite ; ils ne sont pas présentés comme un gold humain.

### 6 — Mesurer l'appariement proprement

**Rôle :** présenter le protocole d'évaluation avant les performances.

**À l'écran :**

- **4 166** paires générées.
- **2 083** positives et **2 083** négatives selon la règle de construction.
- **720** paires dans le test.
- Trois approches : TF-IDF cosinus, régression logistique, HistGradientBoosting.
- Familles de produits séparées avant la sélection des paires.
- Prétraitement et seuil appris dans les données d'entraînement uniquement.

**Caveat visible :** les scores mesurent l'accord avec un jeu rule-validé, pas avec une gold humaine indépendante.

**Preuve visuelle :** une séparation train/validation/test par familles, sans doublon de produit entre les blocs.

**À dire :** cette séparation limite la fuite entre deux fiches du même appareil. Elle ne résout pas la limite plus profonde : la construction des labels favorise l'égalité de référence.

### 7 — Trois modèles, un signal dominant

**Rôle :** donner les résultats sans vendre le score.

**À l'écran :** un tableau court :

| Approche | F1 test |
|---|---:|
| TF-IDF cosinus | 0,739 |
| Régression logistique | 0,970 |
| HistGradientBoosting | 0,970 |

À côté :

- Régression logistique retenue pour son compromis précision / rappel.
- **Précision : 0,993**.
- **Rappel : 0,949**.
- **F1 : 0,970**.

**Caveat visible :** `reference_equal` est une construction dominante ; ces scores ne sont pas une preuve de généralisation indépendante.

**Preuve visuelle :** une barre de contribution où `reference_equal` est explicitement marquée « signal de construction ».

**À dire :** la comparaison répond au cahier des charges sur les approches et les métriques, mais le score doit être lu avec sa provenance. Le modèle apprend en grande partie une égalité de référence déjà présente dans les paires.

### 8 — Les erreurs qui comptent

**Rôle :** remplacer le score abstrait par le risque produit.

**À l'écran :** matrice de confusion du test :

- **127** vrais négatifs.
- **4** faux positifs : produits différents rapprochés à tort.
- **30** faux négatifs : produits identiques séparés.
- **559** vrais positifs.

**Message central :** le faux rapprochement est le risque à surveiller, car il crée une comparaison de prix trompeuse.

**Preuve visuelle :** deux fiches presque identiques mais de variantes différentes, avec un signal rouge sur la fusion refusée.

**À dire :** les 4 faux positifs sont peu nombreux dans ce jeu, mais ils portent le risque métier le plus direct. Les 30 faux négatifs réduisent la couverture. La validation humaine stricte reste bloquée par la contradiction d'annotation connue.

### 10 — SoumIQ en situation

**Rôle :** relier les résultats au produit livré.

**À l'écran :** parcours en quatre gestes :

1. Rechercher une marque, une référence ou une catégorie.
2. Ouvrir une fiche avec prix observé, enseigne, date et source.
3. Comparer les offres admissibles et voir les variantes séparées.
4. Ouvrir Prévisions.

**Preuve visuelle :** une composition de captures réelles de l'accueil, du comparateur, de la fiche produit et de l'écran Prévisions, alignées sur le même navigateur.

**À dire :** l'interface rend la provenance visible. Elle ne transforme pas une offre possible en offre confirmée et elle ne transforme pas un historique incomplet en probabilité.

### 11 — La carte et les limites d'usage

**Rôle :** présenter la carte GIS sans surpromettre.

**À l'écran :**

- Les repères localisent des magasins ou des candidats officiels selon leur provenance.
- Les adresses géocodées approximatives sont signalées.
- Les URLs, empreintes et dates de contrôle sont conservées pour les repères vérifiés.
- **Un repère ne prouve ni le prix ni le stock dans la branche.**
- L'application publique et le parcours de carte sont disponibles ; la couverture dépend du paquet de données lancé.

**Preuve visuelle :** capture de la carte avec un encart de provenance sur un repère.

**À dire :** la carte répond à la composante GIS du sujet : elle donne un contexte spatial. Elle ne permet pas de conclure qu'une offre en ligne est disponible dans le magasin affiché.

### 12 — Verdict et suite

**Rôle :** finir par une décision claire, pas par une liste de fonctionnalités.

**À l'écran :** deux colonnes :

**Démontré**

- Pipeline de collecte, normalisation, audit et comparaison.
- Application web et carte utilisables.
- **535 produits rule-validés**, dont 316 avec au moins trois enseignes.
- Trois approches d'appariement comparées.
- Modèle d'appariement performant sur le jeu rule-validé, avec caveat de construction.

**À compléter**

- Constituer un gold humain indépendant sans contradiction.
- Accumuler des jours locaux complets pour obtenir des labels à 15 jours.
- Continuer à contrôler la provenance des offres et des magasins.

**Phrase finale :** « SoumIQ sait comparer quand l'identité et la preuve sont présentes ; pour prédire une baisse au Maroc, il faut d'abord mesurer l'histoire qui manque. »

**À dire :** le produit livré est utile et honnête sur son périmètre. La prochaine amélioration prioritaire n'est pas un modèle plus complexe : c'est un historique marocain continu et un gold indépendant.

---

## Annexes facultatives pour les questions

### Annexe 15 — Empreinte des données

- 3 165 listings.
- 8 338 observations horodatées.
- 535 produits rule-validés.
- 316 produits avec au moins trois enseignes.
- 13 catégories.
- Rappel : `human_labels_created = 0` pour cette validation automatique.

### Annexe 16 — Détail du matching

- 4 166 paires générées.
- 720 paires de test.
- Régression logistique : précision 0,993 ; F1 0,970.
- Matrice : 127 TN / 4 FP / 30 FN / 559 TP.
- Rappel : la référence exacte est un raccourci dominant ; l'étude stricte humaine reste bloquée.

## Règles de langage## Règles de langage pour les slides et les notes

- Dire **rule-validé** ou **validé automatiquement**, jamais « confirmé humainement », pour les 535 produits.
- Dire **offre observée à une date donnée**, jamais « prix actuel garanti ».
- Dire **localisation de magasin**, jamais « stock en magasin ».
- Dire **score sur labels construits par règle**, jamais « précision réelle du matcher » sans qualifier la population.
- Afficher les chiffres principaux avec leur population et leur source, pas comme des compteurs interchangeables.

## Décision de design après validation de cette structure

Le design Canva pourra commencer seulement avec cette hiérarchie :

1. une idée principale par slide ;
2. une preuve visuelle dominante ;
3. un seul caveat visible quand il change l'interprétation ;
4. les détails méthodologiques dans les notes du présentateur et les annexes ;
5. les captures de l'application comme preuves intégrées au récit, pas comme décor.
