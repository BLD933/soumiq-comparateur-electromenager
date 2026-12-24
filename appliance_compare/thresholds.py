"""Descriptive threshold sandbox over the saved replay.

The sandbox re-scores only the probabilities already stored in ``replay.csv``
(loaded through the hash-verified ``load_replay``). It never recomputes the
model, never touches the challenger, and its numbers are descriptive of the
replay cases — not a substitute for the official holdout evaluation in
``report.json``.
"""

from __future__ import annotations
import json

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score, roc_curve
from appliance_compare.app_data import load_replay

COUNTRY_LABELS = {
    "France": "France",
    "Germany": "Allemagne",
    "United Kingdom": "Royaume-Uni",
    "United States": "États-Unis",
    "Italy": "Italie",
    "Spain": "Espagne",
}
UNAVAILABLE = "Non disponible"


def replay_outcomes(cases: pd.DataFrame) -> pd.Series:
    return cases["min_future_cents"] * 10 <= 9 * cases["price_cents"]


def confusion_counts(probabilities, outcomes, cutoff: float) -> dict[str, int]:
    predicted = [float(p) >= cutoff for p in probabilities]
    actual = [bool(o) for o in outcomes]
    return {
        "tn": sum(1 for p, a in zip(predicted, actual) if not p and not a),
        "fp": sum(1 for p, a in zip(predicted, actual) if p and not a),
        "fn": sum(1 for p, a in zip(predicted, actual) if not p and a),
        "tp": sum(1 for p, a in zip(predicted, actual) if p and a),
    }


def metrics_at(probabilities, outcomes, cutoff: float) -> dict:
    counts = confusion_counts(probabilities, outcomes, cutoff)
    tp, fp, fn, tn = counts["tp"], counts["fp"], counts["fn"], counts["tn"]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    specificity = tn / (tn + fp) if tn + fp else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    return {**counts, "precision": precision, "recall": recall, "specificity": specificity,
            "f1": f1, "alerts": tp + fp, "cutoff": cutoff}


def compare_to_frozen(metrics: dict, frozen: dict) -> dict:
    def delta(key):
        return None if metrics[key] is None or frozen[key] is None else metrics[key] - frozen[key]

    return {
        "tp": metrics["tp"] - frozen["tp"], "fp": metrics["fp"] - frozen["fp"],
        "fn": metrics["fn"] - frozen["fn"], "tn": metrics["tn"] - frozen["tn"],
        "alerts": metrics["alerts"] - frozen["alerts"],
        "precision": delta("precision"), "recall": delta("recall"), "f1": delta("f1"),
    }


def pr_roc_curves(probabilities, outcomes):
    """(precision/recall points, ROC points, average precision, ROC-AUC)."""
    if len(set(outcomes)) != 2:
        return [], [], None, None
    precision, recall, _ = precision_recall_curve(outcomes, probabilities)
    fpr, tpr, _ = roc_curve(outcomes, probabilities)
    return (list(zip(recall, precision)), list(zip(fpr, tpr)),
            average_precision_score(outcomes, probabilities), roc_auc_score(outcomes, probabilities))


def calibration_table(probabilities, outcomes, bins: int = 10) -> list[dict]:
    rows = []
    for low in range(bins):
        lo, hi = low / bins, (low + 1) / bins
        selected = [(float(p), bool(o)) for p, o in zip(probabilities, outcomes)
                    if lo <= float(p) < hi or (low == bins - 1 and float(p) == hi)]
        if not selected:
            continue
        rows.append({
            "Tranche de probabilité": f"{lo * 100:.0f}–{hi * 100:.0f} %".replace(".", ","),
            "Cas": len(selected),
            "Probabilité moyenne": sum(p for p, _ in selected) / len(selected),
            "Baisse observée": sum(o for _, o in selected) / len(selected),
        })
    return rows


def country_breakdown(cases: pd.DataFrame, outcomes, cutoff: float) -> list[dict]:
    rows = []
    aligned = pd.Series(list(outcomes), index=cases.index)
    for country in sorted(cases["country"].unique()):
        mask = cases["country"] == country
        metrics = metrics_at(cases.loc[mask, "probability"], aligned[mask], cutoff)
        rows.append({
            "Pays": COUNTRY_LABELS.get(str(country), str(country)),
            "Cas": int(mask.sum()),
            "Baisses": int(aligned[mask].sum()),
            "Alertes": metrics["alerts"],
            "Précision": metrics["precision"],
            "Rappel": metrics["recall"],
            "F1": metrics["f1"],
        })
    return rows


