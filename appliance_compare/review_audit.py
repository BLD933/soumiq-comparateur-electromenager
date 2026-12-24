"""Read-only review audit for methodology. Enables nothing, bypasses no gate."""
from __future__ import annotations
import math
import csv
import statistics
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import streamlit as st
from appliance_compare.app_data import format_price
from appliance_compare.presentation import CATEGORY_NAMES
from scripts.audit_matching import comparison, confirmed_counts, exact_key

__all__ = ["discovery_score", "catalog_quality", "show_review_audit"]

CATEGORY_ORDER = tuple(CATEGORY_NAMES)
CLAIM_PATH = Path("paires_confirmees.csv")
CANDIDATE_PATHS = (CLAIM_PATH,
    Path("data/processed/matching_review_needed_20261211/confirmed_annotations_merged.csv"),
    Path("data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run11.csv"),
    Path("data/processed/matching_review_needed_20261211/confirmed_annotations_merged_run14_v2.csv"))
VERIFIED_PATH = CANDIDATE_PATHS[1]
_ACCESSORY = ("accessoire", "filtre", "joint", "tuyau", "housse", "support mural",
    "telecommande", "batterie", "cable", "piece detachee", "courroie", "brosse", "sac aspirateur")


def _fold(v: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", v or "") if not unicodedata.combining(c)).casefold()


def _cents(row: dict) -> int | None:
    v = row.get("price_mad_cents")
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        number = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or not 0 < number < 2**53 or not number.is_integer():
        return None
    return int(number)


def _dt(value) -> datetime | None:
    try:
        s = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return s if s.tzinfo else s.replace(tzinfo=timezone.utc)


def _energy(row: dict) -> str:
    for f in ("raw_energy_class", "energy_class", "prepared_energy_class"):
        if (row.get(f) or "").strip():
            return row[f].strip()
    return ""


def _is_accessory(row: dict) -> bool:
    title = _fold(row.get("raw_title", ""))
    return any(w in title for w in _ACCESSORY)


def discovery_score(row: dict, *, reference: datetime | None = None) -> float:
    """Higher = better discovery priority (0-100). Triage only, never identity proof."""
    s = 0.0
    if row.get("usable_available_offer") == "1":
        s += 25
    c = _cents(row)
    if c is not None:
        s += 10 + (5 if 10_000_000 >= c >= 10_000 else 0)
    if (row.get("prepared_reference") or row.get("raw_model") or "").strip():
        s += 15
    if (row.get("normalized_brand") or "").strip():
        s += 10
    if (row.get("prepared_capacity") or "").strip() and (row.get("capacity_unit") or "").strip():
        s += 10
    if _energy(row):
        s += 5
    if (row.get("finish_tokens") or "").strip():
        s += 5
    stamp = _dt(row.get("observed_at_utc") or row.get("latest_observed_at_utc"))
    if reference is not None and stamp is not None:
        d = max(0.0, (reference - stamp).total_seconds() / 86400)
        s += 15 if d <= 7 else 10 if d <= 30 else 5 if d <= 90 else 0
    elif stamp is not None:
        s += 7
    if _is_accessory(row):
        s -= 30
    return round(max(0.0, min(100.0, s)), 1)


def _read(path: Path):
    rows, reviewers, labels = [], Counter(), Counter()
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                row = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
                rows.append(row)
                if row.get("reviewer"):
                    reviewers[row["reviewer"]] += 1
                labels[row.get("label", "")] += 1
    return rows, reviewers, labels


def _evaluate(root: Path, rel: Path, eligible: dict) -> dict:
    path = root / rel
    rows, reviewers, labels = _read(path)
    declared = {r["canonical_group_id"] for r in rows if r.get("label") == "1" and r.get("canonical_group_id")}
    res = {"path": str(rel), "exists": path.is_file(), "rows": len(rows),
        "positive_pairs": labels.get("1", 0), "negative_pairs": labels.get("0", 0),
        "reviewers": dict(reviewers),
        "reviewer_labels": {f"{k[0]} ({k[1]})": v for k, v in sorted(Counter(
            (r.get("reviewer", "?"), r.get("label", "?")) for r in rows if r.get("reviewer")).items())},
        "declared_groups": len(declared), "accepted": False, "error": None, "groups": []}
    if path.is_file():
        try:
            n, audit = confirmed_counts(path, eligible)
            res.update(accepted=True, groups_count=n,
                groups=audit["groups"])
        except (OSError, ValueError, KeyError, TypeError, csv.Error) as e:
            res["error"] = str(e)
    return res


def _stats(groups, offers):
    active = multi = 0
    cats, rets = Counter(), Counter()
    for g in groups:
        mem = [offers[m] for m in g["listing_ids"] if m in offers]
        if len({r["retailer_id"] for r in mem}) >= 2:
            active += 1
        if len({r["retailer_id"] for r in mem if r.get("usable_available_offer") == "1"}) >= 2:
            multi += 1
        for r in mem:
            cats[r.get("prepared_category", "")] += 1
            rets[r.get("retailer_id", "")] += 1
    return {"active": active, "multi_usable": multi, "categories": dict(cats), "retailers": dict(rets)}


def _diagnose(root: Path, rel: Path, eligible: dict, offers: dict, snapshot_label: str = "run13") -> dict:
    """Diagnostic only for the 125 claim: mirrors final per-group gate checks."""
    rows, _, _ = _read(root / rel)
    declared = defaultdict(set)
    for r in rows:
        if r.get("label") == "1" and r.get("canonical_group_id"):
            declared[r["canonical_group_id"]].update([r.get("listing_id_a", ""), r.get("listing_id_b", "")])
    causes, rejected, compatible = Counter(), [], []
    for gid, mem in sorted(declared.items()):
        reason, flags, pairs = "", [], []
        if any(m not in eligible for m in mem):
            reason = f"membre hors éligibles {snapshot_label}"
        elif len({eligible[m]["retailer_id"] for m in mem}) == 1:
            reason = "une seule enseigne"
        elif len({exact_key(eligible[m]) for m in mem}) != 1 or not all(next(iter({exact_key(eligible[m]) for m in mem}))):
            reason = "clé exacte incohérente ou incomplète"
        else:
            ms = sorted(mem)
            for i, a in enumerate(ms):
                for b in ms[i + 1:]:
                    _, fl = comparison(eligible[a], eligible[b])
                    bad = [f for f in fl if "conflict" in f or "ambiguous" in f or f == "condition_or_bundle_risk"]
                    if bad:
                        flags += bad
                        pairs.append({"a": a, "b": b, "flags": bad,
                            "retailers": [eligible[a]["retailer_id"], eligible[b]["retailer_id"]]})
            if flags:
                reason = "preuves contradictoires entre paires (variante)"
        causes[reason or "compatible isolément"] += 1
        entry = {"canonical_group_id": gid, "listing_ids": sorted(mem), "reason": reason or "compatible isolément",
            "flags": sorted(set(flags)), "pairs": pairs}
        (rejected if reason else compatible).append(entry)
    return {"declared": len(declared), "compatible": compatible, "rejected": rejected,
        "causes": dict(causes), "compatible_stats": _stats(compatible, offers)}


def catalog_quality(catalog: dict) -> dict:
    offers = list(catalog.get("offers") or [])
    by_id = {r["listing_id"]: r for r in offers if r.get("listing_id")}
    stamps = [s for r in offers if (s := _dt(r.get("observed_at_utc"))) is not None]
    latest = max(stamps) if stamps else None
    medians = {}
    for cat in {r.get("prepared_category", "") for r in offers}:
        vals = [c for r in offers if r.get("prepared_category", "") == cat and r.get("usable_available_offer") == "1" and (c := _cents(r)) is not None]
        medians[cat] = statistics.median(vals) if vals else None
    cats = []
    for cat in sorted({r.get("prepared_category", "") for r in offers}, key=lambda c: (CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else 99, c)):
        rows = [r for r in offers if r.get("prepared_category", "") == cat]
        cs = [s for r in rows if (s := _dt(r.get("observed_at_utc"))) is not None]
        cats.append({"category": cat, "label": CATEGORY_NAMES.get(cat, cat or "Inconnue"),
            "total": len(rows), "usable": sum(r.get("usable_available_offer") == "1" for r in rows),
            "priced": sum(_cents(r) is not None for r in rows),
            "missing_reference": sum(not (r.get("prepared_reference") or r.get("raw_model") or "").strip() for r in rows),
            "missing_brand": sum(not (r.get("normalized_brand") or "").strip() for r in rows),
            "missing_capacity": sum(not (r.get("prepared_capacity") or "").strip() for r in rows),
            "missing_energy": sum(not _energy(r) for r in rows),
            "retailers": len({r.get("retailer_id", "") for r in rows}),
            "median_cents": medians.get(cat),
            "earliest": min(cs).date().isoformat() if cs else None,
            "latest": max(cs).date().isoformat() if cs else None,
            "oldest_age_days": round((latest - min(cs)).total_seconds() / 86400) if cs and latest else None})
    outliers, accessories = [], []
    for r in offers:
        if _is_accessory(r):
            accessories.append(r["listing_id"])
        c, med = _cents(r), medians.get(r.get("prepared_category", ""))
        if c is not None and med and r.get("usable_available_offer") == "1":
            ratio = c / med
            if 0.4 > ratio or ratio > 2.5:
                outliers.append({"listing_id": r["listing_id"], "retailer_id": r.get("retailer_id", ""),
                    "category": r.get("prepared_category", ""), "cents": c, "median_cents": med, "ratio": round(ratio, 2)})
    key_groups, url_groups = defaultdict(list), defaultdict(list)
    for r in offers:
        k = exact_key(r)
        if all(k):
            key_groups[(r.get("retailer_id", ""), k)].append(r["listing_id"])
        if r.get("product_url"):
            url_groups[r["product_url"]].append(r["listing_id"])
    dup_keys = [{"retailer_id": k[0], "key": k[1], "listing_ids": v} for k, v in sorted(key_groups.items()) if len(v) != 1]
    dup_urls = [v for v in url_groups.values() if len(v) != 1]
    scored = sorted((r for r in offers if r.get("usable_available_offer") == "1" and not _is_accessory(r)),
        key=lambda r: (-discovery_score(r, reference=latest), r["listing_id"]))
    return {"total": len(offers), "usable": sum(r.get("usable_available_offer") == "1" for r in offers),
        "by_category": cats, "offers_by_id": by_id,
        "missing_reference": sum(not (r.get("prepared_reference") or r.get("raw_model") or "").strip() for r in offers),
        "missing_brand": sum(not (r.get("normalized_brand") or "").strip() for r in offers),
        "missing_capacity": sum(not (r.get("prepared_capacity") or "").strip() for r in offers),
        "missing_energy": sum(not _energy(r) for r in offers),
        "price_outliers": sorted(outliers, key=lambda o: o["ratio"]),
        "accessories": accessories, "duplicate_retailer_keys": dup_keys, "duplicate_urls": dup_urls,
        "duplicate_listing_ids": len(offers) - len(by_id),
        "recommendations": [r["listing_id"] for r in scored[:5]]}


def _fmt_cents(v):
    return format_price(int(v)) if isinstance(v, (int, float)) and v == int(v) else "—"


def show_review_audit(root: Path, catalog: dict) -> None:
    snapshot_label = str(catalog.get("snapshot_label") or catalog.get("snapshot") or "run13")
    st.subheader(f"Contrôle des déclarations · {snapshot_label}", anchor=False)
    st.caption("Audit en lecture seule. Une déclaration ne suffit pas à authentifier son auteur.")
    eligible = catalog.get("eligible") or {}
    offers = {r["listing_id"]: r for r in catalog.get("offers") or [] if r.get("listing_id")}
    if not eligible or not offers:
        st.info("Catalogue indisponible : audit impossible sans fiches éligibles.")
        return
    try:
        results = {str(p): _evaluate(root, p, eligible) for p in CANDIDATE_PATHS}
        claim = _diagnose(root, CLAIM_PATH, eligible, offers, snapshot_label)
    except (OSError, csv.Error, ValueError, TypeError, KeyError):
        st.info("Fichier de révision absent ou illisible.")
        return
    verified = results[str(VERIFIED_PATH)]
    vstats = _stats(verified["groups"], offers) if verified["accepted"] else {"active": 0, "multi_usable": 0, "categories": {}, "retailers": {}}
    c1, c2, c3, c4 = st.columns(4)
    present = bool(results[str(CLAIM_PATH)]["rows"])
    c1.metric("Groupes déclarés", claim["declared"] if present else "—")
    c2.metric("Sans conflit détecté", len(claim["compatible"]) if present else "—")
    c3.metric("Groupes en conflit", len(claim["rejected"]) if present else "—")
    c4.metric("Fichier fusionné : groupes acceptés", verified.get("groups_count", "—"))
    st.write(f"Source : `{CLAIM_PATH}` — {results[str(CLAIM_PATH)]['positive_pairs']} paires positives, "
        f"{results[str(CLAIM_PATH)]['negative_pairs']} paires négatives, réviseurs : "
        f"{', '.join(results[str(CLAIM_PATH)]['reviewers']) or 'aucun'}.")
    if results[str(CLAIM_PATH)]["error"]:
        st.warning(f"confirmed_counts rejette ce fichier tel quel : {results[str(CLAIM_PATH)]['error']}")
    st.write("Diagnostic par groupe (il n’accepte rien) : "
        + " · ".join(f"{k} : {v}" for k, v in sorted(claim["causes"].items())) + ".")
    st.write(f"Parmi les groupes compatibles isolément, {claim['compatible_stats']['multi_usable']} ont au moins "
        f"deux enseignes utilisables distinctes ; {claim['compatible_stats']['active']} sont actifs dans le catalogue.")
    for rej in claim["rejected"]:
        lines = [f"• `{rej['canonical_group_id']}` — {rej['reason']} ({', '.join(rej['flags'])})"]
        for p in rej["pairs"]:
            lines.append(f"  paire {p['a']} ({p['retailers'][0]}) × {p['b']} ({p['retailers'][1]}) : {', '.join(p['flags'])}")
        st.write("\n".join(lines))
    st.subheader("Déclarations fusionnées", anchor=False)
    if verified["accepted"]:
        st.write(f"`{VERIFIED_PATH}` — "
            f"{verified['groups_count']} groupes acceptés par confirmed_counts, "
            f"{verified['positive_pairs']} paires positives, {verified['negative_pairs']} paires négatives. "
            f"Présents dans le catalogue : {vstats['active']} ; avec prix disponibles dans au moins deux "
            f"enseignes : {vstats['multi_usable']}.")
        st.caption("Ce contrôle n’active pas le fichier. Les négatifs assistés et signés ne constituent pas "
                   "une validation indépendante. Répartition par réviseur et classe : "
                   + "; ".join(f"{k} : {v}" for k, v in verified["reviewer_labels"].items()))
        st.write("Couverture par catégorie (fiches membres acceptées) : "
            + ", ".join(f"{CATEGORY_NAMES.get(k, k)} : {v}" for k, v in sorted(vstats["categories"].items())) + ". "
            "Couverture par enseigne : " + ", ".join(f"{k} : {v}" for k, v in sorted(vstats["retailers"].items())) + ". "
            "Les catégories ou enseignes absentes ne sont pas représentées dans les groupes confirmés.")
    else:
        st.info(f"Aucun fichier vérifié compatible : {verified['error'] or 'fichier absent'}.")
    rows = [{"Fichier": r["path"], "Groupes déclarés": r["declared_groups"],
        "Paires +": r["positive_pairs"], "Paires −": r["negative_pairs"],
        "Verdict confirmed_counts": "Accepté" if r["accepted"] else (r["error"] or "Absent")}
        for r in results.values()]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    st.caption("Chaque export doit être contrôlé sur son propre périmètre de fiches.")
    st.subheader("Qualité du catalogue (signalé, lecture seule)", anchor=False)
    try:
        q = catalog_quality(catalog)
    except Exception:
        st.info("Qualité du catalogue indisponible.")
        return
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Fiches catalogue", q["total"])
    d2.metric("Accessoires suspects", len(q["accessories"]))
    d3.metric("Prix extrêmes (catégorie)", len(q["price_outliers"]))
    d4.metric("Clés dupliquées (même enseigne)", len(q["duplicate_retailer_keys"]))
    st.write(f"Attributs manquants — référence : {q['missing_reference']} · marque : {q['missing_brand']} · "
        f"capacité : {q['missing_capacity']} · énergie : {q['missing_energy']} · "
        f"URL dupliquées : {len(q['duplicate_urls'])} · listing_id dupliqués : {q['duplicate_listing_ids']}.")
    st.dataframe([{"Catégorie": c["label"], "Fiches": c["total"], "Utilisables": c["usable"],
        "Avec prix": c["priced"], "Prix médian": _fmt_cents(c["median_cents"]),
        "Sans référence": c["missing_reference"], "Sans capacité": c["missing_capacity"],
        "Sans énergie": c["missing_energy"], "Enseignes": c["retailers"],
        "Plus ancien relevé": c["earliest"] or "—", "Plus récent": c["latest"] or "—",
        "Écart au dernier relevé du catalogue (j)": c["oldest_age_days"]}
        for c in q["by_category"]], hide_index=True, use_container_width=True)
    if q["accessories"]:
        st.write("Accessoires suspects (titre) :")
        st.dataframe([{"Enseigne": offers[i]["retailer_id"], "Catégorie": CATEGORY_NAMES.get(offers[i].get("prepared_category", ""), offers[i].get("prepared_category", "")),
            "Prix": _fmt_cents(_cents(offers[i])), "Titre": offers[i].get("raw_title", "")[:90]}
            for i in q["accessories"][:15] if i in offers], hide_index=True, use_container_width=True)
    if q["price_outliers"]:
        st.write("Prix extrêmes par rapport à la médiane de catégorie (à vérifier, pas rejetés) :")
        st.dataframe([{"Enseigne": o["retailer_id"], "Catégorie": CATEGORY_NAMES.get(o["category"], o["category"]),
            "Prix": _fmt_cents(o["cents"]), "Médiane catégorie": _fmt_cents(o["median_cents"]), "Ratio": str(o["ratio"]).replace(".", ",")}
            for o in q["price_outliers"][:15]], hide_index=True, use_container_width=True)
    if q["duplicate_retailer_keys"]:
        st.write("Même clé exacte chez une même enseigne (doublons possibles) : "
            + "; ".join(f"{d['retailer_id']} × {len(d['listing_ids'])}" for d in q["duplicate_retailer_keys"][:10]) + ".")
    if q["recommendations"]:
        st.write("Recommandations de découverte (score le plus élevé, utilisables hors accessoires) :")
        st.dataframe([{"Score": discovery_score(offers[i]),
            "Enseigne": offers[i]["retailer_id"], "Prix": _fmt_cents(_cents(offers[i])),
            "Titre": offers[i].get("raw_title", "")[:90]}
            for i in q["recommendations"] if i in offers], hide_index=True, use_container_width=True)
    st.caption("Les prix extrêmes et accessoires suspects sont signalés pour relecture : aucun retrait automatique, "
        "aucun groupe provisoire n’est confirmé par ce tableau.")