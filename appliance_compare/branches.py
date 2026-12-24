"""Retailer locations with source-specific evidence and optional online quotes.
Manual positions are used for straight-line distances only; directions links
contain only the destination coordinates.
"""

from __future__ import annotations

import csv
import json
import math
from collections import Counter
from html import escape
from pathlib import Path

import streamlit as st
from streamlit.components.v1 import html

from appliance_compare.app_data import PROVISIONAL_STATUS, format_price, load_verified_stores
from appliance_compare.presentation import cents, french_date, identity, observation, retailer_label
from appliance_compare.showrooms import resolved_showrooms, retained_showrooms

EARTH_RADIUS_KM = 6371.0088
_REQUIRED = ("store_id", "city", "address", "store_name", "retailer_name",
             "checked_at_utc", "latitude", "longitude", "source_url")


def parse_manual_coordinates(latitude_text, longitude_text):
    """(latitude, longitude) from typed text (French comma allowed), else None."""

    def parse(value, maximum):
        if not isinstance(value, str):
            return None
        cleaned = value.strip().replace("\u2212", "-").replace(",", ".")
        if not cleaned:
            return None
        try:
            number = float(cleaned)
        except ValueError:
            return None
        if not math.isfinite(number) or abs(number) > maximum:
            return None
        return number

    latitude = parse(latitude_text, 90)
    longitude = parse(longitude_text, 180)
    if latitude is None or longitude is None:
        return None
    return (latitude, longitude)


