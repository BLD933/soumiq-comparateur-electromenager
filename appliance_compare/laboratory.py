"""Historical replay and session-only challenge; no scores or answers in shared URLs."""

from __future__ import annotations

from base64 import b64encode
import json
import math
import random
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from appliance_compare.app_data import format_price, load_replay, replay_window, score_replay_v5
from appliance_compare.presentation import add_prices, draw, french_date, percent

COUNTRIES = {"Maroc": "Maroc", "France": "France", "Germany": "Allemagne", "United Kingdom": "Royaume-Uni",
             "United States": "États-Unis", "Italy": "Italie", "Spain": "Espagne"}
OUTCOMES = {(True, True): "Baisse détectée", (True, False): "Fausse alerte",
            (False, True): "Baisse manquée", (False, False): "Absence de baisse prévue à juste titre"}
DEMO_ERROR = "Démonstration indisponible : historique incomplet ou incohérent."
DECK_MODE = "Défi en cinq manches"
LIVE_MODE = "Calcul du modèle"
MODES = ["Explorer", "Testez votre intuition", DECK_MODE]
LAB_URL_PARAMS = ("mode", "country", "product_id", "currency", "day")
LAB_STATE_KEYS = ("round_state", "examples", "lab_share", "lab_url_signature",
                  "lab_deck", "lab_round", "lab_answers", "lab_revealed",
                  "lab_deck_seed")
MAX_REVEALED_DAYS = 14

SUPPORTED_CURRENCY = "MAD"


def _mad_cents(cents, currency="MAD"):
    """Return MAD cents unchanged; the replay panel is MAD-only."""
    if str(currency).upper() != SUPPORTED_CURRENCY:
        raise ValueError(f"Only MAD prices are supported, got {currency!r}")
    return cents


@st.cache_data(show_spinner=False, max_entries=2)
def cached_replay(root, stamps):
    return load_replay(root)


def _iso_day(value) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _event(row) -> bool:
    return int(row.min_future_cents) * 10 <= int(row.price_cents) * 9


def _alert(row, cutoff) -> bool:
    return bool(row.probability >= cutoff)


def threshold_summary(cases, cutoff):
    """Basic holdout outcomes at the currently selected alert threshold."""
    actual = (cases["min_future_cents"].astype("int64") * 10
              <= cases["price_cents"].astype("int64") * 9)
    alert = cases["probability"].astype(float) >= cutoff
    tp = int((actual & alert).sum())
    fp = int((~actual & alert).sum())
    fn = int((actual & ~alert).sum())
    n = len(cases)
    return dict(n=n, positives=int(actual.sum()), base_rate=float(actual.mean()) if n else None,
                alerts=int(alert.sum()), precision=tp / (tp + fp) if tp + fp else None,
                recall=tp / (tp + fn) if tp + fn else None,
                tp=tp, fp=fp, fn=fn, tn=int((~actual & ~alert).sum()))


def calibration_summary(cases, bins=6):
    """Reliability bins and Brier score over holdout outcomes."""
    probabilities = cases["probability"].astype(float).to_numpy()
    actual = (cases["min_future_cents"].astype("int64") * 10
              <= cases["price_cents"].astype("int64") * 9).to_numpy()
    edges = np.linspace(0.0, 1.0, bins + 1)
    records = []
    for index in range(bins):
        selected = ((probabilities >= edges[index]) & (probabilities < edges[index + 1]
                    if index < bins - 1 else probabilities <= edges[index + 1]))
        count = int(selected.sum())
        if count:
            records.append(dict(
                lower=float(edges[index]), upper=float(edges[index + 1]), count=count,
                predicted=float(probabilities[selected].mean()),
                observed=float(actual[selected].mean())))
    if not len(actual):
        return dict(brier=None, baseline_brier=None, bins=[])
    prevalence = float(actual.mean())
    return dict(brier=float(np.mean((probabilities - actual) ** 2)),
                baseline_brier=prevalence * (1 - prevalence), bins=records)


