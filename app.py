"""Local, read-only appliance comparison app. Run: streamlit run app.py."""

# Replay modes and their callbacks live in appliance_compare.laboratory.

import csv
from datetime import date, timedelta
from html import escape
from io import StringIO
import json
import math
import os
import re
from urllib.parse import quote

from pathlib import Path
import sqlite3

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit.components.v1 import html as browser_html

from appliance_compare.app_data import (
    PROVISIONAL_STATUS, catalog_snapshot_paths, declared_group_coverage, load_matching_advisor,
    MATCHING_ARTIFACT_RELATIVE, MATCHING_MANIFEST_RELATIVE,
    provisional_prices, capacity_label, catalog_cards, filter_offers, shopper_offers,
    format_price, listing_history, market_position, market_position_display,
    listing_price_stats, listing_price_stats_display, load_catalog, offer_table, promotion_depth_display,
    resolve_catalog_snapshot, search_results, external15_v5_score, external15_v5_display,
    load_product_images,
)
from appliance_compare.presentation import (
    AVAILABILITY_LABELS, CATEGORY_NAMES, add_prices, category_mosaic, cents, draw, french_date, freshness_dot,
    identity, observation, observation_age, product_picture, product_title, retailer_label, unit_price_text,
)
from appliance_compare.branches import show_stores
from appliance_compare.laboratory import LAB_URL_PARAMS, reset_lab_state, show_replay
from appliance_compare.review_audit import discovery_score, show_review_audit
from appliance_compare.shopping_search import parse_search, suggest_search
from appliance_compare.shortlist import list_ids, prepare_lists, restore_lists, show_actions, show_lists
from appliance_compare.storefront import vector

ROOT = Path(__file__).resolve().parent


def research_enabled():
    """Research tooling is opt-in, never part of the default storefront."""
    return os.environ.get("APPLIANCE_RESEARCH_UI") == "1"


SORTS = ("Plusieurs prix d’abord", "Prix croissant", "Prix décroissant", "Prix par unité", "Plus d’enseignes")
DEFAULTS = dict(query="", category="", brand="", capacity="", energy="", available_only=True,
                bounds=None, min_retailers=1, sort=SORTS[0])
CATALOG_URL_PARAMS = ("q", "cat", "brand", "cap", "energy", "avail", "min", "max", "minret",
                      "sort", "page", "fav", "cmp")


def file_stamp(path):
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_size
    except FileNotFoundError:
        return None


@st.cache_data(show_spinner=False, max_entries=4)
def cached_catalog(root, annotations, stamps, snapshot, sorts):
    catalog = load_catalog(root, annotations, snapshot=snapshot)
    catalog["provisional_prices"] = provisional_prices(dict(catalog, matching_advisor=load_matching_advisor(str(root))))
    catalog["images"] = load_product_images(root, snapshot)
    catalog["facets"] = facets(catalog, sorts)
    return catalog