def error_summary(cases: pd.DataFrame, outcomes, cutoff: float) -> list[dict]:
    data = cases.copy()
    data["outcome"] = [bool(o) for o in outcomes]
    data["alert"] = data["probability"].astype(float) >= cutoff
    data["variation_future_pct"] = (data["min_future_cents"] / data["price_cents"] - 1) * 100
    rows = []
    for label, mask in (("Fausse alerte", data["alert"] & ~data["outcome"]),
                        ("Baisse manquée", ~data["alert"] & data["outcome"])):
        subset = data[mask]
        rows.append({
            "Erreur": label,
            "Cas": len(subset),
            "Probabilité médiane": float(subset["probability"].median()) if len(subset) else None,
            "Variation future médiane": float(subset["variation_future_pct"].median()) if len(subset) else None,
        })
    near = data[(data["probability"] >= cutoff - 0.05) & (data["probability"] <= cutoff + 0.05)]
    rows.append({
        "Erreur": "Cas proches du seuil (± 5 points)",
        "Cas": len(near),
        "Probabilité médiane": float(near["probability"].median()) if len(near) else None,
        "Variation future médiane": float(near["variation_future_pct"].median()) if len(near) else None,
    })
    return rows


def _percent(value) -> str:
    return UNAVAILABLE if value is None else f"{value * 100:.1f} %".replace(".", ",")


def _points(value) -> str:
    return UNAVAILABLE if value is None else f"{value * 100:+.1f} point(s)".replace(".", ",")


def _number(value: int) -> str:
    return f"{value:,}".replace(",", " ")


@st.cache_data(show_spinner=False, max_entries=2)
def _cached_replay(root: str, stamps: tuple):
    return load_replay(Path(root))


def _draw(fig: go.Figure) -> None:
    fig.update_layout(template="plotly_white", font=dict(family="system-ui", color="#14213D", size=13),
                      margin=dict(l=10, r=14, t=16, b=10), height=300, separators=", ",
                      legend=dict(orientation="h", y=-0.24))
    st.plotly_chart(fig, use_container_width=True, theme=None, config={"displayModeBar": False})


