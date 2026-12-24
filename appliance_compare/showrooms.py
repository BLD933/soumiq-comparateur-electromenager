"""Reviewed physical showrooms published as Store entities in retained retailer HTML."""
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
import csv
import math

from bs4 import BeautifulSoup, SoupStrainer


# Pin the capture sidecar: it binds original URL, UTC timestamp and HTML digest.
# Each record is one showroom, not one store per page carrying the same footer.
_CAPTURES = (
    ('ma_store_cbb4ea9f85ae', 'switch_electro', 'switchelectro.ma',
     '003903_b567bdef43494e9fb7bc316531da56a1',
     '4a5e7b598fc3f8182a54a54eecc8476810005b43be401de3572b2f6cc46f1aeb'),
    ('digitronics_oulfa', 'digitronics', 'digitronics.ma',
     '024044_6fdb085a35284bf5aefe6d9e7c9e0efa',
     '52867b2935e9302ff8bc889a9734f2529be14482600e5f67e356797a4207088e'),
)


def _read_showroom(raw, store_id, retailer, host, stem, digest):
    base = raw / retailer / '2026-12-12' / stem
    meta_path = base.with_suffix('.json').resolve()
    html_path = base.with_suffix('.html').resolve()
    if not all(p.is_relative_to(raw) for p in (meta_path, html_path)):
        return None
    metadata = meta_path.read_bytes()
    if sha256(metadata).hexdigest() != digest:
        return None
    capture = json.loads(metadata)
    source = urlsplit(capture['response_url'])
    if capture['status_code'] != 200 or source.scheme != 'https' or source.hostname != host:
        return None
    page = html_path.read_bytes()
    if sha256(page).hexdigest() != capture['sha256']:
        return None
    soup = BeautifulSoup(page.decode('utf-8'), 'html.parser', parse_only=SoupStrainer(['script', 'footer']))
    footer = ' '.join(soup.footer.stripped_strings) if soup.footer else ''
    stores = []
    for script in soup.select('script[type="application/ld+json"]'):
        if 'GeoCoordinates' not in script.text:
            continue
        entity = json.loads(script.text)
        types = entity.get('@type')
        if isinstance(types, str):
            types = [types]
        if {'ElectronicsStore', 'Store'}.intersection(types):
            stores.append(entity)
    if len(stores) != 1:
        return None
    store = stores[0]
    address, geo = store['address'], store['geo']
    street, city = address['streetAddress'], address['addressLocality']
    lat, lon = geo['latitude'], geo['longitude']
    if (store['url'].rstrip('/') != 'https://' + host or not store['name']
            or address['@type'] != 'PostalAddress' or address['addressCountry'] != 'MA'
            or not street or street not in footer or city != 'Casablanca' or city not in footer
            or 'showroom' not in footer.casefold() or geo['@type'] != 'GeoCoordinates'
            or not (20 <= lat <= 37 and -18 <= lon <= 0)):
        return None
    return dict(store_id=store_id, retailer_id=retailer, retailer_name=store['name'],
                store_name='Showroom Oulfa', city=city, address=street, latitude=lat, longitude=lon,
                checked_at_utc=capture['collected_at_utc'], source_url=capture['response_url'],
                verification_basis='official_store_geo', evidence_sha256=capture['sha256'])


def retained_showrooms(root: Path):
    raw = root.resolve() / 'data/raw'
    for capture in _CAPTURES:
        try:
            row = _read_showroom(raw, *capture)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if row:
            yield row

_OFFICIAL_COORDINATE_BASES = frozenset({
    'official_branch_marker', 'official_link_marker', 'official_store_geo',
    'retailer_data_coord',
})
_APPROXIMATE_GEOCODE_EVIDENCE_LEVELS = frozenset({
    'official_retailer', 'official_manufacturer',
})

def _source_matches(row, candidate):
    def normalize(value):
        return str(value or '').rstrip('/')
    stated = normalize(row.get('source_url'))
    if not stated:
        return False
    urls = [candidate.get('evidence_url'), candidate.get('official_website')]
    urls.extend(str(candidate.get('evidence_urls') or '').split(';'))
    return any(normalize(url) == stated for url in urls if url)

def _retained_evidence_is_current(root, row):
    digest = str(row.get('evidence_sha256') or '')
    if len(digest) != 64 or any(c not in '0123456789abcdefABCDEF' for c in digest):
        return False
    evidence_path = row.get('evidence_path')
    if not isinstance(evidence_path, str) or not evidence_path:
        return False
    evidence = (root / evidence_path).resolve()
    if not evidence.is_relative_to((root / 'data/raw').resolve()):
        return False
    return not evidence.is_file() or sha256(evidence.read_bytes()).hexdigest() == digest.casefold()


def resolved_showrooms(root: Path):
    """Frozen pins from scripts/resolve_store_coordinates.py, re-validated per row.

    Official rows retain their source URL and evidence digest in the frozen record.
    When the retained raw page is present its digest must still match; a clean
    deployment without data/raw can use that frozen, candidate-matched record.
    Approximate geocodes require an official candidate and are never relabelled
    as verified branch coordinates.
    """
    payload_path = root / 'data/processed/store_coordinates_resolved.json'
    if not payload_path.is_file():
        return [], []
    try:
        payload = json.loads(payload_path.read_text(encoding='utf-8'))
        with (root / 'data/processed/morocco_store_candidates.csv').open(encoding='utf-8-sig', newline='') as stream:
            candidates = {r['store_id']: r for r in csv.DictReader(stream)}
    except (OSError, ValueError, KeyError, csv.Error):
        return [], []
    accepted, seen = [], set()
    raw_root = (root / 'data/raw').resolve()
    for row in payload.get('resolved', []):
        try:
            lat, lon = float(row['latitude']), float(row['longitude'])
            candidate = candidates.get(row['store_id'])
            _src = urlsplit(str(row.get('source_url') or ''))
            if _src.scheme != 'https' or not _src.hostname or _src.username or _src.password:
                continue
            if (candidate is None or row['store_id'] in seen or not math.isfinite(lat) or not math.isfinite(lon)
                    or not 20 <= lat <= 37 or not -18 <= lon <= 0):
                continue
            if row['basis'] == 'address_geocode':
                if (row['retailer_name'] != candidate['retailer_name'] or row['city'] != candidate['city']
                        or candidate.get('evidence_level') not in _APPROXIMATE_GEOCODE_EVIDENCE_LEVELS
                        or not str(row.get('query') or '').strip()
                        or not str(row.get('result_label') or '').strip()):
                    continue
                merged = dict(row, store_name=candidate['store_name'], address=candidate['address'],
                              evidence_level=candidate['evidence_level'], verification_basis='address_geocode')
            elif row.get('basis') not in _OFFICIAL_COORDINATE_BASES:
                continue
            else:
                if (row['retailer_name'] != candidate['retailer_name'] or row['city'] != candidate['city']
                        or not _source_matches(row, candidate)
                        or not str(row.get('checked_at_utc') or '').strip()
                        or not _retained_evidence_is_current(root, row)):
                    continue
                merged = dict(row, store_name=candidate['store_name'], address=candidate['address'],
                              evidence_level=candidate['evidence_level'], verification_basis=row['basis'])
        except (OSError, ValueError, TypeError, KeyError):
            continue
        seen.add(row['store_id'])
        accepted.append(merged)
    return accepted, payload.get('unresolved', [])
