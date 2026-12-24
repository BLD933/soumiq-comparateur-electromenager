# Maryam EL HAJJY — Tâches du projet

**Projet :** Comparateur intelligent des prix d’électroménager

**Domaines principaux :** normalisation et appariement des produits, interface de l’application et carte, assemblage du rapport et de la présentation.

Les identifiants suivent l’ordre des 41 cases à cocher de `TASKS.md`. Chaque tâche possède un responsable principal dans la répartition entre `Maryam_EL_HAJJY.md` et `Mohammed_Bouloud.md` ; être responsable signifie coordonner son achèvement, et non réaliser seul tout le travail partagé. La liste principale reste la référence du périmètre.

## 1. Cadrage et compréhension des données

- [ ] **T01:** Rédiger et assembler la note de cadrage : problématique, utilisateurs, objectifs, périmètre et critères de réussite ; intégrer les constats de Mohammed sur l’accès aux données.
- [ ] **T03:** Définir les deux cibles avec Mohammed : appariement de fiches correspondant au même produit et baisse de prix d’au moins 10 % dans les 15 jours.
- [ ] **T10:** Obtenir les localisations des magasins pour la carte, avec leur provenance et des identifiants stables.
- [ ] **T11:** Explorer les valeurs manquantes, les doublons, l’équilibre des catégories, la couverture des sources et la profondeur de l’historique ; communiquer à Mohammed les constats qui influencent la collecte.

**Pour commencer :** travailler sur l’échantillon représentatif fourni par Mohammed sans attendre la collecte complète. Définir ensemble les catégories, les règles de traitement des prix et le schéma des données.

## 2. Préparation et appariement des produits

- [ ] **T12:** Normaliser les noms, références, marques, unités, devises et dates. Fournir à Mohammed des règles et du code réutilisables pour la préparation commune.
- [ ] **T15:** Annoter les paires « même produit / produits différents » ; distinguer les capacités, variantes et lots. Faire examiner indépendamment les paires ambiguës par Mohammed.
- [ ] **T18:** Coordonner les partitions d’entraînement et d’évaluation pour éviter les fuites de données : regrouper les données d’appariement par produit canonique et intégrer le découpage temporel ainsi que les précautions de Mohammed concernant les fenêtres de labellisation pour la prédiction des prix.
- [ ] **T19:** Implémenter l’appariement des produits entre enseignes et attribuer les fiches aux produits canoniques, sans supprimer les historiques propres aux fiches de chaque enseigne.

**Transmission à Mohammed :** fournir les règles de normalisation, les paires annotées, les affectations aux produits canoniques et le format des entrées/sorties de l’appariement. Préserver les identifiants sources afin de permettre le rattachement correct des observations historiques.

## 3. Comparaison des modèles et évaluation

- [ ] **T21:** Assembler la comparaison d’au moins trois modèles demandée dans le sujet. Réaliser les expériences d’appariement et intégrer les résultats des modèles de prix de Mohammed ; présenter séparément les résultats des deux tâches.
- [ ] **T23:** Demander à l’enseignant si les trois modèles sont attendus par tâche ou pour l’ensemble du projet. Le sujet ne tranche pas explicitement ; ne considérer aucune des deux interprétations comme acquise.
- [ ] **T25:** Justifier les métriques d’appariement et intégrer la justification de Mohammed pour la prédiction des prix.
- [ ] **T26:** Comparer l’appariement à des méthodes de référence simples et inclure celles de Mohammed pour la prédiction des prix.
- [ ] **T27:** Analyser les erreurs d’appariement et intégrer l’analyse des erreurs de prédiction des prix de Mohammed dans les résultats d’évaluation.

**Appui à Mohammed :** régler et sauvegarder le modèle d’appariement avec son prétraitement pour T22 ; implémenter sa validation croisée pour T24 ; fournir son interprétation pour T28 et ses limites pour T29. Chaque membre reste responsable de ses résultats de modélisation, même lorsqu’une seule personne assemble la comparaison.

## 4. Interface de l’application et carte

- [ ] **T30:** Permettre la recherche et la sélection d’un appareil, puis la comparaison des offres correctement appariées entre enseignes.
- [ ] **T31:** Afficher les prédictions de baisse de prix de Mohammed séparément des prix observés, avec les dates correspondantes et un état explicite « inconnu » lorsqu’une prédiction ne peut pas être produite.
- [ ] **T32:** Intégrer au moins une carte géospatiale dans l’application déployée.
- [ ] **T33:** Pour la carte des magasins suggérée, afficher les magasins proches et les prix/disponibilités du produit sélectionné uniquement lorsqu’ils sont étayés par des données vérifiées. Ne pas déduire les stocks en magasin des seuls prix en ligne.

**Intégration :** respecter le schéma et le contrat d’interface des modèles convenus ; fournir à Mohammed les prérequis d’installation et les instructions d’utilisation de l’interface pour le déploiement. Vérifier ensemble le fonctionnement réel du comparateur et de la carte dans l’application déployée.

## 5. Rapport et présentation

- [ ] **T35:** Assembler le rapport, incluant la note de cadrage et les six phases CRISP-DM. Rédiger les sections sur l’appariement, l’exploration et l’interface/carte ; intégrer celles de Mohammed sur la collecte, la prédiction des prix, l’évaluation et le déploiement.
- [ ] **T39:** Assembler la présentation de 15 minutes à partir des contributions des deux membres ; répéter ensemble une démonstration unique de bout en bout.

**Finalisation commune :** aider Mohammed à vérifier le jeu de données structuré, l’application déployée et le dépôt. Les deux membres préparent la soutenance et le contrôle d’évaluation du cours du **14 décembre 2026**. Fournir les contributions au rapport et aux diapositives à temps pour la remise **avant le 12 décembre 2026** ; Mohammed coordonne l’envoi par le chef d’équipe effectivement désigné.

## Accord d’intégration

Convenir du schéma avant l’implémentation complète : identifiants stables des produits, fiches et magasins, horodatage/fuseau horaire, devise, signification des valeurs manquantes, définition des étiquettes et formats d’entrée/sortie des modèles. Séparer la logique d’appariement et l’entraînement des modèles du rendu de l’interface. Aucun jeu de données historique ni aucune intégration d’enseigne n’a encore été vérifié ; signaler honnêtement les données manquantes au lieu d’inventer des résultats ou des disponibilités.
