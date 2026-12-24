"""Offline security-shape checks for Streamlit URL inputs."""
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("soumiq_app", ROOT / "app.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class NavigationTests(unittest.TestCase):
    def test_disabled_fiche_parameter_is_not_safe(self):
        self.assertIs(app.safe_fiche_parameter('{"retailer": "x", "query": ""}'), False)
        self.assertIs(app.safe_fiche_parameter('ems_123'), True)
        self.assertIs(app.safe_fiche_parameter('x' * 65), False)
        self.assertIs(app.safe_fiche_parameter('x' * 64), True)
        self.assertIs(app.safe_fiche_parameter('ems_123"'), False)


if __name__ == "__main__":
    unittest.main()
