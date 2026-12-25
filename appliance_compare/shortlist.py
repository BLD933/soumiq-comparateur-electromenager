"""Shortlist of up to 3 distinct listings compared side by side, plus URL-saved favorites.

Listings stay separate offers — being compared here never claims they are the
same or equivalent models. The application URL stores list IDs when present.
"""

from __future__ import annotations

import base64
from html import escape
import re
from fractions import Fraction

import pandas as pd
import streamlit as st

from appliance_compare.app_data import capacity_label, format_price
from appliance_compare.presentation import (
    AVAILABILITY_LABELS, CATEGORY_NAMES, cents, identity, product_picture, product_title, retailer_label,
)
__all__ = ["MAX_COMPARISON", "list_ids", "prepare_lists", "restore_lists", "show_actions", "show_lists"]

MAX_COMPARISON = 3
_COMPARE_KEY = "shortlist_compare_ids"
_FAVORITES_KEY = "shortlist_favorite_ids"
_MISSING = "Non renseigné"


def restore_lists(compare_ids, favorite_ids):
    state = st.session_state
    state[_COMPARE_KEY] = list(dict.fromkeys(str(i) for i in compare_ids if i))[:MAX_COMPARISON]
    state[_FAVORITES_KEY] = list(dict.fromkeys(str(i) for i in favorite_ids if i))


def list_ids():
    _ensure()
    state = st.session_state
    return list(state[_COMPARE_KEY]), list(state[_FAVORITES_KEY])


def _prune(ids, valid, limit=None):
    kept = [i for i in dict.fromkeys(str(i) for i in ids if i) if i in valid]
    return kept if limit is None else kept[:limit]


def _ensure():
    state = st.session_state
    compare = state.get(_COMPARE_KEY)
    state[_COMPARE_KEY] = (
        list(dict.fromkeys(compare))[:MAX_COMPARISON] if isinstance(compare, list) else []
    )
    favorites = state.get(_FAVORITES_KEY)
    state[_FAVORITES_KEY] = list(dict.fromkeys(favorites)) if isinstance(favorites, list) else []


def prepare_lists(catalog):
    """Drop stale/duplicate ids against the catalog; return (compare_rows, favorite_rows)."""
    _ensure()
    offers = catalog.get("offers", []) if catalog else []
    valid = {row["listing_id"] for row in offers if row.get("listing_id")}
    state = st.session_state
    state[_COMPARE_KEY] = _prune(state[_COMPARE_KEY], valid, MAX_COMPARISON)
    state[_FAVORITES_KEY] = _prune(state[_FAVORITES_KEY], valid)
    by_id = {row["listing_id"]: row for row in offers if row.get("listing_id")}
    return (
        [by_id[i] for i in state[_COMPARE_KEY]],
        [by_id[i] for i in state[_FAVORITES_KEY]],
    )


def _toggle_compare(listing_id):
    ids = list(st.session_state.get(_COMPARE_KEY, []))
    if listing_id in ids:
        ids.remove(listing_id)
    elif len(ids) != MAX_COMPARISON:
        ids.append(listing_id)
    st.session_state[_COMPARE_KEY] = ids[:MAX_COMPARISON]


def _toggle_favorite(listing_id):
    ids = list(st.session_state.get(_FAVORITES_KEY, []))
    if listing_id in ids:
        ids.remove(listing_id)
    else:
        ids.append(listing_id)
    st.session_state[_FAVORITES_KEY] = ids


def _remove_compare(listing_id):
    ids = list(st.session_state.get(_COMPARE_KEY, []))
    st.session_state[_COMPARE_KEY] = [i for i in ids if i != listing_id]


def _clear_compare():
    st.session_state[_COMPARE_KEY] = []


def _remove_favorite(listing_id):
    ids = list(st.session_state.get(_FAVORITES_KEY, []))
    st.session_state[_FAVORITES_KEY] = [i for i in ids if i != listing_id]


def _clear_favorites():
    st.session_state[_FAVORITES_KEY] = []


