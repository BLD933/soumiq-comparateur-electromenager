"""Cross-retailer product matching and canonical product assignment.

Blocking by normalized brand + category tokens; never the full Cartesian product.
Features: brand equality, reference equality, model equality, category equality,
absolute capacity difference, dimensions equality, energy-class equality, title
token Jaccard, title character n-gram cosine, price ratio.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import Any

from appliance_compare.contracts import MatchResult
from appliance_compare.normalize import (
    normalize_capacity,
    normalize_reference,
    normalize_text,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+", re.UNICODE)
_MODEL_RE = re.compile(r"\b[a-z0-9]{2,}[- ]?[a-z0-9]{2,}\b", re.IGNORECASE)
_CAPACITY_TITLE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(l|litres?|liters?|kg|g)\b", re.IGNORECASE)

_STOP_WORDS = {
    "candy", "beko", "bosch", "lg", "samsung", "haier", "siera", "si era",
    "ocean", "midea", "whirlpool", "tefal", "teka", "lacor", "active", "chef",
    "daiko", "tesla", "brandt", "ariston", "indesit", "electrolux", "aeg",
    "franke", "logitech", "hikvision", "uniview", "kr ohler", "rosieres",
    "refrigerateur", "congélateur", "congelateur",
    "lave", "vaisselle", "machine", "laver", "seche", "linge", "cuisiniere",
    "four", "micro", "onde", "hotte", "aspirateur", "friteuse", "bouilloire",
    "grille", "pain", "robot", "blender", "mixeur", "cafetière",
    "fer", "repasser", "extracteur", "jus", "presse", "agrumes", "grill",
    "plancha", "cocotte", "autocuiseur", "couscoussier", "barbecue", "poêle",
    "wok", "casserole", "faitout", "marmite", "batterie", "plat", "moule",
    "thermos", "bouteille", "ventilateur", "chauffage", "radiateur",
    "purificateur", "deshumidificateur", "eviers", "robinetterie", "mitigeurs",
    "robinets", "inoui",
    "noir", "blanc", "inox", "silver", "gris", "rouge", "bleu", "vert",
    "portes", "porte", "cm", "l", "kg", "wifi", "bluetooth", "inverter",
    "nofrost", "no frost", "statique", "brasse", "ventile", "connecte",
    "app", "couverts", "programmes", "feux", "fonte", "inoxfonte",
    "sous", "plan", "tg", "wovf", "sp", "black", "maxi", "tub", "speed",
    "drive", "rapide", "cycle", "min", "pose", "libre", "sous-comptoir",
    "bar", "42l", "42", "litre", "litres",
}


def _ngrams(text: str, n: int = 3) -> set[str]:
    text = normalize_text(text) or ""
    if len(text) < n:
        return {text} if text else set()
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def _tokens(text: str | None) -> set[str]:
    if text is None:
        return set()
    return set(_TOKEN_RE.findall(text))


def _extract_model_from_title(title: str | None) -> str | None:
    """Extract a plausible model reference from a raw title.

    Looks for alphanumeric codes that are not common words, units, or
    category descriptors. Rejects dimension-only tokens (e.g. "60cm",
    "70l") since those are specifications, not model numbers.
    """
    if title is None:
        return None
    candidates = _MODEL_RE.findall(title)
    if not candidates:
        return None
    for cand in candidates:
        norm = normalize_reference(cand)
        if norm is None or len(norm) < 3:
            continue
        if norm.casefold() in _STOP_WORDS:
            continue
        # Reject dimension/spec tokens: digits followed by unit letters
        # (e.g. "60cm", "70l", "5kg", "14couverts", "80l")
        if re.fullmatch(r"\d+\s*[a-z]+", norm):
            continue
        # Must contain at least one digit to be a model-like reference
        if not any(ch.isdigit() for ch in norm):
            continue
        return norm

def _extract_capacity_from_title(title: str | None) -> float | None:
    if title is None:
        return None
    matches = list(_CAPACITY_TITLE_RE.finditer(title))
    if len(matches) != 1:
        return None
    match = matches[0]
    amount = float(match.group(1).replace(",", "."))
    unit = match.group(2).casefold()
    if amount <= 0:
        return None
    if unit in {"g"}:
        return amount / 1000
    return amount


def _extract_category_from_title(title: str | None) -> str | None:
    if title is None:
        return None
    text = normalize_text(title)
    if text is None:
        return None
    category_keywords = {
        "refrigerateur": "refrigerateur",
        "congélateur": "congélateur",
        "congelateur": "congélateur",
        "lave vaisselle": "lave_vaisselle",
        "machine a laver": "machine_a_laver",
        "lave linge": "machine_a_laver",
        "seche linge": "seche_linge",
        "cuisiniere": "cuisiniere",
        "four": "four",
        "micro onde": "micro_onde",
        "hotte": "hotte",
        "aspirateur": "aspirateur",
        "friteuse": "friteuse",
    }
    for keyword, category in category_keywords.items():
        if keyword in text:
            return category
    return None


def build_pair_features(listing_a: dict[str, Any], listing_b: dict[str, Any]) -> dict[str, Any]:
    """Compute matching features for a pair of normalized listings.

    Expects listings already passed through normalize_listing-style keys:
    brand, model_reference, category, title, capacity, energy_class, and
    optional price_mad_cents. Missing values stay None.
    """
    brand_a = listing_a.get("brand")
    brand_b = listing_b.get("brand")
    ref_a = listing_a.get("model_reference")
    ref_b = listing_b.get("model_reference")
    cat_a = listing_a.get("category")
    cat_b = listing_b.get("category")
    cap_a = listing_a.get("capacity")
    cap_b = listing_b.get("capacity")
    dim_a = listing_a.get("dimensions")
    dim_b = listing_b.get("dimensions")
    energy_a = listing_a.get("energy_class")
    energy_b = listing_b.get("energy_class")
    title_a = listing_a.get("title") or listing_a.get("raw_title")
    title_b = listing_b.get("title") or listing_b.get("raw_title")
    price_a = listing_a.get("price_mad_cents")
    price_b = listing_b.get("price_mad_cents")

    brand_eq = (
        1 if brand_a is not None and brand_b is not None and brand_a == brand_b else 0
    )
    ref_eq = (
        1 if ref_a is not None and ref_b is not None and ref_a == ref_b else 0
    )
    model_eq = ref_eq  # model_reference is the model key after normalization
    cat_eq = (
        1 if cat_a is not None and cat_b is not None and cat_a == cat_b else 0
    )
    cap_diff = None
    if cap_a is not None and cap_b is not None and isfinite(cap_a) and isfinite(cap_b):
        cap_diff = abs(cap_a - cap_b)
    dim_eq = (
        1
        if dim_a is not None and dim_b is not None and dim_a == dim_b
        else 0
        if dim_a is not None and dim_b is not None
        else None
    )
    energy_eq = (
        1
        if energy_a is not None and energy_b is not None and energy_a == energy_b
        else 0
        if energy_a is not None and energy_b is not None
        else None
    )
    title_jaccard = None
    if title_a is not None and title_b is not None:
        ta = _tokens(title_a)
        tb = _tokens(title_b)
        if ta or tb:
            title_jaccard = len(ta & tb) / len(ta | tb)
    title_cosine = None
    if title_a is not None and title_b is not None:
        na = _ngrams(title_a)
        nb = _ngrams(title_b)
        if na or nb:
            title_cosine = len(na & nb) / len(na | nb)
    price_ratio = None
    if price_a is not None and price_b is not None and price_a > 0 and price_b > 0:
        price_ratio = min(price_a, price_b) / max(price_a, price_b)

    return {
        "brand_equality": brand_eq,
        "reference_equality": ref_eq,
        "model_equality": model_eq,
        "category_equality": cat_eq,
        "capacity_difference": cap_diff,
        "dimensions_equality": dim_eq,
        "energy_class_equality": energy_eq,
        "title_token_jaccard": title_jaccard,
        "title_char_ngram_cosine": title_cosine,
        "price_ratio": price_ratio,
    }


def _blocking_key(listing: dict[str, Any]) -> str | None:
    """Deterministic blocking key: normalized brand + category tokens."""
    brand = normalize_text(listing.get("brand") or listing.get("raw_brand"))
    if brand is None:
        return None
    category = listing.get("category") or _extract_category_from_title(
        listing.get("raw_title") or listing.get("title")
    )
    cat_part = normalize_text(category) if category else "uncategorized"
    return f"{brand}|{cat_part}"


def candidate_pairs(listings: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Generate candidate pairs blocked by brand+category; no full Cartesian product."""
    blocks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for listing in listings:
        key = _blocking_key(listing)
        if key is not None:
            blocks[key].append(listing)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for block in blocks.values():
        for i in range(len(block)):
            for j in range(i + 1, len(block)):
                pairs.append((block[i], block[j]))
    return pairs


