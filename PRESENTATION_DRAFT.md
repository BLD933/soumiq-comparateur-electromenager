# Soutenance EHTP — Notes de l'orateur (15 minutes, chronométrées)

> **DOCUMENT HISTORIQUE — ne pas utiliser comme état courant (24 décembre 2026).**
> Les chiffres de ce brouillon sont datés ; les livrables canoniques sont `Rapport_EHTP_2026.pdf`,
> `Soutenance_EHTP_2026.pdf` et `Soutenance_EHTP_2026.pptx`, et l'état courant est dans `README.md` /
> `AGENTS.md` : phase données terminée (3 165 listings, 9 678 observations, 535 produits validés par règle),
> panneau `external15` en MAD unique (15 850 minima, 15 470 fenêtres, modèle v5 holdout AP 0,409 /
> ROC-AUC 0,710 / F1 0,444), matcher 535 entraîné et interprété, prévision par fiche branchée dans l'app.


**Projet :** SoumIQ — comparer les prix d'un même électroménager entre enseignes marocaines, et prédire une baisse d'au moins 10 % dans les 15 jours.
**Équipe :** Mohammed Bouloud · Maryam EL HAJJY — Capstone Data Science, 2ᵉ année GIS, EHTP.
**Deck associé :** `soutenance.tex` → compiler en `Soutenance_EHTP_2026.pdf` avec XeLaTeX (16:9, polices Liberation Sans/Serif). Les titres et les chiffres ci-dessous sont identiques à ceux du deck.
**Durée :** 15:00 exactement, hors questions-réponses. Rythme cible : ~135 mots/min en français parlé.

> **Règle d'honnêteté à répéter si on vous pousse :** deux populations à ne jamais confondre — le catalogue **run13** lu par l'app et l'étude d'appariement **run14 v2** sur paires déclarées. Aucun chiffre ne migre d'une population à l'autre sans être renommé.

## Plan de chronométrage

| Diapo | Contenu | De | À | Durée |
|---|---|---|---|---|
| 1 | Titre | 0:00 | 0:40 | 0:40 |
| 2 | Cadrage CRISP-DM | 0:40 | 1:35 | 0:55 |
| 3 | Catalogue run13 actuel | 1:35 | 2:35 | 1:00 |
| 4 | Collecte gouvernée + HTML brut | 2:35 | 3:30 | 0:55 |
| 5 | Préparation : normaliser sans inventer | 3:30 | 4:30 | 1:00 |
| 6 | Appariement : protocole | 4:30 | 5:35 | 1:05 |
| 7 | Appariement : 3 modèles, raccourci, SHAP | 5:35 | 6:50 | 1:15 |
| 8 | Appariement : cas durs bornés | 6:50 | 7:40 | 0:50 |
| 9 | Démonstration SoumIQ (en direct) | 7:40 | 10:20 | 2:40 |
| 10 | Carte des magasins : provenance | 10:20 | 11:05 | 0:45 |
| 11 | Limites, déploiement, suite | 11:05 | 12:15 | 1:10 |
| 12 | Conclusion | 12:15 | 15:00 | 2:45 |

Si vous êtes en retard d'une diapo, coupez dans les transitions, jamais dans les encadrés « Ne pas conclure ».

---

## Diapo 1 — Titre (0:00–0:40)

**À l'écran :** *SoumIQ — le même produit, plusieurs prix, un historique à prouver.* Les deux questions du sujet n° 5 : (1) deux fiches décrivent-elles le même produit ? (2) le prix baissera-t-il d'au moins 10 % sous 15 jours ? Bandeau : « Appariement évalué sous réserve ».

**À dire :** « Bonjour. Nous avons construit SoumIQ, un comparateur d'électroménager pour le marché marocain. Le sujet pose deux questions. La première est un appariement : deux fiches de deux enseignes parlent-elles du même produit ? La seconde est temporelle : son prix va-t-il baisser d'au moins dix pour cent dans les quinze prochains jours ? Notre message tient en une phrase : la première tâche est évaluable, avec une réserve importante que nous allons montrer ; la seconde est présentée avec ses limites. »