def show_actions(row, section):
    """Two toggle buttons for a card or detail page; `section` keeps widget keys unique."""
    _ensure()
    listing_id = row["listing_id"]
    section = re.sub(r"[^0-9A-Za-z_-]+", "_", str(section))
    state = st.session_state
    in_compare = listing_id in state[_COMPARE_KEY]
    is_favorite = listing_id in state[_FAVORITES_KEY]
    full = not in_compare and len(state[_COMPARE_KEY]) >= MAX_COMPARISON
    compare_col, favorite_col = st.columns([2, 1], gap="small")
    compare_col.button(
        "Comparatif plein (3/3)" if full else ("Retirer du comparatif" if in_compare else "Comparer les modèles"),
        key=f"shortlist_compare_{section}_{listing_id}",
        on_click=_toggle_compare, args=(listing_id,),
        disabled=full, type="secondary",
        use_container_width=True,
        help=("Retirez une fiche pour en ajouter une autre." if full else
              "Comparez les caractéristiques de 2 ou 3 fiches. Les prix des enseignes s’affichent sans sélection."),
    )
    favorite_col.button(
        "En favoris" if is_favorite else "Favori",
        key=f"shortlist_favorite_{section}_{listing_id}",
        on_click=_toggle_favorite, args=(listing_id,),
        type="secondary",
        use_container_width=True,
        help="Retirer des favoris" if is_favorite else "Ajouter aux favoris",
    )


def _category(row):
    code = row.get("prepared_category", "")
    return CATEGORY_NAMES.get(code, code) or _MISSING


def _capacity(row):
    return capacity_label(row) or _MISSING


def _energy(row):
    return str(row.get("raw_energy_class") or "").strip() or _MISSING


def _retailer(row):
    return retailer_label(row.get("retailer_id", "")) or _MISSING


def _availability(row):
    return AVAILABILITY_LABELS.get(row.get("availability_status"), _MISSING)


_SPECS = [
    ("Catégorie", _category),
    ("Capacité", _capacity),
    ("Classe d’énergie", _energy),
    ("Enseigne", _retailer),
    ("Prix observé", lambda row: format_price(cents(row) if row.get("usable_available_offer") == "1" else None)),
    ("Disponibilité", _availability),
]


def _spec_rows(rows, differences_only=False):
    result = []
    for label, getter in _SPECS:
        values = [getter(row) for row in rows]
        if differences_only and len(set(values)) == 1:
            continue
        result.append((label, values))
    return result


def _unique_labels(rows):
    labels, seen = [], {}
    for row in rows:
        base = identity(row)
        retailer = retailer_label(row.get("retailer_id", ""))
        if retailer:
            base = f"{base} ({retailer})"
        count = seen.get(base, 0) + 1
        seen[base] = count
        labels.append(base if count == 1 else f"{base} ({count})")
    return labels


def _md(text):
    return re.sub(r"([\\`*_[\]()#])", r"\\\1", str(text))


def _empty_state(kind, title, message):
    icon = ('<path d="M5 10h17m0 0-4-4m4 4-4 4M27 22H10m0 0 4-4m-4 4 4 4"/>'
            if kind == "compare" else
            '<path d="M16 27S5 20 5 12a5.5 5.5 0 0 1 11-1 5.5 5.5 0 0 1 11 1c0 8-11 15-11 15Z"/>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" fill="none" '
           f'stroke="#2563eb" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
           f'{icon}</svg>')
    image = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    st.html(f'<div class="empty-state"><span class="empty-icon">'
            f'<img width="25" height="25" src="data:image/svg+xml;base64,{image}" alt=""></span>'
            f'<div><h3>{title}</h3><p>{message}</p></div></div>')


def _show_card(row, prefix, remove, open_listing, image_url=None):
    listing_id = row["listing_id"]
    with st.container(key=f"shortlist_{prefix}_card_{listing_id}"):
        st.html(product_picture(row.get("prepared_category", ""), image_url))
        st.markdown("**" + _md(product_title(row)) + "**")
        st.caption(identity(row))
        st.markdown("**" + format_price(cents(row) if row.get("usable_available_offer") == "1" else None) + "**")
        st.caption(f"{_retailer(row)} · {_availability(row)}")
        st.button("Voir les offres", key=f"shortlist_open_{prefix}_{listing_id}", type="primary",
                  on_click=open_listing, args=(listing_id,), use_container_width=True)
        if prefix == "favorite":
            selected = listing_id in st.session_state[_COMPARE_KEY]
            st.button("Retirer du comparatif" if selected else "Comparer",
                      key=f"compare_saved_{listing_id}", on_click=_toggle_compare, args=(listing_id,),
                      disabled=not selected and len(st.session_state[_COMPARE_KEY]) >= MAX_COMPARISON,
                      use_container_width=True)
        elif _priced(row):
            st.link_button("Voir chez " + _retailer(row), row["product_url"], use_container_width=True)
        st.button("Retirer", key=f"shortlist_remove_{prefix}_{listing_id}",
                  on_click=remove, args=(listing_id,), use_container_width=True)