def straight_line_km(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def format_distance(km):
    if int(km) == 0:
        return f"À {int(round(km * 1000))} m à vol d’oiseau"
    return f"À {km:.1f}".replace(".", ",") + " km à vol d’oiseau"


def _load_stores(root):
    try:
        stores = [r for r in load_verified_stores(root) if all(r.get(k) for k in _REQUIRED)]
    except (ValueError, TypeError, OSError, KeyError, csv.Error):
        stores = []
    known = {r['store_id'] for r in stores}
    for source in (retained_showrooms(root), resolved_showrooms(root)[0]):
        for row in source:
            if row['store_id'] not in known and all(row.get(k) for k in _REQUIRED):
                known.add(row['store_id'])
                stores.append(row)
    return stores


def _manual_position():
    state = st.session_state
    if not state.get("store_use_position"):
        return None, "off"
    lat_text = state.get("store_latitude", "")
    lon_text = state.get("store_longitude", "")
    position = parse_manual_coordinates(lat_text, lon_text)
    if position is not None:
        return position, "ok"
    if isinstance(lat_text, str) and isinstance(lon_text, str) and not lat_text.strip() and not lon_text.strip():
        return None, "empty"
    return None, "invalid"


def _map_quotes(stores, offers):
    """Attach online observations to retailers, never infer a branch price or stock."""
    offers = [r for r in offers if r["match_status"] in
              ("Selected listing", "Human-confirmed declaration", PROVISIONAL_STATUS)]
    usable = [r for r in offers if r["usable_available_offer"] == "1"
              and r["match_status"] != PROVISIONAL_STATUS]
    lowest = min(map(cents, usable)) if len({r["retailer_id"] for r in usable}) > 1 else None
    quotes = {}
    for store in stores:
        retailer = store.get("retailer_id")
        name = store["retailer_name"].casefold().removesuffix(".ma")
        if retailer:
            matches = [r for r in offers if r["retailer_id"] == retailer]
        else:
            matches = [r for r in offers if retailer_label(r["retailer_id"]).casefold() == name]
        if len(matches) != 1:
            continue
        row = matches[0]
        provisional = row["match_status"] == PROVISIONAL_STATUS
        available = row["usable_available_offer"] == "1"
        if not available:
            color, label = "#64748B", "Sans prix disponible"
        elif provisional:
            color, label = "#B45309", "Offre similaire"
        elif lowest is not None and cents(row) == lowest:
            color, label = "#047857", "Meilleur prix observé"
        else:
            color, label = "#2563EB", "Prix relevé"
        price = format_price(cents(row)) if available else "Prix indisponible"
        text = f"En ligne : {price} · {observation(row)}"
        if provisional:
            text += " · Offre similaire"
        elif available and lowest is not None and cents(row) == lowest:
            text += " · " + label
        if available:
            label = f'{retailer_label(row["retailer_id"])} : {price} · {label}'
        quotes[store["store_id"]] = (color, label, text)
    return quotes


def show_stores(root: Path, *, offers: list[dict] | None = None) -> None:
    if offers:
        selected = next(r for r in offers if r["match_status"] == "Selected listing")
        st.title(identity(selected), anchor=False)
        st.caption("Relevés en ligne uniquement.")
    else:
        st.title("Trouver un magasin", anchor=False)
        st.caption("Choisissez une ville ou localisez-vous pour classer les adresses par distance.")
    stores = _load_stores(root)
    if not stores:
        st.info("Aucun magasin à afficher.")
        return
    quotes = _map_quotes(stores, offers) if offers else {}
    if offers:
        stores = [s for s in stores if s["store_id"] in quotes]
        if not stores:
            st.info("Aucune adresse cartographiée pour ces offres. Consultez les sites des enseignes depuis la fiche.")
            return
    coverage = Counter(r["city"] for r in stores)
    basis_labels = {'official_branch_marker': 'Repère du localisateur', 'official_store_geo': 'Coordonnées du showroom',
                    'official_link_marker': 'Lien Maps officiel', 'retailer_data_coord': 'Coordonnées publiées par l’enseigne',
                    'address_geocode': 'Adresse géocodée (approximatif)'}
    position, position_state = _manual_position()
    distances = {}
    if position is not None:
        distances = {r["store_id"]: straight_line_km(position[0], position[1], r["latitude"], r["longitude"])
                     for r in stores}
    names = sorted({r["retailer_name"] for r in stores})
    # City-first and retailer-first are identical when either dimension is fixed.
    if len(coverage) > 1 and len(names) > 1:
        sort_options = ["Ville puis enseigne", "Enseigne puis ville"]
    else:
        sort_options = ["Ville" if len(coverage) > 1 else "Enseigne"]
    if position is not None:
        sort_options.insert(0, "Distance")
    city, retailer = "", ""
    sort = sort_options[0]
    show_sort = len(stores) > 1 and len(sort_options) > 1
    control_count = sum((len(coverage) > 1, len(names) > 1, show_sort))
    if control_count:
        controls = iter(st.columns(control_count))
        if len(coverage) > 1:
            if st.session_state.get("store_city") not in [""] + sorted(coverage):
                st.session_state["store_city"] = ""
            city = next(controls).selectbox("Ville", [""] + sorted(coverage), key="store_city",
                                            format_func=lambda v: v or "Toutes les villes")
        if len(names) > 1:
            if st.session_state.get("store_retailer") not in [""] + names:
                st.session_state["store_retailer"] = ""
            retailer = next(controls).selectbox("Enseigne", [""] + names, key="store_retailer",
                                                format_func=lambda v: v or "Toutes les enseignes")
        if show_sort:
            if st.session_state.get("store_sort") not in sort_options:
                st.session_state["store_sort"] = sort
            sort = next(controls).selectbox("Trier par", sort_options, key="store_sort")
    with st.expander("Saisir une position manuellement"):
        if st.checkbox("Utiliser une position saisie manuellement", key="store_use_position"):
            st.text_input("Latitude saisie manuellement", key="store_latitude", placeholder="Ex. : 33,5892")
            st.text_input("Longitude saisie manuellement", key="store_longitude", placeholder="Ex. : -7,6298")
            if position_state == "empty":
                st.caption("Saisissez une latitude et une longitude pour calculer les distances.")
            elif position_state == "invalid":
                st.warning("Position manuelle invalide ou incomplète : les distances sont désactivées.")
            else:
                st.checkbox("Limiter à un rayon maximal", key="store_radius_enabled")
                if st.session_state.get("store_radius_enabled"):
                    st.number_input("Rayon maximal (km)", min_value=0.5, max_value=1000.0,
                                    value=25.0, step=5.0, key="store_radius_km")
        st.caption("Les distances sont à vol d’oiseau. La saisie manuelle est utilisée pour cette session. "
                   "« Me localiser » utilise votre navigateur avec votre accord. Les tuiles chargées dépendent de la zone affichée.")
    visible = [r for r in stores if (not city or r["city"] == city)
               and (not retailer or r["retailer_name"] == retailer)]
    if position is not None and st.session_state.get("store_radius_enabled"):
        radius = st.session_state.get("store_radius_km", 25.0)
        if isinstance(radius, (int, float)) and math.isfinite(radius) and radius >= 0:
            visible = [r for r in visible if radius >= distances[r["store_id"]]]
    if not visible:
        st.info("Aucun magasin pour ces filtres. Élargissez le rayon ou retirez un filtre.")
        return
    if sort == "Distance" and position is not None:
        visible.sort(key=lambda r: (distances[r["store_id"]], r["city"], r["retailer_name"], r["store_id"]))
    elif sort == "Enseigne puis ville":
        visible.sort(key=lambda r: (r["retailer_name"], r["city"], r["store_name"], r["store_id"]))
    else:
        visible.sort(key=lambda r: (r["city"], r["retailer_name"], r["store_name"]))
    area = next(iter(coverage)) + " · " if len(coverage) == 1 else ""
    st.caption(f"{area}Adresses affichées : {len(visible)} sur {len(stores)} · Couverture partielle.")

    if offers:
        legend = dict.fromkeys((quotes[s["store_id"]][0], s["retailer_name"], quotes[s["store_id"]][2])
                               for s in visible)
        st.html('<div class="map-prices">' + ''.join(
            f'<strong style="color:{color}">{escape(name)} · {escape(text)}</strong>' for color, name, text in legend
        ) + '</div>')
    markers = []
    for store in visible:
        point = [store["latitude"], store["longitude"]]
        name = store["store_name"]
        if store["retailer_name"].casefold() not in name.casefold():
            name = store["retailer_name"] + " · " + name
        name = escape(name)
        address = store["address"]
        address = escape(address if store["city"] in address else address + ", " + store["city"])
        basis = basis_labels.get(store['verification_basis'], 'Coordonnées publiées')
        directory = store.get('evidence_level') == 'directory_unverified'
        source_label = 'Annuaire non vérifié' if directory else 'Source officielle'
        checked = f"{basis} · {french_date(store['checked_at_utc'])} UTC"
        if directory:
            checked += ' · source annuaire non vérifiée'
        url = store["source_url"]
        color, _, quote = quotes.get(store["store_id"], ("#2563EB", "", ""))
        quote_html = f'<div style="color:{color}"><strong>{escape(quote)}</strong></div>' if quote else ""
        markers.append(dict(name=name, address=address, point=point, color=color, quote=quote_html,
                            checked=escape(checked), approx=directory or store["verification_basis"] == "address_geocode",
                            source=source_label, url=escape(url), distance=distances.get(store["store_id"])))
    limit = st.session_state.get("store_radius_km", 25.0) if position and st.session_state.get("store_radius_enabled") else 0
    payload = json.dumps(dict(stores=markers, position=position, limit=limit), allow_nan=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("locator.html").read_text(encoding="utf-8")
    html(template.replace("__LOCATOR_DATA__", payload), height=700, scrolling=True)
    with st.expander("Provenance des coordonnées"):
        st.write("Les repères officiels proviennent du localisateur ou des coordonnées publiées par l’enseigne. "
                 "Quand la capture locale conservée est présente, son empreinte est revérifiée ; en déploiement sans "
                 "data/raw, le fichier traité conserve l’URL source, l’empreinte et la date de contrôle pour distinguer "
                 "leur provenance. Les pins « Adresse géocodée » sont des positions approximatives calculées depuis "
                 "l’adresse publiée par l’enseigne ou le fabricant, sans vérification sur place. "
                 "Les adresses sans correspondance vérifiable ne sont pas placées sur la carte.")
        st.dataframe([{"Magasin": r["store_name"], "Ville": r["city"], "Adresse": r["address"],
                       "Repère": basis_labels.get(r["verification_basis"], "Coordonnées publiées"),
                       "Latitude": r["latitude"], "Longitude": r["longitude"], "Vérification UTC": r["checked_at_utc"],
                       "Source": r["source_url"]} for r in visible], hide_index=True, use_container_width=True,
                     column_config={"Source": st.column_config.LinkColumn("Source")})