**Transition :** « D'abord, le cadrage. »

## Diapo 2 — Le cadrage : deux tâches, six phases CRISP-DM (0:40–1:35)

**À l'écran :** CRISP-DM 1 Compréhension métier → 2 Données → 3 Préparation → 4 Modélisation → 5 Évaluation → 6 Déploiement. Cible prix : baisse ≥ 10 % dans `(t, t+15 jours]`. Cible catalogue du sujet : 500–1 000 produits multi-enseignes **avec prix**. Principe : une fenêtre incomplète = *inconnue*, jamais « pas de baisse ».

**À dire :** « Le sujet demande de comparer au moins trois approches, avec validation croisée, métriques justifiées et interprétation — nous visons trois approches par tâche quand les données le permettent. Pour le prix, la définition est stricte : un minimum quotidien au plus égal à 90 % du prix de référence, dans les quinze jours qui suivent. Un négatif exige quinze minima quotidiens valides ; sinon, l'observation reste inconnue. Cette règle est notre garde-fou : elle nous empêchera, on va le voir, d'afficher une prédiction marocaine. »

**Transition :** « Voici d'abord le catalogue que l'application lit réellement aujourd'hui. »

## Diapo 3 — Catalogue marocain actuel : run13, 2 292 acceptées, 1 480 utilisables (1:35–2:35)

**À l'écran :** Run13 : 3 165 fiches brutes → 2 888 dans le périmètre → **2 292 acceptées** par l'analyseur principal → **1 480 offres utilisables** (disponible + prix positif). Catégories utilisables : réfrigérateurs 516, lave-linge 471, fours 282, lave-vaisselle 211. **Acceptée ≠ produit validé.**

**À dire :** « État courant, pas état historique : le snapshot run13 contient trois mille cent soixante-cinq fiches brutes. Après périmètre, deux mille deux cent quatre-vingt-douze sont acceptées par l'analyseur principal, et mille quatre cent quatre-vingts sont *utilisables* au sens strict : disponibilité explicite et prix positif. Attention au vocabulaire : acceptée par un parseur ne signifie ni produit canonique, ni appariement validé. Et ces mille quatre cent quatre-vingts offres ne sont pas mille quatre cent quatre-vingts produits distincts — ce sont des fiches d'enseignes. »

**Transition :** « Comment ces pages sont-elles entrées, et pourquoi gardons-nous le HTML brut ? »

## Diapo 4 — Collecte gouvernée, et le HTML brut qui nous a sauvés (2:35–3:30)

**À l'écran :** Bot identifié, `robots.txt` consulté, arrêt de l'hôte sur HTTP 403/429, aucune rotation de proxy. Electroplanet (403 Cloudflare) et Marjane (CGU : autorisation écrite préalable) : exclus, non contournés. HTML brut conservé → relecture (`backfill`) possible.

**À dire :** « La collecte est gouvernée : agent identifié, robots respectés, arrêt d'un hôte dès un 403 ou un 429, pas de proxy tournant. Electroplanet répond 403 à notre bot identifié ; les conditions de Marjane exigent une autorisation écrite préalable : les deux restent exclus, et Jumia couvre le rôle de place de marché. Le point décisif est ailleurs : nous conservons le HTML brut horodaté. C'est ce qui nous a permis, plus tard, de reparsed — de relire — des observations anciennes avec des parseurs corrigés, au lieu de croire des prix déjà faux. »

**Transition :** « Préparer, c'est normaliser — sans jamais inventer une égalité. »

## Diapo 5 — Préparation : normaliser sans inventer (3:30–4:30)

