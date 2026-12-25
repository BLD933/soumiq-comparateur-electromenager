"""Observation age and price-evidence separation; synthetic shopper fixtures."""

from datetime import date
import unittest
from unittest import mock

from bs4 import BeautifulSoup

from appliance_compare.presentation import identity, observation, observation_age, product_title
from appliance_compare.shortlist import _spec_rows
from tests.test_app import listing


class ShopperPresentationTests(unittest.TestCase):
    def test_observation_age_boundaries_and_invalid_dates(self):
        today = date(2026, 12, 25)
        for day, expected in ((25, 0), (24, 1), (18, 7), (17, 8), (11, 14), (4, 21), (26, None)):
            with self.subTest(day=day):
                row = listing("a", "one", observed_at_utc=f"2026-12-{day:02d}T12:00:00Z")
                self.assertEqual(observation_age(row, today), expected)
        for value in ("", None, "invalid", "2026-02-30"):
            with self.subTest(value=value):
                self.assertIsNone(observation_age(dict(observed_at_utc=value), today))

    @mock.patch("appliance_compare.presentation.datetime")
    def test_observation_never_claims_current_stock(self, clock):
        clock.now.return_value.date.return_value = date(2026, 12, 25)
        row = listing("a", "one")
        text = observation(row)
        self.assertIn("Relevé le 04/12/2026 UTC", text)
        self.assertIn("il y a 21 jours", text)
        self.assertIn("Disponible au relevé", text)
        self.assertIn("ancienneté inconnue", observation(dict(row, observed_at_utc="invalid")))
        self.assertIn("aujourd’hui", observation(dict(row, observed_at_utc="2026-12-25T12:00:00Z")))
        self.assertIn("il y a 1 jour", observation(dict(row, observed_at_utc="2026-12-24T12:00:00Z")))

    @mock.patch("appliance_compare.presentation.datetime")
    def test_cheaper_similar_offer_cannot_become_headline(self, clock):
        from app import show_price_card
        clock.now.return_value.date.return_value = date(2026, 12, 25)
        expensive = listing("a", "one", price_mad_cents="200000")
        cheap = listing("b", "two", price_mad_cents="150000")
        lead = listing("c", "three", price_mad_cents="10000")
        card = {"selected": cheap, "members": [expensive, cheap], "possible": [lead]}
        with mock.patch("app.st") as ui:
            show_price_card(card, "fixture", {"provisional_prices": {}})
        html = BeautifulSoup(ui.html.call_args.args[0], "html.parser")
        self.assertEqual(html.select_one(".price-line.best .amount").text, "1 500 MAD")
        self.assertEqual(html.select_one(".price-heading").text, "Plus bas prix au relevé")
        self.assertEqual(html.select_one(".similar-prices .amount").text, "100 MAD")
        self.assertNotIn("good", html.select_one(".price-line.best .amount").get("class", []))
        self.assertIn(identity(cheap), html.select_one(".model-reference").text)
        self.assertIn("Offre similaire", html.select_one(".similar-prices").text)
        self.assertNotIn("Équivalence non confirmée. Hors calcul du meilleur prix.", html.text)
        self.assertNotIn("Offres similaires · à vérifier", html.text)
        self.assertNotIn("Relevé le", html.text)
        self.assertNotIn("il y a", html.text)
        self.assertNotIn("prix confirmé", html.text)

    @mock.patch("appliance_compare.presentation.datetime")
    def test_warning_starts_after_seven_days_without_hiding_price(self, clock):
        from app import price_heading, price_line
        clock.now.return_value.date.return_value = date(2026, 12, 25)
        row = listing("a", "one", observed_at_utc="2026-12-18T12:00:00Z")
        self.assertEqual(price_heading([row, row]), "Meilleur prix observé")
        self.assertIn("good", BeautifulSoup(price_line(row, best=True), "html.parser").select_one(".amount")["class"])
        row["observed_at_utc"] = "2026-12-17T12:00:00Z"
        self.assertEqual(price_heading([row, row]), "Plus bas prix au relevé")
        self.assertEqual(price_heading([row]), "Dernier prix observé")
        self.assertIn("1 234,50 MAD", price_line(row, best=True))
        self.assertNotIn("good", BeautifulSoup(price_line(row, best=True), "html.parser").select_one(".amount")["class"])

    def test_readable_title_preserves_separate_full_identity_and_missing_specs(self):
        row = listing("a", "one", reference="MODEL900X-W", raw_energy_class="", prepared_capacity="")
        self.assertEqual(product_title(row), "EXAMPLE — Lave-linge")
        self.assertEqual(identity(row), "EXAMPLE MODEL900X-W")
        cells = dict(_spec_rows([row]))
        self.assertEqual(cells["Capacité"], ["Non renseigné"])
        self.assertEqual(cells["Classe d’énergie"], ["Non renseigné"])
        self.assertEqual(product_title(dict(row, prepared_category="unknown")), identity(row))


if __name__ == "__main__":
    unittest.main()
