"""Shared French labels and price charts for SoumIQ."""
from datetime import date, datetime, timezone
from html import escape

import pandas as pd
import streamlit as st

from appliance_compare.app_data import capacity_label, format_price
from appliance_compare.storefront import illustration

RETAILER_LABELS = {
    "electromall": "Electromall", "electro_bousfiha": "Electro Bousfiha", "electroplus": "Electroplus",
    "electrokoban": "ElectroKoban", "switch_electro": "SWITCH Electro", "tangerois": "Tangerois",
}


def retailer_label(retailer_id: str) -> str:
    return RETAILER_LABELS.get(retailer_id) or retailer_id.replace("_", " ").title()


CATEGORY_NAMES = {
    "refrigerator": "Réfrigérateurs", "washing_machine": "Lave-linge",
    "dishwasher": "Lave-vaisselle", "oven": "Fours", "cooker": "Cuisinières",
    "air_fryer": "Friteuses sans huile", "coffee_machine": "Machines à café",
    "vacuum_cleaner": "Aspirateurs", "microwave": "Micro-ondes", "blender": "Blenders",
    "iron": "Fers à repasser", "cooktop": "Tables de cuisson",
    "air_conditioner": "Climatiseurs", "freezer": "Congélateurs",
}
AVAILABILITY_LABELS = {
    "available": "Disponible au relevé", "unavailable": "Indisponible au relevé",
    "unknown": "Disponibilité inconnue", "collection_failed": "Échec du relevé",
}


def french_date(value):
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return "Date inconnue"


def cents(row):
    return int(row["price_mad_cents"]) if row["price_mad_cents"] else None


def identity(row):
    brand = row["normalized_brand"].upper() or row.get("raw_brand", "")
    return " ".join([brand, row["prepared_reference"].upper() or row["raw_title"]]).strip()


CATEGORY_TITLES = {
    "refrigerator": "Réfrigérateur", "washing_machine": "Lave-linge",
    "dishwasher": "Lave-vaisselle", "oven": "Four", "cooker": "Cuisinière",
    "air_fryer": "Friteuse sans huile", "coffee_machine": "Machine à café",
    "vacuum_cleaner": "Aspirateur", "microwave": "Micro-ondes", "blender": "Blender",
    "iron": "Fer à repasser", "cooktop": "Table de cuisson",
    "air_conditioner": "Climatiseur", "freezer": "Congélateur",
}


def product_title(row):
    category = CATEGORY_TITLES.get(row.get("prepared_category"))
    if not category:
        return identity(row)
    brand = row.get("normalized_brand") or row.get("raw_brand", "")
    title = f"{brand.upper()} — {category}" if brand else category
    capacity = capacity_label(row)
    return f"{title} · {capacity}" if capacity else title


def product_picture(category, image_url=None):
    """Source-page product photo over the original category illustration fallback."""
    fallback = illustration(category)
    if not image_url:
        return f'<div class="picture {category}">{fallback}</div>'
    return (f'<div class="picture {category}">{fallback}'
            f'<img class="product-photo" src="{escape(image_url, quote=True)}" alt="" '
            f'loading="lazy" decoding="async" referrerpolicy="no-referrer"></div>')


def freshness_dot(row):
    """Coloured age signal; dates stay in the offer detail."""
    age = observation_age(row)
    if age is None:
        state, label = "unknown", "Ancienneté du relevé inconnue"
    elif age <= 1:
        state, label = "fresh", "Relevé récent"
    elif age <= 7:
        state, label = "recent", "Relevé de moins de 7 jours"
    else:
        state, label = "old", "Relevé de plus de 7 jours"
    return (f'<span class="freshness-dot {state}" role="img" '
            f'aria-label="{label}" title="{label}"></span>')


def category_mosaic(category, image_urls):
    """Small source-photo mosaic for category navigation; falls back to illustration."""
    urls = [url for url in (image_urls or []) if url][:4]
    if not urls:
        return illustration(category)
    photos = "".join(f'<img src="{escape(url, quote=True)}" alt="" loading="lazy" decoding="async">'
                     for url in urls)
    return f'<div class="category-mosaic count-{len(urls)}" aria-hidden="true">{photos}</div>'


def unit_price_text(row):
    """Per-litre or per-kg price only when capacity and availability are explicit."""
    try:
        amount = float(str(row.get("prepared_capacity", "")).replace(",", "."))
        price = int(row.get("price_mad_cents") or 0)
    except (TypeError, ValueError):
        return ""
    unit = row.get("capacity_unit")
    if amount <= 0 or price <= 0 or row.get("usable_available_offer") != "1" or unit not in ("l", "kg"):
        return ""
    return f"{format_price(round(price / amount))}/{'L' if unit == 'l' else 'kg'}"


def observation_age(row, today=None):
    try:
        observed = date.fromisoformat(str(row.get("observed_at_utc") or "")[:10])
    except ValueError:
        return None
    age = ((today or datetime.now(timezone.utc).date()) - observed).days
    return age if age >= 0 else None


def observation(row):
    age = observation_age(row)
    when = f'Relevé le {french_date(row.get("observed_at_utc"))} UTC'
    if age is None:
        when += " · ancienneté inconnue"
    elif age == 0:
        when += " · aujourd’hui"
    elif age == 1:
        when += " · il y a 1 jour"
    else:
        when += f" · il y a {age} jours"
    return f'{when} · {AVAILABILITY_LABELS[row["availability_status"]]}'


def percent(value, digits=1, signed=False):
    return format(value, ("+" if signed else "") + f".{digits}%").replace(".", ",").replace("%", " %")


def draw(fig):
    fig.update_layout(
        template="plotly_white",
        font=dict(family="Manrope, Segoe UI, system-ui, sans-serif", color="#0d1e3a", size=12),
        margin=dict(l=4, r=10, t=14, b=6), height=292, separators=", ",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        showlegend=len(fig.data) > 1,
        legend=dict(orientation="h", y=-0.22, font=dict(size=11), bgcolor="rgba(0,0,0,0)"),
        hoverlabel=dict(bgcolor="#0d1e3a", font=dict(color="#ffffff", size=12)),
    )
    st.plotly_chart(fig, use_container_width=True, theme=None, config={"displayModeBar": False})


def add_prices(fig, series, currency, name="Historique", color="#2563EB"):
    fig.add_scatter(x=series.index, y=series / 100, mode="lines+markers", name=name,
                    line=dict(color=color, width=2.6), marker=dict(size=5.5, color="#ffffff",
                    line=dict(width=2, color=color)), connectgaps=False,
                    text=[format_price(int(p), currency) if pd.notna(p) else "" for p in series],
                    hovertemplate="%{x|%d/%m/%Y} : %{text}<extra></extra>")
    fig.update_xaxes(tickformat="%d/%m", nticks=6, showgrid=False, showline=True,
                     linecolor="#dce4ef", tickcolor="#dce4ef", ticks="outside", ticklen=4,
                     tickfont=dict(size=11, color="#53627a"))
    fig.update_yaxes(title=dict(text=currency, font=dict(size=11, color="#53627a")),
                     gridcolor="#e8edf6", zeroline=False, automargin=True,
                     tickfont=dict(size=11, color="#53627a"))