**À l'écran :** Marque (dictionnaire conservateur) · référence préparée (`raw_model` vs inférée du titre — provenance distincte) · capacité/unité · finition, dimensions, édition… **Inconnu ≠ égal.** Conflit de spécification → variante exclue de la comparaison. Groupes cross-enseignes dans l'app : uniquement sur **opt-in explicite** vers des déclarations compatibles (`APPLIANCE_CONFIRMED_ANNOTATIONS`), jamais par défaut.

**À dire :** « La préparation compare marque, référence, catégorie, capacité et signaux de finition, dimensions ou édition. Trois états possibles pour chaque attribut : égal, en conflit, inconnu — et inconnu ne vaut jamais égal. Une référence inférée du titre n'est pas un SKU vérifié : sa provenance reste affichée. Enfin, point d'interface crucial : dans SoumIQ, deux enseignes ne sont combinées dans un même groupe que si l'opérateur active *explicitement* des déclarations compatibles. Par défaut, aucune déclaration n'est active, et les offres possibles restent séparées, en « à vérifier ». Ces déclarations sont des déclarations — elles ne constituent pas un or indépendant. »

**Transition :** « C'est sur cette préparation que nous avons évalué l'appariement. »

## Diapo 6 — Appariement : protocole d'évaluation (4:30–5:35)

**À l'écran :** Étude run14 v2 : **442 groupes déclarés · 1 218 paires** (1 018 positives / 200 négatives) · 29 traits de paire. Familles de produits disjointes entre plis et test tenu ; TF-IDF et seuils ajustés dans l'entraînement seulement. Deux lectures à ne pas mélanger : **529 groupes provisoires exact-key (run11, historique)** ≠ 442 groupes déclarés (run14 v2). **Ni l'un ni l'autre = 500 produits prouvés avec prix.**

**À dire :** « Pour l'appariement, l'étude de référence est run14 version 2 : quatre cent quarante-deux groupes déclarés, mille deux cent dix-huit paires, vingt-neuf caractéristiques de paire. La validation est *groupée par familles de produits* : un même produit ne peut pas fuir entre entraînement et test, et le TF-IDF comme le seuil sont ajustés uniquement dans les plis d'entraînement. Gardez deux nombres séparés : les cinq cent vingt-neuf groupes provisoires du run11 sont un candidat historique par clé exacte ; les quatre cent quarante-deux groupes du run14 sont des déclarations relues. Aucun des deux ne prouve cinq cents produits multi-enseignes avec prix — nous le dirons en conclusion. »

**Transition :** « Trois modèles ont tourné. Leurs scores racontent une histoire — et un raccourci. »

## Diapo 7 — Appariement : trois modèles, un raccourci, un SHAP à manier avec prudence (5:35–6:50)

**À l'écran (tableau) :** TF-IDF cosinus : CV F1 **0,945** (plis 0,924 / 0,958 / 0,954), test F1 0,952. Régression logistique : CV F1 **1,000** ×3, test 1,000. HistGradientBoosting : CV F1 **0,999** (1,000 / 0,998 / 1,000), test 1,000. Encadré : *F1 = 1,000 ≠ précision réelle* — les positives partagent la référence complète par construction, les négatives la diffèrent : `reference_equal` sépare les classes. SHAP (logistique) : `reference_equal` 1ᵉʳ en |SHAP| moyen (1,28 ; 18,1 %), puis `finish_conflict` (1,02), `reference_char_jaccard` (0,87), `capacity_conflict` (0,86) — **en échantillon**, sur les paires d'entraînement : explication du modèle, pas preuve de généralisation."

**Ablation du raccourci (15/12, chiffres run14 v2) :** règle `reference_equal` seule : F1 test **0,976** (intégralité des paires déclarées : 0,964 ; positifs à référence égale 1 018/1 018, négatifs 76/200). Tranches du test (285 paires, 23 négatifs) : LR et HistGB rejettent les 23 négatifs — 13/13 à référence égale (produit différent malgré la même référence : les signaux de spécification font le travail) et 10/10 à référence différente ; le cosinus TF-IDF seul n'en rejette aucun (spécificité 0, son F1 0,952 vient de la prévalence : 262 positifs sur 285). Limite à dire si on pousse : aucun positif du test n'a de référence différente, donc le rappel sur références fautives ou absentes reste non mesuré — l'advisor déployé ne se déclenche que sur paires exact-key, cohérent avec cette limite. Détail chiffré : `data/processed/matching_ablation_run14.json`.

