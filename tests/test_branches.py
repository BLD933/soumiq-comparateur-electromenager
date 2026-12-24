import unittest
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from appliance_compare.showrooms import retained_showrooms

from appliance_compare.branches import format_distance, parse_manual_coordinates, straight_line_km


class ShowroomEvidenceTests(unittest.TestCase):
    def test_mismatched_address_and_changed_evidence_exclude_only_that_pin(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            captures = []
            for name in ('matching', 'wrong', 'changed'):
                folder = root / 'data/raw' / name / '2026-12-12'
                folder.mkdir(parents=True)
                entity = {'@type': ['Organization', 'Store'], 'name': name, 'url': 'https://shop.example',
                          'address': {'@type': 'PostalAddress', 'streetAddress': '5 Rue A',
                                      'addressLocality': 'Casablanca', 'addressCountry': 'MA'},
                          'geo': {'@type': 'GeoCoordinates', 'latitude': 33.54, 'longitude': -7.68}}
                street = '8 Rue B' if name == 'wrong' else '5 Rue A'
                body = (f'<footer>Showroom {street}, Casablanca</footer>'
                        f'<script type="application/ld+json">{json.dumps(entity)}</script>').encode()
                metadata = json.dumps(dict(response_url='https://shop.example/product', status_code=200,
                                           collected_at_utc='2026-12-12T00:00:00Z', sha256=sha256(body).hexdigest())).encode()
                (folder / 'page.json').write_bytes(metadata)
                (folder / 'page.html').write_bytes(body + b' ' if name == 'changed' else body)
                captures.append((name, name, 'shop.example', 'page', sha256(metadata).hexdigest()))
            with patch('appliance_compare.showrooms._CAPTURES', captures):
                pins = list(retained_showrooms(root))
            self.assertEqual([(r['store_id'], r['latitude'], r['longitude']) for r in pins],
                             [('matching', 33.54, -7.68)])

    def test_resolved_pins_are_revalidated_against_candidates_and_evidence(self):
        import csv as _csv
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data/processed').mkdir(parents=True)
            (root / 'data/raw').mkdir(parents=True)
            page = root / 'data/raw/page.html'
            page.write_text('official', encoding='utf-8')
            with (root / 'data/processed/morocco_store_candidates.csv').open('w', encoding='utf-8', newline='') as stream:
                writer = _csv.DictWriter(stream, fieldnames=['store_id', 'retailer_name', 'store_name', 'city', 'address', 'evidence_level', 'evidence_url'])
                writer.writeheader()
                writer.writerow(dict(store_id='c1', retailer_name='Shop', store_name='Shop Casa', city='Casablanca',
                                     address='1 Rue A', evidence_level='official_retailer',
                                     evidence_url='https://shop.example/stores'))
            payload = {'resolved': [
                dict(store_id='c1', retailer_name='Shop', city='Casablanca', latitude=33.5, longitude=-7.6,
                     basis='official_link_marker', evidence_path='data/raw/page.html',
                     source_url='https://shop.example/stores', checked_at_utc='2026-12-14T00:00:00Z',
                     evidence_sha256=sha256(page.read_bytes()).hexdigest()),
                dict(store_id='c1', retailer_name='Shop', city='Casablanca', latitude=33.5, longitude=-7.6,
                     basis='address_geocode'),
                dict(store_id='ghost', retailer_name='Shop', city='Casablanca', latitude=33.5, longitude=-7.6,
                     basis='address_geocode'),
                dict(store_id='c1', retailer_name='Other', city='Rabat', latitude=33.5, longitude=-7.6,
                     basis='address_geocode'),
            ], 'unresolved': [{'store_id': 'x'}]}
            (root / 'data/processed/store_coordinates_resolved.json').write_text(json.dumps(payload), encoding='utf-8')
            from appliance_compare.showrooms import resolved_showrooms
            pins, unresolved = resolved_showrooms(root)
            self.assertEqual([p['verification_basis'] for p in pins], ['official_link_marker'])
            self.assertEqual(pins[0]['address'], '1 Rue A')
            self.assertEqual(len(unresolved), 1)

    def test_official_frozen_pin_survives_missing_raw_and_unverified_geocode_is_excluded(self):
        import csv as _csv
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data/processed').mkdir(parents=True)
            with (root / 'data/processed/morocco_store_candidates.csv').open('w', encoding='utf-8', newline='') as stream:
                writer = _csv.DictWriter(stream, fieldnames=['store_id', 'retailer_name', 'store_name', 'city', 'address', 'evidence_level', 'evidence_url'])
                writer.writeheader()
                writer.writerow(dict(store_id='c1', retailer_name='Shop', store_name='Shop Casa', city='Casablanca',
                                     address='1 Rue A', evidence_level='official_retailer',
                                     evidence_url='https://shop.example/stores'))
                writer.writerow(dict(store_id='c2', retailer_name='Shop', store_name='Shop Rabat', city='Rabat',
                                     address='2 Rue B', evidence_level='directory_unverified', evidence_url=''))
            payload = {'resolved': [
                dict(store_id='c1', retailer_name='Shop', city='Casablanca', latitude=33.5, longitude=-7.6,
                     basis='retailer_data_coord', evidence_path='data/raw/missing.html',
                     evidence_sha256='0' * 64, source_url='https://shop.example/stores',
                     checked_at_utc='2026-12-14T00:00:00Z'),
                dict(store_id='c2', retailer_name='Shop', city='Rabat', latitude=34.0, longitude=-6.8,
                     basis='address_geocode', query='2 Rue B Rabat', result_label='Somewhere Rabat'),
            ], 'unresolved': []}
            (root / 'data/processed/store_coordinates_resolved.json').write_text(json.dumps(payload), encoding='utf-8')
            from appliance_compare.showrooms import resolved_showrooms
            pins, _unresolved = resolved_showrooms(root)
            self.assertEqual([p['store_id'] for p in pins], ['c1'])
            self.assertEqual(pins[0]['verification_basis'], 'retailer_data_coord')


class ManualCoordinateTests(unittest.TestCase):
    def test_french_comma_and_unicode_minus_are_accepted(self):
        self.assertEqual(parse_manual_coordinates("33,5892", "-7,6298"), (33.5892, -7.6298))
        self.assertEqual(parse_manual_coordinates(" 33.5 ", "\u22127.6"), (33.5, -7.6))
        self.assertEqual(parse_manual_coordinates("90", "180"), (90.0, 180.0))
        self.assertEqual(parse_manual_coordinates("-90", "-180"), (-90.0, -180.0))

    def test_missing_invalid_nonfinite_and_out_of_range_are_rejected(self):
        rejected = [("", "0"), ("33.5", ""), ("abc", "0"), ("33.5.5", "0"),
                    ("91", "0"), ("0", "181"), ("nan", "0"), ("inf", "0"), (None, "0"), ("0", 12)]
        for latitude, longitude in rejected:
            with self.subTest(latitude=latitude, longitude=longitude):
                self.assertIsNone(parse_manual_coordinates(latitude, longitude))


class StraightLineDistanceTests(unittest.TestCase):
    def test_same_point_and_one_equatorial_degree(self):
        self.assertEqual(straight_line_km(33.5, -7.6, 33.5, -7.6), 0.0)
        self.assertAlmostEqual(straight_line_km(0.0, 0.0, 0.0, 1.0), 111.195, delta=0.01)
        self.assertAlmostEqual(straight_line_km(0.0, 0.0, 1.0, 0.0), 111.195, delta=0.01)

    def test_format_distance_uses_metres_then_french_comma_km(self):
        self.assertEqual(format_distance(0.0), "À 0 m à vol d’oiseau")
        self.assertEqual(format_distance(0.85), "À 850 m à vol d’oiseau")
        self.assertEqual(format_distance(12.34), "À 12,3 km à vol d’oiseau")


if __name__ == "__main__":
    unittest.main()