def _section_header(container_key, title, clear_key, clear_callback):
    with st.container(key=container_key):
        title_col, clear_col = st.columns([3, 1], gap="small")
        title_col.header(title, anchor=False)
        clear_col.button("Tout effacer", key=clear_key, on_click=clear_callback,
                         use_container_width=True)


_PRICE = "Petit budget"
_VALUE = "Prix par unité"
_SIZE = "Grande capacité"
_ENERGY = "Classe énergétique"
_CUSTOM = "Mes critères"
_UNITS = {"kg": "kg", "l": "L", "places": "couvert"}


def _priced(row):
    return (row.get("usable_available_offer") == "1" and row.get("availability_status") == "available"
            and (cents(row) or 0) > 0)


def _amount(row):
    try:
        value = Fraction(str(row.get("prepared_capacity", "")).replace(",", "."))
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


def _unit(rows):
    units = {r.get("capacity_unit") for r in rows if _amount(r)}
    return _UNITS.get(next(iter(units))) if len(units) == 1 else None


def _energy_ranks(rows):
    grades = [_energy(r).strip().upper() for r in rows]
    # Plain A–G letters alone cannot establish which label generation was used.
    if all(g in ("A+", "A++", "A+++") for g in grades):
        return {r["listing_id"]: -g.count("+") for r, g in zip(rows, grades)}
    scales = {r.get("energy_scale") for r in rows}
    if scales == {"A-G"} and all(re.fullmatch("[A-G]", g) for g in grades):
        return {r["listing_id"]: ord(g) for r, g in zip(rows, grades)}
    return {}


def _rank(rows, priority, budget=None, minimum=0):
    """Return every tied winner; budget is in cents. Never impute missing specs."""
    if not rows or not rows[0].get("prepared_category") or len({r["prepared_category"] for r in rows}) != 1:
        return []
    eligible = [r for r in rows if _priced(r)]
    if len(eligible) < 2:
        return []
    ranks = _energy_ranks(eligible)
    if priority == _ENERGY and not ranks:
        return []
    if priority in (_SIZE, _VALUE) or minimum:
        if not _unit(eligible):
            return []
        eligible = [r for r in eligible if _amount(r) and _amount(r) >= minimum]
        if priority in (_SIZE, _VALUE) and len(eligible) < 2:
            return []
    if budget is not None:
        eligible = [r for r in eligible if cents(r) <= budget]

    def score(row):
        if priority == _VALUE:
            return cents(row) / _amount(row)
        if priority == _SIZE:
            return -_amount(row)
        if priority == _ENERGY:
            return ranks[row["listing_id"]]
        return cents(row)

    best = min(map(score, eligible), default=None)
    return [r for r in eligible if score(r) == best]


def _unit_price(row, unit):
    return f"{format_price(round(cents(row) / _amount(row)))}/{unit}"


def _bar_group(title, labels, values, shown, lower_is_better=True):
    present = [value for value in values if value is not None]
    if len(present) < 2:
        return ""
    maximum = max(present)
    if maximum <= 0:
        return ""
    minimum = min(present)
    rows = []
    for label, value, text in zip(labels, values, shown):
        width = 0 if value is None else max(3, round(float(value) / float(maximum) * 100))
        best = value is not None and lower_is_better and value == minimum
        rows.append(
            f'<div class="compare-bar-row"><span class="compare-bar-label">{escape(label)}</span>'
            f'<span class="compare-bar-track"><i class="{"best" if best else ""}" '
            f'style="width:{width}%"></i></span>'
            f'<span class="compare-bar-value">{escape(text)}</span></div>')
    return (f'<div class="compare-bar-group"><strong>{escape(title)}</strong>'
            + "".join(rows) + '</div>')