**À dire :** « Résultats bruts : le cosinus TF-IDF atteint un F1 moyen de zéro virgule neuf quatre cinq en validation croisée. La régression logistique et le gradient boosting affichent un F1 de un virgule zéro partout. Ce score parfait est un artefact de *construction* : nous avons construit les positives pour partager la référence complète et les négatives pour la différer — l'égalité de référence sépare donc les classes presque à elle seule. Le SHAP, calculé sur la logistique, le confirme noir sur blanc : `reference_equal` domine, suivi des variables de conflit. Mais attention : ce SHAP est *en échantillon*, sur les paires mêmes qui ont entraîné le modèle. Il explique le modèle ; il ne prouve pas sa généralisation. La lecture honnête est donc : fort quand la référence est propre, et le TF-IDF — zéro virgule neuf quatre cinq — est notre signal de comparaison le moins contaminé. »

**Ne pas conclure :** ne dites jamais « 100 % d'exactitude ».

**Transition :** « Alors nous avons attaqué le raccourci là où il est le plus faible. »

## Diapo 8 — Appariement : les cas durs bornent l'affirmation (6:50–7:40)

**À l'écran :** Test de cas durs run14 v2, étiquettes **provisoires par construction** (pas un or indépendant) : A — même référence, spécification en conflit : **92/94** corrects (2 faux positifs ~0,99). B — références proches (distance d'édition 1–2), produits différents : **2 249/2 256**. C — référence absente d'un côté : **0/2 822** prédit positif → rappel non mesurable, probablement ≈ 0. D — format de référence seulement différent : 9/9.

**À dire :** « Trois bornes. Même référence mais spécification contradictoire — capacité, finition, édition : quatre-vingt-douze sur quatre-vingt-quatorze, avec deux faux positifs très confiants, autour de zéro virgule quatre-vingt-dix-neuf. Références presque identiques mais différentes : deux mille deux cent quarante-neuf sur deux mille deux cent cinquante-six. Et surtout : quand la référence manque, le modèle ne prédit jamais « même produit » sur les deux mille huit cent vingt-deux paires testées — le rappel y est non mesurable, sans doute proche de zéro. Ces étiquettes de cas durs sont provisoires, construites par règles : elles bornent le modèle, elles ne le valident pas indépendamment. »

**Transition :** « Deuxième tâche : et si, au Maroc, nous n'avions tout simplement pas le droit de prédire ? »

## Diapo 9 — Démonstration## Diapo 9 — Démonstration SoumIQ : la route actuelle, en direct (7:40–10:20)

**À l'écran :** Route : **Accueil → Produits → Fiche → Prédictions → Magasins → Méthodologie**. Commande locale (README) : `streamlit run app.py --server.address 127.0.0.1 --server.port 8511 --server.headless true`. Déploiement public **non vérifié** (contrôle du 14 décembre : « Error running app »).

**Plan de démo minute par minute (ne pas improviser un autre parcours) :**