def calibration_chart_html(cases):
    summary = calibration_summary(cases)
    if not summary["bins"]:
        return ""
    width, height, left, right, top, bottom = 660, 240, 52, 18, 22, 38
    x0, x1, y0, y1 = left, width - right, top, height - bottom

    def x_at(value):
        return x0 + value * (x1 - x0)

    def y_at(value):
        return y1 - value * (y1 - y0)

    grid = ""
    for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
        grid += (f'<line x1="{x0}" y1="{y_at(tick):.1f}" x2="{x1}" y2="{y_at(tick):.1f}" '
                 f'stroke="#DBE3EF" stroke-width="1"/>'
                 f'<text x="{x0 - 8}" y="{y_at(tick) + 4:.1f}" text-anchor="end" '
                 f'fill="#64748B" font-size="10">{int(tick * 100)} %</text>'
                 f'<text x="{x_at(tick):.1f}" y="{height - 14}" text-anchor="middle" '
                 f'fill="#64748B" font-size="10">{int(tick * 100)} %</text>')
    dots = "".join(
        f'<circle cx="{x_at(record["predicted"]):.1f}" cy="{y_at(record["observed"]):.1f}" '
        f'r="{max(4, min(8, math.sqrt(record["count"]))):.1f}" fill="#2563EB" '
        f'stroke="white" stroke-width="2"/>'
        f'<text x="{x_at(record["predicted"]) + 8:.1f}" y="{y_at(record["observed"]) - 7:.1f}" '
        f'fill="#53627A" font-size="10">{record["count"]}</text>'
        for record in summary["bins"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="Calibration du modèle : probabilité prédite contre fréquence observée">'
        f'<rect width="{width}" height="{height}" rx="10" fill="#F8FAFD"/>'
        f'{grid}'
        f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="#94A3B8" stroke-width="1"/>'
        f'<line x1="{x0}" y1="{y1}" x2="{x1}" y2="{y1}" stroke="#94A3B8" stroke-width="1"/>'
        f'<line x1="{x0}" y1="{y1}" x2="{x1}" y2="{y0}" stroke="#94A3B8" stroke-width="1" stroke-dasharray="4 3"/>'
        f'<polyline fill="none" stroke="#2563EB" stroke-width="2.5" '
        f'points="{" ".join(f"{x_at(r['predicted']):.1f},{y_at(r['observed']):.1f}" for r in summary["bins"])}"/>'
        f'{dots}'
        f'<text x="{x0}" y="13" fill="#53627A" font-size="10">Fréquence observée</text>'
        f'<text x="{x1}" y="{height - 2}" text-anchor="end" fill="#53627A" font-size="10">'
        f'Probabilité prédite · pointillé : idéal</text>'
        '</svg>')
    encoded = b64encode(svg.encode("utf-8")).decode("ascii")
    return (f'<div class="calibration-curve"><img width="660" height="240" '
            f'src="data:image/svg+xml;base64,{encoded}" '
            f'alt="Courbe de calibration : probabilité prédite contre fréquence observée">'
            '</div>')


def threshold_curve(cases):
    """Precision and recall across the replay thresholds, using holdout outcomes."""
    thresholds = [round(0.05 + i * 0.05, 2) for i in range(18)]
    return [(cutoff, threshold_summary(cases, cutoff)) for cutoff in thresholds]


def threshold_curve_html(cases, cutoff):
    if cases.empty:
        return ""
    points = threshold_curve(cases)
    width, height, left, right, top, bottom = 660, 230, 48, 18, 20, 36
    x0, x1, y0, y1 = left, width - right, top, height - bottom

    def x_at(value):
        return x0 + (value - 0.05) / 0.85 * (x1 - x0)

    def y_at(value):
        return y1 - value * (y1 - y0)

    def line(metric):
        return " ".join(f"{x_at(cutoff):.1f},{y_at(summary[metric]):.1f}"
                        for cutoff, summary in points if summary[metric] is not None)

    grid = ""
    for value in (0.0, 0.25, 0.5, 0.75, 1.0):
        grid += (f'<line x1="{x0}" y1="{y_at(value):.1f}" x2="{x1}" y2="{y_at(value):.1f}" '
                 f'stroke="#DBE3EF" stroke-width="1"/>'
                 f'<text x="{x0 - 8}" y="{y_at(value) + 4:.1f}" text-anchor="end" '
                 f'fill="#64748B" font-size="10">{int(value * 100)} %</text>')
    for value in (0.05, 0.30, 0.60, 0.90):
        grid += (f'<text x="{x_at(value):.1f}" y="{height - 14}" text-anchor="middle" '
                 f'fill="#64748B" font-size="10">seuil {value:.2f}</text>')
    selected = threshold_summary(cases, cutoff)
    dots = ""
    for metric, color in (("precision", "#2563EB"), ("recall", "#087F5B")):
        if selected[metric] is not None:
            dots += (f'<circle cx="{x_at(cutoff):.1f}" cy="{y_at(selected[metric]):.1f}" r="4" '
                     f'fill="{color}" stroke="white" stroke-width="2"/>')
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="Précision et rappel du modèle selon le seuil d’alerte">'
        f'<rect width="{width}" height="{height}" rx="10" fill="#F8FAFD"/>'
        f'{grid}'
        f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="#94A3B8" stroke-width="1"/>'
        f'<line x1="{x0}" y1="{y1}" x2="{x1}" y2="{y1}" stroke="#94A3B8" stroke-width="1"/>'
        f'<line x1="{x_at(cutoff):.1f}" y1="{y0}" x2="{x_at(cutoff):.1f}" y2="{y1}" '
        f'stroke="#B45309" stroke-width="1.5" stroke-dasharray="4 3"/>'
        f'<polyline fill="none" stroke="#2563EB" stroke-width="2.5" points="{line("precision")}"/>'
        f'<polyline fill="none" stroke="#087F5B" stroke-width="2.5" points="{line("recall")}"/>'
        f'{dots}'
        f'<rect x="{x0}" y="8" width="9" height="9" rx="2" fill="#2563EB"/>'
        f'<text x="{x0 + 14}" y="16" fill="#172338" font-size="11">Précision</text>'
        f'<rect x="{x0 + 92}" y="8" width="9" height="9" rx="2" fill="#087F5B"/>'
        f'<text x="{x0 + 106}" y="16" fill="#172338" font-size="11">Rappel</text>'
        f'<text x="{x1}" y="16" text-anchor="end" fill="#53627A" font-size="10">'
        f'seuil actuel : {cutoff:.2f}</text>'
        '</svg>')
    encoded = b64encode(svg.encode("utf-8")).decode("ascii")
    return (f'<div class="threshold-curve"><img width="660" height="230" '
            f'src="data:image/svg+xml;base64,{encoded}" '
            f'alt="Précision et rappel selon le seuil d’alerte sur les fenêtres holdout du rejeu"></div>')


