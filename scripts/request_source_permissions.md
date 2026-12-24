# Data access request checklist

Current gate: **failed**. Existing retailer sources remain disabled under the project policy until collection and intended reuse are verified. An explicit public data licence can satisfy reuse requirements; a separate written exception is needed where published terms do not permit the intended use. Public access or robots allowance alone is not a publication licence.

Ask each retailer separately, using its contact channel documented on its official site:

- **Electroplanet / DIGIBAY SA** — request written permission to automate collection. Current CGU prohibit automated collection/scraping and copying/reuse without authorization: https://www.electroplanet.ma/conditions-generales-d-utilisation.html
- **Jumia Maroc** — request written consent to automated extraction and retention. `robots.txt` allows a clearly identified bot below 200 requests/minute, but marketplace CGU require express written consent for systematic collection and forbid reuse absent rights: https://www.jumia.ma/robots.txt and https://www.jumia.ma/fragment/contents/sp-conditions/?lang=fr
- **Marjane Group** — request written permission for product pages and repository retention. Public robots rules do not grant content-reuse rights; legal notice limits reproduction to personal, private use: https://www.marjane.ma/robots.txt and https://www.marjane.ma/who-are-we/legal-mention?cart=true
- **Biougnach Équipements SARL** — request written permission for automated extraction and retaining product data. Published licence is limited to access/navigation/site use, non-sublicensable; content and database protected: https://www.biougnach.ma/site/legal
- **Carrefour Maroc / Label'Vie SA** — do not automate: published CGU ban robots/spiders for extraction and restrict reuse to personal, non-commercial use. Only ask for an exception if this retailer is still needed: https://carrefour.ma/mentions-legales
- **Cosmos Electro** — first confirm an official product-catalogue URL and contact the retailer. A business-directory listing is not a product data source: https://www.kerix.net/en/annuaire-entreprise/cosmos-electro

Ask ChofPrix for a research-use data export or license, including listing-level source URL, merchant/seller identity, price, availability, and each observed timestamp. Public example records show two dated offers for one air fryer, one marked unavailable; this is not sufficient 15-day daily coverage. Citation permission does not authorize bulk copying: https://www.chofprix.ma/mentions-legales and https://www.chofprix.ma/produit/beko-frl3374b-air-fryer-digitale-7-6l

A source becomes eligible after permission or an explicit applicable licence is recorded, intended retention/publication is covered, and field inspection confirms stable product identifiers, price, seller and availability semantics. Then update `config/sources.toml`, constrain request rate to the applicable allowance, implement that source's parser, and run the narrow collection pilot. Do not add credentials here.

## Ready-to-send research export request

Status: **draft only; not sent**. Send separately to `contact@chofprix.ma` and `contact@prixmaroc.org`. ChofPrix's address was verified on its live legal page on 2026-12-01. Prix Maroc's address and API claim appear in search-indexed copies of its official about page; direct requests failed with DNS/timeout errors, so its current reachability remains unverified.

- https://www.chofprix.ma/mentions-legales
- https://prixmaroc.org/fr/about

**Objet : Demande de données électroménager pour projet académique EHTP**

Bonjour,

Nous préparons un projet académique de Data Science/GIS à l’EHTP, consacré à la comparaison de produits électroménagers au Maroc et à l’étude des baisses de prix d’au moins 10 % sur 15 jours.

Proposez-vous un export CSV/JSON ou une API documentée permettant une réutilisation académique de vos relevés ? Nous visons, si votre couverture le permet, 500 à 1 000 produits avec des offres comparables d’au moins deux enseignes marocaines. Un petit échantillon autorisé suffirait pour commencer ; nous ne présumons pas que ce volume ou un historique quotidien existent.

Champs utiles : identifiant produit/offre stable, marque, modèle ou référence, catégorie, caractéristiques de variante, enseigne et vendeur, URL produit d’origine, prix TTC en MAD hors livraison et coupons, disponibilité, promotion connue, date/heure de chaque relevé avec fuseau, provenance et méthode de collecte. Les prix barrés seraient conservés uniquement comme information marketing, jamais comme historique.

Pour étudier des fenêtres de 15 jours, pouvez-vous préciser la période disponible, la fréquence réelle, les jours manquants et la distinction entre indisponibilité et échec de collecte ? Merci de ne pas combler les relevés manquants par des valeurs reconduites sans les signaler.

Merci de préciser séparément les droits accordés pour : stockage local de l’export, analyse et apprentissage académiques, publication du jeu de données sur un dépôt GitHub public, présentation de résultats dérivés et affichage de prix sur une application pédagogique. Si seule une partie est permise, nous respecterons cette limite et garderons les données non publiables hors dépôt public. Quelles attribution, durée de conservation, limites d’accès et conditions des marchands sources devons-nous respecter ?

Notre échéance de remise est avant le 12 décembre 2026. Une licence publique applicable, une autorisation écrite ou un refus explicite nous aiderait à fixer un périmètre réaliste. Aucun accès privilégié ni donnée personnelle n’est demandé.

Cordialement,
Mohammed Bouloud et Maryam EL HAJJY

## Additional discovery results — not approved integrations

- Prix Maroc advertises an open API for researchers and price histories in search-indexed official about-page content. Direct fetches failed with DNS/timeout errors; neither an operational API endpoint nor dataset redistribution licence was verified. Ask for both before ingestion. Source: https://prixmaroc.org/fr/about
- Taman explicitly permits attribution-based reuse of its published aggregate indices. Its documented exports are indices and counts, not merchant-level appliance offers; methodology carries missing prices forward for up to seven days. Do not substitute it for observed daily minima or product history. Source: https://karimiddouch.org/taman/
- BonMaroc's legal page prohibits substantial reproduction without agreement; no appliance dataset licence established. Source: https://bonmaroc.com/mentions-legales/
- `HybridEcomPricePlatform/analytics` GitHub metadata reports no repository licence. Published analytics claims do not establish dataset availability or redistribution rights. Source: https://api.github.com/repos/HybridEcomPricePlatform/analytics

No new retailer selected, no provider email sent, and no product dataset imported during this discovery step.
