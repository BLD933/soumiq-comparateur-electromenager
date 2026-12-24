"""Shared French labels and price charts for SoumIQ."""
from datetime import date

import pandas as pd
import streamlit as st

from appliance_compare.app_data import format_price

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


def observation(row):
    return f'{AVAILABILITY_LABELS[row["availability_status"]]} · {french_date(row["observed_at_utc"])} UTC'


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