def predict_pair(model: Any, feature_row: dict[str, Any]) -> MatchResult:
    """Score a feature row with a fitted model; fall back to rule-based if None.

    Rule-based: positive if reference equality OR (brand equality AND model equality)
    OR (brand equality AND title jaccard >= 0.6 AND price ratio >= 0.8).
    """
    if model is not None and hasattr(model, "predict_proba"):
        proba = float(model.predict_proba([feature_row])[0][1])
        return MatchResult(same_product_probability=proba, same_product=proba >= 0.5)
    if model is not None and hasattr(model, "predict"):
        pred = bool(model.predict([feature_row])[0])
        return MatchResult(same_product_probability=1.0 if pred else 0.0, same_product=pred)

    ref_eq = feature_row.get("reference_equality", 0)
    brand_eq = feature_row.get("brand_equality", 0)
    model_eq = feature_row.get("model_equality", 0)
    jaccard = feature_row.get("title_token_jaccard")
    price_ratio = feature_row.get("price_ratio")

    if ref_eq == 1:
        probability = 0.95
    elif brand_eq == 1 and model_eq == 1:
        probability = 0.9
    elif (
        brand_eq == 1
        and jaccard is not None
        and jaccard >= 0.6
        and price_ratio is not None
        and price_ratio >= 0.8
    ):
        probability = 0.75
    else:
        probability = 0.05

    return MatchResult(same_product_probability=probability, same_product=probability >= 0.5)


