"""Reversible scope filtering and unlabelled cross-retailer review candidates.

These are review aids, not matching predictions, validated products or splits.
Raw values are retained; no source catalog, canonical assignment or label changes.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import re
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.neighbors import NearestNeighbors

from appliance_compare.normalize import normalize_reference, normalize_text


RULE_VERSION = "matching_review_v2"
CORE_CATEGORIES = ("refrigerator", "dishwasher", "oven", "washing_machine")
_ADDITIONAL = {
    "air_fryer": r"air ?fr(?:y|ay)(?:ers?)?|friteuses? (?:a air|sans huile)|easy fry",
    "coffee_machine": r"cafetieres?|machines? (?:a |de )?(?:cafe|expresso|espresso)|coffee makers?",
    "vacuum_cleaner": r"aspirateurs?|vacuum cleaners?",
    "microwave": r"micro ?ondes?|microwaves?",
    "blender": r"blenders?|mixeurs?|mixers?",
    "iron": r"fers? (?:a repasser|vapeur)|centrales? vapeur|steam irons?",
    "cooktop": r"(?:plaques?|tables?) (?:de cuisson|a induction|a gaz|vitroceramique)|cooktops?|hobs?",
    "air_conditioner": r"climatiseurs?|air conditioners?|climatisation|clim split",
    "freezer": r"congelateurs?|freezers?",
}
EXPANDED_CATEGORIES = (*CORE_CATEGORIES, *_ADDITIONAL)
_EXTRA_PATTERNS = [(name, re.compile(rf"\b(?:{pattern})\b")) for name, pattern in _ADDITIONAL.items()]
_CATEGORIES = (
    ("refrigerator", r"\b(?:refrigerateurs?|frigos?|refrigerators?)\b"),
    ("washing_machine", r"\b(?:lave linges?|machines? a laver|washing machines?)\b"),
    ("dishwasher", r"\b(?:lave vaisselles?|dishwashers?)\b"),
    ("cooker", r"\b(?:cuisinieres?|cookers?)\b"),
    ("oven", r"\b(?:fours?|ovens?)\b"),
)
_CATEGORY_PATTERNS = [(name, re.compile(pattern)) for name, pattern in _CATEGORIES]
_CONDITION = re.compile(r"\b(?:reconditionne\w*|occasion|open box|refurbished|deball\w*|exposition)\b")
_BUNDLE = re.compile(r"\b(?:pack|bundle|lot de|ensemble de)\b|\s\+\s")
_ACCESSORY = re.compile(r"^(?:accessoires?|filtres?|joints?|housses?|paniers?|tuyaux|kits?|resistances?|moteurs?|pompes?|pieces?|supports?|tablettes?|portes?|raccords?)(?:$| )")


def is_accessory_title(value: str | None) -> bool:
    """Recognize clearly accessory-led titles before they enter the appliance UI."""
    return bool(_ACCESSORY.match(normalize_text(value) or ""))
_MICROWAVE = re.compile(r"\b(?:micro ondes?|microwaves?)\b")
_BRANDS = (
    "arthur martin", "la germania", "golden star", "general electric",
    "electrolux", "schneider", "whirlpool", "rosieres", "indesit",
    "samsung", "hisense", "brandt", "ariston", "bompani", "sharp",
    "bosch", "haier", "candy", "daiko", "midea", "siera", "beko",
    "teka", "fagor", "far", "ocean", "aeg", "tcl", "lg",
    "taurus", "kelon", "revolution", "active chef", "echolink", "royal", "general",
)
_EXTRA_BRANDS = (
    "philips", "moulinex", "tefal", "braun", "delonghi", "franke", "kenwood", "dyson",
    "rowenta", "krups", "nespresso", "russell hobbs", "ninja", "techwood", "solac", "lacor",
    "sencor", "xiaomi", "hoover", "gree", "carrier", "daikin", "goldvision", "panasonic",
)
_OUT_OF_SCOPE = re.compile(r"\b(?:friteuses?|air fryers?|air frayers?|aspirateurs?|bouilloires?|cafeti[eè]res?|mixeurs?|blenders?|grille pains?|fers? a repasser|eviers?|hottes?|televiseurs?|tv|climatiseurs?|cameras?|cocottes?|poeles?|casques?|barbeques?|barbecues?|congelateurs?|seche linges?)\b")
_SPELLINGS = {"golden star": "golden ?star", "delonghi": "de ?longhi", "goldvision": "gold ?vision"}
_BRAND_PATTERNS = [(brand, re.compile(r"\b" + _SPELLINGS.get(brand, re.escape(brand)) + r"\b"))
                   for brand in (*_BRANDS, *_EXTRA_BRANDS)]
_REFERENCE_TOKEN = re.compile(r"[a-z0-9]+(?:[-./][a-z0-9]+)*")
_SPEC_TOKEN = re.compile(r"(?:\d+(?:[.,]\d+)?(?:kg|g|ml|l|litres?|cm|mm|w|watts?|kw|btu|btuh|tr|trs|rpm|couverts?|programmes?|feux|portes?|bars?|vitesses?|pieces?|fonctions?|places?|volts?|hz|db|en\d+|in\d+)|\d+(?:x\d+)+(?:cm|mm)?|(?:serie|classe|ref|sku|model|modele)\d+)")
_CAPACITY = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(kg|litres?|l|couverts?)\b")
_DUAL_CAPACITY = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*/\s*\d+(?:[.,]\d+)?\s*kg\b"
    r"|\b\d+(?:[.,]\d+)?\s*kg\s*[-/]\s*\d+(?:[.,]\d+)?\s*kg",
    re.IGNORECASE,
)
_FINISHES = {
    "blanc": "white", "blanche": "white", "white": "white",
    "noir": "black", "noire": "black", "black": "black",
    "gris": "grey", "grise": "grey", "grey": "grey", "gray": "grey",
    "inox": "inox", "silver": "silver", "argent": "silver",
}


def valid_gtin(value: str) -> bool:
    """Validate the full trade item number, including its GS1 check digit."""
    return (len(value) in (8, 12, 13, 14) and value.isascii() and value.isdigit()
            and len(set(value)) > 1
            and sum(int(digit) * (3 if i % 2 else 1) for i, digit in enumerate(reversed(value))) % 10 == 0)


def valid_model_reference(value: str | None) -> bool:
    """Reject category names, dimensions, power ratings and unverified numeric SKUs."""
    ref = normalize_reference(value) or ""
    if ref.isdigit():
        return valid_gtin(ref)
    return (bool(re.fullmatch(r"[a-z0-9]{4,32}", ref)) and any(c.isdigit() for c in ref)
            and not _SPEC_TOKEN.fullmatch(ref))


def prepare_listing(row: dict[str, Any], *, expanded: bool = False) -> dict[str, Any]:
    """Keep raw evidence and distinguish exclusions from unresolved metadata."""
    result = dict(row)
    title = normalize_text(row.get("raw_title")) or ""
    raw_title = str(row.get("raw_title") or "").casefold()
    flags: list[str] = []
    # 'Four micro-ondes' is one appliance; 'four combiné et micro-ondes' is ambiguous.
    category_text = re.sub(r"\bfours? (?=micro ?ondes?\b)", "", title) if expanded else title
    categories = [name for name, pattern in _CATEGORY_PATTERNS if pattern.search(category_text)]
    if expanded:
        categories.extend(name for name, pattern in _EXTRA_PATTERNS if pattern.search(title))
    if row.get("source_type") not in {"retailer", "marketplace"}:
        status, reason = "excluded", "not_a_retailer_offer"
    elif _CONDITION.search(title):
        status, reason = "excluded", "used_refurbished_or_open_box"
    elif _BUNDLE.search(title) or _BUNDLE.search(raw_title):
        status, reason = "excluded", "bundle"
    elif is_accessory_title(title) or (expanded and re.search(
            r"\b(?:pour (?:aspirateur|micro ondes|cafetiere|fer a repasser)|sacs? aspirateurs?|accessoires?|pieces detachees)\b", title)):
        status, reason = "excluded", "accessory"
    elif not expanded and _MICROWAVE.search(title):
        # Combined microwave/oven titles require inspection, not silent inclusion.
        status, reason = ("review", "microwave_oven_ambiguous") if categories else ("excluded", "out_of_scope")
    elif len(categories) > 1:
        status, reason = "review", "ambiguous_category"
    elif not categories and _OUT_OF_SCOPE.search(title):
        status, reason = "excluded", "out_of_scope"
    elif not categories:
        status, reason = "review", "category_unresolved"
    else:
        status, reason = "in_scope", "target_category"
    category = categories[0] if len(categories) == 1 else None
    # An explicit, recognisable brand wins; category/retailer names are not brands.
    raw_brand = normalize_text(row.get("raw_brand"))
    if raw_brand == "goldenstar":
        raw_brand = "golden star"
    elif raw_brand in {"de longhi", "gold vision"}:
        raw_brand = raw_brand.replace(" ", "")
    brands = (*_BRANDS, *_EXTRA_BRANDS) if expanded else _BRANDS
    title_brands = {brand for brand, pattern in _BRAND_PATTERNS if brand in brands and pattern.search(title)}
    # A longer brand name subsumes its own shorter word (General Electric).
    title_brands = {brand for brand in title_brands if not any(brand != other and brand in other for other in title_brands)}
    brand = raw_brand if raw_brand in brands else next(iter(title_brands)) if len(title_brands) == 1 else None
    if brand is None:
        flags.append("brand_unresolved")
    elif title_brands and title_brands != {brand}:
        flags.append("brand_conflict")
    explicit_reference = normalize_reference(row.get("raw_model"))
    references = {
        normalize_reference(token) for token in _REFERENCE_TOKEN.findall(raw_title)
        if valid_model_reference(token)
    }
    reference = explicit_reference or (next(iter(references)) if len(references) == 1 else None)
    reference_source = "raw_model" if explicit_reference else "title_inferred" if reference else None
    if not reference:
        flags.append("reference_unresolved")
    capacity_text = str(row.get("raw_capacity") or row.get("raw_title") or "").casefold()
    expected_unit = {"washing_machine": "kg", "dishwasher": "places", "refrigerator": "l", "oven": "l", "cooker": "l"}.get(category)
    if category in {"microwave", "freezer", "blender", "air_fryer", "coffee_machine", "vacuum_cleaner"}:
        expected_unit = "l"
    capacities = set()
    for amount, unit in _CAPACITY.findall(capacity_text):
        unit = "kg" if unit == "kg" else "places" if unit.startswith("couvert") else "l"
        number = float(amount.replace(",", "."))
        if unit == expected_unit and number > 0:
            capacities.add(number)
    dual_capacity = expected_unit == "kg" and bool(_DUAL_CAPACITY.search(capacity_text))
    capacity = next(iter(capacities)) if len(capacities) == 1 and not dual_capacity else None
    if len(capacities) > 1 or dual_capacity:
        flags.append("capacity_ambiguous")
    finishes = sorted({_FINISHES[token] for token in title.split() if token in _FINISHES})
    price = row.get("latest_price_mad_cents")
    if price is not None and (type(price) is not int or price < 10_000 or price > 10_000_000):
        # Broad guardrail only. Price is never evidence of product identity.
        flags.append("price_needs_review")
    result.update(
        normalized_title=title, normalized_brand=brand, prepared_category=category,
        prepared_reference=reference, reference_source=reference_source,
        prepared_capacity=capacity, capacity_unit=expected_unit if capacity is not None else None,
        finish_tokens="|".join(finishes), scope_status=status, scope_reason=reason,
        review_flags="|".join(flags), preparation_rule="matching_review_expanded_v1" if expanded else RULE_VERSION,
    )
    return result


def build_review_candidates(listings: list[dict[str, Any]], top_k: int = 5) -> list[dict[str, Any]]:
    """Rank cross-retailer neighbours within brand/category blocks.

    Scores are character-TF-IDF cosine similarity, not calibrated probabilities.
    Include exact-reference candidates even if outside a listing's top-k; leave
    all annotation fields blank. Unknown/conflicting brands cannot form blocks.
    """
    if top_k < 1:
        raise ValueError("top_k must be positive")
    eligible = sorted((row for row in listings if row["scope_status"] == "in_scope"
                       and row["normalized_brand"] and "brand_conflict" not in row["review_flags"]),
                      key=lambda row: row["listing_id"])
    if len({row["listing_id"] for row in eligible}) != len(eligible):
        raise ValueError("listing IDs must be unique")
    blocks: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, row in enumerate(eligible):
        blocks[(row["normalized_brand"], row["prepared_category"])].append(index)
    if not eligible:
        return []
    matrix = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5)).fit_transform(
        row["normalized_title"] for row in eligible
    )
    pairs: set[tuple[int, int]] = set()
    for members in blocks.values():
        by_retailer: dict[str, list[int]] = defaultdict(list)
        by_reference: dict[str, list[int]] = defaultdict(list)
        for index in members:
            row = eligible[index]
            by_retailer[row["retailer_id"]].append(index)
            if row["prepared_reference"]:
                by_reference[row["prepared_reference"]].append(index)
        for retailer, targets in sorted(by_retailer.items()):
            queries = [index for index in members if eligible[index]["retailer_id"] != retailer]
            if not queries:
                continue
            neighbours = NearestNeighbors(metric="cosine", algorithm="brute", n_neighbors=min(top_k, len(targets)))
            neighbours.fit(matrix[targets])
            _, indices = neighbours.kneighbors(matrix[queries])
            for query, neighbours_for_query in zip(queries, indices):
                for neighbour in neighbours_for_query:
                    pairs.add(tuple(sorted((query, targets[int(neighbour)]))))
        for references in by_reference.values():
            for left, right in combinations(references, 2):
                if eligible[left]["retailer_id"] != eligible[right]["retailer_id"]:
                    pairs.add((left, right))
    output = []
    for left, right in sorted(pairs):
        a, b = eligible[left], eligible[right]
        score = max(0.0, min(1.0, float(matrix[left].multiply(matrix[right]).sum())))
        flags = []
        reference_equal = bool(a["prepared_reference"] and a["prepared_reference"] == b["prepared_reference"])
        if a["prepared_reference"] and b["prepared_reference"] and not reference_equal:
            flags.append("reference_conflict")
        if a["prepared_capacity"] is not None and b["prepared_capacity"] is not None and a["prepared_capacity"] != b["prepared_capacity"]:
            flags.append("capacity_conflict")
        if a["finish_tokens"] and b["finish_tokens"] and a["finish_tokens"] != b["finish_tokens"]:
            flags.append("finish_conflict")
        bucket = "variant_risk" if flags else "exact_reference" if reference_equal else "borderline" if 0.55 <= score <= 0.85 else "high_similarity" if score > 0.85 else "low_similarity"
        record = {
            "listing_id_a": a["listing_id"], "listing_id_b": b["listing_id"],
            "blocking_brand": a["normalized_brand"], "blocking_category": a["prepared_category"],
            "tfidf_cosine": round(score, 6), "reference_equal": int(reference_equal),
            "variant_review_flags": "|".join(flags), "review_bucket": bucket,
        }
        for side, row in (("a", a), ("b", b)):
            for key in ("retailer_id", "raw_title", "product_url", "prepared_reference", "reference_source", "prepared_capacity", "capacity_unit", "finish_tokens", "latest_price_mad_cents", "latest_availability_status"):
                record[f"{key}_{side}"] = row.get(key)
        record.update(label="", variant_mismatch="", canonical_group_id="", reviewer="", review_notes="")
        output.append(record)
    priorities = {"variant_risk": 0, "borderline": 1, "exact_reference": 2, "high_similarity": 3, "low_similarity": 4}
    return sorted(output, key=lambda row: (
        0 if row["reference_equal"] else 1 if row["tfidf_cosine"] >= 0.55 else 2,
        priorities[row["review_bucket"]], -row["tfidf_cosine"], row["listing_id_a"], row["listing_id_b"],
    ))
