"""Extract product image references from retained, hash-associated product pages.

Reads only existing catalog exports and raw captures. Does not fetch the web or
download images. The resulting CSV is a UI hint, not a verified image match or
publication-rights grant.
"""

from __future__ import annotations

import argparse
import csv
from html import unescape
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, SoupStrainer


ROOT = Path(__file__).resolve().parents[1]
_META = re.compile(rb"<meta\b[^>]*>", re.I)
_ATTR = re.compile(rb"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_IMAGE_META = {"og:image": 0, "twitter:image": 1}
_PLACEHOLDER = re.compile(r"(?:^|/)(?:placeholder|og-default|logo|blank|spacer|sprite|icons?)(?:[/._-]|$)", re.I)


def _image_candidates(body: bytes):
    for tag in _META.findall(body[:2_000_000]):
        attrs = {}
        for match in _ATTR.finditer(tag):
            key = match[1].decode("ascii", "ignore").casefold()
            value = match[2] if match[2] is not None else match[3]
            attrs[key] = unescape(value.decode("utf-8", "ignore"))
        key = (attrs.get("property") or attrs.get("name") or "").casefold()
        if key in _IMAGE_META and attrs.get("content", "").strip():
            yield _IMAGE_META[key], attrs["content"].strip()


def _json_ld_images(body: bytes, page_url: str):
    soup = BeautifulSoup(body, "html.parser", parse_only=SoupStrainer("script"))
    stack = []
    for script in soup.find_all("script"):
        if str(script.get("type", "")).casefold() != "application/ld+json":
            continue
        try:
            data = json.loads(script.get_text())
        except (ValueError, TypeError):
            continue
        stack.append(data)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        kind = node.get("@type")
        if kind == "Product" or (isinstance(kind, list) and "Product" in kind):
            image = node.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            if isinstance(image, dict):
                image = image.get("url") or image.get("contentUrl")
            if isinstance(image, str) and image.strip():
                yield urljoin(page_url, image.strip()), "json-ld-product"
        stack.extend(value for key, value in node.items() if key != "image" and isinstance(value, (dict, list)))


def clean_image_url(raw_url: str, page_url: str) -> str | None:
    try:
        url = urljoin(page_url, raw_url)
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or len(url) > 2048 or _PLACEHOLDER.search(parsed.path)):
        return None
    return url


def extract_image_url(body: bytes, page_url: str) -> tuple[str, str] | None:
    """Best candidate from Open Graph, Twitter, then a Product JSON-LD node."""
    for _, raw_url in sorted(_image_candidates(body)):
        url = clean_image_url(raw_url, page_url)
        if url:
            return url, "og:image"
    for raw_url, basis in _json_ld_images(body, page_url):
        url = clean_image_url(raw_url, page_url)
        if url:
            return url, basis
    return None


def resolve_raw_path(raw_path: str, raw_root: Path) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path)
    if not path.is_absolute():
        parts = path.parts
        relative = Path(*parts[2:]) if parts[:2] == ("data", "raw") else path
        path = raw_root.resolve() / relative
    resolved = path.resolve()
    if not resolved.is_relative_to(raw_root.resolve()) or not resolved.is_file():
        return None
    return resolved


def extract_catalog_images(catalog_path: Path, raw_root: Path, output_path: Path) -> dict[str, int]:
    with catalog_path.open(encoding="utf-8-sig", newline="") as stream:
        offers = list(csv.DictReader(stream))
    rows, missing, filtered = [], 0, 0
    for offer in offers:
        page_url = offer.get("product_url", "")
        path = resolve_raw_path(offer.get("raw_path", ""), raw_root)
        if path is None:
            missing += 1
            continue
        found = extract_image_url(path.read_bytes(), page_url)
        if not found:
            filtered += 1
            continue
        image_url, basis = found
        rows.append({
            "listing_id": offer["listing_id"],
            "retailer_id": offer["retailer_id"],
            "image_url": image_url,
            "image_host": urlsplit(image_url).hostname or "",
            "source_page_url": page_url,
            "source_raw_path": offer.get("raw_path", ""),
            "basis": basis,
        })
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else
                                ["listing_id", "retailer_id", "image_url", "image_host",
                                 "source_page_url", "source_raw_path", "basis"])
        writer.writeheader()
        writer.writerows(rows)
    return {"offers": len(offers), "images": len(rows), "no_raw_capture": missing, "no_image_metadata": filtered}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=ROOT / "data/processed/run14_catalog/primary_offer_listings.csv")
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    catalog = args.catalog
    output = args.output or catalog.with_name("product_images.csv")
    if not args.raw_root.is_dir():
        parser.error(f"Missing retained capture root: {args.raw_root}")
    result = extract_catalog_images(catalog, args.raw_root, output)
    print(json.dumps(dict(result, output=str(output)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