- **10:00–10:25 — Accueil.** Dites : « SoumIQ ouvre sur l'accueil. Je cherche par titre, marque ou référence complète — ou je navigue par catégorie. » Tapez une requête naturelle, par ex. `machine à laver 9kg moins de 4000 dh` : les termes reconnus deviennent des filtres retirables. *(À soft : n'affirmez aucune disponibilité en direct — « disponible » = statut au relevé, horodaté.)*
- **10:25–10:50 — Produits.** Filtre par défaut : offres disponibles avec prix. Ouvrez une carte : « Par défaut, seules les offres utilisables du catalogue run13 sont listées ; les prix barrés en quarantaine n'apparaissent pas comme des offres. »
- **10:50–11:25 — Fiche produit.** Montrez : prix observé et enseigne ; section « Toutes les offres, hors filtres » ; les **offres possibles à vérifier** sous leur propre en-tête (même marque/catégorie/référence, *non comptées* dans la comparaison) ; les **variantes exclues** en accordéon. Dites : « Sans opt-in explicite de l'opérateur vers des déclarations compatibles, aucun groupe cross-enseignes n'est activé : la comparaison multi-enseignes ne s'invente pas. » Si le temps manque, sautez l'historique de fiche.
- **11:40–12:00 — Méthodologie.** Terminez sur **Méthodologie** : les compteurs run13 et le tableau run14 y sont affichés *par l'app*, avec l'avertissement raccourci. *(Plan B si l'app locale échoue : lire les mêmes chiffres depuis les diapos 3 et 7 — aucune capture d'écran ancienne, aucun nombre hors sources.)*

**Transition :** « Dernier élément visuel : la carte — où un pin n'est jamais un stock. »

## Diapo 10 — Carte des magasins : la provenance avant le repère (10:20–11:05)

**À l'écran :** Page **Magasins** : chaque repère porte sa base — *repère du localisateur* (`official_branch_marker`), *coordonnées du showroom publiées* (`official_store_geo`, entité Store JSON-LD vérifiée contre la capture épinglée : digest, hôte, adresse en pied de page), *coordonnées publiées par l'enseigne* (`retailer_data_coord`), *adresse géocodée — approximatif* (`address_geocode`, rue estimée, jamais un relevé sur place). Les candidats sans coordonnées vérifiables ne sont pas placés. **Avertissement de l'app : « Les prix et stocks en ligne ne sont pas garantis dans ce magasin. »** Le nombre de repères est calculé à l'exécution — **aucun total codé en dur**.
Le paquet propre sans `data/raw` conserve pour chaque repère officiel l’URL source, l’empreinte et la date de contrôle ; les géocodages d’annuaire non vérifiés sont exclus, seuls les candidats officiels peuvent produire un pin approximatif.

**À dire :** « La carte sépare quatre niveaux de preuve. Un repère de localisateur officiel ou des coordonnées de showroom publiées doivent correspondre au candidat, à la ville et à l’URL source ; si la capture locale est présente, son digest est aussi revérifié. Cela ne dit pas la même chose qu’une adresse géocodée, qui reste une estimation au niveau de la rue et n’est produite que pour un candidat officiel. Les adresses sans correspondance vérifiable restent hors carte. Et surtout : un repère localise un magasin, il ne prouve ni son prix ni son stock — l’avertissement est écrit dans l’application. Je ne cite aucun total comme une preuve : le nombre affiché dépend du paquet de données réellement lancé. »

**Transition :** « Ce qui reste à faire, nous le listons sans détour. »

## Diapo 11 — Limites, déploiement et suite : 808 programmés ≠ 808 collectés (11:05–12:15)

**À l'écran :** • 500–1 000 produits multi-enseignes prouvés avec prix : **non atteints** (529 provisoires run11 / 442 déclarés run14 v2). • Déploiement public **non vérifié** (« Error running app », 14 décembre) ; l'UI locale fonctionne. • Panel quotidien : **808 programmés** (311 primaires, 227 découvertes dédiées, 270 Digitronics différés après HTTP 403 ; `refresh_panel_300.csv`, nom historique) — un calendrier ne prouve aucune collecte réussie. • Electroplanet/Marjane absents (403 / CGU).

**À dire :** « Quatre limites assumées. Le volume de cinq cents à mille produits prouvés avec prix n'est pas atteint non plus : cinq cent vingt-neuf candidats provisoires d'un côté, quatre cent quarante-deux groupes déclarés de l'autre. Le déploiement public est non vérifié : l'URL a renvoyé « Error running app » au contrôle du quatorze décembre ; seule l'interface locale est démontrée. Enfin, le workflow programme huit cent huit listings par jour — soit dit en passant, le fichier garde son ancien nom `refresh_panel_300` — mais programmer n'est pas collecter : la couverture réelle se lit dans les rapports d'exécution, pas dans le calendrier. La suite est donc : accumuler l'historique propre, re-reviewer les négatifs assistés, corriger et vérifier le déploiement, demander l'autorisation Marjane. »

