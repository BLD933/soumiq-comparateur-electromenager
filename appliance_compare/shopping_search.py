"""Pure natural-language parsing for the SoumIQ shopping search.

Returned dicts mirror ``app.py``'s ``DEFAULTS``: callers merge the result over
those defaults, so only keys differing from the default are returned.  Facet
values (category, brand, capacity, energy class) are set only when the exact
facet exists in the supplied offers; anything not mapped confidently stays in
the residual ``query`` and is never fuzzy-aliased to a catalogue identifier.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from appliance_compare.app_data import capacity_label
from appliance_compare.normalize import normalize_reference, normalize_text

__all__ = ["parse_search", "suggest_search"]

# Exact copies of app.py's SORTS values (app.py imports Streamlit).
SORT_ASC = "Prix croissant"
SORT_DESC = "Prix décroissant"
SORT_RETAILERS = "Plus d’enseignes"

_CATEGORIES = ("refrigerator", "washing_machine", "dishwasher", "oven", "cooker", "air_fryer",
               "coffee_machine", "vacuum_cleaner", "microwave", "blender", "iron", "cooktop",
               "air_conditioner", "freezer")
_CATEGORY_SEARCH_TERMS = {
    "refrigerator": "réfrigérateur",
    "washing_machine": "lave-linge",
    "dishwasher": "lave-vaisselle",
    "oven": "four",
    "cooker": "cuisinière",
    "air_fryer": "friteuse sans huile",
    "coffee_machine": "machine à café",
    "vacuum_cleaner": "aspirateur",
    "microwave": "micro-ondes",
    "blender": "blender",
    "iron": "fer à repasser",
    "cooktop": "table de cuisson",
    "air_conditioner": "climatiseur",
    "freezer": "congélateur",
}


def _tokens(text) -> list[str]:
    normalized = normalize_text(text)
    return normalized.split() if normalized else []


def _phrase(text) -> tuple[str, ...]:
    return tuple(_tokens(text))


def _phrase_set(phrases) -> tuple[tuple[str, ...], ...]:
    return tuple(dict.fromkeys(p for p in (_phrase(t) for t in phrases) if p))


_CATEGORY_SYNONYMS = {
    "refrigerator": ("réfrigérateur", "frigo", "frigidaire", "refrigerator", "fridge",
                     "ثلاجة", "تلاجة", "talaja", "telaja", "tlaja"),
    "washing_machine": ("machine à laver", "machine à laver le linge", "lave-linge",
                        "lave linge", "machine laver", "washing machine", "غسالة ملابس",
                        "غسالة", "ghassala", "gassala", "ghssala", "ghsala"),
    "dishwasher": ("lave-vaisselle", "lave vaisselle", "dishwasher", "غسالة الأواني",
                   "غسالة الصحون"),
    "oven": ("four", "oven", "فرن", "forn", "fourn"),
    "cooker": ("cuisinière", "gazinière", "cooker", "stove", "طابونة", "tabouna", "tabona"),
    "air_fryer": ("friteuse sans huile", "friteuse à air chaud", "air fryer"),
    "coffee_machine": ("machine à café", "machine café", "cafetière", "coffee machine"),
    "vacuum_cleaner": ("aspirateur", "vacuum cleaner"),
    "microwave": ("micro-ondes", "micro ondes", "microwave"),
    "blender": ("blender", "mixeur"),
    "iron": ("fer à repasser",),
    "cooktop": ("table de cuisson", "plaque de cuisson", "cooktop"),
    "air_conditioner": ("climatiseur", "air conditioner"),
    "freezer": ("congélateur", "freezer"),
}
_CATEGORY_PHRASES = {c: _phrase_set(t) for c, t in _CATEGORY_SYNONYMS.items()}

_SORT_PHRASES = tuple(
    [(_phrase(t), SORT_ASC) for t in (
        "pas cher", "moins cher", "le moins cher", "la moins chère", "moins chère",
        "meilleur prix", "au meilleur prix", "bon marché", "à bas prix", "petit prix",
        "prix croissant", "par prix croissant", "trier par prix croissant",
        "du moins cher au plus cher", "رخيص", "رخيصة", "أرخص", "rkhis", "rkhisa",
        "rekhis", "arkhas")]
    + [(_phrase(t), SORT_DESC) for t in (
        "prix décroissant", "par prix décroissant", "trier par prix décroissant",
        "du plus cher au moins cher", "plus cher en premier")]
    + [(_phrase(t), SORT_RETAILERS) for t in (
        "plus d’enseignes", "le plus d’enseignes", "plus d’enseigne",
        "plusieurs enseignes", "plus d’enseignes disponibles")]
)

_ALL_OFFERS_PHRASES = _phrase_set((
    "toutes les offres", "tous les modèles", "toutes les offres disponibles ou non",
    "même indisponibles", "avec les indisponibles", "disponibles ou non", "حتى غير المتوفر",
))

_FILLER_PHRASES = _phrase_set((
    "je cherche", "je veux", "je souhaite", "je recherche", "cherche", "recherche",
    "à la recherche de", "besoin de", "bghit", "baghit", "بغيت", "نبغي", "كنقلب على",
    "كنقلب", "محتاج", "محتاجة", "kanqaleb ala", "kanqalleb ala", "kanqaleb",
    "kanqalab ala", "qalleb ala", "svp", "s’il vous plaît", "disponible uniquement",
    "uniquement disponible", "disponibles", "disponible", "en stock", "متوفر", "متوفرة",
))

_STOPWORDS = frozenset((
    "un", "une", "le", "la", "les", "des", "du", "de", "au", "aux", "en", "pour",
    "avec", "a", "et", "ou", "sur", "par", "l", "d", "s", "في", "من", "على", "الي",
    "ديال", "و", "ب",
))

_BRAND_ALIASES = {
    _phrase(t): (normalize_text(target) or "")
    for t, target in (
        ("سامسونج", "samsung"), ("بوش", "bosch"), ("bosh", "bosch"), ("بيكو", "beko"),
        ("إل جي", "lg"), ("ال جي", "lg"), ("هوفر", "hoover"), ("ويرلبول", "whirlpool"),
        ("فيرلبول", "whirlpool"), ("براندت", "brandt"), ("كاندي", "candy"),
        ("إلكترولوكس", "electrolux"), ("ميلي", "miele"), ("فيليبس", "philips"),
    )
}

_DIGIT_TRANSLATION = {0x0660 + i: str(i) for i in range(10)}
_DIGIT_TRANSLATION.update({0x06F0 + i: str(i) for i in range(10)})
_DIGIT_TRANSLATION[0x066B] = "."
_DIGIT_TRANSLATION[0x066C] = ""


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    folded = "".join(c for c in decomposed if not unicodedata.combining(c))
    return folded.casefold().translate(_DIGIT_TRANSLATION)


def _dh_amount(text: str) -> float | None:
    compact = re.sub(r"\s+", "", text).replace("'", "").replace("’", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", compact):
        compact = compact.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", compact):
        compact = compact.replace(",", "")
    elif "," in compact:
        compact = compact.replace(".", "").replace(",", ".")
    try:
        value = float(compact)
    except ValueError:
        return None
    return value if 0 < value < 2**53 else None


def _amount_key(text) -> str | None:
    try:
        value = Decimal(str(text).strip().replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not (value.is_finite() and value > 0):
        return None
    return str(int(value)) if value == int(value) else format(value.normalize(), "f")


def _unit_group(unit) -> str:
    word = _fold(str(unit or "")).strip()
    if word in {"places", "place", "couverts", "couvert"}:
        return "couverts"
    if word in {"kg", "kilo", "kilos", "كيلو", "كيلوغرام"}:
        return "kg"
    if word in {"l", "lt", "litre", "litres", "liter", "liters", "لتر", "لترات"}:
        return "l"
    return word


def _rows(offers) -> list[dict]:
    return [r for r in (offers or []) if isinstance(r, dict)]


def _facets(rows: list[dict]) -> dict:
    categories = {str(r.get("prepared_category") or "") for r in rows} & set(_CATEGORIES)
    brands: dict[str, set[str]] = {}
    capacities: dict[tuple[str, str], set[str]] = {}
    energies: dict[str, set[str]] = {}
    references: dict[str, set[str]] = {}
    for row in rows:
        brand = str(row.get("normalized_brand") or "").strip()
        if brand:
            brands.setdefault(normalize_text(brand) or "", set()).add(brand)
        label = capacity_label(row)
        amount = _amount_key(row.get("prepared_capacity"))
        if label and amount:
            key = (amount, _unit_group(row.get("capacity_unit")))
            capacities.setdefault(key, set()).add(label)
        energy = str(row.get("raw_energy_class") or "").strip()
        if energy:
            energies.setdefault(re.sub(r"\s+", "", energy).upper(), set()).add(energy)
        ref = str(row.get("prepared_reference") or row.get("raw_model") or "").strip()
        norm_ref = normalize_reference(ref)
        if ref and norm_ref:
            references.setdefault(norm_ref, set()).add(ref)
    brand_phrases = []
    seen_phrases: dict[tuple[str, ...], str] = {}
    for norm_brand, raws in brands.items():
        if len(raws) != 1:
            continue
        raw = next(iter(raws))
        phrase = _phrase(raw)
        if phrase:
            seen_phrases[phrase] = raw
    for phrase, target in _BRAND_ALIASES.items():
        raws = brands.get(target, set())
        if len(raws) == 1 and phrase not in seen_phrases:
            seen_phrases[phrase] = next(iter(raws))
    brand_phrases = sorted(seen_phrases.items())
    return {
        "categories": categories, "brands": brands, "brand_phrases": brand_phrases,
        "capacities": capacities, "energies": energies, "references": references,
    }


def _best_phrase_match(tokens, phrase_values):
    best = None
    for phrase, value in phrase_values:
        size = len(phrase)
        if not size or size > len(tokens):
            continue
        for start in range(len(tokens) - size + 1):
            if tuple(tokens[start:start + size]) == phrase:
                key = (start, -size, str(value))
                if best is None or best[0] > key:
                    best = (key, start, start + size, value)
                break
    return best[1:] if best else None


def _remove_phrase(tokens: list[str], phrase) -> bool:
    size = len(phrase)
    for start in range(len(tokens) - size + 1):
        if tuple(tokens[start:start + size]) == phrase:
            del tokens[start:start + size]
            return True
    return False


_LT = chr(60)
_SPACES = " " + chr(0xA0) + chr(0x202F)
_NUM = (r"\d{1,3}(?:[" + _SPACES + r"]\d{3})+(?:[.,]\d{1,2})?"
        r"|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?"
        r"|\d+(?:[.,]\d{1,2})?")
_CUR = r"(?:dh|dhs|mad|dirhams?|درهم|دراهم)"
_RANGE_RES = [re.compile(p) for p in (
    rf"\bentre\s+({_NUM})\s*(?:{_CUR})?\s+et\s+({_NUM})\s*(?:{_CUR})?\b",
    rf"بين\s+({_NUM})\s*(?:{_CUR})?\s+و\s+({_NUM})\s*(?:{_CUR})?",
    rf"\bde\s+({_NUM})\s*(?:{_CUR})?\s+a\s+({_NUM})\s*(?:{_CUR})?\b",
    rf"({_NUM})\s+-\s+({_NUM})\s*(?:{_CUR})?\b",
    rf"({_NUM})-({_NUM})\s*{_CUR}\b",
)]
_UPPER_RE = re.compile(
    r"(?:moins\s+de|moins\s+cher\s+que|au\s+plus|pas\s+plus\s+de|jusqu\s*a|jusque\s*a"
    r"|maximum|max|budget(?:\s+max(?:imum)?)?|" + _LT + r"?=|" + _LT
    + r"|اقل\s+من|باقل\s+من|حتى|اقصى(?:\s+حد)?|حد\s+اقصى"
    r"|bqal\s+men|bqall\s+men|agal\s+men|9all\s+men|qall\s+men|hatta|tal)"
    rf"\s*({_NUM})\s*(?:{_CUR})?(?:\s+(?:max|maximum))?\b")
_LOWER_RE = re.compile(
    r"(?:plus\s+de|au\s+moins|a\s+partir\s+de|minimum|min|>=?"
    r"|اكثر\s+من|ابتداء\s+من|بداية\s+من|ktar\s+men|akthar\s+men|aktar\s+men)"
    rf"\s*({_NUM})\s*(?:{_CUR})?\b")
_TRAILING_MAX_RE = re.compile(rf"({_NUM})\s*(?:{_CUR})?\s+(?:max|maximum)\b")
_BARE_PRICE_RE = re.compile(rf"({_NUM})\s*({_CUR})\b")
_ENERGY_RES = (
    re.compile(r"\b(?:classe|class|energie|energy|label)\s*(?:energetique\s*|energie\s*)?"
               r"([a-g](?:\+\+\+|\+\+|\+)?)(?![\w+])"),
    re.compile(r"\b([a-g](?:\+\+\+|\+\+|\+))(?![\w+])"),
)
_CAPACITY_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(kg|كيلوغرام|كيلو|kilos?|litres?|liters?|لترات|لتر|lt|l"
    r"|couverts?|places?)(?![\w])")


def _blank(text: str, match) -> str:
    return text[:match.start()] + " " + text[match.end():]


def _extract_bounds(work: str):
    entry = work
    for pattern in _RANGE_RES:
        match = pattern.search(work)
        if match:
            low, high = _dh_amount(match.group(1)), _dh_amount(match.group(2))
            if low is None or high is None:
                return entry, None
            return _blank(work, match), (low, high)
    bounds = [None, None]
    for pattern, index in ((_UPPER_RE, 1), (_LOWER_RE, 0)):
        match = pattern.search(work)
        if match:
            value = _dh_amount(match.group(1))
            if value is None:
                return entry, None
            bounds[index] = value
            work = _blank(work, match)
    if bounds[1] is None:
        match = _TRAILING_MAX_RE.search(work)
        value = _dh_amount(match.group(1)) if match else None
        if match and value is not None:
            bounds[1] = value
            work = _blank(work, match)
    if bounds == [None, None]:
        match = _BARE_PRICE_RE.search(work)
        if match and _dh_amount(match.group(1)) is not None:
            bounds[1] = _dh_amount(match.group(1))
            work = _blank(work, match)
    result = tuple(bounds) if bounds != [None, None] else None
    return work, result


def _extract_energy(work: str, energies: dict):
    for pattern in _ENERGY_RES:
        for match in pattern.finditer(work):
            raws = energies.get(match.group(1).upper(), set())
            if len(raws) == 1:
                return _blank(work, match), next(iter(raws))
    return work, ""


def _extract_capacity(work: str, capacities: dict):
    for match in _CAPACITY_RE.finditer(work):
        amount = _amount_key(match.group(1))
        if not amount:
            continue
        labels = capacities.get((amount, _unit_group(match.group(2))), set())
        if len(labels) == 1:
            return _blank(work, match), next(iter(labels))
    return work, ""


def parse_search(query: str, offers: list[dict]) -> dict:
    """Map a natural query to non-default ``app.py`` filter keys.

    Recognised: category synonyms (FR/EN/Arabic/Darija), brands present in
    ``offers`` (plus Arabic-script brand spellings), a capacity whose exact
    label exists in ``offers``, an energy class present in ``offers``, DH
    price bounds (floats) and sort intent. Explicit price sorts override
    the catalogue's multi-price priority. Everything else remains,
    normalized, in ``query``.
    """
    if not isinstance(query, str):
        query = "" if query is None else str(query)
    rows = _rows(offers)
    facets = _facets(rows)
    work = _fold(query)
    work, energy = _extract_energy(work, facets["energies"])
    work, bounds = _extract_bounds(work)
    work, capacity = _extract_capacity(work, facets["capacities"])

    tokens = _tokens(work)
    sort_value = ""
    match = _best_phrase_match(tokens, _SORT_PHRASES)
    if match:
        del tokens[match[0]:match[1]]
        sort_value = match[2]
    available_only = True
    match = _best_phrase_match(tokens, [(p, True) for p in _ALL_OFFERS_PHRASES])
    if match:
        del tokens[match[0]:match[1]]
        available_only = False
    for phrase in sorted(_FILLER_PHRASES, key=lambda p: (-len(p), p)):
        while _remove_phrase(tokens, phrase):
            pass
    category = ""
    category_values = [
        (phrase, cat)
        for cat in _CATEGORIES if cat in facets["categories"]
        for phrase in _CATEGORY_PHRASES[cat]
    ]
    match = _best_phrase_match(tokens, category_values)
    if match:
        del tokens[match[0]:match[1]]
        category = match[2]
    brand = ""
    match = _best_phrase_match(tokens, facets["brand_phrases"])
    if match:
        del tokens[match[0]:match[1]]
        brand = match[2]
    tokens = [t for t in tokens if t not in _STOPWORDS]
    expanded: list[str] = []
    for token in tokens:
        split = re.fullmatch(r"(\d+(?:\.\d+)?)(kg|litres?|liters?|lt|l|couverts?)", token)
        if split:
            expanded.extend(split.groups())
        else:
            expanded.append(token)
    residual = " ".join(expanded)

    result: dict = {}
    if residual:
        result["query"] = residual
    if category:
        result["category"] = category
    if brand:
        result["brand"] = brand
    if capacity:
        result["capacity"] = capacity
    if energy:
        result["energy"] = energy
    if not available_only:
        result["available_only"] = False
    if bounds is not None:
        result["bounds"] = (float(bounds[0]) if bounds[0] is not None else None,
                            float(bounds[1]) if bounds[1] is not None else None)
    if sort_value:
        result["sort"] = sort_value
    return result


def _levenshtein(left: str, right: str) -> int:
    if left == right:
        return 0
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def _suggestion_vocab(facets: dict):
    vocab: dict[str, str] = {}
    ambiguous: set[str] = set()

    def offer(token: str, replacement: str) -> None:
        if token in ambiguous or not token:
            return
        if token in vocab and vocab[token].casefold() != replacement.casefold():
            del vocab[token]
            ambiguous.add(token)
        else:
            vocab[token] = replacement

    raws = sorted({raw for values in facets["brands"].values() for raw in values})
    for raw in raws:
        for raw_token, norm_token in zip(re.findall(r"\w+", raw), _tokens(raw)):
            offer(norm_token, raw_token)
    counts: dict[str, set[str]] = {}
    for cat in facets["categories"]:
        present = {token for phrase in _CATEGORY_PHRASES[cat] for token in phrase}
        for token in present:
            counts.setdefault(token, set()).add(cat)
    for cat in sorted(facets["categories"]):
        for phrase in _CATEGORY_PHRASES[cat]:
            for token in phrase:
                if len(counts.get(token, ())) == 1:
                    offer(token, token)
    refs = {norm: sorted(values)[0] for norm, values in facets["references"].items()}
    return vocab, refs


def _fuzzy_replacement(token: str, vocab: dict, refs: dict):
    has_digit = any(c.isdigit() for c in token)
    has_alpha = any(c.isalpha() for c in token)
    if len(token) >= 5 and has_digit and has_alpha:
        prefixed = [norm for norm in refs if norm.startswith(token) and norm != token]
        if len(prefixed) == 1:
            return refs[prefixed[0]]
    if len(token) >= 3:
        best_distance = None
        replacements: set[str] = set()
        for candidate, replacement in vocab.items():
            if abs(len(candidate) - len(token)) > 2:
                continue
            longest = max(len(candidate), len(token))
            distance = _levenshtein(token, candidate)
            allowed = 2 if longest > 5 else 1
            if distance == 0 or distance > allowed or distance * 3 > longest:
                continue
            if best_distance is None or best_distance > distance:
                best_distance, replacements = distance, {replacement}
            elif distance == best_distance:
                replacements.add(replacement)
        if len(replacements) == 1:
            return next(iter(replacements))
        prefixed = [(len(c), r) for c, r in vocab.items()
                    if c.startswith(token) and c != token]
        if prefixed:
            shortest = min(size for size, _ in prefixed)
            options = {r for size, r in prefixed if size == shortest}
            if len(options) == 1:
                return next(iter(options))
    if len(token) >= 6 and has_digit and has_alpha:
        threshold = 1 if len(token) in range(6, 10) else 2
        best_distance = None
        replacements = set()
        for norm, display in refs.items():
            distance = _levenshtein(token, norm)
            if distance == 0 or distance > threshold:
                continue
            if best_distance is None or best_distance > distance:
                best_distance, replacements = distance, {display}
            elif distance == best_distance:
                replacements.add(display)
        if len(replacements) == 1:
            return next(iter(replacements))
    return None


def _reconstructed_query(parsed: dict, residual_tokens: list[str]) -> str:
    parts: list[str] = []
    seen: set[str] = set()

    def add(text: str) -> None:
        for token in str(text).split():
            key = normalize_text(token) or token.casefold()
            if key not in seen:
                seen.add(key)
                parts.append(token)

    if parsed.get("category"):
        add(" ".join(_tokens(_CATEGORY_SEARCH_TERMS[parsed["category"]])))
    for token in residual_tokens:
        add(token)
    if parsed.get("brand"):
        add(parsed["brand"])
    if parsed.get("capacity"):
        add(parsed["capacity"])
    if parsed.get("energy"):
        add(parsed["energy"])
    return " ".join(parts)


def suggest_search(query: str, offers: list[dict]) -> list[str]:
    """Conservative no-match suggestions derived only from ``offers``.

    A residual token is replaced only by a unique close brand/category word,
    a unique prefix completion, or a unique distance-1 (distance-2 for long
    references) reference.  Nothing is applied automatically.  When no such
    correction exists, single parsed facets are suggested as broader searches.
    """
    if not isinstance(query, str):
        query = "" if query is None else str(query)
    rows = _rows(offers)
    if not rows or not query.strip():
        return []
    parsed = parse_search(query, rows)
    vocab, refs = _suggestion_vocab(_facets(rows))
    residual_tokens = parsed.get("query", "").split()
    original = " ".join(_tokens(query))
    suggestions: list[str] = []
    for index, token in enumerate(residual_tokens):
        replacement = _fuzzy_replacement(token, vocab, refs)
        if not replacement:
            continue
        corrected = list(residual_tokens)
        corrected[index] = replacement
        suggestion = _reconstructed_query(parsed, corrected)
        if (suggestion
                and suggestion.casefold() != original
                and suggestion not in suggestions):
            suggestions.append(suggestion)
        if len(suggestions) == 5:
            return suggestions
    if suggestions:
        return suggestions
    relaxed: list[str] = []
    if parsed.get("brand"):
        relaxed.append(parsed["brand"])
    if parsed.get("category"):
        relaxed.append(_CATEGORY_SEARCH_TERMS[parsed["category"]])
    if parsed.get("capacity"):
        relaxed.append(parsed["capacity"])
    if parsed.get("energy"):
        relaxed.append(parsed["energy"])
    for item in relaxed:
        if item not in suggestions:
            suggestions.append(item)
    return suggestions[:5]