def _comparison_bars(rows):
    if len(rows) < 2:
        return ""
    labels = _unique_labels(rows)
    prices = [cents(row) if _priced(row) else None for row in rows]
    groups = [_bar_group("Prix observé", labels, prices,
                         [format_price(value) if value is not None else _MISSING for value in prices])]
    unit = _unit(rows)
    if unit:
        amounts = [_amount(row) if _priced(row) else None for row in rows]
        groups.append(_bar_group(f"Capacité ({unit})", labels, amounts,
                                 [_capacity(row) if amount is not None else _MISSING
                                  for row, amount in zip(rows, amounts)], lower_is_better=False))
        unit_prices = [cents(row) / float(_amount(row)) if _priced(row) and _amount(row) else None
                       for row in rows]
        groups.append(_bar_group(f"Prix par {unit}", labels, unit_prices,
                                 [_unit_price(row, unit) if value is not None else _MISSING
                                  for row, value in zip(rows, unit_prices)]))
    body = "".join(group for group in groups if group)
    if not body:
        return ""
    return ('<div class="compare-bars"><div class="compare-bars-title">Lecture visuelle</div>'
            + body + '<div class="meta">Barres relatives aux valeurs disponibles ; aucune valeur inventée.</div></div>')


def _recommend(rows):
    if len({r["prepared_category"] for r in rows}) != 1:
        st.info("Choisissez des appareils de la même catégorie pour obtenir un conseil.")
        return
    priced = [r for r in rows if _priced(r)]
    if len(priced) < 2:
        st.info("Il faut deux offres disponibles avec un prix pour les départager.")
        return
    unit = _unit(priced)
    priorities = [_PRICE]
    if unit and sum(bool(_amount(r)) for r in priced) >= 2:
        priorities.extend([_VALUE, _SIZE])
    if _energy_ranks(priced):
        priorities.append(_ENERGY)
    priorities.append(_CUSTOM)
    with st.container(key="compare_priority"):
        choice = st.radio("Votre priorité", priorities, horizontal=True)
    budget, minimum = None, 0
    if choice == _CUSTOM:
        maximum = st.number_input("Budget maximal (MAD)", min_value=0.0, value=None, step=100.0,
                                  placeholder="Sans limite")
        budget = round(maximum * 100) if maximum is not None else None
        if unit:
            minimum = Fraction(str(st.number_input(f"Capacité minimale ({unit})", min_value=0.0, step=1.0)))
    winners = _rank(rows, choice, budget, minimum)
    if not winners:
        st.info("Aucune offre ne respecte ces critères. Augmentez le budget ou réduisez la capacité minimale.")
        return
    reasons = {_PRICE: "Prix le plus bas", _CUSTOM: "Prix le plus bas dans vos critères",
               _SIZE: "Plus grande capacité", _VALUE: "Coût par unité le plus bas",
               _ENERGY: "Meilleure classe énergétique"}
    with st.container(key="recommendation"):
        title = "Notre conseil" if len(winners) == 1 else "Ex æquo"
        st.header(f"{title} · {reasons[choice]}", anchor=False)
        for row in winners:
            detail = format_price(cents(row))
            if choice in (_VALUE, _SIZE):
                detail += f" · {_capacity(row)} · {_unit_price(row, unit)}"
            elif choice == _ENERGY:
                detail += " · Classe " + _energy(row)
            st.markdown(f"**{_md(identity(row))} · {_md(_retailer(row))}**  \n{_md(detail)}")
            st.caption(_availability(row))
        if len(winners) == 1:
            winner = winners[0]
            alternative = min((r for r in priced if r is not winner), key=cents)
            gap = cents(alternative) - cents(winner)
            if gap:
                direction = "de moins" if gap > 0 else "de plus"
                st.write(f"{format_price(abs(gap))} {direction} que {_md(identity(alternative))} chez {_md(_retailer(alternative))}.")
            st.link_button("Voir l’offre chez " + _retailer(winner), winner["product_url"], type="primary")
    if len(priced) != len(rows) or ((minimum or choice in (_SIZE, _VALUE)) and not all(map(_amount, priced))):
        st.caption("Les offres sans prix disponible ou sans la capacité requise sont exclues du conseil.")
    st.caption("Conseil basé sur votre sélection et les prix aux dates indiquées, hors livraison. Vérifiez le prix chez le vendeur.")