def show_policy_comparison(root: Path) -> None:
    folder = root / 'data/processed/external15'
    try:
        results = json.loads((folder / 'policy_backtest.json').read_text(encoding='utf-8'))
        stamps = tuple((folder / name).stat().st_mtime_ns for name in ('replay.csv', 'panel.csv', 'report.json'))
        cases, _, report = _cached_replay(str(root), stamps)
        policy = results['policy']
        later = cases[cases.day >= pd.Timestamp('2026-01-01')]
        actual = replay_outcomes(later)
        if (results['sha256'] != report['artifacts']['replay_sha256']
                or policy['v1']['threshold'] != report['selected_threshold']
                or policy['start'] != later.day.min().date().isoformat()
                or policy['end'] != later.day.max().date().isoformat()
                or pd.Timestamp(policy['calibration_end']) > pd.Timestamp('2025-12-16')):
            raise ValueError
        rows = {}
        for key, title in [('v1', 'Laboratoire v1'), ('adaptive', 'Essai adaptatif')]:
            result = policy[key]
            (tn, fp), (fn, tp) = result['confusion_matrix']
            if (any(type(n) is not int or n < 0 for n in (tn, fp, fn, tp))
                    or tp + fn != actual.sum() or tn + fp != len(later) - actual.sum()
                    or not 0 <= result['threshold'] <= 1):
                raise ValueError
            rows[title] = {'Seuil': _percent(result['threshold']), 'Baisses détectées': _number(tp),
                           'Fausses alertes': _number(fp), 'Baisses manquées': _number(fn),
                           'Précision': _percent(tp / (tp + fp) if tp + fp else None),
                           'Rappel': _percent(tp / (tp + fn) if tp + fn else None)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        st.info('Comparaison indisponible : résultats absents ou incompatibles avec le rejeu.')
        return
    st.subheader('Quelles alertes auraient été utiles ?', anchor=False)
    st.caption(f"Du {later.day.min():%d/%m/%Y} au {later.day.max():%d/%m/%Y} : "
               f"{_number(len(later))} fenêtres analysées, dont {_number(int(actual.sum()))} baisses.")
    st.table(pd.DataFrame(rows))
    st.caption('Le laboratoire conserve son seuil officiel. L’essai utilise les prix des 180 derniers jours, '
               'un seuil choisi sur les résultats connus fin 2025 et un réentraînement tous les 120 jours. '
               'Fenêtres réutilisées et chevauchantes : ni test indépendant, ni validation au Maroc.')


def show_thresholds(root: Path) -> None:
    """Append after the official evaluation in the methodology view."""
    st.subheader("Bac à sable des seuils — rejeu uniquement", anchor=False)
    st.warning("Calcul descriptif sur les probabilités enregistrées du rejeu historique. "
               "Il ne remplace pas l’évaluation officielle sur l’ensemble tenu à part ci-dessus, "
               "ne concerne pas le modèle challenger et ne recalcule aucun modèle. "
               "Modifier le seuil ici ne change pas le seuil officiel du laboratoire.")
    folder = root / "data/processed/external15"
    try:
        stamps = tuple((folder / name).stat().st_mtime_ns for name in ("replay.csv", "panel.csv", "report.json")) \
            + tuple((folder / name).stat().st_size for name in ("replay.csv", "panel.csv", "report.json"))
        cases, _panel, report = _cached_replay(str(root), stamps)
        frozen_cutoff = float(report["selected_threshold"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        st.info("Bac à sable indisponible : rejeu historique incomplet ou incohérent.")
        return
    probabilities = [float(p) for p in cases["probability"]]
    outcomes = replay_outcomes(cases)
    frozen = metrics_at(probabilities, outcomes, frozen_cutoff)

    cutoff_pct = st.slider(
        "Seuil d’alerte", min_value=0.0, max_value=100.0, step=0.1,
        value=round(frozen_cutoff * 100, 1), key="threshold_sandbox_cutoff",
        format="%.1f %%",
        help=f"Seuil officiel figé : {_percent(frozen_cutoff)}. Le curseur ne sert qu’à explorer le rejeu.")
    cutoff = cutoff_pct / 100
    metrics = metrics_at(probabilities, outcomes, cutoff)
    delta = compare_to_frozen(metrics, frozen)

    st.caption(f"{_number(len(cases))} cas du rejeu · {_number(int(outcomes.sum()))} baisses observées "
               "(fenêtres chevauchantes, non validé).")
    for col, (label, key) in zip(st.columns(4), [("Précision", "precision"), ("Rappel", "recall"),
                                                  ("F1", "f1"), ("Alertes", "alerts")]):
        col.metric(label, _percent(metrics[key]) if key != "alerts" else _number(metrics[key]))
    names = ["Pas de baisse", "Baisse"]
    st.write("Matrice de confusion du rejeu : réalité en lignes, prévision en colonnes.")
    st.table(pd.DataFrame([[metrics["tn"], metrics["fp"]], [metrics["fn"], metrics["tp"]]],
                          index=names, columns=names))
    if cutoff_pct == round(frozen_cutoff * 100, 1):
        st.write(f"Curseur réglé sur la valeur affichée du seuil officiel figé ({_percent(frozen_cutoff)}) ; "
                 "le pas de 0,1 point peut déplacer quelques cas par rapport au seuil exact.")
    else:
        st.write(f"Par rapport au seuil officiel ({_percent(frozen_cutoff)}) : "
                 f"{delta['alerts']:+d} alerte(s), {delta['fp']:+d} fausse(s) alerte(s), "
                 f"{delta['fn']:+d} baisse(s) manquée(s) ; précision {_points(delta['precision'])}, "
                 f"rappel {_points(delta['recall'])}, F1 {_points(delta['f1'])}.")

    pr_points, roc_points, average_precision, roc_auc = pr_roc_curves(probabilities, outcomes)
    if pr_points:
        st.caption(f"Sur le rejeu : précision moyenne {_percent(average_precision)}, "
                   f"ROC-AUC {_percent(roc_auc)} (descriptif, seuils balayés sur les probabilités enregistrées).")
        pr_col, roc_col = st.columns(2)
        with pr_col:
            fig = go.Figure(go.Scatter(x=[r for r, _ in pr_points], y=[p for _, p in pr_points],
                                       mode="lines", name="Précision–rappel", line=dict(color="#2457E6", width=2)))
            for point, label, color in ((metrics, "Votre seuil", "#B45309"), (frozen, "Seuil officiel", "#087F5B")):
                if point["precision"] is not None:
                    fig.add_scatter(x=[point["recall"]], y=[point["precision"]], mode="markers",
                                    name=label, marker=dict(color=color, size=10))
            fig.update_xaxes(title="Rappel", range=[0, 1], showgrid=False)
            fig.update_yaxes(title="Précision", range=[0, 1], gridcolor="#D9E1EE", automargin=True)
            _draw(fig)
        with roc_col:
            fig = go.Figure(go.Scatter(x=[f for f, _ in roc_points], y=[t for _, t in roc_points],
                                       mode="lines", name="ROC", line=dict(color="#2457E6", width=2)))
            fig.add_scatter(x=[0, 1], y=[0, 1], mode="lines", name="Hasard",
                            line=dict(color="#52627A", width=1, dash="dot"))
            selected_fpr = metrics["fp"] / (metrics["fp"] + metrics["tn"]) if metrics["fp"] + metrics["tn"] else 0
            fig.add_scatter(x=[selected_fpr], y=[metrics["recall"] or 0], mode="markers",
                            name="Votre seuil", marker=dict(color="#B45309", size=10))
            frozen_fpr = frozen["fp"] / (frozen["fp"] + frozen["tn"]) if frozen["fp"] + frozen["tn"] else 0
            fig.add_scatter(x=[frozen_fpr], y=[frozen["recall"] or 0], mode="markers",
                            name="Seuil officiel", marker=dict(color="#087F5B", size=10))
            fig.update_xaxes(title="Taux de fausses alertes", range=[0, 1], showgrid=False)
            fig.update_yaxes(title="Taux de détection", range=[0, 1], gridcolor="#D9E1EE", automargin=True)
            _draw(fig)

    st.subheader("Analyse des erreurs au seuil choisi", anchor=False)
    st.table(pd.DataFrame([{
        "Erreur": row["Erreur"], "Cas": _number(row["Cas"]),
        "Probabilité médiane": _percent(row["Probabilité médiane"]),
        "Variation future médiane":
            UNAVAILABLE if row["Variation future médiane"] is None
            else f"{row['Variation future médiane']:+.1f} %".replace(".", ","),
    } for row in error_summary(cases, outcomes, cutoff)]))
    st.caption("Variation future : écart entre le minimum des 15 jours suivants et le prix de départ. "
               "Un seuil plus bas détecte davantage de baisses mais crée aussi davantage de fausses alertes.")

    calibration = calibration_table(probabilities, outcomes)
    if calibration:
        st.subheader("Calibration descriptive sur le rejeu", anchor=False)
        st.table(pd.DataFrame([{
            "Tranche de probabilité": row["Tranche de probabilité"], "Cas": _number(row["Cas"]),
            "Probabilité moyenne": _percent(row["Probabilité moyenne"]),
            "Baisse observée": _percent(row["Baisse observée"]),
        } for row in calibration]))
        st.caption("Comparer la probabilité moyenne et la fréquence observée donne un ordre de grandeur ; "
                   "les fenêtres se chevauchent, ce n’est pas une validation indépendante.")

    breakdown = country_breakdown(cases, outcomes, cutoff)
    if breakdown:
        st.subheader("Résultats par pays au seuil choisi (rejeu)", anchor=False)
        st.table(pd.DataFrame([{
            "Pays": row["Pays"], "Cas": _number(row["Cas"]), "Baisses": _number(row["Baisses"]),
            "Alertes": _number(row["Alertes"]), "Précision": _percent(row["Précision"]),
            "Rappel": _percent(row["Rappel"]), "F1": _percent(row["F1"]),
        } for row in breakdown]))