def build_deck(cases: pd.DataFrame, rng: random.Random | None = None,
               rounds: int = 5) -> list[tuple[str, str, str, str]]:
    """Sample ``rounds`` distinct products, one random forecast day each."""
    rng = rng or random.Random()
    groups = cases.groupby(["country", "product_id", "currency"], sort=True)
    keys = sorted(groups.groups.keys())
    deck = []
    for country, product_id, currency in rng.sample(keys, min(rounds, len(keys))):
        days = sorted(_iso_day(d) for d in groups.get_group((country, product_id, currency))["day"])
        deck.append((country, product_id, currency, rng.choice(days)))
    return deck


def deck_scores(deck, answers, revealed, rows_by_key, cutoff):
    """(user_correct, model_correct, completed), revealed rounds only."""
    user = model = done = 0
    for i, key in enumerate(deck):
        if i >= len(revealed) or not revealed[i]:
            continue
        row = rows_by_key[key]
        event, alert = _event(row), _alert(row, cutoff)
        done += 1
        user += int(answers[i] == event) if answers[i] is not None else 0
        model += int(alert == event)
    return user, model, done


def _context(price, window):
    def fmt(base):
        try:
            base = float(base)
        except (TypeError, ValueError):
            return "indisponible"
        return percent(price / base - 1, signed=True) if math.isfinite(base) and base > 0 else "indisponible"

    return fmt(window.iloc[16:30].mean()), fmt(window.iloc[23:30].min())


def _explanation(row, window, cutoff, answer):
    """Post-reveal only. Pre-t descriptives as context, never contributions."""
    future = window.iloc[30:]
    low = int(future.min())
    price = int(row.price_cents)
    event, alert = _event(row), _alert(row, cutoff)
    avg, week = _context(price, window)
    errors = []
    if answer is not None and answer != event:
        errors.append("votre réponse")
    if alert != event:
        errors.append("le modèle")
    who = " et ".join(errors) if errors else "aucune"
    return (
        f"{OUTCOMES[alert, event]}. Minimum réel le {french_date(future.idxmin())} : "
        f"**{format_price(_mad_cents(low, row.currency))}** ({percent(low / price - 1, signed=True)}). "
        f"Objectif atteint : {'oui' if event else 'non'}. "
        f"Modèle : probabilité {percent(row.probability)} vs seuil {percent(cutoff, 2)} "
        f"({'alerte' if alert else 'pas d’alerte'}). "
        + (f"Votre réponse verrouillée : {'baisse' if answer else 'pas de baisse'}. " if answer is not None else "")
        + f"Erreur(s) : {who}. Contexte avant révélation (descriptif, pas une contribution au score) : "
        f"prix de départ à {avg} par rapport à la moyenne des 14 derniers jours disponibles, "
        f"et à {week} par rapport au minimum des 7 derniers jours disponibles."
    )


def reset_round():
    st.session_state.pop("round_state", None)


def reset_mode():
    reset_lab_state()


def reset_lab_state():
    """Call on navigation away from Prédictions (or pop LAB_STATE_KEYS)."""
    for key in LAB_STATE_KEYS:
        st.session_state.pop(key, None)


def _deck_active() -> bool:
    return bool(st.session_state.get("lab_deck")) and st.session_state.get("mode") == DECK_MODE


def guess(answer):
    current = st.session_state.round_state
    if current["answer"] is None:
        current["answer"] = answer
    if _deck_active():
        st.session_state.lab_answers[st.session_state.lab_round] = current["answer"]


def reveal():
    st.session_state.round_state["revealed"] = True
    if _deck_active():
        st.session_state.lab_revealed[st.session_state.lab_round] = True

def clamp_reveal_days(days):
    """Future chart days shown by stepping: 0..14, verdict stays hidden."""
    try:
        return max(0, min(MAX_REVEALED_DAYS, int(days or 0)))
    except (TypeError, ValueError):
        return 0

