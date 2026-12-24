"""Send historical data request emails to Moroccan price comparators.

Based on the pattern in ~/mycareer/script.py but adapted for data requests.
Sends to contact@leprix.ma and contact@toko.ma requesting historical price
data export for the EHTP Data Science capstone project.

Usage:
    export mypassword='your-gmail-app-password'
    python scripts/request_historical_data.py --dry-run   # preview only
    python scripts/request_historical_data.py              # send for real

Requires:
    - mypassword environment variable (Gmail app password)
    - Network access to smtp.gmail.com:465
"""

from __future__ import annotations

import os
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

SENDER_EMAIL = "mohammedbouloud2006@gmail.com"
SENDER_PASSWORD = os.getenv("mypassword")
SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 465

SENDER_ADDRESS = (
    "EHTP Casablanca, Route d'El Jadida, B.P. 8108, Oasis, Casablanca, Maroc"
)

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"

# Recipients: (email, name, subject, body)
RECIPIENTS = [
    (
        "contact@leprix.ma",
        "leprix.ma",
        "Demande d'export de données historiques prix électroménager — Projet académique EHTP",
        """Bonjour,

Nous préparons un projet académique de Data Science/GIS à l'EHTP (École Hassania des Travaux Publics), consacré à la comparaison de produits électroménagers au Maroc et à l'étude des baisses de prix d'au moins 10 % sur 15 jours.

Nous utilisons déjà votre site leprix.ma comme référence pour les prix actuels d'électroménager au Maroc (352 produits gros électroménager, 27 vendeurs, prix mis à jour quotidiennement).

Pour notre projet, nous avons besoin de données historiques horodatées sur une période d'au moins 15 jours consécutifs, afin de construire des étiquettes de baisse de prix (variable cible : baisse ≥ 10 % dans l'intervalle ]t ; t+15 jours]).

Pouvez-vous nous fournir :

1. Un export CSV/JSON ou une API contenant, pour chaque produit :
   - Identifiant produit stable / référence / SKU
   - Marque, catégorie, caractéristiques techniques
   - Prix TTC en MAD par vendeur
   - Date et heure de chaque relevé (avec fuseau horaire)
   - Disponibilité (en stock / rupture)
   - URL du produit sur votre site et URL du marchand

2. La période couverte par votre historique (depuis quand, fréquence de mise à jour, jours manquants)

3. Les droits d'utilisation : stockage local, analyse académique, publication sur dépôt GitHub public, présentation de résultats dérivés. Si seule une partie est permise, nous respecterons cette limite.

Notre échéance de remise est avant le 12 décembre 2026. Un petit échantillon autorisé suffirait pour commencer ; nous ne présumons pas qu'un volume de 500 à 1 000 produits avec 15 jours d'historique existe.

Aucun accès privilégié ni donnée personnelle n'est demandé.

Cordialement,
Mohammed Bouloud et Maryam EL HAJJY
Étudiants EHTP — Projet Capstone Data Science 2026""",
    ),
    (
        "contact@toko.ma",
        "Toko.ma",
        "Demande d'export de données historiques prix — Projet académique EHTP",
        """Bonjour,

Nous préparons un projet académique de Data Science/GIS à l'EHTP (École Hassania des Travaux Publics), consacré à la comparaison de produits électroménagers au Maroc et à l'étude des baisses de prix d'au moins 10 % sur 15 jours.

Nous avons observé que Toko.ma propose un Baromètre des Prix avec historique des prix, moyennes sur 30 jours, et détection de baisses de prix. Ce service correspond exactement aux données dont nous avons besoin pour notre projet.

Pour notre projet, nous avons besoin de données historiques horodatées sur une période d'au moins 15 jours consécutifs, afin de construire des étiquettes de baisse de prix (variable cible : baisse ≥ 10 % dans l'intervalle ]t ; t+15 jours]).

Pouvez-vous nous fournir :

1. Un export CSV/JSON ou une API contenant, pour chaque produit :
   - Identifiant produit stable / référence / SKU
   - Marque, catégorie, caractéristiques techniques
   - Prix TTC en MAD par vendeur
   - Date et heure de chaque relevé (avec fuseau horaire)
   - Disponibilité (en stock / rupture)
   - URL du produit sur votre site

2. La période couverte par votre historique (depuis quand, fréquence de mise à jour, jours manquants)

3. Les droits d'utilisation : stockage local, analyse académique, publication sur dépôt GitHub public, présentation de résultats dérivés. Votre CGU (article 5) interdit l'extraction automatisée sans autorisation écrite préalable — cette demande vise précisément à obtenir cette autorisation pour un usage académique limité.

Notre échéance de remise est avant le 12 décembre 2026. Un petit échantillon autorisé suffirait pour commencer.

Aucun accès privilégié ni donnée personnelle n'est demandé.

Cordialement,
Mohammed Bouloud et Maryam EL HAJJY
Étudiants EHTP — Projet Capstone Data Science 2026""",
    ),
]


def send_email(to_email: str, to_name: str, subject: str, body: str) -> bool:
    """Send a single email via Gmail SMTP_SSL."""
    msg = MIMEMultipart("alternative")
    msg["From"] = SENDER_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject

    # Simple plain-text body; HTML not needed for this request
    msg.attach(MIMEText(body, "plain", "utf-8"))

    if DRY_RUN:
        print(f"[DRY RUN] Would send to {to_name} <{to_email}>")
        print(f"  Subject: {subject}")
        print(f"  Body length: {len(body)} chars")
        print()
        return True

    with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        server.sendmail(SENDER_EMAIL, to_email, msg.as_string())

    return True


def main() -> None:
    if not SENDER_PASSWORD and not DRY_RUN:
        print("ERROR: mypassword env var not set.")
        print("  export mypassword='your-gmail-app-password'")
        return

    print(f"Mode: {'DRY RUN' if DRY_RUN else 'LIVE SEND'}")
    print(f"Sender: {SENDER_EMAIL}")
    print(f"Recipients: {len(RECIPIENTS)}")
    print()

    for email, name, subject, body in RECIPIENTS:
        try:
            send_email(email, name, subject, body)
            print(f"Sent to {name} <{email}>")
        except smtplib.SMTPAuthenticationError:
            print(f"Authentication failed for {email}. Check mypassword.")
            break
        except smtplib.SMTPRecipientsRefused:
            print(f"Recipient refused: {email}")
        except Exception as exc:
            print(f"Failed to send to {email}: {exc}")
        time.sleep(2)  # small delay between sends

    print("Done.")


if __name__ == "__main__":
    main()