def _add_selection():
    listing_id = st.session_state.get("comparison_picker")
    if listing_id:
        _toggle_compare(listing_id)
        st.session_state.comparison_picker = None


def show_lists(catalog, open_listing):
    """Keep the comparison and the saved listings independent across pages."""
    rows, favorites = prepare_lists(catalog)
    images = catalog.get("images") or {}
    if st.session_state.get("nav") == "Favoris":
        if not favorites:
            _empty_state("heart", "Aucun favori pour le moment",
                         "Cliquez sur « Favori » sur un appareil pour le retrouver ici.")
            return
        _section_header("shortlist_favorites_header", f"Favoris enregistrés · {len(favorites)}",
                        "shortlist_clear_favorites", _clear_favorites)
        with st.container(key="shortlist_favorites_grid"):
            for row in favorites:
                _show_card(row, "favorite", _remove_favorite, open_listing, images.get(row["listing_id"]))
        return
    if len(rows) < MAX_COMPARISON:
        choices = {r["listing_id"]: r for r in catalog["offers"]
                   if _priced(r) and r["listing_id"] not in st.session_state[_COMPARE_KEY]
                   and (not rows or r["prepared_category"] == rows[0]["prepared_category"])}
        if choices:
            labels = {key: f"{name} · {_category(row)} · {format_price(cents(row))}"
                      for (key, row), name in zip(choices.items(), _unique_labels(choices.values()))}
            st.selectbox("Ajouter un appareil disponible au relevé", list(choices), index=None, format_func=labels.get,
                         placeholder="Recherchez une marque ou une référence…",
                         key="comparison_picker", on_change=_add_selection)
    if not rows:
        _empty_state("compare", "Comparez jusqu’à trois appareils",
                     "Ajoutez un premier appareil avec le sélecteur ci-dessus, puis un deuxième de la même catégorie.")
        return
    _section_header("shortlist_compare_header", f"Ma sélection ({len(rows)}/{MAX_COMPARISON})",
                    "shortlist_clear_compare", _clear_compare)
    if len(rows) > 1:
        _recommend(rows)
    else:
        st.caption("Ajoutez un deuxième appareil pour obtenir un conseil.")
    with st.container(key="shortlist_compare_grid"):
        for row in rows:
            _show_card(row, "compare", _remove_compare, open_listing, images.get(row["listing_id"]))
    if len(rows) < 2:
        return
    bars = _comparison_bars(rows)
    if bars:
        st.html(bars)
    differences = st.checkbox("Afficher uniquement les différences", key="shortlist_differences_only")
    specs = _spec_rows(rows, differences)
    unit = _unit(rows)
    if unit and _rank(rows, _VALUE):
        prices = [_unit_price(r, unit) if _priced(r) and _amount(r) else _MISSING for r in rows]
        if not differences or len(set(prices)) > 1:
            specs.append(("Prix par " + unit, prices))
    if not specs:
        st.caption("Aucune différence sur les caractéristiques affichées.")
        return
    criteria = {"Prix observé": _PRICE, "Capacité": _SIZE, "Classe d’énergie": _ENERGY,
                "Prix par " + str(unit): _VALUE}
    for label, values in specs:
        if label in criteria:
            winners = _rank(rows, criteria[label])
            if len(winners) == 1:
                index = rows.index(winners[0])
                values[index] = "★ " + values[index]
    frame = pd.DataFrame({column: [values[i] for _, values in specs]
                          for i, column in enumerate(_unique_labels(rows))},
                         index=[label for label, _ in specs])
    frame.index.name = "Caractéristique"
    st.dataframe(frame, use_container_width=True)
    st.caption("Non renseigné : donnée absente, jamais une valeur nulle. "
               "★ Meilleure valeur parmi les offres comparables. La classe énergétique n’est classée qu’à échelle commune.")