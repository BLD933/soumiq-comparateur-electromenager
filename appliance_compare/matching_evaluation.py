"""Leakage-safe matching comparison; declaration-checked human labels only.

No fitted artifact is loaded or saved. Public seams are confirmation intake,
family-first partition construction, pair feature fitting/scoring and evaluation.
CSV reviewer declarations are provenance, not authentication. A missing model
reference prevents proof that two differently titled listings share a family.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import math
import re

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, auc, average_precision_score,
                             balanced_accuracy_score, confusion_matrix,
                             precision_recall_curve, precision_recall_fscore_support,
                             roc_auc_score)
from sklearn.model_selection import KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from appliance_compare.normalize import normalize_reference, normalize_text
from scripts.audit_matching import (CONFIRMATION_FIELDS, comparison, confirmed_counts,
                                    read_csv, variant_signals)

RULE_VERSION = "human_family_matching_evaluation_v1"
MODEL_NAMES = ("tfidf_cosine", "logistic_regression", "hist_gradient_boosting")
SPEC_NAMES = ("capacity", "finish", "dimensions", "power", "edition", "spin_speed", "energy_class")
FEATURE_NAMES = ("tfidf_cosine", "title_token_jaccard", "reference_equal",
                 "reference_char_jaccard", "brand_equal", "category_equal",
                 "relative_capacity_difference", "capacity_unit_equal",
                 *(f"{name}_{state}" for name in SPEC_NAMES for state in ("equal", "conflict", "unknown")))
METRIC_NAMES = ("precision", "recall", "f1", "pr_auc", "average_precision", "roc_auc",
                "accuracy", "balanced_accuracy", "confusion_matrix")


def load_confirmed_pairs(path, eligible):
    """Validate with the exact audit gate before reading any supervised labels."""
    _, audit = confirmed_counts(path, eligible)
    pairs = [] if path is None else [
        {"listing_id_a": row["listing_id_a"].strip(),
         "listing_id_b": row["listing_id_b"].strip(), "label": int(row["label"].strip())}
        for row in read_csv(path, CONFIRMATION_FIELDS)
    ]
    audit["limitation"] = "Explicit CSV reviewer declarations are not authentication of the human reviewer."
    return pairs, audit


def _text(row):
    return normalize_text(row.get("raw_title")) or ""


def _reference(row):
    return normalize_reference(row.get("raw_model") or row.get("prepared_reference")) or ""


def _brand(row):
    return normalize_text(row.get("normalized_brand")) or ""


def _family(row):
    reference = _reference(row)
    # Deliberately broad: first letter-prefix/number-run retains shared generations
    # and suffix variants together (e.g. WW90TA046AX and WW90TA046AE -> ww90).
    match = re.match(r"[a-z]*\d+", reference)
    return match.group() if match else reference


def family_groups(listings, pairs=()):
    """Union shared full identity, broad family, exact title and positive endpoints.

    Compute on ALL scoped eligible listings, including unlabelled bridge rows.
    Negative edges are never unioned: crossing edges are excluded at split time.
    Group IDs are metadata only, never predictive features.
    """
    parent = {key: key for key in listings}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a, b):
        a, b = root(a), root(b)
        parent[max(a, b)] = min(a, b)

    owners = {}
    for listing_id, row in sorted(listings.items()):
        brand, reference, family, title = _brand(row), _reference(row), _family(row), _text(row)
        keys = []
        if brand and reference:
            keys.extend((("identity", brand, reference), ("family", brand, family)))
        if title:
            keys.append(("title", brand, title))
        for key in keys:
            if key in owners:
                union(listing_id, owners[key])
            else:
                owners[key] = listing_id
    for pair in pairs:
        a, b = pair["listing_id_a"], pair["listing_id_b"]
        if a not in listings or b not in listings or a == b or pair["label"] not in (0, 1):
            raise ValueError("pair endpoints/label are invalid")
        if pair["label"] == 1:
            union(a, b)
    components = defaultdict(list)
    for listing_id in sorted(listings):
        components[root(listing_id)].append(listing_id)
    result = {}
    for members in components.values():
        group = "family_" + sha256("\0".join(members).encode()).hexdigest()[:16]
        result.update({member: group for member in members})
    return result


def _pair_counts(pairs, indices):
    counts = Counter(pairs[index]["label"] for index in indices)
    return {"pairs": len(indices), "positive_pairs": counts[1], "negative_pairs": counts[0]}


def _split_pairs(pairs, groups, first, second):
    a_indices, b_indices, dropped = [], [], []
    for index, pair in enumerate(pairs):
        a, b = groups[pair["listing_id_a"]], groups[pair["listing_id_b"]]
        if a in first and b in first:
            a_indices.append(index)
        elif a in second and b in second:
            b_indices.append(index)
        else:
            dropped.append(index)
    return a_indices, b_indices, dropped


def build_partitions(listings, pairs, *, seed=42, n_splits=3):
    """Split labelled families before selecting pairs; never stratify on labels."""
    if not 2 <= n_splits <= 5:
        raise ValueError("n_splits must be between 2 and 5")
    groups = family_groups(listings, pairs)
    labelled_groups = sorted({groups[pair[side]] for pair in pairs
                              for side in ("listing_id_a", "listing_id_b")})
    result = {"seed": seed, "requested_cv_folds": n_splits,
              "listing_families": groups, "labelled_family_count": len(labelled_groups),
              "held_out": None, "cv_folds": [], "blocked_reasons": []}
    if len(labelled_groups) < max(6, n_splits + 2):
        result["blocked_reasons"].append("insufficient_independent_families: need at least max(6, cv_folds + 2)")
        return result
    rng = np.random.default_rng(seed)
    shuffled = np.array(labelled_groups, dtype=object)[rng.permutation(len(labelled_groups))]
    test_count = max(2, math.ceil(len(shuffled) * 0.2))
    test_groups, development_groups = set(shuffled[:test_count]), set(shuffled[test_count:])
    development, test, dropped = _split_pairs(pairs, groups, development_groups, test_groups)
    held_out = {"development_groups": sorted(development_groups), "test_groups": sorted(test_groups),
                "development_pair_indices": development, "test_pair_indices": test,
                "dropped_cross_partition_pair_indices": dropped,
                "development_counts": _pair_counts(pairs, development), "test_counts": _pair_counts(pairs, test)}
    result["held_out"] = held_out
    ordered = sorted(development_groups)
    # Folds operate on family IDs, not pairs. Test families never enter CV.
    for number, (train_positions, validation_positions) in enumerate(
            KFold(n_splits=n_splits, shuffle=True, random_state=seed).split(ordered), 1):
        train_groups = {ordered[i] for i in train_positions}
        validation_groups = {ordered[i] for i in validation_positions}
        local_pairs = [pairs[index] for index in development]
        train, validation, excluded = _split_pairs(local_pairs, groups, train_groups, validation_groups)
        fold = {"fold": number, "train_groups": sorted(train_groups),
                "validation_groups": sorted(validation_groups),
                "train_pair_indices": [development[i] for i in train],
                "validation_pair_indices": [development[i] for i in validation],
                "dropped_cross_partition_pair_indices": [development[i] for i in excluded],
                "train_counts": _pair_counts(local_pairs, train),
                "validation_counts": _pair_counts(local_pairs, validation)}
        result["cv_folds"].append(fold)
    for label, counts in [("held_out_development", held_out["development_counts"]),
                          ("held_out_test", held_out["test_counts"]),
                          *[(f"cv_{fold['fold']}_{side}", fold[f"{side}_counts"])
                            for fold in result["cv_folds"] for side in ("train", "validation")]]:
        if not counts["positive_pairs"] or not counts["negative_pairs"]:
            result["blocked_reasons"].append(f"{label}_missing_classes: both independently confirmed classes required after cross-partition exclusions")
    return result


class PairFeatures:
    """TF-IDF fitted solely on unique endpoints of the training pairs."""

    def __init__(self):
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), lowercase=False)

    def fit(self, listings, pairs):
        endpoint_ids = sorted({pair[side] for pair in pairs for side in ("listing_id_a", "listing_id_b")})
        titles = [_text(listings[key]) for key in endpoint_ids if _text(listings[key])]
        if not titles:
            raise ValueError("training_pairs_have_no_observed_titles")
        self.vectorizer.fit(titles)
        return self

    def transform(self, listings, pairs):
        if not pairs:
            return np.empty((0, len(FEATURE_NAMES)))
        a_rows = [listings[pair["listing_id_a"]] for pair in pairs]
        b_rows = [listings[pair["listing_id_b"]] for pair in pairs]
        a_text, b_text = [_text(row) for row in a_rows], [_text(row) for row in b_rows]
        av, bv = self.vectorizer.transform(a_text), self.vectorizer.transform(b_text)
        cosines = np.asarray(av.multiply(bv).sum(axis=1)).ravel()
        result = []
        for a, b, ta, tb, cosine in zip(a_rows, b_rows, a_text, b_text, cosines):
            def equality(x, y):
                return float(x == y) if x and y else np.nan

            def jaccard(x, y):
                return len(x & y) / len(x | y) if x and y else np.nan

            ar, br = _reference(a), _reference(b)
            signals_a, _ = variant_signals(a)
            signals_b, _ = variant_signals(b)
            statuses, _ = comparison(a, b)
            capacity_a, capacity_b = signals_a.get("capacity"), signals_b.get("capacity")
            unit_a, unit_b = a.get("capacity_unit"), b.get("capacity_unit")
            difference = np.nan
            if capacity_a is not None and capacity_b is not None and unit_a and unit_a == unit_b:
                ca, cb = float(capacity_a.split()[0]), float(capacity_b.split()[0])
                if max(ca, cb) > 0:
                    difference = abs(ca - cb) / max(ca, cb)
            row = [float(cosine) if ta and tb else np.nan,
                   jaccard(set(ta.split()), set(tb.split())), equality(ar, br),
                   jaccard(set(ar), set(br)), equality(_brand(a), _brand(b)),
                   equality(normalize_text(a.get("prepared_category")), normalize_text(b.get("prepared_category"))),
                   difference, equality(unit_a, unit_b)]
            for name in SPEC_NAMES:
                status = statuses[name + "_status"]
                row.extend((float(status == "equal"), float(status == "conflict"), float(status.startswith("unknown"))))
            result.append(row)
        return np.asarray(result, dtype=float)


def learn_cosine_threshold(labels, scores):
    """Maximize training F1, then precision, then the more conservative threshold."""
    labels, scores = np.asarray(labels), np.asarray(scores)
    if set(labels) != {0, 1} or not np.isfinite(scores).all():
        raise ValueError("threshold learning requires both classes and observed cosine scores")
    best = None
    for threshold in [*np.unique(scores), np.nextafter(float(max(scores)), math.inf)]:
        precision, recall, f1, _ = precision_recall_fscore_support(
            labels, scores >= threshold, average="binary", zero_division=0)
        candidate = (float(f1), float(precision), float(threshold))
        if best is None or candidate > best:
            best = candidate
    return best[2]


def classification_metrics(labels, scores, threshold):
    labels, scores = np.asarray(labels), np.asarray(scores)
    precision, recall, f1, _ = precision_recall_fscore_support(
        labels, scores >= threshold, average="binary", zero_division=0)
    both_classes = len(set(labels)) == 2
    curve_precision, curve_recall, _ = precision_recall_curve(labels, scores)
    return {"precision": float(precision), "recall": float(recall), "f1": float(f1),
            "pr_auc": float(auc(curve_recall, curve_precision)) if both_classes else None,
            "average_precision": float(average_precision_score(labels, scores)) if both_classes else None,
            "roc_auc": float(roc_auc_score(labels, scores)) if both_classes else None,
            "accuracy": float(accuracy_score(labels, scores >= threshold)),
            "balanced_accuracy": float(balanced_accuracy_score(labels, scores >= threshold)) if both_classes else None,
            "confusion_matrix": confusion_matrix(labels, scores >= threshold, labels=[0, 1]).tolist()}


@threadpool_limits.wrap(limits=1)
def _run_split(listings, pairs, train_indices, validation_indices, *, seed):
    training = [pairs[index] for index in train_indices]
    validation = [pairs[index] for index in validation_indices]
    features = PairFeatures().fit(listings, training)
    train_x, validation_x = features.transform(listings, training), features.transform(listings, validation)
    if not np.isfinite(train_x[:, 0]).all() or not np.isfinite(validation_x[:, 0]).all():
        raise ValueError("missing_observed_titles_in_evaluated_pairs")
    train_y = np.array([pair["label"] for pair in training])
    validation_y = [pair["label"] for pair in validation]
    classifiers = {
        "logistic_regression": make_pipeline(SimpleImputer(strategy="constant", fill_value=0,
                                                             add_indicator=True, keep_empty_features=True),
                                              StandardScaler(), LogisticRegression(max_iter=1000, random_state=seed)),
        "hist_gradient_boosting": HistGradientBoostingClassifier(max_iter=100, min_samples_leaf=5,
                                                                 early_stopping=False, random_state=seed),
    }
    threshold = learn_cosine_threshold(train_y, train_x[:, 0])
    scored = {"tfidf_cosine": (validation_x[:, 0], threshold)}
    for name, classifier in classifiers.items():
        classifier.fit(train_x, train_y)
        scored[name] = (classifier.predict_proba(validation_x)[:, 1], 0.5)
    return {name: {"threshold": threshold, "metrics": classification_metrics(validation_y, scores, threshold),
                   "predictions": [{"pair_index": index, "label": int(label), "score": float(score),
                                    "predicted_label": int(score >= threshold)}
                                   for index, label, score in zip(validation_indices, validation_y, scores)]}
            for name, (scores, threshold) in scored.items()}


def evaluate_matching(listings, pairs, *, seed=42, n_splits=3):
    """Evaluate only supplied checked gold; fixtures must never become report inputs.

    Direct callers must use load_confirmed_pairs for real data. This pure seam is
    also usable with synthetic test fixtures, which are not human confirmations.
    """
    partitions = build_partitions(listings, pairs, seed=seed, n_splits=n_splits)
    reasons = list(partitions["blocked_reasons"])
    counts = _pair_counts(pairs, list(range(len(pairs))))
    if not pairs:
        reasons.insert(0, "no_independent_human_gold_pairs: assistant proposals, exact-key candidates and legacy assignments are not labels")
    if not counts["positive_pairs"]:
        reasons.append("missing_independently_confirmed_positive_pairs")
    if not counts["negative_pairs"]:
        reasons.append("missing_independently_confirmed_negative_pairs")
    confirmed_endpoints = {pair[side] for pair in pairs for side in ("listing_id_a", "listing_id_b")}
    missing_identities = sorted(key for key in confirmed_endpoints
                                if not (_brand(listings[key]) and _reference(listings[key])))
    conflicting_identities = sorted(key for key in confirmed_endpoints
                                    if normalize_reference(listings[key].get("raw_model"))
                                    and normalize_reference(listings[key].get("prepared_reference"))
                                    and normalize_reference(listings[key]["raw_model"])
                                    != normalize_reference(listings[key]["prepared_reference"]))
    if missing_identities:
        reasons.append("confirmed_endpoints_missing_brand_or_full_reference: cannot guarantee family isolation")
    if conflicting_identities:
        reasons.append("confirmed_endpoints_conflicting_full_references: cannot guarantee family isolation")
    report = {
        "schema_version": RULE_VERSION, "status": "blocked", "blocked_reasons": reasons,
        "counts": {"eligible_listings": len(listings), **counts,
                   "listings_missing_brand_or_full_reference": sum(not (_brand(row) and _reference(row)) for row in listings.values())},
        "unknown_or_conflicting_identity_listing_ids": {"missing": missing_identities, "conflicting": conflicting_identities},
        "feature_names": list(FEATURE_NAMES), "partitions": partitions,
        "protocol": {
            "gold": "Only independently confirmed rows passing scripts.audit_matching.confirmed_counts; declarations are not authentication.",
            "families": "Union all eligible rows sharing normalized brand+full reference, brand+first alphabetic-prefix/number-run family, or exact normalized title; union positive endpoints. Missing reference cannot prove hidden family identity.",
            "splitting": "Seeded family-first 20% held-out test (minimum two families); KFold over remaining families. Labels never choose partitions. Discard edges whose endpoints cross partitions; require both classes in every train/validation/test partition.",
            "preprocessing": "Each fold fits char_wb 3-5 TF-IDF on unique training endpoints only; logistic imputer/scaler fit on training only; HGB handles missing specs natively. No price, retailer, group or label identifier is a feature.",
            "thresholds": "TF-IDF threshold maximizes training F1 (precision and higher threshold break ties), without using validation/test labels. LR/HGB fixed at 0.5. Training-fit threshold is not an independently calibrated probability.",
            "metrics": "Positive class = same product; confusion matrix rows true/columns predicted [0,1]. pr_auc is trapezoidal PR area; average_precision is separately reported. Fold macro means are unweighted; test is evaluated once with all development pairs.",
            "selection": "Three fixed approaches reported separately; no winner or deployed model chosen using held-out labels.",
        },
        "models": {name: {"status": "blocked", "cv": [], "cv_mean_metrics": {key: None for key in METRIC_NAMES if key != "confusion_matrix"},
                          "test": {"metrics": {key: None for key in METRIC_NAMES}, "threshold": None, "predictions": []}}
                   for name in MODEL_NAMES},
    }
    if reasons:
        return report
    # Finish every partition's feasibility before computing any deliverable score.
    for pair in pairs:
        if not _text(listings[pair["listing_id_a"]]) or not _text(listings[pair["listing_id_b"]]):
            report["blocked_reasons"].append("missing_observed_titles_in_confirmed_pairs")
            return report
    cv = []
    for fold in partitions["cv_folds"]:
        cv.append(_run_split(listings, pairs, fold["train_pair_indices"], fold["validation_pair_indices"], seed=seed))
    held_out = partitions["held_out"]
    test = _run_split(listings, pairs, held_out["development_pair_indices"], held_out["test_pair_indices"], seed=seed)
    for name in MODEL_NAMES:
        model = report["models"][name]
        model["status"] = "evaluated"
        model["cv"] = [{"fold": index, **fold[name]} for index, fold in enumerate(cv, 1)]
        model["cv_mean_metrics"] = {key: float(np.mean([fold[name]["metrics"][key] for fold in cv]))
                                    for key in METRIC_NAMES if key != "confusion_matrix"}
        model["test"] = test[name]
    report["status"] = "evaluated"
    return report