**Transition :** « Pour conclure, uniquement ce que nous pouvons affirmer. »

## Diapo 12 — Conclusion : ce que nous affirmons, ce que nous refusons (12:15–15:00)

**À l'écran :** **Nous affirmons :** un catalogue run13 audité (2 292 acceptées / 1 480 utilisables) ; un appariement évalué en CV groupée par familles (TF-IDF 0,945 ; modèles supervisés parfaits *par construction de référence*) ; une app qui sait dire « inconnu ». **Nous refusons :** un F1 = 1,000 comme exactitude ; un or indépendant pour les déclarations ; un stock déduit d'une carte.

**À dire :** « Pour conclure. Nous affirmons trois choses. D'abord, un catalogue marocain audité dans son périmètre : deux mille deux cent quatre-vingt-douze fiches acceptées, mille quatre cent quatre-vingts offres utilisables, des groupes cross-enseignes seulement sur opt-in explicite. Ensuite, un appariement évalué honnêtement : validation croisée groupée par familles, un TF-IDF à zéro virgule neuf quatre cinq, et des scores parfaits que nous attribuons ouvertement au raccourci de référence — bornés par les cas durs et par un SHAP en échantillon. Nous refusons quatre raccourcis : vendre un F1 de un comme une exactitude, appeler or indépendant des déclarations relues, et lire un stock dans une carte. La leçon dépasse ce projet : garder la preuve brute, vérifier les étiquettes contre elle, et construire des systèmes capables de répondre « je ne sais pas ». Je vous remercie — vos questions sont les bienvenues. »

*Finir à 14:50–15:00 au plus tard ; laisser la dernière diapo affichée pendant les questions.*

---

# Annexe Q&R — réponses honnêtes (hors chronométrage)

**Q1. « F1 = 1,000 : n'est-ce pas du leakage / un raccourci ? »**
Oui, et c'est écrit sur la diapo 7. Les positives partagent la référence complète par construction, les négatives la diffèrent : `reference_equal` sépare les classes (1ᵉʳ en |SHAP| moyen en échantillon, 18,1 %). Le signal le moins contaminé est le TF-IDF cosinus : CV groupée F1 0,945, test 0,952 (run14 v2). Les cas durs bornent le reste : même référence + conflit de spécification 92/94, référence absente 0 prédiction positive sur 2 822. Ablation chiffrée (15/12) : règle d'identité seule F1 test 0,976 ; LR/HistGB rejettent 23/23 négatifs du test run14 v2 (référence égale ou non), TF-IDF seul 0/23.

**Q3. « La fenêtre courte ≤ 3 jours, vous l'avez abandonnée pourquoi ? »**
Parce qu'elle est **invalidée** : après correction des parseurs v2 et backfill depuis le HTML brut, 453 paires ne contiennent qu'**1 positif vérifié** (−16,5 %, Switch Electro) — 33 baisses apparentes sur 34 étaient des artefacts (médiane sur tous les prix de page + virgule décimale). Aucune métrique de cette fenêtre ne vaut comme preuve.

**Q5. « Vos groupes confirmés sont-ils un or humain indépendant ? »**
Non. Deux niveaux coexistent et sont déclarés en ligne : le gold indépendant de Maryam EL HAJJY, et des revues assistées signées par Mohammed Bouloud après contrôle partiel. Les 442 groupes / 1 218 paires du run14 v2 sont des **déclarations** passées aux contrôles de cohérence — les déclarations ne sont pas une authentification. Dans l'app run13, ils ne sont actifs qu'en opt-in explicite.