def step_reveal_day():
    """Reveal one more future chart day; never moves the forecast date."""
    current = st.session_state.get("round_state") or {}
    if current.get("revealed"):
        return
    if st.session_state.get("mode") not in ("Explorer", LIVE_MODE) and current.get("answer") is None:
        return
    current["revealed_days"] = clamp_reveal_days(current.get("revealed_days", 0) + 1)


def future_slice(window, days):
    """Baseline day plus the first ``days`` future days (clamped to 14)."""
    return window.iloc[29:30 + clamp_reveal_days(days)]

def _new_deck():
    state = st.session_state
    for key in ("lab_deck", "lab_round", "lab_answers", "lab_revealed"):
        state.pop(key, None)
    state.lab_deck_seed = random.SystemRandom().randrange(2**32)
    reset_round()




def _next_round():
    deck = st.session_state.get("lab_deck") or []
    idx = st.session_state.get("lab_round", 0)
    if len(deck) > idx + 1:
        st.session_state.lab_round = idx + 1
    reset_round()




def _param(value):
    return value[0] if isinstance(value, (list, tuple)) else value


def _share_signature():
    params = st.query_params
    return tuple((k, str(_param(params[k]))) for k in LAB_URL_PARAMS if k in params)


def _requested_case():
    params = st.query_params
    if params.get("mode") != "explorer":
        return None
    values = tuple(str(_param(params[k])) if k in params else "" for k in LAB_URL_PARAMS[1:])
    return values if all(values) else None


def _write_share_params(choice, when):
    st.query_params.from_dict(dict(zip(LAB_URL_PARAMS, ("explorer", *choice, _iso_day(when)))))
    st.session_state.lab_url_signature = _share_signature()


def _clear_share_params():
    for key in LAB_URL_PARAMS:
        if key in st.query_params:
            del st.query_params[key]
    st.session_state.pop("lab_url_signature", None)


def _preselect_from_url(groups):
    sig = _share_signature()
    state = st.session_state
    if not sig or sig == state.get("lab_url_signature"):
        return
    state.lab_url_signature = sig
    req = _requested_case()
    if req is None:
        return
    choice = req[:3]
    if choice not in groups.groups:
        return
    days = sorted(_iso_day(d) for d in groups.get_group(choice)["day"])
    if req[3] in days:
        state.market_product = choice
        state.forecast_day = pd.Timestamp(req[3])
        state.lab_share = True


def replay_chart(window, target, currency, revealed, day=0):
    fig = go.Figure()
    add_prices(fig, window.iloc[:30], currency, "Prix observé avant")
    fig.add_hline(y=target / 100, line_dash="dash", line_color="#B45309", line_width=2,
                  annotation_text="Objectif : -10 %", annotation_position="top left",
                  annotation_font=dict(color="#92400E", size=11))
    fig.add_vline(x=window.index[29], line_color="#52627A", line_width=1)
    fig.add_annotation(x=window.index[29], y=1, yref="paper", text="Départ", showarrow=False,
                       xanchor="right", yanchor="bottom", font=dict(color="#52627A", size=11))
    fig.add_vrect(x0=window.index[30], x1=window.index[44], fillcolor="#EDF3FF", layer="below", line_width=0,
                  annotation_text="15 jours suivants", annotation_position="top left",
                  annotation_font=dict(color="#53627A", size=10))
    if revealed or day:
        visible = window.iloc[29:] if revealed else future_slice(window, day)
        add_prices(fig, visible, currency, "Prix observé après", "#087F5B")
    if revealed:
        future = window.iloc[30:]
        fig.add_scatter(x=[future.idxmin()], y=[future.min() / 100], marker=dict(size=13, color="#087F5B"),
                        name="Minimum réel", mode="markers", hoverinfo="skip")
    fig.update_xaxes(title_text="Date", range=[window.index[0], window.index[44]])
    fig.update_yaxes(title_text=f"Prix ({currency})")
    draw(fig)


def verdict(row, future, alert, answer):
    low = int(future.min())
    event = low * 10 <= int(row.price_cents) * 9
    st.header(OUTCOMES[alert, event], anchor=False)
    change = percent(low / row.price_cents - 1, signed=True)
    st.write(f"Minimum le {french_date(future.idxmin())} : **{format_price(_mad_cents(low, row.currency))}** ({change}).")
    st.write("Objectif atteint." if event else "Objectif non atteint.")
    for label, decision in [("Votre réponse", answer), ("Modèle", alert)]:
        if decision is not None:
            if decision == event:
                st.success(label + " : correct")
            else:
                st.warning(label + " : incorrect")


