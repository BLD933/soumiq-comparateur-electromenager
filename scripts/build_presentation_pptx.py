"""Build the editable Soutenance_EHTP_2026.pptx (13 slides, 16:9).

Content aligned with soutenance.tex / Soutenance_EHTP_2026.pdf:
data phase complete, 535 rule-validated products, shipped matching model and
external15 v5 price model in MAD, interpretation, deployment and limits.
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
NAVY = RGBColor(0x1B, 0x2A, 0x4A)
TEAL = RGBColor(0x0E, 0x7C, 0x7B)
GOLD = RGBColor(0xC9, 0x8A, 0x1B)
CORAL = RGBColor(0xC0, 0x39, 0x2B)
GRAY = RGBColor(0x55, 0x5F, 0x6D)
LIGHT = RGBColor(0xEE, 0xF3, 0xF6)

SLIDES = [
    ("SoumIQ — Comparateur intelligent des prix d'électroménager", [
        "Tâche A : appariement de fiches entre enseignes marocaines",
        "Tâche B : baisse de prix ≥ 10 % dans les 15 jours",
        "Mohammed Bouloud · Maryam EL HAJJY — Capstone Data Science GIS, EHTP",
        "Application : comparateur-electromenager-jagerwbzvziutucregdalv.streamlit.app",
        "Vérifiée en navigateur le 20/12/2026 ; sonde HTTP 200 le 24/12/2026",
    ]),
    ("CRISP-DM 1 · Compréhension métier", [
        "Deux cibles supervisées : même produit oui/non ; baisse ≥ 10 % sous 15 jours oui/non",
        "Un négatif 15 jours exige 15 minima quotidiens valides ; fenêtre incomplète = inconnu",
        "Cible du sujet : 500–1 000 produits multi-enseignes avec prix, ≥ 3 modèles, CV, interprétation",
        "Six phases : métier → données → préparation → modélisation → évaluation → déploiement",
    ]),
    ("CRISP-DM 2 · Données — phase terminée le 24/12/2026", [
        "Run14 : 3 165 listings, 9 678 observations, 13 enseignes (dernière observation 22/12/2026)",
        "Export : 2 909 dans le périmètre, 2 303 acceptées, 1 486 offres utilisables, 606 quarantaines",
        "535 produits multi-enseignes validés par règle (13 catégories ; 316 ≥ 3 enseignes)",
        "125 produits confirmés par revue humaine — la validation par règle n'est pas une gold humaine",
        "Validation build_snapshot --check : OK ; huit tables run14 exportées en CSV",
    ]),
    ("CRISP-DM 3 · Collecte gouvernée", [
        "Bot identifié, robots.txt consulté, arrêt de l'hôte sur HTTP 403/429",
        "Electroplanet (403 Cloudflare) et Marjane (CGU) exclus sans contournement ; Jumia marketplace couvert",
        "HTML brut horodaté conservé et hash-vérifié pour le backfill des parseurs corrigés",
        "Limite : données brutes locales sous data/raw (non redistribuées)",
    ]),
    ("CRISP-DM 3 · Préparation", [
        "Normalisation marque, catégorie, référence, capacité et attributs de variante",
        "Trois états par attribut : égal / conflit / inconnu — un conflit exclut la variante",
        "Prix en centimes MAD ; disponible + prix > 0 = offre utilisable",
        "Séparation stricte : produits canoniques, listings, observations, magasins",
        "Devise unique MAD ; panneau external15 converti et dédupliqué au minimum quotidien",
    ]),
    ("CRISP-DM 4–5 · Appariement — protocole", [
        "535 produits validés par règle (534 utilisés) → 4 166 paires : 2 083 positives / 2 083 négatives dures",
        "Validation croisée groupée par familles + test tenu sur familles disjointes",
        "TF-IDF, seuils et prétraitements ajustés dans l'entraînement seulement",
        "Étude historique run14 v2 (442 groupes, 1 218 paires) : autre population, non additionnée",
    ]),
    ("CRISP-DM 4–5 · Appariement — résultats et interprétation", [
        "TF-IDF cosinus : CV F1 0,830 ; test F1 0,739 ; P/R 0,879/0,638",
        "Régression logistique (expédiée) : CV F1 0,985 ; test F1 0,970 ; P/R 0,993/0,949 ; ROC-AUC 0,992",
        "HistGradientBoosting : CV F1 0,984 ; test F1 0,970 ; P/R 0,988/0,952",
        "Interprétation : décomposition linéaire exacte + permutation ; reference_equal 1er (4,81 ; 1,27)",
        "Sous-ensemble reconstruit (2 858 paires / 441 produits) : exports scoped partiellement absents",
        "Ces scores mesurent l'accord avec la règle automatisée, pas une gold humaine",
    ]),
    ("CRISP-DM 4–5 · Prévision 15 jours — modèle v5 (MAD)", [
        "Panneau MAD : 15 850 minima quotidiens, 19 produits, 15 470 fenêtres complètes, 2 418 positives",
        "Vote régularisé RF+ET+LR calibré, choisi parmi 6 candidats (AP CV 0,332), seuil 0,20",
        "Holdout chronologique : 4 359 lignes (797 positives) — AP 0,409, ROC-AUC 0,710, F1 0,444",
        "Précision 0,416, rappel 0,476, exactitude 0,782, Brier 0,129 ; rejeu MAD : 4 345 lignes",
        "Importance permutation : price_vs_alltime_max (0,016), prev_drop_depth_15 (0,013)",
        "Limites : 19 produits, ni stock ni taxe, panneau harmonisé ; aucune recommandation achat/attente",
    ]),
    ("CRISP-DM 5 · Cas durs (étude modèle run14 v2)", [
        "A — même référence, spécification en conflit : 92/94 corrects, 2 faux positifs",
        "B — références proches : 2 249/2 256 corrects ; C — référence absente : 0/2 822 positifs",
        "D — format de référence seul différent : 9/9",
        "Étiquettes de cas durs provisoires construites par règles — elles bornent le modèle historique",
    ]),
    ("CRISP-DM 6 · Application déployée", [
        "Six espaces acheteur : Accueil, Catalogue, Comparateur, Prévisions, Magasins, Favoris",
        "Plus Démo 15 jours et Méthodologie en mode recherche",
        "Page produit : offres datées, historique, simulateur arithmétique et prévision 15 jours v5 séparée",
        "Prévisions / Démo 15 jours : rejeu historique du panneau MAD (4 345 cas, seuil 0,20)",
        "Comparateur transparent jusqu'à 3 appareils ; aucun modèle de qualité inventé",
        "Public : vérifié en navigateur le 20/12/2026 ; HTTP 200 le 24/12/2026",
    ]),
    ("CRISP-DM 6 · Carte géospatiale", [
        "74 adresses affichées (couverture partielle) : repères publiés et géocodages approximatifs étiquetés",
        "Marqueur officiel vérifié disponible sans data/raw via verified_store_frozen.json",
        "Filtres ville / enseigne, géolocalisation optionnelle, liste synchronisée",
        "Un pin n'est pas un stock : les prix en ligne ne prouvent ni prix ni disponibilité en agence",
    ]),
    ("Évaluation globale · Bilan au 24 décembre 2026", [
        "Données terminées : 3 165 listings, 9 678 observations, 535 produits validés par règle",
        "Appariement : CV F1 0,985, test F1 0,970 ; interprétation du modèle expédié livrée",
        "Prix 15 jours : panneau MAD, holdout AP 0,409, ROC-AUC 0,710, F1 0,444",
        "Qualité : CI ajoutée, snapshot --check OK, tables exportées, marqueur vérifié gelé",
        "Réserves : dépôt distant à trancher, recheck ciblé en échec, Teams et minutage non vérifiés",
    ]),
    ("Conclusion — ce que nous affirmons et refusons", [
        "Application vérifiée, comparateur transparent, carte 74 adresses, prévision exploratoire séparée",
        "Catalogue run14 audité ; 535 produits validés par règle, sans confirmation humaine indépendante",
        "Appariement évalué en CV groupée ; interprétation où reference_equal domine",
        "Nous refusons : un F1 = 1 vendu comme exactitude, un stock lu dans une carte, une gold humaine inventée",
        "Merci — vos questions sont les bienvenues",
    ]),
]


def add_slide(prs: Presentation, title: str, bullets: list[str], number: int, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    # top rule
    bar = slide.shapes.add_shape(1, Inches(0.6), Inches(0.35), Inches(12.1), Inches(0.06))
    bar.fill.solid(); bar.fill.fore_color.rgb = TEAL; bar.line.fill.background()
    title_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(12.1), Inches(0.8))
    tf = title_box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = title
    p.font.size = Pt(28 if number > 1 else 34)
    p.font.bold = True
    p.font.name = "Liberation Sans"
    p.font.color.rgb = NAVY
    body = slide.shapes.add_textbox(Inches(0.75), Inches(1.5), Inches(11.8), Inches(5.0))
    body_tf = body.text_frame
    body_tf.word_wrap = True
    for i, text in enumerate(bullets):
        para = body_tf.paragraphs[0] if i == 0 else body_tf.add_paragraph()
        para.text = "• " + text
        para.font.size = Pt(20 if len(bullets) <= 4 else 17)
        para.font.name = "Liberation Sans"
        para.font.color.rgb = NAVY if i == 0 else GRAY
        para.space_after = Pt(10)
    # footer
    foot = slide.shapes.add_textbox(Inches(0.6), Inches(6.95), Inches(12.1), Inches(0.3))
    ftf = foot.text_frame
    fp = ftf.paragraphs[0]
    fp.text = f"EHTP — SoumIQ, capstone Data Science GIS    ·    {number} / {total}"
    fp.font.size = Pt(11)
    fp.font.name = "Liberation Sans"
    fp.font.color.rgb = GRAY
    # thin accent square
    accent = slide.shapes.add_shape(1, Inches(0.25), Inches(6.95), Inches(0.15), Inches(0.25))
    accent.fill.solid(); accent.fill.fore_color.rgb = GOLD; accent.line.fill.background()


def main() -> int:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    total = len(SLIDES)
    for number, (title, bullets) in enumerate(SLIDES, start=1):
        add_slide(prs, title, bullets, number, total)
    out = ROOT / "Soutenance_EHTP_2026.pptx"
    prs.save(out)
    print(f"wrote {out} ({total} slides)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