**Q6. « Electroplanet et Marjane, pourquoi absents ? Vous avez échoué à scraper ? »**
Non : arrêt délibéré et documenté. Bot identifié, HTTP 403 Cloudflare pour Electroplanet (homepage + robots) ; CGU Marjane/Marjanemall : autorisation écrite préalable, collecte automatisée systématique interdite. Aucun contournement (pas de faux UA, pas de rotation de proxy). Jumia couvre la place de marché.

**Q7. « La carte montre-t-elle le stock en magasin ? »**
Non — l'avertissement de l'app le dit mot pour mot : « Les prix et stocks en ligne ne sont pas garantis dans ce magasin. » Chaque repère indique sa base (localisateur officiel, coordonnées de showroom publiées vérifiées contre capture, coordonnées publiées par l'enseigne, ou adresse géocodée approximative). Aucun total de repères n'est codé en dur : il est calculé à l'exécution depuis les preuves présentes.

**Q8. « Le panel quotidien tourne-t-il ? 808, c'est collecté ? »**
808 listings sont **programmés** (`data/processed/refresh_panel_300.csv`, nom hérité) : 311 primaires, 227 découvertes dédiées Goldvision/Electroclub et 270 Digitronics différés après HTTP 403 — ce n'est pas une preuve de collecte. La couverture dédiée n'est comptée que sur les identifiants du panel ; le recheck ciblé du soir réexamine explicitement 95 listings primaires le même jour. La complétude quotidienne se vérifie dans les rapports d'exécution du workflow ; un hôte en 403/429 est arrêté par conception. Ne confondez jamais le calendrier avec la couverture.

**Q9. « L'application est-elle en ligne ? »**
L'UI locale fonctionne et est démontrée. L'URL publique Streamlit a été contrôlée et a renvoyé « Error running app » (14 décembre) : déploiement **non vérifié**. Nous ne revendiquons aucune disponibilité en direct.

**Q10. « Que faudrait-il pour atteindre les cibles du sujet ? »**
Trois choses, dans l'ordre : (1) un historique marocain continu — le panel de 808 listings doit produire des jours complets, puis des fenêtres à 15 jours étiquetables des deux classes dans chaque pli ; (2) une relecture indépendante, ligne par ligne, des paires déclarées pour constituer un vrai or ; (3) la correction et la vérification du déploiement public, plus l'autorisation écrite pour Marjane.

---

# Sources locales citées (aucun chiffre inventé)

- Catalogue run13 : `data/processed/run13_catalog/summary.json` (2 292 acceptées / 1 480 utilisables / 3 165 brutes) ; `data/processed/run13_catalog/primary_offer_listings.csv`, `scoped_listings.csv`.
- Appariement run14 v2 (3 modèles, CV groupée, 442 groupes / 1 218 paires) : `data/processed/training_run14_v2_14/report.json`.
- SHAP en échantillon (avertissement inclus) : `data/processed/shap_analysis_v2_20261212.json`.
- Cas durs run14 v2 (étiquettes provisoires) : `data/processed/hard_matching_test_v2_20261212.json`.
- Artefacts de parseurs et fenêtre courte invalidée : `data/processed/PROBLEMS_REGISTER_20261212.md` (P0-1, P0-2, P0-4, P0-5, P0-6) ; état courant : `README.md` § « État des exigences — contrôle du 14 décembre 2026 ».
- App et carte : `app.py`, `appliance_compare/app_data.py` (`load_catalog`, opt-in `APPLIANCE_CONFIRMED_ANNOTATIONS`), `appliance_compare/branches.py` (bases de coordonnées, `STORE_NOTICE`), `appliance_compare/showrooms.py` (preuve par capture épinglée), `data/processed/store_coordinates_resolved.json` (portée géocodage).
- Panel programmé : `data/processed/refresh_panel_300.csv` (808 listings, nom historique conservé).
- Run11 provisoire historique (529 groupes exact-key) : `README.md` § « Data phase status » — à citer comme historique, jamais comme état courant.