@dataclass(frozen=True)
class CanonicalAssignment:
    canonical_product_id: str
    listing_ids: list[str]
    pair_count: int
    avg_probability: float


def assign_canonical_products(
    listings: list[dict[str, Any]],
    decisions: dict[tuple[str, str], MatchResult],
    threshold: float = 0.5,
) -> list[CanonicalAssignment]:
    """Group listings into canonical products using accepted positive decisions.

    Uses union-find over listing IDs connected by accepted pair decisions.
    Listings with no accepted match remain singletons (explicit missing canonical).
    """
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for listing in listings:
        lid = listing.get("listing_id") or listing.get("id")
        if lid is not None:
            parent.setdefault(lid, lid)

    accepted: list[tuple[str, str, float]] = []
    for (id_a, id_b), result in decisions.items():
        if result.same_product and result.same_product_probability >= threshold:
            union(id_a, id_b)
            accepted.append((id_a, id_b, result.same_product_probability))

    groups: dict[str, list[str]] = defaultdict(list)
    for listing in listings:
        lid = listing.get("listing_id") or listing.get("id")
        if lid is not None:
            groups[find(lid)].append(lid)

    assignments: list[CanonicalAssignment] = []
    for root, members in sorted(groups.items()):
        group_pairs = [
            p for p in accepted if p[0] in members and p[1] in members
        ]
        avg_prob = (
            sum(p[2] for p in group_pairs) / len(group_pairs) if group_pairs else 0.0
        )
        canonical_id = f"canon_{root[:12]}"
        assignments.append(
            CanonicalAssignment(
                canonical_product_id=canonical_id,
                listing_ids=sorted(members),
                pair_count=len(group_pairs),
                avg_probability=round(avg_prob, 4),
            )
        )
    return assignments


def enrich_listing_from_db_row(row: dict[str, Any]) -> dict[str, Any]:
    """Enrich a DB listing row with fields extracted from raw_title when
    normalized model/category/capacity are missing.

    Maps DB raw_* columns to the keys normalize_listing reads (brand,
    model_reference/model, category, title, capacity, energy_class).
    """
    result = dict(row)
    if result.get("brand") is None:
        result["brand"] = result.get("raw_brand")
    if result.get("model_reference") is None and result.get("model") is None:
        result["model_reference"] = result.get("raw_model")
    if result.get("category") is None:
        result["category"] = result.get("raw_category")
    if result.get("title") is None:
        result["title"] = result.get("raw_title")
    if result.get("capacity") is None:
        result["capacity"] = result.get("raw_capacity")
    if result.get("energy_class") is None:
        result["energy_class"] = result.get("raw_energy_class")
    title = result.get("raw_title") or result.get("title")
    if result.get("model_reference") is None:
        extracted = _extract_model_from_title(title)
        if extracted is not None:
            result["model_reference"] = extracted
    if result.get("category") is None:
        extracted = _extract_category_from_title(title)
        if extracted is not None:
            result["category"] = extracted
    if result.get("capacity") is None:
        extracted = _extract_capacity_from_title(title)
        if extracted is not None:
            result["capacity"] = extracted
    return result