def play_round(row, window, cutoff, challenge, current, deck_info=None):
    price = int(row.price_cents)
    target_mad = _mad_cents(price * 9 // 10, row.currency)
    alert = bool(row.probability >= cutoff)
    answer, revealed = current["answer"], current["revealed"]
    plot, summary = st.columns([2.2, 1])
    with plot:
        st.subheader("Prix réellement observés", anchor=False)
        baseline, goal = st.columns(2)
        baseline.metric("Prix de départ", format_price(_mad_cents(price, row.currency)))
        goal.metric("Objectif : −10 %", format_price(target_mad))
        replay_chart(_mad_cents(window, row.currency), target_mad, "MAD", revealed,
                     0 if revealed else clamp_reveal_days(current.get("revealed_days", 0)))
        st.caption("Les courbes montrent des prix réels, pas des prix prédits. "
                   "Le modèle estime une probabilité de baisse, affichée séparément. "
                   "Une baisse d’au moins 10 % est atteinte si le prix touche ou passe sous les pointillés orange "
                   "dans les 15 jours suivants (zone bleue). "
                   + ("Courbe verte : les 15 jours observés après le départ sont révélés." if revealed else
                      "Les prix après le départ sont masqués jusqu’à leur révélation."))
        if not revealed and (not challenge or answer is not None):
            days = clamp_reveal_days(current.get("revealed_days", 0))
            st.button(f"Afficher le jour intermédiaire suivant ({days}/{MAX_REVEALED_DAYS})", key="reveal_next_day",
                      on_click=step_reveal_day, disabled=days >= MAX_REVEALED_DAYS,
                      use_container_width=True)
            st.caption(f"Jours intermédiaires visibles : {days} / {MAX_REVEALED_DAYS}. La date de prévision reste fixe. "
                       "Le dernier jour et le verdict se dévoilent avec « Révéler les 15 jours suivants ».")
    with summary, st.container(key="forecast"):
        if challenge and answer is None:
            st.subheader("Votre pronostic", anchor=False)
            if deck_info:
                st.caption(f"Manche {deck_info['index'] + 1} sur {deck_info['total']} · produit distinct par manche. "
                           "Votre réponse sera verrouillée.")
            st.button("Baisse d’au moins 10 %", key="drop", on_click=guess, args=(True,), use_container_width=True)
            st.button("Pas de baisse de 10 %", key="stable", on_click=guess, args=(False,), use_container_width=True)
            return
        if challenge:
            locked = " verrouillée" if deck_info else ""
            st.caption("Votre réponse" + locked + " : " + ("baisse d’au moins 10 %" if answer else "pas de baisse de 10 %"))
        st.subheader("Probabilité d’une baisse d’au moins 10 %", anchor=False)
        st.metric("Dans les 15 jours", percent(row.probability))
        st.html(f'<div class="meter"><div style="width:{row.probability * 100}%"></div>'
                f'<i style="left:{cutoff * 100}%"></i></div><div class="scale"><span>0 %</span><span>100 %</span></div>')
        st.write(f"**{'Alerte' if alert else 'Pas d’alerte'}** · Seuil : {percent(cutoff, 2)}")
        if not revealed:
            if deck_info:
                st.caption("Date de prévision et réponse verrouillées : avancez jour par jour sur le graphique, "
                           "puis révélez les 15 jours pour terminer la manche.")
            st.button("Révéler les 15 jours suivants", key="reveal", on_click=reveal, type="primary",
                      use_container_width=True)
        if deck_info:
            if revealed:
                user, model, done = deck_info["scores"]
                st.caption(f"Scores des manches révélées : vous {user} · modèle {model} (sur {done}).")
                if deck_info["total"] - 1 > deck_info["index"]:
                    st.button("Manche suivante", key="lab_next_round", on_click=_next_round,
                              type="primary", use_container_width=True)
        else:
            st.button("Recommencer", on_click=reset_round, use_container_width=True)
    if revealed:
        verdict(row, window.iloc[30:], alert, answer)
    with st.expander("Contexte de prix du cas"):
        before = window.iloc[:30]
        if len(before) >= 15:
            recent = before.iloc[-15:]
            drawdown = 1 - recent.min() / recent.max() if recent.max() > 0 else 0
            volatility = before.pct_change().std()
            context = st.columns(4)
            context[0].metric("Écart moyenne 30 j", percent(price / before.mean() - 1, signed=True))
            context[1].metric("Écart au maximum 30 j", percent(price / before.max() - 1, signed=True))
            context[2].metric("Baisse max 15 j", percent(drawdown))
            context[3].metric("Volatilité 30 j", percent(volatility))
        st.caption("Contexte de prix disponible à la date de départ, date incluse. Ces mesures décrivent le passé "
                   "et ne sont pas des contributions individuelles au score.")


def _ensure_deck(cases):
    state = st.session_state
    if not state.get("lab_deck"):
        seed = state.get("lab_deck_seed")
        if seed is None:
            seed = random.SystemRandom().randrange(2**32)
            state.lab_deck_seed = seed
        deck = build_deck(cases, random.Random(seed))
        state.lab_deck = deck
        state.lab_round = 0
        state.lab_answers = [None] * len(deck)
        state.lab_revealed = [False] * len(deck)
    return state.lab_deck


def _rows_by_key(cases, deck):
    keys = ["country", "product_id", "currency", "day"]
    index = pd.MultiIndex.from_frame(cases[keys])
    positions = index.get_indexer([(*key[:3], pd.Timestamp(key[3])) for key in deck])
    return {key: cases.iloc[pos] for key, pos in zip(deck, positions) if pos >= 0}


def _context_table(panel):
    """Recent price-trajectory features for finding similar historical cases."""
    frame = panel.sort_values(["country", "product_id", "currency", "day"]).copy()
    columns = ["country", "product_id", "currency", "day", "category",
               "price_vs_mean30", "price_vs_max30", "prev_drop_depth_15",
               "volatility30", "momentum_7d"]
    for _, group in frame.groupby(["country", "product_id", "currency"], sort=False):
        price = group["price_cents"].astype(float)
        frame.loc[group.index, "price_vs_mean30"] = price / price.rolling(30, min_periods=1).mean() - 1
        frame.loc[group.index, "price_vs_max30"] = price / price.rolling(30, min_periods=1).max() - 1
        span = price.rolling(15, min_periods=1).max() - price.rolling(15, min_periods=1).min()
        frame.loc[group.index, "prev_drop_depth_15"] = span / price.rolling(15, min_periods=1).max()
        frame.loc[group.index, "volatility30"] = price.pct_change().rolling(30, min_periods=2).std()
        frame.loc[group.index, "momentum_7d"] = price / price.shift(7) - 1
    return frame[columns]


def _historical_analogues(cases, panel, row, limit=3):
    context = _context_table(panel)
    target = context.loc[(context.country == row.country) & (context.product_id == row.product_id)
                         & (context.currency == row.currency) & (context.day == row.day)]
    if target.empty:
        return context.iloc[0:0].assign(actual=[], probability=[], name=[])
    current = target.iloc[0]
    pool = cases.merge(context, on=["country", "product_id", "currency", "day"], how="inner")
    pool = pool.loc[(pool.country == row.country) & (pool.product_id != row.product_id)]
    same_category = pool.loc[pool.category == current.category]
    if len(same_category) >= 2:
        pool = same_category
    features = ["price_vs_mean30", "price_vs_max30", "prev_drop_depth_15", "volatility30", "momentum_7d"]
    pool = pool.dropna(subset=features).copy()
    if pool.empty:
        return pool
    mean = pool[features].mean()
    scale = pool[features].std(ddof=0).replace(0, 1)
    target_values = (current[features].astype(float) - mean) / scale
    pool["_distance"] = (((pool[features].astype(float) - mean) / scale - target_values) ** 2).sum(axis=1)
    pool["actual"] = pool["min_future_cents"] * 10 <= pool["price_cents"] * 9
    pool["_same_category"] = pool["category"] == current.category
    return pool.sort_values("_distance").drop_duplicates(
        ["country", "product_id", "currency"]).head(limit)


def _show_analogues(cases, panel, row):
    analogues = _historical_analogues(cases, panel, row)
    with st.expander("Cas historiques proches", expanded=False):
        st.caption("Même pays et trajectoire de prix proche avant le départ, parmi les autres cas du holdout. "
                   "Priorité à la même catégorie lorsqu’elle est assez représentée. "
                   "Similitude descriptive, pas une preuve pour ce cas.")
        if analogues.empty:
            st.info("Pas assez de cas historiques comparables pour ce produit.")
            return
        columns = st.columns(len(analogues))
        for column, (_, analogue) in zip(columns, analogues.iterrows()):
            column.markdown(f"**{analogue['name']}**")
            context_note = "" if analogue["_same_category"] else f" · {analogue['category']}"
            column.caption(f"{french_date(analogue['day'])} · probabilité {percent(analogue['probability'])}"
                           + context_note)
            column.markdown("**Baisse observée**" if analogue["actual"] else "Pas de baisse observée")


def _show_error_gallery(cases, cutoff, summary, current):
    alert = cases["probability"] >= cutoff
    actual = cases["min_future_cents"] * 10 <= cases["price_cents"] * 9
    current_key = ((cases.country == current.country) & (cases.product_id == current.product_id)
                   & (cases.currency == current.currency) & (cases.day == current.day))
    false_positives = cases.loc[alert & ~actual & ~current_key].nlargest(3, "probability")
    false_negatives = cases.loc[~alert & actual & ~current_key].nsmallest(3, "probability")
    with st.expander("Erreurs du modèle au seuil courant", expanded=False):
        st.caption("Exemples du holdout, hors cas affiché. Un seuil plus bas augmente les alertes et les fausses alertes.")
        columns = st.columns(2)
        for column, title, count, records in (
            (columns[0], "Fausses alertes", summary["fp"], false_positives),
            (columns[1], "Baisses manquées", summary["fn"], false_negatives),
        ):
            column.markdown(f"**{title} · {count}**")
            if records.empty:
                column.caption("Aucun exemple disponible.")
                continue
            for _, record in records.iterrows():
                column.write(f"{record['name']} · {french_date(record['day'])} · "
                             f"probabilité {percent(record['probability'])}")


def _show_deck_final(deck, answers, revealed, rows_by_key, panel, cutoff):
    user, model, done = deck_scores(deck, answers, revealed, rows_by_key, cutoff)
    st.header("Bilan du défi", anchor=False)
    st.write(f"**Vous : {user} / {len(deck)} · Modèle : {model} / {len(deck)}** ({done} manches révélées).")
    st.caption("Ces cinq manches ne mesurent pas la performance du modèle. Les écarts de prix donnent "
               "du contexte, pas des contributions individuelles au score.")
    for i, key in enumerate(deck):
        row = rows_by_key[key]
        if _alert(row, cutoff) == _event(row) and answers[i] == _event(row):
            continue
        try:
            window = replay_window(panel, row)
        except (ValueError, TypeError, KeyError, OverflowError):
            st.warning(DEMO_ERROR)
            return
        st.write(f"**Manche {i + 1}** — {COUNTRIES.get(key[0], key[0])} · {row['name']} · {key[1]}. "
                 + _explanation(row, window, cutoff, answers[i]))
    st.button("Nouveau défi", key="lab_new_deck", on_click=_new_deck, type="primary")


def show_replay(root: Path) -> None:
    st.title("Une baisse de 10 % dans les 15 jours ?", anchor=False)
    st.caption("Choisissez un cas passé et comparez la prévision du modèle au résultat observé.")
    st.caption("Catégories de produits variées. L’enseigne la moins chère peut changer au fil des jours.")
    try:
        folder = root / "data/processed/external15"
        stats = [(folder / name).stat() for name in ("panel.csv", "replay.csv", "report.json")]
        cases, panel, report = cached_replay(root, [(s.st_mtime_ns, s.st_size) for s in stats])
        cutoff = report["selected_threshold"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        st.info(DEMO_ERROR)
        return
    modes = [LIVE_MODE, *MODES] if st.session_state.get("nav") == "Prévisions" else MODES
    with st.container(key="replay_mode"):
        mode = st.radio("Mode", modes, index=modes.index("Explorer") if _requested_case() else 0,
                        horizontal=True, key="mode", on_change=reset_mode)
    live = mode == LIVE_MODE
    if live:
        try:
            manifest = json.loads((root / "models/external15_price_drop_v5_manifest.json").read_text(encoding="utf-8"))
            holdout = manifest["splits"]["holdout"]
            if (manifest["panel_sha256"] != report["panel"]["sha256"] or manifest["horizon_days"] != 15
                    or manifest["drop_fraction"] != 0.9):
                raise ValueError("Incompatible historical model")
            keys = ["country", "product_id", "currency"]
            counts = panel.sort_values("day").groupby(keys).cumcount() + 1
            supported = panel.loc[counts >= manifest["min_history_observations"], keys + ["day"]]
            cases = cases.loc[cases.day.between(holdout["day_min"], holdout["day_max"])].merge(
                supported, on=keys + ["day"], validate="one_to_one")
            if cases.empty:
                raise ValueError("No supported historical cases")
        except (OSError, ValueError, KeyError, TypeError):
            st.info(DEMO_ERROR)
            return
        st.caption("Score calculé à la demande avec les prix connus à la date choisie. Les jours suivants servent au verdict.")
    all_cases = cases
    with st.expander("Seuil d’alerte et performance historique", expanded=False):
        cutoff = st.slider("Seuil d’alerte du modèle", 0.05, 0.90,
                           float(report["selected_threshold"]), 0.01, format="%.2f", key="model_cutoff")
        summary = threshold_summary(cases, cutoff)
        metric_columns = st.columns(4)
        metric_columns[0].metric("Fenêtres holdout", summary["n"])
        metric_columns[1].metric("Taux de baisse", percent(summary["base_rate"]) if summary["base_rate"] is not None else "—")
        metric_columns[2].metric("Précision au seuil", percent(summary["precision"]) if summary["precision"] is not None else "—")
        metric_columns[3].metric("Rappel au seuil", percent(summary["recall"]) if summary["recall"] is not None else "—")
        if summary["n"]:
            share = percent(summary["alerts"] / summary["n"])
            one_in = (f"{summary['n'] / summary['alerts']:.1f}".replace(".", ",")
                      if summary["alerts"] else "—")
            st.html('<div class="alert-economy">'
                    f'<span><b>{share}</b>des fenêtres donnent une alerte</span>'
                    f'<span><b>1 sur {one_in}</b>en moyenne</span>'
                    f'<span><b>{summary["fp"]}</b>fausses alertes</span>'
                    f'<span><b>{summary["fn"]}</b>baisses manquées</span>'
                    '</div>')
        held = report.get("holdout_metrics", {})
        st.caption("Le taux de baisse est la fréquence observée, pas une probabilité du modèle. "
                   f"Précision moyenne {percent(held['average_precision'])} · ROC-AUC {percent(held['roc_auc'])} "
                   "sur le holdout complet." if held.get("average_precision") is not None
                   and held.get("roc_auc") is not None else
                   "Le taux de baisse est la fréquence observée, pas une probabilité du modèle.")
        st.html(threshold_curve_html(cases, cutoff))
        st.caption("Précision et rappel recalculés sur les fenêtres holdout du rejeu. "
                   "La ligne orange marque le seuil choisi.")
    with st.expander("Calibration du score", expanded=False):
        calibration = calibration_summary(cases)
        if calibration["brier"] is not None:
            columns = st.columns(2)
            columns[0].metric("Score de Brier", f"{calibration['brier']:.3f}")
            columns[1].metric("Référence naïve", f"{calibration['baseline_brier']:.3f}")
            st.caption("Plus bas est mieux. La référence naïve prédit toujours le taux moyen de baisse. "
                       "Sur le graphique, la diagonale est la calibration idéale ; le nombre près d’un point "
                       "indique combien de fenêtres holdout le composent.")
            st.html(calibration_chart_html(cases))
    deck_mode = mode == DECK_MODE
    challenge = mode not in ("Explorer", LIVE_MODE)
    if challenge or live:
        _clear_share_params()
    subset = "Tous les cas"
    deck_info = None
    if deck_mode:
        deck = _ensure_deck(cases)
        rows_by_key = _rows_by_key(cases, deck)
        if len(rows_by_key) != 5:
            st.info("Défi indisponible : historique incomplet ou incohérent.")
            return
        idx = max(0, min(st.session_state.get("lab_round", 0), len(deck) - 1))
        st.session_state.lab_round = idx
        case = deck[idx]
        row = rows_by_key.get(case)
        if row is None:
            st.info(DEMO_ERROR)
            return
        choice, when = case[:3], pd.Timestamp(case[3])
        st.caption(f"Manche {idx + 1} sur 5 : {COUNTRIES.get(choice[0], choice[0])} · {row['name']} · {choice[1]}, "
                   f"prévision du {french_date(when)}. Cinq produits distincts, ordre aléatoire.")
    else:
        if not challenge and not live:
            subset = st.selectbox("Exemples", [subset, *OUTCOMES.values()], key="examples", on_change=reset_round)
            if subset != "Tous les cas":
                alert_wanted, event_wanted = next(k for k, label in OUTCOMES.items() if label == subset)
                cases = cases.loc[((cases.probability >= cutoff) == alert_wanted)
                                  & ((cases.min_future_cents * 10 <= cases.price_cents * 9) == event_wanted)]
                if cases.empty:
                    st.info("Aucun cas pour ce filtre.")
                    st.button("Réinitialiser", on_click=reset_mode)
                    return
        product, day = st.columns([3, 1])
        groups = cases.groupby(["country", "product_id", "currency"], sort=False)
        names = groups["name"].first().to_dict()
        if not challenge and not live and subset == "Tous les cas":
            _preselect_from_url(groups)
        choice = product.selectbox("Marché et produit", list(names), key="market_product",
                                   format_func=lambda k: f"{COUNTRIES.get(k[0], k[0])} · {names[k]} · {k[1]}",
                                   on_change=reset_round)
        dates = groups.get_group(choice).set_index("day", drop=False).sort_index()
        when = day.selectbox("Date de prévision", dates.index.tolist(), format_func=french_date,
                             key="forecast_day", on_change=reset_round)
        row = dates.loc[when]
        if not challenge and not live:
            share = st.checkbox("Lien partageable de ce cas", key="lab_share",
                                help="Écrit mode, country, product_id, currency et day dans l’URL, uniquement sur demande.")
            if share:
                _write_share_params(choice, when)
            else:
                _clear_share_params()
    try:
        window = replay_window(panel, row)
        if live:
            row = row.copy()
            row["probability"], _ = score_replay_v5(root, panel, row)
    except (ValueError, TypeError, KeyError, OverflowError):
        st.info(DEMO_ERROR)
        return
    key = (mode, subset, choice, when)
    if st.session_state.get("round_state", {}).get("key") != key:
        answer = None
        if deck_mode:
            saved = st.session_state.get("lab_answers") or []
            answer = saved[idx] if len(saved) > idx else None
        st.session_state.round_state = dict(key=key, answer=answer, revealed=False, revealed_days=0)
    if deck_mode:
        answers = st.session_state.get("lab_answers") or [None] * len(deck)
        revealed_flags = st.session_state.get("lab_revealed") or [False] * len(deck)
        deck_info = dict(index=idx, total=len(deck),
                         scores=deck_scores(deck, answers, revealed_flags, rows_by_key, cutoff))
    st.caption("Prix en MAD (dirham marocain).")
    play_round(row, window, cutoff, challenge, st.session_state.round_state, deck_info)
    if not challenge:
        _show_analogues(all_cases, panel, row)
        _show_error_gallery(all_cases, cutoff, summary, row)
    if deck_mode and all(st.session_state.get("lab_revealed") or []):
        _show_deck_final(deck, st.session_state.lab_answers, st.session_state.lab_revealed,
                         rows_by_key, panel, cutoff)