def safe_fiche_parameter(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def _query_value(name):
    value = st.query_params.get(name)
    return value[0] if isinstance(value, (list, tuple)) else value


def _catalog_url_signature():
    return tuple((key, str(_query_value(key))) for key in CATALOG_URL_PARAMS if key in st.query_params)


def _split_ids(value):
    return [item for item in str(value or "").split(",") if safe_fiche_parameter(item)]


def restore_catalog_from_url():
    """Reconstruct filters and shortlist from a shared catalogue URL once per change."""
    state = st.session_state
    signature = _catalog_url_signature()
    if signature == state.get("_catalog_url_seen"):
        return
    state["_catalog_url_seen"] = signature
    if not signature:
        return
    params = dict(signature)
    if (any(key in params for key in ("q", "cat", "brand", "cap", "energy", "avail", "min", "max",
                                      "minret", "sort", "page")) and not params.get("fiche")
            and "mode" not in st.query_params):
        st.session_state.nav = "Produits"
    filters = DEFAULTS.copy()
    filters.update({
        "query": params.get("q", ""),
        "category": params.get("cat", ""),
        "brand": params.get("brand", ""),
        "capacity": params.get("cap", ""),
        "energy": params.get("energy", ""),
        "available_only": params.get("avail", "1") != "0",
    })
    try:
        low, high = (float(params[k]) if k in params and params[k] != "" else None for k in ("min", "max"))
        filters["bounds"] = None if low is None and high is None else (low, high)
    except ValueError:
        pass
    if "minret" in params:
        try:
            filters["min_retailers"] = max(1, int(params["minret"]))
        except ValueError:
            pass
    if params.get("sort") in SORTS:
        filters["sort"] = params["sort"]
    state.filters = filters
    state.manual_filters = filters.copy()
    state.last_search = filters["query"]
    try:
        state.page = max(0, int(params.get("page", "0")))
    except ValueError:
        state.page = 0
    if "fav" in params or "cmp" in params:
        restore_lists(_split_ids(params.get("cmp")), _split_ids(params.get("fav")))


def write_catalog_url():
    """Keep the URL shareable while preserving product and replay route parameters."""
    state = st.session_state
    filters = state.get("filters", DEFAULTS)
    values = {}
    for key, name in (("q", "query"), ("cat", "category"), ("brand", "brand"),
                      ("cap", "capacity"), ("energy", "energy")):
        if filters.get(name):
            values[key] = str(filters[name])
    if not filters.get("available_only", True):
        values["avail"] = "0"
    bounds = filters.get("bounds")
    if bounds:
        if bounds[0] is not None:
            values["min"] = str(bounds[0])
        if bounds[1] is not None:
            values["max"] = str(bounds[1])
    if filters.get("min_retailers", 1) > 1:
        values["minret"] = str(filters["min_retailers"])
    if filters.get("sort") != SORTS[0]:
        values["sort"] = str(filters.get("sort", SORTS[0]))
    if state.get("page", 0) > 0:
        values["page"] = str(state["page"])
    compare, favorites = list_ids()
    if favorites:
        values["fav"] = ",".join(favorites)
    if compare:
        values["cmp"] = ",".join(compare)
    for key in CATALOG_URL_PARAMS:
        if key in values:
            if _query_value(key) != values[key]:
                st.query_params[key] = values[key]
        elif key in st.query_params:
            del st.query_params[key]
    state["_catalog_url_seen"] = _catalog_url_signature()


def current_catalog(annotations):
    snapshot = resolve_catalog_snapshot(os.environ.get("APPLIANCE_CATALOG_SNAPSHOT") or "run14")
    paths = catalog_snapshot_paths(ROOT, snapshot)
    files = [paths["primary_offer_listings"], paths["scoped_listings"], paths["summary"], paths["db"],
             paths["catalog_dir"] / "product_images.csv"]
    files.extend([ROOT / MATCHING_ARTIFACT_RELATIVE, ROOT / MATCHING_MANIFEST_RELATIVE])
    if annotations:
        files.append(annotations)
    # Streamlit does not invalidate a cached function when a helper's UI options change.
    catalog = cached_catalog(ROOT, annotations, tuple(file_stamp(p) for p in files), snapshot, SORTS)
    catalog["matching_advisor"] = load_matching_advisor(str(ROOT))
    return catalog


def prepare_shopping(catalog):
    state = st.session_state
    state.setdefault("filters", DEFAULTS.copy())
    state.setdefault("manual_filters", state.filters.copy())
    state.setdefault("page", 0)
    prepare_lists(catalog)
    if "pending_search" in state:
        raw = state.pop("pending_search").strip()
        parsed = parse_search(raw, catalog["offers"])
        if set(parsed) == {"query"} and raw.isascii():
            parsed["query"] = raw
        state.filters = dict(state.manual_filters, **parsed)
        state.last_search = raw
    ids = {r["listing_id"] for r in catalog["offers"]}
    if state.get("detail_id") not in ids:
        state.detail_id = None
    state.recent_ids = [i for i in state.get("recent_ids", []) if i in ids][:3]
    for name, choices in catalog["facets"].items():
        if state.filters[name] not in choices:
            state.filters[name] = DEFAULTS[name]
            state.page = 0
            state.detail_id = None
    write_catalog_url()


def start_search(query="", category="", bounds=None):
    navigate("Produits")
    st.session_state.filters = dict(DEFAULTS, category=category, bounds=bounds)
    st.session_state.manual_filters = st.session_state.filters.copy()
    st.session_state.last_search = query
    if query:
        st.session_state.pending_search = query
    st.session_state.page = 0


def submit_home():
    start_search(st.session_state.home_query.strip())


def open_listing(identity, filters=None):
    state = st.session_state
    origin = state.get("store_origin")
    state.initial_possible = origin[1] if origin and origin[0] == identity else True
    state.pop("show_provisional_offers", None)
    state.offer_filters = filters
    navigate("Produits")
    state.detail_id = identity
    state.recent_ids = [identity] + [i for i in state.recent_ids if i != identity][:2]
    st.query_params["fiche"] = identity
    state.route_fiche = identity


def change_filter(name):
    state = st.session_state
    if name == "bounds":
        bounds = (state.min_dh, state.max_dh)
        state.filters[name] = None if bounds == (None, None) else bounds
        state.manual_filters[name] = state.filters[name]
    elif name == "query":
        state.pending_search = state.search_query
    else:
        state.filters[name] = state["search_" + name]
        state.manual_filters[name] = state.filters[name]
    state.page = 0
    state.detail_id = None


def facets(catalog, sorts=SORTS):
    rows = catalog["offers"]
    categories = {r["prepared_category"] for r in rows}
    maximum = max((c["retailer_count"] for c in catalog_cards(catalog, {})), default=1)
    return {
        "category": [""] + [c for c in CATEGORY_NAMES if c in categories],
        "brand": [""] + sorted({r["normalized_brand"] for r in rows} - {""}),
        "capacity": [""] + sorted({capacity_label(r) for r in rows} - {""}),
        "energy": [""] + sorted({r.get("raw_energy_class", "") for r in rows} - {""}),
        "sort": sorts if maximum > 1 else sorts[:-1], "min_retailers": list(range(1, maximum + 1)),
    }


def show_filters(catalog):
    filters = st.session_state.filters
    options = catalog["facets"]

    def widget(name):
        key = "search_" + name
        st.session_state[key] = st.session_state.get("last_search", filters[name]) if name == "query" else filters[name]
        return dict(key=key, on_change=change_filter, args=(name,))

    def choose(column, name, label):
        if len(options[name]) > 1:
            column.selectbox(label, options[name], format_func=lambda x: str(CATEGORY_NAMES.get(x, x)) if x else "Toutes",
                             **widget(name))

    with st.container(key="filters"):
        st.text_input("Recherche", placeholder="Marque, appareil ou référence…", **widget("query"),
                      label_visibility="collapsed")
        with st.expander("Filtres et tri"):
            left, right = st.columns(2)
            choose(left, "category", "Catégorie")
            choose(left, "sort", "Trier par")
            choose(right, "brand", "Marque")
            choose(left, "capacity", "Capacité")
            choose(right, "energy", "Classe énergétique")
            choose(left, "min_retailers", "Nombre minimum d’enseignes confirmées")
            right.checkbox("Disponible au relevé avec un prix", **widget("available_only"))
            low, high = filters["bounds"] or (None, None)
            for col, key, label, value in ((left, "min_dh", "Prix minimum", low), (right, "max_dh", "Prix maximum", high)):
                st.session_state[key] = value
                col.number_input(label + " (MAD)", min_value=0.0, step=1.0, format="%.2f",
                                 placeholder="Sans limite", key=key, on_change=change_filter, args=("bounds",))
        if filters != DEFAULTS:
            with st.container(key="chips"):
                for name, value in filters.items():
                    if name != "query" and value != DEFAULTS[name]:
                        st.button(filter_label(name, value) + " ×", key="remove_" + name,
                                  on_click=remove_filter, args=(name,))
                st.button("Réinitialiser", on_click=start_search, key="reset")
    if low is not None and high is not None and high < low:
        st.warning("Le prix minimum doit être inférieur ou égal au prix maximum.")
        st.button("Inverser les deux montants", on_click=swap_budget)
        return False
    return True


def swap_budget():
    state = st.session_state
    low, high = state.filters["bounds"]
    state.filters["bounds"] = state.manual_filters["bounds"] = (high, low)
    state.page = 0


def remove_filter(name):
    st.session_state.filters[name] = DEFAULTS[name]
    st.session_state.manual_filters[name] = DEFAULTS[name]
    st.session_state.page = 0


def filter_label(name, value):
    if name == "bounds":
        low, high = value
        return " · ".join(f"{prefix} {v:g} MAD" for prefix, v in (("Min.", low), ("Max.", high)) if v is not None)
    if name == "min_retailers":
        return f"{value} enseignes ou plus"
    if name == "available_only":
        return "Indisponibles incluses"
    return str(CATEGORY_NAMES.get(value, value))


def recommended(catalog, selected=None, filters=None):
    scope = dict(filters or {}, available_only=True)
    if selected:
        scope["category"] = selected["prepared_category"]
    ranked = []
    for card in search_results(catalog, scope):
        row = card["selected"]
        score = discovery_score(row)
        if score < 65:
            continue
        if selected:
            if any(r["listing_id"] == selected["listing_id"] for r in card["members"]):
                continue
            if not row["prepared_reference"] or row["prepared_reference"] == selected["prepared_reference"]:
                continue
            if capacity_label(selected) and capacity_label(selected) == capacity_label(row):
                score += 25
            if cents(selected):
                score -= min(30, 30 * abs(cents(row) / cents(selected) - 1))
        priority = (card["retailer_count"] > 1, bool(card["possible"])) if not selected else ()
        ranked.append(((priority, score, row["observed_at_utc"]), card))
    seen = set()
    for _, card in sorted(ranked, key=lambda item: item[0], reverse=True):
        row = card["selected"]
        key = row["prepared_reference"] if selected else row["prepared_category"]
        if key not in seen:
            seen.add(key)
            yield card


@st.cache_data(show_spinner=False, max_entries=4)
def observed_drops(db, stamp):
    """Compare the last two usable daily observations of each individual listing."""
    from contextlib import closing
    from scripts.train_next_check import _daily_records, connect_read_only, load_observations, quarantine_observations

    try:
        with closing(connect_read_only(db)) as con:
            rows = load_observations(con)
        rows["parser_version"] = rows.parser_version.fillna("").str.strip()
        daily = _daily_records(quarantine_observations(rows[rows.parser_version != ""]))
        usable = daily[(daily.availability_status == "available") & (daily.price_mad_cents > 0)]
        pairs = usable.sort_values("_day").groupby("listing_id").tail(2)
        drops = []
        for key, group in pairs.groupby("listing_id"):
            if len(group) != 2:
                continue
            before, after = map(int, group.price_mad_cents)
            if after < before:
                start, end = group["_day"].dt.date
                drops.append(((before-after)/before, key, before, after, start, end))
        return sorted(drops, reverse=True)
    except (OSError, sqlite3.Error, pd.errors.DatabaseError, ValueError, KeyError):
        return []


def _drop_ticker_item(change, key, row, before, after, start, end, duplicate=False):
    tabindex = ' tabindex="-1"' if duplicate else ""
    pct = f"−{change:.1%}".replace(".", ",")
    return (f'<a class="drop-ticker-item" href="?fiche={quote(key)}"{tabindex}>'
            f'<span class="drop-ticker-pct">{pct}</span>'
            f'<span class="drop-ticker-copy"><strong>{escape(product_title(row))}</strong>'
            f'<small>{escape(retailer_label(row["retailer_id"]))} · '
            f'{escape(format_price(before))} → {escape(format_price(after))} · '
            f'{french_date(start)} → {french_date(end)}</small></span></a>')


def _promo_ticker_item(row, discount, duplicate=False):
    tabindex = ' tabindex="-1"' if duplicate else ""
    pct = f"−{discount:.1f}".replace(".", ",") + " %"
    before = int(float(row["struck_price_mad_cents"]))
    return (f'<a class="drop-ticker-item" href="?fiche={quote(row["listing_id"])}"{tabindex}>'
            f'<span class="drop-ticker-pct">{pct}</span>'
            f'<span class="drop-ticker-copy"><strong>{escape(product_title(row))}</strong>'
            f'<small>{escape(retailer_label(row["retailer_id"]))} · '
            f'{escape(format_price(before))} barré → {escape(format_price(cents(row)))} · '
            f'relevé {french_date(row["observed_at_utc"])}</small></span></a>')


def _ticker(items, repeat, label):
    st.html(f'<div class="drop-ticker" role="region" aria-label="{escape(label, quote=True)}">'
            f'<div class="drop-ticker-track"><div class="drop-ticker-group">{items}</div>'
            f'<div class="drop-ticker-group" aria-hidden="true">{repeat}</div></div></div>')


def show_drops(catalog, by_id):
    db = catalog_snapshot_paths(ROOT, catalog.get("snapshot"))["db"]
    drops = []
    for change, key, before, after, start, end in observed_drops(db, file_stamp(db)):
        row = by_id.get(key)
        if not row or row["usable_available_offer"] != "1" or cents(row) != after:
            continue
        if pd.to_datetime(row["observed_at_utc"], utc=True).date() != end:
            continue
        drops.append((change, key, row, before, after, start, end))
        if len(drops) == 5:
            break
    if drops:
        st.header("Les plus fortes baisses observées", anchor=False)
        st.caption("Deux derniers prix disponibles chez la même enseigne, sans interpolation. "
                   "Survolez pour mettre en pause.")
        items = "".join(_drop_ticker_item(*drop) for drop in drops)
        repeat = "".join(_drop_ticker_item(*drop, duplicate=True) for drop in drops)
        _ticker(items, repeat, "Baisses de prix récemment observées")
        return
    promotions = []
    for row in catalog["offers"]:
        if row["usable_available_offer"] != "1" or not row.get("struck_price_mad_cents"):
            continue
        depth = promotion_depth_display(row)
        if depth["present"] and depth["discount_pct"] > 0:
            promotions.append((depth["discount_pct"], row))
    promotions.sort(key=lambda item: item[0], reverse=True)
    if not promotions:
        return
    promotions = promotions[:5]
    st.header("Remises affichées par les enseignes", anchor=False)
    st.caption("Prix barré comparé au prix affiché au relevé. Promesse commerciale, pas une baisse historique. "
               "Survolez pour mettre en pause.")
    items = "".join(_promo_ticker_item(row, discount) for discount, row in promotions)
    repeat = "".join(_promo_ticker_item(row, discount, duplicate=True) for discount, row in promotions)
    _ticker(items, repeat, "Remises affichées par les enseignes")


def hero_preview(card, image_url=None):
    """Compact snapshot using real catalog prices, not a decorative mock-up."""
    row = card["selected"]
    category = row["prepared_category"]
    prices = priced_rows(card["members"])[:2] or [row]
    offers = []
    for index, offer in enumerate(prices):
        amount = format_price(cents(offer)) if offer["usable_available_offer"] == "1" and cents(offer) else "Prix indisponible"
        best = index == 0 and len(prices) > 1
        badge = f'<span class="hero-best">{price_heading(prices)}</span>' if best else ""
        offers.append(
            f'<div class="hero-offer {"recent" if recent_price(offer) else "old"}"><div><strong>{escape(retailer_label(offer["retailer_id"]))}</strong>'
            f'<span class="meta">{freshness_dot(offer)}{AVAILABILITY_LABELS[offer["availability_status"]]}</span></div>'
            f'<div class="hero-offer-price"><strong class="{"good" if best and recent_price(offer) else ""}">{amount}</strong>{badge}</div></div>'
        )
    return (
        '<div class="hero-preview">'
        '<div class="hero-card-top"><span>Aperçu du catalogue</span><span>Prix relevés en ligne</span></div>'
        f'<div class="model">{product_picture(category, image_url)}'
        f'<div><div class="hero-title">{escape(product_title(row))}</div>'
        f'<div class="meta model-reference">{escape(identity(row))}</div></div></div>'
        f'<div class="hero-offers">{"".join(offers)}</div></div>'
    )


def show_home(catalog: dict) -> None:
    available = filter_offers(catalog["offers"])
    picks = list(recommended(catalog))
    example = picks.pop(0) if picks else None
    project_steps = (
        ("Trouver un appareil", "Cherchez par marque, catégorie ou référence.",
         "Ouvrir le catalogue", start_search, ()),
        ("Comparer les offres en ligne", "Comparez jusqu’à trois appareils d’une même catégorie.",
         "Ouvrir le comparateur", navigate, ("Comparateur",)),
        ("Localiser les magasins", "Repérez les adresses; les prix et stocks par agence ne sont pas vérifiés.",
         "Ouvrir la carte", navigate, ("Magasins",)),
        ("Tester le modèle sur des prix historiques", "Observez le score, puis révélez les jours suivants et le verdict.",
         "Tester le modèle", navigate, ("Prévisions",)),
    )
    with st.container(key="showcase"):
        hero = st.container(key="hero")
        preview = st.container(key="hero_preview") if example else None
    with hero:
        st.html('<h1>Le bon appareil.<br><span>Au meilleur prix.</span></h1>'
                '<p>Comparez les prix de l’électroménager au Maroc.</p>')
        with st.form("home_search", border=False):
            field, submit = st.columns([4, 1])
            field.text_input("Rechercher un appareil", key="home_query", label_visibility="collapsed",
                             placeholder="Marque ou modèle…")
            submit.form_submit_button("Rechercher", type="primary", on_click=submit_home,
                                      use_container_width=True)
        with st.container(key="suggestions"):
            st.caption("Essayez")
            for term in ("SMS46NI20V", "Four Bosch", "تلاجة"):
                st.button(term, key=f"quick_{term}", on_click=start_search, args=(term,))
        retailer_count = len({row["retailer_id"] for row in available})
        category_count = len({row["prepared_category"] for row in available if row["prepared_category"]})
        available_count = f"{len(available):,}".replace(",", " ")
        st.html(
            '<div class="hero-signals">'
            f'<div class="hero-signal"><strong>{available_count}</strong><span>offres avec prix</span></div>'
            f'<div class="hero-signal"><strong>{retailer_count}</strong><span>enseignes visibles</span></div>'
            f'<div class="hero-signal"><strong>{category_count}</strong><span>catégories</span></div>'
            '</div>'
        )
    if preview is not None:
        with preview:
            st.html(hero_preview(example, catalog.get("images", {}).get(example["selected"]["listing_id"])))
            st.button("Voir les offres", key="hero_example_open", type="primary", use_container_width=True,
                      on_click=open_listing, args=(example["selected"]["listing_id"],))
    with st.container(key="browse"):
        st.header("Explorer par catégorie", anchor=False)
        st.button("Tout le catalogue", key="all_products", on_click=start_search)
    image_groups = {}
    for offer in catalog["offers"]:
        url = catalog.get("images", {}).get(offer["listing_id"])
        if url and offer["usable_available_offer"] == "1" and offer["prepared_category"] in CATEGORY_NAMES:
            group = image_groups.setdefault(offer["prepared_category"], [])
            if url not in group and len(group) < 4:
                group.append(url)
    with st.container(key="categories"):
        for category, name in CATEGORY_NAMES.items():
            count = sum(r["prepared_category"] == category for r in available)
            if not count:
                continue
            with st.container(key=f"tile_{category}"):
                st.html(category_mosaic(category, image_groups.get(category, [])))
                st.button(name, key=f"category_{category}", use_container_width=True,
                          on_click=start_search, kwargs={"category": category})
                st.html(f'<div class="meta">{count} offre{"s" if count != 1 else ""}</div>')
    if not catalog["offers"]:
        st.info("Aucune offre disponible pour le moment.")
        return
    by_id = {row["listing_id"]: row for row in catalog["offers"]}
    show_drops(catalog, by_id)
    if st.session_state.recent_ids:
        st.header("Consultés récemment", anchor=False)
        recent = [by_id[i] for i in st.session_state.recent_ids]
        show_cards([{"selected": r, "members": [r]} for r in recent], "recent", catalog)
    if picks:
        st.header("Notre sélection", anchor=False)
        show_cards(picks[:3], "discover", catalog)
    st.header("Par budget", anchor=False)
    with st.container(key="budgets"):
        for index, (label, bounds) in enumerate([("Moins de 2 000 MAD", (None, 1999.99)),
                                                ("2 000 à 4 000 MAD", (2000., 4000.)),
                                                ("4 000 à 7 000 MAD", (4000.01, 7000.)),
                                                ("Plus de 7 000 MAD", (7000.01, None))]):
            st.button(label, key=f"budget_{index}", on_click=start_search, kwargs={"bounds": bounds},
                      use_container_width=True)
    with st.container(key="project_path"):
        st.header("Parcours du projet", anchor=False)
        st.caption("Du repérage d’un appareil à l’exploration de son historique de prix.")
        for index, (title, description, action, callback, args) in enumerate(project_steps, start=1):
            with st.container(key=f"project_step_{index}"):
                st.html('<div class="project-step-head">'
                        f'<span class="project-step-number">{index}</span>'
                        f'<h3>{escape(title)}</h3></div>'
                        f'<p>{escape(description)}</p>')
                st.button(action, key=f"project_step_action_{index}", on_click=callback, args=args)
    st.header("Enseignes comparées", anchor=False)
    retailers = sorted({retailer_label(r["retailer_id"]) for r in available})
    st.html('<div class="retailer-row">' + ''.join(
        f'<span class="retailer-chip">{escape(name)}</span>' for name in retailers
    ) + '</div>')


def priced_rows(rows):
    return sorted((r for r in rows if r["usable_available_offer"] == "1" and cents(r)),
                  key=lambda r: (cents(r), r["listing_id"]))


def recent_price(row):
    # ponytail: seven days is a visual warning only; change eligibility after freshness-policy validation.
    age = observation_age(row)
    return age is not None and age <= 7


def price_heading(prices):
    if len(prices) < 2:
        return "Prix de cette fiche" if prices and recent_price(prices[0]) else "Dernier prix observé"
    return "Meilleur prix observé" if recent_price(prices[0]) else "Plus bas prix au relevé"


def price_line(row, *, best=False):
    amount = format_price(cents(row)) if row["usable_available_offer"] == "1" else "Prix indisponible"
    state = "recent" if recent_price(row) else "old"
    return (f'<div class="price-line {state}{" best" if best else ""}"><strong>{escape(retailer_label(row["retailer_id"]))}</strong>'
            f'<strong class="amount{" good" if best and state == "recent" else ""}">{amount}</strong>'
            f'<div class="meta">{freshness_dot(row)}{AVAILABILITY_LABELS[row["availability_status"]]}</div></div>')


def price_gap(prices):
    spread = cents(prices[-1]) - cents(prices[0])
    return "Écart entre les offres : " + (format_price(spread) if spread else "prix identiques")


def price_histogram_html(cards):
    """Distribution of the displayed cards' lowest observed prices."""
    prices = sorted(value for card in cards
                    if card["selected"]["usable_available_offer"] == "1"
                    and (value := cents(card["selected"])) is not None)
    if len(prices) < 4 or prices[0] == prices[-1]:
        return None
    count = min(8, len(prices))
    width = (prices[-1] - prices[0]) / count
    bins = [0] * count
    for value in prices:
        bins[min(count - 1, int((value - prices[0]) / width))] += 1
    peak = max(bins) or 1
    bars = "".join(
        f'<span class="price-bar" style="height:{max(3, round(n / peak * 54))}px" '
        f'title="{n} fiche{"s" if n != 1 else ""}"></span>' for n in bins)
    return ('<div class="price-histogram" role="img" aria-label="Distribution de '
            f'{len(prices)} prix, de {format_price(prices[0])} à {format_price(prices[-1])}">'
            f'<div class="price-bars">{bars}</div>'
            f'<div class="price-bar-range"><span>{format_price(prices[0])}</span>'
            f'<span>{format_price(prices[-1])}</span></div>'
            '<div class="meta">Prix des fiches affichées, offre la moins chère par fiche.</div></div>')


def show_price_card(card, section, catalog):
    row = card["selected"]
    listing_id = row["listing_id"]
    category = row["prepared_category"]
    prices = priced_rows(card["members"])
    possible = card.get("possible", catalog["provisional_prices"].get(listing_id, [])[:1])
    count = f'{len(prices)} offre' + ("s disponibles" if len(prices) != 1 else " disponible") + " au relevé"
    card_kicker = f'<div class="card-kicker"><span>{count}</span></div>'
    heading = (f'<div class="model">{product_picture(category, catalog.get("images", {}).get(listing_id))}'
               f'<div><h3 class="name">{escape(product_title(row))}</h3>'
               f'<div class="meta model-reference">{escape(identity(row))}</div></div></div>')
    lines = f'<div class="price-heading">{price_heading(prices)}</div>' if prices else ""
    lines += "".join(price_line(r, best=i == 0) for i, r in enumerate(prices)) if prices else price_line(row)
    if len(prices) > 1:
        lines += f'<div class="meta">{price_gap(prices)}</div>'
    if prices:
        unit_price = unit_price_text(prices[0])
        if unit_price:
            lines += f'<div class="unit-price">{escape(unit_price)}</div>'
    if possible:
        lines += ('<section class="similar-prices"><span class="meta">Offre similaire</span>'
                  + "".join(price_line(lead) for lead in priced_rows(possible)) + '</section>')
    st.html(card_kicker + heading + lines)
    filters = None
    if section == "results":
        filters = st.session_state.filters
    elif section == "similar":
        filters = st.session_state.get("offer_filters")
    st.button("Voir les offres", key=f"open_{section}_{listing_id}", on_click=open_listing,
              args=(listing_id, filters), type="primary", use_container_width=True)
    if section in ("results", "similar", "discover", "recent"):
        show_actions(row, section)


def show_cards(cards: list[dict], section: str, catalog: dict) -> None:
    with st.container(key=f"grid_{section}"):
        for card in cards:
            with st.container(key=f'card_{section}_{card["selected"]["listing_id"]}'):
                show_price_card(card, section, catalog)


def turn_page(page):
    st.session_state.page = page
    st.session_state.results_focus = f"results-page-{page}"


def show_products(catalog: dict) -> None:
    state = st.session_state
    if state.detail_id:
        selected = next(r for r in catalog["offers"] if r["listing_id"] == state.detail_id)
        show_detail(catalog, selected)
        return
    st.title("Catalogue", anchor=False)
    selected_count = len(state.get("shortlist_compare_ids", []))
    if not show_filters(catalog):
        return
    if selected_count:
        st.button(f"Voir mon comparatif ({selected_count}/3)", on_click=navigate, args=("Comparateur",))
    results = search_results(catalog, state.filters)
    histogram = price_histogram_html(results)
    if histogram:
        st.html(histogram)
    last = max(0, (len(results) - 1) // 12)
    state.page = page = max(0, min(last, state.page))
    if not results:
        st.info("Aucun résultat. Essayez une autre référence ou retirez un filtre.")
        query = state.get("last_search") or state.filters["query"]
        if query and any(value != DEFAULTS[name] for name, value in state.manual_filters.items()):
            st.button("Rechercher sans mes filtres", on_click=start_search, args=(query,))
        for i, suggestion in enumerate(suggest_search(query, catalog["offers"])[:3]):
            st.button("Essayer : " + suggestion, key=f"suggest_{i}", on_click=start_search, args=(suggestion,))
        return
    total = f"{len(results):,}".replace(",", " ")
    st.header(f"{total} résultat{'s' if len(results) > 1 else ''}", anchor=f"results-page-{page}")
    show_cards(results[page * 12:(page + 1) * 12], "results", catalog)
    if not last:
        return
    with st.container(key="pages"):
        st.button("Précédent", disabled=page == 0, on_click=turn_page, args=(page - 1,))
        st.write(f"{page + 1} / {last + 1}")
        st.button("Suivant", disabled=page == last, on_click=turn_page, args=(page + 1,))


def show_detail(catalog: dict, selected: dict) -> None:
    st.button("Retour aux résultats", on_click=navigate, key="back")
    filters = st.session_state.get("offer_filters")
    compatible, conflicts, filtered = shopper_offers(selected, catalog, filters)
    primary = [r for r in compatible if r["match_status"] in ("Selected listing", "Human-confirmed declaration")]
    usable = priced_rows(primary)
    retailer_count = len({r["retailer_id"] for r in usable})
    best = usable[0] if usable else selected
    category = selected["prepared_category"]
    snapshot = catalog.get("snapshot")
    with st.container(key="product_intro"):
        energy = "Classe " + selected["raw_energy_class"] if selected.get("raw_energy_class") else "Classe énergétique non renseignée"
        st.html(f'<div class="model">{product_picture(category, catalog.get("images", {}).get(selected["listing_id"]))}'
                f'<div><h1>{escape(product_title(selected))}</h1>'
                f'<div class="meta model-reference">{escape(identity(selected))}</div>'
                f'<div class="meta">{escape(energy)}</div>'
                '<a class="history-link" href="#historique-prix">Historique des prix</a></div></div>')
        st.button("Voir la carte des magasins", key="nearby", on_click=navigate,
                  args=("Magasins",), use_container_width=True)
    offers = st.container(key="decision")
    with offers:
        st.header("Où acheter ?", anchor=False)
        if usable:
            state = "recent" if recent_price(best) else "old"
            st.html(f'<div class="best-price {state}"><div>{price_heading(usable)}'
                    f'<div class="price{" good" if state == "recent" else ""}">{format_price(cents(best))}</div>'
                    f'<strong>{escape(retailer_label(best["retailer_id"]))}</strong>'
                    f'<div class="meta">{freshness_dot(best)}{AVAILABILITY_LABELS[best["availability_status"]]}</div></div>'
                    + (f'<div>{price_gap(usable)}</div>' if retailer_count > 1 else "") + '</div>')
        else:
            st.caption("Aucun prix disponible pour cette fiche au dernier relevé.")
        if filtered:
            st.button("Voir aussi les offres hors filtres", key="all_offers", on_click=open_listing,
                      args=(selected["listing_id"],))
        show_offer_rows(compatible)
        st.caption("Prix en ligne au relevé. Vérifiez les frais de livraison, les taxes et les coupons chez l’enseigne.")
    with offers:
        if conflicts:
            with st.expander(f"Variantes exclues ({len(conflicts)})"):
                show_offers(conflicts)
        with st.container(key="model_actions"):
            st.caption("Offre sélectionnée : " + retailer_label(selected["retailer_id"]))
            show_actions(selected, "detail")
    st.header("Historique des prix", anchor="historique-prix")
    with st.expander("Prix relevés chez " + retailer_label(selected["retailer_id"])):
        show_history(selected, snapshot)
    with st.expander("Signal de baisse dans les 15 jours · exploratoire"):
        try:
            forecast = external15_v5_display(external15_v5_score(ROOT, selected, snapshot=snapshot))
        except Exception:
            forecast = external15_v5_display(None)
        if forecast["available"]:
            st.write(forecast["text"])
            st.caption("Prévision affichée séparément des prix observés. "
                       "Modèle exploratoire entraîné sur le panneau marocain en MAD ; "
                       "une fenêtre de 15 jours complète reste inconnue sans historique suffisant.")
        else:
            st.caption(forecast["text"])
    if research_enabled() and st.checkbox("Indicateurs expérimentaux", key="show_experiments"):
        show_price_outlook(selected, snapshot)
        show_market_position(selected["listing_id"], snapshot)
    alternatives = list(recommended(catalog, selected))[:3]
    if alternatives:
        st.header("Autres modèles à comparer", anchor=False)
        st.caption("Même catégorie, avec priorité à la capacité et au prix proches. Ce ne sont pas des offres équivalentes.")
        show_cards(alternatives, "similar", catalog)


STATUS_LABELS = {"Selected listing": "Fiche sélectionnée", "Human-confirmed declaration": "Même modèle confirmé",
                 PROVISIONAL_STATUS: "Offre similaire", "Conflicting variant — do not compare": "Variante exclue"}


def show_offers(rows: list[dict]) -> None:
    values = [{"Enseigne": retailer_label(r["retailer_id"]), "Titre": r["raw_title"],
               "Référence": r["prepared_reference"],
               "Prix": format_price(cents(r) if r["usable_available_offer"] == "1" else None),
               "Remise sur prix barré": offer["Promotion vs prix barré"].replace(".", ","),
               "Relevé": observation(r), "Statut": STATUS_LABELS[r["match_status"]],
               "Indices": r["match_flags"], "Source": r["product_url"]}
              for r, offer in zip(rows, offer_table(rows))]
    st.dataframe(values, hide_index=True, use_container_width=True,
                 column_config={"Source": st.column_config.LinkColumn("Source", display_text="Voir l’offre")})


def show_offer_rows(rows: list[dict]) -> None:
    unavailable = []
    for provisional in (False, True):
        group = [r for r in rows if (r["match_status"] == PROVISIONAL_STATUS) == provisional]
        if provisional and group:
            if not st.checkbox(f"Inclure les offres similaires ({len(group)})",
                               value=st.session_state.get("initial_possible", True), key="show_provisional_offers",
                               help="Même référence, mais équivalence non confirmée. Ces prix ne déterminent jamais le meilleur prix de cette fiche."):
                break
        ranked = priced_rows(group)
        for row in ranked:
            show_offer(row)
        unavailable.extend(r for r in group if r["usable_available_offer"] != "1")
    if unavailable:
        with st.expander(f"Offres sans prix disponible ({len(unavailable)})"):
            for row in unavailable:
                show_offer(row)


def show_offer(row):
    provisional = row["match_status"] == PROVISIONAL_STATUS
    available = row["usable_available_offer"] == "1"
    with st.container(key=f'offer_{row["listing_id"]}'):
        info, action = st.columns([3, 2])
        status = STATUS_LABELS[row["match_status"]]
        state = "similar" if provisional else "recent" if recent_price(row) else "old"
        info.html(f'<div class="quote {state}"><strong>{escape(retailer_label(row["retailer_id"]))}</strong>'
                  f'<strong class="amount">{format_price(cents(row)) if available else "Prix indisponible"}</strong></div>'
                  f'<div class="meta">{freshness_dot(row)}{AVAILABILITY_LABELS[row["availability_status"]]}</div>'
                  f'<span class="{"caution" if provisional else "meta"}">{status}</span>')
        action.link_button("Voir chez " + retailer_label(row["retailer_id"]), row["product_url"], use_container_width=True,
                           type="primary" if not provisional and available else "secondary")
        if row["match_status"] != "Selected listing":
            info.button("Voir l’historique chez " + retailer_label(row["retailer_id"]),
                        key="choose_" + row["listing_id"], on_click=open_listing,
                        args=(row["listing_id"], st.session_state.get("offer_filters")))
        # Unavailable rows already sit in a disclosure; Streamlit cannot nest expanders.
        details = st.expander("Détails de l’offre") if available else st.container()
        with details:
            st.caption(observation(row))
            st.html(f'<div>{escape(row["raw_title"])}</div>')
            flags = " | ".join(filter(None, [row["match_flags"], row["review_flags"]]))
            st.caption(f"Référence : {row['prepared_reference'].upper() or 'Inconnue'}")
            if research_enabled():
                st.caption(f"Horodatage UTC : {row['observed_at_utc']} · Indices : {flags or 'Aucun'}")
            advisory = row.get("matching_advisory")
            if advisory and research_enabled():
                value = f"{advisory['value'] * 100:.1f}".replace(".", ",")
                kind = "probabilité" if advisory["kind"] == "probability" else "similarité"
                st.caption(f"Signal expérimental du modèle d’appariement : {value} % ({kind}). "
                           "Il aide à trier les vérifications et ne confirme jamais l’équivalence.")
            depth = promotion_depth_display(row)
            if depth["present"]:
                discount = f"{depth['discount_pct']:.1f}".replace(".", ",")
                struck = format_price(int(float(row["struck_price_mad_cents"])))
                st.caption(f"Prix barré affiché : {struck}. Remise de {discount} % au relevé. "
                           "Cette remise ne prédit pas une baisse future.")
                if depth["badge"]:
                    st.write("Remise affichée d’au moins 10 % sur le prix barré")
            else:
                st.caption(depth["text"])


def show_price_outlook(selected: dict, snapshot: str | None = None) -> None:
    st.subheader("Évolution du prix relevé (descriptif)", anchor=False)
    st.caption("Statistiques descriptives des relevés de prix — constat, pas une prédiction.")
    try:
        display = listing_price_stats_display(listing_price_stats(ROOT, selected, snapshot=snapshot))
        if display["available"]:
            st.write(display["text"])
        else:
            st.caption(display["text"])
    except Exception:
        st.warning("Historique de prix indisponible.")


def show_market_position(listing_id: str, snapshot: str | None = None) -> None:
    st.subheader("Position par rapport au marché", anchor=False)
    try:
        display = market_position_display(market_position(ROOT, listing_id, snapshot=snapshot))
        if display["available"]:
            st.write(display["text"])
        else:
            st.caption(display["text"])
    except Exception:
        st.warning("Information de marché indisponible.")


@st.cache_data(show_spinner=False, max_entries=128)
def cached_history(root, listing_id, observed, stamp, snapshot):
    return listing_history(root, {"listing_id": listing_id, "observed_at_utc": observed}, snapshot=snapshot)


def show_history(selected, snapshot: str | None = None):
    try:
        snapshot_name = resolve_catalog_snapshot(snapshot)
        stamp = file_stamp(catalog_snapshot_paths(ROOT, snapshot_name)["db"])
        points = cached_history(ROOT, selected["listing_id"], selected["observed_at_utc"], stamp, snapshot_name)
    except (OSError, ValueError):
        points = []
    if not points:
        st.caption("Aucun relevé historique utilisable pour cette fiche.")
        return
    days = {date.fromisoformat(day) for day, _ in points}
    missing = (max(days) - min(days)).days + 1 - len(days)
    complete = sum(all(day + timedelta(days=i) in days for i in range(1, 16)) for day in days)
    if len(days) == 1:
        st.write(f"Un seul relevé : {format_price(points[0][1])} le {french_date(points[0][0])}.")
    elif len({value for _, value in points}) == 1:
        st.write(f"Même prix aux {len(days)} relevés : {format_price(points[0][1])}.")
    else:
        st.write(f"De {format_price(points[0][1])} à {format_price(points[-1][1])} entre le premier et le dernier relevé.")
    st.caption(f"Du {french_date(min(days))} au {french_date(max(days))} UTC · {len(days)} relevé{'s' if len(days) > 1 else ''} disponible{'s' if len(days) > 1 else ''}.")
    if research_enabled():
        st.caption(f"Jours sans prix : {missing} · Périodes complètes de 15 jours : {complete}.")
    if len(points) >= 2 and len({value for _, value in points}) > 1:
        series = pd.Series(dict(points))
        series.index = pd.to_datetime(series.index)
        fig = go.Figure()
        low, high = min(value for _, value in points) / 100, max(value for _, value in points) / 100
        fig.add_hrect(y0=low, y1=high, fillcolor="#EDF3FF", opacity=0.55, line_width=0, layer="below")
        fig.add_hline(y=low, line_dash="dot", line_color="#94a3b8",
                      annotation_text=f"Min {format_price(int(low * 100))}",
                      annotation_position="bottom left", annotation_font=dict(size=11, color="#53627a"))
        fig.add_hline(y=high, line_dash="dot", line_color="#94a3b8",
                      annotation_text=f"Max {format_price(int(high * 100))}",
                      annotation_position="top left", annotation_font=dict(size=11, color="#53627a"))
        add_prices(fig, series.asfreq("D"), "MAD")
        last_day, last_value = points[-1]
        fig.add_scatter(x=[last_day], y=[last_value / 100], mode="markers+text", text=["Dernier"],
                        textposition="top center", marker=dict(size=9, color="#2563EB"),
                        textfont=dict(size=11, color="#2563EB"), showlegend=False, hoverinfo="skip")
        if (max(days) - min(days)).days < 6:
            fig.update_xaxes(dtick=86400000)
        draw(fig)
        st.caption("Un point par jour de relevé. Les jours sans prix sont laissés vides.")


def show_matching_study(path):
    st.subheader("Étude d’appariement · 535 produits validés par règle", anchor=False)
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        legacy = "matching_evaluation" in report
        if legacy:
            study = report["matching_evaluation"]
            if study["status"] != "evaluated":
                raise ValueError
            models = study["models"]
            pairs = study["counts"]["pairs"]
            groups = len(report["confirmation_intake"]["groups"])
            summary_line = f"{pairs} paires · {groups} groupes déclarés."
            caption = ("Étude hors catalogue run13. Validation croisée par famille de produits, puis test sur des "
                       "familles à part. Le F1 équilibre les faux rapprochements et les correspondances manquées.")
            warning = ("Les déclarations incluent des revues assistées. Une référence identique peut suffire à "
                       "séparer les classes de cet échantillon. Un F1 parfait ne garantit pas la détection des "
                       "variantes en magasin.")
        else:
            if report.get("status") != "evaluated":
                raise ValueError
            study = report
            models = study["models"]
            pairs = study["counts"]["pairs"]
            dataset = study.get("dataset") or {}
            products = dataset.get("products_used", dataset.get("validated_products", "?"))
            summary_line = (f"{pairs} paires · {products} produits validés par règle · "
                            f"{len(models)} approches comparées · ancien modèle évalué sur le même test.")
            caption = ("Validation croisée par famille de produits, puis test sur des familles à part. "
                       "Les étiquettes sont issues de la validation automatique par règle, pas d’une confirmation "
                       "humaine indépendante.")
            warning = ("Une référence identique peut suffire à séparer les classes de cet échantillon. "
                       "Les scores sont des diagnostics comparatifs et ne garantissent pas la détection des "
                       "variantes en magasin.")
        rows = []
        for name, model in models.items():
            folds = [r["metrics"]["f1"] for r in model["cv"]]
            held = model["test"]["metrics"]
            rows.append({"Méthode": name, "Plis": str(len(folds)), "F1 moyen": score(sum(folds) / len(folds)),
                         "F1 test": score(held["f1"]), "Précision test": score(held["precision"]),
                         "Rappel test": score(held["recall"])})
        if not legacy:
            old = study.get("old_model_test_on_new_split")
            if old:
                rows.append({"Méthode": "Ancien modèle (test identique)", "Plis": "—", "F1 moyen": "—",
                             "F1 test": score(old.get("f1")), "Précision test": score(old.get("precision")),
                             "Rappel test": score(old.get("recall"))})
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ZeroDivisionError):
        st.info("Étude non disponible.")
        return
    st.write(summary_line)
    st.caption(caption)
    st.table(rows)
    st.warning(warning)


def show_methodology(catalog: dict | None) -> None:
    st.title("Méthodologie", anchor=False)
    st.header("Catalogue marocain", anchor=False)
    if catalog is not None:
        counts = catalog["counts"]
        stats = [("Fiches dans le périmètre", "in_scope_listings"),
                 ("Offres disponibles avec prix", "available_priced_offers"),
                 ("Groupes provisoires", "provisional_exact_groups"),
                 ("Produits déclarés par les réviseurs", "confirmed_products")]
        for col, (label, key) in zip(st.columns(4), stats):
            col.metric(label, counts[key])
        st.write(f"Catalogue actif : {catalog.get('snapshot_label') or catalog.get('snapshot') or 'run13'}.")
        annotation_env = os.environ.get("APPLIANCE_CONFIRMED_ANNOTATIONS")
        st.write(f"Déclarations actives : {Path(annotation_env).name}." if annotation_env
                 else "Aucune déclaration de groupe n’est active dans cette instance.")
        st.write(f"{counts['primary_parser_accepted']} fiches acceptées par l’analyseur principal. "
                 "Les anciens prix hors taxes ou ambigus restent en quarantaine.")
        coverage = declared_group_coverage(catalog)
        st.write(f"Ensembles déclarés multi-enseignes utilisables : {coverage['usable_multi_retailer_sets']} ; "
                 f"écart au seuil de 500 : {coverage['gap_to_500_multi_usable_products']}. "
                 "Un ensemble déclaratif n’est compté que s’il conserve au moins deux offres utilisables d’enseignes distinctes.")
    st.write("Les pages collectées sont contrôlées avant admission. Même marque, catégorie et référence complète "
             "ne forment qu’un groupe provisoire. Une déclaration humaine ne certifie pas l’identité du réviseur. "
             "Les propositions automatiques ne valident aucun produit.")
    rule_summary_path = (ROOT / "data/processed/second_retailer_acquisition_20261221/rule_validation/"
                         "rule_validated_products_v4_integrated/rule_validated_summary.json")
    try:
        rule_products = json.loads(rule_summary_path.read_text(encoding="utf-8"))["counts"]["rule_validated_products"]
        if type(rule_products) is not int or rule_products < 0:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        rule_products = None
    volume_status = (f"Objectif de volume : {rule_products} produits validés par règles, selon la clarification "
                     "de l’enseignant rapportée par l’équipe. Ce résultat n’est pas une confirmation humaine indépendante."
                     if rule_products is not None else
                     "Objectif de volume : validation par règles non disponible dans cette instance; "
                     "ne pas conclure que le seuil n’est pas atteint.")
    st.write(volume_status)
    st.caption("Disponibilité au moment du contrôle uniquement. Livraison, coupons et taxes à vérifier. "
               "Lecture seule ; droits de publication non établis.")
    st.subheader("Échantillon historique de chevauchement", anchor=False)
    processed = ROOT / "data/processed"
    try:
        report = json.loads((processed / "matching_evaluation_overlap/report.json").read_text(encoding="utf-8"))
        if not isinstance(report, dict) or not report.get("status") or not isinstance(report.get("counts"), dict):
            raise ValueError
        if report["status"] == "blocked":
            st.info("Évaluation bloquée : les annotations indépendantes et les familles disjointes sont insuffisantes.")
        with st.expander("Rapport de rapprochement"):
            st.json(report, expanded=False)
    except (OSError, ValueError):
        st.info("Rapport de rapprochement non disponible.")
    try:
        raw = (processed / "exact_key_audit_overlap/priced_evidence_review/human_review.csv").read_bytes()
        review = csv.DictReader(StringIO(raw.decode("utf-8-sig")), strict=True)
        if not {"pair_id", "listing_id_a", "listing_id_b", "label", "reviewer"}.issubset(review.fieldnames or []):
            raise ValueError
        records = list(review)
        if not records or any(None in r or None in r.values() for r in records):
            raise ValueError
        st.download_button("Télécharger la grille de révision", raw, file_name="human_review.csv", mime="text/csv")
    except (OSError, ValueError, csv.Error):
        st.info("Grille de révision non disponible.")
    st.caption("Un audit limité aux clés identiques ne mesure pas le rappel hors échantillon. "
               "Un même produit ne doit pas apparaître dans plusieurs partitions.")
    if catalog is not None:
        with st.expander("Audit des groupes et qualité des fiches"):
            show_review_audit(ROOT, catalog)
    show_matching_study(processed / "training_rule_based_535_v1/report.json")


NA = "Non disponible"


def score(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        return NA
    return f"{value:.4f}".replace(".", ",")


def show_evaluation(path):
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        if report["status"] != "trained" or report["selected_model"] != "random_forest":
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        st.info(NA)
        return

    def section(obj, key):
        child = obj.get(key)
        return child if isinstance(child, dict) else {}

    panel, labels = section(report, "panel"), section(report, "labels")
    stats = [("Relevés", panel.get("rows")), ("Produits", panel.get("products")),
             ("Fenêtres complètes", labels.get("complete_windows")), ("Fenêtres positives", labels.get("positives"))]
    for col, (label, value) in zip(st.columns(4), stats):
        col.metric(label, value if type(value) is int and value >= 0 else NA)
    st.caption("Les fenêtres se chevauchent : plusieurs fenêtres positives peuvent correspondre à une même baisse.")
    evaluation = section(report, "evaluation")
    holdout = section(evaluation, "chronological_holdout")
    families = section(holdout, "by_family")
    st.subheader("Test chronologique par famille", anchor=False)
    st.table([{"Famille": key, "Précision moyenne": score(section(families, key).get("average_precision")),
               "ROC-AUC": score(section(families, key).get("roc_auc"))}
              for key in ("dummy", "logistic", "hist_gradient_boosting", "random_forest")])
    final = section(holdout, "selected_final_model")
    st.subheader("Random Forest v1 · modèle final", anchor=False)
    for col, (key, label) in zip(st.columns(4), [("precision", "Précision"), ("recall", "Rappel"),
                                                ("f1", "F1"), ("brier", "Score de Brier")]):
        col.metric(label, score(final.get(key)))
    matrix = final.get("confusion_matrix")
    st.write("Matrice de confusion : réalité en lignes, prévision en colonnes.")
    if (isinstance(matrix, list) and len(matrix) == 2 and all(isinstance(r, list) and len(r) == 2
            and all(type(v) is int and v >= 0 for v in r) for r in matrix)):
        names = ["Pas de baisse", "Baisse"]
        st.table(pd.DataFrame(matrix, index=names, columns=names))
        st.warning(f"{matrix[0][1]} fausses alertes : une alerte n’est pas une garantie de baisse.")
    else:
        st.info(NA)
    st.subheader("Importance par permutation", anchor=False)
    st.caption("Importance globale des cinq premières variables, sans interprétation causale.")
    try:
        values = [(r["importance_mean"], r["feature"]) for r in evaluation["permutation_importance"]]
        if len(values) < 5 or any(type(v) not in (float, int) or not math.isfinite(v) or not isinstance(k, str)
                                  or not k for v, k in values):
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError):
        st.info(NA)
        return
    x, y = zip(*sorted(values)[-5:])
    fig = go.Figure(go.Bar(x=x, y=y, orientation="h", marker_color="#2457E6", texttemplate="%{x:.4f}"))
    fig.update_yaxes(automargin=True)
    draw(fig)


PAGES = ("Accueil", "Produits", "Comparateur", "Prévisions", "Magasins", "Favoris", "Prédictions", "Méthodologie")
PAGE_LABELS = {"Produits": "Catalogue", "Prédictions": "Démo 15 jours"}


def navigate(page=None):
    if page:
        st.session_state.nav = page
    state = st.session_state
    if state.get("nav") == "Magasins" and state.get("detail_id"):
        state.store_origin = (state.detail_id, state.get("show_provisional_offers", True))
    else:
        state.pop("store_origin", None)
    state.detail_id = None
    reset_lab_state()
    for key in ("fiche", *LAB_URL_PARAMS):
        if key in st.query_params:
            del st.query_params[key]
    state.route_fiche = None


def sync_product_route():
    """Reconcile browser Back/Forward with product state before rendering widgets."""
    state = st.session_state
    fiche = st.query_params.get("fiche")
    fiche = fiche if safe_fiche_parameter(fiche) else None
    previous = state.get("route_fiche")
    if fiche != previous:
        state.nav = "Produits"
        state.detail_id = fiche
        state.pop("store_origin", None)
        state.pop("show_provisional_offers", None)
    state.route_fiche = fiche


def browser_accessibility():
    """Small same-origin bridge for document language and post-pagination focus."""
    target = json.dumps(st.session_state.pop("results_focus", None))
    with st.container(key="browser_support"):
        browser_html("""<script>
const doc = window.parent.document;
doc.documentElement.lang = 'fr';
for (const label of doc.querySelectorAll('button p')) {
    if (/[\u0600-\u06ff]/u.test(label.textContent)) {
        label.lang = 'ar';
        label.dir = 'auto';
    }
}
const target = """ + target + """;
if (target) {
    const focusResults = () => {
        const heading = doc.getElementById(target);
        if (!heading) return false;
        heading.tabIndex = -1;
        heading.focus({preventScroll: true});
        heading.scrollIntoView({block: 'start'});
        return true;
    };
    if (!focusResults()) {
        const observer = new MutationObserver(() => {
            if (focusResults()) observer.disconnect();
        });
        observer.observe(doc.body, {childList: true, subtree: true});
        window.addEventListener('pagehide', () => observer.disconnect(), {once: true});
    }
}
</script>""", height=0, scrolling=False)


def render_app() -> None:
    st.html(f"<style>{(ROOT / 'app.css').read_text(encoding='utf-8')}</style>")
    sync_product_route()
    restore_catalog_from_url()
    if "nav" not in st.session_state:
        if research_enabled() and st.query_params.get("mode") == "explorer":
            st.session_state.nav = "Prédictions"
        elif st.query_params.get("mode") == "explorer" and all(st.query_params.get(k) for k in LAB_URL_PARAMS):
            st.session_state.nav = "Prévisions"
        elif safe_fiche_parameter(st.query_params.get("fiche")):
            st.session_state.nav = "Produits"
            st.session_state.detail_id = st.query_params["fiche"]
    pages = PAGES if research_enabled() else PAGES[:6]
    if st.session_state.get("nav") not in pages:
        st.session_state.nav = "Accueil"
    with st.container(key="masthead"):
        tag = vector('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">'
                     '<path d="M2 7Q2 2 7 2H20L38 20Q40 22 37 25L25 37Q22 40 19 37L2 20Z" fill="#2563EB"/>'
                     '<circle cx="10" cy="10" r="3" fill="white"/>'
                     '<path d="m13 22 6 5 9-11" fill="none" stroke="white" stroke-width="3.5" '
                     'stroke-linejoin="round" stroke-linecap="round"/></svg>', "tag")
        st.html(f'<div class="logo">{tag}<span>Soum<b>IQ</b></span></div>')
        page = st.radio("Navigation", pages, horizontal=True, key="nav", label_visibility="collapsed",
                        format_func=lambda name: PAGE_LABELS.get(name, name), on_change=navigate)
    if page in ("Prévisions", "Prédictions"):
        show_replay(ROOT)
        return
    origin = st.session_state.get("store_origin")
    if page == "Magasins" and not origin:
        show_stores(ROOT)
        return
    try:
        annotations = os.environ.get("APPLIANCE_CONFIRMED_ANNOTATIONS")
        catalog = current_catalog(Path(annotations) if annotations else None)
    except (ValueError, KeyError, OSError, TypeError, csv.Error, sqlite3.Error) as error:
        st.error("Catalogue indisponible : les données n’ont pas pu être vérifiées.")
        if page == "Méthodologie":
            st.text(str(error))
            show_methodology(None)
        return
    if page == "Magasins":
        listing_id, include_possible = origin
        selected = next((r for r in catalog["offers"] if r["listing_id"] == listing_id), None)
        filters = st.session_state.get("offer_filters")
        with st.container(key="map_nav"):
            st.button("Retour aux offres", key="map_back", on_click=open_listing, args=(listing_id, filters))
            st.button("Tous les magasins", key="clear_map", on_click=navigate, args=("Magasins",))
        if selected is None:
            st.info("Cette fiche n’est plus disponible dans le catalogue.")
            return
        compatible, _, _ = shopper_offers(selected, catalog, filters)
        show_stores(ROOT, offers=[r for r in compatible if include_possible or r["match_status"] != PROVISIONAL_STATUS])
    elif page == "Méthodologie":
        show_methodology(catalog)
    else:
        prepare_shopping(catalog)
        if page == "Produits" and "fiche" in st.query_params and not st.session_state.detail_id:
            st.query_params.clear()
            st.info("Cette fiche n’est plus disponible dans le catalogue.")
        if page == "Accueil":
            show_home(catalog)
        elif page in ("Comparateur", "Favoris"):
            st.title(page, anchor=False)
            st.caption("Sélectionnez deux ou trois appareils de la même catégorie."
                       if page == "Comparateur" else "Retrouvez ici les appareils enregistrés pendant votre visite.")
            compare_rows, favorite_rows = prepare_lists(catalog)
            show_lists(catalog, open_listing)
            if page == "Favoris" and compare_rows:
                st.button("Voir mon comparatif", on_click=navigate, args=("Comparateur",))
            if not (compare_rows if page == "Comparateur" else favorite_rows):
                with st.container(key="empty_page_action"):
                    st.button("Explorer le catalogue", type="primary", on_click=start_search)
        else:
            show_products(catalog)


def main() -> None:
    st.set_page_config(page_title="SoumIQ – Comparateur d’électroménager", layout="wide")
    render_app()
    browser_accessibility()


if __name__ == "__main__":
    main()
